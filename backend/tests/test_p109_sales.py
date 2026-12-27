"""P109 需求單、訂單與交期：派工與接回、退回、自動結案、可見範圍、改單、各階段推算、延誤與通知。"""

import io
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import JSON, column, insert, select, table

from app.db import SessionLocal, engine
from app.models import AssemblyRecord, Inquiry, Machine, Notification, PrecisionTest, SalesRequest
from app.services import deliverables, permissions, reports, sales_orders, sales_requests, workcal
from tests.p3_helpers import upload

pytestmark = pytest.mark.job_permissions
TODAY = date(2026, 12, 9)  # 星期三


class Clock:
    day = TODAY


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(reports, "today", lambda: c.day)
    monkeypatch.setattr(deliverables, "today", lambda: c.day)
    return c


def ok(r, code=200):
    assert r.status_code == code, r.text
    return r.json() if r.content else None


@pytest.fixture
def team(client, admin, make_user):
    """設計主管、兩位組員、兩位業務（檢視者帳號）、業務主管、採購。"""
    names = {"mgr": "engineer", "eng": "engineer", "eng2": "engineer", "sam": "viewer", "sue": "viewer", "head": "viewer", "buy": "engineer"}
    h = {n: make_user(n, role=r) for n, r in names.items()}
    ids = {n: ok(client.get("/api/auth/me", headers=x))["id"] for n, x in h.items()}
    tpl = {t["key"]: t["permissions"] for t in permissions.TEMPLATES}
    for key, who in [("rd_manager", ["mgr"]), ("engineer", ["eng", "eng2"]), ("sales", ["sam", "sue"]), ("sales_manager", ["head"]),
                     ("purchasing", ["buy"])]:
        perms = tpl[key] | ({"production": "edit"} if key == "engineer" else {})
        ok(client.post("/api/groups", headers=admin, json={"name": key, "permissions": perms, "member_ids": [ids[w] for w in who]}), 201)
    h["admin"] = admin
    return h, ids


def inbox(uid) -> list[str]:
    with SessionLocal() as db:
        return [n.title for n in db.query(Notification).filter(Notification.user_id == uid).order_by(Notification.id)]


def req(client, h, code=201, **body):
    data = {"kind": "外形圖", "note": "請提供 RT-200 外形圖\n客戶要做治具", "wanted_on": "2026-12-18", "customer": "大成精機", **body}
    return ok(client.post("/api/sales-requests", headers=h, json=data), code)


def act(client, h, rid, action, code=200, **body):
    return ok(client.post(f"/api/sales-requests/{rid}/{action}", headers=h, json=body), code)


def order(client, h, code=201, **body):
    data = {"number": "B-1001", "customer": "大成精機", "due_on": "2027-02-26", "lines": [{"model": "RT-200", "quantity": 2}], **body}
    return ok(client.post("/api/sales-orders", headers=h, json=data), code)


def rep(client, h, tid, action, code=200, text=""):
    return ok(client.post(f"/api/tasks/{tid}/report", headers=h, json={"action": action, "text": text}), code)


def sync(now=None):
    with SessionLocal() as db:
        n = sales_orders.sync(db, now=now)
        db.commit()
    return n


# ---------------------------------------------------------------- 需求單


def test_request_flow(client, team):
    h, ids = team
    r = req(client, h["sam"])
    assert r["number"] == "SR-2026-0001" and r["status"] == "waiting" and r["title"] == "請提供 RT-200 外形圖"
    assert r["requester"]["id"] == ids["sam"] and r["can"]["edit"] and not r["can"]["dispatch"]
    assert any("需求單待派工" in t for t in inbox(ids["mgr"])) and not inbox(ids["eng"])
    rid = r["id"]
    # 只有設計主管能派工；比希望日晚要寫原因
    d = {"owner_id": ids["eng"], "promised_on": "2026-12-22", "hours": 6}
    act(client, h["eng"], rid, "dispatch", 403, **d)
    act(client, h["head"], rid, "dispatch", 403, **d)
    assert "2026-12-18" in act(client, h["mgr"], rid, "dispatch", 422, **d)["detail"]
    r = act(client, h["mgr"], rid, "dispatch", **d, reason="手上有急件", note="順便檢查法蘭")
    assert r["status"] == "doing" and r["promised_on"] == "2026-12-22" and r["late_promise"] and r["assignee"]["id"] == ids["eng"]
    act(client, h["mgr"], rid, "dispatch", 409, **d)
    seen = ok(client.get(f"/api/sales-requests/{rid}", headers=h["sam"]))
    assert "順便檢查法蘭" not in str(seen)  # 給組員的交代事項業務看不到
    # 變成組員的一項工作
    tid = r["task"]["id"]
    t = ok(client.get(f"/api/tasks/{tid}", headers=h["eng"]))
    assert t["title"] == "外形圖：大成精機 請提供 RT-200 外形圖" and t["due_date"] == "2026-12-22" and "順便檢查法蘭" in t["note"]
    assert t["request"]["number"] == "SR-2026-0001" and t["request"]["requester"]["id"] == ids["sam"]
    # 工作不能直接取消或刪除
    assert "SR-2026-0001" in rep(client, h["mgr"], tid, "cancel", 409)["detail"]
    ok(client.delete(f"/api/tasks/{tid}", headers=h["mgr"]), 409)
    # 主管改日期，業務看到的也跟著改並收到通知
    ok(client.put(f"/api/tasks/{tid}", headers=h["mgr"], json={"due_date": "2026-12-24", "reason": "等客戶尺寸"}))
    assert ok(client.get(f"/api/sales-requests/{rid}", headers=h["sam"]))["promised_on"] == "2026-12-24"
    assert any("2026-12-24" in x for x in inbox(ids["sam"]))
    ok(client.put(f"/api/tasks/{tid}", headers=h["mgr"], json={"due_date": None}), 422)
    # 完成 → 待確認 → 退回 → 再完成 → 結案
    act(client, h["sam"], rid, "confirm", 409)
    ok(client.post(f"/api/tasks/{tid}/files", headers=h["eng"], files={"file": ("外形圖.pdf", io.BytesIO(b"%PDF-1"), "application/pdf")}), 201)
    rep(client, h["eng"], tid, "done")
    r = ok(client.get(f"/api/sales-requests/{rid}", headers=h["sam"]))
    assert r["status"] == "confirming" and r["can"]["confirm"] and r["task"]["files"][0]["name"] == "外形圖.pdf"
    f = client.get(f"/api/sales-requests/{rid}/task-files/{r['task']['files'][0]['id']}", headers=h["sam"])
    assert f.status_code == 200 and f.content == b"%PDF-1"
    assert client.get(f"/api/sales-requests/{rid}/task-files/{r['task']['files'][0]['id']}", headers=h["sue"]).status_code == 404
    act(client, h["sam"], rid, "reject", 422, text=" ")
    r = act(client, h["sam"], rid, "reject", text="少標總高")
    assert r["status"] == "doing"
    t = ok(client.get(f"/api/tasks/{tid}", headers=h["eng"]))
    assert t["status"] == "in_progress" and t["rework"] == "少標總高"
    rep(client, h["eng"], tid, "done")
    assert ok(client.get(f"/api/tasks/{tid}", headers=h["eng"]))["rework"] == ""
    r = act(client, h["sam"], rid, "confirm")
    assert r["status"] == "closed" and [e["action"] for e in r["events"]] == [
        "create", "dispatch", "date", "done", "reject", "done", "confirm"]
    # 結案後發現問題仍可退回
    assert act(client, h["sam"], rid, "reject", text="客戶又退回")["status"] == "doing"


def test_released_drawing_and_reject(client, admin, team):
    """圖面全部發行就自動完成；業務退回後，不改版也要由負責人重新按完成。"""
    h, ids = team
    rid = req(client, h["sam"])["id"]
    r = act(client, h["mgr"], rid, "dispatch", owner_id=ids["eng"], promised_on="2026-12-18")
    tid, did = r["task"]["id"], upload(client, h["eng"], number="RT200OUT00")["id"]
    ok(client.post(f"/api/tasks/{tid}/documents", headers=h["eng"], json={"document_id": did}))
    ok(client.post(f"/api/documents/{did}/release", headers=admin))
    r = ok(client.get(f"/api/sales-requests/{rid}", headers=h["sam"]))
    assert r["status"] == "confirming" and r["task"]["documents"][0]["released"]
    act(client, h["sam"], rid, "reject", text="孔位不對")
    t = ok(client.get(f"/api/tasks/{tid}", headers=h["eng"]))
    assert t["status"] == "in_progress" and t["units_done"] == t["units"] == 1 and t["progress"] < 1
    rep(client, h["eng"], tid, "done")
    assert ok(client.get(f"/api/sales-requests/{rid}", headers=h["sam"]))["status"] == "confirming"


def test_ask_supply_comment(client, team):
    h, ids = team
    rid = req(client, h["sam"])["id"]
    act(client, h["eng"], rid, "ask", 403, text="?")
    act(client, h["mgr"], rid, "ask", text="請給法蘭尺寸")
    assert any("請你補充" in t for t in inbox(ids["sam"]))
    r = act(client, h["sam"], rid, "comment", text="法蘭 160")
    assert r["status"] == "waiting" and r["question"] == ""
    act(client, h["mgr"], rid, "dispatch", owner_id=ids["eng"], promised_on="2026-12-18")
    act(client, h["eng2"], rid, "ask", 403, text="?")
    assert act(client, h["eng"], rid, "ask", text="要不要剎車？")["status"] == "need_info"
    ok(client.put(f"/api/sales-requests/{rid}", headers=h["sam"], json={"note": "要剎車"}))  # 改內容也算補充
    r = ok(client.get(f"/api/sales-requests/{rid}", headers=h["eng"]))
    assert r["status"] == "doing" and r["note"] == "要剎車"
    ok(client.put(f"/api/sales-requests/{rid}", headers=h["sam"], json={"note": "再改"}), 409)
    act(client, h["eng"], rid, "comment", text="明天先給草圖")
    assert any("新的說明" in t for t in inbox(ids["sam"]))
    # 取消：工作一起取消
    act(client, h["mgr"], rid, "cancel", 422)
    r = act(client, h["sam"], rid, "cancel", text="客戶不做了")
    assert r["status"] == "cancelled" and r["task"]["status"] == "cancelled"
    rep(client, h["mgr"], r["task"]["id"], "restore", 409)


def test_request_validation_and_scope(client, team):
    h, ids = team
    ok(client.post("/api/sales-requests", headers=h["sam"], json={"kind": "外形圖", "note": "x"}), 422)
    req(client, h["sam"], 422, kind="沒有這種")
    req(client, h["sam"], 422, wanted_on="2026-12-01")
    req(client, h["sam"], 403, requester_id=ids["sue"])
    req(client, h["buy"], 403)
    a = req(client, h["sam"])
    b = req(client, h["mgr"], requester_id=ids["sue"], customer="")  # 設計部代開
    assert b["requester"]["id"] == ids["sue"] and b["created_by"]["id"] == ids["mgr"]
    assert any("代你開了需求單" in t for t in inbox(ids["sue"]))
    see = {n: {x["id"] for x in ok(client.get("/api/sales-requests", headers=h[n]))["items"]} for n in ("sam", "sue", "head", "mgr", "eng")}
    assert see == {"sam": {a["id"]}, "sue": {b["id"]}, "head": {a["id"], b["id"]}, "mgr": {a["id"], b["id"]}, "eng": {a["id"], b["id"]}}
    ok(client.get(f"/api/sales-requests/{a['id']}", headers=h["sue"]), 404)
    act(client, h["sue"], a["id"], "cancel", 404)
    # 附件：看不到單就看不到附件
    r = ok(client.post(f"/api/sales-requests/{a['id']}/files", headers=h["sam"], files={"file": ("規格.txt", io.BytesIO(b"abc"), "text/plain")}), 201)
    fid = r["files"][0]["id"]
    got = client.get(f"/api/sales-requests/files/{fid}", headers=h["eng"])
    assert got.content == b"abc" and got.headers["content-type"] == "application/octet-stream"
    ok(client.get(f"/api/sales-requests/files/{fid}", headers=h["sue"]), 404)
    ok(client.delete(f"/api/sales-requests/{a['id']}/files/{fid}", headers=h["eng"]), 403)
    assert ok(client.delete(f"/api/sales-requests/{a['id']}/files/{fid}", headers=h["sam"]))["files"] == []
    # 首頁待辦與設定
    me = ok(client.get("/api/dashboard/me", headers=h["mgr"]))["counts"]
    assert me["requests_to_dispatch"] == 2 and ok(client.get("/api/dashboard/me", headers=h["eng"]))["counts"]["requests_to_dispatch"] == 0
    cfg = {"kinds": ["外形圖", "3D 模型"], "confirm_days": 5}
    ok(client.put("/api/sales-requests/settings", headers=h["mgr"], json=cfg), 403)
    ok(client.put("/api/sales-requests/settings", headers=h["admin"], json=cfg))
    req(client, h["sam"], kind="3D 模型")


def test_auto_close(client, team, clock):
    h, ids = team
    rid = req(client, h["sam"])["id"]
    r = act(client, h["mgr"], rid, "dispatch", owner_id=ids["eng"], promised_on="2026-12-18")
    rep(client, h["eng"], r["task"]["id"], "done")
    with SessionLocal() as db:
        db.get(SalesRequest, rid).finished_at = datetime(2026, 12, 9, 4, tzinfo=timezone.utc)
        db.commit()
        assert sales_requests.daily(db, date(2026, 12, 11)) == {"sales_requests_closed": 0, "sales_requests_reminded": 0}
        assert sales_requests.daily(db, date(2026, 12, 14))["sales_requests_reminded"] == 1  # 3 個工作天
        assert sales_requests.daily(db, date(2026, 12, 15)) == {"sales_requests_closed": 0, "sales_requests_reminded": 0}
        assert sales_requests.daily(db, date(2026, 12, 17))["sales_requests_closed"] == 0
        assert sales_requests.daily(db, date(2026, 12, 18))["sales_requests_closed"] == 1  # 7 個工作天
        db.commit()
    r = ok(client.get(f"/api/sales-requests/{rid}", headers=h["sam"]))
    assert r["status"] == "closed" and r["auto_closed"] and r["can"]["reject"]
    assert act(client, h["sam"], rid, "reject", text="不對")["status"] == "doing"


# ---------------------------------------------------------------- 訂單


def test_order_register_check_revise(client, team):
    h, ids = team
    order(client, h["sam"], 403, sales_id=ids["sam"])
    order(client, h["eng"], 422)  # 沒選業務
    order(client, h["eng"], 422, sales_id=ids["buy"])  # 不能用這個模組的人
    order(client, h["eng"], 422, sales_id=ids["sam"], lines=[{"model": "RT-200", "quantity": 0}])
    order(client, h["eng"], 422, sales_id=ids["sam"], ordered_on="2027-03-01")
    o = order(client, h["eng"], sales_id=ids["sam"], special="附英文銘牌")
    assert o["status"] == "open" and o["check_status"] == "pending" and o["stage"] == "purchase" and o["risk"] == "ok"
    assert any("藍單已登錄" in t for t in inbox(ids["sam"]))
    r = order(client, h["eng2"], 409, number="b-1001", sales_id=ids["sam"])
    assert "已經登錄過" in r["detail"] and "大成精機" in r["detail"]
    url = f"/api/sales-orders/{o['id']}"
    # 可見範圍
    ok(client.get(url, headers=h["sue"]), 404)
    assert ok(client.get("/api/sales-orders", headers=h["sue"]))["items"] == []
    assert len(ok(client.get("/api/sales-orders", headers=h["head"]))["items"]) == 1
    ok(client.get("/api/sales-orders", headers=h["buy"]), 403)
    ok(client.put(url, headers=h["sam"], json={"special": "x", "reason": "y"}), 403)
    # 核對前登錄的人可以更正交期；核對後只有主管
    ok(client.put(url, headers=h["eng"], json={"due_on": "2027-02-25"}), 422)
    ok(client.put(url, headers=h["eng"], json={"due_on": "2027-02-25", "reason": "打錯"}))
    ok(client.post(f"{url}/check", headers=h["sue"], json={"ok": True}), 404)
    ok(client.post(f"{url}/check", headers=h["sam"], json={"ok": False}), 422)
    ok(client.post(f"{url}/check", headers=h["sam"], json={"ok": False, "text": "數量是 3 台"}))
    assert any("業務回報訂單要修改" in t for t in inbox(ids["eng"])) and any("業務回報訂單要修改" in t for t in inbox(ids["mgr"]))
    o = ok(client.put(url, headers=h["eng"], json={"lines": [{"model": "RT-200", "quantity": 3}]}))  # 依業務回報更正，不用再寫原因
    assert o["check_status"] == "pending" and o["events"][-1]["text"] == "依業務回報更正"
    assert o["events"][-1]["data"]["changes"] == [{"label": "機型與數量", "before": "RT-200 ×2", "after": "RT-200 ×3"}]
    ok(client.post(f"{url}/check", headers=h["sam"], json={"ok": True}))
    ok(client.put(url, headers=h["eng"], json={"due_on": "2027-03-10", "reason": "客戶延後"}), 403)
    before = len(inbox(ids["sam"]))
    o = ok(client.put(url, headers=h["mgr"], json={"due_on": "2027-03-10", "reason": "客戶延後"}))
    assert o["due_on"] == "2027-03-10" and o["stages"][-1]["planned_on"] == "2027-03-10" and len(inbox(ids["sam"])) == before + 1
    # 預計出貨日晚於交期要寫原因，並標示可能延誤
    ok(client.put(url, headers=h["eng"], json={"expected_on": "2027-03-20"}), 422)
    o = ok(client.put(url, headers=h["eng"], json={"expected_on": "2027-03-20", "reason": "軸承交期"}))
    assert o["risk"] == "risk" and "晚於交期 10 天" in o["reasons"][0]
    # 內容沒變不留紀錄
    n = len(o["events"])
    assert len(ok(client.put(url, headers=h["eng"], json={"special": "附英文銘牌"}))["events"]) == n


def test_plan_dates():
    cal = workcal.WEEKDAYS
    p = sales_orders.plan_dates(cal, date(2026, 12, 9), date(2027, 2, 26), False)
    assert p["design"] < p["purchase"] < p["assembly"] < p["inspection"] < p["ship"] == date(2027, 2, 26)
    assert all(cal.is_workday(d) for d in p.values())
    p = sales_orders.plan_dates(cal, date(2026, 12, 9), date(2027, 2, 26), True)
    assert p["design"] is None and p["purchase"] < p["assembly"]
    assert set(sales_orders.plan_dates(cal, date(2026, 12, 9), date(2026, 12, 9), True).values()) == {None, date(2026, 12, 9)}


def test_stages_from_machines_and_partial_ship(client, admin, team, clock):
    h, ids = team
    now = datetime.now(timezone.utc)  # 出貨要凍結當時已發行的組態，所以這個測試用真正的今天
    clock.day = day = reports.local(now).date()
    did = upload(client, h["eng"], number="RT200A000")["id"]
    ok(client.post(f"/api/documents/{did}/release", headers=admin))
    o = order(client, h["eng"], sales_id=ids["sam"], due_on=str(day + timedelta(days=90)), lines=[
        {"model": "RT-200", "quantity": 2}, {"model": "尾座", "quantity": 1, "accessory": True}])
    url = f"/api/sales-orders/{o['id']}"
    ok(client.post(f"{url}/machines", headers=h["sam"], json={"model_document_id": did, "serials": ["M1"]}), 403)
    ok(client.post(f"{url}/machines", headers=h["eng"], json={"model_document_id": did, "serials": ["M1", "m1"]}), 422)
    o = ok(client.post(f"{url}/machines", headers=h["eng"], json={"model_document_id": did, "serials": ["M1", "M2"]}), 201)
    assert [m["serial"] for m in o["machines"]] == ["M1", "M2"]
    st = {s["key"]: s for s in o["stages"]}
    assert st["design"]["status"] == "skip" and st["assembly"]["status"] == "not_started" and st["ship"]["count"] == {"done": 0, "total": 2}
    assert not st["ship"]["can_report"]
    m1, m2 = (m["id"] for m in o["machines"])
    with SessionLocal() as db:
        db.add(AssemblyRecord(number="AR-1", machine_id=m1, document_id=did, kind="assembly", status="in_progress", snapshot={}))
        db.commit()
    st = {s["key"]: s for s in ok(client.get(url, headers=h["sam"]))["stages"]}
    assert st["assembly"]["status"] == "in_progress" and st["purchase"]["status"] == "done" and st["purchase"]["inferred"]
    with SessionLocal() as db:
        r = db.query(AssemblyRecord).one()
        r.status, r.completed_at = "completed", now
        db.add(AssemblyRecord(number="AR-2", machine_id=m2, document_id=did, kind="assembly", status="completed", completed_at=now, snapshot={}))
        db.add(PrecisionTest(number="PT-1", machine_id=m1, status="approved", tested_on=day, approved_at=now))
        db.commit()
    assert sync() == 1 and sync() == 0
    st = {s["key"]: s for s in ok(client.get(url, headers=h["sam"]))["stages"]}
    assert st["assembly"]["status"] == "done" and st["assembly"]["done_on"] == str(day) and st["inspection"]["count"] == {"done": 1, "total": 2}
    # 分批出貨
    ok(client.put(f"/api/machines/{m1}", headers=h["eng"], json={"shipped_on": str(day), "status": "shipped"}))
    sync()
    assert any("部分出貨" in t for t in inbox(ids["sam"]))
    row = ok(client.get("/api/sales-orders", headers=h["sam"]))["items"][0]
    assert row["status"] == "open" and row["shipped_count"] == {"done": 1, "total": 2}
    ok(client.put(f"/api/machines/{m2}", headers=h["eng"], json={"shipped_on": str(day), "status": "shipped"}))
    sync()
    o = ok(client.get(url, headers=h["sam"]))
    assert o["status"] == "shipped" and o["shipped_on"] == str(day) and any("訂單已出貨" in t for t in inbox(ids["sam"]))
    assert ok(client.get("/api/sales-orders?tab=shipped", headers=h["sam"]))["items"][0]["id"] == o["id"]
    actions = [e["action"] for e in o["events"]]
    assert actions.count("part_shipped") == 1 and actions.count("shipped") == 1 and "stage_done" in actions
    # 出貨填錯改回來，訂單也回到進行中
    with SessionLocal() as db:
        m = db.get(Machine, m2)
        m.status, m.shipped_on = "building", None
        db.commit()
    sync()
    assert ok(client.get(url, headers=h["sam"]))["status"] == "open"


def test_manual_stages_and_risk_once(client, team, clock):
    h, ids = team
    o = order(client, h["eng"], sales_id=ids["sam"], due_on="2027-01-15")
    url = f"/api/sales-orders/{o['id']}"
    purchase = date.fromisoformat(o["stages"][1]["planned_on"])
    ok(client.put(f"{url}/stages/design", headers=h["eng"], json={"status": "done"}), 409)
    ok(client.put(f"{url}/stages/purchase", headers=h["sam"], json={"status": "done"}), 403)
    ok(client.put(f"{url}/stages/ship", headers=h["eng"], json={"planned_on": "2027-01-10"}), 409)
    ok(client.put(f"{url}/stages/purchase", headers=h["eng"], json={"status": "done", "done_on": "2026-12-31"}), 422)
    clock.day = purchase + timedelta(days=1)
    n = len(inbox(ids["sam"]))
    sync()
    sync()
    titles = inbox(ids["sam"])
    assert len(titles) == n + 1 and "可能延誤" in titles[-1]
    assert any("可能延誤" in t for t in inbox(ids["mgr"]))
    row = ok(client.get("/api/sales-orders?tab=risk", headers=h["sam"]))
    assert row["items"][0]["reasons"] == ["採購加工超過預定日 1 天"] and row["counts"]["risk"] == 1
    assert ok(client.get("/api/dashboard/me", headers=h["sam"]))["counts"]["orders_at_risk"] == 1
    o = ok(client.put(f"{url}/stages/purchase", headers=h["eng"], json={"status": "done"}))
    assert o["risk"] == "ok" and o["events"][-1]["action"] == "recovered" and o["stages"][1]["manual"]
    # 又超過預定日：同一個交期只通知一次
    clock.day = date(2027, 1, 14)
    sync()
    assert len(inbox(ids["sam"])) == n + 1
    clock.day = date(2027, 1, 16)
    sync()
    assert "已逾期" in inbox(ids["sam"])[-1]
    # 沒有機台：人工回報出貨
    o = ok(client.put(f"{url}/stages/ship", headers=h["eng"], json={"status": "done"}))
    assert o["status"] == "shipped" and all(s["status"] in ("done", "skip") for s in o["stages"])
    o = ok(client.put(f"{url}/stages/ship", headers=h["eng"], json={"status": ""}))
    assert o["status"] == "open"
    # 人工調過的預定日，改交期時不重算
    o = ok(client.put(f"{url}/stages/assembly", headers=h["eng"], json={"planned_on": "2027-01-20", "note": "等軸承"}))
    o = ok(client.put(url, headers=h["mgr"], json={"due_on": "2027-02-10", "reason": "延後"}))
    st = {s["key"]: s for s in o["stages"]}
    assert st["assembly"]["planned_on"] == "2027-01-20" and st["assembly"]["fixed"] and st["ship"]["planned_on"] == "2027-02-10"
    assert not {s["key"]: s for s in ok(client.post(f"{url}/replan", headers=h["eng"]))["stages"]}["assembly"]["fixed"]


def test_project_and_design_stage(client, admin, team, clock):
    h, ids = team
    tpl = ok(client.post("/api/task-templates", headers=h["mgr"], json={"name": "修改案", "items": [
        {"stage": "設計", "name": "配置", "hours": 16}, {"stage": "設計", "name": "出圖", "hours": 24}]}), 201)
    o = order(client, h["eng"], sales_id=ids["sam"], design_need="modify")
    url = f"/api/sales-orders/{o['id']}"
    planned = o["stages"][0]["planned_on"]
    assert o["stage"] == "design" and planned
    ok(client.post(f"{url}/project", headers=h["sam"], json={"code": "P1", "name": "x"}), 403)
    body = {"code": "P1", "name": "RT-200 改型", "owner_id": ids["eng"], "template_id": tpl["id"]}
    o = ok(client.post(f"{url}/project", headers=h["mgr"], json=body), 201)
    ok(client.post(f"{url}/project", headers=h["mgr"], json={"code": "P2", "name": "x"}), 409)
    tasks = ok(client.get(f"/api/tasks?project_id={o['project']['id']}", headers=h["eng"]))["items"]
    assert [t["title"] for t in tasks] == ["配置", "出圖"] and max(t["due_date"] for t in tasks) == planned
    assert all(t["owner"]["id"] == ids["eng"] for t in tasks)
    assert o["stages"][0]["count"] == {"done": 0, "total": 2}
    for t in tasks:
        rep(client, h["eng"], t["id"], "done")
    sync()
    o = ok(client.get(url, headers=h["sam"]))
    assert o["stages"][0]["status"] == "done" and o["stage"] == "purchase"
    assert [e["text"] for e in o["events"] if e["action"] == "stage_done"] == ["設計出圖"]
    # 組員不能替別人派工作範本
    o2 = order(client, h["eng"], number="B-2", sales_id=ids["sam"], design_need="new")
    ok(client.post(f"/api/sales-orders/{o2['id']}/project", headers=h["eng"],
                   json={"code": "P3", "name": "x", "owner_id": ids["eng2"], "template_id": tpl["id"]}), 403)
    assert not [p for p in ok(client.get("/api/projects", headers=h["mgr"])) if p["code"] == "P3"]


def test_machine_order_no_links(client, admin, team):
    h, ids = team
    did = upload(client, h["eng"], number="RT200A000")["id"]
    ok(client.post(f"/api/documents/{did}/release", headers=admin))
    m = ok(client.post("/api/machines", headers=h["eng"], json={"serial": "S1", "model_document_id": did, "order_no": "B-1001"}), 201)
    assert m["order_id"] is None
    o = order(client, h["eng"], sales_id=ids["sam"])  # 先建機台、後登錄藍單也連得上
    assert [x["serial"] for x in o["machines"]] == ["S1"]
    m2 = ok(client.post("/api/machines", headers=h["eng"], json={"serial": "S2", "model_document_id": did, "order_no": "b-1001"}), 201)
    assert m2["order_id"] == o["id"]
    assert ok(client.put(f"/api/machines/{m2['id']}", headers=h["eng"], json={"order_no": ""}))["order_id"] is None
    o = ok(client.post(f"/api/sales-orders/{o['id']}/machines/link", headers=h["eng"], json={"ids": [m2["id"]]}))
    assert len(o["machines"]) == 2
    o2 = order(client, h["eng"], number="B-2", sales_id=ids["sam"])
    ok(client.post(f"/api/sales-orders/{o2['id']}/machines/link", headers=h["eng"], json={"ids": [m2["id"]]}), 409)
    # 改藍單號，機台的訂單編號一起改
    ok(client.put(f"/api/sales-orders/{o['id']}", headers=h["eng"], json={"number": "B-1001A", "reason": "改號"}))
    assert ok(client.get(f"/api/machines/{m2['id']}", headers=h["eng"]))["order_no"] == "B-1001A"
    ok(client.delete(f"/api/sales-orders/{o['id']}", headers=h["mgr"]), 409)
    ok(client.delete(f"/api/sales-orders/{o2['id']}", headers=h["eng"]), 403)
    ok(client.delete(f"/api/sales-orders/{o2['id']}", headers=h["mgr"]), 204)


def test_prefill_customers_files_export(client, team):
    h, ids = team
    ok(client.put("/api/sales-orders/customers", headers=h["eng"], json={"items": [{"customer": "大成精機", "user_id": ids["sue"]}]}), 403)
    ok(client.put("/api/sales-orders/customers", headers=h["head"], json={"items": [{"customer": "大成精機", "user_id": ids["sue"]}]}))
    p = ok(client.get("/api/sales-orders/prefill?customer=大成精機", headers=h["eng"]))
    assert p["sales"]["id"] == ids["sue"] and p["lines"] == []
    line = {"model": "RT-200", "quantity": 2, "spec": "油壓剎車", "part_no": "RT200A000", "accessory": False}
    o = order(client, h["eng"], sales_id=ids["sam"], special="英文銘牌", lines=[line])
    p = ok(client.get("/api/sales-orders/prefill?customer=大成精機&model=rt-200", headers=h["eng"]))
    assert p["lines"] == [line] and p["special"] == "英文銘牌" and "B-1001" in p["source"]
    ok(client.get("/api/sales-orders/prefill?customer=大成精機", headers=h["sam"]), 403)
    # 業務只看得到自己的客戶
    order(client, h["eng"], number="B-9", customer="其他客戶", sales_id=ids["sue"])
    assert {c["customer"] for c in ok(client.get("/api/sales-orders/customers", headers=h["sam"]))} == {"大成精機"}
    assert {c["customer"] for c in ok(client.get("/api/sales-orders/customers", headers=h["eng"]))} == {"大成精機", "其他客戶"}
    assert [u["id"] for u in ok(client.get("/api/sales-orders/sales-people", headers=h["sam"]))] == [ids["sam"]]
    people = ok(client.get("/api/sales-orders/sales-people", headers=h["eng"]))
    assert {u["id"] for u in people if u["is_sales"]} == {ids["sam"], ids["sue"], ids["head"]} and ids["buy"] not in {u["id"] for u in people}
    # 掃描檔
    o = ok(client.post(f"/api/sales-orders/{o['id']}/files", headers=h["eng"], data={"scan": "true"},
                       files={"file": ("藍單.jpg", io.BytesIO(b"\xff\xd8x"), "image/jpeg")}), 201)
    f = o["files"][0]
    assert f["scan"] and f["image"] and f["inline"]
    assert client.get(f"/api/sales-requests/files/{f['id']}", headers=h["sam"]).content == b"\xff\xd8x"
    ok(client.get(f"/api/sales-requests/files/{f['id']}", headers=h["sue"]), 404)
    ok(client.post(f"/api/sales-orders/{o['id']}/files", headers=h["sam"], files={"file": ("a.txt", io.BytesIO(b"x"), "text/plain")}), 403)
    r = client.get("/api/sales-orders/export.xlsx?tab=all", headers=h["sam"])
    from openpyxl import load_workbook

    rows = list(load_workbook(io.BytesIO(r.content)).active.iter_rows(values_only=True))
    assert [x[0] for x in rows] == ["藍單號", "B-1001"]
    # 需求單連訂單：業務只能連自己的，客戶自動帶入
    q = req(client, h["sam"], order_id=o["id"], customer="")
    assert q["customer"] == "大成精機" and q["order"]["number"] == "B-1001"
    req(client, h["sue"], 404, order_id=o["id"])
    assert ok(client.get(f"/api/sales-orders/{o['id']}", headers=h["eng"]))["requests"][0]["id"] == q["id"]


def test_inquiry_prefill_and_running_order(client, admin, team):
    h, ids = team
    q = ok(client.post("/api/inquiries", headers=h["sam"], json={"title": "四軸轉台", "customer": "永進", "quantity": 4}), 201)
    p = ok(client.get(f"/api/sales-orders/prefill?inquiry_id={q['id']}", headers=h["eng"]))
    assert p["customer"] == "永進" and p["sales"]["id"] == ids["sam"] and p["lines"][0]["quantity"] == 4
    # 登錄做到一半的訂單：前面的階段直接算完成，不會一登錄就通知延誤
    o = order(client, h["eng"], sales_id=ids["sam"], ordered_on="2026-10-01", due_on="2026-12-30", stage="assembly", inquiry_id=q["id"])
    assert o["stage"] == "assembly" and [s["status"] for s in o["stages"]][:2] == ["skip", "done"] and o["inquiry"]["id"] == q["id"]
    n = len(inbox(ids["sam"]))
    sync()
    assert len(inbox(ids["sam"])) == n


def test_order_marks_inquiry_won(client, admin, team):
    """由詢價登錄藍單就算接單；之後轉專案，兩邊會指到同一個專案。"""
    h, ids = team
    q = ok(client.post("/api/inquiries", headers=h["sam"], json={"title": "四軸轉台", "customer": "永進", "quantity": 1}), 201)
    with SessionLocal() as db:
        db.get(Inquiry, q["id"]).status = "replied"
        db.commit()
    o = order(client, h["eng"], sales_id=ids["sam"], inquiry_id=q["id"])
    q1 = ok(client.get(f"/api/inquiries/{q['id']}", headers=h["eng"]))
    assert q1["status"] == "won" and q1["project"] is None and q1["can"]["convert"] and q1["can"]["reopen"]
    q2 = ok(client.post(f"/api/inquiries/{q['id']}/convert", headers=h["eng"], json={"code": "P-Q1", "name": "永進轉台"}))
    assert not q2["can"]["convert"] and not q2["can"]["reopen"]
    assert ok(client.get(f"/api/sales-orders/{o['id']}", headers=h["eng"]))["project"]["code"] == "P-Q1"
    r = client.post(f"/api/inquiries/{q['id']}/convert", headers=h["eng"], json={"code": "P-Q2", "name": "x"})
    assert r.status_code == 409 and "已經有專案" in r.json()["detail"]


def test_workload(client, team):
    h, ids = team
    assert client.get("/api/sales-requests/workload", headers=h["eng"]).status_code == 403
    ok(client.post("/api/tasks", headers=h["mgr"], json={
        "title": "畫組立圖", "owner_id": ids["eng"], "due_date": str(TODAY + timedelta(days=3)), "hours": 12}), 201)
    rows = ok(client.get("/api/sales-requests/workload", headers=h["mgr"]))
    eng = next(r for r in rows if r["id"] == ids["eng"])
    assert (eng["open"], eng["hours"], eng["overdue"]) == (1, 12, 0) and eng["last_due"] == str(TODAY + timedelta(days=3))
    assert ids["sam"] not in {r["id"] for r in rows}


def test_cancel_restore_overview(client, team, clock):
    h, ids = team
    o = order(client, h["eng"], sales_id=ids["sam"], due_on="2026-12-11")
    url = f"/api/sales-orders/{o['id']}"
    req(client, h["sam"])
    clock.day = date(2026, 12, 14)
    sync()
    ov = ok(client.get("/api/reports/work-overview", headers=h["mgr"]))
    assert ov["sales"]["waiting"] == 1 and ov["sales"]["orders"][0]["number"] == "B-1001"
    ok(client.post(f"{url}/cancel", headers=h["eng"], json={"text": "x"}), 403)
    ok(client.post(f"{url}/cancel", headers=h["mgr"], json={}), 422)
    ok(client.post(f"{url}/cancel", headers=h["mgr"], json={"text": "客戶取消"}))
    assert any("訂單已取消" in t for t in inbox(ids["sam"]))
    ok(client.put(url, headers=h["mgr"], json={"special": "x", "reason": "x"}), 409)
    assert ok(client.post(f"{url}/restore", headers=h["mgr"]))["status"] == "open"


def test_migration_permissions():
    """更新時依現有職務設定「需求單與訂單」；降級後拿掉。"""
    from alembic import command
    from alembic.config import Config

    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0088")
    groups = table("groups", column("name"), column("description"), column("permissions", JSON))
    cases = {"主管": {"projects": "manage"}, "工程師": {"projects": "edit", "documents": "edit"}, "業務": {"projects": "view", "inquiry": "edit"},
             "採購": {"projects": "view", "parts": "edit"}, "審核群組": {}}
    with engine.begin() as c:
        c.execute(insert(groups), [{"name": n, "description": "", "permissions": p} for n, p in cases.items()])

    def read() -> dict:
        with engine.connect() as c:
            return dict(c.execute(select(groups.c.name, groups.c.permissions).where(groups.c.name.in_(cases))).all())

    command.upgrade(cfg, "head")
    assert {n: p.get("sales") for n, p in read().items()} == {"主管": "manage", "工程師": "edit", "業務": "edit", "採購": None, "審核群組": None}
    command.downgrade(cfg, "0088")
    assert read() == cases
    command.upgrade(cfg, "head")

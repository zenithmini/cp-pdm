"""P44：ECN 生效點與庫存處置。"""

import io
from datetime import timedelta
import sys

import pytest
from openpyxl import load_workbook

from app.services import reports
from tests.p3_helpers import upload
from tests.clock import freeze_today

T = reports.today()


@pytest.fixture(autouse=True)
def _freeze_today(monkeypatch):
    freeze_today(monkeypatch, sys.modules[__name__])


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json()


def me(client, headers):
    return ok(client.get("/api/auth/me", headers=headers))


def notes(client, headers):
    n = ok(client.get("/api/notifications", headers=headers))
    return n["items"] if isinstance(n, dict) else n


def released(client, headers, admin, number, title):
    d = upload(client, headers, number, title, "drawing_2d")
    ok(client.post(f"/api/documents/{d['id']}/release", headers=admin))
    return d


def set_item_cost(number, cost):
    from app.db import SessionLocal
    from app.models import Item

    with SessionLocal() as db:
        db.add(Item(number=number, name="料號", unit_cost=cost, created_by_id=1))
        db.commit()


def setup(client, admin, eng):
    shaft = released(client, eng, admin, "RSH320AB0000", "驅動軸")
    seat = released(client, eng, admin, "RSH320AC0000", "軸承座")
    ecn = ok(client.post("/api/changes/ecn", headers=eng, json={"title": "驅動軸加長 20 mm", "document_ids": [shaft["id"], seat["id"]]}), 201)
    eff = ok(client.get(f"/api/changes/ecn/{ecn['id']}/effectivity", headers=eng))
    items = {i["document"]["title"]: i["id"] for i in eff["items"]}
    return ecn, items


def url(ecn, item=None, tail=""):
    base = f"/api/changes/ecn/{ecn['id']}"
    return f"{base}/items/{item}{tail}" if item else base + tail


def test_effectivity_validation_permissions_and_execute_gate(client, admin, make_user):
    eng = make_user("eng")
    other = make_user("other")
    viewer = make_user("view", role="viewer")
    ecn, items = setup(client, admin, eng)
    shaft = items["驅動軸"]

    put = lambda h, body: client.put(url(ecn, shaft, "/effectivity"), headers=h, json=body)  # noqa: E731
    assert put(eng, {"effectivity": "date"}).status_code == 422
    assert put(eng, {"effectivity": "serial"}).status_code == 422
    assert put(eng, {"effectivity": "whenever"}).status_code == 422
    assert put(viewer, {"effectivity": "immediate"}).status_code == 403
    assert put(other, {"effectivity": "immediate"}).status_code == 403
    s = ok(put(eng, {"effectivity": "serial", "effective_serial": "M-2027-015", "effectivity_note": "從第 15 台起"}))
    it = next(i for i in s["items"] if i["id"] == shaft)
    assert it["effectivity_text"] == "機台序號 M-2027-015 起" and it["effectivity_set"] and s["can_edit"]
    assert ok(client.get(url(ecn, tail="/effectivity"), headers=other))["can_edit"] is False

    # 執行前必須設好生效點
    assert client.put("/api/changes/effectivity/settings", headers=eng, json={"require_before_execute": True}).status_code == 403
    ok(client.put("/api/changes/effectivity/settings", headers=admin, json={"require_before_execute": True}))
    r = client.post(url(ecn, tail="/execute"), headers=eng)
    assert r.status_code == 409 and "RSH320AC0000" in r.json()["detail"]
    ok(put(eng, {"effectivity": "date", "effective_date": str(T + timedelta(days=10))}))
    ok(client.put(url(ecn, items["軸承座"], "/effectivity"), headers=eng, json={"effectivity": "use_up"}))
    # 還沒執行不能標示生效
    assert client.post(url(ecn, shaft, "/effective"), headers=eng).status_code == 409
    ok(client.post(url(ecn, tail="/execute"), headers=eng))
    lst = ok(client.get("/api/changes/ecn", headers=eng))
    row = next(x for x in lst if x["id"] == ecn["id"])
    assert row["effectivity_text"] == f"{T + timedelta(days=10)} 起" and row["effective"] is False


def test_dispositions_cost_done_and_notifications(client, admin, make_user):
    eng = make_user("eng")
    pm = make_user("pm")  # 生管
    other = make_user("other")
    set_item_cost("RSH320AB00", 350)  # 料號＝圖號主體
    ecn, items = setup(client, admin, eng)
    shaft, seat = items["驅動軸"], items["軸承座"]
    pm_id = me(client, pm)["id"]

    add = lambda item, body, h=eng: client.post(url(ecn, item, "/dispositions"), headers=h, json=body)  # noqa: E731
    assert add(shaft, {"location": "shipped", "action": "scrap", "qty": 2}).status_code == 422
    assert add(shaft, {"location": "wip", "action": "return", "qty": 2}).status_code == 422
    assert add(shaft, {"location": "stock", "action": "scrap", "qty": -1}).status_code == 422
    assert add(shaft, {"location": "stock", "action": "scrap"}).status_code == 422
    assert add(shaft, {"location": "stock", "action": "scrap", "qty": 3}, other).status_code == 403

    # 報廢單價自動帶入料號單價
    s = ok(add(shaft, {"location": "stock", "action": "scrap", "qty": 30, "owner_id": pm_id, "due_date": str(T + timedelta(days=3))}), 201)
    d_scrap = s["items"][0]["dispositions"][0]
    assert d_scrap["unit_cost"] == 350 and d_scrap["cost"] == 10500 and s["items"][0]["default_unit_cost"] == 350
    assert any("ECN 處置指派給你" in n["title"] for n in notes(client, pm))
    s = ok(add(shaft, {"location": "wip", "action": "rework", "qty": 5, "extra_cost": 800}), 201)
    s = ok(add(seat, {"location": "shipped", "action": "retrofit", "qty": 2, "extra_cost": 6000, "owner_id": pm_id}), 201)
    s = ok(add(seat, {"location": "stock", "action": "scrap", "qty": 4}), 201)  # 軸承座沒有料號：單價空白
    t = s["totals"]
    assert t["scrap_qty"] == 34 and t["scrap_cost"] == 10500 and t["rework_cost"] == 4000 + 12000
    assert t["cost"] == 26500 and t["rows"] == 4 and t["open"] == 4 and t["missing_cost"] == 1
    seat_scrap = next(d for d in s["items"][1]["dispositions"] if d["action"] == "scrap")
    s = ok(client.put(f"/api/changes/ecn/dispositions/{seat_scrap['id']}", headers=eng, json={"unit_cost": 1200}))
    assert s["totals"]["scrap_cost"] == 10500 + 4800 and s["totals"]["missing_cost"] == 0
    assert client.put(f"/api/changes/ecn/dispositions/{seat_scrap['id']}", headers=eng, json={"action": "retrofit"}).status_code == 422

    # 清單篩選「處置未完成」
    assert [x["id"] for x in ok(client.get("/api/changes/ecn", headers=eng, params={"disposition": "open"}))] == [ecn["id"]]
    assert ok(client.get("/api/changes/ecn", headers=eng))[0]["disposition_open"] == 4

    # 負責人可以標示自己的列完成，別人的不行
    assert len(ok(client.get("/api/changes/dispositions/mine", headers=pm))["items"]) == 2
    ids = [d["id"] for i in s["items"] for d in i["dispositions"]]
    pm_rows = [d["id"] for i in s["items"] for d in i["dispositions"] if d["owner"] and d["owner"]["id"] == pm_id]
    other_rows = [x for x in ids if x not in pm_rows]
    assert client.post(f"/api/changes/ecn/dispositions/{other_rows[0]}/done", headers=pm, json={"done": True}).status_code == 403
    for x in other_rows:
        ok(client.post(f"/api/changes/ecn/dispositions/{x}/done", headers=eng, json={"done": True}))
    for x in pm_rows:  # 負責人完成最後一項：通知 ECN 建立人
        s = ok(client.post(f"/api/changes/ecn/dispositions/{x}/done", headers=pm, json={"done": True}))
    assert ok(client.get("/api/changes/dispositions/mine", headers=pm))["items"] == []
    assert s["ecn"]["disposition_done_at"] and s["totals"]["open"] == 0
    assert any(n["title"].startswith("ECN 處置全部完成") for n in notes(client, eng))
    assert ok(client.get("/api/changes/ecn", headers=eng, params={"disposition": "open"})) == []
    done_row = s["items"][0]["dispositions"][0]
    assert done_row["done_by"]["display_name"] == "Pm"
    # 取消完成：清除全部完成時間
    s = ok(client.post(f"/api/changes/ecn/dispositions/{other_rows[0]}/done", headers=eng, json={"done": False}))
    assert s["ecn"]["disposition_done_at"] is None
    # 刪除
    s = ok(client.delete(f"/api/changes/ecn/dispositions/{other_rows[0]}", headers=eng))
    assert s["totals"]["rows"] == 3 and s["ecn"]["disposition_done_at"]

    # Excel 處置單
    wb = load_workbook(io.BytesIO(client.get(url(ecn, tail="/disposition.xlsx"), headers=other).content))
    assert wb.sheetnames == ["生效點", "舊版處置"]
    assert wb["生效點"].max_row == 3 and wb["舊版處置"].max_row == 5
    assert wb["舊版處置"].cell(row=5, column=1).value == "合計"


def test_reminders_auto_effective_and_erp(client, admin, make_user, monkeypatch):
    eng = make_user("eng")
    pm = make_user("pm")
    key = client.post("/api/api-keys", headers=admin, json={"name": "ERP"}).json()["key"]
    h = {"X-API-Key": key}
    ecn, items = setup(client, admin, eng)
    shaft, seat = items["驅動軸"], items["軸承座"]
    ok(client.put(url(ecn, shaft, "/effectivity"), headers=eng, json={"effectivity": "date", "effective_date": str(T + timedelta(days=2))}))
    ok(client.put(url(ecn, seat, "/effectivity"), headers=eng, json={"effectivity": "serial", "effective_serial": "M-2027-015"}))
    ok(client.post(url(ecn, shaft, "/dispositions"), headers=eng,
                   json={"location": "stock", "action": "scrap", "qty": 30, "unit_cost": 100, "owner_id": me(client, pm)["id"],
                         "due_date": str(T - timedelta(days=2))}), 201)
    ok(client.post(url(ecn, seat, "/dispositions"), headers=eng,
                   json={"location": "wip", "action": "rework", "qty": 5, "extra_cost": 800, "due_date": str(T - timedelta(days=1))}), 201)

    def ecn_events(after=0):
        r = ok(client.get("/api/erp/changes", headers=h, params={"after": after, "limit": 500}))
        return [e for e in r["events"] if "ecn" in e], r["next_after"]

    # 執行前生效點的修改不送 ERP；執行時送 ecn.effectivity
    assert ecn_events()[0] == []
    ok(client.post(url(ecn, tail="/execute"), headers=eng))
    ev, cur = ecn_events()
    assert [e["event"] for e in ev] == ["ecn.effectivity"] and "item" not in ev[0]
    p = ev[0]["ecn"]
    assert p["number"] == ecn["number"] and p["documents"][0]["effectivity"] == "date" and p["documents"][0]["to_revision"]
    assert p["documents"][1]["effective_serial"] == "M-2027-015"
    assert p["documents"][0]["dispositions"] == [{"location": "stock", "action": "scrap", "qty": 30}]
    # 既有料號事件格式不變
    all_ev = ok(client.get("/api/erp/changes", headers=h, params={"limit": 500}))["events"]
    assert all("item" in e for e in all_ev if "ecn" not in e)
    # 執行後修改生效點：再送一筆，並通知處置負責人
    ok(client.put(url(ecn, shaft, "/effectivity"), headers=eng, json={"effectivity": "date", "effective_date": str(T + timedelta(days=1))}))
    ev, cur = ecn_events(cur)
    assert [e["event"] for e in ev] == ["ecn.effectivity"] and ev[0]["ecn"]["documents"][0]["effective_date"] == str(T + timedelta(days=1))
    assert any(n["title"].startswith("ECN 生效點變更") for n in notes(client, pm))
    rows = ok(client.get("/api/erp/outbox", headers=admin, params={"number": ecn["number"]}))["items"]
    assert rows[0]["entity_type"] == "ecn" and rows[0]["name"] == "驅動軸加長 20 mm"

    # 每日提醒：逾期處置通知負責人（沒有負責人時通知 ECN 建立人），同一天不重複
    r1 = ok(client.post("/api/system/deliverable-reminders", headers=admin))
    assert r1["ecn_disposition_overdue"] == 2 and r1["ecn_effective"] == 0
    assert any(n["title"].startswith("ECN 處置逾期") and "逾期 2 天" in n["body"] for n in notes(client, pm))
    assert any(n["title"].startswith("ECN 處置逾期") for n in notes(client, eng))
    assert ok(client.post("/api/system/deliverable-reminders", headers=admin))["ecn_disposition_overdue"] == 0

    # 生效日到了自動標示已生效、送 ecn.effective
    later = T + timedelta(days=1)
    monkeypatch.setattr(reports, "today", lambda: later)
    r2 = ok(client.post("/api/system/deliverable-reminders", headers=admin))
    assert r2["ecn_effective"] == 1 and r2["ecn_disposition_overdue"] == 2  # 隔天再提醒一次
    s = ok(client.get(url(ecn, tail="/effectivity"), headers=eng))
    assert s["items"][0]["effective_at"] and s["items"][1]["effective_at"] is None
    ev, cur = ecn_events(cur)
    assert [e["event"] for e in ev] == ["ecn.effective"]
    assert any(n["title"].startswith("ECN 已生效") for n in notes(client, eng))
    # 序號生效：手動標示
    assert client.post(url(ecn, seat, "/effective"), headers=pm).status_code == 403
    ok(client.post(url(ecn, seat, "/effective"), headers=eng))
    assert client.post(url(ecn, seat, "/effective"), headers=eng).status_code == 409
    assert ok(client.get("/api/changes/ecn", headers=eng))[0]["effective"] is True

    # 報表：全部生效但 ERP 還沒確認
    rep = ok(client.get("/api/changes/dispositions/report", headers=eng))
    assert [x["id"] for x in rep["effective_unacked"]] == [ecn["id"]]
    ids = [e["id"] for e in ecn_events()[0] if e["event"] == "ecn.effective"]
    ok(client.post("/api/erp/changes/ack", headers=h, json={"ids": ids}))
    assert ok(client.get("/api/changes/dispositions/report", headers=eng))["effective_unacked"] == []

    # 提醒開關
    ok(client.put("/api/changes/effectivity/settings", headers=admin, json={"remind_overdue": False}))
    monkeypatch.setattr(reports, "today", lambda: T + timedelta(days=5))
    assert ok(client.post("/api/system/deliverable-reminders", headers=admin))["ecn_disposition_overdue"] == 0


def test_report_and_excel(client, admin, make_user):
    eng = make_user("eng")
    ecn, items = setup(client, admin, eng)
    shaft = items["驅動軸"]
    ok(client.post(url(ecn, shaft, "/dispositions"), headers=eng,
                   json={"location": "stock", "action": "scrap", "qty": 10, "unit_cost": 200, "due_date": str(T - timedelta(days=3))}), 201)
    ok(client.post(url(ecn, shaft, "/dispositions"), headers=eng, json={"location": "shipped", "action": "retrofit", "qty": 1, "extra_cost": 5000}), 201)
    ok(client.post(url(ecn, shaft, "/dispositions"), headers=eng, json={"location": "stock", "action": "use_as_is", "qty": 3}), 201)
    # 還沒執行：不計入報表成本，但未完成處置照列
    rep = ok(client.get("/api/changes/dispositions/report", headers=eng))
    assert rep["top"] == [] and rep["totals"]["scrap_cost"] == 0
    ok(client.put(url(ecn, shaft, "/effectivity"), headers=eng, json={"effectivity": "date", "effective_date": str(T + timedelta(days=20))}))
    ok(client.post(url(ecn, tail="/execute"), headers=eng))
    rep = ok(client.get("/api/changes/dispositions/report", headers=eng))
    assert rep["totals"] == {"scrap_cost": 2000, "rework_cost": 5000, "scrap_qty": 10, "ecns": 1}
    assert rep["months"][-1] == {"month": T.strftime("%Y-%m"), "scrap_cost": 2000, "rework_cost": 5000, "scrap_qty": 10}
    assert len(rep["months"]) >= 6
    assert rep["top"][0]["cost"] == 7000 and rep["top"][0]["number"] == ecn["number"]
    assert {a["action"]: a["cost"] for a in rep["by_action"]} == {"use_as_is": 0, "scrap": 2000, "retrofit": 5000}
    assert len(rep["open"]) == 3 and rep["overdue"] == 1 and rep["open"][0]["overdue_days"] == 3
    assert rep["upcoming"][0]["days"] == 20 and rep["upcoming"][0]["document"].startswith("RSH320AB00")
    assert client.get("/api/changes/dispositions/report", headers=eng, params={"start": str(T), "end": str(T - timedelta(days=1))}).status_code == 422
    wb = load_workbook(io.BytesIO(client.get("/api/changes/dispositions/report.xlsx", headers=eng).content))
    assert wb.sheetnames == ["依月份", "成本最高的 ECN", "未完成處置"]
    assert wb["未完成處置"].max_row == 4


def test_migration_downgrade(client, admin, make_user):
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    eng = make_user("eng")
    ecn, items = setup(client, admin, eng)
    ok(client.post(url(ecn, items["驅動軸"], "/dispositions"), headers=eng, json={"location": "stock", "action": "scrap", "qty": 1}), 201)
    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0036")
    insp = inspect(engine)
    assert "ecn_dispositions" not in insp.get_table_names()
    assert "effectivity" not in {c["name"] for c in insp.get_columns("change_notice_items")}
    assert "disposition_done_at" not in {c["name"] for c in insp.get_columns("change_notices")}
    command.upgrade(cfg, "head")
    assert "ecn_dispositions" in inspect(engine).get_table_names()

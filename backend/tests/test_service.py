"""P77：機台服務履歷與保固（保固規則與提醒、服務工單、更換零件更新組態、現場回報轉單、備品報價、精度校正、客戶簽名、履歷）。"""

import base64
import io
from datetime import date, timedelta
import sys

import pytest
from openpyxl import load_workbook
from PIL import Image

from app.db import SessionLocal, engine
from app.models import Machine
from app.services import reports
from app.services import service as sv
from app.tools import perf_bench
from tests.bom_helpers import part, purchased, put_bom, release
from tests.clock import freeze_today

A = "/api/assembly"
V = "/api/service"
T = reports.today()

FT = [{"title": "精度檢驗", "checks": [{"key": "pos", "label": "定位精度", "kind": "measure", "nominal": 0, "upper": 0.005, "lower": 0},
                                       {"key": "look", "label": "外觀", "kind": "check"}]}]


@pytest.fixture(autouse=True)
def _freeze_today(monkeypatch):
    freeze_today(monkeypatch, sys.modules[__name__])


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json() if r.content else None


def notes(client, h):
    n = ok(client.get("/api/notifications", headers=h))
    return [x["title"] for x in (n["items"] if isinstance(n, dict) else n)]


def uid(client, h):
    return ok(client.get("/api/auth/me", headers=h))["id"]


def new_rev(client, admin, d, fname="b.sldprt"):
    ok(client.post(f"/api/documents/{d['id']}/revise", headers=admin, json={"comment": "改版"}))
    ok(client.post(f"/api/documents/{d['id']}/checkout", headers=admin))
    assert client.post(f"/api/documents/{d['id']}/checkin", headers=admin, files={"file": (fname, b"solid B")}).status_code == 201
    release(client, admin, d["id"])


def model(client, admin):
    """轉台 RT-320：蝸桿組、軸承座 ×2、軸承 ×4；出廠檢驗指導書。"""
    top = part(client, admin, "RSH320AA0000", "轉台 RT-320")
    worm = part(client, admin, "RSH320AB0000", "蝸桿組")
    seat = part(client, admin, "RSH320AC0000", "軸承座")
    brg = purchased(client, admin, "BRG-6204ZZ", "深溝滾珠軸承")
    alt = purchased(client, admin, "BRG-6204DDU", "深溝滾珠軸承（接觸式密封）")
    assert put_bom(client, admin, top["id"], [{"child_document_id": worm["id"], "quantity": 1},
                                              {"child_document_id": seat["id"], "quantity": 2},
                                              {"child_part_id": brg["id"], "quantity": 4}]).status_code == 200
    for d in (worm, seat, top):
        release(client, admin, d["id"])
    wi = ok(client.post(f"{A}/instructions", headers=admin, json={"document_id": top["id"], "kind": "final_test"}), 201)
    ok(client.put(f"{A}/instructions/{wi['id']}", headers=admin, json={"steps": FT}))
    ok(client.post(f"{A}/instructions/{wi['id']}/release", headers=admin))
    return top, worm, seat, brg, alt


def machine(client, h, serial, top, shipped_on=None, status="shipped"):
    """出貨機台：先以今天出貨建立（組態凍結需要當時已發行），再把出貨日改回過去。"""
    body = {"serial": serial, "model_document_id": top["id"], "status": status, "customer": "精密機械公司"}
    m = ok(client.post("/api/machines", headers=h, json=body), 201)
    if shipped_on:
        with SessionLocal() as db:
            db.get(Machine, m["id"]).shipped_on = shipped_on
            db.commit()
    return m


def run_ft(client, h, rec_id, pos):
    ok(client.post(f"{A}/records/{rec_id}/entries", headers=h, json={"step_seq": 1, "key": "pos", "value": pos}))
    ok(client.post(f"{A}/records/{rec_id}/entries", headers=h, json={"step_seq": 1, "key": "look", "result": "pass"}))
    ok(client.post(f"{A}/records/{rec_id}/steps/1/done", headers=h))
    return ok(client.post(f"{A}/records/{rec_id}/complete", headers=h, json={}))


def png() -> str:
    buf = io.BytesIO()
    Image.new("RGB", (40, 20), "white").save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def jpg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), "gray").save(buf, "JPEG")
    return buf.getvalue()


# ---------------------------------------------------------------- 保固


def test_warranty_rules_override_and_reminders(client, admin, make_user):
    eng = make_user("eng")
    vw = make_user("vw", role="viewer")
    top, *_ = model(client, admin)
    machine(client, eng, "RT-001", top, T - timedelta(days=100))
    machine(client, eng, "RT-002", top, T - timedelta(days=350))  # 系統預設 12 個月：剩 15 天
    machine(client, eng, "RT-003", top, status="building")

    w = ok(client.get(f"{V}/machines/RT-001", headers=vw))["warranty"]
    assert w["source"] == "default" and w["months"] == 12 and w["state"] == "active"
    assert w["end"] == (sv.add_months(T - timedelta(days=100), 12) - timedelta(days=1)).isoformat()
    assert ok(client.get(f"{V}/machines/RT-003", headers=vw))["warranty"]["state"] == "none"
    assert ok(client.get(f"{V}/machines/RT-002", headers=vw))["warranty"]["state"] == "expiring"

    # 月底邊界
    assert sv.add_months(date(2027, 1, 31), 1) == date(2027, 2, 28) and sv.add_months(date(2027, 11, 30), 3) == date(2028, 2, 29)

    # 機種規則：18 個月、驗收日起算
    assert client.put(f"{V}/models/{top['id']}/warranty", headers=vw, json={"months": 18}).status_code == 403
    assert client.put(f"{V}/models/{top['id']}/warranty", headers=eng, json={"months": 200}).status_code == 422
    p = ok(client.put(f"{V}/models/{top['id']}/warranty", headers=eng, json={"months": 18, "basis": "accepted", "note": "合約"}))
    assert p["defined"] and p["months"] == 18
    w = ok(client.get(f"{V}/machines/RT-001", headers=vw))["warranty"]
    assert w["source"] == "policy" and w["note"]  # 還沒驗收：暫用出貨日
    ok(client.put(f"{V}/machines/RT-001/warranty", headers=eng, json={"accepted_on": (T - timedelta(days=60)).isoformat()}))
    w = ok(client.get(f"{V}/machines/RT-001", headers=vw))["warranty"]
    assert w["start"] == (T - timedelta(days=60)).isoformat() and not w["note"]

    # 個別覆寫要寫原因
    assert client.put(f"{V}/machines/RT-001/warranty", headers=eng, json={"warranty_until": "2030-01-01"}).status_code == 422
    assert client.put(f"{V}/machines/RT-001/warranty", headers=vw, json={"warranty_until": "2030-01-01", "warranty_note": "x"}).status_code == 403
    ok(client.put(f"{V}/machines/RT-001/warranty", headers=eng, json={"warranty_until": "2030-01-01", "warranty_note": "延長保固"}))
    w = ok(client.get(f"{V}/machines/RT-001", headers=vw))["warranty"]
    assert w["source"] == "override" and w["end"] == "2030-01-01" and w["override_note"] == "延長保固"

    # 清除規則 → 回系統預設；RT-002 仍即將到期
    ok(client.put(f"{V}/models/{top['id']}/warranty", headers=eng, json={"clear": True}))
    rows = ok(client.get(f"{V}/warranties", headers=vw, params={"state": "expiring"}))
    left = (sv.add_months(T - timedelta(days=350), 12) - timedelta(days=1) - T).days
    assert [r["machine"]["serial"] for r in rows] == ["RT-002"] and rows[0]["days_left"] == left

    # 提醒：系統預設通知管理員，只發一次；設定服務群組後通知群組
    assert client.put(f"{V}/settings", headers=eng, json={"months": 12}).status_code == 403
    assert client.put(f"{V}/settings", headers=admin, json={"remind_days": 999}).status_code == 422
    with SessionLocal() as db:
        assert sv.send_reminders(db)["warranty_expiring"] == 1
        db.commit()
        assert sv.send_reminders(db)["warranty_expiring"] == 0
        db.commit()
    assert any("保固即將到期：RT-002" in t for t in notes(client, admin))
    assert ok(client.get("/api/dashboard/me", headers=admin))["counts"]["warranty_expiring"] == 1
    assert ok(client.get("/api/dashboard/me", headers=vw))["counts"]["warranty_expiring"] == 0


# ---------------------------------------------------------------- 工單、更換零件、ECN 改裝、報價


def test_order_lifecycle_parts_retrofit_quote(client, admin, make_user):
    eng = make_user("eng")
    tech = make_user("tech", role="viewer")
    other = make_user("other", role="viewer")
    top, worm, seat, brg, alt = model(client, admin)
    m = machine(client, eng, "RT-010", top, T - timedelta(days=500))  # 保固外

    # ECN：軸承座改版，已出貨機台要回收改裝
    ecn = ok(client.post("/api/changes/ecn", headers=eng, json={"title": "軸承座加厚", "document_ids": [seat["id"]]}), 201)
    eff = ok(client.get(f"/api/changes/ecn/{ecn['id']}/effectivity", headers=eng))
    item = eff["items"][0]["id"]
    ok(client.post(f"/api/changes/ecn/{ecn['id']}/items/{item}/dispositions", headers=eng,
                   json={"location": "shipped", "action": "retrofit", "qty": 1, "extra_cost": 0}), 201)
    ok(client.post(f"/api/changes/ecn/{ecn['id']}/execute", headers=eng))
    ok(client.post(f"/api/documents/{seat['id']}/checkout", headers=admin))
    assert client.post(f"/api/documents/{seat['id']}/checkin", headers=admin, files={"file": ("b.sldprt", b"solid B")}).status_code == 201
    release(client, admin, seat["id"])
    d = ok(client.get(f"/api/machines/{m['id']}", headers=eng))
    assert d["pending_retrofits"] == 1

    # 建立：檢視者不行；指派通知
    body = {"serial": "RT-010", "type": "repair", "problem": "分度異音", "assignee_id": uid(client, tech),
            "scheduled_on": (T - timedelta(days=1)).isoformat()}
    assert client.post(f"{V}/orders", headers=tech, json=body).status_code == 403
    assert client.post(f"{V}/orders", headers=eng, json={**body, "problem": " "}).status_code == 422
    o = ok(client.post(f"{V}/orders", headers=eng, json=body))
    assert o["number"].startswith("SV-") and o["status"] == "open" and o["in_warranty"] is False and o["can_work"]
    assert any("服務工單指派給你" in t for t in notes(client, tech))
    assert ok(client.get("/api/dashboard/me", headers=tech))["counts"]["service_assigned"] == 1
    oid = o["id"]

    # 被指派的檢視者可以處理；其他檢視者不行
    assert client.post(f"{V}/orders/{oid}/start", headers=other).status_code == 403
    o = ok(client.post(f"{V}/orders/{oid}/start", headers=tech))
    assert o["status"] == "in_progress" and o["started_at"]
    assert client.put(f"{V}/orders/{oid}", headers=tech, json={"assignee_id": None}).status_code == 403

    # 逾期提醒一次
    with SessionLocal() as db:
        assert sv.send_reminders(db)["service_overdue"] == 1
        db.commit()
        assert sv.send_reminders(db)["service_overdue"] == 0
        db.commit()
    assert any("服務工單逾期" in t for t in notes(client, tech))

    # 更換零件：軸承座換 01 版、軸承換替代料、蝸桿組同料號更換（保固內不計價）
    cfg = {c["number"][:12]: c for c in o["config"]}
    seat_ln, brg_ln, worm_ln = cfg["RSH320AC0000"], cfg["BRG-6204ZZ"], cfg["RSH320AB0000"]
    assert client.post(f"{V}/orders/{oid}/parts", headers=tech, json={"config_line_id": seat_ln["id"], "new_revision": "09"}).status_code == 422
    ok(client.post(f"{V}/orders/{oid}/parts", headers=tech, json={"config_line_id": seat_ln["id"], "quantity": 2}))
    assert client.post(f"{V}/orders/{oid}/parts", headers=tech, json={"config_line_id": seat_ln["id"]}).status_code == 409
    ok(client.post(f"{V}/orders/{oid}/parts", headers=tech, json={"config_line_id": brg_ln["id"], "part_id": alt["id"], "quantity": 4}))
    o = ok(client.post(f"{V}/orders/{oid}/parts", headers=tech, json={"config_line_id": worm_ln["id"], "chargeable": False}))
    parts = {p["number"][:10]: p for p in o["parts"]}
    assert parts["RSH320AC00"]["change"] == "00 版 → 01 版" and parts["RSH320AC00"]["chargeable"]
    assert parts["BRG-6204DD"]["change"] == "BRG-6204ZZ → BRG-6204DDU（替代料）"
    assert parts["RSH320AB00"]["change"] == "同料號更換" and not parts["RSH320AB00"]["chargeable"]

    # 照片、簽名
    o = ok(client.post(f"{V}/orders/{oid}/photos", headers=tech, files={"file": ("a.jpg", jpg(), "image/jpeg")}, data={"caption": "拆解"}))
    assert len(o["photos"]) == 1
    assert client.get(o["photos"][0]["url"], headers=other).headers["content-type"] == "image/jpeg"
    bad = {"signer": "王經理", "data_url": "data:image/png;base64,AAAA"}
    assert client.post(f"{V}/orders/{oid}/signature", headers=tech, json=bad).status_code == 422
    assert client.post(f"{V}/orders/{oid}/signature", headers=tech, json={"signer": "", "data_url": png()}).status_code == 422
    o = ok(client.post(f"{V}/orders/{oid}/signature", headers=tech, json={"signer": "王經理", "data_url": png()}))
    assert o["customer_signer"] == "王經理" and client.get(o["signature_url"], headers=eng).content.startswith(b"\x89PNG")

    # 完成：要有處理內容；寫入組態、ECN 改裝自動完成
    assert client.post(f"{V}/orders/{oid}/complete", headers=tech, json={}).status_code == 422
    ok(client.put(f"{V}/orders/{oid}", headers=tech, json={"cause": "軸承磨耗", "action": "更換軸承座與軸承", "labor_hours": 3.5}))
    o = ok(client.post(f"{V}/orders/{oid}/complete", headers=tech, json={}))
    assert o["status"] == "done" and all(p["applied"] for p in o["parts"]) and parts and o["parts"][0]["retrofits"] == 1
    assert client.put(f"{V}/orders/{oid}", headers=eng, json={"action": "x"}).status_code == 409
    d = ok(client.get(f"/api/machines/{m['id']}", headers=eng))
    byn = {ln["number"][:10]: ln for ln in d["lines"]}
    assert byn["RSH320AC00"]["revision"] == "01" and "BRG-6204DD" in byn and d["pending_retrofits"] == 0
    assert any("服務工單已完成" in t for t in notes(client, eng))

    # 報價：只帶計價零件；只能開一次
    assert client.post(f"{V}/orders/{oid}/quote", headers=tech).status_code == 403
    o = ok(client.post(f"{V}/orders/{oid}/quote", headers=eng))
    q = ok(client.get(f"/api/spare-quotes/{o['quote']['id']}", headers=eng))
    assert sorted(ln["number"][:10] for ln in q["lines"]) == ["BRG-6204DD", "RSH320AC00"] and q["customer"] == "精密機械公司"
    assert client.post(f"{V}/orders/{oid}/quote", headers=eng).status_code == 409

    # 重新開啟：限管理員、要原因；組態與改裝還原
    assert client.post(f"{V}/orders/{oid}/reopen", headers=eng, json={"reason": "x"}).status_code == 403
    assert client.post(f"{V}/orders/{oid}/reopen", headers=admin, json={}).status_code == 422
    o = ok(client.post(f"{V}/orders/{oid}/reopen", headers=admin, json={"reason": "零件退回"}))
    assert o["status"] == "in_progress" and not any(p["applied"] for p in o["parts"])
    d = ok(client.get(f"/api/machines/{m['id']}", headers=eng))
    byn = {ln["number"][:10]: ln for ln in d["lines"]}
    assert byn["RSH320AC00"]["revision"] == "00" and "BRG-6204ZZ" in byn and d["pending_retrofits"] == 1
    o = ok(client.post(f"{V}/orders/{oid}/complete", headers=tech, json={}))

    # 清單篩選、作廢
    o2 = ok(client.post(f"{V}/orders", headers=eng, json={"serial": "RT-010", "type": "maintenance", "problem": "年度保養"}))
    assert client.post(f"{V}/orders/{o2['id']}/cancel", headers=eng, json={}).status_code == 422
    ok(client.post(f"{V}/orders/{o2['id']}/cancel", headers=eng, json={"reason": "客戶延期"}))
    assert [x["number"] for x in ok(client.get(f"{V}/orders", headers=eng, params={"status": "done"}))] == [o["number"]]
    assert len(ok(client.get(f"{V}/orders", headers=eng, params={"q": "保養"}))) == 1
    assert ok(client.get(f"{V}/orders", headers=tech, params={"mine": True}))[0]["number"] == o["number"]
    assert ok(client.get("/api/dashboard/me", headers=tech))["counts"]["service_assigned"] == 0

    # 履歷與 Excel
    h = ok(client.get(f"{V}/machines/RT-010/history", headers=other))
    kinds = {e["kind"] for e in h}
    assert {"service_open", "service_done", "retrofit", "freeze", "shipped"} <= kinds
    r = client.get(f"{V}/machines/RT-010/history.xlsx", headers=other)
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["服務履歷", "服務工單", "更換零件"] and wb["更換零件"].max_row == 4


# ---------------------------------------------------------------- 現場回報轉工單


def test_field_report_to_order(client, admin, make_user):
    eng = make_user("eng")
    top, worm, *_ = model(client, admin)
    machine(client, eng, "RT-020", top, T - timedelta(days=30))
    vers = ok(client.get(f"/api/documents/{worm['id']}/versions", headers=admin))
    token = vers[-1]["qr_token"]
    client.cookies.clear()
    form = {"category": "dimension", "description": "蝸桿背隙過大", "name": "陳師傅", "contact": "0912-345678", "machine_serial": "RT-020"}
    r = ok(client.post(f"/api/qr/{token}/reports", data=form, files={"photos": ("p.jpg", jpg(), "image/jpeg")}), 201)
    rid = next(x["id"] for x in (lambda v: v["items"] if isinstance(v, dict) else v)(ok(client.get("/api/field-reports", headers=eng)))
               if x["number"] == r["number"])
    mv = ok(client.get(f"{V}/machines/RT-020", headers=eng))
    assert [x["id"] for x in mv["open_reports"]] == [rid]

    o = ok(client.post(f"{V}/orders/from-report/{rid}", headers=eng, json={}))
    assert o["field_report"]["id"] == rid and o["in_warranty"] and "蝸桿背隙過大" in o["problem"]
    assert len(o["photos"]) == len(ok(client.get(f"/api/field-reports/{rid}", headers=eng)).get("photos", []))
    assert client.post(f"{V}/orders/from-report/{rid}", headers=eng, json={}).status_code == 409
    assert ok(client.get(f"{V}/machines/RT-020", headers=eng))["open_reports"] == []

    # 保固判斷可改，但要原因；計價跟著變
    assert client.put(f"{V}/orders/{o['id']}", headers=eng, json={"in_warranty": False}).status_code == 422
    o = ok(client.put(f"{V}/orders/{o['id']}", headers=eng, json={"in_warranty": False, "warranty_reason": "人為碰撞"}))
    assert o["in_warranty"] is False and o["warranty_reason"] == "人為碰撞"

    ok(client.put(f"{V}/orders/{o['id']}", headers=eng, json={"action": "調整蝸桿中心距"}))
    ok(client.post(f"{V}/orders/{o['id']}/complete", headers=eng, json={"resolve_report": True}))
    fr = ok(client.get(f"/api/field-reports/{rid}", headers=eng))
    assert fr["status"] == "resolved" and "服務工單" in fr["resolution"]
    assert any("調整蝸桿中心距" in x["body"] for x in fr["replies"])


# ---------------------------------------------------------------- 精度校正


def test_calibration_twice_and_compare(client, admin, make_user):
    eng = make_user("eng")
    top, *_ = model(client, admin)
    m = machine(client, eng, "RT-030", top, T - timedelta(days=30))
    fac = ok(client.post(f"{A}/records", headers=eng, json={"machine_id": m["id"], "document_id": top["id"], "kind": "final_test"}), 201)
    run_ft(client, eng, fac["id"], 0.003)
    assert client.post(f"{A}/records", headers=eng, json={"machine_id": m["id"], "document_id": top["id"], "kind": "calibration"}).status_code == 422

    o = ok(client.post(f"{V}/orders", headers=eng, json={"serial": "RT-030", "type": "repair", "problem": "x"}))
    assert client.post(f"{V}/orders/{o['id']}/calibration", headers=eng).status_code == 409

    vals = []
    for pos in (0.004, 0.0045):
        o = ok(client.post(f"{V}/orders", headers=eng, json={"serial": "RT-030", "type": "calibration", "problem": "年度精度校正"}))
        rec = ok(client.post(f"{V}/orders/{o['id']}/calibration", headers=eng))
        assert rec["kind"] == "calibration" and rec["id"] != fac["id"]
        assert ok(client.post(f"{V}/orders/{o['id']}/calibration", headers=eng))["id"] == rec["id"]
        ok(client.put(f"{V}/orders/{o['id']}", headers=eng, json={"action": "校正完成"}))
        assert client.post(f"{V}/orders/{o['id']}/complete", headers=eng, json={}).status_code == 409
        run_ft(client, eng, rec["id"], pos)
        o = ok(client.post(f"{V}/orders/{o['id']}/complete", headers=eng, json={}))
        rows = {r["label"]: r for r in o["calibration"]["rows"]}
        assert rows["定位精度"]["factory"] == 0.003 and rows["定位精度"]["now"] == pos
        assert abs(rows["定位精度"]["diff"] - (pos - 0.003)) < 1e-9
        vals.append(rec["id"])
    assert len(set(vals)) == 2

    # 組裝紀錄狀態只看出廠紀錄（slot 0）
    st = ok(client.get(f"{A}/machines/RT-030", headers=eng))
    assert st is not None
    h = ok(client.get(f"{V}/machines/RT-030/history", headers=eng))
    assert sum(1 for e in h if e["kind"] == "record" and "精度校正" in e["title"]) == 2


# ---------------------------------------------------------------- 效能與 migration


def test_history_query_count(client, admin, make_user):
    eng = make_user("eng")
    top, *_ = model(client, admin)
    machine(client, eng, "RT-040", top, T - timedelta(days=30))

    counter = perf_bench.QueryCounter(engine)
    try:
        def count():
            with counter.capture():
                ok(client.get(f"{V}/machines/RT-040/history", headers=eng))
                ok(client.get(f"{V}/machines/RT-040", headers=eng))
            return len(counter.items)

        ok(client.post(f"{V}/orders", headers=eng, json={"serial": "RT-040", "problem": "a"}))
        base = count()
        for i in range(5):
            ok(client.post(f"{V}/orders", headers=eng, json={"serial": "RT-040", "problem": f"b{i}"}))
        assert count() <= base + 2, base
    finally:
        counter.close()


def test_migration_downgrade(client, admin, make_user):
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.main import ALEMBIC_INI

    eng = make_user("eng")
    top, *_ = model(client, admin)
    machine(client, eng, "RT-050", top, T)
    ok(client.post(f"{V}/orders", headers=eng, json={"serial": "RT-050", "problem": "a"}))
    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0060")
    insp = inspect(engine)
    assert "service_orders" not in insp.get_table_names() and "warranty_policies" not in insp.get_table_names()
    assert "warranty_until" not in {c["name"] for c in insp.get_columns("machines")}
    assert "slot" not in {c["name"] for c in insp.get_columns("assembly_records")}
    command.upgrade(cfg, "head")
    assert "service_orders" in inspect(engine).get_table_names()
    with SessionLocal() as db:
        assert db.query(Machine).count() == 1

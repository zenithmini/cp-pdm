"""P101：潤滑與油品管理（油品主檔、機種潤滑點、判定、換油到期、組裝／出貨／服務串接、提醒、報告）。"""

import io
from datetime import date, timedelta

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader

from app.db import SessionLocal
from app.models import Machine, Notification, ServiceOrder
from app.services import lubrication as lb
from tests.p3_helpers import make_group
from tests.test_ship_docs import A, finish_records, machine, make_wi, sec, setup
from tests.test_thermal import LUB

P = "/api/lube"
SD = "/api/ship-docs"


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json() if r.content else None


def oils(client, h):
    alt = ok(client.post(f"{P}/oils", headers=h, json={"code": "gl220b", "name": "齒輪油 B", "category": "gear", "vg": 220,
                                                         "maker": "B 公司", "model": "G220"}), 201)
    gear = ok(client.post(f"{P}/oils", headers=h, json={"code": "GL220", "name": "凸輪箱齒輪油", "category": "gear", "vg": 220, "nu100": 19,
                                                          "maker": "A 公司", "model": "Gear 220", "alternates": [alt["id"]]}), 201)
    grease = ok(client.post(f"{P}/oils", headers=h, json={"code": "GR2", "name": "主軸承油脂", "category": "grease", "nlgi": "2",
                                                            "base": "pao", "nu40": 100}), 201)
    return gear, alt, grease


def spec(gear, grease):
    cam = lb.default_point("cam", "凸輪箱", "cambox", gear["id"])
    cam["checks"]["viscosity"]["required"] = True
    brg = {**lb.default_point("brg", "主軸承", "bearing", grease["id"]), "months": 6, "hours": None}
    return {"points": [cam, brg], "hours_per_day": 8, "note": ""}


def test_evaluate_and_iso():
    assert lb.parse_iso("18/16/13") == [18, 16, 13]
    assert lb.iso_over("19/16/13", "18/16/13") and not lb.iso_over("17/15/12", "18/16/13")
    assert lb.iso_over("17/14", "18/16/13") is True  # 兩段代碼從右邊對齊：17 > 16
    pt = {**lb.default_point("cam", "凸輪箱", "cambox", 1), "oil": {"id": 1, "nu40": 220, "alternates": [2]}}

    class Oil:
        def __init__(self, i, code="X", nu40=220.0):
            self.id, self.code, self.name, self.vg, self.nlgi, self.nu40 = i, code, "油", 220, "", nu40

    # 出貨加注：指定油品 → 合格；替代品沒寫說明 → 未完成；其他油品 → 不合格；沒填量 → 未完成
    assert lb.evaluate(pt, "ship", "filled", Oil(1), 1, 2.0, "", {})[1] == "pass"
    res, j = lb.evaluate(pt, "ship", "filled", Oil(2), 2, 2.0, "", {})
    assert j == "incomplete" and res["_missing"] == ["替代品說明"] and res["fill"]["match"] == "alternate"
    assert lb.evaluate(pt, "ship", "filled", Oil(2), 2, 2.0, "原廠缺貨", {})[1] == "pass"
    assert lb.evaluate(pt, "ship", "filled", Oil(9), 9, 2.0, "", {})[1] == "fail"
    assert lb.evaluate(pt, "ship", "filled", Oil(1), 1, None, "", {})[1] == "incomplete"
    # 回廠檢查：必填外觀、漏油沒填 → 未完成；選填的污染、黏度沒填不判定
    res, j = lb.evaluate(pt, "service", "checked", None, None, None, "", {})
    assert j == "incomplete" and res["_missing"] == ["外觀與油位", "漏油"]
    good = lb.clean_data({"color": "dark", "level": "ok", "leak": False, "iso": "17/15/12", "metal": "slight", "nu40": 210})
    res, j = lb.evaluate(pt, "service", "checked", None, None, None, "", good)
    assert j == "pass" and res["viscosity"]["change"] == pytest.approx(-4.5) and "變深" in res["appearance"]["notes"][0]
    for bad in ({"color": "milky"}, {"level": "low"}, {"iso": "20/18/15"}, {"metal": "much"}, {"nu40": 250}, {"leak": True, "seal": "TC30x47x7"}):
        res, j = lb.evaluate(pt, "service", "checked", None, None, None, "", lb.clean_data({**good, **bad}))
        assert j == "fail", bad
    assert res["leak"]["seal"] == "TC30x47x7"
    # 停用檢查項目 → 不判定也不必填
    off = {**pt, "checks": {**pt["checks"], "leak": {"enabled": False, "required": False}}}
    assert "漏油" not in lb.evaluate(off, "service", "checked", None, None, None, "", {})[0]["_missing"]
    with pytest.raises(Exception):
        lb.clean_data({"iso": "18-16-13"})
    with pytest.raises(Exception):
        lb.clean_data({"color": "blue"})


def test_oils_spec_validation(client, admin, make_user):
    eng = make_user("eng")
    viewer = make_user("vw", role="viewer")
    top, *_ = setup(client, admin)
    assert client.post(f"{P}/oils", headers=viewer, json={"code": "X", "name": "x", "vg": 32}).status_code == 403
    for bad in ({"code": "", "name": "x", "vg": 32}, {"code": "A B", "name": "x", "vg": 32}, {"code": "X1", "name": "", "vg": 32},
                {"code": "X1", "name": "x"}, {"code": "X1", "name": "x", "category": "grease"},
                {"code": "X1", "name": "x", "vg": 32, "nu100": 40}, {"code": "X1", "name": "x", "vg": 32, "alternates": [99999]}):
        assert client.post(f"{P}/oils", headers=eng, json=bad).status_code == 422, bad
    gear, alt, grease = oils(client, eng)
    assert alt["code"] == "GL220B" and gear["nu40"] == 220 and gear["alternate_names"] == [] and grease["category_label"] == "油脂"
    assert client.post(f"{P}/oils", headers=eng, json={"code": "GL220", "name": "重複", "vg": 220}).status_code == 409
    assert client.put(f"{P}/oils/{gear['id']}", headers=eng, json={**gear, "alternates": [gear["id"]]}).status_code == 422
    lst = ok(client.get(f"{P}/oils", headers=viewer))["items"]
    assert [o["code"] for o in lst] == ["GL220", "GL220B", "GR2"] and lst[0]["alternate_names"] == ["GL220B"]
    ok(client.put(f"{P}/oils/{alt['id']}", headers=eng, json={**alt, "active": False}))
    assert len(ok(client.get(f"{P}/oils", headers=viewer, params={"active": True}))["items"]) == 2
    # P62 潤滑選定計算可帶入黏度等級
    ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "lubrication", "inputs": LUB}))
    assert ok(client.get(f"{P}/calcs", headers=eng))["items"][0]["vg"] == 22

    assert ok(client.get(f"{P}/specs/{top['id']}", headers=viewer))["spec"] is None
    d = ok(client.get(f"{P}/specs/{top['id']}/defaults", headers=viewer))
    assert d["points"][0]["oil_id"] == gear["id"]
    sp = spec(gear, grease)
    for bad in ({"points": []}, {"points": [sp["points"][0]] * 2}, {"points": [{**sp["points"][0], "oil_id": None}]},
                {"points": [{**sp["points"][0], "oil_id": 99999}]}, {"points": [{**sp["points"][0], "months": None, "hours": None}]},
                {"points": [{**sp["points"][0], "qty": 0}]}, {"points": [{**sp["points"][0], "unit": "加侖"}]},
                {"points": sp["points"], "hours_per_day": 30},
                {"points": [{**sp["points"][0], "checks": {"contamination": {"enabled": True, "iso_max": "abc"}}}]}):
        assert client.put(f"{P}/specs/{top['id']}", headers=eng, json=bad).status_code == 422, bad
    assert client.put(f"{P}/specs/{top['id']}", headers=viewer, json=sp).status_code == 403
    out = ok(client.put(f"{P}/specs/{top['id']}", headers=eng, json=sp))
    assert out["spec"]["rev"] == 1 and out["spec"]["points"][0]["oil"]["code"] == "GL220" and out["spec"]["points"][1]["hours"] is None
    assert ok(client.get(f"{P}/meta", headers=viewer))["parts"]["cambox"] == "凸輪箱"


def _ship(client, admin, m, d: date):
    """直接把機台設成過去某天出貨（經 API 出貨會凍結組態，要求當時已有發行版）。"""
    db = SessionLocal()
    try:
        mm = db.get(Machine, m["id"])
        mm.status, mm.shipped_on = "shipped", d
        db.commit()
    finally:
        db.close()


def test_due_first_come(client, admin, make_user):
    eng = make_user("eng")
    top, *_ = setup(client, admin)
    gear, _alt, grease = oils(client, eng)
    sp = spec(gear, grease)
    ok(client.put(f"{P}/specs/{top['id']}", headers=eng, json=sp))
    m = machine(client, admin, top)
    db = SessionLocal()
    try:
        mm = db.get(Machine, m["id"])
        assert all(d["state"] == "none" for d in lb.due(db, mm))  # 還沒出貨
    finally:
        db.close()
    shipped = lb.today() - timedelta(days=40)
    _ship(client, admin, m, shipped)
    db = SessionLocal()
    try:
        mm = db.get(Machine, m["id"])
        cam, brg = lb.due(db, mm)
        # 凸輪箱：首次換油 500 h、每天 8 h → 63 天；12 個月 → 時數先到
        assert cam["by"] == "hours" and cam["first_change"] and cam["due_hours"] == 500
        assert cam["due_date"] == (shipped + timedelta(days=63)).isoformat() and cam["state"] == "due_soon"
        # 主軸承只有月數
        assert brg["by"] == "time" and brg["due_date"] == lb._add_months(shipped, 6).isoformat() and brg["due_hours"] is None
        assert lb.due(db, mm, on=shipped + timedelta(days=70))[0]["state"] == "overdue"
    finally:
        db.close()
    # 換油紀錄（運轉時數讀值 600 h，10 天前）→ 基準更新為 600 h、改用 4000 h 週期；讀值外推每日時數
    r = ok(client.post(f"/api/machines/{m['id']}/lube", headers=eng, json={"kind": "change", "run_hours": 600,
                                                                          "done_on": (lb.today() - timedelta(days=10)).isoformat()}), 201)
    assert r["kind"] == "change" and r["items"][0]["action"] == "changed"
    assert client.post(f"{P}/{r['id']}/accept", headers=eng, json={}).status_code == 422  # 還沒填任何潤滑點
    ok(client.put(f"{P}/{r['id']}/items/cam", headers=eng, json={"action": "changed", "oil_id": gear["id"], "qty": 2, "lot": "L-01"}))
    r = ok(client.post(f"{P}/{r['id']}/accept", headers=eng, json={}))
    assert r["status"] == "accepted"
    db = SessionLocal()
    try:
        mm = db.get(Machine, m["id"])
        cam, brg = lb.due(db, mm)
        rate = 600 / 30
        assert cam["base_hours"] == 600 and cam["due_hours"] == 4600 and not cam["first_change"]
        exp_hours = date.fromisoformat(cam["base_date"]) + timedelta(days=int(-(-4000 // rate)))
        exp_time = lb._add_months(date.fromisoformat(cam["base_date"]), 12)
        assert cam["due_date"] == min(exp_hours, exp_time).isoformat() and cam["est_hours"] == pytest.approx(600 + rate * 10, abs=1)
        assert brg["base_record"] is None  # 主軸承沒換，仍以出貨日為基準
        assert lb.hour_rate([(date(2027, 1, 1), 0.0)], 16) == 16
    finally:
        db.close()


def test_flow_assembly_ship_service(client, admin, make_user):
    eng = make_user("eng")
    viewer = make_user("vw", role="viewer")
    make_user("qa2")
    top, outline, worm, manual = setup(client, admin)
    m = machine(client, admin, top)
    gear, alt, grease = oils(client, eng)
    r = client.post(f"/api/machines/{m['id']}/lube", headers=eng, json={})
    assert r.status_code == 422 and "潤滑點" in r.json()["detail"]
    v = ok(client.get(f"{SD}/machines/{m['serial']}", headers=viewer))
    assert sec(v, "lube")["status"] == "warn"
    ok(client.put(f"{P}/specs/{top['id']}", headers=eng, json=spec(gear, grease)))
    assert sec(ok(client.get(f"{SD}/machines/{m['serial']}", headers=viewer)), "lube")["status"] == "incomplete"

    # 組裝檢查項「潤滑加注」
    make_wi(client, admin, top["id"], [{"title": "加注潤滑油", "checks": [{"key": "lb", "label": "潤滑加注", "kind": "lube"}]}])
    rec = ok(client.post(f"{A}/records", headers=eng, json={"machine_id": m["id"], "document_id": top["id"], "kind": "assembly"}), 201)
    assert client.post(f"{A}/records/{rec['id']}/entries", headers=eng, json={"step_seq": 1, "key": "lb", "result": "pass"}).status_code == 422
    assert client.post(f"{A}/records/{rec['id']}/steps/1/done", headers=eng).status_code == 422
    x = ok(client.post(f"{A}/records/{rec['id']}/steps/1/lube", headers=eng, params={"key": "lb"}))
    assert x["number"] == "LB-00001" and x["kind"] == "assembly" and len(x["items"]) == 2 and len(x["oils"]) == 3
    assert ok(client.post(f"{A}/records/{rec['id']}/steps/1/lube", headers=eng, params={"key": "lb"}))["id"] == x["id"]
    rid = x["id"]
    pv = ok(client.post(f"{P}/{rid}/preview", headers=viewer, json={"key": "cam", "oil_id": alt["id"], "qty": 2}))
    assert pv["judge"] == "incomplete" and pv["results"]["fill"]["match"] == "alternate"
    assert client.put(f"{P}/{rid}/items/cam", headers=viewer, json={"oil_id": gear["id"], "qty": 2}).status_code == 403
    assert client.put(f"{P}/{rid}/items/cam", headers=eng, json={"action": "changed", "oil_id": gear["id"], "qty": 2}).status_code == 422
    ok(client.put(f"{P}/{rid}/items/cam", headers=eng, json={"oil_id": gear["id"], "qty": 2, "lot": "GL-2701"}))
    r = client.post(f"{P}/{rid}/accept", headers=eng, json={})
    assert r.status_code == 422 and "主軸承" in r.json()["detail"]
    x = ok(client.put(f"{P}/{rid}/items/brg", headers=eng, json={"oil_id": grease["id"], "qty": 10, "lot": "GR-88"}))
    assert x["judge"] == "pass"
    ok(client.post(f"{P}/{rid}/accept", headers=eng, json={}))
    a = ok(client.get(f"{A}/records/{rec['id']}", headers=eng))
    e = a["steps"][0]["checks"][0]["entry"]
    assert e["result"] == "pass" and "LB-00001" in e["text"] and "GL220 2 L（批號 GL-2701）" in e["text"]
    ok(client.post(f"{P}/{rid}/reopen", headers=eng, json={"reason": "批號寫錯"}))
    assert ok(client.get(f"{A}/records/{rec['id']}", headers=eng))["steps"][0]["checks"][0]["entry"] is None
    ok(client.post(f"{P}/{rid}/accept", headers=eng, json={}))
    ok(client.post(f"{A}/records/{rec['id']}/steps/1/done", headers=eng))
    ok(client.post(f"{A}/records/{rec['id']}/complete", headers=eng, json={}))

    # 出貨文件包：區段 ok，PDF 合併加注紀錄與潤滑保養表
    ok(client.post(f"/api/machines/{m['id']}/freeze", headers=admin, json={}))
    finish_records(client, admin, m["id"], top, worm)
    v = ok(client.get(f"{SD}/machines/{m['serial']}", headers=viewer))
    assert sec(v, "lube")["status"] == "ok" and sec(v, "lube")["record_id"] == rid
    p = ok(client.post(f"{SD}/packages", headers=admin, json={"serial": m["serial"]}), 201)
    p = ok(client.post(f"{SD}/packages/{p['id']}/approve", headers=admin))
    assert {"潤滑加注紀錄", "潤滑保養表"} <= {c["label"] for c in p["contents"]}
    r = client.get(f"{SD}/packages/{p['id']}/package.pdf", headers=viewer)
    assert {"潤滑加注紀錄", "潤滑保養表"} <= {o.title for o in PdfReader(io.BytesIO(r.content)).outline}

    # 出貨後：到期、提醒（只通知一次）、建立保養工單
    _ship(client, admin, m, lb.today() - timedelta(days=60))
    mv = ok(client.get(f"/api/machines/{m['id']}/lube", headers=viewer))
    assert mv["shipped"] and mv["due"][0]["state"] == "due_soon"
    db = SessionLocal()
    try:
        n0 = db.query(Notification).count()
        assert lb.send_reminders(db)["lube_due"] == 1
        db.commit()
        assert db.query(Notification).count() > n0
        assert lb.send_reminders(db)["lube_due"] == 0
    finally:
        db.close()
    due = ok(client.get(f"{P}/due", headers=viewer))["items"]
    assert [d["key"] for d in due] == ["cam", "brg"] and due[0]["machine"]["serial"] == m["serial"]
    assert load_workbook(io.BytesIO(client.get(f"{P}/due.xlsx", headers=viewer).content)).active.max_row == 3
    so = ok(client.post(f"/api/machines/{m['id']}/lube/maintenance-order", headers=eng), 201)
    db = SessionLocal()
    try:
        o = db.get(ServiceOrder, so["id"])
        assert o.type == "maintenance" and "凸輪箱" in o.problem and "主軸承" not in o.problem
    finally:
        db.close()
    text = "".join(pg.extract_text() for pg in PdfReader(io.BytesIO(client.get(f"/api/machines/{m['id']}/lube/chart.pdf",
                                                                                   headers=viewer).content)).pages)
    assert "潤滑保養表" in text and "GL220" in text and "GL220B" in text and "下次換油" in text

    # 服務工單回廠檢查：黏度變化超標、漏油 → 不合格，品保特採；換油會更新基準
    s = ok(client.post(f"/api/service/orders/{so['id']}/lube", headers=eng))
    assert s["kind"] == "service" and s["items"][0]["action"] == "checked"
    assert ok(client.get(f"/api/service/orders/{so['id']}/lube", headers=viewer))["record"]["id"] == s["id"]
    sid = s["id"]
    s = ok(client.put(f"{P}/{sid}/items/cam", headers=eng, json={"action": "changed", "oil_id": gear["id"], "qty": 2, "data": {
        "color": "dark", "level": "low", "iso": "19/17/14", "metal": "slight", "nu40": 260, "leak": True, "leak_where": "輸出軸",
        "seal": "TC60x80x8"}}))
    c = s["items"][0]
    assert c["judge"] == "fail" and c["results"]["viscosity"]["change"] == pytest.approx(18.2, abs=0.1)
    assert c["results"]["leak"]["seal"] == "TC60x80x8"
    r = client.post(f"{P}/{sid}/accept", headers=eng, json={})
    assert r.status_code == 422 and "主軸承" in r.json()["detail"]
    s = ok(client.put(f"{P}/{sid}/items/brg", headers=eng, json={"data": {"color": "normal", "level": "ok", "leak": False}}))
    assert s["compare"][0]["nu40"] == 260 and s["compare"][0]["ref_nu40"] == 220
    assert "運轉時數" in client.post(f"{P}/{sid}/accept", headers=eng, json={"deviation_note": "x"}).json()["detail"]
    ok(client.put(f"{P}/{sid}", headers=eng, json={"run_hours": 480}))
    assert client.post(f"{P}/{sid}/accept", headers=eng, json={}).status_code == 422
    ok(client.put("/api/ship-docs/settings", headers=admin, json={"qa_group_id": make_group(client, admin, "品保", ["qa2"])["id"]}))
    assert client.post(f"{P}/{sid}/accept", headers=eng, json={"deviation_note": "已換油封"}).status_code == 403
    from tests.conftest import login

    qa = login(client, "qa2", "password123")
    s = ok(client.post(f"{P}/{sid}/accept", headers=qa, json={"deviation_note": "已換油封並換油"}))
    assert s["result"] == "deviation"
    mv = ok(client.get(f"/api/machines/{m['id']}/lube", headers=viewer))
    assert mv["due"][0]["base_hours"] == 480 and mv["due"][0]["due_hours"] == 4480
    assert sec(ok(client.get(f"{SD}/machines/{m['serial']}", headers=viewer)), "lube")["record_id"] == rid

    # 作廢、統計、匯出
    m2 = machine(client, admin, top, "RT-2027-002")
    y = ok(client.post(f"/api/machines/{m2['id']}/lube", headers=eng, json={}), 201)
    assert y["kind"] == "ship"
    assert client.post(f"/api/machines/{m2['id']}/lube", headers=eng, json={"kind": "service"}).status_code == 422
    assert client.post(f"{P}/{y['id']}/cancel", headers=eng, json={"reason": ""}).status_code == 422
    assert ok(client.post(f"{P}/{y['id']}/cancel", headers=eng, json={"reason": "建錯機台"}))["status"] == "cancelled"
    st = ok(client.get(f"{P}/stats", headers=viewer, params={"model_id": top["id"]}))
    cam = st["points"][0]
    assert st["count"] == 2 and st["service"] == 1 and cam["fail"] == 1 and cam["leaks"] == 1 and cam["intervals"] == [480]
    assert load_workbook(io.BytesIO(client.get(f"{P}/stats.xlsx", headers=viewer, params={"model_id": top["id"]}).content)).active.max_row == 5
    assert load_workbook(io.BytesIO(client.get(f"{P}/{sid}/export.xlsx", headers=viewer).content)).sheetnames == ["潤滑紀錄"]
    assert len(ok(client.get(P, headers=viewer, params={"model_id": top["id"], "status": "accepted"}))["items"]) == 2
    text = "".join(pg.extract_text() for pg in PdfReader(io.BytesIO(client.get(f"{P}/{sid}/pdf", headers=viewer).content)).pages)
    assert "潤滑回廠檢查紀錄" in text and "TC60x80x8" in text
    ok(client.put(f"/api/machines/{m['id']}", headers=admin, json={"doc_lang": "en"}))
    text = "".join(pg.extract_text() for pg in PdfReader(io.BytesIO(client.get(f"/api/machines/{m['id']}/lube/chart.pdf",
                                                                                   headers=viewer).content)).pages)
    assert "Lubrication Chart" in text and "Cam Box" in text and "whichever comes first" in text


def test_migration_downgrade_0081():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0081")
    assert "lube_records" not in inspect(engine).get_table_names()
    command.upgrade(cfg, "head")
    assert {"lube_oils", "lube_specs", "lube_records", "lube_record_items"} <= set(inspect(engine).get_table_names())

"""P45：機台序號履歷。"""

import io
from datetime import timedelta
import sys

import pytest
from openpyxl import Workbook, load_workbook

from app.services import reports
from tests.bom_helpers import part, purchased, put_bom, release
from tests.clock import freeze_today

T = reports.today()


@pytest.fixture(autouse=True)
def _freeze_today(monkeypatch):
    freeze_today(monkeypatch, sys.modules[__name__])


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json()


def notes(client, headers):
    n = ok(client.get("/api/notifications", headers=headers))
    return n["items"] if isinstance(n, dict) else n


def line(doc=None, part_=None, qty=1):
    d = {"quantity": qty}
    if doc:
        d["child_document_id"] = doc["id"]
    if part_:
        d["child_part_id"] = part_["id"]
    return d


def model(client, admin):
    """機種「輸送機 CV-320」：驅動軸、軸承座 ×2、軸承 ×4。"""
    top = part(client, admin, "RSH320AA0000", "輸送機 CV-320")
    shaft = part(client, admin, "RSH320AB0000", "驅動軸")
    seat = part(client, admin, "RSH320AC0000", "軸承座")
    brg = purchased(client, admin, "BRG-6204ZZ", "深溝滾珠軸承")
    assert put_bom(client, admin, top["id"], [line(shaft), line(seat, qty=2), line(part_=brg, qty=4)]).status_code == 200
    for d in (shaft, seat, top):
        release(client, admin, d["id"])
    return top, shaft, seat, brg


def machine(client, headers, serial, top, status="shipped", **kw):
    body = {"serial": serial, "model_document_id": top["id"], "status": status, "customer": "大成機械", **kw}
    return ok(client.post("/api/machines", headers=headers, json=body), 201)


def lines_by_number(d):
    return {ln["number"][:10]: ln for ln in d["lines"]}


def test_machine_crud_freeze_and_lag(client, admin, make_user):
    eng = make_user("eng")
    viewer = make_user("view", role="viewer")
    top, shaft, seat, brg = model(client, admin)

    m = machine(client, eng, "M-2027-013", top)
    assert m["status"] == "shipped" and m["shipped_on"] == T.isoformat() and m["config_frozen_at"]
    ls = lines_by_number(m)
    assert len(m["lines"]) == 4 and m["lines"][0]["level"] == 0 and m["config_revision"] == "00"
    assert ls["RSH320AB00"]["revision"] == "00" and ls["RSH320AC00"]["total_quantity"] == 2
    assert next(x for x in m["lines"] if x["kind"] == "part")["total_quantity"] == 4

    assert client.post("/api/machines", headers=eng, json={"serial": "m-2027-013", "model_document_id": top["id"]}).status_code == 409
    assert client.post("/api/machines", headers=viewer, json={"serial": "M-1", "model_document_id": top["id"]}).status_code == 403
    assert client.post("/api/machines", headers=eng, json={"serial": "M-2", "model_document_id": top["id"],
                                                          "built_on": T.isoformat(), "shipped_on": (T - timedelta(days=1)).isoformat()}).status_code == 422
    assert client.post("/api/machines", headers=eng, json={"serial": "M-3", "model_document_id": top["id"],
                                                          "shipped_on": (T + timedelta(days=1)).isoformat()}).status_code == 422

    # 驅動軸改 01 版：已凍結的組態不變，標示落後 1 版
    ok(client.post(f"/api/documents/{shaft['id']}/revise", headers=admin, json={"comment": "加長"}))
    release(client, admin, shaft["id"])
    d = ok(client.get(f"/api/machines/{m['id']}", headers=viewer))
    s = lines_by_number(d)["RSH320AB00"]
    assert s["revision"] == "00" and s["current_revision"] == "01" and s["lag"] == 1 and d["lag_lines"] == 1
    assert d["can_edit"] is False

    # 重新凍結：只有管理員，而且要寫原因
    assert client.post(f"/api/machines/{m['id']}/freeze", headers=eng, json={"reason": "重抓"}).status_code == 403
    assert client.post(f"/api/machines/{m['id']}/freeze", headers=admin, json={"reason": ""}).status_code == 422
    d = ok(client.post(f"/api/machines/{m['id']}/freeze", headers=admin, json={"reason": "出貨前已換新版驅動軸"}))
    assert lines_by_number(d)["RSH320AB00"]["revision"] == "01"
    logs = ok(client.get("/api/audit", headers=admin, params={"action": "machine_freeze"}))
    logs = logs["items"] if isinstance(logs, dict) else logs
    assert any(x["detail"].get("reason") == "出貨前已換新版驅動軸" for x in logs)

    # 組裝中的機台不自動凍結；機種沒有發行版不能凍結
    b = machine(client, eng, "M-2027-014", top, status="building")
    assert b["config_frozen_at"] is None and b["lines"] == []
    draft = part(client, admin, "RSH330AA0000", "輸送機 CV-330")
    x = machine(client, eng, "M-3030-001", draft, status="building")
    r = client.post(f"/api/machines/{x['id']}/freeze", headers=eng, json={})
    assert r.status_code == 409 and "發行版" in r.json()["detail"]
    assert client.put(f"/api/machines/{x['id']}", headers=eng, json={"status": "shipped"}).status_code == 409

    # 清單、篩選、匯出、刪除
    lst = ok(client.get("/api/machines", headers=viewer, params={"status": "shipped"}))
    assert [i["serial"] for i in lst["items"]] == ["M-2027-013"]
    assert {o["full_number"] for o in lst["options"]["models"]} >= {top["full_number"] if "full_number" in top else "RSH320AA0000"}
    resp = client.get("/api/machines/export.xlsx", headers=viewer)
    assert resp.status_code == 200 and load_workbook(io.BytesIO(resp.content))["出貨機台"].max_row == 4
    resp = client.get(f"/api/machines/{m['id']}/export.xlsx", headers=viewer)
    assert load_workbook(io.BytesIO(resp.content)).sheetnames == ["基本資料", "實際組態", "ECN 與改裝", "現場回報"]
    assert client.delete(f"/api/machines/{m['id']}", headers=eng).status_code == 403  # 已出貨只有管理員能刪
    assert client.delete(f"/api/machines/{b['id']}", headers=eng).status_code == 204


def test_ecn_affected_machines_and_retrofit(client, admin, make_user):
    eng = make_user("eng")
    top, shaft, seat, brg = model(client, admin)
    m13 = machine(client, eng, "M-2027-013", top)
    m14 = machine(client, eng, "M-2027-014", top)
    m15 = machine(client, eng, "M-2027-015", top, status="building")
    other = machine(client, eng, "X-001", top)

    ecn = ok(client.post("/api/changes/ecn", headers=eng, json={"title": "軸承座加厚", "document_ids": [seat["id"]]}), 201)
    eff = ok(client.get(f"/api/changes/ecn/{ecn['id']}/effectivity", headers=eng))
    item = eff["items"][0]["id"]
    ok(client.put(f"/api/changes/ecn/{ecn['id']}/items/{item}/effectivity", headers=eng,
                  json={"effectivity": "serial", "effective_serial": "M-2027-015"}))
    ok(client.post(f"/api/changes/ecn/{ecn['id']}/items/{item}/dispositions", headers=eng,
                   json={"location": "shipped", "action": "retrofit", "qty": 2, "extra_cost": 6000}), 201)
    before = ok(client.get(f"/api/changes/ecn/{ecn['id']}/machines", headers=eng))
    assert before["executed"] is False and before["total"] == 0
    ok(client.post(f"/api/changes/ecn/{ecn['id']}/execute", headers=eng))

    r = ok(client.get(f"/api/changes/ecn/{ecn['id']}/machines", headers=eng))
    it = r["items"][0]
    cats = {x["machine"]["serial"]: x["category"] for x in it["rows"]}
    assert cats == {"M-2027-013": "old", "M-2027-014": "old", "X-001": "unknown"}
    assert all(x["retrofit"]["status"] == "pending" for x in it["rows"])
    assert it["warning"] and "3 台" in it["warning"] and it["retrofit"]["pending"] == 3

    # 015 出貨時新版軸承座還沒發行：凍結到舊版，判定不符，也建立改裝紀錄
    d15 = ok(client.put(f"/api/machines/{m15['id']}", headers=eng, json={"status": "shipped"}))
    assert lines_by_number(d15)["RSH320AC00"]["revision"] == "00" and d15["mismatch"] == 1
    r = ok(client.get(f"/api/changes/ecn/{ecn['id']}/machines", headers=eng))
    row15 = next(x for x in r["items"][0]["rows"] if x["machine"]["serial"] == "M-2027-015")
    assert row15["category"] == "mismatch" and row15["retrofit"]["status"] == "pending" and r["mismatch"] == 1

    # 改裝：不需改裝要寫原因；完成後組態版次更新
    rid = {x["machine"]["serial"]: x["retrofit"]["id"] for x in r["items"][0]["rows"]}
    assert client.post(f"/api/machines/retrofits/{rid['X-001']}", headers=eng, json={"status": "not_needed"}).status_code == 422
    ok(client.post(f"/api/machines/retrofits/{rid['X-001']}", headers=eng, json={"status": "not_needed", "note": "客戶已停用"}))
    ok(client.post(f"/api/machines/retrofits/{rid['M-2027-013']}", headers=eng, json={"status": "done"}))
    d13 = ok(client.get(f"/api/machines/{m13['id']}", headers=eng))
    ln = lines_by_number(d13)["RSH320AC00"]
    assert ln["revision"] == "01" and ln["original_revision"] == "00" and ln["replaced_by_ecn"]["number"] == ecn["number"]
    assert d13["ecns"][0]["category"] == "retrofitted" and d13["pending_retrofits"] == 0
    r = ok(client.get(f"/api/changes/ecn/{ecn['id']}/machines", headers=eng))
    assert r["items"][0]["counts"]["retrofitted"] == 1 and r["pending"] == 2
    # 取消完成：版次還原
    ok(client.post(f"/api/machines/retrofits/{rid['M-2027-013']}", headers=eng, json={"status": "pending"}))
    assert lines_by_number(ok(client.get(f"/api/machines/{m13['id']}", headers=eng)))["RSH320AC00"]["revision"] == "00"
    ok(client.post(f"/api/machines/retrofits/{rid['M-2027-013']}", headers=eng, json={"status": "done"}))

    # 使用查詢
    u = ok(client.get("/api/machines/using", headers=eng, params={"document_id": seat["id"]}))
    assert [x["serial"] for x in u["items"]] == ["M-2027-013", "M-2027-014", "M-2027-015", "X-001"]
    assert u["revisions"] == {"00": 3, "01": 1}
    u = ok(client.get("/api/machines/using", headers=eng, params={"document_id": seat["id"], "revision": "01"}))
    assert [x["serial"] for x in u["items"]] == ["M-2027-013"]
    u = ok(client.get("/api/machines/using", headers=eng, params={"part_id": brg["id"]}))
    assert len(u["items"]) == 4 and u["items"][0]["quantity"] == 4

    # 提醒：不符只通知一次；待改裝逾期每天一次
    res = ok(client.post("/api/system/deliverable-reminders", headers=admin))
    assert res["machine_mismatch"] == 1
    assert any(n["title"] == "機台用舊版：M-2027-015" for n in notes(client, eng))
    assert ok(client.post("/api/system/deliverable-reminders", headers=admin))["machine_mismatch"] == 0
    assert res["machine_retrofit_overdue"] == 0
    from app.db import SessionLocal
    from app.models import MachineRetrofit
    from app.models import utcnow as now

    with SessionLocal() as db:
        for x in db.query(MachineRetrofit).all():
            x.created_at = now() - timedelta(days=40)
        db.commit()
    res = ok(client.post("/api/system/deliverable-reminders", headers=admin))
    assert res["machine_retrofit_overdue"] == 2  # 014、015 還在待改裝
    assert any(n["title"] == f"機台改裝逾期：{ecn['number']}" and "M-2027-014、M-2027-015" in n["body"] for n in notes(client, eng))
    assert ok(client.post("/api/system/deliverable-reminders", headers=admin))["machine_retrofit_overdue"] == 0

    # 處理完最後兩台：通知 ECN 建立人
    ok(client.post(f"/api/machines/retrofits/{rid['M-2027-014']}", headers=admin, json={"status": "done"}))
    ok(client.post(f"/api/machines/retrofits/{rid['M-2027-015']}", headers=admin, json={"status": "done"}))
    assert any(n["title"] == f"ECN 機台改裝全部完成：{ecn['number']}" for n in notes(client, eng))
    assert m14 and other


def backdate(days):
    """把目前所有發行時間往前移，模擬機種很早以前就發行。"""
    from app.db import SessionLocal
    from app.models import DocumentVersion

    with SessionLocal() as db:
        for v in db.query(DocumentVersion).all():
            if v.released_at:
                v.released_at = v.released_at - timedelta(days=days)
            v.created_at = v.created_at - timedelta(days=days)
        db.commit()


def test_date_effectivity_and_settings(client, admin, make_user):
    eng = make_user("eng")
    top, shaft, seat, brg = model(client, admin)
    backdate(30)
    early = machine(client, eng, "A-1", top, shipped_on=(T - timedelta(days=10)).isoformat())
    late = machine(client, eng, "A-2", top, shipped_on=T.isoformat())
    ecn = ok(client.post("/api/changes/ecn", headers=eng, json={"title": "驅動軸加長", "document_ids": [shaft["id"]]}), 201)
    item = ok(client.get(f"/api/changes/ecn/{ecn['id']}/effectivity", headers=eng))["items"][0]["id"]
    ok(client.put(f"/api/changes/ecn/{ecn['id']}/items/{item}/effectivity", headers=eng,
                  json={"effectivity": "date", "effective_date": (T - timedelta(days=3)).isoformat()}))
    ok(client.post(f"/api/changes/ecn/{ecn['id']}/execute", headers=eng))
    rows = ok(client.get(f"/api/changes/ecn/{ecn['id']}/machines", headers=eng))["items"][0]
    assert {x["machine"]["serial"]: x["category"] for x in rows["rows"]} == {"A-1": "old", "A-2": "mismatch"}
    assert all(x["retrofit"] is None for x in rows["rows"])  # 沒有回收改裝的處置
    assert "尚未登記已出貨的處置" in rows["warning"]
    assert early and late

    assert client.put("/api/machines/settings", headers=eng, json={"remind": False}).status_code == 403
    assert client.put("/api/machines/settings", headers=admin, json={"remind": True, "retrofit_days": 0}).status_code == 422
    ok(client.put("/api/machines/settings", headers=admin, json={"remind": False, "retrofit_days": 14}))
    assert ok(client.get("/api/machines/settings", headers=eng)) == {"remind": False, "retrofit_days": 14}
    res = ok(client.post("/api/system/deliverable-reminders", headers=admin))
    assert res["machine_mismatch"] == 0


def xlsx(rows):
    wb = Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_import_erp_and_field_reports(client, admin, make_user):
    eng = make_user("eng")
    top, shaft, seat, brg = model(client, admin)
    machine(client, eng, "M-2027-001", top, status="building")
    data = xlsx([
        ["機台出貨清單"],
        ["序號", "機種圖號", "客戶", "訂單", "出貨日", "狀態", "備註"],
        ["M-2027-001", "RSH320AA00", "大成機械", "SO-1", T.isoformat(), "已出貨", ""],
        ["M-2027-002", "RSH320AA0000", "宏達工業", "SO-2", None, "組裝中", "試車中"],
        ["M-2027-002", "RSH320AA00", "宏達工業", "SO-2", None, "組裝中", ""],
        ["M-2027-003", "RSH999ZZ00", "宏達工業", "SO-3", None, "", ""],
        ["M-2027-004", "RSH320AA00", "宏達工業", "SO-4", None, "外借", ""],
    ])
    files = {"file": ("m.xlsx", data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
    p = ok(client.post("/api/machines/import", headers=eng, files=files, data={"commit": "false"}))
    acts = {(r["row"], r["action"]) for r in p["rows"]}
    assert acts == {(3, "update"), (4, "create"), (5, "error"), (6, "error"), (7, "error")}
    assert p["rows"][0]["freeze"] is True and p["counts"] == {"create": 1, "update": 1, "error": 3}
    assert ok(client.get("/api/machines", headers=eng))["items"][0]["status"] == "building"  # 預覽不寫入
    c = ok(client.post("/api/machines/import", headers=eng, files=files, data={"commit": "true"}))
    assert c["committed"] == {"created": 1, "updated": 1, "frozen": 1}
    items = {i["serial"]: i for i in ok(client.get("/api/machines", headers=eng))["items"]}
    assert items["M-2027-001"]["status"] == "shipped" and items["M-2027-001"]["config_frozen_at"]
    assert items["M-2027-002"]["note"] == "試車中"
    assert client.post("/api/machines/import", headers=eng, files={"file": ("x.xlsx", xlsx([["a", "b"]]))}).status_code == 422

    # ERP
    key = client.post("/api/api-keys", headers=admin, json={"name": "ERP"}).json()["key"]
    cad = client.post("/api/api-keys", headers=admin, json={"name": "CAD", "scopes": ["cad_worker"]}).json()["key"]
    body = {"model_number": "RSH320AA00", "customer": "永豐精機", "status": "shipped", "shipped_on": T.isoformat()}
    assert client.put("/api/erp/machines/M-2027-009", headers={"X-API-Key": cad}, json=body).status_code == 403
    e = ok(client.put("/api/erp/machines/M-2027-009", headers={"X-API-Key": key}, json=body), 201)
    assert e["serial"] == "M-2027-009" and e["config_frozen_at"] and len(e["config"]) == 4 and e["config"][0]["revision"] == "00"
    e = ok(client.put("/api/erp/machines/M-2027-009", headers={"X-API-Key": key}, json={"site": "台中廠"}))
    assert e["site"] == "台中廠" and e["customer"] == "永豐精機"
    assert ok(client.get("/api/erp/machines/M-2027-009", headers={"X-API-Key": key}))["model"]["number"] == "RSH320AA00"
    assert client.get("/api/erp/machines/NOPE", headers={"X-API-Key": key}).status_code == 404
    assert client.get("/api/erp/machines/M-2027-009", headers={"X-API-Key": cad}).status_code == 403

    # 現場回報帶機台序號
    vers = ok(client.get(f"/api/documents/{seat['id']}/versions", headers=admin))
    token = vers[-1]["qr_token"]
    client.cookies.clear()
    form = {"category": "dimension", "description": "軸承座螺栓孔偏 1 mm", "name": "陳師傅", "contact": "0912-345678",
            "machine_serial": " m-2027-001 "}
    r1 = ok(client.post(f"/api/qr/{token}/reports", data=form), 201)
    r2 = ok(client.post(f"/api/qr/{token}/reports", data={**form, "machine_serial": "Z-404"}), 201)
    fr = ok(client.get("/api/field-reports", headers=eng))
    fr = fr["items"] if isinstance(fr, dict) else fr
    byn = {x["number"]: x for x in fr}
    assert byn[r1["number"]]["machine"]["serial"] == "M-2027-001"
    assert byn[r2["number"]]["machine"] is None and byn[r2["number"]]["machine_serial_text"] == "Z-404"
    mid = items["M-2027-002"]["id"]
    out = ok(client.put(f"/api/field-reports/{byn[r2['number']]['id']}/machine", headers=eng, json={"machine_id": mid}))
    assert out["machine"]["serial"] == "M-2027-002"
    d = ok(client.get(f"/api/machines/{items['M-2027-001']['id']}", headers=eng))
    assert [x["number"] for x in d["field_reports"]] == [r1["number"]]


def test_migration_downgrade(client, admin, make_user):
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    top, *_ = model(client, admin)
    machine(client, admin, "M-1", top)
    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0037")
    insp = inspect(engine)
    assert "machines" not in insp.get_table_names() and "machine_retrofits" not in insp.get_table_names()
    assert "machine_id" not in {c["name"] for c in insp.get_columns("field_reports")}
    command.upgrade(cfg, "head")
    assert "machine_config_lines" in inspect(engine).get_table_names()

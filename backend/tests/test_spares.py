"""P47：機台備品清單。"""

import io
from datetime import timedelta
import sys

import pytest
from openpyxl import load_workbook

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


def setup_model(client, admin, eng):
    """輸送機 CV-320：驅動軸、軸承 BRG-6204ZZ ×4、皮帶 BLT-1200（預設消耗品）。兩台已出貨。"""
    top = part(client, eng, "RSH320AA0000", "輸送機 CV-320")
    shaft = part(client, eng, "RSH320AB0000", "驅動軸")
    brg = purchased(client, admin, "BRG-6204ZZ", "深溝滾珠軸承")
    ok(client.patch(f"/api/parts/{brg['id']}", headers=admin, json={"unit_price": 120, "lead_time_days": 14}))
    belt = ok(client.post("/api/parts", headers=admin, json={"part_number": "BLT-1200", "name": "輸送皮帶 1200",
                                                             "spare_category": "consumable"}), 201)
    assert put_bom(client, eng, top["id"], [{"child_document_id": shaft["id"], "quantity": 1},
                                            {"child_part_id": brg["id"], "quantity": 4},
                                            {"child_part_id": belt["id"], "quantity": 1, "unit": "條"}]).status_code == 200
    for x in (shaft, top):
        release(client, admin, x["id"])
    ms = {}
    for serial in ("M-2027-001", "M-2027-002"):
        ms[serial] = ok(client.post("/api/machines", headers=admin, json={"serial": serial, "model_document_id": top["id"],
                                                                          "status": "shipped", "customer": "大成機械"}), 201)
    return top, shaft, brg, belt, ms


def add_defs(client, eng, top, shaft, brg, belt):
    return ok(client.post(f"/api/documents/{top['id']}/spares/bulk", headers=eng, json={"items": [
        {"part_id": brg["id"], "category": "wear", "qty_mode": "ratio", "qty_value": 0.5, "interval_months": 12},
        {"part_id": belt["id"], "category": "consumable", "qty_mode": "fixed", "qty_value": 1},
        {"document_id": shaft["id"], "category": "critical", "qty_mode": "fixed", "qty_value": 1},
    ]}))


def test_spare_defs_and_candidates(client, admin, make_user):
    eng = make_user("eng")
    viewer = make_user("view", role="viewer")
    top, shaft, brg, belt, _ = setup_model(client, admin, eng)

    cands = ok(client.get(f"/api/documents/{top['id']}/spares/candidates", headers=eng))
    byn = {c["number"]: c for c in cands}
    assert byn["BLT-1200"]["suggested"] and byn["BLT-1200"]["default_category"] == "consumable"
    assert not byn["BRG-6204ZZ"]["suggested"] and byn["BRG-6204ZZ"]["quantity"] == 4 and byn["RSH320AB00"]["kind"] == "document"
    assert cands[0]["number"] == "BLT-1200"
    assert client.get(f"/api/documents/{shaft['id']}/spares/candidates", headers=eng).status_code == 422  # 沒有 BOM

    assert client.post(f"/api/documents/{top['id']}/spares", headers=viewer, json={"part_id": brg["id"]}).status_code == 403
    assert client.post(f"/api/documents/{top['id']}/spares", headers=eng, json={}).status_code == 422
    assert client.post(f"/api/documents/{top['id']}/spares", headers=eng,
                       json={"part_id": brg["id"], "document_id": shaft["id"]}).status_code == 422
    assert client.post(f"/api/documents/{top['id']}/spares", headers=eng,
                       json={"part_id": brg["id"], "qty_mode": "ratio", "qty_value": 20}).status_code == 422
    assert client.post(f"/api/documents/{top['id']}/spares", headers=eng, json={"part_id": brg["id"], "qty_value": 0}).status_code == 422
    assert client.post(f"/api/documents/{top['id']}/spares", headers=eng, json={"part_id": brg["id"], "category": "x"}).status_code == 422
    assert client.post(f"/api/documents/{top['id']}/spares", headers=eng, json={"document_id": top["id"]}).status_code == 422

    out = add_defs(client, eng, top, shaft, brg, belt)
    assert out["added"] == 3 and [x["number"] for x in out["items"]] == ["RSH320AB00", "BRG-6204ZZ", "BLT-1200"]
    assert out["items"][1]["rule_text"] == "裝用量 × 0.5（進位）" and out["items"][0]["category_label"] == "關鍵備品"
    assert add_defs(client, eng, top, shaft, brg, belt)["added"] == 0
    assert client.post(f"/api/documents/{top['id']}/spares", headers=eng, json={"part_id": brg["id"]}).status_code == 409
    byn = {c["number"]: c for c in ok(client.get(f"/api/documents/{top['id']}/spares/candidates", headers=eng))}
    assert byn["BRG-6204ZZ"]["defined"] and not byn["BLT-1200"]["suggested"]

    belt_def = out["items"][2]["id"]
    items = ok(client.put(f"/api/spares/defs/{belt_def}", headers=eng, json={"qty_value": 2, "note": "一年換一次"}))
    assert next(x for x in items if x["id"] == belt_def)["rule_text"] == "每台 2"
    assert client.put(f"/api/spares/defs/{belt_def}", headers=eng, json={"qty_mode": "ratio", "qty_value": 50}).status_code == 422
    assert len(ok(client.delete(f"/api/spares/defs/{belt_def}", headers=eng))) == 2
    models = ok(client.get(f"/api/parts/{brg['id']}/spare-models", headers=eng))
    assert models == [{"id": top["id"], "number": "RSH320AA00", "title": "輸送機 CV-320", "category": "wear", "category_label": "易損件",
                       "rule_text": "裝用量 × 0.5（進位）"}]
    # 外購件預設備品類別
    p = ok(client.patch(f"/api/parts/{brg['id']}", headers=eng, json={"spare_category": "wear"}))
    assert p["spare_category"] == "wear"
    assert client.patch(f"/api/parts/{brg['id']}", headers=eng, json={"spare_category": "bad"}).status_code == 422


def test_machine_spares_lag_and_eol(client, admin, make_user):
    eng = make_user("eng")
    top, shaft, brg, belt, ms = setup_model(client, admin, eng)
    add_defs(client, eng, top, shaft, brg, belt)
    other = purchased(client, admin, "SNS-E3Z", "光電感測器")
    ok(client.post(f"/api/documents/{top['id']}/spares", headers=eng, json={"part_id": other["id"], "category": "critical"}), 201)
    mid = ms["M-2027-001"]["id"]

    d = ok(client.get(f"/api/machines/{mid}/spares", headers=eng))
    byn = {x["base_number"]: x for x in d["lines"]}
    assert byn["BRG-6204ZZ"]["installed"] == 4 and byn["BRG-6204ZZ"]["quantity"] == 2 and byn["BRG-6204ZZ"]["amount"] == 240
    assert byn["BLT-1200"]["quantity"] == 1 and byn["BLT-1200"]["unit"] == "條" and byn["BLT-1200"]["unit_price"] is None
    assert byn["RSH320AB00"]["revision"] == "00" and byn["RSH320AB00"]["number"] == "RSH320AB0000" and not byn["RSH320AB00"]["lag"]
    assert [x["number"] for x in d["unused"]] == ["SNS-E3Z"] and d["missing_price"] == 2 and d["total"] == 240
    assert d["lines"][0]["category"] == "critical"

    building = ok(client.post("/api/machines", headers=admin, json={"serial": "M-2027-009", "model_document_id": top["id"]}), 201)
    assert client.get(f"/api/machines/{building['id']}/spares", headers=eng).status_code == 409

    # 驅動軸改 01 版：機台仍用 00 版
    ok(client.post(f"/api/documents/{shaft['id']}/revise", headers=admin, json={"comment": "加長"}))
    release(client, admin, shaft["id"])
    byn = {x["base_number"]: x for x in ok(client.get(f"/api/machines/{mid}/spares", headers=eng))["lines"]}
    assert byn["RSH320AB00"]["lag"] and byn["RSH320AB00"]["warnings"] == ["機台用 00 版，最新 01 版"]

    # 軸承即將停產：標示並建議替代料
    alt = purchased(client, admin, "BRG-6204-2RS", "深溝滾珠軸承（雙面橡膠密封）")
    ok(client.post(f"/api/parts/{brg['id']}/alternates", headers=eng, json={"alt_part_id": alt["id"], "compatibility": "drop_in"}), 201)
    ok(client.put(f"/api/parts/{brg['id']}/lifecycle", headers=admin, json={"lifecycle": "eol", "last_buy_date": (T + timedelta(days=60)).isoformat()}))
    byn = {x["base_number"]: x for x in ok(client.get(f"/api/machines/{mid}/spares", headers=eng))["lines"]}
    assert byn["BRG-6204ZZ"]["lifecycle"] == "eol" and byn["BRG-6204ZZ"]["suggest"] == "BRG-6204-2RS"
    assert "即將停產" in byn["BRG-6204ZZ"]["warnings"][0] and "建議改用 BRG-6204-2RS" in byn["BRG-6204ZZ"]["warnings"][0]

    r = client.get(f"/api/machines/{mid}/spares.xlsx", headers=eng)
    ws = load_workbook(io.BytesIO(r.content))["備品清單"]
    assert ws.max_row == 4 and ws["B2"].value == "RSH320AB0000"

    # 停產處理案：備品需求（兩台 × 2）；通知內容帶機種數
    pe = ok(client.get(f"/api/parts/{brg['id']}/eol", headers=eng))
    assert pe["impact"]["counts"]["spare_models"] == 1 and pe["impact"]["counts"]["spare_quantity"] == 4
    assert pe["impact"]["spare_models"][0]["number"] == "RSH320AA00"
    n = next(x for x in notes(client, eng) if x["title"].startswith("外購件即將停產"))
    assert "是 1 個機種的備品" in n["body"]


def test_preview_and_quotes(client, admin, make_user):
    eng = make_user("eng")
    viewer = make_user("view", role="viewer")
    top, shaft, brg, belt, ms = setup_model(client, admin, eng)
    assert client.get("/api/spares/preview", headers=eng, params={"machine_ids": [ms["M-2027-001"]["id"]]}).json()["lines"] == []
    assert client.post("/api/spare-quotes", headers=eng, json={"machine_ids": [ms["M-2027-001"]["id"]]}).status_code == 422
    add_defs(client, eng, top, shaft, brg, belt)
    ok(client.post(f"/api/documents/{shaft['id']}/revise", headers=admin, json={"comment": "加長"}))
    release(client, admin, shaft["id"])
    m3 = ok(client.post("/api/machines", headers=admin, json={"serial": "M-2027-003", "model_document_id": top["id"], "status": "shipped",
                                                             "customer": "大成機械"}), 201)
    ids = [ms["M-2027-001"]["id"], ms["M-2027-002"]["id"], m3["id"]]

    pv = ok(client.get("/api/spares/preview", headers=eng, params={"machine_ids": ids}))
    rows = {(x["number"]): x for x in pv["lines"]}
    assert pv["customer"] == "大成機械" and rows["BRG-6204ZZ"]["quantity"] == 6 and rows["BRG-6204ZZ"]["amount"] == 720
    assert rows["RSH320AB0000"]["quantity"] == 2 and rows["RSH320AB0000"]["machines"] == ["M-2027-001", "M-2027-002"]
    assert rows["RSH320AB0001"]["quantity"] == 1 and rows["RSH320AB0001"]["machines"] == ["M-2027-003"]
    assert client.get("/api/spares/preview", headers=eng, params={"machine_ids": []}).status_code == 422

    assert client.post("/api/spare-quotes", headers=viewer, json={"machine_ids": ids}).status_code == 403
    q = ok(client.post("/api/spare-quotes", headers=eng, json={"machine_ids": ids}), 201)
    assert q["number"] == "SQ-00001" and q["customer"] == "大成機械" and q["status"] == "draft" and q["total"] == 720
    assert q["machine_serials"] == ["M-2027-001", "M-2027-002", "M-2027-003"] and q["line_count"] == 4
    assert any("最新 01 版" in w["message"] for w in q["warnings"])
    qid = q["id"]

    # 草稿可改：改數量與單價、加一列、刪一列
    lines = [{"id": x["id"], "quantity": x["quantity"], "unit_price": x["unit_price"]} for x in q["lines"]]
    belt_line = next(x for x in q["lines"] if x["number"] == "BLT-1200")
    for x in lines:
        if x["id"] == belt_line["id"]:
            x["unit_price"] = 2500
    lines = [x for x in lines if x["id"] != next(y["id"] for y in q["lines"] if y["number"] == "RSH320AB0000")]
    lines.append({"number": "SVC-INSTALL", "name": "到廠更換工資", "quantity": 1, "unit_price": 3000, "unit": "式"})
    q = ok(client.put(f"/api/spare-quotes/{qid}", headers=eng, json={"lines": lines, "valid_until": (T + timedelta(days=30)).isoformat(),
                                                                      "note": "含運"}))
    assert [x["number"] for x in q["lines"]] == ["RSH320AB0001", "BRG-6204ZZ", "BLT-1200", "SVC-INSTALL"]
    assert q["total"] == 720 + 3 * 2500 + 3000 and q["lines"][-1]["kind"] == "manual" and q["valid_until"]
    bad = [dict(lines[0], quantity=0)]
    assert client.put(f"/api/spare-quotes/{qid}", headers=eng, json={"lines": bad}).status_code == 422
    assert client.put(f"/api/spare-quotes/{qid}", headers=eng, json={"lines": [{"id": 99999, "quantity": 1}]}).status_code == 404

    # 狀態流程
    st = lambda s, reason="": client.post(f"/api/spare-quotes/{qid}/status", headers=eng, json={"status": s, "reason": reason})  # noqa: E731
    assert st("ordered").status_code == 409
    assert ok(st("sent"))["status"] == "sent"
    assert client.put(f"/api/spare-quotes/{qid}", headers=eng, json={"note": "x"}).status_code == 409
    assert st("draft").status_code == 422
    q = ok(st("draft", "客戶要加皮帶"))
    assert q["status"] == "draft" and "草稿：客戶要加皮帶" in q["note"]
    ok(st("sent"))
    q = ok(st("ordered"))
    assert q["status"] == "ordered" and q["ordered_at"]
    assert st("cancelled").status_code == 409
    rows = ok(client.get("/api/erp/outbox", headers=admin, params={"number": "SQ-00001"}))["items"]
    assert len(rows) == 1 and rows[0]["event"] == "spare.ordered"
    pl = rows[0]["payload"]
    assert pl["customer"] == "大成機械" and pl["machines"] == ["M-2027-001", "M-2027-002", "M-2027-003"] and len(pl["lines"]) == 4

    r = client.get(f"/api/spare-quotes/{qid}/export.xlsx", headers=eng)
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["報價明細", "提醒"] and wb["報價明細"].cell(6, 9).value == q["total"]

    assert [x["number"] for x in ok(client.get("/api/spare-quotes", headers=eng, params={"machine_id": m3["id"]}))] == ["SQ-00001"]
    assert ok(client.get("/api/spare-quotes", headers=eng, params={"status": "draft"})) == []
    assert [x["number"] for x in ok(client.get("/api/spare-quotes", headers=eng, params={"q": "大成"}))] == ["SQ-00001"]
    audits = ok(client.get("/api/audit", headers=admin, params={"entity_type": "spare_quote", "limit": 50}))
    actions = {a["action"] for a in (audits["items"] if isinstance(audits, dict) else audits)}
    assert {"spare_quote_create", "spare_quote_update", "spare_quote_status"} <= actions


def test_migration_downgrade(client, admin, make_user):
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    eng = make_user("eng")
    top, shaft, brg, belt, ms = setup_model(client, admin, eng)
    add_defs(client, eng, top, shaft, brg, belt)
    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0039")
    insp = inspect(engine)
    assert not {"spare_defs", "spare_quotes", "spare_quote_lines"} & set(insp.get_table_names())
    assert "spare_category" not in {c["name"] for c in insp.get_columns("purchased_parts")}
    command.upgrade(cfg, "head")
    assert "spare_quote_lines" in inspect(engine).get_table_names()

"""P33：材料主檔、熱處理與表面處理、BOM 重量成本彙總。"""

import io

from openpyxl import load_workbook

from tests.bom_helpers import part, purchased, put_bom, release


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json()


def mat(client, headers, code):
    return next(m for m in ok(client.get("/api/materials", headers=headers))["items"] if m["code"] == code)


def opt(client, headers, kind, name):
    return next(o for o in ok(client.get("/api/process-options", headers=headers, params={"kind": kind})) if o["name"] == name)


def item(client, headers, number, **data):
    return ok(client.post("/api/items", headers=headers, json={"number": number, **data}), 201)


def test_materials_crud_and_link(client, admin, make_user):
    eng = make_user("eng")
    viewer = make_user("view", role="viewer")
    data = ok(client.get("/api/materials", headers=viewer))
    assert len(data["items"]) == 14 and "不鏽鋼" in data["categories"]
    s45c = mat(client, viewer, "S45C")
    assert s45c["density"] == 7.85 and s45c["price_per_kg"] is None and s45c["used"] == 0

    assert client.post("/api/materials", headers=viewer, json={"code": "SPCC", "density": 7.85}).status_code == 403
    assert client.post("/api/materials", headers=eng, json={"code": "s45c", "density": 7.85}).status_code == 409
    assert client.post("/api/materials", headers=eng, json={"code": "SPCC"}).status_code == 422
    assert client.post("/api/materials", headers=eng, json={"code": "SPCC", "density": 0}).status_code == 422

    # 料號材質文字：對到代號就改成標準寫法並連結
    part(client, admin, "RSH320AB0000", "主殼")
    part(client, admin, "RSH320AC0000", "蓋板")
    it = item(client, eng, "RSH320AB0000", material=" s45c ")
    assert it["material"] == "S45C" and it["material_ref"]["code"] == "S45C" and it["material_ref"]["density"] == 7.85
    it2 = item(client, eng, "RSH320AC0000", material="spcc")
    assert it2["material"] == "spcc" and it2["material_ref"] is None
    # 新增材料時，既有料號的材質文字順便連結
    spcc = ok(client.post("/api/materials", headers=eng, json={"code": "SPCC", "name": "冷軋鋼板", "category": "碳鋼", "density": 7.85}), 201)
    it2 = client.get(f"/api/items/{it2['id']}", headers=eng).json()
    assert it2["material"] == "SPCC" and it2["material_ref"]["id"] == spcc["id"]
    assert mat(client, eng, "SPCC")["used"] == 1

    # 被用到的材料不能改代號；刪除改為停用；沒用到的直接刪除
    body = {"code": "SPCC-SD", "density": 7.85}
    assert client.put(f"/api/materials/{spcc['id']}", headers=eng, json=body).status_code == 409
    upd = ok(client.put(f"/api/materials/{spcc['id']}", headers=eng, json={"code": "SPCC", "density": 7.86, "price_per_kg": 32}))
    assert upd["density"] == 7.86 and upd["price_per_kg"] == 32
    assert ok(client.delete(f"/api/materials/{spcc['id']}", headers=eng))["result"] == "deactivated"
    assert mat(client, eng, "SPCC")["is_active"] is False
    a7075 = mat(client, eng, "A7075")
    assert ok(client.delete(f"/api/materials/{a7075['id']}", headers=eng))["result"] == "deleted"
    # 材質改成不在主檔的文字時解除連結
    it = ok(client.put(f"/api/items/{it['id']}", headers=eng, json={"material": "FC250"}))
    assert it["material_ref"] is None

    wb = load_workbook(io.BytesIO(client.get("/api/materials/export.xlsx", headers=viewer).content))
    assert wb.sheetnames == ["材料", "熱處理與表面處理"] and wb["材料"].max_row == 15  # 預設 14 筆（P54 加 SWP-A、SWP-B）+ 標題


def test_process_options(client, admin, make_user):
    eng = make_user("eng")
    heat = ok(client.get("/api/process-options", headers=eng, params={"kind": "heat"}))
    assert [o["name"] for o in heat][:2] == ["調質", "高週波淬火"] and len(heat) == 5
    o = ok(client.post("/api/process-options", headers=eng, json={"kind": "surface", "name": "鍍鉻", "price_per_kg": 15}), 201)
    assert o["sort"] == 8
    assert client.post("/api/process-options", headers=eng, json={"kind": "surface", "name": "鍍鉻"}).status_code == 409
    assert client.post("/api/process-options", headers=eng, json={"kind": "paint", "name": "x"}).status_code == 422

    part(client, admin, "RSH320AB0000", "主殼")
    it = item(client, eng, "RSH320AB0000", surface_treatment="鍍鉻", heat_treatment="調質", unit_cost=120)
    assert it["surface_treatment"] == "鍍鉻" and it["unit_cost"] == 120
    # 改名時料號上的文字跟著改
    ok(client.put(f"/api/process-options/{o['id']}", headers=eng, json={"name": "裝飾鍍鉻", "price_per_kg": 15}))
    assert client.get(f"/api/items/{it['id']}", headers=eng).json()["surface_treatment"] == "裝飾鍍鉻"
    assert ok(client.delete(f"/api/process-options/{o['id']}", headers=eng))["result"] == "deactivated"
    nitride = opt(client, eng, "heat", "氮化")
    assert ok(client.delete(f"/api/process-options/{nitride['id']}", headers=eng))["result"] == "deleted"


def test_item_erp_payload(client, admin):
    doc = part(client, admin, "RSH320AB0000", "主殼")
    it = item(client, admin, "RSH320AB0000", material="SUS304", heat_treatment="", surface_treatment="噴砂")
    release(client, admin, doc["id"])
    rows = ok(client.get("/api/erp/outbox", headers=admin))["items"]
    pl = next(r for r in rows if r["number"] == it["number"])["payload"]
    assert pl["material"] == "SUS304" and pl["surface_treatment"] == "噴砂" and pl["heat_treatment"] == ""
    n = len(ok(client.get("/api/erp/outbox", headers=admin))["items"])
    # 只改估價不送 ERP；改表面處理要送
    ok(client.put(f"/api/items/{it['id']}", headers=admin, json={"unit_cost": 50}))
    assert len(ok(client.get("/api/erp/outbox", headers=admin))["items"]) == n
    ok(client.put(f"/api/items/{it['id']}", headers=admin, json={"surface_treatment": "陽極處理"}))
    assert len(ok(client.get("/api/erp/outbox", headers=admin))["items"]) == n + 1


def test_bom_rollup(client, admin, make_user):
    eng = make_user("eng")
    top = part(client, eng, "RSH320AA0000", "輸送機")
    sub = part(client, eng, "RSH320AS0000", "驅動組")
    p1 = part(client, eng, "RSH320AP0000", "傳動軸")
    p2 = part(client, eng, "RSH320AQ0000", "護蓋")
    brg = purchased(client, eng)
    ok(client.patch(f"/api/parts/{brg['id']}", headers=eng, json={"unit_price": 120, "weight": 0.05}))
    motor = purchased(client, eng, "MTR-0750", "減速馬達")
    ok(client.patch(f"/api/parts/{motor['id']}", headers=eng, json={"unit_price": 300, "currency": "USD", "weight": 5}))

    s45c = mat(client, eng, "S45C")
    ok(client.put(f"/api/materials/{s45c['id']}", headers=eng, json={"code": "S45C", "density": 7.85, "price_per_kg": 50}))
    qt = opt(client, eng, "heat", "調質")
    ok(client.put(f"/api/process-options/{qt['id']}", headers=eng, json={"name": "調質", "price_per_kg": 20}))
    item(client, eng, "RSH320AP0000", material="S45C", weight=1.2, heat_treatment="調質", surface_treatment="發黑")
    item(client, eng, "RSH320AS0000", weight=9.0)

    assert put_bom(client, eng, sub["id"], [
        {"child_document_id": p1["id"], "quantity": 3},
        {"child_part_id": brg["id"], "quantity": 4},
    ]).status_code == 200
    assert put_bom(client, eng, top["id"], [
        {"child_document_id": sub["id"], "quantity": 2},
        {"child_document_id": p2["id"], "quantity": 1},
        {"child_part_id": motor["id"], "quantity": 1},
        {"number": "XX-999", "name": "未知零件", "quantity": 1},
    ]).status_code == 200

    r = ok(client.get(f"/api/documents/{top['id']}/bom/rollup", headers=eng))
    s, cover, mtr, unk = r["lines"]
    shaft, bearing = s["children"]
    # 傳動軸：1.2 kg ×（50＋20）= 84；發黑沒有單價不計
    assert shaft["rollup"]["unit_cost"] == 84 and shaft["rollup"]["cost_source"] == "estimate" and "發黑" in shaft["rollup"]["cost_note"]
    assert shaft["total_quantity"] == 6 and shaft["rollup"]["total_weight"] == 7.2
    assert bearing["rollup"]["unit_cost"] == 120 and bearing["rollup"]["total_weight"] == 0.4
    # 驅動組＝子件加總：3×1.2＋4×0.05 = 3.8 kg；3×84＋4×120 = 732
    assert s["rollup"]["unit_weight"] == 3.8 and s["rollup"]["unit_cost"] == 732 and s["rollup"]["weight_source"] == "sum"
    assert s["rollup"]["measured_weight"] == 9.0 and s["rollup"]["weight_partial"] is False
    assert s["rollup"]["total_weight"] == 7.6 and s["rollup"]["total_cost"] == 1464
    assert cover["rollup"]["unit_weight"] is None and mtr["rollup"]["unit_cost"] is None and "USD" in mtr["rollup"]["cost_note"]
    assert r["total_weight"] == 12.6 and r["total_cost"] == 1464 and r["currency"] == "TWD"
    assert r["weight_complete"] is False and r["cost_complete"] is False
    assert [m["reason"] for m in r["missing_weight"]] == ["沒有料號主檔", "BOM 行未對應到文件或外購件"]
    assert [m["number"] for m in r["missing_cost"]] == ["RSH320AQ0000", "MTR-0750", "XX-999"]
    assert r["foreign"] == [{"currency": "USD", "amount": 300}]
    assert r["categories"]["make"] == {"weight": 7.2, "cost": 504, "count": 2}
    assert r["categories"]["buy"] == {"weight": 5.4, "cost": 960, "count": 2}
    assert r["materials"] == [{"material": "S45C", "weight": 7.2, "count": 1, "share": 1.0}]

    # 手填單價優先於估算
    shaft_item = client.get("/api/items", headers=eng, params={"q": "RSH320AP"}).json()["items"][0]
    ok(client.put(f"/api/items/{shaft_item['id']}", headers=eng, json={"unit_cost": 100}))
    r = ok(client.get(f"/api/documents/{top['id']}/bom/rollup", headers=eng))
    assert r["lines"][0]["rollup"]["unit_cost"] == 780 and r["lines"][0]["children"][0]["rollup"]["cost_source"] == "manual"

    wb = load_workbook(io.BytesIO(client.get(f"/api/documents/{top['id']}/bom/rollup.xlsx", headers=eng).content))
    assert wb.sheetnames == ["明細", "分類小計", "材料分佈", "缺資料"]
    rows = list(wb["明細"].iter_rows(values_only=True))
    assert rows[1][2] == "RSH320AS0000" and rows[1][4] == "組立" and rows[-1][11] == 12.6
    assert wb["缺資料"].max_row == 6


def test_migration_downgrade(client, admin):
    from alembic.config import Config
    from sqlalchemy import inspect, text

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    part(client, admin, "RSH320AB0000", "主殼")
    item(client, admin, "RSH320AB0000", material="SUS 304")
    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0026")
    assert "materials" not in inspect(engine).get_table_names()
    assert "weight" not in {c["name"] for c in inspect(engine).get_columns("purchased_parts")}
    with engine.begin() as conn:
        conn.execute(text("UPDATE items SET material = 'sus304'"))
    command.upgrade(cfg, "head")
    with engine.connect() as conn:
        row = conn.execute(text("SELECT i.material, m.code FROM items i JOIN materials m ON m.id = i.material_id")).one()
    assert tuple(row) == ("SUS304", "SUS304")

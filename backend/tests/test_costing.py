"""P52：成本估算與報價 BOM。"""

import io

from openpyxl import load_workbook
from pytest import approx

from tests.bom_helpers import part, purchased, put_bom
from tests.test_model_options import define, setup_model


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json()


def wc(client, h, code):
    return next(w for w in ok(client.get("/api/work-centers", headers=h)) if w["code"] == code)


def set_rate(client, h, code, hourly, setup=None):
    w = wc(client, h, code)
    return ok(client.put(f"/api/work-centers/{w['id']}", headers=h, json={**w, "hourly_rate": hourly, "setup_rate": setup}))


def item(client, h, number, **data):
    return ok(client.post("/api/items", headers=h, json={"number": number, **data}), 201)


def setup(client, admin, eng):
    """輸送機：驅動組 ×2（傳動軸 ×3、軸承 ×4，組裝 30 分）、護蓋（手填 500）、USD 馬達、未對應行；整機組裝換線 60 分、每台 120 分。"""
    top = part(client, eng, "RSH320AA0000", "輸送機")
    sub = part(client, eng, "RSH320AS0000", "驅動組")
    shaft = part(client, eng, "RSH320AP0000", "傳動軸")
    cover = part(client, eng, "RSH320AQ0000", "護蓋")
    brg = purchased(client, eng)
    ok(client.patch(f"/api/parts/{brg['id']}", headers=eng, json={"unit_price": 120}))
    motor = purchased(client, eng, "MTR-0750", "減速馬達")
    ok(client.patch(f"/api/parts/{motor['id']}", headers=eng, json={"unit_price": 300, "currency": "USD"}))
    s45c = next(m for m in ok(client.get("/api/materials", headers=eng))["items"] if m["code"] == "S45C")
    ok(client.put(f"/api/materials/{s45c['id']}", headers=eng, json={"code": "S45C", "density": 7.85, "price_per_kg": 50}))
    qt = next(o for o in ok(client.get("/api/process-options", headers=eng, params={"kind": "heat"})) if o["name"] == "調質")
    ok(client.put(f"/api/process-options/{qt['id']}", headers=eng, json={"name": "調質", "price_per_kg": 20}))
    it = {
        "shaft": item(client, eng, "RSH320AP0000", material="S45C", weight=1.2, heat_treatment="調質"),
        "sub": item(client, eng, "RSH320AS0000"),
        "top": item(client, eng, "RSH320AA0000"),
        "cover": item(client, eng, "RSH320AQ0000", unit_cost=500),
    }
    assert put_bom(client, eng, sub["id"], [
        {"child_document_id": shaft["id"], "quantity": 3},
        {"child_part_id": brg["id"], "quantity": 4},
    ]).status_code == 200
    assert put_bom(client, eng, top["id"], [
        {"child_document_id": sub["id"], "quantity": 2},
        {"child_document_id": cover["id"], "quantity": 1},
        {"child_part_id": motor["id"], "quantity": 1},
        {"number": "XX-999", "name": "未知零件", "quantity": 1},
    ]).status_code == 200
    set_rate(client, admin, "LATHE", 600)
    set_rate(client, admin, "MILL", 800, 400)
    set_rate(client, admin, "ASSY", 500)
    ops = lambda i, rows: ok(client.put(f"/api/items/{it[i]['id']}/operations", headers=eng, json={"operations": rows}))  # noqa: E731
    ops("shaft", [
        {"work_center_id": wc(client, eng, "LATHE")["id"], "description": "車外徑", "setup_min": 30, "cycle_min": 12},
        {"work_center_id": wc(client, eng, "MILL")["id"], "description": "銑鍵槽", "setup_min": 0, "cycle_min": 6},
        {"description": "外圓研磨", "outsourced": True, "outsource_price": 2, "outsource_currency": "USD"},
    ])
    ops("sub", [{"work_center_id": wc(client, eng, "ASSY")["id"], "description": "組裝", "cycle_min": 30}])
    ops("top", [{"work_center_id": wc(client, eng, "ASSY")["id"], "description": "總組立與試車", "setup_min": 60, "cycle_min": 120}])
    return {"top": top, "sub": sub, "shaft": shaft, "cover": cover, "brg": brg, "motor": motor, "items": it}


def test_work_centers_rates_and_operations(client, admin, make_user):
    eng = make_user("eng")
    viewer = make_user("view", role="viewer")
    rows = ok(client.get("/api/work-centers", headers=viewer))
    assert [w["code"] for w in rows] == ["LATHE", "MILL", "MC", "WEDM", "GRIND", "WELD", "BEND", "ASSY"]
    assert rows[-1]["kind"] == "assembly" and rows[0]["hourly_rate"] is None
    # 費率與匯率只有管理員能改
    lathe = rows[0]
    assert client.put(f"/api/work-centers/{lathe['id']}", headers=eng, json={**lathe, "hourly_rate": 600}).status_code == 403
    assert client.post("/api/work-centers", headers=admin, json={"code": "lathe", "name": "x"}).status_code == 409
    assert client.post("/api/work-centers", headers=admin, json={"code": "EDM", "name": "放電", "kind": "x"}).status_code == 422
    assert client.post("/api/work-centers", headers=admin, json={"code": "EDM", "name": "放電", "hourly_rate": -1}).status_code == 422
    edm = ok(client.post("/api/work-centers", headers=admin, json={"code": "edm", "name": "放電加工", "hourly_rate": 900}), 201)
    assert edm["code"] == "EDM" and edm["sort"] == 8
    assert client.put("/api/exchange-rates", headers=eng, json={"rates": [{"currency": "USD", "rate_to_twd": 32}]}).status_code == 403

    x = setup(client, admin, eng)
    shaft_item = x["items"]["shaft"]["id"]
    # 檢視者不能改途程
    assert client.put(f"/api/items/{shaft_item}/operations", headers=viewer, json={"operations": []}).status_code == 403
    bad = {"operations": [{"description": "沒有工作中心"}]}
    assert client.put(f"/api/items/{shaft_item}/operations", headers=eng, json=bad).status_code == 422
    # 一次做 12 件：車床 (30×600/12＋12×600)/60 = 145；銑床 6×800/60 = 80；委外 USD 還沒有匯率
    o = ok(client.get(f"/api/items/{shaft_item}/operations", headers=viewer, params={"units": 12}))
    assert [r["unit_cost"] for r in o["operations"]] == [145, 80, None]
    assert o["complete"] is False and o["missing"] == ["委外單價幣別 USD 沒有匯率"] and o["unit_cost"] == 225
    # 外購件用到 USD 但還沒有匯率，也列出來
    assert ok(client.get("/api/exchange-rates", headers=viewer)) == [{"currency": "USD", "rate_to_twd": None, "updated_at": None, "parts": 1}]
    assert client.put("/api/exchange-rates", headers=admin, json={"rates": [{"currency": "USD", "rate_to_twd": 0}]}).status_code == 422
    two = [{"currency": "usd", "rate_to_twd": 32}, {"currency": "JPY", "rate_to_twd": 0.21}]
    r = ok(client.put("/api/exchange-rates", headers=admin, json={"rates": two}))
    assert [(x["currency"], x["rate_to_twd"]) for x in r] == [("JPY", 0.21), ("USD", 32)]
    o = ok(client.get(f"/api/items/{shaft_item}/operations", headers=viewer, params={"units": 12}))
    assert o["unit_cost"] == 289 and o["complete"] is True
    # 移除 JPY
    r = ok(client.put("/api/exchange-rates", headers=admin, json={"rates": [{"currency": "USD", "rate_to_twd": 32}]}))
    assert [x["currency"] for x in r] == ["USD"]

    # 使用中的工作中心刪除改為停用；沒用到的直接刪除
    lathe = wc(client, admin, "LATHE")
    assert lathe["used"] == 1
    assert ok(client.delete(f"/api/work-centers/{lathe['id']}", headers=admin))["result"] == "deactivated"
    assert wc(client, admin, "LATHE")["is_active"] is False
    assert ok(client.delete(f"/api/work-centers/{edm['id']}", headers=admin))["result"] == "deleted"
    assert client.delete(f"/api/work-centers/{wc(client, admin, 'MC')['id']}", headers=eng).status_code == 403


def test_bom_cost_and_estimate_flow(client, admin, make_user):
    eng = make_user("eng")
    viewer = make_user("view", role="viewer")
    x = setup(client, admin, eng)
    ok(client.put("/api/exchange-rates", headers=admin, json={"rates": [{"currency": "USD", "rate_to_twd": 32}]}))
    tid = x["top"]["id"]

    # 即時試算，批量 2 台
    c = ok(client.get(f"/api/documents/{tid}/bom/cost", headers=viewer, params={"batch_qty": 2}))
    shaft = next(r for r in c["rows"] if r["path"] == "1.1")
    # 傳動軸：材料 1.2×50 = 60、調質 1.2×20 = 24、加工 145＋80＋64 = 289（一批 2 台 × 6 支 = 12 支攤提換線）
    assert shaft["unit"] == {"material": 60, "treatment": 24, "machining": 289, "purchased": 0, "assembly": 0}
    assert shaft["unit_cost"] == 373 and shaft["total_quantity"] == 6 and [o["category"] for o in shaft["ops"]] == ["machining"] * 3
    sub = c["rows"][0]
    # 驅動組：3 支軸＋4 顆軸承＋自己的組裝 30 分 × 500/60 = 250
    assert sub["kind"] == "assy" and sub["own"]["assembly"] == 250 and sub["unit_cost"] == 3 * 373 + 4 * 120 + 250
    cover = next(r for r in c["rows"] if r["path"] == "2")
    assert cover["source"] == "manual" and cover["unit"]["material"] == 500 and cover["ops"] == []
    motor = next(r for r in c["rows"] if r["path"] == "3")
    assert motor["unit"]["purchased"] == 9600 and "USD 300 × 32" in motor["note"]
    # 整機組裝：(60×500/2＋120×500)/60 = 1250
    assert c["top_own"]["assembly"] == 1250
    assert c["direct"] == {"material": 860, "treatment": 144, "machining": 1734, "purchased": 10560, "assembly": 1750}
    assert c["complete"] is False and [m["number"] for m in c["missing"] if m["level"] == "error"] == ["XX-999"]
    assert c["totals"]["direct"] == 15048

    # 建立估算單
    body = {"top_document_id": tid, "customer": "東元食品", "batch_qty": 2, "overhead_pct": 10, "contingency_pct": 5, "margin_pct": 20,
            "adjustments": [{"label": "包裝運費", "amount": 2000}]}
    assert client.post("/api/cost-estimates", headers=viewer, json=body).status_code == 403
    assert client.post("/api/cost-estimates", headers=eng, json={**body, "margin_pct": 100}).status_code == 422
    e = ok(client.post("/api/cost-estimates", headers=eng, json=body), 201)
    assert e["number"].startswith("CE-") and e["number"].endswith("-0001") and e["status"] == "draft"
    assert e["title"].startswith("RSH320AA0000") and e["stale"] == 0 and e["missing_count"] == 1
    s = e["summary"]
    # 直接成本 15048＋2000 = 17048；管銷 1704.8、預備 852.4；總成本 19605.2；售價 ÷ 0.8 = 24506.5
    assert s["direct"] == 17048 and s["categories"]["overhead"] == approx(1704.8) and s["categories"]["contingency"] == approx(852.4)
    assert s["total_cost"] == approx(19605.2) and s["price"] == approx(24506.5) and s["profit"] == approx(4901.3)
    assert s["batch_price"] == approx(49013) and s["share"]["purchased"] == approx(10560 / 19605.2, abs=1e-4)

    # 資料改了：凍結的明細不變，顯示與目前不同；重新計算後一致
    set_rate(client, admin, "MILL", 1000, 400)
    e = ok(client.get(f"/api/cost-estimates/{e['id']}", headers=viewer))
    assert e["stale"] > 0 and e["summary"]["direct"] == 17048
    assert client.post(f"/api/cost-estimates/{e['id']}/recalc", headers=viewer).status_code == 403
    e = ok(client.post(f"/api/cost-estimates/{e['id']}/recalc", headers=eng))
    # 銑床 6×1000/60 = 100，比 80 多 20 × 每台 6 支
    assert e["stale"] == 0 and e["summary"]["direct"] == 17048 + 120

    # 改參數；批量改了要重算換線攤提
    e = ok(client.patch(f"/api/cost-estimates/{e['id']}", headers=eng, json={"batch_qty": 1}))
    assert e["batch_qty"] == 1 and e["summary"]["direct"] > 17168
    e = ok(client.patch(f"/api/cost-estimates/{e['id']}", headers=eng, json={"batch_qty": 2, "adjustments": []}))
    assert e["summary"]["direct"] == 15168 and e["adjustments"] == []

    # 核定只限管理員；核定後不能改、不能刪
    assert client.post(f"/api/cost-estimates/{e['id']}/approve", headers=eng).status_code == 403
    e = ok(client.post(f"/api/cost-estimates/{e['id']}/approve", headers=admin))
    assert e["status"] == "approved" and e["approved_by"]["username"] == "admin" and e["stale"] is None
    assert client.patch(f"/api/cost-estimates/{e['id']}", headers=eng, json={"margin_pct": 30}).status_code == 409
    assert client.delete(f"/api/cost-estimates/{e['id']}", headers=eng).status_code == 409
    assert client.post(f"/api/cost-estimates/{e['id']}/void", headers=eng).status_code == 403

    # 複製成新版：沿用參數，用目前資料重新計算；調整利潤率；改 BOM 數量
    assert put_bom(client, eng, tid, [
        {"child_document_id": x["sub"]["id"], "quantity": 3},
        {"child_document_id": x["cover"]["id"], "quantity": 1},
        {"child_part_id": x["motor"]["id"], "quantity": 1},
    ]).status_code == 200
    b = ok(client.post(f"/api/cost-estimates/{e['id']}/copy", headers=eng))
    assert b["copied_from"]["number"] == e["number"] and b["status"] == "draft" and b["missing_count"] == 0 and b["complete"] is True
    upd = {"margin_pct": 25, "adjustments": [{"label": "安裝試車", "amount": 3000}]}
    b = ok(client.patch(f"/api/cost-estimates/{b['id']}", headers=eng, json=upd))
    assert b["summary"]["price"] == approx(b["summary"]["total_cost"] / 0.75, abs=0.01)
    assert ok(client.get(f"/api/cost-estimates/{e['id']}", headers=viewer))["copies"] == [{"id": b["id"], "number": b["number"], "status": "draft"}]

    # 比較
    cmp = ok(client.get("/api/cost-estimates/compare", headers=viewer, params={"a": e["id"], "b": b["id"]}))
    changes = {r["number"]: r for r in cmp["rows"]}
    assert changes["XX-999"]["change"] == "removed"
    sub_row = next(r for r in cmp["rows"] if r["number"].startswith("RSH320AS0000"))
    assert sub_row["change"] == "quantity" and sub_row["quantity_a"] == 2 and sub_row["quantity_b"] == 3
    shaft_row = next(r for r in cmp["rows"] if r["number"].startswith("RSH320AP0000"))
    assert shaft_row["quantity_a"] == 6 and shaft_row["quantity_b"] == 9 and "quantity" in shaft_row["change"]
    # 批量攤提的件數變多，換線費變少 → 單價也不同
    assert "price" in shaft_row["change"] and shaft_row["unit_b"] < shaft_row["unit_a"]
    assert abs(cmp["rows"][0]["delta"]) >= abs(cmp["rows"][-1]["delta"])
    adj = next(c for c in cmp["categories"] if c["category"] == "adjustment")
    assert adj == {"category": "adjustment", "label": "手動調整", "a": 0, "b": 3000, "delta": 3000}
    assert cmp["delta"]["price"] == approx(b["summary"]["price"] - e["summary"]["price"], abs=0.01)

    # 匯出
    wb = load_workbook(io.BytesIO(client.get(f"/api/cost-estimates/{e['id']}.xlsx", headers=viewer).content))
    assert wb.sheetnames == ["報價摘要", "成本明細", "加工途程", "缺資料"]
    detail = list(wb["成本明細"].iter_rows(values_only=True))
    assert detail[0][8:13] == ("材料", "處理", "加工", "外購", "組裝") and len(detail) == 1 + len(e["rows"])
    route = list(wb["加工途程"].iter_rows(values_only=True))
    assert len(route) == 1 + 3 + 1 + 1 and route[-1][0] == "整機"
    assert wb["缺資料"].max_row == 2
    summary_rows = {r[0]: r[1] for r in wb["報價摘要"].iter_rows(values_only=True) if r and r[0]}
    assert summary_rows["建議售價"] == approx(e["summary"]["price"])
    wb = load_workbook(io.BytesIO(client.get("/api/cost-estimates/compare.xlsx", headers=viewer, params={"a": e["id"], "b": b["id"]}).content))
    assert wb.sheetnames == ["類別差額", "明細差異"]

    # 清單與篩選；草稿可以刪除；管理員可以作廢已核定的
    assert [r["number"] for r in ok(client.get("/api/cost-estimates", headers=viewer, params={"status": "approved"}))] == [e["number"]]
    assert len(ok(client.get("/api/cost-estimates", headers=viewer, params={"q": "東元"}))) == 2
    assert ok(client.post(f"/api/cost-estimates/{e['id']}/void", headers=admin))["status"] == "void"
    assert client.delete(f"/api/cost-estimates/{b['id']}", headers=eng).status_code == 204
    logs = {a["action"] for a in ok(client.get("/api/audit", headers=admin))["items"]}
    assert {"cost_estimate_create", "cost_estimate_recalc", "cost_estimate_approve", "cost_estimate_copy", "cost_estimate_void",
            "cost_estimate_delete", "item_operation_update", "work_center_update", "exchange_rate_update"} <= logs


def test_options_change_cost(client, admin, make_user):
    eng = make_user("eng")
    x = setup_model(client, admin, eng)
    _, v, _ = define(client, eng, x)
    for key, price in (("brg", 100), ("mtr075", 3000), ("mtr15", 5000), ("gb", 2000)):
        ok(client.patch(f"/api/parts/{x[key]['id']}", headers=admin, json={"unit_price": price}))
    tid = x["top"]["id"]
    # 預設配置：0.75 kW；護罩與減速機沒選
    c = ok(client.get(f"/api/documents/{tid}/bom/cost", headers=eng))
    assert c["direct"]["purchased"] == 4 * 100 + 3000 and [o["code"] for o in c["option_snapshot"]] == ["M075"]
    ids = ",".join(str(i) for i in (v["M15"], v["GB90"]))
    c = ok(client.get(f"/api/documents/{tid}/bom/cost", headers=eng, params={"option_value_ids": ids}))
    assert c["direct"]["purchased"] == 4 * 100 + 5000 + 2000
    # 不合規則的配置
    r = client.get(f"/api/documents/{tid}/bom/cost", headers=eng, params={"option_value_ids": str(v["M15"])})
    assert r.status_code == 422 and "需要" in r.json()["detail"]
    e = ok(client.post("/api/cost-estimates", headers=eng, json={"top_document_id": tid, "option_value_ids": [v["M15"], v["GB90"]]}), 201)
    assert [o["code"] for o in e["option_snapshot"]] == ["M15", "GB90"] and e["summary"]["categories"]["purchased"] == 7400
    wb = load_workbook(io.BytesIO(client.get(f"/api/cost-estimates/{e['id']}.xlsx", headers=eng).content))
    assert "1.5 kW" in {r[0]: r[1] for r in wb["報價摘要"].iter_rows(values_only=True) if r and r[0]}["選配"]
    # 沒有選配的整機不能帶選配
    plain = part(client, eng, "RSH320ZZ0000", "治具")
    assert client.get(f"/api/documents/{plain['id']}/bom/cost", headers=eng, params={"option_value_ids": "1"}).status_code == 422


def test_migration_downgrade(client, admin):
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0044")
    assert "cost_estimates" not in inspect(engine).get_table_names()
    command.upgrade(cfg, "head")
    assert {"work_centers", "item_operations", "exchange_rates", "cost_estimates"} <= set(inspect(engine).get_table_names())

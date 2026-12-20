"""P41：標準件與共用件推薦。"""

import io

import pytest
from openpyxl import load_workbook

from app.services.reuse import dims_similarity, item_similarity, name_tokens, spec_numbers
from tests.bom_helpers import put_bom
from tests.p3_helpers import submit
from tests.test_lessons import ok, upload
from tests.test_workflow_p11 import three_steps


def item(client, headers, number, name, material="", spec="", **kw):
    return ok(client.post("/api/items", headers=headers, json={"number": number, "name": name, "material": material, "spec": spec, **kw}), 201)


def part(client, headers, number, name, model_no, **kw):
    return ok(client.post("/api/parts", headers=headers, json={"part_number": number, "name": name, "manufacturer": "NSK", "model_no": model_no, **kw}), 201)


def pref(client, headers, kind, obj_id, preference, note="", alt_number=""):
    path = "items" if kind == "item" else "parts"
    return client.put(f"/api/{path}/{obj_id}/preference", headers=headers, json={"preference": preference, "note": note, "alt_number": alt_number})


def recommend(client, headers, **kw):
    return ok(client.post("/api/reuse/recommend", headers=headers, json=kw))["items"]


@pytest.fixture
def world(client, admin, make_user):
    """輸送機驅動：兩個組立共用傳動軸與軸承；另有相似的傳動軸、兩種軸承座。"""
    u, p = three_steps(client, admin, make_user)
    eng = u["eng"]
    d = {}
    for key, number, title in [("asm1", "RSH320AA0000", "輸送機驅動組立"), ("asm2", "RSH320AG0000", "張力輪組立"),
                               ("shaft1", "RSH320AB0000", "傳動軸"), ("shaft2", "RSH320AC0000", "傳動軸"), ("shaft3", "RSH320AD0000", "傳動軸"),
                               ("seat_a", "RSH320AE0000", "軸承座 A 型"), ("seat_b", "RSH320AF0000", "軸承座 B 型")]:
        d[key] = upload(client, eng, number, doc_type="model_3d", project_id=p["id"], title=title)
    d["shaft1_2d"] = upload(client, eng, "RSH320AB0000", doc_type="drawing_2d", project_id=p["id"], title="傳動軸")
    d["asm1_2d"] = upload(client, eng, "RSH320AA0000", doc_type="drawing_2d", project_id=p["id"], title="輸送機驅動組立")
    it = {
        "shaft1": item(client, eng, "RSH320AB0000", "傳動軸 Ø20×150", "S45C"),
        "shaft2": item(client, eng, "RSH320AC0000", "傳動軸 Ø20×152", "S45C"),
        "shaft3": item(client, eng, "RSH320AD0000", "傳動軸 Ø25×300", "SUS304"),
        "seat_a": item(client, eng, "RSH320AE0000", "軸承座 A 型", "FC250"),
        "seat_b": item(client, eng, "RSH320AF0000", "軸承座 B 型", "FC250"),
    }
    brg = part(client, admin, "BRG-6204ZZ", "深溝滾珠軸承", "6204ZZ")
    brg2 = part(client, admin, "BRG-6204ZZ-2", "深溝滾珠軸承", "6204ZZ")
    ok(put_bom(client, eng, d["asm1"]["id"], [{"find_no": "1", "child_document_id": d["shaft1"]["id"]},
                                               {"find_no": "2", "child_document_id": d["seat_a"]["id"]},
                                               {"find_no": "3", "child_part_id": brg["id"], "quantity": 2}]))
    # 同號的 2D 也有 BOM：上層組立只算一次
    ok(put_bom(client, eng, d["asm1_2d"]["id"], [{"find_no": "1", "child_document_id": d["shaft1"]["id"]}]))
    # 子件指向 2D：和 3D 同一個料號
    ok(put_bom(client, eng, d["asm2"]["id"], [{"find_no": "1", "child_document_id": d["shaft1_2d"]["id"]},
                                               {"find_no": "2", "child_part_id": brg["id"], "quantity": 2}]))
    return u, p, d, it, brg, brg2


def test_similarity_helpers():
    assert spec_numbers("Ø20×150") == [20, 150]
    assert spec_numbers("M10×30") == [10, 30]
    assert spec_numbers("6204ZZ") == [6204]
    assert spec_numbers("L=120") == [120]
    assert spec_numbers("傳動軸 Ø20×150 S45C") == [20, 150]  # 材質代號裡的數字不算尺寸
    assert spec_numbers("軸承座 SUS304 M8", {"SUS304"}) == [8]
    assert dims_similarity([20, 150], [20, 152]) > 0.9 and dims_similarity([20, 150], [25, 300]) < 0.3
    assert dims_similarity([], [1]) is None

    def q(name, mat):
        return {"name": name, "material": mat, "tokens": name_tokens(name), "dims": spec_numbers(name), "sig": None}

    near, reasons = item_similarity(q("傳動軸 Ø20×150", "S45C"), q("傳動軸 Ø20×152", "S45C"))
    assert near > 0.9 and any("同材質" in r for r in reasons)
    other_mat, reasons = item_similarity(q("傳動軸 Ø20×150", "S45C"), q("傳動軸 Ø20×150", "SUS304"))
    assert other_mat < near and any("材質不同" in r for r in reasons)
    far, _ = item_similarity(q("傳動軸 Ø20×150", "S45C"), q("傳動軸 Ø25×300", "S45C"))
    assert far < 0.8
    assert item_similarity(q("墊片 Ø20", "S45C"), q("傳動軸 Ø20", "S45C"))[0] == 0  # 名稱完全不同不推薦


def test_recommend_preference_and_usage(client, admin, world):
    u, p, d, it, brg, brg2 = world
    eng = u["eng"]
    # 使用統計：3D／2D 同號只算一次
    rows = ok(client.get("/api/reuse/usage", headers=eng))
    by = {r["number"]: r for r in rows}
    assert by[it["shaft1"]["number"]]["uses"] == 2 and by[it["shaft1"]["number"]]["projects"] == 1
    assert by["BRG-6204ZZ"]["uses"] == 2 and by["BRG-6204ZZ"]["quantity"] == 4
    assert by[it["seat_a"]["number"]]["uses"] == 1 and by[it["shaft2"]["number"]]["uses"] == 0
    assert rows[0]["uses"] == 2  # 使用次數多的在前

    # 推薦：圖號申請時只有標題
    got = recommend(client, eng, name="傳動軸 Ø20×155 S45C")
    nums = [g["number"] for g in got]
    assert it["shaft1"]["number"] in nums and it["shaft2"]["number"] in nums
    first = got[0]
    assert first["number"] == it["shaft1"]["number"]  # 尺寸相近時，用過的排前面
    assert any("用在 2 個組立" in r for r in first["reasons"]) and first["link"] == f"/documents/{d['shaft1']['id']}"
    assert all(g["number"] != it["seat_a"]["number"] for g in got)  # 名稱不同不列
    shaft3 = next((g for g in got if g["number"] == it["shaft3"]["number"]), None)
    assert shaft3 is None or shaft3["score"] < first["score"]

    # 標記：非管理員不能改；限用要原因；建議料號要存在、不能是自己
    assert pref(client, eng, "part", brg["id"], "preferred").status_code == 403
    ok(pref(client, admin, "part", brg["id"], "preferred", "公司標準軸承"))
    assert pref(client, admin, "item", it["seat_a"]["id"], "restricted").status_code == 422
    assert pref(client, admin, "item", it["seat_a"]["id"], "restricted", "舊型", "NOPE").status_code == 422
    assert pref(client, admin, "item", it["seat_a"]["id"], "restricted", "舊型", it["seat_a"]["number"]).status_code == 422
    r = ok(pref(client, admin, "item", it["seat_a"]["id"], "restricted", "鑄件模具報廢", it["seat_b"]["number"].lower()))
    assert r["preference"] == "restricted" and r["alt_number"] == it["seat_b"]["number"] and r["alt"]["document_id"] == d["seat_b"]["id"]
    # 用到它的組立建立人收到通知
    notes = client.get("/api/notifications", headers=eng).json()
    notes = notes["items"] if isinstance(notes, dict) else notes
    assert any("料號已限用" in n["title"] and it["seat_a"]["number"] in n["title"] for n in notes)

    # 優選件排在一般件前面
    got = recommend(client, eng, name="深溝滾珠軸承 6204ZZ", kind="part")
    assert [g["number"] for g in got[:2]] == ["BRG-6204ZZ", "BRG-6204ZZ-2"] and got[0]["preference"] == "preferred"
    assert any("型號相同" in r for r in got[0]["reasons"])
    # 限用件有標示、帶出建議料號，排在後面
    got = recommend(client, eng, name="軸承座 B 型", kind="item")
    seat = {g["number"]: g for g in got}
    assert seat[it["seat_a"]["number"]]["preference"] == "restricted"
    assert seat[it["seat_a"]["number"]]["alt"]["number"] == it["seat_b"]["number"]
    assert got[0]["number"] == it["seat_b"]["number"]
    # 低於門檻的不列
    assert recommend(client, eng, name="張力彈簧") == []
    # 排除自己（編輯料號時）
    got = recommend(client, eng, name="傳動軸 Ø20×150", material="S45C", exclude_kind="item", exclude_id=it["shaft1"]["id"])
    assert it["shaft1"]["number"] not in [g["number"] for g in got]

    # 外購件依同分類規格推薦
    pc = ok(client.post("/api/part-classes", headers=admin, json={"name": "軸承", "spec_fields": [
        {"key": "bore", "label": "內徑", "type": "number", "unit": "mm"}, {"key": "od", "label": "外徑", "type": "number", "unit": "mm"}]}), 201)
    p1 = part(client, admin, "BRG-6205", "滾珠軸承", "6205", part_class_id=pc["id"], specs={"bore": 25, "od": 52})
    got = recommend(client, eng, name="軸承", kind="part", part_class_id=pc["id"], specs={"bore": 25, "od": 52})
    hit = next(g for g in got if g["id"] == p1["id"])
    assert any("規格接近" in r for r in hit["reasons"])

    # 清單篩選與標記欄位
    items = ok(client.get("/api/items", headers=eng, params={"preference": "restricted"}))["items"]
    assert [i["number"] for i in items] == [it["seat_a"]["number"]] and items[0]["uses"] == 1
    parts = ok(client.get("/api/parts", headers=eng, params={"preference": "preferred"}))["items"]
    assert [x["part_number"] for x in parts] == ["BRG-6204ZZ"] and parts[0]["uses"] == 2
    assert ok(client.get(f"/api/parts/{brg['id']}", headers=eng))["preference_note"] == "公司標準軸承"


def test_bom_annotation_and_submit_check(client, admin, world):
    u, p, d, it, brg, brg2 = world
    eng = u["eng"]
    ok(pref(client, admin, "part", brg["id"], "preferred", "公司標準"))
    ok(pref(client, admin, "item", it["seat_a"]["id"], "restricted", "舊型", it["seat_b"]["number"]))
    # BOM 加料搜尋：優選件在前，帶出標記與使用次數
    found = ok(client.get("/api/bom/items", headers=eng, params={"q": "軸承"}))
    assert found[0]["number"] == "BRG-6204ZZ" and found[0]["preference"] == "preferred" and found[0]["uses"] == 2
    assert found[-1]["preference"] == "restricted" and found[-1]["alt"]["number"] == it["seat_b"]["number"]
    # BOM 顯示標記；存檔含限用件時回傳提醒但不擋
    b = ok(client.get(f"/api/documents/{d['asm1']['id']}/bom", headers=eng))
    prefs = {n["find_no"]: n["preference"] for n in b["lines"]}
    assert prefs == {"1": "normal", "2": "restricted", "3": "preferred"}
    r = ok(put_bom(client, eng, d["asm1"]["id"], [{"find_no": "1", "child_document_id": d["shaft1"]["id"]},
                                                   {"find_no": "2", "child_document_id": d["seat_a"]["id"]}]))
    assert len(r["warnings"]) == 1 and it["seat_b"]["number"] in r["warnings"][0]

    # 送審檢查：預設提示（不擋），precheck 列出
    pc = ok(client.get("/api/reuse/precheck", headers=eng, params={"document_ids": [d["asm1"]["id"], d["asm2"]["id"]]}))
    assert pc["mode"] == "warn" and not pc["blocked"] and [x["document_id"] for x in pc["items"]] == [d["asm1"]["id"]]
    assert ok(client.get("/api/reuse/settings", headers=eng))["restricted_check"] == "warn"
    assert client.put("/api/reuse/settings", headers=eng, json={"restricted_check": "block"}).status_code == 403
    assert client.put("/api/reuse/settings", headers=admin, json={"restricted_check": "block", "min_score": 0.1}).status_code == 422
    ok(client.put("/api/reuse/settings", headers=admin, json={"restricted_check": "block", "min_score": 0.45, "dup_score": 0.8}))
    r = submit(client, eng, d["asm1"]["id"])
    assert r.status_code == 422 and "限用" in r.json()["detail"]
    ok(client.put("/api/reuse/settings", headers=admin, json={"restricted_check": "warn"}))
    assert submit(client, eng, d["asm1"]["id"]).status_code == 201
    # 不檢查時 precheck 不列
    ok(client.put("/api/reuse/settings", headers=admin, json={"restricted_check": "off"}))
    assert ok(client.get("/api/reuse/precheck", headers=eng, params={"document_ids": [d["asm2"]["id"]]}))["enabled"] is False


def test_duplicates_merge_dismiss_and_stats(client, admin, world):
    u, p, d, it, brg, brg2 = world
    eng = u["eng"]
    dup = ok(client.get("/api/reuse/duplicates", headers=eng, params={"kind": "item"}))
    keys = {(x["a"]["number"], x["b"]["number"]) for x in dup}
    pair = (it["shaft1"]["number"], it["shaft2"]["number"])
    assert pair in keys
    assert all(it["shaft3"]["number"] not in k for k in keys)  # 材質、尺寸都不同
    x = next(x for x in dup if (x["a"]["number"], x["b"]["number"]) == pair)
    assert x["suggest_keep"] == "a" and x["a"]["uses"] == 2  # 用得多的保留
    parts = ok(client.get("/api/reuse/duplicates", headers=eng, params={"kind": "part"}))
    assert len(parts) == 1 and parts[0]["a"]["number"] == "BRG-6204ZZ" and "型號相同" in parts[0]["reasons"][0]

    # 合併：限管理員；不保留的料號變成限用並指向保留的料號
    body = {"kind": "item", "a_id": it["shaft2"]["id"], "b_id": it["shaft1"]["id"], "status": "merged", "keep_id": it["shaft1"]["id"]}
    assert client.post("/api/reuse/duplicates/decide", headers=eng, json=body).status_code == 403
    assert client.post("/api/reuse/duplicates/decide", headers=admin, json={**body, "keep_id": None}).status_code == 422
    r = ok(client.post("/api/reuse/duplicates/decide", headers=admin, json=body))
    assert r["pair"]["keep"]["number"] == it["shaft1"]["number"] and r["where_used"] == []
    s2 = ok(client.get(f"/api/items/{it['shaft2']['id']}", headers=eng))
    assert s2["preference"] == "restricted" and s2["alt_number"] == it["shaft1"]["number"] and "重複" in s2["preference_note"]
    assert client.post("/api/reuse/duplicates/decide", headers=admin, json=body).status_code == 409
    keys = {(x["a"]["number"], x["b"]["number"]) for x in ok(client.get("/api/reuse/duplicates", headers=eng))}
    assert pair not in keys

    # 不是重複：之後不再列出；復原後重新出現
    pb = {"kind": "part", "a_id": brg["id"], "b_id": brg2["id"], "status": "dismissed", "note": "不同供應商"}
    pr = ok(client.post("/api/reuse/duplicates/decide", headers=admin, json=pb))["pair"]
    assert ok(client.get("/api/reuse/duplicates", headers=eng, params={"kind": "part"})) == []
    hist = ok(client.get("/api/reuse/decisions", headers=eng))
    assert [h["status"] for h in hist] == ["dismissed", "merged"]
    assert client.delete(f"/api/reuse/decisions/{pr['id']}", headers=eng).status_code == 403
    assert client.delete(f"/api/reuse/decisions/{pr['id']}", headers=admin).status_code == 204
    assert len(ok(client.get("/api/reuse/duplicates", headers=eng, params={"kind": "part"}))) == 1

    # 統計
    ok(pref(client, admin, "part", brg["id"], "preferred", "公司標準"))
    ok(pref(client, admin, "item", it["seat_a"]["id"], "restricted", "舊型", it["seat_b"]["number"]))
    st = ok(client.get("/api/reuse/stats", headers=eng))
    assert st["items"]["total"] == 5 and st["items"]["shared"] == 1 and st["items"]["single"] == 1 and st["items"]["unused"] == 3
    assert st["parts"]["shared"] == 1 and st["preferred_count"] == 1 and st["restricted_count"] == 2
    assert st["bom_lines"] == 6 and st["preferred_lines"] == 2 and st["restricted_lines"] == 1
    assert [b["document_id"] for b in st["restricted_boms"]] == [d["asm1"]["id"]]
    assert {t["number"] for t in st["top"]} == {it["shaft1"]["number"], "BRG-6204ZZ"}
    assert st["projects"][0]["code"] == p["code"] and st["projects"][0]["restricted"] == 1
    assert st["pending_duplicates"] == {"item": 0, "part": 1}
    wb = load_workbook(io.BytesIO(client.get("/api/reuse/stats.xlsx", headers=eng).content))
    assert wb.sheetnames == ["料號使用次數", "重複候選", "含限用件的 BOM"]
    assert wb["含限用件的 BOM"].max_row == 2 and wb["重複候選"].max_row == 2


def test_migration_downgrade():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0033")
    insp = inspect(engine)
    assert "reuse_pairs" not in insp.get_table_names()
    assert "preference" not in {c["name"] for c in insp.get_columns("items")}
    command.upgrade(cfg, "head")
    insp = inspect(engine)
    assert "reuse_pairs" in insp.get_table_names() and "preference" in {c["name"] for c in insp.get_columns("purchased_parts")}

"""P49：相似零件搜尋（零件族與參數、參數範圍搜尋、3D 外形搜尋）。"""

import io
import json

from openpyxl import Workbook, load_workbook

from app.services.ai import similar
from tests.test_ai_index_qa import upload_file
from tests.test_similar import box, cylinder, rotate, stl_ascii, stl_binary


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json()


def fams(client, headers):
    return {f["code"]: f for f in ok(client.get("/api/item-families", headers=headers))["families"]}


def shaft(client, headers, number, title, r=10.0, h=150.0, material="S45C", stl=True):
    """上傳 STL 軸（圓柱，外徑 2r、長 h）並建立料號。"""
    content = stl_binary(cylinder(r, h)) if stl else b"%PDF"
    upload_file(client, headers, number, title, "model_3d" if stl else "drawing_2d", "a.stl" if stl else "a.pdf", content)
    return ok(client.post("/api/items", headers=headers, json={"number": number, "material": material}), 201)


def set_params(client, headers, item, family_id, params):
    return client.put(f"/api/items/{item['id']}/params", headers=headers, json={"family_id": family_id, "params": params})


def test_families(client, admin, make_user):
    eng = make_user("eng")
    f = fams(client, eng)
    assert {"SHAFT", "BUSH", "FLANGE", "PLATE", "BRACKET", "GEAR", "PULLEY"} <= f.keys()
    assert [x["key"] for x in f["SHAFT"]["fields"]] == ["D", "L", "KEY"] and f["SHAFT"]["fields"][0]["bbox"] == 1

    body = {"code": "pin", "name": "銷", "keywords": "銷、定位銷 , 插銷",
            "fields": [{"key": "D", "label": "直徑", "unit": "mm", "type": "number", "required": True, "bbox": 1},
                       {"key": "L", "label": "長度", "type": "number", "bbox": 0},
                       {"key": "TYPE", "label": "型式", "type": "select", "options": ["直銷", "錐銷"]}]}
    assert client.post("/api/item-families", headers=eng, json=body).status_code == 403
    pin = ok(client.post("/api/item-families", headers=admin, json=body), 201)
    assert pin["code"] == "PIN" and pin["keywords"] == "銷,定位銷,插銷" and pin["fields"][2]["options"] == ["直銷", "錐銷"]
    assert client.post("/api/item-families", headers=admin, json={**body, "code": "SHAFT"}).status_code == 409
    for bad in ([{"key": "1D", "label": "x"}], [{"key": "D", "label": ""}], [{"key": "D", "label": "a"}, {"key": "d", "label": "b"}],
                [{"key": "T", "label": "型", "type": "select", "options": []}], [{"key": "D", "label": "x", "bbox": 5}]):
        assert client.post("/api/item-families", headers=admin, json={**body, "code": "X1", "fields": bad}).status_code == 422

    # 有料號使用時不能刪，可以停用
    it = shaft(client, admin, "RSH320AB0000", "定位銷")
    ok(set_params(client, eng, it, pin["id"], {"D": 10, "L": 40, "TYPE": "直銷"}))
    r = client.delete(f"/api/item-families/{pin['id']}", headers=admin)
    assert r.status_code == 409 and "1 個料號" in r.json()["detail"]
    up = ok(client.put(f"/api/item-families/{pin['id']}", headers=admin, json={"active": False, "name": "銷（舊）"}))
    assert up["active"] is False and up["item_count"] == 1 and up["complete_count"] == 1
    assert pin["id"] not in {x["id"] for x in ok(client.get("/api/item-families", headers=eng, params={"active_only": True}))}
    # 停用的零件族不能指定給別的料號
    other = shaft(client, admin, "RSH320AC0000", "軸")
    assert set_params(client, eng, other, pin["id"], {"D": 10}).status_code == 422
    assert client.delete(f"/api/item-families/{f['GEAR']['id']}", headers=admin).status_code == 204
    logs = client.get("/api/audit", headers=admin, params={"entity_type": "item_family"}).json()
    acts = {x["action"] for x in (logs["items"] if isinstance(logs, dict) else logs)}
    assert {"item_family_create", "item_family_update", "item_family_delete"} <= acts


def test_item_params_suggest_and_bulk(client, admin, make_user):
    eng = make_user("eng")
    f = fams(client, eng)
    sid = f["SHAFT"]["id"]
    a = shaft(client, admin, "RSH320AB0000", "傳動軸", r=10, h=150)

    sug = ok(client.get(f"/api/items/{a['id']}/params/suggest", headers=eng))
    assert sug["family"]["code"] == "SHAFT" and sug["hint"] is None
    assert abs(sug["params"]["D"] - 20) < 0.2 and abs(sug["params"]["L"] - 150) < 0.2 and "KEY" not in sug["params"]

    assert set_params(client, eng, a, sid, {"D": "abc", "L": 150}).status_code == 422
    assert set_params(client, eng, a, sid, {"D": 20, "L": 150, "KEY": "三鍵槽"}).status_code == 422
    r = set_params(client, eng, a, sid, {"D": 20})
    assert r.status_code == 422 and "長度（L）" in r.json()["detail"]
    viewer = make_user("viewer", role="viewer")
    assert set_params(client, viewer, a, sid, {"D": 20, "L": 150}).status_code == 403
    out = ok(set_params(client, eng, a, sid, {"d": 20, "L": "150", "KEY": "單鍵槽", "OLD": "x"}))
    assert out["family"]["code"] == "SHAFT" and out["params"] == {"D": 20, "L": 150, "KEY": "單鍵槽", "OLD": "x"}
    assert out["params_text"] == "D=20;L=150;KEY=單鍵槽;OLD=x" and out["params_label"] == "外徑 20 mm、長度 150 mm、鍵槽 單鍵槽"
    assert out["params_orphans"] == {"OLD": "x"} and out["params_missing"] == []
    assert ok(client.get(f"/api/items/{a['id']}", headers=eng))["params_text"].startswith("D=20")

    # 沒有 3D 的料號：只建議零件族
    b = shaft(client, admin, "RSH320AC0000", "底板", stl=False)
    sug = ok(client.get(f"/api/items/{b['id']}/params/suggest", headers=eng))
    assert sug["family"]["code"] == "PLATE" and sug["params"] == {} and "3D" in sug["hint"]
    # 「軸套」優先於「軸」
    c = shaft(client, admin, "RSH320AD0000", "軸套", r=15, h=20)

    un = ok(client.get("/api/item-families/unclassified", headers=eng))
    assert un["total"] == 2 and [x["number"] for x in un["items"]] == ["RSH320AC00", "RSH320AD00"]
    row = un["items"][1]
    assert row["suggested_family"]["code"] == "BUSH" and abs(row["suggested_params"]["D"] - 30) < 0.3 and "d" not in row["suggested_params"]
    # 批次套用：參數驗證錯誤時全部不存；必填缺漏不擋
    bad = [{"item_id": b["id"], "family_id": f["PLATE"]["id"], "params": {"L": 100}},
           {"item_id": c["id"], "family_id": f["BUSH"]["id"], "params": {"D": "x"}}]
    r = client.post("/api/item-families/bulk-apply", headers=eng, json={"rows": bad})
    assert r.status_code == 422 and "RSH320AD00" in r.json()["detail"]
    bad[1]["params"] = row["suggested_params"]
    assert ok(client.post("/api/item-families/bulk-apply", headers=eng, json={"rows": bad})) == {"changed": 2, "skipped": 0}
    assert ok(client.get("/api/item-families/unclassified", headers=eng))["total"] == 0
    got = ok(client.get(f"/api/items/{c['id']}", headers=eng))
    assert got["family"]["code"] == "BUSH" and got["params_missing"] == ["內徑"]
    o = ok(client.get("/api/item-families", headers=eng))
    assert o["items"] == 3 and o["classified"] == 3
    bush = next(x for x in o["families"] if x["code"] == "BUSH")
    assert bush["item_count"] == 1 and bush["complete_count"] == 0
    # 料號清單依零件族篩選
    lst = ok(client.get("/api/items", headers=eng, params={"family": sid}))
    assert [i["number"] for i in lst["items"]] == ["RSH320AB00"]
    ok(set_params(client, eng, got, None, {}))
    assert [i["number"] for i in ok(client.get("/api/items", headers=eng, params={"family": 0}))["items"]] == ["RSH320AD00"]


def _shafts(client, admin, eng):
    sid = fams(client, eng)["SHAFT"]["id"]
    rows = [("RSH320AB0000", 20, 150, "S45C"), ("RSH320AC0000", 20, 145, "S45C"), ("RSH320AD0000", 23, 150, "S45C"),
            ("RSH320AE0000", 30, 150, "S45C"), ("RSH320AF0000", 20, 150, "SUS304"), ("RSH320AG0000", 21, 158, "S45C")]
    out = {}
    for number, d, length, mat in rows:
        it = shaft(client, admin, number, "傳動軸", material=mat, stl=False)
        ok(set_params(client, eng, it, sid, {"D": d, "L": length, "KEY": "單鍵槽" if d != 21 else "無"}))
        out[number[:10]] = it
    return sid, out


def test_param_search(client, admin, make_user):
    eng = make_user("eng")
    sid, x = _shafts(client, admin, eng)
    ok(client.put(f"/api/items/{x['RSH320AC00']['id']}/preference", headers=admin, json={"preference": "preferred"}))
    q = {"family": sid, "r": ["D:18:22", "L:140:160"], "material": "s45c"}
    res = ok(client.get("/api/part-search/params", headers=eng, params=q))
    assert [r["number"] for r in res["matches"]] == ["RSH320AC00", "RSH320AB00", "RSH320AG00"]
    assert [r["number"] for r in res["near"]] == ["RSH320AD00"]
    dev = res["near"][0]["deviations"][0]
    assert dev["key"] == "D" and dev["value"] == 23 and dev["limit"] == 22 and "+1mm" in dev["text"] and "+5%" in dev["text"]
    assert res["matches"][0]["preference"] == "preferred" and res["matches"][0]["params_label"].startswith("外徑 20 mm")
    # 選單條件、單邊範圍、關鍵字
    res = ok(client.get("/api/part-search/params", headers=eng, params={"family": sid, "r": ["D::22"], "s": ["KEY:無"]}))
    assert [r["number"] for r in res["matches"]] == ["RSH320AG00"]
    res = ok(client.get("/api/part-search/params", headers=eng, params={"family": sid, "r": ["L:150:"], "q": "AF"}))
    assert [r["number"] for r in res["matches"]] == ["RSH320AF00"]
    # 限用件可以排除
    ok(client.put(f"/api/items/{x['RSH320AB00']['id']}/preference", headers=admin,
                  json={"preference": "restricted", "note": "改用 AC", "alt_number": "RSH320AC00"}))
    res = ok(client.get("/api/part-search/params", headers=eng, params=q))
    assert res["matches"][-1]["number"] == "RSH320AB00" and res["matches"][-1]["alt"]["number"] == "RSH320AC00"
    res = ok(client.get("/api/part-search/params", headers=eng, params={**q, "restricted": False}))
    assert "RSH320AB00" not in [r["number"] for r in res["matches"]]
    for bad in (["D:1"], ["D:a:b"]):
        assert client.get("/api/part-search/params", headers=eng, params={"family": sid, "r": bad}).status_code == 422
    assert client.get("/api/part-search/params", headers=eng, params={"family": 999}).status_code == 404

    r = client.get("/api/part-search/params.xlsx", headers=eng, params=q)
    assert r.status_code == 200
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["軸（符合）", "接近的料號"]
    assert [c.value for c in wb.worksheets[0][1]][:7] == ["料號", "品名", "材質", "表面處理", "外徑（D）", "長度（L）", "鍵槽（KEY）"]
    assert wb.worksheets[1]["A2"].value == "RSH320AD00" and "上限 22" in wb.worksheets[1]["J2"].value

    # 申請圖號：選零件族、填參數的推薦
    rec = ok(client.post("/api/reuse/recommend", headers=eng,
                         json={"kind": "item", "name": "軸", "family_id": sid, "params": {"D": 20, "L": 146}, "material": "S45C"}))
    top = rec["items"][0]
    assert top["number"] == "RSH320AC00" and "同為軸" in top["reasons"] and "L 146 vs 145" in top["reasons"] and "同材質" in top["reasons"]
    assert "RSH320AE00" not in [i["number"] for i in rec["items"][:3]]


def test_geometry_search(client, admin, make_user):
    eng = make_user("eng")
    a = upload_file(client, admin, "RSH320AB0000", "傳動軸", "model_3d", "a.stl", stl_binary(cylinder(10, 150)))
    b = upload_file(client, admin, "RSH320AC0000", "傳動軸 加長", "model_3d", "b.stl", stl_ascii(rotate(cylinder(10, 155))))
    c = upload_file(client, admin, "RSH320AD0000", "底板", "model_3d", "c.stl", stl_binary(box(100, 60, 10)))
    s = upload_file(client, admin, "RSH320AE0000", "托架", "model_3d", "d.step", b"ISO-10303-21;")
    ok(client.post("/api/items", headers=admin, json={"number": "RSH320AC0000", "material": "S45C"}), 201)

    cov = ok(client.get("/api/part-search/coverage", headers=eng))
    assert cov == {"total": 4, "with_signature": 0, "missing_stl": 3, "missing_other": 1}  # STL 查詢時才計算

    # 1. 庫內模型
    res = ok(client.post("/api/part-search/geometry", headers=eng, json={"doc_id": a["id"]}))
    ids = [i["document_id"] for i in res["items"]]
    assert a["id"] not in ids and ids[0] == b["id"] and res["items"][0]["score"] > 0.85
    assert res["items"][0]["item"]["material"] == "S45C" and res["query"]["dims"][0] > 149
    assert res["items"][-1]["document_id"] == c["id"] and res["items"][-1]["item"] is None
    assert client.post("/api/part-search/geometry", headers=eng, json={"doc_id": s["id"]}).status_code == 422
    assert client.post("/api/part-search/geometry", headers=eng, json={}).status_code == 422
    # 篩選：外框尺寸、材質
    res = ok(client.post("/api/part-search/geometry", headers=eng, json={"doc_id": c["id"], "size_max": 120}))
    assert [i["document_id"] for i in res["items"]] == []
    res = ok(client.post("/api/part-search/geometry", headers=eng, json={"doc_id": c["id"], "material": "S45C"}))
    assert [i["document_id"] for i in res["items"]] == [b["id"]]

    # 2. 上傳 STL（不保存）
    files = {"file": ("q.stl", stl_binary(rotate(cylinder(10, 150), 71)))}
    res = ok(client.post("/api/part-search/geometry-file", headers=eng, files=files, data={"filters": json.dumps({"size_min": 120})}))
    assert res["items"][0]["document_id"] == a["id"] and res["items"][0]["score"] > 0.95 and len(res["items"]) == 2
    assert client.post("/api/part-search/geometry-file", headers=eng, files={"file": ("q.step", b"x")}).status_code == 422
    assert client.post("/api/part-search/geometry-file", headers=eng, files={"file": ("q.stl", b"junk")}).status_code == 422

    # 3. 瀏覽器算好的特徵（STEP）
    sig = similar.signature_from_triangles(box(100, 60, 10))
    res = ok(client.post("/api/part-search/geometry", headers=eng, json={"signature": sig}))
    assert res["items"][0]["document_id"] == c["id"] and res["items"][0]["score"] > 0.99
    bad = {**sig, "d2": [1, 2]}
    assert client.post("/api/part-search/geometry", headers=eng, json={"signature": bad}).status_code == 422

    r = client.post("/api/part-search/geometry.xlsx", headers=eng, json={"doc_id": a["id"]})
    ws = load_workbook(io.BytesIO(r.content)).active
    assert ws["A2"].value == "RSH320AC0000" and ws["F2"].value == "RSH320AC00"

    # 補算 STL（測試環境同步執行）
    assert client.post("/api/part-search/backfill", headers=eng).status_code == 403
    out = ok(client.post("/api/part-search/backfill", headers=admin))
    assert out["queued"] is False and out["with_signature"] == 3


def test_items_excel_params(client, admin, make_user):
    eng = make_user("eng")
    sid, x = _shafts(client, admin, eng)
    r = client.get("/api/items/export.xlsx", headers=eng)
    ws = load_workbook(io.BytesIO(r.content)).active
    head = [c.value for c in ws[1]]
    assert head[-2:] == ["零件族", "參數"]
    row = [c.value for c in ws[2]]
    assert row[1] == "RSH320AB00" and row[-2] == "SHAFT" and row[-1] == "D=20;L=150;KEY=單鍵槽"

    wb = Workbook()
    for line in (["料號", "品名", "零件族", "參數"], ["RSH320AB00", None, "軸", "D=19;L=150;KEY=無"],
                 ["RSH320AC00", None, "SHAFT", "D=x"], ["RSH320AD00", None, "NOPE", "D=1"], ["RSH320AE00", None, None, "D=1"],
                 ["RSH320AF00", "傳動軸", None, None]):
        wb.active.append(line)
    buf = io.BytesIO()
    wb.save(buf)
    files = {"file": ("i.xlsx", buf.getvalue())}
    res = ok(client.post("/api/items/import-excel", headers=eng, files=files))
    rows = {r["number"]: r for r in res["rows"]}
    assert rows["RSH320AB00"]["action"] == "update" and rows["RSH320AB00"]["family"] == "軸" and rows["RSH320AB00"]["params"] == "D=19;L=150;KEY=無"
    assert "數字" in rows["RSH320AC00"]["errors"][0] and "NOPE" in rows["RSH320AD00"]["errors"][0]
    assert "零件族" in rows["RSH320AE00"]["errors"][0] and rows["RSH320AF00"]["action"] == "unchanged"
    res = ok(client.post("/api/items/import-excel", headers=eng, files={"file": ("i.xlsx", buf.getvalue())}, data={"commit": "true"}))
    assert res["committed"]["updated"] == 1
    got = ok(client.get(f"/api/items/{x['RSH320AB00']['id']}", headers=eng))
    assert got["params"] == {"D": 19, "L": 150, "KEY": "無"}


def test_migration_downgrade(client, admin, make_user):
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    eng = make_user("eng")
    _shafts(client, admin, eng)
    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0041")
    insp = inspect(engine)
    assert "item_families" not in insp.get_table_names() and "params" not in {c["name"] for c in insp.get_columns("items")}
    command.upgrade(cfg, "head")
    assert "item_families" in inspect(engine).get_table_names()

"""P53：設計檢查清單 DFM／DFA。"""

import io

import pytest
from openpyxl import load_workbook
from pytest import approx

from tests.bom_helpers import purchased, put_bom
from tests.p3_helpers import checkin, submit, upload
from tests.test_lessons import ok
from tests.test_workflow_p11 import three_steps


@pytest.fixture
def setup(client, admin, make_user):
    u, p = three_steps(client, admin, make_user)
    u["viewer"] = make_user("view1", role="viewer")
    return u, p


def family(client, headers, code):
    return next(f for f in ok(client.get("/api/item-families", headers=headers))["families"] if f["code"] == code)


def sheet_part(client, eng, number="RSH320AK0000", title="馬達鈑金罩", project_id=None, **params):
    d = upload(client, eng, number, title=title, doc_type="model_3d", project_id=project_id)
    it = ok(client.post("/api/items", headers=eng, json={"number": number, "name": title, "material": "SPCC"}), 201)
    if params:
        ok(client.put(f"/api/items/{it['id']}/params", headers=eng, json={"family_id": family(client, eng, "SHEET")["id"], "params": params}))
    return d, it


def state(client, headers, doc_id):
    return ok(client.get(f"/api/documents/{doc_id}/dfm", headers=headers))


def start(client, headers, doc_id, processes=None):
    return ok(client.post(f"/api/documents/{doc_id}/dfm", headers=headers, json={"processes": processes}), 201)


def fill(client, headers, rv, **override):
    """沒指定的項目：有自動判定的照自動結果，其餘判「符合」。"""
    rows = []
    for it in rv["items"]:
        row = {"id": it["id"], "result": it["auto_result"] or "ok"}
        row.update(override.get(it["code"], {}))
        rows.append(row)
    return client.put(f"/api/dfm/reviews/{rv['id']}", headers=headers, json={"items": rows})


def by_code(rv):
    return {it["code"]: it for it in rv["items"]}


def test_rules_permissions_and_test_run(client, admin, make_user):
    eng = make_user("eng")
    rules = ok(client.get("/api/dfm/rules", headers=eng))["items"]
    assert len(rules) == 36 and {r["process"] for r in rules} == {"sheet_metal", "machining", "turning", "welding", "casting", "molding"}
    sm01 = next(r for r in rules if r["code"] == "SM01")
    assert sm01["check"] == "param_ratio_min" and (sm01["param"], sm01["ref_param"], sm01["value"]) == ("BR", "T", 1.0)
    assert sm01["severity"] == "must"
    assert next(r for r in rules if r["code"] == "SM09")["material_category"] == "不鏽鋼"
    assert len(ok(client.get("/api/dfm/rules", headers=eng, params={"process": "turning"}))["items"]) == 5
    meta = ok(client.get("/api/dfm/meta", headers=eng))
    assert meta["handling"]["small"]["seconds"] == 4.0 and meta["insertion"]["screw"]["seconds"] == 6.0

    body = {"process": "machining", "code": "mc99", "title": "鍵槽寬度用標準刀徑", "severity": "should", "check": "param_min",
            "param": "KW", "value": 3}
    assert client.post("/api/dfm/rules", headers=eng, json=body).status_code == 403
    r = ok(client.post("/api/dfm/rules", headers=admin, json=body), 201)
    assert r["code"] == "MC99" and r["sort"] > 35
    assert client.post("/api/dfm/rules", headers=admin, json=body).status_code == 409
    for bad in ({"process": "forging"}, {"check": "param_ratio_min"}, {"check": "param_min", "value": None}, {"severity": "x"}, {"title": " "}):
        assert client.post("/api/dfm/rules", headers=admin, json={**body, "code": "MC98", **bad}).status_code == 422
    r = ok(client.put(f"/api/dfm/rules/{r['id']}", headers=admin, json={**body, "value": 4, "is_active": False}))
    assert r["value"] == 4 and not r["is_active"]
    # 試跑
    t = ok(client.post("/api/dfm/rules/test", headers=eng, json={"check": "param_ratio_min", "param": "BR", "ref_param": "T", "value": 1,
                                                                 "params": {"BR": "1", "T": 2}}))
    assert t["auto_result"] == "ng" and "0.50" in t["auto_text"]
    t = ok(client.post("/api/dfm/rules/test", headers=eng, json={"check": "param_max", "param": "T", "value": 6, "params": {"T": "4.5 mm"}}))
    assert t["auto_result"] == "ok"
    t = ok(client.post("/api/dfm/rules/test", headers=eng, json={"check": "param_min", "param": "WALL", "value": 1.5, "params": {}}))
    assert t["auto_result"] == "" and "人工判定" in t["auto_text"]
    # 沒用過的規則直接刪除
    assert ok(client.delete(f"/api/dfm/rules/{r['id']}", headers=admin))["result"] == "deleted"
    assert client.delete(f"/api/dfm/rules/{r['id']}", headers=admin).status_code == 404
    wb = load_workbook(io.BytesIO(client.get("/api/dfm/rules.xlsx", headers=eng).content))
    assert wb.sheetnames == ["DFM 規則"] and wb.active.max_row == 37
    acts = {x["action"] for x in client.get("/api/audit", headers=admin, params={"entity_type": "dfm_rule"}).json()["items"]}
    assert {"dfm_rule_create", "dfm_rule_update", "dfm_rule_delete"} <= acts


def test_suggest_processes(client, admin, make_user):
    eng = make_user("eng")
    d, _ = sheet_part(client, eng)
    s = state(client, eng, d["id"])
    assert s["suggested"] == ["sheet_metal"] and s["review"] is None and not s["has_bom"]
    shaft = upload(client, eng, "RSH320AP0000", title="傳動軸", doc_type="model_3d")
    ok(client.post("/api/items", headers=eng, json={"number": "RSH320AP0000", "name": "傳動軸", "material": "S45C"}), 201)
    assert state(client, eng, shaft["id"])["suggested"] == ["turning"]
    frame = upload(client, eng, "RSH320AF0000", title="焊接機架", doc_type="model_3d")
    assert state(client, eng, frame["id"])["suggested"] == ["welding", "machining"]
    base = upload(client, eng, "RSH320AG0000", title="安裝座", doc_type="model_3d")
    assert state(client, eng, base["id"])["suggested"] == ["machining"]


def test_review_auto_check_complete_and_reopen(client, admin, make_user):
    eng = make_user("eng")
    viewer = make_user("view", role="viewer")
    d, it = sheet_part(client, eng, T=2, BR=1, FL=10, HE=4)
    assert client.post(f"/api/documents/{d['id']}/dfm", headers=viewer, json={}).status_code == 403
    assert client.post(f"/api/documents/{d['id']}/dfm", headers=eng, json={"processes": ["forging"]}).status_code == 422
    rv = start(client, eng, d["id"])
    assert client.post(f"/api/documents/{d['id']}/dfm", headers=eng, json={}).status_code == 409
    assert rv["processes"] == ["sheet_metal"] and rv["status"] == "draft" and not rv["stale"]
    c = by_code(rv)
    assert list(c) == ["SM01", "SM02", "SM03", "SM04", "SM05", "SM06", "SM07", "SM08"]  # SM09 只適用不鏽鋼
    assert c["SM01"]["auto_result"] == "ng" and c["SM01"]["result"] == "ng" and "BR ÷ T = 1 ÷ 2 = 0.50" in c["SM01"]["auto_text"]
    assert c["SM02"]["auto_result"] == "ok" and c["SM03"]["auto_result"] == "ng" and c["SM04"]["auto_result"] == "ok"
    assert c["SM05"]["auto_result"] == "" and "HDIA" in c["SM05"]["auto_text"] and c["SM06"]["auto_text"] == ""
    assert rv["counts"] == {"total": 8, "done": 4, "ok": 2, "ng": 2, "na": 0, "must_open": 1, "auto": 4}

    # 未判定、NG 沒寫改善、必須項目沒解決、不適用沒寫原因都不能完成
    r = client.post(f"/api/dfm/reviews/{rv['id']}/complete", headers=eng)
    assert r.status_code == 422 and "SM05 尚未判定" in r.json()["detail"]
    ok(fill(client, eng, rv, SM07={"result": "na"}))
    detail = client.post(f"/api/dfm/reviews/{rv['id']}/complete", headers=eng).json()["detail"]
    assert "SM01 不符合，請填改善或說明" in detail and "SM03" in detail and "SM07 不適用，請寫原因" in detail
    ok(fill(client, eng, rv, SM01={"countermeasure": "內 R 改 2"}, SM03={"countermeasure": "孔邊距 4 已與廠商確認，可接受"},
            SM07={"result": "na", "note": "只有一道折彎"}))
    detail = client.post(f"/api/dfm/reviews/{rv['id']}/complete", headers=eng).json()["detail"]
    assert detail == "SM01 是必須項目，改善後請勾「已解決」"
    # 參數改了之後重新檢查：SM01 自動變符合，人工寫的改善保留
    ok(client.put(f"/api/items/{it['id']}/params", headers=eng, json={"family_id": family(client, eng, "SHEET")["id"],
                                                                      "params": {"T": 2, "BR": 2, "FL": 10, "HE": 4, "HDIA": 3}}))
    rv = ok(client.post(f"/api/dfm/reviews/{rv['id']}/recheck", headers=eng))
    c = by_code(rv)
    assert c["SM01"]["auto_result"] == "ok" and c["SM01"]["result"] == "ok" and c["SM01"]["countermeasure"] == "內 R 改 2"
    assert c["SM05"]["auto_result"] == "ok" and c["SM07"]["result"] == "na"
    assert rv["counts"]["must_open"] == 0 and rv["problems"] == []
    rv = ok(client.post(f"/api/dfm/reviews/{rv['id']}/complete", headers=eng))
    assert rv["status"] == "completed" and rv["completed_by"]["username"] == "eng"
    assert fill(client, eng, rv).status_code == 409
    assert client.delete(f"/api/dfm/reviews/{rv['id']}", headers=eng).status_code == 409
    rv = ok(client.post(f"/api/dfm/reviews/{rv['id']}/reopen", headers=eng))
    assert rv["status"] == "draft" and rv["completed_at"] is None
    assert client.post(f"/api/dfm/reviews/{rv['id']}/reopen", headers=eng).status_code == 409
    # 改製程：同代號的判定保留，新製程的項目加在後面
    rv = ok(client.put(f"/api/dfm/reviews/{rv['id']}/processes", headers=eng, json={"processes": ["sheet_metal", "welding"]}))
    assert len(rv["items"]) == 13 and by_code(rv)["SM07"]["note"] == "只有一道折彎" and rv["items"][-1]["code"] == "WD05"
    wb = load_workbook(io.BytesIO(client.get(f"/api/dfm/reviews/{rv['id']}/export.xlsx", headers=eng).content))
    assert wb.active.title == "DFM 檢查" and wb.active.max_row == 14
    acts = {x["action"] for x in client.get("/api/audit", headers=admin, params={"entity_type": "document", "limit": 500}).json()["items"]}
    assert {"dfm_review_start", "dfm_review_update", "dfm_review_recheck", "dfm_review_complete", "dfm_review_reopen"} <= acts


def test_stale_after_new_version(client, admin, make_user):
    eng = make_user("eng")
    d, _ = sheet_part(client, eng, T=2, BR=2, FL=10, HE=6, HDIA=3)
    rv = start(client, eng, d["id"])
    ok(fill(client, eng, rv))
    checkin(client, eng, d["id"], b"v2")
    rv = state(client, eng, d["id"])["review"]
    assert rv["stale"] and rv["version_label"]
    r = client.post(f"/api/dfm/reviews/{rv['id']}/complete", headers=eng)
    assert r.status_code == 409 and "重新檢查" in r.json()["detail"]
    assert [x["id"] for x in ok(client.get("/api/dfm/reviews", headers=eng, params={"status": "stale"}))["items"]] == [rv["id"]]
    rv = ok(client.post(f"/api/dfm/reviews/{rv['id']}/recheck", headers=eng))
    assert not rv["stale"] and all(it["result"] for it in rv["items"])
    ok(client.post(f"/api/dfm/reviews/{rv['id']}/complete", headers=eng))


def dfa_setup(client, admin, eng):
    """輸送機驅動組：減速機座（自製）、蓋板（自製）、軸承 ×2、M6 螺絲 ×4。"""
    top = upload(client, eng, "RSH320AS0000", title="驅動組", doc_type="model_3d")
    base = upload(client, eng, "RSH320AT0000", title="減速機座", doc_type="model_3d")
    cover = upload(client, eng, "RSH320AU0000", title="蓋板", doc_type="model_3d")
    brg = purchased(client, eng)
    scr = purchased(client, eng, "SCR-M6X20", "內六角螺絲 M6×20")
    assert put_bom(client, eng, top["id"], [
        {"child_document_id": base["id"], "quantity": 1},
        {"child_document_id": cover["id"], "quantity": 1},
        {"child_part_id": brg["id"], "quantity": 2},
        {"child_part_id": scr["id"], "quantity": 4},
    ]).status_code == 200
    w = next(w for w in ok(client.get("/api/work-centers", headers=admin)) if w["code"] == "ASSY")
    ok(client.put(f"/api/work-centers/{w['id']}", headers=admin, json={**w, "hourly_rate": 500}))
    return top


def test_dfa_formulas_candidates_and_copy(client, admin, make_user):
    eng = make_user("eng")
    top = dfa_setup(client, admin, eng)
    single = upload(client, eng, "RSH320AV0000", title="單件", doc_type="model_3d")
    r = client.post(f"/api/documents/{single['id']}/dfa", headers=eng)
    assert r.status_code == 422 and "BOM" in r.json()["detail"]
    a = ok(client.post(f"/api/documents/{top['id']}/dfa", headers=eng), 201)
    rows = {r["number"]: r for r in a["rows"]}
    assert [r["kind"] for r in a["rows"]] == ["make", "make", "buy", "fastener"]
    scr = rows["SCR-M6X20"]
    assert (scr["handling"], scr["insertion"], scr["seconds"]) == ("small", "screw", 40.0)
    t = a["totals"]
    assert (t["parts"], t["lines"], t["fasteners"], t["fastener_types"], t["seconds"]) == (8, 4, 4, 1, 60.0)
    assert t["theoretical_min"] == 1 and t["index"] == approx(3 / 60, abs=1e-4) and t["assembly_cost"] == approx(8.33)
    # 必要性：機座是基準件（必須可拆＝否、但不同材質）；軸承相對運動且兩個都必要；蓋板與螺絲可合併
    base, brg = a["rows"][0], a["rows"][2]
    a = ok(client.put(f"/api/dfa/{a['id']}", headers=eng, json={"rows": [
        {"id": base["id"], "diff_material": True},
        {"id": brg["id"], "moves": True, "all_needed": True, "handling": "orient"},
        {"id": scr["id"], "idea": "蓋板改卡扣，取消螺絲"},
    ], "note": "初版"}))
    t = a["totals"]
    assert t["theoretical_min"] == 3 and t["seconds"] == approx(5 + 5 + 2 * 6.5 + 40)
    assert t["index"] == approx(9 / 63, abs=1e-4) and t["removable"] == 5 and t["removable_seconds"] == approx(45)
    assert [(c["number"], c["removable"], c["seconds"]) for c in a["candidates"]] == [("SCR-M6X20", 4, 40.0), ("RSH320AU0000", 1, 5.0)]
    assert a["candidates"][0]["idea"] == "蓋板改卡扣，取消螺絲"
    # 數量 > 1 但沒勾「每個都必要」只算 1 個
    a = ok(client.put(f"/api/dfa/{a['id']}", headers=eng, json={"rows": [{"id": brg["id"], "all_needed": False}]}))
    assert a["totals"]["theoretical_min"] == 2
    for bad in ({"kind": "x"}, {"handling": "x"}, {"insertion": "x"}):
        assert client.put(f"/api/dfa/{a['id']}", headers=eng, json={"rows": [{"id": brg["id"], **bad}]}).status_code == 422
    a = ok(client.post(f"/api/dfa/{a['id']}/complete", headers=eng))
    assert a["status"] == "completed" and client.put(f"/api/dfa/{a['id']}", headers=eng, json={"rows": []}).status_code == 409
    assert client.delete(f"/api/dfa/{a['id']}", headers=eng).status_code == 409

    # 改版後複製：同圖號沿用判定，與前一份比較
    checkin(client, eng, top["id"], b"v2")
    assert ok(client.get(f"/api/dfa/{a['id']}", headers=eng))["stale"]
    b = ok(client.post(f"/api/dfa/{a['id']}/copy", headers=eng), 201)
    assert b["copied_from_id"] == a["id"] and b["previous"]["totals"]["index"] == approx(6 / 63, abs=1e-4) and not b["stale"]
    assert next(r for r in b["rows"] if r["number"] == "SCR-M6X20")["idea"] == "蓋板改卡扣，取消螺絲"
    assert b["totals"]["theoretical_min"] == 2
    s = state(client, eng, top["id"])
    assert s["has_bom"] and [x["id"] for x in s["dfa"]] == [b["id"], a["id"]]
    wb = load_workbook(io.BytesIO(client.get(f"/api/dfa/{b['id']}/export.xlsx", headers=eng).content))
    assert wb.sheetnames == ["DFA", "指標"] and wb["DFA"].max_row == 5
    assert [r[0].value for r in wb["指標"].iter_rows(min_row=2)][:2] == ["零件數", "理論最少零件數"]
    ok(client.post(f"/api/dfa/{a['id']}/reopen", headers=eng))
    assert client.delete(f"/api/dfa/{a['id']}", headers=eng).status_code == 204
    acts = {x["action"] for x in client.get("/api/audit", headers=admin, params={"entity_type": "document", "limit": 500}).json()["items"]}
    assert {"dfa_create", "dfa_update", "dfa_complete", "dfa_copy", "dfa_reopen", "dfa_delete"} <= acts


def test_submit_off_warn_block(client, admin, setup):
    u, p = setup
    eng = u["eng"]
    d, _ = sheet_part(client, eng, project_id=p["id"], T=2, BR=1, FL=10, HE=6, HDIA=3)
    rv = start(client, eng, d["id"])
    assert ok(client.get("/api/dfm/settings", headers=eng)) == {"submit_check": "off"}
    pre = ok(client.get("/api/dfm/precheck", headers=eng, params={"document_ids": [d["id"]]}))
    assert not pre["enabled"] and pre["items"] == [] and not pre["blocked"]
    assert client.put("/api/dfm/settings", headers=eng, json={"submit_check": "block"}).status_code == 403
    assert client.put("/api/dfm/settings", headers=admin, json={"submit_check": "x"}).status_code == 422
    ok(client.put("/api/dfm/settings", headers=admin, json={"submit_check": "warn"}))
    pre = ok(client.get("/api/dfm/precheck", headers=eng, params={"document_ids": [d["id"]]}))
    assert pre["enabled"] and not pre["blocked"] and pre["items"][0]["reasons"] == ["未完成（5/8）", "1 項必須項目不符合未解決"]
    ok(client.put("/api/dfm/settings", headers=admin, json={"submit_check": "block"}))
    r = submit(client, eng, d["id"])
    assert r.status_code == 422 and "DFM" in r.json()["detail"] and "RSH320AK" in r.json()["detail"]
    # 沒有建立 DFM 檢查的文件不擋
    other = upload(client, eng, "RSH320AW0000", title="安裝座", doc_type="model_3d", project_id=p["id"])
    ok(submit(client, eng, other["id"]), 201)
    ok(fill(client, eng, rv, SM01={"countermeasure": "內 R 改 2", "resolved": True}))
    ok(client.post(f"/api/dfm/reviews/{rv['id']}/complete", headers=eng))
    assert not ok(client.get("/api/dfm/precheck", headers=eng, params={"document_ids": [d["id"]]}))["items"]
    ok(submit(client, eng, d["id"]), 201)


def test_stats_and_export(client, admin, make_user):
    eng = make_user("eng")
    d1, _ = sheet_part(client, eng, "RSH320AK0000", T=2, BR=1, FL=10, HE=4)
    d2, _ = sheet_part(client, eng, "RSH320AL0000", "控制箱鈑金罩", T=3, BR=3, FL=12, HE=9)
    r1, r2 = start(client, eng, d1["id"]), start(client, eng, d2["id"])
    ok(fill(client, eng, r1, SM01={"countermeasure": "改 R2", "resolved": True}, SM03={"countermeasure": "可接受"}))
    ok(client.post(f"/api/dfm/reviews/{r1['id']}/complete", headers=eng))
    ok(fill(client, eng, r2))
    top = dfa_setup(client, admin, eng)
    ok(client.post(f"/api/documents/{top['id']}/dfa", headers=eng), 201)
    s = ok(client.get("/api/dfm/stats", headers=eng))
    assert s["reviews"] == {"total": 2, "draft": 1, "completed": 1, "stale": 0}
    sm01 = next(g for g in s["rules"] if g["code"] == "SM01")
    assert (sm01["judged"], sm01["ng"], sm01["rate"], sm01["auto_ng"]) == (2, 1, 0.5, 1)
    assert s["rules"][0]["ng"] == 1 and s["rules"][-1]["ng"] == 0
    sm = s["processes"][0]
    assert sm["process"] == "sheet_metal" and (sm["reviews"], sm["judged"], sm["ng"]) == (2, 16, 2) and sm["rate"] == approx(2 / 16)
    assert len(s["dfa"]) == 1 and s["dfa"][0]["trend"][0]["index"] == approx(3 / 60, abs=1e-4)
    lst = ok(client.get("/api/dfm/reviews", headers=eng, params={"has_ng": True}))["items"]
    assert [x["id"] for x in lst] == [r1["id"]]
    assert len(ok(client.get("/api/dfm/reviews", headers=eng, params={"process": "turning"}))["items"]) == 0
    assert len(ok(client.get("/api/dfa", headers=eng))["items"]) == 1
    wb = load_workbook(io.BytesIO(client.get("/api/dfm/stats.xlsx", headers=eng).content))
    assert wb.sheetnames == ["規則不符合排行", "各製程", "DFA"] and wb["DFA"].max_row == 2


def test_migration_downgrade():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0045")
    names = set(inspect(engine).get_table_names())
    assert not {"dfm_rules", "dfm_reviews", "dfm_review_items", "dfa_analyses", "dfa_rows"} & names
    command.upgrade(cfg, "head")
    assert {"dfm_rules", "dfm_reviews", "dfm_review_items", "dfa_analyses", "dfa_rows"} <= set(inspect(engine).get_table_names())

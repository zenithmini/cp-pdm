"""P65：機種計算包與規格表。"""

import io

from openpyxl import load_workbook
from pypdf import PdfReader
from pytest import approx

from tests.p3_helpers import upload
from tests.test_calcs import ok
from tests.test_rotary_drive import BRG, CLAMP, MOTOR
from tests.test_stiffness import BUDGET, TORSION


def run(client, h, tool, inputs, title=""):
    return ok(client.post("/api/mech-calc/runs", headers=h, json={"tool": tool, "title": title or tool, "inputs": inputs}))


def outs(r):
    return {o["key"]: o["value"] for o in r["outputs"]}


def setup(client, admin, eng):
    model = upload(client, eng, "RT250A000000", "RT250 四軸轉台", "model_3d")
    prj = ok(client.post("/api/projects", headers=admin, json={"code": "PRJ-RT", "name": "RT250 開發"}), 201)
    runs = {
        "motor": run(client, eng, "axis_motor", MOTOR, "C 軸馬達"),
        "brg": run(client, eng, "main_bearing", BRG, "C 軸主軸承"),
        "clamp": run(client, eng, "clamp", CLAMP, "C 軸夾緊"),
        "tors": run(client, eng, "torsion_stiffness", TORSION, "扭轉剛性"),
        "budget": run(client, eng, "index_budget", BUDGET, "分度精度"),
    }
    pack = ok(client.post("/api/calc-packs", headers=eng, json={
        "model_document_id": model["id"], "project_id": prj["id"], "variant": "標準版", "axes": [{"axis_type": "c"}]}))
    return model, prj, runs, pack


def add(client, h, aid, rid, status=200):
    return ok(client.post(f"/api/calc-packs/axes/{aid}/runs", headers=h, json={"run_id": rid}), status)


def spec(pack, label):
    return next(s for s in pack["specs"] if s["label"] == label)


def test_create_and_templates(client, admin, make_user):
    eng = make_user("eng")
    viewer = make_user("view", role="viewer")
    model, prj, runs, pack = setup(client, admin, eng)
    assert pack["number"].startswith("CP-") and pack["title"] == "RT250 四軸轉台 計算包" and pack["variant"] == "標準版"
    assert [a["name"] for a in pack["axes"]] == ["C 軸"] and pack["project"]["code"] == "PRJ-RT"
    # 計算書類型、不存在的文件不能當機種；viewer 不能建立
    calc = upload(client, eng, "CAL-0001", "計算書", "calculation")
    ok(client.post("/api/calc-packs", headers=eng, json={"model_document_id": calc["id"]}), 422)
    ok(client.post("/api/calc-packs", headers=eng, json={}), 422)
    ok(client.post("/api/calc-packs", headers=viewer, json={"model_document_id": model["id"]}), 403)
    aid = pack["axes"][0]["id"]
    p = add(client, eng, aid, runs["motor"]["id"])
    assert set(p["specs_added"]) == {"最大輸出扭矩", "最高轉速"}
    for k in ("brg", "clamp", "tors", "budget"):
        p = add(client, eng, aid, runs[k]["id"])
    add(client, eng, aid, runs["brg"]["id"], 409)
    ok(client.post(f"/api/calc-packs/axes/{aid}/runs", headers=viewer, json={"run_id": runs["tors"]["id"]}), 403)
    labels = [s["label"] for s in p["specs"]]
    assert labels[:2] == ["最大輸出扭矩", "最高轉速"]
    assert {"最大工件質量", "容許工件偏心", "主軸承壽命", "夾緊扭矩", "扭轉剛性", "分度精度", "重複精度"} <= set(labels)
    s = spec(p, "最大輸出扭矩")
    assert s["calc_value"] == approx(outs(runs["motor"])["t_table_peak"]) and s["value"] == round(s["calc_value"])
    assert s["run"]["number"] == runs["motor"]["number"] and s["unit"] == "N·m" and s["warnings"] == []
    assert spec(p, "容許工件偏心")["value"] == 50  # 輸入值
    assert spec(p, "分度精度")["run"]["tool"] == "index_budget"
    # 紀錄詳細顯示所屬計算包
    r = ok(client.get(f"/api/mech-calc/runs/{runs['motor']['id']}", headers=eng))
    assert r["packs"] == [{"id": pack["id"], "number": pack["number"], "title": pack["title"], "variant": "標準版", "axis": "C 軸"}]
    # 文件頁與清單
    assert [x["id"] for x in ok(client.get(f"/api/documents/{model['id']}/calc-packs", headers=viewer))["items"]] == [pack["id"]]
    lst = ok(client.get("/api/calc-packs", headers=viewer, params={"project_id": prj["id"]}))
    assert lst["items"][0]["status"]["runs"] == 5 and lst["items"][0]["status"]["released"] is False
    assert ok(client.get("/api/calc-packs", headers=viewer, params={"q": "重載"}))["items"] == []


def test_status_public_value_and_release(client, admin, make_user):
    eng = make_user("eng")
    model, prj, runs, pack = setup(client, admin, eng)
    aid = pack["axes"][0]["id"]
    for k in ("motor", "brg", "clamp"):
        p = add(client, eng, aid, runs[k]["id"])
    st = p["status"]
    assert st["runs"] == 3 and st["stale"] == 0 and st["released"] is False and st["changed"] is True
    s = spec(p, "最大工件質量")
    calc = s["calc_value"]
    # 對外公告值不保守 → 警告；保守值 → 沒有警告
    p = ok(client.put(f"/api/calc-packs/specs/{s['id']}", headers=eng, json={"mode": "public", "public_value": calc + 50}))
    assert spec(p, "最大工件質量")["warnings"] == ["對外值大於計算值（不保守）"] and p["status"]["warnings"] == 1
    p = ok(client.put(f"/api/calc-packs/specs/{s['id']}", headers=eng, json={"public_value": int(calc // 10 * 10)}))
    assert spec(p, "最大工件質量")["value"] == int(calc // 10 * 10) and spec(p, "最大工件質量")["warnings"] == []
    ok(client.put(f"/api/calc-packs/specs/{s['id']}", headers=eng, json={"mode": "public", "public_value": ""}), 422)
    # 手動項目、排序、刪除
    p = ok(client.post(f"/api/calc-packs/{pack['id']}/specs", headers=eng, json={
        "label": "工作台直徑", "label_en": "Table diameter", "unit": "mm", "mode": "public", "public_value": 250, "axis_id": aid}))
    manual = spec(p, "工作台直徑")
    assert manual["value"] == 250 and manual["warnings"] == ["沒有來源紀錄"]
    ids = [x["id"] for x in p["specs"]]
    p = ok(client.put(f"/api/calc-packs/{pack['id']}/spec-order", headers=eng, json={"ids": [manual["id"]] + ids[:-1]}))
    assert p["specs"][0]["label"] == "工作台直徑"
    ok(client.put(f"/api/calc-packs/{pack['id']}/spec-order", headers=eng, json={"ids": ids[:2]}), 422)
    # 發行 rev 1，沒變不能再發行
    p = ok(client.post(f"/api/calc-packs/{pack['id']}/release", headers=eng, json={"note": "首次報價"}))
    assert p["status"]["rev"] == 1 and p["status"]["changed"] is False and p["releases"][0]["note"] == "首次報價"
    ok(client.post(f"/api/calc-packs/{pack['id']}/release", headers=eng, json={}), 409)
    rel = ok(client.get(f"/api/calc-packs/{pack['id']}/releases/1", headers=eng))
    old_t = spec(p, "最大輸出扭矩")["value"]
    assert any(x["label"] == "最大輸出扭矩" and x["value"] == old_t for x in rel["snapshot"]["specs"])
    # 改馬達紀錄 → 規格表與第 1 版有差異
    ok(client.put(f"/api/mech-calc/runs/{runs['motor']['id']}", headers=eng, json={"inputs": {**MOTOR, "work_mass": 200}}))
    p = ok(client.get(f"/api/calc-packs/{pack['id']}", headers=eng))
    d = p["diff"]
    assert d["rev"] == 1 and d["changed"] is True
    assert any(x["label"] == "最大輸出扭矩" and x["kind"] == "changed" and x["old"] == old_t for x in d["specs"])
    assert d["runs"] == [{"number": runs["motor"]["number"], "kind": "updated"}]
    p = ok(client.post(f"/api/calc-packs/{pack['id']}/release", headers=eng, json={}))
    assert p["status"]["rev"] == 2 and [r["rev"] for r in p["releases"]] == [1, 2]
    # 匯出：凍結版次與目前值
    x = client.get(f"/api/calc-packs/{pack['id']}/spec.xlsx", headers=eng, params={"rev": 1})
    ws = load_workbook(io.BytesIO(x.content)).active
    vals = [c.value for row in ws.iter_rows() for c in row if c.value is not None]
    assert "最大輸出扭矩" in vals and old_t in vals and any("第 1 版" in str(v) for v in vals)
    x = client.get(f"/api/calc-packs/{pack['id']}/spec.xlsx", headers=eng, params={"audience": "internal"})
    head = [c.value for c in load_workbook(io.BytesIO(x.content)).active[4]]
    assert head[:5] == ["軸 Axis", "項目", "Item", "數值 Value", "單位 Unit"] and "來源紀錄" in head and "需求判定" in head
    pdf = client.get(f"/api/calc-packs/{pack['id']}/spec.pdf", headers=eng)
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    text = "".join(pg.extract_text() for pg in PdfReader(io.BytesIO(pdf.content)).pages)
    assert "Specifications" in text and "Max. output torque" in text
    ok(client.get(f"/api/calc-packs/{pack['id']}/spec.xlsx", headers=eng, params={"rev": 9}), 404)


def test_stale_ng_and_delete_run(client, admin, make_user):
    eng = make_user("eng")
    model, prj, runs, pack = setup(client, admin, eng)
    aid = pack["axes"][0]["id"]
    add(client, eng, aid, runs["motor"]["id"])
    # 從馬達（加工時不夾緊、保持扭矩）帶入的夾緊紀錄；馬達改了以後整包標示需重新計算
    mot = run(client, eng, "axis_motor", {**MOTOR, "clamped": "no", "cut_t": 300}, "保持馬達")
    s = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "clamp", "run_id": mot["id"]}))
    assert s["values"] == {"required": outs(mot)["t_cut_hold"]}
    cl = ok(client.post("/api/mech-calc/runs", headers=eng, json={
        "tool": "clamp", "inputs": {**CLAMP, **s["values"]}, "source_fields": list(s["fields"]), "source_links": s["links"]}))
    p = add(client, eng, aid, cl["id"])
    assert p["status"]["stale"] == 0 and p["status"]["ng"] == 0
    ok(client.put(f"/api/mech-calc/runs/{mot['id']}", headers=eng, json={"inputs": {**MOTOR, "clamped": "no", "cut_t": 400}}))
    p = ok(client.get(f"/api/calc-packs/{pack['id']}", headers=eng))
    assert p["status"]["stale"] == 1 and spec(p, "夾緊扭矩")["run"]["stale"] is True
    # 夾緊扭矩不足 → 不合格計數
    bad = run(client, eng, "clamp", {**CLAMP, "required": 50000})
    p = add(client, eng, aid, bad["id"])
    assert p["status"]["ng"] == 1
    # 刪除計算紀錄：從計算包移除，規格項目變成沒有來源
    clamp_spec = spec(p, "夾緊扭矩")
    ok(client.delete(f"/api/mech-calc/runs/{clamp_spec['run_id']}", headers=eng))
    p = ok(client.get(f"/api/calc-packs/{pack['id']}", headers=eng))
    assert clamp_spec["run_id"] not in [r["id"] for r in p["axes"][0]["runs"]]
    assert spec(p, "夾緊扭矩")["run"] is None and "沒有來源紀錄" in spec(p, "夾緊扭矩")["warnings"]
    # 移除紀錄、刪軸、刪計算包
    p = ok(client.delete(f"/api/calc-packs/axes/{aid}/runs/{runs['motor']['id']}", headers=eng))
    assert spec(p, "最大輸出扭矩")["run"] is None
    p = ok(client.post(f"/api/calc-packs/{pack['id']}/axes", headers=eng, json={"axis_type": "tilt", "name": "A 軸"}))
    assert [a["name"] for a in p["axes"]] == ["C 軸", "A 軸"]
    ok(client.post(f"/api/calc-packs/{pack['id']}/axes", headers=eng, json={"axis_type": "x"}), 422)
    p = ok(client.delete(f"/api/calc-packs/axes/{aid}", headers=eng))
    assert [a["name"] for a in p["axes"]] == ["A 軸"] and p["specs"] == []
    other = make_user("other")
    ok(client.delete(f"/api/calc-packs/{pack['id']}", headers=other), 403)
    ok(client.delete(f"/api/calc-packs/{pack['id']}", headers=eng))
    ok(client.get(f"/api/calc-packs/{pack['id']}", headers=eng), 404)


def test_to_calc_and_requirements(client, admin, make_user):
    eng = make_user("eng")
    model, prj, runs, pack = setup(client, admin, eng)
    aid = pack["axes"][0]["id"]
    for k in ("motor", "brg"):
        p = add(client, eng, aid, runs[k]["id"])
    req = ok(client.post("/api/requirements", headers=eng, json={
        "project_id": prj["id"], "code": "2.1", "title": "最大工件質量", "category": "性能", "priority": "must", "criterion": ">=",
        "target": 50, "unit": "kg"}), 201)
    other_prj = ok(client.post("/api/projects", headers=admin, json={"code": "PRJ-X", "name": "其他"}), 201)
    req_x = ok(client.post("/api/requirements", headers=eng, json={
        "project_id": other_prj["id"], "code": "1", "title": "x", "criterion": ">=", "target": 1}), 201)
    s = spec(p, "最大工件質量")
    ok(client.put(f"/api/calc-packs/specs/{s['id']}", headers=eng, json={"requirement_id": req_x["id"]}), 422)
    p = ok(client.put(f"/api/calc-packs/specs/{s['id']}", headers=eng, json={"requirement_id": req["id"]}))
    r = spec(p, "最大工件質量")["requirement"]
    assert r["number"] == req["number"] and r["ok"] is True and r["target"] == "≥ 50 kg"
    # 需求目標拉高 → 不符合
    ok(client.put(f"/api/requirements/{req['id']}", headers=eng, json={"target": 100000}))
    p = ok(client.get(f"/api/calc-packs/{pack['id']}", headers=eng))
    assert spec(p, "最大工件質量")["requirement"]["ok"] is False and p["status"]["unmet"] == 1
    ok(client.put(f"/api/requirements/{req['id']}", headers=eng, json={"target": 50}))
    # 寫入整包計算書
    res = ok(client.post(f"/api/calc-packs/{pack['id']}/to-calc", headers=eng, json={"doc_number": "CAL-0650", "title": "RT250 計算書"}))
    cd = res["calc_document"]
    assert res["pack"]["calc_document"]["id"] == cd["id"]
    sheet = ok(client.get(f"/api/documents/{cd['id']}/calc-sheet", headers=eng))
    names = [x["name"] for x in sheet["results"]]
    assert "規格：C 軸 最大工件質量" in names and any(n.startswith(runs["motor"]["number"] + " ") for n in names)
    row = next(x for x in sheet["results"] if x["name"] == "規格：C 軸 最大工件質量")
    assert row["criterion"] == ">=" and row["limit"] == 50 and row["ok"] is True
    assert ok(client.get(f"/api/mech-calc/runs/{runs['brg']['id']}", headers=eng))["calc_document"]["id"] == cd["id"]
    assert res["pack"]["diff"]["runs"] == []  # 只改計算書指向，不算紀錄更新
    links = ok(client.get(f"/api/documents/{cd['id']}/calc-links", headers=eng))
    assert any(lk["target"]["id"] == model["id"] for lk in (links["items"] if isinstance(links, dict) else links))
    # 需求自動建立計算書驗證關聯（計算書未發行 → 驗證中）
    rq = ok(client.get(f"/api/requirements/{req['id']}", headers=eng))
    lk = next(x for x in rq["links"] if x["target_type"] == "calc")
    assert lk["target_id"] == cd["id"] and lk["result_name"] == "規格：C 軸 最大工件質量" and lk["status"] == "pending"
    # 再寫一次（同一份計算書）不重複建立關聯
    ok(client.post(f"/api/calc-packs/{pack['id']}/to-calc", headers=eng, json={}))
    rq = ok(client.get(f"/api/requirements/{req['id']}", headers=eng))
    assert sum(1 for x in rq["links"] if x["target_type"] == "calc") == 1
    # 發行計算書 → 需求驗證通過
    ok(client.post(f"/api/documents/{cd['id']}/release", headers=admin))
    rq = ok(client.get(f"/api/requirements/{req['id']}", headers=eng))
    assert rq["verify"] == "verified"
    # 已發行的計算書不能再寫入
    ok(client.post(f"/api/calc-packs/{pack['id']}/to-calc", headers=eng, json={}), 409)
    # 整包附件 Excel：總表＋每筆紀錄一頁
    vid = ok(client.get(f"/api/documents/{cd['id']}/versions", headers=eng))[0]["id"]
    x = client.get(f"/api/documents/{cd['id']}/versions/{vid}/download", params={"original": True}, headers=eng)
    wb = load_workbook(io.BytesIO(x.content))
    assert wb.sheetnames[0] == "總表" and len(wb.sheetnames) == 3


def test_migration_downgrade():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    tables = {"calc_packs", "calc_pack_axes", "calc_pack_runs", "calc_pack_specs", "calc_pack_releases"}
    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0050")
    assert not tables & set(inspect(engine).get_table_names())
    command.upgrade(cfg, "head")
    assert tables <= set(inspect(engine).get_table_names())

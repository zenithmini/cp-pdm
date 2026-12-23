"""P54：機構計算工具箱。"""

import io

import pytest
from openpyxl import load_workbook
from pytest import approx

from tests.test_calcs import ok, release, upload

BOLT = {"size": "M10", "grade": "8.8", "count": 4, "mu_g": 0.12, "mu_k": 0.12, "nu": 0.9, "fa": 8000, "fq": 4000, "mu_t": 0.15, "phi": 0.2}
BEARING = {"type": "ball", "c": 13.5, "fr": 1000, "fa": 0, "x": 1, "y": 0, "rpm": 1500, "reliability": "90", "hours": 20000}
SHAFT = {"d": 30, "span": 200, "load": 2000, "torque": 100, "kt": 2, "yield_strength": 345, "tensile_strength": 570, "elastic_modulus": 205}
KEY = {"d": 30, "length": 40, "torque": 100, "end": "flat", "hub": "steel", "key_yield": 345}
SPRING = {"wire": 2, "mean_d": 16, "turns": 8, "free_length": 50, "f1": 20, "f2": 50, "tensile_strength": 1720, "shear_modulus": 78.5}
ORING = {"size": "P20", "usage": "face", "hardness": "70", "depth": 1.9, "width": 3.2, "pressure": 5, "backups": "0"}
SEAL = {"d": 40, "bore": 62, "width": 8, "rpm": 3000, "type": "TC", "lip": "NBR", "temp": 80, "pressure": 0, "ra": 0.4, "hrc": 45,
        "runout": 0.1}


def calc(client, headers, tool, inputs, status=200):
    return ok(client.post(f"/api/mech-calc/{tool}/compute", headers=headers, json={"inputs": inputs}), status)


def outs(res):
    return {o["key"]: o["value"] for o in res["outputs"]}


def checks(res):
    return {c["name"]: c for c in res["checks"]}


@pytest.fixture
def eng(make_user):
    return make_user("eng")


def test_tools_and_numeric_examples(client, admin, eng, make_user):
    viewer = make_user("v1", role="viewer")
    tools = ok(client.get("/api/mech-calc/tools", headers=viewer))
    assert [t["key"] for t in tools["tools"]] == ["roller_cam", "axis_motor", "main_bearing", "clamp",
                                                  "cam_index", "cam_lead", "cam_barrel",
                                                  "torsion_stiffness", "tilt_stiffness", "index_budget", "iso230",
                                                  "cutting_power", "spindle_bearing", "spindle_stiffness", "swivel_balance",
                                                  "bearing_heat", "thermal_growth", "lubrication", "cooling",
                                                  "clamp_cylinder", "hyd_cylinder", "pipe_loss", "accumulator", "air_consumption",
                                                  "tailstock", "worm_gear", "backlash_gear", "drive_compare",
                                                  "fit", "press_fit", "bearing_fit",
                                                  "bolt", "bearing", "shaft", "key",
                                                  "spring", "oring", "oil_seal"]
    assert {t["group"] for t in tools["tools"]} == {"轉台與搖擺頭", "凸輪曲線", "剛性與精度", "搖擺頭與主軸", "熱變位與潤滑", "油壓與氣壓",
                                                     "工件支撐與傳動", "配合與公差", "結合與傳動", "密封"}

    r = calc(client, viewer, "bolt", BOLT)
    o = outs(r)
    assert o["fm"] == approx(29609, rel=0.01) and o["ma"] == approx(49.7, rel=0.01)
    assert r["ok"] and checks(r)["防滑安全係數"]["value"] == approx(4.20, rel=0.01)
    # JIS B 1083：F_f = 0.7·σy·As、T = K·d·F_f；細牙、不鏽鋼、新強度等級
    j = {**BOLT, "method": "jis", "size": "M8", "grade": "10.9", "k": 0.17, "ratio": 0.7}
    o = outs(calc(client, viewer, "bolt", j))
    assert o["fm"] == approx(0.7 * 940 * 36.6, rel=1e-3) and o["ma"] == approx(32.7, abs=0.1) and 0.1 < o["mu_eq"] < 0.15
    o = outs(calc(client, viewer, "bolt", {**j, "size": "M10x1.25"}))
    assert o["fm"] == approx(0.7 * 940 * 61.2, rel=1e-3)
    for g in ("4.8", "6.8", "A2-70"):
        assert outs(calc(client, viewer, "bolt", {**j, "grade": g}))["fm"] > 0
    calc(client, viewer, "bolt", {**j, "size": "M30", "grade": "A4-80"}, 422)
    assert outs(calc(client, viewer, "bolt", {**BOLT, "method": "vdi"}))["ma"] == approx(49.7, rel=0.01)

    r = calc(client, viewer, "bearing", BEARING)
    assert outs(r)["l10h"] == approx(27338, rel=0.005) and r["ok"]
    r = calc(client, viewer, "bearing", {**BEARING, "reliability": "99", "p": 2000})
    assert outs(r)["lnm"] == approx(27338 / 8 * 0.25, rel=0.005) and not r["ok"]

    r = calc(client, viewer, "shaft", SHAFT)
    o = outs(r)
    assert o["moment"] == 100 and o["sigma_b"] == approx(37.7, abs=0.1) and o["tau"] == approx(18.9, abs=0.1)
    assert o["delta"] == approx(0.0409, abs=1e-4) and r["ok"]
    r = calc(client, viewer, "shaft", {**SHAFT, "d": 12, "torque": None, "power": 1.5, "rpm": 100})
    assert outs(r)["torque"] == approx(143.2, abs=0.1) and not r["ok"]
    assert not checks(r)["靜強度安全係數"]["ok"]

    r = calc(client, viewer, "key", KEY)
    assert r["extra"]["key"] == {"b": 8, "h": 7, "t1": 4.0} and outs(r)["p"] == approx(55.6, abs=0.1) and r["ok"]
    r = calc(client, viewer, "key", {**KEY, "hub": "cast"})
    assert not checks(r)["側面壓"]["ok"] and outs(r)["l_min"] == approx(44.4, abs=0.1)
    assert calc(client, viewer, "key", {**KEY, "end": "round", "length": 8}, 422)

    r = calc(client, viewer, "spring", SPRING)
    o = outs(r)
    assert o["k"] == approx(4.791, abs=1e-3) and o["kw"] == approx(1.184, abs=1e-3) and o["tau2"] == approx(301.5, abs=0.1) and r["ok"]
    r = calc(client, viewer, "spring", {**SPRING, "wire": 1.2})
    assert not checks(r)["彈簧指數上限"]["ok"]

    r = calc(client, viewer, "oring", ORING)
    assert outs(r)["squeeze"] == approx(20.83, abs=0.01) and r["ok"]

    r = calc(client, viewer, "oil_seal", SEAL)
    assert outs(r)["v"] == approx(6.28, abs=0.01) and r["ok"] and {"D": 62, "b": 8} in r["extra"]["sizes"]

    for tool, bad in (("bolt", {**BOLT, "size": "M7"}), ("bolt", {**BOLT, "nu": 1.2}), ("bearing", {**BEARING, "rpm": -1}),
                      ("shaft", {**SHAFT, "load": None}), ("key", {**KEY, "d": 200}), ("spring", {**SPRING, "wire": 20}),
                      ("spring", {**SPRING, "free_length": 10}), ("oring", {**ORING, "size": "G50", "usage": "rod"}),
                      ("oring", {**ORING, "usage": "piston", "mate_dia": 20, "groove_dia": 24}), ("oil_seal", {**SEAL, "bore": 30}),
                      ("oil_seal", {**SEAL, "lip": "PTFE"})):
        calc(client, viewer, tool, bad, 422)
    assert client.post("/api/mech-calc/gear/compute", headers=viewer, json={"inputs": {}}).status_code == 404


def test_oring_grooves_and_backups(client, eng):
    for usage in ("piston", "rod", "static_piston", "static_rod"):
        s = ok(client.get("/api/mech-calc/oring-suggest", headers=eng, params={"size": "P20", "usage": usage}))
        r = calc(client, eng, "oring", {**ORING, "usage": usage, **s, "gap": 0.1})
        assert r["ok"], (usage, r["checks"])
        assert outs(r)["squeeze"] == approx(16.25, abs=0.01) and outs(r)["stretch"] == approx(1.01, abs=0.01)
    s = ok(client.get("/api/mech-calc/oring-suggest", headers=eng, params={"size": "P20", "usage": "rod"}))
    assert (s["mate_dia"], s["groove_dia"], s["width"]) == (20, 24, 3.2)
    base = {**ORING, "usage": "rod", **s}
    # 溝太淺 → 壓縮率過大、充填率超過
    r = calc(client, eng, "oring", {**base, "groove_dia": 23.0})
    assert not checks(r)["壓縮率上限"]["ok"] and not checks(r)["溝充填率"]["ok"]
    # 溝太深 → 壓縮率不足
    assert not checks(calc(client, eng, "oring", {**base, "groove_dia": 24.6}))["壓縮率下限"]["ok"]
    # 活塞溝底徑大於內徑太多 → 伸長率超過
    r = calc(client, eng, "oring", {**ORING, "usage": "piston", "groove_dia": 22, "mate_dia": 26, "width": 3.2})
    assert not checks(r)["安裝伸長率"]["ok"]
    # 高壓：未加背環不合格；加背環、溝寬照建議後合格；間隙依背環放寬
    r = calc(client, eng, "oring", {**base, "pressure": 15, "gap": 0.08})
    assert not checks(r)["背環數量"]["ok"] and not checks(r)["直徑間隙"]["ok"]
    s1 = ok(client.get("/api/mech-calc/oring-suggest", headers=eng, params={"size": "P20", "usage": "rod", "backups": 1}))
    assert s1["width"] == 4.4
    assert not checks(calc(client, eng, "oring", {**base, "pressure": 15, "backups": "1"}))["溝寬（含背環）"]["ok"]
    r = calc(client, eng, "oring", {**base, **s1, "pressure": 15, "backups": "1", "gap": 0.08})
    assert r["ok"], r["checks"]
    assert checks(r)["直徑間隙"]["limit"] == 0.1  # 15 MPa、Hs70 為 0.05，加背環放寬 2 倍
    # Hs90 容許間隙較大
    assert checks(calc(client, eng, "oring", {**base, "pressure": 5, "hardness": "90", "gap": 0.4}))["直徑間隙"]["ok"]
    # 自訂尺寸
    r = calc(client, eng, "oring", {**ORING, "size": "custom", "d1": 19.8, "d2": 2.4})
    assert outs(r)["squeeze"] == approx(20.83, abs=0.01)
    assert client.post("/api/mech-calc/oring/compute", headers=eng, json={"inputs": {**ORING, "size": "custom"}}).status_code == 422


def test_oil_seal_checks(client, eng):
    r = calc(client, eng, "oil_seal", {**SEAL, "rpm": 6000})
    assert outs(r)["v"] == approx(12.57, abs=0.01) and not checks(r)["周速"]["ok"]
    assert checks(calc(client, eng, "oil_seal", {**SEAL, "rpm": 6000, "lip": "FKM", "runout": 0.05}))["周速"]["ok"]
    assert calc(client, eng, "oil_seal", {**SEAL, "rpm": 6000, "lip": "FKM", "runout": 0.05})["ok"]
    r = calc(client, eng, "oil_seal", {**SEAL, "temp": 130, "hrc": 35, "ra": 0.1, "pressure": 0.1})
    c = checks(r)
    assert not c["使用溫度上限"]["ok"] and not c["軸硬度"]["ok"] and c["軸硬度"]["limit"] == 40
    assert not c["軸粗糙度下限"]["ok"] and not c["內壓"]["ok"]
    r = calc(client, eng, "oil_seal", {**SEAL, "type": "TCV", "pressure": 0.1})
    assert checks(r)["內壓"]["limit"] == 0.1 and checks(r)["內壓"]["ok"]
    r = calc(client, eng, "oil_seal", {**SEAL, "bore": 63})
    assert r["notes"] and "不在常用尺寸表" in r["notes"][0]
    assert checks(calc(client, eng, "oil_seal", {**SEAL, "lip": "ACM", "temp": -25}))["使用溫度下限"]["ok"] is False


def _bearing_class(client, admin):
    fields = [{"key": "bore", "label": "內徑", "type": "number", "unit": "mm"}, {"key": "Cr", "label": "動額定負荷", "type": "text"}]
    return ok(client.post("/api/part-classes", headers=admin, json={"name": "軸承", "spec_fields": fields}), 201)


def _shaft(client, eng, number="RSH320AS0001", D=30, L=200, material="S45C"):
    d = upload(client, eng, number, title="傳動軸")
    it = ok(client.post("/api/items", headers=eng, json={"number": number, "name": "傳動軸", "material": material}), 201)
    fam = next(f for f in ok(client.get("/api/item-families", headers=eng))["families"] if f["code"] == "SHAFT")
    ok(client.put(f"/api/items/{it['id']}/params", headers=eng, json={"family_id": fam["id"], "params": {"D": D, "L": L, "KEY": "單鍵槽"}}))
    return d, it


def _material(client, headers, code):
    return next(m for m in ok(client.get("/api/materials", headers=headers))["items"] if m["code"] == code)


def test_source_and_stale(client, admin, eng):
    pc = _bearing_class(client, admin)
    brg = ok(client.post("/api/parts", headers=eng, json={"part_number": "BRG-6204", "name": "深溝滾珠軸承", "model_no": "6204ZZ",
                                                         "part_class_id": pc["id"], "specs": {"bore": 20, "Cr": "13.5 kN"}}), 201)
    src = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "bearing", "part_id": brg["id"]}))
    assert src["values"] == {"c": 13.5} and "BRG-6204" in src["fields"]["c"]
    oring = ok(client.post("/api/parts", headers=eng, json={"part_number": "OR-P20", "name": "O 型環 P20 NBR70"}), 201)
    assert ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "oring", "part_id": oring["id"]}))["values"] == {"size": "P20"}
    seal = ok(client.post("/api/parts", headers=eng, json={"part_number": "OS-40", "name": "油封", "model_no": "TC 40×62×8"}), 201)
    v = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "oil_seal", "part_id": seal["id"]}))["values"]
    assert v == {"type": "TC", "d": 40, "bore": 62, "width": 8}
    bolt = ok(client.post("/api/parts", headers=eng, json={"part_number": "BT-M12", "name": "六角承窩螺栓 M12×40 12.9"}), 201)
    assert ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "bolt", "part_id": bolt["id"]}))["values"] == \
        {"size": "M12", "grade": "12.9"}

    doc, _ = _shaft(client, eng)
    src = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "shaft", "document_id": doc["id"]}))
    assert src["values"] == {"d": 30, "span": 200, "material": "S45C", "yield_strength": 345, "tensile_strength": 570, "elastic_modulus": 205}
    assert ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "key", "document_id": doc["id"]}))["values"] == {"d": 30}
    assert ok(client.get("/api/mech-calc/material/SCM440", headers=eng))["yield_strength"] == 835

    run = ok(client.post("/api/mech-calc/runs", headers=eng, json={
        "tool": "shaft", "title": "主軸強度", "inputs": {**SHAFT, **src["values"]}, "document_id": doc["id"],
        "source_fields": list(src["fields"])}))
    assert run["number"].startswith("MC-") and run["ok"] and not run["stale"] and run["document"]["id"] == doc["id"]
    assert set(run["source_fields"]) == {"d", "span", "material", "yield_strength", "tensile_strength", "elastic_modulus"}

    # 材料強度改了 → 需重新計算
    m = _material(client, admin, "S45C")
    ok(client.put(f"/api/materials/{m['id']}", headers=admin, json={**m, "yield_strength": 30}))
    r = ok(client.get(f"/api/mech-calc/runs/{run['id']}", headers=eng))
    assert r["stale"] and r["stale_fields"] == [{"key": "yield_strength", "label": "降伏強度", "old": 345, "new": 30}]
    assert [x["number"] for x in ok(client.get("/api/mech-calc/runs", headers=eng, params={"stale": True}))["items"]] == [run["number"]]
    rc = ok(client.post(f"/api/mech-calc/runs/{run['id']}/recheck", headers=eng))
    assert not rc["run"]["stale"] and not rc["run"]["ok"] and rc["run"]["inputs"]["yield_strength"] == 30
    assert rc["diff"]["靜強度安全係數"]["before"] == approx(6.913, abs=1e-3) and rc["diff"]["靜強度安全係數"]["after"] < 2
    assert "靜強度安全係數" in rc["run"]["ng"]
    assert [x["number"] for x in ok(client.get("/api/mech-calc/runs", headers=eng, params={"ng": True}))["items"]] == [run["number"]]
    # 文件頁
    assert [x["id"] for x in ok(client.get(f"/api/documents/{doc['id']}/mech-calc", headers=eng))["items"]] == [run["id"]]


def test_runs_crud_and_permissions(client, admin, eng, make_user):
    viewer = make_user("v1", role="viewer")
    other = make_user("eng2")
    body = {"tool": "bolt", "title": "馬達座固定螺栓", "inputs": BOLT}
    assert client.post("/api/mech-calc/runs", headers=viewer, json=body).status_code == 403
    assert client.post("/api/mech-calc/runs", headers=eng, json={**body, "tool": "gear"}).status_code == 422
    assert client.post("/api/mech-calc/runs", headers=eng, json={**body, "inputs": {**BOLT, "size": "M7"}}).status_code == 422
    run = ok(client.post("/api/mech-calc/runs", headers=eng, json=body))
    run2 = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "key", "inputs": KEY}))
    assert int(run2["number"][-4:]) == int(run["number"][-4:]) + 1 and run2["title"] == "平行鍵"
    r = ok(client.put(f"/api/mech-calc/runs/{run['id']}", headers=eng, json={**body, "inputs": {**BOLT, "fq": 20000}, "note": "改剪力"}))
    assert not r["ok"] and r["ng"] == ["防滑安全係數"] and r["note"] == "改剪力" and r["tool"] == "bolt"
    cp = ok(client.post(f"/api/mech-calc/runs/{run['id']}/copy", headers=eng))
    assert cp["title"] == "馬達座固定螺栓（複製）" and cp["inputs"]["fq"] == 20000 and cp["number"] != run["number"]
    assert {x["tool"] for x in ok(client.get("/api/mech-calc/runs", headers=viewer, params={"tool": "bolt"}))["items"]} == {"bolt"}
    assert len(ok(client.get("/api/mech-calc/runs", headers=viewer, params={"q": "馬達座"}))["items"]) == 2
    assert client.delete(f"/api/mech-calc/runs/{run['id']}", headers=other).status_code == 403
    assert client.delete(f"/api/mech-calc/runs/{run['id']}", headers=viewer).status_code == 403
    ok(client.delete(f"/api/mech-calc/runs/{run['id']}", headers=eng))
    ok(client.delete(f"/api/mech-calc/runs/{cp['id']}", headers=admin))
    assert client.get(f"/api/mech-calc/runs/{run['id']}", headers=eng).status_code == 404
    acts = [a["action"] for a in ok(client.get("/api/audit", headers=admin, params={"limit": 500}))["items"]]
    assert {"mech_calc_create", "mech_calc_update", "mech_calc_delete"} <= set(acts)


def test_to_calc(client, admin, eng):
    doc, _ = _shaft(client, eng)
    run = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "shaft", "title": "主軸", "inputs": SHAFT,
                                                                   "document_id": doc["id"]}))
    # 新增計算書
    r = ok(client.post(f"/api/mech-calc/runs/{run['id']}/to-calc", headers=eng, json={"doc_number": "CAL-0101", "title": "主軸計算書"}))
    cid = r["calc_document"]["id"]
    assert r["calc_document"]["full_number"].startswith("CAL-0101") and r["run"]["calc_document"]["id"] == cid
    sheet = ok(client.get(f"/api/documents/{cid}/calc-sheet", headers=eng))
    assert sheet["kind"] == "strength"
    names = [x["name"] for x in sheet["results"]]
    assert names == [f"{run['number']} 靜強度安全係數", f"{run['number']} 疲勞安全係數", f"{run['number']} 跨距 ÷ 撓度"]
    links = ok(client.get(f"/api/documents/{doc['id']}/calcs", headers=eng))["items"]
    assert [lk["calc"]["id"] for lk in links] == [cid]

    # 第二筆附加到同一份；重寫同一筆取代
    run2 = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "key", "inputs": KEY, "document_id": doc["id"]}))
    ok(client.post(f"/api/mech-calc/runs/{run2['id']}/to-calc", headers=eng, json={"calc_document_id": cid}))
    ok(client.put(f"/api/mech-calc/runs/{run['id']}", headers=eng, json={"inputs": {**SHAFT, "d": 12}, "document_id": doc["id"]}))
    ok(client.post(f"/api/mech-calc/runs/{run['id']}/to-calc", headers=eng, json={"calc_document_id": cid}))
    res = ok(client.get(f"/api/documents/{cid}/calc-sheet", headers=eng))["results"]
    assert len(res) == 5 and sum(1 for x in res if x["name"].startswith(run["number"])) == 3
    assert next(x for x in res if x["name"] == f"{run['number']} 靜強度安全係數")["ok"] is False
    # 非計算書、已發行
    assert client.post(f"/api/mech-calc/runs/{run['id']}/to-calc", headers=eng, json={"calc_document_id": doc["id"]}).status_code == 422
    release(client, admin, cid)
    assert client.post(f"/api/mech-calc/runs/{run['id']}/to-calc", headers=eng, json={"calc_document_id": cid}).status_code == 409
    assert "mech_calc_to_calc" in [a["action"] for a in ok(client.get("/api/audit", headers=admin, params={"limit": 500}))["items"]]


def test_settings_change_judgment(client, admin, eng):
    assert client.put("/api/mech-calc/settings", headers=eng, json={"shaft": {"static_sf": 8}}).status_code == 403
    assert calc(client, eng, "shaft", SHAFT)["ok"]
    cfg = ok(client.put("/api/mech-calc/settings", headers=admin, json={"shaft": {"static_sf": 8}}))
    assert cfg["shaft"]["static_sf"] == 8 and cfg["shaft"]["fatigue_sf"] == 1.5
    r = calc(client, eng, "shaft", SHAFT)
    assert not r["ok"] and checks(r)["靜強度安全係數"]["limit"] == 8
    ok(client.put("/api/mech-calc/settings", headers=admin, json={"oring": {"face_min": 22}}))
    assert not checks(calc(client, eng, "oring", ORING))["壓縮率下限"]["ok"]
    ok(client.put("/api/mech-calc/settings", headers=admin, json={"oil_seal": {"v_NBR": 5}}))
    assert not calc(client, eng, "oil_seal", SEAL)["ok"]
    for bad in ({"gear": {}}, {"shaft": {"x": 1}}, {"shaft": {"static_sf": -1}}, {"oring": {"dyn_min": 30}}, {"bolt": {"yield_sf": "a"}}):
        assert client.put("/api/mech-calc/settings", headers=admin, json=bad).status_code == 422
    assert ok(client.get("/api/mech-calc/tools", headers=eng))["settings"]["shaft"]["static_sf"] == 8


def test_exports(client, eng):
    run = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "oring", "title": "油壓缸桿封", "inputs": ORING}))
    r = client.get(f"/api/mech-calc/runs/{run['id']}/export.xlsx", headers=eng)
    assert r.status_code == 200
    ws = load_workbook(io.BytesIO(r.content)).active
    vals = [c for row in ws.iter_rows(values_only=True) for c in row if c is not None]
    assert f"{run['number']} 油壓缸桿封" in vals and "壓縮率" in vals and "平面固定" in vals and "合格" in vals
    r = client.get("/api/mech-calc/runs.xlsx", headers=eng)
    ws = load_workbook(io.BytesIO(r.content)).active
    assert ws.cell(1, 1).value == "編號" and ws.cell(2, 1).value == run["number"] and ws.cell(2, 2).value == "O 型環溝"


def test_materials_strength_fields(client, admin, eng):
    m = _material(client, eng, "SUS304")
    assert (m["yield_strength"], m["tensile_strength"], m["elastic_modulus"], m["shear_modulus"]) == (205, 520, 193, 74)
    assert _material(client, eng, "SKD11")["yield_strength"] is None
    assert _material(client, eng, "SWP-B")["tensile_strength"] == 1960
    # 舊的呼叫沒帶強度欄位時保留原值
    body = {k: m[k] for k in ("code", "name", "category", "density", "standard", "price_per_kg", "note")}
    assert ok(client.put(f"/api/materials/{m['id']}", headers=admin, json=body))["yield_strength"] == 205
    assert client.put(f"/api/materials/{m['id']}", headers=admin, json={**body, "elastic_modulus": -1}).status_code == 422
    r = client.get("/api/materials/export.xlsx", headers=eng)
    header = [c.value for c in load_workbook(io.BytesIO(r.content)).active[1]]
    assert "降伏強度 MPa" in header or any("降伏強度" in str(h) for h in header)


def test_migration_downgrade(client, eng):
    from alembic.config import Config
    from sqlalchemy import inspect, text

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "bolt", "inputs": BOLT}))
    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0046")
    insp = inspect(engine)
    assert "calc_runs" not in insp.get_table_names()
    assert "yield_strength" not in {c["name"] for c in insp.get_columns("materials")}
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM materials WHERE code LIKE 'SWP%'")).scalar() == 0
    command.upgrade(cfg, "head")
    assert "calc_runs" in inspect(engine).get_table_names()

"""P55：轉台與搖擺頭驅動計算（滾齒凸輪、軸馬達選型、主軸承、夾緊）。"""

import io
import math

from openpyxl import load_workbook
from pytest import approx

from tests.bom_helpers import put_bom
from tests.test_calcs import ok, upload
from tests.test_mech_calc import calc, checks, outs

G = 9.80665
CAM = {"z": 24, "starts": 1, "turret_r": 80, "cam_d": 70, "engaged": 2, "pressure_angle": 0, "preload": 0, "roller_d": 30, "roller_w": 14,
       "roller_c": 12.5, "roller_c0": 15.0, "torque": 250, "torque_max": 600, "cam_rpm": 300, "hours": 20000}
MOTOR = {"axis": "c", "body_mass": 60, "body_d": 320, "work_shape": "disc", "work_mass": 100, "work_d": 300, "work_e": 0, "ratio": 72,
         "ratio2": 1, "eff": 0.85, "friction_t": 0, "angle": 90, "move_time": 0.8, "acc_time": 0.2, "dwell": 2.0, "cut_t": 0,
         "clamped": "yes", "rated_t": 1.3, "max_t": 3.8, "motor_j": 0.67, "rated_rpm": 3000, "max_rpm": 5000}
BRG = {"axis": "c", "mode": "mass", "work_mass": 100, "table_mass": 40, "work_e": 50, "work_h": 150, "cut_axial": 2000, "cut_radial": 3000,
       "cut_h": 200, "dp": 148, "c": 41.7, "c0": 77.2, "rpm": 10, "fw": 1.2, "hours": 20000}
CLAMP = {"type": "hydraulic", "pressure": 3.5, "piston_od": 260, "piston_id": 200, "faces": 2, "mu": 0.15, "ring_od": 300, "ring_id": 220,
         "required": 500}


def test_roller_cam(client, make_user):
    eng = make_user("eng")
    r = calc(client, eng, "roller_cam", CAM)
    o = outs(r)
    fn = 250000 / (80 * 2)
    assert o["ratio"] == 24 and o["table_rpm"] == 12.5 and o["fn"] == approx(fn, abs=1) and o["fn_max"] == approx(3750, abs=1)
    assert o["roller_rpm"] == 700
    assert o["life"] == approx((12500 / fn) ** (10 / 3) * 1e6 / (60 * 700), rel=1e-3)
    assert o["sigma"] == approx(0.418 * math.sqrt(3750 * 206000 / (14 * 15)), rel=1e-3)
    assert r["ok"] and checks(r)["滾子靜安全係數"]["value"] == 4.0
    # 凸面曲率、壓力角、預壓
    r = calc(client, eng, "roller_cam", {**CAM, "cam_r": 40, "pressure_angle": 20, "preload": 500})
    o = outs(r)
    assert o["rho"] == approx(1 / (2 / 30 + 1 / 40), abs=1e-3)
    assert o["fn_max"] == approx(600000 / 160 / math.cos(math.radians(20)) + 500, abs=1)
    # 扭矩大 → 壽命、接觸應力不合格；雙頭凸輪減速比減半
    r = calc(client, eng, "roller_cam", {**CAM, "torque": 600, "torque_max": 3000})
    assert not checks(r)["滾子壽命"]["ok"] and not checks(r)["最大接觸應力"]["ok"] and not checks(r)["滾子靜安全係數"]["ok"]
    assert outs(calc(client, eng, "roller_cam", {**CAM, "starts": 2}))["ratio"] == 12
    for bad in ({"z": 24.5}, {"torque_max": 100}, {"cam_r": -10}, {"pressure_angle": 70}, {"roller_d": 0}):
        calc(client, eng, "roller_cam", {**CAM, **bad}, 422)


def test_axis_motor(client, make_user):
    eng = make_user("eng")
    r = calc(client, eng, "axis_motor", MOTOR)
    o = outs(r)
    jl = 60 * 0.16**2 / 2 + 100 * 0.15**2 / 2
    jlm, jm = jl / 72**2, 0.67e-4
    w = math.radians(90) / 0.6
    a = w / 0.2
    assert o["j_body"] == approx(0.768) and o["j_work"] == approx(1.125)
    assert o["inertia_ratio"] == approx(jlm / jm, abs=0.01) and o["table_rpm"] == approx(25) and o["motor_rpm"] == approx(1800)
    tacc = (jm + jlm / 0.85) * a * 72
    tdec = -(jm + jlm * 0.85) * a * 72
    assert o["t_acc"] == approx(tacc, abs=1e-3) and o["t_dec"] == approx(tdec, abs=1e-3) and o["t_hold"] == 0
    assert o["t_rms"] == approx(math.sqrt((tacc**2 * 0.2 + tdec**2 * 0.2) / 2.8), abs=1e-3)
    assert o["t_table_peak"] == approx(jl * a, abs=0.1) and o["t_gravity"] == 0
    assert r["ok"] and r["extra"]["profile"]["speed"] == [0, 1800, 1800, 0, 0]

    # 五軸傾斜軸：偏心工件的重力扭矩；不夾緊時保持扭矩不合格，夾緊後合格
    tilt = {**MOTOR, "axis": "tilt", "work_e": 80, "cut_t": 100, "clamped": "no"}
    r = calc(client, eng, "axis_motor", tilt)
    o = outs(r)
    tg = 100 * 0.08 * G
    assert o["t_gravity"] == approx(tg, abs=0.01) and o["j_work"] == approx(1.125 + 100 * 0.08**2)
    assert o["t_hold"] == approx((tg + 100) / (72 * 0.85), abs=1e-3) and o["t_cut_hold"] == approx(tg + 100, abs=0.1)
    assert not checks(r)["保持扭矩"]["ok"] and not r["ok"]
    r = calc(client, eng, "axis_motor", {**tilt, "clamped": "yes"})
    assert "保持扭矩" not in checks(r) and r["ok"]
    # 搖擺頭：方塊工件、直接填轉盤慣量
    r = calc(client, eng, "axis_motor", {**MOTOR, "axis": "head", "body_j": 0.5, "body_e": 20, "work_shape": "block", "work_a": 200,
                                         "work_b": 100, "work_mass": 30})
    o = outs(r)
    assert o["j_body"] == 0.5 and o["j_work"] == approx(30 * (0.04 + 0.01) / 12, abs=1e-5) and o["t_gravity"] == approx(60 * 0.02 * G, abs=0.01)
    # 慣量比過大、轉速超過
    r = calc(client, eng, "axis_motor", {**MOTOR, "ratio": 10, "move_time": 0.3, "acc_time": 0.1})
    assert not checks(r)["慣量比"]["ok"]
    r = calc(client, eng, "axis_motor", {**MOTOR, "move_time": 0.25, "acc_time": 0.05})
    assert not checks(r)["馬達轉速"]["ok"]
    assert any("額定轉速" in n for n in calc(client, eng, "axis_motor", {**MOTOR, "move_time": 0.4, "acc_time": 0.1})["notes"])
    for bad in ({"acc_time": 0.5}, {"eff": 1.2}, {"body_d": None}, {"work_shape": "block"}, {"axis": "x"}):
        calc(client, eng, "axis_motor", {**MOTOR, **bad}, 422)


def test_main_bearing_and_clamp(client, make_user):
    eng = make_user("eng")
    r = calc(client, eng, "main_bearing", BRG)
    o = outs(r)
    fa, fr, m = 140 * G + 2000, 3000, 100 * G * 50 + 3000 * 200
    rad = fr + 2 * m / 148
    p, p0 = rad + 0.45 * fa, rad + 0.44 * fa
    assert o["fa"] == approx(fa, abs=1) and o["moment"] == approx(m / 1000, abs=0.1) and o["p"] == approx(p, abs=1)
    assert o["life"] == approx((41700 / (1.2 * p)) ** (10 / 3) * 1e6 / 600, rel=1e-3)
    assert checks(r)["靜安全係數"]["value"] == approx(77200 / p0, abs=1e-3)
    slope = 2 * G * 50 / 148 + 0.44 * G
    base = 3000 + 2 * 600000 / 148 + 0.44 * (40 * G + 2000)
    assert o["max_work_mass"] == approx((77200 / 2 - base) / slope, abs=0.1) and r["extra"]["max_work_mass"] == approx(o["max_work_mass"])
    # 傾斜軸：自重變徑向、懸臂力矩
    r = calc(client, eng, "main_bearing", {**BRG, "axis": "tilt"})
    o = outs(r)
    assert o["fa"] == 2000 and o["fr"] == approx(140 * G + 3000, abs=1) and o["moment"] == approx((100 * G * 150 + 600000) / 1000, abs=0.1)
    # 直接填：軸向大時 X = Y = 0.67
    r = calc(client, eng, "main_bearing", {**BRG, "mode": "direct", "fa": 30000, "fr": 1000, "moment": 0})
    assert outs(r)["p"] == approx(0.67 * 1000 + 0.67 * 30000, abs=1) and "max_work_mass" not in outs(r)
    r = calc(client, eng, "main_bearing", {**BRG, "work_mass": 3000})
    assert not checks(r)["靜安全係數"]["ok"]
    calc(client, eng, "main_bearing", {**BRG, "mode": "direct", "fa": 0, "fr": 0, "moment": 0}, 422)

    r = calc(client, eng, "clamp", CLAMP)
    o = outs(r)
    reff = 2 / 3 * (150**3 - 110**3) / (150**2 - 110**2)
    area = math.pi / 4 * (260**2 - 200**2)
    t = 0.15 * 3.5 * area * reff * 2 / 1000
    assert o["r_eff"] == approx(reff, abs=0.01) and o["torque"] == approx(t, abs=0.1) and r["ok"]
    assert o["p_need"] == approx(500 * 1.5 * 1000 / (0.15 * reff * 2 * area), abs=0.01)
    r = calc(client, eng, "clamp", {**CLAMP, "rated": 600})
    assert not checks(r)["需求 × 安全係數 ≤ 型錄額定"]["ok"]
    r = calc(client, eng, "clamp", {"type": "spring", "spring_force": 10000, "faces": 2, "mu": 0.15, "ring_od": 300, "ring_id": 220, "required": 500})
    assert outs(r)["torque"] == approx(0.15 * 10000 * reff * 2 / 1000, abs=0.1) and not r["ok"]
    assert outs(r)["f_need"] == approx(500 * 1.5 * 1000 / (0.15 * reff * 2), abs=1)
    assert any("氣壓" in n for n in calc(client, eng, "clamp", {**CLAMP, "type": "pneumatic"})["notes"])
    for bad in ({"ring_id": 300}, {"piston_id": 300}, {"type": "spring"}, {"required": 0}):
        calc(client, eng, "clamp", {**CLAMP, **bad}, 422)


def _class(client, admin, name, keys):
    fields = [{"key": k, "label": label, "type": "text"} for k, label in keys]
    return ok(client.post("/api/part-classes", headers=admin, json={"name": name, "spec_fields": fields}), 201)


def test_sources_links_and_stale(client, admin, make_user):
    eng = make_user("eng")
    mc = _class(client, admin, "伺服馬達", [("rated_t", "額定扭矩"), ("peak_t", "最大扭矩"), ("rotor_j", "轉子慣量"),
                                          ("rated_rpm", "額定轉速"), ("max_rpm", "最高轉速")])
    motor = ok(client.post("/api/parts", headers=eng, json={
        "part_number": "SV-400W", "name": "伺服馬達 400W", "part_class_id": mc["id"],
        "specs": {"rated_t": "1.27 N·m", "peak_t": "3.82", "rotor_j": "0.67 kg·cm²", "rated_rpm": "3000", "max_rpm": "6000"}}), 201)
    src = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "axis_motor", "part_id": motor["id"]}))
    assert src["values"] == {"rated_t": 1.27, "max_t": 3.82, "motor_j": 0.67, "rated_rpm": 3000, "max_rpm": 6000}
    bc = _class(client, admin, "交叉滾子軸承", [("Cr", "動額定負荷"), ("C0r", "靜額定負荷"), ("dp", "節圓直徑")])
    crb = ok(client.post("/api/parts", headers=eng, json={"part_number": "CRB-148", "name": "交叉滾子軸承", "part_class_id": bc["id"],
                                                         "specs": {"Cr": "41.7 kN", "C0r": "77200 N", "dp": "148"}}), 201)
    assert ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "main_bearing", "part_id": crb["id"]}))["values"] == \
        {"c": 41.7, "c0": 77.2, "dp": 148}
    fc = _class(client, admin, "凸輪從動件", [("C", "C"), ("C0", "C0"), ("D", "外徑"), ("B", "寬度")])
    cf = ok(client.post("/api/parts", headers=eng, json={"part_number": "CF-30", "name": "凸輪從動件", "part_class_id": fc["id"],
                                                        "specs": {"C": "12.5", "C0": "15", "D": "30", "B": "14"}}), 201)
    assert ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "roller_cam", "part_id": cf["id"]}))["values"] == \
        {"roller_c": 12.5, "roller_c0": 15, "roller_d": 30, "roller_w": 14}

    # 料號重量、組立 BOM 總重
    tbl = upload(client, eng, "RT250A0001", title="轉盤")
    ok(client.post("/api/items", headers=eng, json={"number": "RT250A0001", "name": "轉盤", "weight": 35}), 201)
    assert ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "axis_motor", "document_id": tbl["id"]}))["values"] == \
        {"body_mass": 35}
    asm = upload(client, eng, "RT251B0000", title="轉盤組立")
    assert put_bom(client, eng, asm["id"], [{"find_no": "1", "child_document_id": tbl["id"], "quantity": 2}]).status_code == 200
    v = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "main_bearing", "document_id": asm["id"]}))
    assert v["values"] == {"table_mass": 70} and "BOM 總重" in v["fields"]["table_mass"]

    # 同案帶入：凸輪 → 馬達 → 夾緊
    cam = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "roller_cam", "title": "RT250 凸輪", "inputs": CAM}))
    assert [x["number"] for x in ok(client.get("/api/mech-calc/link-sources", headers=eng, params={"tool": "axis_motor"}))["items"]] == \
        [cam["number"]]
    s = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "axis_motor", "part_id": motor["id"], "run_id": cam["id"]}))
    assert s["values"]["ratio"] == 24 and s["links"] == {"ratio": {"run_id": cam["id"], "key": "ratio"}}
    assert s["fields"]["ratio"].endswith(cam["number"])
    assert client.get("/api/mech-calc/source", headers=eng, params={"tool": "clamp", "run_id": cam["id"]}).status_code == 422
    mrun = ok(client.post("/api/mech-calc/runs", headers=eng, json={
        "tool": "axis_motor", "title": "RT250 C 軸", "inputs": {**MOTOR, **s["values"], "cut_t": 300}, "part_id": motor["id"],
        "source_fields": list(s["fields"]), "source_links": s["links"]}))
    assert not mrun["stale"] and mrun["source_links"]["ratio"]["number"] == cam["number"]
    bad = {"tool": "axis_motor", "inputs": MOTOR, "source_links": {"ratio": {"run_id": cam["id"], "key": "torque"}}}
    assert client.post("/api/mech-calc/runs", headers=eng, json=bad).status_code == 422
    s2 = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "clamp", "run_id": mrun["id"]}))
    crun = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "clamp", "inputs": {**CLAMP, **s2["values"]},
                                                                    "source_fields": list(s2["fields"]), "source_links": s2["links"]}))
    assert crun["inputs"]["required"] == 300 and crun["ok"]  # C 軸只有切削扭矩，沒有重力
    # 凸輪改成雙頭 → 馬達紀錄需重新計算
    ok(client.put(f"/api/mech-calc/runs/{cam['id']}", headers=eng, json={"inputs": {**CAM, "starts": 2}}))
    r = ok(client.get(f"/api/mech-calc/runs/{mrun['id']}", headers=eng))
    assert r["stale"] and r["stale_fields"] == [{"key": "ratio", "label": "凸輪減速比", "old": 24, "new": 12}]
    # 外購件規格改了也需重新計算
    ok(client.patch(f"/api/parts/{motor['id']}", headers=eng, json={"specs": {**motor["specs"], "rated_t": "2.39"}}))
    r = ok(client.get(f"/api/mech-calc/runs/{mrun['id']}", headers=eng))
    assert {x["key"] for x in r["stale_fields"]} == {"ratio", "rated_t"}
    rc = ok(client.post(f"/api/mech-calc/runs/{mrun['id']}/recheck", headers=eng))
    assert not rc["run"]["stale"] and rc["run"]["inputs"]["ratio"] == 12 and rc["run"]["inputs"]["rated_t"] == 2.39
    assert rc["diff"]["慣量比"]["after"] == approx(rc["diff"]["慣量比"]["before"] * 4, rel=1e-3)
    # 複製保留帶入來源
    cp = ok(client.post(f"/api/mech-calc/runs/{mrun['id']}/copy", headers=eng))
    assert cp["source_links"]["ratio"]["run_id"] == cam["id"] and not cp["stale"]
    # 刪除來源紀錄 → 帶入欄位改為手動值，不再標示
    ok(client.delete(f"/api/mech-calc/runs/{cam['id']}", headers=eng))
    r = ok(client.get(f"/api/mech-calc/runs/{mrun['id']}", headers=eng))
    assert r["source_links"] == {} and "ratio" not in r["source_fields"] and not r["stale"]


def test_to_calc_kinds_settings_export(client, admin, make_user):
    eng = make_user("eng")
    doc = upload(client, eng, "RT250A0000", title="轉盤組立")
    mrun = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "axis_motor", "title": "C 軸馬達", "inputs": MOTOR,
                                                                    "document_id": doc["id"]}))
    r = ok(client.post(f"/api/mech-calc/runs/{mrun['id']}/to-calc", headers=eng, json={"doc_number": "CAL-0301", "title": "C 軸馬達選型"}))
    sheet = ok(client.get(f"/api/documents/{r['calc_document']['id']}/calc-sheet", headers=eng))
    assert sheet["kind"] == "motor" and len(sheet["results"]) == 4
    brun = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "main_bearing", "inputs": BRG}))
    r = ok(client.post(f"/api/mech-calc/runs/{brun['id']}/to-calc", headers=eng, json={"doc_number": "CAL-0302"}))
    assert ok(client.get(f"/api/documents/{r['calc_document']['id']}/calc-sheet", headers=eng))["kind"] == "bearing"

    cfg = ok(client.put("/api/mech-calc/settings", headers=admin, json={"axis_motor": {"inertia_max": 3}, "main_bearing": {"static_sf": 10}}))
    assert cfg["axis_motor"]["torque_margin"] == 0.8
    assert not checks(calc(client, eng, "axis_motor", MOTOR))["慣量比"]["ok"]
    r = calc(client, eng, "main_bearing", BRG)
    assert not r["ok"] and checks(r)["靜安全係數"]["limit"] == 10
    ok(client.put("/api/mech-calc/settings", headers=admin, json={"clamp": {"sf": 7}, "roller_cam": {"sigma_allow": 500}}))
    assert not calc(client, eng, "clamp", CLAMP)["ok"] and not checks(calc(client, eng, "roller_cam", CAM))["最大接觸應力"]["ok"]

    xl = client.get(f"/api/mech-calc/runs/{mrun['id']}/export.xlsx", headers=eng)
    vals = [c for row in load_workbook(io.BytesIO(xl.content)).active.iter_rows(values_only=True) for c in row if c is not None]
    assert "C 軸（垂直旋轉軸）" in vals and "實效扭矩 Trms" in vals and "慣量比" in vals

"""P61：搖擺頭主軸。"""

import io
import math

import numpy as np
import pytest
from openpyxl import load_workbook
from pytest import approx

from app.services import spindle_tools as sp
from tests.test_calcs import ok
from tests.test_rotary_drive import MOTOR

G = 9.80665
CUT = {"op": "mill", "material": "S45C", "tool_d": 63, "teeth": 5, "fz": 0.15, "ap": 3, "ae": 40, "vc": 200, "fr_ratio": 0.4,
       "drive": "builtin", "p_s1": 15, "p_s6": 22, "base_rpm": 1500, "max_rpm": 12000}
BRG = {"front_arr": "db2", "front_angle": "15", "front_d": 70, "front_od": 110, "front_c": 48, "front_c0": 44, "front_pre": 400,
       "rear_type": "roller", "rear_d": 60, "rear_od": 95, "rear_c": 64, "rear_c0": 91, "span": 300, "nose": 100, "fr_cut": 2000,
       "fa_cut": 1000, "drive": "builtin", "rpm_avg": 5000, "rpm_max": 12000, "lube": "oilair", "hours": 20000}
STIFF = {"kf": 400, "kr": 250, "span": 250, "nose": 100, "shaft_d": 80, "shaft_id": 30, "nose_d": 90, "nose_id": 30, "tool_l": 80,
         "tool_d": 40, "e_mod": 206, "force": 1500, "allow_um": 50}
SWIVEL = {"mass": 250, "cg_r": 80, "cg_phase": 0, "min_angle": -110, "max_angle": 110, "balance": "none", "friction_t": 20,
          "motor_t": 600, "brake_t": 250}
CYL = {"balance": "cylinder", "cyl_d": 300, "cyl_phase": 0, "cyl_rb": 100, "cyl_beta": 180, "cyl_f0": 2000, "cyl_l0": 400, "cyl_k": 2}


@pytest.fixture
def eng(make_user):
    return make_user("eng")


def calc(client, headers, tool, inputs, status=200):
    return ok(client.post(f"/api/mech-calc/{tool}/compute", headers=headers, json={"inputs": inputs}), status)


def outs(res):
    return {o["key"]: o["value"] for o in res["outputs"]}


def checks(res):
    return {c["name"]: c for c in res["checks"]}


def curve(res, title):
    return next(cv for cv in res["extra"]["curves"] if cv["title"] == title)


def test_cutting_power(client, admin, eng):
    tools = {t["key"]: t for t in ok(client.get("/api/mech-calc/tools", headers=eng))["tools"]}
    assert {tools[k]["group"] for k in sp.SPINDLE_TOOLS} == {"搖擺頭與主軸"}
    r = calc(client, eng, "cutting_power", CUT)
    o = outs(r)
    n = 1000 * 200 / (math.pi * 63)
    vf = 0.15 * 5 * n
    pc = 3 * 40 * vf * 2500 / 60e6
    tq = pc * 9550 / n
    assert o["rpm"] == approx(n, abs=0.5) and o["vf"] == approx(vf, abs=0.5)
    assert o["mrr"] == approx(3 * 40 * vf / 1000, abs=0.05) and o["pc"] == approx(pc, abs=1e-3)
    assert o["torque"] == approx(tq, abs=0.01) and o["fc"] == approx(2000 * tq / 63, abs=0.5)
    assert o["f_radial"] == approx(2000 * tq / 63 * math.sqrt(1.16), abs=1)
    # n < 基底轉速：恆扭矩區
    assert o["p_avail_s1"] == approx(15 * n / 1500, abs=0.01) and o["t_avail_s6"] == approx(22 * 9550 / 1500, abs=0.1)
    assert r["ok"]
    tc = curve(r, "主軸扭矩－轉速")
    assert [ln["name"] for ln in tc["lines"]] == ["S1 連續", "S6"] and tc["markers"][0]["label"] == "加工點"
    # 恆功率區
    xs, s1 = np.array(tc["x"]), np.array(tc["lines"][0]["values"])
    i = int(np.argmax(xs > 3000))
    assert s1[i] == approx(15 * 9550 / xs[i], rel=1e-3) and s1[1] == approx(15 * 9550 / 1500, rel=1e-3)
    # 皮帶減速：馬達轉速 × 1.5、所需功率 ÷ 效率
    b = outs(calc(client, eng, "cutting_power", {**CUT, "drive": "belt", "ratio": 1.5, "eff": 0.95}))
    assert b["motor_rpm"] == approx(n * 1.5, abs=1) and b["p_need"] == approx(pc / 0.95, abs=1e-3)
    assert b["p_avail_s1"] == approx(15 * min(1, n * 1.5 / 1500) * 0.95, abs=0.01)
    # 鑽孔、攻牙
    d = calc(client, eng, "cutting_power", {**CUT, "op": "drill", "tool_d": 20, "vc": 80, "feed": 0.25})
    od = outs(d)
    assert od["pc"] == approx(0.25 * 80 * 20 * 2500 / 240000, abs=1e-3) and od["f_axial"] == approx(2500 * 0.25 * 20 / 4, abs=1)
    assert any("概估" in s for s in d["notes"])
    t = outs(calc(client, eng, "cutting_power", {**CUT, "op": "tap", "tap_d": 16, "pitch": 2, "wear": 1.5, "tap_rpm": 300}))
    assert t["torque"] == approx(4 * 16 * 2500 / 8000 * 1.5, abs=0.01) and t["pc"] == approx(30 * 300 / 9550, abs=1e-3)
    # 直接填 kc
    k = outs(calc(client, eng, "cutting_power", {**CUT, "material": "direct", "kc": 1250}))
    assert k["pc"] == approx(pc / 2, abs=1e-3)
    assert calc(client, eng, "cutting_power", {**CUT, "material": "direct"}, 422)
    assert calc(client, eng, "cutting_power", {**CUT, "ae": 80}, 422)
    # 大切深 → NG
    big = calc(client, eng, "cutting_power", {**CUT, "ap": 12})
    assert not checks(big)["所需功率 ÷ S1 可用功率"]["ok"] and not big["ok"]
    assert ok(client.get("/api/mech-calc/settings", headers=admin))["cutting_power"] == {"power_margin": 0.8}


def test_spindle_bearing(client, eng):
    r = calc(client, eng, "spindle_bearing", BRG)
    o = outs(r)
    ra, rb = 2000 * 400 / 300, 2000 * 100 / 300
    assert o["ra_cut"] == approx(ra, abs=0.5) and o["rb_cut"] == approx(rb, abs=0.5)
    fr, fa = ra / 2, 1000 + 400
    assert fa / fr > 0.42
    p = 0.44 * fr + 1.33 * fa
    assert o["front_p"] == approx(p, abs=0.5)
    assert o["front_life"] == approx((48000 / p) ** 3 * 1e6 / (60 * 5000), rel=1e-3)
    assert o["front_s0"] == approx(44000 / max(fr, 0.5 * fr + 0.46 * fa), rel=1e-3)
    assert o["rear_life"] == approx((64000 / rb) ** (10 / 3) * 1e6 / (60 * 5000), rel=1e-3)
    assert o["front_dmn"] == 90 * 12000 and o["rear_dmn"] == 77.5 * 12000
    assert r["ok"]
    # 油脂：前軸承 dmn 超過 1.0×10⁶、後軸承超過 0.6×10⁶
    g = calc(client, eng, "spindle_bearing", {**BRG, "lube": "grease"})
    assert not checks(g)["前軸承 dmn"]["ok"] and checks(g)["前軸承 dmn"]["limit"] == 1e6
    assert checks(g)["後軸承 dmn"]["limit"] == 0.6e6 and any("油氣" in s for s in g["notes"])
    # 皮帶驅動：軸負荷加到反力
    b = calc(client, eng, "spindle_bearing", {**BRG, "drive": "belt", "drive_kw": 15, "drive_d": 150, "belt_factor": 2, "drive_c": 60})
    ob = outs(b)
    fd = 2 * 2000 * (9550 * 15 / 5000) / 150
    assert ob["f_drive"] == approx(fd, abs=0.5)
    assert ob["ra_drive"] == approx(fd * 60 / 300, abs=0.5) and ob["rb_drive"] == approx(fd * 360 / 300, abs=0.5)
    assert ob["front_fr"] == approx((ra + fd * 0.2) / 2, abs=0.5) and ob["rear_p"] == approx(rb + fd * 1.2, abs=0.5)
    gear = outs(calc(client, eng, "spindle_bearing", {**BRG, "drive": "gear", "drive_kw": 15, "drive_d": 150, "gear_angle": 20, "drive_c": 60}))
    assert gear["f_drive"] == approx(fd / 2 / math.cos(math.radians(20)), abs=0.5)
    # 4 列（2 列受軸向）、25°、後軸承角接觸
    q = outs(calc(client, eng, "spindle_bearing", {**BRG, "front_arr": "dbdb4", "front_angle": "25", "rear_type": "angular", "rear_pre": 300}))
    fr4, fa4 = ra / 4, 500 + 400
    assert q["front_p"] == approx(0.41 * fr4 + 0.87 * fa4, abs=0.5)
    assert q["rear_p"] == approx(0.41 * rb / 2 + 0.87 * 300, abs=0.5)
    assert calc(client, eng, "spindle_bearing", {**BRG, "rpm_avg": 13000}, 422)
    # 大負荷 → 壽命 NG
    assert not checks(calc(client, eng, "spindle_bearing", {**BRG, "fr_cut": 6000}))["前軸承壽命"]["ok"]


def test_spindle_stiffness(client, eng):
    r = calc(client, eng, "spindle_stiffness", STIFF)
    o = outs(r)
    E = 206000
    i_l, i_a, i_t = math.pi * (80**4 - 30**4) / 64, math.pi * (90**4 - 30**4) / 64, math.pi * 40**4 / 64
    a = 180
    parts = [1500 * 80**3 / (3 * E * i_t), 1500 * (a**3 - 80**3) / (3 * E * i_a), 1500 * a**2 * 250 / (3 * E * i_l),
             1500 * (1 + a / 250) ** 2 / 4e5, 1500 * (a / 250) ** 2 / 2.5e5]
    for k, v in zip(("d_tool", "d_nose", "d_span", "d_front", "d_rear"), parts):
        assert o[k] == approx(v * 1000, abs=0.01)
    dt = sum(parts) * 1000
    assert o["delta"] == approx(dt, abs=0.01) and o["k_tip"] == approx(1500 / dt, abs=0.1) and r["ok"]
    # 最佳跨距：解析式 dδ/dL = 0 → L³ = 3EI_L·(a/Kf + ... ) 用暴力搜尋對照
    ls = np.arange(60, 1500, 0.25)
    brute = ls[int(np.argmin([sum(sp.tip_parts(1500, 4e5, 2.5e5, L, 100, E * i_l, E * i_a, E * i_t, 80).values()) for L in ls]))]
    assert o["l_opt"] == approx(brute, abs=3)
    assert o["delta_opt"] <= o["delta"]
    assert sum(i["share"] for i in r["extra"]["bars"][0]["items"]) == approx(100, abs=0.2)
    cv = curve(r, "刀尖偏移－軸承跨距")
    assert [m["label"] for m in cv["markers"]] == ["目前", "最佳"] and len(cv["x"]) == 600
    # 跨距很短 → 提示加長；偏移過大 → NG
    s = calc(client, eng, "spindle_stiffness", {**STIFF, "span": 120})
    assert any("加長跨距" in n for n in s["notes"])
    assert not calc(client, eng, "spindle_stiffness", {**STIFF, "force": 3000})["ok"]
    assert calc(client, eng, "spindle_stiffness", {**STIFF, "shaft_id": 80}, 422)


def test_swivel_balance(client, admin, eng):
    r = calc(client, eng, "swivel_balance", SWIVEL)
    o = outs(r)
    assert o["t_gravity"] == approx(250 * G * 0.08, abs=0.1) and o["t_residual"] == o["t_gravity"]
    assert not checks(r)["煞車保持扭矩 ÷ 最大殘餘扭矩"]["ok"]
    cv = curve(r, "扭矩－擺角")
    assert len(cv["x"]) == 221 and [ln["name"] for ln in cv["lines"]] == ["重力扭矩"]
    assert [lm["value"] for lm in cv["limits"]] == [250, -250]
    # 全配重：殘餘約 0
    w = calc(client, eng, "swivel_balance", {**SWIVEL, "balance": "weight", "weight_m": 200, "weight_r": 100})
    ow = outs(w)
    assert ow["weight_full"] == approx(200, abs=0.1) and ow["t_residual"] == approx(0, abs=0.1) and ow["reduction"] == approx(100, abs=0.1)
    # 平衡缸：手算 θ = 0 一點
    t0, ln0 = sp.cylinder_torque(np.array([0.0]), 300, 0, 100, 180, 2000, 400, 2)
    assert ln0[0] == approx(400) and t0[0] == approx(0, abs=1e-9)  # 安裝點在正下方、力通過擺動軸
    t90, ln90 = sp.cylinder_torque(np.array([90.0]), 300, 0, 100, 180, 2000, 400, 2)
    # θ = 90°：安裝點 A = (100, 0)，固定點 P = (0, 300)，l = √(100² + 300²)
    ll = math.hypot(100, 300)
    f = 2000 + 2 * (ll - 400)
    assert ln90[0] == approx(ll) and t90[0] == approx(100 * f * (-300 / ll) / 1000, rel=1e-6)
    c = calc(client, eng, "swivel_balance", {**SWIVEL, **CYL})
    oc = outs(c)
    assert oc["res_suggest"] <= oc["t_residual"] and oc["cyl_stroke"] > 0
    c2 = calc(client, eng, "swivel_balance", {**SWIVEL, **CYL, "cyl_f0": oc["f0_suggest"]})
    assert outs(c2)["t_residual"] == approx(oc["res_suggest"], abs=0.1) and c2["ok"]
    assert [ln["name"] for ln in curve(c2, "扭矩－擺角")["lines"]] == ["重力扭矩", "平衡扭矩", "殘餘扭矩"]
    # 加速扭矩、馬達判定
    a = calc(client, eng, "swivel_balance", {**SWIVEL, "load_j": 20, "alpha": 20, "motor_t": 500})
    assert outs(a)["t_acc"] == 400 and not checks(a)["馬達所需扭矩 ÷ 可用扭矩"]["ok"]
    assert calc(client, eng, "swivel_balance", {**SWIVEL, "min_angle": 120}, 422)
    assert ok(client.get("/api/mech-calc/settings", headers=admin))["swivel_balance"] == {"torque_margin": 0.8, "brake_sf": 1.5}


def test_links_and_exports(client, eng):
    cut = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "cutting_power", "title": "HD 銑削", "inputs": CUT}))
    s = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "spindle_bearing", "run_id": cut["id"]}))
    assert s["values"] == {"fr_cut": outs(cut)["f_radial"], "fa_cut": 0, "rpm_avg": outs(cut)["rpm"]}
    brg = ok(client.post("/api/mech-calc/runs", headers=eng, json={
        "tool": "spindle_bearing", "title": "HD 軸承", "inputs": {**BRG, **s["values"]}, "source_fields": list(s["fields"]),
        "source_links": s["links"]}))
    s2 = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "spindle_stiffness", "run_id": cut["id"]}))
    s3 = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "spindle_stiffness", "run_id": brg["id"]}))
    assert s2["values"] == {"force": outs(cut)["f_radial"]} and s3["values"] == {"span": 300, "nose": 100}
    stf = ok(client.post("/api/mech-calc/runs", headers=eng, json={
        "tool": "spindle_stiffness", "title": "HD 剛性", "inputs": {**STIFF, **s2["values"], **s3["values"]},
        "source_fields": list(s2["fields"]) + list(s3["fields"]), "source_links": {**s2["links"], **s3["links"]}}))
    assert not stf["stale"] and stf["extra"]["curves"][0]["title"] == "刀尖偏移－軸承跨距"
    # 切削條件改了 → 軸承、剛性需重新計算
    ok(client.put(f"/api/mech-calc/runs/{cut['id']}", headers=eng, json={"inputs": {**CUT, "ap": 5}}))
    r = ok(client.get(f"/api/mech-calc/runs/{brg['id']}", headers=eng))
    assert r["stale"] and {x["key"] for x in r["stale_fields"]} == {"fr_cut"}
    r = ok(client.get(f"/api/mech-calc/runs/{stf['id']}", headers=eng))
    assert [x["key"] for x in r["stale_fields"]] == ["force"]
    # 擺頭平衡 ← 傾斜軸馬達
    mot = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "axis_motor", "title": "HD 擺動軸", "inputs": {
        **MOTOR, "axis": "head", "body_j": 0.5, "body_e": 20, "work_shape": "block", "work_a": 200, "work_b": 100, "work_mass": 30}}))
    s4 = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "swivel_balance", "run_id": mot["id"]}))
    assert s4["values"] == {"mass": 60, "cg_r": 20}
    # Excel 與計算書
    bal = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "swivel_balance", "title": "HD 平衡", "inputs": {**SWIVEL, **CYL}}))
    assert bal["inputs"]["cyl_d"] == 300 and bal["extra"]["curves"][0]["lines"][2]["name"] == "殘餘扭矩"
    x = client.get(f"/api/mech-calc/runs/{bal['id']}/export.xlsx", headers=eng)
    vals = [str(c.value) for row in load_workbook(io.BytesIO(x.content)).active.iter_rows() for c in row if c.value is not None]
    assert "最大殘餘扭矩" in vals and "建議缸推力 F₀" in vals
    r = ok(client.post(f"/api/mech-calc/runs/{brg['id']}/to-calc", headers=eng, json={"doc_number": "CAL-0610", "title": "主軸軸承"}))
    sheet = ok(client.get(f"/api/documents/{r['calc_document']['id']}/calc-sheet", headers=eng))
    assert sheet["kind"] == "bearing"

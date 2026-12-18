"""P63：油壓與氣壓迴路。"""

import io
import math

import pytest
from openpyxl import load_workbook
from pytest import approx

from app.services import fluid_tools as ft
from tests.test_calcs import ok
from tests.test_rotary_drive import MOTOR
from tests.test_thermal import LUB

CLAMP = {"type": "hydraulic", "piston_od": 260, "piston_id": 200, "pressure": 3.5, "seal_loss": 5, "ring_od": 300, "ring_id": 220,
         "faces": 2, "mu": 0.15, "required": 500, "stroke": 1.0}
SPRING = {**CLAMP, "type": "spring_hyd", "spring_f": 4000, "spring_n": 12, "spring_k": 2000, "wear": 0.2, "release_s": 0.5}
CYL = {"bore": 63, "rod": 36, "stroke": 300, "load_push": 15000, "load_pull": 10000, "v_push": 50, "v_pull": 80, "pressure": 7, "eff": 0.9,
       "mount": "pin_pin", "buckle_l": 600, "e_mod": 206, "count": 1, "vol_eff": 0.92, "total_eff": 0.85, "motor_rpm": 1450, "pump_rated": 14}
PIPE = {"flow": 11, "pipe_id": 8, "length": 3, "line": "pressure", "rho": 870, "visc": 32, "elbows": 4, "tees": 1, "valves": 1,
        "valve_dp": 0.3, "allow_dp": 1.0}
ACC = {"p0": 4, "p1": 5, "p2": 7, "dv": 200, "cycles": 1, "process": "adiabatic"}
AIR = {"a1_bore": 63, "a1_stroke": 100, "a1_cpm": 6, "a1_act": "double", "a1_n": 2, "pressure": 0.5, "nozzle_d": 1.5, "nozzle_n": 2,
       "nozzle_duty": 0.2, "leak": 0.1, "comp": 500}
A_PISTON = math.pi / 4 * (260**2 - 200**2)
R_EFF = 2 / 3 * (150**3 - 110**3) / (150**2 - 110**2)


@pytest.fixture
def eng(make_user):
    return make_user("eng")


def calc(client, headers, tool, inputs, status=200):
    return ok(client.post(f"/api/mech-calc/{tool}/compute", headers=headers, json={"inputs": inputs}), status)


def outs(res):
    return {o["key"]: o["value"] for o in res["outputs"]}


def checks(res):
    return {c["name"]: c for c in res["checks"]}


def test_clamp_cylinder(client, admin, eng):
    tools = {t["key"]: t for t in ok(client.get("/api/mech-calc/tools", headers=eng))["tools"]}
    assert {tools[k]["group"] for k in ft.FLUID_TOOLS} == {"油壓與氣壓"}
    r = calc(client, eng, "clamp_cylinder", {**CLAMP, "flow": 2})
    o = outs(r)
    f = 3.5 * A_PISTON * 0.95
    assert o["area"] == approx(A_PISTON, abs=0.5) and o["r_eff"] == approx(R_EFF, abs=0.01)
    assert o["force"] == approx(f, abs=1) and o["torque"] == approx(0.15 * f * R_EFF * 2 / 1000, abs=0.1)
    assert o["p_need"] == approx(500 * 1.5 / (0.15 * R_EFF * 2 / 1000) / (A_PISTON * 0.95), abs=1e-3)
    assert o["vol_clamp"] == approx(A_PISTON / 1000, abs=0.01) and o["t_clamp"] == approx(A_PISTON / 1e6 / 2 * 60, abs=0.01)
    assert r["ok"] and r["extra"]["curves"][0]["title"] == "夾緊扭矩－供給壓力"
    # 氣壓：扭矩不足；增壓後 OK；回位彈簧
    pn = calc(client, eng, "clamp_cylinder", {**CLAMP, "type": "pneumatic", "pressure": 0.5})
    assert not checks(pn)["夾緊安全係數"]["ok"]
    bo = outs(calc(client, eng, "clamp_cylinder", {**CLAMP, "type": "booster", "pressure": 0.5, "booster": 10}))
    assert bo["p_cyl"] == 5 and bo["force"] == approx(5 * A_PISTON * 0.95, abs=1)
    rf = outs(calc(client, eng, "clamp_cylinder", {**CLAMP, "return_f": 2000}))
    assert rf["force"] == approx(f - 2000, abs=1)
    assert any("0.4～0.7" in n for n in calc(client, eng, "clamp_cylinder", {**CLAMP, "type": "pneumatic", "pressure": 3})["notes"])
    # 碟形彈簧：磨耗後夾緊力、鬆開壓力
    s = calc(client, eng, "clamp_cylinder", SPRING)
    os_ = outs(s)
    assert os_["spring_total"] == 48000 and os_["force"] == 48000 - 24000 * 0.2
    assert os_["p_release"] == approx((48000 + 24000 * 0.5) / (A_PISTON * 0.95), abs=1e-3)
    assert checks(s)["供給壓力 ÷ 鬆開所需壓力"]["ok"] and s["ok"]
    cv = s["extra"]["curves"][0]
    assert cv["title"] == "夾緊扭矩－磨耗量" and cv["lines"][0]["values"][0] == approx(0.15 * 48000 * R_EFF * 2 / 1000, abs=0.01)
    low = calc(client, eng, "clamp_cylinder", {**SPRING, "pressure": 3})
    assert not checks(low)["供給壓力 ÷ 鬆開所需壓力"]["ok"]
    air = calc(client, eng, "clamp_cylinder", {**SPRING, "type": "spring_air", "pressure": 0.5})
    assert not air["ok"]
    assert calc(client, eng, "clamp_cylinder", {**CLAMP, "piston_id": 300}, 422)
    assert ok(client.get("/api/mech-calc/settings", headers=admin))["clamp_cylinder"] == {"sf": 1.5, "release_margin": 1.2}


def test_hyd_cylinder(client, eng):
    r = calc(client, eng, "hyd_cylinder", CYL)
    o = outs(r)
    a1, a2 = math.pi / 4 * 63**2, math.pi / 4 * (63**2 - 36**2)
    assert o["f_push"] == approx(7 * a1 * 0.9, abs=1) and o["f_pull"] == approx(7 * a2 * 0.9, abs=1)
    q1, q2 = a1 * 50 * 60 / 1e6, a2 * 80 * 60 / 1e6
    assert o["q_push"] == approx(q1, abs=0.01) and o["q_pull"] == approx(q2, abs=0.01)
    qp = max(q1, q2) / 0.92
    assert o["pump_flow"] == approx(qp, abs=0.01) and o["pump_disp"] == approx(qp / 1450 * 1000, abs=0.01)
    assert o["motor_kw"] == approx(7 * qp / 60 / 0.85, abs=0.01) and o["heat_loss"] == approx(7 * qp / 60 / 0.85 * 0.15 * 1000, abs=1)
    assert o["f_buckle"] == approx(math.pi**2 * 206000 * math.pi * 36**4 / 64 / 600**2, abs=1)
    assert r["ok"] and len(r["extra"]["bars"][0]["items"]) == 2
    thin = calc(client, eng, "hyd_cylinder", {**CYL, "rod": 20, "mount": "fix_free"})
    assert outs(thin)["f_buckle"] == approx(math.pi**2 * 206000 * math.pi * 20**4 / 64 / 1200**2, abs=1)
    assert not checks(thin)["挫曲安全係數"]["ok"]
    weak = calc(client, eng, "hyd_cylinder", {**CYL, "load_push": 18000, "pressure": 15})
    assert checks(weak)["推力 ÷ 推出負荷"]["ok"] and not checks(weak)["系統壓力"]["ok"]
    assert not checks(calc(client, eng, "hyd_cylinder", {**CYL, "load_push": 18000}))["推力 ÷ 推出負荷"]["ok"]
    assert calc(client, eng, "hyd_cylinder", {**CYL, "rod": 70}, 422)


def test_pipe_loss(client, eng):
    r = calc(client, eng, "pipe_loss", PIPE)
    o = outs(r)
    a = math.pi / 4 * 0.008**2
    v = 11 / 60000 / a
    re = v * 0.008 / 32e-6
    dyn = 870 * v * v / 2
    lam = 75 / re
    assert o["v"] == approx(v, abs=0.01) and o["re"] == approx(re, abs=1) and o["lam"] == approx(lam, abs=1e-4)
    assert o["dp_pipe"] == approx(lam * 3 / 0.008 * dyn / 1e6, abs=1e-4)
    assert o["dp_fit"] == approx((4 * 1.2 + 1.5 + 0.2) * dyn / 1e6, abs=1e-4)
    assert o["dp_total"] == approx(o["dp_pipe"] + o["dp_fit"] + 0.3, abs=2e-4) and r["ok"] and o["id_suggest"] == 8
    # 紊流 Blasius
    t = outs(calc(client, eng, "pipe_loss", {**PIPE, "flow": 60, "pipe_id": 12.7}))
    assert t["re"] > 2300 and t["lam"] == approx(0.3164 * t["re"] ** -0.25, abs=1e-3) and t["id_suggest"] == 19
    # 流速過快、吸入管建議值
    fast = calc(client, eng, "pipe_loss", {**PIPE, "pipe_id": 6})
    assert not checks(fast)["流速"]["ok"] and outs(fast)["id_suggest"] == 8
    suc = calc(client, eng, "pipe_loss", {**PIPE, "line": "suction"})
    assert checks(suc)["流速"]["limit"] == 1.2 and outs(suc)["id_suggest"] == 15
    assert not checks(calc(client, eng, "pipe_loss", {**PIPE, "allow_dp": 0.3}))["總壓降"]["ok"]
    cv = r["extra"]["curves"][0]
    assert cv["markers"][0]["label"] == "使用點" and cv["limits"][0]["value"] == 1.0


def test_accumulator(client, eng):
    r = calc(client, eng, "accumulator", {**ACC, "leak": 10})
    o = outs(r)
    a0, a1, a2 = 4.1013, 5.1013, 7.1013
    v0 = 200 / ((a0 / a1) ** (1 / 1.4) - (a0 / a2) ** (1 / 1.4)) / 1000
    assert o["v0"] == approx(v0, abs=1e-3) and o["v_suggest"] == 1.4 and o["hold"] == 20 and r["ok"]
    iso = outs(calc(client, eng, "accumulator", {**ACC, "process": "isothermal", "cycles": 2}))
    assert iso["dv_total"] == 400 and iso["v0"] == approx(400 / (a0 / a1 - a0 / a2) / 1000, abs=1e-3)
    hi = calc(client, eng, "accumulator", {**ACC, "p0": 4.8})
    assert not checks(hi)["預充壓 ÷ 最低工作壓"]["ok"]
    assert not checks(calc(client, eng, "accumulator", {**ACC, "p0": 1, "p1": 2, "p2": 7}))["最高工作壓 ÷ 預充壓"]["ok"]
    assert calc(client, eng, "accumulator", {**ACC, "p1": 3}, 422)
    big = calc(client, eng, "accumulator", {**ACC, "dv": 50000})
    assert "v_suggest" not in outs(big) and any("20 L" in n for n in big["notes"])


def test_air_consumption(client, admin, eng):
    r = calc(client, eng, "air_consumption", {**AIR, "a2_bore": 32, "a2_stroke": 50, "a2_cpm": 10, "a2_act": "single", "a2_n": 1})
    o = outs(r)
    ratio = (0.5 + 0.1013) / 0.1013
    q1 = math.pi / 4 * 63**2 * 100 / 1e6 * ratio * 6 * 2 * 2
    q2 = math.pi / 4 * 32**2 * 50 / 1e6 * ratio * 10
    qn = 120 * 0.8 * math.pi / 4 * 1.5**2 * 0.6013 * 2 * 0.2
    assert o["q1"] == approx(q1, abs=0.01) and o["q2"] == approx(q2, abs=0.01) and o["q_nozzle"] == approx(qn, abs=0.01)
    tot = (q1 + q2 + qn) * 1.1
    assert o["q_total"] == approx(tot, abs=0.02) and o["comp_need"] == approx(tot * 1.3, abs=0.1) and r["ok"]
    assert len(r["extra"]["bars"][0]["items"]) == 4
    assert not calc(client, eng, "air_consumption", {**AIR, "comp": 100})["ok"]
    assert calc(client, eng, "air_consumption", {**AIR, "a1_bore": None}, 422)
    assert ok(client.get("/api/mech-calc/settings", headers=admin))["air_consumption"] == {"comp_margin": 1.3, "nozzle_ce": 0.8}


def test_links_and_exports(client, eng):
    mot = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "axis_motor", "title": "RT 馬達",
                                                                   "inputs": {**MOTOR, "clamped": "no", "cut_t": 300}}))
    s = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "clamp_cylinder", "run_id": mot["id"]}))
    assert s["values"] == {"required": outs(mot)["t_cut_hold"]}
    clamp = ok(client.post("/api/mech-calc/runs", headers=eng, json={
        "tool": "clamp_cylinder", "title": "RT 夾緊缸", "inputs": {**SPRING, **s["values"]}, "source_fields": list(s["fields"]),
        "source_links": s["links"]}))
    s2 = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "clamp", "run_id": clamp["id"]}))
    assert s2["values"] == {"spring_force": 43200}
    s3 = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "accumulator", "run_id": clamp["id"]}))
    assert s3["values"] == {"dv": approx(A_PISTON / 1000, abs=0.01)}
    acc = ok(client.post("/api/mech-calc/runs", headers=eng, json={
        "tool": "accumulator", "inputs": {**ACC, **s3["values"]}, "source_fields": list(s3["fields"]), "source_links": s3["links"]}))
    cyl = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "hyd_cylinder", "title": "夾具缸", "inputs": CYL}))
    s4 = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "pipe_loss", "run_id": cyl["id"]}))
    assert s4["values"] == {"flow": outs(cyl)["pump_flow"]}
    lub = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "lubrication", "inputs": LUB}))
    s5 = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "pipe_loss", "run_id": lub["id"]}))
    assert s5["values"] == {"visc": outs(lub)["nu"]}
    s6 = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "cooling", "run_id": cyl["id"]}))
    assert s6["values"] == {"heat_hyd": outs(cyl)["heat_loss"]}
    # 夾緊缸行程改了 → 蓄壓器需重新計算
    ok(client.put(f"/api/mech-calc/runs/{clamp['id']}", headers=eng, json={"inputs": {**SPRING, **s["values"], "stroke": 2}}))
    r = ok(client.get(f"/api/mech-calc/runs/{acc['id']}", headers=eng))
    assert r["stale"] and [x["key"] for x in r["stale_fields"]] == ["dv"]
    # Excel 與計算書
    x = client.get(f"/api/mech-calc/runs/{clamp['id']}/export.xlsx", headers=eng)
    vals = [str(c.value) for row in load_workbook(io.BytesIO(x.content)).active.iter_rows() for c in row if c.value is not None]
    assert "鬆開所需壓力" in vals and "夾緊扭矩" in vals
    rr = ok(client.post(f"/api/mech-calc/runs/{cyl['id']}/to-calc", headers=eng, json={"doc_number": "CAL-0630", "title": "夾具油壓缸"}))
    sheet = ok(client.get(f"/api/documents/{rr['calc_document']['id']}/calc-sheet", headers=eng))
    assert sheet["kind"] == "strength"

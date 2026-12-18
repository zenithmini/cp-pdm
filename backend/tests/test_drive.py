"""P64：工件支撐與其他傳動。"""

import io
import math

import pytest
from openpyxl import load_workbook
from pytest import approx

from app.services import drive_tools as dt
from tests.test_calcs import ok
from tests.test_rotary_drive import MOTOR
from tests.test_spindle import CUT
from tests.test_stiffness import TORSION

TAIL = {"support": "chuck_center", "od": 60, "bore": 0, "length": 500, "e_mod": 206, "density": 7850, "f_radial": 800, "f_tang": 1500,
        "pos": 250, "allow": 20, "thrust": 3000, "center_allow": 2000, "grip": 20000, "grip_mu": 0.2}
WORM = {"method": "simple", "module": 5, "z1": 1, "z2": 40, "d1": 50, "b2": 40, "alpha": 20, "torque": 150, "torque_max": 400, "rpm": 1000,
        "duty": 0.5, "mu_static": 0.1, "ka": 1.25, "area": 0.6, "dt_allow": 50}
WORM_FULL = {**WORM, "method": "full", "wheel_mat": "CuSn12Ni", "hours": 20000, "span": 160, "oil": "mineral", "pm": 1.0}
GEAR = {"method": "simple", "type": "scissors", "module": 3, "z1": 20, "z2": 120, "width": 30, "alpha": 20, "torque": 200, "ka": 1.25,
        "springs": 8, "spring_k": 80, "spring_s": 3, "spring_r": 25, "backlash": 2}
GEAR_FULL = {**GEAR, "method": "full", "grade": "6", "material": "carburized", "hours": 20000, "pinion_rpm": 300}
CMP = {"choice": "cam", "rpm_need": 30, "backlash_allow": 10, "k_need": 500, "torque": 150, "rpm_avg": 5,
       **{f"{k}_{f}": v for k, vals in {"cam": (0.85, 0, 1500, 100, 4), "worm": (0.7, 60, 400, 30, 2), "gear": (0.95, 0, 800, 60, 3),
                                        "dd": (1.0, 0, 300, 300, 5)}.items()
          for f, v in zip(("eff", "backlash", "k", "rpm", "cost"), vals)}}
E = 206000.0
I60 = math.pi / 64 * 60**4


def ap(v, **_):
    """輸出值已依位數四捨五入，用 0.5 % 相對誤差比較。"""
    return approx(v, rel=5e-3, abs=1e-6)


@pytest.fixture
def eng(make_user):
    return make_user("eng")


def calc(client, headers, tool, inputs, status=200):
    return ok(client.post(f"/api/mech-calc/{tool}/compute", headers=headers, json={"inputs": inputs}), status)


def outs(res):
    return {o["key"]: o["value"] for o in res["outputs"]}


def checks(res):
    return {c["name"]: c for c in res["checks"]}


def test_tailstock(client, eng):
    w = 7850 * math.pi / 4 * 60**2 * 500 * 1e-9 * 9.81 / 500  # N/mm
    ei = E * I60
    # 固定－簡支（頭座夾持＋尾座頂心）
    r = calc(client, eng, "tailstock", TAIL)
    o = outs(r)
    assert o["inertia"] == ap(I60, rel=1e-6)
    assert o["d_self"] == ap(w * 500**4 / (185 * ei) * 1000, rel=1e-3)
    assert o["d_cut"] == ap(800 * 250**3 * 250**2 * (1500 + 250) / (12 * ei * 500**3) * 1000, rel=1e-3)
    assert o["r_tail"] == ap(3 * w * 500 / 8 + 800 * 250**2 * (1500 - 250) / (2 * 500**3), rel=1e-3)
    assert o["fa_bearing"] == 3000
    rho_lin = 7850 * math.pi / 4 * 0.06**2
    assert o["fn"] == ap(3.927**2 / (2 * math.pi * 0.25) * math.sqrt(E * 1e6 * I60 * 1e-12 / rho_lin), rel=1e-3)
    assert o["t_grip"] == ap(0.2 * 20000 * 30 / 1000) and o["t_cut"] == ap(1500 * 30 / 1000)
    assert r["ok"]
    # 兩頂心
    o2 = outs(calc(client, eng, "tailstock", {**TAIL, "support": "center_center"}))
    assert o2["d_cut"] == ap(800 * 250**4 / (3 * ei * 500) * 1000, rel=1e-3)
    assert o2["d_self"] == ap(5 * w * 500**4 / (384 * ei) * 1000, rel=1e-3)
    assert o2["r_tail"] == ap(w * 250 + 400, rel=1e-3) and "t_grip" not in o2
    # 懸臂：撓度過大、建議加尾座
    r3 = calc(client, eng, "tailstock", {**TAIL, "support": "cantilever"})
    o3 = outs(r3)
    assert o3["d_cut"] == ap(800 * 250**3 / (3 * ei) * 1000, rel=1e-3)
    assert o3["d_self"] == ap(w * 500**4 / (8 * ei) * 1000, rel=1e-3)
    assert not r3["ok"] and not checks(r3)["總撓度"]["ok"]
    assert any("建議加尾座" in n for n in r3["notes"]) and "r_tail" not in o3
    cv = r3["extra"]["curves"][0]
    assert cv["title"] == "刀尖處撓度－加工位置" and cv["limits"][0]["value"] == 20
    # 直接填質量；空心
    o4 = outs(calc(client, eng, "tailstock", {**TAIL, "bore": 30, "mass": 20}))
    assert o4["weight"] == ap(196.2) and o4["inertia"] == ap(math.pi / 64 * (60**4 - 30**4), rel=1e-6)
    calc(client, eng, "tailstock", {**TAIL, "pos": 600}, 422)
    calc(client, eng, "tailstock", {**TAIL, "bore": 60}, 422)


def test_worm_gear(client, eng):
    r = calc(client, eng, "worm_gear", WORM)
    o = outs(r)
    g = math.atan(5 / 50)
    vs = math.pi * 50 * 1000 / (60000 * math.cos(g))
    assert o["gamma"] == ap(math.degrees(g)) and o["vs"] == ap(vs) and o["d2"] == 200 and o["center"] == 125
    # μ 依滑動速度（對數內插 2 → 3 m/s）
    mu = 0.035 + (0.031 - 0.035) * math.log(vs / 2) / math.log(1.5)
    assert o["mu_used"] == ap(mu, rel=1e-6)
    rho = math.atan(mu / math.cos(math.radians(20)))
    eta = math.tan(g) / math.tan(g + rho)
    assert o["eff"] == ap(eta, rel=1e-6) and o["eff_back"] == ap(math.tan(g - rho) / math.tan(g), rel=1e-6)
    assert o["self_lock"] == 1  # 5.71° ≤ atan(0.1 / cos20°) = 6.07°
    p2 = 150 * 25 * 2 * math.pi / 60
    assert o["p_loss"] == ap(p2 * (1 / eta - 1), rel=1e-6)
    assert o["dt"] == ap(p2 * (1 / eta - 1) * 0.5 / (15 * 0.6), rel=1e-6)
    assert o["ft2"] == 4000
    assert o["sigma_h"] == ap(155 * math.sqrt(4000 * 1.25 / (200 * 40)))
    assert o["sigma_f"] == ap(4000 * 1.25 * 2.5 / (40 * 5))
    assert r["ok"] and any("簡化" in n for n in r["notes"])
    c = r["extra"]["curves"][0]
    assert c["title"] == "效率－導程角" and [x["name"] for x in c["lines"]] == ["正向（蝸桿驅動）", "逆向（蝸輪驅動）"]
    # 指定 μ；兩頭蝸桿不自鎖；過熱判 NG
    o2 = outs(calc(client, eng, "worm_gear", {**WORM, "z1": 2, "mu": 0.05}))
    assert o2["mu_used"] == 0.05 and o2["self_lock"] == 0 and o2["ratio"] == 20
    r3 = calc(client, eng, "worm_gear", {**WORM, "torque": 600, "duty": 1, "area": 0.2})
    assert not checks(r3)["箱體溫升"]["ok"]
    # 完整方法（ISO/TS 14521）
    rf = calc(client, eng, "worm_gear", WORM_FULL)
    of = outs(rf)
    ered = 2 / ((1 - 0.09) / 210000 + (1 - 0.09) / 98100)
    assert of["e_red"] == ap(ered, rel=1e-6)
    shm = 4 / math.pi * math.sqrt(1.0 * 400 * 1.25 * 1000 * ered / 125**3)
    assert of["sigma_hm"] == ap(shm, rel=1e-6)
    zn, zv, zs = (25000 / 20000) ** (1 / 6), math.sqrt(5 / (4 + vs)), math.sqrt(3000 / 3025)
    assert of["z_n"] == ap(zn, rel=1e-6) and of["z_v"] == ap(zv, rel=1e-6) and of["z_s"] == ap(zs, rel=1e-6)
    assert of["sigma_hg"] == ap(520 * zn * zv * zs * 0.89, rel=1e-6)
    assert checks(rf)["齒面安全係數 SH"]["value"] == ap(520 * zn * zv * zs * 0.89 / shm, rel=1e-6)
    assert of["tau_f"] == ap(4000 * 1.25 / (40 * 5) * 0.5 * 1.5 / math.cos(g), rel=1e-6)
    ft1, fr = 4000 * math.tan(g + rho), 4000 * math.tan(math.radians(20)) / math.cos(g)
    i1 = math.pi * (50 - 12) ** 4 / 64
    assert of["delta"] == ap(math.hypot(ft1, fr) * 160**3 / (48 * 210000 * i1) * 1000, rel=1e-6)
    assert rf["ok"] and any("ISO/TS 14521" in n for n in rf["notes"])
    # 完整方法：PAG 降低 μ；齒寬太窄 SH 不足
    assert outs(calc(client, eng, "worm_gear", {**WORM_FULL, "oil": "pag"}))["mu_used"] == ap(mu * 0.85, rel=1e-6)
    rn = calc(client, eng, "worm_gear", {**WORM_FULL, "torque_max": 1500, "wheel_mat": "CuSn12"})
    assert not checks(rn)["齒面安全係數 SH"]["ok"]


def test_backlash_gear(client, eng):
    r = calc(client, eng, "backlash_gear", GEAR)
    o = outs(r)
    tp = 8 * 80 * 3 * 25 / 1000 * 6
    assert o["t_pre"] == ap(tp) and o["t_free"] == ap(tp)
    ft = 2000 * (200 + tp) / 360
    assert o["ft"] == ap(ft)
    assert o["sigma_f"] == ap(ft * 1.25 * 2.8 / (15 * 3), rel=1e-6)
    zh = math.sqrt(2 / (math.cos(math.radians(20)) * math.sin(math.radians(20))))
    assert o["sigma_h"] == ap(189.8 * zh * math.sqrt(ft * 1.25 * 7 / (60 * 15 * 6)), rel=1e-6)
    rb2 = 180 * math.cos(math.radians(20)) / 1000
    k1 = 14 * 15 * 1e6 * rb2**2 / (180 / math.pi * 60)
    assert o["kt_single"] == ap(k1, rel=1e-6) and o["kt_arcmin"] == ap(2 * k1, rel=1e-6)
    assert r["ok"]
    c = r["extra"]["curves"][0]
    assert c["title"] == "轉盤角度偏移－負荷扭矩" and len(c["lines"]) == 2
    # 預壓不足判 NG
    r2 = calc(client, eng, "backlash_gear", {**GEAR, "spring_s": 1})
    assert not checks(r2)["無背隙範圍 ÷ 最大負荷扭矩"]["ok"]
    # 雙馬達
    r3 = calc(client, eng, "backlash_gear", {**GEAR, "type": "dual_motor", "bias": 2.5, "ratio_m": 10, "motor_rated": 2.0})
    o3 = outs(r3)
    assert o3["t_pre"] == ap(150) and o3["t_free"] == ap(300) and o3["ft"] == ap(2000 * 250 / 360)
    assert o3["kt_single"] == ap(2 * 14 * 30 * 1e6 * rb2**2 / (180 / math.pi * 60), rel=1e-6)
    assert not checks(r3)["偏壓扭矩"]["ok"]
    calc(client, eng, "backlash_gear", {**GEAR, "z1": 12}, 422)
    # 完整方法（ISO 6336）
    rf = calc(client, eng, "backlash_gear", GEAR_FULL)
    of = outs(rf)
    eps = dt.contact_ratio(20, 120, 3, math.radians(20))
    assert of["eps"] == ap(eps) and 1.6 < eps < 1.8
    v = math.pi * 60 * 300 / 60000
    kv = 1 + (14.9 / max(1.25 * ft / 15, 100) + 0.0193) * 20 * v / 100 * math.sqrt(36 / 37)
    assert of["kv"] == ap(kv, rel=1e-6)
    khb = 1.1 + 0.3 * (15 / 60) ** 2
    assert of["khb"] == ap(khb) and of["z_eps"] == ap(math.sqrt((4 - eps) / 3))
    assert of["nl"] == ap(60 * 300 * 20000) and of["znt"] == 1 and of["ynt"] == 1
    assert of["yfa"] == ap(2.8) and of["ysa"] == ap(1.55)
    sh = 189.8 * zh * math.sqrt((4 - eps) / 3) * math.sqrt(ft / (60 * 15) * 7 / 6 * 1.25 * kv * khb)
    assert of["sigma_h"] == ap(sh, rel=1e-6) and of["sigma_hg"] == ap(1500 * 0.95)
    assert of["sigma_fg"] == ap(1000)
    assert rf["ok"] and any("ISO 6336" in n for n in rf["notes"])
    # 簡化與完整量級一致
    assert 0.7 < of["sigma_h"] / o["sigma_h"] < 1.3
    # 壽命係數：短壽命時 ZNT、YNT 提高；調質鋼 SH 不足
    assert dt._znt(1e5) == 1.6 and 1 < dt._znt(1e6) < 1.6 and dt._ynt(1e4) > 1
    rq = calc(client, eng, "backlash_gear", {**GEAR_FULL, "material": "qt"})
    assert not checks(rq)["齒面安全係數 SH"]["ok"]
    # 精度等級影響 KV
    assert outs(calc(client, eng, "backlash_gear", {**GEAR_FULL, "grade": "8"}))["kv"] > kv


def test_drive_compare(client, eng):
    r = calc(client, eng, "drive_compare", CMP)
    o = outs(r)
    p = 150 * 5 * 2 * math.pi / 60
    assert o["worm_heat"] == ap(p * (1 / 0.7 - 1)) and o["dd_heat"] == 0
    assert r["ok"] and len(r["checks"]) == 3
    bars = {b["title"]: b for b in r["extra"]["bars"]}
    assert set(bars) == {"效率", "背隙", "扭轉剛性", "損失發熱", "轉盤最高轉速", "相對成本"}
    tags = {i["label"]: i.get("tag") for i in bars["效率"]["items"]}
    assert tags["滾齒凸輪"] == "採用" and tags["蝸桿蝸輪"] == "不符：背隙、剛性" and tags["直驅馬達"] == "不符：剛性"
    assert tags["背隙消除齒輪"] is None
    assert any("滾齒凸輪、背隙消除齒輪" in n for n in r["notes"])
    r2 = calc(client, eng, "drive_compare", {**CMP, "choice": "worm"})
    assert not r2["ok"] and {i["label"]: i.get("tag") for i in r2["extra"]["bars"][0]["items"]}["蝸桿蝸輪"] == "採用・不符：背隙、剛性"


def test_links_and_exports(client, eng):
    mot = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "axis_motor", "title": "RT 馬達", "inputs": MOTOR}))
    s = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "worm_gear", "run_id": mot["id"]}))
    assert s["values"] == {"torque_max": outs(mot)["t_table_peak"]}
    worm = ok(client.post("/api/mech-calc/runs", headers=eng, json={
        "tool": "worm_gear", "title": "蝸桿轉台", "inputs": {**WORM, **s["values"]}, "source_fields": list(s["fields"]),
        "source_links": s["links"]}))
    s2 = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "axis_motor", "run_id": worm["id"]}))
    assert s2["values"] == {"ratio": 40, "eff": outs(worm)["eff"]}
    s3 = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "backlash_gear", "run_id": mot["id"]}))
    assert s3["values"] == {"torque": outs(mot)["t_table_peak"]}
    gear = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "backlash_gear", "inputs": GEAR}))
    tor = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "torsion_stiffness", "inputs": TORSION}))
    vals = {}
    for src, exp in ((worm, {"worm_eff": outs(worm)["eff"]}), (gear, {"gear_k": outs(gear)["kt_arcmin"]}),
                     (tor, {"cam_k": outs(tor)["k_total_arcmin"]}), (mot, {"rpm_need": outs(mot)["table_rpm"]})):
        sv = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "drive_compare", "run_id": src["id"]}))
        assert sv["values"] == exp
        vals.update(sv["values"])
    cmp_ = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "drive_compare", "inputs": {**CMP, **vals}}))
    assert cmp_["tool"] == "drive_compare"
    cut = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "cutting_power", "inputs": CUT}))
    s4 = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "tailstock", "run_id": cut["id"]}))
    assert s4["values"] == {"f_radial": outs(cut)["f_radial"], "f_tang": outs(cut)["fc"]}
    tail = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "tailstock", "title": "長軸", "inputs": TAIL}))
    s5 = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "main_bearing", "run_id": tail["id"]}))
    assert s5["values"] == {"fa": 3000}
    # 蝸桿模數改了 → 馬達選型需重新計算
    mot2 = ok(client.post("/api/mech-calc/runs", headers=eng, json={
        "tool": "axis_motor", "inputs": {**MOTOR, **s2["values"]}, "source_fields": list(s2["fields"]), "source_links": s2["links"]}))
    ok(client.put(f"/api/mech-calc/runs/{worm['id']}", headers=eng, json={"inputs": {**WORM, **s["values"], "z1": 2}}))
    r = ok(client.get(f"/api/mech-calc/runs/{mot2['id']}", headers=eng))
    assert r["stale"] and {x["key"] for x in r["stale_fields"]} == {"ratio", "eff"}
    # Excel 與計算書
    x = client.get(f"/api/mech-calc/runs/{worm['id']}/export.xlsx", headers=eng)
    cells = [str(c.value) for row in load_workbook(io.BytesIO(x.content)).active.iter_rows() for c in row if c.value is not None]
    assert "正向效率（蝸桿驅動）" in cells and "箱體溫升" in cells
    rr = ok(client.post(f"/api/mech-calc/runs/{tail['id']}/to-calc", headers=eng, json={"doc_number": "CAL-0640", "title": "長軸撓度"}))
    sheet = ok(client.get(f"/api/documents/{rr['calc_document']['id']}/calc-sheet", headers=eng))
    assert sheet["kind"] == "strength"

"""P62：熱變位與潤滑。"""

import io
import math

import pytest
from openpyxl import load_workbook
from pytest import approx

from app.services import thermal_tools as tt
from tests.test_calcs import ok
from tests.test_rotary_drive import CAM
from tests.test_spindle import BRG, CUT
from tests.test_stiffness import TORSION

HEAT = {"b1_type": "angular", "b1_n": 2, "b1_d": 70, "b1_od": 110, "b1_c0": 44, "b1_fr": 1333, "b1_fa": 1400,
        "b2_type": "roller", "b2_n": 1, "b2_d": 60, "b2_od": 95, "b2_fr": 667, "b2_fa": 0, "rpm": 5000, "lube": "oilair", "visc": 22,
        "area": 0.35, "cool_share": 0.6, "ambient": 20}
SPG = {"target": "spindle", "shaft_mat": "steel", "house_mat": "cast", "dt_shaft": 20, "dt_house": 12, "span": 300, "nose": 100,
       "fixed": "front", "dt_io": 3, "angle": 15, "dm": 90, "ka": 100, "sp_preload": 400, "allow_um": 20}
TTG = {"target": "turntable", "house_mat": "cast", "dt_house": 12, "cam_mat": "steel", "turret_mat": "steel", "turret_r": 80, "cam_d": 70,
       "dt_cam": 12, "dt_turret": 8, "k_contact": 500, "preload": 1500}
LUB = {"kind": "ball", "dm": 90, "rpm": 5000, "temp": 40, "vg": "22", "ec": "0.5", "cu": 1.8, "p_load": 2449, "l10h": 25000,
       "hours": 20000, "rel": "90", "lube": "oil"}
COOL = {"motor_kw": 3.8, "motor_eff": 0.9, "heat_bearing": 280, "heat_other": 100, "share": 0.8, "medium": "water", "allow_dt": 3,
        "flow": 5, "chiller_kw": 1.0}


@pytest.fixture
def eng(make_user):
    return make_user("eng")


def calc(client, headers, tool, inputs, status=200):
    return ok(client.post(f"/api/mech-calc/{tool}/compute", headers=headers, json={"inputs": inputs}), status)


def outs(res):
    return {o["key"]: o["value"] for o in res["outputs"]}


def checks(res):
    return {c["name"]: c for c in res["checks"]}


def test_bearing_heat(client, admin, eng):
    tools = {t["key"]: t for t in ok(client.get("/api/mech-calc/tools", headers=eng))["tools"]}
    assert {tools[k]["group"] for k in tt.THERMAL_TOOLS} == {"熱變位與潤滑"}
    r = calc(client, eng, "bearing_heat", HEAT)
    o = outs(r)
    # 前軸承：M₀ = 10⁻⁷·f₀·(νn)^(2/3)·dm³（f₀ 油氣 1）；M₁ = 0.001·(P₀/C₀)^0.33·P₁·dm
    m0 = 1e-7 * 1.0 * (22 * 5000) ** (2 / 3) * 90**3
    p0 = max(1333, 0.5 * 1333 + 0.46 * 1400)
    m1 = 0.001 * (p0 / 44000) ** 0.33 * max(1333, 1400 - 133.3) * 90
    assert o["m1"] == approx(2 * (m0 + m1) / 1000, abs=1e-4)
    assert o["h1"] == approx(2 * (m0 + m1) * 5000 / 9550, abs=0.1)
    m0r = 1e-7 * 1.0 * (22 * 5000) ** (2 / 3) * 77.5**3
    h2 = (m0r + 0.0003 * 667 * 77.5) * 5000 / 9550
    assert o["h2"] == approx(h2, abs=0.1) and o["h_total"] == approx(o["h1"] + o["h2"], abs=0.11)
    assert o["dt"] == approx(o["h_total"] * 0.4 / (15 * 0.35), abs=0.1) and o["t_bearing"] == approx(20 + o["dt"], abs=0.1)
    assert r["ok"] and o["dm"] == 90
    assert sum(i["share"] for i in r["extra"]["bars"][0]["items"]) == approx(100, abs=0.3)
    cv = r["extra"]["curves"][0]
    assert cv["title"] == "軸承發熱－轉速" and cv["markers"][0]["label"] == "運轉點"
    # 低速：ν·n < 2000 改用 160×10⁻⁷·f₀·dm³；油脂 f₀ = 2
    lo = outs(calc(client, eng, "bearing_heat", {**HEAT, "b2_type": "none", "lube": "grease", "rpm": 50}))
    m0l = 160e-7 * 2.0 * 90**3
    assert lo["m1"] == approx(2 * (m0l + m1) / 1000, abs=1e-4) and "h2" not in lo
    # 沒冷卻 → 溫升過高
    hot = calc(client, eng, "bearing_heat", {**HEAT, "cool_share": 0})
    assert not checks(hot)["溫升"]["ok"]
    assert calc(client, eng, "bearing_heat", {**HEAT, "b1_od": 60}, 422)
    s = ok(client.get("/api/mech-calc/settings", headers=admin))["bearing_heat"]
    assert s["h_conv"] == 15 and s["f0_angular_oilair"] == 1 and s["f0_cross_bath"] == 4.5


def test_thermal_growth(client, eng):
    r = calc(client, eng, "thermal_growth", SPG)
    o = outs(r)
    assert o["shaft_growth"] == approx(11.5 * 100 * 20 / 1000) and o["house_growth"] == approx(10.5 * 100 * 12 / 1000)
    assert o["tip_z"] == approx(23 - 12.6) and o["float_need"] == approx((11.5 * 20 - 10.5 * 12) * 0.3)
    dr = 11.5 * 90 * 3 / 2 / 1000
    assert o["dr"] == approx(dr, abs=1e-3) and o["da"] == approx(dr / math.tan(math.radians(15)), abs=1e-3)
    assert o["preload_run"] == approx(400 + 100 * dr / math.tan(math.radians(15)), abs=1)
    assert r["ok"] and [c["title"] for c in r["extra"]["curves"]] == ["刀尖 Z 向位移－主軸溫升", "運轉中預壓－內外圈溫差"]
    rear = calc(client, eng, "thermal_growth", {**SPG, "fixed": "rear"})
    assert outs(rear)["tip_z"] == approx((11.5 * 20 - 10.5 * 12) * 0.4) and not checks(rear)["刀尖 Z 向位移"]["ok"]
    hi = calc(client, eng, "thermal_growth", {**SPG, "dt_io": 8})
    assert not checks(hi)["運轉中預壓 ÷ 初始預壓"]["ok"]
    alu = outs(calc(client, eng, "thermal_growth", {**SPG, "house_mat": "direct", "house_mat_a": 23}))
    assert alu["house_growth"] == approx(23 * 100 * 12 / 1000)
    assert calc(client, eng, "thermal_growth", {**SPG, "house_mat": "direct"}, 422)
    # 轉台
    t = calc(client, eng, "thermal_growth", TTG)
    ot = outs(t)
    dc, dr = 10.5 * 115 * 12 / 1000, (11.5 * 35 * 12 + 11.5 * 80 * 8) / 1000
    assert ot["dc"] == approx(dc, abs=0.01) and ot["dr"] == approx(dr, abs=0.01) and ot["delta"] == approx(dr - dc, abs=0.01)
    assert ot["preload_run"] == approx(1500 + 500 * (dr - dc), abs=1) and t["ok"] and "backlash" not in ot
    # 箱體溫升大 → 預壓消失、背隙
    b = calc(client, eng, "thermal_growth", {**TTG, "dt_house": 20})
    ob = outs(b)
    assert ob["preload_run"] < 0 and not checks(b)["運轉中預壓"]["ok"]
    assert ob["backlash"] == approx(-ob["preload_run"] / 500 / 80000 * 206264.806, abs=0.1)
    assert [lm["label"] for lm in b["extra"]["curves"][0]["limits"]] == ["上限", "背隙"]
    cc = outs(calc(client, eng, "thermal_growth", {**TTG, "center_c": 130}))
    assert cc["dc"] == approx(10.5 * 130 * 12 / 1000, abs=0.01)


def test_lubrication(client, eng):
    assert tt.nu1(5000, 90) == approx(4500 / math.sqrt(5000) / math.sqrt(90))
    assert tt.nu1(500, 90) == approx(45000 * 500**-0.83 / math.sqrt(90))
    for g in (22, 68):
        assert tt.visc_at(g, tt.NU100[g], 40) == approx(g, rel=1e-9) and tt.visc_at(g, tt.NU100[g], 100) == approx(tt.NU100[g], rel=1e-9)
    assert tt.visc_at(68, 8.6, 60) < 68
    # ISO 281 a_ISO：κ = 1、ec·Cu/P = 0.1 的球軸承
    inner = 1 - (2.5671 - 1.9987) ** 0.83 * 0.1 ** (1 / 3)
    assert tt.a_iso("ball", 1.0, 0.1) == approx(0.1 * inner**-9.3)
    assert tt.a_iso("ball", 1.0, 5) == 50 and tt.a_iso("ball", 0.05, 0.1) == tt.a_iso("ball", 0.1, 0.1)
    inner_r = 1 - (1.5859 - 1.2348 / 0.5**0.19087) * 0.1**0.4
    assert tt.a_iso("roller", 0.5, 0.1) == approx(0.1 * inner_r**-9.185)
    r = calc(client, eng, "lubrication", LUB)
    o = outs(r)
    assert o["nu"] == approx(22, abs=0.01) and o["kappa"] == approx(22 / o["nu1"], abs=0.01) and r["ok"]
    assert o["lnm"] == approx(o["a_iso"] * 25000, rel=1e-3)
    # VG 太低、溫度高 → κ NG，建議 VG
    lo = calc(client, eng, "lubrication", {**LUB, "vg": "10", "temp": 70})
    olo = outs(lo)
    assert not checks(lo)["黏度比 κ"]["ok"] and olo["vg_suggest"] == 22
    assert [ln["name"] for ln in lo["extra"]["curves"][0]["lines"]] == ["ISO VG 10", "ISO VG 22（建議）"]
    assert lo["extra"]["curves"][0]["limits"][0]["label"] == "ν₁"
    ok22 = calc(client, eng, "lubrication", {**LUB, "vg": "22", "temp": 70})
    assert checks(ok22)["黏度比 κ"]["ok"]
    # 可靠度 99 %、型錄黏度
    r99 = outs(calc(client, eng, "lubrication", {**LUB, "rel": "99", "ec": "0.1", "cu": 0.5}))
    assert r99["lnm"] == approx(0.25 * r99["a_iso"] * 25000, rel=1e-3)
    own = outs(calc(client, eng, "lubrication", {**LUB, "nu40": 30, "nu100": 6}))
    assert own["nu"] == approx(30, abs=0.01)
    assert calc(client, eng, "lubrication", {**LUB, "nu40": 30, "nu100": 40}, 422)
    # 油脂補充週期：tf = 10·(14×10⁶ ÷ (n·√d) − 4d)，70 °C 以上每 15 K 減半
    g = outs(calc(client, eng, "lubrication", {**LUB, "lube": "grease", "grease_type": "ball", "gd": 70, "god": 110, "gb": 20}))
    tf = 10 * (14e6 / (5000 * math.sqrt(70)) - 280)
    assert g["tf"] == approx(tf, abs=1) and g["g_fill"] == 11
    g85 = outs(calc(client, eng, "lubrication", {**LUB, "temp": 85, "lube": "grease", "grease_type": "ball", "gd": 70, "god": 110, "gb": 20}))
    assert g85["tf"] == approx(tf / 2, abs=1)


def test_cooling(client, eng):
    r = calc(client, eng, "cooling", COOL)
    o = outs(r)
    hm = 3800 * (1 / 0.9 - 1)
    q = (hm + 380) * 0.8
    assert o["h_motor"] == approx(hm, abs=0.1) and o["q"] == approx(q, abs=0.1)
    assert o["flow_need"] == approx(q / (1000 * 4180 * 3) * 60000, abs=0.01)
    assert o["dt_actual"] == approx(q / (1000 * 4180 * 5 / 60000), abs=0.01)
    assert o["cap_need"] == approx(q * 1.2 / 1000, abs=1e-3) and r["ok"]
    assert len(r["extra"]["bars"][0]["items"]) == 3 and r["extra"]["curves"][0]["markers"][0]["label"] == "實際流量"
    oil = outs(calc(client, eng, "cooling", {**COOL, "medium": "oil"}))
    assert oil["flow_need"] == approx(q / (870 * 1900 * 3) * 60000, abs=0.01)
    bad = calc(client, eng, "cooling", {**COOL, "chiller_kw": 0.5, "flow": 2})
    assert not checks(bad)["冷卻機額定容量"]["ok"] and not checks(bad)["實際出入口溫差"]["ok"]
    assert calc(client, eng, "cooling", {**COOL, "motor_kw": None, "heat_bearing": None, "heat_other": None}, 422)
    assert calc(client, eng, "cooling", {**COOL, "medium": "direct"}, 422)


def test_links_and_exports(client, eng):
    brg = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "spindle_bearing", "title": "HD 軸承", "inputs": BRG}))
    s = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "bearing_heat", "run_id": brg["id"]}))
    ob = outs(brg)
    assert s["values"] == {"b1_fr": ob["front_fr"], "b1_fa": ob["front_fa"], "rpm": 5000, "b1_d": 70, "b1_od": 110, "b1_c0": 44}
    heat = ok(client.post("/api/mech-calc/runs", headers=eng, json={
        "tool": "bearing_heat", "title": "HD 發熱", "inputs": {**HEAT, **s["values"]}, "source_fields": list(s["fields"]),
        "source_links": s["links"]}))
    oh = outs(heat)
    s2 = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "lubrication", "run_id": heat["id"]}))
    assert s2["values"] == {"rpm": 5000, "dm": 90, "temp": oh["t_bearing"]}
    s3 = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "lubrication", "run_id": brg["id"]}))
    assert s3["values"] == {"l10h": ob["front_life"], "p_load": ob["front_p"]}
    lub = ok(client.post("/api/mech-calc/runs", headers=eng, json={
        "tool": "lubrication", "title": "HD 潤滑", "inputs": {**LUB, **s2["values"], **s3["values"]},
        "source_fields": list(s2["fields"]) + list(s3["fields"]), "source_links": {**s2["links"], **s3["links"]}}))
    assert not lub["stale"]
    # 熱伸長
    s4 = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "thermal_growth", "run_id": heat["id"]}))
    s5 = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "thermal_growth", "run_id": brg["id"]}))
    assert s4["values"] == {"dt_shaft": oh["dt"]} and s5["values"] == {"span": 300, "nose": 100}
    cam = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "roller_cam", "title": "RT 凸輪", "inputs": {**CAM, "preload": 1500}}))
    s6 = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "thermal_growth", "run_id": cam["id"]}))
    assert s6["values"] == {"turret_r": 80, "cam_d": 70, "preload": 1500}
    tor = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "torsion_stiffness", "inputs": TORSION}))
    s7 = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "thermal_growth", "run_id": tor["id"]}))
    assert s7["values"] == {"k_contact": outs(tor)["k_contact"]}
    # 冷卻
    cut = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "cutting_power", "inputs": CUT}))
    s8 = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "cooling", "run_id": cut["id"]}))
    s9 = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "cooling", "run_id": heat["id"]}))
    assert s8["values"] == {"motor_kw": outs(cut)["p_need"]} and s9["values"] == {"heat_bearing": oh["h_total"]}
    # 主軸軸承負荷改了 → 發熱需重新計算；發熱重新計算後 → 潤滑需重新計算
    ok(client.put(f"/api/mech-calc/runs/{brg['id']}", headers=eng, json={"inputs": {**BRG, "fr_cut": 3000}}))
    r = ok(client.get(f"/api/mech-calc/runs/{heat['id']}", headers=eng))
    assert r["stale"] and {x["key"] for x in r["stale_fields"]} == {"b1_fr"}
    ok(client.post(f"/api/mech-calc/runs/{heat['id']}/recheck", headers=eng))
    r = ok(client.get(f"/api/mech-calc/runs/{lub['id']}", headers=eng))
    assert "temp" in {x["key"] for x in r["stale_fields"]}
    # Excel 與計算書
    x = client.get(f"/api/mech-calc/runs/{lub['id']}/export.xlsx", headers=eng)
    vals = [str(c.value) for row in load_workbook(io.BytesIO(x.content)).active.iter_rows() for c in row if c.value is not None]
    assert "黏度比 κ" in vals and "修正額定壽命 L_nm" in vals
    rr = ok(client.post(f"/api/mech-calc/runs/{heat['id']}/to-calc", headers=eng, json={"doc_number": "CAL-0620", "title": "主軸發熱"}))
    sheet = ok(client.get(f"/api/documents/{rr['calc_document']['id']}/calc-sheet", headers=eng))
    assert sheet["kind"] == "bearing"

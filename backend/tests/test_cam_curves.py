"""P59：凸輪曲線與輪廓。"""

import io
import math

import numpy as np
import pytest
from openpyxl import load_workbook
from pytest import approx

from app.services import cam_curves as cc
from tests.test_calcs import ok
from tests.test_rotary_drive import CAM

INDEX = {"curve": "ms", "stops": 12, "theta_h": 120, "cam_rpm": 60, "turret_r": 80, "center": 150, "roller_d": 30, "load_j": 0.5,
         "friction_t": 0, "eff": 0.9, "step": 1}
LEAD = {"z": 24, "starts": 1, "turret_r": 80, "center": 150, "roller_d": 30, "roller_w": 14, "wrap": 60, "index_angle": 90,
        "index_time": 0.8, "curve": "mt", "cam_max_rpm": 1500, "step": 1}
BARREL = {"follower": "translating", "rp": 70, "roller_d": 20, "roller_w": 12, "stroke": 40, "rise_angle": 120, "dwell_high": 60,
          "return_angle": 120, "rise_curve": "ms", "return_curve": "cycloidal", "cam_rpm": 60, "mass": 5, "ext_force": 50, "eff": 0.9,
          "margin": 10, "step": 1}


@pytest.fixture
def eng(make_user):
    return make_user("eng")


def calc(client, headers, tool, inputs, status=200):
    return ok(client.post(f"/api/mech-calc/{tool}/compute", headers=headers, json={"inputs": inputs}), status)


def outs(res):
    return {o["key"]: o["value"] for o in res["outputs"]}


def checks(res):
    return {c["name"]: c for c in res["checks"]}


def test_curve_library():
    for k in cc.CURVES:
        d = cc.sample(k)
        assert d["s"][0] == approx(0, abs=1e-12) and d["s"][-1] == approx(1, abs=1e-9)
        assert np.allclose(d["v"], d["v"][::-1], atol=1e-9), k  # 速度對稱
        assert d["v"][0] == approx(0, abs=1e-9) or k == "harmonic"
    ref = {"ms": (1.76, 5.53, 69.5), "mt": (2.00, 4.89, 61.4), "poly345": (1.875, 5.77, 60.0), "cycloidal": (2.00, 6.28, 39.5),
           "poly4567": (2.1875, 7.51, 52.5), "mcv": (1.28, 8.01, 201.4)}
    for k, (vm, am, jm) in ref.items():
        d = cc.sample(k)
        assert d["vm"] == approx(vm, rel=0.01) and d["am"] == approx(am, rel=0.01) and d["jm"] == approx(jm, rel=0.01), k
    h = cc.sample("harmonic")
    assert h["jm"] is None and h["am"] == approx(math.pi**2 / 2, rel=1e-6)
    rows = {r["key"]: r for r in cc.compare(0.5)}
    assert set(rows) == set(cc.CURVES) and rows["ms"]["avm"] == approx(5.46, rel=0.01)
    # 等速段越長，最大速度越低
    assert cc.sample("mcv", cv=0.7)["vm"] < cc.sample("mcv", cv=0.3)["vm"]


def test_cam_index(client, admin, eng):
    tools = {t["key"]: t for t in ok(client.get("/api/mech-calc/tools", headers=eng))["tools"]}
    assert {tools[k]["group"] for k in ("cam_index", "cam_lead", "cam_barrel")} == {"凸輪曲線"}
    r = calc(client, eng, "cam_index", INDEX)
    o = outs(r)
    beta, th = math.radians(30), 120 / 360 * 60 / 60
    assert o["index_time"] == approx(th, abs=1e-4) and o["dwell_time"] == approx(2 / 3, abs=1e-4)
    assert o["w_max"] == approx(1.76 * beta / th, rel=0.01)
    assert o["a_max"] == approx(5.528 * beta / th**2, rel=0.01)
    assert o["t_out"] == approx(0.5 * o["a_max"], rel=1e-3)
    # 凸輪軸峰值扭矩 = J·(AV)m·β²/th³ ÷ ω凸輪 ÷ 效率
    assert o["t_cam"] == approx(0.5 * 5.458 * beta**2 / th**3 / (2 * math.pi) / 0.9, rel=0.01)
    rc = 150 - 80
    assert o["cam_d"] == 140
    assert o["pressure_angle"] == approx(math.degrees(math.atan(80 * beta * 1.76 / (rc * math.radians(120)))), abs=0.05)
    assert r["ok"]
    cam = r["extra"]["cam"]
    assert cam["curve"] == "ms" and len(cam["compare"]) == 7 and len(cam["dimless"]["ms"]) == 101
    assert len(cam["x"]) == 361 and [s["key"] for s in cam["series"]] == ["s", "v", "a", "j"]
    assert max(cam["series"][0]["values"]) == approx(30, abs=0.01) and cam["pressure_max"] == 30
    # θh 太小 → 壓力角超限
    bad = calc(client, eng, "cam_index", {**INDEX, "theta_h": 60})
    assert not checks(bad)["最大壓力角"]["ok"] and not bad["ok"]
    # 滾子太大 → 根切
    cut = calc(client, eng, "cam_index", {**INDEX, "theta_h": 40, "stops": 24, "turret_r": 30, "center": 60, "roller_d": 50})
    assert not checks(cut)["最小曲率半徑 ÷ 滾子半徑"]["ok"]
    # 簡諧：躍度無限大
    hr = calc(client, eng, "cam_index", {**INDEX, "curve": "harmonic"})
    assert "j_max" not in outs(hr) and any("簡諧" in n for n in hr["notes"])
    # 輸入檢查
    assert calc(client, eng, "cam_index", {**INDEX, "theta_h": 360}, 422)
    assert calc(client, eng, "cam_index", {**INDEX, "center": 90}, 422)
    assert calc(client, eng, "cam_index", {**INDEX, "step": 10}, 422)
    assert calc(client, eng, "cam_index", {**INDEX, "curve": "mcv", "cv_ratio": 0.95}, 422)
    # 設定：放寬壓力角後判 OK
    s = ok(client.get("/api/mech-calc/settings", headers=admin))
    assert s["cam_index"] == {"pressure_max": 30.0, "undercut_factor": 1.0} and s["cam_barrel"]["pressure_oscillating"] == 45
    ok(client.put("/api/mech-calc/settings", headers=admin, json={"cam_index": {"pressure_max": 60}}))
    assert checks(calc(client, eng, "cam_index", {**INDEX, "theta_h": 60}))["最大壓力角"]["ok"]


def test_cam_lead_and_links(client, eng):
    r = calc(client, eng, "cam_lead", LEAD)
    o = outs(r)
    assert o["ratio"] == 24 and o["pitch_angle"] == 15 and o["cam_d"] == 140 and o["engaged"] == 4
    assert o["pressure_angle"] == approx(math.degrees(math.atan(80 / (24 * 70))), abs=1e-3)
    w = 2.0 * math.radians(90) / 0.8
    assert o["w_max"] == approx(w, rel=0.01) and o["a_max"] == approx(4.888 * math.radians(90) / 0.64, rel=0.01)
    assert o["cam_rpm"] == approx(w * 24 * 60 / (2 * math.pi), rel=0.01) and r["ok"]
    assert r["extra"]["cam"]["x_unit"] == "s" and r["extra"]["cam"]["pressure"] is None
    fast = calc(client, eng, "cam_lead", {**LEAD, "index_time": 0.3})
    assert not checks(fast)["凸輪軸轉速"]["ok"]
    j = outs(calc(client, eng, "cam_lead", {**LEAD, "load_j": 2}))
    assert j["t_out"] == approx(2 * j["a_max"], rel=1e-3)
    # 帶入滾齒凸輪傳動與馬達選型
    lead = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "cam_lead", "title": "RT250 凸輪幾何", "inputs": LEAD}))
    idx = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "cam_index", "title": "分割器", "inputs": INDEX}))
    nums = {x["number"] for x in ok(client.get("/api/mech-calc/link-sources", headers=eng, params={"tool": "roller_cam"}))["items"]}
    assert {lead["number"], idx["number"]} <= nums
    s = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "roller_cam", "run_id": lead["id"]}))
    assert s["values"] == {"z": 24, "starts": 1, "turret_r": 80, "cam_d": 140, "pressure_angle": approx(2.726, abs=1e-3)}
    s2 = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "roller_cam", "run_id": idx["id"]}))
    assert s2["values"]["z"] == 12 and s2["values"]["torque_max"] == outs(idx)["t_out"]
    m = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "axis_motor", "run_id": lead["id"]}))
    assert m["values"] == {"ratio": 24}
    run = ok(client.post("/api/mech-calc/runs", headers=eng, json={
        "tool": "roller_cam", "inputs": {**CAM, **s["values"]}, "source_fields": list(s["fields"]), "source_links": s["links"]}))
    assert not run["stale"]
    ok(client.put(f"/api/mech-calc/runs/{lead['id']}", headers=eng, json={"inputs": {**LEAD, "starts": 2}}))
    r = ok(client.get(f"/api/mech-calc/runs/{run['id']}", headers=eng))
    assert {x["key"] for x in r["stale_fields"]} == {"starts", "pressure_angle"}


def test_cam_barrel(client, eng):
    r = calc(client, eng, "cam_barrel", BARREL)
    o = outs(r)
    th = 120 / 360  # 升程時間 s
    assert o["v_max"] == approx(40 * 2.0 / th, rel=0.01)  # 回程用擺線 Vm = 2
    assert o["a_max"] == approx(40 * 6.283 / th**2 / 1000, rel=0.01)
    assert o["f_max"] == approx(5 * o["a_max"] + 50, rel=0.01)
    ri = 70 - 6
    pa = math.degrees(math.atan(40 * 2.0 / math.radians(120) / ri))
    assert o["pressure_angle"] == approx(pa, abs=0.05)
    assert o["cam_len"] == approx(40 + 20 + 20)
    # 扭矩 = F·dy/dθ ÷ 效率，不會超過 Fmax·y′max ÷ 效率
    assert 0 < o["t_cam"] <= o["f_max"] * 40 * 2.0 / math.radians(120) / 1000 / 0.9 + 1e-6
    cam = r["extra"]["cam"]
    assert cam["curves"] == ["ms", "cycloidal"] and cam["series"][0]["unit"] == "mm" and max(cam["series"][0]["values"]) == approx(40)
    # 擺動
    osc = calc(client, eng, "cam_barrel", {**BARREL, "follower": "oscillating", "psi": 25, "arm_l": 150, "inertia": 0.2, "ext_torque": 0})
    oo = outs(osc)
    assert oo["pressure_angle"] == approx(math.degrees(math.atan(150 * math.radians(25) * 2.0 / math.radians(120) / ri)), abs=0.05)
    assert oo["f_max"] == approx(0.2 * oo["a_max"] / 0.15, rel=1e-3)
    assert checks(osc)["最大壓力角"]["limit"] == 45 and any("擺臂" in n for n in osc["notes"])
    # 分度
    ix = calc(client, eng, "cam_barrel", {**BARREL, "follower": "indexing", "stops": 8, "turret_r": 60, "theta_h": 120, "inertia": 0.2})
    oi = outs(ix)
    assert oi["a_max"] == approx(5.528 * math.radians(45) / th**2, rel=0.01)
    assert checks(ix)["最大壓力角"]["value"] == approx(math.degrees(math.atan(60 * math.radians(45) * 1.76 / math.radians(120) / ri)),
                                                    abs=0.05)
    # 升程太快 → 壓力角超限
    assert not checks(calc(client, eng, "cam_barrel", {**BARREL, "rise_angle": 60}))["最大壓力角"]["ok"]
    assert calc(client, eng, "cam_barrel", {**BARREL, "dwell_high": 200}, 422)
    assert calc(client, eng, "cam_barrel", {**BARREL, "roller_w": 150}, 422)


def test_profile_exports(client, eng):
    run = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "cam_barrel", "title": "換刀凸輪", "inputs": BARREL}))
    r = client.get(f"/api/mech-calc/runs/{run['id']}/cam.csv", headers=eng)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    lines = r.content.decode().strip().split("\n")
    assert lines[0] == "theta_deg,x,y,z,follower_mm,pressure_deg" and len(lines) == 362
    row = [float(v) for v in lines[1 + 150].split(",")]  # 高停留：θ = 150°
    assert row[0] == 150 and row[1] == approx(70 * math.cos(math.radians(150)), abs=1e-3) and row[3] == approx(20) and row[4] == approx(40)
    # 滾齒凸輪：點數依包角與減速比
    lead = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "cam_lead", "inputs": {**LEAD, "step": 2}}))
    lines = client.get(f"/api/mech-calc/runs/{lead['id']}/cam.csv", headers=eng).content.decode().strip().split("\n")
    assert lines[0].startswith("theta_deg,phi_deg,x,y,z,axis_x") and len(lines) == 1 + 24 * 60 // 2 + 1
    mid = [float(v) for v in lines[1 + 360].split(",")]  # θ = 0：滾子在喉部
    assert mid[0] == 0 and mid[2] == approx(0, abs=1e-3) and mid[3] == approx(70, abs=1e-3)
    # DXF：結構與線段數（節曲線 + 兩側溝壁）
    d = client.get(f"/api/mech-calc/runs/{run['id']}/cam.dxf", headers=eng)
    assert d.status_code == 200
    txt = d.content.decode("ascii").split("\n")
    pairs = list(zip(txt[0::2], txt[1::2]))
    assert ("0", "SECTION") in pairs and ("2", "ENTITIES") in pairs and pairs[-1] == ("0", "EOF")
    assert sum(1 for p in pairs if p == ("0", "LINE")) == 3 * 360
    assert sum(1 for p in pairs if p == ("8", "WALL")) == 2 * 360
    # 未儲存的預覽
    p = client.post("/api/mech-calc/cam_index/cam-export", headers=eng, params={"fmt": "csv"}, json={"inputs": {**INDEX, "step": 5}})
    assert p.status_code == 200 and len(p.content.decode().strip().split("\n")) == 1 + 73
    assert client.post("/api/mech-calc/cam_index/cam-export", headers=eng, params={"fmt": "pdf"}, json={"inputs": INDEX}).status_code == 422
    assert client.post("/api/mech-calc/bolt/cam-export", headers=eng, json={"inputs": {}}).status_code == 422
    other = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "roller_cam", "inputs": CAM}))
    assert client.get(f"/api/mech-calc/runs/{other['id']}/cam.csv", headers=eng).status_code == 422
    # Excel 匯出與計算書
    x = client.get(f"/api/mech-calc/runs/{run['id']}/export.xlsx", headers=eng)
    ws = load_workbook(io.BytesIO(x.content)).active
    assert any("最大壓力角" in str(c.value) for row in ws.iter_rows() for c in row)
    r = ok(client.post(f"/api/mech-calc/runs/{run['id']}/to-calc", headers=eng, json={"doc_number": "CAL-0590", "title": "換刀凸輪計算"}))
    sheet = ok(client.get(f"/api/documents/{r['calc_document']['id']}/calc-sheet", headers=eng))
    assert sheet["kind"] == "strength"

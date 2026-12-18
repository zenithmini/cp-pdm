"""P60：剛性與分度精度。"""

import io
import math

import pytest
from openpyxl import load_workbook
from pytest import approx

from app.services import stiffness_tools as st
from tests.test_calcs import ok
from tests.test_rotary_drive import BRG, CAM, MOTOR

ARCSEC = 206264.806
TORSION = {"z": 24, "turret_r": 80, "engaged": 2, "pressure_angle": 0, "preload": 1500, "roller_d": 30, "roller_w": 14,
           "contact": "hertz", "ratio": 24, "shaft_d": 40, "shaft_l": 120, "shear_g": 79, "ratio2": 1, "cut_t": 250, "load_j": 1.0,
           "allow_arcsec": 10, "work_r": 150, "allow_um": 10}
TILT = {"km": 3000, "moment": 500, "fa": 2000, "fr": 3000, "ka": 2000, "kr": 1500, "work_h": 150, "work_r": 150, "allow_um": 10}
BUDGET = {"turret_r": 80, "pitch_err": 3, "cum_err": 6, "roller_dia": 2, "roller_runout": 2, "eccentric": 3, "bearing_runout": 2,
          "backlash": 0, "thermal": 2, "encoder_ppr": 1048576, "ratio_total": 24, "torsion": 0, "other": 0, "other_kind": "sys",
          "acc_spec": 20, "rep_spec": 10}
ISO_SMALL = "目標,正1,反1,正2,反2\n0, 1, -1, 3, 1\n90, 4, 2, 4, 2\n"


@pytest.fixture
def eng(make_user):
    return make_user("eng")


def calc(client, headers, tool, inputs, status=200):
    return ok(client.post(f"/api/mech-calc/{tool}/compute", headers=headers, json={"inputs": inputs}), status)


def outs(res):
    return {o["key"]: o["value"] for o in res["outputs"]}


def checks(res):
    return {c["name"]: c for c in res["checks"]}


def test_torsion(client, admin, eng):
    tools = {t["key"]: t for t in ok(client.get("/api/mech-calc/tools", headers=eng))["tools"]}
    assert {tools[k]["group"] for k in st.STIFF_TOOLS} == {"剛性與精度"}
    r = calc(client, eng, "torsion_stiffness", TORSION)
    o = outs(r)
    kc = 1500**0.1 * 14**0.8 / (0.9 * 3.84e-5) / 1000
    assert o["k_contact"] == approx(kc, rel=1e-3)
    k1 = kc * 1e6 * 2 * 0.08**2
    ks = 79e9 * math.pi * 0.04**4 / 32 / 0.12 * 24**2
    k = 1 / (1 / k1 + 1 / ks)
    assert o["k_rollers"] == approx(k1, rel=1e-3) and o["k_shaft"] == approx(ks, rel=1e-3) and o["k_total"] == approx(k, rel=1e-3)
    assert o["defl_arcsec"] == approx(250 / k * ARCSEC, rel=1e-3)
    assert o["defl_um"] == approx(250 / k * 150 * 1000, rel=1e-3)
    assert o["fn"] == approx(math.sqrt(k / 1.0) / (2 * math.pi), rel=1e-3)
    assert r["ok"] and "扭轉自然頻率 ÷ 伺服頻寬" not in checks(r)
    bars = r["extra"]["bars"][0]
    assert bars["items"][0]["label"] == "凸輪與滾子接觸" and sum(i["share"] for i in bars["items"]) == approx(100, abs=0.2)
    assert any("最軟" in n for n in r["notes"])
    # 直接填型錄值、串聯滾子軸承、聯軸器與本體、伺服頻寬
    r2 = calc(client, eng, "torsion_stiffness", {**TORSION, "contact": "direct", "roller_k": 400, "roller_bearing_k": 400,
                                                 "coupling_k": 5000, "table_k": 2e7, "servo_bw": 200})
    o2 = outs(r2)
    k1 = 200 * 1e6 * 2 * 0.08**2
    kc2 = 5000 * 24**2
    assert o2["k_total"] == approx(1 / (1 / k1 + 1 / ks + 1 / kc2 + 1 / 2e7), rel=1e-3)
    assert len(r2["extra"]["bars"][0]["items"]) == 4
    assert checks(r2)["扭轉自然頻率 ÷ 伺服頻寬"]["value"] == approx(o2["fn"] / 200, rel=1e-3)
    # 沒有預壓：用切削扭矩換算滾子負荷
    o3 = outs(calc(client, eng, "torsion_stiffness", {**TORSION, "preload": 0}))
    assert o3["q"] == approx(250000 / 160, rel=1e-3)
    assert calc(client, eng, "torsion_stiffness", {**TORSION, "preload": 0, "cut_t": 0}, 422)
    assert calc(client, eng, "torsion_stiffness", {**TORSION, "contact": "direct"}, 422)
    # 切削扭矩加大 → NG
    big = calc(client, eng, "torsion_stiffness", {**TORSION, "cut_t": 600})
    assert not checks(big)["加工時扭轉偏移"]["ok"]
    # 設定
    assert ok(client.get("/api/mech-calc/settings", headers=admin))["torsion_stiffness"] == {"fn_factor": 3.0}


def test_tilt(client, eng):
    r = calc(client, eng, "tilt_stiffness", TILT)
    o = outs(r)
    th = 500 / 3000 / 60 * math.pi / 180
    assert o["tilt_arcsec"] == approx(10.0, abs=1e-3)
    assert o["dh_tilt"] == approx(th * 150 * 1000, rel=1e-3)
    assert o["dh_total"] == approx(th * 150000 + 3000 / 1500, rel=1e-3)
    assert o["da_total"] == approx(th * 150000 + 1.0, rel=1e-3)
    assert r["ok"] and len(r["extra"]["bars"][0]["items"]) == 4
    r2 = calc(client, eng, "tilt_stiffness", {**TILT, "km_extra": 3000, "ka": None, "kr": None})
    o2 = outs(r2)
    assert o2["km_total"] == 1500 and "da" not in o2 and any("沒有填" in n for n in r2["notes"])
    assert not checks(r2)["工件水平位移"]["ok"]


def test_budget(client, eng):
    r = calc(client, eng, "index_budget", BUDGET)
    o = outs(r)
    um = lambda v: v / 80 * ARCSEC / 1000  # noqa: E731
    res = 1296000 / (1048576 * 24)
    items = [3, 6, um(2), um(2), um(3), um(2), 2, res]
    assert o["roller_dia_arcsec"] == approx(um(2), rel=1e-3) and o["resolution"] == approx(res, rel=1e-3)
    assert o["worst"] == approx(sum(items), rel=1e-3)
    assert o["rss"] == approx(math.sqrt(sum(v * v for v in items)), rel=1e-3)
    assert o["repeat"] == approx(math.sqrt(um(2) ** 2 + um(2) ** 2 + 4 + res**2), rel=1e-3)
    assert r["ok"] and any("最壞情況" in n for n in r["notes"]) and any("轉塔偏心" in n for n in r["notes"])
    bars = r["extra"]["bars"][0]["items"]
    assert bars[0]["label"] == "轉塔偏心" and bars[0]["tag"] == "系統誤差"
    # 其他項列入隨機誤差 → 重複精度變大
    r2 = calc(client, eng, "index_budget", {**BUDGET, "other": 10, "other_kind": "rand"})
    assert outs(r2)["repeat"] == approx(math.sqrt(o["repeat"] ** 2 + 100), rel=1e-3)
    assert not checks(r2)["預估重複精度"]["ok"]


def test_iso230(client, eng):
    r = calc(client, eng, "iso230", {"data": ISO_SMALL, "spec_a": 8, "spec_r": 6})
    o = outs(r)
    s = math.sqrt(2)
    assert o["targets"] == 2 and o["runs"] == 2
    assert o["a"] == approx(2 + 2 * s + 2 * s, abs=0.01)  # 4.828 − (−2.828)
    assert o["r"] == approx(4 * s + 2, abs=0.01) and o["r_up"] == approx(4 * s, abs=0.01)
    assert o["b"] == 2 and o["b_mean"] == 2 and o["e"] == 4 and o["m"] == 2
    assert o["a_up"] == approx(4 * s, abs=0.01)  # (2 + 2s) − (2 − 2s)
    assert r["ok"] is False  # R 7.66 > 6
    assert any("只有 2 次往返" in n for n in r["notes"])
    iso = r["extra"]["iso230"]
    assert iso["targets"] == [0, 90] and iso["up"] == [[1, 4], [3, 4]] and iso["mean_down"] == [0, 2]
    # 範例資料（5 次）
    d = calc(client, eng, "iso230", {"data": st.SAMPLE_ISO, "spec_a": 15, "spec_r": 6})
    assert d["ok"] and not d["notes"] and outs(d)["targets"] == 8
    # 格式錯誤
    for bad in ("0,1,2,3,4", "0,1,2,3\n90,1,2,3", "0,1,2,3,4\n90,1,2,3", "0,1,2,3,4\n0,1,2,3,4", "0,1,2,3,4\n90,1,x,3,4"):
        assert calc(client, eng, "iso230", {"data": bad, "spec_a": 8, "spec_r": 6}, 422)
    # 未排序與 tab 分隔
    t = calc(client, eng, "iso230", {"data": "90\t4\t2\t4\t2\n0\t1\t-1\t3\t1", "spec_a": 8, "spec_r": 8})
    assert outs(t)["a"] == approx(o["a"]) and t["extra"]["iso230"]["targets"] == [0, 90]


def test_links_and_exports(client, eng):
    cam = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "roller_cam", "title": "RT250 凸輪", "inputs": {**CAM, "preload": 1500}}))
    mot = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "axis_motor", "title": "RT250 馬達",
                                                                   "inputs": {**MOTOR, "clamped": "no", "cut_t": 200}}))
    assert outs(mot)["j_table"] > 0
    s = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "torsion_stiffness", "run_id": cam["id"]}))
    assert s["values"]["preload"] == 1500 and s["values"]["ratio"] == 24 and s["values"]["engaged"] == 2
    s2 = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "torsion_stiffness", "run_id": mot["id"]}))
    assert s2["values"] == {"cut_t": 200, "load_j": approx(outs(mot)["j_table"])}
    tor = ok(client.post("/api/mech-calc/runs", headers=eng, json={
        "tool": "torsion_stiffness", "title": "RT250 扭轉", "inputs": {**TORSION, **s["values"], **s2["values"]},
        "source_fields": list(s["fields"]) + list(s2["fields"]), "source_links": {**s["links"], **s2["links"]}}))
    assert not tor["stale"]
    brg = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "main_bearing", "title": "主軸承", "inputs": BRG}))
    s3 = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "tilt_stiffness", "run_id": brg["id"]}))
    assert set(s3["values"]) == {"moment", "fa", "fr"} and s3["values"]["moment"] == outs(brg)["moment"]
    s4 = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "index_budget", "run_id": tor["id"]}))
    assert s4["values"]["torsion"] == outs(tor)["defl_arcsec"] and s4["values"]["turret_r"] == 80
    bud = ok(client.post("/api/mech-calc/runs", headers=eng, json={
        "tool": "index_budget", "inputs": {**BUDGET, **s4["values"]}, "source_fields": list(s4["fields"]), "source_links": s4["links"]}))
    # 馬達切削扭矩改了 → 扭轉需重新計算；扭轉重新計算後 → 預算需重新計算
    ok(client.put(f"/api/mech-calc/runs/{mot['id']}", headers=eng, json={"inputs": {**MOTOR, "clamped": "no", "cut_t": 400}}))
    r = ok(client.get(f"/api/mech-calc/runs/{tor['id']}", headers=eng))
    assert r["stale"] and [x["key"] for x in r["stale_fields"]] == ["cut_t"]
    ok(client.post(f"/api/mech-calc/runs/{tor['id']}/recheck", headers=eng))
    r = ok(client.get(f"/api/mech-calc/runs/{bud['id']}", headers=eng))
    assert [x["key"] for x in r["stale_fields"]] == ["torsion"]
    # ISO 230-2 存檔、Excel 匯出（含量測資料）、計算書
    iso = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "iso230", "title": "RT250 出廠量測",
                                                                   "inputs": {"data": st.SAMPLE_ISO, "spec_a": 15, "spec_r": 6}}))
    assert iso["inputs"]["data"].startswith("# 目標角度") and iso["extra"]["iso230"]["targets"][-1] == 315
    x = client.get(f"/api/mech-calc/runs/{iso['id']}/export.xlsx", headers=eng)
    ws = load_workbook(io.BytesIO(x.content)).active
    vals = [str(c.value) for row in ws.iter_rows() for c in row if c.value is not None]
    assert any(v.startswith("# 目標角度") for v in vals) and "雙向定位精度 A" in vals
    r = ok(client.post(f"/api/mech-calc/runs/{iso['id']}/to-calc", headers=eng, json={"doc_number": "CAL-0600", "title": "分度精度"}))
    sheet = ok(client.get(f"/api/documents/{r['calc_document']['id']}/calc-sheet", headers=eng))
    assert sheet["kind"] == "strength"

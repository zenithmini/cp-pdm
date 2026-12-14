"""P56：配合與公差（ISO 286 偏差、配合查表、干涉配合強度、軸承配合建議、常用配合、其他模組帶入）。"""

import math

import pytest
from pytest import approx

from app.services import fits
from app.services.versioning import VersioningError
from tests.test_calcs import ok, upload
from tests.test_mech_calc import calc, checks, outs

# (尺寸, 記號, 上偏差, 下偏差) μm，對照 JIS B 0401-2 表值
TABLE = [
    (20, "H7", 21, 0), (20, "g6", -7, -20), (50, "k6", 18, 2), (50, "js6", 8, -8), (50, "js7", 12, -12),
    (30, "P7", -14, -35), (100, "M7", 0, -35), (80, "K7", 9, -21), (10, "F8", 35, 13), (160, "s6", 125, 100),
    (250, "r6", 113, 84), (3, "h11", 0, -60), (400, "e8", -125, -214), (25, "N7", -7, -28), (40, "J7", 14, -11),
    (120, "p6", 59, 37), (20, "U7", -33, -54), (60, "S7", -42, -72), (100, "r6", 73, 51), (40, "j6", 11, -5),
    (6, "c11", -70, -145), (450, "d9", -230, -385), (90, "G7", 47, 12), (30, "t6", 54, 41), (2, "K7", 0, -10),
]
PRESS = {"assembly": "shrink", "mode": "grade", "d": 100, "hole": "H7", "shaft": "r6", "shaft_id": 0, "hub_od": 160, "length": 50,
         "shaft_elastic_modulus": 206, "shaft_yield_strength": 345, "hub_elastic_modulus": 206, "hub_yield_strength": 345, "nu": 0.3,
         "mu": 0.14, "rz_shaft": 3.2, "rz_hub": 6.3, "torque": 800, "axial": 0, "alpha": 11.5, "room": 20}
BFIT = {"type": "deep_groove", "bore_d": 50, "outer_d": 90, "rotate": "inner", "load": "normal", "hollow": "no", "housing": "steel"}


def test_iso286_table_values():
    for size, code, up, lo in TABLE:
        d = fits.deviation(size, code)
        assert (d["upper"], d["lower"]) == (up, lo), (size, code, d)
    d = fits.deviation(20, "H7")
    assert d["it"] == 21 and d["max"] == 20.021 and d["min"] == 20.0 and d["kind"] == "hole"
    f = fits.fit(50, "H7", "k6")
    assert f["kind"] == "transition" and f["max_clearance"] == 23 and f["min_clearance"] == -18 and f["system"] == "基孔制"
    f = fits.fit(20, "H7", "g6")
    assert f["kind"] == "clearance" and (f["min_clearance"], f["max_clearance"]) == (7, 41)
    assert fits.fit(100, "H7", "s6")["kind"] == "interference" and fits.fit(20, "G7", "h6")["system"] == "基軸制"
    for bad in ((20, "j8"), (20, "J9"), (20, "t6"), (600, "H7"), (0.5, "H7"), (20, "Q7"), (20, "H")):
        with pytest.raises(VersioningError):
            fits.deviation(*bad)
    with pytest.raises(VersioningError):
        fits.fit(20, "h7", "g6")
    # 解析各種寫法
    assert fits.parse("Ø20H7")["upper_tol"] == 0.021 and fits.parse("φ２０ h6")["lower_tol"] == -0.013
    p = fits.parse("Ø50H7/k6")
    assert p["hole"] == "H7" and p["shaft"] == "k6" and p["fit"]["kind"] == "transition"
    assert fits.try_parse_tol("20") is None and fits.try_parse_tol(20) is None and fits.try_parse_tol("M8") is None
    t = fits.table(25)
    assert t["it"]["IT7"] == 21 and any(r["code"] == "H7" for r in t["rows"]) and not any(r["code"] == "j8" for r in t["rows"])


def test_api_and_fit_tool(client, make_user):
    eng = make_user("eng")
    assert ok(client.get("/api/fits/deviation", headers=eng, params={"size": 50, "code": "k6"}))["upper"] == 18
    assert ok(client.get("/api/fits/fit", headers=eng, params={"size": 50, "hole": "H7", "shaft": "k6"}))["kind_label"] == "過渡配合"
    assert ok(client.get("/api/fits/parse", headers=eng, params={"text": "Ø50H7/k6"}))["size"] == 50
    assert client.get("/api/fits/parse", headers=eng, params={"text": "沒有配合"}).status_code == 422
    assert ok(client.get("/api/fits/table", headers=eng, params={"size": 30}))["it"]["IT6"] == 13

    r = calc(client, eng, "fit", {"size": 50, "hole": "H7", "shaft": "k6"})
    o = outs(r)
    assert o["max_clearance"] == 23 and o["min_clearance"] == -18 and o["hole_max"] == 50.025 and o["shaft_min"] == 50.002
    assert r["ok"] and r["checks"] == [] and "過渡配合" in r["notes"][0]
    z = r["extra"]["zones"][0]
    assert z["kind"] == "transition" and [i["label"] for i in z["items"]] == ["孔 H7", "軸 k6"]
    # 要求間隙範圍
    r = calc(client, eng, "fit", {"size": 20, "hole": "H7", "shaft": "g6", "req_min": 10, "req_max": 50})
    assert not checks(r)["最小間隙"]["ok"] and checks(r)["最大間隙"]["ok"] and not r["ok"]
    for bad in ({"hole": "h7"}, {"shaft": "G6"}, {"size": 600}, {"req_min": 50, "req_max": 10}, {"shaft": ""}):
        calc(client, eng, "fit", {"size": 20, "hole": "H7", "shaft": "g6", **bad}, 422)


def test_press_fit(client, make_user):
    eng = make_user("eng")
    r = calc(client, eng, "press_fit", PRESS)
    o = outs(r)
    # 手算：r6 100 mm = +73/+51、H7 = +35/0 → 干涉 16～73 μm，壓平 0.8 × 9.5 = 7.6
    qa = 100 / 160
    k = ((1 + qa**2) / (1 - qa**2) + 0.3) / 206000 + (1 - 0.3) / 206000
    pmin, pmax = 0.0084 / (100 * k), 0.0654 / (100 * k)
    assert o["i_min"] == 16 and o["i_max"] == 73 and o["smooth"] == 7.6
    assert o["p_min"] == approx(pmin, abs=0.01) and o["p_max"] == approx(pmax, abs=0.01)
    assert o["t_cap"] == approx(pmin * math.pi * 100**2 * 50 * 0.14 / 2 / 1000, rel=1e-3)
    assert o["s_hub"] == approx(2 * pmax / (1 - qa**2), abs=0.1) and o["s_shaft"] == approx(pmax, abs=0.1)
    assert o["heat_temp"] == approx(20 + (0.073 + 0.1) / (11.5e-6 * 100), abs=0.5)
    assert not checks(r)["可傳遞扭矩"]["ok"] and not r["ok"]
    # 改 s6：干涉 36～93 μm，扭矩足夠
    r = calc(client, eng, "press_fit", {**PRESS, "shaft": "s6"})
    o = outs(r)
    assert o["t_cap"] == approx(1960, rel=1e-3) and r["ok"] and checks(r)["熱裝加熱溫度"]["value"] == approx(187.8, abs=0.1)
    # 空心軸、軸向力合力、壓入（不檢查溫度）、直接填干涉量
    r = calc(client, eng, "press_fit", {**PRESS, "shaft": "s6", "shaft_id": 40, "axial": 20000, "assembly": "press"})
    assert "熱裝加熱溫度" not in checks(r) and "可傳遞合力（扭矩＋軸向）" in checks(r)
    assert outs(r)["s_shaft"] == approx(2 * outs(r)["p_max"] / (1 - 0.16), abs=0.2)
    r = calc(client, eng, "press_fit", {**PRESS, "mode": "direct", "i_min": 5, "i_max": 30})
    assert outs(r)["e_min"] == approx(-2.6) and outs(r)["p_min"] == 0 and any("沒有干涉" in n for n in r["notes"])
    for bad in ({"shaft": "g6"}, {"hub_od": 90}, {"shaft_id": 100}, {"nu": 0.6}, {"mode": "direct", "i_min": 30, "i_max": 10},
                {"mode": "direct", "i_min": 0, "i_max": 5}):
        calc(client, eng, "press_fit", {**PRESS, **bad}, 422)


def test_bearing_fit_and_table(client, admin, make_user):
    eng = make_user("eng")
    r = calc(client, eng, "bearing_fit", BFIT)
    o = outs(r)
    # 50 mm 內圈 Δdmp −12；k5 +13/+2 → 干涉 2～25 μm；殼孔 90 H7 +35/0、外圈 ΔDmp −15 → 間隙 0～50
    assert "建議軸 k5、殼孔 H7" in r["notes"][0]
    assert (o["inner_max_clear"], o["inner_min_clear"]) == (-2, -25) and (o["outer_max_clear"], o["outer_min_clear"]) == (50, 0)
    assert r["ok"] and r["extra"]["press_preset"] == {"mode": "direct", "assembly": "press", "d": 50, "i_min": 2, "i_max": 25, "hub_od": 60}
    assert [z["kind"] for z in r["extra"]["zones"]] == ["interference", "clearance"]
    # 依 P／Cr：0.15 → 重負荷 → n6
    r = calc(client, eng, "bearing_fit", {**BFIT, "load": "auto", "p": 3000, "cr": 20})
    assert outs(r)["p_cr"] == 0.15 and "建議軸 n6" in r["notes"][0]
    # 外圈旋轉：殼孔 N7、軸 h6；交叉滾子
    r = calc(client, eng, "bearing_fit", {**BFIT, "rotate": "outer"})
    assert "軸 h6、殼孔 N7" in r["notes"][0] and r["ok"]
    r = calc(client, eng, "bearing_fit", {**BFIT, "type": "crossed", "bore_d": 110, "outer_d": 160, "housing": "light"})
    assert "軸 h5、殼孔 H7" in r["notes"][0] and any("型錄" in n for n in r["notes"]) and any("輕合金" in n for n in r["notes"])
    # 自訂公差太鬆 → 旋轉圈平均不是干涉
    r = calc(client, eng, "bearing_fit", {**BFIT, "shaft_code": "g6"})
    assert not r["ok"] and "使用自訂公差" in r["notes"][0]
    for bad in ({"outer_d": 40}, {"load": "auto"}, {"shaft_code": "H7"}, {"bore_d": 2}):
        calc(client, eng, "bearing_fit", {**BFIT, **bad}, 422)

    # 建議表：管理員可改
    t = ok(client.get("/api/fits/bearing-table", headers=eng))
    assert len(t["rows"]) == len(t["defaults"])
    assert client.put("/api/fits/bearing-table", headers=eng, json={"rows": t["rows"]}).status_code == 403
    rows = [dict(x) for x in t["rows"]]
    for x in rows:
        if x["group"] == "ball" and x["rotate"] == "inner" and x["load"] == "normal" and x["d_max"] == 100:
            x["shaft"] = "m5"
    ok(client.put("/api/fits/bearing-table", headers=admin, json={"rows": rows}))
    assert "建議軸 m5" in calc(client, eng, "bearing_fit", BFIT)["notes"][0]
    for bad in ([], [{**rows[0], "shaft": "K6"}], [{**rows[0], "group": "x"}], [{**rows[0], "d_max": "abc"}]):
        assert client.put("/api/fits/bearing-table", headers=admin, json={"rows": bad}).status_code == 422

    # 外購件規格帶入內外徑、Cr、種類
    pc = ok(client.post("/api/part-classes", headers=admin, json={"name": "軸承", "spec_fields": [
        {"key": "d", "label": "內徑", "type": "text"}, {"key": "D", "label": "外徑", "type": "text"},
        {"key": "Cr", "label": "動額定負荷", "type": "text"}]}), 201)
    part = ok(client.post("/api/parts", headers=eng, json={"part_number": "BRG-32010", "name": "圓錐滾子軸承 32010", "part_class_id": pc["id"],
                                                         "specs": {"d": "50", "D": "80 mm", "Cr": "61 kN"}}), 201)
    s = ok(client.get("/api/mech-calc/source", headers=eng, params={"tool": "bearing_fit", "part_id": part["id"]}))
    assert s["values"] == {"bore_d": 50, "outer_d": 80, "cr": 61, "type": "tapered"}


def test_common_fits(client, admin, make_user):
    eng = make_user("eng")
    items = ok(client.get("/api/fits/common", headers=eng))["items"]
    assert [f"{x['hole']}/{x['shaft']}" for x in items[:3]] == ["H7/g6", "H7/h6", "H7/js6"] and len(items) == 12
    assert {x["shaft"]: x["kind"] for x in items}["s6"] == "interference"
    body = {"hole": "H7", "shaft": "k5", "usage": "凸輪軸角接觸軸承座", "sort": -1}
    assert client.post("/api/fits/common", headers=eng, json=body).status_code == 403
    x = ok(client.post("/api/fits/common", headers=admin, json=body), 201)
    assert x["kind_label"] == "過渡配合"
    assert ok(client.get("/api/fits/common", headers=eng))["items"][0]["id"] == x["id"]
    x = ok(client.put(f"/api/fits/common/{x['id']}", headers=admin, json={**body, "is_active": False}))
    assert x["is_active"] is False
    assert all(i["id"] != x["id"] for i in ok(client.get("/api/fits/common", headers=eng, params={"active": True}))["items"])
    for bad in ({**body, "hole": "h7"}, {**body, "shaft": "K5"}, {**body, "shaft": "zz"}):
        assert client.post("/api/fits/common", headers=admin, json=bad).status_code == 422
    assert client.delete(f"/api/fits/common/{x['id']}", headers=admin).status_code == 204
    assert client.delete(f"/api/fits/common/{x['id']}", headers=admin).status_code == 404


def test_other_modules_and_calc_kind(client, admin, make_user):
    eng = make_user("eng")
    # 首件檢驗：公稱欄寫「20H7」，上下公差空白時換算；有填時以填的為準
    shaft = upload(client, eng, "RSH320AB0000")
    ok(client.post(f"/api/documents/{shaft['id']}/release", headers=admin))
    x = ok(client.post("/api/inspections", headers=eng, json={"document_id": shaft["id"], "sample_size": 1}), 201)
    items = [{"balloon": "1", "characteristic": "軸承座孔", "nominal": "Ø20H7", "unit": "mm"},
             {"balloon": "2", "characteristic": "軸徑", "nominal": "20 h6", "upper_tol": 0, "lower_tol": -0.01, "unit": "mm"}]
    x = ok(client.put(f"/api/inspections/{x['id']}", headers=eng, json={"items": items}))
    it = x["items"]
    assert (it[0]["nominal"], it[0]["upper_tol"], it[0]["lower_tol"]) == (20, 0.021, 0)
    assert (it[1]["nominal"], it[1]["upper_tol"], it[1]["lower_tol"]) == (20, 0, -0.01)
    # 公差分析
    asm = upload(client, eng, "RSH320AA0000", title="組立")
    s = ok(client.post("/api/tolerance-stacks", headers=eng, json={"document_id": asm["id"], "title": "軸向間隙"}), 201)
    s = ok(client.put(f"/api/tolerance-stacks/{s['id']}", headers=eng, json={"items": [
        {"label": "軸承座孔", "direction": 1, "nominal": "Ø30H7"}, {"label": "軸", "direction": -1, "nominal": "30g6"}]}))
    assert [(i["nominal"], i["upper_tol"], i["lower_tol"]) for i in s["items"]] == [(30, 0.021, 0), (30, -0.007, -0.02)]

    # 寫入計算書：類別「配合」
    r = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "press_fit", "inputs": {**PRESS, "shaft": "s6"}, "title": "熱裝轉盤"}))
    calc_doc = ok(client.post(f"/api/mech-calc/runs/{r['id']}/to-calc", headers=eng,
                              json={"doc_number": "CAL-0901", "title": "轉盤熱裝"}))["calc_document"]
    sheet = ok(client.get(f"/api/documents/{calc_doc['id']}/calc-sheet", headers=eng))
    assert sheet["kind"] == "fit"

    # 材料帶入：選軸材料，材料強度改了 → 需重新計算
    m = next(x for x in ok(client.get("/api/materials", headers=eng))["items"] if x["code"] == "SCM440")
    r = ok(client.post("/api/mech-calc/runs", headers=eng, json={
        "tool": "press_fit", "inputs": {**PRESS, "shaft": "s6", "shaft_material": "SCM440", "shaft_elastic_modulus": 205,
                                        "shaft_yield_strength": 835}}))
    assert set(r["source_fields"]) >= {"shaft_yield_strength", "shaft_elastic_modulus"} and not r["stale"]
    ok(client.put(f"/api/materials/{m['id']}", headers=admin, json={**m, "yield_strength": 785}))
    r = ok(client.get(f"/api/mech-calc/runs/{r['id']}", headers=eng))
    assert r["stale"] and r["stale_fields"] == [{"key": "shaft_yield_strength", "label": "軸降伏強度", "old": 835, "new": 785}]


def test_drawing_fit_deviations_and_migration(client, admin, make_user):
    from tests.test_drawing_std import ann, dwg

    eng = make_user("eng")
    d = dwg(client, eng, "RSH320AB0000", "傳動軸", ["軸 S45C\n未註公差依 ISO 2768-m\nØ20h6 Ra1.6\n軸承座 Ø47H7\n配合 H7/g6"])
    c = ann(client, eng, d)["check"]
    assert c["fit_deviations"] == [
        {"text": "Ø20h6", "size": 20, "code": "h6", "upper": 0, "lower": -13},
        {"text": "Ø47H7", "size": 47, "code": "H7", "upper": 25, "lower": 0},
    ]

    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0047")
    assert "common_fits" not in inspect(engine).get_table_names()
    command.upgrade(cfg, "head")
    assert len(ok(client.get("/api/fits/common", headers=eng))["items"]) == 12

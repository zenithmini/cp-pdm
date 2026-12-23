"""P96：公差疊加分析強化（幾何公差、一般公差、分佈與 Cpk、蒙地卡羅、公差分配、墊片、熱膨脹、範本、計算書）。"""

import math
from datetime import date, timedelta

import pytest

from app.services import fits
from app.services import tolerance_stacks as tsvc
from tests.p3_helpers import upload


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json()


T = "/api/tolerance-stacks"
CHAIN = [
    {"label": "軸承座孔深", "direction": 1, "nominal": 30, "upper_tol": 0.1, "lower_tol": 0},
    {"label": "軸承寬 B", "direction": -1, "nominal": 15, "upper_tol": 0, "lower_tol": -0.12},
    {"label": "軸肩長度", "direction": -1, "nominal": 14.8, "upper_tol": 0.05, "lower_tol": -0.05},
]


def test_general_tolerance_and_gdt():
    # JIS B 0405／ISO 2768-1
    assert fits.general_tol(30, "m") == 0.2 and fits.general_tol(30.1, "m") == 0.3 and fits.general_tol(6, "f") == 0.05
    assert fits.general_tol(2, "c") == 0.2 and fits.general_tol(3500, "v") == 8.0
    for size, cls in ((2, "v"), (0.3, "m"), (5000, "m"), (10, "x")):
        with pytest.raises(Exception):
            fits.general_tol(size, cls)
    # 幾何公差折算：位置度 ±t/2，垂直度 0～t
    assert tsvc.gdt_limits("position", 0.02) == (0.01, -0.01) and tsvc.gdt_limits("perpendicularity", 0.02) == (0.02, 0.0)


def test_statistics_and_regression():
    # 預設（常態、Cpk 1、無偏移）和 P38 的 RSS 一樣
    old = math.sqrt(0.05 ** 2 + 0.06 ** 2 + 0.05 ** 2)
    c = tsvc.calculate(CHAIN, 0.2, 0.45)
    assert c["rss"]["tol"] == pytest.approx(old) and c["rss"]["mean"] == pytest.approx(0.31) and c["result"] == "statistical"
    assert [x["rss_pct"] for x in c["contributions"]] == [29.07, 41.86, 29.07]
    # Cpk 1.33：σ = 半公差 ÷ (3 × 1.33)
    c = tsvc.calculate([{**CHAIN[0], "cpk": 1.33}, CHAIN[1], CHAIN[2]])
    assert c["stats"][0]["sigma"] == pytest.approx(0.05 / (3 * 1.33))
    # 均勻、三角分佈的 σ，偏移、偏斜的平均
    c = tsvc.calculate([{**CHAIN[0], "dist": "uniform"}, {**CHAIN[1], "dist": "triangular"}, {**CHAIN[2], "mean_shift": 50}])
    assert c["stats"][0]["sigma"] == pytest.approx(0.05 / math.sqrt(3)) and c["stats"][1]["sigma"] == pytest.approx(0.06 / math.sqrt(6))
    assert c["stats"][2]["mean"] == pytest.approx(-(14.8 + 0.025))
    sk = tsvc.calculate([{**CHAIN[0], "dist": "skew"}])["stats"][0]
    assert sk["mean"] == pytest.approx(30.05 + 0.05 / 3) and sk["sigma"] == pytest.approx(0.1 / math.sqrt(18))
    # 熱膨脹：α 11.5 ×10⁻⁶/K、ΔT 20 °C，30 mm 長 0.0069 mm
    hot = tsvc.calculate([{**CHAIN[0], "alpha": 11.5}, CHAIN[1], CHAIN[2]], delta_t=20)
    assert hot["nominal"] - tsvc.calculate(CHAIN)["nominal"] == pytest.approx(30 * 11.5e-6 * 20)
    assert tsvc.worst("pass", "statistical") == "statistical" and tsvc.worst("fail", "") == "fail"


def test_monte_carlo():
    r = tsvc.simulate(CHAIN, 0.2, 0.45, runs=1_000_000, seed=7)
    s = math.sqrt(0.05 ** 2 + 0.06 ** 2 + 0.05 ** 2) / 3
    phi = lambda z: 0.5 * (1 + math.erf(z / math.sqrt(2)))  # noqa: E731
    expect = (1 - (phi((0.45 - 0.31) / s) - phi((0.2 - 0.31) / s))) * 1e6
    assert r["mean"] == pytest.approx(0.31, abs=5e-4) and r["std"] == pytest.approx(s, rel=0.01)
    assert r["ppm"] == pytest.approx(expect, rel=0.25) and r["ppm"] == pytest.approx(r["ppm_low"] + r["ppm_high"])
    assert r["cpk"] == pytest.approx(min(0.45 - 0.31, 0.31 - 0.2) / (3 * s), rel=0.02)
    assert sum(r["histogram"]["counts"]) == 1_000_000 and len(r["histogram"]["edges"]) == 41
    assert tsvc.simulate(CHAIN, 0.2, 0.45, runs=5000, seed=7)["mean"] == tsvc.simulate(CHAIN, 0.2, 0.45, runs=5000, seed=7)["mean"]
    u = tsvc.simulate([{**CHAIN[0], "dist": "uniform"}], runs=10000, seed=1)
    assert u["min"] >= 30 and u["max"] <= 30.1
    with pytest.raises(Exception):
        tsvc.simulate(CHAIN, runs=10)
    with pytest.raises(Exception):
        tsvc.simulate(CHAIN + [{"label": "x", "nominal": None}], runs=1000)


def test_allocation_and_shim():
    # WC 要求 0.25～0.45：等公差等級分配後 WC 剛好合格
    a = tsvc.allocate(CHAIN, 0.25, 0.45, "wc")
    assert a["offset"] == pytest.approx(0.31 - 0.35) and a["usable_half"] == pytest.approx(0.1 - 0.04)
    halves = [r["suggested_half"] for r in a["items"]]
    assert sum(halves) == pytest.approx(0.06, abs=1e-3) and all(r["action"] == "tighten" for r in a["items"])
    assert halves[0] > halves[2]  # 30 mm 比 14.8 mm 分到的公差大（公差單位 i）
    assert a["items"][0]["it_grade"] is not None and a["priority"][0] == 1  # 貢獻最大的軸承寬先收緊
    applied = [{**it, "upper_tol": (it["upper_tol"] + it["lower_tol"]) / 2 + r["suggested_half"],
                "lower_tol": (it["upper_tol"] + it["lower_tol"]) / 2 - r["suggested_half"]} for it, r in zip(CHAIN, a["items"])]
    assert tsvc.calculate(applied, 0.25, 0.45)["result"] == "pass"
    r = tsvc.allocate(CHAIN, 0.25, 0.45, "rss")
    assert math.sqrt(sum(x["suggested_half"] ** 2 for x in r["items"])) == pytest.approx(0.06, abs=1e-3)
    # 加工難度：困難的分到比較寬
    h = tsvc.allocate([{**CHAIN[0], "cost_grade": 3}, CHAIN[1], {**CHAIN[2], "nominal": 30, "cost_grade": 1}], -20, 20)["items"]
    assert h[0]["suggested_half"] > h[2]["suggested_half"]
    with pytest.raises(Exception):
        tsvc.allocate(CHAIN, None, 0.45)
    # 幾何公差太大用完要求
    g = tsvc.allocate(CHAIN + [{"label": "位置度", "nominal": 0, "upper_tol": 0.1, "lower_tol": -0.1, "kind": "gdt"}], 0.25, 0.45)
    assert g["k"] == 0 and any("用完" in x for x in g["advice"])

    # 墊片分級：其他尺寸 WC 0.15～0.47（墊片 ±0.005），要求 0.02～0.08
    shim = {"label": "調整墊片", "direction": -1, "nominal": 0.0, "upper_tol": 0.005, "lower_tol": -0.005, "adjust": True}
    sp = tsvc.shim_plan(CHAIN + [shim], 0.02, 0.08)
    assert sp["rest_min"] == pytest.approx(0.15) and sp["rest_max"] == pytest.approx(0.47) and sp["step"] == 0.05
    assert sp["count"] == 7 and sp["classes"][0]["from"] == pytest.approx(0.15)
    for c in sp["classes"]:  # 每一級：區間內任何值減墊片都在要求內
        for r_ in (c["from"], c["to"]):
            for t in (c["thickness"] - 0.005, c["thickness"] + 0.005):
                assert 0.02 - 1e-9 <= r_ - t <= 0.08 + 1e-9
    assert sp["warning"] == ""
    neg = tsvc.shim_plan(CHAIN + [{**shim, "direction": 1}], 0.02, 0.08)
    assert neg["classes"][0]["thickness"] < 0 and "負值" in neg["warning"]
    assert "error" in tsvc.shim_plan(CHAIN + [shim], 0.02, 0.025)
    assert tsvc.shim_plan(CHAIN, 0.02, 0.08) is None


def setup(client, admin, make_user):
    eng = make_user("eng")
    viewer = make_user("view", role="viewer")
    asm = upload(client, eng, "RT250A000000", "RT250 轉台組立", "model_3d")
    return eng, viewer, asm


def test_api_template_items_simulate_to_calc(client, admin, make_user):
    eng, viewer, asm = setup(client, admin, make_user)
    tpl = ok(client.get(f"{T}/templates", headers=viewer))
    assert {t["code"] for t in tpl["items"]} == {"axial_gap", "crb_preload", "cam_center", "swivel_coaxial"}
    assert any(g["value"] == "perpendicularity" and g["symbol"] == "⊥" for g in tpl["gdt_types"])
    assert ok(client.get("/api/fits/general", headers=viewer, params={"size": 30, "cls": "m"}))["tol"] == 0.2
    assert client.post(T, headers=eng, json={"document_id": asm["id"], "title": "x", "template": "nope"}).status_code == 422
    s = ok(client.post(T, headers=eng, json={"document_id": asm["id"], "title": "軸向間隙", "template": "axial_gap",
                                             "req_lower": 0.02, "req_upper": 0.08}), 201)
    assert s["template"] == "axial_gap" and s["template_name"].startswith("轉台軸向間隙") and len(s["items"]) == 6
    assert s["items"][5]["kind"] == "gdt" and s["items"][5]["upper_tol"] == 0.01 and s["items"][5]["gdt_symbol"] == "⊥"
    assert s["items"][4]["adjust"] and s["result"] == ""  # 公稱還沒填

    items = [dict(x) for x in s["items"]]
    for x, nom in zip(items, (40, 6, 26, 7.9, None, None)):
        if nom is not None:
            x["nominal"] = nom
    items[0].update(kind="general", general_class="m")  # 40 mm m 級 ±0.3
    items[1].update(upper_tol=0, lower_tol=-0.02, alpha=23)  # 鋁端蓋
    items[2].update(upper_tol=0, lower_tol=-0.12)
    items[3].update(upper_tol=0.01, lower_tol=-0.01, dist="uniform")
    for bad in ({"kind": "gdt", "gdt_type": "nope", "gdt_value": 0.01}, {"kind": "gdt", "gdt_type": "position", "gdt_value": 0},
                {"cpk": 5}, {"mean_shift": 200}, {"kind": "general", "general_class": "v", "nominal": 2}, {"alpha": 99}, {"spc_id": 9999}):
        assert client.put(f"{T}/{s['id']}", headers=eng, json={"items": items[:4] + [{**items[0], **bad}]}).status_code in (404, 422), bad
    assert client.put(f"{T}/{s['id']}", headers=eng, json={"items": items + [{**items[4], "label": "第二片"}]}).status_code == 422
    s = ok(client.put(f"{T}/{s['id']}", headers=eng, json={"items": items, "delta_t": 15, "mc_runs": 20000, "mc_seed": 3,
                                                          "shim_step": 0.05}))
    assert s["items"][0]["upper_tol"] == 0.3 and s["items"][0]["lower_tol"] == -0.3 and s["calc_hot"] is not None
    assert s["items"][3]["stat"]["sigma"] == pytest.approx(0.01 / math.sqrt(3)) and s["mc"] is None
    assert client.put(f"{T}/{s['id']}", headers=eng, json={"mc_runs": 5}).status_code == 422

    # 即時計算 API 也換算一般公差
    c = ok(client.post(f"{T}/calc", headers=eng, json={"req_lower": 0.02, "req_upper": 0.08, "delta_t": 15, "items": items}))
    assert c["items"][0]["upper_tol"] == 0.3 and c["hot"] is not None

    # 蒙地卡羅：只有建立人或管理員
    assert client.post(f"{T}/{s['id']}/simulate", headers=viewer).status_code == 403
    s = ok(client.post(f"{T}/{s['id']}/simulate", headers=eng))
    assert s["mc"]["runs"] == 20000 and s["mc"]["seed"] == 3 and not s["mc"]["outdated"] and "hot" in s["mc"]
    s2 = ok(client.put(f"{T}/{s['id']}", headers=eng, json={"req_upper": 0.09}))
    assert s2["mc"]["outdated"]

    # 公差分配與墊片
    an = ok(client.get(f"{T}/{s['id']}/allocate", headers=viewer))
    assert an["shim"]["step"] == 0.05 and an["shim"]["label"] == "調整墊片" and an["allocation"]["items"]
    assert ok(client.get(f"{T}/{s['id']}/allocate", headers=viewer, params={"method": "rss"}))["allocation"]["method"] == "rss"

    # 寫入計算書：新建一份並建立關聯；已發行的計算書回 409
    s = ok(client.post(f"{T}/{s['id']}/simulate", headers=eng))
    r = ok(client.post(f"{T}/{s['id']}/to-calc", headers=eng, json={"title": "RT250 軸向間隙計算書"}))
    cid = r["calc_document"]["id"]
    assert r["stack"]["calc_document"]["id"] == cid
    sheet = ok(client.get(f"/api/documents/{cid}/calc-sheet", headers=eng))
    names = [x["name"] for x in sheet["results"]]
    assert f"{s['number']} 統計 3σ 最大" in names and f"{s['number']} 蒙地卡羅不良率" in names and sheet["kind"] == "fit"
    assert any(n.startswith(f"{s['number']} ΔT 15°C") for n in names)
    links = ok(client.get(f"/api/documents/{cid}/calc-links", headers=eng))
    assert any(x["target"]["id"] == asm["id"] for x in (links["items"] if isinstance(links, dict) else links))
    ok(client.post(f"{T}/{s['id']}/to-calc", headers=eng, json={"calc_document_id": cid}))  # 重寫不重複
    assert len(ok(client.get(f"/api/documents/{cid}/calc-sheet", headers=eng))["results"]) == len(names)
    ok(client.post(f"/api/documents/{cid}/release", headers=admin))
    assert client.post(f"{T}/{s['id']}/to-calc", headers=eng, json={"calc_document_id": cid}).status_code == 409
    other = upload(client, eng, "RT250A000900", "其他", "model_3d")
    assert client.post(f"{T}/{s['id']}/to-calc", headers=eng, json={"calc_document_id": other["id"]}).status_code == 422

    # 複製保留新欄位；匯出 Excel 多三張表
    cp = ok(client.post(f"{T}/{s['id']}/copy", headers=eng), 201)
    assert cp["template"] == "axial_gap" and cp["delta_t"] == 15 and cp["items"][3]["dist"] == "uniform" and cp["shim_step"] == 0.05
    from openpyxl import load_workbook
    import io
    wb = load_workbook(io.BytesIO(client.get(f"{T}/{s['id']}/export.xlsx", headers=viewer).content))
    assert wb.sheetnames == ["分析結果", "尺寸鏈", "統計與幾何公差", "蒙地卡羅", "公差分配與墊片"]


def test_spc_actuals(client, admin, make_user):
    eng, viewer, asm = setup(client, admin, make_user)
    c = ok(client.post("/api/spc", headers=eng, json={"source": "manual", "name": "軸承座孔深", "usl": 30.1, "lsl": 30.0, "unit": "mm"}))
    day = date(2026, 12, 1)
    vals = [30.04, 30.05, 30.06, 30.05, 30.04, 30.06, 30.05, 30.05, 30.04, 30.06] * 3
    for i, v in enumerate(vals):
        ok(client.post(f"/api/spc/{c['id']}/points", headers=eng, json={"values": [v], "measured_on": (day + timedelta(days=i)).isoformat()}))
    items = [{**CHAIN[0], "spc_id": c["id"]}, CHAIN[1], CHAIN[2]]
    s = ok(client.post(T, headers=eng, json={"document_id": asm["id"], "title": "SPC", "items": items}), 201)
    it = s["items"][0]
    assert it["spc"]["enough"] and it["spc"]["number"] == c["number"] and it["stat"]["source"] == "spc"
    assert it["stat"]["mean"] == pytest.approx(sum(vals) / len(vals), abs=1e-4)


def test_migration_downgrade_0076():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0076")
    assert "kind" not in {c["name"] for c in inspect(engine).get_columns("tolerance_stack_items")}
    command.upgrade(cfg, "head")
    assert {"mc_result", "calc_document_id"} <= {c["name"] for c in inspect(engine).get_columns("tolerance_stacks")}

"""P99：滾齒凸輪預壓調整紀錄（換算、評估、建議、歷史回歸、組裝與服務串接、報告）。"""

import io
import math

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader

from app.services import preload as pl
from tests.p3_helpers import make_group
from tests.test_ship_docs import A, machine, make_wi, setup

PL = "/api/preload"
R_IND = 100.0  # 量錶半徑 mm


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json() if r.content else None


def um(sec: float) -> float:
    """角秒 → 量錶讀值 µm。"""
    return round(sec * R_IND / 206.264806, 3)


def spec(**kw):
    s = pl.defaults()
    s["geometry"].update(kw)
    s["geometry"] = pl.clean_geometry(s["geometry"])
    s["items"] = pl.clean_items(s["items"])
    return s


def test_conversions_and_evaluate():
    s = spec(R=80, alpha=30, ecc=0.1, indicator_r=R_IND)
    assert pl.theory_coef(s["geometry"]) == pytest.approx(2 * math.tan(math.radians(30)) / 80 * 206264.806)
    assert pl.center_shift(0.1, 60, 90) == pytest.approx(-0.05)
    ang, lim = pl.angle_for(0.1, 60, -0.05)
    assert ang == pytest.approx(90) and not lim
    ang, lim = pl.angle_for(0.1, 300, -0.05)  # 另一側
    assert ang == pytest.approx(270) and not lim
    assert pl.angle_for(0.1, 90, -0.5)[1]  # 超出極限

    d = pl.clean_round({"backlash_um": [um(5)] * 7 + [um(9)], "torque": [30] * 8, "stiffness": [[0, 0], [100, 0.5], [200, 1.0]],
                        "bearing_torque": 10, "temp": {"start": 22, "end": 35}}, s)
    res, j = pl.evaluate(s, d)
    assert res["backlash"]["max"] == pytest.approx(9, abs=0.01) and res["backlash"]["range"] == pytest.approx(4, abs=0.01)
    assert res["stiffness"]["value"] == pytest.approx(200) and res["temp_rise"]["value"] == 13 and j == "pass"
    # 各位置差超過
    d["backlash_um"][0] = um(1)
    assert pl.evaluate(s, d)[1] == "fail"
    # 必填沒填 → 未完成；選填沒填不判定
    res, j = pl.evaluate(s, pl.clean_round({"backlash_um": [um(3)] * 8}, s))
    assert j == "incomplete" and "輸入軸啟動扭矩" in res["_missing"] and "stiffness" not in res
    with pytest.raises(Exception):
        pl.clean_round({"backlash_um": [-1] * 8}, s)
    for bad in ({"R": 0}, {"alpha": 85}, {"target_ratio": 2}):
        with pytest.raises(Exception):
            spec(**bad)


def test_suggestion_direction():
    s = spec(R=80, alpha=30, ecc=0.1, indicator_r=R_IND, scale_deg=5)
    # 背隙過大 → 縮小中心距：角度往 90° 方向轉
    res, _ = pl.evaluate(s, pl.clean_round({"backlash_um": [um(20)] * 8, "torque": [25] * 8}, s))
    g = pl.suggest(s, res, 60, 0, None)
    assert g["action"] == "tighten" and g["da"] < 0 and g["angle"] > 60 and g["divisions"] > 0 and g["source"] == "theory"
    assert g["predicted"]["backlash_mean"] == pytest.approx(10 * 0.6, abs=0.01)
    # 扭矩過大 → 放鬆
    res, _ = pl.evaluate(s, pl.clean_round({"backlash_um": [0] * 8, "torque": [80] * 8}, s))
    g = pl.suggest(s, res, 80, 0, None)
    assert g["action"] == "loosen" and g["da"] > 0 and g["angle"] < 80
    # 合格 → 維持；靈敏度低、各位置不均的提醒
    res, _ = pl.evaluate(s, pl.clean_round({"backlash_um": [um(2), um(9)] * 4, "torque": [30] * 8}, s))
    g = pl.suggest(s, res, 5, 0, None)
    assert any("各位置背隙差" in w for w in g["warnings"])
    res, _ = pl.evaluate(s, pl.clean_round({"backlash_um": [um(20)] * 8, "torque": [30] * 8}, s))
    assert any("接近 0°" in w for w in pl.suggest(s, res, 5, 0, None)["warnings"])
    res, _ = pl.evaluate(s, pl.clean_round({"backlash_um": [um(3)] * 8, "torque": [30] * 8}, s))
    assert pl.suggest(s, res, 60, 0, None)["action"] == "keep"


SPEC = {"geometry": {"R": 80, "alpha": 30, "ecc": 0.1, "scale_deg": 5, "indicator_r": R_IND}, "positions": 8,
        "items": {"backlash": {"enabled": True, "required": True, "max": 10, "spread": 4},
                  "start_torque": {"enabled": True, "required": True, "min": 20, "max": 60, "spread": 20},
                  "stiffness": {"enabled": True, "required": False, "min": 100},
                  "bearing_torque": {"enabled": False}, "temp_rise": {"enabled": True, "required": False, "max": 20}}}
K_TRUE = 1500.0  # 模擬的實際係數（″/mm）


def sim(phi: float) -> dict:
    """依模擬係數產生某偏心套角度的量測。"""
    a = 0.1 * math.cos(math.radians(phi))
    sec = 3 + K_TRUE * a
    tq = 50 - 300 * a
    return {"ecc_angle": phi, "axial_pos": 0, "data": {"backlash_um": [um(sec)] * 8, "torque": [round(tq, 2)] * 8}}


def _base(client, admin, make_user):
    eng = make_user("eng")
    viewer = make_user("vw", role="viewer")
    top, outline, worm, manual = setup(client, admin)
    return eng, viewer, top


def test_spec_history_regression(client, admin, make_user):
    eng, viewer, top = _base(client, admin, make_user)
    assert ok(client.get(f"{PL}/specs/{top['id']}", headers=viewer))["spec"] is None
    assert client.put(f"{PL}/specs/{top['id']}", headers=viewer, json=SPEC).status_code == 403
    assert client.put(f"{PL}/specs/{top['id']}", headers=eng, json={**SPEC, "positions": 1}).status_code == 422
    sp = ok(client.put(f"{PL}/specs/{top['id']}", headers=eng, json=SPEC))
    assert sp["spec"]["rev"] == 1 and sp["theory_coef"] > 2900 and sp["spec"]["items"]["bearing_torque"]["enabled"] is False
    for i in range(8):
        m = machine(client, admin, top, f"RT-H-{i:03d}")
        r = ok(client.post(f"/api/machines/{m['id']}/preload", headers=eng, json={}), 201)
        for phi in (60 + i, 80, 90):
            r = ok(client.post(f"{PL}/{r['id']}/rounds", headers=eng, json=sim(phi)), 201)
        assert r["rounds_detail"][-1]["judge"] == "pass", r["rounds_detail"][-1]
        ok(client.post(f"{PL}/{r['id']}/accept", headers=eng, json={}))
    st = ok(client.get(f"{PL}/stats", headers=viewer, params={"model_id": top["id"]}))
    assert st["count"] == 8 and st["avg_rounds"] == 3 and len(st["ecc_angles"]) == 8
    h = st["history"]
    assert h["backlash"]["used"] and h["backlash"]["per_mm"] == pytest.approx(K_TRUE, rel=0.02) and h["backlash"]["n"] == 16
    assert h["torque"]["per_mm"] == pytest.approx(-300, rel=0.02)
    # 新機台第一回合：建議改用歷史係數，並預估扭矩
    m = machine(client, admin, top, "RT-NEW-001")
    r = ok(client.post(f"/api/machines/{m['id']}/preload", headers=eng, json={}), 201)
    pv = ok(client.post(f"{PL}/{r['id']}/preview", headers=eng, json=sim(60)))
    g = pv["suggestion"]
    assert pv["judge"] == "fail" and g["source"] == "history" and g["k_used"] == pytest.approx(K_TRUE, rel=0.02)
    a1 = 0.1 * math.cos(math.radians(60)) + g["da"]
    assert 3 + K_TRUE * a1 == pytest.approx(6, abs=0.3)  # 照建議轉就會接近目標 6″
    assert "torque_mean" in g["predicted"]
    wb = load_workbook(io.BytesIO(client.get(f"{PL}/stats.xlsx", headers=viewer, params={"model_id": top["id"]}).content))
    assert wb.active.max_row == 9


def test_record_flow_assembly_service(client, admin, make_user):
    eng, viewer, top = _base(client, admin, make_user)
    qa = make_user("qa2")
    m = machine(client, admin, top)
    # 沒有規格時不能建立
    r = client.post(f"/api/machines/{m['id']}/preload", headers=eng, json={})
    assert r.status_code == 422 and "預壓規格" in r.json()["detail"]
    ok(client.put(f"{PL}/specs/{top['id']}", headers=eng, json=SPEC))
    # 指導書加「預壓調整」檢查項
    make_wi(client, admin, top["id"], [{"title": "凸輪預壓", "checks": [{"key": "pl", "label": "凸輪預壓調整", "kind": "preload"},
                                                                    {"key": "look", "label": "外觀", "kind": "check"}]}])
    rec = ok(client.post(f"{A}/records", headers=eng, json={"machine_id": m["id"], "document_id": top["id"], "kind": "assembly"}), 201)
    assert client.post(f"{A}/records/{rec['id']}/entries", headers=eng, json={"step_seq": 1, "key": "pl", "result": "pass"}).status_code == 422
    ok(client.post(f"{A}/records/{rec['id']}/entries", headers=eng, json={"step_seq": 1, "key": "look", "result": "pass"}))
    r = client.post(f"{A}/records/{rec['id']}/steps/1/done", headers=eng)
    assert r.status_code == 422 and "凸輪預壓調整" in r.json()["detail"]
    assert client.post(f"{A}/records/{rec['id']}/steps/1/preload", headers=eng, params={"key": "look"}).status_code == 422
    p = ok(client.post(f"{A}/records/{rec['id']}/steps/1/preload", headers=eng, params={"key": "pl"}))
    assert p["number"].startswith("PL-") and p["assembly"]["number"] == rec["number"]
    assert ok(client.post(f"{A}/records/{rec['id']}/steps/1/preload", headers=eng, params={"key": "pl"}))["id"] == p["id"]  # 再按開同一份
    assert client.post(f"{PL}/{p['id']}/rounds", headers=viewer, json=sim(60)).status_code == 403
    p = ok(client.post(f"{PL}/{p['id']}/rounds", headers=eng, json=sim(60)), 201)
    r1 = p["rounds_detail"][0]
    assert r1["judge"] == "fail" and r1["suggestion"]["action"] == "tighten" and r1["suggestion"]["angle"] > 60
    # 不合格：工程師沒有特採說明不能接受
    assert client.post(f"{PL}/{p['id']}/accept", headers=eng, json={}).status_code == 422
    p = ok(client.post(f"{PL}/{p['id']}/rounds", headers=eng, json={**sim(90), "note": "依建議"}), 201)
    p = ok(client.put(f"{PL}/{p['id']}/rounds/2", headers=eng, json={**sim(90), "data": {**sim(90)["data"], "stiffness": [[0, 0], [300, 1]]}}))
    assert p["rounds_detail"][1]["results"]["stiffness"]["value"] == 300
    p = ok(client.post(f"{PL}/{p['id']}/accept", headers=eng, json={}))
    assert p["status"] == "accepted" and p["result"] == "pass" and p["final"]["ecc_angle"] == 90
    assert client.post(f"{PL}/{p['id']}/rounds", headers=eng, json=sim(90)).status_code == 409
    a = ok(client.get(f"{A}/records/{rec['id']}", headers=eng))
    e = next(c for c in a["steps"][0]["checks"] if c["key"] == "pl")["entry"]
    assert e["result"] == "pass" and p["number"] in e["text"] and "偏心套 90°" in e["text"]
    ok(client.post(f"{A}/records/{rec['id']}/steps/1/done", headers=eng))
    # 重開：清掉組裝檢查項，步驟要重新簽
    assert client.post(f"{PL}/{p['id']}/reopen", headers=eng, json={"reason": ""}).status_code == 422
    ok(client.post(f"{PL}/{p['id']}/reopen", headers=eng, json={"reason": "量錶校正過期，重量"}))
    a = ok(client.get(f"{A}/records/{rec['id']}", headers=eng))
    assert next(c for c in a["steps"][0]["checks"] if c["key"] == "pl")["entry"] is None
    ok(client.post(f"{PL}/{p['id']}/accept", headers=eng, json={}))

    # 回廠重調：工單建立，帶出出廠值；不合格由品保特採
    o = ok(client.post("/api/service/orders", headers=eng, json={"serial": m["serial"], "type": "repair", "problem": "分度有間隙"}))
    s = ok(client.post(f"/api/service/orders/{o['id']}/preload", headers=eng))
    assert s["kind"] == "service" and s["service_order"]["id"] == o["id"] and s["machine_history"][0]["number"] == p["number"]
    assert ok(client.get(f"/api/service/orders/{o['id']}/preload", headers=viewer))["record"]["id"] == s["id"]
    s = ok(client.post(f"{PL}/{s['id']}/rounds", headers=eng, json=sim(70)), 201)
    ok(client.put("/api/ship-docs/settings", headers=admin, json={"qa_group_id": make_group(client, admin, "品保", ["qa2"])["id"]}))
    r = client.post(f"{PL}/{s['id']}/accept", headers=eng, json={"deviation_note": "客戶急用，下次保養重調"})
    assert r.status_code == 403
    s = ok(client.post(f"{PL}/{s['id']}/accept", headers=qa, json={"deviation_note": "客戶急用，下次保養重調"}))
    assert s["result"] == "deviation"
    lst = ok(client.get(f"/api/machines/{m['id']}/preload", headers=viewer))
    assert lst["has_spec"] and {x["kind"] for x in lst["items"]} == {"assembly", "service"}
    # 作廢
    m2 = machine(client, admin, top, "RT-2027-002")
    x = ok(client.post(f"/api/machines/{m2['id']}/preload", headers=eng, json={}), 201)
    assert client.post(f"{PL}/{x['id']}/cancel", headers=eng, json={"reason": ""}).status_code == 422
    assert ok(client.post(f"{PL}/{x['id']}/cancel", headers=eng, json={"reason": "建錯機台"}))["status"] == "cancelled"
    # 匯出
    wb = load_workbook(io.BytesIO(client.get(f"{PL}/{p['id']}/export.xlsx", headers=viewer).content))
    assert wb.sheetnames == ["預壓調整", "各位置"]
    text = "".join(pg.extract_text() for pg in PdfReader(io.BytesIO(client.get(f"{PL}/{p['id']}/pdf", headers=viewer).content)).pages)
    assert "預壓調整紀錄" in text and p["number"] in text and "偏心套角度" in text
    ok(client.put(f"/api/machines/{m['id']}", headers=admin, json={"doc_lang": "en"}))
    text = "".join(pg.extract_text() for pg in PdfReader(io.BytesIO(client.get(f"{PL}/{p['id']}/pdf", headers=viewer).content)).pages)
    assert "Cam Preload Adjustment Record" in text and "Eccentric Sleeve Angle" in text


def test_migration_downgrade_0079():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0079")
    assert "preload_records" not in inspect(engine).get_table_names()
    command.upgrade(cfg, "head")
    assert {"preload_specs", "preload_records", "preload_rounds"} <= set(inspect(engine).get_table_names())

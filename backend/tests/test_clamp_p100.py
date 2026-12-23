"""P100：夾緊與剎車扭矩測試紀錄（保持扭矩曲線、判定、規格、組裝／出貨／服務串接、報告）。"""

import io

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader

from app.services import clamp_test as ct
from tests.p3_helpers import make_group
from tests.test_rotary_drive import CLAMP
from tests.test_ship_docs import A, finish_records, machine, make_wi, sec, setup

P = "/api/clamp"
SD = "/api/ship-docs"
R_IND = 100.0


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json() if r.content else None


def um(sec_: float) -> float:
    return round(sec_ * R_IND / 206.264806, 3)


HYD = {**ct.default_clamper("a", "A 軸液壓夾緊", "A", "hydraulic"), "design_torque": 800}
HYD["items"]["leak"]["required"] = True
EMB = {**ct.default_clamper("c", "C 軸電磁剎車", "C", "electromagnetic"), "design_torque": 200}
EMB["items"]["shift"]["required"] = True
SPEC = {"clampers": [HYD, EMB], "note": "液壓 3.5 MPa"}


def curve(slip_at: float, kmax: float = 1500, step: float = 200):
    """模擬保持扭矩：扭矩每加 step N·m 角位移增加 1″，超過 slip_at 後滑動。"""
    pts, t = [], 0.0
    while t <= kmax:
        a = t / step if t <= slip_at else t / step + (t - slip_at) / 10
        pts.append([t, um(a)])
        t += 100
    return pts


def hyd_ok():
    return {"holding": curve(1200), "shift": [um(2), um(-3)], "timing": {"clamp": [180, 200, 190], "release": [220, 240]},
            "leak": {"supply": 3.5, "p_start": 3.5, "p_end": 3.4, "minutes": 5}}


def test_holding_curve_and_evaluate():
    c = ct.clean_clamper(HYD, 1)
    # 每 200 N·m 1″；1200 N·m 後每 100 N·m 再多 10″ → 門檻 10″ 約在 1200～1300 之間
    h = ct.holding_curve(curve(1200), "um", R_IND, 10)
    assert h["slipped"] and 1200 < h["slip_torque"] < 1300 and h["stiffness"] == pytest.approx(200 * 60, rel=0.02)
    # 角秒直接輸入、沒滑動 → 以最大加載扭矩記「≥」
    h2 = ct.holding_curve([[0, 0], [500, 2], [1000, 5]], "sec", R_IND, 10)
    assert not h2["slipped"] and h2["slip_torque"] == 1000
    res, j = ct.evaluate(c, ct.clean_data(hyd_ok()))
    assert j == "pass" and res["holding"]["sf"] == pytest.approx(res["holding"]["slip_torque"] / 800, abs=0.01)
    assert res["shift"]["max"] == pytest.approx(3, abs=0.01) and res["timing"]["clamp"]["max"] == 200 and res["leak"]["drop"] == pytest.approx(0.1)
    # 滑動扭矩低於設計扭矩 → 不合格
    res, j = ct.evaluate(c, ct.clean_data({**hyd_ok(), "holding": curve(600)}))
    assert j == "fail" and "滑動扭矩低於下限" in res["holding"]["notes"]
    # 加載未達下限也沒滑動 → 不合格
    res, j = ct.evaluate(c, ct.clean_data({**hyd_ok(), "holding": [[0, 0], [500, 1]]}))
    assert j == "fail" and "加載扭矩未達下限" in res["holding"]["notes"][0]
    # 壓降超過、釋放時間超過
    assert ct.evaluate(c, ct.clean_data({**hyd_ok(), "leak": {"p_start": 3.5, "p_end": 3.0}}))[1] == "fail"
    assert ct.evaluate(c, ct.clean_data({**hyd_ok(), "timing": {"release": [600]}}))[1] == "fail"
    # 必填（保持扭矩、洩漏）沒填 → 未完成；選填沒填不判定
    res, j = ct.evaluate(c, ct.clean_data({"holding": curve(1200)}))
    assert j == "incomplete" and res["_missing"] == ["壓力與洩漏"] and "shift" not in res
    # 耐久：衰退百分比
    res, _ = ct.evaluate({**c, "items": {**c["items"], "cycles": {**c["items"]["cycles"], "enabled": True}}},
                         ct.clean_data({**hyd_ok(), "cycles": {"count": 2000, "holding_after": 1000}}))
    assert res["cycles"]["decay"] > 15 and res["cycles"]["judge"] == "fail"
    with pytest.raises(Exception):
        ct.clean_data({"holding": [[-5, 0]]})


def test_spec_validation_and_calc(client, admin, make_user):
    eng = make_user("eng")
    viewer = make_user("vw", role="viewer")
    top, *_ = setup(client, admin)
    assert ok(client.get(f"{P}/specs/{top['id']}", headers=viewer))["spec"] is None
    assert client.put(f"{P}/specs/{top['id']}", headers=viewer, json=SPEC).status_code == 403
    for bad in ({"clampers": []}, {"clampers": [HYD, HYD]}, {"clampers": [{**HYD, "name": ""}]},
                {"clampers": [{**EMB, "items": {**EMB["items"], "leak": {"enabled": True}}}]},
                {"clampers": [{**HYD, "design_torque": None, "items": {**HYD["items"], "holding": {"enabled": True, "min": None}}}]}):
        assert client.put(f"{P}/specs/{top['id']}", headers=eng, json=bad).status_code == 422, bad
    sp = ok(client.put(f"{P}/specs/{top['id']}", headers=eng, json=SPEC))
    assert sp["spec"]["rev"] == 1 and [c["key"] for c in sp["spec"]["clampers"]] == ["a", "c"]
    assert sp["spec"]["clampers"][1]["items"]["leak"]["enabled"] is False
    # 從 P55 夾緊計算帶入設計扭矩
    run = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "clamp", "title": "A 軸夾緊", "inputs": CLAMP, "document_id": top["id"]}))
    calcs = ok(client.get(f"{P}/specs/{top['id']}/calcs", headers=eng))["items"]
    assert calcs[0]["id"] == run["id"] and calcs[0]["torque"] > 0
    fc = ok(client.post(f"{P}/specs/{top['id']}/from-calc/{run['id']}", headers=eng))
    assert fc["design_torque"] == calcs[0]["torque"] and fc["calc"]["number"] == run["number"]
    assert client.post(f"{P}/specs/{top['id']}/from-calc/999999", headers=eng).status_code == 404
    assert ok(client.get(f"{P}/meta", headers=viewer))["types"]["electromagnetic"] == "電磁剎車"


def test_flow_assembly_ship_service(client, admin, make_user):
    eng = make_user("eng")
    viewer = make_user("vw", role="viewer")
    qa = make_user("qa2")
    top, outline, worm, manual = setup(client, admin)
    m = machine(client, admin, top)
    r = client.post(f"/api/machines/{m['id']}/clamp", headers=eng, json={})
    assert r.status_code == 422 and "夾緊器規格" in r.json()["detail"]
    # 出貨文件包：沒有規格只提醒
    v = ok(client.get(f"{SD}/machines/{m['serial']}", headers=viewer))
    assert sec(v, "clamp")["status"] == "warn"
    ok(client.put(f"{P}/specs/{top['id']}", headers=eng, json=SPEC))
    v = ok(client.get(f"{SD}/machines/{m['serial']}", headers=viewer))
    assert sec(v, "clamp")["status"] == "incomplete"

    # 組裝檢查項「夾緊測試」
    make_wi(client, admin, top["id"], [{"title": "夾緊測試", "checks": [{"key": "ct", "label": "夾緊與剎車", "kind": "clamp"},
                                                                  {"key": "look", "label": "外觀", "kind": "check"}]}])
    rec = ok(client.post(f"{A}/records", headers=eng, json={"machine_id": m["id"], "document_id": top["id"], "kind": "assembly"}), 201)
    assert client.post(f"{A}/records/{rec['id']}/entries", headers=eng, json={"step_seq": 1, "key": "ct", "result": "pass"}).status_code == 422
    ok(client.post(f"{A}/records/{rec['id']}/entries", headers=eng, json={"step_seq": 1, "key": "look", "result": "pass"}))
    r = client.post(f"{A}/records/{rec['id']}/steps/1/done", headers=eng)
    assert r.status_code == 422 and "夾緊與剎車" in r.json()["detail"]
    assert client.post(f"{A}/records/{rec['id']}/steps/1/clamp", headers=eng, params={"key": "look"}).status_code == 422
    t = ok(client.post(f"{A}/records/{rec['id']}/steps/1/clamp", headers=eng, params={"key": "ct"}))
    assert t["number"] == "CT-00001" and t["kind"] == "assembly" and len(t["items"]) == 2
    assert ok(client.post(f"{A}/records/{rec['id']}/steps/1/clamp", headers=eng, params={"key": "ct"}))["id"] == t["id"]
    v = ok(client.get(f"{SD}/machines/{m['serial']}", headers=viewer))
    assert sec(v, "clamp")["status"] == "incomplete" and "CT-00001" in sec(v, "clamp")["note"]

    tid = t["id"]
    pv = ok(client.post(f"{P}/{tid}/preview", headers=viewer, json={"key": "a", "data": hyd_ok()}))
    assert pv["judge"] == "pass" and pv["results"]["holding"]["slipped"]
    assert client.put(f"{P}/{tid}/items/a", headers=viewer, json={"data": hyd_ok()}).status_code == 403
    assert client.put(f"{P}/{tid}/items/zz", headers=eng, json={"data": hyd_ok()}).status_code == 404
    t = ok(client.put(f"{P}/{tid}/items/a", headers=eng, json={"data": hyd_ok()}))
    # C 軸剎車還沒量（必填角度偏移）→ 不能接受
    r = client.post(f"{P}/{tid}/accept", headers=eng, json={})
    assert r.status_code == 422 and "C 軸電磁剎車" in r.json()["detail"]
    # C 軸只填必填：保持扭矩、角度偏移；選填動作時間沒填不判定
    t = ok(client.put(f"{P}/{tid}/items/c", headers=eng, json={"data": {"unit": "sec", "holding": [[0, 0], [150, 3], [300, 8], [350, 14]],
                                                                         "shift": [1.5, 2]}}))
    c = t["items"][1]
    assert c["judge"] == "pass" and "timing" not in c["results"] and 300 < c["results"]["holding"]["slip_torque"] < 350
    assert t["judge"] == "pass"
    t = ok(client.post(f"{P}/{tid}/accept", headers=eng, json={}))
    assert t["status"] == "accepted" and t["result"] == "pass"
    assert client.put(f"{P}/{tid}/items/a", headers=eng, json={"data": hyd_ok()}).status_code == 409
    a = ok(client.get(f"{A}/records/{rec['id']}", headers=eng))
    e = next(x for x in a["steps"][0]["checks"] if x["key"] == "ct")["entry"]
    assert e["result"] == "pass" and "CT-00001" in e["text"] and "A 軸液壓夾緊" in e["text"] and "SF" in e["text"]
    ok(client.post(f"{A}/records/{rec['id']}/steps/1/done", headers=eng))
    # 重開會清掉組裝檢查項
    assert client.post(f"{P}/{tid}/reopen", headers=eng, json={"reason": ""}).status_code == 422
    ok(client.post(f"{P}/{tid}/reopen", headers=eng, json={"reason": "扭力扳手校正過期"}))
    a = ok(client.get(f"{A}/records/{rec['id']}", headers=eng))
    assert next(x for x in a["steps"][0]["checks"] if x["key"] == "ct")["entry"] is None
    ok(client.post(f"{P}/{tid}/accept", headers=eng, json={}))
    ok(client.post(f"{A}/records/{rec['id']}/steps/1/done", headers=eng))
    ok(client.post(f"{A}/records/{rec['id']}/complete", headers=eng, json={}))

    # 出貨文件包：區段 ok，PDF 合併
    ok(client.post(f"/api/machines/{m['id']}/freeze", headers=admin, json={}))
    finish_records(client, admin, m["id"], top, worm)
    v = ok(client.get(f"{SD}/machines/{m['serial']}", headers=viewer))
    assert sec(v, "clamp")["status"] == "ok" and sec(v, "clamp")["test_id"] == tid
    p = ok(client.post(f"{SD}/packages", headers=admin, json={"serial": m["serial"]}), 201)
    p = ok(client.post(f"{SD}/packages/{p['id']}/approve", headers=admin))
    assert "夾緊與剎車測試報告" in [x["label"] for x in p["contents"]]
    r = client.get(f"{SD}/packages/{p['id']}/package.pdf", headers=viewer)
    assert "夾緊與剎車測試報告" in [o.title for o in PdfReader(io.BytesIO(r.content)).outline]

    # 回廠複測：保持扭矩衰退，不合格由品保特採
    o = ok(client.post("/api/service/orders", headers=eng, json={"serial": m["serial"], "type": "repair", "problem": "加工時 A 軸滑動"}))
    s = ok(client.post(f"/api/service/orders/{o['id']}/clamp", headers=eng))
    assert s["kind"] == "service" and s["machine_history"][0]["number"] == "CT-00001"
    assert ok(client.get(f"/api/service/orders/{o['id']}/clamp", headers=viewer))["test"]["id"] == s["id"]
    s = ok(client.put(f"{P}/{s['id']}/items/a", headers=eng, json={"data": {**hyd_ok(), "holding": curve(600)}}))
    d = next(x for x in s["decay"] if x["key"] == "a")
    assert d["base_number"] == "CT-00001" and d["decay"] > 40
    s = ok(client.put(f"{P}/{s['id']}/items/c", headers=eng, json={"data": {"unit": "sec", "holding": [[0, 0], [300, 8], [350, 14]], "shift": [1]}}))
    assert s["judge"] == "fail"
    assert client.post(f"{P}/{s['id']}/accept", headers=eng, json={}).status_code == 422
    ok(client.put("/api/ship-docs/settings", headers=admin, json={"qa_group_id": make_group(client, admin, "品保", ["qa2"])["id"]}))
    assert client.post(f"{P}/{s['id']}/accept", headers=eng, json={"deviation_note": "換摩擦片前暫用"}).status_code == 403
    s = ok(client.post(f"{P}/{s['id']}/accept", headers=qa, json={"deviation_note": "換摩擦片前暫用"}))
    assert s["result"] == "deviation"
    # 回廠複測不影響出貨區段
    v = ok(client.get(f"{SD}/machines/{m['serial']}", headers=viewer))
    assert sec(v, "clamp")["test_id"] == tid
    lst = ok(client.get(f"/api/machines/{m['id']}/clamp", headers=viewer))
    assert lst["has_spec"] and {x["kind"] for x in lst["items"]} == {"assembly", "service"}

    # 作廢、統計、匯出
    m2 = machine(client, admin, top, "RT-2027-002")
    x = ok(client.post(f"/api/machines/{m2['id']}/clamp", headers=eng, json={}), 201)
    assert x["kind"] == "ship"
    assert client.post(f"{P}/{x['id']}/cancel", headers=eng, json={"reason": ""}).status_code == 422
    assert ok(client.post(f"{P}/{x['id']}/cancel", headers=eng, json={"reason": "建錯機台"}))["status"] == "cancelled"
    st = ok(client.get(f"{P}/stats", headers=viewer, params={"model_id": top["id"]}))
    a_ = st["clampers"][0]
    assert st["count"] == 2 and st["deviation"] == 1 and a_["count"] == 2 and a_["fail"] == 1 and len(a_["holding"]) == 2
    wb = load_workbook(io.BytesIO(client.get(f"{P}/stats.xlsx", headers=viewer, params={"model_id": top["id"]}).content))
    assert wb.active.max_row == 3
    wb = load_workbook(io.BytesIO(client.get(f"{P}/{tid}/export.xlsx", headers=viewer).content))
    assert wb.sheetnames == ["夾緊測試", "保持扭矩曲線"]
    assert len(ok(client.get(P, headers=viewer, params={"model_id": top["id"], "status": "accepted"}))["items"]) == 2
    text = "".join(pg.extract_text() for pg in PdfReader(io.BytesIO(client.get(f"{P}/{tid}/pdf", headers=viewer).content)).pages)
    assert "夾緊與剎車測試報告" in text and "CT-00001" in text and "電磁剎車" in text
    ok(client.put(f"/api/machines/{m['id']}", headers=admin, json={"doc_lang": "en"}))
    text = "".join(pg.extract_text() for pg in PdfReader(io.BytesIO(client.get(f"{P}/{tid}/pdf", headers=viewer).content)).pages)
    assert "Clamp and Brake Test Report" in text and "Electromagnetic Brake" in text and "Slip Torque" in text


def test_migration_downgrade_0080():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0080")
    assert "clamp_tests" not in inspect(engine).get_table_names()
    command.upgrade(cfg, "head")
    assert {"clamp_specs", "clamp_tests", "clamp_test_items"} <= set(inspect(engine).get_table_names())

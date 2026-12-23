"""P98：分度補償表產生（計算、四種控制器格式讀回、寫入機台參數、再驗、報告）。"""

import io
import math

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader

from app.services import cnc_params as cp
from app.services import index_comp as ic
from tests.test_precision_p97 import P, T, _ids

C = "/api/index-comp"
TG = [i * 45 for i in range(8)]


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json()


def grid(amp=8.0, half_b=3.0, offset=2.0, noise=0.2):
    """正弦週期誤差＋固定反向差；每次往返加一點變化。"""
    up = [[amp * math.sin(math.radians(t)) + offset + half_b + noise * j for j in range(5)] for t in TG]
    dn = [[amp * math.sin(math.radians(t)) + offset - half_b + noise * j for j in range(5)] for t in TG]
    return {"targets": TG, "up": up, "down": dn}


def wide(g):
    lines = ["目標," + ",".join(f"正{j + 1},反{j + 1}" for j in range(5))]
    for t, u, d in zip(g["targets"], g["up"], g["down"]):
        lines.append(",".join([str(t)] + [f"{a:.3f},{b:.3f}" for a, b in zip(u, d)]))
    return "\n".join(lines)


def test_compute_basics():
    g = grid()
    s = ic.clean_settings({"interval": 15, "unit_deg": 0.0001}, g)
    r = ic.compute(g, s, "siemens", {})
    pts = r["points"]
    assert len(pts) == 25 and pts[0]["pos"] == 0 and pts[-1]["pos"] == 360
    assert pts[0]["total"] == 0 and pts[-1]["total"] == pts[0]["total"]  # 參考點歸零、一圈接上
    # 90° 是量測點：修正量＝−(8 sin90° + 2 − (0 + 2))＝−8
    assert next(p for p in pts if p["pos"] == 90)["correction"] == pytest.approx(-8, abs=1e-6)
    # 15° 用 0° 與 45° 內插
    assert next(p for p in pts if p["pos"] == 15)["correction"] == pytest.approx(-8 * math.sin(math.radians(45)) / 3, abs=1e-3)
    assert r["backlash"]["measured"] == pytest.approx(6.0)
    assert r["before"]["a"] > 20 and r["predicted"]["a"] < 3 and r["predicted"]["b"] < 0.5
    assert r["predicted"]["r"] < r["before"]["r"]  # 雙向重複精度含反向差，背隙補償後變小
    assert r["predicted"]["s_up"] == pytest.approx(r["before"]["s_up"], abs=0.01)  # 單向分散不變
    # 不含背隙
    s2 = ic.clean_settings({"interval": 45, "backlash": False}, g)
    r2 = ic.compute(g, s2, "siemens", {})
    assert r2["backlash"] is None and r2["controllers"]["siemens"]["backlash"] is None
    assert r2["predicted"]["b"] == pytest.approx(r2["before"]["b"], abs=0.01)
    for bad in ({"interval": 7}, {"interval": 0}, {"unit_deg": 1}, {"fanuc_limit": 8}, {"axes": {"fanuc": "X"}}, {"axes": {"siemens": "4"}}):
        with pytest.raises(Exception):
            ic.clean_settings(bad, g)


def test_fanuc_increments_and_magnification():
    g = grid(amp=60)
    s = ic.clean_settings({"interval": 45, "unit_deg": 0.001, "fanuc_limit": 7}, g)
    r = ic.compute(g, s, "fanuc", {})
    f = r["controllers"]["fanuc"]
    assert f["mag"] > 1 and max(abs(v) for v in f["values"]) <= 7 and sum(f["values"]) == 0 and f["values"][0] == 0
    assert any("倍率" in w for w in r["warnings"])
    s2 = ic.clean_settings({"interval": 45, "unit_deg": 0.001, "fanuc_limit": 32767}, g)
    f2 = ic.compute(g, s2, "fanuc", {})["controllers"]["fanuc"]
    assert f2["mag"] == 1 and sum(f2["values"]) == 0
    # 增量累加回絕對值＝補償量（檢出單位）
    acc, absv = 0, []
    for v in f2["values"]:
        acc += v
        absv.append(acc)
    tot = [p["total"] for p in ic.compute(g, s2, "fanuc", {})["points"]]
    assert absv == [round(t / 3.6) for t in tot]


@pytest.mark.parametrize("ctrl", list(ic.CONTROLLERS))
def test_formats_roundtrip(ctrl):
    g = grid()
    s = ic.clean_settings({"interval": 15}, g)
    r = ic.compute(g, s, ctrl, {})
    out = ic.render(ctrl, s, r)
    assert out["check"]["ok"], out["check"]
    parsed = cp.parse(ctrl, out["files"][0]["text"].encode())
    pitch = next(c for c in parsed["comp"] if c["kind"] == "pitch")
    assert [p["value"] for p in pitch["points"]] == pytest.approx(r["controllers"][ctrl]["values"])
    # 竄改一個值就讀回不一致
    bad = {**r["controllers"][ctrl], "values": list(r["controllers"][ctrl]["values"])}
    bad["values"][3] += 1
    assert not ic.roundtrip(ctrl, s, out["files"], bad)["ok"]


def test_stack_existing():
    g = grid()
    s = ic.clean_settings({"interval": 45, "stack": True}, g)
    ex = {"pitch": {"pos": [0, 90, 180, 270], "arcsec": [0, 10, 0, -10]}, "backlash": 4.0}
    r = ic.compute(g, s, "siemens", ex)
    p90 = next(p for p in r["points"] if p["pos"] == 90)
    assert r["stacked"] and p90["existing"] == 10 and p90["total"] == pytest.approx(10 - 8)
    assert r["backlash"]["total"] == pytest.approx(10.0) and r["backlash"]["existing"] == 4.0


def _setup_test(client, admin, make_user, g=None):
    eng, qa, viewer, top, worm, m = _ids(client, admin, make_user)
    d = ok(client.get(f"{T}/{top['id']}/defaults", headers=viewer))
    d["items"][0]["spec_a"] = 10
    ok(client.put(f"{T}/{top['id']}", headers=eng, json=d))
    t = ok(client.post(f"/api/machines/{m['id']}/precision-tests", headers=eng), 201)
    it = t["items"][0]
    t = ok(client.put(f"{P}/{t['id']}/items/{it['id']}", headers=eng, json={"data": {"text": wide(g or grid())}}))
    return eng, viewer, m, t, it


def test_flow_write_verify(client, admin, make_user):
    eng, viewer, m, t, it = _setup_test(client, admin, make_user)
    # 機台已有 FANUC 參數（含其他軸補償）
    ok(client.post(f"/api/machines/{m['id']}/params", headers=eng, json={
        "controller": "fanuc", "reason": "出廠", "params": [{"no": "1820", "axis": "4", "value": "2"}],
        "comp": [{"axis": "1", "kind": "backlash", "unit": "檢出單位", "points": [{"pos": 0, "value": 3}]}]}), 201)
    body = {"test_id": t["id"], "controller": "fanuc", "settings": {"interval": 15}}
    pv = ok(client.post(f"{C}/preview", headers=viewer, json=body))
    assert set(pv["outputs"]) == set(ic.CONTROLLERS) and all(o["check"]["ok"] for o in pv["outputs"].values())
    assert pv["current"]["controller"] == "fanuc" and pv["result"]["before"]["a"] > 10
    assert client.post(C, headers=viewer, json=body).status_code == 403
    assert client.post(C, headers=eng, json={**body, "controller": "x"}).status_code == 422
    j = ok(client.post(C, headers=eng, json=body), 201)
    assert j["number"].startswith("CJ-") and j["status"] == "draft" and j["check"]["ok"] and j["files"][0]["name"] == "PITCH_4.TXT"
    r = client.get(f"{C}/{j['id']}/file", headers=viewer)
    assert r.status_code == 200 and "N3620A4P0" in r.text
    assert client.post(f"{C}/{j['id']}/verify", headers=eng).status_code == 409  # 還沒寫入

    j = ok(client.post(f"{C}/{j['id']}/write", headers=eng))
    assert j["status"] == "written" and j["param_set_version"] == 2
    s = ok(client.get(f"/api/machines/{m['id']}/params/2", headers=viewer))
    keys = {(c["axis"], c["kind"]) for c in s["comp"]}
    assert ("4", "pitch") in keys and ("4", "backlash") in keys and ("1", "backlash") in keys
    assert any(p["no"] == "1820" for p in s["params"]) and "CJ-" in s["reason"]
    assert client.post(f"{C}/{j['id']}/write", headers=eng).status_code == 409
    assert client.post(f"{C}/{j['id']}/cancel", headers=eng, json={"reason": "x"}).status_code == 409

    # 再驗單：只有分度項目；不影響出貨用的檢驗單
    v = ok(client.post(f"{C}/{j['id']}/verify", headers=eng), 201)
    assert len(v["items"]) == 1 and v["items"][0]["kind"] == "iso230" and v["comp_job"]["number"] == j["number"]
    assert client.post(f"{C}/{j['id']}/verify", headers=eng).status_code == 409
    after = grid(amp=0.8, half_b=0.5)
    vi = v["items"][0]
    ok(client.put(f"{P}/{v['id']}/items/{vi['id']}", headers=eng, json={"data": {"text": wide(after)}}))
    ok(client.post(f"{P}/{v['id']}/complete", headers=eng))
    j = ok(client.get(f"{C}/{j['id']}", headers=viewer))
    assert j["status"] == "verified" and j["after"]["result"]["a"] < j["result"]["before"]["a"]
    src = ok(client.get(f"{P}/{t['id']}", headers=viewer))
    assert src["comp_jobs"][0]["number"] == j["number"]
    from app.db import SessionLocal
    from app.models import Machine
    from app.services import precision

    with SessionLocal() as db:
        assert precision.current(db, db.get(Machine, m["id"])).id == t["id"]

    lst = ok(client.get(C, headers=viewer, params={"machine_id": m["id"]}))["items"]
    assert [x["id"] for x in lst] == [j["id"]]
    wb = load_workbook(io.BytesIO(client.get(f"{C}/{j['id']}/export.xlsx", headers=viewer).content))
    assert wb.sheetnames[:2] == ["補償表", "精度"] and wb["精度"].max_row == 4
    text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(client.get(f"{C}/{j['id']}/pdf", headers=viewer).content)).pages)
    assert "分度補償報告" in text and j["number"] in text and "補償後再驗" in text
    ok(client.put(f"/api/machines/{m['id']}", headers=admin, json={"doc_lang": "en"}))
    text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(client.get(f"{C}/{j['id']}/pdf", headers=viewer).content)).pages)
    assert "Indexing Compensation Report" in text and "Re-test after Compensation" in text


def test_controller_mismatch_cancel_and_incomplete(client, admin, make_user):
    eng, viewer, m, t, it = _setup_test(client, admin, make_user)
    ok(client.post(f"/api/machines/{m['id']}/params", headers=eng, json={"controller": "siemens", "reason": "出廠", "params": [], "comp": []}), 201)
    j = ok(client.post(C, headers=eng, json={"test_id": t["id"], "controller": "fanuc"}), 201)
    r = client.post(f"{C}/{j['id']}/write", headers=eng)
    assert r.status_code == 422 and "控制器" in r.json()["detail"]
    assert client.post(f"{C}/{j['id']}/cancel", headers=eng, json={"reason": ""}).status_code == 422
    assert ok(client.post(f"{C}/{j['id']}/cancel", headers=eng, json={"reason": "改用 Siemens"}))["status"] == "cancelled"
    j2 = ok(client.post(C, headers=eng, json={"test_id": t["id"], "controller": "siemens", "settings": {"axes": {"siemens": "AX4"}}}), 201)
    assert ok(client.post(f"{C}/{j2['id']}/write", headers=eng))["status"] == "written"
    # 資料未填完
    t2 = ok(client.post(f"/api/machines/{m['id']}/precision-tests", headers=eng), 201)
    r = client.post(f"{C}/preview", headers=eng, json={"test_id": t2["id"], "controller": "fanuc"})
    assert r.status_code == 422 and "還沒填完" in r.json()["detail"]


def test_migration_downgrade_0078():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0078")
    insp = inspect(engine)
    assert "comp_jobs" not in insp.get_table_names() and "comp_job_id" not in {c["name"] for c in insp.get_columns("precision_tests")}
    command.upgrade(cfg, "head")
    assert "comp_jobs" in inspect(engine).get_table_names()

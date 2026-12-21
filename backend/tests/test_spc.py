"""P80：量測統計與製程能力 SPC（計算、判異、三種來源與手動匯入、排除與凍結、異常處理與品質異常單、廠商能力、首頁與每週摘要、輸出）。"""

import io
from datetime import timedelta
import sys

import pytest
from openpyxl import Workbook, load_workbook

from app.db import SessionLocal, engine
from app.services import reports
from app.services import spc
from app.tools import perf_bench
from tests.p3_helpers import upload
from tests.test_inspections import with_values
from tests.test_service import machine, model, notes, ok, run_ft, uid
from tests.clock import freeze_today

S = "/api/spc"
A = "/api/assembly"
V = "/api/service"
T = reports.today()


@pytest.fixture(autouse=True)
def _freeze_today(monkeypatch):
    freeze_today(monkeypatch, sys.modules[__name__])


def counts(client, h):
    return ok(client.get("/api/dashboard/me", headers=h))["counts"]


def manual(client, h, **kw):
    body = {"source": "manual", "name": "手動項目", "usl": 17, "lsl": 5, "unit": "mm", **kw}
    return ok(client.post(S, headers=h, json=body))


def add(client, h, cid, values, label="", on=None):
    return ok(client.post(f"{S}/{cid}/points", headers=h, json={"values": values, "label": label, "measured_on": on or T.isoformat()}))


# ---------------------------------------------------------------- 計算與判異規則


def test_limits_capability_and_one_sided(client, admin, make_user):
    eng = make_user("eng")
    # X̄-R：n = 2
    c = manual(client, eng, subgroup_size=2)
    for vals in ([10, 12], [11, 13], [9, 11], [10, 10], [12, 14]):
        x = add(client, eng, c["id"], vals)
    assert x["mode"] == "xbar_r" and x["n"] == 2
    lim = x["limits"]
    assert lim["cl"] == pytest.approx(11.2) and lim["r_cl"] == pytest.approx(1.6)
    assert lim["ucl"] == pytest.approx(11.2 + 1.880 * 1.6) and lim["lcl"] == pytest.approx(11.2 - 1.880 * 1.6)
    assert lim["r_ucl"] == pytest.approx(3.267 * 1.6) and lim["r_lcl"] == 0 and lim["source"] == "auto"
    assert x["capability"]["sigma_within"] == pytest.approx(1.6 / 1.128, rel=1e-5)

    # I-MR：n = 1
    c = manual(client, eng, name="個別值")
    for v in (10, 12, 11, 13, 9):
        x = add(client, eng, c["id"], [v])
    assert x["mode"] == "imr"
    lim, cap = x["limits"], x["capability"]
    assert lim["cl"] == pytest.approx(11) and lim["r_cl"] == pytest.approx(2.25)
    assert lim["ucl"] == pytest.approx(11 + 2.66 * 2.25) and lim["r_ucl"] == pytest.approx(3.267 * 2.25)
    sw = 2.25 / 1.128
    assert cap["cp"] == pytest.approx(12 / (6 * sw), abs=1e-3) and cap["cpk"] == pytest.approx(6 / (3 * sw), abs=1e-3)
    assert cap["pp"] == pytest.approx(12 / (6 * (2.5 ** 0.5)), abs=1e-3) and cap["ppk"] == cap["pp"]
    assert cap["count"] == 5 and not cap["enough"] and not cap["low"] and cap["out_of_spec"] == 0
    assert cap["ppm"] == pytest.approx(147.8, abs=0.5)  # z = 6 / 1.581，兩側
    assert sum(b["count"] for b in x["histogram"]["bins"]) == 5 and len(x["histogram"]["curve"]) == 41

    # 單邊規格：只有上限
    x = ok(client.patch(f"{S}/{c['id']}", headers=eng, json={"lsl": None}))
    assert x["capability"]["cp"] is None and x["capability"]["cpk"] == pytest.approx(6 / (3 * sw), abs=1e-3)
    assert x["spec_text"] == "≤ 17 mm"
    assert client.patch(f"{S}/{c['id']}", headers=eng, json={"usl": None}).status_code == 422
    assert client.patch(f"{S}/{c['id']}", headers=eng, json={"usl": 4, "lsl": 5}).status_code == 422
    # 少於 5 組不算管制界限
    c3 = manual(client, eng, name="少量")
    for v in (1, 2, 3, 4):
        x = add(client, eng, c3["id"], [v])
    assert x["limits"] is None and x["capability"]["count"] == 4


def _pts(xs, rs=None):
    return [{"key": str(i), "label": f"P{i}", "date": T, "x": x, "values": [x], "r": (rs or {}).get(i)} for i, x in enumerate(xs)]


def _rules(xs, rs=None, usl=None, lsl=None):
    lim = {"cl": 0, "ucl": 3, "lcl": -3, "r_ucl": 5}
    return {(h["rule"], h["key"]) for h in spc._flags("imr", _pts(xs, rs), lim, usl, lsl)}


def test_rules():
    assert ("r1", "4") in _rules([0, 0, 0, 0, 4]) and ("r1", "4") in _rules([0, 0, 0, 0, -3.5])
    assert ("r2", "4") in _rules([0, 0, 2.5, 0, 2.5]) and not any(r == "r2" for r, _ in _rules([0, 0, 2.5, 0, -2.5]))
    assert ("r3", "4") in _rules([1.5, 1.5, 0, 1.5, 1.5])
    assert ("r4", "8") in _rules([0.5] * 9) and not any(r == "r4" for r, _ in _rules([0.5] * 8))
    assert ("r5", "5") in _rules([0, 0.1, 0.2, 0.3, 0.4, 0.5]) and ("r5", "5") in _rules([0.5, 0.4, 0.3, 0.2, 0.1, 0])
    assert ("r6", "2") in _rules([0, 0, 0], rs={2: 6})
    assert ("r7", "1") in _rules([0, 2], usl=1.5) and ("r7", "1") in _rules([0, -2], lsl=-1.5)
    # 沒有管制界限時只看規格
    assert {h["rule"] for h in spc._flags("imr", _pts([0, 0, 9]), None, 5, None)} == {"r7"}
    assert _rules([0.1, -0.2, 0.3, -0.1, 0.2]) == set()


def test_alarms_dedupe_manual_import_and_digest(client, admin, make_user, monkeypatch):
    eng = make_user("eng")
    eng2 = make_user("eng2")
    vw = make_user("vw", role="viewer")
    assert client.post(S, headers=vw, json={"source": "manual", "name": "x", "usl": 1}).status_code == 403
    assert client.post(S, headers=eng, json={"source": "manual", "name": "x"}).status_code == 422  # 沒有規格
    assert client.post(S, headers=eng, json={"source": "xyz", "name": "x", "usl": 1}).status_code == 422
    c = manual(client, eng, name="蝸桿節圓徑", nominal=11, usl=14, lsl=8, subgroup_size=1)
    assert c["number"] == "SPC-0001"
    cid = c["id"]
    assert client.post(f"{S}/{cid}/points", headers=vw, json={"values": [1]}).status_code == 403
    assert client.post(f"{S}/{cid}/points", headers=eng, json={"values": [1, 2]}).status_code == 422
    assert client.post(f"{S}/{cid}/points", headers=eng, json={"values": ["a"]}).status_code == 422
    base = [11.1, 10.9, 11.0, 11.2, 10.8, 11.0, 11.1, 10.9, 11.0, 11.05, 10.95, 11.0]
    for i, v in enumerate(base):
        x = add(client, eng, cid, [v], f"L{i + 1}", (T - timedelta(days=20 - i)).isoformat())
    assert x["alarms"] == [] and x["count"] == 12
    # 異常點：超出管制界限＋超出規格；通知只發一次
    x = add(client, eng, cid, [14.5], "L13")
    rules = {a["rule"] for a in x["alarms"]}
    na = len(x["alarms"])
    assert {"r1", "r6", "r7"} <= rules and x["open_alarms"] == na  # 自動界限含異常點，r4 也可能成立
    assert x["points"][-1]["rules"] and set(x["points"][-1]["rules"]) >= {"r1", "r7"}
    assert sum("SPC 異常" in t for t in notes(client, eng)) == 1
    assert sum("SPC 異常" in t for t in notes(client, admin)) == 1
    assert ok(client.post(f"{S}/{cid}/evaluate", headers=eng))["new"] == 0
    with SessionLocal() as db:
        assert spc.daily(db, T + timedelta(days=1 if T.weekday() != 6 else 2))["spc_alarms"] == 0
        db.commit()
    assert sum("SPC 異常" in t for t in notes(client, eng)) == 1

    # 首頁待辦：負責人與管理員看得到、其他人看不到
    assert counts(client, eng)["spc_alarms"] == na and counts(client, admin)["spc_alarms"] == na
    assert counts(client, eng2)["spc_alarms"] == 0 and counts(client, vw)["spc_alarms"] == 0
    # SPC 群組：只有群組成員看全部
    g = ok(client.post("/api/groups", headers=admin, json={"name": "品保", "member_ids": [uid(client, eng2)]}), 201)
    assert client.put(f"{S}/settings", headers=eng, json={"group_id": g["id"]}).status_code == 403
    ok(client.put(f"{S}/settings", headers=admin, json={"group_id": g["id"], "cpk_target": 1.33, "min_points": 20}))
    assert counts(client, eng2)["spc_alarms"] == na
    assert client.put(f"{S}/settings", headers=admin, json={"min_points": 2}).status_code == 422
    assert client.put(f"{S}/settings", headers=admin, json={"rules": ["r99"]}).status_code == 422

    # 確認與結案
    a1, a2 = x["alarms"][:2]
    assert client.post(f"{S}/alarms/{a1['id']}/ack", headers=vw, json={"note": "x"}).status_code == 403
    assert client.post(f"{S}/alarms/{a1['id']}/ack", headers=eng, json={"note": " "}).status_code == 422
    r = ok(client.post(f"{S}/alarms/{a1['id']}/ack", headers=eng, json={"note": "量測失誤，已重測"}))
    assert r["status"] == "acknowledged" and r["by"]
    assert client.post(f"{S}/alarms/{a1['id']}/ack", headers=eng, json={"note": "x"}).status_code == 409
    assert ok(client.post(f"{S}/alarms/{a1['id']}/close", headers=eng, json={}))["status"] == "closed"
    assert client.post(f"{S}/alarms/{a2['id']}/close", headers=eng, json={}).status_code == 422  # 未確認直接結案要說明
    assert len(ok(client.get(f"{S}/alarms", headers=eng, params={"status": "pending"}))) == na - 1

    # 排除點：要原因；排除後不算入界限與能力
    key = x["points"][-1]["key"]
    assert client.post(f"{S}/{cid}/exclude", headers=eng, json={"key": key, "reason": ""}).status_code == 422
    assert client.post(f"{S}/{cid}/exclude", headers=vw, json={"key": key, "reason": "x"}).status_code == 403
    assert client.post(f"{S}/{cid}/exclude", headers=eng, json={"key": "nope", "reason": "x"}).status_code == 404
    x = ok(client.post(f"{S}/{cid}/exclude", headers=eng, json={"key": key, "reason": "量具掉落後量測"}))
    assert x["points"][-1]["excluded"] and x["points"][-1]["exclude_reason"] == "量具掉落後量測" and x["capability"]["count"] == 12
    # 凍結界限：之後新增的點不改變界限
    x = ok(client.post(f"{S}/{cid}/freeze", headers=eng))
    assert x["frozen"] and x["limits"]["source"] == "frozen" and x["limits"]["based_on"] == 12
    cl = x["limits"]["cl"]
    x = add(client, eng, cid, [11.3], "L14")
    assert x["limits"]["cl"] == cl
    x = ok(client.post(f"{S}/{cid}/include", headers=eng, json={"key": key}))
    assert x["limits"]["cl"] == cl and not x["points"][-2]["excluded"]
    x = ok(client.post(f"{S}/{cid}/recalc", headers=eng))
    assert not x["frozen"] and x["limits"]["cl"] != cl
    # 改子群組大小會解除凍結
    ok(client.post(f"{S}/{cid}/freeze", headers=eng))
    x = ok(client.patch(f"{S}/{cid}", headers=eng, json={"subgroup_size": 2}))
    assert not x["frozen"]
    ok(client.patch(f"{S}/{cid}", headers=eng, json={"subgroup_size": 1}))

    # 刪除手動點：只能刪自己新增的
    pid = x["points"][0]["point_id"]
    assert client.delete(f"{S}/{cid}/points/{pid}", headers=eng2).status_code == 403
    ok(client.delete(f"{S}/{cid}/points/{pid}", headers=eng))

    # Excel 匯入：先檢查再套用
    wb = Workbook()
    ws = wb.active
    ws.append(["日期", "標籤", "值1", "備註"])
    ws.append([T.isoformat(), "L20", 11.02, ""])
    ws.append(["2026-13-01", "L21", 11.0, ""])
    ws.append([T.isoformat(), "L22", "abc", ""])
    buf = io.BytesIO()
    wb.save(buf)
    files = {"file": ("points.xlsx", buf.getvalue(), "application/octet-stream")}
    r = ok(client.post(f"{S}/{cid}/import", headers=eng, files=files))
    assert r["ok"] == 1 and r["errors"] == 2 and not r["applied"]
    assert client.post(f"{S}/{cid}/import", headers=eng, files=files, data={"apply": "true"}).status_code == 422
    wb = Workbook()
    ws = wb.active
    ws.append(["日期", "標籤", "值1", "備註"])
    ws.append([T, "L20", 11.02, "匯入"])
    ws.append([T.isoformat(), "L21", "10.98", ""])
    buf = io.BytesIO()
    wb.save(buf)
    r = ok(client.post(f"{S}/{cid}/import", headers=eng, files={"file": ("p.xlsx", buf.getvalue(), "application/octet-stream")},
                       data={"apply": "true"}))
    assert r["applied"] and r["ok"] == 2
    x = ok(client.get(f"{S}/{cid}", headers=vw))
    assert x["count"] == 15 and not x["can_edit"] and x["points"][-1]["label"] == "L21"
    assert client.post(f"{S}/{cid}/import", headers=eng, files={"file": ("x.xlsx", b"nope", "application/octet-stream")}).status_code == 422

    # 每週摘要：週一寄一次給 SPC 群組
    monday = T - timedelta(days=T.weekday()) + timedelta(days=7)
    with SessionLocal() as db:
        assert spc.weekly_digest(db, monday + timedelta(days=1)) == 0
        assert spc.weekly_digest(db, monday) == 1
        assert spc.weekly_digest(db, monday) == 0
        db.commit()
    assert any("SPC 每週摘要" in t for t in notes(client, eng2))
    assert not any("SPC 每週摘要" in t for t in notes(client, eng))
    ok(client.put(f"{S}/settings", headers=admin, json={"group_id": g["id"], "weekly_digest": False}))
    with SessionLocal() as db:
        assert spc.weekly_digest(db, monday + timedelta(days=7)) == 0

    # 暫停與刪除
    x = ok(client.post(f"{S}/{cid}/status", headers=eng, json={"status": "paused"}))
    assert x["status"] == "paused"
    assert client.delete(f"{S}/{cid}", headers=eng).status_code == 403
    ok(client.delete(f"{S}/{cid}", headers=admin))
    assert client.get(f"{S}/{cid}", headers=eng).status_code == 404


# ---------------------------------------------------------------- 來源：檢驗、組裝、精度校正


def test_sources_suggestions_quality_and_vendors(client, admin, make_user):
    eng = make_user("eng")
    qc = make_user("qc")
    vw = make_user("vw", role="viewer")
    ok(client.post("/api/vendors", headers=admin, json={"code": "V-JG", "name": "精工"}), 201)
    shaft = upload(client, eng, "RSH320AE0000", "傳動軸", "model_3d")
    ok(client.post(f"/api/documents/{shaft['id']}/release", headers=admin))
    good = [[19.990, 19.991, 19.989], [19.988, 19.990, 19.991], [19.990, 19.989, 19.990]]
    bad = [[19.997, 19.982, 19.999], [19.983, 19.998, 19.985], [19.999, 19.984, 19.997]]
    ins_ids = []
    for i in range(6):
        sup, vals = ("大成機械", good[i // 2]) if i % 2 == 0 else ("精工", bad[i // 2])
        body = {"document_id": shaft["id"], "supplier": sup, "sample_size": 3, "kind": "incoming", "lot_no": f"LOT-{i + 1}",
                "inspected_on": (T - timedelta(days=10 - i)).isoformat(),
                "items": with_values([vals, [120.0, 120.01, 119.99], ["ok", "ok", "ok"]])}
        ins = ok(client.post("/api/inspections", headers=qc, json=body), 201)
        ok(client.post(f"/api/inspections/{ins['id']}/complete", headers=qc, json={"result": "pass"}))
        ins_ids.append(ins["id"])

    # 組裝／出廠檢驗：6 台
    top, *_ = model(client, admin)
    recs = []
    for i, pos in enumerate((0.001, 0.002, 0.0015, 0.002, 0.0018, 0.0012)):
        m = machine(client, eng, f"RT-{300 + i}", top, status="building")
        rec = ok(client.post(f"{A}/records", headers=eng, json={"machine_id": m["id"], "document_id": top["id"], "kind": "final_test"}), 201)
        ok(client.post(f"{A}/records/{rec['id']}/entries", headers=eng, json={"step_seq": 1, "key": "pos", "value": pos}))
        recs.append(rec)

    sug = ok(client.get(f"{S}/suggestions", headers=eng))
    keys = {(s["source"], s["document"]["id"], s["match_key"]): s for s in sug}
    s1 = keys[("inspection", shaft["id"], "b:1")]
    assert s1["count"] == 6 and "軸徑" in s1["label"] and s1["spec_text"].startswith("19.979")
    assert ("inspection", shaft["id"], "b:2") in keys
    s_pos = keys[("assembly", top["id"], "1:pos")]
    assert s_pos["count"] == 6 and s_pos["label"] == "精度檢驗／定位精度"

    # 由建議建立：帶入名稱、規格、子群組大小
    assert client.post(S, headers=vw, json={"source": "inspection", "document_id": shaft["id"], "match_key": "b:1"}).status_code == 403
    assert client.post(S, headers=eng, json={"source": "inspection", "document_id": shaft["id"], "match_key": "b:9"}).status_code == 404
    c = ok(client.post(S, headers=eng, json={"source": "inspection", "document_id": shaft["id"], "match_key": "b:1"}))
    assert client.post(S, headers=eng, json={"source": "inspection", "document_id": shaft["id"], "match_key": "b:1"}).status_code == 409
    x = ok(client.get(f"{S}/{c['id']}", headers=eng))
    assert x["mode"] == "xbar_r" and x["n"] == 3 and x["usl"] == 20 and x["lsl"] == pytest.approx(19.979) and "#1" in x["name"]
    assert len(x["points"]) == 6 and x["points"][0]["label"] == "LOT-1" and x["points"][0]["link"] == f"/inspections/{ins_ids[0]}"
    assert x["filters"]["suppliers"] == ["大成機械", "精工"]
    assert ("inspection", shaft["id"], "b:1") not in {(s["source"], s["document"]["id"], s["match_key"])
                                                      for s in ok(client.get(f"{S}/suggestions", headers=eng))}
    f = ok(client.get(f"{S}/{c['id']}", headers=eng, params={"supplier": "精工"}))
    assert [p["label"] for p in f["points"]] == ["LOT-2", "LOT-4", "LOT-6"]
    f = ok(client.get(f"{S}/{c['id']}", headers=eng, params={"since": (T - timedelta(days=6)).isoformat()}))
    assert [p["label"] for p in f["points"]] == ["LOT-5", "LOT-6"]
    assert ok(client.get(f"{S}/by-document/{shaft['id']}", headers=eng))[0]["match_key"] == "b:1"
    # 子群組大小改 1：每個樣品一點
    x = ok(client.patch(f"{S}/{c['id']}", headers=eng, json={"subgroup_size": 1}))
    assert x["mode"] == "imr" and len(x["points"]) == 18 and x["points"][1]["label"] == "LOT-1#2"
    ok(client.patch(f"{S}/{c['id']}", headers=eng, json={"subgroup_size": 3}))

    # 廠商能力：精工 Cpk 不足，併入廠商品質
    ok(client.put(f"{S}/settings", headers=admin, json={"min_points": 5}))
    vc = {v["supplier"]: v for v in ok(client.get(f"{S}/vendors", headers=eng))}
    assert vc["精工"]["cpk_low"] == 1 and vc["精工"]["vendor"]["name"] == "精工" and vc["大成機械"]["vendor"] is None
    assert vc["大成機械"]["cpk_low"] == 0 and vc["大成機械"]["worst_cpk"] > vc["精工"]["worst_cpk"]
    vs = {v["vendor"]["name"]: v for v in ok(client.get("/api/quality/vendors", headers=eng))}
    assert vs["精工"]["cpk_low"] == 1 and vs["精工"]["cpk_items"] == 1 and vs["精工"]["count"] == 0
    lst = ok(client.get(S, headers=eng, params={"low": True}))
    assert lst == [] or all(b["cpk_low"] for b in lst)

    # 檢驗單完成時自動評估：超規格 → 異常
    body = {"document_id": shaft["id"], "supplier": "精工", "sample_size": 3, "kind": "incoming", "lot_no": "LOT-7",
            "items": with_values([[19.990, 19.970, 19.991], [120.0, 120.0, 120.0], ["ok", "ok", "ok"]])}
    ins = ok(client.post("/api/inspections", headers=qc, json=body), 201)
    ok(client.post(f"/api/inspections/{ins['id']}/complete", headers=qc, json={"result": "conditional", "disposition": "特採"}))
    x = ok(client.get(f"{S}/{c['id']}", headers=eng))
    r7 = next(a for a in x["alarms"] if a["rule"] == "r7")
    assert r7["point_label"] == "LOT-7" and r7["value"] == pytest.approx(19.970)
    assert any("SPC 異常" in t for t in notes(client, eng))

    # 一鍵開品質異常單
    dr = ok(client.get("/api/quality/source/draft", headers=eng, params={"type": "spc_alarm", "id": r7["id"]}))
    assert "量測值超出規格" in dr["fields"]["description"] and "LOT-7" in dr["fields"]["description"]
    assert dr["fields"]["vendor_id"] and dr["fields"]["responsibility"] == "vendor"
    qi = ok(client.post("/api/quality/issues/from-source", headers=eng, json={"source_type": "spc_alarm", "source_id": r7["id"]}))
    assert qi["source_link"] == f"/spc/{c['id']}" and qi["document"]["id"] == shaft["id"]
    assert client.post("/api/quality/issues/from-source", headers=eng,
                       json={"source_type": "spc_alarm", "source_id": r7["id"]}).status_code == 409
    a = next(a for a in ok(client.get(f"{S}/{c['id']}", headers=eng))["alarms"] if a["id"] == r7["id"])
    assert a["quality_issue"]["number"] == qi["number"] and a["status"] == "acknowledged"

    # 組裝來源：I-MR；新的量測儲存時自動評估
    ca = ok(client.post(S, headers=eng, json={"source": "assembly", "document_id": top["id"], "match_key": "1:pos"}))
    x = ok(client.get(f"{S}/{ca['id']}", headers=eng))
    assert x["mode"] == "imr" and len(x["points"]) == 6 and x["points"][0]["label"] == "RT-300" and x["usl"] == 0.005 and x["lsl"] == 0
    assert x["points"][0]["link"] == f"/assembly/records/{recs[0]['id']}"
    assert [a["rule"] for a in x["alarms"]] == ["r8"] and x["cpk_low"]  # 定位精度離下限太近，Cpk 不足
    assert client.patch(f"{S}/{ca['id']}", headers=eng, json={"subgroup_size": 3}).status_code == 422
    assert client.patch(f"{S}/{ca['id']}", headers=eng, json={"supplier": "x"}).status_code == 422
    m = machine(client, eng, "RT-399", top, status="building")
    rec = ok(client.post(f"{A}/records", headers=eng, json={"machine_id": m["id"], "document_id": top["id"], "kind": "final_test"}), 201)
    ok(client.post(f"{A}/records/{rec['id']}/entries", headers=eng, json={"step_seq": 1, "key": "pos", "value": 0.0065, "note": "超差待調整"}))
    x = ok(client.get(f"{S}/{ca['id']}", headers=eng))
    assert {a["rule"] for a in x["alarms"]} >= {"r7"} and x["points"][-1]["label"] == "RT-399"

    # 精度校正來源
    sm = machine(client, eng, "RT-500", top, T - timedelta(days=30))
    fac = ok(client.post(f"{A}/records", headers=eng, json={"machine_id": sm["id"], "document_id": top["id"], "kind": "final_test"}), 201)
    run_ft(client, eng, fac["id"], 0.003)
    for pos in (0.004, 0.0045):
        o = ok(client.post(f"{V}/orders", headers=eng, json={"serial": "RT-500", "type": "calibration", "problem": "年度精度校正"}))
        rec = ok(client.post(f"{V}/orders/{o['id']}/calibration", headers=eng))
        run_ft(client, eng, rec["id"], pos)
    cc = ok(client.post(S, headers=eng, json={"source": "calibration", "document_id": top["id"], "match_key": "1:pos"}))
    x = ok(client.get(f"{S}/{cc['id']}", headers=eng))
    assert [p["x"] for p in x["points"]] == [0.004, 0.0045] and x["source_label"] == "精度校正"
    # 組裝來源不含校正紀錄
    assert all(p["label"] != "RT-500" or p["x"] == 0.003 for p in ok(client.get(f"{S}/{ca['id']}", headers=eng))["points"])

    # 清單、篩選
    lst = ok(client.get(S, headers=eng))
    assert {b["number"] for b in lst} == {"SPC-0001", "SPC-0002", "SPC-0003"}
    assert {b["number"] for b in ok(client.get(S, headers=eng, params={"alarm": True}))} >= {"SPC-0002"}
    assert [b["number"] for b in ok(client.get(S, headers=eng, params={"source": "calibration"}))] == ["SPC-0003"]

    # 輸出
    r = client.get(f"{S}/{c['id']}/export.xlsx", headers=vw)
    assert r.status_code == 200
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["點資料", "計算結果", "異常"]
    assert wb["點資料"].max_row == 8 and wb["異常"].max_row >= 2
    r = client.get(f"{S}/{c['id']}/report.pdf", headers=vw)
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    r = client.get(f"{S}/{ca['id']}/report.pdf", headers=vw, params={"since": T.isoformat()})
    assert r.status_code == 200

    # 單頁查詢數不隨點數增加
    qcount = perf_bench.QueryCounter(engine)
    try:
        with qcount.capture():
            ok(client.get(f"{S}/{ca['id']}", headers=eng))
        n1 = len(qcount.items)
        for i in range(4):
            m = machine(client, eng, f"RT-41{i}", top, status="building")
            rec = ok(client.post(f"{A}/records", headers=eng, json={"machine_id": m["id"], "document_id": top["id"], "kind": "final_test"}), 201)
            ok(client.post(f"{A}/records/{rec['id']}/entries", headers=eng, json={"step_seq": 1, "key": "pos", "value": 0.002}))
        qcount.items.clear()
        with qcount.capture():
            ok(client.get(f"{S}/{ca['id']}", headers=eng))
        assert len(qcount.items) <= n1 + 1
    finally:
        qcount.close()


def test_migration():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0063")
    names = set(inspect(engine).get_table_names())
    assert not names & {"spc_characteristics", "spc_points", "spc_alarms"}
    command.upgrade(cfg, "head")
    assert {"spc_characteristics", "spc_points", "spc_alarms"} <= set(inspect(engine).get_table_names())

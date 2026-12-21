"""P81：管制計畫（建立與發行、帶入特性、CC／SC 建議與標記、覆蓋率與缺口、檢驗單範本、改版連動、首頁、輸出）。"""

import io
from datetime import timedelta
import sys

import pytest
from openpyxl import load_workbook

from app.db import SessionLocal, engine
from app.models import SpcCharacteristic
from app.services import reports
from app.tools import perf_bench
from tests.p3_helpers import upload
from tests.test_inspections import ITEMS
from tests.test_service import new_rev, notes, ok, uid
from tests.clock import freeze_today

C = "/api/control-plans"
A = "/api/assembly"
T = reports.today()


@pytest.fixture(autouse=True)
def _freeze_today(monkeypatch):
    freeze_today(monkeypatch, sys.modules[__name__])


def d(days: int) -> str:
    return (T + timedelta(days=days)).isoformat()


def counts(client, h):
    return ok(client.get("/api/dashboard/me", headers=h))["counts"]


def setup(client, admin, make_user):
    eng = make_user("eng")
    vw = make_user("view", role="viewer")
    shaft = upload(client, eng, "RSH320AB0000", "蝸桿軸", "model_3d")
    ok(client.post(f"/api/documents/{shaft['id']}/release", headers=admin))
    rows = [
        {"item": "蝸桿軸：傳遞扭矩", "failure_mode": "軸頸磨耗", "effect": "背隙變大、定位精度不良", "severity": 9, "cause": "硬度不足",
         "occurrence": 2, "detection_ctrl": "硬度抽驗", "detection": 2},
        {"item": "蝸桿軸：支撐軸承", "failure_mode": "軸承配合過鬆", "effect": "異音", "severity": 7, "cause": "軸徑超差",
         "occurrence": 8, "detection_ctrl": "外徑量測", "detection": 7, "action": "改用分厘卡全檢", "action_status": "open",
         "owner_id": uid(client, eng),
         "due_date": d(30)},
        {"item": "蝸桿軸：外觀", "failure_mode": "刮傷", "effect": "外觀不良", "severity": 3, "cause": "搬運", "occurrence": 2,
         "detection": 2},
    ]
    f = ok(client.post("/api/fmeas", headers=eng, json={"document_id": shaft["id"], "title": "蝸桿軸 DFMEA", "rows": rows}), 201)
    ok(client.post("/api/inspections", headers=eng, json={"document_id": shaft["id"], "items": ITEMS, "sample_size": 1}), 201)
    wi = ok(client.post(f"{A}/instructions", headers=eng, json={"document_id": shaft["id"]}), 201)
    steps = [{"title": "鎖附軸承座", "checks": [{"key": "t1", "label": "鎖附扭力", "kind": "torque", "nominal": 25, "upper": 2, "lower": -2},
                                             {"key": "ok", "label": "確認方向", "kind": "check"}]}]
    ok(client.put(f"{A}/instructions/{wi['id']}", headers=eng, json={"steps": steps}))
    ok(client.post(f"{A}/instructions/{wi['id']}/release", headers=eng))
    return eng, vw, shaft, f, wi


def gauge(client, h, name, due):
    return ok(client.post("/api/gauges", headers=h, json={"name": name, "cal_type": "external", "next_due_on": d(due)}))


def add_spc(doc_id, source, key):
    with SessionLocal() as db:
        n = db.query(SpcCharacteristic).count()
        db.add(SpcCharacteristic(number=f"SPC-T{n + 1}", name=key, source=source, document_id=doc_id, match_key=key,
                                 baseline={}, excluded={}, rules=[], usl=1, lsl=0))
        db.commit()


def kinds(plan):
    return sorted({g["kind"] for g in plan["gaps"]["items"] if g["level"] == "block"})


def test_lifecycle_candidates_gaps_special_and_template(client, admin, make_user):
    eng, vw, shaft, f, wi = setup(client, admin, make_user)
    assert client.post(C, headers=vw, json={"document_id": shaft["id"]}).status_code == 403
    p = ok(client.post(C, headers=eng, json={"document_id": shaft["id"]}), 201)
    assert p["number"].startswith("CP-") and p["rev"] == 1 and p["status"] == "draft" and p["fmea"]["id"] == f["id"]
    assert client.post(C, headers=eng, json={"document_id": shaft["id"]}).status_code == 409
    doc = ok(client.get(f"/api/documents/{shaft['id']}/control-plan", headers=vw))
    assert doc["draft"]["id"] == p["id"] and doc["released"] is None and not doc["can_edit"]

    # 帶入特性：DFMEA 建議 CC／SC、檢驗項目、指導書扭力（確認項不列）
    cand = ok(client.get(f"{C}/candidates", headers=eng, params={"document_id": shaft["id"], "plan_id": p["id"]}))
    assert [c["suggest"] for c in cand["fmea"]] == ["CC", "SC", ""]
    assert [c["high_risk"] for c in cand["fmea"]] == [True, True, False]
    assert [c["key"] for c in cand["inspection"]] == ["b:1", "b:2", "n:外觀"]
    b1 = cand["inspection"][0]["row"]
    assert b1["usl"] == 20 and b1["lsl"] == pytest.approx(19.979) and b1["method"] == "外徑分厘卡"
    assert cand["inspection"][2]["row"]["usl"] is None and cand["inspection"][2]["row"]["spec_text"]
    assert [(c["key"], c["kind"]) for c in cand["assembly"]] == [("1:t1", "torque")]
    assert cand["assembly"][0]["row"]["usl"] == 27 and cand["assembly"][0]["row"]["char_type"] == "process"

    rows = [cand["fmea"][0]["row"], {**b1, "special": "CC"}, cand["assembly"][0]["row"]]
    p = ok(client.put(f"{C}/{p['id']}", headers=eng, json={"rows": rows}))
    assert [r["seq"] for r in p["rows"]] == [1, 2, 3] and p["rows"][0]["fmea_row_id"] == cand["fmea"][0]["row"]["fmea_row_id"]
    assert p["cc"] == 2 and p["problems"] == ["第 1 列「軸頸磨耗」沒有填反應計畫"]
    cand = ok(client.get(f"{C}/candidates", headers=eng, params={"document_id": shaft["id"], "plan_id": p["id"]}))
    assert [c["in_plan"] for c in cand["fmea"]] == [True, False, False]
    assert [c["in_plan"] for c in cand["inspection"]] == [True, False, False] and cand["assembly"][0]["in_plan"]
    assert client.put(f"{C}/{p['id']}", headers=eng, json={"rows": [{"characteristic": "x", "special": "XX"}]}).status_code == 422
    assert client.put(f"{C}/{p['id']}", headers=eng, json={"rows": [{"characteristic": "x", "usl": 1, "lsl": 2}]}).status_code == 422
    assert client.put(f"{C}/{p['id']}", headers=vw, json={"rows": []}).status_code == 403
    r = client.post(f"{C}/{p['id']}/release", headers=eng)
    assert r.status_code == 422 and "反應計畫" in r.json()["detail"]

    # 缺口：沒有量具、CC 沒有 SPC、DFMEA 高風險未涵蓋；組裝扭力沒有量具
    rows[0] = {**rows[0], "reaction_plan": "停線、追查熱處理批號"}
    p = ok(client.put(f"{C}/{p['id']}", headers=eng, json={"rows": rows}))
    assert kinds(p) == ["fmea_uncovered", "no_gauge", "no_spc"] and p["gaps"]["blocking"] == 4
    warn = {g["kind"] for g in p["gaps"]["items"] if g["level"] == "warn"}
    assert warn == {"inspection_missing"}  # DFMEA 列是計數特性，不需要 SPC
    assert p["gaps"]["total"] == 6 and p["gaps"]["covered"] == 3 and p["coverage_pct"] == 50
    r = client.post(f"{C}/{p['id']}/release", headers=eng)
    assert r.status_code == 422 and "必須處理的缺口" in r.json()["detail"]

    # 量具過期 → 無法使用；換成有效量具、建立 SPC、加入 DFMEA 第 2 列 → 可發行
    old = gauge(client, eng, "過期分厘卡", -1)
    rows[1] = {**rows[1], "gauge_id": old["id"]}
    p = ok(client.put(f"{C}/{p['id']}", headers=eng, json={"rows": rows}))
    assert "gauge_invalid" in kinds(p)
    mic, tw = gauge(client, eng, "外徑分厘卡", 100), gauge(client, eng, "扭力扳手", 100)
    rows[1], rows[2] = {**rows[1], "gauge_id": mic["id"]}, {**rows[2], "gauge_id": tw["id"]}
    rows.append({**cand["fmea"][1]["row"], "reaction_plan": "全檢並隔離"})
    add_spc(shaft["id"], "inspection", "b:1")
    p = ok(client.put(f"{C}/{p['id']}", headers=eng, json={"rows": rows}))
    assert p["gaps"]["blocking"] == 0 and p["rows"][3]["special"] == "SC"
    p = ok(client.post(f"{C}/{p['id']}/release", headers=eng))
    assert p["status"] == "released" and p["based_on_revision"] and p["released_by"]
    assert client.put(f"{C}/{p['id']}", headers=eng, json={"rows": []}).status_code == 409

    # CC／SC 標記：檢驗單、指導書、SPC
    x = ok(client.post("/api/inspections", headers=eng, json={"document_id": shaft["id"], "copy_last": True}), 201)
    assert [it["special"] for it in x["items"]] == ["CC"]  # 範本改用管制計畫的檢驗列
    assert x["items"][0]["balloon"] == "1" and x["items"][0]["gauge_id"] == mic["id"] and x["items"][0]["upper_tol"] == 0
    tpl = ok(client.get("/api/inspections/template", headers=eng, params={"document_id": shaft["id"]}))
    assert tpl["from_control_plan"] and [i["characteristic"] for i in tpl["items"]] == ["軸徑 φ20 h7"]
    w = ok(client.get(f"{A}/instructions/{wi['id']}", headers=eng))
    assert w["steps"][0]["checks"][0]["special"] == "" and w["steps"][0]["checks"][1]["special"] == ""
    spc_list = ok(client.get("/api/spc", headers=eng))
    items = spc_list["items"] if isinstance(spc_list, dict) else spc_list
    assert [c["special"] for c in items] == ["CC"]
    assert ok(client.get(f"/api/spc/{items[0]['id']}", headers=eng))["special"] == "CC"
    assert ok(client.get(f"{C}/special/{shaft['id']}", headers=vw)) == {"b:1": "CC"}
    cov = ok(client.get(f"{C}/by-fmea/{f['id']}", headers=vw))
    assert len(cov) == 2 and all(v[0]["number"] == p["number"] for v in cov.values())

    # 開新版：草稿只能一份；發行後舊版作廢；SC 標在指導書扭力上
    p2 = ok(client.post(f"{C}/{p['id']}/revise", headers=eng), 201)
    assert p2["rev"] == 2 and p2["number"] == p["number"] and len(p2["rows"]) == 4
    assert client.post(f"{C}/{p['id']}/revise", headers=eng).status_code == 409
    assert client.post(C, headers=eng, json={"document_id": shaft["id"]}).status_code == 409
    rows2 = [{**r, "gauge_id": r["gauge_id"]} for r in p2["rows"]]
    rows2[2]["special"] = "SC"
    p2 = ok(client.put(f"{C}/{p2['id']}", headers=eng, json={"rows": rows2}))
    assert kinds(p2) == ["no_spc"]
    add_spc(shaft["id"], "assembly", "1:t1")
    ok(client.post(f"{C}/{p2['id']}/release", headers=eng))
    assert ok(client.get(f"{C}/{p['id']}", headers=eng))["status"] == "obsolete"
    w = ok(client.get(f"{A}/instructions/{wi['id']}", headers=eng))
    assert w["steps"][0]["checks"][0]["special"] == "SC"
    doc = ok(client.get(f"/api/documents/{shaft['id']}/control-plan", headers=eng))
    assert doc["released"]["rev"] == 2 and [h["rev"] for h in doc["history"]] == [2, 1]

    # 未發行的文件不能發行管制計畫；標準件不能建立
    draft_doc = upload(client, eng, "RSH320AC0000", "軸承座", "model_3d")
    q = ok(client.post(C, headers=eng, json={"document_id": draft_doc["id"]}), 201)
    ok(client.put(f"{C}/{q['id']}", headers=eng, json={"rows": [{"characteristic": "外觀", "control_method": "目視", "reaction_plan": "重工"}]}))
    assert client.post(f"{C}/{q['id']}/release", headers=eng).status_code == 409
    ok(client.post(f"{C}/{q['id']}/obsolete", headers=eng), 204)
    assert client.get(f"{C}/{q['id']}", headers=eng).status_code == 404


def released_plan(client, eng, doc):
    p = ok(client.post(C, headers=eng, json={"document_id": doc["id"]}), 201)
    rows = [{"characteristic": "外觀", "spec_text": "無刮傷", "control_method": "目視", "reaction_plan": "重工"}]
    ok(client.put(f"{C}/{p['id']}", headers=eng, json={"rows": rows}))
    return ok(client.post(f"{C}/{p['id']}/release", headers=eng))


def test_review_linkage_counts_list_and_export(client, admin, make_user):
    eng, vw, shaft, f, wi = setup(client, admin, make_user)
    cand = ok(client.get(f"{C}/candidates", headers=eng, params={"document_id": shaft["id"]}))
    p = ok(client.post(C, headers=eng, json={"document_id": shaft["id"], "phase": "pre_launch", "title": "蝸桿軸量試管制計畫"}), 201)
    mic = gauge(client, eng, "外徑分厘卡", 100)
    rows = [{**cand["fmea"][0]["row"], "reaction_plan": "停線"}, {**cand["fmea"][1]["row"], "reaction_plan": "全檢", "gauge_id": None},
            {**cand["inspection"][0]["row"], "gauge_id": mic["id"]}, {**cand["inspection"][1]["row"], "gauge_id": mic["id"]},
            {**cand["inspection"][2]["row"]}, {**cand["assembly"][0]["row"], "gauge_id": mic["id"]}]
    p = ok(client.put(f"{C}/{p['id']}", headers=eng, json={"rows": rows, "team": "設計、品保、組裝"}))
    assert p["gaps"]["blocking"] == 0 and p["coverage_pct"] == 100 and p["phase_label"] == "量試"
    p = ok(client.post(f"{C}/{p['id']}/release", headers=eng))
    assert counts(client, eng)["control_plans_review"] == 0

    # 文件發行新版 → 需重新確認，通知建立人
    new_rev(client, admin, shaft)
    p = ok(client.get(f"{C}/{p['id']}", headers=eng))
    assert p["needs_review"] and p["stale"] and "已發行" in p["review_reason"]
    assert any("管制計畫需重新確認" in t for t in notes(client, eng))
    assert counts(client, eng)["control_plans_review"] == 1 and counts(client, vw)["control_plans_review"] == 0
    assert [x["id"] for x in ok(client.get(C, headers=vw, params={"needs_review": True}))["items"]] == [p["id"]]
    assert client.post(f"{C}/{p['id']}/keep", headers=vw, json={"note": "x"}).status_code == 403
    assert client.post(f"{C}/{p['id']}/keep", headers=eng, json={"note": " "}).status_code == 422
    p = ok(client.post(f"{C}/{p['id']}/keep", headers=eng, json={"note": "改版只改倒角，不影響管制特性"}))
    assert not p["needs_review"] and not p["stale"]
    assert client.post(f"{C}/{p['id']}/keep", headers=eng, json={"note": "x"}).status_code == 409

    # DFMEA 重新確認 → 需重新確認
    ok(client.post(f"/api/fmeas/{f['id']}/confirm", headers=eng))
    p = ok(client.get(f"{C}/{p['id']}", headers=eng))
    assert p["needs_review"] and f["number"] in p["review_reason"]
    ok(client.post(f"{C}/{p['id']}/keep", headers=eng, json={"note": "評分未變"}))

    # 作業指導書發行新版 → 需重新確認
    w2 = ok(client.post(f"{A}/instructions/{wi['id']}/revise", headers=eng), 201)
    ok(client.post(f"{A}/instructions/{w2['id']}/release", headers=eng))
    p = ok(client.get(f"{C}/{p['id']}", headers=eng))
    assert p["needs_review"] and "第 2 版已發行" in p["review_reason"]

    # 清單篩選：CC、缺口；查詢數不隨筆數增加
    assert [x["id"] for x in ok(client.get(C, headers=vw, params={"cc": True}))["items"]] == [p["id"]]
    assert ok(client.get(C, headers=vw, params={"gaps": True}))["items"] == []
    qcount = perf_bench.QueryCounter(engine)
    try:
        with qcount.capture():
            ok(client.get(C, headers=eng))
        n1 = len(qcount.items)
        for i in range(4):
            doc = upload(client, eng, f"RSH320A{i}0000", f"零件{i}", "model_3d")
            ok(client.post(f"/api/documents/{doc['id']}/release", headers=admin))
            released_plan(client, eng, doc)
        qcount.items.clear()
        with qcount.capture():
            items = ok(client.get(C, headers=eng))["items"]
        assert len(items) == 5 and len(qcount.items) <= n1 + 1
    finally:
        qcount.close()

    # 輸出
    r = client.get(f"{C}/{p['id']}/export.xlsx", headers=vw)
    assert r.status_code == 200
    wb = load_workbook(io.BytesIO(r.content))
    ws = wb["管制計畫"]
    assert ws.cell(row=1, column=5).value == "特殊特性" and ws.cell(row=2, column=5).value == "◆ CC"
    assert ws.cell(row=3, column=5).value == "▲ SC" and ws.max_row == 7
    assert "設計、品保、組裝" in [c.value for c in wb["表頭"]["B"]]
    r = client.get(f"{C}/{p['id']}/report.pdf", headers=vw)
    assert r.status_code == 200 and r.content[:4] == b"%PDF"


def test_migration():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0064")
    assert not set(inspect(engine).get_table_names()) & {"control_plans", "control_plan_rows"}
    command.upgrade(cfg, "head")
    assert {"control_plans", "control_plan_rows"} <= set(inspect(engine).get_table_names())

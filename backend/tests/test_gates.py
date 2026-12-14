"""P57：設計階段閘門。"""

import io
from datetime import date, timedelta

from openpyxl import load_workbook

from app.db import SessionLocal
from app.models import AnnotationCheck, CostEstimate, Document, Fmea, FmeaRow, Project, PrototypeBuild, PrototypeIssue, User
from app.services import gates
from tests.p3_helpers import submit, upload, user_id


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json()


def notes(client, headers):
    n = ok(client.get("/api/notifications", headers=headers))
    return n["items"] if isinstance(n, dict) else n


def setup(client, admin, make_user):
    eng, lead = make_user("eng"), make_user("lead")
    viewer = make_user("view", role="viewer")
    ids = {u: user_id(client, admin, u) for u in ("eng", "lead", "view")}
    p = ok(client.post("/api/projects", headers=admin, json={"code": "RT-250", "name": "RT250 四軸轉台"}), 201)
    return eng, lead, viewer, ids, p


def stage(data, key):
    return next(s for s in data["stages"] if s["key"] == key)


def check(s, t):
    return next(c for c in s["checks"] if c["type"] == t)


def test_templates_and_validation(client, admin, make_user):
    eng, lead, viewer, ids, p = setup(client, admin, make_user)
    ts = ok(client.get("/api/gates/templates", headers=eng))
    assert len(ts) == 1 and ts[0]["is_default"] and [s["key"] for s in ts[0]["stages"]] == ["dr0", "dr1", "dr2", "dr3"]
    assert {c["type"] for c in ok(client.get("/api/gates/checks", headers=eng))} == set(gates.CHECKS)

    base = {"name": "搖擺頭", "stages": [{"key": "a", "name": "基本", "dr_stage": "dr1", "milestone": "基本設計",
                                          "checks": [{"type": "dr_held"}, {"type": "proto_issues_closed", "params": {"severities": ["A"]}}],
                                          "manual": [{"text": "主軸剛性確認"}, {"text": " "}]}]}
    assert client.post("/api/gates/templates", headers=eng, json=base).status_code == 403
    bad = [
        {**base, "stages": []},
        {**base, "stages": [{**base["stages"][0], "checks": [{"type": "nope"}]}]},
        {**base, "stages": [base["stages"][0], base["stages"][0]]},
        {**base, "stages": [{**base["stages"][0], "dr_stage": ""}]},
        {**base, "stages": [{**base["stages"][0], "checks": [{"type": "proto_issues_closed", "params": {"severities": ["X"]}}]}]},
        {**base, "stages": [{**base["stages"][0], "checks": [{"type": "dr_actions_closed", "params": {"stages": ["dr9"]}}]}]},
    ]
    for b in bad:
        assert client.post("/api/gates/templates", headers=admin, json=b).status_code == 422, b
    t = ok(client.post("/api/gates/templates", headers=admin, json={**base, "is_default": True}), 201)
    assert t["stages"][0]["manual"] == [{"text": "主軸剛性確認", "hint": ""}]
    assert t["stages"][0]["checks"][1]["params"] == {"severities": ["A"]} and t["stages"][0]["checks"][0]["required"] is True
    assert client.post("/api/gates/templates", headers=admin, json=base).status_code == 409
    ts = ok(client.get("/api/gates/templates", headers=eng))
    assert [x["name"] for x in ts if x["is_default"]] == ["搖擺頭"]

    # 專案用範本時不能刪
    ok(client.put(f"/api/projects/{p['id']}/gates/settings", headers=admin, json={"template_id": t["id"]}))
    assert client.delete(f"/api/gates/templates/{t['id']}", headers=admin).status_code == 409
    ok(client.put(f"/api/projects/{p['id']}/gates/settings", headers=admin, json={"template_id": ts[1]["id"]}))
    assert client.delete(f"/api/gates/templates/{t['id']}", headers=admin).status_code == 204


def test_gate_checks_and_sign_flow(client, admin, make_user):
    eng, lead, viewer, ids, p = setup(client, admin, make_user)
    pid = p["id"]
    url = f"/api/projects/{pid}/gates"
    assert client.put(f"{url}/settings", headers=eng, json={"approver_ids": [ids["lead"]]}).status_code == 403
    assert client.put(f"{url}/settings", headers=admin, json={"approver_ids": [ids["view"]]}).status_code == 422
    assert client.put(f"{url}/settings", headers=admin, json={"cost_target": -1}).status_code == 422
    st = ok(client.put(f"{url}/settings", headers=admin, json={"approver_ids": [ids["lead"]]}))
    assert [u["display_name"] for u in st["approvers"]] == ["Lead"] and st["template"]["name"] == gates.DEFAULT_TEMPLATE_NAME

    doc = upload(client, eng, "RSH320AB0001", "凸輪軸", "drawing_2d", project_id=pid)
    dl = ok(client.post(f"/api/projects/{pid}/deliverables", headers=eng,
                        json={"title": "凸輪軸", "milestone": "基本設計", "document_id": doc["id"]}), 201)

    g = ok(client.get(url, headers=viewer))
    s1 = stage(g, "dr1")
    assert s1["status"] == "open" and s1["light"] == "red" and not s1["can_decide"] and not s1["can_edit"]
    assert check(s1, "deliverables_done")["status"] == "ng" and check(s1, "deliverables_done")["items"][0]["note"] == "工作中"
    assert check(s1, "dr_held")["status"] == "ng" and "尚未建立" in check(s1, "dr_held")["detail"]
    assert check(s1, "dr_actions_closed")["status"] == "na"
    assert check(s1, "mech_runs_ok")["status"] == "na" and check(s1, "cost_within_target")["status"] == "na"
    assert check(s1, "fmea_exists")["status"] == "ng" and check(s1, "fmea_exists")["required"] is False
    assert "人工：主要外購件（馬達、軸承、滾齒凸輪／減速機）選型已確認" in s1["missing"]
    assert check(stage(g, "dr0"), "deliverables_done")["status"] == "na"  # 沒有「構想設計」的交付

    # 設計審查 DR1：開會、結論通過；有一項待辦
    r = ok(client.post("/api/design-reviews", headers=eng, json={"title": "RT250 DR1", "stage": "dr1", "project_id": pid,
                                                                 "held_on": "2026-12-10", "document_ids": [doc["id"]]}), 201)
    ok(client.post(f"/api/design-reviews/{r['id']}/status", headers=eng, json={"status": "held"}))
    ok(client.put(f"/api/design-reviews/{r['id']}", headers=eng, json={"conclusion": "pass"}))
    a = ok(client.post(f"/api/design-reviews/{r['id']}/actions", headers=eng,
                       json={"title": "凸輪軸軸承座加厚", "owner_id": ids["eng"], "due_date": "2026-12-01"}), 201)
    # 機構計算：配合要求範圍不符 → 不合格
    run = ok(client.post("/api/mech-calc/runs", headers=eng, json={
        "tool": "fit", "title": "凸輪軸軸承座", "inputs": {"size": 50, "hole": "H7", "shaft": "k6", "req_min": 5}, "document_id": doc["id"]}))
    assert not run["ok"]
    s1 = ok(client.get(f"{url}/dr1", headers=eng))
    assert check(s1, "dr_held")["status"] == "ok" and r["number"] in check(s1, "dr_held")["detail"]
    acts = check(s1, "dr_actions_closed")
    assert acts["status"] == "ng" and acts["items"][0]["label"].endswith("凸輪軸軸承座加厚") and "逾期" in acts["items"][0]["note"]
    mr = check(s1, "mech_runs_ok")
    assert mr["status"] == "ng" and mr["items"][0]["note"] == "判定不合格" and mr["items"][0]["link"] == f"/mech-calc/runs/{run['id']}"

    # 補齊：待辦結案、重新計算、交付豁免、人工項目
    ok(client.post(f"/api/dr-actions/{a['id']}/close", headers=eng, json={"resolution": "已改圖"}))
    ok(client.put(f"/api/mech-calc/runs/{run['id']}", headers=eng, json={
        "tool": "fit", "title": "凸輪軸軸承座", "inputs": {"size": 50, "hole": "H7", "shaft": "k6"}, "document_id": doc["id"]}))
    ok(client.put(f"/api/deliverables/{dl['id']}", headers=eng, json={"title": "凸輪軸", "milestone": "基本設計",
                                                                     "document_id": doc["id"], "waived": True}))
    manual = s1["manual"][0]["text"]
    assert client.put(f"{url}/dr1/manual", headers=viewer, json={"text": manual, "done": True}).status_code == 403
    assert client.put(f"{url}/dr1/manual", headers=eng, json={"text": "x", "done": True}).status_code == 404
    s1 = ok(client.put(f"{url}/dr1/manual", headers=eng, json={"text": manual, "done": True}))
    assert s1["manual"][0]["done"] and s1["manual"][0]["by"] == "Eng"
    assert s1["light"] == "yellow" and s1["missing"] == []  # 只剩 DFMEA（提醒）

    # 請求簽核 → 通知核准人
    s1 = ok(client.post(f"{url}/dr1/request", headers=eng, json={"note": "請於週五前簽核"}))
    assert s1["requested_by"]["display_name"] == "Eng"
    n = [x for x in notes(client, lead) if "請簽核閘門" in x["title"]]
    assert n and n[0]["link"] == f"/projects/{pid}?tab=gates&stage=dr1" and "週五" in n[0]["body"]
    dash = ok(client.get("/api/dashboard/me", headers=lead))
    assert dash["counts"]["gates_to_sign"] == 1 and dash["gates_to_sign"][0]["stage"] == "DR1 基本設計"
    assert ok(client.get("/api/gates/overview", headers=lead, params={"mine": True}))["rows"][0]["to_sign"] == 1
    assert ok(client.get("/api/gates/overview", headers=eng, params={"mine": True}))["rows"] == []

    # 簽核：權限與必填
    body = {"decision": "conditional", "comment": "DFMEA 於 DR2 前補齊"}
    assert client.post(f"{url}/dr1/decide", headers=eng, json=body).status_code == 403
    assert client.post(f"{url}/dr1/decide", headers=lead, json=body).status_code == 422
    assert client.post(f"{url}/dr1/decide", headers=lead, json={"decision": "failed"}).status_code == 422
    assert client.post(f"{url}/dr1/decide", headers=lead, json={"decision": "ok"}).status_code == 422
    due = (date.today() - timedelta(days=1)).isoformat()
    s1 = ok(client.post(f"{url}/dr1/decide", headers=lead, json={**body, "conditions": [
        {"text": "建立 DFMEA 並完成 AP=H 對策", "owner_id": ids["eng"], "due_date": due}, {"text": " "}]}))
    assert s1["status"] == "conditional" and s1["decided_by"]["display_name"] == "Lead" and s1["conditions_open"] == 1
    assert s1["conditions"][0]["overdue"] and s1["snapshot"]["light"] == "yellow"
    assert {c["type"]: c["status"] for c in s1["snapshot"]["checks"]}["fmea_exists"] == "ng"
    assert any("閘門有條件通過" in x["title"] for x in notes(client, eng))
    assert client.put(f"{url}/dr1/manual", headers=eng, json={"text": manual, "done": False}).status_code == 409
    assert client.post(f"{url}/dr1/decide", headers=lead, json={"decision": "passed"}).status_code == 409
    dash = ok(client.get("/api/dashboard/me", headers=eng))
    assert dash["counts"]["gate_conditions"] == 1 and dash["counts"]["gate_conditions_overdue"] == 1

    # 簽核後條件有變：重新出現不合格的計算
    ok(client.post(f"/api/design-reviews/{r['id']}/actions", headers=eng, json={"title": "補充鍵槽強度", "owner_id": ids["eng"]}), 201)
    s1 = ok(client.get(f"{url}/dr1", headers=eng))
    assert s1["status"] == "conditional" and s1["changed_since"] == ["設計審查待辦已結案"]

    # 提醒：逾期條件通知負責人與核准人；同一天不重複
    with SessionLocal() as db:
        assert gates.send_reminders(db)["gate_conditions_overdue"] == 1
        assert gates.send_reminders(db)["gate_conditions_overdue"] == 0
        db.commit()
    assert any("閘門附帶條件逾期" in x["title"] for x in notes(client, lead))

    # 條件完成：負責人可以，其他人不行
    assert client.put(f"{url}/dr1/conditions/0", headers=viewer, json={"done": True}).status_code == 403
    assert client.put(f"{url}/dr1/conditions/5", headers=eng, json={"done": True}).status_code == 404
    s1 = ok(client.put(f"{url}/dr1/conditions/0", headers=eng, json={"done": True}))
    assert s1["conditions_open"] == 0 and s1["conditions"][0]["done"]

    # 重開：要原因、保留歷史；豁免只有管理員
    assert client.post(f"{url}/dr1/reopen", headers=eng, json={"reason": "x"}).status_code == 403
    assert client.post(f"{url}/dr1/reopen", headers=lead, json={"reason": " "}).status_code == 422
    s1 = ok(client.post(f"{url}/dr1/reopen", headers=lead, json={"reason": "DFMEA 結果改變設計"}))
    assert s1["status"] == "open" and [h["action"] for h in s1["history"]] == ["decide", "reopen"]
    assert s1["history"][1]["previous"] == "conditional" and s1["conditions"] == []
    assert client.post(f"{url}/dr1/reopen", headers=lead, json={"reason": "x"}).status_code == 409
    s1 = ok(client.post(f"{url}/dr1/decide", headers=lead, json={"decision": "failed", "comment": "待辦未結"}))
    assert s1["status"] == "failed" and s1["comment"] == "待辦未結"
    assert client.post(f"{url}/dr0/waive", headers=lead, json={"reason": "x"}).status_code == 403
    assert client.post(f"{url}/dr0/waive", headers=admin, json={"reason": ""}).status_code == 422
    s0 = ok(client.post(f"{url}/dr0/waive", headers=admin, json={"reason": "沿用 RT200 構想，不另開 DR0"}))
    assert s0["status"] == "waived" and s0["comment"].startswith("沿用")
    assert client.get(f"{url}/dr9", headers=eng).status_code == 404

    # 總覽與匯出
    ov = ok(client.get("/api/gates/overview", headers=eng))
    row = ov["rows"][0]
    assert ov["stage_names"] == ["DR0 構想", "DR1 基本設計", "DR2 細部設計", "DR3 試作"]
    assert [c["status"] for c in row["cells"]] == ["waived", "failed", "open", "open"] and row["current"] == "DR1 基本設計"
    assert row["cells"][1]["light"] in ("red", "yellow") and row["cells"][0]["light"] is None
    x = client.get(f"{url}/dr1/export.xlsx", headers=eng)
    assert x.status_code == 200
    ws = load_workbook(io.BytesIO(x.content)).active
    vals = [c for row in ws.iter_rows(values_only=True) for c in row if c]
    assert "RT-250 RT250 四軸轉台：DR1 基本設計 閘門審查表" in vals and "不通過" in vals and "設計審查待辦已結案" in vals


def test_precheck_and_block(client, admin, make_user):
    eng, lead, viewer, ids, p = setup(client, admin, make_user)
    pid = p["id"]
    doc = upload(client, eng, "RSH320AB0002", "轉盤", "drawing_2d", project_id=pid)
    other = upload(client, eng, "RSH320AC0000", "治具", "drawing_2d")
    ok(client.post(f"/api/projects/{pid}/deliverables", headers=eng, json={"title": "轉盤", "milestone": "細部設計", "document_id": doc["id"]}),
       201)
    pc = ok(client.get("/api/gates/precheck", headers=eng, params={"document_ids": [doc["id"], other["id"]]}))
    assert pc["on_submit"] == "warn" and not pc["blocked"]
    assert [(i["stage"], i["status_label"], i["for_stage"]) for i in pc["items"]] == [
        ("DR0 構想", "未簽核", "DR2 細部設計"), ("DR1 基本設計", "未簽核", "DR2 細部設計")]
    assert pc["items"][0]["link"] == f"/projects/{pid}?tab=gates&stage=dr0"

    assert client.put("/api/gates/config", headers=eng, json={"on_submit": "block"}).status_code == 403
    assert client.put("/api/gates/config", headers=admin, json={"on_submit": "x"}).status_code == 422
    ok(client.put("/api/gates/config", headers=admin, json={"on_submit": "block", "remind_days": 3}))
    r = submit(client, eng, doc["id"])
    assert r.status_code == 422 and "DR0 構想" in r.json()["detail"] and "等 2 個閘門" in r.json()["detail"]
    for k in ("dr0", "dr1"):
        ok(client.post(f"/api/projects/{pid}/gates/{k}/waive", headers=admin, json={"reason": "小改款"}))
    assert ok(client.get("/api/gates/precheck", headers=eng, params={"document_ids": [doc["id"]]}))["items"] == []
    assert submit(client, eng, doc["id"]).status_code in (200, 201)

    # 有條件通過也算通過；off 時不檢查
    ok(client.post(f"/api/projects/{pid}/gates/dr1/reopen", headers=admin, json={"reason": "重審"}))
    assert ok(client.get("/api/gates/precheck", headers=eng, params={"document_ids": [doc["id"]]}))["blocked"]
    ok(client.put("/api/gates/config", headers=admin, json={"on_submit": "off", "remind_days": 3}))
    assert ok(client.get("/api/gates/precheck", headers=eng, params={"document_ids": [doc["id"]]}))["items"] == []


def test_other_checks(client, admin, make_user):
    eng, lead, viewer, ids, p = setup(client, admin, make_user)
    pid = p["id"]
    doc = upload(client, eng, "RSH320AB0004", "主軸", "drawing_2d", project_id=pid)
    ok(client.post(f"/api/projects/{pid}/deliverables", headers=eng, json={"title": "主軸", "milestone": "細部設計", "document_id": doc["id"]}),
       201)

    def ev(key, typ):
        with SessionLocal() as db:
            pr = db.get(Project, pid)
            t = gates.template_of(db, pr)
            _, s = gates._stage(t, key)
            return next(c for c in gates.run_checks(gates._Ctx(db, pr), s) if c["type"] == typ)

    # 需求
    assert ev("dr0", "requirements_approved")["status"] == "ng" and ev("dr2", "requirements_verified")["status"] == "na"
    rq = ok(client.post("/api/requirements", headers=eng, json={"project_id": pid, "code": "3.1", "title": "分度精度", "category": "性能",
                                                               "priority": "must", "criterion": "<=", "target": 15, "unit": "arcsec",
                                                               "owner_id": ids["eng"]}), 201)
    ok(client.post("/api/requirements", headers=eng, json={"project_id": pid, "code": "3.9", "title": "外觀", "priority": "nice",
                                                          "criterion": "text"}), 201)
    c = ev("dr0", "requirements_approved")
    assert c["status"] == "ng" and c["item_count"] == 1 and c["items"][0]["label"] == "3.1 分度精度"
    ok(client.post(f"/api/requirements/{rq['id']}/approve", headers=admin))
    assert ev("dr0", "requirements_approved")["status"] == "ok"
    c = ev("dr2", "requirements_verified")
    assert c["status"] == "ng" and c["items"][0]["note"].startswith("未驗證")

    # 計算書：沒有 → na
    assert ev("dr2", "calcs_approved")["status"] == "na"

    with SessionLocal() as db:
        uid = db.query(User).filter(User.username == "eng").one().id
        # DFMEA
        f = Fmea(number="FM-00001", document_id=doc["id"], title="主軸", created_by_id=uid)
        db.add(f)
        db.flush()
        row = FmeaRow(fmea_id=f.id, item="主軸", failure_mode="軸承過熱", severity=9, occurrence=5, detection=6, ap="H", action="",
                      action_status="open")
        db.add(row)
        # 試作
        b = PrototypeBuild(code="PT-01", name="樣機一", project_id=pid, created_by_id=uid)
        db.add(b)
        db.flush()
        db.add(PrototypeIssue(build_id=b.id, title="分度誤差 25 秒", severity="A", status="open", created_by_id=uid))
        db.add(PrototypeIssue(build_id=b.id, title="外蓋刮傷", severity="C", status="open", created_by_id=uid))
        # 成本
        db.add(CostEstimate(number="CE-00001", title="RT250 估算", project_id=pid, status="approved", created_by_id=uid,
                            totals={"direct_parts": {"material": 900, "machining": 300}}))
        db.commit()
    assert ev("dr1", "fmea_exists")["status"] == "ok"
    c = ev("dr2", "fmea_high_closed")
    assert c["status"] == "ng" and c["items"][0]["note"] == "高優先項目沒有對策" and "軸承過熱" in c["items"][0]["label"]
    with SessionLocal() as db:
        r = db.query(FmeaRow).one()
        r.action, r.action_status = "改用油氣潤滑", "done"
        db.commit()
    assert ev("dr2", "fmea_high_closed")["status"] == "ok"

    c = ev("dr3", "proto_issues_closed")
    assert c["status"] == "ng" and c["item_count"] == 1 and c["items"][0]["note"] == "A，待處理"

    assert ev("dr1", "cost_within_target")["status"] == "na"
    ok(client.put(f"/api/projects/{pid}/gates/settings", headers=admin, json={"cost_target": 1000}))
    c = ev("dr1", "cost_within_target")
    assert c["status"] == "ng" and "總成本 1,200" in c["detail"] and "超出 200" in c["detail"]
    ok(client.put(f"/api/projects/{pid}/gates/settings", headers=admin, json={"cost_target": 1500}))
    assert ev("dr1", "cost_within_target")["status"] == "ok"
    st = ok(client.get(f"/api/projects/{pid}/gates", headers=eng))["setting"]
    assert st["cost_target"] == 1500 and st["approvers"] == []  # 只改目標成本，核准人不動

    # 圖面標註
    assert ev("dr2", "annotation_clean")["status"] in ("na", "ok")
    with SessionLocal() as db:
        d = db.get(Document, doc["id"])
        ac = db.query(AnnotationCheck).filter(AnnotationCheck.version_id == d.latest_version.id).one_or_none()
        if ac is None:
            ac = AnnotationCheck(document_id=d.id, version_id=d.latest_version.id)
            db.add(ac)
        ac.status, ac.findings = "error", [{"level": "error"}, {"level": "warning"}]
        db.commit()
    c = ev("dr2", "annotation_clean")
    assert c["status"] == "ng" and c["items"][0]["note"] == "1 項錯誤"

    # 沒有核准人時由管理員簽，通知送管理員
    ok(client.post(f"/api/projects/{pid}/gates/dr2/request", headers=eng))
    assert any("請簽核閘門" in x["title"] for x in notes(client, admin))
    assert client.post(f"/api/projects/{pid}/gates/dr2/decide", headers=lead, json={"decision": "passed"}).status_code == 403
    s2 = ok(client.post(f"/api/projects/{pid}/gates/dr2/decide", headers=admin, json={"decision": "passed"}))
    assert s2["status"] == "passed" and s2["snapshot"]["light"] == "red"


def test_migration_downgrade(client, admin):
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0048")
    assert "gate_templates" not in inspect(engine).get_table_names()
    command.upgrade(cfg, "head")
    assert {"gate_templates", "project_gate_settings", "project_gates"} <= set(inspect(engine).get_table_names())
    ts = ok(client.get("/api/gates/templates", headers=admin))
    assert len(ts) == 1 and ts[0]["stages"] == gates.DEFAULT_STAGES

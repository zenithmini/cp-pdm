"""P14：首頁儀表板與管理報表。"""

import io
from datetime import date, datetime, timedelta, timezone

from p3_helpers import make_group, make_template, submit, upload

from app.db import SessionLocal
from app.models import ChangeNotice, Document, ECNStatus, ReviewRequest
from app.services import reports
from app.services.workflow import today

NOW = datetime.now(timezone.utc)


def decide(client, headers, review_id, decision="approve", comment="ok", **extra):
    r = client.post(f"/api/reviews/{review_id}/decide", headers=headers, json={"decision": decision, "comment": comment, **extra})
    assert r.status_code == 200, r.text
    return r.json()


def project(client, admin, code, template_id=None):
    r = client.post("/api/projects", headers=admin, json={"code": code, "name": f"專案{code}", "workflow_template_id": template_id})
    assert r.status_code == 201, r.text
    return r.json()


def setup_two_steps(client, admin, make_user):
    u = {n: make_user(n) for n in ["eng", "aa", "bb", "deputy"]}
    ga = make_group(client, admin, "設計組", ["aa"])
    gb = make_group(client, admin, "主管組", ["bb"])
    t = make_template(client, admin, "兩關", [{"name": "設計審查", "group_id": ga["id"]}, {"name": "主管核准", "group_id": gb["id"]}], is_default=True)
    return u, t


def summary(client, headers, **params):
    r = client.get("/api/reports/summary", headers=headers, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def shift_review(review_id, created, decisions: list[datetime], closed=None):
    """把審核單的時間改成指定值（依簽核先後順序）。"""
    with SessionLocal() as db:
        r = db.get(ReviewRequest, review_id)
        r.created_at = created
        ds = sorted((d for s in r.steps for d in s.decisions), key=lambda d: d.id)
        for d, t in zip(ds, decisions, strict=True):
            d.decided_at = t
        if closed:
            r.closed_at = closed
        db.commit()


# ---------------------------------------------------------------- 首頁


def test_dashboard_is_personal(client, admin, make_user):
    u, _ = setup_two_steps(client, admin, make_user)
    d1 = upload(client, u["eng"], "RSH320AB0000")
    d2 = upload(client, u["eng"], "RSH320AC0000")
    rv = submit(client, u["eng"], d1["id"]).json()
    assert client.post(f"/api/documents/{d2['id']}/checkout", headers=u["eng"]).status_code == 200
    r = client.post("/api/changes/ecr", headers=u["eng"], json={"title": "開孔修正", "priority": "high", "document_ids": [d2["id"]]})
    assert r.status_code == 201, r.text
    # aa 請 deputy 代理
    me = client.get("/api/auth/me", headers=u["deputy"]).json()
    r = client.post(
        "/api/delegations", headers=u["aa"], json={"delegate_id": me["id"], "starts_on": str(today()), "ends_on": str(today() + timedelta(days=2))}
    )
    assert r.status_code == 201, r.text

    eng = client.get("/api/dashboard/me", headers=u["eng"]).json()
    assert eng["counts"] == {
        "pending": 0, "returned": 0, "checkouts": 1, "ecrs": 1, "ecns": 0, "unread": eng["counts"]["unread"],
        "deliverables": 0, "tasks": 0, "tasks_overdue": 0, "overtime_to_approve": 0, "weekly_to_finalize": 0, "deliverables_overdue": 0, "transmittals": 0, "transmittals_overdue": 0, "numbers_expiring": 0, "field_reports": 0, "periodic_review": 0, "submittals": 0, "submittals_overdue": 0, "paper_recall": 0, "paper_loans": 0, "dr_actions": 0, "dr_actions_overdue": 0,
        "gates_to_sign": 0, "gate_conditions": 0, "gate_conditions_overdue": 0, "go_live": 0, "feedback": 0, "feedback_replies": 0,
        "maintenance_due": 0, "import_plans_due": 0, "signoff_pending": 0, "assembly_open": 0, "ship_packages_pending": 0,
        "service_assigned": 0, "warranty_expiring": 0,
        "quality_mine": 0, "quality_actions": 0, "quality_to_approve": 0, "quality_vendor_replied": 0,
        "gauges_due": 0, "gauges_borrowed": 0, "fixtures_review": 0, "spc_alarms": 0, "control_plans_review": 0, "machine_params_deviation": 0,
        "training_left": 0, "training_confirm": 0, "training_sign": 0, "inquiry_eval": 0, "inquiry_overdue": 0,
        "requests_to_dispatch": 0, "requests_to_confirm": 0, "requests_need_info": 0, "orders_to_check": 0, "orders_wrong": 0, "orders_at_risk": 0,
    }
    assert eng["checkouts"][0]["number"] == "RSH320AC0000" and eng["checkouts"][0]["days"] == 0
    assert eng["ecrs"][0]["priority"] == "high"

    aa = client.get("/api/dashboard/me", headers=u["aa"]).json()
    assert aa["counts"]["pending"] == 1 and aa["pending"][0]["id"] == rv["id"] and aa["pending"][0]["acting_for"] == []
    assert aa["delegations"][0]["role"] == "owner" and aa["counts"]["unread"] >= 1
    dep = client.get("/api/dashboard/me", headers=u["deputy"]).json()
    assert dep["pending"][0]["acting_for"] == ["Aa"] and dep["delegations"][0]["role"] == "delegate"
    assert client.get("/api/dashboard/me", headers=u["bb"]).json()["counts"]["pending"] == 0

    # 退回送審人修改 → 出現在送審人的首頁
    decide(client, u["aa"], rv["id"], "return_submitter", "請補標題欄")
    eng = client.get("/api/dashboard/me", headers=u["eng"]).json()
    assert eng["counts"]["returned"] == 1 and eng["returned"][0]["step"] == "設計審查"

    # 最近發行
    client.post(f"/api/reviews/{rv['id']}/cancel", headers=u["eng"])
    assert client.post(f"/api/documents/{d1['id']}/release", headers=admin).status_code == 200
    rel = client.get("/api/dashboard/me", headers=u["bb"]).json()["released"]
    assert [x["number"] for x in rel] == ["RSH320AB0000"]


# ---------------------------------------------------------------- 專案進度


def test_project_progress(client, admin, make_user):
    p1 = project(client, admin, "P1")
    project(client, admin, "P2")
    a = upload(client, admin, "RSH320AA0000", project_id=p1["id"])
    b = upload(client, admin, "RSH320AB0000", project_id=p1["id"])
    upload(client, admin, "RSH320AC0000", project_id=p1["id"])
    upload(client, admin, "RSH320AD0000")
    assert client.post(f"/api/documents/{a['id']}/release", headers=admin).status_code == 200
    assert client.post(f"/api/documents/{b['id']}/obsolete", headers=admin).status_code == 200

    rows = summary(client, admin)["projects"]
    assert [r["code"] for r in rows] == ["P1", "P2", ""]
    p = rows[0]
    assert p["total"] == 3 and p["states"] == {"in_work": 1, "in_review": 0, "released": 1, "obsolete": 1}
    assert p["release_ratio"] == 0.5  # 作廢不算分母
    assert [x["number"] for x in p["unreleased"]] == ["RSH320AC0000"]
    assert p["types"]["drawing_2d"]["released"] == 1
    assert rows[1]["total"] == 0 and rows[1]["release_ratio"] is None
    assert rows[2]["name"] == "未指定專案" and rows[2]["total"] == 1

    only = summary(client, admin, project_id=p1["id"])["projects"]
    assert [r["code"] for r in only] == ["P1"]
    assert [r["name"] for r in summary(client, admin, project_id=0)["projects"]] == ["未指定專案"]


# ---------------------------------------------------------------- 審核耗時與卡關


def test_review_timings_and_stuck(client, admin, make_user):
    u, _ = setup_two_steps(client, admin, make_user)
    p1 = project(client, admin, "P1")
    d1 = upload(client, u["eng"], "RSH320AB0000", project_id=p1["id"])
    d2 = upload(client, u["eng"], "RSH320AC0000", project_id=p1["id"])
    r1 = submit(client, u["eng"], d1["id"]).json()
    decide(client, u["aa"], r1["id"])
    decide(client, u["bb"], r1["id"])
    t0 = NOW - timedelta(days=10)
    shift_review(r1["id"], t0, [t0 + timedelta(days=2), t0 + timedelta(days=5)], closed=t0 + timedelta(days=5))

    r2 = submit(client, u["eng"], d2["id"]).json()
    decide(client, u["aa"], r2["id"])
    shift_review(r2["id"], NOW - timedelta(days=6), [NOW - timedelta(days=5)])

    rv = summary(client, admin)["reviews"]
    assert rv["total"] == 2 and rv["status"]["approved"] == 1 and rv["status"]["in_progress"] == 1
    assert rv["approval_rate"] == 1.0
    assert rv["duration"] == {"count": 1, "avg_days": 5.0, "median_days": 5.0, "max_days": 5.0}
    steps = {s["step"]: s for s in rv["steps"]}
    assert steps["設計審查"]["count"] == 2 and steps["設計審查"]["avg_days"] == 1.5  # 2 天與 1 天
    assert steps["主管核准"] == {"step": "主管核准", "count": 1, "avg_days": 3.0, "max_days": 3.0}
    assert [(s["number"], s["step"], s["groups"]) for s in rv["stuck"]] == [(r2["number"], "主管核准", ["主管組"])]
    assert rv["stuck"][0]["waiting_days"] == 5.0
    assert summary(client, admin, stuck_days=6)["reviews"]["stuck"] == []

    # 期間與專案篩選
    p2 = project(client, admin, "P2")
    assert summary(client, admin, project_id=p2["id"])["reviews"]["total"] == 0
    s = summary(client, admin, start=str((NOW - timedelta(days=8)).date()), end=str(today()))["reviews"]
    assert s["total"] == 1 and s["duration"]["count"] == 0


def test_returned_rounds_counted(client, admin, make_user):
    u, _ = setup_two_steps(client, admin, make_user)
    d = upload(client, u["eng"], "RSH320AB0000")
    rv = submit(client, u["eng"], d["id"]).json()
    decide(client, u["aa"], rv["id"])
    decide(client, u["bb"], rv["id"], "return_step", "重看", return_to=0)
    decide(client, u["aa"], rv["id"])
    decide(client, u["bb"], rv["id"])
    t0 = NOW - timedelta(days=20)
    ts = [t0 + timedelta(days=1), t0 + timedelta(days=3), t0 + timedelta(days=7), t0 + timedelta(days=8)]
    shift_review(rv["id"], t0, ts, closed=ts[-1])
    with SessionLocal() as db:
        r = db.get(ReviewRequest, rv["id"])
        timings = reports.step_timings(r)
    got = [(t["step"], t["round"], round(t["days"], 1)) for t in timings]
    assert got == [("設計審查", 1, 1.0), ("主管核准", 1, 2.0), ("設計審查", 2, 4.0), ("主管核准", 2, 1.0)]


# ---------------------------------------------------------------- ECR／ECN


def test_change_stats(client, admin, make_user):
    eng = make_user("eng")
    d = upload(client, eng, "RSH320AB0000")
    for prio in ("high", "urgent", "high"):
        r = client.post("/api/changes/ecr", headers=eng, json={"title": f"變更 {prio}", "priority": prio, "document_ids": [d["id"]]})
        assert r.status_code == 201
    r = client.post("/api/changes/ecn", headers=admin, json={"title": "直接變更", "document_ids": [d["id"]]})
    assert r.status_code == 201, r.text
    ecn = r.json()
    r2 = client.post("/api/changes/ecn", headers=admin, json={"title": "另一張", "document_ids": [d["id"]]})
    with SessionLocal() as db:
        n = db.get(ChangeNotice, ecn["id"])
        n.created_at = NOW - timedelta(days=6)
        n.closed_at = NOW - timedelta(days=2)
        n.status = ECNStatus.closed
        db.commit()
    ch = summary(client, admin)["changes"]
    assert ch["ecr_total"] == 3 and ch["ecr_matrix"]["draft"] == {"urgent": 1, "high": 2, "normal": 0, "low": 0}
    assert ch["ecn_closed"] == 1 and ch["ecn_avg_close_days"] == 4.0
    assert len(ch["open_ecrs"]) == 3 and ch["open_ecrs"][0]["raised_by"] == "Eng"
    assert [n["id"] for n in ch["open_ecns"]] == ([r2.json()["id"]] if r2.status_code == 201 else [])


# ---------------------------------------------------------------- 每月趨勢


def test_monthly_trend_local_timezone(client, admin):
    a = upload(client, admin, "RSH320AA0000")
    b = upload(client, admin, "RSH320AB0000")
    with SessionLocal() as db:
        # UTC 1/31 17:00 = 台北 2/1 01:00，算 2 月；UTC 1/31 15:00 = 台北 1/31 23:00，算 1 月
        db.get(Document, a["id"]).created_at = datetime(2026, 1, 31, 17, 0, tzinfo=timezone.utc)
        db.get(Document, b["id"]).created_at = datetime(2026, 1, 31, 15, 0, tzinfo=timezone.utc)
        db.commit()
    tr = summary(client, admin, start="2025-12-01", end="2026-03-31")["trend"]
    assert tr["months"] == ["2025-12", "2026-01", "2026-02", "2026-03"]
    assert tr["series"]["documents"] == [0, 1, 1, 0]
    assert tr["series"]["ecns"] == [0, 0, 0, 0]
    # 本月：發行與送審
    assert client.post(f"/api/documents/{a['id']}/release", headers=admin).status_code == 200
    now = summary(client, admin)["trend"]
    assert len(now["months"]) == 6 and now["series"]["releases"][-1] == 1
    assert client.get("/api/reports/summary", headers=admin, params={"start": "2026-02-01", "end": "2026-01-01"}).status_code == 422


def test_default_range_is_six_months():
    start, end = reports.default_range()
    assert start.day == 1 and len(reports.months(start, end)) == 6 and end == today()
    assert reports.months(date(2026, 11, 15), date(2027, 1, 2)) == ["2026-11", "2026-12", "2027-01"]


# ---------------------------------------------------------------- 匯出


def test_export_for_viewer(client, admin, make_user):
    from openpyxl import load_workbook

    view = make_user("view", role="viewer")
    p1 = project(client, admin, "P1")
    upload(client, admin, "RSH320AA0000", project_id=p1["id"])
    r = client.get("/api/reports/export.xlsx", headers=view, params={"project_id": p1["id"]})
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["專案進度", "未發行文件", "審核", "卡關清單", "ECR_ECN", "交付逾期", "每月趨勢", "現場回報統計", "現場回報明細"]
    assert "P1 專案P1" in wb["專案進度"]["A1"].value
    assert wb["專案進度"]["A3"].value == "P1" and wb["未發行文件"]["C3"].value == "RSH320AA0000"
    logs = client.get("/api/audit", headers=admin, params={"action": "report_export"}).json()
    assert logs["total"] == 1
    assert client.get("/api/reports/summary", headers=view).status_code == 200
    assert client.get("/api/reports/summary").status_code == 401

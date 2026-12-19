# ruff: noqa: E501
"""P70：帳號權限檢查（權限總覽、異常檢查、流程試算、離職交接）。"""

import io
from datetime import date, datetime, timedelta, timezone

from openpyxl import load_workbook

from p3_helpers import make_group, make_template, submit, upload, user_id
from tests.test_calcs import ok
from tests.test_go_live import item


def codes(client, admin):
    return {c["code"] for c in ok(client.get("/api/access-review/checks", headers=admin))["items"]}


def uid(client, admin, name):
    return user_id(client, admin, name)


def patch_user(client, admin, name, **data):
    ok(client.patch(f"/api/users/{uid(client, admin, name)}", headers=admin, json=data))


def test_permissions(client, admin, make_user):
    eng = make_user("eng")
    for method, url in [("get", "/api/access-review/overview"), ("get", "/api/access-review/overview.xlsx"), ("get", "/api/access-review/checks"),
                        ("post", "/api/access-review/checks/record"), ("get", "/api/access-review/handover/1")]:
        ok(getattr(client, method)(url, headers=eng), 403)
    ok(client.post("/api/access-review/simulate", headers=eng, json={"submitter_id": 1}), 403)
    ok(client.post("/api/access-review/handover/1", headers=eng, json={"successor_id": 1}), 403)


def test_overview_and_xlsx(client, admin, make_user):
    make_user("aa")
    make_user("bb")
    patch_user(client, admin, "aa", department="機構一課", email="aa@example.com")
    patch_user(client, admin, "bb", department="電控課")
    g = make_group(client, admin, "設計主管", ["aa", "bb"])
    make_template(client, admin, "主管流程", [{"name": "主管審核", "groups": [{"group_id": g["id"], "mode": "all"}]}])
    me = uid(client, admin, "bb")
    from app.services.workflow import today as wtoday

    ok(client.post("/api/delegations", headers=admin, json={"user_id": uid(client, admin, "aa"), "delegate_id": me, "starts_on": str(wtoday()), "ends_on": str(wtoday() + timedelta(days=3))}), 201)

    ov = ok(client.get("/api/access-review/overview", headers=admin))
    rows = {r["username"]: r for r in ov["rows"]}
    assert rows["aa"]["groups"] == ["設計主管"] and rows["aa"]["department"] == "機構一課"
    assert "主管流程／主管審核（設計主管，全部）" in rows["aa"]["steps"]
    assert any("由 Bb 代理" in d for d in rows["aa"]["delegations"]) and any("代理 Aa" in d for d in rows["bb"]["delegations"])
    assert rows["aa"]["last_login"] is not None  # make_user 登入過，login 稽核紀錄
    assert rows["admin"]["last_login"] is not None
    assert {"機構一課", "電控課"} <= set(ov["departments"])
    assert any(f["code"] == "missing_email" for f in rows["bb"]["flags"])
    assert not any(f["code"] == "missing_email" for f in rows["aa"]["flags"])
    only = ok(client.get("/api/access-review/overview", headers=admin, params={"department": "電控課"}))["rows"]
    assert [r["username"] for r in only] == ["bb"]
    assert [r["username"] for r in ok(client.get("/api/access-review/overview", headers=admin, params={"role": "admin"}))["rows"]] == ["admin"]

    r = client.get("/api/access-review/overview.xlsx", headers=admin)
    assert r.status_code == 200 and r.content[:2] == b"PK"
    wb = load_workbook(io.BytesIO(r.content))
    assert {"機構一課", "電控課", "未填部門", "審核關卡"} <= set(wb.sheetnames)
    ws = wb["機構一課"]
    vals = [c.value for row in ws.iter_rows() for c in row if c.value]
    assert "aa" in vals and "部門主管確認：" in vals and "bb" not in vals
    steps = [[c.value for c in row] for row in wb["審核關卡"].iter_rows(min_row=2)]
    assert any(s[0] == "主管流程" and s[4] == "設計主管" and s[5] == "全部" and "Aa" in s[6] for s in steps)


def test_checks_and_record(client, admin, make_user):
    make_user("aa")
    make_user("bb")
    # 流程用到沒有成員的群組 → 錯誤；預設「審核人員」只有 admin → 單人關卡
    empty = make_group(client, admin, "品保", [])
    make_template(client, admin, "品保流程", [{"name": "品保", "groups": [{"group_id": empty["id"]}]}])
    assert {"empty_group", "single_approver", "no_admin", "missing_email", "missing_department"} <= codes(client, admin)
    ok(client.post("/api/go-live/defaults", headers=admin))
    r = ok(client.post("/api/access-review/checks/record", headers=admin))
    assert r["status"] == "fail" and r["recorded"] and r["errors"] >= 1
    acc = item(ok(client.get("/api/go-live", headers=admin)), "rollout.accounts")
    assert acc["latest"]["status"] == "fail" and acc["latest"]["source"] == "accounts" and "審核群組沒有可簽人" in acc["latest"]["note"]

    # 補上成員：一位 → 單人關卡警告；停用 bb 後他仍在群組 → 警告
    ok(client.put(f"/api/groups/{empty['id']}", headers=admin, json={"name": "品保", "member_ids": [uid(client, admin, "aa"), uid(client, admin, "bb")]}))
    patch_user(client, admin, "bb", is_active=False)
    c = codes(client, admin)
    assert "empty_group" not in c and {"single_approver", "inactive_in_group"} <= c

    # 管理員過多
    for n in ("ad1", "ad2", "ad3"):
        make_user(n, role="admin")
    c = codes(client, admin)
    assert "too_many_admins" in c and "no_admin" not in c

    # 從未登入、太久沒登入、待核准過久
    from app.db import SessionLocal
    from app.models import AuditLog, User

    with SessionLocal() as db:
        old = datetime.now(timezone.utc) - timedelta(days=30)
        db.add(User(username="ghost", display_name="Ghost", password_hash="x", created_at=old))
        db.add(User(username="wait", display_name="Wait", password_hash="x", created_at=old, pending_approval=True, is_active=False))
        aa = db.query(User).filter_by(username="aa").one()
        for log in db.query(AuditLog).filter_by(user_id=aa.id, action="login"):
            log.created_at = datetime.now(timezone.utc) - timedelta(days=120)
        db.commit()
    items = {c["code"]: c for c in ok(client.get("/api/access-review/checks", headers=admin))["items"]}
    assert [u["username"] for u in items["never_login"]["users"]] == ["ghost"]
    assert [u["username"] for u in items["stale_login"]["users"]] == ["aa"]
    assert [u["username"] for u in items["pending_approval"]["users"]] == ["wait"]
    # 錯誤排在最前面；沒有錯誤時寫入上線驗收為通過
    r = ok(client.post("/api/access-review/checks/record", headers=admin))
    assert r["status"] == "pass" and r["errors"] == 0
    acc = item(ok(client.get("/api/go-live", headers=admin)), "rollout.accounts")
    assert acc["latest"]["status"] == "pass" and acc["results"] == 2


def test_delegation_with_disabled_user_and_no_default(client, admin, make_user):
    make_user("aa")
    make_user("bb")
    from app.services.workflow import today

    ok(client.post("/api/delegations", headers=admin, json={"user_id": uid(client, admin, "aa"), "delegate_id": uid(client, admin, "bb"), "starts_on": str(today()), "ends_on": str(today() + timedelta(days=5))}), 201)
    patch_user(client, admin, "bb", is_active=False)
    assert "inactive_delegation" in codes(client, admin)
    from app.db import SessionLocal
    from app.models import WorkflowTemplate

    with SessionLocal() as db:
        for t in db.query(WorkflowTemplate):
            t.is_default = False
        db.commit()
    assert "no_default_template" in codes(client, admin)


def _sim(client, admin, **body):
    return ok(client.post("/api/access-review/simulate", headers=admin, json=body))


def test_simulate_matches_real_submit(client, admin, make_user):
    u = {n: make_user(n) for n in ["eng", "lead", "lead2", "qa", "ecr", "sub"]}
    lead = make_group(client, admin, "主管", ["lead", "lead2", "eng"])
    qa = make_group(client, admin, "品保", ["qa"])
    ecr = make_group(client, admin, "變更委員", ["ecr"])
    t = make_template(client, admin, "條件流程", [
        {"name": "主管", "groups": [{"group_id": lead["id"]}]},
        {"name": "品保（圖面）", "groups": [{"group_id": qa["id"], "mode": "all"}], "condition": {"doc_types": ["drawing_2d"]}},
        {"name": "變更委員會", "groups": [{"group_id": ecr["id"]}], "condition": {"kinds": ["ecr"]}},
        {"name": "外包", "groups": [{"group_id": qa["id"]}], "condition": {"attrs_filled": ["外包廠商"]}},
    ])
    p = ok(client.post("/api/projects", headers=admin, json={"code": "P-SIM", "name": "試算", "workflow_template_id": t["id"]}), 201)
    from app.services.workflow import today

    ok(client.post("/api/delegations", headers=admin, json={"user_id": uid(client, admin, "lead"), "delegate_id": uid(client, admin, "sub"), "starts_on": str(today()), "ends_on": str(today() + timedelta(days=2))}), 201)

    from app.db import SessionLocal
    from app.models import ReviewRequest

    with SessionLocal() as db:
        before = db.query(ReviewRequest).count()
    s = _sim(client, admin, kind="release", doc_type="drawing_2d", project_id=p["id"], submitter_id=uid(client, admin, "eng"))
    assert s["template"]["name"] == "條件流程" and s["template"]["from_project"] and not s["blocked"]
    applied = [x["name"] for x in s["steps"] if x["applies"]]
    assert applied == ["主管", "品保（圖面）"]
    skipped = {x["name"]: x["reason"] for x in s["steps"] if not x["applies"]}
    assert "工程變更" in skipped["變更委員會"] and "外包廠商" in skipped["外包"]
    g = s["steps"][0]["groups"][0]
    assert [a["name"] for a in g["approvers"]] == ["Lead", "Lead2"] and g["excluded_submitter"]  # 送審人 eng 被排除
    assert g["approvers"][0]["delegates"] == ["Sub"]
    with SessionLocal() as db:
        assert db.query(ReviewRequest).count() == before  # 試算不寫資料

    # 與實際送審的關卡一致
    d = upload(client, u["eng"], "RSH320AB0000", project_id=p["id"])
    rv = ok(submit(client, u["eng"], d["id"]), 201)
    assert [x["name"] for x in rv["steps"]] == applied

    # 屬性有填 → 外包關卡出現；ECR → 變更委員會
    s2 = _sim(client, admin, kind="ecr", doc_type="model_3d", project_id=p["id"], submitter_id=uid(client, admin, "eng"), attributes={"外包廠商": "大成"})
    assert [x["name"] for x in s2["steps"] if x["applies"]] == ["主管", "變更委員會", "外包"]

    # 送審人是品保唯一成員 → 會被擋下
    s3 = _sim(client, admin, kind="release", doc_type="drawing_2d", project_id=p["id"], submitter_id=uid(client, admin, "qa"))
    assert s3["blocked"] and s3["steps"][1]["groups"][0]["blocked"] and "擋下" in s3["error"]

    # 沒指定專案 → 預設流程
    s4 = _sim(client, admin, kind="release", submitter_id=uid(client, admin, "eng"))
    assert s4["template"]["is_default"] and not s4["template"]["from_project"]
    ok(client.post("/api/access-review/simulate", headers=admin, json={"kind": "xx", "submitter_id": 1}), 422)


def test_handover(client, admin, make_user):
    from app.db import SessionLocal
    from app.models import (CheckOut, Delegation, DesignReviewAction, DesignReview, Feedback, GoLiveItem, Group, NumberReservation,
                            NumberStatus, Notification, Project, User)

    leaver_h = make_user("leaver")
    make_user("succ")
    make_user("boss")
    lv, sc, boss = (uid(client, admin, n) for n in ("leaver", "succ", "boss"))
    g = make_group(client, admin, "機構組", ["leaver", "boss"])
    d = upload(client, leaver_h, "RSH320AB0000")
    ok(client.post(f"/api/documents/{d['id']}/checkout", headers=leaver_h))
    from app.services.workflow import today

    ok(client.post("/api/delegations", headers=admin, json={"user_id": boss, "delegate_id": lv, "starts_on": str(today()), "ends_on": str(today() + timedelta(days=5))}), 201)
    with SessionLocal() as db:
        db.add(NumberReservation(number="RSH320AB0100", title="側蓋", reserved_by_id=lv))
        db.add(NumberReservation(number="RSH320AB0200", reserved_by_id=lv, status=NumberStatus.used))
        p = db.query(Project).first() or Project(code="P-H", name="交接")
        db.add(p)
        db.flush()
        dr = DesignReview(project_id=p.id, title="細部設計審查", created_by_id=boss)
        db.add(dr)
        db.flush()
        db.add(DesignReviewAction(review_id=dr.id, title="改軸承座", owner_id=lv))
        db.add(DesignReviewAction(review_id=dr.id, title="已結", owner_id=lv, status="closed"))
        db.add(Feedback(number="FB-00001", title="按鈕太小", assignee_id=lv, status="accepted"))
        db.add(GoLiveItem(code="x.test", title="測試項", assignee_id=lv))
        db.commit()

    h = ok(client.get(f"/api/access-review/handover/{lv}", headers=admin))
    tr = {c["key"]: c for c in h["transferable"]}
    assert [i["title"] for i in tr["numbers"]["items"]] == ["RSH320AB0100 側蓋"]
    assert [i["title"] for i in tr["design_review_actions"]["items"]] == ["改軸承座"]
    assert len(tr["feedback"]["items"]) == 1 and len(tr["go_live_items"]["items"]) == 1 and len(tr["delegate_of"]["items"]) == 1
    man = {c["key"]: c for c in h["manual"]}
    assert man["checkouts"]["items"][0]["link"] == f"/documents/{d['id']}"
    assert [x["name"] for x in h["groups"]] == ["機構組"]

    body = {"successor_id": sc, "categories": ["numbers", "design_review_actions", "feedback", "go_live_items", "delegate_of"],
            "replace_in_groups": True, "delegate_reviews": True, "disable": True}
    ok(client.post(f"/api/access-review/handover/{lv}", headers=admin, json={**body, "successor_id": lv}), 400)
    ok(client.post(f"/api/access-review/handover/{lv}", headers=admin, json={**body, "categories": ["nope"]}), 422)
    patch_user(client, admin, "boss", is_active=False)
    ok(client.post(f"/api/access-review/handover/{lv}", headers=admin, json={**body, "successor_id": boss}), 400)  # 停用的接手人
    patch_user(client, admin, "boss", is_active=True)

    r = ok(client.post(f"/api/access-review/handover/{lv}", headers=admin, json=body))
    assert r["moved"] == {"numbers": 1, "design_review_actions": 1, "feedback": 1, "go_live_items": 1, "delegate_of": 1}
    assert r["groups"] == ["機構組"] and r["delegated"] and r["disabled"]
    with SessionLocal() as db:
        assert db.query(NumberReservation).filter_by(number="RSH320AB0100").one().reserved_by_id == sc
        assert db.query(NumberReservation).filter_by(number="RSH320AB0200").one().reserved_by_id == lv  # 已使用的不動
        assert {a.title: a.owner_id for a in db.query(DesignReviewAction)} == {"改軸承座": sc, "已結": lv}
        assert db.query(Feedback).one().assignee_id == sc and db.query(GoLiveItem).filter_by(code="x.test").one().assignee_id == sc
        assert sorted(m.username for m in db.get(Group, g["id"]).members) == ["boss", "succ"]
        dels = db.query(Delegation).all()
        assert {(x.user_id, x.delegate_id) for x in dels} == {(boss, sc), (lv, sc)}
        assert next(x for x in dels if x.user_id == lv).ends_on > date.today() + timedelta(days=3000)
        u = db.get(User, lv)
        assert not u.is_active and u.admin_disabled
        assert db.query(CheckOut).filter_by(user_id=lv).count() == 1  # 簽出不自動移轉
        n = db.query(Notification).filter_by(user_id=sc).order_by(Notification.id.desc()).first()
        assert "Leaver" in n.title and "5 項" in n.title
    logs = ok(client.get("/api/audit", headers=admin, params={"action": "user_handover"}))
    assert logs
    assert ok(client.get(f"/api/access-review/handover/{lv}", headers=admin))["user"]["status"] == "disabled"

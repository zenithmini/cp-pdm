"""P105 工作派工：派工權限、圖面連動、前置與順延、進度、總覽、範本、提醒、交接。"""

from datetime import date, datetime, timedelta, timezone

import pytest

from app.db import SessionLocal
from app.models import Document, DocumentVersion, Notification, ReviewRequest, User, WorkTask
from app.services import deliverables, permissions, work_tasks
from app.services.workcal import WEEKDAYS
from tests.p3_helpers import upload

pytestmark = pytest.mark.job_permissions
TODAY = date(2026, 12, 9)  # 星期三


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch):
    monkeypatch.setattr(deliverables, "today", lambda: TODAY)


def ok(r, code=200):
    assert r.status_code == code, r.text
    return r.json() if r.content else None


@pytest.fixture
def team(client, admin, make_user):
    """主管、兩位工程師、只有可看的工程師、業務（看不到專案）、唯讀主管。"""
    names = {"mgr": "engineer", "eng": "engineer", "eng2": "engineer", "look": "engineer", "out": "engineer", "boss": "viewer"}
    h = {n: make_user(n, role=r) for n, r in names.items()}
    ids = {n: ok(client.get("/api/auth/me", headers=x))["id"] for n, x in h.items()}
    rd = {"documents": "edit", "release": "edit", "timesheet": "edit"}
    for name, perms, who in [("主管", {**rd, "projects": "manage"}, ["mgr", "boss"]), ("工程師", {**rd, "projects": "edit"}, ["eng", "eng2"]),
                             ("現場", {"projects": "view", "documents": "view"}, ["look"]), ("業務", {"inquiry": "edit"}, ["out"])]:
        ok(client.post("/api/groups", headers=admin, json={"name": name, "permissions": perms, "member_ids": [ids[w] for w in who]}), 201)
    h["admin"] = admin
    return h, ids


@pytest.fixture
def pid(client, team):
    h, ids = team
    return ok(client.post("/api/projects", headers=h["mgr"], json={"code": "RT-1", "name": "四軸轉台", "owner_id": ids["eng"]}), 201)["id"]


def add(client, h, code=201, **body):
    return ok(client.post("/api/tasks", headers=h, json={"title": "工作", **body}), code)


def get(client, h, tid):
    return ok(client.get(f"/api/tasks/{tid}", headers=h))


def rep(client, h, tid, action, code=200, text=""):
    return ok(client.post(f"/api/tasks/{tid}/report", headers=h, json={"action": action, "text": text}), code)


def doc(client, h, number):
    return upload(client, h, number=number)["id"]


def release(client, admin, did):
    ok(client.post(f"/api/documents/{did}/release", headers=admin))


def test_who_can_assign(client, team, pid):
    h, ids = team
    add(client, h["mgr"], owner_id=ids["eng2"])  # 主管：非專案工作也能派
    add(client, h["mgr"], owner_id=ids["eng2"], project_id=pid)
    add(client, h["eng"], owner_id=ids["eng2"], project_id=pid)  # 專案負責人
    add(client, h["eng"], 403, owner_id=ids["eng2"])  # 專案負責人不能派專案外的
    add(client, h["eng2"], 403, owner_id=ids["eng"], project_id=pid)
    add(client, h["eng2"], project_id=pid)  # 自己的
    add(client, h["look"])  # 只有可看的人：自己的非專案工作
    add(client, h["look"], 403, project_id=pid)
    add(client, h["boss"], 403, owner_id=ids["eng"])  # 唯讀主管只能看
    add(client, h["out"], 403)
    r = client.post("/api/tasks", headers=h["mgr"], json={"title": "x", "owner_id": ids["out"]})
    assert r.status_code == 422 and "職務" in r.json()["detail"]
    assert {a["id"] for a in ok(client.get("/api/tasks/assignees", headers=h["mgr"]))} >= {ids["eng"], ids["look"]}
    assert ids["out"] not in {a["id"] for a in ok(client.get("/api/tasks/assignees", headers=h["mgr"]))}


def test_edit_and_report_rights(client, team, pid):
    h, ids = team
    t = add(client, h["mgr"], owner_id=ids["look"], project_id=pid, due_date="2026-12-11")
    url = f"/api/tasks/{t['id']}"
    mine = get(client, h["look"], t["id"])
    assert (mine["can_edit"], mine["can_report"], mine["can_link"]) == (False, True, False)
    ok(client.put(url, headers=h["look"], json={"due_date": "2026-12-20"}), 403)
    ok(client.put(url, headers=h["eng2"], json={"title": "改"}), 403)
    ok(client.delete(url, headers=h["eng2"]), 403)
    rep(client, h["eng2"], t["id"], "start", 403)
    assert rep(client, h["look"], t["id"], "start")["status"] == "in_progress"
    rep(client, h["look"], t["id"], "block", 422)
    assert rep(client, h["look"], t["id"], "block", text="等廠商報價")["blocked"] == "等廠商報價"
    rep(client, h["look"], t["id"], "cancel", 403)
    done = rep(client, h["look"], t["id"], "done")
    assert done["status"] == "done" and done["progress"] == 1 and done["blocked"] == ""
    rep(client, h["look"], t["id"], "done", 409)
    assert rep(client, h["look"], t["id"], "reopen")["status"] == "in_progress"
    # 自己建立的工作不能改派給別人；主管可以
    own = add(client, h["eng2"], project_id=pid)
    ok(client.put(f"/api/tasks/{own['id']}", headers=h["eng2"], json={"title": "改名", "due_date": "2026-12-18"}))
    ok(client.put(f"/api/tasks/{own['id']}", headers=h["eng2"], json={"owner_id": ids["eng"]}), 403)
    ok(client.put(f"/api/tasks/{own['id']}", headers=h["eng2"], json={"member_ids": [ids["eng"]]}), 403)
    assert ok(client.put(f"/api/tasks/{own['id']}", headers=h["mgr"], json={"owner_id": ids["eng"]}))["owner"]["id"] == ids["eng"]
    ok(client.delete(f"/api/tasks/{own['id']}", headers=h["mgr"]), 204)


def test_private_tasks_do_not_leak(client, team, pid):
    h, ids = team
    t = add(client, h["eng"], title="私人整理")
    ok(client.get(f"/api/tasks/{t['id']}", headers=h["eng2"]), 404)
    rep(client, h["eng2"], t["id"], "done", 404)
    names = lambda who: [i["title"] for i in ok(client.get("/api/tasks", headers=h[who]))["items"]]  # noqa: E731
    assert "私人整理" in names("eng") and "私人整理" in names("mgr") and "私人整理" not in names("eng2")
    ok(client.get("/api/tasks", headers=h["out"]), 403)
    ok(client.put(f"/api/tasks/{t['id']}", headers=h["mgr"], json={"member_ids": [ids["eng2"]]}))
    assert "私人整理" in names("eng2")


def test_status_follows_drawings(client, team, pid):
    h, ids = team
    a, b = doc(client, h["eng"], "RT200AA0000"), doc(client, h["eng"], "RT200AB0000")
    t = add(client, h["mgr"], owner_id=ids["eng"], project_id=pid, document_ids=[a, b])
    tid = t["id"]
    assert t["status"] == "in_progress" and t["units"] == 2
    rep(client, h["eng"], tid, "done", 409)
    r = ok(client.post("/api/reviews", headers=h["eng"], json={"document_ids": [a, b], "title": "送審"}), 201)
    assert get(client, h["eng"], tid)["status"] == "in_review"
    ok(client.post(f"/api/reviews/{r['id']}/decide", headers=h["admin"], json={"decision": "reject", "comment": "尺寸"}))
    assert get(client, h["eng"], tid)["status"] == "in_progress"  # 退回
    release(client, h["admin"], a)
    x = get(client, h["eng"], tid)
    assert x["status"] == "in_progress" and x["progress"] == 0.5
    release(client, h["admin"], b)
    x = get(client, h["eng"], tid)
    assert x["status"] == "done" and x["done_on"]
    with SessionLocal() as db:
        titles = [n.title for n in db.query(Notification).filter(Notification.user_id == ids["mgr"])]
        assert sum("工作已完成" in s for s in titles) == 1
        assert db.get(WorkTask, tid).completed_at
    # 完成後改版：原工作維持已完成，也不會再通知
    ok(client.post(f"/api/documents/{a}/revise", headers=h["eng"], json={}))
    assert get(client, h["eng"], tid)["status"] == "done"
    rep(client, h["eng"], tid, "reopen", 409)
    # 已發行的圖面連到新工作：要改版後再發行才算完成
    t2 = add(client, h["mgr"], owner_id=ids["eng"], project_id=pid, document_ids=[b])
    assert t2["status"] == "not_started" and t2["documents"][0]["revise"]
    ok(client.post(f"/api/documents/{b}/revise", headers=h["eng"], json={}))
    assert get(client, h["eng"], t2["id"])["status"] == "in_progress"
    release(client, h["admin"], b)
    assert get(client, h["eng"], t2["id"])["status"] == "done"
    assert {i["id"] for i in ok(client.get(f"/api/documents/{b}/tasks", headers=h["eng2"]))} == {tid, t2["id"]}


def test_reference_and_unlink(client, team, pid):
    h, ids = team
    a = doc(client, h["eng"], "RT200AB0001")
    t = add(client, h["eng"], project_id=pid)
    ok(client.post(f"/api/tasks/{t['id']}/documents", headers=h["eng2"], json={"document_id": a}), 403)
    x = ok(client.post(f"/api/tasks/{t['id']}/documents", headers=h["eng"], json={"document_id": a, "reference": True}))
    assert x["units"] == 0 and x["status"] == "not_started"
    ok(client.post(f"/api/tasks/{t['id']}/documents", headers=h["eng"], json={"document_id": a}), 409)
    assert rep(client, h["eng"], t["id"], "done")["status"] == "done"
    link = x["documents"][0]["link_id"]
    # 改成要完成的圖面：由圖面決定，回到進行中
    assert ok(client.put(f"/api/tasks/{t['id']}/documents/{link}", headers=h["eng"], json={"reference": False}))["status"] == "in_progress"
    x = ok(client.delete(f"/api/tasks/{t['id']}/documents/{link}", headers=h["eng"]))
    assert x["documents"] == [] and x["status"] == "in_progress"


def test_deliverables_count_once(client, team, pid):
    h, ids = team
    base = f"/api/projects/{pid}/deliverables"
    d1 = ok(client.post(base, headers=h["eng"],
                       json={"title": "本體", "doc_number": "RT200AC0001", "milestone": "細部設計"}), 201)
    ok(client.post(base, headers=h["eng"], json={"title": "蓋板", "milestone": "細部設計"}), 201)
    t = add(client, h["eng"], project_id=pid, stage="細部設計", hours=24, deliverable_ids=[d1["id"]], due_date="2026-12-10")
    assert t["units"] == 1 and t["status"] == "not_started"
    row = ok(client.get("/api/reports/work-overview", headers=h["eng"]))["projects"][0]
    assert (row["total"], row["done"], row["progress"]) == (2, 0, 0)
    # 依編號建立並發行：交付項目自動連結，工作自動完成
    release(client, h["admin"], doc(client, h["eng"], "RT200AC0001"))
    assert get(client, h["eng"], t["id"])["status"] == "done"
    row = ok(client.get("/api/reports/work-overview", headers=h["eng"]))["projects"][0]
    assert (row["total"], row["done"], row["progress"]) == (2, 1, 0.75)  # 24 ÷ (24 + 8)
    sch = ok(client.get(f"/api/projects/{pid}/schedule", headers=h["eng"]))
    g = next(m for m in sch["milestones"] if m["name"] == "細部設計")
    assert (g["total"], g["done"], g["task_ids"], len(g["item_ids"])) == (2, 1, [t["id"]], 2)
    other = add(client, h["eng"], project_id=pid)
    ok(client.put(f"/api/tasks/{other['id']}/deliverables", headers=h["eng"], json={"ids": [d1["id"]]}), 409)
    # 階段改名時工作跟著改
    ok(client.put(f"/api/milestones/{g['id']}", headers=h["eng"], json={"name": "細設"}))
    assert get(client, h["eng"], t["id"])["stage"] == "細設"


def test_waiving_last_deliverable(client, team, pid):
    h, _ = team
    d = [ok(client.post(f"/api/projects/{pid}/deliverables", headers=h["eng"], json={"title": n, "doc_number": n}), 201)
         for n in ("RT200AD0000", "RT200AH0000")]
    t = add(client, h["eng"], project_id=pid, deliverable_ids=[x["id"] for x in d])
    release(client, h["admin"], doc(client, h["eng"], "RT200AD0000"))
    assert get(client, h["eng"], t["id"])["status"] == "in_progress"
    ok(client.put(f"/api/deliverables/{d[1]['id']}", headers=h["eng"], json={"title": "x", "doc_number": "RT200AH0000", "waived": True}))
    assert get(client, h["eng"], t["id"])["status"] == "done"
    with SessionLocal() as db:
        assert db.get(WorkTask, t["id"]).completed_at


def chain(client, h, pid):
    a = add(client, h, title="A", project_id=pid, start_date="2026-12-07", due_date="2026-12-10")
    b = add(client, h, title="B", project_id=pid, start_date="2026-12-11", due_date="2026-12-14", depends_on_ids=[a["id"]])
    c = add(client, h, title="C", project_id=pid, start_date="2026-12-15", due_date="2026-12-16", depends_on_ids=[b["id"], a["id"]])
    return a, b, c


def test_dependencies_only_warn(client, team, pid):
    h, _ = team
    a, b, c = chain(client, h["eng"], pid)
    x = rep(client, h["eng"], b["id"], "start")  # 前置沒完成也能開始
    assert x["status"] == "in_progress" and x["waiting_for"] == ["A"]
    r = client.put(f"/api/tasks/{a['id']}", headers=h["eng"], json={"depends_on_ids": [c["id"]]})
    assert r.status_code == 422 and "循環" in r.json()["detail"]
    ok(client.put(f"/api/tasks/{a['id']}", headers=h["eng"], json={"depends_on_ids": [a["id"]]}), 422)
    alone = add(client, h["eng"])
    ok(client.put(f"/api/tasks/{a['id']}", headers=h["eng"], json={"depends_on_ids": [alone["id"]]}), 422)
    ok(client.delete(f"/api/tasks/{a['id']}", headers=h["eng"]), 204)
    assert get(client, h["eng"], b["id"])["depends_on"] == []


def test_reschedule(client, team, pid):
    h, _ = team
    a, b, c = chain(client, h["eng"], pid)
    url = f"/api/tasks/{a['id']}/reschedule"
    # A 延到 12/11（五）：B 從 12/11 順延到 12/14（一），C 跟著順延
    body = {"start_date": "2026-12-07", "due_date": "2026-12-11"}
    p = ok(client.post(url, headers=h["eng"], json=body))
    assert [(x["title"], x["new_start"], x["new_due"]) for x in p["affected"]] == [
        ("B", "2026-12-14", "2026-12-15"), ("C", "2026-12-16", "2026-12-17")]
    assert get(client, h["eng"], a["id"])["due_date"] == "2026-12-10"  # 只試算
    ok(client.post(url, headers=h["eng"], json={**body, "mode": "only"}))
    assert get(client, h["eng"], b["id"])["start_date"] == "2026-12-11"
    ok(client.post(url, headers=h["eng"], json={**body, "due_date": "2026-12-10", "mode": "only"}))
    assert ok(client.post(url, headers=h["eng"], json={**body, "due_date": "2026-12-09"}))["affected"] == []  # 提早不影響
    ok(client.post(url, headers=h["eng"], json={**body, "mode": "cascade"}))
    assert get(client, h["eng"], c["id"])["due_date"] == "2026-12-17"
    ok(client.post(url, headers=h["eng"], json={"start_date": "2026-12-20", "due_date": "2026-12-11"}), 422)
    ok(client.post(url, headers=h["eng2"], json=body), 403)


def test_cascade_needs_assign_right(client, team, pid):
    h, _ = team
    a = add(client, h["eng2"], title="自己的", project_id=pid, due_date="2026-12-10")
    add(client, h["mgr"], title="主管的", project_id=pid, start_date="2026-12-11", due_date="2026-12-14", depends_on_ids=[a["id"]])
    url = f"/api/tasks/{a['id']}/reschedule"
    p = ok(client.post(url, headers=h["eng2"], json={"due_date": "2026-12-14"}))
    assert len(p["affected"]) == 1 and p["can_cascade"] is False
    ok(client.post(url, headers=h["eng2"], json={"due_date": "2026-12-14", "mode": "cascade"}), 403)
    assert get(client, h["eng2"], a["id"])["due_date"] == "2026-12-10"
    ok(client.post(url, headers=h["eng2"], json={"due_date": "2026-12-14", "mode": "only"}))


def test_workday_math():
    fri = date(2026, 12, 11)
    assert WEEKDAYS.next_workday(fri) == date(2026, 12, 14)
    assert WEEKDAYS.add_workdays(fri, -1) == date(2026, 12, 10)
    assert WEEKDAYS.workdays_between(fri, date(2026, 12, 14)) == 1
    assert WEEKDAYS.workdays_between(date(2026, 12, 9), date(2026, 12, 23)) == 10
    mon = date(2026, 12, 7)
    t = {"hours": 40, "start_date": date(2026, 12, 10), "due_date": date(2026, 12, 16)}
    assert work_tasks.spread_hours(t, mon, 2, WEEKDAYS) == [16.0, 24.0]
    assert work_tasks.spread_hours({"hours": None, "start_date": None, "due_date": fri}, mon, 2, WEEKDAYS) == [8.0, 0.0]
    assert work_tasks.spread_hours({"hours": 80, "start_date": None, "due_date": date(2026, 12, 18)}, mon, 2, WEEKDAYS) == [40.0, 40.0]


def test_templates(client, team, pid):
    h, ids = team
    tpl = ok(client.get("/api/task-templates", headers=h["eng"]))
    assert len(tpl) == 1 and len(tpl[0]["items"]) == 12
    items = [{"title": i["name"], "stage": i["stage"], "note": i["note"], "owner_id": ids["eng2"], "due_date": "2026-12-31"} for i in tpl[0]["items"]]
    url = f"/api/projects/{pid}/tasks/bulk"
    ok(client.post(url, headers=h["eng2"], json={"items": items}), 403)
    assert ok(client.post(url, headers=h["eng"], json={"items": items}), 201) == {"created": 12, "skipped": 0}
    assert ok(client.post(url, headers=h["eng"], json={"items": items}), 201) == {"created": 0, "skipped": 12}
    stages = [m["name"] for m in ok(client.get(f"/api/projects/{pid}/milestones", headers=h["eng"]))]
    assert stages == ["需求確認", "方案設計", "細部設計", "圖面發行", "設計驗證", "結案"]
    with SessionLocal() as db:
        ns = [n.title for n in db.query(Notification).filter(Notification.user_id == ids["eng2"])]
        assert len([n for n in ns if "指派 12 項工作" in n]) == 1  # 一次帶入只通知一次
    body = {"name": "搖擺頭", "items": [{"stage": "方案設計", "name": "選型"}]}
    ok(client.post("/api/task-templates", headers=h["eng"], json=body), 403)
    ok(client.post("/api/task-templates", headers=h["boss"], json=body), 403)
    x = ok(client.post("/api/task-templates", headers=h["mgr"], json=body), 201)
    ok(client.post("/api/task-templates", headers=h["mgr"], json=body), 409)
    ok(client.put(f"/api/task-templates/{x['id']}", headers=h["mgr"], json={**body, "items": []}), 422)
    ok(client.delete(f"/api/task-templates/{x['id']}", headers=h["mgr"]), 204)


def test_overview(client, team, pid):
    h, ids = team
    ok(client.get("/api/reports/work-overview", headers=h["eng2"]), 403)
    late = add(client, h["mgr"], title="逾期", owner_id=ids["eng"], project_id=pid, stage="方案設計", due_date="2026-12-04", hours=8)
    stuck = add(client, h["mgr"], title="卡住", owner_id=ids["eng2"], project_id=pid, stage="細部設計",
                start_date="2026-12-07", due_date="2026-12-18", hours=100)
    rep(client, h["eng2"], stuck["id"], "block", text="等規格")
    a = doc(client, h["eng"], "RT200AE0001")
    rv = add(client, h["mgr"], title="送審中", owner_id=ids["eng"], project_id=pid, document_ids=[a], due_date="2026-12-15", hours=8)
    r = ok(client.post("/api/reviews", headers=h["eng"], json={"document_ids": [a], "title": "送審"}), 201)
    with SessionLocal() as db:
        db.get(ReviewRequest, r["id"]).created_at = datetime(2026, 12, 2, 2, tzinfo=timezone.utc)
        db.commit()
    other = add(client, h["mgr"], title="專案外", owner_id=ids["eng2"], due_date="2026-12-09")
    rep(client, h["eng2"], other["id"], "done")
    with SessionLocal() as db:
        db.get(WorkTask, other["id"]).completed_at = datetime(2026, 12, 8, 2, tzinfo=timezone.utc)
        db.commit()
    o = ok(client.get("/api/reports/work-overview", headers=h["boss"]))
    assert o["counts"] == {"open": 3, "overdue": 1, "blocked": 1, "stuck_review": 1}
    assert [i["id"] for i in o["attention"]] == [stuck["id"], late["id"], rv["id"]]
    assert o["attention"][2]["stuck_review"]["days"] == 5
    p = o["projects"][0]
    assert (p["stage"], p["expected_end"], p["overdue"], p["behind_days"], p["blocked"]) == ("方案設計", "2026-12-18", 1, 5, 1)
    assert [i["title"] for i in o["done_this_week"]] == ["專案外"] and [i["title"] for i in o["due_next_week"]] == ["送審中", "卡住"]
    people = {x["owner"]["id"]: x for x in o["people"]}
    assert people[ids["eng2"]]["weeks"][:2] == [50, 50] and people[ids["mgr"]]["open"] == 0
    # 專案負責人只看自己的專案
    mine = ok(client.get("/api/reports/work-overview", headers=h["eng"]))
    assert not mine["all_projects"] and mine["done_this_week"] == [] and len(mine["projects"]) == 1
    ok(client.get("/api/reports/work-overview", headers=h["out"]), 403)


def test_project_owner_rights(client, team, pid):
    h, ids = team
    body = {"code": "RT-1", "name": "四軸轉台"}
    ok(client.put(f"/api/projects/{pid}", headers=h["eng2"], json={**body, "owner_id": ids["eng2"]}), 403)
    assert ok(client.put(f"/api/projects/{pid}", headers=h["eng2"], json=body))["owner_id"] == ids["eng"]  # 沒送就不變更
    ok(client.put(f"/api/projects/{pid}", headers=h["mgr"], json={**body, "owner_id": ids["look"]}), 422)
    assert ok(client.put(f"/api/projects/{pid}", headers=h["eng"], json={**body, "owner_id": ids["eng2"]}))["owner_name"] == "Eng2"


def test_reminders_do_not_repeat(client, team, pid):
    h, ids = team
    d = ok(client.post(f"/api/projects/{pid}/deliverables", headers=h["eng"],
                       json={"title": "本體", "owner_id": ids["eng2"], "due_date": "2026-12-10"}), 201)
    t = add(client, h["mgr"], owner_id=ids["eng2"], project_id=pid, due_date="2026-12-10", deliverable_ids=[d["id"]])

    def run(day):
        with SessionLocal() as db:
            n = db.query(Notification).filter(Notification.user_id == ids["eng2"]).count()
            deliverables.send_reminders(db, day)
            work_tasks.send_reminders(db, day)
            db.commit()
            return db.query(Notification).filter(Notification.user_id == ids["eng2"]).count() - n

    assert [run(TODAY), run(TODAY), run(date(2026, 12, 11)), run(date(2026, 12, 12)), run(date(2026, 12, 18))] == [1, 0, 1, 0, 1]
    ok(client.put(f"/api/tasks/{t['id']}", headers=h["mgr"], json={"due_date": "2026-12-25"}))
    with SessionLocal() as db:
        assert db.get(WorkTask, t["id"]).reminded_stage == ""


def test_home_timesheet_and_handover(client, team, pid):
    h, ids = team
    t = add(client, h["mgr"], title="選型", owner_id=ids["eng"], project_id=pid, due_date="2026-12-08")
    me = ok(client.get("/api/dashboard/me", headers=h["eng"]))
    assert me["counts"]["tasks"] == 1 and me["counts"]["tasks_overdue"] == 1 and me["tasks"][0]["title"] == "選型"
    assert ok(client.get("/api/dashboard/me", headers=h["out"]))["tasks"] == []
    day = (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()
    e = ok(client.post("/api/timesheets", headers=h["eng"], json={"work_date": day, "hours": 2, "task_id": t["id"]}), 201)
    assert e["project"]["id"] == pid and e["task"]["title"] == "選型"
    ok(client.delete(f"/api/tasks/{t['id']}", headers=h["mgr"]), 409)  # 有工時不能刪
    with SessionLocal() as db:
        from app.services import access_review

        admin = db.query(User).filter(User.username == "admin").one()
        cats = {c["key"]: c for c in access_review.handover(db, admin, ids["eng"])["transferable"]}
        assert len(cats["work_tasks"]["items"]) == 1 and len(cats["project_owner"]["items"]) == 1
        access_review.do_handover(db, admin, ids["eng"], ids["eng2"], ["work_tasks", "project_owner"], False, False, False)
    assert get(client, h["eng2"], t["id"])["owner"]["id"] == ids["eng2"]


def test_document_module_is_respected(client, team, pid):
    """看不到圖面的人，在工作裡也看不到圖號與名稱。"""
    h, ids = team
    a = doc(client, h["eng"], "RT200AF0001")
    t = add(client, h["eng"], project_id=pid, document_ids=[a])
    with SessionLocal() as db:
        u = db.get(User, ids["look"])
        u.groups[0].permissions = {"projects": "view"}
        db.commit()
        assert not permissions.can(u, "documents")
    x = get(client, h["look"], t["id"])
    assert "RT200AF" not in str(x["documents"])
    with SessionLocal() as db:  # 版本與文件都還在
        assert db.get(Document, a) and db.query(DocumentVersion).count() == 1

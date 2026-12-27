"""P108 第一段：專案狀態（進行中／暫停／已結案）與工作附件。"""

from datetime import datetime, timedelta, timezone

import pytest

from app.db import SessionLocal
from app.models import AuditLog, Deliverable, Notification, Project, User, WorkTask, WorkTaskFile
from app.services import deliverables, project_status, work_tasks
from app.storage import get_storage
from tests.test_p105_work_tasks import TODAY, add, fixed_today, get, ok, pid, rep, team  # noqa: F401

pytestmark = pytest.mark.job_permissions
LATE = str(TODAY - timedelta(days=5))


def status(client, h, p, value, code=200, reason=""):
    return ok(client.put(f"/api/projects/{p}/status", headers=h, json={"status": value, "reason": reason}), code)


def test_change_and_permission(client, team, pid):  # noqa: F811
    h, _ = team
    assert ok(client.get(f"/api/projects/{pid}", headers=h["look"]))["status"] == "active"
    for who in ("eng2", "look", "boss"):  # 不是負責人、只能看、唯讀主管
        status(client, h[who], pid, "paused", 403)
    status(client, h["out"], pid, "paused", 403)
    status(client, h["mgr"], pid, "archived", 422)
    assert status(client, h["eng"], pid, "paused")["status"] == "paused"  # 專案負責人
    assert status(client, h["mgr"], pid, "active", reason="客戶恢復下單")["status"] == "active"
    with SessionLocal() as db:
        logs = db.query(AuditLog).filter(AuditLog.action == "project_status").order_by(AuditLog.id).all()
        assert [(x.detail["before"], x.detail["after"]) for x in logs] == [("進行中", "暫停"), ("暫停", "進行中")]
        n = db.query(Notification).filter(Notification.title.contains("專案進行中")).one()
        assert "客戶恢復下單" in n.body


def test_paused_is_quiet(client, team, pid):  # noqa: F811
    h, ids = team
    t = add(client, h["mgr"], title="畫底座", owner_id=ids["eng2"], project_id=pid, due_date=LATE, hours=8)
    other = add(client, h["mgr"], title="整理型錄", owner_id=ids["eng2"], due_date=LATE)
    ok(client.post(f"/api/projects/{pid}/deliverables", headers=h["mgr"], json={"title": "總圖", "owner_id": ids["eng2"], "due_date": LATE}), 201)
    assert ok(client.get("/api/reports/work-overview", headers=h["mgr"]))["counts"]["overdue"] == 3
    status(client, h["mgr"], pid, "paused")
    o = ok(client.get("/api/reports/work-overview", headers=h["mgr"]))
    assert o["counts"]["overdue"] == 1 and o["projects"] == [] and [p["code"] for p in o["paused"]] == ["RT-1"]
    assert [i["title"] for i in o["attention"]] == ["整理型錄"]
    x = get(client, h["eng2"], t["id"])
    assert not x["overdue"] and x["days_left"] is None and x["project"]["status"] == "paused"
    d = ok(client.get(f"/api/projects/{pid}/deliverables", headers=h["eng2"]))
    assert d["summary"]["overdue"] == 0
    with SessionLocal() as db:
        db.query(Notification).delete()
        work_tasks.send_reminders(db)
        deliverables.send_reminders(db)
        db.commit()
        assert {n.link for n in db.query(Notification).all()} == {f"/tasks?task={other['id']}"}
        u = db.get(User, ids["eng2"])
        assert work_tasks.for_user(db, u)[0] == 1
    # 恢復後重新提醒
    status(client, h["mgr"], pid, "active")
    with SessionLocal() as db:
        db.query(Notification).delete()
        work_tasks.send_reminders(db)
        db.commit()
        assert f"/tasks?task={t['id']}" in {n.link for n in db.query(Notification).all()}


def test_weekly_report_skips_paused(client, team, pid):  # noqa: F811
    h, ids = team
    add(client, h["mgr"], title="暫停的工作", owner_id=ids["eng"], project_id=pid, due_date=LATE)
    done = add(client, h["mgr"], title="已做完的", owner_id=ids["eng"], project_id=pid, due_date=LATE)
    rep(client, h["eng"], done["id"], "done")
    status(client, h["mgr"], pid, "paused")
    from app.services import weekly_reports

    with SessionLocal() as db:
        src = weekly_reports.Source(db, datetime.now(timezone.utc) + timedelta(minutes=1))
        body = str(src.snapshot(ids["eng"]))
    assert "已做完的" in body and "暫停的工作" not in body


def test_close_needs_finished_work(client, team, pid):  # noqa: F811
    h, ids = team
    t = add(client, h["mgr"], title="畫底座", owner_id=ids["eng2"], project_id=pid, due_date=LATE)
    ok(client.post(f"/api/projects/{pid}/deliverables", headers=h["mgr"], json={"title": "總圖"}), 201)
    r = status(client, h["mgr"], pid, "closed", 409)["detail"]
    assert "工作：畫底座" in r and "交付項目：" in r and "總圖" in r
    rep(client, h["eng2"], t["id"], "done")
    d = ok(client.get(f"/api/projects/{pid}/deliverables", headers=h["mgr"]))["items"][0]
    ok(client.put(f"/api/deliverables/{d['id']}", headers=h["mgr"], json={"title": "總圖", "waived": True}))
    status(client, h["mgr"], pid, "closed")
    # 結案後不能再新增，也不能把別的工作移進來
    add(client, h["mgr"], 409, title="補畫", project_id=pid, due_date=LATE)
    ok(client.post(f"/api/projects/{pid}/deliverables", headers=h["mgr"], json={"title": "補圖"}), 409)
    loose = add(client, h["eng"], title="雜項", due_date=LATE)
    ok(client.put(f"/api/tasks/{loose['id']}", headers=h["eng"], json={"project_id": pid}), 409)
    status(client, h["mgr"], pid, "active")
    add(client, h["mgr"], title="補畫", project_id=pid, due_date=LATE)


def test_milestone_has_no_weight(client, team, pid):  # noqa: F811
    h, ids = team
    a = add(client, h["mgr"], title="設計審查", owner_id=ids["eng"], project_id=pid, due_date=LATE, hours=0)
    add(client, h["mgr"], title="畫圖", owner_id=ids["eng"], project_id=pid, due_date=LATE, hours=20)
    rep(client, h["eng"], a["id"], "done")
    p = ok(client.get("/api/reports/work-overview", headers=h["mgr"]))["projects"][0]
    assert p["progress"] == 0 and p["done"] == 1  # 里程碑完成不會讓進度變多
    assert get(client, h["eng"], a["id"])["hours"] == 0


def send(client, h, tid, name="照片.png", data=b"\x89PNG\r\n\x1a\n123", ctype="image/png", code=201):
    return ok(client.post(f"/api/tasks/{tid}/files", headers=h, files={"file": (name, data, ctype)}), code)


def test_task_files(client, team, pid, monkeypatch):  # noqa: F811
    from app.services import task_files

    h, ids = team
    t = add(client, h["mgr"], title="畫底座", owner_id=ids["eng2"], project_id=pid, due_date=LATE)
    f = send(client, h["eng2"], t["id"])["files"][0]
    assert f["name"] == "照片.png" and f["inline"] and f["can_delete"]
    # 同專案的人看得到、不能加也不能刪；看不到專案的人連附件都拿不到
    assert get(client, h["look"], t["id"])["files"][0]["can_delete"] is False
    send(client, h["eng"], t["id"], "x.txt", b"a")  # 專案負責人
    send(client, h["look"], t["id"], code=403)
    r = client.get(f"/api/tasks/files/{f['id']}", headers=h["look"])
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.headers["content-disposition"].startswith("inline")
    assert client.get(f"/api/tasks/files/{f['id']}", headers=h["out"]).status_code in (403, 404)
    ok(client.delete(f"/api/tasks/files/{f['id']}", headers=h["look"]), 403)
    # 網頁與 SVG 一律下載，不在瀏覽器裡執行；檔名去掉路徑
    x = [i for i in send(client, h["eng2"], t["id"], "C:\\temp\\..\\惡意.html", b"<script>1</script>", "text/html")["files"] if i["name"] == "惡意.html"][0]
    r = client.get(f"/api/tasks/files/{x['id']}", headers=h["eng2"])
    assert r.headers["content-type"] == "application/octet-stream" and r.headers["content-disposition"].startswith("attachment")
    assert r.headers["x-content-type-options"] == "nosniff"
    send(client, h["eng2"], t["id"], "空.txt", b"", code=422)
    monkeypatch.setattr(task_files, "MAX_MB", 0)
    send(client, h["eng2"], t["id"], "大.txt", b"abc", code=413)
    with SessionLocal() as db:
        keys = {i.name: i.key for i in db.query(WorkTaskFile).all()}
    assert len(ok(client.delete(f"/api/tasks/files/{f['id']}", headers=h["eng2"]))["files"]) == 2
    assert not get_storage().exists(keys["照片.png"])
    # 刪除工作時，附件一起刪
    ok(client.delete(f"/api/tasks/{t['id']}", headers=h["mgr"]), 204)
    assert not get_storage().exists(keys["惡意.html"])
    with SessionLocal() as db:
        assert db.query(WorkTaskFile).count() == 0


def test_private_task_file(client, team):  # noqa: F811
    """不屬於專案的工作只有相關的人看得到，附件也一樣。"""
    h, ids = team
    t = add(client, h["eng"], title="私人整理", due_date=LATE)
    f = send(client, h["eng"], t["id"], "a.pdf", b"%PDF-1.4", "application/pdf")["files"][0]
    assert client.get(f"/api/tasks/files/{f['id']}", headers=h["eng2"]).status_code == 404
    send(client, h["eng2"], t["id"], code=404)


def test_defaults(client, team, pid):  # noqa: F811
    with SessionLocal() as db:
        p = db.get(Project, pid)
        assert p.status == "active" and project_status.is_live(p) and project_status.is_live(None)
        assert db.query(Deliverable).count() == 0 and db.query(WorkTask).count() == 0

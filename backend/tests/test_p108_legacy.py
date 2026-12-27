"""P108 舊系統匯入：讀取、對應、對帳、試匯、清除、正式匯入、封存、整理結果搬移、切換後檢查。"""

import io
import json
import zipfile
from datetime import date, timedelta

import pytest
from openpyxl import load_workbook
from sqlalchemy import select

from app.db import Base, SessionLocal
from app.models import (
    AuditLog,
    CalendarDay,
    ChangeRequest,
    Document,
    DocumentVersion,
    LeaveDay,
    LegacyImport,
    LegacyRow,
    Notification,
    Overtime,
    Project,
    ProjectMilestone,
    SystemSetting,
    User,
    WorkTask,
    WorkTaskFile,
    utcnow,
)
from app.services import overtime, work_tasks
from app.services.legacy import run
from app.services.system import BACKUP_KEY
from app.storage import get_storage
from tests.conftest import login
from tests.legacy_backup import SECRET, Old, sample
from tests.p3_helpers import upload
from tests.test_p105_work_tasks import TODAY, fixed_today, ok  # noqa: F401

pytestmark = pytest.mark.job_permissions
INDEX = {"index_status", "indexed_at", "content_at"}  # 搜尋索引重建的時間，和資料內容無關
RD = {"projects": "edit", "documents": "edit", "change": "edit"}


class Api:
    """用管理員操作「舊系統匯入」。"""

    def __init__(self, client, admin, tmp):
        self.c, self.h, self.tmp, self.id = client, admin, tmp, 0
        self.job = ok(client.post("/api/groups", headers=admin, json={"name": "工程師", "permissions": RD}), 201)["id"]
        self.boss_job = ok(client.post("/api/groups", headers=admin, json={"name": "主管", "permissions": {**RD, "projects": "manage"}}), 201)["id"]

    def call(self, method, path, code=200, **kw):
        return ok(self.c.request(method, f"/api/legacy/imports/{self.id}{path}", headers=self.h, **kw), code)

    def upload(self, old: Old | bytes, purpose="import", code=201, **kw):
        raw = old if isinstance(old, bytes) else old.build(self.tmp / "b.zip", **kw).read_bytes()
        r = ok(self.c.post("/api/legacy/imports", headers=self.h, data={"purpose": purpose}, files={"file": ("CAMPOWER-1.zip", raw)}), code)
        if code == 201 and purpose == "import":
            self.id = r["id"]
        return r

    def get(self):
        return self.call("GET", "")

    def user(self, lid, code=200, **kw):
        return self.call("PUT", f"/users/{lid}", code, json={"action": "create", "username": "", "group_id": self.job, "heir": "", **kw})

    def project(self, lid, status=200, **kw):
        return self.call("PUT", f"/projects/{lid}", status, json=kw)

    def pdfs(self, *ids, code=200, reset=False, **data):
        return self.call("PUT", "/pdfs", code, json={"ids": list(ids), "data": data, "reset": reset})

    def everyone(self):
        self.user("u-mgr", username="mgr", group_id=self.boss_job)
        self.call("POST", "/users/job", json={"ids": ["u-ann", "u-ben"], "group_id": self.job})

    def start(self, mode="trial", code=200):
        return self.call("POST", "/start", code, json={"mode": mode})

    def purge(self, code=200, **kw):
        return self.call("POST", "/purge", code, json=kw)


@pytest.fixture
def api(client, admin, tmp_path):
    return Api(client, admin, tmp_path)


def pdm_backup():
    with SessionLocal() as db:
        db.merge(SystemSetting(key=BACKUP_KEY, value={"last_success_at": utcnow().isoformat()}))
        db.commit()


def snapshot() -> dict:
    """所有資料表的內容（匯入用的暫存表、稽核與慢請求紀錄除外）。"""
    skip = {"audit_logs", "legacy_rows", "legacy_imports", "legacy_choices", "slow_requests"}
    with SessionLocal() as db:
        return {
            t.name: sorted(str(r) for r in db.execute(select(*[c for c in t.columns if c.name not in INDEX])))
            for t in Base.metadata.sorted_tables
            if t.name not in skip
        }


def rows(kind, imp=None):
    with SessionLocal() as db:
        q = select(LegacyRow).where(LegacyRow.kind == kind)
        return {r.legacy_id: r for r in db.scalars(q.where(LegacyRow.import_id == imp) if imp else q)}


def counts(info):
    return {c["kind"]: (c["expected"], c["import"], c["archive"], c["skip"], c["pending"]) for c in info["counts"]}


# ---------------------------------------------------------------- 讀取與歸類


def test_read_and_reconcile(api, client):
    info = api.upload(sample(TODAY))
    assert info["status"] == "ready" and all(c["ok"] for c in info["counts"])
    assert counts(info) == {
        "user": (4, 3, 1, 0, 0),
        "project": (3, 2, 1, 0, 0),
        "task": (10, 6, 3, 1, 0),
        "issue": (2, 1, 1, 0, 0),
        "form": (4, 2, 2, 0, 0),
        "overtime": (3, 2, 1, 0, 0),
        "leave": (2, 1, 0, 1, 0),
        "holiday": (3, 2, 0, 1, 0),
        "report": (3, 0, 3, 0, 0),
        "file": (4, 1, 1, 2, 0),
        "pdf": (5, 0, 0, 0, 5),
    }
    assert info["ignored"] == {"操作紀錄": 1}
    assert any("找不到檔案" in w for w in info["warnings"])
    assert info["problems"] == {"user": 3} and info["blockers"]["trial"]
    api.start(code=409)
    with SessionLocal() as db:  # 還沒有寫入任何正式資料，也沒有讀到密碼
        assert db.scalar(select(Project)) is None and db.scalar(select(WorkTask)) is None
        assert SECRET not in json.dumps([r.body for r in db.scalars(select(LegacyRow))])
    why = {k: r.reason for k, r in rows("task").items() if r.action != "import"}
    assert why == {"t6": "工作已取消", "t7": "專案已結案", "t9": "不屬於專案的工作，已完成", "t0": "舊系統已經刪除"}
    page = ok(client.get(f"/api/legacy/imports/{api.id}/rows", headers=api.h, params={"kind": "task", "action": "import", "q": "送審"}))
    assert page["total"] == 1 and "「待審查」改為進行中" in page["items"][0]["notes"][0]


def test_only_admin(client, make_user, api):
    api.upload(sample(TODAY))
    h = make_user("eng")
    for m, p in [
        ("GET", "/imports"),
        ("GET", f"/imports/{api.id}"),
        ("GET", f"/imports/{api.id}/users"),
        ("POST", f"/imports/{api.id}/passwords"),
        ("GET", "/choices.json"),
        ("GET", "/browse"),
        ("GET", f"/imports/{api.id}/pdfs/k1/file"),
    ]:
        assert client.request(m, f"/api/legacy{p}", headers=h).status_code == 403, p


@pytest.mark.parametrize(
    "make, word",
    [
        (lambda t: b"not a zip", "不是有效的 ZIP"),
        (lambda t: _zip({"a.txt": b"x"}), "campower.db"),
        (lambda t: _zip({"campower.db": b"garbage" * 500}), "已損壞"),
        (lambda t: Old(TODAY).build(t / "x.zip", drop="records").read_bytes(), "缺少資料表"),
    ],
)
def test_bad_backup(api, tmp_path, make, word):
    info = api.upload(make(tmp_path))
    assert info["status"] == "failed" and word in info["message"]
    api.call("DELETE", "", 204)


def _zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for k, v in files.items():
            z.writestr(k, v)
    return buf.getvalue()


def test_damaged_and_missing_fields(api):
    """內容壞掉的列在「不帶入」；舊版本沒有的欄位用預設值。"""
    o = Old(TODAY)
    o.user("u1", "王", "wang")
    o.records.append(("projects", "p1", {"name": "舊版專案", "code": "A-1", "owner_id": "u1", "status": "進行中"}, 1))
    o.records.append(("tasks", "t1", {"name": "沒有其他欄位", "project_id": "p1", "owner_id": "u1", "status": "進行中"}, 1))
    o.records.append(("tasks", "t2", "{broken", 1))
    o.records.append(
        (
            "tasks",
            "t3",
            {
                "name": "\x00怪字元",
                "project_id": "nope",
                "owner_id": "nobody",
                "status": "未開始",
                "hours": "abc",
                "start": "2026-13-99",
                "collaborators": "u1",
                "dependencies": None,
            },
            1,
        )
    )
    o.records.append(("widgets", "w1", {"name": "新版才有的"}, 1))
    info = api.upload(o, drop="attachments")
    assert info["status"] == "ready" and all(c["ok"] for c in info["counts"])
    assert counts(info)["task"] == (3, 2, 0, 1, 0) and counts(info)["other"] == (1, 0, 0, 1, 0)
    api.user("u1", username="wang")
    assert api.start()["status"] == "done"
    with SessionLocal() as db:
        t = {x.title: x for x in db.scalars(select(WorkTask))}
        assert t["怪字元"].project_id is None and t["怪字元"].owner.username == "admin" and t["怪字元"].hours is None
        assert t["沒有其他欄位"].project.code == "A-1"


# ---------------------------------------------------------------- 對應


def test_user_mapping_rules(api, client, admin, make_user):
    make_user("lee")
    o = sample(TODAY)
    o.user("u-lee", "Lee", "lee2")  # PDM 有同名的人
    o.user("u-cn", "張姐", "張姐")
    o.task("t20", "張姐的工作", "p1", "u-cn")
    api.upload(o)
    by = {x["legacy_id"]: x for x in api.call("GET", "/users")["items"]}
    assert by["u-lee"]["action"] == "link" and "同名" in by["u-lee"]["problem"]
    assert "英文" in by["u-cn"]["problem"] and by["u-gone"]["action"] == "skip" and not by["u-gone"]["problem"]
    assert "職務" in by["u-ann"]["problem"]
    r = {x["legacy_id"]: x for x in api.user("u-lee", action="link", user_id=by["u-lee"]["user_id"])["items"]}
    assert not r["u-lee"]["problem"]
    r = {x["legacy_id"]: x for x in api.user("u-cn", username="ann")["items"]}
    assert "兩個人" in r["u-cn"]["problem"] and "兩個人" in r["u-ann"]["problem"]
    r = {x["legacy_id"]: x for x in api.user("u-cn", action="skip")["items"]}
    assert "接手" in r["u-cn"]["problem"]
    r = {x["legacy_id"]: x for x in api.user("u-cn", action="skip", heir="u-ben")["items"]}
    assert not r["u-cn"]["problem"]
    assert "負責" in rows("task")["t20"].notes[0]
    api.user("u-x", 404)
    r = {x["legacy_id"]: x for x in api.user("u-ann", username="ann", group_id=99999)["items"]}
    assert "職務不能用" in r["u-ann"]["problem"]


def test_project_code_conflicts(api, client, admin):
    ok(client.post("/api/projects", headers=admin, json={"code": "rt-250", "name": "現有轉台"}), 201)
    o = sample(TODAY)
    o.project("p4", "X" * 60, "u-ann")
    api.upload(o)
    by = {x["legacy_id"]: x for x in api.call("GET", "/projects")["items"]}
    assert "相同代號" in by["p1"]["problem"] and "超過 32" in by["p4"]["problem"] and by["p3"]["closed"]
    by = {x["legacy_id"]: x for x in api.project("p4", action="create", code="SH-100")["items"]}
    assert "兩個專案" in by["p4"]["problem"] and "兩個專案" in by["p2"]["problem"]
    by = {x["legacy_id"]: x for x in api.project("p4", action="create", code="X-4")["items"]}
    assert not by["p4"]["problem"] and not by["p2"]["problem"]
    by = {x["legacy_id"]: x for x in api.project("p1", action="create", code="RT-250B")["items"]}
    assert not by["p1"]["problem"] and "代號由 RT-250 改為 RT-250B" in by["p1"]["notes"]
    api.project("p1", 422, action="merge", project_id=999)
    n = counts(api.get())
    api.project("p2", action="archive")
    m = counts(api.get())
    assert (m["project"][2], m["task"][2]) == (n["project"][2] + 1, n["task"][2] + 1)


# ---------------------------------------------------------------- 試匯


def test_trial_writes_everything(api, client, admin):
    did = upload(client, admin, number="RT250-1001")["id"]
    api.upload(sample(TODAY))
    api.everyone()
    api.pdfs("k1", "k2", "k3", "k5")
    info = api.start()
    assert info["status"] == "done" and info["core_done"] and info["files_failed"] == 0 and info["new_accounts"] == 3
    with SessionLocal() as db:
        u = {x.username: x for x in db.scalars(select(User))}
        assert {"mgr", "ann", "ben.wu"} <= set(u) and "gone" not in u
        assert u["ann"].must_change_password and u["ann"].role.value == "engineer" and [g.name for g in u["ann"].groups] == ["工程師"]
        p = {x.code: x for x in db.scalars(select(Project))}
        assert set(p) == {"RT-250", "SH-100"} and p["SH-100"].status == "paused" and p["RT-250"].owner.username == "ann"
        assert p["RT-250"].created_at.date() == date(2026, 12, 8) and "客戶指定交期" in p["RT-250"].description
        t = {x.title: x for x in db.scalars(select(WorkTask))}
        assert set(t) == {"需求規格確認", "心軸設計", "送審圖面", "試車", "暫停中的工作", "整理規範", "問題：背隙過大"}
        a = t["心軸設計"]
        assert (a.owner.username, [m.username for m in a.members], a.hours, a.blocked, a.stage) == ("ann", ["ben.wu"], 24, "等軸承交期", "細部設計")
        assert [x.title for x in a.depends_on] == ["需求規格確認"] and "原協作者：離職員" in a.note
        assert [(d.document_id, d.reference) for d in a.documents] == [(did, True)]
        b = t["送審圖面"]
        assert b.status == "in_progress" and b.priority == "high" and "待審查，審查人：陳安" in b.note and "急件" in b.note
        c = t["需求規格確認"]  # 已離職的人做完的工作記在專案負責人名下
        assert (
            c.status == "done" and c.owner.username == "ann" and "原負責人：離職員" in c.note and c.completed_at.date() == TODAY - timedelta(days=30)
        )
        assert t["試車"].hours == 0
        q = t["問題：背隙過大"]
        assert q.project.code == "RT-250" and q.priority == "high" and "【對策】\n重磨凸輪" in q.note
        ecr = {x.title: x for x in db.scalars(select(ChangeRequest))}
        assert set(ecr) == {"設變EC-1", "設變EC-2"} and [d.id for d in ecr["設變EC-1"].documents] == [did]
        assert ecr["設變EC-1"].status.value == "draft" and ecr["設變EC-1"].number.startswith("ECR-") and "舊單號：EC-1" in ecr["設變EC-1"].description
        ot = db.scalars(select(Overtime).order_by(Overtime.start_at)).all()
        assert [x.status for x in ot] == ["pending"] * 2 and ot[0].task_id == a.id and ot[1].end_at - ot[1].start_at == timedelta(hours=5)
        assert [x.day for x in db.scalars(select(LeaveDay))] == [TODAY + timedelta(days=3)]
        assert sorted(x.day for x in db.scalars(select(CalendarDay))) == [TODAY - timedelta(days=300), TODAY + timedelta(days=9)]
        ms = {m.name: (m.start_date, m.end_date) for m in db.scalars(select(ProjectMilestone).where(ProjectMilestone.project_id == p["RT-250"].id))}
        assert list(ms) == ["需求確認", "細部設計", "圖面發行", "設計驗證"]
        f = db.scalars(select(WorkTaskFile)).all()
        assert [(x.task_id, x.name) for x in f] == [(a.id, "心軸檢討.txt")] and get_storage().read_bytes(f[0].key) == "軸承配合".encode()
        d = {x.title: x for x in db.scalars(select(Document).where(Document.id != did))}
        assert {k: (x.doc_type.value, x.state.value) for k, x in d.items()} == {
            "ISO 230-2-2006": ("standard", "obsolete"),
            "ISO 230-2-2014": ("standard", "released"),
            "NSK catalog": ("catalog", "released"),
            "設變紀錄2023": ("other", "released"),
        }  # 設變紀錄不是規範或型錄，不會因此能送雲端
        assert d["ISO 230-2-2014"].attributes == {"標準編號": "ISO 230-2", "年版": "2014", "來源": "舊系統知識庫"}
        # 試匯不發通知、不提醒
        assert db.scalar(select(Notification)) is None
        work_tasks.send_reminders(db)
        overtime.send_reminders(db, TODAY + timedelta(days=30))
        db.flush()
        assert db.scalar(select(Notification)) is None
        assert SECRET not in json.dumps([x.detail for x in db.scalars(select(AuditLog))], default=str)
    api.start(code=409)
    api.user("u-ann", 409, username="ann2")
    pw = api.call("POST", "/passwords")
    assert {x["username"] for x in pw} == {"mgr", "ann", "ben.wu"}
    r = client.post("/api/auth/login", data={"username": "ann", "password": next(x["password"] for x in pw if x["username"] == "ann")})
    client.cookies.clear()
    assert r.status_code == 200 and r.json().get("must_change_password", True)


def test_failure_rolls_back(api, monkeypatch):
    api.upload(sample(TODAY))
    api.everyone()
    before = snapshot()
    with monkeypatch.context() as m:
        m.setattr(run.Core, "calendar", lambda self: 1 / 0)
        info = api.start()
    assert info["status"] == "ready" and info["mode"] == "" and "沒有寫入任何資料" in info["message"]
    assert snapshot() == before
    assert api.start()["status"] == "done"


def test_file_failure_can_retry(api, monkeypatch):
    api.upload(sample(TODAY))
    api.everyone()
    api.pdfs("k1", "k2", "k3")
    real = run._pdf

    def broken(db, imp, bk, r, p, admin):
        if r.legacy_id == "k2":
            raise RuntimeError("disk")
        return real(db, imp, bk, r, p, admin)

    with monkeypatch.context() as m:
        m.setattr(run, "_pdf", broken)
        info = api.start()
    assert info["files_failed"] == 1 and info["files_waiting"] == 0
    assert rows("pdf")["k2"].error == "處理時發生錯誤"
    info = api.call("POST", "/resume")
    assert info["files_failed"] == 0 and info["message"] == ""
    with SessionLocal() as db:  # 重試不會重複匯入
        assert sorted(x.title for x in db.scalars(select(Document))) == ["ISO 230-2-2006", "ISO 230-2-2014", "NSK catalog"]
        assert len(db.scalars(select(WorkTaskFile)).all()) == 1
    api.pdfs("k5")  # 之後才確認的可以補匯入
    assert api.call("POST", "/resume")["files_failed"] == 0
    assert rows("pdf")["k5"].target_id and rows("pdf")["k4"].action == ""


def test_corrupt_pdf_reported(api):
    o = Old(TODAY)
    o.user("u1", "王", "wang")
    o.pdf("k1", "壞檔.pdf", "x", raw=b"not a pdf")
    o.pdf("k2", "JIS B 0401-1-2016.pdf", "JIS B 0401-1:2016")
    api.upload(o)
    api.user("u1", username="wang")
    api.pdfs("k1", "k2")
    info = api.start()
    assert info["files_failed"] == 1 and rows("pdf")["k1"].error == "檔案不是有效的 PDF" and rows("pdf")["k2"].result == "done"
    assert api.c.get(f"/api/legacy/imports/{api.id}/pdfs/k1/preview", headers=api.h).status_code == 422
    r = api.c.get(f"/api/legacy/imports/{api.id}/pdfs/k2/preview", headers=api.h)
    assert r.status_code == 200 and r.content[:2] == b"\xff\xd8"


# ---------------------------------------------------------------- 清除


def test_purge_restores_everything(api, client, admin, make_user):
    """併入現有專案、加新年版到現有規範、對應現有帳號之後清除，原有資料完全不變。"""
    make_user("ann")
    ok(client.post("/api/projects", headers=admin, json={"code": "RT-250", "name": "現有轉台"}), 201)
    with SessionLocal() as db:
        pid = db.scalar(select(Project.id))
        uid = db.scalar(select(User.id).where(User.username == "ann"))
    ok(client.put(f"/api/groups/{api.job}", headers=admin, json={"name": "工程師", "permissions": RD, "member_ids": [uid]}))
    ok(client.post("/api/tasks", headers=admin, json={"title": "原本的工作", "project_id": pid, "owner_id": uid}), 201)
    std = upload(client, admin, number="STD-1", title="ISO 230-2:2006", doc_type="standard")["id"]
    ok(client.post(f"/api/documents/{std}/release", headers=admin))
    files = {p for p in get_storage().root.rglob("*") if p.is_file()}
    before = snapshot()
    api.upload(sample(TODAY))
    api.everyone()
    api.user("u-ann", action="link", user_id=uid)
    api.project("p1", action="merge", project_id=pid)
    k = {x["legacy_id"]: x for x in api.call("GET", "/pdfs")["items"]}
    assert k["k2"]["action"] == "revision" and k["k2"]["document"]["number"] == "STD-1" and k["k1"]["action"] == "existing"
    api.pdfs("k2", "k3")
    assert api.start()["status"] == "done"
    with SessionLocal() as db:
        d = db.get(Document, std)
        assert d.attributes["年版"] == "2014" and d.state.value == "released" and len(d.versions) == 2
        assert db.get(Project, pid).name == "現有轉台" and len(db.scalars(select(WorkTask).where(WorkTask.project_id == pid)).all()) == 6
    assert snapshot() != before
    p = api.call("GET", "/purge")
    assert p["extra"] == [] and {x["label"]: x["count"] for x in p["made"]}["帳號"] == 2
    info = api.purge()
    assert info["status"] == "ready" and info["mode"] == "" and not info["problems"]
    after = snapshot()
    for k, v in before.items():
        assert after[k] == v, k
    left = {p for p in get_storage().root.rglob("*") if p.is_file()} - files
    assert {p.name for p in left} == {"backup.zip"}
    # 對應與 PDF 整理結果還在，可以直接再試匯
    assert api.start()["status"] == "done"


def test_purge_lists_extra_data(api, client):
    api.upload(sample(TODAY))
    api.everyone()
    api.start()
    pw = {x["username"]: x["password"] for x in api.call("POST", "/passwords")}
    h = login(client, "ann", pw["ann"])
    ok(client.post("/api/auth/change-password", headers=h, json={"old_password": pw["ann"], "new_password": "password123"}))
    h = login(client, "ann", "password123")
    with SessionLocal() as db:
        pid = db.scalar(select(Project.id).where(Project.code == "RT-250"))
        ann = db.scalar(select(User.id).where(User.username == "ann"))
    ok(client.post("/api/tasks", headers=h, json={"title": "試用時新增", "project_id": pid}), 201)
    doc = upload(client, h, number="TRY-100", project_id=pid)["id"]
    p = api.call("GET", "/purge")
    assert [(x["label"], x["count"], x["samples"]) for x in p["extra"]] == [("工作", 1, ["試用時新增"])]
    assert ("文件", 1) in [(x["label"], x["count"]) for x in p["loose"]]
    assert "工作 1 筆" in api.purge(409)["detail"]
    api.purge(confirm_extra=True)
    with SessionLocal() as db:
        assert db.scalar(select(WorkTask)) is None and db.scalar(select(Project)) is None
        assert db.get(Document, doc).project_id is None  # 不屬於試匯的文件保留
        u = {x.username: x.is_active for x in db.scalars(select(User))}
        assert u["ann"] is False and "ben.wu" not in u  # 有使用紀錄的停用，其他刪除
    assert not api.get()["problems"]
    api.start()
    with SessionLocal() as db:  # 沿用同一個帳號，不會撞名；舊的試用密碼失效
        a = db.get(User, ann)
        assert a.is_active and a.must_change_password and db.scalar(select(WorkTask).where(WorkTask.owner_id == ann))
    assert client.post("/api/auth/login", data={"username": "ann", "password": "password123"}).status_code == 401


def test_trial_accounts_come_back(api, client, admin):
    """試匯 → 清除 → 換備份並套用整理結果 → 再匯入：帳號要重新啟用，匯入後的對應頁顯示當時的決定。"""
    api.upload(sample(TODAY))
    api.everyone()
    api.start()
    pw = {x["username"]: x["password"] for x in api.call("POST", "/passwords")}
    h = login(client, "ann", pw["ann"])
    ok(client.post("/api/auth/change-password", headers=h, json={"old_password": pw["ann"], "new_password": "password123"}))
    ann = ok(client.get("/api/auth/me", headers=login(client, "ann", "password123")))["id"]
    api.purge(confirm_extra=True)

    def plan_of(lid="u-ann"):
        return next(x for x in api.call("GET", "/users")["items"] if x["legacy_id"] == lid)

    # 不管是套用檔案，或管理員直接選了那個停用帳號，都是重新啟用
    raw = client.get("/api/legacy/choices.json", headers=admin).content
    ok(client.post("/api/legacy/choices", headers=admin, files={"file": ("c.json", raw)}))
    assert (plan_of()["action"], plan_of()["username"]) == ("create", "ann")
    api.user("u-ann", action="link", user_id=ann)
    assert plan_of()["action"] == "create" and "沿用" in plan_of()["notes"][0]
    out = json.loads(client.get("/api/legacy/choices.json", headers=admin).content)["user"]
    assert next(x for x in out if x["legacy_id"] == "u-ann")["action"] == "create"
    ok(client.delete(f"/api/legacy/imports/{api.id}", headers=admin), 204)
    assert not api.upload(sample(TODAY))["problems"]
    before = api.call("GET", "/projects")["items"]
    info = api.start()
    assert info["new_accounts"] == 3
    with SessionLocal() as db:
        assert db.get(User, ann).is_active and db.get(User, ann).must_change_password
    # 帳號與專案都已存在，但頁面仍是當時的決定，不會出現「代號重複」
    assert plan_of()["action"] == "create" and not plan_of()["problem"]
    after = api.call("GET", "/projects")["items"]
    assert [(x["old_code"], x["action"], x["code"], x["problem"]) for x in after] == [(x["old_code"], x["action"], x["code"], "") for x in before]


def test_same_choice_sent_twice(api, admin, monkeypatch):
    """按 Enter 又離開欄位會同時送出兩次：後到的改成更新，不能出錯。"""
    from app.models import LegacyChoice

    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.username == "admin"))
        db.add(LegacyChoice(kind="user", legacy_id="x", data={"action": "skip"}, updated_by_id=u.id))
        db.commit()
        real, first = db.scalar, [True]

        def late(q, *a, **k):  # 第一次查詢時，另一個請求還沒寫入
            return None if first and first.pop() else real(q, *a, **k)

        monkeypatch.setattr(db, "scalar", late)
        run.choose(db, u, "user", "x", {"action": "create", "username": "a"})
        db.commit()
        monkeypatch.undo()
        assert [c.data["action"] for c in db.scalars(select(LegacyChoice))] == ["create"]


def test_linked_to_disabled_account_warns(api, make_user):
    make_user("old.ann", "engineer")
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.username == "old.ann"))
        u.is_active, uid = False, u.id
        db.commit()
    api.upload(sample(TODAY))
    api.everyone()
    api.user("u-ann", action="link", user_id=uid)
    assert any("old.ann 是停用的" in w for w in api.get()["warnings"])


# ---------------------------------------------------------------- 正式匯入與切換後


def test_final_import(api, client):
    api.upload(sample(TODAY))
    api.everyone()
    assert "PDM 備份" in api.start("final", 409)["detail"]
    pdm_backup()
    api.start("trial")
    api.start("final", 409)
    api.purge()
    assert api.start("final")["mode"] == "final"
    with SessionLocal() as db:
        n = {db.get(User, x.user_id).username: x for x in db.scalars(select(Notification))}
        assert set(n) == {"ann", "ben.wu"} and "1 項工作已逾期" in n["ann"].body  # 每人一則
        work_tasks.send_reminders(db)
        db.commit()
        assert len(db.scalars(select(Notification)).all()) == 2  # 匯入當天不會再逐項提醒逾期
    assert "還原" in api.purge(409)["detail"]
    api.call("DELETE", "", 409)
    api.upload(sample(TODAY), code=409)

    # 切換後檢查：t2 被改過、多了一項；自動週報不算
    o = sample(TODAY)
    o.records = [(k, i, {**b, "note": "又改了"}, 2) if i == "t2" else (k, i, b, v) for k, i, b, v in o.records if i != "f4"]
    o.task("t99", "切換後新增", "p1", "u-ann")
    o.report("r9")
    r = api.upload(o, "check")
    assert r["status"] == "ready"
    assert sorted((c["what"], c["title"], c["owner"]) for c in r["changes"]) == [
        ("修改", "心軸設計", "陳安"),
        ("刪除", "EC-4 設變EC-4", "吳本"),
        ("新增", "切換後新增", "陳安"),
    ]
    assert next(c for c in r["changes"] if c["what"] == "修改")["target_id"]
    x = client.get(f"/api/legacy/imports/{r['id']}/reconcile.xlsx", headers=api.h)
    assert load_workbook(io.BytesIO(x.content)).active.max_row == 4
    assert client.post(f"/api/legacy/imports/{r['id']}/start", headers=api.h, json={"mode": "final"}).status_code == 409


def test_check_needs_final(api):
    api.upload(sample(TODAY), "check", 409)


def test_backup_file_cleanup(api):
    api.upload(sample(TODAY))
    api.everyone()
    pdm_backup()
    api.start("final")
    key = f"legacy/{api.id}/backup.zip"
    with SessionLocal() as db:
        assert run.tidy(db) == 0 and get_storage().exists(key)
        db.get(LegacyImport, api.id).created_at = utcnow() - timedelta(days=40)
        db.flush()
        assert run.tidy(db, utcnow() + timedelta(days=31)) == 1 and not get_storage().exists(key)
        db.commit()
    assert not api.get()["has_backup"]
    assert "已經刪除" in api.call("POST", "/resume", 409)["detail"]


def test_reconcile_xlsx(api):
    o = sample(TODAY)
    o.task("t50", "=1+1", "p1", "u-ann")
    api.upload(o)
    r = api.c.get(f"/api/legacy/imports/{api.id}/reconcile.xlsx", headers=api.h)
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["對帳", "每一筆", "專案進度", "不帶入的資料"]
    assert all(x[7].value == "相符" for x in list(wb["對帳"].rows)[1:])
    assert next(c for c in wb["每一筆"]["B"] if c.value == "=1+1").data_type == "s"
    prog = {x["legacy_id"]: x for x in api.call("GET", "/progress")}
    # 權重 40/100；工時 t1 8、t2 24、t3 8、t4 0、t50 8、問題 8
    assert prog["p1"]["old"] == 40 and prog["p1"]["new"] == round(8 / 56 * 100, 1)


# ---------------------------------------------------------------- PDF 整理


def test_pdf_suggestions(api, client, admin):
    from tests.legacy_backup import pdf_bytes

    same = pdf_bytes("JIS B 1518 dynamic load ratings")
    d = ok(
        client.post(
            "/api/documents",
            headers=admin,
            data={"title": "JIS B 1518", "doc_type": "standard", "doc_number": "STD-9"},
            files={"file": ("j.pdf", same, "application/pdf")},
        ),
        201,
    )["id"]
    o = sample(TODAY)
    o.pdf("k6", "copy.pdf", "JIS B 1518 dynamic load ratings", raw=same)
    o.pdf("k7", "old.pdf", "x", status="archived")
    o.pdf("k8", "gone.pdf", "x", raw=None)
    api.upload(o)
    k = {x["legacy_id"]: x for x in api.call("GET", "/pdfs")["items"]}
    assert (k["k1"]["standard_no"], k["k1"]["edition"], k["k1"]["obsolete"]) == ("ISO 230-2", "2006", True) and k["k2"]["obsolete"] is False
    assert k["k3"]["doc_type"] == "catalog" and k["k3"]["maker"] == "NSK"
    assert "scan" in k["k4"]["flags"] and "pending" in k["k4"]["flags"] and k["k5"]["doc_type"] == "other"
    assert k["k6"]["action"] == "existing" and k["k6"]["document_id"] == d and "same_file" in k["k6"]["flags"]
    assert k["k7"]["action"] == "skip" and k["k8"]["action"] == "skip" and "missing" in k["k8"]["flags"]
    assert not any(x["confirmed"] for x in k.values())
    k = {x["legacy_id"]: x for x in api.pdfs("k4", "k3", doc_type="form", title="檢查表")["items"]}
    assert k["k4"]["title"] == k["k3"]["title"] == "檢查表" and k["k4"]["confirmed"]
    k = {x["legacy_id"]: x for x in api.pdfs("k4", reset=True)["items"]}
    assert k["k4"]["title"] == "scan0001" and not k["k4"]["confirmed"]
    k = {x["legacy_id"]: x for x in api.pdfs("k3", action="revision", document_id=None)["items"]}
    assert k["k3"]["problem"] == "請選擇 PDM 的文件" and counts(api.get())["pdf"][1] == 0


# ---------------------------------------------------------------- 整理結果搬到另一台


def test_choices_move_between_hosts(api, client, admin):
    api.upload(sample(TODAY))
    api.everyone()
    api.project("p2", action="create", code="SH-100-1")
    api.pdfs("k1", "k2")
    r = client.get("/api/legacy/choices.json", headers=admin)
    data = r.json()
    assert SECRET not in r.text and {x["job"] for x in data["user"]} == {"主管", "工程師"}
    # 換一台主機：職務的內部編號不同，且少了「主管」這個職務
    with SessionLocal() as db:
        for t in ("legacy_rows", "legacy_choices", "legacy_imports", "group_members"):
            db.execute(Base.metadata.tables[t].delete())
        g = Base.metadata.tables["groups"]
        db.execute(g.delete().where(g.c.name.in_(("主管", "工程師"))))
        db.commit()
    ok(client.post("/api/groups", headers=admin, json={"name": "別的", "permissions": RD}), 201)
    ok(client.post("/api/groups", headers=admin, json={"name": "工程師", "permissions": RD}), 201)

    def load(raw, code=200):
        return ok(client.post("/api/legacy/choices", headers=admin, files={"file": ("c.json", raw)}), code)

    out = load(json.dumps(data).encode())
    assert out["applied"] == {"user": 3, "project": 1, "pdf": 2} and len(out["missing"]) == 1 and "主管" in out["missing"][0]
    load(b"{}", 422)
    load(b"\xff\xfe", 422)
    info = api.upload(sample(TODAY))
    assert info["problems"] == {"user": 1} and counts(info)["pdf"][1] == 2
    assert next(x for x in api.call("GET", "/projects")["items"] if x["legacy_id"] == "p2")["code"] == "SH-100-1"


# ---------------------------------------------------------------- 封存


def test_archive_visibility(api, client, make_user):
    o = sample(TODAY)
    o.task("t30", "私人雜事", "", "u-ann", status="已完成", collaborators=["u-ben"])
    o.attach("a9", "t30", "私人.txt", b"secret", "u-ann")
    api.upload(o)
    empty = ok(client.get("/api/archive", headers=api.h))
    assert empty["available"] is False
    api.everyone()
    api.start()
    pw = {x["username"]: x["password"] for x in api.call("POST", "/passwords")}
    h = {}
    for n, p in pw.items():
        t = login(client, n, p)
        ok(client.post("/api/auth/change-password", headers=t, json={"old_password": p, "new_password": "password123"}))
        h[n] = login(client, n, "password123")
    outsider = make_user("sales")
    ok(
        client.post(
            "/api/groups",
            headers=api.h,
            json={"name": "業務", "permissions": {"inquiry": "edit"}, "member_ids": [ok(client.get("/api/auth/me", headers=outsider))["id"]]},
        ),
        201,
    )
    looker = make_user("look")
    ok(
        client.post(
            "/api/groups",
            headers=api.h,
            json={"name": "現場", "permissions": {"projects": "view"}, "member_ids": [ok(client.get("/api/auth/me", headers=looker))["id"]]},
        ),
        201,
    )

    def titles(who, kind, **q):
        return {x["title"] for x in ok(client.get("/api/archive/items", headers=who, params={"kind": kind, **q}))["items"]}

    assert client.get("/api/archive", headers=outsider).status_code == 403
    assert titles(h["ann"], "task") == {"取消的", "舊案設計", "非專案已完成", "私人雜事"}
    assert titles(h["ben.wu"], "task") == {"取消的", "舊案設計", "私人雜事"}  # 協作的看得到，別人的非專案工作看不到
    assert titles(looker, "task") == {"取消的", "舊案設計"}
    assert titles(looker, "project") == {"RT-170 專案RT-170"} and titles(looker, "form") == {"EC-3 設變EC-3"}
    assert len(ok(client.get("/api/archive/items", headers=h["ann"], params={"kind": "report"}))["items"]) == 2
    assert len(ok(client.get("/api/archive/items", headers=looker, params={"kind": "report"}))["items"]) == 1
    assert len(ok(client.get("/api/archive/items", headers=h["mgr"], params={"kind": "report"}))["items"]) == 3
    assert titles(h["ben.wu"], "overtime") == set() and titles(h["mgr"], "overtime") == {"趕圖"} and titles(h["ann"], "overtime") == {"趕圖"}
    assert titles(h["mgr"], "task", q="舊案") == {"舊案設計"} and titles(h["mgr"], "task", project="p2") == {"取消的"}
    k = {x["key"]: x["count"] for x in ok(client.get("/api/archive", headers=looker))["kinds"]}
    assert k == {"project": 1, "task": 2, "issue": 1, "form": 1, "report": 1, "overtime": 0}
    # 專案 → 工作 → 附件
    p = ok(client.get("/api/archive/items", headers=looker, params={"kind": "project"}))["items"][0]
    d = ok(client.get(f"/api/archive/items/{p['id']}", headers=looker))
    assert {x["title"] for x in d["related"]} == {"舊案設計", "EC-3 設變EC-3"} and d["day"] is not None
    t = ok(client.get(f"/api/archive/items/{next(x['id'] for x in d['related'] if x['kind'] == 'task')}", headers=looker))
    r = client.get(f"/api/archive/files/{t['files'][0]['id']}", headers=looker)
    assert (
        r.content == b"old" and r.headers["content-disposition"].startswith("attachment") and r.headers["content-type"] == "application/octet-stream"
    )
    secret = ok(client.get("/api/archive/items", headers=h["ann"], params={"kind": "task", "q": "私人"}))["items"][0]["id"]
    f = ok(client.get(f"/api/archive/items/{secret}", headers=h["ann"]))["files"][0]["id"]
    assert client.get(f"/api/archive/items/{secret}", headers=looker).status_code == 404
    assert client.get(f"/api/archive/files/{f}", headers=looker).status_code == 404
    assert client.get(f"/api/archive/files/{f}", headers=h["ben.wu"]).content == b"secret"
    assert client.get("/api/archive/items/999999", headers=api.h).status_code == 404
    assert client.get("/api/archive/items", headers=api.h, params={"kind": "user"}).status_code == 422
    assert client.delete(f"/api/archive/items/{p['id']}", headers=api.h).status_code == 405


def test_nas_source(api, client, tmp_path, monkeypatch):
    from app.config import get_settings

    root = tmp_path / "nas"
    (root / "備份").mkdir(parents=True)
    sample(TODAY).build(root / "備份" / "CAMPOWER-9.zip")
    (tmp_path / "secret.zip").write_bytes(b"x")
    monkeypatch.setattr(get_settings(), "import_root", str(root))
    b = ok(client.get("/api/legacy/browse", headers=api.h, params={"path": "備份"}))
    assert [x["name"] for x in b["files"]] == ["CAMPOWER-9.zip"]
    post = lambda p: client.post("/api/legacy/imports", headers=api.h, data={"path": p})  # noqa: E731
    assert post("../secret.zip").status_code == 404 and client.get("/api/legacy/browse", headers=api.h, params={"path": ".."}).status_code == 404
    r = ok(post("備份/CAMPOWER-9.zip"), 201)
    assert r["status"] == "ready" and r["source"] == "mount" and r["size"] > 0
    ok(client.delete(f"/api/legacy/imports/{r['id']}", headers=api.h), 204)
    assert (root / "備份" / "CAMPOWER-9.zip").is_file()  # NAS 的原檔不會被刪


def test_stalled_run_can_continue(api):
    """背景工作在附件途中被中斷：超過 30 分鐘沒有進度就能繼續，不會重複。"""
    api.upload(sample(TODAY))
    api.everyone()
    api.start()
    with SessionLocal() as db:
        imp = db.get(LegacyImport, api.id)
        imp.status, imp.beat_at = "importing", utcnow()
        r = db.scalar(select(LegacyRow).where(LegacyRow.kind == "file", LegacyRow.action == "archive"))
        r.result, r.file_key = "", ""
        db.commit()
    api.call("POST", "/resume", 409)
    with SessionLocal() as db:
        db.get(LegacyImport, api.id).beat_at = utcnow() - timedelta(minutes=31)
        db.commit()
    assert api.get()["stalled"]
    assert api.call("POST", "/resume")["status"] == "done"
    with SessionLocal() as db:
        assert len(db.scalars(select(WorkTaskFile)).all()) == 1 and len(db.scalars(select(DocumentVersion)).all()) == 0

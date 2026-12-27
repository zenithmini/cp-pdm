"""試匯與正式匯入（P108）。

第一步在同一個交易裡寫入人員、專案、工作、變更單與行事曆：全部成功或全部不寫。
第二步附件與 PDF 逐份處理，各自 commit；失敗的記在該列，可以單獨重試。背景工作中斷時從還沒處理的那一份接著做。
"""

import json
import logging
import secrets
from collections import defaultdict
from datetime import date, datetime, timedelta

from sqlalchemy import delete, insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.models import (
    CalendarDay,
    ChangeRequest,
    DocState,
    DocType,
    Document,
    FileObject,
    LeaveDay,
    LegacyChoice,
    LegacyImport,
    LegacyRow,
    Overtime,
    Project,
    ProjectMilestone,
    Role,
    SystemSetting,
    User,
    WorkTask,
    WorkTaskDocument,
    WorkTaskFile,
    utcnow,
    work_task_dependencies,
)
from app.security import hash_password
from app.services import audit, task_files, versioning
from app.services.legacy import pdfs, plan
from app.services.legacy.reader import LegacyError, open_backup
from app.services.notify import notify
from app.storage import get_storage, spool_upload

log = logging.getLogger("pdm.legacy")

MODES = {"trial": "試匯", "final": "正式匯入"}
STALE = timedelta(minutes=30)  # 超過這個時間沒有進度，視為背景工作中斷，可以繼續
BACKUP_HOURS = 26
NEVER = date(9999, 1, 1)  # 試匯的工作不提醒
KEEP_DATES = ("updated_at", "last_reviewed_at", "review_due", "review_reminded_on")  # 加新年版會改到的日期，清除試匯時還原


# ---------------------------------------------------------------- 狀態


def get(db: Session, iid: int) -> LegacyImport:
    imp = db.get(LegacyImport, iid)
    if imp is None:
        raise LegacyError(404, "找不到這次匯入")
    return imp


def stalled(imp: LegacyImport) -> bool:
    beat = imp.beat_at
    beat = beat if beat.tzinfo else beat.replace(tzinfo=utcnow().tzinfo)
    return imp.status in ("reading", "importing") and utcnow() - beat > STALE


def current(db: Session) -> LegacyImport | None:
    """目前已經寫入 PDM 的那一次（試匯或正式）。"""
    return db.scalar(select(LegacyImport).where(LegacyImport.purpose == "import", LegacyImport.mode != "").order_by(LegacyImport.id.desc()))


def final(db: Session) -> LegacyImport | None:
    return db.scalar(select(LegacyImport).where(LegacyImport.mode == "final", LegacyImport.core_done.is_(True)))


def backup_age(db: Session) -> float | None:
    """PDM 最近一次成功備份距今幾小時；沒有紀錄回傳 None。"""
    from app.services.system import BACKUP_KEY, _parse_time

    row = db.get(SystemSetting, BACKUP_KEY)
    t = _parse_time((row.value or {}).get("last_success_at")) if row else None
    return (utcnow() - t).total_seconds() / 3600 if t else None


def blockers(db: Session, imp: LegacyImport, mode: str) -> list[str]:
    """現在還不能匯入的原因。"""
    out = []
    if imp.purpose != "import":
        return ["這份備份是用來做切換後檢查的，不能匯入"]
    other = current(db)
    if other is not None:
        out.append("已經正式匯入，不能再匯入" if other.mode == "final" else "請先清除目前的試匯資料")
    n = (imp.summary or {}).get("problems") or {}
    if n:
        out.append("還有要先處理的項目：" + "、".join(f"{plan.KIND_LABEL[k]} {v} 項" for k, v in n.items()))
    bad = [c["label"] for c in (imp.summary or {}).get("counts", []) if not c["ok"]]
    if bad:
        out.append(f"{'、'.join(bad)}的筆數和舊系統不符，請重新讀取備份")
    if mode == "final":
        age = backup_age(db)
        if age is None or age > BACKUP_HOURS:
            out.append("正式匯入後只能靠還原備份退回，請先完成 PDM 備份" + (f"（最近一次是 {age:.0f} 小時前）" if age else "（還沒有備份紀錄）"))
    return out


def beat(db: Session, imp: LegacyImport, **kw) -> None:
    for k, v in kw.items():
        setattr(imp, k, v)
    imp.beat_at = utcnow()
    db.commit()


# ---------------------------------------------------------------- 讀取備份


def read(imp_id: int) -> None:
    """背景工作：讀取備份、逐筆歸類。讀不出來時把原因寫在 message。"""
    from app.services.legacy import check

    with SessionLocal() as db:
        imp = get(db, imp_id)
        try:
            with open_backup(imp) as bk:
                if imp.purpose == "check":
                    check.compare(db, imp, bk)
                else:
                    plan.load(db, imp, bk)
                    db.flush()
                    plan.decide(plan.Ctx(db, imp))
            beat(db, imp, status="ready", message="")
        except LegacyError as e:
            db.rollback()
            beat(db, get(db, imp_id), status="failed", message=e.detail)
        except Exception:
            log.exception("讀取舊系統備份失敗：%s", imp_id)
            db.rollback()
            beat(db, get(db, imp_id), status="failed", message="讀取失敗，請確認備份檔完整；仍有問題時把這個時間點的系統記錄交給 IT")


# ---------------------------------------------------------------- 開始匯入


def start(db: Session, user: User, imp: LegacyImport, mode: str) -> None:
    if mode not in MODES:
        raise LegacyError(422, "沒有這種匯入方式")
    if imp.status != "ready":
        raise LegacyError(409, "備份還沒有讀取完成，或正在匯入")
    plan.decide(plan.Ctx(db, imp))  # 讀取之後帳號、專案或日期可能變了
    if why := blockers(db, imp, mode):
        db.commit()
        raise LegacyError(409, "；".join(why))
    # 兩個人同時按時只有一個會成功
    n = db.execute(update(LegacyImport).where(LegacyImport.id == imp.id, LegacyImport.status == "ready").values(status="importing")).rowcount
    if not n:
        raise LegacyError(409, "已經開始匯入")
    db.refresh(imp)
    imp.mode, imp.core_done, imp.message, imp.progress, imp.total, imp.beat_at = mode, False, "寫入人員、專案與工作…", 0, 0, utcnow()
    imp.created, imp.finished_at = {}, None
    imp.summary = {**(imp.summary or {}), "by": user.id, "started_at": utcnow().isoformat()}
    audit.log(db, user, "legacy_import_start", "legacy_import", imp.id, mode=MODES[mode], file=imp.name)


def resume(db: Session, user: User, imp: LegacyImport) -> None:
    """繼續中斷的匯入，或重做失敗的附件與 PDF、補匯入後來才確認的 PDF。"""
    if not imp.mode or not imp.core_done and not stalled(imp):
        raise LegacyError(409, "沒有可以繼續的匯入")
    if imp.status == "importing" and not stalled(imp):
        raise LegacyError(409, "還在匯入中")
    if not imp.path:
        raise LegacyError(409, "備份檔已經刪除，不能再補匯入")
    db.execute(update(LegacyRow).where(LegacyRow.import_id == imp.id, LegacyRow.result == "error").values(result="", error=""))
    if imp.core_done:
        ctx = plan.Ctx(db, imp)
        pdfs.decide(ctx)
        imp.summary = {**(imp.summary or {}), "counts": plan.reconcile(ctx)}
    imp.status, imp.message, imp.beat_at = "importing", "繼續匯入…", utcnow()
    imp.summary = {**(imp.summary or {}), "by": user.id}
    audit.log(db, user, "legacy_import_resume", "legacy_import", imp.id, file=imp.name)


def run(imp_id: int) -> None:
    """背景工作。"""
    with SessionLocal() as db:
        imp = get(db, imp_id)
        if imp.status != "importing":
            return
        admin = db.get(User, (imp.summary or {}).get("by") or 0) or imp.created_by
        if not imp.core_done:
            try:
                core(db, imp, admin)
                beat(db, imp, core_done=True, message="匯入附件與 PDF…")
            except Exception as e:
                known = isinstance(e, LegacyError)
                if not known:
                    log.exception("匯入舊系統失敗：%s", imp_id)
                db.rollback()
                why = e.detail if known else "寫入時發生錯誤，沒有寫入任何資料。請把這個時間點的系統記錄交給 IT"
                beat(db, get(db, imp_id), status="ready", mode="", created={}, message=why)
                return
        try:
            files(db, imp, admin)
        except LegacyError as e:
            db.rollback()
            beat(db, get(db, imp_id), status="done", message=f"附件與 PDF 沒有匯入：{e.detail}")
            return
        except Exception:
            log.exception("匯入舊系統附件失敗：%s", imp_id)
            db.rollback()
            beat(db, get(db, imp_id), status="done", message="附件與 PDF 匯入到一半中斷，請按「繼續匯入」")
            return
        bad = db.scalars(select(LegacyRow.id).where(LegacyRow.import_id == imp.id, LegacyRow.result == "error")).all()
        beat(db, imp, status="done", finished_at=utcnow(), message=f"有 {len(bad)} 個檔案沒有匯入成功，可以重試" if bad else "")


# ---------------------------------------------------------------- 第一步：人員、專案、工作


class Core:
    def __init__(self, db: Session, imp: LegacyImport, admin: User):
        self.db, self.imp, self.admin, self.trial = db, imp, admin, imp.mode == "trial"
        self.ctx = plan.decide(plan.Ctx(db, imp))
        if why := (imp.summary or {}).get("problems"):
            raise LegacyError(409, "還有要先處理的項目：" + "、".join(f"{plan.KIND_LABEL[k]} {v} 項" for k, v in why.items()))
        self.made: dict[str, list] = defaultdict(list)
        self.user: dict[str, User] = {}
        self.project: dict[str, Project] = {}
        self.task: dict[str, WorkTask] = {}
        self.tally: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))  # 每位 PDM 使用者的彙整通知

    def done(self, r: LegacyRow, kind: str, obj) -> None:
        r.result, r.error, r.target_type, r.target_id = "done", "", kind, obj.id if obj is not None else None

    def rows(self, kind: str) -> list[LegacyRow]:
        return [r for r in self.ctx.rows[kind].values() if r.action == "import"]

    def who(self, lid: str) -> User:
        return self.user.get(lid) or self.admin

    def run(self) -> None:
        self.users()
        self.projects()
        self.tasks()
        self.issues()
        self.forms()
        self.calendar()
        self.db.execute(
            update(LegacyRow)
            .where(LegacyRow.import_id == self.imp.id, LegacyRow.action.in_(("archive", "skip")), LegacyRow.kind != "file")
            .values(result="done")
        )
        self.db.execute(update(LegacyRow).where(LegacyRow.import_id == self.imp.id, LegacyRow.action == "skip").values(result="done"))
        if not self.trial:
            self.announce()
        n = {k: sum(r.action == "import" for r in self.ctx.rows[k].values()) for k in ("user", "project", "task", "issue", "form")}
        audit.log(
            self.db,
            self.admin,
            "legacy_import",
            "legacy_import",
            self.imp.id,
            mode=MODES[self.imp.mode],
            file=self.imp.name,
            **{plan.KIND_LABEL[k]: v for k, v in n.items()},
        )
        self.imp.created = {k: v for k, v in self.made.items() if v}
        self.imp.summary = {**(self.imp.summary or {}), "applied": self.ctx.snapshot()}

    # ---- 人員

    def users(self) -> None:
        db, ctx = self.db, self.ctx
        for r in self.rows("user"):
            p = ctx.user_plan(r.legacy_id)
            if p["action"] == "link":
                u = ctx.users[p["user_id"]]
            else:
                u = ctx.kept(p)
                if u is not None:  # 上次試匯用過的帳號
                    u.is_active, u.display_name = True, r.title[:128]
                    u.password_hash, u.must_change_password = hash_password(secrets.token_urlsafe(32)), True
                else:
                    # 密碼不沿用：先放一組沒有人知道的，管理員之後按「產生臨時密碼」
                    u = User(
                        username=p["username"],
                        display_name=r.title[:128],
                        role=Role.engineer,
                        must_change_password=True,
                        password_hash=hash_password(secrets.token_urlsafe(32)),
                    )
                    db.add(u)
                db.flush()
                self.made["users"].append(u.id)
                audit.log(db, self.admin, "create", "user", u.id, username=u.username, role=u.role.value, source="舊系統匯入")
            g = ctx.groups.get(p.get("group_id") or 0)
            if g is not None and u.id not in {m.id for m in g.members}:
                g.members = [*g.members, u]
                self.made["group_members"].append([g.id, u.id])
                audit.log(db, self.admin, "assign_job", "group", g.id, name=g.name, users=[u.username], source="舊系統匯入")
            self.user[r.legacy_id] = u
            self.done(r, "user", u)
        db.flush()
        for lid in ctx.rows["user"]:  # 不帶入的人，項目歸接手的人
            to = ctx.takes(lid)
            if lid not in self.user and to in self.user:
                self.user[lid] = self.user[to]

    # ---- 專案與階段

    def projects(self) -> None:
        db, ctx = self.db, self.ctx
        stages: dict[str, dict[str, list]] = defaultdict(lambda: defaultdict(list))
        for r in ctx.rows["task"].values():
            if r.action == "import" and r.parent_id and (x := plan.s(r.body, "stage")):
                stages[r.parent_id][x[:100]] += [d for d in (plan.to_date(r.body.get("start")), plan.to_date(r.body.get("end"))) if d]
        for r in self.rows("project"):
            p, b = ctx.project_plan(r.legacy_id), r.body
            if p["action"] == "merge":
                x = ctx.projects[p["project_id"]]
            else:
                info = [
                    ("開始", plan.s(b, "start")),
                    ("預定結束", plan.s(b, "end")),
                    ("目前階段", plan.s(b, "stage")),
                    ("優先度", plan.s(b, "priority")),
                ]
                lines = ["、".join(f"{k} {v}" for k, v in info if v)]
                if p["code"].strip() != plan.s(b, "code"):
                    lines.append(f"原代號：{plan.s(b, 'code')}")
                owner = ctx.takes(r.owner_id)
                x = Project(
                    code=p["code"].strip(),
                    name=plan.s(b, "name")[:200] or p["code"],
                    owner_id=self.user[owner].id if owner else None,
                    description=plan.join_note(plan.s(b, "description"), [v for v in lines if v]),
                    status=plan.PROJECT_STATUS.get(r.status, "active"),
                    created_at=plan.to_time(b.get("created_at")) or utcnow(),
                )
                db.add(x)
                db.flush()
                self.made["projects"].append(x.id)
            self.project[r.legacy_id] = x
            self.done(r, "project", x)
            have = {m.name for m in db.scalars(select(ProjectMilestone).where(ProjectMilestone.project_id == x.id))}
            names = [n for n in plan.STAGES if n in stages[r.legacy_id]] + [n for n in stages[r.legacy_id] if n not in plan.STAGES]
            for i, name in enumerate([n for n in names if n not in have], len(have)):
                days = stages[r.legacy_id][name]
                end = plan.to_date(b.get("end")) if name == "結案" else None
                m = ProjectMilestone(
                    project_id=x.id,
                    name=name,
                    start_date=min(days, default=None),
                    end_date=max([*days, *([end] if end else [])], default=None),
                    sort=i,
                )
                db.add(m)
                db.flush()
                self.made["project_milestones"].append(m.id)

    # ---- 工作、問題與變更單

    def _task(self, r: LegacyRow, v: dict) -> WorkTask:
        project = self.project.get(v["project"])
        owner = self.who(v["owner"])
        by = project.owner if project is not None and project.owner else (self.admin if project is not None else owner)
        late = v["status"] != "done" and v["due_date"] is not None and v["due_date"] < self.ctx.today
        stage, on = ("overdue_weekly", NEVER) if self.trial else ("overdue_weekly", self.ctx.today) if late else ("", None)
        at = plan.to_time(r.body.get("updated_at")) or utcnow()
        t = WorkTask(
            project_id=project.id if project is not None else None,
            project=project,
            title=v["title"],
            stage=v["stage"],
            owner=owner,
            assigned_by=by,
            start_date=v["start_date"],
            due_date=v["due_date"],
            hours=v["hours"],
            priority=v["priority"],
            status=v["status"],
            blocked=v["blocked"],
            blocked_at=at if v["blocked"] else None,
            completed_at=v["completed_at"] or (at if v["status"] == "done" else None),
            note=v["note"],
            reminded_stage=stage,
            reminded_on=on,
            created_at=plan.to_time(r.body.get("created_at")) or at,
            updated_at=at,
            members=[u for u in {self.who(m).id: self.who(m) for m in v["members"]}.values() if u.id != owner.id],
        )
        if v["links"]:
            latest = self.released
            t.documents = [WorkTaskDocument(document_id=d, baseline_version_id=latest.get(d), reference=True) for d in v["links"].values()]
        self.db.add(t)
        if v["status"] != "done":
            self.tally[owner.id]["overdue" if late else "open"] += 1
        return t

    @property
    def released(self) -> dict[int, int]:
        """圖面 → 最新發行版本。"""
        if not hasattr(self, "_released"):
            from app.models import DocumentVersion

            self._released: dict[int, int] = {}
            ids = [i for i, _, _ in self.ctx.docs.base.values()]
            if ids:
                for d, v in self.db.execute(
                    select(DocumentVersion.document_id, DocumentVersion.id)
                    .where(DocumentVersion.released_at.is_not(None))
                    .order_by(DocumentVersion.id)
                ):
                    self._released[d] = v
        return self._released

    def tasks(self) -> None:
        db, ctx = self.db, self.ctx
        for r in self.rows("task"):
            self.task[r.legacy_id] = self._task(r, ctx.task_spec(r))
        db.flush()
        links = set()
        for r in self.rows("task"):
            t = self.task[r.legacy_id]
            self.made["work_tasks"].append(t.id)
            self.done(r, "task", t)
            for d in plan.lst(r.body, "dependencies"):
                pre = self.task.get(d)
                if pre is not None and pre.id != t.id and pre.project_id == t.project_id:
                    links.add((t.id, pre.id))
        if links:
            db.execute(insert(work_task_dependencies), [{"task_id": a, "depends_on_id": b} for a, b in sorted(links)])

    def issues(self) -> None:
        pairs = [(r, self._task(r, self.ctx.issue_spec(r))) for r in self.rows("issue")]
        self.db.flush()
        for r, t in pairs:
            self.made["work_tasks"].append(t.id)
            self.done(r, "task", t)

    def forms(self) -> None:
        for r in self.rows("form"):
            v = self.ctx.form_spec(r)
            project = self.project.get(v["project"])
            at = plan.to_time(r.body.get("created_at")) or utcnow()
            e = ChangeRequest(
                title=v["title"],
                reason=v["reason"],
                before_text=v["before_text"],
                after_text=v["after_text"],
                description=v["description"],
                project_id=project.id if project is not None else None,
                raised_by=self.who(v["owner"]),
                created_at=at,
                updated_at=plan.to_time(r.body.get("updated_at")) or at,
                documents=list(self.db.scalars(select(Document).where(Document.id.in_(v["links"].values()))).all()) if v["links"] else [],
            )
            self.db.add(e)
            self.db.flush()
            e.number = f"ECR-{e.id:05d}"
            self.made["change_requests"].append(e.id)
            self.tally[e.raised_by_id or self.who(v["owner"]).id]["form"] += 1
            self.done(r, "ecr", e)

    # ---- 假日、請假、加班

    def calendar(self) -> None:
        db = self.db
        for r in self.rows("holiday"):
            db.add(CalendarDay(day=r.day, kind="holiday", name="舊系統假日"))
            self.made["calendar_days"].append(r.day.isoformat())
            r.result = "done"
        have: set = set()
        for r in self.rows("leave"):
            u = self.user[r.owner_id]
            if (u.id, r.day) not in have:
                x = LeaveDay(user_id=u.id, day=r.day)
                db.add(x)
                db.flush()
                self.made["leave_days"].append(x.id)
            have.add((u.id, r.day))
            r.result = "done"
        for r in self.rows("overtime"):
            v = self.ctx.overtime_spec(r)
            u, project, task = self.user[v["owner"]], self.project.get(v["project"]), self.task.get(v["task"])
            o = Overtime(
                user_id=u.id,
                start_at=v["start_at"],
                end_at=v["end_at"],
                break_minutes=v["break_minutes"],
                content=v["content"],
                created_by_id=u.id,
                project_id=project.id if project is not None else None,
                task_id=task.id if task is not None else None,
                reminded_on=NEVER if self.trial else None,
            )
            db.add(o)
            db.flush()
            self.made["overtimes"].append(o.id)
            self.tally[u.id]["overtime"] += 1
            self.done(r, "overtime", o)
        db.flush()

    def announce(self) -> None:
        """正式匯入：每人只收到一則彙整。"""
        word = {"overdue": "項工作已逾期", "open": "項其他未完成的工作", "form": "張設計變更單（ECR 草稿）", "overtime": "筆加班待核准"}
        for uid, n in self.tally.items():
            if u := self.db.get(User, uid):
                lines = "\n".join(f"・{n[k]} {label}" for k, label in word.items() if n[k])
                notify(
                    self.db,
                    [u],
                    "舊系統的資料已搬到 PDM",
                    f"{lines}\n請確認負責人、日期與狀態；舊系統已停用，歷史資料在「舊系統封存」查詢。",
                    "/tasks",
                )


def core(db: Session, imp: LegacyImport, admin: User) -> None:
    Core(db, imp, admin).run()
    db.flush()


# ---------------------------------------------------------------- 第二步：附件與 PDF


def _record(imp: LegacyImport, table: str, *ids) -> None:
    c = json.loads(json.dumps(imp.created or {}))
    c.setdefault(table, []).extend(i for i in ids if i not in c.get(table, []))
    imp.created = c


def files(db: Session, imp: LegacyImport, admin: User) -> None:
    q = select(LegacyRow).where(LegacyRow.import_id == imp.id, LegacyRow.result == "")
    att = [r.id for r in db.scalars(q.where(LegacyRow.kind == "file", LegacyRow.action.in_(("import", "archive"))).order_by(LegacyRow.id))]
    ctx = plan.Ctx(db, imp)
    matcher = pdfs.Matcher(ctx)
    todo = [(r, matcher.plan_of(r)) for r in ctx.rows["pdf"].values() if r.action == "import" and r.result == ""]
    todo.sort(key=lambda x: (pdfs.key(x[1].get("standard_no") or ""), x[1].get("edition") or "", x[0].id))  # 同一標準由舊到新
    docs = [(r.id, p) for r, p in todo]
    beat(db, imp, progress=0, total=len(att) + len(docs))
    if not att and not docs:
        return
    with open_backup(imp) as bk:
        done = 0
        for rid, p in [(i, None) for i in att] + docs:
            r = db.get(LegacyRow, rid)
            made = None
            try:
                made = _pdf(db, imp, bk, r, p, admin) if p is not None else _attachment(db, imp, bk, r)
                r.result, r.error = "done", ""
                done += 1
                beat(db, imp, progress=done)
            except Exception as e:  # noqa: BLE001 — 一份失敗不影響其他的
                db.rollback()
                known = isinstance(e, LegacyError | versioning.VersioningError)
                if not known:
                    log.exception("匯入 %s 失敗", rid)
                r, imp = db.get(LegacyRow, rid), get(db, imp.id)
                r.result, r.error = "error", (getattr(e, "detail", "") or getattr(e, "message", "")) if known else "處理時發生錯誤"
                done += 1
                beat(db, imp, progress=done)
                continue
            if made is not None:
                from app.services.importer import after_commit

                after_commit(made)


def _attachment(db: Session, imp: LegacyImport, bk, r: LegacyRow) -> None:
    path = bk.extract(bk.attachment_name(r.legacy_id))
    name = task_files.clean_name(r.title)
    key = ""
    try:
        if r.action == "archive":
            r.file_key = key = f"legacy/{imp.id}/archive/{r.legacy_id}"
            get_storage().put(key, path, "application/octet-stream")
            return
        parent = db.scalar(select(LegacyRow).where(LegacyRow.import_id == imp.id, LegacyRow.kind == "task", LegacyRow.legacy_id == r.parent_id))
        if parent is None or db.get(WorkTask, parent.target_id or 0) is None:
            raise LegacyError(409, "所屬的工作已經不存在")
        by = db.scalar(select(LegacyRow.target_id).where(LegacyRow.import_id == imp.id, LegacyRow.kind == "user", LegacyRow.legacy_id == r.owner_id))
        key, ctype = task_files.put(parent.target_id, path, name)
        f = WorkTaskFile(
            task_id=parent.target_id,
            key=key,
            name=name,
            ctype=ctype,
            size=path.stat().st_size,
            by_id=by,
            at=plan.to_time(r.body.get("at")) or utcnow(),
        )
        db.add(f)
        db.flush()
        _record(imp, "work_task_files", f.id)
        r.target_type, r.target_id = "task_file", f.id
    except Exception:
        if key:
            get_storage().delete(key)
        raise
    finally:
        path.unlink(missing_ok=True)


def _pdf(db: Session, imp: LegacyImport, bk, r: LegacyRow, p: dict, admin: User):
    """匯入一份 PDF，回傳新增的版本（使用現有文件時是 None）。"""
    if bad := pdfs.problem_of(db, p):
        raise LegacyError(409, bad)
    if p["action"] == "existing":
        r.target_type, r.target_id = "document", p["document_id"]
        return None
    path = bk.extract(bk.pdf_name(r.legacy_id))
    try:
        with open(path, "rb") as f:
            if f.read(5) != b"%PDF-":
                raise LegacyError(422, "檔案不是有效的 PDF")
            f.seek(0)
            tmp, sha, size = spool_upload(f, 1 << 40)
    finally:
        path.unlink(missing_ok=True)
    try:
        if r.body.get("sha256") and sha != r.body["sha256"]:
            raise LegacyError(422, "檔案內容和舊系統登記的不同，可能已損壞")
        known = db.scalar(select(FileObject.id).where(FileObject.sha256 == sha))
        filename = task_files.clean_name(r.body.get("filename") or f"{p['title']}.pdf")
        up = versioning.Upload(path=tmp, sha256=sha, size=size, filename=filename, content_type="application/pdf")
        if p["action"] == "revision":
            doc = db.get(Document, p["document_id"])
            attrs = dict(doc.attributes or {})
            was = {"state": doc.state.value, "attributes": attrs, **{k: v.isoformat() if (v := getattr(doc, k)) else None for k in KEEP_DATES}}
            v = versioning._new_version(
                db,
                doc,
                admin,
                versioning.store_file(db, up),
                filename,
                "application/pdf",
                "由舊系統匯入的新年版",
                revision=versioning.next_revision(doc.revision),
            )
            doc.state = DocState.in_work
            doc.attributes = {**attrs, **_attrs(p)}
            db.flush()
            audit.log(db, admin, "import_revision", "document", doc.id, number=doc.full_number, version=v.label)
            versioning.release(db, doc, admin, action="import_release")
            _record(imp, "document_versions", v.id)
            _record(imp, "_revisions", [doc.id, was])
        else:
            doc = versioning.create_document(
                db,
                admin,
                title=p["title"].strip()[:255],
                doc_type=DocType(p["doc_type"]),
                upload=up,
                description=plan.s(r.body, "scope"),
                attributes={**_attrs(p), "來源": "舊系統知識庫"},
                comment="由舊系統匯入",
                numbering_mode="import",
            )
            versioning.release(db, doc, admin, action="import_release")
            if p.get("obsolete"):
                versioning.obsolete(db, doc, admin)
            v = doc.latest_version
            _record(imp, "documents", doc.id)
        if known is None:
            _record(imp, "file_objects", v.file_id or v.file.id)
        r.target_type, r.target_id = "document", doc.id
        return v
    finally:
        tmp.unlink(missing_ok=True)


def _attrs(p: dict) -> dict:
    pairs = (("標準編號", p.get("standard_no") if p.get("doc_type") == "standard" else ""), ("年版", p.get("edition")), ("廠牌", p.get("maker")))
    return {k: v.strip() for k, v in pairs if v and v.strip()}


# ---------------------------------------------------------------- 臨時密碼、結束


def passwords(db: Session, user: User, imp: LegacyImport) -> list[dict]:
    """幫匯入時建立、還沒登入過的本機帳號產生臨時密碼；只在這次回應出現一次。"""
    from app.api.users import TEMP_PASSWORD_CHARS

    out = []
    for u in db.scalars(select(User).where(User.id.in_((imp.created or {}).get("users", []))).order_by(User.username)):
        if u.auth_source != "local" or not u.must_change_password or not u.is_active or u.id == user.id:
            continue
        temp = "".join(secrets.choice(TEMP_PASSWORD_CHARS) for _ in range(10))
        u.password_hash = hash_password(temp)
        audit.log(db, user, "reset_password", "user", u.id, username=u.username)
        out.append({"username": u.username, "display_name": u.display_name, "password": temp})
    return out


def drop_backup(db: Session, user: User | None, imp: LegacyImport) -> str:
    """刪除備份檔（含個人資料）。NAS 上的原檔由管理員自行刪除，這裡只清除路徑。回傳要刪的儲存位置。"""
    key = imp.path if imp.source == "upload" else ""
    imp.path = ""
    audit.log(db, user, "legacy_backup_delete", "legacy_import", imp.id, file=imp.name)
    return key


def tidy(db: Session, now: datetime | None = None) -> int:
    """每日排程：正式匯入或檢查完成 30 天後，刪除上傳的備份檔。"""
    limit = (now or utcnow()) - timedelta(days=30)
    n = 0
    for imp in db.scalars(select(LegacyImport).where(LegacyImport.path != "", LegacyImport.source == "upload", LegacyImport.created_at < limit)):
        end = imp.finished_at or imp.created_at
        end = end if end.tzinfo else end.replace(tzinfo=utcnow().tzinfo)
        if (imp.mode == "final" and imp.status == "done" or imp.purpose == "check" or imp.status == "failed") and end < limit:
            get_storage().delete(drop_backup(db, None, imp))
            n += 1
    return n


def remove(db: Session, user: User, imp: LegacyImport) -> list[str]:
    """刪除這次讀取（還沒匯入，或已清除試匯）。確認過的對應保留。回傳要刪的檔案。"""
    if imp.mode:
        raise LegacyError(409, "已經正式匯入，不能刪除" if imp.mode == "final" else "請先清除試匯")
    if imp.status in ("reading", "importing") and not stalled(imp):
        raise LegacyError(409, "還在處理中")
    keys = [k for k in db.scalars(select(LegacyRow.file_key).where(LegacyRow.import_id == imp.id, LegacyRow.file_key != ""))]
    if imp.path and imp.source == "upload":
        keys.append(imp.path)
    audit.log(db, user, "legacy_import_delete", "legacy_import", imp.id, file=imp.name)
    db.execute(delete(LegacyRow).where(LegacyRow.import_id == imp.id))
    db.delete(imp)
    db.flush()
    return keys


def choose(db: Session, user: User, kind: str, lid: str, data: dict | None) -> None:
    """記住管理員的決定；data 是 None 時改回系統建議。"""
    q = select(LegacyChoice).where(LegacyChoice.kind == kind, LegacyChoice.legacy_id == lid)
    c = db.scalar(q)
    if c is None and data is not None:
        try:
            with db.begin_nested():
                db.add(LegacyChoice(kind=kind, legacy_id=lid, data=data, updated_by_id=user.id))
            return
        except IntegrityError:  # 同時送出兩次（例如按 Enter 又點到別處），另一個先寫入了
            c = db.scalar(q)
    if c is None:
        return
    # 清除試匯時留下的帳號要一直記得，否則再次匯入會撞名
    keep = {"kept_user_id": c.data["kept_user_id"]} if kind == "user" and "kept_user_id" in (c.data or {}) else {}
    if data is None and not keep:
        db.delete(c)
    else:
        c.data, c.updated_by_id = {**(data or {}), **keep}, user.id
    db.flush()

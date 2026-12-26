"""設計工時與專案成本（P43）。

- 工程師依日期填工時：專案、作業類別、時數（0.25 小時為單位），可選填文件、交付項目、ECN
- 同一人同一天合計不超過每日上限；超過鎖定天數的工時只有管理員能改
- 專案摘要對照專案與各階段的預算工時，依類別、人員、文件統計；成本＝時數 × 時薪，只有管理員看得到
- 每週提醒上週工時不足的人
"""

import io
import statistics
from collections import defaultdict
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    ChangeNotice,
    Deliverable,
    DocType,
    Document,
    Project,
    ProjectMilestone,
    Role,
    SystemSetting,
    TimesheetEntry,
    User,
    WorkTask,
)
from app.services import audit, pdf_brand
from app.services.notify import notify
from app.services.versioning import VersioningError

KEY = "timesheet_settings"
REMINDED_KEY = "timesheet_reminded"
DEFAULT_ACTIVITIES = ["設計", "繪圖", "計算", "審查", "設計變更", "會議", "現場", "其他"]
CHANGE_ACTIVITY = "設計變更"
DEFAULTS = {"activities": DEFAULT_ACTIVITIES, "daily_max": 12.0, "lock_days": 14, "default_rate": None, "remind_below": 0.0}
NO_MILESTONE = "（未分階段）"
DOC_TYPE_LABEL = {"model_3d": "3D 模型", "drawing_2d": "2D 圖面", "calculation": "計算書", "standard": "設計規範", "form": "表單",
                  "catalog": "型錄", "other": "其他"}
MAX_WEEKS = 26


def fail(status: int, message: str):
    raise VersioningError(status, message)


def today() -> date:
    from app.services import reports

    return reports.today()


def week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _h(x: float) -> float:
    return round(float(x or 0), 2)


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = dict(row.value) if row else {}
    acts = v.get("activities")
    if not isinstance(acts, list) or not acts:
        acts = list(DEFAULT_ACTIVITIES)
    rate = v.get("default_rate")
    return {
        "activities": [str(a) for a in acts],
        "daily_max": float(v.get("daily_max", DEFAULTS["daily_max"])),
        "lock_days": int(v.get("lock_days", DEFAULTS["lock_days"])),
        "default_rate": float(rate) if rate not in (None, "") else None,
        "remind_below": float(v.get("remind_below", DEFAULTS["remind_below"])),
    }


def _num(v, label: str, lo: float, hi: float, allow_none: bool = False) -> float | None:
    if v is None or v == "":
        if allow_none:
            return None
        fail(422, f"請填寫{label}")
    try:
        x = float(v)
    except (TypeError, ValueError):
        fail(422, f"{label}必須是數字")
    if not lo <= x <= hi:
        fail(422, f"{label}要在 {lo:g}～{hi:g} 之間")
    return x


def save_config(db: Session, value: dict, user: User) -> dict:
    value = value or {}
    acts, seen = [], set()
    for a in value.get("activities") or []:
        a = str(a or "").strip()[:32]
        if a and a not in seen:
            seen.add(a)
            acts.append(a)
    if not acts:
        fail(422, "至少要有一個作業類別")
    if len(acts) > 30:
        fail(422, "作業類別最多 30 個")
    cfg = {
        "activities": acts,
        "daily_max": _num(value.get("daily_max", 12), "每日上限", 1, 24),
        "lock_days": int(_num(value.get("lock_days", 14), "鎖定天數", 0, 365)),
        "default_rate": _num(value.get("default_rate"), "預設時薪", 0, 100000, allow_none=True),
        "remind_below": _num(value.get("remind_below", 0), "週提醒門檻", 0, 80),
    }
    row = db.get(SystemSetting, KEY)
    if row:
        row.value = cfg
    else:
        db.add(SystemSetting(key=KEY, value=cfg))
    audit.log(db, user, "timesheet_settings", "system", None, daily_max=cfg["daily_max"], lock_days=cfg["lock_days"],
              activities=len(acts), remind_below=cfg["remind_below"])
    db.flush()
    return cfg


def rate_of(u: User, cfg: dict) -> float | None:
    return u.hourly_rate if u.hourly_rate is not None else cfg["default_rate"]


def set_rate(db: Session, target: User, value, admin: User) -> None:
    target.hourly_rate = _num(value, "時薪", 0, 100000, allow_none=True)
    db.flush()
    audit.log(db, admin, "timesheet_rate", "user", target.id, username=target.username)


def rates(db: Session) -> list[dict]:
    cfg = get_config(db)
    return [{"user_id": u.id, "username": u.username, "display_name": u.display_name, "hourly_rate": u.hourly_rate,
             "effective_rate": rate_of(u, cfg)}
            for u in db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.display_name))]


# ---------------------------------------------------------------- 輸出


def _options():
    return (
        selectinload(TimesheetEntry.user),
        selectinload(TimesheetEntry.project),
        selectinload(TimesheetEntry.document).selectinload(Document.versions),
        selectinload(TimesheetEntry.deliverable),
        selectinload(TimesheetEntry.task),
        selectinload(TimesheetEntry.change_notice),
    )


def load(db: Session, eid: int) -> TimesheetEntry:
    e = db.scalar(select(TimesheetEntry).where(TimesheetEntry.id == eid).options(*_options()))
    if not e:
        fail(404, "找不到這筆工時")
    return e


def locked(d: date, cfg: dict) -> bool:
    return cfg["lock_days"] > 0 and (today() - d).days > cfg["lock_days"]


def can_edit(e: TimesheetEntry, user: User, cfg: dict) -> bool:
    if user.role == Role.admin:
        return True
    return user.role != Role.viewer and user.id == e.user_id and not locked(e.work_date, cfg)


def _doc(d: Document | None) -> dict | None:
    return {"id": d.id, "full_number": d.full_number, "title": d.title, "doc_type": d.doc_type.value} if d else None


def entry_out(e: TimesheetEntry, user: User | None = None, cfg: dict | None = None) -> dict:
    out = {
        "id": e.id,
        "user": {"id": e.user.id, "display_name": e.user.display_name},
        "work_date": e.work_date.isoformat(),
        "project": {"id": e.project.id, "code": e.project.code, "name": e.project.name},
        "activity": e.activity,
        "hours": e.hours,
        "document": _doc(e.document),
        "deliverable": {"id": e.deliverable.id, "title": e.deliverable.title, "milestone": e.deliverable.milestone} if e.deliverable else None,
        "task": {"id": e.task.id, "title": e.task.title} if e.task else None,
        "change_notice": {"id": e.change_notice.id, "number": e.change_notice.number, "title": e.change_notice.title} if e.change_notice else None,
        "note": e.note,
    }
    if user is not None and cfg is not None:
        out["can_edit"] = can_edit(e, user, cfg)
    return out


# ---------------------------------------------------------------- 填報


def _date(v) -> date:
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v or "")[:10])
    except ValueError:
        fail(422, "日期格式不正確")


def clean(db: Session, actor: User, data: dict, entry: TimesheetEntry | None = None) -> dict:
    cfg = get_config(db)
    admin = actor.role == Role.admin
    base = {} if entry is None else {k: getattr(entry, k) for k in ("user_id", "work_date", "project_id", "activity", "hours", "document_id",
                                                                     "deliverable_id", "change_notice_id", "task_id", "note")}
    v = dict(base)
    v.update({k: data[k] for k in data if k in ("work_date", "project_id", "activity", "hours", "document_id", "deliverable_id",
                                                 "change_notice_id", "task_id", "note")})
    if entry is None:
        v["user_id"] = data.get("user_id") or actor.id
        if v["user_id"] != actor.id:
            if not admin:
                fail(403, "只能填自己的工時")
            u = db.get(User, v["user_id"])
            if not u or not u.is_active:
                fail(404, "找不到人員")
    d = _date(v.get("work_date"))
    if d > today():
        fail(422, "不能填未來日期的工時")
    if not admin and locked(d, cfg):
        fail(422, f"超過 {cfg['lock_days']} 天的工時已鎖定，請找管理員修改")
    v["work_date"] = d
    try:
        hours = float(v.get("hours"))
    except (TypeError, ValueError):
        fail(422, "請填寫時數")
    if hours <= 0 or abs(hours * 4 - round(hours * 4)) > 1e-6:
        fail(422, "時數以 0.25 小時為單位，且要大於 0")
    v["hours"] = round(hours * 4) / 4
    acts = cfg["activities"]
    v["activity"] = (v.get("activity") or "").strip() or acts[0]
    if v["activity"] not in acts and not (entry and entry.activity == v["activity"]):
        fail(422, f"不認得的作業類別「{v['activity']}」，可用：{'、'.join(acts)}")
    doc = None
    if v.get("document_id"):
        doc = db.get(Document, v["document_id"])
        if not doc:
            fail(404, "找不到文件")
        if not v.get("project_id"):
            v["project_id"] = doc.project_id
    else:
        v["document_id"] = None
    task = None
    if v.get("task_id"):
        task = db.get(WorkTask, v["task_id"])
        if not task or task.project_id is None:
            fail(404, "找不到專案工作")
        if not v.get("project_id"):
            v["project_id"] = task.project_id
    else:
        v["task_id"] = None
    if not v.get("project_id"):
        fail(422, "請選擇專案")
    if not db.get(Project, v["project_id"]):
        fail(404, "找不到專案")
    if v.get("deliverable_id"):
        dl = db.get(Deliverable, v["deliverable_id"])
        if not dl:
            fail(404, "找不到交付項目")
        if dl.project_id != v["project_id"]:
            fail(422, "交付項目不屬於這個專案")
    else:
        v["deliverable_id"] = None
    if task and task.project_id != v["project_id"]:
        fail(422, "工作不屬於這個專案")
    if v.get("change_notice_id"):
        if not db.get(ChangeNotice, v["change_notice_id"]):
            fail(404, "找不到 ECN")
    else:
        v["change_notice_id"] = None
    v["note"] = str(v.get("note") or "").strip()[:1000]
    others = db.scalars(select(TimesheetEntry.hours).where(TimesheetEntry.user_id == v["user_id"], TimesheetEntry.work_date == d,
                                                           TimesheetEntry.id != (entry.id if entry else 0))).all()
    total = sum(others) + v["hours"]
    if total > cfg["daily_max"] + 1e-9:
        fail(422, f"{d.isoformat()} 合計 {total:g} 小時，超過每日上限 {cfg['daily_max']:g} 小時")
    return v


def create(db: Session, actor: User, data: dict) -> TimesheetEntry:
    if actor.role == Role.viewer:
        fail(403, "檢視者不能填工時")
    v = clean(db, actor, data)
    e = TimesheetEntry(**v)
    db.add(e)
    db.flush()
    audit.log(db, actor, "timesheet_create", "timesheet", e.id, date=e.work_date.isoformat(), hours=e.hours, project_id=e.project_id,
              user_id=e.user_id if e.user_id != actor.id else None)
    return e


def update(db: Session, e: TimesheetEntry, actor: User, data: dict) -> None:
    cfg = get_config(db)
    if actor.role != Role.admin and actor.id != e.user_id:
        fail(403, "只能修改自己的工時")
    if not can_edit(e, actor, cfg):
        fail(422, f"超過 {cfg['lock_days']} 天的工時已鎖定，請找管理員修改")
    v = clean(db, actor, data, e)
    for k, val in v.items():
        setattr(e, k, val)
    db.flush()
    audit.log(db, actor, "timesheet_update", "timesheet", e.id, date=e.work_date.isoformat(), hours=e.hours)


def delete(db: Session, e: TimesheetEntry, actor: User) -> None:
    cfg = get_config(db)
    if actor.role != Role.admin and actor.id != e.user_id:
        fail(403, "只能刪除自己的工時")
    if not can_edit(e, actor, cfg):
        fail(422, f"超過 {cfg['lock_days']} 天的工時已鎖定，請找管理員修改")
    audit.log(db, actor, "timesheet_delete", "timesheet", e.id, date=e.work_date.isoformat(), hours=e.hours)
    db.delete(e)
    db.flush()


# ---------------------------------------------------------------- 週資料與清單


def query(db: Session, *, start: date | None = None, end: date | None = None, project_id: int | None = None,
          user_id: int | None = None, activity: str = "", document_id: int | None = None,
          change_notice_id: int | None = None) -> list[TimesheetEntry]:
    stmt = select(TimesheetEntry).options(*_options())
    if start:
        stmt = stmt.where(TimesheetEntry.work_date >= start)
    if end:
        stmt = stmt.where(TimesheetEntry.work_date <= end)
    if project_id:
        stmt = stmt.where(TimesheetEntry.project_id == project_id)
    if user_id:
        stmt = stmt.where(TimesheetEntry.user_id == user_id)
    if activity:
        stmt = stmt.where(TimesheetEntry.activity == activity)
    if document_id:
        stmt = stmt.where(TimesheetEntry.document_id == document_id)
    if change_notice_id:
        stmt = stmt.where(TimesheetEntry.change_notice_id == change_notice_id)
    return list(db.scalars(stmt.order_by(TimesheetEntry.work_date, TimesheetEntry.id)).all())


def _combo_key(e: TimesheetEntry):
    return (e.project_id, e.activity, e.document_id, e.deliverable_id, e.task_id, e.change_notice_id)


def week(db: Session, viewer: User, user_id: int, start: date | None = None) -> dict:
    cfg = get_config(db)
    s = week_start(start or today())
    days = [s + timedelta(days=i) for i in range(7)]
    rows = query(db, start=s, end=days[-1], user_id=user_id)
    per = defaultdict(float)
    for e in rows:
        per[e.work_date] += e.hours
    prev = query(db, start=s - timedelta(days=7), end=s - timedelta(days=1), user_id=user_id)
    combos: dict = {}
    for e in prev:
        c = combos.setdefault(_combo_key(e), {"entry": e, "hours": 0.0})
        c["hours"] += e.hours
    suggestions = []
    for c in sorted(combos.values(), key=lambda x: -x["hours"])[:15]:
        o = entry_out(c["entry"])
        keys = ("project", "activity", "document", "deliverable", "task", "change_notice")
        suggestions.append({k: o[k] for k in keys} | {"last_week_hours": _h(c["hours"])})
    u = db.get(User, user_id)
    return {
        "user": {"id": u.id, "display_name": u.display_name},
        "start": s.isoformat(),
        "days": [{"date": d.isoformat(), "hours": _h(per[d]), "over": per[d] > cfg["daily_max"] + 1e-9, "locked": locked(d, cfg),
                  "future": d > today()} for d in days],
        "total": _h(sum(per.values())),
        "entries": [entry_out(e, viewer, cfg) for e in rows],
        "suggestions": suggestions,
        "config": {"activities": cfg["activities"], "daily_max": cfg["daily_max"], "lock_days": cfg["lock_days"]},
    }


# ---------------------------------------------------------------- 統計


def _bucket(rows, key, label) -> list[dict]:
    agg: dict = {}
    for e in rows:
        k = key(e)
        if k is None:
            continue
        b = agg.setdefault(k, {**label(e), "hours": 0.0})
        b["hours"] += e.hours
    return sorted(({**b, "hours": _h(b["hours"])} for b in agg.values()), key=lambda x: -x["hours"])


def _usage(hours: float, budget: float | None) -> float | None:
    return round(hours / budget * 100, 1) if budget else None


def _is_change(e: TimesheetEntry) -> bool:
    return e.activity == CHANGE_ACTIVITY or e.change_notice_id is not None


def project_summary(db: Session, project: Project, viewer: User) -> dict:
    cfg = get_config(db)
    admin = viewer.role == Role.admin
    rows = query(db, project_id=project.id)
    total = sum(e.hours for e in rows)
    ms = db.scalars(select(ProjectMilestone).where(ProjectMilestone.project_id == project.id)
                    .order_by(ProjectMilestone.sort, ProjectMilestone.id)).all()
    by_ms: dict = {m.name: {"id": m.id, "name": m.name, "budget_hours": m.budget_hours, "hours": 0.0, "cost": 0.0} for m in ms}

    def cost(e):
        r = rate_of(e.user, cfg)
        return e.hours * r if r is not None else None

    no_rate = 0.0
    for e in rows:
        name = (e.deliverable.milestone if e.deliverable else "") or (e.task.stage if e.task else "") or NO_MILESTONE
        b = by_ms.setdefault(name, {"id": None, "name": name, "budget_hours": None, "hours": 0.0, "cost": 0.0})
        b["hours"] += e.hours
        c = cost(e)
        if c is None:
            no_rate += e.hours
        else:
            b["cost"] += c
    milestones = []
    for b in by_ms.values():
        if b["name"] == NO_MILESTONE and not b["hours"]:
            continue
        row = {"id": b["id"], "name": b["name"], "budget_hours": b["budget_hours"], "hours": _h(b["hours"]),
               "usage": _usage(b["hours"], b["budget_hours"])}
        if admin:
            row["cost"] = round(b["cost"])
        milestones.append(row)
    milestones.sort(key=lambda x: x["name"] == NO_MILESTONE)
    by_user = _bucket(rows, lambda e: e.user_id, lambda e: {"user_id": e.user.id, "display_name": e.user.display_name})
    if admin:
        users = {e.user_id: e.user for e in rows}
        for b in by_user:
            r = rate_of(users[b["user_id"]], cfg)
            b["rate"] = r
            b["cost"] = round(b["hours"] * r) if r is not None else None
    out = {
        "project": {"id": project.id, "code": project.code, "name": project.name},
        "total_hours": _h(total),
        "budget_hours": project.budget_hours,
        "usage": _usage(total, project.budget_hours),
        "change_hours": _h(sum(e.hours for e in rows if _is_change(e))),
        "entries": len(rows),
        "people": len({e.user_id for e in rows}),
        "milestones": milestones,
        "activities": _bucket(rows, lambda e: e.activity, lambda e: {"activity": e.activity}),
        "users": by_user,
        "documents": _bucket(rows, lambda e: e.document_id, lambda e: {
            "document_id": e.document.id, "full_number": e.document.full_number, "title": e.document.title,
            "doc_type": e.document.doc_type.value, "released": e.document.latest_released_version is not None}),
        "is_admin": admin,
    }
    if admin:
        out["cost"] = round(sum(c for c in (cost(e) for e in rows) if c is not None))
        out["hours_without_rate"] = _h(no_rate)
    return out


def set_budget(db: Session, project: Project, user: User, data: dict) -> None:
    if "budget_hours" in data:
        project.budget_hours = _num(data.get("budget_hours"), "專案預算工時", 0, 1000000, allow_none=True)
    for m in data.get("milestones") or []:
        ms = db.get(ProjectMilestone, m.get("id"))
        if not ms or ms.project_id != project.id:
            fail(404, "找不到這個專案的階段")
        ms.budget_hours = _num(m.get("budget_hours"), f"「{ms.name}」預算工時", 0, 1000000, allow_none=True)
    db.flush()
    audit.log(db, user, "project_budget", "project", project.id, code=project.code, budget_hours=project.budget_hours)


def _median(xs: list[float]) -> float:
    return _h(statistics.median(xs)) if xs else 0.0


def stats(db: Session, viewer: User, start: date, end: date, project_id: int | None = None) -> dict:
    rows = query(db, start=start, end=end, project_id=project_id)
    all_rows = query(db, project_id=project_id)
    totals = defaultdict(float)
    for e in all_rows:
        totals[e.project_id] += e.hours
    projects = {}
    for e in rows:
        p = projects.setdefault(e.project_id, {"project": {"id": e.project.id, "code": e.project.code, "name": e.project.name},
                                               "hours": 0.0, "budget_hours": e.project.budget_hours})
        p["hours"] += e.hours
    proj_out = []
    for pid, p in projects.items():
        t = totals[pid]
        proj_out.append({**p, "hours": _h(p["hours"]), "total_hours": _h(t), "usage": _usage(t, p["budget_hours"])})
    proj_out.sort(key=lambda x: -x["hours"])
    # 每張圖平均工時：已發行文件、全部期間
    per_doc: dict = {}
    for e in all_rows:
        d = e.document
        if d is None or d.latest_released_version is None:
            continue
        x = per_doc.setdefault(d.id, {"doc": d, "hours": 0.0})
        x["hours"] += e.hours
    groups = defaultdict(list)
    for x in per_doc.values():
        groups[x["doc"].doc_type.value].append(x["hours"])
    order = [t.value for t in DocType]
    per_type = [{"doc_type": t, "label": DOC_TYPE_LABEL.get(t, t), "documents": len(groups[t]), "average": _h(sum(groups[t]) / len(groups[t])),
                 "median": _median(groups[t]), "max": _h(max(groups[t]))} for t in sorted(groups, key=order.index)]
    top_docs = [{"document_id": x["doc"].id, "full_number": x["doc"].full_number, "title": x["doc"].title,
                 "doc_type": x["doc"].doc_type.value, "hours": _h(x["hours"])}
                for x in sorted(per_doc.values(), key=lambda x: -x["hours"])[:10]]
    ecns = _bucket(rows, lambda e: e.change_notice_id, lambda e: {"id": e.change_notice.id, "number": e.change_notice.number,
                                                                    "title": e.change_notice.title})[:20]
    total = sum(e.hours for e in rows)
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "total_hours": _h(total),
        "change_hours": _h(sum(e.hours for e in rows if _is_change(e))),
        "people": len({e.user_id for e in rows}),
        "projects": proj_out,
        "activities": _bucket(rows, lambda e: e.activity, lambda e: {"activity": e.activity}),
        "per_type": per_type,
        "top_documents": top_docs,
        "ecns": ecns,
    }


def _team_users(db: Session, with_hours: set[int] | None = None) -> list[User]:
    """工程師；管理員只在有填工時時列入（管理員帳號通常不畫圖）。"""
    users = db.scalars(select(User).where(User.is_active.is_(True), User.role != Role.viewer, User.pending_approval.is_(False))
                       .order_by(User.display_name)).all()
    return [u for u in users if u.role == Role.engineer or (with_hours and u.id in with_hours)]


def missing(db: Session, now: date | None = None) -> dict:
    cfg = get_config(db)
    now = now or today()
    s = week_start(now) - timedelta(days=7)
    e = s + timedelta(days=6)
    per = defaultdict(float)
    for x in query(db, start=s, end=e):
        per[x.user_id] += x.hours
    threshold = cfg["remind_below"]
    items = [{"user_id": u.id, "display_name": u.display_name, "hours": _h(per[u.id])} for u in _team_users(db)
             if (per[u.id] < threshold if threshold > 0 else per[u.id] == 0)]
    return {"week_start": s.isoformat(), "week_end": e.isoformat(), "threshold": threshold, "items": items}


def team(db: Session, weeks: int = 8, end: date | None = None) -> dict:
    weeks = max(1, min(weeks, MAX_WEEKS))
    last = week_start(end or today())
    starts = [last - timedelta(days=7 * i) for i in range(weeks - 1, -1, -1)]
    rows = query(db, start=starts[0], end=last + timedelta(days=6))
    per = defaultdict(float)
    for e in rows:
        per[(e.user_id, week_start(e.work_date))] += e.hours
    users = _team_users(db, {e.user_id for e in rows})
    return {
        "weeks": [s.isoformat() for s in starts],
        "rows": [{"user_id": u.id, "display_name": u.display_name, "hours": [_h(per[(u.id, s)]) for s in starts],
                  "total": _h(sum(per[(u.id, s)] for s in starts))} for u in users],
        "missing": missing(db),
    }


def send_reminders(db: Session, now: date | None = None) -> dict:
    cfg = get_config(db)
    if cfg["remind_below"] <= 0:
        return {"timesheet_reminded": 0}
    m = missing(db, now)
    row = db.get(SystemSetting, REMINDED_KEY)
    if row and (row.value or {}).get("week") == m["week_start"]:
        return {"timesheet_reminded": 0}
    for x in m["items"]:
        u = db.get(User, x["user_id"])
        notify(db, [u], f"上週工時只填了 {x['hours']:g} 小時",
               f"{m['week_start']}～{m['week_end']} 的設計工時合計 {x['hours']:g} 小時，低於 {cfg['remind_below']:g} 小時，請補填",
               f"/timesheets?start={m['week_start']}")
    value = {"week": m["week_start"]}
    if row:
        row.value = value
    else:
        db.add(SystemSetting(key=REMINDED_KEY, value=value))
    db.flush()
    return {"timesheet_reminded": len(m["items"])}


def _by_user(rows) -> list[dict]:
    return _bucket(rows, lambda e: e.user_id, lambda e: {"user_id": e.user.id, "display_name": e.user.display_name})


def doc_hours(db: Session, doc: Document) -> dict:
    rows = query(db, document_id=doc.id)
    return {"total_hours": _h(sum(e.hours for e in rows)), "users": _by_user(rows),
            "activities": _bucket(rows, lambda e: e.activity, lambda e: {"activity": e.activity})}


def ecn_hours(db: Session, ecn: ChangeNotice) -> dict:
    rows = query(db, change_notice_id=ecn.id)
    return {"total_hours": _h(sum(e.hours for e in rows)), "users": _by_user(rows),
            "activities": _bucket(rows, lambda e: e.activity, lambda e: {"activity": e.activity})}


# ---------------------------------------------------------------- Excel


def _sheet(wb, title, header, rows, widths, first=False):
    from openpyxl.styles import Font, PatternFill

    ws = wb.active if first else wb.create_sheet(title)
    ws.title = title
    ws.append(header)
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor=pdf_brand.XLSX_HEAD)
    for r in rows:
        ws.append(r)
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = w
    ws.freeze_panes = "A2"
    return ws


def export_entries(db: Session, rows: list[TimesheetEntry], admin: bool) -> bytes:
    from openpyxl import Workbook

    cfg = get_config(db)
    wb = Workbook()
    header = ["日期", "人員", "專案", "作業類別", "時數", "文件", "交付項目", "階段", "ECN", "備註"] + (["時薪", "成本"] if admin else [])
    out = []
    for e in rows:
        r = [e.work_date, e.user.display_name, f"{e.project.code} {e.project.name}", e.activity, e.hours,
             f"{e.document.full_number} {e.document.title}" if e.document else "", e.deliverable.title if e.deliverable else "",
             e.deliverable.milestone if e.deliverable else "", e.change_notice.number if e.change_notice else "", e.note]
        if admin:
            rate = rate_of(e.user, cfg)
            r += [rate, round(e.hours * rate) if rate is not None else None]
        out.append(r)
    _sheet(wb, "工時明細", header, out, [11, 10, 20, 10, 7, 30, 20, 12, 12, 30, 8, 10], first=True)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_project(summary: dict, rows: list[TimesheetEntry], db: Session, admin: bool) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    c = ["成本"] if admin else []
    _sheet(wb, "依階段", ["階段", "預算工時", "實際工時", "使用率 %"] + c,
           [[m["name"], m["budget_hours"], m["hours"], m["usage"]] + ([m.get("cost")] if admin else []) for m in summary["milestones"]],
           [20, 10, 10, 10, 12], first=True)
    _sheet(wb, "依類別", ["作業類別", "工時"], [[a["activity"], a["hours"]] for a in summary["activities"]], [14, 10])
    _sheet(wb, "依人員", ["人員", "工時"] + (["時薪", "成本"] if admin else []),
           [[u["display_name"], u["hours"]] + ([u.get("rate"), u.get("cost")] if admin else []) for u in summary["users"]], [12, 10, 8, 12])
    _sheet(wb, "依文件", ["文件", "名稱", "類型", "已發行", "工時"],
           [[d["full_number"], d["title"], DOC_TYPE_LABEL.get(d["doc_type"], d["doc_type"]), "是" if d["released"] else "", d["hours"]]
            for d in summary["documents"]], [16, 28, 10, 7, 8])
    detail = load_workbook_bytes(export_entries(db, rows, admin))
    ws = wb.create_sheet("工時明細")
    for r in detail.active.iter_rows(values_only=True):
        ws.append(list(r))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def load_workbook_bytes(data: bytes):
    from openpyxl import load_workbook

    return load_workbook(io.BytesIO(data))

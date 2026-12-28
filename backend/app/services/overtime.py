"""加班規劃（P106）：預計時數的登記與線上核准。不計算加班費、實際出勤或補休。

- 本人填寫 → 主管核准或退回；主管替別人安排的直接核准；自己的要由另一位主管或管理員核准
- 核准後改人員、時段或內容 → 回到待核准；取消保留紀錄，不計入合計
- 時間以公司當地時間儲存；結束不晚於開始視為隔天，整筆歸開始日所在月份
"""

import io
from collections import defaultdict
from datetime import date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import Overtime, Project, Role, User, WorkTask, utcnow
from app.services import audit, pdf_brand, permissions, reports, workcal
from app.services.notify import notify
from app.services.work_error import TaskError

STATUS = {"pending": "待核准", "approved": "已核准", "rejected": "已退回", "cancelled": "已取消"}
MAX_HOURS = 16
REMIND_AFTER = 2  # 待核准超過幾個工作天提醒主管
WEEK = "一二三四五六日"


def is_manager(user: User) -> bool:
    return permissions.can(user, "projects", "manage")


def can_decide(user: User) -> bool:
    return is_manager(user) and user.role != Role.viewer


def approvers(db: Session, exclude_id: int | None = None) -> list[User]:
    """收到待核准通知的人：主管；沒有其他主管時才找管理員。"""
    rows = [u for u in db.scalars(select(User).where(User.is_active.is_(True)).options(selectinload(User.groups))).all()
            if u.id != exclude_id and can_decide(u)]
    managers = [u for u in rows if u.role != Role.admin or any(g.permissions.get("projects") == "manage" for g in permissions.job_groups(u))]
    return managers or rows


def _now() -> datetime:
    return datetime.now(reports.tz()).replace(tzinfo=None)


def label(o: Overtime) -> str:
    return f"{o.start_at:%Y-%m-%d %H:%M}～{o.end_at:%H:%M}"


def link(o: Overtime) -> str:
    return f"/overtime?month={o.start_at:%Y-%m}"


def _options():
    return (selectinload(Overtime.user), selectinload(Overtime.project), selectinload(Overtime.task), selectinload(Overtime.decided_by))


def get(db: Session, user: User, oid: int) -> Overtime:
    o = db.get(Overtime, oid)
    if o is None or (o.user_id != user.id and not is_manager(user)):
        raise TaskError(404, "找不到這筆加班規劃")
    return o


def out(o: Overtime, user: User) -> dict:
    own, boss = o.user_id == user.id, can_decide(user)
    active = o.status != "cancelled"
    return {
        "id": o.id,
        "user": {"id": o.user.id, "display_name": o.user.display_name},
        "date": o.start_at.date(),
        "start": f"{o.start_at:%H:%M}",
        "end": f"{o.end_at:%H:%M}",
        "next_day": o.end_at.date() > o.start_at.date(),
        "break_minutes": o.break_minutes,
        "hours": round(o.minutes / 60, 2),
        "project": {"id": o.project.id, "code": o.project.code, "name": o.project.name} if o.project else None,
        "task": {"id": o.task.id, "title": o.task.title} if o.task else None,
        "content": o.content,
        "status": o.status,
        "decided_by": o.decided_by.display_name if o.decided_by else None,
        "decided_at": o.decided_at,
        "reject_reason": o.reject_reason,
        "can_edit": active and (own or boss),
        "can_decide": o.status == "pending" and boss and not own,
    }


def _clock(v: str, what: str) -> time:
    try:
        return datetime.strptime(v, "%H:%M").time()
    except ValueError:
        raise TaskError(422, f"{what}時間格式不正確") from None


def _fill(db: Session, o: Overtime, user: User, data: dict) -> None:
    start = datetime.combine(data["date"], _clock(data["start"], "開始"))
    end = datetime.combine(data["date"], _clock(data["end"], "結束"))
    if end <= start:
        end += timedelta(days=1)
    minutes = int((end - start).total_seconds() // 60) - data["break_minutes"]
    if minutes <= 0:
        raise TaskError(422, "休息時間不能超過加班時段")
    if minutes > MAX_HOURS * 60:
        raise TaskError(422, f"一筆加班最多 {MAX_HOURS} 小時，請確認開始與結束時間")
    content = data["content"].strip()
    if not content:
        raise TaskError(422, "請填寫工作內容")
    pid, task = data.get("project_id"), None
    if data.get("task_id"):
        from app.services import work_tasks

        task = db.get(WorkTask, data["task_id"])
        if task is None or not work_tasks.can_view(user, task):
            raise TaskError(404, "找不到這項工作")
        pid = task.project_id
    if pid is not None and db.get(Project, pid) is None:
        raise TaskError(404, "找不到專案")
    clash = db.scalar(select(Overtime).where(Overtime.user_id == o.user_id, Overtime.status.in_(("pending", "approved")),
                                             Overtime.id != (o.id or 0), Overtime.start_at < end, Overtime.end_at > start).limit(1))
    if clash:
        raise TaskError(409, f"和已經有的加班時段重疊：{label(clash)}")
    o.start_at, o.end_at, o.break_minutes, o.content = start, end, data["break_minutes"], content
    o.project_id, o.task_id = pid, task.id if task else None


def _submit(db: Session, o: Overtime, user: User) -> None:
    """送出後的狀態：主管替別人安排的直接核准，其他待核准並通知主管。"""
    o.reject_reason, o.reminded_on = "", None
    if o.user_id != user.id and can_decide(user):
        o.status, o.decided_by_id, o.decided_at = "approved", user.id, utcnow()
        notify(db, [o.user], f"{user.display_name} 安排你加班：{label(o)}", o.content, link(o))
    else:
        o.status, o.decided_by_id, o.decided_at = "pending", None, None
        notify(db, approvers(db, o.user_id), f"{o.user.display_name} 的加班待核准：{label(o)}", o.content, link(o))


def save(db: Session, user: User, data: dict, o: Overtime | None = None) -> Overtime:
    if o is None:
        uid = data.get("user_id") or user.id
        target = db.get(User, uid)
        if target is None or not target.is_active:
            raise TaskError(404, "找不到同仁")
        if uid != user.id and not can_decide(user):
            raise TaskError(403, "只能填自己的加班")
        o = Overtime(user_id=uid, user=target, created_by_id=user.id)
    elif o.status == "cancelled":
        raise TaskError(409, "已取消的加班不能修改，請重新新增")
    elif o.user_id != user.id and not can_decide(user):
        raise TaskError(403, "只能修改自己的加班")
    with db.no_autoflush:
        _fill(db, o, user, data)
    db.add(o)
    db.flush()
    _submit(db, o, user)
    audit.log(db, user, "overtime_save", "overtime", o.id, user_id=o.user_id, time=label(o), status=o.status)
    db.flush()
    return o


def decide(db: Session, user: User, o: Overtime, action: str, reason: str = "") -> None:
    """approve 核准、reject 退回、cancel 取消。"""
    if action == "cancel":
        if o.user_id != user.id and not can_decide(user):
            raise TaskError(403, "只能取消自己的加班")
        if o.status == "cancelled":
            raise TaskError(409, "這筆已經取消")
        was = o.status
        o.status = "cancelled"
        notify(db, [o.user, *([o.decided_by] if was == "approved" else [])], f"加班已取消：{o.user.display_name} {label(o)}", reason, link(o),
               exclude=user)
    else:
        if not can_decide(user):
            raise TaskError(403, "只有主管可以核准加班")
        if o.status != "pending":
            raise TaskError(409, f"這筆已經是「{STATUS[o.status]}」")
        if o.user_id == user.id:
            raise TaskError(403, "自己的加班要由另一位主管或管理員核准")
        if action == "reject" and not reason.strip():
            raise TaskError(422, "請填寫退回原因")
        o.status = "approved" if action == "approve" else "rejected"
        o.reject_reason = reason.strip() if action == "reject" else ""
        o.decided_by_id, o.decided_at = user.id, utcnow()
        notify(db, [o.user], f"加班{STATUS[o.status]}：{label(o)}", o.reject_reason, link(o), exclude=user)
    audit.log(db, user, f"overtime_{action}", "overtime", o.id, user_id=o.user_id, time=label(o), reason=reason)
    db.flush()


# ---------------------------------------------------------------- 月份清單、提醒


def month_range(month: str) -> tuple[date, date]:
    try:
        first = datetime.strptime(month, "%Y-%m").date()
    except ValueError:
        raise TaskError(422, "月份格式不正確") from None
    return first, (first + timedelta(days=32)).replace(day=1)


def in_month(db: Session, user: User, month: str, user_id: int | None = None) -> list[Overtime]:
    a, b = month_range(month)
    stmt = select(Overtime).where(Overtime.start_at >= datetime.combine(a, time()), Overtime.start_at < datetime.combine(b, time()))
    if not is_manager(user):
        user_id = user.id
    if user_id is not None:
        stmt = stmt.where(Overtime.user_id == user_id)
    return list(db.scalars(stmt.options(*_options()).order_by(Overtime.start_at, Overtime.id)).all())


def all_pending(db: Session, user: User, user_id: int | None = None) -> list[Overtime]:
    """所有月份的待核准：下個月的加班也要核，不能只看畫面上的月份。"""
    stmt = select(Overtime).where(Overtime.status == "pending")
    if not is_manager(user):
        user_id = user.id
    if user_id is not None:
        stmt = stmt.where(Overtime.user_id == user_id)
    return list(db.scalars(stmt.options(*_options()).order_by(Overtime.start_at, Overtime.id)).all())


def totals(rows: list[Overtime]) -> list[dict]:
    """每人合計；退回與取消的不計。"""
    acc: dict[int, dict] = {}
    for o in rows:
        if o.status in ("pending", "approved"):
            t = acc.setdefault(o.user_id, {"user": {"id": o.user.id, "display_name": o.user.display_name}, "count": 0, "approved": 0, "pending": 0})
            t["count"] += 1
            t[o.status] += o.minutes
    return sorted(({**t, "approved": round(t["approved"] / 60, 2), "pending": round(t["pending"] / 60, 2)} for t in acc.values()),
                  key=lambda t: -(t["approved"] + t["pending"]))


def approved_hours(db: Session, a: datetime, b: datetime) -> list[dict]:
    """期間內已核准的加班（週報用，a、b 是當地時間）。"""
    acc: dict[str, float] = defaultdict(float)
    for o in db.scalars(select(Overtime).where(Overtime.status == "approved", Overtime.start_at > a, Overtime.start_at <= b).options(
            selectinload(Overtime.user))).all():
        acc[o.user.display_name] += o.minutes / 60
    return [{"name": k, "hours": round(v, 1)} for k, v in sorted(acc.items(), key=lambda x: -x[1])]


def counts_for(db: Session, user: User) -> dict:
    """待我核准的加班：和收到通知的人一致，只管系統的管理員有主管在時不用處理。"""
    if not can_decide(user):
        return {"overtime_to_approve": 0}
    rows = db.scalars(select(Overtime.user_id).where(Overtime.status == "pending", Overtime.user_id != user.id)).all()
    mine = {uid for uid in set(rows) if any(u.id == user.id for u in approvers(db, uid))}
    return {"overtime_to_approve": sum(uid in mine for uid in rows)}


def send_reminders(db: Session, now: date | None = None) -> dict:
    now = now or reports.today()
    cal = workcal.load(db)
    late = [o for o in db.scalars(select(Overtime).where(Overtime.status == "pending", Overtime.reminded_on.is_(None)).options(*_options())).all()
            if cal.workdays_between(reports.local(o.updated_at).date(), now) > REMIND_AFTER]
    by_boss: dict[int, list[Overtime]] = defaultdict(list)
    people = {}
    for o in late:
        for u in approvers(db, o.user_id):
            people[u.id] = u
            by_boss[u.id].append(o)
        o.reminded_on = now
    for uid, rows in by_boss.items():
        notify(db, [people[uid]], f"有 {len(rows)} 筆加班還沒核准", "\n".join(f"・{o.user.display_name} {label(o)}" for o in rows), link(rows[0]))
    db.flush()
    return {"overtime_reminded": len(late)}


# ---------------------------------------------------------------- 月表

NOTE = "時數為預計值，已扣休息時間；跨日整筆歸開始日所在月份。不代表實際出勤或加班費。"


def _row(o: Overtime) -> list:
    end = f"{o.end_at:%H:%M}" + ("（次日）" if o.end_at.date() > o.start_at.date() else "")
    work = "　".join(x for x in (o.project.code if o.project else "", o.task.title if o.task else "") if x)
    return [f"{o.start_at:%m/%d}（{WEEK[o.start_at.weekday()]}）", o.user.display_name, f"{o.start_at:%H:%M}", end, o.break_minutes,
            round(o.minutes / 60, 2), work, o.content, STATUS[o.status], o.decided_by.display_name if o.decided_by else ""]


HEAD = ["日期", "人員", "開始", "結束", "休息（分）", "時數", "專案／工作", "內容", "狀態", "核准"]


def export_xlsx(rows: list[Overtime], month: str) -> bytes:
    from openpyxl import Workbook

    from app.services.timesheets import _sheet

    wb = Workbook()
    _sheet(wb, "加班明細", HEAD, [_row(o) for o in rows], [13, 10, 8, 14, 10, 8, 30, 40, 9, 10], first=True)
    _sheet(wb, "每人合計", ["人員", "筆數", "已核准時數", "待核准時數"],
           [[t["user"]["display_name"], t["count"], t["approved"], t["pending"]] for t in totals(rows)], [12, 8, 12, 12])
    wb["每人合計"].append([])
    wb["每人合計"].append([f"{month}　{NOTE}"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_pdf(rows: list[Overtime], month: str, who: str) -> bytes:
    from reportlab.lib.pagesizes import A4, landscape

    active = [o for o in rows if o.status in ("pending", "approved")]
    pdf = pdf_brand.Simple(f"{month} 加班規劃表", landscape(A4))
    pdf.text(f"範圍：{who}　列印時間：{_now():%Y-%m-%d %H:%M}")
    pdf.table(HEAD, [_row(o) for o in active], [22, 20, 14, 25, 21, 14, 45, 76, 18, 18], empty="這個月沒有加班規劃")
    pdf.heading("每人合計")
    pdf.table(["人員", "筆數", "已核准時數", "待核准時數"],
              [[t["user"]["display_name"], t["count"], t["approved"], t["pending"]] for t in totals(active)], [40, 20, 30, 30], empty="—")
    pdf.text(NOTE)
    pdf.signatures(["製表", "主管", "人事"])
    return pdf.render()

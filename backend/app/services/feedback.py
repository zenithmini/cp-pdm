# ruff: noqa: E501
"""P68 試點意見回報。

- 所有登入者都能回報並看自己的回報；管理員看全部，負責人看指派給自己的；
- 嚴重度決定處理期限：嚴重 2 個工作天、一般 7 天、建議不設；
- 新回報通知管理員，指派通知負責人，狀態變更與回覆通知回報人，回報人補充通知負責人（沒有負責人時通知管理員）；
- 試點階段有未結案的嚴重回報時，P66 驗收判定「不可進入下一階段」。
"""

from __future__ import annotations

import io
from datetime import date, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import Feedback, FeedbackAttachment, FeedbackComment, GoLiveItem, Role, User, utcnow
from app.services import audit, reports
from app.services.notify import notify

KINDS = {"issue": "問題", "idea": "建議", "question": "疑問"}
SEVERITIES = {"critical": "嚴重", "normal": "一般", "minor": "建議"}
STATUSES = {"new": "新回報", "accepted": "處理中", "resolved": "已解決", "wontfix": "不處理", "duplicate": "重複"}
OPEN = ("new", "accepted")
CLOSED = ("resolved", "wontfix", "duplicate")
MAX_ATTACHMENT = 10 * 1024 * 1024
MAX_FILES = 10
ATTACHMENT_TYPES = ("image/png", "image/jpeg", "image/gif", "image/webp", "application/pdf")
REMIND_EVERY = 1  # 逾期每天提醒一次


def today() -> date:
    return reports.today()


def is_admin(user: User) -> bool:
    return user.role == Role.admin


def add_workdays(d: date, n: int) -> date:
    while n > 0:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d


def default_due(severity: str, start: date | None = None) -> date | None:
    start = start or today()
    if severity == "critical":
        return add_workdays(start, 2)
    if severity == "normal":
        return start + timedelta(days=7)
    return None


def _user(u: User | None) -> dict | None:
    return {"id": u.id, "name": u.display_name} if u else None


def _admins(db: Session) -> list[User]:
    return list(db.scalars(select(User).where(User.role == Role.admin, User.is_active.is_(True))).all())


def can_view(user: User, f: Feedback) -> bool:
    return is_admin(user) or f.reporter_id == user.id or f.assignee_id == user.id


def can_handle(user: User, f: Feedback) -> bool:
    """管理員與負責人可以回覆並改狀態；其他欄位只有管理員能改。"""
    return is_admin(user) or f.assignee_id == user.id


def overdue(f: Feedback, now: date | None = None) -> bool:
    return f.status in OPEN and f.due_on is not None and f.due_on < (now or today())


def _options():
    return (selectinload(Feedback.reporter), selectinload(Feedback.assignee), selectinload(Feedback.go_live_item),
            selectinload(Feedback.duplicate_of), selectinload(Feedback.attachments),
            selectinload(Feedback.comments).selectinload(FeedbackComment.author))


def get(db: Session, user: User, fid: int) -> Feedback:
    f = db.scalar(select(Feedback).where(Feedback.id == fid).options(*_options()))
    if not f or not can_view(user, f):
        raise HTTPException(404, "找不到這筆回報")
    return f


def _unread(f: Feedback) -> bool:
    return f.activity_at is not None and (f.reporter_seen_at is None or _aware(f.reporter_seen_at) < _aware(f.activity_at))


def _aware(d: datetime) -> datetime:
    from datetime import timezone

    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def att_out(a: FeedbackAttachment) -> dict:
    return {"id": a.id, "name": a.name, "content_type": a.content_type, "size": a.size, "auto": a.auto, "comment_id": a.comment_id}


def out(f: Feedback, user: User | None = None, detail: bool = False) -> dict:
    o = {
        "id": f.id, "number": f.number, "kind": f.kind, "kind_label": KINDS.get(f.kind, f.kind),
        "severity": f.severity, "severity_label": SEVERITIES.get(f.severity, f.severity),
        "title": f.title, "status": f.status, "status_label": STATUSES.get(f.status, f.status),
        "page_url": f.page_url, "page_title": f.page_title,
        "reporter": _user(f.reporter), "assignee": _user(f.assignee), "due_on": f.due_on, "overdue": overdue(f),
        "go_live_item": {"id": f.go_live_item.id, "code": f.go_live_item.code, "title": f.go_live_item.title} if f.go_live_item else None,
        "duplicate_of": {"id": f.duplicate_of.id, "number": f.duplicate_of.number, "title": f.duplicate_of.title} if f.duplicate_of else None,
        "created_at": f.created_at, "updated_at": f.updated_at, "resolved_at": f.resolved_at,
        "unread": bool(user and f.reporter_id == user.id and _unread(f)),
        "attachments": sum(1 for a in f.attachments if a.comment_id is None),
    }
    if detail:
        o.update({
            "body": f.body, "steps": f.steps, "client_info": f.client_info, "resolution": f.resolution,
            "files": [att_out(a) for a in f.attachments if a.comment_id is None],
            "comments": [{
                "id": c.id, "author": _user(c.author), "body": c.body, "system": c.system, "created_at": c.created_at,
                "files": [att_out(a) for a in f.attachments if a.comment_id == c.id],
            } for c in f.comments],
            "can_handle": bool(user and can_handle(user, f)), "can_admin": bool(user and is_admin(user)),
            "can_reopen": bool(user and f.reporter_id == user.id and f.status in CLOSED),
        })
    return o


def _next_number(db: Session) -> str:
    last = db.scalar(select(func.max(Feedback.id))) or 0
    n = last + 1
    while db.scalar(select(Feedback.id).where(Feedback.number == f"FB-{n:04d}")):
        n += 1
    return f"FB-{n:04d}"


def _check_files(files: list[tuple[str, str, bytes]]) -> None:
    if len(files) > MAX_FILES:
        raise HTTPException(422, f"附件最多 {MAX_FILES} 個")
    for name, ctype, data in files:
        if ctype not in ATTACHMENT_TYPES:
            raise HTTPException(422, f"附件只能是圖片（PNG、JPEG、GIF、WebP）或 PDF：{name}")
        if len(data) > MAX_ATTACHMENT:
            raise HTTPException(413, f"附件不能超過 10 MB：{name}")


def _store(db: Session, f: Feedback, files: list[tuple[str, str, bytes]], comment: FeedbackComment | None = None,
           auto_index: int | None = None) -> None:
    from app.storage import get_storage

    st = get_storage()
    for i, (name, ctype, data) in enumerate(files):
        a = FeedbackAttachment(feedback=f, comment_id=comment.id if comment else None, key="", name=(name or "附件")[-255:],
                               content_type=ctype, size=len(data), auto=(i == auto_index))
        db.add(a)
        db.flush()
        a.key = f"feedback/{f.id}/{a.id}-{a.name[-80:]}"
        st.put_bytes(a.key, data, ctype)


def _sev_title(f: Feedback, text: str) -> str:
    return ("【嚴重】" if f.severity == "critical" else "") + text


def create(db: Session, user: User, data: dict, files: list[tuple[str, str, bytes]], auto_index: int | None = None) -> Feedback:
    title = (data.get("title") or "").strip()
    if not title:
        raise HTTPException(422, "請填寫標題")
    kind = data.get("kind") or "issue"
    severity = data.get("severity") or "normal"
    if kind not in KINDS:
        raise HTTPException(422, "分類只能是問題、建議或疑問")
    if severity not in SEVERITIES:
        raise HTTPException(422, "嚴重度只能是嚴重、一般或建議")
    _check_files(files)
    item_id = data.get("go_live_item_id")
    if item_id and not db.get(GoLiveItem, item_id):
        raise HTTPException(422, "找不到這個驗收項目")
    now = utcnow()
    f = Feedback(
        number=_next_number(db), kind=kind, severity=severity, title=title[:200],
        body=(data.get("body") or "")[:20000], steps=(data.get("steps") or "")[:20000],
        page_url=(data.get("page_url") or "")[:500], page_title=(data.get("page_title") or "")[:200],
        client_info=(data.get("client_info") or "")[:500], status="new",
        reporter=user, reporter_id=user.id, due_on=default_due(severity), go_live_item_id=item_id or None,
        created_at=now, updated_at=now, reporter_seen_at=now,
    )
    db.add(f)
    db.flush()
    _store(db, f, files, auto_index=auto_index)
    audit.log(db, user, "feedback_create", "feedback", f.id, number=f.number, severity=severity, title=f.title)
    admins = [a for a in _admins(db) if a.id != user.id]
    notify(db, admins, _sev_title(f, f"新的意見回報 {f.number}：{f.title}"),
           f"{user.display_name} 回報（{KINDS[kind]}／{SEVERITIES[severity]}），頁面：{f.page_title or f.page_url or '－'}\n\n{f.body[:500]}",
           f"/feedback?id={f.id}")
    db.flush()
    return f


def _sys_comment(db: Session, f: Feedback, user: User, text: str) -> None:
    db.add(FeedbackComment(feedback=f, author_id=user.id, body=text, system=True, created_at=utcnow()))


def update(db: Session, user: User, f: Feedback, data: dict) -> Feedback:
    """管理員可改全部欄位；負責人只能改狀態與處理說明。"""
    if not can_handle(user, f):
        raise HTTPException(403, "只有管理員或負責人可以處理這筆回報")
    admin_fields = ("kind", "severity", "assignee_id", "due_on", "go_live_item_id", "duplicate_of_id")
    if not is_admin(user) and any(k in data for k in admin_fields):
        raise HTTPException(403, "只有管理員可以修改分類、嚴重度、負責人、期限與關聯")
    changes: list[str] = []
    old_status, old_assignee = f.status, f.assignee_id
    if "kind" in data and data["kind"] != f.kind:
        if data["kind"] not in KINDS:
            raise HTTPException(422, "分類只能是問題、建議或疑問")
        changes.append(f"分類：{KINDS[f.kind]} → {KINDS[data['kind']]}")
        f.kind = data["kind"]
    if "severity" in data and data["severity"] != f.severity:
        if data["severity"] not in SEVERITIES:
            raise HTTPException(422, "嚴重度只能是嚴重、一般或建議")
        changes.append(f"嚴重度：{SEVERITIES[f.severity]} → {SEVERITIES[data['severity']]}")
        f.severity = data["severity"]
        if "due_on" not in data and f.status in OPEN:
            f.due_on = default_due(f.severity, _local_date(f.created_at) if f.created_at else None)
    if "due_on" in data and data["due_on"] != f.due_on:
        changes.append(f"期限：{f.due_on or '－'} → {data['due_on'] or '－'}")
        f.due_on = data["due_on"]
    if "assignee_id" in data and data["assignee_id"] != f.assignee_id:
        u = db.get(User, data["assignee_id"]) if data["assignee_id"] else None
        if data["assignee_id"] and (not u or not u.is_active):
            raise HTTPException(422, "找不到這位負責人")
        changes.append(f"負責人：{f.assignee.display_name if f.assignee else '－'} → {u.display_name if u else '－'}")
        f.assignee, f.assignee_id = u, (u.id if u else None)
    if "go_live_item_id" in data and data["go_live_item_id"] != f.go_live_item_id:
        it = db.get(GoLiveItem, data["go_live_item_id"]) if data["go_live_item_id"] else None
        if data["go_live_item_id"] and not it:
            raise HTTPException(422, "找不到這個驗收項目")
        changes.append(f"關聯驗收項目：{it.title if it else '－'}")
        f.go_live_item, f.go_live_item_id = it, (it.id if it else None)
    status = data.get("status")
    if status == "duplicate" or ("duplicate_of_id" in data and data["duplicate_of_id"]):
        target_id = data.get("duplicate_of_id") or f.duplicate_of_id
        target = db.get(Feedback, target_id) if target_id else None
        if not target or target.id == f.id:
            raise HTTPException(422, "標為重複時請選擇另一筆回報")
        if not is_admin(user):
            raise HTTPException(403, "只有管理員可以標為重複")
        f.duplicate_of, f.duplicate_of_id = target, target.id
        status = "duplicate"
    if "resolution" in data and data["resolution"] is not None:
        f.resolution = data["resolution"][:20000]
    if status and status != f.status:
        if status not in STATUSES:
            raise HTTPException(422, "狀態不正確")
        changes.append(f"狀態：{STATUSES[f.status]} → {STATUSES[status]}")
        f.status = status
        f.resolved_at = utcnow() if status in CLOSED else None
        if status != "duplicate":
            f.duplicate_of_id = None
    if not changes and "resolution" not in data:
        return f
    now = utcnow()
    f.updated_at = now
    if changes:
        _sys_comment(db, f, user, "；".join(changes) + (f"\n處理說明：{f.resolution}" if f.status in CLOSED and f.resolution else ""))
    audit.log(db, user, "feedback_update", "feedback", f.id, number=f.number, changes=changes)
    link = f"/feedback?id={f.id}"
    if f.assignee_id and f.assignee_id != old_assignee and f.assignee_id != user.id:
        notify(db, [f.assignee], _sev_title(f, f"意見回報指派給你：{f.number} {f.title}"),
               f"期限 {f.due_on or '未設定'}。{f.body[:300]}", link)
    if f.status != old_status and f.reporter and f.reporter_id != user.id:
        f.activity_at = now
        msg = f"你的回報 {f.number}「{f.title}」狀態改為「{STATUSES[f.status]}」"
        if f.status == "duplicate" and f.duplicate_of:
            msg += f"（與 {f.duplicate_of.number} 重複）"
        notify(db, [f.reporter], msg, f.resolution[:500] if f.status in CLOSED else "", link)
    db.flush()
    return f


def add_comment(db: Session, user: User, f: Feedback, body: str, files: list[tuple[str, str, bytes]]) -> FeedbackComment:
    body = (body or "").strip()
    if not body and not files:
        raise HTTPException(422, "請輸入回覆內容或附上圖片")
    _check_files(files)
    c = FeedbackComment(feedback=f, author_id=user.id, body=body[:20000], created_at=utcnow())
    db.add(c)
    db.flush()
    _store(db, f, files, comment=c)
    now = utcnow()
    f.updated_at = now
    link = f"/feedback?id={f.id}"
    if user.id == f.reporter_id:
        f.reporter_seen_at = now
        to = [f.assignee] if f.assignee and f.assignee_id != user.id else [a for a in _admins(db) if a.id != user.id]
        notify(db, to, f"回報 {f.number} 有新的補充", f"{user.display_name}：{body[:500]}", link)
    else:
        f.activity_at = now
        if f.reporter:
            notify(db, [f.reporter], f"你的回報 {f.number} 有新回覆", f"{user.display_name}：{body[:500]}", link)
    audit.log(db, user, "feedback_comment", "feedback", f.id, number=f.number)
    db.flush()
    return c


def reopen(db: Session, user: User, f: Feedback, reason: str) -> Feedback:
    if f.reporter_id != user.id and not is_admin(user):
        raise HTTPException(403, "只有回報人或管理員可以重新開啟")
    if f.status not in CLOSED:
        raise HTTPException(409, "這筆回報還沒結案")
    reason = (reason or "").strip()
    if not reason:
        raise HTTPException(422, "請說明重新開啟的原因")
    old = f.status
    f.status, f.resolved_at, f.duplicate_of_id = "accepted" if f.assignee_id else "new", None, None
    f.due_on = default_due(f.severity)
    f.reminded_on = None
    now = utcnow()
    f.updated_at = now
    _sys_comment(db, f, user, f"重新開啟（原狀態：{STATUSES[old]}）：{reason[:2000]}")
    audit.log(db, user, "feedback_update", "feedback", f.id, number=f.number, changes=["重新開啟"])
    to = [f.assignee] if f.assignee and f.assignee_id != user.id else [a for a in _admins(db) if a.id != user.id]
    notify(db, to, _sev_title(f, f"回報 {f.number} 被重新開啟"), f"{user.display_name}：{reason[:500]}", f"/feedback?id={f.id}")
    db.flush()
    return f


def mark_seen(db: Session, user: User, f: Feedback) -> None:
    if f.reporter_id == user.id:
        f.reporter_seen_at = utcnow()
        db.flush()


def attachment(db: Session, user: User, aid: int) -> tuple[FeedbackAttachment, bytes]:
    a = db.get(FeedbackAttachment, aid)
    if not a or not can_view(user, a.feedback):
        raise HTTPException(404, "找不到附件")
    from app.storage import get_storage

    return a, get_storage().read_bytes(a.key)


# ---------------------------------------------------------------- 查詢


def search(db: Session, user: User, *, scope: str = "mine", status: str = "", severity: str = "", kind: str = "",
           assignee_id: int | None = None, item_id: int | None = None, overdue_only: bool = False, q: str = "",
           page: int = 1, size: int = 50) -> dict:
    stmt = select(Feedback)
    if scope == "all" and is_admin(user):
        pass
    elif scope == "assigned":
        stmt = stmt.where(Feedback.assignee_id == user.id)
    elif scope == "all":
        stmt = stmt.where(or_(Feedback.reporter_id == user.id, Feedback.assignee_id == user.id))
    else:
        stmt = stmt.where(Feedback.reporter_id == user.id)
    if status == "open":
        stmt = stmt.where(Feedback.status.in_(OPEN))
    elif status == "closed":
        stmt = stmt.where(Feedback.status.in_(CLOSED))
    elif status:
        stmt = stmt.where(Feedback.status == status)
    if severity:
        stmt = stmt.where(Feedback.severity == severity)
    if kind:
        stmt = stmt.where(Feedback.kind == kind)
    if assignee_id:
        stmt = stmt.where(Feedback.assignee_id == assignee_id)
    if item_id:
        stmt = stmt.where(Feedback.go_live_item_id == item_id)
    if overdue_only:
        stmt = stmt.where(Feedback.status.in_(OPEN), Feedback.due_on.is_not(None), Feedback.due_on < today())
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Feedback.title.ilike(like), Feedback.body.ilike(like), Feedback.number.ilike(like), Feedback.page_title.ilike(like)))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    sev_order = {"critical": 0, "normal": 1, "minor": 2}
    rows = db.scalars(stmt.options(*_options()).order_by(Feedback.id.desc())).all()
    # 未結案在前、嚴重在前，再依時間新到舊
    rows = sorted(rows, key=lambda f: (f.status not in OPEN, sev_order.get(f.severity, 9), -f.id))
    page = max(page, 1)
    rows = rows[(page - 1) * size: page * size]
    return {"total": total, "items": [out(f, user) for f in rows]}


def _local_date(d: datetime) -> date:
    """本週起算日是本地日期，建立與解決時間也要換成本地日期再比（週一清晨 UTC 仍是週日）。"""
    return _aware(d).astimezone(reports.tz()).date()


def stats(db: Session) -> dict:
    rows = db.scalars(select(Feedback)).all()
    t = today()
    week_start = t - timedelta(days=t.weekday())
    resolved = [f for f in rows if f.status in CLOSED and f.resolved_at and f.created_at]
    days = [(_aware(f.resolved_at) - _aware(f.created_at)).total_seconds() / 86400 for f in resolved]
    return {
        "total": len(rows),
        "by_status": {k: sum(1 for f in rows if f.status == k) for k in STATUSES},
        "by_severity": {k: sum(1 for f in rows if f.severity == k) for k in SEVERITIES},
        "open": sum(1 for f in rows if f.status in OPEN),
        "critical_open": sum(1 for f in rows if f.status in OPEN and f.severity == "critical"),
        "overdue": sum(1 for f in rows if overdue(f, t)),
        "unassigned": sum(1 for f in rows if f.status in OPEN and not f.assignee_id),
        "week_new": sum(1 for f in rows if f.created_at and _local_date(f.created_at) >= week_start),
        "week_resolved": sum(1 for f in resolved if _local_date(f.resolved_at) >= week_start),
        "avg_days": round(sum(days) / len(days), 1) if days else None,
        "week_start": week_start,
    }


def open_critical(db: Session) -> int:
    return int(db.scalar(select(func.count()).select_from(Feedback).where(Feedback.status.in_(OPEN), Feedback.severity == "critical")) or 0)


def open_by_item(db: Session) -> dict[int, int]:
    rows = db.execute(select(Feedback.go_live_item_id, func.count()).where(Feedback.status.in_(OPEN), Feedback.go_live_item_id.is_not(None))
                      .group_by(Feedback.go_live_item_id)).all()
    return {int(i): int(n) for i, n in rows}


def counts_for(db: Session, user: User) -> dict:
    """首頁待辦：管理員看未結案（新回報＋處理中）、負責人看指派給我的未結案、回報人看有新回覆的回報。"""
    mine = db.scalars(select(Feedback).where(Feedback.reporter_id == user.id, Feedback.activity_at.is_not(None))).all()
    if is_admin(user):
        todo = db.scalar(select(func.count()).select_from(Feedback).where(Feedback.status.in_(OPEN))) or 0
    else:
        todo = db.scalar(select(func.count()).select_from(Feedback).where(Feedback.status.in_(OPEN), Feedback.assignee_id == user.id)) or 0
    return {"feedback": int(todo), "feedback_replies": sum(1 for f in mine if _unread(f))}


# ---------------------------------------------------------------- 逾期提醒


def send_reminders(db: Session, now: date | None = None) -> dict:
    now = now or today()
    rows = db.scalars(select(Feedback).where(Feedback.status.in_(OPEN), Feedback.due_on.is_not(None), Feedback.due_on < now)
                      .options(selectinload(Feedback.assignee))).all()
    groups: dict[int, tuple[User, list[Feedback]]] = {}
    admins = _admins(db)
    n = 0
    for f in rows:
        if f.reminded_on is not None and (now - f.reminded_on).days < REMIND_EVERY:
            continue
        f.reminded_on = now
        n += 1
        for u in ([f.assignee] if f.assignee else []) + admins:
            groups.setdefault(u.id, (u, []))[1].append(f)
    for u, fs in groups.values():
        lines = [f"{f.number} {'【嚴重】' if f.severity == 'critical' else ''}{f.title}（期限 {f.due_on}，{STATUSES[f.status]}）" for f in fs]
        notify(db, [u], f"意見回報逾期未處理（{len(fs)} 筆）", "\n".join(lines), "/feedback?overdue=1")
    db.flush()
    return {"feedback_overdue": n}


# ---------------------------------------------------------------- 每週檢討匯出


def report_xlsx(db: Session) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    rows = db.scalars(select(Feedback).options(*_options()).order_by(Feedback.id)).all()
    s = stats(db)
    wb = Workbook()
    ws = wb.active
    ws.title = "總覽"
    ws.append(["PDM 試點意見回報－每週檢討"])
    ws["A1"].font = Font(size=14, bold=True)
    ws.append([f"匯出時間：{datetime.now().strftime('%Y-%m-%d %H:%M')}；本週自 {s['week_start']} 起"])
    ws.append([])
    for label, v in (("回報總數", s["total"]), ("未結案", s["open"]), ("嚴重未結案", s["critical_open"]), ("逾期", s["overdue"]),
                     ("未指派", s["unassigned"]), ("本週新增", s["week_new"]), ("本週解決", s["week_resolved"]),
                     ("平均處理天數", s["avg_days"] if s["avg_days"] is not None else "－")):
        ws.append([label, v])
    ws.append([])
    ws.append(["狀態", "數量"])
    ws.cell(ws.max_row, 1).font = Font(bold=True)
    for k, label in STATUSES.items():
        ws.append([label, s["by_status"][k]])
    ws.append([])
    ws.append(["判定", "可結束試點" if s["critical_open"] == 0 else f"尚有 {s['critical_open']} 件嚴重回報未結案"])
    ws.column_dimensions["A"].width = 16
    ws.column_dimensions["B"].width = 30

    head = ["編號", "分類", "嚴重度", "狀態", "標題", "內容", "頁面", "回報人", "負責人", "期限", "逾期", "關聯驗收項目", "處理說明", "建立", "解決"]
    fills = {"critical": "FFEBEE", "normal": "FFF8E1", "minor": "F5F5F5"}

    def sheet(title: str, data: list[Feedback]) -> None:
        sh = wb.create_sheet(title)
        sh.append(head)
        for c in sh[1]:
            c.font = Font(bold=True)
        for f in data:
            sh.append([
                f.number, KINDS.get(f.kind, f.kind), SEVERITIES.get(f.severity, f.severity), STATUSES.get(f.status, f.status), f.title, f.body,
                f.page_title or f.page_url, f.reporter.display_name if f.reporter else "", f.assignee.display_name if f.assignee else "",
                f.due_on.isoformat() if f.due_on else "", "是" if overdue(f) else "", f.go_live_item.title if f.go_live_item else "", f.resolution,
                _aware(f.created_at).strftime("%Y-%m-%d") if f.created_at else "", _aware(f.resolved_at).strftime("%Y-%m-%d") if f.resolved_at else "",
            ])
            sh.cell(sh.max_row, 3).fill = PatternFill("solid", fgColor=fills.get(f.severity, "FFFFFF"))
        for col, w in zip("ABCDEFGHIJKLMNO", (9, 6, 7, 8, 30, 40, 18, 10, 10, 11, 5, 20, 30, 11, 11), strict=True):
            sh.column_dimensions[col].width = w
        for row in sh.iter_rows(min_row=2):
            for c in row:
                c.alignment = Alignment(wrap_text=True, vertical="top")

    sev_order = {"critical": 0, "normal": 1, "minor": 2}
    sheet("未結案", sorted([f for f in rows if f.status in OPEN], key=lambda f: (sev_order.get(f.severity, 9), f.due_on or date.max)))
    ws_start = s["week_start"]
    sheet("本週解決", [f for f in rows if f.status in CLOSED and f.resolved_at and _local_date(f.resolved_at) >= ws_start])
    sheet("全部", list(rows))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

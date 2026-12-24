"""設計審查會議與待辦追蹤（P36）。

- 會議：階段（DR0～DR3）、日期、地點、主持人、與會人、審查文件（記下當時版次）、紀要與結論
- 待辦：負責人、期限、嚴重度、針對哪份文件；結案（完成或取消）要填處理說明
- 會議結案前所有待辦都要結案；即將到期與逾期的待辦每天提醒負責人（逾期也通知主持人）
- 送審檢查：送審文件有未結案的待辦時提醒，管理員可改成擋下
- 與文件有關的待辦：待辦指定該文件；或待辦沒指定文件、但會議審查了這份文件
"""

import io
from datetime import date

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    DesignReview,
    DesignReviewAction,
    DesignReviewDocument,
    Document,
    Project,
    Role,
    SystemSetting,
    User,
    utcnow,
)
from app.services import audit, pdf_brand
from app.services.notify import notify
from app.services.versioning import VersioningError

KEY = "design_reviews"
DEFAULTS = {"enabled": True, "on_submit": "warn", "remind_days": 3}
ON_SUBMIT = ("off", "warn", "block")
STAGES = {"dr0": "DR0 構想審查", "dr1": "DR1 基本設計審查", "dr2": "DR2 細部設計審查", "dr3": "DR3 試作檢討", "other": "其他"}
STATUS = {"planned": "預定", "held": "已開會", "closed": "已結案"}
CONCLUSIONS = {"": "", "pass": "通過", "conditional": "有條件通過", "fail": "不通過"}
ACTION_STATUS = {"open": "未結案", "done": "已完成", "cancelled": "已取消"}
SEVERITY = {"normal": "一般", "important": "重要"}


def fail(status: int, message: str):
    raise VersioningError(status, message)


def today() -> date:
    from app.services import reports

    return reports.today()


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = dict(row.value) if row else {}
    mode = v.get("on_submit", DEFAULTS["on_submit"])
    try:
        days = int(v.get("remind_days", DEFAULTS["remind_days"]))
    except (TypeError, ValueError):
        days = DEFAULTS["remind_days"]
    return {"enabled": bool(v.get("enabled", True)), "on_submit": mode if mode in ON_SUBMIT else "warn", "remind_days": max(0, min(days, 30))}


def save_config(db: Session, value: dict, user: User) -> dict:
    value = value or {}
    mode = value.get("on_submit", "warn")
    if mode not in ON_SUBMIT:
        fail(422, "送審檢查只能是 off、warn、block")
    days = value.get("remind_days", 3)
    if not isinstance(days, int) or not 0 <= days <= 30:
        fail(422, "提前提醒天數必須是 0～30")
    cfg = {"enabled": bool(value.get("enabled", True)), "on_submit": mode, "remind_days": days}
    row = db.get(SystemSetting, KEY)
    if row:
        row.value = cfg
    else:
        db.add(SystemSetting(key=KEY, value=cfg))
    audit.log(db, user, "dr_settings", "system", None, **cfg)
    db.flush()
    return cfg


# ---------------------------------------------------------------- 共用


def _options():
    return (
        selectinload(DesignReview.project),
        selectinload(DesignReview.chair),
        selectinload(DesignReview.created_by),
        selectinload(DesignReview.attendees),
        selectinload(DesignReview.documents).selectinload(DesignReviewDocument.document).selectinload(Document.versions),
        selectinload(DesignReview.actions).selectinload(DesignReviewAction.owner),
        selectinload(DesignReview.actions).selectinload(DesignReviewAction.closed_by),
        selectinload(DesignReview.actions).selectinload(DesignReviewAction.document).selectinload(Document.versions),
    )


def load(db: Session, rid: int) -> DesignReview:
    r = db.scalar(select(DesignReview).where(DesignReview.id == rid).options(*_options()))
    if not r:
        fail(404, "找不到設計審查會議")
    return r


def load_action(db: Session, aid: int) -> DesignReviewAction:
    a = db.get(DesignReviewAction, aid)
    if not a:
        fail(404, "找不到待辦")
    return a


def _user_brief(u: User | None) -> dict | None:
    return {"id": u.id, "display_name": u.display_name} if u else None


def _doc_brief(d: Document | None) -> dict | None:
    if not d:
        return None
    return {"id": d.id, "full_number": d.full_number, "doc_number": d.doc_number, "title": d.title, "revision": d.revision,
            "doc_type": d.doc_type.value, "state": d.state.value}


def can_manage(r: DesignReview, user: User) -> bool:
    return user.role == Role.admin or user.id in (r.created_by_id, r.chair_id)


def can_close_action(a: DesignReviewAction, user: User) -> bool:
    return can_manage(a.review, user) or user.id == a.owner_id


def overdue_days(a: DesignReviewAction, now: date | None = None) -> int:
    if a.status != "open" or not a.due_date:
        return 0
    return max(0, ((now or today()) - a.due_date).days)


def action_out(a: DesignReviewAction, user: User | None = None, now: date | None = None) -> dict:
    r = a.review
    out = {
        "id": a.id,
        "review_id": a.review_id,
        "review_number": r.number,
        "review_title": r.title,
        "review_stage": r.stage,
        "review_status": r.status,
        "project": {"id": r.project.id, "code": r.project.code, "name": r.project.name} if r.project else None,
        "seq": a.seq,
        "label": f"{r.number}-{a.seq}",
        "title": a.title,
        "detail": a.detail,
        "owner": _user_brief(a.owner),
        "due_date": a.due_date.isoformat() if a.due_date else None,
        "severity": a.severity,
        "document": _doc_brief(a.document),
        "status": a.status,
        "resolution": a.resolution,
        "closed_by": _user_brief(a.closed_by),
        "closed_at": a.closed_at.isoformat() if a.closed_at else None,
        "overdue_days": overdue_days(a, now),
    }
    if user is not None:
        out["can_close"] = can_close_action(a, user)
        out["can_edit"] = can_manage(r, user)
    return out


def review_out(r: DesignReview, user: User | None = None, full: bool = True) -> dict:
    open_n = sum(1 for a in r.actions if a.status == "open")
    out = {
        "id": r.id,
        "number": r.number,
        "project": {"id": r.project.id, "code": r.project.code, "name": r.project.name} if r.project else None,
        "stage": r.stage,
        "title": r.title,
        "held_on": r.held_on.isoformat() if r.held_on else None,
        "location": r.location,
        "chair": _user_brief(r.chair),
        "status": r.status,
        "conclusion": r.conclusion,
        "action_count": len(r.actions),
        "open_actions": open_n,
        "overdue_actions": sum(1 for a in r.actions if overdue_days(a) > 0),
        "created_by": _user_brief(r.created_by),
        "created_at": r.created_at.isoformat(),
    }
    if full:
        out.update({
            "external_attendees": r.external_attendees,
            "minutes": r.minutes,
            "attendees": [_user_brief(u) for u in r.attendees],
            "documents": [{**_doc_brief(x.document), "reviewed_revision": x.revision,
                           "revised": x.document.revision != x.revision} for x in r.documents],
            "actions": [action_out(a, user) for a in r.actions],
            "ai_prep": r.ai_prep,
        })
    if user is not None:
        out["can_manage"] = can_manage(r, user)
    return out


# ---------------------------------------------------------------- 會議


def _apply(db: Session, r: DesignReview, data: dict) -> list[User]:
    """套用欄位；回傳新加入的與會人。"""
    if "title" in data:
        title = (data.get("title") or "").strip()
        if not title:
            fail(422, "請填寫會議名稱")
        r.title = title[:255]
    if "stage" in data:
        if data["stage"] not in STAGES:
            fail(422, "不認得的審查階段")
        r.stage = data["stage"]
    if "project_id" in data:
        pid = data.get("project_id")
        if pid and not db.get(Project, pid):
            fail(404, "找不到專案")
        r.project_id = pid or None
    if "held_on" in data:
        r.held_on = data.get("held_on")
    if "location" in data:
        r.location = (data.get("location") or "").strip()[:100]
    if "chair_id" in data:
        cid = data.get("chair_id")
        if cid and not db.get(User, cid):
            fail(404, "找不到主持人")
        r.chair_id = cid or None
    if "external_attendees" in data:
        r.external_attendees = (data.get("external_attendees") or "").strip()
    if "minutes" in data:
        r.minutes = data.get("minutes") or ""
    if "conclusion" in data:
        if (data.get("conclusion") or "") not in CONCLUSIONS:
            fail(422, "結論只能是通過、有條件通過或不通過")
        r.conclusion = data.get("conclusion") or ""
    added: list[User] = []
    if "attendee_ids" in data:
        ids = list(dict.fromkeys(data.get("attendee_ids") or []))
        users = db.scalars(select(User).where(User.id.in_(ids))).all() if ids else []
        if len(users) != len(ids):
            fail(404, "找不到部分與會人")
        before = {u.id for u in r.attendees}
        added = [u for u in users if u.id not in before]
        r.attendees = list(users)
    if "document_ids" in data:
        ids = list(dict.fromkeys(data.get("document_ids") or []))
        keep = {x.document_id: x for x in r.documents}
        docs = db.scalars(select(Document).where(Document.id.in_(ids)).options(selectinload(Document.versions))).all() if ids else []
        if len(docs) != len(ids):
            fail(404, "找不到部分審查文件")
        by_id = {d.id: d for d in docs}
        r.documents = [keep.get(i) or DesignReviewDocument(document=by_id[i], revision=by_id[i].revision) for i in ids]
    return added


def _invite(db: Session, r: DesignReview, users, user: User) -> None:
    if not users:
        return
    when = f"{r.held_on}" if r.held_on else "日期未定"
    notify(db, users, f"設計審查會議：{r.number} {r.title}",
           f"{STAGES.get(r.stage, r.stage)}，{when}{('，' + r.location) if r.location else ''}。主持人：{r.chair.display_name if r.chair else '—'}",
           f"/design-reviews/{r.id}", exclude=user)


def create(db: Session, user: User, data: dict) -> DesignReview:
    r = DesignReview(created_by_id=user.id, created_by=user, status="planned", stage="other")
    db.add(r)
    data = {"chair_id": user.id, **data}
    added = _apply(db, r, data)
    if not r.title:
        fail(422, "請填寫會議名稱")
    db.flush()
    r.number = f"DR-{r.id:05d}"
    db.flush()
    db.refresh(r)
    _invite(db, r, [*added, r.chair], user)
    audit.log(db, user, "dr_create", "design_review", r.id, number=r.number, title=r.title, stage=r.stage)
    return r


def update(db: Session, r: DesignReview, user: User, data: dict) -> None:
    if not can_manage(r, user):
        fail(403, "只有主持人、建立人或管理員可以修改會議")
    if r.status == "closed":
        fail(409, "會議已結案，請先重新開啟")
    old_date = r.held_on
    added = _apply(db, r, data)
    db.flush()
    db.refresh(r)
    if r.held_on and r.held_on != old_date:
        _invite(db, r, [*r.attendees, r.chair], user)
    else:
        _invite(db, r, added, user)
    audit.log(db, user, "dr_update", "design_review", r.id, number=r.number, fields=sorted(data.keys()))


def set_status(db: Session, r: DesignReview, user: User, status: str) -> None:
    if status not in STATUS:
        fail(422, "狀態只能是 planned、held、closed")
    if not can_manage(r, user):
        fail(403, "只有主持人、建立人或管理員可以變更會議狀態")
    if status == r.status:
        return
    if status == "held" and not r.held_on:
        fail(422, "請先填寫開會日期")
    if status == "closed":
        open_items = [a for a in r.actions if a.status == "open"]
        if open_items:
            fail(409, f"還有 {len(open_items)} 項待辦未結案（{', '.join(f'{r.number}-{a.seq}' for a in open_items[:5])}），不能結案")
        if not r.held_on:
            fail(422, "請先填寫開會日期")
    before = r.status
    r.status = status
    db.flush()
    audit.log(db, user, "dr_status", "design_review", r.id, number=r.number, from_status=before, to_status=status)


def delete(db: Session, r: DesignReview, user: User) -> None:
    if user.role != Role.admin and (r.actions or r.status != "planned" or not can_manage(r, user)):
        fail(409, "只能刪除沒有待辦的預定會議；其他情況請找管理員")
    audit.log(db, user, "dr_delete", "design_review", r.id, number=r.number, title=r.title)
    db.delete(r)
    db.flush()


def search_reviews(db: Session, *, q: str = "", project_id: int | None = None, stage: str = "", status: str = "",
                   mine_user: User | None = None) -> list[DesignReview]:
    stmt = select(DesignReview).options(*_options()).order_by(DesignReview.held_on.desc().nulls_first(), DesignReview.id.desc())
    if project_id:
        stmt = stmt.where(DesignReview.project_id == project_id)
    if stage:
        stmt = stmt.where(DesignReview.stage == stage)
    if status:
        stmt = stmt.where(DesignReview.status == status)
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(DesignReview.number.ilike(like), DesignReview.title.ilike(like), DesignReview.minutes.ilike(like)))
    rows = list(db.scalars(stmt).all())
    if mine_user is not None:
        rows = [r for r in rows if mine_user.id in (r.chair_id, r.created_by_id) or any(u.id == mine_user.id for u in r.attendees)]
    return rows


# ---------------------------------------------------------------- 待辦


def _apply_action(db: Session, a: DesignReviewAction, data: dict) -> None:
    if "title" in data:
        t = (data.get("title") or "").strip()
        if not t:
            fail(422, "請填寫待辦內容")
        a.title = t[:255]
    if "detail" in data:
        a.detail = data.get("detail") or ""
    if "owner_id" in data:
        oid = data.get("owner_id")
        if oid and not db.get(User, oid):
            fail(404, "找不到負責人")
        a.owner_id = oid or None
    if "due_date" in data:
        a.due_date = data.get("due_date")
    if "severity" in data:
        if data["severity"] not in SEVERITY:
            fail(422, "嚴重度只能是 normal 或 important")
        a.severity = data["severity"]
    if "document_id" in data:
        did = data.get("document_id")
        if did and not db.get(Document, did):
            fail(404, "找不到文件")
        a.document_id = did or None


def _assign_notice(db: Session, a: DesignReviewAction, user: User) -> None:
    if a.owner is None:
        return
    r = a.review
    due = f"，期限 {a.due_date}" if a.due_date else ""
    doc = f"（{a.document.full_number}）" if a.document else ""
    notify(db, [a.owner], f"設計審查待辦：{r.number}-{a.seq}", f"{a.title}{doc}{due}。來自 {r.number} {r.title}",
           f"/design-reviews/{r.id}", exclude=user)


def add_action(db: Session, r: DesignReview, user: User, data: dict) -> DesignReviewAction:
    if not can_manage(r, user):
        fail(403, "只有主持人、建立人或管理員可以新增待辦")
    if r.status == "closed":
        fail(409, "會議已結案，請先重新開啟")
    seq = max((x.seq for x in r.actions), default=0) + 1
    a = DesignReviewAction(review=r, seq=seq, status="open")
    _apply_action(db, a, {"severity": "normal", **data})
    if not a.title:
        fail(422, "請填寫待辦內容")
    db.add(a)
    db.flush()
    db.refresh(a)
    _assign_notice(db, a, user)
    audit.log(db, user, "dr_action_create", "design_review", r.id, number=f"{r.number}-{a.seq}", title=a.title,
              owner=a.owner.display_name if a.owner else None)
    return a


def update_action(db: Session, a: DesignReviewAction, user: User, data: dict) -> None:
    if not can_manage(a.review, user):
        fail(403, "只有主持人、建立人或管理員可以修改待辦")
    if a.status != "open":
        fail(409, "已結案的待辦請先重新開啟")
    old_owner = a.owner_id
    _apply_action(db, a, data)
    db.flush()
    db.refresh(a)
    if a.owner_id != old_owner:
        a.reminded_on = None
        _assign_notice(db, a, user)
    audit.log(db, user, "dr_action_update", "design_review", a.review_id, number=f"{a.review.number}-{a.seq}", fields=sorted(data.keys()))


def close_action(db: Session, a: DesignReviewAction, user: User, status: str, resolution: str) -> None:
    if status not in ("done", "cancelled"):
        fail(422, "結案狀態只能是 done 或 cancelled")
    if not can_close_action(a, user):
        fail(403, "只有負責人、主持人、建立人或管理員可以結案")
    if a.status != "open":
        fail(409, "待辦已結案")
    if not (resolution or "").strip():
        fail(422, "請填寫處理說明")
    a.status = status
    a.resolution = resolution.strip()
    a.closed_by_id = user.id
    a.closed_at = utcnow()
    db.flush()
    db.refresh(a)
    r = a.review
    notify(db, [r.chair, r.created_by], f"待辦{ACTION_STATUS[status]}：{r.number}-{a.seq}",
           f"{a.title}\n處理說明：{a.resolution}（{user.display_name}）", f"/design-reviews/{r.id}", exclude=user)
    audit.log(db, user, "dr_action_close", "design_review", r.id, number=f"{r.number}-{a.seq}", status=status, resolution=a.resolution)


def reopen_action(db: Session, a: DesignReviewAction, user: User) -> None:
    if not can_close_action(a, user):
        fail(403, "只有負責人、主持人、建立人或管理員可以重新開啟")
    if a.status == "open":
        fail(409, "待辦尚未結案")
    if a.review.status == "closed":
        fail(409, "會議已結案，請先重新開啟會議")
    a.status = "open"
    a.closed_by_id = None
    a.closed_at = None
    a.reminded_on = None
    db.flush()
    audit.log(db, user, "dr_action_reopen", "design_review", a.review_id, number=f"{a.review.number}-{a.seq}")


def _action_options():
    return (
        selectinload(DesignReviewAction.review).selectinload(DesignReview.project),
        selectinload(DesignReviewAction.review).selectinload(DesignReview.chair),
        selectinload(DesignReviewAction.owner),
        selectinload(DesignReviewAction.closed_by),
        selectinload(DesignReviewAction.document).selectinload(Document.versions),
    )


def search_actions(db: Session, *, owner_id: int | None = None, status: str = "open", project_id: int | None = None,
                   q: str = "") -> list[DesignReviewAction]:
    stmt = select(DesignReviewAction).join(DesignReview).options(*_action_options())
    if owner_id:
        stmt = stmt.where(DesignReviewAction.owner_id == owner_id)
    now = today()
    if status in ("open", "overdue"):
        stmt = stmt.where(DesignReviewAction.status == "open")
    elif status == "closed":
        stmt = stmt.where(DesignReviewAction.status != "open")
    if status == "overdue":
        stmt = stmt.where(DesignReviewAction.due_date < now)
    if project_id:
        stmt = stmt.where(DesignReview.project_id == project_id)
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(DesignReviewAction.title.ilike(like), DesignReviewAction.detail.ilike(like), DesignReview.number.ilike(like)))
    stmt = stmt.order_by(DesignReviewAction.status, DesignReviewAction.due_date.asc().nulls_last(), DesignReviewAction.id)
    return list(db.scalars(stmt).all())


def _related_actions(db: Session, doc_ids: list[int]) -> list[DesignReviewAction]:
    if not doc_ids:
        return []
    reviewed = select(DesignReviewDocument.review_id).where(DesignReviewDocument.document_id.in_(doc_ids))
    stmt = (select(DesignReviewAction).options(*_action_options())
            .where(or_(DesignReviewAction.document_id.in_(doc_ids),
                       (DesignReviewAction.document_id.is_(None)) & (DesignReviewAction.review_id.in_(reviewed))))
            .order_by(DesignReviewAction.review_id, DesignReviewAction.seq))
    return list(db.scalars(stmt).all())


def _concerns(a: DesignReviewAction, doc_id: int) -> bool:
    if a.document_id is not None:
        return a.document_id == doc_id
    return any(x.document_id == doc_id for x in a.review.documents)


def for_document(db: Session, doc: Document, user: User) -> dict:
    rows = db.scalars(select(DesignReviewDocument).where(DesignReviewDocument.document_id == doc.id)).all()
    reviews = [load(db, x.review_id) for x in rows]
    acts = _related_actions(db, [doc.id])
    extra = {a.review_id for a in acts} - {r.id for r in reviews}
    reviews += [load(db, i) for i in sorted(extra)]
    reviewed_rev = {x.review_id: x.revision for x in rows}
    return {
        "reviews": [{**review_out(r, full=False), "reviewed_revision": reviewed_rev.get(r.id)} for r in reviews],
        "actions": [action_out(a, user) for a in acts],
        "open": sum(1 for a in acts if a.status == "open"),
        "config": get_config(db),
    }


# ---------------------------------------------------------------- 送審檢查


def precheck(db: Session, docs: list[Document]) -> dict:
    cfg = get_config(db)
    out = {"enabled": cfg["enabled"], "on_submit": cfg["on_submit"], "items": [], "blocked": False}
    if not cfg["enabled"] or cfg["on_submit"] == "off" or not docs:
        return out
    acts = [a for a in _related_actions(db, [d.id for d in docs]) if a.status == "open"]
    for a in acts:
        for d in docs:
            if _concerns(a, d.id):
                out["items"].append({**action_out(a), "for_document": {"id": d.id, "full_number": d.full_number}})
                break
    out["blocked"] = cfg["on_submit"] == "block" and bool(out["items"])
    return out


def submit_guard(db: Session, docs: list[Document]) -> None:
    r = precheck(db, docs)
    if r["blocked"]:
        x = r["items"][0]
        more = f" 等 {len(r['items'])} 項" if len(r["items"]) > 1 else ""
        fail(422, f"設計審查待辦未結案：{x['for_document']['full_number']} 的 {x['label']}「{x['title'][:40]}」{more}，請先結案")


# ---------------------------------------------------------------- 提醒


def send_reminders(db: Session, now: date | None = None) -> dict:
    now = now or today()
    cfg = get_config(db)
    if not cfg["enabled"]:
        return {"dr_due": 0, "dr_overdue": 0}
    from datetime import timedelta

    limit = now + timedelta(days=cfg["remind_days"])
    rows = db.scalars(select(DesignReviewAction).options(*_action_options())
                      .where(DesignReviewAction.status == "open", DesignReviewAction.due_date.is_not(None),
                             DesignReviewAction.due_date <= limit, DesignReviewAction.owner_id.is_not(None))).all()
    due = overdue = 0
    for a in rows:
        if a.reminded_on == now:
            continue
        r = a.review
        late = (now - a.due_date).days
        if late > 0:
            overdue += 1
            title = f"設計審查待辦逾期 {late} 天：{r.number}-{a.seq}"
            users = [a.owner, r.chair]
        else:
            due += 1
            title = f"設計審查待辦{'今天' if late == 0 else f'{-late} 天後'}到期：{r.number}-{a.seq}"
            users = [a.owner]
        notify(db, users, title, f"{a.title}（期限 {a.due_date}，負責人 {a.owner.display_name}）。來自 {r.number} {r.title}",
               f"/design-reviews/{r.id}")
        a.reminded_on = now
    db.flush()
    return {"dr_due": due, "dr_overdue": overdue}


# ---------------------------------------------------------------- 匯出


def _style(ws, widths):
    from openpyxl.styles import Alignment, Font, PatternFill

    fill = PatternFill("solid", fgColor=pdf_brand.XLSX_HEAD)
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = fill
    for i, w in enumerate(widths):
        ws.column_dimensions[chr(65 + i)].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "A2"


ACTION_HEADS = ["編號", "待辦", "說明", "負責人", "期限", "嚴重度", "文件", "狀態", "處理說明", "結案人", "結案時間"]


def _action_row(a: DesignReviewAction) -> list:
    return [f"{a.review.number}-{a.seq}", a.title, a.detail, a.owner.display_name if a.owner else "", a.due_date,
            SEVERITY.get(a.severity, a.severity), a.document.full_number if a.document else "",
            ACTION_STATUS.get(a.status, a.status) + (f"（逾期 {overdue_days(a)} 天）" if overdue_days(a) else ""),
            a.resolution, a.closed_by.display_name if a.closed_by else "",
            a.closed_at.strftime("%Y-%m-%d") if a.closed_at else ""]


def export_review(r: DesignReview) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font

    wb = Workbook()
    ws = wb.active
    ws.title = "會議紀錄"
    info = [
        ("編號", r.number), ("會議名稱", r.title), ("階段", STAGES.get(r.stage, r.stage)),
        ("專案", f"{r.project.code} {r.project.name}" if r.project else ""), ("日期", r.held_on), ("地點", r.location),
        ("主持人", r.chair.display_name if r.chair else ""), ("與會人", "、".join(u.display_name for u in r.attendees)),
        ("外部與會者", r.external_attendees), ("狀態", STATUS.get(r.status, r.status)), ("結論", CONCLUSIONS.get(r.conclusion, "")),
        ("會議紀要", r.minutes),
    ]
    for k, v in info:
        ws.append([k, v])
    ws.column_dimensions["A"].width = 14
    ws.column_dimensions["B"].width = 90
    for row in ws.iter_rows():
        row[0].font = Font(bold=True)
        row[1].alignment = Alignment(wrap_text=True, vertical="top")
    ws2 = wb.create_sheet("審查文件")
    ws2.append(["編號", "名稱", "審查版次", "目前版次"])
    for x in r.documents:
        ws2.append([x.document.doc_number or "", x.document.title, x.revision, x.document.revision])
    _style(ws2, [22, 36, 10, 10])
    ws3 = wb.create_sheet("待辦")
    ws3.append(ACTION_HEADS)
    for a in r.actions:
        ws3.append(_action_row(a))
    _style(ws3, [14, 32, 32, 10, 12, 8, 18, 14, 32, 10, 12])
    if r.ai_prep:  # P91 AI 審查重點
        from app.services.ai.dr_ai import TOPICS

        ws4 = wb.create_sheet("審查重點")
        ws4.append(["類別", "面向", "內容", "出處", "已提問"])
        if r.ai_prep.get("text"):
            ws4.append(["摘要", "", r.ai_prep["text"], "", ""])
        def refs(x: dict) -> str:
            return "、".join(y.get("number", "") for y in x.get("refs") or [])

        for f in r.ai_prep.get("focus") or []:
            ws4.append(["審查重點", TOPICS.get(f.get("topic"), ""), f.get("text", ""), refs(f), ""])
        for q in r.ai_prep.get("questions") or []:
            ws4.append(["提問", "", q.get("text", ""), refs(q), "✔" if q.get("asked") else ""])
        _style(ws4, [12, 12, 70, 24, 8])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_actions(rows: list[DesignReviewAction]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "設計審查待辦"
    ws.append(["會議", "階段", "專案", *ACTION_HEADS])
    for a in rows:
        r = a.review
        ws.append([f"{r.number} {r.title}", STAGES.get(r.stage, r.stage), r.project.code if r.project else "", *_action_row(a)])
    _style(ws, [30, 16, 12, 14, 32, 32, 10, 12, 8, 18, 14, 32, 10, 12])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

"""定期複審（P27）：設計規範、表單範本、外購件型錄發行後依週期提醒負責人複審。

- 到期日 = （最新發行日與上次確認日取較晚者）＋ 週期（月），存在 documents.review_due
- 負責人一鍵「確認仍有效」（不出新版、不走審核）或「需改版」（開新版次；規定要 ECN 時改建 ECR 草稿）
- 逾期只標示與提醒，不擋下載
"""

import calendar
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models import DocState, DocType, Document, PeriodicReview, Role, SystemSetting, User, utcnow
from app.services import audit
from app.services.notify import notify
from app.services.versioning import VersioningError

KEY = "periodic_review"
TYPES = ("standard", "form", "catalog")
TYPE_LABEL = {"standard": "設計規範", "form": "表單範本", "catalog": "外購件型錄"}
DEFAULTS: dict = {"enabled": True, "months": {"standard": 24, "form": 24, "catalog": 12}, "remind_days": 30}
STATUS_LABEL = {"ok": "有效", "due_soon": "即將複審", "overdue": "逾期未複審", "revising": "改版中", "none": "不需複審"}
WEEKLY = 7
MAX_MONTHS = 120


# ---------------------------------------------------------------- 日期


def add_months(d: date, months: int) -> date:
    m = d.month - 1 + months
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def local_date(dt: datetime | None) -> date | None:
    if dt is None:
        return None
    from app.config import get_settings

    try:
        tz = ZoneInfo(get_settings().timezone)
    except (ZoneInfoNotFoundError, ValueError):
        tz = timezone(timedelta(hours=8))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(tz).date()


def today() -> date:
    from app.services.workflow import today as _today

    return _today()


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = dict(row.value) if row else {}
    months = {**DEFAULTS["months"], **{k: int(x) for k, x in (v.get("months") or {}).items() if k in TYPES}}
    return {
        "enabled": bool(v.get("enabled", DEFAULTS["enabled"])),
        "months": months,
        "remind_days": int(v.get("remind_days", DEFAULTS["remind_days"])),
    }


def save_config(db: Session, value: dict, user: User) -> dict:
    value = value or {}
    months = {}
    for t in TYPES:
        try:
            n = int((value.get("months") or {}).get(t, DEFAULTS["months"][t]))
        except (TypeError, ValueError):
            raise VersioningError(422, "複審週期必須是整數（月）")
        if n < 0 or n > MAX_MONTHS:
            raise VersioningError(422, f"複審週期要在 0～{MAX_MONTHS} 個月之間（0 = 不需複審）")
        months[t] = n
    try:
        remind = int(value.get("remind_days", DEFAULTS["remind_days"]))
    except (TypeError, ValueError):
        raise VersioningError(422, "提前提醒天數必須是整數")
    if remind < 0 or remind > 365:
        raise VersioningError(422, "提前提醒天數要在 0～365 天之間")
    cfg = {"enabled": bool(value.get("enabled", True)), "months": months, "remind_days": remind}
    row = db.get(SystemSetting, KEY) or SystemSetting(key=KEY)
    row.value = cfg
    row.updated_by_id = user.id
    db.add(row)
    db.flush()
    n = refresh_all(db)
    audit.log(db, user, "periodic_review_settings", "system", None, **cfg, recomputed=n)
    return cfg


# ---------------------------------------------------------------- 到期日與狀態


def applies(doc: Document) -> bool:
    return doc.doc_type.value in TYPES


def owner(doc: Document) -> User:
    return doc.review_owner or doc.created_by


def months_for(db: Session, doc: Document, cfg: dict | None = None) -> tuple[int, str]:
    """（週期, 來源 custom／default）。"""
    if doc.review_months is not None:
        return doc.review_months, "custom"
    cfg = cfg or get_config(db)
    return cfg["months"].get(doc.doc_type.value, 0), "default"


def recompute(db: Session, doc: Document, cfg: dict | None = None) -> date | None:
    cfg = cfg or get_config(db)
    due = None
    latest = doc.latest_released_version
    months, _ = months_for(db, doc, cfg)
    if applies(doc) and cfg["enabled"] and months > 0 and latest and doc.state != DocState.obsolete:
        base = max(d for d in (local_date(latest.released_at), local_date(doc.last_reviewed_at)) if d)
        due = add_months(base, months)
    if due != doc.review_due:
        doc.review_due = due
        doc.review_reminded_on = None
    return due


def refresh_all(db: Session) -> int:
    cfg = get_config(db)
    docs = db.scalars(select(Document).where(Document.doc_type.in_([DocType(t) for t in TYPES]))).all()
    for d in docs:
        recompute(db, d, cfg)
    db.flush()
    return len(docs)


def _last(db: Session, doc: Document) -> PeriodicReview | None:
    return db.scalars(
        select(PeriodicReview).where(PeriodicReview.document_id == doc.id).order_by(PeriodicReview.id.desc())
    ).first()


_UNSET = object()


def status(db: Session, doc: Document, cfg: dict | None = None, now: date | None = None, last=_UNSET) -> str:
    cfg = cfg or get_config(db)
    if not applies(doc) or not cfg["enabled"] or doc.state == DocState.obsolete:
        return "none"
    if doc.state in (DocState.in_work, DocState.in_review) and doc.latest_released_version:
        last = _last(db, doc) if last is _UNSET else last
        if last and last.result == "revise":
            return "revising"
    if doc.review_due is None:
        return "none"
    now = now or today()
    if doc.review_due < now:
        return "overdue"
    if doc.review_due <= now + timedelta(days=cfg["remind_days"]):
        return "due_soon"
    return "ok"


def _user(u: User | None) -> dict | None:
    return {"id": u.id, "username": u.username, "display_name": u.display_name} if u else None


def info_many(db: Session, docs: list[Document], cfg: dict | None = None) -> dict[int, dict | None]:
    """info 的批次版（文件清單用）：最後一次複審與負責人一次查出，查詢數不隨筆數增加。"""
    targets = [d for d in docs if applies(d)]
    out: dict[int, dict | None] = {d.id: None for d in docs}
    if not targets:
        return out
    cfg = cfg or get_config(db)
    ids = [d.id for d in targets]
    latest = select(func.max(PeriodicReview.id)).where(PeriodicReview.document_id.in_(ids)).group_by(PeriodicReview.document_id)
    lasts = {r.document_id: r for r in db.scalars(select(PeriodicReview).where(PeriodicReview.id.in_(latest))).all()}
    owner_ids = {d.review_owner_id for d in targets if d.review_owner_id} | {d.created_by_id for d in targets}
    if owner_ids:
        db.scalars(select(User).where(User.id.in_(owner_ids))).all()  # 放進 identity map，之後的關聯不再查詢
    for d in targets:
        out[d.id] = info(db, d, cfg, last=lasts.get(d.id))
    return out


def info(db: Session, doc: Document, cfg: dict | None = None, last=_UNSET) -> dict | None:
    if not applies(doc):
        return None
    cfg = cfg or get_config(db)
    months, source = months_for(db, doc, cfg)
    last = _last(db, doc) if last is _UNSET else last
    st = status(db, doc, cfg, last=last)
    return {
        "status": st,
        "status_label": STATUS_LABEL[st],
        "due": doc.review_due,
        "days_left": (doc.review_due - today()).days if doc.review_due else None,
        "owner": _user(owner(doc)),
        "owner_custom": doc.review_owner_id is not None,
        "months": months,
        "months_source": source,
        "last_reviewed_at": doc.last_reviewed_at,
        "last_result": last.result if last else None,
        "enabled": cfg["enabled"],
    }


def history(db: Session, doc: Document) -> list[dict]:
    rows = db.scalars(
        select(PeriodicReview).where(PeriodicReview.document_id == doc.id).order_by(PeriodicReview.id.desc())
    ).all()
    return [
        {
            "id": r.id,
            "result": r.result,
            "comment": r.comment,
            "user": _user(r.user),
            "revision": r.version.revision if r.version else None,
            "created_at": r.created_at,
        }
        for r in rows
    ]


# ---------------------------------------------------------------- 動作


def _check(db: Session, doc: Document, user: User) -> None:
    if user.role not in (Role.admin, Role.engineer):
        raise VersioningError(403, "只有工程師與管理員可以複審")
    if not applies(doc):
        raise VersioningError(422, "只有設計規範、表單範本與外購件型錄需要定期複審")


def confirm(db: Session, doc: Document, user: User, comment: str) -> PeriodicReview:
    _check(db, doc, user)
    comment = (comment or "").strip()
    if not comment:
        raise VersioningError(422, "請填寫複審說明（例如：已核對引用標準仍為現行版）")
    if doc.state != DocState.released:
        raise VersioningError(409, "只有「已發行」的文件可以確認仍有效")
    r = PeriodicReview(document=doc, version=doc.latest_released_version, result="valid", comment=comment[:2000], user=user)
    db.add(r)
    doc.last_reviewed_at = utcnow()
    recompute(db, doc)
    doc.review_reminded_on = None
    db.flush()
    audit.log(db, user, "periodic_review_confirm", "document", doc.id, number=doc.full_number, due=str(doc.review_due))
    return r


def request_revision(db: Session, doc: Document, user: User, comment: str) -> dict:
    from app.config import get_settings
    from app.services import changes, versioning

    _check(db, doc, user)
    comment = (comment or "").strip()
    if not comment:
        raise VersioningError(422, "請說明需要修改的地方")
    if doc.state != DocState.released:
        raise VersioningError(409, "只有「已發行」的文件可以提出改版")
    r = PeriodicReview(document=doc, version=doc.latest_released_version, result="revise", comment=comment[:2000], user=user)
    db.add(r)
    out: dict = {}
    if get_settings().require_ecn_for_revise:
        ecr = changes.create_ecr(
            db,
            user,
            title=f"定期複審：{doc.full_number or doc.doc_number or ''} {doc.title} 需改版"[:255],
            reason=f"定期複審結果：需改版\n{comment}",
            project_id=doc.project_id,
            document_ids=[doc.id],
        )
        out = {"ecr_id": ecr.id, "ecr_number": ecr.number}
    else:
        v = versioning.revise(db, doc, user, f"定期複審：{comment}"[:500])
        out = {"revision": v.revision}
    db.flush()
    audit.log(db, user, "periodic_review_revise", "document", doc.id, number=doc.full_number, **out)
    return out


def update(db: Session, doc: Document, user: User, owner_id: int | None, months: int | None) -> None:
    _check(db, doc, user)
    if owner_id is not None:
        u = db.get(User, owner_id)
        if not u or not u.is_active:
            raise VersioningError(422, "找不到這位負責人")
        if u.role == Role.viewer:
            raise VersioningError(422, "負責人必須是工程師或管理員")
    if months is not None and (months < 0 or months > MAX_MONTHS):
        raise VersioningError(422, f"複審週期要在 0～{MAX_MONTHS} 個月之間（0 = 不需複審）")
    doc.review_owner_id = owner_id
    doc.review_months = months
    recompute(db, doc)
    db.flush()
    audit.log(db, user, "periodic_review_update", "document", doc.id, number=doc.full_number, owner=owner_id, months=months)


def on_released(db: Session, doc: Document, user: User) -> None:
    """發行新版次：從新發行日重算，清除提醒紀錄。"""
    if applies(doc):
        doc.review_reminded_on = None
        recompute(db, doc)


# ---------------------------------------------------------------- 查詢


def _base(db: Session):
    return select(Document).where(Document.doc_type.in_([DocType(t) for t in TYPES]), Document.state != DocState.obsolete)


def _status_filter(stmt, st: str, cfg: dict, now: date):
    soon = now + timedelta(days=cfg["remind_days"])
    if st == "overdue":
        return stmt.where(Document.state == DocState.released, Document.review_due < now)
    if st == "due_soon":
        return stmt.where(Document.state == DocState.released, Document.review_due >= now, Document.review_due <= soon)
    if st == "attention":  # 逾期＋即將到期
        return stmt.where(Document.state == DocState.released, Document.review_due <= soon)
    if st == "revising":
        last = (
            select(PeriodicReview.result)
            .where(PeriodicReview.document_id == Document.id)
            .order_by(PeriodicReview.id.desc())
            .limit(1)
            .scalar_subquery()
        )
        return stmt.where(Document.state.in_([DocState.in_work, DocState.in_review]), last == "revise")
    if st == "ok":
        return stmt.where(Document.state == DocState.released, Document.review_due > soon)
    return stmt.where(Document.review_due.is_not(None))


def _mine(stmt, user: User):
    return stmt.where(
        or_(Document.review_owner_id == user.id, (Document.review_owner_id.is_(None)) & (Document.created_by_id == user.id))
    )


def doc_out(db: Session, d: Document, cfg: dict) -> dict:
    latest = d.latest_released_version
    return {
        "id": d.id,
        "doc_number": d.full_number,
        "title": d.title,
        "doc_type": d.doc_type.value,
        "state": d.state.value,
        "revision": latest.revision if latest else d.revision,
        "released_at": latest.released_at if latest else None,
        "periodic_review": info(db, d, cfg),
    }


def search(db: Session, user: User, st: str = "attention", doc_type: str | None = None, mine: bool = False,
           page: int = 1, page_size: int = 50) -> dict:
    cfg = get_config(db)
    if not cfg["enabled"]:
        return {"total": 0, "items": [], "enabled": False}
    stmt = _status_filter(_base(db), st, cfg, today())
    if doc_type in TYPES:
        stmt = stmt.where(Document.doc_type == DocType(doc_type))
    if mine:
        stmt = _mine(stmt, user)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(Document.review_due.is_(None), Document.review_due, Document.id).offset((page - 1) * page_size).limit(page_size)).all()
    return {"total": total, "items": [doc_out(db, d, cfg) for d in rows], "enabled": True}


def for_user(db: Session, user: User, limit: int = 10) -> tuple[int, list[dict]]:
    cfg = get_config(db)
    if not cfg["enabled"]:
        return 0, []
    stmt = _mine(_status_filter(_base(db), "attention", cfg, today()), user)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(Document.review_due).limit(limit)).all()
    return total, [doc_out(db, d, cfg) for d in rows]


# ---------------------------------------------------------------- 提醒


def send_reminders(db: Session, now: date | None = None) -> dict:
    """每日排程：即將到期通知一次；逾期每 7 天通知一次；管理員每週一則彙總（呼叫端負責 commit）。"""
    cfg = get_config(db)
    if not cfg["enabled"]:
        return {"periodic_review_due": 0, "periodic_review_overdue": 0}
    now = now or today()
    soon = now + timedelta(days=cfg["remind_days"])
    docs = db.scalars(
        _base(db).where(Document.state == DocState.released, Document.review_due.is_not(None), Document.review_due <= soon)
    ).all()
    n_due = n_over = 0
    overdue = []
    for d in docs:
        number = d.full_number or d.doc_number or ""
        if d.review_due < now:
            overdue.append(d)
            if d.review_reminded_on is not None and d.review_reminded_on >= d.review_due and (now - d.review_reminded_on).days < WEEKLY:
                continue
            days = (now - d.review_due).days
            notify(
                db,
                [owner(d)],
                f"逾期未複審：{number} {d.title}",
                f"{TYPE_LABEL[d.doc_type.value]}複審到期日 {d.review_due}，已逾期 {days} 天。請確認是否仍有效，或提出改版。",
                f"/documents/{d.id}",
            )
            n_over += 1
        else:
            if d.review_reminded_on is not None:
                continue
            notify(
                db,
                [owner(d)],
                f"即將複審：{number} {d.title}",
                f"{TYPE_LABEL[d.doc_type.value]}複審到期日 {d.review_due}（{(d.review_due - now).days} 天後）。請確認是否仍有效，或提出改版。",
                f"/documents/{d.id}",
            )
            n_due += 1
        d.review_reminded_on = now
    sent_digest = False
    if overdue:
        row = db.get(SystemSetting, KEY + "_digest") or SystemSetting(key=KEY + "_digest", value={})
        last = row.value.get("sent_on") if row.value else None
        if not last or (now - date.fromisoformat(last)).days >= WEEKLY:
            admins = db.scalars(select(User).where(User.role == Role.admin, User.is_active.is_(True))).all()
            notify(
                db,
                admins,
                f"{len(overdue)} 份文件逾期未複審",
                "、".join(f"{d.full_number or d.doc_number} {d.title}" for d in overdue[:10]) + ("…" if len(overdue) > 10 else ""),
                "/periodic-review?status=overdue",
            )
            row.value = {"sent_on": now.isoformat()}
            db.add(row)
            sent_digest = True
    db.flush()
    return {"periodic_review_due": n_due, "periodic_review_overdue": n_over, "periodic_review_digest": sent_digest}

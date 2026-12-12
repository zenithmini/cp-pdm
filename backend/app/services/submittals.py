"""廠商送審（P30）：製造廠、加工廠、設備供應商送來的資料，由設計單位審查並回覆 A／B／C／D。

- 工程師開「送審項目」，系統給一個專屬連結（不用帳號），可自動寄給收件單位
- 廠商從連結上傳檔案（每一次是一版），狀態改為審查中，通知主審與會簽同仁
- 會簽同仁留內部意見（廠商看不到）；主審給結果代碼與意見，可附標註檔
- A／D 結案；B／C 待廠商修正，廠商上傳下一版
- 審查逾期提醒主審（每 3 天），廠商逾期未送提醒建立人（每 7 天）
"""

import io
import logging
import tempfile
import zipfile
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.models import (
    AuditLog,
    Project,
    Recipient,
    Role,
    Submittal,
    SubmittalComment,
    SubmittalFile,
    SubmittalReviewer,
    SubmittalRound,
    SystemSetting,
    User,
    utcnow,
)
from app.services import audit, vendor_link
from app.services.notify import notify, queue_email
from app.services.versioning import VersioningError

log = logging.getLogger("pdm.submittals")

KEY = "submittals"
DEFAULTS = {"enabled": True, "review_days": 7, "expire_days": 180, "auto_email": True}
STATUS_LABEL = {"waiting": "等廠商送", "reviewing": "審查中", "revise": "待廠商修正", "approved": "結案", "cancelled": "作廢"}
OPEN = ("waiting", "reviewing", "revise")
CODES = {"A": "核可", "B": "依意見修改後核可", "C": "退回修改", "D": "僅供參考／不需回覆"}
MAX_FILES = 20
MAX_FILE_BYTES = 200 * 1024 * 1024
MAX_RESULT_BYTES = 50 * 1024 * 1024
REVIEW_REMIND_EVERY = 3
VENDOR_REMIND_EVERY = 7
PORTAL_ACTIONS = ("submittal_link", "submittal_send", "submittal_revoke", "submittal_portal_view",
                  "submittal_portal_submit", "submittal_portal_download")


def fail(status: int, message: str):
    raise VersioningError(status, message)


def today() -> date:
    from app.services.periodic_review import local_date

    return local_date(utcnow())


def _local_date(dt):
    from app.services.periodic_review import local_date

    return local_date(dt) if dt else None


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = dict(row.value) if row else {}
    return {
        "enabled": bool(v.get("enabled", DEFAULTS["enabled"])),
        "review_days": int(v.get("review_days", DEFAULTS["review_days"])),
        "expire_days": int(v.get("expire_days", DEFAULTS["expire_days"])),
        "auto_email": bool(v.get("auto_email", DEFAULTS["auto_email"])),
    }


def save_config(db: Session, value: dict, user: User) -> dict:
    value = value or {}
    try:
        review_days = int(value.get("review_days", DEFAULTS["review_days"]))
        expire_days = int(value.get("expire_days", DEFAULTS["expire_days"]))
    except (TypeError, ValueError):
        fail(422, "天數必須是整數")
    if not 1 <= review_days <= 90:
        fail(422, "審查天數要在 1～90 天之間")
    if not 1 <= expire_days <= 730:
        fail(422, "連結有效天數要在 1～730 天之間")
    cfg = {"enabled": bool(value.get("enabled", True)), "review_days": review_days, "expire_days": expire_days,
           "auto_email": bool(value.get("auto_email", True))}
    row = db.get(SystemSetting, KEY)
    if row:
        row.value = cfg
    else:
        db.add(SystemSetting(key=KEY, value=cfg))
    audit.log(db, user, "submittal_settings", "system", None, **cfg)
    db.flush()
    return cfg


# ---------------------------------------------------------------- 讀取與輸出


def load(db: Session, sid: int) -> Submittal:
    s = db.scalar(
        select(Submittal)
        .where(Submittal.id == sid)
        .options(
            selectinload(Submittal.rounds).selectinload(SubmittalRound.files),
            selectinload(Submittal.rounds).selectinload(SubmittalRound.comments),
            selectinload(Submittal.co_reviewers),
        )
    )
    if not s:
        fail(404, "找不到送審項目")
    return s


def latest(s: Submittal) -> SubmittalRound | None:
    return s.rounds[-1] if s.rounds else None


def is_overdue(s: Submittal, now: date | None = None) -> str:
    """'' / review（審查逾期）/ vendor（廠商逾期未送）。"""
    now = now or today()
    r = latest(s)
    if s.status == "reviewing" and r and r.review_due and r.review_due < now:
        return "review"
    if s.status in ("waiting", "revise") and s.due_date and s.due_date < now:
        return "vendor"
    return ""


def url_for(s: Submittal) -> str:
    return f"{vendor_link.base_url()}/s/{s.portal_token}" if s.portal_token else ""


def _user(u: User | None) -> dict | None:
    return {"id": u.id, "name": u.display_name} if u else None


def brief(s: Submittal, now: date | None = None) -> dict:
    r = latest(s)
    return {
        "id": s.id,
        "number": s.number,
        "title": s.title,
        "project": {"id": s.project.id, "code": s.project.code, "name": s.project.name} if s.project else None,
        "recipient_id": s.recipient_id,
        "vendor_name": s.vendor_name,
        "vendor_contact": s.vendor_contact,
        "reviewer": _user(s.reviewer),
        "status": s.status,
        "due_date": s.due_date,
        "round_count": len(s.rounds),
        "last_code": next((x.code for x in reversed(s.rounds) if x.code), ""),
        "last_submitted_at": r.submitted_at if r else None,
        "review_due": r.review_due if r and s.status == "reviewing" else None,
        "overdue": is_overdue(s, now),
        "created_by": s.created_by.display_name,
        "created_at": s.created_at,
        "closed_at": s.closed_at,
    }


def _file_out(f: SubmittalFile) -> dict:
    return {"id": f.id, "filename": f.filename, "size": f.size}


def round_out(r: SubmittalRound, internal: bool = True) -> dict:
    d = {
        "id": r.id,
        "seq": r.seq,
        "submitted_at": r.submitted_at,
        "submitter_name": r.submitter_name,
        "submitter_note": r.submitter_note,
        "files": [_file_out(f) for f in r.files],
        "code": r.code,
        "code_label": CODES.get(r.code, ""),
        "comment": r.comment,
        "decided_at": r.decided_at,
        "result_filename": r.result_filename if r.result_file_id else "",
        "review_due": r.review_due,
    }
    if internal:
        d["decided_by"] = r.decided_by.display_name if r.decided_by else None
        d["comments"] = [{"id": c.id, "user": c.user.display_name, "body": c.body, "created_at": c.created_at} for c in r.comments]
    return d


def portal_out(s: Submittal) -> dict:
    email = s.recipient.email if s.recipient else ""
    return {
        "url": url_for(s),
        "state": vendor_link.link_state(s),
        "expires_at": s.portal_expires_at,
        "sent_at": s.portal_sent_at,
        "opened_at": s.portal_opened_at,
        "recipient_email": email,
        "can_email": bool(email and get_settings().smtp_host),
        "smtp": bool(get_settings().smtp_host),
    }


def out(db: Session, s: Submittal, user: User | None = None) -> dict:
    return {
        **brief(s),
        "spec_ref": s.spec_ref,
        "description": s.description,
        "review_days": s.review_days,
        "cancel_reason": s.cancel_reason,
        "co_reviewers": [_user(c.user) for c in s.co_reviewers],
        "rounds": [round_out(r) for r in s.rounds],
        "portal": portal_out(s),
        "can_decide": bool(user and can_decide(s, user)),
        "can_comment": bool(user and can_comment(s, user)),
        "activity": activity(db, s),
    }


def activity(db: Session, s: Submittal, limit: int = 50) -> list[dict]:
    rows = db.scalars(
        select(AuditLog)
        .where(AuditLog.entity_type == "submittal", AuditLog.entity_id == s.id, AuditLog.action.in_(PORTAL_ACTIONS))
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(limit)
    ).all()
    return [{"at": r.created_at, "action": r.action, "user": r.user.display_name if r.user else None, "detail": r.detail or {}} for r in rows]


# ---------------------------------------------------------------- 權限


def can_decide(s: Submittal, user: User) -> bool:
    return user.role == Role.admin or (s.reviewer_id is not None and s.reviewer_id == user.id)


def can_comment(s: Submittal, user: User) -> bool:
    return user.role in (Role.admin, Role.engineer) or any(c.user_id == user.id for c in s.co_reviewers)


# ---------------------------------------------------------------- 建立與管理


def _apply(db: Session, s: Submittal, data: dict) -> None:
    if "title" in data:
        title = (data.get("title") or "").strip()
        if not title:
            fail(422, "請填寫送審標題")
        s.title = title[:255]
    if "recipient_id" in data:
        r = db.get(Recipient, data["recipient_id"]) if data.get("recipient_id") else None
        if r is None:
            fail(422, "請選擇送審廠商（通訊錄的收件單位）")
        s.recipient = r
        s.vendor_name, s.vendor_contact = r.name, r.contact
    if "project_id" in data:
        pid = data.get("project_id")
        if pid and not db.get(Project, pid):
            fail(404, "找不到專案")
        s.project_id = pid or None
    if "reviewer_id" in data:
        u = db.get(User, data["reviewer_id"]) if data.get("reviewer_id") else None
        if u is None or not u.is_active:
            fail(422, "請指定主審")
        if u.role == Role.viewer:
            fail(422, "主審必須是工程師或管理員")
        s.reviewer = u
    for k in ("spec_ref", "description"):
        if k in data:
            setattr(s, k, (data.get(k) or "").strip())
    if "due_date" in data:
        s.due_date = data.get("due_date")
    if "review_days" in data and data.get("review_days") is not None:
        n = int(data["review_days"])
        if not 1 <= n <= 90:
            fail(422, "審查天數要在 1～90 天之間")
        s.review_days = n


def create(db: Session, user: User, data: dict) -> Submittal:
    cfg = get_config(db)
    if not cfg["enabled"]:
        fail(403, "廠商送審目前沒有開放")
    s = Submittal(created_by=user, status="waiting", review_days=cfg["review_days"])
    db.add(s)
    data = {"title": "", "recipient_id": None, "reviewer_id": None, **data}
    _apply(db, s, data)
    db.flush()
    s.number = f"SB-{s.id:05d}"
    set_reviewers(db, s, user, data.get("co_reviewer_ids") or [], log_it=False)
    audit.log(db, user, "submittal_create", "submittal", s.id, number=s.number, vendor=s.vendor_name, title=s.title)
    ensure_link(db, s, user)
    if cfg["auto_email"] and s.recipient and s.recipient.email and get_settings().smtp_host:
        send_link(db, s, user)
    db.flush()
    return s


def _ensure_open(s: Submittal) -> None:
    if s.status not in OPEN:
        fail(409, f"送審項目已{STATUS_LABEL[s.status]}")


def update(db: Session, s: Submittal, user: User, data: dict) -> None:
    _ensure_open(s)
    _apply(db, s, data)
    audit.log(db, user, "submittal_update", "submittal", s.id, number=s.number)
    db.flush()


def set_reviewers(db: Session, s: Submittal, user: User, ids: list[int], log_it: bool = True) -> None:
    ids = [i for i in dict.fromkeys(ids) if i and i != s.reviewer_id]
    users = [db.get(User, i) for i in ids]
    if any(u is None for u in users):
        fail(404, "找不到使用者")
    current = {c.user_id: c for c in s.co_reviewers}
    for uid, c in current.items():
        if uid not in ids:
            s.co_reviewers.remove(c)
    added = [u for u in users if u.id not in current]
    for u in added:
        s.co_reviewers.append(SubmittalReviewer(user=u))
    if log_it:
        audit.log(db, user, "submittal_reviewers", "submittal", s.id, number=s.number, users=[u.display_name for u in users])
        if s.status == "reviewing" and added:
            notify(db, added, f"請提供廠商送審意見：{s.number} {s.title}", f"{s.vendor_name} 第 {len(s.rounds)} 次送審，主審 {s.reviewer.display_name}。",
                   f"/submittals/{s.id}", exclude=user)
    db.flush()


def cancel(db: Session, s: Submittal, user: User, reason: str) -> None:
    _ensure_open(s)
    if not (reason or "").strip():
        fail(422, "請填寫作廢原因")
    s.status = "cancelled"
    s.cancel_reason = reason.strip()
    s.closed_at = utcnow()
    audit.log(db, user, "submittal_cancel", "submittal", s.id, number=s.number, reason=s.cancel_reason)
    db.flush()


# ---------------------------------------------------------------- 連結


def ensure_link(db: Session, s: Submittal, user: User | None, extend: bool = False) -> None:
    _ensure_open(s)
    created = not s.portal_token
    if created:
        s.portal_token = vendor_link.new_token(db, Submittal)
    if created or extend:
        s.portal_expires_at = utcnow() + timedelta(days=get_config(db)["expire_days"])
        audit.log(db, user, "submittal_link", "submittal", s.id, number=s.number, kind="create" if created else "extend",
                  expires=s.portal_expires_at.date().isoformat())
    db.flush()


def regenerate(db: Session, s: Submittal, user: User) -> None:
    _ensure_open(s)
    s.portal_token = None
    db.flush()
    ensure_link(db, s, user)
    audit.log(db, user, "submittal_revoke", "submittal", s.id, number=s.number, regenerated=True)


def revoke(db: Session, s: Submittal, user: User) -> None:
    if not s.portal_token:
        fail(409, "這個送審項目沒有廠商連結")
    s.portal_token = None
    s.portal_expires_at = None
    audit.log(db, user, "submittal_revoke", "submittal", s.id, number=s.number)
    db.flush()


def _vendor_email(s: Submittal) -> str:
    return ((s.recipient.email if s.recipient else "") or "").strip()


def _email_body(db: Session, s: Submittal, lead: list[str]) -> str:
    from app.services.transmittals import _company

    lines = [f"{s.vendor_contact or s.vendor_name} 您好：", "", *lead]
    lines += ["", "請用下面的連結上傳送審資料、查看審查結果：", url_for(s), "",
              f"連結有效至 {_local_date(s.portal_expires_at)}。此連結僅供貴單位使用，請勿轉寄。", "", f"{_company(db) or ''}".strip()]
    return "\n".join(lines).rstrip()


def send_link(db: Session, s: Submittal, user: User | None) -> None:
    _ensure_open(s)
    email = _vendor_email(s)
    if not email:
        fail(422, "收件單位沒有 Email，請到通訊錄補上，或複製連結自行傳給對方")
    if not get_settings().smtp_host:
        fail(422, "系統沒有設定寄信（SMTP），請複製連結自行傳給對方")
    if vendor_link.link_state(s) != "active":
        ensure_link(db, s, user, extend=True)
    lead = [f"請提送「{s.title}」（{s.number}）的送審資料。"]
    if s.spec_ref:
        lead.append(f"依據：{s.spec_ref}")
    if s.due_date:
        lead.append(f"請於 {s.due_date} 前送審。")
    queue_email(db, email, f"送審通知 {s.number}：{s.title}", _email_body(db, s, lead))
    s.portal_sent_at = utcnow()
    audit.log(db, user, "submittal_send", "submittal", s.id, number=s.number, to=email)
    db.flush()


# ---------------------------------------------------------------- 廠商端


def resolve(db: Session, token: str) -> Submittal:
    if not get_config(db)["enabled"]:
        fail(403, "廠商送審目前沒有開放")
    sid = db.scalar(select(Submittal.id).where(Submittal.portal_token == token[:32])) if token else None
    if not sid:
        fail(404, "連結無效或已收回，請洽設計單位")
    s = load(db, sid)
    if vendor_link.link_state(s) == "expired":
        fail(410, "連結已過期，請洽設計單位重新寄送")
    return s


def _vaudit(db: Session, action: str, s: Submittal, ip: str, **detail) -> None:
    audit.log(db, None, action, "submittal", s.id, number=s.number, ip=ip, **detail)


def _viewed_recently(db: Session, s: Submittal, ip: str) -> bool:
    rows = db.scalars(
        select(AuditLog.detail).where(
            AuditLog.action == "submittal_portal_view", AuditLog.entity_type == "submittal", AuditLog.entity_id == s.id,
            AuditLog.created_at >= utcnow() - timedelta(hours=24),
        )
    ).all()
    return any((d or {}).get("ip") == ip for d in rows)


def vendor_view(db: Session, s: Submittal, ip: str) -> dict:
    from app.services.transmittals import _company

    if s.status != "cancelled":
        if s.portal_opened_at is None:
            s.portal_opened_at = utcnow()
        if not _viewed_recently(db, s, ip):
            _vaudit(db, "submittal_portal_view", s, ip)
    return {
        "company": _company(db),
        "number": s.number,
        "title": s.title,
        "spec_ref": s.spec_ref,
        "description": s.description,
        "project": {"code": s.project.code, "name": s.project.name} if s.project else None,
        "vendor_name": s.vendor_name,
        "vendor_contact": s.vendor_contact,
        "status": s.status,
        "status_label": STATUS_LABEL[s.status],
        "cancel_reason": s.cancel_reason if s.status == "cancelled" else "",
        "due_date": s.due_date,
        "expires_on": _local_date(s.portal_expires_at),
        "can_submit": s.status in ("waiting", "revise"),
        "rounds": [round_out(r, internal=False) for r in s.rounds] if s.status != "cancelled" else [],
        "codes": CODES,
        "max_files": MAX_FILES,
        "max_file_mb": MAX_FILE_BYTES // (1024 * 1024),
    }


def vendor_submit(db: Session, s: Submittal, name: str, note: str, uploads: list, ip: str) -> SubmittalRound:
    from app.services.versioning import store_file

    if s.status == "cancelled":
        fail(410, "這個送審項目已作廢")
    if s.status == "reviewing":
        fail(409, "上一版還在審查中，審查結果出來後才能再送")
    if s.status == "approved":
        fail(409, "這個送審項目已經結案")
    name = (name or "").strip()
    if not name:
        fail(422, "請填寫送審人姓名")
    if not uploads:
        fail(422, "請至少附一個檔案")
    if len(uploads) > MAX_FILES:
        fail(422, f"每次最多 {MAX_FILES} 個檔案")
    now = today()
    r = SubmittalRound(seq=len(s.rounds) + 1, submitter_name=name[:100], submitter_note=(note or "").strip(), submitter_ip=ip[:64],
                       review_due=now + timedelta(days=s.review_days))
    for u in uploads:
        r.files.append(SubmittalFile(file=store_file(db, u), filename=u.filename[:255], size=u.size))
    s.rounds.append(r)
    s.status = "reviewing"
    s.reminded_on = None
    db.flush()
    _vaudit(db, "submittal_portal_submit", s, ip, name=r.submitter_name, seq=r.seq, files=[f.filename for f in r.files])
    users = [s.reviewer] + [c.user for c in s.co_reviewers]
    notify(db, users, f"廠商送審：{s.number} {s.title}（第 {r.seq} 次）",
           f"{s.vendor_name} {r.submitter_name} 送來 {len(r.files)} 個檔案，請於 {r.review_due} 前完成審查。\n{r.submitter_note}".strip(),
           f"/submittals/{s.id}")
    db.flush()
    return r


def _round(s: Submittal, rid: int) -> SubmittalRound:
    r = next((x for x in s.rounds if x.id == rid), None)
    if r is None:
        fail(404, "找不到這一次送審")
    return r


def vendor_file(db: Session, s: Submittal, fid: int, ip: str) -> SubmittalFile:
    if s.status == "cancelled":
        fail(410, "這個送審項目已作廢")
    f = next((f for r in s.rounds for f in r.files if f.id == fid), None)
    if f is None:
        fail(404, "找不到檔案")
    _vaudit(db, "submittal_portal_download", s, ip, file=f.filename)
    return f


def vendor_result_file(db: Session, s: Submittal, rid: int, ip: str) -> SubmittalRound:
    if s.status == "cancelled":
        fail(410, "這個送審項目已作廢")
    r = _round(s, rid)
    if not r.result_file_id:
        fail(404, "沒有審查附檔")
    _vaudit(db, "submittal_portal_download", s, ip, file=r.result_filename)
    return r


# ---------------------------------------------------------------- 內部審查


def add_comment(db: Session, s: Submittal, r: SubmittalRound, user: User, body: str) -> SubmittalComment:
    if not can_comment(s, user):
        fail(403, "只有主審、會簽同仁或工程師可以留意見")
    body = (body or "").strip()
    if not body:
        fail(422, "請填寫意見")
    c = SubmittalComment(user=user, body=body)
    r.comments.append(c)
    audit.log(db, user, "submittal_comment", "submittal", s.id, number=s.number, seq=r.seq)
    notify(db, [s.reviewer], f"廠商送審有新意見：{s.number} {s.title}", f"{user.display_name}：{body[:200]}", f"/submittals/{s.id}", exclude=user)
    db.flush()
    return c


def decide(db: Session, s: Submittal, r: SubmittalRound, user: User, code: str, comment: str, upload=None) -> None:
    from app.services.versioning import store_file

    if not can_decide(s, user):
        fail(403, "只有主審或管理員可以給審查結果")
    if s.status != "reviewing" or r is not latest(s):
        fail(409, "只有審查中的最新一版可以給結果")
    code = (code or "").strip().upper()
    if code not in CODES:
        fail(422, "審查代碼只能是 A、B、C、D")
    comment = (comment or "").strip()
    if code in ("B", "C") and not comment and upload is None:
        fail(422, "B、C 請填寫意見或附標註檔，讓廠商知道要改什麼")
    r.code, r.comment, r.decided_by, r.decided_at = code, comment, user, utcnow()
    if upload is not None:
        r.result_file = store_file(db, upload)
        r.result_filename = upload.filename[:255]
    if code in ("A", "D"):
        s.status, s.closed_at = "approved", utcnow()
    else:
        s.status = "revise"
    s.reminded_on = None
    audit.log(db, user, "submittal_decide", "submittal", s.id, number=s.number, seq=r.seq, code=code)
    notify(db, [s.created_by] + [c.user for c in s.co_reviewers], f"廠商送審結果：{s.number} {code}（{CODES[code]}）",
           f"{s.vendor_name} 第 {r.seq} 次送審，主審 {user.display_name} 回覆 {code}。\n{comment}".strip(), f"/submittals/{s.id}", exclude=user)
    email = _vendor_email(s)
    if email and vendor_link.link_state(s) == "active":
        lead = [f"「{s.title}」（{s.number}）第 {r.seq} 次送審的審查結果：{code} {CODES[code]}。"]
        if comment:
            lead += ["", comment]
        if code in ("B", "C"):
            lead += ["", "請依意見修正後，從同一個連結上傳下一版。"]
        queue_email(db, email, f"送審結果 {s.number}：{code} {CODES[code]}", _email_body(db, s, lead))
    db.flush()


# ---------------------------------------------------------------- 查詢


def search(db: Session, *, status: str = "", project_id: int | None = None, recipient_id: int | None = None,
           reviewer_id: int | None = None, mine: User | None = None, overdue: bool = False, q: str = "") -> tuple[list[Submittal], dict]:
    stmt = select(Submittal).options(selectinload(Submittal.rounds), selectinload(Submittal.co_reviewers))
    if project_id is not None:
        stmt = stmt.where(Submittal.project_id == project_id) if project_id else stmt.where(Submittal.project_id.is_(None))
    if recipient_id:
        stmt = stmt.where(Submittal.recipient_id == recipient_id)
    if reviewer_id:
        stmt = stmt.where(Submittal.reviewer_id == reviewer_id)
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Submittal.number.ilike(like), Submittal.title.ilike(like), Submittal.vendor_name.ilike(like),
                              Submittal.spec_ref.ilike(like)))
    rows = list(db.scalars(stmt.order_by(Submittal.id.desc())).all())
    if mine is not None:
        rows = [s for s in rows if s.reviewer_id == mine.id or s.created_by_id == mine.id or any(c.user_id == mine.id for c in s.co_reviewers)]
    now = today()
    if overdue:
        rows = [s for s in rows if is_overdue(s, now)]
    counts = Counter(s.status for s in rows)
    counts = {k: counts.get(k, 0) for k in STATUS_LABEL}
    if status == "open":
        rows = [s for s in rows if s.status in OPEN]
    elif status:
        rows = [s for s in rows if s.status == status]
    return rows, counts


def for_user(db: Session, user: User, limit: int = 10) -> tuple[int, int, list[dict]]:
    """首頁：我要審的（主審或會簽、審查中）＋我建立而廠商逾期未送的。回傳（數量, 逾期數, 清單）。"""
    now = today()
    rows = db.scalars(
        select(Submittal).where(Submittal.status.in_(OPEN)).options(selectinload(Submittal.rounds), selectinload(Submittal.co_reviewers))
    ).all()
    mine = []
    for s in rows:
        reviewing = s.status == "reviewing" and (s.reviewer_id == user.id or any(c.user_id == user.id for c in s.co_reviewers))
        late_vendor = s.created_by_id == user.id and is_overdue(s, now) == "vendor"
        if reviewing or late_vendor:
            b = brief(s, now)
            b["role"] = "reviewer" if s.reviewer_id == user.id else ("co_reviewer" if reviewing else "creator")
            mine.append(b)
    mine.sort(key=lambda b: (not b["overdue"], b["review_due"] or b["due_date"] or date.max, b["id"]))
    return len(mine), sum(1 for b in mine if b["overdue"]), mine[:limit]


def send_reminders(db: Session, now: date | None = None) -> dict:
    now = now or today()
    rows = db.scalars(select(Submittal).where(Submittal.status.in_(OPEN)).options(selectinload(Submittal.rounds))).all()
    review = vendor = 0
    for s in rows:
        kind = is_overdue(s, now)
        if kind == "review":
            r = latest(s)
            if r.reminded_on is not None and (now - r.reminded_on).days < REVIEW_REMIND_EVERY:
                continue
            notify(db, [s.reviewer], f"廠商送審審查逾期：{s.number} {s.title}",
                   f"{s.vendor_name} 第 {r.seq} 次送審，審查期限 {r.review_due}，已逾期 {(now - r.review_due).days} 天。", f"/submittals/{s.id}")
            r.reminded_on = now
            review += 1
        elif kind == "vendor":
            if s.reminded_on is not None and (now - s.reminded_on).days < VENDOR_REMIND_EVERY:
                continue
            what = "修正版" if s.status == "revise" else "送審資料"
            notify(db, [s.created_by], f"廠商逾期未送審：{s.number} {s.title}",
                   f"{s.vendor_name} 的{what}應於 {s.due_date} 送達，已逾期 {(now - s.due_date).days} 天，請聯絡廠商。", f"/submittals/{s.id}")
            s.reminded_on = now
            vendor += 1
    db.flush()
    return {"submittal_review_overdue": review, "submittal_vendor_overdue": vendor}


# ---------------------------------------------------------------- 匯出、打包


def export_excel(rows: list[Submittal]) -> bytes:
    """送審登記表：每一次送審一列（還沒送過的項目一列）。"""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "廠商送審"
    ws.append(["單號", "標題", "依據", "專案", "廠商", "主審", "狀態", "應送日", "第幾次", "送審日", "送審人", "檔案數",
               "審查期限", "結果", "審查日", "審查人", "意見"])
    for c in ws[1]:
        c.font = Font(bold=True)
    for s in rows:
        base = [s.number, s.title, s.spec_ref, f"{s.project.code} {s.project.name}" if s.project else "", s.vendor_name,
                s.reviewer.display_name if s.reviewer else "", STATUS_LABEL[s.status], s.due_date]
        if not s.rounds:
            ws.append(base)
        for r in s.rounds:
            ws.append(base + [r.seq, _local_date(r.submitted_at), r.submitter_name, len(r.files), r.review_due,
                              f"{r.code} {CODES[r.code]}" if r.code else "", _local_date(r.decided_at),
                              r.decided_by.display_name if r.decided_by else "", r.comment])
    for col, width in zip("ABCDEFGHIJKLMNOPQ", [11, 28, 20, 20, 20, 10, 10, 11, 6, 11, 10, 6, 11, 20, 11, 10, 40]):
        ws.column_dimensions[col].width = width
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def round_package(s: Submittal, r: SubmittalRound) -> tuple[Path, str]:
    from app.services.bom import _safe
    from app.storage import get_storage

    storage = get_storage()
    used: set[str] = set()
    tmp = tempfile.NamedTemporaryFile(prefix="pdm-submittal-", suffix=".zip", delete=False)
    tmp.close()
    with zipfile.ZipFile(tmp.name, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
        for f in r.files:
            name, k = _safe(f.filename), 2
            stem, suffix = Path(name).stem, Path(name).suffix
            while name in used:
                name, k = f"{stem}({k}){suffix}", k + 1
            used.add(name)
            with zf.open(name, "w", force_zip64=True) as fp:
                for chunk in storage.open_stream(f.file.storage_key):
                    fp.write(chunk)
    return Path(tmp.name), f"{s.number}_第{r.seq}次_{_safe(s.vendor_name or '送審')}.zip"

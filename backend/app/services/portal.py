"""廠商入口（P29）：每張發圖單一個專屬連結，廠商不用帳號就能看內容、下載檔案、簽收與回覆。

- 發出時自動產生連結（預設 90 天失效），有設定 SMTP 且收件單位有 Email 時自動寄出
- 內部可以重寄、延長、產生新連結（舊的失效）或收回
- 檔案依發圖單的格式與浮水印設定，內容與內部下載的檔案包相同
- 簽收只能一次；送審核可的發圖單可線上回覆 A／B／C／D（附意見檔），只能回覆一次
- 每個動作寫稽核紀錄（使用者為空，記來源 IP）
"""

import logging
import secrets
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import AuditLog, SystemSetting, Transmittal, TransmittalItem, TransmittalStatus, User, number_with_revision, utcnow
from app.services import audit
from app.services.notify import notify, queue_email
from app.services.transmittals import (
    PURPOSE_LABEL,
    REPLY_CODES,
    TransmittalError,
    _local_date,
    apply_reply,
    is_active,
    item_sources,
    needs_reply,
    newer_release,
)

log = logging.getLogger("pdm.portal")

KEY = "vendor_portal"
DEFAULTS = {"enabled": True, "expire_days": 90, "auto_email": True}
MAX_DAYS = 365
MAX_REPLY_BYTES = 50 * 1024 * 1024
ACTIONS = ("portal_link", "portal_send", "portal_revoke", "portal_view", "portal_download", "portal_ack", "portal_reply")


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = dict(row.value) if row else {}
    return {
        "enabled": bool(v.get("enabled", DEFAULTS["enabled"])),
        "expire_days": int(v.get("expire_days", DEFAULTS["expire_days"])),
        "auto_email": bool(v.get("auto_email", DEFAULTS["auto_email"])),
    }


def save_config(db: Session, value: dict, user: User) -> dict:
    value = value or {}
    try:
        days = int(value.get("expire_days", DEFAULTS["expire_days"]))
    except (TypeError, ValueError):
        raise TransmittalError(422, "有效天數必須是整數")
    if days < 1 or days > MAX_DAYS:
        raise TransmittalError(422, f"有效天數要在 1～{MAX_DAYS} 天之間")
    cfg = {"enabled": bool(value.get("enabled", True)), "expire_days": days, "auto_email": bool(value.get("auto_email", True))}
    row = db.get(SystemSetting, KEY)
    if row:
        row.value = cfg
    else:
        db.add(SystemSetting(key=KEY, value=cfg))
    audit.log(db, user, "portal_settings", "system", None, **cfg)
    db.flush()
    return cfg


def base_url() -> str:
    s = get_settings()
    return (s.portal_base_url or s.app_base_url).rstrip("/")


def url_for(t: Transmittal) -> str:
    return f"{base_url()}/t/{t.portal_token}" if t.portal_token else ""


def _aware(dt):
    from datetime import timezone

    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def link_state(t: Transmittal) -> str:
    """none / active / expired。"""
    if not t.portal_token:
        return "none"
    if t.portal_expires_at is not None and _aware(t.portal_expires_at) < utcnow():
        return "expired"
    return "active"


# ---------------------------------------------------------------- 連結管理（內部）


def _new_token(db: Session) -> str:
    while True:
        token = secrets.token_urlsafe(18)  # 24 字元
        if not db.scalar(select(Transmittal.id).where(Transmittal.portal_token == token)):
            return token


def _ensure_manageable(t: Transmittal) -> None:
    if not is_active(t):
        raise TransmittalError(409, "只有已發出的發圖單可以使用廠商入口")


def ensure_link(db: Session, t: Transmittal, user: User | None, extend: bool = False) -> None:
    """沒有連結就產生；extend=True 時有效期從今天重新起算。"""
    _ensure_manageable(t)
    days = get_config(db)["expire_days"]
    created = not t.portal_token
    if created:
        t.portal_token = _new_token(db)
    if created or extend:
        t.portal_expires_at = utcnow() + timedelta(days=days)
        audit.log(db, user, "portal_link", "transmittal", t.id, number=t.number, kind="create" if created else "extend",
                  expires=t.portal_expires_at.date().isoformat())
    db.flush()


def regenerate(db: Session, t: Transmittal, user: User) -> None:
    _ensure_manageable(t)
    t.portal_token = None
    db.flush()
    ensure_link(db, t, user)
    audit.log(db, user, "portal_revoke", "transmittal", t.id, number=t.number, regenerated=True)


def revoke(db: Session, t: Transmittal, user: User) -> None:
    if not t.portal_token:
        raise TransmittalError(409, "這張發圖單沒有廠商連結")
    t.portal_token = None
    t.portal_expires_at = None
    audit.log(db, user, "portal_revoke", "transmittal", t.id, number=t.number)
    db.flush()


def _email_body(db: Session, t: Transmittal) -> str:
    from app.services.transmittals import _company

    lines = [
        f"{t.recipient_contact or t.recipient_name} 您好：",
        "",
        f"{_company(db) or '本公司'} 寄送發圖單 {t.number}（{PURPOSE_LABEL[t.purpose.value]}），共 {len(t.items)} 項文件。",
    ]
    if t.subject:
        lines.append(f"主旨：{t.subject}")
    if needs_reply(t) and t.reply_due:
        lines.append(f"請於 {t.reply_due} 前回覆。")
    lines += [
        "",
        "請用下面的連結查看清單、下載檔案並線上簽收" + ("與回覆" if needs_reply(t) else "") + "：",
        url_for(t),
        "",
        f"連結有效至 {_local_date(t.portal_expires_at)}。此連結僅供貴單位使用，請勿轉寄。",
    ]
    return "\n".join(lines)


def send_link(db: Session, t: Transmittal, user: User | None) -> None:
    """寄連結給收件單位的 Email（commit 之後寄出）。"""
    _ensure_manageable(t)
    email = (t.recipient.email if t.recipient else "") or ""
    if not email.strip():
        raise TransmittalError(422, "收件單位沒有 Email，請到通訊錄補上，或複製連結自行傳給對方")
    if not get_settings().smtp_host:
        raise TransmittalError(422, "系統沒有設定寄信（SMTP），請複製連結自行傳給對方")
    if link_state(t) != "active":
        ensure_link(db, t, user, extend=True)
    queue_email(db, email, f"發圖單 {t.number}：{t.subject or t.recipient_name}", _email_body(db, t))
    t.portal_sent_at = utcnow()
    audit.log(db, user, "portal_send", "transmittal", t.id, number=t.number, to=email.strip())
    db.flush()


def on_issued(db: Session, t: Transmittal, user: User) -> None:
    """發圖單發出後：產生連結，設定自動寄信時寄給收件單位。寄不出去不影響發出。"""
    cfg = get_config(db)
    if not cfg["enabled"]:
        return
    ensure_link(db, t, user)
    if cfg["auto_email"] and t.recipient and t.recipient.email and get_settings().smtp_host:
        try:
            send_link(db, t, user)
        except TransmittalError as e:
            log.info("發圖單 %s 沒有自動寄出廠商連結：%s", t.number, e.detail)


# ---------------------------------------------------------------- 廠商端（不登入）


def resolve(db: Session, token: str) -> Transmittal:
    from app.services.transmittals import load

    if not get_config(db)["enabled"]:
        raise TransmittalError(403, "廠商入口目前沒有開放")
    tid = db.scalar(select(Transmittal.id).where(Transmittal.portal_token == (token or "")[:32])) if token else None
    if not tid:
        raise TransmittalError(404, "連結無效或已收回，請洽發圖單位")
    t = load(db, tid)
    if link_state(t) == "expired":
        raise TransmittalError(410, "連結已過期，請洽發圖單位重新寄送")
    return t


def _ensure_open(t: Transmittal) -> None:
    if t.status == TransmittalStatus.cancelled:
        raise TransmittalError(410, "這張發圖單已作廢")
    if not is_active(t):
        raise TransmittalError(404, "連結無效")


def _audit(db: Session, action: str, t: Transmittal, ip: str, **detail) -> None:
    audit.log(db, None, action, "transmittal", t.id, number=t.number, ip=ip, **detail)


def _viewed_today(db: Session, t: Transmittal, ip: str) -> bool:
    start = utcnow() - timedelta(hours=24)
    rows = db.scalars(
        select(AuditLog.detail).where(
            AuditLog.action == "portal_view", AuditLog.entity_type == "transmittal", AuditLog.entity_id == t.id, AuditLog.created_at >= start
        )
    ).all()
    return any((d or {}).get("ip") == ip for d in rows)


def files_for(db: Session, t: Transmittal, i: TransmittalItem) -> tuple[list[dict], list[str]]:
    from app.services.transmittals import package_options

    fmt = package_options(db, t, None)[0]
    sources, notes = item_sources(t, i, fmt)
    return [{"n": n, "name": name, "kind": kind} for n, (_, name, kind) in enumerate(sources)], notes


def view(db: Session, t: Transmittal, ip: str) -> dict:
    """廠商看到的內容：不含內部人員、內部備註以外的資料。"""
    from app.services.transmittals import _company

    cancelled = t.status == TransmittalStatus.cancelled
    if not cancelled:
        if t.portal_opened_at is None:
            t.portal_opened_at = utcnow()
        if not _viewed_today(db, t, ip):
            _audit(db, "portal_view", t, ip)
    items = []
    for n, i in enumerate(t.items, 1):
        files, notes = files_for(db, t, i) if not cancelled else ([], [])
        newer = newer_release(i) if not cancelled else None
        items.append({
            "id": i.id,
            "seq": n,
            "number": number_with_revision(i.document, i.version.revision),
            "revision": i.version.revision,
            "title": i.document.title,
            "copies": i.copies,
            "note": i.note,
            "files": files,
            "file_notes": notes,
            "newer_revision": newer.revision if newer else None,
        })
    return {
        "company": _company(db),
        "number": t.number,
        "recipient_name": t.recipient_name,
        "recipient_contact": t.recipient_contact,
        "project": {"code": t.project.code, "name": t.project.name} if t.project else None,
        "purpose": t.purpose.value,
        "purpose_label": PURPOSE_LABEL[t.purpose.value],
        "subject": t.subject,
        "note": t.note,
        "file_format": t.file_format,
        "status": t.status.value,
        "cancelled": cancelled,
        "cancel_reason": t.cancel_reason if cancelled else "",
        "issued_on": _local_date(t.issued_at),
        "issued_by": t.issued_by.display_name if t.issued_by else "",
        "reply_due": t.reply_due,
        "expires_on": _local_date(t.portal_expires_at),
        "items": items,
        "acknowledged_at": t.acknowledged_at,
        "acknowledged_name": t.acknowledged_name,
        "can_reply": needs_reply(t),
        "reply_codes": REPLY_CODES,
        "reply": {
            "code": t.reply_code,
            "label": REPLY_CODES.get(t.reply_code, ""),
            "on": t.reply_on,
            "note": t.reply_note,
            "filename": t.reply_filename if t.reply_file_id else "",
            "name": t.reply_name,
            "source": t.reply_source,
        } if t.reply_code else None,
    }


def item_file(db: Session, t: Transmittal, item_id: int, n: int, ip: str) -> tuple[str, bytes | None, str | None]:
    """單檔下載：(檔名, 已處理的內容 或 None, 未處理時的 storage_key)。"""
    from app.services import watermark
    from app.services.transmittals import package_options, processed_pdf

    _ensure_open(t)
    item = next((i for i in t.items if i.id == item_id), None)
    if item is None:
        raise TransmittalError(404, "找不到這一項")
    fmt, _, do_stamp, cfg = package_options(db, t, None)
    sources, _ = item_sources(t, item, fmt)
    if n < 0 or n >= len(sources):
        raise TransmittalError(404, "找不到這個檔案")
    key, name, kind = sources[n]
    data = None
    if kind == "pdf":
        try:
            data, _ = processed_pdf(db, t, item, key, do_stamp, cfg)
        except watermark.WatermarkError as e:
            log.warning("廠商入口浮水印或核准章失敗，改給原檔：%s %s", name, e)
            data = None
    _audit(db, "portal_download", t, ip, file=name)
    return name, data, key


def package(db: Session, t: Transmittal, ip: str):
    from app.services import transmittals

    _ensure_open(t)
    path, name = transmittals.package(db, t, None)
    _audit(db, "portal_download", t, ip, file=name)
    return path, name


def cover(db: Session, t: Transmittal, ip: str) -> tuple[bytes, str]:
    from app.services.transmittals import cover_pdf

    _ensure_open(t)
    return cover_pdf(db, t), f"{t.number}_發圖單.pdf"


def _name(name: str) -> str:
    name = (name or "").strip()
    if not name:
        raise TransmittalError(422, "請填寫姓名")
    return name[:100]


def _notify_issuer(db: Session, t: Transmittal, title: str, body: str, also_creator: bool = False) -> None:
    users = [t.issued_by] + ([t.created_by] if also_creator else [])
    notify(db, users, title, body, f"/transmittals/{t.id}")


def acknowledge(db: Session, t: Transmittal, name: str, ip: str) -> None:
    _ensure_open(t)
    if t.acknowledged_at is not None:
        raise TransmittalError(409, f"已於 {_local_date(t.acknowledged_at)} 由 {t.acknowledged_name} 簽收")
    name = _name(name)
    t.acknowledged_at = utcnow()
    t.acknowledged_name = name
    _audit(db, "portal_ack", t, ip, name=name)
    _notify_issuer(db, t, f"廠商已簽收發圖單：{t.number} {t.recipient_name}", f"{t.recipient_name} {name} 已透過廠商入口簽收。")
    db.flush()


def reply(db: Session, t: Transmittal, name: str, code: str, note: str, upload, ip: str) -> None:
    _ensure_open(t)
    if t.status == TransmittalStatus.replied:
        raise TransmittalError(409, "這張發圖單已經回覆過；要修改請洽發圖單位")
    if not needs_reply(t):
        raise TransmittalError(409, "這張發圖單不需要回覆")
    name = _name(name)
    code = apply_reply(db, t, code, None, (note or "").strip(), upload)
    t.replied_by = None
    t.reply_source = "portal"
    t.reply_name = name
    if t.acknowledged_at is None:
        t.acknowledged_at = utcnow()
        t.acknowledged_name = name
    _audit(db, "portal_reply", t, ip, name=name, code=code)
    title = f"廠商線上回覆發圖單：{t.number} {code}（{REPLY_CODES[code]}）"
    if code == "C":
        title = f"發圖單被退回修改：{t.number} {t.recipient_name}"
    body = f"{t.recipient_name} {name} 透過廠商入口回覆代碼 {code}（{REPLY_CODES[code]}）。\n{t.reply_note}".strip()
    _notify_issuer(db, t, title, body, also_creator=True)
    db.flush()


# ---------------------------------------------------------------- 內部檢視


def out(db: Session, t: Transmittal) -> dict:
    return {
        "url": url_for(t),
        "state": link_state(t),
        "expires_at": t.portal_expires_at,
        "sent_at": t.portal_sent_at,
        "opened_at": t.portal_opened_at,
        "acknowledged_at": t.acknowledged_at,
        "acknowledged_name": t.acknowledged_name,
        "reply_source": t.reply_source,
        "reply_name": t.reply_name,
        "can_email": bool(t.recipient and t.recipient.email and get_settings().smtp_host),
        "recipient_email": t.recipient.email if t.recipient else "",
        "smtp": bool(get_settings().smtp_host),
        "enabled": get_config(db)["enabled"],
    }


def activity(db: Session, t: Transmittal, limit: int = 50) -> list[dict]:
    rows = db.scalars(
        select(AuditLog)
        .where(AuditLog.entity_type == "transmittal", AuditLog.entity_id == t.id, AuditLog.action.in_(ACTIONS))
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(limit)
    ).all()
    return [
        {"at": r.created_at, "action": r.action, "user": r.user.display_name if r.user else None, "detail": r.detail or {}}
        for r in rows
    ]

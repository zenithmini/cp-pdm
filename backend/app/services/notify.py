"""通知：寫入系統內通知，有設定 SMTP 時另外寄 Email。

寄信一律在資料庫 commit 之後才送出（交易失敗就不寄），寄信失敗只記錄，不影響審核本身。
"""

import logging
import smtplib
from email.message import EmailMessage

from sqlalchemy import event
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Notification, User

log = logging.getLogger("pdm.notify")

_PENDING = "pdm_pending_emails"


def _may_see(user: User, link: str) -> bool:
    """P104：沒有該模組查看權限的人不寄信；系統內通知照樣保存，補上職務後就看得到。"""
    from app.services import permissions

    module = permissions.page_module(link)
    return not permissions.needs_job(user) and (module is None or permissions.can(user, module))


def notify(db: Session, users, title: str, body: str = "", link: str = "", exclude: User | None = None) -> None:
    """通知一群使用者（自動去除重複、停用帳號與 exclude 指定的人）。"""
    seen: set[int] = set()
    settings = get_settings()
    for u in users:
        if u is None or u.id in seen or not u.is_active or (exclude is not None and u.id == exclude.id):
            continue
        seen.add(u.id)
        db.add(Notification(user_id=u.id, title=title, body=body, link=link))
        if settings.smtp_host and u.email and _may_see(u, link):
            db.info.setdefault(_PENDING, []).append((u.email, title, body, link))


def send_email(to: str, subject: str, body: str, link: str = "", raise_errors: bool = False) -> None:
    s = get_settings()
    msg = EmailMessage()
    msg["Subject"] = f"[PDM] {subject}"
    msg["From"] = s.smtp_from or s.smtp_user
    msg["To"] = to
    text = body
    if link:
        text += f"\n\n開啟：{s.app_base_url.rstrip('/')}{link}"
    msg.set_content(text + "\n\n（此信由 PDM 工程資料管理系統自動寄出）")
    try:
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=20) as smtp:
            if s.smtp_starttls:
                smtp.starttls()
            if s.smtp_user:
                smtp.login(s.smtp_user, s.smtp_password)
            smtp.send_message(msg)
    except Exception:  # noqa: BLE001
        log.exception("寄信給 %s 失敗：%s", to, subject)
        if raise_errors:
            raise


@event.listens_for(Session, "after_commit")
def _send_after_commit(session: Session) -> None:
    pending = session.info.pop(_PENDING, None)
    if not pending:
        return
    from app.tasks import schedule_email

    for to, subject, body, link in pending:
        schedule_email(to, subject, body, link)


@event.listens_for(Session, "after_rollback")
def _drop_after_rollback(session: Session) -> None:
    session.info.pop(_PENDING, None)


def queue_email(db: Session, to: str, subject: str, body: str) -> bool:
    """寄信給系統外的人（例如廠商）：commit 之後才寄。沒設定 SMTP 或沒有信箱時回 False。"""
    if not get_settings().smtp_host or not (to or "").strip():
        return False
    db.info.setdefault(_PENDING, []).append((to.strip(), subject, body, ""))
    return True

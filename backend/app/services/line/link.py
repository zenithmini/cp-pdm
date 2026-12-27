"""綁定：在 PDM 產生一次性的綁定碼，用手機的 LINE 傳給官方帳號就完成。手機不用連到公司網路。"""

import hashlib
import secrets
from datetime import datetime, timedelta
from urllib.parse import quote

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models import LineAccount, LineCode, LineEvent, LineNotice, User, utcnow
from app.services import audit, reports
from app.services.line import config
from app.services.notify import notify
from app.services.work_error import TaskError

LETTERS = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"  # 不含容易看錯的 0 O 1 I L
LENGTH = 8
MINUTES = 10
TRIES, TRY_MINUTES = 5, 15  # 同一個 LINE 帳號輸入錯誤的上限
ALL_TRIES = 50  # 全部加起來的上限


def _hash(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def normal(code: str) -> str:
    return "".join(c for c in code.upper() if c.isalnum())


def account(db: Session, user: User) -> LineAccount | None:
    return db.scalar(select(LineAccount).where(LineAccount.user_id == user.id))


def new_code(db: Session, user: User, now: datetime | None = None) -> dict:
    if not config.on(db) or not config.relay_ready():
        raise TaskError(409, "LINE 通知還沒啟用，請聯絡管理員")
    if not config.usable(user):
        raise TaskError(403, "你的職務看不到「需求單與訂單」，不用綁定 LINE")
    bot = config.get(db)["basic_id"]
    if not bot:
        raise TaskError(409, "管理員還沒完成 LINE 連線檢查，暫時不能綁定")
    now = now or utcnow()
    code = "".join(secrets.choice(LETTERS) for _ in range(LENGTH))
    db.execute(delete(LineCode).where(LineCode.user_id == user.id))
    db.add(LineCode(user_id=user.id, code_hash=_hash(code), expires_at=now + timedelta(minutes=MINUTES)))
    db.flush()
    at = quote(bot, safe="")
    return {"code": f"{code[:4]}-{code[4:]}", "expires_at": now + timedelta(minutes=MINUTES), "bot_name": config.get(db)["bot_name"], "bot_id": bot,
            # 格式依 LINE 官方文件：LINE ID 與文字都要百分比編碼
            "url": f"https://line.me/R/oaMessage/{at}/?{quote(f'綁定 {code}', safe='')}", "friend_url": f"https://line.me/R/ti/p/{at}"}


def blocked(db: Session, uid: str, now: datetime) -> bool:
    since = now - timedelta(minutes=TRY_MINUTES)
    count = select(func.count()).select_from(LineEvent).where(LineEvent.bad.is_(True), LineEvent.at > since)
    return (db.scalar(count.where(LineEvent.line_user_id == uid)) or 0) >= TRIES or (db.scalar(count) or 0) >= ALL_TRIES


def bind(db: Session, uid: str, code: str, now: datetime | None = None) -> tuple[LineAccount | None, str]:
    """用綁定碼綁定。回傳（綁定, 說明）；失敗時綁定是 None。"""
    now = now or utcnow()
    if blocked(db, uid, now):
        return None, f"輸入錯誤太多次，請 {TRY_MINUTES} 分鐘後再試。"
    row = db.scalar(select(LineCode).where(LineCode.code_hash == _hash(normal(code)), LineCode.expires_at > now))
    if row is None:
        return None, "綁定碼不正確或已過期，請在 PDM「我的帳號」重新產生。"
    user = row.user
    if not config.usable(user):
        return None, "這個 PDM 帳號目前不能使用 LINE 通知，請聯絡管理員。"
    other = db.scalar(select(LineAccount).where(LineAccount.line_user_id == uid))
    if other and other.user_id != user.id:
        return None, f"這個 LINE 已經綁定「{other.user.display_name}」，請先傳「解除綁定」再綁定新的帳號。"
    db.delete(row)  # 只能用一次
    acc = account(db, user)
    replaced = acc is not None and acc.line_user_id != uid
    if acc is None:
        acc = LineAccount(user_id=user.id, user=user, line_user_id=uid, muted=[], digest_on=reports.local(now).date(),
                          created_at=now, seen_at=now)  # 彙整從隔天早上開始
        db.add(acc)
    else:
        acc.line_user_id, acc.created_at, acc.seen_at = uid, now, now
    db.flush()
    audit.log(db, user, "line_bind", "user", user.id, replaced=replaced)
    if replaced:
        notify(db, [user], "LINE 綁定已換成另一個 LINE 帳號", "如果不是你本人操作，請到「我的帳號」解除綁定並修改密碼。", "/account")
    return acc, "ok"


def unbind(db: Session, acc: LineAccount, by: User | None, why: str = "") -> None:
    user = acc.user
    db.execute(delete(LineNotice).where(LineNotice.user_id == acc.user_id, LineNotice.status == "pending", LineNotice.push_id.is_(None)))
    db.delete(acc)
    db.flush()
    audit.log(db, by, "line_unbind", "user", user.id, username=user.username, reason=why)

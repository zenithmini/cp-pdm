"""廠商專屬連結共用工具（P29 發圖單入口、P30 廠商送審）。

連結代碼存在各自資料表的 portal_token 欄位，搭配 portal_expires_at 判斷是否過期。
"""

import secrets
from datetime import timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import utcnow


def base_url() -> str:
    s = get_settings()
    return (s.portal_base_url or s.app_base_url).rstrip("/")


def aware(dt):
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def link_state(obj) -> str:
    """none / active / expired（obj 需有 portal_token、portal_expires_at）。"""
    if not obj.portal_token:
        return "none"
    if obj.portal_expires_at is not None and aware(obj.portal_expires_at) < utcnow():
        return "expired"
    return "active"


def new_token(db: Session, model) -> str:
    """產生 24 字元、不能猜的代碼，並確認該資料表裡沒有重複。"""
    while True:
        token = secrets.token_urlsafe(18)
        if not db.scalar(select(model.id).where(model.portal_token == token)):
            return token

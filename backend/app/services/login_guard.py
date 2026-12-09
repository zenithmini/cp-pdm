"""登入保護：來源 IP 判斷、登入失敗次數限制、登入 Cookie。"""

import ipaddress
from datetime import timedelta

from fastapi import Request, Response
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import LoginAttempt, utcnow

COOKIE_NAME = "pdm_session"
COOKIE_PATH = "/api"


def _networks():
    out = []
    for part in get_settings().trusted_proxies.split(","):
        part = part.strip()
        if part:
            try:
                out.append(ipaddress.ip_network(part, strict=False))
            except ValueError:
                pass
    return out


def _trusted(host: str) -> bool:
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    return any(addr in n for n in _networks())


def client_ip(request: Request) -> str:
    """實際來源 IP：只有直接連線者是信任的反向代理時，才採用 X-Forwarded-For。"""
    host = request.client.host if request.client else ""
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded and _trusted(host):
        # 從最右邊往左，跳過信任的代理，第一個不信任的就是使用者
        for hop in reversed([h.strip() for h in forwarded.split(",") if h.strip()]):
            if not _trusted(hop):
                return hop[:64]
        return forwarded.split(",")[0].strip()[:64]
    return (host or "unknown")[:64]


def is_https(request: Request) -> bool:
    if request.url.scheme == "https":
        return True
    host = request.client.host if request.client else ""
    return _trusted(host) and request.headers.get("x-forwarded-proto", "").split(",")[0].strip() == "https"


def is_locked(db: Session, username: str, ip: str) -> bool:
    s = get_settings()
    since = utcnow() - timedelta(minutes=s.login_window_minutes)
    base = select(func.count()).select_from(LoginAttempt).where(LoginAttempt.created_at >= since)
    by_user = db.scalar(base.where(LoginAttempt.username == username.lower()))
    by_ip = db.scalar(base.where(LoginAttempt.ip == ip))
    return by_user >= s.login_max_failures or by_ip >= s.login_max_failures


def record_failure(db: Session, username: str, ip: str) -> None:
    s = get_settings()
    db.add(LoginAttempt(username=username.lower()[:64], ip=ip))
    # 順便清掉過期的紀錄，資料表不會一直長大
    db.execute(delete(LoginAttempt).where(LoginAttempt.created_at < utcnow() - timedelta(minutes=s.login_window_minutes * 4)))


def clear_failures(db: Session, username: str) -> None:
    db.execute(delete(LoginAttempt).where(LoginAttempt.username == username.lower()))


def set_session_cookie(response: Response, request: Request, token: str) -> None:
    s = get_settings()
    secure = {"true": True, "false": False}.get(s.cookie_secure.lower(), is_https(request))
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=s.access_token_minutes * 60,
        path=COOKIE_PATH,
        httponly=True,
        samesite="lax",
        secure=secure,
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE_NAME, path=COOKIE_PATH)




def rate_limited(db: Session, kind: str, ip: str, limit: int = 5, minutes: int = 60) -> bool:
    """申請帳號、忘記密碼等公開表單的次數限制（以來源 IP 計）；未超過時記一次。"""
    key = f"{kind}:"[:64]
    since = utcnow() - timedelta(minutes=minutes)
    count = db.scalar(
        select(func.count()).select_from(LoginAttempt).where(
            LoginAttempt.username == key, LoginAttempt.ip == ip, LoginAttempt.created_at >= since
        )
    )
    if count >= limit:
        return True
    db.add(LoginAttempt(username=key, ip=ip))
    return False

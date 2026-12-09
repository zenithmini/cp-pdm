import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select

from app.deps import DB, CurrentUser
from app.models import User
from app.schemas import Token, UserOut
from app.deps import oauth2_scheme
from app.security import create_access_token, verify_password
from app.config import get_settings
from app.services import audit, ldap_auth, login_guard

log = logging.getLogger("pdm.auth")

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/login", response_model=Token)
def login(db: DB, request: Request, response: Response, form: Annotated[OAuth2PasswordRequestForm, Depends()]):
    ip = login_guard.client_ip(request)
    username = form.username.strip()
    user = db.scalar(select(User).where(User.username == username))
    if not user and ldap_auth.enabled():
        username = ldap_auth.normalize_username(username)
        user = db.scalar(select(User).where(User.username == username))
    if login_guard.is_locked(db, username, ip):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "嘗試次數過多，請 15 分鐘後再試")

    def fail(u: User | None):
        login_guard.record_failure(db, username, ip)
        audit.log(db, u, "login_failed", "user", u.id if u else None, username=username[:64], ip=ip)
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "帳號或密碼錯誤")

    if user and user.auth_source != "ldap":
        # 本機帳號（初始管理員、外部人員）：AD 故障時仍可登入
        if not user.is_active or not verify_password(form.password, user.password_hash):
            fail(user)
    elif ldap_auth.enabled():
        try:
            lu = ldap_auth.authenticate(username, form.password)
        except ldap_auth.LdapUnavailable as e:
            log.warning("AD 登入失敗：%s", e)
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "無法連線到公司網域（AD），請稍後再試或洽 IT") from e
        if lu is None:
            fail(user)
        if ldap_auth.role_for(lu.groups) is None:
            ldap_auth.upsert_user(db, lu)  # 已有帳號的會被停用
            audit.log(db, user, "login_denied", "user", user.id if user else None, username=username[:64], ip=ip)
            db.commit()
            raise HTTPException(status.HTTP_403_FORBIDDEN, "你的 AD 帳號沒有 PDM 使用權限，請洽 IT 加入 PDM 群組")
        user, _ = ldap_auth.upsert_user(db, lu)
        if not user.is_active:  # 管理員在 PDM 手動停用
            db.commit()
            fail(user)
    else:
        fail(user)  # AD 帳號但目前未啟用 AD 登入

    login_guard.clear_failures(db, username)
    audit.log(db, user, "login", "user", user.id, ip=ip)
    db.commit()
    token = create_access_token(user.id)
    login_guard.set_session_cookie(response, request, token)
    return Token(access_token=token)


@router.get("/config")
def auth_config():
    """登入頁用：是否啟用 AD 登入。"""
    s = get_settings()
    return {"ldap_enabled": s.ldap_enabled, "domain_hint": s.ldap_domain_hint}


@router.post("/session")
def refresh_session(request: Request, response: Response, user: CurrentUser, token: Annotated[str | None, Depends(oauth2_scheme)]):
    """前端開頁時呼叫：用標頭裡的登入憑證補發下載用 Cookie（升級前登入的使用者不必重登）。"""
    if token:
        login_guard.set_session_cookie(response, request, token)
    return {"ok": True}


@router.post("/logout")
def logout(response: Response):
    login_guard.clear_session_cookie(response)
    return {"ok": True}


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser):
    return user

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select

from app.deps import DB, CurrentUser
from app.models import User
from app.schemas import Token, UserOut
from app.deps import oauth2_scheme
from app.security import create_access_token, verify_password
from app.services import audit, login_guard

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/login", response_model=Token)
def login(db: DB, request: Request, response: Response, form: Annotated[OAuth2PasswordRequestForm, Depends()]):
    ip = login_guard.client_ip(request)
    if login_guard.is_locked(db, form.username, ip):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "嘗試次數過多，請 15 分鐘後再試")
    user = db.scalar(select(User).where(User.username == form.username))
    if not user or not user.is_active or not verify_password(form.password, user.password_hash):
        login_guard.record_failure(db, form.username, ip)
        audit.log(db, user, "login_failed", "user", user.id if user else None, username=form.username[:64], ip=ip)
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "帳號或密碼錯誤")
    login_guard.clear_failures(db, form.username)
    audit.log(db, user, "login", "user", user.id, ip=ip)
    db.commit()
    token = create_access_token(user.id)
    login_guard.set_session_cookie(response, request, token)
    return Token(access_token=token)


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

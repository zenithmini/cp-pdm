from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import set_committed_value

from app.db import get_db
from app.models import Role, User
from app.security import decode_access_token
from app.services import permissions
from app.services.login_guard import COOKIE_NAME

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login", auto_error=False)

DB = Annotated[Session, Depends(get_db)]

PASSWORD_CHANGE_ALLOWED = {"/api/auth/me", "/api/auth/change-password", "/api/auth/session", "/api/auth/logout"}


def get_current_user(
    db: DB,
    request: Request,
    token: Annotated[str | None, Depends(oauth2_scheme)],
) -> User:
    # 瀏覽器直接用連結下載、<img>、<iframe> 預覽時沒有 Authorization 標頭，改用登入時設定的 HttpOnly Cookie。
    # Cookie 只在讀取（GET/HEAD）時有效：會改資料的請求一律要標頭，避免跨站請求偽造（CSRF）。
    if not token and request.method in ("GET", "HEAD"):
        token = request.cookies.get(COOKIE_NAME)
    user_id = decode_access_token(token or "")
    user = db.get(User, user_id) if user_id else None
    if not user or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "未登入或登入已過期", headers={"WWW-Authenticate": "Bearer"})
    request.state.pdm_user_id = user.id  # 慢請求紀錄用（P73）
    if user.must_change_password and request.url.path not in PASSWORD_CHANGE_ALLOWED:
        # 管理員建立帳號或重設密碼後，本人要先改成自己的密碼才能使用其他功能
        raise HTTPException(status.HTTP_403_FORBIDDEN, "請先修改密碼", headers={"X-PDM-Must-Change-Password": "1"})
    check_module(request, user)
    db.info["pdm_user"] = user  # 跨模組的查詢（知識搜尋、AI 引用來源）依這個人的職務過濾
    return user


def check_module(request: Request, user: User) -> None:
    """P104 職務權限：依 API 所屬模組檢查。"""
    route = request.scope.get("route")
    endpoint = request.scope.get("endpoint")
    where = (getattr(endpoint, "__module__", ""), request.method, getattr(route, "path", ""))
    reason = permissions.deny_reason(user, *where)
    if reason:
        raise HTTPException(status.HTTP_403_FORBIDDEN, reason, headers={"X-PDM-No-Permission": "1"})
    if permissions.view_only(user, *where):
        set_committed_value(user, "role", Role.viewer)  # 只影響這次請求的物件，不會寫回資料庫


CurrentUser = Annotated[User, Depends(get_current_user)]


def optional_user(
    db: DB,
    request: Request,
    token: Annotated[str | None, Depends(oauth2_scheme)],
) -> User | None:
    """不強制登入的 API（例如圖面 QR 碼查詢）：有登入就回傳使用者，否則 None。"""
    if not token and request.method in ("GET", "HEAD"):
        token = request.cookies.get(COOKIE_NAME)
    user_id = decode_access_token(token or "")
    user = db.get(User, user_id) if user_id else None
    if not user or not user.is_active or user.must_change_password or not permissions.can(user, "documents"):
        return None  # 沒有圖面權限的人掃 QR 碼，和未登入看到的一樣
    return user


OptionalUser = Annotated[User | None, Depends(optional_user)]


def require_roles(*roles: Role):
    def checker(user: CurrentUser) -> User:
        if user.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "權限不足")
        return user

    return checker


Editor = Annotated[User, Depends(require_roles(Role.admin, Role.engineer))]
Admin = Annotated[User, Depends(require_roles(Role.admin))]

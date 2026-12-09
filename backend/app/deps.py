from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Role, User
from app.security import decode_access_token
from app.services.login_guard import COOKIE_NAME

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login", auto_error=False)

DB = Annotated[Session, Depends(get_db)]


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
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_roles(*roles: Role):
    def checker(user: CurrentUser) -> User:
        if user.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "權限不足")
        return user

    return checker


Editor = Annotated[User, Depends(require_roles(Role.admin, Role.engineer))]
Admin = Annotated[User, Depends(require_roles(Role.admin))]

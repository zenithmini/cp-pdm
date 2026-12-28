import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select

from app.deps import DB, CurrentUser
from app.models import Role, User, utcnow
from app.schemas import ForgotIn, MeOut, MeUpdate, PasswordChangeIn, SignupIn, Token
from app.deps import oauth2_scheme
from app.security import create_access_token, hash_password, verify_password
from app.config import get_settings
from app.services import audit, ldap_auth, login_guard
from app.services.notify import notify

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
        if not verify_password(form.password, user.password_hash):
            fail(user)
        if user.pending_approval:  # 密碼正確才透露申請狀態
            raise HTTPException(status.HTTP_403_FORBIDDEN, "帳號申請審核中，請等管理員核准")
        if not user.is_active:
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


def signup_enabled() -> bool:
    s = get_settings()
    return s.allow_signup and not s.ldap_enabled


@router.get("/config")
def auth_config():
    """登入頁用：是否啟用 AD 登入、能不能申請帳號。"""
    s = get_settings()
    return {"ldap_enabled": s.ldap_enabled, "domain_hint": s.ldap_domain_hint, "allow_signup": signup_enabled(), "trial": s.trial}


def _admins(db) -> list[User]:
    return list(db.scalars(select(User).where(User.role == Role.admin, User.is_active.is_(True))).all())


@router.post("/signup", status_code=201)
def signup(db: DB, request: Request, body: SignupIn):
    """同仁自行申請帳號；管理員核准後才能登入（預設唯讀）。"""
    if not signup_enabled():
        raise HTTPException(403, "目前不開放申請帳號，請洽管理員")
    ip = login_guard.client_ip(request)
    if login_guard.rate_limited(db, "signup", ip):
        db.commit()
        raise HTTPException(429, "申請次數過多，請稍後再試")
    username = body.username.strip().lower()
    if db.scalar(select(User).where(User.username == username)):
        db.commit()
        raise HTTPException(409, "帳號已被使用，請換一個")
    user = User(
        username=username,
        display_name=body.display_name.strip(),
        department=body.department.strip(),
        email=body.email.strip(),
        password_hash=hash_password(body.password),
        role=Role.viewer,
        is_active=False,
        pending_approval=True,
    )
    db.add(user)
    db.flush()
    audit.log(db, None, "signup", "user", user.id, username=username, department=user.department, ip=ip)
    notify(
        db,
        _admins(db),
        f"帳號申請：{user.display_name}（{username}）",
        f"單位：{user.department or '未填'}。請到「使用者管理」核准並指定角色，或拒絕。",
        "/users",
    )
    db.commit()
    return {"message": "已送出申請，請等管理員核准；核准後用剛設定的密碼登入"}


FORGOT_MESSAGE = "已通知管理員；管理員會給你臨時密碼，用臨時密碼登入後請馬上設定新密碼"


@router.post("/forgot")
def forgot_password(db: DB, request: Request, body: ForgotIn):
    """忘記密碼：通知管理員重設。帳號存不存在都回同樣訊息，避免被試出帳號。"""
    ip = login_guard.client_ip(request)
    if login_guard.rate_limited(db, "forgot", ip):
        db.commit()
        raise HTTPException(429, "申請次數過多，請稍後再試")
    user = db.scalar(select(User).where(User.username == body.username.strip().lower()))
    if user and user.auth_source == "local" and user.is_active and not user.reset_requested_at:
        user.reset_requested_at = utcnow()
        audit.log(db, None, "password_reset_request", "user", user.id, username=user.username, note=body.note or None, ip=ip)
        notify(
            db,
            _admins(db),
            f"重設密碼申請：{user.display_name}（{user.username}）",
            "請先確認是本人，再到「使用者管理」按「產生臨時密碼」，當面或口頭告知。" + (f"說明：{body.note}" if body.note else ""),
            "/users",
        )
    db.commit()
    return {"message": FORGOT_MESSAGE}


@router.post("/change-password")
def change_password(db: DB, user: CurrentUser, body: PasswordChangeIn):
    if user.auth_source == "ldap":
        raise HTTPException(409, "AD 帳號請用 Windows 修改密碼（Ctrl+Alt+Del → 變更密碼）")
    if not verify_password(body.old_password, user.password_hash):
        raise HTTPException(400, "目前的密碼不正確")
    if body.old_password == body.new_password:
        raise HTTPException(422, "新密碼不能跟目前的密碼一樣")
    user.password_hash = hash_password(body.new_password)
    user.must_change_password = False
    user.reset_requested_at = None
    audit.log(db, user, "change_password", "user", user.id)
    db.commit()
    return {"ok": True}


@router.patch("/me", response_model=MeOut)
def update_me(db: DB, user: CurrentUser, body: MeUpdate):
    if user.auth_source == "ldap":
        raise HTTPException(409, "AD 帳號的資料由 AD 管理")
    data = body.model_dump(exclude_unset=True, exclude_none=True)
    for k, v in data.items():
        setattr(user, k, v.strip())
    if data:
        audit.log(db, user, "update", "user", user.id, fields=sorted(data), source="本人")
    db.commit()
    return user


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


@router.get("/me", response_model=MeOut)
def me(user: CurrentUser):
    return user


# ---------------------------------------------------------------- P82 個人選單設定（常用釘選）

NAV_MAX_PINS = 15


def _nav_key(user: User) -> str:
    return f"nav:{user.id}"


@router.get("/me/nav")
def get_nav(db: DB, user: CurrentUser):
    from app.models import SystemSetting

    s = db.get(SystemSetting, _nav_key(user))
    return {"pins": list((s.value or {}).get("pins") or []) if s else []}


@router.put("/me/nav")
def put_nav(db: DB, user: CurrentUser, body: dict):
    import re

    from app.models import SystemSetting

    raw = body.get("pins")
    if not isinstance(raw, list):
        raise HTTPException(422, "pins 要是清單")
    pins: list[str] = []
    for k in raw:
        if not isinstance(k, str) or not re.fullmatch(r"[A-Za-z0-9-]{1,40}", k):
            raise HTTPException(422, "選單項目代號不正確")
        if k not in pins:
            pins.append(k)
    if len(pins) > NAV_MAX_PINS:
        raise HTTPException(422, f"常用功能最多釘選 {NAV_MAX_PINS} 項")
    s = db.get(SystemSetting, _nav_key(user))
    if s:
        s.value = {"pins": pins}
    else:
        db.add(SystemSetting(key=_nav_key(user), value={"pins": pins}))
    db.commit()
    return {"pins": pins}

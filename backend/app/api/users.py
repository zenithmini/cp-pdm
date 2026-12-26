import secrets

from fastapi import APIRouter, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.deps import DB, Admin, CurrentUser
from app.models import Group, Role, User
from app.schemas import ApproveIn, AssignJobIn, UserCreate, UserOut, UserUpdate
from app.security import hash_password
from app.services import audit, ldap_auth

router = APIRouter(prefix="/api/users", tags=["users"])


@router.get("", response_model=list[UserOut])
def list_users(db: DB, user: CurrentUser):
    stmt = select(User).order_by(User.username).options(selectinload(User.groups))
    if user.role != Role.admin:  # 待核准的申請只有管理員看得到
        stmt = stmt.where(User.pending_approval.is_(False))
    return db.scalars(stmt).all()


@router.post("", response_model=UserOut, status_code=201)
def create_user(db: DB, admin: Admin, body: UserCreate):
    if db.scalar(select(User).where(User.username == body.username)):
        raise HTTPException(409, "帳號已存在")
    user = User(
        username=body.username,
        display_name=body.display_name,
        password_hash=hash_password(body.password),
        email=body.email,
        department=body.department,
        role=body.role,
        must_change_password=True,  # 第一次登入要改成自己的密碼
    )
    db.add(user)
    db.flush()
    audit.log(db, admin, "create", "user", user.id, username=user.username, role=user.role.value)
    db.commit()
    return user


@router.post("/assign-job", response_model=list[UserOut])
def assign_job(db: DB, admin: Admin, body: AssignJobIn):
    """P104：一次把多人加入同一個職務（原本的群組與職務保留）。"""
    g = db.get(Group, body.group_id)
    if not g:
        raise HTTPException(404, "找不到職務")
    if not g.permissions:
        raise HTTPException(409, f"「{g.name}」沒有設定任何模組權限，只能用在審核流程；請先到「群組／職務」設定權限")
    if g.ldap_group:
        raise HTTPException(409, f"「{g.name}」的成員由 AD 群組同步，請在 AD 調整")
    ids = list(dict.fromkeys(body.user_ids))
    users = list(db.scalars(select(User).where(User.id.in_(ids)).order_by(User.username)).all())
    if len(users) != len(ids):
        raise HTTPException(404, "找不到部分使用者")
    have = {m.id for m in g.members}
    added = [u for u in users if u.id not in have]
    g.members = [*g.members, *added]
    audit.log(db, admin, "assign_job", "group", g.id, name=g.name, users=[u.username for u in added])
    db.commit()
    return users


@router.patch("/{user_id}", response_model=UserOut)
def update_user(db: DB, admin: Admin, user_id: int, body: UserUpdate):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "找不到使用者")
    data = body.model_dump(exclude_unset=True)
    if user.auth_source == "ldap":
        locked = sorted(set(data) & {"display_name", "password", "email", "role"})
        if locked:
            raise HTTPException(409, "AD 帳號的姓名、Email、角色與密碼由 AD 管理，請在 AD 修改（角色依 PDM 群組決定）")
        if "is_active" in data:
            user.admin_disabled = not data["is_active"]
    if user.id == admin.id and (data.get("is_active") is False or data.get("role", Role.admin) != Role.admin):
        raise HTTPException(400, "不能停用自己或移除自己的管理員權限")
    if "password" in data:
        user.password_hash = hash_password(data.pop("password"))
        user.must_change_password = user.id != admin.id  # 別人設的密碼，本人下次登入要改掉
        user.reset_requested_at = None
    for k, v in data.items():
        setattr(user, k, v)
    audit.log(db, admin, "update", "user", user.id, fields=sorted(body.model_dump(exclude_unset=True)))
    db.commit()
    return user


@router.post("/{user_id}/use-ldap", response_model=UserOut)
def use_ldap(db: DB, admin: Admin, user_id: int):
    """把本機帳號改成用 AD 登入（帳號名稱要跟 AD 的登入名稱相同）。"""
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "找不到使用者")
    if not ldap_auth.enabled():
        raise HTTPException(409, "尚未啟用 AD 登入")
    if user.auth_source == "ldap":
        raise HTTPException(409, "已經是 AD 帳號")
    if user.id == admin.id:
        raise HTTPException(409, "不能轉換自己的帳號：請保留至少一個本機管理員，AD 故障時才能登入處理")
    try:
        conn = ldap_auth.service_connection()
        try:
            lu = ldap_auth.find_user(conn, user.username)
        finally:
            conn.unbind()
    except ldap_auth.LdapUnavailable as e:
        raise HTTPException(503, f"無法連線到 AD：{e}") from e
    if not lu:
        raise HTTPException(404, f"AD 找不到登入名稱為 {user.username} 的帳號")
    if ldap_auth.role_for(lu.groups) is None:
        raise HTTPException(409, f"{user.username} 不在任何 PDM 角色群組，請先請 IT 加入群組")
    user.auth_source = "ldap"
    user.password_hash = ldap_auth.LDAP_PASSWORD_HASH
    audit.log(db, admin, "use_ldap", "user", user.id, username=user.username, dn=lu.dn)
    ldap_auth.upsert_user(db, lu, admin)
    db.commit()
    return user


def _pending(db, user_id: int) -> User:
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "找不到使用者")
    if not user.pending_approval:
        raise HTTPException(409, "這個帳號不是待核准的申請")
    return user


@router.post("/{user_id}/approve", response_model=UserOut)
def approve(db: DB, admin: Admin, user_id: int, body: ApproveIn):
    """核准自行申請的帳號並指定角色。"""
    user = _pending(db, user_id)
    user.pending_approval = False
    user.is_active = True
    user.role = body.role
    audit.log(db, admin, "approve_signup", "user", user.id, username=user.username, role=body.role.value)
    db.commit()
    return user


@router.post("/{user_id}/reject", status_code=204)
def reject(db: DB, admin: Admin, user_id: int):
    """拒絕申請：直接刪除這個帳號（還沒用過，不會有關聯資料）。"""
    user = _pending(db, user_id)
    audit.log(db, admin, "reject_signup", "user", user.id, username=user.username, display_name=user.display_name)
    db.delete(user)
    db.commit()


TEMP_PASSWORD_CHARS = "ABCDEFGHJKMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789"  # 排除 0/O、1/l/I 等易混字元


@router.post("/{user_id}/reset-password")
def reset_password(db: DB, admin: Admin, user_id: int):
    """產生臨時密碼（只顯示這一次）；本人登入後必須改密碼。"""
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "找不到使用者")
    if user.auth_source == "ldap":
        raise HTTPException(409, "AD 帳號的密碼請洽 IT 在 AD 重設")
    if user.id == admin.id:
        raise HTTPException(409, "請到「我的帳號」修改自己的密碼")
    temp = "".join(secrets.choice(TEMP_PASSWORD_CHARS) for _ in range(10))
    user.password_hash = hash_password(temp)
    user.must_change_password = True
    user.reset_requested_at = None
    audit.log(db, admin, "reset_password", "user", user.id, username=user.username)
    db.commit()
    return {"username": user.username, "temporary_password": temp}

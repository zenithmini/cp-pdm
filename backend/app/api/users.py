from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from app.deps import DB, Admin, CurrentUser
from app.models import Role, User
from app.schemas import UserCreate, UserOut, UserUpdate
from app.security import hash_password
from app.services import audit

router = APIRouter(prefix="/api/users", tags=["users"])


@router.get("", response_model=list[UserOut])
def list_users(db: DB, _: CurrentUser):
    return db.scalars(select(User).order_by(User.username)).all()


@router.post("", response_model=UserOut, status_code=201)
def create_user(db: DB, admin: Admin, body: UserCreate):
    if db.scalar(select(User).where(User.username == body.username)):
        raise HTTPException(409, "帳號已存在")
    user = User(
        username=body.username,
        display_name=body.display_name,
        password_hash=hash_password(body.password),
        email=body.email,
        role=body.role,
    )
    db.add(user)
    db.flush()
    audit.log(db, admin, "create", "user", user.id, username=user.username, role=user.role.value)
    db.commit()
    return user


@router.patch("/{user_id}", response_model=UserOut)
def update_user(db: DB, admin: Admin, user_id: int, body: UserUpdate):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "找不到使用者")
    data = body.model_dump(exclude_unset=True)
    if user.id == admin.id and (data.get("is_active") is False or data.get("role", Role.admin) != Role.admin):
        raise HTTPException(400, "不能停用自己或移除自己的管理員權限")
    if "password" in data:
        user.password_hash = hash_password(data.pop("password"))
    for k, v in data.items():
        setattr(user, k, v)
    audit.log(db, admin, "update", "user", user.id, fields=sorted(body.model_dump(exclude_unset=True)))
    db.commit()
    return user

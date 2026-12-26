from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from app.deps import DB, Admin, CurrentUser
from app.models import Group, User, WorkflowStepGroup
from app.schemas import GroupIn, GroupOut
from app.services import audit, ldap_auth, permissions

router = APIRouter(prefix="/api/groups", tags=["workflow"])


def _members(db, ids: list[int]) -> list[User]:
    ids = list(dict.fromkeys(ids))
    users = db.scalars(select(User).where(User.id.in_(ids))).all() if ids else []
    if len(users) != len(ids):
        raise HTTPException(404, "找不到部分使用者")
    return list(users)


def _ldap_group(body: GroupIn) -> str | None:
    value = (body.ldap_group or "").strip()
    if value and not ldap_auth.enabled():
        raise HTTPException(409, "尚未啟用 AD 登入，不能設定對應的 AD 群組")
    return value or None


def _resync_members(db, g: Group) -> None:
    """剛設定對應時，立刻從 AD 帶入成員（只含已在 PDM 的 AD 帳號，其餘人第一次登入或每日同步時加入）。"""
    try:
        conn = ldap_auth.service_connection()
        try:
            people = ldap_auth.group_member_users(conn, g.ldap_group)
        finally:
            conn.unbind()
    except (ldap_auth.LdapUnavailable, ldap_auth.LdapError) as e:
        raise HTTPException(409, f"無法讀取 AD 群組：{e}") from e
    names = {p.username for p in people}
    g.members = list(
        db.scalars(select(User).where(User.username.in_(names), User.auth_source == "ldap", User.is_active.is_(True))).all()
    ) if names else []


def _permissions(body: GroupIn, current: dict | None) -> dict:
    if body.permissions is None:
        return current or {}
    try:
        return permissions.clean(body.permissions)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


@router.get("/modules")
def modules(_: CurrentUser):
    """P104：可設定權限的模組、等級與職務範本。"""
    return {
        "modules": [{"key": k, "label": label, "description": d} for k, (label, d) in permissions.MODULES.items()],
        "levels": [{"key": k, "label": v} for k, v in permissions.LEVEL_LABEL.items()],
        "templates": permissions.TEMPLATES,
    }


@router.get("", response_model=list[GroupOut])
def list_groups(db: DB, _: CurrentUser):
    return db.scalars(select(Group).order_by(Group.name)).all()


@router.post("", response_model=GroupOut, status_code=201)
def create_group(db: DB, admin: Admin, body: GroupIn):
    if db.scalar(select(Group).where(Group.name == body.name)):
        raise HTTPException(409, "群組名稱已存在")
    g = Group(
        name=body.name,
        description=body.description,
        ldap_group=_ldap_group(body),
        members=[] if _ldap_group(body) else _members(db, body.member_ids),
        permissions=_permissions(body, None),
    )
    if g.ldap_group:
        _resync_members(db, g)
    db.add(g)
    db.flush()
    audit.log(db, admin, "create", "group", g.id, name=g.name, members=[u.username for u in g.members], permissions=g.permissions)
    db.commit()
    return g


@router.put("/{group_id}", response_model=GroupOut)
def update_group(db: DB, admin: Admin, group_id: int, body: GroupIn):
    g = db.get(Group, group_id)
    if not g:
        raise HTTPException(404, "找不到群組")
    if body.name != g.name and db.scalar(select(Group).where(Group.name == body.name)):
        raise HTTPException(409, "群組名稱已存在")
    g.name, g.description = body.name, body.description
    before = dict(g.permissions or {})
    g.permissions = _permissions(body, before)
    mapped = _ldap_group(body)
    if mapped:
        if mapped != g.ldap_group:
            g.ldap_group = mapped
            _resync_members(db, g)
    else:
        g.ldap_group = None
        g.members = _members(db, body.member_ids)
    changed = {"permissions": {"before": before, "after": g.permissions}} if before != g.permissions else {}
    audit.log(db, admin, "update", "group", g.id, name=g.name, members=[u.username for u in g.members], **changed)
    db.commit()
    return g


@router.delete("/{group_id}", status_code=204)
def delete_group(db: DB, admin: Admin, group_id: int):
    g = db.get(Group, group_id)
    if not g:
        raise HTTPException(404, "找不到群組")
    if db.scalar(select(WorkflowStepGroup.id).where(WorkflowStepGroup.group_id == g.id)):
        raise HTTPException(409, "審核流程範本還在使用這個群組，不能刪除")
    audit.log(db, admin, "delete", "group", g.id, name=g.name)
    g.members = []
    db.delete(g)
    db.commit()

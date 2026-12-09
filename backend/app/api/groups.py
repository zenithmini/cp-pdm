from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from app.deps import DB, Admin, CurrentUser
from app.models import Group, User, WorkflowStepGroup
from app.schemas import GroupIn, GroupOut
from app.services import audit

router = APIRouter(prefix="/api/groups", tags=["workflow"])


def _members(db, ids: list[int]) -> list[User]:
    ids = list(dict.fromkeys(ids))
    users = db.scalars(select(User).where(User.id.in_(ids))).all() if ids else []
    if len(users) != len(ids):
        raise HTTPException(404, "找不到部分使用者")
    return list(users)


@router.get("", response_model=list[GroupOut])
def list_groups(db: DB, _: CurrentUser):
    return db.scalars(select(Group).order_by(Group.name)).all()


@router.post("", response_model=GroupOut, status_code=201)
def create_group(db: DB, admin: Admin, body: GroupIn):
    if db.scalar(select(Group).where(Group.name == body.name)):
        raise HTTPException(409, "群組名稱已存在")
    g = Group(name=body.name, description=body.description, members=_members(db, body.member_ids))
    db.add(g)
    db.flush()
    audit.log(db, admin, "create", "group", g.id, name=g.name, members=[u.username for u in g.members])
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
    g.members = _members(db, body.member_ids)
    audit.log(db, admin, "update", "group", g.id, name=g.name, members=[u.username for u in g.members])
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

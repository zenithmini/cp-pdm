"""代理人設定（P8）：請假時指定代理人，代理期間代理人可以用被代理人的身分簽核。"""

from fastapi import APIRouter, HTTPException
from sqlalchemy import or_, select

from app.deps import DB, CurrentUser
from app.models import Delegation, Role, User
from app.schemas import DelegationIn, DelegationOut
from app.services import audit, workflow
from app.services.notify import notify

router = APIRouter(prefix="/api/delegations", tags=["workflow"])


def _out(d: Delegation) -> DelegationOut:
    out = DelegationOut.model_validate(d)
    out.active = d.starts_on <= workflow.today() <= d.ends_on
    return out


@router.get("", response_model=list[DelegationOut])
def list_delegations(db: DB, user: CurrentUser, all: bool = False):
    """我設定的代理，以及別人指定我代理的；管理員加 all=true 可以看全部。"""
    stmt = select(Delegation)
    if not (all and user.role == Role.admin):
        stmt = stmt.where(or_(Delegation.user_id == user.id, Delegation.delegate_id == user.id))
    rows = db.scalars(stmt.order_by(Delegation.starts_on.desc(), Delegation.id.desc()).limit(300)).all()
    return [_out(d) for d in rows]


@router.post("", response_model=DelegationOut, status_code=201)
def create_delegation(db: DB, user: CurrentUser, body: DelegationIn):
    principal_id = body.user_id or user.id
    if principal_id != user.id and user.role != Role.admin:
        raise HTTPException(403, "只能設定自己的代理人")
    principal = db.get(User, principal_id)
    delegate = db.get(User, body.delegate_id)
    if not principal or not delegate:
        raise HTTPException(404, "找不到使用者")
    if delegate.id == principal.id:
        raise HTTPException(422, "代理人不能是自己")
    if not delegate.is_active:
        raise HTTPException(422, f"{delegate.display_name} 的帳號已停用，不能當代理人")
    if body.ends_on < body.starts_on:
        raise HTTPException(422, "結束日期不能早於開始日期")
    if body.ends_on < workflow.today():
        raise HTTPException(422, "結束日期已經過了")
    overlap = db.scalar(
        select(Delegation).where(
            Delegation.user_id == principal.id,
            Delegation.starts_on <= body.ends_on,
            Delegation.ends_on >= body.starts_on,
        )
    )
    if overlap:
        raise HTTPException(
            409,
            f"{principal.display_name} 在 {overlap.starts_on}～{overlap.ends_on} 已經指定 "
            f"{overlap.delegate.display_name} 代理，期間不能重疊",
        )
    d = Delegation(
        user=principal,
        delegate=delegate,
        starts_on=body.starts_on,
        ends_on=body.ends_on,
        note=body.note.strip(),
        created_by=user,
    )
    db.add(d)
    db.flush()
    audit.log(
        db,
        user,
        "create",
        "delegation",
        d.id,
        principal=principal.display_name,
        delegate=delegate.display_name,
        period=f"{d.starts_on}～{d.ends_on}",
    )
    notify(
        db,
        [delegate],
        f"代理簽核：{principal.display_name} 指定你為代理人",
        f"{d.starts_on}～{d.ends_on} 期間，輪到 {principal.display_name} 簽核的審核單會出現在你的待辦，"
        "你可以代理核准或退回。" + (f"說明：{d.note}" if d.note else ""),
        "/reviews",
    )
    db.commit()
    return _out(d)


@router.delete("/{delegation_id}", status_code=204)
def delete_delegation(db: DB, user: CurrentUser, delegation_id: int):
    """取消代理（已經代理簽過的紀錄仍保留在審核單上）。"""
    d = db.get(Delegation, delegation_id)
    if not d:
        raise HTTPException(404, "找不到代理設定")
    if user.role != Role.admin and user.id not in (d.user_id, d.created_by_id):
        raise HTTPException(403, "只有本人或管理員可以取消代理")
    audit.log(
        db,
        user,
        "delete",
        "delegation",
        d.id,
        principal=d.user.display_name,
        delegate=d.delegate.display_name,
        period=f"{d.starts_on}～{d.ends_on}",
    )
    db.delete(d)
    db.commit()

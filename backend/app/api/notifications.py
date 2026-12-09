from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import func, select, update

from app.deps import DB, CurrentUser
from app.models import Notification, utcnow
from app.schemas import NotificationOut, NotificationPage

router = APIRouter(prefix="/api/notifications", tags=["notifications"])


def _unread(db, user_id: int) -> int:
    return db.scalar(
        select(func.count()).select_from(Notification).where(Notification.user_id == user_id, Notification.read_at.is_(None))
    )


@router.get("", response_model=NotificationPage)
def list_notifications(db: DB, user: CurrentUser, unread_only: bool = False, limit: int = Query(30, ge=1, le=200)):
    stmt = select(Notification).where(Notification.user_id == user.id)
    if unread_only:
        stmt = stmt.where(Notification.read_at.is_(None))
    items = db.scalars(stmt.order_by(Notification.id.desc()).limit(limit)).all()
    return NotificationPage(unread=_unread(db, user.id), items=[NotificationOut.model_validate(n) for n in items])


@router.get("/unread-count")
def unread_count(db: DB, user: CurrentUser):
    return {"count": _unread(db, user.id)}


@router.post("/{notification_id}/read", response_model=NotificationOut)
def mark_read(db: DB, user: CurrentUser, notification_id: int):
    n = db.get(Notification, notification_id)
    if not n or n.user_id != user.id:
        raise HTTPException(404, "找不到通知")
    n.read_at = n.read_at or utcnow()
    db.commit()
    return n


@router.post("/read-all")
def mark_all_read(db: DB, user: CurrentUser):
    db.execute(
        update(Notification)
        .where(Notification.user_id == user.id, Notification.read_at.is_(None))
        .values(read_at=utcnow())
    )
    db.commit()
    return {"unread": 0}

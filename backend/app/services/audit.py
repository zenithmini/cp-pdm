from sqlalchemy.orm import Session

from app.models import AuditLog, User


def log(db: Session, user: User | None, action: str, entity_type: str, entity_id: int | None, **detail) -> None:
    """寫入稽核紀錄（與呼叫端同一個交易一起寫入）。"""
    db.add(
        AuditLog(
            user_id=user.id if user else None,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            detail=detail,
        )
    )

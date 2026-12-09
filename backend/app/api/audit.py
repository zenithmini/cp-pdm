import csv
import io
import json
from datetime import date, datetime, time, timedelta, timezone

from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.deps import DB, Admin
from app.models import AuditLog
from app.schemas import AuditOut, AuditPage

router = APIRouter(prefix="/api/audit", tags=["audit"])


def _query(user_id, action, entity_type, entity_id, date_from: date | None, date_to: date | None):
    stmt = select(AuditLog)
    if user_id:
        stmt = stmt.where(AuditLog.user_id == user_id)
    if action:
        stmt = stmt.where(AuditLog.action == action)
    if entity_type:
        stmt = stmt.where(AuditLog.entity_type == entity_type)
    if entity_id:
        stmt = stmt.where(AuditLog.entity_id == entity_id)
    if date_from:
        stmt = stmt.where(AuditLog.created_at >= datetime.combine(date_from, time.min, timezone.utc))
    if date_to:
        stmt = stmt.where(AuditLog.created_at < datetime.combine(date_to + timedelta(days=1), time.min, timezone.utc))
    return stmt


@router.get("", response_model=AuditPage)
def list_audit(
    db: DB,
    _: Admin,
    user_id: int | None = None,
    action: str | None = None,
    entity_type: str | None = None,
    entity_id: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
):
    stmt = _query(user_id, action, entity_type, entity_id, date_from, date_to)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.options(selectinload(AuditLog.user)).order_by(AuditLog.id.desc()).offset(offset).limit(limit))
    return AuditPage(total=total, items=[AuditOut.model_validate(r) for r in rows])


@router.get("/actions")
def list_actions(db: DB, _: Admin):
    return {
        "actions": sorted(db.scalars(select(AuditLog.action).distinct())),
        "entity_types": sorted(db.scalars(select(AuditLog.entity_type).distinct())),
    }


@router.get("/export")
def export_audit(
    db: DB,
    _: Admin,
    user_id: int | None = None,
    action: str | None = None,
    entity_type: str | None = None,
    entity_id: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
):
    """匯出 CSV（UTF-8 BOM，Excel 可以直接開啟）。"""
    stmt = _query(user_id, action, entity_type, entity_id, date_from, date_to)
    rows = db.scalars(stmt.options(selectinload(AuditLog.user)).order_by(AuditLog.id))
    buf = io.StringIO()
    buf.write("﻿")
    w = csv.writer(buf)
    w.writerow(["時間(UTC)", "使用者", "動作", "對象", "對象ID", "內容"])
    for r in rows:
        w.writerow(
            [
                r.created_at.strftime("%Y-%m-%d %H:%M:%S"),
                r.user.username if r.user else "",
                r.action,
                r.entity_type,
                r.entity_id or "",
                json.dumps(r.detail, ensure_ascii=False),
            ]
        )
    return StreamingResponse(
        iter([buf.getvalue().encode("utf-8")]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=audit.csv"},
    )

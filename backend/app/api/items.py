"""料號主檔（P19）與 ERP 料號同步：推送紀錄（管理員）、變更清單拉取與回報（ERP 金鑰）。"""

import io
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.bom import ErpKey
from app.api.common import disposition
from app.config import get_settings
from app.deps import DB, Admin, CurrentUser, Editor
from app.models import Document, ErpOutbox, Item, utcnow
from app.services import audit, erp, items
from app.services.versioning import VersioningError

router = APIRouter(prefix="/api", tags=["items"])
MAX_IMPORT_BYTES = 5 * 1024 * 1024


class ItemFields(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    spec: str | None = Field(default=None, max_length=255)
    material: str | None = Field(default=None, max_length=100)
    unit: str | None = Field(default=None, max_length=16)
    category: str | None = Field(default=None, max_length=100)
    weight: float | None = Field(default=None, ge=0)
    note: str | None = None
    heat_treatment: str | None = Field(default=None, max_length=100)
    surface_treatment: str | None = Field(default=None, max_length=100)
    unit_cost: float | None = Field(default=None, ge=0)


class ItemIn(ItemFields):
    number: str = Field(min_length=1, max_length=40)


class AckIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=1000)
    status: Literal["ok", "error"] = "ok"
    message: str = Field(default="", max_length=2000)


def _fail(e: VersioningError):
    raise HTTPException(e.status_code, e.message)


def _item(db, item_id: int) -> Item:
    i = db.get(Item, item_id)
    if not i:
        raise HTTPException(404, "找不到料號")
    return i


def _row_out(r: ErpOutbox) -> dict:
    return {
        "id": r.id,
        "entity_type": r.entity_type,
        "entity_id": r.entity_id,
        "number": r.number,
        "event": r.event,
        "name": (r.payload or {}).get("name") or (r.payload or {}).get("title", ""),
        "push_status": r.push_status,
        "attempts": r.attempts,
        "last_error": r.last_error,
        "next_attempt_at": r.next_attempt_at,
        "sent_at": r.sent_at,
        "acked_at": r.acked_at,
        "ack_status": r.ack_status,
        "ack_message": r.ack_message,
        "created_at": r.created_at,
        "payload": r.payload,
    }


# ---------------------------------------------------------------- 料號主檔


@router.get("/items")
def list_items(
    db: DB,
    _: CurrentUser,
    q: str = "",
    status: Literal["draft", "active", "inactive"] | None = None,
    erp_status: Annotated[str | None, Query(alias="erp")] = None,
    preference: Literal["normal", "preferred", "restricted"] | None = None,
    family: Annotated[int | None, Query(description="零件族 id；0 = 未分類")] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
):
    total, rows = items.search(db, q, status, erp_status, offset, limit, preference, family)
    return {"total": total, "items": rows, "categories": items.categories(db)}


@router.post("/items", status_code=201)
def create_item(db: DB, user: Editor, body: ItemIn):
    try:
        item, warnings = items.create(db, user, body.model_dump(exclude_none=True))
    except VersioningError as e:
        db.rollback()
        _fail(e)
    db.commit()
    return {**items.item_out(db, item), "warnings": warnings}


@router.get("/items/export.xlsx")
def export_items(db: DB, user: CurrentUser, active_only: bool = False):
    data = items.export_excel(db, active_only)
    audit.log(db, user, "report_export", "item", None, kind="items", active_only=active_only)
    db.commit()
    return Response(
        data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": disposition("料號主檔.xlsx")},
    )


@router.post("/items/import-excel")
async def import_items(db: DB, user: Editor, file: UploadFile = File(...), commit: bool = Form(False)):
    data = await file.read(MAX_IMPORT_BYTES + 1)
    if len(data) > MAX_IMPORT_BYTES:
        raise HTTPException(413, "檔案太大（上限 5 MB）")
    try:
        rows = items.preview(db, items.parse_excel(io.BytesIO(data)))
    except VersioningError as e:
        _fail(e)
    result = {
        "rows": [
            {"row": r.row, "action": r.action, "errors": r.errors, "changes": r.changes,
             **{k: r.data.get(k) for k in ("number", *items.FIELDS)},
             "family": r.data.get("family_label"), "params": r.data.get("params")}
            for r in rows
        ],
        "counts": {a: sum(r.action == a for r in rows) for a in ("create", "update", "unchanged", "error")},
    }
    if commit:
        try:
            result["committed"] = items.commit_import(db, rows, user)
        except VersioningError as e:
            db.rollback()
            _fail(e)
        db.commit()
    return result


@router.post("/items/backfill")
def backfill(db: DB, user: Admin):
    n = items.backfill(db, user)
    db.commit()
    return {"created": n}


@router.get("/items/{item_id}")
def get_item(db: DB, _: CurrentUser, item_id: int):
    return items.item_out(db, _item(db, item_id))


@router.put("/items/{item_id}")
def update_item(db: DB, user: Editor, item_id: int, body: ItemFields):
    item = _item(db, item_id)
    try:
        warnings = items.update(db, item, user, body.model_dump(exclude_unset=True))
    except VersioningError as e:
        db.rollback()
        _fail(e)
    db.commit()
    return {**items.item_out(db, item), "warnings": warnings}


@router.post("/items/{item_id}/inactivate")
def inactivate(db: DB, user: Editor, item_id: int):
    item = _item(db, item_id)
    try:
        items.inactivate(db, item, user)
    except VersioningError as e:
        _fail(e)
    db.commit()
    return items.item_out(db, item)


@router.post("/items/{item_id}/activate")
def activate(db: DB, user: Editor, item_id: int):
    item = _item(db, item_id)
    try:
        items.activate(db, item, user)
    except VersioningError as e:
        _fail(e)
    db.commit()
    return items.item_out(db, item)


@router.get("/documents/{doc_id}/item")
def document_item(db: DB, _: CurrentUser, doc_id: int):
    """文件的料號；沒有時回傳建議值（只有版次綁在編號上的圖面或 3D 才有料號）。"""
    doc = db.get(Document, doc_id)
    if not doc:
        raise HTTPException(404, "找不到文件")
    if not doc.revision_in_number or not doc.doc_number:
        return {"applicable": False, "item": None, "suggest": None}
    item = db.scalar(select(Item).where(Item.number == doc.doc_number))
    return {
        "applicable": True,
        "item": items.item_out(db, item) if item else None,
        "suggest": None if item else items.suggest(doc),
        "part_conflict": bool(not item and items.duplicates_part(db, doc.doc_number)),
    }


# ---------------------------------------------------------------- ERP 同步紀錄（管理員）


@router.get("/erp/outbox")
def outbox(
    db: DB,
    _: Admin,
    status: Literal["pending", "sent", "failed", "skipped", "unacked"] | None = None,
    number: str = "",
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
):
    stmt = select(ErpOutbox)
    if status == "unacked":
        stmt = stmt.where(ErpOutbox.acked_at.is_(None))
    elif status:
        stmt = stmt.where(ErpOutbox.push_status == status)
    if number.strip():
        stmt = stmt.where(ErpOutbox.number.ilike(f"%{number.strip()}%"))
    rows = db.scalars(stmt.order_by(ErpOutbox.id.desc())).all()
    failed = db.scalars(select(ErpOutbox.id).where(ErpOutbox.push_status == "failed")).all()
    return {
        "total": len(rows),
        "items": [_row_out(r) for r in rows[offset : offset + limit]],
        "failed": len(failed),
        "push_enabled": bool(get_settings().item_webhook_url),
    }


def _resend(db, rows: list[ErpOutbox], user) -> dict:
    if not get_settings().item_webhook_url:
        raise HTTPException(409, "沒有設定 PDM_ITEM_WEBHOOK_URL，事件只供 ERP 拉取")
    ok = 0
    for r in rows:
        ok += erp.push(db, r)
    audit.log(db, user, "erp_resend", "erp_outbox", rows[0].id if len(rows) == 1 else None,
              count=len(rows), ok=ok, numbers=[r.number for r in rows][:50])
    db.commit()
    return {"count": len(rows), "ok": ok}


@router.post("/erp/outbox/resend-failed")
def resend_failed(db: DB, user: Admin):
    rows = db.scalars(select(ErpOutbox).where(ErpOutbox.push_status == "failed").order_by(ErpOutbox.id)).all()
    if not rows:
        return {"count": 0, "ok": 0}
    return _resend(db, list(rows), user)


@router.post("/erp/outbox/{row_id}/resend")
def resend(db: DB, user: Admin, row_id: int):
    row = db.get(ErpOutbox, row_id)
    if not row:
        raise HTTPException(404, "找不到同步事件")
    result = _resend(db, [row], user)
    return {**result, "event": _row_out(row)}


# ---------------------------------------------------------------- ERP 拉取（X-API-Key）


@router.get("/erp/changes")
def changes(db: DB, _: ErpKey, after: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=500)] = 100):
    """料號變更清單：id 大於 after 的事件，依 id 排序。下次帶回 next_after。"""
    rows = db.scalars(select(ErpOutbox).where(ErpOutbox.id > after).order_by(ErpOutbox.id).limit(limit + 1)).all()
    more = len(rows) > limit
    rows = rows[:limit]
    db.commit()  # 記錄金鑰使用時間
    return {
        "events": [erp.message(r) for r in rows],
        "next_after": rows[-1].id if rows else after,
        "has_more": more,
    }


@router.post("/erp/changes/ack")
def ack(db: DB, _: ErpKey, body: AckIn):
    """ERP 回報已寫入（ok）或寫入失敗（error，附訊息）。"""
    rows = db.scalars(select(ErpOutbox).where(ErpOutbox.id.in_(body.ids))).all()
    now = utcnow()
    for r in rows:
        r.acked_at, r.ack_status, r.ack_message = now, body.status, body.message
    db.commit()
    found = {r.id for r in rows}
    return {"acked": len(rows), "not_found": [i for i in body.ids if i not in found]}

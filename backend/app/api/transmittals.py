"""發圖單與收件單位（P17）：所有人可看與下載（檢視者只拿加浮水印的 PDF），工程師以上可建立、發出、登記回覆。"""

import os
from datetime import date

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from app.api.common import disposition
from app.deps import DB, CurrentUser, Editor
from app.models import Document, Recipient, TransmittalItem
from app.services import audit, transmittals
from app.services.transmittals import TransmittalError

router = APIRouter(prefix="/api", tags=["transmittals"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class RecipientIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    contact: str = Field("", max_length=100)
    email: str = Field("", max_length=200)
    phone: str = Field("", max_length=50)
    note: str = ""
    is_active: bool = True


class TransmittalIn(BaseModel):
    project_id: int | None = None
    recipient_id: int | None = None
    purpose: transmittals.TransmittalPurpose = transmittals.TransmittalPurpose.for_approval
    subject: str = Field("", max_length=255)
    note: str = ""
    file_format: str = "pdf"
    stamp: bool = True
    reply_due: date | None = None


class ItemIn(BaseModel):
    document_id: int
    version_id: int | None = None
    copies: int = Field(1, ge=1, le=999)
    note: str = Field("", max_length=255)


class ItemUpdate(BaseModel):
    version_id: int | None = None
    copies: int | None = Field(None, ge=1, le=999)
    note: str | None = Field(None, max_length=255)


class CancelIn(BaseModel):
    reason: str = ""


def _fail(e: TransmittalError):
    raise HTTPException(e.status, e.detail)


def _load(db, transmittal_id: int):
    try:
        return transmittals.load(db, transmittal_id)
    except TransmittalError as e:
        _fail(e)


def _detail(db, transmittal_id: int) -> dict:
    from app.services import paper_copies, portal

    db.expire_all()
    t = _load(db, transmittal_id)
    n, total = paper_copies.count_for_transmittal(db, t.id)
    return {**transmittals.out(t), "portal": portal.out(db, t), "paper_copies": {"count": n, "copies": total}}


def _item(t, item_id: int) -> TransmittalItem:
    item = next((i for i in t.items if i.id == item_id), None)
    if item is None:
        raise HTTPException(404, "找不到這一項")
    return item


# ---------------------------------------------------------------- 收件單位


@router.get("/recipients")
def list_recipients(db: DB, _: CurrentUser, include_inactive: bool = False):
    from sqlalchemy import select

    stmt = select(Recipient).order_by(Recipient.name)
    if not include_inactive:
        stmt = stmt.where(Recipient.is_active.is_(True))
    return [transmittals.recipient_out(r) for r in db.scalars(stmt).all()]


@router.post("/recipients", status_code=201)
def create_recipient(db: DB, user: Editor, body: RecipientIn):
    try:
        r = transmittals.save_recipient(db, body.model_dump())
    except TransmittalError as e:
        _fail(e)
    audit.log(db, user, "recipient_create", "recipient", r.id, name=r.name)
    db.commit()
    return transmittals.recipient_out(r)


@router.put("/recipients/{recipient_id}")
def update_recipient(db: DB, user: Editor, recipient_id: int, body: RecipientIn):
    r = db.get(Recipient, recipient_id)
    if not r:
        raise HTTPException(404, "找不到收件單位")
    try:
        transmittals.save_recipient(db, body.model_dump(), r)
    except TransmittalError as e:
        _fail(e)
    audit.log(db, user, "recipient_update", "recipient", r.id, name=r.name)
    db.commit()
    return transmittals.recipient_out(r)


# ---------------------------------------------------------------- 發圖單


def _search(db, project_id, recipient_id, status, purpose, q, flag):
    try:
        return transmittals.search(
            db, project_id=project_id, recipient_id=recipient_id, status=status or None, purpose=purpose or None, q=q, flag=flag
        )
    except ValueError:
        raise HTTPException(422, "篩選條件不正確")


@router.get("/transmittals")
def list_transmittals(
    db: DB,
    _: CurrentUser,
    project_id: int | None = None,
    recipient_id: int | None = None,
    status: str = "",
    purpose: str = "",
    q: str = "",
    flag: str = "",
    page: int = 1,
    page_size: int = 50,
):
    rows = _search(db, project_id, recipient_id, status, purpose, q, flag)
    page, page_size = max(1, page), min(max(1, page_size), 200)
    now = transmittals.today()
    return {
        "items": [transmittals.brief(t, now) for t in rows[(page - 1) * page_size: page * page_size]],
        "total": len(rows),
        "counts": transmittals.counts(rows),
    }


@router.get("/transmittals/export.xlsx")
def export_transmittals(
    db: DB, user: CurrentUser, project_id: int | None = None, recipient_id: int | None = None,
    status: str = "", purpose: str = "", q: str = "", flag: str = "",
):
    rows = _search(db, project_id, recipient_id, status, purpose, q, flag)
    data = transmittals.export_excel(rows)
    audit.log(db, user, "transmittal_export", "transmittal", None, count=len(rows))
    db.commit()
    return Response(data, media_type=XLSX, headers={"Content-Disposition": disposition(f"發圖登記_{transmittals.today()}.xlsx")})


@router.post("/transmittals", status_code=201)
def create_transmittal(db: DB, user: Editor, body: TransmittalIn):
    try:
        t = transmittals.create(db, user, body.model_dump())
    except TransmittalError as e:
        _fail(e)
    db.commit()
    return _detail(db, t.id)


@router.get("/transmittals/{transmittal_id}")
def get_transmittal(db: DB, _: CurrentUser, transmittal_id: int):
    return _detail(db, transmittal_id)


@router.put("/transmittals/{transmittal_id}")
def update_transmittal(db: DB, user: Editor, transmittal_id: int, body: TransmittalIn):
    t = _load(db, transmittal_id)
    try:
        transmittals.update(db, t, user, body.model_dump())
    except TransmittalError as e:
        db.rollback()
        _fail(e)
    db.commit()
    return _detail(db, t.id)


@router.delete("/transmittals/{transmittal_id}", status_code=204)
def delete_transmittal(db: DB, user: Editor, transmittal_id: int):
    t = _load(db, transmittal_id)
    try:
        transmittals.delete_draft(db, t, user)
    except TransmittalError as e:
        _fail(e)
    db.commit()


@router.post("/transmittals/{transmittal_id}/items", status_code=201)
def add_item(db: DB, _: Editor, transmittal_id: int, body: ItemIn):
    t = _load(db, transmittal_id)
    try:
        transmittals.add_item(db, t, body.document_id, body.version_id, body.copies, body.note)
    except TransmittalError as e:
        db.rollback()
        _fail(e)
    db.commit()
    return _detail(db, t.id)


@router.post("/transmittals/{transmittal_id}/items/from-deliverables")
def add_from_deliverables(db: DB, _: Editor, transmittal_id: int):
    t = _load(db, transmittal_id)
    try:
        result = transmittals.add_from_deliverables(db, t)
    except TransmittalError as e:
        db.rollback()
        _fail(e)
    db.commit()
    return {**result, "transmittal": _detail(db, t.id)}


@router.put("/transmittals/{transmittal_id}/items/{item_id}")
def update_item(db: DB, _: Editor, transmittal_id: int, item_id: int, body: ItemUpdate):
    t = _load(db, transmittal_id)
    try:
        transmittals.update_item(db, t, _item(t, item_id), body.model_dump())
    except TransmittalError as e:
        db.rollback()
        _fail(e)
    db.commit()
    return _detail(db, t.id)


@router.delete("/transmittals/{transmittal_id}/items/{item_id}")
def remove_item(db: DB, _: Editor, transmittal_id: int, item_id: int):
    t = _load(db, transmittal_id)
    try:
        transmittals.remove_item(db, t, _item(t, item_id))
    except TransmittalError as e:
        _fail(e)
    db.commit()
    return _detail(db, t.id)


@router.post("/transmittals/{transmittal_id}/issue")
def issue(db: DB, user: Editor, transmittal_id: int):
    t = _load(db, transmittal_id)
    try:
        transmittals.issue(db, t, user)
    except TransmittalError as e:
        db.rollback()
        _fail(e)
    db.commit()
    return _detail(db, t.id)


@router.post("/transmittals/{transmittal_id}/reply")
def reply(
    db: DB,
    user: Editor,
    transmittal_id: int,
    code: str = Form(...),
    reply_on: date | None = Form(None),
    note: str = Form(""),
    file: UploadFile | None = File(None),
):
    from app.api.documents import _receive

    t = _load(db, transmittal_id)
    upload = _receive(file) if file is not None and file.filename else None
    try:
        transmittals.record_reply(db, t, user, code, reply_on, note, upload)
    except TransmittalError as e:
        db.rollback()
        _fail(e)
    finally:
        if upload is not None:
            upload.path.unlink(missing_ok=True)
    db.commit()
    return _detail(db, t.id)


@router.post("/transmittals/{transmittal_id}/cancel")
def cancel(db: DB, user: Editor, transmittal_id: int, body: CancelIn):
    t = _load(db, transmittal_id)
    try:
        transmittals.cancel(db, t, user, body.reason)
    except TransmittalError as e:
        _fail(e)
    db.commit()
    return _detail(db, t.id)


@router.get("/transmittals/{transmittal_id}/cover.pdf")
def cover(db: DB, _: CurrentUser, transmittal_id: int, download: bool = False):
    t = _load(db, transmittal_id)
    return Response(
        transmittals.cover_pdf(db, t),
        media_type="application/pdf",
        headers={"Content-Disposition": disposition(f"{t.number}_發圖單.pdf", inline=not download)},
    )


@router.get("/transmittals/{transmittal_id}/package.zip")
def package(db: DB, user: CurrentUser, transmittal_id: int):
    t = _load(db, transmittal_id)
    try:
        path, name = transmittals.package(db, t, user)
    except TransmittalError as e:
        _fail(e)
    audit.log(db, user, "transmittal_download", "transmittal", t.id, number=t.number)
    db.commit()
    return FileResponse(
        path, media_type="application/zip", headers={"Content-Disposition": disposition(name)}, background=BackgroundTask(os.unlink, path)
    )


@router.get("/transmittals/{transmittal_id}/reply-file")
def reply_file(db: DB, _: CurrentUser, transmittal_id: int):
    from app.storage import get_storage

    t = _load(db, transmittal_id)
    if not t.reply_file:
        raise HTTPException(404, "沒有回覆附檔")
    data = get_storage().read_bytes(t.reply_file.storage_key)
    return Response(data, media_type="application/octet-stream", headers={"Content-Disposition": disposition(t.reply_filename or "reply")})


@router.get("/documents/{doc_id}/transmittals")
def document_transmittals(db: DB, _: CurrentUser, doc_id: int):
    doc = db.get(Document, doc_id)
    if not doc:
        raise HTTPException(404, "找不到文件")
    return transmittals.for_document(db, doc)

"""P20：圖面審查意見（紅線標註）。"""

from urllib.parse import quote

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.documents import _load, _version
from app.api.reviews import load_review
from app.deps import DB, Admin, CurrentUser
from app.services import audit, markups
from app.services.versioning import VersioningError

router = APIRouter(tags=["markups"])


class MarkupIn(BaseModel):
    version_id: int | None = None
    review_id: int | None = None
    page: int = 0
    kind: str
    geometry: dict
    color: str | None = None
    comment: str = Field(max_length=2000)


class MarkupUpdate(BaseModel):
    comment: str | None = Field(default=None, max_length=2000)
    geometry: dict | None = None
    color: str | None = None


class ReplyIn(BaseModel):
    action: str = "comment"
    text: str = Field(default="", max_length=2000)


class MarkupSettingsIn(BaseModel):
    block_approval: bool


def _err(e: VersioningError):
    return HTTPException(e.status_code, e.message)


@router.get("/api/documents/{doc_id}/versions/{version_id}/pages")
def version_pages(db: DB, user: CurrentUser, doc_id: int, version_id: int):
    doc = _load(db, doc_id)
    v = _version(doc, version_id)
    try:
        meta = markups.pages(db, v)
    except VersioningError as e:
        raise _err(e)
    db.commit()
    return {**meta, "version": {"id": v.id, "label": v.label}}


@router.get("/api/documents/{doc_id}/versions/{version_id}/model")
def version_model(db: DB, user: CurrentUser, doc_id: int, version_id: int):
    """P94：這個版本能不能用 3D 檢視、要載入哪個檔"""
    doc = _load(db, doc_id)
    v = _version(doc, version_id)
    return {**markups.model_source(db, v), "version": {"id": v.id, "label": v.label}}


@router.get("/api/documents/{doc_id}/versions/{version_id}/pages/{page}.png")
def version_page_png(db: DB, user: CurrentUser, doc_id: int, version_id: int, page: int):
    doc = _load(db, doc_id)
    v = _version(doc, version_id)
    try:
        png = markups.page_for(db, doc, v, page, user)
    except VersioningError as e:
        raise _err(e)
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=300"})


@router.get("/api/documents/{doc_id}/markups")
def document_markups(db: DB, user: CurrentUser, doc_id: int, version_id: int | None = None, status: str | None = None):
    doc = _load(db, doc_id)
    items = markups.list_for_document(db, doc, version_id, status)
    cache: dict = {}
    active = markups.auto_review(db, doc, user)
    return {
        "items": [markups.out(db, m, user, cache) for m in items],
        "counts": markups.counts(items),
        "can_add": markups.can_add(db, doc, user, None),
        "review": {"id": active.id, "number": active.number} if active else None,
    }


@router.post("/api/documents/{doc_id}/markups", status_code=201)
def create_markup(db: DB, user: CurrentUser, doc_id: int, body: MarkupIn):
    doc = _load(db, doc_id)
    try:
        m = markups.create(db, doc, user, body.model_dump())
    except VersioningError as e:
        raise _err(e)
    db.commit()
    return markups.out(db, markups.load(db, m.id), user)


@router.put("/api/markups/{markup_id}")
def update_markup(db: DB, user: CurrentUser, markup_id: int, body: MarkupUpdate):
    try:
        m = markups.update(db, markups.load(db, markup_id), user, body.model_dump())
    except VersioningError as e:
        raise _err(e)
    db.commit()
    return markups.out(db, markups.load(db, m.id), user)


@router.delete("/api/markups/{markup_id}", status_code=204)
def delete_markup(db: DB, user: CurrentUser, markup_id: int):
    try:
        markups.delete(db, markups.load(db, markup_id), user)
    except VersioningError as e:
        raise _err(e)
    db.commit()


@router.post("/api/markups/{markup_id}/reply")
def reply_markup(db: DB, user: CurrentUser, markup_id: int, body: ReplyIn):
    try:
        m = markups.reply(db, markups.load(db, markup_id), user, body.action, body.text)
    except VersioningError as e:
        raise _err(e)
    db.commit()
    db.expire_all()
    return markups.out(db, markups.load(db, m.id), user)


@router.get("/api/reviews/{review_id}/markups")
def review_markups(db: DB, user: CurrentUser, review_id: int):
    r = load_review(db, review_id)
    items = markups.list_for_review(db, r)
    cache: dict = {}
    return {
        "items": [markups.out(db, m, user, cache) for m in items],
        "counts": markups.counts(items),
        "block_approval": markups.get_config(db)["block_approval"],
    }


@router.get("/api/reviews/{review_id}/markups/export.xlsx")
def export_review_markups(db: DB, user: CurrentUser, review_id: int):
    r = load_review(db, review_id)
    data = markups.export_excel(db, r)
    audit.log(db, user, "markup_export", "review", r.id, number=r.number)
    db.commit()
    name = quote(f"{r.number}_審查意見.xlsx")
    return Response(
        data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{name}"},
    )


@router.get("/api/system/markup-settings")
def get_markup_settings(db: DB, user: CurrentUser):
    return markups.get_config(db)


@router.put("/api/system/markup-settings")
def put_markup_settings(db: DB, user: Admin, body: MarkupSettingsIn):
    cfg = markups.save_config(db, user, body.model_dump())
    db.commit()
    return cfg

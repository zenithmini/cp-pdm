"""定期複審（P27）。"""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.deps import DB, Admin, CurrentUser, Editor
from app.models import Document
from app.services import periodic_review

router = APIRouter(tags=["periodic-review"])


class SettingsIn(BaseModel):
    enabled: bool = True
    months: dict[str, int] = Field(default_factory=dict)
    remind_days: int = 30


class CommentIn(BaseModel):
    comment: str = ""


class UpdateIn(BaseModel):
    owner_id: int | None = None
    months: int | None = None


@router.get("/api/periodic-review/settings")
def get_settings(db: DB, user: Admin):
    return periodic_review.get_config(db)


@router.put("/api/periodic-review/settings")
def put_settings(db: DB, user: Admin, body: SettingsIn):
    cfg = periodic_review.save_config(db, body.model_dump(), user)
    db.commit()
    return cfg


@router.get("/api/periodic-review")
def search(
    db: DB,
    user: CurrentUser,
    status: str = "attention",
    doc_type: str | None = None,
    mine: bool = False,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
):
    return periodic_review.search(db, user, st=status, doc_type=doc_type, mine=mine, page=page, page_size=page_size)


def _doc(db, doc_id: int) -> Document:
    d = db.get(Document, doc_id)
    if not d:
        raise HTTPException(404, "找不到文件")
    return d


def _out(db, d: Document) -> dict:
    return {"periodic_review": periodic_review.info(db, d), "history": periodic_review.history(db, d)}


@router.get("/api/documents/{doc_id}/periodic-review")
def detail(db: DB, user: CurrentUser, doc_id: int):
    return _out(db, _doc(db, doc_id))


@router.post("/api/documents/{doc_id}/periodic-review/confirm")
def confirm(db: DB, user: Editor, doc_id: int, body: CommentIn):
    d = _doc(db, doc_id)
    periodic_review.confirm(db, d, user, body.comment)
    db.commit()
    return _out(db, d)


@router.post("/api/documents/{doc_id}/periodic-review/revise")
def revise(db: DB, user: Editor, doc_id: int, body: CommentIn):
    d = _doc(db, doc_id)
    res = periodic_review.request_revision(db, d, user, body.comment)
    db.commit()
    return {**res, **_out(db, d)}


@router.put("/api/documents/{doc_id}/periodic-review")
def update(db: DB, user: Editor, doc_id: int, body: UpdateIn):
    d = _doc(db, doc_id)
    periodic_review.update(db, d, user, body.owner_id, body.months)
    db.commit()
    return _out(db, d)

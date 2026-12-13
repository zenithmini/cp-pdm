"""圖面發行前逐份自檢（P39）。"""

from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.common import disposition
from app.deps import DB, CurrentUser, Editor
from app.models import Document, ReviewItem, ReviewRequest
from app.services import self_checks as sc_svc

router = APIRouter(prefix="/api", tags=["self-checks"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class RowIn(BaseModel):
    id: int
    result: Literal["", "ok", "na", "fix"] = ""
    note: str = ""


class SaveIn(BaseModel):
    items: list[RowIn] = []


class ReviewIn(BaseModel):
    status: Literal["accepted", "rejected", ""]
    note: str = ""


def _doc(db, doc_id: int) -> Document:
    d = db.scalar(select(Document).where(Document.id == doc_id).options(selectinload(Document.versions)))
    if not d:
        raise HTTPException(404, "找不到文件")
    return d


def _out(db, sid, user):
    db.expire_all()
    return sc_svc.sc_out(db, sc_svc.load(db, sid), user)


@router.get("/self-checks")
def list_sheets(db: DB, user: CurrentUser, status: str = "", project_id: int | None = None, q: str = "", mine: bool = False):
    return {"items": sc_svc.search(db, user, status=status, project_id=project_id, q=q, mine=mine)}


@router.get("/self-checks/stats")
def stats(db: DB, _: CurrentUser):
    return {"items": sc_svc.stats(db)}


@router.get("/self-checks/stats.xlsx")
def stats_xlsx(db: DB, _: CurrentUser):
    return Response(sc_svc.export_stats(sc_svc.stats(db)), media_type=XLSX, headers={"Content-Disposition": disposition("自檢項目統計.xlsx")})


@router.get("/self-checks/precheck")
def precheck(db: DB, _: CurrentUser, document_ids: list[int] = Query(default=[])):
    docs = db.scalars(select(Document).where(Document.id.in_(document_ids)).options(selectinload(Document.versions))).all()
    return sc_svc.precheck(db, list(docs))


@router.get("/self-checks/{sid}")
def get_one(db: DB, user: CurrentUser, sid: int):
    return sc_svc.sc_out(db, sc_svc.load(db, sid), user)


@router.put("/self-checks/{sid}")
def save(db: DB, user: Editor, sid: int, body: SaveIn):
    sc_svc.save(db, sc_svc.load(db, sid), user, [r.model_dump() for r in body.items])
    db.commit()
    return _out(db, sid, user)


@router.post("/self-checks/{sid}/sync")
def sync(db: DB, user: Editor, sid: int):
    sc_svc.sync(db, sc_svc.load(db, sid), user)
    db.commit()
    return _out(db, sid, user)


@router.post("/self-checks/{sid}/complete")
def complete(db: DB, user: Editor, sid: int):
    sc_svc.complete(db, sc_svc.load(db, sid), user)
    db.commit()
    return _out(db, sid, user)


@router.post("/self-checks/{sid}/reopen")
def reopen(db: DB, user: Editor, sid: int):
    sc_svc.reopen(db, sc_svc.load(db, sid), user)
    db.commit()
    return _out(db, sid, user)


@router.post("/self-checks/{sid}/items/{item_id}/review")
def review_item(db: DB, user: CurrentUser, sid: int, item_id: int, body: ReviewIn):
    sc_svc.review_item(db, sc_svc.load(db, sid), item_id, user, body.status, body.note)
    db.commit()
    return _out(db, sid, user)


@router.get("/self-checks/{sid}/export.xlsx")
def export_sheet(db: DB, _: CurrentUser, sid: int):
    s = sc_svc.load(db, sid)
    return Response(sc_svc.export_sheet(db, s), media_type=XLSX,
                    headers={"Content-Disposition": disposition(f"{s.document.full_number}_自檢表.xlsx")})


@router.get("/documents/{doc_id}/self-check")
def document_sheet(db: DB, user: CurrentUser, doc_id: int):
    return sc_svc.for_document(db, _doc(db, doc_id), user)


@router.post("/documents/{doc_id}/self-check", status_code=201)
def start(db: DB, user: Editor, doc_id: int):
    s = sc_svc.start(db, _doc(db, doc_id), user)
    db.commit()
    db.expire_all()
    return sc_svc.for_document(db, _doc(db, s.document_id), user)


@router.get("/reviews/{rid}/self-checks")
def review_sheets(db: DB, user: CurrentUser, rid: int):
    req = db.scalar(select(ReviewRequest).where(ReviewRequest.id == rid)
                    .options(selectinload(ReviewRequest.items).selectinload(ReviewItem.document).selectinload(Document.versions)))
    if not req:
        raise HTTPException(404, "找不到審核單")
    return sc_svc.for_review(db, req, user)

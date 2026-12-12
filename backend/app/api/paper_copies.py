"""紙本圖發放、改版回收與正本借閱（P31）。"""

from datetime import date
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.common import disposition
from app.deps import DB, Admin, CurrentUser, Editor
from app.models import Document
from app.services import paper_copies

router = APIRouter(prefix="/api", tags=["paper-copies"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class SettingsIn(BaseModel):
    enabled: bool = True
    from_transmittals: bool = True
    recall_days: int = 14
    loan_days: int = 7
    include_reference: bool = False


@router.get("/paper-copies/settings")
def get_settings(db: DB, _: Admin):
    return paper_copies.get_config(db)


@router.put("/paper-copies/settings")
def put_settings(db: DB, user: Admin, body: SettingsIn):
    cfg = paper_copies.save_config(db, body.model_dump(), user)
    db.commit()
    return cfg


class CopyIn(BaseModel):
    document_id: int
    version_id: int | None = None
    kind: Literal["issued", "master"] = "issued"
    copies: int = 1
    holder_name: str = Field("", max_length=200)
    holder_user_id: int | None = None
    recipient_id: int | None = None
    location: str = Field("", max_length=200)
    note: str = ""


class CopyUpdate(BaseModel):
    copies: int | None = None
    holder_name: str | None = Field(None, max_length=200)
    holder_user_id: int | None = None
    recipient_id: int | None = None
    location: str | None = Field(None, max_length=200)
    note: str | None = None


class MarkIn(BaseModel):
    status: Literal["returned", "destroyed", "lost"]
    note: str = ""


class BulkMarkIn(MarkIn):
    ids: list[int]


class ReasonIn(BaseModel):
    reason: str = ""


class LendIn(BaseModel):
    borrower_user_id: int | None = None
    borrower_name: str = Field("", max_length=100)
    due_on: date | None = None
    note: str = ""


class ReturnIn(BaseModel):
    note: str = ""


class ExtendIn(BaseModel):
    due_on: date


def _query(db, status, kind, project_id, document_id, transmittal_id, q, overdue):
    return paper_copies.search(db, status=status, kind=kind, project_id=project_id, document_id=document_id,
                               transmittal_id=transmittal_id, q=q, overdue=overdue)


@router.get("/paper-copies")
def search(
    db: DB,
    _: CurrentUser,
    status: str = "",
    kind: str = "",
    project_id: int | None = None,
    document_id: int | None = None,
    transmittal_id: int | None = None,
    q: str = "",
    overdue: bool = False,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
):
    rows, counts = _query(db, status, kind, project_id, document_id, transmittal_id, q, overdue)
    now = paper_copies.today()
    start = (page - 1) * page_size
    cfg = paper_copies.get_config(db)
    return {"items": [paper_copies.brief(c, now) for c in rows[start:start + page_size]], "total": len(rows), "counts": counts,
            "enabled": cfg["enabled"], "loan_days": cfg["loan_days"]}


@router.get("/paper-copies/export.xlsx")
def export(
    db: DB,
    _: CurrentUser,
    status: str = "",
    kind: str = "",
    project_id: int | None = None,
    document_id: int | None = None,
    transmittal_id: int | None = None,
    q: str = "",
    overdue: bool = False,
):
    rows, _c = _query(db, status, kind, project_id, document_id, transmittal_id, q, overdue)
    return Response(paper_copies.export_excel(rows), media_type=XLSX, headers={"Content-Disposition": disposition("紙本圖登記表.xlsx")})


@router.post("/paper-copies", status_code=201)
def create(db: DB, user: Editor, body: CopyIn):
    c = paper_copies.create(db, user, body.model_dump())
    db.commit()
    return paper_copies.out(paper_copies.load(db, c.id))


@router.post("/paper-copies/bulk-mark")
def bulk_mark(db: DB, user: Editor, body: BulkMarkIn):
    n = paper_copies.bulk_mark(db, body.ids, user, body.status, body.note)
    db.commit()
    return {"count": n}


@router.get("/paper-copies/{cid}")
def get(db: DB, _: CurrentUser, cid: int):
    return paper_copies.out(paper_copies.load(db, cid))


def _done(db, cid: int) -> dict:
    db.commit()
    db.expire_all()
    return paper_copies.out(paper_copies.load(db, cid))


@router.put("/paper-copies/{cid}")
def update(db: DB, user: Editor, cid: int, body: CopyUpdate):
    paper_copies.update(db, paper_copies.load(db, cid), user, body.model_dump(exclude_unset=True))
    return _done(db, cid)


@router.post("/paper-copies/{cid}/mark")
def mark(db: DB, user: Editor, cid: int, body: MarkIn):
    paper_copies.mark(db, paper_copies.load(db, cid), user, body.status, body.note)
    return _done(db, cid)


@router.post("/paper-copies/{cid}/cancel")
def cancel(db: DB, user: Editor, cid: int, body: ReasonIn):
    paper_copies.cancel(db, paper_copies.load(db, cid), user, body.reason)
    return _done(db, cid)


@router.post("/paper-copies/{cid}/lend", status_code=201)
def lend(db: DB, user: Editor, cid: int, body: LendIn):
    paper_copies.lend(db, paper_copies.load(db, cid), user, body.model_dump())
    return _done(db, cid)


@router.post("/paper-loans/{lid}/return")
def receive(db: DB, user: Editor, lid: int, body: ReturnIn):
    loan = paper_copies.load_loan(db, lid)
    paper_copies.receive(db, loan, user, body.note)
    return _done(db, loan.copy_id)


@router.post("/paper-loans/{lid}/extend")
def extend(db: DB, user: Editor, lid: int, body: ExtendIn):
    loan = paper_copies.load_loan(db, lid)
    paper_copies.extend(db, loan, user, body.due_on)
    return _done(db, loan.copy_id)


@router.get("/documents/{doc_id}/paper-copies")
def document_copies(db: DB, _: CurrentUser, doc_id: int):
    doc = db.get(Document, doc_id)
    if not doc:
        raise HTTPException(404, "找不到文件")
    cfg = paper_copies.get_config(db)
    return {"items": paper_copies.for_document(db, doc), "enabled": cfg["enabled"], "loan_days": cfg["loan_days"]}

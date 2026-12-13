"""公差疊加分析（P38）。"""

from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.common import disposition
from app.deps import DB, CurrentUser, Editor
from app.models import Document
from app.services import tolerance_stacks as ts

router = APIRouter(prefix="/api", tags=["tolerance-stacks"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
Num = float | str | None


class ItemIn(BaseModel):
    label: str = ""
    balloon: str = ""
    direction: Literal[1, -1] = 1
    nominal: Num = None
    upper_tol: Num = None
    lower_tol: Num = None
    document_id: int | None = None
    note: str = ""


class StackIn(BaseModel):
    document_id: int
    title: str = Field(..., max_length=255)
    description: str = ""
    unit: str = "mm"
    req_lower: Num = None
    req_upper: Num = None
    from_bom: bool = False
    items: list[ItemIn] = []


class StackUpdate(BaseModel):
    title: str | None = Field(None, max_length=255)
    description: str | None = None
    unit: str | None = None
    req_lower: Num = None
    req_upper: Num = None
    items: list[ItemIn] | None = None


class CalcIn(BaseModel):
    req_lower: Num = None
    req_upper: Num = None
    items: list[ItemIn] = []


def _list(db, user, q, project_id, result, stale, mine):
    return ts.search(db, user, q=q, project_id=project_id, result=result, stale=stale, mine=mine)


@router.get("/tolerance-stacks")
def list_stacks(db: DB, user: CurrentUser, q: str = "", project_id: int | None = None, result: str = "", stale: bool = False,
                mine: bool = False):
    return {"items": [ts.stack_out(s, user, full=False) for s in _list(db, user, q, project_id, result, stale, mine)]}


@router.get("/tolerance-stacks/export.xlsx")
def export_list(db: DB, user: CurrentUser, q: str = "", project_id: int | None = None, result: str = "", stale: bool = False,
                mine: bool = False):
    rows = _list(db, user, q, project_id, result, stale, mine)
    return Response(ts.export_list(rows), media_type=XLSX, headers={"Content-Disposition": disposition("公差分析.xlsx")})


@router.get("/tolerance-stacks/dims")
def dims(db: DB, _: CurrentUser, document_id: int):
    return {"items": ts.dims(db, document_id)}


@router.post("/tolerance-stacks/calc")
def calc(db: DB, _: CurrentUser, body: CalcIn):
    lo, hi = ts.clean_requirement(body.req_lower, body.req_upper)
    rows = ts.clean_items(db, [i.model_dump() for i in body.items])
    return ts.calculate(rows, lo, hi)


@router.post("/tolerance-stacks", status_code=201)
def create(db: DB, user: Editor, body: StackIn):
    data = body.model_dump()
    data["items"] = [i.model_dump() for i in body.items]
    s = ts.create(db, user, data)
    db.commit()
    return ts.stack_out(ts.load(db, s.id), user)


@router.get("/tolerance-stacks/{sid}")
def get_one(db: DB, user: CurrentUser, sid: int):
    return ts.stack_out(ts.load(db, sid), user)


@router.put("/tolerance-stacks/{sid}")
def update(db: DB, user: Editor, sid: int, body: StackUpdate):
    s = ts.load(db, sid)
    data = body.model_dump(exclude_unset=True)
    if body.items is not None:
        data["items"] = [i.model_dump() for i in body.items]
    ts.update(db, s, user, data)
    db.commit()
    db.expire_all()
    return ts.stack_out(ts.load(db, sid), user)


@router.delete("/tolerance-stacks/{sid}", status_code=204)
def delete(db: DB, user: Editor, sid: int):
    ts.delete(db, ts.load(db, sid), user)
    db.commit()


@router.post("/tolerance-stacks/{sid}/confirm")
def confirm(db: DB, user: Editor, sid: int):
    ts.confirm(db, ts.load(db, sid), user)
    db.commit()
    db.expire_all()
    return ts.stack_out(ts.load(db, sid), user)


@router.post("/tolerance-stacks/{sid}/reopen")
def reopen(db: DB, user: Editor, sid: int):
    ts.reopen(db, ts.load(db, sid), user)
    db.commit()
    db.expire_all()
    return ts.stack_out(ts.load(db, sid), user)


@router.post("/tolerance-stacks/{sid}/copy", status_code=201)
def copy(db: DB, user: Editor, sid: int):
    new = ts.copy(db, ts.load(db, sid), user)
    db.commit()
    db.expire_all()
    return ts.stack_out(ts.load(db, new.id), user)


@router.get("/tolerance-stacks/{sid}/export.xlsx")
def export_report(db: DB, _: CurrentUser, sid: int):
    s = ts.load(db, sid)
    return Response(ts.export_report(s), media_type=XLSX,
                    headers={"Content-Disposition": disposition(f"{s.number}_{s.document.doc_number or ''}_公差分析.xlsx")})


@router.get("/documents/{doc_id}/tolerance-stacks")
def document_stacks(db: DB, user: CurrentUser, doc_id: int):
    d = db.scalar(select(Document).where(Document.id == doc_id).options(selectinload(Document.versions)))
    if not d:
        raise HTTPException(404, "找不到文件")
    return ts.for_document(db, d, user)

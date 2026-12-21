"""試作與首件檢驗紀錄（P37）。"""

from datetime import date
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.common import disposition
from app.deps import DB, CurrentUser, Editor
from app.models import Document
from app.services import inspections as qc

router = APIRouter(prefix="/api", tags=["inspections"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
Kind = Literal["first_article", "prototype", "incoming"]


class ItemIn(BaseModel):
    balloon: str = ""
    characteristic: str = ""
    item_type: Literal["variable", "attribute"] = "variable"
    nominal: float | str | None = None
    upper_tol: float | str | None = None
    lower_tol: float | str | None = None
    unit: str = "mm"
    instrument: str = ""
    gauge_id: int | None = None
    values: list[float | str | None] = []
    note: str = ""


class InspectionIn(BaseModel):
    document_id: int
    version_id: int | None = None
    kind: Kind = "first_article"
    supplier: str = Field("", max_length=200)
    lot_no: str = Field("", max_length=64)
    quantity: int | None = None
    sample_size: int = 1
    inspected_on: date | None = None
    inspector_id: int | None = None
    note: str = ""
    copy_last: bool = False
    items: list[ItemIn] = []
    gauge_override_reason: str = ""


class InspectionUpdate(BaseModel):
    kind: Kind | None = None
    supplier: str | None = Field(None, max_length=200)
    lot_no: str | None = Field(None, max_length=64)
    quantity: int | None = None
    sample_size: int | None = None
    inspected_on: date | None = None
    inspector_id: int | None = None
    note: str | None = None
    items: list[ItemIn] | None = None
    gauge_override_reason: str | None = None


def _list(db, user, q, document_id, project_id, kind, result, supplier, mine):
    return qc.search(db, user, q=q, document_id=document_id, project_id=project_id, kind=kind, result=result,
                     supplier=supplier, mine=mine)


@router.get("/inspections")
def list_inspections(db: DB, user: CurrentUser, q: str = "", document_id: int | None = None, project_id: int | None = None,
                     kind: str = "", result: str = "", supplier: str = "", mine: bool = False):
    rows = _list(db, user, q, document_id, project_id, kind, result, supplier, mine)
    return {"items": [qc.inspection_out(x, user, full=False) for x in rows]}


@router.get("/inspections/export.xlsx")
def export_list(db: DB, user: CurrentUser, q: str = "", document_id: int | None = None, project_id: int | None = None,
                kind: str = "", result: str = "", supplier: str = "", mine: bool = False):
    rows = _list(db, user, q, document_id, project_id, kind, result, supplier, mine)
    return Response(qc.export_list(rows), media_type=XLSX, headers={"Content-Disposition": disposition("檢驗單.xlsx")})


@router.get("/inspections/pending")
def pending(db: DB, _: CurrentUser, project_id: int | None = None):
    return {"items": qc.pending_first_article(db, project_id)}


@router.get("/inspections/suppliers")
def suppliers(db: DB, _: CurrentUser, start: date | None = None, end: date | None = None):
    return qc.supplier_stats(db, start, end)


@router.get("/inspections/template")
def template(db: DB, _: CurrentUser, document_id: int):
    from app.services import control_plans

    cp = control_plans.template_items(db, document_id)
    return {"items": cp or qc.last_items(db, document_id), "from_control_plan": bool(cp)}


@router.post("/inspections", status_code=201)
def create(db: DB, user: Editor, body: InspectionIn):
    data = body.model_dump()
    if data.get("inspector_id") is None:
        data.pop("inspector_id")
    if data.get("inspected_on") is None:
        data.pop("inspected_on")
    x = qc.create(db, user, data)
    db.commit()
    return qc.inspection_out(qc.load(db, x.id), user)


@router.get("/inspections/{iid}")
def get_one(db: DB, user: CurrentUser, iid: int):
    return qc.inspection_out(qc.load(db, iid), user)


@router.put("/inspections/{iid}")
def update(db: DB, user: Editor, iid: int, body: InspectionUpdate):
    x = qc.load(db, iid)
    qc.update(db, x, user, body.model_dump(exclude_unset=True))
    db.commit()
    db.expire_all()
    return qc.inspection_out(qc.load(db, iid), user)


@router.delete("/inspections/{iid}", status_code=204)
def delete(db: DB, user: Editor, iid: int):
    qc.delete(db, qc.load(db, iid), user)
    db.commit()


class CompleteIn(BaseModel):
    result: Literal["pass", "conditional", "fail"]
    disposition: str = ""


@router.post("/inspections/{iid}/complete")
def complete(db: DB, user: Editor, iid: int, body: CompleteIn):
    x = qc.load(db, iid)
    qc.complete(db, x, user, body.result, body.disposition)
    db.commit()
    return qc.inspection_out(qc.load(db, iid), user)


@router.post("/inspections/{iid}/reopen")
def reopen(db: DB, user: Editor, iid: int):
    x = qc.load(db, iid)
    qc.reopen(db, x, user)
    db.commit()
    return qc.inspection_out(qc.load(db, iid), user)


@router.post("/inspections/{iid}/ecr", status_code=201)
def to_ecr(db: DB, user: Editor, iid: int):
    x = qc.load(db, iid)
    ecr = qc.to_ecr(db, x, user)
    db.commit()
    return {"id": ecr.id, "number": ecr.number}


@router.get("/inspections/{iid}/export.xlsx")
def export_report(db: DB, _: CurrentUser, iid: int):
    x = qc.load(db, iid)
    return Response(qc.export_report(x), media_type=XLSX,
                    headers={"Content-Disposition": disposition(f"{x.number}_{x.document.doc_number or ''}_檢驗報告.xlsx")})


@router.get("/documents/{doc_id}/inspections")
def document_inspections(db: DB, user: CurrentUser, doc_id: int):
    d = db.scalar(select(Document).where(Document.id == doc_id).options(selectinload(Document.versions)))
    if not d:
        raise HTTPException(404, "找不到文件")
    return qc.for_document(db, d, user)

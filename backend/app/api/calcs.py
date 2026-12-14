"""設計計算書（P34）。"""

from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.common import disposition
from app.deps import DB, Admin, CurrentUser, Editor
from app.models import Document
from app.services import calcs

router = APIRouter(prefix="/api", tags=["calcs"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _doc(db, doc_id: int) -> Document:
    doc = db.scalar(select(Document).where(Document.id == doc_id).options(selectinload(Document.versions)))
    if not doc:
        raise HTTPException(404, "找不到文件")
    return doc


class SettingsIn(BaseModel):
    enabled: bool = True
    on_submit: Literal["off", "warn", "block"] = "warn"
    notify_on_release: bool = True


@router.get("/calcs/settings")
def get_settings(db: DB, _: Admin):
    return calcs.get_config(db)


@router.put("/calcs/settings")
def put_settings(db: DB, user: Admin, body: SettingsIn):
    cfg = calcs.save_config(db, body.model_dump(), user)
    db.commit()
    return cfg


@router.get("/calcs")
def search(db: DB, user: CurrentUser, q: str = "", kind: str = "", status: str = "", mine: bool = False):
    return {"items": calcs.search(db, user, q=q, kind=kind, status=status, mine=mine), "kinds": calcs.KINDS,
            "config": calcs.get_config(db)}


@router.get("/calcs/export.xlsx")
def export(db: DB, user: CurrentUser, q: str = "", kind: str = "", status: str = "", mine: bool = False):
    rows = calcs.search(db, user, q=q, kind=kind, status=status, mine=mine)
    return Response(calcs.export_excel(rows), media_type=XLSX, headers={"Content-Disposition": disposition("計算書清單.xlsx")})


@router.get("/calcs/precheck")
def precheck(db: DB, _: CurrentUser, document_ids: list[int] = Query(default=[])):
    docs = [_doc(db, i) for i in dict.fromkeys(document_ids)]
    return calcs.precheck(db, docs)


class ResultIn(BaseModel):
    name: str = Field("", max_length=100)
    value: float | None = None
    unit: str = Field("", max_length=20)
    criterion: Literal["", ">=", "<="] = ""
    limit: float | None = None


class SheetIn(BaseModel):
    kind: Literal["strength", "bearing", "motor", "bolt", "spring", "seal", "other"] = "other"
    summary: str = ""
    results: list[ResultIn] = []


@router.get("/documents/{doc_id}/calc-sheet")
def get_sheet(db: DB, _: CurrentUser, doc_id: int):
    doc = _doc(db, doc_id)
    return calcs.sheet_out(doc, calcs.get_sheet(db, doc))


@router.put("/documents/{doc_id}/calc-sheet")
def put_sheet(db: DB, user: Editor, doc_id: int, body: SheetIn):
    doc = _doc(db, doc_id)
    sheet = calcs.save_sheet(db, doc, user, body.model_dump())
    db.commit()
    db.refresh(sheet)
    return calcs.sheet_out(doc, sheet)


@router.get("/documents/{doc_id}/calcs")
def target_calcs(db: DB, _: CurrentUser, doc_id: int):
    doc = _doc(db, doc_id)
    items = calcs.links_for_target(db, doc)
    return {"items": items, "pending": sum(1 for x in items if x["status"] != "valid"), "config": calcs.get_config(db)}


@router.get("/documents/{doc_id}/calc-links")
def calc_links(db: DB, _: CurrentUser, doc_id: int):
    doc = _doc(db, doc_id)
    return calcs.links_for_calc(db, doc)


class LinkIn(BaseModel):
    target_document_id: int
    note: str = ""


@router.post("/documents/{doc_id}/calc-links", status_code=201)
def add_link(db: DB, user: Editor, doc_id: int, body: LinkIn):
    calc = _doc(db, doc_id)
    target = _doc(db, body.target_document_id)
    link = calcs.add_link(db, calc, target, user, body.note)
    db.commit()
    return calcs.link_out(calcs.load_link(db, link.id), calcs.get_sheet(db, calc))


@router.delete("/calc-links/{link_id}", status_code=204)
def remove_link(db: DB, user: Editor, link_id: int):
    calcs.remove_link(db, calcs.load_link(db, link_id), user)
    db.commit()


class ConfirmIn(BaseModel):
    note: str = ""


@router.post("/calc-links/{link_id}/confirm")
def confirm(db: DB, user: Editor, link_id: int, body: ConfirmIn):
    link = calcs.confirm(db, calcs.load_link(db, link_id), user, body.note)
    db.commit()
    link = calcs.load_link(db, link.id)
    return calcs.link_out(link, calcs.get_sheet(db, link.calc_document))

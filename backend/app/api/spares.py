"""機台備品清單（P47）。"""

from datetime import date

from fastapi import APIRouter, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.common import disposition
from app.deps import DB, CurrentUser, Editor
from app.models import Machine
from app.services import i18n
from app.services import spares as sp

router = APIRouter(tags=["spares"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class DefIn(BaseModel):
    document_id: int | None = None
    part_id: int | None = None
    category: str = "wear"
    qty_mode: str = "fixed"
    qty_value: float = 1
    interval_months: int | None = None
    note: str = Field("", max_length=1000)


class DefUpdate(BaseModel):
    category: str | None = None
    qty_mode: str | None = None
    qty_value: float | None = None
    interval_months: int | None = None
    note: str | None = Field(None, max_length=1000)


class BulkIn(BaseModel):
    items: list[DefIn]


class QuoteIn(BaseModel):
    machine_ids: list[int]
    customer: str | None = None
    note: str = ""


class QuoteLineIn(BaseModel):
    id: int | None = None
    number: str | None = None
    name: str | None = None
    unit: str | None = None
    quantity: float
    unit_price: float | None = None
    lead_time_days: int | None = None
    note: str | None = None


class QuoteUpdate(BaseModel):
    customer: str | None = None
    currency: str | None = None
    valid_until: date | None = None
    note: str | None = None
    lines: list[QuoteLineIn] | None = None


class StatusIn(BaseModel):
    status: str
    reason: str = ""


# ---------------------------------------------------------------- 備品定義


def _defs(db, model_id: int) -> list[dict]:
    db.expire_all()
    return [sp.def_out(d) for d in sp.defs(db, model_id)]


@router.get("/api/documents/{doc_id}/spares")
def list_defs(db: DB, _: CurrentUser, doc_id: int):
    sp.load_model(db, doc_id)
    return _defs(db, doc_id)


@router.post("/api/documents/{doc_id}/spares", status_code=201)
def add_def(db: DB, user: Editor, doc_id: int, body: DefIn):
    sp.add_def(db, user, sp.load_model(db, doc_id), body.model_dump())
    db.commit()
    return _defs(db, doc_id)


@router.get("/api/documents/{doc_id}/spares/candidates")
def candidates(db: DB, _: CurrentUser, doc_id: int):
    return sp.candidates(db, sp.load_model(db, doc_id))


@router.post("/api/documents/{doc_id}/spares/bulk")
def bulk(db: DB, user: Editor, doc_id: int, body: BulkIn):
    n = sp.bulk_add(db, user, sp.load_model(db, doc_id), [x.model_dump() for x in body.items])
    db.commit()
    return {"added": n, "items": _defs(db, doc_id)}


@router.put("/api/spares/defs/{def_id}")
def update_def(db: DB, user: Editor, def_id: int, body: DefUpdate):
    d = sp.load_def(db, def_id)
    sp.update_def(db, user, d, body.model_dump(exclude_unset=True))
    db.commit()
    return _defs(db, d.model_document_id)


@router.delete("/api/spares/defs/{def_id}")
def delete_def(db: DB, user: Editor, def_id: int):
    d = sp.load_def(db, def_id)
    model_id = d.model_document_id
    sp.delete_def(db, user, d)
    db.commit()
    return _defs(db, model_id)


@router.get("/api/parts/{part_id}/spare-models")
def spare_models(db: DB, _: CurrentUser, part_id: int):
    return sp.spare_models(db, part_id)


# ---------------------------------------------------------------- 機台備品清單


@router.get("/api/machines/{mid}/spares")
def machine_spares(db: DB, _: CurrentUser, mid: int):
    return sp.machine_spares(db, sp.load_machine(db, mid))


@router.get("/api/machines/{mid}/spares.xlsx")
def machine_spares_xlsx(db: DB, _: CurrentUser, mid: int, lang: str = "", bilingual: bool = False):
    m = sp.load_machine(db, mid)
    lang, bi = i18n.export_lang(lang, bilingual)
    suffix = "" if lang == "zh-TW" else f"_{lang}"
    return Response(sp.export_machine(sp.machine_spares(db, m), db, lang, bi), media_type=XLSX,
                    headers={"Content-Disposition": disposition(f"{m.serial}_備品清單{suffix}.xlsx")})


@router.get("/api/spares/preview")
def preview(db: DB, _: CurrentUser, machine_ids: list[int] = Query(default=[])):
    return sp.preview(db, machine_ids)


# ---------------------------------------------------------------- 報價單


def _quote(db, qid: int) -> dict:
    db.expire_all()
    return sp.quote_out(db, sp.load_quote(db, qid), detail=True)


@router.get("/api/spare-quotes")
def list_quotes(db: DB, _: CurrentUser, status: str | None = None, q: str = "", machine_id: int | None = None):
    return sp.search_quotes(db, status=status, q=q, machine_id=machine_id)


@router.post("/api/spare-quotes", status_code=201)
def create_quote(db: DB, user: Editor, body: QuoteIn):
    qt = sp.create_quote(db, user, body.machine_ids, body.customer, body.note)
    db.commit()
    return _quote(db, qt.id)


@router.get("/api/spare-quotes/{qid}")
def get_quote(db: DB, _: CurrentUser, qid: int):
    return _quote(db, qid)


@router.put("/api/spare-quotes/{qid}")
def update_quote(db: DB, user: Editor, qid: int, body: QuoteUpdate):
    data = body.model_dump(exclude_unset=True)
    if body.lines is not None:
        data["lines"] = [x.model_dump(exclude_unset=True) for x in body.lines]
    sp.update_quote(db, user, sp.load_quote(db, qid), data)
    db.commit()
    return _quote(db, qid)


@router.post("/api/spare-quotes/{qid}/status")
def set_status(db: DB, user: Editor, qid: int, body: StatusIn):
    sp.set_status(db, user, sp.load_quote(db, qid), body.status, body.reason)
    db.commit()
    return _quote(db, qid)


@router.get("/api/spare-quotes/{qid}/export.xlsx")
def export_quote(db: DB, _: CurrentUser, qid: int, lang: str | None = None, bilingual: bool | None = None):
    """lang 沒帶時跟隨報價單第一台機台的出貨文件語言（P84）。"""
    q = sp.load_quote(db, qid)
    if lang is None:
        m = db.get(Machine, q.machine_ids[0]) if q.machine_ids else None
        lang = m.doc_lang if m else "zh-TW"
        bilingual = bool(m and m.doc_bilingual) if bilingual is None else bilingual
    lang, bi = i18n.export_lang(lang, bilingual)
    suffix = "" if lang == "zh-TW" else f"_{lang}"
    return Response(sp.export_quote(db, q, lang, bi), media_type=XLSX,
                    headers={"Content-Disposition": disposition(f"{q.number}_{q.customer or '備品報價'}{suffix}.xlsx")})

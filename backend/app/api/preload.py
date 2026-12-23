"""滾齒凸輪預壓調整紀錄（P99）。"""

from typing import Annotated, Any

from fastapi import APIRouter, File, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

from app.api.common import disposition
from app.deps import DB, CurrentUser, Editor
from app.services import assembly as asm
from app.services import preload as pl
from app.services import service as sv

router = APIRouter(tags=["preload"])
P = "/api/preload"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class SpecIn(BaseModel):
    geometry: dict[str, Any] = {}
    positions: int = 8
    items: dict[str, Any] = {}
    note: str = ""


class RoundIn(BaseModel):
    ecc_angle: float | None = None
    axial_pos: float | None = None
    data: dict[str, Any] = {}
    note: str = ""


class CreateIn(BaseModel):
    note: str = ""


class AcceptIn(BaseModel):
    deviation_note: str = ""


class ReasonIn(BaseModel):
    reason: str = ""


@router.get(P + "/meta")
def meta(_: CurrentUser):
    return {"items": pl.ITEMS, "units": pl.UNITS, "limit_keys": pl.LIMIT_KEYS, "status": pl.STATUS, "kind": pl.KIND, "judge": pl.JUDGE,
            "defaults": pl.defaults(), "min_history": pl.MIN_HISTORY, "min_r2": pl.MIN_R2}


@router.get(P + "/specs/{model_id}")
def get_spec(db: DB, _: CurrentUser, model_id: int):
    m = pl.load_model(db, model_id)
    return pl.spec_out(db, m, pl.get_spec(db, model_id))


@router.get(P + "/specs/{model_id}/defaults")
def spec_defaults(db: DB, _: CurrentUser, model_id: int):
    pl.load_model(db, model_id)
    return pl.defaults()


@router.put(P + "/specs/{model_id}")
def save_spec(db: DB, user: Editor, model_id: int, body: SpecIn):
    m = pl.load_model(db, model_id)
    pl.save_spec(db, user, m, body.model_dump())
    db.commit()
    return pl.spec_out(db, m, pl.get_spec(db, model_id))


@router.get(P + "/specs/{model_id}/calcs")
def spec_calcs(db: DB, _: CurrentUser, model_id: int):
    pl.load_model(db, model_id)
    return {"items": pl.calc_runs(db, model_id)}


@router.post(P + "/specs/{model_id}/from-calc/{run_id}")
def spec_from_calc(db: DB, _: Editor, model_id: int, run_id: int):
    pl.load_model(db, model_id)
    return pl.from_calc(db, run_id)


@router.get(P + "/stats")
def stats(db: DB, _: CurrentUser, model_id: int):
    pl.load_model(db, model_id)
    return pl.stats(db, model_id)


@router.get(P + "/stats.xlsx")
def stats_xlsx(db: DB, _: CurrentUser, model_id: int):
    m = pl.load_model(db, model_id)
    return Response(pl.stats_xlsx(db, model_id), media_type=XLSX, headers={"Content-Disposition": disposition(f"{m.doc_number}_預壓調整統計.xlsx")})


@router.get(P)
def list_records(db: DB, _: CurrentUser, status: str = "", model_id: int | None = None, machine_id: int | None = None, kind: str = ""):
    return {"items": pl.search(db, status, model_id, machine_id, kind)}


@router.get("/api/machines/{mid}/preload")
def machine_records(db: DB, _: CurrentUser, mid: int):
    m = pl.load_machine(db, mid)
    spec = pl.get_spec(db, m.model_document_id) if m.model_document_id else None
    return {"items": pl.search(db, machine_id=mid), "has_spec": spec is not None, "model_document_id": m.model_document_id}


@router.post("/api/machines/{mid}/preload", status_code=201)
def create_record(db: DB, user: Editor, mid: int, body: CreateIn):
    r = pl.create(db, user, pl.load_machine(db, mid), "assembly", note=body.note)
    db.commit()
    return pl.record_out(db, pl.load(db, r.id), user)


@router.post("/api/assembly/records/{rid}/steps/{seq}/preload")
def from_assembly(db: DB, user: Editor, rid: int, seq: int, key: str):
    r = pl.for_assembly(db, user, asm.load_record(db, rid), seq, key)
    db.commit()
    return pl.record_out(db, pl.load(db, r.id), user)


@router.post("/api/service/orders/{oid}/preload")
def from_service(db: DB, user: Editor, oid: int):
    r = pl.for_service(db, user, sv.load(db, oid))
    db.commit()
    return pl.record_out(db, pl.load(db, r.id), user)


@router.get("/api/service/orders/{oid}/preload")
def service_record(db: DB, user: CurrentUser, oid: int):
    o = sv.load(db, oid)
    from sqlalchemy import select

    from app.models import PreloadRecord

    r = db.scalar(select(PreloadRecord).where(PreloadRecord.service_order_id == o.id, PreloadRecord.status != "cancelled"))
    return {"record": pl.brief(r) if r else None, "factory": pl.machine_history(db, o.machine_id)}


@router.get(P + "/{rid}")
def get_record(db: DB, user: CurrentUser, rid: int):
    return pl.record_out(db, pl.load(db, rid), user)


def _fresh(db, user, rid: int) -> dict:
    db.commit()
    db.expire_all()
    return pl.record_out(db, pl.load(db, rid), user)


@router.post(P + "/{rid}/preview")
def preview(db: DB, _: CurrentUser, rid: int, body: RoundIn):
    return pl.compute_round(db, pl.load(db, rid), body.model_dump())


@router.post(P + "/{rid}/rounds", status_code=201)
def add_round(db: DB, user: Editor, rid: int, body: RoundIn):
    pl.save_round(db, user, pl.load(db, rid), body.model_dump())
    return _fresh(db, user, rid)


@router.put(P + "/{rid}/rounds/{seq}")
def edit_round(db: DB, user: Editor, rid: int, seq: int, body: RoundIn):
    pl.save_round(db, user, pl.load(db, rid), body.model_dump(), seq)
    return _fresh(db, user, rid)


@router.post(P + "/{rid}/rounds/{seq}/photo")
def round_photo(db: DB, user: Editor, rid: int, seq: int, file: Annotated[UploadFile, File()]):
    pl.save_photo(db, user, pl.load(db, rid), seq, file.file.read())
    return _fresh(db, user, rid)


@router.post(P + "/{rid}/accept")
def accept(db: DB, user: Editor, rid: int, body: AcceptIn):
    pl.accept(db, user, pl.load(db, rid), body.deviation_note)
    return _fresh(db, user, rid)


@router.post(P + "/{rid}/reopen")
def reopen(db: DB, user: Editor, rid: int, body: ReasonIn):
    pl.reopen(db, user, pl.load(db, rid), body.reason)
    return _fresh(db, user, rid)


@router.post(P + "/{rid}/cancel")
def cancel(db: DB, user: Editor, rid: int, body: ReasonIn):
    pl.cancel(db, user, pl.load(db, rid), body.reason)
    return _fresh(db, user, rid)


@router.get(P + "/{rid}/export.xlsx")
def export(db: DB, _: CurrentUser, rid: int):
    r = pl.load(db, rid)
    name = f"{r.number}_{r.machine.serial}_預壓調整.xlsx"
    return Response(pl.export_xlsx(db, r), media_type=XLSX, headers={"Content-Disposition": disposition(name)})


@router.get(P + "/{rid}/pdf")
def pdf(db: DB, _: CurrentUser, rid: int):
    r = pl.load(db, rid)
    name = f"{r.number}_{r.machine.serial}_預壓調整紀錄.pdf"
    return Response(pl.report_pdf(db, r), media_type="application/pdf", headers={"Content-Disposition": disposition(name, inline=True)})

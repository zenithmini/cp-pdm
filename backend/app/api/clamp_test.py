"""夾緊與剎車扭矩測試紀錄（P100）。"""

from typing import Annotated, Any

from fastapi import APIRouter, File, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select

from app.api.common import disposition
from app.deps import DB, CurrentUser, Editor
from app.models import ClampTest
from app.services import assembly as asm
from app.services import clamp_test as ct
from app.services import service as sv

router = APIRouter(tags=["clamp"])
P = "/api/clamp"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class SpecIn(BaseModel):
    clampers: list[dict[str, Any]] = []
    note: str = ""


class ItemIn(BaseModel):
    data: dict[str, Any] = {}
    note: str = ""


class PreviewIn(BaseModel):
    key: str
    data: dict[str, Any] = {}


class CreateIn(BaseModel):
    note: str = ""


class AcceptIn(BaseModel):
    deviation_note: str = ""


class ReasonIn(BaseModel):
    reason: str = ""


@router.get(P + "/meta")
def meta(_: CurrentUser):
    return {"items": ct.ITEMS, "limit_keys": ct.LIMIT_KEYS, "types": ct.TYPES, "status": ct.STATUS, "kind": ct.KIND, "judge": ct.JUDGE,
            "defaults": ct.defaults(), "default_clamper": ct.default_clamper()}


@router.get(P + "/specs/{model_id}")
def get_spec(db: DB, _: CurrentUser, model_id: int):
    m = ct.load_model(db, model_id)
    return ct.spec_out(m, ct.get_spec(db, model_id))


@router.get(P + "/specs/{model_id}/defaults")
def spec_defaults(db: DB, _: CurrentUser, model_id: int):
    ct.load_model(db, model_id)
    return ct.defaults()


@router.put(P + "/specs/{model_id}")
def save_spec(db: DB, user: Editor, model_id: int, body: SpecIn):
    m = ct.load_model(db, model_id)
    ct.save_spec(db, user, m, body.model_dump())
    db.commit()
    return ct.spec_out(m, ct.get_spec(db, model_id))


@router.get(P + "/specs/{model_id}/calcs")
def spec_calcs(db: DB, _: CurrentUser, model_id: int):
    ct.load_model(db, model_id)
    return {"items": ct.calc_runs(db, model_id)}


@router.post(P + "/specs/{model_id}/from-calc/{run_id}")
def spec_from_calc(db: DB, _: Editor, model_id: int, run_id: int):
    ct.load_model(db, model_id)
    return ct.from_calc(db, run_id)


@router.get(P + "/stats")
def stats(db: DB, _: CurrentUser, model_id: int):
    ct.load_model(db, model_id)
    return ct.stats(db, model_id)


@router.get(P + "/stats.xlsx")
def stats_xlsx(db: DB, _: CurrentUser, model_id: int):
    m = ct.load_model(db, model_id)
    return Response(ct.stats_xlsx(db, model_id), media_type=XLSX,
                    headers={"Content-Disposition": disposition(f"{m.doc_number}_夾緊測試統計.xlsx")})


@router.get(P)
def list_tests(db: DB, _: CurrentUser, status: str = "", model_id: int | None = None, machine_id: int | None = None, kind: str = ""):
    return {"items": ct.search(db, status, model_id, machine_id, kind)}


@router.get("/api/machines/{mid}/clamp")
def machine_tests(db: DB, _: CurrentUser, mid: int):
    m = ct.load_machine(db, mid)
    spec = ct.get_spec(db, m.model_document_id) if m.model_document_id else None
    return {"items": ct.search(db, machine_id=mid), "has_spec": spec is not None, "model_document_id": m.model_document_id}


@router.post("/api/machines/{mid}/clamp", status_code=201)
def create_test(db: DB, user: Editor, mid: int, body: CreateIn):
    t = ct.create(db, user, ct.load_machine(db, mid), "ship", note=body.note)
    db.commit()
    return ct.test_out(db, ct.load(db, t.id), user)


@router.post("/api/assembly/records/{rid}/steps/{seq}/clamp")
def from_assembly(db: DB, user: Editor, rid: int, seq: int, key: str):
    t = ct.for_assembly(db, user, asm.load_record(db, rid), seq, key)
    db.commit()
    return ct.test_out(db, ct.load(db, t.id), user)


@router.post("/api/service/orders/{oid}/clamp")
def from_service(db: DB, user: Editor, oid: int):
    t = ct.for_service(db, user, sv.load(db, oid))
    db.commit()
    return ct.test_out(db, ct.load(db, t.id), user)


@router.get("/api/service/orders/{oid}/clamp")
def service_test(db: DB, _: CurrentUser, oid: int):
    o = sv.load(db, oid)
    t = db.scalar(select(ClampTest).where(ClampTest.service_order_id == o.id, ClampTest.status != "cancelled"))
    return {"test": ct.brief(t) if t else None, "factory": ct.machine_history(db, o.machine_id)}


@router.get(P + "/{tid}")
def get_test(db: DB, user: CurrentUser, tid: int):
    return ct.test_out(db, ct.load(db, tid), user)


def _fresh(db, user, tid: int) -> dict:
    db.commit()
    db.expire_all()
    return ct.test_out(db, ct.load(db, tid), user)


@router.post(P + "/{tid}/preview")
def preview(db: DB, _: CurrentUser, tid: int, body: PreviewIn):
    return ct.compute(ct.load(db, tid), body.key, body.data)


@router.put(P + "/{tid}/items/{key}")
def save_item(db: DB, user: Editor, tid: int, key: str, body: ItemIn):
    ct.save_item(db, user, ct.load(db, tid), key, body.model_dump())
    return _fresh(db, user, tid)


@router.post(P + "/{tid}/items/{key}/photo")
def item_photo(db: DB, user: Editor, tid: int, key: str, file: Annotated[UploadFile, File()]):
    ct.save_photo(db, user, ct.load(db, tid), key, file.file.read())
    return _fresh(db, user, tid)


@router.post(P + "/{tid}/accept")
def accept(db: DB, user: Editor, tid: int, body: AcceptIn):
    ct.accept(db, user, ct.load(db, tid), body.deviation_note)
    return _fresh(db, user, tid)


@router.post(P + "/{tid}/reopen")
def reopen(db: DB, user: Editor, tid: int, body: ReasonIn):
    ct.reopen(db, user, ct.load(db, tid), body.reason)
    return _fresh(db, user, tid)


@router.post(P + "/{tid}/cancel")
def cancel(db: DB, user: Editor, tid: int, body: ReasonIn):
    ct.cancel(db, user, ct.load(db, tid), body.reason)
    return _fresh(db, user, tid)


@router.get(P + "/{tid}/export.xlsx")
def export(db: DB, _: CurrentUser, tid: int):
    t = ct.load(db, tid)
    name = f"{t.number}_{t.machine.serial}_夾緊測試.xlsx"
    return Response(ct.export_xlsx(db, t), media_type=XLSX, headers={"Content-Disposition": disposition(name)})


@router.get(P + "/{tid}/pdf")
def pdf(db: DB, _: CurrentUser, tid: int):
    t = ct.load(db, tid)
    name = f"{t.number}_{t.machine.serial}_夾緊與剎車測試報告.pdf"
    return Response(ct.report_pdf(db, t), media_type="application/pdf", headers={"Content-Disposition": disposition(name, inline=True)})

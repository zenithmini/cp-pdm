"""潤滑與油品管理（P101）。"""

from typing import Annotated, Any

from fastapi import APIRouter, File, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select

from app.api.common import disposition
from app.deps import DB, CurrentUser, Editor
from app.models import LubeRecord
from app.services import assembly as asm
from app.services import lubrication as lb
from app.services import service as sv

router = APIRouter(tags=["lube"])
P = "/api/lube"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class OilIn(BaseModel):
    code: str = ""
    name: str = ""
    category: str = "oil"
    vg: Any = None
    nlgi: str = ""
    base: str = "mineral"
    nu40: Any = None
    nu100: Any = None
    maker: str = ""
    model: str = ""
    alternates: list[Any] = []
    active: bool = True
    note: str = ""


class SpecIn(BaseModel):
    points: list[dict[str, Any]] = []
    hours_per_day: Any = 16
    note: str = ""


class ItemIn(BaseModel):
    action: str = ""
    oil_id: Any = None
    lot: str = ""
    qty: Any = None
    data: dict[str, Any] = {}
    note: str = ""


class PreviewIn(ItemIn):
    key: str


class CreateIn(BaseModel):
    kind: str = "ship"
    note: str = ""
    run_hours: Any = None
    done_on: str = ""


class HeaderIn(BaseModel):
    run_hours: Any = None
    done_on: str = ""
    note: str = ""


class AcceptIn(BaseModel):
    deviation_note: str = ""


class ReasonIn(BaseModel):
    reason: str = ""


@router.get(P + "/meta")
def meta(db: DB, _: CurrentUser):
    return {"kind": lb.KIND, "status": lb.STATUS, "judge": lb.JUDGE, "categories": lb.CATEGORIES, "bases": lb.BASES, "nlgi": lb.NLGI,
            "parts": lb.PARTS, "methods": lb.METHODS, "units": lb.UNITS, "actions": lb.ACTIONS, "checks": lb.CHECKS, "colors": lb.COLORS,
            "levels": lb.LEVELS, "metal": lb.METAL, "due_state": lb.DUE_STATE, "default_point": lb.default_point()}


@router.get(P + "/oils")
def list_oils(db: DB, _: CurrentUser, active: bool = False):
    return {"items": lb.oils(db, active)}


@router.post(P + "/oils", status_code=201)
def create_oil(db: DB, user: Editor, body: OilIn):
    o = lb.save_oil(db, user, body.model_dump())
    db.commit()
    return lb.oil_out(o)


@router.put(P + "/oils/{oid}")
def update_oil(db: DB, user: Editor, oid: int, body: OilIn):
    o = lb.save_oil(db, user, body.model_dump(), oid)
    db.commit()
    return lb.oil_out(o)


@router.get(P + "/calcs")
def calcs(db: DB, _: CurrentUser):
    return {"items": lb.calc_runs(db)}


@router.get(P + "/specs/{model_id}")
def get_spec(db: DB, _: CurrentUser, model_id: int):
    m = lb.load_model(db, model_id)
    return lb.spec_out(db, m, lb.get_spec(db, model_id))


@router.get(P + "/specs/{model_id}/defaults")
def spec_defaults(db: DB, _: CurrentUser, model_id: int):
    lb.load_model(db, model_id)
    return lb.defaults(db)


@router.put(P + "/specs/{model_id}")
def save_spec(db: DB, user: Editor, model_id: int, body: SpecIn):
    m = lb.load_model(db, model_id)
    lb.save_spec(db, user, m, body.model_dump())
    db.commit()
    return lb.spec_out(db, m, lb.get_spec(db, model_id))


@router.get(P + "/due")
def due(db: DB, _: CurrentUser, state: str = ""):
    return {"items": lb.due_all(db, state=state)}


@router.get(P + "/due.xlsx")
def due_xlsx(db: DB, _: CurrentUser):
    return Response(lb.due_xlsx(db), media_type=XLSX, headers={"Content-Disposition": disposition("換油到期清單.xlsx")})


@router.get(P + "/stats")
def stats(db: DB, _: CurrentUser, model_id: int):
    lb.load_model(db, model_id)
    return lb.stats(db, model_id)


@router.get(P + "/stats.xlsx")
def stats_xlsx(db: DB, _: CurrentUser, model_id: int):
    m = lb.load_model(db, model_id)
    return Response(lb.stats_xlsx(db, model_id), media_type=XLSX,
                    headers={"Content-Disposition": disposition(f"{m.doc_number}_潤滑統計.xlsx")})


@router.get(P)
def list_records(db: DB, _: CurrentUser, status: str = "", model_id: int | None = None, machine_id: int | None = None, kind: str = ""):
    return {"items": lb.search(db, status, model_id, machine_id, kind)}


@router.get("/api/machines/{mid}/lube")
def machine_lube(db: DB, _: CurrentUser, mid: int):
    return lb.machine_view(db, lb.load_machine(db, mid))


@router.post("/api/machines/{mid}/lube", status_code=201)
def create_record(db: DB, user: Editor, mid: int, body: CreateIn):
    if body.kind not in ("ship", "change"):
        lb.fail(422, "機台頁只能建立出貨加注或換油紀錄")
    r = lb.create(db, user, lb.load_machine(db, mid), body.kind, note=body.note, run_hours=body.run_hours, done_on=body.done_on)
    db.commit()
    return lb.view(db, lb.load(db, r.id), user)


@router.get("/api/machines/{mid}/lube/chart.pdf")
def chart_pdf(db: DB, _: CurrentUser, mid: int):
    m = lb.load_machine(db, mid)
    return Response(lb.chart_pdf(db, m), media_type="application/pdf",
                    headers={"Content-Disposition": disposition(f"{m.serial}_潤滑保養表.pdf", inline=True)})


@router.post("/api/machines/{mid}/lube/maintenance-order", status_code=201)
def maintenance_order(db: DB, user: Editor, mid: int):
    o = lb.maintenance_order(db, user, lb.load_machine(db, mid))
    db.commit()
    return {"id": o.id, "number": o.number}


@router.post("/api/assembly/records/{rid}/steps/{seq}/lube")
def from_assembly(db: DB, user: Editor, rid: int, seq: int, key: str):
    r = lb.for_assembly(db, user, asm.load_record(db, rid), seq, key)
    db.commit()
    return lb.view(db, lb.load(db, r.id), user)


@router.post("/api/service/orders/{oid}/lube")
def from_service(db: DB, user: Editor, oid: int):
    r = lb.for_service(db, user, sv.load(db, oid))
    db.commit()
    return lb.view(db, lb.load(db, r.id), user)


@router.get("/api/service/orders/{oid}/lube")
def service_record(db: DB, _: CurrentUser, oid: int):
    o = sv.load(db, oid)
    r = db.scalar(select(LubeRecord).where(LubeRecord.service_order_id == o.id, LubeRecord.status != "cancelled"))
    m = o.machine
    return {"record": lb.brief(r) if r else None, "due": lb.due(db, m) if m.model_document_id else []}


@router.get(P + "/{rid}")
def get_record(db: DB, user: CurrentUser, rid: int):
    return lb.view(db, lb.load(db, rid), user)


def _fresh(db, user, rid: int) -> dict:
    db.commit()
    db.expire_all()
    return lb.view(db, lb.load(db, rid), user)


@router.put(P + "/{rid}")
def save_header(db: DB, user: Editor, rid: int, body: HeaderIn):
    lb.save_header(db, user, lb.load(db, rid), body.model_dump(exclude_unset=True))
    return _fresh(db, user, rid)


@router.post(P + "/{rid}/preview")
def preview(db: DB, _: CurrentUser, rid: int, body: PreviewIn):
    return lb.compute(db, lb.load(db, rid), body.key, body.model_dump())


@router.put(P + "/{rid}/items/{key}")
def save_item(db: DB, user: Editor, rid: int, key: str, body: ItemIn):
    lb.save_item(db, user, lb.load(db, rid), key, body.model_dump())
    return _fresh(db, user, rid)


@router.post(P + "/{rid}/items/{key}/photo")
def item_photo(db: DB, user: Editor, rid: int, key: str, file: Annotated[UploadFile, File()]):
    lb.save_photo(db, user, lb.load(db, rid), key, file.file.read())
    return _fresh(db, user, rid)


@router.post(P + "/{rid}/accept")
def accept(db: DB, user: Editor, rid: int, body: AcceptIn):
    lb.accept(db, user, lb.load(db, rid), body.deviation_note)
    return _fresh(db, user, rid)


@router.post(P + "/{rid}/reopen")
def reopen(db: DB, user: Editor, rid: int, body: ReasonIn):
    lb.reopen(db, user, lb.load(db, rid), body.reason)
    return _fresh(db, user, rid)


@router.post(P + "/{rid}/cancel")
def cancel(db: DB, user: Editor, rid: int, body: ReasonIn):
    lb.cancel(db, user, lb.load(db, rid), body.reason)
    return _fresh(db, user, rid)


@router.get(P + "/{rid}/export.xlsx")
def export(db: DB, _: CurrentUser, rid: int):
    r = lb.load(db, rid)
    return Response(lb.export_xlsx(db, r), media_type=XLSX,
                    headers={"Content-Disposition": disposition(f"{r.number}_{r.machine.serial}_潤滑紀錄.xlsx")})


@router.get(P + "/{rid}/pdf")
def pdf(db: DB, _: CurrentUser, rid: int):
    r = lb.load(db, rid)
    return Response(lb.report_pdf(db, r), media_type="application/pdf",
                    headers={"Content-Disposition": disposition(f"{r.number}_{r.machine.serial}_潤滑紀錄.pdf", inline=True)})

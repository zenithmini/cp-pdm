"""機種計算包與規格表（P65）。"""

from fastapi import APIRouter
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.common import disposition
from app.deps import DB, CurrentUser, Editor
from app.models import Document
from app.services import calc_packs as cp
from app.services.versioning import VersioningError

router = APIRouter(prefix="/api", tags=["calc-packs"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class AxisIn(BaseModel):
    axis_type: str = "c"
    name: str = ""
    sort: int | None = None


class PackIn(BaseModel):
    model_document_id: int | None = None
    project_id: int | None = None
    title: str = Field("", max_length=200)
    variant: str = Field("", max_length=100)
    note: str = ""
    axes: list[AxisIn] = []


class RunAdd(BaseModel):
    run_id: int


class ReleaseIn(BaseModel):
    note: str = ""


class OrderIn(BaseModel):
    ids: list[int]


class ToCalcIn(BaseModel):
    calc_document_id: int | None = None
    doc_number: str | None = None
    title: str = ""
    force_new: bool = False


def _out(db, pid):
    return cp.pack_out(db, cp.load(db, pid))


@router.get("/calc-packs")
def list_packs(db: DB, _: CurrentUser, model_document_id: int | None = None, project_id: int | None = None, q: str = ""):
    return {"items": cp.search(db, model_document_id=model_document_id, project_id=project_id, q=q),
            "axis_types": [{"value": k, "label": v} for k, v in cp.AXIS_TYPES.items()]}


@router.post("/calc-packs")
def create_pack(db: DB, user: Editor, body: PackIn):
    p = cp.create(db, user, {**body.model_dump(), "axes": [a.model_dump() for a in body.axes]})
    db.commit()
    return _out(db, p.id)


@router.get("/calc-packs/{pid}")
def get_pack(db: DB, _: CurrentUser, pid: int):
    return _out(db, pid)


@router.put("/calc-packs/{pid}")
def update_pack(db: DB, user: Editor, pid: int, body: dict):
    cp.update(db, user, cp.load(db, pid), body)
    db.commit()
    return _out(db, pid)


@router.delete("/calc-packs/{pid}")
def delete_pack(db: DB, user: Editor, pid: int):
    cp.delete(db, user, cp.load(db, pid))
    db.commit()
    return {"ok": True}


@router.post("/calc-packs/{pid}/axes")
def add_axis(db: DB, user: Editor, pid: int, body: AxisIn):
    cp.add_axis(db, user, cp.load(db, pid), body.model_dump())
    db.commit()
    return _out(db, pid)


@router.put("/calc-packs/axes/{aid}")
def update_axis(db: DB, user: Editor, aid: int, body: dict):
    a = cp.load_axis(db, aid)
    cp.update_axis(db, user, a, body)
    db.commit()
    return _out(db, a.pack_id)


@router.delete("/calc-packs/axes/{aid}")
def delete_axis(db: DB, user: Editor, aid: int):
    a = cp.load_axis(db, aid)
    pid = a.pack_id
    cp.delete_axis(db, user, a)
    db.commit()
    return _out(db, pid)


@router.post("/calc-packs/axes/{aid}/runs")
def add_run(db: DB, user: Editor, aid: int, body: RunAdd):
    a = cp.load_axis(db, aid)
    res = cp.add_run(db, user, a, body.run_id)
    db.commit()
    return {**_out(db, a.pack_id), **res}


@router.delete("/calc-packs/axes/{aid}/runs/{run_id}")
def remove_run(db: DB, user: Editor, aid: int, run_id: int):
    a = cp.load_axis(db, aid)
    cp.remove_run(db, user, a, run_id)
    db.commit()
    return _out(db, a.pack_id)


@router.post("/calc-packs/{pid}/specs")
def add_spec(db: DB, user: Editor, pid: int, body: dict):
    cp.add_spec(db, user, cp.load(db, pid), body)
    db.commit()
    return _out(db, pid)


@router.put("/calc-packs/specs/{sid}")
def update_spec(db: DB, user: Editor, sid: int, body: dict):
    s = cp.load_spec(db, sid)
    cp.update_spec(db, user, s, body)
    db.commit()
    return _out(db, s.pack_id)


@router.delete("/calc-packs/specs/{sid}")
def delete_spec(db: DB, user: Editor, sid: int):
    s = cp.load_spec(db, sid)
    pid = s.pack_id
    cp.delete_spec(db, user, s)
    db.commit()
    return _out(db, pid)


@router.put("/calc-packs/{pid}/spec-order")
def reorder(db: DB, user: Editor, pid: int, body: OrderIn):
    cp.reorder_specs(db, user, cp.load(db, pid), body.ids)
    db.commit()
    return _out(db, pid)


@router.post("/calc-packs/{pid}/release")
def release(db: DB, user: Editor, pid: int, body: ReleaseIn):
    cp.release(db, user, cp.load(db, pid), body.note)
    db.commit()
    return _out(db, pid)


@router.get("/calc-packs/{pid}/releases/{rev}")
def get_release(db: DB, _: CurrentUser, pid: int, rev: int):
    return cp.release_out(cp.load(db, pid), rev)


@router.get("/calc-packs/{pid}/diff")
def get_diff(db: DB, _: CurrentUser, pid: int):
    return _out(db, pid)["diff"]


@router.get("/calc-packs/{pid}/spec.xlsx")
def spec_xlsx(db: DB, _: CurrentUser, pid: int, audience: str = "customer", rev: int | None = None):
    p = cp.load(db, pid)
    if audience not in ("customer", "internal"):
        raise VersioningError(422, "audience 只能是 customer 或 internal")
    name = f"{p.number}-規格表{'-內部' if audience == 'internal' else ''}{f'-rev{rev}' if rev else ''}.xlsx"
    return Response(cp.export_xlsx(db, p, audience, rev), media_type=XLSX, headers={"Content-Disposition": disposition(name)})


@router.get("/calc-packs/{pid}/spec.pdf")
def spec_pdf(db: DB, _: CurrentUser, pid: int, rev: int | None = None):
    p = cp.load(db, pid)
    name = f"{p.number}-規格表{f'-rev{rev}' if rev else ''}.pdf"
    return Response(cp.export_pdf(db, p, rev), media_type="application/pdf", headers={"Content-Disposition": disposition(name)})


@router.post("/calc-packs/{pid}/to-calc")
def to_calc(db: DB, user: Editor, pid: int, body: ToCalcIn):
    p = cp.load(db, pid)
    calc = cp.to_calc(db, user, p, body.calc_document_id, {"doc_number": body.doc_number, "title": body.title, "force_new": body.force_new})
    db.commit()
    return {"calc_document": {"id": calc.id, "full_number": calc.full_number, "title": calc.title}, "pack": _out(db, pid)}


@router.get("/documents/{doc_id}/calc-packs")
def for_document(db: DB, _: CurrentUser, doc_id: int):
    if db.get(Document, doc_id) is None:
        raise VersioningError(404, "找不到文件")
    return {"items": cp.search(db, model_document_id=doc_id)}

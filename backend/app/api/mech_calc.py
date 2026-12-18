"""機構計算工具箱（P54）。"""

from fastapi import APIRouter
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.common import disposition
from app.deps import DB, Admin, CurrentUser, Editor
from app.models import Document, PurchasedPart
from app.services import mech_calc
from app.services.versioning import VersioningError

router = APIRouter(prefix="/api", tags=["mech-calc"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class ComputeIn(BaseModel):
    inputs: dict = {}


class RunIn(BaseModel):
    tool: str | None = None
    title: str = Field("", max_length=200)
    inputs: dict = {}
    note: str = ""
    document_id: int | None = None
    part_id: int | None = None
    source_fields: list[str] = []
    source_links: dict = {}


class ToCalcIn(BaseModel):
    calc_document_id: int | None = None
    doc_number: str | None = None
    title: str = ""


def _get(db, model, oid, msg):
    if oid is None:
        return None
    obj = db.get(model, oid)
    if obj is None:
        raise VersioningError(404, msg)
    return obj


@router.get("/mech-calc/tools")
def tools(db: DB, _: CurrentUser):
    return mech_calc.tools_out(db)


@router.post("/mech-calc/{tool}/compute")
def compute(db: DB, _: CurrentUser, tool: str, body: ComputeIn):
    return mech_calc.compute(db, tool, body.inputs)


@router.get("/mech-calc/oring-suggest")
def oring_suggest(_: CurrentUser, size: str, usage: str = "piston", backups: int = 0):
    return mech_calc.oring_suggest(size, usage, backups)


@router.get("/mech-calc/source")
def source(db: DB, _: CurrentUser, tool: str, document_id: int | None = None, part_id: int | None = None, run_id: int | None = None):
    if tool not in mech_calc.TOOLS:
        raise VersioningError(404, "沒有這個計算工具")
    doc = _get(db, Document, document_id, "找不到文件")
    part = _get(db, PurchasedPart, part_id, "找不到外購件")
    out = {**mech_calc.source_values(db, tool, doc, part), "links": {}}
    if run_id is not None:
        r = mech_calc.source_from_run(db, tool, mech_calc.load(db, run_id))
        out = {"values": {**out["values"], **r["values"]}, "fields": {**out["fields"], **r["fields"]}, "links": r["links"]}
    return out


@router.get("/mech-calc/link-sources")
def link_sources(db: DB, _: CurrentUser, tool: str):
    """這個工具可以從哪些計算紀錄帶入（同案帶入）。"""
    return {"items": mech_calc.link_candidates(db, tool)}


@router.get("/mech-calc/material/{code}")
def material(db: DB, _: CurrentUser, code: str):
    return mech_calc.material_values(db, code)


@router.get("/mech-calc/settings")
def get_settings(db: DB, _: CurrentUser):
    return mech_calc.get_config(db)


@router.put("/mech-calc/settings")
def put_settings(db: DB, user: Admin, body: dict):
    cfg = mech_calc.save_config(db, user, body)
    db.commit()
    return cfg


@router.get("/mech-calc/runs")
def runs(db: DB, _: CurrentUser, tool: str = "", document_id: int | None = None, ng: bool = False, stale: bool = False, q: str = ""):
    return {"items": mech_calc.search(db, tool=tool, document_id=document_id, ng=ng, stale=stale, q=q)}


@router.get("/mech-calc/runs.xlsx")
def runs_xlsx(db: DB, _: CurrentUser, tool: str = "", ng: bool = False, stale: bool = False, q: str = ""):
    rows = mech_calc.search(db, tool=tool, ng=ng, stale=stale, q=q)
    return Response(mech_calc.export_list(rows), media_type=XLSX, headers={"Content-Disposition": disposition("機構計算紀錄.xlsx")})


@router.post("/mech-calc/runs")
def create_run(db: DB, user: Editor, body: RunIn):
    run = mech_calc.save_run(db, user, body.model_dump())
    db.commit()
    return mech_calc.run_out(db, mech_calc.load(db, run.id))


@router.get("/mech-calc/runs/{rid}")
def get_run(db: DB, _: CurrentUser, rid: int):
    return mech_calc.run_out(db, mech_calc.load(db, rid))


@router.put("/mech-calc/runs/{rid}")
def update_run(db: DB, user: Editor, rid: int, body: RunIn):
    run = mech_calc.load(db, rid)
    mech_calc.save_run(db, user, {**body.model_dump(), "tool": run.tool}, run)
    db.commit()
    return mech_calc.run_out(db, mech_calc.load(db, rid))


@router.delete("/mech-calc/runs/{rid}")
def delete_run(db: DB, user: Editor, rid: int):
    mech_calc.delete_run(db, user, mech_calc.load(db, rid))
    db.commit()
    return {"ok": True}


@router.post("/mech-calc/runs/{rid}/copy")
def copy_run(db: DB, user: Editor, rid: int):
    run = mech_calc.copy_run(db, user, mech_calc.load(db, rid))
    db.commit()
    return mech_calc.run_out(db, mech_calc.load(db, run.id))


@router.post("/mech-calc/runs/{rid}/recheck")
def recheck(db: DB, user: Editor, rid: int):
    run = mech_calc.load(db, rid)
    diff = mech_calc.recheck(db, user, run)
    db.commit()
    return {"run": mech_calc.run_out(db, mech_calc.load(db, rid)), "diff": diff}


@router.post("/mech-calc/runs/{rid}/to-calc")
def to_calc(db: DB, user: Editor, rid: int, body: ToCalcIn):
    run = mech_calc.load(db, rid)
    calc = mech_calc.to_calc(db, user, run, body.calc_document_id, {"doc_number": body.doc_number, "title": body.title})
    db.commit()
    return {"calc_document": {"id": calc.id, "full_number": calc.full_number, "title": calc.title},
            "run": mech_calc.run_out(db, mech_calc.load(db, rid))}


@router.get("/mech-calc/runs/{rid}/export.xlsx")
def export_run(db: DB, _: CurrentUser, rid: int):
    run = mech_calc.load(db, rid)
    return Response(mech_calc.export_run(run), media_type=XLSX, headers={"Content-Disposition": disposition(f"{run.number}.xlsx")})


@router.get("/mech-calc/runs/{rid}/cam.{fmt}")
def export_cam(db: DB, _: CurrentUser, rid: int, fmt: str):
    run = mech_calc.load(db, rid)
    data, mt = mech_calc.cam_export(db, run.tool, run.inputs or {}, fmt)
    return Response(data, media_type=mt, headers={"Content-Disposition": disposition(f"{run.number}-cam.{fmt}")})


@router.post("/mech-calc/{tool}/cam-export")
def preview_cam(db: DB, _: CurrentUser, tool: str, body: ComputeIn, fmt: str = "csv"):
    data, mt = mech_calc.cam_export(db, tool, body.inputs, fmt)
    return Response(data, media_type=mt, headers={"Content-Disposition": disposition(f"{tool}.{fmt}")})


@router.get("/documents/{doc_id}/mech-calc")
def for_document(db: DB, _: CurrentUser, doc_id: int):
    doc = _get(db, Document, doc_id, "找不到文件")
    return {"items": mech_calc.for_document(db, doc)}

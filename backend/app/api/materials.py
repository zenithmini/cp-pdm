"""材料主檔、熱處理與表面處理（P33），以及 BOM 重量成本彙總。"""

from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.common import disposition
from app.api.documents import _load
from app.deps import DB, CurrentUser, Editor
from app.models import Material, ProcessOption
from app.services import bom, bom_rollup, materials

router = APIRouter(prefix="/api", tags=["materials"])
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class MaterialIn(BaseModel):
    code: str = Field("", max_length=40)
    name: str = Field("", max_length=100)
    category: str = Field("", max_length=40)
    density: float | None = None
    standard: str = Field("", max_length=100)
    price_per_kg: float | None = None
    note: str = ""
    is_active: bool | None = None
    yield_strength: float | None = None
    tensile_strength: float | None = None
    elastic_modulus: float | None = None
    shear_modulus: float | None = None


class OptionIn(BaseModel):
    kind: Literal["heat", "surface"] = "surface"
    name: str = Field("", max_length=100)
    price_per_kg: float | None = None
    note: str = ""
    is_active: bool | None = None


def _material(db, mid: int) -> Material:
    m = db.get(Material, mid)
    if not m:
        raise HTTPException(404, "找不到材料")
    return m


def _option(db, oid: int) -> ProcessOption:
    o = db.get(ProcessOption, oid)
    if not o:
        raise HTTPException(404, "找不到這個處理項目")
    return o


@router.get("/materials")
def list_materials(db: DB, _: CurrentUser):
    return {"items": materials.list_materials(db), "categories": materials.CATEGORIES}


@router.get("/materials/export.xlsx")
def export_materials(db: DB, _: CurrentUser):
    return Response(materials.export_excel(db), media_type=XLSX, headers={"Content-Disposition": disposition("材料與處理.xlsx")})


@router.post("/materials", status_code=201)
def create_material(db: DB, user: Editor, body: MaterialIn):
    m = materials.save_material(db, user, body.model_dump())
    db.commit()
    return materials.material_out(m)


@router.put("/materials/{mid}")
def update_material(db: DB, user: Editor, mid: int, body: MaterialIn):
    m = materials.save_material(db, user, body.model_dump(exclude_unset=True), _material(db, mid))
    db.commit()
    return materials.material_out(m)


@router.delete("/materials/{mid}")
def delete_material(db: DB, user: Editor, mid: int):
    result = materials.delete_material(db, user, _material(db, mid))
    db.commit()
    return {"result": result}


@router.get("/process-options")
def list_options(db: DB, _: CurrentUser, kind: str | None = None):
    return materials.list_options(db, kind)


@router.post("/process-options", status_code=201)
def create_option(db: DB, user: Editor, body: OptionIn):
    o = materials.save_option(db, user, body.model_dump())
    db.commit()
    return materials.option_out(o)


@router.put("/process-options/{oid}")
def update_option(db: DB, user: Editor, oid: int, body: OptionIn):
    o = materials.save_option(db, user, body.model_dump(), _option(db, oid))
    db.commit()
    return materials.option_out(o)


@router.delete("/process-options/{oid}")
def delete_option(db: DB, user: Editor, oid: int):
    result = materials.delete_option(db, user, _option(db, oid))
    db.commit()
    return {"result": result}


@router.get("/documents/{doc_id}/bom/rollup")
def bom_rollup_get(db: DB, _: CurrentUser, doc_id: int, version_id: int | None = None):
    doc = _load(db, doc_id)
    return bom_rollup.rollup(db, doc, bom.bom_version(doc, version_id))


@router.get("/documents/{doc_id}/bom/rollup.xlsx")
def bom_rollup_export(db: DB, _: CurrentUser, doc_id: int, version_id: int | None = None):
    doc = _load(db, doc_id)
    data = bom_rollup.rollup(db, doc, bom.bom_version(doc, version_id))
    return Response(bom_rollup.export_excel(data), media_type=XLSX,
                    headers={"Content-Disposition": disposition(f"{data['number']}_重量成本.xlsx")})

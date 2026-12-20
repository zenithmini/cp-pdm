"""相似零件搜尋（P49）：零件族與參數、參數範圍搜尋、3D 外形搜尋。"""

import json
from typing import Annotated

from fastapi import APIRouter, File, Form, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.common import disposition
from app.config import get_settings
from app.deps import DB, Admin, CurrentUser, Editor
from app.models import Item
from app.services import audit
from app.services import items as items_svc
from app.services import part_search as ps
from app.services.versioning import VersioningError

router = APIRouter(prefix="/api", tags=["part-search"])
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class FamilyIn(BaseModel):
    code: str = Field(max_length=32)
    name: str = Field(max_length=100)
    description: str = Field("", max_length=2000)
    keywords: str = Field("", max_length=255)
    fields: list[dict] = []


class FamilyUpdate(BaseModel):
    code: str | None = Field(None, max_length=32)
    name: str | None = Field(None, max_length=100)
    description: str | None = Field(None, max_length=2000)
    keywords: str | None = Field(None, max_length=255)
    fields: list[dict] | None = None
    active: bool | None = None
    seq: int | None = None


class ParamsIn(BaseModel):
    family_id: int | None = None
    params: dict = Field(default_factory=dict)


class BulkRow(BaseModel):
    item_id: int
    family_id: int | None = None
    params: dict = Field(default_factory=dict)


class BulkIn(BaseModel):
    rows: list[BulkRow] = Field(max_length=500)


class GeometryFilters(BaseModel):
    size_min: float | None = Field(None, ge=0)
    size_max: float | None = Field(None, ge=0)
    material: str = Field("", max_length=100)
    family_id: int | None = None
    released_only: bool = False
    include_restricted: bool = True
    limit: int = Field(30, ge=1, le=100)


class GeometryIn(GeometryFilters):
    doc_id: int | None = None
    signature: dict | None = None


def _item(db, item_id: int) -> Item:
    i = db.get(Item, item_id)
    if not i:
        raise VersioningError(404, "找不到料號")
    return i


# ---------------------------------------------------------------- 零件族


@router.get("/item-families")
def list_families(db: DB, _: CurrentUser, active_only: bool = False):
    return ps.families(db, active_only) if active_only else ps.overview(db)


@router.post("/item-families", status_code=201)
def create_family(db: DB, user: Admin, body: FamilyIn):
    f = ps.add_family(db, user, body.model_dump())
    db.commit()
    return ps.family_out(f)


@router.put("/item-families/{fid}")
def update_family(db: DB, user: Admin, fid: int, body: FamilyUpdate):
    f = ps.update_family(db, user, ps.load_family(db, fid), body.model_dump(exclude_unset=True))
    db.commit()
    return next(x for x in ps.families(db) if x["id"] == f.id)


@router.delete("/item-families/{fid}", status_code=204)
def delete_family(db: DB, user: Admin, fid: int):
    ps.delete_family(db, user, ps.load_family(db, fid))
    db.commit()


@router.get("/item-families/unclassified")
def unclassified(db: DB, _: Editor):
    out = ps.unclassified(db)
    db.commit()  # 可能剛算好 STL 外形特徵
    return out


@router.post("/item-families/bulk-apply")
def bulk_apply(db: DB, user: Editor, body: BulkIn):
    out = ps.bulk_apply(db, user, [r.model_dump() for r in body.rows])
    db.commit()
    return out


# ---------------------------------------------------------------- 料號參數


@router.put("/items/{item_id}/params")
def set_params(db: DB, user: Editor, item_id: int, body: ParamsIn):
    item = _item(db, item_id)
    ps.set_params(db, user, item, body.family_id, body.params)
    db.commit()
    return items_svc.item_out(db, item)


@router.get("/items/{item_id}/params/suggest")
def suggest_params(db: DB, _: CurrentUser, item_id: int):
    out = ps.suggest(db, _item(db, item_id))
    db.commit()  # 可能剛算好 STL 外形特徵
    return out


# ---------------------------------------------------------------- 參數搜尋


def _params_search(db, family: int, r: list[str], s: list[str], material: str, surface: str, q: str, restricted: bool):
    ranges, selects = ps.parse_range_args(r, s)
    return ps.search_params(db, family, ranges, selects, material, surface, q, restricted)


@router.get("/part-search/params")
def search_params(db: DB, _: CurrentUser, family: int, r: Annotated[list[str], Query()] = [],  # noqa: B006
                  s: Annotated[list[str], Query()] = [], material: str = "", surface: str = "", q: str = "",  # noqa: B006
                  restricted: bool = True):
    return _params_search(db, family, r, s, material, surface, q, restricted)


@router.get("/part-search/params.xlsx")
def export_params(db: DB, user: CurrentUser, family: int, r: Annotated[list[str], Query()] = [],  # noqa: B006
                  s: Annotated[list[str], Query()] = [], material: str = "", surface: str = "", q: str = "",  # noqa: B006
                  restricted: bool = True):
    result = _params_search(db, family, r, s, material, surface, q, restricted)
    audit.log(db, user, "report_export", "item_family", family, kind="part_search_params")
    db.commit()
    return Response(ps.export_params(result), media_type=XLSX,
                    headers={"Content-Disposition": disposition(f"參數搜尋-{result['family']['name']}.xlsx")})


# ---------------------------------------------------------------- 3D 搜尋


def _geometry(db, body: GeometryIn) -> dict:
    exclude = None
    if body.doc_id:
        doc, sig = ps.doc_signature(db, body.doc_id)
        exclude = doc.id
    elif body.signature:
        sig = body.signature
    else:
        raise VersioningError(422, "請選一個 3D 模型或上傳 3D 檔")
    f = body.model_dump(include=set(GeometryFilters.model_fields))
    return ps.search_geometry(db, sig, exclude_doc_id=exclude, **f)


@router.post("/part-search/geometry")
def search_geometry(db: DB, _: CurrentUser, body: GeometryIn):
    return _geometry(db, body)


@router.post("/part-search/geometry.xlsx")
def export_geometry(db: DB, user: CurrentUser, body: GeometryIn):
    result = _geometry(db, body)
    audit.log(db, user, "report_export", "document", body.doc_id, kind="part_search_geometry")
    db.commit()
    return Response(ps.export_geometry(result), media_type=XLSX, headers={"Content-Disposition": disposition("3D 相似件.xlsx")})


@router.post("/part-search/geometry-file")
async def search_geometry_file(db: DB, _: CurrentUser, file: UploadFile = File(...), filters: str = Form("{}")):
    """上傳 STL：伺服器即時計算外形特徵，檔案不儲存。"""
    if not (file.filename or "").lower().endswith(".stl"):
        raise VersioningError(422, "伺服器只計算 STL；STEP 與 glTF 由瀏覽器計算")
    data = await file.read(ps.MAX_STL_UPLOAD + 1)
    sig = ps.signature_from_stl(data)
    try:
        f = GeometryFilters.model_validate(json.loads(filters or "{}"))
    except ValueError:
        raise VersioningError(422, "篩選條件格式錯誤") from None
    return ps.search_geometry(db, sig, **f.model_dump())


@router.get("/part-search/coverage")
def coverage(db: DB, _: CurrentUser):
    return ps.coverage(db)


@router.post("/part-search/backfill")
def backfill(db: DB, user: Admin):
    """補算所有還沒有外形特徵的 STL（背景工作）。"""
    from app.tasks import schedule_geometry_backfill

    audit.log(db, user, "geometry_backfill", "document", None)
    db.commit()
    queued = get_settings().task_mode != "inline"
    schedule_geometry_backfill()
    return {"queued": queued, **ps.coverage(db)}

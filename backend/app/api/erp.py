"""ERP 通用 API：API 金鑰管理（管理員），以及用 X-API-Key 查詢已發行 BOM 與料號資料（唯讀）。"""

from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.bom import ErpKey
from app.deps import DB, Admin
from app.models import ApiKey
from app.services import audit, bom
from app.services.versioning import VersioningError, revision_in_number, split_number

router = APIRouter(tags=["erp"])


class ApiKeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    scopes: list[Literal["erp", "cad_worker"]] = Field(default_factory=lambda: ["erp"], min_length=1)


def _key_out(k: ApiKey) -> dict:
    return {
        "id": k.id,
        "name": k.name,
        "prefix": k.prefix,
        "is_active": k.is_active,
        "scopes": k.scopes or [],
        "created_by": k.created_by.display_name if k.created_by else "",
        "created_at": k.created_at,
        "last_used_at": k.last_used_at,
    }


@router.get("/api/api-keys")
def list_keys(db: DB, _: Admin):
    return [_key_out(k) for k in db.scalars(select(ApiKey).options(selectinload(ApiKey.created_by)).order_by(ApiKey.id)).all()]


@router.post("/api/api-keys", status_code=201)
def create_key(db: DB, user: Admin, body: ApiKeyIn):
    from app.services import erp

    row, key = erp.create_key(db, body.name.strip(), user, sorted(set(body.scopes)))
    audit.log(db, user, "api_key_create", "api_key", row.id, name=row.name, prefix=row.prefix, scopes=row.scopes)
    db.commit()
    return {**_key_out(row), "key": key}


@router.delete("/api/api-keys/{key_id}")
def revoke_key(db: DB, user: Admin, key_id: int):
    row = db.get(ApiKey, key_id)
    if not row:
        raise HTTPException(404, "找不到 API 金鑰")
    row.is_active = False
    audit.log(db, user, "api_key_revoke", "api_key", row.id, name=row.name, prefix=row.prefix)
    db.commit()
    return _key_out(row)


# ---------------------------------------------------------------- ERP 查詢


def _find_released(db, number: str):
    """用完整圖號找文件與該版次（必須已發行）。只給圖號主體時取最新發行版。"""
    number = number.strip()
    for t in bom.DOC_TYPE_PRIORITY:
        doc = bom.find_by_number(db, number, t)
        if not doc:
            continue
        revision = None
        if revision_in_number(t) and doc.doc_number != number:
            try:
                _, revision = split_number(number, t)
            except VersioningError:
                revision = None
        released = [v for v in doc.versions if v.released_at and (revision is None or v.revision == revision)]
        if not released:
            continue
        return doc, released[-1]
    return None, None


@router.get("/api/erp/bom/{number}")
def erp_bom(
    db: DB,
    key: ErpKey,
    number: str,
    levels: Annotated[int, Query(ge=0, le=50)] = 1,
):
    """查已發行的 BOM。number 可以是完整圖號（指定版次）或圖號主體（最新發行版）；levels=0 展開到底。"""
    doc, version = _find_released(db, number)
    db.commit()  # 記錄金鑰使用時間
    if not doc:
        raise HTTPException(404, f"找不到已發行的 {number}")
    tree = bom.expand(db, doc, version, levels, released_only=True)
    return {
        "number": tree["number"],
        "base_number": doc.doc_number,
        "title": doc.title,
        "doc_type": doc.doc_type.value,
        "revision": version.revision,
        "released_at": version.released_at,
        "lines": bom.erp_lines(tree),
    }


def _item_fields(db, number: str) -> dict | None:
    """料號主檔（P19）欄位；還沒有料號時是 None。"""
    from app.models import Item

    item = db.scalar(select(Item).where(Item.number == number))
    if not item:
        return None
    return {k: getattr(item, k) for k in ("name", "spec", "material", "unit", "category", "weight")} | {
        "status": item.status.value,
        "revision": item.released_revision or None,
    }


@router.get("/api/erp/items/{number}")
def erp_item(db: DB, key: ErpKey, number: str):
    """料號基本資料：文件（圖號）或外購件。"""
    db.commit()
    doc = bom.find_document(db, number.strip())
    if doc:
        rel = doc.latest_released_version
        return {
            "kind": "document",
            "number": doc.full_number,
            "base_number": doc.doc_number,
            "title": doc.title,
            "doc_type": doc.doc_type.value,
            "state": doc.state.value,
            "released_revision": rel.revision if rel else None,
            "released_number": (doc.doc_number + rel.revision if doc.revision_in_number else doc.doc_number) if rel else None,
            "released_at": rel.released_at if rel else None,
            "attributes": doc.attributes,
            "item": _item_fields(db, doc.doc_number),
        }
    part = bom.find_part(db, number.strip())
    if part:
        return {
            "kind": "part",
            "number": part.part_number,
            "title": part.name,
            "manufacturer": part.manufacturer,
            "model_no": part.model_no,
            "status": part.status.value,
            "vendor": part.vendor.name if part.vendor else "",
            "vendor_code": part.vendor.code if part.vendor else "",
            "unit_price": part.unit_price,
            "currency": part.currency,
            "lead_time_days": part.lead_time_days,
            "specs": part.specs,
            "unit": part.unit or "PCS",
        }
    raise HTTPException(404, f"找不到料號 {number}")


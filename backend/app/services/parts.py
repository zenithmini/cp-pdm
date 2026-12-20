"""外購件：規格驗證與規格搜尋。"""

import re

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.models import PartClass, PartDocument, PartStatus, PurchasedPart
from app.services.versioning import VersioningError

FIELD_TYPES = {"number", "text", "select"}
KEY_RE = re.compile(r"^[A-Za-z0-9_]+$")


def validate_spec_fields(fields: list[dict]) -> list[dict]:
    """檢查分類的規格欄位定義。"""
    seen = set()
    out = []
    for f in fields:
        key = str(f.get("key", "")).strip()
        if not KEY_RE.match(key):
            raise VersioningError(422, f"欄位代號「{key}」只能用英文、數字與底線")
        if key in seen:
            raise VersioningError(422, f"欄位代號「{key}」重複")
        seen.add(key)
        ftype = f.get("type", "text")
        if ftype not in FIELD_TYPES:
            raise VersioningError(422, f"欄位「{key}」的型別必須是 number、text 或 select")
        options = [str(o).strip() for o in f.get("options") or [] if str(o).strip()]
        if ftype == "select" and not options:
            raise VersioningError(422, f"選項欄位「{key}」至少要有一個選項")
        out.append(
            {
                "key": key,
                "label": str(f.get("label") or key).strip(),
                "type": ftype,
                "unit": str(f.get("unit") or "").strip(),
                "options": options if ftype == "select" else [],
                "required": bool(f.get("required")),
            }
        )
    return out


def validate_specs(part_class: PartClass | None, specs: dict) -> dict:
    """依分類的欄位定義驗證規格值；數字欄位轉成 float，空值移除。"""
    specs = {k: v for k, v in (specs or {}).items() if v not in (None, "")}
    if part_class is None:
        if specs:
            raise VersioningError(422, "請先選擇分類才能填寫規格")
        return {}
    fields = {f["key"]: f for f in part_class.spec_fields}
    out = {}
    for key, value in specs.items():
        f = fields.get(key)
        if not f:
            raise VersioningError(422, f"分類「{part_class.name}」沒有規格欄位「{key}」")
        if f["type"] == "number":
            try:
                out[key] = float(value)
            except (TypeError, ValueError):
                raise VersioningError(422, f"「{f['label']}」必須是數字")
        elif f["type"] == "select":
            if str(value) not in f["options"]:
                raise VersioningError(422, f"「{f['label']}」必須是：{'、'.join(f['options'])}")
            out[key] = str(value)
        else:
            out[key] = str(value).strip()
    return out


def validate_part_number(db: Session, part_number: str, exclude_id: int | None = None) -> str:
    part_number = part_number.strip()
    if not part_number:
        raise VersioningError(422, "請填寫料號")
    pattern = get_settings().part_number_pattern
    if pattern and not re.fullmatch(pattern, part_number):
        raise VersioningError(422, f"料號 {part_number} 不符合編碼規則")
    stmt = select(PurchasedPart.id).where(PurchasedPart.part_number == part_number)
    if exclude_id:
        stmt = stmt.where(PurchasedPart.id != exclude_id)
    if db.scalar(stmt):
        raise VersioningError(409, f"料號 {part_number} 已存在")
    from app.models import Item

    if db.scalar(select(Item.id).where(Item.number == part_number)):
        raise VersioningError(409, f"料號 {part_number} 已經是自製件料號")
    return part_number


def _spec_match(value, cond) -> bool:
    """cond：數字 {"min": 20, "max": 30}；文字或選項直接給值（文字為包含比對）。"""
    if isinstance(cond, dict):
        if value is None:
            return False
        try:
            v = float(value)
        except (TypeError, ValueError):
            return False
        lo, hi = cond.get("min"), cond.get("max")
        return (lo is None or v >= float(lo)) and (hi is None or v <= float(hi))
    if cond in (None, ""):
        return True
    return value is not None and str(cond).lower() in str(value).lower()


def part_query():
    return select(PurchasedPart).options(
        selectinload(PurchasedPart.part_class),
        selectinload(PurchasedPart.vendor),
        selectinload(PurchasedPart.created_by),
        selectinload(PurchasedPart.doc_links).selectinload(PartDocument.document),
    )


def search_parts(
    db: Session,
    *,
    q: str | None = None,
    part_class_id: int | None = None,
    vendor_id: int | None = None,
    status: PartStatus | None = None,
    spec: dict | None = None,
    preference: str | None = None,
    lifecycle: str | None = None,
    offset: int = 0,
    limit: int = 50,
) -> tuple[int, list[PurchasedPart]]:
    """一般條件在 SQL 篩選；規格條件在 Python 篩選（外購件數量在數千筆內，避免各資料庫 JSON 語法差異）。"""
    stmt = part_query()
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                PurchasedPart.part_number.ilike(like),
                PurchasedPart.name.ilike(like),
                PurchasedPart.manufacturer.ilike(like),
                PurchasedPart.model_no.ilike(like),
            )
        )
    if part_class_id:
        stmt = stmt.where(PurchasedPart.part_class_id == part_class_id)
    if vendor_id:
        stmt = stmt.where(PurchasedPart.vendor_id == vendor_id)
    if status:
        stmt = stmt.where(PurchasedPart.status == status)
    if preference:
        stmt = stmt.where(PurchasedPart.preference == preference)
    if lifecycle:
        stmt = stmt.where(PurchasedPart.lifecycle == lifecycle)
    stmt = stmt.order_by(PurchasedPart.part_number, PurchasedPart.id)
    if spec:
        parts = db.scalars(stmt).all()
        parts = [p for p in parts if all(_spec_match((p.specs or {}).get(k), c) for k, c in spec.items())]
        return len(parts), list(parts[offset : offset + limit])
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    return total, list(db.scalars(stmt.offset(offset).limit(limit)).all())

"""材料主檔與熱處理、表面處理清單（P33）。

料號的材質欄仍是文字（送 ERP 用），文字對到材料代號時自動連結 material_id，
重量換算與估價才查得到密度與每公斤單價。
"""

import io

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Item, Material, ProcessOption, User
from app.services import audit
from app.services.versioning import VersioningError

STRENGTH_FIELDS = {"yield_strength": "降伏強度", "tensile_strength": "抗拉強度", "elastic_modulus": "楊氏係數", "shear_modulus": "剛性係數"}
CATEGORIES = ["碳鋼", "合金鋼", "不鏽鋼", "鋁合金", "銅合金", "鑄鐵", "塑膠", "其他"]
KINDS = {"heat": "熱處理", "surface": "表面處理"}
ITEM_FIELD = {"heat": "heat_treatment", "surface": "surface_treatment"}


def fail(status: int, msg: str):
    raise VersioningError(status, msg)


def norm(text: str | None) -> str:
    return (text or "").replace(" ", "").replace("　", "").upper()


# ---------------------------------------------------------------- 材料


def find_material(db: Session, text: str | None) -> Material | None:
    """材質文字（不分大小寫、忽略空白）對到材料代號。"""
    key = norm(text)
    if not key:
        return None
    return next((m for m in db.scalars(select(Material)).all() if norm(m.code) == key), None)


def _usage(db: Session) -> dict[int, int]:
    rows = db.execute(select(Item.material_id, func.count()).where(Item.material_id.is_not(None)).group_by(Item.material_id)).all()
    return {mid: n for mid, n in rows}


def material_out(m: Material, used: int = 0) -> dict:
    return {
        "id": m.id,
        "code": m.code,
        "name": m.name,
        "category": m.category,
        "density": m.density,
        "standard": m.standard,
        "price_per_kg": m.price_per_kg,
        "yield_strength": m.yield_strength,
        "tensile_strength": m.tensile_strength,
        "elastic_modulus": m.elastic_modulus,
        "shear_modulus": m.shear_modulus,
        "note": m.note,
        "is_active": m.is_active,
        "used": used,
        "updated_at": m.updated_at,
    }


def list_materials(db: Session) -> list[dict]:
    used = _usage(db)
    rows = db.scalars(select(Material).order_by(Material.is_active.desc(), Material.category, Material.code)).all()
    return [material_out(m, used.get(m.id, 0)) for m in rows]


def _number(v, label: str, positive: bool = False) -> float | None:
    if v in (None, ""):
        return None
    try:
        n = float(v)
    except (TypeError, ValueError):
        fail(422, f"{label}要填數字")
    if n < 0 or (positive and n == 0):
        fail(422, f"{label}要大於 0" if positive else f"{label}不能是負數")
    return n


def save_material(db: Session, user: User, data: dict, m: Material | None = None) -> Material:
    code = " ".join((data.get("code") or "").split())
    if not code:
        fail(422, "請填寫材料代號")
    density = _number(data.get("density"), "密度", positive=True)
    if density is None:
        fail(422, "請填寫密度（g/cm³）")
    dup = find_material(db, code)
    if dup and (m is None or dup.id != m.id):
        fail(409, f"材料代號 {dup.code} 已存在")
    created = m is None
    if created:
        m = Material(code=code)
        db.add(m)
    elif norm(m.code) != norm(code) and _usage(db).get(m.id):
        fail(409, "已有料號使用這個材料，不能改代號；請新增一筆再停用舊的")
    m.code = code[:40]
    m.name = (data.get("name") or "").strip()[:100]
    m.category = (data.get("category") or "").strip()[:40]
    m.density = density
    m.standard = (data.get("standard") or "").strip()[:100]
    m.price_per_kg = _number(data.get("price_per_kg"), "每公斤單價")
    m.note = (data.get("note") or "").strip()
    # P54 強度資料：有送才改（舊的呼叫沒帶這些欄位時保留原值）
    for key, label in STRENGTH_FIELDS.items():
        if key in data:
            setattr(m, key, _number(data[key], label, positive=True))
    if data.get("is_active") is not None:
        m.is_active = bool(data["is_active"])
    db.flush()
    if created:
        # 既有料號材質文字剛好是這個代號的，順便連結
        for it in db.scalars(select(Item).where(Item.material_id.is_(None), Item.material != "")).all():
            if norm(it.material) == norm(code):
                it.material_id, it.material = m.id, m.code
    audit.log(db, user, "material_create" if created else "material_update", "material", m.id, code=m.code)
    return m


def delete_material(db: Session, user: User, m: Material) -> str:
    if _usage(db).get(m.id):
        m.is_active = False
        audit.log(db, user, "material_update", "material", m.id, code=m.code, is_active=False)
        return "deactivated"
    audit.log(db, user, "material_delete", "material", m.id, code=m.code)
    db.delete(m)
    return "deleted"


def weight_from_volume(volume_cm3: float, density: float) -> float:
    """體積（cm³）× 密度（g/cm³）÷ 1000 = kg，取到小數 3 位。"""
    return round(volume_cm3 * density / 1000, 3)


# ---------------------------------------------------------------- 熱處理、表面處理


def option_out(o: ProcessOption, used: int = 0) -> dict:
    return {"id": o.id, "kind": o.kind, "name": o.name, "price_per_kg": o.price_per_kg, "note": o.note,
            "is_active": o.is_active, "sort": o.sort, "used": used}


def _option_usage(db: Session, o: ProcessOption) -> int:
    col = getattr(Item, ITEM_FIELD[o.kind])
    return db.scalar(select(func.count()).select_from(Item).where(col == o.name)) or 0


def list_options(db: Session, kind: str | None = None) -> list[dict]:
    stmt = select(ProcessOption).order_by(ProcessOption.kind, ProcessOption.is_active.desc(), ProcessOption.sort, ProcessOption.id)
    if kind:
        stmt = stmt.where(ProcessOption.kind == kind)
    return [option_out(o, _option_usage(db, o)) for o in db.scalars(stmt).all()]


def save_option(db: Session, user: User, data: dict, o: ProcessOption | None = None) -> ProcessOption:
    kind = o.kind if o else data.get("kind")
    if kind not in KINDS:
        fail(422, "種類只能是熱處理或表面處理")
    name = " ".join((data.get("name") or "").split())[:100]
    if not name:
        fail(422, "請填寫名稱")
    dup = db.scalar(select(ProcessOption).where(ProcessOption.kind == kind, ProcessOption.name == name))
    if dup and (o is None or dup.id != o.id):
        fail(409, f"{KINDS[kind]}「{name}」已存在")
    created = o is None
    if created:
        sort = (db.scalar(select(func.max(ProcessOption.sort)).where(ProcessOption.kind == kind)) or 0) + 1
        o = ProcessOption(kind=kind, sort=sort)
        db.add(o)
    elif o.name != name and _option_usage(db, o):
        # 改名時把料號上的文字一起改掉，估價才對得上
        col = ITEM_FIELD[kind]
        for it in db.scalars(select(Item).where(getattr(Item, col) == o.name)).all():
            setattr(it, col, name)
    o.name = name
    o.price_per_kg = _number(data.get("price_per_kg"), "每公斤單價")
    o.note = (data.get("note") or "").strip()
    if data.get("is_active") is not None:
        o.is_active = bool(data["is_active"])
    db.flush()
    audit.log(db, user, "process_option_create" if created else "process_option_update", "process_option", o.id, kind=kind, name=name)
    return o


def delete_option(db: Session, user: User, o: ProcessOption) -> str:
    if _option_usage(db, o):
        o.is_active = False
        audit.log(db, user, "process_option_update", "process_option", o.id, kind=o.kind, name=o.name, is_active=False)
        return "deactivated"
    audit.log(db, user, "process_option_delete", "process_option", o.id, kind=o.kind, name=o.name)
    db.delete(o)
    return "deleted"


def option_prices(db: Session) -> dict[tuple[str, str], float | None]:
    return {(o.kind, o.name): o.price_per_kg for o in db.scalars(select(ProcessOption)).all()}


# ---------------------------------------------------------------- 估價


def item_cost(item: Item, prices: dict[tuple[str, str], float | None]) -> tuple[float | None, str | None, str]:
    """自製件單價：手填優先；否則 重量 ×（材料＋熱處理＋表面處理每公斤單價）。回傳（單價, 來源, 說明）。"""
    if item.unit_cost is not None:
        return item.unit_cost, "manual", ""
    m = item.material_ref
    if item.weight is None:
        return None, None, "料號未填重量，也沒有手填單價"
    if not m or m.price_per_kg is None:
        return None, None, "材料沒有每公斤單價，也沒有手填單價" if m else "材質不在材料主檔，也沒有手填單價"
    per_kg = m.price_per_kg
    notes = []
    for kind, name in (("heat", item.heat_treatment), ("surface", item.surface_treatment)):
        if not name:
            continue
        p = prices.get((kind, name))
        if p is None:
            notes.append(f"{name}沒有單價，未計入")
        else:
            per_kg += p
    return round(item.weight * per_kg, 2), "estimate", "；".join(notes)


def export_excel(db: Session) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "材料"
    ws.append(["代號", "名稱", "分類", "密度(g/cm³)", "標準", "每公斤單價", "料號數", "狀態", "備註",
               "降伏強度(MPa)", "抗拉強度(MPa)", "楊氏係數(GPa)", "剛性係數(GPa)"])
    for m in list_materials(db):
        ws.append([m["code"], m["name"], m["category"], m["density"], m["standard"], m["price_per_kg"], m["used"],
                   "使用中" if m["is_active"] else "停用", m["note"], m["yield_strength"], m["tensile_strength"], m["elastic_modulus"],
                   m["shear_modulus"]])
    ws2 = wb.create_sheet("熱處理與表面處理")
    ws2.append(["種類", "名稱", "每公斤單價", "料號數", "狀態", "備註"])
    for o in list_options(db):
        ws2.append([KINDS[o["kind"]], o["name"], o["price_per_kg"], o["used"], "使用中" if o["is_active"] else "停用", o["note"]])
    for sheet in (ws, ws2):
        for c in sheet[1]:
            c.font = Font(bold=True)
        sheet.column_dimensions["A"].width = 14
        sheet.column_dimensions["B"].width = 22
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

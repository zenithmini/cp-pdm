"""料號主檔（P19）：自製件料號就是圖號主體（Document.doc_number）。

生命週期：建立時是草稿（不送 ERP）→ 同編號的圖面或 3D 第一次發行時自動啟用並送出 item.upsert
→ 之後每次發行、修改主檔欄位都再送一次 → 停用送 item.inactivated。
"""

import io
from dataclasses import dataclass, field
from typing import BinaryIO

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.models import DocType, Document, ErpOutbox, Item, ItemStatus, PartStatus, PurchasedPart, User, utcnow
from app.services import audit, erp, pdf_brand, reuse
from app.services.deliverables import _norm, _text
from app.services.versioning import VersioningError, revision_key, split_number

FIELDS = ("name", "spec", "material", "unit", "category", "weight", "note", "heat_treatment", "surface_treatment", "unit_cost")
SYNC_FIELDS = ("name", "spec", "material", "unit", "category", "weight", "heat_treatment", "surface_treatment")  # 改了要通知 ERP
NUMBER_FIELDS = ("weight", "unit_cost")
STATUS_LABEL = {"draft": "草稿", "active": "使用中", "inactive": "停用"}
ERP_LABEL = {
    "none": "未送出",
    "pending": "待送",
    "skipped": "待 ERP 拉取",
    "sent": "已送出",
    "failed": "失敗",
    "acked": "ERP 已確認",
    "ack_error": "ERP 回報錯誤",
}


# ---------------------------------------------------------------- 查詢


def documents_for(db: Session, number: str) -> list[Document]:
    """同編號、版次綁在編號上的文件（3D 與 2D）。"""
    docs = db.scalars(select(Document).where(Document.doc_number == number, Document.revision_in_number.is_(True)).order_by(Document.id)).all()
    return sorted(docs, key=lambda d: d.doc_type.value != "model_3d")


def resolve_number(db: Session, number: str) -> tuple[str, list[Document]]:
    """輸入圖號主體或完整圖號，回傳（圖號主體, 文件）。"""
    number = (number or "").strip()
    docs = documents_for(db, number)
    if not docs and number:
        for t in sorted(get_settings().revision_in_number_set):
            try:
                base, _ = split_number(number, DocType(t))
            except (VersioningError, ValueError):
                continue
            if base != number and (found := documents_for(db, base)):
                return base, found
    return number, docs


def latest_events(db: Session, entity_type: str, ids: list[int] | None = None) -> dict[int, ErpOutbox]:
    sub = select(func.max(ErpOutbox.id)).where(ErpOutbox.entity_type == entity_type)
    if ids is not None:
        if not ids:
            return {}
        sub = sub.where(ErpOutbox.entity_id.in_(ids))
    rows = db.scalars(select(ErpOutbox).where(ErpOutbox.id.in_(sub.group_by(ErpOutbox.entity_id)))).all()
    return {r.entity_id: r for r in rows}


def erp_state(row: ErpOutbox | None) -> dict:
    if row is None:
        return {"status": "none", "label": ERP_LABEL["none"], "event_id": None, "at": None, "error": ""}
    if row.acked_at:
        st = "acked" if row.ack_status == "ok" else "ack_error"
        return {"status": st, "label": ERP_LABEL[st], "event_id": row.id, "at": row.acked_at, "error": row.ack_message}
    at = row.sent_at if row.push_status == "sent" else row.created_at
    return {"status": row.push_status, "label": ERP_LABEL[row.push_status], "event_id": row.id, "at": at, "error": row.last_error}


def documents_for_many(db: Session, numbers: list[str]) -> dict[str, list[Document]]:
    """documents_for 的批次版（清單用），版次一併載入。"""
    out: dict[str, list[Document]] = {n: [] for n in numbers}
    if not numbers:
        return out
    docs = db.scalars(select(Document).options(selectinload(Document.versions))
                      .where(Document.doc_number.in_(numbers), Document.revision_in_number.is_(True)).order_by(Document.id)).all()
    for d in docs:
        out.setdefault(d.doc_number, []).append(d)
    return {n: sorted(v, key=lambda d: d.doc_type.value != "model_3d") for n, v in out.items()}


def item_out(db: Session, item: Item, event: ErpOutbox | None = None, with_event: bool = True,
             docs: list[Document] | None = None) -> dict:
    docs = documents_for(db, item.number) if docs is None else docs
    if with_event and event is None:
        event = latest_events(db, "item", [item.id]).get(item.id)
    return {
        "id": item.id,
        "number": item.number,
        **{k: getattr(item, k) for k in FIELDS},
        "material_ref": {"id": m.id, "code": m.code, "density": m.density, "price_per_kg": m.price_per_kg, "is_active": m.is_active}
        if (m := item.material_ref) else None,
        "status": item.status.value,
        "released_revision": item.released_revision,
        "activated_at": item.activated_at,
        "created_by": {"id": item.created_by.id, "display_name": item.created_by.display_name} if item.created_by else None,
        "created_at": item.created_at,
        "updated_at": item.updated_at,
        "documents": [
            {
                "id": d.id,
                "number": d.full_number,
                "doc_type": d.doc_type.value,
                "state": d.state.value,
                "revision": d.revision,
                "released_revision": d.latest_released_version.revision if d.latest_released_version else None,
            }
            for d in docs
        ],
        "erp": erp_state(event),
        **reuse.preference_out(db, item),
        **_params_out(item),
    }


def _params_out(item: Item) -> dict:
    from app.services.part_search import item_params_out

    return item_params_out(item)


def search(db: Session, q: str = "", status: str | None = None, erp_status: str | None = None, offset: int = 0, limit: int = 50,
           preference: str | None = None, family_id: int | None = None):
    stmt = select(Item).order_by(Item.number)
    if family_id == 0:
        stmt = stmt.where(Item.family_id.is_(None))
    elif family_id:
        stmt = stmt.where(Item.family_id == family_id)
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(Item.number.ilike(like) | Item.name.ilike(like) | Item.spec.ilike(like) | Item.material.ilike(like))
    if status:
        stmt = stmt.where(Item.status == ItemStatus(status))
    if preference:
        stmt = stmt.where(Item.preference == preference)
    stmt = stmt.options(selectinload(Item.created_by), selectinload(Item.material_ref), selectinload(Item.family))
    if erp_status:
        # ERP 狀態要看最新事件，只能先取全部再篩
        items = db.scalars(stmt).all()
        events = latest_events(db, "item", None) if items else {}
        items = [i for i in items if erp_state(events.get(i.id))["status"] == erp_status]
        total, page = len(items), items[offset : offset + limit]
    else:
        total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
        page = db.scalars(stmt.offset(offset).limit(limit)).all()
        events = latest_events(db, "item", [i.id for i in page])
    usage = reuse.usage_for(db, {i.number for i in page}) if page else {}
    docs = documents_for_many(db, [i.number for i in page])
    return total, [{**item_out(db, i, events.get(i.id), with_event=False, docs=docs.get(i.number, [])),
                    **usage.get(reuse.item_key(i), reuse.EMPTY_USAGE)} for i in page]


def categories(db: Session) -> list[str]:
    return [c for c in db.scalars(select(Item.category).distinct().order_by(Item.category)).all() if c]


# ---------------------------------------------------------------- 建立與修改


def check_number(db: Session, number: str, exclude_id: int | None = None) -> None:
    if not number:
        raise VersioningError(422, "請填寫料號（圖號主體）")
    stmt = select(Item.id).where(Item.number == number)
    if exclude_id:
        stmt = stmt.where(Item.id != exclude_id)
    if db.scalar(stmt):
        raise VersioningError(409, f"料號 {number} 已存在")
    if db.scalar(select(PurchasedPart.id).where(PurchasedPart.part_number == number)):
        raise VersioningError(409, f"料號 {number} 已經是外購件料號")


def duplicates_part(db: Session, number: str) -> bool:
    return bool(db.scalar(select(PurchasedPart.id).where(PurchasedPart.part_number == number)))


def suggest(doc: Document) -> dict:
    attrs = doc.attributes or {}
    material = attrs.get("material") or attrs.get("材質") or ""
    return {
        "number": doc.doc_number,
        "name": doc.title,
        "spec": "",
        "material": str(material),
        "unit": "PCS",
        "category": "",
        "weight": None,
        "note": "",
        "heat_treatment": "",
        "surface_treatment": "",
        "unit_cost": None,
    }


def _clean(data: dict) -> dict:
    out = {}
    for k in FIELDS:
        if k not in data:
            continue
        v = data[k]
        if k in NUMBER_FIELDS:
            out[k] = None if v in (None, "") else float(v)
        else:
            out[k] = (v or "").strip() if isinstance(v, str) or v is None else str(v)
    if "name" in out and not out["name"]:
        raise VersioningError(422, "請填寫品名")
    if "unit" in out and not out["unit"]:
        out["unit"] = "PCS"
    if out.get("weight") is not None and out["weight"] < 0:
        raise VersioningError(422, "重量不能是負數")
    if out.get("unit_cost") is not None and out["unit_cost"] < 0:
        raise VersioningError(422, "單價不能是負數")
    return out


def _link_material(db: Session, values: dict) -> int | None:
    """材質文字對到材料主檔時改成標準代號（P33），回傳 material_id。"""
    from app.services import materials

    m = materials.find_material(db, values.get("material"))
    if m:
        values["material"] = m.code
    return m.id if m else None


def _latest_release(docs: list[Document]) -> str:
    revs = [d.latest_released_version.revision for d in docs if d.latest_released_version]
    return max(revs, key=revision_key) if revs else ""


def duplicates(db: Session, name: str, spec: str, exclude_id: int | None = None) -> list[str]:
    stmt = select(Item.number).where(func.lower(Item.name) == name.strip().lower(), func.lower(Item.spec) == (spec or "").strip().lower())
    if exclude_id:
        stmt = stmt.where(Item.id != exclude_id)
    return list(db.scalars(stmt).all())


def create(db: Session, user: User, data: dict, action: str = "item_create") -> tuple[Item, list[str]]:
    number, docs = resolve_number(db, data.get("number", ""))
    check_number(db, number)
    if not docs:
        raise VersioningError(422, f"找不到圖號主體 {number} 的圖面或 3D（料號就是圖號主體）")
    values = _clean({**suggest(docs[0]), **{k: v for k, v in data.items() if k in FIELDS}})
    material_id = _link_material(db, values)
    warnings = [f"已有相同品名與規格的料號：{'、'.join(d)}"] if (d := duplicates(db, values["name"], values.get("spec", ""))) else []
    item = Item(number=number, created_by_id=user.id, status=ItemStatus.draft, released_revision="", material_id=material_id, **values)
    db.add(item)
    db.flush()
    rev = _latest_release(docs)
    if rev:  # 圖面已經發行過：直接啟用
        item.status, item.released_revision, item.activated_at = ItemStatus.active, rev, utcnow()
    audit.log(db, user, action, "item", item.id, number=number, status=item.status.value)
    if item.status == ItemStatus.active:
        erp.queue(db, "item", item, erp.UPSERT)
    return item, warnings


def update(db: Session, item: Item, user: User, data: dict) -> list[str]:
    values = _clean(data)
    if "material" in values:
        material_id = _link_material(db, values)
        if item.material_id != material_id:
            item.material_id = material_id
    before = {k: getattr(item, k) for k in values}
    changed = {k: v for k, v in values.items() if before[k] != v}
    if not changed:
        return []
    for k, v in changed.items():
        setattr(item, k, v)
    item.updated_at = utcnow()
    audit.log(db, user, "item_update", "item", item.id, number=item.number,
              before={k: before[k] for k in changed}, after=changed)
    if item.status == ItemStatus.active and any(k in SYNC_FIELDS for k in changed):
        erp.queue(db, "item", item, erp.UPSERT)
    d = duplicates(db, item.name, item.spec, exclude_id=item.id) if {"name", "spec"} & changed.keys() else []
    return [f"已有相同品名與規格的料號：{'、'.join(d)}"] if d else []


def inactivate(db: Session, item: Item, user: User) -> None:
    if item.status == ItemStatus.inactive:
        raise VersioningError(409, "料號已經停用")
    was_active = item.status == ItemStatus.active
    item.status, item.updated_at = ItemStatus.inactive, utcnow()
    audit.log(db, user, "item_inactivate", "item", item.id, number=item.number)
    if was_active:
        erp.queue(db, "item", item, erp.INACTIVATED)


def activate(db: Session, item: Item, user: User) -> None:
    """重新啟用：圖面有發行版就是使用中（送 ERP），否則回到草稿。"""
    if item.status != ItemStatus.inactive:
        raise VersioningError(409, "只有停用的料號可以重新啟用")
    rev = _latest_release(documents_for(db, item.number))
    item.updated_at = utcnow()
    if rev:
        item.status, item.released_revision = ItemStatus.active, rev
        item.activated_at = item.activated_at or utcnow()
    else:
        item.status = ItemStatus.draft
    audit.log(db, user, "item_activate", "item", item.id, number=item.number, status=item.status.value)
    if item.status == ItemStatus.active:
        erp.queue(db, "item", item, erp.UPSERT)


def on_released(db: Session, doc: Document, user: User, revision: str) -> None:
    """文件發行時呼叫：沒有料號就建立；草稿改為使用中；更新發行版次並通知 ERP。停用的料號不動。"""
    if not doc.revision_in_number or not doc.doc_number:
        return
    item = db.scalar(select(Item).where(Item.number == doc.doc_number))
    if item is None:
        if not get_settings().item_auto_create:
            return
        if db.scalar(select(PurchasedPart.id).where(PurchasedPart.part_number == doc.doc_number)):
            return  # 和外購件料號撞號：不自動建立
        item = Item(number=doc.doc_number, created_by_id=user.id, status=ItemStatus.draft, released_revision="",
                    **_clean(suggest(doc)))
        db.add(item)
        db.flush()
        audit.log(db, user, "item_create", "item", item.id, number=item.number, auto=True)
    if item.status == ItemStatus.inactive:
        return
    if not item.released_revision or revision_key(revision) >= revision_key(item.released_revision):
        item.released_revision = revision
    if item.status == ItemStatus.draft:
        item.status, item.activated_at = ItemStatus.active, utcnow()
    item.updated_at = utcnow()
    erp.queue(db, "item", item, erp.UPSERT)


def backfill(db: Session, user: User) -> int:
    """替已發行、還沒有料號的圖面或 3D 補建料號（直接啟用）。"""
    have = set(db.scalars(select(Item.number)).all())
    taken = set(db.scalars(select(PurchasedPart.part_number)).all())
    docs = db.scalars(select(Document).where(Document.revision_in_number.is_(True), Document.doc_number.is_not(None)).order_by(Document.id)).all()
    numbers = []
    for d in docs:
        if d.doc_number in have or d.doc_number in taken or d.doc_number in numbers or not d.latest_released_version:
            continue
        numbers.append(d.doc_number)
    for n in numbers:
        create(db, user, {"number": n}, action="item_create")
    if numbers:
        audit.log(db, user, "item_backfill", "item", None, count=len(numbers))
    return len(numbers)


# ---------------------------------------------------------------- 外購件同步


def on_part_saved(db: Session, part: PurchasedPart, old_status: PartStatus | None, changed: bool = True) -> None:
    """外購件建立或修改後呼叫：使用中送 upsert；改成停產送 inactivated。"""
    if part.status == PartStatus.discontinued:
        if old_status == PartStatus.active:
            erp.queue(db, "part", part, erp.INACTIVATED)
    elif changed:
        erp.queue(db, "part", part, erp.UPSERT)


# ---------------------------------------------------------------- Excel

HEADER_ALIASES = {
    "number": ["料號", "圖號", "品號", "編號", "PARTNUMBER", "PARTNO", "ITEMNO", "NUMBER"],
    "name": ["品名", "名稱", "NAME", "DESCRIPTION"],
    "spec": ["規格", "SPEC", "SPECIFICATION"],
    "material": ["材質", "材料", "MATERIAL"],
    "unit": ["單位", "UNIT", "UOM"],
    "category": ["類別", "料號類別", "分類", "CATEGORY", "CLASS"],
    "weight": ["重量", "重量KG", "WEIGHT"],
    "note": ["備註", "說明", "NOTE", "NOTES", "REMARK"],
    "family": ["零件族", "FAMILY"],
    "params": ["參數", "PARAMS", "PARAMETERS"],
}
IMPORT_HEADERS = ["料號", "品名", "規格", "材質", "單位", "類別", "重量(kg)", "備註", "零件族", "參數"]


def _match(cell) -> str | None:
    n = _norm(cell)
    for key, aliases in HEADER_ALIASES.items():
        if n and n in aliases:
            return key
    return None


@dataclass
class ImportRow:
    row: int
    data: dict
    action: str = "update"  # create／update／unchanged／error
    errors: list[str] = field(default_factory=list)
    target_id: int | None = None
    changes: list[str] = field(default_factory=list)


def parse_excel(fp: BinaryIO) -> list[dict]:
    from openpyxl import load_workbook

    try:
        wb = load_workbook(fp, read_only=True, data_only=True)
    except Exception:  # noqa: BLE001
        raise VersioningError(422, "無法讀取 Excel 檔（請使用 .xlsx 格式）")
    rows = list(wb.worksheets[0].iter_rows(values_only=True))
    wb.close()
    cols, header = {}, None
    for idx, row in enumerate(rows[:30]):
        found = {}
        for ci, cell in enumerate(row):
            key = _match(cell)
            if key and key not in found:
                found[key] = ci
        if "number" in found and len(found) >= 2:
            cols, header = found, idx
            break
    if header is None:
        raise VersioningError(422, "找不到表頭：需要「料號」欄，以及品名、規格、材質等欄位")
    out = []
    for idx, row in enumerate(rows[header + 1 :], start=header + 2):
        if not row or all(c is None or str(c).strip() == "" for c in row):
            continue
        out.append({"row": idx, **{k: (row[ci] if ci < len(row) else None) for k, ci in cols.items()}})
    return out


def preview(db: Session, raw: list[dict]) -> list[ImportRow]:
    rows, seen = [], set()
    for r in raw:
        data = {k: _text(v) for k, v in r.items() if k not in ("row",)}
        ir = ImportRow(row=r["row"], data=data)
        rows.append(ir)
        try:
            if "weight" in data:
                data["weight"] = None if data["weight"] == "" else float(data["weight"])
        except ValueError:
            ir.errors.append(f"重量「{r.get('weight')}」不是數字")
        for k in ("name", "unit"):
            if k in data and not data[k]:
                del data[k]  # 空白品名、單位不覆蓋
        fam_obj = _import_params(db, data, ir)
        number, docs = resolve_number(db, data.get("number", ""))
        data["number"] = number
        if not number:
            ir.errors.append("沒有料號")
        elif number in seen:
            ir.errors.append("同一個檔案裡料號重複")
        seen.add(number)
        item = db.scalar(select(Item).where(Item.number == number)) if number else None
        if item:
            ir.target_id = item.id
            ir.changes = [k for k in FIELDS if k in data and getattr(item, k) != data[k]]
            if "family_id" in data and (item.family_id != data["family_id"] or (item.params or {}) != data["params_value"]):
                ir.changes.append("params")
            ir.action = "update" if ir.changes else "unchanged"
        elif number:
            ir.action = "create"
            if not docs:
                ir.errors.append("找不到這個圖號的圖面或 3D")
            elif db.scalar(select(PurchasedPart.id).where(PurchasedPart.part_number == number)):
                ir.errors.append("已經是外購件料號")
        if fam_obj is not None and ir.action == "create":
            ir.changes.append("params")
        if ir.errors:
            ir.action = "error"
    return rows


def _import_params(db: Session, data: dict, ir: "ImportRow"):
    """「零件族」欄填代碼或名稱，「參數」欄 D=20;L=150。兩欄都空白時不改。"""
    from app.models import ItemFamily
    from app.services import part_search

    fam_text, ptext = data.pop("family", None), data.pop("params", None)
    if not fam_text and not ptext:
        return None
    if not fam_text:
        ir.errors.append("有參數但沒有填零件族")
        return None
    fam = db.scalar(select(ItemFamily).where((func.upper(ItemFamily.code) == fam_text.upper()) | (ItemFamily.name == fam_text)))
    if not fam:
        ir.errors.append(f"找不到零件族「{fam_text}」")
        return None
    try:
        data["params_value"] = part_search.clean_params(fam, part_search.parse_params_text(ptext or ""), strict=False)
    except VersioningError as e:
        ir.errors.append(e.message)
        return None
    data["family_id"] = fam.id
    data["family_label"] = fam.name
    data["params"] = part_search.params_text(fam, data["params_value"])
    return fam


def commit_import(db: Session, rows: list[ImportRow], user: User) -> dict:
    created = updated = 0
    for r in rows:
        values = {k: v for k, v in r.data.items() if k in FIELDS}
        if r.action == "create":
            item, _ = create(db, user, {"number": r.data["number"], **values})
            created += 1
        elif r.action == "update":
            item = db.get(Item, r.target_id)
            update(db, item, user, values)
            updated += 1
        else:
            continue
        if "family_id" in r.data:
            from app.services import part_search

            part_search.set_params(db, user, item, r.data["family_id"], r.data["params_value"], strict=False)
    audit.log(db, user, "item_import", "item", None, created=created, updated=updated)
    return {"created": created, "updated": updated, "skipped": sum(r.action in ("error", "unchanged") for r in rows)}


def export_excel(db: Session, active_only: bool = False) -> bytes:
    """ERP 物料主檔格式：自製件加外購件。"""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "物料主檔"
    headers = ["類型", "料號", "品名", "規格", "材質", "單位", "類別", "重量(kg)", "發行版次", "狀態",
               "廠牌", "型號", "供應商代號", "供應商", "單價", "幣別", "交期(天)", "ERP 狀態", "備註", "零件族", "參數"]
    ws.append(headers)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor=pdf_brand.XLSX_HEAD_DARK)
    stmt = select(Item).order_by(Item.number)
    if active_only:
        stmt = stmt.where(Item.status == ItemStatus.active)
    items = db.scalars(stmt).all()
    ev = latest_events(db, "item", None)
    for i in items:
        ws.append(["自製", i.number, i.name, i.spec, i.material, i.unit, i.category, i.weight, i.released_revision,
                   STATUS_LABEL[i.status.value], "", "", "", "", None, "", None, erp_state(ev.get(i.id))["label"], i.note,
                   i.family.code if i.family else "", _params_out(i)["params_text"]])
    pstmt = select(PurchasedPart).order_by(PurchasedPart.part_number)
    if active_only:
        pstmt = pstmt.where(PurchasedPart.status == PartStatus.active)
    pev = latest_events(db, "part", None)
    for p in db.scalars(pstmt).all():
        pl = erp.part_payload(p)
        ws.append(["外購", p.part_number, p.name, pl["spec"], "", p.unit or "PCS", p.part_class.name if p.part_class else "", None, "",
                   "使用中" if p.status == PartStatus.active else "停產", p.manufacturer, p.model_no,
                   p.vendor.code if p.vendor else "", p.vendor.name if p.vendor else "", p.unit_price, p.currency,
                   p.lead_time_days, erp_state(pev.get(p.id))["label"], p.notes])
    widths = [8, 16, 28, 24, 14, 8, 12, 10, 10, 8, 12, 14, 12, 18, 10, 8, 10, 14, 24, 10, 28]
    for idx, w in enumerate(widths):
        ws.column_dimensions[chr(ord("A") + idx)].width = w
    ws.freeze_panes = "C2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

import json
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from sqlalchemy import select

from app.api.documents import _after_commit, _receive
from app.deps import DB, Admin, CurrentUser, Editor
from app.models import DocType, Document, PartClass, PartDocRole, PartDocument, PartStatus, PurchasedPart, Vendor
from app.schemas import LinkDocumentIn, PartClassIn, PartClassOut, PartIn, PartOut, PartPage, PartUpdate
from app.services import audit, items, part_eol, parts, reuse, std_parts, versioning

router = APIRouter(prefix="/api", tags=["parts"])

ROLE_DOC_TYPE = {
    PartDocRole.datasheet: DocType.catalog,
    PartDocRole.model: DocType.model_3d,
    PartDocRole.drawing: DocType.drawing_2d,
    PartDocRole.other: DocType.other,
}
ROLE_LABEL = {PartDocRole.datasheet: "規格書", PartDocRole.model: "3D 模型", PartDocRole.drawing: "圖面", PartDocRole.other: "附件"}


# ---------------------------------------------------------------- 分類


@router.get("/part-classes", response_model=list[PartClassOut])
def list_classes(db: DB, _: CurrentUser):
    return db.scalars(select(PartClass).order_by(PartClass.name)).all()


@router.post("/part-classes", response_model=PartClassOut, status_code=201)
def create_class(db: DB, user: Admin, body: PartClassIn):
    if db.scalar(select(PartClass).where(PartClass.name == body.name)):
        raise HTTPException(409, "分類名稱已存在")
    fields = parts.validate_spec_fields([f.model_dump() for f in body.spec_fields])
    pc = PartClass(name=body.name, description=body.description, spec_fields=fields,
                   **{"series": {}, "parse_patterns": [], **std_parts.clean_std(fields, body.model_dump())})
    db.add(pc)
    db.flush()
    audit.log(db, user, "create", "part_class", pc.id, name=pc.name)
    db.commit()
    return pc


@router.put("/part-classes/{class_id}", response_model=PartClassOut)
def update_class(db: DB, user: Admin, class_id: int, body: PartClassIn):
    pc = db.get(PartClass, class_id)
    if not pc:
        raise HTTPException(404, "找不到分類")
    if body.name != pc.name and db.scalar(select(PartClass).where(PartClass.name == body.name)):
        raise HTTPException(409, "分類名稱已存在")
    fields = parts.validate_spec_fields([f.model_dump() for f in body.spec_fields])
    # 已經有外購件填了值的欄位不能刪除，避免規格資料失去定義
    removed = {f["key"] for f in pc.spec_fields} - {f["key"] for f in fields}
    if removed:
        used = db.scalars(select(PurchasedPart).where(PurchasedPart.part_class_id == pc.id)).all()
        in_use = sorted(k for k in removed if any(k in (p.specs or {}) for p in used))
        if in_use:
            raise HTTPException(409, f"欄位 {', '.join(in_use)} 已有外購件使用，不能刪除")
    pc.name, pc.description, pc.spec_fields = body.name, body.description, fields
    old_std = {"series": pc.series or {}, "parse_patterns": pc.parse_patterns or []}
    body_std = body.model_dump()
    for k in ("series", "parse_patterns"):  # 沒送時沿用原設定（仍需對得到現有欄位）
        if body_std.get(k) is None:
            body_std[k] = old_std[k]
    for k, v in std_parts.clean_std(fields, body_std).items():
        setattr(pc, k, v)
    audit.log(db, user, "update", "part_class", pc.id)
    db.commit()
    return pc


# ---------------------------------------------------------------- 外購件


def _load(db, part_id: int) -> PurchasedPart:
    p = db.scalar(parts.part_query().where(PurchasedPart.id == part_id))
    if not p:
        raise HTTPException(404, "找不到外購件")
    return p


def _check_refs(db, part_class_id: int | None, vendor_id: int | None) -> PartClass | None:
    pc = None
    if part_class_id is not None:
        pc = db.get(PartClass, part_class_id)
        if not pc:
            raise HTTPException(404, "找不到分類")
    if vendor_id is not None and not db.get(Vendor, vendor_id):
        raise HTTPException(404, "找不到供應商")
    return pc


@router.get("/parts", response_model=PartPage)
def search(
    db: DB,
    _: CurrentUser,
    q: str | None = None,
    part_class_id: int | None = None,
    vendor_id: int | None = None,
    status: PartStatus | None = None,
    preference: Literal["normal", "preferred", "restricted"] | None = None,
    lifecycle: Literal["active", "nrnd", "eol", "obsolete"] | None = None,
    spec: Annotated[str | None, Query(description='規格條件 JSON，例：{"bore": {"min": 20, "max": 30}, "seal": "ZZ"}')] = None,
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
):
    try:
        spec_cond = json.loads(spec) if spec else None
        if spec_cond is not None and not isinstance(spec_cond, dict):
            raise ValueError
    except ValueError:
        raise HTTPException(422, "spec 必須是 JSON 物件")
    total, items = parts.search_parts(
        db, q=q, part_class_id=part_class_id, vendor_id=vendor_id, status=status, spec=spec_cond, preference=preference, lifecycle=lifecycle,
        offset=offset, limit=limit
    )
    usage = reuse.usage_for(db, part_ids={p.id for p in items}) if items else {}
    return PartPage(total=total, items=[PartOut.build(p, uses=usage.get(reuse.part_key(p), reuse.EMPTY_USAGE)["uses"]) for p in items])


@router.post("/parts", response_model=PartOut, status_code=201)
def create_part(db: DB, user: Editor, body: PartIn):
    pc = _check_refs(db, body.part_class_id, body.vendor_id)
    data = body.model_dump()
    data["part_number"] = parts.validate_part_number(db, body.part_number)
    data["specs"] = parts.validate_specs(pc, body.specs)
    reason = data.pop("std_reason", "")
    p = PurchasedPart(**data, created_by=user)
    p.part_class = pc
    std_parts.apply_status(db, user, p, pc, reason)  # P58 標準件檢查
    if p.status == PartStatus.discontinued:
        p.lifecycle = "obsolete"  # P46
    db.add(p)
    db.flush()
    audit.log(db, user, "create", "part", p.id, part_number=p.part_number)
    items.on_part_saved(db, p, None)
    db.commit()
    return _detail(db, p.id)


@router.get("/parts/{part_id}", response_model=PartOut)
def get_part(db: DB, _: CurrentUser, part_id: int):
    return _detail(db, part_id)


def _detail(db, part_id: int) -> PartOut:
    """明細（含文件與 ERP 同步狀態）。"""
    p = _load(db, part_id)
    out = PartOut.build(p, with_documents=True, uses=reuse.usage_for(db, part_ids={p.id}).get(reuse.part_key(p), reuse.EMPTY_USAGE)["uses"])
    out.erp = items.erp_state(items.latest_events(db, "part", [part_id]).get(part_id))
    return out


@router.patch("/parts/{part_id}", response_model=PartOut)
def update_part(db: DB, user: Editor, part_id: int, body: PartUpdate):
    p = _load(db, part_id)
    data = body.model_dump(exclude_unset=True)
    pc = _check_refs(db, data.get("part_class_id"), data.get("vendor_id"))
    if "part_class_id" in data and data["part_class_id"] is None:
        pc = None
    elif "part_class_id" not in data:
        pc = p.part_class
    if "part_number" in data:
        data["part_number"] = parts.validate_part_number(db, data["part_number"], exclude_id=p.id)
    # 換分類或改規格時重新驗證規格
    if "specs" in data or "part_class_id" in data:
        data["specs"] = parts.validate_specs(pc, data.get("specs", p.specs))
    old_status = p.status
    if "spare_category" in data and data["spare_category"] is None:
        data.pop("spare_category")
    reason = data.pop("std_reason", None)
    recheck = "specs" in data or "part_class_id" in data or reason is not None
    changed = any(getattr(p, k) != v for k, v in data.items() if k not in ("weight", "spare_category"))  # 重量、備品類別不送 ERP
    for k, v in data.items():
        setattr(p, k, v)
    if recheck:  # P58：改規格、分類或原因時重新檢查標準
        std_parts.apply_status(db, user, p, pc, reason)
    audit.log(db, user, "update", "part", p.id, fields=sorted(data))
    part_eol.sync_status(db, user, p, old_status)  # P46：改「使用中／停產」時同步生命週期
    if changed:
        db.flush()
        db.refresh(p)
        items.on_part_saved(db, p, old_status)
    db.commit()
    db.expire_all()
    return _detail(db, part_id)


@router.post("/parts/{part_id}/documents", response_model=PartOut, status_code=201)
def upload_part_document(
    db: DB,
    user: Editor,
    part_id: int,
    file: Annotated[UploadFile, File()],
    role: Annotated[PartDocRole, Form()] = PartDocRole.datasheet,
    title: Annotated[str, Form(max_length=255)] = "",
):
    """上傳規格書 / 3D 模型：建立一份新文件（版本 A.1）並掛到外購件。"""
    p = _load(db, part_id)
    upload = _receive(file)
    try:
        doc = versioning.create_document(
            db,
            user,
            title=title or f"{p.part_number} {p.name} {ROLE_LABEL[role]}",
            doc_type=ROLE_DOC_TYPE[role],
            upload=upload,
            attributes={"料號": p.part_number, "廠牌": p.manufacturer, "型號": p.model_no},
        )
        db.add(PartDocument(part=p, document=doc, role=role))
        audit.log(db, user, "attach", "part", p.id, document=doc.full_number, role=role.value)
        db.commit()
    finally:
        upload.path.unlink(missing_ok=True)
    _after_commit(db, doc.latest_version)
    db.expire_all()
    return PartOut.build(_load(db, part_id), with_documents=True)


@router.post("/parts/{part_id}/documents/link", response_model=PartOut)
def link_document(db: DB, user: Editor, part_id: int, body: LinkDocumentIn):
    p = _load(db, part_id)
    doc = db.get(Document, body.document_id)
    if not doc:
        raise HTTPException(404, "找不到文件")
    if any(l.document_id == doc.id for l in p.doc_links):
        raise HTTPException(409, "這份文件已經掛在這個外購件上")
    db.add(PartDocument(part=p, document=doc, role=body.role))
    audit.log(db, user, "attach", "part", p.id, document=doc.full_number, role=body.role.value)
    db.commit()
    db.expire_all()
    return PartOut.build(_load(db, part_id), with_documents=True)


@router.delete("/parts/{part_id}/documents/{document_id}", response_model=PartOut)
def unlink_document(db: DB, user: Editor, part_id: int, document_id: int):
    """只解除關聯，文件本身保留在文件庫。"""
    p = _load(db, part_id)
    link = next((l for l in p.doc_links if l.document_id == document_id), None)
    if not link:
        raise HTTPException(404, "這份文件沒有掛在這個外購件上")
    p.doc_links.remove(link)
    audit.log(db, user, "detach", "part", p.id, document_id=document_id)
    db.commit()
    db.expire_all()
    return PartOut.build(_load(db, part_id), with_documents=True)

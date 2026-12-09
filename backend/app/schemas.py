from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models import DocState, DocType, PartDocRole, PartStatus, Role


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserOut(ORM):
    id: int
    username: str
    display_name: str
    role: Role
    is_active: bool


class UserBrief(ORM):
    id: int
    username: str
    display_name: str


class UserCreate(BaseModel):
    username: str = Field(min_length=2, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    display_name: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=8)
    role: Role = Role.engineer


class UserUpdate(BaseModel):
    display_name: str | None = None
    password: str | None = Field(default=None, min_length=8)
    role: Role | None = None
    is_active: bool | None = None


class ProjectIn(BaseModel):
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=200)
    description: str = ""


class ProjectOut(ORM):
    id: int
    code: str
    name: str
    description: str


class CategoryIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    parent_id: int | None = None


class CategoryOut(ORM):
    id: int
    name: str
    parent_id: int | None


class VersionOut(ORM):
    id: int
    label: str
    full_number: str
    revision: str
    iteration: int
    filename: str
    content_type: str
    size: int
    sha256: str
    comment: str
    has_thumbnail: bool
    preview_status: str
    restored_from_id: int | None
    released_at: datetime | None
    released_by: UserBrief | None
    created_by: UserBrief
    created_at: datetime

    @classmethod
    def build(cls, v) -> "VersionOut":
        return cls(
            id=v.id,
            label=v.label,
            full_number=v.full_number,
            revision=v.revision,
            iteration=v.iteration,
            filename=v.filename,
            content_type=v.content_type,
            size=v.file.size,
            sha256=v.file.sha256,
            comment=v.comment,
            has_thumbnail=bool(v.file.thumbnail_key),
            preview_status=v.file.preview_status,
            restored_from_id=v.restored_from_id,
            released_at=v.released_at,
            released_by=UserBrief.model_validate(v.released_by) if v.released_by else None,
            created_by=UserBrief.model_validate(v.created_by),
            created_at=v.created_at,
        )


class CheckOutOut(ORM):
    user: UserBrief
    note: str
    checked_out_at: datetime


class DocumentOut(BaseModel):
    id: int
    doc_number: str  # 完整編號（圖面含版次：RSH320AB0003）
    base_number: str  # 編號主體（RSH320AB00）
    revision: str
    revision_in_number: bool
    title: str
    doc_type: DocType
    state: DocState
    description: str
    attributes: dict
    project: ProjectOut | None
    category: CategoryOut | None
    created_by: UserBrief
    created_at: datetime
    updated_at: datetime
    latest_version: VersionOut | None
    latest_released_version: VersionOut | None
    checkout: CheckOutOut | None
    parts: list["PartBrief"] = []

    @classmethod
    def build(cls, d, with_parts: bool = False) -> "DocumentOut":
        return cls(
            id=d.id,
            doc_number=d.full_number,
            base_number=d.doc_number,
            revision=d.revision,
            revision_in_number=d.revision_in_number,
            title=d.title,
            doc_type=d.doc_type,
            state=d.state,
            description=d.description,
            attributes=d.attributes or {},
            project=ProjectOut.model_validate(d.project) if d.project else None,
            category=CategoryOut.model_validate(d.category) if d.category else None,
            created_by=UserBrief.model_validate(d.created_by),
            created_at=d.created_at,
            updated_at=d.updated_at,
            latest_version=VersionOut.build(d.latest_version) if d.latest_version else None,
            latest_released_version=VersionOut.build(d.latest_released_version) if d.latest_released_version else None,
            checkout=CheckOutOut.model_validate(d.checkout) if d.checkout else None,
            parts=[PartBrief.model_validate(link.part) for link in d.part_links] if with_parts else [],
        )


class DocumentPage(BaseModel):
    total: int
    items: list[DocumentOut]


class DocumentUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    doc_type: DocType | None = None
    project_id: int | None = None
    category_id: int | None = None
    attributes: dict | None = None


class CheckOutIn(BaseModel):
    note: str = ""


class RestoreIn(BaseModel):
    comment: str = ""


class AuditOut(ORM):
    id: int
    action: str
    entity_type: str
    entity_id: int | None
    detail: dict
    user: UserBrief | None
    created_at: datetime


# ---------------------------------------------------------------- P2：外購件


class VendorIn(BaseModel):
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=200)
    contact: str = ""
    phone: str = ""
    email: str = ""
    website: str = ""
    notes: str = ""
    is_active: bool = True


class VendorOut(ORM):
    id: int
    code: str
    name: str
    contact: str
    phone: str
    email: str
    website: str
    notes: str
    is_active: bool


class VendorBrief(ORM):
    id: int
    code: str
    name: str


class SpecField(BaseModel):
    key: str
    label: str = ""
    type: str = "text"  # number / text / select
    unit: str = ""
    options: list[str] = []


class PartClassIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = ""
    spec_fields: list[SpecField] = []


class PartClassOut(ORM):
    id: int
    name: str
    description: str
    spec_fields: list[SpecField]


class PartBrief(ORM):
    id: int
    part_number: str
    name: str


class PartIn(BaseModel):
    part_number: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=200)
    manufacturer: str = ""
    model_no: str = ""
    part_class_id: int | None = None
    vendor_id: int | None = None
    specs: dict = {}
    unit_price: float | None = Field(default=None, ge=0)
    currency: str = "TWD"
    lead_time_days: int | None = Field(default=None, ge=0)
    status: PartStatus = PartStatus.active
    notes: str = ""


class PartUpdate(BaseModel):
    part_number: str | None = Field(default=None, min_length=1, max_length=40)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    manufacturer: str | None = None
    model_no: str | None = None
    part_class_id: int | None = None
    vendor_id: int | None = None
    specs: dict | None = None
    unit_price: float | None = Field(default=None, ge=0)
    currency: str | None = None
    lead_time_days: int | None = Field(default=None, ge=0)
    status: PartStatus | None = None
    notes: str | None = None


class PartDocOut(BaseModel):
    role: PartDocRole
    document: DocumentOut


class PartOut(BaseModel):
    id: int
    part_number: str
    name: str
    manufacturer: str
    model_no: str
    part_class: PartClassOut | None
    vendor: VendorBrief | None
    specs: dict
    unit_price: float | None
    currency: str
    lead_time_days: int | None
    status: PartStatus
    notes: str
    created_by: UserBrief
    created_at: datetime
    updated_at: datetime
    documents: list[PartDocOut] = []

    @classmethod
    def build(cls, p, with_documents: bool = False) -> "PartOut":
        return cls(
            id=p.id,
            part_number=p.part_number,
            name=p.name,
            manufacturer=p.manufacturer,
            model_no=p.model_no,
            part_class=PartClassOut.model_validate(p.part_class) if p.part_class else None,
            vendor=VendorBrief.model_validate(p.vendor) if p.vendor else None,
            specs=p.specs or {},
            unit_price=p.unit_price,
            currency=p.currency,
            lead_time_days=p.lead_time_days,
            status=p.status,
            notes=p.notes,
            created_by=UserBrief.model_validate(p.created_by),
            created_at=p.created_at,
            updated_at=p.updated_at,
            documents=[PartDocOut(role=l.role, document=DocumentOut.build(l.document)) for l in p.doc_links]
            if with_documents
            else [],
        )


class PartPage(BaseModel):
    total: int
    items: list[PartOut]


class LinkDocumentIn(BaseModel):
    document_id: int
    role: PartDocRole = PartDocRole.other


DocumentOut.model_rebuild()

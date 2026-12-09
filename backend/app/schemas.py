from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models import DocState, DocType, Role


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
    created_by: UserBrief
    created_at: datetime

    @classmethod
    def build(cls, v) -> "VersionOut":
        return cls(
            id=v.id,
            label=v.label,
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
            created_by=UserBrief.model_validate(v.created_by),
            created_at=v.created_at,
        )


class CheckOutOut(ORM):
    user: UserBrief
    note: str
    checked_out_at: datetime


class DocumentOut(BaseModel):
    id: int
    doc_number: str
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
    checkout: CheckOutOut | None

    @classmethod
    def build(cls, d) -> "DocumentOut":
        return cls(
            id=d.id,
            doc_number=d.doc_number,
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
            checkout=CheckOutOut.model_validate(d.checkout) if d.checkout else None,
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

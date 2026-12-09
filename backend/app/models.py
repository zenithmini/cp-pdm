"""資料模型。

P1 範圍：使用者、專案、分類、文件、版本、實體檔案、簽出鎖定、稽核紀錄。
圖面、3D、規範、表單、型錄都共用 Document + DocumentVersion，只用 doc_type 區分。
"""

import enum
from datetime import datetime, timezone

from sqlalchemy import JSON, BigInteger, DateTime, Enum, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _enum(cls):
    return Enum(cls, native_enum=False, length=32, values_callable=lambda e: [m.value for m in e])


class Role(str, enum.Enum):
    admin = "admin"  # 全部權限，含使用者管理與強制解鎖
    engineer = "engineer"  # 建立文件、簽出簽入
    viewer = "viewer"  # 只能查詢與下載


class DocType(str, enum.Enum):
    model_3d = "model_3d"  # 3D 模型
    drawing_2d = "drawing_2d"  # 2D 圖面
    standard = "standard"  # 設計規範
    form = "form"  # 文書表單
    catalog = "catalog"  # 外購件型錄 / 規格書
    other = "other"


class DocState(str, enum.Enum):
    in_work = "in_work"  # 工作中
    in_review = "in_review"  # 審核中（P3）
    released = "released"  # 已發行（P3）
    obsolete = "obsolete"  # 作廢（P3）


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(128))
    password_hash: Mapped[str] = mapped_column(String(128))
    role: Mapped[Role] = mapped_column(_enum(Role), default=Role.engineer)
    is_active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Category(Base):
    __tablename__ = "categories"
    __table_args__ = (UniqueConstraint("parent_id", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id"))


class FileObject(Base):
    """實體檔案。以 SHA-256 去重複：內容相同的檔案只存一份。"""

    __tablename__ = "file_objects"

    id: Mapped[int] = mapped_column(primary_key=True)
    sha256: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    size: Mapped[int] = mapped_column(BigInteger)
    storage_key: Mapped[str] = mapped_column(String(255))
    thumbnail_key: Mapped[str | None] = mapped_column(String(255))
    preview_status: Mapped[str] = mapped_column(String(16), default="pending")  # pending/done/none/failed
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    doc_number: Mapped[str | None] = mapped_column(String(32), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(255), index=True)
    doc_type: Mapped[DocType] = mapped_column(_enum(DocType), index=True)
    state: Mapped[DocState] = mapped_column(_enum(DocState), default=DocState.in_work)
    description: Mapped[str] = mapped_column(Text, default="")
    attributes: Mapped[dict] = mapped_column(JSON, default=dict)  # 自訂屬性（料號、材質、廠牌型號…）
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id"), index=True)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id"), index=True)
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    project: Mapped[Project | None] = relationship()
    category: Mapped[Category | None] = relationship()
    created_by: Mapped[User] = relationship()
    versions: Mapped[list["DocumentVersion"]] = relationship(
        back_populates="document", order_by="DocumentVersion.id", cascade="all, delete-orphan"
    )
    checkout: Mapped["CheckOut | None"] = relationship(back_populates="document", cascade="all, delete-orphan")

    part_links: Mapped[list["PartDocument"]] = relationship(back_populates="document", cascade="all, delete-orphan")

    @property
    def latest_version(self) -> "DocumentVersion | None":
        return self.versions[-1] if self.versions else None

    @property
    def latest_released_version(self) -> "DocumentVersion | None":
        released = [v for v in self.versions if v.released_at]
        return released[-1] if released else None


class DocumentVersion(Base):
    """文件的一個版本。revision = 發行版次（A、B…），iteration = 版次內的工作版本（A.1、A.2…）。"""

    __tablename__ = "document_versions"
    __table_args__ = (UniqueConstraint("document_id", "revision", "iteration"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), index=True)
    revision: Mapped[str] = mapped_column(String(8), default="A")
    iteration: Mapped[int] = mapped_column(Integer)
    file_id: Mapped[int] = mapped_column(ForeignKey("file_objects.id"))
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(128), default="application/octet-stream")
    comment: Mapped[str] = mapped_column(Text, default="")
    restored_from_id: Mapped[int | None] = mapped_column(ForeignKey("document_versions.id"))
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    released_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    document: Mapped[Document] = relationship(back_populates="versions")
    file: Mapped[FileObject] = relationship()
    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id])
    released_by: Mapped[User | None] = relationship(foreign_keys=[released_by_id])

    @property
    def label(self) -> str:
        return f"{self.revision}.{self.iteration}"


class CheckOut(Base):
    """簽出鎖定：同一份文件同時只能有一人簽出。"""

    __tablename__ = "checkouts"

    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    note: Mapped[str] = mapped_column(Text, default="")
    checked_out_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    document: Mapped[Document] = relationship(back_populates="checkout")
    user: Mapped[User] = relationship()


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    action: Mapped[str] = mapped_column(String(32), index=True)
    entity_type: Mapped[str] = mapped_column(String(32))
    entity_id: Mapped[int | None] = mapped_column(Integer, index=True)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

    user: Mapped[User | None] = relationship()


# ---------------------------------------------------------------- P2：外購件庫


class PartStatus(str, enum.Enum):
    active = "active"  # 使用中
    discontinued = "discontinued"  # 停產 / 停用


class PartDocRole(str, enum.Enum):
    datasheet = "datasheet"  # 規格書 / 型錄
    model = "model"  # 3D 模型
    drawing = "drawing"  # 2D 圖面
    other = "other"


class Vendor(Base):
    __tablename__ = "vendors"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    contact: Mapped[str] = mapped_column(String(100), default="")
    phone: Mapped[str] = mapped_column(String(50), default="")
    email: Mapped[str] = mapped_column(String(200), default="")
    website: Mapped[str] = mapped_column(String(300), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    is_active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PartClass(Base):
    """外購件分類。spec_fields 定義這個分類的規格欄位：
    [{"key": "bore", "label": "內徑", "type": "number", "unit": "mm"},
     {"key": "seal", "label": "密封", "type": "select", "options": ["開放", "ZZ", "2RS"]}]
    """

    __tablename__ = "part_classes"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    spec_fields: Mapped[list] = mapped_column(JSON, default=list)


class PurchasedPart(Base):
    __tablename__ = "purchased_parts"

    id: Mapped[int] = mapped_column(primary_key=True)
    part_number: Mapped[str] = mapped_column(String(40), unique=True, index=True)  # 公司料號
    name: Mapped[str] = mapped_column(String(200), index=True)
    manufacturer: Mapped[str] = mapped_column(String(100), default="", index=True)  # 廠牌
    model_no: Mapped[str] = mapped_column(String(100), default="", index=True)  # 型號
    part_class_id: Mapped[int | None] = mapped_column(ForeignKey("part_classes.id"), index=True)
    vendor_id: Mapped[int | None] = mapped_column(ForeignKey("vendors.id"), index=True)  # 主要供應商
    specs: Mapped[dict] = mapped_column(JSON, default=dict)
    unit_price: Mapped[float | None] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String(8), default="TWD")
    lead_time_days: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[PartStatus] = mapped_column(_enum(PartStatus), default=PartStatus.active)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    part_class: Mapped[PartClass | None] = relationship()
    vendor: Mapped[Vendor | None] = relationship()
    created_by: Mapped[User] = relationship()
    doc_links: Mapped[list["PartDocument"]] = relationship(
        back_populates="part", cascade="all, delete-orphan", order_by="PartDocument.id"
    )


class PartDocument(Base):
    """外購件與文件（規格書、3D 模型…）的關聯；檔案本身沿用 Document 的版本管理。"""

    __tablename__ = "part_documents"
    __table_args__ = (UniqueConstraint("part_id", "document_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    part_id: Mapped[int] = mapped_column(ForeignKey("purchased_parts.id"), index=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), index=True)
    role: Mapped[PartDocRole] = mapped_column(_enum(PartDocRole), default=PartDocRole.other)

    part: Mapped[PurchasedPart] = relationship(back_populates="doc_links")
    document: Mapped[Document] = relationship(back_populates="part_links")

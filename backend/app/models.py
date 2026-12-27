"""資料模型。

P1 範圍：使用者、專案、分類、文件、版本、實體檔案、簽出鎖定、稽核紀錄。
圖面、3D、規範、表單、型錄都共用 Document + DocumentVersion，只用 doc_type 區分。
"""

import enum
from datetime import date, datetime, timezone

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    LargeBinary,
    Column,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.sql import false, true
from sqlalchemy.orm import Mapped, backref, mapped_column, relationship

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
    calculation = "calculation"  # 設計計算書（P34）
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
    email: Mapped[str] = mapped_column(String(200), default="")  # 審核通知用
    is_active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # P9：local＝PDM 本機密碼；ldap＝用 AD 帳密登入，姓名、Email、角色由 AD 同步
    auth_source: Mapped[str] = mapped_column(String(16), default="local", server_default="local")
    ldap_dn: Mapped[str | None] = mapped_column(String(500))
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    admin_disabled: Mapped[bool] = mapped_column(default=False, server_default=false())  # 管理員手動停用，AD 同步不會恢復
    # 帳號自助（P9）
    department: Mapped[str] = mapped_column(String(100), default="", server_default="")  # 單位
    pending_approval: Mapped[bool] = mapped_column(default=False, server_default=false())  # 自行申請、等管理員核准
    must_change_password: Mapped[bool] = mapped_column(default=False, server_default=false())  # 下次登入必須先改密碼
    reset_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # 申請重設密碼的時間
    hourly_rate: Mapped[float | None] = mapped_column(Float)  # P43：個人時薪（只有管理員看得到），空白用預設時薪

    groups: Mapped[list["Group"]] = relationship(secondary="group_members", back_populates="members", order_by="Group.id")

    @property
    def jobs(self) -> list[str]:
        """P104：有設定模組權限的群組才是職務。"""
        return [g.name for g in self.groups if g.permissions]

    @property
    def needs_job(self) -> bool:
        from app.services import permissions

        return permissions.needs_job(self)

    @property
    def permissions(self) -> dict[str, str]:
        from app.services import permissions

        return permissions.of(self)

    @property
    def leads_projects(self) -> bool:
        """P105：是不是某個專案的負責人（選單顯示主管總覽）。"""
        from sqlalchemy import select
        from sqlalchemy.orm import object_session

        db = object_session(self)
        return bool(db and db.scalar(select(Project.id).where(Project.owner_id == self.id).limit(1)))


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    # 這個專案使用的審核流程範本；空的就用預設範本
    workflow_template_id: Mapped[int | None] = mapped_column(ForeignKey("workflow_templates.id"))
    budget_hours: Mapped[float | None] = mapped_column(Float)  # P43：專案預算工時
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", name="fk_projects_owner_id"), index=True)  # P105：專案負責人
    # P108：active 進行中／paused 暫停／closed 已結案。暫停與結案的不提醒、不列入主管總覽與工作量
    status: Mapped[str] = mapped_column(String(8), default="active", server_default="active", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    workflow_template: Mapped["WorkflowTemplate | None"] = relationship()
    owner: Mapped[User | None] = relationship(foreign_keys=[owner_id])

    @property
    def owner_name(self) -> str | None:
        return self.owner.display_name if self.owner else None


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

    # CAD Worker 轉出的衍生檔（P6）
    renditions: Mapped[list["Rendition"]] = relationship(
        primaryjoin="FileObject.id == Rendition.file_id", order_by="Rendition.kind", viewonly=True
    )


class Document(Base):
    """文件。圖面與 3D 的版次綁定在編號末兩碼：doc_number 存主體 RSH320AB00，
    完整圖號 full_number = 主體 + 目前版次 = RSH320AB0003。
    同一個編號可以同時有 3D 與 2D（SolidWorks 零件與工程圖同號），所以唯一性是 (編號, 類型)。"""

    __tablename__ = "documents"
    __table_args__ = (UniqueConstraint("doc_number", "doc_type", name="uq_documents_number_type"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    doc_number: Mapped[str | None] = mapped_column(String(32), index=True)
    revision_in_number: Mapped[bool] = mapped_column(default=False)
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
    # 定期複審（P27，只用於規範、表單、型錄）：負責人空白時用建立者；週期空白用類別預設，0 = 不需複審
    review_owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", name="fk_documents_review_owner_id"))
    review_months: Mapped[int | None] = mapped_column(Integer)
    last_reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_due: Mapped[date | None] = mapped_column(Date, index=True)
    review_reminded_on: Mapped[date | None] = mapped_column(Date)

    project: Mapped[Project | None] = relationship()
    category: Mapped[Category | None] = relationship()
    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id])
    review_owner: Mapped[User | None] = relationship(foreign_keys=[review_owner_id])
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

    @property
    def revision(self) -> str:
        v = self.latest_version
        return v.revision if v else ""

    @property
    def full_number(self) -> str:
        return number_with_revision(self, self.revision)


def number_with_revision(doc: Document, revision: str) -> str:
    """某個版次的完整編號：版次綁定在編號時是 主體 + 版次，否則就是編號本身。"""
    return f"{doc.doc_number}{revision}" if doc.revision_in_number else (doc.doc_number or "")


class DocumentVersion(Base):
    """文件的一個版本。revision = 正式版次（00、01…），iteration = 發行前的工作版本（只在系統內部使用）。"""

    __tablename__ = "document_versions"
    __table_args__ = (UniqueConstraint("document_id", "revision", "iteration"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), index=True)
    revision: Mapped[str] = mapped_column(String(8))
    iteration: Mapped[int] = mapped_column(Integer)
    file_id: Mapped[int] = mapped_column(ForeignKey("file_objects.id"))
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(128), default="application/octet-stream")
    comment: Mapped[str] = mapped_column(Text, default="")
    restored_from_id: Mapped[int | None] = mapped_column(ForeignKey("document_versions.id"))
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    released_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    # 這個版次由哪張 ECN 開出
    ecn_id: Mapped[int | None] = mapped_column(
        ForeignKey("change_notices.id", use_alter=True, name="fk_document_versions_ecn_id")
    )
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # 發行核准章（P24）：發行當下的簽核快照 {kind, review, released_at, rows: [{role, name, date, proxy}]}
    approval: Mapped[dict | None] = mapped_column(JSON)

    document: Mapped[Document] = relationship(back_populates="versions")
    file: Mapped[FileObject] = relationship()
    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id])
    released_by: Mapped[User | None] = relationship(foreign_keys=[released_by_id])
    ecn: Mapped["ChangeNotice | None"] = relationship(foreign_keys=[ecn_id])
    # BOM 掛在版本上：發行版的 BOM 跟著發行版凍結
    bom_source: Mapped[str] = mapped_column(String(16), default="")  # manual / excel / step / cad
    bom_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    bom_lines: Mapped[list["BomLine"]] = relationship(
        back_populates="version", order_by="BomLine.line_no", cascade="all, delete-orphan"
    )
    # AI 全文索引狀態（P5）："" 未索引、pending、done、no_text（無文字層）、failed
    index_status: Mapped[str] = mapped_column(String(16), default="")
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 檔案內容（P12）：每頁文字，掃描頁經 OCR。文件庫內容搜尋與 AI 索引共用
    # "" 未處理、text、ocr、partial（OCR 頁數超過上限）、no_text、failed、unsupported
    content_status: Mapped[str] = mapped_column(String(16), default="", server_default="")
    content_pages: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    ocr_pages: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    content_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pages: Mapped[list["VersionPage"]] = relationship(
        back_populates="version", order_by="VersionPage.page", cascade="all, delete-orphan"
    )
    # CAD Worker 工作（P6）
    cad_jobs: Mapped[list["CadJob"]] = relationship(back_populates="version", order_by="CadJob.id", viewonly=True)

    @property
    def label(self) -> str:
        return f"{self.revision}.{self.iteration}"

    @property
    def full_number(self) -> str:
        return number_with_revision(self.document, self.revision)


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
    # P58 標準件規格化：分類代號、命名樣板（{key}、{key:bore}、{key|A=x,B=y}）、標準系列、文字解析樣式
    code: Mapped[str] = mapped_column(String(32), default="", server_default="")
    name_template: Mapped[str] = mapped_column(String(200), default="", server_default="")
    model_template: Mapped[str] = mapped_column(String(200), default="", server_default="")
    series: Mapped[dict | None] = mapped_column(JSON, default=dict)  # {"values": {key: [..]}, "rows": [{key: v}], "keys": [..]}
    parse_patterns: Mapped[list | None] = mapped_column(JSON, default=list)
    keywords: Mapped[str] = mapped_column(String(255), default="", server_default="")
    is_builtin: Mapped[bool] = mapped_column(default=False, server_default=false())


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
    weight: Mapped[float | None] = mapped_column(Float)  # kg（P33，BOM 重量彙總用）
    lead_time_days: Mapped[int | None] = mapped_column(Integer)
    unit: Mapped[str] = mapped_column(String(16), default="PCS", server_default="PCS")  # 單位（P19，送 ERP 用）
    status: Mapped[PartStatus] = mapped_column(_enum(PartStatus), default=PartStatus.active)
    notes: Mapped[str] = mapped_column(Text, default="")
    # P41 標準件與共用件：normal 一般、preferred 優選、restricted 限用（新設計不要用，alt_number 是建議改用的料號）
    preference: Mapped[str] = mapped_column(String(16), default="normal", server_default="normal", index=True)
    preference_note: Mapped[str] = mapped_column(Text, default="", server_default="")
    alt_number: Mapped[str] = mapped_column(String(40), default="", server_default="")
    # P46 生命週期：active 量產中、nrnd 不建議新設計、eol 即將停產、obsolete 已停產（同步 status=discontinued）
    lifecycle: Mapped[str] = mapped_column(String(16), default="active", server_default="active", index=True)
    eol_notice_date: Mapped[date | None] = mapped_column(Date)
    last_buy_date: Mapped[date | None] = mapped_column(Date, index=True)
    obsolete_date: Mapped[date | None] = mapped_column(Date)
    lifecycle_source: Mapped[str] = mapped_column(String(100), default="", server_default="")
    lifecycle_note: Mapped[str] = mapped_column(Text, default="", server_default="")
    lifecycle_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    spare_category: Mapped[str] = mapped_column(String(16), default="", server_default="")  # P47 預設備品類別（空白＝不是備品）
    # P58 標準件規格化：standard 標準、nonstandard 非標準（std_reason 原因）、unchecked 未檢查
    std_status: Mapped[str] = mapped_column(String(16), default="unchecked", server_default="unchecked", index=True)
    std_reason: Mapped[str] = mapped_column(Text, default="", server_default="")
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    part_class: Mapped[PartClass | None] = relationship()
    vendor: Mapped[Vendor | None] = relationship()
    created_by: Mapped[User] = relationship()
    doc_links: Mapped[list["PartDocument"]] = relationship(
        back_populates="part", cascade="all, delete-orphan", order_by="PartDocument.id"
    )
    alternates: Mapped[list["PartAlternate"]] = relationship(
        foreign_keys="PartAlternate.part_id", order_by="PartAlternate.id", viewonly=True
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


# ---------------------------------------------------------------- P3：發行流程


group_members = Table(
    "group_members",
    Base.metadata,
    Column("group_id", ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True),
    Column("user_id", ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
)


class Group(Base):
    """群組／職務（設計主管、品保…）。審核關卡指定群組，人員異動時只要改成員。"""

    __tablename__ = "groups"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    # P9：對應的 AD 群組 DN；有設定時成員由 AD 同步，不能手動修改
    ldap_group: Mapped[str | None] = mapped_column(String(500))

    # P104 職務權限：{模組: view／edit／manage}；空的只用於審核流程，不算職務
    permissions: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")

    members: Mapped[list[User]] = relationship(secondary=group_members, order_by=User.id, back_populates="groups")


class StepMode(str, enum.Enum):
    any = "any"  # 群組任一人核准即可
    all = "all"  # 群組成員全部核准


class WorkflowTemplate(Base):
    __tablename__ = "workflow_templates"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    is_default: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    steps: Mapped[list["WorkflowStep"]] = relationship(
        back_populates="template", order_by="WorkflowStep.order", cascade="all, delete-orphan"
    )


class WorkflowStep(Base):
    """範本的關卡。一關可以有多個群組平行會簽（每個群組都要通過）；
    condition 是套用條件，送審時不符合的關卡會跳過（P8）。"""

    __tablename__ = "workflow_steps"

    id: Mapped[int] = mapped_column(primary_key=True)
    template_id: Mapped[int] = mapped_column(ForeignKey("workflow_templates.id"), index=True)
    order: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(100))
    # {"kinds": ["release"|"ecr"], "doc_types": [...], "project_ids": [...]}；空的項目代表不限
    condition: Mapped[dict] = mapped_column(JSON, default=dict)

    template: Mapped[WorkflowTemplate] = relationship(back_populates="steps")
    groups: Mapped[list["WorkflowStepGroup"]] = relationship(
        back_populates="step", order_by="WorkflowStepGroup.id", cascade="all, delete-orphan"
    )


class WorkflowStepGroup(Base):
    """關卡中的一個會簽群組。"""

    __tablename__ = "workflow_step_groups"

    id: Mapped[int] = mapped_column(primary_key=True)
    step_id: Mapped[int] = mapped_column(ForeignKey("workflow_steps.id"), index=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("groups.id"), index=True)
    mode: Mapped[StepMode] = mapped_column(_enum(StepMode), default=StepMode.any)

    step: Mapped[WorkflowStep] = relationship(back_populates="groups")
    group: Mapped[Group] = relationship()


class ReviewKind(str, enum.Enum):
    release = "release"  # 文件發行
    ecr = "ecr"  # 工程變更申請


class ReviewStatus(str, enum.Enum):
    in_progress = "in_progress"
    approved = "approved"
    rejected = "rejected"
    cancelled = "cancelled"
    returned = "returned"  # 退回送審人修改，未結案（P11）


class StepStatus(str, enum.Enum):
    waiting = "waiting"
    active = "active"
    approved = "approved"
    rejected = "rejected"


class Decision(str, enum.Enum):
    approve = "approve"
    reject = "reject"  # 不同意並結案
    return_step = "return_step"  # 退回到之前的某一關（P11）
    return_submitter = "return_submitter"  # 退回送審人修改（P11）


class ReviewRequest(Base):
    """審核單。關卡在送審時從範本複製一份，之後修改範本不影響進行中的審核單。"""

    __tablename__ = "review_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str | None] = mapped_column(String(20), unique=True, index=True)
    kind: Mapped[ReviewKind] = mapped_column(_enum(ReviewKind), index=True)
    title: Mapped[str] = mapped_column(String(255))
    comment: Mapped[str] = mapped_column(Text, default="")
    template_name: Mapped[str] = mapped_column(String(100), default="")
    status: Mapped[ReviewStatus] = mapped_column(_enum(ReviewStatus), default=ReviewStatus.in_progress, index=True)
    current_step: Mapped[int] = mapped_column(Integer, default=0)  # 目前關卡的 order
    submitted_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    ecr_id: Mapped[int | None] = mapped_column(ForeignKey("change_requests.id"), index=True)
    ecn_id: Mapped[int | None] = mapped_column(ForeignKey("change_notices.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 送審前檢查（P32）：送出當下設計人勾選的檢查表與設計經驗快照 {confirmed_at, by, items: [...]}
    checklist: Mapped[dict | None] = mapped_column(JSON)

    submitted_by: Mapped[User] = relationship()
    steps: Mapped[list["ReviewStep"]] = relationship(
        back_populates="request", order_by="ReviewStep.order", cascade="all, delete-orphan"
    )
    items: Mapped[list["ReviewItem"]] = relationship(
        back_populates="request", order_by="ReviewItem.id", cascade="all, delete-orphan"
    )
    ecr: Mapped["ChangeRequest | None"] = relationship()
    ecn: Mapped["ChangeNotice | None"] = relationship()

    @property
    def active_step(self) -> "ReviewStep | None":
        if self.status != ReviewStatus.in_progress:
            return None
        return next((s for s in self.steps if s.status == StepStatus.active), None)


class ReviewStep(Base):
    __tablename__ = "review_steps"

    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("review_requests.id"), index=True)
    order: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(100))
    status: Mapped[StepStatus] = mapped_column(_enum(StepStatus), default=StepStatus.waiting)
    # 第幾輪：每次啟動這一關加 1，只有本輪的簽核算數（被退回後要重簽，P11）
    round: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    request: Mapped[ReviewRequest] = relationship(back_populates="steps")
    groups: Mapped[list["ReviewStepGroup"]] = relationship(
        back_populates="step", order_by="ReviewStepGroup.id", cascade="all, delete-orphan"
    )
    decisions: Mapped[list["ReviewDecision"]] = relationship(
        back_populates="step", order_by="ReviewDecision.id", cascade="all, delete-orphan"
    )


class ReviewStepGroup(Base):
    """審核單關卡中的會簽群組（送審時從範本複製）。"""

    __tablename__ = "review_step_groups"

    id: Mapped[int] = mapped_column(primary_key=True)
    step_id: Mapped[int] = mapped_column(ForeignKey("review_steps.id"), index=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("groups.id"), index=True)
    mode: Mapped[StepMode] = mapped_column(_enum(StepMode))

    step: Mapped[ReviewStep] = relationship(back_populates="groups")
    group: Mapped[Group] = relationship()


class ReviewItem(Base):
    """審核單上的文件，記錄送審當下的版本。"""

    __tablename__ = "review_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("review_requests.id"), index=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), index=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("document_versions.id"))

    request: Mapped[ReviewRequest] = relationship(back_populates="items")
    document: Mapped[Document] = relationship()
    version: Mapped[DocumentVersion] = relationship()


class ReviewDecision(Base):
    __tablename__ = "review_decisions"

    id: Mapped[int] = mapped_column(primary_key=True)
    step_id: Mapped[int] = mapped_column(ForeignKey("review_steps.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))  # 實際按下簽核的人
    on_behalf_of_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))  # 代理簽核時：被代理的人
    decision: Mapped[Decision] = mapped_column(_enum(Decision))
    comment: Mapped[str] = mapped_column(Text, default="")
    round: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    return_to: Mapped[int | None] = mapped_column(Integer)  # 退回到第幾關（關卡的 order）
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    step: Mapped[ReviewStep] = relationship(back_populates="decisions")
    user: Mapped[User] = relationship(foreign_keys=[user_id])
    on_behalf_of: Mapped[User | None] = relationship(foreign_keys=[on_behalf_of_id])

    @property
    def signer_id(self) -> int:
        """這筆簽核算誰的：代理簽核算被代理人的。"""
        return self.on_behalf_of_id or self.user_id


class Delegation(Base):
    """代理人設定（P8）：user 在 starts_on～ends_on（含）期間，由 delegate 代為簽核。"""

    __tablename__ = "delegations"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    delegate_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    starts_on: Mapped[date] = mapped_column(Date)
    ends_on: Mapped[date] = mapped_column(Date)
    note: Mapped[str] = mapped_column(Text, default="")
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    user: Mapped[User] = relationship(foreign_keys=[user_id])
    delegate: Mapped[User] = relationship(foreign_keys=[delegate_id])
    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id])


class ECRStatus(str, enum.Enum):
    draft = "draft"  # 草稿
    in_review = "in_review"  # 審核中
    approved = "approved"  # 核准，可以開 ECN
    rejected = "rejected"  # 退回
    closed = "closed"  # 結案（ECN 已完成）
    returned = "returned"  # 審核退回修改，改好後在原審核單重新送出（P11）


ecr_documents = Table(
    "ecr_documents",
    Base.metadata,
    Column("ecr_id", ForeignKey("change_requests.id", ondelete="CASCADE"), primary_key=True),
    Column("document_id", ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True),
)


class ChangeRequest(Base):
    """ECR 工程變更申請：說明為什麼要改、影響哪些文件，核准後才開 ECN。"""

    __tablename__ = "change_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str | None] = mapped_column(String(20), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(255))
    reason: Mapped[str] = mapped_column(Text, default="")
    description: Mapped[str] = mapped_column(Text, default="")
    # P106 設計變更單：變更前、變更後
    before_text: Mapped[str] = mapped_column(Text, default="", server_default="")
    after_text: Mapped[str] = mapped_column(Text, default="", server_default="")
    priority: Mapped[str] = mapped_column(String(16), default="normal")  # low / normal / high / urgent
    status: Mapped[ECRStatus] = mapped_column(_enum(ECRStatus), default=ECRStatus.draft, index=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id"), index=True)
    raised_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    # 送審時凍結的變更影響清單（P22）
    impact_snapshot: Mapped[dict | None] = mapped_column(JSON)
    impact_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # P90 AI 影響分析：套用後的摘要 {level, text, areas:[{area, text, refs}]} 與變更檢查清單
    ai_summary: Mapped[dict | None] = mapped_column(JSON)
    checklist: Mapped[list | None] = mapped_column(JSON)

    project: Mapped[Project | None] = relationship()
    raised_by: Mapped[User] = relationship()
    documents: Mapped[list[Document]] = relationship(secondary=ecr_documents, order_by=Document.id)
    notices: Mapped[list["ChangeNotice"]] = relationship(back_populates="ecr", order_by="ChangeNotice.id")


class ECNStatus(str, enum.Enum):
    open = "open"  # 進行中：文件已開新版次，等待修改與送審
    closed = "closed"  # 結案：所有文件的新版次都已發行


class ChangeNotice(Base):
    """ECN 工程變更通知：執行後受影響文件開新版次，新版次全部發行後自動結案。"""

    __tablename__ = "change_notices"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str | None] = mapped_column(String(20), unique=True, index=True)
    ecr_id: Mapped[int | None] = mapped_column(ForeignKey("change_requests.id"), index=True)
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[ECNStatus] = mapped_column(_enum(ECNStatus), default=ECNStatus.open, index=True)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    disposition_done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # 舊版處置全部完成（P44）

    ecr: Mapped[ChangeRequest | None] = relationship(back_populates="notices")
    created_by: Mapped[User] = relationship()
    items: Mapped[list["ChangeNoticeItem"]] = relationship(
        back_populates="ecn", order_by="ChangeNoticeItem.id", cascade="all, delete-orphan"
    )


class ChangeNoticeItem(Base):
    __tablename__ = "change_notice_items"
    __table_args__ = (UniqueConstraint("ecn_id", "document_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    ecn_id: Mapped[int] = mapped_column(ForeignKey("change_notices.id"), index=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), index=True)
    from_revision: Mapped[str] = mapped_column(String(8), default="")
    to_version_id: Mapped[int | None] = mapped_column(ForeignKey("document_versions.id"))
    # 生效點（P44）：immediate / use_up / date / serial / next_order
    effectivity: Mapped[str] = mapped_column(String(16), default="immediate", server_default="immediate")
    effective_date: Mapped[date | None] = mapped_column(Date)
    effective_serial: Mapped[str] = mapped_column(String(64), default="", server_default="")
    effectivity_note: Mapped[str] = mapped_column(Text, default="", server_default="")
    effective_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    effectivity_set_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # 有人設定過生效點

    ecn: Mapped[ChangeNotice] = relationship(back_populates="items")
    document: Mapped[Document] = relationship()
    to_version: Mapped[DocumentVersion | None] = relationship(foreign_keys=[to_version_id])
    dispositions: Mapped[list["EcnDisposition"]] = relationship(
        back_populates="ecn_item", order_by="EcnDisposition.id", cascade="all, delete-orphan"
    )


class EcnDisposition(Base):
    """ECN 舊版處置（P44）：某地點的舊版零件數量與處置方式。"""

    __tablename__ = "ecn_dispositions"

    id: Mapped[int] = mapped_column(primary_key=True)
    ecn_item_id: Mapped[int] = mapped_column(ForeignKey("change_notice_items.id", ondelete="CASCADE"), index=True)
    location: Mapped[str] = mapped_column(String(16))  # stock / wip / vendor / shipped
    action: Mapped[str] = mapped_column(String(16))  # use_as_is / rework / scrap / return / retrofit
    qty: Mapped[float] = mapped_column(Float, default=0)
    unit_cost: Mapped[float | None] = mapped_column(Float)
    extra_cost: Mapped[float | None] = mapped_column(Float)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    due_date: Mapped[date | None] = mapped_column(Date, index=True)
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    done_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    note: Mapped[str] = mapped_column(Text, default="", server_default="")
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    ecn_item: Mapped[ChangeNoticeItem] = relationship(back_populates="dispositions")
    owner: Mapped[User | None] = relationship(foreign_keys=[owner_id])
    done_by: Mapped[User | None] = relationship(foreign_keys=[done_by_id])


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    title: Mapped[str] = mapped_column(String(255))
    body: Mapped[str] = mapped_column(Text, default="")
    link: Mapped[str] = mapped_column(String(255), default="")
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


# ---------------------------------------------------------------- P4：BOM 與 ERP API


class BomLine(Base):
    """組立某個版本的 BOM 行。子件指向文件或外購件（不指定版本，查詢時取最新發行版）；
    都對應不到時保留原始料號與名稱，標成「未對應」。"""

    __tablename__ = "bom_lines"

    id: Mapped[int] = mapped_column(primary_key=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("document_versions.id", ondelete="CASCADE"), index=True)
    line_no: Mapped[int] = mapped_column(Integer)
    find_no: Mapped[str] = mapped_column(String(20), default="")  # 項次
    quantity: Mapped[float] = mapped_column(Float, default=1)
    unit: Mapped[str] = mapped_column(String(16), default="PCS")
    child_document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id"), index=True)
    child_part_id: Mapped[int | None] = mapped_column(ForeignKey("purchased_parts.id"), index=True)
    raw_number: Mapped[str] = mapped_column(String(64), default="")
    raw_name: Mapped[str] = mapped_column(String(255), default="")
    file_name: Mapped[str] = mapped_column(String(255), default="", server_default="")  # P103：組合件實際參照的檔名（CAD Worker 讀取）
    note: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(16), default="manual")

    version: Mapped[DocumentVersion] = relationship(back_populates="bom_lines")
    child_document: Mapped[Document | None] = relationship(foreign_keys=[child_document_id])
    child_part: Mapped[PurchasedPart | None] = relationship()


class ApiKey(Base):
    """給 ERP 等外部系統使用的唯讀 API 金鑰；資料庫只存 SHA-256。"""

    __tablename__ = "api_keys"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    prefix: Mapped[str] = mapped_column(String(16), index=True)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    is_active: Mapped[bool] = mapped_column(default=True)
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 用途：erp（唯讀查詢）、cad_worker（Windows CAD Worker 領工作、回寫結果）
    scopes: Mapped[list] = mapped_column(JSON, default=lambda: ["erp"])

    created_by: Mapped[User] = relationship()


# ---------------------------------------------------------------- P5：AI 輔助


class SystemSetting(Base):
    """管理員在網頁修改的系統設定（目前用於 AI 設定）。金鑰不存這裡，一律放環境變數。"""

    __tablename__ = "system_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class LoginAttempt(Base):
    """登入失敗紀錄：短時間內失敗太多次就暫停該帳號或 IP 登入。"""

    __tablename__ = "login_attempts"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), index=True)
    ip: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class DocChunk(Base):
    """全文索引的段落：問答與送審前檢查共用。向量（選用）以 float32 bytes 存放。"""

    __tablename__ = "doc_chunks"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("document_versions.id", ondelete="CASCADE"), index=True)
    page: Mapped[int] = mapped_column(Integer, default=0)  # 1 起算；沒有頁的格式為 0
    seq: Mapped[int] = mapped_column(Integer, default=0)
    text: Mapped[str] = mapped_column(Text)
    search_text: Mapped[str] = mapped_column(Text, default="")  # P107：統一寫法後的標題與內文、型號詞；空的表示還沒更新，先用原文找
    embedding: Mapped[bytes | None] = mapped_column(LargeBinary)
    embed_model: Mapped[str] = mapped_column(String(100), default="")

    document: Mapped[Document] = relationship()
    version: Mapped[DocumentVersion] = relationship()


class VersionPage(Base):
    """版本檔案的每頁文字（P12）。PDF 頁碼從 1 起算，其他格式為 0；ocr 表示這頁是辨識出來的。"""

    __tablename__ = "version_pages"

    id: Mapped[int] = mapped_column(primary_key=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("document_versions.id", ondelete="CASCADE"), index=True)
    page: Mapped[int] = mapped_column(Integer, default=0)
    text: Mapped[str] = mapped_column(Text, default="")
    ocr: Mapped[bool] = mapped_column(default=False)

    version: Mapped[DocumentVersion] = relationship(back_populates="pages")


class SuggestionStatus(str, enum.Enum):
    pending = "pending"
    accepted = "accepted"
    rejected = "rejected"


class AiSuggestion(Base):
    """AI 建議：人工按「套用」才寫入正式欄位。"""

    __tablename__ = "ai_suggestions"

    id: Mapped[int] = mapped_column(primary_key=True)
    target_type: Mapped[str] = mapped_column(String(16), index=True)  # document / part
    target_id: Mapped[int] = mapped_column(Integer, index=True)
    version_id: Mapped[int | None] = mapped_column(ForeignKey("document_versions.id", ondelete="SET NULL"))
    field: Mapped[str] = mapped_column(String(100))  # title / attr:材質 / manufacturer / spec:內徑 …
    label: Mapped[str] = mapped_column(String(100))
    value: Mapped[str] = mapped_column(Text)
    current_value: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[SuggestionStatus] = mapped_column(_enum(SuggestionStatus), default=SuggestionStatus.pending, index=True)
    provider: Mapped[str] = mapped_column(String(32), default="")
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    created_by: Mapped[User | None] = relationship(foreign_keys=[created_by_id])
    decided_by: Mapped[User | None] = relationship(foreign_keys=[decided_by_id])


class AiRequest(Base):
    """AI 使用紀錄：用量統計與除錯。"""

    __tablename__ = "ai_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    feature: Mapped[str] = mapped_column(String(32), index=True)  # ask / extract / ecn_summary / precheck / embed
    provider: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(100), default="")
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    ok: Mapped[bool] = mapped_column(default=True)
    error: Mapped[str] = mapped_column(Text, default="")
    data: Mapped[list | None] = mapped_column(JSON)  # P107：送出的資料類別（services/ai/policy.py）
    cloud: Mapped[bool | None] = mapped_column()  # 有沒有送到公司外面；舊紀錄為空
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

    user: Mapped[User | None] = relationship()


class AiConversation(Base):
    """AI 助理的對話（P107）。只有本人看得到。"""

    __tablename__ = "ai_conversations"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(100), default="")
    # 從哪一筆資料開始問：document / project / ecr / quality；空的是一般提問
    target_type: Mapped[str] = mapped_column(String(16), default="")
    target_id: Mapped[int | None] = mapped_column(Integer)
    scope: Mapped[dict] = mapped_column(JSON, default=dict)  # types、project_id、open_only、prefer
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

    user: Mapped[User] = relationship()
    turns: Mapped[list["AiTurn"]] = relationship(back_populates="conversation", cascade="all, delete-orphan", order_by="AiTurn.id")


class AiTurn(Base):
    """對話中的一問一答。"""

    __tablename__ = "ai_turns"
    __table_args__ = (UniqueConstraint("conversation_id", "request_id", name="uq_ai_turn_request"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("ai_conversations.id", ondelete="CASCADE"), index=True)
    request_id: Mapped[str] = mapped_column(String(64))  # 前端產生，重複送出時回傳同一則
    question: Mapped[str] = mapped_column(Text)
    prefer: Mapped[str] = mapped_column(String(8), default="auto")  # auto / local / cloud
    images: Mapped[list] = mapped_column(JSON, default=list)  # 看圖：version_id、page、box（比例座標）
    status: Mapped[str] = mapped_column(String(12), default="queued", index=True)  # queued / running / done / error / cancelled
    stage: Mapped[str] = mapped_column(String(12), default="")  # search / answer
    answer: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str] = mapped_column(Text, default="")
    notice: Mapped[str] = mapped_column(Text, default="")  # 例如：幾筆資料依設定沒有送雲端
    sources: Mapped[list] = mapped_column(JSON, default=list)
    cited: Mapped[list] = mapped_column(JSON, default=list)
    data: Mapped[list] = mapped_column(JSON, default=list)  # 這一則用到的資料類別
    checks: Mapped[list] = mapped_column(JSON, default=list)  # 來源找不到的數字與型號
    manual: Mapped[dict | None] = mapped_column(JSON)
    provider: Mapped[str] = mapped_column(String(32), default="")
    model: Mapped[str] = mapped_column(String(100), default="")
    cloud: Mapped[bool] = mapped_column(default=False)
    rating: Mapped[str] = mapped_column(String(8), default="")  # good / bad
    report_note: Mapped[str] = mapped_column(Text, default="")
    reported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    report_done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # 主管處理完
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    beat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)  # 處理中會持續更新，停太久視為中斷
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    conversation: Mapped[AiConversation] = relationship(back_populates="turns")


class GeometrySignature(Base):
    """3D 外形特徵（相似件搜尋）：STL 由伺服器計算，STEP 由瀏覽器檢視器計算後回寫。"""

    __tablename__ = "geometry_signatures"

    file_id: Mapped[int] = mapped_column(ForeignKey("file_objects.id", ondelete="CASCADE"), primary_key=True)
    dims: Mapped[list] = mapped_column(JSON)  # 由大到小排序的外框尺寸
    volume: Mapped[float] = mapped_column(Float, default=0)
    area: Mapped[float] = mapped_column(Float, default=0)
    d2: Mapped[list] = mapped_column(JSON)  # 32 格正規化形狀分布
    source: Mapped[str] = mapped_column(String(16), default="server")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ---------------------------------------------------------------- P6：CAD Worker


class CadJobStatus(str, enum.Enum):
    pending = "pending"  # 等待 Worker 領取
    running = "running"  # Worker 處理中（有租約）
    done = "done"
    failed = "failed"  # 超過重試次數


class CadJob(Base):
    """CAD 原檔的轉檔工作：Windows CAD Worker 領取後讀 BOM、屬性並轉出預覽檔。"""

    __tablename__ = "cad_jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("document_versions.id", ondelete="CASCADE"), index=True)
    file_id: Mapped[int] = mapped_column(ForeignKey("file_objects.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # sw_part / sw_assembly / sw_drawing / dwg
    status: Mapped[CadJobStatus] = mapped_column(_enum(CadJobStatus), default=CadJobStatus.pending, index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    worker_name: Mapped[str] = mapped_column(String(100), default="")
    error: Mapped[str] = mapped_column(Text, default="")
    # Worker 回傳的 BOM 與屬性；同內容的檔案再次上傳時直接套用，不必重新轉檔
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    version: Mapped[DocumentVersion] = relationship(back_populates="cad_jobs")
    file: Mapped[FileObject] = relationship()


class Rendition(Base):
    """原檔的衍生檔（CAD Worker 轉出的 PDF、STEP、STL、PNG）；以原檔內容（file_id）為單位，同內容共用。"""

    __tablename__ = "renditions"
    __table_args__ = (UniqueConstraint("file_id", "kind", name="uq_renditions_file_kind"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    file_id: Mapped[int] = mapped_column(ForeignKey("file_objects.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(8))  # pdf / step / stl / png
    rendition_file_id: Mapped[int] = mapped_column(ForeignKey("file_objects.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    rendition_file: Mapped[FileObject] = relationship(foreign_keys=[rendition_file_id])


class Deliverable(Base):
    """專案交付項目（P16）：一張預定要交的圖面或文件。連結的文件發行即視為完成。"""

    __tablename__ = "deliverables"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    sort: Mapped[int] = mapped_column(default=0)
    milestone: Mapped[str] = mapped_column(String(100), default="")  # 階段，例如「細部設計」
    doc_number: Mapped[str] = mapped_column(String(64), default="", index=True)  # 預定編號，可空白
    doc_type: Mapped[DocType | None] = mapped_column(_enum(DocType))
    title: Mapped[str] = mapped_column(String(255))
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    start_date: Mapped[date | None] = mapped_column(Date)  # 預定開始日（P18 時程圖）
    due_date: Mapped[date | None] = mapped_column(Date)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), index=True)
    waived: Mapped[bool] = mapped_column(default=False, server_default=false())  # 不需交付
    note: Mapped[str] = mapped_column(Text, default="")
    # 提醒去重：最後一次送出的提醒種類（due_soon／overdue／overdue_weekly）與日期
    reminded_stage: Mapped[str] = mapped_column(String(16), default="", server_default="")
    reminded_on: Mapped[date | None] = mapped_column(Date)
    # P105：歸在哪項工作下（專案進度只算一次）
    task_id: Mapped[int | None] = mapped_column(ForeignKey("work_tasks.id", name="fk_deliverables_task_id", ondelete="SET NULL"), index=True)
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    project: Mapped[Project] = relationship()
    owner: Mapped[User | None] = relationship(foreign_keys=[owner_id])
    document: Mapped["Document | None"] = relationship()
    task: Mapped["WorkTask | None"] = relationship(back_populates="deliverables")


# ---------------------------------------------------------------- P105：工作派工


work_task_members = Table(
    "work_task_members",
    Base.metadata,
    Column("task_id", ForeignKey("work_tasks.id", ondelete="CASCADE"), primary_key=True),
    Column("user_id", ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
)

work_task_dependencies = Table(
    "work_task_dependencies",
    Base.metadata,
    Column("task_id", ForeignKey("work_tasks.id", ondelete="CASCADE"), primary_key=True),
    Column("depends_on_id", ForeignKey("work_tasks.id", ondelete="CASCADE"), primary_key=True),
)


class WorkTask(Base):
    """一項工作（P105）。連結圖面或交付項目時狀態由圖面推算，status 只存人工回報的部分。"""

    __tablename__ = "work_tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    stage: Mapped[str] = mapped_column(String(100), default="")  # 專案階段名稱，和交付項目用同一套（project_milestones.name）
    title: Mapped[str] = mapped_column(String(255))
    note: Mapped[str] = mapped_column(Text, default="")
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    assigned_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    start_date: Mapped[date | None] = mapped_column(Date)
    due_date: Mapped[date | None] = mapped_column(Date, index=True)
    hours: Mapped[float | None] = mapped_column(Float)  # 預估工時
    priority: Mapped[str] = mapped_column(String(8), default="normal")  # high／normal／low
    status: Mapped[str] = mapped_column(String(16), default="not_started")  # not_started／in_progress／done／cancelled
    blocked: Mapped[str] = mapped_column(Text, default="")  # 卡住原因，空白 = 沒有卡住
    blocked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # P109：業務退回的原因。圖面已全部發行也算進行中，負責人重新按「完成」才結束
    rework: Mapped[str] = mapped_column(Text, default="", server_default="")
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reminded_stage: Mapped[str] = mapped_column(String(16), default="", server_default="")
    reminded_on: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    project: Mapped[Project | None] = relationship()
    owner: Mapped[User] = relationship(foreign_keys=[owner_id])
    assigned_by: Mapped[User] = relationship(foreign_keys=[assigned_by_id])
    request: Mapped["SalesRequest | None"] = relationship(back_populates="task", uselist=False)
    members: Mapped[list[User]] = relationship(secondary=work_task_members, order_by=User.id)
    documents: Mapped[list["WorkTaskDocument"]] = relationship(
        back_populates="task", order_by="WorkTaskDocument.id", cascade="all, delete-orphan"
    )
    deliverables: Mapped[list[Deliverable]] = relationship(back_populates="task", order_by=Deliverable.sort)
    files: Mapped[list["WorkTaskFile"]] = relationship(back_populates="task", order_by="WorkTaskFile.id", cascade="all, delete-orphan")
    depends_on: Mapped[list["WorkTask"]] = relationship(
        secondary=work_task_dependencies,
        primaryjoin=lambda: WorkTask.id == work_task_dependencies.c.task_id,
        secondaryjoin=lambda: WorkTask.id == work_task_dependencies.c.depends_on_id,
        order_by=lambda: WorkTask.id,
        backref=backref("successors", order_by=lambda: WorkTask.id),
    )


class WorkTaskDocument(Base):
    """工作連結的圖面。連結時已發行的圖面視為要改版：版本 id 大於 baseline 的發行才算完成。"""

    __tablename__ = "work_task_documents"
    __table_args__ = (UniqueConstraint("task_id", "document_id", name="uq_work_task_document"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("work_tasks.id", ondelete="CASCADE"), index=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    baseline_version_id: Mapped[int | None] = mapped_column(Integer)  # 連結當時的最新發行版（不設外鍵，只用來比大小）
    reference: Mapped[bool] = mapped_column(default=False, server_default=false())  # 僅參考，不影響工作狀態

    task: Mapped[WorkTask] = relationship(back_populates="documents")
    document: Mapped["Document"] = relationship()


class WorkTaskFile(Base):
    """工作附件（P108）：照片、報價單、會議紀錄等參考資料。圖面請連結文件庫，不要放在這裡。"""

    __tablename__ = "work_task_files"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("work_tasks.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(255))
    name: Mapped[str] = mapped_column(String(255))
    ctype: Mapped[str] = mapped_column(String(100), default="application/octet-stream")
    size: Mapped[int] = mapped_column(BigInteger, default=0)
    by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    task: Mapped[WorkTask] = relationship(back_populates="files")
    by: Mapped[User | None] = relationship()


class WorkTaskTemplate(Base):
    """工作範本：建立專案時一次帶入。items = [{stage, name, note, hours}]。"""

    __tablename__ = "work_task_templates"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    items: Mapped[list] = mapped_column(JSON, default=list)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Recipient(Base):
    """發圖收件單位通訊錄（P17）：客戶、製造廠、協力廠等。"""

    __tablename__ = "recipients"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    contact: Mapped[str] = mapped_column(String(100), default="")
    email: Mapped[str] = mapped_column(String(200), default="")
    phone: Mapped[str] = mapped_column(String(50), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    is_active: Mapped[bool] = mapped_column(default=True, server_default=true())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TransmittalPurpose(str, enum.Enum):
    for_approval = "for_approval"  # 送審核可
    for_construction = "for_construction"  # 製造／加工
    for_reference = "for_reference"  # 參考
    for_quotation = "for_quotation"  # 報價


class TransmittalStatus(str, enum.Enum):
    draft = "draft"
    issued = "issued"
    replied = "replied"
    cancelled = "cancelled"


class Transmittal(Base):
    """發圖單（P17）：正式登記發給外部單位的文件與版次，以及對方的回覆。"""

    __tablename__ = "transmittals"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(32), default="", index=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), index=True)
    recipient_id: Mapped[int | None] = mapped_column(ForeignKey("recipients.id"), index=True)
    # 收件人快照：日後改通訊錄不影響已發出的單
    recipient_name: Mapped[str] = mapped_column(String(200), default="")
    recipient_contact: Mapped[str] = mapped_column(String(100), default="")
    purpose: Mapped[TransmittalPurpose] = mapped_column(_enum(TransmittalPurpose))
    subject: Mapped[str] = mapped_column(String(255), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    file_format: Mapped[str] = mapped_column(String(16), default="pdf")  # pdf / original / both
    stamp: Mapped[bool] = mapped_column(default=True, server_default=true())
    reply_due: Mapped[date | None] = mapped_column(Date)
    status: Mapped[TransmittalStatus] = mapped_column(_enum(TransmittalStatus), default=TransmittalStatus.draft, index=True)
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    issued_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    reply_code: Mapped[str] = mapped_column(String(4), default="", server_default="")  # A/B/C/D
    reply_on: Mapped[date | None] = mapped_column(Date)
    reply_note: Mapped[str] = mapped_column(Text, default="")
    reply_file_id: Mapped[int | None] = mapped_column(ForeignKey("file_objects.id"))
    reply_filename: Mapped[str] = mapped_column(String(255), default="", server_default="")
    replied_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    cancel_reason: Mapped[str] = mapped_column(Text, default="")
    reminded_on: Mapped[date | None] = mapped_column(Date)
    # 依哪張 ECN 重發（P22）
    ecn_id: Mapped[int | None] = mapped_column(ForeignKey("change_notices.id", ondelete="SET NULL"), index=True)
    # 廠商入口（P29）：專屬連結、開啟、簽收與線上回覆
    portal_token: Mapped[str | None] = mapped_column(String(32), unique=True)
    portal_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    portal_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    portal_opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_name: Mapped[str] = mapped_column(String(100), default="", server_default="")
    reply_source: Mapped[str] = mapped_column(String(16), default="internal", server_default="internal")  # internal / portal
    reply_name: Mapped[str] = mapped_column(String(100), default="", server_default="")
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    project: Mapped[Project | None] = relationship()
    recipient: Mapped[Recipient | None] = relationship()
    issued_by: Mapped[User | None] = relationship(foreign_keys=[issued_by_id])
    replied_by: Mapped[User | None] = relationship(foreign_keys=[replied_by_id])
    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id])
    reply_file: Mapped[FileObject | None] = relationship()
    ecn: Mapped[ChangeNotice | None] = relationship()
    items: Mapped[list["TransmittalItem"]] = relationship(
        back_populates="transmittal", order_by="TransmittalItem.sort, TransmittalItem.id", cascade="all, delete-orphan"
    )


class TransmittalItem(Base):
    __tablename__ = "transmittal_items"
    __table_args__ = (UniqueConstraint("transmittal_id", "document_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    transmittal_id: Mapped[int] = mapped_column(ForeignKey("transmittals.id", ondelete="CASCADE"), index=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), index=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("document_versions.id"))
    copies: Mapped[int] = mapped_column(Integer, default=1)
    note: Mapped[str] = mapped_column(String(255), default="")
    sort: Mapped[int] = mapped_column(Integer, default=0)

    transmittal: Mapped[Transmittal] = relationship(back_populates="items")
    document: Mapped[Document] = relationship()
    version: Mapped[DocumentVersion] = relationship()


class ProjectMilestone(Base):
    """專案階段（P18）：時程圖上的階段列。和交付項目用名稱（deliverables.milestone）對應。"""

    __tablename__ = "project_milestones"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    sort: Mapped[int] = mapped_column(Integer, default=0)
    note: Mapped[str] = mapped_column(Text, default="")
    budget_hours: Mapped[float | None] = mapped_column(Float)  # P43：階段預算工時
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ---------------------------------------------------------------- P19：料號主檔與 ERP 同步


class ItemStatus(str, enum.Enum):
    draft = "draft"  # 草稿：圖面還沒發行，不送 ERP
    active = "active"  # 使用中
    inactive = "inactive"  # 停用


class Item(Base):
    """自製件料號。料號就是圖號主體（Document.doc_number），同編號的 3D 與 2D 都屬於這個料號。"""

    __tablename__ = "items"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200), index=True)
    spec: Mapped[str] = mapped_column(String(255), default="")
    material: Mapped[str] = mapped_column(String(100), default="")
    unit: Mapped[str] = mapped_column(String(16), default="PCS")
    category: Mapped[str] = mapped_column(String(100), default="")
    weight: Mapped[float | None] = mapped_column(Float)
    note: Mapped[str] = mapped_column(Text, default="")
    # P33：材質文字對到材料主檔時自動連結；熱處理、表面處理、自製件估價（TWD）
    material_id: Mapped[int | None] = mapped_column(ForeignKey("materials.id", ondelete="SET NULL"), index=True)
    heat_treatment: Mapped[str] = mapped_column(String(100), default="")
    surface_treatment: Mapped[str] = mapped_column(String(100), default="")
    unit_cost: Mapped[float | None] = mapped_column(Float)
    status: Mapped[ItemStatus] = mapped_column(_enum(ItemStatus), default=ItemStatus.draft, index=True)
    released_revision: Mapped[str] = mapped_column(String(8), default="")
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    # P41 標準件與共用件：normal 一般、preferred 優選、restricted 限用（新設計不要用，alt_number 是建議改用的料號）
    preference: Mapped[str] = mapped_column(String(16), default="normal", server_default="normal", index=True)
    preference_note: Mapped[str] = mapped_column(Text, default="", server_default="")
    alt_number: Mapped[str] = mapped_column(String(40), default="", server_default="")
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    # P49 相似零件搜尋：零件族與參數（{"D": 20, "L": 150}）
    family_id: Mapped[int | None] = mapped_column(ForeignKey("item_families.id", ondelete="SET NULL"), index=True)
    params: Mapped[dict | None] = mapped_column(JSON, default=dict)

    created_by: Mapped[User] = relationship()
    material_ref: Mapped["Material | None"] = relationship()
    family: Mapped["ItemFamily | None"] = relationship()


class ItemFamily(Base):
    """P49 零件族（軸、軸套、法蘭、平板……）。fields 是參數範本：
    [{"key": "D", "label": "外徑", "unit": "mm", "type": "number", "required": true, "bbox": 1},
     {"key": "KEY", "label": "鍵槽", "type": "select", "options": ["無", "單鍵槽"]}]
    bbox：由大到小的 3D 外框尺寸第幾個（0～2），用來從模型帶入。keywords：品名關鍵字（逗號分隔），用來建議零件族。
    """

    __tablename__ = "item_families"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text, default="")
    keywords: Mapped[str] = mapped_column(String(255), default="")
    fields: Mapped[list] = mapped_column(JSON, default=list)
    seq: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ErpOutbox(Base):
    """送往 ERP 的料號事件。id 同時是 ERP 拉取變更清單的游標；payload 是當下的完整資料快照。"""

    __tablename__ = "erp_outbox"

    id: Mapped[int] = mapped_column(primary_key=True)
    entity_type: Mapped[str] = mapped_column(String(16))  # item / part
    entity_id: Mapped[int] = mapped_column(Integer)
    number: Mapped[str] = mapped_column(String(40), index=True)
    event: Mapped[str] = mapped_column(String(32))  # item.upsert / item.inactivated
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    push_status: Mapped[str] = mapped_column(String(16), default="pending", index=True)  # pending/sent/failed/skipped
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str] = mapped_column(Text, default="")
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ack_status: Mapped[str] = mapped_column(String(16), default="")  # ok / error
    ack_message: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ---------------------------------------------------------------- P20：圖面審查意見（紅線標註）


class MarkupStatus(str, enum.Enum):
    open = "open"  # 待處理
    answered = "answered"  # 送審人已回覆或已修改，等審查人確認
    closed = "closed"  # 已結案
    rejected = "rejected"  # 不採納（也算結案）


class Markup(Base):
    """圖面上的一個標註＝一條審查意見。座標以頁面比例（0～1）表示，和轉圖解析度無關。"""

    __tablename__ = "markups"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), index=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("document_versions.id"), index=True)
    review_id: Mapped[int | None] = mapped_column(ForeignKey("review_requests.id"), index=True)
    page: Mapped[int] = mapped_column(Integer, default=0)
    kind: Mapped[str] = mapped_column(String(16))  # rect / cloud / arrow / line / text / pen
    geometry: Mapped[dict] = mapped_column(JSON, default=dict)
    color: Mapped[str] = mapped_column(String(16), default="#e5484d")
    comment: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[MarkupStatus] = mapped_column(_enum(MarkupStatus), default=MarkupStatus.open, index=True)
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    closed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    document: Mapped[Document] = relationship()
    version: Mapped[DocumentVersion] = relationship()
    author: Mapped[User] = relationship(foreign_keys=[author_id])
    closed_by: Mapped[User | None] = relationship(foreign_keys=[closed_by_id])
    replies: Mapped[list["MarkupReply"]] = relationship(
        back_populates="markup", order_by="MarkupReply.id", cascade="all, delete-orphan"
    )


class MarkupReply(Base):
    __tablename__ = "markup_replies"

    id: Mapped[int] = mapped_column(primary_key=True)
    markup_id: Mapped[int] = mapped_column(ForeignKey("markups.id", ondelete="CASCADE"), index=True)
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    text: Mapped[str] = mapped_column(Text, default="")
    action: Mapped[str] = mapped_column(String(16), default="comment")  # comment/answered/closed/rejected/reopened
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    markup: Mapped[Markup] = relationship(back_populates="replies")
    author: Mapped[User] = relationship()


# ---------------------------------------------------------------- P21：圖號申請與預約


class NumberRule(Base):
    """圖號編碼規則：由分段組成（固定文字、下拉選單、專案代碼、輸入、流水號）。"""

    __tablename__ = "number_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    doc_types: Mapped[list] = mapped_column(JSON, default=list)  # 空白＝所有類型
    segments: Mapped[list] = mapped_column(JSON, default=list)
    is_active: Mapped[bool] = mapped_column(default=True)
    sort: Mapped[int] = mapped_column(Integer, default=0)
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class NumberCounter(Base):
    """每個前綴組合（流水號以 {#} 表示）各自的下一個流水號。"""

    __tablename__ = "number_counters"
    __table_args__ = (UniqueConstraint("rule_id", "key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    rule_id: Mapped[int] = mapped_column(ForeignKey("number_rules.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(64))
    next_value: Mapped[int] = mapped_column(Integer, default=0)


class NumberStatus(str, enum.Enum):
    reserved = "reserved"  # 已預約（過期也維持預約，由管理員處理）
    used = "used"  # 已使用（有文件）
    released = "released"  # 管理員釋出，可以再申請
    void = "void"  # 作廢，不再發出


class NumberReservation(Base):
    """一個圖號（圖號主體）的申請紀錄。同一號碼同時只會有一筆 reserved／used。"""

    __tablename__ = "number_reservations"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(32), index=True)
    rule_id: Mapped[int | None] = mapped_column(ForeignKey("number_rules.id", ondelete="SET NULL"), index=True)
    key: Mapped[str] = mapped_column(String(64), default="")
    seq: Mapped[int | None] = mapped_column(Integer)
    doc_type: Mapped[DocType | None] = mapped_column(_enum(DocType))
    title: Mapped[str] = mapped_column(String(255), default="")
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), index=True)
    deliverable_id: Mapped[int | None] = mapped_column(ForeignKey("deliverables.id", ondelete="SET NULL"))
    note: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[NumberStatus] = mapped_column(_enum(NumberStatus), default=NumberStatus.reserved, index=True)
    reserved_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    reserved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    extend_count: Mapped[int] = mapped_column(Integer, default=0)
    reminded_stage: Mapped[str] = mapped_column(String(16), default="")  # soon / expired
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    used_document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    released_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    release_note: Mapped[str] = mapped_column(Text, default="")

    rule: Mapped[NumberRule | None] = relationship()
    project: Mapped[Project | None] = relationship()
    reserved_by: Mapped[User] = relationship(foreign_keys=[reserved_by_id])
    released_by: Mapped[User | None] = relationship(foreign_keys=[released_by_id])
    used_document: Mapped["Document | None"] = relationship()


# ---------------------------------------------------------------- P23：圖面標題欄自動檢查


class TitleblockCheck(Base):
    """一個版本的標題欄檢查結果：PDF 文字層／OCR 與系統圖號、版次、品名比對，必要時由 AI 補讀。"""

    __tablename__ = "titleblock_checks"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("document_versions.id", ondelete="CASCADE"), unique=True)
    # ok / mismatch / warning / no_text / unsupported / failed
    status: Mapped[str] = mapped_column(String(16), index=True)
    method: Mapped[str] = mapped_column(String(16), default="text")  # text / text+ai
    expected_number: Mapped[str] = mapped_column(String(64), default="")
    expected_title: Mapped[str] = mapped_column(String(255), default="")
    findings: Mapped[list] = mapped_column(JSON, default=list)
    ai_data: Mapped[dict | None] = mapped_column(JSON)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    ignored_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    ignored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ignore_reason: Mapped[str] = mapped_column(Text, default="")

    version: Mapped[DocumentVersion] = relationship(
        backref=backref("titleblock", uselist=False, cascade="all, delete-orphan", passive_deletes=True)
    )
    ignored_by: Mapped[User | None] = relationship()


class FieldReport(Base):
    """現場回報（P26）：現場人員掃描圖面 QR 碼後回報的圖面問題。"""

    __tablename__ = "field_reports"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str | None] = mapped_column(String(20), unique=True, index=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("document_versions.id", ondelete="CASCADE"))
    category: Mapped[str] = mapped_column(String(16), default="other")
    description: Mapped[str] = mapped_column(Text, default="")
    reporter_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    reporter_name: Mapped[str] = mapped_column(String(100), default="")
    reporter_company: Mapped[str] = mapped_column(String(100), default="")
    reporter_contact: Mapped[str] = mapped_column(String(200), default="")
    reporter_ip: Mapped[str] = mapped_column(String(64), default="")
    # open 待處理 / acknowledged 處理中 / resolved 已結案 / converted 已轉 ECR
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    ecr_id: Mapped[int | None] = mapped_column(ForeignKey("change_requests.id", ondelete="SET NULL"))
    resolution: Mapped[str] = mapped_column(Text, default="")
    resolved_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_response_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # 第一次處理（P28 統計用）
    machine_id: Mapped[int | None] = mapped_column(ForeignKey("machines.id", ondelete="SET NULL"), index=True)  # P45
    machine_serial_text: Mapped[str] = mapped_column(String(64), default="", server_default="")
    track_token: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    document: Mapped[Document] = relationship()
    version: Mapped[DocumentVersion] = relationship()
    reporter_user: Mapped[User | None] = relationship(foreign_keys=[reporter_user_id])
    assignee: Mapped[User | None] = relationship(foreign_keys=[assignee_id])
    resolved_by: Mapped[User | None] = relationship(foreign_keys=[resolved_by_id])
    ecr: Mapped["ChangeRequest | None"] = relationship()
    machine: Mapped["Machine | None"] = relationship()
    photos: Mapped[list["FieldReportPhoto"]] = relationship(
        back_populates="report", order_by="FieldReportPhoto.id", cascade="all, delete-orphan", passive_deletes=True
    )
    replies: Mapped[list["FieldReportReply"]] = relationship(
        back_populates="report", order_by="FieldReportReply.id", cascade="all, delete-orphan", passive_deletes=True
    )


class FieldReportPhoto(Base):
    __tablename__ = "field_report_photos"

    id: Mapped[int] = mapped_column(primary_key=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("field_reports.id", ondelete="CASCADE"), index=True)
    storage_key: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(64), default="image/jpeg")
    width: Mapped[int] = mapped_column(Integer, default=0)
    height: Mapped[int] = mapped_column(Integer, default=0)
    size: Mapped[int] = mapped_column(Integer, default=0)

    report: Mapped[FieldReport] = relationship(back_populates="photos")


class FieldReportReply(Base):
    __tablename__ = "field_report_replies"

    id: Mapped[int] = mapped_column(primary_key=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("field_reports.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    body: Mapped[str] = mapped_column(Text, default="")
    public: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    report: Mapped[FieldReport] = relationship(back_populates="replies")
    user: Mapped[User] = relationship()


# ---------------------------------------------------------------- P27：定期複審


class PeriodicReview(Base):
    """規範、表單、型錄的定期複審紀錄。result：valid 仍有效／revise 需改版。"""

    __tablename__ = "document_periodic_reviews"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    version_id: Mapped[int | None] = mapped_column(ForeignKey("document_versions.id", ondelete="SET NULL"))
    result: Mapped[str] = mapped_column(String(16))
    comment: Mapped[str] = mapped_column(Text, default="")
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

    document: Mapped[Document] = relationship()
    version: Mapped[DocumentVersion | None] = relationship()
    user: Mapped[User] = relationship()


# ---------------------------------------------------------------- P30：廠商送審


class Submittal(Base):
    """廠商送審項目：內部開立、廠商用專屬連結送件，主審給 A／B／C／D。

    status：waiting 等廠商送／reviewing 審查中／revise 待廠商修正／approved 結案／cancelled 作廢
    """

    __tablename__ = "submittals"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(32), default="", index=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), index=True)
    recipient_id: Mapped[int | None] = mapped_column(ForeignKey("recipients.id"), index=True)
    vendor_name: Mapped[str] = mapped_column(String(200), default="")
    vendor_contact: Mapped[str] = mapped_column(String(100), default="")
    title: Mapped[str] = mapped_column(String(255), default="")
    spec_ref: Mapped[str] = mapped_column(String(255), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    reviewer_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    due_date: Mapped[date | None] = mapped_column(Date)
    review_days: Mapped[int] = mapped_column(Integer, default=7)
    status: Mapped[str] = mapped_column(String(16), default="waiting", index=True)
    cancel_reason: Mapped[str] = mapped_column(Text, default="")
    portal_token: Mapped[str | None] = mapped_column(String(32), unique=True)
    portal_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    portal_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    portal_opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reminded_on: Mapped[date | None] = mapped_column(Date)
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    project: Mapped[Project | None] = relationship()
    recipient: Mapped[Recipient | None] = relationship()
    reviewer: Mapped[User | None] = relationship(foreign_keys=[reviewer_id])
    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id])
    rounds: Mapped[list["SubmittalRound"]] = relationship(
        back_populates="submittal", order_by="SubmittalRound.seq", cascade="all, delete-orphan"
    )
    co_reviewers: Mapped[list["SubmittalReviewer"]] = relationship(cascade="all, delete-orphan")


class SubmittalReviewer(Base):
    """會簽同仁：可留意見，不決定結果。"""

    __tablename__ = "submittal_reviewers"
    __table_args__ = (UniqueConstraint("submittal_id", "user_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    submittal_id: Mapped[int] = mapped_column(ForeignKey("submittals.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))

    user: Mapped[User] = relationship()


class SubmittalRound(Base):
    """廠商的一次送審（第 seq 次）與主審的結果。"""

    __tablename__ = "submittal_rounds"
    __table_args__ = (UniqueConstraint("submittal_id", "seq"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    submittal_id: Mapped[int] = mapped_column(ForeignKey("submittals.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    submitter_name: Mapped[str] = mapped_column(String(100), default="")
    submitter_note: Mapped[str] = mapped_column(Text, default="")
    submitter_ip: Mapped[str] = mapped_column(String(64), default="")
    review_due: Mapped[date | None] = mapped_column(Date)
    reminded_on: Mapped[date | None] = mapped_column(Date)
    code: Mapped[str] = mapped_column(String(4), default="")
    comment: Mapped[str] = mapped_column(Text, default="")
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    result_file_id: Mapped[int | None] = mapped_column(ForeignKey("file_objects.id"))
    result_filename: Mapped[str] = mapped_column(String(255), default="")

    submittal: Mapped[Submittal] = relationship(back_populates="rounds")
    decided_by: Mapped[User | None] = relationship()
    result_file: Mapped[FileObject | None] = relationship()
    files: Mapped[list["SubmittalFile"]] = relationship(order_by="SubmittalFile.id", cascade="all, delete-orphan")
    comments: Mapped[list["SubmittalComment"]] = relationship(order_by="SubmittalComment.id", cascade="all, delete-orphan")


class SubmittalFile(Base):
    __tablename__ = "submittal_files"

    id: Mapped[int] = mapped_column(primary_key=True)
    round_id: Mapped[int] = mapped_column(ForeignKey("submittal_rounds.id", ondelete="CASCADE"), index=True)
    file_id: Mapped[int] = mapped_column(ForeignKey("file_objects.id"))
    filename: Mapped[str] = mapped_column(String(255), default="")
    size: Mapped[int] = mapped_column(BigInteger, default=0)

    round: Mapped[SubmittalRound] = relationship(back_populates="files")
    file: Mapped[FileObject] = relationship()


class SubmittalComment(Base):
    """內部意見（主審、會簽）：廠商看不到。"""

    __tablename__ = "submittal_comments"

    id: Mapped[int] = mapped_column(primary_key=True)
    round_id: Mapped[int] = mapped_column(ForeignKey("submittal_rounds.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    body: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    user: Mapped[User] = relationship()


class PaperCopy(Base):
    """紙本圖登記（P31）：某一版發給某個持有者的若干份，或資料室正本（可借閱）。
    文件出新版或作廢時改為待回收，追蹤到已回收／已銷毀為止。"""

    __tablename__ = "paper_copies"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(32), default="", index=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), index=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("document_versions.id"))
    copies: Mapped[int] = mapped_column(Integer, default=1)
    holder_name: Mapped[str] = mapped_column(String(200), default="")
    holder_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    recipient_id: Mapped[int | None] = mapped_column(ForeignKey("recipients.id"))
    location: Mapped[str] = mapped_column(String(200), default="")
    kind: Mapped[str] = mapped_column(String(16), default="issued", index=True)  # issued / master
    transmittal_id: Mapped[int | None] = mapped_column(ForeignKey("transmittals.id", ondelete="SET NULL"), index=True)
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)
    recall_reason: Mapped[str] = mapped_column(String(32), default="")  # superseded / obsolete / transmittal_cancelled
    recalled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    recall_due: Mapped[date | None] = mapped_column(Date)
    returned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    returned_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    return_note: Mapped[str] = mapped_column(Text, default="")
    note: Mapped[str] = mapped_column(Text, default="")
    reminded_on: Mapped[date | None] = mapped_column(Date)
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    document: Mapped[Document] = relationship()
    version: Mapped[DocumentVersion] = relationship()
    holder_user: Mapped[User | None] = relationship(foreign_keys=[holder_user_id])
    recipient: Mapped[Recipient | None] = relationship()
    transmittal: Mapped[Transmittal | None] = relationship()
    returned_by: Mapped[User | None] = relationship(foreign_keys=[returned_by_id])
    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id])
    loans: Mapped[list["PaperLoan"]] = relationship(back_populates="copy", order_by="PaperLoan.id", cascade="all, delete-orphan")

    @property
    def open_loan(self) -> "PaperLoan | None":
        return next((x for x in self.loans if x.returned_at is None), None)


class PaperLoan(Base):
    """資料室正本借閱（P31）：同一份正本同時只能有一筆未歸還。"""

    __tablename__ = "paper_loans"

    id: Mapped[int] = mapped_column(primary_key=True)
    copy_id: Mapped[int] = mapped_column(ForeignKey("paper_copies.id", ondelete="CASCADE"), index=True)
    borrower_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    borrower_name: Mapped[str] = mapped_column(String(100), default="")
    borrowed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    due_on: Mapped[date] = mapped_column(Date)
    returned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    received_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    note: Mapped[str] = mapped_column(Text, default="")
    reminded_on: Mapped[date | None] = mapped_column(Date)
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))

    copy: Mapped[PaperCopy] = relationship(back_populates="loans")
    borrower_user: Mapped[User | None] = relationship(foreign_keys=[borrower_user_id])
    received_by: Mapped[User | None] = relationship(foreign_keys=[received_by_id])
    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id])

    @property
    def borrower_label(self) -> str:
        return self.borrower_user.display_name if self.borrower_user else self.borrower_name


lesson_documents = Table(
    "lesson_documents",
    Base.metadata,
    Column("lesson_id", ForeignKey("lessons.id", ondelete="CASCADE"), primary_key=True),
    Column("document_id", ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True, index=True),
)


class Lesson(Base):
    """設計經驗（P32）：現場回報、ECR、送審退回整理出的教訓，送審時提示設計人。"""

    __tablename__ = "lessons"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(32), default="", index=True)
    title: Mapped[str] = mapped_column(String(255), default="")
    problem: Mapped[str] = mapped_column(Text, default="")
    cause: Mapped[str] = mapped_column(Text, default="")
    recommendation: Mapped[str] = mapped_column(Text, default="")
    severity: Mapped[str] = mapped_column(String(16), default="important", index=True)  # info / important / critical
    tags: Mapped[list] = mapped_column(JSON, default=list)
    doc_types: Mapped[list] = mapped_column(JSON, default=list)  # 空白＝所有類型
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="SET NULL"))
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)  # active / archived
    source_type: Mapped[str] = mapped_column(String(16), default="manual")  # manual / field_report / ecr / submittal
    source_id: Mapped[int | None] = mapped_column(Integer)
    source_label: Mapped[str] = mapped_column(String(100), default="")
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    category: Mapped[Category | None] = relationship()
    project: Mapped[Project | None] = relationship()
    created_by: Mapped[User] = relationship()
    documents: Mapped[list[Document]] = relationship(secondary=lesson_documents, order_by=Document.id)


class Checklist(Base):
    """送審檢查表（P32）：依文件類型、類別、專案適用，送審時逐項勾選。"""

    __tablename__ = "checklists"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    doc_types: Mapped[list] = mapped_column(JSON, default=list)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="SET NULL"))
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"))
    is_active: Mapped[bool] = mapped_column(default=True, server_default=true())
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    category: Mapped[Category | None] = relationship()
    project: Mapped[Project | None] = relationship()
    created_by: Mapped[User] = relationship()
    items: Mapped[list["ChecklistItem"]] = relationship(order_by="ChecklistItem.sort, ChecklistItem.id", cascade="all, delete-orphan")


class ChecklistItem(Base):
    __tablename__ = "checklist_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    checklist_id: Mapped[int] = mapped_column(ForeignKey("checklists.id", ondelete="CASCADE"), index=True)
    sort: Mapped[int] = mapped_column(Integer, default=0)
    text: Mapped[str] = mapped_column(Text, default="")
    hint: Mapped[str] = mapped_column(Text, default="")  # 說明／判斷依據（P39）
    # 出現條件（P39）：空白＝一律；heat_treatment / surface_treatment / material / assembly / titleblock_issue
    condition: Mapped[str] = mapped_column(String(32), default="")


# ---------------------------------------------------------------- P33 材料主檔


class Material(Base):
    """公司標準材料：代號（料號材質欄填這個）、密度（g/cm³）與每公斤單價（估價用）。"""

    __tablename__ = "materials"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(100), default="")
    category: Mapped[str] = mapped_column(String(40), default="")
    density: Mapped[float] = mapped_column(Float)
    standard: Mapped[str] = mapped_column(String(100), default="")
    price_per_kg: Mapped[float | None] = mapped_column(Float)
    note: Mapped[str] = mapped_column(Text, default="")
    is_active: Mapped[bool] = mapped_column(default=True)
    # P54 機構計算用的強度資料（典型值）：降伏、抗拉 MPa；楊氏、剛性係數 GPa
    yield_strength: Mapped[float | None] = mapped_column(Float)
    tensile_strength: Mapped[float | None] = mapped_column(Float)
    elastic_modulus: Mapped[float | None] = mapped_column(Float)
    shear_modulus: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ProcessOption(Base):
    """熱處理（heat）與表面處理（surface）清單；每公斤單價選填。"""

    __tablename__ = "process_options"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), index=True)
    name: Mapped[str] = mapped_column(String(100))
    price_per_kg: Mapped[float | None] = mapped_column(Float)
    note: Mapped[str] = mapped_column(Text, default="")
    is_active: Mapped[bool] = mapped_column(default=True)
    sort: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    __table_args__ = (UniqueConstraint("kind", "name"),)


# ---------------------------------------------------------------- P34 設計計算書


class CalcSheet(Base):
    """計算書文件的計算資料：類別、摘要與關鍵結果（每份計算書一筆）。
    results = [{name, value, unit, criterion(>=、<=、空白), limit, ok}]，ok 由系統依判定方式計算。"""

    __tablename__ = "calc_sheets"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), unique=True, index=True)
    kind: Mapped[str] = mapped_column(String(16), default="other", index=True)
    summary: Mapped[str] = mapped_column(Text, default="")
    results: Mapped[list] = mapped_column(JSON, default=list)
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    document: Mapped[Document] = relationship()
    updated_by: Mapped[User | None] = relationship()


class CalcLink(Base):
    """計算書 ↔ 零件／組立。checked_revision 是確認當時被關聯文件的版次，跟目前版次不同就要重新確認。"""

    __tablename__ = "calc_links"
    __table_args__ = (UniqueConstraint("calc_document_id", "target_document_id", name="uq_calc_links_pair"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    calc_document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    target_document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    note: Mapped[str] = mapped_column(Text, default="")
    checked_revision: Mapped[str | None] = mapped_column(String(8))
    checked_calc_revision: Mapped[str | None] = mapped_column(String(8))
    checked_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    calc_document: Mapped[Document] = relationship(foreign_keys=[calc_document_id])
    target_document: Mapped[Document] = relationship(foreign_keys=[target_document_id])
    checked_by: Mapped[User | None] = relationship(foreign_keys=[checked_by_id])
    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id])


# ---------------------------------------------------------------- P36 設計審查會議


design_review_attendees = Table(
    "design_review_attendees",
    Base.metadata,
    Column("review_id", ForeignKey("design_reviews.id", ondelete="CASCADE"), primary_key=True),
    Column("user_id", ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True),
)


class DesignReview(Base):
    """設計審查會議（DR0 構想、DR1 基本設計、DR2 細部設計、DR3 試作檢討）。"""

    __tablename__ = "design_reviews"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(32), default="", index=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), index=True)
    stage: Mapped[str] = mapped_column(String(16), default="other", index=True)
    title: Mapped[str] = mapped_column(String(255), default="")
    held_on: Mapped[date | None] = mapped_column(Date)
    location: Mapped[str] = mapped_column(String(100), default="")
    chair_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    external_attendees: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="planned", index=True)
    conclusion: Mapped[str] = mapped_column(String(16), default="")
    minutes: Mapped[str] = mapped_column(Text, default="")
    # P91 AI 會前審查重點（套用後）：{text, focus:[{topic, text, refs}], questions:[{text, refs, asked}], by, at, review_id}
    ai_prep: Mapped[dict | None] = mapped_column(JSON)
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    project: Mapped[Project | None] = relationship()
    chair: Mapped[User | None] = relationship(foreign_keys=[chair_id])
    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id])
    attendees: Mapped[list[User]] = relationship(secondary=design_review_attendees, order_by="User.id")
    documents: Mapped[list["DesignReviewDocument"]] = relationship(
        back_populates="review", order_by="DesignReviewDocument.id", cascade="all, delete-orphan"
    )
    actions: Mapped[list["DesignReviewAction"]] = relationship(
        back_populates="review", order_by="DesignReviewAction.seq", cascade="all, delete-orphan"
    )


class DesignReviewDocument(Base):
    """會議審查的文件，記下審查當時的版次。"""

    __tablename__ = "design_review_documents"
    __table_args__ = (UniqueConstraint("review_id", "document_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    review_id: Mapped[int] = mapped_column(ForeignKey("design_reviews.id", ondelete="CASCADE"), index=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    revision: Mapped[str] = mapped_column(String(8), default="")

    review: Mapped[DesignReview] = relationship(back_populates="documents")
    document: Mapped[Document] = relationship()


class DesignReviewAction(Base):
    """會議待辦：負責人、期限；結案要填處理說明。"""

    __tablename__ = "design_review_actions"

    id: Mapped[int] = mapped_column(primary_key=True)
    review_id: Mapped[int] = mapped_column(ForeignKey("design_reviews.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer, default=1)
    title: Mapped[str] = mapped_column(String(255), default="")
    detail: Mapped[str] = mapped_column(Text, default="")
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    due_date: Mapped[date | None] = mapped_column(Date, index=True)
    severity: Mapped[str] = mapped_column(String(16), default="normal")
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), index=True)
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)
    resolution: Mapped[str] = mapped_column(Text, default="")
    closed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reminded_on: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    review: Mapped[DesignReview] = relationship(back_populates="actions")
    owner: Mapped[User | None] = relationship(foreign_keys=[owner_id])
    closed_by: Mapped[User | None] = relationship(foreign_keys=[closed_by_id])
    document: Mapped[Document | None] = relationship()


# ---------------------------------------------------------------- P37 首件檢驗


class Inspection(Base):
    """試作／首件／進料檢驗單：依文件某個版次逐項量測。"""

    __tablename__ = "inspections"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(32), default="", index=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("document_versions.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16), default="first_article", index=True)
    supplier: Mapped[str] = mapped_column(String(200), default="", index=True)
    lot_no: Mapped[str] = mapped_column(String(64), default="")
    quantity: Mapped[int | None] = mapped_column(Integer)
    sample_size: Mapped[int] = mapped_column(Integer, default=1)
    inspected_on: Mapped[date | None] = mapped_column(Date, index=True)
    inspector_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    # draft 檢驗中 / completed 已完成
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    # pass 合格 / conditional 特採 / fail 不合格；完成時才有
    result: Mapped[str] = mapped_column(String(16), default="", index=True)
    disposition: Mapped[str] = mapped_column(Text, default="")
    note: Mapped[str] = mapped_column(Text, default="")
    ecr_id: Mapped[int | None] = mapped_column(ForeignKey("change_requests.id", ondelete="SET NULL"))
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    completed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    document: Mapped[Document] = relationship()
    version: Mapped[DocumentVersion] = relationship()
    inspector: Mapped[User | None] = relationship(foreign_keys=[inspector_id])
    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id])
    completed_by: Mapped[User | None] = relationship(foreign_keys=[completed_by_id])
    ecr: Mapped["ChangeRequest | None"] = relationship()
    items: Mapped[list["InspectionItem"]] = relationship(
        back_populates="inspection", order_by="InspectionItem.seq", cascade="all, delete-orphan"
    )


class InspectionItem(Base):
    """檢驗項目：計量（公稱＋上下公差）或計數（ok／ng）；values 為各樣品量測值。"""

    __tablename__ = "inspection_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    inspection_id: Mapped[int] = mapped_column(ForeignKey("inspections.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer, default=1)
    balloon: Mapped[str] = mapped_column(String(16), default="")
    characteristic: Mapped[str] = mapped_column(String(200), default="")
    item_type: Mapped[str] = mapped_column(String(16), default="variable")
    nominal: Mapped[float | None] = mapped_column(Float)
    upper_tol: Mapped[float | None] = mapped_column(Float)
    lower_tol: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(16), default="mm")
    instrument: Mapped[str] = mapped_column(String(100), default="")
    gauge_id: Mapped[int | None] = mapped_column(ForeignKey("gauges.id", ondelete="SET NULL"), nullable=True, index=True)  # P79
    values: Mapped[list] = mapped_column(JSON, default=list)
    note: Mapped[str] = mapped_column(String(255), default="")

    inspection: Mapped[Inspection] = relationship(back_populates="items")


# ---------------------------------------------------------------- P38 公差疊加分析


class ToleranceStack(Base):
    """公差疊加分析：組立的一維尺寸鏈，計算最差狀況（WC）與統計法（RSS）。"""

    __tablename__ = "tolerance_stacks"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(32), default="", index=True)
    title: Mapped[str] = mapped_column(String(255), default="")
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    description: Mapped[str] = mapped_column(Text, default="")
    req_lower: Mapped[float | None] = mapped_column(Float)
    req_upper: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(16), default="mm")
    # P96：範本、熱膨脹溫度差、蒙地卡羅設定與結果、墊片分級、寫入的計算書
    template: Mapped[str] = mapped_column(String(32), default="")
    delta_t: Mapped[float | None] = mapped_column(Float)
    mc_runs: Mapped[int] = mapped_column(Integer, default=100000)
    mc_seed: Mapped[int] = mapped_column(Integer, default=1)
    mc_result: Mapped[dict | None] = mapped_column(JSON)
    shim: Mapped[dict | None] = mapped_column(JSON)
    calc_document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    # draft 編輯中 / confirmed 已確認
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    # pass 合格 / statistical 統計合格 / fail 不合格；確認時存下
    result: Mapped[str] = mapped_column(String(16), default="", index=True)
    confirmed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmed_revision: Mapped[str | None] = mapped_column(String(16))
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    document: Mapped[Document] = relationship(foreign_keys=[document_id])
    calc_document: Mapped[Document | None] = relationship(foreign_keys=[calc_document_id])
    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id])
    confirmed_by: Mapped[User | None] = relationship(foreign_keys=[confirmed_by_id])
    items: Mapped[list["ToleranceStackItem"]] = relationship(
        back_populates="stack", order_by="ToleranceStackItem.seq", cascade="all, delete-orphan"
    )


class ToleranceStackItem(Base):
    """尺寸鏈的一項：方向 ±1、公稱與上下公差；document 可空白（外購件或手填）。"""

    __tablename__ = "tolerance_stack_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    stack_id: Mapped[int] = mapped_column(ForeignKey("tolerance_stacks.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer, default=1)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), index=True)
    label: Mapped[str] = mapped_column(String(200), default="")
    balloon: Mapped[str] = mapped_column(String(16), default="")
    direction: Mapped[int] = mapped_column(Integer, default=1)
    nominal: Mapped[float | None] = mapped_column(Float)
    upper_tol: Mapped[float] = mapped_column(Float, default=0)
    lower_tol: Mapped[float] = mapped_column(Float, default=0)
    note: Mapped[str] = mapped_column(String(255), default="")
    # P96：kind＝dim 尺寸／gdt 幾何公差／general 一般公差；統計分佈與 Cpk；SPC 實績；調整項（墊片）；加工難度；線膨脹係數
    kind: Mapped[str] = mapped_column(String(12), default="dim")
    gdt_type: Mapped[str] = mapped_column(String(20), default="")
    gdt_value: Mapped[float | None] = mapped_column(Float)
    general_class: Mapped[str] = mapped_column(String(2), default="")
    dist: Mapped[str] = mapped_column(String(12), default="normal")
    cpk: Mapped[float] = mapped_column(Float, default=1.0)
    mean_shift: Mapped[float] = mapped_column(Float, default=0.0)
    spc_id: Mapped[int | None] = mapped_column(ForeignKey("spc_characteristics.id", ondelete="SET NULL"))
    adjust: Mapped[bool] = mapped_column(default=False, server_default=false())
    cost_grade: Mapped[int] = mapped_column(Integer, default=2)
    alpha: Mapped[float | None] = mapped_column(Float)
    confirmed_revision: Mapped[str | None] = mapped_column(String(16))

    stack: Mapped[ToleranceStack] = relationship(back_populates="items")
    document: Mapped[Document | None] = relationship()


# ---------------------------------------------------------------- P39 逐份自檢


class SelfCheck(Base):
    """一份文件的發行前自檢表；對應最新版本，版本更新後要同步並重新完成。"""

    __tablename__ = "self_checks"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), unique=True)
    version_id: Mapped[int | None] = mapped_column(ForeignKey("document_versions.id", ondelete="SET NULL"))
    # draft 填寫中 / done 已完成
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    completed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_request_id: Mapped[int | None] = mapped_column(ForeignKey("review_requests.id", ondelete="SET NULL"))
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    document: Mapped[Document] = relationship()
    version: Mapped[DocumentVersion | None] = relationship()
    completed_by: Mapped[User | None] = relationship(foreign_keys=[completed_by_id])
    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id])
    review_request: Mapped["ReviewRequest | None"] = relationship()
    items: Mapped[list["SelfCheckItem"]] = relationship(
        back_populates="self_check", order_by="SelfCheckItem.sort, SelfCheckItem.id", cascade="all, delete-orphan"
    )


class SelfCheckItem(Base):
    """自檢項目：符合／不適用／待修正，審核人可逐項確認或打回。"""

    __tablename__ = "self_check_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    self_check_id: Mapped[int] = mapped_column(ForeignKey("self_checks.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(32), default="")
    checklist_id: Mapped[int | None] = mapped_column(ForeignKey("checklists.id", ondelete="SET NULL"), index=True)
    checklist_item_id: Mapped[int | None] = mapped_column(ForeignKey("checklist_items.id", ondelete="SET NULL"), index=True)
    group: Mapped[str] = mapped_column(String(100), default="")
    text: Mapped[str] = mapped_column(Text, default="")
    hint: Mapped[str] = mapped_column(Text, default="")
    sort: Mapped[int] = mapped_column(Integer, default=0)
    # "" / ok 符合 / na 不適用 / fix 待修正
    result: Mapped[str] = mapped_column(String(8), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    # "" / accepted / rejected
    review_status: Mapped[str] = mapped_column(String(16), default="")
    review_note: Mapped[str] = mapped_column(Text, default="")
    reviewed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rejected_count: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    self_check: Mapped[SelfCheck] = relationship(back_populates="items")
    reviewed_by: Mapped[User | None] = relationship()


# ---------------------------------------------------------------- P40 DFMEA


class Fmea(Base):
    """設計失效模式與影響分析（DFMEA）：掛在一份組立或零件文件上，逐列評分 S／O／D 並追蹤對策。"""

    __tablename__ = "fmeas"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(32), default="", index=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    version_id: Mapped[int | None] = mapped_column(ForeignKey("document_versions.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(String(255), default="")
    scope: Mapped[str] = mapped_column(Text, default="")
    team: Mapped[str] = mapped_column(String(255), default="")
    # draft 編輯中 / active 已確認
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    confirmed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    needs_review: Mapped[bool] = mapped_column(default=False, server_default=false(), index=True)
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    document: Mapped[Document] = relationship()
    version: Mapped[DocumentVersion | None] = relationship()
    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id])
    confirmed_by: Mapped[User | None] = relationship(foreign_keys=[confirmed_by_id])
    rows: Mapped[list["FmeaRow"]] = relationship(
        back_populates="fmea", order_by="FmeaRow.sort, FmeaRow.id", cascade="all, delete-orphan"
    )


class FmeaRow(Base):
    """一列失效模式：項目或功能、失效模式、影響、原因、現行管制、S／O／D、AP 與對策。"""

    __tablename__ = "fmea_rows"

    id: Mapped[int] = mapped_column(primary_key=True)
    fmea_id: Mapped[int] = mapped_column(ForeignKey("fmeas.id", ondelete="CASCADE"), index=True)
    sort: Mapped[int] = mapped_column(Integer, default=0)
    item: Mapped[str] = mapped_column(String(255), default="")
    failure_mode: Mapped[str] = mapped_column(Text, default="")
    effect: Mapped[str] = mapped_column(Text, default="")
    severity: Mapped[int | None] = mapped_column(Integer)
    cause: Mapped[str] = mapped_column(Text, default="")
    prevention: Mapped[str] = mapped_column(Text, default="")
    occurrence: Mapped[int | None] = mapped_column(Integer)
    detection_ctrl: Mapped[str] = mapped_column(Text, default="")
    detection: Mapped[int | None] = mapped_column(Integer)
    ap: Mapped[str] = mapped_column(String(1), default="", index=True)
    rpn: Mapped[int | None] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(Text, default="")
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    due_date: Mapped[date | None] = mapped_column(Date)
    # "" 未指定 / open 進行中 / done 已完成 / cancelled 不採取
    action_status: Mapped[str] = mapped_column(String(16), default="", index=True)
    action_taken: Mapped[str] = mapped_column(Text, default="")
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reminded_on: Mapped[date | None] = mapped_column(Date)
    new_severity: Mapped[int | None] = mapped_column(Integer)
    new_occurrence: Mapped[int | None] = mapped_column(Integer)
    new_detection: Mapped[int | None] = mapped_column(Integer)
    new_ap: Mapped[str] = mapped_column(String(1), default="")
    new_rpn: Mapped[int | None] = mapped_column(Integer)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), index=True)
    lesson_id: Mapped[int | None] = mapped_column(ForeignKey("lessons.id", ondelete="SET NULL"))
    inspection_id: Mapped[int | None] = mapped_column(ForeignKey("inspections.id", ondelete="SET NULL"))

    fmea: Mapped[Fmea] = relationship(back_populates="rows")
    owner: Mapped[User | None] = relationship(foreign_keys=[owner_id])
    document: Mapped[Document | None] = relationship()
    lesson: Mapped["Lesson | None"] = relationship()
    inspection: Mapped["Inspection | None"] = relationship()


# ---------------------------------------------------------------- P41 標準件與共用件


class ReusePair(Base):
    """可能重複的兩個料號（同為自製件 item 或同為外購件 part）的處理紀錄。a 的 (kind, id) 一律小於 b。
    status：dismissed 不是重複、merged 已合併（keep 是保留的料號，另一個標成限用）。"""

    __tablename__ = "reuse_pairs"
    __table_args__ = (UniqueConstraint("a_kind", "a_id", "b_kind", "b_id", name="uq_reuse_pairs"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    a_kind: Mapped[str] = mapped_column(String(8))
    a_id: Mapped[int] = mapped_column(Integer)
    b_kind: Mapped[str] = mapped_column(String(8))
    b_id: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), index=True)
    keep_kind: Mapped[str] = mapped_column(String(8), default="")
    keep_id: Mapped[int | None] = mapped_column(Integer)
    note: Mapped[str] = mapped_column(Text, default="")
    decided_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    decided_by: Mapped[User] = relationship()


# ---------------------------------------------------------------- P42 設計規格書與需求追溯


class Requirement(Base):
    """專案的一條設計需求（客戶規格書或內部設計規格的一個條目）。
    criterion：>=、<=、range、=、text；revision 從 1 開始，已核定後改關鍵欄位就加 1，history 留修訂紀錄。"""

    __tablename__ = "requirements"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(32), default="", index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    code: Mapped[str] = mapped_column(String(64), default="", index=True)
    title: Mapped[str] = mapped_column(String(255), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[str] = mapped_column(String(32), default="其他", index=True)
    # must 必須 / should 應該 / nice 希望
    priority: Mapped[str] = mapped_column(String(16), default="must", index=True)
    criterion: Mapped[str] = mapped_column(String(8), default="text")
    target: Mapped[float | None] = mapped_column(Float)
    lower: Mapped[float | None] = mapped_column(Float)
    upper: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(20), default="")
    source: Mapped[str] = mapped_column(String(255), default="")
    source_document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    # draft 草稿 / active 已核定 / cancelled 取消
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    history: Mapped[list] = mapped_column(JSON, default=list)
    cancel_reason: Mapped[str] = mapped_column(Text, default="")
    approved_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    project: Mapped[Project] = relationship()
    source_document: Mapped[Document | None] = relationship()
    owner: Mapped[User | None] = relationship(foreign_keys=[owner_id])
    approved_by: Mapped[User | None] = relationship(foreign_keys=[approved_by_id])
    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id])
    links: Mapped[list["RequirementLink"]] = relationship(
        back_populates="requirement", order_by="RequirementLink.id", cascade="all, delete-orphan"
    )


class RequirementLink(Base):
    """需求 ↔ 實現文件（document）或驗證紀錄（calc 計算書文件、stack 公差分析、fmea、inspection 檢驗單）。
    target_id 不設外鍵：目標刪除後關聯保留，顯示「目標已刪除」。confirmed_revision 小於需求版次就是需重新確認。"""

    __tablename__ = "requirement_links"
    __table_args__ = (
        UniqueConstraint("requirement_id", "target_type", "target_id", "result_name", name="uq_requirement_links"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    requirement_id: Mapped[int] = mapped_column(ForeignKey("requirements.id", ondelete="CASCADE"), index=True)
    target_type: Mapped[str] = mapped_column(String(16), index=True)
    target_id: Mapped[int] = mapped_column(Integer, index=True)
    result_name: Mapped[str] = mapped_column(String(100), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    confirmed_revision: Mapped[int] = mapped_column(Integer, default=1)
    confirmed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    requirement: Mapped[Requirement] = relationship(back_populates="links")
    confirmed_by: Mapped[User | None] = relationship(foreign_keys=[confirmed_by_id])
    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id])


# ---------------------------------------------------------------- P43 設計工時與專案成本


class TimesheetEntry(Base):
    """一筆設計工時：誰、哪天、哪個專案、作業類別、幾小時；可選填文件、交付項目、ECN。"""

    __tablename__ = "timesheet_entries"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    work_date: Mapped[date] = mapped_column(Date, index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    activity: Mapped[str] = mapped_column(String(32), default="設計", index=True)
    hours: Mapped[float] = mapped_column(Float)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), index=True)
    deliverable_id: Mapped[int | None] = mapped_column(ForeignKey("deliverables.id", ondelete="SET NULL"), index=True)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("work_tasks.id", name="fk_timesheet_entries_task_id", ondelete="SET NULL"), index=True)
    change_notice_id: Mapped[int | None] = mapped_column(ForeignKey("change_notices.id", ondelete="SET NULL"), index=True)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    user: Mapped[User] = relationship()
    project: Mapped[Project] = relationship()
    document: Mapped[Document | None] = relationship()
    task: Mapped["WorkTask | None"] = relationship()
    deliverable: Mapped["Deliverable | None"] = relationship()
    change_notice: Mapped["ChangeNotice | None"] = relationship()


# ---------------------------------------------------------------- P45 機台序號履歷


class Machine(Base):
    """一台機台（序號）：機種（頂層組立）、客戶、出貨日；出貨時凍結實際組態。"""

    __tablename__ = "machines"

    id: Mapped[int] = mapped_column(primary_key=True)
    serial: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    model_document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), index=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), index=True)
    customer: Mapped[str] = mapped_column(String(100), default="", index=True)
    order_no: Mapped[str] = mapped_column(String(64), default="")
    order_id: Mapped[int | None] = mapped_column(  # P109：訂單編號等於藍單號時自動連結
        ForeignKey("sales_orders.id", name="fk_machines_order_id", ondelete="SET NULL"), index=True
    )
    site: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[str] = mapped_column(String(16), default="building", index=True)  # building / shipped / retired
    built_on: Mapped[date | None] = mapped_column(Date)
    shipped_on: Mapped[date | None] = mapped_column(Date, index=True)
    config_frozen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    config_as_of: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # 組態依哪個時間點的發行版
    options: Mapped[list] = mapped_column(JSON, default=list)  # P48：選到的選項（option_values.id）
    options_snapshot: Mapped[list] = mapped_column(JSON, default=list)  # 凍結時的配置快照（群組與選項的 code、名稱）
    # P77 保固：驗收日、個別覆寫的到期日與原因、已提醒的日期
    accepted_on: Mapped[date | None] = mapped_column(Date)
    warranty_until: Mapped[date | None] = mapped_column(Date)
    warranty_note: Mapped[str] = mapped_column(Text, default="", server_default="")
    warranty_reminded_on: Mapped[date | None] = mapped_column(Date)
    # P84 出貨文件語言：zh-TW / en / zh-CN；雙語＝外語與中文並列
    doc_lang: Mapped[str] = mapped_column(String(8), default="zh-TW", server_default="zh-TW")
    doc_bilingual: Mapped[bool] = mapped_column(default=False, server_default=false())
    note: Mapped[str] = mapped_column(Text, default="")
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    model_document: Mapped[Document] = relationship()
    project: Mapped[Project | None] = relationship()
    order: Mapped["SalesOrder | None"] = relationship(back_populates="machines")
    created_by: Mapped[User | None] = relationship()
    config_lines: Mapped[list["MachineConfigLine"]] = relationship(
        back_populates="machine", order_by="MachineConfigLine.seq", cascade="all, delete-orphan", passive_deletes=True
    )
    retrofits: Mapped[list["MachineRetrofit"]] = relationship(
        back_populates="machine", order_by="MachineRetrofit.id", cascade="all, delete-orphan", passive_deletes=True
    )


class MachineConfigLine(Base):
    """凍結的實際組態（as-built）一列：level 0 是頂層組立。"""

    __tablename__ = "machine_config_lines"

    id: Mapped[int] = mapped_column(primary_key=True)
    machine_id: Mapped[int] = mapped_column(ForeignKey("machines.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer, default=0)
    level: Mapped[int] = mapped_column(Integer, default=0)
    path: Mapped[str] = mapped_column(String(200), default="")
    find_no: Mapped[str] = mapped_column(String(20), default="")
    kind: Mapped[str] = mapped_column(String(16), default="document")  # document / part / unresolved
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), index=True)
    part_id: Mapped[int | None] = mapped_column(ForeignKey("purchased_parts.id", ondelete="SET NULL"), index=True)
    number: Mapped[str] = mapped_column(String(64), default="")
    name: Mapped[str] = mapped_column(String(255), default="")
    revision: Mapped[str | None] = mapped_column(String(8))
    original_revision: Mapped[str | None] = mapped_column(String(8))
    quantity: Mapped[float] = mapped_column(Float, default=1)
    total_quantity: Mapped[float] = mapped_column(Float, default=1)
    unit: Mapped[str] = mapped_column(String(16), default="PCS")
    replaced_by_ecn_id: Mapped[int | None] = mapped_column(ForeignKey("change_notices.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    machine: Mapped[Machine] = relationship(back_populates="config_lines")
    document: Mapped[Document | None] = relationship()
    part: Mapped["PurchasedPart | None"] = relationship()
    replaced_by_ecn: Mapped["ChangeNotice | None"] = relationship()


class MachineRetrofit(Base):
    """ECN 對已出貨機台的回收改裝追蹤：pending 待改裝、done 已改裝、not_needed 不需改裝。"""

    __tablename__ = "machine_retrofits"
    __table_args__ = (UniqueConstraint("machine_id", "ecn_item_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    machine_id: Mapped[int] = mapped_column(ForeignKey("machines.id", ondelete="CASCADE"), index=True)
    ecn_item_id: Mapped[int] = mapped_column(ForeignKey("change_notice_items.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    done_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    machine: Mapped[Machine] = relationship(back_populates="retrofits")
    ecn_item: Mapped[ChangeNoticeItem] = relationship()
    done_by: Mapped[User | None] = relationship()


# ---------------------------------------------------------------- P46 外購件停產與替代料


class PartAlternate(Base):
    """替代料：part（舊料）可以改用 alt_part。compatibility：drop_in 直接替換、form_fit 需改圖、verify 需驗證。"""

    __tablename__ = "part_alternates"
    __table_args__ = (UniqueConstraint("part_id", "alt_part_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    part_id: Mapped[int] = mapped_column(ForeignKey("purchased_parts.id", ondelete="CASCADE"), index=True)
    alt_part_id: Mapped[int] = mapped_column(ForeignKey("purchased_parts.id", ondelete="CASCADE"), index=True)
    compatibility: Mapped[str] = mapped_column(String(16), default="verify")
    note: Mapped[str] = mapped_column(Text, default="")
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    verified_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    part: Mapped[PurchasedPart] = relationship(foreign_keys=[part_id])
    alt_part: Mapped[PurchasedPart] = relationship(foreign_keys=[alt_part_id])
    verified_by: Mapped[User | None] = relationship(foreign_keys=[verified_by_id])
    created_by: Mapped[User | None] = relationship(foreign_keys=[created_by_id])


eol_case_ecns = Table(
    "eol_case_ecns",
    Base.metadata,
    Column("case_id", ForeignKey("eol_cases.id", ondelete="CASCADE"), primary_key=True),
    Column("ecn_id", ForeignKey("change_notices.id", ondelete="CASCADE"), primary_key=True),
)


class EolCase(Base):
    """停產處理案：open 待處理、in_progress 處理中、closed 已結案。"""

    __tablename__ = "eol_cases"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(20), default="", index=True)
    part_id: Mapped[int] = mapped_column(ForeignKey("purchased_parts.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)
    decision: Mapped[str] = mapped_column(String(16), default="")  # replace / last_buy / redesign / keep
    alt_part_id: Mapped[int | None] = mapped_column(ForeignKey("purchased_parts.id", ondelete="SET NULL"))
    last_buy_qty: Mapped[float | None] = mapped_column(Float)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    due_date: Mapped[date | None] = mapped_column(Date, index=True)
    note: Mapped[str] = mapped_column(Text, default="")
    reminded_stage: Mapped[str] = mapped_column(String(16), default="")  # 90 / 30 / overdue（實際天數依設定）
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    part: Mapped[PurchasedPart] = relationship(foreign_keys=[part_id])
    alt_part: Mapped[PurchasedPart | None] = relationship(foreign_keys=[alt_part_id])
    owner: Mapped[User | None] = relationship(foreign_keys=[owner_id])
    closed_by: Mapped[User | None] = relationship(foreign_keys=[closed_by_id])
    created_by: Mapped[User | None] = relationship(foreign_keys=[created_by_id])
    ecns: Mapped[list["ChangeNotice"]] = relationship(secondary=eol_case_ecns, order_by="ChangeNotice.id")


# ---------------------------------------------------------------- P47 機台備品清單


class SpareDef(Base):
    """機種（頂層組立）的建議備品：document（零件）或 part（外購件）擇一。
    category：wear 易損件、critical 關鍵備品、consumable 消耗品；qty_mode：fixed 每台固定、ratio 裝用量 × 比例（進位）。"""

    __tablename__ = "spare_defs"

    id: Mapped[int] = mapped_column(primary_key=True)
    model_document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    part_id: Mapped[int | None] = mapped_column(ForeignKey("purchased_parts.id", ondelete="CASCADE"), index=True)
    category: Mapped[str] = mapped_column(String(16), default="wear")
    qty_mode: Mapped[str] = mapped_column(String(8), default="fixed")
    qty_value: Mapped[float] = mapped_column(Float, default=1)
    interval_months: Mapped[int | None] = mapped_column(Integer)
    note: Mapped[str] = mapped_column(Text, default="")
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    model_document: Mapped[Document] = relationship(foreign_keys=[model_document_id])
    document: Mapped[Document | None] = relationship(foreign_keys=[document_id])
    part: Mapped[PurchasedPart | None] = relationship()
    created_by: Mapped[User | None] = relationship()


class SpareQuote(Base):
    """備品報價單：draft 草稿、sent 已報價、ordered 已下單、cancelled 取消。明細是建立時的快照。"""

    __tablename__ = "spare_quotes"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(20), default="", index=True)
    customer: Mapped[str] = mapped_column(String(100), default="", index=True)
    machine_ids: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    currency: Mapped[str] = mapped_column(String(8), default="TWD")
    valid_until: Mapped[date | None] = mapped_column(Date)
    note: Mapped[str] = mapped_column(Text, default="")
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ordered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    created_by: Mapped[User | None] = relationship()
    lines: Mapped[list["SpareQuoteLine"]] = relationship(
        back_populates="quote", order_by="SpareQuoteLine.seq", cascade="all, delete-orphan", passive_deletes=True
    )


class SpareQuoteLine(Base):
    __tablename__ = "spare_quote_lines"

    id: Mapped[int] = mapped_column(primary_key=True)
    quote_id: Mapped[int] = mapped_column(ForeignKey("spare_quotes.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer, default=0)
    kind: Mapped[str] = mapped_column(String(16), default="part")  # document / part / manual
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    part_id: Mapped[int | None] = mapped_column(ForeignKey("purchased_parts.id", ondelete="SET NULL"))
    number: Mapped[str] = mapped_column(String(64), default="")
    name: Mapped[str] = mapped_column(String(255), default="")
    revision: Mapped[str] = mapped_column(String(8), default="")
    category: Mapped[str] = mapped_column(String(16), default="")
    quantity: Mapped[float] = mapped_column(Float, default=1)
    unit: Mapped[str] = mapped_column(String(16), default="PCS")
    unit_price: Mapped[float | None] = mapped_column(Float)
    lead_time_days: Mapped[int | None] = mapped_column(Integer)
    lifecycle: Mapped[str] = mapped_column(String(16), default="")
    machines: Mapped[str] = mapped_column(String(500), default="")  # 需要的機台序號
    note: Mapped[str] = mapped_column(Text, default="")

    quote: Mapped[SpareQuote] = relationship(back_populates="lines")


class OptionGroup(Base):
    """機種（頂層組立）的選配群組（P48）：single 單選、multi 複選；required 必選。"""

    __tablename__ = "option_groups"
    __table_args__ = (UniqueConstraint("model_document_id", "code", name="uq_option_group_code"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    model_document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(100))
    seq: Mapped[int] = mapped_column(Integer, default=0)
    mode: Mapped[str] = mapped_column(String(8), default="single")
    required: Mapped[bool] = mapped_column(default=False)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    model_document: Mapped[Document] = relationship()
    values: Mapped[list["OptionValue"]] = relationship(
        back_populates="group", order_by="(OptionValue.seq, OptionValue.id)", cascade="all, delete-orphan", passive_deletes=True
    )


class OptionValue(Base):
    """選配群組的一個選項，對應到 BOM 子件（option_items）。"""

    __tablename__ = "option_values"
    __table_args__ = (UniqueConstraint("group_id", "code", name="uq_option_value_code"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("option_groups.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(100))
    seq: Mapped[int] = mapped_column(Integer, default=0)
    is_default: Mapped[bool] = mapped_column(default=False)
    note: Mapped[str] = mapped_column(Text, default="")

    group: Mapped[OptionGroup] = relationship(back_populates="values")
    items: Mapped[list["OptionItem"]] = relationship(
        back_populates="value", order_by="OptionItem.id", cascade="all, delete-orphan", passive_deletes=True
    )
    rules: Mapped[list["OptionRule"]] = relationship(
        back_populates="value", foreign_keys="OptionRule.value_id", order_by="OptionRule.id", cascade="all, delete-orphan",
        passive_deletes=True,
    )


class OptionItem(Base):
    """選項對應的 BOM 子件：document（圖號主體）或 part（外購件）擇一；quantity_override 覆寫數量。"""

    __tablename__ = "option_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    value_id: Mapped[int] = mapped_column(ForeignKey("option_values.id", ondelete="CASCADE"), index=True)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    part_id: Mapped[int | None] = mapped_column(ForeignKey("purchased_parts.id", ondelete="CASCADE"), index=True)
    quantity_override: Mapped[float | None] = mapped_column(Float)

    value: Mapped[OptionValue] = relationship(back_populates="items")
    document: Mapped[Document | None] = relationship()
    part: Mapped["PurchasedPart | None"] = relationship()


class OptionRule(Base):
    """選項之間的規則：requires 選了 value 就要選 target；excludes 不能同時選。"""

    __tablename__ = "option_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    value_id: Mapped[int] = mapped_column(ForeignKey("option_values.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(8))
    target_value_id: Mapped[int] = mapped_column(ForeignKey("option_values.id", ondelete="CASCADE"), index=True)
    note: Mapped[str] = mapped_column(String(500), default="")

    value: Mapped[OptionValue] = relationship(back_populates="rules", foreign_keys=[value_id])
    target: Mapped[OptionValue] = relationship(foreign_keys=[target_value_id])


class DrawingRule(Base):
    """P50 圖面標註規則：require 必須出現、forbid 不能出現、allowed 抽出值須在允許清單、
    if_then 出現 A 須也出現 B、tolerance_min ± 公差下限、material_match 圖面材質與料號一致。"""

    __tablename__ = "drawing_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(20))
    category: Mapped[str] = mapped_column(String(20), default="", server_default="")  # allowed：roughness / fit / thread
    pattern: Mapped[str] = mapped_column(Text, default="", server_default="")
    pattern_b: Mapped[str] = mapped_column(Text, default="", server_default="")
    values: Mapped[list | None] = mapped_column(JSON, default=list)
    threshold: Mapped[float | None] = mapped_column(Float)
    level: Mapped[str] = mapped_column(String(10), default="warning", server_default="warning")
    message: Mapped[str] = mapped_column(Text, default="", server_default="")
    standard_document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), index=True)
    clause: Mapped[str] = mapped_column(String(500), default="", server_default="")
    applies_to: Mapped[dict | None] = mapped_column(JSON, default=dict)  # {"category_ids": [...], "project_ids": [...]}
    seq: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    active: Mapped[bool] = mapped_column(default=True, server_default=true())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    standard_document: Mapped[Document | None] = relationship()


class AnnotationCheck(Base):
    """P50 一個 2D 版本的標註檢查結果。"""

    __tablename__ = "annotation_checks"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("document_versions.id", ondelete="CASCADE"), unique=True)
    status: Mapped[str] = mapped_column(String(16), index=True)  # ok / warning / error / no_text / unsupported / failed
    findings: Mapped[list] = mapped_column(JSON, default=list)
    annotations: Mapped[dict | None] = mapped_column(JSON, default=dict)
    rules_hash: Mapped[str] = mapped_column(String(64), default="")
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    waived_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    waived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    waive_reason: Mapped[str] = mapped_column(Text, default="")

    document: Mapped[Document] = relationship()
    version: Mapped[DocumentVersion] = relationship(
        backref=backref("annotation_check", uselist=False, cascade="all, delete-orphan", passive_deletes=True)
    )
    waived_by: Mapped[User | None] = relationship()


class PrototypeBuild(Base):
    """P51 一次樣機試作（PT-01、PT-02…）：建立時凍結整機 BOM。"""

    __tablename__ = "prototype_builds"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), index=True)
    top_document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), index=True)
    machine_id: Mapped[int | None] = mapped_column(ForeignKey("machines.id", ondelete="SET NULL"), index=True)
    seq: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(16), default="planning", index=True)  # planning / building / testing / closed
    start_date: Mapped[date | None] = mapped_column(Date)
    finish_date: Mapped[date | None] = mapped_column(Date)
    note: Mapped[str] = mapped_column(Text, default="")
    bom_snapshot: Mapped[list | None] = mapped_column(JSON, default=list)
    bom_label: Mapped[str] = mapped_column(String(64), default="")
    bom_frozen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    project: Mapped[Project | None] = relationship()
    top_document: Mapped[Document | None] = relationship()
    machine: Mapped["Machine | None"] = relationship()
    created_by: Mapped[User] = relationship()
    issues: Mapped[list["PrototypeIssue"]] = relationship(
        back_populates="build", foreign_keys="PrototypeIssue.build_id", order_by="PrototypeIssue.id"
    )


class PrototypeIssue(Base):
    """P51 試作問題：連到凍結 BOM 位置與圖號，分析、對策、轉 ECR，到下一台樣機驗證。"""

    __tablename__ = "prototype_issues"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str | None] = mapped_column(String(20), unique=True, index=True)
    build_id: Mapped[int] = mapped_column(ForeignKey("prototype_builds.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[str] = mapped_column(String(16), default="other", index=True)
    severity: Mapped[str] = mapped_column(String(1), default="B", index=True)
    bom_path: Mapped[str] = mapped_column(String(100), default="")
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), index=True)
    document_version_label: Mapped[str] = mapped_column(String(32), default="")
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    due_date: Mapped[date | None] = mapped_column(Date)
    root_cause: Mapped[str] = mapped_column(Text, default="")
    countermeasure: Mapped[str] = mapped_column(Text, default="")
    countermeasure_type: Mapped[str] = mapped_column(String(16), default="")  # design / process / purchase / none
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)
    reject_reason: Mapped[str] = mapped_column(Text, default="")
    ecr_id: Mapped[int | None] = mapped_column(ForeignKey("change_requests.id", ondelete="SET NULL"), index=True)
    verify_build_id: Mapped[int | None] = mapped_column(ForeignKey("prototype_builds.id", ondelete="SET NULL"), index=True)
    verify_result: Mapped[str] = mapped_column(String(4), default="")  # ok / ng
    verify_note: Mapped[str] = mapped_column(Text, default="")
    verified_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reminded_on: Mapped[date | None] = mapped_column(Date)
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    build: Mapped[PrototypeBuild] = relationship(back_populates="issues", foreign_keys=[build_id])
    verify_build: Mapped[PrototypeBuild | None] = relationship(foreign_keys=[verify_build_id])
    document: Mapped[Document | None] = relationship()
    assignee: Mapped[User | None] = relationship(foreign_keys=[assignee_id])
    verified_by: Mapped[User | None] = relationship(foreign_keys=[verified_by_id])
    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id])
    ecr: Mapped["ChangeRequest | None"] = relationship()
    photos: Mapped[list["PrototypeIssuePhoto"]] = relationship(
        back_populates="issue", order_by="PrototypeIssuePhoto.id", cascade="all, delete-orphan", passive_deletes=True
    )
    comments: Mapped[list["PrototypeIssueComment"]] = relationship(
        back_populates="issue", order_by="PrototypeIssueComment.id", cascade="all, delete-orphan", passive_deletes=True
    )


class PrototypeIssuePhoto(Base):
    __tablename__ = "prototype_issue_photos"

    id: Mapped[int] = mapped_column(primary_key=True)
    issue_id: Mapped[int] = mapped_column(ForeignKey("prototype_issues.id", ondelete="CASCADE"), index=True)
    storage_key: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(64), default="image/jpeg")
    width: Mapped[int] = mapped_column(Integer, default=0)
    height: Mapped[int] = mapped_column(Integer, default=0)
    size: Mapped[int] = mapped_column(Integer, default=0)
    uploaded_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    issue: Mapped[PrototypeIssue] = relationship(back_populates="photos")


class PrototypeIssueComment(Base):
    """討論與歷程：kind = comment 留言 / status 狀態變更 / verify 驗證 / ecr 轉 ECR。"""

    __tablename__ = "prototype_issue_comments"

    id: Mapped[int] = mapped_column(primary_key=True)
    issue_id: Mapped[int] = mapped_column(ForeignKey("prototype_issues.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16), default="comment")
    body: Mapped[str] = mapped_column(Text, default="")
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    issue: Mapped[PrototypeIssue] = relationship(back_populates="comments")
    user: Mapped[User | None] = relationship()


# ---------- P52：成本估算與報價 BOM ----------


class WorkCenter(Base):
    """工作中心與費率：kind = machining 加工 / assembly 組裝 / other。"""

    __tablename__ = "work_centers"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(100), default="")
    kind: Mapped[str] = mapped_column(String(16), default="machining")
    hourly_rate: Mapped[float | None] = mapped_column(Float)
    setup_rate: Mapped[float | None] = mapped_column(Float)
    is_active: Mapped[bool] = mapped_column(default=True)
    sort: Mapped[int] = mapped_column(Integer, default=0)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ItemOperation(Base):
    """料號加工途程：每批換線分鐘、每件分鐘；委外工序用委外單價。"""

    __tablename__ = "item_operations"

    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer, default=10)
    work_center_id: Mapped[int | None] = mapped_column(ForeignKey("work_centers.id", ondelete="RESTRICT"), index=True)
    description: Mapped[str] = mapped_column(String(200), default="")
    setup_min: Mapped[float] = mapped_column(Float, default=0)
    cycle_min: Mapped[float] = mapped_column(Float, default=0)
    outsourced: Mapped[bool] = mapped_column(default=False)
    outsource_price: Mapped[float | None] = mapped_column(Float)
    outsource_currency: Mapped[str] = mapped_column(String(8), default="TWD")

    work_center: Mapped[WorkCenter | None] = relationship()


class ExchangeRate(Base):
    __tablename__ = "exchange_rates"

    id: Mapped[int] = mapped_column(primary_key=True)
    currency: Mapped[str] = mapped_column(String(8), unique=True, index=True)
    rate_to_twd: Mapped[float] = mapped_column(Float)
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class CostEstimate(Base):
    """成本估算單：status = draft 草稿 / approved 已核定 / void 作廢。snapshot 為凍結的成本明細。"""

    __tablename__ = "cost_estimates"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    customer: Mapped[str] = mapped_column(String(100), default="", index=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), index=True)
    top_document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), index=True)
    version_id: Mapped[int | None] = mapped_column(ForeignKey("document_versions.id", ondelete="SET NULL"))
    option_value_ids: Mapped[list] = mapped_column(JSON, default=list)
    option_snapshot: Mapped[list] = mapped_column(JSON, default=list)
    batch_qty: Mapped[float] = mapped_column(Float, default=1)
    overhead_pct: Mapped[float] = mapped_column(Float, default=0)
    contingency_pct: Mapped[float] = mapped_column(Float, default=0)
    margin_pct: Mapped[float] = mapped_column(Float, default=0)
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    snapshot: Mapped[list] = mapped_column(JSON, default=list)
    totals: Mapped[dict] = mapped_column(JSON, default=dict)
    frozen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    copied_from_id: Mapped[int | None] = mapped_column(ForeignKey("cost_estimates.id", ondelete="SET NULL"))
    note: Mapped[str] = mapped_column(Text, default="")
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    approved_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    project: Mapped[Project | None] = relationship()
    top_document: Mapped[Document | None] = relationship()
    version: Mapped[DocumentVersion | None] = relationship()
    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id])
    approved_by: Mapped[User | None] = relationship(foreign_keys=[approved_by_id])
    adjustments: Mapped[list["CostEstimateAdjustment"]] = relationship(
        back_populates="estimate", cascade="all, delete-orphan", order_by="CostEstimateAdjustment.id"
    )


class CostEstimateAdjustment(Base):
    """手動調整列（包裝運費、安裝試車、客製治具…），amount 可為負（折讓）。"""

    __tablename__ = "cost_estimate_adjustments"

    id: Mapped[int] = mapped_column(primary_key=True)
    estimate_id: Mapped[int] = mapped_column(ForeignKey("cost_estimates.id", ondelete="CASCADE"), index=True)
    label: Mapped[str] = mapped_column(String(100), default="")
    category: Mapped[str] = mapped_column(String(16), default="other")
    amount: Mapped[float] = mapped_column(Float, default=0)

    estimate: Mapped[CostEstimate] = relationship(back_populates="adjustments")


# ---------- P53：設計檢查清單 DFM／DFA ----------


class DfmRule(Base):
    """DFM 規則：依製程（sheet_metal／machining／turning／welding／casting／molding）。
    check 為空時人工判定；param_min／param_max：參數與 value 比較；param_ratio_min／param_ratio_max：param ÷ ref_param 與 value 比較。"""

    __tablename__ = "dfm_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    process: Mapped[str] = mapped_column(String(16), index=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(200))
    guidance: Mapped[str] = mapped_column(Text, default="")
    severity: Mapped[str] = mapped_column(String(8), default="should")
    check: Mapped[str] = mapped_column(String(16), default="")
    param: Mapped[str] = mapped_column(String(32), default="")
    ref_param: Mapped[str] = mapped_column(String(32), default="")
    value: Mapped[float | None] = mapped_column(Float)
    material_category: Mapped[str] = mapped_column(String(40), default="")
    standard_document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    clause: Mapped[str] = mapped_column(String(64), default="")
    sort: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    standard_document: Mapped[Document | None] = relationship()


class DfmReview(Base):
    """一份文件的 DFM 檢查（對應版次）：status = draft 填寫中 / completed 已完成。"""

    __tablename__ = "dfm_reviews"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), unique=True, index=True)
    version_id: Mapped[int | None] = mapped_column(ForeignKey("document_versions.id", ondelete="SET NULL"))
    processes: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    note: Mapped[str] = mapped_column(Text, default="")
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    completed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    document: Mapped[Document] = relationship()
    version: Mapped[DocumentVersion | None] = relationship()
    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id])
    completed_by: Mapped[User | None] = relationship(foreign_keys=[completed_by_id])
    items: Mapped[list["DfmReviewItem"]] = relationship(back_populates="review", cascade="all, delete-orphan",
                                                        order_by="DfmReviewItem.sort")


class DfmReviewItem(Base):
    """檢查項目：規則快照＋判定 result = ok / ng / na（空白＝未判定）。auto_* 為自動判定結果。"""

    __tablename__ = "dfm_review_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    review_id: Mapped[int] = mapped_column(ForeignKey("dfm_reviews.id", ondelete="CASCADE"), index=True)
    rule_id: Mapped[int | None] = mapped_column(ForeignKey("dfm_rules.id", ondelete="SET NULL"), index=True)
    sort: Mapped[int] = mapped_column(Integer, default=0)
    process: Mapped[str] = mapped_column(String(16), default="")
    code: Mapped[str] = mapped_column(String(32), default="")
    title: Mapped[str] = mapped_column(String(200), default="")
    guidance: Mapped[str] = mapped_column(Text, default="")
    severity: Mapped[str] = mapped_column(String(8), default="should")
    auto_result: Mapped[str] = mapped_column(String(8), default="")
    auto_text: Mapped[str] = mapped_column(String(255), default="")
    result: Mapped[str] = mapped_column(String(8), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    countermeasure: Mapped[str] = mapped_column(Text, default="")
    resolved: Mapped[bool] = mapped_column(default=False)

    review: Mapped[DfmReview] = relationship(back_populates="items")


class DfaAnalysis(Base):
    """組立的 DFA 分析（對應版次）：status = draft / completed。totals 為最近一次計算結果。"""

    __tablename__ = "dfa_analyses"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    version_id: Mapped[int | None] = mapped_column(ForeignKey("document_versions.id", ondelete="SET NULL"))
    version_label: Mapped[str] = mapped_column(String(32), default="")
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    note: Mapped[str] = mapped_column(Text, default="")
    totals: Mapped[dict] = mapped_column(JSON, default=dict)
    copied_from_id: Mapped[int | None] = mapped_column(ForeignKey("dfa_analyses.id", ondelete="SET NULL"))
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    document: Mapped[Document] = relationship()
    created_by: Mapped[User] = relationship()
    rows: Mapped[list["DfaRow"]] = relationship(back_populates="analysis", cascade="all, delete-orphan", order_by="DfaRow.sort")


class DfaRow(Base):
    """DFA 子件列：必要性三問（相對運動、必須不同材質、必須可拆）任一為是＝理論必要；取放與裝入難度換算秒數。"""

    __tablename__ = "dfa_rows"

    id: Mapped[int] = mapped_column(primary_key=True)
    analysis_id: Mapped[int] = mapped_column(ForeignKey("dfa_analyses.id", ondelete="CASCADE"), index=True)
    sort: Mapped[int] = mapped_column(Integer, default=0)
    path: Mapped[str] = mapped_column(String(64), default="")
    number: Mapped[str] = mapped_column(String(64), default="")
    name: Mapped[str] = mapped_column(String(255), default="")
    quantity: Mapped[float] = mapped_column(Float, default=1)
    kind: Mapped[str] = mapped_column(String(16), default="make")
    moves: Mapped[bool] = mapped_column(default=False)
    diff_material: Mapped[bool] = mapped_column(default=False)
    separate: Mapped[bool] = mapped_column(default=False)
    all_needed: Mapped[bool] = mapped_column(default=False)
    handling: Mapped[str] = mapped_column(String(16), default="easy")
    insertion: Mapped[str] = mapped_column(String(16), default="align")
    note: Mapped[str] = mapped_column(Text, default="")
    idea: Mapped[str] = mapped_column(Text, default="")

    analysis: Mapped[DfaAnalysis] = relationship(back_populates="rows")


# ---------------------------------------------------------------- P54 機構計算工具箱


class CalcRun(Base):
    """機構計算紀錄：工具（bolt、bearing、shaft、key、spring、oring、oil_seal）的輸入、結果與判定。
    source 是帶入時的料號參數與材料數值快照，和目前資料不同時標示「需重新計算」。"""

    __tablename__ = "calc_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    tool: Mapped[str] = mapped_column(String(32), index=True)  # P73：原本 16，spindle_stiffness 等名稱在 Postgres 會超長
    title: Mapped[str] = mapped_column(String(200), default="")
    inputs: Mapped[dict] = mapped_column(JSON, default=dict)
    outputs: Mapped[list] = mapped_column(JSON, default=list)
    checks: Mapped[list] = mapped_column(JSON, default=list)
    ok: Mapped[bool] = mapped_column(default=True)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), index=True)
    part_id: Mapped[int | None] = mapped_column(ForeignKey("purchased_parts.id", ondelete="SET NULL"), index=True)
    source: Mapped[dict] = mapped_column(JSON, default=dict)
    calc_document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), index=True)
    note: Mapped[str] = mapped_column(Text, default="")
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    document: Mapped[Document | None] = relationship(foreign_keys=[document_id])
    part: Mapped["PurchasedPart | None"] = relationship()
    calc_document: Mapped[Document | None] = relationship(foreign_keys=[calc_document_id])
    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id])
    updated_by: Mapped[User | None] = relationship(foreign_keys=[updated_by_id])


# ---------------------------------------------------------------- P65 機種計算包與規格表


class CalcPack(Base):
    """機種計算包：一個機種（頂層組立）的計算紀錄依軸分組，產生客戶規格表；可另關聯專案。"""

    __tablename__ = "calc_packs"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    model_document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), index=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), index=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    variant: Mapped[str] = mapped_column(String(100), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    calc_document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), index=True)
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    model_document: Mapped[Document] = relationship(foreign_keys=[model_document_id])
    project: Mapped[Project | None] = relationship()
    calc_document: Mapped[Document | None] = relationship(foreign_keys=[calc_document_id])
    created_by: Mapped[User] = relationship()
    axes: Mapped[list["CalcPackAxis"]] = relationship(back_populates="pack", order_by="(CalcPackAxis.sort, CalcPackAxis.id)",
                                                      cascade="all, delete-orphan")
    specs: Mapped[list["CalcPackSpec"]] = relationship(back_populates="pack", order_by="(CalcPackSpec.sort, CalcPackSpec.id)",
                                                       cascade="all, delete-orphan")
    releases: Mapped[list["CalcPackRelease"]] = relationship(back_populates="pack", order_by="CalcPackRelease.rev",
                                                             cascade="all, delete-orphan")


class CalcPackAxis(Base):
    """計算包的一個軸：c C 軸、tilt 傾斜軸、head 搖擺頭、spindle 主軸、common 共用。"""

    __tablename__ = "calc_pack_axes"

    id: Mapped[int] = mapped_column(primary_key=True)
    pack_id: Mapped[int] = mapped_column(ForeignKey("calc_packs.id", ondelete="CASCADE"), index=True)
    axis_type: Mapped[str] = mapped_column(String(16), default="c")
    name: Mapped[str] = mapped_column(String(100), default="")
    sort: Mapped[int] = mapped_column(Integer, default=0)

    pack: Mapped[CalcPack] = relationship(back_populates="axes")
    runs: Mapped[list["CalcPackRun"]] = relationship(back_populates="axis", order_by="(CalcPackRun.sort, CalcPackRun.id)",
                                                     cascade="all, delete-orphan")


class CalcPackRun(Base):
    __tablename__ = "calc_pack_runs"
    __table_args__ = (UniqueConstraint("axis_id", "run_id", name="uq_calc_pack_runs"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    axis_id: Mapped[int] = mapped_column(ForeignKey("calc_pack_axes.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("calc_runs.id", ondelete="CASCADE"), index=True)
    sort: Mapped[int] = mapped_column(Integer, default=0)

    axis: Mapped[CalcPackAxis] = relationship(back_populates="runs")
    run: Mapped[CalcRun] = relationship()


class CalcPackSpec(Base):
    """規格表一列：取某筆紀錄的輸出（或輸入）值；mode=public 時對外寫 public_value。
    better：high 越大越好（對外值不可大於計算值）、low 越小越好、空白不判斷。"""

    __tablename__ = "calc_pack_specs"

    id: Mapped[int] = mapped_column(primary_key=True)
    pack_id: Mapped[int] = mapped_column(ForeignKey("calc_packs.id", ondelete="CASCADE"), index=True)
    axis_id: Mapped[int | None] = mapped_column(ForeignKey("calc_pack_axes.id", ondelete="SET NULL"), index=True)
    key: Mapped[str] = mapped_column(String(64), default="")
    label: Mapped[str] = mapped_column(String(100), default="")
    label_en: Mapped[str] = mapped_column(String(100), default="")
    unit: Mapped[str] = mapped_column(String(20), default="")
    run_id: Mapped[int | None] = mapped_column(ForeignKey("calc_runs.id", ondelete="SET NULL"), index=True)
    value_key: Mapped[str] = mapped_column(String(64), default="")
    mode: Mapped[str] = mapped_column(String(8), default="auto")
    public_value: Mapped[float | None] = mapped_column(Float)
    better: Mapped[str] = mapped_column(String(8), default="")
    digits: Mapped[int] = mapped_column(Integer, default=1)
    sort: Mapped[int] = mapped_column(Integer, default=0)
    requirement_id: Mapped[int | None] = mapped_column(ForeignKey("requirements.id", ondelete="SET NULL"), index=True)

    pack: Mapped[CalcPack] = relationship(back_populates="specs")
    axis: Mapped[CalcPackAxis | None] = relationship()
    run: Mapped[CalcRun | None] = relationship()
    requirement: Mapped["Requirement | None"] = relationship()


class CalcPackRelease(Base):
    """規格表發行版次：snapshot 凍結當時各項目值與來源紀錄。"""

    __tablename__ = "calc_pack_releases"
    __table_args__ = (UniqueConstraint("pack_id", "rev", name="uq_calc_pack_releases"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    pack_id: Mapped[int] = mapped_column(ForeignKey("calc_packs.id", ondelete="CASCADE"), index=True)
    rev: Mapped[int] = mapped_column(Integer, default=1)
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    note: Mapped[str] = mapped_column(Text, default="")
    released_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    released_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    pack: Mapped[CalcPack] = relationship(back_populates="releases")
    released_by: Mapped[User] = relationship()


class GoLiveItem(Base):
    """P66 上線驗收項目：依階段（部署、試點、全面上線前）與模組分組；auto 由部署檢查腳本回寫。"""

    __tablename__ = "go_live_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(60), unique=True)
    stage: Mapped[str] = mapped_column(String(20), default="pilot", index=True)
    module: Mapped[str] = mapped_column(String(40), default="")
    title: Mapped[str] = mapped_column(String(200))
    steps: Mapped[str] = mapped_column(Text, default="")
    expected: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(10), default="manual")
    required: Mapped[bool] = mapped_column(default=True, server_default=true())
    system: Mapped[str] = mapped_column(String(10), default="")
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    sort: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(default=True, server_default=true())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    assignee: Mapped[User | None] = relationship()
    results: Mapped[list["GoLiveResult"]] = relationship(
        back_populates="item", cascade="all, delete-orphan", order_by="GoLiveResult.id"
    )


class GoLiveResult(Base):
    """驗收結果：保留歷史，最新一筆是目前狀態。"""

    __tablename__ = "go_live_results"

    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("go_live_items.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(10))
    note: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(32), default="manual")  # P73：原本 10，maintenance 有 11 字
    attachment_key: Mapped[str] = mapped_column(String(255), default="")
    attachment_name: Mapped[str] = mapped_column(String(255), default="")
    attachment_type: Mapped[str] = mapped_column(String(100), default="")
    tester_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    item: Mapped[GoLiveItem] = relationship(back_populates="results")
    tester: Mapped[User | None] = relationship()


class ImportBatch(Base):
    """P67 舊圖匯入精靈：一個批次＝一個來源資料夾（NAS 掛載或瀏覽器上傳）。"""

    __tablename__ = "import_batches"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    source: Mapped[str] = mapped_column(String(10), default="mount")  # mount / upload
    source_path: Mapped[str] = mapped_column(String(500), default="")  # 掛載根目錄底下的相對路徑
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), nullable=True)
    folder_as_project: Mapped[bool] = mapped_column(default=False, server_default=false())
    number_regex: Mapped[str] = mapped_column(String(200), default="")
    released: Mapped[bool] = mapped_column(default=False, server_default=false())
    # draft 設定中 → analyzing → ready 預覽 → running → done／cancelled／failed
    status: Mapped[str] = mapped_column(String(12), default="draft", index=True)
    cancel_requested: Mapped[bool] = mapped_column(default=False, server_default=false())
    message: Mapped[str] = mapped_column(Text, default="")
    progress: Mapped[int] = mapped_column(Integer, default=0)
    total: Mapped[int] = mapped_column(Integer, default=0)
    sample_size: Mapped[int] = mapped_column(Integer, default=20)
    postprocess: Mapped[dict] = mapped_column(JSON, default=dict)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    project: Mapped["Project | None"] = relationship()
    created_by: Mapped[User | None] = relationship()
    rows: Mapped[list["ImportRow"]] = relationship(back_populates="batch", cascade="all, delete-orphan", order_by="ImportRow.seq")


class ImportRow(Base):
    """匯入批次裡的一個檔案：預測結果、使用者修正、匯入結果、料號對應與抽查。"""

    __tablename__ = "import_rows"

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("import_batches.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer, default=0)  # 匯入順序（同主體依版次由舊到新）
    rel_path: Mapped[str] = mapped_column(String(1000))
    size: Mapped[int] = mapped_column(BigInteger, default=0)
    sha256: Mapped[str] = mapped_column(String(64), default="")
    staged_key: Mapped[str] = mapped_column(String(500), default="")  # 上傳來源的暫存位置
    # 預測（分析時算出）
    doc_number: Mapped[str] = mapped_column(String(64), default="")  # 空白＝自動編號
    title: Mapped[str] = mapped_column(String(255), default="")
    doc_type: Mapped[str] = mapped_column(String(20), default="other")
    revision: Mapped[str] = mapped_column(String(8), default="")
    action: Mapped[str] = mapped_column(String(10), default="new", index=True)  # new / revision / skip / excluded
    problem: Mapped[str] = mapped_column(Text, default="")
    # 使用者修正（空白＝沿用預測）
    fix_number: Mapped[str] = mapped_column(String(64), default="")
    fix_title: Mapped[str] = mapped_column(String(255), default="")
    fix_type: Mapped[str] = mapped_column(String(20), default="")
    excluded: Mapped[bool] = mapped_column(default=False, server_default=false())
    # 匯入結果
    status: Mapped[str] = mapped_column(String(10), default="pending", index=True)  # pending / done / skipped / error
    error: Mapped[str] = mapped_column(Text, default="")
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), nullable=True)
    version_id: Mapped[int | None] = mapped_column(ForeignKey("document_versions.id", ondelete="SET NULL"), nullable=True)
    # 料號：existing 已有料號、part 外購件、missing 沒有料號、none 不適用；create＝匯入後建立料號
    item_match: Mapped[str] = mapped_column(String(10), default="none")
    create_item: Mapped[bool] = mapped_column(default=False, server_default=false())
    # 抽查
    sampled: Mapped[bool] = mapped_column(default=False, server_default=false())
    check_result: Mapped[str] = mapped_column(String(8), default="")  # ok / wrong
    check_note: Mapped[str] = mapped_column(Text, default="")
    checked_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    batch: Mapped[ImportBatch] = relationship(back_populates="rows")
    document: Mapped["Document | None"] = relationship()
    checked_by: Mapped[User | None] = relationship()


class Feedback(Base):
    """P68 試點意見回報：所有同仁可回報，管理員分派處理；嚴重回報未結案時試點驗收不通過。"""

    __tablename__ = "feedbacks"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(16), unique=True, index=True)
    kind: Mapped[str] = mapped_column(String(10), default="issue")  # issue 問題 / idea 建議 / question 疑問
    severity: Mapped[str] = mapped_column(String(10), default="normal", index=True)  # critical / normal / minor
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text, default="")
    steps: Mapped[str] = mapped_column(Text, default="")
    page_url: Mapped[str] = mapped_column(String(500), default="")
    page_title: Mapped[str] = mapped_column(String(200), default="")
    client_info: Mapped[str] = mapped_column(String(500), default="")
    # new 新回報 / accepted 處理中 / resolved 已解決 / wontfix 不處理 / duplicate 重複
    status: Mapped[str] = mapped_column(String(10), default="new", index=True)
    reporter_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    due_on: Mapped[date | None] = mapped_column(Date)
    reminded_on: Mapped[date | None] = mapped_column(Date)
    go_live_item_id: Mapped[int | None] = mapped_column(ForeignKey("go_live_items.id", ondelete="SET NULL"), nullable=True, index=True)
    duplicate_of_id: Mapped[int | None] = mapped_column(ForeignKey("feedbacks.id", ondelete="SET NULL"), nullable=True)
    resolution: Mapped[str] = mapped_column(Text, default="")
    # 回報人未讀：處理端最後動作時間 > 回報人最後查看時間
    activity_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reporter_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    reporter: Mapped[User | None] = relationship(foreign_keys=[reporter_id])
    assignee: Mapped[User | None] = relationship(foreign_keys=[assignee_id])
    go_live_item: Mapped["GoLiveItem | None"] = relationship()
    duplicate_of: Mapped["Feedback | None"] = relationship(remote_side=[id])
    attachments: Mapped[list["FeedbackAttachment"]] = relationship(
        back_populates="feedback", cascade="all, delete-orphan", order_by="FeedbackAttachment.id")
    comments: Mapped[list["FeedbackComment"]] = relationship(
        back_populates="feedback", cascade="all, delete-orphan", order_by="FeedbackComment.id")


class FeedbackComment(Base):
    """回報的回覆串：管理員回覆、回報人補充與狀態變更紀錄（system=True）。"""

    __tablename__ = "feedback_comments"

    id: Mapped[int] = mapped_column(primary_key=True)
    feedback_id: Mapped[int] = mapped_column(ForeignKey("feedbacks.id", ondelete="CASCADE"), index=True)
    author_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    body: Mapped[str] = mapped_column(Text, default="")
    system: Mapped[bool] = mapped_column(default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    feedback: Mapped[Feedback] = relationship(back_populates="comments")
    author: Mapped[User | None] = relationship()


class FeedbackAttachment(Base):
    """回報附件：自動截圖、貼上或選檔的圖片與 PDF；comment_id 有值時屬於某則回覆。"""

    __tablename__ = "feedback_attachments"

    id: Mapped[int] = mapped_column(primary_key=True)
    feedback_id: Mapped[int] = mapped_column(ForeignKey("feedbacks.id", ondelete="CASCADE"), index=True)
    comment_id: Mapped[int | None] = mapped_column(ForeignKey("feedback_comments.id", ondelete="CASCADE"), nullable=True)
    key: Mapped[str] = mapped_column(String(255))
    name: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(100))
    size: Mapped[int] = mapped_column(Integer, default=0)
    auto: Mapped[bool] = mapped_column(default=False, server_default=false())  # 自動截圖
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    feedback: Mapped[Feedback] = relationship(back_populates="attachments")


class HelpArticle(Base):
    """P69 說明中心：操作教學文章（Markdown）；內建文章由 app/help_defaults.py 載入，管理員可修改。"""

    __tablename__ = "help_articles"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(20), default="basics")
    audience: Mapped[list] = mapped_column(JSON, default=list)  # all / engineer / approver / viewer / admin
    paths: Mapped[list] = mapped_column(JSON, default=list)  # 對應頁面路徑，例如 ["/numbers"]
    body: Mapped[str] = mapped_column(Text, default="")
    sort: Mapped[int] = mapped_column(Integer, default=0)
    published: Mapped[bool] = mapped_column(default=True, server_default=true())
    builtin: Mapped[bool] = mapped_column(default=False, server_default=false())
    edited: Mapped[bool] = mapped_column(default=False, server_default=false())
    builtin_rev: Mapped[int] = mapped_column(Integer, default=0)
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    updated_by: Mapped[User | None] = relationship()


class HelpImage(Base):
    """說明文章用的圖片。"""

    __tablename__ = "help_images"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(255))
    name: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(100))
    size: Mapped[int] = mapped_column(Integer, default=0)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class HelpRead(Base):
    """誰讀過哪篇說明（教育訓練檢查用）。"""

    __tablename__ = "help_reads"
    __table_args__ = (UniqueConstraint("user_id", "article_id", name="uq_help_reads_user_article"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    article_id: Mapped[int] = mapped_column(ForeignKey("help_articles.id", ondelete="CASCADE"), index=True)
    read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CommonFit(Base):
    """公司常用配合（P56）：孔軸等級與用途說明，配合查表時優先列出。"""

    __tablename__ = "common_fits"

    id: Mapped[int] = mapped_column(primary_key=True)
    hole: Mapped[str] = mapped_column(String(8))
    shaft: Mapped[str] = mapped_column(String(8))
    usage: Mapped[str] = mapped_column(String(255), default="")
    sort: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# ---------------------------------------------------------------- P57 設計階段閘門


class GateTemplate(Base):
    """閘門範本（P57）：各階段的自動檢查與人工確認項目。專案選用一個範本。"""

    __tablename__ = "gate_templates"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text, default="")
    # [{key, name, dr_stage, milestone, checks: [{type, required, params}], manual: [{text, hint}]}]
    stages: Mapped[list] = mapped_column(JSON, default=list)
    is_default: Mapped[bool] = mapped_column(default=False, server_default=false())
    is_active: Mapped[bool] = mapped_column(default=True, server_default=true())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ProjectGateSetting(Base):
    """專案的閘門設定（P57）：範本、核准人、目標成本。"""

    __tablename__ = "project_gate_settings"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), unique=True)
    template_id: Mapped[int | None] = mapped_column(ForeignKey("gate_templates.id", ondelete="SET NULL"))
    approver_ids: Mapped[list] = mapped_column(JSON, default=list)
    cost_target: Mapped[float | None] = mapped_column(Float)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    project: Mapped[Project] = relationship()
    template: Mapped[GateTemplate | None] = relationship()


class ProjectGate(Base):
    """專案一個階段的閘門（P57）：人工項目、簽核結果、附帶條件與簽核當下的檢查快照。"""

    __tablename__ = "project_gates"
    __table_args__ = (UniqueConstraint("project_id", "stage_key", name="uq_project_gate_stage"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    stage_key: Mapped[str] = mapped_column(String(32))
    manual: Mapped[dict] = mapped_column(JSON, default=dict)  # {項目文字: {done, by, at}}
    # open 未簽 / passed 通過 / conditional 有條件通過 / failed 不通過 / waived 豁免
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)
    comment: Mapped[str] = mapped_column(Text, default="")
    conditions: Mapped[list] = mapped_column(JSON, default=list)  # [{text, owner_id, due_date, done, done_at}]
    snapshot: Mapped[dict | None] = mapped_column(JSON, default=dict)
    history: Mapped[list] = mapped_column(JSON, default=list)
    # P91 AI 閘門過關檢查（套用後）：{level, text, gaps:[{text, refs}], conditions:[text], by, at, review_id}
    ai_check: Mapped[dict | None] = mapped_column(JSON)
    requested_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reminded_on: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    project: Mapped[Project] = relationship()
    requested_by: Mapped[User | None] = relationship(foreign_keys=[requested_by_id])
    decided_by: Mapped[User | None] = relationship(foreign_keys=[decided_by_id])


class MaintenanceTask(Base):
    """P71 例行維護：每週／每月／每季／每年的維護工作；內建項目由 app/maintenance_defaults.py 載入。"""

    __tablename__ = "maintenance_tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(60), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(200))
    frequency: Mapped[str] = mapped_column(String(10), default="weekly")  # weekly / monthly / quarterly / yearly
    steps: Mapped[str] = mapped_column(Text, default="")
    expected: Mapped[str] = mapped_column(Text, default="")
    link: Mapped[str] = mapped_column(String(200), default="")
    auto_check: Mapped[str] = mapped_column(String(20), default="")  # 空白＝人工
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    backup_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    next_due: Mapped[date | None] = mapped_column(Date, index=True)
    remind_days: Mapped[int] = mapped_column(Integer, default=7)
    reminded_on: Mapped[date | None] = mapped_column(Date)
    auto_failed_on: Mapped[date | None] = mapped_column(Date)
    auto_message: Mapped[str] = mapped_column(Text, default="")
    active: Mapped[bool] = mapped_column(default=True, server_default=true())
    sort: Mapped[int] = mapped_column(Integer, default=0)
    builtin: Mapped[bool] = mapped_column(default=False, server_default=false())
    edited: Mapped[bool] = mapped_column(default=False, server_default=false())
    builtin_rev: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    assignee: Mapped[User | None] = relationship(foreign_keys=[assignee_id])
    backup: Mapped[User | None] = relationship(foreign_keys=[backup_id])
    runs: Mapped[list["MaintenanceRun"]] = relationship(
        back_populates="task", cascade="all, delete-orphan", order_by="MaintenanceRun.id"
    )


class MaintenanceRun(Base):
    """一次維護紀錄：done 正常、issue 有問題、skipped 略過；source manual 人工、auto 自動檢查。"""

    __tablename__ = "maintenance_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("maintenance_tasks.id", ondelete="CASCADE"), index=True)
    due_on: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(10), default="done")
    note: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(10), default="manual")
    attachment_key: Mapped[str] = mapped_column(String(255), default="")
    attachment_name: Mapped[str] = mapped_column(String(255), default="")
    attachment_type: Mapped[str] = mapped_column(String(100), default="")
    performed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

    task: Mapped[MaintenanceTask] = relationship(back_populates="runs")
    performed_by: Mapped[User | None] = relationship()


class ImportPlan(Base):
    """P72 其他機種匯入計畫：一個機種（NAS 資料夾）一列，連到 P67 匯入批次。"""

    __tablename__ = "import_plans"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    source_path: Mapped[str] = mapped_column(String(500), default="")
    est_files: Mapped[int] = mapped_column(Integer, default=0)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    due_on: Mapped[date | None] = mapped_column(Date)
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("import_batches.id", ondelete="SET NULL"), nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")
    sort: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(default=True, server_default=true())
    reminded_on: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    owner: Mapped[User | None] = relationship()
    batch: Mapped["ImportBatch | None"] = relationship()


class RolloutSetting(Base):
    """P72 全面上線的設定（key／value）：cutover＝NAS 唯讀切換日與公告。"""

    __tablename__ = "rollout_settings"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(40), unique=True)
    value: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class NasScan(Base):
    """P72 NAS 唯讀檢查：掃描切換日之後還有沒有新檔寫進 NAS。"""

    __tablename__ = "nas_scans"

    id: Mapped[int] = mapped_column(primary_key=True)
    scanned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    cutover: Mapped[date | None] = mapped_column(Date)
    files: Mapped[int] = mapped_column(Integer, default=0)
    new_files: Mapped[int] = mapped_column(Integer, default=0)
    folders: Mapped[dict] = mapped_column(JSON, default=dict)  # 第一層資料夾 → 新檔數
    samples: Mapped[list] = mapped_column(JSON, default=list)  # [{path, mtime, size}]
    truncated: Mapped[bool] = mapped_column(default=False, server_default=false())
    trigger: Mapped[str] = mapped_column(String(10), default="manual")  # manual / auto


class GoLiveSignoff(Base):
    """P72 主管線上簽核上線：一張簽核單附上線驗收快照與報告，全部核准後公告上線日。"""

    __tablename__ = "go_live_signoffs"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    go_live_on: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(10), default="open", index=True)  # open / approved / rejected / cancelled
    note: Mapped[str] = mapped_column(Text, default="")
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    report_key: Mapped[str] = mapped_column(String(255), default="")
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    created_by: Mapped[User | None] = relationship()
    signatures: Mapped[list["GoLiveSignature"]] = relationship(
        back_populates="signoff", cascade="all, delete-orphan", order_by="GoLiveSignature.sort"
    )


class GoLiveSignature(Base):
    """簽核單上的一位簽核人：pending / approved / rejected。"""

    __tablename__ = "go_live_signatures"

    id: Mapped[int] = mapped_column(primary_key=True)
    signoff_id: Mapped[int] = mapped_column(ForeignKey("go_live_signoffs.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    role_label: Mapped[str] = mapped_column(String(100), default="")
    sort: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(10), default="pending")
    comment: Mapped[str] = mapped_column(Text, default="")
    signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reminded_on: Mapped[date | None] = mapped_column(Date)

    signoff: Mapped[GoLiveSignoff] = relationship(back_populates="signatures")
    user: Mapped[User | None] = relationship()


class SlowRequest(Base):
    """P73 慢請求紀錄：只存路由樣板（不含 ID 與查詢字串），保留 30 天。"""

    __tablename__ = "slow_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    method: Mapped[str] = mapped_column(String(8))
    route: Mapped[str] = mapped_column(String(255), index=True)
    status_code: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[int] = mapped_column(Integer)
    queries: Mapped[int] = mapped_column(Integer, default=0)
    db_ms: Mapped[int] = mapped_column(Integer, default=0)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class WorkInstruction(Base):
    """P75 組立作業指導書：掛在一份文件（組立或零件）上，有版次；同一份文件同時只有一份發行版。"""

    __tablename__ = "work_instructions"
    __table_args__ = (UniqueConstraint("number", "rev", name="uq_work_instructions_number_rev"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(20), index=True)  # 同一份文件各版共用編號
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    rev: Mapped[int] = mapped_column(Integer, default=1)
    kind: Mapped[str] = mapped_column(String(12), default="assembly", server_default="assembly")  # P76：assembly / final_test
    title: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[str] = mapped_column(String(10), default="draft", index=True)  # draft / released / obsolete
    based_on_revision: Mapped[str | None] = mapped_column(String(8))
    note: Mapped[str] = mapped_column(Text, default="")
    # P95：步驟 3D 畫面依據的模型版次（文件的某一版）
    model_version_id: Mapped[int | None] = mapped_column(ForeignKey("document_versions.id", ondelete="SET NULL"), nullable=True)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    released_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    document: Mapped[Document] = relationship()
    model_version: Mapped["DocumentVersion | None"] = relationship(foreign_keys=[model_version_id])
    created_by: Mapped[User | None] = relationship(foreign_keys=[created_by_id])
    released_by: Mapped[User | None] = relationship(foreign_keys=[released_by_id])
    steps: Mapped[list["WorkInstructionStep"]] = relationship(
        back_populates="instruction", order_by="WorkInstructionStep.seq", cascade="all, delete-orphan", passive_deletes=True
    )


class WorkInstructionStep(Base):
    """指導書的一個步驟：說明、注意事項、工具與治具、零件、一張圖、要確認的檢查項（JSON）。"""

    __tablename__ = "work_instruction_steps"

    id: Mapped[int] = mapped_column(primary_key=True)
    wi_id: Mapped[int] = mapped_column(ForeignKey("work_instructions.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer, default=1)
    title: Mapped[str] = mapped_column(String(200), default="")
    body: Mapped[str] = mapped_column(Text, default="")
    caution: Mapped[str] = mapped_column(Text, default="")
    tools: Mapped[str] = mapped_column(Text, default="")
    parts: Mapped[str] = mapped_column(Text, default="")
    image_key: Mapped[str] = mapped_column(String(255), default="")
    image_w: Mapped[int] = mapped_column(Integer, default=0)
    image_h: Mapped[int] = mapped_column(Integer, default=0)
    checks: Mapped[list] = mapped_column(JSON, default=list)  # [{key,label,kind,nominal,upper,lower,unit,required,photo}]
    # P95：3D 畫面 {pos,target,hidden,highlight,explode,section}、BOM 零件 [{line_id,...,qty}]、螺絲 [{size,grade,qty,torque,note}]
    view3d: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    bom_items: Mapped[list | None] = mapped_column(JSON, nullable=True)
    fasteners: Mapped[list | None] = mapped_column(JSON, nullable=True)

    instruction: Mapped[WorkInstruction] = relationship(back_populates="steps")


class WorkInstructionAiDraft(Base):
    """P95 AI 草擬的指導書步驟說明：工程師逐步、逐欄勾選後才寫入草稿。"""

    __tablename__ = "work_instruction_ai_drafts"

    id: Mapped[int] = mapped_column(primary_key=True)
    wi_id: Mapped[int] = mapped_column(ForeignKey("work_instructions.id", ondelete="CASCADE"), index=True)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    sources: Mapped[list] = mapped_column(JSON, default=list)
    provider: Mapped[str] = mapped_column(String(32), default="")
    model: Mapped[str] = mapped_column(String(100), default="")
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)  # draft / applied / dismissed
    applied: Mapped[dict | None] = mapped_column(JSON)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    created_by: Mapped[User | None] = relationship()


class AssemblyRecord(Base):
    """P75 組裝紀錄：一台機台照一份指導書組裝；開始時凍結步驟與檢查項，指導書之後改版不影響。"""

    __tablename__ = "assembly_records"
    __table_args__ = (UniqueConstraint("machine_id", "document_id", "kind", "slot", name="uq_assembly_records_machine_doc_kind_slot"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    machine_id: Mapped[int] = mapped_column(ForeignKey("machines.id", ondelete="CASCADE"), index=True)
    wi_id: Mapped[int | None] = mapped_column(ForeignKey("work_instructions.id", ondelete="SET NULL"), index=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(12), default="assembly", server_default="assembly")  # P76：assembly / final_test
    # P77 精度校正（kind=calibration）：屬於哪張服務工單；slot = 工單 id（其他紀錄 0），同一台機台可以做多次校正
    service_order_id: Mapped[int | None] = mapped_column(
        ForeignKey("service_orders.id", ondelete="CASCADE", name="fk_assembly_records_service_order_id"), nullable=True, index=True
    )
    slot: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    status: Mapped[str] = mapped_column(String(12), default="in_progress", index=True)  # in_progress / completed
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    started_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    completed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deviation_note: Mapped[str] = mapped_column(Text, default="")
    deviation_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    machine: Mapped[Machine] = relationship()
    instruction: Mapped[WorkInstruction | None] = relationship()
    document: Mapped[Document] = relationship()
    started_by: Mapped[User | None] = relationship(foreign_keys=[started_by_id])
    completed_by: Mapped[User | None] = relationship(foreign_keys=[completed_by_id])
    deviation_by: Mapped[User | None] = relationship(foreign_keys=[deviation_by_id])
    entries: Mapped[list["AssemblyEntry"]] = relationship(
        back_populates="record", order_by="AssemblyEntry.id", cascade="all, delete-orphan", passive_deletes=True
    )


class AssemblyEntry(Base):
    """組裝紀錄的一筆填寫：某步驟某檢查項的數值／文字／判定／照片；check_key = "_done" 是該步驟完成簽名。"""

    __tablename__ = "assembly_entries"
    __table_args__ = (UniqueConstraint("record_id", "step_seq", "check_key", name="uq_assembly_entries_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    record_id: Mapped[int] = mapped_column(ForeignKey("assembly_records.id", ondelete="CASCADE"), index=True)
    step_seq: Mapped[int] = mapped_column(Integer)
    check_key: Mapped[str] = mapped_column(String(40))
    value: Mapped[float | None] = mapped_column(Float)
    text: Mapped[str] = mapped_column(Text, default="")
    result: Mapped[str] = mapped_column(String(8), default="")  # pass / fail / na
    photo_key: Mapped[str] = mapped_column(String(255), default="")
    gauge_id: Mapped[int | None] = mapped_column(ForeignKey("gauges.id", ondelete="SET NULL"), nullable=True, index=True)  # P79
    note: Mapped[str] = mapped_column(Text, default="")
    by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    record: Mapped[AssemblyRecord] = relationship(back_populates="entries")
    by: Mapped[User | None] = relationship()


class ShipDocDef(Base):
    """P76 機種的隨機文件清單：出貨文件包要附哪些文件（使用手冊、外形圖、迴路圖…）。"""

    __tablename__ = "ship_doc_defs"
    __table_args__ = (UniqueConstraint("model_document_id", "document_id", name="uq_ship_doc_defs_model_doc"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    model_document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    sort: Mapped[int] = mapped_column(Integer, default=0)
    label: Mapped[str] = mapped_column(String(100), default="")
    revision_mode: Mapped[str] = mapped_column(String(10), default="machine")  # machine：照機台組態版次 / latest：最新發行版
    lang: Mapped[str] = mapped_column(String(8), default="", server_default="")  # P84："" 所有語言；zh-TW / en / zh-CN 只隨該語言機台

    model_document: Mapped[Document] = relationship(foreign_keys=[model_document_id])
    document: Mapped[Document] = relationship(foreign_keys=[document_id])


class ShipPackage(Base):
    """P76 出貨文件包：每台機台一份（作廢後可重做），品保核准時凍結內容並產生合併 PDF 與 zip。"""

    __tablename__ = "ship_packages"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    machine_id: Mapped[int] = mapped_column(ForeignKey("machines.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(10), default="draft", index=True)  # draft / approved / cancelled
    cert_note: Mapped[str] = mapped_column(Text, default="")
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    approved_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pdf_key: Mapped[str] = mapped_column(String(255), default="")
    zip_key: Mapped[str] = mapped_column(String(255), default="")
    pdf_pages: Mapped[int] = mapped_column(Integer, default=0)
    cancel_reason: Mapped[str] = mapped_column(Text, default="")
    token: Mapped[str | None] = mapped_column(String(32), unique=True, index=True)
    token_expires_on: Mapped[date | None] = mapped_column(Date)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    machine: Mapped[Machine] = relationship()
    approved_by: Mapped[User | None] = relationship(foreign_keys=[approved_by_id])
    created_by: Mapped[User | None] = relationship(foreign_keys=[created_by_id])
    downloads: Mapped[list["ShipPackageDownload"]] = relationship(
        back_populates="package", order_by="ShipPackageDownload.id", cascade="all, delete-orphan", passive_deletes=True
    )


class ShipPackageDownload(Base):
    """客戶用免登入連結下載出貨文件包的紀錄。"""

    __tablename__ = "ship_package_downloads"

    id: Mapped[int] = mapped_column(primary_key=True)
    package_id: Mapped[int] = mapped_column(ForeignKey("ship_packages.id", ondelete="CASCADE"), index=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    kind: Mapped[str] = mapped_column(String(8), default="pdf")  # pdf / zip
    ip: Mapped[str] = mapped_column(String(64), default="")

    package: Mapped[ShipPackage] = relationship(back_populates="downloads")


# ---------------------------------------------------------------- P77 機台服務履歷與保固


class WarrantyPolicy(Base):
    """機種的預設保固：月數與起算點（出貨日或驗收日）。沒有設定的機種用系統預設。"""

    __tablename__ = "warranty_policies"

    id: Mapped[int] = mapped_column(primary_key=True)
    model_document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), unique=True, index=True)
    months: Mapped[int] = mapped_column(Integer, default=12)
    basis: Mapped[str] = mapped_column(String(10), default="shipped")  # shipped / accepted
    note: Mapped[str] = mapped_column(Text, default="")
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    model_document: Mapped[Document] = relationship()


class ServiceOrder(Base):
    """服務工單：維修、保養、精度校正、改裝、巡檢。"""

    __tablename__ = "service_orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    machine_id: Mapped[int] = mapped_column(ForeignKey("machines.id", ondelete="CASCADE"), index=True)
    type: Mapped[str] = mapped_column(String(12), default="repair", index=True)
    status: Mapped[str] = mapped_column(String(12), default="open", index=True)  # open / in_progress / done / cancelled
    field_report_id: Mapped[int | None] = mapped_column(ForeignKey("field_reports.id", ondelete="SET NULL"), nullable=True, index=True)
    reported_on: Mapped[date | None] = mapped_column(Date)
    problem: Mapped[str] = mapped_column(Text, default="")
    cause: Mapped[str] = mapped_column(Text, default="")
    action: Mapped[str] = mapped_column(Text, default="")
    in_warranty: Mapped[bool] = mapped_column(default=False)
    warranty_reason: Mapped[str] = mapped_column(Text, default="")
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    scheduled_on: Mapped[date | None] = mapped_column(Date, index=True)
    overdue_notified_on: Mapped[date | None] = mapped_column(Date)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    labor_hours: Mapped[float | None] = mapped_column(Float)
    customer_signer: Mapped[str] = mapped_column(String(100), default="")
    signature_key: Mapped[str] = mapped_column(String(255), default="")
    signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    quote_id: Mapped[int | None] = mapped_column(ForeignKey("spare_quotes.id", ondelete="SET NULL"), nullable=True)
    cancel_reason: Mapped[str] = mapped_column(Text, default="")
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    machine: Mapped[Machine] = relationship()
    field_report: Mapped[FieldReport | None] = relationship()
    assignee: Mapped[User | None] = relationship(foreign_keys=[assignee_id])
    completed_by: Mapped[User | None] = relationship(foreign_keys=[completed_by_id])
    created_by: Mapped[User | None] = relationship(foreign_keys=[created_by_id])
    quote: Mapped[SpareQuote | None] = relationship()
    parts: Mapped[list["ServicePart"]] = relationship(
        back_populates="order", order_by="ServicePart.id", cascade="all, delete-orphan", passive_deletes=True
    )
    photos: Mapped[list["ServicePhoto"]] = relationship(
        back_populates="order", order_by="ServicePhoto.id", cascade="all, delete-orphan", passive_deletes=True
    )


class ServicePart(Base):
    """工單更換的零件：從機台組態選列（換新版次或替代外購件），或新增的零件。完成工單時寫入組態。"""

    __tablename__ = "service_parts"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("service_orders.id", ondelete="CASCADE"), index=True)
    config_line_id: Mapped[int | None] = mapped_column(ForeignKey("machine_config_lines.id", ondelete="SET NULL"), nullable=True)
    kind: Mapped[str] = mapped_column(String(10), default="document")  # document / part
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), nullable=True, index=True)
    part_id: Mapped[int | None] = mapped_column(ForeignKey("purchased_parts.id", ondelete="SET NULL"), nullable=True, index=True)
    old_revision: Mapped[str | None] = mapped_column(String(8))
    new_revision: Mapped[str | None] = mapped_column(String(8))
    old_part_id: Mapped[int | None] = mapped_column(ForeignKey("purchased_parts.id", ondelete="SET NULL"), nullable=True)
    old_number: Mapped[str] = mapped_column(String(64), default="")
    quantity: Mapped[float] = mapped_column(Float, default=1)
    chargeable: Mapped[bool] = mapped_column(default=False)
    note: Mapped[str] = mapped_column(Text, default="")
    applied: Mapped[bool] = mapped_column(default=False)
    retrofit_ids: Mapped[list] = mapped_column(JSON, default=list)  # 完成時自動標為已改裝的 machine_retrofits

    order: Mapped[ServiceOrder] = relationship(back_populates="parts")
    config_line: Mapped[MachineConfigLine | None] = relationship()
    document: Mapped[Document | None] = relationship(foreign_keys=[document_id])
    part: Mapped[PurchasedPart | None] = relationship(foreign_keys=[part_id])
    old_part: Mapped[PurchasedPart | None] = relationship(foreign_keys=[old_part_id])


class ServicePhoto(Base):
    """服務工單照片（處理前後、損壞零件）。"""

    __tablename__ = "service_photos"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("service_orders.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(255))
    w: Mapped[int] = mapped_column(Integer, default=0)
    h: Mapped[int] = mapped_column(Integer, default=0)
    caption: Mapped[str] = mapped_column(String(200), default="")
    by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    order: Mapped[ServiceOrder] = relationship(back_populates="photos")
    by: Mapped[User | None] = relationship()


# ---------------------------------------------------------------- P78：品質異常與 8D 改善


class QualityIssue(Base):
    """品質異常單：各來源（組裝 NG、檢驗不合格、現場回報、服務工單、試作問題、手動）統一追蹤，依嚴重度走簡易處置或完整 8D。"""

    __tablename__ = "quality_issues"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(255))
    # minor 輕微 / major 主要 / critical 嚴重
    severity: Mapped[str] = mapped_column(String(16), default="major", index=True)
    category: Mapped[str] = mapped_column(String(16), default="other", index=True)
    # open / containment / analysis / action / verify / pending_approval / closed / cancelled
    status: Mapped[str] = mapped_column(String(24), default="open", index=True)
    source_type: Mapped[str] = mapped_column(String(24), default="manual", index=True)
    source_id: Mapped[int | None] = mapped_column(Integer, index=True)
    source_label: Mapped[str] = mapped_column(String(255), default="")
    machine_id: Mapped[int | None] = mapped_column(ForeignKey("machines.id", ondelete="SET NULL"), index=True)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), index=True)
    part_id: Mapped[int | None] = mapped_column(ForeignKey("purchased_parts.id", ondelete="SET NULL"), index=True)
    vendor_id: Mapped[int | None] = mapped_column(ForeignKey("vendors.id", ondelete="SET NULL"), index=True)
    lot_no: Mapped[str] = mapped_column(String(64), default="")
    qty_affected: Mapped[float | None] = mapped_column(Float)
    # internal 內部 / vendor 廠商 / customer 客戶 / unknown 未判定
    responsibility: Mapped[str] = mapped_column(String(16), default="unknown", index=True)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    team_ids: Mapped[list] = mapped_column(JSON, default=list)
    due_on: Mapped[date | None] = mapped_column(Date, index=True)
    overdue_notified_on: Mapped[date | None] = mapped_column(Date)
    description: Mapped[str] = mapped_column(Text, default="")
    containment: Mapped[str] = mapped_column(Text, default="")
    root_cause: Mapped[str] = mapped_column(Text, default="")
    why_analysis: Mapped[list] = mapped_column(JSON, default=list)
    escape_point: Mapped[str] = mapped_column(Text, default="")
    corrective: Mapped[str] = mapped_column(Text, default="")
    implemented_note: Mapped[str] = mapped_column(Text, default="")
    implemented_on: Mapped[date | None] = mapped_column(Date)
    preventive: Mapped[str] = mapped_column(Text, default="")
    closing_note: Mapped[str] = mapped_column(Text, default="")
    submitted_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    cancel_reason: Mapped[str] = mapped_column(Text, default="")
    ecr_id: Mapped[int | None] = mapped_column(ForeignKey("change_requests.id", ondelete="SET NULL"))
    lesson_id: Mapped[int | None] = mapped_column(ForeignKey("lessons.id", ondelete="SET NULL"))
    fmea_row_id: Mapped[int | None] = mapped_column(ForeignKey("fmea_rows.id", ondelete="SET NULL"))
    portal_token: Mapped[str | None] = mapped_column(String(64), unique=True, index=True)
    portal_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # none / requested / replied / accepted / rejected
    vendor_status: Mapped[str] = mapped_column(String(16), default="none", index=True)
    vendor_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    vendor_reply: Mapped[dict] = mapped_column(JSON, default=dict)
    vendor_reply_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    machine: Mapped["Machine | None"] = relationship()
    document: Mapped[Document | None] = relationship()
    part: Mapped[PurchasedPart | None] = relationship()
    vendor: Mapped[Vendor | None] = relationship()
    owner: Mapped[User | None] = relationship(foreign_keys=[owner_id])
    submitted_by: Mapped[User | None] = relationship(foreign_keys=[submitted_by_id])
    closed_by: Mapped[User | None] = relationship(foreign_keys=[closed_by_id])
    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id])
    ecr: Mapped["ChangeRequest | None"] = relationship()
    lesson: Mapped["Lesson | None"] = relationship()
    fmea_row: Mapped["FmeaRow | None"] = relationship()
    costs: Mapped[list["QualityIssueCost"]] = relationship(back_populates="issue", order_by="QualityIssueCost.id", cascade="all, delete-orphan")
    actions: Mapped[list["QualityIssueAction"]] = relationship(back_populates="issue", order_by="QualityIssueAction.id",
                                                               cascade="all, delete-orphan")
    files: Mapped[list["QualityIssueFile"]] = relationship(back_populates="issue", order_by="QualityIssueFile.id", cascade="all, delete-orphan")
    logs: Mapped[list["QualityIssueLog"]] = relationship(back_populates="issue", order_by="QualityIssueLog.id", cascade="all, delete-orphan")


class QualityIssueCost(Base):
    """品質異常損失成本明細：報廢、重工、工時、外部費用、運費、其他；可向廠商求償。"""

    __tablename__ = "quality_issue_costs"

    id: Mapped[int] = mapped_column(primary_key=True)
    issue_id: Mapped[int] = mapped_column(ForeignKey("quality_issues.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16), default="other")
    qty: Mapped[float | None] = mapped_column(Float)
    amount: Mapped[float] = mapped_column(Float, default=0)
    note: Mapped[str] = mapped_column(Text, default="")
    recoverable: Mapped[bool] = mapped_column(default=False)
    recovered_amount: Mapped[float] = mapped_column(Float, default=0)
    by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    issue: Mapped[QualityIssue] = relationship(back_populates="costs")


class QualityIssueAction(Base):
    """D3 圍堵、D5／D6 對策、D7 預防的行動項目。"""

    __tablename__ = "quality_issue_actions"

    id: Mapped[int] = mapped_column(primary_key=True)
    issue_id: Mapped[int] = mapped_column(ForeignKey("quality_issues.id", ondelete="CASCADE"), index=True)
    # containment / corrective / preventive
    stage: Mapped[str] = mapped_column(String(16), default="corrective")
    text: Mapped[str] = mapped_column(Text, default="")
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    due_on: Mapped[date | None] = mapped_column(Date, index=True)
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    done_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    evidence: Mapped[str] = mapped_column(Text, default="")
    overdue_notified_on: Mapped[date | None] = mapped_column(Date)

    issue: Mapped[QualityIssue] = relationship(back_populates="actions")
    owner: Mapped[User | None] = relationship(foreign_keys=[owner_id])
    done_by: Mapped[User | None] = relationship(foreign_keys=[done_by_id])


class QualityIssueFile(Base):
    """照片與附件；from_vendor 表示廠商從免登入頁上傳。"""

    __tablename__ = "quality_issue_files"

    id: Mapped[int] = mapped_column(primary_key=True)
    issue_id: Mapped[int] = mapped_column(ForeignKey("quality_issues.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(500))
    name: Mapped[str] = mapped_column(String(255), default="")
    ctype: Mapped[str] = mapped_column(String(100), default="application/octet-stream")
    size: Mapped[int] = mapped_column(Integer, default=0)
    from_vendor: Mapped[bool] = mapped_column(default=False)
    by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    issue: Mapped[QualityIssue] = relationship(back_populates="files")
    by: Mapped[User | None] = relationship()


class QualityIssueLog(Base):
    """時間軸：狀態變更、評論、廠商回覆、接受與退回。"""

    __tablename__ = "quality_issue_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    issue_id: Mapped[int] = mapped_column(ForeignKey("quality_issues.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16), default="comment")
    body: Mapped[str] = mapped_column(Text, default="")
    by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    by_name: Mapped[str] = mapped_column(String(100), default="")
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    issue: Mapped[QualityIssue] = relationship(back_populates="logs")
    by: Mapped[User | None] = relationship()


# ---------------------------------------------------------------- P79 量具與治具管理


class Gauge(Base):
    """量具、儀器、治具、檢具：校正或點檢效期、保管與借用。"""

    __tablename__ = "gauges"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    kind: Mapped[str] = mapped_column(String(16), default="gauge", index=True)  # gauge / instrument / fixture / checking
    name: Mapped[str] = mapped_column(String(200))
    spec: Mapped[str] = mapped_column(String(200), default="")
    maker: Mapped[str] = mapped_column(String(100), default="")
    model_no: Mapped[str] = mapped_column(String(100), default="")
    serial_no: Mapped[str] = mapped_column(String(100), default="")
    location: Mapped[str] = mapped_column(String(100), default="")
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)  # active / calibrating / out_of_service / scrapped
    status_note: Mapped[str] = mapped_column(Text, default="")
    cal_type: Mapped[str] = mapped_column(String(16), default="external")  # external / internal / none
    cal_interval_days: Mapped[int | None] = mapped_column(Integer)
    last_cal_on: Mapped[date | None] = mapped_column(Date)
    next_due_on: Mapped[date | None] = mapped_column(Date, index=True)
    cal_result: Mapped[str] = mapped_column(String(8), default="")  # pass / fail
    reminded_on: Mapped[date | None] = mapped_column(Date)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), nullable=True, index=True)
    revision: Mapped[str] = mapped_column(String(16), default="")
    check_interval_days: Mapped[int | None] = mapped_column(Integer)
    last_check_on: Mapped[date | None] = mapped_column(Date)
    next_check_due_on: Mapped[date | None] = mapped_column(Date, index=True)
    needs_review: Mapped[bool] = mapped_column(default=False, index=True)
    review_note: Mapped[str] = mapped_column(Text, default="")
    is_standard: Mapped[bool] = mapped_column(default=False)
    borrowed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    borrowed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    due_back_on: Mapped[date | None] = mapped_column(Date)
    borrow_note: Mapped[str] = mapped_column(String(255), default="")
    overdue_notified_on: Mapped[date | None] = mapped_column(Date)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    owner: Mapped[User | None] = relationship(foreign_keys=[owner_id])
    borrowed_by: Mapped[User | None] = relationship(foreign_keys=[borrowed_by_id])
    created_by: Mapped[User | None] = relationship(foreign_keys=[created_by_id])
    document: Mapped[Document | None] = relationship()
    events: Mapped[list["GaugeEvent"]] = relationship(back_populates="gauge", cascade="all, delete-orphan",
                                                      order_by="GaugeEvent.id")


class GaugeEvent(Base):
    """履歷：送校、校正（外校／內校）、點檢、借出、歸還、狀態變更、特准使用。"""

    __tablename__ = "gauge_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    gauge_id: Mapped[int] = mapped_column(ForeignKey("gauges.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16), index=True)
    on_date: Mapped[date] = mapped_column(Date)
    result: Mapped[str] = mapped_column(String(8), default="")  # pass / fail / adjusted
    cal_type: Mapped[str] = mapped_column(String(16), default="")
    vendor_id: Mapped[int | None] = mapped_column(ForeignKey("vendors.id", ondelete="SET NULL"), nullable=True)
    cert_no: Mapped[str] = mapped_column(String(64), default="")
    cert_key: Mapped[str] = mapped_column(String(255), default="")
    cert_name: Mapped[str] = mapped_column(String(255), default="")
    cost: Mapped[float | None] = mapped_column(Float)
    points: Mapped[list] = mapped_column(JSON, default=list)
    standard_ids: Mapped[list] = mapped_column(JSON, default=list)
    photo_key: Mapped[str] = mapped_column(String(255), default="")
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)  # 借用人
    note: Mapped[str] = mapped_column(Text, default="")
    by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    gauge: Mapped[Gauge] = relationship(back_populates="events")
    vendor: Mapped[Vendor | None] = relationship()
    user: Mapped[User | None] = relationship(foreign_keys=[user_id])
    by: Mapped[User | None] = relationship(foreign_keys=[by_id])


class GaugeUse(Base):
    """量測時使用的量具（檢驗項目、組裝／出廠檢驗／精度校正量測項），供異常時反查。"""

    __tablename__ = "gauge_uses"

    id: Mapped[int] = mapped_column(primary_key=True)
    gauge_id: Mapped[int] = mapped_column(ForeignKey("gauges.id", ondelete="CASCADE"), index=True)
    ref_type: Mapped[str] = mapped_column(String(24))  # inspection_item / assembly_entry
    ref_id: Mapped[int] = mapped_column(Integer)
    record_type: Mapped[str] = mapped_column(String(24), default="")  # inspection / assembly_record
    record_id: Mapped[int | None] = mapped_column(Integer)
    record_label: Mapped[str] = mapped_column(String(200), default="")
    machine_id: Mapped[int | None] = mapped_column(ForeignKey("machines.id", ondelete="SET NULL"), nullable=True, index=True)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), nullable=True)
    used_on: Mapped[date] = mapped_column(Date, index=True)
    status_at_use: Mapped[str] = mapped_column(String(16), default="valid")  # valid / warn / override
    override_reason: Mapped[str] = mapped_column(Text, default="")
    by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (UniqueConstraint("gauge_id", "ref_type", "ref_id", name="uq_gauge_use_ref"),)

    gauge: Mapped[Gauge] = relationship()
    machine: Mapped["Machine | None"] = relationship()
    document: Mapped[Document | None] = relationship()
    by: Mapped[User | None] = relationship()


# ---------------------------------------------------------------- P80 量測統計與製程能力（SPC）


class SpcCharacteristic(Base):
    """SPC 管制項目：從檢驗項目、組裝／出廠檢驗量測項、精度校正量測項或手動資料彙整量測值，畫管制圖並算製程能力。"""

    __tablename__ = "spc_characteristics"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    source: Mapped[str] = mapped_column(String(16), default="manual", index=True)  # inspection / assembly / calibration / manual
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), nullable=True, index=True)
    # 檢驗：b:泡泡號 或 n:項目名稱；組裝與校正：步驟序號:檢查項 key
    match_key: Mapped[str] = mapped_column(String(240), default="")
    kind_filter: Mapped[str] = mapped_column(String(16), default="")  # 檢驗種類或組裝紀錄種類，空白＝全部
    supplier: Mapped[str] = mapped_column(String(200), default="")
    nominal: Mapped[float | None] = mapped_column(Float)
    usl: Mapped[float | None] = mapped_column(Float)
    lsl: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(16), default="mm")
    subgroup_size: Mapped[int] = mapped_column(Integer, default=1)
    baseline: Mapped[dict] = mapped_column(JSON, default=dict)  # 空＝自動以前 N 組計算；mode=frozen 時存凍結的界限
    baseline_size: Mapped[int] = mapped_column(Integer, default=25)
    excluded: Mapped[dict] = mapped_column(JSON, default=dict)  # 點 key → {reason, by, at}
    cpk_target: Mapped[float] = mapped_column(Float, default=1.33)
    rules: Mapped[list] = mapped_column(JSON, default=list)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(12), default="active", index=True)  # active / paused
    note: Mapped[str] = mapped_column(Text, default="")
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    document: Mapped[Document | None] = relationship()
    owner: Mapped[User | None] = relationship(foreign_keys=[owner_id])
    created_by: Mapped[User | None] = relationship(foreign_keys=[created_by_id])
    points: Mapped[list["SpcPoint"]] = relationship(
        back_populates="characteristic", order_by="SpcPoint.measured_on, SpcPoint.id", cascade="all, delete-orphan", passive_deletes=True
    )


class SpcPoint(Base):
    """手動輸入或 Excel 匯入的量測點（一組子群組的值）。"""

    __tablename__ = "spc_points"

    id: Mapped[int] = mapped_column(primary_key=True)
    characteristic_id: Mapped[int] = mapped_column(ForeignKey("spc_characteristics.id", ondelete="CASCADE"), index=True)
    label: Mapped[str] = mapped_column(String(100), default="")
    measured_on: Mapped[date] = mapped_column(Date, index=True)
    values: Mapped[list] = mapped_column(JSON, default=list)
    note: Mapped[str] = mapped_column(String(255), default="")
    by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    characteristic: Mapped[SpcCharacteristic] = relationship(back_populates="points")
    by: Mapped[User | None] = relationship()


class SpcAlarm(Base):
    """判異規則觸發的異常；同一規則同一點只建一次。"""

    __tablename__ = "spc_alarms"
    __table_args__ = (UniqueConstraint("characteristic_id", "rule", "point_key", name="uq_spc_alarm_point"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    characteristic_id: Mapped[int] = mapped_column(ForeignKey("spc_characteristics.id", ondelete="CASCADE"), index=True)
    rule: Mapped[str] = mapped_column(String(8))
    point_key: Mapped[str] = mapped_column(String(64))
    point_label: Mapped[str] = mapped_column(String(200), default="")
    detected_on: Mapped[date] = mapped_column(Date, index=True)
    value: Mapped[float | None] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)  # open / acknowledged / closed
    note: Mapped[str] = mapped_column(Text, default="")
    quality_issue_id: Mapped[int | None] = mapped_column(ForeignKey("quality_issues.id", ondelete="SET NULL"), nullable=True)
    by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    characteristic: Mapped[SpcCharacteristic] = relationship()
    quality_issue: Mapped["QualityIssue | None"] = relationship()
    by: Mapped[User | None] = relationship()


class ControlPlan(Base):
    """P81 管制計畫：掛在一份文件（零件或組立）上，有版次；同一份文件同時只有一份發行版與一份草稿。"""

    __tablename__ = "control_plans"
    __table_args__ = (UniqueConstraint("number", "rev", name="uq_control_plans_number_rev"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(20), index=True)  # 同一份文件各版共用編號
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    rev: Mapped[int] = mapped_column(Integer, default=1)
    phase: Mapped[str] = mapped_column(String(12), default="production")  # prototype / pre_launch / production
    title: Mapped[str] = mapped_column(String(200), default="")
    team: Mapped[str] = mapped_column(String(255), default="")
    status: Mapped[str] = mapped_column(String(10), default="draft", index=True)  # draft / released / obsolete
    based_on_revision: Mapped[str | None] = mapped_column(String(8))
    fmea_id: Mapped[int | None] = mapped_column(ForeignKey("fmeas.id", ondelete="SET NULL"), nullable=True)
    needs_review: Mapped[bool] = mapped_column(default=False, server_default=false(), index=True)
    review_reason: Mapped[str] = mapped_column(Text, default="")
    note: Mapped[str] = mapped_column(Text, default="")
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    released_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    document: Mapped[Document] = relationship()
    fmea: Mapped[Fmea | None] = relationship()
    created_by: Mapped[User | None] = relationship(foreign_keys=[created_by_id])
    released_by: Mapped[User | None] = relationship(foreign_keys=[released_by_id])
    rows: Mapped[list["ControlPlanRow"]] = relationship(
        back_populates="plan", order_by="ControlPlanRow.seq", cascade="all, delete-orphan", passive_deletes=True
    )


class ControlPlanRow(Base):
    """管制計畫的一列：一個產品或製程特性的規格、量測方法、量具、抽樣、管制方法與反應計畫。"""

    __tablename__ = "control_plan_rows"

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("control_plans.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer, default=1)
    process: Mapped[str] = mapped_column(String(200), default="")
    characteristic: Mapped[str] = mapped_column(String(200), default="")
    char_type: Mapped[str] = mapped_column(String(10), default="product")  # product / process
    special: Mapped[str] = mapped_column(String(4), default="")  # "" / CC / SC
    nominal: Mapped[float | None] = mapped_column(Float)
    usl: Mapped[float | None] = mapped_column(Float)
    lsl: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(16), default="")
    spec_text: Mapped[str] = mapped_column(String(255), default="")
    method: Mapped[str] = mapped_column(String(200), default="")
    gauge_id: Mapped[int | None] = mapped_column(ForeignKey("gauges.id", ondelete="SET NULL"), nullable=True)
    sample_size: Mapped[str] = mapped_column(String(40), default="")
    frequency: Mapped[str] = mapped_column(String(80), default="")
    control_method: Mapped[str] = mapped_column(String(255), default="")
    reaction_plan: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(12), default="manual")  # inspection / assembly / calibration / fmea / manual
    match_key: Mapped[str] = mapped_column(String(240), default="")
    fmea_row_id: Mapped[int | None] = mapped_column(ForeignKey("fmea_rows.id", ondelete="SET NULL"), nullable=True, index=True)
    note: Mapped[str] = mapped_column(Text, default="")

    plan: Mapped[ControlPlan] = relationship(back_populates="rows")
    gauge: Mapped["Gauge | None"] = relationship()


# ---------------------------------------------------------------- P83 控制器參數與精度補償


class ParamTemplate(Base):
    """機種標準參數範本：一個機種＋一種控制器一份；每次存檔 rev 加 1。"""

    __tablename__ = "param_templates"
    __table_args__ = (UniqueConstraint("model_document_id", "controller"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    model_document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    controller: Mapped[str] = mapped_column(String(12), default="fanuc")  # fanuc / siemens / heidenhain / mitsubishi
    controller_model: Mapped[str] = mapped_column(String(60), default="")
    name: Mapped[str] = mapped_column(String(200), default="")
    rev: Mapped[int] = mapped_column(Integer, default=1)
    note: Mapped[str] = mapped_column(Text, default="")
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    model_document: Mapped[Document] = relationship()
    updated_by: Mapped[User | None] = relationship()
    items: Mapped[list["ParamTemplateItem"]] = relationship(
        back_populates="template", order_by="ParamTemplateItem.seq", cascade="all, delete-orphan", passive_deletes=True
    )


class ParamTemplateItem(Base):
    """範本的一個參數：標準值、允許範圍、是否重要參數。axis 空字串表示不分軸。"""

    __tablename__ = "param_template_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    template_id: Mapped[int] = mapped_column(ForeignKey("param_templates.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer, default=1)
    param_no: Mapped[str] = mapped_column(String(80), default="")
    axis: Mapped[str] = mapped_column(String(16), default="")
    name: Mapped[str] = mapped_column(String(200), default="")
    value: Mapped[str] = mapped_column(String(200), default="")
    min_value: Mapped[float | None] = mapped_column(Float)
    max_value: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(16), default="")
    critical: Mapped[bool] = mapped_column(default=False)
    note: Mapped[str] = mapped_column(Text, default="")

    template: Mapped[ParamTemplate] = relationship(back_populates="items")


class MachineParamSet(Base):
    """一台機台的控制器參數與補償表的一個版本；最新的 version 就是目前版本。"""

    __tablename__ = "machine_param_sets"
    __table_args__ = (UniqueConstraint("machine_id", "version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    machine_id: Mapped[int] = mapped_column(ForeignKey("machines.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    controller: Mapped[str] = mapped_column(String(12), default="fanuc")
    source: Mapped[str] = mapped_column(String(12), default="manual")  # manual / file / template / restore / calibration
    reason: Mapped[str] = mapped_column(Text, default="")
    service_order_id: Mapped[int | None] = mapped_column(ForeignKey("service_orders.id", ondelete="SET NULL"), nullable=True, index=True)
    phase: Mapped[str] = mapped_column(String(8), default="")  # "" / before / after
    restored_from: Mapped[int | None] = mapped_column(Integer)
    file_key: Mapped[str] = mapped_column(String(255), default="")
    file_name: Mapped[str] = mapped_column(String(255), default="")
    file_sha: Mapped[str] = mapped_column(String(64), default="")
    file_size: Mapped[int] = mapped_column(Integer, default=0)
    params: Mapped[list] = mapped_column(JSON, default=list)  # [{no, axis, value}]
    comp: Mapped[list] = mapped_column(JSON, default=list)  # [{axis, kind, ref_pos, interval, unit, points:[{pos, value}]}]
    warnings: Mapped[list] = mapped_column(JSON, default=list)
    template_id: Mapped[int | None] = mapped_column(ForeignKey("param_templates.id", ondelete="SET NULL"), nullable=True)
    template_rev: Mapped[int | None] = mapped_column(Integer)
    deviation_count: Mapped[int] = mapped_column(Integer, default=0)
    critical_count: Mapped[int] = mapped_column(Integer, default=0)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    machine: Mapped[Machine] = relationship()
    service_order: Mapped["ServiceOrder | None"] = relationship()
    created_by: Mapped[User | None] = relationship()


# ---------------------------------------------------------------- P84 多語系


class GlossaryTerm(Base):
    """多語對照詞庫：繁中原文 → 英文、簡體中文；狀態 "" 未翻、suggested AI 建議、confirmed 已確認。"""

    __tablename__ = "glossary_terms"

    id: Mapped[int] = mapped_column(primary_key=True)
    zh: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    en: Mapped[str] = mapped_column(String(500), default="")
    zh_cn: Mapped[str] = mapped_column(String(500), default="")
    en_status: Mapped[str] = mapped_column(String(10), default="")
    cn_status: Mapped[str] = mapped_column(String(10), default="")
    category: Mapped[str] = mapped_column(String(10), default="term")  # part / term / phrase / unit
    note: Mapped[str] = mapped_column(Text, default="")
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    updated_by: Mapped[User | None] = relationship()


class Translation(Base):
    """個別物件（文件、料號、外購件）的品名翻譯。"""

    __tablename__ = "translations"
    __table_args__ = (UniqueConstraint("kind", "ref_id", "lang"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(10), index=True)  # document / item / part
    ref_id: Mapped[int] = mapped_column(Integer, index=True)
    lang: Mapped[str] = mapped_column(String(8))  # en / zh-CN
    text: Mapped[str] = mapped_column(String(500), default="")
    status: Mapped[str] = mapped_column(String(10), default="suggested")  # suggested / confirmed
    source: Mapped[str] = mapped_column(String(10), default="manual")  # manual / ai / import / glossary
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    updated_by: Mapped[User | None] = relationship()


class KnowledgeSynonym(Base):
    """設計知識搜尋的同義詞組（P86）：同組任一詞都會擴展成其他詞一起搜尋。"""

    __tablename__ = "knowledge_synonyms"

    id: Mapped[int] = mapped_column(primary_key=True)
    terms: Mapped[list] = mapped_column(JSON, default=list)
    note: Mapped[str] = mapped_column(Text, default="")
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class KnowledgeVector(Base):
    """設計知識記錄的向量（P86）：text_hash 不同時重算。"""

    __tablename__ = "knowledge_vectors"
    __table_args__ = (UniqueConstraint("type", "ref_id", "model", name="uq_knowledge_vectors_type_ref_model"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[str] = mapped_column(String(16), index=True)
    ref_id: Mapped[int] = mapped_column(Integer)
    model: Mapped[str] = mapped_column(String(100))
    text_hash: Mapped[str] = mapped_column(String(40), default="")
    embedding: Mapped[bytes] = mapped_column(LargeBinary)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class KnowledgeSaved(Base):
    """收藏的知識搜尋（P86）；shared＝團隊常見問題。"""

    __tablename__ = "knowledge_saved"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    q: Mapped[str] = mapped_column(String(200))
    types: Mapped[list] = mapped_column(JSON, default=list)
    title: Mapped[str] = mapped_column(String(200), default="")
    shared: Mapped[bool] = mapped_column(default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    user: Mapped[User] = relationship()


class KnowledgeQuery(Base):
    """設計知識搜尋紀錄（P86）：統計熱門與零結果查詢；點擊時回填。"""

    __tablename__ = "knowledge_queries"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    q: Mapped[str] = mapped_column(String(200))
    types: Mapped[list] = mapped_column(JSON, default=list)
    total: Mapped[int] = mapped_column(Integer, default=0)
    semantic: Mapped[bool] = mapped_column(default=False)
    clicked_type: Mapped[str] = mapped_column(String(16), default="")
    clicked_id: Mapped[int | None] = mapped_column(Integer)
    clicked_rank: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


# ---------------------------------------------------------------- P87 滾齒凸輪設計案例庫


class CamCase(Base):
    """一個滾齒凸輪設計案例：關鍵參數、設計與實測精度、判定與經驗摘要；數值欄位都可空白（舊案只填部分）。"""

    __tablename__ = "cam_cases"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    cam_type: Mapped[str] = mapped_column(String(16), default="lead", index=True)  # lead / index
    axis: Mapped[str] = mapped_column(String(16), default="c")  # c / tilt / head
    model_document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), index=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), index=True)
    status: Mapped[str] = mapped_column(String(16), default="design", index=True)
    z: Mapped[int | None] = mapped_column(Integer)
    starts: Mapped[int | None] = mapped_column(Integer)
    stops: Mapped[int | None] = mapped_column(Integer)
    turret_r: Mapped[float | None] = mapped_column(Float)
    center: Mapped[float | None] = mapped_column(Float)
    roller_d: Mapped[float | None] = mapped_column(Float)
    roller_w: Mapped[float | None] = mapped_column(Float)
    wrap: Mapped[float | None] = mapped_column(Float)
    theta_h: Mapped[float | None] = mapped_column(Float)
    curve: Mapped[str] = mapped_column(String(16), default="")
    pressure_max: Mapped[float | None] = mapped_column(Float)
    preload: Mapped[float | None] = mapped_column(Float)
    preload_note: Mapped[str] = mapped_column(String(200), default="")
    ratio: Mapped[float | None] = mapped_column(Float)
    max_rpm: Mapped[float | None] = mapped_column(Float)
    t_rated: Mapped[float | None] = mapped_column(Float)
    t_max: Mapped[float | None] = mapped_column(Float)
    cam_material: Mapped[str] = mapped_column(String(100), default="")
    cam_hardness: Mapped[str] = mapped_column(String(50), default="")
    roller_part_id: Mapped[int | None] = mapped_column(ForeignKey("purchased_parts.id", ondelete="SET NULL"))
    acc_design: Mapped[float | None] = mapped_column(Float)
    acc_measured: Mapped[float | None] = mapped_column(Float)
    repeat_measured: Mapped[float | None] = mapped_column(Float)
    backlash: Mapped[float | None] = mapped_column(Float)
    verdict: Mapped[str] = mapped_column(String(16), default="unknown", index=True)  # good / issue / unknown
    summary: Mapped[str] = mapped_column(Text, default="")
    # P88 設計檢查重點：[{id, text, refs:[{type,id,number}], source:"ai"|"manual"}]
    checks: Mapped[list] = mapped_column(JSON, default=list)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    model_document: Mapped[Document | None] = relationship(foreign_keys=[model_document_id])
    project: Mapped[Project | None] = relationship()
    roller_part: Mapped["PurchasedPart | None"] = relationship()
    created_by: Mapped[User | None] = relationship()
    links: Mapped[list["CamCaseLink"]] = relationship(back_populates="case", order_by="CamCaseLink.id", cascade="all, delete-orphan")


class CamCaseLink(Base):
    """案例連結：calc 計算紀錄（calc_runs）或 document 圖面；role 為圖面用途。"""

    __tablename__ = "cam_case_links"
    __table_args__ = (UniqueConstraint("case_id", "kind", "ref_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("cam_cases.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    ref_id: Mapped[int] = mapped_column(Integer, index=True)
    role: Mapped[str] = mapped_column(String(16), default="")

    case: Mapped[CamCase] = relationship(back_populates="links")


class CamCaseReview(Base):
    """P88 AI 經驗彙整草稿：AI 建議的摘要、判定、主要問題與檢查重點；人工套用後才寫入案例。"""

    __tablename__ = "cam_case_reviews"

    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("cam_cases.id", ondelete="CASCADE"), index=True)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    sources: Mapped[list] = mapped_column(JSON, default=list)  # [{n, type, id, number, title, link}]
    provider: Mapped[str] = mapped_column(String(32), default="")
    model: Mapped[str] = mapped_column(String(100), default="")
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)  # draft / applied / dismissed
    applied: Mapped[dict | None] = mapped_column(JSON)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    case: Mapped[CamCase] = relationship()
    created_by: Mapped[User | None] = relationship(foreign_keys=[created_by_id])
    decided_by: Mapped[User | None] = relationship(foreign_keys=[decided_by_id])


class SystemUpdate(Base):
    """P89 線上更新紀錄：更新包驗證結果、執行狀態與步驟記錄（由 updater 容器回寫的 status.json 同步）。"""

    __tablename__ = "system_updates"

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(16), default="package")  # package / github
    from_version: Mapped[str] = mapped_column(String(32), default="")
    to_version: Mapped[str] = mapped_column(String(32), default="")
    commit: Mapped[str] = mapped_column(String(64), default="")
    package_name: Mapped[str] = mapped_column(String(200), default="")
    sha256: Mapped[str] = mapped_column(String(64), default="")
    size: Mapped[int] = mapped_column(BigInteger, default=0)
    has_images: Mapped[bool] = mapped_column(default=False)
    notes: Mapped[str] = mapped_column(Text, default="")
    # validated / queued / running / succeeded / failed / rolled_back / cancelled
    status: Mapped[str] = mapped_column(String(16), default="validated", index=True)
    steps: Mapped[list] = mapped_column(JSON, default=list)
    log: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str] = mapped_column(Text, default="")
    notice_minutes: Mapped[int] = mapped_column(Integer, default=0)
    requested_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    requested_by: Mapped[User | None] = relationship()


class EcrAiReview(Base):
    """P90 設計變更影響 AI 分析草稿：影響摘要、檢查清單、過去類似變更與問題、建議補加文件；人工勾選套用後才寫入 ECR。"""

    __tablename__ = "ecr_ai_reviews"

    id: Mapped[int] = mapped_column(primary_key=True)
    ecr_id: Mapped[int] = mapped_column(ForeignKey("change_requests.id", ondelete="CASCADE"), index=True)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    sources: Mapped[list] = mapped_column(JSON, default=list)  # [{n, type, id, number, title, link}]
    candidates: Mapped[list] = mapped_column(JSON, default=list)  # [{d, id, number, title, reason}]
    provider: Mapped[str] = mapped_column(String(32), default="")
    model: Mapped[str] = mapped_column(String(100), default="")
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)  # draft / applied / dismissed
    applied: Mapped[dict | None] = mapped_column(JSON)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    ecr: Mapped[ChangeRequest] = relationship()
    created_by: Mapped[User | None] = relationship(foreign_keys=[created_by_id])
    decided_by: Mapped[User | None] = relationship(foreign_keys=[decided_by_id])


class DrAiReview(Base):
    """P91 設計審查 AI 助理草稿：會前審查重點（prep）、會後決議與待辦（minutes）、閘門過關檢查（gate）；人工勾選套用後才寫入。"""

    __tablename__ = "dr_ai_reviews"

    id: Mapped[int] = mapped_column(primary_key=True)
    target_type: Mapped[str] = mapped_column(String(8), index=True)  # dr / gate
    target_id: Mapped[int] = mapped_column(Integer, index=True)  # dr：design_reviews.id；gate：projects.id
    gate_key: Mapped[str] = mapped_column(String(32), default="")
    kind: Mapped[str] = mapped_column(String(16), index=True)  # prep / minutes / gate
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    sources: Mapped[list] = mapped_column(JSON, default=list)
    candidates: Mapped[dict] = mapped_column(JSON, default=dict)  # minutes：{users:[{u,id,name}], docs:[{d,id,number,title}]}
    provider: Mapped[str] = mapped_column(String(32), default="")
    model: Mapped[str] = mapped_column(String(100), default="")
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)  # draft / applied / dismissed
    applied: Mapped[dict | None] = mapped_column(JSON)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    created_by: Mapped[User | None] = relationship(foreign_keys=[created_by_id])
    decided_by: Mapped[User | None] = relationship(foreign_keys=[decided_by_id])


class TrainingPath(Base):
    """P92 新人訓練學習路徑：分階段，每階段有項目（help／lesson／cam／document／task）與小測驗。"""

    __tablename__ = "training_paths"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    audience: Mapped[str] = mapped_column(String(100), default="")
    # [{key, name, items:[{key, type, ref_id, title, note, required}], quiz:{pass_score, questions:[{q, options[4], answer, explain}]}}]
    stages: Mapped[list] = mapped_column(JSON, default=list)
    is_active: Mapped[bool] = mapped_column(default=True)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    created_by: Mapped[User | None] = relationship()


class TrainingEnrollment(Base):
    """P92 學員的訓練：指派時複製路徑（path_snapshot），進度、測驗、導師階段簽核與主管結訓。"""

    __tablename__ = "training_enrollments"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    path_id: Mapped[int | None] = mapped_column(ForeignKey("training_paths.id", ondelete="SET NULL"), index=True)
    path_name: Mapped[str] = mapped_column(String(100), default="")
    path_snapshot: Mapped[list] = mapped_column(JSON, default=list)
    mentor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    manager_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    start_on: Mapped[date] = mapped_column(Date)
    due_on: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)  # active / completed / cancelled
    progress: Mapped[dict] = mapped_column(JSON, default=dict)  # {stage: {item: {state, at, by, note, reason}}}
    quiz: Mapped[dict] = mapped_column(JSON, default=dict)  # {stage: {tries, best, last, passed, at}}
    stage_signoff: Mapped[dict] = mapped_column(JSON, default=dict)  # {stage: {by, by_id, at, comment}}
    final_signoff: Mapped[dict | None] = mapped_column(JSON)
    reminded_on: Mapped[date | None] = mapped_column(Date)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    user: Mapped[User] = relationship(foreign_keys=[user_id])
    mentor: Mapped[User | None] = relationship(foreign_keys=[mentor_id])
    manager: Mapped[User | None] = relationship(foreign_keys=[manager_id])


class TrainingQuizDraft(Base):
    """P92 AI 草擬的訓練測驗題目：主管勾選後才加入路徑題庫。"""

    __tablename__ = "training_quiz_drafts"

    id: Mapped[int] = mapped_column(primary_key=True)
    path_id: Mapped[int] = mapped_column(ForeignKey("training_paths.id", ondelete="CASCADE"), index=True)
    stage_key: Mapped[str] = mapped_column(String(32), default="")
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    sources: Mapped[list] = mapped_column(JSON, default=list)
    provider: Mapped[str] = mapped_column(String(32), default="")
    model: Mapped[str] = mapped_column(String(100), default="")
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)  # draft / applied / dismissed
    applied: Mapped[dict | None] = mapped_column(JSON)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    created_by: Mapped[User | None] = relationship()


class Inquiry(Base):
    """P93 客戶詢價技術評估：業務或工程師登記客戶需求，系統對照機種規格表、凸輪案例與設計經驗，工程師評估後回覆，接單可轉專案。"""

    __tablename__ = "inquiries"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    customer: Mapped[str] = mapped_column(String(200), default="", index=True)
    contact: Mapped[str] = mapped_column(String(200), default="")
    product_type: Mapped[str] = mapped_column(String(16), default="rotary4")  # rotary4 / rotary5 / head / other
    application: Mapped[str] = mapped_column(Text, default="")
    quantity: Mapped[int | None] = mapped_column(Integer)
    reply_due: Mapped[date | None] = mapped_column(Date)
    notes: Mapped[str] = mapped_column(Text, default="")
    document_ids: Mapped[list] = mapped_column(JSON, default=list)
    items: Mapped[list] = mapped_column(JSON, default=list)
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    # draft / evaluating / replied / won / lost / cancelled
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    evaluation: Mapped[dict | None] = mapped_column(JSON)
    history: Mapped[list] = mapped_column(JSON, default=list)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    replied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lost_reason: Mapped[str] = mapped_column(Text, default="")
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), index=True)
    estimate_id: Mapped[int | None] = mapped_column(ForeignKey("cost_estimates.id", ondelete="SET NULL"))
    reminded_on: Mapped[date | None] = mapped_column(Date)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    assignee: Mapped[User | None] = relationship(foreign_keys=[assignee_id])
    created_by: Mapped[User | None] = relationship(foreign_keys=[created_by_id])
    project: Mapped[Project | None] = relationship()


class InquiryAiDraft(Base):
    """P93 AI 草擬的詢價評估：工程師逐欄勾選後才寫入評估。"""

    __tablename__ = "inquiry_ai_drafts"

    id: Mapped[int] = mapped_column(primary_key=True)
    inquiry_id: Mapped[int] = mapped_column(ForeignKey("inquiries.id", ondelete="CASCADE"), index=True)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    sources: Mapped[list] = mapped_column(JSON, default=list)
    provider: Mapped[str] = mapped_column(String(32), default="")
    model: Mapped[str] = mapped_column(String(100), default="")
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)  # draft / applied / dismissed
    applied: Mapped[dict | None] = mapped_column(JSON)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    created_by: Mapped[User | None] = relationship()


# ---------------------------------------------------------------- P97 出貨精度檢驗


class _PrecisionItemCols:
    seq: Mapped[int] = mapped_column(Integer, default=0)
    group: Mapped[str] = mapped_column(String(12), default="geometry")  # index / geometry / backlash / run
    name: Mapped[str] = mapped_column(String(200))
    method: Mapped[str] = mapped_column(Text, default="")
    standard: Mapped[str] = mapped_column(String(100), default="")
    unit: Mapped[str] = mapped_column(String(16), default="")
    kind: Mapped[str] = mapped_column(String(12), default="value")  # iso230 / value / readings / temp / stiffness
    spec_max: Mapped[float | None] = mapped_column(Float)
    spec_min: Mapped[float | None] = mapped_column(Float)
    spec_a: Mapped[float | None] = mapped_column(Float)
    spec_r: Mapped[float | None] = mapped_column(Float)
    spec_b: Mapped[float | None] = mapped_column(Float)
    required: Mapped[bool] = mapped_column(default=True, server_default=true())
    params: Mapped[dict | None] = mapped_column(JSON, default=dict)


class PrecisionTemplate(Base):
    """機種（頂層組立）的出貨精度檢驗範本。"""

    __tablename__ = "precision_templates"

    id: Mapped[int] = mapped_column(primary_key=True)
    model_document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), unique=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    environment: Mapped[str] = mapped_column(Text, default="")
    rev: Mapped[int] = mapped_column(Integer, default=1)
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    model: Mapped[Document] = relationship()
    updated_by: Mapped[User | None] = relationship()
    items: Mapped[list["PrecisionTemplateItem"]] = relationship(
        order_by="PrecisionTemplateItem.seq", cascade="all, delete-orphan", passive_deletes=True)


class PrecisionTemplateItem(_PrecisionItemCols, Base):
    __tablename__ = "precision_template_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    template_id: Mapped[int] = mapped_column(ForeignKey("precision_templates.id", ondelete="CASCADE"), index=True)


class PrecisionTest(Base):
    """機台的出貨精度檢驗單：建立時從範本複製項目。"""

    __tablename__ = "precision_tests"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    machine_id: Mapped[int] = mapped_column(ForeignKey("machines.id", ondelete="CASCADE"), index=True)
    template_rev: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(10), default="draft", index=True)  # draft / completed / approved / cancelled
    result: Mapped[str] = mapped_column(String(10), default="")  # pass / fail / deviation
    ambient_temp: Mapped[float | None] = mapped_column(Float)
    tested_on: Mapped[date | None] = mapped_column(Date)
    gauge_ids: Mapped[list | None] = mapped_column(JSON, default=list)
    note: Mapped[str] = mapped_column(Text, default="")
    deviation_note: Mapped[str] = mapped_column(Text, default="")
    comp_job_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)  # P98 再驗單
    cancel_reason: Mapped[str] = mapped_column(Text, default="")
    tested_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    machine: Mapped[Machine] = relationship()
    tested_by: Mapped[User | None] = relationship(foreign_keys=[tested_by_id])
    approved_by: Mapped[User | None] = relationship(foreign_keys=[approved_by_id])
    created_by: Mapped[User | None] = relationship(foreign_keys=[created_by_id])
    items: Mapped[list["PrecisionTestItem"]] = relationship(
        order_by="PrecisionTestItem.seq", cascade="all, delete-orphan", passive_deletes=True)


class PrecisionTestItem(_PrecisionItemCols, Base):
    __tablename__ = "precision_test_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    test_id: Mapped[int] = mapped_column(ForeignKey("precision_tests.id", ondelete="CASCADE"), index=True)
    template_spec: Mapped[dict | None] = mapped_column(JSON)  # 範本原本的容許值（覆寫比對用）
    override_reason: Mapped[str] = mapped_column(Text, default="")
    na: Mapped[bool] = mapped_column(default=False, server_default=false())
    data: Mapped[dict | None] = mapped_column(JSON)
    results: Mapped[dict | None] = mapped_column(JSON)
    judge: Mapped[str] = mapped_column(String(8), default="")
    photo_key: Mapped[str] = mapped_column(String(255), default="")
    measured_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    measured_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    measured_by: Mapped[User | None] = relationship()


# ---------------------------------------------------------------- P98 分度補償


class CompJob(Base):
    """分度補償工作：由 P97 的 ISO 230-2 實測算螺距與背隙補償，寫入機台參數後再驗。"""

    __tablename__ = "comp_jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(20), unique=True)
    machine_id: Mapped[int] = mapped_column(ForeignKey("machines.id", ondelete="CASCADE"), index=True)
    source_test_id: Mapped[int | None] = mapped_column(ForeignKey("precision_tests.id", ondelete="SET NULL"), nullable=True, index=True)
    source_item_id: Mapped[int | None] = mapped_column(ForeignKey("precision_test_items.id", ondelete="SET NULL"), nullable=True)
    axis: Mapped[str] = mapped_column(String(16), default="A")
    controller: Mapped[str] = mapped_column(String(12), default="fanuc")
    settings: Mapped[dict] = mapped_column(JSON, default=dict)
    source: Mapped[dict] = mapped_column(JSON, default=dict)  # 量測格子快照與現有補償
    table: Mapped[dict] = mapped_column(JSON, default=dict)
    predicted: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(12), default="draft")  # draft / written / verified / cancelled
    note: Mapped[str] = mapped_column(Text, default="")
    cancel_reason: Mapped[str] = mapped_column(Text, default="")
    param_set_version: Mapped[int | None] = mapped_column(Integer)
    verify_test_id: Mapped[int | None] = mapped_column(ForeignKey("precision_tests.id", ondelete="SET NULL"), nullable=True)
    written_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    written_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    machine: Mapped[Machine] = relationship()
    source_test: Mapped["PrecisionTest | None"] = relationship(foreign_keys=[source_test_id])
    verify_test: Mapped["PrecisionTest | None"] = relationship(foreign_keys=[verify_test_id])
    written_by: Mapped[User | None] = relationship(foreign_keys=[written_by_id])
    created_by: Mapped[User | None] = relationship(foreign_keys=[created_by_id])


class PreloadSpec(Base):
    """P99 機種的滾齒凸輪預壓規格：偏心套與凸輪幾何、量測位置數、各量測項目的容許值（可設選填）。"""

    __tablename__ = "preload_specs"

    id: Mapped[int] = mapped_column(primary_key=True)
    model_document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), unique=True)
    geometry: Mapped[dict] = mapped_column(JSON, default=dict)
    positions: Mapped[int] = mapped_column(Integer, default=8)
    items: Mapped[dict] = mapped_column(JSON, default=dict)
    note: Mapped[str] = mapped_column(Text, default="")
    rev: Mapped[int] = mapped_column(Integer, default=1)
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    model: Mapped[Document] = relationship()
    updated_by: Mapped[User | None] = relationship()


class PreloadRecord(Base):
    """P99 一台機台的預壓調整紀錄（組裝或回廠重調），依回合記錄調整值與量測值。"""

    __tablename__ = "preload_records"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(20), unique=True)
    machine_id: Mapped[int] = mapped_column(ForeignKey("machines.id", ondelete="CASCADE"), index=True)
    model_document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(12), default="assembly")  # assembly / service
    assembly_record_id: Mapped[int | None] = mapped_column(ForeignKey("assembly_records.id", ondelete="SET NULL"), nullable=True, index=True)
    assembly_step_seq: Mapped[int | None] = mapped_column(Integer)
    assembly_check_key: Mapped[str | None] = mapped_column(String(40))
    service_order_id: Mapped[int | None] = mapped_column(ForeignKey("service_orders.id", ondelete="SET NULL"), nullable=True, index=True)
    spec_snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(12), default="open")  # open / accepted / cancelled
    final_round: Mapped[int | None] = mapped_column(Integer)
    result: Mapped[str] = mapped_column(String(12), default="")  # pass / deviation
    deviation_note: Mapped[str] = mapped_column(Text, default="")
    note: Mapped[str] = mapped_column(Text, default="")
    cancel_reason: Mapped[str] = mapped_column(Text, default="")
    accepted_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    machine: Mapped[Machine] = relationship()
    service_order: Mapped["ServiceOrder | None"] = relationship()
    accepted_by: Mapped[User | None] = relationship(foreign_keys=[accepted_by_id])
    created_by: Mapped[User | None] = relationship(foreign_keys=[created_by_id])
    rounds: Mapped[list["PreloadRound"]] = relationship(back_populates="record", cascade="all, delete-orphan", order_by="PreloadRound.seq")


class PreloadRound(Base):
    """預壓調整的一個回合：偏心套角度、凸輪軸向位置與各項量測。"""

    __tablename__ = "preload_rounds"
    __table_args__ = (UniqueConstraint("record_id", "seq", name="uq_preload_rounds_seq"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    record_id: Mapped[int] = mapped_column(ForeignKey("preload_records.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    ecc_angle: Mapped[float | None] = mapped_column(Float)
    axial_pos: Mapped[float | None] = mapped_column(Float)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    results: Mapped[dict] = mapped_column(JSON, default=dict)
    judge: Mapped[str] = mapped_column(String(12), default="")  # pass / fail / incomplete
    suggestion: Mapped[dict | None] = mapped_column(JSON)
    note: Mapped[str] = mapped_column(Text, default="")
    photo_key: Mapped[str | None] = mapped_column(String(200))
    by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=utcnow)

    record: Mapped[PreloadRecord] = relationship(back_populates="rounds")
    by: Mapped[User | None] = relationship()


class ClampSpec(Base):
    """P100 機種的夾緊器規格：每組夾緊器（夾緊或剎車）的設計扭矩、量測項目與容許值（可設選填）。"""

    __tablename__ = "clamp_specs"

    id: Mapped[int] = mapped_column(primary_key=True)
    model_document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), unique=True)
    clampers: Mapped[list] = mapped_column(JSON, default=list)
    note: Mapped[str] = mapped_column(Text, default="")
    rev: Mapped[int] = mapped_column(Integer, default=1)
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    model: Mapped[Document] = relationship()
    updated_by: Mapped[User | None] = relationship()


class ClampTest(Base):
    """P100 一台機台的夾緊與剎車測試單（組裝、出貨或回廠複測）。"""

    __tablename__ = "clamp_tests"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(20), unique=True)
    machine_id: Mapped[int] = mapped_column(ForeignKey("machines.id", ondelete="CASCADE"), index=True)
    model_document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(12), default="ship")  # assembly / ship / service
    assembly_record_id: Mapped[int | None] = mapped_column(ForeignKey("assembly_records.id", ondelete="SET NULL"), nullable=True, index=True)
    assembly_step_seq: Mapped[int | None] = mapped_column(Integer)
    assembly_check_key: Mapped[str | None] = mapped_column(String(40))
    service_order_id: Mapped[int | None] = mapped_column(ForeignKey("service_orders.id", ondelete="SET NULL"), nullable=True, index=True)
    spec_snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(12), default="open")  # open / accepted / cancelled
    result: Mapped[str] = mapped_column(String(12), default="")  # pass / deviation
    deviation_note: Mapped[str] = mapped_column(Text, default="")
    note: Mapped[str] = mapped_column(Text, default="")
    cancel_reason: Mapped[str] = mapped_column(Text, default="")
    accepted_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    machine: Mapped[Machine] = relationship()
    service_order: Mapped["ServiceOrder | None"] = relationship()
    accepted_by: Mapped[User | None] = relationship(foreign_keys=[accepted_by_id])
    created_by: Mapped[User | None] = relationship(foreign_keys=[created_by_id])
    items: Mapped[list["ClampTestItem"]] = relationship(back_populates="test", cascade="all, delete-orphan", order_by="ClampTestItem.id")


class ClampTestItem(Base):
    """測試單裡一組夾緊器的量測資料與判定。"""

    __tablename__ = "clamp_test_items"
    __table_args__ = (UniqueConstraint("test_id", "clamper_key", name="uq_clamp_test_items_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    test_id: Mapped[int] = mapped_column(ForeignKey("clamp_tests.id", ondelete="CASCADE"), index=True)
    clamper_key: Mapped[str] = mapped_column(String(40))
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    results: Mapped[dict] = mapped_column(JSON, default=dict)
    judge: Mapped[str] = mapped_column(String(12), default="")  # pass / fail / incomplete
    note: Mapped[str] = mapped_column(Text, default="")
    photo_key: Mapped[str | None] = mapped_column(String(200))
    by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=utcnow)

    test: Mapped[ClampTest] = relationship(back_populates="items")
    by: Mapped[User | None] = relationship()


class LubeOil(Base):
    """P101 油品主檔：潤滑油、油脂、油壓油、齒輪油，含黏度等級與替代品。"""

    __tablename__ = "lube_oils"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    category: Mapped[str] = mapped_column(String(12), default="oil")  # oil / grease / hydraulic / gear
    vg: Mapped[float | None] = mapped_column(Float)
    nlgi: Mapped[str] = mapped_column(String(8), default="")
    base: Mapped[str] = mapped_column(String(12), default="mineral")  # mineral / pao / ester
    nu40: Mapped[float | None] = mapped_column(Float)
    nu100: Mapped[float | None] = mapped_column(Float)
    maker: Mapped[str] = mapped_column(String(80), default="")
    model: Mapped[str] = mapped_column(String(80), default="")
    alternates: Mapped[list] = mapped_column(JSON, default=list)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    note: Mapped[str] = mapped_column(Text, default="")
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class LubeSpec(Base):
    """P101 機種的潤滑點：油品、加注量、方式、換油週期（月數與運轉時數擇先到）與回廠檢查項目。"""

    __tablename__ = "lube_specs"

    id: Mapped[int] = mapped_column(primary_key=True)
    model_document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), unique=True)
    points: Mapped[list] = mapped_column(JSON, default=list)
    hours_per_day: Mapped[float] = mapped_column(Float, default=16.0)
    note: Mapped[str] = mapped_column(Text, default="")
    rev: Mapped[int] = mapped_column(Integer, default=1)
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    model: Mapped[Document] = relationship()
    updated_by: Mapped[User | None] = relationship()


class LubeRecord(Base):
    """P101 一台機台的潤滑紀錄（組裝加注、出貨加注、換油、回廠檢查）。"""

    __tablename__ = "lube_records"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(20), unique=True)
    machine_id: Mapped[int] = mapped_column(ForeignKey("machines.id", ondelete="CASCADE"), index=True)
    model_document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(12), default="ship")  # assembly / ship / change / service
    assembly_record_id: Mapped[int | None] = mapped_column(ForeignKey("assembly_records.id", ondelete="SET NULL"), nullable=True, index=True)
    assembly_step_seq: Mapped[int | None] = mapped_column(Integer)
    assembly_check_key: Mapped[str | None] = mapped_column(String(40))
    service_order_id: Mapped[int | None] = mapped_column(ForeignKey("service_orders.id", ondelete="SET NULL"), nullable=True, index=True)
    run_hours: Mapped[float | None] = mapped_column(Float)
    done_on: Mapped[date | None] = mapped_column(Date)
    spec_snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(12), default="open")  # open / accepted / cancelled
    result: Mapped[str] = mapped_column(String(12), default="")  # pass / deviation
    deviation_note: Mapped[str] = mapped_column(Text, default="")
    note: Mapped[str] = mapped_column(Text, default="")
    cancel_reason: Mapped[str] = mapped_column(Text, default="")
    accepted_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    machine: Mapped[Machine] = relationship()
    service_order: Mapped["ServiceOrder | None"] = relationship()
    accepted_by: Mapped[User | None] = relationship(foreign_keys=[accepted_by_id])
    created_by: Mapped[User | None] = relationship(foreign_keys=[created_by_id])
    items: Mapped[list["LubeRecordItem"]] = relationship(back_populates="record", cascade="all, delete-orphan", order_by="LubeRecordItem.id")


class LubeRecordItem(Base):
    """潤滑紀錄裡一個潤滑點：動作、油品、批號、量與檢查判定。"""

    __tablename__ = "lube_record_items"
    __table_args__ = (UniqueConstraint("record_id", "point_key", name="uq_lube_record_items_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    record_id: Mapped[int] = mapped_column(ForeignKey("lube_records.id", ondelete="CASCADE"), index=True)
    point_key: Mapped[str] = mapped_column(String(40))
    action: Mapped[str] = mapped_column(String(12), default="checked")  # filled / changed / topped / checked
    oil_id: Mapped[int | None] = mapped_column(ForeignKey("lube_oils.id", ondelete="SET NULL"), nullable=True)
    lot: Mapped[str] = mapped_column(String(60), default="")
    qty: Mapped[float | None] = mapped_column(Float)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    results: Mapped[dict] = mapped_column(JSON, default=dict)
    judge: Mapped[str] = mapped_column(String(12), default="")  # pass / fail / incomplete
    note: Mapped[str] = mapped_column(Text, default="")
    photo_key: Mapped[str | None] = mapped_column(String(200))
    by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=utcnow)

    record: Mapped[LubeRecord] = relationship(back_populates="items")
    oil: Mapped[LubeOil | None] = relationship()
    by: Mapped[User | None] = relationship()


# ---------------------------------------------------------------- P106 工作行事曆、加班規劃、週報


class CalendarDay(Base):
    """例外日：平日放假（holiday）或週末補班（workday）。沒列到的依週一到週五。"""

    __tablename__ = "calendar_days"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    kind: Mapped[str] = mapped_column(String(8))  # holiday / workday
    name: Mapped[str] = mapped_column(String(100), default="")


class LeaveDay(Base):
    """請假日期，只用來算工作量與排程；不記假別與原因。"""

    __tablename__ = "leave_days"
    __table_args__ = (UniqueConstraint("user_id", "day", name="uq_leave_day"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    day: Mapped[date] = mapped_column(Date, index=True)
    part: Mapped[str] = mapped_column(String(4), default="full")  # full / am / pm

    user: Mapped[User] = relationship()


class Overtime(Base):
    """加班規劃。時間是公司當地時間（不含時區），跨日整筆歸開始日。"""

    __tablename__ = "overtimes"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    start_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    end_at: Mapped[datetime] = mapped_column(DateTime)
    break_minutes: Mapped[int] = mapped_column(Integer, default=0)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), index=True)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("work_tasks.id", ondelete="SET NULL"), index=True)
    content: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)  # pending / approved / rejected / cancelled
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reject_reason: Mapped[str] = mapped_column(Text, default="")
    reminded_on: Mapped[date | None] = mapped_column(Date)
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    user: Mapped[User] = relationship(foreign_keys=[user_id])
    decided_by: Mapped[User | None] = relationship(foreign_keys=[decided_by_id])
    project: Mapped[Project | None] = relationship()
    task: Mapped["WorkTask | None"] = relationship()

    @property
    def minutes(self) -> int:
        return int((self.end_at - self.start_at).total_seconds() // 60) - self.break_minutes


class WeeklyReport(Base):
    """週報。data 是產生當時的快照，定稿後不再變動。"""

    __tablename__ = "weekly_reports"
    __table_args__ = (UniqueConstraint("target", "cutoff", name="uq_weekly_report"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    target: Mapped[str] = mapped_column(String(16), index=True)  # dept / u<使用者 id>
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    cutoff: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    automatic: Mapped[bool] = mapped_column(Boolean, default=True)
    data: Mapped[dict] = mapped_column(JSON)
    note: Mapped[str] = mapped_column(Text, default="")  # 本人說明
    manager_note: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(8), default="draft", index=True)  # draft / final
    finalized_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    finalized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped[User | None] = relationship(foreign_keys=[user_id])
    finalized_by: Mapped[User | None] = relationship(foreign_keys=[finalized_by_id])


# ---------------------------------------------------------------- P108 匯入舊專案管理系統


class LegacyImport(Base):
    """讀取一份舊系統備份。check＝切換後檢查，只比對不匯入。"""

    __tablename__ = "legacy_imports"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    purpose: Mapped[str] = mapped_column(String(8), default="import")  # import / check
    source: Mapped[str] = mapped_column(String(8), default="upload")  # upload / mount（NAS 匯入資料夾）
    path: Mapped[str] = mapped_column(String(500), default="")  # upload：儲存位置；mount：相對路徑。刪除後清空
    size: Mapped[int] = mapped_column(BigInteger, default=0)
    # reading 讀取中 → ready 可確認 → importing → done；清除試匯後回到 ready；讀不出來是 failed
    status: Mapped[str] = mapped_column(String(12), default="reading", index=True)
    mode: Mapped[str] = mapped_column(String(8), default="")  # trial 試匯 / final 正式，已匯入時才有值
    core_done: Mapped[bool] = mapped_column(default=False, server_default=false())  # 人員、專案與工作已寫入，剩下附件與 PDF
    message: Mapped[str] = mapped_column(Text, default="")
    progress: Mapped[int] = mapped_column(Integer, default=0)
    total: Mapped[int] = mapped_column(Integer, default=0)
    beat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    summary: Mapped[dict] = mapped_column(JSON, default=dict)  # 舊系統各類筆數、備份時間、設定與不帶入的項目
    created: Mapped[dict] = mapped_column(JSON, default=dict)  # 匯入時新增的資料 {資料表: [id]}，清除試匯時用
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    created_by: Mapped[User | None] = relationship()


class LegacyRow(Base):
    """舊系統的一筆資料：匯入前是預覽，匯入後是對照表；action=archive 的就是唯讀封存。"""

    __tablename__ = "legacy_rows"
    __table_args__ = (UniqueConstraint("import_id", "kind", "legacy_id", name="uq_legacy_row"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    import_id: Mapped[int] = mapped_column(ForeignKey("legacy_imports.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(12), index=True)  # user/project/task/issue/form/overtime/report/leave/holiday/file/pdf/other
    legacy_id: Mapped[str] = mapped_column(String(100), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    parent_id: Mapped[str] = mapped_column(String(100), default="", index=True)  # 所屬專案或工作的舊編號
    owner_id: Mapped[str] = mapped_column(String(100), default="", index=True)  # 負責人的舊編號
    title: Mapped[str] = mapped_column(String(255), default="")
    status: Mapped[str] = mapped_column(String(32), default="")  # 舊系統的狀態文字
    day: Mapped[date | None] = mapped_column(Date, index=True)
    body: Mapped[dict] = mapped_column(JSON, default=dict)
    search_text: Mapped[str] = mapped_column(Text, default="")
    action: Mapped[str] = mapped_column(String(8), default="", index=True)  # import 帶入 / archive 封存 / skip 不帶入
    reason: Mapped[str] = mapped_column(Text, default="")
    problem: Mapped[str] = mapped_column(Text, default="")  # 要先處理才能匯入
    notes: Mapped[list] = mapped_column(JSON, default=list)  # 匯入時的調整說明
    result: Mapped[str] = mapped_column(String(8), default="", index=True)  # done / error，空白＝還沒處理
    error: Mapped[str] = mapped_column(Text, default="")
    target_type: Mapped[str] = mapped_column(String(16), default="")
    target_id: Mapped[int | None] = mapped_column(Integer)
    file_key: Mapped[str] = mapped_column(String(255), default="")  # 封存的附件


class LegacyChoice(Base):
    """管理員確認過的對應，用舊系統編號記住：換一份新備份、清除重匯或帶到正式機都不用重做。"""

    __tablename__ = "legacy_choices"
    __table_args__ = (UniqueConstraint("kind", "legacy_id", name="uq_legacy_choice"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(12))  # user / project / pdf
    legacy_id: Mapped[str] = mapped_column(String(100))
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# ---------------------------------------------------------------- P109：業務需求單、訂單與交期


class SalesRequest(Base):
    """需求單：業務交代設計部的事。派工後對應一項工作，完成與日期由工作帶回。"""

    __tablename__ = "sales_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    kind: Mapped[str] = mapped_column(String(50))
    note: Mapped[str] = mapped_column(Text)
    customer: Mapped[str] = mapped_column(String(200), default="", index=True)
    wanted_on: Mapped[date] = mapped_column(Date)  # 業務希望完成日
    promised_on: Mapped[date | None] = mapped_column(Date)  # 主管回覆的預計完成日
    # waiting 待派工 / need_info 待補充 / doing 進行中 / confirming 待業務確認 / closed 已結案 / cancelled 已取消
    status: Mapped[str] = mapped_column(String(12), default="waiting", index=True)
    question: Mapped[str] = mapped_column(Text, default="")  # 請業務補充的內容
    requester_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))  # 設計部代開時不是業務本人
    task_id: Mapped[int | None] = mapped_column(ForeignKey("work_tasks.id", ondelete="SET NULL"), unique=True)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("sales_orders.id", ondelete="SET NULL"), index=True)
    inquiry_id: Mapped[int | None] = mapped_column(ForeignKey("inquiries.id", ondelete="SET NULL"), index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # 最近一次完成、開始等業務確認
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    auto_closed: Mapped[bool] = mapped_column(default=False, server_default=false())
    reminded_on: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    requester: Mapped[User] = relationship(foreign_keys=[requester_id])
    created_by: Mapped[User | None] = relationship(foreign_keys=[created_by_id])
    task: Mapped["WorkTask | None"] = relationship(back_populates="request")
    order: Mapped["SalesOrder | None"] = relationship(back_populates="requests")
    inquiry: Mapped["Inquiry | None"] = relationship()
    files: Mapped[list["SalesFile"]] = relationship(back_populates="request", order_by="SalesFile.id", cascade="all, delete-orphan")
    events: Mapped[list["SalesEvent"]] = relationship(back_populates="request", order_by="SalesEvent.id", cascade="all, delete-orphan")


class SalesOrder(Base):
    """訂單：設計部收到藍單後登錄。各階段進度由工作、組裝紀錄、檢驗與出貨日推算，沒有資料的部分人工回報。"""

    __tablename__ = "sales_orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(64), unique=True, index=True)  # 藍單號
    customer: Mapped[str] = mapped_column(String(200), index=True)
    sales_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)  # 負責業務
    ordered_on: Mapped[date] = mapped_column(Date)  # 接單日，推算各階段預定日的起點
    due_on: Mapped[date] = mapped_column(Date, index=True)  # 交期
    expected_on: Mapped[date | None] = mapped_column(Date)  # 預計出貨日，空白 = 依交期
    design_need: Mapped[str] = mapped_column(String(8), default="reuse")  # reuse 沿用 / modify 修改 / new 新設計
    special: Mapped[str] = mapped_column(Text, default="")  # 特殊要求
    status: Mapped[str] = mapped_column(String(10), default="open", index=True)  # open / shipped / cancelled
    shipped_on: Mapped[date | None] = mapped_column(Date)
    check_status: Mapped[str] = mapped_column(String(8), default="pending")  # 業務核對：pending / ok / wrong
    check_note: Mapped[str] = mapped_column(Text, default="")
    inquiry_id: Mapped[int | None] = mapped_column(ForeignKey("inquiries.id", ondelete="SET NULL"), index=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), index=True)
    # 上次比對的結果：有變化才記錄與通知
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    sales: Mapped[User | None] = relationship(foreign_keys=[sales_id])
    created_by: Mapped[User | None] = relationship(foreign_keys=[created_by_id])
    inquiry: Mapped["Inquiry | None"] = relationship()
    project: Mapped[Project | None] = relationship()
    lines: Mapped[list["SalesOrderLine"]] = relationship(
        back_populates="order", order_by="SalesOrderLine.seq", cascade="all, delete-orphan"
    )
    stages: Mapped[list["SalesOrderStage"]] = relationship(
        back_populates="order", order_by="SalesOrderStage.seq", cascade="all, delete-orphan"
    )
    files: Mapped[list["SalesFile"]] = relationship(back_populates="order", order_by="SalesFile.id", cascade="all, delete-orphan")
    events: Mapped[list["SalesEvent"]] = relationship(back_populates="order", order_by="SalesEvent.id", cascade="all, delete-orphan")
    machines: Mapped[list["Machine"]] = relationship(back_populates="order", order_by="Machine.serial")
    requests: Mapped[list[SalesRequest]] = relationship(back_populates="order", order_by=SalesRequest.id)


class SalesOrderLine(Base):
    __tablename__ = "sales_order_lines"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("sales_orders.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer, default=0)
    model: Mapped[str] = mapped_column(String(200))  # 機型（藍單上的寫法）
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    accessory: Mapped[bool] = mapped_column(default=False, server_default=false())  # 配件：不建機台、不算台數
    spec: Mapped[str] = mapped_column(Text, default="")  # 規格與選配
    part_no: Mapped[str] = mapped_column(String(200), default="")  # 圖號或料號（藍單上的寫法）
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))  # 編號對得到文件庫時自動連結

    order: Mapped[SalesOrder] = relationship(back_populates="lines")
    document: Mapped["Document | None"] = relationship()


class SalesOrderStage(Base):
    __tablename__ = "sales_order_stages"
    __table_args__ = (UniqueConstraint("order_id", "key", name="uq_sales_order_stage"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("sales_orders.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    key: Mapped[str] = mapped_column(String(12))  # design / purchase / assembly / inspection / ship
    planned_on: Mapped[date | None] = mapped_column(Date)
    fixed: Mapped[bool] = mapped_column(default=False, server_default=false())  # 人工調過預定日，改交期時不重算
    status: Mapped[str] = mapped_column(String(12), default="")  # 人工回報：in_progress / done，空白 = 自動判斷
    done_on: Mapped[date | None] = mapped_column(Date)
    note: Mapped[str] = mapped_column(Text, default="")
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    order: Mapped[SalesOrder] = relationship(back_populates="stages")
    updated_by: Mapped[User | None] = relationship()


class SalesFile(Base):
    """需求單與訂單的附件；scan 是藍單掃描檔。"""

    __tablename__ = "sales_files"

    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int | None] = mapped_column(ForeignKey("sales_requests.id", ondelete="CASCADE"), index=True)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("sales_orders.id", ondelete="CASCADE"), index=True)
    scan: Mapped[bool] = mapped_column(default=False, server_default=false())
    key: Mapped[str] = mapped_column(String(255))
    name: Mapped[str] = mapped_column(String(255))
    ctype: Mapped[str] = mapped_column(String(100), default="application/octet-stream")
    size: Mapped[int] = mapped_column(BigInteger, default=0)
    by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    request: Mapped[SalesRequest | None] = relationship(back_populates="files")
    order: Mapped[SalesOrder | None] = relationship(back_populates="files")
    by: Mapped[User | None] = relationship()


class SalesEvent(Base):
    """需求單與訂單的經過。改單時 data 存前後差異；沒有 user 的是系統自動判斷。"""

    __tablename__ = "sales_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int | None] = mapped_column(ForeignKey("sales_requests.id", ondelete="CASCADE"), index=True)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("sales_orders.id", ondelete="CASCADE"), index=True)
    action: Mapped[str] = mapped_column(String(24), index=True)
    text: Mapped[str] = mapped_column(Text, default="")
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

    request: Mapped[SalesRequest | None] = relationship(back_populates="events")
    order: Mapped[SalesOrder | None] = relationship(back_populates="events")
    user: Mapped[User | None] = relationship()


class CustomerOwner(Base):
    """客戶由哪位業務負責：登錄藍單時預先帶入；沒有訂單的舊機台也靠它找到業務。"""

    __tablename__ = "customer_owners"

    id: Mapped[int] = mapped_column(primary_key=True)
    customer: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)

    user: Mapped[User] = relationship()


# ---------------------------------------------------------------- P110：LINE 通知與查詢


class LineAccount(Base):
    """PDM 帳號與 LINE 的綁定，一對一；封鎖官方帳號或解除綁定就刪除。"""

    __tablename__ = "line_accounts"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True)
    line_user_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    muted: Mapped[list] = mapped_column(JSON, default=list)  # 本人關閉的種類
    digest_on: Mapped[date | None] = mapped_column(Date)  # 最近一次處理每日彙整的日期
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # 最近一次在 LINE 操作

    user: Mapped[User] = relationship()


class LineCode(Base):
    """綁定碼：只存雜湊，10 分鐘有效，用過就刪除；一人同時只有一個。"""

    __tablename__ = "line_codes"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship()


class LineEvent(Base):
    """處理過的 LINE 事件：LINE 重送時不重複處理；bad 是綁定碼輸入錯誤，用來限制猜測。"""

    __tablename__ = "line_events"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    line_user_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    bad: Mapped[bool] = mapped_column(default=False, server_default=false())
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class LinePush(Base):
    """送到 LINE 的一則主動訊息（每人每次算一則）。送完就清空內容，只留結果。"""

    __tablename__ = "line_pushes"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    line_user_id: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(8))  # notice / digest / test
    items: Mapped[int] = mapped_column(Integer, default=1)  # 合併了幾件事
    payload: Mapped[dict | None] = mapped_column(JSON)  # 第一次送出時就固定，重試時內容相同
    retry_key: Mapped[str] = mapped_column(String(36))  # LINE 用它判斷是不是同一則，避免重複送達
    status: Mapped[str] = mapped_column(String(10), default="pending", index=True)  # pending / sent / failed / skipped / cancelled
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    error: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship()


class LineNotice(Base):
    """等待送到 LINE 的一件事；短時間內的多件事會合併成一則，夜間與假日的併入每日彙整。"""

    __tablename__ = "line_notices"
    __table_args__ = (UniqueConstraint("user_id", "key", name="uq_line_notice"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(80))  # 同一件事只通知一次
    kind: Mapped[str] = mapped_column(String(10))  # request / inquiry / order / service
    card: Mapped[dict] = mapped_column(JSON, default=dict)
    urgent: Mapped[bool] = mapped_column(default=False, server_default=false())  # 用量超過八成時仍馬上通知
    hold: Mapped[bool] = mapped_column(default=False, server_default=false())  # 併入每日彙整
    status: Mapped[str] = mapped_column(String(10), default="pending", index=True)  # pending / sent / skipped
    push_id: Mapped[int | None] = mapped_column(ForeignKey("line_pushes.id", ondelete="SET NULL"), index=True)
    ready_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

    user: Mapped[User] = relationship()

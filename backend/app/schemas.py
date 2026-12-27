from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models import (
    Decision,
    DocState,
    DocType,
    ECNStatus,
    ECRStatus,
    PartDocRole,
    PartStatus,
    ReviewKind,
    ReviewStatus,
    Role,
    StepMode,
    StepStatus,
)


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserOut(ORM):
    id: int
    username: str
    display_name: str
    email: str
    role: Role
    is_active: bool
    auth_source: str = "local"  # local／ldap
    synced_at: datetime | None = None
    department: str = ""
    pending_approval: bool = False
    must_change_password: bool = False
    reset_requested_at: datetime | None = None
    created_at: datetime | None = None
    # P104 職務權限
    jobs: list[str] = []
    needs_job: bool = False


class MeOut(UserOut):
    permissions: dict[str, str] = {}  # 模組 → view／edit／manage
    leads_projects: bool = False  # P105 是專案負責人


class UserBrief(ORM):
    id: int
    username: str
    display_name: str


class UserCreate(BaseModel):
    username: str = Field(min_length=2, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    display_name: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=8)
    email: str = Field(default="", max_length=200)
    department: str = Field(default="", max_length=100)
    role: Role = Role.engineer


USERNAME_PATTERN = r"^[A-Za-z0-9_.-]{2,64}$"


class SignupIn(BaseModel):
    username: str = Field(pattern=USERNAME_PATTERN)
    display_name: str = Field(min_length=1, max_length=128)
    department: str = Field(default="", max_length=100)
    email: str = Field(default="", max_length=200)
    password: str = Field(min_length=8, max_length=128)


class ForgotIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    note: str = Field(default="", max_length=300)


class PasswordChangeIn(BaseModel):
    old_password: str
    new_password: str = Field(min_length=8, max_length=128)


class MeUpdate(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=128)
    email: str | None = Field(default=None, max_length=200)
    department: str | None = Field(default=None, max_length=100)


class ApproveIn(BaseModel):
    role: Role = Role.viewer


class UserUpdate(BaseModel):
    display_name: str | None = None
    password: str | None = Field(default=None, min_length=8)
    email: str | None = Field(default=None, max_length=200)
    department: str | None = Field(default=None, max_length=100)
    role: Role | None = None
    is_active: bool | None = None


class ProjectIn(BaseModel):
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    workflow_template_id: int | None = None  # 只有管理員可以設定；沒送就不變更
    owner_id: int | None = None  # P105 專案負責人；沒送就不變更


class ProjectOut(ORM):
    id: int
    code: str
    name: str
    description: str
    workflow_template_id: int | None
    owner_id: int | None
    owner_name: str | None
    status: str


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
    ecn: "ECNRef | None" = None
    created_by: UserBrief
    created_at: datetime
    # CAD Worker（P6）：衍生檔種類（pdf／step／stl／png）與最新轉檔工作狀態
    renditions: list[str] = []
    cad: dict | None = None
    # 檔案內容（P12）：text／ocr／partial／no_text／failed／unsupported，空字串 = 尚未處理
    content_status: str = ""
    content_pages: int = 0
    ocr_pages: int = 0
    # 浮水印狀態（P13）：released／unreleased／superseded／obsolete，文字由 /api/watermark/status 的 labels 對應
    watermark_state: str = ""
    # 標題欄檢查（P23）：{status, stale, ignored, errors, warnings, messages, ignore_reason}
    titleblock: dict | None = None
    # 發行核准章（P24）：發行當下的簽核快照
    approval: dict | None = None
    # 圖面 QR 碼查詢代碼（P25，只有已發行版本）
    qr_token: str | None = None

    @classmethod
    def build(cls, v) -> "VersionOut":
        from app.services.cad import version_status
        from app.services.qr import token_for as qr_token_for
        from app.services.titleblock import summary as titleblock_summary
        from app.services.watermark import state_of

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
            ecn=ECNRef(id=v.ecn.id, number=v.ecn.number) if v.ecn else None,
            created_by=UserBrief.model_validate(v.created_by),
            created_at=v.created_at,
            renditions=[r.kind for r in v.file.renditions],
            cad=version_status(v),
            content_status=v.content_status or "",
            content_pages=v.content_pages or 0,
            ocr_pages=v.ocr_pages or 0,
            watermark_state=state_of(v.document, v),
            titleblock=titleblock_summary(v),
            approval=v.approval,
            qr_token=qr_token_for(v.id) if v.released_at else None,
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
    active_review: "ReviewBrief | None" = None
    content_hit: dict | None = None  # 搜尋檔案內容時：{page, snippet}
    open_field_reports: int = 0  # 未結的現場回報（P26，只在單筆查詢時計算）
    periodic_review: dict | None = None  # 定期複審狀態（P27，只有規範、表單、型錄）
    paper_recall_count: int = 0  # 待回收的舊版紙本（P31，只在單筆查詢時計算）

    @classmethod
    def build(cls, d, with_parts: bool = False, review=None) -> "DocumentOut":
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
            active_review=ReviewBrief.build(review) if review else None,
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


class AuditPage(BaseModel):
    total: int
    items: list[AuditOut]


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
    required: bool = False  # P58：標準件必要欄位


class PartClassIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = ""
    spec_fields: list[SpecField] = []
    # P58 標準件規格化（series、parse_patterns 為 None 時保留原設定）
    code: str = ""
    name_template: str = ""
    model_template: str = ""
    keywords: str = ""
    series: dict | None = None
    parse_patterns: list[str] | None = None


class PartClassOut(ORM):
    id: int
    name: str
    description: str
    spec_fields: list[SpecField]
    code: str = ""
    name_template: str = ""
    model_template: str = ""
    keywords: str = ""
    series: dict | None = None
    parse_patterns: list[str] | None = None
    is_builtin: bool = False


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
    weight: float | None = Field(default=None, ge=0)
    lead_time_days: int | None = Field(default=None, ge=0)
    unit: str = Field(default="PCS", min_length=1, max_length=16)
    status: PartStatus = PartStatus.active
    notes: str = ""
    spare_category: Literal["", "wear", "critical", "consumable"] = ""
    std_reason: str = ""  # P58 非標準原因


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
    weight: float | None = Field(default=None, ge=0)
    lead_time_days: int | None = Field(default=None, ge=0)
    unit: str | None = Field(default=None, min_length=1, max_length=16)
    status: PartStatus | None = None
    notes: str | None = None
    spare_category: Literal["", "wear", "critical", "consumable"] | None = None
    std_reason: str | None = None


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
    weight: float | None = None
    lead_time_days: int | None
    unit: str = "PCS"
    status: PartStatus
    notes: str
    created_by: UserBrief
    erp: dict | None = None
    created_at: datetime
    updated_at: datetime
    documents: list[PartDocOut] = []
    # P41 標準件與共用件
    preference: str = "normal"
    preference_note: str = ""
    alt_number: str = ""
    uses: int | None = None
    # P46 生命週期
    lifecycle: str = "active"
    eol_notice_date: date | None = None
    last_buy_date: date | None = None
    obsolete_date: date | None = None
    spare_category: str = ""
    # P58 標準件規格化
    std_status: str = "unchecked"
    std_reason: str = ""

    @classmethod
    def build(cls, p, with_documents: bool = False, uses: int | None = None) -> "PartOut":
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
            weight=p.weight,
            lead_time_days=p.lead_time_days,
            unit=p.unit or "PCS",
            status=p.status,
            notes=p.notes,
            created_by=UserBrief.model_validate(p.created_by),
            created_at=p.created_at,
            updated_at=p.updated_at,
            preference=p.preference or "normal",
            preference_note=p.preference_note or "",
            alt_number=p.alt_number or "",
            uses=uses,
            lifecycle=p.lifecycle or "active",
            eol_notice_date=p.eol_notice_date,
            last_buy_date=p.last_buy_date,
            obsolete_date=p.obsolete_date,
            spare_category=p.spare_category or "",
            std_status=p.std_status or "unchecked",
            std_reason=p.std_reason or "",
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


# ---------------------------------------------------------------- P3：發行流程


class ECNRef(BaseModel):
    id: int
    number: str


class GroupBrief(ORM):
    id: int
    name: str


class GroupIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = ""
    member_ids: list[int] = []
    ldap_group: str | None = Field(default=None, max_length=500)  # 對應的 AD 群組 DN；有設定時成員由 AD 同步
    permissions: dict[str, str] | None = None  # P104：模組 → none／view／edit／manage；沒送就不變更


class GroupOut(ORM):
    id: int
    name: str
    description: str
    members: list[UserBrief]
    ldap_group: str | None = None
    permissions: dict[str, str] = {}


class AssignJobIn(BaseModel):
    user_ids: list[int] = Field(min_length=1, max_length=500)
    group_id: int


class StepCondition(BaseModel):
    """關卡的套用條件；每一項空的代表不限。"""

    kinds: list[ReviewKind] = []
    doc_types: list[DocType] = []
    project_ids: list[int] = []
    attrs_filled: list[str] = Field(default=[], max_length=20)  # 這些屬性都有填（P11）
    attrs_empty: list[str] = Field(default=[], max_length=20)  # 這些屬性都沒填

    @field_validator("attrs_filled", "attrs_empty")
    @classmethod
    def _clean_attrs(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        for k in v:
            k = k.strip()[:100]
            if k and k not in out:
                out.append(k)
        return out


class StepGroupIn(BaseModel):
    group_id: int
    mode: StepMode = StepMode.any


class WorkflowStepIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    groups: list[StepGroupIn] = Field(min_length=1)  # 多個群組＝平行會簽
    condition: StepCondition = StepCondition()

    @model_validator(mode="before")
    @classmethod
    def _legacy_single_group(cls, data):
        # 相容舊格式：{"group_id": 1, "mode": "any"}
        if isinstance(data, dict) and "groups" not in data and "group_id" in data:
            data = {**data, "groups": [{"group_id": data["group_id"], "mode": data.get("mode", "any")}]}
        return data


class StepGroupOut(ORM):
    group: GroupBrief
    mode: StepMode


class WorkflowStepOut(ORM):
    id: int
    order: int
    name: str
    groups: list[StepGroupOut]
    condition: StepCondition


class WorkflowTemplateIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = ""
    is_default: bool = False
    steps: list[WorkflowStepIn] = Field(min_length=1)


class WorkflowTemplateOut(ORM):
    id: int
    name: str
    description: str
    is_default: bool
    steps: list[WorkflowStepOut]
    projects: list[str] = []  # 指定使用這個範本的專案代號


class DocRef(BaseModel):
    id: int
    doc_number: str  # 完整編號
    title: str
    doc_type: DocType
    state: DocState
    revision: str

    @classmethod
    def build(cls, d) -> "DocRef":
        return cls(
            id=d.id, doc_number=d.full_number, title=d.title, doc_type=d.doc_type, state=d.state, revision=d.revision
        )


class VersionRef(BaseModel):
    id: int
    label: str
    revision: str
    full_number: str
    filename: str
    released_at: datetime | None

    @classmethod
    def build(cls, v) -> "VersionRef":
        return cls(
            id=v.id,
            label=v.label,
            revision=v.revision,
            full_number=v.full_number,
            filename=v.filename,
            released_at=v.released_at,
        )


class ReviewSubmitIn(BaseModel):
    document_ids: list[int] = Field(min_length=1)
    title: str = Field(default="", max_length=255)
    comment: str = ""
    checklist_confirmed: list[str] = []  # 送審前檢查勾選的項目（P32）


class DecisionIn(BaseModel):
    decision: Decision
    comment: str = ""
    on_behalf_of: int | None = None  # 代理簽核：被代理人的 id；不填則優先用自己的身分
    return_to: int | None = None  # return_step：退回到第幾關（order）；不填＝上一關


class CommentIn(BaseModel):
    comment: str = ""


class ReviewDecisionOut(ORM):
    id: int
    user: UserBrief
    on_behalf_of: UserBrief | None = None
    decision: Decision
    comment: str
    decided_at: datetime
    round: int = 0
    return_to: int | None = None


class ReviewStepGroupOut(BaseModel):
    group: GroupBrief
    mode: StepMode
    done: bool


class DelegationBrief(BaseModel):
    user: UserBrief
    delegate: UserBrief
    ends_on: date


class ReviewStepOut(BaseModel):
    id: int
    order: int
    name: str
    groups: list[ReviewStepGroupOut]
    status: StepStatus
    round: int = 0
    approvers: list[UserBrief]
    decisions: list[ReviewDecisionOut]
    delegations: list[DelegationBrief] = []  # 目前關卡：請假中的簽核人與代理人


class ReviewItemOut(BaseModel):
    document: DocRef
    version: VersionRef
    base_version_id: int | None = None  # 圖面比對的預設舊版（P15）
    titleblock: dict | None = None  # 送審版本的標題欄檢查（P23）


class ReviewBrief(BaseModel):
    id: int
    number: str
    kind: ReviewKind
    title: str
    status: ReviewStatus
    template_name: str
    current_step_name: str | None
    submitted_by: UserBrief
    created_at: datetime
    closed_at: datetime | None
    acting_for: list[UserBrief] = []  # 待辦：我代理簽核的人
    open_markups: int = 0  # 未結案的審查意見（P20）

    @classmethod
    def build(cls, r) -> "ReviewBrief":
        step = r.active_step
        if not step and r.status == ReviewStatus.returned:
            step = next((s for s in r.steps if s.order == r.current_step), None)
        return cls(
            id=r.id,
            number=r.number,
            kind=r.kind,
            title=r.title,
            status=r.status,
            template_name=r.template_name,
            current_step_name=step.name if step else None,
            submitted_by=UserBrief.model_validate(r.submitted_by),
            created_at=r.created_at,
            closed_at=r.closed_at,
        )


class ReviewOut(ReviewBrief):
    comment: str
    steps: list[ReviewStepOut]
    items: list[ReviewItemOut]
    ecr: "ECRBrief | None"
    ecn: ECNRef | None
    can_decide: bool
    acting_options: list[UserBrief] = []  # 可以用誰的身分簽（自己排第一）
    can_cancel: bool
    can_resubmit: bool = False
    returnable_steps: list[dict] = []  # 可以退回到的關卡 [{order, name}]
    returned: "ReviewDecisionOut | None" = None  # 退回修改中：退回的那筆紀錄
    markup_block: bool = False  # 有未結案標註時是否擋住核准（P20）
    can_markup: bool = False  # 可以在這張審核單加標註
    warnings: list[str] = []
    checklist: dict | None = None  # 送審前檢查快照（P32）


class DelegationIn(BaseModel):
    user_id: int | None = None  # 被代理人；不填＝自己，只有管理員可以替別人設定
    delegate_id: int
    starts_on: date
    ends_on: date
    note: str = Field(default="", max_length=500)


class DelegationOut(ORM):
    id: int
    user: UserBrief
    delegate: UserBrief
    starts_on: date
    ends_on: date
    note: str
    created_by: UserBrief
    created_at: datetime
    active: bool = False


class ReviewPage(BaseModel):
    total: int
    items: list[ReviewBrief]


class ECRIn(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    reason: str = ""
    before_text: str = ""
    after_text: str = ""
    description: str = ""
    priority: str = "normal"
    project_id: int | None = None
    document_ids: list[int] = []


class ECRUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    reason: str | None = None
    before_text: str | None = None
    after_text: str | None = None
    description: str | None = None
    priority: str | None = None
    project_id: int | None = None
    document_ids: list[int] | None = None


class ECRBrief(BaseModel):
    id: int
    number: str
    title: str
    status: ECRStatus
    priority: str
    raised_by: UserBrief
    created_at: datetime

    @classmethod
    def build(cls, e) -> "ECRBrief":
        return cls(
            id=e.id,
            number=e.number,
            title=e.title,
            status=e.status,
            priority=e.priority,
            raised_by=UserBrief.model_validate(e.raised_by),
            created_at=e.created_at,
        )


class ECNBrief(BaseModel):
    id: int
    number: str
    title: str
    status: ECNStatus
    executed_at: datetime | None
    ecr: ECNRef | None
    created_by: UserBrief
    created_at: datetime
    closed_at: datetime | None
    # P44：生效與處置
    effectivity_text: str = ""
    effective: bool = False
    disposition_total: int = 0
    disposition_open: int = 0

    @classmethod
    def build(cls, n) -> "ECNBrief":
        from app.services.ecn_effectivity import brief

        return cls(
            **brief(n),
            id=n.id,
            number=n.number,
            title=n.title,
            status=n.status,
            executed_at=n.executed_at,
            ecr=ECNRef(id=n.ecr.id, number=n.ecr.number) if n.ecr else None,
            created_by=UserBrief.model_validate(n.created_by),
            created_at=n.created_at,
            closed_at=n.closed_at,
        )


class ECROut(ECRBrief):
    reason: str
    before_text: str
    after_text: str
    description: str
    project: ProjectOut | None
    documents: list[DocRef]
    notices: list[ECNBrief]
    reviews: list[ReviewBrief]
    prototype_issues: list[dict] = []  # P51 來源試作問題
    ai_summary: dict | None = None  # P90 AI 影響摘要（套用後）
    checklist: dict = {}  # P90 變更檢查清單 {items, total, done, open_execute}


class ECNIn(BaseModel):
    title: str = Field(default="", max_length=255)
    description: str = ""
    ecr_id: int | None = None
    document_ids: list[int] = []


class ECNItemOut(BaseModel):
    document: DocRef
    from_revision: str
    from_version_id: int | None = None  # 圖面比對用：原版次最後一個發行版（P15）
    to_version: VersionRef | None
    done: bool


class ECNOut(ECNBrief):
    description: str
    items: list[ECNItemOut]
    reviews: list[ReviewBrief]
    ecr_checklist: dict | None = None  # P90 來源 ECR 的變更檢查清單


class NotificationOut(ORM):
    id: int
    title: str
    body: str
    link: str
    read_at: datetime | None
    created_at: datetime


class NotificationPage(BaseModel):
    unread: int
    items: list[NotificationOut]


VersionOut.model_rebuild()
DocumentOut.model_rebuild()
ReviewOut.model_rebuild()

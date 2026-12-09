"""審核流程（P3）。

- 範本：專案指定的範本優先，沒有就用預設範本
- 送審時把範本的關卡複製到審核單，之後修改範本不影響進行中的審核單
- 關卡依序進行；每一關指定群組，any = 任一人核准即過關，all = 群組成員全部核准
- 任何一關退回 → 整張審核單退回，文件回到「工作中」
- 最後一關通過 → 文件發行（發行人記最後核准者）；ECR 審核單則是 ECR 核准
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    ChangeRequest,
    Decision,
    Document,
    DocState,
    ECRStatus,
    Project,
    ReviewDecision,
    ReviewItem,
    ReviewKind,
    ReviewRequest,
    ReviewStatus,
    ReviewStep,
    Role,
    StepMode,
    StepStatus,
    User,
    WorkflowTemplate,
    group_members,
    utcnow,
)
from app.services import audit, versioning
from app.services.notify import notify
from app.services.versioning import VersioningError

KIND_LABEL = {ReviewKind.release: "文件發行", ReviewKind.ecr: "工程變更申請"}


def template_for_project(db: Session, project_id: int | None) -> WorkflowTemplate:
    if project_id:
        project = db.get(Project, project_id)
        if project and project.workflow_template and project.workflow_template.steps:
            return project.workflow_template
    t = db.scalar(select(WorkflowTemplate).where(WorkflowTemplate.is_default.is_(True)))
    if not t or not t.steps:
        raise VersioningError(409, "尚未設定審核流程，請管理員到「審核流程」設定預設範本")
    return t


def _review_link(req: ReviewRequest) -> str:
    return f"/reviews/{req.id}"


def approvers(step: ReviewStep, request: ReviewRequest) -> list[User]:
    """這一關可以簽核的人：群組的有效成員；不允許自我核准時排除送審人。"""
    allow_self = get_settings().allow_self_approval
    return [
        u
        for u in step.group.members
        if u.is_active and (allow_self or u.id != request.submitted_by_id)
    ]


def _check_steps(template: WorkflowTemplate, submitter: User) -> None:
    allow_self = get_settings().allow_self_approval
    for st in template.steps:
        eligible = [u for u in st.group.members if u.is_active and (allow_self or u.id != submitter.id)]
        if not eligible:
            raise VersioningError(
                409, f"關卡「{st.name}」的群組「{st.group.name}」沒有可以簽核的成員（送審人不能審核自己的單），請管理員調整"
            )


def _start(db: Session, req: ReviewRequest, template: WorkflowTemplate, user: User) -> None:
    _check_steps(template, user)
    req.template_name = template.name
    for i, st in enumerate(template.steps):
        req.steps.append(ReviewStep(order=i, name=st.name, group=st.group, mode=st.mode))
    db.add(req)
    db.flush()
    req.number = f"RV-{req.id:05d}"
    _activate(db, req, req.steps[0])


def _activate(db: Session, req: ReviewRequest, step: ReviewStep) -> None:
    step.status = StepStatus.active
    req.current_step = step.order
    db.flush()
    notify(
        db,
        approvers(step, req),
        f"待審核：{req.number} {req.title}",
        f"{req.submitted_by.display_name} 送出的{KIND_LABEL[req.kind]}，目前在「{step.name}」關卡，請審核。",
        _review_link(req),
    )


def submit_release(
    db: Session, docs: list[Document], user: User, title: str = "", comment: str = ""
) -> ReviewRequest:
    """送審文件發行。可以一次送多份文件，必須都屬於同一個審核流程。"""
    if not docs:
        raise VersioningError(422, "請選擇要送審的文件")
    templates: dict[int, WorkflowTemplate] = {}
    for d in docs:
        if d.state != DocState.in_work:
            raise VersioningError(409, f"{d.full_number} 不是「工作中」狀態，不能送審")
        if d.checkout:
            raise VersioningError(409, f"{d.full_number} 被 {d.checkout.user.display_name} 簽出中，請先簽入")
        t = template_for_project(db, d.project_id)
        templates[t.id] = t
    if len(templates) > 1:
        raise VersioningError(409, "選取的文件屬於使用不同審核流程的專案，請分開送審")
    template = next(iter(templates.values()))

    first = docs[0]
    default_title = f"{first.full_number} {first.title}" + (f" 等 {len(docs)} 份" if len(docs) > 1 else "")
    # 文件的版次都由同一張 ECN 開出時，自動掛上 ECN
    ecn_ids = {d.latest_version.ecn_id for d in docs}
    req = ReviewRequest(
        kind=ReviewKind.release,
        title=title.strip() or default_title,
        comment=comment,
        submitted_by=user,
        ecn_id=ecn_ids.pop() if len(ecn_ids) == 1 else None,
    )
    for d in docs:
        req.items.append(ReviewItem(document=d, version=d.latest_version))
        d.state = DocState.in_review
    _start(db, req, template, user)
    numbers = [d.full_number for d in docs]
    audit.log(db, user, "submit", "review", req.id, number=req.number, documents=numbers)
    for d in docs:
        audit.log(db, user, "submit_review", "document", d.id, review=req.number, version=d.latest_version.label)
    return req


def submit_ecr(db: Session, ecr: ChangeRequest, user: User, comment: str = "") -> ReviewRequest:
    if ecr.status not in (ECRStatus.draft, ECRStatus.rejected):
        raise VersioningError(409, "只有草稿或被退回的 ECR 可以送審")
    if ecr.raised_by_id != user.id and user.role != Role.admin:
        raise VersioningError(403, "只有提出人或管理員可以送審")
    if not ecr.documents:
        raise VersioningError(422, "ECR 至少要選一份受影響的文件")
    template = template_for_project(db, ecr.project_id)
    req = ReviewRequest(
        kind=ReviewKind.ecr, title=f"{ecr.number} {ecr.title}", comment=comment, submitted_by=user, ecr=ecr
    )
    _start(db, req, template, user)
    ecr.status = ECRStatus.in_review
    audit.log(db, user, "submit", "review", req.id, number=req.number, ecr=ecr.number)
    audit.log(db, user, "submit", "ecr", ecr.id, review=req.number)
    return req


def decide(db: Session, req: ReviewRequest, user: User, decision: Decision, comment: str = "") -> ReviewRequest:
    step = req.active_step
    if not step:
        raise VersioningError(409, "審核單已經結束")
    if user.id == req.submitted_by_id and not get_settings().allow_self_approval:
        raise VersioningError(403, "不能審核自己送出的審核單")
    if user not in approvers(step, req):
        raise VersioningError(403, f"你不在這一關（{step.name}）的審核群組「{step.group.name}」")
    if any(d.user_id == user.id for d in step.decisions):
        raise VersioningError(409, "你已經簽過這一關")
    if decision == Decision.reject and not comment.strip():
        raise VersioningError(422, "退回時請填寫原因")

    step.decisions.append(ReviewDecision(user=user, decision=decision, comment=comment))
    db.flush()
    audit.log(
        db, user, decision.value, "review", req.id, number=req.number, step=step.name, comment=comment or None
    )

    if decision == Decision.reject:
        step.status = StepStatus.rejected
        _finish(db, req, ReviewStatus.rejected, user, comment)
        return req

    approved = {d.user_id for d in step.decisions if d.decision == Decision.approve}
    if step.mode == StepMode.all:
        done = all(u.id in approved for u in approvers(step, req))
    else:
        done = True
    if not done:
        return req
    step.status = StepStatus.approved
    nxt = next((s for s in req.steps if s.order > step.order and s.status == StepStatus.waiting), None)
    if nxt:
        _activate(db, req, nxt)
    else:
        _finish(db, req, ReviewStatus.approved, user)
    return req


def cancel(db: Session, req: ReviewRequest, user: User) -> ReviewRequest:
    if req.status != ReviewStatus.in_progress:
        raise VersioningError(409, "審核單已經結束")
    if req.submitted_by_id != user.id and user.role != Role.admin:
        raise VersioningError(403, "只有送審人或管理員可以撤回")
    audit.log(db, user, "cancel", "review", req.id, number=req.number)
    _finish(db, req, ReviewStatus.cancelled, user)
    return req


def _finish(db: Session, req: ReviewRequest, status: ReviewStatus, user: User, comment: str = "") -> None:
    req.status = status
    req.closed_at = utcnow()
    if req.kind == ReviewKind.release:
        for item in req.items:
            doc = item.document
            if status == ReviewStatus.approved:
                versioning.release(db, doc, user)
            elif doc.state == DocState.in_review:
                doc.state = DocState.in_work
                audit.log(db, user, f"review_{status.value}", "document", doc.id, review=req.number)
    elif req.ecr:
        req.ecr.status = {
            ReviewStatus.approved: ECRStatus.approved,
            ReviewStatus.rejected: ECRStatus.rejected,
            ReviewStatus.cancelled: ECRStatus.draft,
        }[status]
        audit.log(db, user, f"review_{status.value}", "ecr", req.ecr.id, review=req.number)
    db.flush()

    if status == ReviewStatus.approved:
        title, body = f"已核准：{req.number} {req.title}", "審核已全部通過。" + (
            "文件已發行。" if req.kind == ReviewKind.release else "可以開立 ECN。"
        )
    elif status == ReviewStatus.rejected:
        title, body = f"已退回：{req.number} {req.title}", f"{user.display_name} 退回，原因：{comment}"
    else:
        return
    notify(db, [req.submitted_by], title, body, _review_link(req))


def pending_for(db: Session, user: User) -> list[ReviewRequest]:
    """我的待辦：目前關卡的群組有我，而且我還沒簽。"""
    steps = db.scalars(
        select(ReviewStep)
        .join(group_members, group_members.c.group_id == ReviewStep.group_id)
        .where(group_members.c.user_id == user.id, ReviewStep.status == StepStatus.active)
    ).all()
    result = []
    for st in steps:
        req = st.request
        if req.status != ReviewStatus.in_progress or any(d.user_id == user.id for d in st.decisions):
            continue
        if user in approvers(st, req):
            result.append(req)
    return sorted(result, key=lambda r: r.id)


def can_decide(req: ReviewRequest, user: User) -> bool:
    step = req.active_step
    return bool(
        step and user in approvers(step, req) and not any(d.user_id == user.id for d in step.decisions)
    )


def active_review_for(db: Session, doc: Document) -> ReviewRequest | None:
    return db.scalar(
        select(ReviewRequest)
        .join(ReviewItem)
        .where(ReviewItem.document_id == doc.id, ReviewRequest.status == ReviewStatus.in_progress)
        .order_by(ReviewRequest.id.desc())
    )

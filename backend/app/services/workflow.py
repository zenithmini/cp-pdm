"""審核流程（P3）。

- 範本：專案指定的範本優先，沒有就用預設範本
- 送審時把範本的關卡複製到審核單，之後修改範本不影響進行中的審核單
- 關卡依序進行；每一關可以有多個群組平行會簽（P8），每個群組都通過才過關；
  any = 群組任一人核准，all = 群組成員全部核准
- 關卡可以設定套用條件（審核種類／文件類型／專案），送審時不符合的關卡跳過（P8）
- 請假的人可以設定代理人，代理期間代理人可以用他的身分簽核，紀錄會寫明「代理」（P8）
- 退回（P11）：可以退到之前任一關（從那一關起重簽，簽核分輪次保留）、退回送審人修改
  （審核單不結案，文件回到「工作中」，改好後在同一張單重新送出，從退回的關卡接著審），
  或不同意並結案
- 關卡條件可以依文件屬性有填／沒填（P11）
- 最後一關通過 → 文件發行（發行人記最後核准者）；ECR 審核單則是 ECR 核准
"""

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.models import (
    ChangeRequest,
    Decision,
    Delegation,
    Document,
    DocState,
    Group,
    ECRStatus,
    Project,
    ReviewDecision,
    ReviewItem,
    ReviewKind,
    ReviewRequest,
    ReviewStatus,
    ReviewStep,
    ReviewStepGroup,
    Role,
    StepMode,
    StepStatus,
    User,
    WorkflowStep,
    WorkflowTemplate,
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


# ---------- 條件分支 ----------


def _context(req: ReviewRequest) -> dict:
    """送審內容：審核種類、文件類型、專案，用來判斷關卡條件。"""
    if req.kind == ReviewKind.release:
        docs = [i.document for i in req.items]
        projects = {d.project_id for d in docs}
    else:
        docs = list(req.ecr.documents)
        projects = {req.ecr.project_id} | {d.project_id for d in docs}
    return {
        "kind": req.kind.value,
        "doc_types": {d.doc_type.value for d in docs},
        "project_ids": {p for p in projects if p},
        "attributes": [d.attributes or {} for d in docs],
    }


def _filled(attrs: dict, key: str) -> bool:
    v = attrs.get(key)
    return v is not None and str(v).strip() != ""


def step_applies(condition: dict | None, ctx: dict) -> bool:
    """條件的每一項都是「空的＝不限」；文件類型與專案只要送審內容裡有一份符合就算。"""
    c = condition or {}
    if c.get("kinds") and ctx["kind"] not in c["kinds"]:
        return False
    if c.get("doc_types") and not ctx["doc_types"] & set(c["doc_types"]):
        return False
    if c.get("project_ids") and not ctx["project_ids"] & set(c["project_ids"]):
        return False
    filled, empty = c.get("attrs_filled") or [], c.get("attrs_empty") or []
    if filled or empty:
        # 送審內容裡有一份文件同時符合「有填」與「沒填」的條件就算
        if not any(
            all(_filled(a, k) for k in filled) and not any(_filled(a, k) for k in empty)
            for a in ctx.get("attributes", [])
        ):
            return False
    return True


# ---------- 代理人 ----------


def today() -> date:
    try:
        tz = ZoneInfo(get_settings().timezone)
    except (ZoneInfoNotFoundError, ValueError):  # 容器沒有時區資料時，以台灣時間計
        tz = timezone(timedelta(hours=8))
    return datetime.now(tz).date()


def active_delegations(db: Session, on: date | None = None) -> list[Delegation]:
    on = on or today()
    return list(
        db.scalars(select(Delegation).options(selectinload(Delegation.delegate))
                   .where(Delegation.starts_on <= on, Delegation.ends_on >= on)).all()
    )


def delegates_of(db: Session, user_ids: set[int], delegations: list | None = None) -> dict[int, list[User]]:
    """目前有效的代理人：{被代理人 id: [代理人…]}，停用的代理人不算。delegations：已查好的有效代理（批次時共用）。"""
    out: dict[int, list[User]] = {}
    for d in active_delegations(db) if delegations is None else delegations:
        if d.user_id in user_ids and d.delegate.is_active:
            out.setdefault(d.user_id, []).append(d.delegate)
    return out


# ---------- 簽核資格 ----------


def eligible_members(group: Group, submitter_id: int | None) -> list[User]:
    """群組裡可以簽核的人：啟用中，而且不是送審人（除非允許自己審自己）。P70 流程試算也用這個。"""
    allow_self = get_settings().allow_self_approval
    return [u for u in group.members if u.is_active and (allow_self or u.id != submitter_id)]


def _eligible(group: Group, request: ReviewRequest) -> list[User]:
    return eligible_members(group, request.submitted_by_id)


def _current(step: ReviewStep) -> list[ReviewDecision]:
    """本輪的簽核（被退回重簽時，之前輪次的簽核不算數）。"""
    return [d for d in step.decisions if d.round == step.round]


def _approved_ids(step: ReviewStep) -> set[int]:
    return {d.signer_id for d in _current(step) if d.decision == Decision.approve}


def lane_done(lane: ReviewStepGroup, request: ReviewRequest) -> bool:
    members = _eligible(lane.group, request)
    approved = _approved_ids(lane.step)
    if lane.mode == StepMode.all:
        return all(u.id in approved for u in members)
    return any(u.id in approved for u in members)


def approvers(step: ReviewStep, request: ReviewRequest) -> list[User]:
    """這一關可以簽核的人（不含代理人）：各會簽群組的有效成員；不允許自我核准時排除送審人。"""
    seen: dict[int, User] = {}
    for lane in step.groups:
        for u in _eligible(lane.group, request):
            seen.setdefault(u.id, u)
    return list(seen.values())


def waiting_principals(step: ReviewStep, request: ReviewRequest) -> list[User]:
    """還需要簽的人：尚未通過的群組裡、還沒簽過的成員。"""
    decided = {d.signer_id for d in _current(step)}
    seen: dict[int, User] = {}
    for lane in step.groups:
        if lane_done(lane, request):
            continue
        for u in _eligible(lane.group, request):
            if u.id not in decided:
                seen.setdefault(u.id, u)
    return list(seen.values())


def acting_options(db: Session, req: ReviewRequest, user: User, delegations: list | None = None) -> list[User]:
    """user 現在可以用誰的身分簽：自己（若輪到自己）以及代理的人。自己排第一。"""
    step = req.active_step
    if not step or not user.is_active:
        return []
    if user.id == req.submitted_by_id and not get_settings().allow_self_approval:
        return []
    waiting = waiting_principals(step, req)
    if not waiting:
        return []
    by_id = {u.id: u for u in waiting}
    out = [by_id[user.id]] if user.id in by_id else []
    delegates = delegates_of(db, set(by_id), delegations)
    out += [by_id[pid] for pid, ds in delegates.items() if pid != user.id and any(d.id == user.id for d in ds)]
    return out


def _step_label(step: ReviewStep) -> str:
    return "、".join(lane.group.name for lane in step.groups)


def _check_steps(steps: list[WorkflowStep], submitter: User) -> None:
    for st in steps:
        for lane in st.groups:
            if not eligible_members(lane.group, submitter.id):
                raise VersioningError(
                    409,
                    f"關卡「{st.name}」的群組「{lane.group.name}」沒有可以簽核的成員（送審人不能審核自己的單），請管理員調整",
                )


def _start(db: Session, req: ReviewRequest, template: WorkflowTemplate, user: User) -> list[str]:
    """建立關卡並啟動第一關，回傳因條件不符而跳過的關卡名稱。"""
    ctx = _context(req)
    steps = [st for st in template.steps if step_applies(st.condition, ctx)]
    skipped = [st.name for st in template.steps if st not in steps]
    if not steps:
        raise VersioningError(409, f"審核流程「{template.name}」沒有符合這次送審條件的關卡，請管理員調整範本")
    _check_steps(steps, user)
    req.template_name = template.name
    for i, st in enumerate(steps):
        req.steps.append(
            ReviewStep(
                order=i,
                name=st.name,
                groups=[ReviewStepGroup(group=lane.group, mode=lane.mode) for lane in st.groups],
            )
        )
    db.add(req)
    db.flush()
    req.number = f"RV-{req.id:05d}"
    _activate(db, req, req.steps[0])
    return skipped


def _activate(db: Session, req: ReviewRequest, step: ReviewStep, note: str = "") -> None:
    step.status = StepStatus.active
    step.round += 1
    req.current_step = step.order
    db.flush()
    members = approvers(step, req)
    title = f"待審核：{req.number} {req.title}"
    body = f"{req.submitted_by.display_name} 送出的{KIND_LABEL[req.kind]}，目前在「{step.name}」關卡，請審核。" + note
    notify(db, members, title, body, _review_link(req))
    # 請假中的人：通知代理人
    for pid, ds in delegates_of(db, {u.id for u in members}).items():
        principal = next(u for u in members if u.id == pid)
        notify(
            db,
            [d for d in ds if d.id != req.submitted_by_id or get_settings().allow_self_approval],
            f"代理審核：{req.number} {req.title}",
            f"{principal.display_name} 請假中，由你代理簽核。{body}",
            _review_link(req),
        )


def submit_release(
    db: Session, docs: list[Document], user: User, title: str = "", comment: str = "", checklist_confirmed: list[str] | None = None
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
        returned = returned_review_for(db, d)
        if returned:
            raise VersioningError(
                409, f"{d.full_number} 在審核單 {returned.number} 退回修改中，請到該審核單按「重新送出」，或先撤回"
            )
        t = template_for_project(db, d.project_id)
        templates[t.id] = t
    if len(templates) > 1:
        raise VersioningError(409, "選取的文件屬於使用不同審核流程的專案，請分開送審")
    template = next(iter(templates.values()))
    from app.services import titleblock

    titleblock.submit_guard(db, docs)
    from app.services import drawing_std

    drawing_std.submit_guard(db, docs)
    from app.services import lessons

    checklist = lessons.submit_guard(db, docs, user, checklist_confirmed)
    from app.services import calcs

    calcs.submit_guard(db, docs)
    from app.services import design_reviews

    design_reviews.submit_guard(db, docs)
    from app.services import self_checks

    self_checks.submit_guard(db, docs)
    from app.services import fmea

    fmea.submit_guard(db, docs)
    from app.services import dfm

    dfm.submit_guard(db, docs)
    from app.services import reuse

    reuse.submit_guard(db, docs)
    from app.services import gates

    gates.submit_guard(db, docs)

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
        checklist=checklist,
    )
    for d in docs:
        req.items.append(ReviewItem(document=d, version=d.latest_version))
        d.state = DocState.in_review
    skipped = _start(db, req, template, user)
    self_checks.on_submitted(db, req)
    numbers = [d.full_number for d in docs]
    audit.log(
        db, user, "submit", "review", req.id, number=req.number, documents=numbers,
        skipped_steps=skipped or None,
        checklist=sum(1 for i in checklist["items"] if i["checked"]) if checklist else None,
    )
    for d in docs:
        audit.log(db, user, "submit_review", "document", d.id, review=req.number, version=d.latest_version.label)
    return req


def submit_ecr(db: Session, ecr: ChangeRequest, user: User, comment: str = "") -> ReviewRequest:
    if ecr.status == ECRStatus.returned:
        req = db.scalar(
            select(ReviewRequest).where(ReviewRequest.ecr_id == ecr.id, ReviewRequest.status == ReviewStatus.returned)
        )
        raise VersioningError(409, f"ECR 在審核單 {req.number if req else ''} 退回修改中，請到該審核單按「重新送出」")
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
    skipped = _start(db, req, template, user)
    ecr.status = ECRStatus.in_review
    from app.services import impact

    impact.freeze(db, ecr)
    audit.log(
        db, user, "submit", "review", req.id, number=req.number, ecr=ecr.number,
        skipped_steps=skipped or None,
    )
    audit.log(db, user, "submit", "ecr", ecr.id, review=req.number)
    return req


def decide(
    db: Session,
    req: ReviewRequest,
    user: User,
    decision: Decision,
    comment: str = "",
    on_behalf_of: int | None = None,
    return_to: int | None = None,
) -> ReviewRequest:
    step = req.active_step
    if req.status == ReviewStatus.returned:
        raise VersioningError(409, "審核單已退回送審人修改，等送審人重新送出")
    if not step:
        raise VersioningError(409, "審核單已經結束")
    if user.id == req.submitted_by_id and not get_settings().allow_self_approval:
        raise VersioningError(403, "不能審核自己送出的審核單")
    options = acting_options(db, req, user)
    if on_behalf_of is not None:
        principal = next((u for u in options if u.id == on_behalf_of), None)
        if not principal:
            raise VersioningError(403, "你不能代替這個人簽核（不是他的代理人、代理期間已過，或他已經簽過）")
    elif options:
        principal = options[0]
    elif any(d.signer_id == user.id for d in step.decisions):
        raise VersioningError(409, "你已經簽過這一關")
    elif user in approvers(step, req):
        raise VersioningError(409, "你的群組在這一關已經通過，等其他會簽群組簽核")
    else:
        raise VersioningError(403, f"你不在這一關（{step.name}）的審核群組「{_step_label(step)}」，也不是代理人")
    if decision != Decision.approve and not comment.strip():
        raise VersioningError(422, "退回時請填寫原因")
    target = None
    if decision == Decision.return_step:
        if return_to is None:
            return_to = max((s.order for s in req.steps if s.order < step.order), default=None)
        target = next((s for s in req.steps if s.order == return_to and s.order < step.order), None)
        if not target:
            raise VersioningError(422, "只能退回到目前關卡之前的關卡" if step.order > 0 else "這是第一關，沒有上一關可以退回")
    from app.services import markups  # 避免循環匯入

    open_markups, blocked = markups.approval_check(db, req)
    if decision == Decision.approve and blocked:
        raise VersioningError(409, f"尚有 {open_markups} 則未結案的審查意見（標註），請先結案或改為退回")
    if open_markups and decision in (Decision.return_step, Decision.return_submitter):
        comment = f"{comment.strip()}（附 {open_markups} 則未結案的標註意見）"

    proxy = principal.id != user.id
    step.decisions.append(
        ReviewDecision(
            user=user,
            on_behalf_of=principal if proxy else None,
            decision=decision,
            comment=comment,
            round=step.round,
            return_to=target.order if target else None,
        )
    )
    db.flush()
    audit.log(
        db,
        user,
        decision.value,
        "review",
        req.id,
        number=req.number,
        step=step.name,
        comment=comment or None,
        on_behalf_of=principal.display_name if proxy else None,
        return_to=target.name if target else None,
    )
    if proxy:
        notify(
            db,
            [principal],
            f"代理簽核：{req.number} {req.title}",
            f"{user.display_name} 代理你在「{step.name}」關卡{DECISION_LABEL[decision]}。"
            + (f"意見：{comment}" if comment else ""),
            _review_link(req),
        )

    if decision == Decision.reject:
        step.status = StepStatus.rejected
        _finish(db, req, ReviewStatus.rejected, user, comment)
        return req
    if decision == Decision.return_step:
        _return_to_step(db, req, step, target, user, comment)
        return req
    if decision == Decision.return_submitter:
        _return_to_submitter(db, req, step, user, comment)
        return req

    if not all(lane_done(lane, req) for lane in step.groups):
        return req
    step.status = StepStatus.approved
    nxt = next((s for s in req.steps if s.order > step.order and s.status == StepStatus.waiting), None)
    if nxt:
        _activate(db, req, nxt)
    else:
        _finish(db, req, ReviewStatus.approved, user)
    return req


DECISION_LABEL = {
    Decision.approve: "核准",
    Decision.reject: "不同意並結案",
    Decision.return_step: "退回",
    Decision.return_submitter: "退回送審人修改",
}


def _return_to_step(
    db: Session, req: ReviewRequest, step: ReviewStep, target: ReviewStep, user: User, comment: str
) -> None:
    """從 target 到目前關卡都要重簽。"""
    for s in req.steps:
        if target.order <= s.order <= step.order:
            s.status = StepStatus.waiting
    note = f"（{user.display_name} 在「{step.name}」關卡退回到這一關，原因：{comment}，請重新審核）"
    _activate(db, req, target, note)
    notify(
        db,
        [req.submitted_by],
        f"退回到「{target.name}」：{req.number} {req.title}",
        f"{user.display_name} 在「{step.name}」關卡退回到「{target.name}」重新審核。原因：{comment}",
        _review_link(req),
    )


def _return_to_submitter(db: Session, req: ReviewRequest, step: ReviewStep, user: User, comment: str) -> None:
    """審核單不結案：文件回到工作中讓送審人修改，改好後在同一張單重新送出，從這一關接著審。"""
    step.status = StepStatus.waiting
    req.status = ReviewStatus.returned
    req.current_step = step.order
    if req.kind == ReviewKind.release:
        for item in req.items:
            if item.document.state == DocState.in_review:
                item.document.state = DocState.in_work
                audit.log(db, user, "review_returned", "document", item.document.id, review=req.number)
        from app.services import self_checks

        self_checks.on_returned(db, req, user)
    elif req.ecr:
        req.ecr.status = ECRStatus.returned
        audit.log(db, user, "review_returned", "ecr", req.ecr.id, review=req.number)
    db.flush()
    notify(
        db,
        [req.submitted_by],
        f"退回修改：{req.number} {req.title}",
        f"{user.display_name} 在「{step.name}」關卡退回請你修改。原因：{comment}。"
        "改好後請到審核單按「重新送出」，會從這一關接著審核。",
        _review_link(req),
    )


def resubmit(db: Session, req: ReviewRequest, user: User, comment: str = "") -> ReviewRequest:
    """退回修改後重新送出：同一張審核單從退回的關卡接著審（關卡與條件沿用原本的）。"""
    if req.status != ReviewStatus.returned:
        raise VersioningError(409, "審核單不是「退回修改」狀態")
    if req.submitted_by_id != user.id and user.role != Role.admin:
        raise VersioningError(403, "只有送審人或管理員可以重新送出")
    changes = []
    if req.kind == ReviewKind.release:
        for item in req.items:
            d = item.document
            if d.state != DocState.in_work:
                raise VersioningError(409, f"{d.full_number} 不是「工作中」狀態，不能重新送出")
            if d.checkout:
                raise VersioningError(409, f"{d.full_number} 被 {d.checkout.user.display_name} 簽出中，請先簽入")
        from app.services import titleblock

        titleblock.submit_guard(db, [item.document for item in req.items])
        from app.services import drawing_std

        drawing_std.submit_guard(db, [item.document for item in req.items])
        from app.services import calcs

        calcs.submit_guard(db, [item.document for item in req.items])
        from app.services import design_reviews

        design_reviews.submit_guard(db, [item.document for item in req.items])
        from app.services import self_checks

        self_checks.submit_guard(db, [item.document for item in req.items])
        from app.services import fmea

        fmea.submit_guard(db, [item.document for item in req.items])
        from app.services import dfm

        dfm.submit_guard(db, [item.document for item in req.items])
        from app.services import reuse

        reuse.submit_guard(db, [item.document for item in req.items])
        self_checks.on_submitted(db, req)
        for item in req.items:
            d = item.document
            latest = d.latest_version
            if latest.id != item.version_id:
                changes.append(f"{d.full_number}：{item.version.label} → {latest.label}")
                item.version = latest
            d.state = DocState.in_review
            audit.log(db, user, "submit_review", "document", d.id, review=req.number, version=latest.label)
    elif req.ecr:
        if not req.ecr.documents:
            raise VersioningError(422, "ECR 至少要選一份受影響的文件")
        req.ecr.status = ECRStatus.in_review
        from app.services import impact

        impact.freeze(db, req.ecr)
        audit.log(db, user, "submit", "ecr", req.ecr.id, review=req.number)
    step = next(s for s in req.steps if s.order == req.current_step)
    req.status = ReviewStatus.in_progress
    audit.log(
        db, user, "resubmit", "review", req.id, number=req.number, step=step.name,
        comment=comment or None, versions=changes or None,
    )
    note = "（退回修改後重新送出" + (f"：{comment}" if comment else "") + "）"
    _activate(db, req, step, note)
    return req


def returnable_steps(req: ReviewRequest) -> list[ReviewStep]:
    step = req.active_step
    return [s for s in req.steps if step and s.order < step.order]


def cancel(db: Session, req: ReviewRequest, user: User) -> ReviewRequest:
    if req.status not in (ReviewStatus.in_progress, ReviewStatus.returned):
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
        if status == ReviewStatus.approved:
            from app.services import approval_stamp  # 避免循環匯入

            approval_stamp.record_review(db, req)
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


def returned_for(db: Session, user: User) -> list[ReviewRequest]:
    """我的待辦：退回給我修改的審核單。"""
    return list(
        db.scalars(
            select(ReviewRequest)
            .where(ReviewRequest.status == ReviewStatus.returned, ReviewRequest.submitted_by_id == user.id)
            .order_by(ReviewRequest.id)
        )
    )


def pending_for(db: Session, user: User) -> list[tuple[ReviewRequest, list[User]]]:
    """我的待辦：輪到我（或我代理的人）簽的審核單，附上可以用誰的身分簽。"""
    reqs = db.scalars(
        select(ReviewRequest)
        .where(ReviewRequest.status == ReviewStatus.in_progress)
        .options(
            selectinload(ReviewRequest.steps).selectinload(ReviewStep.groups).selectinload(ReviewStepGroup.group)
            .selectinload(Group.members),
            selectinload(ReviewRequest.steps).selectinload(ReviewStep.decisions),
        )
        .order_by(ReviewRequest.id)
    ).all()
    out = []
    # P73：有效代理只查一次（原本每張單查一次）
    delegations = active_delegations(db) if reqs else []
    for req in reqs:
        options = acting_options(db, req, user, delegations)
        if options:
            out.append((req, options))
    return out


def can_decide(db: Session, req: ReviewRequest, user: User) -> bool:
    return bool(acting_options(db, req, user))


def active_review_for(db: Session, doc: Document) -> ReviewRequest | None:
    """文件目前所在、尚未結案的審核單（審核中或退回修改中）。"""
    return db.scalar(
        select(ReviewRequest)
        .join(ReviewItem)
        .where(
            ReviewItem.document_id == doc.id,
            ReviewRequest.status.in_([ReviewStatus.in_progress, ReviewStatus.returned]),
        )
        .order_by(ReviewRequest.id.desc())
    )


def returned_review_for(db: Session, doc: Document) -> ReviewRequest | None:
    return db.scalar(
        select(ReviewRequest)
        .join(ReviewItem)
        .where(ReviewItem.document_id == doc.id, ReviewRequest.status == ReviewStatus.returned)
        .order_by(ReviewRequest.id.desc())
    )

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.deps import DB, CurrentUser, Editor
from app.models import (
    CheckOut,
    Document,
    DocumentVersion,
    ReviewItem,
    ReviewKind,
    ReviewRequest,
    ReviewStatus,
    ReviewStep,
    Role,
    User,
)
from app.schemas import (
    CommentIn,
    DecisionIn,
    DelegationBrief,
    DocRef,
    ECNRef,
    ECRBrief,
    GroupBrief,
    ReviewBrief,
    ReviewDecisionOut,
    ReviewItemOut,
    ReviewOut,
    ReviewPage,
    ReviewStepGroupOut,
    ReviewStepOut,
    ReviewSubmitIn,
    UserBrief,
    VersionRef,
)
from app.services import markups, titleblock, visual_compare, workflow

router = APIRouter(prefix="/api/reviews", tags=["workflow"])


def load_review(db, review_id: int) -> ReviewRequest:
    r = db.scalar(
        select(ReviewRequest)
        .where(ReviewRequest.id == review_id)
        .options(
            selectinload(ReviewRequest.steps).selectinload(ReviewStep.decisions),
            selectinload(ReviewRequest.steps).selectinload(ReviewStep.groups),
            selectinload(ReviewRequest.items).selectinload(ReviewItem.document),
            selectinload(ReviewRequest.items).selectinload(ReviewItem.version),
        )
    )
    if not r:
        raise HTTPException(404, "找不到審核單")
    return r


def _with_counts(db, briefs: list[ReviewBrief]) -> list[ReviewBrief]:
    counts = markups.unresolved_counts(db, [b.id for b in briefs])
    for b in briefs:
        b.open_markups = counts.get(b.id, 0)
    return briefs


def review_out(db, r: ReviewRequest, user: User, warnings: list[str] | None = None) -> ReviewOut:
    brief = ReviewBrief.build(r)
    brief.open_markups = markups.unresolved_count(db, r.id)
    can_markup = r.status in (ReviewStatus.in_progress, ReviewStatus.returned) and (
        user.role in (Role.admin, Role.engineer) or markups.is_reviewer(db, r, user)
    )
    active = r.active_step
    options = workflow.acting_options(db, r, user)
    owner = r.submitted_by_id == user.id or user.role == Role.admin
    returned = None
    if r.status == ReviewStatus.returned:
        decisions = [d for s in r.steps for d in s.decisions if d.decision == workflow.Decision.return_submitter]
        returned = max(decisions, key=lambda d: d.id, default=None)

    def step_out(s: ReviewStep) -> ReviewStepOut:
        members = workflow.approvers(s, r)
        delegations = []
        if s is active:
            by_id = {u.id: u for u in workflow.waiting_principals(s, r)}
            delegations = [
                DelegationBrief(
                    user=UserBrief.model_validate(by_id[d.user_id]),
                    delegate=UserBrief.model_validate(d.delegate),
                    ends_on=d.ends_on,
                )
                for d in workflow.active_delegations(db)
                if d.user_id in by_id and d.delegate.is_active
            ]
        return ReviewStepOut(
            id=s.id,
            order=s.order,
            name=s.name,
            groups=[
                ReviewStepGroupOut(
                    group=GroupBrief.model_validate(g.group), mode=g.mode, done=workflow.lane_done(g, r)
                )
                for g in s.groups
            ],
            status=s.status,
            round=s.round,
            approvers=[UserBrief.model_validate(u) for u in members],
            decisions=[ReviewDecisionOut.model_validate(d) for d in s.decisions],
            delegations=delegations,
        )

    return ReviewOut(
        **brief.model_dump(),
        comment=r.comment,
        steps=[step_out(s) for s in r.steps],
        items=[
            ReviewItemOut(
                document=DocRef.build(i.document),
                version=VersionRef.build(i.version),
                base_version_id=(b.id if (b := visual_compare.default_base(i.document, i.version)) else None),
                titleblock=titleblock.summary(i.version),
            )
            for i in r.items
        ],
        ecr=ECRBrief.build(r.ecr) if r.ecr else None,
        ecn=ECNRef(id=r.ecn.id, number=r.ecn.number) if r.ecn else None,
        can_decide=bool(options),
        acting_options=[UserBrief.model_validate(u) for u in options],
        can_cancel=r.status in (ReviewStatus.in_progress, ReviewStatus.returned) and owner,
        can_resubmit=r.status == ReviewStatus.returned and owner,
        returnable_steps=[{"order": s.order, "name": s.name} for s in workflow.returnable_steps(r)] if options else [],
        returned=ReviewDecisionOut.model_validate(returned) if returned else None,
        markup_block=markups.get_config(db)["block_approval"],
        can_markup=can_markup,
        warnings=warnings or [],
        checklist=r.checklist,
    )


@router.post("", response_model=ReviewOut, status_code=201)
def submit(db: DB, user: Editor, body: ReviewSubmitIn):
    """送審文件發行（可以一次送多份）。"""
    ids = list(dict.fromkeys(body.document_ids))
    docs = db.scalars(
        select(Document)
        .where(Document.id.in_(ids))
        .options(selectinload(Document.versions), selectinload(Document.checkout).selectinload(CheckOut.user))
    ).all()
    if len(docs) != len(ids):
        raise HTTPException(404, "找不到部分文件")
    by_id = {d.id: d for d in docs}
    req = workflow.submit_release(db, [by_id[i] for i in ids], user, body.title, body.comment, body.checklist_confirmed)
    db.commit()
    return review_out(db, load_review(db, req.id), user)


@router.get("", response_model=ReviewPage)
def list_reviews(
    db: DB,
    user: CurrentUser,
    status: ReviewStatus | None = None,
    kind: ReviewKind | None = None,
    mine: bool = False,
    document_id: int | None = None,
    q: str | None = None,
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
):
    stmt = select(ReviewRequest)
    if status:
        stmt = stmt.where(ReviewRequest.status == status)
    if kind:
        stmt = stmt.where(ReviewRequest.kind == kind)
    if mine:
        stmt = stmt.where(ReviewRequest.submitted_by_id == user.id)
    if document_id:
        stmt = stmt.where(ReviewRequest.items.any(ReviewItem.document_id == document_id))
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(ReviewRequest.number.ilike(like) | ReviewRequest.title.ilike(like))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(
        stmt.options(selectinload(ReviewRequest.steps)).order_by(ReviewRequest.id.desc()).offset(offset).limit(limit)
    ).all()
    return ReviewPage(total=total, items=_with_counts(db, [ReviewBrief.build(r) for r in rows]))


@router.get("/inbox", response_model=list[ReviewBrief])
def inbox(db: DB, user: CurrentUser):
    """我的待辦：輪到我簽核的審核單。"""
    out = [ReviewBrief.build(r) for r in workflow.returned_for(db, user)]
    for r, options in workflow.pending_for(db, user):
        b = ReviewBrief.build(r)
        b.acting_for = [UserBrief.model_validate(u) for u in options if u.id != user.id]
        out.append(b)
    return _with_counts(db, out)


@router.get("/inbox/count")
def inbox_count(db: DB, user: CurrentUser):
    return {"count": len(workflow.pending_for(db, user)) + len(workflow.returned_for(db, user))}


@router.get("/{review_id}", response_model=ReviewOut)
def get_review(db: DB, user: CurrentUser, review_id: int):
    return review_out(db, load_review(db, review_id), user)


@router.post("/{review_id}/decide", response_model=ReviewOut)
def decide(db: DB, user: CurrentUser, review_id: int, body: DecisionIn):
    r = load_review(db, review_id)
    for item in r.items:  # 發行時會用到版本清單
        db.refresh(item.document, ["versions"])
    pending = markups.unresolved_count(db, r.id)
    workflow.decide(db, r, user, body.decision, body.comment, body.on_behalf_of, body.return_to)
    db.commit()
    db.expire_all()
    warnings = []
    if body.decision == workflow.Decision.approve and pending:
        warnings.append(f"核准時尚有 {pending} 則未結案的審查意見")
    return review_out(db, load_review(db, review_id), user, warnings)


@router.post("/{review_id}/resubmit", response_model=ReviewOut)
def resubmit(db: DB, user: Editor, review_id: int, body: CommentIn | None = None):
    """退回修改後重新送出，從退回的關卡接著審。"""
    r = load_review(db, review_id)
    for item in r.items:
        db.refresh(item.document, ["versions"])
    workflow.resubmit(db, r, user, body.comment if body else "")
    db.commit()
    db.expire_all()
    return review_out(db, load_review(db, review_id), user)


@router.post("/{review_id}/cancel", response_model=ReviewOut)
def cancel(db: DB, user: CurrentUser, review_id: int, body: CommentIn | None = None):
    r = load_review(db, review_id)
    workflow.cancel(db, r, user)
    db.commit()
    db.expire_all()
    return review_out(db, load_review(db, review_id), user)

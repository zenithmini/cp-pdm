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
    DocRef,
    ECNRef,
    ECRBrief,
    GroupBrief,
    ReviewBrief,
    ReviewDecisionOut,
    ReviewItemOut,
    ReviewOut,
    ReviewPage,
    ReviewStepOut,
    ReviewSubmitIn,
    UserBrief,
    VersionRef,
)
from app.services import workflow

router = APIRouter(prefix="/api/reviews", tags=["workflow"])


def load_review(db, review_id: int) -> ReviewRequest:
    r = db.scalar(
        select(ReviewRequest)
        .where(ReviewRequest.id == review_id)
        .options(
            selectinload(ReviewRequest.steps).selectinload(ReviewStep.decisions),
            selectinload(ReviewRequest.items).selectinload(ReviewItem.document),
            selectinload(ReviewRequest.items).selectinload(ReviewItem.version),
        )
    )
    if not r:
        raise HTTPException(404, "找不到審核單")
    return r


def review_out(r: ReviewRequest, user: User) -> ReviewOut:
    brief = ReviewBrief.build(r)
    return ReviewOut(
        **brief.model_dump(),
        comment=r.comment,
        steps=[
            ReviewStepOut(
                id=s.id,
                order=s.order,
                name=s.name,
                group=GroupBrief.model_validate(s.group),
                mode=s.mode,
                status=s.status,
                approvers=[UserBrief.model_validate(u) for u in workflow.approvers(s, r)],
                decisions=[ReviewDecisionOut.model_validate(d) for d in s.decisions],
            )
            for s in r.steps
        ],
        items=[ReviewItemOut(document=DocRef.build(i.document), version=VersionRef.build(i.version)) for i in r.items],
        ecr=ECRBrief.build(r.ecr) if r.ecr else None,
        ecn=ECNRef(id=r.ecn.id, number=r.ecn.number) if r.ecn else None,
        can_decide=workflow.can_decide(r, user),
        can_cancel=r.status == ReviewStatus.in_progress and (r.submitted_by_id == user.id or user.role == Role.admin),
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
    req = workflow.submit_release(db, [by_id[i] for i in ids], user, body.title, body.comment)
    db.commit()
    return review_out(load_review(db, req.id), user)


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
    return ReviewPage(total=total, items=[ReviewBrief.build(r) for r in rows])


@router.get("/inbox", response_model=list[ReviewBrief])
def inbox(db: DB, user: CurrentUser):
    """我的待辦：輪到我簽核的審核單。"""
    return [ReviewBrief.build(r) for r in workflow.pending_for(db, user)]


@router.get("/inbox/count")
def inbox_count(db: DB, user: CurrentUser):
    return {"count": len(workflow.pending_for(db, user))}


@router.get("/{review_id}", response_model=ReviewOut)
def get_review(db: DB, user: CurrentUser, review_id: int):
    return review_out(load_review(db, review_id), user)


@router.post("/{review_id}/decide", response_model=ReviewOut)
def decide(db: DB, user: CurrentUser, review_id: int, body: DecisionIn):
    r = load_review(db, review_id)
    for item in r.items:  # 發行時會用到版本清單
        db.refresh(item.document, ["versions"])
    workflow.decide(db, r, user, body.decision, body.comment)
    db.commit()
    db.expire_all()
    return review_out(load_review(db, review_id), user)


@router.post("/{review_id}/cancel", response_model=ReviewOut)
def cancel(db: DB, user: CurrentUser, review_id: int, body: CommentIn | None = None):
    r = load_review(db, review_id)
    workflow.cancel(db, r, user)
    db.commit()
    db.expire_all()
    return review_out(load_review(db, review_id), user)

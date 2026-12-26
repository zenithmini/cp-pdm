from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.deps import DB, CurrentUser, Editor
from app.models import ChangeNotice, ChangeRequest, ECNStatus, ECRStatus, Project, ReviewRequest
from app.schemas import (
    CommentIn,
    DocRef,
    ECNBrief,
    ECNIn,
    ECNItemOut,
    ECNOut,
    ECRBrief,
    ECRIn,
    ECROut,
    ECRUpdate,
    ProjectOut,
    ReviewBrief,
    ReviewOut,
    VersionRef,
)
from app.services.ai.ecr_ai import checklist_out
from app.services import audit, changes, prototypes, visual_compare, workflow
from app.api.reviews import load_review, review_out

router = APIRouter(prefix="/api/changes", tags=["changes"])


def _ecr(db, ecr_id: int) -> ChangeRequest:
    e = db.get(ChangeRequest, ecr_id)
    if not e:
        raise HTTPException(404, "找不到 ECR")
    return e


def _ecn(db, ecn_id: int) -> ChangeNotice:
    n = db.get(ChangeNotice, ecn_id)
    if not n:
        raise HTTPException(404, "找不到 ECN")
    return n


def _ecr_out(db, e: ChangeRequest) -> ECROut:
    reviews = db.scalars(select(ReviewRequest).where(ReviewRequest.ecr_id == e.id).order_by(ReviewRequest.id.desc())).all()
    return ECROut(
        **ECRBrief.build(e).model_dump(),
        reason=e.reason,
        before_text=e.before_text,
        after_text=e.after_text,
        description=e.description,
        project=ProjectOut.model_validate(e.project) if e.project else None,
        documents=[DocRef.build(d) for d in e.documents],
        notices=[ECNBrief.build(n) for n in e.notices],
        reviews=[ReviewBrief.build(r) for r in reviews],
        prototype_issues=prototypes.ecr_sources(db, e.id),
        ai_summary=e.ai_summary,
        checklist=checklist_out(e),
    )


def _ecn_out(db, n: ChangeNotice) -> ECNOut:
    reviews = db.scalars(select(ReviewRequest).where(ReviewRequest.ecn_id == n.id).order_by(ReviewRequest.id.desc())).all()
    return ECNOut(
        **ECNBrief.build(n).model_dump(),
        description=n.description,
        items=[
            ECNItemOut(
                document=DocRef.build(i.document),
                from_revision=i.from_revision,
                from_version_id=(b.id if (b := visual_compare.ecn_base(i)) else None),
                to_version=VersionRef.build(i.to_version) if i.to_version else None,
                done=changes.item_done(i),
            )
            for i in n.items
        ],
        reviews=[ReviewBrief.build(r) for r in reviews],
        ecr_checklist=checklist_out(n.ecr) if n.ecr else None,
    )


def _check_project(db, project_id):
    if project_id is not None and not db.get(Project, project_id):
        raise HTTPException(404, "找不到專案")


# ---------------------------------------------------------------- ECR


@router.get("/ecr", response_model=list[ECRBrief])
def list_ecr(db: DB, _: CurrentUser, status: ECRStatus | None = None, q: str | None = None, limit: int = Query(200, le=500)):
    stmt = select(ChangeRequest)
    if status:
        stmt = stmt.where(ChangeRequest.status == status)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(ChangeRequest.number.ilike(like) | ChangeRequest.title.ilike(like))
    return [ECRBrief.build(e) for e in db.scalars(stmt.order_by(ChangeRequest.id.desc()).limit(limit))]


@router.post("/ecr", response_model=ECROut, status_code=201)
def create_ecr(db: DB, user: Editor, body: ECRIn):
    _check_project(db, body.project_id)
    e = changes.create_ecr(db, user, **body.model_dump())
    db.commit()
    return _ecr_out(db, e)


@router.get("/ecr/{ecr_id}", response_model=ECROut)
def get_ecr(db: DB, _: CurrentUser, ecr_id: int):
    return _ecr_out(db, _ecr(db, ecr_id))


@router.patch("/ecr/{ecr_id}", response_model=ECROut)
def update_ecr(db: DB, user: Editor, ecr_id: int, body: ECRUpdate):
    data = body.model_dump(exclude_unset=True)
    _check_project(db, data.get("project_id"))
    e = changes.update_ecr(db, _ecr(db, ecr_id), user, data)
    db.commit()
    return _ecr_out(db, e)


@router.post("/ecr/{ecr_id}/submit", response_model=ReviewOut, status_code=201)
def submit_ecr(db: DB, user: Editor, ecr_id: int, body: CommentIn | None = None):
    req = workflow.submit_ecr(db, _ecr(db, ecr_id), user, body.comment if body else "")
    db.commit()
    return review_out(db, load_review(db, req.id), user)


# ---------------------------------------------------------------- ECN


@router.get("/ecn", response_model=list[ECNBrief])
def list_ecn(db: DB, _: CurrentUser, status: ECNStatus | None = None, q: str | None = None, limit: int = Query(200, le=500),
             disposition: str | None = None):
    stmt = select(ChangeNotice)
    if status:
        stmt = stmt.where(ChangeNotice.status == status)
    if disposition == "open":  # 有處置列且還沒全部完成
        from app.models import ChangeNoticeItem, EcnDisposition

        has = select(ChangeNoticeItem.ecn_id).join(EcnDisposition).where(EcnDisposition.done_at.is_(None))
        stmt = stmt.where(ChangeNotice.id.in_(has))
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(ChangeNotice.number.ilike(like) | ChangeNotice.title.ilike(like))
    from sqlalchemy.orm import selectinload

    from app.models import ChangeNoticeItem

    # P73：清單會用到的關聯一次載入，查詢數不隨筆數增加
    stmt = stmt.options(selectinload(ChangeNotice.ecr), selectinload(ChangeNotice.created_by),
                        selectinload(ChangeNotice.items).selectinload(ChangeNoticeItem.dispositions))
    return [ECNBrief.build(n) for n in db.scalars(stmt.order_by(ChangeNotice.id.desc()).limit(limit))]


@router.post("/ecn", response_model=ECNOut, status_code=201)
def create_ecn(db: DB, user: Editor, body: ECNIn):
    ecr = _ecr(db, body.ecr_id) if body.ecr_id else None
    n = changes.create_ecn(
        db, user, title=body.title, description=body.description, ecr=ecr, document_ids=body.document_ids
    )
    db.commit()
    return _ecn_out(db, n)


@router.get("/ecn/{ecn_id}", response_model=ECNOut)
def get_ecn(db: DB, _: CurrentUser, ecn_id: int):
    return _ecn_out(db, _ecn(db, ecn_id))


@router.post("/ecn/{ecn_id}/execute", response_model=ECNOut)
def execute_ecn(db: DB, user: Editor, ecn_id: int):
    n = changes.execute_ecn(db, _ecn(db, ecn_id), user)
    db.commit()
    return _ecn_out(db, n)


class ECNUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None


@router.patch("/ecn/{ecn_id}", response_model=ECNOut)
def update_ecn(db: DB, user: Editor, ecn_id: int, body: ECNUpdate):
    """修改 ECN 標題與變更說明（例如存入 AI 產生的變更摘要）；結案後不能修改。"""
    n = _ecn(db, ecn_id)
    if n.status != ECNStatus.open:
        raise HTTPException(409, "ECN 已結案，不能修改")
    data = body.model_dump(exclude_unset=True)
    for k, v in data.items():
        setattr(n, k, v.strip() if k == "title" else v)
    audit.log(db, user, "update", "ecn", n.id, fields=sorted(data))
    db.commit()
    return _ecn_out(db, n)


@router.get("/ecn/{ecn_id}/bom-diff")
def ecn_bom_diff(db: DB, _: CurrentUser, ecn_id: int):
    """ECN 受影響組立的 BOM 差異（P35）：原版次發行版 vs ECN 開出的新版本。"""
    from app.services import bom_compare

    return bom_compare.for_ecn(db, _ecn(db, ecn_id))


# ---------------------------------------------------------------- P90 AI 影響分析與變更檢查清單


class EcrApplyIn(BaseModel):
    summary: bool | str = False
    areas: list[int] = []
    checks: list[dict] = []
    history: list[int] = []
    add_docs: list[int] = []


class ChecklistIn(BaseModel):
    items: list[dict]


class ChecklistMarkIn(BaseModel):
    done: bool = True
    note: str = Field(default="", max_length=300)


@router.get("/ecr/{ecr_id}/ai-review")
def ecr_ai_current(db: DB, _: CurrentUser, ecr_id: int):
    from app.services.ai import ecr_ai

    return ecr_ai.current(db, _ecr(db, ecr_id))


@router.post("/ecr/{ecr_id}/ai-review")
def ecr_ai_run(db: DB, user: Editor, ecr_id: int):
    from app.services.ai import ecr_ai

    return ecr_ai.review(db, user, _ecr(db, ecr_id))


@router.post("/ecr/reviews/{rid}/apply")
def ecr_ai_apply(db: DB, user: Editor, rid: int, body: EcrApplyIn):
    from app.services.ai import ecr_ai

    return ecr_ai.apply(db, user, ecr_ai.get_review(db, rid), body.model_dump())


@router.post("/ecr/reviews/{rid}/dismiss")
def ecr_ai_dismiss(db: DB, user: Editor, rid: int):
    from app.services.ai import ecr_ai

    return ecr_ai.dismiss(db, user, ecr_ai.get_review(db, rid))


@router.put("/ecr/{ecr_id}/checklist")
def ecr_checklist_set(db: DB, user: Editor, ecr_id: int, body: ChecklistIn):
    from app.services.ai import ecr_ai

    return ecr_ai.set_checklist(db, user, _ecr(db, ecr_id), body.items)


@router.post("/ecr/{ecr_id}/checklist/{item_id}/done")
def ecr_checklist_mark(db: DB, user: Editor, ecr_id: int, item_id: str, body: ChecklistMarkIn):
    from app.services.ai import ecr_ai

    return ecr_ai.mark(db, user, _ecr(db, ecr_id), item_id, body.done, body.note)


@router.get("/ecr/{ecr_id}/form.pdf")
def ecr_form_pdf(db: DB, _: CurrentUser, ecr_id: int):
    from app.api.common import disposition
    from app.services import ecr_form

    e = _ecr(db, ecr_id)
    return Response(ecr_form.ecr_pdf(db, e), media_type="application/pdf",
                    headers={"Content-Disposition": disposition(f"{e.number}_設計變更單.pdf", inline=True)})


@router.get("/ecr/{ecr_id}/checklist.xlsx")
def ecr_checklist_xlsx(db: DB, _: CurrentUser, ecr_id: int):
    from app.api.common import disposition
    from app.services.ai import ecr_ai

    e = _ecr(db, ecr_id)
    return Response(ecr_ai.checklist_xlsx(e), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": disposition(f"{e.number or 'ECR'}-變更檢查清單.xlsx")})

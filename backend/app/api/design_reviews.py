"""設計審查會議與待辦（P36）。"""

from datetime import date
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.common import disposition
from app.deps import DB, Admin, CurrentUser, Editor
from app.models import Document
from app.services import design_reviews as dr

router = APIRouter(prefix="/api", tags=["design-reviews"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
Stage = Literal["dr0", "dr1", "dr2", "dr3", "other"]


class SettingsIn(BaseModel):
    enabled: bool = True
    on_submit: Literal["off", "warn", "block"] = "warn"
    remind_days: int = Field(3, ge=0, le=30)


@router.get("/design-reviews/settings")
def get_settings(db: DB, _: Admin):
    return dr.get_config(db)


@router.put("/design-reviews/settings")
def put_settings(db: DB, user: Admin, body: SettingsIn):
    cfg = dr.save_config(db, body.model_dump(), user)
    db.commit()
    return cfg


@router.get("/design-reviews/precheck")
def precheck(db: DB, _: CurrentUser, document_ids: list[int] = Query(default=[])):
    docs = []
    for i in dict.fromkeys(document_ids):
        d = db.scalar(select(Document).where(Document.id == i).options(selectinload(Document.versions)))
        if not d:
            raise HTTPException(404, "找不到文件")
        docs.append(d)
    return dr.precheck(db, docs)


class ReviewIn(BaseModel):
    title: str = Field("", max_length=255)
    stage: Stage = "other"
    project_id: int | None = None
    held_on: date | None = None
    location: str = Field("", max_length=100)
    chair_id: int | None = None
    external_attendees: str = ""
    minutes: str = ""
    conclusion: Literal["", "pass", "conditional", "fail"] = ""
    attendee_ids: list[int] = []
    document_ids: list[int] = []


class ReviewUpdate(BaseModel):
    title: str | None = Field(None, max_length=255)
    stage: Stage | None = None
    project_id: int | None = None
    held_on: date | None = None
    location: str | None = Field(None, max_length=100)
    chair_id: int | None = None
    external_attendees: str | None = None
    minutes: str | None = None
    conclusion: Literal["", "pass", "conditional", "fail"] | None = None
    attendee_ids: list[int] | None = None
    document_ids: list[int] | None = None


@router.get("/design-reviews")
def list_reviews(db: DB, user: CurrentUser, q: str = "", project_id: int | None = None, stage: str = "", status: str = "",
                 mine: bool = False):
    rows = dr.search_reviews(db, q=q, project_id=project_id, stage=stage, status=status, mine_user=user if mine else None)
    return {"items": [dr.review_out(r, user, full=False) for r in rows], "stages": dr.STAGES}


@router.post("/design-reviews", status_code=201)
def create_review(db: DB, user: Editor, body: ReviewIn):
    data = body.model_dump()
    if data.get("chair_id") is None:
        data.pop("chair_id")
    r = dr.create(db, user, data)
    db.commit()
    return dr.review_out(dr.load(db, r.id), user)


@router.get("/design-reviews/{rid}")
def get_review(db: DB, user: CurrentUser, rid: int):
    return dr.review_out(dr.load(db, rid), user)


@router.put("/design-reviews/{rid}")
def update_review(db: DB, user: Editor, rid: int, body: ReviewUpdate):
    r = dr.load(db, rid)
    dr.update(db, r, user, body.model_dump(exclude_unset=True))
    db.commit()
    return dr.review_out(dr.load(db, rid), user)


@router.delete("/design-reviews/{rid}", status_code=204)
def delete_review(db: DB, user: Editor, rid: int):
    dr.delete(db, dr.load(db, rid), user)
    db.commit()


class StatusIn(BaseModel):
    status: Literal["planned", "held", "closed"]


@router.post("/design-reviews/{rid}/status")
def set_status(db: DB, user: Editor, rid: int, body: StatusIn):
    r = dr.load(db, rid)
    dr.set_status(db, r, user, body.status)
    db.commit()
    return dr.review_out(dr.load(db, rid), user)


@router.get("/design-reviews/{rid}/export.xlsx")
def export_review(db: DB, _: CurrentUser, rid: int):
    r = dr.load(db, rid)
    return Response(dr.export_review(r), media_type=XLSX, headers={"Content-Disposition": disposition(f"{r.number}_會議紀錄.xlsx")})


class ActionIn(BaseModel):
    title: str = Field("", max_length=255)
    detail: str = ""
    owner_id: int | None = None
    due_date: date | None = None
    severity: Literal["normal", "important"] = "normal"
    document_id: int | None = None


class ActionUpdate(BaseModel):
    title: str | None = Field(None, max_length=255)
    detail: str | None = None
    owner_id: int | None = None
    due_date: date | None = None
    severity: Literal["normal", "important"] | None = None
    document_id: int | None = None


@router.post("/design-reviews/{rid}/actions", status_code=201)
def add_action(db: DB, user: Editor, rid: int, body: ActionIn):
    r = dr.load(db, rid)
    a = dr.add_action(db, r, user, body.model_dump())
    db.commit()
    return dr.action_out(dr.load_action(db, a.id), user)


@router.put("/dr-actions/{aid}")
def update_action(db: DB, user: Editor, aid: int, body: ActionUpdate):
    a = dr.load_action(db, aid)
    dr.update_action(db, a, user, body.model_dump(exclude_unset=True))
    db.commit()
    return dr.action_out(dr.load_action(db, aid), user)


class CloseIn(BaseModel):
    status: Literal["done", "cancelled"] = "done"
    resolution: str = ""


@router.post("/dr-actions/{aid}/close")
def close_action(db: DB, user: Editor, aid: int, body: CloseIn):
    a = dr.load_action(db, aid)
    dr.close_action(db, a, user, body.status, body.resolution)
    db.commit()
    return dr.action_out(dr.load_action(db, aid), user)


@router.post("/dr-actions/{aid}/reopen")
def reopen_action(db: DB, user: Editor, aid: int):
    a = dr.load_action(db, aid)
    dr.reopen_action(db, a, user)
    db.commit()
    return dr.action_out(dr.load_action(db, aid), user)


def _actions(db, user, mine: bool, owner_id: int | None, status: str, project_id: int | None, q: str):
    return dr.search_actions(db, owner_id=user.id if mine else owner_id, status=status, project_id=project_id, q=q)


@router.get("/dr-actions")
def list_actions(db: DB, user: CurrentUser, mine: bool = False, owner_id: int | None = None, status: str = "open",
                 project_id: int | None = None, q: str = ""):
    rows = _actions(db, user, mine, owner_id, status, project_id, q)
    return {"items": [dr.action_out(a, user) for a in rows]}


@router.get("/dr-actions/export.xlsx")
def export_actions(db: DB, user: CurrentUser, mine: bool = False, owner_id: int | None = None, status: str = "open",
                   project_id: int | None = None, q: str = ""):
    rows = _actions(db, user, mine, owner_id, status, project_id, q)
    return Response(dr.export_actions(rows), media_type=XLSX, headers={"Content-Disposition": disposition("設計審查待辦.xlsx")})


@router.get("/documents/{doc_id}/design-reviews")
def document_reviews(db: DB, user: CurrentUser, doc_id: int):
    d = db.scalar(select(Document).where(Document.id == doc_id).options(selectinload(Document.versions)))
    if not d:
        raise HTTPException(404, "找不到文件")
    return dr.for_document(db, d, user)


# ---------------------------------------------------------------- P91 設計審查 AI 助理


class AskedIn(BaseModel):
    asked: bool = True


@router.get("/design-reviews/{rid}/ai/{kind}")
def dr_ai_current(db: DB, _: CurrentUser, rid: int, kind: Literal["prep", "minutes"]):
    from app.services.ai import dr_ai

    return dr_ai.current(db, kind, dr.load(db, rid))


@router.post("/design-reviews/{rid}/ai/{kind}")
def dr_ai_run(db: DB, user: Editor, rid: int, kind: Literal["prep", "minutes"]):
    from app.services.ai import dr_ai

    return dr_ai.review(db, user, kind, dr.load(db, rid))


@router.put("/design-reviews/{rid}/ai-prep/questions/{i}")
def dr_ai_asked(db: DB, user: Editor, rid: int, i: int, body: AskedIn):
    from app.services.ai import dr_ai

    return dr_ai.mark_question(db, user, dr.load(db, rid), i, body.asked)


@router.post("/dr-ai/{aid}/apply")
def dr_ai_apply(db: DB, user: CurrentUser, aid: int, body: dict):
    from app.services.ai import dr_ai

    return dr_ai.apply(db, user, dr_ai.get_review(db, aid), body or {})


@router.post("/dr-ai/{aid}/dismiss")
def dr_ai_dismiss(db: DB, user: Editor, aid: int):
    from app.services.ai import dr_ai

    return dr_ai.dismiss(db, user, dr_ai.get_review(db, aid))

"""設計經驗庫與送審檢查表（P32）。"""

from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.common import disposition
from app.deps import DB, Admin, CurrentUser, Editor
from app.models import Document
from app.services import lessons

router = APIRouter(prefix="/api", tags=["lessons"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class SettingsIn(BaseModel):
    enabled: bool = True
    enforce: bool = True
    lesson_min_severity: Literal["info", "important", "critical"] = "important"
    self_check: bool = True


@router.get("/lessons/settings")
def get_settings(db: DB, _: Admin):
    return lessons.get_config(db)


@router.put("/lessons/settings")
def put_settings(db: DB, user: Admin, body: SettingsIn):
    cfg = lessons.save_config(db, body.model_dump(), user)
    db.commit()
    return cfg


class LessonIn(BaseModel):
    title: str = Field("", max_length=255)
    problem: str = ""
    cause: str = ""
    recommendation: str = ""
    severity: Literal["info", "important", "critical"] = "important"
    tags: list[str] = []
    doc_types: list[str] = []
    category_id: int | None = None
    project_id: int | None = None
    document_ids: list[int] = []
    source_type: Literal["manual", "field_report", "ecr", "submittal", "design_review", "inspection", "fmea_row", "quality_issue"] = "manual"
    source_id: int | None = None
    source_label: str = Field("", max_length=100)


class LessonUpdate(BaseModel):
    title: str | None = Field(None, max_length=255)
    problem: str | None = None
    cause: str | None = None
    recommendation: str | None = None
    severity: Literal["info", "important", "critical"] | None = None
    tags: list[str] | None = None
    doc_types: list[str] | None = None
    category_id: int | None = None
    project_id: int | None = None
    document_ids: list[int] | None = None


def _query(db, q, tag, doc_type, severity, source_type, status, document_id):
    return lessons.search(db, q=q, tag=tag, doc_type=doc_type, severity=severity, source_type=source_type, status=status,
                          document_id=document_id)


@router.get("/lessons")
def search(
    db: DB,
    user: CurrentUser,
    q: str = "",
    tag: str = "",
    doc_type: str = "",
    severity: str = "",
    source_type: str = "",
    status: str = "active",
    document_id: int | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
):
    rows, counts = _query(db, q, tag, doc_type, severity, source_type, status, document_id)
    start = (page - 1) * page_size
    return {"items": [lessons.out(x, user) for x in rows[start:start + page_size]], "total": len(rows), "counts": counts}


@router.get("/lessons/export.xlsx")
def export(db: DB, _: CurrentUser, q: str = "", tag: str = "", doc_type: str = "", severity: str = "", source_type: str = "",
           status: str = "active", document_id: int | None = None):
    rows, _c = _query(db, q, tag, doc_type, severity, source_type, status, document_id)
    return Response(lessons.export_excel(rows), media_type=XLSX, headers={"Content-Disposition": disposition("設計經驗.xlsx")})


@router.get("/lessons/tags")
def tags(db: DB, _: CurrentUser):
    return lessons.all_tags(db)


@router.get("/lessons/draft")
def draft(db: DB, _: Editor, source_type: str, source_id: int):
    return lessons.draft_from(db, source_type, source_id)


@router.get("/lessons/for-submit")
def for_submit(db: DB, _: CurrentUser, document_ids: str = ""):
    """送審視窗：適用的檢查表與設計經驗。document_ids 以逗號分隔。"""
    try:
        ids = [int(x) for x in document_ids.split(",") if x.strip()]
    except ValueError:
        raise HTTPException(422, "document_ids 格式錯誤")
    docs = db.scalars(select(Document).where(Document.id.in_(ids)).options(selectinload(Document.versions))).all() if ids else []
    by_id = {d.id: d for d in docs}
    return lessons.applicable(db, [by_id[i] for i in ids if i in by_id])


@router.post("/lessons", status_code=201)
def create(db: DB, user: Editor, body: LessonIn):
    x = lessons.create(db, user, body.model_dump())
    db.commit()
    return lessons.out(lessons.load(db, x.id), user)


@router.get("/lessons/{lid}")
def get(db: DB, user: CurrentUser, lid: int):
    return lessons.out(lessons.load(db, lid), user)


@router.put("/lessons/{lid}")
def update(db: DB, user: Editor, lid: int, body: LessonUpdate):
    lessons.update(db, lessons.load(db, lid), user, body.model_dump(exclude_unset=True))
    db.commit()
    db.expire_all()
    return lessons.out(lessons.load(db, lid), user)


@router.post("/lessons/{lid}/archive")
def archive(db: DB, user: Editor, lid: int):
    lessons.set_status(db, lessons.load(db, lid), user, "archived")
    db.commit()
    return lessons.out(lessons.load(db, lid), user)


@router.post("/lessons/{lid}/restore")
def restore(db: DB, user: Editor, lid: int):
    lessons.set_status(db, lessons.load(db, lid), user, "active")
    db.commit()
    return lessons.out(lessons.load(db, lid), user)


@router.get("/documents/{doc_id}/lessons")
def document_lessons(db: DB, user: CurrentUser, doc_id: int):
    doc = db.get(Document, doc_id)
    if not doc:
        raise HTTPException(404, "找不到文件")
    return lessons.for_document(db, doc, user)


class ChecklistItemIn(BaseModel):
    text: str = ""
    hint: str = ""
    condition: str = ""


class ChecklistIn(BaseModel):
    name: str = Field("", max_length=100)
    description: str = ""
    doc_types: list[str] = []
    category_id: int | None = None
    project_id: int | None = None
    is_active: bool = True
    items: list[str | ChecklistItemIn] = []


@router.get("/checklists")
def list_checklists(db: DB, _: CurrentUser):
    return [lessons.checklist_out(c) for c in lessons.list_checklists(db)]


@router.post("/checklists", status_code=201)
def create_checklist(db: DB, user: Editor, body: ChecklistIn):
    c = lessons.save_checklist(db, user, body.model_dump())
    db.commit()
    return lessons.checklist_out(lessons.load_checklist(db, c.id))


@router.put("/checklists/{cid}")
def update_checklist(db: DB, user: Editor, cid: int, body: ChecklistIn):
    lessons.save_checklist(db, user, body.model_dump(), lessons.load_checklist(db, cid))
    db.commit()
    db.expire_all()
    return lessons.checklist_out(lessons.load_checklist(db, cid))


@router.delete("/checklists/{cid}")
def delete_checklist(db: DB, user: Editor, cid: int):
    result = lessons.delete_checklist(db, lessons.load_checklist(db, cid), user)
    db.commit()
    return {"result": result}

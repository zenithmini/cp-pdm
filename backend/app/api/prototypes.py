"""P51：試作樣機問題追蹤。"""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field

from app.api.common import disposition
from app.deps import DB, CurrentUser, Editor
from app.models import Document, PrototypeBuild, PrototypeIssue
from app.services import prototypes

router = APIRouter(tags=["prototypes"])
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class BuildIn(BaseModel):
    code: str | None = Field(None, max_length=40)
    name: str | None = Field(None, max_length=200)
    project_id: int | None = None
    top_document_id: int | None = None
    machine_id: int | None = None
    status: str | None = None
    start_date: date | None = None
    finish_date: date | None = None
    note: str | None = None
    carry_over: bool = False


class IssueIn(BaseModel):
    title: str | None = Field(None, max_length=255)
    description: str | None = None
    category: str | None = None
    severity: str | None = None
    bom_path: str | None = Field(None, max_length=100)
    document_id: int | None = None
    assignee_id: int | None = None
    due_date: date | None = None
    root_cause: str | None = None
    countermeasure: str | None = None
    countermeasure_type: str | None = None
    verify_build_id: int | None = None


class StatusIn(BaseModel):
    status: str
    reason: str = ""


class VerifyIn(BaseModel):
    result: str
    note: str = ""
    build_id: int | None = None


class CommentIn(BaseModel):
    body: str = Field(min_length=1, max_length=5000)


def _build(db, build_id: int) -> PrototypeBuild:
    b = db.get(PrototypeBuild, build_id)
    if not b:
        raise HTTPException(404, "找不到這次試作")
    return b


def _issue(db, issue_id: int) -> PrototypeIssue:
    i = db.get(PrototypeIssue, issue_id)
    if not i:
        raise HTTPException(404, "找不到這個試作問題")
    return i


@router.get("/api/prototypes/meta")
def meta(_: CurrentUser):
    return {
        "build_status": prototypes.BUILD_STATUS,
        "categories": prototypes.CATEGORIES,
        "severity": prototypes.SEVERITY,
        "status": prototypes.STATUS,
        "cm_types": prototypes.CM_TYPES,
    }


@router.get("/api/prototypes")
def list_builds(db: DB, _: CurrentUser, project_id: int | None = None, status: str | None = None):
    return prototypes.list_builds(db, project_id, status)


@router.post("/api/prototypes", status_code=201)
def create_build(db: DB, user: Editor, body: BuildIn):
    b = prototypes.create_build(db, user, body.model_dump(exclude_unset=True))
    db.commit()
    return prototypes.build_out(db, b, detail=True)


@router.get("/api/prototypes/stats")
def stats(db: DB, _: CurrentUser, project_id: int | None = None, top_document_id: int | None = None):
    return prototypes.stats(db, project_id, top_document_id)


@router.get("/api/prototypes/issues")
def issues(
    db: DB,
    _: CurrentUser,
    build_id: int | None = None,
    status: str | None = None,
    severity: str | None = None,
    category: str | None = None,
    assignee_id: int | None = None,
    document_id: int | None = None,
    verify_build_id: int | None = None,
    project_id: int | None = None,
    q: str | None = None,
):
    rows = prototypes.search(db, build_id, status, severity, category, assignee_id, document_id, verify_build_id, project_id, q)
    return [prototypes.issue_out(i) for i in rows]


@router.get("/api/prototypes/issues.xlsx")
def export(db: DB, _: CurrentUser, build_id: int | None = None, status: str | None = None, project_id: int | None = None):
    rows = prototypes.search(db, build_id, status, project_id=project_id)
    data = prototypes.export(db, list(reversed(rows)), project_id)
    return Response(data, media_type=XLSX, headers={"Content-Disposition": disposition("試作問題.xlsx")})


@router.get("/api/prototypes/issues/{issue_id}")
def issue_detail(db: DB, _: CurrentUser, issue_id: int):
    return prototypes.issue_out(_issue(db, issue_id), detail=True)


@router.patch("/api/prototypes/issues/{issue_id}")
def update_issue(db: DB, user: Editor, issue_id: int, body: IssueIn):
    i = prototypes.update_issue(db, user, _issue(db, issue_id), body.model_dump(exclude_unset=True))
    db.commit()
    return prototypes.issue_out(i, detail=True)


@router.post("/api/prototypes/issues/{issue_id}/status")
def set_status(db: DB, user: Editor, issue_id: int, body: StatusIn):
    i = prototypes.set_status(db, user, _issue(db, issue_id), body.status, body.reason)
    db.commit()
    return prototypes.issue_out(i, detail=True)


@router.post("/api/prototypes/issues/{issue_id}/verify")
def verify(db: DB, user: Editor, issue_id: int, body: VerifyIn):
    i = prototypes.verify(db, user, _issue(db, issue_id), body.result, body.note, body.build_id)
    db.commit()
    return prototypes.issue_out(i, detail=True)


@router.post("/api/prototypes/issues/{issue_id}/ecr", status_code=201)
def to_ecr(db: DB, user: Editor, issue_id: int):
    i = _issue(db, issue_id)
    ecr = prototypes.convert_to_ecr(db, user, i)
    db.commit()
    return {"ecr": {"id": ecr.id, "number": ecr.number}, "issue": prototypes.issue_out(i, detail=True)}


@router.post("/api/prototypes/issues/{issue_id}/comments")
def comment(db: DB, user: CurrentUser, issue_id: int, body: CommentIn):
    i = prototypes.add_comment(db, user, _issue(db, issue_id), body.body)
    db.commit()
    return prototypes.issue_out(i, detail=True)


@router.post("/api/prototypes/issues/{issue_id}/photos")
async def add_photos(db: DB, user: Editor, issue_id: int, photos: Annotated[list[UploadFile], File()]):
    data = [await f.read() for f in photos]
    i = prototypes.add_photos(db, user, _issue(db, issue_id), data)
    db.commit()
    return prototypes.issue_out(i, detail=True)


@router.get("/api/prototypes/issues/{issue_id}/photos/{photo_id}")
def photo(db: DB, _: CurrentUser, issue_id: int, photo_id: int):
    from app.storage import get_storage

    i = _issue(db, issue_id)
    p = next((x for x in i.photos if x.id == photo_id), None)
    if p is None:
        raise HTTPException(404, "找不到這張照片")
    return Response(get_storage().read_bytes(p.storage_key), media_type=p.content_type, headers={"Cache-Control": "private, max-age=3600"})


@router.delete("/api/prototypes/issues/{issue_id}/photos/{photo_id}", status_code=204)
def delete_photo(db: DB, user: Editor, issue_id: int, photo_id: int):
    prototypes.delete_photo(db, user, _issue(db, issue_id), photo_id)
    db.commit()


@router.get("/api/documents/{doc_id}/prototype-issues")
def doc_issues(db: DB, _: CurrentUser, doc_id: int):
    d = db.get(Document, doc_id)
    if not d:
        raise HTTPException(404, "找不到文件")
    return prototypes.doc_issues(db, d)


@router.get("/api/prototypes/{build_id}")
def build_detail(db: DB, _: CurrentUser, build_id: int):
    return prototypes.build_out(db, _build(db, build_id), detail=True)


@router.patch("/api/prototypes/{build_id}")
def update_build(db: DB, user: Editor, build_id: int, body: BuildIn):
    data = body.model_dump(exclude_unset=True)
    data.pop("carry_over", None)
    b = prototypes.update_build(db, user, _build(db, build_id), data)
    db.commit()
    return prototypes.build_out(db, b, detail=True)


@router.post("/api/prototypes/{build_id}/freeze")
def refreeze(db: DB, user: Editor, build_id: int):
    b = prototypes.refreeze(db, user, _build(db, build_id))
    db.commit()
    return prototypes.build_out(db, b, detail=True)


@router.delete("/api/prototypes/{build_id}", status_code=204)
def delete_build(db: DB, user: Editor, build_id: int):
    prototypes.delete_build(db, user, _build(db, build_id))
    db.commit()


@router.post("/api/prototypes/{build_id}/issues", status_code=201)
def create_issue(db: DB, user: Editor, build_id: int, body: IssueIn):
    i = prototypes.create_issue(db, user, _build(db, build_id), body.model_dump(exclude_unset=True))
    db.commit()
    return prototypes.issue_out(i, detail=True)

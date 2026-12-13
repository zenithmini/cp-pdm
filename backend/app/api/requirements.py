"""設計規格書與需求追溯（P42）。"""

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.common import disposition
from app.deps import DB, Admin, CurrentUser, Editor
from app.models import Document, Project
from app.services import requirements as rq

router = APIRouter(prefix="/api", tags=["requirements"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_IMPORT_BYTES = 5 * 1024 * 1024
Num = float | str | None


class ReqIn(BaseModel):
    project_id: int
    code: str = Field("", max_length=64)
    title: str = Field(..., max_length=255)
    description: str = ""
    category: str = ""
    priority: str = "must"
    criterion: str = "text"
    target: Num = None
    lower: Num = None
    upper: Num = None
    unit: str = Field("", max_length=20)
    source: str = Field("", max_length=255)
    source_document_id: int | None = None
    owner_id: int | None = None


class ReqUpdate(BaseModel):
    code: str | None = Field(None, max_length=64)
    title: str | None = Field(None, max_length=255)
    description: str | None = None
    category: str | None = None
    priority: str | None = None
    criterion: str | None = None
    target: Num = None
    lower: Num = None
    upper: Num = None
    unit: str | None = Field(None, max_length=20)
    source: str | None = Field(None, max_length=255)
    source_document_id: int | None = None
    owner_id: int | None = None
    change_note: str = ""


class CancelIn(BaseModel):
    reason: str = ""


class LinkIn(BaseModel):
    target_type: str
    target_id: int
    result_name: str = ""
    note: str = ""


class SettingsIn(BaseModel):
    categories: list[str]
    require_owner: bool = True


def _out(db, rid, user):
    db.expire_all()
    return rq.one_out(db, rq.load(db, rid), user)


def _project(db, project_id: int) -> Project:
    p = db.get(Project, project_id)
    if not p:
        raise HTTPException(404, "找不到專案")
    return p


@router.get("/requirements")
def list_requirements(db: DB, user: CurrentUser, project_id: int | None = None, category: str = "", priority: str = "",
                      status: str = "", verify: str = "", stale: bool = False, owner: str = "", q: str = ""):
    owner_id = user.id if owner == "me" else int(owner) if owner.isdigit() else None
    return {"items": rq.search(db, user, project_id=project_id, category=category, priority=priority, status=status, verify=verify,
                               stale=stale, owner_id=owner_id, q=q)}


@router.get("/requirements/matrix")
def matrix(db: DB, _: CurrentUser, project_id: int):
    _project(db, project_id)
    return rq.matrix(db, project_id)


@router.get("/requirements/stats")
def stats(db: DB, _: CurrentUser, project_id: int | None = None):
    return rq.stats(db, project_id)


@router.get("/requirements/export.xlsx")
def export(db: DB, _: CurrentUser, project_id: int):
    p = _project(db, project_id)
    return Response(rq.export_excel(db, project_id), media_type=XLSX,
                    headers={"Content-Disposition": disposition(f"{p.code}_需求追溯.xlsx")})


@router.post("/requirements/import-excel")
async def import_excel(db: DB, user: Editor, project_id: int = Form(...), file: UploadFile = File(...), commit: bool = Form(False)):
    _project(db, project_id)
    data = await file.read(MAX_IMPORT_BYTES + 1)
    if len(data) > MAX_IMPORT_BYTES:
        raise HTTPException(413, "檔案太大（上限 5 MB）")
    rows = rq.preview_import(db, project_id, rq.parse_excel(data))
    result = {
        "rows": [{k: r.get(k) for k in ("row", "code", "title", "action", "errors", "changes", "number", "target_text")} for r in rows],
        "counts": {a: sum(r["action"] == a for r in rows) for a in ("create", "update", "unchanged", "locked", "error")},
    }
    if commit:
        result["committed"] = rq.commit_import(db, project_id, rows, user)
        db.commit()
    return result


@router.get("/requirements/settings")
def get_settings(db: DB, _: CurrentUser):
    return rq.get_config(db)


@router.put("/requirements/settings")
def put_settings(db: DB, user: Admin, body: SettingsIn):
    cfg = rq.save_config(db, body.model_dump(), user)
    db.commit()
    return cfg


@router.get("/requirements/targets")
def targets(db: DB, _: CurrentUser, type: str, q: str = "", project_id: int | None = None):
    return {"items": rq.targets(db, type, q, project_id)}


@router.post("/requirements", status_code=201)
def create(db: DB, user: Editor, body: ReqIn):
    r = rq.create(db, user, body.model_dump())
    db.commit()
    return _out(db, r.id, user)


@router.get("/requirements/{rid}")
def get_one(db: DB, user: CurrentUser, rid: int):
    return rq.one_out(db, rq.load(db, rid), user)


@router.put("/requirements/{rid}")
def update(db: DB, user: Editor, rid: int, body: ReqUpdate):
    res = rq.update(db, rq.load(db, rid), user, body.model_dump(exclude_unset=True))
    db.commit()
    return {**_out(db, rid, user), "result": res}


@router.delete("/requirements/{rid}", status_code=204)
def delete(db: DB, user: Editor, rid: int):
    rq.delete(db, rq.load(db, rid), user)
    db.commit()


@router.post("/requirements/{rid}/approve")
def approve(db: DB, user: Editor, rid: int):
    rq.approve(db, rq.load(db, rid), user)
    db.commit()
    return _out(db, rid, user)


@router.post("/requirements/{rid}/cancel")
def cancel(db: DB, user: Editor, rid: int, body: CancelIn):
    rq.cancel(db, rq.load(db, rid), user, body.reason)
    db.commit()
    return _out(db, rid, user)


@router.post("/requirements/{rid}/reopen")
def reopen(db: DB, user: Editor, rid: int):
    rq.reopen(db, rq.load(db, rid), user)
    db.commit()
    return _out(db, rid, user)


@router.post("/requirements/{rid}/links", status_code=201)
def add_link(db: DB, user: Editor, rid: int, body: LinkIn):
    rq.add_link(db, rq.load(db, rid), user, body.model_dump())
    db.commit()
    return _out(db, rid, user)


@router.delete("/requirements/{rid}/links/{lid}")
def remove_link(db: DB, user: Editor, rid: int, lid: int):
    rq.remove_link(db, rq.load(db, rid), user, lid)
    db.commit()
    return _out(db, rid, user)


@router.post("/requirements/{rid}/links/{lid}/confirm")
def confirm_link(db: DB, user: Editor, rid: int, lid: int):
    rq.confirm_link(db, rq.load(db, rid), user, lid)
    db.commit()
    return _out(db, rid, user)


@router.get("/documents/{doc_id}/requirements")
def document_requirements(db: DB, user: CurrentUser, doc_id: int):
    d = db.scalar(select(Document).where(Document.id == doc_id).options(selectinload(Document.versions)))
    if not d:
        raise HTTPException(404, "找不到文件")
    return rq.for_document(db, d, user)

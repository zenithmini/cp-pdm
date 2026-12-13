"""DFMEA 設計失效模式與影響分析（P40）。"""

from datetime import date

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.common import disposition
from app.deps import DB, Admin, CurrentUser, Editor
from app.models import Document
from app.services import fmea as fm

router = APIRouter(prefix="/api", tags=["fmea"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
Score = int | str | None


class RowIn(BaseModel):
    id: int | None = None
    item: str = ""
    failure_mode: str = ""
    effect: str = ""
    severity: Score = None
    cause: str = ""
    prevention: str = ""
    occurrence: Score = None
    detection_ctrl: str = ""
    detection: Score = None
    action: str = ""
    owner_id: int | None = None
    due_date: date | None = None
    action_status: str = ""
    document_id: int | None = None


class FmeaIn(BaseModel):
    document_id: int
    title: str = Field(..., max_length=255)
    scope: str = ""
    team: str = ""
    from_bom: bool = False
    rows: list[RowIn] = []


class FmeaUpdate(BaseModel):
    title: str | None = Field(None, max_length=255)
    scope: str | None = None
    team: str | None = None
    rows: list[RowIn] | None = None


class ActionIn(BaseModel):
    action: str | None = None
    owner_id: int | None = None
    due_date: date | None = None
    action_status: str | None = None
    action_taken: str | None = None
    new_severity: Score = None
    new_occurrence: Score = None
    new_detection: Score = None
    document_id: int | None = None
    lesson_id: int | None = None
    inspection_id: int | None = None


class ApIn(BaseModel):
    severity: Score = None
    occurrence: Score = None
    detection: Score = None


class CopyIn(BaseModel):
    document_id: int | None = None


class SettingsIn(BaseModel):
    require_action: bool = True
    submit_check: bool = False
    criteria: dict[str, list[str]] | None = None


def _out(db, fid, user):
    db.expire_all()
    return fm.fmea_out(fm.load(db, fid), user)


@router.get("/fmeas")
def list_fmeas(db: DB, user: CurrentUser, q: str = "", project_id: int | None = None, ap: str = "", needs_review: bool = False,
               mine: bool = False, status: str = ""):
    rows = fm.search(db, user, q=q, project_id=project_id, ap=ap, needs_review=needs_review, mine=mine, status=status)
    return {"items": [fm.fmea_out(f, user, full=False) for f in rows]}


def _actions(db, user, owner, status, overdue, project_id):
    owner_id = user.id if owner == "me" else int(owner) if owner.isdigit() else None
    return fm.actions(db, owner_id=owner_id, status=status, overdue=overdue, project_id=project_id)


@router.get("/fmeas/actions")
def list_actions(db: DB, user: CurrentUser, owner: str = "me", status: str = "open", overdue: bool = False, project_id: int | None = None):
    return {"items": _actions(db, user, owner, status, overdue, project_id)}


@router.get("/fmeas/actions.xlsx")
def export_actions(db: DB, user: CurrentUser, owner: str = "", status: str = "open", overdue: bool = False, project_id: int | None = None):
    rows = _actions(db, user, owner, status, overdue, project_id)
    return Response(fm.export_actions(rows), media_type=XLSX, headers={"Content-Disposition": disposition("DFMEA對策.xlsx")})


@router.get("/fmeas/stats")
def stats(db: DB, _: CurrentUser, project_id: int | None = None):
    return fm.stats(db, project_id)


@router.get("/fmeas/settings")
def get_settings(db: DB, _: CurrentUser):
    return fm.get_config(db)


@router.put("/fmeas/settings")
def put_settings(db: DB, user: Admin, body: SettingsIn):
    cfg = fm.save_config(db, body.model_dump(exclude_none=True), user)
    db.commit()
    return cfg


@router.post("/fmeas/ap")
def ap(_: CurrentUser, body: ApIn):
    s = fm._score(body.severity, "S")
    o = fm._score(body.occurrence, "O")
    d = fm._score(body.detection, "D")
    return {"ap": fm.action_priority(s, o, d), "rpn": fm.rpn(s, o, d)}


@router.get("/fmeas/precheck")
def precheck(db: DB, _: CurrentUser, document_ids: list[int] = Query(default=[])):
    docs = db.scalars(select(Document).where(Document.id.in_(document_ids))).all()
    return fm.precheck(db, list(docs))


@router.post("/fmeas", status_code=201)
def create(db: DB, user: Editor, body: FmeaIn):
    data = body.model_dump()
    f = fm.create(db, user, data)
    db.commit()
    return _out(db, f.id, user)


@router.get("/fmeas/{fid}")
def get_one(db: DB, user: CurrentUser, fid: int):
    return fm.fmea_out(fm.load(db, fid), user)


@router.put("/fmeas/{fid}")
def update(db: DB, user: Editor, fid: int, body: FmeaUpdate):
    fm.update(db, fm.load(db, fid), user, body.model_dump(exclude_unset=True))
    db.commit()
    return _out(db, fid, user)


@router.delete("/fmeas/{fid}", status_code=204)
def delete(db: DB, user: Editor, fid: int):
    fm.delete(db, fm.load(db, fid), user)
    db.commit()


@router.post("/fmeas/{fid}/confirm")
def confirm(db: DB, user: Editor, fid: int):
    fm.confirm(db, fm.load(db, fid), user)
    db.commit()
    return _out(db, fid, user)


@router.post("/fmeas/{fid}/reopen")
def reopen(db: DB, user: Editor, fid: int):
    fm.reopen(db, fm.load(db, fid), user)
    db.commit()
    return _out(db, fid, user)


@router.post("/fmeas/{fid}/copy", status_code=201)
def copy(db: DB, user: Editor, fid: int, body: CopyIn | None = None):
    new = fm.copy(db, fm.load(db, fid), user, body.document_id if body else None)
    db.commit()
    return _out(db, new.id, user)


@router.put("/fmeas/{fid}/rows/{row_id}/action")
def update_action(db: DB, user: CurrentUser, fid: int, row_id: int, body: ActionIn):
    fm.update_action(db, fm.load(db, fid), row_id, user, body.model_dump(exclude_unset=True))
    db.commit()
    return _out(db, fid, user)


@router.get("/fmeas/{fid}/export.xlsx")
def export_one(db: DB, _: CurrentUser, fid: int):
    f = fm.load(db, fid)
    return Response(fm.export_fmea(f), media_type=XLSX,
                    headers={"Content-Disposition": disposition(f"{f.number}_{f.document.doc_number or ''}_DFMEA.xlsx")})


@router.get("/documents/{doc_id}/fmeas")
def document_fmeas(db: DB, user: CurrentUser, doc_id: int):
    d = db.scalar(select(Document).where(Document.id == doc_id).options(selectinload(Document.versions)))
    if not d:
        raise HTTPException(404, "找不到文件")
    return fm.for_document(db, d, user)

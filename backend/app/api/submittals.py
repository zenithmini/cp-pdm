"""廠商送審（P30）：內部建立、審查與管理，以及免登入的廠商送件頁。"""

import mimetypes
import os
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from app.api.common import disposition
from app.deps import DB, Admin, CurrentUser, Editor
from app.services import login_guard, submittals
from app.services.versioning import Upload
from app.storage import get_storage, spool_upload

router = APIRouter(prefix="/api", tags=["submittals"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
VIEW_LIMIT = (300, 10)
SUBMIT_LIMIT = (20, 60)


def _receive(file: UploadFile, limit: int, label: str) -> Upload:
    filename = (file.filename or "unnamed").replace("\\", "/").rsplit("/", 1)[-1]
    try:
        path, sha, size = spool_upload(file.file, limit)
    except ValueError:
        raise HTTPException(413, f"{label}太大（每個最多 {limit // (1024 * 1024)} MB）")
    ctype = file.content_type or mimetypes.guess_type(filename)[0] or "application/octet-stream"
    return Upload(path=path, sha256=sha, size=size, filename=filename, content_type=ctype)


def _stream(file_obj, filename: str):
    media = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    return StreamingResponse(get_storage().open_stream(file_obj.storage_key), media_type=media,
                             headers={"Content-Disposition": disposition(filename)})


# ---------------------------------------------------------------- 設定


class SettingsIn(BaseModel):
    enabled: bool = True
    review_days: int = 7
    expire_days: int = 180
    auto_email: bool = True


@router.get("/submittals/settings")
def get_settings(db: DB, _: Admin):
    return submittals.get_config(db)


@router.put("/submittals/settings")
def put_settings(db: DB, user: Admin, body: SettingsIn):
    cfg = submittals.save_config(db, body.model_dump(), user)
    db.commit()
    return cfg


# ---------------------------------------------------------------- 內部


class SubmittalIn(BaseModel):
    title: str = Field("", max_length=255)
    recipient_id: int | None = None
    project_id: int | None = None
    reviewer_id: int | None = None
    spec_ref: str = Field("", max_length=255)
    description: str = ""
    due_date: date | None = None
    review_days: int | None = None
    co_reviewer_ids: list[int] = []


def _query(db, user, status, project_id, recipient_id, reviewer_id, mine, overdue, q):
    return submittals.search(db, status=status, project_id=project_id, recipient_id=recipient_id, reviewer_id=reviewer_id,
                             mine=user if mine else None, overdue=overdue, q=q)


@router.get("/submittals")
def search(
    db: DB,
    user: CurrentUser,
    status: str = "",
    project_id: int | None = None,
    recipient_id: int | None = None,
    reviewer_id: int | None = None,
    mine: bool = False,
    overdue: bool = False,
    q: str = "",
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
):
    rows, counts = _query(db, user, status, project_id, recipient_id, reviewer_id, mine, overdue, q)
    now = submittals.today()
    start = (page - 1) * page_size
    return {"items": [submittals.brief(s, now) for s in rows[start:start + page_size]], "total": len(rows), "counts": counts}


@router.get("/submittals/export.xlsx")
def export(
    db: DB,
    user: CurrentUser,
    status: str = "",
    project_id: int | None = None,
    recipient_id: int | None = None,
    reviewer_id: int | None = None,
    mine: bool = False,
    overdue: bool = False,
    q: str = "",
):
    rows, _ = _query(db, user, status, project_id, recipient_id, reviewer_id, mine, overdue, q)
    return Response(submittals.export_excel(rows), media_type=XLSX, headers={"Content-Disposition": disposition("廠商送審登記表.xlsx")})


@router.post("/submittals", status_code=201)
def create(db: DB, user: Editor, body: SubmittalIn):
    s = submittals.create(db, user, body.model_dump())
    db.commit()
    return submittals.out(db, submittals.load(db, s.id), user)


def _detail(db, sid: int, user):
    db.expire_all()
    return submittals.out(db, submittals.load(db, sid), user)


@router.get("/submittals/{sid}")
def detail(db: DB, user: CurrentUser, sid: int):
    return submittals.out(db, submittals.load(db, sid), user)


@router.put("/submittals/{sid}")
def update(db: DB, user: Editor, sid: int, body: SubmittalIn):
    data = body.model_dump(exclude_unset=True)
    data.pop("co_reviewer_ids", None)
    submittals.update(db, submittals.load(db, sid), user, data)
    db.commit()
    return _detail(db, sid, user)


class CancelIn(BaseModel):
    reason: str = ""


@router.post("/submittals/{sid}/cancel")
def cancel(db: DB, user: Editor, sid: int, body: CancelIn):
    submittals.cancel(db, submittals.load(db, sid), user, body.reason)
    db.commit()
    return _detail(db, sid, user)


class ReviewersIn(BaseModel):
    user_ids: list[int] = []


@router.put("/submittals/{sid}/reviewers")
def reviewers(db: DB, user: Editor, sid: int, body: ReviewersIn):
    submittals.set_reviewers(db, submittals.load(db, sid), user, body.user_ids)
    db.commit()
    return _detail(db, sid, user)


class PortalAction(BaseModel):
    action: Literal["create", "send", "extend", "regenerate", "revoke"]


@router.post("/submittals/{sid}/portal")
def portal(db: DB, user: Editor, sid: int, body: PortalAction):
    s = submittals.load(db, sid)
    {
        "create": lambda: submittals.ensure_link(db, s, user),
        "extend": lambda: submittals.ensure_link(db, s, user, extend=True),
        "regenerate": lambda: submittals.regenerate(db, s, user),
        "revoke": lambda: submittals.revoke(db, s, user),
        "send": lambda: submittals.send_link(db, s, user),
    }[body.action]()
    db.commit()
    return _detail(db, sid, user)


def _round(db, rid: int):
    from app.models import SubmittalRound

    r = db.get(SubmittalRound, rid)
    if r is None:
        raise HTTPException(404, "找不到這一次送審")
    return submittals.load(db, r.submittal_id), r


class CommentIn(BaseModel):
    body: str = ""


@router.post("/submittals/rounds/{rid}/comments")
def comment(db: DB, user: CurrentUser, rid: int, body: CommentIn):
    s, r = _round(db, rid)
    submittals.add_comment(db, s, r, user, body.body)
    db.commit()
    return _detail(db, s.id, user)


@router.post("/submittals/rounds/{rid}/decision")
def decision(
    db: DB,
    user: CurrentUser,
    rid: int,
    code: Annotated[str, Form()] = "",
    comment: Annotated[str, Form()] = "",
    file: Annotated[UploadFile | None, File()] = None,
):
    s, r = _round(db, rid)
    upload = _receive(file, submittals.MAX_RESULT_BYTES, "附檔") if file is not None and file.filename else None
    try:
        submittals.decide(db, s, r, user, code, comment, upload)
        db.commit()
    finally:
        if upload is not None:
            upload.path.unlink(missing_ok=True)
    return _detail(db, s.id, user)


@router.get("/submittals/files/{fid}")
def file(db: DB, _: CurrentUser, fid: int):
    from app.models import SubmittalFile

    f = db.get(SubmittalFile, fid)
    if f is None:
        raise HTTPException(404, "找不到檔案")
    return _stream(f.file, f.filename)


@router.get("/submittals/rounds/{rid}/result-file")
def result_file(db: DB, _: CurrentUser, rid: int):
    _, r = _round(db, rid)
    if not r.result_file:
        raise HTTPException(404, "沒有審查附檔")
    return _stream(r.result_file, r.result_filename)


@router.get("/submittals/rounds/{rid}/package.zip")
def package(db: DB, _: CurrentUser, rid: int):
    s, r = _round(db, rid)
    path, name = submittals.round_package(s, r)
    return FileResponse(path, media_type="application/zip", headers={"Content-Disposition": disposition(name)},
                        background=BackgroundTask(os.unlink, path))


# ---------------------------------------------------------------- 廠商（免登入）


def _guard(db, request: Request, kind: str = "submittal_portal", limit: tuple[int, int] = VIEW_LIMIT) -> str:
    ip = login_guard.client_ip(request)
    if login_guard.rate_limited(db, kind, ip, limit=limit[0], minutes=limit[1]):
        db.commit()
        raise HTTPException(429, "操作太頻繁，請稍後再試")
    db.commit()
    return ip


@router.get("/vendor/s/{token}")
def vendor_view(db: DB, token: str, request: Request):
    ip = _guard(db, request)
    s = submittals.resolve(db, token)
    out = submittals.vendor_view(db, s, ip)
    db.commit()
    return out


@router.post("/vendor/s/{token}/submit")
def vendor_submit(
    db: DB,
    token: str,
    request: Request,
    name: Annotated[str, Form()] = "",
    note: Annotated[str, Form()] = "",
    files: Annotated[list[UploadFile] | None, File()] = None,
):
    ip = _guard(db, request, "submittal_submit", SUBMIT_LIMIT)
    s = submittals.resolve(db, token)
    picked = [f for f in (files or []) if f and f.filename]
    if len(picked) > submittals.MAX_FILES:
        raise HTTPException(422, f"每次最多 {submittals.MAX_FILES} 個檔案")
    uploads: list[Upload] = []
    try:
        for f in picked:
            uploads.append(_receive(f, submittals.MAX_FILE_BYTES, "檔案"))
        submittals.vendor_submit(db, s, name, note, uploads, ip)
        db.commit()
    finally:
        for u in uploads:
            u.path.unlink(missing_ok=True)
    db.expire_all()
    return submittals.vendor_view(db, submittals.resolve(db, token), ip)


@router.get("/vendor/s/{token}/files/{fid}")
def vendor_file(db: DB, token: str, fid: int, request: Request):
    ip = _guard(db, request)
    s = submittals.resolve(db, token)
    f = submittals.vendor_file(db, s, fid, ip)
    db.commit()
    return _stream(f.file, f.filename)


@router.get("/vendor/s/{token}/rounds/{rid}/result-file")
def vendor_result_file(db: DB, token: str, rid: int, request: Request):
    ip = _guard(db, request)
    s = submittals.resolve(db, token)
    r = submittals.vendor_result_file(db, s, rid, ip)
    db.commit()
    return _stream(r.result_file, r.result_filename)

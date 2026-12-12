"""廠商入口（P29）：免登入的發圖單頁面（簽收、下載、回覆），以及內部的連結管理。"""

import os
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask

from app.api.common import disposition
from app.deps import DB, Admin, CurrentUser, Editor
from app.services import login_guard, portal, transmittals
from app.services.transmittals import TransmittalError

router = APIRouter(prefix="/api", tags=["portal"])

VIEW_LIMIT = (300, 10)  # 每個 IP 每 10 分鐘
ACT_LIMIT = (20, 60)  # 簽收、回覆：每個 IP 每小時


def _fail(e: TransmittalError):
    raise HTTPException(e.status, e.detail)


def _guard(db, request: Request, kind: str = "portal", limit: tuple[int, int] = VIEW_LIMIT) -> str:
    ip = login_guard.client_ip(request)
    if login_guard.rate_limited(db, kind, ip, limit=limit[0], minutes=limit[1]):
        db.commit()
        raise HTTPException(429, "操作太頻繁，請稍後再試")
    db.commit()  # 次數先記下來：無效的請求也要算
    return ip


def _resolve(db, token: str):
    try:
        return portal.resolve(db, token)
    except TransmittalError as e:
        _fail(e)


# ---------------------------------------------------------------- 設定（管理員）


class SettingsIn(BaseModel):
    enabled: bool = True
    expire_days: int = 90
    auto_email: bool = True


@router.get("/portal/settings")
def get_settings(db: DB, _: Admin):
    return portal.get_config(db)


@router.put("/portal/settings")
def put_settings(db: DB, user: Admin, body: SettingsIn):
    try:
        cfg = portal.save_config(db, body.model_dump(), user)
    except TransmittalError as e:
        db.rollback()
        _fail(e)
    db.commit()
    return cfg


# ---------------------------------------------------------------- 內部：連結管理


class PortalAction(BaseModel):
    action: Literal["create", "send", "extend", "regenerate", "revoke"]


@router.post("/transmittals/{transmittal_id}/portal")
def manage(db: DB, user: Editor, transmittal_id: int, body: PortalAction):
    from app.api.transmittals import _detail

    try:
        t = transmittals.load(db, transmittal_id)
        if body.action == "create":
            portal.ensure_link(db, t, user)
        elif body.action == "extend":
            portal.ensure_link(db, t, user, extend=True)
        elif body.action == "regenerate":
            portal.regenerate(db, t, user)
        elif body.action == "revoke":
            portal.revoke(db, t, user)
        else:
            portal.send_link(db, t, user)
    except TransmittalError as e:
        db.rollback()
        _fail(e)
    db.commit()
    return _detail(db, transmittal_id)


@router.get("/transmittals/{transmittal_id}/portal/activity")
def activity(db: DB, _: CurrentUser, transmittal_id: int):
    try:
        t = transmittals.load(db, transmittal_id)
    except TransmittalError as e:
        _fail(e)
    return portal.activity(db, t)


# ---------------------------------------------------------------- 廠商端（免登入）


@router.get("/portal/{token}")
def view(db: DB, token: str, request: Request):
    ip = _guard(db, request)
    t = _resolve(db, token)
    out = portal.view(db, t, ip)
    db.commit()
    return out


@router.get("/portal/{token}/cover.pdf")
def cover(db: DB, token: str, request: Request):
    ip = _guard(db, request)
    t = _resolve(db, token)
    try:
        data, name = portal.cover(db, t, ip)
    except TransmittalError as e:
        _fail(e)
    return Response(data, media_type="application/pdf", headers={"Content-Disposition": disposition(name, inline=True)})


@router.get("/portal/{token}/items/{item_id}/files/{n}")
def item_file(db: DB, token: str, item_id: int, n: int, request: Request):
    from app.storage import get_storage

    ip = _guard(db, request)
    t = _resolve(db, token)
    try:
        name, data, key = portal.item_file(db, t, item_id, n, ip)
    except TransmittalError as e:
        _fail(e)
    db.commit()
    headers = {"Content-Disposition": disposition(name)}
    media = "application/pdf" if name.lower().endswith(".pdf") else "application/octet-stream"
    if data is not None:
        return Response(data, media_type=media, headers=headers)
    return StreamingResponse(get_storage().open_stream(key), media_type=media, headers=headers)


@router.get("/portal/{token}/package.zip")
def package(db: DB, token: str, request: Request):
    ip = _guard(db, request)
    t = _resolve(db, token)
    try:
        path, name = portal.package(db, t, ip)
    except TransmittalError as e:
        _fail(e)
    db.commit()
    return FileResponse(
        path, media_type="application/zip", headers={"Content-Disposition": disposition(name)}, background=BackgroundTask(os.unlink, path)
    )


@router.get("/portal/{token}/reply-file")
def reply_file(db: DB, token: str, request: Request):
    from app.storage import get_storage

    _guard(db, request)
    t = _resolve(db, token)
    if not t.reply_file:
        raise HTTPException(404, "沒有回覆附檔")
    data = get_storage().read_bytes(t.reply_file.storage_key)
    return Response(data, media_type="application/octet-stream", headers={"Content-Disposition": disposition(t.reply_filename or "reply")})


class AckIn(BaseModel):
    name: str = ""


@router.post("/portal/{token}/acknowledge")
def acknowledge(db: DB, token: str, body: AckIn, request: Request):
    ip = _guard(db, request, "portal_act", ACT_LIMIT)
    t = _resolve(db, token)
    try:
        portal.acknowledge(db, t, body.name, ip)
    except TransmittalError as e:
        db.rollback()
        _fail(e)
    db.commit()
    db.expire_all()
    return portal.view(db, _resolve(db, token), ip)


@router.post("/portal/{token}/reply")
def reply(
    db: DB,
    token: str,
    request: Request,
    name: Annotated[str, Form()] = "",
    code: Annotated[str, Form()] = "",
    note: Annotated[str, Form()] = "",
    file: Annotated[UploadFile | None, File()] = None,
):
    import mimetypes

    from app.services.versioning import Upload
    from app.storage import spool_upload

    ip = _guard(db, request, "portal_act", ACT_LIMIT)
    t = _resolve(db, token)
    upload = None
    if file is not None and file.filename:
        filename = file.filename.replace("\\", "/").rsplit("/", 1)[-1]
        try:
            path, sha, size = spool_upload(file.file, portal.MAX_REPLY_BYTES)
        except ValueError:
            raise HTTPException(413, "附檔太大（最多 50 MB）")
        ctype = file.content_type or mimetypes.guess_type(filename)[0] or "application/octet-stream"
        upload = Upload(path=path, sha256=sha, size=size, filename=filename, content_type=ctype)
    try:
        portal.reply(db, t, name, code, note, upload, ip)
    except TransmittalError as e:
        db.rollback()
        _fail(e)
    finally:
        if upload is not None:
            upload.path.unlink(missing_ok=True)
    db.commit()
    db.expire_all()
    return portal.view(db, _resolve(db, token), ip)

"""量具與治具管理（P79）。"""

import json
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, File, Form, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.api.common import disposition
from app.deps import DB, Admin, CurrentUser
from app.models import GaugeEvent
from app.services import gauges as gs
from app.services.versioning import VersioningError

router = APIRouter(tags=["gauges"])
P = "/api/gauges"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class SettingsIn(BaseModel):
    expired_action: str = "block"
    due_soon_days: int = 14
    group_id: int | None = None
    borrow_days: int = 7


class StatusIn(BaseModel):
    status: str
    note: str = ""


def _fresh(db, gid: int, user):
    db.commit()
    db.expire_all()
    return gs.detail(db, gs.load(db, gid), user)


def _event(db, eid: int) -> GaugeEvent:
    e = db.get(GaugeEvent, eid)
    if not e:
        raise VersioningError(404, "找不到這筆紀錄")
    return e


@router.get(P + "/settings")
def get_settings(db: DB, user: CurrentUser):
    return gs.settings_out(db)


@router.put(P + "/settings")
def put_settings(db: DB, user: Admin, body: SettingsIn):
    gs.save_config(db, body.model_dump(), user)
    db.commit()
    return gs.settings_out(db)


@router.get(P + "/meta")
def meta(db: DB, user: CurrentUser):
    return {"kinds": gs.KINDS, "status": gs.STATUS, "cal_types": gs.CAL_TYPES, "results": gs.RESULTS, "events": gs.EVENTS,
            "validity": gs.VALIDITY, "settings": gs.get_config(db), "can_edit": gs._is_editor(user)}


@router.get(P)
def list_gauges(db: DB, user: CurrentUser, kind: str | None = None, status: str | None = None, due: str | None = None,
                borrowed: bool = False, owner_id: int | None = None, q: str = "", mine: bool = False, standard: bool = False,
                document_id: int | None = None):
    rows = gs.search(db, kind=kind or None, status=status or None, due=due or None, borrowed=borrowed, owner_id=owner_id,
                     q=q, standard=standard, document_id=document_id)
    if mine:
        rows = [r for r in rows if r["borrowed_by"] and r["borrowed_by"]["id"] == user.id]
    return rows


@router.get(P + "/calendar")
def calendar(db: DB, user: CurrentUser, month: str):
    return gs.calendar(db, month)


@router.get(P + "/export.xlsx")
def export(db: DB, user: CurrentUser):
    name = quote(f"量具治具清冊_{gs.today().isoformat()}.xlsx")
    return Response(gs.export_excel(db), media_type=XLSX, headers={"Content-Disposition": f"attachment; filename*=UTF-8''{name}"})


@router.post(P + "/import")
async def import_xlsx(db: DB, user: CurrentUser, file: Annotated[UploadFile, File()], apply: Annotated[bool, Form()] = False):
    data = await file.read()
    r = gs.import_excel(db, user, data, apply=apply)
    if apply:
        db.commit()
    else:
        db.rollback()
    return r


@router.get(P + "/labels.pdf")
def labels(db: DB, user: CurrentUser, ids: str = ""):
    try:
        id_list = [int(x) for x in ids.split(",") if x.strip()][:500]
    except ValueError:
        raise VersioningError(422, "量具編號不正確")
    return Response(gs.labels_pdf(db, id_list), media_type="application/pdf",
                    headers={"Content-Disposition": disposition(f"量具標籤_{gs.today().isoformat()}.pdf", True)})


@router.post(P)
def create(db: DB, user: CurrentUser, body: dict):
    g = gs.create(db, user, body)
    return _fresh(db, g.id, user)


@router.get(P + "/{gid}")
def get_one(db: DB, user: CurrentUser, gid: int):
    return gs.detail(db, gs.load(db, gid), user)


@router.patch(P + "/{gid}")
def update(db: DB, user: CurrentUser, gid: int, body: dict):
    gs.update(db, user, gs.load(db, gid), body)
    return _fresh(db, gid, user)


@router.post(P + "/{gid}/status")
def set_status(db: DB, user: CurrentUser, gid: int, body: StatusIn):
    gs.set_status(db, user, gs.load(db, gid), body.status, body.note)
    return _fresh(db, gid, user)


@router.post(P + "/{gid}/send")
def send_out(db: DB, user: CurrentUser, gid: int, body: dict):
    gs.send_out(db, user, gs.load(db, gid), body)
    return _fresh(db, gid, user)


@router.post(P + "/{gid}/calibrations")
def calibrate(db: DB, user: CurrentUser, gid: int, body: dict):
    gs.calibrate(db, user, gs.load(db, gid), body)
    return _fresh(db, gid, user)


@router.post(P + "/{gid}/events/{eid}/cert")
async def upload_cert(db: DB, user: CurrentUser, gid: int, eid: int, file: Annotated[UploadFile, File()]):
    data = await file.read()
    gs.add_cert(db, user, gs.load(db, gid), eid, data, file.filename or "cert.pdf", file.content_type or "application/pdf")
    return _fresh(db, gid, user)


@router.get(P + "/events/{eid}/cert")
def get_cert(db: DB, user: CurrentUser, eid: int, inline: bool = True):
    from app.storage import get_storage

    e = _event(db, eid)
    if not e.cert_key:
        raise VersioningError(404, "沒有證書")
    ctype = "application/pdf" if e.cert_name.lower().endswith(".pdf") else "application/octet-stream"
    return StreamingResponse(get_storage().open_stream(e.cert_key), media_type=ctype,
                             headers={"Content-Disposition": disposition(e.cert_name or "cert.pdf", inline)})


@router.get(P + "/events/{eid}/photo")
def get_photo(db: DB, user: CurrentUser, eid: int):
    from app.storage import get_storage

    e = _event(db, eid)
    if not e.photo_key:
        raise VersioningError(404, "沒有照片")
    return StreamingResponse(get_storage().open_stream(e.photo_key), media_type="image/jpeg")


@router.post(P + "/{gid}/checks")
async def record_check(db: DB, user: CurrentUser, gid: int, data: Annotated[str, Form()] = "{}",
                       photo: Annotated[UploadFile | None, File()] = None):
    try:
        body = json.loads(data or "{}")
    except ValueError:
        raise VersioningError(422, "資料格式不正確")
    raw = await photo.read() if photo else None
    gs.record_check(db, user, gs.load(db, gid), body if isinstance(body, dict) else {}, raw or None)
    return _fresh(db, gid, user)


@router.post(P + "/{gid}/review")
def confirm_review(db: DB, user: CurrentUser, gid: int, body: dict):
    gs.confirm_review(db, user, gs.load(db, gid), body)
    return _fresh(db, gid, user)


@router.post(P + "/{gid}/borrow")
def borrow(db: DB, user: CurrentUser, gid: int, body: dict):
    gs.borrow(db, user, gs.load(db, gid), body)
    return _fresh(db, gid, user)


@router.post(P + "/{gid}/return")
def give_back(db: DB, user: CurrentUser, gid: int, body: dict | None = None):
    gs.give_back(db, user, gs.load(db, gid), body or {})
    return _fresh(db, gid, user)


@router.get(P + "/{gid}/affected")
def affected(db: DB, user: CurrentUser, gid: int):
    return gs.affected(db, gs.load(db, gid))

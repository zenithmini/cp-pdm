"""現場回報（P26）。"""

from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel

from app.deps import DB, Admin, CurrentUser, Editor, OptionalUser
from app.models import DocumentVersion, FieldReport
from app.services import approval_stamp, field_reports, login_guard, qr

router = APIRouter(tags=["field-reports"])


@router.post("/api/qr/{token}/reports", status_code=201)
async def create_report(
    db: DB,
    user: OptionalUser,
    token: str,
    request: Request,
    category: Annotated[str, Form()] = "other",
    description: Annotated[str, Form()] = "",
    name: Annotated[str, Form()] = "",
    company: Annotated[str, Form()] = "",
    contact: Annotated[str, Form()] = "",
    machine_serial: Annotated[str, Form()] = "",
    photos: Annotated[list[UploadFile] | None, File()] = None,
):
    ip = login_guard.client_ip(request)
    cfg = field_reports.get_config(db)
    if not cfg["enabled"]:
        raise HTTPException(403, "系統目前不接受現場回報")
    if user is None and (not cfg["public"] or not approval_stamp.get_config(db)["qr_public"]):
        raise HTTPException(401, "請先登入再回報")
    if login_guard.rate_limited(db, "field_report", ip, limit=10, minutes=60):
        db.commit()
        raise HTTPException(429, "回報太頻繁，請稍後再試")
    db.commit()  # 次數先記下來：格式錯誤的送出也要算，避免灌爆
    vid = qr.parse(token)
    v = db.get(DocumentVersion, vid) if vid else None
    if not v:
        db.commit()
        raise HTTPException(404, "這個 QR 碼無效")
    files = [p for p in (photos or []) if p and p.filename]
    if len(files) > field_reports.MAX_PHOTOS:
        db.commit()
        raise HTTPException(422, f"照片最多 {field_reports.MAX_PHOTOS} 張")
    datas = []
    for f in files:
        data = await f.read(field_reports.MAX_PHOTO_BYTES + 1)
        if len(data) > field_reports.MAX_PHOTO_BYTES:
            db.commit()
            raise HTTPException(422, "照片太大（每張最多 15 MB）")
        datas.append(data)
    r = field_reports.create(
        db, v, category=category, description=description, name=name, company=company, contact=contact, photos=datas, user=user, ip=ip,
        machine_serial=machine_serial,
    )
    db.commit()
    return {"number": r.number, "track_token": r.track_token, "track_url": f"/q/r/{r.track_token}"}


@router.get("/api/field-reports/track/{track_token}")
def track(db: DB, track_token: str, request: Request):
    ip = login_guard.client_ip(request)
    if login_guard.rate_limited(db, "fr_track", ip, limit=120, minutes=10):
        db.commit()
        raise HTTPException(429, "查詢太頻繁，請稍後再試")
    out = field_reports.track(db, track_token)
    db.commit()
    if not out:
        raise HTTPException(404, "找不到這筆回報")
    return out


class SettingsIn(BaseModel):
    enabled: bool = True
    public: bool = True
    group_id: int | None = None


@router.get("/api/field-reports/settings")
def get_settings(db: DB, user: Admin):
    return field_reports.get_config(db)


@router.put("/api/field-reports/settings")
def put_settings(db: DB, user: Admin, body: SettingsIn):
    cfg = field_reports.save_config(db, body.model_dump(), user)
    db.commit()
    return cfg


@router.get("/api/field-reports")
def search(
    db: DB,
    user: CurrentUser,
    status: str | None = None,
    document_id: int | None = None,
    mine: bool = False,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
):
    return field_reports.search(db, user, status=status, document_id=document_id, mine=mine, page=page, page_size=page_size)


def _get(db, report_id: int) -> FieldReport:
    r = db.get(FieldReport, report_id)
    if not r:
        raise HTTPException(404, "找不到這筆回報")
    return r


@router.get("/api/field-reports/{report_id}")
def detail(db: DB, user: CurrentUser, report_id: int):
    return field_reports.out(_get(db, report_id), detail=True)


@router.get("/api/field-reports/{report_id}/photos/{n}")
def photo(db: DB, user: CurrentUser, report_id: int, n: int):
    from app.storage import get_storage

    r = _get(db, report_id)
    if n < 1 or n > len(r.photos):
        raise HTTPException(404, "找不到這張照片")
    p = r.photos[n - 1]
    data = get_storage().read_bytes(p.storage_key)
    return Response(data, media_type=p.content_type, headers={"Cache-Control": "private, max-age=3600"})


class ReplyIn(BaseModel):
    body: str
    public: bool = True


class ResolveIn(BaseModel):
    resolution: str


def _act(db, fn, *args):
    res = fn(db, *args)
    db.commit()
    return res


@router.post("/api/field-reports/{report_id}/acknowledge")
def acknowledge(db: DB, user: Editor, report_id: int):
    r = _act(db, field_reports.acknowledge, _get(db, report_id), user)
    return field_reports.out(r, detail=True)


@router.post("/api/field-reports/{report_id}/reply")
def reply(db: DB, user: Editor, report_id: int, body: ReplyIn):
    r = _get(db, report_id)
    _act(db, field_reports.reply, r, user, body.body, body.public)
    return field_reports.out(r, detail=True)


@router.post("/api/field-reports/{report_id}/resolve")
def resolve(db: DB, user: Editor, report_id: int, body: ResolveIn):
    r = _act(db, field_reports.resolve, _get(db, report_id), user, body.resolution)
    return field_reports.out(r, detail=True)


@router.post("/api/field-reports/{report_id}/reopen")
def reopen(db: DB, user: Editor, report_id: int):
    r = _act(db, field_reports.reopen, _get(db, report_id), user)
    return field_reports.out(r, detail=True)


@router.post("/api/field-reports/{report_id}/convert")
def convert(db: DB, user: Editor, report_id: int):
    r = _get(db, report_id)
    ecr = _act(db, field_reports.convert_to_ecr, r, user)
    return {"ecr_id": ecr.id, "ecr_number": ecr.number, "report": field_reports.out(r, detail=True)}


class MachineIn(BaseModel):
    machine_id: int | None = None


@router.put("/api/field-reports/{report_id}/machine")
def set_machine(db: DB, user: Editor, report_id: int, body: MachineIn):
    from app.services import machines

    r = _get(db, report_id)
    _act(db, machines.set_field_report_machine, r, user, body.machine_id)
    db.refresh(r)
    return field_reports.out(r, detail=True)

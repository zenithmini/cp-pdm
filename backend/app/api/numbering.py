"""P21：圖號申請與預約。"""

from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.deps import DB, Admin, CurrentUser, Editor
from app.models import DocType, NumberReservation, NumberRule, User
from app.services import numbering, versioning
from app.services.versioning import VersioningError

router = APIRouter(tags=["numbering"])


class RuleIn(BaseModel):
    name: str = Field(max_length=100)
    description: str = ""
    doc_types: list[str] = []
    segments: list[dict]
    is_active: bool = True
    sort: int = 0


class PreviewIn(BaseModel):
    values: list[str | None] = []
    project_id: int | None = None
    count: int = 1


class ReserveIn(BaseModel):
    rule_id: int
    values: list[str | None] = []
    project_id: int | None = None
    count: int = 1
    title: str = Field(default="", max_length=255)
    doc_type: DocType | None = None
    deliverable_id: int | None = None
    note: str = Field(default="", max_length=1000)


class NoteIn(BaseModel):
    note: str = Field(default="", max_length=1000)


class ExtendIn(BaseModel):
    days: int | None = None


class ReassignIn(BaseModel):
    user_id: int
    note: str = Field(default="", max_length=1000)


class SettingsIn(BaseModel):
    require_reservation: bool | None = None
    reserve_days: int | None = None
    remind_days_before: int | None = None


def _rule(db, rule_id: int) -> NumberRule:
    r = db.get(NumberRule, rule_id)
    if not r:
        raise HTTPException(404, "找不到編碼規則")
    return r


def _res(db, res_id: int) -> NumberReservation:
    r = db.get(NumberReservation, res_id)
    if not r:
        raise HTTPException(404, "找不到號碼")
    return r


@router.get("/api/number-rules")
def list_rules(db: DB, user: CurrentUser, active: bool = False):
    stmt = select(NumberRule).order_by(NumberRule.sort, NumberRule.id)
    if active:
        stmt = stmt.where(NumberRule.is_active.is_(True))
    return [numbering.rule_out(db, r) for r in db.scalars(stmt).all()]


@router.post("/api/number-rules", status_code=201)
def create_rule(db: DB, user: Admin, body: RuleIn):
    r = numbering.save_rule(db, user, None, body.model_dump())
    db.commit()
    return numbering.rule_out(db, r)


@router.post("/api/number-rules/campower")
def load_campower(db: DB, user: Admin):
    """載入康普編碼規則（已有同名規則就跳過）。"""
    out = numbering.load_campower(db, user)
    db.commit()
    return out


@router.put("/api/number-rules/{rule_id}")
def update_rule(db: DB, user: Admin, rule_id: int, body: RuleIn):
    r = numbering.save_rule(db, user, _rule(db, rule_id), body.model_dump())
    db.commit()
    return numbering.rule_out(db, r)


@router.post("/api/number-rules/{rule_id}/preview")
def preview(db: DB, user: CurrentUser, rule_id: int, body: PreviewIn):
    return numbering.preview(db, _rule(db, rule_id), body.values, body.project_id, body.count)


@router.post("/api/numbers/reserve", status_code=201)
def reserve(db: DB, user: Editor, body: ReserveIn):
    rows = numbering.reserve(db, user, _rule(db, body.rule_id), body.model_dump())
    db.commit()
    db.expire_all()
    return [numbering.out(db.get(NumberReservation, r.id), user) for r in rows]


@router.get("/api/numbers")
def list_numbers(
    db: DB,
    user: CurrentUser,
    status: str | None = None,
    mine: bool = False,
    expired: bool = False,
    rule_id: int | None = None,
    q: str | None = None,
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
):
    if status and status not in numbering.STATUS_LABEL:
        raise HTTPException(422, "不支援的狀態")
    stmt = numbering.query(db, user, status, mine, rule_id, q, expired)
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    rows = db.scalars(stmt.offset(offset).limit(limit)).all()
    cfg = numbering.get_config(db)
    return {"total": total, "items": [numbering.out(r, user, cfg=cfg) for r in rows]}


@router.get("/api/numbers/export.xlsx")
def export(db: DB, user: CurrentUser, status: str | None = None, mine: bool = False, expired: bool = False,
           rule_id: int | None = None, q: str | None = None):
    rows = db.scalars(numbering.query(db, user, status, mine, rule_id, q, expired)).all()
    data = numbering.export_excel(db, user, list(rows))
    return Response(
        data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote('圖號清單.xlsx')}"},
    )


@router.get("/api/numbers/mine-available")
def mine_available(db: DB, user: Editor, doc_type: DocType | None = None):
    rows = numbering.mine_available(db, user, doc_type)
    start = versioning.revision_start()
    in_number = [t.value for t in DocType if versioning.revision_in_number(t)]
    cfg = numbering.get_config(db)
    return {
        "revision_start": start,
        "revision_types": in_number,
        "items": [numbering.out(r, user, cfg=cfg) for r in rows],
    }


@router.get("/api/numbers/check")
def check(db: DB, user: CurrentUser, number: str, doc_type: DocType):
    number = number.strip()
    if not number:
        return {"status": "empty", "ok": True, "message": ""}
    try:
        base, _ = versioning.split_number(number, doc_type)
    except VersioningError as e:
        return {"status": "invalid", "ok": False, "message": e.message}
    from app.models import Document

    if db.scalar(select(Document.id).where(Document.doc_number == base, Document.doc_type == doc_type)):
        return {"status": "exists", "ok": False, "message": f"{base} 已經有同類型的文件"}
    return {**numbering.check(db, user, base, doc_type), "base": base}


@router.get("/api/numbers/filename-check")
def filename_check(user: CurrentUser, filename: str, number: str, doc_type: DocType):
    """上傳前比對檔名與文件的圖號、版次；只提醒，不擋上傳。"""
    return {"message": numbering.filename_warning(filename, number.strip(), doc_type)}


@router.post("/api/numbers/{res_id}/void")
def void(db: DB, user: CurrentUser, res_id: int, body: NoteIn | None = None):
    r = _res(db, res_id)
    numbering.void(db, r, user, body.note if body else "")
    db.commit()
    return numbering.out(r, user)


@router.post("/api/numbers/{res_id}/extend")
def extend(db: DB, user: CurrentUser, res_id: int, body: ExtendIn | None = None):
    r = _res(db, res_id)
    numbering.extend(db, r, user, body.days if body else None)
    db.commit()
    return numbering.out(r, user)


@router.post("/api/numbers/{res_id}/reassign")
def reassign(db: DB, user: Admin, res_id: int, body: ReassignIn):
    r = _res(db, res_id)
    to = db.get(User, body.user_id)
    if not to:
        raise HTTPException(404, "找不到使用者")
    numbering.reassign(db, r, user, to, body.note)
    db.commit()
    return numbering.out(r, user)


@router.post("/api/numbers/{res_id}/release")
def release(db: DB, user: Admin, res_id: int, body: NoteIn | None = None):
    r = _res(db, res_id)
    numbering.release(db, r, user, body.note if body else "")
    db.commit()
    return numbering.out(r, user)


@router.get("/api/numbering/settings")
def get_settings(db: DB, user: CurrentUser):
    return numbering.get_config(db)


@router.put("/api/numbering/settings")
def put_settings(db: DB, user: Admin, body: SettingsIn):
    cfg = numbering.save_config(db, user, body.model_dump(exclude_none=True))
    db.commit()
    return cfg

"""工作行事曆、請假、加班規劃與週報（P106）。本人的資料「可看」就能填，服務層檢查當事人與主管。"""

from datetime import date
from typing import Literal

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.common import disposition
from app.deps import DB, CurrentUser
from app.models import CalendarDay, LeaveDay, Role, User
from app.services import overtime as ot
from app.services import weekly_reports as wr
from app.services import workcal
from app.services.work_error import TaskError

router = APIRouter(prefix="/api", tags=["work-calendar"])
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _run(db, fn, *args, **kw):
    try:
        x = fn(*args, **kw)
    except TaskError as e:
        db.rollback()
        raise HTTPException(e.status, e.detail)
    return x


# ---------------------------------------------------------------- 行事曆與請假


class DayIn(BaseModel):
    day: date
    off: bool
    name: str = Field("", max_length=100)


class LeaveIn(BaseModel):
    user_id: int | None = None
    start: date
    end: date
    part: Literal["full", "am", "pm"] = "full"


@router.get("/work-calendar")
def calendar(db: DB, user: CurrentUser, month: str):
    a, b = _run(db, ot.month_range, month)
    boss = ot.is_manager(user)
    stmt = select(LeaveDay).join(User, LeaveDay.user_id == User.id).where(LeaveDay.day >= a, LeaveDay.day < b)
    if not boss:
        stmt = stmt.where(LeaveDay.user_id == user.id)
    return {
        "days": [{"day": x.day, "kind": x.kind, "name": x.name}
                 for x in db.scalars(select(CalendarDay).where(CalendarDay.day >= a, CalendarDay.day < b).order_by(CalendarDay.day)).all()],
        "leave": [{"id": x.id, "day": x.day, "part": x.part, "user": {"id": x.user.id, "display_name": x.user.display_name}}
                  for x in db.scalars(stmt.order_by(LeaveDay.day, User.display_name)).all()],
        "years": workcal.imported_years(db),
        "is_manager": boss,
        "can_edit_calendar": user.role == Role.admin,
    }


@router.put("/work-calendar/days")
def set_day(db: DB, user: CurrentUser, body: DayIn):
    _run(db, workcal.set_day, db, user, body.day, body.off, body.name)
    db.commit()
    return {"ok": True}


@router.post("/work-calendar/import")
def import_calendar(db: DB, user: CurrentUser, save: bool = False, file: UploadFile = File(...)):
    data = _run(db, workcal.import_csv, db, user, file.file.read(2_000_000), save)
    db.commit()
    return data


@router.post("/leave", status_code=201)
def add_leave(db: DB, user: CurrentUser, body: LeaveIn):
    target = db.get(User, body.user_id) if body.user_id else user
    if target is None or not target.is_active:
        raise HTTPException(404, "找不到同仁")
    n = _run(db, workcal.add_leave, db, user, target, body.start, body.end, body.part, ot.can_decide(user))
    db.commit()
    return {"days": n}


@router.delete("/leave/{lid}", status_code=204)
def remove_leave(db: DB, user: CurrentUser, lid: int):
    _run(db, workcal.remove_leave, db, user, lid, ot.can_decide(user))
    db.commit()


@router.get("/leave/check")
def check_leave(db: DB, user: CurrentUser, user_id: int, start: date, end: date):
    """派工時問：這段期間有沒有請假。日期只給本人與主管。"""
    boss = ot.is_manager(user)
    if not (boss or user_id == user.id or user.leads_projects):
        raise HTTPException(403, "只有可以派工的人能查詢")
    rows = workcal.leave_in(db, user_id, start, end) if start <= end else []
    show = boss or user_id == user.id
    return {"on_leave": bool(rows), "days": [{"day": x.day, "part": x.part} for x in rows] if show else [],
            "due_off": not workcal.load(db).is_workday(end)}


# ---------------------------------------------------------------- 加班


class OvertimeIn(BaseModel):
    user_id: int | None = None
    date: date
    start: str
    end: str
    break_minutes: int = Field(0, ge=0, le=480)
    project_id: int | None = None
    task_id: int | None = None
    content: str = Field(max_length=2000)


class DecideIn(BaseModel):
    action: Literal["approve", "reject", "cancel"]
    reason: str = Field("", max_length=500)


@router.get("/overtime")
def list_overtime(db: DB, user: CurrentUser, month: str, user_id: int | None = None):
    rows = _run(db, ot.in_month, db, user, month, user_id)
    return {"items": [ot.out(o, user) for o in rows], "pending": [ot.out(o, user) for o in ot.all_pending(db, user, user_id)], "totals": ot.totals(rows), "is_manager": ot.is_manager(user),
            "can_decide": ot.can_decide(user)}


@router.post("/overtime", status_code=201)
def create_overtime(db: DB, user: CurrentUser, body: OvertimeIn):
    o = _run(db, ot.save, db, user, body.model_dump())
    db.commit()
    return ot.out(o, user)


@router.put("/overtime/{oid}")
def update_overtime(db: DB, user: CurrentUser, oid: int, body: OvertimeIn):
    o = _run(db, ot.get, db, user, oid)
    _run(db, ot.save, db, user, body.model_dump(), o)
    db.commit()
    db.refresh(o)
    return ot.out(o, user)


@router.post("/overtime/{oid}/decide")
def decide_overtime(db: DB, user: CurrentUser, oid: int, body: DecideIn):
    o = _run(db, ot.get, db, user, oid)
    _run(db, ot.decide, db, user, o, body.action, body.reason)
    db.commit()
    db.refresh(o)
    return ot.out(o, user)


@router.get("/overtime/export")
def export_overtime(db: DB, user: CurrentUser, month: str, format: Literal["xlsx", "pdf"] = "xlsx", user_id: int | None = None):
    rows = _run(db, ot.in_month, db, user, month, user_id)
    if format == "xlsx":
        return Response(ot.export_xlsx(rows, month), media_type=XLSX, headers={"Content-Disposition": disposition(f"加班規劃_{month}.xlsx")})
    only = user_id if ot.is_manager(user) else user.id
    who = (db.get(User, only) or user).display_name if only else "全部門"
    return Response(ot.export_pdf(rows, month, who), media_type="application/pdf",
                    headers={"Content-Disposition": disposition(f"加班規劃_{month}.pdf", inline=True)})


# ---------------------------------------------------------------- 週報


class ConfigIn(BaseModel):
    enabled: bool
    weekday: int = Field(ge=0, le=6)
    time: str


class NoteIn(BaseModel):
    text: str = Field(max_length=10000)
    manager: bool = False


class FinalizeIn(BaseModel):
    with_personal: bool = False


@router.get("/weekly-reports")
def list_reports(db: DB, user: CurrentUser):
    return {"items": [wr.brief(r, user) for r in wr.visible(db, user)], "is_manager": ot.is_manager(user), "can_manage": ot.can_decide(user),
            "config": wr.get_config(db)}


@router.put("/weekly-reports/config")
def save_report_config(db: DB, user: CurrentUser, body: ConfigIn):
    cfg = _run(db, wr.save_config, db, user, body.model_dump())
    db.commit()
    return cfg


@router.post("/weekly-reports/generate", status_code=201)
def generate_reports(db: DB, user: CurrentUser):
    made = _run(db, wr.generate_now, db, user)
    db.commit()
    return {"created": len(made), "id": made[0].id}


@router.get("/weekly-reports/{rid}")
def get_report(db: DB, user: CurrentUser, rid: int):
    return wr.out(_run(db, wr.get, db, user, rid), user)


@router.put("/weekly-reports/{rid}/note")
def set_report_note(db: DB, user: CurrentUser, rid: int, body: NoteIn):
    r = _run(db, wr.get, db, user, rid)
    _run(db, wr.set_note, db, user, r, body.text, body.manager)
    db.commit()
    return wr.out(r, user)


@router.post("/weekly-reports/{rid}/regenerate")
def regenerate_report(db: DB, user: CurrentUser, rid: int):
    r = _run(db, wr.get, db, user, rid)
    _run(db, wr.regenerate, db, user, r)
    db.commit()
    return wr.out(r, user)


@router.post("/weekly-reports/{rid}/finalize")
def finalize_report(db: DB, user: CurrentUser, rid: int, body: FinalizeIn):
    r = _run(db, wr.get, db, user, rid)
    n = _run(db, wr.finalize, db, user, r, body.with_personal)
    db.commit()
    db.refresh(r)
    return {**wr.out(r, user), "finalized": n}


@router.delete("/weekly-reports/{rid}", status_code=204)
def delete_report(db: DB, user: CurrentUser, rid: int):
    _run(db, wr.delete, db, user, _run(db, wr.get, db, user, rid))
    db.commit()


@router.get("/weekly-reports/{rid}/export")
def export_report(db: DB, user: CurrentUser, rid: int, format: Literal["docx", "pdf"] = "pdf"):
    r = _run(db, wr.get, db, user, rid)
    body, mime = (wr.to_docx(r, user), DOCX) if format == "docx" else (wr.to_pdf(r, user), "application/pdf")
    return Response(body, media_type=mime, headers={"Content-Disposition": disposition(wr.filename(r, format), inline=format == "pdf")})

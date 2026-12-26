"""設計工時與專案成本（P43）。"""

from datetime import date

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.common import disposition
from app.deps import DB, Admin, CurrentUser
from app.models import ChangeNotice, Document, Project, Role, User
from app.services import timesheets as ts

router = APIRouter(prefix="/api", tags=["timesheets"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
Num = float | str | None


class EntryIn(BaseModel):
    work_date: date
    project_id: int | None = None
    activity: str = Field("", max_length=32)
    hours: Num = None
    document_id: int | None = None
    deliverable_id: int | None = None
    change_notice_id: int | None = None
    task_id: int | None = None
    note: str = ""
    user_id: int | None = None


class EntryUpdate(BaseModel):
    work_date: date | None = None
    project_id: int | None = None
    activity: str | None = Field(None, max_length=32)
    hours: Num = None
    document_id: int | None = None
    deliverable_id: int | None = None
    change_notice_id: int | None = None
    task_id: int | None = None
    note: str | None = None


class SettingsIn(BaseModel):
    activities: list[str]
    daily_max: Num = 12.0
    lock_days: Num = 14.0
    default_rate: Num = None
    remind_below: Num = 0.0


class MilestoneBudget(BaseModel):
    id: int
    budget_hours: Num = None


class BudgetIn(BaseModel):
    budget_hours: Num = None
    milestones: list[MilestoneBudget] = []


class RateIn(BaseModel):
    hourly_rate: Num = None


def _project(db, pid: int) -> Project:
    p = db.get(Project, pid)
    if not p:
        raise HTTPException(404, "找不到專案")
    return p


def _range(start: date | None, end: date | None) -> tuple[date, date]:
    end = end or ts.today()
    start = start or end.replace(day=1)
    if start > end:
        raise HTTPException(422, "起日不能晚於迄日")
    if (end - start).days > 366 * 3:
        raise HTTPException(422, "期間最長 3 年")
    return start, end


def _entry(db, user, eid):
    db.expire_all()
    return ts.entry_out(ts.load(db, eid), user, ts.get_config(db))


@router.get("/timesheets/settings")
def get_settings(db: DB, _: CurrentUser):
    return ts.get_config(db)


@router.put("/timesheets/settings")
def put_settings(db: DB, user: Admin, body: SettingsIn):
    cfg = ts.save_config(db, body.model_dump(), user)
    db.commit()
    return cfg


@router.get("/timesheets/week")
def week(db: DB, user: CurrentUser, start: date | None = None, user_id: int | None = None):
    uid = user_id or user.id
    if uid != user.id:
        if user.role != Role.admin:
            raise HTTPException(403, "只有管理員能看別人的工時")
        if not db.get(User, uid):
            raise HTTPException(404, "找不到人員")
    return ts.week(db, user, uid, start)


@router.get("/timesheets")
def list_entries(db: DB, user: CurrentUser, start: date | None = None, end: date | None = None, project_id: int | None = None,
                 user_id: int | None = None, activity: str = "", document_id: int | None = None):
    s, e = _range(start, end)
    rows = ts.query(db, start=s, end=e, project_id=project_id, user_id=user_id, activity=activity, document_id=document_id)
    cfg = ts.get_config(db)
    return {"items": [ts.entry_out(x, user, cfg) for x in rows[:2000]], "total_hours": ts._h(sum(x.hours for x in rows)),
            "count": len(rows)}


@router.get("/timesheets/export.xlsx")
def export(db: DB, user: CurrentUser, start: date | None = None, end: date | None = None, project_id: int | None = None,
           user_id: int | None = None, activity: str = ""):
    s, e = _range(start, end)
    rows = ts.query(db, start=s, end=e, project_id=project_id, user_id=user_id, activity=activity)
    return Response(ts.export_entries(db, rows, user.role == Role.admin), media_type=XLSX,
                    headers={"Content-Disposition": disposition(f"設計工時_{s}_{e}.xlsx")})


@router.get("/timesheets/stats")
def stats(db: DB, user: CurrentUser, start: date | None = None, end: date | None = None, project_id: int | None = None):
    s, e = _range(start, end)
    return ts.stats(db, user, s, e, project_id)


@router.get("/timesheets/team")
def team(db: DB, _: Admin, weeks: int = 8, end: date | None = None):
    return ts.team(db, weeks, end)


@router.get("/timesheets/missing")
def missing(db: DB, _: Admin):
    return ts.missing(db)


@router.get("/timesheets/rates")
def rates(db: DB, _: Admin):
    return {"items": ts.rates(db)}


@router.post("/timesheets", status_code=201)
def create(db: DB, user: CurrentUser, body: EntryIn):
    e = ts.create(db, user, body.model_dump())
    db.commit()
    return _entry(db, user, e.id)


@router.put("/timesheets/{eid}")
def update(db: DB, user: CurrentUser, eid: int, body: EntryUpdate):
    e = ts.load(db, eid)
    ts.update(db, e, user, body.model_dump(exclude_unset=True))
    db.commit()
    return _entry(db, user, eid)


@router.delete("/timesheets/{eid}", status_code=204)
def delete(db: DB, user: CurrentUser, eid: int):
    ts.delete(db, ts.load(db, eid), user)
    db.commit()


@router.get("/projects/{pid}/hours")
def project_hours(db: DB, user: CurrentUser, pid: int):
    return ts.project_summary(db, _project(db, pid), user)


@router.get("/projects/{pid}/hours.xlsx")
def project_hours_export(db: DB, user: CurrentUser, pid: int):
    p = _project(db, pid)
    admin = user.role == Role.admin
    content = ts.export_project(ts.project_summary(db, p, user), ts.query(db, project_id=pid), db, admin)
    return Response(content, media_type=XLSX, headers={"Content-Disposition": disposition(f"{p.code}_設計工時.xlsx")})


@router.put("/projects/{pid}/budget")
def project_budget(db: DB, user: Admin, pid: int, body: BudgetIn):
    p = _project(db, pid)
    ts.set_budget(db, p, user, body.model_dump(exclude_unset=True))
    db.commit()
    return ts.project_summary(db, p, user)


@router.put("/users/{uid}/hourly-rate")
def hourly_rate(db: DB, user: Admin, uid: int, body: RateIn):
    u = db.get(User, uid)
    if not u:
        raise HTTPException(404, "找不到人員")
    ts.set_rate(db, u, body.hourly_rate, user)
    db.commit()
    return {"user_id": u.id, "hourly_rate": u.hourly_rate}


@router.get("/documents/{doc_id}/hours")
def document_hours(db: DB, _: CurrentUser, doc_id: int):
    d = db.get(Document, doc_id)
    if not d:
        raise HTTPException(404, "找不到文件")
    return ts.doc_hours(db, d)


@router.get("/changes/ecn/{ecn_id}/hours")
def ecn_hours(db: DB, _: CurrentUser, ecn_id: int):
    c = db.get(ChangeNotice, ecn_id)
    if not c:
        raise HTTPException(404, "找不到 ECN")
    return ts.ecn_hours(db, c)


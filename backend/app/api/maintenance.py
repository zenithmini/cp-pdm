"""例行維護（P71）：每週／每月／每季／每年的維護工作、紀錄、自動檢查與提醒。"""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.common import disposition
from app.deps import DB, Admin, CurrentUser
from app.services import maintenance as ms

router = APIRouter(prefix="/api/maintenance", tags=["maintenance"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class TaskIn(BaseModel):
    title: str | None = Field(None, max_length=200)
    frequency: str | None = None
    steps: str | None = None
    expected: str | None = None
    link: str | None = None
    auto_check: str | None = None
    assignee_id: int | None = None
    backup_id: int | None = None
    remind_days: int | None = None
    next_due: str | None = None
    active: bool | None = None
    sort: int | None = None


def _detail(t):
    return ms.task_out(t, history=True)


@router.get("")
def overview(db: DB, user: CurrentUser):
    return ms.overview(db, user)


@router.post("", status_code=201)
def create(db: DB, admin: Admin, body: TaskIn):
    t = ms.create(db, admin, body.model_dump(exclude_unset=True))
    db.commit()
    return _detail(t)


@router.post("/defaults")
def defaults(db: DB, admin: Admin):
    r = ms.load_defaults(db, admin)
    db.commit()
    return r


@router.post("/auto-run")
def auto_run(db: DB, admin: Admin):
    r = ms.run_auto(db)
    db.commit()
    return r


@router.post("/record-go-live")
def record_go_live(db: DB, admin: Admin):
    r = ms.record_go_live(db, admin)
    db.commit()
    return r


@router.get("/report.xlsx")
def report(db: DB, admin: Admin, year: int | None = None):
    data = ms.report_xlsx(db, admin, year)
    name = f"例行維護紀錄_{year or ms.today().year}_{datetime.now().strftime('%Y%m%d')}.xlsx"
    return Response(data, media_type=XLSX, headers={"Content-Disposition": disposition(name)})


@router.get("/runs/{rid}/attachment")
def attachment(db: DB, user: CurrentUser, rid: int):
    r, data = ms.attachment(db, user, rid)
    return Response(data, media_type=r.attachment_type, headers={"Content-Disposition": disposition(r.attachment_name, inline=True)})


@router.get("/{tid}")
def detail(db: DB, user: CurrentUser, tid: int):
    return _detail(ms.get(db, user, tid))


@router.put("/{tid}")
def update(db: DB, admin: Admin, tid: int, body: TaskIn):
    t = ms.update(db, admin, tid, body.model_dump(exclude_unset=True))
    db.commit()
    return _detail(t)


@router.post("/{tid}/runs", status_code=201)
async def record(
    db: DB,
    user: CurrentUser,
    tid: int,
    status: Annotated[str, Form()],
    note: Annotated[str, Form()] = "",
    file: Annotated[UploadFile | None, File()] = None,
):
    att = None
    if file is not None and file.filename:
        data = await file.read(ms.MAX_ATTACHMENT + 1)
        att = (file.filename, file.content_type or "", data)
    ms.record(db, user, tid, status, note, att)
    db.commit()
    return _detail(ms.get(db, user, tid))

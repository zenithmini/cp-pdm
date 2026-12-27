"""業務需求單 API（P109）。權限與狀態都由 services/sales_requests 檢查。"""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.api.common import disposition
from app.deps import DB, CurrentUser
from app.models import SalesFile
from app.services import sales_common as sc
from app.services import sales_orders, task_files
from app.services import sales_requests as sr
from app.services.work_error import TaskError
from app.storage import get_storage

router = APIRouter(prefix="/api/sales-requests", tags=["sales-requests"])


class RequestIn(BaseModel):
    kind: str = Field(min_length=1, max_length=50)
    note: str = Field(min_length=1, max_length=5000)
    wanted_on: date
    customer: str = Field("", max_length=200)
    order_id: int | None = None
    inquiry_id: int | None = None
    requester_id: int | None = None  # 設計部代開時指定業務


class RequestUpdate(BaseModel):
    kind: str | None = Field(None, min_length=1, max_length=50)
    note: str | None = Field(None, min_length=1, max_length=5000)
    wanted_on: date | None = None
    customer: str | None = Field(None, max_length=200)
    order_id: int | None = None
    inquiry_id: int | None = None


class DispatchIn(BaseModel):
    owner_id: int
    promised_on: date
    reason: str = Field("", max_length=500)
    hours: float | None = Field(None, ge=0, le=10000)
    priority: str = "normal"
    project_id: int | None = None
    member_ids: list[int] = []
    note: str = Field("", max_length=2000)  # 給組員的交代事項，業務看不到


class TextIn(BaseModel):
    text: str = Field("", max_length=2000)


class SettingsIn(BaseModel):
    kinds: list[str] = Field(max_length=30)
    confirm_days: int


def _fail(db, e: TaskError):
    db.rollback()
    raise HTTPException(e.status, e.detail)


def _done(db, user, rid: int) -> dict:
    db.commit()
    db.expire_all()
    return sr.out(sr.get(db, user, rid), user, detail=True)


def _run(db, user, rid: int, fn) -> dict:
    try:
        fn(sr.get(db, user, rid))
        return _done(db, user, rid)
    except TaskError as e:
        _fail(db, e)


@router.get("")
def list_requests(db: DB, user: CurrentUser, tab: str = "open", q: str = "", kind: str = ""):
    try:
        rows = sr.search(db, user, tab, q, kind)
    except TaskError as e:
        _fail(db, e)
    now = sc.today()
    return {"items": [sr.out(r, user, now=now) for r in rows], "counts": sr.counts(db, user), "today": now,
            "can_create": sc.permissions.can(user, "sales", "edit"), "can_dispatch": sc.is_lead(user), "sees_all": sc.sees_all(user)}


@router.get("/settings")
def get_settings(db: DB, _: CurrentUser):
    return sc.get_config(db)


@router.put("/settings")
def put_settings(db: DB, user: CurrentUser, body: SettingsIn):
    try:
        cfg = sc.save_config(db, user, body.kinds, body.confirm_days)
    except TaskError as e:
        _fail(db, e)
    db.commit()
    return cfg


@router.get("/workload")
def workload(db: DB, user: CurrentUser):
    """派工時看組員手上還有多少工作。"""
    if not sc.is_lead(user):
        raise HTTPException(403, "只有設計主管可以派工")
    return sr.workload(db)


@router.get("/files/{fid}")
def get_file(db: DB, user: CurrentUser, fid: int, download: bool = False):
    """需求單與訂單的附件：看得到那張單才能開。"""
    f = db.get(SalesFile, fid)
    try:
        if f is None:
            raise TaskError(404, "找不到附件")
        sr.get(db, user, f.request_id) if f.request_id else sales_orders.get(db, user, f.order_id)
    except TaskError as e:
        _fail(db, e)
    return _stream(f, download)


def _stream(f, download: bool):
    inline = f.ctype in task_files.INLINE and not download
    return StreamingResponse(get_storage().open_stream(f.key), media_type=f.ctype if inline else "application/octet-stream",
                             headers={"Content-Disposition": disposition(f.name, inline), "X-Content-Type-Options": "nosniff"})


@router.post("", status_code=201)
def create(db: DB, user: CurrentUser, body: RequestIn):
    try:
        r = sr.create(db, user, body.model_dump())
    except TaskError as e:
        _fail(db, e)
    return _done(db, user, r.id)


@router.get("/{rid}")
def detail(db: DB, user: CurrentUser, rid: int):
    try:
        return sr.out(sr.get(db, user, rid), user, detail=True)
    except TaskError as e:
        _fail(db, e)


@router.put("/{rid}")
def update(db: DB, user: CurrentUser, rid: int, body: RequestUpdate):
    data = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None or k in ("order_id", "inquiry_id")}
    return _run(db, user, rid, lambda r: sr.update(db, user, r, data))


@router.post("/{rid}/dispatch")
def dispatch(db: DB, user: CurrentUser, rid: int, body: DispatchIn):
    return _run(db, user, rid, lambda r: sr.dispatch(db, user, r, body.model_dump()))


@router.post("/{rid}/ask")
def ask(db: DB, user: CurrentUser, rid: int, body: TextIn):
    return _run(db, user, rid, lambda r: sr.ask(db, user, r, body.text))


@router.post("/{rid}/comment")
def comment(db: DB, user: CurrentUser, rid: int, body: TextIn):
    return _run(db, user, rid, lambda r: sr.comment(db, user, r, body.text))


@router.post("/{rid}/confirm")
def confirm(db: DB, user: CurrentUser, rid: int):
    return _run(db, user, rid, lambda r: sr.confirm(db, user, r))


@router.post("/{rid}/reject")
def reject(db: DB, user: CurrentUser, rid: int, body: TextIn):
    return _run(db, user, rid, lambda r: sr.reject(db, user, r, body.text))


@router.post("/{rid}/cancel")
def cancel(db: DB, user: CurrentUser, rid: int, body: TextIn):
    return _run(db, user, rid, lambda r: sr.cancel(db, user, r, body.text))


@router.post("/{rid}/files", status_code=201)
def add_file(db: DB, user: CurrentUser, rid: int, file: Annotated[UploadFile, File()]):
    def go(r):
        if not sr._can(user, r)["add_file"]:
            raise TaskError(403, "你不能在這張需求單加附件")
        sc.add_file(db, user, r, file.file, file.filename or "")

    return _run(db, user, rid, go)


@router.delete("/{rid}/files/{fid}")
def delete_file(db: DB, user: CurrentUser, rid: int, fid: int):
    keys = []

    def go(r):
        f = next((f for f in r.files if f.id == fid), None)
        if f is None:
            raise TaskError(404, "找不到附件")
        if not (sr._can(user, r)["add_file"] and (f.by_id == user.id or sc.acts_for(user, r.requester_id))):
            raise TaskError(403, "只有上傳的人與開單的業務可以刪除附件")
        keys.append(sc.remove_file(db, user, r, f))

    out = _run(db, user, rid, go)
    task_files.drop(keys)
    return out


@router.get("/{rid}/task-files/{fid}")
def task_file(db: DB, user: CurrentUser, rid: int, fid: int, download: bool = False):
    """設計部附在工作上的成果；業務不一定看得到工作本身，所以由需求單開放。"""
    try:
        r = sr.get(db, user, rid)
        f = next((f for f in (r.task.files if r.task else []) if f.id == fid), None)
        if f is None:
            raise TaskError(404, "找不到附件")
    except TaskError as e:
        _fail(db, e)
    return _stream(f, download)

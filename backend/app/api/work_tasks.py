"""工作派工（P105）。所有寫入都由 services/work_tasks 檢查當事人，「可看」的人也能回報自己的工作。"""

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.common import disposition
from app.deps import DB, CurrentUser
from app.models import Project, Role, User, WorkTask, WorkTaskTemplate
from app.services import audit, permissions, task_files
from app.services import work_tasks as wt
from app.services.work_tasks import TaskError
from app.storage import get_storage

router = APIRouter(prefix="/api", tags=["work-tasks"])

NOTE = 12000  # 舊系統的備註最長 10000 字，匯入時還會加上說明
Hours = float | None  # 0 = 里程碑，不計進度與工作量


class TaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    project_id: int | None = None
    owner_id: int | None = None  # 省略 = 自己
    due_date: date | None = None
    start_date: date | None = None
    stage: str = Field("", max_length=100)
    hours: Hours = Field(None, ge=0, le=10000)
    priority: str = "normal"
    note: str = Field("", max_length=NOTE)
    member_ids: list[int] = []
    depends_on_ids: list[int] = []
    deliverable_ids: list[int] = []
    document_ids: list[int] = []


class TaskUpdate(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=255)
    project_id: int | None = None
    owner_id: int | None = None
    due_date: date | None = None
    start_date: date | None = None
    stage: str | None = Field(None, max_length=100)
    hours: Hours = Field(None, ge=0, le=10000)
    priority: str | None = None
    note: str | None = Field(None, max_length=NOTE)
    member_ids: list[int] | None = None
    depends_on_ids: list[int] | None = None
    reason: str = Field("", max_length=500)


class ReportIn(BaseModel):
    action: Literal["start", "done", "reopen", "block", "unblock", "cancel", "restore"]
    text: str = Field("", max_length=1000)


class DocIn(BaseModel):
    document_id: int
    reference: bool = False


class ReferenceIn(BaseModel):
    reference: bool


class IdsIn(BaseModel):
    ids: list[int]


class RescheduleIn(BaseModel):
    start_date: date | None = None
    due_date: date | None = None
    mode: Literal["preview", "only", "cascade"] = "preview"
    reason: str = Field("", max_length=500)


class TemplateItem(BaseModel):
    stage: str = Field("", max_length=100)
    name: str = Field(max_length=255)
    note: str = Field("", max_length=2000)
    hours: Hours = Field(None, ge=0, le=10000)


class TemplateIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = ""
    items: list[TemplateItem] = Field(max_length=100)


class BulkItem(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    stage: str = Field("", max_length=100)
    note: str = Field("", max_length=5000)
    hours: Hours = Field(None, ge=0, le=10000)
    owner_id: int
    start_date: date | None = None
    due_date: date | None = None


class BulkIn(BaseModel):
    items: list[BulkItem] = Field(min_length=1, max_length=100)


def _fail(db, e: TaskError):
    db.rollback()
    raise HTTPException(e.status, e.detail)


def _done(db, user, tid: int) -> dict:
    db.commit()
    db.expire_all()
    return wt.out(wt.get(db, user, tid), user)


@router.get("/tasks")
def list_tasks(db: DB, user: CurrentUser, project_id: int | None = None, scope: Literal["mine", "assigned", "all"] = "all",
               closed_days: int = 14):
    """scope：mine 我負責或協作的；assigned 我派出去的。沒指定專案時，已結束的只給最近 closed_days 天。"""
    where = [wt.visible(user)]
    if project_id is not None:
        where.append(WorkTask.project_id == project_id)
    if scope == "mine":
        where.append(wt.mine(user))
    elif scope == "assigned":
        where += [WorkTask.assigned_by_id == user.id, WorkTask.owner_id != user.id]
    now = wt.today()
    items = [wt.out(t, user, now) for t in wt.load(db, *where)]
    if project_id is None:
        items = [i for i in items if i["status"] not in wt.CLOSED
                 or (i["done_on"] or wt.reports.local(i["updated_at"]).date()).toordinal() >= now.toordinal() - closed_days]
    items.sort(key=lambda i: (i["status"] in wt.CLOSED, i["due_date"] or date.max, i["priority"] != "high", i["id"]))
    project = db.get(Project, project_id) if project_id is not None else None
    db.commit()  # 儲存依編號自動連結的交付項目
    return {"items": items, "today": now, "can_assign": wt.can_assign(user, project), "is_manager": wt.is_manager(user)}


@router.get("/tasks/assignees")
def assignees(db: DB, _: CurrentUser):
    """可以派工的人：啟用中、職務看得到「專案與進度」。"""
    rows = db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.display_name)).all()
    return [{"id": u.id, "display_name": u.display_name, "jobs": u.jobs} for u in rows if permissions.can(u, "projects")]


@router.get("/tasks/{tid}")
def get_task(db: DB, user: CurrentUser, tid: int):
    try:
        return wt.out(wt.get(db, user, tid), user)
    except TaskError as e:
        _fail(db, e)


@router.post("/tasks", status_code=201)
def create_task(db: DB, user: CurrentUser, body: TaskIn):
    data = body.model_dump()
    dels, docs = data.pop("deliverable_ids"), data.pop("document_ids")
    try:
        t = wt.create(db, user, data)
        if dels:
            wt.set_deliverables(db, t, user, dels)
        for i in docs:
            wt.link_document(db, t, user, i)
    except TaskError as e:
        _fail(db, e)
    return _done(db, user, t.id)


NOT_NULL = {"title", "owner_id", "stage", "priority", "note", "member_ids", "depends_on_ids"}


@router.put("/tasks/{tid}")
def update_task(db: DB, user: CurrentUser, tid: int, body: TaskUpdate):
    data = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None or k not in NOT_NULL}
    try:
        wt.update(db, wt.get(db, user, tid), user, data)
    except TaskError as e:
        _fail(db, e)
    return _done(db, user, tid)


@router.delete("/tasks/{tid}", status_code=204)
def delete_task(db: DB, user: CurrentUser, tid: int):
    try:
        t = wt.get(db, user, tid)
        keys = [f.key for f in t.files]
        wt.delete(db, t, user)
    except TaskError as e:
        _fail(db, e)
    db.commit()
    task_files.drop(keys)


@router.post("/tasks/{tid}/report")
def report(db: DB, user: CurrentUser, tid: int, body: ReportIn):
    try:
        wt.report(db, wt.get(db, user, tid), user, body.action, body.text)
    except TaskError as e:
        _fail(db, e)
    return _done(db, user, tid)


@router.post("/tasks/{tid}/reschedule")
def reschedule(db: DB, user: CurrentUser, tid: int, body: RescheduleIn):
    try:
        t = wt.get(db, user, tid)
        cascade = wt.can_assign(user, t.project)
        plan = wt.reschedule(db, t, user, body.start_date, body.due_date, body.mode, body.reason)
    except TaskError as e:
        _fail(db, e)
    if body.mode != "preview":
        db.commit()
    return {"affected": plan, "can_cascade": cascade}


@router.post("/tasks/{tid}/documents")
def link_document(db: DB, user: CurrentUser, tid: int, body: DocIn):
    try:
        wt.link_document(db, wt.get(db, user, tid), user, body.document_id, body.reference)
    except TaskError as e:
        _fail(db, e)
    return _done(db, user, tid)


@router.put("/tasks/{tid}/documents/{link_id}")
def set_reference(db: DB, user: CurrentUser, tid: int, link_id: int, body: ReferenceIn):
    try:
        wt.set_reference(db, wt.get(db, user, tid), user, link_id, body.reference)
    except TaskError as e:
        _fail(db, e)
    return _done(db, user, tid)


@router.delete("/tasks/{tid}/documents/{link_id}")
def unlink_document(db: DB, user: CurrentUser, tid: int, link_id: int):
    try:
        wt.unlink_document(db, wt.get(db, user, tid), user, link_id)
    except TaskError as e:
        _fail(db, e)
    return _done(db, user, tid)


@router.post("/tasks/{tid}/files", status_code=201)
def add_file(db: DB, user: CurrentUser, tid: int, file: Annotated[UploadFile, File()]):
    try:
        task_files.add(db, user, wt.get(db, user, tid), file.file, file.filename or "")
    except TaskError as e:
        _fail(db, e)
    return _done(db, user, tid)


@router.get("/tasks/files/{fid}")
def get_file(db: DB, user: CurrentUser, fid: int, download: bool = False):
    try:
        f, _ = task_files.get(db, user, fid)
    except TaskError as e:
        _fail(db, e)
    inline = f.ctype in task_files.INLINE and not download
    return StreamingResponse(get_storage().open_stream(f.key), media_type=f.ctype if inline else "application/octet-stream",
                             headers={"Content-Disposition": disposition(f.name, inline), "X-Content-Type-Options": "nosniff"})


@router.delete("/tasks/files/{fid}")
def delete_file(db: DB, user: CurrentUser, fid: int):
    try:
        f, t = task_files.get(db, user, fid)
        key, tid = task_files.remove(db, user, f, t), t.id
    except TaskError as e:
        _fail(db, e)
    out = _done(db, user, tid)
    task_files.drop([key])
    return out


@router.put("/tasks/{tid}/deliverables")
def set_deliverables(db: DB, user: CurrentUser, tid: int, body: IdsIn):
    try:
        wt.set_deliverables(db, wt.get(db, user, tid), user, body.ids)
    except TaskError as e:
        _fail(db, e)
    return _done(db, user, tid)


@router.get("/documents/{doc_id}/tasks")
def document_tasks(db: DB, user: CurrentUser, doc_id: int):
    return [wt.brief(t) for t in wt.for_document(db, doc_id) if wt.can_view(user, t)]


@router.post("/projects/{project_id}/tasks/bulk", status_code=201)
def bulk(db: DB, user: CurrentUser, project_id: int, body: BulkIn):
    p = db.get(Project, project_id)
    if not p:
        raise HTTPException(404, "找不到專案")
    try:
        made, skipped = wt.bulk_create(db, user, p, [i.model_dump() for i in body.items])
    except TaskError as e:
        _fail(db, e)
    db.commit()
    return {"created": len(made), "skipped": skipped}


# ---------------------------------------------------------------- 範本：主管與管理員管理


def _manager(user: User) -> None:
    if user.role == Role.viewer or not wt.is_manager(user):
        raise HTTPException(403, "只有主管與管理員可以修改工作範本")


def _save_template(db, user, x: WorkTaskTemplate, body: TemplateIn) -> dict:
    name = body.name.strip()
    same = db.scalar(select(WorkTaskTemplate).where(WorkTaskTemplate.name == name))
    if same and same.id != x.id:
        raise HTTPException(409, "已經有同名的範本")
    try:
        items = wt.clean_items([i.model_dump() for i in body.items])
    except TaskError as e:
        _fail(db, e)
    x.name, x.description, x.items = name, body.description, items
    db.add(x)
    db.flush()
    audit.log(db, user, "task_template_save", "system", x.id, name=x.name, items=len(items))
    db.commit()
    return wt.template_out(x)


@router.get("/task-templates")
def templates(db: DB, _: CurrentUser):
    return [wt.template_out(x) for x in db.scalars(select(WorkTaskTemplate).order_by(WorkTaskTemplate.id)).all()]


@router.post("/task-templates", status_code=201)
def create_template(db: DB, user: CurrentUser, body: TemplateIn):
    _manager(user)
    return _save_template(db, user, WorkTaskTemplate(), body)


def _template(db, xid: int) -> WorkTaskTemplate:
    x = db.get(WorkTaskTemplate, xid)
    if not x:
        raise HTTPException(404, "找不到範本")
    return x


@router.put("/task-templates/{xid}")
def update_template(db: DB, user: CurrentUser, xid: int, body: TemplateIn):
    _manager(user)
    return _save_template(db, user, _template(db, xid), body)


@router.delete("/task-templates/{xid}", status_code=204)
def delete_template(db: DB, user: CurrentUser, xid: int):
    _manager(user)
    x = _template(db, xid)
    audit.log(db, user, "task_template_delete", "system", x.id, name=x.name)
    db.delete(x)
    db.commit()


# ---------------------------------------------------------------- 主管總覽


@router.get("/reports/work-overview")
def work_overview(db: DB, user: CurrentUser, weeks: int = 6):
    try:
        data = wt.overview(db, user, max(1, min(weeks, 26)))
    except TaskError as e:
        _fail(db, e)
    db.commit()
    return data

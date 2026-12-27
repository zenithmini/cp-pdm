"""訂單與交期 API（P109）。權限與狀態都由 services/sales_orders 檢查。"""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.common import disposition
from app.deps import DB, CurrentUser
from app.models import Role
from app.services import audit, permissions, task_files
from app.services import sales_common as sc
from app.services import sales_orders as so
from app.services.work_error import TaskError

router = APIRouter(prefix="/api/sales-orders", tags=["sales-orders"])
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class LineIn(BaseModel):
    model: str = Field(max_length=200)
    quantity: int = 1
    accessory: bool = False
    spec: str = Field("", max_length=5000)
    part_no: str = Field("", max_length=200)


class OrderIn(BaseModel):
    number: str = Field(max_length=64)
    customer: str = Field(max_length=200)
    sales_id: int | None = None
    due_on: date | None = None
    ordered_on: date | None = None
    expected_on: date | None = None
    design_need: str = "reuse"
    special: str = Field("", max_length=5000)
    lines: list[LineIn] = []
    inquiry_id: int | None = None
    project_id: int | None = None
    stage: str = ""  # 登錄進行中的訂單時，目前做到哪個階段


class OrderUpdate(BaseModel):
    number: str | None = Field(None, max_length=64)
    customer: str | None = Field(None, max_length=200)
    sales_id: int | None = None
    due_on: date | None = None
    ordered_on: date | None = None
    expected_on: date | None = None
    design_need: str | None = None
    special: str | None = Field(None, max_length=5000)
    lines: list[LineIn] | None = None
    inquiry_id: int | None = None
    project_id: int | None = None
    reason: str = Field("", max_length=500)


class CheckIn(BaseModel):
    ok: bool
    text: str = Field("", max_length=2000)


class TextIn(BaseModel):
    text: str = Field("", max_length=1000)


class StageIn(BaseModel):
    planned_on: date | None = None
    status: str | None = None
    done_on: date | None = None
    note: str | None = Field(None, max_length=1000)


class ProjectFromOrder(BaseModel):
    code: str = Field(max_length=32)
    name: str = Field(max_length=200)
    owner_id: int | None = None
    template_id: int | None = None


class MachinesIn(BaseModel):
    model_document_id: int
    serials: list[str] = Field(max_length=100)


class IdsIn(BaseModel):
    ids: list[int] = Field(max_length=100)


class OwnerIn(BaseModel):
    customer: str = Field(max_length=200)
    user_id: int | None = None


class OwnersIn(BaseModel):
    items: list[OwnerIn] = Field(max_length=500)


def _fail(db, e: TaskError):
    db.rollback()
    raise HTTPException(e.status, e.detail)


def _detail(db, user, oid: int) -> dict:
    o = so.get(db, user, oid)
    return so.out(o, user, so.Context(db, [o]), detail=True)


def _run(db, user, oid: int, fn) -> dict:
    try:
        fn(so.get(db, user, oid))
        db.commit()
        db.expire_all()
        return _detail(db, user, oid)
    except TaskError as e:
        _fail(db, e)


@router.get("")
def list_orders(db: DB, user: CurrentUser, tab: str = "open", q: str = "", sales_id: int | None = None):
    try:
        items = so.search(db, user, tab, q, sales_id)
    except TaskError as e:
        _fail(db, e)
    return {"items": items, "counts": so.counts(db, user), "today": sc.today(), "can_register": sc.is_design(user), "sees_all": sc.sees_all(user),
            "can_set_owners": user.role == Role.admin or permissions.can(user, "sales", "manage")}


@router.get("/export.xlsx")
def export(db: DB, user: CurrentUser, tab: str = "open", q: str = "", sales_id: int | None = None):
    try:
        content = so.export_xlsx(db, user, tab, q, sales_id)
    except TaskError as e:
        _fail(db, e)
    audit.log(db, user, "sales_order_export", "sales_order", None, tab=tab)
    db.commit()
    return Response(content, media_type=XLSX, headers={"Content-Disposition": disposition(f"訂單交期_{sc.today()}.xlsx")})


@router.get("/customers")
def customers(db: DB, user: CurrentUser):
    return sc.customers(db, user)


@router.put("/customers")
def set_customers(db: DB, user: CurrentUser, body: OwnersIn):
    try:
        sc.set_owners(db, user, [i.model_dump() for i in body.items])
    except TaskError as e:
        _fail(db, e)
    db.commit()
    return sc.customers(db, user)


@router.get("/sales-people")
def sales_people(db: DB, user: CurrentUser):
    return sc.sales_people(db) if sc.sees_all(user) else [{"id": user.id, "display_name": user.display_name, "is_sales": True}]


@router.get("/prefill")
def prefill(db: DB, user: CurrentUser, customer: str = "", model: str = "", inquiry_id: int | None = None):
    try:
        return so.prefill(db, user, customer, model, inquiry_id)
    except TaskError as e:
        _fail(db, e)


@router.post("", status_code=201)
def create(db: DB, user: CurrentUser, body: OrderIn):
    try:
        o = so.create(db, user, body.model_dump())
        db.commit()
        db.expire_all()
        return _detail(db, user, o.id)
    except TaskError as e:
        _fail(db, e)


@router.get("/{oid}")
def detail(db: DB, user: CurrentUser, oid: int):
    try:
        return _detail(db, user, oid)
    except TaskError as e:
        _fail(db, e)


NULLABLE = ("expected_on", "inquiry_id", "project_id")


@router.put("/{oid}")
def update(db: DB, user: CurrentUser, oid: int, body: OrderUpdate):
    data = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None or k in NULLABLE}
    return _run(db, user, oid, lambda o: so.revise(db, user, o, data))


@router.delete("/{oid}", status_code=204)
def delete(db: DB, user: CurrentUser, oid: int):
    try:
        keys = so.delete(db, user, so.get(db, user, oid))
    except TaskError as e:
        _fail(db, e)
    db.commit()
    task_files.drop(keys)


@router.post("/{oid}/check")
def check(db: DB, user: CurrentUser, oid: int, body: CheckIn):
    return _run(db, user, oid, lambda o: so.check(db, user, o, body.ok, body.text))


@router.post("/{oid}/cancel")
def cancel(db: DB, user: CurrentUser, oid: int, body: TextIn):
    return _run(db, user, oid, lambda o: so.cancel(db, user, o, body.text))


@router.post("/{oid}/restore")
def restore(db: DB, user: CurrentUser, oid: int):
    return _run(db, user, oid, lambda o: so.restore(db, user, o))


@router.put("/{oid}/stages/{key}")
def set_stage(db: DB, user: CurrentUser, oid: int, key: str, body: StageIn):
    return _run(db, user, oid, lambda o: so.set_stage(db, user, o, key, body.model_dump(exclude_unset=True)))


@router.post("/{oid}/replan")
def replan(db: DB, user: CurrentUser, oid: int):
    return _run(db, user, oid, lambda o: so.replan(db, user, o))


@router.post("/{oid}/project", status_code=201)
def make_project(db: DB, user: CurrentUser, oid: int, body: ProjectFromOrder):
    return _run(db, user, oid, lambda o: so.make_project(db, user, o, body.model_dump()))


@router.post("/{oid}/machines", status_code=201)
def make_machines(db: DB, user: CurrentUser, oid: int, body: MachinesIn):
    return _run(db, user, oid, lambda o: so.make_machines(db, user, o, body.model_document_id, body.serials))


@router.post("/{oid}/machines/link")
def link_machines(db: DB, user: CurrentUser, oid: int, body: IdsIn):
    return _run(db, user, oid, lambda o: so.link_machines(db, user, o, body.ids))


@router.post("/{oid}/files", status_code=201)
def add_file(db: DB, user: CurrentUser, oid: int, file: Annotated[UploadFile, File()], scan: Annotated[bool, Form()] = False):
    def go(o):
        if not so._can(user, o)["edit"]:
            raise TaskError(403, "只有設計部可以加附件；業務要補資料請用「回報有誤」或開需求單")
        sc.add_file(db, user, o, file.file, file.filename or "", scan)

    return _run(db, user, oid, go)


@router.delete("/{oid}/files/{fid}")
def delete_file(db: DB, user: CurrentUser, oid: int, fid: int):
    keys = []

    def go(o):
        f = next((f for f in o.files if f.id == fid), None)
        if f is None:
            raise TaskError(404, "找不到附件")
        if not so._can(user, o)["edit"]:
            raise TaskError(403, "只有設計部可以刪除附件")
        keys.append(sc.remove_file(db, user, o, f))

    out = _run(db, user, oid, go)
    task_files.drop(keys)
    return out

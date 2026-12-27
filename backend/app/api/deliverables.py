"""專案交付清單（P16）：所有人可看與匯出，工程師以上可編輯。"""

import io
from datetime import date

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.common import disposition
from app.deps import DB, Admin, CurrentUser, Editor
from app.models import Deliverable, DocType, Project, WorkTask
from app.schemas import ProjectOut
from app.services import audit, deliverables, overtime, work_tasks
from app.services.deliverables import DeliverableError

router = APIRouter(prefix="/api", tags=["deliverables"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_IMPORT_BYTES = 5 * 1024 * 1024


class DeliverableIn(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    doc_number: str = Field("", max_length=64)
    doc_type: DocType | None = None
    milestone: str = Field("", max_length=100)
    owner_id: int | None = None
    start_date: date | None = None
    due_date: date | None = None
    document_id: int | None = None
    waived: bool = False
    note: str = ""


class ReorderIn(BaseModel):
    ids: list[int]


def _project(db, project_id: int) -> Project:
    p = db.get(Project, project_id)
    if not p:
        raise HTTPException(404, "找不到專案")
    return p


def _open(p: Project) -> None:
    if p.status == "closed":
        raise HTTPException(409, f"專案 {p.code} 已結案，請先改回「進行中」再新增")


def _item(db, item_id: int) -> Deliverable:
    d = db.get(Deliverable, item_id)
    if not d:
        raise HTTPException(404, "找不到交付項目")
    return d


def _out(db, d: Deliverable) -> dict:
    db.refresh(d)
    return deliverables.item_out(d)


def _settle(db, task_id: int | None, user) -> None:
    """P105：改成不需交付、換文件或刪除後，所屬工作可能因此完成或重新開啟。"""
    if task_id:
        db.expire_all()
        for t in work_tasks.load(db, WorkTask.id == task_id):
            work_tasks.settle(db, t, user)


def _fail(e: DeliverableError):
    raise HTTPException(e.status, e.detail)


@router.get("/projects/{project_id}", response_model=ProjectOut)
def get_project(db: DB, _: CurrentUser, project_id: int):
    return _project(db, project_id)


@router.get("/deliverables/stats")
def stats(db: DB, _: CurrentUser):
    """各專案的交付統計（專案列表用）。"""
    data = deliverables.project_stats(db)
    db.commit()  # 儲存自動連結
    return {str(k): v for k, v in data.items()}


@router.get("/projects/{project_id}/deliverables")
def list_items(
    db: DB, _: CurrentUser, project_id: int, status: str | None = None, owner_id: int | None = None, milestone: str | None = None
):
    _project(db, project_id)
    items = deliverables.load(db, project_id)
    if deliverables.link_documents(db, items):
        db.commit()
    now = deliverables.today()
    out = [deliverables.item_out(d, now) for d in items]
    summary = deliverables.summary(out)
    from app.services import transmittals

    sent = transmittals.latest_for_documents(db, [d.document_id for d in items if d.document_id])
    for i in out:
        i["transmittal"] = sent.get(i["document"]["id"]) if i["document"] else None
    if status == "overdue":
        out = [i for i in out if i["overdue"]]
    elif status:
        out = [i for i in out if i["status"] == status]
    if owner_id is not None:
        out = [i for i in out if i["owner"] and i["owner"]["id"] == owner_id]
    if milestone is not None:
        out = [i for i in out if i["milestone"] == milestone]
    return {"items": out, "summary": summary, "today": now}


@router.post("/projects/{project_id}/deliverables", status_code=201)
def create_item(db: DB, user: Editor, project_id: int, body: DeliverableIn):
    _open(_project(db, project_id))
    data = body.model_dump()
    data["doc_number"] = data["doc_number"].strip()
    try:
        deliverables.check_unique(db, project_id, data["doc_number"], body.doc_type)
        d = Deliverable(project_id=project_id, created_by_id=user.id, sort=deliverables.next_sort(db, project_id))
        deliverables.apply(db, d, data)
    except DeliverableError as e:
        _fail(e)
    db.add(d)
    db.flush()
    deliverables.link_documents(db, [d])
    audit.log(db, user, "deliverable_create", "project", project_id, item=d.id, title=d.title, number=d.doc_number)
    db.commit()
    return _out(db, d)


@router.put("/deliverables/{item_id}")
def update_item(db: DB, user: Editor, item_id: int, body: DeliverableIn):
    d = _item(db, item_id)
    data = body.model_dump()
    data["doc_number"] = data["doc_number"].strip()
    try:
        deliverables.check_unique(db, d.project_id, data["doc_number"], body.doc_type, exclude_id=d.id)
        if data["doc_number"] != d.doc_number or body.doc_type != d.doc_type:
            # 改了編號：原本自動連結的文件解除，重新比對（手動選的文件以本次送出的為準）
            if data["document_id"] == d.document_id:
                data["document_id"] = None
        deliverables.apply(db, d, data)
    except DeliverableError as e:
        _fail(e)
    db.flush()
    deliverables.link_documents(db, [d])
    audit.log(db, user, "deliverable_update", "project", d.project_id, item=d.id, title=d.title)
    _settle(db, d.task_id, user)
    db.commit()
    return _out(db, d)


@router.delete("/deliverables/{item_id}", status_code=204)
def delete_item(db: DB, user: Editor, item_id: int):
    d = _item(db, item_id)
    audit.log(db, user, "deliverable_delete", "project", d.project_id, item=d.id, title=d.title, number=d.doc_number)
    task_id = d.task_id
    db.delete(d)
    db.flush()
    _settle(db, task_id, user)
    db.commit()


@router.post("/projects/{project_id}/deliverables/reorder", status_code=204)
def reorder(db: DB, _: Editor, project_id: int, body: ReorderIn):
    items = {d.id: d for d in deliverables.load(db, project_id)}
    if set(body.ids) - set(items):
        raise HTTPException(422, "清單裡有不屬於這個專案的項目")
    for n, i in enumerate(body.ids, start=1):
        items[i].sort = n
    db.commit()


@router.post("/projects/{project_id}/deliverables/import-excel")
async def import_excel(db: DB, user: Editor, project_id: int, file: UploadFile = File(...), commit: bool = Form(False)):
    p = _project(db, project_id)
    _open(p)
    data = await file.read(MAX_IMPORT_BYTES + 1)
    if len(data) > MAX_IMPORT_BYTES:
        raise HTTPException(413, "檔案太大（上限 5 MB）")
    try:
        raw, notes = deliverables.parse_excel(io.BytesIO(data))
    except DeliverableError as e:
        _fail(e)
    rows = deliverables.preview(db, p, raw)
    result = {
        "rows": [
            {
                "row": r.row,
                "action": r.action,
                "errors": r.errors,
                "doc_number": r.data.get("doc_number", ""),
                "title": r.data.get("title", ""),
                "doc_type": r.data["doc_type"].value if r.data.get("doc_type") else None,
                "owner": r.owner_name,
                "start_date": r.data.get("start_date"),
                "due_date": r.data.get("due_date"),
                "milestone": r.data.get("milestone", ""),
                "note": r.data.get("note", ""),
            }
            for r in rows
        ],
        "notes": notes,
        "counts": {a: sum(r.action == a for r in rows) for a in ("create", "update", "error")},
    }
    if commit:
        stats = deliverables.commit_import(db, p, rows, user)
        audit.log(db, user, "deliverable_import", "project", p.id, filename=file.filename or "", **stats)
        db.commit()
        result["committed"] = stats
    return result


@router.get("/projects/{project_id}/deliverables/export.xlsx")
def export(db: DB, _: CurrentUser, project_id: int):
    p = _project(db, project_id)
    items = deliverables.load(db, project_id)
    deliverables.link_documents(db, items)
    db.commit()
    now = deliverables.today()
    content = deliverables.export_excel(p, [deliverables.item_out(d, now) for d in items])
    return Response(content, media_type=XLSX, headers={"Content-Disposition": disposition(f"{p.code}_交付清單_{now}.xlsx")})


@router.get("/deliverables/template.xlsx")
def template(_: CurrentUser):
    return Response(deliverables.template_excel(), media_type=XLSX, headers={"Content-Disposition": disposition("交付清單範本.xlsx")})


@router.post("/system/deliverable-reminders")
def run_reminders(db: DB, user: Admin):
    """立即執行交付提醒（平常由背景排程每天執行）。"""
    from app.services import (
        design_reviews,
        ecn_effectivity,
        fmea,
        gates,
        machines,
        numbering,
        paper_copies,
        part_eol,
        periodic_review,
        submittals,
        timesheets,
        transmittals,
    )

    stats = deliverables.send_reminders(db)
    stats.update(work_tasks.send_reminders(db))
    stats.update(overtime.send_reminders(db))
    stats.update(transmittals.send_reminders(db))
    stats.update(numbering.send_reminders(db))
    stats.update(periodic_review.send_reminders(db))
    stats.update(submittals.send_reminders(db))
    stats.update(paper_copies.send_reminders(db))
    stats.update(design_reviews.send_reminders(db))
    stats.update(fmea.send_reminders(db))
    stats.update(timesheets.send_reminders(db))
    stats.update(ecn_effectivity.send_reminders(db))
    stats.update(machines.send_reminders(db))
    stats.update(part_eol.send_reminders(db))
    stats.update(gates.send_reminders(db))
    from app.services import training

    stats.update(training.send_reminders(db))
    from app.services import inquiries

    stats.update(inquiries.send_reminders(db))
    from app.services import sales_orders, sales_requests

    stats.update(sales_requests.daily(db))
    stats["sales_orders_changed"] = sales_orders.sync(db)
    audit.log(db, user, "deliverable_reminders", "system", None, **stats)
    db.commit()
    return stats

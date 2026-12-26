"""專案時程（P18）：所有人可看，工程師以上可管理階段與拖動改日期。"""

from datetime import date

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.deps import DB, CurrentUser, Editor
from app.models import Deliverable, Project, ProjectMilestone
from app.services import deliverables, schedule
from app.services.deliverables import DeliverableError

router = APIRouter(prefix="/api", tags=["schedule"])


class MilestoneIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    start_date: date | None = None
    end_date: date | None = None
    sort: int | None = None
    note: str = ""


class DatesIn(BaseModel):
    start_date: date | None = None
    due_date: date | None = None


class ReorderIn(BaseModel):
    ids: list[int]


def _project(db, project_id: int) -> Project:
    p = db.get(Project, project_id)
    if not p:
        raise HTTPException(404, "找不到專案")
    return p


def _milestone(db, milestone_id: int) -> ProjectMilestone:
    m = db.get(ProjectMilestone, milestone_id)
    if not m:
        raise HTTPException(404, "找不到階段")
    return m


def _fail(e: DeliverableError):
    raise HTTPException(e.status, e.detail)


@router.get("/projects/{project_id}/schedule")
def get_schedule(db: DB, user: CurrentUser, project_id: int):
    data = schedule.project_schedule(db, _project(db, project_id), user)
    db.commit()
    return data


@router.get("/projects/{project_id}/milestones")
def list_milestones(db: DB, _: CurrentUser, project_id: int):
    _project(db, project_id)
    return [schedule.milestone_out(m) for m in schedule.milestones(db, project_id)]


@router.post("/projects/{project_id}/milestones", status_code=201)
def create_milestone(db: DB, user: Editor, project_id: int, body: MilestoneIn):
    try:
        m = schedule.create_milestone(db, _project(db, project_id), user, body.model_dump())
    except DeliverableError as e:
        _fail(e)
    db.commit()
    return schedule.milestone_out(m)


@router.post("/projects/{project_id}/milestones/from-deliverables")
def milestones_from_deliverables(db: DB, user: Editor, project_id: int):
    n = schedule.from_deliverables(db, _project(db, project_id), user)
    db.commit()
    return {"created": n, "milestones": [schedule.milestone_out(m) for m in schedule.milestones(db, project_id)]}


@router.post("/projects/{project_id}/milestones/reorder")
def reorder_milestones(db: DB, _: Editor, project_id: int, body: ReorderIn):
    _project(db, project_id)
    schedule.reorder_milestones(db, project_id, body.ids)
    db.commit()
    return [schedule.milestone_out(m) for m in schedule.milestones(db, project_id)]


@router.put("/milestones/{milestone_id}")
def update_milestone(db: DB, user: Editor, milestone_id: int, body: MilestoneIn):
    m = _milestone(db, milestone_id)
    try:
        schedule.update_milestone(db, m, user, body.model_dump())
    except DeliverableError as e:
        db.rollback()
        _fail(e)
    db.commit()
    return schedule.milestone_out(m)


@router.delete("/milestones/{milestone_id}")
def delete_milestone(db: DB, user: Editor, milestone_id: int):
    n = schedule.delete_milestone(db, _milestone(db, milestone_id), user)
    db.commit()
    return {"cleared": n}


@router.patch("/deliverables/{item_id}/dates")
def set_dates(db: DB, user: Editor, item_id: int, body: DatesIn):
    d = db.get(Deliverable, item_id)
    if not d:
        raise HTTPException(404, "找不到交付項目")
    try:
        schedule.set_dates(db, d, user, body.start_date, body.due_date)
    except DeliverableError as e:
        db.rollback()
        _fail(e)
    db.commit()
    db.refresh(d)
    return deliverables.item_out(d)


@router.get("/reports/workload")
def workload(db: DB, _: CurrentUser, start: date | None = None, weeks: int = 12, project_id: int | None = None):
    data = schedule.workload(db, start, weeks, project_id)
    db.commit()
    return data

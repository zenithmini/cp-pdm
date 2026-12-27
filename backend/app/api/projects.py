from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.deps import DB, CurrentUser, Editor
from app.models import Category, Project, Role, User, WorkflowTemplate
from app.schemas import CategoryIn, CategoryOut, ProjectIn, ProjectOut
from app.services import audit, permissions, project_status
from app.services.work_error import TaskError

router = APIRouter(prefix="/api", tags=["projects"])


@router.get("/projects", response_model=list[ProjectOut])
def list_projects(db: DB, _: CurrentUser):
    return db.scalars(select(Project).order_by(Project.code)).all()


def _check_template(db, user, body: ProjectIn, current: int | None = None) -> None:
    """審核流程只有管理員可以指定。"""
    if "workflow_template_id" not in body.model_fields_set or body.workflow_template_id == current:
        return
    if user.role != Role.admin:
        raise HTTPException(403, "只有管理員可以設定專案的審核流程")
    if body.workflow_template_id is not None and not db.get(WorkflowTemplate, body.workflow_template_id):
        raise HTTPException(404, "找不到審核流程範本")


def _check_owner(db, user, body: ProjectIn, p: Project | None = None) -> None:
    """P105 專案負責人可以派工，所以既有專案只有主管（可管理）與現任負責人能改。"""
    if "owner_id" not in body.model_fields_set or (p is not None and body.owner_id == p.owner_id):
        return
    if p is not None and p.owner_id != user.id and not permissions.can(user, "projects", "manage"):
        raise HTTPException(403, "只有主管與現任專案負責人可以更換負責人")
    if body.owner_id is not None:
        u = db.get(User, body.owner_id)
        if not u or not u.is_active:
            raise HTTPException(404, "找不到負責人")
        if not permissions.can(u, "projects", "edit") or u.role == Role.viewer:
            raise HTTPException(422, f"{u.display_name} 的職務不能編輯「專案與進度」，不能當專案負責人")


@router.post("/projects", response_model=ProjectOut, status_code=201)
def create_project(db: DB, user: Editor, body: ProjectIn):
    if db.scalar(select(Project).where(Project.code == body.code)):
        raise HTTPException(409, "專案代號已存在")
    _check_template(db, user, body)
    _check_owner(db, user, body)
    p = Project(**body.model_dump())
    db.add(p)
    db.flush()
    audit.log(db, user, "create", "project", p.id, code=p.code)
    db.commit()
    return p


@router.put("/projects/{project_id}", response_model=ProjectOut)
def update_project(db: DB, user: Editor, project_id: int, body: ProjectIn):
    p = db.get(Project, project_id)
    if not p:
        raise HTTPException(404, "找不到專案")
    if body.code != p.code and db.scalar(select(Project).where(Project.code == body.code)):
        raise HTTPException(409, "專案代號已存在")
    _check_template(db, user, body, p.workflow_template_id)
    _check_owner(db, user, body, p)
    for k, v in body.model_dump(exclude_unset=False).items():
        if k in ("workflow_template_id", "owner_id") and k not in body.model_fields_set:
            continue
        setattr(p, k, v)
    audit.log(db, user, "update", "project", p.id, workflow_template_id=p.workflow_template_id, owner_id=p.owner_id)
    db.commit()
    return p


class StatusIn(BaseModel):
    status: str
    reason: str = Field("", max_length=500)


@router.put("/projects/{project_id}/status", response_model=ProjectOut)
def set_status(db: DB, user: CurrentUser, project_id: int, body: StatusIn):
    """P108：進行中、暫停、已結案。"""
    p = db.get(Project, project_id)
    if not p:
        raise HTTPException(404, "找不到專案")
    try:
        project_status.change(db, user, p, body.status, body.reason)
    except TaskError as e:
        db.rollback()
        raise HTTPException(e.status, e.detail) from e
    db.commit()
    return p


@router.get("/categories", response_model=list[CategoryOut])
def list_categories(db: DB, _: CurrentUser):
    return db.scalars(select(Category).order_by(Category.name)).all()


@router.post("/categories", response_model=CategoryOut, status_code=201)
def create_category(db: DB, user: Editor, body: CategoryIn):
    if body.parent_id is not None and not db.get(Category, body.parent_id):
        raise HTTPException(404, "找不到上層分類")
    exists = db.scalar(select(Category).where(Category.name == body.name, Category.parent_id == body.parent_id))
    if exists:
        raise HTTPException(409, "分類已存在")
    c = Category(**body.model_dump())
    db.add(c)
    db.flush()
    audit.log(db, user, "create", "category", c.id, name=c.name)
    db.commit()
    return c

from fastapi import APIRouter, HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import selectinload

from app.deps import DB, Admin, CurrentUser
from app.models import Group, Project, WorkflowStep, WorkflowTemplate
from app.schemas import GroupBrief, WorkflowStepOut, WorkflowTemplateIn, WorkflowTemplateOut
from app.services import audit

router = APIRouter(prefix="/api/workflows", tags=["workflow"])


def _out(db, t: WorkflowTemplate) -> WorkflowTemplateOut:
    projects = db.scalars(select(Project.code).where(Project.workflow_template_id == t.id).order_by(Project.code)).all()
    return WorkflowTemplateOut(
        id=t.id,
        name=t.name,
        description=t.description,
        is_default=t.is_default,
        steps=[
            WorkflowStepOut(id=s.id, order=s.order, name=s.name, group=GroupBrief.model_validate(s.group), mode=s.mode)
            for s in t.steps
        ],
        projects=list(projects),
    )


def _apply(db, t: WorkflowTemplate, body: WorkflowTemplateIn) -> None:
    for st in body.steps:
        if not db.get(Group, st.group_id):
            raise HTTPException(404, f"找不到關卡「{st.name}」的群組")
    t.name, t.description = body.name, body.description
    t.steps = [WorkflowStep(order=i, name=s.name, group_id=s.group_id, mode=s.mode) for i, s in enumerate(body.steps)]
    if body.is_default:
        db.execute(update(WorkflowTemplate).where(WorkflowTemplate.id != t.id).values(is_default=False))
    t.is_default = body.is_default


@router.get("", response_model=list[WorkflowTemplateOut])
def list_templates(db: DB, _: CurrentUser):
    ts = db.scalars(
        select(WorkflowTemplate)
        .options(selectinload(WorkflowTemplate.steps).selectinload(WorkflowStep.group))
        .order_by(WorkflowTemplate.is_default.desc(), WorkflowTemplate.name)
    ).all()
    return [_out(db, t) for t in ts]


@router.post("", response_model=WorkflowTemplateOut, status_code=201)
def create_template(db: DB, admin: Admin, body: WorkflowTemplateIn):
    if db.scalar(select(WorkflowTemplate).where(WorkflowTemplate.name == body.name)):
        raise HTTPException(409, "範本名稱已存在")
    t = WorkflowTemplate()
    db.add(t)
    _apply(db, t, body)
    db.flush()
    audit.log(db, admin, "create", "workflow", t.id, name=t.name, steps=[s.name for s in t.steps])
    db.commit()
    return _out(db, t)


@router.put("/{template_id}", response_model=WorkflowTemplateOut)
def update_template(db: DB, admin: Admin, template_id: int, body: WorkflowTemplateIn):
    """修改範本只影響之後送審的審核單，進行中的審核單沿用送審當時的關卡。"""
    t = db.get(WorkflowTemplate, template_id)
    if not t:
        raise HTTPException(404, "找不到範本")
    if body.name != t.name and db.scalar(select(WorkflowTemplate).where(WorkflowTemplate.name == body.name)):
        raise HTTPException(409, "範本名稱已存在")
    if t.is_default and not body.is_default:
        raise HTTPException(409, "請先把另一個範本設為預設")
    _apply(db, t, body)
    audit.log(db, admin, "update", "workflow", t.id, name=t.name, steps=[s.name for s in body.steps])
    db.commit()
    return _out(db, t)


@router.delete("/{template_id}", status_code=204)
def delete_template(db: DB, admin: Admin, template_id: int):
    t = db.get(WorkflowTemplate, template_id)
    if not t:
        raise HTTPException(404, "找不到範本")
    if t.is_default:
        raise HTTPException(409, "不能刪除預設範本")
    if db.scalar(select(Project.id).where(Project.workflow_template_id == t.id)):
        raise HTTPException(409, "還有專案使用這個範本，請先改掉專案的設定")
    audit.log(db, admin, "delete", "workflow", t.id, name=t.name)
    db.delete(t)
    db.commit()

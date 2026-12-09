from fastapi import APIRouter, HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import selectinload

from app.deps import DB, Admin, CurrentUser
from app.models import Group, Project, WorkflowStep, WorkflowStepGroup, WorkflowTemplate
from app.schemas import WorkflowStepOut, WorkflowTemplateIn, WorkflowTemplateOut
from app.services import audit

router = APIRouter(prefix="/api/workflows", tags=["workflow"])


def _out(db, t: WorkflowTemplate) -> WorkflowTemplateOut:
    projects = db.scalars(select(Project.code).where(Project.workflow_template_id == t.id).order_by(Project.code)).all()
    return WorkflowTemplateOut(
        id=t.id,
        name=t.name,
        description=t.description,
        is_default=t.is_default,
        steps=[WorkflowStepOut.model_validate(s) for s in t.steps],
        projects=list(projects),
    )


def _apply(db, t: WorkflowTemplate, body: WorkflowTemplateIn) -> None:
    for st in body.steps:
        ids = [g.group_id for g in st.groups]
        if len(set(ids)) != len(ids):
            raise HTTPException(422, f"關卡「{st.name}」重複選了同一個群組")
        for gid in ids:
            if not db.get(Group, gid):
                raise HTTPException(404, f"找不到關卡「{st.name}」的群組")
        for pid in st.condition.project_ids:
            if not db.get(Project, pid):
                raise HTTPException(404, f"找不到關卡「{st.name}」條件裡的專案")
    t.name, t.description = body.name, body.description
    t.steps = [
        WorkflowStep(
            order=i,
            name=s.name,
            condition=s.condition.model_dump(mode="json", exclude_defaults=True),
            groups=[WorkflowStepGroup(group_id=g.group_id, mode=g.mode) for g in s.groups],
        )
        for i, s in enumerate(body.steps)
    ]
    if body.is_default:
        db.execute(update(WorkflowTemplate).where(WorkflowTemplate.id != t.id).values(is_default=False))
    t.is_default = body.is_default


@router.get("", response_model=list[WorkflowTemplateOut])
def list_templates(db: DB, _: CurrentUser):
    ts = db.scalars(
        select(WorkflowTemplate)
        .options(selectinload(WorkflowTemplate.steps).selectinload(WorkflowStep.groups).selectinload(WorkflowStepGroup.group))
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

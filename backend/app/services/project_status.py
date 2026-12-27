"""專案狀態（P108）：進行中／暫停／已結案。

暫停與結案的專案：不提醒、不算逾期，也不列入主管總覽、工作量與週報的未完成事項；已結案的不能再新增工作或交付項目。
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Project, Role, User, WorkTask
from app.services import audit, permissions
from app.services.notify import notify
from app.services.work_error import TaskError

LABEL = {"active": "進行中", "paused": "暫停", "closed": "已結案"}


def is_live(p: Project | None) -> bool:
    """要不要提醒、算逾期與列入總覽。不屬於專案的工作一律要。"""
    return p is None or p.status == "active"


def check_open(p: Project | None) -> None:
    if p is not None and p.status == "closed":
        raise TaskError(409, f"專案 {p.code} 已結案，請先改回「進行中」再新增")


def can_change(user: User, p: Project) -> bool:
    return user.role != Role.viewer and permissions.can(user, "projects", "edit") and (
        permissions.can(user, "projects", "manage") or p.owner_id == user.id)


def unfinished(db: Session, p: Project) -> list[str]:
    """結案前還沒完成的工作與交付項目。"""
    from app.services import deliverables, work_tasks

    tasks = work_tasks.load(db, WorkTask.project_id == p.id)
    left = [f"工作：{t.title}" for t in tasks if work_tasks.state_of(t)["status"] not in work_tasks.CLOSED]
    left += [f"交付項目：{d.doc_number} {d.title}".replace("： ", "：") for d in work_tasks.loose_deliverables(db, tasks, [p.id])
             if deliverables.status_of(d)["status"] != "done"]
    return left


def change(db: Session, user: User, p: Project, status: str, reason: str = "") -> None:
    if status not in LABEL:
        raise TaskError(422, "沒有這個專案狀態")
    if not can_change(user, p):
        raise TaskError(403, "只有主管與專案負責人可以更改專案狀態")
    if status == p.status:
        return
    if status == "closed" and (left := unfinished(db, p)):
        more = f"……等 {len(left)} 項" if len(left) > 5 else ""
        raise TaskError(409, f"還有未完成的項目，請先完成、取消或標為不需交付：{'、'.join(left[:5])}{more}")
    old, p.status = p.status, status
    if status == "active":  # 恢復後重新提醒，不沿用暫停前的紀錄
        for t in work_tasks_of(db, p):
            t.reminded_stage, t.reminded_on = "", None
    audit.log(db, user, "project_status", "project", p.id, code=p.code, before=LABEL[old], after=LABEL[status], reason=reason.strip())
    if p.owner and p.owner_id != user.id:
        notify(db, [p.owner], f"專案{LABEL[status]}：{p.code} {p.name}", reason.strip(), f"/projects/{p.id}?tab=info", exclude=user)
    db.flush()


def work_tasks_of(db: Session, p: Project) -> list[WorkTask]:
    return list(db.scalars(select(WorkTask).where(WorkTask.project_id == p.id)).all())

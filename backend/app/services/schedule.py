"""專案時程（P18）：階段、甘特圖資料、拖動改日期、負責人工作量。

- 階段（project_milestones）和交付項目用名稱對應（deliverables.milestone）
- 階段沒有填日期時，用所屬項目的日期推算範圍（最早開始日或預定日 → 最晚預定日）
- 工作量：未完成、未豁免的項目依負責人與預定日所在的週（週一開始）計數，另計已逾期
"""

from collections import defaultdict
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Deliverable, Project, ProjectMilestone, User, WorkTask
from app.services import audit, deliverables, project_status, work_tasks
from app.services.deliverables import DeliverableError

NO_MILESTONE = "（未分階段）"


def today() -> date:
    return deliverables.today()


# ---------------------------------------------------------------- 階段


def milestones(db: Session, project_id: int) -> list[ProjectMilestone]:
    return list(
        db.scalars(
            select(ProjectMilestone).where(ProjectMilestone.project_id == project_id).order_by(ProjectMilestone.sort, ProjectMilestone.id)
        ).all()
    )


def milestone_out(m: ProjectMilestone) -> dict:
    return {"id": m.id, "project_id": m.project_id, "name": m.name, "start_date": m.start_date, "end_date": m.end_date,
            "sort": m.sort, "note": m.note}


def _check(db: Session, project_id: int, name: str, start: date | None, end: date | None, current: ProjectMilestone | None = None) -> str:
    name = (name or "").strip()
    if not name:
        raise DeliverableError(422, "請輸入階段名稱")
    if start and end and start > end:
        raise DeliverableError(422, f"開始日期 {start} 不能晚於結束日期 {end}")
    dup = db.scalar(select(ProjectMilestone).where(ProjectMilestone.project_id == project_id, ProjectMilestone.name == name))
    if dup and (current is None or dup.id != current.id):
        raise DeliverableError(409, f"階段「{name}」已存在")
    return name


def create_milestone(db: Session, project: Project, user: User, data: dict) -> ProjectMilestone:
    name = _check(db, project.id, data.get("name", ""), data.get("start_date"), data.get("end_date"))
    sort = data.get("sort")
    if sort is None:
        sort = max([m.sort for m in milestones(db, project.id)] or [0]) + 1
    m = ProjectMilestone(project_id=project.id, name=name, start_date=data.get("start_date"), end_date=data.get("end_date"),
                         sort=sort, note=data.get("note") or "")
    db.add(m)
    db.flush()
    audit.log(db, user, "milestone_create", "project", project.id, milestone=name)
    return m


def update_milestone(db: Session, m: ProjectMilestone, user: User, data: dict) -> None:
    name = _check(db, m.project_id, data.get("name", m.name), data.get("start_date"), data.get("end_date"), m)
    if name != m.name:
        # 改名：同專案的交付項目與工作跟著改
        for d in db.scalars(select(Deliverable).where(Deliverable.project_id == m.project_id, Deliverable.milestone == m.name)).all():
            d.milestone = name
        for t in db.scalars(select(WorkTask).where(WorkTask.project_id == m.project_id, WorkTask.stage == m.name)).all():
            t.stage = name
    old = {"name": m.name, "start_date": str(m.start_date or ""), "end_date": str(m.end_date or "")}
    m.name, m.start_date, m.end_date = name, data.get("start_date"), data.get("end_date")
    if data.get("sort") is not None:
        m.sort = data["sort"]
    if data.get("note") is not None:
        m.note = data["note"]
    db.flush()
    audit.log(db, user, "milestone_update", "project", m.project_id, milestone=name, before=old,
              after={"name": name, "start_date": str(m.start_date or ""), "end_date": str(m.end_date or "")})


def delete_milestone(db: Session, m: ProjectMilestone, user: User) -> int:
    """刪除階段，所屬交付項目的階段清空（項目本身保留）。回傳受影響的項目數。"""
    items = db.scalars(select(Deliverable).where(Deliverable.project_id == m.project_id, Deliverable.milestone == m.name)).all()
    for d in items:
        d.milestone = ""
    for t in db.scalars(select(WorkTask).where(WorkTask.project_id == m.project_id, WorkTask.stage == m.name)).all():
        t.stage = ""
    audit.log(db, user, "milestone_delete", "project", m.project_id, milestone=m.name, cleared=len(items))
    db.delete(m)
    db.flush()
    return len(items)


def reorder_milestones(db: Session, project_id: int, ids: list[int]) -> None:
    by_id = {m.id: m for m in milestones(db, project_id)}
    for n, i in enumerate(ids, 1):
        if i in by_id:
            by_id[i].sort = n
    db.flush()


def from_deliverables(db: Session, project: Project, user: User) -> int:
    """交付項目用到、還沒建立的階段名稱逐一建立（日期留空，依出現順序）。回傳建立數。"""
    have = {m.name for m in milestones(db, project.id)}
    n = 0
    for d in deliverables.load(db, project.id):
        name = (d.milestone or "").strip()
        if name and name not in have:
            create_milestone(db, project, user, {"name": name})
            have.add(name)
            n += 1
    return n


# ---------------------------------------------------------------- 時程


def _range(items: list[dict]) -> tuple[date | None, date | None]:
    starts = [i["start_date"] or i["due_date"] for i in items if i["start_date"] or i["due_date"]]
    ends = [i["due_date"] or i["start_date"] for i in items if i["start_date"] or i["due_date"]]
    return (min(starts) if starts else None, max(ends) if ends else None)


def _group(name: str, items: list[dict], m: ProjectMilestone | None = None, tasks: list[dict] | None = None) -> dict:
    """歸在工作底下的交付項目由工作代表，不重複計數。"""
    tasks = tasks or []
    counted = tasks + [i for i in items if i["status"] != "waived" and not i["task"]]
    derived = _range(items + tasks)
    return {
        "id": m.id if m else None,
        "name": name,
        "start_date": m.start_date if m else None,
        "end_date": m.end_date if m else None,
        "derived_start": derived[0],
        "derived_end": derived[1],
        "note": m.note if m else "",
        "total": len(counted),
        "done": sum(i["status"] == "done" for i in counted),
        "overdue": sum(i["overdue"] for i in counted),
        "item_ids": [i["id"] for i in items],
        "task_ids": [t["id"] for t in tasks],
    }


def _schedule_tasks(db: Session, project: Project, user: User, now: date) -> list[dict]:
    """P105：時程圖上的工作列；底下的交付項目用 item_ids 對到 items。"""
    out = []
    for t in work_tasks.load(db, WorkTask.project_id == project.id):
        i = work_tasks.brief(t, now)
        if i["status"] == "cancelled":
            continue
        out.append({**i, "item_ids": [d.id for d in t.deliverables], "depends_on_ids": [d.id for d in t.depends_on],
                    "can_edit": work_tasks.can_edit(user, t)})
    out.sort(key=lambda i: (i["start_date"] or i["due_date"] or date.max, i["due_date"] or date.max, i["id"]))
    return out


def project_schedule(db: Session, project: Project, user: User) -> dict:
    """甘特圖資料：階段（依階段順序；項目用到但沒建立的階段排在後面）、項目、今天。"""
    now = today()
    rows = deliverables.load(db, project.id)
    deliverables.link_documents(db, rows)  # 呼叫端負責 commit
    items = [deliverables.item_out(d, now) for d in rows]
    by_ms: dict[str, list[dict]] = defaultdict(list)
    for i in items:
        by_ms[(i["milestone"] or "").strip()].append(i)
    tasks = _schedule_tasks(db, project, user, now)
    tasks_by: dict[str, list[dict]] = defaultdict(list)
    for t in tasks:
        tasks_by[t["stage"]].append(t)
        by_ms.setdefault(t["stage"], [])
    groups = []
    seen = set()
    for m in milestones(db, project.id):
        groups.append(_group(m.name, by_ms.get(m.name, []), m, tasks_by[m.name]))
        seen.add(m.name)
    for name, its in by_ms.items():
        if name and name not in seen:
            groups.append(_group(name, its, None, tasks_by[name]))
            seen.add(name)
    if by_ms.get("") or tasks_by[""]:
        groups.append(_group(NO_MILESTONE, by_ms.get("", []), None, tasks_by[""]))
        groups[-1]["unassigned"] = True
    dates = [d for g in groups for d in (g["start_date"], g["end_date"], g["derived_start"], g["derived_end"]) if d]
    dates += [i["done_on"] for i in items if i["done_on"]]
    dates += [d for t in tasks for d in (t["start_date"], t["due_date"], t["done_on"]) if d]
    return {
        "today": now,
        "range": {"start": min(dates + [now]), "end": max(dates + [now])},
        "milestones": groups,
        "items": items,
        "tasks": tasks,
    }


def set_dates(db: Session, d: Deliverable, user: User, start_date: date | None, due_date: date | None) -> None:
    before = {"start_date": str(d.start_date or ""), "due_date": str(d.due_date or "")}
    deliverables.apply(db, d, {"start_date": start_date, "due_date": due_date})
    db.flush()
    audit.log(db, user, "deliverable_update", "project", d.project_id, item=d.title, number=d.doc_number, before=before,
              after={"start_date": str(start_date or ""), "due_date": str(due_date or "")})


# ---------------------------------------------------------------- 工作量


def week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def workload(db: Session, start: date | None = None, weeks: int = 12, project_id: int | None = None) -> dict:
    """負責人 × 週 的未完成項目到期數。start 所在的週為第一週；預定日早於今天且未完成的算「已逾期」，不再算進週。"""
    now = today()
    first = week_start(start or now)
    weeks = max(1, min(weeks, 52))
    week_list = [first + timedelta(weeks=k) for k in range(weeks)]
    last = week_list[-1] + timedelta(days=6)
    rows = deliverables.load(db, project_id)
    deliverables.link_documents(db, rows)
    people: dict[int, dict] = {}

    def add(owner: User, due: date, brief: dict) -> None:
        p = people.setdefault(owner.id, {"owner": {"id": owner.id, "display_name": owner.display_name},
                                         "overdue": [], "weeks": [[] for _ in week_list], "later": 0})
        if brief["overdue_days"]:
            p["overdue"].append(brief)
        elif first <= due <= last:
            p["weeks"][(due - first).days // 7].append(brief)
        elif due > last:
            p["later"] += 1

    for d in rows:
        if d.owner is None or d.due_date is None or d.waived or not project_status.is_live(d.project):
            continue
        i = deliverables.item_out(d, now)
        if i["status"] in ("done", "waived"):
            continue
        if d.task is not None and d.task.owner_id == d.owner_id and work_tasks.reminds(d.task, d.owner_id, now):
            continue  # 由所屬的工作代表，不重複計數
        add(d.owner, d.due_date, {"kind": "deliverable", "id": i["id"], "project": i["project"], "doc_number": i["doc_number"], "title": i["title"],
                 "due_date": i["due_date"], "status": i["status"], "overdue_days": i["overdue_days"]})
    for t in work_tasks.load(db, WorkTask.project_id == project_id if project_id else WorkTask.project_id.is_not(None),
                             WorkTask.due_date.is_not(None), WorkTask.status.not_in(work_tasks.CLOSED)):
        i = work_tasks.brief(t, now)
        if i["status"] not in work_tasks.CLOSED and project_status.is_live(t.project):
            add(t.owner, t.due_date, {"kind": "task", "id": i["id"], "project": i["project"], "doc_number": "", "title": i["title"],
                                      "due_date": i["due_date"], "status": i["status"], "overdue_days": i["overdue_days"]})
    owners = sorted(people.values(), key=lambda p: (-len(p["overdue"]) - sum(len(w) for w in p["weeks"]), p["owner"]["display_name"]))
    return {"today": now, "weeks": week_list, "owners": owners,
            "max": max([len(w) for p in owners for w in p["weeks"]] or [0])}

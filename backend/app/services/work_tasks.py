"""工作派工（P105）。

- 狀態在讀取時計算：工作有交付項目或圖面（不含「僅參考」）時由圖面推算，沒有時才看人工回報
- 連結時已發行的圖面視為要改版：連結之後再發行才算完成
- 派工：「專案與進度」可管理的人派所有專案，專案負責人派自己的專案，其他人只能建立自己的工作
- 前置工作沒完成只提醒，不擋；改日期時試算受影響的後續工作，由使用者決定要不要一起順延
- 業務需求單（P109）派出的工作：退回時重新開啟並寫上原因；不能直接取消或刪除，要到需求單處理
- 進度與工作量不用填權重：依預估工時加權，沒填的以 DEFAULT_HOURS 計
"""

import math
from collections import Counter, defaultdict
from datetime import date, timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    Deliverable,
    DocState,
    Document,
    Project,
    ProjectMilestone,
    ReviewItem,
    ReviewRequest,
    ReviewStatus,
    Role,
    SalesFile,
    SalesRequest,
    TimesheetEntry,
    User,
    WorkTask,
    WorkTaskDocument,
    WorkTaskFile,
    WorkTaskTemplate,
    utcnow,
)
from app.services import audit, deliverables, permissions, project_status, reports, workcal
from app.services.notify import notify
from app.services.work_error import TaskError

STATUSES = ["not_started", "in_progress", "in_review", "done", "cancelled"]
STATUS_LABEL = {"not_started": "未開始", "in_progress": "進行中", "in_review": "待審查", "done": "已完成", "cancelled": "已取消"}
CLOSED = ("done", "cancelled")
PRIORITIES = {"high": "優先", "normal": "一般", "low": "可延後"}
DEFAULT_HOURS = 8.0  # 沒填預估工時的工作以幾小時計
FREE_RATIO = 0.5  # 排定時數低於當週可用時數的這個比例標示「有空」
STUCK_REVIEW_DAYS = 3  # 送審超過幾個工作天沒簽算卡住


def today() -> date:
    return deliverables.today()


# ---------------------------------------------------------------- 權限


def _editor(user: User) -> bool:
    return user.role != Role.viewer and permissions.can(user, "projects", "edit")


def is_manager(user: User) -> bool:
    """看得到全部工作與總覽的人。唯讀角色也可以（只看不改）。"""
    return permissions.can(user, "projects", "manage")


def can_assign(user: User, project: Project | None, owner_id: int | None = None) -> bool:
    """能不能派工給 owner_id；owner_id 省略時問「能不能派給別人」。"""
    if owner_id is not None and owner_id == user.id:
        return project is None or _editor(user)
    return _editor(user) and (is_manager(user) or (project is not None and project.owner_id == user.id))


def can_edit(user: User, t: WorkTask) -> bool:
    """修改內容、日期、負責人與刪除：派工的人。自己建立給自己的工作也算。"""
    if t.assigned_by_id == user.id and (t.project_id is None or t.owner_id == user.id):
        return t.project_id is None or _editor(user)
    return can_assign(user, t.project)


def is_member(user: User, t: WorkTask) -> bool:
    return t.owner_id == user.id or any(m.id == user.id for m in t.members)


def can_report(user: User, t: WorkTask) -> bool:
    """回報開始、完成、卡住：負責人、協作者與派工的人；職務只有「可看」也能回報自己的工作。"""
    return is_member(user, t) or can_edit(user, t)


def can_link(user: User, t: WorkTask) -> bool:
    return can_edit(user, t) or (is_member(user, t) and _editor(user))


def can_view(user: User, t: WorkTask) -> bool:
    return t.project_id is not None or is_member(user, t) or t.assigned_by_id == user.id or is_manager(user)


# ---------------------------------------------------------------- 讀取


def _load_options():
    return (
        selectinload(WorkTask.owner),
        selectinload(WorkTask.assigned_by),
        selectinload(WorkTask.project),
        selectinload(WorkTask.members),
        selectinload(WorkTask.depends_on),
        selectinload(WorkTask.files).selectinload(WorkTaskFile.by),
        selectinload(WorkTask.request).options(selectinload(SalesRequest.requester), selectinload(SalesRequest.files).selectinload(SalesFile.by)),
        selectinload(WorkTask.documents).selectinload(WorkTaskDocument.document).options(
            selectinload(Document.versions), selectinload(Document.checkout)),
        selectinload(WorkTask.deliverables).selectinload(Deliverable.document).selectinload(Document.versions),
    )


def load(db: Session, *where) -> list[WorkTask]:
    rows = list(db.scalars(select(WorkTask).where(*where).options(*_load_options()).order_by(WorkTask.id)).all())
    deliverables.link_documents(db, [d for t in rows for d in t.deliverables])
    return rows


def get(db: Session, user: User, tid: int) -> WorkTask:
    rows = load(db, WorkTask.id == tid)
    if not rows or not can_view(user, rows[0]):
        raise TaskError(404, "找不到這項工作")
    return rows[0]


def visible(user: User):
    """清單查詢條件：不屬於專案的工作只有相關的人與主管看得到。"""
    if is_manager(user):
        return True
    return or_(WorkTask.project_id.is_not(None), WorkTask.owner_id == user.id, WorkTask.assigned_by_id == user.id,
               WorkTask.members.any(User.id == user.id))


def mine(user: User):
    return or_(WorkTask.owner_id == user.id, WorkTask.members.any(User.id == user.id))


# ---------------------------------------------------------------- 狀態


def _doc_unit(link: WorkTaskDocument) -> dict | None:
    """一張圖面的進度；僅參考或沒發行就作廢的不算。"""
    doc, base = link.document, link.baseline_version_id or 0
    if link.reference:
        return None
    done = next((v for v in doc.versions if v.released_at and v.id > base), None)
    if done:
        return {"status": "done", "done_on": reports.local(done.released_at).date()}
    if doc.state == DocState.obsolete:
        return None
    if doc.state == DocState.in_review:
        st = "in_review"
    elif doc.checkout or any(v.id > base for v in doc.versions):
        st = "in_work"
    else:
        st = "not_started"
    return {"status": st, "done_on": None}


def _units(t: WorkTask) -> list[dict]:
    out, docs = [], set()
    for d in t.deliverables:
        s = deliverables.status_of(d)
        if d.document_id:
            docs.add(d.document_id)
        if s["status"] != "waived":
            out.append(s)
    for link in t.documents:
        if link.document_id not in docs and (u := _doc_unit(link)):
            out.append(u)
    return out


def state_of(t: WorkTask, now: date | None = None) -> dict:
    now = now or today()
    units = _units(t)
    n, done = len(units), sum(u["status"] == "done" for u in units)
    done_on = None
    if t.status == "cancelled":
        st = "cancelled"
    elif n:
        kinds = {u["status"] for u in units}
        if done == n:
            st, done_on = "done", max(u["done_on"] for u in units)
        elif kinds - {"done"} == {"in_review"}:
            st = "in_review"
        elif kinds != {"not_started"} or t.status == "in_progress":
            st = "in_progress"
        else:
            st = "not_started"
    else:
        st = t.status
        if st == "done" and t.completed_at:
            done_on = reports.local(t.completed_at).date()
    if t.rework and st == "done":  # 業務退回：圖面都發行了也還沒結束，負責人重新按完成才算
        st, done_on, n = "in_progress", None, n + 1
    is_open = st not in CLOSED
    live = is_open and project_status.is_live(t.project)  # 專案暫停時不催、不算逾期
    overdue = live and t.due_date is not None and t.due_date < now
    return {
        "status": st,
        "done_on": done_on,
        "overdue": overdue,
        "overdue_days": (now - t.due_date).days if overdue else 0,
        "late": st == "done" and t.due_date is not None and done_on is not None and done_on > t.due_date,
        "days_left": (t.due_date - now).days if t.due_date and live else None,
        "units": len(units),
        "units_done": done,
        "progress": 1.0 if st == "done" else (done / n if n else 0.0),
        "blocked": t.blocked if is_open else "",
        "rework": t.rework if is_open else "",
    }


def _u(u: User | None) -> dict | None:
    return {"id": u.id, "display_name": u.display_name} if u else None


def brief(t: WorkTask, now: date | None = None) -> dict:
    return {
        "id": t.id,
        "title": t.title,
        "stage": t.stage,
        "project": {"id": t.project.id, "code": t.project.code, "name": t.project.name, "status": t.project.status} if t.project else None,
        "owner": _u(t.owner),
        "start_date": t.start_date,
        "due_date": t.due_date,
        "hours": t.hours,
        "priority": t.priority,
        **state_of(t, now),
    }


def _doc_out(doc: Document) -> dict:
    return {"id": doc.id, "number": doc.full_number, "title": doc.title, "doc_type": doc.doc_type.value, "state": doc.state.value,
            "revision": doc.revision, "checked_out_by": doc.checkout.user.display_name if doc.checkout else None}


def _request_out(r: SalesRequest | None, user: User) -> dict | None:
    """業務需求單的來源；附件讓負責的組員直接看。"""
    if r is None:
        return None
    from app.services import sales_common

    show = permissions.can(user, "sales")
    return {"id": r.id, "number": r.number, "kind": r.kind, "customer": r.customer, "status": r.status, "requester": _u(r.requester),
            "wanted_on": r.wanted_on, "visible": show, "files": [sales_common.file_out(f, False) for f in r.files] if show else []}


def out(t: WorkTask, user: User, now: date | None = None) -> dict:
    from app.services import task_files

    show_docs = permissions.can(user, "documents")
    waiting = [d for d in t.depends_on if state_of(d, now)["status"] not in CLOSED]
    data = brief(t, now)
    return {
        **data,
        "note": t.note,
        "assigned_by": _u(t.assigned_by),
        "members": [_u(m) for m in t.members],
        "depends_on": [{"id": d.id, "title": d.title, "status": state_of(d, now)["status"], "due_date": d.due_date} for d in t.depends_on],
        "waiting_for": [d.title for d in waiting] if data["status"] not in CLOSED else [],
        "documents": [
            {**(_doc_out(x.document) if show_docs else {"id": x.document_id, "number": "", "title": "（沒有圖面查看權限）"}),
             "link_id": x.id, "reference": x.reference, "revise": x.baseline_version_id is not None,
             "unit_status": (_doc_unit(x) or {}).get("status")}
            for x in t.documents
        ],
        "deliverables": [
            {"id": d.id, "title": d.title, "doc_number": d.doc_number, "document": _doc_out(d.document) if d.document and show_docs else None,
             "status": deliverables.status_of(d, now)["status"]}
            for d in t.deliverables
        ],
        "files": [task_files.out(f, user, t) for f in t.files],
        "request": _request_out(t.request, user),
        "can_edit": can_edit(user, t),
        "can_report": can_report(user, t),
        "can_link": can_link(user, t),
        "updated_at": t.updated_at,
    }


# ---------------------------------------------------------------- 新增與修改


def _link(t: WorkTask) -> str:
    return f"/tasks?task={t.id}"


def _label(t: WorkTask) -> str:
    return f"{t.project.code + '｜' if t.project else ''}{t.title}"


def _person(db: Session, uid: int, what: str = "負責人") -> User:
    u = db.get(User, uid)
    if u is None or not u.is_active:
        raise TaskError(404, f"找不到{what}")
    if not permissions.can(u, "projects"):
        raise TaskError(422, f"{u.display_name} 的職務看不到「專案與進度」，請管理員先調整職務權限")
    return u


def _would_cycle(t: WorkTask, preds: list[WorkTask]) -> bool:
    stack, seen = list(preds), set()
    while stack:
        p = stack.pop()
        if p is t or p.id == t.id:
            return True
        if p.id not in seen:
            seen.add(p.id)
            stack.extend(p.depends_on)
    return False


def _ensure_stage(db: Session, project: Project | None, name: str, user: User) -> str:
    """工作用到、還沒建立的階段直接建立，和交付清單共用同一套階段。"""
    from app.services import schedule

    name = (name or "").strip()
    if project and name and all(m.name != name for m in schedule.milestones(db, project.id)):
        schedule.create_milestone(db, project, user, {"name": name})
    return name


FIELDS = ("title", "note", "start_date", "due_date", "hours", "priority")


def apply(db: Session, t: WorkTask, user: User, data: dict) -> None:
    """套用欄位（呼叫端先檢查 can_edit／can_assign）。"""
    start, due = data.get("start_date", t.start_date), data.get("due_date", t.due_date)
    if start and due and start > due:
        raise TaskError(422, f"開始日 {start} 不能晚於完成日 {due}")
    if data.get("priority", "normal") not in PRIORITIES:
        raise TaskError(422, "沒有這個優先度")
    old = (t.due_date, t.owner_id)
    for k in FIELDS:
        if k in data:
            setattr(t, k, data[k])
    if "owner_id" in data and data["owner_id"] != t.owner_id:
        t.owner = _person(db, data["owner_id"])
        t.owner_id = t.owner.id
    if "member_ids" in data:
        have = {m.id for m in t.members}
        t.members = [m if (m := db.get(User, i)) and i in have else _person(db, i, "協作者")
                     for i in dict.fromkeys(data["member_ids"]) if i != t.owner_id]
    if "stage" in data:
        t.stage = _ensure_stage(db, t.project, data["stage"], user)
    if "depends_on_ids" in data:
        preds = list(db.scalars(select(WorkTask).where(WorkTask.id.in_(data["depends_on_ids"]))).all()) if data["depends_on_ids"] else []
        if len(preds) != len(set(data["depends_on_ids"])) or any(p.project_id != t.project_id or not can_view(user, p) for p in preds):
            raise TaskError(422, "前置工作必須是同一個專案的工作")
        if t.id and _would_cycle(t, preds):
            raise TaskError(422, "前置工作互相等待，會形成循環")
        t.depends_on = preds
    if (t.due_date, t.owner_id) != old:
        t.reminded_stage, t.reminded_on = "", None


def create(db: Session, user: User, data: dict, quiet: bool = False) -> WorkTask:
    project = None
    if data.get("project_id") is not None:
        project = db.get(Project, data["project_id"])
        if project is None:
            raise TaskError(404, "找不到專案")
        project_status.check_open(project)
    owner_id = data.get("owner_id") or user.id
    if not can_assign(user, project, owner_id):
        raise TaskError(403, "只有主管與專案負責人可以派工給別人" if owner_id != user.id else "你的職務不能在專案裡建立工作")
    if data.get("member_ids") and not can_assign(user, project):
        raise TaskError(403, "只有主管與專案負責人可以指定協作者")
    owner = _person(db, owner_id)
    t = WorkTask(project=project, project_id=project.id if project else None, owner=owner, owner_id=owner.id, assigned_by=user,
                 assigned_by_id=user.id, title="", status="not_started", blocked="", stage="", note="", priority="normal")
    db.add(t)
    with db.no_autoflush:
        apply(db, t, user, {k: v for k, v in data.items() if k not in ("project_id", "owner_id")})
    db.flush()
    audit.log(db, user, "task_create", "work_task", t.id, title=t.title, project_id=t.project_id, owner=owner.display_name,
              due_date=str(t.due_date or ""))
    if not quiet:
        _notify_assigned(db, user, [t])
    return t


def _notify_assigned(db: Session, user: User, tasks: list[WorkTask]) -> None:
    by_owner: dict[int, list[WorkTask]] = defaultdict(list)
    for t in tasks:
        by_owner[t.owner_id].append(t)
        notify(db, [m for m in t.members if m.id != t.owner_id], f"你是新工作的協作者：{_label(t)}",
               f"負責人 {t.owner.display_name}，完成日 {t.due_date or '未定'}。", _link(t), exclude=user)
    for ts in by_owner.values():
        if len(ts) == 1:
            t = ts[0]
            notify(db, [t.owner], f"{user.display_name} 指派工作給你：{_label(t)}",
                   f"完成日 {t.due_date or '未定'}。{t.note}", _link(t), exclude=user)
        else:
            lines = "\n".join(f"・{t.title}（完成日 {t.due_date or '未定'}）" for t in ts)
            notify(db, [ts[0].owner], f"{user.display_name} 指派 {len(ts)} 項工作給你", lines, "/tasks", exclude=user)


def update(db: Session, t: WorkTask, user: User, data: dict) -> None:
    if not can_edit(user, t):
        raise TaskError(403, "只有派工的人可以修改這項工作；要改日期或負責人請找主管或專案負責人")
    if "project_id" in data and data["project_id"] != t.project_id:
        if t.deliverables or t.depends_on or t.successors:
            raise TaskError(409, "這項工作已有交付項目或前後關係，不能換專案")
        p = db.get(Project, data["project_id"]) if data["project_id"] is not None else None
        if data["project_id"] is not None and p is None:
            raise TaskError(404, "找不到專案")
        project_status.check_open(p)
        if not can_assign(user, p, data.get("owner_id", t.owner_id)):
            raise TaskError(403, "你不能把工作移到這個專案")
        t.project, t.project_id = p, p.id if p else None
        t.stage = ""
    new_owner = data.get("owner_id", t.owner_id)
    others = set(data.get("member_ids", [])) - {m.id for m in t.members}
    if (new_owner != t.owner_id and not can_assign(user, t.project, new_owner)) or (others and not can_assign(user, t.project)):
        raise TaskError(403, "只有主管與專案負責人可以派工給別人")
    before = {"owner": t.owner.display_name, "start_date": str(t.start_date or ""), "due_date": str(t.due_date or ""), "title": t.title}
    old_owner, old_due, had = t.owner, t.due_date, {m.id for m in t.members}
    apply(db, t, user, data)
    db.flush()
    if t.request:
        from app.services import sales_requests

        sales_requests.on_reschedule(db, t, user, data.get("reason") or "")
    after = {"owner": t.owner.display_name, "start_date": str(t.start_date or ""), "due_date": str(t.due_date or ""), "title": t.title}
    audit.log(db, user, "task_update", "work_task", t.id, title=t.title, before=before, after=after, reason=data.get("reason") or "")
    if t.owner_id != old_owner.id:
        _notify_assigned(db, user, [t])
        notify(db, [old_owner], f"工作已改由 {t.owner.display_name} 負責：{_label(t)}", "", _link(t), exclude=user)
    else:
        if t.due_date != old_due:
            notify(db, [t.owner], f"工作完成日改為 {t.due_date or '未定'}：{_label(t)}", data.get("reason") or "", _link(t), exclude=user)
        notify(db, [m for m in t.members if m.id not in had], f"你是新工作的協作者：{_label(t)}",
               f"負責人 {t.owner.display_name}，完成日 {t.due_date or '未定'}。", _link(t), exclude=user)


def _from_request(t: WorkTask) -> None:
    if t.request and t.request.status not in ("closed", "cancelled"):
        raise TaskError(409, f"這項工作來自業務需求單 {t.request.number}，請到需求單取消，業務才會收到通知")


def delete(db: Session, t: WorkTask, user: User) -> None:
    if not can_edit(user, t):
        raise TaskError(403, "只有派工的人可以刪除這項工作")
    if t.request:
        raise TaskError(409, f"這項工作來自業務需求單 {t.request.number}，不能刪除")
    if db.scalar(select(TimesheetEntry.id).where(TimesheetEntry.task_id == t.id).limit(1)):
        raise TaskError(409, "這項工作已經有人填工時，不能刪除，請改用「取消」")
    for d in list(t.deliverables):
        d.task_id = None
    audit.log(db, user, "task_delete", "work_task", t.id, title=t.title, project_id=t.project_id)
    t.successors = []
    t.depends_on = []
    t.members = []
    db.flush()
    db.expire(t, ["deliverables"])
    db.delete(t)
    db.flush()


# ---------------------------------------------------------------- 回報與連結


def report(db: Session, t: WorkTask, user: User, action: str, text: str = "") -> None:
    st = state_of(t)
    text = text.strip()
    manage = action in ("cancel", "restore")
    if not (can_edit(user, t) if manage else can_report(user, t)):
        raise TaskError(403, "只有派工的人可以取消工作" if manage else "這不是你的工作")
    if action == "start":
        if st["status"] != "not_started":
            raise TaskError(409, f"這項工作已經是「{STATUS_LABEL[st['status']]}」")
        t.status = "in_progress"
    elif action == "done":
        if st["status"] in CLOSED:
            raise TaskError(409, f"這項工作已經是「{STATUS_LABEL[st['status']]}」")
        if st["units"] > st["units_done"]:
            raise TaskError(409, f"還有 {st['units'] - st['units_done']} 張圖面沒發行，全部發行後會自動完成")
        t.status, t.rework = "done", ""
    elif action == "reopen":
        if st["status"] != "done":
            raise TaskError(409, "只有已完成的工作可以重新開啟")
        if st["units"]:
            raise TaskError(409, "圖面已全部發行，要改版請另開一項工作")
        t.status, t.completed_at = "in_progress", None
        t.reminded_stage, t.reminded_on = "", None
    elif action == "block":
        if st["status"] in CLOSED:
            raise TaskError(409, "已結束的工作不能回報卡住")
        if not text:
            raise TaskError(422, "請寫卡住的原因")
        t.blocked, t.blocked_at = text, utcnow()
        notify(db, [t.assigned_by, t.project.owner if t.project else None], f"工作卡住：{_label(t)}",
               f"{user.display_name}：{text}", _link(t), exclude=user)
    elif action == "unblock":
        if not t.blocked:
            raise TaskError(409, "這項工作沒有卡住")
        t.blocked, t.blocked_at = "", None
    elif action == "cancel":
        if st["status"] in CLOSED:
            raise TaskError(409, f"這項工作已經是「{STATUS_LABEL[st['status']]}」")
        _from_request(t)
        t.status = "cancelled"
        notify(db, [t.owner, *t.members], f"工作已取消：{_label(t)}", text, _link(t), exclude=user)
    elif action == "restore":
        if t.status != "cancelled":
            raise TaskError(409, "這項工作沒有取消")
        if t.request and t.request.status == "cancelled":
            raise TaskError(409, f"業務需求單 {t.request.number} 已取消，請業務重新開單")
        t.status = "not_started"
    else:
        raise TaskError(422, "沒有這個動作")
    audit.log(db, user, f"task_{action}", "work_task", t.id, title=t.title, text=text)
    settle(db, t, user)
    db.flush()


def rework(db: Session, t: WorkTask, user: User, text: str) -> None:
    """業務退回（需求單呼叫）：工作重新開啟並寫上原因；圖面已發行的也一樣，由負責人決定要不要改版。"""
    if t.status == "cancelled":
        raise TaskError(409, "這項工作已取消，請重新開需求單")
    t.status, t.rework, t.completed_at = "in_progress", text, None
    t.reminded_stage, t.reminded_on = "", None
    audit.log(db, user, "task_rework", "work_task", t.id, title=t.title, text=text)
    db.flush()


def withdraw(db: Session, t: WorkTask, user: User, text: str) -> None:
    """需求單取消時一起取消工作（呼叫端已檢查權限）。"""
    t.status = "cancelled"
    audit.log(db, user, "task_cancel", "work_task", t.id, title=t.title, text=text)
    notify(db, [t.owner, *t.members], f"工作已取消：{_label(t)}", text, _link(t), exclude=user)
    db.flush()


def settle(db: Session, t: WorkTask, user: User) -> None:
    """依目前狀態記下完成時間；第一次完成時通知派工人與接下來可以開始的人。需求單跟著更新。"""
    _settle(db, t, user)
    if t.request:
        from app.services import sales_requests

        sales_requests.on_task(db, t, user)


def _settle(db: Session, t: WorkTask, user: User) -> None:
    if state_of(t)["status"] != "done":
        t.completed_at = None
        return
    if t.completed_at is not None:
        return
    t.completed_at = utcnow()
    auto = bool(_units(t))
    audit.log(db, user, "task_completed", "work_task", t.id, title=t.title, auto=auto)
    notify(db, [t.assigned_by, *([t.owner] if auto else [])], f"工作已完成：{_label(t)}",
           "連結的圖面已全部發行，系統自動完成。" if auto else f"{user.display_name} 回報完成。", _link(t), exclude=user)
    for s in t.successors:
        if state_of(s)["status"] == "not_started" and all(state_of(p)["status"] in CLOSED for p in s.depends_on):
            notify(db, [s.owner], f"前置工作已完成，可以開始：{_label(s)}", f"完成日 {s.due_date or '未定'}。", _link(s), exclude=user)


def link_document(db: Session, t: WorkTask, user: User, document_id: int, reference: bool = False) -> None:
    if not can_link(user, t):
        raise TaskError(403, "只有負責人、協作者與派工的人可以連結圖面")
    if not permissions.can(user, "documents"):
        raise TaskError(403, "你的職務沒有「圖面與文件」的查看權限")
    if t.status == "cancelled":
        raise TaskError(409, "已取消的工作不能連結圖面")
    doc = db.get(Document, document_id)
    if doc is None:
        raise TaskError(404, "找不到圖面")
    if any(x.document_id == doc.id for x in t.documents) or any(d.document_id == doc.id for d in t.deliverables):
        raise TaskError(409, f"{doc.full_number} 已經連結在這項工作")
    if doc.state == DocState.obsolete and not reference:
        raise TaskError(409, f"{doc.full_number} 已作廢，只能連結成「僅參考」")
    base = doc.latest_released_version
    t.documents.append(WorkTaskDocument(document=doc, baseline_version_id=base.id if base else None, reference=reference))
    _relinked(db, t, user, "task_link", doc.full_number)


def _relinked(db: Session, t: WorkTask, user: User, action: str, number: str) -> None:
    if t.status == "done" and _units(t):  # 原本人工完成，現在改由圖面決定
        t.status = "in_progress"
    db.flush()
    audit.log(db, user, action, "work_task", t.id, title=t.title, number=number)
    settle(db, t, user)


def _find_link(t: WorkTask, link_id: int) -> WorkTaskDocument:
    x = next((x for x in t.documents if x.id == link_id), None)
    if x is None:
        raise TaskError(404, "找不到這筆連結")
    return x


def set_reference(db: Session, t: WorkTask, user: User, link_id: int, reference: bool) -> None:
    if not can_link(user, t):
        raise TaskError(403, "你不能修改這項工作的圖面")
    x = _find_link(t, link_id)
    x.reference = reference
    _relinked(db, t, user, "task_link_update", x.document.full_number)


def unlink_document(db: Session, t: WorkTask, user: User, link_id: int) -> None:
    if not can_link(user, t):
        raise TaskError(403, "你不能修改這項工作的圖面")
    x = _find_link(t, link_id)
    t.documents.remove(x)
    _relinked(db, t, user, "task_unlink", x.document.full_number)


def set_deliverables(db: Session, t: WorkTask, user: User, ids: list[int]) -> None:
    """指定這項工作底下的交付項目（整份取代）。"""
    if not can_link(user, t):
        raise TaskError(403, "你不能修改這項工作的交付項目")
    if t.project_id is None and ids:
        raise TaskError(422, "不屬於專案的工作沒有交付項目")
    rows = list(db.scalars(select(Deliverable).where(Deliverable.id.in_(ids))).all()) if ids else []
    if len(rows) != len(set(ids)) or any(d.project_id != t.project_id for d in rows):
        raise TaskError(422, "交付項目必須屬於同一個專案")
    taken = [d for d in rows if d.task_id not in (None, t.id)]
    if taken:
        raise TaskError(409, f"「{taken[0].title}」已經歸在別的工作")
    t.deliverables = rows
    deliverables.link_documents(db, rows)
    _relinked(db, t, user, "task_deliverables", "、".join(d.title for d in rows)[:200])


def for_document(db: Session, doc_id: int) -> list[WorkTask]:
    ids = set(db.scalars(select(WorkTaskDocument.task_id).where(WorkTaskDocument.document_id == doc_id)).all())
    ids |= set(db.scalars(select(Deliverable.task_id).where(Deliverable.document_id == doc_id, Deliverable.task_id.is_not(None))).all())
    return load(db, WorkTask.id.in_(ids)) if ids else []


def on_released(db: Session, doc: Document, user: User) -> None:
    """圖面發行後（versioning.release 呼叫）：記下完成時間並通知。"""
    if doc.doc_number:  # 依編號連結的交付項目可能還沒有人開過清單，先連起來
        waiting = db.scalars(select(Deliverable).where(Deliverable.task_id.is_not(None), Deliverable.document_id.is_(None),
                                                       Deliverable.doc_number.in_({doc.doc_number, doc.full_number}))).all()
        deliverables.link_documents(db, list(waiting))
    for t in for_document(db, doc.id):
        if t.status != "cancelled":
            settle(db, t, user)


# ---------------------------------------------------------------- 改日期與順延


def _shift_plan(t: WorkTask, start: date | None, due: date | None, cal: workcal.Calendar) -> list[dict]:
    """改成新日期後，哪些後續工作要順延。依序往後推，每項算出建議日期。"""
    old_end, end_ = t.due_date or t.start_date, due or start
    if end_ is None or (old_end is not None and end_ <= old_end):
        return []  # 沒有往後延，不影響後續工作
    new_end = {t.id: end_}
    order, plan = [t], {}
    indeg: Counter = Counter()
    reach, stack = {t.id: t}, [t]
    while stack:
        for s in stack.pop().successors:
            indeg[s.id] += 1
            if s.id not in reach:
                reach[s.id] = s
                stack.append(s)
    while order:
        p = order.pop(0)
        for s in p.successors:
            indeg[s.id] -= 1
            if indeg[s.id]:
                continue
            order.append(s)
            end = s.due_date or s.start_date
            new_end[s.id] = end
            if state_of(s)["status"] in CLOSED or end is None:
                continue
            # 只看這次改動影響到的前置工作；原本就排在前置之前的重疊，其他前置不去動它
            ends = [new_end[q.id] for q in s.depends_on if q.id in new_end and new_end[q.id] is not None
                    and (q.id == t.id or q.id in plan)]
            if not ends:
                continue
            need = cal.next_workday(max(ends))
            cur = s.start_date or s.due_date
            if cur >= need:
                continue
            n = max(1, cal.workdays_between(cur, need))
            ns = cal.add_workdays(s.start_date, n) if s.start_date else None
            nd = cal.add_workdays(s.due_date, n) if s.due_date else None
            plan[s.id] = {"id": s.id, "title": s.title, "owner": _u(s.owner), "start_date": s.start_date, "due_date": s.due_date,
                          "new_start": ns, "new_due": nd, "days": n}
            new_end[s.id] = nd or ns
    return list(plan.values())


def reschedule(db: Session, t: WorkTask, user: User, start: date | None, due: date | None, mode: str, reason: str = "") -> list[dict]:
    """mode：preview 只試算；only 只改這一項；cascade 後續工作一起順延。回傳受影響的後續工作。"""
    if not can_edit(user, t):
        raise TaskError(403, "只有派工的人可以改日期，請找主管或專案負責人")
    if start and due and start > due:
        raise TaskError(422, f"開始日 {start} 不能晚於完成日 {due}")
    if state_of(t)["status"] in CLOSED:
        raise TaskError(409, "已結束的工作不能改日期")
    plan = _shift_plan(t, start, due, workcal.load(db))
    if mode == "preview":
        return plan
    if mode == "cascade" and plan and not can_assign(user, t.project):
        raise TaskError(403, "後續工作由別人安排，請選「只改這一項」，再請主管或專案負責人調整")
    update(db, t, user, {"start_date": start, "due_date": due, "reason": reason})
    if mode == "cascade":
        by_id = {s.id: s for s in load(db, WorkTask.id.in_([p["id"] for p in plan]))} if plan else {}
        for p in plan:
            update(db, by_id[p["id"]], user, {"start_date": p["new_start"], "due_date": p["new_due"],
                                              "reason": reason or f"配合前置工作「{t.title}」順延"})
    return plan


# ---------------------------------------------------------------- 範本


def clean_items(items: list[dict]) -> list[dict]:
    out_, seen = [], set()
    for i in items:
        name, stage = (i.get("name") or "").strip(), (i.get("stage") or "").strip()
        if not name:
            raise TaskError(422, "工作名稱不能空白")
        if (stage, name) in seen:
            raise TaskError(422, f"「{name}」重複了")
        seen.add((stage, name))
        out_.append({"stage": stage, "name": name, "note": (i.get("note") or "").strip(), "hours": i.get("hours")})
    if not out_:
        raise TaskError(422, "至少要有一項工作")
    return out_


def template_out(x: WorkTaskTemplate) -> dict:
    return {"id": x.id, "name": x.name, "description": x.description, "items": x.items}


def bulk_create(db: Session, user: User, project: Project, items: list[dict]) -> tuple[list[WorkTask], int]:
    """一次建立多項工作（帶入範本）；同階段同名稱已經存在的略過。回傳（新工作, 略過數）。"""
    if not can_assign(user, project):
        raise TaskError(403, "只有主管與專案負責人可以帶入工作範本")
    have = {(a, b) for a, b in db.execute(select(WorkTask.stage, WorkTask.title).where(WorkTask.project_id == project.id))}
    made, skipped = [], 0
    for i in items:
        key = ((i.get("stage") or "").strip(), i["title"].strip())
        if key in have:
            skipped += 1
            continue
        have.add(key)
        made.append(create(db, user, {**i, "title": key[1], "project_id": project.id}, quiet=True))
    _notify_assigned(db, user, made)
    return made, skipped


# ---------------------------------------------------------------- 首頁與提醒


def for_user(db: Session, user: User, limit: int = 10) -> tuple[int, int, list[dict]]:
    """首頁：我負責或協作、還沒結束的工作（逾期在前，再依完成日）。回傳（數量, 逾期數, 前 limit 筆）。"""
    now = today()
    rows = [i for i in (brief(t, now) for t in load(db, mine(user), WorkTask.status.not_in(CLOSED))
                        if project_status.is_live(t.project)) if i["status"] not in CLOSED]
    rows.sort(key=lambda i: (not i["overdue"], i["due_date"] or date.max, i["id"]))
    return len(rows), sum(i["overdue"] for i in rows), rows[:limit]


def reminds(t: WorkTask | None, owner_id: int | None, now: date) -> bool:
    """這項工作自己會提醒負責人：底下同一個人負責的交付項目就不再另外提醒。"""
    return t is not None and t.owner_id == owner_id and t.due_date is not None and state_of(t, now)["status"] not in CLOSED


def send_reminders(db: Session, now: date | None = None) -> dict:
    """到期前、逾期各提醒一次，之後每 7 天彙整一次（規則和交付項目相同；呼叫端負責 commit）。"""
    from app.config import get_settings

    now = now or today()
    remind_days = get_settings().deliverable_remind_days
    stats: Counter = Counter()
    weekly: dict[int, list[WorkTask]] = defaultdict(list)
    rows = load(db, WorkTask.due_date <= now + timedelta(days=remind_days), WorkTask.status.not_in(CLOSED))
    for t in rows:
        st = state_of(t, now)
        if st["status"] in CLOSED or not project_status.is_live(t.project):
            continue
        left = (t.due_date - now).days
        if left >= 0 and t.reminded_stage == "":
            when = "今天" if left == 0 else f"{left} 天後（{t.due_date}）"
            notify(db, [t.owner], f"工作{when}到期：{_label(t)}", f"目前{STATUS_LABEL[st['status']]}。", _link(t))
            t.reminded_stage, t.reminded_on = "due_soon", now
            stats["due_soon"] += 1
        elif left < 0 and t.reminded_stage in ("", "due_soon"):
            notify(db, [t.owner], f"工作已逾期：{_label(t)}", f"完成日 {t.due_date}，已逾期 {-left} 天，目前{STATUS_LABEL[st['status']]}。", _link(t))
            t.reminded_stage, t.reminded_on = "overdue", now
            stats["overdue"] += 1
        elif left < 0 and t.reminded_on is not None and (now - t.reminded_on).days >= deliverables.WEEKLY:
            weekly[t.owner_id].append(t)
    for ts in weekly.values():
        lines = "\n".join(f"・{_label(t)}（完成日 {t.due_date}，逾期 {(now - t.due_date).days} 天）" for t in ts)
        notify(db, [ts[0].owner], f"你有 {len(ts)} 項工作逾期", lines, "/tasks")
        for t in ts:
            t.reminded_stage, t.reminded_on = "overdue_weekly", now
        stats["weekly"] += 1
    db.flush()
    return {f"tasks_{k}": stats[k] for k in ("due_soon", "overdue", "weekly")}


# ---------------------------------------------------------------- 專案進度與主管總覽


def _deliverable_brief(d: Deliverable, now: date) -> dict:
    s = deliverables.status_of(d, now)
    return {
        "kind": "deliverable", "id": d.id, "title": f"{d.doc_number + ' ' if d.doc_number else ''}{d.title}", "stage": d.milestone,
        "project": {"id": d.project.id, "code": d.project.code, "name": d.project.name, "status": d.project.status}, "owner": _u(d.owner),
        "start_date": d.start_date, "due_date": d.due_date, "hours": None, "priority": "normal", "blocked": "",
        "progress": 1.0 if s["status"] == "done" else 0.0,
        **s, "status": "in_progress" if s["status"] == "in_work" else s["status"],
    }


def loose_deliverables(db: Session, tasks: list[WorkTask], project_ids: list[int] | None = None) -> list[Deliverable]:
    """沒有歸在工作底下的交付項目。圖面已經直接連在同專案工作上的也不算，避免重複計算。"""
    linked = {(t.project_id, x.document_id) for t in tasks for x in t.documents if not x.reference}
    stmt = select(Deliverable).where(Deliverable.task_id.is_(None), Deliverable.waived.is_(False)).options(
        selectinload(Deliverable.owner), selectinload(Deliverable.project),
        selectinload(Deliverable.document).selectinload(Document.versions))
    if project_ids is not None:
        stmt = stmt.where(Deliverable.project_id.in_(project_ids))
    rows = list(db.scalars(stmt.order_by(Deliverable.id)).all())
    deliverables.link_documents(db, rows)
    return [d for d in rows if d.document_id is None or (d.project_id, d.document_id) not in linked]


def _weight(i: dict) -> float:
    return DEFAULT_HOURS if i["hours"] is None else i["hours"]  # 填 0 的是里程碑，不計進度與工作量


def project_progress(items: list[dict], stages: list[str]) -> dict:
    """items 是同一個專案的工作與交付項目。進度依預估工時加權；目前階段＝第一個還有未完成項目的階段。"""
    active = [i for i in items if i["status"] != "cancelled"]
    total = sum(_weight(i) for i in active)
    open_ = [i for i in active if i["status"] != "done"]
    order = {s: k for k, s in enumerate(stages)}
    stage = min((i["stage"] for i in open_), key=lambda s: order.get(s, 10**6), default="")
    overdue = sum(i["overdue"] for i in active)
    return {
        "total": len(active),
        "done": len(active) - len(open_),
        "progress": round(sum(_weight(i) * i["progress"] for i in active) / total, 3) if total else None,
        "stage": stage,
        "expected_end": max((i["due_date"] for i in open_ if i["due_date"]), default=None),
        "undated": sum(i["due_date"] is None for i in open_),
        "overdue": overdue,
        "blocked": sum(bool(i["blocked"]) for i in active),
        "behind_days": max((i["overdue_days"] for i in active), default=0),
    }


def project_rows(db: Session, projects: list[Project], items: list[dict]) -> list[dict]:
    """有工作或交付項目的專案與進度；落後的排前面，全部完成的排最後。"""
    stages: dict[int, list[str]] = defaultdict(list)
    for m in db.scalars(select(ProjectMilestone).order_by(ProjectMilestone.sort, ProjectMilestone.id)).all():
        stages[m.project_id].append(m.name)
    by_project: dict[int, list[dict]] = defaultdict(list)
    for i in items:
        if i["project"]:
            by_project[i["project"]["id"]].append(i)
    rows = [{"id": p.id, "code": p.code, "name": p.name, "owner": _u(p.owner), **project_progress(by_project[p.id], stages[p.id])}
            for p in projects if by_project[p.id]]
    rows.sort(key=lambda r: (r["done"] == r["total"], -r["overdue"], r["expected_end"] or date.max, r["code"]))
    return rows


def spread_hours(t: dict, first: date, weeks: int, cal: workcal.Calendar) -> list[float]:
    """預估工時平均分到開始日至完成日的工作天，回傳各週時數。沒填開始日的依每天 8 小時往前推。"""
    out_ = [0.0] * weeks
    due = t["due_date"]
    if due is None:
        return out_
    h = _weight(t)
    start = t["start_date"] or cal.add_workdays(due, -(math.ceil(h / 8) - 1))
    days = cal.workdays(start, due) or [due]
    for d in days:
        w = (d - first).days // 7
        if 0 <= w < weeks:
            out_[w] += h / len(days)
    return [round(x, 1) for x in out_]


def _stuck_reviews(db: Session, doc_ids: set[int], now: date, cal: workcal.Calendar) -> dict[int, dict]:
    """審核中的圖面 → 送審日與等了幾個工作天。"""
    if not doc_ids:
        return {}
    rows = db.execute(
        select(ReviewItem.document_id, ReviewRequest.id, ReviewRequest.number, ReviewRequest.created_at)
        .join(ReviewRequest, ReviewItem.request_id == ReviewRequest.id)
        .where(ReviewRequest.status == ReviewStatus.in_progress)
    ).all()
    out_ = {}
    for doc_id, rid, number, created in rows:
        if doc_id in doc_ids:
            on = reports.local(created).date()
            out_[doc_id] = {"id": rid, "number": number, "submitted_on": on, "days": cal.workdays_between(on, now)}
    return out_


def overview(db: Session, user: User, weeks: int = 6) -> dict:
    """主管總覽。主管看全部，專案負責人只看自己的專案。"""
    now = today()
    everything = is_manager(user)
    projects = list(db.scalars(select(Project).options(selectinload(Project.owner)).order_by(Project.code)
                               .where(True if everything else Project.owner_id == user.id)).all())
    if not everything and not projects:
        raise TaskError(403, "主管總覽只有主管與專案負責人可以看")
    cal = workcal.load(db)
    paused = [p for p in projects if p.status == "paused"]
    projects = [p for p in projects if project_status.is_live(p)]
    pids = [p.id for p in projects]
    tasks = load(db, or_(WorkTask.project_id.in_(pids), WorkTask.project_id.is_(None)) if everything else WorkTask.project_id.in_(pids))
    items = [{"kind": "task", **brief(t, now)} for t in tasks]
    items += [_deliverable_brief(d, now) for d in loose_deliverables(db, tasks, pids)]

    # 送審太久沒簽
    docs_of = {t.id: [x.document for x in t.documents if not x.reference] + [d.document for d in t.deliverables if d.document] for t in tasks}
    reviewing = {d.id for ds in docs_of.values() for d in ds if d.state == DocState.in_review}
    reviews = {k: v for k, v in _stuck_reviews(db, reviewing, now, cal).items() if v["days"] > STUCK_REVIEW_DAYS}
    show_review = permissions.can(user, "release")
    for i in items:
        rs = [reviews[d.id] for d in docs_of.get(i["id"], []) if d.id in reviews] if i["kind"] == "task" else []
        i["stuck_review"] = max(rs, key=lambda r: r["days"], default=None)
        if i["stuck_review"] and not show_review:
            i["stuck_review"] = {**i["stuck_review"], "id": None, "number": ""}
    open_ = [i for i in items if i["status"] not in CLOSED]
    attention = [i for i in open_ if i["overdue"] or i["blocked"] or i["stuck_review"]]
    attention.sort(key=lambda i: (not i["blocked"], -i["overdue_days"], i["priority"] != "high", i["id"]))

    rows = project_rows(db, projects, items)

    # 每人工作量（只算負責人）
    first = now - timedelta(days=now.weekday())
    people: dict[int, dict] = {}
    for i in open_:
        if i["owner"] is None:
            continue
        p = people.setdefault(i["owner"]["id"], {
            "owner": i["owner"], "open": 0, "overdue": 0, "unscheduled": 0, "no_hours": 0, "weeks": [0.0] * weeks,
        })
        p["open"] += 1
        p["overdue"] += i["overdue"]
        p["unscheduled"] += i["due_date"] is None
        p["no_hours"] += i["hours"] is None
        p["weeks"] = [round(a + b, 1) for a, b in zip(p["weeks"], spread_hours(i, first, weeks, cal))]
    if everything:  # 手上沒有工作的工程師也列出來，才看得出誰有空
        for u in db.scalars(select(User).where(User.is_active.is_(True), User.role == Role.engineer).options(selectinload(User.groups))).all():
            if u.id not in people and permissions.job_groups(u) and permissions.can(u, "projects", "edit"):
                people[u.id] = {"owner": _u(u), "open": 0, "overdue": 0, "unscheduled": 0, "no_hours": 0, "weeks": [0.0] * weeks}

    capacity = workcal.available_hours(db, cal, people, first, weeks)
    for uid, p in people.items():
        # 請假時數與加班只給主管；專案負責人只看得到「有請假」
        p["capacity"] = [{**c, "on_leave": c["leave"] > 0, **({} if everything else {"leave": None, "overtime": None})} for c in capacity[uid]]

    from app.services import sales_orders

    nxt = first + timedelta(days=7)
    return {
        "today": now,
        "sales": sales_orders.for_overview(db, user) if everything else None,
        "all_projects": everything,
        "attention": attention,
        "projects": rows,
        "paused": [{"id": p.id, "code": p.code, "name": p.name} for p in paused],
        "weeks": [first + timedelta(days=7 * k) for k in range(weeks)],
        "free_ratio": FREE_RATIO,
        "calendar_missing": sorted({first.year, (first + timedelta(days=7 * weeks - 1)).year} - set(workcal.imported_years(db))),
        "default_hours": DEFAULT_HOURS,
        "people": sorted(people.values(), key=lambda p: (-p["weeks"][0], -p["open"], p["owner"]["display_name"])),
        "done_this_week": sorted((i for i in items if i["status"] == "done" and i["done_on"] and first <= i["done_on"] < nxt),
                                 key=lambda i: i["done_on"], reverse=True),
        "due_next_week": sorted((i for i in open_ if i["due_date"] and nxt <= i["due_date"] < nxt + timedelta(days=7)), key=lambda i: i["due_date"]),
        "counts": {"open": len(open_), "overdue": sum(i["overdue"] for i in open_), "blocked": sum(bool(i["blocked"]) for i in open_),
                   "stuck_review": sum(bool(i["stuck_review"]) for i in open_)},
    }

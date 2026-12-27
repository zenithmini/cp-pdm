"""業務需求單（P109）：業務交代設計部的事，派工後就是組員「我的工作」的一項。

待派工 → 進行中 → 待業務確認 → 已結案（另有待補充、已取消）
- 狀態由工作帶回：組員完成工作（或圖面全部發行）就變成待業務確認；主管改了工作的完成日，業務看到的預計完成日跟著改
- 業務說不符合時，原本的工作重新開啟並寫上原因（work_tasks.rework），不另開一項
- 工作不能直接取消或刪除，要到需求單處理，才不會讓業務的需求不見
"""

from collections import Counter
from datetime import date

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import Inquiry, Project, Role, SalesEvent, SalesFile, SalesOrder, SalesRequest, User, WorkTask, WorkTaskDocument, WorkTaskFile, utcnow
from app.services import permissions, reports, work_tasks, workcal
from app.services import sales_common as sc
from app.services.notify import notify
from app.services.work_error import TaskError

STATUS = {"waiting": "待派工", "need_info": "待補充", "doing": "進行中", "confirming": "待業務確認", "closed": "已結案", "cancelled": "已取消"}
OPEN = ("waiting", "need_info", "doing", "confirming")
REMIND_DAYS = 3  # 完成後幾個工作天還沒確認就提醒一次


def link(r: SalesRequest) -> str:
    return f"/sales-requests?id={r.id}"


def title_of(r: SalesRequest) -> str:
    """說明的第一行，當作主旨。"""
    first = next((s.strip() for s in r.note.splitlines() if s.strip()), "")
    return first if len(first) <= 60 else first[:59] + "…"


def label(r: SalesRequest) -> str:
    return f"{r.number} {r.customer + ' ' if r.customer else ''}{r.kind}"


# ---------------------------------------------------------------- 讀取


def _options():
    return (
        selectinload(SalesRequest.requester), selectinload(SalesRequest.order), selectinload(SalesRequest.inquiry),
        selectinload(SalesRequest.files).selectinload(SalesFile.by), selectinload(SalesRequest.events).selectinload(SalesEvent.user),
        selectinload(SalesRequest.task).options(
            selectinload(WorkTask.owner), selectinload(WorkTask.members), selectinload(WorkTask.deliverables),
            selectinload(WorkTask.files).selectinload(WorkTaskFile.by),
            selectinload(WorkTask.documents).selectinload(WorkTaskDocument.document)),
    )


def scope(user: User):
    """業務看自己的；設計組員看全部（派到自己的本來就看得到）。"""
    if sc.sees_all(user):
        return True
    return or_(SalesRequest.requester_id == user.id, SalesRequest.task_id.in_(select(WorkTask.id).where(work_tasks.mine(user))))


def get(db: Session, user: User, rid: int) -> SalesRequest:
    r = db.scalar(select(SalesRequest).where(SalesRequest.id == rid, scope(user)).options(*_options()))
    if r is None:
        raise TaskError(404, "找不到這張需求單")
    return r


def _can(user: User, r: SalesRequest) -> dict:
    mine, lead = sc.acts_for(user, r.requester_id), sc.is_lead(user)
    worker = r.task is not None and work_tasks.is_member(user, r.task) and permissions.can(user, "sales", "edit")
    return {
        "edit": r.status in ("waiting", "need_info") and (mine or (r.created_by_id == user.id)),
        "dispatch": lead and r.task_id is None and r.status in ("waiting", "need_info"),
        "ask": r.status in ("waiting", "doing") and (lead or worker),
        "confirm": mine and r.status == "confirming",
        "reject": mine and r.status in ("confirming", "closed") and r.task_id is not None,
        "cancel": r.status in OPEN and (mine or lead),
        "comment": r.status != "cancelled" and (mine or lead or worker or sc.is_design(user)),
        "add_file": r.status in OPEN and (mine or lead or worker or r.created_by_id == user.id),
    }


def _days_left(r: SalesRequest, now: date) -> int | None:
    due = r.promised_on or r.wanted_on
    return (due - now).days if r.status in ("waiting", "need_info", "doing") else None


def _doc_out(d) -> dict:
    v = d.latest_released_version
    return {"id": d.id, "number": d.full_number, "title": d.title, "revision": v.revision if v else "", "released": v is not None}


def out(r: SalesRequest, user: User, detail: bool = False, now: date | None = None) -> dict:
    now = now or sc.today()
    left = _days_left(r, now)
    t = r.task
    data = {
        "id": r.id, "number": r.number, "kind": r.kind, "title": title_of(r), "customer": r.customer, "status": r.status,
        "status_label": STATUS[r.status], "wanted_on": r.wanted_on, "promised_on": r.promised_on, "days_left": left,
        "overdue": left is not None and left < 0, "late_promise": r.promised_on is not None and r.promised_on > r.wanted_on,
        "requester": sc.person(r.requester), "assignee": sc.person(t.owner) if t else None, "created_at": r.created_at,
        "finished_at": r.finished_at, "auto_closed": r.auto_closed,
        "order": {"id": r.order.id, "number": r.order.number, "customer": r.order.customer} if r.order else None,
        "inquiry": {"id": r.inquiry.id, "number": r.inquiry.number, "title": r.inquiry.title}
        if sc.sees_inquiry(user, r.inquiry) else None,
    }
    if not detail:
        return data
    can = _can(user, r)
    show_docs, design = permissions.can(user, "documents"), sc.sees_all(user) and permissions.can(user, "projects")
    task = None
    if t is not None:
        from app.services import task_files

        st = work_tasks.state_of(t, now)
        docs = {x.document_id: x.document for x in t.documents if not x.reference}
        docs.update({d.document_id: d.document for d in t.deliverables if d.document})
        task = {
            "id": t.id, "status": st["status"], "units": st["units"], "units_done": st["units_done"],
            "blocked": (t.blocked if design else "設計部回報目前卡住，正在處理") if st["blocked"] else "",
            "visible": permissions.can(user, "projects") and work_tasks.can_view(user, t),
            "files": [{"id": f.id, "name": f.name, "size": f.size, "inline": f.ctype in task_files.INLINE, "by": f.by.display_name if f.by else "",
                       "at": f.at} for f in t.files],
            "documents": [_doc_out(d) for d in docs.values()] if show_docs else [],
            "hidden_documents": 0 if show_docs else len(docs),
        }
    return {
        **data, "note": r.note, "question": r.question, "created_by": sc.person(r.created_by), "task": task, "can": can,
        "files": [sc.file_out(f, can["add_file"] and (f.by_id == user.id or sc.acts_for(user, r.requester_id))) for f in r.files],
        "events": [sc.event_out(e) for e in r.events],
    }


def search(db: Session, user: User, tab: str = "open", q: str = "", kind: str = "") -> list[SalesRequest]:
    where = [scope(user)]
    if tab == "open":
        where.append(SalesRequest.status.in_(OPEN))
    elif tab == "todo":  # 輪到我處理的
        where.append(todo_filter(user))
    elif tab in STATUS:
        where.append(SalesRequest.status == tab)
    elif tab != "all":
        raise TaskError(422, "沒有這個分頁")
    if kind:
        where.append(SalesRequest.kind == kind)
    if q.strip():
        orders = select(SalesOrder.id).where(sc.like([SalesOrder.number], q))
        where.append(or_(sc.like([SalesRequest.number, SalesRequest.customer, SalesRequest.note], q), SalesRequest.order_id.in_(orders)))
    rows = list(db.scalars(select(SalesRequest).where(*where).options(*_options()).order_by(SalesRequest.id.desc()).limit(500)).all())
    now = sc.today()
    rank = {"confirming": 1, "need_info": 1, "waiting": 0, "doing": 2, "closed": 3, "cancelled": 3}
    if tab in ("open", "todo"):
        rows.sort(key=lambda r: ((_days_left(r, now) or 0) >= 0, rank[r.status], r.promised_on or r.wanted_on, r.id))
    return rows


def todo_filter(user: User):
    """待派工（設計主管）、待確認與待補充（業務本人）。"""
    own = SalesRequest.requester_id == user.id
    cond = own & SalesRequest.status.in_(("confirming", "need_info"))
    return or_(cond, SalesRequest.status == "waiting") if sc.is_lead(user) else cond


def counts(db: Session, user: User) -> dict:
    by = Counter(db.scalars(select(SalesRequest.status).where(scope(user), SalesRequest.status.in_(OPEN))).all())
    todo = db.scalar(select(func.count()).select_from(SalesRequest).where(scope(user), todo_filter(user))) or 0
    return {**{s: by[s] for s in OPEN}, "open": sum(by.values()), "todo": todo}


def counts_for(db: Session, user: User) -> dict:
    """首頁待辦。"""
    if not permissions.can(user, "sales"):
        return {"requests_to_dispatch": 0, "requests_to_confirm": 0, "requests_need_info": 0}
    own = Counter(db.scalars(select(SalesRequest.status).where(SalesRequest.requester_id == user.id)).all())
    waiting = db.scalar(select(func.count()).select_from(SalesRequest).where(SalesRequest.status == "waiting")) if sc.is_lead(user) else 0
    return {"requests_to_dispatch": waiting or 0, "requests_to_confirm": own["confirming"], "requests_need_info": own["need_info"]}


# ---------------------------------------------------------------- 業務開單


def _next_number(db: Session) -> str:
    prefix = f"SR-{sc.today().year}-"
    last = db.scalar(select(func.max(SalesRequest.number)).where(SalesRequest.number.like(prefix + "%")))
    return f"{prefix}{(int(last.rsplit('-', 1)[1]) + 1) if last else 1:04d}"


def _apply(db: Session, user: User, r: SalesRequest, data: dict) -> None:
    if "kind" in data:
        if data["kind"] not in sc.get_config(db)["kinds"] and data["kind"] != r.kind:
            raise TaskError(422, "沒有這個需求類型")
        r.kind = data["kind"]
    if "note" in data:
        r.note = (data["note"] or "").strip()
        if not r.note:
            raise TaskError(422, "請寫需要設計部做什麼")
    if "wanted_on" in data:
        if not data["wanted_on"]:
            raise TaskError(422, "請填希望完成日")
        if data["wanted_on"] < sc.today() and data["wanted_on"] != r.wanted_on:
            raise TaskError(422, "希望完成日不能早於今天")
        r.wanted_on = data["wanted_on"]
    if "order_id" in data:
        from app.services import sales_orders

        r.order = sales_orders.get(db, user, data["order_id"]) if data["order_id"] else None
        r.order_id = r.order.id if r.order else None
    if "inquiry_id" in data and data["inquiry_id"] != r.inquiry_id and (r.inquiry is None or sc.sees_inquiry(user, r.inquiry)):
        inq = db.get(Inquiry, data["inquiry_id"]) if data["inquiry_id"] else None
        if data["inquiry_id"] and not sc.sees_inquiry(user, inq):
            raise TaskError(404, "找不到這張詢價單")
        r.inquiry, r.inquiry_id = inq, inq.id if inq else None
    if "customer" in data or not r.customer:  # 沒填客戶時由訂單或詢價帶入
        name = (data.get("customer") or "").strip()[:200]
        r.customer = name or (r.order.customer if r.order else r.inquiry.customer if r.inquiry else "")


def create(db: Session, user: User, data: dict) -> SalesRequest:
    if not permissions.can(user, "sales", "edit"):
        raise TaskError(403, "你的職務不能開需求單")
    who = data.pop("requester_id", None) or user.id
    if who != user.id and not sc.sees_all(user):
        raise TaskError(403, "只有設計部與業務主管可以代開需求單")
    requester = user if who == user.id else sc.sales_person(db, who)
    r = SalesRequest(number=_next_number(db), kind="", note="", customer="", status="waiting", question="", requester=requester,
                     requester_id=requester.id, created_by=user, created_by_id=user.id)
    _apply(db, user, r, {"kind": "", "note": "", "wanted_on": None, **data})
    db.add(r)
    db.flush()
    sc.event(db, user, r, "create", title_of(r), wanted_on=str(r.wanted_on))
    notify(db, sc.leads(db), f"需求單待派工：{label(r)}", f"{requester.display_name} 希望 {r.wanted_on} 前完成。\n{title_of(r)}",
           link(r), exclude=user)
    if requester.id != user.id:
        notify(db, [requester], f"{user.display_name} 代你開了需求單：{label(r)}", title_of(r), link(r))
    return r


def update(db: Session, user: User, r: SalesRequest, data: dict) -> None:
    if r.status not in ("waiting", "need_info"):
        raise TaskError(409, "已派工的需求單不能修改內容，請用「補充說明」告訴設計部")
    if not _can(user, r)["edit"]:
        raise TaskError(403, "只有開單的業務可以修改")
    _apply(db, user, r, data)
    sc.event(db, user, r, "update", title_of(r), wanted_on=str(r.wanted_on))
    if r.status == "need_info":
        _supplied(db, user, r, "")


def _supplied(db: Session, user: User, r: SalesRequest, text: str) -> None:
    r.status, r.question = ("doing" if r.task_id else "waiting"), ""
    sc.event(db, user, r, "supply", text)
    to = [r.task.owner, *r.task.members] if r.task else sc.leads(db)
    notify(db, to, f"需求單已補充：{label(r)}", text or "業務已更新需求內容。", link(r), exclude=user)
    if r.task:
        on_task(db, r.task, user)


def comment(db: Session, user: User, r: SalesRequest, text: str) -> None:
    """補充說明：雙方都可以寫，通知對方。待補充時業務寫了就回到原本的狀態。"""
    if not _can(user, r)["comment"]:
        raise TaskError(403, "你不能在這張需求單留言")
    text = text.strip()
    if not text:
        raise TaskError(422, "請寫補充說明")
    if r.status == "need_info" and sc.acts_for(user, r.requester_id):
        return _supplied(db, user, r, text)
    sc.event(db, user, r, "comment", text)
    team = [r.task.owner, *r.task.members] if r.task else sc.leads(db)
    notify(db, [r.requester, *team], f"需求單有新的說明：{label(r)}", f"{user.display_name}：{text}", link(r), exclude=user)


# ---------------------------------------------------------------- 設計主管派工


def dispatch(db: Session, user: User, r: SalesRequest, data: dict) -> WorkTask:
    if not sc.is_lead(user):
        raise TaskError(403, "只有設計主管可以派工")
    if r.task_id is not None or r.status not in ("waiting", "need_info"):
        raise TaskError(409, f"這張需求單已經是「{STATUS[r.status]}」")
    promised, reason = data["promised_on"], (data.get("reason") or "").strip()
    if promised < sc.today():
        raise TaskError(422, "預計完成日不能早於今天")
    if promised > r.wanted_on and not reason:
        raise TaskError(422, f"預計完成日晚於業務希望的 {r.wanted_on}，請寫原因")
    if data.get("project_id") and db.get(Project, data["project_id"]) is None:
        raise TaskError(404, "找不到專案")
    note = "\n".join(x for x in (r.note, "", f"需求單 {r.number}｜業務 {r.requester.display_name}" + (f"｜客戶 {r.customer}" if r.customer else ""),
                                 (data.get("note") or "").strip()) if x is not None).strip()
    t = work_tasks.create(db, user, {
        "title": f"{r.kind}：{r.customer + ' ' if r.customer else ''}{title_of(r)}"[:255], "owner_id": data["owner_id"], "due_date": promised,
        "hours": data.get("hours"), "priority": data.get("priority") or "normal", "project_id": data.get("project_id"), "note": note,
        "member_ids": data.get("member_ids") or []})
    r.task, r.task_id = t, t.id
    r.status, r.promised_on, r.question = "doing", promised, ""
    db.flush()
    sc.event(db, user, r, "dispatch", reason, owner=t.owner.display_name, promised_on=str(promised), wanted_on=str(r.wanted_on))
    late = f"，晚於你希望的 {r.wanted_on}：{reason}" if promised > r.wanted_on else ""
    notify(db, [r.requester], f"需求單已派工：{label(r)}", f"由 {t.owner.display_name} 處理，預計 {promised} 完成{late}。", link(r), exclude=user)
    return t


def workload(db: Session) -> list[dict]:
    """可以派工的人與手上未完成的工作；工作少的排前面。"""
    people = [u for u in db.scalars(select(User).where(User.is_active.is_(True)).options(selectinload(User.groups)).order_by(User.display_name))
              if sc.is_design(u)]
    rows: dict[int, dict] = {u.id: {"id": u.id, "display_name": u.display_name, "open": 0, "overdue": 0, "hours": 0.0, "last_due": None}
                             for u in people}
    for t in work_tasks.load(db, WorkTask.owner_id.in_(rows), WorkTask.status.not_in(work_tasks.CLOSED)):
        b = work_tasks.brief(t)
        if b["status"] in work_tasks.CLOSED or (t.project and t.project.status != "active"):
            continue
        d = rows[t.owner_id]
        d["open"] += 1
        d["overdue"] += b["overdue"]
        d["hours"] += work_tasks.DEFAULT_HOURS if t.hours is None else t.hours
        d["last_due"] = max(filter(None, (d["last_due"], t.due_date)), default=None)
    admins = {u.id for u in people if u.role == Role.admin}
    return sorted(rows.values(), key=lambda x: (x["id"] in admins, x["hours"], x["display_name"]))


def ask(db: Session, user: User, r: SalesRequest, text: str) -> None:
    if not _can(user, r)["ask"]:
        raise TaskError(403, "只有設計主管與負責的組員可以請業務補充")
    text = text.strip()
    if not text:
        raise TaskError(422, "請寫需要業務補充什麼")
    r.status, r.question = "need_info", text
    sc.event(db, user, r, "need_info", text)
    notify(db, [r.requester], f"需求單請你補充：{label(r)}", f"{user.display_name}：{text}", link(r), exclude=user)


# ---------------------------------------------------------------- 業務確認


def confirm(db: Session, user: User, r: SalesRequest) -> None:
    if not sc.acts_for(user, r.requester_id):
        raise TaskError(403, "只有開單的業務可以確認")
    if r.status != "confirming":
        raise TaskError(409, f"這張需求單目前是「{STATUS[r.status]}」")
    r.status, r.closed_at, r.auto_closed = "closed", utcnow(), False
    sc.event(db, user, r, "confirm")
    if r.task:
        notify(db, [r.task.owner, *r.task.members], f"業務已確認符合：{label(r)}", "", link(r), exclude=user)


def reject(db: Session, user: User, r: SalesRequest, text: str) -> None:
    if not sc.acts_for(user, r.requester_id):
        raise TaskError(403, "只有開單的業務可以退回")
    if r.status not in ("confirming", "closed") or r.task is None:
        raise TaskError(409, "設計部完成之後才能退回")
    text = text.strip()
    if not text:
        raise TaskError(422, "請寫哪裡不符合，設計部才知道要改什麼")
    work_tasks.rework(db, r.task, user, text)
    r.status, r.finished_at, r.closed_at, r.auto_closed, r.reminded_on = "doing", None, None, False, None
    sc.event(db, user, r, "reject", text)
    notify(db, [r.task.owner, *r.task.members, r.task.assigned_by], f"業務退回需求單：{label(r)}", f"{user.display_name}：{text}",
           link(r), exclude=user)


def cancel(db: Session, user: User, r: SalesRequest, text: str) -> None:
    if r.status not in OPEN:
        raise TaskError(409, f"這張需求單已經是「{STATUS[r.status]}」")
    if not _can(user, r)["cancel"]:
        raise TaskError(403, "只有開單的業務與設計主管可以取消")
    text = text.strip()
    if not text and user.id != r.requester_id:
        raise TaskError(422, "請寫取消的原因，讓業務知道")
    r.status, r.question = "cancelled", ""
    sc.event(db, user, r, "cancel", text)
    people = sc.leads(db)
    if r.task and work_tasks.state_of(r.task)["status"] != "cancelled":
        work_tasks.withdraw(db, r.task, user, f"需求單 {r.number} 已取消。{text}")
        people = [r.task.assigned_by]
    notify(db, [r.requester, *people], f"需求單已取消：{label(r)}", text, link(r), exclude=user)


# ---------------------------------------------------------------- 工作有變化時


def on_task(db: Session, t: WorkTask, user: User) -> None:
    """工作完成、重新開啟或圖面有變動（work_tasks.settle 呼叫）。"""
    r = t.request
    if r is None or r.status in ("closed", "cancelled"):
        return
    done = work_tasks.state_of(t)["status"] == "done"
    if done and r.status != "confirming":
        r.status, r.finished_at, r.reminded_on, r.question = "confirming", utcnow(), None, ""
        sc.event(db, user, r, "done")
        notify(db, [r.requester], f"需求單已完成，請確認：{label(r)}", f"{t.owner.display_name} 已完成。請看結果是否符合需求。",
               link(r), exclude=user)
    elif not done and r.status == "confirming":
        r.status, r.finished_at = "doing", None
        sc.event(db, user, r, "reopen")
        notify(db, [r.requester], f"需求單還在處理：{label(r)}", "設計部重新開啟這項工作，完成後會再請你確認。", link(r), exclude=user)


def on_reschedule(db: Session, t: WorkTask, user: User, reason: str) -> None:
    """主管改了工作的完成日或負責人：業務看到的預計完成日一起改。"""
    r = t.request
    if r is None or r.status in ("closed", "cancelled") or t.due_date == r.promised_on:
        return
    if t.due_date is None:
        raise TaskError(422, f"這項工作來自需求單 {r.number}，要有完成日，業務才知道什麼時候好")
    old, r.promised_on = r.promised_on, t.due_date
    sc.event(db, user, r, "date", reason, before=str(old), after=str(t.due_date))
    notify(db, [r.requester], f"需求單預計完成日改為 {t.due_date}：{label(r)}", f"原本 {old}。{reason}", link(r), exclude=user)


# ---------------------------------------------------------------- 每日


def daily(db: Session, now: date | None = None) -> dict:
    """完成後 REMIND_DAYS 個工作天沒確認提醒一次；超過設定天數自動結案（之後仍可退回）。"""
    now = now or sc.today()
    cal, limit = workcal.load(db), sc.get_config(db)["confirm_days"]
    stats: Counter = Counter()
    for r in db.scalars(select(SalesRequest).where(SalesRequest.status == "confirming").options(*_options())).all():
        days = cal.workdays_between(reports.local(r.finished_at).date(), now)
        if days >= limit:
            r.status, r.closed_at, r.auto_closed = "closed", utcnow(), True
            sc.event(db, None, r, "auto_close", days=limit)
            notify(db, [r.requester], f"需求單自動結案：{label(r)}",
                   f"完成後 {limit} 個工作天沒有回覆，視為符合。有問題仍可以在需求單退回。", link(r))
            stats["closed"] += 1
        elif days >= REMIND_DAYS and r.reminded_on is None and days < limit:
            r.reminded_on = now
            notify(db, [r.requester], f"需求單等你確認：{label(r)}",
                   f"設計部已完成 {days} 個工作天，請確認是否符合；{limit} 個工作天沒回覆會自動結案。", link(r))
            stats["reminded"] += 1
    db.flush()
    return {f"sales_requests_{k}": stats[k] for k in ("closed", "reminded")}

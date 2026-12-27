"""訂單與交期（P109）：設計部收到藍單後登錄，業務隨時看得到做到哪裡。

- 階段：設計出圖 → 採購加工 → 組裝 → 檢驗 → 出貨。能從系統資料判斷的自動判斷（專案工作、組裝紀錄、檢驗、機台出貨日），
  其他由設計部回報；人工回報只會往前，不會蓋掉實際完成的紀錄，後面的階段完成了前面的就視為完成
- 預定日依接單日到交期的工作天按比例推算，人工調過的不再重算
- 可能延誤：預計出貨日晚於交期，或有階段超過預定日還沒完成
- 每 10 分鐘比對一次（sync），階段、出貨台數或延誤有變化才記錄與通知，不用在各模組加程式
"""

import io
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    AssemblyRecord,
    Document,
    Inquiry,
    Machine,
    PrecisionTest,
    Project,
    Role,
    SalesEvent,
    SalesFile,
    SalesOrder,
    SalesOrderLine,
    SalesOrderStage,
    SalesRequest,
    User,
    WorkTask,
    WorkTaskTemplate,
    utcnow,
)
from app.services import audit, permissions, reports, work_tasks, workcal
from app.services import sales_common as sc
from app.services.notify import notify
from app.services.work_error import TaskError

STATUS = {"open": "進行中", "shipped": "已出貨", "cancelled": "已取消"}
STAGES = {"design": "設計出圖", "purchase": "採購加工", "assembly": "組裝", "inspection": "檢驗", "ship": "出貨"}
WEIGHT = {"design": 40, "purchase": 35, "assembly": 15, "inspection": 10}  # 預定日依這個比例分配工作天
NEED = {"reuse": "沿用既有圖面", "modify": "修改既有設計", "new": "新設計"}
CHECK = {"pending": "待業務核對", "ok": "業務已核對", "wrong": "業務回報有誤"}
RISK = {"ok": "正常", "risk": "可能延誤", "late": "已逾期"}
STATE = {"skip": "不需要", "not_started": "未開始", "in_progress": "進行中", "done": "完成"}
RANK = {"": 0, "not_started": 0, "in_progress": 1, "done": 2}
WATCH_DAYS = 30  # 出貨後幾天內機台改回未出貨，訂單也跟著改回進行中
MAX_LINES = 50


def link(o: SalesOrder) -> str:
    return f"/orders?id={o.id}"


def models_text(o: SalesOrder) -> str:
    return "、".join(f"{x.model} ×{x.quantity}" for x in o.lines)


def label(o: SalesOrder) -> str:
    return f"{o.number} {o.customer}"


# ---------------------------------------------------------------- 讀取


def _options():
    return (
        selectinload(SalesOrder.sales), selectinload(SalesOrder.created_by), selectinload(SalesOrder.project).selectinload(Project.owner),
        selectinload(SalesOrder.inquiry), selectinload(SalesOrder.lines).selectinload(SalesOrderLine.document),
        selectinload(SalesOrder.stages).selectinload(SalesOrderStage.updated_by),
        selectinload(SalesOrder.machines).selectinload(Machine.model_document),
    )


def _detail_options():
    return (selectinload(SalesOrder.events).selectinload(SalesEvent.user), selectinload(SalesOrder.files).selectinload(SalesFile.by),
            selectinload(SalesOrder.requests).selectinload(SalesRequest.task))


def scope(user: User):
    return True if sc.sees_all(user) else SalesOrder.sales_id == user.id


def load(db: Session, *where) -> list[SalesOrder]:
    return list(db.scalars(select(SalesOrder).where(*where).options(*_options()).order_by(SalesOrder.id)).all())


def get(db: Session, user: User, oid: int) -> SalesOrder:
    o = db.scalar(select(SalesOrder).where(SalesOrder.id == oid, scope(user)).options(*_options(), *_detail_options()))
    if o is None:
        raise TaskError(404, "找不到這張訂單")
    return o


def by_number(db: Session, number: str) -> SalesOrder | None:
    n = (number or "").strip()
    return db.scalar(select(SalesOrder).where(func.lower(SalesOrder.number) == n.lower())) if n else None


# ---------------------------------------------------------------- 各階段進度


class Context:
    """一次把多張訂單要用的機台紀錄與專案進度查好。"""

    def __init__(self, db: Session, orders: list[SalesOrder], now: date | None = None):
        self.now = now or sc.today()
        mids = [m.id for o in orders for m in o.machines]
        self.records: dict[tuple[int, str], list[AssemblyRecord]] = defaultdict(list)
        self.tests: dict[int, list[PrecisionTest]] = defaultdict(list)
        if mids:
            for r in db.scalars(select(AssemblyRecord).where(AssemblyRecord.machine_id.in_(mids),
                                                             AssemblyRecord.kind.in_(("assembly", "final_test")))):
                self.records[r.machine_id, r.kind].append(r)
            for t in db.scalars(select(PrecisionTest).where(PrecisionTest.machine_id.in_(mids), PrecisionTest.status != "cancelled")
                                .order_by(PrecisionTest.id)):
                self.tests[t.machine_id].append(t)
        pids = {o.project_id for o in orders if o.project_id and o.design_need != "reuse"}
        items: dict[int, list[dict]] = defaultdict(list)
        if pids:
            tasks = work_tasks.load(db, WorkTask.project_id.in_(pids))
            for t in tasks:
                items[t.project_id].append(work_tasks.brief(t, self.now))
            for d in work_tasks.loose_deliverables(db, tasks, list(pids)):
                items[d.project_id].append(work_tasks._deliverable_brief(d, self.now))
        self.projects = {pid: _project_state(rows) for pid, rows in items.items()}


def _project_state(items: list[dict]) -> dict:
    rows = [i for i in items if i["status"] != "cancelled"]
    left = [i for i in rows if i["status"] != "done"]
    return {
        "total": len(rows), "done": len(rows) - len(left), "started": any(i["status"] != "not_started" for i in rows),
        "done_on": max((i["done_on"] for i in rows if i["done_on"]), default=None),
        "expected_end": max((i["due_date"] for i in left if i["due_date"]), default=None),
    }


def _day(v: datetime | None) -> date | None:
    return reports.local(v).date() if v else None


def _machine_part(m: Machine, key: str, ctx: Context) -> tuple[str, date | None]:
    """一台機台在某階段的狀態與完成日。"""
    if m.shipped_on or m.status == "shipped":
        return "done", m.shipped_on
    if key == "ship":
        return "not_started", None
    if key == "assembly":
        rows = ctx.records.get((m.id, "assembly"), [])
        if m.built_on and m.built_on <= ctx.now:
            return "done", m.built_on
        if rows and all(r.status == "completed" for r in rows):
            return "done", _day(max((r.completed_at for r in rows if r.completed_at), default=None))
        return ("in_progress" if rows else "not_started"), None
    tests, finals = ctx.tests.get(m.id, []), ctx.records.get((m.id, "final_test"), [])
    if tests:
        return ("done", tests[-1].tested_on or _day(tests[-1].approved_at)) if tests[-1].status == "approved" else ("in_progress", None)
    if finals and all(r.status == "completed" for r in finals):
        return "done", _day(max((r.completed_at for r in finals if r.completed_at), default=None))
    return ("in_progress" if finals else "not_started"), None


def live_machines(o: SalesOrder) -> list[Machine]:
    return [m for m in o.machines if m.status != "retired" or m.shipped_on]


def _auto(o: SalesOrder, key: str, ctx: Context) -> dict:
    """系統資料推算的狀態。"""
    if key == "design":
        if o.design_need == "reuse":
            return {"status": "skip", "source": "沿用既有圖面"}
        p = ctx.projects.get(o.project_id)
        if not p or not p["total"]:
            return {"status": "", "source": ""}
        st = "done" if p["done"] == p["total"] else "in_progress" if p["started"] else "not_started"
        return {"status": st, "done_on": p["done_on"] if st == "done" else None, "source": "專案工作", "done": p["done"], "total": p["total"]}
    ms = live_machines(o)
    if key == "purchase" or not ms:
        return {"status": "", "source": ""}
    total = max(sum(x.quantity for x in o.lines if not x.accessory), len(ms))
    parts = [_machine_part(m, key, ctx) for m in ms]
    n = sum(s == "done" for s, _ in parts)
    st = "done" if n >= total else "in_progress" if n or any(s == "in_progress" for s, _ in parts) else "not_started"
    source = {"assembly": "組裝紀錄", "inspection": "檢驗紀錄", "ship": "機台出貨日"}[key]
    return {"status": st, "done_on": max((d for _, d in parts if d), default=None) if st == "done" else None, "source": source,
            "done": n, "total": total}


def stages_of(o: SalesOrder, ctx: Context) -> list[dict]:
    out = []
    has_machines = bool(live_machines(o))
    for row in o.stages:
        a = _auto(o, row.key, ctx)
        manual = "" if (row.key == "ship" and has_machines) or a["status"] == "skip" else row.status
        use_manual = RANK.get(manual, 0) > RANK.get(a["status"], 0)
        st = manual if use_manual else (a["status"] or "not_started")
        out.append({
            "key": row.key, "label": STAGES[row.key], "planned_on": row.planned_on if st != "skip" else None, "fixed": row.fixed, "status": st,
            "manual": use_manual, "inferred": False, "source": "人工回報" if use_manual else a["source"],
            "done_on": (row.done_on if use_manual else a.get("done_on")) if st == "done" else None,
            "count": {"done": a["done"], "total": a["total"]} if "total" in a else None, "note": row.note,
            "updated_by": row.updated_by.display_name if row.updated_by else "", "reported": row.status,
            "can_report": a["status"] != "skip" and not (row.key == "ship" and has_machines),
        })
    # 後面的階段完成了，前面的就視為完成；開始組裝代表料件已到
    later_done = False
    started = next((s["status"] for s in out if s["key"] == "assembly"), "") in ("in_progress", "done")
    for s in reversed(out):
        if s["status"] not in ("done", "skip") and (later_done or (s["key"] == "purchase" and started)):
            s.update(status="done", inferred=True, source="後續階段已進行" if not later_done else "後續階段已完成")
        later_done = later_done or s["status"] == "done"
    for s in out:
        over = s["status"] in ("not_started", "in_progress") and s["planned_on"] is not None and s["planned_on"] < ctx.now
        s["late_days"] = (ctx.now - s["planned_on"]).days if over else 0
    return out


def assess(o: SalesOrder, stages: list[dict], ctx: Context) -> tuple[str, list[str]]:
    """正常／可能延誤／已逾期，以及原因。"""
    if o.status == "cancelled" or stages[-1]["status"] == "done":
        return "ok", []
    reasons = []
    if o.due_on < ctx.now:
        reasons.append(f"已超過交期 {(ctx.now - o.due_on).days} 天")
    if o.expected_on and o.expected_on > o.due_on:
        reasons.append(f"預計 {o.expected_on} 出貨，晚於交期 {(o.expected_on - o.due_on).days} 天")
    reasons += [f"{s['label']}超過預定日 {s['late_days']} 天" for s in stages if s["late_days"] and s["key"] != "ship"]
    p = ctx.projects.get(o.project_id)
    if p and p["expected_end"] and p["expected_end"] > o.due_on and stages[0]["status"] != "done":
        reasons.append(f"設計工作排到 {p['expected_end']}，晚於交期")
    return ("late" if o.due_on < ctx.now else "risk" if reasons else "ok"), reasons


def _current(stages: list[dict]) -> dict | None:
    return next((s for s in stages if s["status"] not in ("done", "skip")), None)


# ---------------------------------------------------------------- 輸出


def _can(user: User, o: SalesOrder) -> dict:
    design, lead = sc.is_design(user), sc.is_lead(user)
    is_open = o.status == "open"
    return {
        "edit": design and o.status != "cancelled",
        "due": lead or (design and o.check_status != "ok"),  # 業務核對之後，交期由設計主管修改
        "stages": design and is_open,
        "check": is_open and sc.acts_for(user, o.sales_id) and (not design or o.sales_id == user.id),
        "project": design and is_open and o.project_id is None,
        "machines": design and is_open and permissions.can(user, "production", "edit"),
        "cancel": lead and is_open,
        "restore": lead and o.status == "cancelled",
        "delete": lead and not o.machines and o.project_id is None and not o.requests,
        "request": permissions.can(user, "sales", "edit") and o.status != "cancelled",
    }


def out(o: SalesOrder, user: User, ctx: Context, detail: bool = False) -> dict:
    stages = stages_of(o, ctx)
    risk, reasons = assess(o, stages, ctx)
    cur = _current(stages)
    shipped = o.status == "shipped" or (o.status == "open" and stages[-1]["status"] == "done")
    ship = stages[-1]["count"]
    data = {
        "id": o.id, "number": o.number, "customer": o.customer, "sales": sc.person(o.sales), "ordered_on": o.ordered_on, "due_on": o.due_on,
        "expected_on": o.expected_on, "shipped_on": (o.shipped_on or stages[-1]["done_on"]) if shipped else None,
        "status": "shipped" if shipped else o.status, "status_label": STATUS["shipped" if shipped else o.status],
        "days_left": (o.due_on - ctx.now).days if o.status == "open" and not shipped else None,
        "check_status": o.check_status, "check_label": CHECK[o.check_status], "design_need": o.design_need, "design_label": NEED[o.design_need],
        "models": models_text(o), "quantity": sum(x.quantity for x in o.lines if not x.accessory),
        "stage": cur["key"] if cur and o.status == "open" else None, "stage_label": cur["label"] if cur and o.status == "open" else "",
        "shipped_count": ship, "risk": risk, "risk_label": RISK[risk], "reasons": reasons,
        "project": {"id": o.project.id, "code": o.project.code, "name": o.project.name} if o.project and permissions.can(user, "projects") else None,
        "progress": [{"key": s["key"], "label": s["label"], "status": s["status"], "late": s["late_days"] > 0} for s in stages],
    }
    if not detail:
        return data
    can = _can(user, o)
    prod, docs = permissions.can(user, "production"), permissions.can(user, "documents")
    from app.services import sales_requests

    return {
        **data, "special": o.special, "check_note": o.check_note, "created_by": sc.person(o.created_by), "created_at": o.created_at, "can": can,
        "inquiry": {"id": o.inquiry.id, "number": o.inquiry.number, "title": o.inquiry.title}
        if sc.sees_inquiry(user, o.inquiry) else None,
        "lines": [{"id": x.id, "model": x.model, "quantity": x.quantity, "accessory": x.accessory, "spec": x.spec, "part_no": x.part_no,
                   "document": {"id": x.document.id, "number": x.document.full_number, "title": x.document.title} if x.document and docs else None}
                  for x in o.lines],
        "stages": stages,
        "machines": [{"id": m.id, "serial": m.serial, "model": m.model_document.full_number, "status": m.status, "shipped_on": m.shipped_on,
                      "visible": prod, "assembly": _machine_part(m, "assembly", ctx)[0], "inspection": _machine_part(m, "inspection", ctx)[0]}
                     for m in o.machines],
        "requests": [sales_requests.out(r, user, now=ctx.now) for r in o.requests
                     if sc.sees_all(user) or r.requester_id == user.id],
        "files": [sc.file_out(f, can["edit"]) for f in o.files],
        "events": [sc.event_out(e) for e in o.events],
    }


def search(db: Session, user: User, tab: str = "open", q: str = "", sales_id: int | None = None) -> list[dict]:
    where = [scope(user)]
    if tab in ("open", "risk", "check"):
        where.append(SalesOrder.status == "open")
        if tab == "check":
            where.append(SalesOrder.check_status != "ok")
    elif tab in ("shipped", "cancelled"):
        where.append(SalesOrder.status == tab)
    elif tab != "all":
        raise TaskError(422, "沒有這個分頁")
    if sales_id:
        where.append(SalesOrder.sales_id == sales_id)
    if q.strip():
        lines = select(SalesOrderLine.order_id).where(sc.like([SalesOrderLine.model, SalesOrderLine.part_no], q))
        where.append(or_(sc.like([SalesOrder.number, SalesOrder.customer], q), SalesOrder.id.in_(lines)))
    rows = list(db.scalars(select(SalesOrder).where(*where).options(*_options()).order_by(SalesOrder.due_on.desc(), SalesOrder.id.desc()).limit(500)))
    ctx = Context(db, rows)
    data = [out(o, user, ctx) for o in rows]
    if tab == "risk":
        data = [d for d in data if d["risk"] != "ok"]
    if tab in ("open", "risk", "check"):
        level = {"late": 0, "risk": 1, "ok": 2}
        data.sort(key=lambda d: (d["status"] == "shipped", level[d["risk"]], d["due_on"], d["id"]))
    return data


def counts(db: Session, user: User) -> dict:
    rows = db.scalars(select(SalesOrder).where(scope(user), SalesOrder.status == "open").options(*_options())).all()
    ctx = Context(db, list(rows))
    levels = [assess(o, stages_of(o, ctx), ctx)[0] for o in rows]
    soon = ctx.now + timedelta(days=14)
    return {"open": len(rows), "late": levels.count("late"), "risk": levels.count("risk"),
            "due_soon": sum(ctx.now <= o.due_on <= soon for o in rows), "check": sum(o.check_status != "ok" for o in rows)}


def counts_for(db: Session, user: User) -> dict:
    """首頁待辦；延誤用上次比對的結果，不重新計算。"""
    zero = {"orders_to_check": 0, "orders_wrong": 0, "orders_at_risk": 0}
    if not permissions.can(user, "sales"):
        return zero
    lead, design = sc.is_lead(user), sc.is_design(user)
    rows = db.execute(select(SalesOrder.sales_id, SalesOrder.created_by_id, SalesOrder.check_status, SalesOrder.snapshot)
                      .where(SalesOrder.status == "open")).all()
    everything = lead or permissions.can(user, "sales", "manage")
    return {
        "orders_to_check": sum(s == user.id and c == "pending" for s, _, c, _ in rows),
        "orders_wrong": sum(c == "wrong" and (lead or by == user.id) for _, by, c, _ in rows) if design else 0,
        "orders_at_risk": sum((snap or {}).get("risk", "ok") != "ok" and (everything or s == user.id) for s, _, _, snap in rows),
    }


def for_overview(db: Session, user: User) -> dict | None:
    """主管總覽：待派工的需求單與有狀況的訂單。"""
    if not (permissions.can(user, "sales") and sc.sees_all(user)):
        return None
    waiting = db.scalars(select(SalesRequest.wanted_on).where(SalesRequest.status == "waiting")).all()
    bad = search(db, user, "risk")
    keys = ("id", "number", "customer", "models", "due_on", "stage_label", "risk", "risk_label", "reasons", "sales")
    return {"waiting": len(waiting), "waiting_overdue": sum(d < sc.today() for d in waiting), "orders_total": len(bad),
            "orders": [{k: d[k] for k in keys} for d in bad[:10]]}


# ---------------------------------------------------------------- 預定日


def plan_dates(cal: workcal.Calendar, start: date, due: date, reuse: bool) -> dict[str, date | None]:
    weights = {k: w for k, w in WEIGHT.items() if not (reuse and k == "design")}
    days, total, acc = cal.workdays_between(start, due) - 1, sum(weights.values()), 0
    plan: dict[str, date | None] = {"design": None}
    for k, w in weights.items():
        acc += w
        plan[k] = cal.add_workdays(start, round(days * acc / total)) if days > 0 else due
    return {**plan, "ship": due}


def _replan(db: Session, o: SalesOrder, everything: bool = False) -> None:
    plan = plan_dates(workcal.load(db), o.ordered_on, o.due_on, o.design_need == "reuse")
    for s in o.stages:
        if everything:
            s.fixed = False
        if not s.fixed or s.key == "ship" or s.planned_on is None or plan[s.key] is None:
            s.planned_on, s.fixed = plan[s.key], False


# ---------------------------------------------------------------- 登錄與改單


def _text(v, n: int, what: str = "") -> str:
    s = " ".join(str(v or "").split()) if n <= 200 else str(v or "").strip()
    if what and not s:
        raise TaskError(422, f"請填{what}")
    return s[:n]


def _lines(db: Session, items: list[dict]) -> list[SalesOrderLine]:
    from app.services.bom import find_document

    if not items:
        raise TaskError(422, "至少要有一項機型")
    if len(items) > MAX_LINES:
        raise TaskError(422, f"一張訂單最多 {MAX_LINES} 項")
    out_ = []
    for i, x in enumerate(items, start=1):
        qty = x.get("quantity")
        if not isinstance(qty, int) or isinstance(qty, bool) or not 1 <= qty <= 9999:
            raise TaskError(422, f"第 {i} 項的數量要是 1 以上的整數")
        part = _text(x.get("part_no"), 200)
        model = _text(x.get("model"), 200, f"第 {i} 項的機型")
        doc: Document | None = find_document(db, part) if part else None
        out_.append(SalesOrderLine(seq=i, model=model, quantity=qty, accessory=bool(x.get("accessory")), spec=_text(x.get("spec"), 5000),
                                   part_no=part, document=doc, document_id=doc.id if doc else None))
    return out_


def _number(db: Session, value, current: SalesOrder | None = None) -> str:
    n = _text(value, 64, "藍單號")
    other = by_number(db, n)
    if other and (current is None or other.id != current.id):
        raise TaskError(409, f"藍單 {n} 已經登錄過（{other.customer}，交期 {other.due_on}）")
    return n


def _inquiry(db: Session, user: User, iid: int | None) -> Inquiry | None:
    x = db.get(Inquiry, iid) if iid else None
    if iid and not sc.sees_inquiry(user, x):
        raise TaskError(404, "找不到詢價單")
    return x


def _won(db: Session, user: User, o: SalesOrder) -> None:
    """登錄了藍單，來源詢價就算接單；兩邊的專案保持一致。"""
    q = o.inquiry
    if q is None:
        return
    if q.status in ("evaluating", "replied"):
        q.status = "won"
        audit.log(db, user, "inquiry_won", "inquiry", q.id, number=q.number, order=o.number)
    if q.status == "won" and q.project_id is None and o.project_id:
        q.project_id = o.project_id


def _project(db: Session, pid: int | None) -> Project | None:
    p = db.get(Project, pid) if pid else None
    if pid and p is None:
        raise TaskError(404, "找不到專案")
    return p


def _attach_machines(db: Session, o: SalesOrder) -> None:
    """已經登記過、訂單編號相同的機台直接連上。"""
    for m in db.scalars(select(Machine).where(func.lower(Machine.order_no) == o.number.lower(), Machine.order_id.is_(None))):
        m.order, m.order_id = o, o.id


def create(db: Session, user: User, data: dict) -> SalesOrder:
    if not sc.is_design(user):
        raise TaskError(403, "藍單由設計部登錄；有新訂單請把藍單交給設計部")
    need = data.get("design_need") or "reuse"
    if need not in NEED:
        raise TaskError(422, "沒有這個設計需求")
    sales = sc.sales_person(db, data.get("sales_id"))
    if sales is None:
        raise TaskError(422, "請選負責業務")
    due, start = data.get("due_on"), data.get("ordered_on") or sc.today()
    if due is None:
        raise TaskError(422, "請填交期")
    if start > due:
        raise TaskError(422, f"交期 {due} 不能早於接單日 {start}")
    now_at = data.get("stage") or ""
    if now_at and now_at not in STAGES:
        raise TaskError(422, "沒有這個階段")
    inq, project = _inquiry(db, user, data.get("inquiry_id")), _project(db, data.get("project_id"))
    if project is None and inq is not None:
        project = inq.project
    o = SalesOrder(number=_number(db, data.get("number")), customer=_text(data.get("customer"), 200, "客戶名稱"), sales=sales, sales_id=sales.id,
                   ordered_on=start, due_on=due, expected_on=data.get("expected_on"), design_need=need, special=_text(data.get("special"), 5000),
                   status="open", check_status="pending", check_note="", inquiry=inq, inquiry_id=inq.id if inq else None, project=project,
                   project_id=project.id if project else None, snapshot={}, created_by=user, created_by_id=user.id)
    o.lines = _lines(db, data.get("lines") or [])
    before_now = list(STAGES)[:list(STAGES).index(now_at)] if now_at else []
    o.stages = [SalesOrderStage(seq=i, key=k, fixed=False, status="done" if k in before_now and not (k == "design" and need == "reuse") else "",
                                note="") for i, k in enumerate(STAGES)]
    _replan(db, o)
    db.add(o)
    db.flush()
    _attach_machines(db, o)
    _won(db, user, o)
    db.flush()
    sc.event(db, user, o, "create", models_text(o), due_on=str(o.due_on))
    sync(db, [o], user, quiet=True)
    ctx = Context(db, [o])
    warn = "".join(f"\n注意：{x}。" for x in assess(o, stages_of(o, ctx), ctx)[1])
    notify(db, [sales], f"藍單已登錄：{label(o)}", f"{models_text(o)}，交期 {o.due_on}。請核對內容，有誤或客戶要改單請在訂單頁回報。{warn}",
           link(o), exclude=user)
    return o


def _spec_text(rows: list[SalesOrderLine]) -> str:
    return "；".join(f"{x.model}：{x.spec}" for x in rows if x.spec)


def _snapshot_fields(o: SalesOrder) -> dict[str, str]:
    """改單時比對前後差異的欄位（都轉成文字）。"""
    return {
        "藍單號": o.number, "客戶": o.customer, "負責業務": o.sales.display_name if o.sales else "",
        "接單日": str(o.ordered_on), "交期": str(o.due_on), "預計出貨日": str(o.expected_on or ""), "設計需求": NEED[o.design_need],
        "機型與數量": "、".join(f"{x.model} ×{x.quantity}{'（配件）' if x.accessory else ''}" for x in o.lines),
        "規格與選配": _spec_text(o.lines), "圖號／料號": "、".join(x.part_no for x in o.lines if x.part_no), "特殊要求": o.special,
    }


NEEDS_REASON = {"藍單號", "客戶", "交期", "機型與數量", "規格與選配", "特殊要求"}


def _team(db: Session, o: SalesOrder) -> list[User]:
    """改單要通知的設計部同仁：主管、登錄的人、專案負責人，以及專案與需求單裡還沒完成工作的負責人。"""
    people = [*sc.leads(db), o.created_by, o.project.owner if o.project else None]
    cond = [WorkTask.id.in_(select(SalesRequest.task_id).where(SalesRequest.order_id == o.id, SalesRequest.task_id.is_not(None)))]
    if o.project_id:
        cond.append(WorkTask.project_id == o.project_id)
    for t in work_tasks.load(db, or_(*cond), WorkTask.status.not_in(work_tasks.CLOSED)):
        if work_tasks.state_of(t)["status"] not in work_tasks.CLOSED:
            people.append(t.owner)
    return people


def revise(db: Session, user: User, o: SalesOrder, data: dict) -> list[dict]:
    """改單：記錄前後差異與原因並通知。回傳差異。"""
    can = _can(user, o)
    if not can["edit"]:
        raise TaskError(409 if o.status == "cancelled" else 403, "已取消的訂單不能修改" if o.status == "cancelled" else "只有設計部可以修改訂單")
    before, old_sales, was_wrong, reason = _snapshot_fields(o), o.sales, o.check_status == "wrong", (data.get("reason") or "").strip()
    links = (o.project_id, o.inquiry_id)
    if "due_on" in data and data["due_on"] != o.due_on:
        if data["due_on"] is None:
            raise TaskError(422, "請填交期")
        if not can["due"]:
            raise TaskError(403, "業務核對之後，交期只有設計主管可以修改")
        o.due_on = data["due_on"]
        o.snapshot = {**(o.snapshot or {}), "told": []}  # 新的交期重新判斷延誤
    if "ordered_on" in data and data["ordered_on"]:
        o.ordered_on = data["ordered_on"]
    if o.ordered_on > o.due_on:
        raise TaskError(422, f"交期 {o.due_on} 不能早於接單日 {o.ordered_on}")
    if "number" in data:
        o.number = _number(db, data["number"], o)
        for m in o.machines:
            m.order_no = o.number
    if "customer" in data:
        o.customer = _text(data["customer"], 200, "客戶名稱")
    if "sales_id" in data:
        o.sales = sc.sales_person(db, data["sales_id"])
        if o.sales is None:
            raise TaskError(422, "請選負責業務")
        o.sales_id = o.sales.id
    if "design_need" in data:
        if data["design_need"] not in NEED:
            raise TaskError(422, "沒有這個設計需求")
        o.design_need = data["design_need"]
    if "expected_on" in data:
        o.expected_on = data["expected_on"]
    if "special" in data:
        o.special = _text(data["special"], 5000)
    if "lines" in data:
        rows = _lines(db, data["lines"] or [])
        key = [(x.model, x.quantity, x.accessory, x.spec, x.part_no) for x in rows]
        if key != [(x.model, x.quantity, x.accessory, x.spec, x.part_no) for x in o.lines]:
            o.lines = rows
    if "project_id" in data:
        o.project = _project(db, data["project_id"])
        o.project_id = o.project.id if o.project else None
    if "inquiry_id" in data and data["inquiry_id"] != o.inquiry_id and (o.inquiry is None or sc.sees_inquiry(user, o.inquiry)):
        o.inquiry = _inquiry(db, user, data["inquiry_id"])
        o.inquiry_id = o.inquiry.id if o.inquiry else None
    after = _snapshot_fields(o)
    changes = [{"label": k, "before": before[k], "after": after[k]} for k in before if before[k] != after[k]]
    names = {c["label"] for c in changes}
    late = o.expected_on is not None and o.expected_on > o.due_on and "預計出貨日" in names
    if (names & NEEDS_REASON or late) and not reason:
        if not was_wrong:
            raise TaskError(422, "預計出貨日晚於交期，請寫原因" if late and not names & NEEDS_REASON else "請寫改單原因，業務與相關同仁會看到")
        reason = "依業務回報更正"
    if names & {"接單日", "交期", "設計需求"}:
        _replan(db, o)
    if was_wrong and changes:
        o.check_status, o.check_note = "pending", ""
    db.flush()
    if changes:
        if names & {"藍單號"}:
            _attach_machines(db, o)
        sc.event(db, user, o, "revise", reason, changes=changes, was_wrong=was_wrong)
        lines = "\n".join(f"・{c['label']}：{c['before'] or '（空白）'} → {c['after'] or '（空白）'}" for c in changes)
        body = f"{lines}\n原因：{reason}" if reason else lines
        if was_wrong:
            notify(db, [o.sales], f"藍單已更正，請再核對：{label(o)}", body, link(o), exclude=user)
        else:
            notify(db, [o.sales], f"訂單有變更：{label(o)}", body, link(o), exclude=user)
        if names & (NEEDS_REASON | {"設計需求"}):
            notify(db, [u for u in _team(db, o) if u and u.id != o.sales_id], f"訂單有變更：{label(o)}", body, link(o), exclude=user)
        if old_sales and old_sales.id != o.sales_id:
            notify(db, [old_sales], f"訂單改由 {o.sales.display_name} 負責：{label(o)}", reason, "", exclude=user)
    if links != (o.project_id, o.inquiry_id):
        linked = [f"專案 {o.project.code}"] if o.project else []
        linked += [f"詢價 {o.inquiry.number}"] if o.inquiry else []
        _won(db, user, o)
        sc.event(db, user, o, "link", "、".join(linked) or "取消連結")
    sync(db, [o], user)
    return changes


def check(db: Session, user: User, o: SalesOrder, ok: bool, text: str) -> None:
    """業務核對：內容無誤，或回報有誤／客戶要改單。"""
    if not sc.acts_for(user, o.sales_id):
        raise TaskError(403, "只有負責業務可以核對")
    if o.status != "open":
        raise TaskError(409, f"訂單{STATUS[o.status]}，不用核對")
    text = text.strip()
    if ok:
        o.check_status, o.check_note = "ok", ""
        sc.event(db, user, o, "check_ok", text)
        return
    if not text:
        raise TaskError(422, "請寫哪裡有誤或要改什麼")
    o.check_status, o.check_note = "wrong", text
    sc.event(db, user, o, "check_wrong", text)
    notify(db, [o.created_by, *sc.leads(db)], f"業務回報訂單要修改：{label(o)}", f"{user.display_name}：{text}", link(o), exclude=user)


def cancel(db: Session, user: User, o: SalesOrder, text: str) -> None:
    if not sc.is_lead(user):
        raise TaskError(403, "只有設計主管可以取消訂單")
    if o.status != "open":
        raise TaskError(409, f"訂單已經是「{STATUS[o.status]}」")
    if not text.strip():
        raise TaskError(422, "請寫取消原因")
    o.status = "cancelled"
    sc.event(db, user, o, "cancel", text.strip())
    notify(db, [o.sales, *_team(db, o)], f"訂單已取消：{label(o)}", text.strip(), link(o), exclude=user)


def restore(db: Session, user: User, o: SalesOrder) -> None:
    if not sc.is_lead(user) or o.status != "cancelled":
        raise TaskError(409 if o.status != "cancelled" else 403, "只有設計主管可以恢復已取消的訂單")
    o.status = "open"
    sc.event(db, user, o, "restore")
    notify(db, [o.sales], f"訂單已恢復：{label(o)}", "", link(o), exclude=user)
    sync(db, [o], user)


def delete(db: Session, user: User, o: SalesOrder) -> list[str]:
    """重複登錄時刪除；已經有專案、機台或需求單的請用取消。回傳附件位置。"""
    if not sc.is_lead(user):
        raise TaskError(403, "只有設計主管可以刪除訂單")
    if not _can(user, o)["delete"]:
        raise TaskError(409, "已經有專案、機台或需求單，不能刪除，請改用「取消訂單」")
    keys = [f.key for f in o.files]
    audit.log(db, user, "sales_order_delete", "sales_order", o.id, number=o.number, customer=o.customer)
    notify(db, [o.sales], f"訂單登錄已刪除：{label(o)}", "", "", exclude=user)
    db.delete(o)
    db.flush()
    return keys


# ---------------------------------------------------------------- 階段


def set_stage(db: Session, user: User, o: SalesOrder, key: str, data: dict) -> None:
    """調整預定日或回報進度。"""
    if not sc.is_design(user):
        raise TaskError(403, "進度由設計部回報")
    if o.status == "cancelled":
        raise TaskError(409, "訂單已取消")
    row = next((s for s in o.stages if s.key == key), None)
    if row is None:
        raise TaskError(404, "沒有這個階段")
    if key == "design" and o.design_need == "reuse":
        raise TaskError(409, "這張訂單沿用既有圖面，不需要設計；要設計請先修改「設計需求」")
    said = []
    if "planned_on" in data and data["planned_on"] != row.planned_on:
        if key == "ship":
            raise TaskError(409, "出貨的預定日就是交期，請修改交期或預計出貨日")
        if not data["planned_on"]:
            raise TaskError(422, "請填預定日")
        said.append(f"預定日 {row.planned_on or '未定'} → {data['planned_on']}")
        row.planned_on, row.fixed = data["planned_on"], True
    if "note" in data and (data["note"] or "").strip() != row.note:
        row.note = (data["note"] or "").strip()[:1000]
        if row.note:
            said.append(row.note)
    if "status" in data and (data["status"] != row.status or data.get("done_on") not in (None, row.done_on)):
        st = data["status"] or ""
        if st not in ("", "in_progress", "done"):
            raise TaskError(422, "沒有這個狀態")
        if key == "ship" and live_machines(o):
            raise TaskError(409, "這張訂單已經有機台，出貨日請在機台頁填寫")
        done_on = (data.get("done_on") or sc.today()) if st == "done" else None
        if done_on and done_on > sc.today():
            raise TaskError(422, "完成日不能是未來的日期")
        row.status, row.done_on = st, done_on
        said.append({"": "改回自動判斷", "in_progress": "進行中", "done": f"{done_on} 完成"}[st])
    if not said:
        return
    row.updated_by, row.updated_by_id, row.updated_at = user, user.id, utcnow()
    db.flush()
    sc.event(db, user, o, "stage", f"{STAGES[key]}：{'；'.join(said)}", stage=key)
    if row.status == "done":  # 剛剛自己回報的完成，不再記一筆自動判斷
        o.snapshot = {**(o.snapshot or {}), "done": sorted({*(o.snapshot or {}).get("done", []), key})}
    sync(db, [o], user)


def replan(db: Session, user: User, o: SalesOrder) -> None:
    if not sc.is_design(user):
        raise TaskError(403, "進度由設計部維護")
    _replan(db, o, everything=True)
    sc.event(db, user, o, "replan")
    sync(db, [o], user)


# ---------------------------------------------------------------- 建立專案與機台


def make_project(db: Session, user: User, o: SalesOrder, data: dict) -> Project:
    """由訂單建立專案；選了工作範本就依預估工時從今天排到「設計出圖」的預定日，之後可在時程圖調整。"""
    if not _can(user, o)["project"]:
        raise TaskError(409 if o.project_id else 403, "這張訂單已經有專案" if o.project_id else "只有設計部可以建立專案")
    code, name = _text(data.get("code"), 32, "專案代號"), _text(data.get("name"), 200, "專案名稱")
    if db.scalar(select(Project.id).where(Project.code == code)):
        raise TaskError(409, "專案代號已存在")
    owner = db.get(User, data.get("owner_id") or user.id)
    if owner is None or not owner.is_active:
        raise TaskError(404, "找不到專案負責人")
    if owner.role == Role.viewer or not permissions.can(owner, "projects", "edit"):
        raise TaskError(422, f"{owner.display_name} 的職務不能編輯「專案與進度」，不能當專案負責人")
    p = Project(code=code, name=name, description=f"訂單 {o.number}｜{o.customer}｜{models_text(o)}｜交期 {o.due_on}", owner_id=owner.id)
    p.owner = owner
    db.add(p)
    db.flush()
    audit.log(db, user, "create", "project", p.id, code=p.code, order=o.number)
    o.project, o.project_id = p, p.id
    _won(db, user, o)
    if o.design_need == "reuse":
        o.design_need = "modify"
        _replan(db, o)
    made = 0
    if data.get("template_id"):
        tpl = db.get(WorkTaskTemplate, data["template_id"])
        if tpl is None:
            raise TaskError(404, "找不到工作範本")
        end = next(s.planned_on for s in o.stages if s.key == "design") or o.due_on
        items = _spread(workcal.load(db), tpl.items, sc.today(), end, owner.id)
        made = len(work_tasks.bulk_create(db, user, p, items)[0])
    sc.event(db, user, o, "project", f"{p.code} {p.name}", tasks=made)
    sync(db, [o], user)
    return p


def _spread(cal: workcal.Calendar, items: list[dict], start: date, end: date, owner_id: int) -> list[dict]:
    """範本工作依序排進 start～end 的工作天，天數按預估工時分配。"""
    first = start if cal.is_workday(start) else cal.next_workday(start)
    days = max(cal.workdays_between(first, end), 0)  # first 之後還有幾天可排
    weight = [work_tasks.DEFAULT_HOURS if i.get("hours") is None else i["hours"] for i in items]
    total, acc, out_ = sum(weight) or 1, 0.0, []
    for i, w in zip(items, weight):
        a = round(days * acc / total)
        acc += w
        b = max(a, round(days * acc / total))
        out_.append({"title": i["name"], "stage": i["stage"], "note": i.get("note") or "", "hours": i.get("hours"), "owner_id": owner_id,
                     "start_date": cal.add_workdays(first, a), "due_date": cal.add_workdays(first, b)})
    return out_


def make_machines(db: Session, user: User, o: SalesOrder, model_document_id: int, serials: list[str]) -> list[Machine]:
    """一次建立多台機台並連到訂單。"""
    from app.services import machines

    if not _can(user, o)["machines"]:
        raise TaskError(403, "要有「生產與現場」的編輯權限才能建立機台")
    serials = [s.strip() for s in serials if s.strip()]
    if not serials:
        raise TaskError(422, "請填機台序號")
    if len({s.upper() for s in serials}) != len(serials):
        raise TaskError(422, "序號重複了")
    made = [machines.create(db, user, {"serial": s, "model_document_id": model_document_id, "customer": o.customer, "order_no": o.number,
                                       "project_id": o.project_id, "status": "building"}, source="order") for s in serials]
    _after_machines(db, user, o, made)
    return made


def link_machines(db: Session, user: User, o: SalesOrder, ids: list[int]) -> None:
    from app.services import machines

    if not _can(user, o)["machines"]:
        raise TaskError(403, "要有「生產與現場」的編輯權限才能連結機台")
    rows = [machines.load(db, i) for i in dict.fromkeys(ids)]
    if taken := [m for m in rows if m.order_id not in (None, o.id)]:
        raise TaskError(409, f"機台 {taken[0].serial} 已經連到別張訂單")
    for m in rows:
        machines.update(db, m, user, {"order_no": o.number}, source="order")
    _after_machines(db, user, o, rows)


def _after_machines(db: Session, user: User, o: SalesOrder, rows: list[Machine]) -> None:
    db.flush()
    db.refresh(o, ["machines"])
    sc.event(db, user, o, "machines", "、".join(m.serial for m in rows))
    sync(db, [o], user)


# ---------------------------------------------------------------- 定時比對


def sync(db: Session, orders: list[SalesOrder] | None = None, user: User | None = None, quiet: bool = False, now: date | None = None) -> int:
    """比對階段、出貨台數與延誤，有變化才記錄與通知。quiet：只記下目前狀態（剛登錄時）。回傳有變化的張數。"""
    if orders is None:
        since = datetime.combine((now or sc.today()) - timedelta(days=WATCH_DAYS), time.min, tzinfo=timezone.utc)
        orders = load(db, or_(SalesOrder.status == "open", (SalesOrder.status == "shipped") & (SalesOrder.updated_at >= since)))
    orders = [o for o in orders if o.status != "cancelled"]
    ctx, changed = Context(db, orders, now), 0
    for o in orders:
        stages = stages_of(o, ctx)
        risk, reasons = assess(o, stages, ctx)
        old = o.snapshot or {}
        ship, had = stages[-1], set(old.get("done", []))
        done = {s["key"] for s in stages if s["status"] == "done"}
        count = ship["count"]["done"] if ship["count"] else (1 if ship["status"] == "done" else 0)
        cur = _current(stages)
        new = {"done": sorted(had | done - {"ship"}), "shipped": count, "risk": risk, "told": list(old.get("told", [])),
               "stage": cur["key"] if cur else ""}
        if not quiet:
            for s in stages:
                if s["status"] == "done" and s["key"] not in had | {"ship"} and not s["inferred"]:
                    sc.event(db, None, o, "stage_done", s["label"], stage=s["key"], done_on=str(s["done_on"] or ""))
        if ship["status"] == "done" and o.status == "open":
            o.status, o.shipped_on = "shipped", ship["done_on"] or ctx.now
            sc.event(db, None, o, "shipped", f"{o.shipped_on} 全部出貨", tell=not quiet)
            if not quiet:
                on_time = "，準時" if o.shipped_on <= o.due_on else f"，比交期晚 {(o.shipped_on - o.due_on).days} 天"
                notify(db, [o.sales, o.created_by], f"訂單已出貨：{label(o)}", f"{models_text(o)}，{o.shipped_on} 出貨{on_time}。",
                       link(o), exclude=user)
        elif ship["status"] != "done" and o.status == "shipped":
            o.status, o.shipped_on = "open", None
            sc.event(db, None, o, "unship", "出貨紀錄已取消，訂單改回進行中")
        elif not quiet and ship["count"] and count > old.get("shipped", 0) and ship["status"] != "done":
            text = f"已出 {count}／{ship['count']['total']} 台"
            sc.event(db, None, o, "part_shipped", text, done=count, total=ship["count"]["total"])
            notify(db, [o.sales, o.created_by], f"訂單部分出貨：{label(o)}", f"{text}，交期 {o.due_on}。", link(o), exclude=user)
        if risk != "ok" and risk not in new["told"]:
            new["told"].append(risk)
            sc.event(db, None, o, risk, "；".join(reasons), tell=not quiet)
            if not quiet:
                title = f"訂單已逾期：{label(o)}" if risk == "late" else f"訂單可能延誤：{label(o)}"
                notify(db, [o.sales, *sc.leads(db), o.project.owner if o.project else None], title, "\n".join(f"・{x}" for x in reasons), link(o))
        elif risk == "ok" and old.get("risk", "ok") != "ok" and o.status == "open":
            sc.event(db, None, o, "recovered", "已回到正常進度")
        if new != old:
            o.snapshot = new
            changed += 1
    db.flush()
    return changed


# ---------------------------------------------------------------- 帶入與匯出


def prefill(db: Session, user: User, customer: str = "", model: str = "", inquiry_id: int | None = None) -> dict:
    """登錄藍單時的預設內容：已接單的詢價，或同客戶（同機型）的上一張。"""
    if not sc.is_design(user):
        raise TaskError(403, "藍單由設計部登錄")
    if inquiry_id:
        from app.services.inquiries import PRODUCT_TYPES

        q = _inquiry(db, user, inquiry_id)
        spec = "；".join(f"{i['label']} {i.get('value') if i.get('value') is not None else i.get('note') or ''}{i.get('unit') or ''}".strip()
                        for i in q.items or [])
        owner = q.created_by if q.created_by and not permissions.can(q.created_by, "projects", "edit") else sc.owner_of(db, q.customer)
        return {"source": f"詢價 {q.number}", "customer": q.customer, "sales": sc.person(owner), "inquiry_id": q.id, "project_id": q.project_id,
                "special": "", "design_need": "new" if q.project_id else "reuse",
                "lines": [{"model": PRODUCT_TYPES[q.product_type], "quantity": q.quantity or 1, "accessory": False, "spec": spec, "part_no": ""}]}
    name = customer.strip()
    owner = sc.owner_of(db, name)
    stmt = select(SalesOrder).where(func.lower(SalesOrder.customer) == name.lower()).options(selectinload(SalesOrder.lines))
    if model.strip():
        stmt = stmt.where(SalesOrder.lines.any(func.lower(SalesOrderLine.model) == model.strip().lower()))
    last = db.scalar(stmt.order_by(SalesOrder.id.desc()).limit(1)) if name else None
    data = {"source": "", "customer": name, "sales": sc.person(owner), "inquiry_id": None, "project_id": None, "special": "", "lines": []}
    if last is None:
        return data
    return {**data, "source": f"藍單 {last.number}（{last.ordered_on}）", "special": last.special, "design_need": "reuse",
            "lines": [{"model": x.model, "quantity": x.quantity, "accessory": x.accessory, "spec": x.spec, "part_no": x.part_no} for x in last.lines]}


def export_xlsx(db: Session, user: User, tab: str, q: str, sales_id: int | None) -> bytes:
    from openpyxl import Workbook

    from app.services.ecn_effectivity import _sheet

    rows = search(db, user, tab, q, sales_id)
    wb = Workbook()
    head = ["藍單號", "客戶", "機型與數量", "負責業務", "接單日", "交期", "預計出貨日", "出貨日", "狀態", "目前階段", "交期狀況", "原因", "專案"]
    _sheet(wb, "訂單", head,
           [[r["number"], r["customer"], r["models"], r["sales"]["display_name"] if r["sales"] else "", r["ordered_on"], r["due_on"],
             r["expected_on"], r["shipped_on"], r["status_label"], r["stage_label"], r["risk_label"] if r["status"] == "open" else "",
             "；".join(r["reasons"]), r["project"]["code"] if r["project"] else ""] for r in rows],
           [14, 22, 34, 12, 12, 12, 12, 12, 10, 12, 10, 40, 14], first=True)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

"""首頁儀表板與管理報表（P14）。

所有時間在資料庫存 UTC；分組前換成 PDM_TIMEZONE 的本地時間。統計在 Python 計算，SQLite 與 PostgreSQL 結果相同。
"""

import io
import statistics
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, or_, select, union
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.models import (
    ChangeNotice,
    ChangeNoticeItem,
    ChangeRequest,
    CheckOut,
    Delegation,
    DocState,
    Document,
    DocumentVersion,
    ECNStatus,
    ECRStatus,
    Notification,
    Project,
    ReviewItem,
    ReviewRequest,
    ReviewStatus,
    ReviewStep,
    ReviewStepGroup,
    StepStatus,
    User,
    utcnow,
)
from app.services import pdf_brand, workflow

DOC_STATES = ["in_work", "in_review", "released", "obsolete"]
PRIORITIES = ["urgent", "high", "normal", "low"]
NO_PROJECT = 0  # 「未指定專案」


def tz():
    try:
        return ZoneInfo(get_settings().timezone)
    except (ZoneInfoNotFoundError, ValueError):
        return timezone(timedelta(hours=8))


def local(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:  # SQLite 讀回來沒有時區，存的是 UTC
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(tz())


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def days_between(a: datetime, b: datetime) -> float:
    return (_aware(b) - _aware(a)).total_seconds() / 86400


def today() -> date:
    return datetime.now(tz()).date()


def default_range() -> tuple[date, date]:
    end = today()
    start = (end.replace(day=1) - timedelta(days=1)).replace(day=1)
    for _ in range(4):  # 含本月共 6 個月
        start = (start - timedelta(days=1)).replace(day=1)
    return start, end


def _utc_bounds(start: date, end: date) -> tuple[datetime, datetime]:
    """本地日期區間（含頭尾）轉成 UTC 時間（end 為隔天 0 點，不含）。"""
    z = tz()
    return (
        datetime.combine(start, time.min, z).astimezone(timezone.utc),
        datetime.combine(end + timedelta(days=1), time.min, z).astimezone(timezone.utc),
    )


def _in_range(dt: datetime | None, lo: datetime, hi: datetime) -> bool:
    return dt is not None and lo <= _aware(dt) < hi


def months(start: date, end: date) -> list[str]:
    out, d = [], start.replace(day=1)
    while d <= end:
        out.append(d.strftime("%Y-%m"))
        d = (d + timedelta(days=32)).replace(day=1)
    return out


def _round(x: float | None, n: int = 1) -> float | None:
    return None if x is None else round(x, n)


# ---------------------------------------------------------------- 首頁（個人）


def _doc_brief(d: Document) -> dict:
    return {"id": d.id, "number": d.full_number, "title": d.title, "doc_type": d.doc_type.value, "state": d.state.value}


def _review_brief(r: ReviewRequest, acting_for: list[User] | None = None) -> dict:
    step = r.active_step or next((s for s in r.steps if s.order == r.current_step), None)
    return {
        "id": r.id,
        "number": r.number,
        "title": r.title,
        "kind": r.kind.value,
        "status": r.status.value,
        "step": step.name if step else None,
        "submitted_by": r.submitted_by.display_name,
        "created_at": r.created_at,
        "acting_for": [u.display_name for u in acting_for or []],
    }


def my_dashboard(db: Session, user: User, limit: int = 10) -> dict:
    now = utcnow()
    pending = workflow.pending_for(db, user)
    returned = workflow.returned_for(db, user)
    checkouts = db.scalars(
        select(CheckOut).where(CheckOut.user_id == user.id).options(selectinload(CheckOut.document)).order_by(CheckOut.checked_out_at)
    ).all()
    ecrs = db.scalars(
        select(ChangeRequest)
        .where(
            ChangeRequest.raised_by_id == user.id,
            ChangeRequest.status.in_([ECRStatus.draft, ECRStatus.returned, ECRStatus.in_review, ECRStatus.approved]),
        )
        .order_by(ChangeRequest.id.desc())
    ).all()
    ecns = db.scalars(
        select(ChangeNotice).where(ChangeNotice.created_by_id == user.id, ChangeNotice.status == ECNStatus.open).order_by(ChangeNotice.id.desc())
    ).all()
    since = now - timedelta(days=7)
    released = db.scalars(
        select(DocumentVersion)
        .where(DocumentVersion.released_at >= since)
        .options(selectinload(DocumentVersion.document))
        .order_by(DocumentVersion.released_at.desc())
        .limit(limit)
    ).all()
    unread = db.scalar(select(func.count()).select_from(Notification).where(Notification.user_id == user.id, Notification.read_at.is_(None))) or 0
    from app.services import deliverables, field_reports, numbering, paper_copies, periodic_review, submittals, transmittals

    n_deliv, n_overdue, my_deliv = deliverables.for_user(db, user, limit)
    from app.services import overtime, weekly_reports, work_tasks

    n_tasks, n_tasks_overdue, my_tasks = work_tasks.for_user(db, user, limit)
    n_trans, n_trans_overdue, my_trans = transmittals.for_user(db, user, limit)
    n_fr, my_fr = field_reports.for_user(db, user, limit)
    n_pr, my_pr = periodic_review.for_user(db, user, limit)
    n_sb, n_sb_overdue, my_sb = submittals.for_user(db, user, limit)
    n_pc, n_loans, my_pc, my_loans = paper_copies.for_user(db, user, limit)
    from app.services import design_reviews

    my_dr = design_reviews.search_actions(db, owner_id=user.id, status="open")
    from app.services import gates

    my_gates = gates.my_counts(db, user)
    from app.services import control_plans, machine_params
    from app.services import assembly, feedback, gauges, quality, ship_docs, service, spc, go_live, maintenance, rollout

    t = workflow.today()
    dels = db.scalars(
        select(Delegation)
        .where(or_(Delegation.user_id == user.id, Delegation.delegate_id == user.id), Delegation.ends_on >= t, Delegation.starts_on <= t + timedelta(days=1))
        .options(selectinload(Delegation.user), selectinload(Delegation.delegate))
    ).all()
    return {
        "counts": {
            "pending": len(pending),
            "returned": len(returned),
            "checkouts": len(checkouts),
            "ecrs": len(ecrs),
            "ecns": len(ecns),
            "unread": unread,
            "tasks": n_tasks,
            "tasks_overdue": n_tasks_overdue,
            "deliverables": n_deliv,
            "deliverables_overdue": n_overdue,
            "transmittals": n_trans,
            "transmittals_overdue": n_trans_overdue,
            "numbers_expiring": numbering.expiring_count(db, user),
            "field_reports": n_fr,
            "periodic_review": n_pr,
            "submittals": n_sb,
            "submittals_overdue": n_sb_overdue,
            "paper_recall": n_pc,
            "paper_loans": n_loans,
            "dr_actions": len(my_dr),
            "dr_actions_overdue": sum(1 for a in my_dr if design_reviews.overdue_days(a) > 0),
            "gates_to_sign": len(my_gates["gates_to_sign"]),
            "gate_conditions": len(my_gates["gate_conditions"]),
            "gate_conditions_overdue": sum(1 for c in my_gates["gate_conditions"] if c["overdue"]),
            "go_live": go_live.pending_for(db, user),
            **overtime.counts_for(db, user),
            **weekly_reports.counts_for(db, user),
            **feedback.counts_for(db, user),
            **maintenance.counts_for(db, user),
            **rollout.counts_for(db, user),
            **assembly.counts_for(db, user),
            **ship_docs.counts_for(db, user),
            **service.counts_for(db, user),
            **quality.counts_for(db, user),
            **gauges.counts_for(db, user),
            **spc.counts_for(db, user),
            **control_plans.counts_for(db, user),
            **machine_params.counts_for(db, user),
            **_training_counts(db, user),
            **_inquiry_counts(db, user),
            **_sales_counts(db, user),
        },
        "machine_params_deviation": machine_params.deviations_for(db, user, limit),
        "paper_recall": my_pc,
        "gates_to_sign": my_gates["gates_to_sign"][:limit],
        "gate_conditions": my_gates["gate_conditions"][:limit],
        "paper_loans": my_loans,
        "field_reports": my_fr,
        "periodic_review": my_pr,
        "submittals": my_sb,
        "tasks": my_tasks,
        "deliverables": my_deliv,
        "transmittals": my_trans,
        "pending": [_review_brief(r, [u for u in opts if u.id != user.id]) for r, opts in pending[:limit]],
        "returned": [_review_brief(r) for r in returned[:limit]],
        "checkouts": [
            {**_doc_brief(c.document), "checked_out_at": c.checked_out_at, "days": int(days_between(c.checked_out_at, now)), "note": c.note}
            for c in checkouts[:limit]
        ],
        "ecrs": [{"id": e.id, "number": e.number, "title": e.title, "status": e.status.value, "priority": e.priority} for e in ecrs[:limit]],
        "ecns": [{"id": e.id, "number": e.number, "title": e.title, "created_at": e.created_at} for e in ecns[:limit]],
        "released": [
            {**_doc_brief(v.document), "version_id": v.id, "revision": v.revision, "released_at": v.released_at} for v in released
        ],
        "delegations": [
            {
                "role": "delegate" if d.delegate_id == user.id else "owner",
                "user": d.user.display_name,
                "delegate": d.delegate.display_name,
                "starts_on": d.starts_on,
                "ends_on": d.ends_on,
            }
            for d in dels
        ],
    }


# ---------------------------------------------------------------- 1. 專案文件進度


def latest_revisions(db: Session, doc_ids: list[int]) -> dict[int, str]:
    """文件 id → 最新版次（分批查詢，避免載入全部版次）。"""
    out: dict[int, str] = {}
    for i in range(0, len(doc_ids), 1000):
        chunk = doc_ids[i:i + 1000]
        latest = select(func.max(DocumentVersion.id)).where(DocumentVersion.document_id.in_(chunk)).group_by(DocumentVersion.document_id)
        out.update(dict(db.execute(select(DocumentVersion.document_id, DocumentVersion.revision).where(DocumentVersion.id.in_(latest))).all()))
    return out


def project_progress(db: Session, project_id: int | None = None, list_limit: int = 200) -> list[dict]:
    """各專案文件數（依狀態、類型）與未發行清單。P73：改在資料庫分組計數，不再載入全部文件與版次。"""
    projects = {p.id: p for p in db.scalars(select(Project).order_by(Project.code)).all()}
    scope = []
    if project_id is not None:
        scope = [Document.project_id == project_id] if project_id else [Document.project_id.is_(None)]
    rows: dict[int, dict] = {}

    def row(pid: int) -> dict:
        if pid not in rows:
            p = projects.get(pid)
            rows[pid] = {
                "project_id": pid,
                "code": p.code if p else "",
                "name": p.name if p else "未指定專案",
                "total": 0,
                "states": dict.fromkeys(DOC_STATES, 0),
                "types": {},
                "unreleased": [],
            }
        return rows[pid]

    if project_id is None:
        for pid in projects:
            row(pid)
    elif project_id:
        row(project_id)
    counts = db.execute(
        select(Document.project_id, Document.doc_type, Document.state, func.count())
        .where(*scope).group_by(Document.project_id, Document.doc_type, Document.state)
    ).all()
    for pid, dt, st, n in counts:
        r = row(pid or NO_PROJECT)
        r["total"] += n
        r["states"][st.value] += n
        t = r["types"].setdefault(dt.value, dict.fromkeys(DOC_STATES, 0))
        t[st.value] += n
    # 未發行清單：每個專案最久沒更新的 list_limit 份
    rn = func.row_number().over(partition_by=Document.project_id, order_by=(Document.updated_at, Document.id)).label("rn")
    ranked = select(Document.id.label("id"), rn).where(Document.state.in_([DocState.in_work, DocState.in_review]), *scope).subquery()
    docs = db.scalars(select(Document).join(ranked, ranked.c.id == Document.id).where(ranked.c.rn <= list_limit)
                      .order_by(Document.updated_at, Document.id)).all()
    revs = latest_revisions(db, [d.id for d in docs])
    for d in docs:
        rev = revs.get(d.id, "")
        number = f"{d.doc_number}{rev}" if d.revision_in_number else (d.doc_number or "")
        row(d.project_id or NO_PROJECT)["unreleased"].append(
            {"id": d.id, "number": number, "title": d.title, "doc_type": d.doc_type.value, "state": d.state.value, "revision": rev,
             "updated_at": d.updated_at})
    from app.services import deliverables

    dstats = deliverables.project_stats(db, project_id or None)
    out = []
    for r in rows.values():
        r["deliverables"] = dstats.get(r["project_id"])
        active = r["total"] - r["states"]["obsolete"]
        r["release_ratio"] = _round(r["states"]["released"] / active, 3) if active else None
        r["unreleased"].sort(key=lambda x: _aware(x["updated_at"]))
        out.append(r)
    # 有專案的依代碼，「未指定專案」放最後
    return sorted(out, key=lambda r: (r["project_id"] == NO_PROJECT, r["code"]))


# ---------------------------------------------------------------- 2. 審核耗時與卡關


def _review_projects(r: ReviewRequest) -> set[int]:
    ids = {it.document.project_id or NO_PROJECT for it in r.items}
    if r.ecr is not None:
        ids.add(r.ecr.project_id or NO_PROJECT)
    return ids


def _proj_cond(col, project_id: int):
    return col == project_id if project_id else col.is_(None)


def _review_ids_in_project(project_id: int):
    """與 _review_projects 相同規則的 SQL：審核項目文件或 ECR 屬於該專案的審核單 id（P73）。"""
    return union(
        select(ReviewItem.request_id).join(Document, ReviewItem.document_id == Document.id).where(_proj_cond(Document.project_id, project_id)),
        select(ReviewRequest.id).join(ChangeRequest, ReviewRequest.ecr_id == ChangeRequest.id)
        .where(_proj_cond(ChangeRequest.project_id, project_id)),
    )


def _ecn_ids_in_project(project_id: int):
    """與 _ecn_project 相同規則的 SQL。"""
    return union(
        select(ChangeNoticeItem.ecn_id).join(Document, ChangeNoticeItem.document_id == Document.id)
        .where(_proj_cond(Document.project_id, project_id)),
        select(ChangeNotice.id).join(ChangeRequest, ChangeNotice.ecr_id == ChangeRequest.id)
        .where(_proj_cond(ChangeRequest.project_id, project_id)),
    )


def _match_project(r: ReviewRequest, project_id: int | None) -> bool:
    return project_id is None or project_id in _review_projects(r)


def step_timings(r: ReviewRequest, now: datetime | None = None) -> list[dict]:
    """推算每一關每一輪的耗時：開始 = 這一輪第一筆簽核之前，整張單最後一個事件（送審或任何簽核）；
    結束 = 這一輪最後一筆簽核。進行中的關卡結束時間為 now（標 active）。"""
    now = now or utcnow()
    decisions = sorted((d for s in r.steps for d in s.decisions), key=lambda d: (_aware(d.decided_at), d.id))
    by_step_round: dict[tuple[int, int], list] = defaultdict(list)
    for d in decisions:
        by_step_round[(d.step_id, d.round)].append(d)
    steps = {s.id: s for s in r.steps}
    out = []

    def start_before(t: datetime, exclude: set[int]) -> datetime:
        prev = [_aware(d.decided_at) for d in decisions if d.id not in exclude and _aware(d.decided_at) <= t]
        return max(prev + [_aware(r.created_at)])

    for (step_id, rnd), ds in by_step_round.items():
        ids = {d.id for d in ds}
        first, last = _aware(ds[0].decided_at), _aware(ds[-1].decided_at)
        s = steps[step_id]
        active = r.status == ReviewStatus.in_progress and s.status == StepStatus.active and s.round == rnd
        begin = start_before(first, ids)
        end = now if active else last
        out.append({"step": s.name, "order": s.order, "round": rnd, "start": begin, "end": end, "days": days_between(begin, end), "active": active})
    # 進行中但還沒有人簽的關卡
    if r.status == ReviewStatus.in_progress:
        s = r.active_step
        if s and (s.id, s.round) not in by_step_round:
            begin = max([_aware(d.decided_at) for d in decisions] + [_aware(r.created_at)])
            out.append({"step": s.name, "order": s.order, "round": s.round, "start": begin, "end": now, "days": days_between(begin, now), "active": True})
    return sorted(out, key=lambda x: x["start"])


def review_stats(db: Session, start: date, end: date, project_id: int | None = None, stuck_days: float = 3) -> dict:
    lo, hi = _utc_bounds(start, end)
    now = utcnow()
    opts = [
        selectinload(ReviewRequest.steps).selectinload(ReviewStep.decisions),
        selectinload(ReviewRequest.steps).selectinload(ReviewStep.groups).selectinload(ReviewStepGroup.group),
        selectinload(ReviewRequest.submitted_by),
    ]
    if project_id is not None:  # 依專案篩選才需要審核項目的文件與 ECR
        opts += [selectinload(ReviewRequest.items).selectinload(ReviewItem.document), selectinload(ReviewRequest.ecr)]
    reqs = db.scalars(
        select(ReviewRequest).options(*opts)
        # P73：只載入期間內建立的單與目前進行中的單（卡關），不載入全部歷史
        .where(or_(ReviewRequest.created_at.between(lo - timedelta(days=1), hi + timedelta(days=1)),
                   ReviewRequest.status == ReviewStatus.in_progress),
               *([ReviewRequest.id.in_(_review_ids_in_project(project_id))] if project_id is not None else []))
    ).all()
    reqs = [r for r in reqs if _match_project(r, project_id)]
    period = [r for r in reqs if _in_range(r.created_at, lo, hi)]
    status = Counter(r.status.value for r in period)
    closed = [r for r in period if r.closed_at and r.status in (ReviewStatus.approved, ReviewStatus.rejected)]
    durations = [days_between(r.created_at, r.closed_at) for r in closed]
    decided = status["approved"] + status["rejected"]

    per_step: dict[str, list[float]] = defaultdict(list)
    for r in period:
        for t in step_timings(r, now):
            if not t["active"]:
                per_step[t["step"]].append(t["days"])
    steps = [
        {"step": name, "count": len(v), "avg_days": _round(statistics.mean(v)), "max_days": _round(max(v))}
        for name, v in sorted(per_step.items(), key=lambda kv: -statistics.mean(kv[1]))
    ]

    stuck = []
    for r in reqs:  # 卡關看目前所有進行中的單，不限期間
        if r.status != ReviewStatus.in_progress:
            continue
        act = next((t for t in step_timings(r, now) if t["active"]), None)
        if act and act["days"] >= stuck_days:
            s = r.active_step
            stuck.append(
                {
                    "id": r.id,
                    "number": r.number,
                    "title": r.title,
                    "step": act["step"],
                    "waiting_days": _round(act["days"]),
                    "groups": [g.group.name for g in s.groups] if s else [],
                    "submitted_by": r.submitted_by.display_name,
                }
            )
    stuck.sort(key=lambda x: -x["waiting_days"])
    return {
        "total": len(period),
        "status": {k: status.get(k, 0) for k in ("in_progress", "returned", "approved", "rejected", "cancelled")},
        "approval_rate": _round(status["approved"] / decided, 3) if decided else None,
        "duration": {
            "count": len(durations),
            "avg_days": _round(statistics.mean(durations)) if durations else None,
            "median_days": _round(statistics.median(durations)) if durations else None,
            "max_days": _round(max(durations)) if durations else None,
        },
        "steps": steps,
        "stuck_days": stuck_days,
        "stuck": stuck,
    }


# ---------------------------------------------------------------- 3. ECR／ECN


def _ecn_project(n: ChangeNotice) -> set[int]:
    ids = {it.document.project_id or NO_PROJECT for it in n.items}
    if n.ecr is not None:
        ids.add(n.ecr.project_id or NO_PROJECT)
    return ids


def change_stats(db: Session, start: date, end: date, project_id: int | None = None) -> dict:
    lo, hi = _utc_bounds(start, end)
    pad = timedelta(days=1)
    # P73：只載入期間內建立、期間內結案或目前未結的 ECR／ECN
    ecrs = db.scalars(select(ChangeRequest).options(selectinload(ChangeRequest.raised_by)).where(
        or_(ChangeRequest.created_at.between(lo - pad, hi + pad), ChangeRequest.status.not_in([ECRStatus.closed, ECRStatus.rejected])))).all()
    if project_id is not None:
        ecrs = [e for e in ecrs if (e.project_id or NO_PROJECT) == project_id]
    ecns = db.scalars(
        select(ChangeNotice).options(
            selectinload(ChangeNotice.items).selectinload(ChangeNoticeItem.document),
            selectinload(ChangeNotice.items).selectinload(ChangeNoticeItem.to_version),
            selectinload(ChangeNotice.ecr),
        ).where(or_(ChangeNotice.created_at.between(lo - pad, hi + pad), ChangeNotice.closed_at.between(lo - pad, hi + pad),
                    ChangeNotice.status == ECNStatus.open))
    ).all()
    if project_id is not None:
        ecns = [n for n in ecns if project_id in _ecn_project(n)]
    period_ecr = [e for e in ecrs if _in_range(e.created_at, lo, hi)]
    matrix = {s.value: dict.fromkeys(PRIORITIES, 0) for s in ECRStatus}
    for e in period_ecr:
        matrix[e.status.value][e.priority if e.priority in PRIORITIES else "normal"] += 1
    opened = [n for n in ecns if _in_range(n.created_at, lo, hi)]
    closed = [n for n in ecns if _in_range(n.closed_at, lo, hi)]
    close_days = [days_between(n.created_at, n.closed_at) for n in closed]
    open_ecr = [e for e in ecrs if e.status not in (ECRStatus.closed, ECRStatus.rejected)]
    open_ecn = [n for n in ecns if n.status == ECNStatus.open]
    return {
        "ecr_total": len(period_ecr),
        "ecr_matrix": matrix,
        "ecn_opened": len(opened),
        "ecn_closed": len(closed),
        "ecn_avg_close_days": _round(statistics.mean(close_days)) if close_days else None,
        "open_ecrs": [
            {"id": e.id, "number": e.number, "title": e.title, "status": e.status.value, "priority": e.priority,
             "raised_by": e.raised_by.display_name, "age_days": _round(days_between(e.created_at, utcnow()))}
            for e in sorted(open_ecr, key=lambda e: _aware(e.created_at))
        ],
        "open_ecns": [
            {"id": n.id, "number": n.number, "title": n.title, "documents": len(n.items),
             "released": sum(1 for it in n.items if it.to_version and it.to_version.released_at), "age_days": _round(days_between(n.created_at, utcnow()))}
            for n in sorted(open_ecn, key=lambda n: _aware(n.created_at))
        ],
    }


# ---------------------------------------------------------------- 4. 每月趨勢


def _sql_zone(db: Session) -> str | None:
    """Postgres 且時區名稱有效時回傳時區名稱（給 SQL 的 timezone()），否則 None（改在 Python 計算）。"""
    if db.get_bind().dialect.name != "postgresql":
        return None
    name = get_settings().timezone
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return None
    return name


def monthly_trend(db: Session, start: date, end: date, project_id: int | None = None) -> dict:
    lo, hi = _utc_bounds(start, end)
    keys = months(start, end)
    series = {k: dict.fromkeys(keys, 0) for k in ("documents", "releases", "reviews", "ecns")}

    def add(name: str, dt: datetime | None):
        if _in_range(dt, lo, hi):
            m = local(dt).strftime("%Y-%m")
            if m in series[name]:
                series[name][m] += 1

    def proj_ok(pid: int | None) -> bool:
        return project_id is None or (pid or NO_PROJECT) == project_id

    pad = timedelta(days=1)
    zone = _sql_zone(db)
    if zone:
        # P73：Postgres 直接在資料庫依當地月份分組計數（10 萬份文件時不必把每一列讀回來）
        for name, col, stmt in (
            ("documents", Document.created_at, select(Document.project_id).select_from(Document)),
            ("releases", DocumentVersion.released_at,
             select(Document.project_id).select_from(DocumentVersion).join(Document, DocumentVersion.document_id == Document.id)),
        ):
            month = func.to_char(func.timezone(zone, col), "YYYY-MM")
            q = stmt.add_columns(month, func.count()).where(col >= lo, col < hi).group_by(Document.project_id, month)
            for pid, m, n in db.execute(q).all():
                if proj_ok(pid) and m in series[name]:
                    series[name][m] += n
    else:
        # 只取需要的欄位，不載入整筆文件與版次
        for created, pid in db.execute(select(Document.created_at, Document.project_id)
                                       .where(Document.created_at.between(lo - pad, hi + pad))).all():
            if proj_ok(pid):
                add("documents", created)
        for released, pid in db.execute(
            select(DocumentVersion.released_at, Document.project_id).join(Document, DocumentVersion.document_id == Document.id)
            .where(DocumentVersion.released_at.between(lo - pad, hi + pad))
        ).all():
            if proj_ok(pid):
                add("releases", released)
    # P73：只取建立時間；依專案時用 SQL 篩選，不載入審核單與 ECN 的明細
    rq = select(ReviewRequest.created_at).where(ReviewRequest.created_at.between(lo - pad, hi + pad))
    nq = select(ChangeNotice.created_at).where(ChangeNotice.created_at.between(lo - pad, hi + pad))
    if project_id is not None:
        rq = rq.where(ReviewRequest.id.in_(_review_ids_in_project(project_id)))
        nq = nq.where(ChangeNotice.id.in_(_ecn_ids_in_project(project_id)))
    for (created,) in db.execute(rq).all():
        add("reviews", created)
    for (created,) in db.execute(nq).all():
        add("ecns", created)
    return {"months": keys, "series": {k: [v[m] for m in keys] for k, v in series.items()}}


# 畫面上的清單（P73）：資料多時只回前幾筆，完整內容用「匯出 Excel」
LIST_PATHS = (("reviews", "stuck"), ("changes", "open_ecrs"), ("changes", "open_ecns"), ("deliverables", "overdue"),
              ("field_reports", "open"))
HIDDEN_PROJECT = -1  # 不存在的專案編號：職務看不到的模組用它取得空的統計
PROJECT_LIST_CAP = 20  # 畫面上每個專案的未發行清單筆數（總數看 states 的 in_work + in_review）


def summary(db: Session, start: date, end: date, project_id: int | None = None, stuck_days: float = 3, with_rows: bool = False,
            list_cap: int | None = None) -> dict:
    """list_cap：每個清單最多回幾筆（畫面用）；None 為全部（匯出 Excel）。被截斷的清單總數放在 list_totals。"""
    from app.services import field_reports

    # P104：看不到的模組用查無資料的專案編號取得空的統計，並在 hidden 列出，畫面才不會把 0 當成真的沒有
    from app.services import permissions

    shown = {m: permissions.session_can(db, m) for m in ("projects", "documents", "release", "change", "service")}

    def pid(module: str) -> int | None:
        return project_id if shown[module] else HIDDEN_PROJECT

    fr = field_reports.report_stats(db, start, end, pid("service"))
    rows, old_ids = fr.pop("_rows"), fr.pop("_old_ids")
    if with_rows:
        fr["_rows"], fr["_old_ids"] = rows, old_ids
    projects = project_progress(db, project_id, **({"list_limit": PROJECT_LIST_CAP} if list_cap else {})) if shown["projects"] else []
    trend = monthly_trend(db, start, end, project_id)
    for key, module in (("documents", "documents"), ("releases", "documents"), ("reviews", "release"), ("ecns", "change")):
        if not shown[module]:
            trend["series"][key] = [0] * len(trend["months"])
    if not shown["documents"]:
        for p in projects:
            p["unreleased"] = []
    out = {
        "start": start,
        "end": end,
        "project_id": project_id,
        "timezone": get_settings().timezone,
        "projects": projects,
        "reviews": review_stats(db, start, end, pid("release"), stuck_days),
        "changes": change_stats(db, start, end, pid("change")),
        "trend": trend,
        "deliverables": _deliverable_stats(db, start, end, pid("projects")),
        "field_reports": fr,
        "list_totals": {},
        "hidden": [permissions.MODULES[m][0] for m, ok in shown.items() if not ok],
    }
    if list_cap:
        for sec, key in LIST_PATHS:
            items = out[sec].get(key)
            if isinstance(items, list) and len(items) > list_cap:
                out["list_totals"][f"{sec}.{key}"] = len(items)
                out[sec][key] = items[:list_cap]
    return out


def _deliverable_stats(db: Session, start: date, end: date, project_id: int | None) -> dict:
    from app.services import deliverables

    return deliverables.report_stats(db, start, end, project_id)


# ---------------------------------------------------------------- 匯出 Excel

STATE_LABEL = {"in_work": "工作中", "in_review": "審核中", "released": "已發行", "obsolete": "作廢"}
ECR_LABEL = {"draft": "草稿", "in_review": "審核中", "approved": "核准", "rejected": "退回", "closed": "結案", "returned": "退回修改"}
PRIORITY_LABEL = {"urgent": "緊急", "high": "高", "normal": "一般", "low": "低"}
TYPE_LABEL = {"model_3d": "3D 模型", "drawing_2d": "2D 圖面", "standard": "設計規範", "form": "表單範本", "catalog": "型錄",
              "calculation": "計算書", "other": "其他"}


def export_excel(data: dict, project_label: str) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    head_fill = PatternFill("solid", fgColor=pdf_brand.XLSX_HEAD)
    title = f"PDM 報表｜{data['start']}～{data['end']}｜{project_label}｜時區 {data['timezone']}"

    def sheet(ws, name: str, headers: list[str], rows: list[list], widths: list[int]):
        ws.title = name
        ws.append([title])
        ws["A1"].font = Font(bold=True, size=12)
        ws.append(headers)
        for c in ws[2]:
            c.font = Font(bold=True)
            c.fill = head_fill
            c.alignment = Alignment(vertical="center")
        for r in rows:
            ws.append(r)
        for i, w in enumerate(widths):
            ws.column_dimensions[chr(65 + i)].width = w
        ws.freeze_panes = "A3"

    p_rows = []
    for p in data["projects"]:
        s = p["states"]
        ratio = f"{p['release_ratio'] * 100:.0f}%" if p["release_ratio"] is not None else "—"
        dl = p.get("deliverables") or {}
        d_ratio = f"{dl['ratio'] * 100:.0f}%" if dl.get("ratio") is not None else "—"
        p_rows.append([p["code"], p["name"], p["total"], s["in_work"], s["in_review"], s["released"], s["obsolete"], ratio,
                       dl.get("total", 0), d_ratio, dl.get("overdue", 0)])
    sheet(
        wb.active,
        "專案進度",
        ["專案代碼", "專案名稱", "文件數", "工作中", "審核中", "已發行", "作廢", "發行比例", "交付項目", "交付完成率", "交付逾期"],
        p_rows,
        [12, 24, 8, 8, 8, 8, 8, 10, 10, 10, 10],
    )

    unrel = [
        [p["code"] or "—", p["name"], u["number"], u["title"], TYPE_LABEL.get(u["doc_type"], u["doc_type"]), STATE_LABEL[u["state"]],
         local(u["updated_at"]).strftime("%Y-%m-%d %H:%M")]
        for p in data["projects"] for u in p["unreleased"]
    ]
    sheet(wb.create_sheet(), "未發行文件", ["專案代碼", "專案名稱", "文件編號", "名稱", "類型", "狀態", "最後更新"], unrel, [12, 20, 18, 28, 10, 8, 18])

    rv = data["reviews"]
    d = rv["duration"]
    rate = f"{rv['approval_rate'] * 100:.0f}%" if rv["approval_rate"] is not None else "—"
    rows = [
        ["送審件數", rv["total"]],
        ["進行中", rv["status"]["in_progress"]],
        ["退回修改中", rv["status"]["returned"]],
        ["通過", rv["status"]["approved"]],
        ["不同意結案", rv["status"]["rejected"]],
        ["撤回", rv["status"]["cancelled"]],
        ["通過率", rate],
        ["結案平均天數", d["avg_days"]],
        ["結案中位數天數", d["median_days"]],
        ["結案最長天數", d["max_days"]],
        [],
        ["關卡", "次數", "平均天數", "最長天數"],
        *[[s["step"], s["count"], s["avg_days"], s["max_days"]] for s in rv["steps"]],
    ]
    sheet(wb.create_sheet(), "審核", ["項目", "數值", "", ""], rows, [16, 10, 10, 10])
    sheet(
        wb.create_sheet(),
        "卡關清單",
        ["審核單", "標題", "目前關卡", "已等待天數", "待簽群組", "送審人"],
        [[s["number"], s["title"], s["step"], s["waiting_days"], "、".join(s["groups"]), s["submitted_by"]] for s in rv["stuck"]],
        [14, 30, 14, 10, 20, 10],
    )

    ch = data["changes"]
    rows = [[ECR_LABEL.get(st, st), *[ch["ecr_matrix"][st][p] for p in PRIORITIES], sum(ch["ecr_matrix"][st].values())] for st in ch["ecr_matrix"]]
    rows += [[], ["ECN 開立", ch["ecn_opened"]], ["ECN 結案", ch["ecn_closed"]], ["ECN 平均結案天數", ch["ecn_avg_close_days"]]]
    rows += [[], ["未結 ECR", "標題", "狀態", "優先度", "提出人", "天數"]]
    rows += [[e["number"], e["title"], ECR_LABEL.get(e["status"], e["status"]), PRIORITY_LABEL.get(e["priority"], e["priority"]), e["raised_by"], e["age_days"]] for e in ch["open_ecrs"]]
    rows += [[], ["未結 ECN", "標題", "文件數", "已發行", "天數"]]
    rows += [[n["number"], n["title"], n["documents"], n["released"], n["age_days"]] for n in ch["open_ecns"]]
    sheet(wb.create_sheet(), "ECR_ECN", ["ECR 狀態", *[PRIORITY_LABEL[p] for p in PRIORITIES], "合計"], rows, [18, 28, 10, 10, 10, 8])

    dv = data["deliverables"]
    rate = f"{dv['on_time_rate'] * 100:.0f}%" if dv["on_time_rate"] is not None else "—"
    rows = [["期間內到期", dv["due"]], ["準時完成", dv["on_time"]], ["逾期完成", dv["late"]], ["尚未完成", dv["open"]], ["準時率", rate], []]
    rows += [["專案", "編號", "名稱", "負責人", "預定日期", "逾期天數"]]
    rows += [[f"{o['project']['code']} {o['project']['name']}", o["doc_number"], o["title"], o["owner"], o["due_date"], o["overdue_days"]] for o in dv["overdue"]]
    sheet(wb.create_sheet(), "交付逾期", ["項目", "數值", "", "", "", ""], rows, [22, 18, 28, 10, 12, 10])

    tr = data["trend"]
    sheet(
        wb.create_sheet(),
        "每月趨勢",
        ["月份", "新增文件", "發行版次", "送審單", "ECN 開立"],
        [[m, tr["series"]["documents"][i], tr["series"]["releases"][i], tr["series"]["reviews"][i], tr["series"]["ecns"][i]] for i, m in enumerate(tr["months"])],
        [10, 10, 10, 10, 10],
    )

    fr = data.get("field_reports")
    if fr is not None:
        from app.services import field_reports

        pct = lambda x: f"{x * 100:.0f}%" if x is not None else "—"  # noqa: E731
        rows = [
            ["回報數", fr["total"]],
            *[[field_reports.STATUS_LABEL[k], v] for k, v in fr["status"].items()],
            ["轉 ECR 比例", pct(fr["converted_ratio"])],
            ["回報舊版", fr["old_version"]],
            ["回報舊版比例", pct(fr["old_version_ratio"])],
            ["附照片比例", pct(fr["with_photos_ratio"])],
            ["首次回應平均天數", fr["response"]["avg_days"]],
            ["首次回應中位數天數", fr["response"]["median_days"]],
            ["結案平均天數", fr["resolve"]["avg_days"]],
            ["結案中位數天數", fr["resolve"]["median_days"]],
            ["結案最長天數", fr["resolve"]["max_days"]],
            [f"超過 {fr['slow_response_days']} 天才回應或未回應", fr["slow_response"]],
            [],
            ["類別", "件數", "轉 ECR", "平均結案天數"],
            *[[c["label"], c["count"], c["converted"], c["avg_resolve_days"]] for c in fr["categories"]],
            [],
            ["問題最多的圖面", "名稱", "件數", "未結", "轉 ECR", "回報舊版"],
            *[[d["doc_number"], d["title"], d["count"], d["open"], d["converted"], d["old_version"]] for d in fr["documents"]],
            [],
            ["回報來源", "件數", "轉 ECR"],
            *[[x["source"], x["count"], x["converted"]] for x in fr["sources"]],
            [],
            ["處理人", "件數", "未結", "平均結案天數"],
            *[[h["user"], h["count"], h["open"], h["avg_resolve_days"]] for h in fr["handlers"]],
            *([["（未指派）", fr["unassigned"]]] if fr["unassigned"] else []),
        ]
        sheet(wb.create_sheet(), "現場回報統計", ["項目", "數值", "", "", "", ""], rows, [24, 28, 10, 10, 10, 10])
        sheet(
            wb.create_sheet(),
            "現場回報明細",
            ["單號", "回報時間", "圖號", "名稱", "版次", "舊版", "類別", "說明", "回報者", "來源", "狀態", "處理人", "首次回應天數", "結案天數", "ECR"],
            field_reports.detail_rows(fr.get("_rows") or [], fr.get("_old_ids")),
            [10, 16, 16, 20, 6, 6, 12, 40, 10, 14, 10, 10, 12, 10, 12],
        )
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _training_counts(db, user) -> dict:
    """P92 首頁待辦：自己的訓練未完成項目、導師待確認任務與待簽核階段。"""
    from app.services import training

    return training.todo_count(db, user)


def _inquiry_counts(db, user) -> dict:
    """P93 首頁待辦：待我評估的詢價與逾期件數。"""
    from app.services import inquiries

    return inquiries.todo_count(db, user)


def _sales_counts(db, user) -> dict:
    """P109 首頁待辦：需求單待派工與待確認、藍單待核對、可能延誤的訂單。"""
    from app.services import sales_orders, sales_requests

    return {**sales_requests.counts_for(db, user), **sales_orders.counts_for(db, user)}

"""首頁儀表板與管理報表（P14）。

所有時間在資料庫存 UTC；分組前換成 PDM_TIMEZONE 的本地時間。統計在 Python 計算，SQLite 與 PostgreSQL 結果相同。
"""

import io
import statistics
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import or_, select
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
    StepStatus,
    User,
    utcnow,
)
from app.services import workflow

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
    unread = len(db.scalars(select(Notification.id).where(Notification.user_id == user.id, Notification.read_at.is_(None))).all())
    from app.services import deliverables, field_reports, numbering, paper_copies, periodic_review, submittals, transmittals

    n_deliv, n_overdue, my_deliv = deliverables.for_user(db, user, limit)
    n_trans, n_trans_overdue, my_trans = transmittals.for_user(db, user, limit)
    n_fr, my_fr = field_reports.for_user(db, user, limit)
    n_pr, my_pr = periodic_review.for_user(db, user, limit)
    n_sb, n_sb_overdue, my_sb = submittals.for_user(db, user, limit)
    n_pc, n_loans, my_pc, my_loans = paper_copies.for_user(db, user, limit)
    from app.services import design_reviews

    my_dr = design_reviews.search_actions(db, owner_id=user.id, status="open")
    from app.services import gates

    my_gates = gates.my_counts(db, user)
    from app.services import feedback, go_live, maintenance, rollout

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
            **feedback.counts_for(db, user),
            **maintenance.counts_for(db, user),
            **rollout.counts_for(db, user),
        },
        "paper_recall": my_pc,
        "gates_to_sign": my_gates["gates_to_sign"][:limit],
        "gate_conditions": my_gates["gate_conditions"][:limit],
        "paper_loans": my_loans,
        "field_reports": my_fr,
        "periodic_review": my_pr,
        "submittals": my_sb,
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


def project_progress(db: Session, project_id: int | None = None, list_limit: int = 200) -> list[dict]:
    projects = {p.id: p for p in db.scalars(select(Project).order_by(Project.code)).all()}
    stmt = select(Document).options(selectinload(Document.versions))
    if project_id is not None:
        stmt = stmt.where(Document.project_id == (project_id or None)) if project_id else stmt.where(Document.project_id.is_(None))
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
    for d in db.scalars(stmt).all():
        r = row(d.project_id or NO_PROJECT)
        r["total"] += 1
        r["states"][d.state.value] += 1
        t = r["types"].setdefault(d.doc_type.value, dict.fromkeys(DOC_STATES, 0))
        t[d.state.value] += 1
        if d.state in (DocState.in_work, DocState.in_review) and len(r["unreleased"]) < list_limit:
            r["unreleased"].append({**_doc_brief(d), "revision": d.revision, "updated_at": d.updated_at})
    from app.services import deliverables

    dstats = deliverables.project_stats(db)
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
    reqs = db.scalars(
        select(ReviewRequest).options(
            selectinload(ReviewRequest.steps).selectinload(ReviewStep.decisions),
            selectinload(ReviewRequest.steps).selectinload(ReviewStep.groups),
            selectinload(ReviewRequest.items).selectinload(ReviewItem.document),
            selectinload(ReviewRequest.ecr),
            selectinload(ReviewRequest.submitted_by),
        )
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
    ecrs = db.scalars(select(ChangeRequest).options(selectinload(ChangeRequest.raised_by))).all()
    if project_id is not None:
        ecrs = [e for e in ecrs if (e.project_id or NO_PROJECT) == project_id]
    ecns = db.scalars(
        select(ChangeNotice).options(
            selectinload(ChangeNotice.items).selectinload(ChangeNoticeItem.document),
            selectinload(ChangeNotice.items).selectinload(ChangeNoticeItem.to_version),
            selectinload(ChangeNotice.ecr),
        )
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


def monthly_trend(db: Session, start: date, end: date, project_id: int | None = None) -> dict:
    lo, hi = _utc_bounds(start, end)
    keys = months(start, end)
    series = {k: dict.fromkeys(keys, 0) for k in ("documents", "releases", "reviews", "ecns")}

    def add(name: str, dt: datetime | None):
        if _in_range(dt, lo, hi):
            m = local(dt).strftime("%Y-%m")
            if m in series[name]:
                series[name][m] += 1

    def doc_ok(d: Document) -> bool:
        return project_id is None or (d.project_id or NO_PROJECT) == project_id

    for d in db.scalars(select(Document).where(Document.created_at >= lo - timedelta(days=1))).all():
        if doc_ok(d):
            add("documents", d.created_at)
    for v in db.scalars(
        select(DocumentVersion).where(DocumentVersion.released_at >= lo - timedelta(days=1)).options(selectinload(DocumentVersion.document))
    ).all():
        if doc_ok(v.document):
            add("releases", v.released_at)
    for r in db.scalars(
        select(ReviewRequest)
        .where(ReviewRequest.created_at >= lo - timedelta(days=1))
        .options(selectinload(ReviewRequest.items).selectinload(ReviewItem.document), selectinload(ReviewRequest.ecr))
    ).all():
        if _match_project(r, project_id):
            add("reviews", r.created_at)
    for n in db.scalars(
        select(ChangeNotice).where(ChangeNotice.created_at >= lo - timedelta(days=1)).options(selectinload(ChangeNotice.items), selectinload(ChangeNotice.ecr))
    ).all():
        if project_id is None or project_id in _ecn_project(n):
            add("ecns", n.created_at)
    return {"months": keys, "series": {k: [v[m] for m in keys] for k, v in series.items()}}


def summary(db: Session, start: date, end: date, project_id: int | None = None, stuck_days: float = 3, with_rows: bool = False) -> dict:
    from app.services import field_reports

    fr = field_reports.report_stats(db, start, end, project_id)
    rows = fr.pop("_rows")
    if with_rows:
        fr["_rows"] = rows
    return {
        "start": start,
        "end": end,
        "project_id": project_id,
        "timezone": get_settings().timezone,
        "projects": project_progress(db, project_id),
        "reviews": review_stats(db, start, end, project_id, stuck_days),
        "changes": change_stats(db, start, end, project_id),
        "trend": monthly_trend(db, start, end, project_id),
        "deliverables": _deliverable_stats(db, start, end, project_id),
        "field_reports": fr,
    }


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
    head_fill = PatternFill("solid", fgColor="DDEBF7")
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
            field_reports.detail_rows(fr.get("_rows") or []),
            [10, 16, 16, 20, 6, 6, 12, 40, 10, 14, 10, 10, 12, 10, 12],
        )
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

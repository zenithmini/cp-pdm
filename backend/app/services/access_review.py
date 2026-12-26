# ruff: noqa: E501
"""帳號權限檢查（P70）：權限總覽與匯出、異常檢查、審核流程試算、離職交接。

不新增資料表：最後登入取自稽核紀錄的 login；檢查結果寫回上線驗收「全部門帳號與權限」。
"""

from __future__ import annotations

import io
import re
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    AuditLog,
    ChangeNoticeItem,
    CheckOut,
    Delegation,
    DesignReviewAction,
    Deliverable,
    Document,
    DocType,
    EcnDisposition,
    EolCase,
    Feedback,
    FieldReport,
    FmeaRow,
    GoLiveItem,
    Group,
    NumberReservation,
    NumberStatus,
    PaperCopy,
    PaperLoan,
    Project,
    PrototypeIssue,
    Requirement,
    ReviewRequest,
    ReviewStatus,
    Role,
    User,
    WorkflowStep,
    WorkflowStepGroup,
    WorkflowTemplate,
)
from app.services import audit, permissions, workflow
from app.services.notify import notify
from app.services.versioning import VersioningError

ROLE_LABELS = {"admin": "管理員", "engineer": "工程師", "viewer": "唯讀"}
SOURCE_LABELS = {"local": "本機", "ldap": "AD"}
DOC_TYPE_LABELS = {
    "model_3d": "3D 模型", "drawing_2d": "2D 圖面", "standard": "設計規範", "form": "文書表單",
    "catalog": "型錄／規格書", "calculation": "計算書", "other": "其他",
}
KIND_LABELS = {"release": "文件發行", "ecr": "工程變更（ECR）"}

MAX_ADMINS = 3
STALE_DAYS = 90
NEVER_LOGIN_GRACE_DAYS = 7
PENDING_DAYS = 3
OPEN_ENDED_DAYS = 3650  # 離職交接建立的代理：約十年，等於沒有結束日


def _admin(user: User) -> None:
    if user.role != Role.admin:
        raise HTTPException(403, "只有管理員可以使用帳號權限檢查")


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _now() -> datetime:
    return datetime.now(UTC)


def status_of(u: User) -> str:
    if u.pending_approval:
        return "pending"
    return "active" if u.is_active else "disabled"


def _working(u: User) -> bool:
    return u.is_active and not u.pending_approval


def last_logins(db: Session) -> dict[int, datetime]:
    rows = db.execute(
        select(AuditLog.user_id, func.max(AuditLog.created_at)).where(AuditLog.action == "login", AuditLog.user_id.is_not(None)).group_by(AuditLog.user_id)
    ).all()
    return {uid: _aware(at) for uid, at in rows}


def _templates(db: Session) -> list[WorkflowTemplate]:
    return list(
        db.scalars(
            select(WorkflowTemplate)
            .options(selectinload(WorkflowTemplate.steps).selectinload(WorkflowStep.groups).selectinload(WorkflowStepGroup.group).selectinload(Group.members))
            .order_by(WorkflowTemplate.is_default.desc(), WorkflowTemplate.id)
        ).all()
    )


def _groups(db: Session) -> list[Group]:
    return list(db.scalars(select(Group).options(selectinload(Group.members)).order_by(Group.name)).all())


def _condition_text(db: Session, cond: dict | None) -> str:
    c = cond or {}
    parts = []
    if c.get("kinds"):
        parts.append("限" + "、".join(KIND_LABELS.get(k, k) for k in c["kinds"]))
    if c.get("doc_types"):
        parts.append("文件類型：" + "、".join(DOC_TYPE_LABELS.get(t, t) for t in c["doc_types"]))
    if c.get("project_ids"):
        names = [p.code for p in db.scalars(select(Project).where(Project.id.in_(c["project_ids"]))).all()]
        parts.append("專案：" + "、".join(names or ["（已刪除）"]))
    if c.get("attrs_filled"):
        parts.append("需填屬性：" + "、".join(c["attrs_filled"]))
    if c.get("attrs_empty"):
        parts.append("屬性未填：" + "、".join(c["attrs_empty"]))
    return "；".join(parts)


# ---------- 異常檢查 ----------


def _uref(u: User) -> dict:
    return {"id": u.id, "name": u.display_name, "username": u.username}


def run_checks(db: Session, users: list[User] | None = None, logins: dict | None = None, templates: list | None = None,
               groups: list | None = None) -> list[dict]:
    users = users if users is not None else list(db.scalars(select(User).order_by(User.id)).all())
    logins = logins if logins is not None else last_logins(db)
    templates = templates if templates is not None else _templates(db)
    groups = groups if groups is not None else _groups(db)
    now = _now()
    out: list[dict] = []

    def add(code, level, title, detail="", users_=(), link=""):
        out.append({"code": code, "level": level, "title": title, "detail": detail, "users": [_uref(u) for u in users_], "link": link})

    default = next((t for t in templates if t.is_default), None)
    if not default or not default.steps:
        add("no_default_template", "error", "沒有可用的預設審核流程", "沒有預設範本，或預設範本沒有任何關卡；沒指定範本的專案會無法送審", link="/workflows")

    used: dict[int, Group] = {}
    for t in templates:
        for st in t.steps:
            for lane in st.groups:
                used[lane.group.id] = lane.group
                active = [m for m in lane.group.members if _working(m)]
                if len(active) == 1:
                    add("single_approver", "warning", f"關卡只有一位可簽人：{t.name}／{st.name}",
                        f"群組「{lane.group.name}」只有 {active[0].display_name}；他本人送審或請假時這關會卡住，建議再加一位或設定代理人",
                        active, "/groups")
    for g in used.values():
        if not any(_working(m) for m in g.members):
            add("empty_group", "error", f"審核群組沒有可簽人：{g.name}", "審核流程有用到這個群組，但沒有啟用中的成員，送審到這關會被擋下", link="/groups")

    for g in groups:
        gone = [m for m in g.members if not m.is_active]
        if gone:
            add("inactive_in_group", "warning", f"停用帳號仍在群組裡：{g.name}", "停用的人不會被派到關卡，但留在群組容易誤判人數，建議移除", gone, "/groups")

    today = workflow.today()
    for d in db.scalars(select(Delegation).where(Delegation.ends_on >= today)).all():
        bad = [u for u in (d.user, d.delegate) if not u.is_active]
        if bad:
            add("inactive_delegation", "warning", f"代理設定含停用帳號：{d.user.display_name} → {d.delegate.display_name}",
                f"{d.starts_on} ~ {d.ends_on}；停用的代理人不會生效，請改設或刪除", bad, "/delegations")

    admins = [u for u in users if _working(u) and u.role == Role.admin]
    if len(admins) > MAX_ADMINS:
        add("too_many_admins", "warning", f"管理員有 {len(admins)} 位", f"建議不超過 {MAX_ADMINS} 位，其餘改為工程師", admins, "/users")
    elif len(admins) <= 1:
        add("no_admin", "warning", "只有一位管理員", "管理員請假或離職時沒人能管理系統，建議至少兩位", admins, "/users")

    stale, never = [], []
    for u in users:
        if not _working(u):
            continue
        last = logins.get(u.id)
        if last is None:
            created = _aware(u.created_at)
            if created and now - created > timedelta(days=NEVER_LOGIN_GRACE_DAYS):
                never.append(u)
        elif now - last > timedelta(days=STALE_DAYS):
            stale.append(u)
    if stale:
        add("stale_login", "warning", f"{len(stale)} 位超過 {STALE_DAYS} 天沒登入", "確認是否仍在職或仍需要帳號", stale, "/users")
    if never:
        add("never_login", "warning", f"{len(never)} 位從未登入", f"帳號建立超過 {NEVER_LOGIN_GRACE_DAYS} 天還沒登入過，確認是否已通知本人", never, "/users")

    no_mail = [u for u in users if _working(u) and not (u.email or "").strip()]
    if no_mail:
        add("missing_email", "warning", f"{len(no_mail)} 位沒有 Email", "收不到審核與提醒通知信", no_mail, "/users")
    no_dept = [u for u in users if _working(u) and not (u.department or "").strip()]
    if no_dept:
        add("missing_department", "warning", f"{len(no_dept)} 位沒有填部門", "依部門匯出的權限表會歸到「未填部門」", no_dept, "/users")
    no_job = [u for u in users if _working(u) and permissions.needs_job(u)]
    if no_job:
        add("missing_job", "warning", f"{len(no_job)} 位待設定職務", "登入後只能使用我的帳號，請到使用者頁指定職務", no_job, "/users")
    for g in used.values():
        blocked = [m for m in g.members if _working(m) and not permissions.can(m, "release")]
        if blocked:
            add("approver_no_release", "error", f"審核人員看不到審核單：{g.name}", "職務沒有「審核與發行」的查看權限，輪到這些人簽核時會打不開",
                blocked, "/groups")
    pend = [u for u in users if u.pending_approval and (c := _aware(u.created_at)) and now - c > timedelta(days=PENDING_DAYS)]
    if pend:
        add("pending_approval", "warning", f"{len(pend)} 個帳號申請超過 {PENDING_DAYS} 天未核准", "請到使用者頁核准或拒絕", pend, "/users")

    out.sort(key=lambda c: (c["level"] != "error", c["code"]))
    return out


def check_summary(checks: list[dict]) -> dict:
    return {"errors": sum(c["level"] == "error" for c in checks), "warnings": sum(c["level"] == "warning" for c in checks)}


def record_checks(db: Session, user: User) -> dict:
    _admin(user)
    from app.services import go_live

    checks = run_checks(db)
    s = check_summary(checks)
    status = "fail" if s["errors"] else "pass"
    lines = [f"帳號權限檢查：錯誤 {s['errors']} 項、警告 {s['warnings']} 項"]
    lines += [f"［{'錯誤' if c['level'] == 'error' else '警告'}］{c['title']}" for c in checks]
    r = go_live.record_by_code(db, user, "rollout.accounts", status, "\n".join(lines), source="accounts")
    audit.log(db, user, "access_review_record", "go_live_item", r.item_id if r else None, status=status, **s)
    db.commit()
    return {**s, "status": status, "recorded": r is not None}


# ---------- 權限總覽 ----------


def overview(db: Session, user: User, department: str | None = None, role: str | None = None, status: str | None = None) -> dict:
    _admin(user)
    users = list(db.scalars(select(User).order_by(User.department, User.username)).all())
    logins = last_logins(db)
    templates = _templates(db)
    groups = _groups(db)
    checks = run_checks(db, users, logins, templates, groups)
    flags: dict[int, list[dict]] = {}
    for c in checks:
        for u in c["users"]:
            flags.setdefault(u["id"], []).append({"code": c["code"], "level": c["level"], "title": c["title"]})

    member_groups: dict[int, list[str]] = {}
    for g in groups:
        for m in g.members:
            member_groups.setdefault(m.id, []).append(g.name)
    steps: dict[int, list[str]] = {}
    for t in templates:
        for st in t.steps:
            for lane in st.groups:
                label = f"{t.name}／{st.name}（{lane.group.name}，{'全部' if lane.mode.value == 'all' else '任一'}）"
                for m in lane.group.members:
                    steps.setdefault(m.id, []).append(label)
    acting: dict[int, list[str]] = {}
    covered: dict[int, list[str]] = {}
    for d in workflow.active_delegations(db):
        acting.setdefault(d.delegate_id, []).append(f"代理 {d.user.display_name}（至 {d.ends_on}）")
        covered.setdefault(d.user_id, []).append(f"由 {d.delegate.display_name} 代理（至 {d.ends_on}）")

    rows = []
    for u in users:
        st = status_of(u)
        dept = (u.department or "").strip()
        if department is not None and dept != department:
            continue
        if role and u.role.value != role:
            continue
        if status and st != status:
            continue
        last = logins.get(u.id)
        rows.append({
            "id": u.id, "username": u.username, "display_name": u.display_name, "department": dept,
            "role": u.role.value, "auth_source": u.auth_source, "email": u.email or "", "status": st,
            "groups": member_groups.get(u.id, []), "permissions": permission_text(u), "steps": steps.get(u.id, []),
            "delegations": acting.get(u.id, []) + covered.get(u.id, []),
            "last_login": last.isoformat() if last else None, "flags": flags.get(u.id, []),
        })
    depts = sorted({(u.department or "").strip() for u in users})
    return {"rows": rows, "departments": depts, "summary": check_summary(checks)}


def permission_text(u: User) -> list[str]:
    """P104：每個模組的實際等級，例：「圖面與文件：可編輯」。"""
    if u.role == Role.admin:
        return ["管理員：全部模組"]
    if permissions.needs_job(u):
        return ["待設定職務"]
    return [f"{permissions.MODULES[k][0]}：{permissions.LEVEL_LABEL[v]}" for k, v in permissions.of(u).items()]


_SHEET_BAD = re.compile(r"[\[\]:*?/\\]")


def overview_xlsx(db: Session, user: User) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font

    data = overview(db, user)
    wb = Workbook()
    wb.remove(wb.active)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    head = ["帳號", "姓名", "角色", "登入方式", "Email", "狀態", "所屬群組", "會被派到的審核關卡", "代理", "最後登入", "異常", "職務權限", "主管確認"]
    widths = (14, 12, 8, 8, 24, 8, 22, 44, 26, 17, 30, 30, 10)
    st_label = {"active": "啟用", "disabled": "停用", "pending": "待核准"}
    used_names: set[str] = set()
    by_dept: dict[str, list[dict]] = {}
    for r in data["rows"]:
        by_dept.setdefault(r["department"] or "未填部門", []).append(r)
    for dept in sorted(by_dept):
        name = _SHEET_BAD.sub("_", dept)[:28] or "未填部門"
        base, i = name, 2
        while name in used_names:
            name = f"{base[:25]}_{i}"
            i += 1
        used_names.add(name)
        ws = wb.create_sheet(name)
        ws.append([f"PDM 帳號權限表：{dept}"])
        ws["A1"].font = Font(size=14, bold=True)
        ws.append([f"產出時間：{stamp}；請部門主管逐列確認角色與審核關卡是否正確，有誤請在備註欄註明"])
        ws.append([])
        ws.append(head)
        for c in ws[4]:
            c.font = Font(bold=True)
        for r in by_dept[dept]:
            last = r["last_login"][:16].replace("T", " ") if r["last_login"] else "從未登入"
            ws.append([
                r["username"], r["display_name"], ROLE_LABELS.get(r["role"], r["role"]), SOURCE_LABELS.get(r["auth_source"], r["auth_source"]),
                r["email"], st_label[r["status"]], "\n".join(r["groups"]), "\n".join(r["steps"]), "\n".join(r["delegations"]), last,
                "\n".join(f["title"] for f in r["flags"]), "\n".join(r["permissions"]), "",
            ])
        for row in ws.iter_rows(min_row=5):
            for c in row:
                c.alignment = Alignment(wrap_text=True, vertical="top")
        ws.append([])
        ws.append(["部門主管確認：", "", "", "", "日期：", ""])
        ws.append(["資訊（IT）：", "", "", "", "日期：", ""])
        for col, w in zip("ABCDEFGHIJKLM", widths, strict=True):
            ws.column_dimensions[col].width = w

    sh = wb.create_sheet("審核關卡")
    sh.append(["範本", "預設", "關卡", "條件", "群組", "模式", "啟用中的成員", "停用的成員"])
    for c in sh[1]:
        c.font = Font(bold=True)
    for t in _templates(db):
        for st in t.steps:
            for lane in st.groups:
                ms = lane.group.members
                sh.append([t.name, "是" if t.is_default else "", st.name, _condition_text(db, st.condition) or "不限", lane.group.name,
                           "全部" if lane.mode.value == "all" else "任一", "、".join(m.display_name for m in ms if _working(m)),
                           "、".join(m.display_name for m in ms if not _working(m))])
    for col, w in zip("ABCDEFGH", (18, 6, 16, 30, 16, 6, 40, 20), strict=True):
        sh.column_dimensions[col].width = w
    if not by_dept:
        wb.move_sheet(sh, 0)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------- 審核流程試算 ----------


def _skip_reason(db: Session, cond: dict | None, ctx: dict) -> str:
    c = cond or {}
    if c.get("kinds") and ctx["kind"] not in c["kinds"]:
        return "只適用於" + "、".join(KIND_LABELS.get(k, k) for k in c["kinds"])
    if c.get("doc_types") and not ctx["doc_types"] & set(c["doc_types"]):
        return "只適用於文件類型：" + "、".join(DOC_TYPE_LABELS.get(t, t) for t in c["doc_types"])
    if c.get("project_ids") and not ctx["project_ids"] & set(c["project_ids"]):
        return "只適用於" + _condition_text(db, {"project_ids": c["project_ids"]})
    return "屬性條件不符（" + _condition_text(db, {"attrs_filled": c.get("attrs_filled"), "attrs_empty": c.get("attrs_empty")}) + "）"


def simulate(db: Session, user: User, kind: str, doc_type: str | None, project_id: int | None, submitter_id: int,
             attributes: dict | None = None) -> dict:
    _admin(user)
    if kind not in KIND_LABELS:
        raise HTTPException(422, "審核種類不正確")
    if doc_type and doc_type not in DocType._value2member_map_:
        raise HTTPException(422, "文件類型不正確")
    submitter = db.get(User, submitter_id)
    if not submitter:
        raise HTTPException(404, "找不到送審人")
    if project_id and not db.get(Project, project_id):
        raise HTTPException(404, "找不到專案")
    try:
        t = workflow.template_for_project(db, project_id)
    except VersioningError as e:
        return {"template": None, "error": e.message, "steps": [], "blocked": True}
    project = db.get(Project, project_id) if project_id else None
    ctx = {
        "kind": kind,
        "doc_types": {doc_type} if doc_type else set(),
        "project_ids": {project_id} if project_id else set(),
        "attributes": [{k: v for k, v in (attributes or {}).items()}],
    }
    applied = [st for st in t.steps if workflow.step_applies(st.condition, ctx)]
    all_ids: set[int] = set()
    lanes_by_step: dict[int, list] = {}
    for st in applied:
        lanes = []
        for lane in st.groups:
            el = workflow.eligible_members(lane.group, submitter.id)
            all_ids |= {u.id for u in el}
            lanes.append((lane, el))
        lanes_by_step[st.id] = lanes
    delegates = workflow.delegates_of(db, all_ids)
    steps, blocked, n = [], False, 0
    for st in t.steps:
        cond = _condition_text(db, st.condition)
        if st not in applied:
            steps.append({"name": st.name, "applies": False, "reason": _skip_reason(db, st.condition, ctx), "condition": cond, "groups": [], "order": None})
            continue
        n += 1
        groups = []
        for lane, el in lanes_by_step[st.id]:
            excluded_self = any(m.id == submitter.id for m in lane.group.members) and all(m.id != submitter.id for m in el)
            if not el:
                blocked = True
            groups.append({
                "group": lane.group.name, "mode": lane.mode.value, "blocked": not el, "excluded_submitter": excluded_self,
                "approvers": [{"id": u.id, "name": u.display_name, "delegates": [d.display_name for d in delegates.get(u.id, [])]} for u in el],
            })
        steps.append({"name": st.name, "applies": True, "reason": "", "condition": cond, "groups": groups, "order": n})
    error = ""
    if not applied:
        blocked, error = True, f"審核流程「{t.name}」沒有符合這次送審條件的關卡，送審會被擋下"
    elif blocked:
        error = "有關卡的群組沒有可簽人（送審人不能審核自己的單），送審會被擋下"
    return {
        "template": {"id": t.id, "name": t.name, "is_default": t.is_default, "from_project": bool(project and project.workflow_template_id == t.id)},
        "submitter": _uref(submitter), "steps": steps, "blocked": blocked, "error": error,
    }


# ---------- 離職交接 ----------


def _doc_label(d: Document | None) -> str:
    if d is None:
        return "（文件已刪除）"
    return f"{d.doc_number or '（未編號）'} {d.title}"


def _transferable(db: Session, uid: int) -> list[dict]:
    """可以一鍵移轉給接手人的類別：(key, 標題, 查詢, 欄位, 每筆的顯示)。"""
    from app.services import deliverables, feedback, field_reports, prototypes

    today = workflow.today()

    def q(stmt):
        return list(db.scalars(stmt).all())

    cats = []

    def cat(key, label, rows, field, fmt):
        cats.append({"key": key, "label": label, "field": field, "rows": rows, "items": [fmt(r) for r in rows]})

    cat("numbers", "保留中的圖號", q(select(NumberReservation).where(NumberReservation.reserved_by_id == uid, NumberReservation.status == NumberStatus.reserved).order_by(NumberReservation.id)),
        "reserved_by_id", lambda r: {"id": r.id, "title": f"{r.number} {r.title}".strip(), "link": "/numbers"})
    dl = [d for d in q(select(Deliverable).where(Deliverable.owner_id == uid).order_by(Deliverable.id)) if deliverables.status_of(d)["status"] not in ("done", "waived")]
    cat("deliverables", "交付項目負責人", dl, "owner_id", lambda d: {"id": d.id, "title": d.title, "link": f"/projects/{d.project_id}"})
    from app.models import WorkTask
    from app.services import work_tasks

    wts = [t for t in work_tasks.load(db, WorkTask.owner_id == uid) if work_tasks.state_of(t)["status"] not in work_tasks.CLOSED]
    cat("work_tasks", "未完成的工作", wts, "owner_id", lambda t: {"id": t.id, "title": t.title, "link": f"/tasks?task={t.id}"})
    cat("project_owner", "專案負責人", q(select(Project).where(Project.owner_id == uid).order_by(Project.code)), "owner_id",
        lambda p: {"id": p.id, "title": f"{p.code} {p.name}", "link": f"/projects/{p.id}"})
    cat("design_review_actions", "設計審查待辦", q(select(DesignReviewAction).where(DesignReviewAction.owner_id == uid, DesignReviewAction.status == "open").order_by(DesignReviewAction.id)),
        "owner_id", lambda a: {"id": a.id, "title": a.title, "link": f"/design-reviews/{a.review_id}"})
    cat("field_reports", "現場回報指派", q(select(FieldReport).where(FieldReport.assignee_id == uid, FieldReport.status.in_(field_reports.OPEN)).order_by(FieldReport.id)),
        "assignee_id", lambda r: {"id": r.id, "title": f"{r.number or ''} {r.description[:40]}".strip(), "link": f"/field-reports/{r.id}"})
    ecn = q(select(EcnDisposition).where(EcnDisposition.owner_id == uid, EcnDisposition.done_at.is_(None)).order_by(EcnDisposition.id))
    ecn_ids = {i.id: i.ecn_id for i in db.scalars(select(ChangeNoticeItem).where(ChangeNoticeItem.id.in_({e.ecn_item_id for e in ecn}))).all()} if ecn else {}
    cat("ecn_dispositions", "ECN 庫存處置負責人", ecn, "owner_id",
        lambda e: {"id": e.id, "title": f"{e.location}／{e.action} {e.qty:g}", "link": f"/changes/ecn/{ecn_ids.get(e.ecn_item_id, '')}"})
    cat("requirements", "需求負責人", q(select(Requirement).where(Requirement.owner_id == uid, Requirement.status != "cancelled").order_by(Requirement.id)),
        "owner_id", lambda r: {"id": r.id, "title": f"{r.code or r.number} {r.title}".strip(), "link": f"/requirements/{r.id}"})
    cat("eol_cases", "停產處理案負責人", q(select(EolCase).where(EolCase.owner_id == uid, EolCase.status != "closed").order_by(EolCase.id)),
        "owner_id", lambda c: {"id": c.id, "title": c.number or f"#{c.id}", "link": f"/eol/{c.id}"})
    cat("fmea_rows", "FMEA 對策負責人", q(select(FmeaRow).where(FmeaRow.owner_id == uid, FmeaRow.action_status == "open").order_by(FmeaRow.id)),
        "owner_id", lambda r: {"id": r.id, "title": f"{r.item} {r.action[:30]}".strip(), "link": f"/fmeas/{r.fmea_id}"})
    cat("prototype_issues", "試作問題指派", q(select(PrototypeIssue).where(PrototypeIssue.assignee_id == uid, PrototypeIssue.status.in_(prototypes.OPEN)).order_by(PrototypeIssue.id)),
        "assignee_id", lambda i: {"id": i.id, "title": f"{i.number or ''} {i.title}".strip(), "link": f"/prototypes/{i.build_id}"})
    cat("go_live_items", "上線驗收負責項目", q(select(GoLiveItem).where(GoLiveItem.assignee_id == uid, GoLiveItem.active.is_(True)).order_by(GoLiveItem.sort)),
        "assignee_id", lambda i: {"id": i.id, "title": i.title, "link": "/go-live"})
    cat("feedback", "意見回報處理人", q(select(Feedback).where(Feedback.assignee_id == uid, Feedback.status.in_(feedback.OPEN)).order_by(Feedback.id)),
        "assignee_id", lambda f: {"id": f.id, "title": f"{f.number} {f.title}", "link": "/feedback"})
    cat("review_owner", "文件定期審查負責人", q(select(Document).where(Document.review_owner_id == uid).order_by(Document.id)),
        "review_owner_id", lambda d: {"id": d.id, "title": _doc_label(d), "link": f"/documents/{d.id}"})
    cat("delegate_of", "擔任別人的代理人", q(select(Delegation).where(Delegation.delegate_id == uid, Delegation.ends_on >= today).order_by(Delegation.id)),
        "delegate_id", lambda d: {"id": d.id, "title": f"代理 {d.user.display_name}（{d.starts_on} ~ {d.ends_on}）", "link": "/delegations"})
    return cats


def _manual(db: Session, u: User) -> list[dict]:
    from app.models import Overtime
    from app.services import paper_copies

    out = []
    cos = db.scalars(select(CheckOut).where(CheckOut.user_id == u.id)).all()
    docs = {d.id: d for d in db.scalars(select(Document).where(Document.id.in_([c.document_id for c in cos]))).all()} if cos else {}
    out.append({"key": "checkouts", "label": "簽出中的文件", "hint": "請本人簽入；本人無法處理時由管理員在文件頁取消簽出",
                "items": [{"id": c.document_id, "title": _doc_label(docs.get(c.document_id)), "link": f"/documents/{c.document_id}"} for c in cos]})
    pend = workflow.pending_for(db, u) if u.is_active else []
    out.append({"key": "pending_reviews", "label": "等他簽核的審核單", "hint": "勾選「把接手人加入他的群組」或「設接手人為代理人」後，接手人就能簽",
                "items": [{"id": r.id, "title": f"{r.number} {r.title}", "link": f"/reviews/{r.id}"} for r, _ in pend]})
    mine = db.scalars(select(ReviewRequest).where(ReviewRequest.submitted_by_id == u.id, ReviewRequest.status.in_((ReviewStatus.in_progress, ReviewStatus.returned))).order_by(ReviewRequest.id)).all()
    out.append({"key": "submitted_reviews", "label": "他送出、還沒結案的審核單", "hint": "被退回的單只有送審人能重送；請本人處理或撤回後由接手人重新送審",
                "items": [{"id": r.id, "title": f"{r.number} {r.title}（{'退回修改' if r.status == ReviewStatus.returned else '審核中'}）", "link": f"/reviews/{r.id}"} for r in mine]})
    copies = db.scalars(select(PaperCopy).where(PaperCopy.holder_user_id == u.id, PaperCopy.status.in_(paper_copies.OPEN)).order_by(PaperCopy.id)).all()
    loans = db.scalars(select(PaperLoan).where(PaperLoan.borrower_user_id == u.id, PaperLoan.returned_at.is_(None)).order_by(PaperLoan.id)).all()
    out.append({"key": "paper", "label": "持有或借閱中的紙本圖", "hint": "請本人歸還實體圖面，再到紙本圖頁登記",
                "items": [{"id": c.id, "title": f"{c.number} 持有 {c.copies} 份", "link": "/paper-copies"} for c in copies]
                + [{"id": lo.id, "title": f"借閱 #{lo.copy_id}（到期 {lo.due_on}）", "link": "/paper-copies"} for lo in loans]})
    from app.services import overtime

    ots = db.scalars(select(Overtime).where(Overtime.user_id == u.id, Overtime.status == "pending").order_by(Overtime.start_at)).all()
    out.append({"key": "overtime", "label": "還沒核准的加班規劃", "hint": "請主管在加班規劃頁核准、退回或取消",
                "items": [{"id": o.id, "title": f"{overtime.label(o)} {o.content[:30]}", "link": overtime.link(o)} for o in ots]})
    return out


def handover(db: Session, user: User, uid: int) -> dict:
    _admin(user)
    u = db.get(User, uid)
    if not u:
        raise HTTPException(404, "找不到使用者")
    cats = _transferable(db, uid)
    groups = [g for g in _groups(db) if any(m.id == uid for m in g.members)]
    return {
        "user": {**_uref(u), "status": status_of(u), "department": u.department or "", "role": u.role.value, "auth_source": u.auth_source},
        "transferable": [{"key": c["key"], "label": c["label"], "items": c["items"]} for c in cats],
        "manual": _manual(db, u),
        "groups": [{"id": g.id, "name": g.name, "ldap_group": g.ldap_group or ""} for g in groups],
    }


def do_handover(db: Session, user: User, uid: int, successor_id: int, categories: list[str], replace_in_groups: bool,
                delegate_reviews: bool, disable: bool) -> dict:
    _admin(user)
    u = db.get(User, uid)
    if not u:
        raise HTTPException(404, "找不到使用者")
    succ = db.get(User, successor_id)
    if not succ or succ.id == uid or not _working(succ):
        raise HTTPException(400, "接手人必須是另一位啟用中的同仁")
    if disable and uid == user.id:
        raise HTTPException(400, "不能停用自己")
    cats = {c["key"]: c for c in _transferable(db, uid)}
    unknown = set(categories) - set(cats)
    if unknown:
        raise HTTPException(422, "不認得的類別：" + "、".join(sorted(unknown)))
    moved: dict[str, int] = {}
    for key in categories:
        c = cats[key]
        n = 0
        for row in c["rows"]:
            if key == "delegate_of" and row.user_id == succ.id:
                continue  # 接手人不能代理自己，這筆留給管理員改
            setattr(row, c["field"], succ.id)
            n += 1
        if n:
            moved[key] = n
    groups_changed = []
    if replace_in_groups:
        for g in _groups(db):
            if any(m.id == uid for m in g.members):
                g.members = [m for m in g.members if m.id != uid]
                if all(m.id != succ.id for m in g.members):
                    g.members.append(succ)
                groups_changed.append(g.name)
                audit.log(db, user, "update", "group", g.id, name=g.name, added=succ.display_name, removed=u.display_name, source="離職交接")
    delegation = None
    if delegate_reviews:
        today = workflow.today()
        delegation = Delegation(user_id=uid, delegate_id=succ.id, starts_on=today, ends_on=today + timedelta(days=OPEN_ENDED_DAYS),
                                note="離職交接", created_by_id=user.id)
        db.add(delegation)
    if disable:
        u.is_active = False
        u.admin_disabled = True
    total = sum(moved.values())
    audit.log(db, user, "user_handover", "user", uid, successor=succ.display_name, successor_id=succ.id, moved=moved,
              groups=groups_changed, delegated=bool(delegation), disabled=disable)
    if total or groups_changed or delegation:
        labels = {c["key"]: c["label"] for c in cats.values()}
        body = "；".join(f"{labels[k]} {n} 項" for k, n in moved.items())
        if groups_changed:
            body += ("；" if body else "") + "加入群組：" + "、".join(groups_changed)
        if delegation:
            body += ("；" if body else "") + f"代理 {u.display_name} 的審核"
        notify(db, [succ], f"你已接手 {u.display_name} 的 {total} 項工作", body, "/home")
    db.commit()
    return {"moved": moved, "total": total, "groups": groups_changed, "delegated": bool(delegation), "disabled": disable}

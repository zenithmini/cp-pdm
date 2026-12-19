# ruff: noqa: E501
"""例行維護（P71）：每週／每月／每季／每年的維護工作、到期提醒、自動檢查與紀錄。

到期日固定在週期上：每週一、每月 1 日、每季 1／4／7／10 月 1 日、每年由管理員設定的日期。
一筆工作的「這次」可以在 (上一個到期日, 到期日] 之間完成；完成（或略過、有問題）後往後推到下一個還沒到的到期日，
晚做不會讓之後的到期日跟著延後。
"""

from __future__ import annotations

import io
from datetime import date, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import maintenance_defaults as defaults
from app.models import MaintenanceRun, MaintenanceTask, Role, User
from app.services import audit
from app.services.notify import notify

FREQUENCIES = {"weekly": "每週", "monthly": "每月", "quarterly": "每季", "yearly": "每年"}
STATUSES = {"done": "正常", "issue": "有問題", "skipped": "略過"}
AUTO_CHECKS = {"system_status": "系統狀態", "verify": "verify.sh", "backup": "備份", "ldap": "AD 同步", "cad": "CAD Worker", "disk": "磁碟空間"}
ATTACHMENT_TYPES = ("image/png", "image/jpeg", "image/gif", "image/webp", "application/pdf")
MAX_ATTACHMENT = 10 * 1024 * 1024
DEFAULT_REMIND = {"weekly": 1, "monthly": 7, "quarterly": 14, "yearly": 30}
ADMIN_ESCALATE_DAYS = 3


def today() -> date:
    from app.services import reports

    return reports.today()


def is_admin(user: User) -> bool:
    return user.role == Role.admin


def _admin(user: User) -> None:
    if not is_admin(user):
        raise HTTPException(403, "只有管理員可以設定例行維護")


def _admins(db: Session) -> list[User]:
    return list(db.scalars(select(User).where(User.role == Role.admin, User.is_active.is_(True))).all())


# ---------------------------------------------------------------- 週期


def _add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    day = d.day
    while True:
        try:
            return date(y, m, day)
        except ValueError:
            day -= 1


def first_due(freq: str, on: date) -> date:
    """on 當天或之後的第一個到期日。"""
    if freq == "weekly":
        return on + timedelta(days=(7 - on.weekday()) % 7)
    if freq == "monthly":
        return on if on.day == 1 else _add_months(on.replace(day=1), 1)
    if freq == "quarterly":
        start = date(on.year, (on.month - 1) // 3 * 3 + 1, 1)
        return on if on == start else _add_months(start, 3)
    d = date(on.year, 12, 1)
    return d if d >= on else date(on.year + 1, 12, 1)


def next_after(freq: str, d: date) -> date:
    if freq == "weekly":
        return d + timedelta(days=7)
    if freq == "monthly":
        return _add_months(d, 1)
    if freq == "quarterly":
        return _add_months(d, 3)
    return _add_months(d, 12)


def prev_before(freq: str, d: date) -> date:
    if freq == "weekly":
        return d - timedelta(days=7)
    if freq == "monthly":
        return _add_months(d, -1)
    if freq == "quarterly":
        return _add_months(d, -3)
    return _add_months(d, -12)


def advance(t: MaintenanceTask, on: date) -> date:
    """完成後的下一個到期日：至少往後一期，而且要晚於今天。"""
    d = next_after(t.frequency, t.next_due or first_due(t.frequency, on))
    while d <= on:
        d = next_after(t.frequency, d)
    return d


def in_window(t: MaintenanceTask, on: date) -> bool:
    """這次的工作已經可以做（今天晚於上一個到期日）。"""
    return bool(t.next_due) and on > prev_before(t.frequency, t.next_due)


def state(t: MaintenanceTask, on: date | None = None) -> str:
    on = on or today()
    if not t.active:
        return "inactive"
    if not t.next_due:
        return "unscheduled"
    if t.next_due < on:
        return "overdue"
    if t.auto_check and t.auto_failed_on:
        return "auto_failed"
    if (t.next_due - on).days <= t.remind_days and not t.auto_check:
        return "due_soon"
    return "ok"


def needs_attention(t: MaintenanceTask, on: date | None = None) -> bool:
    return state(t, on) in ("overdue", "auto_failed", "due_soon")


# ---------------------------------------------------------------- 輸出


def _user(u: User | None) -> dict | None:
    return {"id": u.id, "name": u.display_name or u.username} if u else None


def run_out(r: MaintenanceRun) -> dict:
    return {
        "id": r.id, "due_on": r.due_on.isoformat() if r.due_on else None, "status": r.status, "status_label": STATUSES.get(r.status, r.status),
        "note": r.note, "source": r.source, "attachment": {"name": r.attachment_name, "type": r.attachment_type} if r.attachment_key else None,
        "performed_by": _user(r.performed_by), "created_at": r.created_at.isoformat() if r.created_at else None,
    }


def task_out(t: MaintenanceTask, on: date | None = None, history: bool = False) -> dict:
    on = on or today()
    last = t.runs[-1] if t.runs else None
    o = {
        "id": t.id, "code": t.code, "title": t.title, "frequency": t.frequency, "frequency_label": FREQUENCIES.get(t.frequency, t.frequency),
        "steps": t.steps, "expected": t.expected, "link": t.link, "auto_check": t.auto_check, "auto_label": AUTO_CHECKS.get(t.auto_check, ""),
        "assignee": _user(t.assignee), "backup": _user(t.backup), "next_due": t.next_due.isoformat() if t.next_due else None,
        "days_left": (t.next_due - on).days if t.next_due else None, "remind_days": t.remind_days, "active": t.active, "sort": t.sort,
        "builtin": t.builtin, "edited": t.edited, "state": state(t, on), "auto_message": t.auto_message if t.auto_failed_on else "",
        "last": run_out(last) if last else None, "runs": len(t.runs),
    }
    if history:
        o["history"] = [run_out(r) for r in reversed(t.runs)]
    return o


def _load(db: Session) -> list[MaintenanceTask]:
    return list(db.scalars(
        select(MaintenanceTask).options(selectinload(MaintenanceTask.runs).selectinload(MaintenanceRun.performed_by),
                                        selectinload(MaintenanceTask.assignee), selectinload(MaintenanceTask.backup))
        .order_by(MaintenanceTask.sort, MaintenanceTask.id)
    ).all())


def _mine(t: MaintenanceTask, user: User) -> bool:
    return user.id in (t.assignee_id, t.backup_id)


def overview(db: Session, user: User) -> dict:
    on = today()
    tasks = [t for t in _load(db) if is_admin(user) or (_mine(t, user) and t.active)]
    month_start = on.replace(day=1)
    runs = [r for t in tasks for r in t.runs if r.created_at and _local_date(r.created_at) >= month_start]
    return {
        "items": [task_out(t, on) for t in tasks],
        "summary": {
            "overdue": sum(state(t, on) == "overdue" for t in tasks),
            "due_soon": sum(t.active and t.next_due is not None and 0 <= (t.next_due - on).days <= 7 for t in tasks),
            "auto_failed": sum(state(t, on) == "auto_failed" for t in tasks),
            "unassigned": sum(t.active and not t.assignee_id for t in tasks),
            "done_this_month": len(runs),
            "auto_this_month": sum(r.source == "auto" for r in runs),
        },
        "frequencies": FREQUENCIES,
        "auto_checks": AUTO_CHECKS,
        "today": on.isoformat(),
        "is_admin": is_admin(user),
    }


def _local(dt: datetime) -> datetime:
    from datetime import UTC

    from app.services import reports

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(reports.tz())


def _local_date(dt: datetime) -> date:
    return _local(dt).date()


def get(db: Session, user: User, tid: int) -> MaintenanceTask:
    t = db.get(MaintenanceTask, tid)
    if not t:
        raise HTTPException(404, "找不到維護項目")
    if not (is_admin(user) or _mine(t, user)):
        raise HTTPException(403, "只有負責人、代理人或管理員可以查看")
    return t


# ---------------------------------------------------------------- 設定


def load_defaults(db: Session, user: User) -> dict:
    _admin(user)
    on = today()
    have = {t.code: t for t in db.scalars(select(MaintenanceTask)).all()}
    added = updated = kept = 0
    for n, (code, freq, title, steps, expected, link, auto) in enumerate(defaults.ITEMS):
        t = have.get(code)
        fields = {"frequency": freq, "title": title, "steps": steps, "expected": expected, "link": link, "auto_check": auto}
        if t is None:
            db.add(MaintenanceTask(code=code, sort=(n + 1) * 10, builtin=True, builtin_rev=defaults.REV, next_due=first_due(freq, on),
                                   remind_days=DEFAULT_REMIND[freq], **fields))
            added += 1
        elif t.builtin and not t.edited and t.builtin_rev < defaults.REV:
            for k, v in fields.items():
                setattr(t, k, v)
            t.builtin_rev = defaults.REV
            updated += 1
        else:
            kept += 1
    db.flush()
    audit.log(db, user, "maintenance_defaults", "maintenance", None, added=added, updated=updated)
    return {"added": added, "updated": updated, "kept": kept}


def _user_ref(db: Session, uid) -> int | None:
    if uid in (None, "", 0):
        return None
    u = db.get(User, int(uid))
    if not u or not u.is_active:
        raise HTTPException(422, "負責人或代理人必須是啟用中的帳號")
    return u.id


def _clean(db: Session, data: dict) -> dict:
    out: dict = {}
    if "title" in data:
        title = (data["title"] or "").strip()
        if not title:
            raise HTTPException(422, "請填項目名稱")
        out["title"] = title[:200]
    if "frequency" in data:
        if data["frequency"] not in FREQUENCIES:
            raise HTTPException(422, "頻率只能是每週、每月、每季或每年")
        out["frequency"] = data["frequency"]
    if "auto_check" in data:
        a = data["auto_check"] or ""
        if a and a not in AUTO_CHECKS:
            raise HTTPException(422, "自動檢查種類不正確")
        out["auto_check"] = a
    for k, n in (("steps", 4000), ("expected", 4000), ("link", 200)):
        if k in data:
            out[k] = (data[k] or "").strip()[:n]
    if "link" in out and out["link"] and not out["link"].startswith("/"):
        raise HTTPException(422, "相關頁面請填系統內的路徑，例如 /system")
    for k in ("assignee_id", "backup_id"):
        if k in data:
            out[k] = _user_ref(db, data[k])
    if "remind_days" in data and data["remind_days"] is not None:
        d = int(data["remind_days"])
        if not 0 <= d <= 90:
            raise HTTPException(422, "提前提醒天數為 0～90 天")
        out["remind_days"] = d
    if "next_due" in data:
        out["next_due"] = date.fromisoformat(data["next_due"]) if data["next_due"] else None
    if "active" in data and data["active"] is not None:
        out["active"] = bool(data["active"])
    if "sort" in data and data["sort"] is not None:
        out["sort"] = int(data["sort"])
    return out


CONTENT_FIELDS = ("title", "frequency", "steps", "expected", "link", "auto_check")


def create(db: Session, user: User, data: dict) -> MaintenanceTask:
    _admin(user)
    d = _clean(db, {"frequency": "monthly", **data})
    if "title" not in d:
        raise HTTPException(422, "請填項目名稱")
    code = f"custom.{int(datetime.now().timestamp() * 1000)}"
    t = MaintenanceTask(code=code, remind_days=DEFAULT_REMIND[d["frequency"]], sort=1000, **d)
    if not t.next_due:
        t.next_due = first_due(t.frequency, today())
    db.add(t)
    db.flush()
    audit.log(db, user, "maintenance_task_update", "maintenance", t.id, created=True, title=t.title)
    return t


def update(db: Session, user: User, tid: int, data: dict) -> MaintenanceTask:
    _admin(user)
    t = get(db, user, tid)
    d = _clean(db, data)
    if t.builtin and any(k in d and d[k] != getattr(t, k) for k in CONTENT_FIELDS):
        t.edited = True
    freq_changed = "frequency" in d and d["frequency"] != t.frequency
    for k, v in d.items():
        setattr(t, k, v)
    if freq_changed and "next_due" not in d:
        t.next_due = first_due(t.frequency, today())
    if t.active and not t.next_due:
        t.next_due = first_due(t.frequency, today())
    t.reminded_on = None
    audit.log(db, user, "maintenance_task_update", "maintenance", t.id, fields=sorted(d))
    db.flush()
    return t


# ---------------------------------------------------------------- 紀錄


def _add_run(db: Session, t: MaintenanceTask, status: str, note: str, user: User | None, source: str,
             attachment: tuple[str, str, bytes] | None = None, on: date | None = None) -> MaintenanceRun:
    on = on or today()
    r = MaintenanceRun(task=t, due_on=t.next_due, status=status, note=note[:4000], source=source, performed_by=user)
    db.add(r)
    db.flush()
    if attachment:
        from app.storage import get_storage

        name, ctype, data = attachment
        key = f"maintenance/{t.id}/{r.id}-{name[-80:]}"
        get_storage().put_bytes(key, data, ctype)
        r.attachment_key, r.attachment_name, r.attachment_type = key, name[:255], ctype
    t.next_due = advance(t, on)
    t.reminded_on = None
    t.auto_failed_on, t.auto_message = None, ""
    audit.log(db, user, "maintenance_run", "maintenance", t.id, status=status, source=source, due_on=r.due_on.isoformat() if r.due_on else None)
    return r


def record(db: Session, user: User, tid: int, status: str, note: str = "", attachment: tuple[str, str, bytes] | None = None) -> MaintenanceRun:
    t = get(db, user, tid)
    if not t.active:
        raise HTTPException(409, "這個項目已停用")
    if status not in STATUSES:
        raise HTTPException(422, "結果只能是正常、有問題或略過")
    note = (note or "").strip()
    if status in ("issue", "skipped") and not note:
        raise HTTPException(422, "有問題或略過時請填寫說明")
    if attachment:
        name, ctype, data = attachment
        if ctype not in ATTACHMENT_TYPES:
            raise HTTPException(422, "附件只能是圖片（PNG、JPEG、GIF、WebP）或 PDF")
        if len(data) > MAX_ATTACHMENT:
            raise HTTPException(413, "附件不能超過 10 MB")
    r = _add_run(db, t, status, note, user, "manual", attachment)
    if status == "issue":
        notify(db, _admins(db), f"例行維護有問題：{t.title}", f"{user.display_name}：{note}", "/maintenance", exclude=user)
    db.flush()
    return r


def attachment(db: Session, user: User, rid: int) -> tuple[MaintenanceRun, bytes]:
    r = db.get(MaintenanceRun, rid)
    if not r or not r.attachment_key:
        raise HTTPException(404, "找不到附件")
    get(db, user, r.task_id)
    from app.storage import get_storage

    return r, get_storage().read_bytes(r.attachment_key)


# ---------------------------------------------------------------- 自動檢查


def evaluate(db: Session, kind: str) -> tuple[str, str]:
    """回傳 (pass / fail / skip / manual, 說明)。verify 由部署檢查回寫，不在這裡跑。"""
    from app.services import system

    if kind == "system_status":
        st = system.status(db)
        bad = [f"{i['label']}：{i['message']}" for i in st["items"] if i["status"] == "error"]
        warn = [i["label"] for i in st["items"] if i["status"] == "warn"]
        if bad:
            return "fail", "；".join(bad)
        return "pass", "全部正常" + (f"（注意：{'、'.join(warn)}）" if warn else "")
    if kind == "disk":
        it = system.check_disk()
        if it is None:
            return "skip", "檔案不是存在主機磁碟，不適用"
    elif kind == "backup":
        it = system.check_backup(db)
    elif kind == "ldap":
        from app.services import ldap_auth

        if not ldap_auth.enabled():
            return "skip", "未啟用 AD"
        it = system.check_ldap(db)
    elif kind == "cad":
        it = system.check_cad(db)
    else:
        return "manual", ""
    return ("pass" if it["status"] == "ok" else "fail"), it["message"]


def _auto_fail(db: Session, t: MaintenanceTask, message: str, on: date) -> bool:
    first = t.auto_failed_on != on
    t.auto_failed_on, t.auto_message = on, message[:2000]
    if first and t.assignee:
        notify(db, [u for u in (t.assignee, t.backup) if u], f"例行維護自動檢查未通過：{t.title}", message, "/maintenance")
    return first


def run_auto(db: Session, on: date | None = None, only: str | None = None) -> dict:
    on = on or today()
    stats = {"maintenance_auto_done": 0, "maintenance_auto_failed": 0}
    cache: dict[str, tuple[str, str]] = {}
    for t in db.scalars(select(MaintenanceTask).where(MaintenanceTask.active.is_(True), MaintenanceTask.auto_check != "")).all():
        if t.auto_check == "verify" or (only and t.id != int(only)) or not in_window(t, on):
            continue
        if t.auto_check not in cache:
            cache[t.auto_check] = evaluate(db, t.auto_check)
        result, message = cache[t.auto_check]
        if result in ("pass", "skip"):
            _add_run(db, t, "done" if result == "pass" else "skipped", message, None, "auto", on=on)
            stats["maintenance_auto_done"] += 1
        elif result == "fail":
            _auto_fail(db, t, message, on)
            stats["maintenance_auto_failed"] += 1
    db.flush()
    return stats


def verify_reported(db: Session, results: list[dict], host: str = "") -> None:
    """go_live.auto_results 收到 verify.sh 結果時呼叫：全部通過或不適用就完成「verify.sh 部署檢查」。"""
    on = today()
    bad = [str(r.get("code")) for r in results if r.get("status") not in ("pass", "na")]
    for t in db.scalars(select(MaintenanceTask).where(MaintenanceTask.active.is_(True), MaintenanceTask.auto_check == "verify")).all():
        if bad:
            _auto_fail(db, t, "verify.sh 有項目不通過：" + "、".join(bad[:10]), on)
        elif in_window(t, on):
            _add_run(db, t, "done", f"verify.sh 全部通過（{len(results)} 項）" + (f"，{host}" if host else ""), None, "auto", on=on)


# ---------------------------------------------------------------- 提醒


def send_reminders(db: Session, on: date | None = None) -> dict:
    on = on or today()
    stats = {"maintenance_due": 0, "maintenance_overdue": 0}
    admins = None
    for t in db.scalars(select(MaintenanceTask).where(MaintenanceTask.active.is_(True), MaintenanceTask.next_due.is_not(None))).all():
        if t.reminded_on == on:
            continue
        who = [u for u in (t.assignee, t.backup) if u]
        if t.next_due < on:
            late = (on - t.next_due).days
            if late >= ADMIN_ESCALATE_DAYS:
                admins = admins if admins is not None else _admins(db)
                who += admins
            if not who:
                continue
            notify(db, who, f"例行維護逾期 {late} 天：{t.title}", f"應於 {t.next_due} 前完成（{FREQUENCIES[t.frequency]}）", "/maintenance?todo=1")
            t.reminded_on = on
            stats["maintenance_overdue"] += 1
        elif not t.auto_check and (t.next_due - on).days <= t.remind_days and t.assignee:
            if t.reminded_on and t.reminded_on > prev_before(t.frequency, t.next_due):
                continue  # 這一期已提醒過
            notify(db, [t.assignee], f"例行維護即將到期：{t.title}", f"請於 {t.next_due} 前完成並記錄結果", "/maintenance?todo=1")
            t.reminded_on = on
            stats["maintenance_due"] += 1
    db.flush()
    return stats


def counts_for(db: Session, user: User) -> dict:
    on = today()
    rows = db.scalars(select(MaintenanceTask).where(MaintenanceTask.active.is_(True),
                                                    (MaintenanceTask.assignee_id == user.id) | (MaintenanceTask.backup_id == user.id))).all()
    return {"maintenance_due": sum(1 for t in rows if needs_attention(t, on))}


# ---------------------------------------------------------------- 上線驗收與匯出


def record_go_live(db: Session, user: User) -> dict:
    _admin(user)
    from app.services import go_live

    on = today()
    tasks = [t for t in _load(db) if t.active]
    unassigned = [t.title for t in tasks if not t.assignee_id]
    overdue = [t.title for t in tasks if t.next_due and t.next_due < on]
    if not tasks:
        status, note = "fail", "尚未載入例行維護項目"
    elif unassigned or overdue:
        status = "fail"
        note = "；".join(x for x in (f"未指派負責人：{'、'.join(unassigned)}" if unassigned else "", f"逾期：{'、'.join(overdue)}" if overdue else "") if x)
    else:
        auto = sum(1 for t in tasks if t.auto_check)
        status, note = "pass", f"例行維護 {len(tasks)} 項都已指派負責人（其中 {auto} 項自動檢查），沒有逾期"
    r = go_live.record_by_code(db, user, "rollout.monitoring", status, note, source="maintenance")
    audit.log(db, user, "maintenance_go_live", "go_live_item", r.item_id if r else None, status=status)
    return {"status": status, "note": note, "recorded": r is not None}


def report_xlsx(db: Session, user: User, year: int | None = None) -> bytes:
    _admin(user)
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font

    year = year or today().year
    tasks = _load(db)
    wb = Workbook()
    ws = wb.active
    ws.title = "總覽"
    ws.append([f"PDM 例行維護紀錄 {year} 年"])
    ws["A1"].font = Font(size=14, bold=True)
    ws.append([f"匯出時間：{datetime.now().strftime('%Y-%m-%d %H:%M')}"])
    ws.append([])
    ws.append(["頻率", "項目", "自動檢查", "負責人", "代理人", "下次到期", f"{year} 年紀錄", "正常", "有問題", "略過", "啟用"])
    for c in ws[4]:
        c.font = Font(bold=True)
    for t in tasks:
        runs = [r for r in t.runs if r.created_at and _local_date(r.created_at).year == year]
        ws.append([FREQUENCIES[t.frequency], t.title, AUTO_CHECKS.get(t.auto_check, ""), t.assignee.display_name if t.assignee else "未指派",
                   t.backup.display_name if t.backup else "", t.next_due.isoformat() if t.next_due else "", len(runs),
                   sum(r.status == "done" for r in runs), sum(r.status == "issue" for r in runs), sum(r.status == "skipped" for r in runs),
                   "是" if t.active else "否"])
    ws.append([])
    ws.append(["系統管理員：", "", "", "日期：", ""])
    ws.append(["IT 主管：", "", "", "日期：", ""])
    for col, w in zip("ABCDEFGHIJK", (8, 30, 12, 12, 12, 12, 12, 8, 8, 8, 6), strict=True):
        ws.column_dimensions[col].width = w
    for freq, label in FREQUENCIES.items():
        sh = wb.create_sheet(label)
        sh.append(["項目", "到期日", "結果", "來源", "執行人", "記錄時間", "說明", "附件"])
        for c in sh[1]:
            c.font = Font(bold=True)
        for t in [x for x in tasks if x.frequency == freq]:
            for r in t.runs:
                if not r.created_at or _local_date(r.created_at).year != year:
                    continue
                sh.append([t.title, r.due_on.isoformat() if r.due_on else "", STATUSES.get(r.status, r.status), "自動" if r.source == "auto" else "人工",
                           r.performed_by.display_name if r.performed_by else "系統", _local(r.created_at).strftime("%Y-%m-%d %H:%M"), r.note, r.attachment_name])
        for row in sh.iter_rows(min_row=2):
            row[6].alignment = Alignment(wrap_text=True, vertical="top")
        for col, w in zip("ABCDEFGH", (30, 12, 8, 6, 12, 17, 50, 20), strict=True):
            sh.column_dimensions[col].width = w
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

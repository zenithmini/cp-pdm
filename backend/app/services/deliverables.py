"""專案交付清單（P16）。

每個專案列出預定要交的圖面或文件（編號、名稱、負責人、預定日期、階段）。
- 依預定編號自動連結到文件；連結的文件發行即視為完成（完成日 = 第一個發行版的日期）
- 狀態在讀取時計算，不存在資料庫；「今天」依 PDM_TIMEZONE
- 每日提醒：到期前 N 天、逾期第 1 天各通知一次，之後每 7 天彙整一次逾期項目
"""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import BinaryIO

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.models import Deliverable, DocState, DocType, Document, DocumentVersion, Project, User
from app.services import pdf_brand, project_status, reports
from app.services.notify import notify
from app.services.versioning import find_by_number

STATUSES = ["not_started", "in_work", "in_review", "done", "waived"]
STATUS_LABEL = {"not_started": "未開始", "in_work": "進行中", "in_review": "審核中", "done": "已完成", "waived": "不需交付"}
TYPE_LABEL = reports.TYPE_LABEL
WEEKLY = 7  # 逾期後每幾天彙整提醒一次
DUE_SOON_DAYS = 14  # 首頁列出幾天內到期的項目


class DeliverableError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def today() -> date:
    return reports.today()


def load(db: Session, project_id: int | None = None, owner_id: int | None = None) -> list[Deliverable]:
    stmt = select(Deliverable).options(
        selectinload(Deliverable.owner),
        selectinload(Deliverable.project),
        selectinload(Deliverable.document).selectinload(Document.versions),
        selectinload(Deliverable.task),
    )
    if project_id is not None:
        stmt = stmt.where(Deliverable.project_id == project_id)
    if owner_id is not None:
        stmt = stmt.where(Deliverable.owner_id == owner_id)
    return list(db.scalars(stmt.order_by(Deliverable.project_id, Deliverable.sort, Deliverable.id)).all())


# ---------------------------------------------------------------- 狀態


def _first_release(doc: Document | None) -> DocumentVersion | None:
    if doc is None:
        return None
    return next((v for v in doc.versions if v.released_at), None)


def status_of(d: Deliverable, now: date | None = None) -> dict:
    """回傳 {status, done_on, overdue, overdue_days, late, days_left}。"""
    now = now or today()
    first = _first_release(d.document)
    if d.waived:
        st = "waived"
    elif first is not None:
        st = "done"
    elif d.document is None:
        st = "not_started"
    elif d.document.state == DocState.in_review:
        st = "in_review"
    else:
        st = "in_work"
    done_on = reports.local(first.released_at).date() if first is not None else None
    live = st not in ("done", "waived") and project_status.is_live(d.project)
    overdue = live and d.due_date is not None and d.due_date < now
    late = st == "done" and d.due_date is not None and done_on is not None and done_on > d.due_date
    return {
        "status": st,
        "done_on": done_on,
        "overdue": overdue,
        "overdue_days": (now - d.due_date).days if overdue else 0,
        "late": late,
        "days_left": (d.due_date - now).days if d.due_date is not None and live else None,
    }


def item_out(d: Deliverable, now: date | None = None) -> dict:
    doc = d.document
    return {
        "id": d.id,
        "project_id": d.project_id,
        "project": {"id": d.project.id, "code": d.project.code, "name": d.project.name},
        "sort": d.sort,
        "milestone": d.milestone,
        "doc_number": d.doc_number,
        "doc_type": d.doc_type.value if d.doc_type else None,
        "title": d.title,
        "owner": {"id": d.owner.id, "username": d.owner.username, "display_name": d.owner.display_name} if d.owner else None,
        "start_date": d.start_date,
        "due_date": d.due_date,
        "waived": d.waived,
        "note": d.note,
        "task": {"id": d.task.id, "title": d.task.title} if d.task else None,
        "document": (
            {
                "id": doc.id,
                "number": doc.full_number,
                "title": doc.title,
                "doc_type": doc.doc_type.value,
                "state": doc.state.value,
                "revision": doc.revision,
            }
            if doc
            else None
        ),
        **status_of(d, now),
    }


def summary(items: list[dict]) -> dict:
    """items 是 item_out 的結果。完成率 = 已完成 ÷（總數 − 不需交付）。"""
    counts = Counter(i["status"] for i in items)
    active = [i for i in items if i["status"] != "waived"]
    done = counts["done"]

    def group(key):
        g: dict[str, dict] = defaultdict(lambda: {"total": 0, "done": 0, "overdue": 0})
        for i in active:
            k = key(i)
            g[k]["total"] += 1
            g[k]["done"] += i["status"] == "done"
            g[k]["overdue"] += i["overdue"]
        return [{"name": k, **v} for k, v in g.items()]

    return {
        "total": len(active),
        "status": {s: counts.get(s, 0) for s in STATUSES},
        "done": done,
        "overdue": sum(i["overdue"] for i in items),
        "late": sum(i["late"] for i in items),
        "ratio": round(done / len(active), 3) if active else None,
        "milestones": group(lambda i: i["milestone"] or ""),
        "owners": group(lambda i: i["owner"]["display_name"] if i["owner"] else ""),
    }


# ---------------------------------------------------------------- 自動連結


def find_doc(db: Session, number: str, doc_type: DocType | None) -> Document | None:
    """依預定編號找文件（沒指定類型時依 BOM 的類型優先順序）。作廢的文件不算。"""
    from app.services.bom import find_document

    number = (number or "").strip()
    if not number:
        return None
    doc = find_by_number(db, number, doc_type) if doc_type else find_document(db, number)
    return doc if doc is not None and doc.state != DocState.obsolete else None


def link_documents(db: Session, items: list[Deliverable]) -> int:
    """替還沒連結、有預定編號的項目找文件。回傳新連結的數量（呼叫端負責 commit）。"""
    n = 0
    for d in items:
        if d.document_id is None and d.doc_number:
            doc = find_doc(db, d.doc_number, d.doc_type)
            if doc is not None:
                d.document_id = doc.id
                d.document = doc
                n += 1
    if n:
        db.flush()
    return n


# ---------------------------------------------------------------- 新增與修改


def check_unique(db: Session, project_id: int, doc_number: str, doc_type: DocType | None, exclude_id: int | None = None) -> None:
    if not doc_number:
        return
    stmt = select(Deliverable).where(
        Deliverable.project_id == project_id,
        Deliverable.doc_number == doc_number,
        Deliverable.doc_type.is_(None) if doc_type is None else Deliverable.doc_type == doc_type,
    )
    if exclude_id is not None:
        stmt = stmt.where(Deliverable.id != exclude_id)
    if db.scalar(stmt):
        raise DeliverableError(409, f"這個專案已經有編號 {doc_number} 的交付項目")


def apply(db: Session, d: Deliverable, data: dict) -> None:
    """套用欄位；預定日或負責人改變時重新提醒。"""
    old = (d.due_date, d.owner_id)
    if "document_id" in data and data["document_id"] is not None and not db.get(Document, data["document_id"]):
        raise DeliverableError(404, "找不到連結的文件")
    if "owner_id" in data and data["owner_id"] is not None and not db.get(User, data["owner_id"]):
        raise DeliverableError(404, "找不到負責人")
    start = data.get("start_date", d.start_date)
    due = data.get("due_date", d.due_date)
    if start is not None and due is not None and start > due:
        raise DeliverableError(422, f"開始日期 {start} 不能晚於預定日期 {due}")
    for k, v in data.items():
        setattr(d, k, v)
    if (d.due_date, d.owner_id) != old:
        d.reminded_stage, d.reminded_on = "", None


def next_sort(db: Session, project_id: int) -> int:
    items = db.scalars(select(Deliverable.sort).where(Deliverable.project_id == project_id)).all()
    return (max(items) + 1) if items else 1


# ---------------------------------------------------------------- Excel 匯入


HEADER_ALIASES = {
    "number": ["編號", "圖號", "文件編號", "預定編號", "NUMBER", "DOCNUMBER", "DRAWINGNO", "DWGNO", "NO"],
    "title": ["名稱", "標題", "圖名", "文件名稱", "TITLE", "NAME", "DESCRIPTION"],
    "doc_type": ["類型", "文件類型", "種類", "TYPE", "DOCTYPE"],
    "owner": ["負責人", "擔當", "負責", "設計者", "OWNER", "ASSIGNEE"],
    "start_date": ["開始日期", "開始日", "預定開始", "預定開始日", "START", "STARTDATE"],
    "due_date": ["預定日期", "預定日", "交期", "到期日", "預定完成日", "DUE", "DUEDATE", "DEADLINE"],
    "milestone": ["階段", "里程碑", "MILESTONE", "PHASE", "STAGE"],
    "note": ["備註", "說明", "NOTE", "NOTES", "REMARK", "REMARKS"],
}
TEMPLATE_HEADERS = ["階段", "編號", "名稱", "類型", "負責人", "開始日期", "預定日期", "備註"]
_TYPE_WORDS = {
    **{label: t for t, label in TYPE_LABEL.items()},
    **{t.value: t.value for t in DocType},
    "2D": "drawing_2d",
    "圖面": "drawing_2d",
    "3D": "model_3d",
    "模型": "model_3d",
    "規範": "standard",
    "表單": "form",
    "型錄": "catalog",
    "計算": "calculation",
}


def _norm(h) -> str:
    return re.sub(r"[\s._:：。()（）]", "", str(h or "")).upper()


def _match_header(cell) -> str | None:
    text = str(cell or "")
    for p in [text] + re.split(r"[/／、]", text):
        n = _norm(p)
        for key, aliases in HEADER_ALIASES.items():
            if n and n in aliases:
                return key
    return None


def _text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def parse_type(text: str) -> DocType | None:
    t = _TYPE_WORDS.get(text.strip()) or _TYPE_WORDS.get(_norm(text)) or _TYPE_WORDS.get(text.strip().lower())
    if t is None:
        raise ValueError(text)
    return DocType(t)


def parse_date(v) -> date | None:
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    text = _text(v)
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y%m%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(text)


@dataclass
class ImportRow:
    row: int
    data: dict
    action: str = "create"  # create／update／error
    errors: list[str] = field(default_factory=list)
    target_id: int | None = None
    owner_name: str = ""


def parse_excel(fp: BinaryIO) -> tuple[list[dict], list[str]]:
    """讀第一個工作表，回傳（[{列號, 欄位原始值}], 說明）。"""
    from openpyxl import load_workbook

    try:
        wb = load_workbook(fp, read_only=True, data_only=True)
    except Exception:  # noqa: BLE001
        raise DeliverableError(422, "無法讀取 Excel 檔（請使用 .xlsx 格式）")
    rows = list(wb.worksheets[0].iter_rows(values_only=True))
    wb.close()
    cols, header = {}, None
    for idx, row in enumerate(rows[:30]):
        found = {}
        for ci, cell in enumerate(row):
            key = _match_header(cell)
            if key and key not in found:
                found[key] = ci
        if ("title" in found or "number" in found) and len(found) >= 2:
            cols, header = found, idx
            break
    if header is None:
        raise DeliverableError(422, "找不到表頭：需要「名稱」或「編號」欄位，以及負責人、預定日期等欄位")
    out = []
    for idx, row in enumerate(rows[header + 1 :], start=header + 2):
        if not row or all(c is None or str(c).strip() == "" for c in row):
            continue
        out.append({"row": idx, **{k: (row[ci] if ci < len(row) else None) for k, ci in cols.items()}})
    return out, []


def preview(db: Session, project: Project, raw: list[dict]) -> list[ImportRow]:
    users = [u for u in db.scalars(select(User)).all() if u.is_active]
    by_name = {}
    for u in users:
        by_name.setdefault(u.username.lower(), u)
        by_name.setdefault(u.display_name, u)
    existing = {(d.doc_number, d.doc_type): d for d in load(db, project.id) if d.doc_number}
    seen: set = set()
    out = []
    for r in raw:
        number, title = _text(r.get("number")), _text(r.get("title"))
        item = ImportRow(row=r["row"], data={"doc_number": number, "title": title or number})
        if not number and not title:
            item.errors.append("沒有編號也沒有名稱")
        type_text = _text(r.get("doc_type"))
        try:
            item.data["doc_type"] = parse_type(type_text) if type_text else None
        except ValueError:
            item.errors.append(f"不認得的類型「{type_text}」")
            item.data["doc_type"] = None
        owner_text = _text(r.get("owner"))
        if owner_text:
            u = by_name.get(owner_text) or by_name.get(owner_text.lower())
            if u is None:
                item.errors.append(f"找不到負責人「{owner_text}」")
            else:
                item.data["owner_id"], item.owner_name = u.id, u.display_name
        try:
            item.data["due_date"] = parse_date(r.get("due_date"))
        except ValueError:
            item.errors.append(f"預定日期「{_text(r.get('due_date'))}」格式不對（例如 2026-12-31）")
        if "start_date" in r:
            try:
                item.data["start_date"] = parse_date(r.get("start_date"))
            except ValueError:
                item.errors.append(f"開始日期「{_text(r.get('start_date'))}」格式不對（例如 2026-12-01）")
        sd, dd = item.data.get("start_date"), item.data.get("due_date")
        if sd and dd and sd > dd:
            item.errors.append("開始日期晚於預定日期")
        if "milestone" in r:
            item.data["milestone"] = _text(r.get("milestone"))
        if "note" in r:
            item.data["note"] = _text(r.get("note"))
        key = (number, item.data["doc_type"])
        if number and key in seen:
            item.errors.append(f"編號 {number} 在檔案裡重複")
        seen.add(key)
        if item.errors:
            item.action = "error"
        elif number and key in existing:
            item.action, item.target_id = "update", existing[key].id
        out.append(item)
    return out


def commit_import(db: Session, project: Project, rows: list[ImportRow], user: User) -> dict:
    created = updated = 0
    sort = next_sort(db, project.id)
    for r in rows:
        if r.action == "create":
            d = Deliverable(project_id=project.id, created_by_id=user.id, sort=sort, note="", milestone="")
            sort += 1
            apply(db, d, r.data)
            db.add(d)
            created += 1
        elif r.action == "update":
            apply(db, db.get(Deliverable, r.target_id), r.data)
            updated += 1
    db.flush()
    link_documents(db, load(db, project.id))
    return {"created": created, "updated": updated, "skipped": sum(r.action == "error" for r in rows)}


def export_excel(project: Project, items: list[dict]) -> bytes:
    import io

    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "交付清單"
    headers = TEMPLATE_HEADERS + ["狀態", "逾期天數", "完成日", "連結文件", "文件狀態"]
    ws.append([f"{project.code} {project.name} 交付清單｜{today()}"])
    ws["A1"].font = Font(bold=True, size=12)
    ws.append(headers)
    for c in ws[2]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor=pdf_brand.XLSX_HEAD_DARK)
    for i in items:
        ws.append(
            [
                i["milestone"],
                i["doc_number"],
                i["title"],
                TYPE_LABEL.get(i["doc_type"], "") if i["doc_type"] else "",
                i["owner"]["display_name"] if i["owner"] else "",
                i["start_date"],
                i["due_date"],
                i["note"],
                STATUS_LABEL[i["status"]] + ("（逾期完成）" if i["late"] else ""),
                i["overdue_days"] or "",
                i["done_on"],
                i["document"]["number"] if i["document"] else "",
                reports.STATE_LABEL.get(i["document"]["state"], "") if i["document"] else "",
            ]
        )
    for col, w in zip("ABCDEFGHIJKLM", [14, 18, 30, 12, 12, 12, 12, 24, 14, 10, 12, 18, 10]):
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows(min_row=3, min_col=6, max_col=7):
        for c in row:
            c.number_format = "yyyy-mm-dd"
    for row in ws.iter_rows(min_row=3, min_col=11, max_col=11):
        for c in row:
            c.number_format = "yyyy-mm-dd"
    ws.freeze_panes = "A3"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def template_excel() -> bytes:
    import io

    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "交付清單"
    ws.append(TEMPLATE_HEADERS)
    for c in ws[1]:
        c.font = Font(bold=True)
    ws.append(["細部設計", "RSH320AB0000", "主殼", "2D 圖面", "", date.today() + timedelta(days=10), date.today() + timedelta(days=30),
               "負責人填帳號或顯示名稱；開始日期可空白"])
    ws["F2"].number_format = ws["G2"].number_format = "yyyy-mm-dd"
    for col, w in zip("ABCDEFGH", [14, 18, 30, 12, 12, 14, 14, 24]):
        ws.column_dimensions[col].width = w
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------- 每日提醒


def send_reminders(db: Session, now: date | None = None) -> dict:
    """送出到期與逾期提醒（呼叫端負責 commit）。同一天重跑不會重複通知。"""
    now = now or today()
    from app.services import work_tasks

    remind_days = get_settings().deliverable_remind_days
    items = [d for d in load(db) if d.owner is not None and d.due_date is not None and not d.waived]
    link_documents(db, items)
    stats = Counter()
    weekly: dict[int, list[Deliverable]] = defaultdict(list)
    for d in items:
        st = status_of(d, now)
        if st["status"] == "done" or not project_status.is_live(d.project):
            continue
        if work_tasks.reminds(d.task, d.owner_id, now):  # 工作自己會提醒，同一張圖不重複
            continue
        link = f"/projects/{d.project_id}?tab=deliverables"
        label = f"{d.project.code}｜{d.doc_number + ' ' if d.doc_number else ''}{d.title}"
        days_left = (d.due_date - now).days
        if 0 <= days_left <= remind_days and d.reminded_stage == "":
            when = "今天" if days_left == 0 else f"{days_left} 天後（{d.due_date}）"
            notify(db, [d.owner], f"交付項目{when}到期：{label}", f"預定日期 {d.due_date}，目前{STATUS_LABEL[st['status']]}。", link)
            d.reminded_stage, d.reminded_on = "due_soon", now
            stats["due_soon"] += 1
        elif days_left < 0 and d.reminded_stage in ("", "due_soon"):
            notify(db, [d.owner], f"交付項目已逾期：{label}", f"預定日期 {d.due_date}，已逾期 {-days_left} 天，目前{STATUS_LABEL[st['status']]}。", link)
            d.reminded_stage, d.reminded_on = "overdue", now
            stats["overdue"] += 1
        elif days_left < 0 and d.reminded_on is not None and (now - d.reminded_on).days >= WEEKLY:
            weekly[d.owner_id].append(d)
    for ds in weekly.values():
        owner = ds[0].owner
        lines = "\n".join(f"・{d.project.code} {d.doc_number} {d.title}（預定 {d.due_date}，逾期 {(now - d.due_date).days} 天）" for d in ds)
        notify(db, [owner], f"你有 {len(ds)} 項交付逾期", lines, "/home")
        for d in ds:
            d.reminded_stage, d.reminded_on = "overdue_weekly", now
        stats["weekly"] += 1
    db.flush()
    return {"due_soon": stats["due_soon"], "overdue": stats["overdue"], "weekly": stats["weekly"]}


# ---------------------------------------------------------------- 首頁與報表


def for_user(db: Session, user: User, limit: int = 10) -> tuple[int, int, list[dict]]:
    """首頁：我負責、未完成，已逾期或 14 天內到期的項目（逾期在前）。回傳（數量, 逾期數, 前 limit 筆）。"""
    now = today()
    items = load(db, owner_id=user.id)
    link_documents(db, items)
    out = []
    for d in items:
        i = item_out(d, now)
        if i["status"] in ("done", "waived") or d.due_date is None or not project_status.is_live(d.project):
            continue
        if i["overdue"] or i["days_left"] <= DUE_SOON_DAYS:
            out.append(i)
    out.sort(key=lambda i: (not i["overdue"], i["due_date"]))
    return len(out), sum(i["overdue"] for i in out), out[:limit]


def project_stats(db: Session, project_id: int | None = None) -> dict[int, dict]:
    """各專案的交付統計 {project_id: {total, done, overdue, ratio}}；給 project_id 時只算那個專案。"""
    now = today()
    items = load(db, project_id=project_id)
    link_documents(db, items)
    # P73：只算狀態，不組整筆輸出（結果與 summary() 相同）
    acc: dict[int, dict] = defaultdict(lambda: {"total": 0, "done": 0, "overdue": 0})
    for d in items:
        st = status_of(d, now)
        a = acc[d.project_id]
        a["total"] += st["status"] != "waived"
        a["done"] += st["status"] == "done"
        a["overdue"] += st["overdue"]
    return {pid: {**a, "ratio": round(a["done"] / a["total"], 3) if a["total"] else None} for pid, a in acc.items()}


def report_stats(db: Session, start: date, end: date, project_id: int | None = None) -> dict:
    """報表：期間內到期項目的準時率，以及目前所有逾期項目（不限期間）。"""
    now = today()
    items = load(db, project_id if project_id else None)
    if project_id == 0:  # 「未指定專案」沒有交付清單
        items = []
    link_documents(db, items)
    out = [item_out(d, now) for d in items]
    due = [i for i in out if i["status"] != "waived" and i["due_date"] and start <= i["due_date"] <= min(end, now)]
    on_time = [i for i in due if i["status"] == "done" and not i["late"]]
    overdue = sorted((i for i in out if i["overdue"]), key=lambda i: -i["overdue_days"])
    return {
        "due": len(due),
        "on_time": len(on_time),
        "late": sum(i["late"] for i in due),
        "open": sum(i["status"] != "done" for i in due),
        "on_time_rate": round(len(on_time) / len(due), 3) if due else None,
        "overdue": [
            {
                "id": i["id"],
                "project": i["project"],
                "doc_number": i["doc_number"],
                "title": i["title"],
                "owner": i["owner"]["display_name"] if i["owner"] else "",
                "due_date": i["due_date"],
                "overdue_days": i["overdue_days"],
                "status": i["status"],
            }
            for i in overdue
        ],
    }


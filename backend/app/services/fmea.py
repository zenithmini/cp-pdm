"""DFMEA 設計失效模式與影響分析（P40）。

- 一份分析掛在一份組立或零件文件上，逐列填寫項目或功能、失效模式、影響、原因、現行預防與偵測管制
- 嚴重度 S、發生度 O、偵測度 D 各 1～10；依 AIAG-VDA 2019 的對照表算出行動優先度 AP（H／M／L），並列出 RPN＝S×O×D
- 高風險（H）項目要有對策：負責人、期限，追蹤到完成或註明不採取；完成後可重新評分
- 確認時記下版次；分析對象或關聯文件發行新版後標示「需重新檢討」並通知建立人
"""

import io
from datetime import date, datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    BomLine,
    DocType,
    Document,
    Fmea,
    FmeaRow,
    Inspection,
    Lesson,
    Role,
    SystemSetting,
    User,
    utcnow,
)
from app.services import audit, pdf_brand
from app.services.notify import notify
from app.services.versioning import VersioningError

KEY = "fmea_settings"
STATUS = {"draft": "編輯中", "active": "已確認"}
ACTION_STATUS = {"open": "進行中", "done": "已完成", "cancelled": "不採取"}
AP_LABEL = {"H": "高", "M": "中", "L": "低"}
TARGET_TYPES = (DocType.model_3d, DocType.drawing_2d)
MAX_ROWS = 200

# 機械設計常用的評分說明（1～10），管理員可在系統頁修改
DEFAULT_CRITERIA = {
    "S": [
        "無可察覺的影響",
        "外觀或噪音些微不良，少數客戶察覺",
        "外觀、噪音或手感不良，多數客戶察覺",
        "次要功能性能略降",
        "次要功能喪失或性能明顯下降",
        "主要功能性能下降，仍可運轉",
        "主要功能喪失，設備停機",
        "主要功能喪失且需大修或更換組件",
        "違反法規要求（有預警）",
        "影響人員安全或違反法規（無預警）",
    ],
    "O": [
        "以預防管制排除失效（防呆、標準件驗證）",
        "沿用成熟設計，幾乎沒有失效紀錄",
        "沿用設計小幅修改，失效極少",
        "類似設計失效很少",
        "類似設計偶有失效",
        "新設計但有計算或標準依據",
        "新設計，計算依據有限",
        "新設計，缺少經驗與計算依據",
        "新材料或新工法，類似條件常失效",
        "全新技術，預期經常失效",
    ],
    "D": [
        "設計上已排除失效，不需偵測",
        "已驗證的計算或模擬幾乎必定偵測到",
        "標準化試驗必定偵測到",
        "試作功能測試很可能偵測到",
        "試作測試可能偵測到",
        "壽命或耐久試驗才可能偵測到",
        "只有量產初期才可能發現",
        "偵測方法未經驗證",
        "偵測方法不可靠",
        "沒有偵測方法",
    ],
}
DEFAULTS = {"require_action": True, "submit_check": False}


def fail(status: int, message: str):
    raise VersioningError(status, message)


def today() -> date:
    from app.services import reports

    return reports.today()


# ---------------------------------------------------------------- AP 與 RPN

# AIAG-VDA 2019 DFMEA 行動優先度對照表：(S 下限, O 下限) → (D 7-10, D 5-6, D 2-4, D 1)
_AP_TABLE = [
    (9, [(8, "HHHH"), (6, "HHHH"), (4, "HHHM"), (2, "HMLL"), (1, "LLLL")]),
    (7, [(8, "HHHH"), (6, "HHHM"), (4, "HMMM"), (2, "MMLL"), (1, "LLLL")]),
    (4, [(8, "HHMM"), (6, "MMML"), (4, "MLLL"), (2, "LLLL"), (1, "LLLL")]),
    (2, [(8, "MMLL"), (6, "LLLL"), (4, "LLLL"), (2, "LLLL"), (1, "LLLL")]),
    (1, [(1, "LLLL")]),
]


def action_priority(s: int | None, o: int | None, d: int | None) -> str:
    """S／O／D 都填才計算；回傳 H、M、L，否則空字串。"""
    if not s or not o or not d:
        return ""
    for s_min, rows in _AP_TABLE:
        if s >= s_min:
            for o_min, cols in rows:
                if o >= o_min:
                    idx = 0 if d >= 7 else 1 if d >= 5 else 2 if d >= 2 else 3
                    return cols[idx]
    return "L"


def rpn(s: int | None, o: int | None, d: int | None) -> int | None:
    return s * o * d if s and o and d else None


def _recalc(r: FmeaRow) -> None:
    r.ap, r.rpn = action_priority(r.severity, r.occurrence, r.detection), rpn(r.severity, r.occurrence, r.detection)
    if any(v is not None for v in (r.new_severity, r.new_occurrence, r.new_detection)):
        ns = r.new_severity or r.severity
        no = r.new_occurrence or r.occurrence
        nd = r.new_detection or r.detection
        r.new_ap, r.new_rpn = action_priority(ns, no, nd), rpn(ns, no, nd)
    else:
        r.new_ap, r.new_rpn = "", None


def has_action(r: FmeaRow) -> bool:
    """H 項目的對策要件：有建議對策且進行中或已完成，或註明不採取的原因。"""
    if r.action_status == "cancelled":
        return bool(r.action_taken.strip())
    return bool(r.action.strip()) and r.action_status in ("open", "done")


def is_open_h(r: FmeaRow) -> bool:
    return r.ap == "H" and r.action_status not in ("done", "cancelled")


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = dict(row.value) if row else {}
    crit = v.get("criteria") or {}
    criteria = {}
    for k, default in DEFAULT_CRITERIA.items():
        given = crit.get(k)
        criteria[k] = [str(x) for x in given] if isinstance(given, list) and len(given) == 10 else list(default)
    return {"require_action": bool(v.get("require_action", DEFAULTS["require_action"])),
            "submit_check": bool(v.get("submit_check", DEFAULTS["submit_check"])), "criteria": criteria}


def save_config(db: Session, value: dict, user: User) -> dict:
    value = value or {}
    crit = value.get("criteria") or {}
    criteria = {}
    for k, default in DEFAULT_CRITERIA.items():
        given = crit.get(k, default)
        if not isinstance(given, list) or len(given) != 10 or not all(isinstance(x, str) and x.strip() for x in given):
            fail(422, f"{k} 的評分說明要 1～10 各一行，不能空白")
        criteria[k] = [x.strip()[:200] for x in given]
    cfg = {"require_action": bool(value.get("require_action", True)), "submit_check": bool(value.get("submit_check", False)),
           "criteria": criteria}
    row = db.get(SystemSetting, KEY)
    if row:
        row.value = cfg
    else:
        db.add(SystemSetting(key=KEY, value=cfg))
    audit.log(db, user, "fmea_settings", "system", None, require_action=cfg["require_action"], submit_check=cfg["submit_check"])
    db.flush()
    return cfg


# ---------------------------------------------------------------- 載入與輸出


def _options():
    return (
        selectinload(Fmea.document).selectinload(Document.versions),
        selectinload(Fmea.document).selectinload(Document.project),
        selectinload(Fmea.version),
        selectinload(Fmea.created_by),
        selectinload(Fmea.confirmed_by),
        selectinload(Fmea.rows).selectinload(FmeaRow.owner),
        selectinload(Fmea.rows).selectinload(FmeaRow.document),
        selectinload(Fmea.rows).selectinload(FmeaRow.lesson),
        selectinload(Fmea.rows).selectinload(FmeaRow.inspection),
    )


def load(db: Session, fid: int) -> Fmea:
    f = db.scalar(select(Fmea).where(Fmea.id == fid).options(*_options()))
    if not f:
        fail(404, "找不到 DFMEA")
    return f


def _user(u: User | None) -> dict | None:
    return {"id": u.id, "display_name": u.display_name} if u else None


def can_edit(f: Fmea, user: User) -> bool:
    return user.role == Role.admin or user.id == f.created_by_id


def can_act(f: Fmea, r: FmeaRow, user: User) -> bool:
    return can_edit(f, user) or (r.owner_id is not None and r.owner_id == user.id)


def overdue_days(r: FmeaRow, now: date | None = None) -> int:
    if r.action_status != "open" or not r.due_date:
        return 0
    return max(0, ((now or today()) - r.due_date).days)


def counts(f: Fmea) -> dict:
    aps = [r.ap for r in f.rows]
    return {"rows": len(f.rows), "H": aps.count("H"), "M": aps.count("M"), "L": aps.count("L"), "blank": aps.count(""),
            "open_h": sum(1 for r in f.rows if is_open_h(r)),
            "h_no_action": sum(1 for r in f.rows if r.ap == "H" and not has_action(r)),
            "actions_open": sum(1 for r in f.rows if r.action_status == "open"),
            "actions_done": sum(1 for r in f.rows if r.action_status == "done"),
            "overdue": sum(1 for r in f.rows if overdue_days(r))}


def row_out(r: FmeaRow, f: Fmea | None = None, user: User | None = None) -> dict:
    out = {
        "id": r.id, "sort": r.sort, "item": r.item, "failure_mode": r.failure_mode, "effect": r.effect, "severity": r.severity,
        "cause": r.cause, "prevention": r.prevention, "occurrence": r.occurrence, "detection_ctrl": r.detection_ctrl,
        "detection": r.detection, "ap": r.ap, "rpn": r.rpn, "action": r.action, "owner": _user(r.owner),
        "due_date": r.due_date.isoformat() if r.due_date else None, "action_status": r.action_status,
        "action_taken": r.action_taken, "completed_at": r.completed_at.isoformat() if r.completed_at else None,
        "new_severity": r.new_severity, "new_occurrence": r.new_occurrence, "new_detection": r.new_detection,
        "new_ap": r.new_ap, "new_rpn": r.new_rpn, "overdue_days": overdue_days(r), "has_action": has_action(r),
        "document": {"id": r.document.id, "full_number": r.document.full_number, "title": r.document.title} if r.document else None,
        "lesson": {"id": r.lesson.id, "number": r.lesson.number, "title": r.lesson.title} if r.lesson else None,
        "inspection": {"id": r.inspection.id, "number": r.inspection.number} if r.inspection else None,
    }
    if f is not None and user is not None:
        out["can_act"] = can_act(f, r, user)
    return out


def _doc_brief(d: Document) -> dict:
    return {"id": d.id, "doc_number": d.doc_number, "full_number": d.full_number, "title": d.title, "doc_type": d.doc_type.value}


def fmea_out(f: Fmea, user: User | None = None, full: bool = True) -> dict:
    d = f.document
    out = {
        "id": f.id,
        "number": f.number,
        "title": f.title,
        "scope": f.scope,
        "team": f.team,
        "document": _doc_brief(d),
        "project": {"id": d.project.id, "code": d.project.code, "name": d.project.name} if d.project else None,
        "version": {"id": f.version.id, "label": f.version.label, "revision": f.version.revision} if f.version else None,
        "latest_version": {"id": d.latest_version.id, "label": d.latest_version.label} if d.latest_version else None,
        "status": f.status,
        "needs_review": f.needs_review,
        "confirmed_by": _user(f.confirmed_by),
        "confirmed_at": f.confirmed_at.isoformat() if f.confirmed_at else None,
        "created_by": _user(f.created_by),
        "created_at": f.created_at.isoformat(),
        "updated_at": f.updated_at.isoformat() if f.updated_at else None,
        "counts": counts(f),
    }
    if full:
        out["rows"] = [row_out(r, f, user) for r in f.rows]
    if user is not None:
        out["can_edit"] = can_edit(f, user) and f.status == "draft"
        out["can_confirm"] = can_edit(f, user) and (f.status == "draft" or f.needs_review)
        out["can_reopen"] = can_edit(f, user) and f.status == "active"
        out["can_delete"] = user.role == Role.admin or (can_edit(f, user) and f.status == "draft")
        out["can_copy"] = user.role in (Role.admin, Role.engineer)
    return out


# ---------------------------------------------------------------- 輸入整理


def _score(v, label: str) -> int | None:
    if v is None or v == "":
        return None
    try:
        n = int(v)
    except (TypeError, ValueError):
        fail(422, f"{label}要是 1～10 的整數")
    if str(v).strip() not in (str(n), f"{n}.0") or not 1 <= n <= 10:
        fail(422, f"{label}要是 1～10 的整數")
    return n


def _date(v, label: str) -> date | None:
    if not v:
        return None
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        fail(422, f"{label}日期格式不正確")


def _user_id(db: Session, v, label: str) -> int | None:
    if not v:
        return None
    u = db.get(User, v)
    if not u or not u.is_active:
        fail(404, f"{label}找不到負責人")
    return u.id


def _ref(db: Session, model, v, label: str) -> int | None:
    if not v:
        return None
    if not db.get(model, v):
        fail(404, f"{label}找不到")
    return v


def clean_rows(db: Session, rows: list) -> list[dict]:
    out = []
    for i, r in enumerate(rows or []):
        r = r or {}
        text = {k: (r.get(k) or "").strip() for k in ("item", "failure_mode", "effect", "cause", "prevention", "detection_ctrl", "action")}
        scores = [r.get(k) for k in ("severity", "occurrence", "detection")]
        if not any(text.values()) and all(v in (None, "") for v in scores):
            continue  # 空白列略過
        label = f"第 {i + 1} 列（{text['item'][:20] or text['failure_mode'][:20] or '未命名'}）"
        if not text["failure_mode"]:
            fail(422, f"{label}請填寫失效模式")
        status = r.get("action_status") or ""
        if status not in ("", *ACTION_STATUS):
            fail(422, f"{label}對策狀態不正確")
        owner_id = _user_id(db, r.get("owner_id"), label)
        due = _date(r.get("due_date"), f"{label}期限")
        if status in ("open", "done") and not text["action"]:
            fail(422, f"{label}請填寫建議對策")
        if status == "open" and (not owner_id or not due):
            fail(422, f"{label}對策進行中時要指定負責人與期限")
        out.append({
            "id": r.get("id"), **{k: v[:255] if k == "item" else v for k, v in text.items()},
            "severity": _score(scores[0], f"{label}嚴重度 S"), "occurrence": _score(scores[1], f"{label}發生度 O"),
            "detection": _score(scores[2], f"{label}偵測度 D"), "owner_id": owner_id, "due_date": due, "action_status": status,
            "document_id": _ref(db, Document, r.get("document_id"), f"{label}關聯文件"),
        })
    if len(out) > MAX_ROWS:
        fail(422, f"一份 DFMEA 最多 {MAX_ROWS} 列")
    return out


def _assign_notice(db: Session, f: Fmea, r: FmeaRow, user: User) -> None:
    if r.owner_id and r.owner_id != user.id:
        owner = r.owner or db.get(User, r.owner_id)
        notify(db, [owner], f"DFMEA 對策指派：{f.number}",
               f"{user.display_name} 指派你負責「{(r.failure_mode or r.item)[:60]}」的對策：{r.action[:120]}"
               + (f"（期限 {r.due_date}）" if r.due_date else ""), f"/fmeas/{f.id}", exclude=user)


def _set_rows(db: Session, f: Fmea, rows: list[dict], user: User) -> None:
    keep = {r.id: r for r in f.rows}
    new_rows = []
    for i, data in enumerate(rows):
        r = keep.pop(data.pop("id", None), None) or FmeaRow()
        old_owner = r.owner_id
        for k, v in data.items():
            setattr(r, k, v)
        r.sort = i + 1
        if r.action_status == "done" and not r.completed_at:
            r.completed_at = utcnow()
        elif r.action_status != "done":
            r.completed_at = None
        _recalc(r)
        new_rows.append((r, old_owner))
    f.rows = [r for r, _ in new_rows]
    db.flush()
    for r, old_owner in new_rows:
        if r.owner_id and r.owner_id != old_owner and r.action_status == "open":
            db.refresh(r, ["owner"])
            _assign_notice(db, f, r, user)


# ---------------------------------------------------------------- 建立與修改


def _apply_header(f: Fmea, data: dict) -> None:
    if "title" in data:
        title = (data.get("title") or "").strip()
        if not title:
            fail(422, "請填寫標題")
        f.title = title[:255]
    if "scope" in data:
        f.scope = data.get("scope") or ""
    if "team" in data:
        f.team = (data.get("team") or "").strip()[:255]


def bom_rows(db: Session, doc: Document) -> list[dict]:
    """組立 BOM（最新發行版，沒有就用目前版本）的子件，每個子件一列空白列。"""
    v = doc.latest_released_version or doc.latest_version
    if not v:
        return []
    lines = db.scalars(select(BomLine).where(BomLine.version_id == v.id)
                       .options(selectinload(BomLine.child_document), selectinload(BomLine.child_part))
                       .order_by(BomLine.line_no)).all()
    rows, seen = [], set()
    for ln in lines:
        if ln.child_document:
            if ln.child_document_id in seen:
                continue
            seen.add(ln.child_document_id)
            label, doc_id = ln.child_document.title or ln.child_document.doc_number, ln.child_document_id
        elif ln.child_part:
            label, doc_id = f"{ln.child_part.part_number} {ln.child_part.name}".strip(), None
        else:
            label, doc_id = f"{ln.raw_number} {ln.raw_name}".strip(), None
        if label:
            rows.append({"item": f"{label}：".strip()[:255], "failure_mode": "", "effect": "", "cause": "", "prevention": "",
                         "detection_ctrl": "", "action": "", "severity": None, "occurrence": None, "detection": None,
                         "owner_id": None, "due_date": None, "action_status": "", "document_id": doc_id})
    return rows[:MAX_ROWS]


def create(db: Session, user: User, data: dict) -> Fmea:
    doc = db.scalar(select(Document).where(Document.id == data.get("document_id")).options(selectinload(Document.versions)))
    if not doc:
        fail(404, "找不到文件")
    if doc.doc_type not in TARGET_TYPES:
        fail(422, "DFMEA 只能掛在 3D 模型或 2D 圖面上")
    f = Fmea(document=doc, version=doc.latest_version, created_by_id=user.id, status="draft")
    _apply_header(f, {"title": data.get("title"), **{k: data[k] for k in ("scope", "team") if k in data}})
    rows = clean_rows(db, data.get("rows") or [])
    if data.get("from_bom"):
        rows += bom_rows(db, doc)
    db.add(f)
    db.flush()
    f.number = f"FM-{f.id:05d}"
    # BOM 帶入的列只有項目名稱，直接建立（不走失效模式必填檢查）
    f.rows = []
    for i, r in enumerate(rows[:MAX_ROWS]):
        r.pop("id", None)
        row = FmeaRow(sort=i + 1, **r)
        _recalc(row)
        f.rows.append(row)
    db.flush()
    audit.log(db, user, "fmea_create", "fmea", f.id, number=f.number, document=doc.full_number, rows=len(f.rows))
    return f


def update(db: Session, f: Fmea, user: User, data: dict) -> None:
    if not can_edit(f, user):
        fail(403, "只有建立人或管理員可以修改 DFMEA")
    if f.status != "draft":
        fail(409, "DFMEA 已確認，請先重新開啟")
    _apply_header(f, data)
    if data.get("rows") is not None:
        _set_rows(db, f, clean_rows(db, data["rows"]), user)
    db.flush()
    audit.log(db, user, "fmea_update", "fmea", f.id, number=f.number, fields=sorted(data.keys()), rows=len(f.rows))


def update_action(db: Session, f: Fmea, row_id: int, user: User, data: dict) -> None:
    """更新一列的對策；已確認的分析也可以更新，不必重新開啟。負責人只能更新進度、採取措施、重新評分與關聯。"""
    r = next((x for x in f.rows if x.id == row_id), None)
    if not r:
        fail(404, "找不到這一列")
    if not can_act(f, r, user):
        fail(403, "只有建立人、管理員或對策負責人可以更新對策")
    editor = can_edit(f, user)
    label = f"「{(r.failure_mode or r.item)[:30]}」"
    old_owner = r.owner_id
    if editor:
        if "action" in data:
            r.action = (data.get("action") or "").strip()
        if "owner_id" in data:
            r.owner_id = _user_id(db, data.get("owner_id"), label)
        if "due_date" in data:
            r.due_date = _date(data.get("due_date"), f"{label}期限")
    elif any(k in data and data[k] != getattr(r, k, None) for k in ("action", "owner_id")):
        fail(403, "負責人不能修改建議對策或改派負責人")
    if "action_taken" in data:
        r.action_taken = (data.get("action_taken") or "").strip()
    for k in ("new_severity", "new_occurrence", "new_detection"):
        if k in data:
            setattr(r, k, _score(data.get(k), f"{label}重新評分"))
    if "document_id" in data:
        r.document_id = _ref(db, Document, data.get("document_id"), f"{label}關聯文件")
    if "lesson_id" in data:
        r.lesson_id = _ref(db, Lesson, data.get("lesson_id"), f"{label}設計經驗")
    if "inspection_id" in data:
        r.inspection_id = _ref(db, Inspection, data.get("inspection_id"), f"{label}檢驗單")
    if "action_status" in data:
        status = data.get("action_status") or ""
        if status not in ("", *ACTION_STATUS):
            fail(422, "對策狀態不正確")
        r.action_status = status
    if r.action_status in ("open", "done") and not r.action:
        fail(422, f"{label}請填寫建議對策")
    if r.action_status == "open" and (not r.owner_id or not r.due_date):
        fail(422, f"{label}對策進行中時要指定負責人與期限")
    if r.action_status == "done" and not r.action_taken:
        fail(422, f"{label}完成時請填寫實際採取的措施")
    if r.action_status == "cancelled" and not r.action_taken:
        fail(422, f"{label}不採取時請在採取措施欄寫明原因")
    if r.action_status == "done":
        r.completed_at = r.completed_at or utcnow()
    else:
        r.completed_at = None
    _recalc(r)
    db.flush()
    if r.owner_id and r.owner_id != old_owner and r.action_status == "open":
        db.refresh(r, ["owner"])
        _assign_notice(db, f, r, user)
    audit.log(db, user, "fmea_action", "fmea", f.id, number=f.number, row=(r.failure_mode or r.item)[:60],
              status=r.action_status or None, new_ap=r.new_ap or None)


def confirm(db: Session, f: Fmea, user: User) -> None:
    if not can_edit(f, user):
        fail(403, "只有建立人或管理員可以確認 DFMEA")
    if f.status == "active" and not f.needs_review:
        fail(409, "DFMEA 已經確認")
    if not f.rows:
        fail(422, "請先填寫失效模式")
    blank = [r for r in f.rows if not r.ap]
    if blank:
        fail(422, f"還有 {len(blank)} 列沒有完成 S／O／D 評分：" + "、".join((r.failure_mode or r.item)[:20] for r in blank[:5]))
    if get_config(db)["require_action"]:
        missing = [r for r in f.rows if r.ap == "H" and not has_action(r)]
        if missing:
            fail(422, f"{len(missing)} 項 AP＝H 沒有對策：" + "、".join((r.failure_mode or r.item)[:20] for r in missing[:5])
                 + "。請填寫建議對策、負責人與期限，或註明不採取的原因")
    f.status, f.needs_review = "active", False
    f.confirmed_by_id, f.confirmed_at = user.id, utcnow()
    f.version = f.document.latest_version
    db.flush()
    db.refresh(f)
    audit.log(db, user, "fmea_confirm", "fmea", f.id, number=f.number, version=f.version.label if f.version else None,
              h=counts(f)["H"])
    from app.services import control_plans

    control_plans.on_fmea_confirmed(db, f, user)  # P81：管制計畫需重新確認


def reopen(db: Session, f: Fmea, user: User) -> None:
    if not can_edit(f, user):
        fail(403, "只有建立人或管理員可以重新開啟")
    if f.status != "active":
        fail(409, "DFMEA 尚未確認")
    f.status = "draft"
    f.confirmed_by_id, f.confirmed_at = None, None
    db.flush()
    audit.log(db, user, "fmea_reopen", "fmea", f.id, number=f.number)


def delete(db: Session, f: Fmea, user: User) -> None:
    if user.role != Role.admin and (f.status != "draft" or not can_edit(f, user)):
        fail(409, "只能刪除自己編輯中的 DFMEA；已確認的請找管理員")
    audit.log(db, user, "fmea_delete", "fmea", f.id, number=f.number)
    db.delete(f)
    db.flush()


def copy(db: Session, f: Fmea, user: User, document_id: int | None = None) -> Fmea:
    """複製成新分析（例如相似組立）；保留建議對策文字，對策狀態、負責人與重新評分清空。"""
    if user.role not in (Role.admin, Role.engineer):
        fail(403, "只有工程師以上可以複製")
    new = create(db, user, {"document_id": document_id or f.document_id, "title": f"{f.title}（複本）"[:255], "scope": f.scope,
                            "team": f.team})
    for i, r in enumerate(f.rows):
        row = FmeaRow(sort=i + 1, item=r.item, failure_mode=r.failure_mode, effect=r.effect, severity=r.severity, cause=r.cause,
                      prevention=r.prevention, occurrence=r.occurrence, detection_ctrl=r.detection_ctrl, detection=r.detection,
                      action=r.action, document_id=r.document_id)
        _recalc(row)
        new.rows.append(row)
    db.flush()
    audit.log(db, user, "fmea_copy", "fmea", new.id, number=new.number, source=f.number)
    return new


# ---------------------------------------------------------------- 發行與送審


def _related(db: Session, doc_ids: list[int]) -> list[Fmea]:
    if not doc_ids:
        return []
    ids = set(db.scalars(select(Fmea.id).where(Fmea.document_id.in_(doc_ids))).all())
    ids |= set(db.scalars(select(FmeaRow.fmea_id).where(FmeaRow.document_id.in_(doc_ids))).all())
    if not ids:
        return []
    return list(db.scalars(select(Fmea).where(Fmea.id.in_(ids)).options(*_options()).order_by(Fmea.id.desc())).all())


def on_released(db: Session, doc: Document, user: User) -> None:
    """分析對象或關聯文件發行新版：已確認的分析標示需重新檢討，通知建立人與確認人。"""
    rel = doc.latest_released_version
    for f in _related(db, [doc.id]):
        if f.status != "active" or f.needs_review:
            continue
        if f.document_id == doc.id and rel and f.version_id == rel.id:
            continue
        f.needs_review = True
        notify(db, [f.created_by, f.confirmed_by], f"DFMEA 需重新檢討：{f.number}",
               f"{doc.full_number} {doc.title} 已發行 {rel.revision if rel else ''} 版，請檢討 DFMEA {f.number} {f.title} 的失效模式與評分是否仍適用",
               f"/fmeas/{f.id}", exclude=user)
    db.flush()


def precheck(db: Session, docs: list[Document]) -> dict:
    cfg = get_config(db)
    items = []
    if cfg["submit_check"]:
        ids = {d.id for d in docs}
        for f in db.scalars(select(Fmea).where(Fmea.document_id.in_(ids)).options(*_options())):
            missing = [r for r in f.rows if r.ap == "H" and not has_action(r)]
            if missing:
                items.append({"id": f.id, "number": f.number, "title": f.title, "document_id": f.document_id,
                              "full_number": f.document.full_number, "missing": len(missing),
                              "rows": [(r.failure_mode or r.item)[:40] for r in missing[:5]]})
    return {"enabled": cfg["submit_check"], "items": items, "blocked": bool(items)}


def submit_guard(db: Session, docs: list[Document]) -> None:
    p = precheck(db, docs)
    if p["blocked"]:
        x = p["items"][0]
        more = f" 等 {len(p['items'])} 份" if len(p["items"]) > 1 else ""
        fail(422, f"DFMEA 有 AP＝H 的項目沒有對策：{x['full_number']} 的 {x['number']}（{x['missing']} 項）{more}，請先填寫對策")


# ---------------------------------------------------------------- 提醒


def send_reminders(db: Session, now: date | None = None, days: int = 3) -> dict:
    now = now or today()
    limit = now + timedelta(days=days)
    rows = db.scalars(select(FmeaRow).where(FmeaRow.action_status == "open", FmeaRow.due_date.is_not(None),
                                            FmeaRow.due_date <= limit, FmeaRow.owner_id.is_not(None))
                      .options(selectinload(FmeaRow.owner), selectinload(FmeaRow.fmea).selectinload(Fmea.created_by))).all()
    due = overdue = 0
    for r in rows:
        if r.reminded_on == now:
            continue
        f = r.fmea
        late = (now - r.due_date).days
        if late > 0:
            overdue += 1
            title = f"DFMEA 對策逾期 {late} 天：{f.number}"
            users = [r.owner, f.created_by]
        else:
            due += 1
            title = f"DFMEA 對策{'今天' if late == 0 else f'{-late} 天後'}到期：{f.number}"
            users = [r.owner]
        notify(db, users, title, f"{(r.failure_mode or r.item)[:60]}：{r.action[:120]}（期限 {r.due_date}，負責人 {r.owner.display_name}）",
               f"/fmeas/{f.id}")
        r.reminded_on = now
    db.flush()
    return {"fmea_due": due, "fmea_overdue": overdue}


# ---------------------------------------------------------------- 查詢


def search(db: Session, user: User, *, q: str = "", project_id: int | None = None, ap: str = "", needs_review: bool = False,
           mine: bool = False, status: str = "") -> list[Fmea]:
    stmt = select(Fmea).join(Document, Fmea.document_id == Document.id).options(*_options())
    if project_id:
        stmt = stmt.where(Document.project_id == project_id)
    if status:
        stmt = stmt.where(Fmea.status == status)
    if needs_review:
        stmt = stmt.where(Fmea.needs_review.is_(True))
    if mine:
        stmt = stmt.where(Fmea.created_by_id == user.id)
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Fmea.number.ilike(like), Fmea.title.ilike(like), Document.doc_number.ilike(like), Document.title.ilike(like)))
    rows = list(db.scalars(stmt.order_by(Fmea.id.desc())).all())
    if ap == "open_h":
        rows = [f for f in rows if counts(f)["open_h"]]
    elif ap in AP_LABEL:
        rows = [f for f in rows if any(r.ap == ap for r in f.rows)]
    return rows


def actions(db: Session, *, owner_id: int | None = None, status: str = "open", overdue: bool = False,
            project_id: int | None = None) -> list[dict]:
    stmt = (select(FmeaRow).join(Fmea, FmeaRow.fmea_id == Fmea.id).join(Document, Fmea.document_id == Document.id)
            .options(selectinload(FmeaRow.owner), selectinload(FmeaRow.document), selectinload(FmeaRow.lesson),
                     selectinload(FmeaRow.inspection), selectinload(FmeaRow.fmea).selectinload(Fmea.document).selectinload(Document.versions),
                     selectinload(FmeaRow.fmea).selectinload(Fmea.document).selectinload(Document.project)))
    if status == "all":
        stmt = stmt.where(FmeaRow.action_status != "")
    else:
        stmt = stmt.where(FmeaRow.action_status == (status or "open"))
    if owner_id:
        stmt = stmt.where(FmeaRow.owner_id == owner_id)
    if project_id:
        stmt = stmt.where(Document.project_id == project_id)
    now = today()
    out = []
    for r in db.scalars(stmt.order_by(FmeaRow.due_date.is_(None), FmeaRow.due_date, FmeaRow.id)):
        if overdue and not overdue_days(r, now):
            continue
        f = r.fmea
        out.append({**row_out(r), "fmea": {"id": f.id, "number": f.number, "title": f.title, "status": f.status},
                    "for_document": _doc_brief(f.document),
                    "project": {"id": f.document.project.id, "code": f.document.project.code} if f.document.project else None})
    return out


def for_document(db: Session, doc: Document, user: User) -> dict:
    rows = _related(db, [doc.id])
    items = [fmea_out(f, user, full=False) | {"role": "target" if f.document_id == doc.id else "linked"} for f in rows]
    return {"items": items, "open_h": sum(r["counts"]["open_h"] for r in items if r["role"] == "target"),
            "needs_review": sum(1 for r in items if r["needs_review"]), "applicable": doc.doc_type in TARGET_TYPES}


def for_impact(db: Session, doc: Document) -> list[dict]:
    return [{"id": f.id, "number": f.number, "title": f.title, "status": f.status, "needs_review": f.needs_review,
             "role": "target" if f.document_id == doc.id else "linked", "h": counts(f)["H"], "open_h": counts(f)["open_h"]}
            for f in _related(db, [doc.id])]


def stats(db: Session, project_id: int | None = None) -> dict:
    stmt = select(Fmea).options(*_options())
    if project_id:
        stmt = stmt.join(Document, Fmea.document_id == Document.id).where(Document.project_id == project_id)
    fmeas = list(db.scalars(stmt).all())
    before = {"H": 0, "M": 0, "L": 0}
    after = {"H": 0, "M": 0, "L": 0}
    act = {"total": 0, "open": 0, "done": 0, "cancelled": 0, "overdue": 0}
    projects: dict = {}
    causes: dict = {}
    now = today()
    for f in fmeas:
        p = f.document.project
        key = p.id if p else 0
        pr = projects.setdefault(key, {"project": {"id": p.id, "code": p.code, "name": p.name} if p else None, "fmeas": 0, "rows": 0,
                                       "H": 0, "open_h": 0, "actions_open": 0})
        pr["fmeas"] += 1
        for r in f.rows:
            pr["rows"] += 1
            if r.ap:
                before[r.ap] += 1
                fin = r.new_ap if r.action_status == "done" and r.new_ap else r.ap
                after[fin] += 1
            pr["H"] += r.ap == "H"
            pr["open_h"] += is_open_h(r)
            if r.action_status:
                act["total"] += 1
                act[r.action_status] += 1
                act["overdue"] += 1 if overdue_days(r, now) else 0
                pr["actions_open"] += r.action_status == "open"
            c = " ".join(r.cause.split())
            if c:
                causes[c] = causes.get(c, 0) + 1
    closed = act["done"] + act["cancelled"]
    return {
        "fmeas": len(fmeas),
        "before": before,
        "after": after,
        "actions": {**act, "completion_rate": round(closed / act["total"] * 100, 1) if act["total"] else 0.0},
        "projects": sorted(projects.values(), key=lambda x: (-x["open_h"], -x["H"], -x["fmeas"])),
        "causes": [{"cause": c, "count": n} for c, n in sorted(causes.items(), key=lambda x: (-x[1], x[0]))[:10]],
    }


# ---------------------------------------------------------------- 匯出


def _style(ws, widths):
    from openpyxl.styles import Alignment, Font, PatternFill

    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = w
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor=pdf_brand.XLSX_HEAD)
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "B2"


def _d(v: date | datetime | None) -> str:
    return v.isoformat()[:10] if v else ""


def export_fmea(f: Fmea) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "DFMEA"
    ws.append(["項目／功能", "失效模式", "失效影響", "S", "失效原因", "現行預防管制", "O", "現行偵測管制", "D", "AP", "RPN",
               "建議對策", "負責人", "期限", "對策狀態", "採取措施", "完成日", "新 S", "新 O", "新 D", "新 AP", "新 RPN"])
    red = PatternFill("solid", fgColor="F8CBAD")
    for r in f.rows:
        ws.append([r.item, r.failure_mode, r.effect, r.severity, r.cause, r.prevention, r.occurrence, r.detection_ctrl, r.detection,
                   r.ap, r.rpn, r.action, r.owner.display_name if r.owner else "", _d(r.due_date), ACTION_STATUS.get(r.action_status, ""),
                   r.action_taken, _d(r.completed_at), r.new_severity, r.new_occurrence, r.new_detection, r.new_ap, r.new_rpn])
        if r.ap == "H":
            ws.cell(row=ws.max_row, column=10).fill = red
    _style(ws, [20, 22, 22, 5, 24, 22, 5, 22, 5, 5, 6, 26, 10, 11, 9, 26, 11, 5, 5, 5, 6, 7])
    info = wb.create_sheet("摘要")
    c = counts(f)
    d = f.document
    for k, v in [("編號", f.number), ("標題", f.title), ("分析對象", f"{d.full_number} {d.title}"),
                 ("版本", f.version.label if f.version else ""), ("狀態", STATUS.get(f.status, f.status) + ("（需重新檢討）" if f.needs_review else "")),
                 ("範圍", f.scope), ("團隊", f.team), ("建立人", f.created_by.display_name),
                 ("確認人", f.confirmed_by.display_name if f.confirmed_by else ""), ("確認時間", _d(f.confirmed_at)),
                 ("AP 高／中／低", f"{c['H']}／{c['M']}／{c['L']}"), ("未結案 H 項目", c["open_h"])]:
        info.append([k, v])
    info.column_dimensions["A"].width = 14
    info.column_dimensions["B"].width = 60
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_actions(rows: list[dict]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "DFMEA 對策"
    ws.append(["DFMEA", "分析對象", "失效模式", "AP", "建議對策", "負責人", "期限", "逾期天數", "狀態", "採取措施", "新 AP"])
    for r in rows:
        ws.append([r["fmea"]["number"], f"{r['for_document']['full_number']} {r['for_document']['title']}", r["failure_mode"], r["ap"],
                   r["action"], r["owner"]["display_name"] if r["owner"] else "", r["due_date"] or "", r["overdue_days"] or None,
                   ACTION_STATUS.get(r["action_status"], ""), r["action_taken"], r["new_ap"]])
    _style(ws, [11, 28, 26, 5, 30, 10, 11, 8, 8, 28, 6])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def lesson_draft(db: Session, row_id: int) -> dict:
    """轉成設計經驗（P32）：帶入失效模式、影響、原因與對策。"""
    r = db.scalar(select(FmeaRow).where(FmeaRow.id == row_id)
                  .options(selectinload(FmeaRow.fmea).selectinload(Fmea.document).selectinload(Document.versions),
                           selectinload(FmeaRow.document).selectinload(Document.versions)))
    if not r:
        fail(404, "找不到 DFMEA 的這一列")
    f = r.fmea
    docs = [f.document] + ([r.document] if r.document and r.document_id != f.document_id else [])
    n = next((i + 1 for i, x in enumerate(f.rows) if x.id == r.id), r.sort)
    problem = f"失效模式：{r.failure_mode}" + (f"\n失效影響：{r.effect}" if r.effect else "")
    return {"title": f"{r.item.rstrip('：')}：{r.failure_mode}".strip("：")[:255], "problem": problem, "cause": r.cause,
            "recommendation": r.action_taken or r.action, "severity": "critical" if (r.severity or 0) >= 9 else "important",
            "tags": ["DFMEA"], "doc_types": [], "project_id": f.document.project_id, "document_ids": [d.id for d in docs],
            "documents": [{"id": d.id, "number": d.full_number, "title": d.title} for d in docs],
            "source_type": "fmea_row", "source_id": r.id, "source_label": f"{f.number} 第{n}列"}

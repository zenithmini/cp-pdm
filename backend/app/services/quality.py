"""品質異常與 8D 改善（P78）。

- 品質異常單：組裝／出廠檢驗／精度校正 NG、首件／進料檢驗不合格、現場回報、服務工單、試作問題一鍵開單，或手動建立
- 依嚴重度分級：輕微只做簡易處置（原因＋處置）即可結案；主要、嚴重走完整 8D（D1～D8），送核准後由品質核准群組結案
- 廠商責任時可選擇請廠商用免登入連結回覆 8D（原因、對策、附件），內部接受或退回；廠商不回時內部直接代填即可
- 損失成本（報廢、重工、工時、外部費用、運費）與向廠商求償；統計、重複發生、廠商品質；8D 報告 PDF 與 Excel
"""

from __future__ import annotations

import io
import uuid
from datetime import date, datetime, timedelta
from html import escape

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    AssemblyRecord,
    Document,
    FieldReport,
    FmeaRow,
    Group,
    Machine,
    PrototypeIssue,
    PurchasedPart,
    QualityIssue,
    QualityIssueAction,
    QualityIssueCost,
    QualityIssueFile,
    QualityIssueLog,
    Role,
    ServiceOrder,
    SystemSetting,
    User,
    Vendor,
    number_with_revision,
    utcnow,
)
from app.services import audit, pdf_brand, vendor_link
from app.services.line import notices as line_notices
from app.services.notify import notify, queue_email
from app.services.versioning import VersioningError

KEY = "quality_settings"
DEFAULTS = {"approver_group_id": None, "due_days": {"critical": 7, "major": 30, "minor": 14}, "link_days": 30}
SEVERITY = {"critical": "嚴重", "major": "主要", "minor": "輕微"}
CATEGORIES = {"dimension": "尺寸", "appearance": "外觀", "function": "功能", "accuracy": "精度", "assembly": "組裝", "material": "材料",
              "document": "文件", "other": "其他"}
RESP = {"unknown": "未判定", "internal": "內部", "vendor": "廠商", "customer": "客戶"}
SOURCES = {"manual": "手動", "assembly_record": "組裝紀錄", "inspection": "檢驗單", "field_report": "現場回報", "service_order": "服務工單",
           "prototype_issue": "試作問題", "gauge": "量具校正", "spc_alarm": "SPC 異常"}
STATUS = {"open": "D1-D2 問題描述", "containment": "D3 圍堵", "analysis": "D4 原因分析", "action": "D5-D6 對策",
          "verify": "D7 預防再發", "pending_approval": "D8 待核准", "closed": "已結案", "cancelled": "已作廢"}
FLOW = ["open", "containment", "analysis", "action", "verify", "pending_approval"]
OPEN = ("open", "containment", "analysis", "action", "verify", "pending_approval")
STAGES = {"containment": "D3 圍堵", "corrective": "D5-D6 對策", "preventive": "D7 預防"}
COSTS = {"scrap": "報廢", "rework": "重工", "labor": "工時", "outsourcing": "外部費用", "freight": "運費", "other": "其他"}
VENDOR = {"none": "未請廠商回覆", "requested": "等待廠商回覆", "replied": "廠商已回覆", "accepted": "已接受", "rejected": "已退回重填"}
MAX_FILE = 20 * 1024 * 1024
MAX_FILES = 40
REPEAT_DAYS = 90


def fail(status: int, message: str):
    raise VersioningError(status, message)


def today() -> date:
    from app.services import reports

    return reports.today()


def _aware(dt: datetime) -> datetime:
    return vendor_link.aware(dt)


def _local_date(dt: datetime) -> date:
    from app.services import reports

    return _aware(dt).astimezone(reports.tz()).date()


def _iso(v: datetime | None) -> str | None:
    return _aware(v).isoformat() if v else None


def _d(v: date | None) -> str | None:
    return v.isoformat() if v else None


def _name(u: User | None) -> str:
    return (u.display_name or u.username) if u else ""


def _is_editor(user: User) -> bool:
    return user.role in (Role.admin, Role.engineer)


def _check_editor(user: User) -> None:
    if not _is_editor(user):
        fail(403, "只有工程師與管理員可以處理品質異常")


def _date(v, label: str) -> date | None:
    if v in (None, ""):
        return None
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        fail(422, f"{label}日期格式不正確")


def _num(v, label: str, minimum: float = 0) -> float | None:
    if v in (None, ""):
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v < minimum or v > 1e12:
        fail(422, f"{label}不正確")
    return float(v)


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = {**DEFAULTS, **(dict(row.value) if row else {})}
    days = {**DEFAULTS["due_days"], **(v.get("due_days") if isinstance(v.get("due_days"), dict) else {})}
    return {
        "approver_group_id": v["approver_group_id"] if isinstance(v["approver_group_id"], int) else None,
        "due_days": {k: int(days[k]) if isinstance(days[k], int) and 1 <= days[k] <= 365 else DEFAULTS["due_days"][k] for k in SEVERITY},
        "link_days": int(v["link_days"]) if isinstance(v["link_days"], int) and 1 <= v["link_days"] <= 365 else 30,
    }


def save_config(db: Session, value: dict, user: User) -> dict:
    value = {**DEFAULTS, **(value or {})}
    gid = value.get("approver_group_id")
    if gid is not None and (not isinstance(gid, int) or not db.get(Group, gid)):
        fail(422, "找不到品質核准群組")
    days = value.get("due_days") or {}
    if not isinstance(days, dict) or any(not isinstance(days.get(k), int) or not 1 <= days[k] <= 365 for k in SEVERITY):
        fail(422, "各嚴重度的處理期限要在 1 到 365 天之間")
    if not isinstance(value.get("link_days"), int) or not 1 <= value["link_days"] <= 365:
        fail(422, "廠商連結有效天數要在 1 到 365 天之間")
    cfg = {"approver_group_id": gid, "due_days": {k: days[k] for k in SEVERITY}, "link_days": value["link_days"]}
    row = db.get(SystemSetting, KEY) or SystemSetting(key=KEY)
    row.value = cfg
    row.updated_by_id = user.id
    db.add(row)
    audit.log(db, user, "quality_settings", "system", None, **cfg)
    db.flush()
    return cfg


def settings_out(db: Session) -> dict:
    cfg = get_config(db)
    g = db.get(Group, cfg["approver_group_id"]) if cfg["approver_group_id"] else None
    return {**cfg, "approver_group_name": g.name if g else None}


def _approvers(db: Session, cfg: dict | None = None) -> list[User]:
    cfg = cfg or get_config(db)
    if cfg["approver_group_id"]:
        g = db.get(Group, cfg["approver_group_id"])
        if g:
            return [u for u in g.members if u.is_active]
    return list(db.scalars(select(User).where(User.role == Role.admin, User.is_active.is_(True))).all())


def can_approve(db: Session, user: User, cfg: dict | None = None) -> bool:
    cfg = cfg or get_config(db)
    if user.role == Role.admin:
        return True
    return bool(cfg["approver_group_id"]) and any(u.id == user.id for u in _approvers(db, cfg))


# ---------------------------------------------------------------- 載入與權限


def _opts():
    return (
        selectinload(QualityIssue.machine).selectinload(Machine.model_document),
        selectinload(QualityIssue.document),
        selectinload(QualityIssue.part),
        selectinload(QualityIssue.vendor),
        selectinload(QualityIssue.owner),
        selectinload(QualityIssue.costs),
        selectinload(QualityIssue.actions).selectinload(QualityIssueAction.owner),
    )


def load(db: Session, qid: int) -> QualityIssue:
    x = db.scalar(select(QualityIssue).where(QualityIssue.id == qid).options(
        *_opts(), selectinload(QualityIssue.files).selectinload(QualityIssueFile.by),
        selectinload(QualityIssue.logs).selectinload(QualityIssueLog.by), selectinload(QualityIssue.actions).selectinload(QualityIssueAction.done_by),
        selectinload(QualityIssue.created_by), selectinload(QualityIssue.closed_by), selectinload(QualityIssue.submitted_by),
        selectinload(QualityIssue.ecr), selectinload(QualityIssue.lesson), selectinload(QualityIssue.fmea_row).selectinload(FmeaRow.fmea)))
    if not x:
        fail(404, "找不到品質異常單")
    return x


def can_work(user: User, x: QualityIssue) -> bool:
    return _is_editor(user) or (x.owner_id is not None and x.owner_id == user.id)


def _check_work(user: User, x: QualityIssue) -> None:
    if not can_work(user, x):
        fail(403, "只有負責人或工程師以上可以處理這張品質異常單")


def _check_open(x: QualityIssue) -> None:
    if x.status not in OPEN:
        fail(409, "品質異常單已結案或作廢，不能修改")


def _log(db: Session, x: QualityIssue, user: User | None, kind: str, body: str, by_name: str = "") -> None:
    db.add(QualityIssueLog(issue_id=x.id, kind=kind, body=body[:4000], by_id=user.id if user else None, by_name=by_name[:100] or _name(user)))


def _link(x: QualityIssue) -> str:
    return f"/quality/{x.id}"


def _user(db: Session, uid, label: str = "負責人") -> User | None:
    if uid in (None, ""):
        return None
    u = db.get(User, uid) if isinstance(uid, int) and not isinstance(uid, bool) else None
    if not u or not u.is_active:
        fail(422, f"找不到{label}")
    return u


def _ref(db: Session, model, v, label: str):
    if v in (None, ""):
        return None
    o = db.get(model, v) if isinstance(v, int) and not isinstance(v, bool) else None
    if not o:
        fail(422, f"找不到{label}")
    return o


def is_full(x: QualityIssue) -> bool:
    """主要與嚴重走完整 8D。"""
    return x.severity != "minor"


# ---------------------------------------------------------------- 建立


def _apply(db: Session, x: QualityIssue, data: dict, user: User) -> None:
    if "title" in data:
        x.title = str(data["title"] or "").strip()[:255]
        if not x.title:
            fail(422, "請填寫標題")
    if "severity" in data:
        if data["severity"] not in SEVERITY:
            fail(422, "嚴重度要是輕微、主要或嚴重")
        x.severity = data["severity"]
    if "category" in data:
        if data["category"] not in CATEGORIES:
            fail(422, "類別不正確")
        x.category = data["category"]
    if "responsibility" in data:
        if data["responsibility"] not in RESP:
            fail(422, "責任歸屬不正確")
        x.responsibility = data["responsibility"]
    if "owner_id" in data:
        o = _user(db, data["owner_id"])
        x.owner_id = o.id if o else None
    if "team_ids" in data:
        ids = data["team_ids"] or []
        if not isinstance(ids, list):
            fail(422, "小組成員格式不正確")
        x.team_ids = [_user(db, i, "小組成員").id for i in ids][:20]
    if "due_on" in data:
        x.due_on = _date(data["due_on"], "期限")
        x.overdue_notified_on = None
    if "machine_id" in data:
        m = _ref(db, Machine, data["machine_id"], "機台")
        x.machine_id = m.id if m else None
    if "document_id" in data:
        d = _ref(db, Document, data["document_id"], "文件")
        x.document_id = d.id if d else None
    if "part_id" in data:
        p = _ref(db, PurchasedPart, data["part_id"], "外購件")
        x.part_id = p.id if p else None
    if "vendor_id" in data:
        v = _ref(db, Vendor, data["vendor_id"], "廠商")
        x.vendor_id = v.id if v else None
    if "lot_no" in data:
        x.lot_no = str(data["lot_no"] or "").strip()[:64]
    if "qty_affected" in data:
        x.qty_affected = _num(data["qty_affected"], "影響數量")
    for k in ("description", "containment", "root_cause", "escape_point", "corrective", "implemented_note", "preventive", "closing_note"):
        if k in data:
            setattr(x, k, str(data[k] or "").strip()[:8000])
    if "why_analysis" in data:
        w = data["why_analysis"] or []
        if not isinstance(w, list) or len(w) > 7:
            fail(422, "5 Why 最多 7 層")
        x.why_analysis = [str(s or "").strip()[:1000] for s in w if str(s or "").strip()]
    if "implemented_on" in data:
        x.implemented_on = _date(data["implemented_on"], "實施")


def _default_due(db: Session, severity: str, base: date | None = None) -> date:
    return (base or today()) + timedelta(days=get_config(db)["due_days"][severity])


def create(db: Session, user: User, data: dict, source: dict | None = None) -> QualityIssue:
    _check_editor(user)
    data = {"severity": "major", "category": "other", "responsibility": "unknown", **(data or {})}
    if not str(data.get("title") or "").strip():
        fail(422, "請填寫標題")
    x = QualityIssue(number="", title="", created_by_id=user.id, team_ids=[], why_analysis=[], vendor_reply={}, status="open")
    _apply(db, x, data, user)
    if source:
        x.source_type, x.source_id, x.source_label = source["type"], source["id"], source["label"][:255]
    if not x.description:
        fail(422, "請描述問題（D2）")
    if not x.due_on:
        x.due_on = _default_due(db, x.severity)
    if not x.owner_id:
        x.owner_id = user.id
    if x.responsibility == "vendor" and not x.vendor_id:
        fail(422, "責任歸屬為廠商時請指定廠商")
    from app.services.assembly import _next_number

    x.number = _next_number(db, QualityIssue, "QI")
    db.add(x)
    db.flush()
    for f in (source or {}).get("files", []):
        db.add(QualityIssueFile(issue_id=x.id, key=f["key"], name=f.get("name", "")[:255], ctype=f.get("ctype", "image/jpeg"),
                                size=f.get("size") or 0, by_id=user.id))
    _log(db, x, user, "create", f"建立（{SEVERITY[x.severity]}）" + (f"，來源：{SOURCES[x.source_type]} {x.source_label}" if source else ""))
    db.flush()
    audit.log(db, user, "quality_create", "quality_issue", x.id, number=x.number, severity=x.severity, source=x.source_type)
    owner = db.get(User, x.owner_id)
    if owner and owner.id != user.id:
        notify(db, [owner], f"品質異常指派給你：{x.number}", f"{SEVERITY[x.severity]}：{x.title}，期限 {_d(x.due_on)}", _link(x), exclude=user)
    line_notices.on_quality(db, x, user)
    return x


def _vendor_by_name(db: Session, name: str) -> Vendor | None:
    name = (name or "").strip()
    if not name:
        return None
    return db.scalar(select(Vendor).where(func.lower(Vendor.name) == name.lower())) or db.scalar(
        select(Vendor).where(func.lower(Vendor.code) == name.lower()))


def source_draft(db: Session, source_type: str, source_id: int) -> tuple[dict, dict]:
    """從來源帶入：回傳（欄位預設值, 來源資訊含照片）。"""
    if source_type == "assembly_record":
        from app.services import assembly

        r = db.scalar(select(AssemblyRecord).where(AssemblyRecord.id == source_id).options(*assembly._rec_options()))
        if not r:
            fail(404, "找不到組裝紀錄")
        em = assembly._entry_map(r)
        lines, files = [], []
        for s in assembly._steps(r):
            for c in s["checks"]:
                e = em.get((s["seq"], c["key"]))
                if not e:
                    continue
                if e.result == "fail":
                    val = f"，實測 {e.value:g} {c.get('unit') or ''}".rstrip() if e.value is not None else ""
                    spec = assembly.spec_text(c) if c["kind"] in assembly.NUMERIC else ""
                    lines.append(f"- 第 {s['seq']} 步 {s['title']}／{c['label']}：NG{val}{('，規格 ' + spec) if spec else ''}"
                                 + (f"（{e.note}）" if e.note else ""))
                if e.photo_key:
                    files.append({"key": e.photo_key, "name": f"{r.number}-{s['seq']}-{c['key']}.jpg", "ctype": "image/jpeg"})
        if not lines and not r.deviation_note:
            fail(422, "這份紀錄沒有 NG 項目或特採，不需要開品質異常單")
        label = assembly.REC_KINDS.get(r.kind, r.kind)
        desc = f"{label}紀錄 {r.number}（機台 {r.machine.serial}，{r.document.full_number} {r.document.title}）\n" + "\n".join(lines)
        if r.deviation_note:
            desc += f"\n特採說明：{r.deviation_note}"
        return ({"title": f"{label} NG：{r.machine.serial} {r.document.title}", "description": desc, "machine_id": r.machine_id,
                 "document_id": r.document_id, "category": "accuracy" if r.kind in ("final_test", "calibration") else "assembly",
                 "responsibility": "internal"},
                {"type": source_type, "id": r.id, "label": r.number, "files": files})
    if source_type == "inspection":
        from app.services import inspections

        x = inspections.load(db, source_id)
        if x.status != "completed" or x.result not in ("fail", "conditional"):
            fail(422, "只有判定為不合格或特採的檢驗單可以開品質異常單")
        d, v = x.document, x.version
        lines = inspections._ng_lines(x)
        vendor = _vendor_by_name(db, x.supplier)
        desc = (f"{inspections.KINDS[x.kind]} {x.number}（{inspections.RESULTS[x.result]}）\n"
                f"圖面：{number_with_revision(d, v.revision)} {d.title}\n廠商：{x.supplier or '—'}　批號：{x.lot_no or '—'}"
                f"　數量：{x.quantity or '—'}　抽樣：{x.sample_size}\n\nNG 項目：\n" + ("\n".join(f"- {s}" for s in lines) or "—")
                + (f"\n\n判定說明：{x.disposition}" if x.disposition else ""))
        return ({"title": f"{inspections.KINDS[x.kind]}{inspections.RESULTS[x.result]}：{d.full_number} {d.title}", "description": desc,
                 "document_id": d.id, "vendor_id": vendor.id if vendor else None, "lot_no": x.lot_no or "",
                 "qty_affected": float(x.quantity) if x.quantity else None, "category": "dimension",
                 "responsibility": "vendor" if vendor else "unknown", "severity": "major" if x.result == "fail" else "minor"},
                {"type": source_type, "id": x.id, "label": x.number, "files": []})
    if source_type == "field_report":
        r = db.scalar(select(FieldReport).where(FieldReport.id == source_id).options(selectinload(FieldReport.photos)))
        if not r:
            fail(404, "找不到現場回報")
        d = r.document
        files = [{"key": p.storage_key, "name": f"{r.number}-{p.id}.jpg", "ctype": p.content_type or "image/jpeg", "size": p.size}
                 for p in r.photos]
        return ({"title": f"現場回報 {r.number}：{d.full_number} {d.title}" if d else f"現場回報 {r.number}",
                 "description": r.description, "document_id": r.document_id, "machine_id": r.machine_id, "category": "other"},
                {"type": source_type, "id": r.id, "label": r.number or "", "files": files})
    if source_type == "service_order":
        o = db.scalar(select(ServiceOrder).where(ServiceOrder.id == source_id).options(selectinload(ServiceOrder.photos),
                                                                                         selectinload(ServiceOrder.machine)))
        if not o:
            fail(404, "找不到服務工單")
        desc = f"服務工單 {o.number}（機台 {o.machine.serial}）\n問題：{o.problem}" + (f"\n原因：{o.cause}" if o.cause else "") + (
            f"\n處理：{o.action}" if o.action else "")
        files = [{"key": p.key, "name": f"{o.number}-{p.id}.jpg", "ctype": "image/jpeg"} for p in o.photos]
        return ({"title": f"服務工單 {o.number}：{o.machine.serial}", "description": desc, "machine_id": o.machine_id, "category": "function",
                 "root_cause": o.cause},
                {"type": source_type, "id": o.id, "label": o.number, "files": files})
    if source_type == "prototype_issue":
        i = db.scalar(select(PrototypeIssue).where(PrototypeIssue.id == source_id).options(selectinload(PrototypeIssue.photos),
                                                                                           selectinload(PrototypeIssue.build)))
        if not i:
            fail(404, "找不到試作問題")
        files = [{"key": p.storage_key, "name": f"{i.number}-{p.id}.jpg", "ctype": p.content_type or "image/jpeg", "size": p.size}
                 for p in i.photos]
        return ({"title": f"試作問題 {i.number}：{i.title}", "description": i.description or i.title, "document_id": i.document_id,
                 "severity": {"A": "critical", "B": "major", "C": "minor"}.get(i.severity, "major"), "root_cause": i.root_cause or "",
                 "corrective": i.countermeasure or "", "category": "other", "responsibility": "internal"},
                {"type": source_type, "id": i.id, "label": i.number, "files": files})
    if source_type == "gauge":
        from app.services import gauges

        return gauges.quality_draft(db, source_id)
    if source_type == "spc_alarm":
        from app.services import spc

        return spc.quality_draft(db, source_id)
    fail(422, "來源只能是組裝紀錄、檢驗單、現場回報、服務工單、試作問題、量具校正或 SPC 異常")


def existing_for(db: Session, source_type: str, source_id: int) -> QualityIssue | None:
    # 量具可能多次校正不合格：已結案的不擋下一次
    done = ("cancelled", "closed") if source_type == "gauge" else ("cancelled",)
    return db.scalar(select(QualityIssue).where(QualityIssue.source_type == source_type, QualityIssue.source_id == source_id,
                                                QualityIssue.status.not_in(done)).order_by(QualityIssue.id.desc()).limit(1))


def create_from_source(db: Session, user: User, source_type: str, source_id: int, data: dict | None = None) -> QualityIssue:
    _check_editor(user)
    exist = existing_for(db, source_type, source_id)
    if exist:
        fail(409, f"這筆{SOURCES.get(source_type, '')}已經開過品質異常單 {exist.number}")
    fields, source = source_draft(db, source_type, source_id)
    x = create(db, user, {**{k: v for k, v in fields.items() if v not in (None, "")}, **(data or {})}, source)
    if source_type == "spc_alarm":
        from app.services import spc

        spc.link_issue(db, source_id, x.id)
    return x


def for_source(db: Session, source_type: str, source_id: int) -> dict | None:
    x = existing_for(db, source_type, source_id)
    return {"id": x.id, "number": x.number, "status": x.status, "status_label": STATUS[x.status]} if x else None


# ---------------------------------------------------------------- 修改與流程


def update(db: Session, user: User, x: QualityIssue, data: dict) -> QualityIssue:
    _check_work(user, x)
    _check_open(x)
    if x.status == "pending_approval":
        fail(409, "已送核准，要修改請先由核准人退回")
    data = dict(data or {})
    if any(k in data for k in ("severity", "owner_id", "responsibility", "vendor_id")) and not _is_editor(user):
        fail(403, "只有工程師以上可以改嚴重度、負責人或責任歸屬")
    old_sev, old_owner = x.severity, x.owner_id
    _apply(db, x, data, user)
    if x.responsibility == "vendor" and not x.vendor_id:
        fail(422, "責任歸屬為廠商時請指定廠商")
    if x.severity != old_sev:
        if "due_on" not in data:
            x.due_on = _default_due(db, x.severity, _local_date(x.created_at))
            x.overdue_notified_on = None
        _log(db, x, user, "severity", f"嚴重度 {SEVERITY[old_sev]} → {SEVERITY[x.severity]}"
             + ("，改走完整 8D" if old_sev == "minor" else "，改為簡易處置" if x.severity == "minor" else ""))
    db.flush()
    if x.owner_id != old_owner and x.owner_id:
        owner = db.get(User, x.owner_id)
        _log(db, x, user, "owner", f"負責人改為 {_name(owner)}")
        notify(db, [owner], f"品質異常指派給你：{x.number}", x.title, _link(x), exclude=user)
    audit.log(db, user, "quality_update", "quality_issue", x.id, number=x.number, fields=sorted(data.keys()))
    return x


def _need(cond, msg: str) -> None:
    if not cond:
        fail(422, msg)


def _stage_problems(x: QualityIssue, stage: str) -> list[str]:
    acts = [a for a in x.actions if a.stage == "corrective"]
    checks = {
        "open": [(x.description.strip(), "請描述問題（D2）"), (x.owner_id, "請指定負責人（D1）")],
        "containment": [(x.containment.strip(), "請填寫圍堵措施（D3）"),
                        (all(a.done_at for a in x.actions if a.stage == "containment"), "D3 圍堵行動還沒全部完成")],
        "analysis": [(x.root_cause.strip(), "請填寫根本原因（D4）")],
        "action": [(acts, "請至少加一項對策行動（D5）"), (all(a.done_at for a in acts), "D5 對策行動還沒全部完成"),
                   (x.implemented_note.strip(), "請填寫對策實施與效果確認（D6）")],
        "verify": [(x.preventive.strip(), "請填寫預防再發措施（D7）"),
                   (all(a.done_at for a in x.actions if a.stage == "preventive"), "D7 預防行動還沒全部完成")],
    }
    return [msg for ok, msg in checks.get(stage, []) if not ok]


def advance(db: Session, user: User, x: QualityIssue) -> QualityIssue:
    """完整 8D：推進到下一個 D 階段（verify 之後改用 submit 送核准）。"""
    _check_work(user, x)
    _check_open(x)
    if not is_full(x):
        fail(409, "輕微異常不分 D 階段，填好原因與處置後直接結案")
    if x.status in ("verify", "pending_approval"):
        fail(409, "請送核准結案")
    probs = _stage_problems(x, x.status)
    if probs:
        fail(422, "；".join(probs))
    nxt = FLOW[FLOW.index(x.status) + 1]
    _log(db, x, user, "status", f"{STATUS[x.status]} → {STATUS[nxt]}")
    x.status = nxt
    db.flush()
    audit.log(db, user, "quality_advance", "quality_issue", x.id, number=x.number, status=nxt)
    return x


def submit(db: Session, user: User, x: QualityIssue) -> QualityIssue:
    _check_work(user, x)
    _check_open(x)
    if not is_full(x):
        fail(409, "輕微異常直接結案，不需要核准")
    if x.status != "verify":
        fail(409, "要先完成 D1～D7 才能送核准")
    probs = _stage_problems(x, "verify")
    if probs:
        fail(422, "；".join(probs))
    x.status, x.submitted_by_id, x.submitted_at = "pending_approval", user.id, utcnow()
    _log(db, x, user, "submit", "送核准結案（D8）")
    db.flush()
    audit.log(db, user, "quality_submit", "quality_issue", x.id, number=x.number)
    notify(db, [u for u in _approvers(db) if u.id != user.id], f"品質異常待核准結案：{x.number}", x.title, _link(x), exclude=user)
    return x


def approve(db: Session, user: User, x: QualityIssue, note: str = "") -> QualityIssue:
    if x.status != "pending_approval":
        fail(409, "這張單還沒送核准")
    if not can_approve(db, user):
        fail(403, "只有品質核准群組成員（未設定時為管理員）可以核准結案")
    if x.submitted_by_id == user.id:
        fail(403, "不能核准自己送出的品質異常單")
    x.status, x.closed_by_id, x.closed_at = "closed", user.id, utcnow()
    if note.strip():
        x.closing_note = note.strip()[:8000]
    _log(db, x, user, "approve", "核准結案" + (f"：{note.strip()}" if note.strip() else ""))
    db.flush()
    audit.log(db, user, "quality_approve", "quality_issue", x.id, number=x.number)
    to = {u.id: u for u in (x.owner, db.get(User, x.submitted_by_id)) if u}
    notify(db, list(to.values()), f"品質異常已結案：{x.number}", x.title, _link(x), exclude=user)
    return x


def send_back(db: Session, user: User, x: QualityIssue, reason: str) -> QualityIssue:
    if x.status != "pending_approval":
        fail(409, "這張單還沒送核准")
    if not can_approve(db, user):
        fail(403, "只有品質核准群組成員（未設定時為管理員）可以退回")
    reason = (reason or "").strip()
    if not reason:
        fail(422, "請填寫退回原因")
    x.status = "verify"
    _log(db, x, user, "reject", f"核准退回：{reason}")
    db.flush()
    audit.log(db, user, "quality_send_back", "quality_issue", x.id, number=x.number, reason=reason[:200])
    to = {u.id: u for u in (x.owner, db.get(User, x.submitted_by_id) if x.submitted_by_id else None) if u}
    notify(db, list(to.values()), f"品質異常退回：{x.number}", reason, _link(x), exclude=user)
    return x


def close_minor(db: Session, user: User, x: QualityIssue) -> QualityIssue:
    _check_work(user, x)
    _check_open(x)
    if is_full(x):
        fail(409, "主要與嚴重異常要走完整 8D 並送核准")
    _need(x.root_cause.strip(), "請填寫原因")
    _need(x.corrective.strip() or x.containment.strip(), "請填寫處置或對策")
    x.status, x.closed_by_id, x.closed_at = "closed", user.id, utcnow()
    _log(db, x, user, "close", "簡易處置結案")
    db.flush()
    audit.log(db, user, "quality_close", "quality_issue", x.id, number=x.number)
    return x


def cancel(db: Session, user: User, x: QualityIssue, reason: str) -> QualityIssue:
    _check_editor(user)
    _check_open(x)
    reason = (reason or "").strip()
    if not reason:
        fail(422, "請填寫作廢原因")
    x.status, x.cancel_reason = "cancelled", reason[:2000]
    x.portal_token = None
    _log(db, x, user, "cancel", f"作廢：{reason}")
    db.flush()
    audit.log(db, user, "quality_cancel", "quality_issue", x.id, number=x.number, reason=reason[:200])
    return x


def reopen(db: Session, user: User, x: QualityIssue, reason: str) -> QualityIssue:
    if user.role != Role.admin:
        fail(403, "只有管理員可以重新開啟")
    if x.status != "closed":
        fail(409, "只有已結案的單可以重新開啟")
    reason = (reason or "").strip()
    if not reason:
        fail(422, "請填寫重新開啟原因")
    x.status = "verify" if is_full(x) else "open"
    x.closed_at = x.closed_by_id = None
    _log(db, x, user, "reopen", f"重新開啟：{reason}")
    db.flush()
    audit.log(db, user, "quality_reopen", "quality_issue", x.id, number=x.number, reason=reason[:200])
    return x


def comment(db: Session, user: User, x: QualityIssue, body: str) -> QualityIssue:
    body = (body or "").strip()
    if not body:
        fail(422, "請輸入內容")
    _log(db, x, user, "comment", body)
    db.flush()
    return x


# ---------------------------------------------------------------- 行動項目、成本、附件


def add_action(db: Session, user: User, x: QualityIssue, data: dict) -> QualityIssueAction:
    _check_work(user, x)
    _check_open(x)
    stage = data.get("stage") or "corrective"
    if stage not in STAGES:
        fail(422, "行動階段不正確")
    text = str(data.get("text") or "").strip()
    if not text:
        fail(422, "請填寫行動內容")
    owner = _user(db, data.get("owner_id"))
    a = QualityIssueAction(issue_id=x.id, stage=stage, text=text[:2000], owner_id=owner.id if owner else x.owner_id,
                           due_on=_date(data.get("due_on"), "期限"), evidence="")
    db.add(a)
    db.flush()
    if owner and owner.id != user.id:
        notify(db, [owner], f"品質異常行動指派給你：{x.number}", f"{STAGES[stage]}：{text[:200]}", _link(x), exclude=user)
    return a


def update_action(db: Session, user: User, x: QualityIssue, aid: int, data: dict) -> QualityIssueAction:
    _check_open(x)
    a = next((a for a in x.actions if a.id == aid), None)
    if not a:
        fail(404, "找不到行動項目")
    if not (can_work(user, x) or (a.owner_id and a.owner_id == user.id)):
        fail(403, "只有行動負責人、異常單負責人或工程師以上可以更新")
    if "text" in data:
        a.text = str(data["text"] or "").strip()[:2000] or a.text
    if "evidence" in data:
        a.evidence = str(data["evidence"] or "").strip()[:4000]
    if "due_on" in data:
        a.due_on = _date(data["due_on"], "期限")
        a.overdue_notified_on = None
    if "owner_id" in data:
        o = _user(db, data["owner_id"])
        a.owner_id = o.id if o else None
    if "done" in data:
        if data["done"] and not a.done_at:
            a.done_at, a.done_by_id = utcnow(), user.id
        elif not data["done"]:
            a.done_at = a.done_by_id = None
    db.flush()
    return a


def delete_action(db: Session, user: User, x: QualityIssue, aid: int) -> None:
    _check_work(user, x)
    _check_open(x)
    a = next((a for a in x.actions if a.id == aid), None)
    if not a:
        fail(404, "找不到行動項目")
    db.delete(a)
    db.flush()


def _check_cost(user: User, x: QualityIssue) -> None:
    _check_work(user, x)
    if x.status == "cancelled":
        fail(409, "品質異常單已作廢")


def add_cost(db: Session, user: User, x: QualityIssue, data: dict) -> QualityIssueCost:
    _check_cost(user, x)
    kind = data.get("kind") or "other"
    if kind not in COSTS:
        fail(422, "成本類別不正確")
    amount = _num(data.get("amount"), "金額")
    if amount is None:
        fail(422, "請填寫金額")
    c = QualityIssueCost(issue_id=x.id, kind=kind, qty=_num(data.get("qty"), "數量"), amount=amount,
                         note=str(data.get("note") or "").strip()[:1000], recoverable=bool(data.get("recoverable")),
                         recovered_amount=_num(data.get("recovered_amount"), "已求償金額") or 0, by_id=user.id)
    if c.recovered_amount and not c.recoverable:
        fail(422, "要先勾選可求償才能填已求償金額")
    db.add(c)
    db.flush()
    audit.log(db, user, "quality_cost", "quality_issue", x.id, number=x.number, kind=kind, amount=amount)
    return c


def update_cost(db: Session, user: User, x: QualityIssue, cid: int, data: dict) -> QualityIssueCost:
    _check_cost(user, x)
    c = next((c for c in x.costs if c.id == cid), None)
    if not c:
        fail(404, "找不到成本明細")
    if "recoverable" in data:
        c.recoverable = bool(data["recoverable"])
    if "recovered_amount" in data:
        c.recovered_amount = _num(data["recovered_amount"], "已求償金額") or 0
    if "amount" in data:
        c.amount = _num(data["amount"], "金額") or 0
    if "note" in data:
        c.note = str(data["note"] or "").strip()[:1000]
    if c.recovered_amount and not c.recoverable:
        fail(422, "要先勾選可求償才能填已求償金額")
    db.flush()
    audit.log(db, user, "quality_cost", "quality_issue", x.id, number=x.number, cost=c.id, recovered=c.recovered_amount)
    return c


def delete_cost(db: Session, user: User, x: QualityIssue, cid: int) -> None:
    _check_cost(user, x)
    c = next((c for c in x.costs if c.id == cid), None)
    if not c:
        fail(404, "找不到成本明細")
    db.delete(c)
    db.flush()


def _store(x: QualityIssue, data: bytes, filename: str, ctype: str) -> tuple[str, str, str, int]:
    from app.services.field_reports import process_photo
    from app.storage import get_storage

    if not data:
        fail(422, "檔案是空的")
    if len(data) > MAX_FILE:
        fail(413, "檔案不能超過 20 MB")
    name = (filename or "file").replace("/", "_").replace("\\", "_")[-200:]
    if (ctype or "").startswith("image/") and not name.lower().endswith((".svg",)):
        data, _, _ = process_photo(data)
        ctype, name = "image/jpeg", name.rsplit(".", 1)[0] + ".jpg"
    ext = name.rsplit(".", 1)[-1][:10] if "." in name else "bin"
    key = f"quality/{x.id}/{uuid.uuid4().hex[:16]}.{ext}"
    get_storage().put_bytes(key, data, ctype or "application/octet-stream")
    return key, name, ctype or "application/octet-stream", len(data)


def add_file(db: Session, user: User | None, x: QualityIssue, data: bytes, filename: str, ctype: str, from_vendor: bool = False) -> QualityIssueFile:
    if user is not None:
        _check_work(user, x)
    if x.status == "cancelled":
        fail(409, "品質異常單已作廢")
    if len(x.files) >= MAX_FILES:
        fail(409, f"每張單最多 {MAX_FILES} 個附件")
    key, name, ctype, size = _store(x, data, filename, ctype)
    f = QualityIssueFile(issue_id=x.id, key=key, name=name, ctype=ctype, size=size, from_vendor=from_vendor, by_id=user.id if user else None)
    db.add(f)
    db.flush()
    return f


def delete_file(db: Session, user: User, x: QualityIssue, fid: int) -> None:
    _check_work(user, x)
    f = next((f for f in x.files if f.id == fid), None)
    if not f:
        fail(404, "找不到附件")
    db.delete(f)
    db.flush()


def get_file(db: Session, fid: int) -> QualityIssueFile:
    f = db.get(QualityIssueFile, fid)
    if not f:
        fail(404, "找不到附件")
    return f


# ---------------------------------------------------------------- 串接


def to_ecr(db: Session, user: User, x: QualityIssue):
    from app.services import changes

    _check_editor(user)
    if x.status == "cancelled":
        fail(409, "品質異常單已作廢")
    if x.ecr_id:
        fail(409, f"已經轉成 {x.ecr.number if x.ecr else 'ECR'}")
    reason = (f"品質異常 {x.number}（{SEVERITY[x.severity]}、{CATEGORIES[x.category]}）\n\n問題：\n{x.description}"
              + (f"\n\n根本原因：\n{x.root_cause}" if x.root_cause else "") + (f"\n\n對策：\n{x.corrective}" if x.corrective else ""))
    ecr = changes.create_ecr(db, user, title=f"品質異常 {x.number}：{x.title}"[:255], reason=reason,
                             priority="high" if x.severity == "critical" else "normal",
                             project_id=x.document.project_id if x.document else None, document_ids=[x.document_id] if x.document_id else [])
    x.ecr_id = ecr.id
    _log(db, x, user, "ecr", f"轉成 {ecr.number}")
    db.flush()
    audit.log(db, user, "quality_ecr", "quality_issue", x.id, number=x.number, ecr=ecr.number)
    return ecr


def link_fmea(db: Session, user: User, x: QualityIssue, row_id: int | None) -> QualityIssue:
    _check_editor(user)
    row = _ref(db, FmeaRow, row_id, "DFMEA 項目")
    x.fmea_row_id = row.id if row else None
    _log(db, x, user, "fmea", f"關聯 DFMEA {row.fmea.number} {row.failure_mode}" if row else "取消 DFMEA 關聯")
    db.flush()
    return x


def lesson_draft(db: Session, qid: int) -> dict:
    x = load(db, qid)
    d = x.document
    docs = [d] if d else []
    return {"title": x.title, "problem": x.description, "cause": x.root_cause,
            "recommendation": "\n".join(s for s in (x.corrective, x.preventive) if s), "severity": "critical" if x.severity == "critical"
            else "important", "tags": ["品質異常", CATEGORIES[x.category]], "doc_types": [d.doc_type.value] if d else [],
            "project_id": d.project_id if d else None, "document_ids": [d.id for d in docs],
            "documents": [{"id": d.id, "number": d.full_number, "title": d.title} for d in docs],
            "source_type": "quality_issue", "source_id": x.id, "source_label": x.number}


def fmea_candidates(db: Session, x: QualityIssue) -> list[dict]:
    if not x.document_id:
        return []
    from app.models import Fmea

    rows = db.scalars(select(FmeaRow).join(Fmea).where((Fmea.document_id == x.document_id) | (FmeaRow.document_id == x.document_id))
                      .options(selectinload(FmeaRow.fmea)).order_by(FmeaRow.fmea_id, FmeaRow.sort)).all()
    return [{"id": r.id, "fmea": r.fmea.number, "failure_mode": r.failure_mode, "cause": r.cause, "ap": r.ap} for r in rows]


# ---------------------------------------------------------------- 廠商 8D（選填）


def request_vendor(db: Session, user: User, x: QualityIssue, days: int | None = None) -> QualityIssue:
    _check_work(user, x)
    _check_open(x)
    if x.responsibility != "vendor" or not x.vendor_id:
        fail(409, "責任歸屬為廠商並指定廠商後，才能請廠商回覆")
    days = days or get_config(db)["link_days"]
    if not isinstance(days, int) or not 1 <= days <= 365:
        fail(422, "有效天數要在 1 到 365 天之間")
    x.portal_token = vendor_link.new_token(db, QualityIssue)
    x.portal_expires_at = utcnow() + timedelta(days=days)
    if x.vendor_status in ("none", "accepted"):
        x.vendor_status = "requested"
    x.vendor_requested_at = utcnow()
    _log(db, x, user, "vendor", f"請廠商 {x.vendor.name} 回覆 8D（連結 {days} 天有效）")
    db.flush()
    sent = False
    if x.vendor.email:
        sent = queue_email(db, x.vendor.email, f"品質異常 {x.number} 請回覆 8D 改善報告",
                           f"{x.vendor.name} 您好：\n\n本公司品質異常 {x.number}「{x.title}」判定與貴公司相關，"
                           f"請於 {_local_date(x.portal_expires_at).isoformat()} 前透過以下連結回覆原因分析與改善對策：\n\n{url_for(x)}\n\n謝謝。")
    audit.log(db, user, "quality_vendor_request", "quality_issue", x.id, number=x.number, vendor=x.vendor.name, emailed=sent)
    return x


def revoke_vendor(db: Session, user: User, x: QualityIssue) -> QualityIssue:
    _check_work(user, x)
    x.portal_token = None
    if x.vendor_status == "requested":
        x.vendor_status = "none"
    _log(db, x, user, "vendor", "停用廠商連結")
    db.flush()
    return x


def url_for(x: QualityIssue) -> str | None:
    return f"{vendor_link.base_url()}/qi/{x.portal_token}" if x.portal_token else None


def link_state(x: QualityIssue) -> str:
    return vendor_link.link_state(x)


def accept_vendor(db: Session, user: User, x: QualityIssue) -> QualityIssue:
    _check_work(user, x)
    _check_open(x)
    if x.vendor_status != "replied":
        fail(409, "廠商還沒有回覆")
    r = x.vendor_reply or {}
    for k in ("root_cause", "escape_point", "corrective", "implemented_note", "preventive"):
        if str(r.get(k) or "").strip():
            setattr(x, k, str(r[k]).strip()[:8000])
    x.vendor_status = "accepted"
    x.portal_token = None
    _log(db, x, user, "vendor", "接受廠商回覆，內容寫入 D4～D7")
    db.flush()
    audit.log(db, user, "quality_vendor_accept", "quality_issue", x.id, number=x.number)
    return x


def reject_vendor(db: Session, user: User, x: QualityIssue, reason: str) -> QualityIssue:
    _check_work(user, x)
    _check_open(x)
    if x.vendor_status != "replied":
        fail(409, "廠商還沒有回覆")
    reason = (reason or "").strip()
    if not reason:
        fail(422, "請填寫退回原因")
    x.vendor_status = "rejected"
    x.vendor_reply = {**(x.vendor_reply or {}), "reject_reason": reason[:2000]}
    if not x.portal_token or link_state(x) != "active":
        x.portal_token = vendor_link.new_token(db, QualityIssue)
        x.portal_expires_at = utcnow() + timedelta(days=get_config(db)["link_days"])
    _log(db, x, user, "vendor", f"退回廠商重填：{reason}")
    db.flush()
    if x.vendor and x.vendor.email:
        queue_email(db, x.vendor.email, f"品質異常 {x.number} 8D 回覆請補充",
                    f"{x.vendor.name} 您好：\n\n您回覆的 8D 需要補充：{reason}\n\n請透過以下連結重新填寫：\n{url_for(x)}\n")
    audit.log(db, user, "quality_vendor_reject", "quality_issue", x.id, number=x.number, reason=reason[:200])
    return x


def resolve(db: Session, token: str) -> QualityIssue:
    x = db.scalar(select(QualityIssue).where(QualityIssue.portal_token == token).options(
        selectinload(QualityIssue.files), selectinload(QualityIssue.document), selectinload(QualityIssue.vendor)))
    if not x or x.status == "cancelled":
        fail(404, "連結無效或已停用")
    if link_state(x) == "expired":
        fail(410, "連結已過期，請洽本公司品保重新提供")
    return x


def public_out(db: Session, x: QualityIssue) -> dict:
    from app.services import transmittals

    d = x.document
    r = x.vendor_reply or {}
    return {
        "company": transmittals._company(db), "number": x.number, "title": x.title, "severity_label": SEVERITY[x.severity],
        "category_label": CATEGORIES[x.category], "description": x.description, "containment": x.containment,
        "document": f"{d.full_number} {d.title}" if d else "", "part": f"{x.part.part_number} {x.part.name}" if x.part else "",
        "lot_no": x.lot_no, "qty_affected": x.qty_affected, "vendor": x.vendor.name if x.vendor else "",
        "expires_on": _local_date(x.portal_expires_at).isoformat() if x.portal_expires_at else None,
        "files": [{"id": f.id, "name": f.name, "image": f.ctype.startswith("image/"), "from_vendor": f.from_vendor} for f in x.files],
        "status": x.vendor_status, "can_reply": x.vendor_status in ("requested", "rejected") and x.status in OPEN,
        "reply": {k: r.get(k, "") for k in ("root_cause", "escape_point", "corrective", "implemented_note", "preventive", "contact")},
        "reject_reason": r.get("reject_reason", "") if x.vendor_status == "rejected" else "",
        "replied_at": _iso(x.vendor_reply_at),
    }


def public_submit(db: Session, x: QualityIssue, data: dict, ip: str) -> QualityIssue:
    if x.vendor_status not in ("requested", "rejected") or x.status not in OPEN:
        fail(409, "這張單目前不接受回覆")
    reply = {k: str(data.get(k) or "").strip()[:8000] for k in ("root_cause", "escape_point", "corrective", "implemented_note", "preventive")}
    contact = str(data.get("contact") or "").strip()[:100]
    if not reply["root_cause"] or not reply["corrective"]:
        fail(422, "請填寫原因分析與改善對策")
    if not contact:
        fail(422, "請填寫填寫人姓名")
    x.vendor_reply = {**reply, "contact": contact}
    x.vendor_reply_at, x.vendor_status = utcnow(), "replied"
    _log(db, x, None, "vendor", f"廠商回覆 8D（{contact}，{ip}）", by_name=f"{x.vendor.name if x.vendor else '廠商'} {contact}")
    db.flush()
    audit.log(db, None, "quality_vendor_reply", "quality_issue", x.id, number=x.number, ip=ip, contact=contact)
    to = {u.id: u for u in (x.owner, db.get(User, x.created_by_id)) if u}
    notify(db, list(to.values()), f"廠商已回覆 8D：{x.number}", f"{x.vendor.name if x.vendor else ''} {contact}", _link(x))
    return x


def public_file(x: QualityIssue, fid: int) -> QualityIssueFile:
    f = next((f for f in x.files if f.id == fid), None)
    if not f:
        fail(404, "找不到附件")
    return f


# ---------------------------------------------------------------- 輸出


def cost_totals(costs: list[QualityIssueCost]) -> dict:
    out = {k: 0.0 for k in COSTS}
    for c in costs:
        out[c.kind] = out.get(c.kind, 0) + (c.amount or 0)
    return {"by_kind": out, "total": sum(c.amount or 0 for c in costs), "recoverable": sum(c.amount or 0 for c in costs if c.recoverable),
            "recovered": sum(c.recovered_amount or 0 for c in costs)}


def _overdue(x: QualityIssue, on: date) -> bool:
    return bool(x.status in OPEN and x.due_on and x.due_on < on)


def brief(x: QualityIssue, on: date | None = None) -> dict:
    on = on or today()
    t = cost_totals(x.costs)
    m = x.machine
    return {
        "id": x.id, "number": x.number, "title": x.title, "severity": x.severity, "severity_label": SEVERITY[x.severity],
        "category": x.category, "category_label": CATEGORIES.get(x.category, x.category), "status": x.status,
        "status_label": STATUS.get(x.status, x.status), "full": is_full(x),
        "source": {"type": x.source_type, "label": SOURCES.get(x.source_type, ""), "id": x.source_id, "number": x.source_label},
        "machine": {"id": m.id, "serial": m.serial, "model": m.model_document.full_number} if m else None,
        "document": {"id": x.document.id, "full_number": x.document.full_number, "title": x.document.title} if x.document else None,
        "vendor": {"id": x.vendor.id, "name": x.vendor.name} if x.vendor else None,
        "responsibility": x.responsibility, "responsibility_label": RESP[x.responsibility],
        "owner": {"id": x.owner.id, "name": _name(x.owner)} if x.owner else None, "due_on": _d(x.due_on), "overdue": _overdue(x, on),
        "cost": t["total"], "vendor_status": x.vendor_status, "vendor_status_label": VENDOR[x.vendor_status],
        "created_at": _iso(x.created_at), "closed_at": _iso(x.closed_at),
        "actions_open": sum(1 for a in x.actions if not a.done_at),
    }


def _source_link(x: QualityIssue) -> str | None:
    if not x.source_id:
        return None
    return {"assembly_record": f"/assembly/records/{x.source_id}", "inspection": f"/inspections/{x.source_id}",
            "field_report": f"/field-reports/{x.source_id}", "service_order": f"/service/{x.source_id}",
            "gauge": f"/gauges/{x.source_id}"}.get(x.source_type) or _spc_link(x)


def _spc_link(x: QualityIssue) -> str | None:
    if x.source_type != "spc_alarm":
        return None
    from sqlalchemy.orm import object_session

    from app.models import SpcAlarm

    a = object_session(x).get(SpcAlarm, x.source_id) if object_session(x) else None
    return f"/spc/{a.characteristic_id}" if a else None


def detail(db: Session, x: QualityIssue, user: User) -> dict:
    on = today()
    cfg = get_config(db)
    users = {u.id: u for u in db.scalars(select(User).where(User.id.in_(x.team_ids or []))).all()} if x.team_ids else {}
    full = is_full(x)
    return {
        **brief(x, on),
        "source_link": _source_link(x), "lot_no": x.lot_no, "qty_affected": x.qty_affected,
        "part": {"id": x.part.id, "part_number": x.part.part_number, "name": x.part.name} if x.part else None,
        "team": [{"id": i, "name": _name(users.get(i))} for i in x.team_ids or [] if i in users],
        "description": x.description, "containment": x.containment, "root_cause": x.root_cause, "why_analysis": x.why_analysis or [],
        "escape_point": x.escape_point, "corrective": x.corrective, "implemented_note": x.implemented_note,
        "implemented_on": _d(x.implemented_on), "preventive": x.preventive, "closing_note": x.closing_note,
        "submitted_by": _name(x.submitted_by), "submitted_at": _iso(x.submitted_at), "closed_by": _name(x.closed_by),
        "cancel_reason": x.cancel_reason, "created_by": _name(x.created_by),
        "actions": [{"id": a.id, "stage": a.stage, "stage_label": STAGES[a.stage], "text": a.text, "evidence": a.evidence,
                     "owner": {"id": a.owner.id, "name": _name(a.owner)} if a.owner else None, "due_on": _d(a.due_on),
                     "done_at": _iso(a.done_at), "done_by": _name(a.done_by), "overdue": bool(not a.done_at and a.due_on and a.due_on < on),
                     "can_edit": x.status in OPEN and (can_work(user, x) or a.owner_id == user.id)} for a in x.actions],
        "costs": [{"id": c.id, "kind": c.kind, "kind_label": COSTS[c.kind], "qty": c.qty, "amount": c.amount, "note": c.note,
                   "recoverable": c.recoverable, "recovered_amount": c.recovered_amount} for c in x.costs],
        "cost_totals": cost_totals(x.costs),
        "files": [{"id": f.id, "name": f.name, "url": f"/api/quality/files/{f.id}", "image": f.ctype.startswith("image/"),
                   "size": f.size, "from_vendor": f.from_vendor, "by": _name(f.by) or ("廠商" if f.from_vendor else ""), "at": _iso(f.at)}
                  for f in x.files],
        "logs": [{"id": lg.id, "kind": lg.kind, "body": lg.body, "by": lg.by_name or _name(lg.by), "at": _iso(lg.at)} for lg in x.logs],
        "ecr": {"id": x.ecr.id, "number": x.ecr.number} if x.ecr else None,
        "lesson": {"id": x.lesson.id, "number": x.lesson.number} if x.lesson else None,
        "fmea_row": {"id": x.fmea_row.id, "fmea_id": x.fmea_row.fmea_id, "fmea": x.fmea_row.fmea.number,
                     "failure_mode": x.fmea_row.failure_mode} if x.fmea_row else None,
        "vendor_link": {"state": link_state(x), "url": url_for(x), "expires_on": _local_date(x.portal_expires_at).isoformat()
                        if x.portal_expires_at else None, "requested_at": _iso(x.vendor_requested_at),
                        "email": x.vendor.email if x.vendor else ""},
        "vendor_reply": x.vendor_reply or {}, "vendor_reply_at": _iso(x.vendor_reply_at),
        "next_problems": _stage_problems(x, x.status) if full and x.status in FLOW[:-1] else [],
        "can_work": x.status in OPEN and can_work(user, x), "can_edit": _is_editor(user),
        "can_approve": x.status == "pending_approval" and can_approve(db, user, cfg) and x.submitted_by_id != user.id,
        "can_reopen": x.status == "closed" and user.role == Role.admin,
        "can_cost": x.status != "cancelled" and can_work(user, x),
    }


def search(db: Session, *, status: str | None = None, severity: str | None = None, category: str | None = None,
           responsibility: str | None = None, vendor_id: int | None = None, owner_id: int | None = None, overdue: bool = False,
           q: str = "", machine_id: int | None = None, document_id: int | None = None, source_type: str | None = None,
           limit: int = 500) -> list[dict]:
    stmt = select(QualityIssue).options(*_opts()).order_by(QualityIssue.id.desc())
    if status == "open":
        stmt = stmt.where(QualityIssue.status.in_(OPEN))
    elif status:
        stmt = stmt.where(QualityIssue.status == status)
    for col, v in ((QualityIssue.severity, severity), (QualityIssue.category, category), (QualityIssue.responsibility, responsibility),
                   (QualityIssue.vendor_id, vendor_id), (QualityIssue.owner_id, owner_id), (QualityIssue.machine_id, machine_id),
                   (QualityIssue.document_id, document_id), (QualityIssue.source_type, source_type)):
        if v:
            stmt = stmt.where(col == v)
    on = today()
    if overdue:
        stmt = stmt.where(QualityIssue.status.in_(OPEN), QualityIssue.due_on < on)
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(QualityIssue.number.ilike(like) | QualityIssue.title.ilike(like) | QualityIssue.description.ilike(like)
                          | QualityIssue.lot_no.ilike(like) | QualityIssue.source_label.ilike(like))
    return [brief(x, on) for x in db.scalars(stmt.limit(limit)).all()]


# ---------------------------------------------------------------- 統計


def _period(rows: list[QualityIssue], since: date | None, until: date | None) -> list[QualityIssue]:
    return [x for x in rows if (not since or _local_date(x.created_at) >= since) and (not until or _local_date(x.created_at) <= until)]


def repeats(rows: list[QualityIssue]) -> list[dict]:
    """同一文件或同一廠商、同類別，90 天內發生 2 次以上。"""
    groups: dict[tuple, list[QualityIssue]] = {}
    for x in rows:
        if x.document_id:
            groups.setdefault(("document", x.document_id, x.category), []).append(x)
        if x.vendor_id:
            groups.setdefault(("vendor", x.vendor_id, x.category), []).append(x)
    out = []
    for (kind, oid, cat), xs in groups.items():
        xs.sort(key=lambda x: x.created_at)
        hit = set()
        for a, b in zip(xs, xs[1:]):
            if (_aware(b.created_at) - _aware(a.created_at)).days <= REPEAT_DAYS:
                hit |= {a.id, b.id}
        if hit:
            sample = xs[0]
            label = (f"{sample.document.full_number} {sample.document.title}" if kind == "document" else sample.vendor.name)
            out.append({"kind": kind, "kind_label": "文件" if kind == "document" else "廠商", "id": oid, "label": label,
                        "category": cat, "category_label": CATEGORIES[cat], "count": len(hit),
                        "numbers": [x.number for x in xs if x.id in hit]})
    out.sort(key=lambda r: -r["count"])
    return out


def stats(db: Session, since: date | None = None, until: date | None = None) -> dict:
    all_rows = db.scalars(select(QualityIssue).where(QualityIssue.status != "cancelled").options(*_opts())).all()
    rows = _period(all_rows, since, until)
    on = today()

    def group(keyf, labelf):
        g: dict = {}
        for x in rows:
            k = keyf(x)
            if k is None:
                continue
            e = g.setdefault(k, {"key": k, "label": labelf(x), "count": 0, "open": 0, "cost": 0.0})
            e["count"] += 1
            e["open"] += x.status in OPEN
            e["cost"] += cost_totals(x.costs)["total"]
        return sorted(g.values(), key=lambda e: (-e["count"], -e["cost"]))

    closed = [x for x in rows if x.status == "closed" and x.closed_at]
    days = [(_aware(x.closed_at) - _aware(x.created_at)).total_seconds() / 86400 for x in closed]
    totals = cost_totals([c for x in rows for c in x.costs])
    return {
        "since": _d(since), "until": _d(until), "total": len(rows), "open": sum(x.status in OPEN for x in rows),
        "closed": len(closed), "overdue": sum(_overdue(x, on) for x in rows),
        "avg_close_days": round(sum(days) / len(days), 1) if days else None, "cost": totals,
        "by_severity": group(lambda x: x.severity, lambda x: SEVERITY[x.severity]),
        "by_category": group(lambda x: x.category, lambda x: CATEGORIES[x.category]),
        "by_responsibility": group(lambda x: x.responsibility, lambda x: RESP[x.responsibility]),
        "by_source": group(lambda x: x.source_type, lambda x: SOURCES[x.source_type]),
        "by_vendor": group(lambda x: x.vendor_id, lambda x: x.vendor.name),
        "by_model": group(lambda x: x.machine.model_document_id if x.machine else None,
                          lambda x: f"{x.machine.model_document.full_number} {x.machine.model_document.title}"),
        "by_document": group(lambda x: x.document_id, lambda x: f"{x.document.full_number} {x.document.title}")[:20],
        "repeats": repeats(all_rows),
    }


def vendor_stats(db: Session, since: date | None = None, until: date | None = None) -> list[dict]:
    rows = _period(db.scalars(select(QualityIssue).where(QualityIssue.status != "cancelled", QualityIssue.vendor_id.is_not(None))
                              .options(*_opts())).all(), since, until)
    rep = {r["id"]: r["count"] for r in repeats(rows) if r["kind"] == "vendor"}
    g: dict[int, dict] = {}
    for x in rows:
        e = g.setdefault(x.vendor_id, {"vendor": {"id": x.vendor.id, "name": x.vendor.name, "code": x.vendor.code}, "count": 0, "open": 0,
                                       "vendor_responsible": 0, "requested": 0, "replied": 0, "reply_days": [], "cost": 0.0,
                                       "recoverable": 0.0, "recovered": 0.0})
        e["count"] += 1
        e["open"] += x.status in OPEN
        e["vendor_responsible"] += x.responsibility == "vendor"
        if x.vendor_requested_at:
            e["requested"] += 1
            if x.vendor_reply_at:
                e["replied"] += 1
                e["reply_days"].append((_aware(x.vendor_reply_at) - _aware(x.vendor_requested_at)).total_seconds() / 86400)
        t = cost_totals(x.costs)
        e["cost"] += t["total"]
        e["recoverable"] += t["recoverable"]
        e["recovered"] += t["recovered"]
    # P80：進料檢驗管制項目的 Cpk 併入廠商品質（不分期間，看目前的製程能力）
    from app.services import spc

    cap = {}
    for v in spc.vendor_capability(db):
        if v["vendor"]:
            e = cap.setdefault(v["vendor"]["id"], {"vendor": v["vendor"], "cpk_items": 0, "cpk_low": 0, "cpk_worst": None})
            e["cpk_items"] += v["cpk_items"]
            e["cpk_low"] += v["cpk_low"]
            if v["worst_cpk"] is not None:
                e["cpk_worst"] = v["worst_cpk"] if e["cpk_worst"] is None else min(e["cpk_worst"], v["worst_cpk"])
    for vid, cv in cap.items():
        if vid not in g and cv["cpk_items"]:
            g[vid] = {"vendor": cv["vendor"], "count": 0, "open": 0, "vendor_responsible": 0, "requested": 0, "replied": 0,
                      "reply_days": [], "cost": 0.0, "recoverable": 0.0, "recovered": 0.0}
    out = []
    for vid, e in g.items():
        d = e.pop("reply_days")
        cv = cap.get(vid) or {}
        out.append({**e, "reply_rate": round(e["replied"] / e["requested"], 3) if e["requested"] else None,
                    "avg_reply_days": round(sum(d) / len(d), 1) if d else None, "repeats": rep.get(vid, 0),
                    "cpk_items": cv.get("cpk_items", 0), "cpk_low": cv.get("cpk_low", 0), "cpk_worst": cv.get("cpk_worst")})
    out.sort(key=lambda e: (-e["count"], -e["cpk_low"], -e["cost"]))
    return out


def _cost_cells(x: QualityIssue) -> list[float]:
    t = cost_totals(x.costs)
    return [t["total"], t["recoverable"], t["recovered"]]


def export_excel(db: Session, since: date | None = None, until: date | None = None) -> bytes:
    from openpyxl import Workbook

    from app.services.ecn_effectivity import _sheet

    rows = _period(db.scalars(select(QualityIssue).options(*_opts()).order_by(QualityIssue.id)).all(), since, until)
    on = today()
    wb = Workbook()
    _sheet(wb, "品質異常", ["單號", "標題", "嚴重度", "類別", "狀態", "來源", "機台", "文件", "廠商", "責任", "負責人", "期限", "逾期",
                        "建立", "結案", "損失成本", "可求償", "已求償"], [
        [x.number, x.title, SEVERITY[x.severity], CATEGORIES[x.category], STATUS[x.status], f"{SOURCES[x.source_type]} {x.source_label}".strip(),
         x.machine.serial if x.machine else "", x.document.full_number if x.document else "", x.vendor.name if x.vendor else "",
         RESP[x.responsibility], _name(x.owner), _d(x.due_on) or "", "是" if _overdue(x, on) else "", _local_date(x.created_at).isoformat(),
         _local_date(x.closed_at).isoformat() if x.closed_at else "", *_cost_cells(x)]
        for x in rows], [14, 36, 8, 8, 14, 18, 14, 16, 16, 8, 10, 12, 6, 12, 12, 10, 10, 10], first=True)
    _sheet(wb, "損失成本", ["單號", "類別", "數量", "金額", "可求償", "已求償", "說明"], [
        [x.number, COSTS[c.kind], c.qty or "", c.amount, "是" if c.recoverable else "", c.recovered_amount or "", c.note]
        for x in rows for c in x.costs], [14, 10, 8, 12, 8, 12, 40])
    vs = vendor_stats(db, since, until)
    head = ["廠商", "件數", "未結案", "廠商責任", "請回覆", "已回覆", "回覆率", "平均回覆天數", "重複發生", "損失成本", "可求償", "已求償",
            "Cpk 不足"]
    _sheet(wb, "廠商品質", head, [
        [v["vendor"]["name"], v["count"], v["open"], v["vendor_responsible"], v["requested"], v["replied"],
         f"{v['reply_rate']:.0%}" if v["reply_rate"] is not None else "", v["avg_reply_days"] or "", v["repeats"], v["cost"], v["recoverable"],
         v["recovered"], f"{v['cpk_low']}/{v['cpk_items']}" if v["cpk_items"] else ""] for v in vs], [24, 6, 8, 8, 8, 8, 8, 12, 8, 12, 12, 12, 10])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def report_pdf(db: Session, x: QualityIssue) -> bytes:
    """單張 8D 報告。"""
    from reportlab.lib.units import mm
    from reportlab.platypus import Image, Spacer

    from app.services import transmittals
    from app.services.ship_docs import _doc, _local, _p, _styles, _table
    from app.storage import get_storage

    st = _styles()
    company = transmittals._company(db)
    buf, doc = _doc(f"{x.number} 8D 報告", company)
    story = []
    if company:
        story.append(_p(company, st["center"]))
    story += [_p("品質異常 8D 改善報告", st["title"]), Spacer(1, 4 * mm)]
    users = {u.id: u for u in db.scalars(select(User).where(User.id.in_(x.team_ids or []))).all()} if x.team_ids else {}
    head = [
        ["單號", x.number, "狀態", STATUS[x.status]],
        ["標題", x.title, "嚴重度／類別", f"{SEVERITY[x.severity]}／{CATEGORIES[x.category]}"],
        ["來源", f"{SOURCES[x.source_type]} {x.source_label}".strip(), "機台", x.machine.serial if x.machine else "—"],
        ["文件", f"{x.document.full_number} {x.document.title}" if x.document else "—", "廠商／批號",
         f"{x.vendor.name if x.vendor else '—'}／{x.lot_no or '—'}"],
        ["負責人", _name(x.owner), "期限", _d(x.due_on) or "—"],
        ["建立", _local(x.created_at), "結案", f"{_local(x.closed_at)} {_name(x.closed_by)}".strip() or "—"],
    ]
    story += [_table(head, [24, 66, 26, 66], st, header=False), Spacer(1, 4 * mm)]

    def sec(title: str, body: str) -> None:
        story.append(_p(title, st["h2"]))
        story.append(_p(body or "—", st["base"]))
        story.append(Spacer(1, 2 * mm))

    def acts(stage: str) -> None:
        a = [a for a in x.actions if a.stage == stage]
        if a:
            story.append(_table([["行動", "負責人", "期限", "完成", "證據"]] + [
                [i.text, _name(i.owner), _d(i.due_on) or "", _local(i.done_at), i.evidence] for i in a], [70, 20, 20, 28, 44], st))
            story.append(Spacer(1, 2 * mm))

    sec("D1 小組", "、".join(_name(users.get(i)) for i in x.team_ids or [] if i in users) or _name(x.owner))
    sec("D2 問題描述", x.description)
    sec("D3 圍堵措施", x.containment)
    acts("containment")
    why = "\n".join(f"Why {n}：{w}" for n, w in enumerate(x.why_analysis or [], 1))
    sec("D4 根本原因", x.root_cause + (f"\n\n{why}" if why else "") + (f"\n\n流出原因：{x.escape_point}" if x.escape_point else ""))
    sec("D5 改善對策", x.corrective)
    acts("corrective")
    sec("D6 實施與效果確認", (f"{_d(x.implemented_on)}　" if x.implemented_on else "") + x.implemented_note)
    sec("D7 預防再發", x.preventive)
    acts("preventive")
    sec("D8 結案", x.closing_note + (f"\n核准：{_name(x.closed_by)} {_local(x.closed_at)}" if x.closed_at else ""))
    if x.costs:
        t = cost_totals(x.costs)
        story.append(_p("損失成本", st["h2"]))
        story.append(_table([["類別", "數量", "金額", "可求償", "已求償", "說明"]] + [
            [COSTS[c.kind], c.qty or "", f"{c.amount:,.0f}", "是" if c.recoverable else "",
             f"{c.recovered_amount:,.0f}" if c.recovered_amount else "", c.note] for c in x.costs]
            + [["合計", "", f"{t['total']:,.0f}", f"{t['recoverable']:,.0f}", f"{t['recovered']:,.0f}", ""]],
            [22, 14, 26, 22, 22, 76], st))
    imgs = [f for f in x.files if f.ctype.startswith("image/")][:6]
    if imgs:
        story.append(_p("照片", st["h2"]))
        for f in imgs:
            try:
                data = get_storage().read_bytes(f.key)
                img = Image(io.BytesIO(data))
                ratio = min(80 * mm / img.imageWidth, 60 * mm / img.imageHeight)
                img.drawWidth, img.drawHeight = img.imageWidth * ratio, img.imageHeight * ratio
                story += [img, _p(escape(f.name), st["small"]), Spacer(1, 2 * mm)]
            except Exception:  # 檔案不存在或不是圖片時略過
                continue
    pdf_brand.build(doc, story)
    return buf.getvalue()


# ---------------------------------------------------------------- 提醒與待辦


def send_reminders(db: Session, now: date | None = None) -> dict:
    now = now or today()
    n_i = n_a = 0
    for x in db.scalars(select(QualityIssue).where(QualityIssue.status.in_(OPEN), QualityIssue.due_on < now,
                                                   QualityIssue.overdue_notified_on.is_(None)).options(selectinload(QualityIssue.owner))).all():
        to = x.owner or db.get(User, x.created_by_id)
        notify(db, [to], f"品質異常逾期：{x.number}", f"{x.title}，期限 {_d(x.due_on)}，目前 {STATUS[x.status]}", _link(x))
        x.overdue_notified_on = now
        n_i += 1
    for a in db.scalars(select(QualityIssueAction).join(QualityIssue).where(
            QualityIssue.status.in_(OPEN), QualityIssueAction.done_at.is_(None), QualityIssueAction.due_on < now,
            QualityIssueAction.overdue_notified_on.is_(None)).options(selectinload(QualityIssueAction.issue).selectinload(QualityIssue.owner),
                                                                      selectinload(QualityIssueAction.owner))).all():
        to = a.owner or a.issue.owner
        if to:
            notify(db, [to], f"品質異常行動逾期：{a.issue.number}", f"{STAGES[a.stage]}：{a.text[:200]}，期限 {_d(a.due_on)}", _link(a.issue))
        a.overdue_notified_on = now
        n_a += 1
    db.flush()
    return {"quality_overdue": n_i, "quality_actions_overdue": n_a}


def counts_for(db: Session, user: User) -> dict:
    mine = db.scalar(select(func.count()).select_from(QualityIssue).where(QualityIssue.owner_id == user.id,
                                                                          QualityIssue.status.in_(OPEN))) or 0
    acts = db.scalar(select(func.count()).select_from(QualityIssueAction).join(QualityIssue).where(
        QualityIssueAction.owner_id == user.id, QualityIssueAction.done_at.is_(None), QualityIssue.status.in_(OPEN))) or 0
    approve = 0
    if user.role != Role.viewer and can_approve(db, user):
        approve = db.scalar(select(func.count()).select_from(QualityIssue).where(
            QualityIssue.status == "pending_approval", (QualityIssue.submitted_by_id != user.id) | QualityIssue.submitted_by_id.is_(None))) or 0
    replied = db.scalar(select(func.count()).select_from(QualityIssue).where(QualityIssue.vendor_status == "replied",
                                                                             QualityIssue.owner_id == user.id)) or 0
    return {"quality_mine": mine, "quality_actions": acts, "quality_to_approve": approve, "quality_vendor_replied": replied}

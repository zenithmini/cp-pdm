"""機台服務履歷與保固（P77）。

- 保固：機種規則（月數、出貨日或驗收日起算）或系統預設，機台可個別覆寫到期日；到期前提醒一次
- 服務工單：維修、保養、精度校正、改裝、巡檢；指派、開始、完成、作廢、重新開啟；工程師以上或被指派的人可以處理
- 更換零件：從機台組態選列，換新版次或替代外購件；完成時寫入組態、對應的 ECN 改裝自動標為已改裝；重新開啟時還原
- 現場回報轉工單、保固外零件開備品報價、精度校正沿用出廠檢驗指導書並與出廠值比對、客戶簽名、服務履歷時間軸
"""

from __future__ import annotations

import base64
import io
import uuid
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    AssemblyRecord,
    Document,
    FieldReport,
    FieldReportReply,
    Group,
    Item,
    Machine,
    MachineConfigLine,
    MachineRetrofit,
    PurchasedPart,
    Role,
    ServiceOrder,
    ServicePart,
    ServicePhoto,
    ShipPackage,
    SystemSetting,
    User,
    WarrantyPolicy,
    number_with_revision,
    utcnow,
)
from app.services import assembly, audit, bom
from app.services.line import notices as line_notices
from app.services.notify import notify
from app.services.versioning import VersioningError

KEY = "service_settings"
DEFAULTS = {"months": 12, "basis": "shipped", "remind_days": 30, "group_id": None}
BASIS = {"shipped": "出貨日", "accepted": "驗收日"}
TYPES = {"repair": "維修", "maintenance": "保養", "calibration": "精度校正", "retrofit": "改裝", "inspection": "巡檢"}
STATUS = {"open": "待處理", "in_progress": "處理中", "done": "已完成", "cancelled": "已作廢"}
OPEN = ("open", "in_progress")
W_STATE = {"none": "未起算", "active": "保固中", "expiring": "即將到期", "expired": "已過期"}
MAX_SIG = 600_000


def fail(status: int, message: str):
    raise VersioningError(status, message)


_iso = assembly._iso
_name = assembly._name


def _d(v: date | None) -> str | None:
    return v.isoformat() if v else None


def today() -> date:
    from app.services import machines

    return machines.today()


def _is_editor(user: User) -> bool:
    return user.role in (Role.admin, Role.engineer)


def _check_editor(user: User) -> None:
    if not _is_editor(user):
        fail(403, "只有工程師與管理員可以處理")


def _date(v, label: str) -> date | None:
    if v in (None, ""):
        return None
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        fail(422, f"{label}日期格式不正確")


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    y, m = d.year + y, m + 1
    last = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)).day
    return date(y, m, min(d.day, last))


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = {**DEFAULTS, **(dict(row.value) if row else {})}
    return {
        "months": int(v["months"]) if isinstance(v["months"], int) and 0 <= v["months"] <= 120 else 12,
        "basis": v["basis"] if v["basis"] in BASIS else "shipped",
        "remind_days": int(v["remind_days"]) if isinstance(v["remind_days"], int) and 0 <= v["remind_days"] <= 365 else 30,
        "group_id": v["group_id"] if isinstance(v["group_id"], int) else None,
    }


def save_config(db: Session, value: dict, user: User) -> dict:
    value = {**DEFAULTS, **(value or {})}
    if not isinstance(value["months"], int) or not 0 <= value["months"] <= 120:
        fail(422, "預設保固月數要在 0 到 120 之間")
    if value["basis"] not in BASIS:
        fail(422, "起算點要是出貨日或驗收日")
    if not isinstance(value["remind_days"], int) or not 0 <= value["remind_days"] <= 365:
        fail(422, "提醒天數要在 0 到 365 之間")
    if value["group_id"] is not None and not db.get(Group, value["group_id"]):
        fail(422, "找不到服務群組")
    cfg = {k: value[k] for k in DEFAULTS}
    row = db.get(SystemSetting, KEY) or SystemSetting(key=KEY)
    row.value = cfg
    row.updated_by_id = user.id
    db.add(row)
    audit.log(db, user, "service_settings", "system", None, **cfg)
    db.flush()
    return cfg


def settings_out(db: Session) -> dict:
    cfg = get_config(db)
    g = db.get(Group, cfg["group_id"]) if cfg["group_id"] else None
    return {**cfg, "group_name": g.name if g else None}


def _service_users(db: Session, cfg: dict) -> list[User]:
    if cfg["group_id"]:
        g = db.get(Group, cfg["group_id"])
        if g and g.members:
            return list(g.members)
    return list(db.scalars(select(User).where(User.role == Role.admin, User.is_active.is_(True))).all())


# ---------------------------------------------------------------- 保固


def policy_out(db: Session, model: Document) -> dict:
    p = db.scalar(select(WarrantyPolicy).where(WarrantyPolicy.model_document_id == model.id))
    cfg = get_config(db)
    return {"model_id": model.id, "defined": bool(p), "months": p.months if p else cfg["months"],
            "basis": p.basis if p else cfg["basis"], "note": p.note if p else "", "default": {"months": cfg["months"], "basis": cfg["basis"]}}


def put_policy(db: Session, user: User, model: Document, data: dict) -> dict:
    _check_editor(user)
    p = db.scalar(select(WarrantyPolicy).where(WarrantyPolicy.model_document_id == model.id))
    if data.get("clear"):
        if p:
            db.delete(p)
            audit.log(db, user, "warranty_policy", "document", model.id, cleared=True)
        db.flush()
        return policy_out(db, model)
    months, basis = data.get("months"), data.get("basis") or "shipped"
    if not isinstance(months, int) or not 0 <= months <= 120:
        fail(422, "保固月數要在 0 到 120 之間")
    if basis not in BASIS:
        fail(422, "起算點要是出貨日或驗收日")
    p = p or WarrantyPolicy(model_document_id=model.id)
    p.months, p.basis, p.note, p.updated_by_id = months, basis, str(data.get("note") or "").strip()[:1000], user.id
    db.add(p)
    db.flush()
    audit.log(db, user, "warranty_policy", "document", model.id, months=months, basis=basis)
    return policy_out(db, model)


def policies(db: Session, model_ids) -> dict[int, WarrantyPolicy]:
    ids = {i for i in model_ids if i}
    if not ids:
        return {}
    return {p.model_document_id: p for p in db.scalars(select(WarrantyPolicy).where(WarrantyPolicy.model_document_id.in_(ids))).all()}


def warranty(m: Machine, cfg: dict, policy: WarrantyPolicy | None, on: date | None = None) -> dict:
    """保固計算：起算日、到期日（含當天）、來源、狀態與剩餘天數。"""
    on = on or today()
    months = policy.months if policy else cfg["months"]
    basis = policy.basis if policy else cfg["basis"]
    source = "policy" if policy else "default"
    note = ""
    start = m.accepted_on if basis == "accepted" else m.shipped_on
    if basis == "accepted" and not m.accepted_on and m.shipped_on:
        start, note = m.shipped_on, "還沒有驗收日，暫用出貨日起算"
    end = add_months(start, months) - timedelta(days=1) if start else None
    if m.warranty_until:
        end, source = m.warranty_until, "override"
    if not end:
        state, left = "none", None
    else:
        left = (end - on).days
        state = "expired" if left < 0 else "expiring" if left <= cfg["remind_days"] else "active"
    return {"start": _d(start), "end": _d(end), "months": months, "basis": basis, "basis_label": BASIS[basis], "source": source,
            "source_label": {"policy": "機種規則", "default": "系統預設", "override": "個別設定"}[source],
            "state": state, "state_label": W_STATE[state], "days_left": left, "note": note,
            "override_note": m.warranty_note or "", "accepted_on": _d(m.accepted_on), "shipped_on": _d(m.shipped_on)}


def machine_warranty(db: Session, m: Machine, on: date | None = None) -> dict:
    return warranty(m, get_config(db), policies(db, [m.model_document_id]).get(m.model_document_id), on)


def in_warranty(db: Session, m: Machine, on: date) -> bool:
    w = machine_warranty(db, m, on)
    return w["state"] in ("active", "expiring")


def set_warranty(db: Session, user: User, m: Machine, data: dict) -> Machine:
    _check_editor(user)
    before = {"accepted_on": _d(m.accepted_on), "warranty_until": _d(m.warranty_until), "warranty_note": m.warranty_note}
    if "accepted_on" in data:
        m.accepted_on = _date(data["accepted_on"], "驗收")
    if "warranty_until" in data:
        until = _date(data["warranty_until"], "保固到期")
        note = str(data.get("warranty_note") or "").strip()
        if until and not note:
            fail(422, "個別設定保固到期日請寫原因（例如：合約延長保固 24 個月）")
        m.warranty_until = until
        m.warranty_note = note[:1000] if until else ""
        m.warranty_reminded_on = None
    db.flush()
    audit.log(db, user, "machine_warranty", "machine", m.id, serial=m.serial, before=before,
              after={"accepted_on": _d(m.accepted_on), "warranty_until": _d(m.warranty_until), "warranty_note": m.warranty_note})
    return m


def warranty_list(db: Session, state: str | None = None) -> list[dict]:
    cfg = get_config(db)
    ms = db.scalars(select(Machine).where(Machine.status == "shipped").options(selectinload(Machine.model_document))
                    .order_by(Machine.serial)).all()
    pol = policies(db, [m.model_document_id for m in ms])
    rows = []
    for m in ms:
        w = warranty(m, cfg, pol.get(m.model_document_id))
        if state and w["state"] != state:
            continue
        rows.append({"machine": _machine_brief(m), **w})
    rows.sort(key=lambda r: (r["end"] or "9999"))
    return rows


def _machine_brief(m: Machine) -> dict:
    return {"id": m.id, "serial": m.serial, "customer": m.customer, "status": m.status,
            "model": {"id": m.model_document.id, "doc_number": m.model_document.doc_number, "title": m.model_document.title}}


# ---------------------------------------------------------------- 工單


def _opts():
    return (
        selectinload(ServiceOrder.machine).selectinload(Machine.model_document),
        selectinload(ServiceOrder.assignee),
        selectinload(ServiceOrder.completed_by),
        selectinload(ServiceOrder.created_by),
        selectinload(ServiceOrder.field_report),
        selectinload(ServiceOrder.quote),
        selectinload(ServiceOrder.parts).selectinload(ServicePart.document),
        selectinload(ServiceOrder.parts).selectinload(ServicePart.part),
        selectinload(ServiceOrder.parts).selectinload(ServicePart.old_part),
        selectinload(ServiceOrder.photos).selectinload(ServicePhoto.by),
    )


def load(db: Session, oid: int) -> ServiceOrder:
    o = db.scalar(select(ServiceOrder).where(ServiceOrder.id == oid).options(*_opts()))
    if not o:
        fail(404, "找不到服務工單")
    return o


def load_machine(db: Session, serial: str) -> Machine:
    m = db.scalar(select(Machine).where(Machine.serial == serial)
                  .options(selectinload(Machine.model_document), selectinload(Machine.config_lines)))
    if not m:
        fail(404, f"找不到機台 {serial}")
    return m


def can_work(user: User, o: ServiceOrder) -> bool:
    return _is_editor(user) or (o.assignee_id is not None and o.assignee_id == user.id)


def _check_work(user: User, o: ServiceOrder) -> None:
    if not can_work(user, o):
        fail(403, "只有被指派的人或工程師以上可以處理這張工單")


def _check_open(o: ServiceOrder) -> None:
    if o.status not in OPEN:
        fail(409, "工單已完成或作廢，不能修改")


def _user(db: Session, uid) -> User | None:
    if uid in (None, ""):
        return None
    u = db.get(User, uid) if isinstance(uid, int) else None
    if not u or not u.is_active:
        fail(422, "找不到負責人")
    return u


def _type(t: str | None) -> str:
    t = t or "repair"
    if t not in TYPES:
        fail(422, "工單類型要是維修、保養、精度校正、改裝或巡檢")
    return t


def _link(o: ServiceOrder) -> str:
    return f"/service/{o.id}"


def _notify_assignee(db: Session, o: ServiceOrder, user: User) -> None:
    if o.assignee:
        notify(db, [o.assignee], f"服務工單指派給你：{o.number} {o.machine.serial}",
               f"{TYPES[o.type]}：{o.problem[:200]}" + (f"，預定 {o.scheduled_on.isoformat()}" if o.scheduled_on else ""),
               _link(o), exclude=user)


def create(db: Session, user: User, m: Machine, data: dict, report: FieldReport | None = None) -> ServiceOrder:
    _check_editor(user)
    if m.status == "retired":
        fail(409, "已報廢的機台不能開服務工單")
    problem = str(data.get("problem") or "").strip()
    if not problem:
        fail(422, "請填寫問題或服務內容")
    reported = _date(data.get("reported_on"), "報修") or today()
    o = ServiceOrder(number=assembly._next_number(db, ServiceOrder, "SV"), machine_id=m.id, type=_type(data.get("type")),
                     status="open", reported_on=reported, problem=problem[:4000], field_report_id=report.id if report else None,
                     scheduled_on=_date(data.get("scheduled_on"), "預定"), created_by_id=user.id)
    o.in_warranty = in_warranty(db, m, reported)
    assignee = _user(db, data.get("assignee_id"))
    o.assignee_id = assignee.id if assignee else None
    db.add(o)
    db.flush()
    if report:
        for ph in report.photos:
            db.add(ServicePhoto(order_id=o.id, key=ph.storage_key, w=ph.width, h=ph.height, caption=f"現場回報 {report.number}", by_id=user.id))
    db.flush()
    audit.log(db, user, "service_create", "machine", m.id, number=o.number, serial=m.serial, type=o.type,
              report=report.number if report else None)
    o = load(db, o.id)
    _notify_assignee(db, o, user)
    line_notices.on_service(db, o, "open", user)
    return o


def create_from_report(db: Session, user: User, report_id: int, data: dict) -> ServiceOrder:
    r = db.scalar(select(FieldReport).where(FieldReport.id == report_id).options(selectinload(FieldReport.photos)))
    if not r:
        fail(404, "找不到現場回報")
    if not r.machine_id:
        fail(422, "這筆現場回報沒有對應機台，請先在回報頁指定機台")
    exist = db.scalar(select(ServiceOrder.number).where(ServiceOrder.field_report_id == r.id, ServiceOrder.status != "cancelled"))
    if exist:
        fail(409, f"這筆回報已經轉成服務工單 {exist}")
    m = db.get(Machine, r.machine_id)
    body = {"type": "repair", "problem": f"現場回報 {r.number}：{r.description}", "reported_on": r.created_at.date().isoformat(), **(data or {})}
    return create(db, user, m, body, report=r)


def update(db: Session, user: User, o: ServiceOrder, data: dict) -> ServiceOrder:
    _check_work(user, o)
    _check_open(o)
    if "type" in data and data["type"] != o.type:
        _check_editor(user)
        if o.type == "calibration" and db.scalar(select(AssemblyRecord.id).where(AssemblyRecord.service_order_id == o.id)):
            fail(409, "已經開始精度校正紀錄，不能改工單類型")
        o.type = _type(data["type"])
    for k in ("problem", "cause", "action"):
        if k in data:
            o.__setattr__(k, str(data[k] or "").strip()[:4000])
    if "problem" in data and not o.problem:
        fail(422, "請填寫問題或服務內容")
    if "labor_hours" in data:
        h = data["labor_hours"]
        if h is not None and (not isinstance(h, (int, float)) or not 0 <= h <= 1000):
            fail(422, "工時要在 0 到 1000 小時之間")
        o.labor_hours = h
    if "scheduled_on" in data:
        o.scheduled_on = _date(data["scheduled_on"], "預定")
        o.overdue_notified_on = None
    if "assignee_id" in data:
        _check_editor(user)
        a = _user(db, data["assignee_id"])
        changed = (a.id if a else None) != o.assignee_id
        o.assignee_id = a.id if a else None
        if changed:
            db.flush()
            db.refresh(o)
            _notify_assignee(db, o, user)
    if "in_warranty" in data and bool(data["in_warranty"]) != o.in_warranty:
        _check_editor(user)
        reason = str(data.get("warranty_reason") or "").strip()
        if not reason:
            fail(422, "變更保固判斷請寫原因")
        o.in_warranty, o.warranty_reason = bool(data["in_warranty"]), reason[:1000]
        for p in o.parts:
            p.chargeable = not o.in_warranty
    db.flush()
    audit.log(db, user, "service_update", "service_order", o.id, number=o.number, fields=sorted(data.keys()))
    return o


def start(db: Session, user: User, o: ServiceOrder) -> ServiceOrder:
    _check_work(user, o)
    if o.status != "open":
        fail(409, "工單已經開始或結束")
    o.status, o.started_at = "in_progress", utcnow()
    if not o.assignee_id:
        o.assignee_id = user.id
    db.flush()
    audit.log(db, user, "service_start", "service_order", o.id, number=o.number)
    return o


def cancel(db: Session, user: User, o: ServiceOrder, reason: str) -> ServiceOrder:
    _check_editor(user)
    _check_open(o)
    reason = (reason or "").strip()
    if not reason:
        fail(422, "請填寫作廢原因")
    o.status, o.cancel_reason = "cancelled", reason[:1000]
    db.flush()
    audit.log(db, user, "service_cancel", "service_order", o.id, number=o.number, reason=reason[:200])
    return o


# ---------------------------------------------------------------- 更換零件


def _released_revs(doc: Document) -> list[str]:
    return [v.revision for v in doc.versions if v.released_at]


def add_part(db: Session, user: User, o: ServiceOrder, data: dict) -> ServicePart:
    _check_work(user, o)
    _check_open(o)
    qty = data.get("quantity", 1)
    if not isinstance(qty, (int, float)) or qty <= 0:
        fail(422, "數量要大於 0")
    p = ServicePart(order_id=o.id, quantity=float(qty), chargeable=bool(data.get("chargeable", not o.in_warranty)),
                    note=str(data.get("note") or "").strip()[:1000], retrofit_ids=[])
    lid = data.get("config_line_id")
    if lid:
        ln = db.get(MachineConfigLine, lid)
        if not ln or ln.machine_id != o.machine_id:
            fail(422, "找不到這台機台的組態列")
        if ln.kind not in ("document", "part"):
            fail(422, "這一列沒有對應圖號或料號，不能更換")
        if any(x.config_line_id == ln.id for x in o.parts):
            fail(409, "這一列已經在更換清單")
        p.config_line_id, p.kind, p.old_number = ln.id, ln.kind, ln.number
        if ln.kind == "document":
            doc = db.get(Document, ln.document_id)
            rev = data.get("new_revision") or (doc.latest_released_version.revision if doc.latest_released_version else None)
            if rev not in _released_revs(doc):
                fail(422, f"{doc.doc_number} 沒有 {rev} 版發行版")
            p.document_id, p.old_revision, p.new_revision = doc.id, ln.revision, rev
        else:
            p.old_part_id = ln.part_id
            new_id = data.get("part_id") or ln.part_id
            part = db.get(PurchasedPart, new_id) if isinstance(new_id, int) else None
            if not part:
                fail(422, "找不到替代外購件")
            p.part_id = part.id
    else:
        did, pid = data.get("document_id"), data.get("part_id")
        if did:
            doc = db.get(Document, did) if isinstance(did, int) else None
            if not doc or not doc.latest_released_version:
                fail(422, "找不到這份文件的發行版")
            rev = data.get("new_revision") or doc.latest_released_version.revision
            if rev not in _released_revs(doc):
                fail(422, f"{doc.doc_number} 沒有 {rev} 版發行版")
            p.kind, p.document_id, p.new_revision = "document", doc.id, rev
        elif pid:
            part = db.get(PurchasedPart, pid) if isinstance(pid, int) else None
            if not part:
                fail(422, "找不到外購件")
            p.kind, p.part_id = "part", part.id
        else:
            fail(422, "請從組態選要更換的零件，或指定文件／外購件")
    db.add(p)
    db.flush()
    audit.log(db, user, "service_part_add", "service_order", o.id, number=o.number, part=p.id)
    return p


def delete_part(db: Session, user: User, o: ServiceOrder, pid: int) -> None:
    _check_work(user, o)
    _check_open(o)
    p = next((x for x in o.parts if x.id == pid), None)
    if not p:
        fail(404, "找不到這筆更換零件")
    db.delete(p)
    db.flush()


def _part_label(p: ServicePart) -> tuple[str, str]:
    if p.kind == "document" and p.document:
        return number_with_revision(p.document, p.new_revision or p.document.revision), p.document.title
    if p.part:
        return p.part.part_number, p.part.name
    return p.old_number, ""


def part_out(p: ServicePart) -> dict:
    number, name = _part_label(p)
    change = ""
    if p.kind == "document" and p.old_revision and p.new_revision and p.old_revision != p.new_revision:
        change = f"{p.old_revision} 版 → {p.new_revision} 版"
    elif p.kind == "part" and p.old_part and p.part and p.old_part.id != p.part.id:
        change = f"{p.old_part.part_number} → {p.part.part_number}（替代料）"
    elif p.config_line_id:
        change = "同料號更換"
    else:
        change = "新增"
    return {"id": p.id, "kind": p.kind, "config_line_id": p.config_line_id, "document_id": p.document_id, "part_id": p.part_id,
            "number": number, "name": name, "old_number": p.old_number, "old_revision": p.old_revision, "new_revision": p.new_revision,
            "change": change, "quantity": assembly_num(p.quantity), "chargeable": p.chargeable, "note": p.note, "applied": p.applied,
            "retrofits": len(p.retrofit_ids or [])}


def assembly_num(v: float):
    return int(v) if float(v).is_integer() else v


def _apply_parts(db: Session, user: User, o: ServiceOrder) -> None:
    from app.services import machines

    m = o.machine
    for p in o.parts:
        if p.applied or not p.config_line_id:
            continue
        ln = db.get(MachineConfigLine, p.config_line_id)
        if not ln:
            continue
        if p.kind == "document" and p.document and p.new_revision:
            ln.revision = p.new_revision
            ln.number = number_with_revision(p.document, p.new_revision)[:64]
            ids = []
            for r in db.scalars(select(MachineRetrofit).where(MachineRetrofit.machine_id == m.id, MachineRetrofit.status == "pending")
                                .options(selectinload(MachineRetrofit.ecn_item))).all():
                it = r.ecn_item
                if it.document_id == p.document_id and machines._to_rev(it) and not machines.is_old(p.new_revision, it):
                    r.status, r.done_at, r.done_by_id = "done", utcnow(), user.id
                    r.note = f"服務工單 {o.number} 更換為 {p.new_revision} 版"
                    ids.append(r.id)
            p.retrofit_ids = ids
        elif p.kind == "part" and p.part:
            ln.part_id = p.part.id
            ln.number = p.part.part_number[:64]
            ln.name = p.part.name[:255]
        p.applied = True


def _revert_parts(db: Session, o: ServiceOrder) -> None:
    for p in o.parts:
        if not p.applied:
            continue
        ln = db.get(MachineConfigLine, p.config_line_id) if p.config_line_id else None
        if ln:
            if p.kind == "document":
                ln.revision = p.old_revision
                ln.number = p.old_number
            elif p.old_part_id:
                old = db.get(PurchasedPart, p.old_part_id)
                ln.part_id = p.old_part_id
                ln.number = p.old_number
                if old:
                    ln.name = old.name[:255]
        for rid in p.retrofit_ids or []:
            r = db.get(MachineRetrofit, rid)
            if r and r.status == "done":
                r.status, r.done_at, r.done_by_id, r.note = "pending", None, None, ""
        p.retrofit_ids = []
        p.applied = False


# ---------------------------------------------------------------- 照片與簽名


def add_photo(db: Session, user: User, o: ServiceOrder, data: bytes, caption: str = "") -> ServicePhoto:
    from app.services.field_reports import process_photo
    from app.storage import get_storage

    _check_work(user, o)
    _check_open(o)
    if len(o.photos) >= 30:
        fail(409, "每張工單最多 30 張照片")
    jpg, w, h = process_photo(data)
    key = f"service/{o.id}/{uuid.uuid4().hex[:16]}.jpg"
    get_storage().put_bytes(key, jpg, "image/jpeg")
    ph = ServicePhoto(order_id=o.id, key=key, w=w, h=h, caption=(caption or "").strip()[:200], by_id=user.id)
    db.add(ph)
    db.flush()
    audit.log(db, user, "service_photo", "service_order", o.id, number=o.number)
    return ph


def delete_photo(db: Session, user: User, o: ServiceOrder, pid: int) -> None:
    _check_work(user, o)
    _check_open(o)
    ph = next((x for x in o.photos if x.id == pid), None)
    if not ph:
        fail(404, "找不到照片")
    db.delete(ph)
    db.flush()


def photo(db: Session, pid: int) -> ServicePhoto:
    ph = db.get(ServicePhoto, pid)
    if not ph:
        fail(404, "找不到照片")
    return ph


def sign(db: Session, user: User, o: ServiceOrder, signer: str, data_url: str) -> ServiceOrder:
    from app.storage import get_storage

    _check_work(user, o)
    _check_open(o)
    signer = (signer or "").strip()
    if not signer:
        fail(422, "請填寫客戶簽名人姓名")
    head, _, b64 = (data_url or "").partition(",")
    if head != "data:image/png;base64" or not b64:
        fail(422, "簽名格式不正確")
    try:
        png = base64.b64decode(b64, validate=True)
    except ValueError:
        fail(422, "簽名格式不正確")
    if not png.startswith(b"\x89PNG") or len(png) > MAX_SIG:
        fail(422, "簽名圖檔不正確或太大")
    key = f"service/{o.id}/signature-{uuid.uuid4().hex[:8]}.png"
    get_storage().put_bytes(key, png, "image/png")
    o.customer_signer, o.signature_key, o.signed_at = signer[:100], key, utcnow()
    db.flush()
    audit.log(db, user, "service_sign", "service_order", o.id, number=o.number, signer=signer[:100])
    return o


# ---------------------------------------------------------------- 精度校正


def _calibration(db: Session, o: ServiceOrder) -> AssemblyRecord | None:
    return db.scalar(select(AssemblyRecord).where(AssemblyRecord.service_order_id == o.id).options(*assembly._rec_options()))


def start_calibration(db: Session, user: User, o: ServiceOrder) -> AssemblyRecord:
    _check_work(user, o)
    _check_open(o)
    if o.type != "calibration":
        fail(409, "只有精度校正工單可以做校正紀錄")
    if o.status == "open":
        start(db, user, o)
    return assembly.start(db, user, o.machine_id, o.machine.model_document_id, "calibration", o.id)


def _values(r: AssemblyRecord) -> dict[str, dict]:
    """檢查項標籤 → {值, 單位, 規格, 判定}（只取量測與扭力）。"""
    out = {}
    em = assembly._entry_map(r)
    for s in assembly._steps(r):
        for c in s["checks"]:
            if c["kind"] not in assembly.NUMERIC:
                continue
            e = em.get((s["seq"], c["key"]))
            out[c["label"]] = {"step": s["title"], "value": e.value if e else None, "unit": c.get("unit") or "",
                               "spec": assembly.spec_text(c), "result": e.result if e else ""}
    return out


def calibration_out(db: Session, o: ServiceOrder) -> dict | None:
    r = _calibration(db, o)
    if not r:
        return None
    factory = db.scalar(select(AssemblyRecord).where(AssemblyRecord.machine_id == o.machine_id, AssemblyRecord.kind == "final_test",
                                                     AssemblyRecord.document_id == r.document_id, AssemblyRecord.slot == 0)
                        .options(*assembly._rec_options()))
    now, before = _values(r), _values(factory) if factory else {}
    rows = []
    for label, x in now.items():
        b = before.get(label)
        diff = round(x["value"] - b["value"], 6) if b and b["value"] is not None and x["value"] is not None else None
        rows.append({"step": x["step"], "label": label, "spec": x["spec"], "unit": x["unit"], "factory": b["value"] if b else None,
                     "now": x["value"], "diff": diff, "result": x["result"]})
    return {"record": assembly.record_brief(r), "factory": assembly.record_brief(factory) if factory else None, "rows": rows}


def _cal_params(db: Session, o: ServiceOrder) -> dict | None:
    """P83：精度校正工單的控制器參數校正前／後版本與比對。"""
    if o.type != "calibration":
        return None
    from app.services import machine_params

    return machine_params.order_params(db, o)


# ---------------------------------------------------------------- 完成、重新開啟


def complete(db: Session, user: User, o: ServiceOrder, resolve_report: bool = False) -> ServiceOrder:
    _check_work(user, o)
    _check_open(o)
    if not o.action.strip():
        fail(422, "請填寫處理內容")
    if o.type == "calibration":
        r = _calibration(db, o)
        if not r or r.status != "completed":
            fail(409, "精度校正紀錄還沒完成")
        from app.services import machine_params

        machine_params.check_complete(db, o)  # P83：機台有參數紀錄時要存校正後版本
    _apply_parts(db, user, o)
    o.status, o.completed_at, o.completed_by_id = "done", utcnow(), user.id
    o.started_at = o.started_at or o.completed_at
    rep = o.field_report
    if rep:
        rep.replies.append(FieldReportReply(user_id=user.id, body=f"服務工單 {o.number} 已完成：{o.action[:1500]}", public=True))
        if resolve_report and rep.status in ("open", "acknowledged"):
            rep.status, rep.resolution, rep.resolved_by_id, rep.resolved_at = "resolved", f"服務工單 {o.number}：{o.action[:1900]}", user.id, utcnow()
        if not rep.first_response_at:
            rep.first_response_at = utcnow()
    db.flush()
    audit.log(db, user, "service_complete", "service_order", o.id, number=o.number, serial=o.machine.serial,
              parts=[part_out(p)["number"] for p in o.parts])
    if o.created_by and o.created_by.id != user.id:
        notify(db, [o.created_by], f"服務工單已完成：{o.number} {o.machine.serial}", o.action[:200], _link(o), exclude=user)
    line_notices.on_service(db, o, "done", user)
    return o


def reopen(db: Session, user: User, o: ServiceOrder, reason: str) -> ServiceOrder:
    if user.role != Role.admin:
        fail(403, "只有管理員可以重新開啟服務工單")
    if o.status != "done":
        fail(409, "只有已完成的工單可以重新開啟")
    reason = (reason or "").strip()
    if not reason:
        fail(422, "請填寫重新開啟原因")
    _revert_parts(db, o)
    o.status, o.completed_at, o.completed_by_id = "in_progress", None, None
    db.flush()
    audit.log(db, user, "service_reopen", "service_order", o.id, number=o.number, reason=reason[:200])
    return o


# ---------------------------------------------------------------- 報價


def make_quote(db: Session, user: User, o: ServiceOrder) -> ServiceOrder:
    _check_editor(user)
    if o.status == "cancelled":
        fail(409, "工單已作廢")
    if o.quote_id:
        fail(409, f"這張工單已經開過報價單 {o.quote.number if o.quote else ''}")
    parts = [p for p in o.parts if p.chargeable]
    if not parts:
        fail(422, "沒有計價的更換零件（保固內或未勾選計價）")
    docs = {p.document.doc_number for p in parts if p.document}
    cost = dict(db.execute(select(Item.number, Item.unit_cost).where(Item.number.in_(docs))).all()) if docs else {}
    lines = []
    for p in parts:
        number, name = _part_label(p)
        if p.kind == "document":
            lines.append({"kind": "document", "document_id": p.document_id, "number": number, "name": name, "revision": p.new_revision or "",
                          "quantity": p.quantity, "unit_price": cost.get(p.document.doc_number), "note": p.note})
        else:
            lines.append({"kind": "part", "part_id": p.part_id, "number": number, "name": name, "quantity": p.quantity,
                          "unit_price": p.part.unit_price, "lead_time_days": p.part.lead_time_days,
                          "lifecycle": p.part.lifecycle or "", "note": p.note})
    from app.services import spares

    q = spares.create_quote_from_lines(db, user, o.machine, lines, note=f"服務工單 {o.number}（{TYPES[o.type]}，保固外）")
    o.quote_id = q.id
    db.flush()
    return o


# ---------------------------------------------------------------- 輸出


def brief(o: ServiceOrder, on: date | None = None) -> dict:
    on = on or today()
    return {
        "id": o.id, "number": o.number, "type": o.type, "type_label": TYPES.get(o.type, o.type), "status": o.status,
        "status_label": STATUS.get(o.status, o.status), "machine": _machine_brief(o.machine), "problem": o.problem,
        "reported_on": _d(o.reported_on), "scheduled_on": _d(o.scheduled_on), "in_warranty": o.in_warranty,
        "assignee": {"id": o.assignee.id, "name": _name(o.assignee)} if o.assignee else None,
        "overdue": bool(o.status in OPEN and o.scheduled_on and o.scheduled_on < on),
        "completed_at": _iso(o.completed_at), "completed_by": _name(o.completed_by), "created_at": _iso(o.created_at),
        "part_count": len(o.parts), "quote": {"id": o.quote.id, "number": o.quote.number} if o.quote else None,
        "field_report": {"id": o.field_report.id, "number": o.field_report.number} if o.field_report else None,
    }


def detail(db: Session, o: ServiceOrder, user: User) -> dict:
    m = o.machine
    lines = db.scalars(select(MachineConfigLine).where(MachineConfigLine.machine_id == m.id).order_by(MachineConfigLine.seq)).all()
    return {
        **brief(o), "cause": o.cause, "action": o.action, "warranty_reason": o.warranty_reason, "labor_hours": o.labor_hours,
        "started_at": _iso(o.started_at), "created_by": _name(o.created_by), "cancel_reason": o.cancel_reason,
        "customer_signer": o.customer_signer, "signed_at": _iso(o.signed_at),
        "signature_url": f"/api/service/orders/{o.id}/signature.png" if o.signature_key else None,
        "parts": [part_out(p) for p in o.parts],
        "photos": [{"id": p.id, "url": f"/api/service/photos/{p.id}", "caption": p.caption, "by": _name(p.by), "at": _iso(p.at)}
                   for p in o.photos],
        "calibration": calibration_out(db, o) if o.type == "calibration" else None,
        "cal_params": _cal_params(db, o),
        "warranty": machine_warranty(db, m, o.reported_on),
        "config": [{"id": ln.id, "level": ln.level, "kind": ln.kind, "number": ln.number, "name": ln.name, "revision": ln.revision,
                    "document_id": ln.document_id, "part_id": ln.part_id, "quantity": assembly_num(ln.quantity)}
                   for ln in lines if ln.kind in ("document", "part") and ln.level > 0],
        "frozen": bool(m.config_frozen_at),
        "can_work": can_work(user, o), "can_edit": _is_editor(user), "can_reopen": user.role == Role.admin,
    }


def search(db: Session, status: str | None = None, type: str | None = None, assignee_id: int | None = None, warranty: str | None = None,
           overdue: bool = False, q: str = "", machine_id: int | None = None) -> list[dict]:
    stmt = select(ServiceOrder).join(ServiceOrder.machine).options(*_opts()).order_by(ServiceOrder.id.desc())
    if status == "open":
        stmt = stmt.where(ServiceOrder.status.in_(OPEN))
    elif status:
        stmt = stmt.where(ServiceOrder.status == status)
    if type:
        stmt = stmt.where(ServiceOrder.type == type)
    if assignee_id:
        stmt = stmt.where(ServiceOrder.assignee_id == assignee_id)
    if warranty in ("in", "out"):
        stmt = stmt.where(ServiceOrder.in_warranty.is_(warranty == "in"))
    if overdue:
        stmt = stmt.where(ServiceOrder.status.in_(OPEN), ServiceOrder.scheduled_on < today())
    if machine_id:
        stmt = stmt.where(ServiceOrder.machine_id == machine_id)
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(ServiceOrder.number.ilike(like) | Machine.serial.ilike(like) | Machine.customer.ilike(like)
                          | ServiceOrder.problem.ilike(like))
    on = today()
    return [brief(o, on) for o in db.scalars(stmt.limit(500)).all()]


def machine_view(db: Session, m: Machine, user: User) -> dict:
    orders = db.scalars(select(ServiceOrder).where(ServiceOrder.machine_id == m.id).options(*_opts()).order_by(ServiceOrder.id.desc())).all()
    reports = db.scalars(select(FieldReport).where(FieldReport.machine_id == m.id, FieldReport.status.in_(("open", "acknowledged")))
                         .order_by(FieldReport.id.desc())).all()
    linked = {o.field_report_id for o in orders if o.status != "cancelled"}
    on = today()
    return {
        "machine": {**_machine_brief(m), "shipped_on": _d(m.shipped_on), "frozen": bool(m.config_frozen_at)},
        "warranty": machine_warranty(db, m, on),
        "orders": [brief(o, on) for o in orders],
        "open_reports": [{"id": r.id, "number": r.number, "description": r.description[:200], "created_at": _iso(r.created_at)}
                         for r in reports if r.id not in linked],
        "can_edit": _is_editor(user),
    }


# ---------------------------------------------------------------- 服務履歷


def history(db: Session, m: Machine) -> list[dict]:
    ev: list[dict] = []

    def add(at, kind, title, detail="", link=None):
        if at is None:
            return
        if isinstance(at, datetime):
            at = bom._aware(at).isoformat()
        elif isinstance(at, date):
            at = at.isoformat()
        ev.append({"at": at, "kind": kind, "title": title, "detail": detail, "link": link})

    add(m.config_frozen_at, "freeze", "凍結出貨組態")
    add(m.shipped_on, "shipped", f"出貨給 {m.customer}" if m.customer else "出貨")
    add(m.accepted_on, "accepted", "客戶驗收")
    w = machine_warranty(db, m)
    if w["end"]:
        add(w["end"], "warranty", f"保固到期（{w['source_label']}）", m.warranty_note or "")
    for p in db.scalars(select(ShipPackage).where(ShipPackage.machine_id == m.id, ShipPackage.status == "approved")).all():
        add(p.approved_at, "ship_package", f"出貨文件包 {p.number} 核准")
    orders = db.scalars(select(ServiceOrder).where(ServiceOrder.machine_id == m.id).options(*_opts())).all()
    for o in orders:
        add(o.created_at, "service_open", f"{TYPES[o.type]}工單 {o.number} 開立", o.problem[:200], _link(o))
        if o.status == "done":
            parts = "；".join(f"{x['number']}（{x['change']}）" for x in map(part_out, o.parts))
            add(o.completed_at, "service_done", f"{TYPES[o.type]}工單 {o.number} 完成"
                + ("（保固內）" if o.in_warranty else "（保固外）"), (o.action[:200] + (f"；更換：{parts}" if parts else "")), _link(o))
    for r in db.scalars(select(MachineRetrofit).where(MachineRetrofit.machine_id == m.id, MachineRetrofit.status == "done")
                        .options(selectinload(MachineRetrofit.ecn_item))).all():
        add(r.done_at, "retrofit", f"ECN 改裝完成：{r.ecn_item.ecn.number}", r.note)
    for r in db.scalars(select(FieldReport).where(FieldReport.machine_id == m.id)).all():
        add(r.created_at, "field_report", f"現場回報 {r.number}", r.description[:200], f"/field-reports/{r.id}")
    for r in db.scalars(select(AssemblyRecord).where(AssemblyRecord.machine_id == m.id, AssemblyRecord.status == "completed")).all():
        label = assembly.REC_KINDS.get(r.kind, r.kind)
        add(r.completed_at, "record", f"{label}紀錄 {r.number} 完成", "特採放行" if r.deviation_note else "", f"/assembly/records/{r.id}")
    ev.sort(key=lambda e: e["at"], reverse=True)
    return ev


def export_history(db: Session, m: Machine) -> bytes:
    from openpyxl import Workbook

    from app.services.ecn_effectivity import _sheet

    wb = Workbook()
    _sheet(wb, "服務履歷", ["日期", "事件", "說明"], [[e["at"][:16].replace("T", " "), e["title"], e["detail"]] for e in history(db, m)],
           [18, 40, 80], first=True)
    orders = db.scalars(select(ServiceOrder).where(ServiceOrder.machine_id == m.id).options(*_opts()).order_by(ServiceOrder.id)).all()
    _sheet(wb, "服務工單", ["工單", "類型", "狀態", "報修日", "保固", "問題", "原因", "處理", "負責人", "完成", "工時", "客戶簽名", "報價單"], [
        [o.number, TYPES[o.type], STATUS[o.status], _d(o.reported_on), "保固內" if o.in_warranty else "保固外", o.problem, o.cause, o.action,
         _name(o.assignee), (_iso(o.completed_at) or "")[:16].replace("T", " "), o.labor_hours or "", o.customer_signer,
         o.quote.number if o.quote else ""] for o in orders
    ], [14, 8, 8, 12, 8, 40, 30, 40, 10, 16, 6, 10, 12])
    _sheet(wb, "更換零件", ["工單", "圖號／料號", "名稱", "變更", "數量", "計價", "已寫入組態", "備註"], [
        [o.number, x["number"], x["name"], x["change"], x["quantity"], "是" if x["chargeable"] else "", "是" if x["applied"] else "", x["note"]]
        for o in orders for x in map(part_out, o.parts)
    ], [14, 20, 28, 28, 6, 6, 10, 30])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------- 提醒與待辦


def send_reminders(db: Session, now: date | None = None) -> dict:
    now = now or today()
    cfg = get_config(db)
    n_w = n_o = 0
    ms = db.scalars(select(Machine).where(Machine.status == "shipped").options(selectinload(Machine.model_document))).all()
    pol = policies(db, [m.model_document_id for m in ms])
    users = None
    for m in ms:
        w = warranty(m, cfg, pol.get(m.model_document_id), now)
        if w["state"] != "expiring":
            continue
        end = date.fromisoformat(w["end"])
        if m.warranty_reminded_on and m.warranty_reminded_on >= end - timedelta(days=cfg["remind_days"]):
            continue
        users = users if users is not None else _service_users(db, cfg)
        notify(db, users, f"保固即將到期：{m.serial}（{m.customer or '—'}）", f"保固到 {w['end']}，剩 {w['days_left']} 天。",
               f"/machines/{m.id}")
        m.warranty_reminded_on = now
        n_w += 1
    for o in db.scalars(select(ServiceOrder).where(ServiceOrder.status.in_(OPEN), ServiceOrder.scheduled_on < now,
                                                   ServiceOrder.overdue_notified_on.is_(None)).options(*_opts())).all():
        to = [o.assignee] if o.assignee else [o.created_by]
        notify(db, to, f"服務工單逾期：{o.number} {o.machine.serial}", f"預定 {o.scheduled_on.isoformat()}，尚未完成。", _link(o))
        o.overdue_notified_on = now
        n_o += 1
    db.flush()
    return {"warranty_expiring": n_w, "service_overdue": n_o}


def counts_for(db: Session, user: User) -> dict:
    mine = db.scalar(select(func.count()).select_from(ServiceOrder).where(ServiceOrder.assignee_id == user.id,
                                                                          ServiceOrder.status.in_(OPEN))) or 0
    expiring = 0
    cfg = get_config(db)
    member = _is_editor(user) if not cfg["group_id"] else any(u.id == user.id for u in _service_users(db, cfg))
    if member:
        expiring = len(warranty_list(db, "expiring"))
    return {"service_assigned": mine, "warranty_expiring": expiring}

"""量具與治具管理（P79）。

- 量具、儀器（校正：外校送出與收回、內校以標準件比對）；治具、檢具（點檢、對應圖面改版時要確認）
- 有效判定：停用、報廢、送校中、校正不合格、過期、未校正、治具待確認都算無效；量測綁定時依設定擋下或提醒，管理員可特准
- 使用紀錄：檢驗單與組裝紀錄（含出廠檢驗、精度校正）用了哪支量具；校正不合格時反查受影響的紀錄，可開品質異常單
- 借用與領還、逾期提醒；QR 標籤；Excel 匯入匯出
"""

from __future__ import annotations

import io
import re
import uuid
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    AssemblyEntry,
    AssemblyRecord,
    Document,
    Gauge,
    GaugeEvent,
    GaugeUse,
    Group,
    Inspection,
    Role,
    SystemSetting,
    User,
    Vendor,
    utcnow,
)
from app.services import audit
from app.services.notify import notify
from app.services.versioning import VersioningError

KEY = "gauge_settings"
DEFAULTS = {"expired_action": "block", "due_soon_days": 14, "group_id": None, "borrow_days": 7}
KINDS = {"gauge": "量具", "instrument": "儀器", "fixture": "治具", "checking": "檢具"}
MEASURING = ("gauge", "instrument")
STATUS = {"active": "可用", "calibrating": "送校中", "out_of_service": "停用", "scrapped": "報廢"}
CAL_TYPES = {"external": "外校", "internal": "內校", "none": "免校正"}
RESULTS = {"pass": "合格", "fail": "不合格", "adjusted": "調整後合格"}
EVENTS = {"cal_send": "送校", "calibration": "校正", "check": "點檢", "borrow": "借出", "return": "歸還", "status": "狀態變更",
          "override": "特准使用", "review": "圖面改版確認", "repair": "維修", "note": "備註"}
VALIDITY = {"valid": "有效", "due_soon": "即將到期", "invalid": "無效"}
MAX_CERT = 20 * 1024 * 1024


def fail(status: int, message: str):
    raise VersioningError(status, message)


def today() -> date:
    from app.services import reports

    return reports.today()


def _iso(v: datetime | None) -> str | None:
    from app.services.vendor_link import aware

    return aware(v).isoformat() if v else None


def _d(v: date | None) -> str | None:
    return v.isoformat() if v else None


def _name(u: User | None) -> str:
    return (u.display_name or u.username) if u else ""


def _is_editor(user: User) -> bool:
    return user.role in (Role.admin, Role.engineer)


def _check_editor(user: User) -> None:
    if not _is_editor(user):
        fail(403, "只有工程師與管理員可以管理量具與治具")


def _date(v, label: str) -> date | None:
    if v in (None, ""):
        return None
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        fail(422, f"{label}日期格式不正確")


def _int(v, label: str, lo: int = 1, hi: int = 3650) -> int | None:
    if v in (None, ""):
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or int(v) != v or not lo <= v <= hi:
        fail(422, f"{label}要是 {lo}～{hi} 的整數")
    return int(v)


def _num(v, label: str) -> float | None:
    if v in (None, ""):
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or abs(v) > 1e9:
        fail(422, f"{label}要是數字")
    return float(v)


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = {**DEFAULTS, **(dict(row.value) if row else {})}
    return {
        "expired_action": v["expired_action"] if v["expired_action"] in ("block", "warn") else "block",
        "due_soon_days": v["due_soon_days"] if isinstance(v["due_soon_days"], int) and 0 <= v["due_soon_days"] <= 180 else 14,
        "group_id": v["group_id"] if isinstance(v["group_id"], int) else None,
        "borrow_days": v["borrow_days"] if isinstance(v["borrow_days"], int) and 1 <= v["borrow_days"] <= 365 else 7,
    }


def save_config(db: Session, value: dict, user: User) -> dict:
    v = {**DEFAULTS, **(value or {})}
    if v["expired_action"] not in ("block", "warn"):
        fail(422, "過期處理只能是擋下或提醒")
    if not isinstance(v["due_soon_days"], int) or not 0 <= v["due_soon_days"] <= 180:
        fail(422, "即將到期天數要在 0～180 之間")
    if not isinstance(v["borrow_days"], int) or not 1 <= v["borrow_days"] <= 365:
        fail(422, "預設借用天數要在 1～365 之間")
    if v["group_id"] is not None and (not isinstance(v["group_id"], int) or not db.get(Group, v["group_id"])):
        fail(422, "找不到量具管理群組")
    cfg = {k: v[k] for k in DEFAULTS}
    row = db.get(SystemSetting, KEY) or SystemSetting(key=KEY)
    row.value = cfg
    row.updated_by_id = user.id
    db.add(row)
    audit.log(db, user, "gauge_settings", "system", None, **cfg)
    db.flush()
    return cfg


def settings_out(db: Session) -> dict:
    cfg = get_config(db)
    g = db.get(Group, cfg["group_id"]) if cfg["group_id"] else None
    return {**cfg, "group_name": g.name if g else None}


def _managers(db: Session, cfg: dict | None = None) -> list[User]:
    cfg = cfg or get_config(db)
    if cfg["group_id"]:
        g = db.get(Group, cfg["group_id"])
        if g:
            return [u for u in g.members if u.is_active]
    return list(db.scalars(select(User).where(User.role == Role.admin, User.is_active.is_(True))).all())


# ---------------------------------------------------------------- 有效判定


def due_date(g: Gauge) -> date | None:
    """下一個到期日：量具、儀器看校正；治具、檢具看點檢。"""
    if g.kind in MEASURING:
        return g.next_due_on if g.cal_type != "none" else None
    return g.next_check_due_on


def validity(g: Gauge, on: date | None = None, soon_days: int = 14) -> tuple[str, str]:
    """回傳（valid／due_soon／invalid, 原因）。"""
    on = on or today()
    if g.status != "active":
        return "invalid", f"{g.number} 目前{STATUS[g.status]}" + (f"（{g.status_note}）" if g.status_note else "")
    if g.kind in MEASURING and g.cal_type != "none":
        if g.cal_result == "fail":
            return "invalid", f"{g.number} 校正不合格"
        if not g.next_due_on:
            return "invalid", f"{g.number} 尚未校正"
        if g.next_due_on < on:
            return "invalid", f"{g.number} 校正已於 {g.next_due_on.isoformat()} 到期"
    if g.kind not in MEASURING:
        if g.needs_review:
            return "invalid", f"{g.number} 對應圖面已改版，待確認"
        if g.next_check_due_on and g.next_check_due_on < on:
            return "invalid", f"{g.number} 點檢已於 {g.next_check_due_on.isoformat()} 到期"
    d = due_date(g)
    if d and (d - on).days <= soon_days:
        return "due_soon", f"{g.number} 將於 {d.isoformat()} 到期"
    return "valid", ""


def check_use(db: Session, user: User, g: Gauge, override_reason: str = "", label: str = "") -> str:
    """量測時選用量具：回傳 valid／warn／override；擋下時丟 422。"""
    cfg = get_config(db)
    state, why = validity(g, soon_days=cfg["due_soon_days"])
    if state != "invalid":
        return "valid"
    if g.status == "scrapped":
        fail(422, f"{why}，不能使用")
    reason = (override_reason or "").strip()
    if reason:
        if user.role != Role.admin:
            fail(403, "只有管理員可以特准使用無效的量具")
        db.add(GaugeEvent(gauge_id=g.id, kind="override", on_date=today(), note=f"{label}：{reason}"[:2000], by_id=user.id,
                          points=[], standard_ids=[]))
        audit.log(db, user, "gauge_override", "gauge", g.id, number=g.number, reason=reason[:200], use=label[:200])
        return "override"
    if cfg["expired_action"] == "warn":
        return "warn"
    fail(422, f"{why}，不能用於量測；請改用其他量具，或請管理員特准")


def record_use(db: Session, user: User, g: Gauge, *, ref_type: str, ref_id: int, record_type: str, record_id: int, label: str,
               machine_id: int | None, document_id: int | None, status: str, override_reason: str = "") -> None:
    u = db.scalar(select(GaugeUse).where(GaugeUse.gauge_id == g.id, GaugeUse.ref_type == ref_type, GaugeUse.ref_id == ref_id))
    if not u:
        u = GaugeUse(gauge_id=g.id, ref_type=ref_type, ref_id=ref_id)
        db.add(u)
    u.record_type, u.record_id, u.record_label = record_type, record_id, label[:200]
    u.machine_id, u.document_id, u.used_on, u.by_id, u.at = machine_id, document_id, today(), user.id, utcnow()
    if status != "valid" or u.status_at_use == "valid" or not u.status_at_use:
        u.status_at_use = status
        u.override_reason = (override_reason or "").strip()[:2000] if status == "override" else ""


def _load_gauge(db: Session, gid, label: str = "量具") -> Gauge:
    g = db.get(Gauge, gid) if isinstance(gid, int) and not isinstance(gid, bool) else None
    if not g:
        fail(422, f"找不到{label}")
    return g


def sync_inspection(db: Session, user: User, x: Inspection, override_reason: str = "") -> None:
    """檢驗單儲存後：量具帶入名稱、新使用的量具檢查效期、同步使用紀錄（每張檢驗單每支量具一筆）。"""
    existing = {u.gauge_id: u for u in db.scalars(select(GaugeUse).where(GaugeUse.ref_type == "inspection", GaugeUse.ref_id == x.id))}
    used: set[int] = set()
    for it in x.items:
        if not it.gauge_id:
            continue
        g = _load_gauge(db, it.gauge_id)
        if g.kind not in MEASURING:
            fail(422, f"{g.number} 是{KINDS[g.kind]}，不是量具")
        if not it.instrument:
            it.instrument = f"{g.number} {g.name}"[:100]
        if g.id in used:
            continue
        used.add(g.id)
        status = "valid" if g.id in existing else check_use(db, user, g, override_reason, f"檢驗單 {x.number}")
        record_use(db, user, g, ref_type="inspection", ref_id=x.id, record_type="inspection", record_id=x.id,
                   label=f"檢驗單 {x.number}（{x.document.full_number}）", machine_id=None, document_id=x.document_id, status=status,
                   override_reason=override_reason)
    for gid, u in existing.items():
        if gid not in used:
            db.delete(u)
    db.flush()


def on_entry(db: Session, user: User, r: AssemblyRecord, e: AssemblyEntry, gauge_id, override_reason: str = "", label: str = "") -> None:
    """組裝紀錄量測項選量具（含出廠檢驗與精度校正）。"""
    old = e.gauge_id
    if gauge_id in (None, ""):
        if old:
            u = db.scalar(select(GaugeUse).where(GaugeUse.gauge_id == old, GaugeUse.ref_type == "assembly_entry", GaugeUse.ref_id == e.id))
            if u:
                db.delete(u)
        e.gauge_id = None
        return
    g = _load_gauge(db, gauge_id)
    if g.kind not in MEASURING:
        fail(422, f"{g.number} 是{KINDS[g.kind]}，不是量具")
    status = "valid" if old == g.id else check_use(db, user, g, override_reason, f"{r.number} {label}")
    if old and old != g.id:
        u = db.scalar(select(GaugeUse).where(GaugeUse.gauge_id == old, GaugeUse.ref_type == "assembly_entry", GaugeUse.ref_id == e.id))
        if u:
            db.delete(u)
    e.gauge_id = g.id
    db.flush()
    record_use(db, user, g, ref_type="assembly_entry", ref_id=e.id, record_type="assembly_record", record_id=r.id,
               label=f"{r.number} {label}".strip(), machine_id=r.machine_id, document_id=r.document_id, status=status,
               override_reason=override_reason)


# ---------------------------------------------------------------- 主檔


def _opts():
    return (selectinload(Gauge.owner), selectinload(Gauge.borrowed_by), selectinload(Gauge.document))


def load(db: Session, gid: int) -> Gauge:
    g = db.scalar(select(Gauge).where(Gauge.id == gid).options(
        *_opts(), selectinload(Gauge.created_by),
        selectinload(Gauge.events).selectinload(GaugeEvent.by), selectinload(Gauge.events).selectinload(GaugeEvent.vendor),
        selectinload(Gauge.events).selectinload(GaugeEvent.user)))
    if not g:
        fail(404, "找不到量具")
    return g


def by_number(db: Session, number: str) -> Gauge | None:
    n = (number or "").strip()
    return db.scalar(select(Gauge).where(func.upper(Gauge.number) == n.upper())) if n else None


NUMBER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,31}$")


def _next_number(db: Session) -> str:
    n = 0
    for (num,) in db.execute(select(Gauge.number).where(Gauge.number.like("GA-%"))):
        m = re.fullmatch(r"GA-(\d+)", num)
        if m:
            n = max(n, int(m.group(1)))
    return f"GA-{n + 1:04d}"


def _apply(db: Session, g: Gauge, data: dict) -> None:
    if "number" in data and data["number"] not in (None, ""):
        num = str(data["number"]).strip().upper()
        if not NUMBER_RE.match(num):
            fail(422, "編號只能用英數字與 . _ / -，最多 32 字")
        other = by_number(db, num)
        if other and other.id != g.id:
            fail(409, f"編號 {num} 已經有人用了")
        g.number = num
    if "kind" in data:
        if data["kind"] not in KINDS:
            fail(422, "種類只能是量具、儀器、治具或檢具")
        g.kind = data["kind"]
    if "name" in data:
        g.name = str(data["name"] or "").strip()[:200]
    for k, n in (("spec", 200), ("maker", 100), ("model_no", 100), ("serial_no", 100), ("location", 100)):
        if k in data:
            setattr(g, k, str(data[k] or "").strip()[:n])
    if "notes" in data:
        g.notes = str(data["notes"] or "").strip()[:4000]
    if "owner_id" in data:
        if data["owner_id"] in (None, ""):
            g.owner_id = None
        else:
            u = db.get(User, data["owner_id"]) if isinstance(data["owner_id"], int) else None
            if not u or not u.is_active:
                fail(422, "找不到保管人")
            g.owner_id = u.id
    if "cal_type" in data:
        if data["cal_type"] not in CAL_TYPES:
            fail(422, "校正方式只能是外校、內校或免校正")
        g.cal_type = data["cal_type"]
    if "cal_interval_days" in data:
        g.cal_interval_days = _int(data["cal_interval_days"], "校正週期")
    if "check_interval_days" in data:
        g.check_interval_days = _int(data["check_interval_days"], "點檢週期")
    if "is_standard" in data:
        g.is_standard = bool(data["is_standard"])
    if "next_due_on" in data:  # 建檔時帶入現有證書的到期日
        g.next_due_on = _date(data["next_due_on"], "下次校正")
        g.reminded_on = None
    if "last_cal_on" in data:
        g.last_cal_on = _date(data["last_cal_on"], "上次校正")
        if g.last_cal_on and not g.cal_result:
            g.cal_result = "pass"
    if "next_check_due_on" in data:
        g.next_check_due_on = _date(data["next_check_due_on"], "下次點檢")
    if "document_id" in data:
        if data["document_id"] in (None, ""):
            g.document_id, g.revision = None, ""
        else:
            d = db.scalar(select(Document).where(Document.id == data["document_id"]).options(selectinload(Document.versions))) \
                if isinstance(data["document_id"], int) else None
            if not d:
                fail(422, "找不到對應文件")
            if g.document_id != d.id:
                lv = d.latest_released_version
                g.revision = lv.revision if lv else ""
            g.document_id = d.id
    if "revision" in data and data["revision"] not in (None, ""):
        g.revision = str(data["revision"]).strip()[:16]
    if g.kind not in MEASURING:
        g.cal_type = "none"


def create(db: Session, user: User, data: dict) -> Gauge:
    _check_editor(user)
    data = dict(data or {})
    if not str(data.get("name") or "").strip():
        fail(422, "請填寫名稱")
    kind = data.get("kind") or "gauge"
    data.setdefault("cal_type", "external" if kind in MEASURING else "none")
    if kind in MEASURING and data["cal_type"] != "none" and not data.get("cal_interval_days"):
        data["cal_interval_days"] = 365
    g = Gauge(number="", name="", kind=kind, created_by_id=user.id, owner_id=user.id)
    _apply(db, g, data)
    if not g.number:
        g.number = _next_number(db)
    db.add(g)
    db.flush()
    _event(db, g, user, "status", note="建檔")
    audit.log(db, user, "gauge_create", "gauge", g.id, number=g.number, kind=g.kind)
    return g


def update(db: Session, user: User, g: Gauge, data: dict) -> Gauge:
    _check_editor(user)
    if g.status == "scrapped":
        fail(409, "已報廢的量具不能修改")
    _apply(db, g, data or {})
    db.flush()
    audit.log(db, user, "gauge_update", "gauge", g.id, number=g.number, fields=sorted((data or {}).keys()))
    return g


def _event(db: Session, g: Gauge, user: User | None, kind: str, **kw) -> GaugeEvent:
    e = GaugeEvent(gauge_id=g.id, kind=kind, on_date=kw.pop("on_date", None) or today(), by_id=user.id if user else None,
                   points=kw.pop("points", []), standard_ids=kw.pop("standard_ids", []), **kw)
    db.add(e)
    return e


def set_status(db: Session, user: User, g: Gauge, status: str, note: str) -> Gauge:
    _check_editor(user)
    if status not in ("active", "out_of_service", "scrapped"):
        fail(422, "狀態只能改成可用、停用或報廢")
    if g.status == "scrapped":
        fail(409, "已報廢的量具不能再改狀態")
    note = (note or "").strip()
    if status in ("out_of_service", "scrapped") and not note:
        fail(422, "停用或報廢請填寫原因")
    if status == "active" and g.status == "calibrating":
        fail(409, "送校中的量具請登錄校正結果")
    if g.borrowed_by_id and status != "active":
        fail(409, "量具借出中，請先歸還")
    old = g.status
    g.status, g.status_note = status, note[:2000] if status != "active" else ""
    _event(db, g, user, "status", note=f"{STATUS[old]} → {STATUS[status]}" + (f"：{note}" if note else ""))
    db.flush()
    audit.log(db, user, "gauge_status", "gauge", g.id, number=g.number, status=status, note=note[:200])
    return g


# ---------------------------------------------------------------- 校正


def send_out(db: Session, user: User, g: Gauge, data: dict) -> Gauge:
    _check_editor(user)
    if g.kind not in MEASURING or g.cal_type == "none":
        fail(409, "這支不需要校正")
    if g.status not in ("active", "out_of_service"):
        fail(409, f"目前{STATUS[g.status]}，不能送校")
    if g.borrowed_by_id:
        fail(409, "量具借出中，請先歸還")
    v = db.get(Vendor, data.get("vendor_id")) if isinstance(data.get("vendor_id"), int) else None
    if data.get("vendor_id") and not v:
        fail(422, "找不到校正機構")
    g.status = "calibrating"
    _event(db, g, user, "cal_send", cal_type="external", vendor_id=v.id if v else None, note=str(data.get("note") or "").strip()[:2000])
    db.flush()
    audit.log(db, user, "gauge_send", "gauge", g.id, number=g.number, vendor=v.name if v else None)
    return g


def _judge_points(points) -> tuple[list[dict], bool]:
    if not isinstance(points, list) or not points or len(points) > 50:
        fail(422, "內校請輸入 1～50 個量測點")
    out, ok = [], True
    for i, p in enumerate(points):
        p = p or {}
        label = f"第 {i + 1} 點"
        nominal = _num(p.get("nominal"), f"{label}標稱值")
        measured = _num(p.get("measured"), f"{label}實測值")
        tol = _num(p.get("tol"), f"{label}允差")
        if nominal is None or measured is None or tol is None or tol < 0:
            fail(422, f"{label}請填寫標稱值、實測值與允差")
        err = round(measured - nominal, 6)
        good = abs(err) <= tol + 1e-12
        ok = ok and good
        out.append({"label": str(p.get("label") or "").strip()[:50] or f"{nominal:g}", "nominal": nominal, "measured": measured, "tol": tol,
                    "error": err, "result": "pass" if good else "fail"})
    return out, ok


def calibrate(db: Session, user: User, g: Gauge, data: dict) -> GaugeEvent:
    """登錄校正結果（外校收回或內校）。"""
    _check_editor(user)
    if g.kind not in MEASURING or g.cal_type == "none":
        fail(409, "這支不需要校正")
    if g.status == "scrapped":
        fail(409, "已報廢")
    if g.borrowed_by_id:
        fail(409, "量具借出中，請先歸還")
    cal_type = data.get("cal_type") or g.cal_type
    if cal_type not in ("external", "internal"):
        fail(422, "校正方式只能是外校或內校")
    on = _date(data.get("on_date"), "校正") or today()
    if on > today():
        fail(422, "校正日不能是未來")
    kw: dict = {"cal_type": cal_type, "on_date": on, "note": str(data.get("note") or "").strip()[:2000]}
    if cal_type == "external":
        result = data.get("result")
        if result not in RESULTS:
            fail(422, "請選擇校正結果")
        v = db.get(Vendor, data.get("vendor_id")) if isinstance(data.get("vendor_id"), int) else None
        if data.get("vendor_id") and not v:
            fail(422, "找不到校正機構")
        if not v:
            last_send = next((e for e in reversed(g.events) if e.kind == "cal_send"), None)
            v = last_send.vendor if last_send else None
        kw.update(vendor_id=v.id if v else None, cert_no=str(data.get("cert_no") or "").strip()[:64], cost=_num(data.get("cost"), "費用"))
    else:
        ids = data.get("standard_ids") or []
        if not isinstance(ids, list) or not ids:
            fail(422, "內校請選擇使用的標準件")
        stds = []
        for sid in ids:
            s = _load_gauge(db, sid, "標準件")
            if not s.is_standard:
                fail(422, f"{s.number} 不是標準件")
            if s.id == g.id:
                fail(422, "不能用自己當標準件")
            state, why = validity(s, on, 0)
            if state == "invalid":
                fail(422, f"標準件{why}，不能用來校正")
            stds.append(s.id)
        points, ok = _judge_points(data.get("points"))
        result = "pass" if ok else "fail"
        kw.update(points=points, standard_ids=stds)
    e = _event(db, g, user, "calibration", result=result, **kw)
    g.last_cal_on = on
    if result == "fail":
        g.cal_result, g.status = "fail", "out_of_service"
        g.status_note = f"{on.isoformat()} 校正不合格"
    else:
        g.cal_result, g.status, g.status_note = "pass", "active", ""
        g.next_due_on = on + timedelta(days=g.cal_interval_days or 365)
        g.reminded_on = None
    db.flush()
    audit.log(db, user, "gauge_calibrate", "gauge", g.id, number=g.number, cal_type=cal_type, result=result, on=on.isoformat())
    if result == "fail":
        aff = affected(db, g)
        to = _managers(db) + [g.owner]
        notify(db, to, f"量具校正不合格：{g.number}", f"{g.name}，{on.isoformat()} 校正不合格，可能影響 {len(aff)} 筆量測紀錄，請評估。",
               f"/gauges/{g.id}", exclude=user)
    return e


def add_cert(db: Session, user: User, g: Gauge, eid: int, data: bytes, filename: str, ctype: str) -> GaugeEvent:
    from app.storage import get_storage

    _check_editor(user)
    e = next((e for e in g.events if e.id == eid and e.kind == "calibration"), None)
    if not e:
        fail(404, "找不到這筆校正紀錄")
    if not data:
        fail(422, "檔案是空的")
    if len(data) > MAX_CERT:
        fail(413, "證書不能超過 20 MB")
    name = (filename or "cert.pdf").replace("/", "_").replace("\\", "_")[-200:]
    ext = name.rsplit(".", 1)[-1][:8].lower() if "." in name else "pdf"
    key = f"gauges/{g.id}/{uuid.uuid4().hex[:16]}.{ext}"
    get_storage().put_bytes(key, data, ctype or "application/pdf")
    e.cert_key, e.cert_name = key, name
    db.flush()
    return e


def affected(db: Session, g: Gauge) -> list[dict]:
    """最近一次不合格校正之前、上一次合格校正之後（含當天）用這支量具的紀錄。"""
    cals = [e for e in g.events if e.kind == "calibration"]
    bad = next((e for e in reversed(cals) if e.result == "fail"), None)
    if not bad:
        return []
    good = next((e for e in reversed(cals) if e.id < bad.id and e.result != "fail"), None)
    since = good.on_date if good else None
    stmt = select(GaugeUse).where(GaugeUse.gauge_id == g.id, GaugeUse.used_on <= bad.on_date).options(
        selectinload(GaugeUse.machine), selectinload(GaugeUse.document)).order_by(GaugeUse.used_on, GaugeUse.id)
    if since:
        stmt = stmt.where(GaugeUse.used_on >= since)
    out, seen = [], set()
    for u in db.scalars(stmt):
        k = (u.record_type, u.record_id)
        if k in seen:
            continue
        seen.add(k)
        out.append(use_out(u))
    return out


def use_out(u: GaugeUse) -> dict:
    link = {"inspection": f"/inspections/{u.record_id}", "assembly_record": f"/assembly/records/{u.record_id}"}.get(u.record_type)
    return {"id": u.id, "record_type": u.record_type, "record_id": u.record_id, "label": u.record_label, "link": link,
            "machine": {"id": u.machine.id, "serial": u.machine.serial} if u.machine else None,
            "document": f"{u.document.full_number} {u.document.title}" if u.document else "", "used_on": _d(u.used_on),
            "status": u.status_at_use, "override_reason": u.override_reason}


def quality_draft(db: Session, gid: int) -> tuple[dict, dict]:
    """品質異常單來源：校正不合格的量具。"""
    g = load(db, gid)
    if g.cal_result != "fail":
        fail(422, "只有校正不合格的量具可以開品質異常單")
    bad = next((e for e in reversed(g.events) if e.kind == "calibration" and e.result == "fail"), None)
    aff = affected(db, g)
    pts = [p for p in (bad.points or []) if p.get("result") == "fail"] if bad else []
    when = f"{bad.on_date.isoformat()} {CAL_TYPES.get(bad.cal_type, '')}" if bad else ""
    lines = [f"量具 {g.number} {g.name}（{g.spec}）於 {when}校正不合格"]
    lines += [f"- {p['label']}：標稱 {p['nominal']:g}，實測 {p['measured']:g}，誤差 {p['error']:+g}，允差 ±{p['tol']:g}" for p in pts]
    if bad and bad.note:
        lines.append(f"說明：{bad.note}")
    lines.append(f"\n可能受影響的量測紀錄（{len(aff)} 筆）：")
    lines += [f"- {a['used_on']} {a['label']}" + (f"（機台 {a['machine']['serial']}）" if a["machine"] else "") for a in aff[:100]]
    machines = {a["machine"]["id"] for a in aff if a["machine"]}
    return ({"title": f"量具校正不合格：{g.number} {g.name}", "description": "\n".join(lines), "category": "dimension",
             "responsibility": "internal", "machine_id": next(iter(machines)) if len(machines) == 1 else None},
            {"type": "gauge", "id": g.id, "label": g.number, "files": []})


# ---------------------------------------------------------------- 治具點檢與改版確認


def record_check(db: Session, user: User, g: Gauge, data: dict, photo: bytes | None = None) -> GaugeEvent:
    _check_editor(user)
    if g.status == "scrapped":
        fail(409, "已報廢")
    result = data.get("result")
    if result not in ("pass", "fail", "adjusted"):
        fail(422, "請選擇點檢結果")
    on = _date(data.get("on_date"), "點檢") or today()
    note = str(data.get("note") or "").strip()[:2000]
    if result == "fail" and not note:
        fail(422, "點檢不合格請說明狀況")
    key = ""
    if photo:
        from app.services.field_reports import process_photo
        from app.storage import get_storage

        jpg, _, _ = process_photo(photo)
        key = f"gauges/{g.id}/{uuid.uuid4().hex[:16]}.jpg"
        get_storage().put_bytes(key, jpg, "image/jpeg")
    e = _event(db, g, user, "check", result=result, on_date=on, note=note, photo_key=key)
    g.last_check_on = on
    if g.check_interval_days:
        g.next_check_due_on = on + timedelta(days=g.check_interval_days)
    if result == "fail":
        g.status, g.status_note = "out_of_service", f"{on.isoformat()} 點檢不合格：{note}"[:2000]
    g.reminded_on = None
    db.flush()
    audit.log(db, user, "gauge_check", "gauge", g.id, number=g.number, result=result)
    return e


def on_released(db: Session, doc: Document, user: User) -> None:
    """文件發行新版：對應的治具、檢具標記待確認並通知保管人。"""
    lv = doc.latest_released_version
    if not lv:
        return
    gs = db.scalars(select(Gauge).where(Gauge.document_id == doc.id, Gauge.status != "scrapped").options(selectinload(Gauge.owner))).all()
    for g in gs:
        if g.revision and g.revision != lv.revision:
            g.needs_review = True
            g.review_note = f"{doc.full_number} 已發行 {lv.revision} 版（治具依 {g.revision} 版製作）"
            _event(db, g, user, "review", note=g.review_note)
            notify(db, [g.owner] + _managers(db), f"圖面改版，請確認治具 {g.number}", g.review_note, f"/gauges/{g.id}", exclude=user)
    db.flush()


def confirm_review(db: Session, user: User, g: Gauge, data: dict) -> Gauge:
    _check_editor(user)
    if not g.needs_review:
        fail(409, "這支治具不需要確認")
    action = data.get("action")
    note = str(data.get("note") or "").strip()
    if action not in ("still_ok", "modified", "out_of_service"):
        fail(422, "請選擇確認結果")
    if not note:
        fail(422, "請說明確認內容")
    d = db.scalar(select(Document).where(Document.id == g.document_id).options(selectinload(Document.versions))) if g.document_id else None
    lv = d.latest_released_version if d else None
    g.needs_review, g.review_note = False, ""
    if action == "out_of_service":
        g.status, g.status_note = "out_of_service", note[:2000]
    elif lv:
        g.revision = lv.revision
    label = {"still_ok": "不受影響，沿用", "modified": "已修改治具", "out_of_service": "停用"}[action]
    _event(db, g, user, "review", result="pass" if action != "out_of_service" else "fail", note=f"{label}：{note}"[:2000])
    db.flush()
    audit.log(db, user, "gauge_review", "gauge", g.id, number=g.number, result=action)
    return g


# ---------------------------------------------------------------- 借用與領還


def borrow(db: Session, user: User, g: Gauge, data: dict) -> Gauge:
    if g.borrowed_by_id:
        fail(409, f"已被 {_name(g.borrowed_by)} 借走")
    if g.status != "active":
        fail(409, f"目前{STATUS[g.status]}，不能借用")
    who = user
    if data.get("user_id") and data["user_id"] != user.id:
        if not _is_editor(user):
            fail(403, "只有工程師以上可以代別人登記借用")
        who = db.get(User, data["user_id"]) if isinstance(data["user_id"], int) else None
        if not who or not who.is_active:
            fail(422, "找不到借用人")
    due = _date(data.get("due_back_on"), "預計歸還") or today() + timedelta(days=get_config(db)["borrow_days"])
    if due < today():
        fail(422, "預計歸還日不能早於今天")
    g.borrowed_by_id, g.borrowed_at, g.due_back_on = who.id, utcnow(), due
    g.borrow_note, g.overdue_notified_on = str(data.get("note") or "").strip()[:255], None
    _event(db, g, user, "borrow", user_id=who.id, note=f"預計 {due.isoformat()} 歸還" + (f"；{g.borrow_note}" if g.borrow_note else ""))
    db.flush()
    audit.log(db, user, "gauge_borrow", "gauge", g.id, number=g.number, borrower=who.username, due=due.isoformat())
    return g


def give_back(db: Session, user: User, g: Gauge, data: dict | None = None) -> Gauge:
    if not g.borrowed_by_id:
        fail(409, "沒有借出")
    if g.borrowed_by_id != user.id and not _is_editor(user):
        fail(403, "只有借用人或工程師以上可以登記歸還")
    note = str((data or {}).get("note") or "").strip()[:500]
    who = g.borrowed_by_id
    g.borrowed_by_id = g.borrowed_at = g.due_back_on = g.overdue_notified_on = None
    g.borrow_note = ""
    _event(db, g, user, "return", user_id=who, note=note)
    db.flush()
    audit.log(db, user, "gauge_return", "gauge", g.id, number=g.number)
    return g


# ---------------------------------------------------------------- 輸出


def brief(g: Gauge, on: date, soon: int) -> dict:
    state, why = validity(g, on, soon)
    d = due_date(g)
    return {
        "id": g.id, "number": g.number, "kind": g.kind, "kind_label": KINDS[g.kind], "name": g.name, "spec": g.spec,
        "maker": g.maker, "model_no": g.model_no, "serial_no": g.serial_no, "location": g.location,
        "owner": {"id": g.owner.id, "name": _name(g.owner)} if g.owner else None,
        "status": g.status, "status_label": STATUS[g.status], "cal_type": g.cal_type, "cal_type_label": CAL_TYPES[g.cal_type],
        "cal_interval_days": g.cal_interval_days, "last_cal_on": _d(g.last_cal_on), "next_due_on": _d(g.next_due_on),
        "check_interval_days": g.check_interval_days, "last_check_on": _d(g.last_check_on), "next_check_due_on": _d(g.next_check_due_on),
        "due_on": _d(d), "days_left": (d - on).days if d else None, "cal_result": g.cal_result,
        "validity": state, "validity_label": VALIDITY[state], "validity_reason": why,
        "document": {"id": g.document.id, "full_number": g.document.full_number, "title": g.document.title} if g.document else None,
        "revision": g.revision, "needs_review": g.needs_review, "is_standard": g.is_standard,
        "borrowed_by": {"id": g.borrowed_by.id, "name": _name(g.borrowed_by)} if g.borrowed_by else None,
        "borrowed_at": _iso(g.borrowed_at), "due_back_on": _d(g.due_back_on),
        "borrow_overdue": bool(g.due_back_on and g.due_back_on < on),
    }


def event_out(e: GaugeEvent) -> dict:
    return {"id": e.id, "kind": e.kind, "kind_label": EVENTS.get(e.kind, e.kind), "on_date": _d(e.on_date), "result": e.result,
            "result_label": RESULTS.get(e.result, ""), "cal_type": e.cal_type, "cal_type_label": CAL_TYPES.get(e.cal_type, ""),
            "vendor": e.vendor.name if e.vendor else "", "cert_no": e.cert_no,
            "cert_url": f"/api/gauges/events/{e.id}/cert" if e.cert_key else None, "cert_name": e.cert_name, "cost": e.cost,
            "points": e.points or [], "standard_ids": e.standard_ids or [],
            "photo_url": f"/api/gauges/events/{e.id}/photo" if e.photo_key else None,
            "user": _name(e.user), "note": e.note, "by": _name(e.by), "at": _iso(e.created_at)}


def detail(db: Session, g: Gauge, user: User) -> dict:
    cfg = get_config(db)
    on = today()
    stds = {s.id: s for s in db.scalars(select(Gauge).where(Gauge.id.in_({i for e in g.events for i in (e.standard_ids or [])})))}
    events = [event_out(e) for e in reversed(g.events)]
    for e in events:
        e["standards"] = [f"{stds[i].number} {stds[i].name}" for i in e["standard_ids"] if i in stds]
    uses = db.scalars(select(GaugeUse).where(GaugeUse.gauge_id == g.id).options(selectinload(GaugeUse.machine), selectinload(GaugeUse.document))
                      .order_by(GaugeUse.used_on.desc(), GaugeUse.id.desc()).limit(200)).all()
    return {**brief(g, on, cfg["due_soon_days"]), "status_note": g.status_note, "review_note": g.review_note, "notes": g.notes,
            "borrow_note": g.borrow_note, "created_by": _name(g.created_by), "created_at": _iso(g.created_at),
            "events": events, "uses": [use_out(u) for u in uses], "affected": affected(db, g) if g.cal_result == "fail" else [],
            "can_edit": _is_editor(user), "can_borrow": g.status == "active" and not g.borrowed_by_id,
            "can_return": bool(g.borrowed_by_id) and (g.borrowed_by_id == user.id or _is_editor(user)),
            "expired_action": cfg["expired_action"]}


def search(db: Session, *, kind: str | None = None, status: str | None = None, due: str | None = None, borrowed: bool = False,
           owner_id: int | None = None, q: str = "", usable: bool = False, standard: bool = False, document_id: int | None = None) -> list[dict]:
    cfg = get_config(db)
    on = today()
    stmt = select(Gauge).options(*_opts()).order_by(Gauge.number)
    if kind == "measuring":
        stmt = stmt.where(Gauge.kind.in_(MEASURING))
    elif kind == "tooling":
        stmt = stmt.where(Gauge.kind.not_in(MEASURING))
    elif kind:
        stmt = stmt.where(Gauge.kind == kind)
    if status:
        stmt = stmt.where(Gauge.status == status)
    elif not usable:
        stmt = stmt.where(Gauge.status != "scrapped")
    if borrowed:
        stmt = stmt.where(Gauge.borrowed_by_id.is_not(None))
    if owner_id:
        stmt = stmt.where(Gauge.owner_id == owner_id)
    if standard:
        stmt = stmt.where(Gauge.is_standard.is_(True))
    if document_id:
        stmt = stmt.where(Gauge.document_id == document_id)
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(Gauge.number.ilike(like) | Gauge.name.ilike(like) | Gauge.spec.ilike(like) | Gauge.serial_no.ilike(like)
                          | Gauge.location.ilike(like))
    rows = [brief(g, on, cfg["due_soon_days"]) for g in db.scalars(stmt)]
    if usable:
        rows = [r for r in rows if r["status"] != "scrapped"]
    if due == "soon":
        rows = [r for r in rows if r["validity"] == "due_soon"]
    elif due == "invalid":
        rows = [r for r in rows if r["validity"] == "invalid" and r["status"] != "scrapped"]
    elif due == "attention":
        rows = [r for r in rows if r["validity"] != "valid" and r["status"] != "scrapped"]
    return rows


def calendar(db: Session, month: str) -> list[dict]:
    """某月份到期的校正與點檢（含已過期未處理的）。"""
    try:
        y, m = (int(x) for x in month.split("-"))
        start = date(y, m, 1)
    except (ValueError, AttributeError):
        fail(422, "月份格式要是 YYYY-MM")
    end = date(y + (m == 12), m % 12 + 1, 1)
    cfg = get_config(db)
    on = today()
    rows = []
    for g in db.scalars(select(Gauge).where(Gauge.status.not_in(("scrapped",))).options(*_opts())):
        d = due_date(g)
        if d and (start <= d < end or (d < start and start <= on < end)):
            rows.append(brief(g, on, cfg["due_soon_days"]))
    rows.sort(key=lambda r: r["due_on"])
    return rows


COLUMNS = [("number", "編號", 14), ("name", "名稱", 22), ("kind", "種類", 8), ("spec", "規格", 20), ("maker", "廠牌", 12),
           ("model_no", "型號", 12), ("serial_no", "序號", 14), ("location", "位置", 12), ("owner", "保管人", 10),
           ("cal_type", "校正方式", 9), ("cal_interval_days", "校正週期（天）", 10), ("last_cal_on", "上次校正", 12),
           ("next_due_on", "下次校正", 12), ("check_interval_days", "點檢週期（天）", 10), ("next_check_due_on", "下次點檢", 12),
           ("document", "對應圖號", 16), ("revision", "版次", 6), ("is_standard", "標準件", 6), ("status", "狀態", 8)]


def export_excel(db: Session) -> bytes:
    from openpyxl import Workbook

    from app.services.ecn_effectivity import _sheet

    rows = search(db, usable=True)
    wb = Workbook()
    out = []
    for r in rows:
        v = {**r, "kind": r["kind_label"], "owner": r["owner"]["name"] if r["owner"] else "", "cal_type": r["cal_type_label"],
             "document": r["document"]["full_number"] if r["document"] else "", "is_standard": "是" if r["is_standard"] else "",
             "status": r["status_label"]}
        out.append([v.get(k) if v.get(k) is not None else "" for k, _, _ in COLUMNS])
    _sheet(wb, "量具與治具", [h for _, h, _ in COLUMNS], out, [w for _, _, w in COLUMNS], first=True)
    ev = db.scalars(select(GaugeEvent).where(GaugeEvent.kind.in_(("calibration", "check"))).options(
        selectinload(GaugeEvent.gauge), selectinload(GaugeEvent.vendor), selectinload(GaugeEvent.by)).order_by(GaugeEvent.on_date.desc())).all()
    _sheet(wb, "校正與點檢紀錄", ["編號", "名稱", "日期", "項目", "方式", "結果", "機構", "證書號碼", "費用", "說明", "登錄人"], [
        [e.gauge.number, e.gauge.name, _d(e.on_date), EVENTS[e.kind], CAL_TYPES.get(e.cal_type, ""), RESULTS.get(e.result, ""),
         e.vendor.name if e.vendor else "", e.cert_no, e.cost if e.cost is not None else "", e.note, _name(e.by)] for e in ev],
        [14, 22, 12, 8, 8, 10, 18, 16, 10, 30, 10])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


IMPORT_KEYS = {h: k for k, h, _ in COLUMNS}
KIND_BY_LABEL = {v: k for k, v in KINDS.items()} | {k: k for k in KINDS}
CAL_BY_LABEL = {v: k for k, v in CAL_TYPES.items()} | {k: k for k in CAL_TYPES}


def import_excel(db: Session, user: User, data: bytes, apply: bool = False) -> dict:
    """匯入量具清冊（第一張工作表，第一列為標題，欄名同匯出）。依編號新增或更新；apply=False 只檢查。"""
    from openpyxl import load_workbook

    _check_editor(user)
    try:
        ws = load_workbook(io.BytesIO(data), read_only=True, data_only=True).worksheets[0]
    except Exception:  # 不是 Excel 檔
        fail(422, "無法讀取 Excel 檔")
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        fail(422, "檔案是空的")
    head = [IMPORT_KEYS.get(str(h or "").strip()) for h in rows[0]]
    if "name" not in head:
        fail(422, "第一列要有「名稱」欄")
    users = {(_name(u)): u.id for u in db.scalars(select(User).where(User.is_active.is_(True)))}
    result = {"created": 0, "updated": 0, "errors": [], "rows": len(rows) - 1}
    for i, raw in enumerate(rows[1:], start=2):
        rec = {k: v for k, v in zip(head, raw) if k}
        if not any(v not in (None, "") for v in rec.values()):
            result["rows"] -= 1
            continue
        try:
            body: dict = {}
            for k in ("number", "name", "spec", "maker", "model_no", "serial_no", "location", "revision"):
                if rec.get(k) not in (None, ""):
                    body[k] = str(rec[k]).strip()
            if rec.get("kind"):
                body["kind"] = KIND_BY_LABEL.get(str(rec["kind"]).strip()) or fail(422, f"種類「{rec['kind']}」不正確")
            if rec.get("cal_type"):
                body["cal_type"] = CAL_BY_LABEL.get(str(rec["cal_type"]).strip()) or fail(422, f"校正方式「{rec['cal_type']}」不正確")
            for k in ("cal_interval_days", "check_interval_days"):
                if rec.get(k) not in (None, ""):
                    body[k] = int(float(rec[k]))
            for k in ("last_cal_on", "next_due_on", "next_check_due_on"):
                v = rec.get(k)
                if v not in (None, ""):
                    body[k] = v.date().isoformat() if isinstance(v, datetime) else str(v)[:10]
            if rec.get("owner"):
                uid = users.get(str(rec["owner"]).strip())
                if not uid:
                    fail(422, f"找不到保管人「{rec['owner']}」")
                body["owner_id"] = uid
            if rec.get("document"):
                from app.services.shop import _docs_by_number

                found = _docs_by_number(db, str(rec["document"]).strip())
                d = found[0][0] if found else None
                if not d:
                    fail(422, f"找不到圖號「{rec['document']}」")
                body["document_id"] = d.id
            if rec.get("is_standard") not in (None, ""):
                body["is_standard"] = str(rec["is_standard"]).strip() in ("是", "Y", "y", "1", "True", "TRUE")
            g = by_number(db, body["number"]) if body.get("number") else None
            with db.begin_nested() as sp:
                if g:
                    _apply(db, g, body)
                    result["updated"] += 1
                else:
                    if not body.get("name"):
                        fail(422, "請填寫名稱")
                    create(db, user, body)
                    result["created"] += 1
                db.flush()
                if not apply:
                    sp.rollback()
        except VersioningError as e:
            result["errors"].append({"row": i, "message": e.message})
        except (ValueError, TypeError):
            result["errors"].append({"row": i, "message": "週期要是整數"})
    if apply:
        audit.log(db, user, "gauge_import", "gauge", None, created=result["created"], updated=result["updated"], errors=len(result["errors"]))
    return result


def qr_url(g: Gauge) -> str:
    from app.services import qr

    return f"{qr.base_url()}/shop?g={g.number}"


def labels_pdf(db: Session, ids: list[int]) -> bytes:
    """QR 標籤：A4 每頁 3 欄 × 8 列（約 63 × 34 mm）。"""
    from reportlab.graphics import renderPDF
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.shapes import Drawing
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas

    from app.services import watermark

    gs = db.scalars(select(Gauge).where(Gauge.id.in_(ids)).order_by(Gauge.number)).all() if ids else []
    if not gs:
        fail(422, "請選擇要列印的量具")
    font = watermark._font_name(watermark.font_path())
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle("量具標籤")
    W, H = A4
    cols, rows_, lw, lh, mx, my = 3, 8, 63 * mm, 34 * mm, (A4[0] - 3 * 63 * mm) / 2, (A4[1] - 8 * 34 * mm) / 2
    for i, g in enumerate(gs):
        if i and i % (cols * rows_) == 0:
            c.showPage()
        k = i % (cols * rows_)
        x, y = mx + (k % cols) * lw, H - my - (k // cols + 1) * lh
        c.setLineWidth(0.3)
        c.rect(x + 1 * mm, y + 1 * mm, lw - 2 * mm, lh - 2 * mm)
        w = QrCodeWidget(qr_url(g), barLevel="M")
        b = w.getBounds()
        size = 26 * mm
        d = Drawing(size, size, transform=[size / (b[2] - b[0]), 0, 0, size / (b[3] - b[1]), 0, 0])
        d.add(w)
        renderPDF.draw(d, c, x + 3 * mm, y + 4 * mm)
        tx = x + 31 * mm
        c.setFont(font, 10)
        c.drawString(tx, y + lh - 9 * mm, g.number)
        c.setFont(font, 7.5)
        c.drawString(tx, y + lh - 14 * mm, g.name[:16])
        if g.spec:
            c.drawString(tx, y + lh - 18 * mm, g.spec[:18])
        d2 = due_date(g)
        label = "下次校正" if g.kind in MEASURING else "下次點檢"
        c.drawString(tx, y + 6 * mm, f"{label} {d2.isoformat() if d2 else '—'}")
    c.save()
    return buf.getvalue()


# ---------------------------------------------------------------- 提醒與待辦


def send_reminders(db: Session, now: date | None = None) -> dict:
    now = now or today()
    cfg = get_config(db)
    mgr = _managers(db, cfg)
    n_due = n_borrow = 0
    for g in db.scalars(select(Gauge).where(Gauge.status.in_(("active",)), Gauge.reminded_on.is_(None)).options(selectinload(Gauge.owner))):
        d = due_date(g)
        if d and (d - now).days <= cfg["due_soon_days"]:
            what = "校正" if g.kind in MEASURING else "點檢"
            title = f"{KINDS[g.kind]}{what}{'已過期' if d < now else '即將到期'}：{g.number}"
            notify(db, [g.owner] + mgr, title, f"{g.name}，{what}到期日 {d.isoformat()}", f"/gauges/{g.id}")
            g.reminded_on = now
            n_due += 1
    for g in db.scalars(select(Gauge).where(Gauge.borrowed_by_id.is_not(None), Gauge.due_back_on < now, Gauge.overdue_notified_on.is_(None))
                        .options(selectinload(Gauge.borrowed_by), selectinload(Gauge.owner))):
        notify(db, [g.borrowed_by, g.owner], f"借用逾期未還：{g.number}", f"{g.name}，預計 {g.due_back_on.isoformat()} 歸還", f"/gauges/{g.id}")
        g.overdue_notified_on = now
        n_borrow += 1
    db.flush()
    return {"gauges_due": n_due, "gauges_borrow_overdue": n_borrow}


def counts_for(db: Session, user: User) -> dict:
    borrowed = db.scalar(select(func.count()).select_from(Gauge).where(Gauge.borrowed_by_id == user.id)) or 0
    due = review = 0
    if _is_editor(user):
        cfg = get_config(db)
        limit = today() + timedelta(days=cfg["due_soon_days"])
        stmt = select(func.count()).select_from(Gauge).where(Gauge.status == "active")
        due = (db.scalar(stmt.where(Gauge.kind.in_(MEASURING), Gauge.cal_type != "none", Gauge.next_due_on <= limit)) or 0) + (
            db.scalar(stmt.where(Gauge.kind.not_in(MEASURING), Gauge.next_check_due_on <= limit)) or 0)
        review = db.scalar(select(func.count()).select_from(Gauge).where(Gauge.needs_review.is_(True), Gauge.status != "scrapped")) or 0
        if cfg["group_id"] and user.role != Role.admin and not any(u.id == user.id for u in _managers(db, cfg)):
            due = review = 0
    return {"gauges_due": due, "gauges_borrowed": borrowed, "fixtures_review": review}


def shop_card(db: Session, g: Gauge, user: User) -> dict:
    cfg = get_config(db)
    return {**brief(g, today(), cfg["due_soon_days"]), "can_borrow": g.status == "active" and not g.borrowed_by_id,
            "can_return": bool(g.borrowed_by_id) and (g.borrowed_by_id == user.id or _is_editor(user))}

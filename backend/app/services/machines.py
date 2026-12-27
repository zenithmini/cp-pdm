"""機台序號履歷（P45）。

- 每台機台登記序號、機種（頂層組立）、客戶、出貨日；出貨時把當時的發行版凍結成實際組態（as-built）
- 接上 ECN 生效點：找出用舊版的機台，依序號或日期判斷「舊版機台」「不符」「無法判斷」
- 已出貨回收改裝的處置替每台舊版機台建立改裝紀錄；改裝完成後更新該機台組態的版次
- 現場回報可以對應到機台；每日提醒不符與逾期未改裝
"""

import io
import re
from collections import defaultdict
from datetime import date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    ChangeNotice,
    ChangeNoticeItem,
    Document,
    FieldReport,
    Machine,
    MachineConfigLine,
    MachineRetrofit,
    Project,
    Role,
    SystemSetting,
    User,
    number_with_revision,
    utcnow,
)
from app.services import audit, bom, model_options, versioning
from app.services.notify import notify
from app.services.versioning import VersioningError

KEY = "machine_settings"
REMINDED_KEY = "machine_retrofit_reminded"
MISMATCH_KEY = "machine_mismatch_notified"
DEFAULTS = {"remind": True, "retrofit_days": 30}

STATUS = {"building": "組裝中", "shipped": "已出貨", "retired": "已報廢／回收"}
RETROFIT = {"pending": "待改裝", "done": "已改裝", "not_needed": "不需改裝"}
CATEGORY = {"old": "舊版機台", "mismatch": "不符", "unknown": "無法判斷", "retrofitted": "已改裝"}
STATUS_ALIAS = {
    "building": "building", "組裝中": "building", "組裝": "building", "生產中": "building",
    "shipped": "shipped", "已出貨": "shipped", "出貨": "shipped",
    "retired": "retired", "已報廢": "retired", "報廢": "retired", "回收": "retired", "已報廢／回收": "retired",
}
IMPORT_HEADERS = {
    "serial": ["序號", "機台序號", "serial", "serial no", "serial_no"],
    "model": ["機種圖號", "機種", "頂層組立", "model"],
    "customer": ["客戶", "customer"],
    "order_no": ["訂單", "訂單號", "訂單編號", "order", "order_no"],
    "site": ["地點", "安裝地點", "site"],
    "built_on": ["組裝日", "組裝完成日", "built_on"],
    "shipped_on": ["出貨日", "shipped_on"],
    "status": ["狀態", "status"],
    "project": ["專案", "專案代號", "project"],
    "note": ["備註", "note"],
    "options": ["選配", "配置", "options"],
}
MAX_IMPORT_ROWS = 1000


def fail(status: int, message: str):
    raise VersioningError(status, message)


def today() -> date:
    from app.services import reports

    return reports.today()


def _tz():
    from app.services import reports

    return reports.tz()


def _iso(v) -> str | None:
    """日期原樣輸出；時間補上時區（SQLite 讀回來沒有時區，存的是 UTC）。"""
    if not v:
        return None
    return bom._aware(v).isoformat() if isinstance(v, datetime) else v.isoformat()


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = dict(row.value) if row else {}
    days = v.get("retrofit_days", DEFAULTS["retrofit_days"])
    try:
        days = max(1, min(365, int(days)))
    except (TypeError, ValueError):
        days = DEFAULTS["retrofit_days"]
    return {"remind": bool(v.get("remind", DEFAULTS["remind"])), "retrofit_days": days}


def save_config(db: Session, value: dict, user: User) -> dict:
    value = value or {}
    try:
        days = int(value.get("retrofit_days", DEFAULTS["retrofit_days"]))
    except (TypeError, ValueError):
        fail(422, "待改裝提醒天數要是整數")
    if not 1 <= days <= 365:
        fail(422, "待改裝提醒天數要在 1～365 天之間")
    cfg = {"remind": bool(value.get("remind", True)), "retrofit_days": days}
    row = db.get(SystemSetting, KEY)
    if row:
        row.value = cfg
    else:
        db.add(SystemSetting(key=KEY, value=cfg))
    audit.log(db, user, "machine_settings", "system", None, **cfg)
    db.flush()
    return cfg


# ---------------------------------------------------------------- 序號比較


_SERIAL = re.compile(r"^(.*?)(\d+)$")


def serial_cmp(a: str, b: str) -> int | None:
    """同前綴的流水號比較：M-2027-9 < M-2027-015。前綴不同或沒有流水號時回傳 None（無法判斷）。"""
    ma, mb = _SERIAL.match((a or "").strip().upper()), _SERIAL.match((b or "").strip().upper())
    if not ma or not mb or ma.group(1) != mb.group(1):
        return None
    x, y = int(ma.group(2)), int(mb.group(2))
    return (x > y) - (x < y)


def _rk(rev: str | None) -> tuple:
    return versioning.revision_key(rev) if rev else (-1,)


# ---------------------------------------------------------------- 載入與權限


def _options():
    return (
        selectinload(Machine.model_document).selectinload(Document.versions),
        selectinload(Machine.project),
        selectinload(Machine.created_by),
        selectinload(Machine.config_lines).selectinload(MachineConfigLine.document).selectinload(Document.versions),
        selectinload(Machine.config_lines).selectinload(MachineConfigLine.part),
        selectinload(Machine.retrofits),
    )


def load(db: Session, machine_id: int) -> Machine:
    m = db.scalar(select(Machine).where(Machine.id == machine_id).options(*_options()))
    if not m:
        fail(404, "找不到機台")
    return m


def by_serial(db: Session, serial: str) -> Machine | None:
    s = (serial or "").strip()
    if not s:
        return None
    m = db.scalar(select(Machine).where(Machine.serial == s))
    if m:
        return m
    from sqlalchemy import func

    return db.scalar(select(Machine).where(func.upper(Machine.serial) == s.upper()))


def _check_editor(user: User) -> None:
    if user.role == Role.viewer:
        fail(403, "檢視者不能修改機台資料")


# ---------------------------------------------------------------- 新增與修改


def _date(v, label: str) -> date | None:
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    text = str(v).strip().replace("/", "-").replace(".", "-")
    try:
        return date.fromisoformat(text[:10]) if len(text) >= 10 else date(*map(int, text.split("-")))
    except (ValueError, TypeError):
        fail(422, f"{label}格式不正確：{v}")


def _model(db: Session, value) -> Document:
    if isinstance(value, int):
        doc = db.get(Document, value)
    else:
        number = str(value or "").strip()
        if not number:
            fail(422, "請指定機種（頂層組立圖號）")
        doc = bom.find_document(db, number)
    if not doc:
        fail(422, f"找不到機種圖號：{value}")
    return doc


def _project(db: Session, value) -> Project | None:
    if value in (None, ""):
        return None
    if isinstance(value, int):
        p = db.get(Project, value)
    else:
        text = str(value).strip()
        p = db.scalar(select(Project).where(Project.code == text)) or db.scalar(select(Project).where(Project.name == text))
    if not p:
        fail(422, f"找不到專案：{value}")
    return p


def _clean(db: Session, data: dict, current: Machine | None = None) -> dict:
    out: dict = {}
    if "serial" in data or current is None:
        serial = str(data.get("serial") or "").strip()
        if not serial:
            fail(422, "請填寫機台序號")
        if len(serial) > 64:
            fail(422, "序號最多 64 字")
        other = by_serial(db, serial)
        if other and (current is None or other.id != current.id):
            fail(409, f"序號 {serial} 已經登記過")
        out["serial"] = serial
    if "model_document_id" in data or "model" in data or current is None:
        out["model_document"] = _model(db, data.get("model_document_id") or data.get("model"))
    if "project_id" in data or "project" in data:
        out["project"] = _project(db, data.get("project_id") if "project_id" in data else data.get("project"))
    for k, n in (("customer", 100), ("order_no", 64), ("site", 200)):
        if k in data and data[k] is not None:
            out[k] = str(data[k]).strip()[:n]
    if "order_no" in out and (current is None or out["order_no"] != current.order_no or current.order_id is None):
        from app.services import sales_orders  # P109：訂單編號等於已登錄的藍單號時自動連結

        out["order"] = sales_orders.by_number(db, out["order_no"])
    if "note" in data and data["note"] is not None:
        out["note"] = str(data["note"]).strip()
    if "doc_lang" in data and data["doc_lang"] is not None:  # P84：出貨文件語言
        lang = str(data["doc_lang"]).strip() or "zh-TW"
        if lang not in ("zh-TW", "en", "zh-CN"):
            fail(422, "出貨文件語言只能是 zh-TW、en、zh-CN")
        out["doc_lang"] = lang
    if "doc_bilingual" in data and data["doc_bilingual"] is not None:
        out["doc_bilingual"] = bool(data["doc_bilingual"])
    if "status" in data and data["status"] not in (None, ""):
        st = STATUS_ALIAS.get(str(data["status"]).strip().lower(), STATUS_ALIAS.get(str(data["status"]).strip()))
        if not st:
            fail(422, f"狀態不正確：{data['status']}（組裝中、已出貨、已報廢）")
        out["status"] = st
    if "built_on" in data:
        out["built_on"] = _date(data["built_on"], "組裝日")
    if "shipped_on" in data:
        out["shipped_on"] = _date(data["shipped_on"], "出貨日")
    status = out.get("status", current.status if current else None)
    shipped_on = out.get("shipped_on", current.shipped_on if current else None)
    built_on = out.get("built_on", current.built_on if current else None)
    if status is None:
        status = out["status"] = "shipped" if shipped_on else "building"
    if status == "shipped" and not shipped_on:
        shipped_on = out["shipped_on"] = today()
    if shipped_on and built_on and shipped_on < built_on:
        fail(422, "出貨日不能早於組裝日")
    if shipped_on and shipped_on > today():
        fail(422, "出貨日不能是未來日期")
    if current and current.config_frozen_at and "model_document" in out and out["model_document"].id != current.model_document_id:
        fail(409, "組態已凍結，不能更換機種；請先由管理員重新凍結")
    _clean_options(db, data, current, out)
    return out


def _clean_options(db: Session, data: dict, current: Machine | None, out: dict) -> None:
    """P48：選配。新機台或換機種時沒給配置就套預設值；給了就檢查規則。"""
    model = out.get("model_document") or (current.model_document if current else None)
    if model is None:
        return
    model_changed = current is None or ("model_document" in out and out["model_document"].id != current.model_document_id)
    if "options" not in data and not model_changed:
        return
    gs = model_options.groups(db, model.id)
    ids = model_options.parse(gs, data.get("options")) if gs else []
    if gs:
        errors = model_options.validate(gs, ids)
        if errors:
            fail(422, "選配不符合規則：" + "；".join(errors))
    if current is None or model_changed or sorted(ids) != sorted(current.options or []) or current.options is None:
        out["options"] = ids
        out["options_snapshot"] = model_options.snapshot(gs, ids)


def create(db: Session, user: User, data: dict, source: str = "web") -> Machine:
    _check_editor(user)
    v = _clean(db, data)
    m = Machine(created_by_id=user.id, **v)
    db.add(m)
    db.flush()
    audit.log(db, user, "machine_create", "machine", m.id, serial=m.serial, model=m.model_document.full_number,
              status=m.status, source=source)
    if m.status == "shipped":
        freeze(db, m, user, auto=True)
    return m


def update(db: Session, m: Machine, user: User, data: dict, source: str = "web") -> Machine:
    _check_editor(user)
    before = {"status": m.status, "shipped_on": _iso(m.shipped_on)}
    v = _clean(db, data, m)
    reason = str(data.get("reason") or "").strip()
    options_changed = "options" in v and sorted(v["options"]) != sorted(m.options or [])
    if options_changed and m.config_frozen_at:
        if user.role != Role.admin:
            fail(403, "組態已凍結的機台只有管理員可以修改配置")
        if not reason:
            fail(422, "修改已凍結機台的配置請寫原因")
    m.ship_warnings = []
    if v.get("status") == "shipped" and m.status != "shipped" and source == "web":
        from app.services import assembly

        m.ship_warnings = assembly.ship_check(db, m, user)  # P75：擋下模式缺組裝紀錄會丟 409
    old_options = model_options.snapshot_text(m.options_snapshot)
    for k, val in v.items():
        setattr(m, k, val)
    db.flush()
    audit.log(db, user, "machine_update", "machine", m.id, serial=m.serial, before=before,
              after={"status": m.status, "shipped_on": _iso(m.shipped_on)}, source=source)
    if options_changed:
        audit.log(db, user, "machine_options", "machine", m.id, serial=m.serial, before=old_options,
                  after=model_options.snapshot_text(m.options_snapshot), reason=reason or None, source=source)
        if m.config_frozen_at:
            freeze(db, m, user, reason=f"修改配置：{reason}")
    if m.status == "shipped" and not m.config_frozen_at:
        freeze(db, m, user, auto=True)
    return m


def set_options(db: Session, m: Machine, user: User, raw, reason: str = "") -> Machine:
    return update(db, m, user, {"options": raw, "reason": reason})


def delete(db: Session, m: Machine, user: User) -> None:
    _check_editor(user)
    if m.status == "shipped" and user.role != Role.admin:
        fail(403, "已出貨的機台只有管理員可以刪除")
    for r in db.scalars(select(FieldReport).where(FieldReport.machine_id == m.id)):
        r.machine_id = None
    audit.log(db, user, "machine_delete", "machine", m.id, serial=m.serial)
    db.delete(m)
    db.flush()


# ---------------------------------------------------------------- 凍結組態


def _as_of(m: Machine) -> datetime:
    """組態取哪個時間點的發行版：已出貨用出貨日當天結束，其他用現在。"""
    now = utcnow()
    if m.shipped_on:
        end = datetime.combine(m.shipped_on + timedelta(days=1), time.min, tzinfo=_tz()) - timedelta(seconds=1)
        return min(end, now)
    return now


def freeze(db: Session, m: Machine, user: User, reason: str = "", auto: bool = False) -> Machine:
    _check_editor(user)
    if m.config_frozen_at and not auto:
        if user.role != Role.admin:
            fail(403, "已凍結的組態只有管理員可以重新凍結")
        if not (reason or "").strip():
            fail(422, "重新凍結請寫原因")
    doc = m.model_document
    db.refresh(doc)
    as_of = _as_of(m)
    top = bom.version_as_of(doc, as_of)
    if not top:
        when = f"出貨日 {m.shipped_on.isoformat()} 當時" if m.shipped_on else "目前"
        fail(409, f"機種 {doc.full_number} {when}還沒有發行版，不能凍結組態")
    tree = bom.expand(db, doc, top, as_of=as_of)
    gs = model_options.groups(db, doc.id)
    ids = list(m.options) if m.options is not None else model_options.defaults(gs)
    nodes = model_options.apply(tree["lines"], gs, ids)
    if m.options is None:
        m.options = ids
    m.options_snapshot = model_options.snapshot(gs, ids)
    previous = len(m.config_lines)
    m.config_lines.clear()
    db.flush()
    lines = [MachineConfigLine(seq=0, level=0, path="", kind="document", document_id=doc.id,
                               number=number_with_revision(doc, top.revision), name=doc.title, revision=top.revision,
                               original_revision=top.revision, quantity=1, total_quantity=1, unit="SET")]
    for i, n in enumerate(bom.iter_nodes(nodes), start=1):
        d, p = n.get("document"), n.get("part")
        rev = n.get("revision") if d else None
        number = n["number"]
        if d and rev:
            child = db.get(Document, d["id"])
            number = number_with_revision(child, rev)
        lines.append(MachineConfigLine(
            seq=i, level=n["level"], path=n["path"][:200], find_no=n["find_no"] or "", kind=n["kind"],
            document_id=d["id"] if d else None, part_id=p["id"] if p else None, number=(number or "")[:64],
            name=(n["name"] or "")[:255], revision=rev, original_revision=rev, quantity=n["quantity"],
            total_quantity=n["total_quantity"], unit=n["unit"] or "PCS"))
    m.config_lines.extend(lines)
    refrozen = m.config_frozen_at is not None
    m.config_frozen_at = utcnow()
    m.config_as_of = as_of
    db.flush()
    audit.log(db, user, "machine_freeze", "machine", m.id, serial=m.serial, model=number_with_revision(doc, top.revision),
              lines=len(lines), options=model_options.snapshot_text(m.options_snapshot) or None, refreeze=refrozen, previous_lines=previous if refrozen else None,
              reason=(reason or "").strip() or None, auto=auto or None)
    for ecn in _ecns_touching(db, [ln.document_id for ln in lines if ln.document_id]):
        sync_retrofits(db, ecn)
    return m


# ---------------------------------------------------------------- 和 ECN 的連結


def _executed_items(db: Session, doc_ids) -> dict[int, list[ChangeNoticeItem]]:
    ids = {i for i in doc_ids if i}
    if not ids:
        return {}
    rows = db.scalars(
        select(ChangeNoticeItem).join(ChangeNotice).where(
            ChangeNotice.executed_at.is_not(None), ChangeNoticeItem.document_id.in_(ids), ChangeNoticeItem.to_version_id.is_not(None))
        .options(selectinload(ChangeNoticeItem.ecn), selectinload(ChangeNoticeItem.to_version),
                 selectinload(ChangeNoticeItem.dispositions))
        .order_by(ChangeNotice.executed_at, ChangeNoticeItem.id)
    ).all()
    out: dict[int, list[ChangeNoticeItem]] = defaultdict(list)
    for it in rows:
        out[it.document_id].append(it)
    return out


def _ecns_touching(db: Session, doc_ids) -> list[ChangeNotice]:
    seen, out = set(), []
    for items in _executed_items(db, doc_ids).values():
        for it in items:
            if it.ecn_id not in seen:
                seen.add(it.ecn_id)
                out.append(it.ecn)
    return out


def _to_rev(it: ChangeNoticeItem) -> str | None:
    return it.to_version.revision if it.to_version else None


def is_old(rev: str | None, it: ChangeNoticeItem) -> bool:
    """機台這一列的版次比 ECN 的新版舊。"""
    to = _to_rev(it)
    return bool(rev and to and _rk(rev) < _rk(to))


def classify(m: Machine, it: ChangeNoticeItem) -> str:
    """用舊版的機台依 ECN 生效方式分類：old 舊版機台、mismatch 不符、unknown 無法判斷。"""
    if it.effectivity == "serial" and it.effective_serial:
        c = serial_cmp(m.serial, it.effective_serial)
        if c is None:
            return "unknown"
        return "mismatch" if c >= 0 else "old"
    if it.effectivity == "date" and it.effective_date:
        ref = m.shipped_on or m.built_on
        if ref is None:
            return "unknown"
        return "mismatch" if ref >= it.effective_date else "old"
    return "old"


def _retrofit_out(r: MachineRetrofit | None) -> dict | None:
    if not r:
        return None
    return {"id": r.id, "status": r.status, "status_label": RETROFIT.get(r.status, r.status), "note": r.note,
            "done_at": _iso(r.done_at), "done_by": (r.done_by.display_name or r.done_by.username) if r.done_by else None,
            "created_at": _iso(r.created_at)}


def _machine_brief(m: Machine) -> dict:
    return {"id": m.id, "serial": m.serial, "customer": m.customer, "status": m.status,
            "status_label": STATUS.get(m.status, m.status), "shipped_on": _iso(m.shipped_on), "built_on": _iso(m.built_on)}


def _item_rows(db: Session, it: ChangeNoticeItem) -> list[dict]:
    """用到這個 ECN 項目文件的機台：用舊版的機台與有改裝紀錄的機台。"""
    if not it.to_version_id:
        return []
    lines = db.execute(
        select(MachineConfigLine, Machine).join(Machine, MachineConfigLine.machine_id == Machine.id)
        .where(MachineConfigLine.document_id == it.document_id, Machine.config_frozen_at.is_not(None))
        .order_by(Machine.serial)
    ).all()
    retrofits = {r.machine_id: r for r in db.scalars(
        select(MachineRetrofit).where(MachineRetrofit.ecn_item_id == it.id).options(selectinload(MachineRetrofit.done_by)))}
    by_machine: dict[int, tuple[Machine, list[str | None]]] = {}
    for ln, m in lines:
        by_machine.setdefault(m.id, (m, []))[1].append(ln.revision)
    rows = []
    for mid, (m, revs) in by_machine.items():
        r = retrofits.get(mid)
        old_revs = [x for x in revs if is_old(x, it)]
        if r and r.status == "done":
            cat = "retrofitted"
        elif old_revs and m.status != "retired":
            cat = classify(m, it)
        elif r:
            cat = classify(m, it)
        else:
            continue
        rev = it.from_revision if cat == "retrofitted" and it.from_revision else (old_revs or revs)[0]
        rows.append({"machine": _machine_brief(m), "revision": rev, "category": cat,
                     "category_label": CATEGORY[cat], "retrofit": _retrofit_out(r)})
    rows.sort(key=lambda x: _serial_sort(x["machine"]["serial"]))
    return rows


def _serial_sort(s: str):
    mm = _SERIAL.match((s or "").upper())
    return (mm.group(1), int(mm.group(2)), s) if mm else (s.upper(), -1, s)


def _shipped_retrofit_qty(it: ChangeNoticeItem) -> float | None:
    rows = [d for d in it.dispositions if d.location == "shipped"]
    return sum(d.qty for d in rows) if rows else None


def _needs_retrofit(it: ChangeNoticeItem) -> bool:
    return any(d.location == "shipped" and d.action == "retrofit" for d in it.dispositions)


def ecn_machines(db: Session, ecn: ChangeNotice) -> dict:
    items = []
    for it in ecn.items:
        rows = _item_rows(db, it)
        counts = {k: sum(r["category"] == k for r in rows) for k in CATEGORY}
        shipped = [r for r in rows if r["machine"]["status"] == "shipped" and r["category"] != "retrofitted"]
        shipped_all = [r for r in rows if r["machine"]["status"] == "shipped"]
        qty = _shipped_retrofit_qty(it)
        warning = None
        if qty is not None and round(qty) != len(shipped_all):
            warning = f"已出貨處置數量 {qty:g}，但實際有 {len(shipped_all)} 台已出貨機台用舊版"
        elif qty is None and shipped:
            warning = f"有 {len(shipped)} 台已出貨機台用舊版，尚未登記已出貨的處置"
        retro = [r["retrofit"] for r in rows if r["retrofit"]]
        items.append({
            "id": it.id,
            "document": {"id": it.document.id, "full_number": it.document.full_number, "title": it.document.title},
            "from_revision": it.from_revision,
            "to_revision": _to_rev(it),
            "effectivity": it.effectivity,
            "effective_serial": it.effective_serial,
            "effective_date": _iso(it.effective_date),
            "rows": rows,
            "counts": counts,
            "shipped_qty": qty,
            "warning": warning,
            "retrofit": {"total": len(retro), "done": sum(r["status"] == "done" for r in retro),
                         "pending": sum(r["status"] == "pending" for r in retro),
                         "not_needed": sum(r["status"] == "not_needed" for r in retro)},
        })
    return {"executed": ecn.executed_at is not None, "items": items,
            "total": sum(len(i["rows"]) for i in items),
            "mismatch": sum(i["counts"]["mismatch"] for i in items),
            "pending": sum(i["retrofit"]["pending"] for i in items)}


def sync_retrofits(db: Session, ecn: ChangeNotice) -> int:
    """有「已出貨／回收改裝」處置的項目：替每台用舊版的已出貨機台建立待改裝紀錄。"""
    if not ecn.executed_at:
        return 0
    created = 0
    for it in ecn.items:
        if not _needs_retrofit(it):
            continue
        for row in _item_rows(db, it):
            if row["retrofit"] or row["category"] == "retrofitted" or row["machine"]["status"] != "shipped":
                continue
            db.add(MachineRetrofit(machine_id=row["machine"]["id"], ecn_item_id=it.id))
            created += 1
    if created:
        db.flush()
    return created


def load_retrofit(db: Session, rid: int) -> MachineRetrofit:
    r = db.get(MachineRetrofit, rid)
    if not r:
        fail(404, "找不到改裝紀錄")
    return r


def set_retrofit(db: Session, r: MachineRetrofit, user: User, status: str, note: str = "") -> MachineRetrofit:
    _check_editor(user)
    if status not in RETROFIT:
        fail(422, "改裝狀態不正確")
    note = (note or "").strip()
    if status == "not_needed" and not note:
        fail(422, "不需改裝請寫原因")
    it, m = r.ecn_item, r.machine
    ecn = it.ecn
    before = r.status
    if status == "done" and before != "done":
        to = _to_rev(it)
        for ln in m.config_lines:
            if ln.document_id == it.document_id and is_old(ln.revision, it):
                ln.revision = to
                ln.number = number_with_revision(it.document, to)[:64]
                ln.replaced_by_ecn_id = ecn.id
    elif before == "done" and status != "done":
        for ln in m.config_lines:
            if ln.document_id == it.document_id and ln.replaced_by_ecn_id == ecn.id:
                ln.revision = it.from_revision or ln.original_revision
                ln.number = number_with_revision(it.document, ln.revision)[:64] if ln.revision else ln.number
                ln.replaced_by_ecn_id = None
    r.status = status
    r.note = note if note or status != "pending" else r.note
    if status in ("done", "not_needed"):
        r.done_at, r.done_by_id = utcnow(), user.id
    else:
        r.done_at, r.done_by_id = None, None
    db.flush()
    audit.log(db, user, "machine_retrofit", "machine", m.id, serial=m.serial, ecn=ecn.number,
              document=it.document.full_number, before=before, after=status, note=note or None)
    if status != before and status != "pending" and ecn.created_by_id != user.id:
        pending = db.scalar(select(MachineRetrofit.id).where(
            MachineRetrofit.ecn_item_id.in_([i.id for i in ecn.items]), MachineRetrofit.status == "pending").limit(1))
        if pending is None:
            notify(db, [ecn.created_by], f"ECN 機台改裝全部完成：{ecn.number}",
                   f"{ecn.title} 的已出貨機台都已改裝或確認不需改裝。", f"/changes/ecn/{ecn.id}", exclude=user)
    return r


# ---------------------------------------------------------------- 輸出


def _released(doc: Document) -> list[str]:
    return [v.revision for v in doc.versions if v.released_at]


def _line_out(ln: MachineConfigLine, ecn_items: dict[int, list[ChangeNoticeItem]]) -> dict:
    o = {
        "id": ln.id, "seq": ln.seq, "level": ln.level, "path": ln.path, "find_no": ln.find_no, "kind": ln.kind,
        "document_id": ln.document_id, "part_id": ln.part_id, "number": ln.number, "name": ln.name,
        "revision": ln.revision, "original_revision": ln.original_revision, "quantity": ln.quantity,
        "total_quantity": ln.total_quantity, "unit": ln.unit,
        "replaced_by_ecn": {"id": ln.replaced_by_ecn.id, "number": ln.replaced_by_ecn.number} if ln.replaced_by_ecn else None,
        "current_revision": None, "lag": 0, "lag_ecns": [],
    }
    if ln.document and ln.revision:
        revs = _released(ln.document)
        o["current_revision"] = revs[-1] if revs else None
        o["lag"] = sum(1 for x in revs if _rk(x) > _rk(ln.revision))
        if o["lag"]:
            o["lag_ecns"] = [{"id": it.ecn.id, "number": it.ecn.number, "title": it.ecn.title, "to_revision": _to_rev(it)}
                             for it in ecn_items.get(ln.document_id, []) if is_old(ln.revision, it)]
    return o


def _machine_ecn_rows(db: Session, m: Machine, ecn_items: dict[int, list[ChangeNoticeItem]]) -> list[dict]:
    retrofits = {r.ecn_item_id: r for r in m.retrofits}
    revs: dict[int, list[str | None]] = defaultdict(list)
    for ln in m.config_lines:
        if ln.document_id:
            revs[ln.document_id].append(ln.revision)
    out = []
    for doc_id, items in ecn_items.items():
        for it in items:
            r = retrofits.get(it.id)
            old = [x for x in revs.get(doc_id, []) if is_old(x, it)]
            if r and r.status == "done":
                cat = "retrofitted"
            elif old or r:
                cat = classify(m, it)
            else:
                continue
            out.append({"ecn": {"id": it.ecn.id, "number": it.ecn.number, "title": it.ecn.title,
                                "executed_at": _iso(it.ecn.executed_at)},
                        "item_id": it.id, "document": {"id": it.document_id, "full_number": it.document.full_number,
                                                       "title": it.document.title},
                        "revision": it.from_revision if cat == "retrofitted" and it.from_revision else (old or revs.get(doc_id) or [None])[0],
                        "to_revision": _to_rev(it),
                        "effectivity_text": _eff_text(it), "category": cat, "category_label": CATEGORY[cat],
                        "retrofit": _retrofit_out(r)})
    out.sort(key=lambda x: x["ecn"]["executed_at"] or "", reverse=True)
    return out


def _eff_text(it: ChangeNoticeItem) -> str:
    from app.services import ecn_effectivity

    return ecn_effectivity.effectivity_text(it)


def machine_out(m: Machine, ecn_items: dict | None = None, retrofits: list | None = None) -> dict:
    lines = [ln for ln in m.config_lines]
    ecn_items = ecn_items or {}
    lag_lines = sum(1 for ln in lines if ln.document and ln.revision and any(_rk(x) > _rk(ln.revision) for x in _released(ln.document)))
    pending = sum(1 for r in (retrofits if retrofits is not None else m.retrofits) if r.status == "pending")
    mismatch = 0
    for ln in lines:
        for it in ecn_items.get(ln.document_id, []) if ln.document_id else []:
            if is_old(ln.revision, it) and classify(m, it) == "mismatch":
                mismatch += 1
    d = m.model_document
    return {
        "id": m.id, "serial": m.serial,
        "model": {"id": d.id, "full_number": d.full_number, "doc_number": d.doc_number, "title": d.title},
        "project": {"id": m.project.id, "code": m.project.code, "name": m.project.name} if m.project else None,
        "customer": m.customer, "order_no": m.order_no, "order_id": m.order_id, "site": m.site,
        "status": m.status, "status_label": STATUS.get(m.status, m.status),
        "built_on": _iso(m.built_on), "shipped_on": _iso(m.shipped_on),
        "config_frozen_at": _iso(m.config_frozen_at), "config_as_of": _iso(m.config_as_of),
        "config_revision": lines[0].revision if lines else None,
        "doc_lang": m.doc_lang or "zh-TW", "doc_bilingual": bool(m.doc_bilingual),
        "note": m.note, "created_by": (m.created_by.display_name or m.created_by.username) if m.created_by else None,
        "created_at": _iso(m.created_at), "updated_at": _iso(m.updated_at),
        "line_count": len(lines), "lag_lines": lag_lines, "pending_retrofits": pending, "mismatch": mismatch,
        "options": m.options or [], "options_snapshot": m.options_snapshot or [],
        "options_text": model_options.snapshot_text(m.options_snapshot),
        "options_label": "、".join(x["name"] for x in m.options_snapshot or []),
    }


def detail(db: Session, m: Machine, user: User) -> dict:
    ecn_items = _executed_items(db, [ln.document_id for ln in m.config_lines])
    reports = db.scalars(select(FieldReport).where(FieldReport.machine_id == m.id).order_by(FieldReport.id.desc())
                         .options(selectinload(FieldReport.document))).all()
    return {
        **machine_out(m, ecn_items),
        "lines": [_line_out(ln, ecn_items) for ln in m.config_lines],
        "ecns": _machine_ecn_rows(db, m, ecn_items),
        "field_reports": [{"id": r.id, "number": r.number, "status": r.status, "category": r.category,
                           "description": r.description[:200], "created_at": _iso(r.created_at),
                           "document": {"id": r.document.id, "doc_number": r.document.doc_number, "title": r.document.title}}
                          for r in reports],
        "can_edit": user.role != Role.viewer,
        "can_refreeze": user.role == Role.admin,
    }


def search(db: Session, q: str = "", status: str | None = None, model_document_id: int | None = None,
           customer: str | None = None, project_id: int | None = None, attention: bool = False,
           option_value_id: int | None = None) -> list[dict]:
    stmt = select(Machine).options(*_options()).order_by(Machine.serial)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(Machine.serial.ilike(like) | Machine.customer.ilike(like) | Machine.order_no.ilike(like))
    if status:
        stmt = stmt.where(Machine.status == status)
    if model_document_id:
        stmt = stmt.where(Machine.model_document_id == model_document_id)
    if customer:
        stmt = stmt.where(Machine.customer == customer)
    if project_id:
        stmt = stmt.where(Machine.project_id == project_id)
    rows = db.scalars(stmt).all()
    if option_value_id:
        rows = [m for m in rows if option_value_id in (m.options or [])]
    ecn_items = _executed_items(db, {ln.document_id for m in rows for ln in m.config_lines})
    out = [machine_out(m, ecn_items) for m in rows]
    out.sort(key=lambda x: _serial_sort(x["serial"]))
    if attention:
        out = [x for x in out if x["mismatch"] or x["pending_retrofits"]]
    return out


def options(db: Session) -> dict:
    rows = db.execute(select(Machine.model_document_id, Machine.customer)).all()
    model_ids = sorted({r[0] for r in rows})
    models = db.scalars(select(Document).where(Document.id.in_(model_ids)).options(selectinload(Document.versions))).all() if model_ids else []
    return {
        "models": [{"id": d.id, "full_number": d.full_number, "title": d.title} for d in models],
        "customers": sorted({r[1] for r in rows if r[1]}),
        "statuses": [{"value": k, "label": v} for k, v in STATUS.items()],
    }


def using(db: Session, document_id: int | None = None, part_id: int | None = None, revision: str | None = None) -> list[dict]:
    if not document_id and not part_id:
        fail(422, "請指定文件或外購件")
    stmt = (select(MachineConfigLine, Machine).join(Machine, MachineConfigLine.machine_id == Machine.id)
            .where(Machine.config_frozen_at.is_not(None)))
    if document_id:
        stmt = stmt.where(MachineConfigLine.document_id == document_id)
        if revision:
            stmt = stmt.where(MachineConfigLine.revision == revision)
    else:
        stmt = stmt.where(MachineConfigLine.part_id == part_id)
    found: dict[int, dict] = {}
    for ln, m in db.execute(stmt).all():
        e = found.get(m.id)
        if e:
            e["quantity"] += ln.total_quantity
            if ln.revision and ln.revision not in e["revisions"]:
                e["revisions"].append(ln.revision)
            continue
        found[m.id] = {**_machine_brief(m), "model_document_id": m.model_document_id, "revisions": [ln.revision] if ln.revision else [],
                       "quantity": ln.total_quantity, "replaced_by_ecn_id": ln.replaced_by_ecn_id}
    out = sorted(found.values(), key=lambda x: _serial_sort(x["serial"]))
    models = {d.id: d for d in db.scalars(select(Document).where(Document.id.in_({x["model_document_id"] for x in out}))
                                           .options(selectinload(Document.versions)))} if out else {}
    for x in out:
        d = models.get(x.pop("model_document_id"))
        x["model"] = {"id": d.id, "doc_number": d.doc_number, "title": d.title} if d else None
    return out


def revisions_used(db: Session, document_id: int) -> dict[str, int]:
    out: dict[str, int] = defaultdict(int)
    for x in using(db, document_id=document_id):
        for r in x["revisions"]:
            out[r] += 1
    return dict(sorted(out.items(), key=lambda kv: _rk(kv[0])))


# ---------------------------------------------------------------- 現場回報


def match_field_report(db: Session, r: FieldReport, serial_text: str) -> None:
    text = (serial_text or "").strip()[:64]
    r.machine_serial_text = text
    m = by_serial(db, text) if text else None
    r.machine = m


def set_field_report_machine(db: Session, r: FieldReport, user: User, machine_id: int | None) -> FieldReport:
    _check_editor(user)
    m = db.get(Machine, machine_id) if machine_id else None
    if machine_id and not m:
        fail(404, "找不到機台")
    before = r.machine.serial if r.machine else None
    r.machine = m
    db.flush()
    audit.log(db, user, "field_report_machine", "field_report", r.id, number=r.number, before=before, after=m.serial if m else None)
    return r


# ---------------------------------------------------------------- Excel 匯入


def parse_excel(data: bytes) -> list[dict]:
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:  # noqa: BLE001
        fail(422, "無法讀取 Excel 檔（請使用 .xlsx 格式）")
    rows = list(wb.worksheets[0].iter_rows(values_only=True))
    wb.close()
    cols, header = {}, None
    for idx, row in enumerate(rows[:20]):
        found = {}
        for ci, cell in enumerate(row):
            text = str(cell or "").strip().lower()
            for key, names in IMPORT_HEADERS.items():
                if text and text in [n.lower() for n in names] and key not in found:
                    found[key] = ci
        if "serial" in found and "model" in found:
            cols, header = found, idx
            break
    if header is None:
        fail(422, "找不到表頭：需要「序號」與「機種圖號」欄，以及客戶、訂單、地點、組裝日、出貨日、狀態、備註等欄位")
    out = []
    for idx, row in enumerate(rows[header + 1:], start=header + 2):
        if not row or all(c is None or str(c).strip() == "" for c in row):
            continue
        out.append({"row": idx, **{k: (row[ci] if ci < len(row) else None) for k, ci in cols.items()}})
    if len(out) > MAX_IMPORT_ROWS:
        fail(422, f"一次最多匯入 {MAX_IMPORT_ROWS} 台")
    return out


def _import_data(raw: dict) -> dict:
    d = {}
    for k in ("serial", "model", "customer", "order_no", "site", "status", "note", "project", "options"):
        if k in raw:
            v = raw[k]
            if isinstance(v, float) and v.is_integer():
                v = int(v)
            d[k] = "" if v is None else str(v).strip()
    for k in ("built_on", "shipped_on"):
        if k in raw:
            d[k] = raw[k]
    if d.get("project") == "":
        d.pop("project")
    if d.get("options") == "":
        d.pop("options")
    return d


def preview_import(db: Session, raw: list[dict]) -> list[dict]:
    out, seen = [], set()
    for x in raw:
        data = _import_data(x)
        row = {"row": x["row"], "serial": data.get("serial", ""), "model": data.get("model", ""), "action": "create",
               "errors": [], "status": None, "data": data}
        key = data.get("serial", "").upper()
        if key and key in seen:
            row["errors"].append("序號在檔案裡重複")
        seen.add(key)
        current = by_serial(db, data.get("serial", "")) if data.get("serial") else None
        if current:
            row["action"] = "update"
        try:
            v = _clean(db, data, current)
            doc = v.get("model_document") or (current.model_document if current else None)
            status = v.get("status", current.status if current else "building")
            row["status"] = STATUS.get(status)
            row["model"] = doc.full_number if doc else row["model"]
            if "options" in v:
                row["options"] = model_options.snapshot_text(v["options_snapshot"])
                if current and current.config_frozen_at and current.options is not None and sorted(v["options"]) != sorted(current.options):
                    row["errors"].append("組態已凍結的機台不能從 Excel 修改配置，請由管理員在機台頁修改")
            if status == "shipped" and not (current and current.config_frozen_at):
                when = v.get("shipped_on") or (current.shipped_on if current else None) or today()
                end = datetime.combine(when + timedelta(days=1), time.min, tzinfo=_tz())
                if doc and not bom.version_as_of(doc, end):
                    row["errors"].append(f"機種 {doc.full_number} 出貨日當時還沒有發行版，不能凍結組態")
                else:
                    row["freeze"] = True
        except VersioningError as e:
            row["errors"].append(e.message)
        if row["errors"]:
            row["action"] = "error"
        out.append(row)
    return out


def commit_import(db: Session, rows: list[dict], user: User) -> dict:
    _check_editor(user)
    counts = {"created": 0, "updated": 0, "frozen": 0}
    for row in rows:
        if row["action"] == "error":
            continue
        current = by_serial(db, row["data"].get("serial", ""))
        was_frozen = bool(current and current.config_frozen_at)
        if current:
            m = update(db, current, user, row["data"], source="excel")
            counts["updated"] += 1
        else:
            m = create(db, user, row["data"], source="excel")
            counts["created"] += 1
        if m.config_frozen_at and not was_frozen:
            counts["frozen"] += 1
    audit.log(db, user, "machine_import", "machine", None, **counts)
    return counts


# ---------------------------------------------------------------- ERP


def erp_out(m: Machine) -> dict:
    return {
        "serial": m.serial,
        "model": {"number": m.model_document.doc_number, "title": m.model_document.title},
        "customer": m.customer, "order_no": m.order_no, "site": m.site, "status": m.status,
        "built_on": _iso(m.built_on), "shipped_on": _iso(m.shipped_on),
        "config_frozen_at": _iso(m.config_frozen_at),
        "options": [{"group": x["group_code"], "group_name": x["group_name"], "code": x["code"], "name": x["name"]}
                    for x in m.options_snapshot or []],
        "options_text": model_options.snapshot_text(m.options_snapshot),
        "config": [{"level": ln.level, "path": ln.path, "kind": ln.kind, "number": ln.number, "name": ln.name,
                    "revision": ln.revision, "quantity": ln.quantity, "total_quantity": ln.total_quantity, "unit": ln.unit}
                   for ln in m.config_lines],
    }


def erp_upsert(db: Session, serial: str, data: dict, user: User) -> tuple[Machine, bool]:
    data = {k: v for k, v in data.items() if v is not None}
    data["serial"] = serial
    if "model_number" in data:
        data["model"] = data.pop("model_number")
    current = by_serial(db, serial)
    if current:
        data.pop("serial")
        return update(db, current, user, data, source="erp"), False
    return create(db, user, data, source="erp"), True


# ---------------------------------------------------------------- 提醒


def send_reminders(db: Session, now: date | None = None) -> dict:
    now = now or today()
    cfg = get_config(db)
    if not cfg["remind"]:
        return {"machine_mismatch": 0, "machine_retrofit_overdue": 0}
    # 不符：第一次發現時通知一次
    row = db.get(SystemSetting, MISMATCH_KEY)
    notified = set((row.value or {}).get("ids", [])) if row else set()
    machines = db.scalars(select(Machine).where(Machine.config_frozen_at.is_not(None), Machine.status != "retired")
                          .options(selectinload(Machine.config_lines))).all()
    ecn_items = _executed_items(db, {ln.document_id for m in machines for ln in m.config_lines})
    mismatch = 0
    for m in machines:
        for ln in m.config_lines:
            for it in ecn_items.get(ln.document_id, []) if ln.document_id else []:
                key = f"{m.id}:{it.id}"
                if key in notified or not is_old(ln.revision, it) or classify(m, it) != "mismatch":
                    continue
                ecn = it.ecn
                rule = f"從 {it.effective_serial} 起" if it.effectivity == "serial" else f"{_iso(it.effective_date)} 起"
                notify(db, [ecn.created_by], f"機台用舊版：{m.serial}",
                       f"機台 {m.serial} 用 {ln.number}（{ln.revision} 版），但 {ecn.number} 規定{rule}用 {_to_rev(it)} 版。"
                       "請確認是否要回收改裝。", f"/machines/{m.id}")
                notified.add(key)
                mismatch += 1
    if mismatch:
        if row:
            row.value = {"ids": sorted(notified)}
        else:
            db.add(SystemSetting(key=MISMATCH_KEY, value={"ids": sorted(notified)}))
    # 待改裝逾期：每天最多通知一次
    row = db.get(SystemSetting, REMINDED_KEY)
    state = dict(row.value) if row else {}
    if state.get("date") != now.isoformat():
        state = {"date": now.isoformat(), "ids": []}
    done_ids = set(state["ids"])
    limit = datetime.combine(now - timedelta(days=cfg["retrofit_days"]), time.max, tzinfo=_tz())
    overdue = 0
    by_ecn: dict[int, list[MachineRetrofit]] = defaultdict(list)
    for r in db.scalars(select(MachineRetrofit).where(MachineRetrofit.status == "pending")
                        .options(selectinload(MachineRetrofit.machine), selectinload(MachineRetrofit.ecn_item))):
        if r.id in done_ids or bom._aware(r.created_at) > limit:
            continue
        by_ecn[r.ecn_item.ecn_id].append(r)
    for ecn_id, rs in by_ecn.items():
        ecn = db.get(ChangeNotice, ecn_id)
        serials = "、".join(sorted({r.machine.serial for r in rs}, key=_serial_sort))
        notify(db, [ecn.created_by], f"機台改裝逾期：{ecn.number}",
               f"{ecn.title}：{serials} 已超過 {cfg['retrofit_days']} 天還沒改裝。", f"/changes/ecn/{ecn.id}")
        done_ids.update(r.id for r in rs)
        overdue += len(rs)
    state["ids"] = sorted(done_ids)
    if row:
        row.value = state
    else:
        db.add(SystemSetting(key=REMINDED_KEY, value=state))
    db.flush()
    return {"machine_mismatch": mismatch, "machine_retrofit_overdue": overdue}


# ---------------------------------------------------------------- Excel 匯出


def _sheet(wb, title, header, rows, widths, first=False):
    from app.services.ecn_effectivity import _sheet as sheet

    return sheet(wb, title, header, rows, widths, first)


def export_machine(db: Session, m: Machine, user: User) -> bytes:
    from openpyxl import Workbook

    d = detail(db, m, user)
    wb = Workbook()
    _sheet(wb, "基本資料", ["項目", "內容"], [
        ["序號", d["serial"]], ["機種", f"{d['model']['doc_number']} {d['model']['title']}"],
        ["組態版次", d["config_revision"] or ""], ["客戶", d["customer"]], ["訂單", d["order_no"]], ["地點", d["site"]],
        ["狀態", d["status_label"]], ["組裝日", d["built_on"] or ""], ["出貨日", d["shipped_on"] or ""],
        ["組態凍結", (d["config_frozen_at"] or "")[:19].replace("T", " ")],
        ["選配", "；".join(f"{x['group_name']}：{x['name']}" for x in d["options_snapshot"])], ["備註", d["note"]],
    ], [14, 50], first=True)
    _sheet(wb, "實際組態", ["階層", "項次", "圖號／料號", "名稱", "版次", "原始版次", "目前版次", "落後", "數量", "總數", "單位", "改裝 ECN"], [
        [ln["level"], ln["path"], ln["number"], ln["name"], ln["revision"] or "", ln["original_revision"] or "",
         ln["current_revision"] or "", ln["lag"] or "", ln["quantity"], ln["total_quantity"], ln["unit"],
         ln["replaced_by_ecn"]["number"] if ln["replaced_by_ecn"] else ""] for ln in d["lines"]
    ], [6, 10, 20, 28, 6, 8, 8, 6, 8, 8, 6, 12])
    _sheet(wb, "ECN 與改裝", ["ECN", "標題", "文件", "機台版次", "新版次", "生效", "判定", "改裝", "說明"], [
        [x["ecn"]["number"], x["ecn"]["title"], x["document"]["full_number"], x["revision"] or "", x["to_revision"] or "",
         x["effectivity_text"], x["category_label"], x["retrofit"]["status_label"] if x["retrofit"] else "",
         x["retrofit"]["note"] if x["retrofit"] else ""] for x in d["ecns"]
    ], [12, 28, 18, 8, 8, 22, 10, 10, 30])
    _sheet(wb, "現場回報", ["單號", "日期", "文件", "狀態", "說明"], [
        [r["number"], (r["created_at"] or "")[:10], r["document"]["doc_number"], r["status"], r["description"]]
        for r in d["field_reports"]
    ], [12, 12, 16, 10, 60])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_list(rows: list[dict]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    _sheet(wb, "出貨機台", ["序號", "機種圖號", "機種", "組態版次", "客戶", "訂單", "地點", "狀態", "組裝日", "出貨日",
                         "落後版次的零件", "待改裝", "不符", "選配", "備註"], [
        [x["serial"], x["model"]["doc_number"], x["model"]["title"], x["config_revision"] or "", x["customer"], x["order_no"],
         x["site"], x["status_label"], x["built_on"] or "", x["shipped_on"] or "", x["lag_lines"], x["pending_retrofits"],
         x["mismatch"], x["options_text"], x["note"]] for x in rows
    ], [14, 14, 24, 8, 18, 14, 18, 10, 12, 12, 12, 8, 8, 24, 30], first=True)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

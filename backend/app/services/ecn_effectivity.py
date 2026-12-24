"""ECN 生效點與庫存處置（P44）。

- 每個受影響文件記錄新版從何時開始用：立即、用完舊料、指定日期、指定機台序號起、下一批訂單
- 舊版處置：庫存、在製品、廠商、已出貨各有數量與處置（照用、重工、報廢、退回廠商、回收改裝），估算成本
- 逾期處置與到期生效每日提醒；生效資訊送 ERP（outbox 的 ecn 事件）
"""

import io
from collections import defaultdict
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    ChangeNotice,
    ChangeNoticeItem,
    EcnDisposition,
    ErpOutbox,
    Item,
    Role,
    SystemSetting,
    User,
    utcnow,
)
from app.services import audit, pdf_brand
from app.services.notify import notify
from app.services.versioning import VersioningError

KEY = "ecn_effectivity_settings"
REMINDED_KEY = "ecn_disposition_reminded"
DEFAULTS = {"require_before_execute": False, "remind_overdue": True}

EFFECTIVITY = {
    "immediate": "立即",
    "use_up": "用完舊料",
    "date": "指定日期",
    "serial": "指定機台序號起",
    "next_order": "下一批訂單",
}
LOCATIONS = {"stock": "庫存", "wip": "在製品", "vendor": "廠商（外包／在途）", "shipped": "已出貨"}
ACTIONS = {"use_as_is": "照用", "rework": "重工", "scrap": "報廢", "return": "退回廠商", "retrofit": "回收改裝"}
ALLOWED = {
    "stock": {"use_as_is", "rework", "scrap", "return"},
    "wip": {"use_as_is", "rework", "scrap"},
    "vendor": {"use_as_is", "rework", "scrap", "return"},
    "shipped": {"use_as_is", "retrofit"},
}
EVENT_EFFECTIVITY, EVENT_EFFECTIVE = "ecn.effectivity", "ecn.effective"


def fail(status: int, message: str):
    raise VersioningError(status, message)


def today() -> date:
    from app.services import reports

    return reports.today()


def _local_date(dt: datetime | None) -> date | None:
    if dt is None:
        return None
    from app.services import reports

    return reports._aware(dt).astimezone(reports.tz()).date()


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = dict(row.value) if row else {}
    return {k: bool(v.get(k, d)) for k, d in DEFAULTS.items()}


def save_config(db: Session, value: dict, user: User) -> dict:
    cfg = {k: bool((value or {}).get(k, d)) for k, d in DEFAULTS.items()}
    row = db.get(SystemSetting, KEY)
    if row:
        row.value = cfg
    else:
        db.add(SystemSetting(key=KEY, value=cfg))
    audit.log(db, user, "ecn_effectivity_settings", "system", None, **cfg)
    db.flush()
    return cfg


# ---------------------------------------------------------------- 載入與權限


def load_ecn(db: Session, ecn_id: int) -> ChangeNotice:
    n = db.scalar(
        select(ChangeNotice)
        .where(ChangeNotice.id == ecn_id)
        .options(
            selectinload(ChangeNotice.items).selectinload(ChangeNoticeItem.dispositions).selectinload(EcnDisposition.owner),
            selectinload(ChangeNotice.items).selectinload(ChangeNoticeItem.document),
            selectinload(ChangeNotice.items).selectinload(ChangeNoticeItem.to_version),
        )
    )
    if not n:
        fail(404, "找不到 ECN")
    return n


def load_item(db: Session, ecn: ChangeNotice, item_id: int) -> ChangeNoticeItem:
    it = next((i for i in ecn.items if i.id == item_id), None)
    if not it:
        fail(404, "這張 ECN 沒有這個受影響文件")
    return it


def load_disposition(db: Session, did: int) -> EcnDisposition:
    d = db.get(EcnDisposition, did)
    if not d:
        fail(404, "找不到處置")
    return d


def can_edit(ecn: ChangeNotice, user: User) -> bool:
    if user.role == Role.admin:
        return True
    if user.role == Role.viewer:
        return False
    return user.id == ecn.created_by_id or any(i.document.created_by_id == user.id for i in ecn.items)


def _guard(ecn: ChangeNotice, user: User) -> None:
    if not can_edit(ecn, user):
        fail(403, "只有 ECN 建立人、受影響文件的建立人與管理員可以修改生效點與處置")


# ---------------------------------------------------------------- 生效點


def _date(v, label: str) -> date | None:
    if v in (None, ""):
        return None
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        fail(422, f"{label}格式不正確")


def item_ready(it: ChangeNoticeItem) -> bool:
    """生效點是否填好：指定日期要有日期、指定序號要有序號。"""
    if it.effectivity == "date":
        return it.effective_date is not None
    if it.effectivity == "serial":
        return bool(it.effective_serial)
    return it.effectivity in EFFECTIVITY


def set_effectivity(db: Session, ecn: ChangeNotice, it: ChangeNoticeItem, user: User, data: dict) -> None:
    _guard(ecn, user)
    kind = data.get("effectivity") or "immediate"
    if kind not in EFFECTIVITY:
        fail(422, f"不認得的生效方式「{kind}」")
    d = _date(data.get("effective_date"), "生效日期")
    serial = str(data.get("effective_serial") or "").strip()[:64]
    if kind == "date" and not d:
        fail(422, "指定日期生效要填生效日期")
    if kind == "serial" and not serial:
        fail(422, "指定機台序號生效要填起始序號")
    before = (it.effectivity, it.effective_date, it.effective_serial)
    it.effectivity = kind
    it.effective_date = d if kind in ("date", "use_up") else None
    it.effective_serial = serial if kind == "serial" else ""
    it.effectivity_note = str(data.get("effectivity_note") or "").strip()[:2000]
    it.effectivity_set_at = utcnow()
    if (it.effectivity, it.effective_date, it.effective_serial) != before and it.effective_at and kind == "date" and d and d > today():
        it.effective_at = None  # 改到未來日期：還沒生效
    db.flush()
    audit.log(db, user, "ecn_effectivity", "ecn", ecn.id, number=ecn.number, document=it.document.full_number,
              effectivity=kind, date=d.isoformat() if d else None, serial=serial or None)
    if ecn.executed_at:
        queue_erp(db, ecn, EVENT_EFFECTIVITY)
        owners = {x.owner for x in it.dispositions if x.owner}
        notify(db, [ecn.created_by, *owners], f"ECN 生效點變更：{ecn.number}",
               f"{it.document.full_number} {it.document.title}：{effectivity_text(it)}", f"/changes/ecn/{ecn.id}", exclude=user)


def effectivity_text(it: ChangeNoticeItem) -> str:
    label = EFFECTIVITY.get(it.effectivity, it.effectivity)
    if it.effectivity == "date" and it.effective_date:
        return f"{it.effective_date.isoformat()} 起"
    if it.effectivity == "serial" and it.effective_serial:
        return f"機台序號 {it.effective_serial} 起"
    if it.effectivity == "use_up" and it.effective_date:
        return f"用完舊料（預估 {it.effective_date.isoformat()}）"
    return label


def mark_effective(db: Session, ecn: ChangeNotice, it: ChangeNoticeItem, user: User | None) -> None:
    if user is not None:
        _guard(ecn, user)
    if not ecn.executed_at:
        fail(409, "ECN 還沒執行，不能標示生效")
    if it.effective_at:
        fail(409, "已經標示生效")
    it.effective_at = utcnow()
    db.flush()
    audit.log(db, user, "ecn_effective", "ecn", ecn.id, number=ecn.number, document=it.document.full_number, auto=user is None)
    queue_erp(db, ecn, EVENT_EFFECTIVE)
    notify(db, [ecn.created_by], f"ECN 已生效：{ecn.number}",
           f"{it.document.full_number} {it.document.title} 新版已生效（{effectivity_text(it)}）", f"/changes/ecn/{ecn.id}", exclude=user)


def check_before_execute(db: Session, ecn: ChangeNotice) -> None:
    if not get_config(db)["require_before_execute"]:
        return
    missing = [i.document.full_number for i in ecn.items if i.effectivity_set_at is None or not item_ready(i)]
    if missing:
        fail(409, f"請先設定生效點再執行：{'、'.join(missing)}")


# ---------------------------------------------------------------- 處置


def item_unit_cost(db: Session, it: ChangeNoticeItem) -> float | None:
    """依文件圖號找料號估價（P33）；找不到或估不出來回傳 None。"""
    from app.services import materials

    number = it.document.doc_number
    if not number:
        return None
    item = db.scalar(select(Item).where(Item.number == number).options(selectinload(Item.material_ref)))
    if not item:
        return None
    cost, _, _ = materials.item_cost(item, materials.option_prices(db))
    return cost


def _num(v, label: str, allow_none: bool = True) -> float | None:
    if v in (None, ""):
        if allow_none:
            return None
        fail(422, f"請填寫{label}")
    try:
        x = float(v)
    except (TypeError, ValueError):
        fail(422, f"{label}必須是數字")
    if x < 0 or x > 1e9:
        fail(422, f"{label}不能是負數")
    return x


def _clean_disposition(db: Session, data: dict, current: EcnDisposition | None = None) -> dict:
    v = {k: getattr(current, k) for k in ("location", "action", "qty", "unit_cost", "extra_cost", "owner_id", "due_date", "note")} if current else {}
    v.update({k: data[k] for k in data if k in ("location", "action", "qty", "unit_cost", "extra_cost", "owner_id", "due_date", "note")})
    if v.get("location") not in LOCATIONS:
        fail(422, "請選擇地點（庫存、在製品、廠商、已出貨）")
    if v.get("action") not in ACTIONS:
        fail(422, "請選擇處置方式")
    if v["action"] not in ALLOWED[v["location"]]:
        fail(422, f"{LOCATIONS[v['location']]}不能選「{ACTIONS[v['action']]}」，可選：{'、'.join(ACTIONS[a] for a in ACTIONS if a in ALLOWED[v['location']])}")
    v["qty"] = _num(v.get("qty"), "數量", allow_none=False)
    v["unit_cost"] = _num(v.get("unit_cost"), "單價")
    v["extra_cost"] = _num(v.get("extra_cost"), "額外費用")
    if v.get("owner_id"):
        u = db.get(User, v["owner_id"])
        if not u or not u.is_active:
            fail(404, "找不到負責人")
    else:
        v["owner_id"] = None
    v["due_date"] = _date(v.get("due_date"), "預定完成日")
    v["note"] = str(v.get("note") or "").strip()[:2000]
    return v


def cost_of(d: EcnDisposition) -> float:
    if d.action == "scrap":
        return d.qty * (d.unit_cost or 0)
    if d.action in ("rework", "retrofit", "return"):
        return d.qty * (d.extra_cost or 0)
    return 0.0


def add_disposition(db: Session, ecn: ChangeNotice, it: ChangeNoticeItem, user: User, data: dict) -> EcnDisposition:
    _guard(ecn, user)
    data = dict(data)
    if data.get("unit_cost") in (None, "") and data.get("action") == "scrap":
        data["unit_cost"] = item_unit_cost(db, it)
    v = _clean_disposition(db, data)
    d = EcnDisposition(ecn_item=it, created_by_id=user.id, **v)
    db.add(d)
    db.flush()
    _refresh_done(db, ecn, user)
    _sync_machines(db, ecn)
    audit.log(db, user, "ecn_disposition_create", "ecn", ecn.id, number=ecn.number, document=it.document.full_number,
              location=d.location, disposition_action=d.action, qty=d.qty)
    if d.owner and d.owner_id != user.id:
        notify(db, [d.owner], f"ECN 處置指派給你：{ecn.number}",
               f"{it.document.full_number} {LOCATIONS[d.location]} {d.qty:g} → {ACTIONS[d.action]}"
               + (f"，預定 {d.due_date.isoformat()} 完成" if d.due_date else ""), f"/changes/ecn/{ecn.id}")
    return d


def _sync_machines(db: Session, ecn: ChangeNotice) -> None:
    """已出貨回收改裝的處置：替用舊版的已出貨機台建立改裝紀錄（P45）。"""
    if ecn.executed_at:
        from app.services import machines

        machines.sync_retrofits(db, ecn)


def update_disposition(db: Session, d: EcnDisposition, user: User, data: dict) -> None:
    ecn = d.ecn_item.ecn
    _guard(ecn, user)
    old_owner = d.owner_id
    v = _clean_disposition(db, data, d)
    if v["action"] == "scrap" and v["unit_cost"] is None and "unit_cost" not in data:
        v["unit_cost"] = item_unit_cost(db, d.ecn_item)
    for k, val in v.items():
        setattr(d, k, val)
    db.flush()
    audit.log(db, user, "ecn_disposition_update", "ecn", ecn.id, number=ecn.number, disposition=d.id, fields=sorted(data))
    _sync_machines(db, ecn)
    if d.owner_id and d.owner_id != old_owner and d.owner_id != user.id:
        notify(db, [d.owner], f"ECN 處置指派給你：{ecn.number}",
               f"{d.ecn_item.document.full_number} {LOCATIONS[d.location]} {d.qty:g} → {ACTIONS[d.action]}", f"/changes/ecn/{ecn.id}")


def delete_disposition(db: Session, d: EcnDisposition, user: User) -> None:
    ecn = d.ecn_item.ecn
    _guard(ecn, user)
    audit.log(db, user, "ecn_disposition_delete", "ecn", ecn.id, number=ecn.number, disposition=d.id,
              location=d.location, disposition_action=d.action, qty=d.qty)
    d.ecn_item.dispositions.remove(d)
    db.flush()
    _refresh_done(db, ecn, user)


def set_done(db: Session, d: EcnDisposition, user: User, done: bool) -> None:
    ecn = d.ecn_item.ecn
    if not (can_edit(ecn, user) or (user.role != Role.viewer and d.owner_id == user.id)):
        fail(403, "只有處置負責人、ECN 建立人、受影響文件的建立人與管理員可以標示完成")
    if done == bool(d.done_at):
        return
    d.done_at, d.done_by_id = (utcnow(), user.id) if done else (None, None)
    db.flush()
    audit.log(db, user, "ecn_disposition_done" if done else "ecn_disposition_undone", "ecn", ecn.id, number=ecn.number, disposition=d.id)
    _refresh_done(db, ecn, user)


def _all(ecn: ChangeNotice) -> list[EcnDisposition]:
    return [d for i in ecn.items for d in i.dispositions]


def _refresh_done(db: Session, ecn: ChangeNotice, user: User | None) -> None:
    rows = _all(ecn)
    done = bool(rows) and all(d.done_at for d in rows)
    if done and not ecn.disposition_done_at:
        ecn.disposition_done_at = utcnow()
        notify(db, [ecn.created_by], f"ECN 處置全部完成：{ecn.number}", f"{ecn.title}：{len(rows)} 項舊版處置都已完成",
               f"/changes/ecn/{ecn.id}", exclude=user)
    elif not done:
        ecn.disposition_done_at = None
    db.flush()


# ---------------------------------------------------------------- 輸出


def overdue_days(d: EcnDisposition, now: date | None = None) -> int:
    if d.done_at or not d.due_date:
        return 0
    return max(0, ((now or today()) - d.due_date).days)


def disposition_out(d: EcnDisposition, now: date | None = None) -> dict:
    return {
        "id": d.id,
        "location": d.location,
        "location_label": LOCATIONS[d.location],
        "action": d.action,
        "action_label": ACTIONS[d.action],
        "qty": d.qty,
        "unit_cost": d.unit_cost,
        "extra_cost": d.extra_cost,
        "cost": round(cost_of(d), 2),
        "owner": {"id": d.owner.id, "display_name": d.owner.display_name} if d.owner else None,
        "due_date": d.due_date.isoformat() if d.due_date else None,
        "done_at": d.done_at.isoformat() if d.done_at else None,
        "done_by": {"id": d.done_by.id, "display_name": d.done_by.display_name} if d.done_by else None,
        "overdue_days": overdue_days(d, now),
        "note": d.note,
    }


def _totals(rows: list[EcnDisposition]) -> dict:
    return {
        "scrap_qty": sum(d.qty for d in rows if d.action == "scrap"),
        "scrap_cost": round(sum(cost_of(d) for d in rows if d.action == "scrap"), 2),
        "rework_cost": round(sum(cost_of(d) for d in rows if d.action in ("rework", "retrofit", "return")), 2),
        "cost": round(sum(cost_of(d) for d in rows), 2),
        "rows": len(rows),
        "open": sum(1 for d in rows if not d.done_at),
        "missing_cost": sum(1 for d in rows if d.action == "scrap" and d.unit_cost is None),
    }


def summary(db: Session, ecn: ChangeNotice, user: User) -> dict:
    now = today()
    items = []
    for it in ecn.items:
        items.append({
            "id": it.id,
            "document": {"id": it.document.id, "full_number": it.document.full_number, "title": it.document.title,
                         "doc_type": it.document.doc_type.value},
            "from_revision": it.from_revision,
            "to_revision": it.to_version.revision if it.to_version else None,
            "effectivity": it.effectivity,
            "effectivity_label": EFFECTIVITY.get(it.effectivity, it.effectivity),
            "effectivity_text": effectivity_text(it),
            "effective_date": it.effective_date.isoformat() if it.effective_date else None,
            "effective_serial": it.effective_serial,
            "effectivity_note": it.effectivity_note,
            "effective_at": it.effective_at.isoformat() if it.effective_at else None,
            "effectivity_set": it.effectivity_set_at is not None,
            "default_unit_cost": item_unit_cost(db, it),
            "dispositions": [disposition_out(d, now) for d in it.dispositions],
            "totals": _totals(list(it.dispositions)),
        })
    return {
        "ecn": {"id": ecn.id, "number": ecn.number, "title": ecn.title, "status": ecn.status.value,
                "executed_at": ecn.executed_at.isoformat() if ecn.executed_at else None,
                "disposition_done_at": ecn.disposition_done_at.isoformat() if ecn.disposition_done_at else None},
        "items": items,
        "totals": _totals(_all(ecn)),
        "can_edit": can_edit(ecn, user),
        "options": {
            "effectivity": [{"value": k, "label": v} for k, v in EFFECTIVITY.items()],
            "locations": [{"value": k, "label": v, "actions": [a for a in ACTIONS if a in ALLOWED[k]]} for k, v in LOCATIONS.items()],
            "actions": [{"value": k, "label": v} for k, v in ACTIONS.items()],
        },
    }


def brief(ecn: ChangeNotice) -> dict:
    """ECN 清單用：處置進度與最早生效。"""
    rows = _all(ecn)
    dates = [i.effective_date for i in ecn.items if i.effectivity == "date" and i.effective_date]
    kinds = {i.effectivity for i in ecn.items}
    if dates:
        eff = f"{min(dates).isoformat()} 起"
    elif "serial" in kinds:
        eff = "序號 " + next(i.effective_serial for i in ecn.items if i.effectivity == "serial") + " 起"
    elif len(kinds) == 1:
        eff = EFFECTIVITY.get(next(iter(kinds)), "")
    else:
        eff = "多種"
    return {
        "disposition_total": len(rows),
        "disposition_open": sum(1 for d in rows if not d.done_at),
        "effectivity_text": eff,
        "effective": bool(ecn.items) and all(i.effective_at for i in ecn.items),
    }


# ---------------------------------------------------------------- 我的處置、報表


def mine(db: Session, user: User) -> list[dict]:
    now = today()
    rows = db.scalars(select(EcnDisposition).where(EcnDisposition.owner_id == user.id, EcnDisposition.done_at.is_(None))
                      .order_by(EcnDisposition.due_date.is_(None), EcnDisposition.due_date, EcnDisposition.id)).all()
    return [{**disposition_out(d, now), "ecn": {"id": d.ecn_item.ecn.id, "number": d.ecn_item.ecn.number, "title": d.ecn_item.ecn.title},
             "document": {"id": d.ecn_item.document.id, "full_number": d.ecn_item.document.full_number, "title": d.ecn_item.document.title}}
            for d in rows]


def report(db: Session, start: date, end: date) -> dict:
    now = today()
    ecns = db.scalars(select(ChangeNotice).where(ChangeNotice.executed_at.is_not(None))
                      .options(selectinload(ChangeNotice.items).selectinload(ChangeNoticeItem.dispositions))).all()
    months: dict = defaultdict(lambda: {"scrap_cost": 0.0, "rework_cost": 0.0, "scrap_qty": 0.0})
    by_action: dict = defaultdict(lambda: {"qty": 0.0, "cost": 0.0})
    top, open_rows, upcoming, unacked = [], [], [], []
    acked = _acked_effective(db)
    for n in ecns:
        d0 = _local_date(n.executed_at)
        rows = _all(n)
        if start <= d0 <= end and rows:
            m = d0.strftime("%Y-%m")
            t = _totals(rows)
            months[m]["scrap_cost"] += t["scrap_cost"]
            months[m]["rework_cost"] += t["rework_cost"]
            months[m]["scrap_qty"] += t["scrap_qty"]
            for d in rows:
                by_action[d.action]["qty"] += d.qty
                by_action[d.action]["cost"] += cost_of(d)
            top.append({"id": n.id, "number": n.number, "title": n.title, "executed_on": d0.isoformat(), **t})
        for it in n.items:
            for d in it.dispositions:
                if not d.done_at:
                    open_rows.append({**disposition_out(d, now), "ecn": {"id": n.id, "number": n.number, "title": n.title},
                                      "document": {"id": it.document.id, "full_number": it.document.full_number, "title": it.document.title}})
            if not it.effective_at and it.effectivity == "date" and it.effective_date and it.effective_date <= now + timedelta(days=30):
                upcoming.append({"ecn": {"id": n.id, "number": n.number, "title": n.title}, "document": it.document.full_number,
                                 "effective_date": it.effective_date.isoformat(), "days": (it.effective_date - now).days})
        if n.items and all(i.effective_at for i in n.items) and n.id not in acked:
            unacked.append({"id": n.id, "number": n.number, "title": n.title})
    month_keys = []
    cur = date(start.year, start.month, 1)
    while cur <= end:
        month_keys.append(cur.strftime("%Y-%m"))
        cur = date(cur.year + (cur.month == 12), cur.month % 12 + 1, 1)
    open_rows.sort(key=lambda r: (-r["overdue_days"], r["due_date"] or "9999"))
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "months": [{"month": m, **{k: round(v, 2) for k, v in months[m].items()}} for m in month_keys],
        "by_action": [{"action": a, "label": ACTIONS[a], "qty": by_action[a]["qty"], "cost": round(by_action[a]["cost"], 2)}
                      for a in ACTIONS if a in by_action],
        "top": sorted(top, key=lambda x: -x["cost"])[:20],
        "totals": {"scrap_cost": round(sum(v["scrap_cost"] for v in months.values()), 2),
                   "rework_cost": round(sum(v["rework_cost"] for v in months.values()), 2),
                   "scrap_qty": sum(v["scrap_qty"] for v in months.values()), "ecns": len(top)},
        "open": open_rows,
        "overdue": sum(1 for r in open_rows if r["overdue_days"] > 0),
        "upcoming": sorted(upcoming, key=lambda x: x["effective_date"]),
        "effective_unacked": unacked,
    }


def _acked_effective(db: Session) -> set[int]:
    rows = db.scalars(select(ErpOutbox.entity_id).where(ErpOutbox.entity_type == "ecn", ErpOutbox.event == EVENT_EFFECTIVE,
                                                        ErpOutbox.ack_status == "ok")).all()
    return set(rows)


# ---------------------------------------------------------------- ERP


def erp_payload(ecn: ChangeNotice) -> dict:
    return {
        "kind": "ecn",
        "number": ecn.number,
        "title": ecn.title,
        "status": ecn.status.value,
        "executed_at": ecn.executed_at.isoformat() if ecn.executed_at else None,
        "documents": [
            {
                "number": it.document.doc_number,
                "full_number": it.document.full_number,
                "title": it.document.title,
                "from_revision": it.from_revision,
                "to_revision": it.to_version.revision if it.to_version else None,
                "effectivity": it.effectivity,
                "effective_date": it.effective_date.isoformat() if it.effective_date else None,
                "effective_serial": it.effective_serial or None,
                "note": it.effectivity_note,
                "effective_at": it.effective_at.isoformat() if it.effective_at else None,
                "dispositions": [{"location": d.location, "action": d.action, "qty": d.qty} for d in it.dispositions],
            }
            for it in ecn.items
        ],
    }


def queue_erp(db: Session, ecn: ChangeNotice, event: str) -> None:
    from app.services import erp

    erp.queue(db, "ecn", ecn, event, payload=erp_payload(ecn))


# ---------------------------------------------------------------- 每日提醒


def send_reminders(db: Session, now: date | None = None) -> dict:
    now = now or today()
    cfg = get_config(db)
    became = 0
    items = db.scalars(select(ChangeNoticeItem).join(ChangeNotice).where(
        ChangeNotice.executed_at.is_not(None), ChangeNoticeItem.effective_at.is_(None), ChangeNoticeItem.effectivity == "date",
        ChangeNoticeItem.effective_date <= now)).all()
    for it in items:
        mark_effective(db, it.ecn, it, None)
        became += 1
    reminded = 0
    if cfg["remind_overdue"]:
        row = db.get(SystemSetting, REMINDED_KEY)
        state = dict(row.value) if row else {}
        if state.get("date") != now.isoformat():
            state = {"date": now.isoformat(), "ids": []}
        done_ids = set(state["ids"])
        rows = db.scalars(select(EcnDisposition).where(EcnDisposition.done_at.is_(None), EcnDisposition.due_date < now)).all()
        for d in rows:
            if d.id in done_ids:
                continue
            ecn = d.ecn_item.ecn
            to = d.owner or ecn.created_by
            notify(db, [to], f"ECN 處置逾期：{ecn.number}",
                   f"{d.ecn_item.document.full_number} {LOCATIONS[d.location]} {d.qty:g} → {ACTIONS[d.action]}，"
                   f"預定 {d.due_date.isoformat()}，已逾期 {overdue_days(d, now)} 天", f"/changes/ecn/{ecn.id}")
            done_ids.add(d.id)
            reminded += 1
        state["ids"] = sorted(done_ids)
        if row:
            row.value = state
        else:
            db.add(SystemSetting(key=REMINDED_KEY, value=state))
        db.flush()
    return {"ecn_effective": became, "ecn_disposition_overdue": reminded}


# ---------------------------------------------------------------- Excel


def _sheet(wb, title, header, rows, widths, first=False):
    from openpyxl.styles import Font, PatternFill

    ws = wb.active if first else wb.create_sheet(title)
    ws.title = title
    ws.append(header)
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor=pdf_brand.XLSX_HEAD)
    for r in rows:
        ws.append(r)
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = w
    ws.freeze_panes = "A2"
    return ws


def export_ecn(db: Session, ecn: ChangeNotice) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    _sheet(wb, "生效點", ["圖號", "名稱", "舊版", "新版", "生效方式", "生效日期", "起始序號", "說明", "已生效"],
           [[it.document.full_number, it.document.title, it.from_revision, it.to_version.revision if it.to_version else "",
             EFFECTIVITY.get(it.effectivity, it.effectivity), it.effective_date, it.effective_serial, it.effectivity_note,
             _local_date(it.effective_at)] for it in ecn.items],
           [16, 24, 6, 6, 14, 11, 14, 30, 11], first=True)
    rows = []
    for it in ecn.items:
        for d in it.dispositions:
            rows.append([it.document.full_number, it.document.title, LOCATIONS[d.location], ACTIONS[d.action], d.qty, d.unit_cost,
                         d.extra_cost, round(cost_of(d), 2), d.owner.display_name if d.owner else "", d.due_date,
                         _local_date(d.done_at), d.note])
    t = _totals(_all(ecn))
    rows.append(["合計", "", "", "", None, None, None, t["cost"], "", None, None, f"報廢 {t['scrap_qty']:g}，報廢成本 {t['scrap_cost']:g}"])
    _sheet(wb, "舊版處置", ["圖號", "名稱", "地點", "處置", "數量", "單價", "每單位額外費用", "成本", "負責人", "預定完成", "完成日", "備註"],
           rows, [16, 24, 12, 10, 8, 10, 12, 12, 10, 11, 11, 30])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_report(r: dict) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    _sheet(wb, "依月份", ["月份", "報廢數量", "報廢成本", "重工／改裝成本"],
           [[m["month"], m["scrap_qty"], m["scrap_cost"], m["rework_cost"]] for m in r["months"]], [10, 10, 12, 14], first=True)
    _sheet(wb, "成本最高的 ECN", ["ECN", "標題", "執行日", "報廢數量", "報廢成本", "重工／改裝成本", "合計", "未完成"],
           [[x["number"], x["title"], x["executed_on"], x["scrap_qty"], x["scrap_cost"], x["rework_cost"], x["cost"], x["open"]]
            for x in r["top"]], [12, 30, 11, 10, 12, 14, 12, 8])
    _sheet(wb, "未完成處置", ["ECN", "圖號", "地點", "處置", "數量", "負責人", "預定完成", "逾期天數"],
           [[x["ecn"]["number"], x["document"]["full_number"], x["location_label"], x["action_label"], x["qty"],
             x["owner"]["display_name"] if x["owner"] else "", x["due_date"], x["overdue_days"]] for x in r["open"]],
           [12, 16, 12, 10, 8, 10, 11, 8])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

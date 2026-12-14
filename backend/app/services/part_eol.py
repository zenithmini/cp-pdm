"""外購件停產與替代料（P46）。

- 外購件生命週期：量產中、不建議新設計、即將停產、已停產；記錄停產通知日、最後採購日、停產日
- 替代料：直接替換、需改圖、需驗證，可標示已驗證
- 改成即將停產或已停產、而且有 BOM 用到時，自動開停產處理案，通知用到的組立建立人
- 影響範圍：直接與頂層組立、專案、已出貨機台（P45）與用量
- 處理案記錄決定（改用替代料、一次買足、重新設計、庫存足夠），可以直接開 ECN
- 最後採購日前 90、30 天與逾期提醒負責人；送審時 BOM 含停產料號沿用 P41 的檢查設定
"""

import io
from datetime import date

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    ChangeNotice,
    Document,
    EolCase,
    Machine,
    PartAlternate,
    PartStatus,
    PurchasedPart,
    Role,
    SystemSetting,
    User,
    utcnow,
)
from app.services import audit, bom
from app.services.notify import notify
from app.services.versioning import VersioningError

KEY = "part_eol_settings"
DEFAULTS = {"remind": True, "remind_days": [90, 30]}

LIFECYCLE = {"active": "量產中", "nrnd": "不建議新設計", "eol": "即將停產", "obsolete": "已停產"}
BAD = ("eol", "obsolete")
COMPAT = {"drop_in": "直接替換", "form_fit": "需改圖", "verify": "需驗證"}
CASE_STATUS = {"open": "待處理", "in_progress": "處理中", "closed": "已結案"}
DECISION = {"replace": "改用替代料", "last_buy": "一次買足", "redesign": "重新設計", "keep": "庫存足夠不處理"}


def fail(status: int, message: str):
    raise VersioningError(status, message)


def today() -> date:
    from app.services import reports

    return reports.today()


def _iso(v) -> str | None:
    if not v:
        return None
    return bom._aware(v).isoformat() if hasattr(v, "hour") else v.isoformat()


def _user(u: User | None) -> dict | None:
    return {"id": u.id, "display_name": u.display_name} if u else None


# ---------------------------------------------------------------- 設定


def _days(v) -> list[int]:
    try:
        days = sorted({int(x) for x in (v or [])}, reverse=True)
    except (TypeError, ValueError):
        return list(DEFAULTS["remind_days"])
    return days if days and all(1 <= d <= 365 for d in days) and len(days) <= 3 else list(DEFAULTS["remind_days"])


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = dict(row.value) if row else {}
    return {"remind": bool(v.get("remind", DEFAULTS["remind"])), "remind_days": _days(v.get("remind_days", DEFAULTS["remind_days"]))}


def save_config(db: Session, value: dict, user: User) -> dict:
    value = value or {}
    raw = value.get("remind_days", DEFAULTS["remind_days"])
    try:
        days = sorted({int(x) for x in raw}, reverse=True)
    except (TypeError, ValueError):
        fail(422, "提醒天數要是整數")
    if not days or len(days) > 3:
        fail(422, "提醒天數要填 1～3 個")
    if not all(1 <= d <= 365 for d in days):
        fail(422, "提醒天數要在 1～365 天之間")
    cfg = {"remind": bool(value.get("remind", True)), "remind_days": days}
    row = db.get(SystemSetting, KEY)
    if row:
        row.value = cfg
    else:
        db.add(SystemSetting(key=KEY, value=cfg))
    audit.log(db, user, "part_eol_settings", "system", None, **cfg)
    db.flush()
    return cfg


# ---------------------------------------------------------------- 料號


def load_part(db: Session, part_id: int) -> PurchasedPart:
    p = db.get(PurchasedPart, part_id)
    if not p:
        fail(404, "找不到外購件")
    return p


def part_brief(p: PurchasedPart | None) -> dict | None:
    if not p:
        return None
    return {
        "id": p.id, "part_number": p.part_number, "name": p.name, "manufacturer": p.manufacturer, "model_no": p.model_no,
        "lifecycle": p.lifecycle or "active", "lifecycle_label": LIFECYCLE.get(p.lifecycle or "active", p.lifecycle),
        "last_buy_date": _iso(p.last_buy_date), "obsolete_date": _iso(p.obsolete_date), "status": p.status.value,
    }


def lifecycle_out(p: PurchasedPart) -> dict:
    left = (p.last_buy_date - today()).days if p.last_buy_date else None
    return {
        "lifecycle": p.lifecycle or "active", "lifecycle_label": LIFECYCLE.get(p.lifecycle or "active", p.lifecycle),
        "eol_notice_date": _iso(p.eol_notice_date), "last_buy_date": _iso(p.last_buy_date), "obsolete_date": _iso(p.obsolete_date),
        "lifecycle_source": p.lifecycle_source or "", "lifecycle_note": p.lifecycle_note or "",
        "lifecycle_updated_at": _iso(p.lifecycle_updated_at), "days_left": left,
    }


def _check_dates(lifecycle: str, notice: date | None, last_buy: date | None, obsolete: date | None) -> None:
    if lifecycle not in LIFECYCLE:
        fail(422, "生命週期只能是量產中、不建議新設計、即將停產或已停產")
    if lifecycle == "eol" and not (last_buy or obsolete):
        fail(422, "即將停產要填最後採購日或停產日")
    if notice and last_buy and last_buy < notice:
        fail(422, "最後採購日不能早於停產通知日")
    if last_buy and obsolete and obsolete < last_buy:
        fail(422, "停產日不能早於最後採購日")
    if notice and obsolete and obsolete < notice:
        fail(422, "停產日不能早於停產通知日")


def set_lifecycle(db: Session, user: User, part: PurchasedPart, *, lifecycle: str, eol_notice_date: date | None = None,
                  last_buy_date: date | None = None, obsolete_date: date | None = None, source: str = "", note: str = "") -> dict:
    from app.services import items

    _check_dates(lifecycle, eol_notice_date, last_buy_date, obsolete_date)
    old, old_status = part.lifecycle or "active", part.status
    if lifecycle == "active":
        eol_notice_date = last_buy_date = obsolete_date = None
    part.lifecycle = lifecycle
    part.eol_notice_date, part.last_buy_date, part.obsolete_date = eol_notice_date, last_buy_date, obsolete_date
    part.lifecycle_source = (source or "").strip()[:100]
    part.lifecycle_note = (note or "").strip()[:2000]
    part.lifecycle_updated_at = utcnow()
    part.status = PartStatus.discontinued if lifecycle == "obsolete" else PartStatus.active
    audit.log(db, user, "part_lifecycle", "part", part.id, number=part.part_number, lifecycle=lifecycle, old=old,
              last_buy_date=_iso(last_buy_date), obsolete_date=_iso(obsolete_date))
    db.flush()
    db.expire(part, ["alternates"])
    items.on_part_saved(db, part, old_status)
    case = after_change(db, user, part, old)
    db.flush()
    return {"case_id": case.id if case else None}


def sync_status(db: Session, user: User, part: PurchasedPart, old_status: PartStatus) -> None:
    """料號頁直接改「使用中／停產」時同步生命週期。"""
    if part.status == old_status:
        return
    old = part.lifecycle or "active"
    if part.status == PartStatus.discontinued and old != "obsolete":
        part.lifecycle = "obsolete"
    elif part.status == PartStatus.active and old == "obsolete":
        part.lifecycle = "active"
    else:
        return
    part.lifecycle_updated_at = utcnow()
    after_change(db, user, part, old)


def direct_parents(db: Session, part: PurchasedPart) -> list[dict]:
    return bom.where_used(db, part=part, recursive=False)


def _notify_users(db: Session, part: PurchasedPart, parents: list[dict]) -> list[User]:
    from app.services import reuse

    docs = db.scalars(select(Document).where(Document.id.in_([x["id"] for x in parents]))
                      .options(selectinload(Document.created_by))).all() if parents else []
    users, _ = reuse.users_of(db, "part", part)
    return [d.created_by for d in docs] + users


def after_change(db: Session, user: User, part: PurchasedPart, old: str) -> EolCase | None:
    """改成即將停產或已停產：有 BOM 用到時開處理案並通知。"""
    new = part.lifecycle or "active"
    if new not in BAD or old in BAD:
        return None
    parents = direct_parents(db, part)
    if not parents:
        return None
    case = open_case(db, user, part, owner=user)
    date_txt = f"最後採購日 {_iso(part.last_buy_date)}" if part.last_buy_date else (
        f"停產日 {_iso(part.obsolete_date)}" if part.obsolete_date else "")
    names = "、".join(x["number"] for x in parents[:5]) + (f" 等 {len(parents)} 份" if len(parents) > 5 else "")
    alt = suggest(part)
    alt_txt = f"，可改用 {alt}" if alt else ""
    from app.services import spares

    n_models = len(spares.spare_models(db, part.id))
    spare_txt = f"是 {n_models} 個機種的備品。" if n_models else ""
    notify(db, _notify_users(db, part, parents), f"外購件{LIFECYCLE[new]}：{part.part_number} {part.name}",
           f"{date_txt + '。' if date_txt else ''}用到的組立：{names}{alt_txt}。{spare_txt}處理案 {case.number}。", f"/eol/{case.id}",
           exclude=user)
    return case


# ---------------------------------------------------------------- 替代料


def _alt_order(a: PartAlternate) -> tuple:
    return (a.compatibility != "drop_in", a.verified_at is None, ["drop_in", "form_fit", "verify"].index(a.compatibility)
            if a.compatibility in COMPAT else 9, a.id)


def suggest(part: PurchasedPart) -> str:
    """建議改用的料號：已驗證的直接替換料優先；替代料本身停產的跳過；沒有時用 P41 的建議改用料號。"""
    alts = [a for a in part.alternates if (a.alt_part.lifecycle or "active") not in BAD]
    if alts:
        return sorted(alts, key=_alt_order)[0].alt_part.part_number
    return part.alt_number or ""


def alternate_out(a: PartAlternate, reverse: bool = False) -> dict:
    other = a.part if reverse else a.alt_part
    lc = other.lifecycle or "active"
    return {
        "id": a.id, "part": part_brief(other), "compatibility": a.compatibility,
        "compatibility_label": COMPAT.get(a.compatibility, a.compatibility), "note": a.note or "",
        "verified": a.verified_at is not None, "verified_at": _iso(a.verified_at), "verified_by": _user(a.verified_by),
        "created_by": _user(a.created_by), "created_at": _iso(a.created_at),
        "warning": f"替代料本身{LIFECYCLE[lc]}" if not reverse and lc in BAD else "",
    }


def _queue_part(db: Session, part: PurchasedPart) -> None:
    from app.services import items

    db.flush()
    db.expire(part, ["alternates"])
    items.on_part_saved(db, part, part.status)


def add_alternate(db: Session, user: User, part: PurchasedPart, alt_part_id: int, compatibility: str = "verify",
                  note: str = "", verified: bool = False) -> PartAlternate:
    if compatibility not in COMPAT:
        fail(422, "相容性只能是直接替換、需改圖或需驗證")
    alt = db.get(PurchasedPart, alt_part_id)
    if not alt:
        fail(404, "找不到替代料")
    if alt.id == part.id:
        fail(422, "替代料不能是自己")
    if db.scalar(select(PartAlternate.id).where(PartAlternate.part_id == part.id, PartAlternate.alt_part_id == alt.id)):
        fail(409, f"{alt.part_number} 已經是替代料")
    a = PartAlternate(part_id=part.id, alt_part_id=alt.id, compatibility=compatibility, note=(note or "").strip()[:1000],
                      created_by_id=user.id, verified_at=utcnow() if verified else None, verified_by_id=user.id if verified else None)
    db.add(a)
    db.flush()
    audit.log(db, user, "part_alternate", "part", part.id, op="add", number=part.part_number, alt=alt.part_number,
              compatibility=compatibility, verified=verified)
    _queue_part(db, part)
    return a


def load_alternate(db: Session, alt_id: int) -> PartAlternate:
    a = db.get(PartAlternate, alt_id)
    if not a:
        fail(404, "找不到替代料")
    return a


def update_alternate(db: Session, user: User, a: PartAlternate, data: dict) -> PartAlternate:
    if "compatibility" in data and data["compatibility"] is not None:
        if data["compatibility"] not in COMPAT:
            fail(422, "相容性只能是直接替換、需改圖或需驗證")
        a.compatibility = data["compatibility"]
    if "note" in data and data["note"] is not None:
        a.note = data["note"].strip()[:1000]
    if "verified" in data and data["verified"] is not None:
        if data["verified"] and a.verified_at is None:
            a.verified_at, a.verified_by_id = utcnow(), user.id
        elif not data["verified"]:
            a.verified_at, a.verified_by_id = None, None
    db.flush()
    audit.log(db, user, "part_alternate", "part", a.part_id, op="update", number=a.part.part_number, alt=a.alt_part.part_number,
              compatibility=a.compatibility, verified=a.verified_at is not None)
    _queue_part(db, a.part)
    return a


def delete_alternate(db: Session, user: User, a: PartAlternate) -> None:
    part = a.part
    audit.log(db, user, "part_alternate", "part", part.id, op="delete", number=part.part_number, alt=a.alt_part.part_number)
    db.delete(a)
    _queue_part(db, part)


# ---------------------------------------------------------------- 影響範圍


def impact(db: Session, part: PurchasedPart) -> dict:
    from app.services import machines, spares

    wu = bom.where_used(db, part=part, recursive=True)
    direct = [{k: x[k] for k in ("id", "number", "base_number", "title", "state", "revision", "released_revision", "quantity", "unit")}
              for x in wu]
    tops: dict[int, dict] = {}
    all_ids: set[int] = set()

    def walk(e: dict) -> None:
        all_ids.add(e["id"])
        ups = [u for u in e.get("used_in") or [] if not u.get("cycle")]
        if not ups:
            tops.setdefault(e["id"], {k: e[k] for k in ("id", "number", "base_number", "title", "state", "revision")})
        for u in ups:
            walk(u)

    for e in wu:
        walk(e)
    docs = db.scalars(select(Document).where(Document.id.in_(all_ids)).options(selectinload(Document.project))).all() if all_ids else []
    projects: dict[int, dict] = {}
    for d in docs:
        if d.project:
            projects.setdefault(d.project.id, {"id": d.project.id, "code": d.project.code, "name": d.project.name})
    shipped = machines.using(db, part_id=part.id)
    model_ids = set(tops) | {x["id"] for x in direct}
    building = db.scalars(select(Machine).where(Machine.status == "building", Machine.model_document_id.in_(model_ids))
                          .order_by(Machine.serial)).all() if model_ids else []
    spare = spares.eol_need(db, part, shipped)  # P47：列為備品的機種與已出貨機台的備品需求
    return {
        "assemblies": direct,
        "tops": sorted(tops.values(), key=lambda x: x["number"]),
        "projects": sorted(projects.values(), key=lambda x: x["code"]),
        "machines": shipped,
        "building": [{"id": m.id, "serial": m.serial, "customer": m.customer} for m in building],
        "spare_models": spare["models"],
        "counts": {
            "assemblies": len(direct), "tops": len(tops), "projects": len(projects), "machines": len(shipped),
            "machine_quantity": sum(x["quantity"] for x in shipped), "building": len(building),
            "spare_models": len(spare["models"]), "spare_quantity": spare["quantity"],
        },
    }


def _counts(db: Session, part: PurchasedPart, cache: dict | None = None) -> dict:
    if cache is not None and part.id in cache:
        return cache[part.id]
    c = impact(db, part)["counts"]
    if cache is not None:
        cache[part.id] = c
    return c


# ---------------------------------------------------------------- 處理案


def open_case(db: Session, user: User, part: PurchasedPart, owner: User | None = None) -> EolCase:
    c = db.scalar(select(EolCase).where(EolCase.part_id == part.id, EolCase.status != "closed"))
    if c:
        return c
    c = EolCase(part_id=part.id, owner_id=owner.id if owner else None, due_date=part.last_buy_date or part.obsolete_date,
                created_by_id=user.id)
    db.add(c)
    db.flush()
    c.number = f"EOL-{c.id:05d}"
    audit.log(db, user, "eol_case_create", "eol_case", c.id, number=c.number, part=part.part_number)
    return c


def create_case(db: Session, user: User, part: PurchasedPart) -> EolCase:
    if (part.lifecycle or "active") == "active":
        fail(409, "量產中的料號不用開停產處理案")
    if db.scalar(select(EolCase.id).where(EolCase.part_id == part.id, EolCase.status != "closed")):
        fail(409, "這個料號已經有未結案的處理案")
    return open_case(db, user, part, owner=user)


def load_case(db: Session, case_id: int) -> EolCase:
    c = db.get(EolCase, case_id)
    if not c:
        fail(404, "找不到停產處理案")
    return c


def _ecn_out(e: ChangeNotice) -> dict:
    return {"id": e.id, "number": e.number, "title": e.title, "status": e.status.value, "executed": e.executed_at is not None}


def case_out(db: Session, c: EolCase, counts: dict | None = None, with_detail: bool = False) -> dict:
    p = c.part
    left = (c.due_date - today()).days if c.due_date else None
    lc = p.lifecycle or "active"
    out = {
        "id": c.id, "number": c.number, "part": part_brief(p), "status": c.status, "status_label": CASE_STATUS.get(c.status, c.status),
        "decision": c.decision or "", "decision_label": DECISION.get(c.decision or "", ""), "alt_part": part_brief(c.alt_part),
        "last_buy_qty": c.last_buy_qty, "owner": _user(c.owner), "due_date": _iso(c.due_date),
        "days_left": left if c.status != "closed" else None, "note": c.note or "",
        "closed_at": _iso(c.closed_at), "closed_by": _user(c.closed_by), "created_by": _user(c.created_by),
        "created_at": _iso(c.created_at), "updated_at": _iso(c.updated_at),
        "ecns": [_ecn_out(e) for e in c.ecns],
        "part_restored": c.status != "closed" and lc not in BAD,
        "counts": counts if counts is not None else _counts(db, p),
    }
    if with_detail:
        imp = impact(db, p)
        out["counts"] = imp["counts"]
        out["impact"] = imp
        out["lifecycle"] = lifecycle_out(p)
        out["alternates"] = [alternate_out(a) for a in sorted(p.alternates, key=_alt_order)]
        out["suggest"] = suggest(p)
    return out


def search_cases(db: Session, status: str | None = None, owner_id: int | None = None, lifecycle: str | None = None,
                 ecn_id: int | None = None, part_id: int | None = None, q: str = "") -> list[dict]:
    stmt = select(EolCase).join(PurchasedPart, EolCase.part_id == PurchasedPart.id).options(
        selectinload(EolCase.part), selectinload(EolCase.alt_part), selectinload(EolCase.owner), selectinload(EolCase.ecns))
    if status == "active":
        stmt = stmt.where(EolCase.status != "closed")
    elif status:
        stmt = stmt.where(EolCase.status == status)
    if owner_id:
        stmt = stmt.where(EolCase.owner_id == owner_id)
    if lifecycle:
        stmt = stmt.where(PurchasedPart.lifecycle == lifecycle)
    if part_id:
        stmt = stmt.where(EolCase.part_id == part_id)
    if ecn_id:
        from app.models import eol_case_ecns

        stmt = stmt.where(EolCase.id.in_(select(eol_case_ecns.c.case_id).where(eol_case_ecns.c.ecn_id == ecn_id)))
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(PurchasedPart.part_number.ilike(like), PurchasedPart.name.ilike(like), EolCase.number.ilike(like),
                              PurchasedPart.manufacturer.ilike(like), PurchasedPart.model_no.ilike(like)))
    cases = db.scalars(stmt).all()
    cache: dict = {}
    out = [case_out(db, c, _counts(db, c.part, cache)) for c in cases]
    out.sort(key=lambda x: (x["status"] == "closed", x["due_date"] is None, x["due_date"] or "", x["number"]))
    return out


def _alt_part(db: Session, c: EolCase, alt_part_id: int | None) -> int | None:
    if alt_part_id is None:
        return None
    alt = db.get(PurchasedPart, alt_part_id)
    if not alt:
        fail(404, "找不到替代料")
    if alt.id == c.part_id:
        fail(422, "替代料不能是停產的料號本身")
    return alt.id


def update_case(db: Session, user: User, c: EolCase, data: dict) -> EolCase:
    if c.status == "closed":
        fail(409, "處理案已結案，請先重開")
    changed = {}
    if "status" in data and data["status"] is not None:
        if data["status"] not in ("open", "in_progress"):
            fail(422, "狀態只能是待處理或處理中；結案請按「結案」")
        c.status = data["status"]
        changed["status"] = c.status
    if "decision" in data:
        d = data["decision"] or ""
        if d and d not in DECISION:
            fail(422, "決定只能是改用替代料、一次買足、重新設計或庫存足夠不處理")
        c.decision = d
        changed["decision"] = d
    if "alt_part_id" in data:
        c.alt_part_id = _alt_part(db, c, data["alt_part_id"])
        changed["alt_part_id"] = c.alt_part_id
    if "last_buy_qty" in data:
        q = data["last_buy_qty"]
        if q is not None and q < 0:
            fail(422, "一次採購量不能是負數")
        c.last_buy_qty = q
        changed["last_buy_qty"] = q
    if "owner_id" in data:
        if data["owner_id"] is not None:
            u = db.get(User, data["owner_id"])
            if not u or not u.is_active:
                fail(404, "找不到負責人")
            if u.id != c.owner_id:
                notify(db, [u], f"停產處理案指派給你：{c.number}", f"{c.part.part_number} {c.part.name}", f"/eol/{c.id}", exclude=user)
        c.owner_id = data["owner_id"]
        changed["owner_id"] = c.owner_id
    if "due_date" in data:
        if data["due_date"] != c.due_date:
            c.reminded_stage = ""
        c.due_date = data["due_date"]
        changed["due_date"] = _iso(c.due_date)
    if "note" in data and data["note"] is not None:
        c.note = data["note"].strip()[:4000]
        changed["note"] = True
    if c.decision and c.status == "open" and "status" not in data:
        c.status = "in_progress"
    c.updated_at = utcnow()
    audit.log(db, user, "eol_case_update", "eol_case", c.id, number=c.number, **{k: v for k, v in changed.items() if k != "note"})
    db.flush()
    return c


def close_case(db: Session, user: User, c: EolCase, note: str = "") -> EolCase:
    if c.status == "closed":
        fail(409, "處理案已經結案")
    if not c.decision:
        fail(422, "結案前要先填決定")
    if c.decision == "replace" and not c.alt_part_id:
        fail(422, "決定改用替代料時要指定替代料")
    if c.decision == "last_buy" and not c.last_buy_qty:
        fail(422, "決定一次買足時要填一次採購量")
    if note and note.strip():
        c.note = ((c.note + "\n") if c.note else "") + note.strip()[:2000]
    c.status, c.closed_at, c.closed_by_id = "closed", utcnow(), user.id
    audit.log(db, user, "eol_case_close", "eol_case", c.id, number=c.number, decision=c.decision)
    notify(db, [c.owner, c.created_by], f"停產處理案已結案：{c.number}",
           f"{c.part.part_number} {c.part.name}：{DECISION[c.decision]}", f"/eol/{c.id}", exclude=user)
    db.flush()
    return c


def reopen_case(db: Session, user: User, c: EolCase, reason: str = "") -> EolCase:
    if c.status != "closed":
        fail(409, "處理案還沒結案")
    if db.scalar(select(EolCase.id).where(EolCase.part_id == c.part_id, EolCase.status != "closed", EolCase.id != c.id)):
        fail(409, "這個料號已經有其他未結案的處理案")
    if not (reason or "").strip():
        fail(422, "重開要寫原因")
    c.status, c.closed_at, c.closed_by_id = "in_progress", None, None
    c.note = ((c.note + "\n") if c.note else "") + f"重開：{reason.strip()[:500]}"
    audit.log(db, user, "eol_case_reopen", "eol_case", c.id, number=c.number, reason=reason.strip()[:500])
    db.flush()
    return c


def create_ecn(db: Session, user: User, c: EolCase, title: str = "", description: str = "") -> ChangeNotice:
    from app.services import changes

    if c.status == "closed":
        fail(409, "處理案已結案，請先重開")
    p = c.part
    released = [x for x in direct_parents(db, p) if x["state"] == "released"]
    if not released:
        fail(422, "沒有已發行的組立用到這個料號，無法開 ECN")
    lc = LIFECYCLE.get(p.lifecycle or "active", "")
    if not description:
        parts = [f"外購件 {p.part_number} {p.name}（{p.manufacturer} {p.model_no}）{lc}".replace("（ ）", "")]
        if p.last_buy_date:
            parts.append(f"最後採購日 {_iso(p.last_buy_date)}")
        if c.alt_part:
            a = next((x for x in p.alternates if x.alt_part_id == c.alt_part_id), None)
            compat = f"（{COMPAT[a.compatibility]}{'，已驗證' if a.verified_at else ''}）" if a else ""
            parts.append(f"改用 {c.alt_part.part_number} {c.alt_part.name}{compat}")
        elif p.alternates:
            parts.append("替代料：" + "、".join(f"{a.alt_part.part_number}（{COMPAT[a.compatibility]}）"
                                              for a in sorted(p.alternates, key=_alt_order)))
        parts.append(f"停產處理案 {c.number}")
        description = "。".join(parts) + "。"
    ecn = changes.create_ecn(db, user, title=title or f"外購件停產：{p.part_number} {p.name}", description=description,
                             document_ids=[x["id"] for x in released])
    c.ecns.append(ecn)
    if c.status == "open":
        c.status = "in_progress"
    audit.log(db, user, "eol_case_ecn", "eol_case", c.id, number=c.number, ecn=ecn.number, op="create")
    db.flush()
    return ecn


def link_ecn(db: Session, user: User, c: EolCase, ecn_id: int) -> None:
    ecn = db.get(ChangeNotice, ecn_id)
    if not ecn:
        fail(404, "找不到 ECN")
    if any(e.id == ecn.id for e in c.ecns):
        fail(409, f"{ecn.number} 已經連結")
    c.ecns.append(ecn)
    audit.log(db, user, "eol_case_ecn", "eol_case", c.id, number=c.number, ecn=ecn.number, op="link")
    db.flush()


def unlink_ecn(db: Session, user: User, c: EolCase, ecn_id: int) -> None:
    ecn = next((e for e in c.ecns if e.id == ecn_id), None)
    if not ecn:
        fail(404, "這張 ECN 沒有連結到處理案")
    c.ecns.remove(ecn)
    audit.log(db, user, "eol_case_ecn", "eol_case", c.id, number=c.number, ecn=ecn.number, op="unlink")
    db.flush()


# ---------------------------------------------------------------- 料號頁


def part_detail(db: Session, part: PurchasedPart) -> dict:
    rev = db.scalars(select(PartAlternate).where(PartAlternate.alt_part_id == part.id).order_by(PartAlternate.id)).all()
    cases = db.scalars(select(EolCase).where(EolCase.part_id == part.id).order_by(EolCase.id.desc())).all()
    imp = impact(db, part)
    return {
        "part": part_brief(part),
        **lifecycle_out(part),
        "alternates": [alternate_out(a) for a in sorted(part.alternates, key=_alt_order)],
        "alternate_of": [alternate_out(a, reverse=True) for a in rev],
        "suggest": suggest(part),
        "impact": imp,
        "cases": [case_out(db, c, imp["counts"]) for c in cases],
        "open_case_id": next((c.id for c in cases if c.status != "closed"), None),
    }


# ---------------------------------------------------------------- 送審檢查、BOM 標示


def flags(db: Session, part_ids: set[int]) -> dict[int, dict]:
    """外購件 id → 生命週期標示（只回傳非量產中的料號）。"""
    if not part_ids:
        return {}
    out = {}
    for p in db.scalars(select(PurchasedPart).where(PurchasedPart.id.in_(part_ids), PurchasedPart.lifecycle != "active")
                        .options(selectinload(PurchasedPart.alternates).selectinload(PartAlternate.alt_part))):
        lc = p.lifecycle
        out[p.id] = {"lifecycle": lc, "lifecycle_label": LIFECYCLE.get(lc, lc), "last_buy_date": _iso(p.last_buy_date),
                     "suggest": suggest(p), "message": message(p)}
    return out


def message(p: PurchasedPart) -> str:
    lc = p.lifecycle or "active"
    if lc == "eol":
        when = f"最後採購日 {_iso(p.last_buy_date)}" if p.last_buy_date else f"停產日 {_iso(p.obsolete_date)}"
        return f"即將停產（{when}）"
    if lc == "obsolete":
        return "已停產"
    return LIFECYCLE.get(lc, lc)


# ---------------------------------------------------------------- 提醒


def _rank(stage: str) -> int:
    if not stage:
        return 0
    if stage == "overdue":
        return 10**6
    try:
        return 1000 - int(stage)
    except ValueError:
        return 0


def send_reminders(db: Session, now: date | None = None) -> dict:
    now = now or today()
    cfg = get_config(db)
    if not cfg["remind"]:
        return {"eol_reminders": 0}
    days = sorted(cfg["remind_days"])  # 小到大
    admins = None
    sent = 0
    for c in db.scalars(select(EolCase).where(EolCase.status != "closed", EolCase.due_date.is_not(None))
                        .options(selectinload(EolCase.part), selectinload(EolCase.owner))):
        left = (c.due_date - now).days
        if left < 0:
            stage = "overdue"
        else:
            stage = next((str(d) for d in days if left <= d), "")
        if not stage or _rank(stage) <= _rank(c.reminded_stage or ""):
            continue
        p = c.part
        if stage == "overdue":
            title = f"停產處理逾期：{p.part_number} {p.name}"
            body = f"{c.number} 預定日 {_iso(c.due_date)} 已過 {-left} 天，還沒結案。"
        else:
            title = f"停產處理剩 {left} 天：{p.part_number} {p.name}"
            body = f"{c.number} 預定日 {_iso(c.due_date)}（{message(p)}），還剩 {left} 天。"
        if c.owner and c.owner.is_active:
            to = [c.owner]
        else:
            if admins is None:
                admins = db.scalars(select(User).where(User.role == Role.admin, User.is_active.is_(True))).all()
            to = admins
        notify(db, to, title, body, f"/eol/{c.id}")
        c.reminded_stage = stage
        sent += 1
    db.flush()
    return {"eol_reminders": sent}


# ---------------------------------------------------------------- 總覽與匯出


def overview(db: Session) -> dict:
    counts = {k: 0 for k in LIFECYCLE}
    for lc, in db.execute(select(PurchasedPart.lifecycle)):
        counts[lc or "active"] = counts.get(lc or "active", 0) + 1
    case_counts = {k: 0 for k in CASE_STATUS}
    for st, in db.execute(select(EolCase.status)):
        case_counts[st] = case_counts.get(st, 0) + 1
    cases = search_cases(db, status="active")
    now = today()
    countdown = [x for x in cases if x["due_date"]]
    risky = db.scalars(select(PurchasedPart).where(PurchasedPart.lifecycle != "active")
                       .options(selectinload(PurchasedPart.alternates).selectinload(PartAlternate.alt_part))).all()
    cache: dict = {}
    top = []
    for p in risky:
        c = _counts(db, p, cache)
        if c["assemblies"] or c["machines"]:
            top.append({**part_brief(p), **c, "suggest": suggest(p)})
    top.sort(key=lambda x: (-(x["assemblies"] + x["machines"]), x["part_number"]))
    return {
        "lifecycle": [{"key": k, "label": LIFECYCLE[k], "count": counts.get(k, 0)} for k in LIFECYCLE],
        "cases": [{"key": k, "label": CASE_STATUS[k], "count": case_counts.get(k, 0)} for k in CASE_STATUS],
        "open_cases": case_counts["open"] + case_counts["in_progress"],
        "due_30": sum(1 for x in countdown if 0 <= x["days_left"] <= 30),
        "overdue": sum(1 for x in countdown if x["days_left"] < 0),
        "countdown": countdown[:50],
        "top": top[:20],
        "today": now.isoformat(),
    }


def _sheet(wb, title, header, rows, widths, first=False):
    from app.services.ecn_effectivity import _sheet as sheet

    return sheet(wb, title, header, rows, widths, first)


def _save(wb) -> bytes:
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_list(db: Session) -> bytes:
    from openpyxl import Workbook

    parts = db.scalars(select(PurchasedPart).where(PurchasedPart.lifecycle != "active").order_by(PurchasedPart.part_number)
                       .options(selectinload(PurchasedPart.alternates).selectinload(PartAlternate.alt_part))).all()
    cases: dict[int, EolCase] = {}
    for c in db.scalars(select(EolCase).order_by(EolCase.id)):
        if c.part_id not in cases or c.status != "closed":
            cases[c.part_id] = c
    now = today()
    rows = []
    for p in parts:
        cnt = _counts(db, p)
        c = cases.get(p.id)
        rows.append([
            p.part_number, p.name, p.manufacturer, p.model_no, LIFECYCLE.get(p.lifecycle, p.lifecycle), _iso(p.eol_notice_date) or "",
            _iso(p.last_buy_date) or "", _iso(p.obsolete_date) or "", (p.last_buy_date - now).days if p.last_buy_date else "",
            "、".join(f"{a.alt_part.part_number}（{COMPAT.get(a.compatibility, '')}{'，已驗證' if a.verified_at else ''}）"
                     for a in sorted(p.alternates, key=_alt_order)),
            cnt["assemblies"], cnt["tops"], cnt["machines"], cnt["machine_quantity"],
            c.number if c else "", CASE_STATUS.get(c.status, "") if c else "", DECISION.get(c.decision or "", "") if c else "",
            c.owner.display_name if c and c.owner else "", p.lifecycle_source or "", p.lifecycle_note or "",
        ])
    wb = Workbook()
    _sheet(wb, "停產料號", ["料號", "品名", "廠牌", "型號", "生命週期", "停產通知日", "最後採購日", "停產日", "剩餘天數", "替代料",
                        "影響組立", "頂層組立", "已出貨機台", "機台用量", "處理案", "處理狀態", "決定", "負責人", "通知來源", "說明"],
           rows, [16, 24, 12, 16, 12, 12, 12, 12, 8, 36, 8, 8, 10, 8, 12, 10, 14, 10, 14, 30], first=True)
    return _save(wb)


def export_case(db: Session, c: EolCase) -> bytes:
    from openpyxl import Workbook

    d = case_out(db, c, with_detail=True)
    p, imp = d["part"], d["impact"]
    wb = Workbook()
    _sheet(wb, "處理案", ["項目", "內容"], [
        ["處理案", d["number"]], ["料號", f"{p['part_number']} {p['name']}"], ["廠牌型號", f"{p['manufacturer']} {p['model_no']}"],
        ["生命週期", p["lifecycle_label"]], ["最後採購日", p["last_buy_date"] or ""], ["停產日", p["obsolete_date"] or ""],
        ["狀態", d["status_label"]], ["決定", d["decision_label"]],
        ["改用", f"{d['alt_part']['part_number']} {d['alt_part']['name']}" if d["alt_part"] else ""],
        ["一次採購量", d["last_buy_qty"] if d["last_buy_qty"] is not None else ""],
        ["負責人", d["owner"]["display_name"] if d["owner"] else ""], ["預定日", d["due_date"] or ""],
        ["ECN", "、".join(e["number"] for e in d["ecns"])], ["說明", d["note"]],
    ], [14, 60], first=True)
    _sheet(wb, "替代料", ["料號", "品名", "相容性", "已驗證", "生命週期", "說明"], [
        [a["part"]["part_number"], a["part"]["name"], a["compatibility_label"], "是" if a["verified"] else "", a["part"]["lifecycle_label"],
         a["note"]] for a in d["alternates"]
    ], [16, 24, 10, 8, 12, 40])
    _sheet(wb, "直接用到的組立", ["圖號", "名稱", "狀態", "數量", "單位"], [
        [x["number"], x["title"], x["state"], x["quantity"], x["unit"]] for x in imp["assemblies"]
    ], [18, 30, 10, 8, 8])
    _sheet(wb, "頂層組立", ["圖號", "名稱", "狀態"], [[x["number"], x["title"], x["state"]] for x in imp["tops"]], [18, 30, 10])
    _sheet(wb, "專案", ["代號", "名稱"], [[x["code"], x["name"]] for x in imp["projects"]], [14, 30])
    _sheet(wb, "已出貨機台", ["序號", "機種", "客戶", "狀態", "出貨日", "用量"], [
        [x["serial"], x["model"]["doc_number"] if x.get("model") else "", x["customer"], x["status_label"], x["shipped_on"] or "",
         x["quantity"]] for x in imp["machines"]
    ], [14, 16, 18, 10, 12, 8])
    return _save(wb)

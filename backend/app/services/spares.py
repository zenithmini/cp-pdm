"""機台備品清單（P47）。

- 機種（頂層組立）定義建議備品：易損件、關鍵備品、消耗品；數量每台固定或依裝用量比例（進位）
- 依每台出貨機台凍結的實際組態（P45）算出備品清單：零件用機台上的版次，落後最新版與待改裝時標示；外購件停產時標示並建議替代料（P46）
- 多台機台彙總成備品報價單（草稿 → 已報價 → 已下單），下單時送 ERP
"""

import io
import math
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    Document,
    Item,
    Machine,
    MachineRetrofit,
    PurchasedPart,
    SpareDef,
    SpareQuote,
    SpareQuoteLine,
    User,
    number_with_revision,
    utcnow,
)
from app.services import audit, bom
from app.services.versioning import VersioningError

CATEGORY = {"wear": "易損件", "critical": "關鍵備品", "consumable": "消耗品"}
CAT_ORDER = {"critical": 0, "wear": 1, "consumable": 2}
QTY_MODE = {"fixed": "每台固定", "ratio": "裝用量比例"}
QUOTE_STATUS = {"draft": "草稿", "sent": "已報價", "ordered": "已下單", "cancelled": "取消"}
LIFECYCLE_BAD = ("eol", "obsolete")


def fail(status: int, message: str):
    raise VersioningError(status, message)


def _iso(v) -> str | None:
    if not v:
        return None
    return bom._aware(v).isoformat() if hasattr(v, "hour") else v.isoformat()


def _num(v: float) -> float | int:
    return int(v) if float(v).is_integer() else round(v, 4)


# ---------------------------------------------------------------- 備品定義


def load_model(db: Session, doc_id: int) -> Document:
    d = db.get(Document, doc_id)
    if not d:
        fail(404, "找不到文件")
    return d


def rule_text(d: SpareDef) -> str:
    if d.qty_mode == "ratio":
        return f"裝用量 × {_num(d.qty_value)}（進位）"
    return f"每台 {_num(d.qty_value)}"


def def_out(d: SpareDef) -> dict:
    if d.document:
        target = {"kind": "document", "target_id": d.document.id, "number": d.document.doc_number, "name": d.document.title,
                  "link": f"/documents/{d.document.id}"}
    else:
        p = d.part
        target = {"kind": "part", "target_id": p.id, "number": p.part_number, "name": p.name, "link": f"/parts/{p.id}",
                  "lifecycle": p.lifecycle or "active"}
    return {
        **target, "id": d.id, "model_document_id": d.model_document_id, "category": d.category,
        "category_label": CATEGORY.get(d.category, d.category), "qty_mode": d.qty_mode, "qty_value": d.qty_value,
        "rule_text": rule_text(d), "interval_months": d.interval_months, "note": d.note or "",
        "created_by": {"id": d.created_by.id, "display_name": d.created_by.display_name} if d.created_by else None,
    }


def defs(db: Session, model_id: int) -> list[SpareDef]:
    rows = db.scalars(select(SpareDef).where(SpareDef.model_document_id == model_id)
                      .options(selectinload(SpareDef.document), selectinload(SpareDef.part), selectinload(SpareDef.created_by))).all()
    return sorted(rows, key=lambda d: (CAT_ORDER.get(d.category, 9), (d.document.doc_number if d.document else d.part.part_number)))


def _validate(category: str | None, qty_mode: str | None, qty_value: float | None, interval: int | None) -> None:
    if category is not None and category not in CATEGORY:
        fail(422, "類別只能是易損件、關鍵備品或消耗品")
    if qty_mode is not None and qty_mode not in QTY_MODE:
        fail(422, "數量規則只能是每台固定或裝用量比例")
    if qty_value is not None:
        if qty_value <= 0:
            fail(422, "建議數量要大於 0")
        if qty_mode == "ratio" and qty_value > 10:
            fail(422, "比例不能超過 10 倍")
    if interval is not None and not 1 <= interval <= 240:
        fail(422, "更換週期要在 1～240 個月之間")


def _exists(db: Session, model_id: int, document_id: int | None, part_id: int | None) -> bool:
    stmt = select(SpareDef.id).where(SpareDef.model_document_id == model_id)
    stmt = stmt.where(SpareDef.document_id == document_id) if document_id else stmt.where(SpareDef.part_id == part_id)
    return db.scalar(stmt) is not None


def add_def(db: Session, user: User, model: Document, data: dict) -> SpareDef:
    doc_id, part_id = data.get("document_id"), data.get("part_id")
    if bool(doc_id) == bool(part_id):
        fail(422, "請指定一個零件或外購件")
    category, mode = data.get("category") or "wear", data.get("qty_mode") or "fixed"
    value = data.get("qty_value") if data.get("qty_value") is not None else 1
    _validate(category, mode, value, data.get("interval_months"))
    if doc_id:
        d = db.get(Document, doc_id)
        if not d:
            fail(404, "找不到零件")
        if d.id == model.id:
            fail(422, "備品不能是機種本身")
        label = d.doc_number
    else:
        p = db.get(PurchasedPart, part_id)
        if not p:
            fail(404, "找不到外購件")
        label = p.part_number
    if _exists(db, model.id, doc_id, part_id):
        fail(409, f"{label} 已經是這個機種的備品")
    sd = SpareDef(model_document_id=model.id, document_id=doc_id, part_id=part_id, category=category, qty_mode=mode, qty_value=value,
                  interval_months=data.get("interval_months"), note=(data.get("note") or "").strip()[:1000], created_by_id=user.id)
    db.add(sd)
    db.flush()
    audit.log(db, user, "spare_def_create", "document", model.id, model=model.doc_number, item=label, category=category,
              rule=f"{mode}:{value}")
    return sd


def load_def(db: Session, def_id: int) -> SpareDef:
    d = db.get(SpareDef, def_id)
    if not d:
        fail(404, "找不到備品定義")
    return d


def update_def(db: Session, user: User, d: SpareDef, data: dict) -> SpareDef:
    mode = data.get("qty_mode") or d.qty_mode
    value = data.get("qty_value") if data.get("qty_value") is not None else d.qty_value
    _validate(data.get("category"), mode, value, data.get("interval_months"))
    if data.get("category"):
        d.category = data["category"]
    d.qty_mode, d.qty_value = mode, value
    if "interval_months" in data:
        d.interval_months = data["interval_months"]
    if data.get("note") is not None:
        d.note = data["note"].strip()[:1000]
    db.flush()
    audit.log(db, user, "spare_def_update", "document", d.model_document_id, item=def_out(d)["number"], category=d.category,
              rule=f"{d.qty_mode}:{d.qty_value}")
    return d


def delete_def(db: Session, user: User, d: SpareDef) -> None:
    audit.log(db, user, "spare_def_delete", "document", d.model_document_id, item=def_out(d)["number"])
    db.delete(d)
    db.flush()


def candidates(db: Session, model: Document) -> list[dict]:
    """從機種 BOM（最新發行版，沒有時用最新版本，展開到底）帶入的候選。"""
    version = bom.structure_version(model)
    if not version or not version.bom_lines:
        fail(422, "這份文件沒有 BOM")
    tree = bom.expand(db, model, version)
    found: dict[tuple, dict] = {}
    for n in bom.iter_nodes(tree["lines"]):
        if n.get("document"):
            key, d = ("document", n["document"]["id"]), n["document"]
            number, name = d["base_number"] or n["number"], d["title"]
        elif n.get("part"):
            key, d = ("part", n["part"]["id"]), n["part"]
            number, name = d["number"], d["title"]
        else:
            continue
        e = found.get(key)
        if e:
            e["quantity"] += n["total_quantity"]
            continue
        found[key] = {"kind": key[0], "id": key[1], "number": number, "name": name, "quantity": n["total_quantity"], "unit": n["unit"],
                      "has_bom": n.get("has_bom", False)}
    existing = {("document", d.document_id) if d.document_id else ("part", d.part_id) for d in defs(db, model.id)}
    pids = [k[1] for k in found if k[0] == "part"]
    cats = dict(db.execute(select(PurchasedPart.id, PurchasedPart.spare_category).where(PurchasedPart.id.in_(pids))).all()) if pids else {}
    out = []
    for key, e in found.items():
        cat = cats.get(e["id"], "") if key[0] == "part" else ""
        out.append({**e, "quantity": _num(e["quantity"]), "defined": key in existing, "suggested": bool(cat) and key not in existing,
                    "default_category": cat or "wear"})
    out.sort(key=lambda x: (not x["suggested"], x["defined"], x["kind"] != "part", x["number"]))
    return out


def bulk_add(db: Session, user: User, model: Document, items: list[dict]) -> int:
    n = 0
    for it in items:
        key = {"document_id": it.get("document_id"), "part_id": it.get("part_id")}
        if _exists(db, model.id, key["document_id"], key["part_id"]):
            continue
        add_def(db, user, model, it)
        n += 1
    return n


def spare_models(db: Session, part_id: int) -> list[dict]:
    rows = db.scalars(select(SpareDef).where(SpareDef.part_id == part_id).options(selectinload(SpareDef.model_document))).all()
    return [{"id": d.model_document.id, "number": d.model_document.doc_number, "title": d.model_document.title,
             "category": d.category, "category_label": CATEGORY.get(d.category, d.category), "rule_text": rule_text(d)}
            for d in rows]


def quantity(d: SpareDef, installed: float) -> float:
    if d.qty_mode == "ratio":
        return max(1, math.ceil(installed * d.qty_value - 1e-9))
    return d.qty_value


# ---------------------------------------------------------------- 單台備品清單


def _config_usage(m: Machine) -> dict[tuple, dict]:
    used: dict[tuple, dict] = {}
    for ln in m.config_lines:
        if ln.level == 0:
            continue
        if ln.document_id:
            key = ("document", ln.document_id)
        elif ln.part_id:
            key = ("part", ln.part_id)
        else:
            continue
        e = used.setdefault(key, {"quantity": 0.0, "revisions": [], "unit": ln.unit, "number": ln.number, "name": ln.name})
        e["quantity"] += ln.total_quantity
        if ln.revision and ln.revision not in e["revisions"]:
            e["revisions"].append(ln.revision)
    return used


def machine_spares(db: Session, m: Machine) -> dict:
    from app.services import machines, part_eol

    if not m.config_frozen_at:
        fail(409, f"機台 {m.serial} 還沒凍結組態，無法產生備品清單")
    used = _config_usage(m)
    ds = defs(db, m.model_document_id)
    pids = {d.part_id for d in ds if d.part_id}
    flags = part_eol.flags(db, pids)
    item_cost = {}
    doc_numbers = {d.document.doc_number for d in ds if d.document}
    if doc_numbers:
        item_cost = dict(db.execute(select(Item.number, Item.unit_cost).where(Item.number.in_(doc_numbers))).all())
    pending: dict[int, list[str]] = defaultdict(list)
    for r in db.scalars(select(MachineRetrofit).where(MachineRetrofit.machine_id == m.id, MachineRetrofit.status == "pending")
                        .options(selectinload(MachineRetrofit.ecn_item))):
        pending[r.ecn_item.document_id].append(r.ecn_item.ecn.number)
    lines, unused = [], []
    for d in ds:
        key = ("document", d.document_id) if d.document_id else ("part", d.part_id)
        u = used.get(key)
        base = def_out(d)
        if not u:
            unused.append({**base, "reason": "這台沒有用到"})
            continue
        qty = quantity(d, u["quantity"])
        ln = {"def_id": d.id, "kind": key[0], "id": key[1], "category": d.category, "category_label": base["category_label"],
              "rule_text": base["rule_text"], "interval_months": d.interval_months, "installed": _num(u["quantity"]),
              "quantity": _num(qty), "unit": u["unit"], "note": d.note or "", "warnings": [], "link": base["link"]}
        if d.document:
            doc = d.document
            rev = u["revisions"][0] if u["revisions"] else doc.revision
            rel = doc.latest_released_version
            latest = rel.revision if rel else None
            ln.update(number=number_with_revision(doc, rev), base_number=doc.doc_number, name=doc.title, revision=rev,
                      latest_revision=latest, lag=bool(latest and rev and latest != rev), pending_ecns=pending.get(doc.id, []),
                      unit_price=item_cost.get(doc.doc_number), lead_time_days=None, lifecycle="", suggest="")
            if len(u["revisions"]) > 1:
                ln["warnings"].append(f"機台上有 {'、'.join(u['revisions'])} 版混用，請確認")
            if ln["lag"]:
                ecn = f"，{'、'.join(ln['pending_ecns'])} 待改裝" if ln["pending_ecns"] else ""
                ln["warnings"].append(f"機台用 {rev} 版，最新 {latest} 版{ecn}")
        else:
            p = d.part
            f = flags.get(p.id)
            ln.update(number=p.part_number, base_number=p.part_number, name=p.name, revision="", latest_revision=None, lag=False,
                      pending_ecns=[], unit_price=p.unit_price, lead_time_days=p.lead_time_days,
                      lifecycle=p.lifecycle or "active", suggest=f["suggest"] if f else "")
            if f and f["lifecycle"] in LIFECYCLE_BAD:
                alt = f"，建議改用 {f['suggest']}" if f["suggest"] else ""
                ln["warnings"].append(f"{f['message']}{alt}")
        ln["amount"] = round(ln["quantity"] * ln["unit_price"], 2) if ln["unit_price"] is not None else None
        lines.append(ln)
    return {
        "machine": {**machines._machine_brief(m), "model": {"id": m.model_document.id, "doc_number": m.model_document.doc_number,
                                                            "title": m.model_document.title}},
        "lines": lines,
        "unused": unused,
        "defined": len(ds),
        "total": round(sum(x["amount"] for x in lines if x["amount"] is not None), 2),
        "missing_price": sum(1 for x in lines if x["unit_price"] is None),
        "warnings": sum(1 for x in lines if x["warnings"]),
    }


def load_machine(db: Session, mid: int) -> Machine:
    m = db.scalar(select(Machine).where(Machine.id == mid).options(selectinload(Machine.config_lines),
                                                                    selectinload(Machine.model_document)))
    if not m:
        fail(404, "找不到機台")
    return m


def preview(db: Session, machine_ids: list[int]) -> dict:
    """多台彙總：同料號同版次合併數量，版次不同分列。"""
    ids = list(dict.fromkeys(machine_ids))
    if not ids:
        fail(422, "請選機台")
    if len(ids) > 200:
        fail(422, "一次最多 200 台")
    ms = [load_machine(db, i) for i in ids]
    not_frozen = [m.serial for m in ms if not m.config_frozen_at]
    if not_frozen:
        fail(409, f"機台 {'、'.join(not_frozen)} 還沒凍結組態")
    merged: dict[tuple, dict] = {}
    for m in ms:
        for ln in machine_spares(db, m)["lines"]:
            key = (ln["kind"], ln["id"], ln["revision"])
            e = merged.get(key)
            if e:
                e["quantity"] = _num(e["quantity"] + ln["quantity"])
                e["machines"].append(m.serial)
                for w in ln["warnings"]:
                    if w not in e["warnings"]:
                        e["warnings"].append(w)
                continue
            merged[key] = {k: ln[k] for k in ("kind", "id", "number", "name", "revision", "category", "category_label", "quantity",
                                              "unit", "unit_price", "lead_time_days", "lifecycle", "suggest", "lag", "link")}
            merged[key]["warnings"] = list(ln["warnings"])
            merged[key]["machines"] = [m.serial]
    lines = sorted(merged.values(), key=lambda x: (CAT_ORDER.get(x["category"], 9), x["number"]))
    for x in lines:
        x["amount"] = round(x["quantity"] * x["unit_price"], 2) if x["unit_price"] is not None else None
    customers = sorted({m.customer for m in ms if m.customer})
    return {
        "machines": [{"id": m.id, "serial": m.serial, "customer": m.customer} for m in ms],
        "customer": customers[0] if len(customers) == 1 else "",
        "lines": lines,
        "total": round(sum(x["amount"] for x in lines if x["amount"] is not None), 2),
    }


# ---------------------------------------------------------------- 報價單


def load_quote(db: Session, qid: int) -> SpareQuote:
    q = db.scalar(select(SpareQuote).where(SpareQuote.id == qid).options(selectinload(SpareQuote.lines)))
    if not q:
        fail(404, "找不到備品報價單")
    return q


def create_quote(db: Session, user: User, machine_ids: list[int], customer: str | None = None, note: str = "") -> SpareQuote:
    pv = preview(db, machine_ids)
    if not pv["lines"]:
        fail(422, "這些機台沒有定義備品，請先在機種文件的「備品」分頁設定")
    q = SpareQuote(customer=(customer if customer is not None else pv["customer"]).strip()[:100],
                   machine_ids=[m["id"] for m in pv["machines"]], note=(note or "").strip()[:4000], created_by_id=user.id)
    for i, x in enumerate(pv["lines"], 1):
        q.lines.append(SpareQuoteLine(
            seq=i, kind=x["kind"], document_id=x["id"] if x["kind"] == "document" else None,
            part_id=x["id"] if x["kind"] == "part" else None, number=x["number"], name=x["name"][:255], revision=x["revision"] or "",
            category=x["category"], quantity=x["quantity"], unit=x["unit"], unit_price=x["unit_price"], lead_time_days=x["lead_time_days"],
            lifecycle=x["lifecycle"] or "", machines="、".join(x["machines"])[:500], note="；".join(x["warnings"])[:2000]))
    db.add(q)
    db.flush()
    q.number = f"SQ-{q.id:05d}"
    audit.log(db, user, "spare_quote_create", "spare_quote", q.id, number=q.number, customer=q.customer,
              machines=[m["serial"] for m in pv["machines"]])
    return q


def create_quote_from_lines(db: Session, user: User, m: Machine, lines: list[dict], note: str = "") -> SpareQuote:
    """P77：服務工單保固外的更換零件開報價單。lines：kind、document_id／part_id、number、name、revision、quantity、unit、
    unit_price、lead_time_days、lifecycle、note。"""
    if not lines:
        fail(422, "沒有要計價的零件")
    q = SpareQuote(customer=(m.customer or "").strip()[:100], machine_ids=[m.id], note=(note or "").strip()[:4000], created_by_id=user.id)
    for i, x in enumerate(lines, 1):
        q.lines.append(SpareQuoteLine(
            seq=i, kind=x["kind"], document_id=x.get("document_id"), part_id=x.get("part_id"), number=x["number"][:64],
            name=(x.get("name") or "")[:255], revision=x.get("revision") or "", category="", quantity=x["quantity"],
            unit=x.get("unit") or "PCS", unit_price=x.get("unit_price"), lead_time_days=x.get("lead_time_days"),
            lifecycle=x.get("lifecycle") or "", machines=m.serial, note=(x.get("note") or "")[:2000]))
    db.add(q)
    db.flush()
    q.number = f"SQ-{q.id:05d}"
    audit.log(db, user, "spare_quote_create", "spare_quote", q.id, number=q.number, customer=q.customer, machines=[m.serial])
    return q


def _line_out(ln: SpareQuoteLine) -> dict:
    return {
        "id": ln.id, "seq": ln.seq, "kind": ln.kind, "document_id": ln.document_id, "part_id": ln.part_id, "number": ln.number,
        "name": ln.name, "revision": ln.revision, "category": ln.category, "category_label": CATEGORY.get(ln.category, ""),
        "quantity": _num(ln.quantity), "unit": ln.unit, "unit_price": ln.unit_price, "lead_time_days": ln.lead_time_days,
        "lifecycle": ln.lifecycle, "machines": ln.machines, "note": ln.note,
        "amount": round(ln.quantity * ln.unit_price, 2) if ln.unit_price is not None else None,
        "link": f"/documents/{ln.document_id}" if ln.document_id else f"/parts/{ln.part_id}" if ln.part_id else None,
    }


def quote_out(db: Session, q: SpareQuote, detail: bool = False) -> dict:
    lines = [_line_out(ln) for ln in q.lines]
    ms = db.scalars(select(Machine).where(Machine.id.in_(q.machine_ids or []))).all() if q.machine_ids else []
    serials = sorted(m.serial for m in ms)
    out = {
        "id": q.id, "number": q.number, "customer": q.customer, "status": q.status, "status_label": QUOTE_STATUS.get(q.status, q.status),
        "currency": q.currency, "valid_until": _iso(q.valid_until), "note": q.note or "",
        "machines": [{"id": m.id, "serial": m.serial} for m in sorted(ms, key=lambda m: m.serial)], "machine_serials": serials,
        "line_count": len(lines), "total": round(sum(x["amount"] for x in lines if x["amount"] is not None), 2),
        "missing_price": sum(1 for x in lines if x["unit_price"] is None),
        "sent_at": _iso(q.sent_at), "ordered_at": _iso(q.ordered_at), "created_at": _iso(q.created_at), "updated_at": _iso(q.updated_at),
        "created_by": {"id": q.created_by.id, "display_name": q.created_by.display_name} if q.created_by else None,
    }
    if detail:
        out["lines"] = lines
        out["warnings"] = [{"number": x["number"], "name": x["name"], "message": x["note"]} for x in lines if x["note"]]
    return out


def search_quotes(db: Session, status: str | None = None, q: str = "", machine_id: int | None = None) -> list[dict]:
    stmt = select(SpareQuote).options(selectinload(SpareQuote.lines), selectinload(SpareQuote.created_by)).order_by(SpareQuote.id.desc())
    if status:
        stmt = stmt.where(SpareQuote.status == status)
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(SpareQuote.customer.ilike(like) | SpareQuote.number.ilike(like))
    rows = db.scalars(stmt).all()
    if machine_id:
        rows = [r for r in rows if machine_id in (r.machine_ids or [])]
    return [quote_out(db, r) for r in rows]


def update_quote(db: Session, user: User, q: SpareQuote, data: dict) -> SpareQuote:
    if q.status != "draft":
        fail(409, "只有草稿可以修改，請先退回草稿")
    for k in ("customer", "currency", "note"):
        if data.get(k) is not None:
            setattr(q, k, data[k].strip()[: {"customer": 100, "currency": 8, "note": 4000}[k]])
    if "valid_until" in data:
        q.valid_until = data["valid_until"]
    if data.get("lines") is not None:
        old = {ln.id: ln for ln in q.lines}
        new_lines = []
        for i, x in enumerate(data["lines"], 1):
            qty = x.get("quantity")
            if qty is None or qty <= 0:
                fail(422, f"第 {i} 列數量要大於 0")
            if x.get("unit_price") is not None and x["unit_price"] < 0:
                fail(422, f"第 {i} 列單價不能是負數")
            src = old.pop(x["id"], None) if x.get("id") else None
            if x.get("id") and src is None:
                fail(404, f"第 {i} 列不在這張報價單")
            if src is None:
                if not (x.get("number") or "").strip():
                    fail(422, f"第 {i} 列要填料號")
                src = SpareQuoteLine(kind="manual", number=x["number"].strip()[:64], name=(x.get("name") or "").strip()[:255],
                                     unit=(x.get("unit") or "PCS")[:16])
            src.seq, src.quantity, src.unit_price = i, qty, x.get("unit_price")
            if x.get("note") is not None:
                src.note = x["note"][:2000]
            if "lead_time_days" in x:
                src.lead_time_days = x["lead_time_days"]
            new_lines.append(src)
        if not new_lines:
            fail(422, "報價單至少要有一列")
        q.lines[:] = new_lines
    q.updated_at = utcnow()
    db.flush()
    audit.log(db, user, "spare_quote_update", "spare_quote", q.id, number=q.number, fields=sorted(k for k in data if k != "lines"),
              lines=len(q.lines))
    return q


TRANSITIONS = {
    "draft": {"sent", "cancelled"},
    "sent": {"ordered", "draft", "cancelled"},
    "ordered": set(),
    "cancelled": set(),
}


def erp_payload(db: Session, q: SpareQuote) -> dict:
    out = quote_out(db, q, detail=True)
    return {
        "number": q.number, "customer": q.customer, "currency": q.currency, "machines": out["machine_serials"],
        "ordered_at": out["ordered_at"], "total": out["total"],
        "lines": [{"seq": x["seq"], "number": x["number"], "name": x["name"], "revision": x["revision"] or None, "kind": x["kind"],
                   "quantity": x["quantity"], "unit": x["unit"], "unit_price": x["unit_price"]} for x in out["lines"]],
    }


def set_status(db: Session, user: User, q: SpareQuote, status: str, reason: str = "") -> SpareQuote:
    from app.services import erp

    if status not in QUOTE_STATUS:
        fail(422, "狀態只能是草稿、已報價、已下單或取消")
    if status not in TRANSITIONS.get(q.status, set()):
        fail(409, f"{QUOTE_STATUS[q.status]}不能改成{QUOTE_STATUS[status]}")
    reason = (reason or "").strip()
    if q.status == "sent" and status == "draft" and not reason:
        fail(422, "退回草稿要寫原因")
    if status == "sent" and not q.lines:
        fail(422, "報價單沒有明細")
    old = q.status
    q.status = status
    now = utcnow()
    if status == "sent":
        q.sent_at = now
    elif status == "ordered":
        q.ordered_at = now
    elif status == "draft":
        q.sent_at = None
    if reason:
        q.note = ((q.note + "\n") if q.note else "") + f"{QUOTE_STATUS[status]}：{reason[:500]}"
    q.updated_at = now
    db.flush()
    audit.log(db, user, "spare_quote_status", "spare_quote", q.id, number=q.number, status=status, old=old, reason=reason[:500])
    if status == "ordered":
        erp.queue(db, "spare_quote", q, "spare.ordered", erp_payload(db, q))
    return q


# ---------------------------------------------------------------- 停產（P46）


def eol_need(db: Session, part: PurchasedPart, shipped: list[dict]) -> dict:
    """這個外購件被哪些機種列為備品，以及已出貨機台依備品規則需要的數量合計。"""
    ds = db.scalars(select(SpareDef).where(SpareDef.part_id == part.id).options(selectinload(SpareDef.model_document))).all()
    by_model = {d.model_document_id: d for d in ds}
    need = 0.0
    for m in shipped:
        d = by_model.get((m.get("model") or {}).get("id"))
        if d:
            need += quantity(d, m["quantity"])
    return {
        "models": [{"id": d.model_document.id, "number": d.model_document.doc_number, "title": d.model_document.title,
                    "category_label": CATEGORY.get(d.category, ""), "rule_text": rule_text(d)} for d in ds],
        "quantity": _num(need),
    }


# ---------------------------------------------------------------- 匯出


def _sheet(wb, title, header, rows, widths, first=False):
    from app.services.ecn_effectivity import _sheet as sheet

    return sheet(wb, title, header, rows, widths, first)


def _save(wb) -> bytes:
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _ref(x: dict) -> tuple[str, int | None] | None:
    if x.get("kind") == "document":
        return "document", x.get("document_id") or x.get("id")
    if x.get("kind") == "part":
        return "part", x.get("part_id") or x.get("id")
    return None


def export_machine(data: dict, db: Session | None = None, lang: str = "zh-TW", bilingual: bool = False) -> bytes:
    """機台備品清單；P84：lang 為 en／zh-CN 時名稱換成譯名（雙語時多一欄），缺譯名標黃。"""
    from openpyxl import Workbook

    from app.services import i18n

    header = ["類別", "圖號／料號", "名稱", "版次", "裝用量", "建議數量", "單位", "單價", "金額", "交期（天）", "更換週期（月）", "提醒", "說明"]
    rows = [
        [x["category_label"], x["number"], x["name"], x["revision"] or "", x["installed"], x["quantity"], x["unit"],
         x["unit_price"] if x["unit_price"] is not None else "", x["amount"] if x["amount"] is not None else "",
         x["lead_time_days"] if x["lead_time_days"] is not None else "", x["interval_months"] or "", "；".join(x["warnings"]), x["note"]]
        for x in data["lines"]
    ]
    widths = [10, 18, 28, 6, 8, 8, 6, 10, 12, 10, 12, 40, 30]
    header, rows, widths, yellow = i18n.localize_table(db, lang, bilingual, header, rows, widths, 2,
                                                       [_ref(x) for x in data["lines"]], label_cols=(0,))
    wb = Workbook()
    ws = _sheet(wb, i18n.label("備品清單", lang), header, rows, widths, first=True)
    i18n.mark_yellow(ws, yellow, 3 if bilingual else 2)
    return _save(wb)


def export_quote(db: Session, q: SpareQuote, lang: str = "zh-TW", bilingual: bool = False) -> bytes:
    from openpyxl import Workbook

    from app.services import i18n

    d = quote_out(db, q, detail=True)
    wb = Workbook()
    rows = [[x["seq"], x["number"], x["name"], x["revision"] or "", x["category_label"], x["quantity"], x["unit"],
             x["unit_price"] if x["unit_price"] is not None else "", x["amount"] if x["amount"] is not None else "",
             x["lead_time_days"] if x["lead_time_days"] is not None else "", x["machines"]] for x in d["lines"]]
    rows.append(["", "", "合計", "", "", "", "", "", d["total"], "", ""])
    refs = [_ref(x) for x in d["lines"]] + [None]
    header = ["項次", "圖號／料號", "名稱", "版次", "類別", "數量", "單位", "單價", "金額", "交期（天）", "機台"]
    header, rows, widths, yellow = i18n.localize_table(db, lang, bilingual, header, rows, [6, 18, 28, 6, 10, 8, 6, 12, 12, 10, 30], 2,
                                                       refs, label_cols=(4,))
    price_col = 8 if bilingual else 7
    header[price_col] = f"{header[price_col]}（{q.currency}）"
    ws = _sheet(wb, i18n.label("報價明細", lang), header, rows, widths, first=True)
    i18n.mark_yellow(ws, yellow, 3 if bilingual else 2)
    _sheet(wb, i18n.label("提醒", lang), [i18n.label(h, lang) for h in ("圖號／料號", "名稱", "提醒")],
           [[w["number"], w["name"], w["message"]] for w in d["warnings"]], [18, 28, 60])
    return _save(wb)

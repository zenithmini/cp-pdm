"""成本估算與報價 BOM（P52）。

在 P33 的 BOM 重量成本彙總上，再加上：
- 加工費：料號加工途程 × 工作中心費率；換線時間依「批量 × 這個零件在整機的數量」攤提；委外工序用委外單價
- 組裝費：組立料號自己的途程（工作中心種類為組裝）
- 外幣外購件依匯率換成新台幣
成本估算單把計算結果凍結下來，加上管銷、預備與利潤率得到建議售價；兩張估算單可以比較差異。
"""

from __future__ import annotations

import io
from collections import defaultdict

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    CostEstimate,
    CostEstimateAdjustment,
    Document,
    DocumentVersion,
    ExchangeRate,
    Item,
    ItemOperation,
    Material,
    Project,
    PurchasedPart,
    Role,
    User,
    WorkCenter,
    utcnow,
)
from app.services import audit
from app.services.versioning import VersioningError

BASE = "TWD"
WC_KINDS = {"machining": "加工", "assembly": "組裝", "other": "其他"}
CATS = ("material", "treatment", "machining", "purchased", "assembly")
CAT_LABEL = {"material": "材料", "treatment": "熱處理／表面處理", "machining": "加工（含委外）", "purchased": "外購件", "assembly": "組裝",
             "adjustment": "手動調整", "overhead": "管銷", "contingency": "預備"}
STATUS = {"draft": "草稿", "approved": "已核定", "void": "作廢"}
ADJ_CATS = ("material", "treatment", "machining", "purchased", "assembly", "other")


def fail(status: int, msg: str):
    raise VersioningError(status, msg)


def _r(v: float | None, n: int = 2) -> float | None:
    return None if v is None else round(v, n)


def _num(v, label: str, *, minimum: float | None = 0, allow_none: bool = True, below: float | None = None) -> float | None:
    if v in (None, ""):
        if allow_none:
            return None
        fail(422, f"請填寫{label}")
    try:
        x = float(v)
    except (TypeError, ValueError):
        fail(422, f"{label}要是數字")
    if minimum is not None and x < minimum:
        fail(422, f"{label}不能小於 {minimum:g}")
    if below is not None and x >= below:
        fail(422, f"{label}必須小於 {below:g}")
    return x


def _admin(user: User) -> None:
    if user.role != Role.admin:
        fail(403, "只有管理員可以設定費率、匯率或核定估算單")


def _editor(user: User) -> None:
    if user.role not in (Role.admin, Role.engineer):
        fail(403, "只有工程師與管理員可以建立或修改估算單")


def _user(u: User | None) -> dict | None:
    return {"id": u.id, "username": u.username, "display_name": u.display_name} if u else None


# ---------------------------------------------------------------- 工作中心


def wc_out(w: WorkCenter, used: int = 0) -> dict:
    return {"id": w.id, "code": w.code, "name": w.name, "kind": w.kind, "hourly_rate": w.hourly_rate, "setup_rate": w.setup_rate,
            "is_active": w.is_active, "sort": w.sort, "note": w.note, "used": used}


def list_work_centers(db: Session) -> list[dict]:
    used = dict(db.execute(select(ItemOperation.work_center_id, func.count(func.distinct(ItemOperation.item_id)))
                           .group_by(ItemOperation.work_center_id)).all())
    rows = db.scalars(select(WorkCenter).order_by(WorkCenter.sort, WorkCenter.id)).all()
    return [wc_out(w, used.get(w.id, 0)) for w in rows]


def save_work_center(db: Session, user: User, data: dict, w: WorkCenter | None = None) -> WorkCenter:
    _admin(user)
    code = (data.get("code") or "").strip().upper()
    if not code:
        fail(422, "請填寫工作中心代號")
    dup = db.scalar(select(WorkCenter).where(WorkCenter.code == code))
    if dup is not None and (w is None or dup.id != w.id):
        fail(409, f"工作中心代號 {code} 已存在")
    kind = data.get("kind") or "machining"
    if kind not in WC_KINDS:
        fail(422, "工作中心種類不正確")
    name = (data.get("name") or "").strip()
    if not name:
        fail(422, "請填寫工作中心名稱")
    new = w is None
    if new:
        w = WorkCenter(sort=(db.scalar(select(func.max(WorkCenter.sort))) or 0) + 1)
        db.add(w)
    w.code, w.name, w.kind = code, name, kind
    w.hourly_rate = _num(data.get("hourly_rate"), "每小時費率")
    w.setup_rate = _num(data.get("setup_rate"), "換線費率")
    w.note = data.get("note") or ""
    if data.get("is_active") is not None:
        w.is_active = bool(data["is_active"])
    db.flush()
    audit.log(db, user, "work_center_create" if new else "work_center_update", "work_center", w.id,
              code=code, hourly_rate=w.hourly_rate, setup_rate=w.setup_rate)
    return w


def delete_work_center(db: Session, user: User, w: WorkCenter) -> str:
    _admin(user)
    if db.scalar(select(func.count()).select_from(ItemOperation).where(ItemOperation.work_center_id == w.id)):
        w.is_active = False
        audit.log(db, user, "work_center_update", "work_center", w.id, code=w.code, is_active=False)
        return "deactivated"
    audit.log(db, user, "work_center_delete", "work_center", w.id, code=w.code)
    db.delete(w)
    return "deleted"


# ---------------------------------------------------------------- 匯率


def rates(db: Session) -> dict[str, float]:
    out = {c: r for c, r in db.execute(select(ExchangeRate.currency, ExchangeRate.rate_to_twd)).all()}
    out[BASE] = 1.0
    return out


def list_rates(db: Session) -> list[dict]:
    rows = db.scalars(select(ExchangeRate).order_by(ExchangeRate.currency)).all()
    used = dict(db.execute(select(PurchasedPart.currency, func.count()).where(PurchasedPart.unit_price.is_not(None))
                           .group_by(PurchasedPart.currency)).all())
    out = [{"currency": r.currency, "rate_to_twd": r.rate_to_twd, "updated_at": r.updated_at.isoformat() if r.updated_at else None,
            "parts": used.get(r.currency, 0)} for r in rows]
    have = {r.currency for r in rows}
    # 外購件用到但還沒有匯率的幣別也列出來，提醒補上
    out += [{"currency": c, "rate_to_twd": None, "updated_at": None, "parts": n}
            for c, n in sorted(used.items()) if c and c != BASE and c not in have]
    return out


def save_rates(db: Session, user: User, rows: list[dict]) -> list[dict]:
    _admin(user)
    cur = {r.currency: r for r in db.scalars(select(ExchangeRate)).all()}
    seen = set()
    for row in rows:
        c = (row.get("currency") or "").strip().upper()
        if not c or c == BASE:
            continue
        if len(c) > 8:
            fail(422, f"幣別代號太長：{c}")
        if c in seen:
            fail(422, f"幣別 {c} 重複")
        seen.add(c)
        rate = _num(row.get("rate_to_twd"), f"{c} 匯率", minimum=None, allow_none=True)
        if rate is None:
            continue
        if rate <= 0:
            fail(422, f"{c} 匯率要大於 0")
        r = cur.get(c)
        if r is None:
            r = ExchangeRate(currency=c, rate_to_twd=rate, updated_by_id=user.id)
            db.add(r)
        elif r.rate_to_twd != rate:
            r.rate_to_twd, r.updated_by_id = rate, user.id
        else:
            continue
        audit.log(db, user, "exchange_rate_update", "exchange_rate", None, currency=c, rate_to_twd=rate)
    for c, r in cur.items():
        if c not in seen:
            audit.log(db, user, "exchange_rate_delete", "exchange_rate", r.id, currency=c)
            db.delete(r)
    db.flush()
    return list_rates(db)


# ---------------------------------------------------------------- 加工途程


def _op_cost(op: ItemOperation, wc: WorkCenter | None, units: float, fx: dict[str, float]) -> tuple[float | None, str]:
    """單件工序費用與缺資料原因。units＝這個零件一批要做幾件（攤提換線）。"""
    if op.outsourced:
        if op.outsource_price is None:
            return None, "委外工序沒有單價"
        rate = fx.get(op.outsource_currency or BASE)
        if rate is None:
            return None, f"委外單價幣別 {op.outsource_currency} 沒有匯率"
        return op.outsource_price * rate, ""
    if wc is None:
        return None, "工序沒有指定工作中心"
    if wc.hourly_rate is None:
        return None, f"工作中心「{wc.name}」沒有費率"
    setup_rate = wc.setup_rate if wc.setup_rate is not None else wc.hourly_rate
    per = (op.setup_min * setup_rate / max(units, 1e-9) + op.cycle_min * wc.hourly_rate) / 60
    return per, ""


def ops_out(db: Session, item: Item, units: float = 1) -> dict:
    fx = rates(db)
    ops = db.scalars(select(ItemOperation).where(ItemOperation.item_id == item.id).order_by(ItemOperation.seq, ItemOperation.id)
                     .options(selectinload(ItemOperation.work_center))).all()
    rows, total, missing = [], 0.0, []
    for op in ops:
        cost, why = _op_cost(op, op.work_center, units, fx)
        if cost is None:
            missing.append(why)
        else:
            total += cost
        rows.append({"id": op.id, "seq": op.seq, "work_center_id": op.work_center_id,
                     "work_center": wc_out(op.work_center) if op.work_center else None,
                     "description": op.description, "setup_min": op.setup_min, "cycle_min": op.cycle_min,
                     "outsourced": op.outsourced, "outsource_price": op.outsource_price, "outsource_currency": op.outsource_currency,
                     "unit_cost": _r(cost), "missing": why})
    return {"item_id": item.id, "number": item.number, "name": item.name, "units": units, "operations": rows,
            "unit_cost": _r(total), "complete": not missing, "missing": missing}


def save_ops(db: Session, user: User, item: Item, rows: list[dict]) -> dict:
    _editor(user)
    wcs = {w.id: w for w in db.scalars(select(WorkCenter)).all()}
    db.query(ItemOperation).filter(ItemOperation.item_id == item.id).delete()
    for i, row in enumerate(rows, start=1):
        wid = row.get("work_center_id")
        outsourced = bool(row.get("outsourced"))
        if wid is not None and wid not in wcs:
            fail(404, "找不到工作中心")
        if wid is None and not outsourced:
            fail(422, f"第 {i} 道工序請選工作中心，或勾選委外")
        cur = (row.get("outsource_currency") or BASE).strip().upper()
        db.add(ItemOperation(
            item_id=item.id, seq=int(row.get("seq") or i * 10), work_center_id=wid,
            description=(row.get("description") or "").strip()[:200],
            setup_min=_num(row.get("setup_min"), f"第 {i} 道換線分鐘") or 0,
            cycle_min=_num(row.get("cycle_min"), f"第 {i} 道每件分鐘") or 0,
            outsourced=outsourced,
            outsource_price=_num(row.get("outsource_price"), f"第 {i} 道委外單價") if outsourced else None,
            outsource_currency=cur,
        ))
    db.flush()
    audit.log(db, user, "item_operation_update", "item", item.id, number=item.number, operations=len(rows))
    return ops_out(db, item)


# ---------------------------------------------------------------- 成本計算


def _zero() -> dict[str, float]:
    return {c: 0.0 for c in CATS}


def compute(db: Session, doc: Document, version: DocumentVersion | None = None, batch_qty: float = 1,
            option_ids: list[int] | None = None) -> dict:
    """展開 BOM（可套用 P48 選配）並計算每一列的單件成本（依類別拆開）與合計。"""
    from app.services import bom, materials, model_options

    tree = bom.expand(db, doc, version)
    lines = tree["lines"]
    option_snapshot: list[dict] = []
    gs = model_options.groups(db, doc.id)
    if gs:
        ids = model_options.defaults(gs) if option_ids is None else list(option_ids)
        errors = model_options.validate(gs, ids)
        if errors:
            fail(422, "；".join(errors))
        lines = model_options.apply(lines, gs, ids)
        option_snapshot = model_options.snapshot(gs, ids)
    elif option_ids:
        fail(422, "這個整機沒有設定選配")

    nodes = list(bom.iter_nodes(lines))
    doc_ids = {n["document"]["id"] for n in nodes if n["document"]} | {doc.id}
    part_ids = {n["part"]["id"] for n in nodes if n["part"]}
    base_of = dict(db.execute(select(Document.id, Document.doc_number).where(Document.id.in_(doc_ids))).all())
    items = {i.number: i for i in db.scalars(select(Item).where(Item.number.in_(set(base_of.values())))
                                             .options(selectinload(Item.material_ref))).all()}
    parts = {p.id: p for p in db.scalars(select(PurchasedPart).where(PurchasedPart.id.in_(part_ids))).all()} if part_ids else {}
    ops_by: dict[int, list[ItemOperation]] = defaultdict(list)
    if items:
        for op in db.scalars(select(ItemOperation).where(ItemOperation.item_id.in_([i.id for i in items.values()]))
                             .order_by(ItemOperation.seq, ItemOperation.id).options(selectinload(ItemOperation.work_center))).all():
            ops_by[op.item_id].append(op)
    prices = materials.option_prices(db)
    fx = rates(db)
    batch = max(batch_qty or 1, 1e-9)
    missing: list[dict] = []

    def miss(n: dict, reason: str, level: str = "error"):
        missing.append({"path": n["path"], "number": n["number"], "name": n["name"], "total_quantity": n["total_quantity"],
                        "reason": reason, "level": level, "document_id": n["document"]["id"] if n.get("document") else None,
                        "part_id": n["part"]["id"] if n.get("part") else None,
                        "item_id": n["cost"].get("item_id")})

    def routing(n: dict, item: Item, units: float) -> None:
        c = n["cost"]
        for op in ops_by.get(item.id, []):
            cost, why = _op_cost(op, op.work_center, units, fx)
            wc = op.work_center
            cat = "assembly" if wc and wc.kind == "assembly" and not op.outsourced else "machining"
            c["ops"].append({"seq": op.seq, "work_center": wc.name if wc else "", "description": op.description,
                             "setup_min": op.setup_min, "cycle_min": op.cycle_min, "outsourced": op.outsourced,
                             "unit_cost": _r(cost), "category": cat})
            if cost is None:
                miss(n, why)
                c["partial"] = True
            else:
                c["own"][cat] += cost

    def leaf(n: dict) -> None:
        c = n["cost"]
        own = c["own"]
        if n["kind"] == "document":
            c["kind"] = "make"
            item = items.get(base_of.get(n["document"]["id"]))
            if not item:
                miss(n, "沒有料號主檔")
                c["partial"] = True
                return
            c["item_id"] = item.id
            c["material"] = item.material
            if item.unit_cost is not None:
                own["material"] = item.unit_cost
                c["source"] = "manual"
                c["note"] = "料號手填單價（已含加工）"
                return
            c["source"] = "estimate"
            m: Material | None = item.material_ref
            if item.weight is None:
                miss(n, "料號未填重量，也沒有手填單價")
                c["partial"] = True
            elif not m or m.price_per_kg is None:
                miss(n, "材料沒有每公斤單價" if m else "材質不在材料主檔")
                c["partial"] = True
            else:
                own["material"] = item.weight * m.price_per_kg
            if item.weight is not None:
                for kind, name in (("heat", item.heat_treatment), ("surface", item.surface_treatment)):
                    if not name:
                        continue
                    p = prices.get((kind, name))
                    if p is None:
                        miss(n, f"{name}沒有每公斤單價", "warning")
                    else:
                        own["treatment"] += item.weight * p
            if not ops_by.get(item.id):
                miss(n, "沒有加工途程", "warning")
            routing(n, item, n["total_quantity"] * batch)
        elif n["kind"] == "part":
            c["kind"] = "buy"
            p = parts.get(n["part"]["id"])
            c["source"] = "part"
            if p is None or p.unit_price is None:
                miss(n, "外購件沒有單價")
                c["partial"] = True
                return
            rate = fx.get(p.currency or BASE)
            if rate is None:
                miss(n, f"幣別 {p.currency} 沒有匯率")
                c["partial"] = True
                c["note"] = f"{p.currency} {p.unit_price:g}"
                return
            own["purchased"] = p.unit_price * rate
            if (p.currency or BASE) != BASE:
                c["note"] = f"{p.currency} {p.unit_price:g} × {rate:g}"
        else:
            c["kind"] = "unknown"
            miss(n, "BOM 行未對應到文件或外購件")
            c["partial"] = True

    def walk(n: dict) -> None:
        n["cost"] = {"kind": None, "item_id": None, "material": "", "source": None, "note": "", "partial": False,
                     "own": _zero(), "unit": _zero(), "ops": []}
        c = n["cost"]
        if n["children"]:
            c["kind"] = "assy"
            c["source"] = "sum"
            for ch in n["children"]:
                walk(ch)
                for k in CATS:
                    c["unit"][k] += ch["quantity"] * ch["cost"]["unit"][k]
                c["partial"] = c["partial"] or ch["cost"]["partial"]
            item = items.get(base_of.get(n["document"]["id"])) if n["document"] else None
            if item:
                c["item_id"] = item.id
                routing(n, item, n["total_quantity"] * batch)
        else:
            leaf(n)
        for k in CATS:
            c["unit"][k] += c["own"][k]
        c["unit_cost"] = _r(sum(c["unit"].values()))
        c["total_cost"] = _r(c["unit_cost"] * n["total_quantity"])
        c["own_total"] = _r(sum(c["own"].values()) * n["total_quantity"])
        c["unit"] = {k: _r(v) for k, v in c["unit"].items()}
        c["own"] = {k: _r(v) for k, v in c["own"].items()}

    for n in lines:
        walk(n)

    # 整機自己的組裝途程
    top = {"path": "0", "number": tree["number"], "name": doc.title, "total_quantity": 1, "document": {"id": doc.id}, "part": None,
           "cost": {"own": _zero(), "ops": [], "partial": False, "item_id": None}}
    top_item = items.get(base_of.get(doc.id))
    if top_item:
        top["cost"]["item_id"] = top_item.id
        routing(top, top_item, batch)
    direct = _zero()
    for n in lines:
        for k in CATS:
            direct[k] += (n["cost"]["unit"][k] or 0) * n["quantity"]
    for k in CATS:
        direct[k] += top["cost"]["own"][k]
    return {
        "document": tree["document"], "version_id": tree["version_id"], "version_label": tree["version_label"], "number": tree["number"],
        "lines": lines, "top_ops": top["cost"]["ops"], "top_own": {k: _r(v) for k, v in top["cost"]["own"].items()},
        "direct": {k: _r(v) for k, v in direct.items()}, "missing": missing, "option_snapshot": option_snapshot,
        "complete": not any(m["level"] == "error" for m in missing), "batch_qty": batch_qty,
    }


def flatten(lines: list[dict]) -> list[dict]:
    out = []
    for n in lines:
        c = n["cost"]
        out.append({
            "path": n["path"], "level": n["level"], "kind": c["kind"], "number": n["number"] or "", "name": n["name"] or "",
            "revision": n.get("revision") or "", "quantity": n["quantity"], "total_quantity": n["total_quantity"],
            "document_id": n["document"]["id"] if n.get("document") else None, "part_id": n["part"]["id"] if n.get("part") else None,
            "item_id": c["item_id"], "material": c["material"], "source": c["source"], "note": c["note"], "partial": c["partial"],
            "unit": c["unit"], "own": c["own"], "unit_cost": c["unit_cost"], "total_cost": c["total_cost"], "own_total": c["own_total"],
            "ops": c["ops"],
        })
        out += flatten(n["children"])
    return out


def totals(direct: dict, adjustments: list[dict], overhead_pct: float, contingency_pct: float, margin_pct: float,
           batch_qty: float = 1) -> dict:
    adj = sum(a["amount"] for a in adjustments)
    d = sum(direct.values()) + adj
    overhead = d * overhead_pct / 100
    contingency = d * contingency_pct / 100
    cost = d + overhead + contingency
    price = cost / (1 - margin_pct / 100)
    parts = {**direct, "adjustment": adj, "overhead": overhead, "contingency": contingency}
    return {
        "categories": {k: _r(v) for k, v in parts.items()},
        "direct": _r(d), "total_cost": _r(cost), "price": _r(price), "profit": _r(price - cost),
        "share": {k: (round(v / cost, 4) if cost else 0) for k, v in parts.items()},
        "batch_price": _r(price * batch_qty), "batch_cost": _r(cost * batch_qty),
    }


def preview(db: Session, doc: Document, version: DocumentVersion | None, batch_qty: float, option_ids: list[int] | None,
            overhead_pct: float = 0, contingency_pct: float = 0, margin_pct: float = 0) -> dict:
    data = compute(db, doc, version, batch_qty, option_ids)
    data["totals"] = totals(data["direct"], [], overhead_pct, contingency_pct, margin_pct, batch_qty)
    return data


# ---------------------------------------------------------------- 估算單


def _next_number(db: Session) -> str:
    from app.services import reports

    prefix = f"CE-{reports.today().year}-"
    last = db.scalar(select(func.max(CostEstimate.number)).where(CostEstimate.number.like(prefix + "%")))
    return f"{prefix}{(int(last.rsplit('-', 1)[1]) + 1) if last else 1:04d}"


def _params(data: dict) -> dict:
    d = {}
    if "batch_qty" in data:
        d["batch_qty"] = _num(data["batch_qty"], "批量", allow_none=False)
        if d["batch_qty"] <= 0:
            fail(422, "批量要大於 0")
    for k, label in (("overhead_pct", "管銷 %"), ("contingency_pct", "預備 %")):
        if k in data:
            d[k] = _num(data[k], label, allow_none=False) if data[k] not in (None, "") else 0
    if "margin_pct" in data:
        d["margin_pct"] = _num(data["margin_pct"], "利潤率", minimum=None, allow_none=False, below=100) if data["margin_pct"] not in (None, "") else 0
    for k in ("title", "customer", "note"):
        if k in data and data[k] is not None:
            d[k] = str(data[k]).strip()
    if "project_id" in data:
        d["project_id"] = data["project_id"] or None
    return d


def _clean_adjustments(rows: list[dict] | None) -> list[dict]:
    out = []
    for i, r in enumerate(rows or [], start=1):
        label = (r.get("label") or "").strip()
        if not label:
            fail(422, f"第 {i} 筆調整請填寫項目")
        cat = r.get("category") or "other"
        if cat not in ADJ_CATS:
            fail(422, "調整類別不正確")
        out.append({"label": label[:100], "category": cat, "amount": _num(r.get("amount"), f"「{label}」金額", minimum=None, allow_none=False)})
    return out


def _freeze(db: Session, e: CostEstimate) -> None:
    doc = e.top_document
    if doc is None or doc.latest_version is None:
        fail(422, "找不到整機圖號")
    version = e.version if e.version and e.version.document_id == doc.id else None
    data = compute(db, doc, version, e.batch_qty, e.option_value_ids if e.option_value_ids else None)
    e.version_id = data["version_id"]
    e.option_value_ids = [x["value_id"] for x in data["option_snapshot"]]
    e.option_snapshot = data["option_snapshot"]
    rows = flatten(data["lines"])
    e.snapshot = rows
    e.totals = {"direct_parts": data["direct"], "missing": data["missing"], "complete": data["complete"], "top_ops": data["top_ops"],
                "top_own": data["top_own"], "number": data["number"], "version_label": data["version_label"]}
    e.frozen_at = utcnow()


def _sig(rows: list[dict]) -> set:
    return {(r["path"], r["number"], r["revision"], r["total_quantity"], r["unit_cost"]) for r in rows}


def stale(db: Session, e: CostEstimate) -> int | None:
    """凍結的明細與目前資料（BOM、料號、途程、費率、匯率）不同的列數；整機總價不同也算。"""
    if e.status != "draft" or e.top_document is None or e.top_document.latest_version is None:
        return None
    version = e.version if e.version and e.version.document_id == e.top_document_id else None
    try:
        data = compute(db, e.top_document, version, e.batch_qty, e.option_value_ids or None)
    except VersioningError:
        return None
    now = flatten(data["lines"])
    diff = len(_sig(now) ^ _sig(e.snapshot or []))
    if not diff and data["direct"] != (e.totals or {}).get("direct_parts"):
        diff = 1
    return diff


def create(db: Session, user: User, data: dict) -> CostEstimate:
    _editor(user)
    doc = db.get(Document, data.get("top_document_id") or 0)
    if doc is None:
        fail(404, "請選擇整機圖號")
    d = _params({"batch_qty": 1, "overhead_pct": 0, "contingency_pct": 0, "margin_pct": 0, **data})
    if d.get("project_id") and not db.get(Project, d["project_id"]):
        fail(404, "找不到專案")
    version = None
    if data.get("version_id"):
        version = db.get(DocumentVersion, data["version_id"])
        if version is None or version.document_id != doc.id:
            fail(422, "版次不屬於這個整機")
    e = CostEstimate(number=_next_number(db), top_document_id=doc.id, top_document=doc, version_id=version.id if version else None,
                     version=version, option_value_ids=list(data.get("option_value_ids") or []), created_by_id=user.id, status="draft",
                     **{k: v for k, v in d.items()})
    if not e.title:
        e.title = f"{doc.full_number} {doc.title}"
    e.adjustments = [CostEstimateAdjustment(**a) for a in _clean_adjustments(data.get("adjustments"))]
    db.add(e)
    _freeze(db, e)
    db.flush()
    audit.log(db, user, "cost_estimate_create", "cost_estimate", e.id, number=e.number, document=doc.full_number)
    return e


def _draft(e: CostEstimate) -> None:
    if e.status != "draft":
        fail(409, f"估算單{STATUS[e.status]}，不能修改")


def update(db: Session, user: User, e: CostEstimate, data: dict) -> CostEstimate:
    _editor(user)
    _draft(e)
    d = _params(data)
    if d.get("project_id") and not db.get(Project, d["project_id"]):
        fail(404, "找不到專案")
    refreeze = "batch_qty" in d and d["batch_qty"] != e.batch_qty
    for k, v in d.items():
        setattr(e, k, v)
    if "option_value_ids" in data:
        e.option_value_ids = list(data["option_value_ids"] or [])
        refreeze = True
    if "adjustments" in data:
        e.adjustments = [CostEstimateAdjustment(**a) for a in _clean_adjustments(data["adjustments"])]
    if refreeze:
        _freeze(db, e)
    db.flush()
    audit.log(db, user, "cost_estimate_update", "cost_estimate", e.id, number=e.number, fields=sorted(set(d) | ({"adjustments"} & set(data))))
    return e


def recalc(db: Session, user: User, e: CostEstimate) -> CostEstimate:
    _editor(user)
    _draft(e)
    _freeze(db, e)
    audit.log(db, user, "cost_estimate_recalc", "cost_estimate", e.id, number=e.number)
    return e


def approve(db: Session, user: User, e: CostEstimate) -> CostEstimate:
    _admin(user)
    _draft(e)
    e.status, e.approved_by_id, e.approved_at = "approved", user.id, utcnow()
    audit.log(db, user, "cost_estimate_approve", "cost_estimate", e.id, number=e.number, price=summary(e)["price"])
    return e


def void(db: Session, user: User, e: CostEstimate) -> CostEstimate:
    _editor(user)
    if e.status == "void":
        fail(409, "估算單已作廢")
    if e.status == "approved" and user.role != Role.admin:
        fail(403, "已核定的估算單只有管理員可以作廢")
    e.status = "void"
    audit.log(db, user, "cost_estimate_void", "cost_estimate", e.id, number=e.number)
    return e


def copy(db: Session, user: User, e: CostEstimate) -> CostEstimate:
    """複製成新版報價：沿用參數、選配與調整列，以目前資料重新計算。"""
    _editor(user)
    n = create(db, user, {
        "top_document_id": e.top_document_id, "title": e.title, "customer": e.customer, "project_id": e.project_id, "note": e.note,
        "batch_qty": e.batch_qty, "overhead_pct": e.overhead_pct, "contingency_pct": e.contingency_pct, "margin_pct": e.margin_pct,
        "option_value_ids": e.option_value_ids,
        "adjustments": [{"label": a.label, "category": a.category, "amount": a.amount} for a in e.adjustments],
    })
    n.copied_from_id = e.id
    audit.log(db, user, "cost_estimate_copy", "cost_estimate", n.id, number=n.number, source=e.number)
    return n


def delete(db: Session, user: User, e: CostEstimate) -> None:
    _editor(user)
    if e.status != "draft":
        fail(409, "只能刪除草稿；已核定的估算單請改為作廢")
    audit.log(db, user, "cost_estimate_delete", "cost_estimate", e.id, number=e.number)
    db.delete(e)


def summary(e: CostEstimate) -> dict:
    t = e.totals or {}
    return totals(t.get("direct_parts") or _zero(), [{"amount": a.amount} for a in e.adjustments], e.overhead_pct, e.contingency_pct,
                  e.margin_pct, e.batch_qty)


def out(db: Session, e: CostEstimate, detail: bool = False) -> dict:
    t = e.totals or {}
    o = {
        "id": e.id, "number": e.number, "title": e.title, "customer": e.customer, "status": e.status, "note": e.note,
        "project": {"id": e.project.id, "code": e.project.code, "name": e.project.name} if e.project else None,
        "top_document": {"id": e.top_document.id, "full_number": e.top_document.full_number, "title": e.top_document.title}
        if e.top_document else None,
        "number_label": t.get("number", ""), "version_id": e.version_id, "version_label": t.get("version_label", ""),
        "option_value_ids": e.option_value_ids or [], "option_snapshot": e.option_snapshot or [],
        "batch_qty": e.batch_qty, "overhead_pct": e.overhead_pct, "contingency_pct": e.contingency_pct, "margin_pct": e.margin_pct,
        "summary": summary(e), "complete": t.get("complete", True),
        "missing_count": sum(1 for m in t.get("missing", []) if m["level"] == "error"),
        "frozen_at": e.frozen_at.isoformat() if e.frozen_at else None,
        "copied_from": None, "created_by": _user(e.created_by), "approved_by": _user(e.approved_by),
        "approved_at": e.approved_at.isoformat() if e.approved_at else None, "created_at": e.created_at.isoformat() if e.created_at else None,
        "adjustments": [{"id": a.id, "label": a.label, "category": a.category, "amount": a.amount} for a in e.adjustments],
    }
    if e.copied_from_id:
        src = db.get(CostEstimate, e.copied_from_id)
        o["copied_from"] = {"id": src.id, "number": src.number} if src else None
    if detail:
        o["rows"] = e.snapshot or []
        o["missing"] = t.get("missing", [])
        o["top_ops"] = t.get("top_ops", [])
        o["top_own"] = t.get("top_own", _zero())
        o["stale"] = stale(db, e)
        o["copies"] = [{"id": c.id, "number": c.number, "status": c.status}
                       for c in db.scalars(select(CostEstimate).where(CostEstimate.copied_from_id == e.id).order_by(CostEstimate.id))]
    return o


def search(db: Session, status: str | None = None, q: str | None = None, document_id: int | None = None,
           project_id: int | None = None) -> list[dict]:
    stmt = select(CostEstimate).order_by(CostEstimate.id.desc())
    if status:
        stmt = stmt.where(CostEstimate.status == status)
    if document_id:
        stmt = stmt.where(CostEstimate.top_document_id == document_id)
    if project_id:
        stmt = stmt.where(CostEstimate.project_id == project_id)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(CostEstimate.number.ilike(like), CostEstimate.title.ilike(like), CostEstimate.customer.ilike(like)))
    return [out(db, e) for e in db.scalars(stmt).all()]


# ---------------------------------------------------------------- 比較


def _by_number(rows: list[dict]) -> dict[str, dict]:
    """依圖號／料號彙總自身成本（組立只算自己的組裝費），換位置或拆組立也對得起來。"""
    agg: dict[str, dict] = {}
    for r in rows:
        key = r["number"] or f"#{r['path']}"
        g = agg.setdefault(key, {"number": r["number"], "name": r["name"], "kind": r["kind"], "revision": r["revision"],
                                 "quantity": 0.0, "cost": 0.0})
        g["quantity"] += r["total_quantity"]
        g["cost"] += r["own_total"] or 0
    return agg


def compare(a: CostEstimate, b: CostEstimate) -> dict:
    ra, rb = _by_number(a.snapshot or []), _by_number(b.snapshot or [])
    rows = []
    for key in sorted(set(ra) | set(rb)):
        x, y = ra.get(key), rb.get(key)
        qa, qb = (x["quantity"] if x else 0), (y["quantity"] if y else 0)
        ca, cb = (x["cost"] if x else 0), (y["cost"] if y else 0)
        ua = ca / qa if qa else None
        ub = cb / qb if qb else None
        if x and not y:
            change = "removed"
        elif y and not x:
            change = "added"
        else:
            changes = []
            if round(qa, 6) != round(qb, 6):
                changes.append("quantity")
            if ua is not None and ub is not None and round(ua, 2) != round(ub, 2):
                changes.append("price")
            if x["revision"] != y["revision"]:
                changes.append("revision")
            if not changes:
                continue
            change = "+".join(changes)
        g = y or x
        rows.append({"number": g["number"], "name": g["name"], "kind": g["kind"], "change": change,
                     "revision_a": x["revision"] if x else "", "revision_b": y["revision"] if y else "",
                     "quantity_a": _r(qa, 6), "quantity_b": _r(qb, 6), "unit_a": _r(ua), "unit_b": _r(ub),
                     "cost_a": _r(ca), "cost_b": _r(cb), "delta": _r(cb - ca)})
    rows.sort(key=lambda r: -abs(r["delta"] or 0))
    sa, sb = summary(a), summary(b)
    cats = [{"category": k, "label": CAT_LABEL[k], "a": sa["categories"][k], "b": sb["categories"][k],
             "delta": _r((sb["categories"][k] or 0) - (sa["categories"][k] or 0))} for k in sa["categories"]]
    return {
        "a": {"id": a.id, "number": a.number, "title": a.title, "status": a.status, "summary": sa},
        "b": {"id": b.id, "number": b.number, "title": b.title, "status": b.status, "summary": sb},
        "rows": rows, "categories": cats,
        "delta": {k: _r((sb[k] or 0) - (sa[k] or 0)) for k in ("direct", "total_cost", "price", "profit")},
    }


# ---------------------------------------------------------------- 匯出


KIND = {"make": "自製件", "buy": "外購件", "assy": "組立", "unknown": "未對應"}
SOURCE = {"estimate": "估算", "manual": "手填", "part": "外購件單價", "sum": "子件加總"}
CHANGE = {"added": "新增", "removed": "刪除", "quantity": "數量", "price": "單價", "revision": "版次"}


def _sheet(wb, title, header, rows, widths, first=False):
    from app.services.ecn_effectivity import _sheet as sheet

    return sheet(wb, title, header, rows, widths, first)


def export(db: Session, e: CostEstimate) -> bytes:
    from openpyxl import Workbook

    s = summary(e)
    wb = Workbook()
    head = [["估算單", e.number], ["標題", e.title], ["客戶", e.customer], ["整機", (e.totals or {}).get("number", "")],
            ["選配", "、".join(f"{x['group_name']}：{x['name']}" for x in e.option_snapshot or []) or "—"],
            ["狀態", STATUS.get(e.status, e.status)], ["批量（台）", e.batch_qty], [], ["項目", "每台金額 (TWD)", "占總成本"]]
    ws = _sheet(wb, "報價摘要", ["欄位", "內容", ""], head, [22, 30, 12], first=True)
    for k, v in s["categories"].items():
        ws.append([CAT_LABEL[k], v, s["share"][k]])
        ws.cell(ws.max_row, 3).number_format = "0.0%"
    for label, v in (("直接成本", s["direct"]), ("總成本", s["total_cost"]), (f"利潤（{e.margin_pct:g}%）", s["profit"]),
                     ("建議售價", s["price"]), (f"批量 {e.batch_qty:g} 台售價", s["batch_price"])):
        ws.append([label, v])
    if e.adjustments:
        ws.append([])
        ws.append(["手動調整", "金額"])
        for a in e.adjustments:
            ws.append([a.label, a.amount])
    rows = e.snapshot or []
    _sheet(wb, "成本明細",
           ["項次", "階層", "類型", "圖號／料號", "名稱", "版次", "數量", "合計數量", "材料", "處理", "加工", "外購", "組裝", "單件成本", "小計",
            "來源", "說明"],
           [[r["path"], r["level"], KIND.get(r["kind"], ""), r["number"], r["name"], r["revision"], r["quantity"], r["total_quantity"],
             *[r["unit"][k] for k in CATS], r["unit_cost"], r["total_cost"], SOURCE.get(r["source"] or "", "缺"),
             "；".join(x for x in (r["note"], "部分資料缺" if r["partial"] else "") if x)] for r in rows],
           [9, 5, 7, 18, 22, 6, 7, 8, 10, 10, 10, 10, 10, 11, 12, 9, 26])
    ops = [[r["path"], r["number"], r["name"], o["seq"], o["work_center"] or "委外", o["description"], o["setup_min"], o["cycle_min"],
            "是" if o["outsourced"] else "", o["unit_cost"], CAT_LABEL[o["category"]]] for r in rows for o in r["ops"]]
    ops += [["整機", (e.totals or {}).get("number", ""), "", o["seq"], o["work_center"] or "委外", o["description"], o["setup_min"],
             o["cycle_min"], "是" if o["outsourced"] else "", o["unit_cost"], CAT_LABEL[o["category"]]] for o in (e.totals or {}).get("top_ops", [])]
    _sheet(wb, "加工途程", ["項次", "圖號", "名稱", "工序", "工作中心", "說明", "換線(分)", "每件(分)", "委外", "單件費用", "類別"], ops,
           [9, 18, 22, 6, 14, 24, 9, 9, 6, 10, 12])
    _sheet(wb, "缺資料", ["程度", "項次", "圖號／料號", "名稱", "合計數量", "原因"],
           [["錯誤" if m["level"] == "error" else "提醒", m["path"], m["number"], m["name"], m["total_quantity"], m["reason"]]
            for m in (e.totals or {}).get("missing", [])], [7, 9, 18, 22, 9, 30])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_compare(data: dict) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    a, b = data["a"]["number"], data["b"]["number"]
    _sheet(wb, "類別差額", ["類別", a, b, "差額"], [[c["label"], c["a"], c["b"], c["delta"]] for c in data["categories"]] +
           [[k, data["a"]["summary"][key], data["b"]["summary"][key], data["delta"][key]]
            for k, key in (("總成本", "total_cost"), ("建議售價", "price"), ("利潤", "profit"))], [18, 14, 14, 14], first=True)
    _sheet(wb, "明細差異", ["圖號／料號", "名稱", "差異", f"{a} 版次", f"{b} 版次", f"{a} 數量", f"{b} 數量", f"{a} 單價", f"{b} 單價",
                        f"{a} 小計", f"{b} 小計", "差額"],
           [[r["number"], r["name"], "、".join(CHANGE.get(c, c) for c in r["change"].split("+")), r["revision_a"], r["revision_b"],
             r["quantity_a"], r["quantity_b"], r["unit_a"], r["unit_b"], r["cost_a"], r["cost_b"], r["delta"]] for r in data["rows"]],
           [18, 22, 12, 8, 8, 9, 9, 10, 10, 11, 11, 11])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


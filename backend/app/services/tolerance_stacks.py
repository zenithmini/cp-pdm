"""公差疊加分析（P38）。

- 一張分析掛在一份組立文件上，逐項列出尺寸鏈：方向（＋／−）、公稱、上下公差，可指定零件文件
- 計算最差狀況（WC）與統計法（RSS，假設 ±3σ 常態分佈）的封閉尺寸範圍、估計合格率與各項貢獻度
- 對照設計要求判定：WC 在要求內＝合格；WC 超出但 RSS 在要求內＝統計合格；都超出＝不合格
- 確認時記下組立與各零件的最新發行版次；之後任一份改版發行就標示「需重新確認」並通知建立人
"""

import io
import math

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    BomLine,
    DocType,
    Document,
    Inspection,
    Role,
    ToleranceStack,
    ToleranceStackItem,
    User,
    number_with_revision,
    utcnow,
)
from app.services import audit, fits
from app.services.notify import notify
from app.services.versioning import VersioningError

STATUS = {"draft": "編輯中", "confirmed": "已確認"}
RESULTS = {"pass": "合格", "statistical": "統計合格", "fail": "不合格"}
TARGET_TYPES = (DocType.model_3d, DocType.drawing_2d)
MAX_ITEMS = 50
EPS = 1e-9


def fail(status: int, message: str):
    raise VersioningError(status, message)


# ---------------------------------------------------------------- 計算


def _g(it, key):
    return it.get(key) if isinstance(it, dict) else getattr(it, key)


def item_calc(it) -> dict | None:
    """單一尺寸對封閉尺寸的貢獻；公稱未填時回 None。"""
    nominal = _g(it, "nominal")
    if nominal is None:
        return None
    up, lo = _g(it, "upper_tol") or 0.0, _g(it, "lower_tol") or 0.0
    d = -1 if _g(it, "direction") == -1 else 1
    hi_v, lo_v = nominal + up, nominal + lo
    return {
        "max": hi_v if d == 1 else -lo_v,
        "min": lo_v if d == 1 else -hi_v,
        "nominal": d * nominal,
        "mid": d * (nominal + (up + lo) / 2),
        "half": (up - lo) / 2,
    }


def _phi(z: float) -> float:
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def _within(lo: float, hi: float, req_lower, req_upper) -> bool:
    tol = EPS * max(1.0, abs(lo), abs(hi))
    return (req_lower is None or lo >= req_lower - tol) and (req_upper is None or hi <= req_upper + tol)


def calculate(items, req_lower=None, req_upper=None) -> dict:
    """封閉尺寸的 WC／RSS 範圍、估計合格率、貢獻度與判定。"""
    parts = [item_calc(it) for it in items]
    ok = [p for p in parts if p is not None]
    missing = len(parts) - len(ok)
    if not ok:
        return {"count": len(parts), "missing": missing, "nominal": None, "wc": None, "rss": None, "yield_pct": None,
                "contributions": [None] * len(parts), "result": ""}
    nominal = sum(p["nominal"] for p in ok)
    wc_min, wc_max = sum(p["min"] for p in ok), sum(p["max"] for p in ok)
    sum_t = sum(p["half"] for p in ok)
    sum_t2 = sum(p["half"] ** 2 for p in ok)
    mean = sum(p["mid"] for p in ok)
    rss = math.sqrt(sum_t2)
    contributions = []
    for p in parts:
        if p is None:
            contributions.append(None)
            continue
        contributions.append({
            "wc_pct": round(p["half"] / sum_t * 100, 2) if sum_t else 0.0,
            "rss_pct": round(p["half"] ** 2 / sum_t2 * 100, 2) if sum_t2 else 0.0,
        })
    # 還有項目沒填公稱值時不判定，避免用不完整的尺寸鏈下結論
    has_req = (req_lower is not None or req_upper is not None) and not missing
    yield_pct = None
    if has_req:
        sigma = rss / 3
        if sigma <= EPS:
            yield_pct = 100.0 if _within(mean, mean, req_lower, req_upper) else 0.0
        else:
            hi = _phi((req_upper - mean) / sigma) if req_upper is not None else 1.0
            lo = _phi((req_lower - mean) / sigma) if req_lower is not None else 0.0
            yield_pct = round(max(0.0, hi - lo) * 100, 4)
    result = ""
    if has_req:
        if _within(wc_min, wc_max, req_lower, req_upper):
            result = "pass"
        elif _within(mean - rss, mean + rss, req_lower, req_upper):
            result = "statistical"
        else:
            result = "fail"
    return {
        "count": len(parts),
        "missing": missing,
        "nominal": nominal,
        "wc": {"min": wc_min, "max": wc_max, "tol": sum_t},
        "rss": {"mean": mean, "min": mean - rss, "max": mean + rss, "tol": rss, "sigma": rss / 3},
        "yield_pct": yield_pct,
        "contributions": contributions,
        "result": result,
    }


# ---------------------------------------------------------------- 輸入整理


def _num(v, label: str) -> float | None:
    if v is None or v == "":
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        fail(422, f"{label}要是數字")
    if math.isnan(f) or math.isinf(f):
        fail(422, f"{label}要是數字")
    return f


def clean_requirement(lower, upper) -> tuple[float | None, float | None]:
    lo, hi = _num(lower, "設計要求下限"), _num(upper, "設計要求上限")
    if lo is not None and hi is not None and hi < lo:
        fail(422, "設計要求上限不能小於下限")
    return lo, hi


def clean_items(db: Session, rows: list) -> list[dict]:
    out = []
    for i, r in enumerate(rows or []):
        r = fits.apply_to_row(r or {})
        name = (r.get("label") or "").strip()
        nominal_raw = r.get("nominal")
        if not name and nominal_raw in (None, "") and not r.get("document_id"):
            continue  # 空白列略過
        label = f"第 {i + 1} 項（{name or '未命名'}）"
        if not name:
            fail(422, f"{label}請填寫尺寸名稱")
        direction = r.get("direction", 1)
        if direction not in (1, -1, "1", "-1", "+"):
            fail(422, f"{label}方向只能是 ＋ 或 −")
        up = _num(r.get("upper_tol"), f"{label}上公差") or 0.0
        lo = _num(r.get("lower_tol"), f"{label}下公差") or 0.0
        if up < lo:
            fail(422, f"{label}上公差不能小於下公差")
        doc_id = r.get("document_id") or None
        if doc_id and not db.get(Document, doc_id):
            fail(404, f"{label}找不到零件文件")
        out.append({
            "label": name[:200], "balloon": str(r.get("balloon") or "").strip()[:16],
            "direction": -1 if str(direction) == "-1" else 1, "nominal": _num(nominal_raw, f"{label}公稱值"),
            "upper_tol": up, "lower_tol": lo, "document_id": doc_id, "note": (r.get("note") or "").strip()[:255],
        })
    if len(out) > MAX_ITEMS:
        fail(422, f"尺寸鏈最多 {MAX_ITEMS} 項")
    return out


# ---------------------------------------------------------------- 載入與輸出


def _options():
    return (
        selectinload(ToleranceStack.document).selectinload(Document.versions),
        selectinload(ToleranceStack.document).selectinload(Document.project),
        selectinload(ToleranceStack.created_by),
        selectinload(ToleranceStack.confirmed_by),
        selectinload(ToleranceStack.items).selectinload(ToleranceStackItem.document).selectinload(Document.versions),
    )


def load(db: Session, sid: int) -> ToleranceStack:
    s = db.scalar(select(ToleranceStack).where(ToleranceStack.id == sid).options(*_options()))
    if not s:
        fail(404, "找不到公差分析")
    return s


def _user(u: User | None) -> dict | None:
    return {"id": u.id, "display_name": u.display_name} if u else None


def _rel_rev(d: Document | None) -> str | None:
    v = d.latest_released_version if d else None
    return v.revision if v else None


def can_edit(s: ToleranceStack, user: User) -> bool:
    return user.role == Role.admin or user.id == s.created_by_id


def changes(s: ToleranceStack) -> list[dict]:
    """已確認的分析中，組立或零件的發行版次和確認時不同的清單。"""
    if s.status != "confirmed":
        return []
    out, seen = [], set()

    def chk(d: Document | None, rev: str | None):
        if not d or d.id in seen:
            return
        seen.add(d.id)
        now = _rel_rev(d)
        if now != rev:
            out.append({"document_id": d.id, "doc_number": d.doc_number, "title": d.title, "from": rev, "to": now,
                        "text": f"{d.doc_number} 由 {rev + ' 版' if rev else '未發行'}變為 {now + ' 版' if now else '未發行'}"})

    chk(s.document, s.confirmed_revision)
    for it in s.items:
        chk(it.document, it.confirmed_revision)
    return out


def _doc_brief(d: Document) -> dict:
    return {"id": d.id, "doc_number": d.doc_number, "title": d.title, "doc_type": d.doc_type.value,
            "full_number": d.full_number, "released_revision": _rel_rev(d)}


def item_out(it: ToleranceStackItem) -> dict:
    p = item_calc(it)
    return {
        "id": it.id, "seq": it.seq, "label": it.label, "balloon": it.balloon, "direction": it.direction,
        "nominal": it.nominal, "upper_tol": it.upper_tol, "lower_tol": it.lower_tol, "note": it.note,
        "document": _doc_brief(it.document) if it.document else None, "confirmed_revision": it.confirmed_revision,
        "max": p["max"] if p else None, "min": p["min"] if p else None,
    }


def stack_out(s: ToleranceStack, user: User | None = None, full: bool = True) -> dict:
    d = s.document
    calc = calculate(s.items, s.req_lower, s.req_upper)
    ch = changes(s)
    out = {
        "id": s.id,
        "number": s.number,
        "title": s.title,
        "document": _doc_brief(d),
        "project": {"id": d.project.id, "code": d.project.code, "name": d.project.name} if d.project else None,
        "description": s.description,
        "req_lower": s.req_lower,
        "req_upper": s.req_upper,
        "unit": s.unit,
        "status": s.status,
        "result": s.result if s.status == "confirmed" else calc["result"],
        "confirmed_by": _user(s.confirmed_by),
        "confirmed_at": s.confirmed_at.isoformat() if s.confirmed_at else None,
        "confirmed_revision": s.confirmed_revision,
        "created_by": _user(s.created_by),
        "created_at": s.created_at.isoformat(),
        "updated_at": s.updated_at.isoformat() if s.updated_at else None,
        "item_count": len(s.items),
        "calc": {k: v for k, v in calc.items() if k != "contributions"},
        "stale": bool(ch),
        "changes": ch,
    }
    if full:
        rows = [item_out(it) for it in s.items]
        for r, c in zip(rows, calc["contributions"]):
            r["contribution"] = c
        out["items"] = rows
    if user is not None:
        out["can_edit"] = can_edit(s, user) and s.status == "draft"
        out["can_reopen"] = can_edit(s, user) and s.status == "confirmed"
        out["can_delete"] = user.role == Role.admin or (can_edit(s, user) and s.status == "draft")
    return out


# ---------------------------------------------------------------- 建立與修改


def _apply_header(s: ToleranceStack, data: dict) -> None:
    if "title" in data:
        title = (data.get("title") or "").strip()
        if not title:
            fail(422, "請填寫標題")
        s.title = title[:255]
    if "description" in data:
        s.description = data.get("description") or ""
    if "unit" in data:
        s.unit = (data.get("unit") or "mm").strip()[:16] or "mm"
    if "req_lower" in data or "req_upper" in data:
        s.req_lower, s.req_upper = clean_requirement(data.get("req_lower", s.req_lower), data.get("req_upper", s.req_upper))


def _set_items(s: ToleranceStack, rows: list[dict]) -> None:
    s.items = [ToleranceStackItem(seq=i + 1, **r) for i, r in enumerate(rows)]


def bom_rows(db: Session, doc: Document) -> list[dict]:
    """組立 BOM（最新發行版，沒有就用目前版本）的子件，每個子件一列，尺寸待填。"""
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
        if not label:
            continue
        rows.append({"label": label[:200], "balloon": ln.find_no[:16], "direction": 1, "nominal": None, "upper_tol": 0.0,
                     "lower_tol": 0.0, "document_id": doc_id, "note": ""})
    return rows[:MAX_ITEMS]


def create(db: Session, user: User, data: dict) -> ToleranceStack:
    doc = db.scalar(select(Document).where(Document.id == data.get("document_id")).options(selectinload(Document.versions)))
    if not doc:
        fail(404, "找不到組立文件")
    if doc.doc_type not in TARGET_TYPES:
        fail(422, "公差分析只能掛在 3D 模型或 2D 圖面上")
    s = ToleranceStack(document=doc, created_by_id=user.id, status="draft", unit="mm")
    _apply_header(s, {"title": data.get("title"), **{k: data[k] for k in ("description", "unit", "req_lower", "req_upper") if k in data}})
    rows = clean_items(db, data.get("items") or [])
    if data.get("from_bom"):
        rows += bom_rows(db, doc)
    if len(rows) > MAX_ITEMS:
        fail(422, f"尺寸鏈最多 {MAX_ITEMS} 項")
    db.add(s)
    _set_items(s, rows)
    db.flush()
    s.number = f"TS-{s.id:05d}"
    db.flush()
    audit.log(db, user, "ts_create", "tolerance_stack", s.id, number=s.number, document=doc.doc_number, items=len(rows))
    return s


def update(db: Session, s: ToleranceStack, user: User, data: dict) -> None:
    if not can_edit(s, user):
        fail(403, "只有建立人或管理員可以修改公差分析")
    if s.status != "draft":
        fail(409, "公差分析已確認，請先重新開啟")
    _apply_header(s, data)
    if data.get("items") is not None:
        _set_items(s, clean_items(db, data["items"]))
    db.flush()
    audit.log(db, user, "ts_update", "tolerance_stack", s.id, number=s.number, fields=sorted(data.keys()))


def delete(db: Session, s: ToleranceStack, user: User) -> None:
    if user.role != Role.admin and (s.status != "draft" or not can_edit(s, user)):
        fail(409, "只能刪除自己編輯中的公差分析；已確認的請找管理員")
    audit.log(db, user, "ts_delete", "tolerance_stack", s.id, number=s.number)
    db.delete(s)
    db.flush()


def confirm(db: Session, s: ToleranceStack, user: User) -> None:
    if not can_edit(s, user):
        fail(403, "只有建立人或管理員可以確認公差分析")
    if s.status != "draft":
        fail(409, "公差分析已經確認")
    if not s.items:
        fail(422, "請先填寫尺寸鏈")
    missing = [it for it in s.items if it.nominal is None]
    if missing:
        fail(422, f"還有 {len(missing)} 項沒填公稱值：" + "、".join(it.label for it in missing[:5]))
    calc = calculate(s.items, s.req_lower, s.req_upper)
    if calc["result"] == "fail":
        fail(422, "判定為不合格，不能確認；請調整尺寸或公差後再確認")
    s.status, s.result = "confirmed", calc["result"]
    s.confirmed_by_id, s.confirmed_at = user.id, utcnow()
    s.confirmed_revision = _rel_rev(s.document)
    for it in s.items:
        it.confirmed_revision = _rel_rev(it.document)
    db.flush()
    db.refresh(s)
    audit.log(db, user, "ts_confirm", "tolerance_stack", s.id, number=s.number, result=s.result or None,
              revision=s.confirmed_revision)


def reopen(db: Session, s: ToleranceStack, user: User) -> None:
    if not can_edit(s, user):
        fail(403, "只有建立人或管理員可以重新開啟")
    if s.status != "confirmed":
        fail(409, "公差分析尚未確認")
    s.status, s.result = "draft", ""
    s.confirmed_by_id, s.confirmed_at = None, None
    db.flush()
    audit.log(db, user, "ts_reopen", "tolerance_stack", s.id, number=s.number)


def copy(db: Session, s: ToleranceStack, user: User) -> ToleranceStack:
    rows = [{"label": it.label, "balloon": it.balloon, "direction": it.direction, "nominal": it.nominal,
             "upper_tol": it.upper_tol, "lower_tol": it.lower_tol, "document_id": it.document_id, "note": it.note}
            for it in s.items]
    new = create(db, user, {"document_id": s.document_id, "title": f"{s.title}（複本）"[:255], "description": s.description,
                            "unit": s.unit, "req_lower": s.req_lower, "req_upper": s.req_upper})
    _set_items(new, rows)
    db.flush()
    audit.log(db, user, "ts_copy", "tolerance_stack", new.id, number=new.number, source=s.number)
    return new


def dims(db: Session, doc_id: int) -> list[dict]:
    """零件最近一張有項目的檢驗單（P37）中的計量項目，供帶入尺寸。"""
    stmt = (select(Inspection).where(Inspection.document_id == doc_id).options(selectinload(Inspection.items),
            selectinload(Inspection.version)).order_by(Inspection.id.desc()))
    for x in db.scalars(stmt):
        rows = [{"balloon": it.balloon, "label": it.characteristic, "nominal": it.nominal, "upper_tol": it.upper_tol or 0.0,
                 "lower_tol": it.lower_tol or 0.0, "unit": it.unit, "source": f"{x.number}（{x.version.revision} 版）"}
                for it in x.items if it.item_type == "variable" and it.nominal is not None]
        if rows:
            return rows
    return []


# ---------------------------------------------------------------- 發行通知


def _related(db: Session, doc_id: int) -> list[ToleranceStack]:
    ids = set(db.scalars(select(ToleranceStack.id).where(ToleranceStack.document_id == doc_id)).all())
    ids |= set(db.scalars(select(ToleranceStackItem.stack_id).where(ToleranceStackItem.document_id == doc_id)).all())
    if not ids:
        return []
    return list(db.scalars(select(ToleranceStack).where(ToleranceStack.id.in_(ids)).options(*_options())
                           .order_by(ToleranceStack.id.desc())).all())


def on_released(db: Session, doc: Document, user: User) -> None:
    """組立或零件發行新版次：通知用到它的已確認分析的建立人與確認人。"""
    for s in _related(db, doc.id):
        if s.status != "confirmed":
            continue
        if not any(c["document_id"] == doc.id for c in changes(s)):
            continue
        notify(db, [s.created_by, s.confirmed_by], f"公差分析需重新確認：{s.number}",
               f"{doc.doc_number} {doc.title} 已發行 {_rel_rev(doc)} 版，請確認公差分析 {s.number} {s.title} 是否仍適用",
               f"/tolerance-stacks/{s.id}", exclude=user)


# ---------------------------------------------------------------- 查詢


def search(db: Session, user: User, *, q: str = "", project_id: int | None = None, result: str = "", stale: bool = False,
           mine: bool = False) -> list[ToleranceStack]:
    stmt = select(ToleranceStack).join(Document, ToleranceStack.document_id == Document.id).options(*_options())
    if project_id:
        stmt = stmt.where(Document.project_id == project_id)
    if result == "draft":
        stmt = stmt.where(ToleranceStack.status == "draft")
    elif result:
        stmt = stmt.where(ToleranceStack.status == "confirmed", ToleranceStack.result == result)
    if mine:
        stmt = stmt.where(ToleranceStack.created_by_id == user.id)
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(ToleranceStack.number.ilike(like), ToleranceStack.title.ilike(like), Document.doc_number.ilike(like),
                              Document.title.ilike(like)))
    rows = list(db.scalars(stmt.order_by(ToleranceStack.id.desc())).all())
    if stale:
        rows = [s for s in rows if changes(s)]
    return rows


def for_document(db: Session, doc: Document, user: User) -> dict:
    rows = _related(db, doc.id)
    items = [stack_out(s, user, full=False) | {"role": "assembly" if s.document_id == doc.id else "part"} for s in rows]
    return {"items": items, "stale": sum(1 for r in items if r["stale"]), "applicable": doc.doc_type in TARGET_TYPES}


def for_impact(db: Session, doc: Document) -> list[dict]:
    return [{"id": s.id, "number": s.number, "title": s.title, "status": s.status, "result": s.result,
             "role": "assembly" if s.document_id == doc.id else "part"} for s in _related(db, doc.id)]


# ---------------------------------------------------------------- 匯出


def _style(ws, widths):
    from openpyxl.styles import Font, PatternFill

    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = w
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="DDEBF7")
    ws.freeze_panes = "A2"


def _r(v, n=4):
    return None if v is None else round(v, n)


def _req_text(s: ToleranceStack) -> str:
    lo, hi = s.req_lower, s.req_upper
    if lo is None and hi is None:
        return "未設定"
    if hi is None:
        return f"≥ {lo:g} {s.unit}"
    if lo is None:
        return f"≤ {hi:g} {s.unit}"
    return f"{lo:g} ～ {hi:g} {s.unit}"


def export_report(s: ToleranceStack) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    o = stack_out(s)
    c = o["calc"]
    d = s.document
    wb = Workbook()
    ws = wb.active
    ws.title = "分析結果"
    head = [
        ("分析編號", s.number), ("標題", s.title), ("組立", number_with_revision(d, _rel_rev(d)) if _rel_rev(d) else d.full_number),
        ("組立名稱", d.title), ("設計要求", _req_text(s)), ("狀態", STATUS.get(s.status, s.status)),
        ("確認人", s.confirmed_by.display_name if s.confirmed_by else ""),
        ("確認時間", s.confirmed_at.strftime("%Y-%m-%d %H:%M") if s.confirmed_at else ""),
        ("需重新確認", "、".join(x["text"] for x in o["changes"]) or ""),
        ("", ""),
        ("公稱封閉尺寸", _r(c["nominal"])),
        ("WC 最小", _r(c["wc"]["min"]) if c["wc"] else None), ("WC 最大", _r(c["wc"]["max"]) if c["wc"] else None),
        ("WC 總公差 ±", _r(c["wc"]["tol"]) if c["wc"] else None),
        ("RSS 中心值", _r(c["rss"]["mean"]) if c["rss"] else None),
        ("RSS 最小", _r(c["rss"]["min"]) if c["rss"] else None), ("RSS 最大", _r(c["rss"]["max"]) if c["rss"] else None),
        ("RSS 總公差 ±", _r(c["rss"]["tol"]) if c["rss"] else None),
        ("估計合格率 %", c["yield_pct"]), ("判定", RESULTS.get(o["result"], "未判定")), ("說明", s.description),
    ]
    for k, val in head:
        ws.append([k, val])
        ws.cell(row=ws.max_row, column=1).font = Font(bold=True)
    ws.column_dimensions["A"].width = 14
    ws.column_dimensions["B"].width = 50

    it_ws = wb.create_sheet("尺寸鏈")
    it_ws.append(["項次", "泡泡號", "尺寸名稱", "零件", "方向", "公稱", "上公差", "下公差", "最大", "最小",
                  "WC 貢獻 %", "RSS 貢獻 %", "備註"])
    for r in o["items"]:
        cb = r["contribution"] or {}
        it_ws.append([r["seq"], r["balloon"], r["label"], r["document"]["doc_number"] if r["document"] else "",
                      "+" if r["direction"] == 1 else "-", r["nominal"], r["upper_tol"], r["lower_tol"], _r(r["max"]),
                      _r(r["min"]), cb.get("wc_pct"), cb.get("rss_pct"), r["note"]])
    _style(it_ws, [6, 8, 24, 16, 6, 10, 9, 9, 10, 10, 10, 10, 20])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_list(rows: list[ToleranceStack]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "公差分析"
    ws.append(["編號", "標題", "組立", "組立名稱", "項數", "設計要求", "WC 最小", "WC 最大", "RSS 最小", "RSS 最大", "估計合格率 %",
               "判定", "狀態", "需重新確認", "建立人"])
    for s in rows:
        o = stack_out(s, full=False)
        c = o["calc"]
        ws.append([s.number, s.title, s.document.doc_number, s.document.title, len(s.items), _req_text(s),
                   _r(c["wc"]["min"]) if c["wc"] else None, _r(c["wc"]["max"]) if c["wc"] else None,
                   _r(c["rss"]["min"]) if c["rss"] else None, _r(c["rss"]["max"]) if c["rss"] else None, c["yield_pct"],
                   RESULTS.get(o["result"], ""), STATUS.get(s.status, s.status), "是" if o["stale"] else "",
                   s.created_by.display_name if s.created_by else ""])
    _style(ws, [11, 28, 16, 20, 6, 16, 10, 10, 10, 10, 11, 9, 8, 10, 10])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

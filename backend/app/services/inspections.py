"""試作與首件檢驗紀錄（P37）。

- 檢驗單掛在文件的某個版次（預設最新發行版），記錄加工廠、批號、抽樣數
- 項目：計量（公稱＋上下公差，量測值落在範圍內為 OK）或計數（ok／ng）；判定由後端算
- 完成時結果：合格／特採／不合格；特採或不合格要寫判定說明，並通知文件建立人與發行人
- 不合格或特採可以轉 ECR 草稿，也可以整理成設計經驗
- 「待首件檢驗」：3D／2D 文件的最新發行版還沒有合格或特採的首件檢驗（不合格的要重新檢驗）
"""

import io
import math
from datetime import date

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    DocState,
    DocType,
    Document,
    DocumentVersion,
    Inspection,
    InspectionItem,
    Recipient,
    Role,
    User,
    number_with_revision,
    utcnow,
)
from app.services import audit, fits, pdf_brand
from app.services.notify import notify
from app.services.versioning import VersioningError

KINDS = {"first_article": "首件檢驗", "prototype": "試作檢驗", "incoming": "進料抽驗"}
STATUS = {"draft": "檢驗中", "completed": "已完成"}
RESULTS = {"pass": "合格", "conditional": "特採", "fail": "不合格"}
ITEM_TYPES = {"variable": "計量", "attribute": "計數"}
JUDGE = {"ok": "OK", "ng": "NG", "pending": "未量"}
TARGET_TYPES = (DocType.model_3d, DocType.drawing_2d)
MAX_SAMPLES = 10
MAX_ITEMS = 200
EPS = 1e-9


def fail(status: int, message: str):
    raise VersioningError(status, message)


def today() -> date:
    from app.services import reports

    return reports.today()


# ---------------------------------------------------------------- 判定


def limits(it) -> tuple[float | None, float | None]:
    nominal = getattr(it, "nominal", None) if not isinstance(it, dict) else it.get("nominal")
    if nominal is None:
        return None, None
    up = (it.get("upper_tol") if isinstance(it, dict) else it.upper_tol) or 0.0
    lo = (it.get("lower_tol") if isinstance(it, dict) else it.lower_tol) or 0.0
    return nominal + lo, nominal + up


def judge_value(it, v) -> str:
    """單一量測值：ok／ng／pending。"""
    kind = it.get("item_type") if isinstance(it, dict) else it.item_type
    if v is None or v == "":
        return "pending"
    if kind == "attribute":
        return "ok" if v == "ok" else "ng" if v == "ng" else "pending"
    lo, hi = limits(it)
    if lo is None:
        return "pending"
    tol = EPS * max(1.0, abs(hi), abs(lo))
    return "ok" if lo - tol <= float(v) <= hi + tol else "ng"


def judge_item(it, sample_size: int) -> str:
    vals = list((it.get("values") if isinstance(it, dict) else it.values) or [])[:sample_size]
    vals += [None] * (sample_size - len(vals))
    marks = [judge_value(it, v) for v in vals]
    if "ng" in marks:
        return "ng"
    if "pending" in marks:
        return "pending"
    return "ok"


def summary(x: Inspection) -> dict:
    marks = [judge_item(it, x.sample_size) for it in x.items]
    s = {"ok": marks.count("ok"), "ng": marks.count("ng"), "pending": marks.count("pending"), "total": len(marks)}
    s["suggested"] = "" if not marks or s["pending"] else ("fail" if s["ng"] else "pass")
    return s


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


def _gauge_id(v, label: str) -> int | None:
    if v in (None, "", 0):
        return None
    if isinstance(v, bool) or not isinstance(v, int):
        fail(422, f"{label}量具不正確")
    return v


def clean_items(rows: list, sample_size: int) -> list[dict]:
    out = []
    for i, r in enumerate(rows or []):
        r = r or {}
        name = (r.get("characteristic") or "").strip()
        balloon = str(r.get("balloon") or "").strip()[:16]
        if not name and not balloon:
            continue  # 空白列略過
        label = f"第 {i + 1} 項（{name or balloon}）"
        if not name:
            fail(422, f"{label}請填寫檢驗項目")
        kind = r.get("item_type") or "variable"
        if kind not in ITEM_TYPES:
            fail(422, f"{label}類型只能是計量或計數")
        if kind == "variable":
            r = fits.apply_to_row(r)
        item = {"balloon": balloon, "characteristic": name[:200], "item_type": kind, "nominal": None, "upper_tol": None,
                "lower_tol": None, "unit": (r.get("unit") or "")[:16], "instrument": (r.get("instrument") or "").strip()[:100],
                "note": (r.get("note") or "").strip()[:255], "gauge_id": _gauge_id(r.get("gauge_id"), label)}
        raw = list(r.get("values") or [])[:sample_size]
        if kind == "variable":
            item["nominal"] = _num(r.get("nominal"), f"{label}公稱值")
            item["upper_tol"] = _num(r.get("upper_tol"), f"{label}上公差")
            item["lower_tol"] = _num(r.get("lower_tol"), f"{label}下公差")
            if item["nominal"] is None:
                fail(422, f"{label}請填寫公稱值")
            if (item["upper_tol"] or 0) < (item["lower_tol"] or 0):
                fail(422, f"{label}上公差不能小於下公差")
            item["values"] = [_num(v, f"{label}樣品 {j + 1}") for j, v in enumerate(raw)]
        else:
            vals = []
            for v in raw:
                v = (v or "").strip().lower() if isinstance(v, str) else v
                if v not in (None, "", "ok", "ng"):
                    fail(422, f"{label}計數項目只能填 OK 或 NG")
                vals.append(v or None)
            item["values"] = vals
        while item["values"] and item["values"][-1] is None:
            item["values"].pop()
        out.append(item)
    if len(out) > MAX_ITEMS:
        fail(422, f"檢驗項目最多 {MAX_ITEMS} 項")
    return out


# ---------------------------------------------------------------- 載入與輸出


def _options():
    return (
        selectinload(Inspection.document).selectinload(Document.versions),
        selectinload(Inspection.document).selectinload(Document.project),
        selectinload(Inspection.version),
        selectinload(Inspection.inspector),
        selectinload(Inspection.created_by),
        selectinload(Inspection.completed_by),
        selectinload(Inspection.ecr),
        selectinload(Inspection.items),
    )


def load(db: Session, iid: int) -> Inspection:
    x = db.scalar(select(Inspection).where(Inspection.id == iid).options(*_options()))
    if not x:
        fail(404, "找不到檢驗單")
    return x


def _user(u: User | None) -> dict | None:
    return {"id": u.id, "display_name": u.display_name} if u else None


def can_edit(x: Inspection, user: User) -> bool:
    return user.role == Role.admin or user.id in (x.created_by_id, x.inspector_id)


def can_reopen(x: Inspection, user: User) -> bool:
    return user.role == Role.admin or user.id == x.created_by_id


def item_out(it: InspectionItem, sample_size: int) -> dict:
    lo, hi = limits(it)
    vals = list(it.values or [])[:sample_size]
    vals += [None] * (sample_size - len(vals))
    return {
        "id": it.id, "seq": it.seq, "balloon": it.balloon, "characteristic": it.characteristic, "item_type": it.item_type,
        "nominal": it.nominal, "upper_tol": it.upper_tol, "lower_tol": it.lower_tol, "unit": it.unit,
        "instrument": it.instrument, "gauge_id": it.gauge_id, "note": it.note, "values": vals, "min": lo, "max": hi,
        "marks": [judge_value(it, v) for v in vals], "judge": judge_item(it, sample_size),
    }


def inspection_out(x: Inspection, user: User | None = None, full: bool = True) -> dict:
    d, v = x.document, x.version
    s = summary(x)
    out = {
        "id": x.id,
        "number": x.number,
        "document": {"id": d.id, "doc_number": d.doc_number, "title": d.title, "doc_type": d.doc_type.value,
                     "full_number": d.full_number, "current_revision": d.revision},
        "project": {"id": d.project.id, "code": d.project.code, "name": d.project.name} if d.project else None,
        "version_id": v.id,
        "revision": v.revision,
        "version_number": number_with_revision(d, v.revision),
        "version_released": v.released_at is not None,
        "kind": x.kind,
        "supplier": x.supplier,
        "lot_no": x.lot_no,
        "quantity": x.quantity,
        "sample_size": x.sample_size,
        "inspected_on": x.inspected_on.isoformat() if x.inspected_on else None,
        "inspector": _user(x.inspector),
        "status": x.status,
        "result": x.result,
        "disposition": x.disposition,
        "note": x.note,
        "ecr": {"id": x.ecr.id, "number": x.ecr.number} if x.ecr else None,
        "created_by": _user(x.created_by),
        "completed_by": _user(x.completed_by),
        "completed_at": x.completed_at.isoformat() if x.completed_at else None,
        "created_at": x.created_at.isoformat(),
        "summary": s,
    }
    if full:
        from app.services import control_plans

        out["items"] = [item_out(it, x.sample_size) for it in x.items]
        control_plans.annotate_items(control_plans.session_of(x), d.id, out["items"])  # P81：CC／SC 標記
    if user is not None:
        out["can_edit"] = can_edit(x, user) and x.status == "draft"
        out["can_reopen"] = can_reopen(x, user) and x.status == "completed"
    return out


# ---------------------------------------------------------------- 建立與修改


def _apply_header(db: Session, x: Inspection, data: dict) -> None:
    if "kind" in data:
        if data["kind"] not in KINDS:
            fail(422, "種類只能是首件、試作或進料抽驗")
        x.kind = data["kind"]
    if "supplier" in data:
        x.supplier = (data.get("supplier") or "").strip()[:200]
    if "lot_no" in data:
        x.lot_no = (data.get("lot_no") or "").strip()[:64]
    if "quantity" in data:
        q = data.get("quantity")
        if q is not None and q < 0:
            fail(422, "批量不能是負數")
        x.quantity = q
    if "sample_size" in data:
        n = data.get("sample_size") or 1
        if not 1 <= n <= MAX_SAMPLES:
            fail(422, f"抽樣數要在 1～{MAX_SAMPLES} 之間")
        x.sample_size = n
    if "inspected_on" in data:
        x.inspected_on = data.get("inspected_on")
    if "inspector_id" in data:
        uid = data.get("inspector_id")
        if uid and not db.get(User, uid):
            fail(404, "找不到檢驗人")
        x.inspector_id = uid or None
    if "note" in data:
        x.note = data.get("note") or ""


def _set_items(x: Inspection, rows: list[dict]) -> None:
    x.items = [InspectionItem(seq=i + 1, **r) for i, r in enumerate(rows)]


def last_items(db: Session, doc_id: int, exclude: int | None = None) -> list[dict]:
    """同一份文件最近一張檢驗單的項目（量測值清空）。"""
    stmt = select(Inspection).where(Inspection.document_id == doc_id).options(selectinload(Inspection.items)).order_by(Inspection.id.desc())
    if exclude:
        stmt = stmt.where(Inspection.id != exclude)
    for prev in db.scalars(stmt):
        if prev.items:
            return [{"balloon": it.balloon, "characteristic": it.characteristic, "item_type": it.item_type, "nominal": it.nominal,
                     "upper_tol": it.upper_tol, "lower_tol": it.lower_tol, "unit": it.unit, "instrument": it.instrument,
                     "gauge_id": it.gauge_id, "note": "", "values": []} for it in prev.items]
    return []


def template_items(db: Session, doc_id: int) -> list[dict]:
    """新檢驗單帶入的項目：有發行的管制計畫時用計畫中的檢驗項目，否則用最近一張檢驗單（P81）。"""
    from app.services import control_plans

    return control_plans.template_items(db, doc_id) or last_items(db, doc_id)


def create(db: Session, user: User, data: dict) -> Inspection:
    doc = db.scalar(select(Document).where(Document.id == data.get("document_id")).options(selectinload(Document.versions)))
    if not doc:
        fail(404, "找不到文件")
    if doc.doc_type not in TARGET_TYPES:
        fail(422, "只有 3D 模型與 2D 圖面可以建立檢驗單")
    vid = data.get("version_id")
    if vid:
        v = next((v for v in doc.versions if v.id == vid), None)
        if not v:
            fail(404, "找不到這個版本")
    else:
        v = doc.latest_released_version or doc.latest_version
    x = Inspection(document=doc, version=v, created_by_id=user.id, inspector_id=user.id, status="draft",
                   inspected_on=today(), kind="first_article", sample_size=1)
    _apply_header(db, x, {k: data[k] for k in data if k not in ("document_id", "version_id", "items", "copy_last", "gauge_override_reason")})
    rows = template_items(db, doc.id) if data.get("copy_last") else clean_items(data.get("items") or [], x.sample_size)
    db.add(x)
    _set_items(x, rows)
    db.flush()
    x.number = f"QC-{x.id:05d}"
    db.flush()
    from app.services import gauges

    gauges.sync_inspection(db, user, x, data.get("gauge_override_reason") or "")
    audit.log(db, user, "qc_create", "inspection", x.id, number=x.number, document=doc.doc_number, revision=v.revision,
              kind=x.kind, supplier=x.supplier or None)
    return x


def update(db: Session, x: Inspection, user: User, data: dict) -> None:
    if not can_edit(x, user):
        fail(403, "只有建立人、檢驗人或管理員可以修改檢驗單")
    if x.status != "draft":
        fail(409, "檢驗單已完成，請先重新開啟")
    _apply_header(db, x, {k: v for k, v in data.items() if k != "gauge_override_reason"})
    if "items" in data and data["items"] is not None:
        _set_items(x, clean_items(data["items"], x.sample_size))
        db.flush()
        from app.services import gauges

        gauges.sync_inspection(db, user, x, data.get("gauge_override_reason") or "")
    db.flush()
    audit.log(db, user, "qc_update", "inspection", x.id, number=x.number, fields=sorted(data.keys()))


def delete(db: Session, x: Inspection, user: User) -> None:
    if user.role != Role.admin and (x.status != "draft" or not can_edit(x, user)):
        fail(409, "只能刪除檢驗中的檢驗單；已完成的請找管理員")
    audit.log(db, user, "qc_delete", "inspection", x.id, number=x.number)
    db.delete(x)
    db.flush()


def _ng_lines(x: Inspection) -> list[str]:
    lines = []
    for it in x.items:
        if judge_item(it, x.sample_size) != "ng":
            continue
        o = item_out(it, x.sample_size)
        if it.item_type == "variable":
            spec = f"{_fmt(it.nominal)}（{_fmt(o['min'])}～{_fmt(o['max'])}）{it.unit}"
            bad = [_fmt(v) for v, m in zip(o["values"], o["marks"]) if m == "ng"]
            lines.append(f"{('#' + it.balloon + ' ') if it.balloon else ''}{it.characteristic}：規格 {spec}，NG 量測值 {'、'.join(bad)}")
        else:
            lines.append(f"{('#' + it.balloon + ' ') if it.balloon else ''}{it.characteristic}：{o['marks'].count('ng')} 件 NG")
    return lines


def _fmt(v) -> str:
    if v is None:
        return "—"
    return f"{v:g}"


def complete(db: Session, x: Inspection, user: User, result: str, disposition: str) -> None:
    if not can_edit(x, user):
        fail(403, "只有建立人、檢驗人或管理員可以完成檢驗單")
    if x.status != "draft":
        fail(409, "檢驗單已經完成")
    if not x.items:
        fail(422, "請先填寫檢驗項目")
    pending = [it for it in x.items if judge_item(it, x.sample_size) == "pending"]
    if pending:
        names = "、".join(f"{('#' + it.balloon + ' ') if it.balloon else ''}{it.characteristic}" for it in pending[:5])
        fail(422, f"還有 {len(pending)} 項未量完：{names}")
    if result not in RESULTS:
        fail(422, "結果只能是合格、特採或不合格")
    s = summary(x)
    if result == "pass" and s["ng"]:
        fail(422, f"有 {s['ng']} 項 NG，不能判定為合格；請選特採或不合格")
    disposition = (disposition or "").strip()
    if result != "pass" and not disposition:
        fail(422, "特採或不合格時請填寫判定說明")
    x.status, x.result, x.disposition = "completed", result, disposition
    x.completed_by_id, x.completed_at = user.id, utcnow()
    db.flush()
    db.refresh(x)
    audit.log(db, user, "qc_complete", "inspection", x.id, number=x.number, result=result, ng=s["ng"])
    from app.services import spc

    spc.on_inspection(db, x)  # P80：評估這份文件的 SPC 管制項目
    if result != "pass":
        d, v = x.document, x.version
        lines = _ng_lines(x)
        body = (f"{KINDS[x.kind]} {x.number}：{number_with_revision(d, v.revision)} {d.title}"
                f"{('（' + x.supplier + '）') if x.supplier else ''} 判定{RESULTS[result]}。\n"
                + ("\n".join(lines[:5]) + "\n" if lines else "") + f"判定說明：{disposition}")
        notify(db, [d.created_by, v.released_by], f"檢驗{RESULTS[result]}：{number_with_revision(d, v.revision)} {d.title}", body,
               f"/inspections/{x.id}", exclude=user)


def reopen(db: Session, x: Inspection, user: User) -> None:
    if not can_reopen(x, user):
        fail(403, "只有建立人或管理員可以重新開啟")
    if x.status != "completed":
        fail(409, "檢驗單尚未完成")
    x.status, x.result = "draft", ""
    x.completed_by_id, x.completed_at = None, None
    db.flush()
    audit.log(db, user, "qc_reopen", "inspection", x.id, number=x.number)


def to_ecr(db: Session, x: Inspection, user: User):
    from app.services import changes

    if user.role not in (Role.admin, Role.engineer):
        fail(403, "只有工程師以上可以轉 ECR")
    if x.status != "completed" or x.result not in ("fail", "conditional"):
        fail(409, "只有判定為不合格或特採的檢驗單可以轉 ECR")
    if x.ecr_id:
        fail(409, f"已經轉成 {x.ecr.number if x.ecr else 'ECR'}")
    d, v = x.document, x.version
    lines = _ng_lines(x)
    reason = (f"{KINDS[x.kind]} {x.number}（{RESULTS[x.result]}）\n"
              f"圖面：{number_with_revision(d, v.revision)} {d.title}（{v.revision} 版）\n"
              f"廠商：{x.supplier or '—'}　批號：{x.lot_no or '—'}　抽樣：{x.sample_size}\n\n"
              "NG 項目：\n" + ("\n".join(f"- {s}" for s in lines) or "—") + f"\n\n判定說明：{x.disposition}")
    title = f"{KINDS[x.kind]} {x.number} NG：{number_with_revision(d, v.revision)} {d.title}"
    ecr = changes.create_ecr(db, user, title=title[:255], reason=reason, priority="high" if x.result == "fail" else "normal",
                             project_id=d.project_id, document_ids=[d.id])
    x.ecr = ecr
    db.flush()
    audit.log(db, user, "qc_ecr", "inspection", x.id, number=x.number, ecr=ecr.number)
    return ecr


# ---------------------------------------------------------------- 查詢


def search(db: Session, user: User, *, q: str = "", document_id: int | None = None, project_id: int | None = None,
           kind: str = "", result: str = "", supplier: str = "", mine: bool = False) -> list[Inspection]:
    stmt = select(Inspection).join(Document, Inspection.document_id == Document.id).options(*_options())
    if document_id:
        stmt = stmt.where(Inspection.document_id == document_id)
    if project_id:
        stmt = stmt.where(Document.project_id == project_id)
    if kind:
        stmt = stmt.where(Inspection.kind == kind)
    if result == "draft":
        stmt = stmt.where(Inspection.status == "draft")
    elif result:
        stmt = stmt.where(Inspection.result == result)
    if supplier.strip():
        stmt = stmt.where(Inspection.supplier == supplier.strip())
    if mine:
        stmt = stmt.where(or_(Inspection.created_by_id == user.id, Inspection.inspector_id == user.id))
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Inspection.number.ilike(like), Document.doc_number.ilike(like), Document.title.ilike(like),
                              Inspection.supplier.ilike(like), Inspection.lot_no.ilike(like)))
    stmt = stmt.order_by(Inspection.inspected_on.desc().nulls_last(), Inspection.id.desc())
    return list(db.scalars(stmt).all())


def _completed_fa(db: Session, version_ids: list[int]) -> set[int]:
    if not version_ids:
        return set()
    return set(db.scalars(select(Inspection.version_id).where(
        Inspection.version_id.in_(version_ids), Inspection.kind == "first_article", Inspection.status == "completed",
        Inspection.result.in_(("pass", "conditional")))).all())


def for_document(db: Session, doc: Document, user: User) -> dict:
    rows = search(db, user, document_id=doc.id)
    rel = doc.latest_released_version
    done = bool(rel) and rel.id in _completed_fa(db, [rel.id])
    latest = next((x for x in rows if rel and x.version_id == rel.id and x.status == "completed"), None)
    return {
        "items": [inspection_out(x, user, full=False) for x in rows],
        "applicable": doc.doc_type in TARGET_TYPES,
        "released_revision": rel.revision if rel else None,
        "first_article_done": done,
        "latest_result": latest.result if latest else "",
    }


def pending_first_article(db: Session, project_id: int | None = None) -> list[dict]:
    stmt = (select(Document).where(Document.doc_type.in_(TARGET_TYPES), Document.state != DocState.obsolete)
            .options(selectinload(Document.versions).selectinload(DocumentVersion.released_by), selectinload(Document.project)))
    if project_id:
        stmt = stmt.where(Document.project_id == project_id)
    docs = [d for d in db.scalars(stmt).all() if d.latest_released_version]
    done = _completed_fa(db, [d.latest_released_version.id for d in docs])
    drafts = {}
    if docs:
        for x in db.scalars(select(Inspection).where(Inspection.version_id.in_([d.latest_released_version.id for d in docs]),
                                                     Inspection.status == "draft")):
            drafts.setdefault(x.version_id, x)
    out = []
    for d in docs:
        v = d.latest_released_version
        if v.id in done:
            continue
        dr = drafts.get(v.id)
        out.append({"document_id": d.id, "doc_number": d.doc_number, "title": d.title, "doc_type": d.doc_type.value,
                    "full_number": number_with_revision(d, v.revision), "revision": v.revision,
                    "released_at": v.released_at.isoformat(), "released_by": v.released_by.display_name if v.released_by else None,
                    "project": {"id": d.project.id, "code": d.project.code} if d.project else None,
                    "draft": {"id": dr.id, "number": dr.number} if dr else None})
    out.sort(key=lambda r: r["released_at"], reverse=True)
    return out


def supplier_stats(db: Session, start: date | None = None, end: date | None = None) -> dict:
    stmt = select(Inspection).where(Inspection.status == "completed")
    if start:
        stmt = stmt.where(Inspection.inspected_on >= start)
    if end:
        stmt = stmt.where(Inspection.inspected_on <= end)
    stats: dict[str, dict] = {}
    for x in db.scalars(stmt):
        name = x.supplier or "（未填廠商）"
        s = stats.setdefault(name, {"supplier": name, "total": 0, "pass": 0, "conditional": 0, "fail": 0})
        s["total"] += 1
        s[x.result] = s.get(x.result, 0) + 1
    rows = sorted(stats.values(), key=lambda s: (-s["total"], s["supplier"]))
    for s in rows:
        s["pass_rate"] = round(s["pass"] / s["total"] * 100, 1) if s["total"] else None
    past = set(db.scalars(select(Inspection.supplier).where(Inspection.supplier != "")).all())
    names = sorted(past | set(db.scalars(select(Recipient.name)).all()))
    return {"items": rows, "names": names}


# ---------------------------------------------------------------- 匯出


def _style(ws, widths):
    from openpyxl.styles import Font, PatternFill

    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = w
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor=pdf_brand.XLSX_HEAD)
    ws.freeze_panes = "A2"


def export_report(x: Inspection) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    d, v = x.document, x.version
    wb = Workbook()
    ws = wb.active
    ws.title = "檢驗報告"
    head = [
        ("檢驗單", x.number), ("種類", KINDS.get(x.kind, x.kind)), ("圖號", number_with_revision(d, v.revision)),
        ("名稱", d.title), ("版次", v.revision), ("廠商", x.supplier), ("批號", x.lot_no), ("批量", x.quantity),
        ("抽樣數", x.sample_size), ("檢驗日期", x.inspected_on.isoformat() if x.inspected_on else ""),
        ("檢驗人", x.inspector.display_name if x.inspector else ""), ("狀態", STATUS.get(x.status, x.status)),
        ("結果", RESULTS.get(x.result, "")), ("判定說明", x.disposition), ("備註", x.note),
        ("ECR", x.ecr.number if x.ecr else ""),
    ]
    for k, val in head:
        ws.append([k, val])
        ws.cell(row=ws.max_row, column=1).font = Font(bold=True)
    ws.column_dimensions["A"].width = 12
    ws.column_dimensions["B"].width = 50

    it_ws = wb.create_sheet("檢驗項目")
    n = x.sample_size
    it_ws.append(["項次", "泡泡號", "檢驗項目", "類型", "公稱", "上公差", "下公差", "下限", "上限", "單位", "量具",
                  *[f"樣品 {i + 1}" for i in range(n)], "判定", "備註"])
    red = PatternFill("solid", fgColor="F8CBAD")
    for it in x.items:
        o = item_out(it, n)
        vals = [(v.upper() if isinstance(v, str) else v) for v in o["values"]]
        it_ws.append([it.seq, it.balloon, it.characteristic, ITEM_TYPES.get(it.item_type, it.item_type), it.nominal, it.upper_tol,
                      it.lower_tol, o["min"], o["max"], it.unit, it.instrument, *vals, JUDGE[o["judge"]], it.note])
        r = it_ws.max_row
        for j, m in enumerate(o["marks"]):
            if m == "ng":
                it_ws.cell(row=r, column=12 + j).fill = red
        if o["judge"] == "ng":
            it_ws.cell(row=r, column=12 + n).fill = red
    _style(it_ws, [6, 8, 24, 8, 10, 9, 9, 10, 10, 7, 14, *[10] * n, 8, 20])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_list(rows: list[Inspection]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "檢驗單"
    ws.append(["編號", "圖號", "名稱", "版次", "種類", "廠商", "批號", "批量", "抽樣數", "檢驗日期", "檢驗人", "OK", "NG", "未量",
               "狀態", "結果", "判定說明", "ECR"])
    for x in rows:
        s = summary(x)
        d, v = x.document, x.version
        ws.append([x.number, number_with_revision(d, v.revision), d.title, v.revision, KINDS.get(x.kind, x.kind), x.supplier, x.lot_no,
                   x.quantity, x.sample_size, x.inspected_on.isoformat() if x.inspected_on else "",
                   x.inspector.display_name if x.inspector else "", s["ok"], s["ng"], s["pending"], STATUS.get(x.status, x.status),
                   RESULTS.get(x.result, ""), x.disposition, x.ecr.number if x.ecr else ""])
    _style(ws, [11, 18, 22, 6, 10, 16, 12, 7, 7, 11, 10, 5, 5, 5, 8, 8, 30, 11])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

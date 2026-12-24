"""管制計畫（Control Plan，P81）。

- 每份零件或組立圖面一份管制計畫，有版次：草稿 → 發行 → 開新版；同一份文件同時只有一份發行版與一份草稿
- 每列一個產品或製程特性：規格、評估量測技術、量具、樣本數與頻率、管制方法、反應計畫
- 特性可從 DFMEA 失效模式、最近一張檢驗單的檢驗項目、發行中作業指導書的扭力與量測項帶入，保留來源連結
- 特殊特性 CC（關鍵）／SC（重要）：DFMEA 嚴重度 9～10 建議 CC，5～8 且 AP＝H 建議 SC；標記會顯示在檢驗單、指導書、組裝紀錄與 SPC
- 覆蓋率與缺口：沒有量具或量具失效、CC／SC 沒有 SPC、來源已不存在、DFMEA 高風險未涵蓋；「必須處理」的缺口會擋發行
- 文件發行新版、DFMEA 重新確認、作業指導書發行時標示「需重新確認」，可確認沿用（寫說明）或開新版修改
"""

from __future__ import annotations

import io
import math
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session, object_session, selectinload

from app.models import (
    ControlPlan,
    ControlPlanRow,
    DocType,
    Document,
    Fmea,
    FmeaRow,
    Gauge,
    Role,
    User,
    WorkInstruction,
    utcnow,
)
from app.services import audit, pdf_brand
from app.services.notify import notify
from app.services.versioning import VersioningError

STATUS = {"draft": "草稿", "released": "已發行", "obsolete": "已作廢"}
PHASES = {"prototype": "試作", "pre_launch": "量試", "production": "量產"}
CHAR_TYPES = {"product": "產品", "process": "製程"}
SPECIAL = {"": "", "CC": "關鍵特性", "SC": "重要特性"}
SYMBOL = {"CC": "◆", "SC": "▲"}
SOURCES = {"inspection": "檢驗項目", "assembly": "指導書量測項", "calibration": "精度校正", "fmea": "DFMEA", "manual": "手動"}
TARGET_TYPES = (DocType.model_3d, DocType.drawing_2d)
MAX_ROWS = 300
CC_SEVERITY = 9
SC_SEVERITY = 5


def fail(status: int, message: str):
    raise VersioningError(status, message)


def _iso(v: datetime | None) -> str | None:
    return v.isoformat() if v else None


def _name(u: User | None) -> str:
    return (u.display_name or u.username) if u else ""


def _is_editor(user: User) -> bool:
    return user.role in (Role.admin, Role.engineer)


def _check_editor(user: User) -> None:
    if not _is_editor(user):
        fail(403, "只有工程師或管理員可以編輯管制計畫")


def _f(x: float | None) -> str:
    return "" if x is None else f"{x:g}"


def suggest_special(severity: int | None, ap: str) -> str:
    if severity is not None and severity >= CC_SEVERITY:
        return "CC"
    if severity is not None and severity >= SC_SEVERITY and ap == "H":
        return "SC"
    return ""


def high_risk(r: FmeaRow) -> bool:
    return (r.severity or 0) >= CC_SEVERITY or r.ap == "H"


# ---------------------------------------------------------------- 列


def spec_text(r) -> str:
    g = r.get if isinstance(r, dict) else lambda k, d=None: getattr(r, k, d)
    nom, usl, lsl, unit = g("nominal"), g("usl"), g("lsl"), g("unit") or ""
    if usl is None and lsl is None:
        txt = g("spec_text") or ""
        return f"{_f(nom)} {unit}".strip() if nom is not None and not txt else txt
    if usl is not None and lsl is not None:
        s = f"{_f(lsl)}～{_f(usl)} {unit}".strip()
        return f"{s}（{_f(nom)}）" if nom is not None else s
    if lsl is not None:
        return f"≥ {_f(lsl)} {unit}".strip()
    return f"≤ {_f(usl)} {unit}".strip()


def is_variable(r) -> bool:
    g = r.get if isinstance(r, dict) else lambda k, d=None: getattr(r, k, d)
    return g("usl") is not None or g("lsl") is not None


def _num(v, label: str) -> float | None:
    if v is None or v == "":
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        fail(422, f"{label}要是數字")
    if not math.isfinite(x):
        fail(422, f"{label}要是數字")
    return x


def _s(raw: dict, k: str, n: int) -> str:
    return str(raw.get(k) or "").strip()[:n]


def clean_row(db: Session, raw: dict, n: int) -> dict:
    if not isinstance(raw, dict):
        fail(422, "管制計畫列格式不正確")
    label = f"第 {n} 列"
    special = str(raw.get("special") or "").upper()
    if special not in SPECIAL:
        fail(422, f"{label}特殊特性只能是 CC、SC 或空白")
    char_type = raw.get("char_type") or "product"
    if char_type not in CHAR_TYPES:
        fail(422, f"{label}特性類別只能是產品或製程")
    source = raw.get("source") or "manual"
    if source not in SOURCES:
        fail(422, f"{label}來源不正確")
    out = {
        "process": _s(raw, "process", 200), "characteristic": _s(raw, "characteristic", 200), "char_type": char_type,
        "special": special, "unit": _s(raw, "unit", 16), "spec_text": _s(raw, "spec_text", 255), "method": _s(raw, "method", 200),
        "sample_size": _s(raw, "sample_size", 40), "frequency": _s(raw, "frequency", 80),
        "control_method": _s(raw, "control_method", 255), "reaction_plan": str(raw.get("reaction_plan") or "").strip()[:4000],
        "source": source, "match_key": _s(raw, "match_key", 240) if source != "manual" else "",
        "note": str(raw.get("note") or "").strip()[:2000], "gauge_id": None, "fmea_row_id": None,
    }
    for k, lbl in (("nominal", "公稱值"), ("usl", "規格上限"), ("lsl", "規格下限")):
        out[k] = _num(raw.get(k), f"{label}{lbl}")
    if out["usl"] is not None and out["lsl"] is not None and out["usl"] < out["lsl"]:
        fail(422, f"{label}規格上限不能小於下限")
    gid = raw.get("gauge_id")
    if gid:
        if not db.get(Gauge, gid):
            fail(404, f"{label}找不到量具")
        out["gauge_id"] = gid
    fid = raw.get("fmea_row_id")
    if fid:
        if not db.get(FmeaRow, fid):
            fail(404, f"{label}找不到 DFMEA 失效模式")
        out["fmea_row_id"] = fid
    return out


def row_problems(rows: list) -> list[str]:
    out = []
    if not rows:
        out.append("至少要有一列特性")
    for r in rows:
        g = r.get if isinstance(r, dict) else lambda k, d=None: getattr(r, k, d)
        name = f"第 {g('seq')} 列" + (f"「{g('characteristic')}」" if g("characteristic") else "")
        miss = [lbl for k, lbl in (("characteristic", "特性"), ("control_method", "管制方法"), ("reaction_plan", "反應計畫")) if not g(k)]
        if miss:
            out.append(f"{name}沒有填{'、'.join(miss)}")
    return out


def _gauge_brief(g: Gauge | None) -> dict | None:
    if not g:
        return None
    from app.services import gauges

    state, reason = gauges.validity(g)
    return {"id": g.id, "number": g.number, "name": g.name, "validity": state, "reason": reason}


def row_out(r: ControlPlanRow) -> dict:
    return {"id": r.id, "seq": r.seq, "process": r.process, "characteristic": r.characteristic, "char_type": r.char_type,
            "special": r.special, "nominal": r.nominal, "usl": r.usl, "lsl": r.lsl, "unit": r.unit, "spec_text": r.spec_text,
            "spec": spec_text(r), "variable": is_variable(r), "method": r.method, "gauge_id": r.gauge_id, "gauge": _gauge_brief(r.gauge),
            "sample_size": r.sample_size, "frequency": r.frequency, "control_method": r.control_method,
            "reaction_plan": r.reaction_plan, "source": r.source, "source_label": SOURCES.get(r.source, r.source),
            "match_key": r.match_key, "fmea_row_id": r.fmea_row_id, "note": r.note}


# ---------------------------------------------------------------- 載入與輸出


def _options():
    return (selectinload(ControlPlan.rows).selectinload(ControlPlanRow.gauge), selectinload(ControlPlan.document).selectinload(Document.versions),
            selectinload(ControlPlan.created_by), selectinload(ControlPlan.released_by), selectinload(ControlPlan.fmea))


def load(db: Session, pid: int) -> ControlPlan:
    p = db.scalar(select(ControlPlan).where(ControlPlan.id == pid).options(*_options()))
    if not p:
        fail(404, "找不到管制計畫")
    return p


def _doc_brief(d: Document | None) -> dict | None:
    if not d:
        return None
    latest = d.latest_released_version
    return {"id": d.id, "doc_number": d.doc_number, "full_number": d.full_number, "title": d.title,
            "doc_type": d.doc_type.value, "released_revision": latest.revision if latest else None}


def is_stale(p: ControlPlan) -> bool:
    if p.status != "released":
        return False
    latest = p.document.latest_released_version
    return bool(latest and p.based_on_revision and latest.revision != p.based_on_revision)


def plan_brief(p: ControlPlan, gaps: dict | None = None) -> dict:
    return {
        "id": p.id, "number": p.number, "rev": p.rev, "title": p.title, "phase": p.phase, "phase_label": PHASES.get(p.phase, p.phase),
        "status": p.status, "status_label": STATUS.get(p.status, p.status), "document": _doc_brief(p.document),
        "based_on_revision": p.based_on_revision, "stale": is_stale(p), "needs_review": p.needs_review,
        "review_reason": p.review_reason, "row_count": len(p.rows), "cc": sum(1 for r in p.rows if r.special == "CC"),
        "sc": sum(1 for r in p.rows if r.special == "SC"),
        "fmea": {"id": p.fmea.id, "number": p.fmea.number, "title": p.fmea.title} if p.fmea else None,
        "created_by": _name(p.created_by), "created_by_id": p.created_by_id, "released_by": _name(p.released_by),
        "released_at": _iso(p.released_at), "updated_at": _iso(p.updated_at),
        **({"blocking": gaps["blocking"], "warnings": gaps["warnings"], "coverage_pct": gaps["coverage_pct"]} if gaps else {}),
    }


def plan_out(db: Session, p: ControlPlan, user: User | None = None) -> dict:
    gaps = coverage(db, p)
    out = {**plan_brief(p, gaps), "team": p.team, "note": p.note, "fmea_id": p.fmea_id, "rows": [row_out(r) for r in p.rows],
           "gaps": gaps, "problems": row_problems(p.rows) if p.status == "draft" else []}
    if user is not None:
        out["can_edit"] = _is_editor(user)
    return out


def for_document(db: Session, doc_id: int, user: User) -> dict:
    doc = db.get(Document, doc_id)
    if not doc:
        fail(404, "找不到文件")
    rows = db.scalars(select(ControlPlan).where(ControlPlan.document_id == doc_id).options(*_options())
                      .order_by(ControlPlan.rev.desc())).all()
    released = next((p for p in rows if p.status == "released"), None)
    draft = next((p for p in rows if p.status == "draft"), None)
    fmeas = db.scalars(select(Fmea).where(Fmea.document_id == doc_id).order_by(Fmea.id.desc())).all()
    return {"document": _doc_brief(doc), "applicable": doc.doc_type in TARGET_TYPES,
            "released": plan_out(db, released, user) if released else None, "draft": plan_out(db, draft, user) if draft else None,
            "history": [plan_brief(p) for p in rows], "fmeas": [{"id": f.id, "number": f.number, "title": f.title, "status": f.status}
                                                            for f in fmeas],
            "can_edit": _is_editor(user)}


def search(db: Session, q: str = "", status: str | None = None, needs_review: bool = False, gaps: bool = False, cc: bool = False,
           document_id: int | None = None) -> list[dict]:
    stmt = select(ControlPlan).join(ControlPlan.document).options(*_options()).order_by(ControlPlan.id.desc())
    if status:
        stmt = stmt.where(ControlPlan.status == status)
    else:
        stmt = stmt.where(ControlPlan.status != "obsolete")
    if needs_review:
        stmt = stmt.where(ControlPlan.needs_review.is_(True))
    if document_id:
        stmt = stmt.where(ControlPlan.document_id == document_id)
    if cc:
        stmt = stmt.where(ControlPlan.id.in_(select(ControlPlanRow.plan_id).where(ControlPlanRow.special == "CC")))
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(ControlPlan.number.ilike(like) | ControlPlan.title.ilike(like) | Document.doc_number.ilike(like)
                          | Document.title.ilike(like))
    plans = db.scalars(stmt.limit(500)).all()
    ctx = _Context.bulk(db, plans)
    out = []
    for p in plans:
        gp = coverage(db, p, ctx)
        if gaps and not gp["blocking"]:
            continue
        out.append(plan_brief(p, gp))
    return out


# ---------------------------------------------------------------- 建立、編輯、發行


def _next_number(db: Session) -> str:
    from app.services.assembly import _next_number as nn

    return nn(db, ControlPlan, "CP")


def create(db: Session, user: User, document_id: int, data: dict | None = None) -> ControlPlan:
    _check_editor(user)
    data = data or {}
    doc = db.get(Document, document_id)
    if not doc:
        fail(404, "找不到文件")
    if doc.doc_type not in TARGET_TYPES:
        fail(422, "只有 3D 模型與 2D 圖面可以建立管制計畫")
    same = ControlPlan.document_id == doc.id
    if db.scalar(select(ControlPlan.id).where(same, ControlPlan.status == "draft")):
        fail(409, "這份文件已經有管制計畫草稿")
    if db.scalar(select(ControlPlan.id).where(same, ControlPlan.status == "released")):
        fail(409, "這份文件已經有發行的管制計畫，請用「開新版」修改")
    phase = data.get("phase") or "production"
    if phase not in PHASES:
        fail(422, "階段只能是試作、量試或量產")
    fmea_id = data.get("fmea_id") or db.scalar(select(Fmea.id).where(Fmea.document_id == doc.id).order_by(Fmea.id.desc()).limit(1))
    latest = doc.latest_released_version
    p = ControlPlan(number=_next_number(db), document=doc, rev=1, phase=phase,
                    title=str(data.get("title") or "").strip()[:200] or f"{doc.title} 管制計畫",
                    based_on_revision=latest.revision if latest else None, fmea_id=fmea_id, created_by_id=user.id)
    db.add(p)
    db.flush()
    audit.log(db, user, "cp_create", "control_plan", p.id, number=p.number, document=doc.id)
    return p


def _check_draft(p: ControlPlan) -> None:
    if p.status != "draft":
        fail(409, "只有草稿可以修改，已發行的請用「開新版」")


def update(db: Session, p: ControlPlan, user: User, data: dict) -> ControlPlan:
    """整份草稿一起存：表頭與各列（依傳入順序重新編號）。"""
    _check_editor(user)
    _check_draft(p)
    if "title" in data:
        title = str(data.get("title") or "").strip()[:200]
        if not title:
            fail(422, "請填寫管制計畫名稱")
        p.title = title
    if "phase" in data:
        if data["phase"] not in PHASES:
            fail(422, "階段只能是試作、量試或量產")
        p.phase = data["phase"]
    if "team" in data:
        p.team = str(data.get("team") or "").strip()[:255]
    if "note" in data:
        p.note = str(data.get("note") or "")[:4000]
    if "fmea_id" in data:
        fid = data.get("fmea_id")
        if fid and not db.get(Fmea, fid):
            fail(404, "找不到 DFMEA")
        p.fmea_id = fid or None
    if "rows" in data:
        raw = data.get("rows") or []
        if len(raw) > MAX_ROWS:
            fail(422, f"管制計畫最多 {MAX_ROWS} 列")
        rows = [ControlPlanRow(seq=i, **clean_row(db, r, i)) for i, r in enumerate(raw, 1)]
        p.rows.clear()
        db.flush()
        p.rows.extend(rows)
    p.updated_at = utcnow()
    db.flush()
    audit.log(db, user, "cp_update", "control_plan", p.id, number=p.number, rows=len(p.rows))
    return p


def release(db: Session, p: ControlPlan, user: User) -> ControlPlan:
    _check_editor(user)
    _check_draft(p)
    problems = row_problems(p.rows)
    if problems:
        fail(422, "還不能發行：" + "；".join(problems[:5]))
    latest = p.document.latest_released_version
    if not latest:
        fail(409, "文件還沒有發行版，請先發行文件再發行管制計畫")
    gaps = coverage(db, p)
    if gaps["blocking"]:
        msgs = [g["message"] for g in gaps["items"] if g["level"] == "block"]
        fail(422, f"還有 {gaps['blocking']} 個必須處理的缺口：" + "；".join(msgs[:5]))
    for old in db.scalars(select(ControlPlan).where(ControlPlan.document_id == p.document_id, ControlPlan.status == "released")).all():
        old.status = "obsolete"
    p.status, p.released_by_id, p.released_at = "released", user.id, utcnow()
    p.based_on_revision = latest.revision
    p.needs_review, p.review_reason = False, ""
    db.flush()
    audit.log(db, user, "cp_release", "control_plan", p.id, number=p.number, rev=p.rev, revision=latest.revision,
              cc=sum(1 for r in p.rows if r.special == "CC"), sc=sum(1 for r in p.rows if r.special == "SC"))
    return p


def revise(db: Session, p: ControlPlan, user: User) -> ControlPlan:
    _check_editor(user)
    if p.status != "released":
        fail(409, "只有發行中的管制計畫可以開新版")
    if db.scalar(select(ControlPlan.id).where(ControlPlan.document_id == p.document_id, ControlPlan.status == "draft")):
        fail(409, "這份文件已經有管制計畫草稿")
    latest = p.document.latest_released_version
    new = ControlPlan(number=p.number, document_id=p.document_id, rev=p.rev + 1, phase=p.phase, title=p.title, team=p.team,
                      note=p.note, fmea_id=p.fmea_id, based_on_revision=latest.revision if latest else p.based_on_revision,
                      created_by_id=user.id)
    cols = ("seq", "process", "characteristic", "char_type", "special", "nominal", "usl", "lsl", "unit", "spec_text", "method",
            "gauge_id", "sample_size", "frequency", "control_method", "reaction_plan", "source", "match_key", "fmea_row_id", "note")
    new.rows = [ControlPlanRow(**{c: getattr(r, c) for c in cols}) for r in p.rows]
    db.add(new)
    db.flush()
    audit.log(db, user, "cp_revise", "control_plan", new.id, number=new.number, rev=new.rev, from_id=p.id)
    return new


def obsolete(db: Session, p: ControlPlan, user: User) -> None:
    _check_editor(user)
    if p.status == "obsolete":
        fail(409, "這份管制計畫已經作廢")
    if p.status == "draft":
        audit.log(db, user, "cp_delete_draft", "control_plan", p.id, number=p.number)
        db.delete(p)
        db.flush()
        return
    p.status, p.needs_review = "obsolete", False
    db.flush()
    audit.log(db, user, "cp_obsolete", "control_plan", p.id, number=p.number)


def confirm_keep(db: Session, p: ControlPlan, user: User, note: str) -> ControlPlan:
    """需重新確認時，確認內容仍適用並沿用。"""
    _check_editor(user)
    if p.status != "released" or not p.needs_review:
        fail(409, "這份管制計畫不需要重新確認")
    note = (note or "").strip()
    if not note:
        fail(422, "請說明為什麼沿用（例如：改版不影響管制特性）")
    latest = p.document.latest_released_version
    audit.log(db, user, "cp_confirm_keep", "control_plan", p.id, number=p.number, reason=p.review_reason, note=note[:500],
              revision=latest.revision if latest else None)
    p.needs_review, p.review_reason = False, ""
    if latest:
        p.based_on_revision = latest.revision
    db.flush()
    return p


# ---------------------------------------------------------------- 來源


def _wi_checks(db: Session, doc_id: int) -> list[tuple[WorkInstruction, dict, dict]]:
    """發行中的組裝與出廠檢驗指導書的扭力與量測項。"""
    from app.services import assembly

    out = []
    for wi in db.scalars(select(WorkInstruction).where(WorkInstruction.document_id == doc_id, WorkInstruction.status == "released")
                         .options(selectinload(WorkInstruction.steps)).order_by(WorkInstruction.kind)):
        for s in wi.steps:
            for c in s.checks or []:
                if c.get("kind") in assembly.NUMERIC:
                    out.append((wi, {"seq": s.seq, "title": s.title}, c))
    return out


def _fmea_rows(db: Session, p: ControlPlan | None, doc_id: int) -> list[tuple[Fmea, FmeaRow]]:
    ids = set(db.scalars(select(Fmea.id).where(Fmea.document_id == doc_id)))
    if p and p.fmea_id:
        ids.add(p.fmea_id)
    if not ids:
        return []
    out = []
    for f in db.scalars(select(Fmea).where(Fmea.id.in_(ids)).options(selectinload(Fmea.rows)).order_by(Fmea.id)):
        for r in f.rows:
            out.append((f, r))
    return out


def inspection_key(it: dict) -> str:
    return f"b:{it['balloon']}" if it.get("balloon") else f"n:{it.get('characteristic') or ''}"


def candidates(db: Session, doc_id: int, plan_id: int | None = None) -> dict:
    """可以帶入的特性；已在計畫中的標示 in_plan。每筆附可直接加入草稿的 row。"""
    from app.services import assembly, inspections

    doc = db.get(Document, doc_id)
    if not doc:
        fail(404, "找不到文件")
    p = load(db, plan_id) if plan_id else None
    have_keys = {(r.source if r.source != "calibration" else "assembly", r.match_key) for r in (p.rows if p else []) if r.match_key}
    have_fmea = {r.fmea_row_id for r in (p.rows if p else []) if r.fmea_row_id}
    fm = []
    for f, r in _fmea_rows(db, p, doc_id):
        sp = suggest_special(r.severity, r.ap)
        name = (r.failure_mode or r.item or "").strip()
        fm.append({"key": f"f:{r.id}", "fmea": {"id": f.id, "number": f.number}, "item": r.item, "failure_mode": r.failure_mode,
                   "effect": r.effect, "severity": r.severity, "ap": r.ap, "suggest": sp, "high_risk": high_risk(r),
                   "in_plan": r.id in have_fmea,
                   "row": {"process": r.item[:200], "characteristic": name[:200], "char_type": "product", "special": sp,
                           "spec_text": "", "method": "", "control_method": (r.detection_ctrl or r.prevention or "")[:255],
                           "reaction_plan": "", "source": "fmea", "match_key": "", "fmea_row_id": r.id,
                           "note": f"DFMEA {f.number}：S{r.severity or '-'} AP {r.ap or '-'}"}})
    ins = []
    for it in inspections.last_items(db, doc_id):
        key = inspection_key(it)
        lo, hi = inspections.limits(it)
        var = it["item_type"] == "variable"
        name = it["characteristic"]
        ins.append({"key": key, "balloon": it["balloon"], "characteristic": name, "item_type": it["item_type"],
                    "spec": spec_text({"nominal": it["nominal"], "usl": hi, "lsl": lo, "unit": it["unit"]}) if var else "",
                    "in_plan": ("inspection", key) in have_keys,
                    "row": {"process": "檢驗", "characteristic": (f"#{it['balloon']} " if it["balloon"] else "") + name,
                            "char_type": "product", "special": "", "nominal": it["nominal"] if var else None,
                            "usl": hi if var else None, "lsl": lo if var else None, "unit": it["unit"] if var else "",
                            "spec_text": "" if var else "外觀／功能 OK", "method": it["instrument"], "gauge_id": it["gauge_id"],
                            "sample_size": "", "frequency": "每批", "control_method": "首件／進料檢驗紀錄",
                            "reaction_plan": "隔離不良品，通知品保判定，追查原因並記錄", "source": "inspection", "match_key": key}})
    wis = []
    for wi, s, c in _wi_checks(db, doc_id):
        key = f"{s['seq']}:{c['key']}"
        lo, hi = assembly.limits(c)
        label = c.get("label") or assembly.KINDS[c["kind"]]
        kind_label = assembly.WI_KINDS.get(wi.kind, wi.kind)
        wis.append({"key": key, "wi": {"id": wi.id, "number": wi.number, "kind": wi.kind, "kind_label": kind_label},
                    "step": s["seq"], "step_title": s["title"], "label": label, "kind": c["kind"], "spec": assembly.spec_text(c),
                    "in_plan": ("assembly", key) in have_keys,
                    "row": {"process": f"{kind_label} 步驟 {s['seq']} {s['title']}".strip()[:200], "characteristic": label[:200],
                            "char_type": "process" if c["kind"] == "torque" else "product", "special": "",
                            "nominal": c.get("nominal"), "usl": hi, "lsl": lo, "unit": c.get("unit") or "", "spec_text": "",
                            "method": "扭力扳手" if c["kind"] == "torque" else "", "sample_size": "1", "frequency": "每台",
                            "control_method": "組裝紀錄（平板逐台記錄）", "reaction_plan": "停止作業，重新調整後複量；NG 須工程師特採或開品質異常",
                            "source": "assembly", "match_key": key}})
    return {"fmea": fm, "inspection": ins, "assembly": wis}


# ---------------------------------------------------------------- 覆蓋率與缺口


class _Context:
    """覆蓋率計算需要的資料；清單一次載入多份文件，避免逐份查詢。"""

    def __init__(self):
        self.insp: dict[int, set[str]] = {}
        self.wi: dict[int, set[str]] = {}
        self.spc: dict[int, set[str]] = {}
        self.fmea: dict[int, list[FmeaRow]] = {}
        self.fmea_ids: dict[int, set[int]] = {}

    @classmethod
    def bulk(cls, db: Session, plans: list[ControlPlan]) -> _Context:
        from app.models import Inspection, InspectionItem, SpcCharacteristic

        ctx = cls()
        doc_ids = {p.document_id for p in plans}
        if not doc_ids:
            return ctx
        last = dict(db.execute(select(Inspection.document_id, func.max(Inspection.id))
                               .where(Inspection.document_id.in_(doc_ids), Inspection.id.in_(select(InspectionItem.inspection_id)))
                               .group_by(Inspection.document_id)).all())
        for d in doc_ids:
            ctx.insp[d], ctx.wi[d], ctx.spc[d] = set(), set(), set()
        if last:
            by_x = {x: d for d, x in last.items()}
            for x, b, ch in db.execute(select(InspectionItem.inspection_id, InspectionItem.balloon, InspectionItem.characteristic)
                                       .where(InspectionItem.inspection_id.in_(by_x))):
                ctx.insp[by_x[x]].add(inspection_key({"balloon": b, "characteristic": ch}))
        from app.services import assembly
        from app.models import WorkInstructionStep

        for d, seq, checks in db.execute(select(WorkInstruction.document_id, WorkInstructionStep.seq, WorkInstructionStep.checks)
                                         .join(WorkInstructionStep, WorkInstructionStep.wi_id == WorkInstruction.id)
                                         .where(WorkInstruction.document_id.in_(doc_ids), WorkInstruction.status == "released")):
            for c in checks or []:
                if c.get("kind") in assembly.NUMERIC:
                    ctx.wi[d].add(f"{seq}:{c.get('key')}")
        for d, key in db.execute(select(SpcCharacteristic.document_id, SpcCharacteristic.match_key)
                                 .where(SpcCharacteristic.document_id.in_(doc_ids))):
            ctx.spc[d].add(key)
        fids = set(db.scalars(select(Fmea.id).where(Fmea.document_id.in_(doc_ids)))) | {p.fmea_id for p in plans if p.fmea_id}
        rows_by_f: dict[int, list[FmeaRow]] = {}
        fdoc: dict[int, int] = {}
        if fids:
            fdoc = dict(db.execute(select(Fmea.id, Fmea.document_id).where(Fmea.id.in_(fids))).all())
            for r in db.scalars(select(FmeaRow).where(FmeaRow.fmea_id.in_(fids)).order_by(FmeaRow.fmea_id, FmeaRow.sort, FmeaRow.id)):
                rows_by_f.setdefault(r.fmea_id, []).append(r)
        for p in plans:
            ids = {f for f, d in fdoc.items() if d == p.document_id} | ({p.fmea_id} if p.fmea_id else set())
            ctx.fmea[p.id] = [r for f in sorted(ids) for r in rows_by_f.get(f, [])]
        return ctx


def coverage(db: Session, p: ControlPlan, ctx: _Context | None = None) -> dict:
    ctx = ctx or _Context.bulk(db, [p])
    doc_id = p.document_id
    insp, wi, spc_keys = ctx.insp.get(doc_id, set()), ctx.wi.get(doc_id, set()), ctx.spc.get(doc_id, set())
    items: list[dict] = []

    def add(level, kind, message, seq=None):
        items.append({"level": level, "kind": kind, "message": message, "seq": seq})

    for r in p.rows:
        name = f"第 {r.seq} 列「{r.characteristic or '—'}」"
        if is_variable(r):
            if not r.gauge_id:
                add("block", "no_gauge", f"{name}是計量特性，沒有指定量具", r.seq)
            elif r.gauge is not None:
                from app.services import gauges

                state, reason = gauges.validity(r.gauge)
                if state == "invalid":
                    add("block", "gauge_invalid", f"{name}的量具無法使用：{reason}", r.seq)
                elif state == "due_soon":
                    add("warn", "gauge_due", f"{name}的量具即將到期：{reason}", r.seq)
            if r.special and not (r.match_key and r.match_key in spc_keys):
                if r.source in ("inspection", "assembly", "calibration") and r.match_key:
                    add("block", "no_spc", f"{name}是{r.special}特性，還沒有建立 SPC 管制項目", r.seq)
                else:
                    add("warn", "no_spc", f"{name}是{r.special}特性，沒有可對應的量測來源，無法建立 SPC", r.seq)
        if r.source == "inspection" and r.match_key and r.match_key not in insp:
            add("warn", "source_gone", f"{name}的檢驗項目已不在最近的檢驗單中", r.seq)
        elif r.source in ("assembly", "calibration") and r.match_key and r.match_key not in wi:
            add("warn", "source_gone", f"{name}的量測項已不在發行中的作業指導書", r.seq)
        elif r.source == "fmea" and not r.fmea_row_id:
            add("warn", "source_gone", f"{name}對應的 DFMEA 失效模式已被刪除", r.seq)
    covered_f = {r.fmea_row_id for r in p.rows if r.fmea_row_id}
    keys = {r.match_key for r in p.rows if r.match_key}
    risky = [r for r in ctx.fmea.get(p.id, []) if high_risk(r)]
    for fr in risky:
        if fr.id not in covered_f:
            add("block", "fmea_uncovered", f"DFMEA 高風險失效模式「{(fr.failure_mode or fr.item)[:40]}」"
                f"（S{fr.severity or '-'}／AP {fr.ap or '-'}）沒有列入管制計畫")
    miss_i = sorted(insp - keys)
    miss_w = sorted(wi - keys)
    if miss_i:
        add("warn", "inspection_missing", f"檢驗單還有 {len(miss_i)} 個項目沒有列入：" + "、".join(k[2:] for k in miss_i[:5]))
    if miss_w:
        add("warn", "wi_missing", f"作業指導書還有 {len(miss_w)} 個扭力／量測項沒有列入：" + "、".join(miss_w[:5]))
    total = len(risky) + len(insp) + len(wi)
    done = sum(1 for fr in risky if fr.id in covered_f) + len(insp & keys) + len(wi & keys)
    return {"items": items, "blocking": sum(1 for i in items if i["level"] == "block"),
            "warnings": sum(1 for i in items if i["level"] == "warn"),
            "coverage_pct": round(100 * done / total) if total else 100, "covered": done, "total": total}


# ---------------------------------------------------------------- 特殊特性（給檢驗單、指導書、SPC）


def special_map(db: Session, doc_id: int) -> dict[str, str]:
    """發行中管制計畫的 {match_key: CC／SC}。"""
    rows = db.execute(select(ControlPlanRow.match_key, ControlPlanRow.special).join(ControlPlan, ControlPlanRow.plan_id == ControlPlan.id)
                      .where(ControlPlan.document_id == doc_id, ControlPlan.status == "released", ControlPlanRow.special != "",
                             ControlPlanRow.match_key != "")).all()
    return {k: s for k, s in rows}


def special_index(db: Session) -> dict[tuple[int, str], str]:
    rows = db.execute(select(ControlPlan.document_id, ControlPlanRow.match_key, ControlPlanRow.special)
                      .join(ControlPlan, ControlPlanRow.plan_id == ControlPlan.id)
                      .where(ControlPlan.status == "released", ControlPlanRow.special != "", ControlPlanRow.match_key != "")).all()
    return {(d, k): s for d, k, s in rows}


def annotate_items(db: Session | None, doc_id: int, items: list[dict]) -> None:
    sm = special_map(db, doc_id) if db is not None else {}
    for it in items:
        it["special"] = sm.get(inspection_key(it), "")


def annotate_steps(db: Session | None, doc_id: int, steps: list[dict]) -> None:
    sm = special_map(db, doc_id) if db is not None else {}
    for s in steps:
        for c in s.get("checks") or []:
            c["special"] = sm.get(f"{s['seq']}:{c['key']}", "")


def session_of(obj) -> Session | None:
    return object_session(obj)


def for_fmea(db: Session, fmea_id: int) -> dict[int, list[dict]]:
    """DFMEA 每列被哪些（非作廢）管制計畫涵蓋。"""
    out: dict[int, list[dict]] = {}
    rows = db.execute(select(ControlPlanRow.fmea_row_id, ControlPlanRow.special, ControlPlan.id, ControlPlan.number, ControlPlan.rev,
                             ControlPlan.status, ControlPlan.document_id)
                      .join(ControlPlan, ControlPlanRow.plan_id == ControlPlan.id).join(FmeaRow, ControlPlanRow.fmea_row_id == FmeaRow.id)
                      .where(FmeaRow.fmea_id == fmea_id, ControlPlan.status != "obsolete")).all()
    for rid, sp, pid, num, rev, st, did in rows:
        out.setdefault(rid, []).append({"id": pid, "number": num, "rev": rev, "status": st, "special": sp, "document_id": did})
    return out


def template_items(db: Session, doc_id: int) -> list[dict] | None:
    """發行中管制計畫的檢驗項目（給新檢驗單帶入）；沒有發行版回傳 None。"""
    p = db.scalar(select(ControlPlan).where(ControlPlan.document_id == doc_id, ControlPlan.status == "released")
                  .options(selectinload(ControlPlan.rows)))
    if not p:
        return None
    out = []
    for r in p.rows:
        if r.source != "inspection" or not r.match_key:
            continue
        balloon = r.match_key[2:] if r.match_key.startswith("b:") else ""
        name = r.characteristic
        if balloon and name.startswith(f"#{balloon} "):
            name = name[len(balloon) + 2:]
        if not balloon:
            name = r.match_key[2:]
        var = is_variable(r)
        nom = r.nominal if r.nominal is not None else ((r.usl + r.lsl) / 2 if r.usl is not None and r.lsl is not None else None)
        out.append({"balloon": balloon, "characteristic": name, "item_type": "variable" if var and nom is not None else "attribute",
                    "nominal": nom if var else None, "upper_tol": (r.usl - nom) if var and nom is not None and r.usl is not None else None,
                    "lower_tol": (r.lsl - nom) if var and nom is not None and r.lsl is not None else None, "unit": r.unit,
                    "instrument": r.method[:100], "gauge_id": r.gauge_id, "note": r.special and f"{r.special} {SPECIAL[r.special]}" or "",
                    "values": []})
    return out or None


# ---------------------------------------------------------------- 改版連動


def _mark(db: Session, plans: list[ControlPlan], reason: str, user: User | None) -> int:
    n = 0
    for p in plans:
        if p.status != "released":
            continue
        p.needs_review = True
        p.review_reason = reason[:1000]
        n += 1
        notify(db, [p.created_by, p.released_by], f"管制計畫需重新確認：{p.number}",
               f"{reason}。請確認管制計畫 {p.number} 第 {p.rev} 版 {p.title} 是否仍適用，可確認沿用或開新版修改。",
               f"/documents/{p.document_id}?tab=cp", exclude=user)
    db.flush()
    return n


def _released_for(db: Session, doc_id: int) -> list[ControlPlan]:
    return list(db.scalars(select(ControlPlan).where(ControlPlan.document_id == doc_id, ControlPlan.status == "released")
                           .options(selectinload(ControlPlan.created_by), selectinload(ControlPlan.released_by))))


def on_released(db: Session, doc: Document, user: User) -> None:
    latest = doc.latest_released_version
    plans = [p for p in _released_for(db, doc.id) if latest and p.based_on_revision != latest.revision]
    if plans:
        _mark(db, plans, f"{doc.full_number} {doc.title} 已發行 {latest.revision} 版", user)


def on_fmea_confirmed(db: Session, f: Fmea, user: User) -> None:
    plans = list(db.scalars(select(ControlPlan).where(ControlPlan.status == "released",
                                                      (ControlPlan.fmea_id == f.id) | (ControlPlan.document_id == f.document_id))))
    if plans:
        _mark(db, plans, f"DFMEA {f.number} {f.title} 已重新確認", user)


def on_wi_released(db: Session, wi: WorkInstruction, user: User) -> None:
    from app.services import assembly

    plans = _released_for(db, wi.document_id)
    if plans:
        _mark(db, plans, f"{assembly.WI_KINDS.get(wi.kind, wi.kind)}指導書 {wi.number} 第 {wi.rev} 版已發行", user)


def counts_for(db: Session, user: User) -> dict:
    n = db.scalar(select(func.count()).select_from(ControlPlan).where(
        ControlPlan.status == "released", ControlPlan.needs_review.is_(True),
        (ControlPlan.created_by_id == user.id) | (ControlPlan.released_by_id == user.id))) or 0
    return {"control_plans_review": n}


# ---------------------------------------------------------------- 輸出

HEAD = ["序", "工序／步驟", "特性", "產品／製程", "特殊特性", "規格／公差", "評估量測技術", "量具", "樣本數", "頻率", "管制方法",
        "反應計畫", "來源", "備註"]
WIDTHS = [5, 22, 24, 9, 9, 22, 16, 16, 8, 10, 24, 34, 12, 24]


def _export_rows(p: ControlPlan) -> list[list]:
    return [[r.seq, r.process, r.characteristic, CHAR_TYPES.get(r.char_type, r.char_type),
             f"{SYMBOL[r.special]} {r.special}" if r.special else "", spec_text(r), r.method,
             (f"{r.gauge.number} {r.gauge.name}" if r.gauge else ""), r.sample_size, r.frequency, r.control_method, r.reaction_plan,
             SOURCES.get(r.source, r.source), r.note] for r in p.rows]


def _header_lines(p: ControlPlan) -> list[tuple[str, str]]:
    d = p.document
    return [("管制計畫", f"{p.number} 第 {p.rev} 版　{p.title}"), ("階段", PHASES.get(p.phase, p.phase)),
            ("零件／組立", f"{d.full_number} {d.title}（依 {p.based_on_revision or '—'} 版）"),
            ("核心小組", p.team or "—"), ("狀態", STATUS.get(p.status, p.status)),
            ("發行", f"{_name(p.released_by)} {p.released_at.date().isoformat() if p.released_at else ''}".strip() or "—"),
            ("DFMEA", f"{p.fmea.number} {p.fmea.title}" if p.fmea else "—")]


def export_excel(p: ControlPlan) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    from app.services.ecn_effectivity import _sheet

    wb = Workbook()
    ws = _sheet(wb, "管制計畫", HEAD, _export_rows(p), WIDTHS, first=True)
    red, orange = PatternFill("solid", fgColor="FDE2E1"), PatternFill("solid", fgColor="FFF1DC")
    for i, r in enumerate(p.rows, start=2):
        for c in ws[i]:
            c.alignment = Alignment(wrap_text=True, vertical="top")
        if r.special:
            ws.cell(row=i, column=5).fill = red if r.special == "CC" else orange
            ws.cell(row=i, column=5).font = Font(bold=True)
    info = wb.create_sheet("表頭")
    for k, v in _header_lines(p):
        info.append([k, v])
    info.append(["特殊特性", "◆ CC 關鍵特性（影響安全或法規）　▲ SC 重要特性（影響功能、精度或組裝）"])
    info.column_dimensions["A"].width = 14
    info.column_dimensions["B"].width = 80
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def report_pdf(p: ControlPlan) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from app.services import watermark

    font = watermark._font_name(watermark.font_path())
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=10 * mm, rightMargin=10 * mm, topMargin=10 * mm,
                            bottomMargin=10 * mm, title=f"管制計畫 {p.number}")
    st = ParagraphStyle("c", fontName=font, fontSize=7, leading=8.5)
    title = ParagraphStyle("t", fontName=font, fontSize=13, leading=16)
    info = ParagraphStyle("i", fontName=font, fontSize=8, leading=10)
    story = [Paragraph(f"管制計畫　{p.number} 第 {p.rev} 版", title), Spacer(0, 2 * mm),
             Paragraph("　".join(f"{k}：{v}" for k, v in _header_lines(p)), info), Spacer(0, 3 * mm)]
    head = ["序", "工序／步驟", "特性", "類別", "特殊", "規格／公差", "量測技術", "量具", "樣本", "頻率", "管制方法", "反應計畫"]

    def P(x):
        return Paragraph(str(x or "").replace("&", "&amp;").replace("<", "&lt;").replace("\n", "<br/>"), st)

    data = [[P(h) for h in head]] + [[P(c) for c in row[:12]] for row in _export_rows(p)]
    widths = [8, 32, 36, 12, 12, 30, 22, 24, 12, 16, 36, 37]
    t = Table(data, colWidths=[w * mm for w in widths], repeatRows=1)
    style = [("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#999999")), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(pdf_brand.HEAD_BG)),
             ("VALIGN", (0, 0), (-1, -1), "TOP")]
    for i, r in enumerate(p.rows, start=1):
        if r.special:
            style.append(("BACKGROUND", (4, i), (4, i), colors.HexColor("#FDE2E1" if r.special == "CC" else "#FFF1DC")))
    t.setStyle(TableStyle(style))
    story += [t, Spacer(0, 3 * mm), Paragraph("◆ CC 關鍵特性　▲ SC 重要特性", info)]
    pdf_brand.build(doc, story)
    return buf.getvalue()

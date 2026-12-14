"""設計檢查清單 DFM／DFA（P53）。

DFM：依製程套用規則逐項判定；規則可設自動判定（料號零件族參數與門檻比較），缺參數時改人工判定。
DFA：組立逐個子件評估必要性（相對運動、必須不同材質、必須可拆）與取放、裝入難度，
算出理論最少零件數、估計組裝秒數與 DFA 指標（3 × 理論最少零件數 ÷ 總秒數，Boothroyd-Dewhurst 簡化法）。
"""

from __future__ import annotations

import io
import re
from collections import defaultdict

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    DfaAnalysis,
    DfaRow,
    DfmReview,
    DfmReviewItem,
    DfmRule,
    Document,
    Item,
    PurchasedPart,
    Role,
    SystemSetting,
    User,
    WorkCenter,
    utcnow,
)
from app.services import audit
from app.services.versioning import VersioningError

PROCESSES = {"sheet_metal": "鈑金", "machining": "銑削／綜合加工", "turning": "車削", "welding": "焊接", "casting": "鑄造", "molding": "塑膠射出"}
SEVERITY = {"must": "必須", "should": "建議"}
CHECKS = {"": "人工判定", "param_min": "參數 ≥ 門檻", "param_max": "參數 ≤ 門檻", "param_ratio_min": "參數 ÷ 參考參數 ≥ 門檻",
          "param_ratio_max": "參數 ÷ 參考參數 ≤ 門檻"}
RESULTS = {"ok": "符合", "ng": "不符合", "na": "不適用"}
HANDLING = {"easy": ("容易取放", 1.5), "orient": ("需要轉向對位", 3.0), "small": ("細小、易滑或需工具夾取", 4.0),
            "heavy": ("笨重、易纏或需兩人", 6.0)}
INSERTION = {"snap": ("直接放入或卡扣", 1.5), "align": ("需對位或扶持", 3.5), "screw": ("螺絲鎖付", 6.0), "hard": ("受阻擋、需翻面或壓入", 8.0)}
KINDS = {"make": "自製", "assy": "子組立", "buy": "外購", "fastener": "緊固件"}
SUBMIT_MODES = {"off": "不檢查", "warn": "送審時提示", "block": "有未解決的必須項目不能送審"}
KEY = "dfm_settings"
FASTENER_WORDS = ("螺絲", "螺栓", "螺帽", "螺母", "墊圈", "華司", "彈簧墊", "銷", "鉚釘", "扣環", "BOLT", "SCREW", "NUT", "WASHER", "PIN")


def fail(status: int, msg: str):
    raise VersioningError(status, msg)


def _editor(user: User) -> None:
    if user.role not in (Role.admin, Role.engineer):
        fail(403, "只有工程師與管理員可以填寫 DFM／DFA")


def _admin(user: User) -> None:
    if user.role != Role.admin:
        fail(403, "只有管理員可以維護 DFM 規則與設定")


def _user(u: User | None) -> dict | None:
    return {"id": u.id, "username": u.username, "display_name": u.display_name} if u else None


def _doc(d: Document | None) -> dict | None:
    return {"id": d.id, "full_number": d.full_number, "doc_number": d.doc_number, "title": d.title} if d else None


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = dict(row.value) if row else {}
    mode = v.get("submit_check")
    return {"submit_check": mode if mode in SUBMIT_MODES else "off"}


def save_config(db: Session, user: User, value: dict) -> dict:
    _admin(user)
    mode = (value or {}).get("submit_check")
    if mode not in SUBMIT_MODES:
        fail(422, "送審檢查設定不正確")
    row = db.get(SystemSetting, KEY)
    if row is None:
        row = SystemSetting(key=KEY, value={})
        db.add(row)
    row.value = {"submit_check": mode}
    row.updated_by_id = user.id
    audit.log(db, user, "dfm_settings", "system_setting", None, submit_check=mode)
    return get_config(db)


# ---------------------------------------------------------------- 規則


def rule_out(r: DfmRule, used: int = 0) -> dict:
    return {"id": r.id, "process": r.process, "code": r.code, "title": r.title, "guidance": r.guidance, "severity": r.severity,
            "check": r.check, "param": r.param, "ref_param": r.ref_param, "value": r.value, "material_category": r.material_category,
            "standard_document": _doc(r.standard_document), "clause": r.clause, "sort": r.sort, "is_active": r.is_active, "used": used}


def list_rules(db: Session, process: str | None = None) -> list[dict]:
    used = dict(db.execute(select(DfmReviewItem.rule_id, func.count()).group_by(DfmReviewItem.rule_id)).all())
    stmt = select(DfmRule).order_by(DfmRule.sort, DfmRule.id).options(selectinload(DfmRule.standard_document))
    if process:
        stmt = stmt.where(DfmRule.process == process)
    return [rule_out(r, used.get(r.id, 0)) for r in db.scalars(stmt).all()]


def _clean_rule(data: dict) -> dict:
    d = {k: data.get(k) for k in ("process", "code", "title", "guidance", "severity", "check", "param", "ref_param", "value",
                                  "material_category", "standard_document_id", "clause", "is_active")}
    d["code"] = (d["code"] or "").strip().upper()
    d["title"] = (d["title"] or "").strip()
    if not d["code"] or not d["title"]:
        fail(422, "請填寫代號與標題")
    if d["process"] not in PROCESSES:
        fail(422, "製程不正確")
    if (d["severity"] or "should") not in SEVERITY:
        fail(422, "嚴重度不正確")
    d["severity"] = d["severity"] or "should"
    d["check"] = d["check"] or ""
    if d["check"] not in CHECKS:
        fail(422, "判定方式不正確")
    d["param"] = (d["param"] or "").strip()
    d["ref_param"] = (d["ref_param"] or "").strip()
    if d["check"]:
        if not d["param"] or d["value"] is None:
            fail(422, "自動判定要填參數與門檻")
        if d["check"].startswith("param_ratio") and not d["ref_param"]:
            fail(422, "比值判定要填參考參數")
    for k in ("guidance", "material_category", "clause"):
        d[k] = (d[k] or "").strip()
    return d


def save_rule(db: Session, user: User, data: dict, r: DfmRule | None = None) -> DfmRule:
    _admin(user)
    d = _clean_rule(data)
    dup = db.scalar(select(DfmRule).where(DfmRule.code == d["code"]))
    if dup is not None and (r is None or dup.id != r.id):
        fail(409, f"規則代號 {d['code']} 已存在")
    if d["standard_document_id"] and not db.get(Document, d["standard_document_id"]):
        fail(404, "找不到規範文件")
    new = r is None
    if new:
        r = DfmRule(sort=(db.scalar(select(func.max(DfmRule.sort))) or 0) + 1)
        db.add(r)
    active = d.pop("is_active")
    for k, v in d.items():
        setattr(r, k, v)
    if active is not None:
        r.is_active = bool(active)
    db.flush()
    db.refresh(r)
    audit.log(db, user, "dfm_rule_create" if new else "dfm_rule_update", "dfm_rule", r.id, code=r.code)
    return r


def delete_rule(db: Session, user: User, r: DfmRule) -> str:
    _admin(user)
    if db.scalar(select(func.count()).select_from(DfmReviewItem).where(DfmReviewItem.rule_id == r.id)):
        r.is_active = False
        audit.log(db, user, "dfm_rule_update", "dfm_rule", r.id, code=r.code, is_active=False)
        return "deactivated"
    audit.log(db, user, "dfm_rule_delete", "dfm_rule", r.id, code=r.code)
    db.delete(r)
    return "deleted"


def _num(v) -> float | None:
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    m = re.search(r"-?\d+(?:\.\d+)?", str(v))
    return float(m.group()) if m else None


def evaluate(check: str, param: str, ref_param: str, value: float | None, params: dict) -> tuple[str, str]:
    """回傳（auto_result, 說明）。auto_result：ok / ng / 空白（缺參數或人工判定）。"""
    if not check:
        return "", ""
    p = _num((params or {}).get(param))
    if p is None:
        return "", f"料號沒有參數 {param}，請人工判定"
    if check in ("param_min", "param_max"):
        ok = p >= value if check == "param_min" else p <= value
        sign = "≥" if check == "param_min" else "≤"
        return ("ok" if ok else "ng"), f"{param} = {p:g}（要 {sign} {value:g}）"
    r = _num((params or {}).get(ref_param))
    if r is None or r == 0:
        return "", f"料號沒有參數 {ref_param}，請人工判定"
    ratio = p / r
    ok = ratio >= value if check == "param_ratio_min" else ratio <= value
    sign = "≥" if check == "param_ratio_min" else "≤"
    return ("ok" if ok else "ng"), f"{param} ÷ {ref_param} = {p:g} ÷ {r:g} = {ratio:.2f}（要 {sign} {value:g}）"


def test_rule(data: dict, params: dict) -> dict:
    d = _clean_rule({"code": "TEST", "title": "試跑", **data})
    res, text = evaluate(d["check"], d["param"], d["ref_param"], d["value"], params)
    return {"auto_result": res, "auto_text": text}


# ---------------------------------------------------------------- DFM 檢查


def item_for(db: Session, doc: Document) -> Item | None:
    return db.scalar(select(Item).where(Item.number == doc.doc_number).options(selectinload(Item.material_ref)))


SHEET_MATERIALS = ("SPCC", "SECC", "SGCC", "SPHC", "SPHC-P", "SAPH", "AL5052", "A5052")


def suggest(doc: Document, item: Item | None) -> list[str]:
    """依材質、零件族與品名建議製程。"""
    text = f"{doc.title} {item.name if item else ''} {item.family.name if item and item.family else ''}"
    mat = (item.material if item else "").upper()
    cat = item.material_ref.category if item and item.material_ref else ""
    out: list[str] = []
    if any(mat.startswith(m) for m in SHEET_MATERIALS) or re.search(r"鈑金|板金|折彎|罩|外殼", text):
        out.append("sheet_metal")
    if re.search(r"焊接|焊件|機架|框架|底座", text):
        out.append("welding")
    if cat == "鑄鐵" or mat.startswith(("FC", "FCD")) or "鑄" in text:
        out.append("casting")
    if re.search(r"射出|成型件|塑膠殼", text):
        out.append("molding")
    if re.search(r"軸|套|銷|輪|螺桿|襯套|心軸", text):
        out.append("turning")
    if not out or ("welding" in out and "machining" not in out) or "casting" in out:
        out.append("machining")
    return list(dict.fromkeys(out))


def _params(item: Item | None) -> dict:
    return dict(item.params or {}) if item else {}


def _rules_for(db: Session, processes: list[str], item: Item | None) -> list[DfmRule]:
    cat = item.material_ref.category if item and item.material_ref else ""
    rules = db.scalars(select(DfmRule).where(DfmRule.is_active.is_(True), DfmRule.process.in_(processes))
                       .order_by(DfmRule.sort, DfmRule.id)).all()
    order = {p: i for i, p in enumerate(PROCESSES)}
    rules = [r for r in rules if not r.material_category or r.material_category == cat]
    return sorted(rules, key=lambda r: (order[r.process], r.sort, r.id))


def _build(db: Session, rv: DfmReview, item: Item | None) -> None:
    """依製程重建項目：同代號的既有判定保留；自動判定重算（人工改過的判定不覆蓋）。"""
    old = {it.code: it for it in rv.items}
    params = _params(item)
    items = []
    for i, r in enumerate(_rules_for(db, rv.processes, item)):
        it = old.get(r.code) or DfmReviewItem(code=r.code)
        it.rule_id, it.sort, it.process, it.title, it.guidance, it.severity = r.id, i, r.process, r.title, r.guidance, r.severity
        prev_auto = it.auto_result
        it.auto_result, it.auto_text = evaluate(r.check, r.param, r.ref_param, r.value, params)
        if it.auto_result and (not it.result or it.result == prev_auto):
            it.result = it.auto_result
        items.append(it)
    rv.items = items


def _clean_processes(raw) -> list[str]:
    ps = [p for p in (raw or []) if p in PROCESSES]
    if not ps:
        fail(422, "請至少選一個製程")
    return list(dict.fromkeys(ps))


def _review(db: Session, doc: Document) -> DfmReview | None:
    return db.scalar(select(DfmReview).where(DfmReview.document_id == doc.id)
                     .options(selectinload(DfmReview.items), selectinload(DfmReview.created_by), selectinload(DfmReview.completed_by)))


def start(db: Session, user: User, doc: Document, processes: list[str] | None = None) -> DfmReview:
    _editor(user)
    if _review(db, doc):
        fail(409, "這份文件已經有 DFM 檢查")
    item = item_for(db, doc)
    rv = DfmReview(document_id=doc.id, document=doc, version_id=doc.latest_version.id if doc.latest_version else None, created_by_id=user.id,
                   processes=_clean_processes(processes if processes is not None else suggest(doc, item)), status="draft", items=[])
    db.add(rv)
    _build(db, rv, item)
    db.flush()
    audit.log(db, user, "dfm_review_start", "document", doc.id, processes=rv.processes, items=len(rv.items))
    return rv


def _draft(rv: DfmReview) -> None:
    if rv.status != "draft":
        fail(409, "DFM 檢查已完成，要修改請先重新開啟")


def set_processes(db: Session, user: User, rv: DfmReview, processes: list[str]) -> DfmReview:
    _editor(user)
    _draft(rv)
    rv.processes = _clean_processes(processes)
    _build(db, rv, item_for(db, rv.document))
    audit.log(db, user, "dfm_review_update", "document", rv.document_id, processes=rv.processes)
    return rv


def save_items(db: Session, user: User, rv: DfmReview, rows: list[dict], note: str | None = None) -> DfmReview:
    _editor(user)
    _draft(rv)
    by_id = {it.id: it for it in rv.items}
    for row in rows:
        it = by_id.get(row.get("id"))
        if it is None:
            fail(404, "找不到檢查項目")
        if "result" in row:
            res = row["result"] or ""
            if res and res not in RESULTS:
                fail(422, "判定不正確")
            it.result = res
        for k in ("note", "countermeasure"):
            if row.get(k) is not None:
                setattr(it, k, str(row[k]).strip())
        if row.get("resolved") is not None:
            it.resolved = bool(row["resolved"])
    if note is not None:
        rv.note = note
    audit.log(db, user, "dfm_review_update", "document", rv.document_id, items=len(rows))
    return rv


def recheck(db: Session, user: User, rv: DfmReview) -> DfmReview:
    """料號參數、規則或文件版本改了之後重新產生項目與自動判定，對到最新版本；已完成的回到填寫中。"""
    _editor(user)
    doc = rv.document
    _build(db, rv, item_for(db, doc))
    if doc.latest_version:
        rv.version_id = doc.latest_version.id
    if rv.status == "completed":
        rv.status, rv.completed_at, rv.completed_by_id = "draft", None, None
    audit.log(db, user, "dfm_review_recheck", "document", doc.id)
    return rv


def _problems(rv: DfmReview) -> list[str]:
    out = []
    for it in rv.items:
        if not it.result:
            out.append(f"{it.code} 尚未判定")
        elif it.result == "ng" and not it.countermeasure.strip():
            out.append(f"{it.code} 不符合，請填改善或說明")
        elif it.result == "ng" and it.severity == "must" and not it.resolved:
            out.append(f"{it.code} 是必須項目，改善後請勾「已解決」")
        elif it.result == "na" and not it.note.strip():
            out.append(f"{it.code} 不適用，請寫原因")
    return out


def complete(db: Session, user: User, rv: DfmReview) -> DfmReview:
    _editor(user)
    _draft(rv)
    if _stale(rv):
        fail(409, "文件已有新版本，請先「重新檢查」")
    probs = _problems(rv)
    if probs:
        fail(422, "；".join(probs[:5]) + (f" 等 {len(probs)} 項" if len(probs) > 5 else ""))
    rv.status, rv.completed_at, rv.completed_by_id = "completed", utcnow(), user.id
    audit.log(db, user, "dfm_review_complete", "document", rv.document_id, ng=sum(1 for it in rv.items if it.result == "ng"))
    return rv


def reopen(db: Session, user: User, rv: DfmReview) -> DfmReview:
    _editor(user)
    if rv.status != "completed":
        fail(409, "DFM 檢查還在填寫中")
    rv.status, rv.completed_at, rv.completed_by_id = "draft", None, None
    audit.log(db, user, "dfm_review_reopen", "document", rv.document_id)
    return rv


def delete_review(db: Session, user: User, rv: DfmReview) -> None:
    _editor(user)
    _draft(rv)
    audit.log(db, user, "dfm_review_delete", "document", rv.document_id)
    db.delete(rv)


def _stale(rv: DfmReview) -> bool:
    latest = rv.document.latest_version
    return bool(latest and rv.version_id != latest.id)


def _counts(rv: DfmReview) -> dict:
    items = rv.items
    return {
        "total": len(items),
        "done": sum(1 for it in items if it.result),
        "ok": sum(1 for it in items if it.result == "ok"),
        "ng": sum(1 for it in items if it.result == "ng"),
        "na": sum(1 for it in items if it.result == "na"),
        "must_open": sum(1 for it in items if it.result == "ng" and it.severity == "must" and not it.resolved),
        "auto": sum(1 for it in items if it.auto_result),
    }


def review_out(rv: DfmReview, detail: bool = True) -> dict:
    o = {
        "id": rv.id, "document": _doc(rv.document), "processes": rv.processes, "status": rv.status, "note": rv.note,
        "version_label": next((v.label for v in rv.document.versions if v.id == rv.version_id), "") if rv.version_id else "",
        "stale": _stale(rv), "counts": _counts(rv), "created_by": _user(rv.created_by), "completed_by": _user(rv.completed_by),
        "completed_at": rv.completed_at.isoformat() if rv.completed_at else None,
        "created_at": rv.created_at.isoformat() if rv.created_at else None,
    }
    if detail:
        o["items"] = [{"id": it.id, "rule_id": it.rule_id, "process": it.process, "code": it.code, "title": it.title,
                       "guidance": it.guidance, "severity": it.severity, "auto_result": it.auto_result, "auto_text": it.auto_text,
                       "result": it.result, "note": it.note, "countermeasure": it.countermeasure, "resolved": it.resolved}
                      for it in rv.items]
        o["problems"] = _problems(rv) if rv.status == "draft" else []
    return o


def doc_state(db: Session, doc: Document) -> dict:
    """文件頁：目前的 DFM 檢查、建議製程、料號參數，以及這份文件的 DFA 分析。"""
    item = item_for(db, doc)
    rv = _review(db, doc)
    has_bom = bool(doc.latest_version and doc.latest_version.bom_lines)
    return {
        "review": review_out(rv) if rv else None,
        "suggested": suggest(doc, item),
        "item": {"id": item.id, "number": item.number, "material": item.material, "params": item.params or {},
                 "family": item.family.name if item.family else ""} if item else None,
        "has_bom": has_bom,
        "dfa": [dfa_out(db, a, detail=False) for a in _analyses(db, doc.id)],
        "config": get_config(db),
    }


def search_reviews(db: Session, status: str | None = None, process: str | None = None, has_ng: bool = False) -> list[dict]:
    stmt = select(DfmReview).order_by(DfmReview.updated_at.desc()).options(
        selectinload(DfmReview.items), selectinload(DfmReview.document).selectinload(Document.versions),
        selectinload(DfmReview.created_by), selectinload(DfmReview.completed_by))
    if status in ("draft", "completed"):
        stmt = stmt.where(DfmReview.status == status)
    out = []
    for rv in db.scalars(stmt).all():
        if process and process not in (rv.processes or []):
            continue
        o = review_out(rv, detail=False)
        if has_ng and not o["counts"]["ng"]:
            continue
        if status == "stale" and not o["stale"]:
            continue
        out.append(o)
    return out


# ---------------------------------------------------------------- 送審


def precheck(db: Session, docs: list[Document]) -> dict:
    cfg = get_config(db)
    items = []
    if cfg["submit_check"] != "off" and docs:
        ids = [d.id for d in docs]
        for rv in db.scalars(select(DfmReview).where(DfmReview.document_id.in_(ids)).options(selectinload(DfmReview.items))):
            c = _counts(rv)
            reasons = []
            if _stale(rv):
                reasons.append("文件有新版本，需重新檢查")
            if rv.status != "completed":
                reasons.append(f"未完成（{c['done']}/{c['total']}）")
            if c["must_open"]:
                reasons.append(f"{c['must_open']} 項必須項目不符合未解決")
            if reasons:
                items.append({"document_id": rv.document_id, "full_number": rv.document.full_number, "title": rv.document.title,
                              "reasons": reasons, "must_open": c["must_open"]})
    return {"enabled": cfg["submit_check"] != "off", "mode": cfg["submit_check"], "items": items,
            "blocked": cfg["submit_check"] == "block" and bool(items)}


def submit_guard(db: Session, docs: list[Document]) -> None:
    p = precheck(db, docs)
    if p["blocked"]:
        x = p["items"][0]
        more = f" 等 {len(p['items'])} 份" if len(p["items"]) > 1 else ""
        fail(422, f"DFM 檢查未完成或有必須項目不符合：{x['full_number']}（{'、'.join(x['reasons'])}）{more}")


# ---------------------------------------------------------------- DFA


def _analyses(db: Session, doc_id: int) -> list[DfaAnalysis]:
    return list(db.scalars(select(DfaAnalysis).where(DfaAnalysis.document_id == doc_id).order_by(DfaAnalysis.id.desc())
                           .options(selectinload(DfaAnalysis.rows), selectinload(DfaAnalysis.created_by))).all())


def _assy_rate(db: Session) -> tuple[float | None, str]:
    w = db.scalar(select(WorkCenter).where(WorkCenter.kind == "assembly", WorkCenter.is_active.is_(True), WorkCenter.hourly_rate.is_not(None))
                  .order_by(WorkCenter.sort, WorkCenter.id))
    return (w.hourly_rate, w.name) if w else (None, "")


def row_calc(r: DfaRow) -> dict:
    h = HANDLING.get(r.handling, HANDLING["easy"])[1]
    i = INSERTION.get(r.insertion, INSERTION["align"])[1]
    needed = r.moves or r.diff_material or r.separate
    qty = max(r.quantity or 0, 0)
    n_needed = (qty if r.all_needed else min(qty, 1)) if needed else 0
    return {"seconds_each": h + i, "seconds": round((h + i) * qty, 2), "needed": needed, "needed_count": n_needed,
            "removable": round(qty - n_needed, 6)}


def compute(db: Session, a: DfaAnalysis) -> dict:
    parts = nmin = fasteners = secs = 0.0
    fastener_types: set[str] = set()
    candidates = []
    for r in a.rows:
        c = row_calc(r)
        parts += r.quantity
        nmin += c["needed_count"]
        secs += c["seconds"]
        if r.kind == "fastener":
            fasteners += r.quantity
            fastener_types.add(r.number)
        if c["removable"] > 0:
            candidates.append({"id": r.id, "path": r.path, "number": r.number, "name": r.name, "kind": r.kind, "quantity": r.quantity,
                               "removable": c["removable"], "seconds": round(c["seconds_each"] * c["removable"], 2), "idea": r.idea})
    nmin = max(nmin, 1) if parts else 0
    rate, wc = _assy_rate(db)
    candidates.sort(key=lambda x: -x["seconds"])
    return {
        "parts": round(parts, 6), "lines": len(a.rows), "theoretical_min": round(nmin, 6), "fasteners": round(fasteners, 6),
        "fastener_types": len(fastener_types), "seconds": round(secs, 2), "minutes": round(secs / 60, 2),
        "index": round(3 * nmin / secs, 4) if secs else None,
        "removable": round(parts - nmin, 6), "removable_seconds": round(sum(c["seconds"] for c in candidates), 2),
        "fastener_share": round(fasteners / parts, 4) if parts else 0,
        "assembly_cost": round(secs / 3600 * rate, 2) if rate is not None else None, "assembly_rate": rate, "assembly_center": wc,
        "candidates": candidates,
    }


def _guess_kind(n: dict, part: PurchasedPart | None) -> str:
    if n["kind"] == "document":
        return "assy" if n.get("has_bom") else "make"
    text = f"{n['name'] or ''} {part.part_class.name if part and part.part_class else ''} {n['number'] or ''}".upper()
    return "fastener" if any(w in text for w in FASTENER_WORDS) else "buy"


def create_dfa(db: Session, user: User, doc: Document, copy_from: DfaAnalysis | None = None) -> DfaAnalysis:
    """從目前 BOM 第一階帶入子件；copy_from 時依圖號沿用上一份的判定。"""
    from app.services import bom

    _editor(user)
    v = doc.latest_version
    if v is None or not v.bom_lines:
        fail(422, "這份文件沒有 BOM，無法做 DFA")
    tree = bom.expand(db, doc, v, levels=1)
    part_ids = [n["part"]["id"] for n in tree["lines"] if n.get("part")]
    parts = {p.id: p for p in db.scalars(select(PurchasedPart).where(PurchasedPart.id.in_(part_ids))
                                         .options(selectinload(PurchasedPart.part_class)))} if part_ids else {}
    prev = {r.number: r for r in copy_from.rows} if copy_from else {}
    a = DfaAnalysis(document_id=doc.id, document=doc, version_id=v.id, version_label=v.label, created_by_id=user.id, status="draft",
                    copied_from_id=copy_from.id if copy_from else None, rows=[])
    for i, n in enumerate(tree["lines"]):
        kind = _guess_kind(n, parts.get(n["part"]["id"]) if n.get("part") else None)
        r = DfaRow(sort=i, path=n["path"], number=(n["number"] or "")[:64], name=(n["name"] or "")[:255], quantity=n["quantity"], kind=kind,
                   handling="small" if kind == "fastener" else "easy", insertion="screw" if kind == "fastener" else "align")
        p = prev.get(r.number)
        if p:
            for k in ("kind", "moves", "diff_material", "separate", "all_needed", "handling", "insertion", "note", "idea"):
                setattr(r, k, getattr(p, k))
        a.rows.append(r)
    db.add(a)
    db.flush()
    a.totals = compute(db, a)
    audit.log(db, user, "dfa_create" if not copy_from else "dfa_copy", "document", doc.id, analysis=a.id, rows=len(a.rows))
    return a


def save_rows(db: Session, user: User, a: DfaAnalysis, rows: list[dict], note: str | None = None) -> DfaAnalysis:
    _editor(user)
    if a.status != "draft":
        fail(409, "DFA 分析已完成，要修改請先重新開啟")
    by_id = {r.id: r for r in a.rows}
    for row in rows:
        r = by_id.get(row.get("id"))
        if r is None:
            fail(404, "找不到 DFA 列")
        if row.get("kind") is not None:
            if row["kind"] not in KINDS:
                fail(422, "子件類型不正確")
            r.kind = row["kind"]
        if row.get("handling") is not None:
            if row["handling"] not in HANDLING:
                fail(422, "取放難度不正確")
            r.handling = row["handling"]
        if row.get("insertion") is not None:
            if row["insertion"] not in INSERTION:
                fail(422, "裝入方式不正確")
            r.insertion = row["insertion"]
        for k in ("moves", "diff_material", "separate", "all_needed"):
            if row.get(k) is not None:
                setattr(r, k, bool(row[k]))
        for k in ("note", "idea"):
            if row.get(k) is not None:
                setattr(r, k, str(row[k]).strip())
    if note is not None:
        a.note = note
    a.totals = compute(db, a)
    audit.log(db, user, "dfa_update", "document", a.document_id, analysis=a.id, rows=len(rows))
    return a


def complete_dfa(db: Session, user: User, a: DfaAnalysis) -> DfaAnalysis:
    _editor(user)
    if a.status != "draft":
        fail(409, "DFA 分析已完成")
    a.totals = compute(db, a)
    a.status, a.completed_at = "completed", utcnow()
    audit.log(db, user, "dfa_complete", "document", a.document_id, analysis=a.id, index=a.totals.get("index"))
    return a


def reopen_dfa(db: Session, user: User, a: DfaAnalysis) -> DfaAnalysis:
    _editor(user)
    if a.status != "completed":
        fail(409, "DFA 分析還在填寫中")
    a.status, a.completed_at = "draft", None
    audit.log(db, user, "dfa_reopen", "document", a.document_id, analysis=a.id)
    return a


def delete_dfa(db: Session, user: User, a: DfaAnalysis) -> None:
    _editor(user)
    if a.status != "draft":
        fail(409, "只能刪除填寫中的 DFA 分析")
    audit.log(db, user, "dfa_delete", "document", a.document_id, analysis=a.id)
    db.delete(a)


def dfa_out(db: Session, a: DfaAnalysis, detail: bool = True) -> dict:
    latest = a.document.latest_version
    o = {
        "id": a.id, "document": _doc(a.document), "version_label": a.version_label, "status": a.status, "note": a.note,
        "stale": bool(latest and latest.id != a.version_id), "totals": {k: v for k, v in (a.totals or {}).items() if k != "candidates"},
        "copied_from_id": a.copied_from_id, "created_by": _user(a.created_by),
        "completed_at": a.completed_at.isoformat() if a.completed_at else None, "created_at": a.created_at.isoformat() if a.created_at else None,
    }
    if detail:
        t = compute(db, a)
        o["totals"] = {k: v for k, v in t.items() if k != "candidates"}
        o["candidates"] = t["candidates"]
        o["rows"] = [{"id": r.id, "path": r.path, "number": r.number, "name": r.name, "quantity": r.quantity, "kind": r.kind,
                      "moves": r.moves, "diff_material": r.diff_material, "separate": r.separate, "all_needed": r.all_needed,
                      "handling": r.handling, "insertion": r.insertion, "note": r.note, "idea": r.idea, **row_calc(r)} for r in a.rows]
        prev = db.get(DfaAnalysis, a.copied_from_id) if a.copied_from_id else None
        o["previous"] = {"id": prev.id, "version_label": prev.version_label,
                         "totals": {k: v for k, v in (prev.totals or {}).items() if k != "candidates"}} if prev else None
    return o


def search_dfa(db: Session) -> list[dict]:
    rows = db.scalars(select(DfaAnalysis).order_by(DfaAnalysis.id.desc())
                      .options(selectinload(DfaAnalysis.created_by), selectinload(DfaAnalysis.document).selectinload(Document.versions))).all()
    return [dfa_out(db, a, detail=False) for a in rows]


# ---------------------------------------------------------------- 統計與匯出


def stats(db: Session) -> dict:
    reviews = db.scalars(select(DfmReview).options(selectinload(DfmReview.items), selectinload(DfmReview.document))).all()
    by_rule: dict[str, dict] = {}
    by_proc = {p: {"process": p, "label": PROCESSES[p], "judged": 0, "ng": 0, "reviews": 0} for p in PROCESSES}
    for rv in reviews:
        for p in rv.processes or []:
            if p in by_proc:
                by_proc[p]["reviews"] += 1
        for it in rv.items:
            g = by_rule.setdefault(it.code, {"code": it.code, "title": it.title, "process": it.process, "severity": it.severity,
                                             "judged": 0, "ng": 0, "na": 0, "auto_ng": 0})
            if it.result in ("ok", "ng"):
                g["judged"] += 1
                if it.process in by_proc:
                    by_proc[it.process]["judged"] += 1
            if it.result == "ng":
                g["ng"] += 1
                if it.process in by_proc:
                    by_proc[it.process]["ng"] += 1
            if it.result == "na":
                g["na"] += 1
            if it.auto_result == "ng":
                g["auto_ng"] += 1
    rules = sorted(by_rule.values(), key=lambda g: (-g["ng"], g["code"]))
    for g in rules:
        g["rate"] = round(g["ng"] / g["judged"], 4) if g["judged"] else 0
    procs = [g for g in by_proc.values() if g["reviews"]]
    for g in procs:
        g["rate"] = round(g["ng"] / g["judged"], 4) if g["judged"] else 0
    counts = defaultdict(int)
    for rv in reviews:
        counts["stale" if _stale(rv) else rv.status] += 1
    dfa = search_dfa(db)
    latest: dict[int, dict] = {}
    for a in dfa:
        latest.setdefault(a["document"]["id"], a)
    trend: dict[int, list] = defaultdict(list)
    for a in reversed(dfa):
        trend[a["document"]["id"]].append({"id": a["id"], "version_label": a["version_label"], "index": a["totals"].get("index"),
                                            "parts": a["totals"].get("parts")})
    return {
        "reviews": {"total": len(reviews), "draft": counts["draft"], "completed": counts["completed"], "stale": counts["stale"]},
        "rules": [g for g in rules if g["judged"]][:30], "processes": procs,
        "dfa": [{**a, "trend": trend[a["document"]["id"]]} for a in latest.values()],
    }


def _sheet(wb, title, header, rows, widths, first=False):
    from app.services.ecn_effectivity import _sheet as sheet

    return sheet(wb, title, header, rows, widths, first)


def _save(wb) -> bytes:
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_review(rv: DfmReview) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    _sheet(wb, "DFM 檢查", ["製程", "代號", "項目", "嚴重度", "自動判定", "判定", "說明", "改善或說明", "已解決"],
           [[PROCESSES.get(it.process, it.process), it.code, it.title, SEVERITY.get(it.severity, ""), it.auto_text,
             RESULTS.get(it.result, "未判定"), it.note, it.countermeasure, "是" if it.resolved else ""] for it in rv.items],
           [14, 8, 32, 7, 36, 8, 24, 30, 7], first=True)
    return _save(wb)


def export_dfa(db: Session, a: DfaAnalysis) -> bytes:
    from openpyxl import Workbook

    t = compute(db, a)
    wb = Workbook()
    _sheet(wb, "DFA", ["項次", "圖號／料號", "名稱", "類型", "數量", "相對運動", "不同材質", "必須可拆", "理論必要數", "取放", "裝入", "秒數",
                       "可刪減數", "改善構想", "備註"],
           [[r.path, r.number, r.name, KINDS.get(r.kind, r.kind), r.quantity, "是" if r.moves else "", "是" if r.diff_material else "",
             "是" if r.separate else "", c["needed_count"], HANDLING[r.handling][0], INSERTION[r.insertion][0], c["seconds"], c["removable"],
             r.idea, r.note] for r in a.rows for c in [row_calc(r)]],
           [8, 18, 22, 8, 6, 8, 8, 8, 10, 18, 16, 8, 9, 28, 20], first=True)
    ws = _sheet(wb, "指標", ["項目", "數值"], [], [24, 16])
    for label, key in (("零件數", "parts"), ("理論最少零件數", "theoretical_min"), ("可刪減零件數", "removable"), ("緊固件數", "fasteners"),
                       ("緊固件種類", "fastener_types"), ("估計組裝秒數", "seconds"), ("DFA 指標", "index"), ("換算組裝費", "assembly_cost")):
        ws.append([label, t[key]])
    return _save(wb)


def export_stats(db: Session) -> bytes:
    from openpyxl import Workbook

    s = stats(db)
    wb = Workbook()
    _sheet(wb, "規則不符合排行", ["代號", "項目", "製程", "嚴重度", "判定數", "不符合", "不符合率", "自動判定不符合", "不適用"],
           [[g["code"], g["title"], PROCESSES.get(g["process"], ""), SEVERITY.get(g["severity"], ""), g["judged"], g["ng"], g["rate"],
             g["auto_ng"], g["na"]] for g in s["rules"]], [8, 32, 14, 7, 8, 8, 9, 12, 7], first=True)
    _sheet(wb, "各製程", ["製程", "檢查份數", "判定數", "不符合", "不符合率"],
           [[g["label"], g["reviews"], g["judged"], g["ng"], g["rate"]] for g in s["processes"]], [16, 10, 10, 10, 10])
    _sheet(wb, "DFA", ["圖號", "名稱", "版次", "狀態", "零件數", "理論最少", "緊固件", "組裝秒數", "DFA 指標"],
           [[a["document"]["full_number"], a["document"]["title"], a["version_label"], a["status"], a["totals"].get("parts"),
             a["totals"].get("theoretical_min"), a["totals"].get("fasteners"), a["totals"].get("seconds"), a["totals"].get("index")]
            for a in s["dfa"]], [18, 22, 8, 8, 8, 9, 8, 10, 9])
    return _save(wb)


def export_rules(db: Session) -> bytes:
    from openpyxl import Workbook

    header = ["製程", "代號", "項目", "說明與建議值", "嚴重度", "判定方式", "參數", "參考參數", "門檻", "適用材質", "規範", "條文",
              "啟用", "使用次數"]
    wb = Workbook()
    _sheet(wb, "DFM 規則", header,
           [[PROCESSES.get(r["process"], r["process"]), r["code"], r["title"], r["guidance"], SEVERITY.get(r["severity"], ""),
             CHECKS.get(r["check"], ""),
             r["param"], r["ref_param"], r["value"], r["material_category"], r["standard_document"]["full_number"] if r["standard_document"] else "",
             r["clause"], "是" if r["is_active"] else "否", r["used"]] for r in list_rules(db)],
           [14, 8, 30, 40, 7, 16, 8, 9, 7, 10, 16, 8, 6, 8], first=True)
    return _save(wb)


def load_review(db: Session, rid: int) -> DfmReview:
    rv = db.scalar(select(DfmReview).where(DfmReview.id == rid).options(selectinload(DfmReview.items)))
    if rv is None:
        fail(404, "找不到 DFM 檢查")
    return rv


def load_dfa(db: Session, aid: int) -> DfaAnalysis:
    a = db.scalar(select(DfaAnalysis).where(DfaAnalysis.id == aid).options(selectinload(DfaAnalysis.rows)))
    if a is None:
        fail(404, "找不到 DFA 分析")
    return a


def meta() -> dict:
    return {
        "processes": PROCESSES, "severity": SEVERITY, "checks": CHECKS, "results": RESULTS, "kinds": KINDS, "submit_modes": SUBMIT_MODES,
        "handling": {k: {"label": v[0], "seconds": v[1]} for k, v in HANDLING.items()},
        "insertion": {k: {"label": v[0], "seconds": v[1]} for k, v in INSERTION.items()},
    }

"""P50：圖面標註標準化檢查。

從 2D 圖面的 PDF 文字層／OCR 抽出標註（粗糙度、配合、一般公差、± 公差、硬度、熱處理、螺紋、材質），
依管理員設定的規則檢查，送審時提示或擋下，並統計全公司實際用到的粗糙度與配合。
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import re
import unicodedata
from collections import Counter, defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    AnnotationCheck,
    DocState,
    DocType,
    Document,
    DocumentVersion,
    DrawingRule,
    Item,
    Material,
    SystemSetting,
    User,
    utcnow,
)
from app.services import audit
from app.services.versioning import VersioningError

log = logging.getLogger("pdm.drawing_std")

SETTINGS_KEY = "drawing_std"
MODES = ("off", "warn", "block")
KINDS = ("require", "forbid", "allowed", "if_then", "tolerance_min", "material_match")
KIND_LABEL = {
    "require": "必須出現",
    "forbid": "不能出現",
    "allowed": "允許清單",
    "if_then": "出現 A 須有 B",
    "tolerance_min": "公差下限",
    "material_match": "材質一致",
}
CATEGORIES = {"roughness": "表面粗糙度", "fit": "配合公差", "thread": "螺紋"}
LEVELS = ("error", "warning")
STATUS_LABEL = {
    "ok": "符合",
    "warning": "需留意",
    "error": "不符合",
    "no_text": "讀不到文字",
    "unsupported": "不支援",
    "failed": "檢查失敗",
}
COARSE_PITCH = {"3": 0.5, "4": 0.7, "5": 0.8, "6": 1.0, "8": 1.25, "10": 1.5, "12": 1.75, "14": 2.0, "16": 2.0, "20": 2.5, "24": 3.0, "30": 3.5}
HEAT_WORDS = ("高週波淬火", "高周波淬火", "高週波", "高周波", "真空淬火", "淬火", "回火", "調質", "滲碳", "渗碳", "氮化", "軟氮化", "正常化", "退火")


def fail(status: int, msg: str):
    raise VersioningError(status, msg)


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, SETTINGS_KEY)
    mode = (row.value or {}).get("mode") if row else None
    return {"mode": mode if mode in MODES else "warn"}


def save_config(db: Session, user: User, data: dict) -> dict:
    mode = data.get("mode")
    if mode not in MODES:
        fail(422, "標註檢查的設定要是 off、warn 或 block")
    row = db.get(SystemSetting, SETTINGS_KEY) or SystemSetting(key=SETTINGS_KEY)
    row.value = {"mode": mode}
    row.updated_by_id = user.id
    db.add(row)
    audit.log(db, user, "drawing_std_settings", "system", None, mode=mode)
    return {"mode": mode}


# ---------------------------------------------------------------- 標註抽取

_FIT_HOLE = r"(?:JS|CD|EF|FG|ZA|ZB|ZC|[ABCDEFGHJKMNPRSTUVXYZ])"
_FIT_SHAFT = r"(?:js|cd|ef|fg|za|zb|zc|[abcdefghjkmnprstuvxyz])"
_GRADE = r"(?:1[0-8]|[1-9])"
_NUM = r"\d+(?:\.\d+)?"
_DIA = r"[ØφΦ⌀∅]"

RE_ROUGH = re.compile(rf"(?<![A-Za-z])(Ra|Rz)\s*[:=]?\s*({_NUM})")
RE_FIT_PAIR = re.compile(rf"(?<![A-Za-z0-9])({_FIT_HOLE}{_GRADE})\s*/\s*({_FIT_SHAFT}{_GRADE})(?![A-Za-z0-9])")
# 直徑數字後面接公差等級：Ø20H7、20H7、20 h6、Ø20 H7（大寫且沒有 Ø 時不允許空白，避免把「4 M6」螺紋當配合）
RE_FIT_DIA = re.compile(
    rf"(?<![A-Za-z0-9.])(?:({_DIA})\s*)?({_NUM})(\s?)({_FIT_HOLE}{_GRADE}|{_FIT_SHAFT}{_GRADE})(?![A-Za-z0-9.])"
)
RE_ISO2768 = re.compile(r"ISO\s*2768\s*[-‐–]?\s*([fmcvFMCV](?:[HKLhkl])?)?")
RE_JIS0405 = re.compile(r"JIS\s*B\s*0405\s*[-‐–]?\s*(精級|中級|粗級|極粗級|[fmcv])?")
RE_UNSPEC = re.compile(r"未註(?:尺寸)?公差|一般公差")
RE_PM = re.compile(rf"±\s*({_NUM}|\.\d+)")
RE_ASYM = re.compile(r"\+\s*(\d*\.\d+)\s*(?:/\s*)?[-−]\s*(\d*\.\d+)")
RE_PLUS0 = re.compile(r"\+\s*(\d*\.\d+)\s+0(?![.\d])")
RE_HARD_A = re.compile(rf"(HRC|HRB|HV|HB|HS)\s*({_NUM})(?:\s*[~\-]\s*({_NUM}))?")
RE_HARD_B = re.compile(rf"(?<![\d.])({_NUM})\s*[~\-]\s*({_NUM})\s*(HRC|HRB|HV|HB|HS)")
RE_THREAD = re.compile(rf"(?<![A-Za-z0-9])M({_NUM})(?:\s*[×xX*]\s*({_NUM}))?(?![0-9.A-Za-z])")


def _norm(text: str) -> str:
    """全形轉半形（NFKC），保留換行。"""
    return unicodedata.normalize("NFKC", text or "").replace("～", "~").replace("−", "-")


def _fmt(x: float) -> str:
    return f"{x:g}"


def _snippet(text: str, start: int, end: int, width: int = 18) -> str:
    s = text[max(0, start - width) : min(len(text), end + width)]
    s = re.sub(r"\s+", " ", s).strip()
    return ("…" if start - width > 0 else "") + s + ("…" if end + width < len(text) else "")


def _hit(value, page: int, text: str, m: re.Match, **extra) -> dict:
    return {"value": value, "page": page, "snippet": _snippet(text, m.start(), m.end()), **extra}


def norm_roughness(v: str) -> str:
    m = re.match(rf"\s*(Ra|Rz)\s*({_NUM})\s*$", _norm(v), re.IGNORECASE)
    return f"{m.group(1)[0].upper()}{m.group(1)[1].lower()}{_fmt(float(m.group(2)))}" if m else v.strip()


def norm_thread(v: str) -> str:
    m = RE_THREAD.search(_norm(v).strip())
    if not m:
        return v.strip()
    d = _fmt(float(m.group(1)))
    if not m.group(2) or COARSE_PITCH.get(d) == float(m.group(2)):
        return f"M{d}"  # 粗牙（標準螺距）一律寫成 M8
    return f"M{d}×{_fmt(float(m.group(2)))}"


def material_codes(db: Session) -> set[str]:
    return {c.upper() for c in db.scalars(select(Material.code).where(Material.is_active.is_(True))).all() if c}


def extract(pages: list[tuple[int, str]], mats: set[str] | None = None) -> dict:
    """抽出各類標註，每筆附頁碼與摘錄。"""
    from app.services.reuse import _MATERIAL_RE

    mats = mats or set()
    out: dict[str, list] = {k: [] for k in ("roughness", "fit", "fit_pair", "general_tol", "tolerance", "hardness", "heat", "thread", "material")}
    for page, raw in pages:
        text = _norm(raw)
        for m in RE_ROUGH.finditer(text):
            out["roughness"].append(_hit(f"{m.group(1)}{_fmt(float(m.group(2)))}", page, text, m))
        pair_spans = []
        for m in RE_FIT_PAIR.finditer(text):
            pair_spans.append((m.start(), m.end()))
            out["fit_pair"].append(_hit(f"{m.group(1)}/{m.group(2)}", page, text, m))
            out["fit"].append(_hit(m.group(1), page, text, m))
            out["fit"].append(_hit(m.group(2), page, text, m))
        for m in RE_FIT_DIA.finditer(text):
            if any(a <= m.start(4) < b for a, b in pair_spans):
                continue
            grade = m.group(4)
            if m.group(3) and not m.group(1) and grade[0].isupper():
                continue
            out["fit"].append(_hit(grade, page, text, m, size=float(m.group(2))))
        for m in RE_ISO2768.finditer(text):
            cls = (m.group(1) or "")
            label = f"ISO 2768-{cls[0].lower()}{cls[1:].upper()}" if cls else "ISO 2768"
            out["general_tol"].append(_hit(label, page, text, m))
        for m in RE_JIS0405.finditer(text):
            out["general_tol"].append(_hit(f"JIS B 0405{(' ' + m.group(1)) if m.group(1) else ''}", page, text, m))
        for m in RE_UNSPEC.finditer(text):
            out["general_tol"].append(_hit(m.group(0), page, text, m))
        for m in RE_PM.finditer(text):
            v = float(m.group(1))
            out["tolerance"].append(_hit(v, page, text, m, label=f"±{_fmt(v)}"))
        asym_spans = []
        for m in RE_ASYM.finditer(text):
            up, lo = float(m.group(1)), float(m.group(2))
            asym_spans.append((m.start(), m.end()))
            out["tolerance"].append(_hit(round((up + lo) / 2, 6), page, text, m, label=f"+{_fmt(up)}/-{_fmt(lo)}"))
        for m in RE_PLUS0.finditer(text):
            if any(a <= m.start() < b for a, b in asym_spans):
                continue
            up = float(m.group(1))
            out["tolerance"].append(_hit(round(up / 2, 6), page, text, m, label=f"+{_fmt(up)}/0"))
        hard_spans = []
        for m in RE_HARD_A.finditer(text):
            hard_spans.append((m.start(), m.end()))
            rng = f"~{_fmt(float(m.group(3)))}" if m.group(3) else ""
            out["hardness"].append(_hit(f"{m.group(1)} {_fmt(float(m.group(2)))}{rng}", page, text, m))
        for m in RE_HARD_B.finditer(text):
            if any(a <= m.start() < b or a < m.end() <= b for a, b in hard_spans):
                continue
            out["hardness"].append(_hit(f"{m.group(3)} {_fmt(float(m.group(1)))}~{_fmt(float(m.group(2)))}", page, text, m))
        taken: list[tuple[int, int]] = []
        for w in HEAT_WORDS:
            for m in re.finditer(re.escape(w), text):
                if any(a <= m.start() < b for a, b in taken):
                    continue
                taken.append((m.start(), m.end()))
                out["heat"].append(_hit(w, page, text, m))
        for m in RE_THREAD.finditer(text):
            out["thread"].append(_hit(norm_thread(m.group(0)), page, text, m))
        found_mat: list[tuple[int, int]] = []
        up = text.upper()
        for code in sorted(mats, key=len, reverse=True):
            for m in re.finditer(rf"(?<![A-Z0-9]){re.escape(code)}(?![A-Z0-9])", up):
                if any(a <= m.start() < b for a, b in found_mat):
                    continue
                found_mat.append((m.start(), m.end()))
                out["material"].append(_hit(code, page, text, m))
        for m in _MATERIAL_RE.finditer(text):
            if any(a <= m.start() < b for a, b in found_mat):
                continue
            found_mat.append((m.start(), m.end()))
            out["material"].append(_hit(m.group(0).upper(), page, text, m))
    return out


def _general_tol(vals: list[str]) -> list[str]:
    """有寫出標準（ISO 2768／JIS B 0405）時，不再另列「未註公差」等泛稱。"""
    std = [v for v in vals if v.startswith(("ISO", "JIS"))]
    return std or vals


def summarize(hits: dict) -> dict:
    """抽取結果的摘要：每類不重複的值（保留出現順序）。"""

    def uniq(xs):
        return list(dict.fromkeys(xs))

    return {
        "roughness": uniq(h["value"] for h in hits["roughness"]),
        "fit": uniq(h["value"] for h in hits["fit"]),
        "fit_pair": uniq(h["value"] for h in hits["fit_pair"]),
        "general_tol": _general_tol(uniq(h["value"] for h in hits["general_tol"])),
        "tolerances": uniq(h["label"] for h in hits["tolerance"]),
        "hardness": uniq(h["value"] for h in hits["hardness"]),
        "heat": uniq(h["value"] for h in hits["heat"]),
        "thread": uniq(h["value"] for h in hits["thread"]),
        "materials": uniq(h["value"] for h in hits["material"]),
        "fit_sized": uniq(f"{_fmt(h['size'])}{h['value']}" for h in hits["fit"] if h.get("size")),
    }


def fit_deviations(ann: dict) -> list[dict]:
    """P56：圖面上帶尺寸的配合（Ø20H7）換算 ISO 286 上下偏差（μm）。"""
    from app.services import fits

    out = []
    for t in (ann or {}).get("fit_sized") or []:
        r = fits.try_parse_tol(t)
        if r:
            d = r["deviation"]
            out.append({"text": f"Ø{t}", "size": d["size"], "code": d["code"], "upper": d["upper"], "lower": d["lower"]})
    return out


# ---------------------------------------------------------------- 規則


def _regex(pattern: str) -> re.Pattern:
    return re.compile(_norm(pattern), re.IGNORECASE)


def _values(rule) -> list[str]:
    vals = [str(v).strip() for v in (rule.values or []) if str(v).strip()]
    if rule.category == "roughness":
        return [norm_roughness(v) for v in vals]
    if rule.category == "thread":
        return [norm_thread(v) for v in vals]
    return vals


def _standard(rule) -> dict | None:
    d = getattr(rule, "standard_document", None)
    if d is None:
        return None
    return {"id": d.id, "full_number": d.full_number, "title": d.title}


def _finding(rule, message: str, value: str = "", page: int | None = None, snippet: str = "", count: int = 1, level: str | None = None) -> dict:
    return {
        "rule_id": getattr(rule, "id", None),
        "code": rule.code,
        "rule": rule.name,
        "kind": rule.kind,
        "level": level or rule.level,
        "message": message,
        "value": value,
        "page": page,
        "snippet": snippet,
        "count": count,
        "clause": rule.clause or "",
        "standard": _standard(rule),
    }


def _first_match(pages: list[tuple[int, str]], rx: re.Pattern) -> tuple[int, str, re.Match] | None:
    for page, raw in pages:
        text = _norm(raw)
        m = rx.search(text)
        if m:
            return page, text, m
    return None


def item_material(db: Session, doc: Document | None) -> str:
    if doc is None or not doc.doc_number:
        return ""
    from app.services.reuse import detect_material

    it = db.scalar(select(Item).where(Item.number == doc.doc_number))
    if it is None:
        return ""
    if it.material_ref is not None:
        return it.material_ref.code.upper()
    return detect_material(it.material, material_codes(db)) if it.material else ""


def rule_applies(rule, doc: Document | None) -> bool:
    a = rule.applies_to or {}
    if doc is None:
        return True
    cats, projs = a.get("category_ids") or [], a.get("project_ids") or []
    if cats and doc.category_id not in cats:
        return False
    return not (projs and doc.project_id not in projs)


def apply_rule(rule, pages: list[tuple[int, str]], hits: dict, item_mat: str = "") -> list[dict]:
    """一條規則對一份圖面的 findings。"""
    msg = rule.message or rule.name
    if rule.kind == "require":
        if _first_match(pages, _regex(rule.pattern)) is None:
            return [_finding(rule, msg)]
        return []
    if rule.kind == "forbid":
        rx = _regex(rule.pattern)
        per: dict[str, list] = {}
        for page, raw in pages:
            text = _norm(raw)
            for m in rx.finditer(text):
                per.setdefault(m.group(0), []).append((page, _snippet(text, m.start(), m.end())))
        return [_finding(rule, f"{msg}（出現「{v}」）", v, xs[0][0], xs[0][1], len(xs)) for v, xs in per.items()]
    if rule.kind == "allowed":
        allowed = set(_values(rule))
        groups: dict[str, list] = {}
        for h in hits.get(rule.category, []):
            v = h["value"]
            if v not in allowed:
                groups.setdefault(v, []).append(h)
        label = CATEGORIES.get(rule.category, rule.category)
        return [_finding(rule, f"{msg}（{label} {v} 不在允許清單內）", v, xs[0]["page"], xs[0]["snippet"], len(xs)) for v, xs in groups.items()]
    if rule.kind == "if_then":
        a = _first_match(pages, _regex(rule.pattern))
        if a is None or _first_match(pages, _regex(rule.pattern_b)) is not None:
            return []
        page, text, m = a
        return [_finding(rule, f"{msg}（有「{m.group(0)}」）", m.group(0), page, _snippet(text, m.start(), m.end()))]
    if rule.kind == "tolerance_min":
        th = rule.threshold or 0
        groups = {}
        for h in hits.get("tolerance", []):
            if 0 < h["value"] < th:
                groups.setdefault(h["label"], []).append(h)
        return [_finding(rule, f"{msg}（{v}）", v, xs[0]["page"], xs[0]["snippet"], len(xs)) for v, xs in groups.items()]
    if rule.kind == "material_match":
        if not item_mat:
            return []
        found = hits.get("material", [])
        if not found:
            return [_finding(rule, f"圖面上找不到材質，料號材質是 {item_mat}", "", None, "", 1, level="warning")]
        if any(h["value"] == item_mat for h in found):
            return []
        h = found[0]
        others = "、".join(dict.fromkeys(x["value"] for x in found))
        return [_finding(rule, f"{msg}（圖面寫 {others}，料號是 {item_mat}）", h["value"], h["page"], h["snippet"])]
    return []


def active_rules(db: Session) -> list[DrawingRule]:
    return list(db.scalars(select(DrawingRule).where(DrawingRule.active.is_(True)).order_by(DrawingRule.seq, DrawingRule.id)).all())


def run_rules(rules, pages: list[tuple[int, str]], hits: dict, doc: Document | None, item_mat: str) -> list[dict]:
    findings = []
    for r in rules:
        if rule_applies(r, doc):
            findings += apply_rule(r, pages, hits, item_mat)
    order = {"error": 0, "warning": 1}
    return sorted(findings, key=lambda f: (order.get(f["level"], 2), f["page"] or 0))


def rules_hash(rules, item_mat: str) -> str:
    data = [
        [r.id, r.code, r.name, r.kind, r.category, r.pattern, r.pattern_b, r.values, r.threshold, r.level, r.message,
         r.standard_document_id, r.clause, r.applies_to]
        for r in rules
    ]
    return hashlib.sha1(json.dumps([data, item_mat], ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


# ---------------------------------------------------------------- 檢查


def applicable(doc: Document) -> bool:
    return doc.doc_type == DocType.drawing_2d


def _status(findings: list[dict]) -> str:
    levels = {f["level"] for f in findings}
    if "error" in levels:
        return "error"
    if "warning" in levels:
        return "warning"
    return "ok"


def _error_keys(findings: list[dict]) -> set:
    return {(f["code"], f["value"]) for f in findings if f["level"] == "error"}


def check_version(db: Session, v: DocumentVersion) -> AnnotationCheck:
    """檢查一個版本並存檔。錯誤項目沒有增加時保留放行。呼叫端負責 commit。"""
    from app.services.content import ensure_pages, lock_version

    doc = v.document
    if v.annotation_check is None:
        lock_version(db, v)
    rules = active_rules(db)
    mat = item_material(db, doc)
    c = v.annotation_check or AnnotationCheck(document_id=doc.id, version=v)
    old_keys = _error_keys(c.findings or []) if c.waived_at else None
    c.rules_hash = rules_hash(rules, mat)
    c.checked_at = utcnow()
    c.status = c.status or "failed"
    db.add(c)
    if not applicable(doc):
        c.status, c.findings, c.annotations = "unsupported", [], {}
        db.flush()
        return c
    try:
        st = ensure_pages(db, v)
        if st in ("unsupported", "failed"):
            c.status, c.findings, c.annotations = ("unsupported" if st == "unsupported" else "failed"), [], {}
            db.flush()
            return c
        pages = [(p.page, p.text) for p in v.pages]
        if not any((t or "").strip() for _, t in pages):
            c.status, c.findings, c.annotations = "no_text", [], {}
            db.flush()
            return c
        hits = extract(pages, material_codes(db))
        findings = run_rules(rules, pages, hits, doc, mat)
    except Exception:  # noqa: BLE001
        log.exception("標註檢查失敗：版本 #%s", v.id)
        c.status, c.findings, c.annotations = "failed", [], {}
        db.flush()
        return c
    c.findings = findings
    c.annotations = {**summarize(hits), "item_material": mat}
    c.status = _status(findings)
    if old_keys is None or not _error_keys(findings) <= old_keys or c.status != "error":
        c.waived_by_id, c.waived_at, c.waive_reason = None, None, ""
    db.flush()
    return c


def is_stale(db: Session, c: AnnotationCheck, rules=None) -> bool:
    rules = active_rules(db) if rules is None else rules
    return c.rules_hash != rules_hash(rules, item_material(db, c.version.document))


def ensure_current(db: Session, doc: Document) -> AnnotationCheck | None:
    v = doc.latest_version
    if not v or not applicable(doc):
        return None
    c = v.annotation_check
    if c is None or is_stale(db, c):
        c = check_version(db, v)
    return c


def check_out(c: AnnotationCheck) -> dict:
    return {
        "id": c.id,
        "status": c.status,
        "status_label": STATUS_LABEL.get(c.status, c.status),
        "findings": c.findings or [],
        "annotations": c.annotations or {},
        "fit_deviations": fit_deviations(c.annotations or {}),
        "errors": sum(1 for f in c.findings or [] if f["level"] == "error"),
        "warnings": sum(1 for f in c.findings or [] if f["level"] == "warning"),
        "checked_at": c.checked_at.isoformat(),
        "waived": bool(c.waived_at),
        "waived_by": c.waived_by.display_name if c.waived_by else None,
        "waived_at": c.waived_at.isoformat() if c.waived_at else None,
        "waive_reason": c.waive_reason,
    }


def out(db: Session, doc: Document) -> dict:
    """文件頁「標註檢查」分頁：規則改過就重算。"""
    v = doc.latest_version
    base = {
        "applicable": applicable(doc),
        "mode": get_config(db)["mode"],
        "version_id": v.id if v else None,
        "version_label": v.label if v else "",
    }
    c = ensure_current(db, doc) if applicable(doc) else None
    return {**base, "check": check_out(c) if c else None}


def waive(db: Session, user: User, doc: Document, reason: str) -> AnnotationCheck:
    if user.role.value not in ("admin", "engineer"):
        fail(403, "只有工程師或管理員可以放行標註檢查")
    reason = (reason or "").strip()
    if not reason:
        fail(422, "請填寫放行的原因")
    c = ensure_current(db, doc)
    if c is None or c.status != "error":
        fail(409, "這份圖面目前沒有需要放行的標註錯誤")
    c.waived_by_id, c.waived_at, c.waive_reason = user.id, utcnow(), reason
    db.flush()
    audit.log(db, user, "annotation_waive", "document", doc.id, version=c.version.label, reason=reason,
              errors=[f["message"] for f in c.findings if f["level"] == "error"][:5])
    return c


def precheck(db: Session, docs: list[Document]) -> dict:
    mode = get_config(db)["mode"]
    items = []
    if mode != "off":
        for d in docs:
            c = ensure_current(db, d)
            if c is None or c.status != "error" or c.waived_at:
                continue
            items.append({
                "document_id": d.id,
                "full_number": d.full_number,
                "title": d.title,
                "messages": [f["message"] + (f"（第 {f['page']} 頁）" if f["page"] else "") for f in c.findings if f["level"] == "error"],
            })
    return {"enabled": mode != "off", "mode": mode, "blocked": mode == "block" and bool(items), "items": items}


def submit_guard(db: Session, docs: list[Document]) -> None:
    p = precheck(db, docs)
    if p["blocked"]:
        lines = [f"{x['full_number']}：{'；'.join(x['messages'][:3])}" for x in p["items"]]
        fail(409, "以下圖面的標註不符合公司製圖規範，不能送審：\n" + "\n".join(lines) + "\n請修正圖面後簽入，或在文件頁「標註檢查」寫原因放行")


# ---------------------------------------------------------------- 排程


def after_upload(db: Session, v: DocumentVersion) -> None:
    if get_config(db)["mode"] == "off" or not applicable(v.document):
        return
    from app.tasks import schedule_annotation

    schedule_annotation(v.id)


def run_check(version_id: int) -> str:
    from app.db import SessionLocal

    with SessionLocal() as db:
        v = db.get(DocumentVersion, version_id)
        if v is None:
            return "missing"
        try:
            c = check_version(db, v)
            db.commit()
            return c.status
        except Exception:  # noqa: BLE001
            db.rollback()
            log.exception("標註檢查失敗：版本 #%s", version_id)
            return "failed"


def _latest_2d(db: Session, project_id: int | None = None, category_id: int | None = None) -> list[DocumentVersion]:
    from app.services.content import latest_version_ids

    latest = latest_version_ids()
    q = (
        select(DocumentVersion)
        .join(latest, DocumentVersion.id == latest.c.vid)
        .join(Document, Document.id == DocumentVersion.document_id)
        .where(Document.doc_type == DocType.drawing_2d, Document.state != DocState.obsolete)
    )
    if project_id:
        q = q.where(Document.project_id == project_id)
    if category_id:
        q = q.where(Document.category_id == category_id)
    return list(db.scalars(q.order_by(Document.doc_number)).all())


def recheck_all(db: Session) -> int:
    """重新檢查所有 2D 圖面最新版：跳過結果仍有效的。"""
    from app.tasks import schedule_annotation

    rules = active_rules(db)
    todo = [v.id for v in _latest_2d(db) if v.annotation_check is None or is_stale(db, v.annotation_check, rules)]
    db.commit()
    for vid in todo:
        schedule_annotation(vid)
    return len(todo)


# ---------------------------------------------------------------- 規則管理


RULE_FIELDS = ("code", "name", "kind", "category", "pattern", "pattern_b", "values", "threshold", "level", "message",
               "standard_document_id", "clause", "applies_to", "seq", "active")


def rule_out(r: DrawingRule) -> dict:
    return {
        **{k: getattr(r, k) for k in RULE_FIELDS},
        "id": r.id,
        "values": r.values or [],
        "applies_to": r.applies_to or {},
        "kind_label": KIND_LABEL.get(r.kind, r.kind),
        "category_label": CATEGORIES.get(r.category, ""),
        "standard": _standard(r),
        "updated_at": r.updated_at.isoformat() if r.updated_at else None,
    }


def _validate(db: Session, data: dict, rule_id: int | None = None) -> dict:
    d = dict(data)
    d["code"] = re.sub(r"\s+", "_", (d.get("code") or "").strip().upper())
    d["name"] = (d.get("name") or "").strip()
    if not d["code"] or not d["name"]:
        fail(422, "請填寫規則代碼與名稱")
    dup = db.scalar(select(DrawingRule).where(DrawingRule.code == d["code"]))
    if dup is not None and dup.id != rule_id:
        fail(409, f"規則代碼 {d['code']} 已存在")
    if d.get("kind") not in KINDS:
        fail(422, "規則種類不正確")
    if d.get("level", "warning") not in LEVELS:
        fail(422, "等級要是 error 或 warning")
    for f in ("pattern", "pattern_b"):
        d[f] = (d.get(f) or "").strip()
        if d[f]:
            try:
                re.compile(d[f])
            except re.error as e:
                fail(422, f"正規表示式寫法有誤：{d[f]}（{e}）")
    k = d["kind"]
    if k in ("require", "forbid") and not d["pattern"]:
        fail(422, "請填寫要比對的文字或正規表示式")
    if k == "if_then" and not (d["pattern"] and d["pattern_b"]):
        fail(422, "「出現 A 須有 B」要填 A 與 B 兩個比對條件")
    if k == "allowed":
        if d.get("category") not in CATEGORIES:
            fail(422, "允許清單要選標註類別：表面粗糙度、配合公差或螺紋")
        d["values"] = [str(v).strip() for v in d.get("values") or [] if str(v).strip()]
        if not d["values"]:
            fail(422, "請填寫允許的值")
    else:
        d["category"] = ""
        d["values"] = [str(v).strip() for v in d.get("values") or [] if str(v).strip()]
    if k == "tolerance_min" and not (d.get("threshold") and d["threshold"] > 0):
        fail(422, "請填寫公差下限（mm，大於 0）")
    sid = d.get("standard_document_id")
    if sid and not db.get(Document, sid):
        fail(404, "找不到依據的規範文件")
    a = d.get("applies_to") or {}
    d["applies_to"] = {k2: [int(x) for x in a.get(k2) or []] for k2 in ("category_ids", "project_ids") if a.get(k2)}
    return d


def list_rules(db: Session) -> list[dict]:
    return [rule_out(r) for r in db.scalars(select(DrawingRule).order_by(DrawingRule.seq, DrawingRule.id)).all()]


def create_rule(db: Session, user: User, data: dict) -> DrawingRule:
    d = _validate(db, data)
    if d.get("seq") is None:
        d["seq"] = (max([r.seq for r in db.scalars(select(DrawingRule)).all()] or [0])) + 10
    r = DrawingRule(**{k: d.get(k) for k in RULE_FIELDS if k in d})
    db.add(r)
    db.flush()
    audit.log(db, user, "drawing_rule_create", "drawing_rule", r.id, code=r.code, name=r.name, kind=r.kind)
    return r


def update_rule(db: Session, user: User, rule_id: int, data: dict) -> DrawingRule:
    r = db.get(DrawingRule, rule_id) or fail(404, "找不到規則")
    merged = {**rule_out(r), **data}
    d = _validate(db, merged, rule_id)
    changed = {}
    for k in RULE_FIELDS:
        if k in d and getattr(r, k) != d[k]:
            changed[k] = d[k]
            setattr(r, k, d[k])
    db.flush()
    if changed:
        audit.log(db, user, "drawing_rule_update", "drawing_rule", r.id, code=r.code, fields=sorted(changed))
    return r


def delete_rule(db: Session, user: User, rule_id: int) -> None:
    r = db.get(DrawingRule, rule_id) or fail(404, "找不到規則")
    audit.log(db, user, "drawing_rule_delete", "drawing_rule", r.id, code=r.code, name=r.name)
    db.delete(r)
    db.flush()


class _TmpRule:
    """試跑尚未存檔的規則。"""

    def __init__(self, d: dict):
        for k in RULE_FIELDS:
            setattr(self, k, d.get(k))
        self.id = None
        self.standard_document = None


def trial_run(db: Session, rule: dict | None = None, rule_id: int | None = None, text: str = "", document_id: int | None = None) -> dict:
    doc = None
    if document_id:
        from app.services.content import ensure_pages

        doc = db.get(Document, document_id) or fail(404, "找不到文件")
        v = doc.latest_version or fail(409, "這份文件沒有版本")
        st = ensure_pages(db, v)
        if st in ("unsupported", "failed"):
            fail(409, "這份文件讀不到文字")
        pages = [(p.page, p.text) for p in v.pages]
    else:
        if not (text or "").strip():
            fail(422, "請貼上要測試的文字，或選一份圖面")
        pages = [(1, text)]
    if rule is not None:
        rules = [_TmpRule(_validate(db, {**rule, "code": rule.get("code") or "TEST", "name": rule.get("name") or "試跑"}, -1))]
    elif rule_id:
        rules = [db.get(DrawingRule, rule_id) or fail(404, "找不到規則")]
    else:
        rules = active_rules(db)
    hits = extract(pages, material_codes(db))
    mat = item_material(db, doc)
    findings = run_rules(rules, pages, hits, doc, mat)
    return {
        "annotations": {**summarize(hits), "item_material": mat},
        "hits": {k: v[:50] for k, v in hits.items()},
        "findings": findings,
        "status": _status(findings),
        "document": {"id": doc.id, "full_number": doc.full_number, "title": doc.title} if doc else None,
    }


# ---------------------------------------------------------------- 統計與待處理


def _doc_ref(d: Document) -> dict:
    return {"id": d.id, "full_number": d.full_number, "title": d.title}


def pending(db: Session) -> list[dict]:
    rows = []
    for v in _latest_2d(db):
        c = v.annotation_check
        if c is None or c.status != "error" or c.waived_at:
            continue
        d = v.document
        rows.append({
            **_doc_ref(d),
            "version_label": v.label,
            "state": d.state.value,
            "designer": d.created_by.display_name,
            "project": d.project.name if d.project else "",
            "errors": [f["message"] for f in c.findings if f["level"] == "error"],
            "checked_at": c.checked_at.isoformat(),
        })
    return rows


def _allowed_sets(db: Session) -> dict:
    out: dict[str, set] = {}
    for r in active_rules(db):
        if r.kind == "allowed":
            out.setdefault(r.category, set()).update(_values(r))
    return out


def stats(db: Session, project_id: int | None = None, category_id: int | None = None) -> dict:
    versions = _latest_2d(db, project_id, category_id)
    allowed = _allowed_sets(db)
    rules = {r.code: r for r in db.scalars(select(DrawingRule)).all()}
    use: dict[str, dict[str, list]] = {"roughness": defaultdict(list), "fit": defaultdict(list)}
    rule_count: Counter = Counter()
    rule_waived: Counter = Counter()
    by_designer: dict[str, Counter] = defaultdict(Counter)
    by_project: dict[str, Counter] = defaultdict(Counter)
    gen_values: Counter = Counter()
    checked = with_gen = 0
    for v in versions:
        c = v.annotation_check
        if c is None or c.status in ("unsupported", "failed", "no_text"):
            continue
        d = v.document
        checked += 1
        ann = c.annotations or {}
        for cat in use:
            for val in ann.get(cat) or []:
                use[cat][val].append(d)
        if ann.get("general_tol"):
            with_gen += 1
            for g in dict.fromkeys(ann["general_tol"]):
                gen_values[g] += 1
        codes = {f["code"] for f in c.findings or []}
        for code in codes:
            rule_count[code] += 1
            if c.waived_at:
                rule_waived[code] += 1
        for key, bucket in ((d.created_by.display_name, by_designer), (d.project.name if d.project else "（未指定專案）", by_project)):
            b = bucket[key]
            b["drawings"] += 1
            b["errors"] += 1 if c.status == "error" else 0
            b["warnings"] += 1 if c.status == "warning" else 0
            b["waived"] += 1 if c.waived_at else 0

    def usage(cat: str) -> list[dict]:
        al = allowed.get(cat)
        rows = [
            {"value": val, "count": len({x.id for x in docs}), "allowed": (val in al) if al is not None else None,
             "documents": [_doc_ref(x) for x in list({x.id: x for x in docs}.values())[:20]]}
            for val, docs in use[cat].items()
        ]
        return sorted(rows, key=lambda r: (-r["count"], r["value"]))

    def groups(bucket: dict) -> list[dict]:
        return sorted(({"name": k, **{f: b[f] for f in ("drawings", "errors", "warnings", "waived")}} for k, b in bucket.items()),
                      key=lambda r: (-r["errors"], -r["warnings"], r["name"]))

    return {
        "drawings": len(versions),
        "checked": checked,
        "roughness": usage("roughness"),
        "fit": usage("fit"),
        "rules": [
            {"code": code, "name": rules[code].name if code in rules else code, "level": rules[code].level if code in rules else "",
             "count": n, "waived": rule_waived[code]}
            for code, n in rule_count.most_common()
        ],
        "by_designer": groups(by_designer),
        "by_project": groups(by_project),
        "general_tol": {"with": with_gen, "without": checked - with_gen,
                        "values": [{"value": k, "count": n} for k, n in gen_values.most_common()]},
    }


def export_stats(db: Session, project_id: int | None = None, category_id: int | None = None) -> bytes:
    from openpyxl import Workbook

    from app.services.ecn_effectivity import _sheet

    s = stats(db, project_id, category_id)
    wb = Workbook()

    def yn(x):
        return "" if x is None else ("是" if x else "否")

    _sheet(wb, "表面粗糙度", ["數值", "圖面張數", "在允許清單", "圖面"],
           [[r["value"], r["count"], yn(r["allowed"]), "、".join(d["full_number"] for d in r["documents"])] for r in s["roughness"]],
           [12, 10, 12, 60], first=True)
    _sheet(wb, "配合公差", ["等級", "圖面張數", "在允許清單", "圖面"],
           [[r["value"], r["count"], yn(r["allowed"]), "、".join(d["full_number"] for d in r["documents"])] for r in s["fit"]],
           [12, 10, 12, 60])
    _sheet(wb, "規則違反", ["代碼", "規則", "等級", "圖面張數", "已放行"],
           [[r["code"], r["name"], r["level"], r["count"], r["waived"]] for r in s["rules"]], [14, 30, 10, 10, 10])
    _sheet(wb, "依設計者", ["設計者", "圖面", "錯誤", "提示", "已放行"],
           [[r["name"], r["drawings"], r["errors"], r["warnings"], r["waived"]] for r in s["by_designer"]], [20, 10, 10, 10, 10])
    _sheet(wb, "依專案", ["專案", "圖面", "錯誤", "提示", "已放行"],
           [[r["name"], r["drawings"], r["errors"], r["warnings"], r["waived"]] for r in s["by_project"]], [30, 10, 10, 10, 10])
    _sheet(wb, "一般公差", ["註記", "圖面張數"],
           [[r["value"], r["count"]] for r in s["general_tol"]["values"]] + [["（未註明）", s["general_tol"]["without"]]], [24, 10])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

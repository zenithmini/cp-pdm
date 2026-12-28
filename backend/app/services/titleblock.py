"""P23：圖面標題欄自動檢查。

上傳或簽入 2D 圖面後，從 PDF 文字層（或 OCR 結果）比對系統的圖號、版次與品名；
文字比對無法判斷時（讀不到文字、找不到圖號或版次），AI 開啟的話再請 AI 讀標題欄。
結果存在 titleblock_checks，每個版本一筆。管理員可以設定不一致時不能送審，並對已確認的個案按「忽略」。
"""

import logging
import re
from pathlib import PurePath

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    DocState,
    DocType,
    Document,
    DocumentVersion,
    NumberRule,
    Role,
    SystemSetting,
    TitleblockCheck,
    User,
    number_with_revision,
    utcnow,
)
from app.services import audit
from app.services.notify import notify
from app.services.versioning import VersioningError

log = logging.getLogger("pdm.titleblock")

SETTINGS_KEY = "titleblock"
DEFAULTS = {"enabled": True, "block_submit": False, "use_ai": True, "check_title": True}
STATUS_LABEL = {
    "ok": "一致",
    "mismatch": "不一致",
    "warning": "需留意",
    "no_text": "讀不到文字",
    "unsupported": "不支援",
    "failed": "檢查失敗",
}
AI_TRIGGER = {"no_text", "number_missing", "revision_missing"}
SEP = r"[\s\-_.]?"
REV_LABEL = re.compile(r"(?:REV(?:ISION)?|版\s*次|版\s*本)\s*(?:NO\.?)?\s*[:：.]?\s*([0-9A-Z]{1,3})(?![0-9A-Z])")
TOKEN = re.compile(r"(?<![0-9A-Z])[0-9A-Z][0-9A-Z\-_.]{4,30}[0-9A-Z](?![0-9A-Z])")


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, SETTINGS_KEY)
    v = dict(row.value) if row else {}
    return {k: bool(v.get(k, d)) for k, d in DEFAULTS.items()}


def save_config(db: Session, user: User, data: dict) -> dict:
    cfg = get_config(db)
    for k in DEFAULTS:
        if k in data and data[k] is not None:
            cfg[k] = bool(data[k])
    row = db.get(SystemSetting, SETTINGS_KEY) or SystemSetting(key=SETTINGS_KEY)
    row.value = cfg
    row.updated_by_id = user.id
    db.add(row)
    audit.log(db, user, "titleblock_settings", "system", None, **cfg)
    return cfg


def ai_ready(db: Session) -> bool:
    """AI 供應者能直接回應（不是關閉或手動複製模式）。"""
    from app.services.ai import settings as ai_settings

    cfg = ai_settings.get(db)
    name = ai_settings.provider_for(cfg, "summary")
    return name not in ("off", "manual") and ai_settings.availability(name)[0]


# ---------------------------------------------------------------- 比對


def applicable(doc: Document) -> bool:
    return doc.doc_type == DocType.drawing_2d and bool(doc.doc_number)


def _f(code: str, level: str, field: str, message: str, expected: str = "", found: str = "", page: int | None = None, basis: str = "文字比對") -> dict:
    return {"code": code, "level": level, "field": field, "expected": expected, "found": found, "page": page or None, "message": message, "basis": basis}


def _loose(s: str) -> str:
    """把編號轉成允許字元間有空白或分隔符號的正規表示式。"""
    return SEP.join(re.escape(c) for c in s)


def _compact(s: str) -> str:
    return re.sub(r"[\s\-_.]", "", s.upper())


def _where(page: int | None) -> str:
    return f"（第 {page} 頁）" if page else ""


def _other_numbers(db: Session, doc: Document, pages: list[tuple[int, str]]) -> list[dict]:
    """文字中出現的其他圖號：系統中其他文件的編號，或符合編碼規則的號碼。"""
    from app.services import numbering

    tokens: dict[str, int] = {}
    for page, text in pages:
        for t in TOKEN.findall(text.upper()):
            c = _compact(t)
            if any(ch.isdigit() for ch in c) and any(ch.isalpha() for ch in c):
                tokens.setdefault(c, page)
    if not tokens:
        return []
    cands: dict[str, tuple[str, int]] = {}
    for t, page in tokens.items():
        for k in range(0, 4):
            if len(t) - k >= 5:
                cands.setdefault(t[: len(t) - k] if k else t, (t, page))
    out, seen = [], set()
    others = db.scalars(
        select(Document).where(Document.doc_number.in_(list(cands)), Document.id != doc.id, Document.doc_number != doc.doc_number)
    ).all()
    for o in sorted(others, key=lambda d: -len(d.doc_number)):
        token, page = cands[o.doc_number]
        if token in seen:
            continue
        seen.add(token)
        out.append({"number": token, "page": page, "document": o})
    if out:
        return out
    rules = db.scalars(select(NumberRule).where(NumberRule.is_active.is_(True)).order_by(NumberRule.sort, NumberRule.id)).all()
    for r in rules:
        p = numbering._pattern(db, r)
        for t, page in tokens.items():
            if t not in seen and p.match(t):
                seen.add(t)
                out.append({"number": t, "page": page, "document": None})
    return out


def text_findings(db: Session, doc: Document, v: DocumentVersion, pages: list[tuple[int, str]], check_title: bool) -> list[dict]:
    full = number_with_revision(doc, v.revision).upper()
    base = (doc.doc_number or "").upper()
    rev = v.revision.upper() if doc.revision_in_number else ""
    out: list[dict] = []
    if not any(t.strip() for _, t in pages):
        return [_f("no_text", "info", "doc_number", "圖面沒有可讀取的文字（可能是掃描檔或文字轉成線條），無法比對")]

    revpat = r"\d{%d}" % len(rev) if rev.isdigit() else r"[0-9A-Z]{%d}" % len(rev)
    pat = re.compile(r"(?<![0-9A-Z])" + _loose(base) + (r"(?:[\-_.]?(" + revpat + r"))?" if rev else "") + r"(?![0-9A-Z])")
    full_page = other_rev = base_page = None
    for page, text in pages:
        for m in pat.finditer(text.upper()):
            got = m.group(1) if rev else None
            if not rev or got == rev:
                full_page = full_page or page or 0
            elif got:
                other_rev = other_rev or (got, page)
            else:
                base_page = base_page if base_page is not None else page
    if full_page is not None:
        pass
    elif other_rev:
        got, page = other_rev
        out.append(
            _f("revision_mismatch", "error", "revision", f"圖面上是 {base}{got}（{got} 版），系統是 {rev} 版{_where(page)}", rev, got, page)
        )
    elif base_page is not None:
        found = None
        for page, text in pages:
            m = REV_LABEL.search(text.upper())
            if m:
                found = (m.group(1), page)
                break
        if found and found[0] != rev:
            out.append(_f("revision_mismatch", "error", "revision", f"標題欄的版次是 {found[0]}，系統是 {rev} 版{_where(found[1])}", rev, found[0], found[1]))
        elif not found:
            out.append(_f("revision_missing", "info", "revision", f"找到圖號 {base}，但找不到版次{_where(base_page)}", rev, "", base_page))
    else:
        others = _other_numbers(db, doc, pages)
        if others:
            o = others[0]
            od = o["document"]
            what = f"另一份文件：{od.full_number} {od.title}" if od else "系統中沒有這份文件"
            out.append(
                _f("number_mismatch", "error", "doc_number", f"圖面上的圖號是 {o['number']}（{what}），系統圖號是 {full}{_where(o['page'])}", full, o["number"], o["page"])
            )
        else:
            out.append(_f("number_missing", "warning", "doc_number", f"圖面上找不到圖號 {full}", full))

    if check_title and doc.title.strip():
        t = re.sub(r"\s", "", doc.title.upper())
        if not any(t in re.sub(r"\s", "", text.upper()) for _, text in pages):
            out.append(_f("title_missing", "warning", "title", f"圖面上找不到品名「{doc.title}」", doc.title))
    return out


def _ai_findings(db: Session, doc: Document, v: DocumentVersion, findings: list[dict]) -> tuple[list[dict], dict | None]:
    """請 AI 讀標題欄，補文字比對判斷不了的部分。回傳（新的 findings, AI 讀到的欄位）。"""
    from app.services.ai import policy
    from app.services.ai.extract import DRAWING_FIELDS, SUPPORTED, SYSTEM_DRAWING, _file_part, _same, schema_for
    from app.services.ai.providers import AiError, ManualPrompt
    from app.services.ai.run import run

    if PurePath(v.filename).suffix.lower() not in SUPPORTED:
        return findings, None
    full = number_with_revision(doc, v.revision)
    # 不提供系統圖號，避免 AI 直接照抄
    parts = [_file_part(v), {"kind": "text", "text": "請讀出這張圖面標題欄的欄位，並以 JSON 回覆。"}]
    try:
        result = run(db, None, "summary", SYSTEM_DRAWING, parts, schema=schema_for(DRAWING_FIELDS), max_tokens=2000,
                     data=[policy.doc_class(doc)])
    except (AiError, ManualPrompt) as e:
        msg = e.message if isinstance(e, AiError) else "手動模式不能自動補讀"
        return findings + [_f("ai_failed", "info", "", f"AI 補讀標題欄失敗：{msg}", basis="AI")], None
    data = result.data or {}
    num = str(data.get("doc_number") or "").strip()
    rev = str(data.get("revision") or "").strip()
    keep = [f for f in findings if f["code"] not in AI_TRIGGER]
    basis = "AI 讀取標題欄"
    if num:
        if _same(num, full):
            pass
        elif _same(num, doc.doc_number or ""):
            if rev and doc.revision_in_number and not _same(rev, v.revision):
                keep.append(_f("revision_mismatch", "error", "revision", f"標題欄的版次是 {rev}，系統是 {v.revision} 版", v.revision, rev, basis=basis))
            elif not rev and doc.revision_in_number:
                keep.append(_f("revision_missing", "info", "revision", "AI 讀不到標題欄的版次", v.revision, basis=basis))
        elif doc.revision_in_number and _compact(num).startswith(_compact(doc.doc_number)) and len(_compact(num)) == len(_compact(full)):
            got = _compact(num)[len(_compact(doc.doc_number)) :]
            keep.append(_f("revision_mismatch", "error", "revision", f"標題欄是 {num}（{got} 版），系統是 {v.revision} 版", v.revision, got, basis=basis))
        else:
            keep.append(_f("number_mismatch", "error", "doc_number", f"標題欄的圖號是 {num}，系統圖號是 {full}", full, num, basis=basis))
    else:
        keep.append(_f("number_missing", "warning", "doc_number", f"圖面上找不到圖號 {full}，AI 也讀不到標題欄的圖號", full, basis=basis))
    return keep, data


def _status(findings: list[dict]) -> str:
    levels = {f["level"] for f in findings}
    if "error" in levels:
        return "mismatch"
    if "warning" in levels:
        return "warning"
    if any(f["code"] == "no_text" for f in findings):
        return "no_text"
    return "ok"


def check_version(db: Session, v: DocumentVersion, use_ai: bool | None = None) -> TitleblockCheck:
    """檢查一個版本並存檔（覆寫舊結果、清除忽略）。呼叫端負責 commit。"""
    from app.services.content import ensure_pages, lock_version

    doc = v.document
    if v.titleblock is None:
        lock_version(db, v)
    cfg = get_config(db)
    use_ai = cfg["use_ai"] if use_ai is None else use_ai
    c = v.titleblock or TitleblockCheck(document_id=doc.id, version=v)
    c.expected_number = number_with_revision(doc, v.revision)
    c.expected_title = doc.title
    c.method, c.ai_data = "text", None
    c.ignored_by_id, c.ignored_at, c.ignore_reason = None, None, ""
    c.checked_at = utcnow()
    c.status, c.findings = c.status or "failed", c.findings or []
    db.add(c)
    if not applicable(doc):
        c.status, c.findings = "unsupported", []
        db.flush()
        return c
    try:
        status = ensure_pages(db, v)
        if status in ("unsupported", "failed"):
            c.status = "unsupported" if status == "unsupported" else "failed"
            c.findings = [_f("unreadable", "info", "", "這個檔案格式無法讀取文字" if status == "unsupported" else "讀取檔案內容失敗")]
            db.flush()
            return c
        pages = [(p.page, p.text) for p in v.pages]
        findings = text_findings(db, doc, v, pages, cfg["check_title"])
        if use_ai and any(f["code"] in AI_TRIGGER for f in findings) and ai_ready(db):
            findings, data = _ai_findings(db, doc, v, findings)
            if data is not None:
                c.method, c.ai_data = "text+ai", data
    except Exception:  # noqa: BLE001
        log.exception("標題欄檢查失敗：版本 #%s", v.id)
        c.status, c.findings = "failed", [_f("failed", "info", "", "檢查時發生錯誤")]
        db.flush()
        return c
    c.findings = findings
    c.status = _status(findings)
    db.flush()
    return c


# ---------------------------------------------------------------- 查詢與狀態


def is_stale(c: TitleblockCheck, cfg: dict | None = None) -> bool:
    v = c.version
    doc = v.document
    if c.expected_number != number_with_revision(doc, v.revision):
        return True
    return bool((cfg or {"check_title": True})["check_title"] and c.expected_title != doc.title)


def summary(v: DocumentVersion | None) -> dict | None:
    """給文件清單、文件頁、審核單用的摘要。"""
    c = v.titleblock if v is not None else None
    if c is None or c.status == "unsupported":
        return None
    return {
        "status": c.status,
        "stale": is_stale(c),
        "ignored": bool(c.ignored_at),
        "errors": sum(1 for f in c.findings if f["level"] == "error"),
        "warnings": sum(1 for f in c.findings if f["level"] == "warning"),
        "messages": [f["message"] for f in c.findings if f["level"] in ("error", "warning")][:5],
        "ignore_reason": c.ignore_reason,
    }


def out(db: Session, doc: Document) -> dict:
    v = doc.latest_version
    c = v.titleblock if v else None
    cfg = get_config(db)
    base = {
        "applicable": applicable(doc),
        "enabled": cfg["enabled"],
        "block_submit": cfg["block_submit"],
        "ai_ready": ai_ready(db),
        "version_id": v.id if v else None,
        "version_label": v.label if v else "",
    }
    if c is None:
        return {**base, "check": None}
    return {
        **base,
        "check": {
            "id": c.id,
            "status": c.status,
            "status_label": STATUS_LABEL.get(c.status, c.status),
            "method": c.method,
            "findings": c.findings,
            "ai_data": c.ai_data,
            "expected_number": c.expected_number,
            "expected_title": c.expected_title,
            "checked_at": c.checked_at.isoformat(),
            "stale": is_stale(c, cfg),
            "ignored": bool(c.ignored_at),
            "ignored_by": c.ignored_by.display_name if c.ignored_by else None,
            "ignored_at": c.ignored_at.isoformat() if c.ignored_at else None,
            "ignore_reason": c.ignore_reason,
        },
    }


def ensure_current(db: Session, doc: Document) -> TitleblockCheck | None:
    """送審前：沒有檢查結果或已過時就同步重跑（只用文字比對）。"""
    v = doc.latest_version
    if not v or not applicable(doc):
        return None
    c = v.titleblock
    if c is None or is_stale(c, get_config(db)):
        c = check_version(db, v, use_ai=False)
    return c


def ignore(db: Session, user: User, doc: Document, reason: str) -> TitleblockCheck:
    if user.role != Role.admin:
        raise VersioningError(403, "只有管理員可以忽略標題欄不一致")
    reason = reason.strip()
    if not reason:
        raise VersioningError(422, "請填寫忽略的原因")
    v = doc.latest_version
    c = v.titleblock if v else None
    if c is None or c.status not in ("mismatch", "warning"):
        raise VersioningError(409, "這份文件目前沒有需要忽略的標題欄問題")
    c.ignored_by_id, c.ignored_at, c.ignore_reason = user.id, utcnow(), reason
    db.flush()
    audit.log(db, user, "titleblock_ignore", "document", doc.id, version=v.label, reason=reason)
    notify(
        db,
        [doc.created_by],
        f"標題欄不一致已由管理員忽略：{doc.full_number}",
        f"{user.display_name}：{reason}",
        f"/documents/{doc.id}",
        exclude=user,
    )
    return c


def submit_guard(db: Session, docs: list[Document]) -> None:
    """送審時檢查標題欄；管理員開啟「不一致時不能送審」時，未忽略的錯誤會擋下送審。"""
    cfg = get_config(db)
    if not cfg["enabled"]:
        return
    blocked = []
    for d in docs:
        c = ensure_current(db, d)
        if c and c.status == "mismatch" and not c.ignored_at:
            msgs = "；".join(f["message"] for f in c.findings if f["level"] == "error")
            blocked.append(f"{d.full_number}：{msgs}")
    if blocked and cfg["block_submit"]:
        raise VersioningError(
            409, "以下圖面的標題欄與系統不一致，不能送審：\n" + "\n".join(blocked) + "\n請修正檔案後簽入，或請管理員確認後按「忽略」"
        )


# ---------------------------------------------------------------- 排程


def after_upload(db: Session, v: DocumentVersion) -> None:
    if not get_config(db)["enabled"] or not applicable(v.document):
        return
    from app.tasks import schedule_titleblock

    schedule_titleblock(v.id)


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
            log.exception("標題欄檢查失敗：版本 #%s", version_id)
            return "failed"


def check_all(db: Session) -> int:
    """檢查所有 2D 圖面的最新版：跳過已檢查且未過時的。"""
    from app.services.content import latest_version_ids
    from app.tasks import schedule_titleblock

    latest = latest_version_ids()
    versions = db.scalars(
        select(DocumentVersion)
        .join(latest, DocumentVersion.id == latest.c.vid)
        .join(Document, Document.id == DocumentVersion.document_id)
        .where(Document.doc_type == DocType.drawing_2d, Document.state != DocState.obsolete, Document.doc_number.is_not(None))
    ).all()
    cfg = get_config(db)
    todo = [v.id for v in versions if v.titleblock is None or is_stale(v.titleblock, cfg)]
    db.commit()
    for vid in todo:
        schedule_titleblock(vid)
    return len(todo)


def counts(db: Session) -> dict:
    from sqlalchemy import func

    from app.services.content import latest_version_ids

    latest = latest_version_ids()
    rows = db.execute(
        select(TitleblockCheck.status, func.count())
        .join(latest, TitleblockCheck.version_id == latest.c.vid)
        .join(Document, Document.id == TitleblockCheck.document_id)
        .where(Document.state != DocState.obsolete)
        .group_by(TitleblockCheck.status)
    ).all()
    total = db.scalar(
        select(func.count())
        .select_from(DocumentVersion)
        .join(latest, DocumentVersion.id == latest.c.vid)
        .join(Document, Document.id == DocumentVersion.document_id)
        .where(Document.doc_type == DocType.drawing_2d, Document.state != DocState.obsolete)
    )
    out = {k: 0 for k in STATUS_LABEL}
    out.update({s: n for s, n in rows})
    checked = sum(out.values()) - out["unsupported"]
    ignored = db.scalar(
        select(func.count())
        .select_from(TitleblockCheck)
        .join(latest, TitleblockCheck.version_id == latest.c.vid)
        .where(TitleblockCheck.ignored_at.is_not(None))
    )
    return {**out, "drawings": total or 0, "unchecked": max(0, (total or 0) - checked), "ignored": ignored or 0}

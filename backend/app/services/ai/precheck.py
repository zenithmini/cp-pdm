"""送審前檢查：列出警告，不阻擋送審。

一定會跑（不需要 AI）：
- BOM 有未對應的行、子件已作廢或停產
- 文字層提到的編號對應到已作廢的文件（例如引用了作廢的設計規範）
- 檔名中的圖號／版次與系統不一致
AI 開啟時另外讀圖面標題欄：圖號、版次與系統比對，必填欄位是否空白。
"""

from pathlib import PurePath

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Document, DocState, DocType, PartStatus, User
from app.services.ai import policy
from app.services.ai.extract import DRAWING_FIELDS, SUPPORTED, SYSTEM_DRAWING, _file_part, _same, schema_for
from app.services.ai.providers import AiError, ManualPrompt
from app.services.ai.run import run
from app.services.ai.text import extract_pages
from app.services.bom import split_number_name
from app.services.versioning import VersioningError
from app.storage import get_storage

REQUIRED_TITLE_BLOCK = ["title", "material", "designer", "date"]
MAX_DOCS = 50


def _f(doc: Document, level: str, code: str, message: str, basis: str = "") -> dict:
    return {"document_id": doc.id, "number": doc.full_number, "level": level, "code": code, "message": message, "basis": basis}


def _obsolete_numbers(db: Session) -> list[tuple[str, Document]]:
    docs = db.scalars(select(Document).where(Document.state == DocState.obsolete, Document.doc_number.is_not(None))).all()
    return sorted(((d.doc_number.upper(), d) for d in docs if len(d.doc_number) >= 5), key=lambda x: -len(x[0]))


def _check_bom(doc: Document) -> list[dict]:
    v = doc.latest_version
    out = []
    for ln in v.bom_lines if v else []:
        label = f"項次 {ln.find_no or ln.line_no}"
        if not ln.child_document_id and not ln.child_part_id:
            out.append(_f(doc, "warning", "bom_unresolved", f"BOM {label}「{ln.raw_number} {ln.raw_name}」沒有對應到文件或外購件", "BOM"))
        elif ln.child_document and ln.child_document.state == DocState.obsolete:
            out.append(_f(doc, "error", "bom_obsolete", f"BOM {label} 使用已作廢的 {ln.child_document.full_number} {ln.child_document.title}", "BOM"))
        elif ln.child_part and ln.child_part.status == PartStatus.discontinued:
            out.append(_f(doc, "warning", "bom_discontinued", f"BOM {label} 使用已停產的 {ln.child_part.part_number} {ln.child_part.name}", "BOM"))
    return out


def _check_filename(doc: Document) -> list[dict]:
    v = doc.latest_version
    if not v or not doc.doc_number:
        return []
    number, _ = split_number_name(PurePath(v.filename).stem)
    if not number:
        return []
    number = number.upper()
    body = doc.doc_number.upper()
    if number == doc.full_number.upper() or (not doc.revision_in_number and number == body):
        return []
    if doc.revision_in_number and number.startswith(body) and len(number) == len(body) + len(doc.revision):
        return [_f(doc, "warning", "filename_revision", f"檔名的版次是 {number[len(body):]}，系統版次是 {doc.revision}", v.filename)]
    return [_f(doc, "warning", "filename_number", f"檔名的編號 {number} 與系統圖號 {doc.full_number} 不一致", v.filename)]


def _check_text(doc: Document, obsolete: list[tuple[str, Document]]) -> list[dict]:
    v = doc.latest_version
    if not v or not obsolete:
        return []
    try:
        pages = extract_pages(get_storage().read_bytes(v.file.storage_key), v.filename)
    except Exception:  # noqa: BLE001
        return []
    out, seen = [], set()
    for page, text in pages:
        up = text.upper()
        for num, od in obsolete:
            if od.id == doc.id or od.id in seen or num not in up:
                continue
            seen.add(od.id)
            where = f"第 {page} 頁" if page else v.filename
            out.append(_f(doc, "error", "obsolete_reference", f"內容引用了已作廢的 {od.full_number} {od.title}", where))
    return out


def ai_findings(doc: Document, data: dict) -> list[dict]:
    """把 AI 讀到的標題欄轉成檢查結果（API 與手動模式共用）。"""
    out = []
    labels = {k: label for k, label, _ in DRAWING_FIELDS}
    num = str(data.get("doc_number") or "").strip()
    rev = str(data.get("revision") or "").strip()
    if num and not _same(num, doc.full_number) and not _same(num, doc.doc_number or ""):
        out.append(_f(doc, "error", "titleblock_number", f"標題欄圖號 {num} 與系統圖號 {doc.full_number} 不一致", "AI 讀取標題欄"))
    if rev and doc.revision and not _same(rev, doc.revision):
        out.append(_f(doc, "error", "titleblock_revision", f"標題欄版次 {rev} 與系統版次 {doc.revision} 不一致", "AI 讀取標題欄"))
    for key in ["doc_number", "revision", *REQUIRED_TITLE_BLOCK]:
        if not str(data.get(key) or "").strip():
            out.append(_f(doc, "warning", "titleblock_empty", f"標題欄的「{labels[key]}」是空的或讀不到", "AI 讀取標題欄"))
    return out


def _check_ai(db: Session, user: User, doc: Document) -> tuple[list[dict], dict | None]:
    v = doc.latest_version
    if doc.doc_type != DocType.drawing_2d or not v or PurePath(v.filename).suffix.lower() not in SUPPORTED:
        return [], None
    parts = [_file_part(v), {"kind": "text", "text": f"系統圖號：{doc.full_number}\n請讀出標題欄欄位並以 JSON 回覆。"}]
    try:
        result = run(db, user, "summary", SYSTEM_DRAWING, parts, schema=schema_for(DRAWING_FIELDS), max_tokens=2000,
                     data=[policy.doc_class(doc)])
    except ManualPrompt as m:
        from app.services.ai.qa import manual_payload

        return [], manual_payload(m, "precheck", {"type": "document", "id": doc.id})
    return ai_findings(doc, result.data or {}), None


def _check_titleblock(db: Session, doc: Document) -> tuple[list[dict], bool]:
    """併入標題欄自動檢查（P23）的結果。回傳（findings, 是否已用 AI 讀過標題欄）。"""
    from app.services import titleblock

    c = titleblock.ensure_current(db, doc)
    if c is None:
        return [], False
    out = []
    for f in c.findings:
        if f["level"] not in ("error", "warning"):
            continue
        level, msg = f["level"], f["message"]
        if c.ignored_at:
            level, msg = "info", f"{msg}（管理員已忽略：{c.ignore_reason}）"
        where = f"標題欄檢查・第 {f['page']} 頁" if f.get("page") else "標題欄檢查"
        out.append(_f(doc, level, f"titleblock_{f['code']}", msg, where))
    return out, c.method == "text+ai"


def check_documents(db: Session, user: User, document_ids: list[int], use_ai: bool = False) -> dict:
    if not document_ids:
        raise VersioningError(422, "請指定要檢查的文件")
    ids = list(dict.fromkeys(document_ids))[:MAX_DOCS]
    docs = [db.get(Document, i) for i in ids]
    if any(d is None for d in docs):
        raise VersioningError(404, "找不到文件")
    obsolete = _obsolete_numbers(db)
    findings, manual, ai_error = [], [], None
    for doc in docs:
        findings += _check_bom(doc) + _check_filename(doc) + _check_text(doc, obsolete)
        tb, tb_ai = _check_titleblock(db, doc)
        findings += tb
        if use_ai and not ai_error and not tb_ai:
            try:
                f, m = _check_ai(db, user, doc)
            except AiError as e:
                ai_error = e.message
                continue
            findings += f
            if m:
                manual.append(m)
    db.commit()
    order = {"error": 0, "warning": 1, "info": 2}
    findings.sort(key=lambda f: (order[f["level"]], f["number"]))
    return {"checked": len(docs), "findings": findings, "manual": manual, "ai_error": ai_error}

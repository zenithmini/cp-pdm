"""檔案內容（P12）：每個版本抽一次文字、按頁存在 version_pages，掃描頁做 OCR。

文件庫「搜尋檔案內容」與 AI 索引都從這裡讀，不重複抽取，也不重複 OCR。

content_status：
- ""          未處理
- text        全部來自文字層
- ocr         有頁是 OCR 來的
- partial     掃描頁超過每份上限，有頁沒處理
- no_text     抽不到任何文字（含 OCR 關閉時的掃描檔）
- failed      抽取或 OCR 出錯（見 log）
- unsupported 這種格式不抽文字（例如沒有 PDF 衍生檔的 CAD 檔）
"""

import logging
import re
import shutil
import subprocess
import tempfile
from pathlib import Path, PurePath

from sqlalchemy import and_, event, func, inspect, select
from sqlalchemy.orm import Session, aliased

from app.models import Document, DocumentVersion, Rendition, VersionPage, utcnow
from app.services.ai import settings as ai_settings
from app.services.ai.text import extract_pages, join_spaced

log = logging.getLogger("pdm.content")

OCR_MIN_CHARS = 20  # 文字層有效字元少於這個數字的 PDF 頁視為掃描頁
OCR_DPI = 300
TEXT_EXTS = {".pdf", ".docx", ".xlsx", ".xlsm", ".txt", ".md", ".csv"}
_MEANINGFUL = re.compile(r"[0-9A-Za-z㐀-䶿一-鿿豈-﫿]")


class OcrError(Exception):
    pass


# ---------------------------------------------------------------- OCR 引擎


def tesseract_path() -> str | None:
    return shutil.which("tesseract")


def tesseract_info() -> dict:
    """系統狀態用：版本與已安裝語言。"""
    exe = tesseract_path()
    if not exe:
        return {"installed": False, "version": "", "languages": []}
    try:
        ver = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=20)
        langs = subprocess.run([exe, "--list-langs"], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return {"installed": False, "version": "", "languages": []}
    first = (ver.stdout or ver.stderr).strip().splitlines()
    names = [ln.strip() for ln in (langs.stdout or "").splitlines()[1:] if ln.strip()]
    return {"installed": True, "version": first[0] if first else "", "languages": names}


def ocr_local(png: bytes, languages: str) -> str:
    exe = tesseract_path()
    if not exe:
        raise OcrError("伺服器沒有安裝 Tesseract")
    with tempfile.TemporaryDirectory() as tmp:
        img = Path(tmp) / "page.png"
        img.write_bytes(png)
        try:
            r = subprocess.run([exe, str(img), "stdout", "-l", languages, "--psm", "3"], capture_output=True, timeout=120)
        except subprocess.TimeoutExpired:
            raise OcrError("Tesseract 辨識逾時")
        if r.returncode != 0:
            raise OcrError(f"Tesseract 失敗：{r.stderr.decode('utf-8', 'replace').strip()[:300]}")
        return r.stdout.decode("utf-8", "replace")


OCR_SYSTEM = "你是文字辨識工具。逐字轉錄圖片中的所有文字，保留原本的換行與表格順序；看不清楚的字略過。不要翻譯、不要加任何說明。"


def ocr_ai(db: Session, png: bytes, data: list[str]) -> str:
    from app.services.ai.run import run

    try:
        parts = [{"kind": "image", "data": png}, {"kind": "text", "text": "請轉錄這張圖片的文字。"}]
        result = run(db, None, "ocr", OCR_SYSTEM, parts, max_tokens=4000, data=data)
    except Exception as e:  # noqa: BLE001
        raise OcrError(f"AI 文字辨識失敗：{getattr(e, 'message', e)}")
    return result.text or ""


def ocr_image(db: Session, png: bytes, cfg: dict) -> str:
    """依設定選引擎。測試用 monkeypatch 替換這個函式。"""
    ocr = cfg["ocr"]
    if ocr["engine"] == "ai":
        return ocr_ai(db, png, cfg.get("ocr_data") or ["drawing"])
    return ocr_local(png, ocr["languages"])


# ---------------------------------------------------------------- 抽取


def _meaningful(text: str) -> int:
    return len(_MEANINGFUL.findall(text or ""))


def source_of(db: Session, v: DocumentVersion):
    """回傳（FileObject, 檔名）。CAD 原檔改用 CAD Worker 轉出的 PDF；沒有可抽的來源時回傳 None。"""
    ext = PurePath(v.filename).suffix.lower()
    if ext in TEXT_EXTS:
        return v.file, v.filename
    r = db.scalar(select(Rendition).where(Rendition.file_id == v.file_id, Rendition.kind == "pdf"))
    if r:
        return r.rendition_file, PurePath(v.filename).stem + ".pdf"
    return None


def _render_png(pdf, index: int) -> bytes:
    import io

    page = pdf[index]
    img = page.render(scale=OCR_DPI / 72).to_pil()
    buf = io.BytesIO()
    img.convert("L").save(buf, format="PNG")
    return buf.getvalue()


def _ocr_cfg(cfg: dict, v: DocumentVersion) -> dict:
    """AI 文字辨識遇到不能送雲端的文件時，改用本機 Tesseract（P107）。"""
    from app.services.ai import policy

    data = [policy.doc_class(v.document)]
    if cfg["ocr"]["engine"] == "ai" and policy.blocked(cfg, ai_settings.provider_for(cfg, "ocr"), data):
        cfg = {**cfg, "ocr": {**cfg["ocr"], "engine": "local"}}
    return {**cfg, "ocr_data": data}


def lock_version(db: Session, v: DocumentVersion) -> None:
    """上傳後的背景檢查、索引和使用者送審可能同時處理同一版：先鎖住這一版，再重新讀狀態，才不會重複新增。
    FOR NO KEY UPDATE 不會擋住其他資料參照這一版；SQLite 同時只有一個寫入，不需要鎖。呼叫端 commit 後解除。"""
    db.flush()
    db.execute(select(DocumentVersion.id).where(DocumentVersion.id == v.id).with_for_update(key_share=True))
    db.expire(v, ["content_status", "content_pages", "ocr_pages", "content_at", "pages", "titleblock", "annotation_check"])


def ensure_pages(db: Session, v: DocumentVersion, force: bool = False) -> str:
    """抽取一個版本的內容並存成 VersionPage。已處理過（且不是 force）直接回傳狀態。呼叫端負責 commit。"""
    if v.content_status and not force:
        return v.content_status
    from app.storage import get_storage

    lock_version(db, v)
    if v.content_status and not force:
        return v.content_status  # 等待時已經由另一個工作處理好
    v.pages.clear()
    v.content_pages = 0
    v.ocr_pages = 0
    v.content_at = utcnow()
    src = source_of(db, v)
    if not src:
        v.content_status = "unsupported"
        db.flush()
        return v.content_status
    fo, name = src
    try:
        data = get_storage().read_bytes(fo.storage_key)
        cfg = _ocr_cfg(ai_settings.get(db), v)
        if PurePath(name).suffix.lower() == ".pdf":
            pages, ocr_count, skipped = _pdf_pages(db, data, cfg)
        else:
            pages, ocr_count, skipped = [(p, t, False) for p, t in extract_pages(data, name)], 0, 0
    except Exception:  # noqa: BLE001
        log.exception("抽取內容失敗：%s", v.filename)
        v.pages.clear()
        v.content_status = "failed"
        db.flush()
        return v.content_status
    for p, t, is_ocr in pages:
        v.pages.append(VersionPage(page=p, text=t, ocr=is_ocr))
    v.content_pages = len(pages)
    v.ocr_pages = ocr_count
    if skipped:
        v.content_status = "partial"
    elif not pages:
        v.content_status = "no_text"
    else:
        v.content_status = "ocr" if ocr_count else "text"
    db.flush()
    return v.content_status


def _pdf_pages(db: Session, data: bytes, cfg: dict) -> tuple[list[tuple[int, str, bool]], int, int]:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(data)
    try:
        engine = cfg["ocr"]["engine"]
        limit = int(cfg["ocr"]["max_pages"])
        out: list[tuple[int, str, bool]] = []
        ocr_count = skipped = 0
        for i in range(len(pdf)):
            text = pdf[i].get_textpage().get_text_bounded() or ""
            if _meaningful(text) >= OCR_MIN_CHARS or engine == "off":
                if text.strip():
                    out.append((i + 1, text, False))
                continue
            if ocr_count >= limit:
                skipped += 1
                if text.strip():
                    out.append((i + 1, text, False))
                continue
            ocr_text = ocr_image(db, _render_png(pdf, i), cfg)
            ocr_count += 1
            ocr_text = join_spaced(ocr_text)
            best = ocr_text if _meaningful(ocr_text) > _meaningful(text) else text
            if best.strip():
                out.append((i + 1, best, best is ocr_text))
        ocr_pages = sum(1 for _, _, o in out if o)
        return out, ocr_pages, skipped
    finally:
        pdf.close()


# ---------------------------------------------------------------- 搜尋


def latest_version_ids():
    """每份文件最新版本 id 的 subquery。"""
    return select(func.max(DocumentVersion.id).label("vid")).group_by(DocumentVersion.document_id).subquery()


def is_latest_version():
    """DocumentVersion 是該文件最新版本的條件（沒有更新的版本）。比 GROUP BY 全部版本省，大量資料時可走索引。"""
    newer = aliased(DocumentVersion)
    return ~select(newer.id).where(newer.document_id == DocumentVersion.document_id, newer.id > DocumentVersion.id).exists()


def content_match_doc_ids(q: str):
    """最新版本內容含有 q 的文件 id（select，可放進 in_）。先用頁面文字篩（Postgres 走 trigram 索引），再確認是最新版本。"""
    return (
        select(DocumentVersion.document_id)
        .join(VersionPage, VersionPage.version_id == DocumentVersion.id)
        .where(VersionPage.text.ilike(f"%{q}%"), is_latest_version())
    )


def snippet(text: str, q: str, width: int = 60) -> str:
    text = re.sub(r"\s+", " ", text or "")
    i = text.lower().find(q.lower())
    if i < 0:
        return text[: width * 2]
    start = max(0, i - width)
    end = min(len(text), i + len(q) + width)
    return ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")


def content_hits(db: Session, doc_ids: list[int], q: str) -> dict[int, dict]:
    """{文件 id: {page, snippet}}：最新版本第一個符合的頁。"""
    if not doc_ids or not q:
        return {}
    rows = db.execute(
        select(DocumentVersion.document_id, VersionPage.page, VersionPage.text)
        .join(VersionPage, VersionPage.version_id == DocumentVersion.id)
        .where(and_(DocumentVersion.document_id.in_(doc_ids), VersionPage.text.ilike(f"%{q}%"), is_latest_version()))
        .order_by(DocumentVersion.document_id, VersionPage.page)
    ).all()
    out: dict[int, dict] = {}
    for doc_id, page, text in rows:
        if doc_id not in out:
            out[doc_id] = {"page": page, "snippet": snippet(text, q)}
    return out


# ---------------------------------------------------------------- 管理


def schedule_all(db: Session, only_missing: bool) -> int:
    """排入背景工作（沿用 AI 索引的工作）。only_missing=False 時先清掉狀態，強制重做。"""
    from app.models import DocState
    from app.tasks import schedule_index

    docs = db.scalars(select(Document).where(Document.state != DocState.obsolete)).all()
    ids = []
    for d in docs:
        v = d.latest_version
        if not v:
            continue
        if only_missing and v.content_status not in ("", "failed"):
            continue
        if not only_missing:
            v.content_status = ""
            iv = d.latest_released_version
            if iv and iv.id != v.id:
                iv.content_status = ""
        ids.append(d.id)
    db.info["pdm_skip_index"] = True  # 下面自己排入，不要讓 commit 再排一次
    try:
        db.commit()
    finally:
        db.info.pop("pdm_skip_index", None)
    for i in ids:
        schedule_index(i)
    return len(ids)


def status_counts(db: Session) -> dict[str, int]:
    latest = latest_version_ids()
    rows = db.execute(
        select(DocumentVersion.content_status, func.count())
        .join(latest, latest.c.vid == DocumentVersion.id)
        .group_by(DocumentVersion.content_status)
    ).all()
    return {(s or "pending"): n for s, n in rows}


# ---------------------------------------------------------------- 來源變了就重抽


@event.listens_for(Session, "before_flush")
def _invalidate(session: Session, ctx, instances) -> None:
    """版本換了檔案、或 CAD Worker 送來新的 PDF 衍生檔時，清掉內容狀態；commit 後 AI 索引的背景工作會重抽。"""
    file_ids: set[int] = set()
    for obj in list(session.new) + list(session.dirty):
        if isinstance(obj, DocumentVersion) and obj.id is not None and obj.content_status:
            if inspect(obj).attrs.file_id.history.has_changes():
                obj.content_status = ""
        elif isinstance(obj, Rendition) and obj.kind == "pdf" and obj.file_id:
            if obj in session.new or inspect(obj).attrs.rendition_file_id.history.has_changes():
                file_ids.add(obj.file_id)
    if file_ids:
        with session.no_autoflush:
            for v in session.scalars(select(DocumentVersion).where(DocumentVersion.file_id.in_(file_ids))).all():
                v.content_status = ""

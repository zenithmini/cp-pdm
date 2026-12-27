"""全文索引：設計規範、型錄與外購件規格書的段落。

- 每份文件只索引一個版本：最新發行版，沒有發行版時用最新版本
- 文件有新版本、發行或掛到外購件時，資料庫 commit 後在背景重建（沿用 tasks.py 的 inline／celery 切換）
- 管理員開啟向量搜尋時，段落另外建立向量；查詢時與關鍵字分數以 RRF 混合
- 段落的 search_text 是統一寫法後的標題與內文（P107）；REV 改變時由背景工作 refresh 重算，期間照常可搜尋
"""

import logging

import numpy as np
from sqlalchemy import case, delete, event, func, or_, select, update
from sqlalchemy.orm import Session, selectinload

from app.models import DocChunk, DocState, DocType, Document, DocumentVersion, PartDocRole, PartDocument, SystemSetting, VersionPage, utcnow
from app.services.ai import policy
from app.services.ai import settings as ai_settings
from app.services.ai.text import bm25_rank, chunk_pages, join_spaced, model_keys, normalize, query_terms, search_text

log = logging.getLogger("pdm.ai.index")

INDEX_TYPES = {DocType.standard, DocType.catalog}
_PENDING = "pdm_pending_index"
_SKIP = "pdm_skip_index"
REV = 1  # search_text 的寫法改變時加一
REV_KEY = "ai_search_text"
CANDIDATES = 600
SYNONYM_WEIGHT = 0.7


def _search_text(doc: Document, text: str) -> str:
    return search_text(f"{doc.doc_number or ''} {doc.title}\n{text}")


def should_index(db: Session, doc: Document) -> bool:
    if doc.state == DocState.obsolete:
        return False
    if doc.doc_type in INDEX_TYPES:
        return True
    return bool(
        db.scalar(select(PartDocument.id).where(PartDocument.document_id == doc.id, PartDocument.role == PartDocRole.datasheet))
    )


def index_version(doc: Document) -> DocumentVersion | None:
    return doc.latest_released_version or doc.latest_version


def reindex_document(db: Session, doc_id: int) -> str:
    """重建一份文件的段落，回傳狀態（done／no_text／failed／skipped）。呼叫端負責 commit。"""
    from app.services.content import ensure_pages

    doc = db.get(Document, doc_id)
    if not doc:
        return "skipped"
    # 檔案內容（文件庫內容搜尋用）：所有文件的最新版本都抽一次，掃描頁做 OCR
    if doc.latest_version and doc.state != DocState.obsolete:
        ensure_pages(db, doc.latest_version)
    db.execute(delete(DocChunk).where(DocChunk.document_id == doc_id))
    if not should_index(db, doc):
        return "skipped"
    v = index_version(doc)
    if not v:
        return "skipped"
    if ensure_pages(db, v) == "failed":
        v.index_status = "failed"
        v.indexed_at = utcnow()
        return "failed"
    pages = [(p.page, p.text) for p in v.pages]
    chunks = [DocChunk(document_id=doc.id, version_id=v.id, page=p, seq=s, text=t, search_text=_search_text(doc, t))
              for p, s, t in chunk_pages(pages)]
    db.add_all(chunks)
    v.index_status = "done" if chunks else "no_text"
    v.indexed_at = utcnow()
    db.flush()
    cfg = ai_settings.get(db)
    data = [policy.passage_class(doc)]
    if chunks and cfg["embedding"]["enabled"] and policy.may_embed(cfg, data):
        try:
            from app.services.ai.run import embed

            vectors, model = embed(db, [c.text for c in chunks], data=data)
            for c, vec in zip(chunks, vectors):
                c.embedding = np.asarray(vec, dtype=np.float32).tobytes()
                c.embed_model = model
        except Exception:  # noqa: BLE001
            log.exception("建立向量失敗，先只用關鍵字搜尋：%s", doc.full_number)
    return v.index_status


def run_reindex(doc_id: int) -> str:
    """背景工作入口：開新的資料庫連線。"""
    from app.db import SessionLocal

    with SessionLocal() as db:
        db.info[_SKIP] = True  # 索引本身的寫入不要再觸發重建
        status = reindex_document(db, doc_id)
        db.commit()
        return status


def rebuild_all(db: Session) -> int:
    """管理員「全部重建」：只排入背景工作，回傳文件數。"""
    from app.tasks import schedule_index

    ids = set(db.scalars(select(Document.id).where(Document.doc_type.in_(INDEX_TYPES), Document.state != DocState.obsolete)).all())
    ids |= set(db.scalars(select(PartDocument.document_id).where(PartDocument.role == PartDocRole.datasheet)).all())
    for i in sorted(ids):
        schedule_index(i)
    return len(ids)


# 文件有新版本、發行、掛到外購件時記下來，commit 後再排入背景工作
@event.listens_for(Session, "after_flush")
def _collect(session: Session, ctx) -> None:
    if session.info.get(_SKIP):
        return
    ids = session.info.setdefault(_PENDING, set())
    for obj in list(session.new) + list(session.dirty):
        if isinstance(obj, DocumentVersion) and obj.document_id:
            ids.add(obj.document_id)
        elif isinstance(obj, PartDocument) and obj.document_id:
            ids.add(obj.document_id)
        elif isinstance(obj, Document) and obj.id and obj.doc_type in INDEX_TYPES:
            ids.add(obj.id)


@event.listens_for(Session, "after_commit")
def _schedule(session: Session) -> None:
    ids = session.info.pop(_PENDING, None)
    if not ids:
        return
    from app.tasks import schedule_index

    for i in sorted(ids):
        schedule_index(i)


@event.listens_for(Session, "after_rollback")
def _drop(session: Session) -> None:
    session.info.pop(_PENDING, None)


# ---------------------------------------------------------------- 搜尋


def hit_count(col, terms: list[str]):
    """命中幾個詞；候選太多時先留命中多的。"""
    n = case((col.ilike(f"%{terms[0]}%"), 1), else_=0)
    for t in terms[1:]:
        n = n + case((col.ilike(f"%{t}%"), 1), else_=0)
    return n


def search(
    db: Session,
    question: str,
    doc_types: list[DocType] | None = None,
    project_id: int | None = None,
    limit: int = 8,
    include_datasheets: bool = True,
    document_id: int | None = None,
    outside: bool = True,
) -> list[tuple[DocChunk, float]]:
    """關鍵字（BM25，含同義詞與型號）搜尋；向量開啟時與向量分數以 RRF 混合。同一頁只留最好的一段。

    outside=False：問題不能送到公司外面（只用本機的對話），向量來源是雲端時只用關鍵字。
    """
    from app.services import knowledge_synonyms

    extra = knowledge_synonyms.expand(db, question)
    main = query_terms(question)
    main += ["@" + k for k in model_keys(normalize(question))]
    terms = list(dict.fromkeys(main + [t for w in extra for t in query_terms(w)]))[:40]
    base = select(DocChunk).join(Document, DocChunk.document_id == Document.id).where(Document.state != DocState.obsolete)
    if document_id:
        base = base.where(DocChunk.document_id == document_id)
    elif doc_types:
        cond = Document.doc_type.in_(doc_types)
        if include_datasheets:
            cond = or_(cond, Document.id.in_(select(PartDocument.document_id).where(PartDocument.role == PartDocRole.datasheet)))
        base = base.where(cond)
    if project_id:
        base = base.where(Document.project_id == project_id)
    opts = selectinload(DocChunk.document).selectinload(Document.versions)

    kw: list[tuple[DocChunk, float]] = []
    if terms:
        # 還沒重算完搜尋文字之前，沒有的段落先用原文
        col = case((DocChunk.search_text != "", DocChunk.search_text), else_=DocChunk.text) if needs_refresh(db) else DocChunk.search_text
        ids = db.scalars(base.with_only_columns(DocChunk.id).where(or_(*[col.ilike(f"%{t}%") for t in terms]))
                         .order_by(hit_count(col, terms).desc(), DocChunk.id).limit(CANDIDATES)).all()
        cands = db.scalars(select(DocChunk).where(DocChunk.id.in_(ids)).options(opts)).all() if ids else []
        if cands:
            texts = [c.search_text or c.text for c in cands]
            total = db.scalar(select(func.count()).select_from(base.with_only_columns(DocChunk.id).subquery())) or len(cands)
            scores = bm25_rank(question, texts, total_docs=total)
            if extra:
                scores = [s + SYNONYM_WEIGHT * x for s, x in zip(scores, bm25_rank(" ".join(extra), texts, total_docs=total))]
            kw = sorted([(c, s) for c, s in zip(cands, scores) if s > 0], key=lambda x: (-x[1], x[0].id))

    cfg = ai_settings.get(db)
    if not cfg["embedding"]["enabled"] or not policy.may_query(cfg, outside):
        return _one_per_page(kw, limit)
    try:
        from app.services.ai.run import embed

        qvec, model = embed(db, [question], data=[])
    except Exception:  # noqa: BLE001
        log.exception("查詢向量失敗，改用關鍵字搜尋")
        return _one_per_page(kw, limit)
    vec_rows = db.scalars(base.where(DocChunk.embed_model == model, DocChunk.embedding.is_not(None)).options(opts)).all()
    vec_ranked: list[tuple[DocChunk, float]] = []
    if vec_rows:
        m = np.stack([np.frombuffer(c.embedding, dtype=np.float32) for c in vec_rows])
        q = np.asarray(qvec[0], dtype=np.float32)
        sims = m @ q / (np.linalg.norm(m, axis=1) * (np.linalg.norm(q) or 1) + 1e-9)
        order = np.argsort(-sims)[: limit * 4]
        vec_ranked = [(vec_rows[i], float(sims[i])) for i in order]
    # Reciprocal Rank Fusion
    fused: dict[int, list] = {}
    for ranked in (kw[: limit * 4], vec_ranked):
        for rank, (c, _) in enumerate(ranked):
            entry = fused.setdefault(c.id, [c, 0.0])
            entry[1] += 1.0 / (60 + rank)
    return _one_per_page(sorted([(c, s) for c, s in fused.values()], key=lambda x: -x[1]), limit)


def _one_per_page(ranked: list[tuple[DocChunk, float]], limit: int) -> list[tuple[DocChunk, float]]:
    seen, out = set(), []
    for c, s in ranked:
        key = (c.document_id, c.page) if c.page else (c.document_id, 0, c.seq // 3)
        if key not in seen:
            seen.add(key)
            out.append((c, s))
            if len(out) >= limit:
                break
    return out


def with_context(db: Session, chunks: list[DocChunk]) -> dict[int, str]:
    """段落連同前後段的文字（同一份文件，去掉切段時重疊的部分），交給 AI 時表格與條文才完整。"""
    if not chunks:
        return {}
    want = {(c.version_id, c.seq + d) for c in chunks for d in (-1, 0, 1)}
    rows = db.execute(select(DocChunk.version_id, DocChunk.seq, DocChunk.page, DocChunk.text)
                      .where(DocChunk.version_id.in_({c.version_id for c in chunks}), DocChunk.seq.in_({s for _, s in want}))).all()
    by = {(v, s): (p, t) for v, s, p, t in rows}
    out = {}
    for c in chunks:
        text = ""
        for d in (-1, 0, 1):
            page, piece = by.get((c.version_id, c.seq + d), (None, ""))
            if not piece:
                continue
            if page != c.page:
                piece = f"（第 {page} 頁）{piece[-300:] if d < 0 else piece[:300]}"
            elif text:
                k = next((k for k in range(min(len(text), len(piece), 200), 9, -1) if text.endswith(piece[:k])), 0)
                piece = piece[k:]
                text += piece
                continue
            text += ("\n" if text else "") + piece
        out[c.id] = text or c.text
    return out


# ---------------------------------------------------------------- 搜尋文字更新


def needs_refresh(db: Session) -> bool:
    row = db.get(SystemSetting, REV_KEY)
    return not row or (row.value or {}).get("rev") != REV


def refresh(db: Session, batch: int = 500) -> int:
    """重算所有段落的 search_text，並接回掃描頁中字間有空白的中文。分批 commit，可以中斷後重跑。"""
    db.info[_SKIP] = True
    last = n = 0
    while True:
        rows = db.execute(select(DocChunk.id, DocChunk.text, Document.doc_number, Document.title).join(Document, Document.id == DocChunk.document_id)
                          .where(DocChunk.id > last).order_by(DocChunk.id).limit(batch)).all()
        if not rows:
            break
        db.execute(update(DocChunk), [{"id": i, "search_text": search_text(f"{no or ''} {title}\n{t}")} for i, t, no, title in rows])
        db.commit()
        last, n = rows[-1][0], n + len(rows)
    last = 0
    while True:
        rows = db.execute(select(VersionPage.id, VersionPage.text).where(VersionPage.id > last, VersionPage.ocr.is_(True))
                          .order_by(VersionPage.id).limit(batch)).all()
        if not rows:
            break
        changed = [{"id": i, "text": j} for i, t in rows if (j := join_spaced(t)) != t]
        if changed:
            db.execute(update(VersionPage), changed)
        db.commit()
        last = rows[-1][0]
    row = db.get(SystemSetting, REV_KEY) or SystemSetting(key=REV_KEY)
    row.value = {"rev": REV}
    db.add(row)
    db.commit()
    return n

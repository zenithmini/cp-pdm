"""全文索引：設計規範、型錄與外購件規格書的段落。

- 每份文件只索引一個版本：最新發行版，沒有發行版時用最新版本
- 文件有新版本、發行或掛到外購件時，資料庫 commit 後在背景重建（沿用 tasks.py 的 inline／celery 切換）
- 管理員開啟向量搜尋時，段落另外建立向量；查詢時與關鍵字分數以 RRF 混合
"""

import logging

import numpy as np
from sqlalchemy import delete, event, or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import DocChunk, DocState, DocType, Document, DocumentVersion, PartDocRole, PartDocument, utcnow
from app.services.ai import settings as ai_settings
from app.services.ai.text import bm25_rank, chunk_pages, query_terms

log = logging.getLogger("pdm.ai.index")

INDEX_TYPES = {DocType.standard, DocType.catalog}
_PENDING = "pdm_pending_index"
_SKIP = "pdm_skip_index"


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
    chunks = [DocChunk(document_id=doc.id, version_id=v.id, page=p, seq=s, text=t) for p, s, t in chunk_pages(pages)]
    db.add_all(chunks)
    v.index_status = "done" if chunks else "no_text"
    v.indexed_at = utcnow()
    db.flush()
    cfg = ai_settings.get(db)
    if chunks and cfg["embedding"]["enabled"]:
        try:
            from app.services.ai.run import embed

            vectors, model = embed(db, [c.text for c in chunks])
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


def search(
    db: Session,
    question: str,
    doc_types: list[DocType] | None = None,
    project_id: int | None = None,
    limit: int = 8,
    include_datasheets: bool = True,
) -> list[tuple[DocChunk, float]]:
    """關鍵字（BM25）搜尋；向量開啟時與向量分數以 RRF 混合。"""
    terms = query_terms(question)
    base = select(DocChunk).join(Document, DocChunk.document_id == Document.id).where(Document.state != DocState.obsolete)
    if doc_types:
        cond = Document.doc_type.in_(doc_types)
        if include_datasheets:
            cond = or_(cond, Document.id.in_(select(PartDocument.document_id).where(PartDocument.role == PartDocRole.datasheet)))
        base = base.where(cond)
    if project_id:
        base = base.where(Document.project_id == project_id)
    opts = selectinload(DocChunk.document).selectinload(Document.versions)

    kw: list[tuple[DocChunk, float]] = []
    if terms:
        cands = db.scalars(base.where(or_(*[DocChunk.text.ilike(f"%{t}%") for t in terms])).options(opts).limit(3000)).all()
        if cands:
            scores = bm25_rank(question, [c.text for c in cands], total_docs=len(cands) * 4)
            kw = sorted([(c, s) for c, s in zip(cands, scores) if s > 0], key=lambda x: -x[1])

    cfg = ai_settings.get(db)
    if not cfg["embedding"]["enabled"]:
        return kw[:limit]
    try:
        from app.services.ai.run import embed

        qvec, model = embed(db, [question])
    except Exception:  # noqa: BLE001
        log.exception("查詢向量失敗，改用關鍵字搜尋")
        return kw[:limit]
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
    return sorted([(c, s) for c, s in fused.values()], key=lambda x: -x[1])[:limit]

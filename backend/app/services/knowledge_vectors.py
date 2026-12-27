"""設計知識的向量語意比對（P86）。

管理員在 AI 設定開啟向量搜尋時才使用：每筆知識記錄（設計經驗、8D、ECR／ECN、現場回報、DFMEA、試作問題、
審查待辦、計算書、機構計算）的內文轉成向量，搜尋時與查詢向量算 cosine，再和關鍵字結果以 RRF 融合。

文件不建向量：圖面與規範的內文已由 P5 的全文索引（doc_chunks）處理，圖號、名稱用關鍵字與同義詞就夠；
這樣向量數量維持在知識記錄的規模（數千筆），整批放在記憶體比對即可。
"""

from __future__ import annotations

import hashlib
import logging
import threading

import numpy as np
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models import (
    CalcRun,
    CalcSheet,
    CamCase,
    ChangeNotice,
    ChangeRequest,
    DesignReviewAction,
    FieldReport,
    FmeaRow,
    KnowledgeVector,
    Lesson,
    PrototypeIssue,
    QualityIssue,
)
from app.services.ai import policy
from app.services.ai import settings as ai_settings

log = logging.getLogger("pdm.knowledge")

MODELS = {
    "calc": CalcSheet, "mech": CalcRun, "lesson": Lesson, "quality": QualityIssue, "ecr": ChangeRequest, "ecn": ChangeNotice,
    "field": FieldReport, "fmea": FmeaRow, "proto": PrototypeIssue, "review": DesignReviewAction,
    "cam": CamCase,
}
VECTOR_TYPES = list(MODELS)
PAGE = 500
MAX_TEXT = 2000
TOP = 50
MIN_SIM = 0.3

_cache: dict = {}
_lock = threading.Lock()


def enabled(db: Session) -> bool:
    return bool(ai_settings.get(db)["embedding"]["enabled"])


def _text(h) -> str:
    return h.text()[:MAX_TEXT]


def _hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def _records(db: Session, t: str, ids: list[int]):
    from app.services.knowledge import ADAPTERS, Filters

    return ADAPTERS[t](db, Filters([], ids=ids))


def _scan(db: Session, t: str, model: str):
    """(目前記錄 {id: (hit, hash)}, 已存向量 {ref_id: hash})；記錄依 id 分頁載入。"""
    ids = list(db.scalars(select(MODELS[t].id).order_by(MODELS[t].id)).all())
    current: dict[int, tuple] = {}
    for i in range(0, len(ids), PAGE):
        for h in _records(db, t, ids[i : i + PAGE]):
            current[h.id] = (h, _hash(_text(h)))
    stored = dict(db.execute(select(KnowledgeVector.ref_id, KnowledgeVector.text_hash)
                             .where(KnowledgeVector.type == t, KnowledgeVector.model == model)).all())
    return current, stored


def _model(db: Session) -> str:
    cfg = ai_settings.get(db)
    name = cfg["embedding"]["provider"]
    from app.config import get_settings

    if get_settings().ai_fake and cfg["provider"] == "fake":
        name = "fake"
    return f"{name}:{ai_settings.embed_model(cfg)}"


def sync(db: Session, limit: int = 500) -> dict:
    """新增或內文變更的記錄重算向量（每次最多 limit 筆），不存在或已排除（作廢、封存）的刪除。"""
    if not enabled(db):
        return {"skipped": True, "embedded": 0, "removed": 0, "pending": 0}
    from app.services.ai.run import embed

    model = _model(db)
    todo: list[tuple[str, int, str, str]] = []
    removed = pending = 0
    cfg = ai_settings.get(db)
    for t in VECTOR_TYPES:
        if not model.startswith("fake:") and not policy.may_embed(cfg, [policy.KNOWLEDGE[t]]):
            # P107：這類資料不能送雲端，只用關鍵字搜尋；以前存的向量一併刪除
            removed += db.execute(delete(KnowledgeVector).where(KnowledgeVector.type == t, KnowledgeVector.model == model)).rowcount or 0
            continue
        current, stored = _scan(db, t, model)
        gone = [rid for rid in stored if rid not in current]
        if gone:
            db.execute(delete(KnowledgeVector).where(KnowledgeVector.type == t, KnowledgeVector.model == model,
                                                     KnowledgeVector.ref_id.in_(gone)))
            removed += len(gone)
        for rid, (h, hsh) in current.items():
            if stored.get(rid) != hsh:
                if len(todo) < limit:
                    todo.append((t, rid, hsh, _text(h)))
                else:
                    pending += 1
    embedded = 0
    if todo:
        vectors, model = embed(db, [x[3] for x in todo], data={policy.KNOWLEDGE[x[0]] for x in todo})
        rows = {(v.type, v.ref_id): v for v in db.scalars(select(KnowledgeVector).where(KnowledgeVector.model == model)).all()}
        for (t, rid, hsh, _), vec in zip(todo, vectors):
            blob = np.asarray(vec, dtype=np.float32).tobytes()
            row = rows.get((t, rid))
            if row:
                row.text_hash, row.embedding = hsh, blob
            else:
                db.add(KnowledgeVector(type=t, ref_id=rid, model=model, text_hash=hsh, embedding=blob))
            embedded += 1
    db.commit()
    return {"skipped": False, "embedded": embedded, "removed": removed, "pending": pending, "model": model}


def status(db: Session) -> dict:
    on = enabled(db)
    model = _model(db)
    cfg = ai_settings.get(db)
    out = {"enabled": on, "model": model, "types": []}
    from app.services.knowledge import SOURCES

    for t in VECTOR_TYPES:
        if not model.startswith("fake:") and not policy.may_embed(cfg, [policy.KNOWLEDGE[t]]):
            out["types"].append({"type": t, "label": SOURCES[t], "records": 0, "vectors": 0, "pending": 0, "blocked": True})
            continue
        current, stored = _scan(db, t, model)
        stale = sum(1 for rid, (_, hsh) in current.items() if stored.get(rid) != hsh)
        out["types"].append({"type": t, "label": SOURCES[t], "records": len(current), "vectors": len(stored), "pending": stale})
    out["records"] = sum(x["records"] for x in out["types"])
    out["vectors"] = sum(x["vectors"] for x in out["types"])
    out["pending"] = sum(x["pending"] for x in out["types"])
    return out


def _matrix(db: Session, model: str):
    """(矩陣, [(type, ref_id)])；以筆數與最後更新時間判斷快取是否還有效。"""
    n, last = db.execute(select(func.count(), func.max(KnowledgeVector.updated_at)).where(KnowledgeVector.model == model)).one()
    key = (model, n, str(last))
    with _lock:
        if _cache.get("key") == key:
            return _cache["m"], _cache["refs"]
    if not n:
        return None, []
    rows = db.execute(select(KnowledgeVector.type, KnowledgeVector.ref_id, KnowledgeVector.embedding).where(KnowledgeVector.model == model)).all()
    m = np.stack([np.frombuffer(r[2], dtype=np.float32) for r in rows])
    m = m / (np.linalg.norm(m, axis=1, keepdims=True) + 1e-9)
    refs = [(r[0], r[1]) for r in rows]
    with _lock:
        _cache.update(key=key, m=m, refs=refs)
    return m, refs


def nearest(db: Session, q: str, types: list[str], top: int = TOP) -> list[tuple[str, int, float]]:
    """查詢向量最相近的記錄 [(type, id, 相似度)]，相似度低於 MIN_SIM 的不列。"""
    types = [t for t in types if t in MODELS]
    if not types:
        return []
    from app.services.ai.run import embed

    qvec, model = embed(db, [q], data=[])
    m, refs = _matrix(db, model)
    if m is None:
        return []
    v = np.asarray(qvec[0], dtype=np.float32)
    sims = m @ (v / (np.linalg.norm(v) or 1))
    out = []
    for i in np.argsort(-sims):
        if sims[i] < MIN_SIM or len(out) >= top:
            break
        t, rid = refs[i]
        if t in types:
            out.append((t, rid, float(sims[i])))
    return out

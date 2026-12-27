"""AI 輔助：設定、規範問答、資料擷取與建議、版本比較、ECN 摘要、送審前檢查、相似件。"""

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.changes import _ecn
from app.api.documents import _load as load_document
from app.api.parts import _load as load_part
from app.config import get_settings
from app.deps import DB, Admin, CurrentUser, Editor
from app.models import AiRequest, AiSuggestion, DocChunk, Document, DocumentVersion, User
from app.services import audit
from app.services.ai import changes_ai, extract, index, policy, precheck, qa, similar
from app.services.ai import settings as ai_settings

router = APIRouter(tags=["ai"])


# ---------------------------------------------------------------- 設定


def _settings_out(db) -> dict:
    cfg = ai_settings.get(db)
    providers = []
    for name in ai_settings.provider_names():
        ok, reason = ai_settings.availability(name)
        meta = ai_settings.PROVIDERS.get(name, {"label": "測試用假模型", "pdf": True, "citations": False, "vision": True})
        providers.append(
            {
                "name": name,
                "label": meta["label"],
                "available": ok,
                "reason": reason,
                "reads_pdf": meta["pdf"],
                "citations": meta["citations"],
                "vision": meta["vision"],
            }
        )
    return {
        "config": cfg,
        "providers": providers,
        "features": ai_settings.FEATURES,
        "classes": [{"key": k, "label": v, "hint": policy.HINTS[k]} for k, v in policy.CLASSES.items()],
        "presets": policy.PRESETS,
        "impact": policy.impact(cfg),
        "embed_providers": ai_settings.EMBED_PROVIDERS,
        "ocr_engines": ai_settings.OCR_ENGINES,
        "default_ollama_url": get_settings().ollama_url,
    }


@router.get("/api/ai/settings")
def get_ai_settings(db: DB, _: Admin):
    return _settings_out(db)


@router.put("/api/ai/settings")
def put_ai_settings(db: DB, user: Admin, body: dict):
    before = ai_settings.get(db)
    cfg = ai_settings.save(db, body, user)
    audit.log(db, user, "ai_settings", "ai", None, provider=cfg["provider"], embedding=cfg["embedding"]["enabled"],
              cloud_data=policy.labels(cfg["cloud_data"]) or "無", local_fallback=cfg["local_fallback"])
    db.commit()
    # 可送雲端的類別改變時也要重建：不能再送的刪掉向量，新開放的補上
    emb_changed = before["embedding"] != cfg["embedding"] or before["cloud_data"] != cfg["cloud_data"]
    rebuilt = index.rebuild_all(db) if emb_changed and cfg["embedding"]["enabled"] else 0
    out = _settings_out(db)
    if rebuilt:
        from app.tasks import schedule_knowledge_embed

        schedule_knowledge_embed()
    out["reindexing"] = rebuilt
    return out


@router.get("/api/ai/status")
def ai_status(db: DB, _: CurrentUser):
    return ai_settings.public_status(ai_settings.get(db))


@router.get("/api/ai/index")
def index_status(db: DB, _: Admin):
    rows = db.execute(
        select(DocumentVersion.index_status, func.count()).where(DocumentVersion.index_status != "").group_by(DocumentVersion.index_status)
    ).all()
    chunks = db.scalar(select(func.count()).select_from(DocChunk)) or 0
    embedded = db.scalar(select(func.count()).select_from(DocChunk).where(DocChunk.embedding.is_not(None))) or 0
    problems = db.execute(
        select(Document.id, Document.title, DocumentVersion.index_status, DocumentVersion.filename)
        .join(DocumentVersion, DocumentVersion.document_id == Document.id)
        .where(DocumentVersion.index_status.in_(["no_text", "failed"]))
        .order_by(Document.id.desc())
        .limit(50)
    ).all()
    return {
        "versions": {s: n for s, n in rows},
        "chunks": chunks,
        "embedded": embedded,
        "problems": [{"document_id": i, "title": t, "status": s, "filename": f} for i, t, s, f in problems],
    }


@router.post("/api/ai/reindex")
def reindex(db: DB, user: Admin):
    n = index.rebuild_all(db)
    audit.log(db, user, "ai_settings", "ai", None, reindex=n)
    db.commit()
    return {"scheduled": n}


@router.get("/api/ai/usage")
def usage(db: DB, _: Admin, months: int = Query(6, ge=1, le=24)):
    since = datetime.now(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0) - timedelta(days=31 * (months - 1))
    since = since.replace(day=1)
    users = {u.id: u.display_name for u in db.scalars(select(User)).all()}
    agg: dict = defaultdict(lambda: {"requests": 0, "failed": 0, "cloud": 0, "input_tokens": 0, "output_tokens": 0})
    for r in db.scalars(select(AiRequest).where(AiRequest.created_at >= since)).all():
        key = (r.created_at.strftime("%Y-%m"), users.get(r.user_id, "系統（自動擷取）"), r.provider, r.model)
        a = agg[key]
        a["requests"] += 1
        a["failed"] += 0 if r.ok else 1
        a["cloud"] += 1 if r.cloud else 0
        a["input_tokens"] += r.input_tokens
        a["output_tokens"] += r.output_tokens
    rows = [{"month": m, "user": u, "provider": p, "model": md, **v} for (m, u, p, md), v in agg.items()]
    rows.sort(key=lambda r: (r["month"], r["user"], r["provider"]), reverse=True)
    cfg = ai_settings.get(db)
    from app.services.ai.run import month_tokens

    return {"rows": rows, "this_month_tokens": month_tokens(db), "monthly_token_limit": cfg["monthly_token_limit"]}


# ---------------------------------------------------------------- 問答


class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    scope: Literal["standard", "catalog", "all"] = "all"
    project_id: int | None = None


@router.post("/api/ai/ask")
def ask(db: DB, user: CurrentUser, body: AskIn):
    return qa.ask(db, user, body.question, body.scope, body.project_id)


# ---------------------------------------------------------------- 擷取與建議


@router.post("/api/documents/{doc_id}/ai/extract")
def extract_document(db: DB, user: Editor, doc_id: int):
    load_document(db, doc_id)
    return extract.extract(db, user, "document", doc_id)


@router.post("/api/parts/{part_id}/ai/extract")
def extract_part(db: DB, user: Editor, part_id: int):
    load_part(db, part_id)
    return extract.extract(db, user, "part", part_id)


class ManualResultIn(BaseModel):
    task: Literal["extract", "precheck", "cam_review", "ecr_review", "dr_prep", "dr_minutes", "gate_check", "training_quiz", "inquiry_eval",
                  "wi_draft"]
    target_type: Literal["document", "part", "cam_case", "ecr", "dr", "gate", "training_path", "inquiry", "work_instruction"]
    target_id: int
    target_key: str = ""  # gate：閘門階段 key
    data: dict


@router.post("/api/ai/manual-result")
def manual_result(db: DB, user: Editor, body: ManualResultIn):
    """手動模式：把在自己 AI 對話得到的 JSON 貼回來。"""
    if body.task == "cam_review" or body.target_type == "cam_case":
        if body.task != "cam_review" or body.target_type != "cam_case":
            raise HTTPException(422, "凸輪案例只能貼回 AI 彙整結果")
        from app.services import cam_cases
        from app.services.ai import cam_ai

        return cam_ai.from_manual(db, user, cam_cases.get(db, body.target_id), body.data)
    if body.task == "training_quiz" or body.target_type == "training_path":
        from app.services import training
        from app.services.ai import training_ai

        if body.task != "training_quiz" or body.target_type != "training_path":
            raise HTTPException(422, "訓練題目只能貼回對應的 AI 結果")
        return training_ai.from_manual(db, user, training.get_path(db, body.target_id), body.target_key, body.data)
    if body.task == "inquiry_eval" or body.target_type == "inquiry":
        from app.services import inquiries
        from app.services.ai import inquiry_ai

        if body.task != "inquiry_eval" or body.target_type != "inquiry":
            raise HTTPException(422, "詢價只能貼回 AI 評估結果")
        return inquiry_ai.from_manual(db, user, inquiries.get(db, body.target_id, user), body.data)
    if body.task == "wi_draft" or body.target_type == "work_instruction":
        from app.services import assembly
        from app.services.ai import wi_ai

        if body.task != "wi_draft" or body.target_type != "work_instruction":
            raise HTTPException(422, "作業指導書只能貼回 AI 草擬結果")
        return wi_ai.from_manual(db, user, assembly.load_wi(db, body.target_id), body.data)
    if body.task in ("dr_prep", "dr_minutes", "gate_check") or body.target_type in ("dr", "gate"):
        from app.services import design_reviews, gates
        from app.services.ai import dr_ai

        kind = {"dr_prep": "prep", "dr_minutes": "minutes", "gate_check": "gate"}.get(body.task)
        if kind is None or (body.target_type == "gate") != (kind == "gate"):
            raise HTTPException(422, "設計審查與閘門只能貼回對應的 AI 結果")
        target = (gates.load_project(db, body.target_id), body.target_key) if kind == "gate" else design_reviews.load(db, body.target_id)
        return dr_ai.from_manual(db, user, kind, target, body.data)
    if body.task == "ecr_review" or body.target_type == "ecr":
        if body.task != "ecr_review" or body.target_type != "ecr":
            raise HTTPException(422, "ECR 只能貼回 AI 影響分析結果")
        from app.services.ai import ecr_ai

        return ecr_ai.from_manual(db, user, ecr_ai.get_ecr(db, body.target_id), body.data)
    if body.task == "extract":
        return extract.from_manual(db, user, body.target_type, body.target_id, body.data)
    if body.target_type != "document":
        raise HTTPException(422, "送審前檢查只適用於文件")
    doc = load_document(db, body.target_id)
    known = {k for k, _, _ in extract.DRAWING_FIELDS}
    if set(body.data) - known:
        raise HTTPException(422, f"JSON 有不認得的欄位：{'、'.join(sorted(set(body.data) - known))}")
    return {"findings": precheck.ai_findings(doc, body.data)}


@router.get("/api/ai/suggestions")
def list_suggestions(db: DB, _: CurrentUser, target_type: Literal["document", "part"], target_id: int):
    return [extract.suggestion_out(s) for s in extract.pending(db, target_type, target_id)]


def _suggestion(db, sid: int) -> AiSuggestion:
    s = db.get(AiSuggestion, sid)
    if not s:
        raise HTTPException(404, "找不到建議")
    return s


class AcceptIn(BaseModel):
    value: str | None = None


@router.post("/api/ai/suggestions/{sid}/accept")
def accept_suggestion(db: DB, user: Editor, sid: int, body: AcceptIn | None = None):
    s = _suggestion(db, sid)
    extract.accept(db, user, s, body.value if body else None)
    db.commit()
    return extract.suggestion_out(s)


@router.post("/api/ai/suggestions/{sid}/reject")
def reject_suggestion(db: DB, user: Editor, sid: int):
    s = _suggestion(db, sid)
    extract.reject(db, user, s)
    db.commit()
    return extract.suggestion_out(s)


# ---------------------------------------------------------------- 比較、ECN 摘要、送審前檢查


@router.get("/api/documents/{doc_id}/compare")
def compare(db: DB, _: CurrentUser, doc_id: int, from_id: int | None = Query(None, alias="from"), to_id: int | None = Query(None, alias="to")):
    return changes_ai.compare(load_document(db, doc_id), from_id, to_id)


@router.post("/api/changes/ecn/{ecn_id}/summary")
def ecn_summary(db: DB, user: Editor, ecn_id: int):
    return changes_ai.ecn_summary(db, user, _ecn(db, ecn_id))


class PrecheckIn(BaseModel):
    document_ids: list[int] = Field(min_length=1, max_length=precheck.MAX_DOCS)
    use_ai: bool = False


@router.post("/api/ai/precheck")
def run_precheck(db: DB, user: Editor, body: PrecheckIn):
    return precheck.check_documents(db, user, body.document_ids, body.use_ai)


# ---------------------------------------------------------------- 相似件


@router.get("/api/documents/{doc_id}/similar")
def similar_documents(db: DB, _: CurrentUser, doc_id: int, limit: int = Query(12, ge=1, le=50)):
    from app.services import reuse

    return reuse.annotate_similar(db, similar.similar_documents(db, load_document(db, doc_id), limit))


@router.get("/api/parts/{part_id}/similar")
def similar_parts(db: DB, _: CurrentUser, part_id: int, limit: int = Query(12, ge=1, le=50)):
    return similar.similar_parts(db, load_part(db, part_id), limit)


class GeometryIn(BaseModel):
    dims: list[float]
    volume: float = 0
    area: float = 0
    d2: list[float]


@router.get("/api/documents/{doc_id}/versions/{vid}/geometry")
def get_geometry(db: DB, _: CurrentUser, doc_id: int, vid: int):
    v = _version(db, doc_id, vid)
    from app.models import GeometrySignature

    row = db.get(GeometrySignature, v.file_id)
    return {"exists": row is not None, "source": row.source if row else None}


@router.put("/api/documents/{doc_id}/versions/{vid}/geometry")
def put_geometry(db: DB, _: CurrentUser, doc_id: int, vid: int, body: GeometryIn):
    """瀏覽器 3D 檢視器算好的外形特徵（STEP 等伺服器無法解析的格式）。"""
    v = _version(db, doc_id, vid)
    from app.models import GeometrySignature

    existing = db.get(GeometrySignature, v.file_id)
    if existing and existing.source == "server":
        return {"saved": False, "source": "server"}
    similar.save_signature(db, v.file_id, similar.validate_signature(body.model_dump()), "browser")
    db.commit()
    return {"saved": True, "source": "browser"}


def _version(db, doc_id: int, vid: int) -> DocumentVersion:
    v = db.get(DocumentVersion, vid)
    if not v or v.document_id != doc_id:
        raise HTTPException(404, "找不到版本")
    return v

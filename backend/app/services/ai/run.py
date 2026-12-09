"""呼叫 AI 的共用入口：選供應者、檢查每月用量上限、記錄使用紀錄。"""

from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AiRequest, User
from app.services.ai import settings as ai_settings
from app.services.ai.providers import AiError, AiResult, ManualPrompt, get_provider


def month_tokens(db: Session) -> int:
    start = datetime.now(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    total = db.scalar(
        select(func.coalesce(func.sum(AiRequest.input_tokens + AiRequest.output_tokens), 0)).where(AiRequest.created_at >= start)
    )
    return int(total or 0)


def obj(properties: dict) -> dict:
    """結構化輸出用的物件 schema：所有欄位必填、不允許額外欄位（OpenAI strict 模式的要求）。"""
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def run(
    db: Session,
    user: User | None,
    feature: str,
    system: str,
    parts: list[dict],
    schema: dict | None = None,
    cite: bool = False,
    max_tokens: int = 8000,
) -> AiResult:
    """執行一次 AI 請求。手動模式會丟出 ManualPrompt，由 API 轉成「複製提示」的回應。"""
    cfg = ai_settings.get(db)
    name = ai_settings.provider_for(cfg, feature)
    provider = get_provider(cfg, name)
    limit = cfg["monthly_token_limit"]
    if limit and name != "manual" and month_tokens(db) >= limit:
        raise AiError(429, "本月 AI 用量已達上限，請洽管理員")
    try:
        result = provider.complete(system, parts, schema=schema, cite=cite, max_tokens=max_tokens)
    except ManualPrompt:
        raise
    except AiError as e:
        db.add(AiRequest(user_id=user.id if user else None, feature=feature, provider=name, model=provider.model, ok=False, error=e.message))
        db.commit()
        raise
    db.add(
        AiRequest(
            user_id=user.id if user else None,
            feature=feature,
            provider=name,
            model=result.model or provider.model,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
        )
    )
    db.flush()
    return result


def embed(db: Session, texts: list[str], user: User | None = None) -> tuple[list[list[float]], str]:
    """建立向量（管理員開啟向量搜尋時）。回傳（向量, 模型名稱）。"""
    cfg = ai_settings.get(db)
    emb = cfg["embedding"]
    if not emb["enabled"]:
        raise AiError(409, "向量搜尋未開啟")
    model = ai_settings.embed_model(cfg)
    name = emb["provider"]
    from app.config import get_settings

    if get_settings().ai_fake and cfg["provider"] == "fake":
        name = "fake"
    provider = get_provider(cfg, name)
    vectors: list[list[float]] = []
    for i in range(0, len(texts), 32):
        vectors += provider.embed(texts[i : i + 32], model)
    db.add(AiRequest(user_id=user.id if user else None, feature="embed", provider=name, model=model, input_tokens=sum(len(t) for t in texts) // 3))
    return vectors, f"{name}:{model}"

"""AI 執行期設定：存在 system_settings（key = "ai"），管理員在網頁修改。金鑰不存資料庫。"""

import copy
import re

from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import SystemSetting, User
from app.services.versioning import VersioningError

KEY = "ai"

# 供應者：label、需要的金鑰（Settings 欄位）、能不能直接讀 PDF
# vision：能讀圖片，可以用來做掃描文字辨識（P12）
PROVIDERS: dict[str, dict] = {
    "claude": {"label": "Claude（Anthropic）", "key": "anthropic_api_key", "pdf": True, "citations": True, "vision": True},
    "openai": {"label": "GPT（OpenAI）", "key": "openai_api_key", "pdf": True, "citations": False, "vision": True},
    "gemini": {"label": "Gemini（Google）", "key": "gemini_api_key", "pdf": True, "citations": False, "vision": True},
    "grok": {"label": "Grok（xAI）", "key": "xai_api_key", "pdf": False, "citations": False, "vision": True},
    "ollama": {"label": "本機模型（Ollama）", "key": None, "pdf": False, "citations": False, "vision": False},
    "manual": {"label": "手動模式（複製到自己的 AI 對話）", "key": None, "pdf": False, "citations": False, "vision": False},
    "off": {"label": "關閉", "key": None, "pdf": False, "citations": False, "vision": False},
}
EMBED_PROVIDERS = {"ollama": "bge-m3", "openai": "text-embedding-3-small", "gemini": "gemini-embedding-001"}
FEATURES = {"ask": "問答", "vision": "看圖問答",
            "extract": "資料擷取", "summary": "變更摘要與送審前檢查", "ocr": "掃描文字辨識（AI 引擎）", "translate": "翻譯建議",
            "cam": "凸輪案例經驗彙整", "ecr": "設計變更影響分析", "dr": "設計審查助理",
            "training": "訓練出題", "inquiry": "詢價評估", "wi": "作業指導書草擬"}
OCR_ENGINES = {"local": "本機 Tesseract", "ai": "AI 供應者", "off": "關閉"}

DEFAULTS: dict = {
    "provider": "off",
    # 空字串 = 跟著預設供應者
    "features": {"ask": "", "vision": "", "extract": "", "summary": "", "ocr": "", "translate": "", "cam": "", "ecr": "", "dr": "", "training": "",
                 "inquiry": "", "wi": ""},
    # 預設模型名稱可以在設定頁修改；各家推出新模型時請依官方文件更新
    "models": {
        "claude": "claude-opus-5-5",
        "openai": "gpt-5.6-sol",
        "gemini": "gemini-3.5-flash",
        "grok": "grok-4.5",
        "ollama": "qwen3",
        "ollama_vision": "",  # 本機看圖模型；空的表示沒有
    },
    "ollama_url": "",
    "embedding": {"enabled": False, "provider": "ollama", "model": ""},
    # P107：可以送到公司外面的資料類別（policy.CLASSES）；不在清單的只能用本機模型
    "cloud_data": ["standard", "catalog"],
    "cloud_reviewed": False,  # 管理員看過並儲存一次之後為 True
    "local_fallback": False,  # 不能送雲端時改用本機模型（Ollama）
    "chat_days": 180,  # 對話多久沒用就刪除
    "auto_extract": False,
    "monthly_token_limit": 0,
    # 掃描文字辨識（P12）：local = 伺服器上的 Tesseract；ai = features.ocr 的供應者（要能讀圖）
    "ocr": {"engine": "local", "languages": "chi_tra+eng", "max_pages": 300},
}


def _merge(base: dict, patch: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (patch or {}).items():
        if k not in base:
            continue
        if isinstance(base[k], dict) and isinstance(v, dict):
            out[k] = _merge(base[k], v)
        else:
            out[k] = v
    return out


def get(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    return _merge(DEFAULTS, row.value if row else {})


def provider_names() -> list[str]:
    names = list(PROVIDERS)
    if get_settings().ai_fake:
        names.append("fake")
    return names


def availability(name: str) -> tuple[bool, str]:
    """（能不能用, 原因）"""
    s = get_settings()
    if name == "fake":
        return (s.ai_fake, "" if s.ai_fake else "只在測試環境可用")
    meta = PROVIDERS.get(name)
    if not meta:
        return False, "不支援的供應者"
    if meta["key"] and not getattr(s, meta["key"]):
        return False, f"尚未設定環境變數 PDM_{meta['key'].upper()}"
    return True, ""


def validate(value: dict) -> dict:
    v = _merge(DEFAULTS, value)
    names = provider_names()
    if v["provider"] not in names:
        raise VersioningError(422, f"不支援的供應者：{v['provider']}")
    for f, p in v["features"].items():
        if p and p not in names:
            raise VersioningError(422, f"{FEATURES.get(f, f)}：不支援的供應者 {p}")
    emb = v["embedding"]
    if emb["provider"] not in EMBED_PROVIDERS:
        raise VersioningError(422, "向量來源只能是 ollama、openai、gemini")
    ocr = v["ocr"]
    if ocr["engine"] not in OCR_ENGINES:
        raise VersioningError(422, "文字辨識引擎只能是 local、ai、off")
    if not re.fullmatch(r"[a-z_]+(\+[a-z_]+)*", str(ocr["languages"] or "")):
        raise VersioningError(422, "辨識語言格式不正確，例如 chi_tra+eng")
    try:
        ocr["max_pages"] = int(ocr["max_pages"])
    except (TypeError, ValueError):
        raise VersioningError(422, "每份最多辨識頁數必須是數字")
    if not 1 <= ocr["max_pages"] <= 2000:
        raise VersioningError(422, "每份最多辨識頁數必須在 1～2000 之間")
    if ocr["engine"] == "ai":
        p = provider_for(v, "ocr")
        if not PROVIDERS.get(p, {}).get("vision") and p != "fake":
            raise VersioningError(
                422, f"{PROVIDERS.get(p, {}).get('label', p)} 不能讀圖片，無法做文字辨識；請選 Claude、GPT、Gemini 或 Grok"
            )
    from app.services.ai.policy import CLASSES

    cloud = v["cloud_data"]
    if not isinstance(cloud, list) or set(cloud) - set(CLASSES):
        raise VersioningError(422, "可以送雲端的資料類別不正確")
    v["cloud_data"] = [c for c in CLASSES if c in cloud]
    v["local_fallback"], v["cloud_reviewed"] = bool(v["local_fallback"]), True
    try:
        v["chat_days"] = int(v["chat_days"])
    except (TypeError, ValueError):
        raise VersioningError(422, "對話保存天數必須是數字")
    if not 7 <= v["chat_days"] <= 3650:
        raise VersioningError(422, "對話保存天數必須在 7～3650 之間")
    for name in {v["provider"], *[p for p in v["features"].values() if p]}:
        ok, reason = availability(name)
        if not ok:
            raise VersioningError(422, f"{PROVIDERS.get(name, {}).get('label', name)} 無法使用：{reason}")
    if emb["enabled"]:
        ok, reason = availability(emb["provider"])
        if not ok:
            raise VersioningError(422, f"向量來源無法使用：{reason}")
    try:
        v["monthly_token_limit"] = max(0, int(v["monthly_token_limit"] or 0))
    except (TypeError, ValueError):
        raise VersioningError(422, "每月 token 上限必須是數字")
    return v


def save(db: Session, value: dict, user: User) -> dict:
    v = validate(value)
    row = db.get(SystemSetting, KEY)
    if row is None:
        row = SystemSetting(key=KEY)
        db.add(row)
    row.value = v
    row.updated_by_id = user.id
    db.flush()
    return v


def provider_for(cfg: dict, feature: str) -> str:
    return cfg["features"].get(feature) or cfg["provider"]


def model_for(cfg: dict, provider: str) -> str:
    return cfg["models"].get(provider, "")


def ollama_url(cfg: dict) -> str:
    return (cfg.get("ollama_url") or get_settings().ollama_url).rstrip("/")


def embed_model(cfg: dict) -> str:
    emb = cfg["embedding"]
    return emb["model"] or EMBED_PROVIDERS[emb["provider"]]


def public_status(cfg: dict) -> dict:
    """給一般使用者：各功能目前用哪種模式（不含任何金鑰資訊）。"""
    from app.services.ai import policy

    feats = {}
    state = {x["feature"]: x for x in policy.impact(cfg)}
    for f in FEATURES:
        p = provider_for(cfg, f)
        ok, _ = availability(p)
        mode = "off" if p == "off" or not ok else "manual" if p == "manual" else "api"
        feats[f] = {"provider": p, "mode": mode, "label": PROVIDERS.get(p, {}).get("label", p),
                    "state": state[f]["state"], "blocked": state[f]["blocked"]}
    return {"features": feats, "local": bool(cfg["local_fallback"]), "local_vision": bool(cfg["models"]["ollama_vision"]),
            "cloud_data": cfg["cloud_data"],
            "needs_review": cfg["provider"] != "off" and not cfg["cloud_reviewed"], "embedding": cfg["embedding"]["enabled"], "auto_extract": cfg["auto_extract"]}

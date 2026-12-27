"""哪些資料可以送到公司外面的 AI（P107）。

所有 AI 請求都經過 run.run() 與 run.embed()，呼叫時一定要標明資料類別（data=…），在那裡統一檢查：
- 雲端供應者與手動模式（使用者把內容貼到外部對話）都算送到外面
- 有不可送出的類別時：設了本機備用就改用本機模型，沒有就擋下並說明是哪一類
"""

from __future__ import annotations

from app.models import Document, DocType
from app.services.ai import settings as ai_settings
from app.services.ai.providers import AiError

CLASSES = {
    "standard": "設計規範",
    "catalog": "型錄與規格書",
    "drawing": "圖面與其他文件",
    "design": "設計計算與經驗",
    "change": "變更與審查",
    "quality": "品質與現場",
    "project": "專案與詢價",
}
HINTS = {
    "standard": "文件類型為「設計規範」的檔案內容",
    "catalog": "外購件型錄與規格書",
    "drawing": "2D 圖面、3D 模型、表單與其他文件，含 BOM 與零件名稱",
    "design": "計算書、機構計算、設計經驗、凸輪案例、DFMEA、試作問題",
    "change": "ECR、ECN、設計審查與待辦",
    "quality": "品質異常 8D、現場回報",
    "project": "專案、需求、詢價與客戶資料",
}
PRESETS = {"local": [], "library": ["standard", "catalog"], "all": list(CLASSES)}

_DOC = {DocType.standard: "standard", DocType.catalog: "catalog", DocType.calculation: "design"}
# 設計知識來源 → 類別（document 依文件類型）
KNOWLEDGE = {"calc": "design", "mech": "design", "lesson": "design", "fmea": "design", "cam": "design", "proto": "design",
             "ecr": "change", "ecn": "change", "review": "change", "quality": "quality", "field": "quality"}
# 新人訓練的教材 → 類別；說明文章沒有公司資料，歸在設計規範
TRAINING = {"help": "standard", "lesson": "design", "cam": "design", "document": "drawing", "task": "standard"}
# 各功能一般會用到的類別：設定頁說明影響、使用者畫面顯示能不能用。實際檢查以每次呼叫標明的為準
FEATURE_DATA = {
    "ask": ["standard", "catalog"],
    "vision": ["drawing"],
    "extract": ["drawing"],
    "summary": ["drawing", "change"],
    "ocr": ["drawing"],
    "translate": ["drawing"],
    "cam": ["design", "change", "quality"],
    "ecr": ["change", "drawing", "design", "quality"],
    "dr": ["change", "drawing", "design", "quality", "project"],
    "training": ["design"],
    "inquiry": ["project", "design"],
    "wi": ["drawing", "design", "change", "quality"],
}


def doc_class(doc: Document | DocType | str) -> str:
    t = doc.doc_type if isinstance(doc, Document) else DocType(doc)
    return _DOC.get(t, "drawing")


def passage_class(doc: Document) -> str:
    """段落索引裡的文件：不是規範、型錄卻有索引的，是掛在外購件上的規格書；圖面與模型仍算圖面。"""
    c = doc_class(doc)
    return "catalog" if c == "drawing" and doc.doc_type in (DocType.other, DocType.form) else c


def hit_class(kind: str, extra: dict | None = None) -> str:
    """設計知識搜尋結果的類別。"""
    if kind == "document":
        return doc_class((extra or {}).get("doc_type") or "other")
    return KNOWLEDGE.get(kind, "project")


def labels(classes) -> str:
    return "、".join(CLASSES[c] for c in CLASSES if c in set(classes))


def outbound(name: str) -> bool:
    """會把內容送到公司外面（手動模式由使用者貼出去，也算）。"""
    return name not in ("ollama", "fake", "off")


def blocked(cfg: dict, name: str, classes) -> set[str]:
    bad = set(classes) - set(CLASSES)
    if bad:
        raise ValueError(f"不認得的資料類別：{bad}")
    return set(classes) - set(cfg["cloud_data"]) if outbound(name) else set()


def choose(cfg: dict, feature: str, classes, prefer: str = "auto") -> str:
    """這次請求要用哪個供應者；不能送又沒有本機備用時丟出 AiError。"""
    name = ai_settings.provider_for(cfg, feature)
    if prefer == "local":
        if not outbound(name) and name != "off":
            return name
        if not cfg["local_fallback"]:
            raise AiError(409, "公司還沒有設定本機模型，請洽管理員")
        return "ollama"
    if prefer == "cloud" and not outbound(name):
        raise AiError(409, "公司沒有設定雲端 AI，請改選自動或本機")
    stop = blocked(cfg, name, classes)
    if not stop:
        return name
    if cfg["local_fallback"] and prefer != "cloud":
        return "ollama"
    raise AiError(403, f"依公司設定，「{labels(stop)}」不能送到外部 AI。請洽管理員在「AI 設定」開放這類資料，或設定本機模型")


def may_embed(cfg: dict, classes) -> bool:
    return not blocked(cfg, cfg["embedding"]["provider"], classes)


def may_query(cfg: dict, outside: bool = True) -> bool:
    """使用者打的查詢字能不能拿去做向量。整個設成只用本機、或這次只能用本機時，不送雲端。"""
    return not outbound(cfg["embedding"]["provider"]) or (outside and bool(cfg["cloud_data"]))


def impact(cfg: dict) -> list[dict]:
    """目前設定下每個功能的狀況（設定頁用）。"""
    out = []
    for f, label in ai_settings.FEATURES.items():
        name = ai_settings.provider_for(cfg, f)
        stop = blocked(cfg, name, FEATURE_DATA[f]) if name != "off" else set()
        if name == "off":
            state = "off"
        elif not stop:
            state = "ok"
        elif f == "ocr" or cfg["local_fallback"]:
            state = "local"
        else:
            state = "blocked"
        out.append({"feature": f, "label": label, "provider": name, "state": state, "blocked": [CLASSES[c] for c in CLASSES if c in stop]})
    return out

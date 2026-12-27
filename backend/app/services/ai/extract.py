"""自動擷取 metadata：讀 PDF 圖面標題欄或規格書，產生「AI 建議」，人工按「套用」才寫入正式欄位。

- 圖面、3D：名稱與材質、表面處理、比例、設計者、日期（寫入文件屬性）；圖號與版次只用來核對
- 設計規範、型錄等：名稱、摘要、標準編號
- 外購件：從掛載的規格書擷取品名、廠牌、型號與分類的規格欄位
"""

import logging
from pathlib import PurePath

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import (
    AiSuggestion,
    Document,
    DocType,
    DocumentVersion,
    PartDocRole,
    PurchasedPart,
    SuggestionStatus,
    User,
    utcnow,
)
from app.services import audit
from app.services.ai import policy
from app.services.ai import settings as ai_settings
from app.services.ai.providers import AiError, ManualPrompt
from app.services.ai.run import obj, run
from app.storage import get_storage

log = logging.getLogger("pdm.ai.extract")

SUPPORTED = {".pdf": "pdf", ".png": "image", ".jpg": "image", ".jpeg": "image"}

DRAWING_FIELDS = [
    ("title", "名稱", "title"),
    ("doc_number", "圖號", None),
    ("revision", "版次", None),
    ("material", "材質", "attr:材質"),
    ("surface", "表面處理", "attr:表面處理"),
    ("scale", "比例", "attr:比例"),
    ("designer", "設計者", "attr:設計者"),
    ("date", "日期", "attr:日期"),
]
GENERAL_FIELDS = [
    ("title", "名稱", "title"),
    ("standard_no", "標準編號", "attr:標準編號"),
    ("summary", "摘要", "description"),
]

SYSTEM_DRAWING = (
    "你是機械設計圖面的資料擷取助理。從圖面的標題欄（title block）讀出欄位值，用原文填寫；"
    "看不到或沒有填寫的欄位請回傳空字串，不要猜測。"
)
SYSTEM_GENERAL = "你是工程文件的資料擷取助理。從文件內容讀出欄位值；沒有的欄位請回傳空字串，不要猜測。摘要用繁體中文、100 字以內。"
SYSTEM_PART = (
    "你是外購件規格書的資料擷取助理。從型錄／規格書讀出品名、廠牌、型號與指定的規格欄位；"
    "數字欄位只填數字（依指定單位換算），沒有的欄位回傳空字串，不要猜測。"
    "規格書列出多個型號時，以使用者提供的料號、型號或品名為準。"
)


def _str(desc: str) -> dict:
    return {"type": "string", "description": desc}


# ---------------------------------------------------------------- 目標與輸入


def _file_part(v: DocumentVersion) -> dict:
    kind = SUPPORTED.get(PurePath(v.filename).suffix.lower())
    if not kind:
        raise AiError(422, "只能從 PDF 或圖片擷取資料（這份文件的檔案是 " + (PurePath(v.filename).suffix or "未知格式") + "）")
    return {"kind": kind, "name": v.filename, "data": get_storage().read_bytes(v.file.storage_key)}


def _doc_spec(doc: Document):
    if doc.doc_type in (DocType.drawing_2d, DocType.model_3d):
        return DRAWING_FIELDS, SYSTEM_DRAWING
    return GENERAL_FIELDS, SYSTEM_GENERAL


def _part_fields(part: PurchasedPart) -> list[tuple[str, str, str]]:
    fields = [("name", "品名", "name"), ("manufacturer", "廠牌", "manufacturer"), ("model_no", "型號", "model_no")]
    if part.part_class:
        for f in part.part_class.spec_fields:
            label = f["label"] + (f"（單位 {f['unit']}）" if f.get("unit") else "")
            if f["type"] == "select":
                label += "，可選：" + "、".join(f["options"])
            fields.append((f"spec_{f['key']}", label, f"spec:{f['key']}"))
    return fields


def _part_source(part: PurchasedPart) -> DocumentVersion:
    links = sorted(part.doc_links, key=lambda link: (link.role != PartDocRole.datasheet, link.id))
    for link in links:
        v = link.document.latest_version
        if v and PurePath(v.filename).suffix.lower() in SUPPORTED:
            return v
    raise AiError(422, "這個外購件沒有可以擷取的規格書（需要 PDF 或圖片）")


def target_spec(db: Session, target_type: str, target_id: int):
    """回傳（目標物件, 來源版本, 欄位定義, system prompt）。"""
    if target_type == "document":
        doc = db.get(Document, target_id)
        if not doc:
            raise AiError(404, "找不到文件")
        fields, system = _doc_spec(doc)
        return doc, doc.latest_version, fields, system
    if target_type == "part":
        part = db.get(PurchasedPart, target_id)
        if not part:
            raise AiError(404, "找不到外購件")
        return part, _part_source(part), _part_fields(part), SYSTEM_PART
    raise AiError(422, "target_type 只能是 document 或 part")


def schema_for(fields) -> dict:
    return obj({key: _str(label) for key, label, _ in fields})


# ---------------------------------------------------------------- 現值與建議


def current_value(target, field: str) -> str:
    if field.startswith("attr:"):
        return str((target.attributes or {}).get(field[5:], ""))
    if field.startswith("spec:"):
        v = (target.specs or {}).get(field[5:], "")
        return "" if v is None else (str(int(v)) if isinstance(v, float) and v.is_integer() else str(v))
    return str(getattr(target, field, "") or "")


def _same(a: str, b: str) -> bool:
    norm = lambda x: "".join(str(x).split()).lower()  # noqa: E731
    if norm(a) == norm(b):
        return True
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return False


def make_suggestions(
    db: Session, user: User | None, target_type: str, target, version: DocumentVersion | None, fields, data: dict, provider: str
) -> dict:
    """依擷取結果建立建議（只建立與現值不同的欄位），並回傳核對結果（圖號、版次）。"""
    # 取代同一來源的舊建議：CAD Worker 的屬性建議與 AI 擷取的建議互不覆蓋
    same_source = AiSuggestion.provider == "cad" if provider == "cad" else AiSuggestion.provider != "cad"
    db.execute(
        delete(AiSuggestion).where(
            AiSuggestion.target_type == target_type,
            AiSuggestion.target_id == target.id,
            AiSuggestion.status == SuggestionStatus.pending,
            same_source,
        )
    )
    created, checks = [], []
    for key, label, field in fields:
        value = str(data.get(key) or "").strip()
        if not value:
            continue
        if field is None:
            system_value = target.full_number if key == "doc_number" else target.revision
            checks.append({"label": label, "extracted": value, "system": system_value, "match": _same(value, system_value)})
            continue
        cur = current_value(target, field)
        if _same(value, cur):
            continue
        s = AiSuggestion(
            target_type=target_type,
            target_id=target.id,
            version_id=version.id if version else None,
            field=field,
            label=label.split("（")[0].split("，")[0],
            value=value[:4000],
            current_value=cur,
            provider=provider,
            created_by_id=user.id if user else None,
        )
        db.add(s)
        created.append(s)
    db.flush()
    if provider != "cad":
        audit.log(db, user, "ai_extract", target_type, target.id, suggestions=len(created), provider=provider)
    return {"suggestions": [suggestion_out(s) for s in created], "checks": checks, "created": created}


def extract(db: Session, user: User | None, target_type: str, target_id: int) -> dict:
    target, version, fields, system = target_spec(db, target_type, target_id)
    parts = [_file_part(version)]
    hint = f"文件：{target.full_number} {target.title}" if target_type == "document" else f"外購件：{target.part_number} {target.name}（型號 {target.model_no or '未填'}）"
    parts.append({"kind": "text", "text": f"{hint}\n請擷取欄位並以 JSON 回覆。"})
    try:
        result = run(db, user, "extract", system, parts, schema=schema_for(fields), max_tokens=4000,
                     data=[policy.doc_class(version.document)])
    except ManualPrompt as m:
        from app.services.ai.qa import manual_payload

        return {"manual": manual_payload(m, "extract", {"type": target_type, "id": target_id})}
    out = make_suggestions(db, user, target_type, target, version, fields, result.data or {}, result.provider)
    out.pop("created")
    db.commit()
    return out


def from_manual(db: Session, user: User, target_type: str, target_id: int, data: dict) -> dict:
    """手動模式：使用者把 AI 回答的 JSON 貼回來。"""
    target, version, fields, _ = target_spec(db, target_type, target_id)
    known = {k for k, _, _ in fields}
    unknown = set(data) - known
    if unknown:
        raise AiError(422, f"JSON 有不認得的欄位：{'、'.join(sorted(unknown))}")
    out = make_suggestions(db, user, target_type, target, version, fields, data, "manual")
    out.pop("created")
    db.commit()
    return out


# ---------------------------------------------------------------- 套用／忽略


def suggestion_out(s: AiSuggestion) -> dict:
    return {
        "id": s.id,
        "target_type": s.target_type,
        "target_id": s.target_id,
        "version_id": s.version_id,
        "field": s.field,
        "label": s.label,
        "value": s.value,
        "current_value": s.current_value,
        "status": s.status.value,
        "provider": s.provider,
        "created_at": s.created_at,
        "decided_at": s.decided_at,
    }


def _load_target(db: Session, s: AiSuggestion):
    target = db.get(Document if s.target_type == "document" else PurchasedPart, s.target_id)
    if not target:
        raise AiError(404, "建議的對象已不存在")
    return target


def accept(db: Session, user: User, s: AiSuggestion, value: str | None = None) -> None:
    """套用建議（可以先修改值）。寫入正式欄位並記稽核紀錄。"""
    from app.services.parts import validate_specs

    if s.status != SuggestionStatus.pending:
        raise AiError(409, "這個建議已經處理過")
    target = _load_target(db, s)
    if s.target_type == "document" and target.checkout and target.checkout.user_id != user.id:
        raise AiError(409, f"文件已被 {target.checkout.user.display_name} 簽出")
    value = (value if value is not None else s.value).strip()
    if s.field.startswith("attr:"):
        target.attributes = {**(target.attributes or {}), s.field[5:]: value}
    elif s.field.startswith("spec:"):
        target.specs = validate_specs(target.part_class, {**(target.specs or {}), s.field[5:]: value})
    elif s.field in ("title", "description", "name", "manufacturer", "model_no"):
        if s.field in ("title", "name") and not value:
            raise AiError(422, "名稱不能是空的")
        setattr(target, s.field, value)
    else:
        raise AiError(422, f"不支援的欄位：{s.field}")
    s.status = SuggestionStatus.accepted
    s.value = value
    s.decided_by_id = user.id
    s.decided_at = utcnow()
    audit.log(db, user, "ai_accept", s.target_type, s.target_id, field=s.label, value=value[:200], before=s.current_value[:200])


def reject(db: Session, user: User, s: AiSuggestion) -> None:
    if s.status != SuggestionStatus.pending:
        raise AiError(409, "這個建議已經處理過")
    s.status = SuggestionStatus.rejected
    s.decided_by_id = user.id
    s.decided_at = utcnow()
    audit.log(db, user, "ai_reject", s.target_type, s.target_id, field=s.label)


def pending(db: Session, target_type: str, target_id: int) -> list[AiSuggestion]:
    return db.scalars(
        select(AiSuggestion)
        .where(AiSuggestion.target_type == target_type, AiSuggestion.target_id == target_id, AiSuggestion.status == SuggestionStatus.pending)
        .order_by(AiSuggestion.id)
    ).all()


# ---------------------------------------------------------------- 上傳後自動擷取


def after_upload(db: Session, doc_id: int, filename: str) -> None:
    """管理員開啟「上傳後自動擷取」且供應者會直接回應（不是手動模式）時，排入背景工作。"""
    if PurePath(filename).suffix.lower() not in SUPPORTED:
        return
    cfg = ai_settings.get(db)
    provider = ai_settings.provider_for(cfg, "extract")
    if not cfg["auto_extract"] or provider in ("off", "manual") or not ai_settings.availability(provider)[0]:
        return
    from app.tasks import schedule_extract

    schedule_extract(doc_id)


def run_auto_extract(doc_id: int) -> int:
    from app.db import SessionLocal

    with SessionLocal() as db:
        try:
            out = extract(db, None, "document", doc_id)
        except Exception:  # noqa: BLE001
            log.exception("自動擷取失敗：文件 #%s", doc_id)
            return 0
        return len(out.get("suggestions", []))

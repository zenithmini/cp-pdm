"""規範／型錄問答：先找相關段落，再交給 AI 回答並標示出處（文件、版次、頁碼）。"""

from sqlalchemy.orm import Session

from app.models import DocType, User, number_with_revision
from app.services import audit, permissions
from app.services.ai import index, policy
from app.services.ai.providers import AiError, ManualPrompt
from app.services.ai.run import run

SYSTEM = (
    "你是設計單位的工程資料助理，根據提供的參考資料（公司設計規範、外購件型錄與規格書）用繁體中文回答問題。"
    "只根據參考資料回答；資料沒有提到的就直接說「參考資料中沒有找到」，不要自行推測規格數值。"
    "回答要簡潔，列出具體數值、條文或型號時要標示出處。"
)

SCOPES = {
    "standard": [DocType.standard],
    "catalog": [DocType.catalog],
    "all": [DocType.standard, DocType.catalog],
}


def _source(chunk, n: int) -> dict:
    doc = chunk.document
    v = chunk.version
    return {
        "n": n,
        "document_id": doc.id,
        "version_id": v.id,
        "number": number_with_revision(doc, v.revision),
        "title": doc.title,
        "doc_type": doc.doc_type.value,
        "revision": v.revision,
        "released": bool(v.released_at),
        "page": chunk.page,
        "text": chunk.text,
    }


def source_title(s: dict) -> str:
    page = f"，第 {s['page']} 頁" if s["page"] else ""
    return f"{s['number']} {s['title']}（{s['revision']} 版{page}）"


def ask(db: Session, user: User, question: str, scope: str = "all", project_id: int | None = None) -> dict:
    question = question.strip()
    if not question:
        raise AiError(422, "請輸入問題")
    if not permissions.can(user, "documents"):
        raise AiError(403, "你的職務沒有「圖面與文件」的查看權限，不能查詢規範與型錄")
    hits = index.search(db, question, SCOPES.get(scope, SCOPES["all"]), project_id, limit=8)
    sources = [_source(c, i + 1) for i, (c, _) in enumerate(hits)]
    audit.log(db, user, "ai_ask", "ai", None, question=question[:200], sources=len(sources))
    if not sources:
        db.commit()
        return {"answer": "參考資料中沒有找到相關內容。請換個說法，或確認相關規範／型錄已上傳並完成索引。", "sources": [], "cited": []}
    parts = [{"kind": "source", "title": source_title(s), "text": s["text"]} for s in sources]
    parts.append({"kind": "text", "text": f"問題：{question}"})
    try:
        result = run(db, user, "ask", SYSTEM, parts, cite=True, max_tokens=4000,
                     data={policy.doc_class(s["doc_type"]) for s in sources})
    except ManualPrompt as m:
        db.commit()
        return {"answer": "", "sources": sources, "cited": [], "manual": manual_payload(m, "ask")}
    db.commit()
    return {"answer": result.text, "sources": sources, "cited": result.cited, "provider": result.provider, "model": result.model}


def manual_payload(m: ManualPrompt, task: str, target: dict | None = None) -> dict:
    return {"task": task, "prompt": m.prompt, "expects_json": m.expects_json, "schema": m.schema, "attachments": m.attachments, "target": target}

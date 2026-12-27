"""規範／型錄問答的舊入口；找資料、管控與回答都在 chat.py（P107）。"""

from sqlalchemy.orm import Session

from app.models import DocType, User
from app.services import permissions
from app.services.ai.providers import AiError, ManualPrompt

SCOPES = {
    "standard": [DocType.standard],
    "catalog": [DocType.catalog],
    "all": [DocType.standard, DocType.catalog],
}


def ask(db: Session, user: User, question: str, scope: str = "all", project_id: int | None = None) -> dict:
    from app.services.ai import chat

    if not permissions.can(user, "documents"):
        raise AiError(403, "你的職務沒有「圖面與文件」的查看權限，不能查詢規範與型錄")
    return chat.answer_once(db, user, question, types=["document"], doc_types=SCOPES.get(scope, SCOPES["all"]), project_id=project_id)


def manual_payload(m: ManualPrompt, task: str, target: dict | None = None) -> dict:
    return {"task": task, "prompt": m.prompt, "expects_json": m.expects_json, "schema": m.schema, "attachments": m.attachments, "target": target}

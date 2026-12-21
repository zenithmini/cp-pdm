"""設計知識搜尋（P85）：跨來源搜尋與 AI 彙整。"""

from datetime import date

from fastapi import APIRouter, Query
from pydantic import BaseModel

from app.deps import DB, CurrentUser
from app.services import knowledge

router = APIRouter(tags=["knowledge"])


class AskIn(BaseModel):
    q: str
    types: list[str] = []
    project_id: int | None = None
    open_only: bool = False


@router.get("/api/knowledge/sources")
def sources(_: CurrentUser):
    return knowledge.sources()


@router.get("/api/knowledge/search")
def search(db: DB, user: CurrentUser, q: str = "", types: str = "", project_id: int | None = None, open_only: bool = False,
           date_from: date | None = None, date_to: date | None = None, limit: int = Query(50, ge=1, le=200)):
    return knowledge.search(db, user, q, types, project_id, open_only, date_from, date_to, limit)


@router.post("/api/knowledge/ask")
def ask(db: DB, user: CurrentUser, body: AskIn):
    return knowledge.ask(db, user, body.q, body.types, body.project_id, body.open_only)

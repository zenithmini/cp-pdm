"""設計知識搜尋（P85）：跨來源搜尋與 AI 彙整。"""

from datetime import date

from fastapi import APIRouter, File, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel

from app.api.common import disposition
from app.deps import DB, Admin, CurrentUser, Editor
from app.models import KnowledgeSynonym
from app.services import knowledge, knowledge_log, knowledge_synonyms, knowledge_vectors
from app.services.versioning import VersioningError

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_FILE = 10 * 1024 * 1024

router = APIRouter(tags=["knowledge"])


class AskIn(BaseModel):
    q: str
    types: list[str] = []
    project_id: int | None = None
    open_only: bool = False


@router.get("/api/knowledge/sources")
def sources(db: DB, _: CurrentUser):
    return knowledge.sources(db)


@router.get("/api/knowledge/search")
def search(db: DB, user: CurrentUser, q: str = "", types: str = "", project_id: int | None = None, open_only: bool = False,
           date_from: date | None = None, date_to: date | None = None, limit: int = Query(50, ge=1, le=200), log: bool = True):
    # log=false：前端為了來源標籤筆數多查的一次，不記入搜尋紀錄
    return knowledge.search(db, user, q, types, project_id, open_only, date_from, date_to, limit, log_query=log)


@router.post("/api/knowledge/ask")
def ask(db: DB, user: CurrentUser, body: AskIn):
    return knowledge.ask(db, user, body.q, body.types, body.project_id, body.open_only)


class SynonymIn(BaseModel):
    terms: list[str] | str
    note: str = ""


class SavedIn(BaseModel):
    q: str
    types: list[str] = []
    title: str = ""
    shared: bool = False


class ClickIn(BaseModel):
    query_id: int
    type: str
    id: int
    rank: int | None = None


def _syn(db, sid: int) -> KnowledgeSynonym:
    g = db.get(KnowledgeSynonym, sid)
    if not g:
        raise VersioningError(404, "找不到這組同義詞")
    return g


@router.get("/api/knowledge/synonyms")
def synonyms(db: DB, _: CurrentUser):
    return [knowledge_synonyms.out(g) for g in knowledge_synonyms.groups(db)]


@router.post("/api/knowledge/synonyms", status_code=201)
def create_synonym(db: DB, user: Editor, body: SynonymIn):
    g = knowledge_synonyms.create(db, user, body.model_dump())
    db.commit()
    return knowledge_synonyms.out(g)


@router.put("/api/knowledge/synonyms/{sid}")
def update_synonym(db: DB, user: Editor, sid: int, body: SynonymIn):
    g = knowledge_synonyms.update(db, user, _syn(db, sid), body.model_dump())
    db.commit()
    return knowledge_synonyms.out(g)


@router.delete("/api/knowledge/synonyms/{sid}", status_code=204)
def delete_synonym(db: DB, user: Editor, sid: int):
    knowledge_synonyms.delete(db, user, _syn(db, sid))
    db.commit()


@router.post("/api/knowledge/synonyms/from-glossary")
def synonyms_from_glossary(db: DB, user: Editor):
    out = knowledge_synonyms.from_glossary(db, user)
    db.commit()
    return out


@router.get("/api/knowledge/synonyms/export.xlsx")
def export_synonyms(db: DB, _: CurrentUser):
    return Response(knowledge_synonyms.export_xlsx(db), media_type=XLSX, headers={"Content-Disposition": disposition("同義詞庫.xlsx")})


@router.post("/api/knowledge/synonyms/import")
async def import_synonyms(db: DB, user: Editor, file: UploadFile = File(...)):
    data = await file.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        raise HTTPException(413, "檔案超過 10 MB")
    out = knowledge_synonyms.import_xlsx(db, user, data)
    db.commit()
    return out


@router.get("/api/knowledge/vectors")
def vector_status(db: DB, _: Admin):
    return knowledge_vectors.status(db)


@router.post("/api/knowledge/vectors/sync")
def vector_sync(db: DB, _: Admin):
    if not knowledge_vectors.enabled(db):
        raise VersioningError(409, "向量搜尋未開啟，請先在 AI 設定開啟")
    from app.tasks import schedule_knowledge_embed

    return schedule_knowledge_embed()


@router.get("/api/knowledge/saved")
def saved(db: DB, user: CurrentUser):
    return knowledge_log.saved_list(db, user)


@router.post("/api/knowledge/saved", status_code=201)
def save(db: DB, user: CurrentUser, body: SavedIn):
    x = knowledge_log.save(db, user, body.model_dump())
    db.commit()
    return knowledge_log.saved_out(x, user)


@router.delete("/api/knowledge/saved/{sid}", status_code=204)
def unsave(db: DB, user: CurrentUser, sid: int):
    knowledge_log.unsave(db, user, sid)
    db.commit()


@router.post("/api/knowledge/click", status_code=204)
def click(db: DB, user: CurrentUser, body: ClickIn):
    knowledge_log.click(db, user, body.query_id, body.type, body.id, body.rank)
    db.commit()


@router.get("/api/knowledge/stats")
def stats(db: DB, user: CurrentUser, since: date | None = None, until: date | None = None):
    return knowledge_log.stats(db, user, since, until)


@router.get("/api/knowledge/stats/export.xlsx")
def export_stats(db: DB, user: CurrentUser, since: date | None = None, until: date | None = None):
    data = knowledge_log.export_stats(db, user, since, until)
    return Response(data, media_type=XLSX, headers={"Content-Disposition": disposition("知識搜尋統計.xlsx")})

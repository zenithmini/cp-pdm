"""P23：圖面標題欄自動檢查。"""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.deps import DB, Admin, CurrentUser, Editor
from app.models import Document
from app.services import audit, titleblock

router = APIRouter(tags=["titleblock"])


class CheckIn(BaseModel):
    use_ai: bool | None = None


class IgnoreIn(BaseModel):
    reason: str = Field(min_length=1, max_length=1000)


class SettingsIn(BaseModel):
    enabled: bool | None = None
    block_submit: bool | None = None
    use_ai: bool | None = None
    check_title: bool | None = None


def _doc(db, doc_id: int) -> Document:
    d = db.get(Document, doc_id)
    if not d:
        raise HTTPException(404, "找不到文件")
    return d


@router.get("/api/documents/{doc_id}/titleblock")
def get_check(db: DB, _: CurrentUser, doc_id: int):
    return titleblock.out(db, _doc(db, doc_id))


@router.post("/api/documents/{doc_id}/titleblock/check")
def recheck(db: DB, user: Editor, doc_id: int, body: CheckIn | None = None):
    d = _doc(db, doc_id)
    if not titleblock.applicable(d) or not d.latest_version:
        raise HTTPException(409, "只有 2D 圖面需要檢查標題欄")
    c = titleblock.check_version(db, d.latest_version, use_ai=body.use_ai if body else None)
    audit.log(db, user, "titleblock_recheck", "document", d.id, version=d.latest_version.label, status=c.status, method=c.method)
    db.commit()
    return titleblock.out(db, d)


@router.post("/api/documents/{doc_id}/titleblock/ignore")
def ignore(db: DB, user: CurrentUser, doc_id: int, body: IgnoreIn):
    d = _doc(db, doc_id)
    titleblock.ignore(db, user, d, body.reason)
    db.commit()
    return titleblock.out(db, d)


@router.get("/api/titleblock/settings")
def get_settings(db: DB, _: CurrentUser):
    return {**titleblock.get_config(db), "ai_ready": titleblock.ai_ready(db)}


@router.put("/api/titleblock/settings")
def put_settings(db: DB, user: Admin, body: SettingsIn):
    cfg = titleblock.save_config(db, user, body.model_dump(exclude_unset=True))
    db.commit()
    return {**cfg, "ai_ready": titleblock.ai_ready(db)}


@router.post("/api/titleblock/check-all")
def check_all(db: DB, user: Admin):
    n = titleblock.check_all(db)
    audit.log(db, user, "titleblock_check_all", "system", None, count=n)
    db.commit()
    return {"scheduled": n}


@router.get("/api/titleblock/summary")
def summary(db: DB, _: Admin):
    return titleblock.counts(db)

"""舊系統封存（P108）：唯讀查詢。"""

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from app.api.common import disposition
from app.deps import DB, CurrentUser
from app.services.legacy import archive
from app.services.legacy.reader import LegacyError
from app.storage import get_storage

router = APIRouter(prefix="/api/archive", tags=["archive"])


@router.get("")
def info(db: DB, user: CurrentUser):
    return archive.info(db, user)


@router.get("/items")
def items(db: DB, user: CurrentUser, kind: str = "project", q: str = "", project: str = "", page: int = 1):
    try:
        return archive.search(db, user, kind, q, project, page)
    except LegacyError as e:
        raise HTTPException(e.status, e.detail) from e


@router.get("/items/{rid}")
def item(db: DB, user: CurrentUser, rid: int):
    try:
        return archive.detail(db, user, rid)
    except LegacyError as e:
        raise HTTPException(e.status, e.detail) from e


@router.get("/files/{rid}")
def download(db: DB, user: CurrentUser, rid: int):
    """封存的附件一律下載，不在瀏覽器裡開啟。"""
    try:
        r = archive.file(db, user, rid)
    except LegacyError as e:
        raise HTTPException(e.status, e.detail) from e
    return StreamingResponse(
        get_storage().open_stream(r.file_key),
        media_type="application/octet-stream",
        headers={"Content-Disposition": disposition(r.title), "X-Content-Type-Options": "nosniff"},
    )

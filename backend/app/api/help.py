"""說明中心（P69）：操作教學文章、這頁怎麼用、閱讀情形。"""

from typing import Annotated

from fastapi import APIRouter, File, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.common import disposition
from app.deps import DB, Admin, CurrentUser
from app.services import help as hs

router = APIRouter(prefix="/api/help", tags=["help"])


class ArticleIn(BaseModel):
    slug: str | None = Field(None, max_length=64)
    title: str | None = Field(None, max_length=200)
    category: str | None = None
    audience: list[str] | None = None
    paths: list[str] | None = None
    body: str | None = None
    sort: int | None = None
    published: bool | None = None


def _full(db, user, a):
    o = hs.out(a, None, body=True, admin=True)
    o["default"] = hs.default_for(a)
    return o


@router.get("")
def search(db: DB, user: CurrentUser, q: str = "", category: str = "", scope: str = "mine"):
    return hs.search(db, user, q=q, category=category, scope=scope)


@router.get("/for-path")
def for_path(db: DB, user: CurrentUser, path: str = "/"):
    return {"article": hs.for_path(db, user, path)}


@router.get("/stats")
def stats(db: DB, user: Admin):
    return hs.stats(db, user)


@router.post("/defaults")
def load_defaults(db: DB, user: Admin):
    r = hs.load_defaults(db, user)
    db.commit()
    return r


@router.post("/images", status_code=201)
async def upload_image(db: DB, user: Admin, file: Annotated[UploadFile, File()]):
    data = await file.read(hs.MAX_IMAGE + 1)
    img = hs.add_image(db, user, file.filename or "圖片", file.content_type or "", data)
    db.commit()
    return {"id": img.id, "name": img.name, "url": f"/api/help/images/{img.id}"}


@router.get("/images/{iid}")
def image(db: DB, _: CurrentUser, iid: int):
    img, data = hs.image(db, iid)
    return Response(data, media_type=img.content_type, headers={
        "Content-Disposition": disposition(img.name, inline=True), "Cache-Control": "private, max-age=86400"})


@router.post("", status_code=201)
def create(db: DB, user: Admin, body: ArticleIn):
    a = hs.create(db, user, body.model_dump(exclude_unset=True))
    db.commit()
    return _full(db, user, a)


@router.get("/articles/{aid}")
def get_full(db: DB, user: Admin, aid: int):
    return _full(db, user, hs.get_by_id(db, aid))


@router.put("/articles/{aid}")
def update(db: DB, user: Admin, aid: int, body: ArticleIn):
    data = body.model_dump(exclude_unset=True)
    data.pop("slug", None)
    a = hs.update(db, user, hs.get_by_id(db, aid), data)
    db.commit()
    return _full(db, user, a)


@router.delete("/articles/{aid}", status_code=204)
def delete(db: DB, user: Admin, aid: int):
    hs.delete(db, user, hs.get_by_id(db, aid))
    db.commit()


@router.post("/articles/{aid}/reset")
def reset(db: DB, user: Admin, aid: int):
    a = hs.reset(db, user, hs.get_by_id(db, aid))
    db.commit()
    return _full(db, user, a)


# ---------------------------------------------------------------- P89 說明書下載


def _manual(db, user, kind: str, fmt: str):
    from fastapi import HTTPException

    from app.services import audit, manuals

    if fmt not in ("pdf", "docx", "md"):
        raise HTTPException(404, "格式只有 pdf、docx、md")
    data, name, mime = manuals.render(kind, fmt, db, user)
    audit.log(db, user, "manual_download", "help", None, kind=kind, format=fmt)
    db.commit()
    return Response(data, media_type=mime, headers={"Content-Disposition": disposition(name)})


@router.get("/manual.{fmt}")
def manual(db: DB, user: CurrentUser, fmt: str):
    """使用說明書（依角色過濾：非管理員不含管理員章節）。"""
    return _manual(db, user, "manual", fmt)


@router.get("/install-guide.{fmt}")
def install_guide(db: DB, user: Admin, fmt: str):
    """安裝步驟說明書（限管理員）。"""
    return _manual(db, user, "install", fmt)


@router.get("/{slug}")
def read(db: DB, user: CurrentUser, slug: str):
    r = hs.read(db, user, slug)
    db.commit()
    return r

"""AI 助理對話（P107）：提問、追問、停止、評分與回報。對話只有本人看得到。"""

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, Field

from app.api.common import disposition
from app.deps import DB, CurrentUser
from app.services.ai import chat, page_images, slides
from app.services.versioning import VersioningError

router = APIRouter(prefix="/api/ai/chat", tags=["ai"])


class ImageIn(BaseModel):
    version_id: int
    page: int = Field(ge=0)
    box: list[float] | None = None


class ScopeIn(BaseModel):
    types: list[str] = []
    project_id: int | None = None
    open_only: bool = False


class AskIn(BaseModel):
    question: str
    request_id: str = Field(min_length=8, max_length=64)
    conversation_id: int | None = None
    prefer: str = "auto"
    scope: ScopeIn | None = None
    target_type: str = ""
    target_id: int | None = None
    images: list[ImageIn] = []


class RetryIn(BaseModel):
    prefer: str | None = None


class TitleIn(BaseModel):
    title: str = Field(max_length=100)


class RateIn(BaseModel):
    rating: str = ""
    report: bool = False
    note: str = Field("", max_length=1000)


class PasteIn(BaseModel):
    answer: str


class DoneIn(BaseModel):
    done: bool = True


class SlideIn(BaseModel):
    title: str
    points: list[str]


class SlidesIn(BaseModel):
    turn_ids: list[int]
    title: str = ""
    subtitle: str = ""
    slides: list[SlideIn] = []
    sources: list[int] = []
    pictures: list[str] = []


@router.get("")
def list_conversations(db: DB, user: CurrentUser, q: str = ""):
    return {"items": chat.conversations(db, user, q), "can_review": chat.can_review(user)}


@router.post("", status_code=202)
def ask(db: DB, user: CurrentUser, body: AskIn):
    d = body.model_dump()
    t = chat.ask(db, user, **d)
    return chat.turn_out(db, user, t)


@router.get("/stats")
def stats(db: DB, user: CurrentUser, days: int = Query(30, ge=1, le=365)):
    return chat.stats(db, user, days)


@router.put("/reports/{turn_id}")
def report_done(db: DB, user: CurrentUser, turn_id: int, body: DoneIn):
    chat.report_done(db, user, turn_id, body.done)
    return {"ok": True}


@router.get("/page-image")
def page_image(db: DB, user: CurrentUser, version_id: int, page: int = Query(ge=0), box: str = ""):
    try:
        raw = [float(x) for x in box.split(",")] if box else None
    except ValueError:
        raise VersioningError(422, "框選範圍不正確")
    x = page_images.clean(db, user, [{"version_id": version_id, "page": page, "box": raw}])[0]
    png = page_images.shown(db, user, page_images._version(db, version_id), page, x["box"], long_side=1200)
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


@router.get("/turns/{turn_id}")
def get_turn(db: DB, user: CurrentUser, turn_id: int):
    chat.expire_stale(db, user.id)
    return chat.turn_out(db, user, chat.load_turn(db, user, turn_id))


@router.post("/turns/{turn_id}/stop")
def stop(db: DB, user: CurrentUser, turn_id: int):
    return chat.turn_out(db, user, chat.stop(db, user, turn_id))


@router.post("/turns/{turn_id}/retry", status_code=202)
def retry(db: DB, user: CurrentUser, turn_id: int, body: RetryIn):
    return chat.turn_out(db, user, chat.retry(db, user, turn_id, body.prefer))


@router.post("/turns/{turn_id}/rating")
def rate(db: DB, user: CurrentUser, turn_id: int, body: RateIn):
    return chat.turn_out(db, user, chat.rate(db, user, turn_id, body.rating, body.report, body.note))


@router.post("/turns/{turn_id}/paste")
def paste(db: DB, user: CurrentUser, turn_id: int, body: PasteIn):
    return chat.turn_out(db, user, chat.paste(db, user, turn_id, body.answer))


@router.get("/turns/{turn_id}/lesson-draft")
def lesson_draft(db: DB, user: CurrentUser, turn_id: int):
    return chat.lesson_draft(db, user, turn_id)


@router.get("/{conversation_id}")
def get_conversation(db: DB, user: CurrentUser, conversation_id: int):
    chat.expire_stale(db, user.id)
    return chat.conversation_out(db, user, chat.load(db, user, conversation_id))


@router.put("/{conversation_id}")
def rename(db: DB, user: CurrentUser, conversation_id: int, body: TitleIn):
    return chat.brief(chat.rename(db, user, conversation_id, body.title))


@router.delete("/{conversation_id}", status_code=204)
def remove(db: DB, user: CurrentUser, conversation_id: int):
    chat.remove(db, user, conversation_id)


@router.post("/{conversation_id}/slides/outline")
def slides_outline(db: DB, user: CurrentUser, conversation_id: int, body: SlidesIn):
    return slides.draft(db, user, conversation_id, body.turn_ids)


@router.post("/{conversation_id}/slides")
def slides_export(db: DB, user: CurrentUser, conversation_id: int, body: SlidesIn):
    data, name = slides.export(db, user, conversation_id, body.model_dump())
    return Response(data, media_type=slides.MIME, headers={"Content-Disposition": disposition(name)})

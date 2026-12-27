"""LINE 通知 API（P110）：本人的綁定與開關、管理員的設定頁。LINE 的訊息不經過這裡，由 app/tools/line_relay 取回。"""

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from app.deps import DB, Admin, CurrentUser
from app.models import LineAccount, User
from app.services.line import admin, config, link, menu
from app.services.work_error import TaskError

router = APIRouter(prefix="/api/line", tags=["line"])


class PrefsIn(BaseModel):
    muted: list[str] = Field(max_length=10)


class SettingsIn(BaseModel):
    enabled: bool = True
    digest_time: str = Field("08:30", max_length=5)
    quiet_from: str = Field("20:00", max_length=5)
    combine_minutes: int = 2
    show_link: bool = True


def fail(e: TaskError):
    return HTTPException(e.status, e.detail)


def _me(db, user: User) -> dict:
    acc = link.account(db, user)
    ready = config.on(db) and config.relay_ready() and bool(config.get(db)["basic_id"])
    return {"available": ready and config.usable(user), "bound": acc is not None, "bound_at": acc.created_at if acc else None,
            "bot_name": config.get(db)["bot_name"], "digest_time": config.get(db)["digest_time"], "quiet_from": config.get(db)["quiet_from"],
            "kinds": [{"key": k, "label": v, "on": k not in (acc.muted if acc else [])} for k, v in config.KINDS.items()]}


@router.get("/me")
def me(db: DB, user: CurrentUser):
    return _me(db, user)


@router.post("/me/code")
def new_code(db: DB, user: CurrentUser):
    try:
        out = link.new_code(db, user)
    except TaskError as e:
        raise fail(e) from e
    db.commit()
    return out


@router.put("/me")
def save_prefs(data: PrefsIn, db: DB, user: CurrentUser):
    acc = link.account(db, user)
    if acc is None:
        raise HTTPException(409, "還沒有綁定 LINE")
    if set(data.muted) - set(config.KINDS):
        raise HTTPException(422, "沒有這個通知種類")
    acc.muted = [k for k in config.KINDS if k in data.muted]
    db.commit()
    return _me(db, user)


@router.delete("/me")
def unbind(db: DB, user: CurrentUser):
    acc = link.account(db, user)
    if acc:
        link.unbind(db, acc, user, "pdm")
        db.commit()
    return _me(db, user)


# ---------------------------------------------------------------- 管理員


@router.get("/settings")
def settings(db: DB, user: Admin):
    return admin.overview(db)


@router.put("/settings")
def save_settings(data: SettingsIn, db: DB, user: Admin):
    try:
        config.save(db, user, data.model_dump())
    except TaskError as e:
        raise fail(e) from e
    db.commit()
    return admin.overview(db)


@router.post("/check")
def check(db: DB, user: Admin):
    items = admin.check(db, user)
    db.commit()
    return {"items": items, "overview": admin.overview(db)}


@router.post("/webhook")
def set_webhook(db: DB, user: Admin):
    try:
        url = admin.set_webhook(db, user)
    except TaskError as e:
        raise fail(e) from e
    db.commit()
    return {"url": url}


@router.get("/menu.png")
def menu_image(user: Admin):
    try:
        return Response(menu.image(), media_type="image/png")
    except TaskError as e:
        raise fail(e) from e


@router.post("/menu")
def publish_menu(db: DB, user: Admin):
    try:
        menu.publish(db, user)
    except TaskError as e:
        raise fail(e) from e
    db.commit()
    return admin.overview(db)


@router.post("/test")
def test(db: DB, user: Admin):
    try:
        return admin.test(db, user)
    except TaskError as e:
        raise fail(e) from e


@router.delete("/accounts/{aid}")
def remove_account(aid: int, db: DB, user: Admin):
    acc = db.get(LineAccount, aid)
    if acc is None:
        raise HTTPException(404, "找不到這筆綁定")
    link.unbind(db, acc, user, "admin")
    db.commit()
    return admin.overview(db)

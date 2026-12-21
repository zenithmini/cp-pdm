"""出貨文件包（P76）：隨機文件清單、機台文件包（建立、核准、作廢、下載）、客戶免登入連結。"""

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.api.common import disposition
from app.deps import DB, Admin, CurrentUser, Editor
from app.services import login_guard
from app.services import ship_docs as sd

router = APIRouter(tags=["ship_docs"])
P = "/api/ship-docs"
LIMIT = (120, 10)  # 免登入：每個 IP 每 10 分鐘


class SettingsIn(BaseModel):
    require_package: bool = True
    qa_group_id: int | None = None
    link_days: int = 30
    watermark: bool = True
    watermark_text: str = "客戶隨機文件"
    cert_note: str = ""
    require_translations: bool = True


class DefItem(BaseModel):
    document_id: int
    label: str = ""
    revision_mode: str = "machine"
    lang: str = ""  # P84：空白＝所有語言


class DefsIn(BaseModel):
    items: list[DefItem]


class CreateIn(BaseModel):
    serial: str
    cert_note: str | None = None


class UpdateIn(BaseModel):
    cert_note: str = ""


class ReasonIn(BaseModel):
    reason: str = ""


class LinkIn(BaseModel):
    days: int | None = None


def _stream(key: str, name: str, ctype: str, inline: bool = False) -> StreamingResponse:
    from app.storage import get_storage

    return StreamingResponse(get_storage().open_stream(key), media_type=ctype,
                             headers={"Content-Disposition": disposition(name, inline)})


# ---------------------------------------------------------------- 設定


@router.get(f"{P}/settings")
def get_settings(db: DB, user: CurrentUser):
    return sd.settings_out(db)


@router.put(f"{P}/settings")
def put_settings(db: DB, user: Admin, body: SettingsIn):
    sd.save_config(db, body.model_dump(), user)
    db.commit()
    return sd.settings_out(db)


# ---------------------------------------------------------------- 隨機文件清單


@router.get(f"{P}/models/{{doc_id}}/defs")
def get_defs(db: DB, user: CurrentUser, doc_id: int):
    return sd.defs_out(db, sd.load_model(db, doc_id))


@router.put(f"{P}/models/{{doc_id}}/defs")
def put_defs(db: DB, user: Editor, doc_id: int, body: DefsIn):
    model = sd.load_model(db, doc_id)
    sd.put_defs(db, user, model, [x.model_dump() for x in body.items])
    db.commit()
    return sd.defs_out(db, model)


# ---------------------------------------------------------------- 機台與文件包


@router.get(f"{P}/machines/{{serial}}")
def machine(db: DB, user: CurrentUser, serial: str):
    return sd.machine_view(db, sd.load_machine(db, serial), user)


@router.get(f"{P}/packages")
def list_packages(db: DB, user: CurrentUser, status: str | None = None, q: str = "", changed: bool = False):
    return sd.search(db, status, q, changed)


@router.post(f"{P}/packages", status_code=201)
def create_package(db: DB, user: Editor, body: CreateIn):
    p = sd.create(db, user, sd.load_machine(db, body.serial), body.cert_note)
    db.commit()
    return sd.package_out(db, sd.load_package(db, p.id))


@router.get(f"{P}/packages/{{pid}}")
def get_package(db: DB, user: CurrentUser, pid: int):
    return sd.package_out(db, sd.load_package(db, pid))


@router.put(f"{P}/packages/{{pid}}")
def update_package(db: DB, user: Editor, pid: int, body: UpdateIn):
    sd.update(db, user, sd.load_package(db, pid), body.cert_note)
    db.commit()
    return sd.package_out(db, sd.load_package(db, pid))


@router.post(f"{P}/packages/{{pid}}/approve")
def approve(db: DB, user: CurrentUser, pid: int):
    sd.approve(db, user, sd.load_package(db, pid))
    db.commit()
    db.expire_all()
    return sd.package_out(db, sd.load_package(db, pid))


@router.post(f"{P}/packages/{{pid}}/cancel")
def cancel(db: DB, user: Editor, pid: int, body: ReasonIn):
    sd.cancel(db, user, sd.load_package(db, pid), body.reason)
    db.commit()
    return sd.package_out(db, sd.load_package(db, pid))


@router.get(f"{P}/packages/{{pid}}/package.pdf")
def package_pdf(db: DB, user: CurrentUser, pid: int, inline: bool = False):
    return _stream(*sd.file_of(sd.load_package(db, pid), "pdf"), inline=inline)


@router.get(f"{P}/packages/{{pid}}/package.zip")
def package_zip(db: DB, user: CurrentUser, pid: int):
    return _stream(*sd.file_of(sd.load_package(db, pid), "zip"))


@router.post(f"{P}/packages/{{pid}}/link")
def create_link(db: DB, user: Editor, pid: int, body: LinkIn):
    sd.create_link(db, user, sd.load_package(db, pid), body.days)
    db.commit()
    return sd.package_out(db, sd.load_package(db, pid))


@router.delete(f"{P}/packages/{{pid}}/link")
def disable_link(db: DB, user: Editor, pid: int):
    sd.disable_link(db, user, sd.load_package(db, pid))
    db.commit()
    return sd.package_out(db, sd.load_package(db, pid))


@router.get(f"{P}/packages/{{pid}}/downloads")
def downloads(db: DB, user: CurrentUser, pid: int):
    return sd.package_out(db, sd.load_package(db, pid))["download_log"]


# ---------------------------------------------------------------- 免登入（客戶）


def _guard(db, request: Request) -> str:
    ip = login_guard.client_ip(request)
    if login_guard.rate_limited(db, "ship_package", ip, limit=LIMIT[0], minutes=LIMIT[1]):
        db.commit()
        raise HTTPException(429, "操作太頻繁，請稍後再試")
    db.commit()
    return ip


@router.get("/api/public/sp/{token}")
def public_view(db: DB, request: Request, token: str):
    _guard(db, request)
    return sd.public_out(db, sd.resolve(db, token))


@router.get("/api/public/sp/{token}/{kind}")
def public_download(db: DB, request: Request, token: str, kind: str):
    if kind not in ("pdf", "zip"):
        raise HTTPException(404, "找不到檔案")
    ip = _guard(db, request)
    p = sd.resolve(db, token)
    key, name, ctype = sd.file_of(p, kind)
    sd.log_download(db, p, kind, ip)
    db.commit()
    return _stream(key, name, ctype)

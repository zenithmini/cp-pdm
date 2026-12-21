"""控制器參數與精度補償版本（P83）：機種參數範本、機台參數版本、比對、下載。"""

import json

from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel

from app.api.common import disposition
from app.deps import DB, Admin, CurrentUser, Editor
from app.services import machine_params as mp

router = APIRouter(tags=["machine-params"])
T = "/api/param-templates"
M = "/api/machines/{mid}/params"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class TemplateIn(BaseModel):
    model_document_id: int | None = None
    controller: str | None = None
    controller_model: str | None = None
    name: str | None = None
    note: str | None = None
    items: list[dict] | None = None


class SetIn(BaseModel):
    controller: str | None = None
    reason: str = ""
    source: str = "manual"
    params: list[dict] | None = None
    comp: list[dict] | None = None
    restore_from: int | None = None
    template_id: int | None = None
    service_order_id: int | None = None
    phase: str = ""


async def _read(file: UploadFile) -> bytes:
    data = await file.read(mp.MAX_FILE + 1)
    if len(data) > mp.MAX_FILE:
        raise HTTPException(413, "檔案超過 20 MB")
    return data


# ---------------------------------------------------------------- 設定


@router.get("/api/machine-params/settings")
def get_settings(db: DB, user: CurrentUser):
    return mp.get_config(db)


@router.put("/api/machine-params/settings")
def put_settings(db: DB, user: Admin, body: dict):
    cfg = mp.save_config(db, body, user)
    db.commit()
    return cfg


@router.get("/api/machine-params/controllers")
def controllers(user: CurrentUser):
    return [{"value": k, "label": v} for k, v in mp.cp.CONTROLLERS.items()]


# ---------------------------------------------------------------- 範本


@router.get(T)
def list_templates(db: DB, user: CurrentUser, model_id: int | None = None, controller: str = ""):
    return mp.list_templates(db, model_id, controller)


@router.post(T, status_code=201)
def create_template(db: DB, user: Editor, body: TemplateIn):
    t = mp.create_template(db, user, body.model_dump())
    db.commit()
    return mp.template_out(mp.load_template(db, t.id))


@router.get(T + "/{tid}")
def get_template(db: DB, user: CurrentUser, tid: int):
    return mp.template_out(mp.load_template(db, tid))


@router.put(T + "/{tid}")
def update_template(db: DB, user: Editor, tid: int, body: TemplateIn):
    mp.update_template(db, user, mp.load_template(db, tid), body.model_dump(exclude_unset=True))
    db.commit()
    db.expire_all()
    return mp.template_out(mp.load_template(db, tid))


@router.delete(T + "/{tid}", status_code=204)
def delete_template(db: DB, user: Editor, tid: int):
    mp.delete_template(db, user, mp.load_template(db, tid))
    db.commit()
    return Response(status_code=204)


@router.post(T + "/{tid}/import")
async def import_template(db: DB, user: Editor, tid: int, file: UploadFile = File(...), replace: bool = Form(False)):
    data = await _read(file)
    r = mp.import_into_template(db, user, mp.load_template(db, tid), file.filename or "", data, replace)
    db.commit()
    db.expire_all()
    return {**r, "template": mp.template_out(mp.load_template(db, tid))}


@router.get(T + "/{tid}/export.xlsx")
def export_template(db: DB, user: CurrentUser, tid: int):
    t = mp.load_template(db, tid)
    return Response(mp.export_template(t), media_type=XLSX,
                    headers={"Content-Disposition": disposition(f"參數範本_{t.model_document.doc_number}_{t.controller}.xlsx")})


# ---------------------------------------------------------------- 機台版本


@router.get(M)
def summary(db: DB, user: CurrentUser, mid: int):
    return mp.summary(db, mp.machine(db, mid), user)


@router.post(M + "/parse")
async def parse(db: DB, user: CurrentUser, mid: int, file: UploadFile = File(...), controller: str = Form("")):
    """預覽：解析備份檔並依範本檢查，不存檔。"""
    m = mp.machine(db, mid)
    data = await _read(file)
    out = mp.parse_upload(controller, file.filename or "", data)
    t, rows = mp._check(db, m, controller, out["params"]) if controller in mp.cp.CONTROLLERS else (None, [])
    return {"params": out["params"], "comp": out["comp"], "warnings": out["warnings"], "check": rows,
            "template": {"id": t.id, "name": t.name, "rev": t.rev} if t else None}


@router.post(M, status_code=201)
def save(db: DB, user: CurrentUser, mid: int, body: SetIn):
    m = mp.machine(db, mid)
    s = mp.save(db, user, m, body.model_dump())
    db.commit()
    return mp.set_out(db, m, s)


@router.post(M + "/upload", status_code=201)
async def upload(db: DB, user: CurrentUser, mid: int, file: UploadFile = File(...), controller: str = Form(""), reason: str = Form(""),
                 meta: str = Form("{}")):
    m = mp.machine(db, mid)
    data = await _read(file)
    try:
        extra = json.loads(meta or "{}")
    except ValueError:
        raise HTTPException(422, "meta 格式錯誤")
    if not isinstance(extra, dict):
        raise HTTPException(422, "meta 格式錯誤")
    body = {"controller": controller, "reason": reason, "source": "file", "service_order_id": extra.get("service_order_id"),
            "phase": extra.get("phase") or ""}
    s = mp.save(db, user, m, body, (file.filename or "backup.txt", data))
    db.commit()
    return mp.set_out(db, m, s)


@router.get(M + "/diff")
def diff(db: DB, user: CurrentUser, mid: int, a: int, b: int):
    return mp.diff(db, mp.machine(db, mid), a, b)


@router.get(M + "/{ver}")
def get_set(db: DB, user: CurrentUser, mid: int, ver: int):
    m = mp.machine(db, mid)
    return mp.set_out(db, m, mp.load_set(db, m, ver))


@router.get(M + "/{ver}/file")
def download(db: DB, user: CurrentUser, mid: int, ver: int):
    from app.services import audit
    from app.storage import get_storage

    m = mp.machine(db, mid)
    s = mp.load_set(db, m, ver)
    if not s.file_key:
        raise HTTPException(404, "這一版沒有原始備份檔")
    try:
        data = get_storage().read_bytes(s.file_key)
    except Exception:  # 本機檔案或 S3 物件不存在
        raise HTTPException(404, "找不到檔案")
    audit.log(db, user, "machine_params_download", "machine", m.id, serial=m.serial, version=ver)
    db.commit()
    return Response(data, media_type="application/octet-stream", headers={"Content-Disposition": disposition(s.file_name or "backup.txt")})


@router.get(M + "/{ver}/export.xlsx")
def export_set(db: DB, user: CurrentUser, mid: int, ver: int):
    m = mp.machine(db, mid)
    s = mp.load_set(db, m, ver)
    rows = mp._check(db, m, s.controller, s.params or [])[1]
    return Response(mp.export_set(m, s, rows), media_type=XLSX,
                    headers={"Content-Disposition": disposition(f"{m.serial}_參數第{ver}版.xlsx")})

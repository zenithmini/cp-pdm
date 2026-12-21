"""機台序號履歷（P45）。"""

from datetime import date

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.bom import ErpKey
from app.api.common import disposition
from app.deps import DB, Admin, CurrentUser, Editor
from app.services import ecn_effectivity
from app.services import machines as mc

router = APIRouter(tags=["machines"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_IMPORT_BYTES = 5 * 1024 * 1024


class MachineIn(BaseModel):
    serial: str | None = Field(None, max_length=64)
    model_document_id: int | None = None
    project_id: int | None = None
    customer: str | None = None
    order_no: str | None = None
    site: str | None = None
    status: str | None = None
    built_on: date | None = None
    shipped_on: date | None = None
    note: str | None = None
    options: list[int] | str | None = None  # P48：選項 id 清單或「MOTOR=M15;GUARD=A」
    reason: str | None = None  # 修改已凍結機台的配置時的原因
    doc_lang: str | None = None  # P84：出貨文件語言 zh-TW／en／zh-CN
    doc_bilingual: bool | None = None


class OptionsIn(BaseModel):
    options: list[int] | str
    reason: str = ""


class FreezeIn(BaseModel):
    reason: str = ""


class RetrofitIn(BaseModel):
    status: str
    note: str = ""


class SettingsIn(BaseModel):
    remind: bool = True
    retrofit_days: int = 30


class ErpMachineIn(BaseModel):
    model_number: str | None = None
    customer: str | None = None
    order_no: str | None = None
    site: str | None = None
    status: str | None = None
    built_on: date | None = None
    shipped_on: date | None = None
    note: str | None = None
    options: list[int] | str | None = None


def _detail(db, mid: int, user):
    db.expire_all()
    return mc.detail(db, mc.load(db, mid), user)


# ---------------------------------------------------------------- 設定與清單


@router.get("/api/machines/settings")
def get_settings(db: DB, _: CurrentUser):
    return mc.get_config(db)


@router.put("/api/machines/settings")
def put_settings(db: DB, user: Admin, body: SettingsIn):
    cfg = mc.save_config(db, body.model_dump(), user)
    db.commit()
    return cfg


@router.get("/api/machines")
def search(db: DB, _: CurrentUser, q: str = "", status: str | None = None, model_document_id: int | None = None,
           customer: str | None = None, project_id: int | None = None, attention: bool = False, option_value_id: int | None = None):
    return {"items": mc.search(db, q, status, model_document_id, customer, project_id, attention, option_value_id),
            "options": mc.options(db)}


@router.get("/api/machines/export.xlsx")
def export_list(db: DB, _: CurrentUser, q: str = "", status: str | None = None, model_document_id: int | None = None,
                customer: str | None = None, project_id: int | None = None, attention: bool = False,
                option_value_id: int | None = None):
    rows = mc.search(db, q, status, model_document_id, customer, project_id, attention, option_value_id)
    return Response(mc.export_list(rows), media_type=XLSX, headers={"Content-Disposition": disposition("出貨機台.xlsx")})


@router.get("/api/machines/using")
def using(db: DB, _: CurrentUser, document_id: int | None = None, part_id: int | None = None, revision: str | None = None):
    rows = mc.using(db, document_id, part_id, revision)
    return {"items": rows, "revisions": mc.revisions_used(db, document_id) if document_id else {}}


@router.post("/api/machines/import")
async def import_excel(db: DB, user: Editor, file: UploadFile = File(...), commit: bool = Form(False)):
    data = await file.read(MAX_IMPORT_BYTES + 1)
    if len(data) > MAX_IMPORT_BYTES:
        raise HTTPException(413, "檔案太大（上限 5 MB）")
    rows = mc.preview_import(db, mc.parse_excel(data))
    db.rollback()
    result = {
        "rows": [{k: r.get(k) for k in ("row", "serial", "model", "action", "status", "errors", "freeze", "options")} for r in rows],
        "counts": {a: sum(r["action"] == a for r in rows) for a in ("create", "update", "error")},
    }
    if commit:
        result["committed"] = mc.commit_import(db, rows, user)
        db.commit()
    return result


@router.post("/api/machines", status_code=201)
def create(db: DB, user: Editor, body: MachineIn):
    m = mc.create(db, user, body.model_dump(exclude_unset=True))
    db.commit()
    return _detail(db, m.id, user)


@router.post("/api/machines/retrofits/{rid}")
def set_retrofit(db: DB, user: Editor, rid: int, body: RetrofitIn):
    r = mc.load_retrofit(db, rid)
    mc.set_retrofit(db, r, user, body.status, body.note)
    db.commit()
    return {"ok": True, "machine_id": r.machine_id}


@router.get("/api/machines/{mid}")
def detail(db: DB, user: CurrentUser, mid: int):
    return mc.detail(db, mc.load(db, mid), user)


@router.put("/api/machines/{mid}")
def update(db: DB, user: Editor, mid: int, body: MachineIn):
    m = mc.update(db, mc.load(db, mid), user, body.model_dump(exclude_unset=True))
    warnings = list(getattr(m, "ship_warnings", []) or [])
    db.commit()
    return {**_detail(db, mid, user), "ship_warnings": warnings}


@router.put("/api/machines/{mid}/options")
def set_options(db: DB, user: Editor, mid: int, body: OptionsIn):
    mc.set_options(db, mc.load(db, mid), user, body.options, body.reason)
    db.commit()
    return _detail(db, mid, user)


@router.delete("/api/machines/{mid}", status_code=204)
def delete(db: DB, user: Editor, mid: int):
    mc.delete(db, mc.load(db, mid), user)
    db.commit()
    return Response(status_code=204)


@router.post("/api/machines/{mid}/freeze")
def freeze(db: DB, user: Editor, mid: int, body: FreezeIn):
    mc.freeze(db, mc.load(db, mid), user, body.reason)
    db.commit()
    return _detail(db, mid, user)


@router.get("/api/machines/{mid}/export.xlsx")
def export_machine(db: DB, user: CurrentUser, mid: int):
    m = mc.load(db, mid)
    return Response(mc.export_machine(db, m, user), media_type=XLSX,
                    headers={"Content-Disposition": disposition(f"{m.serial}_機台履歷.xlsx")})


# ---------------------------------------------------------------- ECN


@router.get("/api/changes/ecn/{ecn_id}/machines")
def ecn_machines(db: DB, _: CurrentUser, ecn_id: int):
    return mc.ecn_machines(db, ecn_effectivity.load_ecn(db, ecn_id))


# ---------------------------------------------------------------- ERP


@router.get("/api/erp/machines/{serial}")
def erp_get(db: DB, _: ErpKey, serial: str):
    m = mc.by_serial(db, serial)
    if not m:
        raise HTTPException(404, "找不到機台")
    return mc.erp_out(mc.load(db, m.id))


@router.put("/api/erp/machines/{serial}")
def erp_put(db: DB, key: ErpKey, serial: str, body: ErpMachineIn, response: Response):
    m, created = mc.erp_upsert(db, serial, body.model_dump(exclude_unset=True), key.created_by)
    db.commit()
    response.status_code = 201 if created else 200
    db.expire_all()
    return mc.erp_out(mc.load(db, m.id))

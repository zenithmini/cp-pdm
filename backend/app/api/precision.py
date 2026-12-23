"""出貨精度檢驗報告（P97）。"""

from datetime import date
from typing import Any

from fastapi import APIRouter, File, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

from app.api.common import disposition
from app.deps import DB, CurrentUser, Editor
from app.services import precision as pc

router = APIRouter(prefix="/api", tags=["precision"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class TemplateIn(BaseModel):
    name: str = ""
    description: str = ""
    environment: str = ""
    items: list[dict[str, Any]] = []


class HeaderIn(BaseModel):
    ambient_temp: float | str | None = None
    tested_on: str | None = None
    gauge_ids: list[int] | None = None
    note: str | None = None


class ApproveIn(BaseModel):
    deviation_note: str = ""
    confirm_loosened: bool = False


class ReasonIn(BaseModel):
    reason: str = ""


@router.get("/precision/templates/{model_id}")
def get_template(db: DB, _: CurrentUser, model_id: int):
    m = pc.load_model(db, model_id)
    return pc.template_out(db, m, pc.get_template(db, model_id))


@router.put("/precision/templates/{model_id}")
def put_template(db: DB, user: Editor, model_id: int, body: TemplateIn):
    m = pc.load_model(db, model_id)
    pc.save_template(db, user, m, body.model_dump())
    db.commit()
    db.expire_all()
    return pc.template_out(db, m, pc.get_template(db, model_id))


@router.get("/precision/templates/{model_id}/defaults")
def template_defaults(db: DB, _: CurrentUser, model_id: int):
    """預設項目（不儲存，帶進編輯器後再存）。"""
    return pc.default_template_data(pc.load_model(db, model_id))


@router.post("/precision/templates/{model_id}/copy-from/{src_id}")
def copy_template(db: DB, user: Editor, model_id: int, src_id: int):
    m = pc.load_model(db, model_id)
    pc.copy_template(db, user, m, pc.load_model(db, src_id))
    db.commit()
    db.expire_all()
    return pc.template_out(db, m, pc.get_template(db, model_id))


@router.get("/machines/{mid}/precision-tests")
def machine_tests(db: DB, _: CurrentUser, mid: int):
    return pc.machine_summary(db, pc.load_machine(db, mid))


@router.post("/machines/{mid}/precision-tests", status_code=201)
def create_test(db: DB, user: Editor, mid: int):
    t = pc.create(db, user, pc.load_machine(db, mid))
    db.commit()
    return pc.test_out(db, pc.load(db, t.id), user)


@router.get("/precision-tests")
def list_tests(db: DB, _: CurrentUser, status: str = "", model_id: int | None = None, q: str = "",
               since: date | None = None, until: date | None = None):
    return {"items": [pc.brief(t) for t in pc.search(db, status, model_id, q, since, until)], "status": pc.STATUS, "results": pc.RESULTS}


@router.get("/precision-tests/{tid}")
def get_test(db: DB, user: CurrentUser, tid: int):
    return pc.test_out(db, pc.load(db, tid), user)


@router.put("/precision-tests/{tid}")
def put_test(db: DB, user: Editor, tid: int, body: HeaderIn):
    pc.update_header(db, user, pc.load(db, tid), body.model_dump(exclude_unset=True))
    db.commit()
    db.expire_all()
    return pc.test_out(db, pc.load(db, tid), user)


@router.put("/precision-tests/{tid}/items/{iid}")
def put_item(db: DB, user: Editor, tid: int, iid: int, body: dict[str, Any]):
    t = pc.load(db, tid)
    pc.update_item(db, user, t, iid, body)
    db.commit()
    db.expire_all()
    return pc.test_out(db, pc.load(db, tid), user)


@router.post("/precision-tests/{tid}/items/{iid}/import")
def import_item(db: DB, user: Editor, tid: int, iid: int, file: UploadFile = File(...), unit: str = "arcsec"):
    raw = file.file.read()
    if len(raw) > 2_000_000:
        pc.fail(413, "檔案太大（上限 2 MB）")
    for enc in ("utf-8-sig", "cp950", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    t = pc.load(db, tid)
    pc.update_item(db, user, t, iid, {"data": {"text": text, "unit": unit, "source": "file"}})
    db.commit()
    db.expire_all()
    return pc.test_out(db, pc.load(db, tid), user)


@router.post("/precision-tests/{tid}/items/{iid}/photo")
def item_photo(db: DB, user: Editor, tid: int, iid: int, file: UploadFile = File(...)):
    pc.save_photo(db, user, pc.load(db, tid), iid, file.file.read())
    db.commit()
    db.expire_all()
    return pc.test_out(db, pc.load(db, tid), user)


@router.get("/precision-tests/{tid}/photos/{key:path}")
def photo(db: DB, _: CurrentUser, tid: int, key: str):
    from app.storage import get_storage

    t = pc.load(db, tid)
    if not any(it.photo_key == key for it in t.items):
        pc.fail(404, "找不到照片")
    return Response(get_storage().read_bytes(key), media_type="image/jpeg")


@router.post("/precision-tests/{tid}/complete")
def complete(db: DB, user: Editor, tid: int):
    pc.complete(db, user, pc.load(db, tid))
    db.commit()
    db.expire_all()
    return pc.test_out(db, pc.load(db, tid), user)


@router.post("/precision-tests/{tid}/approve")
def approve(db: DB, user: Editor, tid: int, body: ApproveIn):
    pc.approve(db, user, pc.load(db, tid), body.deviation_note, body.confirm_loosened)
    db.commit()
    db.expire_all()
    return pc.test_out(db, pc.load(db, tid), user)


@router.post("/precision-tests/{tid}/reopen")
def reopen(db: DB, user: Editor, tid: int, body: ReasonIn):
    pc.reopen(db, user, pc.load(db, tid), body.reason)
    db.commit()
    db.expire_all()
    return pc.test_out(db, pc.load(db, tid), user)


@router.post("/precision-tests/{tid}/cancel")
def cancel(db: DB, user: Editor, tid: int, body: ReasonIn):
    pc.cancel(db, user, pc.load(db, tid), body.reason)
    db.commit()
    db.expire_all()
    return pc.test_out(db, pc.load(db, tid), user)


@router.get("/precision-tests/{tid}/pdf")
def pdf(db: DB, _: CurrentUser, tid: int):
    t = pc.load(db, tid)
    data, missing = pc.report_pdf(db, t)
    headers = {"Content-Disposition": disposition(f"{t.machine.serial}_{t.number}.pdf")}
    if missing:
        headers["X-Missing-Translations"] = str(len(missing))
    return Response(data, media_type="application/pdf", headers=headers)


@router.get("/precision-tests/{tid}/export.xlsx")
def export(db: DB, _: CurrentUser, tid: int):
    t = pc.load(db, tid)
    return Response(pc.export_xlsx(db, t), media_type=XLSX, headers={"Content-Disposition": disposition(f"{t.number}.xlsx")})

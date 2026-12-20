"""機台服務履歷與保固（P77）：保固規則、服務工單、更換零件、照片、客戶簽名、精度校正、報價、服務履歷。"""

from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel

from app.deps import DB, Admin, CurrentUser
from app.models import Document
from app.services import assembly as asm
from app.services import service as sv

router = APIRouter(tags=["service"])
P = "/api/service"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class SettingsIn(BaseModel):
    months: int = 12
    basis: str = "shipped"
    remind_days: int = 30
    group_id: int | None = None


class PolicyIn(BaseModel):
    months: int | None = None
    basis: str = "shipped"
    note: str = ""
    clear: bool = False


class ReasonIn(BaseModel):
    reason: str = ""


class CompleteIn(BaseModel):
    resolve_report: bool = False


class SignIn(BaseModel):
    signer: str = ""
    data_url: str = ""


def _fresh(db, oid: int, user):
    db.commit()
    db.expire_all()
    return sv.detail(db, sv.load(db, oid), user)


def _model(db, doc_id: int) -> Document:
    d = db.get(Document, doc_id)
    if not d:
        raise HTTPException(404, "找不到機種文件")
    return d


# ---------------------------------------------------------------- 設定與保固規則


@router.get(P + "/settings")
def get_settings(db: DB, user: CurrentUser):
    return sv.settings_out(db)


@router.put(P + "/settings")
def put_settings(db: DB, user: Admin, body: SettingsIn):
    sv.save_config(db, body.model_dump(), user)
    db.commit()
    return sv.settings_out(db)


@router.get(P + "/models/{doc_id}/warranty")
def get_policy(db: DB, user: CurrentUser, doc_id: int):
    return sv.policy_out(db, _model(db, doc_id))


@router.put(P + "/models/{doc_id}/warranty")
def put_policy(db: DB, user: CurrentUser, doc_id: int, body: PolicyIn):
    out = sv.put_policy(db, user, _model(db, doc_id), body.model_dump())
    db.commit()
    return out


@router.get(P + "/warranties")
def warranties(db: DB, user: CurrentUser, state: str | None = None):
    return sv.warranty_list(db, state or None)


# ---------------------------------------------------------------- 機台


@router.get(P + "/machines/{serial}")
def machine(db: DB, user: CurrentUser, serial: str):
    return sv.machine_view(db, sv.load_machine(db, serial), user)


@router.put(P + "/machines/{serial}/warranty")
def machine_warranty(db: DB, user: CurrentUser, serial: str, body: dict):
    m = sv.load_machine(db, serial)
    sv.set_warranty(db, user, m, body)
    db.commit()
    return sv.machine_view(db, sv.load_machine(db, serial), user)


@router.get(P + "/machines/{serial}/history")
def history(db: DB, user: CurrentUser, serial: str):
    return sv.history(db, sv.load_machine(db, serial))


@router.get(P + "/machines/{serial}/history.xlsx")
def history_xlsx(db: DB, user: CurrentUser, serial: str):
    m = sv.load_machine(db, serial)
    name = quote(f"服務履歷_{m.serial}.xlsx")
    return Response(sv.export_history(db, m), media_type=XLSX, headers={"Content-Disposition": f"attachment; filename*=UTF-8''{name}"})


# ---------------------------------------------------------------- 工單


@router.get(P + "/orders")
def orders(db: DB, user: CurrentUser, status: str | None = None, type: str | None = None, assignee_id: int | None = None,
           warranty: str | None = None, overdue: bool = False, q: str = "", mine: bool = False):
    return sv.search(db, status or None, type or None, user.id if mine else assignee_id, warranty, overdue, q)


@router.post(P + "/orders")
def create(db: DB, user: CurrentUser, body: dict):
    serial = str(body.get("serial") or "").strip()
    if not serial:
        raise HTTPException(422, "請指定機台序號")
    o = sv.create(db, user, sv.load_machine(db, serial), body)
    return _fresh(db, o.id, user)


@router.post(P + "/orders/from-report/{report_id}")
def from_report(db: DB, user: CurrentUser, report_id: int, body: dict | None = None):
    o = sv.create_from_report(db, user, report_id, body or {})
    return _fresh(db, o.id, user)


@router.get(P + "/orders/{oid}")
def get_order(db: DB, user: CurrentUser, oid: int):
    return sv.detail(db, sv.load(db, oid), user)


@router.put(P + "/orders/{oid}")
def update(db: DB, user: CurrentUser, oid: int, body: dict):
    sv.update(db, user, sv.load(db, oid), body)
    return _fresh(db, oid, user)


@router.post(P + "/orders/{oid}/start")
def start(db: DB, user: CurrentUser, oid: int):
    sv.start(db, user, sv.load(db, oid))
    return _fresh(db, oid, user)


@router.post(P + "/orders/{oid}/complete")
def complete(db: DB, user: CurrentUser, oid: int, body: CompleteIn):
    sv.complete(db, user, sv.load(db, oid), body.resolve_report)
    return _fresh(db, oid, user)


@router.post(P + "/orders/{oid}/cancel")
def cancel(db: DB, user: CurrentUser, oid: int, body: ReasonIn):
    sv.cancel(db, user, sv.load(db, oid), body.reason)
    return _fresh(db, oid, user)


@router.post(P + "/orders/{oid}/reopen")
def reopen(db: DB, user: CurrentUser, oid: int, body: ReasonIn):
    sv.reopen(db, user, sv.load(db, oid), body.reason)
    return _fresh(db, oid, user)


@router.post(P + "/orders/{oid}/parts")
def add_part(db: DB, user: CurrentUser, oid: int, body: dict):
    sv.add_part(db, user, sv.load(db, oid), body)
    return _fresh(db, oid, user)


@router.delete(P + "/orders/{oid}/parts/{pid}")
def delete_part(db: DB, user: CurrentUser, oid: int, pid: int):
    sv.delete_part(db, user, sv.load(db, oid), pid)
    return _fresh(db, oid, user)


@router.post(P + "/orders/{oid}/quote")
def make_quote(db: DB, user: CurrentUser, oid: int):
    sv.make_quote(db, user, sv.load(db, oid))
    return _fresh(db, oid, user)


# ---------------------------------------------------------------- 照片、簽名


@router.post(P + "/orders/{oid}/photos")
def add_photo(db: DB, user: CurrentUser, oid: int, file: Annotated[UploadFile, File()], caption: Annotated[str, Form()] = ""):
    sv.add_photo(db, user, sv.load(db, oid), file.file.read(), caption)
    return _fresh(db, oid, user)


@router.delete(P + "/orders/{oid}/photos/{pid}")
def delete_photo(db: DB, user: CurrentUser, oid: int, pid: int):
    sv.delete_photo(db, user, sv.load(db, oid), pid)
    return _fresh(db, oid, user)


def _bytes(key: str, ctype: str) -> Response:
    from app.storage import get_storage

    try:
        data = get_storage().read_bytes(key)
    except Exception:  # 本機檔案或 S3 物件不存在
        raise HTTPException(404, "找不到檔案")
    return Response(data, media_type=ctype, headers={"Cache-Control": "private, max-age=86400"})


@router.get(P + "/photos/{pid}")
def photo(db: DB, user: CurrentUser, pid: int):
    return _bytes(sv.photo(db, pid).key, "image/jpeg")


@router.post(P + "/orders/{oid}/signature")
def sign(db: DB, user: CurrentUser, oid: int, body: SignIn):
    sv.sign(db, user, sv.load(db, oid), body.signer, body.data_url)
    return _fresh(db, oid, user)


@router.get(P + "/orders/{oid}/signature.png")
def signature(db: DB, user: CurrentUser, oid: int):
    o = sv.load(db, oid)
    if not o.signature_key:
        raise HTTPException(404, "還沒有客戶簽名")
    return _bytes(o.signature_key, "image/png")


# ---------------------------------------------------------------- 精度校正


@router.post(P + "/orders/{oid}/calibration")
def start_calibration(db: DB, user: CurrentUser, oid: int):
    r = sv.start_calibration(db, user, sv.load(db, oid))
    db.commit()
    return asm.record_out(asm.load_record(db, r.id))


@router.get(P + "/orders/{oid}/calibration")
def calibration(db: DB, user: CurrentUser, oid: int):
    return sv.calibration_out(db, sv.load(db, oid))

"""組立作業指導書與組裝紀錄（P75）。

指導書：工程師與管理員編輯；組裝紀錄：登入即可填寫（現場作業員多半是檢視者帳號），特採放行限工程師以上、重新開啟限管理員。
"""

from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel

from app.deps import DB, Admin, CurrentUser, Editor
from app.services import assembly as asm
from app.services import machines

router = APIRouter(tags=["assembly"])
P = "/api/assembly"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _xlsx(data: bytes, name: str) -> Response:
    from urllib.parse import quote

    return Response(data, media_type=XLSX, headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


class SettingsIn(BaseModel):
    ship_check: str = "warn"
    torque: dict | str | None = None  # P95 扭力表；"default" 還原預設


class WiIn(BaseModel):
    document_id: int
    title: str = ""
    kind: str = "assembly"


class StartIn(BaseModel):
    machine_id: int | None = None
    serial: str = ""
    document_id: int
    kind: str = "assembly"


class EntryIn(BaseModel):
    step_seq: int
    key: str
    value: float | str | None = None
    text: str = ""
    result: str = ""
    note: str = ""
    gauge_id: int | None = None
    override_reason: str = ""


class CompleteIn(BaseModel):
    deviation_note: str = ""


class ReasonIn(BaseModel):
    reason: str = ""


# ---------------------------------------------------------------- 設定


@router.get(f"{P}/settings")
def get_settings(db: DB, user: CurrentUser):
    return asm.get_config(db)


@router.put(f"{P}/settings")
def put_settings(db: DB, user: Admin, body: SettingsIn):
    cfg = asm.save_config(db, body.model_dump(), user)
    db.commit()
    return cfg


# ---------------------------------------------------------------- 指導書


@router.get(f"{P}/instructions")
def list_instructions(db: DB, user: CurrentUser, q: str = "", status: str | None = None, stale: bool = False, kind: str | None = None):
    return asm.search_wi(db, q, status, stale, kind)


@router.post(f"{P}/instructions", status_code=201)
def create_instruction(db: DB, user: Editor, body: WiIn):
    wi = asm.create_wi(db, user, body.document_id, body.title, body.kind)
    db.commit()
    return asm.wi_out(asm.load_wi(db, wi.id))


@router.get(f"{P}/instructions/{{wi_id}}")
def get_instruction(db: DB, user: CurrentUser, wi_id: int):
    return asm.wi_out(asm.load_wi(db, wi_id))


@router.put(f"{P}/instructions/{{wi_id}}")
def update_instruction(db: DB, user: Editor, wi_id: int, body: dict):
    asm.update_wi(db, asm.load_wi(db, wi_id), user, body)
    db.commit()
    db.expire_all()
    return asm.wi_out(asm.load_wi(db, wi_id))


@router.post(f"{P}/instructions/{{wi_id}}/image")
def upload_image(db: DB, user: Editor, wi_id: int, file: Annotated[UploadFile, File()]):
    out = asm.upload_image(db, asm.load_wi(db, wi_id), user, file.file.read())
    db.commit()
    return out


@router.post(f"{P}/instructions/{{wi_id}}/release")
def release_instruction(db: DB, user: Editor, wi_id: int):
    asm.release_wi(db, asm.load_wi(db, wi_id), user)
    db.commit()
    db.expire_all()
    return asm.wi_out(asm.load_wi(db, wi_id))


@router.post(f"{P}/instructions/{{wi_id}}/revise", status_code=201)
def revise_instruction(db: DB, user: Editor, wi_id: int):
    new = asm.revise_wi(db, asm.load_wi(db, wi_id), user)
    db.commit()
    return asm.wi_out(asm.load_wi(db, new.id))


@router.post(f"{P}/instructions/{{wi_id}}/obsolete", status_code=204)
def obsolete_instruction(db: DB, user: Editor, wi_id: int):
    asm.obsolete_wi(db, asm.load_wi(db, wi_id), user)
    db.commit()


# ---------------------------------------------------------------- P95：扭力、用料檢查、PDF、AI 草擬


@router.get(f"{P}/torque")
def torque_table(db: DB, user: CurrentUser, size: str = "", grade: str = ""):
    table = asm.get_config(db)["torque"]
    if size:
        return {"size": asm.T.norm_size(size), "grade": grade, "torque": asm.torque_for(table, size, grade), "tol": table.get("tol")}
    return table


@router.get(f"{P}/torque/compute")
def torque_compute(db: DB, user: CurrentUser, k: float = asm.TORQUE_K, ratio: float = asm.TORQUE_RATIO):
    """依 JIS B 1083 用指定的扭力係數 K 與鎖緊力比例重算整張表（不儲存，由管理員確認後儲存）。"""
    return asm.default_torque(k, ratio, asm.get_config(db)["torque"].get("tol") or asm.TORQUE_TOL)


@router.get(f"{P}/instructions/{{wi_id}}/bom")
def instruction_bom(db: DB, user: CurrentUser, wi_id: int):
    return asm.bom_usage(db, asm.load_wi(db, wi_id))


@router.get(f"{P}/instructions/{{wi_id}}/pdf")
def instruction_pdf(db: DB, user: CurrentUser, wi_id: int):
    from urllib.parse import quote

    from app.services.wi_pdf import wi_pdf

    wi = asm.load_wi(db, wi_id)
    name = f"{wi.number}-{wi.rev} {wi.title}.pdf"
    return Response(wi_pdf(db, wi), media_type="application/pdf",
                    headers={"Content-Disposition": f"inline; filename*=UTF-8''{quote(name)}"})


class AiApplyIn(BaseModel):
    take: dict


@router.get(f"{P}/instructions/{{wi_id}}/ai")
def instruction_ai_current(db: DB, user: Editor, wi_id: int):
    from app.services.ai import wi_ai

    return wi_ai.current(db, user, asm.load_wi(db, wi_id))


@router.post(f"{P}/instructions/{{wi_id}}/ai")
def instruction_ai_generate(db: DB, user: Editor, wi_id: int):
    from app.services.ai import wi_ai

    return wi_ai.generate(db, user, asm.load_wi(db, wi_id))


@router.post(f"{P}/ai-drafts/{{did}}/apply")
def instruction_ai_apply(db: DB, user: Editor, did: int, body: AiApplyIn):
    from app.services.ai import wi_ai

    return wi_ai.apply(db, user, wi_ai.get_draft(db, did), body.take)


@router.post(f"{P}/ai-drafts/{{did}}/dismiss")
def instruction_ai_dismiss(db: DB, user: Editor, did: int):
    from app.services.ai import wi_ai

    return wi_ai.dismiss(db, user, wi_ai.get_draft(db, did))


@router.get("/api/documents/{doc_id}/work-instruction")
def document_instruction(db: DB, user: CurrentUser, doc_id: int, kind: str = "assembly"):
    return asm.for_document(db, doc_id, kind)


# ---------------------------------------------------------------- 組裝紀錄


@router.get(f"{P}/records")
def list_records(db: DB, user: CurrentUser, q: str = "", status: str | None = None, fail: bool = False):
    return asm.search_records(db, q, status, fail)


@router.post(f"{P}/records", status_code=201)
def start_record(db: DB, user: CurrentUser, body: StartIn):
    if body.machine_id:
        mid = body.machine_id
    else:
        m = machines.by_serial(db, body.serial)
        if not m:
            raise HTTPException(404, f"找不到機台序號 {body.serial}")
        mid = m.id
    r = asm.start(db, user, mid, body.document_id, body.kind)
    db.commit()
    return asm.record_out(asm.load_record(db, r.id))


@router.get(f"{P}/records/{{rid}}")
def get_record(db: DB, user: CurrentUser, rid: int):
    return asm.record_out(asm.load_record(db, rid))


def _fresh(db, rid: int) -> dict:
    db.commit()
    db.expire_all()
    return asm.record_out(asm.load_record(db, rid))


@router.post(f"{P}/records/{{rid}}/entries")
def save_entry(db: DB, user: CurrentUser, rid: int, body: EntryIn):
    data = body.model_dump()
    if "gauge_id" not in body.model_fields_set:
        data.pop("gauge_id")
    asm.save_entry(db, asm.load_record(db, rid), user, data)
    return _fresh(db, rid)


@router.post(f"{P}/records/{{rid}}/photos")
def save_photo(db: DB, user: CurrentUser, rid: int, step_seq: Annotated[int, Form()], key: Annotated[str, Form()],
               file: Annotated[UploadFile, File()]):
    asm.save_photo(db, asm.load_record(db, rid), user, step_seq, key, file.file.read())
    return _fresh(db, rid)


@router.post(f"{P}/records/{{rid}}/steps/{{seq}}/done")
def finish_step(db: DB, user: CurrentUser, rid: int, seq: int):
    asm.finish_step(db, asm.load_record(db, rid), user, seq)
    return _fresh(db, rid)


@router.post(f"{P}/records/{{rid}}/complete")
def complete(db: DB, user: CurrentUser, rid: int, body: CompleteIn):
    asm.complete(db, asm.load_record(db, rid), user, body.deviation_note)
    return _fresh(db, rid)


@router.post(f"{P}/records/{{rid}}/reopen")
def reopen(db: DB, user: CurrentUser, rid: int, body: ReasonIn):
    asm.reopen(db, asm.load_record(db, rid), user, body.reason)
    return _fresh(db, rid)


@router.delete(f"{P}/records/{{rid}}", status_code=204)
def delete_record(db: DB, user: CurrentUser, rid: int, reason: str = ""):
    asm.delete_record(db, asm.load_record(db, rid), user, reason)
    db.commit()


@router.get(f"{P}/records/{{rid}}/export.xlsx")
def export_record(db: DB, user: CurrentUser, rid: int):
    r = asm.load_record(db, rid)
    return _xlsx(asm.export_record(r), f"{r.number}_{r.machine.serial}.xlsx")


# ---------------------------------------------------------------- 機台


def _machine(db, serial: str):
    m = machines.by_serial(db, serial)
    if not m:
        raise HTTPException(404, f"找不到機台序號 {serial}")
    return m


@router.get(f"{P}/machines/{{serial}}")
def machine_status(db: DB, user: CurrentUser, serial: str):
    return asm.machine_status(db, _machine(db, serial))


@router.get(f"{P}/machines/{{serial}}/export.xlsx")
def export_machine(db: DB, user: CurrentUser, serial: str):
    m = _machine(db, serial)
    return _xlsx(asm.export_machine(db, m), f"組裝紀錄_{m.serial}.xlsx")


# ---------------------------------------------------------------- 照片


@router.get(P + "/photos/{key:path}")
def photo(db: DB, user: CurrentUser, key: str):
    from app.storage import get_storage

    if not key.startswith("assembly/") or ".." in key or not key.endswith(".jpg"):
        raise HTTPException(404, "找不到這張照片")
    try:
        data = get_storage().read_bytes(key)
    except Exception:  # 本機檔案或 S3 物件不存在
        raise HTTPException(404, "找不到這張照片")
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

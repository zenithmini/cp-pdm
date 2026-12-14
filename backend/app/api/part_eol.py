"""外購件停產與替代料（P46）。"""

from datetime import date

from fastapi import APIRouter
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.common import disposition
from app.deps import DB, Admin, CurrentUser, Editor
from app.services import part_eol as pe

router = APIRouter(tags=["part-eol"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class LifecycleIn(BaseModel):
    lifecycle: str
    eol_notice_date: date | None = None
    last_buy_date: date | None = None
    obsolete_date: date | None = None
    source: str = Field("", max_length=100)
    note: str = Field("", max_length=2000)


class AlternateIn(BaseModel):
    alt_part_id: int
    compatibility: str = "verify"
    note: str = Field("", max_length=1000)
    verified: bool = False


class AlternateUpdate(BaseModel):
    compatibility: str | None = None
    note: str | None = Field(None, max_length=1000)
    verified: bool | None = None


class CaseUpdate(BaseModel):
    status: str | None = None
    decision: str | None = None
    alt_part_id: int | None = None
    last_buy_qty: float | None = None
    owner_id: int | None = None
    due_date: date | None = None
    note: str | None = Field(None, max_length=4000)


class CloseIn(BaseModel):
    note: str = ""


class ReopenIn(BaseModel):
    reason: str = ""


class EcnIn(BaseModel):
    title: str = Field("", max_length=255)
    description: str = ""


class LinkEcnIn(BaseModel):
    ecn_id: int


class SettingsIn(BaseModel):
    remind: bool = True
    remind_days: list[int] = [90, 30]


# ---------------------------------------------------------------- 料號


@router.get("/api/parts/{part_id}/eol")
def part_eol(db: DB, _: CurrentUser, part_id: int):
    return pe.part_detail(db, pe.load_part(db, part_id))


@router.put("/api/parts/{part_id}/lifecycle")
def set_lifecycle(db: DB, user: Editor, part_id: int, body: LifecycleIn):
    p = pe.load_part(db, part_id)
    out = pe.set_lifecycle(db, user, p, lifecycle=body.lifecycle, eol_notice_date=body.eol_notice_date,
                           last_buy_date=body.last_buy_date, obsolete_date=body.obsolete_date, source=body.source, note=body.note)
    db.commit()
    db.expire_all()
    return {**pe.part_detail(db, pe.load_part(db, part_id)), "created_case_id": out["case_id"]}


@router.post("/api/parts/{part_id}/alternates", status_code=201)
def add_alternate(db: DB, user: Editor, part_id: int, body: AlternateIn):
    p = pe.load_part(db, part_id)
    pe.add_alternate(db, user, p, body.alt_part_id, body.compatibility, body.note, body.verified)
    db.commit()
    db.expire_all()
    return pe.part_detail(db, pe.load_part(db, part_id))


@router.put("/api/parts/alternates/{alt_id}")
def update_alternate(db: DB, user: Editor, alt_id: int, body: AlternateUpdate):
    a = pe.load_alternate(db, alt_id)
    pid = a.part_id
    pe.update_alternate(db, user, a, body.model_dump(exclude_unset=True))
    db.commit()
    db.expire_all()
    return pe.part_detail(db, pe.load_part(db, pid))


@router.delete("/api/parts/alternates/{alt_id}")
def delete_alternate(db: DB, user: Editor, alt_id: int):
    a = pe.load_alternate(db, alt_id)
    pid = a.part_id
    pe.delete_alternate(db, user, a)
    db.commit()
    db.expire_all()
    return pe.part_detail(db, pe.load_part(db, pid))


@router.post("/api/parts/{part_id}/eol-case", status_code=201)
def create_case(db: DB, user: Editor, part_id: int):
    c = pe.create_case(db, user, pe.load_part(db, part_id))
    db.commit()
    return _case(db, c.id)


# ---------------------------------------------------------------- 處理案


def _case(db, case_id: int) -> dict:
    db.expire_all()
    return pe.case_out(db, pe.load_case(db, case_id), with_detail=True)


@router.get("/api/eol-cases")
def list_cases(db: DB, _: CurrentUser, status: str | None = None, owner_id: int | None = None, lifecycle: str | None = None,
               ecn_id: int | None = None, part_id: int | None = None, q: str = ""):
    return pe.search_cases(db, status=status, owner_id=owner_id, lifecycle=lifecycle, ecn_id=ecn_id, part_id=part_id, q=q)


@router.get("/api/eol-cases/{case_id}")
def get_case(db: DB, _: CurrentUser, case_id: int):
    return _case(db, case_id)


@router.put("/api/eol-cases/{case_id}")
def update_case(db: DB, user: Editor, case_id: int, body: CaseUpdate):
    pe.update_case(db, user, pe.load_case(db, case_id), body.model_dump(exclude_unset=True))
    db.commit()
    return _case(db, case_id)


@router.post("/api/eol-cases/{case_id}/close")
def close_case(db: DB, user: Editor, case_id: int, body: CloseIn):
    pe.close_case(db, user, pe.load_case(db, case_id), body.note)
    db.commit()
    return _case(db, case_id)


@router.post("/api/eol-cases/{case_id}/reopen")
def reopen_case(db: DB, user: Editor, case_id: int, body: ReopenIn):
    pe.reopen_case(db, user, pe.load_case(db, case_id), body.reason)
    db.commit()
    return _case(db, case_id)


@router.post("/api/eol-cases/{case_id}/ecn", status_code=201)
def create_ecn(db: DB, user: Editor, case_id: int, body: EcnIn):
    ecn = pe.create_ecn(db, user, pe.load_case(db, case_id), body.title, body.description)
    db.commit()
    return {"ecn": {"id": ecn.id, "number": ecn.number}, "case": _case(db, case_id)}


@router.post("/api/eol-cases/{case_id}/ecns")
def link_ecn(db: DB, user: Editor, case_id: int, body: LinkEcnIn):
    pe.link_ecn(db, user, pe.load_case(db, case_id), body.ecn_id)
    db.commit()
    return _case(db, case_id)


@router.delete("/api/eol-cases/{case_id}/ecns/{ecn_id}")
def unlink_ecn(db: DB, user: Editor, case_id: int, ecn_id: int):
    pe.unlink_ecn(db, user, pe.load_case(db, case_id), ecn_id)
    db.commit()
    return _case(db, case_id)


@router.get("/api/eol-cases/{case_id}/impact.xlsx")
def export_case(db: DB, _: CurrentUser, case_id: int):
    c = pe.load_case(db, case_id)
    return Response(pe.export_case(db, c), media_type=XLSX,
                    headers={"Content-Disposition": disposition(f"{c.number}_{c.part.part_number}_影響範圍.xlsx")})


# ---------------------------------------------------------------- 總覽、匯出、設定


@router.get("/api/eol/overview")
def overview(db: DB, _: CurrentUser):
    return pe.overview(db)


@router.get("/api/eol/export.xlsx")
def export_list(db: DB, _: CurrentUser):
    return Response(pe.export_list(db), media_type=XLSX, headers={"Content-Disposition": disposition("停產料號.xlsx")})


@router.get("/api/eol/settings")
def get_settings(db: DB, _: CurrentUser):
    return pe.get_config(db)


@router.put("/api/eol/settings")
def put_settings(db: DB, user: Admin, body: SettingsIn):
    cfg = pe.save_config(db, body.model_dump(), user)
    db.commit()
    return cfg

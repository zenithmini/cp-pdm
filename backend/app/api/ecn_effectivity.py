"""ECN 生效點與庫存處置（P44）。"""

from datetime import date, timedelta

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.common import disposition
from app.deps import DB, Admin, CurrentUser
from app.services import ecn_effectivity as ef

router = APIRouter(prefix="/api/changes", tags=["ecn-effectivity"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
Num = float | str | None


class EffectivityIn(BaseModel):
    effectivity: str = "immediate"
    effective_date: date | None = None
    effective_serial: str = Field("", max_length=64)
    effectivity_note: str = ""


class DispositionIn(BaseModel):
    location: str | None = None
    action: str | None = None
    qty: Num = None
    unit_cost: Num = None
    extra_cost: Num = None
    owner_id: int | None = None
    due_date: date | None = None
    note: str | None = None


class DoneIn(BaseModel):
    done: bool = True


class SettingsIn(BaseModel):
    require_before_execute: bool = False
    remind_overdue: bool = True


def _summary(db, ecn_id: int, user):
    db.expire_all()
    return ef.summary(db, ef.load_ecn(db, ecn_id), user)


@router.get("/effectivity/settings")
def get_settings(db: DB, _: CurrentUser):
    return ef.get_config(db)


@router.put("/effectivity/settings")
def put_settings(db: DB, user: Admin, body: SettingsIn):
    cfg = ef.save_config(db, body.model_dump(), user)
    db.commit()
    return cfg


@router.get("/ecn/{ecn_id}/effectivity")
def get_effectivity(db: DB, user: CurrentUser, ecn_id: int):
    return ef.summary(db, ef.load_ecn(db, ecn_id), user)


@router.put("/ecn/{ecn_id}/items/{item_id}/effectivity")
def put_effectivity(db: DB, user: CurrentUser, ecn_id: int, item_id: int, body: EffectivityIn):
    ecn = ef.load_ecn(db, ecn_id)
    ef.set_effectivity(db, ecn, ef.load_item(db, ecn, item_id), user, body.model_dump())
    db.commit()
    return _summary(db, ecn_id, user)


@router.post("/ecn/{ecn_id}/items/{item_id}/effective")
def mark_effective(db: DB, user: CurrentUser, ecn_id: int, item_id: int):
    ecn = ef.load_ecn(db, ecn_id)
    ef.mark_effective(db, ecn, ef.load_item(db, ecn, item_id), user)
    db.commit()
    return _summary(db, ecn_id, user)


@router.post("/ecn/{ecn_id}/items/{item_id}/dispositions", status_code=201)
def add_disposition(db: DB, user: CurrentUser, ecn_id: int, item_id: int, body: DispositionIn):
    ecn = ef.load_ecn(db, ecn_id)
    ef.add_disposition(db, ecn, ef.load_item(db, ecn, item_id), user, body.model_dump())
    db.commit()
    return _summary(db, ecn_id, user)


@router.put("/ecn/dispositions/{did}")
def update_disposition(db: DB, user: CurrentUser, did: int, body: DispositionIn):
    d = ef.load_disposition(db, did)
    ecn_id = d.ecn_item.ecn_id
    ef.update_disposition(db, d, user, body.model_dump(exclude_unset=True))
    db.commit()
    return _summary(db, ecn_id, user)


@router.delete("/ecn/dispositions/{did}")
def delete_disposition(db: DB, user: CurrentUser, did: int):
    d = ef.load_disposition(db, did)
    ecn_id = d.ecn_item.ecn_id
    ef.delete_disposition(db, d, user)
    db.commit()
    return _summary(db, ecn_id, user)


@router.post("/ecn/dispositions/{did}/done")
def done(db: DB, user: CurrentUser, did: int, body: DoneIn):
    d = ef.load_disposition(db, did)
    ecn_id = d.ecn_item.ecn_id
    ef.set_done(db, d, user, body.done)
    db.commit()
    return _summary(db, ecn_id, user)


@router.get("/ecn/{ecn_id}/disposition.xlsx")
def export_ecn(db: DB, _: CurrentUser, ecn_id: int):
    ecn = ef.load_ecn(db, ecn_id)
    return Response(ef.export_ecn(db, ecn), media_type=XLSX,
                    headers={"Content-Disposition": disposition(f"{ecn.number}_生效與處置.xlsx")})


def _range(start: date | None, end: date | None) -> tuple[date, date]:
    end = end or ef.today()
    start = start or (end.replace(day=1) - timedelta(days=150)).replace(day=1)
    if start > end:
        raise HTTPException(422, "起日不能晚於迄日")
    if (end - start).days > 366 * 5:
        raise HTTPException(422, "期間最長 5 年")
    return start, end


@router.get("/dispositions/report")
def report(db: DB, _: CurrentUser, start: date | None = None, end: date | None = None):
    return ef.report(db, *_range(start, end))


@router.get("/dispositions/report.xlsx")
def report_xlsx(db: DB, _: CurrentUser, start: date | None = None, end: date | None = None):
    s, e = _range(start, end)
    return Response(ef.export_report(ef.report(db, s, e)), media_type=XLSX,
                    headers={"Content-Disposition": disposition(f"ECN處置與成本_{s}_{e}.xlsx")})


@router.get("/dispositions/mine")
def mine(db: DB, user: CurrentUser):
    return {"items": ef.mine(db, user)}

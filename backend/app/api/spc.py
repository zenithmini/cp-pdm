"""量測統計與製程能力 SPC（P80）。"""

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, Response, UploadFile
from pydantic import BaseModel

from app.api.common import disposition
from app.deps import DB, Admin, CurrentUser
from app.services import spc
from app.services.versioning import VersioningError

router = APIRouter(tags=["spc"])
P = "/api/spc"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class SettingsIn(BaseModel):
    group_id: int | None = None
    cpk_target: float = 1.33
    min_points: int = 20
    rules: list[str] = list(spc.RULES)
    weekly_digest: bool = True


class NoteIn(BaseModel):
    note: str = ""


class ExcludeIn(BaseModel):
    key: str
    reason: str = ""


class KeyIn(BaseModel):
    key: str


class StatusIn(BaseModel):
    status: str


class PointIn(BaseModel):
    measured_on: str | None = None
    label: str = ""
    values: list[Any] = []
    note: str = ""


def _filters(since: date | None, until: date | None, supplier: str, gauge_id: int | None) -> dict:
    return {"since": since, "until": until, "supplier": supplier or "", "gauge_id": gauge_id}


def _fresh(db, cid: int, user):
    db.commit()
    db.expire_all()
    return spc.detail(db, spc.load(db, cid), user)


@router.get(P + "/settings")
def get_settings(db: DB, user: CurrentUser):
    return spc.settings_out(db)


@router.put(P + "/settings")
def put_settings(db: DB, user: Admin, body: SettingsIn):
    spc.save_config(db, body.model_dump(), user)
    db.commit()
    return spc.settings_out(db)


@router.get(P + "/meta")
def meta(db: DB, user: CurrentUser):
    return {"sources": spc.SOURCES, "status": spc.STATUS, "alarm_status": spc.ALARM_STATUS, "rules": spc.RULES,
            "inspection_kinds": spc.INSPECTION_KINDS, "assembly_kinds": spc.ASSEMBLY_KINDS}


@router.get(P)
def list_chars(db: DB, user: CurrentUser, source: str | None = None, status: str | None = None, alarm: bool = False, low: bool = False,
               owner_id: int | None = None, q: str = "", document_id: int | None = None):
    return spc.search(db, source=source or None, status=status or None, alarm=alarm, low=low, owner_id=owner_id, q=q,
                      document_id=document_id)


@router.post(P)
def create(db: DB, user: CurrentUser, body: dict):
    c = spc.create(db, user, body)
    db.commit()
    return {"id": c.id, "number": c.number}


@router.get(P + "/suggestions")
def suggestions(db: DB, user: CurrentUser):
    return spc.suggestions(db)


@router.get(P + "/alarms")
def alarms(db: DB, user: CurrentUser, status: str | None = None, mine: bool = False):
    return spc.list_alarms(db, status=status or None, mine=user if mine else None)


@router.post(P + "/alarms/{aid}/ack")
def ack(db: DB, user: CurrentUser, aid: int, body: NoteIn):
    a = spc.acknowledge(db, user, spc.load_alarm(db, aid), body.note)
    db.commit()
    return spc.alarm_out(spc.load_alarm(db, a.id))


@router.post(P + "/alarms/{aid}/close")
def close(db: DB, user: CurrentUser, aid: int, body: NoteIn):
    a = spc.close_alarm(db, user, spc.load_alarm(db, aid), body.note)
    db.commit()
    return spc.alarm_out(spc.load_alarm(db, a.id))


@router.get(P + "/vendors")
def vendors(db: DB, user: CurrentUser):
    return spc.vendor_capability(db)


@router.get(P + "/by-document/{doc_id}")
def by_document(db: DB, user: CurrentUser, doc_id: int):
    return spc.by_document(db, doc_id)


@router.get(P + "/{cid}")
def detail(db: DB, user: CurrentUser, cid: int, since: date | None = None, until: date | None = None, supplier: str = "",
           gauge_id: int | None = None):
    return spc.detail(db, spc.load(db, cid), user, **_filters(since, until, supplier, gauge_id))


@router.patch(P + "/{cid}")
def update(db: DB, user: CurrentUser, cid: int, body: dict):
    spc.update(db, user, spc.load(db, cid), body)
    return _fresh(db, cid, user)


@router.delete(P + "/{cid}")
def delete(db: DB, user: CurrentUser, cid: int):
    spc.delete(db, user, spc.load(db, cid))
    db.commit()
    return {"ok": True}


@router.post(P + "/{cid}/status")
def set_status(db: DB, user: CurrentUser, cid: int, body: StatusIn):
    spc.set_status(db, user, spc.load(db, cid), body.status)
    return _fresh(db, cid, user)


@router.post(P + "/{cid}/freeze")
def freeze(db: DB, user: CurrentUser, cid: int):
    spc.freeze(db, user, spc.load(db, cid))
    return _fresh(db, cid, user)


@router.post(P + "/{cid}/recalc")
def recalc(db: DB, user: CurrentUser, cid: int):
    spc.unfreeze(db, user, spc.load(db, cid))
    return _fresh(db, cid, user)


@router.post(P + "/{cid}/exclude")
def exclude(db: DB, user: CurrentUser, cid: int, body: ExcludeIn):
    spc.exclude(db, user, spc.load(db, cid), body.key, body.reason)
    return _fresh(db, cid, user)


@router.post(P + "/{cid}/include")
def include(db: DB, user: CurrentUser, cid: int, body: KeyIn):
    spc.include(db, user, spc.load(db, cid), body.key)
    return _fresh(db, cid, user)


@router.post(P + "/{cid}/evaluate")
def evaluate(db: DB, user: CurrentUser, cid: int):
    if user.role.value not in ("admin", "engineer"):
        raise VersioningError(403, "只有工程師與管理員可以重新判異")
    new = spc.evaluate(db, spc.load(db, cid))
    db.commit()
    return {"new": len(new)}


@router.post(P + "/{cid}/points")
def add_point(db: DB, user: CurrentUser, cid: int, body: PointIn):
    spc.add_point(db, user, spc.load(db, cid), body.model_dump())
    return _fresh(db, cid, user)


@router.delete(P + "/{cid}/points/{pid}")
def delete_point(db: DB, user: CurrentUser, cid: int, pid: int):
    spc.delete_point(db, user, spc.load(db, cid), pid)
    return _fresh(db, cid, user)


@router.post(P + "/{cid}/import")
async def import_xlsx(db: DB, user: CurrentUser, cid: int, file: Annotated[UploadFile, File()], apply: Annotated[bool, Form()] = False):
    data = await file.read()
    r = spc.import_excel(db, user, spc.load(db, cid), data, apply=apply)
    if apply:
        db.commit()
    else:
        db.rollback()
    return r


@router.get(P + "/{cid}/export.xlsx")
def export(db: DB, user: CurrentUser, cid: int, since: date | None = None, until: date | None = None, supplier: str = "",
           gauge_id: int | None = None):
    c = spc.load(db, cid)
    return Response(spc.export_excel(db, c, **_filters(since, until, supplier, gauge_id)), media_type=XLSX,
                    headers={"Content-Disposition": disposition(f"SPC_{c.number}_{spc.today().isoformat()}.xlsx", False)})


@router.get(P + "/{cid}/report.pdf")
def report(db: DB, user: CurrentUser, cid: int, since: date | None = None, until: date | None = None, supplier: str = "",
           gauge_id: int | None = None):
    c = spc.load(db, cid)
    return Response(spc.report_pdf(db, c, **_filters(since, until, supplier, gauge_id)), media_type="application/pdf",
                    headers={"Content-Disposition": disposition(f"SPC報告_{c.number}.pdf", True)})

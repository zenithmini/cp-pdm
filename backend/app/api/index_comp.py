"""分度補償表產生（P98）。"""

from typing import Any

from fastapi import APIRouter
from fastapi.responses import Response
from pydantic import BaseModel

from app.api.common import disposition
from app.deps import DB, CurrentUser, Editor
from app.services import index_comp as ic
from app.services import precision

router = APIRouter(prefix="/api/index-comp", tags=["index-comp"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class CompIn(BaseModel):
    test_id: int
    item_id: int | None = None
    controller: str = "fanuc"
    settings: dict[str, Any] = {}
    note: str = ""


class ReasonIn(BaseModel):
    reason: str = ""


@router.get("/meta")
def meta(_: CurrentUser):
    return {"controllers": ic.CONTROLLERS, "status": ic.STATUS, "default_axis": ic.DEFAULT_AXIS, "fanuc_limits": list(ic.FANUC_LIMITS)}


@router.post("/preview")
def preview(db: DB, _: CurrentUser, body: CompIn):
    return ic.preview(db, body.test_id, body.item_id, body.controller, body.settings)


@router.post("", status_code=201)
def create(db: DB, user: Editor, body: CompIn):
    j = ic.create(db, user, body.model_dump())
    db.commit()
    return ic.job_out(db, ic.load(db, j.id), user)


@router.get("")
def list_jobs(db: DB, _: CurrentUser, machine_id: int | None = None, status: str = ""):
    return {"items": [ic.brief(j) for j in ic.search(db, machine_id, status)], "status": ic.STATUS}


@router.get("/{jid}")
def get_job(db: DB, user: CurrentUser, jid: int):
    return ic.job_out(db, ic.load(db, jid), user)


@router.post("/{jid}/write")
def write(db: DB, user: Editor, jid: int):
    ic.write(db, user, ic.load(db, jid))
    db.commit()
    db.expire_all()
    return ic.job_out(db, ic.load(db, jid), user)


@router.post("/{jid}/verify", status_code=201)
def verify(db: DB, user: Editor, jid: int):
    t = ic.create_verify(db, user, ic.load(db, jid))
    db.commit()
    return precision.test_out(db, precision.load(db, t.id), user)


@router.post("/{jid}/cancel")
def cancel(db: DB, user: Editor, jid: int, body: ReasonIn):
    ic.cancel(db, user, ic.load(db, jid), body.reason)
    db.commit()
    db.expire_all()
    return ic.job_out(db, ic.load(db, jid), user)


@router.get("/{jid}/file")
def file(db: DB, _: CurrentUser, jid: int, name: str = ""):
    j = ic.load(db, jid)
    files = ic.outputs(j)["files"]
    f = next((x for x in files if x["name"] == name), files[0])
    return Response(f["text"].encode("utf-8"), media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition": disposition(f"{j.machine.serial}_{f['name']}")})


@router.get("/{jid}/export.xlsx")
def export(db: DB, _: CurrentUser, jid: int):
    j = ic.load(db, jid)
    return Response(ic.export_xlsx(j), media_type=XLSX, headers={"Content-Disposition": disposition(f"{j.number}.xlsx")})


@router.get("/{jid}/pdf")
def pdf(db: DB, _: CurrentUser, jid: int):
    j = ic.load(db, jid)
    return Response(ic.report_pdf(db, j), media_type="application/pdf",
                    headers={"Content-Disposition": disposition(f"{j.machine.serial}_{j.number}.pdf")})

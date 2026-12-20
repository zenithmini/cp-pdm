"""全面上線（P72）：其他機種匯入計畫、NAS 改唯讀、主管線上簽核。"""

from datetime import datetime

from fastapi import APIRouter
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.common import disposition
from app.deps import DB, Admin, CurrentUser
from app.services import rollout as ro

router = APIRouter(prefix="/api/rollout", tags=["rollout"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class PlanIn(BaseModel):
    name: str | None = Field(None, max_length=200)
    source_path: str | None = None
    est_files: int | None = None
    owner_id: int | None = None
    due_on: str | None = None
    note: str | None = None
    sort: int | None = None
    active: bool | None = None
    batch_id: int | None = None


class PlansIn(BaseModel):
    items: list[PlanIn]


class CutoverIn(BaseModel):
    date: str | None = None
    message: str | None = None


class FolderIn(BaseModel):
    folder: str


class SignerIn(BaseModel):
    user_id: int
    role_label: str = ""


class SignoffIn(BaseModel):
    title: str = ""
    go_live_on: str | None = None
    note: str = ""
    signers: list[SignerIn] = []


class SignIn(BaseModel):
    decision: str
    comment: str = ""


def _batch(b):
    return {"id": b.id, "name": b.name, "status": b.status}


# ---------------------------------------------------------------- 匯入計畫


@router.get("/plans")
def plans(db: DB, admin: Admin):
    return ro.plans(db, admin)


@router.post("/plans/scan")
def scan_plans(db: DB, admin: Admin):
    return ro.suggest(db, admin)


@router.post("/plans", status_code=201)
def create_plans(db: DB, admin: Admin, body: PlansIn):
    rows = ro.create_plans(db, admin, [i.model_dump(exclude_unset=True) for i in body.items])
    db.commit()
    return [ro.plan_out(p) for p in rows]


@router.post("/plans/record-go-live")
def record_plans(db: DB, admin: Admin):
    r = ro.record_plans_go_live(db, admin)
    db.commit()
    return r


@router.get("/plans.xlsx")
def plans_xlsx(db: DB, admin: Admin):
    data = ro.plans_xlsx(db, admin)
    return Response(data, media_type=XLSX, headers={"Content-Disposition": disposition(f"舊圖匯入計畫_{datetime.now().strftime('%Y%m%d')}.xlsx")})


@router.put("/plans/{pid}")
def update_plan(db: DB, admin: Admin, pid: int, body: PlanIn):
    p = ro.update_plan(db, admin, pid, body.model_dump(exclude_unset=True))
    db.commit()
    db.refresh(p)
    return ro.plan_out(p)


@router.delete("/plans/{pid}", status_code=204)
def delete_plan(db: DB, admin: Admin, pid: int):
    ro.delete_plan(db, admin, pid)
    db.commit()


@router.post("/plans/{pid}/batch")
def plan_batch(db: DB, admin: Admin, pid: int):
    b = ro.plan_batch(db, admin, pid)
    db.commit()
    return _batch(b)


# ---------------------------------------------------------------- NAS 唯讀


@router.get("/nas")
def nas(db: DB, admin: Admin):
    return ro.nas(db, admin)


@router.put("/nas/cutover")
def cutover(db: DB, admin: Admin, body: CutoverIn):
    ro.set_cutover(db, admin, body.model_dump(exclude_unset=True))
    db.commit()
    return ro.nas(db, admin)


@router.post("/nas/announce")
def announce(db: DB, admin: Admin):
    r = ro.announce(db, admin)
    db.commit()
    return r


@router.post("/nas/scan")
def scan(db: DB, admin: Admin):
    s = ro.scan(db, "manual", admin)
    db.commit()
    return ro.scan_out(s)


@router.post("/nas/import")
def nas_import(db: DB, admin: Admin, body: FolderIn):
    b = ro.nas_import(db, admin, body.folder)
    db.commit()
    return _batch(b)


@router.post("/nas/record-go-live")
def record_nas(db: DB, admin: Admin):
    r = ro.record_nas_go_live(db, admin)
    db.commit()
    return r


# ---------------------------------------------------------------- 主管簽核


@router.get("/signoffs")
def signoffs(db: DB, user: CurrentUser):
    return ro.signoffs(db, user)


@router.post("/signoffs", status_code=201)
def create_signoff(db: DB, admin: Admin, body: SignoffIn):
    so = ro.create_signoff(db, admin, body.model_dump())
    db.commit()
    return ro.signoff_out(ro.get_signoff(db, admin, so.id), admin)


@router.get("/signoffs/{sid}")
def signoff(db: DB, user: CurrentUser, sid: int):
    return ro.signoff_out(ro.get_signoff(db, user, sid), user)


@router.get("/signoffs/{sid}/report.xlsx")
def signoff_report(db: DB, user: CurrentUser, sid: int):
    so, data = ro.report(db, user, sid)
    return Response(data, media_type=XLSX, headers={"Content-Disposition": disposition(f"上線驗收報告_簽核{so.id}.xlsx")})


@router.post("/signoffs/{sid}/sign")
def sign(db: DB, user: CurrentUser, sid: int, body: SignIn):
    so = ro.sign(db, user, sid, body.decision, body.comment)
    db.commit()
    return ro.signoff_out(ro.get_signoff(db, user, so.id), user)


@router.post("/signoffs/{sid}/cancel")
def cancel(db: DB, admin: Admin, sid: int):
    so = ro.cancel_signoff(db, admin, sid)
    db.commit()
    return ro.signoff_out(so, admin)



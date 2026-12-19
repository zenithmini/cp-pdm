"""帳號權限檢查（P70）：權限總覽與匯出、異常檢查、審核流程試算、離職交接。全部限管理員。"""

from datetime import datetime

from fastapi import APIRouter
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.common import disposition
from app.deps import DB, Admin
from app.services import access_review as ar

router = APIRouter(prefix="/api/access-review", tags=["access-review"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@router.get("/overview")
def overview(db: DB, admin: Admin, department: str | None = None, role: str | None = None, status: str | None = None):
    return ar.overview(db, admin, department, role, status)


@router.get("/overview.xlsx")
def overview_xlsx(db: DB, admin: Admin):
    data = ar.overview_xlsx(db, admin)
    name = f"帳號權限表_{datetime.now().strftime('%Y%m%d')}.xlsx"
    return Response(data, media_type=XLSX, headers={"Content-Disposition": disposition(name)})


@router.get("/checks")
def checks(db: DB, admin: Admin):
    items = ar.run_checks(db)
    return {"items": items, **ar.check_summary(items)}


@router.post("/checks/record")
def record(db: DB, admin: Admin):
    return ar.record_checks(db, admin)


class SimulateIn(BaseModel):
    kind: str = "release"
    doc_type: str | None = None
    project_id: int | None = None
    submitter_id: int
    attributes: dict[str, str] | None = None


@router.post("/simulate")
def simulate(db: DB, admin: Admin, body: SimulateIn):
    return ar.simulate(db, admin, body.kind, body.doc_type, body.project_id, body.submitter_id, body.attributes)


@router.get("/handover/{uid}")
def handover(db: DB, admin: Admin, uid: int):
    return ar.handover(db, admin, uid)


class HandoverIn(BaseModel):
    successor_id: int
    categories: list[str] = Field(default_factory=list)
    replace_in_groups: bool = False
    delegate_reviews: bool = False
    disable: bool = False


@router.post("/handover/{uid}")
def do_handover(db: DB, admin: Admin, uid: int, body: HandoverIn):
    return ar.do_handover(db, admin, uid, body.successor_id, body.categories, body.replace_in_groups, body.delegate_reviews, body.disable)

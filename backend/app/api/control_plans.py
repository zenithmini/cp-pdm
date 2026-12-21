"""管制計畫（P81）。檢視：登入即可；編輯、發行、開新版、確認沿用：工程師以上。"""

from fastapi import APIRouter, Response
from pydantic import BaseModel

from app.api.common import disposition
from app.deps import DB, CurrentUser, Editor
from app.services import control_plans as cp

router = APIRouter(tags=["control-plans"])
P = "/api/control-plans"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class CreateIn(BaseModel):
    document_id: int
    title: str = ""
    phase: str = "production"
    fmea_id: int | None = None


class KeepIn(BaseModel):
    note: str = ""


@router.get(P)
def list_plans(db: DB, user: CurrentUser, q: str = "", status: str | None = None, needs_review: bool = False, gaps: bool = False,
               cc: bool = False, document_id: int | None = None):
    return {"items": cp.search(db, q=q, status=status, needs_review=needs_review, gaps=gaps, cc=cc, document_id=document_id),
            "phases": cp.PHASES, "sources": cp.SOURCES}


@router.post(P, status_code=201)
def create(db: DB, user: Editor, body: CreateIn):
    p = cp.create(db, user, body.document_id, body.model_dump())
    db.commit()
    return cp.plan_out(db, cp.load(db, p.id), user)


@router.get("/api/documents/{doc_id}/control-plan")
def document_plan(db: DB, user: CurrentUser, doc_id: int):
    return cp.for_document(db, doc_id, user)


@router.get(P + "/candidates")
def candidates(db: DB, user: CurrentUser, document_id: int, plan_id: int | None = None):
    return cp.candidates(db, document_id, plan_id)


@router.get(P + "/by-fmea/{fmea_id}")
def by_fmea(db: DB, user: CurrentUser, fmea_id: int):
    return {str(k): v for k, v in cp.for_fmea(db, fmea_id).items()}


@router.get(P + "/special/{doc_id}")
def special(db: DB, user: CurrentUser, doc_id: int):
    return cp.special_map(db, doc_id)


@router.get(P + "/{pid}")
def get_plan(db: DB, user: CurrentUser, pid: int):
    return cp.plan_out(db, cp.load(db, pid), user)


@router.put(P + "/{pid}")
def update(db: DB, user: Editor, pid: int, body: dict):
    cp.update(db, cp.load(db, pid), user, body)
    db.commit()
    return cp.plan_out(db, cp.load(db, pid), user)


@router.post(P + "/{pid}/release")
def release(db: DB, user: Editor, pid: int):
    cp.release(db, cp.load(db, pid), user)
    db.commit()
    return cp.plan_out(db, cp.load(db, pid), user)


@router.post(P + "/{pid}/revise", status_code=201)
def revise(db: DB, user: Editor, pid: int):
    new = cp.revise(db, cp.load(db, pid), user)
    db.commit()
    return cp.plan_out(db, cp.load(db, new.id), user)


@router.post(P + "/{pid}/keep")
def keep(db: DB, user: Editor, pid: int, body: KeepIn):
    cp.confirm_keep(db, cp.load(db, pid), user, body.note)
    db.commit()
    return cp.plan_out(db, cp.load(db, pid), user)


@router.post(P + "/{pid}/obsolete", status_code=204)
def obsolete(db: DB, user: Editor, pid: int):
    cp.obsolete(db, cp.load(db, pid), user)
    db.commit()
    return Response(status_code=204)


@router.get(P + "/{pid}/export.xlsx")
def export_xlsx(db: DB, user: CurrentUser, pid: int):
    p = cp.load(db, pid)
    return Response(cp.export_excel(p), media_type=XLSX,
                    headers={"Content-Disposition": disposition(f"管制計畫_{p.number}_第{p.rev}版.xlsx", False)})


@router.get(P + "/{pid}/report.pdf")
def report_pdf(db: DB, user: CurrentUser, pid: int):
    p = cp.load(db, pid)
    return Response(cp.report_pdf(p), media_type="application/pdf",
                    headers={"Content-Disposition": disposition(f"管制計畫_{p.number}_第{p.rev}版.pdf", True)})

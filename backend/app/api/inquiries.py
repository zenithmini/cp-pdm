"""P93 客戶詢價技術評估 API。"""

from datetime import date

from fastapi import APIRouter
from fastapi.responses import Response
from pydantic import BaseModel

from app.api.common import disposition
from app.deps import DB, CurrentUser
from app.services import inquiries as iq

router = APIRouter(prefix="/api/inquiries", tags=["inquiries"])
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class SettingsIn(BaseModel):
    margin_tight: int = 10
    remind_days: int = 2
    assignee_ids: list[int] = []


class InquiryIn(BaseModel):
    title: str | None = None
    customer: str | None = None
    contact: str | None = None
    product_type: str | None = None
    application: str | None = None
    quantity: int | None = None
    reply_due: date | None = None
    notes: str | None = None
    items: list[dict] | None = None
    assignee_id: int | None = None
    document_ids: list[int] | None = None


class EvaluationIn(BaseModel):
    verdict: str | None = None
    pack_id: int | None = None
    summary: str | None = None
    risks: list[str] | None = None
    questions: list[str] | None = None
    reply: str | None = None
    internal_note: str | None = None


class ConvertIn(BaseModel):
    code: str
    name: str
    pack_id: int | None = None
    make_estimate: bool = False


class ReasonIn(BaseModel):
    reason: str = ""


class ApplyIn(BaseModel):
    fields: list[str]
    edits: dict | None = None


def _data(body: BaseModel) -> dict:
    d = body.model_dump(exclude_unset=True)
    if "reply_due" in d and d["reply_due"] is not None:
        d["reply_due"] = d["reply_due"].isoformat()
    return d


@router.get("/settings")
def get_settings(db: DB, user: CurrentUser):
    return iq.settings_out(db)


@router.put("/settings")
def put_settings(db: DB, user: CurrentUser, body: SettingsIn):
    return iq.save_config(db, user, body.model_dump())


@router.get("/assignees")
def get_assignees(db: DB, user: CurrentUser):
    return iq.assignees(db)


@router.get("/spec-keys")
def spec_keys(user: CurrentUser):
    return {"keys": iq.spec_keys(), "product_types": iq.PRODUCT_TYPES, "status": iq.STATUS, "verdict": iq.VERDICT}


@router.get("")
def list_inquiries(db: DB, user: CurrentUser, status: str = "", q: str = "", tab: str = ""):
    return iq.search(db, user, status, q, tab)


@router.get("/stats")
def get_stats(db: DB, user: CurrentUser):
    return iq.stats(db, user)


@router.get("/export.xlsx")
def export(db: DB, user: CurrentUser):
    return Response(iq.export_xlsx(db, user), media_type=XLSX, headers={"Content-Disposition": disposition("客戶詢價.xlsx")})


@router.post("", status_code=201)
def create(db: DB, user: CurrentUser, body: InquiryIn):
    inq = iq.create(db, user, _data(body))
    return iq.out(db, inq, user, detail=True)


@router.get("/{iid}")
def get_one(db: DB, user: CurrentUser, iid: int):
    return iq.out(db, iq.get(db, iid, user), user, detail=True)


@router.put("/{iid}")
def update(db: DB, user: CurrentUser, iid: int, body: InquiryIn):
    inq = iq.update(db, user, iq.get(db, iid, user), _data(body))
    return iq.out(db, inq, user, detail=True)


@router.delete("/{iid}", status_code=204)
def delete(db: DB, user: CurrentUser, iid: int):
    iq.delete(db, user, iq.get(db, iid, user))


@router.get("/{iid}/match")
def match(db: DB, user: CurrentUser, iid: int):
    return iq.match(db, user, iq.get(db, iid, user))


@router.post("/{iid}/submit")
def submit(db: DB, user: CurrentUser, iid: int):
    return iq.out(db, iq.submit(db, user, iq.get(db, iid, user)), user, detail=True)


@router.put("/{iid}/evaluation")
def evaluation(db: DB, user: CurrentUser, iid: int, body: EvaluationIn):
    return iq.out(db, iq.save_evaluation(db, user, iq.get(db, iid, user), body.model_dump(exclude_unset=True)), user, detail=True)


@router.post("/{iid}/reply")
def reply(db: DB, user: CurrentUser, iid: int):
    return iq.out(db, iq.reply(db, user, iq.get(db, iid, user)), user, detail=True)


@router.post("/{iid}/convert")
def convert(db: DB, user: CurrentUser, iid: int, body: ConvertIn):
    return iq.out(db, iq.convert(db, user, iq.get(db, iid, user), body.model_dump()), user, detail=True)


@router.post("/{iid}/lost")
def lost(db: DB, user: CurrentUser, iid: int, body: ReasonIn):
    return iq.out(db, iq.mark_lost(db, user, iq.get(db, iid, user), body.reason), user, detail=True)


@router.post("/{iid}/cancel")
def cancel(db: DB, user: CurrentUser, iid: int):
    return iq.out(db, iq.cancel(db, user, iq.get(db, iid, user)), user, detail=True)


@router.post("/{iid}/reopen")
def reopen(db: DB, user: CurrentUser, iid: int):
    return iq.out(db, iq.reopen(db, user, iq.get(db, iid, user)), user, detail=True)


@router.get("/{iid}/report.pdf")
def report(db: DB, user: CurrentUser, iid: int):
    inq = iq.get(db, iid, user)
    return Response(iq.export_pdf(db, user, inq), media_type="application/pdf",
                    headers={"Content-Disposition": disposition(f"技術評估書_{inq.number}.pdf")})


# ---------------------------------------------------------------- AI 草擬


@router.get("/{iid}/ai")
def ai_current(db: DB, user: CurrentUser, iid: int):
    from app.services.ai import inquiry_ai

    return inquiry_ai.current(db, user, iq.get(db, iid, user))


@router.post("/{iid}/ai")
def ai_generate(db: DB, user: CurrentUser, iid: int):
    from app.services.ai import inquiry_ai

    return inquiry_ai.generate(db, user, iq.get(db, iid, user))


@router.post("/ai/{did}/apply")
def ai_apply(db: DB, user: CurrentUser, did: int, body: ApplyIn):
    from app.services.ai import inquiry_ai

    return inquiry_ai.apply(db, user, inquiry_ai.get_draft(db, did), body.fields, body.edits)


@router.post("/ai/{did}/dismiss")
def ai_dismiss(db: DB, user: CurrentUser, did: int):
    from app.services.ai import inquiry_ai

    return inquiry_ai.dismiss(db, user, inquiry_ai.get_draft(db, did))

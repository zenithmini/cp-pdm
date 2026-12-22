"""設計階段閘門（P57）。"""

from fastapi import APIRouter, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.common import disposition
from app.deps import DB, Admin, CurrentUser, Editor
from app.models import Document
from app.services import gates

router = APIRouter(prefix="/api", tags=["gates"])
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class ConfigIn(BaseModel):
    enabled: bool = True
    on_submit: str = "warn"
    remind_days: int = 3


class TemplateIn(BaseModel):
    name: str = Field(..., max_length=100)
    description: str = ""
    stages: list[dict] = []
    is_default: bool = False
    is_active: bool = True


class SettingIn(BaseModel):
    template_id: int | None = None
    approver_ids: list[int] = []
    cost_target: float | None = None


class ManualIn(BaseModel):
    text: str
    done: bool


class RequestIn(BaseModel):
    note: str = Field("", max_length=500)


class DecideIn(BaseModel):
    decision: str
    comment: str = Field("", max_length=2000)
    conditions: list[dict] = []


class ConditionIn(BaseModel):
    done: bool


class ReasonIn(BaseModel):
    reason: str = Field("", max_length=1000)


@router.get("/gates/config")
def get_config(db: DB, _: CurrentUser):
    return gates.get_config(db)


@router.put("/gates/config")
def save_config(db: DB, user: Admin, body: ConfigIn):
    cfg = gates.save_config(db, body.model_dump(), user)
    db.commit()
    return cfg


@router.get("/gates/checks")
def check_types(_: CurrentUser):
    return [{"type": k, **v} for k, v in gates.CHECKS.items()]


@router.get("/gates/templates")
def list_templates(db: DB, _: CurrentUser, active: bool = False):
    return [gates.template_out(t, db) for t in gates.templates(db, active)]


@router.post("/gates/templates", status_code=201)
def create_template(db: DB, user: Admin, body: TemplateIn):
    t = gates.save_template(db, user, body.model_dump())
    db.commit()
    return gates.template_out(t, db)


@router.put("/gates/templates/{tid}")
def update_template(db: DB, user: Admin, tid: int, body: TemplateIn):
    t = gates.save_template(db, user, body.model_dump(), gates.load_template(db, tid))
    db.commit()
    return gates.template_out(t, db)


@router.delete("/gates/templates/{tid}", status_code=204)
def delete_template(db: DB, user: Admin, tid: int):
    gates.delete_template(db, user, gates.load_template(db, tid))
    db.commit()


@router.get("/gates/overview")
def overview(db: DB, user: CurrentUser, mine: bool = False, overdue: bool = False):
    return gates.overview(db, user, mine, overdue)


@router.get("/gates/precheck")
def precheck(db: DB, _: CurrentUser, document_ids: list[int] = Query(default=[])):
    docs = [d for d in (db.get(Document, i) for i in document_ids) if d is not None]
    return gates.precheck(db, docs)


@router.get("/projects/{pid}/gates")
def project_gates(db: DB, user: CurrentUser, pid: int):
    return gates.project_gates(db, gates.load_project(db, pid), user)


@router.put("/projects/{pid}/gates/settings")
def save_setting(db: DB, user: Admin, pid: int, body: SettingIn):
    out = gates.save_setting(db, gates.load_project(db, pid), user, body.model_dump(exclude_unset=True))
    db.commit()
    return out


@router.get("/projects/{pid}/gates/{key}")
def one_gate(db: DB, user: CurrentUser, pid: int, key: str):
    return gates.one_gate(db, gates.load_project(db, pid), key, user)


@router.put("/projects/{pid}/gates/{key}/manual")
def set_manual(db: DB, user: Editor, pid: int, key: str, body: ManualIn):
    out = gates.set_manual(db, gates.load_project(db, pid), key, user, body.text, body.done)
    db.commit()
    return out


@router.post("/projects/{pid}/gates/{key}/request")
def request_sign(db: DB, user: Editor, pid: int, key: str, body: RequestIn | None = None):
    out = gates.request_sign(db, gates.load_project(db, pid), key, user, body.note if body else "")
    db.commit()
    return out


@router.post("/projects/{pid}/gates/{key}/decide")
def decide(db: DB, user: CurrentUser, pid: int, key: str, body: DecideIn):
    out = gates.decide(db, gates.load_project(db, pid), key, user, body.decision, body.comment, body.conditions)
    db.commit()
    return out


@router.put("/projects/{pid}/gates/{key}/conditions/{index}")
def set_condition(db: DB, user: CurrentUser, pid: int, key: str, index: int, body: ConditionIn):
    out = gates.set_condition(db, gates.load_project(db, pid), key, user, index, body.done)
    db.commit()
    return out


@router.post("/projects/{pid}/gates/{key}/reopen")
def reopen(db: DB, user: CurrentUser, pid: int, key: str, body: ReasonIn):
    out = gates.reopen(db, gates.load_project(db, pid), key, user, body.reason)
    db.commit()
    return out


@router.post("/projects/{pid}/gates/{key}/waive")
def waive(db: DB, user: Admin, pid: int, key: str, body: ReasonIn):
    out = gates.waive(db, gates.load_project(db, pid), key, user, body.reason)
    db.commit()
    return out


@router.get("/projects/{pid}/gates/{key}/export.xlsx")
def export_gate(db: DB, user: CurrentUser, pid: int, key: str):
    p = gates.load_project(db, pid)
    data = gates.export_gate(db, p, key, user)
    return Response(data, media_type=XLSX, headers={"Content-Disposition": disposition(f"{p.code}_{key}_閘門審查表.xlsx")})


# ---------------------------------------------------------------- P91 AI 閘門過關檢查


@router.get("/projects/{pid}/gates/{key}/ai")
def gate_ai_current(db: DB, _: CurrentUser, pid: int, key: str):
    from app.services.ai import dr_ai

    return dr_ai.current(db, "gate", (gates.load_project(db, pid), key))


@router.post("/projects/{pid}/gates/{key}/ai")
def gate_ai_run(db: DB, user: Editor, pid: int, key: str):
    from app.services.ai import dr_ai

    return dr_ai.review(db, user, "gate", (gates.load_project(db, pid), key))

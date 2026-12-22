"""P92 新進工程師訓練 API。"""

from datetime import date
from typing import Literal

from fastapi import APIRouter
from fastapi.responses import Response
from pydantic import BaseModel

from app.api.common import disposition
from app.deps import DB, CurrentUser
from app.services import training as tr

router = APIRouter(prefix="/api/training", tags=["training"])
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class SettingsIn(BaseModel):
    manager_ids: list[int] = []
    remind_days: int = 3
    default_pass_score: int = 80


class PathIn(BaseModel):
    name: str
    description: str = ""
    audience: str = ""
    is_active: bool = True
    stages: list[dict]


class EnrollIn(BaseModel):
    user_id: int
    path_id: int
    mentor_id: int | None = None
    start_on: date | None = None
    due_on: date | None = None


class EnrollUpdate(BaseModel):
    mentor_id: int | None = None
    due_on: date | None = None
    status: Literal["cancelled"] | None = None


class ItemIn(BaseModel):
    action: Literal["read", "submit", "confirm", "reject", "undo"]
    note: str = ""


class QuizIn(BaseModel):
    answers: list[int]


class SignIn(BaseModel):
    comment: str = ""
    undo: bool = False


@router.get("/settings")
def get_settings(db: DB, _: CurrentUser):
    return tr.settings_out(db)


@router.put("/settings")
def put_settings(db: DB, user: CurrentUser, body: SettingsIn):
    return tr.save_config(db, user, body.model_dump())


@router.get("/paths")
def list_paths(db: DB, user: CurrentUser):
    return tr.list_paths(db, user)


@router.post("/paths", status_code=201)
def create_path(db: DB, user: CurrentUser, body: PathIn):
    return tr.create_path(db, user, body.model_dump())


@router.post("/paths/template", status_code=201)
def create_template(db: DB, user: CurrentUser):
    return tr.create_template(db, user)


@router.get("/paths/{pid}")
def get_path(db: DB, user: CurrentUser, pid: int):
    tr._manager(db, user)
    return tr.path_out(db, tr.get_path(db, pid))


@router.put("/paths/{pid}")
def update_path(db: DB, user: CurrentUser, pid: int, body: PathIn):
    return tr.update_path(db, user, tr.get_path(db, pid), body.model_dump())


@router.delete("/paths/{pid}", status_code=204)
def delete_path(db: DB, user: CurrentUser, pid: int):
    tr.delete_path(db, user, tr.get_path(db, pid))


@router.post("/paths/{pid}/copy", status_code=201)
def copy_path(db: DB, user: CurrentUser, pid: int):
    return tr.copy_path(db, user, tr.get_path(db, pid))


@router.get("/board")
def board(db: DB, user: CurrentUser, status: str = "active"):
    return tr.board(db, user, status)


@router.get("/mine")
def mine(db: DB, user: CurrentUser):
    return tr.mine(db, user)


@router.get("/todo")
def todo(db: DB, user: CurrentUser):
    return tr.todo_count(db, user)


@router.post("/enrollments", status_code=201)
def enroll(db: DB, user: CurrentUser, body: EnrollIn):
    return tr.create_enrollment(db, user, body.model_dump())


@router.get("/enrollments/{eid}")
def get_enrollment(db: DB, user: CurrentUser, eid: int):
    return tr.enrollment_out(db, tr.get_enrollment(db, eid), user)


@router.put("/enrollments/{eid}")
def update_enrollment(db: DB, user: CurrentUser, eid: int, body: EnrollUpdate):
    return tr.update_enrollment(db, user, tr.get_enrollment(db, eid), body.model_dump(exclude_unset=True))


@router.post("/enrollments/{eid}/items/{stage}/{item}")
def item_action(db: DB, user: CurrentUser, eid: int, stage: str, item: str, body: ItemIn):
    return tr.item_action(db, user, tr.get_enrollment(db, eid), stage, item, body.action, body.note)


@router.get("/enrollments/{eid}/quiz/{stage}")
def quiz_get(db: DB, user: CurrentUser, eid: int, stage: str):
    return tr.quiz_get(db, user, tr.get_enrollment(db, eid), stage)


@router.post("/enrollments/{eid}/quiz/{stage}")
def quiz_submit(db: DB, user: CurrentUser, eid: int, stage: str, body: QuizIn):
    return tr.quiz_submit(db, user, tr.get_enrollment(db, eid), stage, body.answers)


@router.post("/enrollments/{eid}/sign/{stage}")
def sign(db: DB, user: CurrentUser, eid: int, stage: str, body: SignIn):
    return tr.sign_stage(db, user, tr.get_enrollment(db, eid), stage, body.comment, body.undo)


@router.post("/enrollments/{eid}/final")
def final(db: DB, user: CurrentUser, eid: int, body: SignIn):
    return tr.final_sign(db, user, tr.get_enrollment(db, eid), body.comment)


@router.get("/enrollments/{eid}/export.xlsx")
def export(db: DB, user: CurrentUser, eid: int):
    e = tr.get_enrollment(db, eid)
    data = tr.export(db, user, e)
    return Response(data, media_type=XLSX, headers={"Content-Disposition": disposition(f"訓練紀錄_{e.user.display_name}_{e.path_name}.xlsx")})


# ---------------------------------------------------------------- AI 草擬題目


@router.get("/paths/{pid}/ai-quiz/{stage}")
def ai_quiz_current(db: DB, user: CurrentUser, pid: int, stage: str):
    from app.services.ai import training_ai

    return training_ai.current(db, user, tr.get_path(db, pid), stage)


@router.post("/paths/{pid}/ai-quiz/{stage}")
def ai_quiz_run(db: DB, user: CurrentUser, pid: int, stage: str):
    from app.services.ai import training_ai

    return training_ai.generate(db, user, tr.get_path(db, pid), stage)


@router.post("/ai-quiz/{did}/apply")
def ai_quiz_apply(db: DB, user: CurrentUser, did: int, body: dict):
    from app.services.ai import training_ai

    return training_ai.apply(db, user, training_ai.get_draft(db, did), (body or {}).get("questions") or [])


@router.post("/ai-quiz/{did}/dismiss")
def ai_quiz_dismiss(db: DB, user: CurrentUser, did: int):
    from app.services.ai import training_ai

    return training_ai.dismiss(db, user, training_ai.get_draft(db, did))

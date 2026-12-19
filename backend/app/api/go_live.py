"""上線驗收（P66）：驗收項目、結果、匯出與部署檢查腳本回寫。"""

from typing import Annotated

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.common import disposition
from app.deps import DB, Admin, CurrentUser
from app.services import go_live as gl

router = APIRouter(prefix="/api/go-live", tags=["go-live"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class ItemIn(BaseModel):
    stage: str | None = None
    module: str | None = None
    title: str | None = Field(None, max_length=200)
    steps: str | None = None
    expected: str | None = None
    required: bool | None = None
    system: str | None = None
    sort: int | None = None
    active: bool | None = None
    assignee_id: int | None = None


class AutoRow(BaseModel):
    code: str
    status: str
    note: str = ""


class AutoIn(BaseModel):
    results: list[AutoRow]
    host: str = Field("", max_length=100)


def _detail(db, it):
    from app.services import feedback

    return gl.item_out(it, gl.systems_configured(db), history=True, feedback_open=feedback.open_by_item(db).get(it.id, 0))


@router.get("")
def overview(db: DB, user: CurrentUser):
    return gl.overview(db, user)


@router.post("/defaults")
def defaults(db: DB, user: Admin):
    added = gl.load_defaults(db, user)
    db.commit()
    return {"added": added, **gl.overview(db, user)}


@router.post("/items")
def create_item(db: DB, user: Admin, body: ItemIn):
    it = gl.create_item(db, user, body.model_dump(exclude_unset=True))
    db.commit()
    return _detail(db, it)


@router.get("/items/{iid}")
def get_item(db: DB, _: CurrentUser, iid: int):
    return _detail(db, gl.get_item(db, iid))


@router.put("/items/{iid}")
def update_item(db: DB, user: Admin, iid: int, body: ItemIn):
    it = gl.update_item(db, user, gl.get_item(db, iid), body.model_dump(exclude_unset=True))
    db.commit()
    return _detail(db, it)


@router.delete("/items/{iid}")
def delete_item(db: DB, user: Admin, iid: int):
    gl.delete_item(db, user, gl.get_item(db, iid))
    db.commit()
    return {"ok": True}


@router.post("/items/{iid}/results")
async def add_result(
    db: DB,
    user: CurrentUser,
    iid: int,
    status: Annotated[str, Form()],
    note: Annotated[str, Form()] = "",
    file: Annotated[UploadFile | None, File()] = None,
):
    it = gl.get_item(db, iid)
    att = None
    if file is not None and file.filename:
        data = await file.read(gl.MAX_ATTACHMENT + 1)
        att = (file.filename, file.content_type or "", data)
    gl.add_result(db, user, it, status, note, att)
    db.commit()
    return _detail(db, it)


@router.get("/results/{rid}/attachment")
def attachment(db: DB, _: CurrentUser, rid: int):
    r, data = gl.attachment(db, rid)
    return Response(data, media_type=r.attachment_type, headers={"Content-Disposition": disposition(r.attachment_name, inline=True)})


@router.post("/auto-results")
def auto_results(db: DB, user: Admin, body: AutoIn):
    res = gl.auto_results(db, user, [r.model_dump() for r in body.results], body.host)
    db.commit()
    return res


@router.get("/report.xlsx")
def report(db: DB, _: CurrentUser):
    return Response(gl.report_xlsx(db), media_type=XLSX, headers={"Content-Disposition": disposition("PDM-上線驗收報告.xlsx")})

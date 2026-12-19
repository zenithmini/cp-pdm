"""試點意見回報（P68）：全站回報按鈕、處理流程、回覆串與每週檢討匯出。"""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.common import disposition
from app.deps import DB, Admin, CurrentUser
from app.services import feedback as fb

router = APIRouter(prefix="/api/feedback", tags=["feedback"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class FeedbackUpdate(BaseModel):
    kind: str | None = None
    severity: str | None = None
    status: str | None = None
    assignee_id: int | None = None
    due_on: date | None = None
    go_live_item_id: int | None = None
    duplicate_of_id: int | None = None
    resolution: str | None = Field(None, max_length=20000)


class ReopenIn(BaseModel):
    reason: str = Field("", max_length=2000)


async def _files(files: list[UploadFile] | None) -> list[tuple[str, str, bytes]]:
    out = []
    for f in files or []:
        if f is None or not f.filename:
            continue
        out.append((f.filename, f.content_type or "", await f.read(fb.MAX_ATTACHMENT + 1)))
    return out


def _detail(db, user, f):
    fid = f.id
    db.expire_all()
    return fb.out(fb.get(db, user, fid), user, detail=True)


@router.post("", status_code=201)
async def create(
    db: DB,
    user: CurrentUser,
    title: Annotated[str, Form(max_length=200)],
    kind: Annotated[str, Form()] = "issue",
    severity: Annotated[str, Form()] = "normal",
    body: Annotated[str, Form()] = "",
    steps: Annotated[str, Form()] = "",
    page_url: Annotated[str, Form()] = "",
    page_title: Annotated[str, Form()] = "",
    client_info: Annotated[str, Form()] = "",
    go_live_item_id: Annotated[int | None, Form()] = None,
    screenshot: Annotated[UploadFile | None, File()] = None,
    files: Annotated[list[UploadFile] | None, File()] = None,
):
    shot = await _files([screenshot] if screenshot else [])
    rest = await _files(files)
    data = {"title": title, "kind": kind, "severity": severity, "body": body, "steps": steps, "page_url": page_url,
            "page_title": page_title, "client_info": client_info, "go_live_item_id": go_live_item_id}
    f = fb.create(db, user, data, shot + rest, auto_index=0 if shot else None)
    db.commit()
    return _detail(db, user, f)


@router.get("")
def search(
    db: DB, user: CurrentUser, scope: str = "mine", status: str = "", severity: str = "", kind: str = "",
    assignee_id: int | None = None, item_id: int | None = None, overdue: bool = False, q: str = "", page: int = 1, size: int = 50,
):
    return fb.search(db, user, scope=scope, status=status, severity=severity, kind=kind, assignee_id=assignee_id, item_id=item_id,
                     overdue_only=overdue, q=q, page=page, size=min(max(size, 1), 200))


@router.get("/stats")
def stats(db: DB, _: Admin):
    return fb.stats(db)


@router.get("/report.xlsx")
def report(db: DB, _: Admin):
    return Response(fb.report_xlsx(db), media_type=XLSX, headers={"Content-Disposition": disposition("PDM-試點意見回報.xlsx")})


@router.get("/attachments/{aid}")
def attachment(db: DB, user: CurrentUser, aid: int):
    a, data = fb.attachment(db, user, aid)
    return Response(data, media_type=a.content_type, headers={"Content-Disposition": disposition(a.name, inline=True)})


@router.get("/{fid}")
def get(db: DB, user: CurrentUser, fid: int):
    f = fb.get(db, user, fid)
    fb.mark_seen(db, user, f)
    db.commit()
    return _detail(db, user, f)


@router.put("/{fid}")
def update(db: DB, user: CurrentUser, fid: int, body: FeedbackUpdate):
    f = fb.get(db, user, fid)
    fb.update(db, user, f, body.model_dump(exclude_unset=True))
    db.commit()
    return _detail(db, user, f)


@router.post("/{fid}/comments", status_code=201)
async def comment(
    db: DB,
    user: CurrentUser,
    fid: int,
    body: Annotated[str, Form()] = "",
    files: Annotated[list[UploadFile] | None, File()] = None,
):
    f = fb.get(db, user, fid)
    fb.add_comment(db, user, f, body, await _files(files))
    db.commit()
    return _detail(db, user, f)


@router.post("/{fid}/reopen")
def reopen(db: DB, user: CurrentUser, fid: int, body: ReopenIn):
    f = fb.get(db, user, fid)
    fb.reopen(db, user, f, body.reason)
    db.commit()
    return _detail(db, user, f)

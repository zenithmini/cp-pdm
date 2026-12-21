"""品質異常與 8D 改善（P78）。"""

from datetime import date
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.api.common import disposition
from app.deps import DB, Admin, CurrentUser
from app.services import login_guard
from app.services import quality as qs

router = APIRouter(tags=["quality"])
P = "/api/quality"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
LIMIT = (120, 10)  # 免登入：每個 IP 每 10 分鐘


class SettingsIn(BaseModel):
    approver_group_id: int | None = None
    due_days: dict[str, int] = {"critical": 7, "major": 30, "minor": 14}
    link_days: int = 30


class FromSourceIn(BaseModel):
    source_type: str
    source_id: int
    data: dict = {}


class ReasonIn(BaseModel):
    reason: str = ""


class NoteIn(BaseModel):
    note: str = ""


class CommentIn(BaseModel):
    body: str = ""


class LinkIn(BaseModel):
    days: int | None = None


class FmeaIn(BaseModel):
    row_id: int | None = None


def _fresh(db, qid: int, user):
    db.commit()
    db.expire_all()
    return qs.detail(db, qs.load(db, qid), user)


def _stream(key: str, name: str, ctype: str, inline: bool = True) -> StreamingResponse:
    from app.storage import get_storage

    return StreamingResponse(get_storage().open_stream(key), media_type=ctype, headers={"Content-Disposition": disposition(name, inline)})


def _dates(since: str | None, until: str | None) -> tuple[date | None, date | None]:
    return qs._date(since, "起始"), qs._date(until, "結束")


# ---------------------------------------------------------------- 設定與清單


@router.get(P + "/settings")
def get_settings(db: DB, user: CurrentUser):
    return qs.settings_out(db)


@router.put(P + "/settings")
def put_settings(db: DB, user: Admin, body: SettingsIn):
    qs.save_config(db, body.model_dump(), user)
    db.commit()
    return qs.settings_out(db)


@router.get(P + "/meta")
def meta(db: DB, user: CurrentUser):
    return {"severity": qs.SEVERITY, "categories": qs.CATEGORIES, "responsibility": qs.RESP, "sources": qs.SOURCES,
            "status": qs.STATUS, "stages": qs.STAGES, "costs": qs.COSTS, "vendor_status": qs.VENDOR,
            "can_approve": qs.can_approve(db, user)}


@router.get(P + "/issues")
def issues(db: DB, user: CurrentUser, status: str | None = None, severity: str | None = None, category: str | None = None,
           responsibility: str | None = None, vendor_id: int | None = None, owner_id: int | None = None, overdue: bool = False,
           q: str = "", mine: bool = False, machine_id: int | None = None, document_id: int | None = None,
           source_type: str | None = None):
    return qs.search(db, status=status or None, severity=severity or None, category=category or None,
                     responsibility=responsibility or None, vendor_id=vendor_id, owner_id=user.id if mine else owner_id,
                     overdue=overdue, q=q, machine_id=machine_id, document_id=document_id, source_type=source_type or None)


@router.get(P + "/stats")
def stats(db: DB, user: CurrentUser, since: str | None = None, until: str | None = None):
    return qs.stats(db, *_dates(since, until))


@router.get(P + "/vendors")
def vendor_stats(db: DB, user: CurrentUser, since: str | None = None, until: str | None = None):
    return qs.vendor_stats(db, *_dates(since, until))


@router.get(P + "/export.xlsx")
def export(db: DB, user: CurrentUser, since: str | None = None, until: str | None = None):
    name = quote(f"品質異常_{qs.today().isoformat()}.xlsx")
    return Response(qs.export_excel(db, *_dates(since, until)), media_type=XLSX,
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{name}"})


@router.get(P + "/source")
def source(db: DB, user: CurrentUser, type: str, id: int):
    """來源頁用：這筆來源是否已經開過品質異常單。"""
    return {"issue": qs.for_source(db, type, id)}


@router.get(P + "/source/draft")
def source_draft(db: DB, user: CurrentUser, type: str, id: int):
    fields, src = qs.source_draft(db, type, id)
    return {"fields": fields, "source": {k: v for k, v in src.items() if k != "files"}, "photos": len(src["files"]),
            "existing": qs.for_source(db, type, id)}


# ---------------------------------------------------------------- 建立與單張


@router.post(P + "/issues")
def create(db: DB, user: CurrentUser, body: dict):
    x = qs.create(db, user, body)
    return _fresh(db, x.id, user)


@router.post(P + "/issues/from-source")
def create_from_source(db: DB, user: CurrentUser, body: FromSourceIn):
    x = qs.create_from_source(db, user, body.source_type, body.source_id, body.data)
    return _fresh(db, x.id, user)


@router.get(P + "/issues/{qid}")
def get_issue(db: DB, user: CurrentUser, qid: int):
    return qs.detail(db, qs.load(db, qid), user)


@router.patch(P + "/issues/{qid}")
def update(db: DB, user: CurrentUser, qid: int, body: dict):
    qs.update(db, user, qs.load(db, qid), body)
    return _fresh(db, qid, user)


def _act(name: str):
    fn = getattr(qs, name)

    def run(db: DB, user: CurrentUser, qid: int):
        fn(db, user, qs.load(db, qid))
        return _fresh(db, qid, user)

    return run


for _path, _fn in (("advance", "advance"), ("submit", "submit"), ("close", "close_minor"), ("vendor/accept", "accept_vendor"),
                   ("vendor/revoke", "revoke_vendor")):
    router.add_api_route(f"{P}/issues/{{qid}}/{_path}", _act(_fn), methods=["POST"], name=f"quality_{_fn}")


@router.post(P + "/issues/{qid}/approve")
def approve(db: DB, user: CurrentUser, qid: int, body: NoteIn):
    qs.approve(db, user, qs.load(db, qid), body.note)
    return _fresh(db, qid, user)


@router.post(P + "/issues/{qid}/send-back")
def send_back(db: DB, user: CurrentUser, qid: int, body: ReasonIn):
    qs.send_back(db, user, qs.load(db, qid), body.reason)
    return _fresh(db, qid, user)


@router.post(P + "/issues/{qid}/cancel")
def cancel(db: DB, user: CurrentUser, qid: int, body: ReasonIn):
    qs.cancel(db, user, qs.load(db, qid), body.reason)
    return _fresh(db, qid, user)


@router.post(P + "/issues/{qid}/reopen")
def reopen(db: DB, user: CurrentUser, qid: int, body: ReasonIn):
    qs.reopen(db, user, qs.load(db, qid), body.reason)
    return _fresh(db, qid, user)


@router.post(P + "/issues/{qid}/comments")
def comment(db: DB, user: CurrentUser, qid: int, body: CommentIn):
    qs.comment(db, user, qs.load(db, qid), body.body)
    return _fresh(db, qid, user)


# ---------------------------------------------------------------- 行動、成本、附件


@router.post(P + "/issues/{qid}/actions")
def add_action(db: DB, user: CurrentUser, qid: int, body: dict):
    qs.add_action(db, user, qs.load(db, qid), body)
    return _fresh(db, qid, user)


@router.patch(P + "/issues/{qid}/actions/{aid}")
def update_action(db: DB, user: CurrentUser, qid: int, aid: int, body: dict):
    qs.update_action(db, user, qs.load(db, qid), aid, body)
    return _fresh(db, qid, user)


@router.delete(P + "/issues/{qid}/actions/{aid}")
def delete_action(db: DB, user: CurrentUser, qid: int, aid: int):
    qs.delete_action(db, user, qs.load(db, qid), aid)
    return _fresh(db, qid, user)


@router.post(P + "/issues/{qid}/costs")
def add_cost(db: DB, user: CurrentUser, qid: int, body: dict):
    qs.add_cost(db, user, qs.load(db, qid), body)
    return _fresh(db, qid, user)


@router.patch(P + "/issues/{qid}/costs/{cid}")
def update_cost(db: DB, user: CurrentUser, qid: int, cid: int, body: dict):
    qs.update_cost(db, user, qs.load(db, qid), cid, body)
    return _fresh(db, qid, user)


@router.delete(P + "/issues/{qid}/costs/{cid}")
def delete_cost(db: DB, user: CurrentUser, qid: int, cid: int):
    qs.delete_cost(db, user, qs.load(db, qid), cid)
    return _fresh(db, qid, user)


@router.post(P + "/issues/{qid}/files")
def add_file(db: DB, user: CurrentUser, qid: int, file: Annotated[UploadFile, File()]):
    qs.add_file(db, user, qs.load(db, qid), file.file.read(qs.MAX_FILE + 1), file.filename or "", file.content_type or "")
    return _fresh(db, qid, user)


@router.delete(P + "/issues/{qid}/files/{fid}")
def delete_file(db: DB, user: CurrentUser, qid: int, fid: int):
    qs.delete_file(db, user, qs.load(db, qid), fid)
    return _fresh(db, qid, user)


@router.get(P + "/files/{fid}")
def get_file(db: DB, user: CurrentUser, fid: int):
    f = qs.get_file(db, fid)
    return _stream(f.key, f.name, f.ctype)


# ---------------------------------------------------------------- 串接與輸出


@router.post(P + "/issues/{qid}/ecr")
def to_ecr(db: DB, user: CurrentUser, qid: int):
    ecr = qs.to_ecr(db, user, qs.load(db, qid))
    db.commit()
    return {"id": ecr.id, "number": ecr.number}


@router.get(P + "/issues/{qid}/fmea-rows")
def fmea_rows(db: DB, user: CurrentUser, qid: int):
    return qs.fmea_candidates(db, qs.load(db, qid))


@router.put(P + "/issues/{qid}/fmea")
def link_fmea(db: DB, user: CurrentUser, qid: int, body: FmeaIn):
    qs.link_fmea(db, user, qs.load(db, qid), body.row_id)
    return _fresh(db, qid, user)


@router.get(P + "/issues/{qid}/report.pdf")
def report_pdf(db: DB, user: CurrentUser, qid: int, inline: bool = False):
    x = qs.load(db, qid)
    return Response(qs.report_pdf(db, x), media_type="application/pdf",
                    headers={"Content-Disposition": disposition(f"8D報告_{x.number}.pdf", inline)})


# ---------------------------------------------------------------- 廠商 8D（選填）


@router.post(P + "/issues/{qid}/vendor/request")
def vendor_request(db: DB, user: CurrentUser, qid: int, body: LinkIn):
    qs.request_vendor(db, user, qs.load(db, qid), body.days)
    return _fresh(db, qid, user)


@router.post(P + "/issues/{qid}/vendor/reject")
def vendor_reject(db: DB, user: CurrentUser, qid: int, body: ReasonIn):
    qs.reject_vendor(db, user, qs.load(db, qid), body.reason)
    return _fresh(db, qid, user)


def _guard(db, request: Request) -> str:
    ip = login_guard.client_ip(request)
    if login_guard.rate_limited(db, "quality_portal", ip, limit=LIMIT[0], minutes=LIMIT[1]):
        db.commit()
        raise HTTPException(429, "操作太頻繁，請稍後再試")
    db.commit()
    return ip


@router.get("/api/public/qi/{token}")
def public_view(db: DB, request: Request, token: str):
    _guard(db, request)
    return qs.public_out(db, qs.resolve(db, token))


@router.post("/api/public/qi/{token}")
def public_submit(db: DB, request: Request, token: str, body: dict):
    ip = _guard(db, request)
    qs.public_submit(db, qs.resolve(db, token), body, ip)
    db.commit()
    db.expire_all()
    return qs.public_out(db, qs.resolve(db, token))


@router.post("/api/public/qi/{token}/files")
def public_upload(db: DB, request: Request, token: str, file: Annotated[UploadFile, File()], note: Annotated[str, Form()] = ""):
    _guard(db, request)
    x = qs.resolve(db, token)
    if x.vendor_status not in ("requested", "rejected") or x.status not in qs.OPEN:
        raise HTTPException(409, "這張單目前不接受上傳")
    if sum(1 for f in x.files if f.from_vendor) >= 20:
        raise HTTPException(409, "廠商附件最多 20 個")
    qs.add_file(db, None, x, file.file.read(qs.MAX_FILE + 1), file.filename or "", file.content_type or "", from_vendor=True)
    db.commit()
    db.expire_all()
    return qs.public_out(db, qs.resolve(db, token))


@router.get("/api/public/qi/{token}/files/{fid}")
def public_file(db: DB, request: Request, token: str, fid: int):
    _guard(db, request)
    f = qs.public_file(qs.resolve(db, token), fid)
    return _stream(f.key, f.name, f.ctype)

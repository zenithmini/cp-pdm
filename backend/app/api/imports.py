"""舊圖匯入精靈（P67）：NAS 資料夾或瀏覽器上傳 → 預覽修正 → 背景匯入 → 補做 → 抽查（寫回上線驗收）。"""

from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.common import disposition
from app.deps import DB, Admin
from app.models import ImportRow
from app.services import importer as imp
from app.tasks import schedule_import

router = APIRouter(prefix="/api/imports", tags=["imports"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class BatchIn(BaseModel):
    name: str | None = Field(None, max_length=200)
    source: str | None = None
    source_path: str | None = Field(None, max_length=500)
    project_id: int | None = None
    project_code: str | None = Field(None, max_length=40)
    folder_as_project: bool | None = None
    number_regex: str | None = Field(None, max_length=200)
    released: bool | None = None
    sample_size: int | None = None


class RowIn(BaseModel):
    fix_number: str | None = Field(None, max_length=64)
    fix_title: str | None = Field(None, max_length=255)
    fix_type: str | None = None
    excluded: bool | None = None
    create_item: bool | None = None


class RegexIn(BaseModel):
    regex: str = Field("", max_length=200)
    names: list[str] = []


class CheckIn(BaseModel):
    result: str
    note: str = ""


class SampleIn(BaseModel):
    size: int | None = None


class ItemsIn(BaseModel):
    on: bool


@router.get("/browse")
def browse(_: Admin, path: str = ""):
    return imp.browse(path)


@router.post("/regex-test")
def regex_test(_: Admin, body: RegexIn):
    return imp.regex_test(body.regex, body.names)


@router.get("")
def list_batches(db: DB, _: Admin):
    return imp.list_batches(db)


@router.post("")
def create_batch(db: DB, user: Admin, body: BatchIn):
    b = imp.create_batch(db, user, body.model_dump(exclude_unset=True))
    db.commit()
    return imp.batch_out(db, b, detail=True)


@router.get("/{bid}")
def get_batch(db: DB, _: Admin, bid: int):
    return imp.batch_out(db, imp.get_batch(db, bid), detail=True)


@router.put("/{bid}")
def update_batch(db: DB, user: Admin, bid: int, body: BatchIn):
    b = imp.get_batch(db, bid)
    imp.update_batch(db, user, b, body.model_dump(exclude_unset=True))
    db.commit()
    return imp.batch_out(db, b, detail=True)


@router.delete("/{bid}")
def delete_batch(db: DB, user: Admin, bid: int):
    imp.delete_batch(db, user, imp.get_batch(db, bid))
    db.commit()
    return {"ok": True}


@router.post("/{bid}/upload")
def upload(db: DB, user: Admin, bid: int, files: Annotated[list[UploadFile], File()], paths: Annotated[list[str], Form()]):
    if len(files) != len(paths):
        raise HTTPException(422, "檔案與路徑數量不一致")
    b = imp.get_batch(db, bid)
    n = imp.add_uploads(db, user, b, [(p, f.file) for p, f in zip(paths, files)])
    db.commit()
    return {"added": n, "files": len(b.rows)}


@router.post("/{bid}/analyze")
def analyze(db: DB, user: Admin, bid: int):
    b = imp.get_batch(db, bid)
    if b.status not in ("draft", "ready"):
        raise HTTPException(409, "匯入開始後不能重新分析")
    if b.source == "upload" and not b.rows:
        raise HTTPException(422, "請先上傳檔案")
    b.status, b.message, b.progress = "analyzing", "", 0
    db.commit()
    schedule_import(b.id, analyze=True)
    db.expire_all()
    return imp.batch_out(db, imp.get_batch(db, bid), detail=True)


@router.get("/{bid}/rows")
def rows(db: DB, _: Admin, bid: int, tab: str = "", q: str = "", page: int = 1, size: int = 100):
    return imp.rows_page(imp.get_batch(db, bid), tab, q, page, max(10, min(size, 500)))


@router.patch("/{bid}/rows/{rid}")
def update_row(db: DB, user: Admin, bid: int, rid: int, body: RowIn):
    b = imp.get_batch(db, bid)
    r = db.get(ImportRow, rid)
    if not r:
        raise HTTPException(404, "找不到這個檔案")
    imp.update_row(db, user, b, r, body.model_dump(exclude_unset=True))
    db.commit()
    return {"row": imp.row_out(r), "counts": imp.counts(b)}


@router.post("/{bid}/create-items")
def create_items(db: DB, user: Admin, bid: int, body: ItemsIn):
    b = imp.get_batch(db, bid)
    n = imp.set_create_items(db, user, b, body.on)
    db.commit()
    return {"rows": n, "counts": imp.counts(b)}


def _start(db, user, bid: int, retry: bool):
    b = imp.get_batch(db, bid)
    imp.request_start(db, user, b, retry=retry)
    db.commit()
    schedule_import(b.id)
    db.expire_all()
    return imp.batch_out(db, imp.get_batch(db, bid), detail=True)


@router.post("/{bid}/start")
def start(db: DB, user: Admin, bid: int):
    return _start(db, user, bid, False)


@router.post("/{bid}/retry")
def retry(db: DB, user: Admin, bid: int):
    return _start(db, user, bid, True)


@router.post("/{bid}/cancel")
def cancel(db: DB, user: Admin, bid: int):
    b = imp.get_batch(db, bid)
    imp.cancel(db, user, b)
    db.commit()
    return imp.batch_out(db, b, detail=True)


@router.post("/{bid}/sample")
def sample(db: DB, user: Admin, bid: int, body: SampleIn):
    b = imp.get_batch(db, bid)
    n = imp.sample(db, user, b, body.size)
    db.commit()
    return {"added": n, "counts": imp.counts(b)}


@router.patch("/{bid}/rows/{rid}/check")
def check(db: DB, user: Admin, bid: int, rid: int, body: CheckIn):
    b = imp.get_batch(db, bid)
    r = db.get(ImportRow, rid)
    if not r:
        raise HTTPException(404, "找不到這個檔案")
    imp.check(db, user, b, r, body.result, body.note)
    db.commit()
    return {"row": imp.row_out(r), "counts": imp.counts(b)}


@router.get("/{bid}/report.xlsx")
def report(db: DB, _: Admin, bid: int):
    b = imp.get_batch(db, bid)
    return Response(imp.report_xlsx(db, b), media_type=XLSX, headers={"Content-Disposition": disposition(f"舊圖匯入-{b.name}.xlsx")})

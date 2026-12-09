"""BOM：查詢、手動編輯、Excel／STEP 匯入、匯出、打包下載、Where-used，以及給 CAD Worker 的介面。"""

import os
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from app.api.documents import _load
from app.deps import DB, CurrentUser, Editor
from app.models import ApiKey, PurchasedPart, User
from app.services import audit, bom, erp
from app.storage import get_storage

router = APIRouter(tags=["bom"])

MAX_IMPORT_BYTES = 200 * 1024 * 1024


class BomLineIn(BaseModel):
    find_no: str = ""
    quantity: float = 1
    unit: str = "PCS"
    note: str = ""
    child_document_id: int | None = None
    child_part_id: int | None = None
    number: str = ""  # 沒指定 child_* 時用料號自動對應
    name: str = ""


class BomIn(BaseModel):
    lines: list[BomLineIn] = Field(default_factory=list)


class CadBomIn(BaseModel):
    """Windows CAD Worker 回傳的 BOM（格式同 Excel 預覽）。"""

    lines: list[BomLineIn]
    filename: str = ""


def _disposition(filename: str) -> str:
    ascii_name = filename.encode("ascii", "ignore").decode() or "file"
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"


def _read_upload(file: UploadFile) -> bytes:
    data = file.file.read(MAX_IMPORT_BYTES + 1)
    if len(data) > MAX_IMPORT_BYTES:
        raise HTTPException(413, "檔案太大")
    return data


@router.get("/api/documents/{doc_id}/bom")
def get_bom(
    db: DB,
    _: CurrentUser,
    doc_id: int,
    version_id: int | None = None,
    levels: Annotated[int, Query(ge=0, le=50)] = 1,
    released_only: bool = False,
):
    doc = _load(db, doc_id)
    return bom.expand(db, doc, bom.bom_version(doc, version_id), levels, released_only)


@router.put("/api/documents/{doc_id}/bom")
def put_bom(db: DB, user: Editor, doc_id: int, body: BomIn):
    doc = _load(db, doc_id)
    bom.set_lines(db, doc, [ln.model_dump() for ln in body.lines], user, "manual")
    db.commit()
    db.expire_all()
    return bom.expand(db, _load(db, doc_id))


def _import(db, user: User, doc_id: int, result: bom.ParseResult, source: str, commit: bool):
    doc = _load(db, doc_id)
    preview = bom.preview_rows(db, result.rows)
    if commit:
        lines = [
            {
                "find_no": r["find_no"],
                "quantity": r["quantity"],
                "unit": r["unit"],
                "note": r["note"],
                "child_document_id": r["document"]["id"] if r["document"] else None,
                "child_part_id": r["part"]["id"] if r["part"] else None,
                "number": r["number"],
                "name": r["name"],
            }
            for r in preview
        ]
        bom.set_lines(db, doc, lines, user, source)
        db.commit()
        db.expire_all()
    return {
        "committed": commit,
        "top": result.top,
        "notes": result.notes,
        "rows": preview,
        "unresolved": sum(1 for r in preview if not r["document"] and not r["part"]),
        "subassemblies": [
            {"number": s["number"], "name": s["name"], "rows": len(s["rows"])} for s in result.subassemblies
        ],
    }


@router.post("/api/documents/{doc_id}/bom/import-excel")
def import_excel(db: DB, user: Editor, doc_id: int, file: UploadFile = File(...), commit: bool = Form(False)):
    """上傳 BOM Excel：預設只回傳預覽，commit=true 才寫入。"""
    import io

    _load(db, doc_id)
    result = bom.parse_excel(io.BytesIO(_read_upload(file)))
    return _import(db, user, doc_id, result, "excel", commit)


@router.post("/api/documents/{doc_id}/bom/from-step")
def from_step(
    db: DB, user: Editor, doc_id: int, file: UploadFile | None = File(None), commit: bool = Form(False)
):
    """從組立 STEP 產生 BOM：沒上傳檔案時用這份文件最新版本的檔案（必須是 STEP）。"""
    doc = _load(db, doc_id)
    if file is not None:
        data = _read_upload(file)
    else:
        v = doc.latest_version
        if not v.filename.lower().endswith((".step", ".stp")):
            raise HTTPException(422, "這份文件的檔案不是 STEP，請另外上傳組立的 STEP 檔")
        data = get_storage().read_bytes(v.file.storage_key)
    return _import(db, user, doc_id, bom.parse_step(data), "step", commit)


@router.get("/api/documents/{doc_id}/bom/export")
def export_bom(db: DB, user: CurrentUser, doc_id: int, mode: str = "single", version_id: int | None = None):
    if mode not in ("single", "multi"):
        raise HTTPException(422, "mode 只能是 single 或 multi")
    doc = _load(db, doc_id)
    tree = bom.expand(db, doc, bom.bom_version(doc, version_id), 0 if mode == "multi" else 1)
    data = bom.export_excel(tree, mode)
    audit.log(db, user, "bom_export", "document", doc.id, version=tree["version_label"], mode=mode)
    db.commit()
    name = f"{tree['number'] or doc.title}_BOM{'_多階' if mode == 'multi' else ''}.xlsx"
    return Response(
        data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": _disposition(name)},
    )


@router.get("/api/documents/{doc_id}/pack")
def pack(db: DB, user: CurrentUser, doc_id: int):
    """整個 BOM 樹的檔案（最新發行版，沒發行用最新版本）加 BOM.xlsx 打包成 zip。"""
    doc = _load(db, doc_id)
    path, name = bom.pack(db, doc)
    audit.log(db, user, "pack", "document", doc.id, number=doc.full_number)
    db.commit()
    return FileResponse(
        path,
        media_type="application/zip",
        headers={"Content-Disposition": _disposition(name)},
        background=BackgroundTask(os.unlink, path),
    )


@router.get("/api/documents/{doc_id}/where-used")
def doc_where_used(db: DB, _: CurrentUser, doc_id: int, recursive: bool = True):
    return bom.where_used(db, document=_load(db, doc_id), recursive=recursive)


@router.get("/api/parts/{part_id}/where-used")
def part_where_used(db: DB, _: CurrentUser, part_id: int, recursive: bool = True):
    part = db.get(PurchasedPart, part_id)
    if not part:
        raise HTTPException(404, "找不到外購件")
    return bom.where_used(db, part=part, recursive=recursive)


@router.get("/api/bom/items")
def search_items(db: DB, _: CurrentUser, q: str = ""):
    """BOM 編輯時搜尋文件與外購件。"""
    return bom.search_items(db, q)


@router.post("/api/bom/resolve")
def resolve(db: DB, _: CurrentUser, body: BomIn):
    """一次對應多個料號（BOM 編輯輸入料號時使用）。"""
    return bom.preview_rows(db, [ln.model_dump() for ln in body.lines])


# ---------------------------------------------------------------- CAD Worker


def api_key_user(db: DB, x_api_key: Annotated[str | None, Header()] = None) -> ApiKey:
    key = erp.verify_key(db, x_api_key)
    if not key:
        raise HTTPException(401, "API 金鑰無效或已停用", headers={"WWW-Authenticate": "X-API-Key"})
    return key


SCOPE_LABELS = {"erp": "ERP 查詢", "cad_worker": "CAD Worker"}


def api_key_with(scope: str):
    """限定用途的 API 金鑰（erp / cad_worker）。"""

    def dep(key: Annotated[ApiKey, Depends(api_key_user)]) -> ApiKey:
        if scope not in (key.scopes or []):
            raise HTTPException(403, f"這把 API 金鑰沒有「{SCOPE_LABELS[scope]}」用途")
        return key

    return dep


CadWorkerKey = Annotated[ApiKey, Depends(api_key_with("cad_worker"))]
ErpKey = Annotated[ApiKey, Depends(api_key_with("erp"))]


@router.post("/api/documents/{doc_id}/bom/cad")
def cad_bom(db: DB, key: CadWorkerKey, doc_id: int, body: CadBomIn, commit: bool = True):
    """Windows CAD Worker（SolidWorks Document Manager 等）讀出組立結構後呼叫，以 API 金鑰認證。

    寫入者記為建立金鑰的管理員，稽核紀錄的 source 是 cad。
    """
    result = bom.ParseResult(rows=[ln.model_dump() for ln in body.lines])
    user = key.created_by
    return _import(db, user, doc_id, result, "cad", commit)


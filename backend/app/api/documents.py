import json
import logging
import mimetypes
from typing import Annotated
from pathlib import PurePath
from urllib.parse import quote

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select, union
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.deps import DB, Admin, CurrentUser, Editor
from app.models import AuditLog, Category, CheckOut, DocState, DocType, Document, DocumentVersion, FileObject, PartDocument, Project, TitleblockCheck
from app.schemas import AuditOut, CheckOutIn, DocumentOut, DocumentPage, DocumentUpdate, RestoreIn, VersionOut
from app.services import approval_stamp, audit, versioning, workflow
from app.services import content as content_svc
from app.services import watermark
from app.services.versioning import Upload
from app.storage import get_storage, spool_upload
from app.tasks import schedule_thumbnail

router = APIRouter(prefix="/api/documents", tags=["documents"])
log = logging.getLogger("pdm.documents")

# 補上 CAD 相關的 MIME 類型，讓瀏覽器與檢視器能辨識
for _ext, _type in {
    ".step": "model/step",
    ".stp": "model/step",
    ".stl": "model/stl",
    ".glb": "model/gltf-binary",
    ".gltf": "model/gltf+json",
    ".dwg": "image/vnd.dwg",
    ".dxf": "image/vnd.dxf",
    ".sldprt": "application/x-sldprt",
    ".sldasm": "application/x-sldasm",
    ".slddrw": "application/x-slddrw",
    ".ipt": "application/x-inventor-part",
    ".iam": "application/x-inventor-assembly",
    ".idw": "application/x-inventor-drawing",
}.items():
    mimetypes.add_type(_type, _ext)


def _load(db, doc_id: int) -> Document:
    doc = db.scalar(
        select(Document)
        .where(Document.id == doc_id)
        .options(
            selectinload(Document.versions).selectinload(DocumentVersion.file),
            selectinload(Document.versions).selectinload(DocumentVersion.created_by),
            selectinload(Document.versions).selectinload(DocumentVersion.ecn),
            selectinload(Document.checkout).selectinload(CheckOut.user),
            selectinload(Document.part_links).selectinload(PartDocument.part),
        )
    )
    if not doc:
        raise HTTPException(404, "找不到文件")
    return doc


def _version(doc: Document, version_id: int) -> DocumentVersion:
    for v in doc.versions:
        if v.id == version_id:
            return v
    raise HTTPException(404, "找不到版本")


def _receive(file: UploadFile) -> Upload:
    filename = (file.filename or "unnamed").replace("\\", "/").rsplit("/", 1)[-1]
    try:
        path, sha, size = spool_upload(file.file, get_settings().max_upload_mb * 1024 * 1024)
    except ValueError:
        raise HTTPException(413, "檔案超過大小上限")
    content_type = file.content_type or ""
    if not content_type or content_type == "application/octet-stream":
        content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    return Upload(path=path, sha256=sha, size=size, filename=filename, content_type=content_type)


def _check_refs(db, project_id: int | None, category_id: int | None) -> None:
    if project_id is not None and not db.get(Project, project_id):
        raise HTTPException(404, "找不到專案")
    if category_id is not None and not db.get(Category, category_id):
        raise HTTPException(404, "找不到分類")


def _after_commit(db, v: DocumentVersion) -> None:
    if v.file.preview_status == "pending":
        schedule_thumbnail(v.file.id, v.filename)
    from app.services import cad
    from app.services.ai.extract import after_upload

    after_upload(db, v.document_id, v.filename)
    cad.schedule(db, v)
    from app.services import titleblock

    titleblock.after_upload(db, v)
    from app.services import drawing_std

    drawing_std.after_upload(db, v)


def list_options() -> list:
    """文件清單一次載入 DocumentOut／VersionOut 會用到的關聯，避免每列再查詢（P73）。"""
    v = selectinload(Document.versions)
    return [
        v.selectinload(DocumentVersion.file).selectinload(FileObject.renditions),
        v.selectinload(DocumentVersion.created_by),
        v.selectinload(DocumentVersion.released_by),
        v.selectinload(DocumentVersion.ecn),
        v.selectinload(DocumentVersion.cad_jobs),
        v.selectinload(DocumentVersion.titleblock),
        selectinload(Document.checkout).selectinload(CheckOut.user),
        selectinload(Document.project),
        selectinload(Document.category),
        selectinload(Document.created_by),
        selectinload(Document.review_owner),
    ]


@router.get("", response_model=DocumentPage)
def search_documents(
    db: DB,
    user: CurrentUser,
    q: str | None = None,
    doc_type: DocType | None = None,
    project_id: int | None = None,
    category_id: int | None = None,
    checked_out_by_me: bool = False,
    released_only: bool = False,
    include_obsolete: bool = True,
    content: bool = False,
    titleblock: str | None = Query(None, pattern="^(mismatch|issues)$"),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
):
    stmt = select(Document)
    if q:
        q = q.strip()
        like = f"%{q}%"
        # 每個條件各自查出文件 id 再 UNION（P73）：Postgres 每段都能走 trigram 索引，
        # 寫成一個 OR 時規劃器常改成整表掃描
        doc_ids = select(Document.id)
        parts = [
            doc_ids.where(Document.doc_number.ilike(like)),
            doc_ids.where(Document.title.ilike(like)),
            doc_ids.where(Document.description.ilike(like)),
            select(DocumentVersion.document_id).where(DocumentVersion.filename.ilike(like)),
        ]
        # 輸入完整圖號 RSH320AB0003 也找得到（資料庫存的是主體 RSH320AB00）
        w = versioning.revision_width()
        if versioning.is_numeric_scheme() and len(q) > w and q[-w:].isdigit():
            parts.append(doc_ids.where(Document.revision_in_number.is_(True), Document.doc_number.ilike(q[:-w])))
        if content:
            parts.append(content_svc.content_match_doc_ids(q))
        stmt = stmt.where(Document.id.in_(union(*parts)))
    if doc_type:
        stmt = stmt.where(Document.doc_type == doc_type)
    if project_id:
        stmt = stmt.where(Document.project_id == project_id)
    if category_id:
        stmt = stmt.where(Document.category_id == category_id)
    if released_only:
        released = select(DocumentVersion.id).where(
            DocumentVersion.document_id == Document.id, DocumentVersion.released_at.is_not(None)
        )
        stmt = stmt.where(released.exists())
    if not include_obsolete:
        stmt = stmt.where(Document.state != DocState.obsolete)
    if checked_out_by_me:
        stmt = stmt.join(CheckOut).where(CheckOut.user_id == user.id)
    if titleblock:
        # 最新版本的標題欄檢查（P23）：mismatch 不一致；issues 不一致或需留意。已忽略的不列
        latest = content_svc.latest_version_ids()
        statuses = ["mismatch"] if titleblock == "mismatch" else ["mismatch", "warning"]
        hit = (
            select(TitleblockCheck.document_id)
            .join(latest, TitleblockCheck.version_id == latest.c.vid)
            .where(TitleblockCheck.status.in_(statuses), TitleblockCheck.ignored_at.is_(None))
        )
        stmt = stmt.where(Document.id.in_(hit))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    docs = db.scalars(
        stmt.options(*list_options())
        .order_by(Document.updated_at.desc(), Document.id.desc())
        .offset(offset)
        .limit(limit)
    ).all()
    items = [DocumentOut.build(d) for d in docs]
    from app.services import periodic_review

    pr = periodic_review.info_many(db, list(docs))
    for d, out in zip(docs, items):
        out.periodic_review = pr.get(d.id)
    if q and content:
        hits = content_svc.content_hits(db, [d.id for d in docs], q)
        for it in items:
            it.content_hit = hits.get(it.id)
    return DocumentPage(total=total, items=items)


@router.post("", response_model=DocumentOut, status_code=201)
def create_document(
    db: DB,
    user: Editor,
    file: Annotated[UploadFile, File()],
    title: Annotated[str, Form(min_length=1, max_length=255)],
    doc_type: Annotated[DocType, Form()],
    description: Annotated[str, Form()] = "",
    project_id: Annotated[int | None, Form()] = None,
    category_id: Annotated[int | None, Form()] = None,
    attributes: Annotated[str, Form(description="JSON 物件")] = "{}",
    comment: Annotated[str, Form()] = "",
    doc_number: Annotated[str, Form(max_length=32, description="留空則自動編號")] = "",
):
    try:
        attrs = json.loads(attributes or "{}")
        if not isinstance(attrs, dict):
            raise ValueError
    except ValueError:
        raise HTTPException(422, "attributes 必須是 JSON 物件")
    _check_refs(db, project_id, category_id)
    upload = _receive(file)
    try:
        doc = versioning.create_document(
            db,
            user,
            title=title,
            doc_type=doc_type,
            upload=upload,
            description=description,
            project_id=project_id,
            category_id=category_id,
            attributes=attrs,
            comment=comment,
            doc_number=doc_number or None,
        )
        db.commit()
    finally:
        upload.path.unlink(missing_ok=True)
    _after_commit(db, doc.latest_version)
    db.expire_all()
    return DocumentOut.build(_load(db, doc.id))


def _full(db, doc_id: int) -> DocumentOut:
    doc = _load(db, doc_id)
    out = DocumentOut.build(doc, with_parts=True, review=workflow.active_review_for(db, doc))
    from app.services import field_reports

    out.open_field_reports = field_reports.open_count(db, doc.id)
    from app.services import periodic_review

    out.periodic_review = periodic_review.info(db, doc)
    from app.services import paper_copies

    out.paper_recall_count = paper_copies.recall_count(db, doc.id)
    return out


@router.get("/attribute-keys")
def attribute_keys(db: DB, _: CurrentUser) -> list[str]:
    """文件用過的自訂屬性名稱（依使用次數），審核條件編輯時自動完成。"""
    from collections import Counter

    counts: Counter[str] = Counter()
    for attrs in db.scalars(select(Document.attributes)):
        counts.update(k for k in (attrs or {}) if k)
    return [k for k, _ in counts.most_common(200)]


@router.get("/{doc_id}", response_model=DocumentOut)
def get_document(db: DB, _: CurrentUser, doc_id: int):
    return _full(db, doc_id)


@router.patch("/{doc_id}", response_model=DocumentOut)
def update_document(db: DB, user: Editor, doc_id: int, body: DocumentUpdate):
    doc = _load(db, doc_id)
    if doc.checkout and doc.checkout.user_id != user.id:
        raise HTTPException(409, f"文件已被 {doc.checkout.user.display_name} 簽出")
    data = body.model_dump(exclude_unset=True)
    _check_refs(db, data.get("project_id"), data.get("category_id"))
    for k, v in data.items():
        setattr(doc, k, v)
    audit.log(db, user, "update", "document", doc.id, fields=sorted(data))
    db.commit()
    return DocumentOut.build(_load(db, doc_id))


@router.get("/{doc_id}/versions", response_model=list[VersionOut])
def list_versions(db: DB, _: CurrentUser, doc_id: int):
    doc = _load(db, doc_id)
    return [VersionOut.build(v) for v in reversed(doc.versions)]


@router.post("/{doc_id}/checkout", response_model=DocumentOut)
def checkout(db: DB, user: Editor, doc_id: int, body: CheckOutIn | None = None):
    doc = _load(db, doc_id)
    versioning.checkout(db, doc, user, body.note if body else "")
    db.commit()
    return DocumentOut.build(_load(db, doc_id))


@router.post("/{doc_id}/undo-checkout", response_model=DocumentOut)
def undo_checkout(db: DB, user: Editor, doc_id: int):
    doc = _load(db, doc_id)
    versioning.undo_checkout(db, doc, user)
    db.commit()
    db.expire_all()
    return DocumentOut.build(_load(db, doc_id))


@router.post("/{doc_id}/checkin", response_model=VersionOut, status_code=201)
def checkin(
    db: DB,
    user: Editor,
    doc_id: int,
    file: Annotated[UploadFile, File()],
    comment: Annotated[str, Form()] = "",
    keep_checked_out: Annotated[bool, Form()] = False,
):
    doc = _load(db, doc_id)
    # 先檢查鎖定再接收檔案，避免白白上傳大檔
    if not doc.checkout or doc.checkout.user_id != user.id:
        raise HTTPException(409, "請先簽出文件再簽入")
    upload = _receive(file)
    try:
        v = versioning.checkin(db, doc, user, upload, comment, keep_checked_out)
        db.commit()
    finally:
        upload.path.unlink(missing_ok=True)
    _after_commit(db, v)
    db.expire_all()
    return VersionOut.build(_version(_load(db, doc_id), v.id))


@router.post("/{doc_id}/versions/{version_id}/restore", response_model=VersionOut, status_code=201)
def restore(db: DB, user: Editor, doc_id: int, version_id: int, body: RestoreIn | None = None):
    doc = _load(db, doc_id)
    v = versioning.restore(db, doc, _version(doc, version_id), user, body.comment if body else "")
    db.commit()
    return VersionOut.build(v)


@router.post("/{doc_id}/release", response_model=DocumentOut)
def release(db: DB, user: Admin, doc_id: int):
    """管理員直接發行（略過審核），給匯入的舊圖使用；一般文件請走送審流程。"""
    if not get_settings().allow_direct_release:
        raise HTTPException(403, "系統設定不允許略過審核直接發行，請送審")
    doc = _load(db, doc_id)
    if doc.state != DocState.in_work:
        raise HTTPException(409, "只有「工作中」的文件可以直接發行（審核中的文件請在審核單處理）")
    v = versioning.release(db, doc, user, action="direct_release")
    approval_stamp.record_direct(db, v, user)
    db.commit()
    db.expire_all()
    return _full(db, doc_id)


@router.post("/{doc_id}/revise", response_model=DocumentOut)
def revise(db: DB, user: Editor, doc_id: int, body: RestoreIn | None = None):
    versioning.revise(db, _load(db, doc_id), user, body.comment if body else "")
    db.commit()
    db.expire_all()
    return _full(db, doc_id)


@router.post("/{doc_id}/obsolete", response_model=DocumentOut)
def obsolete(db: DB, user: Admin, doc_id: int):
    versioning.obsolete(db, _load(db, doc_id), user)
    db.commit()
    db.expire_all()
    return _full(db, doc_id)


def _stream(key: str, filename: str, content_type: str, inline: bool) -> StreamingResponse:
    disposition = "inline" if inline else "attachment"
    ascii_name = filename.encode("ascii", "ignore").decode() or "file"
    headers = {
        "Content-Disposition": f"{disposition}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}",
        "Cache-Control": "private, max-age=3600",
    }
    return StreamingResponse(get_storage().open_stream(key), media_type=content_type, headers=headers)


# 檢視者可以在網頁預覽（inline）的非 PDF 格式：3D 模型與圖片；其他原檔（DWG、SLDPRT…）只給工程師以上
PREVIEW_EXTS = {".step", ".stp", ".stl", ".glb", ".gltf", ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg"}


def deliver(db, user, doc: Document, v: DocumentVersion, key: str, filename: str, content_type: str, inline: bool, original: bool, **extra):
    """送出檔案（P13）：PDF 依設定蓋浮水印；original=True 為無浮水印原檔，只限工程師與管理員。"""
    from fastapi.responses import Response

    mode = "preview" if inline else "download"
    pdf = watermark.is_pdf(filename) or content_type == "application/pdf"
    allowed = watermark.can_download_original(user)
    if original:
        if not allowed:
            raise HTTPException(403, "只有工程師與管理員可以下載原檔")
        audit.log(db, user, "download_original", "document", doc.id, version=v.label, **extra)
        db.commit()
        return _stream(key, filename, content_type, inline)
    if not pdf:
        if not allowed and not (inline and PurePath(filename).suffix.lower() in PREVIEW_EXTS):
            raise HTTPException(403, "沒有權限下載原檔；請下載 PDF（有浮水印）")
        audit.log(db, user, mode, "document", doc.id, version=v.label, **extra)
        db.commit()
        return _stream(key, filename, content_type, inline)
    cfg = watermark.get(db)
    wm = cfg["enabled"] and bool(cfg["apply"].get(mode))
    planned = approval_stamp.plan(db, doc, v)  # P24：已發行版本先蓋核准章，再蓋浮水印
    if wm or planned:
        try:
            data = get_storage().read_bytes(key)
            if planned:
                data = approval_stamp.apply(db, doc, v, data, planned)
            if wm:
                data = watermark.apply_to(cfg, mode, doc, v, user, data)
        except watermark.WatermarkError as e:
            if not allowed:
                raise HTTPException(422, f"{e}；請洽工程師或管理員")
            log.warning("浮水印或核准章失敗，改送原檔：%s %s", doc.full_number, e)
        else:
            marks = {"watermark": True} if wm else {}
            if planned:
                marks["approval_stamp"] = True
            audit.log(db, user, mode, "document", doc.id, version=v.label, **marks, **extra)
            db.commit()
            ascii_name = filename.encode("ascii", "ignore").decode() or "file"
            disposition = "inline" if inline else "attachment"
            return Response(
                data,
                media_type="application/pdf",
                headers={
                    "Content-Disposition": f"{disposition}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}",
                    "Cache-Control": "no-store",
                },
            )
    audit.log(db, user, mode, "document", doc.id, version=v.label, **extra)
    db.commit()
    return _stream(key, filename, content_type, inline)


@router.get("/{doc_id}/versions/{version_id}/download")
def download(db: DB, user: CurrentUser, doc_id: int, version_id: int, inline: bool = False, original: bool = False):
    doc = _load(db, doc_id)
    v = _version(doc, version_id)
    return deliver(db, user, doc, v, v.file.storage_key, v.filename, v.content_type, inline, original)


@router.get("/{doc_id}/versions/{version_id}/thumbnail")
def thumbnail(db: DB, _: CurrentUser, doc_id: int, version_id: int):
    v = _version(_load(db, doc_id), version_id)
    if not v.file.thumbnail_key:
        raise HTTPException(404, "沒有縮圖")
    return _stream(v.file.thumbnail_key, "thumbnail.png", "image/png", True)


@router.get("/{doc_id}/history", response_model=list[AuditOut])
def history(db: DB, _: CurrentUser, doc_id: int):
    _load(db, doc_id)
    return db.scalars(
        select(AuditLog)
        .where(AuditLog.entity_type == "document", AuditLog.entity_id == doc_id)
        .options(selectinload(AuditLog.user))
        .order_by(AuditLog.id.desc())
        .limit(200)
    ).all()


@router.post("/{doc_id}/versions/{version_id}/content", response_model=VersionOut)
def redo_content(db: DB, user: Admin, doc_id: int, version_id: int):
    """管理員「重新辨識」：清掉內容狀態，背景工作重新抽取（含 OCR）。"""
    doc = _load(db, doc_id)
    v = _version(doc, version_id)
    if v.id not in {doc.latest_version.id, (doc.latest_released_version or doc.latest_version).id}:
        raise HTTPException(422, "只有最新版本與最新發行版本會建立檔案內容")
    v.content_status = ""
    audit.log(db, user, "content_redo", "document", doc.id, version=v.label)
    db.commit()
    db.refresh(v)
    return VersionOut.build(v)

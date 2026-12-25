"""CAD Worker（P6）：SolidWorks、AutoCAD DWG 原檔的轉檔工作佇列。

流程：原檔上傳或簽入 → enqueue 建立工作 → Windows 上的 Worker 定期 claim 領工作、下載原檔與參考檔
→ 用 CAD 讀 BOM、屬性並轉出 PDF／STEP／STL／PNG → complete 回寫；失敗回報 fail，超過次數標成失敗。
Worker 當掉時租約（lease）到期，工作自動回到佇列。
"""

import hashlib
import io
import logging
from datetime import timedelta
from pathlib import PurePath

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    CadJob,
    CadJobStatus,
    Document,
    DocType,
    DocumentVersion,
    FileObject,
    Rendition,
    SystemSetting,
    User,
    utcnow,
)
from app.services import audit
from app.services.versioning import VersioningError
from app.storage import get_storage

log = logging.getLogger("pdm.cad")

CAD_KINDS = {".sldprt": "sw_part", ".sldasm": "sw_assembly", ".slddrw": "sw_drawing", ".dwg": "dwg"}
KIND_LABELS = {"sw_part": "SolidWorks 零件", "sw_assembly": "SolidWorks 組立", "sw_drawing": "SolidWorks 工程圖", "dwg": "AutoCAD 圖面"}
RENDITION_KINDS = {"pdf": "application/pdf", "step": "application/step", "stl": "model/stl", "png": "image/png"}
MAX_ATTEMPTS = 3
LEASE_SECONDS = 600
MAX_REFERENCES = 500
OLDER_NAMES = 2
SETTINGS_KEY = "cad"
WORKERS_KEY = "cad_workers"

# SolidWorks 自訂屬性 → PDM 欄位（title、description 或 attr:屬性名）
DEFAULT_SETTINGS: dict = {
    "property_map": [
        {"property": "描述", "field": "title"},
        {"property": "Description", "field": "title"},
        {"property": "名稱", "field": "title"},
        {"property": "材質", "field": "attr:材質"},
        {"property": "Material", "field": "attr:材質"},
        {"property": "表面處理", "field": "attr:表面處理"},
        {"property": "Finish", "field": "attr:表面處理"},
        {"property": "設計者", "field": "attr:設計者"},
        {"property": "DrawnBy", "field": "attr:設計者"},
    ],
    "auto_apply_empty": True,
    "bom_policy": "overwrite",  # overwrite：CAD 為準；if_empty：只在 BOM 空白時寫入
}
FIELD_LABELS = {"title": "名稱", "description": "說明"}


def kind_of(filename: str) -> str | None:
    return CAD_KINDS.get(PurePath(filename).suffix.lower())


# ---------------------------------------------------------------- 設定


def get_settings(db: Session) -> dict:
    row = db.get(SystemSetting, SETTINGS_KEY)
    out = dict(DEFAULT_SETTINGS)
    if row:
        out.update({k: v for k, v in row.value.items() if k in DEFAULT_SETTINGS})
    return out


def save_settings(db: Session, value: dict, user: User) -> dict:
    cfg = {**get_settings(db), **{k: v for k, v in value.items() if k in DEFAULT_SETTINGS}}
    rows = []
    for m in cfg["property_map"] or []:
        prop, field = str(m.get("property", "")).strip(), str(m.get("field", "")).strip()
        if not prop and not field:
            continue
        if not prop or not (field in FIELD_LABELS or (field.startswith("attr:") and len(field) > 5)):
            raise VersioningError(422, f"屬性對照「{prop or '（空白）'}」：欄位要是 title、description 或 attr:屬性名稱")
        rows.append({"property": prop, "field": field})
    if cfg["bom_policy"] not in ("overwrite", "if_empty"):
        raise VersioningError(422, "BOM 回寫政策只能是 overwrite 或 if_empty")
    cfg = {"property_map": rows, "auto_apply_empty": bool(cfg["auto_apply_empty"]), "bom_policy": cfg["bom_policy"]}
    row = db.get(SystemSetting, SETTINGS_KEY) or SystemSetting(key=SETTINGS_KEY)
    row.value = cfg
    row.updated_by_id = user.id
    db.add(row)
    audit.log(db, user, "cad_settings", "cad", None, bom_policy=cfg["bom_policy"], mappings=len(rows))
    return cfg


# ---------------------------------------------------------------- 建立工作


def enqueue(db: Session, version: DocumentVersion) -> CadJob | None:
    """原檔上傳或簽入後呼叫（commit 之後）。同內容已轉過時直接套用上次的結果。"""
    kind = kind_of(version.filename)
    if not kind:
        return None
    if db.scalar(select(CadJob.id).where(CadJob.version_id == version.id)):
        return None
    job = CadJob(version_id=version.id, file_id=version.file_id, kind=kind)
    db.add(job)
    db.flush()
    done = _done_job_for_file(db, version.file_id, exclude=job.id)
    if done:
        _finish_from(db, job, done)
    return job


def schedule(db: Session, version: DocumentVersion) -> None:
    """給 API 的 _after_commit 使用：建立工作並 commit；失敗不影響上傳。"""
    try:
        if enqueue(db, version):
            db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
        log.exception("建立 CAD 工作失敗：版本 #%s", version.id)


def _done_job_for_file(db: Session, file_id: int, exclude: int | None = None) -> CadJob | None:
    q = select(CadJob).where(CadJob.file_id == file_id, CadJob.status == CadJobStatus.done)
    if exclude:
        q = q.where(CadJob.id != exclude)
    return db.scalars(q.order_by(CadJob.id.desc()).limit(1)).first()


def _finish_from(db: Session, job: CadJob, done: CadJob) -> None:
    """同內容的檔案已轉過：衍生檔共用（以 file_id 為單位），BOM 與屬性套用到這個版本。"""
    job.result = done.result
    job.status = CadJobStatus.done
    job.worker_name = done.worker_name
    job.started_at = job.finished_at = utcnow()
    _apply_result(db, job, done.result or {})


def requeue_missing(db: Session) -> int:
    """回補既有圖檔：各文件最新版本是 CAD 原檔、還沒有工作的，全部排入佇列。"""
    n = 0
    for doc in db.scalars(select(Document)).all():
        v = doc.latest_version
        if v and kind_of(v.filename) and enqueue(db, v):
            n += 1
    return n


def retry(db: Session, job: CadJob) -> None:
    if job.status == CadJobStatus.running:
        raise VersioningError(409, "工作處理中")
    job.status = CadJobStatus.pending
    job.attempts = 0
    job.error = ""
    job.lease_until = None


# ---------------------------------------------------------------- Worker：領工作


def _touch_worker(db: Session, name: str, info: dict) -> None:
    row = db.get(SystemSetting, WORKERS_KEY) or SystemSetting(key=WORKERS_KEY, value={})
    workers = dict(row.value or {})
    workers[name] = {**info, "last_seen": utcnow().isoformat()}
    row.value = workers
    db.add(row)


def claim(db: Session, worker: str, info: dict | None = None) -> CadJob | None:
    """領一件工作：最舊的 pending，或租約已過期的 running。"""
    worker = (worker or "worker")[:100]
    _touch_worker(db, worker, info or {})
    now = utcnow()
    while True:
        q = (
            select(CadJob)
            .where(
                (CadJob.status == CadJobStatus.pending)
                | ((CadJob.status == CadJobStatus.running) & (CadJob.lease_until < now))
            )
            .order_by(CadJob.id)
            .limit(1)
        )
        kinds = [k for k in (info or {}).get("kinds") or [] if k in KIND_LABELS]
        if kinds:  # Worker 只領自己有轉接器的種類
            q = q.where(CadJob.kind.in_(kinds))
        if db.bind.dialect.name == "postgresql":
            q = q.with_for_update(skip_locked=True)
        job = db.scalars(q).first()
        if not job:
            db.commit()
            return None
        if job.status == CadJobStatus.running:  # 前一個 Worker 沒回應
            job.error = f"Worker {job.worker_name} 逾時未回報"
            if job.attempts >= MAX_ATTEMPTS:
                job.status = CadJobStatus.failed
                job.finished_at = now
                continue
        done = _done_job_for_file(db, job.file_id, exclude=job.id)
        if done:  # 同內容剛被別的工作轉好
            _finish_from(db, job, done)
            continue
        job.status = CadJobStatus.running
        job.attempts += 1
        job.worker_name = worker
        job.started_at = now
        job.lease_until = now + timedelta(seconds=LEASE_SECONDS)
        db.commit()
        return job


def heartbeat(db: Session, job: CadJob, attempt: int) -> None:
    _check_running(job, attempt)
    job.lease_until = utcnow() + timedelta(seconds=LEASE_SECONDS)


def _check_running(job: CadJob, attempt: int) -> None:
    if job.status != CadJobStatus.running or job.attempts != attempt:
        raise VersioningError(409, "這件工作已逾時並交給其他 Worker，或已經結束")


def _file_entry(v: DocumentVersion, role: str) -> dict:
    return {"file_id": v.file_id, "filename": v.filename, "size": v.file.size, "sha256": v.file.sha256, "role": role}


def references(db: Session, job: CadJob) -> list[dict]:
    """Worker 要一起下載的參考檔（用原始檔名放在同一資料夾，SolidWorks 依檔名找到參考件）。"""
    from app.services import bom

    v = job.version
    doc = v.document
    out: dict[int, dict] = {}
    roots: list[Document] = []
    older: list[DocumentVersion] = []
    if job.kind == "sw_drawing" and doc.doc_number:
        roots = db.scalars(
            select(Document).where(Document.doc_number == doc.doc_number, Document.doc_type == DocType.model_3d, Document.id != doc.id)
        ).all()
        for d in roots:
            lv = d.latest_version
            if lv and kind_of(lv.filename) in ("sw_part", "sw_assembly"):
                out.setdefault(lv.file_id, _file_entry(lv, "model"))
            older.extend(_older_names(d))  # 工程圖可能還在參照改版前的檔名
    elif job.kind == "sw_assembly":
        roots = [doc]
    seen: set[int] = set()
    stack = list(roots)
    while stack and len(out) < MAX_REFERENCES:
        d = stack.pop()
        if d.id in seen:
            continue
        seen.add(d.id)
        sv = v if d.id == doc.id else d.latest_version
        for ln in sv.bom_lines if sv else []:
            child = ln.child_document
            if not child:
                continue
            cv = child.latest_version
            if cv and kind_of(cv.filename) in ("sw_part", "sw_assembly"):
                out.setdefault(cv.file_id, _file_entry(cv, "component"))
            older.extend(_older_names(child, bom.referenced_version(ln, sv)))
            stack.append(child)
    # 改版另存新檔名時，組合件可能還在找舊檔名：最新版都放好之後再補舊檔名的版本
    for cv in older:
        if len(out) >= MAX_REFERENCES:
            break
        out.setdefault(cv.file_id, _file_entry(cv, "component"))
    out.pop(v.file_id, None)
    return list(out.values())


def _older_names(child: Document, used=None) -> list[DocumentVersion]:
    """子件的其他檔名：組合件使用的那一版（bom.Used），以及最近兩個不同檔名的版本。"""
    out = [used.version] if used else []
    if not child.versions:
        return out
    names = {child.latest_version.filename.lower()}
    for cv in reversed(child.versions):
        if len(names) > OLDER_NAMES:
            break
        if cv.filename.lower() not in names:
            names.add(cv.filename.lower())
            out.append(cv)
    return [cv for cv in out if kind_of(cv.filename) in ("sw_part", "sw_assembly")]


def job_payload(db: Session, job: CadJob) -> dict:
    v = job.version
    doc = v.document
    return {
        "id": job.id,
        "attempt": job.attempts,
        "kind": job.kind,
        "lease_seconds": LEASE_SECONDS,
        "document": {"id": doc.id, "number": doc.full_number, "title": doc.title, "doc_type": doc.doc_type.value},
        "version": {"id": v.id, "label": v.label, "revision": v.revision},
        "file": _file_entry(v, "main"),
        "references": references(db, job),
        "property_names": sorted({m["property"] for m in get_settings(db)["property_map"]}),
    }


def allowed_file(db: Session, file_id: int) -> bool:
    """Worker 只能下載處理中工作的原檔與參考檔。"""
    for job in db.scalars(select(CadJob).where(CadJob.status == CadJobStatus.running)).all():
        if job.file_id == file_id or any(r["file_id"] == file_id for r in references(db, job)):
            return True
    return False


# ---------------------------------------------------------------- Worker：回寫結果


def _store_bytes(db: Session, data: bytes, content_type: str) -> FileObject:
    sha = hashlib.sha256(data).hexdigest()
    fo = db.scalar(select(FileObject).where(FileObject.sha256 == sha))
    if fo:
        return fo
    from app.storage import object_key

    key = object_key(sha)
    get_storage().put_bytes(key, data, content_type)
    fo = FileObject(sha256=sha, size=len(data), storage_key=key, preview_status="none")
    db.add(fo)
    db.flush()
    return fo


def _thumbnail(db: Session, original: FileObject, files: dict[str, bytes]) -> None:
    from app.services.previews import _image_thumb, _pdf_thumb

    try:
        if "png" in files:
            thumb = _image_thumb(files["png"])
        elif "pdf" in files:
            thumb = _pdf_thumb(files["pdf"])
        else:
            return
    except Exception:  # noqa: BLE001
        log.exception("CAD 縮圖失敗：檔案 #%s", original.id)
        return
    key = f"thumbnails/{original.sha256}.png"
    get_storage().put_bytes(key, thumb, "image/png")
    original.thumbnail_key = key
    original.preview_status = "done"


def _geometry(db: Session, original: FileObject, stl: bytes) -> None:
    from app.services.ai import similar

    try:
        sig = similar.signature_from_triangles(similar.parse_stl(stl))
    except Exception:  # noqa: BLE001
        log.warning("CAD STL 無法計算外形特徵：檔案 #%s", original.id)
        return
    similar.save_signature(db, original.id, sig, "server")


def complete(db: Session, job: CadJob, attempt: int, result: dict, files: dict[str, bytes]) -> None:
    _check_running(job, attempt)
    unknown = set(files) - set(RENDITION_KINDS)
    if unknown:
        raise VersioningError(422, f"不支援的衍生檔：{'、'.join(sorted(unknown))}")
    original = job.file
    for kind, data in files.items():
        if not data:
            continue
        fo = _store_bytes(db, data, RENDITION_KINDS[kind])
        row = db.scalar(select(Rendition).where(Rendition.file_id == original.id, Rendition.kind == kind))
        if row:
            row.rendition_file_id = fo.id
            row.created_at = utcnow()
        else:
            db.add(Rendition(file_id=original.id, kind=kind, rendition_file_id=fo.id))
    _thumbnail(db, original, files)
    if files.get("stl"):
        _geometry(db, original, files["stl"])
    clean = {
        "bom": result.get("bom") if isinstance(result.get("bom"), list) else None,
        "properties": {str(k): str(v) for k, v in (result.get("properties") or {}).items() if v not in (None, "")},
        "notes": [str(n) for n in result.get("notes") or []][:50],
    }
    job.result = clean
    job.status = CadJobStatus.done
    job.error = ""
    job.finished_at = utcnow()
    job.lease_until = None
    db.flush()
    _apply_result(db, job, clean)
    audit.log(
        db,
        None,
        "cad_convert",
        "document",
        job.version.document_id,
        version=job.version.label,
        worker=job.worker_name,
        files=sorted(files),
        bom_lines=len(clean["bom"] or []),
    )


def fail(db: Session, job: CadJob, attempt: int, error: str, permanent: bool = False) -> None:
    _check_running(job, attempt)
    job.error = (error or "未知錯誤")[:4000]
    job.lease_until = None
    if permanent or job.attempts >= MAX_ATTEMPTS:
        job.status = CadJobStatus.failed
        job.finished_at = utcnow()
    else:
        job.status = CadJobStatus.pending


# ---------------------------------------------------------------- 套用 BOM 與屬性


def _worker_user(db: Session) -> User | None:
    """回寫 BOM、套用屬性時記錄的使用者：建立 CAD Worker 金鑰的管理員；找不到時用第一位管理員。"""
    from app.models import ApiKey, Role

    keys = db.scalars(select(ApiKey).where(ApiKey.is_active.is_(True)).order_by(ApiKey.last_used_at.desc().nulls_last())).all()
    for k in keys:
        if "cad_worker" in (k.scopes or []):
            return k.created_by
    return db.scalars(select(User).where(User.role == Role.admin).order_by(User.id)).first()


def _apply_result(db: Session, job: CadJob, result: dict) -> None:
    from app.services import bom

    v = job.version
    doc = v.document
    user = _worker_user(db)
    if not user:
        return
    cfg = get_settings(db)
    rows = result.get("bom")
    if job.kind == "sw_assembly" and rows is not None:
        has_bom = bool(v.bom_lines)
        frozen = bool(v.released_at) and has_bom
        if not frozen and (cfg["bom_policy"] == "overwrite" or not has_bom):
            try:
                bom.replace_lines(db, doc, v, rows, user, "cad")
            except VersioningError as e:
                job.error = f"BOM 未寫入：{e.message}"
        elif has_bom:
            bom.fill_file_names(db, v, rows)
    props = result.get("properties") or {}
    if props and cfg["property_map"]:
        _apply_properties(db, user, job, props, cfg)


def _apply_properties(db: Session, user: User, job: CadJob, props: dict, cfg: dict) -> None:
    from app.services.ai import extract

    lowered = {k.strip().lower(): v for k, v in props.items()}
    fields, data, seen = [], {}, set()
    for m in cfg["property_map"]:
        value = lowered.get(m["property"].strip().lower())
        if not value or m["field"] in seen:
            continue
        seen.add(m["field"])
        key = f"f{len(fields)}"
        label = FIELD_LABELS.get(m["field"]) or m["field"][5:]
        fields.append((key, label, m["field"]))
        data[key] = value
    if not fields:
        return
    doc = job.version.document
    out = extract.make_suggestions(db, user, "document", doc, job.version, fields, data, "cad")
    if cfg["auto_apply_empty"]:
        for s in out["created"]:
            if not s.current_value.strip():
                try:
                    extract.accept(db, user, s)
                except VersioningError:
                    pass  # 例如文件被別人簽出：留著讓人工處理


# ---------------------------------------------------------------- 狀態


def version_status(v: DocumentVersion) -> dict | None:
    """給版本 API：最新一件工作的狀態與衍生檔清單。"""
    job = v.cad_jobs[-1] if v.cad_jobs else None
    if not job:
        return None
    return {
        "job_id": job.id,
        "status": job.status.value,
        "kind": job.kind,
        "error": job.error,
        "attempts": job.attempts,
        "finished_at": job.finished_at,
        "notes": (job.result or {}).get("notes", []),
    }


def status(db: Session) -> dict:
    counts = dict(db.execute(select(CadJob.status, func.count()).group_by(CadJob.status)).all())
    row = db.get(SystemSetting, WORKERS_KEY)
    workers = [{"name": k, **v} for k, v in sorted((row.value or {}).items())] if row else []
    failed = db.scalars(select(CadJob).where(CadJob.status == CadJobStatus.failed).order_by(CadJob.id.desc()).limit(100)).all()
    running = db.scalars(select(CadJob).where(CadJob.status == CadJobStatus.running).order_by(CadJob.id)).all()
    return {
        "counts": {s.value: int(counts.get(s, 0)) for s in CadJobStatus},
        "workers": workers,
        "failed": [job_brief(j) for j in failed],
        "running": [job_brief(j) for j in running],
    }


def job_brief(j: CadJob) -> dict:
    doc = j.version.document
    return {
        "id": j.id,
        "document_id": doc.id,
        "number": doc.full_number,
        "title": doc.title,
        "filename": j.version.filename,
        "kind": j.kind,
        "status": j.status.value,
        "attempts": j.attempts,
        "worker_name": j.worker_name,
        "error": j.error,
        "created_at": j.created_at,
        "started_at": j.started_at,
        "finished_at": j.finished_at,
    }


def read_upload(fp) -> bytes:
    buf = io.BytesIO()
    while chunk := fp.read(1024 * 1024):
        buf.write(chunk)
    return buf.getvalue()

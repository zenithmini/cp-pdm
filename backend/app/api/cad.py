"""CAD Worker（P6）：Worker 領工作、下載原檔、回寫結果；管理員看佇列與設定；使用者下載衍生檔。"""

import json
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field

from app.api.bom import CadWorkerKey
from app.api.documents import _load, _stream, _version, deliver
from app.deps import DB, Admin, CurrentUser
from app.models import CadJob, FileObject
from app.services import audit, cad

router = APIRouter(tags=["cad"])

MAX_RENDITION_BYTES = 500 * 1024 * 1024


def _job(db, job_id: int) -> CadJob:
    job = db.get(CadJob, job_id)
    if not job:
        raise HTTPException(404, "找不到 CAD 工作")
    return job


# ---------------------------------------------------------------- Worker 用（cad_worker 金鑰）


class ClaimIn(BaseModel):
    worker_name: str = Field(min_length=1, max_length=100)
    version: str = ""
    kinds: list[str] = Field(default_factory=list)  # Worker 能處理的種類；空白＝全部


@router.post("/api/cad/jobs/claim")
def claim(db: DB, _: CadWorkerKey, body: ClaimIn):
    """領一件工作；沒有工作時回 204。"""
    job = cad.claim(db, body.worker_name, {"version": body.version, "kinds": body.kinds})
    if not job:
        return Response(status_code=204)
    return cad.job_payload(db, job)


@router.get("/api/cad/files/{file_id}")
def worker_file(db: DB, _: CadWorkerKey, file_id: int):
    if not cad.allowed_file(db, file_id):
        raise HTTPException(403, "只能下載處理中工作的原檔與參考檔")
    fo = db.get(FileObject, file_id)
    db.commit()
    return _stream(fo.storage_key, f"{fo.sha256}.bin", "application/octet-stream", False)


class AttemptIn(BaseModel):
    attempt: int


@router.post("/api/cad/jobs/{job_id}/heartbeat")
def heartbeat(db: DB, _: CadWorkerKey, job_id: int, body: AttemptIn):
    job = _job(db, job_id)
    cad.heartbeat(db, job, body.attempt)
    db.commit()
    return {"lease_until": job.lease_until}


@router.post("/api/cad/jobs/{job_id}/complete")
def complete(
    db: DB,
    _: CadWorkerKey,
    job_id: int,
    attempt: Annotated[int, Form()],
    result: Annotated[str, Form()] = "{}",
    pdf: Annotated[UploadFile | None, File()] = None,
    step: Annotated[UploadFile | None, File()] = None,
    stl: Annotated[UploadFile | None, File()] = None,
    png: Annotated[UploadFile | None, File()] = None,
):
    """回寫結果：result 是 JSON（bom、properties、notes），衍生檔以 multipart 上傳。"""
    job = _job(db, job_id)
    try:
        data = json.loads(result or "{}")
        if not isinstance(data, dict):
            raise ValueError
    except ValueError:
        raise HTTPException(422, "result 必須是 JSON 物件") from None
    files: dict[str, bytes] = {}
    for kind, up in {"pdf": pdf, "step": step, "stl": stl, "png": png}.items():
        if up is None:
            continue
        content = cad.read_upload(up.file)
        if len(content) > MAX_RENDITION_BYTES:
            raise HTTPException(413, f"{kind} 檔案太大")
        files[kind] = content
    cad.complete(db, job, attempt, data, files)
    db.commit()
    return cad.job_brief(job)


class FailIn(BaseModel):
    attempt: int
    error: str = Field(max_length=4000)
    permanent: bool = False


@router.post("/api/cad/jobs/{job_id}/fail")
def fail(db: DB, _: CadWorkerKey, job_id: int, body: FailIn):
    job = _job(db, job_id)
    cad.fail(db, job, body.attempt, body.error, body.permanent)
    db.commit()
    return cad.job_brief(job)


# ---------------------------------------------------------------- 管理員


@router.get("/api/cad/status")
def status(db: DB, _: Admin):
    return cad.status(db)


@router.post("/api/cad/jobs/{job_id}/retry")
def retry(db: DB, user: Admin, job_id: int):
    job = _job(db, job_id)
    cad.retry(db, job)
    audit.log(db, user, "cad_retry", "document", job.version.document_id, job=job.id)
    db.commit()
    return cad.job_brief(job)


@router.post("/api/documents/{doc_id}/versions/{version_id}/cad/retry")
def retry_version(db: DB, user: Admin, doc_id: int, version_id: int):
    """文件頁的「重新轉檔」：已有工作就重試，沒有就建立。"""
    v = _version(_load(db, doc_id), version_id)
    if not cad.kind_of(v.filename):
        raise HTTPException(422, "這個檔案不是 SolidWorks 或 DWG 原檔")
    job = v.cad_jobs[-1] if v.cad_jobs else None
    if job:
        if job.status.value == "done":
            job.result = {}
        cad.retry(db, job)
    else:
        job = cad.enqueue(db, v)
    audit.log(db, user, "cad_retry", "document", doc_id, version=v.label)
    db.commit()
    return cad.job_brief(job)


@router.post("/api/cad/requeue")
def requeue(db: DB, user: Admin):
    n = cad.requeue_missing(db)
    audit.log(db, user, "cad_requeue", "cad", None, jobs=n)
    db.commit()
    return {"queued": n}


@router.get("/api/cad/settings")
def get_settings(db: DB, _: Admin):
    return cad.get_settings(db)


@router.put("/api/cad/settings")
def put_settings(db: DB, user: Admin, body: dict):
    cfg = cad.save_settings(db, body, user)
    db.commit()
    return cfg


# ---------------------------------------------------------------- 使用者：衍生檔


@router.get("/api/documents/{doc_id}/versions/{version_id}/rendition/{kind}")
def rendition(
    db: DB, user: CurrentUser, doc_id: int, version_id: int, kind: str, download: bool = Query(False), original: bool = Query(False)
):
    doc = _load(db, doc_id)
    v = _version(doc, version_id)
    row = next((r for r in v.file.renditions if r.kind == kind), None)
    if not row:
        raise HTTPException(404, "沒有這個預覽檔")
    stem = v.filename.rsplit(".", 1)[0]
    # PDF 依設定蓋浮水印；STEP／STL／PNG 只能預覽，用附件下載限工程師以上（P13）
    return deliver(db, user, doc, v, row.rendition_file.storage_key, f"{stem}.{kind}", cad.RENDITION_KINDS[kind], not download, original, rendition=kind)


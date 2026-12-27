"""工作附件（P108）：照片、報價單、會議紀錄等參考資料。正式圖面與規範請放文件庫，才有版次與審核。"""

import mimetypes
import uuid
from pathlib import Path
from typing import BinaryIO

from sqlalchemy.orm import Session

from app.models import User, WorkTask, WorkTaskFile
from app.services import audit, work_tasks
from app.services.work_error import TaskError
from app.storage import get_storage, spool_upload

MAX_MB = 50
MAX_FILES = 30
INLINE = {"image/png", "image/jpeg", "image/gif", "image/webp", "application/pdf"}  # 其他一律下載，避免瀏覽器執行內容


def clean_name(filename: str) -> str:
    name = (filename or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    name = "".join(c for c in name if c.isprintable())
    if len(name) > 200:  # 保留副檔名
        stem, dot, ext = name.rpartition(".")
        name = f"{stem[:180]}{dot}{ext[:19]}" if dot else name[:200]
    return name or "附件"


def out(f: WorkTaskFile, user: User, task: WorkTask) -> dict:
    return {"id": f.id, "name": f.name, "size": f.size, "inline": f.ctype in INLINE, "by": f.by.display_name if f.by else "", "at": f.at,
            "can_delete": f.by_id == user.id or work_tasks.can_edit(user, task)}


def put(task_id: int, path: Path, name: str) -> tuple[str, str]:
    """存進儲存空間，回傳（位置, 內容類型）。"""
    ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
    ext = name.rsplit(".", 1)[-1].lower()[:10] if "." in name else "bin"
    key = f"tasks/{task_id}/{uuid.uuid4().hex}.{ext if ext.isalnum() else 'bin'}"
    get_storage().put(key, path, ctype)
    return key, ctype


def add(db: Session, user: User, t: WorkTask, src: BinaryIO, filename: str) -> WorkTaskFile:
    if not work_tasks.can_report(user, t):
        raise TaskError(403, "只有這項工作的負責人、協作者與派工的人可以加附件")
    if t.status == "cancelled":
        raise TaskError(409, "工作已取消")
    if len(t.files) >= MAX_FILES:
        raise TaskError(409, f"每項工作最多 {MAX_FILES} 個附件")
    try:
        path, _, size = spool_upload(src, MAX_MB * 1024 * 1024)
    except ValueError as e:
        raise TaskError(413, f"單一附件上限 {MAX_MB} MB；較大的檔案請放文件庫") from e
    try:
        if not size:
            raise TaskError(422, "檔案是空的")
        name = clean_name(filename)
        key, ctype = put(t.id, path, name)
    finally:
        path.unlink(missing_ok=True)
    f = WorkTaskFile(task_id=t.id, key=key, name=name, ctype=ctype, size=size, by_id=user.id)
    db.add(f)
    db.flush()
    audit.log(db, user, "task_file_add", "work_task", t.id, title=t.title, file=name)
    return f


def get(db: Session, user: User, fid: int) -> tuple[WorkTaskFile, WorkTask]:
    f = db.get(WorkTaskFile, fid)
    if f is None:
        raise TaskError(404, "找不到附件")
    return f, work_tasks.get(db, user, f.task_id)  # 看不到這項工作就回 404


def remove(db: Session, user: User, f: WorkTaskFile, t: WorkTask) -> str:
    """刪除紀錄，回傳儲存位置；呼叫端 commit 之後再刪實體檔案。"""
    if f.by_id != user.id and not work_tasks.can_edit(user, t):
        raise TaskError(403, "只有上傳的人與派工的人可以刪除附件")
    audit.log(db, user, "task_file_delete", "work_task", t.id, title=t.title, file=f.name)
    key = f.key
    db.delete(f)
    db.flush()
    return key


def drop(keys: list[str]) -> None:
    for k in keys:
        get_storage().delete(k)

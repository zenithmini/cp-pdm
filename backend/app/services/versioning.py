"""版次規則（P1）。

- 建立文件時產生第一個版本 A.1
- 簽出後鎖定，只有簽出人能簽入；每次簽入產生新的 iteration（A.1 → A.2）
- 還原舊版 = 以舊版的檔案建立一個新的 iteration，不會刪除任何歷史
- 只有「工作中」的文件可以修改（發行流程於 P3 加入）
"""

import re
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import CheckOut, Document, DocState, DocType, DocumentVersion, FileObject, Role, User
from app.services import audit
from app.storage import get_storage, object_key


class VersioningError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


@dataclass
class Upload:
    """已寫入暫存檔、計算好 hash 的上傳檔案。"""

    path: Path
    sha256: str
    size: int
    filename: str
    content_type: str


def store_file(db: Session, upload: Upload) -> FileObject:
    """存入實體檔案；內容相同（SHA-256 一樣）的檔案只存一份。"""
    existing = db.scalar(select(FileObject).where(FileObject.sha256 == upload.sha256))
    if existing:
        return existing
    key = object_key(upload.sha256)
    get_storage().put(key, upload.path, upload.content_type)
    fo = FileObject(sha256=upload.sha256, size=upload.size, storage_key=key, preview_status="pending")
    db.add(fo)
    db.flush()
    return fo


def _ensure_editable(doc: Document) -> None:
    if doc.state != DocState.in_work:
        raise VersioningError(409, "文件不是「工作中」狀態，不能修改")


def _new_version(
    db: Session,
    doc: Document,
    user: User,
    file: FileObject,
    filename: str,
    content_type: str,
    comment: str,
    restored_from: DocumentVersion | None = None,
) -> DocumentVersion:
    latest = doc.latest_version
    revision = latest.revision if latest else "A"
    iteration = latest.iteration + 1 if latest else 1
    v = DocumentVersion(
        document=doc,
        revision=revision,
        iteration=iteration,
        file=file,
        filename=filename,
        content_type=content_type,
        comment=comment,
        created_by=user,
        restored_from_id=restored_from.id if restored_from else None,
    )
    db.add(v)
    db.flush()
    return v


def validate_doc_number(db: Session, doc_number: str) -> str:
    doc_number = doc_number.strip()
    pattern = get_settings().doc_number_pattern
    if pattern and not re.fullmatch(pattern, doc_number):
        raise VersioningError(422, f"文件編號 {doc_number} 不符合編碼規則")
    if db.scalar(select(Document.id).where(Document.doc_number == doc_number)):
        raise VersioningError(409, f"文件編號 {doc_number} 已存在")
    return doc_number


def create_document(
    db: Session,
    user: User,
    *,
    title: str,
    doc_type: DocType,
    upload: Upload,
    description: str = "",
    project_id: int | None = None,
    category_id: int | None = None,
    attributes: dict | None = None,
    comment: str = "",
    doc_number: str | None = None,
) -> Document:
    """建立文件。doc_number 有填就沿用（公司現有編碼），沒填就自動編 DOC-000001。"""
    manual_number = validate_doc_number(db, doc_number) if doc_number and doc_number.strip() else None
    doc = Document(
        title=title,
        doc_type=doc_type,
        description=description,
        project_id=project_id,
        category_id=category_id,
        attributes=attributes or {},
        created_by=user,
    )
    db.add(doc)
    db.flush()
    doc.doc_number = manual_number or f"DOC-{doc.id:06d}"
    file = store_file(db, upload)
    v = _new_version(db, doc, user, file, upload.filename, upload.content_type, comment or "初版")
    audit.log(db, user, "create", "document", doc.id, version=v.label, filename=upload.filename)
    return doc


def checkout(db: Session, doc: Document, user: User, note: str = "") -> CheckOut:
    _ensure_editable(doc)
    if doc.checkout:
        if doc.checkout.user_id == user.id:
            return doc.checkout
        raise VersioningError(409, f"文件已被 {doc.checkout.user.display_name} 簽出")
    co = CheckOut(document=doc, user=user, note=note)
    db.add(co)
    db.flush()
    audit.log(db, user, "checkout", "document", doc.id)
    return co


def undo_checkout(db: Session, doc: Document, user: User) -> None:
    """取消簽出。簽出人本人或管理員（強制解鎖）可以執行。"""
    co = doc.checkout
    if not co:
        raise VersioningError(409, "文件沒有被簽出")
    if co.user_id != user.id and user.role != Role.admin:
        raise VersioningError(403, "只有簽出人或管理員可以取消簽出")
    forced = co.user_id != user.id
    doc.checkout = None
    db.flush()
    audit.log(db, user, "force_unlock" if forced else "undo_checkout", "document", doc.id)


def checkin(
    db: Session,
    doc: Document,
    user: User,
    upload: Upload,
    comment: str = "",
    keep_checked_out: bool = False,
) -> DocumentVersion:
    _ensure_editable(doc)
    if not doc.checkout or doc.checkout.user_id != user.id:
        raise VersioningError(409, "請先簽出文件再簽入")
    file = store_file(db, upload)
    v = _new_version(db, doc, user, file, upload.filename, upload.content_type, comment)
    if not keep_checked_out:
        doc.checkout = None
    db.flush()
    audit.log(db, user, "checkin", "document", doc.id, version=v.label, filename=upload.filename)
    return v


def restore(db: Session, doc: Document, version: DocumentVersion, user: User, comment: str = "") -> DocumentVersion:
    """以舊版內容建立新的 iteration。"""
    _ensure_editable(doc)
    if version.document_id != doc.id:
        raise VersioningError(404, "版本不屬於這份文件")
    if doc.checkout and doc.checkout.user_id != user.id:
        raise VersioningError(409, f"文件已被 {doc.checkout.user.display_name} 簽出，不能還原")
    v = _new_version(
        db,
        doc,
        user,
        version.file,
        version.filename,
        version.content_type,
        comment or f"還原自 {version.label}",
        restored_from=version,
    )
    audit.log(db, user, "restore", "document", doc.id, version=v.label, restored_from=version.label)
    return v


# ---------------------------------------------------------------- 發行（P2 簡化版；P3 在前面加上審核流程）

# ASME Y14.35：版次字母不使用 I、O、Q、S、X、Z，避免和數字混淆
REVISION_LETTERS = [c for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if c not in "IOQSXZ"]


def next_revision(rev: str) -> str:
    """A → B … H → J … Y → AA → AB …"""
    digits = [REVISION_LETTERS.index(c) for c in rev]
    i = len(digits) - 1
    while i >= 0:
        if digits[i] < len(REVISION_LETTERS) - 1:
            digits[i] += 1
            return "".join(REVISION_LETTERS[d] for d in digits)
        digits[i] = 0
        i -= 1
    return REVISION_LETTERS[0] + "".join(REVISION_LETTERS[d] for d in digits)


def release(db: Session, doc: Document, user: User) -> DocumentVersion:
    """把最新版本發行成正式版次。發行後唯讀，要修改必須開新版次。"""
    from app.models import utcnow

    if doc.state != DocState.in_work:
        raise VersioningError(409, "只有「工作中」的文件可以發行")
    if doc.checkout:
        raise VersioningError(409, f"文件被 {doc.checkout.user.display_name} 簽出中，請先簽入")
    v = doc.latest_version
    v.released_at = utcnow()
    v.released_by = user
    doc.state = DocState.released
    db.flush()
    audit.log(db, user, "release", "document", doc.id, version=v.label, revision=v.revision)
    return v


def revise(db: Session, doc: Document, user: User, comment: str = "") -> DocumentVersion:
    """已發行的文件開新版次：內容沿用最新發行版，A → B.1，狀態回到工作中。"""
    if doc.state != DocState.released:
        raise VersioningError(409, "只有「已發行」的文件可以開新版次")
    base = doc.latest_released_version
    v = DocumentVersion(
        document=doc,
        revision=next_revision(base.revision),
        iteration=1,
        file=base.file,
        filename=base.filename,
        content_type=base.content_type,
        comment=comment or f"由 {base.revision} 版開新版次",
        created_by=user,
    )
    db.add(v)
    doc.state = DocState.in_work
    db.flush()
    audit.log(db, user, "revise", "document", doc.id, version=v.label, from_revision=base.revision)
    return v


def obsolete(db: Session, doc: Document, user: User) -> None:
    """作廢：保留所有歷史，但不能再簽出或開新版次。"""
    if doc.state == DocState.obsolete:
        raise VersioningError(409, "文件已經作廢")
    if doc.checkout:
        raise VersioningError(409, f"文件被 {doc.checkout.user.display_name} 簽出中，請先簽入或取消簽出")
    doc.state = DocState.obsolete
    db.flush()
    audit.log(db, user, "obsolete", "document", doc.id)

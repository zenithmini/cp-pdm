"""版次規則。

- 正式版次預設是數字 00、01、02…（PDM_REVISION_SCHEME=alpha 可改用 A、B、C…）
- 圖面與 3D 的版次綁定在編號末兩碼：RSH320AB0003 = 主體 RSH320AB00 + 版次 03
- 發行前每次簽入產生新的工作版本（iteration，03.1 → 03.2），只在系統內部使用
- 簽出後鎖定，只有簽出人能簽入；還原舊版 = 以舊版的檔案建立一個新的工作版本，不刪除任何歷史
- 只有「工作中」的文件可以修改；發行後唯讀，要修改必須開新版次（00 → 01）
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
    revision: str | None = None,
) -> DocumentVersion:
    latest = doc.latest_version
    if revision is None:
        revision = latest.revision if latest else revision_start()
    same = [v for v in doc.versions if v.revision == revision]
    iteration = max(v.iteration for v in same) + 1 if same else 1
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
        # 同一個版次的後續工作版本沿用開出這個版次的 ECN
        ecn_id=same[-1].ecn_id if same else None,
    )
    db.add(v)
    # 新的工作版本沿用上一版的 BOM（BOM 屬於版本，發行版的 BOM 因此凍結）
    from app.services import bom

    bom.copy_bom(latest, v)
    db.flush()
    return v


# ---------------------------------------------------------------- 版次與編號

# 版次字母不使用 I、O、Q、S、X、Z，避免和數字 1、0、5、2 或乘號混淆
REVISION_LETTERS = [c for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if c not in "IOQSXZ"]


def revision_start() -> str:
    s = get_settings()
    if s.revision_start:
        return s.revision_start
    return "00" if s.revision_scheme == "numeric" else "A"


def is_numeric_scheme() -> bool:
    return get_settings().revision_scheme == "numeric"


def revision_width() -> int:
    return len(revision_start())


def next_revision(rev: str) -> str:
    """數字制：00 → 01 … 09 → 10；字母制：A → B … H → J … Y → AA → AB …"""
    if rev.isdigit():
        n = int(rev) + 1
        width = len(rev)
        if len(str(n)) > width:
            raise VersioningError(409, f"版次已經到 {rev}，編號末碼放不下下一個版次")
        return f"{n:0{width}d}"
    digits = [REVISION_LETTERS.index(c) for c in rev]
    i = len(digits) - 1
    while i >= 0:
        if digits[i] < len(REVISION_LETTERS) - 1:
            digits[i] += 1
            return "".join(REVISION_LETTERS[d] for d in digits)
        digits[i] = 0
        i -= 1
    return REVISION_LETTERS[0] + "".join(REVISION_LETTERS[d] for d in digits)


def revision_in_number(doc_type: DocType) -> bool:
    """這個類型的文件，版次是否綁定在編號末碼（只有數字制才綁定）。"""
    return is_numeric_scheme() and doc_type.value in get_settings().revision_in_number_set


def revision_key(rev: str) -> tuple:
    """用來比較版次先後。"""
    if rev.isdigit():
        return (0, int(rev))
    return (1, len(rev), [REVISION_LETTERS.index(c) if c in REVISION_LETTERS else 99 for c in rev])


def split_number(full_number: str, doc_type: DocType) -> tuple[str, str | None]:
    """完整圖號拆成（主體, 版次）。RSH320AB0003 → (RSH320AB00, 03)；不綁定版次的類型回傳 (編號, None)。"""
    full_number = full_number.strip()
    if not revision_in_number(doc_type):
        return full_number, None
    w = revision_width()
    tail = full_number[-w:]
    if len(full_number) <= w or not tail.isdigit():
        raise VersioningError(422, f"圖號 {full_number} 的末 {w} 碼必須是版次（例如 …{revision_start()}）")
    return full_number[:-w], tail


def find_by_number(db: Session, number: str, doc_type: DocType) -> Document | None:
    """用完整圖號或編號主體找文件。"""
    number = number.strip()
    doc = db.scalar(select(Document).where(Document.doc_number == number, Document.doc_type == doc_type))
    if doc or not revision_in_number(doc_type):
        return doc
    try:
        base, _ = split_number(number, doc_type)
    except VersioningError:
        return None
    return db.scalar(select(Document).where(Document.doc_number == base, Document.doc_type == doc_type))


def validate_doc_number(db: Session, doc_number: str, doc_type: DocType) -> tuple[str, str | None]:
    """檢查手動輸入的編號，回傳（存進資料庫的編號主體, 起始版次）。編碼規則套用在完整編號上。"""
    doc_number = doc_number.strip()
    pattern = get_settings().doc_number_pattern
    if pattern and not re.fullmatch(pattern, doc_number):
        raise VersioningError(422, f"文件編號 {doc_number} 不符合編碼規則")
    base, revision = split_number(doc_number, doc_type)
    if db.scalar(select(Document.id).where(Document.doc_number == base, Document.doc_type == doc_type)):
        shown = f"圖號主體 {base}" if revision is not None else f"文件編號 {base}"
        raise VersioningError(409, f"{shown} 已存在（同類型的文件不能重複）")
    return base, revision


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
    numbering_mode: str = "upload",
) -> Document:
    """建立文件。doc_number 有填就沿用（公司現有編碼），沒填就自動編號。

    圖面與 3D 填完整圖號 RSH320AB0003：存成主體 RSH320AB00、起始版次 03（舊圖不一定從 00 開始）。
    """
    base, revision = (None, None)
    if doc_number and doc_number.strip():
        base, revision = validate_doc_number(db, doc_number, doc_type)
    doc = Document(
        title=title,
        doc_type=doc_type,
        revision_in_number=revision_in_number(doc_type),
        description=description,
        project_id=project_id,
        category_id=category_id,
        attributes=attributes or {},
        created_by=user,
    )
    db.add(doc)
    db.flush()
    # 自動編號：版次綁定時留一個「-」，完整圖號是 DOC-000001-00
    doc.doc_number = base or (f"DOC-{doc.id:06d}-" if doc.revision_in_number else f"DOC-{doc.id:06d}")
    if base:  # 手動輸入的編號登記到圖號申請（P21）；自動編號不登記
        from app.services import numbering

        numbering.claim(db, user, doc, numbering_mode)
    file = store_file(db, upload)
    v = _new_version(db, doc, user, file, upload.filename, upload.content_type, comment or "初版", revision=revision)
    audit.log(
        db, user, "create", "document", doc.id, number=doc.full_number, version=v.label, filename=upload.filename
    )
    return doc


def import_revision(
    db: Session, doc: Document, user: User, upload: Upload, revision: str, comment: str = "", released: bool = False
) -> DocumentVersion:
    """匯入舊圖的另一個版次（RSH320AB0002 之後匯入 RSH320AB0003）。版次必須比現有的新。"""
    if doc.checkout:
        raise VersioningError(409, f"文件被 {doc.checkout.user.display_name} 簽出中")
    if doc.state in (DocState.in_review, DocState.obsolete):
        raise VersioningError(409, "文件在審核中或已作廢，不能匯入新版次")
    current = doc.revision
    if revision_key(revision) <= revision_key(current):
        raise VersioningError(409, f"版次 {revision} 不比現有的 {current} 新")
    file = store_file(db, upload)
    v = _new_version(db, doc, user, file, upload.filename, upload.content_type, comment, revision=revision)
    doc.state = DocState.in_work
    audit.log(db, user, "import_revision", "document", doc.id, number=doc.full_number, version=v.label)
    if released:
        release(db, doc, user, action="import_release")
    return v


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


# ---------------------------------------------------------------- 發行、開新版次、作廢


def release(db: Session, doc: Document, user: User, action: str = "release") -> DocumentVersion:
    """把最新版本發行成正式版次。發行後唯讀，要修改必須開新版次。

    一般由審核流程最後一關通過時呼叫；action 用來在稽核紀錄區分 direct_release、import_release。
    """
    from app.models import utcnow

    if doc.state not in (DocState.in_work, DocState.in_review):
        raise VersioningError(409, "只有「工作中」或「審核中」的文件可以發行")
    if doc.checkout:
        raise VersioningError(409, f"文件被 {doc.checkout.user.display_name} 簽出中，請先簽入")
    v = doc.latest_version
    v.released_at = utcnow()
    v.released_by = user
    doc.state = DocState.released
    db.flush()
    audit.log(db, user, action, "document", doc.id, number=doc.full_number, version=v.label, revision=v.revision)
    from app.services import changes  # 避免循環匯入

    changes.on_released(db, doc, user)
    from app.services import transmittals

    transmittals.on_released(db, doc, user)
    from app.services import erp, items

    items.on_released(db, doc, user, v.revision)
    erp.on_released(db, doc, v)
    from app.services import periodic_review

    periodic_review.on_released(db, doc, user)
    from app.services import paper_copies

    paper_copies.on_released(db, doc, user)
    from app.services import calcs

    calcs.on_released(db, doc, user)
    from app.services import tolerance_stacks

    tolerance_stacks.on_released(db, doc, user)
    from app.services import fmea

    fmea.on_released(db, doc, user)
    from app.services import assembly

    assembly.on_released(db, doc, user)
    from app.services import gauges

    gauges.on_released(db, doc, user)
    from app.services import control_plans

    control_plans.on_released(db, doc, user)
    from app.services import work_tasks

    work_tasks.on_released(db, doc, user)  # P105：圖面全部發行的工作自動完成
    return v


def revise(db: Session, doc: Document, user: User, comment: str = "", ecn=None) -> DocumentVersion:
    """已發行的文件開新版次：內容沿用最新發行版，00 → 01，狀態回到工作中。

    設定 PDM_REQUIRE_ECN_FOR_REVISE=true 時，必須由 ECN 執行（傳入 ecn）。
    """
    if doc.state != DocState.released:
        raise VersioningError(409, "只有「已發行」的文件可以開新版次")
    if ecn is None and get_settings().require_ecn_for_revise:
        raise VersioningError(409, "已發行文件必須透過 ECN 開新版次")
    base = doc.latest_released_version
    v = DocumentVersion(
        document=doc,
        revision=next_revision(base.revision),
        iteration=1,
        file=base.file,
        filename=base.filename,
        content_type=base.content_type,
        comment=comment or (f"依 {ecn.number} 由 {base.revision} 版開新版次" if ecn else f"由 {base.revision} 版開新版次"),
        created_by=user,
        ecn_id=ecn.id if ecn else None,
    )
    db.add(v)
    from app.services import bom

    bom.copy_bom(base, v)
    doc.state = DocState.in_work
    db.flush()
    audit.log(
        db,
        user,
        "revise",
        "document",
        doc.id,
        number=doc.full_number,
        version=v.label,
        from_revision=base.revision,
        ecn=ecn.number if ecn else None,
    )
    return v


def obsolete(db: Session, doc: Document, user: User) -> None:
    """作廢：保留所有歷史，但不能再簽出或開新版次。"""
    if doc.state == DocState.obsolete:
        raise VersioningError(409, "文件已經作廢")
    if doc.state == DocState.in_review:
        raise VersioningError(409, "文件在審核中，請先撤回審核單")
    if doc.checkout:
        raise VersioningError(409, f"文件被 {doc.checkout.user.display_name} 簽出中，請先簽入或取消簽出")
    doc.state = DocState.obsolete
    from app.services import periodic_review

    periodic_review.recompute(db, doc)
    db.flush()
    audit.log(db, user, "obsolete", "document", doc.id)
    from app.services import paper_copies

    paper_copies.on_obsolete(db, doc, user)

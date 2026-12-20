# ruff: noqa: E501
"""舊圖匯入（P67）：NAS 命令列工具與網頁匯入精靈共用的規則。

- 分析：檔名 → 類型、圖號（正規表示式第一個群組）、名稱、版次，判斷新文件／新版次／已匯入跳過，不寫入。
- 匯入：一個檔案一份文件；同圖號主體依版次由舊到新匯入成版本歷史；每個檔案各自寫入資料庫。
- 精靈：批次（ImportBatch）＋檔案（ImportRow），可逐筆修正、背景匯入、補做、抽查並寫回上線驗收。
"""

import io
import mimetypes
import random
import re
from collections import Counter
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import BinaryIO

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    CadJob,
    Document,
    DocType,
    DocumentVersion,
    FileObject,
    ImportBatch,
    ImportRow,
    Item,
    Project,
    PurchasedPart,
    User,
    Role,
)
from app.services import audit, cad, versioning
from app.services.versioning import Upload, VersioningError, revision_in_number, revision_key, split_number
from app.storage import get_storage, spool_upload

TYPE_BY_EXT = {
    DocType.model_3d: {"sldprt", "sldasm", "ipt", "iam", "step", "stp", "igs", "iges", "x_t", "stl", "glb", "gltf", "3dm"},
    DocType.drawing_2d: {"slddrw", "idw", "dwg", "dxf"},
}
SKIP_NAMES = {"thumbs.db", "desktop.ini", ".ds_store"}
SKIP_EXT = {"bak", "tmp", "lck", "swp", "log"}
# 精靈預設規則：檔名開頭的編號（英數字與「-」），後面接空白、底線或結尾。例：「RSH320AB0003 主殼.SLDPRT」→ RSH320AB0003
DEFAULT_REGEX = r"^([A-Z0-9][A-Z0-9-]*)(?=[\s_]|$)"
ACTIONS = {"new": "新文件", "revision": "新版次", "skip": "已匯入（跳過）", "excluded": "排除"}
TABS = ("new", "revision", "problem", "skip", "excluded")
STATUS_LABELS = {"pending": "待匯入", "done": "已匯入", "skipped": "跳過", "error": "失敗"}
TYPE_LABELS = {"model_3d": "3D", "drawing_2d": "2D 圖面", "other": "其他"}
BROWSE_LIMIT = 20000


def utcnow() -> datetime:
    from app.models import utcnow as _now

    return _now()


# ---------------------------------------------------------------- 共用規則


def guess_type(path: Path | PurePosixPath) -> DocType:
    ext = path.suffix.lower().lstrip(".")
    for doc_type, exts in TYPE_BY_EXT.items():
        if ext in exts:
            return doc_type
    return DocType.other


def should_skip(path: Path | PurePosixPath) -> bool:
    name = path.name.lower()
    return (
        name in SKIP_NAMES
        or name.startswith(("~$", "."))
        or path.suffix.lower().lstrip(".") in SKIP_EXT
        or any(part.startswith(".") or part == "#recycle" for part in path.parts)
    )


def already_imported(db: Session, filename: str, sha256: str) -> bool:
    return bool(
        db.scalar(
            select(DocumentVersion.id)
            .join(FileObject, DocumentVersion.file_id == FileObject.id)
            .where(DocumentVersion.filename == filename, FileObject.sha256 == sha256)
        )
    )


def get_or_create_project(db: Session, code: str) -> Project:
    p = db.scalar(select(Project).where(Project.code == code))
    if not p:
        p = Project(code=code, name=code, description="由 NAS 匯入自動建立")
        db.add(p)
        db.flush()
    return p


def compile_regex(pattern: str) -> re.Pattern | None:
    if not pattern:
        return None
    try:
        return re.compile(pattern)
    except re.error as e:
        raise HTTPException(422, f"圖號規則不是正確的正規表示式：{e}") from e


def extract(stem: str, number_re: re.Pattern | None) -> tuple[str, str]:
    """檔名（不含副檔名）→（候選圖號, 名稱）。「RSH320AB0003 主殼」→（RSH320AB0003, 主殼）；擷取不到回傳空白圖號。"""
    if number_re and (m := number_re.search(stem)):
        title = (stem[: m.start()] + stem[m.end() :]).strip(" -_") or stem
        return (m.group(1) if m.groups() else m.group(0)).strip(), title
    return "", stem


def sort_key(candidate: str, doc_type: DocType) -> tuple:
    """同一個圖號主體依版次由舊到新，舊版次才會成為版本歷史。"""
    if not candidate:
        return ("", ())
    try:
        base, rev = split_number(candidate, doc_type)
    except VersioningError:
        return (candidate, ())
    return (base, revision_key(rev) if rev else ())


def decide(db: Session, candidate: str, doc_type: DocType, planned: dict | None = None) -> tuple[str, str | None, str | None, str, Document | None]:
    """候選圖號 →（動作 new／revision, 要用的編號或 None＝自動編號, 版次, 問題說明, 已存在的文件）。

    planned：同批次前面已預計匯入的 {(主體, 類型): 版次}，分析時用來判斷同批次的版本歷史。
    """
    if not candidate:
        return "new", None, None, "", None
    try:
        base, revision = split_number(candidate, doc_type)
    except VersioningError as e:
        return "new", None, None, f"{e.message}，改用自動編號", None
    exists = db.scalar(select(Document).where(Document.doc_number == base, Document.doc_type == doc_type))
    in_plan = planned is not None and (base, doc_type) in planned
    if exists or in_plan:
        current = exists.revision if exists else None
        p = planned.get((base, doc_type)) if in_plan else None
        if p and (not current or revision_key(p) > revision_key(current)):
            current = p
        if revision and current and revision_key(revision) > revision_key(current):
            return "revision", candidate, revision, "", exists
        return "new", None, None, f"編號 {candidate} 重複，改用自動編號", None
    return "new", candidate, revision, "", None


def import_file(
    db: Session,
    user: User,
    upload: Upload,
    rel: str,
    candidate: str,
    title: str,
    doc_type: DocType,
    project: Project | None,
    released: bool,
) -> tuple[str, Document, DocumentVersion, str]:
    """匯入一個檔案（呼叫前已確認不是重複檔案）。回傳（imported／imported_revision, 文件, 版本, 說明）；由呼叫端 commit 後排縮圖。"""
    action, number, revision, message, target = decide(db, candidate, doc_type)
    if action == "revision" and target:
        v = versioning.import_revision(db, target, user, upload, revision, comment="由 NAS 匯入", released=released)
        cad.schedule(db, v)  # SolidWorks／DWG 交給 CAD Worker
        return "imported_revision", target, v, message
    doc = versioning.create_document(
        db,
        user,
        title=title,
        doc_type=doc_type,
        upload=upload,
        project_id=project.id if project else None,
        attributes={"來源路徑": rel},
        comment="由 NAS 匯入",
        doc_number=number,
        numbering_mode="import",
    )
    if released:
        versioning.release(db, doc, user, action="import_release")
    v = doc.latest_version
    cad.schedule(db, v)
    return "imported", doc, v, message


def make_upload(tmp: Path, sha: str, size: int, filename: str) -> Upload:
    return Upload(path=tmp, sha256=sha, size=size, filename=filename, content_type=mimetypes.guess_type(filename)[0] or "application/octet-stream")


def after_commit(v: DocumentVersion) -> None:
    from app.tasks import schedule_thumbnail

    if v.file.preview_status == "pending":
        schedule_thumbnail(v.file.id, v.filename)


# ---------------------------------------------------------------- 精靈：來源


def import_root() -> Path | None:
    root = get_settings().import_root
    if not root:
        return None
    p = Path(root)
    return p.resolve() if p.is_dir() else None


def _safe_dir(rel: str) -> Path:
    root = import_root()
    if not root:
        raise HTTPException(404, "主機還沒有掛載 NAS 匯入資料夾（PDM_IMPORT_ROOT），請改用「上傳資料夾」或請 IT 設定")
    rel = (rel or "").strip().strip("/")
    if ".." in PurePosixPath(rel).parts:
        raise HTTPException(422, "路徑不正確")
    target = (root / rel).resolve()
    if not target.is_relative_to(root) or not target.is_dir():
        raise HTTPException(404, "找不到這個資料夾")
    return target


def browse(rel: str) -> dict:
    """瀏覽掛載的 NAS 資料夾：子資料夾、檔案數（含子資料夾，最多數到 2 萬）、範例檔名。"""
    root = import_root()
    if not root:
        return {"available": False, "path": "", "dirs": [], "files": 0, "size": 0, "samples": [], "truncated": False}
    target = _safe_dir(rel)
    dirs = sorted(
        (d.name for d in target.iterdir() if d.is_dir() and not d.is_symlink() and not should_skip(PurePosixPath(d.name))),
        key=str.lower,
    )
    files, size, samples, truncated = 0, 0, [], False
    for p in target.rglob("*"):
        if not p.is_file() or p.is_symlink():
            continue
        relp = PurePosixPath(p.relative_to(target).as_posix())
        if should_skip(relp):
            continue
        files += 1
        size += p.stat().st_size
        if len(samples) < 8 and guess_type(relp) != DocType.other:
            samples.append(relp.name)
        if files >= BROWSE_LIMIT:
            truncated = True
            break
    return {"available": True, "path": target.relative_to(root).as_posix() if target != root else "", "dirs": dirs, "files": files, "size": size, "samples": samples, "truncated": truncated}


def regex_test(pattern: str, names: list[str]) -> list[dict]:
    rx = compile_regex(pattern)
    out = []
    for name in names[:20]:
        p = PurePosixPath(name)
        dtype = guess_type(p)
        cand, title = extract(p.stem, rx)
        problem, revision = "", ""
        if not cand:
            problem = "擷取不到圖號，改用自動編號"
        else:
            try:
                _, rev = split_number(cand, dtype)
                revision = rev or ""
            except VersioningError as e:
                problem = e.message
        out.append({"name": name, "number": cand, "title": title, "doc_type": dtype.value, "revision": revision, "problem": problem})
    return out


def _open_row(batch: ImportBatch, row: ImportRow) -> BinaryIO:
    if batch.source == "upload":
        data = io.BytesIO()
        for chunk in get_storage().open_stream(row.staged_key):
            data.write(chunk)
        data.seek(0)
        return data
    root = _safe_dir(batch.source_path)
    path = (root / row.rel_path).resolve()
    if not path.is_relative_to(root):
        raise ValueError("路徑不正確")
    return open(path, "rb")


def _delete_staged(keys: list[str]) -> None:
    st = get_storage()
    for k in keys:
        if k:
            try:
                st.delete(k)
            except Exception:  # noqa: BLE001 — 暫存清不掉不影響匯入結果
                pass


# ---------------------------------------------------------------- 精靈：批次


def _admin(user: User) -> None:
    if user.role != Role.admin:
        raise HTTPException(403, "只有管理員可以匯入舊圖")


def get_batch(db: Session, bid: int) -> ImportBatch:
    b = db.get(ImportBatch, bid)
    if not b:
        raise HTTPException(404, "找不到匯入批次")
    return b


def create_batch(db: Session, user: User, data: dict) -> ImportBatch:
    _admin(user)
    source = data.get("source") or "mount"
    if source not in ("mount", "upload"):
        raise HTTPException(422, "來源只能是 NAS 資料夾或上傳")
    path = (data.get("source_path") or "").strip().strip("/")
    if source == "mount":
        _safe_dir(path)
    name = (data.get("name") or "").strip() or (PurePosixPath(path).name if path else "") or "舊圖匯入"
    b = ImportBatch(name=name[:200], source=source, source_path=path[:500], number_regex=DEFAULT_REGEX, created_by_id=user.id, postprocess={})
    db.add(b)
    db.flush()
    _apply_settings(db, b, data)
    audit.log(db, user, "import_batch_create", "import_batch", b.id, source=source, path=path)
    return b


def _apply_settings(db: Session, b: ImportBatch, data: dict) -> None:
    if "name" in data and data["name"]:
        b.name = str(data["name"]).strip()[:200]
    if "project_id" in data:
        pid = data["project_id"]
        if pid and not db.get(Project, pid):
            raise HTTPException(422, "找不到專案")
        b.project_id = pid or None
    if data.get("project_code"):
        b.project_id = get_or_create_project(db, str(data["project_code"]).strip()[:40]).id
    if "folder_as_project" in data and data["folder_as_project"] is not None:
        b.folder_as_project = bool(data["folder_as_project"])
    if "number_regex" in data and data["number_regex"] is not None:
        compile_regex(data["number_regex"])
        b.number_regex = str(data["number_regex"])[:200]
    if "released" in data and data["released"] is not None:
        b.released = bool(data["released"])
    if data.get("sample_size"):
        b.sample_size = max(1, min(int(data["sample_size"]), 200))


def update_batch(db: Session, user: User, b: ImportBatch, data: dict) -> None:
    _admin(user)
    if b.status not in ("draft", "ready"):
        raise HTTPException(409, "匯入開始後不能修改設定")
    _apply_settings(db, b, data)
    if b.status == "ready":
        replan(db, b)


def delete_batch(db: Session, user: User, b: ImportBatch) -> None:
    _admin(user)
    if b.status in ("analyzing", "running"):
        raise HTTPException(409, "批次還在處理中，請先取消")
    _delete_staged([r.staged_key for r in b.rows])
    audit.log(db, user, "import_batch_delete", "import_batch", b.id, name=b.name)
    db.delete(b)


def add_uploads(db: Session, user: User, b: ImportBatch, files: list[tuple[str, BinaryIO]]) -> int:
    """瀏覽器上傳資料夾：檔案先放暫存區，保留相對路徑。"""
    _admin(user)
    if b.source != "upload":
        raise HTTPException(409, "這個批次的來源是 NAS 資料夾")
    if b.status not in ("draft", "ready"):
        raise HTTPException(409, "匯入開始後不能再加入檔案")
    have = {r.rel_path for r in b.rows}
    n = len(b.rows)
    added = 0
    max_bytes = get_settings().max_upload_mb * 1024 * 1024
    for rel, f in files:
        rel = PurePosixPath(rel.replace("\\", "/").lstrip("/"))
        if not rel.parts or ".." in rel.parts:
            raise HTTPException(422, f"檔案路徑不正確：{rel}")
        if should_skip(rel) or rel.as_posix() in have:
            continue
        try:
            tmp, sha, size = spool_upload(f, max_bytes)
        except ValueError as e:
            raise HTTPException(413, f"{rel.name} 超過上傳上限 {get_settings().max_upload_mb} MB") from e
        try:
            key = f"import-staging/{b.id}/{n + added}-{sha[:16]}"
            get_storage().put(key, tmp, "application/octet-stream")
        finally:
            tmp.unlink(missing_ok=True)
        db.add(ImportRow(batch=b, rel_path=rel.as_posix()[:1000], size=size, sha256=sha, staged_key=key, title=rel.stem[:255]))
        have.add(rel.as_posix())
        added += 1
    if added and b.status == "ready":
        b.status = "draft"  # 加了新檔案要重新分析
    db.flush()
    return added


def analyze(db: Session, b: ImportBatch) -> None:
    """掃描來源（NAS 掛載時計算 SHA-256），再產生預覽。保留同路徑檔案的修正。"""
    try:
        if b.source == "mount":
            root = _safe_dir(b.source_path)
            old = {r.rel_path: r for r in b.rows}
            paths = []
            for p in root.rglob("*"):
                if p.is_file() and not p.is_symlink():
                    relp = PurePosixPath(p.relative_to(root).as_posix())
                    if not should_skip(relp):
                        paths.append((relp.as_posix(), p))
            b.total, b.progress = len(paths), 0
            db.commit()
            keep = set()
            for i, (rel, p) in enumerate(sorted(paths), 1):
                with open(p, "rb") as f:
                    tmp, sha, size = spool_upload(f, 1 << 40)
                tmp.unlink(missing_ok=True)
                r = old.get(rel)
                if r is None:
                    r = ImportRow(batch=b, rel_path=rel[:1000])
                    db.add(r)
                r.size, r.sha256 = size, sha
                keep.add(rel)
                if i % 50 == 0:
                    b.progress = i
                    db.commit()
            for rel, r in old.items():
                if rel not in keep:
                    db.delete(r)
            db.flush()
            db.refresh(b)
        replan(db, b)
        b.status, b.message = "ready", ""
        b.progress = b.total = len(b.rows)
    except HTTPException as e:
        b.status, b.message = "draft", e.detail
    except OSError as e:
        b.status, b.message = "draft", f"讀取來源失敗：{e}"
    db.commit()


def _effective(row: ImportRow, rx: re.Pattern | None) -> tuple[str, str, DocType]:
    p = PurePosixPath(row.rel_path)
    dtype = DocType(row.fix_type) if row.fix_type else guess_type(p)
    cand, title = extract(p.stem, rx)
    if row.fix_number:
        cand = row.fix_number.strip()
    if row.fix_title:
        title = row.fix_title.strip()
    return cand, title, dtype


def replan(db: Session, b: ImportBatch) -> None:
    """依目前設定與修正重算每個檔案的預測（不寫入文件）。"""
    rx = compile_regex(b.number_regex)
    rows = list(b.rows)
    eff = {r.id or id(r): _effective(r, rx) for r in rows}
    key = lambda r: (sort_key(eff[r.id or id(r)][0], eff[r.id or id(r)][2]), r.rel_path)  # noqa: E731
    rows.sort(key=key)
    shas = {r.sha256 for r in rows if r.sha256}
    imported = set()
    if shas:
        imported = set(
            db.execute(
                select(DocumentVersion.filename, FileObject.sha256)
                .join(FileObject, DocumentVersion.file_id == FileObject.id)
                .where(FileObject.sha256.in_(shas))
            ).all()
        )
    items = set(db.scalars(select(Item.number)).all())
    parts = set(db.scalars(select(PurchasedPart.part_number)).all())
    planned: dict = {}
    seen_files = set()
    for i, r in enumerate(rows, 1):
        r.seq = i
        cand, title, dtype = eff[r.id or id(r)]
        name = PurePosixPath(r.rel_path).name
        r.title, r.doc_type = title[:255], dtype.value
        r.problem, r.revision, r.doc_number, r.item_match = "", "", "", "none"
        if r.excluded:
            r.action = "excluded"
            continue
        if (name, r.sha256) in imported or (name, r.sha256) in seen_files:
            r.action = "skip"
            r.problem = "已匯入過（同檔名、同內容）" if (name, r.sha256) in imported else "批次內重複的檔案"
            continue
        seen_files.add((name, r.sha256))
        action, number, revision, message, _ = decide(db, cand, dtype, planned)
        if not cand and dtype != DocType.other:
            message = "檔名擷取不到圖號，改用自動編號"
        r.action, r.doc_number, r.revision, r.problem = action, (number or "")[:64], revision or "", message
        if number:
            try:
                base, rev = split_number(number, dtype)
            except VersioningError:
                base, rev = number, None
            k = (base, dtype)
            if rev and (not planned.get(k) or revision_key(rev) > revision_key(planned[k])):
                planned[k] = rev
            else:
                planned.setdefault(k, rev or "")
            if revision_in_number(dtype):
                r.item_match = "existing" if base in items else "part" if base in parts else "missing"
        if r.item_match != "missing":
            r.create_item = False
    db.flush()


def counts(b: ImportBatch) -> dict:
    a = Counter(r.action for r in b.rows)
    s = Counter(r.status for r in b.rows if r.action in ("new", "revision"))
    return {
        "files": len(b.rows),
        "size": sum(r.size for r in b.rows),
        "new": a["new"], "revision": a["revision"], "skip": a["skip"], "excluded": a["excluded"],
        "problem": sum(1 for r in b.rows if r.problem and r.action in ("new", "revision")),
        "todo": a["new"] + a["revision"],
        "done": s["done"], "error": s["error"], "pending": s["pending"],
        "item_missing": sum(1 for r in b.rows if r.item_match == "missing" and r.action in ("new", "revision")),
        "item_create": sum(1 for r in b.rows if r.create_item),
        "sampled": sum(1 for r in b.rows if r.sampled),
        "checked": sum(1 for r in b.rows if r.sampled and r.check_result),
        "wrong": sum(1 for r in b.rows if r.sampled and r.check_result == "wrong"),
    }


def row_out(r: ImportRow) -> dict:
    d = r.document
    return {
        "id": r.id, "seq": r.seq, "rel_path": r.rel_path, "name": PurePosixPath(r.rel_path).name, "size": r.size,
        "doc_number": r.doc_number, "title": r.title, "doc_type": r.doc_type, "revision": r.revision,
        "action": r.action, "problem": r.problem,
        "fix_number": r.fix_number, "fix_title": r.fix_title, "fix_type": r.fix_type, "excluded": r.excluded,
        "status": r.status, "error": r.error,
        "document": {"id": d.id, "number": d.full_number or "", "title": d.title, "revision": d.revision} if d else None,
        "version_id": r.version_id,
        "item_match": r.item_match, "create_item": r.create_item,
        "sampled": r.sampled, "check_result": r.check_result, "check_note": r.check_note,
        "checked_by": r.checked_by.display_name if r.checked_by else None,
        "checked_at": r.checked_at.isoformat() if r.checked_at else None,
    }


def batch_out(db: Session, b: ImportBatch, detail: bool = False) -> dict:
    o = {
        "id": b.id, "name": b.name, "source": b.source, "source_path": b.source_path,
        "project": {"id": b.project.id, "code": b.project.code, "name": b.project.name} if b.project else None,
        "folder_as_project": b.folder_as_project, "number_regex": b.number_regex, "released": b.released,
        "status": b.status, "message": b.message, "progress": b.progress, "total": b.total, "sample_size": b.sample_size,
        "cancel_requested": b.cancel_requested,
        "created_by": b.created_by.display_name if b.created_by else None,
        "created_at": b.created_at.isoformat() if b.created_at else None,
        "started_at": b.started_at.isoformat() if b.started_at else None,
        "finished_at": b.finished_at.isoformat() if b.finished_at else None,
        "counts": counts(b),
    }
    if detail:
        o["postprocess"] = {**(b.postprocess or {}), **postprocess_status(db, b)}
        o["default_regex"] = DEFAULT_REGEX
        o["samples"] = [PurePosixPath(r.rel_path).name for r in b.rows if guess_type(PurePosixPath(r.rel_path)) != DocType.other][:8]
    return o


def list_batches(db: Session) -> list[dict]:
    return [batch_out(db, b) for b in db.scalars(select(ImportBatch).order_by(ImportBatch.id.desc())).all()]


def rows_page(b: ImportBatch, tab: str = "", q: str = "", page: int = 1, size: int = 100) -> dict:
    rows = list(b.rows)
    if tab == "problem":
        rows = [r for r in rows if r.problem and r.action in ("new", "revision")]
    elif tab == "error":
        rows = [r for r in rows if r.status == "error"]
    elif tab == "sampled":
        rows = [r for r in rows if r.sampled]
    elif tab == "item":
        rows = [r for r in rows if r.item_match != "none" and r.action in ("new", "revision")]
    elif tab in ACTIONS:
        rows = [r for r in rows if r.action == tab]
    if q:
        ql = q.lower()
        rows = [r for r in rows if ql in r.rel_path.lower() or ql in r.doc_number.lower() or ql in r.title.lower()]
    total = len(rows)
    page = max(1, page)
    return {"total": total, "page": page, "items": [row_out(r) for r in rows[(page - 1) * size : page * size]], "counts": counts(b)}


def update_row(db: Session, user: User, b: ImportBatch, r: ImportRow, data: dict) -> None:
    _admin(user)
    if r.batch_id != b.id:
        raise HTTPException(404, "找不到這個檔案")
    editable = b.status in ("draft", "ready") or (r.status == "error" and b.status in ("done", "cancelled"))
    if not editable:
        raise HTTPException(409, "匯入中或已匯入的檔案不能修改")
    plan = False
    if "fix_number" in data and data["fix_number"] is not None:
        r.fix_number, plan = str(data["fix_number"]).strip()[:64], True
    if "fix_title" in data and data["fix_title"] is not None:
        r.fix_title, plan = str(data["fix_title"]).strip()[:255], True
    if "fix_type" in data and data["fix_type"] is not None:
        if data["fix_type"] and data["fix_type"] not in TYPE_LABELS:
            raise HTTPException(422, "類型不正確")
        r.fix_type, plan = data["fix_type"], True
    if "excluded" in data and data["excluded"] is not None:
        r.excluded, plan = bool(data["excluded"]), True
    if plan:
        replan(db, b)
    if "create_item" in data and data["create_item"] is not None:
        if data["create_item"] and r.item_match != "missing":
            raise HTTPException(422, "只有還沒有料號的圖號可以建立料號")
        r.create_item = bool(data["create_item"])
    db.flush()


def set_create_items(db: Session, user: User, b: ImportBatch, on: bool) -> int:
    _admin(user)
    n = 0
    for r in b.rows:
        if r.item_match == "missing" and r.action in ("new", "revision"):
            r.create_item = on
            n += 1
    return n


def request_start(db: Session, user: User, b: ImportBatch, retry: bool = False) -> None:
    _admin(user)
    if retry:
        if b.status not in ("done", "cancelled", "failed"):
            raise HTTPException(409, "批次還沒結束")
        for r in b.rows:
            if r.status == "error":
                r.status, r.error = "pending", ""
    elif b.status != "ready":
        raise HTTPException(409, "請先完成預覽再匯入" if b.status in ("draft", "analyzing") else "這個批次已經匯入過")
    if not any(r.action in ("new", "revision") and r.status == "pending" for r in b.rows):
        raise HTTPException(422, "沒有要匯入的檔案")
    b.status, b.cancel_requested, b.message = "running", False, ""
    b.started_at = b.started_at or utcnow()
    audit.log(db, user, "import_batch_start", "import_batch", b.id, name=b.name, retry=retry, files=counts(b)["todo"])


def cancel(db: Session, user: User, b: ImportBatch) -> None:
    _admin(user)
    if b.status != "running":
        raise HTTPException(409, "批次沒有在匯入中")
    b.cancel_requested = True


def run(db: Session, bid: int) -> None:
    """背景匯入：每個檔案各自寫入資料庫，一個失敗不影響其他檔案；可取消。"""
    b = get_batch(db, bid)
    user = b.created_by or db.scalar(select(User).where(User.role == Role.admin).order_by(User.id))
    rx = compile_regex(b.number_regex)
    todo = [r for r in b.rows if r.action in ("new", "revision") and r.status == "pending"]
    for r in b.rows:
        if r.action == "skip" and r.status == "pending":
            r.status = "skipped"
    b.total, b.progress = len(todo), 0
    db.commit()
    done_keys = []
    for r in todo:
        db.refresh(b, ["cancel_requested"])
        if b.cancel_requested:
            b.status, b.message = "cancelled", "已取消；尚未匯入的檔案可以按「繼續匯入」"
            break
        rid = r.id
        try:
            f = _open_row(b, r)
            try:
                tmp, sha, size = spool_upload(f, 1 << 40)
            finally:
                f.close()
            try:
                name = PurePosixPath(r.rel_path).name
                if already_imported(db, name, sha):
                    r.status, r.error = "skipped", "已匯入過"
                else:
                    cand, title, dtype = _effective(r, rx)
                    project = b.project
                    if b.folder_as_project and "/" in r.rel_path:
                        project = get_or_create_project(db, r.rel_path.split("/", 1)[0][:40])
                    rel = f"{b.source_path}/{r.rel_path}" if b.source_path else r.rel_path
                    _, doc, v, message = import_file(db, user, make_upload(tmp, sha, size, name), rel, cand, title, dtype, project, b.released)
                    r.status, r.document_id, r.version_id = "done", doc.id, v.id
                    r.error = message
                db.commit()
                if r.status == "done":
                    after_commit(db.get(DocumentVersion, r.version_id))
                    done_keys.append(r.staged_key)
            finally:
                tmp.unlink(missing_ok=True)
        except Exception as e:  # noqa: BLE001 — 單一檔案失敗不中斷整批
            db.rollback()
            r = db.get(ImportRow, rid)
            r.status = "error"
            r.error = getattr(e, "message", None) or getattr(e, "detail", None) or str(e) or e.__class__.__name__
        b = db.get(ImportBatch, bid)
        b.progress += 1
        db.commit()
    b = db.get(ImportBatch, bid)
    if b.status == "running":
        b.status = "done"
        postprocess(db, b, user)
    c = counts(b)
    b.finished_at = utcnow()
    summary = f"匯入 {c['done']}、跳過 {c['skip']}、失敗 {c['error']}"
    b.message = f"{b.message}（{summary}）" if b.message else summary
    audit.log(db, user, "import_batch_done", "import_batch", b.id, status=b.status, done=c["done"], error=c["error"])
    db.commit()
    _delete_staged(done_keys)


def postprocess(db: Session, b: ImportBatch, user: User) -> None:
    """匯入後自動補做：建立勾選的料號、排入內容索引／文字辨識與 2D 圖面檢查（縮圖與 CAD Worker 在匯入時已排入）。"""
    from app.services import content, items, titleblock

    info: dict = {"items_created": 0, "item_errors": []}
    bases = []
    for r in b.rows:
        if r.create_item and r.status == "done" and r.document:
            n = r.document.doc_number
            if n and n not in bases:
                bases.append(n)
    existing = set(db.scalars(select(Item.number).where(Item.number.in_(bases))).all()) if bases else set()
    info["items_existing"] = len(existing)  # 發行時已自動建立
    for n in bases:
        if n in existing:
            continue
        try:
            with db.begin_nested():
                items.create(db, user, {"number": n}, action="item_create")
            info["items_created"] += 1
        except (VersioningError, HTTPException) as e:
            info["item_errors"].append(f"{n}：{getattr(e, 'message', None) or getattr(e, 'detail', '')}")
    b.postprocess = info
    db.commit()
    try:
        info["content_queued"] = content.schedule_all(db, only_missing=True)
        info["titleblock_queued"] = titleblock.check_all(db)
    except Exception as e:  # noqa: BLE001 — 補做排程失敗不影響已匯入的文件
        info["queue_error"] = str(e)
    b = db.get(ImportBatch, b.id)
    b.postprocess = dict(info)


def postprocess_status(db: Session, b: ImportBatch) -> dict:
    """本批次匯入的版本：縮圖、CAD Worker、內容索引、圖面檢查的進度。"""
    vids = [r.version_id for r in b.rows if r.version_id]
    if not vids:
        return {}
    versions = db.scalars(select(DocumentVersion).where(DocumentVersion.id.in_(vids))).all()
    preview = Counter(v.file.preview_status for v in versions)
    content = Counter(v.content_status or "pending" for v in versions)
    cadc = Counter(s.value for s in db.scalars(select(CadJob.status).where(CadJob.version_id.in_(vids))).all())
    drawings = [v for v in versions if v.document.doc_type == DocType.drawing_2d and v.document.doc_number]
    return {
        "versions": len(versions),
        "preview": dict(preview),
        "content": dict(content),
        "cad": dict(cadc),
        "titleblock": {"total": len(drawings), "done": sum(1 for v in drawings if v.titleblock is not None)},
    }


# ---------------------------------------------------------------- 抽查


def sample(db: Session, user: User, b: ImportBatch, n: int | None = None) -> int:
    _admin(user)
    if b.status not in ("done", "cancelled"):
        raise HTTPException(409, "匯入完成後才能抽查")
    if n:
        b.sample_size = max(1, min(int(n), 200))
    have = [r for r in b.rows if r.sampled]
    pool = [r for r in b.rows if r.status == "done" and not r.sampled and r.document_id]
    want = max(0, b.sample_size - len(have))
    picked = random.sample(pool, min(want, len(pool)))
    for r in picked:
        r.sampled = True
    if not have and not picked:
        raise HTTPException(422, "沒有已匯入的檔案可以抽查")
    audit.log(db, user, "import_spot_sample", "import_batch", b.id, count=len(picked))
    return len(picked)


def check(db: Session, user: User, b: ImportBatch, r: ImportRow, result: str, note: str = "") -> None:
    _admin(user)
    if r.batch_id != b.id or not r.sampled:
        raise HTTPException(404, "這個檔案不在抽查清單")
    if result not in ("ok", "wrong", ""):
        raise HTTPException(422, "抽查結果只能是正確或錯誤")
    note = (note or "").strip()
    if result == "wrong" and not note:
        raise HTTPException(422, "標成錯誤時請寫明哪裡不對")
    r.check_result, r.check_note = result, note[:2000]
    r.checked_by_id, r.checked_at = (user.id, utcnow()) if result else (None, None)
    audit.log(db, user, "import_spot_check", "import_batch", b.id, row=r.id, result=result)
    db.flush()
    sampled = [x for x in b.rows if x.sampled]
    if sampled and all(x.check_result for x in sampled):
        write_go_live(db, user, b)


def write_go_live(db: Session, user: User, b: ImportBatch) -> None:
    """抽查全部完成：寫回 P66 上線驗收的「NAS 舊圖匯入」與「舊圖抽查」。"""
    from app.services import go_live

    c = counts(b)
    note = f"匯入精靈批次「{b.name}」：匯入 {c['done']}、跳過 {c['skip']}、失敗 {c['error']}"
    go_live.record_by_code(db, user, "import.nas", "pass" if c["done"] and not c["error"] else "fail", note, source="import")
    wrong = [x for x in b.rows if x.sampled and x.check_result == "wrong"]
    if wrong:
        lines = "；".join(f"{x.document.full_number if x.document else x.rel_path}：{x.check_note}" for x in wrong[:20])
        go_live.record_by_code(db, user, "import.spot_check", "fail", f"批次「{b.name}」抽查 {c['sampled']} 份，{len(wrong)} 份錯誤：{lines}", source="import")
    else:
        go_live.record_by_code(db, user, "import.spot_check", "pass", f"批次「{b.name}」抽查 {c['sampled']} 份，全部正確", source="import")


# ---------------------------------------------------------------- 報表


def report_xlsx(db: Session, b: ImportBatch) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "總覽"
    c = counts(b)
    rows = [
        ("批次", b.name), ("來源", ("NAS：/" if b.source == "mount" else "上傳：") + b.source_path),
        ("專案", b.project.code if b.project else ("第一層資料夾" if b.folder_as_project else "")),
        ("圖號規則", b.number_regex), ("直接發行", "是" if b.released else "否"),
        ("狀態", b.status), ("檔案數", c["files"]), ("新文件", c["new"]), ("新版次", c["revision"]),
        ("跳過", c["skip"]), ("排除", c["excluded"]), ("已匯入", c["done"]), ("失敗", c["error"]),
        ("抽查", f"{c['checked']}/{c['sampled']}，錯誤 {c['wrong']}"),
        ("開始", b.started_at.strftime("%Y-%m-%d %H:%M") if b.started_at else ""),
        ("完成", b.finished_at.strftime("%Y-%m-%d %H:%M") if b.finished_at else ""),
    ]
    for r in rows:
        ws.append(r)
    for cell in ws["A"]:
        cell.font = Font(bold=True)
    ws.column_dimensions["A"].width = 14
    ws.column_dimensions["B"].width = 60
    ws2 = wb.create_sheet("檔案")
    head = ["順序", "路徑", "動作", "圖號", "名稱", "類型", "版次", "問題", "結果", "文件", "說明／錯誤", "料號", "建立料號", "抽查", "抽查說明", "抽查人"]
    ws2.append(head)
    for cell in ws2[1]:
        cell.font = Font(bold=True)
    for r in b.rows:
        ws2.append([
            r.seq, r.rel_path, ACTIONS.get(r.action, r.action), r.doc_number or ("(自動)" if r.action == "new" else ""), r.title,
            TYPE_LABELS.get(r.doc_type, r.doc_type), r.revision, r.problem, STATUS_LABELS.get(r.status, r.status),
            r.document.full_number if r.document else "", r.error,
            {"existing": "已有料號", "part": "外購件", "missing": "沒有料號"}.get(r.item_match, ""), "是" if r.create_item else "",
            {"ok": "正確", "wrong": "錯誤"}.get(r.check_result, "待抽查" if r.sampled else ""), r.check_note,
            r.checked_by.display_name if r.checked_by else "",
        ])
    for col, w in zip("ABCDEFGHIJKLMNOP", (6, 50, 12, 18, 24, 8, 6, 30, 8, 18, 30, 10, 8, 8, 30, 10)):
        ws2.column_dimensions[col].width = w
    ws2.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


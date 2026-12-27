"""讀取舊系統的備份 ZIP：campower.db、attachments/、knowledge/（P108）。

備份是使用者上傳的檔案，一律當成不可信：資料庫以唯讀、不信任 schema 的方式開啟，先檢查完整性與大小；
只讀取用得到的欄位，**不讀 users.password**。舊系統各版本的欄位不完全相同，缺少的由 plan 用預設值補。
"""

import json
import re
import shutil
import sqlite3
import tempfile
import zipfile
import zlib
from collections import Counter
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import BinaryIO, Iterator

from app.models import LegacyImport
from app.storage import CHUNK, LocalStorage, get_storage

DB_NAME, KB_NAME = "campower.db", "knowledge/knowledge.db"
MAX_DB = 4 * 1024**3
MAX_MEMBER = 600 * 1024**2  # 舊系統單一 PDF 上限 500 MB
MAX_MEMBERS = 200_000
KINDS = ("projects", "tasks", "issues", "forms", "overtime", "reports")
_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")


class LegacyError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


# ---------------------------------------------------------------- 來源檔


def _mount_file(rel: str) -> Path:
    from app.services.importer import import_root

    root = import_root()
    if root is None:
        raise LegacyError(404, "主機沒有掛載 NAS 匯入資料夾（PDM_IMPORT_ROOT）")
    p = (root / rel.strip().strip("/")).resolve()
    if ".." in PurePosixPath(rel).parts or not p.is_relative_to(root) or not p.is_file():
        raise LegacyError(404, "找不到這個備份檔，請確認還在 NAS 匯入資料夾裡")
    return p


def browse(rel: str = "") -> dict:
    """NAS 匯入資料夾裡的子資料夾與 ZIP。"""
    from app.services.importer import import_root

    root = import_root()
    if root is None:
        return {"available": False, "path": "", "dirs": [], "files": []}
    target = (root / rel.strip().strip("/")).resolve()
    if not target.is_relative_to(root) or not target.is_dir():
        raise LegacyError(404, "找不到這個資料夾")
    items = [p for p in sorted(target.iterdir(), key=lambda p: p.name.lower()) if not p.is_symlink() and not p.name.startswith((".", "#"))]
    return {
        "available": True,
        "path": "" if target == root else target.relative_to(root).as_posix(),
        "dirs": [p.name for p in items if p.is_dir()],
        "files": [{"name": p.name, "size": p.stat().st_size} for p in items if p.is_file() and p.suffix.lower() == ".zip"],
    }


@contextmanager
def source_file(imp: LegacyImport) -> Iterator[Path]:
    """備份檔在本機的路徑；放在 S3 時先下載到暫存檔。"""
    if not imp.path:
        raise LegacyError(409, "備份檔已經刪除，請重新上傳")
    if imp.source == "mount":
        yield _mount_file(imp.path)
        return
    st = get_storage()
    if isinstance(st, LocalStorage):
        p = st._path(imp.path)
        if not p.is_file():
            raise LegacyError(409, "找不到備份檔，請重新上傳")
        yield p
        return
    tmp = tempfile.NamedTemporaryFile(delete=False, prefix="pdm-legacy-", suffix=".zip")
    try:
        with tmp:
            for chunk in st.open_stream(imp.path):
                tmp.write(chunk)
        yield Path(tmp.name)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


# ---------------------------------------------------------------- 備份內容


def _body(raw) -> dict | None:
    try:
        v = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return v if isinstance(v, dict) else None


def extract(zf: zipfile.ZipFile, members: dict[str, zipfile.ZipInfo], name: str, tmp: Path, limit: int = MAX_MEMBER) -> Path:
    """解壓縮一個檔案到暫存資料夾；實際大小超過標示或上限就停止（避免壓縮炸彈）。"""
    info = members.get(name)
    if info is None:
        raise LegacyError(404, "備份檔裡沒有這個檔案")
    if info.file_size > limit:
        raise LegacyError(422, f"備份檔裡的 {PurePosixPath(name).name} 太大")
    out = tempfile.NamedTemporaryFile(delete=False, dir=tmp, prefix="m-")
    n = 0
    try:
        with out, zf.open(info) as src:
            while chunk := src.read(CHUNK):
                n += len(chunk)
                if n > limit:
                    raise LegacyError(422, "備份檔內容異常")
                out.write(chunk)
    except (zipfile.BadZipFile, zlib.error, EOFError, OSError, NotImplementedError) as e:
        Path(out.name).unlink(missing_ok=True)
        raise LegacyError(422, f"備份檔裡的 {PurePosixPath(name).name} 已損壞") from e
    except BaseException:
        Path(out.name).unlink(missing_ok=True)
        raise
    return Path(out.name)


class Backup:
    def __init__(self, zf: zipfile.ZipFile, tmp: Path):
        self.zf, self.tmp = zf, tmp
        infos = zf.infolist()
        if len(infos) > MAX_MEMBERS:
            raise LegacyError(422, "備份檔裡的檔案數量異常，請確認是舊系統「立即備份」產生的檔案")
        if any(i.flag_bits & 1 for i in infos):
            raise LegacyError(422, "備份檔有加密，請使用舊系統「立即備份」產生的檔案")
        self.members = {i.filename: i for i in infos if not i.is_dir()}
        if DB_NAME not in self.members:
            raise LegacyError(422, "這不是舊系統的備份檔：裡面沒有 campower.db。請在舊系統按「立即備份」，再選取產生的 CAMPOWER-….zip")
        self.manifest = {}
        if "manifest.json" in self.members and self.members["manifest.json"].file_size < 1024 * 1024:
            self.manifest = _body(zf.read("manifest.json")) or {}
        self._open: list[sqlite3.Connection] = []
        self.db = self._sqlite(DB_NAME)
        need = {"users", "records", "settings"} - self._tables(self.db)
        if need:
            raise LegacyError(422, f"備份的資料庫缺少資料表：{'、'.join(sorted(need))}")
        self.kb = self._sqlite(KB_NAME) if KB_NAME in self.members else None
        if self.kb is not None and "documents" not in self._tables(self.kb):
            self.kb = None

    def close(self) -> None:
        for c in self._open:
            c.close()

    # ---- 解壓縮與開啟

    def extract(self, name: str, limit: int = MAX_MEMBER) -> Path:
        return extract(self.zf, self.members, name, self.tmp, limit)

    def _sqlite(self, name: str) -> sqlite3.Connection:
        path = self.extract(name, MAX_DB)
        c = sqlite3.connect(f"{path.as_uri()}?mode=ro&immutable=1", uri=True)
        self._open.append(c)
        c.row_factory = sqlite3.Row
        c.text_factory = lambda b: b.decode("utf-8", "replace")
        try:
            c.execute("PRAGMA trusted_schema=OFF")
            c.execute("PRAGMA cell_size_check=ON")
            ok = c.execute("PRAGMA quick_check(1)").fetchone()[0]
        except sqlite3.DatabaseError as e:
            raise LegacyError(422, f"備份裡的 {PurePosixPath(name).name} 已損壞，請重新備份") from e
        if ok != "ok":
            raise LegacyError(422, f"備份裡的 {PurePosixPath(name).name} 沒有通過完整性檢查，請重新備份")
        return c

    @staticmethod
    def _tables(c: sqlite3.Connection) -> set[str]:
        return {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    # ---- 讀取。回傳 (編號, 版本, 內容)；內容壞掉的是 None，由 plan 列為問題

    def users(self) -> list[tuple[str, int, dict | None]]:
        return [
            (str(r["id"]), int(r["version"] or 1), _body(r["body"])) for r in self.db.execute("SELECT id, version, body FROM users ORDER BY rowid")
        ]

    def records(self) -> Iterator[tuple[str, str, int, dict | None]]:
        for r in self.db.execute("SELECT kind, id, version, body FROM records ORDER BY rowid"):
            yield str(r["kind"]), str(r["id"]), int(r["version"] or 1), _body(r["body"])

    def settings(self) -> dict:
        r = self.db.execute("SELECT body FROM settings").fetchone()
        return (_body(r["body"]) if r else None) or {}

    def attachments(self) -> list[dict]:
        if "attachments" not in self._tables(self.db):
            return []
        return [
            {k: r[k] for k in ("id", "task_id", "name", "size", "actor", "at")}
            for r in self.db.execute("SELECT id, task_id, name, size, actor, at FROM attachments ORDER BY rowid")
        ]

    def documents(self) -> list[tuple[str, int, str, dict | None]]:
        """知識庫 PDF：(編號, 版本, sha256, 內容)。"""
        if self.kb is None:
            return []
        return [
            (str(r["id"]), int(r["version"] or 1), str(r["sha256"]), _body(r["body"]))
            for r in self.kb.execute("SELECT id, version, sha256, body FROM documents ORDER BY rowid")
        ]

    def first_pages(self, pages: int = 2, chars: int = 4000) -> dict[str, str]:
        """每份 PDF 前兩頁的文字，用來判斷標準編號與名稱。"""
        if self.kb is None or "chunks" not in self._tables(self.kb):
            return {}
        out: dict[str, str] = {}
        for r in self.kb.execute("SELECT doc_id, text FROM chunks WHERE page<=? ORDER BY doc_id, page, id", (pages,)):
            have = out.get(r["doc_id"], "")
            if len(have) < chars:
                out[r["doc_id"]] = f"{have}\n{r['text']}"[:chars]
        return out

    def counts(self) -> dict[str, int]:
        """直接用 SQL 數的筆數，拿來和逐筆歸類的結果對帳。"""
        c = Counter({str(k): n for k, n in self.db.execute("SELECT kind, count(*) FROM records GROUP BY kind")})
        c["users"] = self.db.execute("SELECT count(*) FROM users").fetchone()[0]
        c["attachments"] = self.db.execute("SELECT count(*) FROM attachments").fetchone()[0] if "attachments" in self._tables(self.db) else 0
        c["pdfs"] = self.kb.execute("SELECT count(*) FROM documents").fetchone()[0] if self.kb is not None else 0
        return dict(c)

    def ignored(self) -> dict[str, int]:
        """知道有、但不帶入的資料，列在總檢查讓管理員知道。"""
        have = self._tables(self.db)
        names = {"events": "操作紀錄", "gantt_orders": "甘特圖排序", "deleted_reports": "已刪除週報的紀錄"}
        out = {label: self.db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t, label in names.items() if t in have}
        for t in sorted(have):
            if t.startswith(("chat", "conversation", "notebook")):
                out["AI 對話與筆記"] = (
                    out.get("AI 對話與筆記", 0) + self.db.execute(f'SELECT count(*) FROM "{t.replace(chr(34), chr(34) * 2)}"').fetchone()[0]
                )
        return {k: n for k, n in out.items() if n}

    # ---- 檔案

    @staticmethod
    def attachment_name(aid: str) -> str:
        return f"attachments/{aid}" if _ID.fullmatch(aid or "") else ""

    @staticmethod
    def pdf_name(did: str) -> str:
        return f"knowledge/originals/{did}.pdf" if _ID.fullmatch(did or "") else ""

    def has(self, name: str) -> bool:
        return bool(name) and name in self.members

    def size(self, name: str) -> int:
        return self.members[name].file_size if self.has(name) else 0


@contextmanager
def open_backup(imp: LegacyImport) -> Iterator[Backup]:
    with source_file(imp) as path:
        try:
            zf = zipfile.ZipFile(path)
        except (zipfile.BadZipFile, OSError) as e:
            raise LegacyError(422, "檔案不是有效的 ZIP，或上傳時沒有傳完整") from e
        tmp = Path(tempfile.mkdtemp(prefix="pdm-legacy-"))
        try:
            with zf:
                b = None
                try:
                    b = Backup(zf, tmp)
                    yield b
                finally:
                    if b is not None:
                        b.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


@contextmanager
def open_file(imp: LegacyImport, name: str) -> Iterator[Path]:
    """只取備份裡的一個檔案（PDF 預覽），不用打開資料庫。"""
    with source_file(imp) as path:
        try:
            zf = zipfile.ZipFile(path)
        except (zipfile.BadZipFile, OSError) as e:
            raise LegacyError(422, "備份檔已損壞") from e
        tmp = Path(tempfile.mkdtemp(prefix="pdm-legacy-"))
        try:
            with zf:
                yield extract(zf, {i.filename: i for i in zf.infolist() if not i.is_dir()}, name, tmp)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def save_upload(imp: LegacyImport, src: BinaryIO, max_mb: int) -> None:
    from app.storage import spool_upload

    try:
        path, _, size = spool_upload(src, max_mb * 1024 * 1024)
    except ValueError as e:
        raise LegacyError(413, f"檔案超過上傳上限 {max_mb} MB，請把備份檔放到 NAS 匯入資料夾，再從那裡選取") from e
    try:
        imp.path, imp.size = f"legacy/{imp.id}/backup.zip", size
        get_storage().put(imp.path, path, "application/zip")
    finally:
        path.unlink(missing_ok=True)

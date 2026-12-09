"""從 NAS 資料夾批次匯入既有圖檔。

用法（在 backend 容器或已設定好環境變數的機器上執行）：

    python -m app.import_nas /mnt/nas/圖面 --user admin --dry-run
    python -m app.import_nas /mnt/nas/圖面 --user admin --project PRJ-01 \
        --number-regex '^([A-Z0-9]+)\\s' --report import-report.csv

規則：
- 一個檔案建立一份文件，版本 A.1；原始相對路徑存在自訂屬性「來源路徑」
- 依副檔名判斷類型（3D / 2D / PDF…），名稱用檔名（不含副檔名）
- --number-regex：從檔名擷取公司現有編號當作文件編號，名稱去掉編號部分；擷取不到或編號重複時改用自動編號
  例：「RSH320AB0003 主殼.SLDPRT」用 '^([A-Z0-9]+)\\s' → 編號 RSH320AB0003、名稱「主殼」
- --folder-as-project：第一層資料夾名稱當作專案代號（沒有的專案會自動建立）
- 可以重複執行：同一個檔名且內容相同（SHA-256）的檔案會跳過
- 每個檔案各自提交，一個失敗不影響其他檔案；結果寫入 CSV 報表
"""

import argparse
import csv
import mimetypes
import re
import sys
from pathlib import Path

from sqlalchemy import select

from app.db import SessionLocal
from app.main import init_db
from app.models import Document, DocType, DocumentVersion, FileObject, Project, User
from app.services import versioning
from app.services.versioning import Upload, VersioningError
from app.storage import spool_upload
from app.tasks import schedule_thumbnail

TYPE_BY_EXT = {
    DocType.model_3d: {"sldprt", "sldasm", "ipt", "iam", "step", "stp", "igs", "iges", "x_t", "stl", "glb", "gltf", "3dm"},
    DocType.drawing_2d: {"slddrw", "idw", "dwg", "dxf"},
}
SKIP_NAMES = {"thumbs.db", "desktop.ini", ".ds_store"}
SKIP_EXT = {"bak", "tmp", "lck", "swp", "log"}


def guess_type(path: Path) -> DocType:
    ext = path.suffix.lower().lstrip(".")
    for doc_type, exts in TYPE_BY_EXT.items():
        if ext in exts:
            return doc_type
    return DocType.other


def should_skip(path: Path) -> bool:
    name = path.name.lower()
    return (
        name in SKIP_NAMES
        or name.startswith(("~$", "."))
        or path.suffix.lower().lstrip(".") in SKIP_EXT
        or any(part.startswith(".") or part == "#recycle" for part in path.parts)
    )


def already_imported(db, filename: str, sha256: str) -> bool:
    return bool(
        db.scalar(
            select(DocumentVersion.id)
            .join(FileObject, DocumentVersion.file_id == FileObject.id)
            .where(DocumentVersion.filename == filename, FileObject.sha256 == sha256)
        )
    )


def get_or_create_project(db, code: str) -> Project:
    p = db.scalar(select(Project).where(Project.code == code))
    if not p:
        p = Project(code=code, name=code, description="由 NAS 匯入自動建立")
        db.add(p)
        db.flush()
    return p


def run(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"找不到資料夾：{root}", file=sys.stderr)
        return 2
    number_re = re.compile(args.number_regex) if args.number_regex else None
    init_db()

    files = sorted(p for p in root.rglob("*") if p.is_file() and not should_skip(p.relative_to(root)))
    print(f"找到 {len(files)} 個檔案")

    counts = {"imported": 0, "skipped": 0, "error": 0}
    rows: list[dict] = []
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username == args.user))
        if not user:
            print(f"找不到使用者：{args.user}", file=sys.stderr)
            return 2
        fixed_project = get_or_create_project(db, args.project) if args.project and not args.dry_run else None

        for i, path in enumerate(files, 1):
            rel = path.relative_to(root).as_posix()
            row = {"path": rel, "result": "", "doc_number": "", "message": ""}
            rows.append(row)
            try:
                with open(path, "rb") as f:
                    tmp, sha, size = spool_upload(f, 1 << 40)
                try:
                    if already_imported(db, path.name, sha):
                        row["result"] = "skipped"
                        row["message"] = "已匯入過"
                        counts["skipped"] += 1
                        continue

                    number = None
                    title = path.stem
                    if number_re and (m := number_re.search(path.stem)):
                        # 「RSH320AB0003 主殼」→ 名稱只留「主殼」
                        title = (path.stem[: m.start()] + path.stem[m.end() :]).strip(" -_") or path.stem
                        candidate = m.group(1) if m.groups() else m.group(0)
                        exists = db.scalar(select(Document.id).where(Document.doc_number == candidate))
                        number = None if exists else candidate
                        if exists:
                            row["message"] = f"編號 {candidate} 重複，改用自動編號"

                    if args.dry_run:
                        row["result"] = "would_import"
                        row["doc_number"] = number or "(自動)"
                        counts["imported"] += 1
                        continue

                    project = fixed_project
                    if args.folder_as_project and "/" in rel:
                        project = get_or_create_project(db, rel.split("/", 1)[0])

                    upload = Upload(
                        path=tmp,
                        sha256=sha,
                        size=size,
                        filename=path.name,
                        content_type=mimetypes.guess_type(path.name)[0] or "application/octet-stream",
                    )
                    doc = versioning.create_document(
                        db,
                        user,
                        title=title,
                        doc_type=guess_type(path),
                        upload=upload,
                        project_id=project.id if project else None,
                        attributes={"來源路徑": rel},
                        comment="由 NAS 匯入",
                        doc_number=number,
                    )
                    db.commit()
                    v = doc.latest_version
                    if v.file.preview_status == "pending":
                        schedule_thumbnail(v.file.id, v.filename)
                    row["result"] = "imported"
                    row["doc_number"] = doc.doc_number
                    counts["imported"] += 1
                finally:
                    tmp.unlink(missing_ok=True)
            except (OSError, VersioningError, Exception) as e:  # noqa: BLE001 — 單一檔案失敗不中斷整批
                db.rollback()
                row["result"] = "error"
                row["message"] = str(e)
                counts["error"] += 1
            if i % 100 == 0:
                print(f"  {i}/{len(files)}")

    if args.report:
        with open(args.report, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=["path", "result", "doc_number", "message"])
            w.writeheader()
            w.writerows(rows)
        print(f"報表：{args.report}")
    label = "預計匯入" if args.dry_run else "匯入"
    print(f"{label} {counts['imported']}，跳過 {counts['skipped']}，失敗 {counts['error']}")
    return 1 if counts["error"] else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="從 NAS 資料夾批次匯入既有圖檔")
    ap.add_argument("root", help="要匯入的資料夾")
    ap.add_argument("--user", default="admin", help="記錄為建立者的帳號")
    ap.add_argument("--project", help="全部歸到這個專案代號（不存在會自動建立）")
    ap.add_argument("--folder-as-project", action="store_true", help="用第一層資料夾名稱當專案代號")
    ap.add_argument("--number-regex", help="從檔名擷取現有編號的正規表示式（第一個群組）")
    ap.add_argument("--report", help="輸出 CSV 報表路徑")
    ap.add_argument("--dry-run", action="store_true", help="只列出會匯入的檔案，不寫入")
    return run(ap.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())

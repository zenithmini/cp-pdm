"""從 NAS 資料夾批次匯入既有圖檔。

用法（在 backend 容器或已設定好環境變數的機器上執行）：

    python -m app.import_nas /mnt/nas/圖面 --user admin --dry-run
    python -m app.import_nas /mnt/nas/圖面 --user admin --project PRJ-01 \
        --number-regex '^([A-Z0-9]+)\\s' --report import-report.csv

規則：
- 一個檔案建立一份文件；原始相對路徑存在自訂屬性「來源路徑」
- 依副檔名判斷類型（3D / 2D / PDF…），名稱用檔名（不含副檔名）
- --number-regex：從檔名擷取公司現有編號當作文件編號，名稱去掉編號部分；擷取不到或編號重複時改用自動編號
  例：「RSH320AB0003 主殼.SLDPRT」用 '^([A-Z0-9]+)\\s' → 圖號 RSH320AB0003（主體 RSH320AB00、版次 03）、名稱「主殼」
- 圖面與 3D 的版次是編號末兩碼：同一個主體的多個檔案（…0002、…0003）匯入成同一份文件的版本歷史，
  依版次由舊到新匯入；零件（SLDPRT）與工程圖（SLDDRW）同號時是兩份不同類型的文件
- --released：匯入的舊圖直接標成已發行（稽核紀錄記為 import_release）
- --folder-as-project：第一層資料夾名稱當作專案代號（沒有的專案會自動建立）
- 可以重複執行：同一個檔名且內容相同（SHA-256）的檔案會跳過
- 每個檔案各自寫入資料庫，一個失敗不影響其他檔案；結果寫入 CSV 報表
- 規則與網頁「舊圖匯入」精靈共用（app/services/importer.py）；精靈另有預覽、逐筆修正、料號與抽查
"""

import argparse
import csv
import re
import sys
from pathlib import Path

from sqlalchemy import select

from app.db import SessionLocal
from app.main import init_db
from app.models import User
from app.services.importer import (  # noqa: F401 — guess_type、should_skip 供舊程式沿用
    after_commit,
    already_imported,
    extract,
    get_or_create_project,
    guess_type,
    import_file,
    make_upload,
    should_skip,
    sort_key,
)
from app.services.importer import decide as _decide
from app.storage import spool_upload


def run(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"找不到資料夾：{root}", file=sys.stderr)
        return 2
    number_re = re.compile(args.number_regex) if args.number_regex else None
    init_db()

    files = [p for p in root.rglob("*") if p.is_file() and not should_skip(p.relative_to(root))]
    # 同一個圖號主體依版次由舊到新匯入，舊版次才會成為版本歷史
    files.sort(key=lambda p: (sort_key(extract(p.stem, number_re)[0], guess_type(p)), p.as_posix()))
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
                    candidate, title = extract(path.stem, number_re)
                    doc_type = guess_type(path)

                    if args.dry_run:
                        action, number, _, message, _ = _decide(db, candidate, doc_type)
                        row["result"] = "would_import_revision" if action == "revision" else "would_import"
                        row["doc_number"] = number or "(自動)"
                        row["message"] = message
                        counts["imported"] += 1
                        continue

                    project = fixed_project
                    if args.folder_as_project and "/" in rel:
                        project = get_or_create_project(db, rel.split("/", 1)[0])
                    result, doc, v, message = import_file(
                        db, user, make_upload(tmp, sha, size, path.name), rel, candidate, title, doc_type, project, args.released
                    )
                    db.commit()
                    after_commit(v)
                    row["result"] = result
                    row["doc_number"] = doc.full_number
                    row["message"] = message
                    counts["imported"] += 1
                finally:
                    tmp.unlink(missing_ok=True)
            except Exception as e:  # noqa: BLE001 — 單一檔案失敗不中斷整批
                db.rollback()
                row["result"] = "error"
                row["message"] = getattr(e, "message", None) or str(e)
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
    ap.add_argument("--released", action="store_true", help="匯入的舊圖直接標成已發行")
    ap.add_argument("--dry-run", action="store_true", help="只列出會匯入的檔案，不寫入")
    return run(ap.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())

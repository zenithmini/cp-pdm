"""產生 repo 內的說明書檔案（P89）：使用說明書與安裝步驟說明書的 Markdown 與 Word。

    python -m app.tools.manuals --out ../docs

使用說明書用內建說明文章（app/help_defaults.py）產生、含管理員章節；改了說明文章、選單或版號後要重新產生，
tests/test_manuals.py 會檢查 docs/ 下的 Markdown 是否和程式產生的一致。
"""

import argparse
from pathlib import Path

from app.services import manuals

FILES = {"manual": "使用說明書", "install": "安裝步驟說明書"}


def generate(out: Path, docx: bool = True) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for kind, name in FILES.items():
        md = manuals.user_manual_md() if kind == "manual" else manuals.install_md()
        title = manuals.MANUAL_TITLE if kind == "manual" else manuals.INSTALL_TITLE
        p = out / f"{name}.md"
        p.write_text(md, encoding="utf-8")
        written.append(p)
        if docx:
            d = out / f"{name}.docx"
            d.write_bytes(manuals.to_docx(md, title))
            written.append(d)
    return written


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default=str(Path(__file__).resolve().parents[3] / "docs"))
    ap.add_argument("--no-docx", action="store_true")
    a = ap.parse_args()
    for p in generate(Path(a.out), docx=not a.no_docx):
        print(p)


if __name__ == "__main__":
    main()

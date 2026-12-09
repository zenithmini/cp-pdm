"""AutoCAD DWG 轉接器：用 accoreconsole.exe（無介面）把每個配置頁印成 PDF，再合併。

accoreconsole 沒有 COM，因此 DWG 只產生 PDF（縮圖由伺服器從 PDF 產生），不讀屬性。
"""

import logging
import subprocess
from pathlib import Path

from .base import Adapter, PermanentError, Result

log = logging.getLogger("pdm_cad_worker.autocad")

DEFAULT_PLOT_SCRIPT = "-PLOT\nN\n{layout}\n\n{pc3}\n{output}\nN\nY\n"
LIST_LAYOUTS_LISP = (
    '(progn (setq f (open "{out}" "w"))'
    " (foreach l (layoutlist) (write-line l f))"
    " (close f) (princ))"
)


class AutoCadAdapter(Adapter):
    name = "autocad"

    def __init__(self, options: dict):
        super().__init__(options)
        self.exe = options.get("accoreconsole", r"C:\Program Files\Autodesk\AutoCAD 2024\accoreconsole.exe")
        self.pc3 = options.get("pc3", "DWG To PDF.pc3")
        self.plot_script = options.get("plot_script", DEFAULT_PLOT_SCRIPT)
        self.include_model = bool(options.get("include_model", False))
        self._proc: subprocess.Popen | None = None

    def check(self) -> str:
        if not Path(self.exe).is_file():
            raise SystemExit(f"找不到 accoreconsole.exe：{self.exe}")
        return f"AutoCAD Core Console：{self.exe}"

    def abort(self) -> None:
        if self._proc and self._proc.poll() is None:
            self._proc.kill()

    def _console(self, dwg: Path, script: Path, timeout: float = 600) -> None:
        self._proc = subprocess.Popen(
            [self.exe, "/i", str(dwg), "/s", str(script), "/l", "en-US"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            cwd=str(dwg.parent),
        )
        try:
            out, _ = self._proc.communicate(timeout=timeout)
        finally:
            self._proc = None
        log.debug("accoreconsole 輸出：%s", out.decode("utf-16-le", "replace") if out else "")

    def _layouts(self, dwg: Path, workdir: Path) -> list[str]:
        listing = workdir / "layouts.txt"
        script = workdir / "layouts.scr"
        lisp = LIST_LAYOUTS_LISP.format(out=str(listing).replace("\\", "/"))
        script.write_text(lisp + "\n", encoding="utf-8")
        self._console(dwg, script)
        if not listing.is_file():
            return []
        return [ln.strip() for ln in listing.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]

    def process(self, job: dict, main: Path, outdir: Path) -> Result:
        if job["kind"] != "dwg":
            raise PermanentError(f"AutoCAD 轉接器不處理 {job['kind']}")
        result = Result()
        layouts = self._layouts(main, outdir)
        if self.include_model or not layouts:
            layouts = ["Model", *layouts]
        pages: list[Path] = []
        for i, layout in enumerate(layouts):
            page = outdir / f"page-{i:03d}.pdf"
            script = outdir / f"plot-{i:03d}.scr"
            script.write_text(self.plot_script.format(layout=layout, pc3=self.pc3, output=str(page)), encoding="utf-8")
            self._console(main, script)
            if page.is_file() and page.stat().st_size:
                pages.append(page)
            else:
                result.notes.append(f"配置「{layout}」沒有印出")
        if not pages:
            raise RuntimeError("沒有任何配置印出 PDF，請確認 DWG To PDF.pc3 與列印腳本")
        from pypdf import PdfWriter

        writer = PdfWriter()
        for page in pages:
            writer.append(str(page))
        target = outdir / f"{main.stem}.pdf"
        with open(target, "wb") as f:
            writer.write(f)
        result.files["pdf"] = target
        return result

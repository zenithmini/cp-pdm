"""SolidWorks 轉接器（Windows，pywin32 COM）。

每件工作在自己的執行緒內：CoInitialize → 連到 SolidWorks（沒在跑就啟動）→ 開檔處理 → 關檔。
SolidWorks 會在主檔所在資料夾找參考件，所以 runner 把參考檔用原始檔名放在同一個資料夾。

API 細節未能在雲端實測，請依 install.md 的手動驗證清單在 Worker 主機上確認。
"""

import logging
import subprocess
from collections import OrderedDict
from pathlib import Path

from .base import Adapter, PermanentError, Result

log = logging.getLogger("pdm_cad_worker.solidworks")

DOC_TYPES = {"sw_part": 1, "sw_assembly": 2, "sw_drawing": 3}  # swDocumentTypes_e
OPEN_SILENT_READONLY = 1 | 2  # swOpenDocOptions_Silent | swOpenDocOptions_ReadOnly
SAVE_SILENT = 1  # swSaveAsOptions_Silent
SAVE_CURRENT_VERSION = 0  # swSaveAsCurrentVersion
EXPORT_PDF_DATA = 1  # swExportDataFileType_e.swExportPdfData
EXPORT_ALL_SHEETS = 1  # swExportDataSheetsToExport_e.swExportData_ExportAllSheets
PREF_STEP_AP = 214  # swUserPreferenceIntegerValue_e.swStepAP
OPEN_ERRORS = {
    2: "找不到檔案",
    1024: "檔案是較新版本的 SolidWorks 建立的",
    16384: "檔案已損毀或格式不對",
}


def _first(value):
    """makepy 會把 [out] 參數併成 tuple 回傳；只取回傳值。"""
    return value[0] if isinstance(value, tuple) else value


def _out(value, index: int, default=0):
    return value[index] if isinstance(value, tuple) and len(value) > index else default


class SolidWorksAdapter(Adapter):
    name = "solidworks"

    def __init__(self, options: dict):
        super().__init__(options)
        self.restart_every = int(options.get("restart_every", 50))
        self.thumbnail_size = int(options.get("thumbnail_size", 640))
        self.number_properties = list(options.get("number_properties", ["料號", "PartNo", "Part Number"]))
        self.name_properties = list(options.get("name_properties", ["描述", "Description", "名稱"]))
        self.jobs_since_start = 0

    # ------------------------------------------------------------ COM 連線

    def _app(self):
        import win32com.client

        app = win32com.client.gencache.EnsureDispatch("SldWorks.Application")
        app.Visible = False
        app.UserControl = False
        app.SetUserPreferenceIntegerValue(PREF_STEP_AP, 214)
        return app

    def _null_dispatch(self):
        import pythoncom
        import win32com.client

        return win32com.client.VARIANT(pythoncom.VT_DISPATCH, None)

    def check(self) -> str:
        import pythoncom

        pythoncom.CoInitialize()
        try:
            app = self._app()
            return f"SolidWorks {app.RevisionNumber()}"
        finally:
            pythoncom.CoUninitialize()

    def abort(self) -> None:
        subprocess.run(["taskkill", "/F", "/IM", "SLDWORKS.exe"], capture_output=True, check=False)
        self.jobs_since_start = 0

    def close(self) -> None:
        import pythoncom

        pythoncom.CoInitialize()
        try:
            self._app().ExitApp()
        except Exception:
            pass
        finally:
            pythoncom.CoUninitialize()

    # ------------------------------------------------------------ 處理

    def process(self, job: dict, main: Path, outdir: Path) -> Result:
        import pythoncom

        kind = job["kind"]
        if kind not in DOC_TYPES:
            raise PermanentError(f"SolidWorks 轉接器不處理 {kind}")
        pythoncom.CoInitialize()
        app = None
        try:
            app = self._app()
            doc = self._open(app, main, DOC_TYPES[kind])
            try:
                result = Result()
                stem = main.stem
                if kind == "sw_drawing":
                    result.properties = self._drawing_properties(doc, job.get("property_names") or [])
                    self._save_pdf(app, doc, outdir / f"{stem}.pdf", result)
                else:
                    result.properties = self._properties(doc, job.get("property_names") or [])
                    self._save(doc, outdir / f"{stem}.step", "step", result)
                    self._save(doc, outdir / f"{stem}.stl", "stl", result)
                    if kind == "sw_assembly":
                        result.bom = self._bom(doc, result)
                self._thumbnail(doc, outdir / f"{stem}.png", result)
                return result
            finally:
                try:
                    app.CloseAllDocuments(True)
                except Exception:
                    log.exception("關閉文件失敗")
        finally:
            self.jobs_since_start += 1
            if app is not None and self.jobs_since_start >= self.restart_every:
                log.info("已處理 %s 件，重新啟動 SolidWorks", self.jobs_since_start)
                try:
                    app.ExitApp()
                except Exception:
                    self.abort()
                self.jobs_since_start = 0
            pythoncom.CoUninitialize()

    def _open(self, app, path: Path, doc_type: int):
        ret = app.OpenDoc6(str(path), doc_type, OPEN_SILENT_READONLY, "", 0, 0)
        doc = _first(ret)
        errors = _out(ret, 1)
        if doc is None:
            reasons = [msg for bit, msg in OPEN_ERRORS.items() if errors & bit]
            message = "、".join(reasons) or f"錯誤碼 {errors}"
            raise PermanentError(f"SolidWorks 無法開啟 {path.name}：{message}")
        if doc_type == 2:  # 組立：確保元件已解析，才讀得到子件屬性
            try:
                doc.ResolveAllLightWeightComponents(False)
            except Exception:
                log.warning("無法解析輕量元件，子件屬性可能讀不到")
        return doc

    def _save(self, doc, path: Path, kind: str, result: Result, export_data=None) -> None:
        ret = doc.Extension.SaveAs(str(path), SAVE_CURRENT_VERSION, SAVE_SILENT, export_data or self._null_dispatch(), 0, 0)
        if _first(ret) and path.is_file():
            result.files[kind] = path
        else:
            result.notes.append(f"轉出 {kind.upper()} 失敗（錯誤碼 {_out(ret, 1)}）")

    def _save_pdf(self, app, doc, path: Path, result: Result) -> None:
        data = app.GetExportFileData(EXPORT_PDF_DATA)
        sheets = doc.GetSheetNames() or ()
        if data is not None:
            data.SetSheets(EXPORT_ALL_SHEETS, list(sheets))
        self._save(doc, path, "pdf", result, data)

    def _thumbnail(self, doc, path: Path, result: Result) -> None:
        bmp = path.with_suffix(".bmp")
        try:
            if doc.GetType() != 3:  # 工程圖不轉視角
                doc.ShowNamedView2("*Isometric", 7)  # swIsometricView
                doc.ViewZoomtofit2()
            size = self.thumbnail_size
            if not doc.SaveBMP(str(bmp), size, int(size * 0.75)) or not bmp.is_file():
                return
            from PIL import Image

            with Image.open(bmp) as im:
                im.convert("RGB").save(path, "PNG")
            result.files["png"] = path
        except Exception as e:
            result.notes.append(f"縮圖失敗：{e}")
        finally:
            bmp.unlink(missing_ok=True)

    # ------------------------------------------------------------ 屬性

    def _read_manager(self, manager, wanted: set[str] | None) -> dict[str, str]:
        out: dict[str, str] = {}
        if manager is None:
            return out
        names = manager.GetNames() or ()
        for name in names:
            if wanted is not None and name.strip().lower() not in wanted:
                continue
            value = None
            for method, args in (("Get6", (name, False, "", "", False, False)), ("Get5", (name, False, "", "", False)), ("Get4", (name, False, "", ""))):
                fn = getattr(manager, method, None)
                if fn is None:
                    continue
                try:
                    ret = fn(*args)
                except Exception:
                    continue
                value = _out(ret, 2, None) or _out(ret, 1, None)  # 解析後的值優先
                break
            if value is None:
                try:
                    value = manager.Get(name)
                except Exception:
                    value = None
            if value not in (None, ""):
                out[str(name)] = str(value).strip()
        return out

    def _properties(self, doc, property_names: list[str], extra: list[str] = ()) -> dict[str, str]:
        """檔案屬性＋使用中組態屬性（組態優先）。"""
        wanted = {n.strip().lower() for n in [*property_names, *extra]} or None
        props = self._read_manager(doc.Extension.CustomPropertyManager(""), wanted)
        try:
            config = doc.ConfigurationManager.ActiveConfiguration
            if config is not None:
                props.update(self._read_manager(doc.Extension.CustomPropertyManager(config.Name), wanted))
        except Exception:
            log.warning("讀取組態屬性失敗")
        return props

    def _drawing_properties(self, doc, property_names: list[str]) -> dict[str, str]:
        """參考模型的屬性，再以工程圖自己的屬性覆蓋。"""
        props: dict[str, str] = {}
        try:
            view = doc.GetFirstView()  # 第一個是圖頁本身
            view = view.GetNextView() if view is not None else None
            model = view.ReferencedDocument if view is not None else None
            if model is not None:
                props.update(self._properties(model, property_names))
        except Exception:
            log.warning("讀取工程圖參考模型屬性失敗")
        props.update(self._properties(doc, property_names))
        return props

    # ------------------------------------------------------------ BOM

    def _bom(self, doc, result: Result) -> list[dict]:
        rows: OrderedDict[tuple, dict] = OrderedDict()
        comps = doc.GetComponents(True) or ()
        missing = 0
        for comp in comps:
            try:
                if comp.IsSuppressed() or comp.ExcludeFromBOM or comp.IsEnvelope():
                    continue
            except Exception:
                pass
            path = comp.GetPathName() or ""
            config = comp.ReferencedConfiguration or ""
            key = (path.lower(), config)
            if key in rows:
                rows[key]["quantity"] += 1
                continue
            file = path.replace("\\", "/").rsplit("/", 1)[-1]
            number, name = Path(file).stem, ""
            model = comp.GetModelDoc2()
            if model is None:
                missing += 1
            else:
                props = self._read_manager(model.Extension.CustomPropertyManager(""), None)
                try:
                    props.update(self._read_manager(model.Extension.CustomPropertyManager(config), None))
                except Exception:
                    pass
                lowered = {k.strip().lower(): v for k, v in props.items()}
                number = next((lowered[p.lower()] for p in self.number_properties if lowered.get(p.lower())), number)
                name = next((lowered[p.lower()] for p in self.name_properties if lowered.get(p.lower())), "")
            rows[key] = {
                "number": number,
                "name": name,
                "file": file,  # 組合件實際參照的檔名：改版另存新檔名後，PDM 靠它判斷用的是哪一版
                "quantity": 1,
                "note": f"組態：{config}" if config not in ("", "Default", "預設") else "",
            }
        if missing:
            result.notes.append(f"{missing} 個子件沒有載入（可能缺參考檔），料號改用檔名")
        out = []
        for i, row in enumerate(rows.values(), 1):
            out.append({**row, "find_no": str(i)})
        return out

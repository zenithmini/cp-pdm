"""Worker 主迴圈：領工作 → 下載 → CAD 處理 → 回報。"""

import logging
import re
import shutil
import threading
from pathlib import Path

from . import __version__
from .adapters import Adapter, PermanentError, Result, create
from .client import ApiError, Client
from .config import Config

log = logging.getLogger("pdm_cad_worker")


class JobTimeout(Exception):
    pass


def safe_name(name: str) -> str:
    """原始檔名去掉路徑與 Windows 不允許的字元。"""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(name.replace("\\", "/")).name).strip(" .")
    return name or "file"


class Runner:
    def __init__(self, config: Config, client: Client, adapters: dict[str, Adapter] | None = None):
        self.config = config
        self.client = client
        self.adapters: dict[str, Adapter] = adapters if adapters is not None else {}
        self._stop = threading.Event()
        if adapters is None:
            by_name: dict[str, Adapter] = {}
            for kind, name in config.adapters.items():
                if not name:
                    continue
                if name not in by_name:
                    by_name[name] = create(name, getattr(config, name, {}) if name in ("solidworks", "autocad") else {})
                self.adapters[kind] = by_name[name]

    # ------------------------------------------------------------ 迴圈

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        log.info("CAD Worker %s 啟動，處理：%s", self.config.worker_name, ", ".join(sorted(self.adapters)))
        try:
            while not self._stop.is_set():
                try:
                    worked = self.run_once()
                except ApiError as e:
                    log.error("伺服器回應錯誤：%s", e)
                    worked = False
                except Exception:  # 網路長時間中斷等，不讓 Worker 結束
                    log.exception("領取工作失敗")
                    worked = False
                if not worked:
                    self._stop.wait(self.config.poll_seconds)
        finally:
            self.close()

    def close(self) -> None:
        for a in {id(a): a for a in self.adapters.values()}.values():
            try:
                a.close()
            except Exception:
                log.exception("關閉 %s 失敗", a.name)

    def run_once(self) -> bool:
        """處理一件工作；沒有工作時回 False。"""
        job = self.client.claim(self.config.worker_name, __version__, sorted(self.adapters))
        if not job:
            return False
        self.process(job)
        return True

    # ------------------------------------------------------------ 一件工作

    def process(self, job: dict) -> str:
        """回傳 done／failed／lost（工作已被收回）。"""
        log.info("工作 #%s：%s %s（第 %s 次）", job["id"], job["kind"], job["file"]["filename"], job["attempt"])
        workdir = Path(self.config.workdir) / f"job-{job['id']}-{job['attempt']}"
        shutil.rmtree(workdir, ignore_errors=True)
        (workdir / "out").mkdir(parents=True)
        lost = threading.Event()
        beat_stop = threading.Event()
        beat = threading.Thread(target=self._heartbeat, args=(job, beat_stop, lost), daemon=True)
        beat.start()
        try:
            adapter = self.adapters.get(job["kind"])
            if not adapter:
                raise PermanentError(f"這台 Worker 沒有設定 {job['kind']} 的轉接器")
            main = self._download(job, workdir)
            result = self._run_adapter(adapter, job, main, workdir / "out")
            if lost.is_set():
                return "lost"
            files = {k: p for k, p in result.files.items() if Path(p).is_file()}
            self.client.complete(job, result.payload(), files)
            log.info("工作 #%s 完成：%s", job["id"], ", ".join(files) or "無衍生檔")
            return "done"
        except ApiError as e:
            if e.status == 409:  # 租約已被收回或已由別台完成
                log.warning("工作 #%s 已被收回：%s", job["id"], e)
                return "lost"
            return self._report_fail(job, str(e), False)
        except PermanentError as e:
            return self._report_fail(job, str(e), True)
        except JobTimeout as e:
            return self._report_fail(job, str(e), False)
        except Exception as e:
            log.exception("工作 #%s 失敗", job["id"])
            return self._report_fail(job, f"{type(e).__name__}: {e}", False)
        finally:
            beat_stop.set()
            beat.join(timeout=5)
            shutil.rmtree(workdir, ignore_errors=True)

    def _report_fail(self, job: dict, error: str, permanent: bool) -> str:
        log.error("工作 #%s 失敗%s：%s", job["id"], "（不重試）" if permanent else "", error)
        try:
            self.client.fail(job, error, permanent)
        except ApiError as e:
            if e.status != 409:
                log.error("回報失敗時伺服器回應錯誤：%s", e)
            return "lost"
        return "failed"

    def _download(self, job: dict, workdir: Path) -> Path:
        used: set[str] = set()
        main = None
        for entry in [job["file"], *job.get("references", [])]:
            name = safe_name(entry["filename"])
            if name.lower() in used:  # 同名參考檔只放一份（SolidWorks 依檔名找）
                continue
            used.add(name.lower())
            dest = workdir / name
            self.client.download(entry["file_id"], dest)
            if main is None:
                main = dest
        assert main is not None
        return main

    def _run_adapter(self, adapter: Adapter, job: dict, main: Path, outdir: Path) -> Result:
        box: dict = {}

        def target():
            try:
                box["result"] = adapter.process(job, main, outdir)
            except BaseException as e:  # noqa: BLE001 — 轉到主執行緒再丟
                box["error"] = e

        t = threading.Thread(target=target, daemon=True)
        t.start()
        t.join(self.config.job_timeout_seconds)
        if t.is_alive():
            log.error("工作 #%s 超過 %s 秒，強制關閉 CAD", job["id"], self.config.job_timeout_seconds)
            adapter.abort()
            t.join(30)
            raise JobTimeout(f"處理超過 {int(self.config.job_timeout_seconds)} 秒，已強制關閉 CAD")
        if "error" in box:
            raise box["error"]
        return box["result"]

    def _heartbeat(self, job: dict, stop: threading.Event, lost: threading.Event) -> None:
        while not stop.wait(self.config.heartbeat_seconds):
            try:
                self.client.heartbeat(job)
            except ApiError as e:
                if e.status in (404, 409):
                    lost.set()
                    return
                log.warning("心跳失敗：%s", e)
            except Exception as e:
                log.warning("心跳失敗：%s", e)


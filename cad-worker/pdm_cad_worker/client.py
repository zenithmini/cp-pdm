"""呼叫 PDM 的 CAD Worker API。網路錯誤時重試，伺服器回應的錯誤直接丟出。"""

import json
import logging
import time
from pathlib import Path

import httpx

log = logging.getLogger("pdm_cad_worker.client")


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(f"HTTP {status}：{message}")
        self.status = status


class Client:
    def __init__(self, base_url: str, api_key: str, http: httpx.Client | None = None, retries: int = 4, ca_file: str = ""):
        # ca_file：PDM 使用內部憑證時的根憑證；沒有指定就用系統信任的憑證
        verify = ca_file or True
        self.http = http or httpx.Client(base_url=base_url, timeout=httpx.Timeout(60, read=600), verify=verify)
        self.headers = {"X-API-Key": api_key}
        self.retries = retries

    def _request(self, method: str, path: str, **kw) -> httpx.Response:
        delay = 2.0
        for attempt in range(self.retries + 1):
            try:
                r = self.http.request(method, path, headers=self.headers, **kw)
            except httpx.TransportError as e:
                if attempt == self.retries:
                    raise
                log.warning("連線失敗（%s），%.0f 秒後重試", e, delay)
                time.sleep(delay)
                delay *= 2
                continue
            if r.status_code >= 400:
                try:
                    msg = r.json().get("detail", r.text)
                except ValueError:
                    msg = r.text
                raise ApiError(r.status_code, str(msg))
            return r
        raise AssertionError("unreachable")

    def claim(self, worker_name: str, version: str, kinds: list[str]) -> dict | None:
        r = self._request("POST", "/api/cad/jobs/claim", json={"worker_name": worker_name, "version": version, "kinds": kinds})
        return None if r.status_code == 204 else r.json()

    def download(self, file_id: int, dest: Path) -> None:
        with self.http.stream("GET", f"/api/cad/files/{file_id}", headers=self.headers) as r:
            if r.status_code >= 400:
                r.read()
                raise ApiError(r.status_code, r.text)
            with open(dest, "wb") as f:
                f.writelines(r.iter_bytes())

    def heartbeat(self, job: dict) -> None:
        self._request("POST", f"/api/cad/jobs/{job['id']}/heartbeat", json={"attempt": job["attempt"]})

    def complete(self, job: dict, result: dict, files: dict[str, Path]) -> dict:
        handles = {k: open(p, "rb") for k, p in files.items()}
        try:
            r = self._request(
                "POST",
                f"/api/cad/jobs/{job['id']}/complete",
                data={"attempt": str(job["attempt"]), "result": json.dumps(result, ensure_ascii=False)},
                files={k: (Path(p).name, handles[k]) for k, p in files.items()},
            )
        finally:
            for h in handles.values():
                h.close()
        return r.json()

    def fail(self, job: dict, error: str, permanent: bool = False) -> dict:
        r = self._request("POST", f"/api/cad/jobs/{job['id']}/fail", json={"attempt": job["attempt"], "error": error[:4000], "permanent": permanent})
        return r.json()

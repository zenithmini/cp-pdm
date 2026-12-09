"""讀取 worker.toml。"""

import platform
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_ADAPTERS = {"sw_part": "solidworks", "sw_assembly": "solidworks", "sw_drawing": "solidworks", "dwg": "autocad"}


@dataclass
class Config:
    server_url: str
    api_key: str
    ca_file: str = ""  # PDM 用 Caddy 內部憑證時，指定匯出的根憑證（root.crt）
    worker_name: str = field(default_factory=platform.node)
    workdir: Path = Path("work")
    poll_seconds: float = 5
    job_timeout_seconds: float = 600
    heartbeat_seconds: float = 60
    adapters: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_ADAPTERS))
    solidworks: dict = field(default_factory=dict)
    autocad: dict = field(default_factory=dict)


def load(path: str | Path) -> Config:
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    server, worker = data.get("server", {}), data.get("worker", {})
    if not server.get("url") or not server.get("api_key"):
        raise SystemExit("worker.toml 缺少 [server] url 或 api_key")
    return Config(
        server_url=server["url"].rstrip("/"),
        api_key=server["api_key"],
        ca_file=server.get("ca_file", ""),
        worker_name=worker.get("name") or platform.node(),
        workdir=Path(worker.get("workdir", "work")),
        poll_seconds=float(worker.get("poll_seconds", 5)),
        job_timeout_seconds=float(worker.get("job_timeout_seconds", 600)),
        heartbeat_seconds=float(worker.get("heartbeat_seconds", 60)),
        adapters={**DEFAULT_ADAPTERS, **data.get("adapters", {})},
        solidworks=data.get("solidworks", {}),
        autocad=data.get("autocad", {}),
    )

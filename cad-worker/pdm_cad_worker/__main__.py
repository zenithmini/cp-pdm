"""python -m pdm_cad_worker run|once|check [-c worker.toml]"""

import argparse
import logging
import logging.handlers
import signal
import sys
from pathlib import Path

from . import __version__
from .client import ApiError, Client
from .config import load
from .runner import Runner


def setup_logging(workdir: Path, verbose: bool) -> None:
    workdir.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s：%(message)s")
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    root.addHandler(console)
    log_file = logging.handlers.RotatingFileHandler(workdir / "worker.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8")
    log_file.setFormatter(fmt)
    root.addHandler(log_file)
    logging.getLogger("httpx").setLevel(logging.WARNING)


def check(runner: Runner, client: Client) -> int:
    ok = True
    print(f"PDM CAD Worker {__version__}，名稱 {runner.config.worker_name}")
    print(f"伺服器：{runner.config.server_url}")
    try:
        r = client._request("GET", "/api/health")
        print(f"  ✔ 連線正常（{r.status_code}）")
    except Exception as e:
        print(f"  ✘ 連不到伺服器：{e}")
        return 1
    try:
        client._request("POST", "/api/cad/jobs/0/heartbeat", json={"attempt": 0})
    except ApiError as e:
        if e.status in (401, 403):
            print(f"  ✘ 金鑰無效或沒有 CAD Worker 權限（{e}）")
            ok = False
        else:
            print("  ✔ 金鑰有 CAD Worker 權限")
    for adapter in {id(a): a for a in runner.adapters.values()}.values():
        kinds = [k for k, a in runner.adapters.items() if a is adapter]
        try:
            print(f"  ✔ {adapter.name}（{', '.join(kinds)}）：{adapter.check()}")
        except BaseException as e:  # noqa: BLE001 — SystemExit 也只要印出
            print(f"  ✘ {adapter.name}（{', '.join(kinds)}）：{e}")
            ok = False
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pdm-cad-worker", description="PDM CAD Worker")
    parser.add_argument("command", choices=["run", "once", "check"], help="run：持續處理；once：處理一件就結束；check：檢查設定")
    parser.add_argument("-c", "--config", default="worker.toml", help="設定檔路徑（預設 worker.toml）")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)

    config = load(args.config)
    setup_logging(config.workdir, args.verbose)
    client = Client(config.server_url, config.api_key, ca_file=config.ca_file)
    runner = Runner(config, client)
    if args.command == "check":
        return check(runner, client)
    if args.command == "once":
        try:
            worked = runner.run_once()
        finally:
            runner.close()
        print("已處理一件工作" if worked else "目前沒有工作")
        return 0
    signal.signal(signal.SIGTERM, lambda *_: runner.stop())
    try:
        runner.run()
    except KeyboardInterrupt:
        runner.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())

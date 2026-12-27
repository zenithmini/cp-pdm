"""P110 中繼部署腳本（deploy/line-relay.sh）：用假的 docker 與 curl 確認寫入 .env 的內容，金鑰不出現在命令列。"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SECRET = "0123456789abcdef" * 2
DOCKER = """#!/bin/bash
echo "$*" >> "$LOG"
if [[ "$1" == run ]]; then
  for a in "$@"; do [[ "$a" == *:/secrets:ro ]] && cp "${a%%:*}/secrets.json" "$LOG.secrets"; done
  echo "name=$RELAY_NAME token=$CLOUDFLARE_API_TOKEN" >> "$LOG.env"
  [[ -n "$FAIL" ]] && { echo "Authentication error"; exit 1; }
  echo "Deployed $RELAY_NAME triggers"; echo "  https://$RELAY_NAME.campower.workers.dev"
fi
"""
CURL = """#!/bin/bash
echo "curl $*" >> "$LOG"; cat >> "$LOG.curl"
echo '{"connected":true,"since":"2026-12-09T02:00:00.000Z"}'
"""


@pytest.fixture()
def box(tmp_path):
    (tmp_path / "deploy").mkdir()
    (tmp_path / "line-relay").mkdir()
    (tmp_path / "bin").mkdir()
    shutil.copy(ROOT / "deploy/line-relay.sh", tmp_path / "deploy")
    shutil.copy(ROOT / "deploy/.env.example", tmp_path / "deploy/.env")
    for name, text in (("docker", DOCKER), ("curl", CURL)):
        f = tmp_path / "bin" / name
        f.write_text(text)
        f.chmod(0o755)

    def run(*args, fill=True, **env):
        e = tmp_path / "deploy/.env"
        if fill:
            e.write_text(e.read_text().replace("CHANNEL_SECRET=\n", f"CHANNEL_SECRET={SECRET}\n").replace("ACCESS_TOKEN=\n", "ACCESS_TOKEN=at/+=\n"))
        r = subprocess.run(["bash", str(tmp_path / "deploy/line-relay.sh"), *args], capture_output=True, text=True, timeout=30, env={
            **os.environ, "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}", "LOG": str(tmp_path / "log"), "CLOUDFLARE_API_TOKEN": "cf-token",
            "FAIL": "", **env})
        got = dict(x.split("=", 1) for x in e.read_text().splitlines() if x.startswith("PDM_LINE_"))
        return r, got

    run.path = tmp_path
    return run


def test_deploy_and_rotate(box):
    r, env = box()
    assert r.returncode == 0, r.stdout + r.stderr
    assert env["PDM_LINE_RELAY_URL"] == "https://pdm-line-relay.campower.workers.dev" and env["PDM_LINE_ACCESS_TOKEN"] == "at/+="
    token = env["PDM_LINE_RELAY_TOKEN"]
    assert len(token) == 64 and json.loads((box.path / "log.secrets").read_text()) == {"LINE_CHANNEL_SECRET": SECRET, "RELAY_TOKEN": token}
    log = (box.path / "log").read_text()
    assert "compose up -d backend worker line" in log and not any(x in log for x in (SECRET, token, "cf-token"))
    assert token in (box.path / "log.curl").read_text() and token not in r.stdout and "cf-token" not in r.stdout
    # 再執行沿用同一把金鑰；--rotate 才換；測試機用另一個名稱並記住
    assert box()[1]["PDM_LINE_RELAY_TOKEN"] == token
    r, env = box("--rotate", "--name", "pdm-line-relay-test")
    assert env["PDM_LINE_RELAY_TOKEN"] != token and env["PDM_LINE_RELAY_URL"].startswith("https://pdm-line-relay-test.")
    assert box()[1]["PDM_LINE_RELAY_URL"].startswith("https://pdm-line-relay-test.")


def test_refuses(box):
    r, _ = box(fill=False)
    assert r.returncode == 1 and "PDM_LINE_CHANNEL_SECRET" in r.stderr
    assert box("--name", "A B")[0].returncode == 1 and box("--x")[0].returncode == 2 and box("--status")[0].returncode == 1
    r, env = box(FAIL="1")
    assert r.returncode == 1 and "部署失敗" in r.stderr and env["PDM_LINE_RELAY_URL"] == env["PDM_LINE_RELAY_TOKEN"] == ""

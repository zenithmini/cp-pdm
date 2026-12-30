"""P111 試用機腳本：install.sh --trial 與 trial.sh。用假的 docker 記錄執行順序，更新用真的 git。"""

import fcntl
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOCKER = """#!/bin/bash
echo "$*" >> "$LOG"
[[ -n "$FAIL" && "$*" == *"$FAIL"* ]] && exit 1
[[ "$*" == *"trial accounts"* ]] && echo "    rd-lead  林志豪  研發主管"
[[ "$*" == "compose cp caddy:"* ]] && echo cert > "${!#}"
exit 0
"""


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture()
def box(tmp_path):
    """開發端 origin 與試用機 repo 兩份；回傳執行腳本的函式。"""
    origin, repo = tmp_path / "origin", tmp_path / "repo"
    (origin / "deploy/updater").mkdir(parents=True)
    (origin / "backend/app").mkdir(parents=True)
    for f in ("install.sh", "trial.sh", ".env.example", "updater/pdm_package.py"):
        shutil.copy(ROOT / "deploy" / f, origin / "deploy" / f)
    (origin / "backend/app/version.py").write_text('VERSION = "1.0.0"\n')
    (origin / ".gitignore").write_text("deploy/.env\ndeploy/.admin-initial-password\ndeploy/pdm-root.crt\ndeploy/.trial.lock\n__pycache__/\n")
    (tmp_path / "bin").mkdir()
    fake = tmp_path / "bin/docker"
    fake.write_text(DOCKER)
    fake.chmod(0o755)
    git(origin, "init", "-q", "-b", "claude/rd-integration")
    git(origin, "add", "-A")
    git(origin, "commit", "-qm", "1.0.0")
    git(tmp_path, "clone", "-q", str(origin), str(repo))
    log = tmp_path / "log"

    def run(script, *args, answer="", **env):
        log.write_text("")
        e = {**os.environ, "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}", "LOG": str(log), "FAIL": "", "PDM_TRIAL_WAIT": "1", **env}
        e.pop("USER", None)  # 有些環境沒有這個變數
        r = subprocess.run(["bash", str(repo / "deploy" / script), *args], input=answer, capture_output=True, text=True, timeout=60, env=e)
        return r, log.read_text().splitlines()

    run.repo, run.origin, run.tmp = repo, origin, tmp_path
    return run


def install(box, *extra):
    return box("install.sh", "--trial", "--env-only", "--backup-dir", str(box.tmp / "nas"), "--data-dir", str(box.tmp / "data"), *extra)


def env_of(box):
    return dict(x.split("=", 1) for x in (box.repo / "deploy/.env").read_text().splitlines() if "=" in x and not x.startswith("#"))


def release(box, version):
    (box.origin / "backend/app/version.py").write_text(f'VERSION = "{version}"\n')
    git(box.origin, "commit", "-qam", version)


def test_trial_install_settings(box):
    r, _ = install(box)
    assert r.returncode == 0, r.stdout + r.stderr
    env = env_of(box)
    assert env["PDM_TRIAL"] == "true" and env["PDM_SITE_ADDRESS"] == "pdm-test.company.local"
    assert len(env["PDM_TRIAL_PASSWORD"]) >= 12 and env["PDM_TRIAL_PASSWORD"] not in (env["PDM_ADMIN_PASSWORD"], env["POSTGRES_PASSWORD"])
    assert (box.tmp / "nas/.pdm-backup-target").exists() and env["PDM_FILES_DIR"] == str(box.tmp / "data/files")
    assert not subprocess.run(["git", "status", "--porcelain"], cwd=box.repo, capture_output=True, text=True).stdout  # 密碼檔不會被提交


def test_production_host_cannot_become_trial(box):
    """正式機：不能改成試用機，trial.sh 全部拒絕，沒有執行任何 docker 指令。"""
    r, _ = box("install.sh", "--yes", "--env-only", "--backup-dir", str(box.tmp / "nas"))
    assert r.returncode == 0 and env_of(box)["PDM_TRIAL"] == "false"
    before = (box.repo / "deploy/.env").read_text()
    r, log = install(box)
    assert r.returncode == 1 and "不是試用機" in r.stderr and not log
    for args in (["accounts"], ["update"], ["reset", "--yes"], ["reset", "--empty", "--yes"], []):
        r, log = box("trial.sh", *args)
        assert r.returncode == 1 and "拒絕執行" in r.stderr and not log, args
    assert (box.repo / "deploy/.env").read_text() == before
    (box.repo / "deploy/.env").unlink()
    assert "找不到 .env" in box("trial.sh", "reset")[0].stderr


def test_reset_needs_confirmation_and_stops_services_first(box):
    install(box)
    for answer in ("", "no\n", "清\n"):
        r, log = box("trial.sh", "reset", answer=answer)
        assert r.returncode == 1 and not log, answer
    for args, answer, tail in ((["reset"], "清空\n", "trial reset"), (["reset", "--empty"], "YES\n", "trial reset --empty")):
        r, log = box("trial.sh", *args, answer=answer)
        assert r.returncode == 0, r.stdout + r.stderr
        i = next(n for n, x in enumerate(log) if x.endswith(tail))
        assert log[0] == "compose stop caddy frontend line backend worker" and i < log.index("compose up -d")
    # 清空失敗：服務要重新啟動，並回報失敗
    r, log = box("trial.sh", "reset", "--yes", FAIL="trial reset")
    assert r.returncode == 1 and log[-1] == "compose up -d" and "沒有完成" in r.stderr
    assert box("trial.sh", "reset", "--x")[0].returncode == 1 and box("trial.sh", "x")[0].returncode == 2


def test_only_one_at_a_time(box):
    """清空要幾分鐘，連按兩次或開兩個視窗時，第二個要拒絕。"""
    install(box)
    with open(box.repo / "deploy/.trial.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        r, log = box("trial.sh", "reset", "--yes")
        assert r.returncode == 1 and "正在執行" in r.stderr and not log
    assert box("trial.sh", "reset", "--yes")[0].returncode == 0


def test_update_backs_up_first_and_keeps_local_settings(box):
    install(box)
    r, log = box("trial.sh", "update")
    assert r.returncode == 0 and "已經是最新版" in r.stdout and not log
    release(box, "1.1.0")
    env = (box.repo / "deploy/.env").read_text()
    head = (box.repo / ".git/HEAD").read_text()
    r, log = box("trial.sh", "update", FAIL="backup.sh")  # 備份失敗就不更新
    assert r.returncode == 1 and "沒有更新" in r.stderr and "1.0.0" in (box.repo / "backend/app/version.py").read_text()
    r, log = box("trial.sh", "update")
    assert r.returncode == 0, r.stdout + r.stderr
    assert re.search(r"1\.0\.0（\w{7,}） → 1\.1\.0（\w{7,}）", r.stdout) and "1.1.0" in (box.repo / "backend/app/version.py").read_text()
    assert log[0].endswith("backup.sh") and log[1] == "compose up -d --build"
    assert (box.repo / "deploy/.env").read_text() == env and (box.repo / ".git/HEAD").read_text() == head
    release(box, "1.2.0")
    (box.repo / "deploy/trial.sh").write_text((box.repo / "deploy/trial.sh").read_text() + "# 改過\n")
    r, log = box("trial.sh", "update")
    assert r.returncode == 1 and "改過" in r.stderr and not log


def test_accounts_prints_client_setup(box):
    install(box, "--site", "pdm-t.example.local")
    r, _ = box("trial.sh", "accounts")
    assert r.returncode == 0, r.stderr
    assert "https://pdm-t.example.local" in r.stdout and "林志豪" in r.stdout
    assert "scp " in r.stdout and "$env:TEMP\\pdm-root.crt" in r.stdout and "Import-Certificate" in r.stdout
    assert "Add-Content $env:windir\\System32\\drivers\\etc\\hosts \"`r`n" in r.stdout and " pdm-t.example.local\"" in r.stdout
    # Mac：匯入同一張根憑證、加入主機名稱
    mac = r.stdout.split("Mac：")[1].splitlines()
    assert mac[1].startswith("scp ") and mac[1].endswith("/deploy/pdm-root.crt /tmp/pdm-root.crt")
    assert mac[2] == "sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain /tmp/pdm-root.crt"
    assert re.fullmatch(r"echo '\S+ pdm-t\.example\.local' \| sudo tee -a /etc/hosts", mac[3])
    assert env_of(box)["PDM_ADMIN_PASSWORD"] not in r.stdout

"""P89：線上系統更新（更新包驗證、後端 API、GitHub 來源、主機端 update.sh 流程）。"""

import hashlib
import io
import json
import os
import shutil
import subprocess
import tarfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from app.config import get_settings
from app.db import engine
from app.services import system_update
from app.services import update_package as up
from app.version import VERSION

REPO = Path(__file__).resolve().parents[2]
U = "/api/system/updates"


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json() if r.content else None


def bump(v: str, minor: int = 1) -> str:
    a, b, c = up.parse_version(v)
    return f"{a}.{b + minor}.0"


def make_src(root: Path, version: str, extra: dict | None = None) -> Path:
    src = root / f"src-{version}"
    (src / "backend/app").mkdir(parents=True, exist_ok=True)
    (src / "backend/app/version.py").write_text(f'VERSION = "{version}"\n')
    (src / "README.md").write_text(f"PDM {version}\n")
    for k, v in (extra or {}).items():
        (src / k).parent.mkdir(parents=True, exist_ok=True)
        (src / k).write_text(v)
    return src


def make_pkg(root: Path, version: str, extra: dict | None = None, min_from: str = "") -> Path:
    src = make_src(root, version, extra)
    out = root / f"pdm-update-{version}.tar.gz"
    up.make(str(src), str(out), version, "abc123", min_from=min_from, notes=f"本版 {version}")
    return out


def raw_pkg(root: Path, name: str, members: list[tuple], manifest: dict | None = None) -> Path:
    """members：(名稱, 內容 bytes 或 None=資料夾, 類型) ；manifest 為 None 時不放。"""
    out = root / name
    with tarfile.open(out, "w:gz") as tf:
        if manifest is not None:
            data = json.dumps(manifest).encode()
            ti = tarfile.TarInfo(f"{manifest.get('_top', 'pdm-9.0.0')}/manifest.json")
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
        for m in members:
            ti = tarfile.TarInfo(m[0])
            if len(m) > 2 and m[2] == "sym":
                ti.type, ti.linkname = tarfile.SYMTYPE, "/etc/passwd"
                tf.addfile(ti)
            else:
                ti.size = len(m[1])
                tf.addfile(ti, io.BytesIO(m[1]))
    return out


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# ---------------------------------------------------------------- 更新包


def test_package_verify_and_extract(tmp_path):
    good = make_pkg(tmp_path, "9.1.0", {"deploy/update.sh": "echo hi\n"}, min_from="1.0.0")
    info = up.verify(str(good), "9.0.0")
    assert info["version"] == "9.1.0" and info["files"] == 3 and not info["has_images"] and info["notes"] == "本版 9.1.0"
    assert (tmp_path / "pdm-update-9.1.0.tar.gz.sha256").read_text().split()[0] == up.sha256_file(str(good))
    top = up.extract(str(good), str(tmp_path / "x"), "9.0.0")
    assert Path(top, "deploy/update.sh").read_text() == "echo hi\n" and Path(top).name == "pdm-9.1.0"

    bad = [
        ("降版", lambda: up.verify(str(good), "9.1.0"), "沒有比目前"),
        ("太舊", lambda: up.verify(str(make_pkg(tmp_path, "9.2.0", min_from="9.1.5")), "9.1.0"), "太舊"),
        ("不是 tar", lambda: up.verify(str(tmp_path / "x" / "pdm-9.1.0" / "README.md")), "不是有效"),
    ]
    files = {"backend/app/version.py": sha(b'VERSION = "9.0.0"\n')}
    base = {"format": 1, "product": "pdm", "version": "9.0.0", "files": files, "_top": "pdm-9.0.0"}
    vp = ("pdm-9.0.0/backend/app/version.py", b'VERSION = "9.0.0"\n')
    cases = [
        ("..", [vp, ("pdm-9.0.0/../evil.txt", b"x")], base, "不安全"),
        ("絕對路徑", [vp, ("/etc/evil", b"x")], base, "不安全"),
        ("連結", [vp, ("pdm-9.0.0/link", b"", "sym")], base, "連結"),
        ("缺 manifest", [vp], None, "缺少 manifest"),
        ("檢查碼不符", [("pdm-9.0.0/backend/app/version.py", b"changed")], base, "檢查碼不符"),
        ("多出檔案", [vp, ("pdm-9.0.0/extra.txt", b"x")], base, "多出"),
        ("本機設定", [vp, ("pdm-9.0.0/deploy/.env", b"x")], {**base, "files": {**files, "deploy/.env": sha(b"x")}}, "本機設定"),
        ("兩個資料夾", [vp, ("other/a.txt", b"x")], base, "一個最上層"),
        ("別的產品", [vp], {**base, "product": "x"}, "不是 PDM"),
    ]
    for i, (label, members, manifest, msg) in enumerate(cases):
        p = raw_pkg(tmp_path, f"bad{i}.tar.gz", members, manifest)
        bad.append((label, lambda p=p: up.verify(str(p), "1.0.0"), msg))
    for label, fn, msg in bad:
        with pytest.raises(up.PackageError) as e:
            fn()
        assert msg in str(e.value), (label, str(e.value))


def test_deploy_copy_and_cli_in_sync(tmp_path):
    assert (REPO / "deploy/updater/pdm_package.py").read_text() == (REPO / "backend/app/services/update_package.py").read_text()
    pkg = make_pkg(tmp_path, "9.3.0")
    r = subprocess.run(["python3", str(REPO / "deploy/updater/pdm_package.py"), "verify", str(pkg), "--current", "9.2.0"],
                       capture_output=True, text=True)
    assert r.returncode == 0 and json.loads(r.stdout)["version"] == "9.3.0"
    r = subprocess.run(["python3", str(REPO / "deploy/updater/pdm_package.py"), "verify", str(pkg), "--current", "9.3.0"],
                       capture_output=True, text=True)
    assert r.returncode == 1 and "沒有比目前" in r.stderr
    st = tmp_path / "status.json"
    up.step(str(st), "verify", "running", "")
    up.step(str(st), "verify", "ok", "完成")
    up.step(str(st), "_final", "succeeded", "")
    d = json.loads(st.read_text())
    assert d["status"] == "succeeded" and [s["name"] for s in d["steps"]] == ["verify"] and d["steps"][0]["state"] == "ok"
    assert up.repo_version(str(REPO)) == VERSION


# ---------------------------------------------------------------- 後端 API


@pytest.fixture
def updir(tmp_path, monkeypatch):
    d = tmp_path / "update"
    monkeypatch.setattr(get_settings(), "update_dir", str(d))
    return d


def test_upload_start_cancel_sync_and_notice(client, admin, make_user, updir, tmp_path):
    eng = make_user("eng")
    assert ok(client.get("/api/health"))["version"] == VERSION
    new = bump(VERSION)
    pkg = make_pkg(tmp_path, new)
    files = {"file": (pkg.name, pkg.read_bytes(), "application/gzip")}
    assert client.post(f"{U}/upload", headers=eng, files=files).status_code == 403
    r = client.post(f"{U}/upload", headers=admin, files={"file": ("x.zip", b"abc", "application/zip")})
    assert r.status_code == 422 and ".tar.gz" in r.text
    old = make_pkg(tmp_path, VERSION)
    r = client.post(f"{U}/upload", headers=admin, files={"file": (old.name, old.read_bytes(), "application/gzip")})
    assert r.status_code == 422 and "沒有比目前" in r.text
    u = ok(client.post(f"{U}/upload", headers=admin, files=files), 201)
    assert u["to_version"] == new and u["from_version"] == VERSION and u["status"] == "validated" and u["sha256"] == up.sha256_file(str(pkg))
    assert u["notes"] == f"本版 {new}" and (updir / "packages" / f"{u['id']}-{pkg.name}").exists()
    assert not [f for f in os.listdir(updir / "packages") if f.startswith(".")]

    # 執行器未連線
    o = ok(client.get(U, headers=admin))
    assert o["version"] == VERSION and not o["agent"]["online"] and "PDM_REPO_DIR" in o["agent"]["hint"]
    now = datetime.now(timezone.utc)
    (updir / "agent.json").write_text(json.dumps({"heartbeat": now.isoformat(), "version": VERSION, "error": ""}))
    assert ok(client.get(U, headers=admin))["agent"]["online"]
    (updir / "agent.json").write_text(json.dumps({"heartbeat": now.isoformat(), "version": "", "error": "找不到 deploy/update.sh"}))
    a = ok(client.get(U, headers=admin))["agent"]
    assert not a["online"] and "找不到" in a["hint"]
    (updir / "agent.json").write_text(json.dumps({"heartbeat": (now - timedelta(minutes=5)).isoformat()}))
    assert not ok(client.get(U, headers=admin))["agent"]["online"]

    # 開始：確認文字、權限、公告
    assert client.post(f"{U}/{u['id']}/start", headers=eng, json={"confirm": "更新"}).status_code == 403
    r = client.post(f"{U}/{u['id']}/start", headers=admin, json={"confirm": "好"})
    assert r.status_code == 422 and "更新" in r.text
    assert client.post(f"{U}/{u['id']}/start", headers=admin, json={"confirm": "更新", "notice_minutes": 999}).status_code == 422
    s = ok(client.post(f"{U}/{u['id']}/start", headers=admin, json={"confirm": "更新", "notice_minutes": 10}))
    assert s["status"] == "queued"
    req = json.loads((updir / "request.json").read_text())
    assert req["id"] == u["id"] and req["package"] == f"packages/{u['id']}-{pkg.name}" and req["to_version"] == new
    assert datetime.fromisoformat(req["start_after"]) > now + timedelta(minutes=9)
    n = ok(client.get("/api/system/notice", headers=eng))
    assert n["version"] == VERSION and n["notice"]["to_version"] == new and not n["notice"]["running"]
    # 同時只能一個
    u2 = ok(client.post(f"{U}/upload", headers=admin, files=files), 201)
    r = client.post(f"{U}/{u2['id']}/start", headers=admin, json={"confirm": "更新"})
    assert r.status_code == 409 and "進行中" in r.text
    assert client.post(f"{U}/{u['id']}/start", headers=admin, json={"confirm": "更新"}).status_code == 409

    # 取消（還沒開始）
    c = ok(client.post(f"{U}/{u['id']}/cancel", headers=admin))
    assert c["status"] == "cancelled" and not (updir / "request.json").exists()
    assert ok(client.get("/api/system/notice", headers=eng))["notice"] is None
    assert client.post(f"{U}/{u['id']}/cancel", headers=admin).status_code == 409

    # 再開始 u2，模擬執行器回寫狀態與記錄
    ok(client.post(f"{U}/{u2['id']}/start", headers=admin, json={"confirm": "更新"}))
    st = updir / "status.json"
    up.step(str(st), "verify", "running", "")
    up.step(str(st), "verify", "ok", f"{VERSION} → {new}")
    up.step(str(st), "backup", "running", "")
    (updir / "log.txt").write_text("x" * (system_update.LOG_MAX + 500) + "END")
    o = ok(client.get(U, headers=admin))
    assert o["current"]["id"] == u2["id"] and o["current"]["status"] == "running" and len(o["current"]["steps"]) == 2
    assert len(o["current"]["log"]) == system_update.LOG_MAX and o["current"]["log"].endswith("END")
    assert ok(client.get("/api/system/notice", headers=eng))["notice"]["running"]
    # 執行中不能取消
    assert client.post(f"{U}/{u2['id']}/cancel", headers=admin).status_code == 409
    up.step(str(st), "backup", "failed", "備份失敗")
    up.step(str(st), "_final", "failed", "更新前備份失敗，未變更系統")
    d = ok(client.get(f"{U}/{u2['id']}", headers=admin))
    assert d["status"] == "failed" and "備份失敗" in d["error"] and d["finished_at"]
    assert ok(client.get("/api/system/notice", headers=eng))["notice"] is None
    item = next(i for i in ok(client.get("/api/system/status", headers=admin))["items"] if i["key"] == "update")
    assert item["status"] == "warn" and "失敗" in item["message"]
    acts = str(ok(client.get("/api/audit", headers=admin, params={"entity_type": "system_update"})))
    for a in ("system_update_validated", "system_update_start", "system_update_cancel", "system_update_finished"):
        assert a in acts


def test_github_releases_and_download(client, admin, updir, tmp_path):
    new = bump(VERSION)
    pkg = make_pkg(tmp_path, new)
    data = pkg.read_bytes()
    state = {"sha": sha(data)}

    def handler(req: httpx.Request):
        p = req.url.path
        if p.endswith("/releases"):
            return httpx.Response(200, json=[
                {"tag_name": f"v{new}", "name": f"PDM v{new}", "body": "新功能", "draft": False, "published_at": "2027-01-01T00:00:00Z",
                 "assets": [{"name": pkg.name, "size": len(data), "url": "https://api.github.com/assets/1"},
                            {"name": pkg.name + ".sha256", "url": "https://api.github.com/assets/2"}]},
                {"tag_name": f"v{VERSION}", "draft": False, "assets": []},
                {"tag_name": "nightly", "draft": False, "assets": []},
                {"tag_name": "v9.9.9", "draft": True, "assets": []},
            ])
        if p.endswith(f"/releases/tags/v{new}"):
            return httpx.Response(200, json={"tag_name": f"v{new}", "assets": [
                {"name": pkg.name, "url": "https://api.github.com/assets/1"},
                {"name": pkg.name + ".sha256", "url": "https://api.github.com/assets/2"}]})
        if p.endswith("/releases/tags/v0.0.1"):
            return httpx.Response(200, json={"tag_name": "v0.0.1", "assets": [{"name": "pdm-update-0.0.1.tar.gz", "url": "https://api.github.com/assets/9"}]})
        if p == "/assets/1":
            assert req.headers["accept"] == "application/octet-stream"
            return httpx.Response(200, content=data)
        if p == "/assets/2":
            return httpx.Response(200, text=f"{state['sha']}  {pkg.name}\n")
        return httpx.Response(404)

    system_update.http_transport = httpx.MockTransport(handler)
    try:
        r = ok(client.get(f"{U}/github", headers=admin))
        assert [x["version"] for x in r["releases"]] == [new, VERSION]
        assert r["releases"][0]["newer"] and r["releases"][0]["asset"] == pkg.name and r["releases"][0]["has_sha256"]
        assert not r["releases"][1]["newer"]
        r = client.post(f"{U}/github/v0.0.1/download", headers=admin)
        assert r.status_code == 422 and ".sha256" in r.text
        state["sha"] = "0" * 64
        r = client.post(f"{U}/github/v{new}/download", headers=admin)
        assert r.status_code == 422 and "檢查碼" in r.text
        assert not [f for f in os.listdir(updir / "packages") if f.endswith(".tar.gz")]
        state["sha"] = sha(data)
        u = ok(client.post(f"{U}/github/v{new}/download", headers=admin), 201)
        assert u["source"] == "github" and u["to_version"] == new and u["sha256"] == sha(data)
        system_update.http_transport = httpx.MockTransport(lambda req: httpx.Response(401))
        r = client.get(f"{U}/github", headers=admin)
        assert r.status_code == 502 and "PDM_UPDATE_GITHUB_TOKEN" in r.text

        def boom(req):
            raise httpx.ConnectError("no route")

        system_update.http_transport = httpx.MockTransport(boom)
        r = client.get(f"{U}/github", headers=admin)
        assert r.status_code == 502 and "上傳更新包" in r.text
    finally:
        system_update.http_transport = None


def test_migration_downgrade():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0070")
    assert "system_updates" not in inspect(engine).get_table_names()
    command.upgrade(cfg, "head")
    assert "system_updates" in inspect(engine).get_table_names()


# ---------------------------------------------------------------- 主機端 update.sh（假的 docker）

FAKE_DOCKER = r"""#!/usr/bin/env bash
echo "$*" >> "$FAKE_DIR/calls.log"
args="$*"
ver() { python3 -c "import re,sys;print(re.search(r'\"(.+)\"', open(sys.argv[1]).read()).group(1))" "$PDM_REPO_DIR/backend/app/version.py"; }
case "$args" in
  *"config --services"*) printf 'caddy\nbackend\nfrontend\nupdater\n' ;;
  *"run --rm backup backup.sh"*) exit "${FAKE_BACKUP_RC:-0}" ;;
  *"run --rm backup sh -c"*) echo "/backup/db/pdm-20270101-010000.dump" ;;
  *"exec -T backend"*) v="$(ver)"; if [[ -f "$FAKE_DIR/broken" && "$(cat "$FAKE_DIR/broken")" == "$v" ]]; then echo broken; else echo "$v"; fi ;;
  *"exec -T frontend"*) exit 0 ;;
  *) exit 0 ;;
esac
"""


def setup_repo(tmp_path: Path) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    (repo / "deploy/updater").mkdir(parents=True)
    (repo / "deploy/certs").mkdir()
    (repo / "backend/app").mkdir(parents=True)
    shutil.copy(REPO / "deploy/update.sh", repo / "deploy/update.sh")
    shutil.copy(REPO / "deploy/updater/pdm_package.py", repo / "deploy/updater/pdm_package.py")
    (repo / "backend/app/version.py").write_text('VERSION = "1.88.0"\n')
    (repo / "deploy/.env").write_text("SECRET=keep\n")
    (repo / "deploy/certs/pdm.crt").write_text("CERT")
    (repo / "deploy/docker-compose.yml").write_text("services: {}\n")
    (repo / "old.txt").write_text("old")
    fake = tmp_path / "fake"
    fake.mkdir()
    (fake / "docker").write_text(FAKE_DOCKER)
    (fake / "docker").chmod(0o755)
    return repo, fake


def run_update(repo: Path, fake: Path, pkg: Path, **env) -> subprocess.CompletedProcess:
    e = {**os.environ, "PDM_REPO_DIR": str(repo), "PDM_UPDATE_DOCKER": str(fake / "docker"), "FAKE_DIR": str(fake),
         "PDM_UPDATE_STATUS": str(fake / "status.json"), "PDM_UPDATE_HEALTH_TIMEOUT": "2", "PDM_UPDATE_HEALTH_INTERVAL": "1", **env}
    return subprocess.run(["bash", str(repo / "deploy/update.sh"), str(pkg)], env=e, capture_output=True, text=True, timeout=120)


def calls(fake: Path) -> list[str]:
    p = fake / "calls.log"
    return p.read_text().splitlines() if p.exists() else []


@pytest.mark.skipif(shutil.which("bash") is None, reason="需要 bash")
def test_update_script_success_rollback_and_failures(tmp_path):
    repo, fake = setup_repo(tmp_path)
    pkg = make_pkg(tmp_path, "1.89.0", {"new.txt": "new", "old.txt": "changed", "deploy/update.sh": (REPO / "deploy/update.sh").read_text(),
                                        "deploy/updater/pdm_package.py": (REPO / "deploy/updater/pdm_package.py").read_text()})

    # 驗證失敗（降版）：不備份、不變更
    r = run_update(repo, fake, make_pkg(tmp_path, "1.80.0"))
    assert r.returncode == 1 and "沒有比目前" in r.stdout and not any("backup" in c for c in calls(fake))
    assert json.loads((fake / "status.json").read_text())["status"] == "failed"

    # 備份失敗：停止，系統不變
    r = run_update(repo, fake, pkg, FAKE_BACKUP_RC="1")
    assert r.returncode == 1 and (repo / "old.txt").read_text() == "old" and not any(" build " in c for c in calls(fake))
    assert "備份失敗" in json.loads((fake / "status.json").read_text())["error"]

    # 健康檢查失敗：自動還原原始碼與資料庫
    (fake / "calls.log").unlink()
    (fake / "status.json").unlink()
    (fake / "broken").write_text("1.89.0")
    r = run_update(repo, fake, pkg)
    assert r.returncode == 2, r.stdout + r.stderr
    st = json.loads((fake / "status.json").read_text())
    assert st["status"] == "rolled_back" and "已自動還原到 1.88.0" in st["error"]
    assert 'VERSION = "1.88.0"' in (repo / "backend/app/version.py").read_text() and not (repo / "new.txt").exists()
    assert (repo / "old.txt").read_text() == "old"
    c = calls(fake)
    assert any("restore-inner.sh pdm-20270101-010000.dump" in x for x in c)
    assert list((repo / "deploy/updates").glob("rollback-1.88.0-*.tar.gz"))

    # 成功
    (fake / "broken").unlink()
    (fake / "calls.log").unlink()
    (fake / "status.json").unlink()
    r = run_update(repo, fake, pkg)
    assert r.returncode == 0, r.stdout + r.stderr
    st = json.loads((fake / "status.json").read_text())
    assert st["status"] == "succeeded"
    assert [s["name"] for s in st["steps"]] == ["verify", "backup", "snapshot", "build", "switch", "health", "cleanup"]
    assert all(s["state"] == "ok" for s in st["steps"])
    assert 'VERSION = "1.89.0"' in (repo / "backend/app/version.py").read_text() and (repo / "new.txt").read_text() == "new"
    assert (repo / "deploy/.env").read_text() == "SECRET=keep\n" and (repo / "deploy/certs/pdm.crt").read_text() == "CERT"
    assert not (repo / "manifest.json").exists()
    c = calls(fake)
    order = [next(i for i, x in enumerate(c) if k in x) for k in ("backup backup.sh", " build ", " up -d --no-build", "exec -T backend")]
    assert order == sorted(order) and "updater" not in next(x for x in c if " up -d --no-build" in x)
    assert not any("restore-inner" in x for x in c)
    assert not list((repo / "deploy/updates").glob("work-*"))

    # 模擬模式不變更
    pkg2 = make_pkg(tmp_path, "1.90.0")
    e = {**os.environ, "PDM_REPO_DIR": str(repo), "PDM_UPDATE_DOCKER": str(fake / "docker"), "FAKE_DIR": str(fake)}
    r = subprocess.run(["bash", str(repo / "deploy/update.sh"), "--dry-run", str(pkg2)], env=e, capture_output=True, text=True)
    assert r.returncode == 0 and "模擬模式" in r.stdout and 'VERSION = "1.89.0"' in (repo / "backend/app/version.py").read_text()


@pytest.mark.skipif(shutil.which("git") is None, reason="需要 git")
def test_make_update_package_script(tmp_path):
    repo = tmp_path / "r"
    (repo / "deploy/updater").mkdir(parents=True)
    shutil.copy(REPO / "deploy/make-update-package.sh", repo / "deploy/make-update-package.sh")
    shutil.copy(REPO / "deploy/updater/pdm_package.py", repo / "deploy/updater/pdm_package.py")
    (repo / "backend/app").mkdir(parents=True)
    (repo / "backend/app/version.py").write_text('VERSION = "1.95.0"\n')
    (repo / "README.md").write_text("| 階段 | 內容 | 狀態 |\n| P95 測試功能 | 新的功能說明 | ✅ 完成 |\n")
    (repo / ".gitignore").write_text("deploy/.env\n")
    (repo / "deploy/.env").write_text("SECRET")
    g = ["git", "-C", str(repo), "-c", "user.email=t@example.com", "-c", "user.name=t"]
    subprocess.run([*g[:3], "init", "-q"], check=True)
    subprocess.run([*g, "add", "-A"], check=True)
    subprocess.run([*g, "commit", "-qm", "init"], check=True)
    r = subprocess.run(["bash", str(repo / "deploy/make-update-package.sh"), "--out", str(tmp_path / "out")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    pkg = tmp_path / "out/pdm-update-1.95.0.tar.gz"
    info = up.verify(str(pkg), "1.89.0")
    assert info["version"] == "1.95.0" and "新的功能說明" in info["notes"] and len(info["commit"]) == 40
    names = tarfile.open(pkg).getnames()
    assert not any(n.endswith("deploy/.env") for n in names)

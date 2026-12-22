"""P89 更新包：驗證、安全解壓與建立。只用 Python 標準函式庫。

同一份程式複製到 deploy/updater/pdm_package.py，由主機端 update.sh 使用；
tests/test_system_update.py 會檢查兩份內容一致，修改時兩邊一起改。

格式：pdm-update-<版號>.tar.gz，只有一個最上層資料夾 pdm-<版號>/，裡面是 repo 檔案，另有：
- manifest.json：format、product、version、commit、created_at、min_from、notes、files（路徑 → sha256）、images、images_sha256
- images.tar（選用）：docker save 的映像檔，給不能連外的主機

指令列：
  python3 pdm_package.py verify PKG [--current 1.88.0]      驗證，輸出 JSON；失敗時退出碼 1
  python3 pdm_package.py extract PKG DEST [--current …]     驗證後解壓到 DEST，輸出最上層資料夾路徑
  python3 pdm_package.py make SRC_DIR OUT --version V --commit C [--min-from V] [--notes-file F] [--images F]
  python3 pdm_package.py version REPO                       讀 REPO/backend/app/version.py 的版號
  python3 pdm_package.py step STATUS_JSON NAME STATE [MESSAGE]   更新狀態檔的步驟（update.sh 用）
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import sys
import tarfile
import tempfile
import time
from datetime import datetime, timezone

FORMAT = 1
PRODUCT = "pdm"
MAX_MEMBERS = 50_000
CHUNK = 1024 * 1024
# 不放進更新包、更新時也不覆蓋的本機檔案
LOCAL_PATHS = ("deploy/.env", "deploy/certs/", "deploy/import/", "deploy/updates/", "deploy/backups/", "backend/data/",
               "cad-worker/worker.toml", "cad-worker/work/")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")


class PackageError(Exception):
    pass


def parse_version(v: str) -> tuple[int, int, int]:
    if not isinstance(v, str) or not VERSION_RE.match(v.strip()):
        raise PackageError(f"版號格式不正確：{v!r}（應為 1.89.0 這種格式）")
    a, b, c = v.strip().split(".")
    return int(a), int(b), int(c)


def is_local(path: str) -> bool:
    return any(path == p.rstrip("/") or path.startswith(p) for p in LOCAL_PATHS)


def _sha256_stream(f) -> str:
    h = hashlib.sha256()
    while True:
        b = f.read(CHUNK)
        if not b:
            return h.hexdigest()
        h.update(b)


def sha256_file(path: str) -> str:
    with open(path, "rb") as f:
        return _sha256_stream(f)


def _check_name(name: str) -> str:
    if not name or name.startswith("/") or "\\" in name or re.match(r"^[A-Za-z]:", name):
        raise PackageError(f"更新包含有不安全的路徑：{name}")
    parts = name.split("/")
    if any(p == ".." for p in parts):
        raise PackageError(f"更新包含有不安全的路徑：{name}")
    return "/".join(p for p in parts if p not in ("", "."))


def verify(pkg, current: str | None = None) -> dict:
    """pkg：檔案路徑或可讀的檔案物件。回傳更新包資訊；有問題時丟出 PackageError。"""
    top = None
    hashes: dict[str, str] = {}
    manifest = None
    n = 0
    try:
        tf = tarfile.open(pkg, "r:gz") if isinstance(pkg, str) else tarfile.open(fileobj=pkg, mode="r:gz")
    except (tarfile.TarError, OSError, EOFError) as e:
        raise PackageError(f"不是有效的更新包（tar.gz）：{e}") from e
    with tf:
        try:
            for m in tf:
                n += 1
                if n > MAX_MEMBERS:
                    raise PackageError("更新包檔案數過多")
                name = _check_name(m.name)
                if not name:
                    continue
                head, _, rest = name.partition("/")
                if top is None:
                    top = head
                elif head != top:
                    raise PackageError("更新包只能有一個最上層資料夾")
                if m.isdir():
                    continue
                if not m.isfile():
                    raise PackageError(f"更新包不能含連結或特殊檔案：{name}")
                if not rest:
                    raise PackageError("更新包最上層只能是資料夾")
                f = tf.extractfile(m)
                if rest == "manifest.json":
                    try:
                        manifest = json.loads(f.read(5 * CHUNK).decode("utf-8"))
                    except (ValueError, UnicodeDecodeError) as e:
                        raise PackageError(f"manifest.json 格式錯誤：{e}") from e
                    continue
                if rest in hashes:
                    raise PackageError(f"更新包有重複的檔案：{rest}")
                hashes[rest] = _sha256_stream(f)
        except (tarfile.TarError, OSError, EOFError) as e:
            raise PackageError(f"更新包損壞：{e}") from e
    if manifest is None or not isinstance(manifest, dict):
        raise PackageError("更新包缺少 manifest.json")
    if manifest.get("product") != PRODUCT or manifest.get("format") != FORMAT:
        raise PackageError("不是 PDM 的更新包，或格式版本不支援")
    version = manifest.get("version", "")
    vt = parse_version(version)
    if top != f"pdm-{version}":
        raise PackageError(f"最上層資料夾應為 pdm-{version}")
    files = manifest.get("files")
    if not isinstance(files, dict) or not files:
        raise PackageError("manifest.json 沒有檔案清單")
    images = manifest.get("images") or None
    expected = dict(files)
    if images:
        expected[images] = manifest.get("images_sha256", "")
    missing = sorted(set(expected) - set(hashes))
    extra = sorted(set(hashes) - set(expected))
    bad = sorted(p for p in expected if p in hashes and hashes[p] != expected[p])
    if missing or extra or bad:
        msg = []
        if missing:
            msg.append(f"缺少 {len(missing)} 個檔案（{', '.join(missing[:3])}）")
        if extra:
            msg.append(f"多出 {len(extra)} 個未列在清單的檔案（{', '.join(extra[:3])}）")
        if bad:
            msg.append(f"{len(bad)} 個檔案檢查碼不符（{', '.join(bad[:3])}）")
        raise PackageError("更新包內容與清單不符：" + "；".join(msg))
    if any(is_local(p) for p in files):
        raise PackageError("更新包不能包含本機設定檔（.env、憑證等）")
    if "backend/app/version.py" not in files:
        raise PackageError("更新包缺少 backend/app/version.py")
    min_from = manifest.get("min_from") or ""
    if current:
        ct = parse_version(current)
        if vt <= ct:
            raise PackageError(f"更新包版本 {version} 沒有比目前的 {current} 新（不支援降版，需要時請用備份還原）")
        if min_from and ct < parse_version(min_from):
            raise PackageError(f"目前版本 {current} 太舊，這個更新包需要先更新到 {min_from} 以上")
    return {"version": version, "commit": str(manifest.get("commit", ""))[:64], "created_at": manifest.get("created_at", ""),
            "min_from": min_from, "notes": str(manifest.get("notes", ""))[:20000], "files": len(files), "has_images": bool(images),
            "top": top}


def extract(pkg: str, dest: str, current: str | None = None) -> str:
    info = verify(pkg, current)
    os.makedirs(dest, exist_ok=True)
    root = os.path.realpath(dest)
    with tarfile.open(pkg, "r:gz") as tf:
        for m in tf:
            name = _check_name(m.name)
            if not name:
                continue
            target = os.path.realpath(os.path.join(root, name))
            if not target.startswith(root + os.sep):
                raise PackageError(f"更新包含有不安全的路徑：{name}")
            if m.isdir():
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with tf.extractfile(m) as src, open(target, "wb") as out:
                while True:
                    b = src.read(CHUNK)
                    if not b:
                        break
                    out.write(b)
            os.chmod(target, 0o755 if m.mode & 0o111 else 0o644)
    return os.path.join(root, info["top"])


def make(src: str, out: str, version: str, commit: str, min_from: str = "", notes: str = "", images: str | None = None) -> dict:
    """把 src 資料夾（git archive 解出的 repo）打包成更新包。"""
    parse_version(version)
    if min_from:
        parse_version(min_from)
    top = f"pdm-{version}"
    files: dict[str, str] = {}
    paths: list[str] = []
    for d, dirs, names in os.walk(src):
        dirs.sort()
        for fn in sorted(names):
            full = os.path.join(d, fn)
            rel = os.path.relpath(full, src).replace(os.sep, "/")
            if os.path.islink(full) or is_local(rel) or rel == "manifest.json":
                continue
            files[rel] = sha256_file(full)
            paths.append(rel)
    if "backend/app/version.py" not in files:
        raise PackageError("來源資料夾缺少 backend/app/version.py")
    manifest = {"format": FORMAT, "product": PRODUCT, "version": version, "commit": commit,
                "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "min_from": min_from, "notes": notes,
                "files": files, "images": "images.tar" if images else None,
                "images_sha256": sha256_file(images) if images else None}
    data = json.dumps(manifest, ensure_ascii=False, indent=1).encode("utf-8")

    def add(tf, name, full=None, blob=None):
        ti = tarfile.TarInfo(f"{top}/{name}")
        ti.mtime = int(time.time())
        if blob is not None:
            ti.size, ti.mode = len(blob), 0o644
            tf.addfile(ti, io.BytesIO(blob))
        else:
            st = os.stat(full)
            ti.size, ti.mode = st.st_size, (0o755 if st.st_mode & 0o111 else 0o644)
            with open(full, "rb") as f:
                tf.addfile(ti, f)

    with tarfile.open(out, "w:gz") as tf:
        add(tf, "manifest.json", blob=data)
        for rel in paths:
            add(tf, rel, full=os.path.join(src, rel))
        if images:
            add(tf, "images.tar", full=images)
    digest = sha256_file(out)
    with open(out + ".sha256", "w", encoding="utf-8") as f:
        f.write(f"{digest}  {os.path.basename(out)}\n")
    return {"version": version, "files": len(files), "sha256": digest, "out": out}


def repo_version(repo: str) -> str:
    try:
        with open(os.path.join(repo, "backend", "app", "version.py"), encoding="utf-8") as f:
            m = re.search(r'^VERSION\s*=\s*"([^"]+)"', f.read(), re.M)
    except OSError as e:
        raise PackageError(f"讀不到 backend/app/version.py：{e}") from e
    if not m:
        raise PackageError("讀不到 backend/app/version.py 的 VERSION")
    parse_version(m.group(1))
    return m.group(1)


def step(status_path: str, name: str, state: str, message: str = "") -> None:
    """更新狀態檔：steps 依名稱更新；state=running 時 status 也設為 running。原子寫入。"""
    try:
        with open(status_path, encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = {}
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    steps = st.setdefault("steps", [])
    cur = next((s for s in steps if s.get("name") == name), None)
    if cur is None:
        cur = {"name": name, "started_at": now}
        steps.append(cur)
    cur.update({"state": state, "message": message[:500], "updated_at": now})
    if state in ("ok", "failed", "skipped"):
        cur["finished_at"] = now
    if name == "_final":
        steps.remove(cur)
        st["status"], st["finished_at"], st["error"] = state, now, message[:2000]
    elif state == "running":
        st["status"] = "running"
        st.setdefault("started_at", now)
    st["heartbeat"] = now
    d = os.path.dirname(os.path.abspath(status_path))
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".status-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, status_path)


def _arg(args: list[str], flag: str, default=None):
    if flag in args:
        i = args.index(flag)
        val = args[i + 1]
        del args[i:i + 2]
        return val
    return default


def main(argv: list[str]) -> int:
    args = list(argv)
    if not args:
        print(__doc__, file=sys.stderr)
        return 2
    cmd = args.pop(0)
    try:
        if cmd == "verify":
            current = _arg(args, "--current")
            print(json.dumps(verify(args[0], current), ensure_ascii=False))
        elif cmd == "extract":
            current = _arg(args, "--current")
            print(extract(args[0], args[1], current))
        elif cmd == "make":
            version, commit = _arg(args, "--version"), _arg(args, "--commit", "")
            min_from, notes_file, images = _arg(args, "--min-from", ""), _arg(args, "--notes-file"), _arg(args, "--images")
            notes = open(notes_file, encoding="utf-8").read() if notes_file else ""
            print(json.dumps(make(args[0], args[1], version, commit, min_from, notes, images), ensure_ascii=False))
        elif cmd == "version":
            print(repo_version(args[0]))
        elif cmd == "step":
            step(args[0], args[1], args[2], args[3] if len(args) > 3 else "")
        else:
            print(f"不認得的指令：{cmd}", file=sys.stderr)
            return 2
    except PackageError as e:
        print(str(e), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

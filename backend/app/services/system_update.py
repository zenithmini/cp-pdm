"""P89 線上系統更新（後端部分）。

後端不碰 docker：只負責接收、驗證更新包，並把「要更新」的要求寫進與 updater 容器共用的資料夾（PDM_UPDATE_DIR）。
真正的備份、建置、切換、健康檢查與失敗還原由主機端 deploy/update.sh 執行（updater 容器的 agent.sh 呼叫）。

共用資料夾：
- packages/：上傳或從 GitHub 下載的更新包
- request.json：{id, package（相對路徑）, to_version, requested_by, requested_at, start_after}
- status.json：update.sh 回寫的狀態 {id, status, steps[], started_at, finished_at, error, heartbeat}
- log.txt：這次更新的記錄
- agent.json：updater 每 5 秒寫入的心跳 {heartbeat, version}
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone

import httpx
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.models import SystemSetting, SystemUpdate, User, utcnow
from app.services import audit
from app.services.update_package import PackageError, parse_version, verify
from app.version import VERSION

ACTIVE = ("queued", "running")
FINAL = ("succeeded", "failed", "rolled_back", "cancelled")
STATUS = {"validated": "已驗證，待更新", "queued": "排隊中", "running": "更新中", "succeeded": "更新成功", "failed": "更新失敗",
          "rolled_back": "失敗已還原", "cancelled": "已取消"}
NOTICE_KEY = "maintenance_notice"
CONFIRM_TEXT = "更新"
LOG_MAX = 200_000
AGENT_TIMEOUT = timedelta(seconds=60)
KEEP_PACKAGES = 3
AGENT_HINT = "更新執行器（updater 容器）沒有回應：請在主機 deploy 資料夾執行 docker compose up -d updater，並確認 .env 已設定 PDM_REPO_DIR"

# 測試時換成 httpx.MockTransport
http_transport: httpx.BaseTransport | None = None


def fail(status: int, message: str):
    raise HTTPException(status, message)


def _root() -> str:
    d = os.path.abspath(get_settings().update_dir)
    os.makedirs(os.path.join(d, "packages"), exist_ok=True)
    return d


def _read_json(name: str) -> dict | None:
    try:
        with open(os.path.join(_root(), name), encoding="utf-8") as f:
            v = json.load(f)
        return v if isinstance(v, dict) else None
    except (OSError, ValueError):
        return None


def _write_json(name: str, data: dict) -> None:
    root = _root()
    fd, tmp = tempfile.mkstemp(dir=root, prefix=".tmp-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, os.path.join(root, name))


def _parse_time(v) -> datetime | None:
    if not v:
        return None
    try:
        t = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _iso(t: datetime | None) -> str | None:
    return t.isoformat() if t else None


# ---------------------------------------------------------------- 執行器狀態


def agent(now: datetime | None = None) -> dict:
    now = now or utcnow()
    a = _read_json("agent.json") or {}
    hb = _parse_time(a.get("heartbeat"))
    err = str(a.get("error") or "")
    online = bool(hb and now - hb <= AGENT_TIMEOUT) and not err
    return {"online": online, "heartbeat": _iso(hb), "version": a.get("version", ""), "error": err,
            "hint": "" if online else (f"更新執行器設定有問題：{err}" if err else AGENT_HINT)}


def out(u: SystemUpdate, log: bool = False) -> dict:
    d = {"id": u.id, "source": u.source, "from_version": u.from_version, "to_version": u.to_version, "commit": u.commit,
         "package_name": u.package_name, "sha256": u.sha256, "size": u.size, "has_images": u.has_images, "notes": u.notes,
         "status": u.status, "status_label": STATUS.get(u.status, u.status), "steps": u.steps or [], "error": u.error,
         "notice_minutes": u.notice_minutes, "requested_by": u.requested_by.display_name if u.requested_by else "",
         "created_at": _iso(u.created_at), "queued_at": _iso(u.queued_at), "started_at": _iso(u.started_at),
         "finished_at": _iso(u.finished_at)}
    if log:
        d["log"] = u.log
    return d


def sync(db: Session) -> None:
    """把 status.json／log.txt 同步回進行中的更新紀錄。"""
    st = _read_json("status.json")
    if not st or not st.get("id"):
        return
    u = db.get(SystemUpdate, int(st["id"]))
    if u is None or u.status not in ACTIVE:
        return
    status = st.get("status") or u.status
    if status not in (*ACTIVE, "succeeded", "failed", "rolled_back"):
        status = u.status
    u.status = status
    u.steps = st.get("steps") or []
    u.started_at = _parse_time(st.get("started_at")) or u.started_at
    if status in FINAL:
        u.finished_at = _parse_time(st.get("finished_at")) or utcnow()
        u.error = str(st.get("error") or "")[:4000]
        _clear_notice(db)
        audit.log(db, None, "system_update_finished", "system_update", u.id, status=status, to_version=u.to_version)
    try:
        with open(os.path.join(_root(), "log.txt"), "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - LOG_MAX))
            u.log = f.read().decode("utf-8", "replace")
    except OSError:
        pass
    db.commit()


def overview(db: Session) -> dict:
    sync(db)
    rows = list(db.scalars(select(SystemUpdate).options(selectinload(SystemUpdate.requested_by))
                           .order_by(SystemUpdate.id.desc()).limit(30)))
    current = next((u for u in rows if u.status in ACTIVE), None)
    last = next((u for u in rows if u.status in ("succeeded", "failed", "rolled_back")), None)
    return {"version": VERSION, "agent": agent(), "current": out(current, log=True) if current else None,
            "last": out(last) if last else None, "history": [out(u) for u in rows], "confirm_text": CONFIRM_TEXT,
            "github_repo": get_settings().update_github_repo, "max_mb": get_settings().update_max_mb}


def get(db: Session, uid: int) -> SystemUpdate:
    u = db.get(SystemUpdate, uid)
    if u is None:
        fail(404, "找不到更新紀錄")
    return u


# ---------------------------------------------------------------- 接收更新包


def _register(db: Session, user: User, path: str, name: str, source: str, sha: str, size: int) -> SystemUpdate:
    try:
        info = verify(path, VERSION)
    except PackageError as e:
        os.remove(path)
        fail(422, str(e))
    u = SystemUpdate(source=source, from_version=VERSION, to_version=info["version"], commit=info["commit"], package_name=name,
                     sha256=sha, size=size, has_images=info["has_images"], notes=info["notes"], status="validated",
                     requested_by_id=user.id, steps=[])
    db.add(u)
    db.flush()
    target = os.path.join(_root(), "packages", f"{u.id}-{os.path.basename(name)}")
    os.replace(path, target)
    audit.log(db, user, "system_update_validated", "system_update", u.id, source=source, to_version=u.to_version, sha256=sha,
              package=name)
    db.commit()
    _prune()
    return u


def _package_path(u: SystemUpdate) -> str:
    return os.path.join(_root(), "packages", f"{u.id}-{os.path.basename(u.package_name)}")


def _prune() -> None:
    """只保留最新幾個更新包；進行中的不刪。"""
    pk = os.path.join(_root(), "packages")
    req = _read_json("request.json") or {}
    keep = {os.path.basename(req.get("package", ""))}
    files = sorted((f for f in os.listdir(pk) if not f.startswith(".")), key=lambda f: os.path.getmtime(os.path.join(pk, f)), reverse=True)
    for f in files[KEEP_PACKAGES:]:
        if f not in keep:
            try:
                os.remove(os.path.join(pk, f))
            except OSError:
                pass


def _safe_name(name: str) -> str:
    base = os.path.basename(name or "").strip() or "update.tar.gz"
    if not base.endswith((".tar.gz", ".tgz")):
        fail(422, "更新包要是 .tar.gz 檔")
    return "".join(c if c.isalnum() or c in "._-" else "_" for c in base)[:150]


async def upload(db: Session, user: User, file) -> SystemUpdate:
    name = _safe_name(file.filename)
    limit = get_settings().update_max_mb * 1024 * 1024
    fd, tmp = tempfile.mkstemp(dir=os.path.join(_root(), "packages"), prefix=".up-", suffix=".tar.gz")
    h, size = hashlib.sha256(), 0
    with os.fdopen(fd, "wb") as f:
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > limit:
                f.close()
                os.remove(tmp)
                fail(413, f"更新包超過 {get_settings().update_max_mb} MB")
            h.update(chunk)
            f.write(chunk)
    return _register(db, user, tmp, name, "package", h.hexdigest(), size)


def _client() -> httpx.Client:
    s = get_settings()
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "pdm-updater"}
    if s.update_github_token:
        headers["Authorization"] = f"Bearer {s.update_github_token}"
    return httpx.Client(base_url=s.update_github_api, headers=headers, timeout=60, follow_redirects=True, transport=http_transport)


def _release_version(tag: str) -> str | None:
    v = (tag or "").lstrip("vV")
    try:
        parse_version(v)
    except PackageError:
        return None
    return v


def _asset(rel: dict, suffix: str) -> dict | None:
    return next((a for a in rel.get("assets") or [] if a.get("name", "").startswith("pdm-update-") and a["name"].endswith(suffix)), None)


def github_releases() -> dict:
    repo = get_settings().update_github_repo
    if not repo:
        fail(422, "尚未設定 PDM_UPDATE_GITHUB_REPO")
    try:
        with _client() as c:
            r = c.get(f"/repos/{repo}/releases", params={"per_page": 20})
    except httpx.HTTPError as e:
        fail(502, f"無法連到 GitHub：{e}。主機不能連外時，請改用「上傳更新包」")
    if r.status_code in (401, 403, 404):
        fail(502, f"GitHub 拒絕存取（{r.status_code}）：私有 repo 請在 .env 設定 PDM_UPDATE_GITHUB_TOKEN（唯讀權限）")
    if r.status_code >= 300:
        fail(502, f"GitHub 回應錯誤（{r.status_code}）")
    cur = parse_version(VERSION)
    items = []
    for rel in r.json():
        v = _release_version(rel.get("tag_name", ""))
        if not v or rel.get("draft"):
            continue
        a = _asset(rel, ".tar.gz")
        items.append({"tag": rel["tag_name"], "version": v, "name": rel.get("name") or rel["tag_name"], "notes": rel.get("body") or "",
                      "published_at": rel.get("published_at"), "prerelease": bool(rel.get("prerelease")),
                      "newer": parse_version(v) > cur, "asset": a["name"] if a else None, "size": a.get("size") if a else None,
                      "has_sha256": bool(_asset(rel, ".tar.gz.sha256"))})
    items.sort(key=lambda x: parse_version(x["version"]), reverse=True)
    return {"version": VERSION, "repo": repo, "releases": items}


def github_download(db: Session, user: User, tag: str) -> SystemUpdate:
    repo = get_settings().update_github_repo
    try:
        with _client() as c:
            r = c.get(f"/repos/{repo}/releases/tags/{tag}")
            if r.status_code >= 300:
                fail(404 if r.status_code == 404 else 502, f"找不到 GitHub 版本 {tag}（{r.status_code}）")
            rel = r.json()
            a, s = _asset(rel, ".tar.gz"), _asset(rel, ".tar.gz.sha256")
            if not a:
                fail(422, f"版本 {tag} 沒有附更新包（pdm-update-*.tar.gz）")
            if not s:
                fail(422, f"版本 {tag} 沒有附檢查碼檔（.sha256），為了安全不下載")
            octet = {"Accept": "application/octet-stream"}
            expected = c.get(s["url"], headers=octet).text.split()[0].strip().lower()
            name = _safe_name(a["name"])
            fd, tmp = tempfile.mkstemp(dir=os.path.join(_root(), "packages"), prefix=".gh-", suffix=".tar.gz")
            h, size, limit = hashlib.sha256(), 0, get_settings().update_max_mb * 1024 * 1024
            with os.fdopen(fd, "wb") as f, c.stream("GET", a["url"], headers=octet) as resp:
                if resp.status_code >= 300:
                    fail(502, f"下載更新包失敗（{resp.status_code}）")
                for chunk in resp.iter_bytes(1024 * 1024):
                    size += len(chunk)
                    if size > limit:
                        fail(413, f"更新包超過 {get_settings().update_max_mb} MB")
                    h.update(chunk)
                    f.write(chunk)
    except httpx.HTTPError as e:
        fail(502, f"無法連到 GitHub：{e}")
    except HTTPException:
        for f in os.listdir(os.path.join(_root(), "packages")):
            if f.startswith(".gh-"):
                os.remove(os.path.join(_root(), "packages", f))
        raise
    sha = h.hexdigest()
    if sha != expected:
        os.remove(tmp)
        fail(422, "下載的更新包檢查碼與 GitHub 上的 .sha256 不符，已刪除")
    return _register(db, user, tmp, name, "github", sha, size)


# ---------------------------------------------------------------- 開始、取消、公告


def start(db: Session, user: User, u: SystemUpdate, confirm: str, notice_minutes: int = 0) -> SystemUpdate:
    sync(db)
    if (confirm or "").strip() != CONFIRM_TEXT:
        fail(422, f"請輸入「{CONFIRM_TEXT}」確認")
    if u.status != "validated":
        fail(409, "這個更新包已處理過，請重新上傳")
    if db.scalar(select(SystemUpdate.id).where(SystemUpdate.status.in_(ACTIVE))):
        fail(409, "已經有一個更新在進行中")
    if not 0 <= notice_minutes <= 240:
        fail(422, "公告時間要在 0～240 分鐘之間")
    try:
        verify(_package_path(u), VERSION)
    except (PackageError, OSError) as e:
        fail(422, f"更新包已無法使用：{e}")
    now = utcnow()
    start_after = now + timedelta(minutes=notice_minutes)
    u.status, u.queued_at, u.notice_minutes, u.requested_by_id = "queued", now, notice_minutes, user.id
    u.steps, u.error, u.log = [], "", ""
    _write_json("request.json", {"id": u.id, "package": f"packages/{os.path.basename(_package_path(u))}", "to_version": u.to_version,
                                 "from_version": VERSION, "sha256": u.sha256, "requested_by": user.display_name,
                                 "requested_at": _iso(now), "start_after": _iso(start_after)})
    _write_json("status.json", {"id": u.id, "status": "queued", "steps": [], "heartbeat": _iso(now)})
    db.merge(SystemSetting(key=NOTICE_KEY, value={"update_id": u.id, "at": _iso(start_after), "to_version": u.to_version,
                                                  "estimate_minutes": 15 if not u.has_images else 10}, updated_by_id=user.id))
    audit.log(db, user, "system_update_start", "system_update", u.id, to_version=u.to_version, notice_minutes=notice_minutes)
    db.commit()
    return u


def cancel(db: Session, user: User, u: SystemUpdate) -> SystemUpdate:
    sync(db)
    if u.status == "validated":
        u.status = "cancelled"
    elif u.status == "queued":
        st = _read_json("status.json") or {}
        if st.get("id") == u.id and st.get("status") == "running":
            fail(409, "更新已經開始，無法取消")
        req = _read_json("request.json") or {}
        if req.get("id") == u.id:
            os.remove(os.path.join(_root(), "request.json"))
        _write_json("status.json", {"id": u.id, "status": "cancelled", "steps": [], "heartbeat": _iso(utcnow())})
        u.status, u.finished_at = "cancelled", utcnow()
        _clear_notice(db)
    else:
        fail(409, "只能取消還沒開始的更新")
    audit.log(db, user, "system_update_cancel", "system_update", u.id, to_version=u.to_version)
    db.commit()
    return u


def _clear_notice(db: Session) -> None:
    row = db.get(SystemSetting, NOTICE_KEY)
    if row is not None:
        db.delete(row)


def notice(db: Session) -> dict | None:
    row = db.get(SystemSetting, NOTICE_KEY)
    if row is None or not row.value:
        return None
    u = db.get(SystemUpdate, row.value.get("update_id") or 0)
    if u is None or u.status not in ACTIVE:
        sync(db)
        db.refresh(u) if u is not None else None
        if u is None or u.status not in ACTIVE:
            return None
    at = _parse_time(row.value.get("at"))
    return {"update_id": u.id, "to_version": u.to_version, "at": _iso(at), "running": u.status == "running",
            "estimate_minutes": row.value.get("estimate_minutes", 15)}


def check(db: Session) -> dict:
    """系統狀態頁的「系統更新」項目。"""
    a = agent()
    last = db.scalar(select(SystemUpdate).where(SystemUpdate.status.in_(("succeeded", "failed", "rolled_back")))
                     .order_by(SystemUpdate.id.desc()).limit(1))
    msg = f"目前版本 {VERSION}"
    if last:
        msg += f"；上次更新 {last.to_version}：{STATUS.get(last.status, last.status)}"
    detail = {"agent": a, "version": VERSION}
    from app.services.system import _item

    finished = _parse_time(last.finished_at.isoformat()) if last and last.finished_at else None
    if last and last.status in ("failed", "rolled_back") and finished and utcnow() - finished < timedelta(days=7):
        return _item("update", "系統更新", "warn", msg, "到「系統更新」查看失敗記錄", detail=detail)
    if not a["online"]:
        return _item("update", "系統更新", "warn", msg + "；更新執行器未連線", a["hint"], detail=detail)
    return _item("update", "系統更新", "ok", msg + "；更新執行器正常", detail=detail)


def remove_package(u: SystemUpdate) -> None:
    try:
        os.remove(_package_path(u))
    except OSError:
        pass


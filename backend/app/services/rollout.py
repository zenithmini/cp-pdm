# ruff: noqa: E501
"""全面上線（P72）：其他機種匯入計畫、NAS 改唯讀檢查、主管線上簽核。三項都會寫回上線驗收。

- 匯入計畫：每個機種（NAS 資料夾）一列，排定負責人與預定日，連到 P67 匯入批次；匯入完成且抽查全部正確才算完成。
- NAS 唯讀：設定切換日並公告全員；掃描 NAS 掛載資料夾，切換日之後修改的檔案視為「有人還在存 NAS」。
- 主管簽核：附上線驗收快照與報告，所有簽核人核准後公告上線日；有人退回就結束這一輪。
"""

from __future__ import annotations

import io
from datetime import UTC, date, datetime, time, timedelta
from pathlib import PurePosixPath

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models import GoLiveSignature, GoLiveSignoff, ImportBatch, ImportPlan, NasScan, Role, RolloutSetting, User
from app.services import audit
from app.services.notify import notify

PLAN_STATES = {"not_started": "未開始", "importing": "匯入中", "checking": "待抽查", "problem": "有問題", "done": "完成"}
SIGNOFF_STATES = {"open": "簽核中", "approved": "已核准", "rejected": "已退回", "cancelled": "已取消"}
DUE_SOON_DAYS = 7
SCAN_LIMIT = 200_000
SAMPLE_LIMIT = 50
DEFAULT_ANNOUNCEMENT = (
    "PDM 系統自 {date} 起正式取代 NAS 存圖：新圖、改版一律在 PDM 建立與簽入，NAS 舊資料夾改為唯讀，只供查閱。"
    "找不到舊圖請到 PDM 搜尋；有問題請用右上角「意見回報」。"
)


def utcnow() -> datetime:
    return datetime.now(UTC)


def today() -> date:
    from app.services import reports

    return reports.today()


def _tz():
    from app.services import reports

    return reports.tz()


def is_admin(user: User) -> bool:
    return user.role == Role.admin


def _admin(user: User) -> None:
    if not is_admin(user):
        raise HTTPException(403, "只有管理員可以設定全面上線")


def _admins(db: Session) -> list[User]:
    return list(db.scalars(select(User).where(User.role == Role.admin, User.is_active.is_(True))).all())


def _everyone(db: Session) -> list[User]:
    return list(db.scalars(select(User).where(User.is_active.is_(True))).all())


def _user(u: User | None) -> dict | None:
    return {"id": u.id, "name": u.display_name or u.username} if u else None


def _name(u: User | None) -> str:
    return (u.display_name or u.username) if u else "（未指定）"


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.isoformat()


def _date(v, field: str = "日期") -> date | None:
    if v in (None, ""):
        return None
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        raise HTTPException(422, f"{field}格式不正確") from None


def _user_ref(db: Session, uid, what: str = "負責人") -> int | None:
    if uid in (None, "", 0):
        return None
    u = db.get(User, int(uid))
    if not u or not u.is_active:
        raise HTTPException(422, f"{what}必須是啟用中的帳號")
    return u.id


def _setting(db: Session, key: str) -> RolloutSetting:
    s = db.scalar(select(RolloutSetting).where(RolloutSetting.key == key))
    if s is None:
        s = RolloutSetting(key=key, value={})
        db.add(s)
        db.flush()
    return s


# ================================================================ 匯入計畫


def plan_state(p: ImportPlan) -> str:
    b = p.batch
    if b is None:
        return "not_started"
    if b.status != "done":
        return "problem" if b.status == "failed" else "importing"
    from app.services import importer

    c = importer.counts(b)
    if c["error"] or c["wrong"]:
        return "problem"
    if not c["sampled"] or c["checked"] < c["sampled"]:
        return "checking"
    return "done"


def _overdue(p: ImportPlan, state: str, on: date) -> bool:
    return state != "done" and p.due_on is not None and p.due_on < on


def _due_soon(p: ImportPlan, state: str, on: date) -> bool:
    return state != "done" and p.due_on is not None and p.due_on <= on + timedelta(days=DUE_SOON_DAYS)


def plan_out(p: ImportPlan, on: date | None = None) -> dict:
    from app.services import importer

    on = on or today()
    state = plan_state(p)
    b = p.batch
    return {
        "id": p.id, "name": p.name, "source_path": p.source_path, "est_files": p.est_files, "note": p.note,
        "owner": _user(p.owner), "due_on": p.due_on.isoformat() if p.due_on else None, "sort": p.sort, "active": p.active,
        "state": state, "overdue": _overdue(p, state, on), "due_soon": _due_soon(p, state, on),
        "batch": {"id": b.id, "name": b.name, "status": b.status, "counts": importer.counts(b)} if b else None,
    }


def _plans(db: Session, active_only: bool = False) -> list[ImportPlan]:
    q = select(ImportPlan).options(selectinload(ImportPlan.owner), selectinload(ImportPlan.batch).selectinload(ImportBatch.rows)).order_by(ImportPlan.sort, ImportPlan.id)
    if active_only:
        q = q.where(ImportPlan.active.is_(True))
    return list(db.scalars(q).all())


def plans(db: Session, user: User) -> dict:
    _admin(user)
    on = today()
    rows = [plan_out(p, on) for p in _plans(db)]
    act = [r for r in rows if r["active"]]
    return {
        "items": rows,
        "summary": {"total": len(act), "done": sum(1 for r in act if r["state"] == "done"), "overdue": sum(1 for r in act if r["overdue"]),
                    "files": sum((r["batch"]["counts"]["done"] if r["batch"] else 0) for r in act), "est_files": sum(r["est_files"] for r in act)},
        "states": PLAN_STATES,
    }


def get_plan(db: Session, pid: int) -> ImportPlan:
    p = db.get(ImportPlan, pid)
    if not p:
        raise HTTPException(404, "找不到匯入計畫")
    return p


def suggest(db: Session, user: User) -> dict:
    """掃描 NAS 第一層資料夾，扣掉已有計畫或已有批次的路徑，建議成計畫列（不寫入）。"""
    _admin(user)
    from app.services import importer

    top = importer.browse("")
    if not top["available"]:
        raise HTTPException(409, "主機還沒有掛載 NAS 匯入資料夾（PDM_IMPORT_ROOT），請手動新增計畫或請 IT 設定")
    used = {p.source_path.strip("/") for p in db.scalars(select(ImportPlan)).all()}
    used |= {b.source_path.strip("/") for b in db.scalars(select(ImportBatch).where(ImportBatch.source == "mount")).all()}
    out = []
    for d in top["dirs"]:
        if d in used:
            continue
        sub = importer.browse(d)
        out.append({"name": d, "source_path": d, "files": sub["files"], "size": sub["size"], "truncated": sub["truncated"]})
    return {"items": out, "skipped": sorted(x for x in used if x and "/" not in x)}


def _plan_fields(db: Session, data: dict, partial: bool = False) -> dict:
    out: dict = {}
    if "name" in data or not partial:
        name = (data.get("name") or "").strip()
        if not name:
            raise HTTPException(422, "請填機種或資料夾名稱")
        out["name"] = name[:200]
    if "source_path" in data:
        path = (data.get("source_path") or "").strip().strip("/")
        if ".." in PurePosixPath(path).parts:
            raise HTTPException(422, "路徑不正確")
        out["source_path"] = path[:500]
    if "est_files" in data:
        out["est_files"] = max(0, int(data.get("est_files") or 0))
    if "owner_id" in data:
        out["owner_id"] = _user_ref(db, data.get("owner_id"))
    if "due_on" in data:
        out["due_on"] = _date(data.get("due_on"), "預定日")
        out["reminded_on"] = None
    if "note" in data:
        out["note"] = (data.get("note") or "").strip()[:2000]
    if "sort" in data:
        out["sort"] = int(data.get("sort") or 0)
    if "active" in data:
        out["active"] = bool(data.get("active"))
    return out


def create_plans(db: Session, user: User, items: list[dict]) -> list[ImportPlan]:
    _admin(user)
    if not items:
        raise HTTPException(422, "沒有要建立的計畫")
    base = max([p.sort for p in db.scalars(select(ImportPlan)).all()] or [0])
    out = []
    for n, data in enumerate(items):
        f = _plan_fields(db, data)
        f.setdefault("sort", base + (n + 1) * 10)
        p = ImportPlan(**f)
        db.add(p)
        out.append(p)
    db.flush()
    audit.log(db, user, "import_plan_create", "import_plan", out[0].id, count=len(out), names=[p.name for p in out][:20])
    return out


def update_plan(db: Session, user: User, pid: int, data: dict) -> ImportPlan:
    _admin(user)
    p = get_plan(db, pid)
    for k, v in _plan_fields(db, data, partial=True).items():
        setattr(p, k, v)
    if "batch_id" in data:
        bid = data.get("batch_id")
        if bid in (None, "", 0):
            p.batch_id = None
        else:
            if not db.get(ImportBatch, int(bid)):
                raise HTTPException(422, "找不到這個匯入批次")
            p.batch_id = int(bid)
    db.flush()
    audit.log(db, user, "import_plan_update", "import_plan", p.id, fields=sorted(data))
    return p


def delete_plan(db: Session, user: User, pid: int) -> None:
    _admin(user)
    p = get_plan(db, pid)
    audit.log(db, user, "import_plan_delete", "import_plan", p.id, name=p.name)
    db.delete(p)
    db.flush()


def plan_batch(db: Session, user: User, pid: int) -> ImportBatch:
    """用計畫的 NAS 路徑建立匯入批次並連回計畫；已有批次時直接回傳。"""
    _admin(user)
    p = get_plan(db, pid)
    if p.batch is not None:
        return p.batch
    from app.services import importer

    if not p.source_path:
        raise HTTPException(422, "這個計畫沒有 NAS 路徑，請先編輯計畫，或到「舊圖匯入」用上傳建立批次後再連結")
    b = importer.create_batch(db, user, {"source": "mount", "source_path": p.source_path, "name": p.name})
    p.batch_id = b.id
    db.flush()
    return b


def record_plans_go_live(db: Session, user: User) -> dict:
    _admin(user)
    from app.services import go_live

    rows = _plans(db, active_only=True)
    if not rows:
        status, note = "fail", "還沒有建立匯入計畫"
    else:
        todo = [(p, plan_state(p)) for p in rows]
        left = [(p, s) for p, s in todo if s != "done"]
        if left:
            lines = "、".join(f"{p.name}（{PLAN_STATES[s]}）" for p, s in left[:10])
            status, note = "fail", f"{len(rows)} 個機種，{len(left)} 個未完成：{lines}" + ("…" if len(left) > 10 else "")
        else:
            from app.services import importer

            files = sum(importer.counts(p.batch)["done"] for p in rows if p.batch)
            status, note = "pass", f"{len(rows)} 個機種全部匯入完成並抽查正確，共匯入 {files} 個檔案"
    r = go_live.record_by_code(db, user, "rollout.import", status, note, source="rollout")
    return {"status": status, "note": note, "recorded": r is not None}


def plans_xlsx(db: Session, user: User) -> bytes:
    _admin(user)
    from openpyxl import Workbook
    from openpyxl.styles import Font

    on = today()
    wb = Workbook()
    ws = wb.active
    ws.title = "匯入計畫"
    ws.append(["機種", "NAS 路徑", "預估檔案數", "負責人", "預定完成日", "狀態", "逾期", "批次", "已匯入", "待匯入", "錯誤", "抽查", "抽查錯誤", "備註", "啟用"])
    for c in ws[1]:
        c.font = Font(bold=True)
    for p in _plans(db):
        o = plan_out(p, on)
        c = o["batch"]["counts"] if o["batch"] else {}
        ws.append([p.name, p.source_path, p.est_files, _name(p.owner) if p.owner else "", p.due_on, PLAN_STATES[o["state"]], "是" if o["overdue"] else "",
                   o["batch"]["name"] if o["batch"] else "", c.get("done", 0), c.get("pending", 0), c.get("error", 0),
                   f"{c.get('checked', 0)}/{c.get('sampled', 0)}" if c else "", c.get("wrong", 0), p.note, "是" if p.active else "否"])
    for col, w in zip("ABCDEFGHIJKLMNO", (18, 28, 10, 12, 12, 10, 6, 18, 8, 8, 6, 8, 8, 30, 6), strict=True):
        ws.column_dimensions[col].width = w
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ================================================================ NAS 唯讀


def cutover_info(db: Session) -> dict:
    s = db.scalar(select(RolloutSetting).where(RolloutSetting.key == "cutover"))
    return dict(s.value) if s else {}


def _cutover_date(info: dict) -> date | None:
    try:
        return date.fromisoformat(info["date"]) if info.get("date") else None
    except ValueError:
        return None


def scan_out(s: NasScan) -> dict:
    return {"id": s.id, "scanned_at": _iso(s.scanned_at), "cutover": s.cutover.isoformat() if s.cutover else None, "files": s.files,
            "new_files": s.new_files, "folders": s.folders or {}, "samples": s.samples or [], "truncated": s.truncated, "trigger": s.trigger}


def _latest_scan(db: Session) -> NasScan | None:
    return db.scalar(select(NasScan).order_by(NasScan.id.desc()).limit(1))


def nas_checks(db: Session, on: date | None = None) -> list[dict]:
    on = on or today()
    info = cutover_info(db)
    d = _cutover_date(info)
    last = _latest_scan(db)
    scanned_after = bool(last and d and last.cutover == d and last.scanned_at and _local(last.scanned_at).date() >= d)
    return [
        {"key": "announced", "label": "已公告全員", "ok": bool(info.get("announced_at")),
         "detail": f"{info.get('announced_by', '')} 於 {str(info.get('announced_at', ''))[:16].replace('T', ' ')} 公告，通知 {info.get('announced_to', 0)} 人" if info.get("announced_at") else "還沒有發送公告"},
        {"key": "cutover", "label": "切換日已到", "ok": bool(d and d <= on), "detail": f"切換日 {d.isoformat()}" if d else "還沒有設定切換日"},
        {"key": "clean", "label": "切換日之後沒有新檔寫入 NAS", "ok": bool(scanned_after and last.new_files == 0),
         "detail": ("切換日之後還沒有掃描過" if not scanned_after else
                    ("最近一次掃描沒有新檔" if last.new_files == 0 else f"最近一次掃描有 {last.new_files} 個新檔"))},
    ]


def _local(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(_tz())


def nas(db: Session, user: User) -> dict:
    _admin(user)
    from app.services import importer

    info = cutover_info(db)
    d = _cutover_date(info)
    scans = db.scalars(select(NasScan).order_by(NasScan.id.desc()).limit(10)).all()
    return {
        "cutover": {"date": d.isoformat() if d else None, "message": info.get("message") or "", "announced_at": info.get("announced_at"),
                    "announced_by": info.get("announced_by"), "announced_to": info.get("announced_to", 0)},
        "default_message": DEFAULT_ANNOUNCEMENT,
        "available": importer.import_root() is not None,
        "active_users": len(_everyone(db)),
        "checks": nas_checks(db),
        "scans": [scan_out(s) for s in scans],
    }


def set_cutover(db: Session, user: User, data: dict) -> dict:
    _admin(user)
    s = _setting(db, "cutover")
    v = dict(s.value or {})
    if "date" in data:
        d = _date(data.get("date"), "切換日")
        if (d.isoformat() if d else None) != v.get("date"):
            v.pop("announced_at", None)  # 改了日期要重新公告
        v["date"] = d.isoformat() if d else None
    if "message" in data:
        v["message"] = (data.get("message") or "").strip()[:4000]
    s.value = v
    db.flush()
    audit.log(db, user, "rollout_cutover", "rollout", None, date=v.get("date"))
    return v


def announce(db: Session, user: User) -> dict:
    _admin(user)
    s = _setting(db, "cutover")
    v = dict(s.value or {})
    d = _cutover_date(v)
    if not d:
        raise HTTPException(409, "請先設定切換日")
    msg = (v.get("message") or DEFAULT_ANNOUNCEMENT).replace("{date}", d.isoformat())
    users = _everyone(db)
    notify(db, users, f"PDM 上線公告：{d.isoformat()} 起新圖一律進 PDM，NAS 改唯讀", msg, "/help")
    v.update({"announced_at": datetime.now(_tz()).isoformat(timespec="minutes"), "announced_by": _name(user), "announced_to": len(users)})
    s.value = v
    db.flush()
    audit.log(db, user, "rollout_announce", "rollout", None, date=d.isoformat(), users=len(users))
    return {"notified": len(users)}


def scan(db: Session, trigger: str = "manual", user: User | None = None) -> NasScan:
    """走訪 NAS 掛載資料夾：切換日（台灣時間 00:00）之後修改的檔案視為新檔。"""
    if user is not None:
        _admin(user)
    from app.services import importer

    d = _cutover_date(cutover_info(db))
    if not d:
        raise HTTPException(409, "請先設定切換日")
    root = importer.import_root()
    if root is None:
        raise HTTPException(409, "主機還沒有掛載 NAS 資料夾（PDM_IMPORT_ROOT），無法檢查")
    since = datetime.combine(d, time(), tzinfo=_tz()).timestamp()
    files = new = 0
    folders: dict[str, int] = {}
    samples: list[dict] = []
    truncated = False
    for p in root.rglob("*"):
        if not p.is_file() or p.is_symlink():
            continue
        rel = PurePosixPath(p.relative_to(root).as_posix())
        if importer.should_skip(rel):
            continue
        files += 1
        st = p.stat()
        if st.st_mtime >= since:
            new += 1
            top = rel.parts[0] if len(rel.parts) > 1 else "（根目錄）"
            folders[top] = folders.get(top, 0) + 1
            if len(samples) < SAMPLE_LIMIT:
                samples.append({"path": rel.as_posix(), "mtime": datetime.fromtimestamp(st.st_mtime, _tz()).isoformat(timespec="minutes"), "size": st.st_size})
        if files >= SCAN_LIMIT:
            truncated = True
            break
    samples.sort(key=lambda x: x["mtime"], reverse=True)
    s = NasScan(cutover=d, files=files, new_files=new, folders=dict(sorted(folders.items(), key=lambda kv: -kv[1])), samples=samples, truncated=truncated, trigger=trigger)
    db.add(s)
    db.flush()
    if new:
        st = _setting(db, "nas_alert")
        on = today().isoformat()
        if (st.value or {}).get("on") != on:
            st.value = {"on": on}
            lines = "、".join(f"{k}（{v}）" for k, v in list(s.folders.items())[:8])
            notify(db, _admins(db), f"NAS 切換日之後仍有 {new} 個新檔", f"資料夾：{lines}。請提醒同仁改存 PDM，並把新檔匯入。", "/rollout?tab=nas")
    if user is not None:
        audit.log(db, user, "rollout_nas_scan", "rollout", s.id, files=files, new=new)
    return s


def nas_import(db: Session, user: User, folder: str) -> ImportBatch:
    _admin(user)
    from app.services import importer

    folder = (folder or "").strip().strip("/")
    if not folder or folder == "（根目錄）":
        raise HTTPException(422, "請選擇資料夾")
    return importer.create_batch(db, user, {"source": "mount", "source_path": folder, "name": f"NAS 新檔 {folder} {today().isoformat()}"})


def record_nas_go_live(db: Session, user: User) -> dict:
    _admin(user)
    from app.services import go_live

    checks = nas_checks(db)
    bad = [c for c in checks if not c["ok"]]
    if bad:
        status = "fail"
        note = "；".join(f"{c['label']}：{c['detail']}" for c in bad)
        last = _latest_scan(db)
        if last and last.new_files:
            note += "（" + "、".join(f"{k} {v} 個" for k, v in list((last.folders or {}).items())[:5]) + "）"
    else:
        status = "pass"
        d = _cutover_date(cutover_info(db))
        note = f"切換日 {d.isoformat()} 已公告，切換日之後掃描 NAS 沒有新檔"
    r = go_live.record_by_code(db, user, "rollout.nas_policy", status, note, source="rollout")
    return {"status": status, "note": note, "recorded": r is not None}


# ================================================================ 主管簽核


def _is_signer(so: GoLiveSignoff, user: User) -> bool:
    return any(s.user_id == user.id for s in so.signatures)


def signoff_out(so: GoLiveSignoff, user: User) -> dict:
    mine = next((s for s in so.signatures if s.user_id == user.id), None)
    return {
        "id": so.id, "title": so.title, "go_live_on": so.go_live_on.isoformat() if so.go_live_on else None, "status": so.status,
        "note": so.note, "snapshot": so.snapshot or {}, "created_by": _user(so.created_by), "created_at": _iso(so.created_at),
        "closed_at": _iso(so.closed_at), "has_report": bool(so.report_key),
        "signatures": [{"id": s.id, "user": _user(s.user), "role_label": s.role_label, "status": s.status, "comment": s.comment,
                        "signed_at": _iso(s.signed_at)} for s in so.signatures],
        "approved": sum(1 for s in so.signatures if s.status == "approved"),
        "can_sign": bool(mine and mine.status == "pending" and so.status == "open"),
    }


def _signoffs_q():
    return select(GoLiveSignoff).options(
        selectinload(GoLiveSignoff.signatures).selectinload(GoLiveSignature.user), selectinload(GoLiveSignoff.created_by)
    ).order_by(GoLiveSignoff.id.desc())


def signoffs(db: Session, user: User) -> dict:
    rows = db.scalars(_signoffs_q()).all()
    if not is_admin(user):
        rows = [so for so in rows if _is_signer(so, user)]
    out: dict = {"items": [signoff_out(so, user) for so in rows], "states": SIGNOFF_STATES}
    if is_admin(user):
        from app.services import go_live

        ov = go_live.overview(db, user)
        out["readiness"] = {"stages": ov["stages"], "failing": ov["failing"][:20]}
    return out


def get_signoff(db: Session, user: User, sid: int) -> GoLiveSignoff:
    so = db.get(GoLiveSignoff, sid)
    if not so:
        raise HTTPException(404, "找不到簽核單")
    if not (is_admin(user) or _is_signer(so, user)):
        raise HTTPException(403, "只有簽核人或管理員可以查看")
    return so


def create_signoff(db: Session, user: User, data: dict) -> GoLiveSignoff:
    _admin(user)
    from app.services import go_live

    if db.scalar(select(GoLiveSignoff).where(GoLiveSignoff.status == "open")):
        raise HTTPException(409, "已經有一張簽核中的簽核單，請等它結束或先取消")
    title = (data.get("title") or "").strip() or "PDM 系統全面上線簽核"
    go_live_on = _date(data.get("go_live_on"), "預定上線日")
    if not go_live_on:
        raise HTTPException(422, "請填預定上線日")
    signers = data.get("signers") or []
    if not signers:
        raise HTTPException(422, "請至少加入一位簽核人")
    seen: set[int] = set()
    so = GoLiveSignoff(title=title[:200], go_live_on=go_live_on, note=(data.get("note") or "").strip()[:4000], created_by_id=user.id)
    for n, s in enumerate(signers):
        uid = _user_ref(db, s.get("user_id"), "簽核人")
        if uid is None:
            raise HTTPException(422, "請選擇簽核人")
        if uid in seen:
            raise HTTPException(422, "同一位簽核人不能重複加入")
        seen.add(uid)
        so.signatures.append(GoLiveSignature(user_id=uid, role_label=(s.get("role_label") or "").strip()[:100], sort=n))
    ov = go_live.overview(db, user)
    blocking = sum(st["blocking"] + st["critical_feedback"] for st in ov["stages"])
    so.snapshot = {"taken_at": datetime.now(_tz()).isoformat(timespec="minutes"), "stages": ov["stages"], "failing": ov["failing"][:30], "blocking": blocking}
    db.add(so)
    db.flush()
    from app.storage import get_storage

    key = f"rollout/signoff/{so.id}.xlsx"
    get_storage().put_bytes(key, go_live.report_xlsx(db), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    so.report_key = key
    db.flush()
    db.refresh(so)
    notify(db, [s.user for s in so.signatures], f"請簽核：{so.title}", f"預定上線日 {go_live_on.isoformat()}。請查看上線驗收結果後核准或退回。", "/rollout?tab=signoff")
    audit.log(db, user, "rollout_signoff_create", "go_live_signoff", so.id, signers=sorted(seen), go_live_on=go_live_on.isoformat(), blocking=blocking)
    return so


def report(db: Session, user: User, sid: int) -> tuple[GoLiveSignoff, bytes]:
    so = get_signoff(db, user, sid)
    if not so.report_key:
        raise HTTPException(404, "這張簽核單沒有報告")
    from app.storage import get_storage

    return so, get_storage().read_bytes(so.report_key)


def sign(db: Session, user: User, sid: int, decision: str, comment: str = "") -> GoLiveSignoff:
    so = get_signoff(db, user, sid)
    sig = next((s for s in so.signatures if s.user_id == user.id), None)
    if sig is None:
        raise HTTPException(403, "你不是這張簽核單的簽核人")
    if so.status != "open":
        raise HTTPException(409, "這張簽核單已經結束")
    if sig.status != "pending":
        raise HTTPException(409, "你已經簽核過了")
    if decision not in ("approve", "reject"):
        raise HTTPException(422, "請選擇核准或退回")
    comment = (comment or "").strip()
    if decision == "reject" and not comment:
        raise HTTPException(422, "退回時請寫明原因")
    from app.services import go_live

    sig.status, sig.comment, sig.signed_at = ("approved" if decision == "approve" else "rejected"), comment[:2000], utcnow()
    audit.log(db, user, "rollout_sign", "go_live_signoff", so.id, decision=decision)
    who = f"{sig.role_label} {_name(user)}".strip()
    if decision == "reject":
        so.status, so.closed_at = "rejected", utcnow()
        note = f"{who} 退回：{comment}"
        go_live.record_by_code(db, user, "rollout.signoff", "fail", f"「{so.title}」{note}", source="rollout")
        notify(db, _admins(db) + ([so.created_by] if so.created_by else []), f"上線簽核被退回：{so.title}", note, "/rollout?tab=signoff")
    elif all(s.status == "approved" for s in so.signatures):
        so.status, so.closed_at = "approved", utcnow()
        names = "、".join(f"{s.role_label} {_name(s.user)}".strip() for s in so.signatures)
        d = so.go_live_on.isoformat() if so.go_live_on else ""
        go_live.record_by_code(db, user, "rollout.signoff", "pass", f"「{so.title}」全部核准（{names}），預定上線日 {d}", source="rollout")
        notify(db, _everyone(db), f"PDM 系統預定 {d} 全面上線", f"{so.title} 已由 {names} 核准。{d} 起新圖、改版一律在 PDM 作業。", "/help")
    db.flush()
    return so


def cancel_signoff(db: Session, user: User, sid: int) -> GoLiveSignoff:
    _admin(user)
    so = get_signoff(db, user, sid)
    if so.status != "open":
        raise HTTPException(409, "只有簽核中的簽核單可以取消")
    so.status, so.closed_at = "cancelled", utcnow()
    notify(db, [s.user for s in so.signatures if s.status == "pending"], f"上線簽核已取消：{so.title}", "", "/rollout?tab=signoff")
    audit.log(db, user, "rollout_signoff_cancel", "go_live_signoff", so.id)
    db.flush()
    return so


# ================================================================ 首頁、每日排程


def counts_for(db: Session, user: User) -> dict:
    on = today()
    mine = db.scalars(
        select(ImportPlan).where(ImportPlan.active.is_(True), ImportPlan.owner_id == user.id, ImportPlan.due_on.is_not(None))
        .options(selectinload(ImportPlan.batch).selectinload(ImportBatch.rows))
    ).all()
    due = sum(1 for p in mine if _due_soon(p, plan_state(p), on))
    n_pending = db.scalar(
        select(func.count(GoLiveSignature.id)).join(GoLiveSignoff)
        .where(GoLiveSignature.user_id == user.id, GoLiveSignature.status == "pending", GoLiveSignoff.status == "open")
    ) or 0
    return {"import_plans_due": due, "signoff_pending": n_pending}


def daily(db: Session, on: date | None = None) -> dict:
    """每日排程：匯入計畫到期提醒、切換日之後掃描 NAS、提醒簽核人。"""
    on = on or today()
    plan_n = 0
    for p in _plans(db, active_only=True):
        st = plan_state(p)
        if p.owner is None or p.reminded_on == on or not _due_soon(p, st, on):
            continue
        late = _overdue(p, st, on)
        notify(db, [p.owner], f"舊圖匯入計畫{'已逾期' if late else '即將到期'}：{p.name}",
               f"預定 {p.due_on.isoformat()} 完成，目前{PLAN_STATES[st]}。", "/rollout?tab=plans")
        p.reminded_on = on
        plan_n += 1
    scanned = 0
    d = _cutover_date(cutover_info(db))
    from app.services import importer

    if d and d <= on and importer.import_root() is not None:
        last = _latest_scan(db)
        if not (last and last.trigger == "auto" and _local(last.scanned_at).date() == on):
            try:
                scan(db, "auto")
                scanned = 1
            except OSError:
                pass
    sign_n = 0
    for so in db.scalars(_signoffs_q().where(GoLiveSignoff.status == "open")).all():
        for s in so.signatures:
            if s.status == "pending" and s.user is not None and s.reminded_on != on and _local(so.created_at).date() < on:
                notify(db, [s.user], f"提醒：上線簽核待你核准：{so.title}", "", "/rollout?tab=signoff")
                s.reminded_on = on
                sign_n += 1
    db.flush()
    return {"import_plan_reminders": plan_n, "nas_scans": scanned, "signoff_reminders": sign_n}

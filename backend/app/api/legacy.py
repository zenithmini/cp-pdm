"""舊系統匯入（P108，管理員）：上傳備份 → 人員 → 專案 → PDF 整理 → 總檢查 → 試匯／清除／正式匯入 → 切換後檢查。"""

import json
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.common import disposition
from app.config import get_settings
from app.deps import DB, Admin
from app.models import Document, Group, LegacyImport, LegacyRow, Project, User, utcnow
from app.services import audit, permissions
from app.services.legacy import choices, pdfs, plan, purge, reader, report, run
from app.services.legacy.reader import LegacyError
from app.storage import get_storage
from app.tasks import schedule_legacy

router = APIRouter(prefix="/api/legacy", tags=["legacy"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _fail(db, e: LegacyError):
    db.rollback()
    raise HTTPException(e.status, e.detail) from e


def _get(db, iid: int) -> LegacyImport:
    try:
        return run.get(db, iid)
    except LegacyError as e:
        _fail(db, e)


def _out(db, imp: LegacyImport, detail: bool = False) -> dict:
    out = {
        "id": imp.id,
        "name": imp.name,
        "purpose": imp.purpose,
        "source": imp.source,
        "size": imp.size,
        "status": imp.status,
        "mode": imp.mode,
        "core_done": imp.core_done,
        "message": imp.message,
        "progress": imp.progress,
        "total": imp.total,
        "stalled": run.stalled(imp),
        "has_backup": bool(imp.path),
        "created_at": imp.created_at,
        "finished_at": imp.finished_at,
        "created_by": imp.created_by.display_name if imp.created_by else "",
        "backup_at": (imp.summary or {}).get("backup_at", ""),
    }
    if detail:
        sm = imp.summary or {}
        c = Counter(
            db.scalars(
                select(LegacyRow.result).where(
                    LegacyRow.import_id == imp.id, LegacyRow.kind.in_(("file", "pdf")), LegacyRow.action.in_(("import", "archive"))
                )
            )
        )
        out |= {
            "counts": sm.get("counts", []),
            "problems": sm.get("problems", {}),
            "warnings": sm.get("warnings", []),
            "ignored": sm.get("ignored", {}),
            "changes": sm.get("changes", []),
            "base_backup_at": sm.get("base_backup_at", ""),
            "files_failed": c["error"],
            "files_waiting": c[""],
            "new_accounts": len((imp.created or {}).get("users", [])),
        }
        if imp.purpose == "import" and imp.status == "ready":
            out["blockers"] = {m: run.blockers(db, imp, m) for m in run.MODES}
    return out


def _editable(imp: LegacyImport) -> None:
    if imp.status != "ready" or imp.mode:
        raise LegacyError(409, "已經匯入，要修改請先清除試匯" if imp.mode == "trial" else "現在不能修改對應")


# ---------------------------------------------------------------- 備份


@router.get("/imports")
def imports(db: DB, _: Admin):
    rows = db.scalars(select(LegacyImport).order_by(LegacyImport.id.desc())).all()
    age = run.backup_age(db)
    return {
        "items": [_out(db, x) for x in rows],
        "max_upload_mb": get_settings().max_upload_mb,
        "backup_hours": round(age, 1) if age is not None else None,
    }


@router.get("/browse")
def browse(_: Admin, path: str = ""):
    try:
        return reader.browse(path)
    except LegacyError as e:
        raise HTTPException(e.status, e.detail) from e


@router.post("/imports", status_code=201)
def create(
    db: DB,
    user: Admin,
    purpose: Annotated[Literal["import", "check"], Form()] = "import",
    path: Annotated[str, Form()] = "",
    file: Annotated[UploadFile | None, File()] = None,
):
    """上傳備份 ZIP，或選取 NAS 匯入資料夾裡的檔案（path）。"""
    try:
        if purpose == "check" and run.final(db) is None:
            raise LegacyError(409, "還沒有正式匯入，不能做切換後檢查")
        if purpose == "import" and run.final(db) is not None:
            raise LegacyError(409, "已經正式匯入；要看切換後的變動請用「切換後檢查」")
        if file is None and not path:
            raise LegacyError(422, "請選擇備份檔")
        name = PurePosixPath((file.filename if file else path or "").replace("\\", "/")).name or "backup.zip"
        if not name.lower().endswith(".zip"):
            raise LegacyError(422, "請選擇舊系統「立即備份」產生的 ZIP 檔")
        imp = LegacyImport(name=name[:255], purpose=purpose, source="upload" if file else "mount", created_by_id=user.id)
        db.add(imp)
        db.flush()
        if file:
            reader.save_upload(imp, file.file, get_settings().max_upload_mb)
        else:
            p = reader._mount_file(path)
            imp.path, imp.size = path.strip().strip("/")[:500], p.stat().st_size
        audit.log(db, user, "legacy_upload", "legacy_import", imp.id, file=imp.name, purpose=purpose)
    except LegacyError as e:
        _fail(db, e)
    db.commit()
    schedule_legacy(imp.id, read=True)
    db.expire_all()
    return _out(db, run.get(db, imp.id), detail=True)


@router.get("/imports/{iid}")
def get_one(db: DB, _: Admin, iid: int):
    return _out(db, _get(db, iid), detail=True)


@router.post("/imports/{iid}/reread")
def reread(db: DB, user: Admin, iid: int):
    """重新讀取備份（讀取中斷，或 PDM 的帳號、專案有變動時）。"""
    imp = _get(db, iid)
    if imp.mode or imp.status in ("reading", "importing") and not run.stalled(imp):
        raise HTTPException(409, "現在不能重新讀取")
    if not imp.path:
        raise HTTPException(409, "備份檔已經刪除，請重新上傳")
    run.beat(db, imp, status="reading", message="")
    schedule_legacy(imp.id, read=True)
    db.expire_all()
    return _out(db, _get(db, iid), detail=True)


@router.delete("/imports/{iid}", status_code=204)
def delete_one(db: DB, user: Admin, iid: int):
    try:
        keys = run.remove(db, user, _get(db, iid))
    except LegacyError as e:
        _fail(db, e)
    db.commit()
    for k in keys:
        get_storage().delete(k)


@router.delete("/imports/{iid}/backup")
def delete_backup(db: DB, user: Admin, iid: int):
    """刪除備份檔（含個人資料）。封存與已匯入的資料不受影響，但之後不能再補匯入 PDF。"""
    imp = _get(db, iid)
    if imp.status == "importing":
        raise HTTPException(409, "還在匯入中")
    key = run.drop_backup(db, user, imp)
    db.commit()
    if key:
        get_storage().delete(key)
    return _out(db, imp, detail=True)


# ---------------------------------------------------------------- 對應


class UserChoice(BaseModel):
    action: Literal["link", "create", "skip"]
    user_id: int | None = None
    username: str = Field("", max_length=64)
    group_id: int | None = None
    heir: str = Field("", max_length=100)


class ProjectChoice(BaseModel):
    action: Literal["create", "merge", "archive"]
    project_id: int | None = None
    code: str = Field("", max_length=100)


class PdfChoice(BaseModel):
    action: Literal["import", "revision", "existing", "skip"] | None = None
    title: str | None = Field(None, max_length=255)
    doc_type: Literal["standard", "catalog", "form", "other"] | None = None
    standard_no: str | None = Field(None, max_length=100)
    edition: str | None = Field(None, max_length=40)
    maker: str | None = Field(None, max_length=100)
    document_id: int | None = None
    obsolete: bool | None = None


class PdfBulk(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=5000)
    data: PdfChoice = PdfChoice()
    reset: bool = False


def _decided(db, imp: LegacyImport) -> plan.Ctx:
    ctx = plan.decide(plan.Ctx(db, imp))
    db.commit()
    return ctx


def _view(db, iid: int) -> plan.Ctx:
    """只看不改：還沒匯入時依目前的資料重新歸類；匯入之後顯示當時的決定。"""
    ctx = plan.Ctx(db, _get(db, iid))
    return ctx if ctx.frozen else plan.decide(ctx)


def _users(ctx: plan.Ctx) -> dict:
    tasks = Counter(r.owner_id for r in ctx.rows["task"].values() if r.action == "import" and r.status != "已完成")
    rows = []
    for lid, r in ctx.rows["user"].items():
        if not r.body:
            continue
        p = ctx.user_plan(lid)
        u = ctx.users.get(p.get("user_id") or 0)
        rows.append(
            {
                "legacy_id": lid,
                "name": r.title,
                "old_username": plan.s(r.body, "username"),
                "job_title": plan.s(r.body, "job_title"),
                "old_role": plan.s(r.body, "role"),
                "old_admin": r.body.get("admin") is True,
                "active": r.status == "使用中",
                "open_tasks": tasks[lid],
                "items": ctx.open_items[lid],
                "problem": r.problem,
                "notes": r.notes,
                **{k: p.get(k) for k in ("action", "user_id", "username", "group_id", "heir", "suggested", "why")},
                "pdm": {
                    "id": u.id,
                    "username": u.username,
                    "display_name": u.display_name,
                    "is_active": u.is_active,
                    "jobs": u.jobs,
                    "needs_job": permissions.needs_job(u),
                }
                if u
                else None,
            }
        )
    rows.sort(key=lambda x: (not x["problem"], not x["active"], x["name"]))
    return {
        "items": rows,
        "users": [
            {"id": u.id, "username": u.username, "display_name": u.display_name, "is_active": u.is_active}
            for u in sorted(ctx.users.values(), key=lambda u: u.username)
        ],
        "jobs": [{"id": g.id, "name": g.name} for g in sorted(ctx.groups.values(), key=lambda g: g.name) if g.permissions and not g.ldap_group],
    }


@router.get("/imports/{iid}/users")
def users(db: DB, _: Admin, iid: int):
    return _users(_view(db, iid))


def _choose(db, user: User, iid: int, kind: str, lid: str, data: dict | None) -> plan.Ctx:
    imp = _get(db, iid)
    try:
        _editable(imp)
        if db.scalar(select(LegacyRow.id).where(LegacyRow.import_id == iid, LegacyRow.kind == kind, LegacyRow.legacy_id == lid)) is None:
            raise LegacyError(404, "備份裡沒有這筆資料")
        run.choose(db, user, kind, lid, data)
    except LegacyError as e:
        _fail(db, e)
    return _decided(db, imp)


@router.put("/imports/{iid}/users/{lid}")
def set_user(db: DB, user: Admin, iid: int, lid: str, body: UserChoice):
    data = {**body.model_dump(), "username": body.username.strip()}
    return _users(_choose(db, user, iid, "user", lid, data))


@router.delete("/imports/{iid}/users/{lid}")
def reset_user(db: DB, user: Admin, iid: int, lid: str):
    return _users(_choose(db, user, iid, "user", lid, None))


class JobIn(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=1000)
    group_id: int


@router.post("/imports/{iid}/users/job")
def set_jobs(db: DB, user: Admin, iid: int, body: JobIn):
    """一次把多人設成同一個職務。"""
    imp = _get(db, iid)
    g = db.get(Group, body.group_id)
    try:
        _editable(imp)
        if g is None or not g.permissions or g.ldap_group:
            raise LegacyError(422, "請選擇有設定權限的職務")
        ctx = plan.Ctx(db, imp)
        for lid in body.ids:
            if lid in ctx.rows["user"] and (p := ctx.user_plan(lid))["action"] != "skip":
                run.choose(db, user, "user", lid, {**{k: p.get(k) for k in ("action", "user_id", "username", "heir")}, "group_id": g.id})
    except LegacyError as e:
        _fail(db, e)
    return _users(_decided(db, imp))


def _projects(ctx: plan.Ctx) -> dict:
    n = {k: Counter(r.parent_id for r in ctx.rows[k].values() if r.action == "import") for k in ("task", "form")}
    done = Counter(r.parent_id for r in ctx.rows["task"].values() if r.action == "import" and r.status == "已完成")
    prog = {p["legacy_id"]: p for p in plan.progress(ctx)}
    rows = []
    for lid, r in ctx.rows["project"].items():
        if not r.body:
            continue
        p = ctx.project_plan(lid)
        x = ctx.projects.get(p.get("project_id") or 0)
        rows.append(
            {
                "legacy_id": lid,
                "old_code": plan.s(r.body, "code"),
                "name": plan.s(r.body, "name"),
                "status": r.status,
                "stage": plan.s(r.body, "stage"),
                "end": r.day,
                "owner": ctx.name(r.owner_id),
                "tasks": n["task"][lid],
                "done": done[lid],
                "forms": n["form"][lid],
                "problem": r.problem,
                "notes": r.notes,
                "reason": r.reason,
                "action": p["action"],
                "code": p.get("code", ""),
                "project_id": p.get("project_id"),
                "suggested": p["suggested"],
                "closed": bool(p.get("closed")),
                "old_progress": prog.get(lid, {}).get("old"),
                "new_progress": prog.get(lid, {}).get("new"),
                "pdm": {"id": x.id, "code": x.code, "name": x.name, "status": x.status} if x else None,
            }
        )
    rows.sort(key=lambda x: (x["closed"], not x["problem"], x["old_code"]))
    return {
        "items": rows,
        "projects": [
            {"id": p.id, "code": p.code, "name": p.name, "status": p.status}
            for p in sorted(ctx.projects.values(), key=lambda p: p.code)
            if p.status != "closed"
        ],
    }


@router.get("/imports/{iid}/projects")
def projects(db: DB, _: Admin, iid: int):
    return _projects(_view(db, iid))


@router.put("/imports/{iid}/projects/{lid}")
def set_project(db: DB, user: Admin, iid: int, lid: str, body: ProjectChoice):
    if body.project_id is not None and db.get(Project, body.project_id) is None:
        raise HTTPException(422, "找不到要併入的專案")
    return _projects(_choose(db, user, iid, "project", lid, {**body.model_dump(), "code": body.code.strip()}))


@router.delete("/imports/{iid}/projects/{lid}")
def reset_project(db: DB, user: Admin, iid: int, lid: str):
    return _projects(_choose(db, user, iid, "project", lid, None))


# ---------------------------------------------------------------- PDF 整理


def _pdfs(db, ctx: plan.Ctx) -> dict:
    m = pdfs.Matcher(ctx)
    rows, picked = [], set()
    for lid, r in ctx.rows["pdf"].items():
        p = m.plan_of(r)
        if r.result == "done":  # 已匯入的會和自己比對到，不再標示
            p = {**p, "flags": [f for f in p["flags"] if f not in ("same_file", "same_standard")], "match": None}
        if p.get("document_id"):
            picked.add(p["document_id"])
        rows.append(
            {
                "legacy_id": lid,
                "filename": plan.s(r.body, "filename"),
                "old_title": plan.s(r.body, "title"),
                "category": plan.s(r.body, "category"),
                "pages": r.body.get("pages"),
                "size": r.body.get("bytes") or 0,
                "status": r.status,
                "problem": r.problem,
                "result": r.result,
                "error": r.error,
                "target_id": r.target_id if r.target_type == "document" else None,
                **{k: p.get(k) for k in (*pdfs.FIELDS, "confirmed", "flags", "match")},
            }
        )
    docs = {d.id: d for d in db.scalars(select(Document).where(Document.id.in_(picked)))} if picked else {}
    for x in rows:
        d = docs.get(x["document_id"] or 0)
        x["document"] = {"id": d.id, "number": d.doc_number or "", "title": d.title} if d else None
    return {"items": rows, "types": pdfs.TYPES, "actions": pdfs.ACTIONS, "flags": pdfs.FLAGS}


@router.get("/imports/{iid}/pdfs")
def pdf_list(db: DB, _: Admin, iid: int):
    return _pdfs(db, plan.Ctx(db, _get(db, iid)))


@router.put("/imports/{iid}/pdfs")
def set_pdfs(db: DB, user: Admin, iid: int, body: PdfBulk):
    """確認一份或多份 PDF；沒給的欄位沿用目前的建議。匯入後還沒處理的 PDF 也能確認，再按「補匯入」。"""
    imp = _get(db, iid)
    if imp.status not in ("ready", "done"):
        raise HTTPException(409, "處理中，請稍後再改")
    ctx = plan.Ctx(db, imp)
    m = pdfs.Matcher(ctx)
    change = body.data.model_dump(exclude_unset=True)
    for lid in body.ids:
        r = ctx.rows["pdf"].get(lid)
        if r is None or r.result == "done" or r.body.get("missing"):
            continue
        if body.reset:
            run.choose(db, user, "pdf", lid, None)
            continue
        p = {**m.plan_of(r), **change}
        data = {k: p.get(k) for k in pdfs.FIELDS}
        if data["action"] in ("import", "skip"):
            data["document_id"] = None
        run.choose(db, user, "pdf", lid, data)
    ctx = plan.Ctx(db, imp)
    if imp.mode:
        pdfs.decide(ctx)
        imp.summary = {**(imp.summary or {}), "counts": plan.reconcile(ctx)}
    else:
        plan.decide(ctx)
    db.commit()
    return _pdfs(db, ctx)


@router.get("/imports/{iid}/pdfs/{lid}/preview")
def pdf_preview(db: DB, _: Admin, iid: int, lid: str):
    """第一頁的圖片，第一次看時產生。"""
    imp = _get(db, iid)
    r = db.scalar(select(LegacyRow).where(LegacyRow.import_id == iid, LegacyRow.kind == "pdf", LegacyRow.legacy_id == lid))
    if r is None:
        raise HTTPException(404, "找不到這份 PDF")
    key, st = f"legacy/{imp.id}/preview/{r.id}.jpg", get_storage()
    if not st.exists(key):
        try:
            with reader.open_file(imp, reader.Backup.pdf_name(lid)) as path:
                data = pdfs.render_first_page(str(path))
        except LegacyError as e:
            raise HTTPException(e.status, e.detail) from e
        except Exception as e:  # noqa: BLE001 — PDF 壞掉時沒有預覽
            raise HTTPException(422, "這份 PDF 無法產生預覽") from e
        st.put_bytes(key, data, "image/jpeg")
    return Response(st.read_bytes(key), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@router.get("/imports/{iid}/pdfs/{lid}/file")
def pdf_file(db: DB, _: Admin, iid: int, lid: str):
    imp = _get(db, iid)
    r = db.scalar(select(LegacyRow).where(LegacyRow.import_id == iid, LegacyRow.kind == "pdf", LegacyRow.legacy_id == lid))
    if r is None:
        raise HTTPException(404, "找不到這份 PDF")

    def stream(name: str):
        with reader.open_file(imp, name) as path, open(path, "rb") as f:
            while chunk := f.read(1 << 20):
                yield chunk

    it = stream(reader.Backup.pdf_name(lid))
    try:
        first = next(it, b"")
    except LegacyError as e:
        raise HTTPException(e.status, e.detail) from e

    def body():
        yield first
        yield from it

    return StreamingResponse(
        body(),
        media_type="application/pdf",
        headers={
            "Content-Disposition": disposition(Path(plan.s(r.body, "filename") or "document.pdf").name, True),
            "X-Content-Type-Options": "nosniff",
        },
    )


# ---------------------------------------------------------------- 總檢查


@router.get("/imports/{iid}/rows")
def rows(db: DB, _: Admin, iid: int, kind: str = "", action: str = "", q: str = "", failed: bool = False, page: int = 1):
    """逐筆查看會怎麼處理。"""
    _get(db, iid)
    stmt = select(LegacyRow).where(LegacyRow.import_id == iid)
    if kind:
        stmt = stmt.where(LegacyRow.kind == kind)
    if action:
        stmt = stmt.where(LegacyRow.action == ("" if action == "pending" else action))
    if failed:
        stmt = stmt.where(LegacyRow.result == "error")
    for word in q.lower().split()[:5]:
        stmt = stmt.where(LegacyRow.search_text.contains(word, autoescape=True))
    ids = db.scalars(stmt.with_only_columns(LegacyRow.id).order_by(LegacyRow.id)).all()
    size, page = 50, max(1, page)
    names = dict(db.execute(select(LegacyRow.legacy_id, LegacyRow.title).where(LegacyRow.import_id == iid, LegacyRow.kind == "user")).all())
    items = db.scalars(select(LegacyRow).where(LegacyRow.id.in_(ids[(page - 1) * size : page * size])).order_by(LegacyRow.id)).all()
    return {
        "total": len(ids),
        "page": page,
        "size": size,
        "items": [
            {
                "id": r.id,
                "kind": r.kind,
                "label": plan.KIND_LABEL[r.kind],
                "title": r.title,
                "status": r.status,
                "day": r.day,
                "owner": names.get(r.owner_id, ""),
                "action": r.action,
                "reason": r.reason,
                "notes": r.notes,
                "error": r.error,
            }
            for r in items
        ],
    }


@router.get("/imports/{iid}/progress")
def progress(db: DB, _: Admin, iid: int):
    return plan.progress(plan.Ctx(db, _get(db, iid)))


@router.get("/imports/{iid}/reconcile.xlsx")
def reconcile(db: DB, _: Admin, iid: int):
    imp = _get(db, iid)
    data = report.changes_xlsx(imp) if imp.purpose == "check" else report.reconcile_xlsx(db, imp)
    name = "切換後檢查" if imp.purpose == "check" else "舊系統匯入對帳"
    return Response(data, media_type=XLSX, headers={"Content-Disposition": disposition(f"{name}-{Path(imp.name).stem}.xlsx")})


@router.get("/choices.json")
def export_choices(db: DB, user: Admin):
    """匯出確認過的對應與 PDF 整理結果，帶到另一台主機使用。"""
    audit.log(db, user, "legacy_choices_export", "legacy_import", None)
    data = json.dumps(choices.dump(db), ensure_ascii=False, indent=1).encode()
    db.commit()
    return Response(data, media_type="application/json", headers={"Content-Disposition": disposition(f"舊系統整理結果-{utcnow():%Y%m%d}.json")})


@router.post("/choices")
def import_choices(db: DB, user: Admin, file: Annotated[UploadFile, File()]):
    if run.current(db) is not None:
        raise HTTPException(409, "已經匯入，請先清除試匯再套用整理結果")
    raw = file.file.read(20 * 1024 * 1024 + 1)
    if len(raw) > 20 * 1024 * 1024:
        raise HTTPException(413, "檔案太大")
    try:
        out = choices.load(db, user, json.loads(raw))
    except (ValueError, UnicodeDecodeError) as e:
        raise HTTPException(422, "檔案內容不正確") from e
    except LegacyError as e:
        _fail(db, e)
    db.flush()
    for imp in db.scalars(select(LegacyImport).where(LegacyImport.purpose == "import", LegacyImport.status == "ready")):
        plan.decide(plan.Ctx(db, imp))
    db.commit()
    return out


# ---------------------------------------------------------------- 匯入與清除


class StartIn(BaseModel):
    mode: Literal["trial", "final"]


class PurgeIn(BaseModel):
    confirm_extra: bool = False


@router.post("/imports/{iid}/start")
def start(db: DB, user: Admin, iid: int, body: StartIn):
    try:
        run.start(db, user, _get(db, iid), body.mode)
    except LegacyError as e:
        _fail(db, e)
    db.commit()
    schedule_legacy(iid)
    db.expire_all()
    return _out(db, _get(db, iid), detail=True)


@router.post("/imports/{iid}/resume")
def resume(db: DB, user: Admin, iid: int):
    """繼續中斷的匯入、重試失敗的檔案，或補匯入後來才確認的 PDF。"""
    try:
        run.resume(db, user, _get(db, iid))
    except LegacyError as e:
        _fail(db, e)
    db.commit()
    schedule_legacy(iid)
    db.expire_all()
    return _out(db, _get(db, iid), detail=True)


@router.get("/imports/{iid}/purge")
def purge_preview(db: DB, _: Admin, iid: int):
    try:
        return purge.preview(db, _get(db, iid))
    except LegacyError as e:
        _fail(db, e)


@router.post("/imports/{iid}/purge")
def purge_run(db: DB, user: Admin, iid: int, body: PurgeIn):
    try:
        keys = purge.run(db, user, _get(db, iid), body.confirm_extra)
    except LegacyError as e:
        _fail(db, e)
    db.commit()
    for k in keys:
        get_storage().delete(k)
    db.expire_all()
    return _out(db, _get(db, iid), detail=True)


@router.post("/imports/{iid}/passwords")
def passwords(db: DB, user: Admin, iid: int):
    """匯入時建立的帳號產生臨時密碼（只顯示這一次），首次登入要改。"""
    imp = _get(db, iid)
    if not imp.core_done:
        raise HTTPException(409, "還沒有匯入")
    out = run.passwords(db, user, imp)
    db.commit()
    return out

"""系統狀態（管理員）與備份回報（backup 容器）。"""

from typing import Annotated

from fastapi import APIRouter, File, Header, HTTPException, Query, UploadFile
from pydantic import BaseModel

from app.deps import DB, Admin, CurrentUser
from app.services import audit, system

router = APIRouter(tags=["system"])


@router.get("/api/system/slow-requests")
def slow_requests(db: DB, _: Admin, days: int = Query(7, ge=1, le=30)):
    """P73：最近 days 天超過門檻的請求，依路由彙總，附最近 50 筆。"""
    from app.services import perf

    return perf.summary(db, days)


@router.get("/api/system/status")
def get_status(db: DB, _: Admin):
    return system.status(db)


@router.post("/api/system/test-email")
def test_email(db: DB, user: Admin):
    from app.config import get_settings
    from app.services.notify import send_email

    if not get_settings().smtp_host:
        raise HTTPException(422, "尚未設定 SMTP（PDM_SMTP_HOST）")
    if not user.email:
        raise HTTPException(422, "請先在「使用者管理」填寫自己的 Email")
    try:
        send_email(user.email, "測試信", "這是 PDM 系統狀態頁寄出的測試信，收到代表 Email 通知設定正確。", "/system", raise_errors=True)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"寄信失敗：{e}") from e
    audit.log(db, user, "test_email", "system", None, to=user.email)
    db.commit()
    return {"sent_to": user.email}


@router.post("/api/system/ldap-sync")
def ldap_sync(db: DB, user: Admin):
    """立即同步 AD 人員與群組。"""
    from app.services import ldap_auth

    if not ldap_auth.enabled():
        raise HTTPException(409, "尚未啟用 AD 登入")
    try:
        stats = ldap_auth.sync_all(db, user)
    except ldap_auth.LdapUnavailable as e:
        db.commit()
        raise HTTPException(503, f"同步失敗：{e}") from e
    db.commit()
    return stats


class LdapTestIn(BaseModel):
    username: str = ""


@router.post("/api/system/test-ldap")
def test_ldap(db: DB, _: Admin, body: LdapTestIn):
    """設定 AD 時檢查：服務帳號、找不找得到人、所屬群組與會拿到的角色。"""
    from app.services import ldap_auth

    if not ldap_auth.enabled():
        raise HTTPException(409, "尚未啟用 AD 登入（PDM_LDAP_ENABLED）")
    try:
        return ldap_auth.diagnose(body.username.strip())
    except ldap_auth.LdapUnavailable as e:
        return {"service_bind": False, "found": False, "error": str(e)}


class BackupReport(BaseModel):
    ok: bool
    error: str = ""
    db_size: int = 0
    files: int = 0
    file_bytes: int = 0
    target: str = ""
    dump: str = ""


@router.post("/api/system/backup-report")
def backup_report(db: DB, body: BackupReport, x_backup_token: Annotated[str, Header()] = ""):
    if not system.verify_backup_token(x_backup_token):
        raise HTTPException(403, "備份回報金鑰錯誤")
    out = system.record_backup(db, body.model_dump())
    db.commit()
    return out


class ContentIndexIn(BaseModel):
    only_missing: bool = True


@router.post("/api/system/content-index")
def content_index(db: DB, user: Admin, body: ContentIndexIn):
    """建立檔案內容索引（含掃描文字辨識）：only_missing 只補未處理與失敗的文件；否則全部重做。"""
    from app.services import content

    n = content.schedule_all(db, body.only_missing)
    audit.log(db, user, "content_index", "system", None, only_missing=body.only_missing, count=n)
    db.commit()
    return {"scheduled": n}


@router.get("/api/system/content-index")
def content_index_status(db: DB, _: Admin):
    from app.services import content

    return {"counts": content.status_counts(db), "tesseract": content.tesseract_info()}


# ---------------------------------------------------------------- P89 線上系統更新


class UpdateStartIn(BaseModel):
    confirm: str
    notice_minutes: int = 0


@router.get("/api/system/updates")
def updates(db: DB, _: Admin):
    from app.services import system_update

    return system_update.overview(db)


@router.post("/api/system/updates/upload", status_code=201)
async def update_upload(db: DB, user: Admin, file: UploadFile = File(...)):
    from app.services import system_update

    return system_update.out(await system_update.upload(db, user, file))


@router.get("/api/system/updates/github")
def update_github(db: DB, _: Admin):
    from app.services import system_update

    return system_update.github_releases()


@router.post("/api/system/updates/github/{tag}/download", status_code=201)
def update_github_download(db: DB, user: Admin, tag: str):
    from app.services import system_update

    return system_update.out(system_update.github_download(db, user, tag))


@router.get("/api/system/updates/{uid}")
def update_detail(db: DB, _: Admin, uid: int):
    from app.services import system_update

    system_update.sync(db)
    return system_update.out(system_update.get(db, uid), log=True)


@router.post("/api/system/updates/{uid}/start")
def update_start(db: DB, user: Admin, uid: int, body: UpdateStartIn):
    from app.services import system_update

    return system_update.out(system_update.start(db, user, system_update.get(db, uid), body.confirm, body.notice_minutes))


@router.post("/api/system/updates/{uid}/cancel")
def update_cancel(db: DB, user: Admin, uid: int):
    from app.services import system_update

    return system_update.out(system_update.cancel(db, user, system_update.get(db, uid)))


@router.get("/api/system/notice")
def maintenance_notice(db: DB, _: CurrentUser):
    from app.config import get_settings
    from app.services import system_update
    from app.version import VERSION

    return {"version": VERSION, "notice": system_update.notice(db), "trial": get_settings().trial}

"""系統狀態（管理員）與備份回報（backup 容器）。"""

from typing import Annotated

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from app.deps import DB, Admin
from app.services import audit, system

router = APIRouter(tags=["system"])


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

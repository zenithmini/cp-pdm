"""浮水印設定（P13）：管理員修改；所有登入者可以讀狀態文字與自己的下載權限。"""

from fastapi import APIRouter
from fastapi.responses import Response

from app.deps import DB, Admin, CurrentUser
from app.services import watermark

router = APIRouter(prefix="/api/watermark", tags=["watermark"])


def _out(cfg: dict) -> dict:
    return {"config": cfg, "fields": watermark.FIELDS, "font": watermark.font_path() or ""}


@router.get("/settings")
def get_settings(db: DB, _: Admin):
    return _out(watermark.get(db))


@router.put("/settings")
def put_settings(db: DB, user: Admin, body: dict):
    cfg = watermark.save(db, body, user)
    db.commit()
    return _out(cfg)


@router.post("/preview")
def preview(db: DB, user: Admin, body: dict):
    """用表單目前的內容（尚未儲存也可以）產生一頁範例 PDF。"""
    cfg = watermark.validate(body)
    return Response(watermark.sample(cfg, user), media_type="application/pdf", headers={"Cache-Control": "no-store"})


@router.get("/status")
def status(db: DB, user: CurrentUser):
    cfg = watermark.get(db)
    return {
        "enabled": cfg["enabled"],
        "apply": cfg["apply"],
        "labels": cfg["labels"],
        "can_download_original": watermark.can_download_original(user),
    }

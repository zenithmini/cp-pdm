"""發行核准章設定（P24）：所有登入者可以讀；管理員修改與預覽。"""

from fastapi import APIRouter
from fastapi.responses import Response

from app.deps import DB, Admin, CurrentUser
from app.services import approval_stamp, qr

router = APIRouter(prefix="/api/approval-stamp", tags=["approval-stamp"])


def _out(cfg: dict) -> dict:
    return {**cfg, "qr_base_url": qr.base_url()}


@router.get("/settings")
def get_settings(db: DB, _: CurrentUser):
    return _out(approval_stamp.get_config(db))


@router.put("/settings")
def put_settings(db: DB, user: Admin, body: dict):
    cfg = approval_stamp.save_config(db, body, user)
    db.commit()
    return _out(cfg)


@router.post("/preview")
def preview(db: DB, _: Admin, body: dict):
    """用表單目前的內容（尚未儲存也可以）產生 A3 範例圖。"""
    cfg = approval_stamp.validate(body)
    return Response(approval_stamp.sample(db, cfg), media_type="application/pdf", headers={"Cache-Control": "no-store"})

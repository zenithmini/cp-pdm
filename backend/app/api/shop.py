"""現場平板看圖（P74）。登入後即可使用（含查詢者）；設定限管理員修改。"""

from fastapi import APIRouter, Query
from pydantic import BaseModel

from app.deps import DB, Admin, CurrentUser
from app.services import shop

router = APIRouter(prefix="/api/shop", tags=["shop"])


class ViewIn(BaseModel):
    document_id: int
    version_id: int
    source: str = "number"


@router.get("/settings")
def get_settings(db: DB, user: CurrentUser):
    return shop.get_config(db)


@router.put("/settings")
def put_settings(db: DB, user: Admin, body: dict):
    cfg = shop.save_config(db, body, user)
    db.commit()
    return cfg


@router.get("/lookup")
def lookup(db: DB, user: CurrentUser, code: str = Query("", max_length=300)):
    return shop.lookup(db, user, code)


@router.get("/documents/{document_id}")
def document(db: DB, user: CurrentUser, document_id: int, v: int | None = None):
    return shop.document_view(db, document_id, v)


@router.get("/machines/{serial}")
def machine(db: DB, user: CurrentUser, serial: str):
    return shop.machine_view(db, serial)


@router.post("/views", status_code=204)
def record_view(db: DB, user: CurrentUser, body: ViewIn):
    shop.record_view(db, user, body.document_id, body.version_id, body.source)
    db.commit()


@router.get("/recent")
def recent(db: DB, user: CurrentUser):
    return shop.recent(db, user)


@router.get("/check")
def check(db: DB, user: CurrentUser, ids: str = Query("", max_length=2000)):
    nums = [int(x) for x in ids.split(",") if x.strip().isdigit()]
    return shop.check(db, nums)

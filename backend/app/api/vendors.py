from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from app.deps import DB, CurrentUser, Editor
from app.models import Vendor
from app.schemas import VendorIn, VendorOut
from app.services import audit

router = APIRouter(prefix="/api/vendors", tags=["vendors"])


@router.get("", response_model=list[VendorOut])
def list_vendors(db: DB, _: CurrentUser, active_only: bool = False):
    stmt = select(Vendor).order_by(Vendor.code)
    if active_only:
        stmt = stmt.where(Vendor.is_active.is_(True))
    return db.scalars(stmt).all()


@router.post("", response_model=VendorOut, status_code=201)
def create_vendor(db: DB, user: Editor, body: VendorIn):
    if db.scalar(select(Vendor).where(Vendor.code == body.code)):
        raise HTTPException(409, "供應商代號已存在")
    v = Vendor(**body.model_dump())
    db.add(v)
    db.flush()
    audit.log(db, user, "create", "vendor", v.id, code=v.code)
    db.commit()
    return v


@router.put("/{vendor_id}", response_model=VendorOut)
def update_vendor(db: DB, user: Editor, vendor_id: int, body: VendorIn):
    v = db.get(Vendor, vendor_id)
    if not v:
        raise HTTPException(404, "找不到供應商")
    if body.code != v.code and db.scalar(select(Vendor).where(Vendor.code == body.code)):
        raise HTTPException(409, "供應商代號已存在")
    for k, val in body.model_dump().items():
        setattr(v, k, val)
    audit.log(db, user, "update", "vendor", v.id)
    db.commit()
    return v

"""標準件規格化（P58）。"""

from fastapi import APIRouter
from pydantic import BaseModel

from app.deps import DB, Admin, CurrentUser, Editor
from app.models import PartClass, PurchasedPart
from app.schemas import PartClassOut
from app.services import mech_calc, std_parts
from app.services.versioning import VersioningError

router = APIRouter(prefix="/api", tags=["std-parts"])


class BuiltinIn(BaseModel):
    codes: list[str] = []


class CheckIn(BaseModel):
    part_class_id: int | None = None
    specs: dict = {}
    name: str | None = None
    model_no: str | None = None


class ParseIn(BaseModel):
    part_class_id: int | None = None
    text: str = ""


class CleanupItem(BaseModel):
    part_id: int
    rename: bool = True


class CleanupIn(BaseModel):
    items: list[CleanupItem] = []


def _class(db, cid):
    if cid is None:
        return None
    pc = db.get(PartClass, cid)
    if pc is None:
        raise VersioningError(404, "找不到分類")
    return pc


@router.get("/std-parts/config")
def get_config(db: DB, _: CurrentUser):
    return std_parts.get_config(db)


@router.put("/std-parts/config")
def put_config(db: DB, user: Admin, body: dict):
    cfg = std_parts.save_config(db, user, body)
    db.commit()
    return cfg


@router.get("/std-parts/builtin")
def builtin(db: DB, _: CurrentUser):
    return {"items": std_parts.builtin_out(db)}


@router.post("/std-parts/builtin", response_model=list[PartClassOut])
def load_builtin(db: DB, user: Admin, body: BuiltinIn):
    rows = std_parts.load_builtin(db, user, body.codes or None)
    db.commit()
    return rows


@router.post("/std-parts/check")
def check(db: DB, _: CurrentUser, body: CheckIn):
    """即時預覽：依規格產生品名、型號，並檢查是否為標準系列（只讀）。"""
    from app.services import parts

    pc = _class(db, body.part_class_id)
    specs = parts.validate_specs(pc, body.specs)
    return {**std_parts.check(pc, specs, body.name, body.model_no), "config": std_parts.get_config(db)}


@router.post("/std-parts/parse")
def parse(db: DB, _: CurrentUser, body: ParseIn):
    pc = _class(db, body.part_class_id)
    if pc is None:
        pc = std_parts.guess_class(list(db.query(PartClass).order_by(PartClass.id)), body.text)
    if pc is None:
        return {"part_class_id": None, "class_name": "", "specs": {}}
    return {"part_class_id": pc.id, "class_name": pc.name, "specs": std_parts.parse(pc, body.text)}


@router.get("/std-parts/cleanup")
def cleanup(db: DB, _: Admin, part_class_id: int | None = None, problem: str = ""):
    return {"items": std_parts.cleanup(db, part_class_id, problem)}


@router.post("/std-parts/cleanup/apply")
def apply_cleanup(db: DB, user: Admin, body: CleanupIn):
    res = std_parts.apply_cleanup(db, user, [i.model_dump() for i in body.items])
    db.commit()
    return res


@router.get("/std-parts/stats")
def stats(db: DB, _: CurrentUser):
    return std_parts.stats(db)


@router.get("/mech-calc/runs/{rid}/parts")
def run_parts(db: DB, _: CurrentUser, rid: int):
    return std_parts.find_parts(db, mech_calc.load(db, rid))


@router.post("/mech-calc/runs/{rid}/parts/{part_id}/use")
def use_part(db: DB, user: Editor, rid: int, part_id: int):
    run = mech_calc.load(db, rid)
    part = db.get(PurchasedPart, part_id)
    if part is None:
        raise VersioningError(404, "找不到外購件")
    std_parts.use_part(db, user, run, part)
    db.commit()
    return mech_calc.run_out(db, mech_calc.load(db, rid))

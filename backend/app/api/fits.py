"""配合與公差查表（P56）。"""

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.deps import DB, Admin, CurrentUser
from app.models import CommonFit
from app.services import fits, mech_calc
from app.services.versioning import VersioningError

router = APIRouter(prefix="/api", tags=["fits"])


class CommonFitIn(BaseModel):
    hole: str = Field(..., max_length=8)
    shaft: str = Field(..., max_length=8)
    usage: str = Field("", max_length=255)
    sort: int = 0
    is_active: bool = True


class BearingTableIn(BaseModel):
    rows: list[dict] = []


@router.get("/fits/deviation")
def deviation(_: CurrentUser, size: float, code: str):
    return fits.deviation(size, code)


@router.get("/fits/general")
def general(_: CurrentUser, size: float, cls: str = "m"):
    """一般公差（JIS B 0405／ISO 2768-1）。"""
    return {"size": size, "cls": cls, "tol": fits.general_tol(size, cls), "standard": "JIS B 0405／ISO 2768-1"}


@router.get("/fits/fit")
def fit(_: CurrentUser, size: float, hole: str, shaft: str):
    return fits.fit(size, hole, shaft)


@router.get("/fits/parse")
def parse(_: CurrentUser, text: str):
    return fits.parse(text)


@router.get("/fits/table")
def table(_: CurrentUser, size: float):
    return fits.table(size)


@router.get("/fits/common")
def common(db: DB, _: CurrentUser, active: bool = False):
    return {"items": fits.common_fits(db, active_only=active)}


def _row(db, fit_id: int) -> CommonFit:
    r = db.get(CommonFit, fit_id)
    if r is None:
        raise VersioningError(404, "找不到常用配合")
    return r


@router.post("/fits/common", status_code=201)
def create_common(body: CommonFitIn, db: DB, user: Admin):
    r = fits.save_common(db, user, body.model_dump())
    db.commit()
    return next(x for x in fits.common_fits(db) if x["id"] == r.id)


@router.put("/fits/common/{fit_id}")
def update_common(fit_id: int, body: CommonFitIn, db: DB, user: Admin):
    r = fits.save_common(db, user, body.model_dump(), _row(db, fit_id))
    db.commit()
    return next(x for x in fits.common_fits(db) if x["id"] == r.id)


@router.delete("/fits/common/{fit_id}", status_code=204)
def delete_common(fit_id: int, db: DB, user: Admin):
    fits.delete_common(db, user, _row(db, fit_id))
    db.commit()


@router.get("/fits/bearing-table")
def get_bearing_table(db: DB, _: CurrentUser):
    return {"rows": mech_calc.bearing_table(db), "defaults": mech_calc.DEFAULT_BEARING_TABLE}


@router.put("/fits/bearing-table")
def put_bearing_table(body: BearingTableIn, db: DB, user: Admin):
    rows = mech_calc.save_bearing_table(db, user, body.rows)
    db.commit()
    return {"rows": rows, "defaults": mech_calc.DEFAULT_BEARING_TABLE}

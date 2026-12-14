"""P52：成本估算與報價 BOM（工作中心、加工途程、匯率、成本估算單）。"""

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field

from app.api.common import disposition
from app.api.documents import _load
from app.deps import DB, CurrentUser
from app.models import CostEstimate, Item, WorkCenter
from app.services import bom, costing

router = APIRouter(prefix="/api", tags=["costing"])
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class WorkCenterIn(BaseModel):
    code: str = Field("", max_length=32)
    name: str = Field("", max_length=100)
    kind: str = "machining"
    hourly_rate: float | None = None
    setup_rate: float | None = None
    note: str = ""
    is_active: bool | None = None


class OperationIn(BaseModel):
    seq: int | None = None
    work_center_id: int | None = None
    description: str = ""
    setup_min: float | None = 0
    cycle_min: float | None = 0
    outsourced: bool = False
    outsource_price: float | None = None
    outsource_currency: str = "TWD"


class OperationsIn(BaseModel):
    operations: list[OperationIn]


class RateIn(BaseModel):
    currency: str
    rate_to_twd: float | None = None


class RatesIn(BaseModel):
    rates: list[RateIn]


class AdjustmentIn(BaseModel):
    label: str = ""
    category: str = "other"
    amount: float | None = None


class EstimateIn(BaseModel):
    top_document_id: int | None = None
    version_id: int | None = None
    title: str | None = Field(None, max_length=200)
    customer: str | None = Field(None, max_length=100)
    project_id: int | None = None
    note: str | None = None
    option_value_ids: list[int] | None = None
    batch_qty: float | None = None
    overhead_pct: float | None = None
    contingency_pct: float | None = None
    margin_pct: float | None = None
    adjustments: list[AdjustmentIn] | None = None


def _wc(db, wid: int) -> WorkCenter:
    w = db.get(WorkCenter, wid)
    if not w:
        raise HTTPException(404, "找不到工作中心")
    return w


def _item(db, iid: int) -> Item:
    i = db.get(Item, iid)
    if not i:
        raise HTTPException(404, "找不到料號")
    return i


def _est(db, eid: int) -> CostEstimate:
    e = db.get(CostEstimate, eid)
    if not e:
        raise HTTPException(404, "找不到估算單")
    return e


def _ids(raw: str | None) -> list[int] | None:
    if raw is None:
        return None
    try:
        return [int(x) for x in raw.split(",") if x.strip()]
    except ValueError:
        raise HTTPException(422, "選配格式不正確")


@router.get("/costing/meta")
def meta(_: CurrentUser):
    return {"work_center_kinds": costing.WC_KINDS, "categories": costing.CAT_LABEL, "status": costing.STATUS,
            "adjustment_categories": list(costing.ADJ_CATS), "base_currency": costing.BASE}


@router.get("/work-centers")
def list_work_centers(db: DB, _: CurrentUser):
    return costing.list_work_centers(db)


@router.post("/work-centers", status_code=201)
def create_work_center(db: DB, user: CurrentUser, body: WorkCenterIn):
    w = costing.save_work_center(db, user, body.model_dump())
    db.commit()
    return costing.wc_out(w)


@router.put("/work-centers/{wid}")
def update_work_center(db: DB, user: CurrentUser, wid: int, body: WorkCenterIn):
    w = costing.save_work_center(db, user, body.model_dump(), _wc(db, wid))
    db.commit()
    return costing.wc_out(w)


@router.delete("/work-centers/{wid}")
def delete_work_center(db: DB, user: CurrentUser, wid: int):
    result = costing.delete_work_center(db, user, _wc(db, wid))
    db.commit()
    return {"result": result}


@router.get("/exchange-rates")
def list_rates(db: DB, _: CurrentUser):
    return costing.list_rates(db)


@router.put("/exchange-rates")
def save_rates(db: DB, user: CurrentUser, body: RatesIn):
    out = costing.save_rates(db, user, [r.model_dump() for r in body.rates])
    db.commit()
    return out


@router.get("/items/{iid}/operations")
def get_operations(db: DB, _: CurrentUser, iid: int, units: float = Query(1, gt=0)):
    return costing.ops_out(db, _item(db, iid), units)


@router.put("/items/{iid}/operations")
def put_operations(db: DB, user: CurrentUser, iid: int, body: OperationsIn):
    out = costing.save_ops(db, user, _item(db, iid), [o.model_dump() for o in body.operations])
    db.commit()
    return out


@router.get("/documents/{doc_id}/bom/cost")
def bom_cost(db: DB, _: CurrentUser, doc_id: int, version_id: int | None = None, batch_qty: float = Query(1, gt=0),
             option_value_ids: str | None = None, overhead_pct: float = 0, contingency_pct: float = 0,
             margin_pct: float = Query(0, lt=100)):
    doc = _load(db, doc_id)
    data = costing.preview(db, doc, bom.bom_version(doc, version_id), batch_qty, _ids(option_value_ids),
                           overhead_pct, contingency_pct, margin_pct)
    data["rows"] = costing.flatten(data.pop("lines"))
    return data


@router.get("/cost-estimates")
def list_estimates(db: DB, _: CurrentUser, status: str | None = None, q: str | None = None, document_id: int | None = None,
                   project_id: int | None = None):
    return costing.search(db, status, q, document_id, project_id)


@router.post("/cost-estimates", status_code=201)
def create_estimate(db: DB, user: CurrentUser, body: EstimateIn):
    e = costing.create(db, user, body.model_dump(exclude_unset=True))
    db.commit()
    return costing.out(db, e, True)


@router.get("/cost-estimates/compare")
def compare(db: DB, _: CurrentUser, a: int, b: int):
    return costing.compare(_est(db, a), _est(db, b))


@router.get("/cost-estimates/compare.xlsx")
def compare_export(db: DB, _: CurrentUser, a: int, b: int):
    data = costing.compare(_est(db, a), _est(db, b))
    name = f"{data['a']['number']}_vs_{data['b']['number']}.xlsx"
    return Response(costing.export_compare(data), media_type=XLSX, headers={"Content-Disposition": disposition(name)})


@router.get("/cost-estimates/{eid}.xlsx")
def export_estimate(db: DB, _: CurrentUser, eid: int):
    e = _est(db, eid)
    return Response(costing.export(db, e), media_type=XLSX, headers={"Content-Disposition": disposition(f"{e.number}_成本估算.xlsx")})


@router.get("/cost-estimates/{eid}")
def get_estimate(db: DB, _: CurrentUser, eid: int):
    return costing.out(db, _est(db, eid), True)


@router.patch("/cost-estimates/{eid}")
def update_estimate(db: DB, user: CurrentUser, eid: int, body: EstimateIn):
    e = costing.update(db, user, _est(db, eid), body.model_dump(exclude_unset=True))
    db.commit()
    return costing.out(db, e, True)


@router.delete("/cost-estimates/{eid}", status_code=204)
def delete_estimate(db: DB, user: CurrentUser, eid: int):
    costing.delete(db, user, _est(db, eid))
    db.commit()
    return Response(status_code=204)


@router.post("/cost-estimates/{eid}/{action}")
def act(db: DB, user: CurrentUser, eid: int, action: str):
    e = _est(db, eid)
    if action == "recalc":
        e = costing.recalc(db, user, e)
    elif action == "approve":
        e = costing.approve(db, user, e)
    elif action == "void":
        e = costing.void(db, user, e)
    elif action == "copy":
        e = costing.copy(db, user, e)
    else:
        raise HTTPException(404, "不支援的動作")
    db.commit()
    return costing.out(db, e, True)

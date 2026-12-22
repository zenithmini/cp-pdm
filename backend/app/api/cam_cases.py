"""滾齒凸輪設計案例庫（P87）。"""

from fastapi import APIRouter, File, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel

from app.api.common import disposition
from app.deps import DB, CurrentUser
from app.services import cam_cases
from app.services.ai import cam_ai

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_FILE = 10 * 1024 * 1024

router = APIRouter(prefix="/api/cam-cases", tags=["cam-cases"])


class RunsIn(BaseModel):
    run_ids: list[int]


def _ids(ids: str) -> list[int]:
    try:
        return [int(x) for x in ids.split(",") if x.strip()]
    except ValueError:
        raise HTTPException(422, "ids 不正確")


@router.get("/meta")
def meta(_: CurrentUser):
    return {"cam_types": cam_cases.CAM_TYPES, "axes": cam_cases.AXES, "status": cam_cases.STATUS, "verdict": cam_cases.VERDICT,
            "roles": cam_cases.ROLES, "fields": [{"key": k, "label": lb, "unit": u, "type": t} for k, lb, u, t in cam_cases.FIELDS],
            "weights": [{"key": k, "label": cam_cases.WEIGHT_LABEL[k], "weight": w} for k, w in cam_cases.WEIGHTS.items()]}


@router.get("")
def listing(db: DB, _: CurrentUser, q: str = "", cam_type: str = "", axis: str = "", status: str = "", verdict: str = "",
            model_document_id: int | None = None):
    return cam_cases.listing(db, q, cam_type, axis, status, verdict, model_document_id)


@router.post("", status_code=201)
def create(db: DB, user: CurrentUser, body: dict):
    c = cam_cases.create(db, user, body)
    return {**cam_cases.out(c), "links": cam_cases.links_out(db, c)}


@router.post("/from-runs")
def from_runs(db: DB, _: CurrentUser, body: RunsIn):
    return cam_cases.from_runs(db, body.run_ids)


@router.post("/similar")
def similar(db: DB, _: CurrentUser, body: dict, top: int = Query(10, ge=1, le=50), same_type: bool = False):
    return cam_cases.similar(db, body, top=top, cam_type_only=same_type)


@router.get("/compare")
def compare(db: DB, _: CurrentUser, ids: str):
    return cam_cases.compare(db, _ids(ids))


@router.get("/compare.xlsx")
def compare_xlsx(db: DB, _: CurrentUser, ids: str):
    return Response(cam_cases.compare_xlsx(db, _ids(ids)), media_type=XLSX, headers={"Content-Disposition": disposition("凸輪案例比較.xlsx")})


@router.get("/ranges")
def ranges(db: DB, _: CurrentUser):
    return cam_cases.ranges(db)


@router.get("/export.xlsx")
def export_xlsx(db: DB, _: CurrentUser):
    return Response(cam_cases.export_xlsx(db), media_type=XLSX, headers={"Content-Disposition": disposition("凸輪案例庫.xlsx")})


@router.post("/import")
async def import_xlsx(db: DB, user: CurrentUser, file: UploadFile = File(...)):
    content = await file.read(MAX_FILE + 1)
    if len(content) > MAX_FILE:
        raise HTTPException(413, "檔案超過 10 MB")
    return cam_cases.import_xlsx(db, user, content)


class ChecklistIn(BaseModel):
    ids: list[int]
    ai: bool = False


@router.post("/checklist")
def checklist(db: DB, user: CurrentUser, body: ChecklistIn):
    return cam_ai.checklist(db, user, body.ids, ai=body.ai)


@router.get("/checklist.xlsx")
def checklist_xlsx(db: DB, user: CurrentUser, ids: str):
    return Response(cam_ai.checklist_xlsx(db, user, _ids(ids)), media_type=XLSX,
                    headers={"Content-Disposition": disposition("新設計檢查清單.xlsx")})


class ApplyIn(BaseModel):
    summary: bool | str | None = None
    verdict: bool = False
    checks: list[dict] = []


@router.post("/reviews/{rid}/apply")
def apply_review(db: DB, user: CurrentUser, rid: int, body: ApplyIn):
    return cam_ai.apply(db, user, cam_ai.get_review(db, rid), body.model_dump())


@router.post("/reviews/{rid}/dismiss")
def dismiss_review(db: DB, user: CurrentUser, rid: int):
    return cam_ai.dismiss(db, user, cam_ai.get_review(db, rid))


@router.get("/{cid}")
def detail(db: DB, _: CurrentUser, cid: int):
    c = cam_cases.get(db, cid)
    return {**cam_cases.out(c), "links": cam_cases.links_out(db, c), "calc_query": cam_cases.calc_query(c)}


@router.put("/{cid}")
def update(db: DB, user: CurrentUser, cid: int, body: dict):
    c = cam_cases.update(db, user, cam_cases.get(db, cid), body)
    return {**cam_cases.out(c), "links": cam_cases.links_out(db, c), "calc_query": cam_cases.calc_query(c)}


@router.delete("/{cid}", status_code=204)
def delete(db: DB, user: CurrentUser, cid: int):
    cam_cases.delete(db, user, cam_cases.get(db, cid))


@router.get("/{cid}/related")
def related(db: DB, _: CurrentUser, cid: int):
    return cam_cases.related(db, cam_cases.get(db, cid))


@router.get("/{cid}/similar")
def similar_to(db: DB, _: CurrentUser, cid: int, top: int = Query(5, ge=1, le=50)):
    c = cam_cases.get(db, cid)
    try:
        return cam_cases.similar(db, cam_cases._params(c), exclude_id=c.id, top=top)
    except HTTPException as e:
        if e.status_code == 422:
            return {"query": None, "results": [], "reason": e.detail}
        raise


@router.post("/{cid}/ai-review")
def ai_review(db: DB, user: CurrentUser, cid: int):
    return cam_ai.review(db, user, cam_cases.get(db, cid))


@router.get("/{cid}/ai-review")
def ai_review_current(db: DB, _: CurrentUser, cid: int):
    return cam_ai.current(db, cam_cases.get(db, cid))

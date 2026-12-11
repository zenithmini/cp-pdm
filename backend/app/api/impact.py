"""P22：設計變更影響分析。"""

from urllib.parse import quote

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.deps import DB, CurrentUser, Editor
from app.models import ChangeNotice, ChangeRequest, Document
from app.services import impact

router = APIRouter(tags=["impact"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class ImpactIn(BaseModel):
    document_ids: list[int] = Field(min_length=1, max_length=200)


class ReissueIn(BaseModel):
    group_key: str = Field(min_length=1, max_length=300)


def _xlsx(data: bytes, name: str) -> Response:
    return Response(data, media_type=XLSX, headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


def _ecr(db, ecr_id: int) -> ChangeRequest:
    e = db.get(ChangeRequest, ecr_id)
    if not e:
        raise HTTPException(404, "找不到 ECR")
    return e


def _ecn(db, ecn_id: int) -> ChangeNotice:
    n = db.get(ChangeNotice, ecn_id)
    if not n:
        raise HTTPException(404, "找不到 ECN")
    return n


@router.post("/api/impact")
def analyze(db: DB, _: CurrentUser, body: ImpactIn):
    ids = list(dict.fromkeys(body.document_ids))
    docs = db.scalars(select(Document).where(Document.id.in_(ids))).all()
    if len(docs) != len(ids):
        raise HTTPException(404, "找不到部分文件")
    by_id = {d.id: d for d in docs}
    return impact.analyze(db, [by_id[i] for i in ids])


@router.get("/api/documents/{doc_id}/impact")
def document_impact(db: DB, _: CurrentUser, doc_id: int):
    d = db.get(Document, doc_id)
    if not d:
        raise HTTPException(404, "找不到文件")
    return impact.analyze(db, [d])


@router.get("/api/documents/{doc_id}/impact.xlsx")
def document_impact_xlsx(db: DB, _: CurrentUser, doc_id: int):
    d = db.get(Document, doc_id)
    if not d:
        raise HTTPException(404, "找不到文件")
    return _xlsx(impact.export_excel(impact.analyze(db, [d]), f"{d.full_number} 變更影響"), f"{d.full_number}_變更影響.xlsx")


@router.get("/api/changes/ecr/{ecr_id}/impact")
def ecr_impact(db: DB, _: CurrentUser, ecr_id: int):
    e = _ecr(db, ecr_id)
    live = impact.for_ecr(db, e)
    return {
        "snapshot": e.impact_snapshot,
        "snapshot_at": e.impact_at.isoformat() if e.impact_at else None,
        "live": live,
        "diff": impact.diff(e.impact_snapshot, live),
    }


@router.get("/api/changes/ecr/{ecr_id}/impact.xlsx")
def ecr_impact_xlsx(db: DB, _: CurrentUser, ecr_id: int, frozen: bool = False):
    e = _ecr(db, ecr_id)
    result = e.impact_snapshot if frozen and e.impact_snapshot else impact.for_ecr(db, e)
    label = "送審時" if frozen and e.impact_snapshot else "目前"
    return _xlsx(impact.export_excel(result, f"{e.number} {e.title} 變更影響（{label}）"), f"{e.number}_變更影響.xlsx")


@router.get("/api/changes/ecn/{ecn_id}/impact")
def ecn_impact(db: DB, _: CurrentUser, ecn_id: int):
    return impact.for_ecn(db, _ecn(db, ecn_id))


@router.get("/api/changes/ecn/{ecn_id}/impact.xlsx")
def ecn_impact_xlsx(db: DB, _: CurrentUser, ecn_id: int):
    n = _ecn(db, ecn_id)
    return _xlsx(impact.export_excel(impact.for_ecn(db, n), f"{n.number} {n.title} 變更影響"), f"{n.number}_變更影響.xlsx")


@router.get("/api/changes/ecn/{ecn_id}/reissue")
def ecn_reissue(db: DB, _: CurrentUser, ecn_id: int):
    return impact.reissue_groups(db, _ecn(db, ecn_id))


@router.post("/api/changes/ecn/{ecn_id}/reissue", status_code=201)
def create_reissue(db: DB, user: Editor, ecn_id: int, body: ReissueIn):
    t = impact.create_reissue(db, user, _ecn(db, ecn_id), body.group_key)
    db.commit()
    return {"id": t.id, "number": t.number}

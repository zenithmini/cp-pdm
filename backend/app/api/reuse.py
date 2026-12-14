"""標準件與共用件推薦（P41）。"""

from typing import Literal

from fastapi import APIRouter, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.common import disposition
from app.deps import DB, Admin, CurrentUser, Editor
from app.models import Document
from app.services import items as items_svc
from app.services import reuse

router = APIRouter(prefix="/api", tags=["reuse"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
Pref = Literal["normal", "preferred", "restricted"]


class RecommendIn(BaseModel):
    kind: Literal["any", "item", "part"] = "any"
    name: str = Field("", max_length=255)
    spec: str = Field("", max_length=255)
    material: str = Field("", max_length=100)
    part_class_id: int | None = None
    specs: dict = Field(default_factory=dict)
    exclude_kind: Literal["", "item", "part"] = ""
    exclude_id: int | None = None
    limit: int = Field(10, ge=1, le=30)
    family_id: int | None = None
    params: dict = Field(default_factory=dict)


class PreferenceIn(BaseModel):
    preference: Pref
    note: str = Field("", max_length=500)
    alt_number: str = Field("", max_length=40)


class DecideIn(BaseModel):
    kind: Literal["item", "part"]
    a_id: int
    b_id: int
    status: Literal["merged", "dismissed"]
    keep_id: int | None = None
    note: str = Field("", max_length=500)


class SettingsIn(BaseModel):
    restricted_check: Literal["off", "warn", "block"] = "warn"
    min_score: float = 0.45
    dup_score: float = 0.8


@router.post("/reuse/recommend")
def recommend(db: DB, _: Editor, body: RecommendIn):
    return reuse.recommend(db, **body.model_dump())


@router.get("/reuse/stats")
def stats(db: DB, _: CurrentUser):
    return reuse.stats(db)


@router.get("/reuse/stats.xlsx")
def stats_xlsx(db: DB, _: CurrentUser):
    return Response(reuse.export_stats(db), media_type=XLSX, headers={"Content-Disposition": disposition("共用件統計.xlsx")})


@router.get("/reuse/usage")
def usage(db: DB, _: CurrentUser, q: str = "", kind: Literal["", "item", "part"] = "", preference: Literal["", "normal", "preferred", "restricted"] = "",
          min_uses: int = Query(0, ge=0), project_id: int | None = None):
    return reuse.usage_list(db, q, kind, preference, min_uses, project_id)


@router.get("/reuse/duplicates")
def duplicates(db: DB, _: CurrentUser, kind: Literal["item", "part"] = "item"):
    return reuse.duplicates(db, kind)


@router.post("/reuse/duplicates/decide")
def decide(db: DB, user: Admin, body: DecideIn):
    out = reuse.decide(db, user, **body.model_dump())
    db.commit()
    return out


@router.get("/reuse/decisions")
def decisions(db: DB, _: CurrentUser, status: Literal["merged", "dismissed"] | None = None):
    return reuse.decisions(db, status)


@router.delete("/reuse/decisions/{pair_id}", status_code=204)
def undo(db: DB, user: Admin, pair_id: int):
    reuse.undo(db, user, pair_id)
    db.commit()


@router.get("/reuse/precheck")
def precheck(db: DB, _: CurrentUser, document_ids: list[int] = Query(default=[])):
    docs = db.scalars(select(Document).where(Document.id.in_(document_ids))).all()
    return reuse.precheck(db, list(docs))


@router.get("/reuse/settings")
def get_settings(db: DB, _: CurrentUser):
    return reuse.get_config(db)


@router.put("/reuse/settings")
def put_settings(db: DB, user: Admin, body: SettingsIn):
    cfg = reuse.save_config(db, body.model_dump(), user)
    db.commit()
    return cfg


@router.put("/items/{item_id}/preference")
def item_preference(db: DB, user: Admin, item_id: int, body: PreferenceIn):
    item = reuse.set_preference(db, user, "item", item_id, body.preference, body.note, body.alt_number)
    db.commit()
    return items_svc.item_out(db, item)


@router.put("/parts/{part_id}/preference")
def part_preference(db: DB, user: Admin, part_id: int, body: PreferenceIn):
    p = reuse.set_preference(db, user, "part", part_id, body.preference, body.note, body.alt_number)
    db.commit()
    return {"id": p.id, **reuse.preference_out(db, p)}

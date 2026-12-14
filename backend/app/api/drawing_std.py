"""P50：圖面標註標準化檢查。"""

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.common import disposition
from app.deps import DB, Admin, CurrentUser, Editor
from app.models import Document
from app.services import audit, drawing_std

router = APIRouter(tags=["drawing_std"])
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class AppliesTo(BaseModel):
    category_ids: list[int] = []
    project_ids: list[int] = []


class RuleIn(BaseModel):
    code: str | None = Field(None, max_length=40)
    name: str | None = Field(None, max_length=200)
    kind: str | None = None
    category: str | None = None
    pattern: str | None = None
    pattern_b: str | None = None
    values: list[str] | None = None
    threshold: float | None = None
    level: str | None = None
    message: str | None = None
    standard_document_id: int | None = None
    clause: str | None = Field(None, max_length=500)
    applies_to: AppliesTo | None = None
    seq: int | None = None
    active: bool | None = None


class TestIn(BaseModel):
    rule: RuleIn | None = None
    rule_id: int | None = None
    text: str = ""
    document_id: int | None = None


class WaiveIn(BaseModel):
    reason: str = Field(min_length=1, max_length=1000)


class SettingsIn(BaseModel):
    mode: str


def _doc(db, doc_id: int) -> Document:
    d = db.get(Document, doc_id)
    if not d:
        raise HTTPException(404, "找不到文件")
    return d


@router.get("/api/documents/{doc_id}/annotations")
def get_check(db: DB, _: CurrentUser, doc_id: int):
    r = drawing_std.out(db, _doc(db, doc_id))
    db.commit()
    return r


@router.post("/api/documents/{doc_id}/annotations/check")
def recheck(db: DB, user: Editor, doc_id: int):
    d = _doc(db, doc_id)
    if not drawing_std.applicable(d) or not d.latest_version:
        raise HTTPException(409, "只有 2D 圖面需要檢查標註")
    c = drawing_std.check_version(db, d.latest_version)
    audit.log(db, user, "annotation_recheck", "document", d.id, version=d.latest_version.label, status=c.status)
    db.commit()
    return drawing_std.out(db, d)


@router.post("/api/documents/{doc_id}/annotations/waive")
def waive(db: DB, user: Editor, doc_id: int, body: WaiveIn):
    d = _doc(db, doc_id)
    drawing_std.waive(db, user, d, body.reason)
    db.commit()
    return drawing_std.out(db, d)


@router.get("/api/drawing-standards/precheck")
def precheck(db: DB, _: CurrentUser, document_ids: list[int] = Query(default=[])):
    docs = [d for d in (db.get(Document, i) for i in document_ids) if d]
    r = drawing_std.precheck(db, docs)
    db.commit()
    return r


@router.get("/api/drawing-standards/settings")
def get_settings(db: DB, _: CurrentUser):
    return drawing_std.get_config(db)


@router.put("/api/drawing-standards/settings")
def put_settings(db: DB, user: Admin, body: SettingsIn):
    cfg = drawing_std.save_config(db, user, body.model_dump())
    db.commit()
    return cfg


@router.get("/api/drawing-standards/rules")
def list_rules(db: DB, _: CurrentUser):
    return {
        "rules": drawing_std.list_rules(db),
        "kinds": drawing_std.KIND_LABEL,
        "categories": drawing_std.CATEGORIES,
        **drawing_std.get_config(db),
    }


@router.post("/api/drawing-standards/rules", status_code=201)
def create_rule(db: DB, user: Admin, body: RuleIn):
    r = drawing_std.create_rule(db, user, body.model_dump(exclude_unset=True))
    db.commit()
    return drawing_std.rule_out(r)


@router.put("/api/drawing-standards/rules/{rule_id}")
def update_rule(db: DB, user: Admin, rule_id: int, body: RuleIn):
    r = drawing_std.update_rule(db, user, rule_id, body.model_dump(exclude_unset=True))
    db.commit()
    return drawing_std.rule_out(r)


@router.delete("/api/drawing-standards/rules/{rule_id}", status_code=204)
def delete_rule(db: DB, user: Admin, rule_id: int):
    drawing_std.delete_rule(db, user, rule_id)
    db.commit()


@router.post("/api/drawing-standards/test")
def trial_run(db: DB, _: Editor, body: TestIn):
    r = drawing_std.trial_run(
        db, rule=body.rule.model_dump(exclude_unset=True) if body.rule else None, rule_id=body.rule_id, text=body.text,
        document_id=body.document_id,
    )
    db.commit()
    return r


@router.post("/api/drawing-standards/recheck-all")
def recheck_all(db: DB, user: Admin):
    n = drawing_std.recheck_all(db)
    audit.log(db, user, "annotation_recheck", "system", None, count=n)
    db.commit()
    return {"scheduled": n}


@router.get("/api/drawing-standards/pending")
def pending(db: DB, _: CurrentUser):
    return drawing_std.pending(db)


@router.get("/api/drawing-standards/stats")
def stats(db: DB, _: CurrentUser, project_id: int | None = None, category_id: int | None = None):
    return drawing_std.stats(db, project_id, category_id)


@router.get("/api/drawing-standards/stats.xlsx")
def export_stats(db: DB, _: CurrentUser, project_id: int | None = None, category_id: int | None = None):
    data = drawing_std.export_stats(db, project_id, category_id)
    return Response(data, media_type=XLSX, headers={"Content-Disposition": disposition("圖面標註統計.xlsx")})

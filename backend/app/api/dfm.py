"""設計檢查清單 DFM／DFA（P53）。"""

from fastapi import APIRouter, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.common import disposition
from app.deps import DB, CurrentUser, Editor
from app.models import DfmRule, Document
from app.services import dfm
from app.services.versioning import VersioningError

router = APIRouter(prefix="/api", tags=["dfm"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class RuleIn(BaseModel):
    process: str
    code: str = Field(..., max_length=32)
    title: str = Field(..., max_length=200)
    guidance: str = ""
    severity: str = "should"
    check: str = ""
    param: str = ""
    ref_param: str = ""
    value: float | None = None
    material_category: str = ""
    standard_document_id: int | None = None
    clause: str = ""
    is_active: bool | None = None


class RuleTestIn(BaseModel):
    process: str = "machining"
    check: str
    param: str = ""
    ref_param: str = ""
    value: float | None = None
    params: dict = {}


class SettingsIn(BaseModel):
    submit_check: str


class StartIn(BaseModel):
    processes: list[str] | None = None


class ProcessesIn(BaseModel):
    processes: list[str]


class ItemIn(BaseModel):
    id: int
    result: str | None = None
    note: str | None = None
    countermeasure: str | None = None
    resolved: bool | None = None


class ReviewUpdate(BaseModel):
    items: list[ItemIn] = []
    note: str | None = None


class DfaRowIn(BaseModel):
    id: int
    kind: str | None = None
    moves: bool | None = None
    diff_material: bool | None = None
    separate: bool | None = None
    all_needed: bool | None = None
    handling: str | None = None
    insertion: str | None = None
    note: str | None = None
    idea: str | None = None


class DfaUpdate(BaseModel):
    rows: list[DfaRowIn] = []
    note: str | None = None


def _docobj(db, doc_id: int) -> Document:
    d = db.get(Document, doc_id)
    if d is None:
        raise VersioningError(404, "找不到文件")
    return d


def _rule(db, rid: int) -> DfmRule:
    r = db.get(DfmRule, rid)
    if r is None:
        raise VersioningError(404, "找不到 DFM 規則")
    return r


def _review(db, rid: int) -> dict:
    db.expire_all()
    return dfm.review_out(dfm.load_review(db, rid))


def _dfa(db, aid: int) -> dict:
    db.expire_all()
    return dfm.dfa_out(db, dfm.load_dfa(db, aid))


@router.get("/dfm/meta")
def meta(_: CurrentUser):
    return dfm.meta()


@router.get("/dfm/settings")
def get_settings(db: DB, _: CurrentUser):
    return dfm.get_config(db)


@router.put("/dfm/settings")
def put_settings(db: DB, user: CurrentUser, body: SettingsIn):
    cfg = dfm.save_config(db, user, body.model_dump())
    db.commit()
    return cfg


@router.get("/dfm/rules")
def list_rules(db: DB, _: CurrentUser, process: str | None = None):
    return {"items": dfm.list_rules(db, process)}


@router.get("/dfm/rules.xlsx")
def export_rules(db: DB, _: CurrentUser):
    return Response(dfm.export_rules(db), media_type=XLSX, headers={"Content-Disposition": disposition("DFM規則.xlsx")})


@router.post("/dfm/rules/test")
def test_rule(_: CurrentUser, body: RuleTestIn):
    d = body.model_dump()
    params = d.pop("params")
    return dfm.test_rule(d, params)


@router.post("/dfm/rules", status_code=201)
def create_rule(db: DB, user: CurrentUser, body: RuleIn):
    r = dfm.save_rule(db, user, body.model_dump())
    db.commit()
    return dfm.rule_out(r)


@router.put("/dfm/rules/{rid}")
def update_rule(db: DB, user: CurrentUser, rid: int, body: RuleIn):
    r = dfm.save_rule(db, user, body.model_dump(), _rule(db, rid))
    db.commit()
    return dfm.rule_out(r)


@router.delete("/dfm/rules/{rid}")
def delete_rule(db: DB, user: CurrentUser, rid: int):
    res = dfm.delete_rule(db, user, _rule(db, rid))
    db.commit()
    return {"result": res}


@router.get("/dfm/reviews")
def list_reviews(db: DB, _: CurrentUser, status: str | None = None, process: str | None = None, has_ng: bool = False):
    return {"items": dfm.search_reviews(db, status=status, process=process, has_ng=has_ng)}


@router.get("/dfm/precheck")
def precheck(db: DB, _: CurrentUser, document_ids: list[int] = Query(default=[])):
    docs = db.scalars(select(Document).where(Document.id.in_(document_ids))).all()
    return dfm.precheck(db, list(docs))


@router.get("/dfm/stats")
def stats(db: DB, _: CurrentUser):
    return dfm.stats(db)


@router.get("/dfm/stats.xlsx")
def export_stats(db: DB, _: CurrentUser):
    return Response(dfm.export_stats(db), media_type=XLSX, headers={"Content-Disposition": disposition("DFM_DFA統計.xlsx")})


@router.get("/documents/{doc_id}/dfm")
def doc_state(db: DB, _: CurrentUser, doc_id: int):
    return dfm.doc_state(db, _docobj(db, doc_id))


@router.post("/documents/{doc_id}/dfm", status_code=201)
def start(db: DB, user: Editor, doc_id: int, body: StartIn | None = None):
    rv = dfm.start(db, user, _docobj(db, doc_id), body.processes if body else None)
    db.commit()
    return _review(db, rv.id)


@router.get("/dfm/reviews/{rid}")
def get_review(db: DB, _: CurrentUser, rid: int):
    return dfm.review_out(dfm.load_review(db, rid))


@router.put("/dfm/reviews/{rid}")
def update_review(db: DB, user: Editor, rid: int, body: ReviewUpdate):
    dfm.save_items(db, user, dfm.load_review(db, rid), [i.model_dump(exclude_unset=True) for i in body.items], body.note)
    db.commit()
    return _review(db, rid)


@router.put("/dfm/reviews/{rid}/processes")
def update_processes(db: DB, user: Editor, rid: int, body: ProcessesIn):
    dfm.set_processes(db, user, dfm.load_review(db, rid), body.processes)
    db.commit()
    return _review(db, rid)


@router.post("/dfm/reviews/{rid}/recheck")
def recheck(db: DB, user: Editor, rid: int):
    dfm.recheck(db, user, dfm.load_review(db, rid))
    db.commit()
    return _review(db, rid)


@router.post("/dfm/reviews/{rid}/complete")
def complete(db: DB, user: Editor, rid: int):
    dfm.complete(db, user, dfm.load_review(db, rid))
    db.commit()
    return _review(db, rid)


@router.post("/dfm/reviews/{rid}/reopen")
def reopen(db: DB, user: Editor, rid: int):
    dfm.reopen(db, user, dfm.load_review(db, rid))
    db.commit()
    return _review(db, rid)


@router.delete("/dfm/reviews/{rid}", status_code=204)
def delete_review(db: DB, user: Editor, rid: int):
    dfm.delete_review(db, user, dfm.load_review(db, rid))
    db.commit()


@router.get("/dfm/reviews/{rid}/export.xlsx")
def export_review(db: DB, _: CurrentUser, rid: int):
    rv = dfm.load_review(db, rid)
    return Response(dfm.export_review(rv), media_type=XLSX,
                    headers={"Content-Disposition": disposition(f"{rv.document.doc_number}_DFM.xlsx")})


@router.get("/dfa")
def list_dfa(db: DB, _: CurrentUser):
    return {"items": dfm.search_dfa(db)}


@router.post("/documents/{doc_id}/dfa", status_code=201)
def create_dfa(db: DB, user: Editor, doc_id: int):
    a = dfm.create_dfa(db, user, _docobj(db, doc_id))
    db.commit()
    return _dfa(db, a.id)


@router.get("/dfa/{aid}")
def get_dfa(db: DB, _: CurrentUser, aid: int):
    return dfm.dfa_out(db, dfm.load_dfa(db, aid))


@router.put("/dfa/{aid}")
def update_dfa(db: DB, user: Editor, aid: int, body: DfaUpdate):
    dfm.save_rows(db, user, dfm.load_dfa(db, aid), [r.model_dump(exclude_unset=True) for r in body.rows], body.note)
    db.commit()
    return _dfa(db, aid)


@router.post("/dfa/{aid}/complete")
def complete_dfa(db: DB, user: Editor, aid: int):
    dfm.complete_dfa(db, user, dfm.load_dfa(db, aid))
    db.commit()
    return _dfa(db, aid)


@router.post("/dfa/{aid}/reopen")
def reopen_dfa(db: DB, user: Editor, aid: int):
    dfm.reopen_dfa(db, user, dfm.load_dfa(db, aid))
    db.commit()
    return _dfa(db, aid)


@router.post("/dfa/{aid}/copy", status_code=201)
def copy_dfa(db: DB, user: Editor, aid: int):
    src = dfm.load_dfa(db, aid)
    a = dfm.create_dfa(db, user, src.document, copy_from=src)
    db.commit()
    return _dfa(db, a.id)


@router.delete("/dfa/{aid}", status_code=204)
def delete_dfa(db: DB, user: Editor, aid: int):
    dfm.delete_dfa(db, user, dfm.load_dfa(db, aid))
    db.commit()


@router.get("/dfa/{aid}/export.xlsx")
def export_dfa(db: DB, _: CurrentUser, aid: int):
    a = dfm.load_dfa(db, aid)
    return Response(dfm.export_dfa(db, a), media_type=XLSX,
                    headers={"Content-Disposition": disposition(f"{a.document.doc_number}_{a.version_label}_DFA.xlsx")})

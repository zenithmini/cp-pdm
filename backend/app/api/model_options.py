"""機種選配 BOM（P48）。"""

from fastapi import APIRouter, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.common import disposition
from app.deps import DB, CurrentUser, Editor
from app.services import model_options as mo

router = APIRouter(tags=["model-options"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class GroupIn(BaseModel):
    code: str = Field(max_length=32)
    name: str = Field(max_length=100)
    mode: str = "single"
    required: bool = False
    note: str = Field("", max_length=2000)


class GroupUpdate(BaseModel):
    code: str | None = Field(None, max_length=32)
    name: str | None = Field(None, max_length=100)
    mode: str | None = None
    required: bool | None = None
    note: str | None = Field(None, max_length=2000)
    seq: int | None = None


class ItemIn(BaseModel):
    document_id: int | None = None
    part_id: int | None = None
    quantity_override: float | None = None


class ValueIn(BaseModel):
    code: str = Field(max_length=32)
    name: str = Field(max_length=100)
    is_default: bool = False
    note: str = Field("", max_length=2000)
    items: list[ItemIn] = []


class ValueUpdate(BaseModel):
    code: str | None = Field(None, max_length=32)
    name: str | None = Field(None, max_length=100)
    is_default: bool | None = None
    note: str | None = Field(None, max_length=2000)
    items: list[ItemIn] | None = None


class RuleIn(BaseModel):
    kind: str
    target_value_id: int
    note: str = Field("", max_length=500)


class ConfigIn(BaseModel):
    values: list[int] | str | None = None


def _out(db, model_id: int) -> dict:
    db.expire_all()
    return mo.out(db, mo.load_model(db, model_id))


@router.get("/api/documents/{doc_id}/options")
def get_options(db: DB, _: CurrentUser, doc_id: int):
    return mo.out(db, mo.load_model(db, doc_id))


@router.get("/api/documents/{doc_id}/options/candidates")
def candidates(db: DB, _: CurrentUser, doc_id: int):
    return mo.candidates(db, mo.load_model(db, doc_id))


@router.post("/api/documents/{doc_id}/options/validate")
def validate(db: DB, _: CurrentUser, doc_id: int, body: ConfigIn):
    return mo.preview(db, mo.load_model(db, doc_id), body.values)


@router.get("/api/documents/{doc_id}/options/bom.xlsx")
def export_bom(db: DB, _: CurrentUser, doc_id: int, values: list[int] = Query(default=[])):
    model = mo.load_model(db, doc_id)
    return Response(mo.export_bom(db, model, values), media_type=XLSX,
                    headers={"Content-Disposition": disposition(f"{model.doc_number}_配置BOM.xlsx")})


@router.post("/api/documents/{doc_id}/option-groups", status_code=201)
def add_group(db: DB, user: Editor, doc_id: int, body: GroupIn):
    mo.add_group(db, user, mo.load_model(db, doc_id), body.model_dump())
    db.commit()
    return _out(db, doc_id)


@router.put("/api/option-groups/{gid}")
def update_group(db: DB, user: Editor, gid: int, body: GroupUpdate):
    g = mo.load_group(db, gid)
    mo.update_group(db, user, g, body.model_dump(exclude_unset=True))
    db.commit()
    return _out(db, g.model_document_id)


@router.delete("/api/option-groups/{gid}")
def delete_group(db: DB, user: Editor, gid: int):
    g = mo.load_group(db, gid)
    model_id = g.model_document_id
    mo.delete_group(db, user, g)
    db.commit()
    return _out(db, model_id)


@router.post("/api/option-groups/{gid}/values", status_code=201)
def add_value(db: DB, user: Editor, gid: int, body: ValueIn):
    g = mo.load_group(db, gid)
    mo.add_value(db, user, g, body.model_dump())
    db.commit()
    return _out(db, g.model_document_id)


@router.put("/api/option-values/{vid}")
def update_value(db: DB, user: Editor, vid: int, body: ValueUpdate):
    v = mo.load_value(db, vid)
    data = body.model_dump(exclude_unset=True)
    if body.items is not None:
        data["items"] = [x.model_dump() for x in body.items]
    mo.update_value(db, user, v, data)
    db.commit()
    return _out(db, v.group.model_document_id)


@router.delete("/api/option-values/{vid}")
def delete_value(db: DB, user: Editor, vid: int):
    v = mo.load_value(db, vid)
    model_id = v.group.model_document_id
    mo.delete_value(db, user, v)
    db.commit()
    return _out(db, model_id)


@router.post("/api/option-values/{vid}/rules", status_code=201)
def add_rule(db: DB, user: Editor, vid: int, body: RuleIn):
    v = mo.load_value(db, vid)
    mo.add_rule(db, user, v, body.model_dump())
    db.commit()
    return _out(db, v.group.model_document_id)


@router.delete("/api/option-rules/{rid}")
def delete_rule(db: DB, user: Editor, rid: int):
    model_id = mo.delete_rule(db, user, mo.load_rule(db, rid))
    db.commit()
    return _out(db, model_id)

"""多語對照與翻譯（P84）：對照詞庫、品名翻譯工作台、單一物件的多語品名。"""

from fastapi import APIRouter, File, HTTPException, Response, UploadFile
from pydantic import BaseModel

from app.api.common import disposition
from app.deps import DB, CurrentUser, Editor
from app.services import i18n

router = APIRouter(tags=["i18n"])
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_FILE = 10 * 1024 * 1024


class TermIn(BaseModel):
    zh: str | None = None
    en: str | None = None
    zh_cn: str | None = None
    en_status: str | None = None
    cn_status: str | None = None
    category: str | None = None
    note: str | None = None


class IdsIn(BaseModel):
    lang: str
    ids: list[int] = []


class RowsIn(BaseModel):
    lang: str
    items: list[dict] = []
    confirm: bool = False


async def _read(file: UploadFile) -> bytes:
    data = await file.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        raise HTTPException(413, "檔案超過 10 MB")
    return data


# ---------------------------------------------------------------- 詞庫


@router.get("/api/glossary")
def list_terms(db: DB, user: CurrentUser, q: str = "", category: str = "", status: str = "", lang: str = ""):
    return {
        "items": [i18n.term_out(t) for t in i18n.list_terms(db, q, category, status, lang)],
        "categories": i18n.CATEGORIES,
        "langs": i18n.LANGS,
    }


@router.post("/api/glossary")
def create_term(db: DB, user: Editor, body: TermIn):
    t = i18n.create_term(db, user, body.model_dump(exclude_unset=True))
    db.commit()
    return i18n.term_out(t)


@router.get("/api/glossary/export.xlsx")
def export_terms(db: DB, user: CurrentUser):
    return Response(i18n.export_terms(db), media_type=XLSX, headers={"Content-Disposition": disposition("對照詞庫.xlsx")})


@router.post("/api/glossary/import")
async def import_terms(db: DB, user: Editor, file: UploadFile = File(...)):
    out = i18n.import_terms(db, user, await _read(file))
    db.commit()
    return out


@router.post("/api/glossary/confirm")
def confirm_terms(db: DB, user: Editor, body: IdsIn):
    n = i18n.confirm_terms(db, user, body.ids, body.lang)
    db.commit()
    return {"confirmed": n}


@router.post("/api/glossary/suggest")
def suggest_terms(db: DB, user: Editor, body: IdsIn):
    return i18n.suggest_terms(db, user, body.lang, body.ids)


@router.put("/api/glossary/{tid}")
def update_term(db: DB, user: Editor, tid: int, body: TermIn):
    t = i18n.update_term(db, user, i18n.load_term(db, tid), body.model_dump(exclude_unset=True))
    db.commit()
    return i18n.term_out(t)


@router.delete("/api/glossary/{tid}")
def delete_term(db: DB, user: Editor, tid: int):
    i18n.delete_term(db, user, i18n.load_term(db, tid))
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- 品名翻譯工作台


@router.get("/api/translations")
def workbench(db: DB, user: CurrentUser, lang: str = "en", scope: str = "all", status: str = "", q: str = ""):
    return i18n.workbench(db, lang, scope, status, q)


@router.put("/api/translations")
def save_rows(db: DB, user: Editor, body: RowsIn):
    n = i18n.save_batch(db, user, body.lang, body.items, body.confirm)
    db.commit()
    return {"saved": n}


@router.post("/api/translations/confirm")
def confirm_rows(db: DB, user: Editor, body: RowsIn):
    n = i18n.confirm_batch(db, user, body.lang, body.items)
    db.commit()
    return {"confirmed": n}


@router.post("/api/translations/suggest")
def suggest_rows(db: DB, user: Editor, body: RowsIn):
    return i18n.suggest_names(db, user, body.lang, body.items)


@router.get("/api/translations/export.xlsx")
def export_rows(db: DB, user: CurrentUser, lang: str = "en", scope: str = "all", status: str = ""):
    data = i18n.export_rows(db, lang, scope, status)
    return Response(data, media_type=XLSX, headers={"Content-Disposition": disposition(f"品名翻譯_{lang}.xlsx")})


@router.post("/api/translations/import")
async def import_rows(db: DB, user: Editor, lang: str = "en", file: UploadFile = File(...)):
    out = i18n.import_rows(db, user, lang, await _read(file))
    db.commit()
    return out


@router.get("/api/translations/{kind}/{ref_id}")
def get_object(db: DB, user: CurrentUser, kind: str, ref_id: int):
    return i18n.object_out(db, kind, ref_id)


@router.put("/api/translations/{kind}/{ref_id}")
def put_object(db: DB, user: Editor, kind: str, ref_id: int, body: dict):
    out = i18n.put_object(db, user, kind, ref_id, body)
    db.commit()
    return out

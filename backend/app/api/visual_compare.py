"""圖面版本比對（P15）：所有登入者可用。"""

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response

from app.api.documents import _load, _version
from app.deps import DB, CurrentUser
from app.services import audit, visual_compare, watermark
from app.services.visual_compare import CompareError

router = APIRouter(prefix="/api/documents", tags=["visual-compare"])


def _pair(db, doc_id: int, from_id: int | None, to_id: int | None):
    doc = _load(db, doc_id)
    if not doc.versions:
        raise HTTPException(404, "文件沒有版本")
    vb = _version(doc, to_id) if to_id else doc.versions[-1]
    va = _version(doc, from_id) if from_id else visual_compare.default_base(doc, vb)
    if va is None:
        raise HTTPException(422, "沒有更早的版本可以比對")
    if va.id == vb.id:
        raise HTTPException(422, "請選擇兩個不同的版本")
    return doc, va, vb


def _brief(v):
    return {"id": v.id, "label": v.label, "revision": v.revision, "filename": v.filename, "released_at": v.released_at}


@router.get("/{doc_id}/visual-compare")
def visual_compare_meta(
    db: DB, user: CurrentUser, doc_id: int, from_: int | None = Query(None, alias="from"), to: int | None = None
):
    doc, va, vb = _pair(db, doc_id, from_, to)
    try:
        meta = visual_compare.compare(db, va, vb)
    except CompareError as e:
        raise HTTPException(422, str(e))
    audit.log(db, user, "visual_compare", "document", doc.id, version=f"{va.label}→{vb.label}")
    db.commit()
    return {**meta, "from": _brief(va), "to": _brief(vb), "max_pages": visual_compare.MAX_PAGES}


@router.get("/{doc_id}/visual-compare/{page}.png")
def visual_compare_page(
    db: DB,
    user: CurrentUser,
    doc_id: int,
    page: int,
    from_: int | None = Query(None, alias="from"),
    to: int | None = None,
    mode: str = Query("overlay", pattern="^(overlay|a|b)$"),
):
    doc, va, vb = _pair(db, doc_id, from_, to)
    if page < 0 or page >= visual_compare.MAX_PAGES:
        raise HTTPException(404, "沒有這一頁")
    try:
        png = visual_compare.page_png(db, va, vb, page, mode)
    except CompareError as e:
        raise HTTPException(422, str(e))
    if watermark.get(db)["enabled"]:
        png = visual_compare.stamp(png, visual_compare.stamp_text(doc, va, vb, user, watermark._now()))
    return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})

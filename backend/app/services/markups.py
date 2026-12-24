"""P20：圖面審查意見（紅線標註）；P94 加上 3D 模型標註（kind="pin3d"）。

每個標註就是一條意見，標在某個版本的某一頁上，座標以頁面比例（0～1）表示。
3D 標註標在 STEP／STL／glTF 模型表面上，座標是模型座標（mm），並記下當時的視角。
標註可以掛在審核單上：審核單還有未結案的標註時，預設不能核准（管理員可改成只提醒）。
"""

import io
import json
import math
from datetime import datetime

from PIL import Image, ImageDraw
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    Rendition,
    Document,
    DocumentVersion,
    Markup,
    MarkupReply,
    MarkupStatus,
    ReviewRequest,
    ReviewStatus,
    Role,
    SystemSetting,
    User,
    utcnow,
)
from app.services import audit, pdf_brand, visual_compare, watermark
from app.services.notify import notify
from app.services.versioning import VersioningError
from app.storage import get_storage

SETTINGS_KEY = "markup"
DEFAULTS = {"block_approval": True}
KINDS = {"rect", "cloud", "arrow", "line", "text", "pen", "pin3d"}
MODEL_EXT = {"step", "stp", "stl", "glb", "gltf"}
UNRESOLVED = (MarkupStatus.open, MarkupStatus.answered)
STATUS_LABEL = {"open": "待處理", "answered": "已修改", "closed": "已結案", "rejected": "不採納"}
ACTIONS = {"comment", "answered", "closed", "rejected", "reopened"}
MAX_POINTS = 2000
RENDER = "m1"  # 轉圖方式改變時換掉，舊快取就不會再用


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, SETTINGS_KEY)
    v = dict(row.value) if row else {}
    return {k: v.get(k, d) for k, d in DEFAULTS.items()}


def save_config(db: Session, user: User, data: dict) -> dict:
    cfg = {**get_config(db), **{k: bool(data[k]) for k in DEFAULTS if k in data}}
    row = db.get(SystemSetting, SETTINGS_KEY) or SystemSetting(key=SETTINGS_KEY)
    row.value = cfg
    row.updated_by_id = user.id
    db.add(row)
    audit.log(db, user, "markup_settings", "system", None, **cfg)
    return cfg


# ---------------------------------------------------------------- 頁面圖


def _source(db: Session, v: DocumentVersion):
    try:
        fo, name, kind = visual_compare.source_of(db, v)
    except visual_compare.CompareError as e:
        raise VersioningError(422, str(e).replace("可比對", "可標註"))
    return fo, name, kind


def _prefix(sha: str) -> str:
    return f"markup/{sha}_{RENDER}"


def pages(db: Session, v: DocumentVersion) -> dict:
    """版本的頁數與各頁尺寸（PDF 點）。依檔案 sha256 快取。"""
    fo, name, kind = _source(db, v)
    st = get_storage()
    key = f"{_prefix(fo.sha256)}/meta.json"
    if st.exists(key):
        try:
            meta = json.loads(st.read_bytes(key))
            return {**meta, "source": {"name": name, "kind": kind}}
        except (ValueError, OSError):
            pass
    try:
        src = visual_compare.Source(st.read_bytes(fo.storage_key), name)
    except visual_compare.CompareError as e:
        raise VersioningError(422, str(e))
    try:
        n = min(src.count, visual_compare.MAX_PAGES)
        out = []
        for i in range(n):
            w, h = src.size(i)
            out.append({"index": i, "width": round(w, 2), "height": round(h, 2)})
        meta = {"count": src.count, "truncated": src.count > n, "pages": out}
    finally:
        src.close()
    st.put_bytes(key, json.dumps(meta).encode(), "application/json")
    return {**meta, "source": {"name": name, "kind": kind}}


def page_png(db: Session, v: DocumentVersion, page: int) -> bytes:
    fo, name, _ = _source(db, v)
    meta = pages(db, v)
    if page < 0 or page >= len(meta["pages"]):
        raise VersioningError(404, "沒有這一頁")
    st = get_storage()
    key = f"{_prefix(fo.sha256)}/p{page}.png"
    if st.exists(key):
        return st.read_bytes(key)
    src = visual_compare.Source(st.read_bytes(fo.storage_key), name)
    try:
        w, h = src.size(page)
        scale = min(visual_compare.MAX_DPI / 72, visual_compare.LONG_SIDE / max(w, h))
        arr = src.render(page, scale)
    finally:
        src.close()
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format="PNG")
    png = buf.getvalue()
    st.put_bytes(key, png, "image/png")
    return png


def stamp_inside(png: bytes, text: str) -> bytes:
    """在圖片下緣「內側」加說明列：不改變圖片尺寸，標註座標才對得上。"""
    img = Image.open(io.BytesIO(png)).convert("RGB")
    w, h = img.size
    band = max(24, h // 70)
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    draw.rectangle([0, h - band, w, h], fill=(0x33, 0x33, 0x33, 200))
    draw.text((band // 3, h - band + band // 6), text, fill="white", font=visual_compare._font(int(band * 0.6)))
    out = Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB")
    buf = io.BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue()


def stamp_text(doc: Document, v: DocumentVersion, user: User, now: datetime) -> str:
    return f"審查標註用・非正式圖面｜{doc.doc_number} {v.label}｜{user.display_name} {now:%Y-%m-%d %H:%M}"


def page_for(db: Session, doc: Document, v: DocumentVersion, page: int, user: User) -> bytes:
    png = page_png(db, v, page)
    if watermark.get(db)["enabled"]:
        png = stamp_inside(png, stamp_text(doc, v, user, watermark._now()))
    return png


# ---------------------------------------------------------------- 權限


def reviewer_ids(db: Session, req: ReviewRequest) -> set[int]:
    """審核單所有關卡的審核人與已簽核的人（含代理）。"""
    from app.services import workflow

    ids: set[int] = set()
    for s in req.steps:
        ids |= {u.id for u in workflow.approvers(s, req)}
        ids |= {d.user_id for d in s.decisions}
    return ids


def is_reviewer(db: Session, req: ReviewRequest, user: User, cache: dict | None = None) -> bool:
    from app.services import workflow

    if cache is not None and req.id in cache:
        return cache[req.id]
    ok = user.id in reviewer_ids(db, req) or (
        req.status == ReviewStatus.in_progress and bool(workflow.acting_options(db, req, user))
    )
    if cache is not None:
        cache[req.id] = ok
    return ok


def _editor(user: User) -> bool:
    return user.role in (Role.admin, Role.engineer)


def _review(db: Session, review_id: int | None) -> ReviewRequest | None:
    if review_id is None:
        return None
    req = db.get(ReviewRequest, review_id)
    if not req:
        raise VersioningError(404, "找不到審核單")
    return req


def _closer(db: Session, m: Markup, user: User, cache: dict | None = None) -> bool:
    """可以結案、不採納、重新開啟：標註作者、審核單的審核人、管理員。"""
    if user.role == Role.admin or m.author_id == user.id:
        return True
    req = _review(db, m.review_id)
    return bool(req and is_reviewer(db, req, user, cache))


def _answerer(db: Session, m: Markup, user: User) -> bool:
    """可以標「已修改」：送審人或有文件編輯權的人。"""
    req = _review(db, m.review_id)
    return _editor(user) or bool(req and req.submitted_by_id == user.id)


# ---------------------------------------------------------------- 標註


def _clean_geometry(kind: str, g: dict) -> dict:
    if kind not in KINDS:
        raise VersioningError(422, "不支援的標註類型")
    if not isinstance(g, dict):
        raise VersioningError(422, "標註位置格式錯誤")
    if kind == "pin3d":
        return _clean_pin(g)

    def num(v) -> float:
        try:
            f = float(v)
        except (TypeError, ValueError):
            raise VersioningError(422, "標註位置格式錯誤")
        return min(1.0, max(0.0, f))

    if kind in ("rect", "cloud"):
        out = {k: num(g.get(k)) for k in ("x", "y", "w", "h")}
        if out["w"] <= 0 or out["h"] <= 0:
            raise VersioningError(422, "標註範圍太小")
        return out
    if kind in ("arrow", "line"):
        return {k: num(g.get(k)) for k in ("x1", "y1", "x2", "y2")}
    if kind == "text":
        return {"x": num(g.get("x")), "y": num(g.get("y"))}
    pts = g.get("points")
    if not isinstance(pts, list) or len(pts) < 2:
        raise VersioningError(422, "手繪至少要兩個點")
    pts = pts[:MAX_POINTS]
    out_pts = []
    for p in pts:
        if not isinstance(p, (list, tuple)) or len(p) != 2:
            raise VersioningError(422, "標註位置格式錯誤")
        out_pts.append([round(num(p[0]), 5), round(num(p[1]), 5)])
    return {"points": out_pts}


def _vec(v, required: bool = True) -> list[float] | None:
    if v is None and not required:
        return None
    if not isinstance(v, (list, tuple)) or len(v) != 3:
        raise VersioningError(422, "3D 標註位置格式錯誤")
    out = []
    for x in v:
        if isinstance(x, bool):
            raise VersioningError(422, "3D 標註位置格式錯誤")
        try:
            f = float(x)
        except (TypeError, ValueError):
            raise VersioningError(422, "3D 標註位置格式錯誤")
        if not math.isfinite(f) or abs(f) > 1e9:
            raise VersioningError(422, "3D 標註位置格式錯誤")
        out.append(round(f, 4))
    return out


def _clean_pin(g: dict) -> dict:
    out: dict = {"p": _vec(g.get("p"))}
    n = _vec(g.get("n"), required=False)
    if n is not None:
        out["n"] = n
    view = g.get("view")
    if isinstance(view, dict):
        out["view"] = {"pos": _vec(view.get("pos")), "target": _vec(view.get("target"))}
    out["part"] = str(g.get("part") or "")[:200]
    return out


def is_model(db: Session, v: DocumentVersion) -> bool:
    """版本可以用 3D 檢視（3D 原檔，或 CAD Worker 已轉出 STEP／STL）。"""
    return model_source(db, v)["is_model"]


def model_source(db: Session, v: DocumentVersion) -> dict:
    """3D 檢視要載入哪個檔：3D 原檔優先；否則用 CAD Worker 轉出的 STEP（附 STL 備援）或 STL。"""
    ext = v.filename.rsplit(".", 1)[-1].lower() if "." in v.filename else ""
    kinds = set(db.scalars(select(Rendition.kind).where(Rendition.file_id == v.file_id)).all())
    base = f"/api/documents/{v.document_id}/versions/{v.id}"
    if ext in MODEL_EXT:
        src = {"url": f"{base}/download?inline=true", "ext": "step" if ext == "stp" else ext}
    elif "step" in kinds:
        src = {"url": f"{base}/rendition/step", "ext": "step"}
    elif "stl" in kinds:
        src = {"url": f"{base}/rendition/stl", "ext": "stl"}
    else:
        return {"is_model": False}
    fb = {"url": f"{base}/rendition/stl", "ext": "stl"} if src["ext"] == "step" and "stl" in kinds else None
    return {"is_model": True, **src, "fallback": fb}


def where(m: Markup) -> str:
    """標註的位置說明（通知、Excel）"""
    if m.kind == "pin3d":
        part = (m.geometry or {}).get("part") or ""
        return f"3D{'：' + part if part else ''}"
    return f"第 {m.page + 1} 頁"


def _clean_color(c: str | None) -> str:
    c = (c or "#e5484d").strip()
    if not (c.startswith("#") and len(c) in (4, 7) and all(ch in "0123456789abcdefABCDEF" for ch in c[1:])):
        raise VersioningError(422, "顏色格式錯誤")
    return c


def _doc_version(doc: Document, version_id: int | None, req: ReviewRequest | None) -> DocumentVersion:
    if version_id is not None:
        v = next((v for v in doc.versions if v.id == version_id), None)
        if not v:
            raise VersioningError(404, "找不到版本")
        return v
    if req:
        item = next((i for i in req.items if i.document_id == doc.id), None)
        if item:
            return item.version
    if not doc.versions:
        raise VersioningError(404, "文件沒有版本")
    return doc.versions[-1]


def auto_review(db: Session, doc: Document, user: User) -> ReviewRequest | None:
    """在文件頁標註時，文件正在審核中、而且使用者是審核人，就自動掛到那張審核單。"""
    from app.services import workflow

    req = workflow.active_review_for(db, doc)
    if req and req.status == ReviewStatus.in_progress and is_reviewer(db, req, user):
        return req
    return None


def create(db: Session, doc: Document, user: User, data: dict) -> Markup:
    req = _review(db, data.get("review_id")) if data.get("review_id") is not None else auto_review(db, doc, user)
    if req:
        if not any(i.document_id == doc.id for i in req.items):
            raise VersioningError(422, "這份文件不在這張審核單上")
        if req.status not in (ReviewStatus.in_progress, ReviewStatus.returned):
            raise VersioningError(409, "審核單已經結束，不能再加標註")
        if not (_editor(user) or is_reviewer(db, req, user)):
            raise VersioningError(403, "只有這張審核單的審核人或工程師可以加標註")
    elif not _editor(user):
        raise VersioningError(403, "權限不足：只有審核人或工程師可以加標註")
    v = _doc_version(doc, data.get("version_id"), req)
    kind = str(data.get("kind") or "")
    if kind == "pin3d":
        if not is_model(db, v):
            raise VersioningError(422, "這個版本不是 3D 模型")
        page = 0
    else:
        meta = pages(db, v)
        page = int(data.get("page") or 0)
        if page < 0 or page >= len(meta["pages"]):
            raise VersioningError(422, "沒有這一頁")
    comment = str(data.get("comment") or "").strip()
    if not comment:
        raise VersioningError(422, "請填寫意見內容")
    if len(comment) > 2000:
        raise VersioningError(422, "意見太長（最多 2000 字）")
    m = Markup(
        document_id=doc.id,
        version_id=v.id,
        review_id=req.id if req else None,
        page=page,
        kind=kind,
        geometry=_clean_geometry(kind, data.get("geometry") or {}),
        color=_clean_color(data.get("color")),
        comment=comment,
        author_id=user.id,
    )
    db.add(m)
    db.flush()
    audit.log(db, user, "markup_create", "document", doc.id, markup=m.id, version=v.label, page=where(m),
              review=req.number if req else None)
    return m


def update(db: Session, m: Markup, user: User, data: dict) -> Markup:
    if m.author_id != user.id:
        raise VersioningError(403, "只有標註的人可以修改")
    if m.status != MarkupStatus.open:
        raise VersioningError(409, "只有「待處理」的標註可以修改")
    if "comment" in data and data["comment"] is not None:
        c = str(data["comment"]).strip()
        if not c:
            raise VersioningError(422, "請填寫意見內容")
        m.comment = c[:2000]
    if data.get("geometry") is not None:
        m.geometry = _clean_geometry(m.kind, data["geometry"])
    if data.get("color") is not None:
        m.color = _clean_color(data["color"])
    audit.log(db, user, "markup_update", "document", m.document_id, markup=m.id)
    return m


def delete(db: Session, m: Markup, user: User) -> None:
    if m.author_id != user.id and user.role != Role.admin:
        raise VersioningError(403, "只有標註的人可以刪除")
    if m.replies:
        raise VersioningError(409, "已經有回覆的標註不能刪除，請改用「結案」或「不採納」")
    audit.log(db, user, "markup_delete", "document", m.document_id, markup=m.id, comment=m.comment[:100])
    db.delete(m)


def _link(m: Markup) -> str:
    return f"/reviews/{m.review_id}" if m.review_id else f"/documents/{m.document_id}?tab=markups"


def reply(db: Session, m: Markup, user: User, action: str, text: str = "") -> Markup:
    text = (text or "").strip()
    if action not in ACTIONS:
        raise VersioningError(422, "不支援的動作")
    if len(text) > 2000:
        raise VersioningError(422, "回覆太長（最多 2000 字）")
    if action == "comment":
        if not text:
            raise VersioningError(422, "請填寫回覆內容")
    elif action == "answered":
        if not _answerer(db, m, user):
            raise VersioningError(403, "只有送審人或工程師可以標「已修改」")
        if m.status != MarkupStatus.open:
            raise VersioningError(409, "只有「待處理」的標註可以標「已修改」")
        m.status = MarkupStatus.answered
    elif action in ("closed", "rejected"):
        if not _closer(db, m, user):
            raise VersioningError(403, "只有標註的人、審核人或管理員可以結案")
        if m.status not in UNRESOLVED:
            raise VersioningError(409, "標註已經結案")
        if action == "rejected" and not text:
            raise VersioningError(422, "不採納時請填寫原因")
        m.status = MarkupStatus.closed if action == "closed" else MarkupStatus.rejected
        m.closed_by_id = user.id
        m.closed_at = utcnow()
    else:  # reopened
        if not _closer(db, m, user):
            raise VersioningError(403, "只有標註的人、審核人或管理員可以重新開啟")
        if m.status in UNRESOLVED:
            raise VersioningError(409, "標註還沒結案")
        req = _review(db, m.review_id)
        if req and req.status not in (ReviewStatus.in_progress, ReviewStatus.returned):
            raise VersioningError(409, "審核單已經結束，不能重新開啟")
        m.status = MarkupStatus.open
        m.closed_by_id = None
        m.closed_at = None
    m.replies.append(MarkupReply(author_id=user.id, text=text, action=action))
    db.flush()
    audit.log(db, user, "markup_reply", "document", m.document_id, markup=m.id, op=action, text=text[:100] or None)

    req = _review(db, m.review_id)
    doc = m.document
    head = f"{doc.full_number} {where(m)}標註"
    if action == "answered":
        notify(db, [m.author], f"審查意見已修改：{doc.full_number}",
               f"{user.display_name} 把你的意見「{m.comment[:60]}」標為已修改" + (f"：{text}" if text else "") + "，請確認後結案。",
               _link(m), exclude=user)
    elif action in ("closed", "rejected"):
        label = "已結案" if action == "closed" else "不採納"
        targets = [req.submitted_by] if req else []
        notify(db, targets, f"審查意見{label}：{doc.full_number}",
               f"{user.display_name} 把{head}「{m.comment[:60]}」標為{label}" + (f"：{text}" if text else "") + "。",
               _link(m), exclude=user)
    elif action == "comment":
        targets = [m.author] + ([req.submitted_by] if req else [])
        notify(db, targets, f"審查意見有新回覆：{doc.full_number}", f"{user.display_name}：{text}", _link(m), exclude=user)
    return m


# ---------------------------------------------------------------- 查詢


def load(db: Session, markup_id: int) -> Markup:
    m = db.scalar(
        select(Markup)
        .where(Markup.id == markup_id)
        .options(selectinload(Markup.replies).selectinload(MarkupReply.author))
    )
    if not m:
        raise VersioningError(404, "找不到標註")
    return m


def _query():
    return select(Markup).options(
        selectinload(Markup.replies).selectinload(MarkupReply.author),
        selectinload(Markup.author),
        selectinload(Markup.closed_by),
        selectinload(Markup.version),
        selectinload(Markup.document),
    )


def list_for_document(db: Session, doc: Document, version_id: int | None = None, status: str | None = None) -> list[Markup]:
    stmt = _query().where(Markup.document_id == doc.id)
    if version_id is not None:
        stmt = stmt.where(Markup.version_id == version_id)
    if status == "unresolved":
        stmt = stmt.where(Markup.status.in_(UNRESOLVED))
    elif status:
        stmt = stmt.where(Markup.status == status)
    return list(db.scalars(stmt.order_by(Markup.id)).all())


def list_for_review(db: Session, req: ReviewRequest) -> list[Markup]:
    return list(db.scalars(_query().where(Markup.review_id == req.id).order_by(Markup.document_id, Markup.id)).all())


def unresolved_count(db: Session, review_id: int) -> int:
    db.flush()
    return db.scalar(
        select(func.count(Markup.id)).where(Markup.review_id == review_id, Markup.status.in_(UNRESOLVED))
    ) or 0


def unresolved_counts(db: Session, review_ids: list[int]) -> dict[int, int]:
    if not review_ids:
        return {}
    rows = db.execute(
        select(Markup.review_id, func.count(Markup.id))
        .where(Markup.review_id.in_(review_ids), Markup.status.in_(UNRESOLVED))
        .group_by(Markup.review_id)
    ).all()
    return {rid: n for rid, n in rows}


def counts(items: list[Markup]) -> dict:
    out = {s.value: 0 for s in MarkupStatus}
    for m in items:
        out[m.status.value] += 1
    out["unresolved"] = out["open"] + out["answered"]
    out["total"] = len(items)
    return out


def approval_check(db: Session, req: ReviewRequest) -> tuple[int, bool]:
    """回傳（未結案數, 是否擋住核准）。"""
    n = unresolved_count(db, req.id)
    return n, bool(n) and get_config(db)["block_approval"]


def _user(u: User | None) -> dict | None:
    return {"id": u.id, "username": u.username, "display_name": u.display_name} if u else None


def out(db: Session, m: Markup, user: User, cache: dict | None = None) -> dict:
    cache = {} if cache is None else cache
    closer = _closer(db, m, user, cache)
    req = _review(db, m.review_id)
    review_open = req is None or req.status in (ReviewStatus.in_progress, ReviewStatus.returned)
    return {
        "id": m.id,
        "document_id": m.document_id,
        "document_number": m.document.full_number,
        "document_title": m.document.title,
        "version": {"id": m.version.id, "label": m.version.label},
        "review_id": m.review_id,
        "page": m.page,
        "where": where(m),
        "kind": m.kind,
        "geometry": m.geometry,
        "color": m.color,
        "comment": m.comment,
        "status": m.status.value,
        "author": _user(m.author),
        "closed_by": _user(m.closed_by),
        "closed_at": m.closed_at,
        "created_at": m.created_at,
        "updated_at": m.updated_at,
        "replies": [
            {"id": r.id, "author": _user(r.author), "text": r.text, "action": r.action, "created_at": r.created_at}
            for r in m.replies
        ],
        "can_edit": m.author_id == user.id and m.status == MarkupStatus.open,
        "can_delete": (m.author_id == user.id or user.role == Role.admin) and not m.replies,
        "can_answer": m.status == MarkupStatus.open and _answerer(db, m, user),
        "can_close": m.status in UNRESOLVED and closer,
        "can_reopen": m.status not in UNRESOLVED and closer and review_open,
    }


def can_add(db: Session, doc: Document, user: User, req: ReviewRequest | None) -> bool:
    if _editor(user):
        return True
    if req is None:
        req = auto_review(db, doc, user)
    return bool(req and req.status in (ReviewStatus.in_progress, ReviewStatus.returned) and is_reviewer(db, req, user))


def export_excel(db: Session, req: ReviewRequest) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "審查意見"
    ws.append([f"{req.number} {req.title}　審查意見清單"])
    ws["A1"].font = Font(bold=True, size=13)
    headers = ["#", "文件編號", "品名", "標在版本", "位置", "意見", "提出人", "提出時間", "狀態", "回覆紀錄", "結案人", "結案時間"]
    ws.append(headers)
    for c in ws[2]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor=pdf_brand.XLSX_HEAD_DARK)
    tz = watermark._now().tzinfo

    def t(d):
        return d.astimezone(tz).strftime("%Y-%m-%d %H:%M") if d else ""

    action_label = {"comment": "回覆", "answered": "已修改", "closed": "結案", "rejected": "不採納", "reopened": "重新開啟"}
    for n, m in enumerate(list_for_review(db, req), 1):
        log = "\n".join(
            f"{t(r.created_at)} {r.author.display_name}［{action_label.get(r.action, r.action)}］{r.text}" for r in m.replies
        )
        ws.append([n, m.document.full_number, m.document.title, m.version.label, where(m), m.comment,
                   m.author.display_name, t(m.created_at), STATUS_LABEL[m.status.value], log,
                   m.closed_by.display_name if m.closed_by else "", t(m.closed_at)])
    for col, w in zip("ABCDEFGHIJKL", [5, 18, 18, 10, 12, 50, 12, 17, 9, 50, 12, 17]):
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows(min_row=3):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

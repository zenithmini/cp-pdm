"""看圖問答（P107）：選頁或框選範圍，轉成圖片交給 AI。座標沿用圖面標註的頁面比例（0～1）。"""

from __future__ import annotations

import io

from PIL import Image, ImageDraw
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import Document, DocumentVersion, User, number_with_revision
from app.services import markups, permissions, visual_compare, watermark
from app.services.ai import policy
from app.services.versioning import VersioningError
from app.storage import get_storage

MAX_IMAGES = 4
DPI = 300
LONG_SIDE = 2400  # 送給 AI 的長邊上限（像素）
MIN_BOX = 0.01  # 框選至少占頁面 1%


def fail(status: int, msg: str):
    raise VersioningError(status, msg)


def _version(db: Session, vid: int) -> DocumentVersion:
    v = db.scalar(select(DocumentVersion).where(DocumentVersion.id == vid).options(selectinload(DocumentVersion.document)))
    if not v:
        fail(404, "找不到這個版本")
    return v


def clean(db: Session, user: User, images: list[dict]) -> list[dict]:
    if not images:
        return []
    if len(images) > MAX_IMAGES:
        fail(422, f"一次最多 {MAX_IMAGES} 頁或 {MAX_IMAGES} 個範圍")
    if not permissions.can(user, "documents"):
        fail(403, "你的職務沒有「圖面與文件」的查看權限")
    out = []
    for x in images:
        v = _version(db, int(x.get("version_id") or 0))
        page = x.get("page")
        if not isinstance(page, int) or not 0 <= page < len(markups.pages(db, v)["pages"]):
            fail(422, "沒有這一頁")
        out.append({"version_id": v.id, "document_id": v.document_id, "page": page, "box": clean_box(x.get("box"))})
    return out


def clean_box(box) -> list[float] | None:
    if not box:
        return None
    if not isinstance(box, list) or len(box) != 4 or any(isinstance(n, bool) or not isinstance(n, (int, float)) for n in box):
        fail(422, "框選範圍不正確")
    x0, x1 = sorted((min(1.0, max(0.0, float(box[0]))), min(1.0, max(0.0, float(box[2])))))
    y0, y1 = sorted((min(1.0, max(0.0, float(box[1]))), min(1.0, max(0.0, float(box[3])))))
    if x1 - x0 < MIN_BOX or y1 - y0 < MIN_BOX:
        fail(422, "框選範圍太小")
    return [round(n, 5) for n in (x0, y0, x1, y1)]


def render(db: Session, v: DocumentVersion, page: int, box: list[float] | None, long_side: int = LONG_SIDE) -> bytes:
    """整頁或框選範圍的 PNG。框選從原檔以 300 DPI 重新轉圖，不是把縮圖放大。"""
    try:
        fo, name, _ = visual_compare.source_of(db, v)
        src = visual_compare.Source(get_storage().read_bytes(fo.storage_key), name)
    except visual_compare.CompareError as e:
        fail(422, str(e).replace("可比對", "可提問"))
    try:
        if not 0 <= page < src.count:
            fail(404, "沒有這一頁")
        x0, y0, x1, y1 = box or (0, 0, 1, 1)
        w, h = src.size(page)
        scale = min(DPI / 72, long_side / max(w * (x1 - x0), h * (y1 - y0)))
        if src.pdf is not None:
            img = src.pdf[page].render(scale=scale, crop=(w * x0, h * (1 - y1), w * (1 - x1), h * y0)).to_pil().convert("RGB")
        else:
            full = src.image
            img = full.crop((round(full.width * x0), round(full.height * y0), round(full.width * x1), round(full.height * y1)))
            if max(img.size) > long_side:
                img.thumbnail((long_side, long_side), Image.LANCZOS)
    finally:
        src.close()
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def shown(db: Session, user: User, v: DocumentVersion, page: int, box: list[float] | None, long_side: int = LONG_SIDE) -> bytes:
    """給人看的圖（對話縮圖、簡報截圖）：浮水印開啟時在圖片下方加一列說明，不蓋到內容。"""
    png = render(db, v, page, box, long_side)
    if not watermark.get(db)["enabled"]:
        return png
    img = Image.open(io.BytesIO(png)).convert("RGB")
    band = max(18, img.width // 45)
    out_ = Image.new("RGB", (img.width, img.height + band), (0x33, 0x33, 0x33))
    out_.paste(img, (0, 0))
    text = f"截圖・非正式圖面｜{v.document.doc_number or ''} {v.label}｜{user.display_name} {watermark._now():%Y-%m-%d %H:%M}"
    ImageDraw.Draw(out_).text((band // 3, img.height + band // 6), text, fill="white", font=visual_compare._font(int(band * 0.6)))
    buf = io.BytesIO()
    out_.save(buf, format="PNG")
    return buf.getvalue()


def label(v: DocumentVersion, page: int, box) -> str:
    return f"{number_with_revision(v.document, v.revision)} {v.document.title} 第 {page + 1} 頁{'（框選範圍）' if box else ''}"


def parts(db: Session, user: User, images: list[dict]) -> tuple[list[dict], set[str]]:
    """交給 AI 的圖片與說明，以及用到的資料類別。"""
    out, classes = [], set()
    if images and not permissions.can(user, "documents"):
        fail(403, "你的職務沒有「圖面與文件」的查看權限")
    for i, x in enumerate(images, 1):
        v = _version(db, x["version_id"])
        classes.add(policy.doc_class(v.document))
        name = label(v, x["page"], x["box"])
        out.append({"kind": "text", "text": f"圖 {i}：{name}"})
        out.append({"kind": "image", "data": render(db, v, x["page"], x["box"]), "name": f"圖{i} {name}.png"})
    if out:
        out.append({"kind": "text", "text": "請依圖面內容回答；看不清楚的尺寸、公差與符號請直接說明看不清楚。"})
    return out, classes


def out(db: Session, images: list[dict]) -> list[dict]:
    if not images:
        return []
    vs = {v.id: v for v in db.scalars(select(DocumentVersion).where(DocumentVersion.id.in_({x["version_id"] for x in images}))
                                      .options(selectinload(DocumentVersion.document).selectinload(Document.versions)))}
    res = []
    for x in images:
        v = vs.get(x["version_id"])
        if not v:
            continue
        box = ",".join(str(n) for n in x["box"]) if x["box"] else ""
        res.append({**x, "label": label(v, x["page"], x["box"]), "link": f"/documents/{v.document_id}?version={v.id}&page={x['page'] + 1}",
                    "url": f"/api/ai/chat/page-image?version_id={v.id}&page={x['page']}" + (f"&box={box}" if box else ""),
                    "outdated": bool(v.document.versions) and v.document.versions[-1].id != v.id})
    return res

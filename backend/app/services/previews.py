"""產生縮圖。

- 圖片：Pillow 縮圖
- PDF：pypdfium2 轉第一頁
- STEP / STL / glTF：在瀏覽器即時顯示 3D，不產生伺服器端縮圖
- DWG、SolidWorks、Inventor 原檔：P4 由轉檔 Worker / Windows CAD Worker 處理
"""

import io
import logging
from pathlib import PurePath

from app.db import SessionLocal
from app.models import FileObject
from app.storage import get_storage

log = logging.getLogger(__name__)

THUMB_SIZE = 320
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp"}


def _image_thumb(data: bytes) -> bytes:
    from PIL import Image

    img = Image.open(io.BytesIO(data))
    img.thumbnail((THUMB_SIZE, THUMB_SIZE))
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGBA")
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def _pdf_thumb(data: bytes) -> bytes:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(data)
    try:
        page = pdf[0]
        scale = THUMB_SIZE / max(page.get_width(), page.get_height())
        img = page.render(scale=scale).to_pil()
    finally:
        pdf.close()
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def generate_thumbnail(file_id: int, filename: str) -> str:
    """產生縮圖並更新 preview_status，回傳最後狀態。"""
    ext = PurePath(filename).suffix.lower()
    with SessionLocal() as db:
        fo = db.get(FileObject, file_id)
        if not fo or fo.preview_status != "pending":
            return fo.preview_status if fo else "missing"
        try:
            storage = get_storage()
            if ext in IMAGE_EXT:
                thumb = _image_thumb(storage.read_bytes(fo.storage_key))
            elif ext == ".pdf":
                thumb = _pdf_thumb(storage.read_bytes(fo.storage_key))
            else:
                fo.preview_status = "none"
                db.commit()
                return fo.preview_status
            key = f"thumbnails/{fo.sha256}.png"
            storage.put_bytes(key, thumb, "image/png")
            fo.thumbnail_key = key
            fo.preview_status = "done"
        except Exception:
            log.exception("thumbnail failed for file %s", file_id)
            fo.preview_status = "failed"
        db.commit()
        return fo.preview_status

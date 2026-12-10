"""圖面版本比對（P15）：兩個版次逐頁轉成圖片、自動對位後疊圖，標出新增與刪除的線條。

- 來源：PDF 原檔、CAD Worker 轉出的 PDF，或圖檔（png、jpg、tif，視為單頁）
- 對位：只修正平移（FFT 相位相關），不處理旋轉與縮放
- 結果依兩個檔案的 sha256 快取在 storage 的 compare/ 底下，同一對檔案只算一次
"""

import io
import json
import logging
from collections import deque
from datetime import datetime
from pathlib import PurePath

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy.orm import Session

from app.models import ChangeNoticeItem, Document, DocumentVersion, User
from app.services import content, watermark
from app.storage import get_storage

log = logging.getLogger("pdm.compare")

ALGO = "v1"
MAX_PAGES = 30
MAX_DPI = 200
LONG_SIDE = 3000  # 轉圖時長邊約略的像素數
INK = 160  # 灰階低於這個值算「有線條」
CELL = 24  # 變更區域的格子大小（px）
CELL_MIN = 3  # 一格至少幾個差異像素才算
REGION_MIN = 20  # 一個區域至少幾個差異像素才列出
MAX_REGIONS = 50
MAX_SHIFT = 0.02  # 對位最多修正頁寬的 2%
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"}

# 疊圖配色：藍橘一組（色盲也分得出來），兩版都有的線條淡灰
ADDED = (0x25, 0x7D, 0xE0)
REMOVED = (0xF4, 0x72, 0x30)
COMMON = (0xB4, 0xB4, 0xB4)


class CompareError(Exception):
    pass


# ---------------------------------------------------------------- 比對對象


def default_base(doc: Document, v: DocumentVersion) -> DocumentVersion | None:
    """預設的舊版：這版之前最新的發行版；沒有發行版時用前一個版本。"""
    prev = [x for x in doc.versions if x.id < v.id]
    released = [x for x in prev if x.released_at]
    if released:
        return released[-1]
    return prev[-1] if prev else None


def ecn_base(item: ChangeNoticeItem) -> DocumentVersion | None:
    """ECN 品項的舊版：品項只記版次，取該版次最後一個已發行的版本；找不到時用新版的預設舊版。"""
    doc = item.document
    limit = item.to_version_id or 10**12
    same = [v for v in doc.versions if v.revision == item.from_revision and v.released_at and v.id < limit]
    if same:
        return same[-1]
    if item.to_version is not None:
        return default_base(doc, item.to_version)
    return doc.latest_released_version


# ---------------------------------------------------------------- 來源與轉圖


class Source:
    """一個版本可比對的內容：PDF 或單張圖檔。尺寸以 PDF 點（1/72 英吋）表示。"""

    def __init__(self, data: bytes, name: str):
        self.name = name
        self.ext = PurePath(name).suffix.lower()
        if self.ext == ".pdf":
            import pypdfium2 as pdfium

            try:
                self.pdf = pdfium.PdfDocument(data)
            except Exception as e:  # noqa: BLE001
                raise CompareError(f"無法開啟 PDF：{name}") from e
            self.image = None
            self.count = len(self.pdf)
        else:
            try:
                img = Image.open(io.BytesIO(data))
                img.load()
            except Exception as e:  # noqa: BLE001
                raise CompareError(f"無法開啟圖檔：{name}") from e
            self.pdf = None
            self.image = img.convert("L")
            self.count = 1

    def size(self, i: int) -> tuple[float, float]:
        if self.pdf is not None:
            return self.pdf[i].get_size()
        w, h = self.image.size
        return w * 72 / MAX_DPI, h * 72 / MAX_DPI  # 圖檔當成 MAX_DPI 掃描

    def render(self, i: int, scale: float) -> np.ndarray:
        if self.pdf is not None:
            img = self.pdf[i].render(scale=scale).to_pil().convert("L")
        else:
            w, h = self.size(i)
            img = self.image.resize((max(1, round(w * scale)), max(1, round(h * scale))))
        return np.asarray(img, dtype=np.uint8)

    def close(self):
        if self.pdf is not None:
            self.pdf.close()


def source_of(db: Session, v: DocumentVersion) -> tuple:
    """回傳（FileObject, 檔名, 來源種類 original／rendition）。沒有可比對的來源時丟 CompareError。"""
    if PurePath(v.filename).suffix.lower() in IMAGE_EXTS:
        return v.file, v.filename, "original"
    src = content.source_of(db, v)
    if not src or PurePath(src[1]).suffix.lower() != ".pdf":
        raise CompareError(f"{v.label} 版沒有可比對的 PDF（CAD 檔需先由 CAD Worker 轉出 PDF）")
    fo, name = src
    return fo, name, "original" if fo.id == v.file_id else "rendition"


# ---------------------------------------------------------------- 影像處理


def _dilate(m: np.ndarray) -> np.ndarray:
    """3×3 擴張（1px），讓反鋸齒造成的細微差異不算變更。"""
    out = m.copy()
    out[1:, :] |= m[:-1, :]
    out[:-1, :] |= m[1:, :]
    tmp = out.copy()
    out[:, 1:] |= tmp[:, :-1]
    out[:, :-1] |= tmp[:, 1:]
    return out


def _pad(a: np.ndarray, h: int, w: int) -> np.ndarray:
    out = np.full((h, w), 255, dtype=np.uint8)
    out[: a.shape[0], : a.shape[1]] = a
    return out


def _shift(a: np.ndarray, dy: int, dx: int) -> np.ndarray:
    """把影像平移 (dy, dx)，空出來的地方補白。"""
    out = np.full_like(a, 255)
    h, w = a.shape
    ys, yd = (slice(0, h - dy), slice(dy, h)) if dy >= 0 else (slice(-dy, h), slice(0, h + dy))
    xs, xd = (slice(0, w - dx), slice(dx, w)) if dx >= 0 else (slice(-dx, w), slice(0, w + dx))
    out[yd, xd] = a[ys, xs]
    return out


def estimate_shift(a: np.ndarray, b: np.ndarray) -> tuple[int, int]:
    """相位相關估算 b 要平移多少才對齊 a；超過頁寬 2% 視為無法對位，回傳 (0, 0)。"""
    fa = np.fft.rfft2((a < INK).astype(np.float32))
    fb = np.fft.rfft2((b < INK).astype(np.float32))
    r = fa * np.conj(fb)
    r /= np.abs(r) + 1e-9
    corr = np.fft.irfft2(r, s=a.shape)
    dy, dx = np.unravel_index(int(np.argmax(corr)), corr.shape)
    h, w = a.shape
    dy = dy - h if dy > h // 2 else dy
    dx = dx - w if dx > w // 2 else dx
    limit = MAX_SHIFT * max(h, w)
    if abs(dy) > limit or abs(dx) > limit:
        return 0, 0
    return int(dy), int(dx)


def regions(added: np.ndarray, removed: np.ndarray) -> list[dict]:
    """把差異切成格子，相鄰（含隔一格）的格子合併成區域。座標以頁面比例（0～1）表示。"""
    h, w = added.shape
    gh, gw = -(-h // CELL), -(-w // CELL)

    def grid(m):
        p = np.zeros((gh * CELL, gw * CELL), dtype=np.int32)
        p[:h, :w] = m
        return p.reshape(gh, CELL, gw, CELL).sum(axis=(1, 3))

    ga, gr = grid(added), grid(removed)
    hot = (ga + gr) >= CELL_MIN
    seen = np.zeros_like(hot)
    out = []
    for y0, x0 in zip(*np.nonzero(hot)):
        if seen[y0, x0]:
            continue
        q = deque([(y0, x0)])
        seen[y0, x0] = True
        cells = []
        while q:
            y, x = q.popleft()
            cells.append((y, x))
            for ny in range(max(0, y - 2), min(gh, y + 3)):
                for nx in range(max(0, x - 2), min(gw, x + 3)):
                    if hot[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        q.append((ny, nx))
        ys = [c[0] for c in cells]
        xs = [c[1] for c in cells]
        n_add = int(sum(ga[c] for c in cells))
        n_rem = int(sum(gr[c] for c in cells))
        if n_add + n_rem < REGION_MIN:
            continue
        x1, y1 = min(xs) * CELL, min(ys) * CELL
        x2, y2 = min(w, (max(xs) + 1) * CELL), min(h, (max(ys) + 1) * CELL)
        kind = "added" if n_rem == 0 else "removed" if n_add == 0 else "changed"
        out.append(
            {
                "x": float(round(x1 / w, 4)),
                "y": float(round(y1 / h, 4)),
                "w": float(round((x2 - x1) / w, 4)),
                "h": float(round((y2 - y1) / h, 4)),
                "kind": kind,
                "pixels": n_add + n_rem,
            }
        )
    out.sort(key=lambda r: -r["w"] * r["h"])
    return out[:MAX_REGIONS]


def _png(arr: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format="PNG", optimize=False)
    return buf.getvalue()


def overlay(a: np.ndarray | None, b: np.ndarray | None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """回傳（疊圖 RGB, 新增遮罩, 刪除遮罩）。只有一邊有這頁時，整頁都算新增或刪除。"""
    ref = a if a is not None else b
    ink_a = (a < INK) if a is not None else np.zeros(ref.shape, bool)
    ink_b = (b < INK) if b is not None else np.zeros(ref.shape, bool)
    added = ink_b & ~_dilate(ink_a)
    removed = ink_a & ~_dilate(ink_b)
    img = np.full(ref.shape + (3,), 255, dtype=np.uint8)
    img[ink_a | ink_b] = COMMON
    # 有顏色的線條加粗 1px，縮小檢視時也看得到
    img[_dilate(removed) & ~ink_b] = REMOVED
    img[_dilate(added)] = ADDED
    img[removed] = REMOVED
    return img, added, removed


# ---------------------------------------------------------------- 比對與快取


def _prefix(sha_a: str, sha_b: str) -> str:
    return f"compare/{sha_a}_{sha_b}_{ALGO}"


def compute(data_a: bytes, name_a: str, data_b: bytes, name_b: str, prefix: str) -> dict:
    """比對兩個來源，每頁存三張 PNG（overlay、a、b）到 storage，回傳 meta。"""
    st = get_storage()
    sa, sb = Source(data_a, name_a), Source(data_b, name_b)
    try:
        total = max(sa.count, sb.count)
        pages = []
        for i in range(min(total, MAX_PAGES)):
            has_a, has_b = i < sa.count, i < sb.count
            dims = [d for s, ok in ((sa, has_a), (sb, has_b)) if ok for d in s.size(i)]
            scale = min(MAX_DPI / 72, LONG_SIDE / max(dims))
            a = sa.render(i, scale) if has_a else None
            b = sb.render(i, scale) if has_b else None
            shift = (0, 0)
            if a is not None and b is not None:
                h, w = max(a.shape[0], b.shape[0]), max(a.shape[1], b.shape[1])
                a, b = _pad(a, h, w), _pad(b, h, w)
                shift = estimate_shift(a, b)
                if shift != (0, 0):
                    b = _shift(b, *shift)
            img, added, removed = overlay(a, b)
            regs = regions(added, removed) if a is not None and b is not None else []
            status = "only_a" if b is None else "only_b" if a is None else ("changed" if regs else "same")
            h, w = img.shape[:2]
            st.put_bytes(f"{prefix}/p{i}_overlay.png", _png(img), "image/png")
            blank = np.full((h, w), 255, dtype=np.uint8)
            st.put_bytes(f"{prefix}/p{i}_a.png", _png(a if a is not None else blank), "image/png")
            st.put_bytes(f"{prefix}/p{i}_b.png", _png(b if b is not None else blank), "image/png")
            pages.append({"index": i, "status": status, "width": w, "height": h, "shift": {"dx": shift[1], "dy": shift[0]}, "regions": regs})
        meta = {"algo": ALGO, "pages_a": sa.count, "pages_b": sb.count, "truncated": total > MAX_PAGES, "pages": pages}
    finally:
        sa.close()
        sb.close()
    st.put_bytes(f"{prefix}/meta.json", json.dumps(meta).encode(), "application/json")
    return meta


def compare(db: Session, va: DocumentVersion, vb: DocumentVersion) -> dict:
    """比對兩個版本（va 舊、vb 新）。結果依兩個檔案的 sha256 快取，第二次起直接讀快取。"""
    fa, name_a, kind_a = source_of(db, va)
    fb, name_b, kind_b = source_of(db, vb)
    prefix = _prefix(fa.sha256, fb.sha256)
    st = get_storage()
    meta = None
    if st.exists(f"{prefix}/meta.json"):
        try:
            meta = json.loads(st.read_bytes(f"{prefix}/meta.json"))
        except (ValueError, OSError):
            meta = None
    if meta is None:
        meta = compute(st.read_bytes(fa.storage_key), name_a, st.read_bytes(fb.storage_key), name_b, prefix)
    return {**meta, "sources": {"a": {"name": name_a, "kind": kind_a}, "b": {"name": name_b, "kind": kind_b}}}


def page_png(db: Session, va: DocumentVersion, vb: DocumentVersion, page: int, mode: str) -> bytes:
    fa, _, _ = source_of(db, va)
    fb, _, _ = source_of(db, vb)
    key = f"{_prefix(fa.sha256, fb.sha256)}/p{page}_{mode}.png"
    st = get_storage()
    if not st.exists(key):
        compare(db, va, vb)
        if not st.exists(key):
            raise CompareError("沒有這一頁")
    return st.read_bytes(key)


# ---------------------------------------------------------------- 說明列


def _font(size: int):
    path = watermark.font_path()
    if path:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            log.warning("無法載入字型 %s", path)
    return ImageFont.load_default()


def stamp(png: bytes, text: str) -> bytes:
    """在圖片下緣加一條說明列（標示用途、版次、使用者與時間）。"""
    img = Image.open(io.BytesIO(png)).convert("RGB")
    w, h = img.size
    band = max(28, h // 60)
    out = Image.new("RGB", (w, h + band), "white")
    out.paste(img, (0, 0))
    draw = ImageDraw.Draw(out)
    draw.rectangle([0, h, w, h + band], fill=(0x33, 0x33, 0x33))
    draw.text((band // 3, h + band // 6), text, fill="white", font=_font(int(band * 0.6)))
    buf = io.BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue()


def stamp_text(doc: Document, va: DocumentVersion, vb: DocumentVersion, user: User, now: datetime) -> str:
    return f"版本比對用・非正式圖面｜{doc.doc_number} {va.label}→{vb.label}｜{user.display_name} {now:%Y-%m-%d %H:%M}"

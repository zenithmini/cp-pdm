"""圖面浮水印與下載權限（P13）。

- 預覽、下載、打包的 PDF 依版本狀態蓋浮水印（中央斜印＋每頁頁尾），內容由管理員在「浮水印設定」自訂
- 工程師與管理員可以下載無浮水印的原檔；檢視者只能拿有浮水印的 PDF
"""

import io
import logging
import math
import re
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path, PurePath
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy.orm import Session

from app.config import get_settings as app_settings
from app.models import Document, DocState, DocumentVersion, Role, SystemSetting, User
from app.services import audit
from app.services.versioning import VersioningError

log = logging.getLogger("pdm.watermark")

KEY = "watermark"
LABEL_KEYS = ("released", "unreleased", "superseded", "obsolete")
FIELDS = {
    "label": "版本狀態",
    "company": "公司名稱",
    "number": "文件編號",
    "title": "文件名稱",
    "revision": "版次",
    "user": "下載人姓名",
    "username": "下載人帳號",
    "date": "日期",
    "datetime": "日期時間",
}
DEFAULTS: dict = {
    "enabled": True,
    "apply": {"preview": True, "download": True, "pack": True},
    "labels": {"released": "受控文件", "unreleased": "未發行", "superseded": "舊版・僅供參考", "obsolete": "作廢"},
    "stamp": "{label}",
    "footer": "{company}｜{number} {revision} 版｜{user} {datetime} 下載｜{label}",
    "company": "",
    "opacity": 0.15,
}
FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
]
_FIELD_RE = re.compile(r"\{([^{}]*)\}")


class WatermarkError(Exception):
    pass


# ---------------------------------------------------------------- 設定


def get(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = dict(row.value) if row else {}
    out = {**DEFAULTS, **{k: v[k] for k in DEFAULTS if k in v}}
    out["apply"] = {**DEFAULTS["apply"], **(v.get("apply") or {})}
    out["labels"] = {**DEFAULTS["labels"], **(v.get("labels") or {})}
    return out


def _check_template(name: str, text: str) -> str:
    text = str(text or "").strip()
    if len(text) > 300:
        raise VersioningError(422, f"{name}太長（最多 300 字）")
    for f in _FIELD_RE.findall(text):
        if f not in FIELDS:
            raise VersioningError(422, f"{name}有不認得的欄位 {{{f}}}；可用：" + "、".join(f"{{{k}}}" for k in FIELDS))
    return text


def validate(value: dict) -> dict:
    v = {**DEFAULTS, **{k: value[k] for k in DEFAULTS if k in (value or {})}}
    apply = {**DEFAULTS["apply"], **(value.get("apply") or {})}
    labels = {**DEFAULTS["labels"], **(value.get("labels") or {})}
    try:
        opacity = float(v["opacity"])
    except (TypeError, ValueError):
        raise VersioningError(422, "透明度必須是數字")
    if not 0.05 <= opacity <= 0.5:
        raise VersioningError(422, "透明度必須在 0.05～0.5 之間")
    return {
        "enabled": bool(v["enabled"]),
        "apply": {k: bool(apply[k]) for k in DEFAULTS["apply"]},
        "labels": {k: _check_template("狀態文字", labels[k]) or DEFAULTS["labels"][k] for k in LABEL_KEYS},
        "stamp": _check_template("斜印文字", v["stamp"]),
        "footer": _check_template("頁尾文字", v["footer"]),
        "company": str(v["company"] or "").strip()[:100],
        "opacity": round(opacity, 2),
    }


def save(db: Session, value: dict, user: User) -> dict:
    v = validate(value)
    row = db.get(SystemSetting, KEY) or SystemSetting(key=KEY)
    row.value = v
    row.updated_by_id = user.id
    db.add(row)
    audit.log(db, user, "watermark_settings", "system", None, enabled=v["enabled"], **{f"apply_{k}": b for k, b in v["apply"].items()})
    db.flush()
    return v


# ---------------------------------------------------------------- 權限與狀態


def can_download_original(user: User) -> bool:
    return user.role in (Role.admin, Role.engineer)


def state_of(doc: Document, v: DocumentVersion) -> str:
    if doc.state == DocState.obsolete:
        return "obsolete"
    if v.released_at is None:
        return "unreleased"
    latest = doc.latest_released_version
    return "released" if latest and latest.id == v.id else "superseded"


def label_for(db_or_cfg, doc: Document, v: DocumentVersion) -> str:
    cfg = db_or_cfg if isinstance(db_or_cfg, dict) else get(db_or_cfg)
    return cfg["labels"][state_of(doc, v)]


def _now() -> datetime:
    try:
        tz = ZoneInfo(app_settings().timezone)
    except (ZoneInfoNotFoundError, ValueError):
        tz = timezone(timedelta(hours=8))
    return datetime.now(tz)


def context(cfg: dict, doc: Document, v: DocumentVersion, user: User, now: datetime | None = None) -> dict:
    now = now or _now()
    return {
        "label": cfg["labels"][state_of(doc, v)],
        "company": cfg["company"],
        "number": v.full_number,
        "title": doc.title,
        "revision": v.revision,
        "user": user.display_name or user.username,
        "username": user.username,
        "date": now.strftime("%Y-%m-%d"),
        "datetime": now.strftime("%Y-%m-%d %H:%M"),
    }


def render_text(template: str, ctx: dict) -> str:
    text = _FIELD_RE.sub(lambda m: str(ctx.get(m.group(1), "")), template or "")
    # 欄位空白時（例如沒填公司名稱）清掉多餘的分隔符號
    text = re.sub(r"(\s*｜\s*)+", "｜", text).strip("｜ ").strip()
    return re.sub(r"\s{2,}", " ", text)


def is_pdf(filename: str, data_head: bytes = b"") -> bool:
    return PurePath(filename).suffix.lower() == ".pdf" or data_head.startswith(b"%PDF")


# ---------------------------------------------------------------- 蓋印


def font_path() -> str | None:
    p = app_settings().watermark_font
    if p:
        return p if Path(p).is_file() else None
    return next((c for c in FONT_CANDIDATES if Path(c).is_file()), None)


@lru_cache(maxsize=4)
def _font_name(path: str | None) -> str:
    from reportlab.pdfbase import pdfmetrics

    if path:
        from reportlab.pdfbase.ttfonts import TTFont

        try:
            pdfmetrics.registerFont(TTFont("PDMWatermark", path, subfontIndex=0))
            return "PDMWatermark"
        except Exception:  # noqa: BLE001
            log.exception("無法載入浮水印字型 %s，改用內建字型", path)
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont

    pdfmetrics.registerFont(UnicodeCIDFont("MSung-Light"))
    return "MSung-Light"


def _overlay(width: float, height: float, stamp: str, footer: str, opacity: float):
    from pypdf import PdfReader
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfgen import canvas

    font = _font_name(font_path())
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(width, height))
    short = min(width, height)
    if stamp:
        c.saveState()
        c.setFillColorRGB(0.85, 0.1, 0.1, alpha=opacity)
        diag = math.hypot(width, height)
        size = min(short * 0.16, diag * 0.75 / max(1.0, pdfmetrics.stringWidth(stamp, font, 1)))
        c.setFont(font, size)
        c.translate(width / 2, height / 2)
        c.rotate(math.degrees(math.atan2(height, width)))
        c.drawCentredString(0, -size / 3, stamp)
        c.restoreState()
    if footer:
        size = max(6.0, min(9.0, short / 70))
        while size > 4 and pdfmetrics.stringWidth(footer, font, size) > width - 24:
            size -= 0.5
        c.setFont(font, size)
        c.setFillColorRGB(0.35, 0.35, 0.35, alpha=min(1.0, opacity * 4 + 0.2))
        c.drawCentredString(width / 2, 8, footer)
    c.showPage()
    c.save()
    return PdfReader(io.BytesIO(buf.getvalue())).pages[0]


def merge_overlay(page, make_overlay, cache: dict | None = None) -> None:
    """把 make_overlay(檢視寬, 檢視高) 產生的圖層疊到頁面上；依頁面旋轉與 mediabox 偏移換算座標，讓圖層在檢視時是正的。"""
    from pypdf import Transformation

    box = page.mediabox
    rot = (page.get("/Rotate") or 0) % 360
    w, h = float(box.width), float(box.height)
    vw, vh = (h, w) if rot in (90, 270) else (w, h)
    key = (round(vw, 1), round(vh, 1))
    if cache is None:
        ov = make_overlay(vw, vh)
    else:
        if key not in cache:
            cache[key] = make_overlay(vw, vh)
        ov = cache[key]
    t = Transformation()
    if rot == 90:
        t = t.rotate(90).translate(w, 0)
    elif rot == 180:
        t = t.rotate(180).translate(w, h)
    elif rot == 270:
        t = t.rotate(270).translate(0, h)
    t = t.translate(float(box.left), float(box.bottom))
    page.merge_transformed_page(ov, t)


def overlay_pdf(data: bytes, make_overlay, pages: str = "all", what: str = "浮水印", per_page: bool = False) -> bytes:
    """在 PDF 的每一頁（pages="first" 時只有第一頁）疊上圖層。加密、損壞的 PDF 丟 WatermarkError。

    per_page=True 時 make_overlay 多收一個頁碼參數 (vw, vh, i)，每頁各自產生圖層（不共用快取）。
    """
    from pypdf import PdfReader, PdfWriter
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise WatermarkError(f"PDF 有加密，無法加{what}")
        writer = PdfWriter(clone_from=reader)
        cache: dict = {}
        for i, page in enumerate(writer.pages):
            if pages == "first" and i > 0:
                break
            if per_page:
                merge_overlay(page, lambda vw, vh, i=i: make_overlay(vw, vh, i))
            else:
                merge_overlay(page, make_overlay, cache)
        out = io.BytesIO()
        writer.write(out)
        return out.getvalue()
    except WatermarkError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise WatermarkError(f"PDF 無法加{what}：{e}") from e
    except Exception as e:  # noqa: BLE001
        raise WatermarkError(f"PDF 無法加{what}：{e}") from e


def stamp_pdf(data: bytes, stamp: str, footer: str, opacity: float) -> bytes:
    """每一頁疊上浮水印圖層。加密、損壞的 PDF 丟 WatermarkError。"""
    if not stamp and not footer:
        return data
    return overlay_pdf(data, lambda vw, vh: _overlay(vw, vh, stamp, footer, opacity))


def apply_to(cfg: dict, mode: str, doc: Document, v: DocumentVersion, user: User, data: bytes) -> bytes:
    """依設定替一份 PDF 蓋浮水印；這個模式沒開時原樣回傳。"""
    if not cfg["enabled"] or not cfg["apply"].get(mode):
        return data
    ctx = context(cfg, doc, v, user)
    return stamp_pdf(data, render_text(cfg["stamp"], ctx), render_text(cfg["footer"], ctx), cfg["opacity"])


def sample(cfg: dict, user: User) -> bytes:
    """設定頁的預覽範例：一頁 A4 橫式。"""
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(842, 595))
    c.setFont(_font_name(font_path()), 14)
    c.rect(20, 20, 802, 555)
    c.drawString(40, 540, "浮水印範例 SAMPLE DRAWING")
    c.showPage()
    c.save()
    now = _now()
    ctx = {
        "label": cfg["labels"]["released"],
        "company": cfg["company"],
        "number": "RSH320AB0003",
        "title": "馬達支架",
        "revision": "03",
        "user": user.display_name or user.username,
        "username": user.username,
        "date": now.strftime("%Y-%m-%d"),
        "datetime": now.strftime("%Y-%m-%d %H:%M"),
    }
    return stamp_pdf(buf.getvalue(), render_text(cfg["stamp"], ctx) or " ", render_text(cfg["footer"], ctx), cfg["opacity"])

"""發行核准章（P24）。

文件發行時把簽核紀錄（送審人、各關簽核人、日期、代理人）存成快照；之後送出已發行版本的 PDF
（預覽、下載、BOM 打包、發圖單檔案包）時，在設定的角落疊一個紅色簽核欄章。原檔不修改。
"""

import io
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Decision,
    Document,
    DocumentVersion,
    ReviewItem,
    ReviewKind,
    ReviewRequest,
    ReviewStatus,
    StepStatus,
    SystemSetting,
    User,
)
from app.services import audit, watermark
from app.services.versioning import VersioningError

KEY = "approval_stamp"
CORNERS = {"br": "右下", "bl": "左下", "tr": "右上", "tl": "左上"}
DEFAULTS: dict = {
    "enabled": True,
    "corner": "br",
    "offset_x_mm": 10.0,
    "offset_y_mm": 65.0,
    "width_mm": 70.0,
    "pages": "first",
    "title": "核准發行",
    "submitter_label": "設計",
    "direct_release": True,
}
MM = 72 / 25.4
RED = (0.78, 0.08, 0.08)
MAX_ROWS = 8


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = dict(row.value) if row else {}
    return {**DEFAULTS, **{k: v[k] for k in DEFAULTS if k in v}}


def _num(value, name: str, lo: float, hi: float) -> float:
    try:
        n = float(value)
    except (TypeError, ValueError):
        raise VersioningError(422, f"{name}必須是數字")
    if not lo <= n <= hi:
        raise VersioningError(422, f"{name}必須在 {lo:g}～{hi:g} mm 之間")
    return round(n, 1)


def validate(value: dict) -> dict:
    value = value or {}
    v = {**DEFAULTS, **{k: value[k] for k in DEFAULTS if k in value}}
    if v["corner"] not in CORNERS:
        raise VersioningError(422, "位置必須是右下、左下、右上或左上")
    if v["pages"] not in ("first", "all"):
        raise VersioningError(422, "頁面範圍必須是第一頁或每一頁")
    title = str(v["title"] or "").strip()
    label = str(v["submitter_label"] or "").strip()
    if len(title) > 20:
        raise VersioningError(422, "章的標題最多 20 字")
    if len(label) > 10:
        raise VersioningError(422, "送審人職稱最多 10 字")
    return {
        "enabled": bool(v["enabled"]),
        "corner": v["corner"],
        "offset_x_mm": _num(v["offset_x_mm"], "水平位移", 0, 300),
        "offset_y_mm": _num(v["offset_y_mm"], "垂直位移", 0, 300),
        "width_mm": _num(v["width_mm"], "章的寬度", 40, 150),
        "pages": v["pages"],
        "title": title or DEFAULTS["title"],
        "submitter_label": label or DEFAULTS["submitter_label"],
        "direct_release": bool(v["direct_release"]),
    }


def save_config(db: Session, value: dict, user: User) -> dict:
    v = validate(value)
    row = db.get(SystemSetting, KEY) or SystemSetting(key=KEY)
    row.value = v
    row.updated_by_id = user.id
    db.add(row)
    audit.log(db, user, "approval_stamp_settings", "system", None, enabled=v["enabled"], corner=v["corner"], pages=v["pages"])
    db.flush()
    return v


# ---------------------------------------------------------------- 快照


def _local_date(dt: datetime | None) -> str:
    if dt is None:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(watermark._now().tzinfo).strftime("%Y-%m-%d")


def _name(u: User | None) -> str:
    return (u.display_name or u.username) if u else ""


def from_review(cfg: dict, req: ReviewRequest, v: DocumentVersion) -> dict:
    rows = [{"role": cfg["submitter_label"], "name": _name(req.submitted_by), "date": _local_date(req.created_at), "proxy": None}]
    for step in req.steps:
        if step.status != StepStatus.approved:
            continue
        for d in step.decisions:
            if d.round != step.round or d.decision != Decision.approve:
                continue
            principal = d.on_behalf_of or d.user
            rows.append(
                {
                    "role": step.name,
                    "name": _name(principal),
                    "date": _local_date(d.decided_at),
                    "proxy": _name(d.user) if d.on_behalf_of_id else None,
                }
            )
    return {"kind": "review", "review": req.number, "released_at": _local_date(v.released_at or req.closed_at), "rows": rows}


def from_direct(cfg: dict, v: DocumentVersion, user: User) -> dict:
    return {
        "kind": "direct",
        "review": None,
        "released_at": _local_date(v.released_at),
        "rows": [
            {"role": cfg["submitter_label"], "name": _name(v.created_by), "date": _local_date(v.created_at), "proxy": None},
            {"role": "直接發行", "name": _name(user), "date": _local_date(v.released_at), "proxy": None},
        ],
    }


def record_review(db: Session, req: ReviewRequest) -> None:
    """審核單核准、文件發行後呼叫：替每個項目的版本存簽核快照。"""
    cfg = get_config(db)
    for item in req.items:
        v = item.version
        if v.released_at is not None:
            v.approval = from_review(cfg, req, v)
    db.flush()


def record_direct(db: Session, v: DocumentVersion, user: User) -> None:
    v.approval = from_direct(get_config(db), v, user)
    db.flush()


def approval_for(db: Session, v: DocumentVersion) -> dict | None:
    """已發行版本的簽核快照；P24 以前發行的版本從已核准的發行審核單補建。"""
    if v.released_at is None:
        return None
    if v.approval:
        return v.approval
    req = db.scalars(
        select(ReviewRequest)
        .join(ReviewItem, ReviewItem.request_id == ReviewRequest.id)
        .where(
            ReviewItem.version_id == v.id,
            ReviewRequest.kind == ReviewKind.release,
            ReviewRequest.status == ReviewStatus.approved,
        )
        .order_by(ReviewRequest.closed_at.desc(), ReviewRequest.id.desc())
    ).first()
    if not req:
        return None
    v.approval = from_review(get_config(db), req, v)
    db.flush()
    return v.approval


def plan(db: Session, doc: Document, v: DocumentVersion) -> tuple[dict, dict] | None:
    """這個版本送出時要不要蓋核准章；要的話回傳（設定, 快照）。"""
    cfg = get_config(db)
    if not cfg["enabled"] or v.released_at is None:
        return None
    approval = approval_for(db, v)
    if not approval or not approval.get("rows"):
        return None
    if approval.get("kind") == "direct" and not cfg["direct_release"]:
        return None
    return cfg, approval


# ---------------------------------------------------------------- 畫章


def _rows_for_stamp(rows: list[dict]) -> list[tuple[str, str, str]]:
    out = []
    for r in rows:
        name = r["name"] + (f"（{r['proxy']} 代）" if r.get("proxy") else "")
        out.append((r["role"], name, r.get("date") or ""))
    if len(out) <= MAX_ROWS:
        return out
    # 列太多時合併同一關的名字，日期取最後一位
    merged: dict[str, list] = {}
    for role, name, date in out:
        if role in merged:
            merged[role][0].append(name)
            merged[role][1] = max(merged[role][1], date)
        else:
            merged[role] = [[name], date]
    return [(role, "、".join(names), date) for role, (names, date) in merged.items()][: MAX_ROWS + 4]


def _fit(text: str, font: str, size: float, width: float) -> float:
    from reportlab.pdfbase import pdfmetrics

    while size > 3.5 and pdfmetrics.stringWidth(text, font, size) > width:
        size -= 0.25
    return size


def stamp_size(cfg: dict, approval: dict) -> tuple[float, float]:
    width = cfg["width_mm"] * MM
    base = width / 26
    rows = _rows_for_stamp(approval["rows"])
    height = base * 1.9 + base * 1.5 + base * 1.6 * (len(rows) + 1)
    return width, height


def _draw(c, x: float, y: float, cfg: dict, approval: dict, company: str, number: str) -> None:
    """在 (x, y)（左下角）畫章。"""
    font = watermark._font_name(watermark.font_path())
    width, height = stamp_size(cfg, approval)
    base = width / 26
    pad = base * 0.5
    rows = _rows_for_stamp(approval["rows"])
    c.saveState()
    c.setFillColorRGB(1, 1, 1, alpha=0.85)
    c.setStrokeColorRGB(*RED)
    c.setLineWidth(max(0.8, base * 0.12))
    c.rect(x, y, width, height, stroke=1, fill=1)
    c.setFillColorRGB(*RED)
    top = y + height
    # 標題列：公司＋標題
    title = f"{company}　{cfg['title']}" if company else cfg["title"]
    h1 = base * 1.9
    size = _fit(title, font, base * 1.25, width - 2 * pad)
    c.setFont(font, size)
    c.drawCentredString(x + width / 2, top - h1 + (h1 - size) / 2 + size * 0.15, title)
    c.setLineWidth(max(0.5, base * 0.08))
    c.line(x, top - h1, x + width, top - h1)
    # 圖號、版次、審核單號、發行日
    h2 = base * 1.5
    info = "　".join(p for p in (number, approval.get("review") or "", approval.get("released_at") or "") if p)
    size = _fit(info, font, base * 0.9, width - 2 * pad)
    c.setFont(font, size)
    c.drawCentredString(x + width / 2, top - h1 - h2 + (h2 - size) / 2 + size * 0.15, info)
    c.line(x, top - h1 - h2, x + width, top - h1 - h2)
    # 表格：職責｜姓名｜日期
    cols = [0.27, 0.45, 0.28]
    xs = [x]
    for f in cols:
        xs.append(xs[-1] + width * f)
    rh = base * 1.6
    ty = top - h1 - h2
    table = [("職責", "姓名", "日期"), *rows]
    for i, row in enumerate(table):
        y0 = ty - rh * (i + 1)
        for j, text in enumerate(row):
            cw = xs[j + 1] - xs[j]
            size = _fit(text, font, base * (0.8 if i == 0 else 0.9), cw - pad)
            c.setFont(font, size)
            c.drawCentredString(xs[j] + cw / 2, y0 + (rh - size) / 2 + size * 0.15, text)
        c.line(x, y0, x + width, y0)
    bottom = ty - rh * len(table)
    for xx in xs[1:-1]:
        c.line(xx, ty, xx, bottom)
    c.restoreState()


def position(cfg: dict, page_w: float, page_h: float, w: float, h: float) -> tuple[float, float]:
    ox, oy = cfg["offset_x_mm"] * MM, cfg["offset_y_mm"] * MM
    corner = cfg["corner"]
    x = page_w - ox - w if corner in ("br", "tr") else ox
    y = oy if corner in ("br", "bl") else page_h - oy - h
    # 頁面太小時仍保持在頁內
    return max(0.0, min(x, page_w - w)), max(0.0, min(y, page_h - h))


def _overlay(vw: float, vh: float, cfg: dict, approval: dict, company: str, number: str):
    from pypdf import PdfReader
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(vw, vh))
    w, h = stamp_size(cfg, approval)
    x, y = position(cfg, vw, vh, w, h)
    _draw(c, x, y, cfg, approval, company, number)
    c.showPage()
    c.save()
    return PdfReader(io.BytesIO(buf.getvalue())).pages[0]


def stamp_pdf(data: bytes, cfg: dict, approval: dict, company: str, number: str) -> bytes:
    return watermark.overlay_pdf(
        data, lambda vw, vh: _overlay(vw, vh, cfg, approval, company, number), pages=cfg["pages"], what="核准章"
    )


def number_label(doc: Document, v: DocumentVersion) -> str:
    num = v.full_number or doc.title
    return f"{num}　{v.revision} 版" if v.revision else num


def apply(db: Session, doc: Document, v: DocumentVersion, data: bytes, planned: tuple[dict, dict] | None = None) -> bytes:
    """已發行版本的 PDF 蓋核准章；不需要時原樣回傳。失敗丟 watermark.WatermarkError。"""
    p = planned if planned is not None else plan(db, doc, v)
    if not p:
        return data
    cfg, approval = p
    return stamp_pdf(data, cfg, approval, watermark.get(db)["company"], number_label(doc, v))


def sample(db: Session, cfg: dict) -> bytes:
    """設定頁的預覽：A3 橫式範例圖，含圖框與標題欄。"""
    from reportlab.pdfgen import canvas

    font = watermark._font_name(watermark.font_path())
    W, H = 420 * MM, 297 * MM
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(W, H))
    c.setLineWidth(1.2)
    c.rect(10 * MM, 10 * MM, W - 20 * MM, H - 20 * MM)
    # 標題欄（右下 180×50 mm）
    tx, ty, tw, th = W - 10 * MM - 180 * MM, 10 * MM, 180 * MM, 50 * MM
    c.rect(tx, ty, tw, th)
    for i in range(1, 4):
        c.line(tx, ty + th * i / 4, tx + tw, ty + th * i / 4)
    c.setFont(font, 12)
    c.drawString(tx + 6 * MM, ty + th * 3 / 4 + 4 * MM, "圖名：馬達支架")
    c.drawString(tx + 6 * MM, ty + th / 2 + 4 * MM, "圖號：RSH320AB0003")
    c.drawString(tx + 6 * MM, ty + th / 4 + 4 * MM, "版次：03")
    c.drawString(tx + 6 * MM, ty + 4 * MM, "比例 1:2")
    c.setFont(font, 18)
    c.drawString(30 * MM, H - 30 * MM, "核准章範例 SAMPLE DRAWING")
    c.showPage()
    c.save()
    approval = {
        "kind": "review",
        "review": "RV-00012",
        "released_at": watermark._now().strftime("%Y-%m-%d"),
        "rows": [
            {"role": cfg["submitter_label"], "name": "王工程", "date": "2026-12-01", "proxy": None},
            {"role": "審核", "name": "李主管", "date": "2026-12-02", "proxy": None},
            {"role": "核准", "name": "陳經理", "date": "2026-12-03", "proxy": "張副理"},
        ],
    }
    return stamp_pdf(buf.getvalue(), cfg, approval, watermark.get(db)["company"], "RSH320AB0003　03 版")

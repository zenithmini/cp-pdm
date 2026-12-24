"""P95 作業指導書 PDF：封面資訊、物料清單、工具與治具總表、螺絲鎖付總表，以及每個步驟的圖、說明、注意事項、
零件、螺絲扭力、檢查項（空白填寫欄）與作業員簽名欄。草稿加「草稿」浮水印，頁首頁尾有編號、版次與頁碼。"""

from __future__ import annotations

import io
import logging
import re

from sqlalchemy.orm import Session

from app.models import WorkInstruction
from app.services import assembly as asm, pdf_brand

log = logging.getLogger(__name__)


def _esc(x) -> str:
    return str(x if x is not None else "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br/>")


def _date(dt) -> str:
    from app.services.bom import _aware

    return _aware(dt).strftime("%Y-%m-%d") if dt else ""


def split_tools(text: str) -> list[str]:
    return [t.strip() for t in re.split(r"[\n、，,；;]+", text or "") if t.strip()]


def tools_summary(steps: list[dict]) -> list[tuple[str, list[int]]]:
    out: dict[str, list[int]] = {}
    for s in steps:
        for t in split_tools(s.get("tools") or ""):
            out.setdefault(t, []).append(s["seq"])
    return list(out.items())


def fastener_summary(steps: list[dict]) -> list[dict]:
    out: dict[tuple, dict] = {}
    for s in steps:
        for f in s.get("fasteners") or []:
            k = (f["size"], f["grade"], f["torque"])
            row = out.setdefault(k, {"size": f["size"], "grade": f["grade"], "torque": f["torque"], "qty": 0, "steps": []})
            row["qty"] += f["qty"]
            row["steps"].append(s["seq"])
    return list(out.values())


def _seqs(v: list[int]) -> str:
    return "、".join(str(x) for x in sorted(set(v)))


def _image(key: str, max_w: float, max_h: float):
    from reportlab.platypus import Image

    from app.storage import get_storage

    if not key:
        return None
    try:
        data = get_storage().read_bytes(key)
        img = Image(io.BytesIO(data))
        w, h = img.imageWidth, img.imageHeight
        if not w or not h:
            return None
        r = min(max_w / w, max_h / h)
        img.drawWidth, img.drawHeight = w * r, h * r
        return img
    except Exception:  # 圖檔遺失時略過，不讓整份 PDF 失敗
        log.warning("作業指導書圖片讀取失敗：%s", key, exc_info=True)
        return None


def wi_pdf(db: Session, wi: WorkInstruction) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import CondPageBreak, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from app.services import watermark

    out = asm.wi_out(wi)
    steps = out["steps"]
    font = watermark._font_name(watermark.font_path())
    buf = io.BytesIO()
    W, H = A4
    draft = wi.status != "released"
    head_text = f"{wi.number} 第 {wi.rev} 版　{wi.title}"

    def page(c, d):
        c.saveState()
        c.setFont(font, 8)
        c.setFillColor(colors.HexColor("#666666"))
        c.drawString(46 * mm, H - 11 * mm, head_text)
        c.drawRightString(W - 12 * mm, H - 11 * mm, f"{out['status_label']}")
        c.drawString(12 * mm, 7 * mm, f"{(out['document'] or {}).get('full_number', '')} {(out['document'] or {}).get('title', '')}")
        c.drawRightString(W - 12 * mm, 7 * mm, f"第 {d.page} 頁")
        if draft:
            c.setFont(font, 90)
            c.setFillColor(colors.Color(0.85, 0.2, 0.2, alpha=0.12))
            c.translate(W / 2, H / 2)
            c.rotate(40)
            c.drawCentredString(0, 0, "草稿")
        c.restoreState()

    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=12 * mm, rightMargin=12 * mm, topMargin=13 * mm, bottomMargin=13 * mm,
                            title=f"作業指導書 {wi.number}")
    st = ParagraphStyle("c", fontName=font, fontSize=8.5, leading=11)
    small = ParagraphStyle("s", fontName=font, fontSize=7.5, leading=9.5)
    title = ParagraphStyle("t", fontName=font, fontSize=15, leading=19)
    h2 = ParagraphStyle("h2", fontName=font, fontSize=11, leading=14, spaceBefore=4, spaceAfter=3)
    caution = ParagraphStyle("w", fontName=font, fontSize=8.5, leading=11, textColor=colors.HexColor("#9A2A00"))
    grid = [("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#999999")), ("VALIGN", (0, 0), (-1, -1), "TOP")]
    headbg = ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(pdf_brand.HEAD_BG))

    def P(x, s=st):
        return Paragraph(_esc(x), s)

    def table(data, widths, extra=()):
        t = Table(data, colWidths=[w * mm for w in widths], repeatRows=1)
        t.setStyle(TableStyle(grid + [headbg] + list(extra)))
        return t

    d = out["document"] or {}
    model = out.get("model")
    kind = "組裝作業指導書" if wi.kind == "assembly" else "出廠檢驗指導書"
    info = [
        ["編號", f"{wi.number}　第 {wi.rev} 版", "狀態", out["status_label"]],
        ["圖號", f"{d.get('full_number', '')}（依 {wi.based_on_revision or '—'} 版）", "名稱", d.get("title", "")],
        ["3D 模型", model["version"]["label"] if model else "—", "步驟", f"{len(steps)} 步，檢查項 {out['check_count']} 項"],
        ["建立", out["created_by"], "核准", f"{out['released_by']} {_date(wi.released_at)}".strip() or "—"],
    ]
    story = [Paragraph(f"{kind}　{_esc(wi.title)}", title), Spacer(0, 3 * mm),
             table([[P(c) for c in r] for r in info], [22, 72, 22, 70], [("BACKGROUND", (0, 0), (0, -1), colors.HexColor(pdf_brand.LABEL_BG)),
                                                                         ("BACKGROUND", (2, 0), (2, -1), colors.HexColor(pdf_brand.LABEL_BG))])]
    if wi.note:
        story += [Spacer(0, 2 * mm), P(f"備註：{wi.note}")]

    usage = asm.bom_usage(db, wi, steps) if wi.kind == "assembly" else None
    if usage and usage["lines"]:
        story += [Paragraph("物料清單", h2)]
        rows = [[P(x) for x in ("項次", "料號／圖號", "名稱", "數量", "使用步驟")]]
        for r in usage["lines"]:
            mark = "" if r["state"] == "ok" else "（未用）" if r["state"] == "missing" else f"（步驟合計 {r['used']:g}）"
            rows.append([P(r["find_no"]), P(r["number"]), P(r["name"]), P(f"{r['qty']:g} {r['unit']}"), P(_seqs(r["steps"]) + mark)])
        story.append(table(rows, [14, 46, 66, 24, 36]))
    tools = tools_summary(steps)
    if tools:
        story += [Paragraph("工具與治具", h2), table([[P("工具／治具"), P("使用步驟")]] + [[P(t), P(_seqs(v))] for t, v in tools], [140, 46])]
    fs = fastener_summary(steps)
    if fs:
        rows = [[P(x) for x in ("規格", "等級", "數量", "鎖付扭力", "使用步驟")]]
        rows += [[P(f["size"]), P(f["grade"]), P(f["qty"]), P(f"{f['torque']:g} N·m" if f["torque"] is not None else "—"),
                  P(_seqs(f["steps"]))] for f in fs]
        story += [Paragraph("螺絲鎖付", h2), table(rows, [30, 26, 20, 40, 70])]

    story.append(PageBreak())
    for s in steps:
        block = [Paragraph(f"步驟 {s['seq']}　{_esc(s['title'])}", h2)]
        right = []
        if s["body"]:
            right.append(P(s["body"]))
        if s["caution"]:
            right.append(Spacer(0, 1.5 * mm))
            right.append(Table([[P(f"注意：{s['caution']}", caution)]], colWidths=[(186 - 92) * mm],
                               style=[("BOX", (0, 0), (-1, -1), 0.8, colors.HexColor("#E07B00")),
                                      ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#FFF4E5"))]))
        items = [f"{x['find_no'] + ' ' if x['find_no'] else ''}{x['number']} {x['name']} × {x['qty']:g}" for x in s["bom_items"]]
        if items or s["parts"]:
            right += [Spacer(0, 1.5 * mm), P("零件：" + "；".join(items + ([s["parts"]] if s["parts"] else [])), small)]
        if s["tools"]:
            right.append(P(f"工具與治具：{s['tools']}", small))
        if s["fasteners"]:
            right.append(P("螺絲：" + "；".join(
                f"{f['size']} {f['grade']} × {f['qty']}" + (f"，{f['torque']:g} N·m" if f["torque"] is not None else "")
                + (f"（{f['note']}）" if f["note"] else "") for f in s["fasteners"]), small))
        img = _image(s["image_key"], 88 * mm, 70 * mm)
        if img is not None:
            body = Table([[img, right or P("")]], colWidths=[92 * mm, 94 * mm], style=[("VALIGN", (0, 0), (-1, -1), "TOP")])
        else:
            body = Table([[right or P("")]], colWidths=[186 * mm], style=[("VALIGN", (0, 0), (-1, -1), "TOP")])
        block.append(body)
        if s["checks"]:
            rows = [[P(x, small) for x in ("檢查項", "種類", "規格", "實測／結果", "OK／NG")]]
            for c in s["checks"]:
                mark = f"{c.get('special')} " if c.get("special") else ""
                rows.append([P(mark + (c["label"] or c["kind_label"]), small), P(c["kind_label"], small), P(c["spec"], small), P(""), P("")])
            block += [Spacer(0, 1.5 * mm), table(rows, [62, 16, 48, 36, 24])]
        sign = Table([[P("作業員：", small), P("日期：", small), P("確認：", small)]], colWidths=[62 * mm, 62 * mm, 62 * mm],
                     style=[("LINEBELOW", (0, 0), (-1, 0), 0.3, colors.HexColor("#999999"))])
        block += [Spacer(0, 2 * mm), sign, Spacer(0, 5 * mm)]
        story += [CondPageBreak(60 * mm), KeepTogether(block)]
    if not steps:
        story.append(P("（尚未建立步驟）"))
    pdf_brand.build(doc, story, page)
    return buf.getvalue()

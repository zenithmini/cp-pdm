"""P102：PDF 與 Excel 的公司識別（康普 CAMPOWER）：頁首商標、橘色細線與統一的表頭底色。

只用在系統產生的報告；圖面浮水印、核准章與量具標籤疊在原圖或固定尺寸的標籤上，不套用。
"""

from __future__ import annotations

from pathlib import Path

ORANGE = "#EB5F09"
HEAD_BG = "#E9EBED"  # 表頭
LABEL_BG = "#F3F5F6"  # 欄位名稱
XLSX_HEAD = HEAD_BG[1:]
XLSX_HEAD_DARK = "161519"  # 白字表頭
LOGO = Path(__file__).resolve().parents[1] / "assets" / "brand" / "logo-light.png"

LOGO_W, LOGO_H = 30.0, 30.0 * 250 / 952  # mm
TOP = 6.0  # 商標上緣到紙邊（mm）
TOP_MARGIN = 19.0  # 內文上邊界（mm），商標與細線在這之上


def header(c, d) -> None:
    """畫在每一頁最上方：左邊商標、下面一條橘色細線，左右對齊內文邊界。"""
    from reportlab.lib import colors
    from reportlab.lib.units import mm

    w, h = d.pagesize
    c.saveState()
    if LOGO.exists():
        c.drawImage(str(LOGO), d.leftMargin, h - (TOP + LOGO_H) * mm, LOGO_W * mm, LOGO_H * mm, mask="auto")
    c.setStrokeColor(colors.HexColor(ORANGE))
    c.setLineWidth(1)
    y = h - (TOP + LOGO_H + 1.6) * mm
    c.line(d.leftMargin, y, w - d.rightMargin, y)
    c.restoreState()


def build(doc, story, on_page=None) -> None:
    """取代 doc.build：加上公司頁首，並保留各報告原本的頁碼、序號與草稿字樣。"""
    from reportlab.lib.units import mm

    doc.topMargin = max(doc.topMargin, TOP_MARGIN * mm)

    def page(c, d):
        header(c, d)
        if on_page:
            on_page(c, d)

    doc.build(story, onFirstPage=page, onLaterPages=page)


class Simple:
    """表格型報告（P106 加班月表、週報、設計變更單）：標題、段落、表格與紙本簽名欄。"""

    def __init__(self, title: str, pagesize=None):
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle

        from app.services import watermark

        self.title, self.pagesize = title, pagesize or A4
        self.font = watermark._font_name(watermark.font_path())
        self.body = ParagraphStyle("b", fontName=self.font, fontSize=9, leading=12.5, wordWrap="CJK")
        self.bad = ParagraphStyle("r", parent=self.body, textColor=colors.HexColor("#B42318"))
        self.h1 = ParagraphStyle("h1", fontName=self.font, fontSize=15, leading=20, spaceAfter=4)
        self.h2 = ParagraphStyle("h2", fontName=self.font, fontSize=11, leading=15, spaceBefore=9, spaceAfter=4)
        self.story = [self._p(title, self.h1)]

    def _p(self, x, style=None):
        from reportlab.platypus import Paragraph

        s = f"{x:g}" if isinstance(x, float) else str("" if x is None else x)
        s = s.replace("\u3000", "\u00a0" * 3).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br/>")
        return Paragraph(s, style or self.body)

    def text(self, x) -> None:
        self.story.append(self._p(x))

    def heading(self, x) -> None:
        self.story.append(self._p(x, self.h2))

    def _table(self, rows, widths, style, repeat=0):
        from reportlab.lib import colors
        from reportlab.lib.units import mm
        from reportlab.platypus import Spacer, Table, TableStyle

        room = self.pagesize[0] / mm - 24 - 4.3  # 左右邊界各 12 mm，另扣版框內距
        k = min(1, room / sum(widths))
        t = Table(rows, colWidths=[w * k * mm for w in widths], repeatRows=repeat, hAlign="LEFT")
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#999999")), ("VALIGN", (0, 0), (-1, -1), "TOP"), *style]))
        self.story += [Spacer(0, 2 * mm), t, Spacer(0, 2 * mm)]

    def table(self, head, rows, widths, empty: str = "沒有資料") -> None:
        from reportlab.lib import colors

        if not rows:
            return self.text(empty)
        self._table([[self._p(c) for c in r] for r in [head, *rows]], widths, [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(HEAD_BG))], repeat=1)

    def fields(self, pairs, widths=(28, 158)) -> None:
        """欄位名稱與內容各一欄。"""
        from reportlab.lib import colors

        self._table([[self._p(k), self._p(v or "—")] for k, v in pairs], widths, [("BACKGROUND", (0, 0), (0, -1), colors.HexColor(LABEL_BG))])

    def signatures(self, names, height: float = 18) -> None:
        from reportlab.lib import colors
        from reportlab.lib.units import mm
        from reportlab.platypus import KeepTogether, Spacer, Table, TableStyle

        t = Table([[self._p(n) for n in names], [""] * len(names)], colWidths=[42 * mm] * len(names), rowHeights=[None, height * mm], hAlign="LEFT")
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#999999")),
                               ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(LABEL_BG))]))
        self.story.append(KeepTogether([Spacer(0, 4 * mm), t]))

    def render(self) -> bytes:
        import io

        from reportlab.lib import colors
        from reportlab.lib.units import mm
        from reportlab.platypus import SimpleDocTemplate

        buf = io.BytesIO()
        doc = SimpleDocTemplate(buf, pagesize=self.pagesize, leftMargin=12 * mm, rightMargin=12 * mm, topMargin=TOP_MARGIN * mm,
                                bottomMargin=14 * mm, title=self.title)

        def page(c, d):
            c.saveState()
            c.setFont(self.font, 8)
            c.setFillColor(colors.HexColor("#666666"))
            c.drawString(12 * mm, 7 * mm, self.title)
            c.drawRightString(d.pagesize[0] - 12 * mm, 7 * mm, f"第 {d.page} 頁")
            c.restoreState()

        build(doc, self.story, page)
        return buf.getvalue()

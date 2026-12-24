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

"""P89 使用說明書與安裝步驟說明書：組成 Markdown，再轉成 PDF（reportlab）與 Word（python-docx）。

使用說明書：
- 第一部分依角色（app/manuals/roles.py），第二部分依左側選單（app/manuals/menu.py），附錄放入門與常見問題；
- 內容來自說明文章：有資料庫時用資料庫目前的文章（管理員修改過的也會反映），否則用內建文章；
- 非管理員下載時不含管理員章節與限管理員的選單項目。
安裝步驟說明書：app/manuals/install.md（限管理員）。

Markdown 只支援說明文章用到的語法：標題、段落、清單、粗體、行內程式碼、程式碼區塊、表格、連結（只留文字）。
"""

from __future__ import annotations

import io
import re
from datetime import date
from pathlib import Path
from xml.sax.saxutils import escape

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import help_defaults
from app.manuals import menu, roles
from app.models import HelpArticle, User
from app.version import VERSION
from app.services import pdf_brand

MANUAL_TITLE = "PDM 使用說明書"
INSTALL_TITLE = "PDM 安裝步驟說明書"
INSTALL_MD = Path(__file__).resolve().parent.parent / "manuals" / "install.md"
AUD_LABEL = {"all": "所有同仁", "engineer": "工程師", "approver": "審核者", "admin": "管理員", "viewer": "檢視者"}


# ---------------------------------------------------------------- 組成 Markdown


def _articles(db: Session | None, user: User | None) -> list[dict]:
    """可放進說明書的文章（dict：slug/title/category/audience/paths/body）。"""
    rows = []
    if db is not None:
        rows = [
            {"slug": a.slug, "title": a.title, "category": a.category, "audience": a.audience or ["all"], "paths": a.paths or [],
             "body": a.body or "", "sort": a.sort}
            for a in db.scalars(select(HelpArticle).where(HelpArticle.published.is_(True)).order_by(HelpArticle.sort, HelpArticle.id))
        ]
    if not rows:
        rows = [{**a, "audience": list(a["audience"]), "paths": list(a["paths"])} for a in help_defaults.ARTICLES]
    if not _admin_view(db, user):
        rows = [a for a in rows if set(a["audience"]) != {"admin"}]
    return rows


def _admin_view(db: Session | None, user: User | None) -> bool:
    if user is None:
        return True
    from app.services.help import is_admin

    return is_admin(user)


def _demote(body: str, by: int) -> str:
    """文章內的標題往下降 by 級（最多到 6 級），並移除圖片。"""
    out = []
    in_code = False
    for line in body.strip().splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
        elif not in_code:
            m = re.match(r"^(#{1,6})\s+(.*)$", line)
            if m:
                line = "#" * min(6, len(m.group(1)) + by) + " " + m.group(2)
            line = re.sub(r"!\[[^\]]*\]\([^)]*\)", "（圖）", line)
        out.append(line)
    return "\n".join(out)


def _match(path: str, items: list[dict]) -> dict | None:
    p = path.rstrip("/") or "/"
    best, blen = None, -1
    for it in items:
        h = it["href"].split("?")[0]
        if (p == h or p.startswith(h + "/")) and len(h) > blen and it["key"] != "mine":
            best, blen = it, len(h)
    return best


def user_manual_md(db: Session | None = None, user: User | None = None) -> str:
    admin = _admin_view(db, user)
    arts = _articles(db, user)
    by_slug = {a["slug"]: a for a in arts}
    items = [i for i in menu.items() if admin or not i["admin"]]
    placed: dict[str, list[dict]] = {}
    extra: list[dict] = []
    for a in arts:
        it = next((m for m in (_match(p, items) for p in a["paths"]) if m), None)
        (placed.setdefault(it["key"], []) if it else extra).append(a)

    L = [f"# {MANUAL_TITLE}", "", f"版本 {VERSION}" + ("" if admin else "（一般同仁版，不含管理員章節）"), "",
         "## 如何使用這份說明書", "",
         "- **第一部分：依角色入門**：先看自己角色的章節，了解每天常做的工作與步驟。",
         "- **第二部分：依選單說明**：照左側選單的分類，逐項說明每個功能；第一部分提到的詳細說明都在這裡。",
         "- **附錄：入門與常見問題**：登入、首頁、和以前用 NAS 資料夾的差別等。",
         "- 系統內每一頁右上角的「？」會開啟這一頁的說明；說明中心也可以搜尋所有文章。",
         "- 說明書內容和系統內的說明文章相同，管理員修改文章後，重新下載就是最新內容。", ""]

    L += ["## 第一部分：依角色入門", ""]
    for r in roles.ROLES:
        if r["key"] == "admin" and not admin:
            continue
        L += [f"### {r['title']}", "", r["intro"], ""]
        for title, steps, refs in r["tasks"]:
            L += [f"#### {title}", ""]
            L += [f"{i}. {s}" for i, s in enumerate(steps, 1)]
            names = [f"「{by_slug[s]['title']}」" for s in refs if s in by_slug]
            if names:
                L += ["", f"詳見第二部分：{'、'.join(names)}。"]
            L.append("")

    L += ["## 第二部分：依選單說明", ""]
    for gkey, glabel, its in menu.GROUPS:
        rows = [i for i in items if i["group_key"] == gkey]
        if not rows:
            continue
        L += [f"### {glabel}", ""]
        for it in rows:
            L += [f"#### {it['label']}", "", f"{it['desc']}（網址 {it['href']}）", ""]
            for a in placed.get(it["key"], []):
                aud = "、".join(AUD_LABEL.get(x, x) for x in a["audience"])
                L += [f"##### {a['title']}", "", f"適用：{aud}", "", _demote(a["body"], 4), ""]

    if extra:
        L += ["## 附錄：入門與常見問題", ""]
        for a in extra:
            L += [f"### {a['title']}", "", _demote(a["body"], 2), ""]
    return "\n".join(L).rstrip() + "\n"


def install_md() -> str:
    text = INSTALL_MD.read_text(encoding="utf-8").strip()
    lines = text.splitlines()
    return "\n".join([lines[0], "", f"版本 {VERSION}", *lines[1:]]) + "\n"


# ---------------------------------------------------------------- Markdown 解析


def parse(md: str) -> list[tuple]:
    """回傳區塊：("h", 級數, 文字)、("p", 文字)、("ul", [文字])、("ol", [文字], 起始編號)、("code", 文字)、("table", [[格]])。"""
    blocks: list[tuple] = []
    lines = md.splitlines()
    i = 0
    para: list[str] = []

    def flush():
        if para:
            blocks.append(("p", " ".join(s.strip() for s in para)))
            para.clear()

    while i < len(lines):
        line = lines[i]
        s = line.strip()
        if s.startswith("```"):
            flush()
            code = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            blocks.append(("code", "\n".join(code)))
        elif re.match(r"^#{1,6}\s", s):
            flush()
            m = re.match(r"^(#{1,6})\s+(.*)$", s)
            blocks.append(("h", len(m.group(1)), m.group(2).strip()))
        elif s.startswith("|"):
            flush()
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                    rows.append(cells)
                i += 1
            blocks.append(("table", rows))
            continue
        elif re.match(r"^\s*([-*]|\d+\.)\s+", line):
            flush()
            number = re.match(r"^\s*(\d+)\.", line)
            items: list[str] = []
            while i < len(lines) and lines[i].strip():
                m = re.match(r"^(\s*)([-*]|\d+\.)\s+(.*)$", lines[i])
                if m:
                    prefix = "　" * (len(m.group(1)) // 2)
                    items.append(prefix + m.group(3))
                elif items:
                    items[-1] += " " + lines[i].strip()
                i += 1
            blocks.append(("ol", items, int(number.group(1))) if number else ("ul", items))
            continue
        elif not s:
            flush()
        else:
            para.append(s)
        i += 1
    flush()
    return blocks


def _inline_runs(text: str) -> list[tuple[str, str]]:
    """切成 (樣式, 文字)：樣式 ""、"b"、"code"。連結只留文字。"""
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    runs = []
    for part in re.split(r"(\*\*[^*]+\*\*|`[^`]+`)", text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**"):
            runs.append(("b", part[2:-2]))
        elif part.startswith("`") and part.endswith("`"):
            runs.append(("code", part[1:-1]))
        else:
            runs.append(("", part))
    return runs


def _part(heading: str) -> bool:
    """大章節（第一部分、第二部分、附錄）前換頁。"""
    return heading.startswith(("第", "附錄"))


def plain(text: str) -> str:
    return "".join(t for _, t in _inline_runs(text))


# ---------------------------------------------------------------- PDF


def to_pdf(md: str, title: str) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase.pdfmetrics import registerFontFamily
    from reportlab.platypus import (BaseDocTemplate, Frame, PageBreak, PageTemplate, Paragraph, Spacer, Table, TableStyle)
    from reportlab.platypus.tableofcontents import TableOfContents

    from app.services.watermark import _font_name, font_path

    font = _font_name(font_path())
    registerFontFamily(font, normal=font, bold=font, italic=font, boldItalic=font)
    base = ParagraphStyle("base", fontName=font, fontSize=10, leading=16, wordWrap="CJK", spaceAfter=4)
    hs = {
        1: ParagraphStyle("h1", parent=base, fontSize=20, leading=28, spaceBefore=6, spaceAfter=12, textColor=colors.HexColor("#0b3d91")),
        2: ParagraphStyle("h2", parent=base, fontSize=16, leading=24, spaceBefore=12, spaceAfter=8, textColor=colors.HexColor("#0b3d91")),
        3: ParagraphStyle("h3", parent=base, fontSize=13, leading=20, spaceBefore=10, spaceAfter=6),
        4: ParagraphStyle("h4", parent=base, fontSize=11.5, leading=18, spaceBefore=8, spaceAfter=4),
        5: ParagraphStyle("h5", parent=base, fontSize=10.5, leading=16, spaceBefore=6, spaceAfter=3, textColor=colors.HexColor("#333333")),
        6: ParagraphStyle("h6", parent=base, fontSize=10, leading=16, spaceBefore=4, spaceAfter=2, textColor=colors.HexColor("#555555")),
    }
    cell = ParagraphStyle("cell", parent=base, fontSize=8.5, leading=12, spaceAfter=0)
    code = ParagraphStyle("code", parent=base, fontSize=8.5, leading=12, backColor=colors.HexColor("#f3f3f3"), borderPadding=4,
                          leftIndent=4, spaceBefore=4, spaceAfter=8)
    cover_t = ParagraphStyle("ct", parent=base, fontSize=28, leading=40, alignment=TA_CENTER)
    cover_s = ParagraphStyle("cs", parent=base, fontSize=12, leading=20, alignment=TA_CENTER)

    def rich(text: str) -> str:
        out = []
        for st, t in _inline_runs(text):
            t = escape(t)
            out.append(f"<b>{t}</b>" if st == "b" else f'<font backColor="#eeeeee">{t}</font>' if st == "code" else t)
        return "".join(out)

    class Doc(BaseDocTemplate):
        def afterFlowable(self, f):
            lvl = getattr(f, "_toc_level", None)
            if lvl is not None:
                key = f"h{id(f)}"
                self.canv.bookmarkPage(key)
                self.canv.addOutlineEntry(f.getPlainText(), key, level=lvl, closed=lvl > 0)
                if lvl <= 1:
                    self.notify("TOCEntry", (lvl, f.getPlainText(), self.page, key))

    def page(canv, doc):
        if doc.page == 1:
            return
        canv.saveState()
        canv.setFont(font, 8)
        canv.setFillColor(colors.grey)
        canv.drawString(18 * mm, A4[1] - 12 * mm, f"{title}　版本 {VERSION}")
        canv.drawRightString(A4[0] - 18 * mm, 10 * mm, f"第 {doc.page} 頁")
        canv.restoreState()

    buf = io.BytesIO()
    doc = Doc(buf, pagesize=A4, title=title, author="PDM", leftMargin=18 * mm, rightMargin=18 * mm, topMargin=18 * mm, bottomMargin=16 * mm)
    doc.addPageTemplates([PageTemplate("p", frames=[Frame(doc.leftMargin, doc.bottomMargin, doc.width, doc.height)], onPage=page)])
    toc = TableOfContents()
    toc.levelStyles = [ParagraphStyle("t0", parent=base, fontSize=11, leading=18),
                       ParagraphStyle("t1", parent=base, fontSize=10, leading=16, leftIndent=12),
                       ParagraphStyle("t2", parent=base, fontSize=9, leading=14, leftIndent=24)]

    blocks = parse(md)
    story: list = [Spacer(1, 70 * mm), Paragraph(escape(title), cover_t), Spacer(1, 10 * mm),
                   Paragraph(f"版本 {VERSION}", cover_s), Paragraph(date.today().strftime("%Y-%m-%d"), cover_s), PageBreak(),
                   Paragraph("目錄", hs[2]), toc, PageBreak()]
    for b in blocks:
        kind = b[0]
        if kind == "h":
            if b[1] == 1:
                continue  # 封面已有標題
            if b[1] == 2 and _part(b[2]) and len(story) > 9:
                story.append(PageBreak())
            p = Paragraph(rich(b[2]), hs[b[1]])
            p._toc_level = b[1] - 2 if b[1] <= 5 else None
            story.append(p)
        elif kind == "p":
            if b[1].startswith("版本 ") and len(story) == 9:
                continue  # 封面已有版本
            story.append(Paragraph(rich(b[1]), base))
        elif kind in ("ul", "ol"):
            for n, t in enumerate(b[1], b[2] if kind == "ol" else 1):  # 中間隔著指令時，編號接著前一段
                mark = f"{n}." if kind == "ol" else "•"
                story.append(Paragraph(f"{mark} {rich(t)}", ParagraphStyle("li", parent=base, leftIndent=12, firstLineIndent=-8, spaceAfter=2)))
            story.append(Spacer(1, 4))
        elif kind == "code":
            story.append(Paragraph(escape(b[1]).replace("\n", "<br/>").replace("  ", "&nbsp;&nbsp;"), code))
        elif kind == "table" and b[1]:
            ncol = max(len(r) for r in b[1])
            data = [[Paragraph(rich(r[c] if c < len(r) else ""), cell) for c in range(ncol)] for r in b[1]]
            t = Table(data, colWidths=[doc.width / ncol] * ncol, repeatRows=1)
            t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#999999")),
                                   ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(pdf_brand.HEAD_BG)), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
            story += [t, Spacer(1, 6)]
    doc.multiBuild(story)
    return buf.getvalue()


# ---------------------------------------------------------------- Word


def to_docx(md: str, title: str) -> bytes:
    from datetime import datetime

    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    doc = Document()
    font_name = "Microsoft JhengHei"

    def cjk(style_or_run):
        style_or_run.font.name = font_name
        rpr = style_or_run.element.get_or_add_rPr() if hasattr(style_or_run.element, "get_or_add_rPr") else style_or_run.element.rPr
        if rpr is None:
            return
        fonts = rpr.find(qn("w:rFonts"))
        if fonts is None:
            fonts = OxmlElement("w:rFonts")
            rpr.append(fonts)
        fonts.set(qn("w:eastAsia"), font_name)

    for name in ("Normal", "Title", *(f"Heading {i}" for i in range(1, 7))):
        st = doc.styles[name]
        st.font.name = font_name
        st.element.get_or_add_rPr()
        cjk(st)
    doc.styles["Normal"].font.size = Pt(10.5)
    cp = doc.core_properties
    cp.title, cp.author, cp.subject = title, "PDM", f"版本 {VERSION}"
    cp.created = cp.modified = datetime(2026, 1, 1)
    cp.last_modified_by = "PDM"
    cp.revision = 1

    def field(paragraph, instr: str, placeholder: str = ""):
        run = paragraph.add_run()
        for tag, attr in (("w:fldChar", "begin"), ("w:instrText", instr), ("w:fldChar", "separate")):
            el = OxmlElement(tag)
            if tag == "w:fldChar":
                el.set(qn("w:fldCharType"), attr)
            else:
                el.set(qn("xml:space"), "preserve")
                el.text = attr
            run._r.append(el)
        paragraph.add_run(placeholder)
        end = OxmlElement("w:fldChar")
        end.set(qn("w:fldCharType"), "end")
        paragraph.add_run()._r.append(end)

    def add_runs(p, text: str):
        for st, t in _inline_runs(text):
            r = p.add_run(t)
            if st == "b":
                r.bold = True
            elif st == "code":
                r.font.name = "Consolas"
                r.font.color.rgb = RGBColor(0x55, 0x22, 0x22)

    numbering = doc.part.numbering_part.element
    list_style = doc.styles["List Number"].element.pPr.numPr.numId.val
    abstract = next(n for n in numbering.num_lst if n.numId == list_style).abstractNumId.val

    def restart(start: int) -> int:
        """每個編號清單重新編號；Word 預設會接續整份文件的上一個清單。"""
        num = numbering.add_num(abstract)
        num.add_lvlOverride(ilvl=0).add_startOverride(start)
        return num.numId

    # 封面
    for _ in range(6):
        doc.add_paragraph()
    t = doc.add_paragraph(style="Title")
    t.add_run(title)
    t.alignment = WD_ALIGN_PARAGRAPH.CENTER
    s = doc.add_paragraph(f"版本 {VERSION}")
    s.alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.add_page_break()
    doc.add_heading("目錄", level=1)
    field(doc.add_paragraph(), 'TOC \\o "1-3" \\h \\z \\u', "（在 Word 中按右鍵「更新功能變數」產生目錄）")
    doc.add_page_break()

    sec = doc.sections[0]
    hp = sec.header.paragraphs[0]
    hp.text = f"{title}　版本 {VERSION}"
    fp = sec.footer.paragraphs[0]
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    fp.add_run("第 ")
    field(fp, "PAGE", "1")
    fp.add_run(" 頁")

    first_h2 = True
    for b in parse(md):
        kind = b[0]
        if kind == "h":
            if b[1] == 1:
                continue
            if b[1] == 2 and _part(b[2]) and not first_h2:
                doc.add_page_break()
            first_h2 = first_h2 and b[1] != 2
            doc.add_heading(plain(b[2]), level=b[1] - 1)
        elif kind == "p":
            if b[1].startswith("版本 ") and first_h2:
                continue
            add_runs(doc.add_paragraph(), b[1])
        elif kind in ("ul", "ol"):
            num = restart(b[2]) if kind == "ol" else None
            for item in b[1]:
                p = doc.add_paragraph(style="List Number" if kind == "ol" else "List Bullet")
                if num is not None:
                    pr = p._p.get_or_add_pPr().get_or_add_numPr()
                    pr.get_or_add_ilvl().val, pr.get_or_add_numId().val = 0, num
                add_runs(p, item)
        elif kind == "code":
            lines = b[1].splitlines() or [""]
            for i, line in enumerate(lines):
                p = doc.add_paragraph()
                if i < len(lines) - 1:
                    p.paragraph_format.space_after = Pt(0)
                r = p.add_run(line)
                r.font.name = "Consolas"
                r.font.size = Pt(9)
        elif kind == "table" and b[1]:
            ncol = max(len(r) for r in b[1])
            tb = doc.add_table(rows=len(b[1]), cols=ncol)
            tb.style = "Table Grid"
            for ri, row in enumerate(b[1]):
                for ci in range(ncol):
                    c = tb.cell(ri, ci)
                    c.text = ""
                    add_runs(c.paragraphs[0], row[ci] if ci < len(row) else "")
                    if ri == 0:
                        for r in c.paragraphs[0].runs:
                            r.bold = True
            doc.add_paragraph()
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------- 對外


def render(kind: str, fmt: str, db: Session | None = None, user: User | None = None) -> tuple[bytes, str, str]:
    """kind：manual／install；fmt：md／pdf／docx。回傳 (內容, 檔名, MIME)。"""
    title = MANUAL_TITLE if kind == "manual" else INSTALL_TITLE
    md = user_manual_md(db, user) if kind == "manual" else install_md()
    name = f"{title.replace('PDM ', 'PDM')}-{VERSION}"
    if fmt == "md":
        return md.encode("utf-8"), f"{name}.md", "text/markdown; charset=utf-8"
    if fmt == "pdf":
        return to_pdf(md, title), f"{name}.pdf", "application/pdf"
    if fmt == "docx":
        return to_docx(md, title), f"{name}.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    raise ValueError(fmt)

"""把 AI 回答做成公司樣式的簡報（P107）。

大綱依回答的標題與條列整理，不再呼叫 AI；使用者改過大綱、選好來源才產生 PPTX。產生的檔案可以直接在 PowerPoint 編輯。
每頁頁尾標「草稿待確認」，備註放出處、問題與原回答；來源是 PDF 的附上原頁截圖。來源已有新版時擋下，請使用者重新提問。
"""

from __future__ import annotations

import io
import re
import threading

from sqlalchemy.orm import Session

from app.models import AiConversation, AiTurn, DocumentVersion, User, utcnow
from app.services import audit, markups
from app.services.ai import chat, page_images
from app.services.pdf_brand import LOGO
from app.services.versioning import VersioningError

MIME = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
MAX_SLIDES, MAX_POINTS, MAX_CHARS, MAX_PICTURES = 12, 4, 80, 8
TITLE_CHARS, HEAD_CHARS = 40, 40
FONT = "Microsoft JhengHei"
_LOCK = threading.Lock()
_CITE = re.compile(r"\[(\d+(?:\s*[,，、]\s*\d+)*)\]")


def fail(status: int, msg: str):
    raise VersioningError(status, msg)


# ---------------------------------------------------------------- 大綱


def _plain(line: str) -> str:
    line = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", line)
    return re.sub(r"(\*\*|__|`)", "", line).strip()


def split_points(line: str) -> list[str]:
    """超過 80 字的重點在句號、分號或逗號處斷開；不從型號或數字中間切。"""
    out = []
    while len(line) > MAX_CHARS:
        ends = [m.end() for m in re.finditer(r"[。；！？;!?]|[，,](?!\d)|\s+", line[:MAX_CHARS]) if m.end() >= 24]
        cut = ends[-1] if ends else MAX_CHARS
        if not ends:
            tail = re.search(r"[A-Za-z0-9._/±~+\-\[]+$", line[:MAX_CHARS])
            if tail and tail.start() > 24 and re.match(r"[A-Za-z0-9._/~\-\]]", line[MAX_CHARS]):
                cut = tail.start()
        out.append(line[:cut].strip())
        line = line[cut:].strip()
    return [x for x in [*out, line] if x]


def outline(answer: str, heading: str = "內容重點") -> list[dict]:
    slides: list[dict] = []
    points: list[str] = []
    head: list[str] | None = None  # 表格欄名

    def flush():
        nonlocal points
        if points:
            slides.append({"title": heading[:HEAD_CHARS], "points": points})
        points = []

    for raw in answer.replace("\r", "").split("\n"):
        line = raw.strip()
        if not line or re.fullmatch(r"[-*_]{3,}", line):
            head = None if not line else head
            continue
        if re.match(r"^#{1,6}\s", line):
            flush()
            heading, head = _plain(re.sub(r"^#{1,6}\s*", "", line)) or heading, None
            continue
        if line.startswith("|") and line.endswith("|"):
            cells = [_plain(c) for c in line.strip("|").split("|")]
            if all(re.fullmatch(r":?-+:?", c) for c in cells if c):
                continue
            if head is None:
                head = cells
                continue
            line = "；".join(f"{h}：{c}" if h and i else c for i, (h, c) in enumerate(zip([*head, *[""] * len(cells)], cells)) if c)
        else:
            head = None
            line = _plain(re.sub(r"^(?:[-*•]|\d+[.)、])\s+", "", re.sub(r"^>\s*", "", line)))
        for p in split_points(line):
            points.append(p)
            if len(points) == MAX_POINTS:
                flush()
    flush()
    return slides


def _turns(db: Session, user: User, cid: int, ids: list[int]) -> tuple[AiConversation, list[AiTurn]]:
    c = chat.load(db, user, cid)
    turns = [t for t in c.turns if t.id in set(ids)]
    if not turns or len(turns) != len(set(ids)):
        fail(422, "請先勾選要放進簡報的回答")
    for t in turns:
        if t.status != "done" or not t.answer:
            fail(409, "只能選擇已經完成的回答")
        if chat._hidden(user, t):
            fail(403, "回答用到你目前沒有查看權限的資料，不能做成簡報")
        if chat.outdated(db, t.sources) or any(x["outdated"] for x in page_images.out(db, t.images)):
            fail(409, f"「{t.question[:30]}」引用的文件已有新版或已作廢，請重新提問後再做簡報")
    return c, turns


def _merge(turns: list[AiTurn]) -> tuple[list[dict], list[str]]:
    """多則回答的來源合併重新編號；只留有引用的。回傳（來源, 換過編號的回答）。"""
    sources: list[dict] = []
    index: dict[tuple, int] = {}
    answers = []
    for t in turns:
        number: dict[int, int] = {}
        for s in t.sources:
            if s["n"] not in t.cited:
                continue
            key = (s["type"], s["id"], s.get("version_id"), s.get("page"))
            if key not in index:
                index[key] = len(sources) + 1
                sources.append({**s, "n": index[key]})
            number[s["n"]] = index[key]

        def swap(m, number=number):
            ns = [number.get(int(x)) for x in re.split(r"[,，、]", m.group(1))]
            ns = [n for n in ns if n]
            return "[" + ", ".join(map(str, ns)) + "]" if ns else ""

        answers.append(_CITE.sub(swap, t.answer))
    return sources, answers


def draft(db: Session, user: User, cid: int, ids: list[int]) -> dict:
    c, turns = _turns(db, user, cid, ids)
    sources, answers = _merge(turns)
    slides: list[dict] = []
    for t, a in zip(turns, answers):
        slides += outline(a, _plain(t.question.replace("\n", " "))[:HEAD_CHARS])
    pictures = [{"key": f"i{t.id}-{i}", "label": x["label"], "url": x["url"]} for t in turns for i, x in enumerate(page_images.out(db, t.images))]
    return {
        "title": (c.title or turns[0].question)[:TITLE_CHARS], "subtitle": "設計資料整理", "slides": slides[:MAX_SLIDES],
        "dropped": max(0, len(slides) - MAX_SLIDES), "pictures": pictures, "checks": sorted({x["text"] for t in turns for x in t.checks}),
        "sources": [{"n": s["n"], "label": source_label(s), "has_page": _has_page(db, s)} for s in sources],
        "limits": {"slides": MAX_SLIDES, "points": MAX_POINTS, "chars": MAX_CHARS, "pictures": MAX_PICTURES},
    }


def source_label(s: dict) -> str:
    rev = f"（{s['revision']} 版）" if s.get("revision") else ""
    page = f"第 {s['page']} 頁" if s.get("page") else ""
    return " ".join(x for x in (s["type_label"], s["number"], f"{s['title']}{rev}", page) if x)


def _has_page(db: Session, s: dict) -> bool:
    v = db.get(DocumentVersion, s["version_id"]) if s.get("version_id") and s.get("page") else None
    if not v:
        return False
    try:
        return s["page"] <= len(markups.pages(db, v)["pages"])
    except VersioningError:
        return False


# ---------------------------------------------------------------- 檢查


def _line(x, limit: int, what: str) -> str:
    x = re.sub(r"\s+", " ", x).strip() if isinstance(x, str) else ""
    if not x:
        fail(422, f"請填寫{what}")
    if len(x) > limit:
        fail(422, f"{what}最多 {limit} 個字")
    return x


def _validated(body: dict) -> tuple[str, str, list[dict]]:
    title = _line(body.get("title"), TITLE_CHARS, "簡報名稱")
    subtitle = re.sub(r"\s+", " ", body.get("subtitle") or "").strip()[:72]
    slides = body.get("slides") or []
    if not 1 <= len(slides) <= MAX_SLIDES:
        fail(422, f"內容頁需為 1 到 {MAX_SLIDES} 頁")
    out = []
    for i, s in enumerate(slides, 1):
        pts = [p for p in s.get("points") or [] if str(p).strip()]
        if not 1 <= len(pts) <= MAX_POINTS:
            fail(422, f"第 {i} 頁需有 1 到 {MAX_POINTS} 個重點")
        out.append({"title": _line(s.get("title"), HEAD_CHARS, f"第 {i} 頁標題"), "points": [_line(p, MAX_CHARS, f"第 {i} 頁的重點") for p in pts]})
    return title, subtitle, out


def export(db: Session, user: User, cid: int, body: dict) -> tuple[bytes, str]:
    title, subtitle, slides = _validated(body)
    c, turns = _turns(db, user, cid, body.get("turn_ids") or [])
    sources, answers = _merge(turns)
    want, keys = set(body.get("sources") or []), set(body.get("pictures") or [])
    if want - {s["n"] for s in sources}:
        fail(422, "只能選擇回答實際引用的來源")
    if len(want) + len(keys) > MAX_PICTURES:
        fail(422, f"截圖最多 {MAX_PICTURES} 張")
    if not _LOCK.acquire(timeout=30):
        fail(409, "系統正在製作另一份簡報，請稍後再試")
    try:
        pics = []
        for t in turns:
            for i, x in enumerate(page_images.out(db, t.images)):
                if f"i{t.id}-{i}" in keys:
                    v = page_images._version(db, x["version_id"])
                    pics.append((x["label"], page_images.shown(db, user, v, x["page"], x["box"])))
        for s in sources:
            if s["n"] in want and _has_page(db, s):
                v = db.get(DocumentVersion, s["version_id"])
                pics.append((f"來源 [{s['n']}] {source_label(s)}", page_images.shown(db, user, v, s["page"] - 1, None)))
        flagged = {x["text"] for t in turns for x in t.checks}
        refs = "\n".join(f"[{s['n']}] {source_label(s)}" for s in sources)
        origin = "\n\n".join(f"問題：{t.question}\n原回答（草稿）：\n{a}" for t, a in zip(turns, answers))
        data = build(title, subtitle, slides, sources, pics, flagged, f"出處：\n{refs or '（無）'}\n\n{origin}", user.display_name)
    finally:
        _LOCK.release()
    audit.log(db, user, "ai_slides", "ai", c.id, turns=len(turns), pages=len(slides), pictures=len(pics))
    db.commit()
    name = re.sub(r'[\\/:*?"<>|\r\n]+', "_", title)
    return data, f"{name}_草稿.pptx"


# ---------------------------------------------------------------- 產生 PPTX


def _theme(prs) -> None:
    """把預設範本的佈景主題換成公司字型與顏色，使用者自己加的頁面也會一致。"""
    from pptx.opc.constants import RELATIONSHIP_TYPE as RT

    part = prs.slide_master.part.part_related_by(RT.THEME)
    xml = part.blob.decode("utf-8")
    for tag in ("majorFont", "minorFont"):
        xml = re.sub(rf"(<a:{tag}>.*?<a:latin typeface=\")[^\"]*(\".*?<a:ea typeface=\")[^\"]*(\")", rf"\g<1>{FONT}\g<2>{FONT}\g<3>", xml, flags=re.S)
    colors = {"dk2": "161519", "lt2": "F3F5F6", "accent1": "EB5F09", "accent2": "161519", "accent3": "7A8086", "accent4": "C94F05",
              "accent5": "ADB5BD", "accent6": "F3A26D"}
    for k, v in colors.items():
        xml = re.sub(rf"<a:{k}>.*?</a:{k}>", f'<a:{k}><a:srgbClr val="{v}"/></a:{k}>', xml, flags=re.S)
    part._blob = xml.encode("utf-8")


def _setup():
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.util import Inches, Pt

    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    _theme(prs)
    for i in sorted(set(range(len(prs.slide_layouts))) - {0, 1, 5}, reverse=True):
        prs.slide_layouts.remove(prs.slide_layouts[i])
    cover, content, only = prs.slide_layouts
    cover.name, content.name, only.name = "封面", "標題與重點", "標題與圖片"
    for owner in (prs.slide_master, cover, content, only):
        for sh in list(owner.placeholders):
            kind = sh.placeholder_format.type
            if "DATE" in str(kind) or "FOOTER" in str(kind) or "SLIDE_NUMBER" in str(kind):
                sh._element.getparent().remove(sh._element)
    ink, gray = RGBColor(0x16, 0x15, 0x19), RGBColor(0x7A, 0x80, 0x86)

    def place(sh, x, y, w, h):
        sh.left, sh.top, sh.width, sh.height = Inches(x), Inches(y), Inches(w), Inches(h)

    def text(sh, size, bold, color, anchor, bullet=False):
        tf = sh.text_frame
        tf.vertical_anchor, tf.word_wrap = anchor, True
        for p in tf.paragraphs:
            p.alignment = PP_ALIGN.LEFT
        # 佈局上的字級寫在 lstStyle，新增的頁面才會套用
        body = sh._element.txBody
        lst = body.find("{http://schemas.openxmlformats.org/drawingml/2006/main}lstStyle")
        for child in list(lst):
            lst.remove(child)
        from lxml import etree

        a = "http://schemas.openxmlformats.org/drawingml/2006/main"
        lvl = etree.SubElement(lst, f"{{{a}}}lvl1pPr", algn="l", marL="285750" if bullet else "0", indent="-285750" if bullet else "0")
        if bullet:
            etree.SubElement(etree.SubElement(lvl, f"{{{a}}}buClr"), f"{{{a}}}srgbClr", val="EB5F09")
            etree.SubElement(lvl, f"{{{a}}}buChar", char="•")
        else:
            etree.SubElement(lvl, f"{{{a}}}buNone")
        d = etree.SubElement(lvl, f"{{{a}}}defRPr", sz=str(size * 100), b="1" if bold else "0")
        etree.SubElement(etree.SubElement(d, f"{{{a}}}solidFill"), f"{{{a}}}srgbClr", val=str(color))

    for lay in (prs.slide_master, content, only):
        for sh in lay.placeholders:
            if "TITLE" in str(sh.placeholder_format.type):
                place(sh, 0.6, 0.45, 9.9, 0.9)
                if lay is not prs.slide_master:
                    text(sh, 28, True, ink, MSO_ANCHOR.MIDDLE)
            else:
                place(sh, 0.6, 1.75, 12.1, 4.9)
                if lay is not prs.slide_master:
                    text(sh, 22, False, ink, MSO_ANCHOR.TOP, bullet=True)
    title, sub = list(cover.placeholders)[:2]
    place(title, 0.9, 2.5, 11.5, 1.5)
    text(title, 40, True, ink, MSO_ANCHOR.BOTTOM)
    place(sub, 0.9, 4.25, 11.5, 1.2)
    text(sub, 18, False, gray, MSO_ANCHOR.TOP)

    def bar(lay, x, y, w, h):
        # 佈局沒有 add_shape：先畫在暫用頁面，再搬過去
        s = tmp.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(x), Inches(y), Inches(w), Inches(h))
        s.fill.solid()
        s.fill.fore_color.rgb = RGBColor(0xEB, 0x5F, 0x09)
        s.line.fill.background()
        s._element.remove(s._element.find("{http://schemas.openxmlformats.org/presentationml/2006/main}style"))
        s._element.nvSpPr.cNvPr.set("id", "900")  # 編號在同一個佈局裡不能重複，否則 PowerPoint 會要求修復
        s.name = "橘色線"
        lay.shapes._spTree.append(s._element)

    tmp = prs.slides.add_slide(only)
    bar(cover, 0.9, 4.05, 1.6, 0.06)
    for lay in (content, only):
        bar(lay, 0.6, 1.4, 12.13, 0.03)
    sld = prs.slides._sldIdLst
    prs.part.drop_rel(sld[0].rId)
    sld.remove(sld[0])
    return prs, cover, content, only, Pt, Inches, RGBColor, gray


def build(title: str, subtitle: str, slides: list[dict], sources: list[dict], pictures: list[tuple[str, bytes]], flagged: set[str], notes: str,
          author: str = "") -> bytes:
    from PIL import Image

    prs, cover, content, only, Pt, Inches, RGBColor, gray = _setup()
    red = RGBColor(0xCF, 0x13, 0x22)
    src_pages = [sources[i : i + 10] for i in range(0, len(sources), 10)]
    total = 1 + len(slides) + len(pictures) + len(src_pages)
    marks = re.compile("|".join(re.escape(x) for x in sorted(flagged, key=len, reverse=True))) if flagged else None

    def runs(p, text: str, size=None):
        pos = 0
        for m in marks.finditer(text) if marks else ():
            if m.start() > pos:
                p.add_run().text = text[pos : m.start()]
            r = p.add_run()
            r.text = m.group(0)
            r.font.color.rgb = red
            pos = m.end()
        if pos < len(text) or not text:
            p.add_run().text = text[pos:]
        if size:
            for r in p.runs:
                r.font.size = Pt(size)

    def finish(s, no: int):
        big = no == 1
        if LOGO.exists():
            w = 2.4 if big else 1.7
            s.shapes.add_picture(str(LOGO), Inches(0.9 if big else 13.333 - 0.6 - w), Inches(0.8 if big else 0.62), width=Inches(w)).name = "公司商標"
        t = s.shapes.add_textbox(Inches(0.6), Inches(6.95), Inches(12.13), Inches(0.35))
        t.name, t.text_frame.word_wrap = "頁尾", True
        p = t.text_frame.paragraphs[0]
        r = p.add_run()
        r.text = f"CAMPOWER　內部資料・草稿待確認　{no} / {total}"
        r.font.size, r.font.color.rgb = Pt(11), gray
        s.notes_slide.notes_text_frame.text = notes[:12000]

    n = 1
    s = prs.slides.add_slide(cover)
    s.shapes.title.text = title
    s.placeholders[1].text = "\n".join(x for x in (subtitle, f"{utcnow().astimezone().strftime('%Y-%m-%d')}　{author}".strip()) if x)
    finish(s, n)
    for x in slides:
        n += 1
        s = prs.slides.add_slide(content)
        s.shapes.title.text = x["title"]
        tf = s.placeholders[1].text_frame
        for i, pt in enumerate(x["points"]):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            p.space_after = Pt(14)
            p.line_spacing = 1.15
            runs(p, pt)
        if marks and any(marks.search(p) for p in x["points"]):
            t = s.shapes.add_textbox(Inches(0.6), Inches(6.5), Inches(12.1), Inches(0.35))
            t.text_frame.word_wrap = True
            r = t.text_frame.paragraphs[0].add_run()
            r.text = "紅字在參考資料裡找不到，使用前請核對原文"
            r.font.size, r.font.color.rgb = Pt(12), red
        finish(s, n)
    for label, png in pictures:
        n += 1
        s = prs.slides.add_slide(only)
        s.shapes.title.text = label
        for p in s.shapes.title.text_frame.paragraphs:
            for r in p.runs:
                r.font.size = Pt(20)
        w, h = Image.open(io.BytesIO(png)).size
        k = min(12.1 / w, 5.05 / h)
        pic = s.shapes.add_picture(io.BytesIO(png), Inches(0.6 + (12.1 - w * k) / 2), Inches(1.65 + (5.05 - h * k) / 2), Inches(w * k), Inches(h * k))
        pic.name = label
        pic.line.color.rgb, pic.line.width = RGBColor(0xD0, 0xD4, 0xD8), Pt(0.75)
        pic._element.nvPicPr.cNvPr.set("descr", label)
        finish(s, n)
    for group in src_pages:
        n += 1
        s = prs.slides.add_slide(content)
        s.shapes.title.text = "資料來源"
        tf = s.placeholders[1].text_frame
        for i, x in enumerate(group):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            p.space_after = Pt(6)
            pr = p._p.get_or_add_pPr()
            pr.set("marL", "0")
            pr.set("indent", "0")
            pr.append(pr.makeelement("{http://schemas.openxmlformats.org/drawingml/2006/main}buNone", {}))
            r = p.add_run()
            r.text = f"[{x['n']}] {source_label(x)}"
            r.font.size = Pt(16)
        finish(s, n)
    package = prs.part.package
    for rid in [k for k, r in package._rels.items() if r.reltype.endswith("/thumbnail")]:  # 預設範本的縮圖，內容不對
        package._rels.pop(rid)
    prs.core_properties.title, prs.core_properties.author = title, author
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()

"""P102：公司識別（PDF 頁首商標、表頭底色、色碼與前端一致、不套用的輸出）。"""

import io
import re
from pathlib import Path

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader

from app.services import pdf_brand, ship_docs
from tests.test_lube_p101 import oils, ok, spec
from tests.test_ship_docs import machine, make_wi, setup
from tests.test_transmittals import add, create, recipient, release, upload

ROOT = Path(__file__).resolve().parents[2]
SERVICES = ROOT / "backend/app/services"
FRONT = ROOT / "frontend"


def reader(data: bytes) -> PdfReader:
    assert data[:4] == b"%PDF"
    return PdfReader(io.BytesIO(data))


def logos(page) -> int:
    """這一頁上幾張公司商標（以原始像素尺寸辨識）。"""
    x = page["/Resources"].get("/XObject")
    return sum(1 for o in (x.get_object().values() if x else []) if (o.get_object().get("/Width"), o.get_object().get("/Height")) == (952, 250))


def test_header_on_every_page_and_keeps_callback():
    from reportlab.platypus import PageBreak

    st = ship_docs._styles()
    buf, doc = ship_docs._doc("測試", "康普")
    pages = []
    story = [ship_docs._p("第一頁", st["title"]), PageBreak(), ship_docs._p("第二頁", st["title"])]
    pdf_brand.build(doc, story, lambda c, d: pages.append(d.page))
    r = reader(buf.getvalue())
    assert pages == [1, 2] and [logos(p) for p in r.pages] == [1, 1]
    # 內文從頁首細線之下開始
    from reportlab.lib.units import mm

    assert doc.topMargin >= (pdf_brand.TOP + pdf_brand.LOGO_H + 1.6) * mm + 2 * mm


def test_all_reports_use_brand_header():
    """新的報告要用 pdf_brand.build；操作手冊有自己的封面與頁首。"""
    bare = [p.name for p in SERVICES.rglob("*.py") if re.search(r"\bdoc\.build\(", p.read_text(encoding="utf-8"))]
    assert bare == ["pdf_brand.py"]
    # 疊在圖面或固定尺寸標籤上的輸出不套用
    for n in ("watermark.py", "approval_stamp.py", "gauges.py"):
        assert "pdf_brand" not in (SERVICES / n).read_text(encoding="utf-8")


def test_reports_have_logo_and_text(client, admin, make_user):
    eng = make_user("eng")
    top, outline, worm, manual = setup(client, admin)
    m = machine(client, admin, top)
    gear, alt, grease = oils(client, eng)
    ok(client.put(f"/api/lube/specs/{top['id']}", headers=eng, json=spec(gear, grease)))
    chart = f"/api/machines/{m['id']}/lube/chart.pdf"
    r = reader(client.get(chart, headers=eng).content)
    assert len(r.pages) == 1 and logos(r.pages[0]) == 1 and "潤滑保養表" in r.pages[0].extract_text()
    ok(client.put(f"/api/machines/{m['id']}", headers=admin, json={"doc_lang": "en"}))
    r = reader(client.get(chart, headers=eng).content)
    assert len(r.pages) == 1 and logos(r.pages[0]) == 1 and "Lubrication Chart" in r.pages[0].extract_text()

    wi = make_wi(client, admin, top["id"], [{"title": "加注潤滑油", "checks": [{"key": "a", "label": "外觀", "kind": "check"}]}])
    r = reader(client.get(f"/api/assembly/instructions/{wi['id']}/pdf", headers=eng).content)
    assert logos(r.pages[0]) == 1 and wi["number"] in r.pages[0].extract_text()


def test_transmittal_cover_but_not_drawing(client, admin, make_user):
    eng = make_user("eng1")
    doc = upload(client, eng, "RSH320AB0000", "主殼")
    release(client, admin, doc)
    t = create(client, eng, recipient_id=recipient(client, eng, "甲精密")["id"], purpose="for_approval", subject="送審圖")
    add(client, eng, t, doc)
    r = reader(client.get(f"/api/transmittals/{t['id']}/cover.pdf", headers=eng).content)
    assert logos(r.pages[0]) == 1 and "發圖單" in r.pages[0].extract_text()
    preview = client.post("/api/watermark/preview", headers=admin, json={"company": "康普"})
    assert preview.status_code == 200 and all(logos(p) == 0 for p in reader(preview.content).pages)


def test_excel_head(client, admin):
    data = client.get("/api/items/export.xlsx", headers=admin).content
    c = load_workbook(io.BytesIO(data)).worksheets[0].cell(1, 1)
    assert c.fill.fgColor.rgb.endswith(pdf_brand.XLSX_HEAD_DARK)


def lum(h: str) -> float:
    c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def contrast(a: str, b: str) -> float:
    x, y = sorted((lum(a), lum(b)))
    return (y + 0.05) / (x + 0.05)


@pytest.mark.skipif(not FRONT.exists(), reason="沒有前端原始碼")
def test_frontend_colors():
    brand = dict(re.findall(r'(\w+): "(#[0-9A-Fa-f]{6})"', (FRONT / "src/lib/brand.ts").read_text(encoding="utf-8")))
    css = dict(re.findall(r"--cp-(\w+): (#[0-9a-f]{6})", (FRONT / "src/app/globals.css").read_text(encoding="utf-8")))
    for k, v in {"orange": "orange", "accent": "action", "link": "link", "ink": "ink", "mist": "mist", "head": "head"}.items():
        assert css[k].lower() == brand[v].lower(), k
    assert brand["orange"] == pdf_brand.ORANGE and brand["head"] == pdf_brand.HEAD_BG
    pairs = [(brand["action"], "#FFFFFF"), (brand["actionHover"], "#FFFFFF"), (brand["link"], "#FFFFFF"), (brand["link"], brand["mist"]),
             (brand["link"], css["tint"]), (brand["text"], brand["head"]), (brand["muted"], brand["mist"]),
             ("#FFFFFF", brand["slate"]), ("#FFFFFF", brand["slateHover"]),
             (brand["orange"], brand["ink"])]
    for a, b in pairs:
        assert contrast(a, b) >= 4.5, (a, b, round(contrast(a, b), 2))
    for n in ("logo-dark", "logo-light", "mark-dark", "mark-light"):
        assert (FRONT / f"public/brand/{n}.svg").exists()
    assert pdf_brand.LOGO.exists()

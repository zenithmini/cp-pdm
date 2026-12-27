"""P107：看圖問答（選頁、框選）與簡報。"""

import io

import pytest
from PIL import Image
from pptx import Presentation

from app.config import get_settings
from app.db import SessionLocal
from app.models import DocumentVersion
from app.services.ai import page_images, providers, slides
from tests.pdf_helpers import make_pdf
from tests.test_p107_chat import A, Script, ask, bot, key, lib, ok, set_ai  # noqa: F401

ANSWER = """## 鎖附扭力
- M8 螺栓 **25 N·m** [1]
- 建議再確認 40 N·m

| 尺寸 | 扭力 |
|---|---|
| M8 | 25 N·m |
| M10 | 49 N·m |

## 注意事項
1. 依對角順序鎖附
2. 分三次鎖到指定扭力
3. 重新確認
4. 記錄
5. 簽名
"""


def vid(doc):
    with SessionLocal() as db:
        return db.query(DocumentVersion).filter_by(document_id=doc["id"]).order_by(DocumentVersion.id.desc()).first().id


def quadrants() -> bytes:
    """左上紅、右上綠、左下藍、右下黑的圖，用來確認裁切方向。"""
    img = Image.new("RGB", (800, 600), "black")
    for box, c in (((0, 0, 400, 300), "red"), ((400, 0, 800, 300), "lime"), ((0, 300, 400, 600), "blue")):
        img.paste(c, box)
    buf = io.BytesIO()
    img.save(buf, "PDF")
    return buf.getvalue()


def test_crop_region_and_resolution(client, admin):
    from tests.test_ai_index_qa import upload_file

    d = upload_file(client, admin, "RSH320AD0000", "四象限", "drawing_2d", "q.pdf", quadrants())
    with SessionLocal() as db:
        v = db.get(DocumentVersion, vid(d))
        for box, color in (([0.05, 0.05, 0.45, 0.45], (255, 0, 0)), ([0.55, 0.05, 0.95, 0.45], (0, 255, 0)), ([0.05, 0.55, 0.45, 0.95], (0, 0, 255))):
            img = Image.open(io.BytesIO(page_images.render(db, v, 0, box)))
            px = img.convert("RGB").getpixel((img.width // 2, img.height // 2))
            assert all(abs(a - b) < 40 for a, b in zip(px, color)), (box, px)
            # 800×600 的頁面取 40%：以 300 DPI 轉圖，比原頁 72 DPI 清楚
            assert abs(img.width - 800 * 0.4 * 300 / 72) < 3 and abs(img.height - 600 * 0.4 * 300 / 72) < 3
        whole = Image.open(io.BytesIO(page_images.render(db, v, 0, None)))
        assert max(whole.size) <= page_images.LONG_SIDE + 1


def test_ask_with_images(client, admin, lib, bot):  # noqa: F811
    v = vid(lib["dwg"])
    set_ai(client, admin, provider="openai")
    providers.override("openai", bot)
    t = ask(client, admin, "孔徑是多少？", images=[{"version_id": v, "page": 0}, {"version_id": v, "page": 0, "box": [0.6, 0.6, 0.1, 0.2]}])
    assert t["status"] == "done" and t["checks"] == []  # 看圖不自動核對，畫面固定提醒看原圖
    parts = bot.calls[0]["parts"]
    assert sum(p["kind"] == "image" for p in parts) == 2 and any("框選範圍" in p.get("text", "") for p in parts)
    assert t["images"][1]["box"] == [0.1, 0.2, 0.6, 0.6]
    r = client.get(t["images"][1]["url"], headers=admin)
    assert r.status_code == 200 and r.content[:4] == b"\x89PNG"

    one = {"version_id": v, "page": 0}
    ask(client, admin, "太多", 422, images=[one] * 5)
    ask(client, admin, "沒有這頁", 422, images=[{"version_id": v, "page": 9}])
    ask(client, admin, "太小", 422, images=[{**one, "box": [0.1, 0.1, 0.101, 0.5]}])
    ask(client, admin, "沒有版本", 404, images=[{"version_id": 999, "page": 0}])


def test_images_follow_policy(client, admin, lib, bot):  # noqa: F811
    v = vid(lib["dwg"])
    providers.override("openai", bot)
    set_ai(client, admin, provider="openai", cloud_data=["standard", "catalog"])
    t = ask(client, admin, "孔徑？", images=[{"version_id": v, "page": 0}])
    assert t["status"] == "error" and "圖面與其他文件" in t["error"] and bot.calls == []
    # 規範的頁面可以送
    assert ask(client, admin, "這張表？", images=[{"version_id": vid(lib["std"]), "page": 0}])["status"] == "done"


def test_outline_rules():
    out = slides.outline(ANSWER)
    assert [s["title"] for s in out] == ["鎖附扭力", "注意事項", "注意事項"]
    assert out[0]["points"] == ["M8 螺栓 25 N·m [1]", "建議再確認 40 N·m", "M8；扭力：25 N·m", "M10；扭力：49 N·m"]
    assert len(out[1]["points"]) == 4 and out[2]["points"] == ["簽名"]
    long = "滾子從動件的預壓量依規範要求調整，" * 12 + "軸承型號 HR30208J 不可拆開"
    pts = [p for s in slides.outline(long) for p in s["points"]]
    assert all(len(p) <= slides.MAX_CHARS for p in pts)
    assert "".join(pts).replace(" ", "") == long.replace(" ", "") and any("HR30208J" in p for p in pts)


def test_slides_from_two_answers(client, admin, lib, bot):  # noqa: F811
    set_ai(client, admin, provider="openai")
    providers.override("openai", bot)
    bot.answer = ANSWER
    t = ask(client, admin, "M8 螺栓鎖附扭力？")
    cid = t["conversation_id"]
    bot.answer = "孔位在上視圖 [1]"
    t2 = ask(client, admin, "主殼的螺栓孔？", conversation_id=cid,
             images=[{"version_id": vid(lib["dwg"]), "page": 0, "box": [0, 0, 0.5, 0.5]}])
    ids = [t["id"], t2["id"]]
    d = ok(client.post(f"{A}/{cid}/slides/outline", headers=admin, json={"turn_ids": ids}))
    assert len(d["slides"]) == 4 and d["checks"] and d["dropped"] == 0 and len(d["pictures"]) == 1
    assert d["sources"][0]["has_page"] is True and "STD-001" in d["sources"][0]["label"]
    body = {"turn_ids": ids, "title": "螺栓鎖附", "subtitle": d["subtitle"], "slides": d["slides"],
            "sources": [1], "pictures": [d["pictures"][0]["key"]]}
    r = client.post(f"{A}/{cid}/slides", headers=admin, json=body)
    assert r.status_code == 200, r.text
    prs = Presentation(io.BytesIO(r.content))
    # 封面 + 4 頁內容 + 圖面截圖 + 來源截圖 + 資料來源
    assert len(prs.slides) == 8 and prs.slide_width > prs.slide_height
    text = [[sh.text_frame.text for sh in s.shapes if sh.has_text_frame] for s in prs.slides]
    assert "螺栓鎖附" in text[0] and any("M8 螺栓 25 N·m [1]" in x for x in text[1])
    assert all(any("草稿待確認" in x for x in s) for s in text) and any("8 / 8" in x for x in text[-1])
    assert "STD-001" in " ".join(text[-1])
    assert "原回答" in prs.slides[1].notes_slide.notes_text_frame.text and "STD-001" in prs.slides[1].notes_slide.notes_text_frame.text
    assert sum(sh.shape_type == 13 for s in list(prs.slides)[5:7] for sh in s.shapes) == 4  # 商標與截圖
    red = [r_.text for sh in prs.slides[1].shapes if sh.has_text_frame for p in sh.text_frame.paragraphs for r_ in p.runs
           if r_.font.color and r_.font.color.type and str(r_.font.color.rgb) == "CF1322"]
    assert "40 N·m" in red and "25 N·m" not in red
    assert prs.slides[1].shapes.title.text == "鎖附扭力"
    # 圖形編號重複時 PowerPoint 會要求修復檔案
    for part in [*prs.slides, *prs.slide_layouts, prs.slide_master]:
        used = [sh.shape_id for sh in part.shapes]
        assert len(used) == len(set(used))

    for bad in ({"turn_ids": []}, {"slides": []}, {"title": ""}, {"sources": [9]}, {"slides": [{"title": "x", "points": ["1"] * 5}]},
                {"slides": [{"title": "x", "points": ["長" * 81]}]}, {"slides": [{"title": "x", "points": ["a"]}] * 13}):
        assert client.post(f"{A}/{cid}/slides", headers=admin, json={**body, **bad}).status_code == 422, bad

    # 來源改版後擋下
    s = lib["std"]["id"]
    ok(client.post(f"/api/documents/{s}/checkout", headers=admin))
    ok(client.post(f"/api/documents/{s}/checkin", headers=admin, files={"file": ("s.pdf", make_pdf(["M8 改為 28 N·m"]))}), 201)
    r = client.post(f"{A}/{cid}/slides", headers=admin, json=body)
    assert r.status_code == 409 and "新版" in r.json()["detail"]


def test_slides_only_own_and_done(client, admin, make_user, lib, bot):  # noqa: F811
    set_ai(client, admin, provider="openai")
    providers.override("openai", bot)
    t = ask(client, admin, "M8 扭力")
    amy = make_user("amy")
    assert client.post(f"{A}/{t['conversation_id']}/slides/outline", headers=amy, json={"turn_ids": [t["id"]]}).status_code == 404
    assert client.post(f"{A}/{t['conversation_id']}/slides/outline", headers=admin, json={"turn_ids": [999]}).status_code == 422


@pytest.mark.parametrize("on", [True, False])
def test_page_image_stamp(client, admin, lib, on):  # noqa: F811
    from app.services import watermark

    with SessionLocal() as db:
        cfg = watermark.get(db)
        v = db.get(DocumentVersion, vid(lib["dwg"]))
        from app.models import SystemSetting, User

        row = db.get(SystemSetting, "watermark") or SystemSetting(key="watermark")
        row.value = {**cfg, "enabled": on}
        db.add(row)
        db.commit()
        plain, shown = page_images.render(db, v, 0, None, 800), page_images.shown(db, db.get(User, 1), v, 0, None, 800)
        a, b = Image.open(io.BytesIO(plain)), Image.open(io.BytesIO(shown))
        assert (b.height > a.height) is on and a.width == b.width
    assert get_settings()

"""P12：掃描 PDF 文字辨識（OCR）、檔案內容與文件庫內容搜尋。"""

import io
import json

import pytest

from app.services import content
from tests.pdf_helpers import make_pdf

TEXT_PAGE = "設計規範 表面處理\n不鏽鋼零件一律鈍化處理，鋁件採陽極處理。"


def image_pdf(n: int = 1, text: str = "", size=(600, 300), font_size: int = 0) -> bytes:
    """只有圖片、沒有文字層的 PDF（模擬掃描檔）。"""
    from PIL import Image, ImageDraw, ImageFont

    imgs = []
    for _ in range(n):
        img = Image.new("RGB", size, "white")
        if text:
            font = ImageFont.load_default(size=font_size or 40)
            ImageDraw.Draw(img).text((40, size[1] // 3), text, fill="black", font=font)
        imgs.append(img)
    buf = io.BytesIO()
    imgs[0].save(buf, "PDF", save_all=True, append_images=imgs[1:], resolution=150)
    return buf.getvalue()


def mixed_pdf() -> bytes:
    """第 1 頁有文字層、第 2 頁是掃描圖。"""
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(make_pdf([TEXT_PAGE]))
    pdf.import_pages(pdfium.PdfDocument(image_pdf(1)))
    buf = io.BytesIO()
    pdf.save(buf)
    return buf.getvalue()


@pytest.fixture
def fake_ocr(monkeypatch):
    calls = []

    def engine(db, png, cfg):
        calls.append(len(png))
        return f"掃描頁 SUS304 支架 鎖附扭力 30 N·m 第{len(calls)}次辨識"

    monkeypatch.setattr(content, "ocr_image", engine)
    return calls


def upload(client, headers, number, title, doc_type, filename, data):
    r = client.post(
        "/api/documents", headers=headers, data={"title": title, "doc_type": doc_type, "doc_number": number}, files={"file": (filename, data)}
    )
    assert r.status_code == 201, r.text
    return r.json()


def versions(client, headers, doc):
    return client.get(f"/api/documents/{doc['id']}/versions", headers=headers).json()


def set_ai(client, admin, **cfg):
    r = client.put("/api/ai/settings", headers=admin, json=cfg)
    assert r.status_code == 200, r.text
    return r.json()


def search(client, headers, q, content_flag=True):
    r = client.get("/api/documents", headers=headers, params={"q": q, "content": content_flag})
    assert r.status_code == 200, r.text
    return r.json()["items"]


# ---------------------------------------------------------------- 抽取與 OCR


def test_mixed_pdf_ocr_only_scanned_page(client, admin, fake_ocr):
    doc = upload(client, admin, "STD-001", "表面處理規範", "standard", "std.pdf", mixed_pdf())
    v = versions(client, admin, doc)[0]
    assert v["content_status"] == "ocr" and v["content_pages"] == 2 and v["ocr_pages"] == 1
    assert len(fake_ocr) == 1

    # 再跑一次索引不會重複 OCR
    from app.services.ai.index import run_reindex

    run_reindex(doc["id"])
    assert len(fake_ocr) == 1

    # 管理員「重新辨識」會重做
    r = client.post(f"/api/documents/{doc['id']}/versions/{v['id']}/content", headers=admin)
    assert r.status_code == 200, r.text
    assert len(fake_ocr) == 2
    assert versions(client, admin, doc)[0]["content_status"] == "ocr"


def test_redo_content_admin_only(client, admin, make_user, fake_ocr):
    doc = upload(client, admin, "STD-001", "表面處理規範", "standard", "std.pdf", mixed_pdf())
    v = versions(client, admin, doc)[0]
    eng = make_user("eng")
    assert client.post(f"/api/documents/{doc['id']}/versions/{v['id']}/content", headers=eng).status_code == 403


def test_max_pages_partial(client, admin, fake_ocr):
    set_ai(client, admin, ocr={"max_pages": 1})
    doc = upload(client, admin, "DWG-A00", "舊圖", "drawing_2d", "old.pdf", image_pdf(3))
    v = versions(client, admin, doc)[0]
    assert v["content_status"] == "partial" and v["ocr_pages"] == 1
    assert len(fake_ocr) == 1


def test_engine_off_no_text(client, admin, fake_ocr):
    set_ai(client, admin, ocr={"engine": "off"})
    doc = upload(client, admin, "DWG-A00", "舊圖", "drawing_2d", "old.pdf", image_pdf(1))
    assert versions(client, admin, doc)[0]["content_status"] == "no_text"
    assert fake_ocr == []


def test_engine_error_marks_failed(client, admin, monkeypatch):
    def boom(db, png, cfg):
        raise content.OcrError("伺服器沒有安裝 Tesseract")

    monkeypatch.setattr(content, "ocr_image", boom)
    doc = upload(client, admin, "DWG-A00", "舊圖", "drawing_2d", "old.pdf", image_pdf(1))
    assert versions(client, admin, doc)[0]["content_status"] == "failed"
    st = client.get("/api/system/status", headers=admin).json()
    item = next(i for i in st["items"] if i["key"] == "ocr")
    assert item["detail"]["counts"]["failed"] == 1


def test_text_files_and_unsupported(client, admin, fake_ocr):
    doc = upload(client, admin, "NOTE-A00", "說明", "other", "note.txt", "安裝說明：先鎖 M6 螺絲".encode())
    v = versions(client, admin, doc)[0]
    assert v["content_status"] == "text" and v["content_pages"] == 1
    dwg = upload(client, admin, "RSH320AC0000", "底座", "drawing_2d", "RSH320AC0000.dwg", b"dwg-1")
    assert versions(client, admin, dwg)[0]["content_status"] == "unsupported"
    assert fake_ocr == []


def test_cad_rendition_pdf_is_used(client, admin, fake_ocr):
    key = client.post("/api/api-keys", headers=admin, json={"name": "CAD Worker", "scopes": ["cad_worker"]}).json()["key"]
    worker = {"X-API-Key": key}
    dwg = upload(client, admin, "RSH320AC0000", "底座", "drawing_2d", "RSH320AC0000.dwg", b"dwg-1")
    assert versions(client, admin, dwg)[0]["content_status"] == "unsupported"
    job = client.post("/api/cad/jobs/claim", headers=worker, json={"worker_name": "pc", "kinds": []}).json()
    r = client.post(
        f"/api/cad/jobs/{job['id']}/complete",
        headers=worker,
        data={"attempt": str(job["attempt"]), "result": json.dumps({})},
        files={"pdf": ("x.pdf", image_pdf(1))},
    )
    assert r.status_code == 200, r.text
    v = versions(client, admin, dwg)[0]
    assert v["content_status"] == "ocr" and v["ocr_pages"] == 1
    items = search(client, admin, "SUS304")
    assert [i["id"] for i in items] == [dwg["id"]] and items[0]["content_hit"]["page"] == 1


# ---------------------------------------------------------------- 文件庫內容搜尋


def test_content_search_snippet_and_latest_only(client, admin, fake_ocr):
    doc = upload(client, admin, "STD-001", "表面處理規範", "standard", "std.pdf", mixed_pdf())
    upload(client, admin, "STD-002", "其他規範", "standard", "o.pdf", make_pdf(["焊接規範 全部焊道需目視檢查並記錄結果，不合格者重新施焊"]))

    assert search(client, admin, "SUS304", content_flag=False) == []
    items = search(client, admin, "SUS304")
    assert [i["id"] for i in items] == [doc["id"]]
    hit = items[0]["content_hit"]
    assert hit["page"] == 2 and "SUS304" in hit["snippet"]
    # 文字層的內容也搜得到
    assert search(client, admin, "鈍化")[0]["content_hit"]["page"] == 1
    # 名稱符合但內容不符合時沒有片段
    named = search(client, admin, "表面處理規範")
    assert named[0]["id"] == doc["id"]

    # 新版本不含這個字後，就搜不到（只搜最新版本）
    assert client.post(f"/api/documents/{doc['id']}/checkout", headers=admin).status_code == 200
    r = client.post(f"/api/documents/{doc['id']}/checkin", headers=admin, files={"file": ("std.pdf", make_pdf([TEXT_PAGE]))})
    assert r.status_code == 201, r.text
    assert search(client, admin, "SUS304") == []


def test_scanned_standard_used_in_qa(client, admin, fake_ocr):
    set_ai(client, admin, provider="fake")
    doc = upload(client, admin, "STD-001", "支架規範", "standard", "std.pdf", mixed_pdf())
    st = client.get("/api/ai/index", headers=admin).json()
    assert st["versions"].get("done") == 1
    out = client.post("/api/ai/ask", headers=admin, json={"question": "SUS304 支架 鎖附扭力"}).json()
    top = out["sources"][0]
    assert top["document_id"] == doc["id"] and top["page"] == 2 and "30 N·m" in top["text"]


# ---------------------------------------------------------------- AI 引擎與設定


def test_ai_engine_records_usage(client, admin):
    from app.db import SessionLocal
    from app.models import AiRequest

    set_ai(client, admin, provider="off", features={"ocr": "fake"}, ocr={"engine": "ai"})
    doc = upload(client, admin, "DWG-A00", "舊圖", "drawing_2d", "old.pdf", image_pdf(1))
    v = versions(client, admin, doc)[0]
    assert v["content_status"] == "ocr"
    with SessionLocal() as db:
        rows = db.query(AiRequest).all()
        assert [(r.feature, r.provider) for r in rows] == [("ocr", "fake")]


def test_ai_engine_requires_vision_provider(client, admin):
    r = client.put("/api/ai/settings", headers=admin, json={"provider": "manual", "ocr": {"engine": "ai"}})
    assert r.status_code == 422 and "不能讀圖片" in r.json()["detail"]
    r = client.put("/api/ai/settings", headers=admin, json={"ocr": {"engine": "magic"}})
    assert r.status_code == 422
    r = client.put("/api/ai/settings", headers=admin, json={"ocr": {"max_pages": 0}})
    assert r.status_code == 422
    r = client.put("/api/ai/settings", headers=admin, json={"ocr": {"languages": "chi_tra; rm -rf"}})
    assert r.status_code == 422
    out = client.get("/api/ai/settings", headers=admin).json()
    assert out["config"]["ocr"]["engine"] == "local" and "local" in out["ocr_engines"]
    assert next(p for p in out["providers"] if p["name"] == "claude")["vision"] is True


def test_backfill_only_missing(client, admin, make_user, fake_ocr):
    from app.db import SessionLocal
    from app.models import DocumentVersion

    a = upload(client, admin, "DWG-A00", "舊圖 A", "drawing_2d", "a.pdf", image_pdf(1))
    upload(client, admin, "DWG-B00", "舊圖 B", "drawing_2d", "b.pdf", image_pdf(1))
    assert len(fake_ocr) == 2
    # 模擬 NAS 匯入時沒有處理的文件
    with SessionLocal() as db:
        v = db.query(DocumentVersion).filter(DocumentVersion.document_id == a["id"]).one()
        v.content_status = ""
        db.info["pdm_skip_index"] = True
        db.commit()

    eng = make_user("eng")
    assert client.post("/api/system/content-index", headers=eng, json={"only_missing": True}).status_code == 403
    r = client.post("/api/system/content-index", headers=admin, json={"only_missing": True})
    assert r.status_code == 200 and r.json()["scheduled"] == 1
    assert len(fake_ocr) == 3

    r = client.post("/api/system/content-index", headers=admin, json={"only_missing": False})
    assert r.json()["scheduled"] == 2
    assert len(fake_ocr) == 5
    counts = client.get("/api/system/content-index", headers=admin).json()["counts"]
    assert counts == {"ocr": 2}


# ---------------------------------------------------------------- 真實 Tesseract


@pytest.mark.skipif(not content.tesseract_path(), reason="沒有安裝 Tesseract")
def test_real_tesseract(client, admin):
    doc = upload(
        client, admin, "DWG-A00", "支架", "drawing_2d", "scan.pdf", image_pdf(1, "SUS304 BRACKET", size=(1400, 300), font_size=90)
    )
    v = versions(client, admin, doc)[0]
    assert v["content_status"] == "ocr", v
    items = search(client, admin, "BRACKET")
    assert [i["id"] for i in items] == [doc["id"]] and "BRACKET" in items[0]["content_hit"]["snippet"]
    st = client.get("/api/system/status", headers=admin).json()
    item = next(i for i in st["items"] if i["key"] == "ocr")
    assert item["status"] == "ok" and "tesseract" in item["message"].lower()

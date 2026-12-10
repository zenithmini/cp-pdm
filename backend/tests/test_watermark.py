"""P13：圖面浮水印與下載權限。"""

import hashlib
import io
import json
import zipfile

import pypdfium2 as pdfium
import pytest

from app.services import watermark
from tests.pdf_helpers import make_pdf

DRAWING = make_pdf(["馬達支架 組立圖\n材質 SS400 表面處理 黑染"])


def pdf_text(data: bytes) -> str:
    pdf = pdfium.PdfDocument(data)
    try:
        return "\n".join(pdf[i].get_textpage().get_text_bounded() for i in range(len(pdf)))
    finally:
        pdf.close()


def upload(client, headers, number, title, doc_type, filename, data):
    r = client.post(
        "/api/documents", headers=headers, data={"title": title, "doc_type": doc_type, "doc_number": number}, files={"file": (filename, data)}
    )
    assert r.status_code == 201, r.text
    return r.json()


def latest(client, headers, doc):
    return client.get(f"/api/documents/{doc['id']}/versions", headers=headers).json()[0]


def dl(client, headers, doc, v, **params):
    return client.get(f"/api/documents/{doc['id']}/versions/{v['id']}/download", headers=headers, params=params)


def set_wm(client, admin, **cfg):
    r = client.put("/api/watermark/settings", headers=admin, json=cfg)
    assert r.status_code == 200, r.text
    return r.json()["config"]


@pytest.fixture
def users(make_user):
    return {"eng": make_user("eng"), "view": make_user("view", role="viewer")}


@pytest.fixture
def drawing(client, admin):
    set_wm(client, admin, company="測試設計公司")
    return upload(client, admin, "RSH320AB0000", "馬達支架", "drawing_2d", "RSH320AB0000.pdf", DRAWING)


# ---------------------------------------------------------------- 蓋印內容


def test_download_has_watermark(client, admin, users, drawing):
    v = latest(client, admin, drawing)
    assert v["watermark_state"] == "unreleased"
    r = dl(client, users["view"], drawing, v)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    text = pdf_text(r.content)
    assert "未發行" in text and "View" in text and "測試設計公司" in text and "RSH320AB0000" in text
    assert "馬達支架 組立圖" in text  # 原內容還在
    # 預覽也有
    r = dl(client, users["view"], drawing, v, inline="true")
    assert r.headers["content-disposition"].startswith("inline") and "未發行" in pdf_text(r.content)
    logs = client.get("/api/audit", headers=admin, params={"action": "download"}).json()["items"]
    assert logs and logs[0]["detail"].get("watermark") is True


def test_state_labels(client, admin, users, drawing):
    doc_id = drawing["id"]
    assert client.post(f"/api/documents/{doc_id}/release", headers=admin).status_code == 200
    v0 = latest(client, admin, drawing)
    assert v0["watermark_state"] == "released" and "受控文件" in pdf_text(dl(client, users["view"], drawing, v0).content)

    assert client.post(f"/api/documents/{doc_id}/revise", headers=admin, json={"comment": "改版"}).status_code == 200
    assert client.post(f"/api/documents/{doc_id}/checkout", headers=admin).status_code == 200
    r = client.post(f"/api/documents/{doc_id}/checkin", headers=admin, files={"file": ("a.pdf", make_pdf(["馬達支架 改版後的組立圖內容"]))})
    assert r.status_code == 201, r.text
    assert client.post(f"/api/documents/{doc_id}/release", headers=admin).status_code == 200
    vs = client.get(f"/api/documents/{doc_id}/versions", headers=admin).json()
    old = next(x for x in vs if x["id"] == v0["id"])
    assert old["watermark_state"] == "superseded"
    assert "舊版・僅供參考" in pdf_text(dl(client, users["view"], drawing, old).content)

    assert client.post(f"/api/documents/{doc_id}/obsolete", headers=admin).status_code == 200
    assert "作廢" in pdf_text(dl(client, users["view"], drawing, vs[0]).content)


def test_custom_text_and_rotated_page(client, admin, users):
    import pypdf

    w = pypdf.PdfWriter()
    w.add_blank_page(842, 595)
    w.pages[0].rotate(90)
    buf = io.BytesIO()
    w.write(buf)
    set_wm(client, admin, stamp="{company} 內部使用", footer="下載人：{username}（{date}）", company="甲公司", labels={"unreleased": "審查中"})
    doc = upload(client, admin, "RSH320AC0000", "底座", "drawing_2d", "b.pdf", buf.getvalue())
    text = pdf_text(dl(client, users["view"], doc, latest(client, admin, doc)).content)
    assert "甲公司 內部使用" in text and "下載人：view" in text and "審查中" not in text


# ---------------------------------------------------------------- 原檔權限


def test_original_only_for_engineers(client, admin, users, drawing):
    v = latest(client, admin, drawing)
    r = dl(client, users["eng"], drawing, v, original="true")
    assert r.status_code == 200 and hashlib.sha256(r.content).hexdigest() == v["sha256"]
    assert dl(client, users["view"], drawing, v, original="true").status_code == 403
    logs = client.get("/api/audit", headers=admin, params={"action": "download_original"}).json()["items"]
    assert len(logs) == 1 and logs[0]["user"]["username"] == "eng"


def test_cad_original_blocked_for_viewer(client, admin, users):
    dwg = upload(client, admin, "RSH320AD0000", "外殼", "drawing_2d", "RSH320AD0000.dwg", b"dwg-data")
    step = upload(client, admin, "RSH320AE0000", "外殼 3D", "model_3d", "RSH320AE0000.step", b"ISO-10303-21;")
    v = latest(client, admin, dwg)
    r = dl(client, users["view"], dwg, v)
    assert r.status_code == 403 and "PDF" in r.json()["detail"]
    assert dl(client, users["view"], dwg, v, inline="true").status_code == 403  # DWG 不能線上預覽
    assert dl(client, users["eng"], dwg, v).content == b"dwg-data"
    sv = latest(client, admin, step)
    assert dl(client, users["view"], step, sv, inline="true").status_code == 200  # 3D 預覽可以
    assert dl(client, users["view"], step, sv).status_code == 403

    # CAD Worker 轉出的 PDF 蓋浮水印
    key = client.post("/api/api-keys", headers=admin, json={"name": "CAD Worker", "scopes": ["cad_worker"]}).json()["key"]
    worker = {"X-API-Key": key}
    while True:
        job = client.post("/api/cad/jobs/claim", headers=worker, json={"worker_name": "pc", "kinds": []}).json()
        files = {"pdf": ("x.pdf", DRAWING)} if job["kind"] == "dwg" else {}
        r = client.post(
            f"/api/cad/jobs/{job['id']}/complete", headers=worker, data={"attempt": str(job["attempt"]), "result": json.dumps({})}, files=files
        )
        assert r.status_code == 200, r.text
        if files:
            break
    url = f"/api/documents/{dwg['id']}/versions/{v['id']}/rendition/pdf"
    r = client.get(url, headers=users["view"], params={"download": "true"})
    assert r.status_code == 200 and "未發行" in pdf_text(r.content)
    assert client.get(url, headers=users["view"], params={"original": "true"}).status_code == 403


def test_broken_pdf(client, admin, users):
    doc = upload(client, admin, "RSH320AF0000", "壞檔", "drawing_2d", "bad.pdf", b"%PDF-1.4 broken")
    v = latest(client, admin, doc)
    r = dl(client, users["view"], doc, v)
    assert r.status_code == 422 and "浮水印" in r.json()["detail"]
    assert dl(client, users["eng"], doc, v).content == b"%PDF-1.4 broken"


# ---------------------------------------------------------------- 設定


def test_settings(client, admin, users, drawing):
    assert client.get("/api/watermark/settings", headers=users["eng"]).status_code == 403
    assert client.put("/api/watermark/settings", headers=users["eng"], json={}).status_code == 403
    r = client.put("/api/watermark/settings", headers=admin, json={"footer": "{password}"})
    assert r.status_code == 422 and "{password}" in r.json()["detail"]
    assert client.put("/api/watermark/settings", headers=admin, json={"opacity": 0.9}).status_code == 422
    st = client.get("/api/watermark/status", headers=users["view"]).json()
    assert st["can_download_original"] is False and st["labels"]["released"] == "受控文件"
    assert client.get("/api/watermark/status", headers=users["eng"]).json()["can_download_original"] is True

    r = client.post("/api/watermark/preview", headers=admin, json={"company": "範例公司"})
    assert r.status_code == 200 and "範例公司" in pdf_text(r.content)

    v = latest(client, admin, drawing)
    set_wm(client, admin, apply={"preview": False})
    assert dl(client, users["view"], drawing, v, inline="true").content == DRAWING
    assert "未發行" in pdf_text(dl(client, users["view"], drawing, v).content)
    set_wm(client, admin, enabled=False)
    assert dl(client, users["view"], drawing, v).content == DRAWING
    assert client.get("/api/audit", headers=admin, params={"action": "watermark_settings"}).json()["total"]

    item = next(i for i in client.get("/api/system/status", headers=admin).json()["items"] if i["key"] == "watermark")
    assert item["status"] == "warn" and "關閉" in item["message"]


def test_chinese_font_embedded():
    out = watermark.stamp_pdf(DRAWING, "受控文件", "頁尾 中文", 0.2)
    assert "受控文件" in pdf_text(out) and "頁尾 中文" in pdf_text(out)


# ---------------------------------------------------------------- 打包


def test_pack(client, admin, users):
    set_wm(client, admin, company="測試設計公司")
    asm = upload(client, admin, "RSH320AA0000", "組立", "model_3d", "RSH320AA0000.sldasm", b"asm")
    part = upload(client, admin, "RSH320AB0000", "零件", "model_3d", "RSH320AB0000.sldprt", b"prt")
    dwg = upload(client, admin, "RSH320AB0000", "零件圖", "drawing_2d", "RSH320AB0000.pdf", DRAWING)
    r = client.put(f"/api/documents/{asm['id']}/bom", headers=admin, json={"lines": [{"find_no": "1", "child_document_id": part["id"], "quantity": 1}]})
    assert r.status_code == 200, r.text

    def files(headers, **params):
        r = client.get(f"/api/documents/{asm['id']}/pack", headers=headers, params=params)
        assert r.status_code == 200, r.text
        z = zipfile.ZipFile(io.BytesIO(r.content))
        return {n: z.read(n) for n in z.namelist()}

    view = files(users["view"])
    pdfs = [n for n in view if n.endswith(".pdf")]
    assert pdfs and "未發行" in pdf_text(view[pdfs[0]])
    assert not any(n.endswith((".sldasm", ".sldprt")) for n in view)  # 沒有衍生 PDF 的 CAD 原檔不放
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(view["BOM.xlsx"]))
    cells = " ".join(str(c.value) for ws in wb.worksheets for row in ws.iter_rows() for c in row if c.value)
    assert "無權限下載原檔" in cells

    eng = files(users["eng"])
    assert any(n.endswith(".sldprt") for n in eng)
    assert "未發行" in pdf_text(next(eng[n] for n in eng if n.endswith(".pdf")))
    orig = files(users["eng"], originals="true")
    assert next(orig[n] for n in orig if n.endswith(".pdf")) == DRAWING
    assert client.get(f"/api/documents/{asm['id']}/pack", headers=users["view"], params={"originals": "true"}).status_code == 403
    assert dwg

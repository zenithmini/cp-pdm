"""P24：發行核准章。"""

import io
import zipfile

import pypdf
import pypdfium2 as pdfium

from app.db import SessionLocal
from app.models import DocumentVersion
from tests.p3_helpers import decide, make_group, make_template, submit, user_id
from tests.pdf_helpers import make_pdf
from tests.test_workflow_p8 import _delegate

DRAWING = make_pdf(["馬達支架 組立圖\n", "第二頁 詳圖\n"])


def pdf_text(data: bytes, page: int | None = None) -> str:
    pdf = pdfium.PdfDocument(data)
    try:
        pages = range(len(pdf)) if page is None else [page]
        return "\n".join(pdf[i].get_textpage().get_text_bounded() for i in pages)
    finally:
        pdf.close()


def red_quadrants(data: bytes) -> dict[str, int]:
    """把第一頁轉成圖片，算四個象限裡紅色像素的數量（依檢視方向，已套用頁面旋轉）。"""
    pdf = pdfium.PdfDocument(data)
    try:
        img = pdf[0].render(scale=0.5).to_pil().convert("RGB")
    finally:
        pdf.close()
    w, h = img.size
    out = {"tl": 0, "tr": 0, "bl": 0, "br": 0}
    px = img.load()
    for y in range(0, h, 2):
        for x in range(0, w, 2):
            r, g, b = px[x, y]
            if r > 150 and g < 90 and b < 90:
                out[("t" if y < h / 2 else "b") + ("l" if x < w / 2 else "r")] += 1
    return out


def upload(client, headers, number, title, data=DRAWING, filename=None):
    r = client.post(
        "/api/documents",
        headers=headers,
        data={"title": title, "doc_type": "drawing_2d", "doc_number": number},
        files={"file": (filename or f"{number}.pdf", data)},
    )
    assert r.status_code == 201, r.text
    return r.json()


def latest(client, headers, doc):
    return client.get(f"/api/documents/{doc['id']}/versions", headers=headers).json()[0]


def dl(client, headers, doc, v, **params):
    r = client.get(f"/api/documents/{doc['id']}/versions/{v['id']}/download", headers=headers, params=params)
    assert r.status_code == 200, r.text
    return r.content


def settings(client, admin, **kw):
    r = client.put("/api/approval-stamp/settings", headers=admin, json=kw)
    assert r.status_code == 200, r.text
    return r.json()


def flow(client, admin, make_user):
    """兩關流程：審核（chk）→ 核准（mgr，由 deputy 代理）。"""
    u = {n: make_user(n) for n in ("eng", "chk", "mgr", "deputy")}
    chk = make_group(client, admin, "審核組", ["chk"])
    mgr = make_group(client, admin, "主管", ["mgr"])
    make_template(
        client, admin, "兩關", [{"name": "審核", "group_id": chk["id"]}, {"name": "核准", "group_id": mgr["id"]}], is_default=True
    )
    assert _delegate(client, u["mgr"], user_id(client, admin, "deputy")).status_code == 201
    return u


def release_by_review(client, u, doc):
    rv = submit(client, u["eng"], doc["id"]).json()
    assert decide(client, u["chk"], rv["id"]).status_code == 200
    r = decide(client, u["deputy"], rv["id"])
    assert r.status_code == 200 and r.json()["status"] == "approved", r.text
    return rv


def test_review_release_stamp(client, admin, make_user):
    client.put("/api/watermark/settings", headers=admin, json={"company": "甲設計", "enabled": False})
    u = flow(client, admin, make_user)
    doc = upload(client, u["eng"], "RSH320AB0000", "馬達支架")
    v0 = latest(client, admin, doc)
    # 未發行：不蓋章
    assert "核准發行" not in pdf_text(dl(client, u["eng"], doc, v0))
    rv = release_by_review(client, u, doc)

    v = latest(client, admin, doc)
    ap = v["approval"]
    assert ap["kind"] == "review" and ap["review"] == rv["number"]
    assert [(r["role"], r["name"], r["proxy"]) for r in ap["rows"]] == [("設計", "Eng", None), ("審核", "Chk", None), ("核准", "Mgr", "Deputy")]
    assert all(r["date"] for r in ap["rows"])

    data = dl(client, u["eng"], doc, v)
    first = pdf_text(data, 0)
    for s in ("甲設計", "核准發行", rv["number"], "RSH320AB0000", "Eng", "Chk", "Mgr（Deputy 代）", "馬達支架 組立圖"):
        assert s in first, s
    assert len(pypdf.PdfReader(io.BytesIO(data)).pages) == 2
    assert "核准發行" not in pdf_text(data, 1)  # 預設只蓋第一頁
    q = red_quadrants(data)
    assert q["br"] > 50 and q["br"] > 5 * max(q["tl"], q["tr"], q["bl"])
    # 預覽也有；原檔沒有
    assert "核准發行" in pdf_text(dl(client, u["eng"], doc, v, inline="true"))
    assert dl(client, u["eng"], doc, v, original="true") == DRAWING
    audit = client.get("/api/audit", headers=admin, params={"action": "download"}).json()["items"]
    assert audit[0]["detail"].get("approval_stamp") is True

    # 每一頁、左上角、自訂標題
    settings(client, admin, pages="all", corner="tl", title="正式發行", submitter_label="繪圖")
    data = dl(client, u["eng"], doc, v)
    assert "正式發行" in pdf_text(data, 1)
    q = red_quadrants(data)
    assert q["tl"] > 5 * max(q["tr"], q["bl"], q["br"])
    # 快照固定：改名、改設定的職稱都不影響已發行的章
    r = client.patch(f"/api/users/{user_id(client, admin, 'chk')}", headers=admin, json={"display_name": "新名字"})
    assert r.status_code == 200, r.text
    text = pdf_text(dl(client, u["eng"], doc, v))
    assert "Chk" in text and "新名字" not in text and "設計" in text

    # 關閉
    settings(client, admin, enabled=False)
    assert "正式發行" not in pdf_text(dl(client, u["eng"], doc, v))


def test_backfill_and_snapshot_kinds(client, admin, make_user):
    u = flow(client, admin, make_user)
    doc = upload(client, u["eng"], "RSH320AC0000", "底座")
    rv = release_by_review(client, u, doc)
    v = latest(client, admin, doc)
    # 模擬 P24 以前的資料：清掉快照，下載時從審核單補建
    with SessionLocal() as db:
        db.get(DocumentVersion, v["id"]).approval = None
        db.commit()
    assert latest(client, admin, doc)["approval"] is None
    text = pdf_text(dl(client, u["eng"], doc, v))
    assert rv["number"] in text and "核准發行" in text
    assert latest(client, admin, doc)["approval"]["review"] == rv["number"]

    # 管理員直接發行
    direct = upload(client, admin, "RSH320AD0000", "蓋板")
    assert client.post(f"/api/documents/{direct['id']}/release", headers=admin).status_code == 200
    dv = latest(client, admin, direct)
    assert dv["approval"]["kind"] == "direct" and [r["role"] for r in dv["approval"]["rows"]] == ["設計", "直接發行"]
    assert "直接發行" in pdf_text(dl(client, admin, direct, dv))
    settings(client, admin, direct_release=False)
    assert "核准發行" not in pdf_text(dl(client, admin, direct, dv))
    # 沒有審核單、也沒有快照（例如匯入發行）：不蓋章
    with SessionLocal() as db:
        db.get(DocumentVersion, dv["id"]).approval = None
        db.commit()
    settings(client, admin, direct_release=True)
    assert "核准發行" not in pdf_text(dl(client, admin, direct, dv))


def test_rotated_page_and_watermark_together(client, admin, make_user):
    w = pypdf.PdfWriter()
    w.add_blank_page(842, 595)
    w.pages[0].rotate(90)
    buf = io.BytesIO()
    w.write(buf)
    viewer = make_user("view", role="viewer")
    doc = upload(client, admin, "RSH320AE0000", "支架", data=buf.getvalue())
    assert client.post(f"/api/documents/{doc['id']}/release", headers=admin).status_code == 200
    data = dl(client, viewer, doc, latest(client, admin, doc))
    text = pdf_text(data)
    assert "核准發行" in text and "受控文件" in text  # 核准章與浮水印都在
    q = red_quadrants(data)
    # 浮水印也是紅色（淡），只比較右下比左下、右上多
    assert q["br"] > 2 * q["bl"] and q["br"] > q["tl"]


def block_pdf(full=False, rotate=0) -> bytes:
    """A4 橫式（842×595）；右下角 300×250 pt 塗黑，full=True 時整頁塗黑。"""
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(842, 595))
    c.setFillColorRGB(0, 0, 0)
    if full:
        c.rect(0, 0, 842, 595, stroke=0, fill=1)
    else:
        c.rect(842 - 300, 0, 300, 250, stroke=0, fill=1)
    c.showPage()
    c.save()
    if not rotate:
        return buf.getvalue()
    r = pypdf.PdfReader(io.BytesIO(buf.getvalue()))
    w = pypdf.PdfWriter()
    w.add_page(r.pages[0])
    w.pages[0].rotate(rotate)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def black_box(data: bytes):
    """第一頁黑色像素的範圍（依檢視方向，比例 0～1）。"""
    pdf = pdfium.PdfDocument(data)
    try:
        img = pdf[0].render(scale=0.5).to_pil().convert("RGB")
    finally:
        pdf.close()
    w, h = img.size
    px = img.load()
    pts = [(x, y) for y in range(0, h, 2) for x in range(0, w, 2) if sum(px[x, y]) < 60]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs) / w, min(ys) / h, max(xs) / w, max(ys) / h


def overlaps(a, b) -> bool:
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])


def red_box(data: bytes):
    """第一頁紅色像素的範圍（依檢視方向，比例 0～1）：(左, 上, 右, 下)。"""
    pdf = pdfium.PdfDocument(data)
    try:
        img = pdf[0].render(scale=0.5).to_pil().convert("RGB")
    finally:
        pdf.close()
    w, h = img.size
    px = img.load()
    pts = [(x, y) for y in range(h) for x in range(w) if px[x, y][0] > 150 and px[x, y][1] < 90 and px[x, y][2] < 90]
    assert pts, "沒有找到核准章"
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs) / w, min(ys) / h, max(xs) / w, max(ys) / h


def test_avoid_content(client, admin, monkeypatch):
    from app.services import approval_stamp

    client.put("/api/watermark/settings", headers=admin, json={"enabled": False})
    settings(client, admin, qr=False)  # QR 碼是黑色，會被當成黑塊；QR 碼的位置另在 test_qr 驗證
    renders = []
    real = approval_stamp._render_ink
    monkeypatch.setattr(approval_stamp, "_render_ink", lambda page: renders.append(1) or real(page))

    doc = upload(client, admin, "RSH320AF0000", "底座", data=block_pdf())
    assert client.post(f"/api/documents/{doc['id']}/release", headers=admin).status_code == 200
    v = latest(client, admin, doc)
    # 黑塊佔右下 300/842 寬、250/595 高：章要在黑塊上方，仍在右半邊
    data = dl(client, admin, doc, v)
    left, top, right, bottom = red_box(data)
    assert bottom < 1 - 250 / 595 and left > 0.5, (left, top, right, bottom)
    assert not overlaps(red_box(data), black_box(data))
    assert len(renders) == 1
    dl(client, admin, doc, v, inline="true")
    assert len(renders) == 1  # 同一份檔案用快取，不再轉圖

    # 關閉避開：蓋在設定的位置（和黑塊重疊）
    settings(client, admin, avoid_content=False, qr=False)
    data = dl(client, admin, doc, v)
    assert overlaps(red_box(data), black_box(data))
    settings(client, admin, avoid_content=True, qr=False)

    # 整頁塗黑：找不到空白處，退回設定的位置（章仍然蓋得上去）
    full = upload(client, admin, "RSH320AG0000", "全黑", data=block_pdf(full=True))
    assert client.post(f"/api/documents/{full['id']}/release", headers=admin).status_code == 200
    assert "核准發行" in pdf_text(dl(client, admin, full, latest(client, admin, full)))

    # 旋轉 90°：檢視方向改成直式，章仍避開黑塊並留在右半邊
    for angle in (90, 270):
        rot = upload(client, admin, f"RSH320A{'H' if angle == 90 else 'J'}0000", "旋轉", data=block_pdf(rotate=angle))
        assert client.post(f"/api/documents/{rot['id']}/release", headers=admin).status_code == 200
        data = dl(client, admin, rot, latest(client, admin, rot))
        stamp, block = red_box(data), black_box(data)
        assert not overlaps(stamp, block) and stamp[0] > 0.5, (angle, stamp, block)



def test_pack_and_transmittal(client, admin, make_user):
    u = flow(client, admin, make_user)
    asm = upload(client, u["eng"], "RSH320AA0000", "組立", data=b"asm", filename="RSH320AA0000.sldasm")
    r = client.post(
        "/api/documents",
        headers=u["eng"],
        data={"title": "零件", "doc_type": "model_3d", "doc_number": "RSH320AB0000"},
        files={"file": ("RSH320AB0000.sldprt", b"prt")},
    )
    part = r.json()
    dwg = upload(client, u["eng"], "RSH320AB0000", "零件圖")
    r = client.put(
        f"/api/documents/{asm['id']}/bom", headers=u["eng"], json={"lines": [{"find_no": "1", "child_document_id": part["id"], "quantity": 1}]}
    )
    assert r.status_code == 200, r.text
    rv = release_by_review(client, u, dwg)

    r = client.get(f"/api/documents/{asm['id']}/pack", headers=u["eng"])
    z = zipfile.ZipFile(io.BytesIO(r.content))
    pdf = next(n for n in z.namelist() if n.endswith(".pdf"))
    assert rv["number"] in pdf_text(z.read(pdf))
    orig = zipfile.ZipFile(io.BytesIO(client.get(f"/api/documents/{asm['id']}/pack", headers=u["eng"], params={"originals": "true"}).content))
    assert orig.read(pdf) == DRAWING

    rcp = client.post("/api/recipients", headers=u["eng"], json={"name": "甲營造", "contact": "林"}).json()
    t = client.post("/api/transmittals", headers=u["eng"], json={"recipient_id": rcp["id"], "purpose": "for_reference", "stamp": False}).json()
    assert client.post(f"/api/transmittals/{t['id']}/items", headers=u["eng"], json={"document_id": dwg["id"]}).status_code in (200, 201)
    assert client.post(f"/api/transmittals/{t['id']}/issue", headers=u["eng"]).status_code == 200
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/api/transmittals/{t['id']}/package.zip", headers=u["eng"]).content))
    name = next(n for n in z.namelist() if n.startswith("RSH320AB0000") and n.endswith(".pdf"))
    text = pdf_text(z.read(name))
    assert rv["number"] in text and "參考用" not in text


def test_settings_and_preview(client, admin, make_user):
    eng = make_user("eng")
    cfg = client.get("/api/approval-stamp/settings", headers=eng).json()
    assert cfg["corner"] == "br" and cfg["pages"] == "first" and cfg["enabled"] is True
    assert client.put("/api/approval-stamp/settings", headers=eng, json={}).status_code == 403
    for bad in ({"width_mm": 200}, {"corner": "middle"}, {"pages": "odd"}, {"offset_x_mm": "x"}, {"title": "長" * 21}):
        r = client.put("/api/approval-stamp/settings", headers=admin, json=bad)
        assert r.status_code == 422, bad
    assert client.post("/api/approval-stamp/preview", headers=eng, json={}).status_code == 403
    r = client.post("/api/approval-stamp/preview", headers=admin, json={"title": "預覽章", "corner": "tr"})
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    text = pdf_text(r.content)
    assert "預覽章" in text and "陳經理（張副理 代）" in text
    q = red_quadrants(r.content)
    assert q["tr"] > 5 * max(q["tl"], q["bl"], q["br"])
    settings(client, admin, width_mm=90, offset_y_mm=80)
    logs = client.get("/api/audit", headers=admin, params={"action": "approval_stamp_settings"}).json()["items"]
    assert logs and logs[0]["detail"]["corner"] == "br"


def test_migration_downgrade():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0018")
    assert "approval" not in {c["name"] for c in inspect(engine).get_columns("document_versions")}
    command.upgrade(cfg, "head")
    assert "approval" in {c["name"] for c in inspect(engine).get_columns("document_versions")}

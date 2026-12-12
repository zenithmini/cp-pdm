"""P25：圖面 QR 碼現場查詢。"""

import pypdfium2 as pdfium

from app.services import approval_stamp, qr
from tests.pdf_helpers import make_pdf

DRAWING = make_pdf(["主殼 組立圖\n"])


def upload(client, headers, number, title, data=DRAWING):
    r = client.post(
        "/api/documents",
        headers=headers,
        data={"title": title, "doc_type": "drawing_2d", "doc_number": number},
        files={"file": (f"{number}.pdf", data)},
    )
    assert r.status_code == 201, r.text
    return r.json()


def release(client, admin, doc):
    r = client.post(f"/api/documents/{doc['id']}/release", headers=admin)
    assert r.status_code == 200, r.text


def versions(client, headers, doc):
    return client.get(f"/api/documents/{doc['id']}/versions", headers=headers).json()


def scan(client, token, headers=None):
    client.cookies.clear()
    return client.get(f"/api/qr/{token}", headers=headers or {})


def settings(client, admin, **kw):
    r = client.put("/api/approval-stamp/settings", headers=admin, json=kw)
    assert r.status_code == 200, r.text
    return r.json()


def test_token_roundtrip_and_tamper():
    t = qr.token_for(42)
    assert qr.parse(t) == 42
    vid, sig = t.split("-")
    assert qr.parse(f"43-{sig}") is None
    bad = sig[:-1] + ("a" if sig[-1] != "a" else "b")
    assert qr.parse(f"{vid}-{bad}") is None
    for junk in ("", "42", "x-abc", "42-", "-abc", f"{'9' * 13}-{sig}"):
        assert qr.parse(junk) is None
    assert qr.url_for(42).endswith(f"/q/{t}")


def test_stamp_prints_qr(client, admin, monkeypatch):
    urls = []
    real = approval_stamp._draw_qr
    monkeypatch.setattr(approval_stamp, "_draw_qr", lambda c, x, y, side, url: urls.append((x, side, url)) or real(c, x, y, side, url))
    doc = upload(client, admin, "RSH320AB0000", "主殼")
    release(client, admin, doc)
    v = versions(client, admin, doc)[0]
    data = client.get(f"/api/documents/{doc['id']}/versions/{v['id']}/download", headers=admin).content
    assert urls and urls[-1][2] == qr.url_for(v["id"])
    # QR 碼區（黑色像素）在章的左邊，和紅色章框同一列
    pdf = pdfium.PdfDocument(data)
    img = pdf[0].render(scale=1).to_pil().convert("RGB")
    pdf.close()
    w, h = img.size
    px = img.load()
    dark = [(x, y) for y in range(0, h, 2) for x in range(0, w, 2) if sum(px[x, y]) < 120]
    red = [(x, y) for y in range(0, h, 2) for x in range(0, w, 2) if px[x, y][0] > 150 and px[x, y][1] < 90 and px[x, y][2] < 90]
    red_left = min(x for x, y in red if y > h / 2)
    side = urls[-1][1]  # QR 碼區邊長（pt，scale=1 時等於像素）
    qr_dark = [x for x, y in dark if y > h / 2 and red_left <= x <= red_left + side]
    assert red_left > w / 2 and len(qr_dark) > 50  # 章最左邊是 QR 碼區，裡面有黑色碼點

    # 關閉 QR 碼：不再畫
    urls.clear()
    settings(client, admin, qr=False)
    client.get(f"/api/documents/{doc['id']}/versions/{v['id']}/download", headers=admin)
    assert urls == []
    # 設定 API 帶出 QR 網址開頭
    assert settings(client, admin)["qr_base_url"] == qr.base_url()


def test_lookup_verdicts(client, admin, make_user, monkeypatch):
    eng = make_user("eng")
    doc = upload(client, eng, "RSH320AC0000", "底座")
    v0 = versions(client, admin, doc)[0]
    t0 = qr.token_for(v0["id"])
    # 未發行
    r = scan(client, t0)
    assert r.status_code == 200 and r.json()["verdict"] == "unreleased"
    release(client, admin, doc)
    r = scan(client, t0).json()
    assert r["verdict"] == "latest" and r["is_latest"] and r["scanned"]["revision"] == "00"
    assert r["number"] == "RSH320AC0000" and r["title"] == "底座" and not r["logged_in"]
    assert "document_id" not in r and r["changes"] == []

    # 開新版次修改中：仍是最新發行版，但狀態是工作中；送審後列出審核單
    assert client.post(f"/api/documents/{doc['id']}/revise", headers=eng).status_code == 200
    r = scan(client, t0).json()
    assert r["verdict"] == "latest" and r["state"] == "in_work"
    rv = client.post("/api/reviews", headers=eng, json={"document_ids": [doc["id"]]}).json()
    r = scan(client, t0).json()
    assert [(c["kind"], c["number"]) for c in r["changes"]] == [("review", rv["number"])] and "title" not in r["changes"][0]
    # 登入：多了標題、連結與文件 id
    r = scan(client, t0, admin).json()
    assert r["logged_in"] and r["document_id"] == doc["id"] and r["latest_version_id"] == v0["id"]
    assert r["changes"][0]["link"] == f"/reviews/{rv['id']}" and r["changes"][0]["title"]

    # 01 發行後掃 00：已有新版
    assert client.post(f"/api/reviews/{rv['id']}/decide", headers=admin, json={"decision": "approve", "comment": ""}).status_code == 200
    r = scan(client, t0).json()
    assert r["verdict"] == "superseded" and r["latest"]["revision"] == "01" and not r["is_latest"]
    v1 = versions(client, admin, doc)[0]
    assert scan(client, qr.token_for(v1["id"])).json()["verdict"] == "latest"

    # 作廢
    r = client.post(f"/api/documents/{doc['id']}/obsolete", headers=admin)
    assert r.status_code == 200, r.text
    assert scan(client, t0).json()["verdict"] == "obsolete"

    # 錯誤代碼、關閉免登入、頻率限制
    assert scan(client, "1-abcdefghijkl").status_code == 404
    assert scan(client, qr.token_for(999999)).status_code == 404
    settings(client, admin, qr_public=False)
    r = scan(client, t0)
    assert r.status_code == 401
    assert scan(client, t0, admin).status_code == 200
    from app.services import login_guard

    monkeypatch.setattr(login_guard, "rate_limited", lambda *a, **k: True)
    assert scan(client, t0, admin).status_code == 429

    logs = client.get("/api/audit", headers=admin, params={"action": "qr_scan"}).json()["items"]
    assert logs and any(entry["user"] is None for entry in logs)

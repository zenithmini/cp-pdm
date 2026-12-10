"""P15：圖面版本比對。"""

import io
import json

import numpy as np
import pytest
from PIL import Image, ImageDraw

from app.services import visual_compare as vc
from tests.p3_helpers import make_group, make_template
from tests.test_ocr import fake_ocr, upload, versions  # noqa: F401  fake_ocr 是 fixture

pytestmark = pytest.mark.usefixtures("fake_ocr")  # 上傳的掃描 PDF 不跑真的 OCR

W, H = 1200, 800  # 測試圖面的像素（150 DPI）
R = 200 / 150  # 轉圖時的放大倍率（MAX_DPI / 150）


def drawing(box=False, line=True, offset=(0, 0), pages=1, extra_page=False) -> bytes:
    """一張圖框：外框＋標題欄。box 加一個方塊、line 有一條斜線，offset 整張平移。"""
    imgs = []
    for p in range(pages + (1 if extra_page else 0)):
        img = Image.new("RGB", (W, H), "white")
        d = ImageDraw.Draw(img)
        dx, dy = offset
        d.rectangle([20 + dx, 20 + dy, W - 20 + dx, H - 20 + dy], outline="black", width=3)
        d.rectangle([W - 400 + dx, H - 140 + dy, W - 20 + dx, H - 20 + dy], outline="black", width=3)
        d.line([100 + dx, 100 + dy, 300 + dx, 150 + dy], fill="black", width=3)
        d.text((60 + dx, 60 + dy), f"PAGE {p}", fill="black")
        if line:
            d.line([200 + dx, 400 + dy, 500 + dx, 600 + dy], fill="black", width=3)
        if box:
            d.rectangle([800 + dx, 300 + dy, 950 + dx, 420 + dy], outline="black", width=3)
        imgs.append(img)
    buf = io.BytesIO()
    imgs[0].save(buf, "PDF", save_all=True, append_images=imgs[1:], resolution=150)
    return buf.getvalue()


def new_version(client, headers, doc, data, name="a.pdf"):
    if client.post(f"/api/documents/{doc['id']}/checkout", headers=headers).status_code == 409:  # 已發行：先改版
        assert client.post(f"/api/documents/{doc['id']}/revise", headers=headers).status_code == 200
        client.post(f"/api/documents/{doc['id']}/checkout", headers=headers)
    r = client.post(f"/api/documents/{doc['id']}/checkin", headers=headers, files={"file": (name, data)})
    assert r.status_code == 201, r.text
    return versions(client, headers, doc)


def meta(client, headers, doc, **params):
    r = client.get(f"/api/documents/{doc['id']}/visual-compare", headers=headers, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def png(client, headers, doc, page=0, **params):
    r = client.get(f"/api/documents/{doc['id']}/visual-compare/{page}.png", headers=headers, params=params)
    assert r.status_code == 200, r.text
    return np.asarray(Image.open(io.BytesIO(r.content)).convert("RGB"))


def watermark_off(client, admin):
    cfg = client.get("/api/watermark/settings", headers=admin).json()["config"]
    assert client.put("/api/watermark/settings", headers=admin, json={**cfg, "enabled": False}).status_code == 200


def inside(region, x, y):
    """(x, y) 是測試圖的像素座標；region 用頁面比例。"""
    fx, fy = x / W, y / H
    return region["x"] <= fx <= region["x"] + region["w"] and region["y"] <= fy <= region["y"] + region["h"]


def test_added_and_removed_regions(client, admin):
    watermark_off(client, admin)
    doc = upload(client, admin, "RSH320AB0000", "主殼", "drawing_2d", "a.pdf", drawing())
    vs = new_version(client, admin, doc, drawing(box=True, line=False))
    m = meta(client, admin, doc)  # 省略 from/to：最新版對前一版
    assert m["from"]["id"] == vs[1]["id"] and m["to"]["id"] == vs[0]["id"]
    assert m["pages_a"] == m["pages_b"] == 1 and not m["truncated"]
    page = m["pages"][0]
    assert page["status"] == "changed" and page["shift"] == {"dx": 0, "dy": 0}
    kinds = {r["kind"]: r for r in page["regions"]}
    assert set(kinds) == {"added", "removed"}, page["regions"]
    assert inside(kinds["added"], 875, 300) and inside(kinds["removed"], 350, 500)
    assert m["sources"]["a"]["kind"] == "original"

    img = png(client, admin, doc)
    assert img.shape[:2] == (page["height"], page["width"])  # 浮水印關閉時沒有說明列
    assert tuple(img[int(300 * R), int(875 * R)]) == vc.ADDED  # 新增的方塊上緣
    assert tuple(img[int(500 * R), int(350 * R)]) == vc.REMOVED  # 刪除的斜線中點
    assert tuple(img[int(20 * R), int(600 * R)]) == vc.COMMON  # 外框沒變
    a = png(client, admin, doc, mode="a")
    assert a[int(500 * R), int(350 * R)].max() < 128 and a[int(300 * R), int(875 * R)].min() > 200


def test_shift_is_aligned(client, admin):
    watermark_off(client, admin)
    doc = upload(client, admin, "RSH320AC0000", "底座", "drawing_2d", "a.pdf", drawing())
    new_version(client, admin, doc, drawing(offset=(9, -6)))
    page = meta(client, admin, doc)["pages"][0]
    assert page["status"] == "same" and page["regions"] == []
    # shift 是套在新版上的修正量：新版往右下偏，就往左上移回來
    assert abs(page["shift"]["dx"] + round(9 * R)) <= 1 and abs(page["shift"]["dy"] - round(6 * R)) <= 1


def test_identical_and_page_count(client, admin):
    doc = upload(client, admin, "RSH320AD0000", "蓋板", "drawing_2d", "a.pdf", drawing(pages=2))
    new_version(client, admin, doc, drawing(pages=2, extra_page=True))
    m = meta(client, admin, doc)
    assert m["pages_a"] == 2 and m["pages_b"] == 3
    assert [p["status"] for p in m["pages"]] == ["same", "same", "only_b"]


def test_default_base_prefers_released(client, admin):
    doc = upload(client, admin, "RSH320AE0000", "升降臂", "drawing_2d", "a.pdf", drawing())
    assert client.post(f"/api/documents/{doc['id']}/release", headers=admin).status_code == 200
    new_version(client, admin, doc, drawing(box=True))
    vs = new_version(client, admin, doc, drawing(box=True, line=False))
    released = next(v for v in vs if v["released_at"])
    mid, latest = vs[1], vs[0]
    assert mid["id"] != released["id"]
    m = meta(client, admin, doc)
    assert m["from"]["id"] == released["id"] and m["to"]["id"] == latest["id"]
    # 指定版本
    m = meta(client, admin, doc, **{"from": mid["id"], "to": latest["id"]})
    assert m["from"]["id"] == mid["id"]
    # 只有一個版本或同一版
    one = upload(client, admin, "RSH320AF0000", "單版", "drawing_2d", "a.pdf", drawing())
    assert client.get(f"/api/documents/{one['id']}/visual-compare", headers=admin).status_code == 422
    r = client.get(f"/api/documents/{doc['id']}/visual-compare", headers=admin, params={"from": mid["id"], "to": mid["id"]})
    assert r.status_code == 422


def test_cad_rendition_and_unsupported(client, admin):
    key = client.post("/api/api-keys", headers=admin, json={"name": "CAD Worker", "scopes": ["cad_worker"]}).json()["key"]
    worker = {"X-API-Key": key}
    dwg = upload(client, admin, "RSH320AG0000", "底板", "drawing_2d", "RSH320AG0000.dwg", b"dwg-1")
    new_version(client, admin, dwg, b"dwg-2", "RSH320AG0000.dwg")
    r = client.get(f"/api/documents/{dwg['id']}/visual-compare", headers=admin)
    assert r.status_code == 422 and "CAD Worker" in r.json()["detail"]
    for data in (drawing(), drawing(box=True)):
        job = client.post("/api/cad/jobs/claim", headers=worker, json={"worker_name": "pc", "kinds": []}).json()
        r = client.post(
            f"/api/cad/jobs/{job['id']}/complete",
            headers=worker,
            data={"attempt": str(job["attempt"]), "result": json.dumps({})},
            files={"pdf": ("x.pdf", data)},
        )
        assert r.status_code == 200, r.text
    m = meta(client, admin, dwg)
    assert m["sources"]["a"]["kind"] == m["sources"]["b"]["kind"] == "rendition"
    assert m["pages"][0]["status"] == "changed"


def test_viewer_gets_stamped_png_and_audit(client, admin, make_user):
    doc = upload(client, admin, "RSH320AH0000", "支架", "drawing_2d", "a.pdf", drawing())
    new_version(client, admin, doc, drawing(box=True))
    viewer = make_user("viewer1", role="viewer")
    page = meta(client, viewer, doc)["pages"][0]
    img = png(client, viewer, doc)  # 浮水印預設開啟：下緣多一條說明列
    assert img.shape[0] > page["height"] and img.shape[1] == page["width"]
    assert img[page["height"] + 2 :, :].mean() < 200  # 說明列是深色底
    logs = client.get("/api/audit", headers=admin, params={"action": "visual_compare"}).json()["items"]
    assert logs and logs[0]["user"]["username"] == "viewer1"


def test_cache_reused(client, admin, monkeypatch):
    doc = upload(client, admin, "RSH320AJ0000", "外殼", "drawing_2d", "a.pdf", drawing())
    new_version(client, admin, doc, drawing(box=True))
    calls = []
    real = vc.compute
    monkeypatch.setattr(vc, "compute", lambda *a: calls.append(1) or real(*a))
    first = meta(client, admin, doc)
    second = meta(client, admin, doc)
    png(client, admin, doc, mode="b")
    assert len(calls) == 1 and first["pages"] == second["pages"]


def test_review_and_ecn_base_versions(client, admin, make_user):
    make_user("eng1")
    g = make_group(client, admin, "設計組", ["eng1"])
    make_template(client, admin, "一關", [{"name": "審查", "groups": [{"group_id": g["id"]}]}], is_default=True)
    doc = upload(client, admin, "RSH320AK0000", "軸", "drawing_2d", "a.pdf", drawing())
    assert client.post(f"/api/documents/{doc['id']}/release", headers=admin).status_code == 200
    vs = new_version(client, admin, doc, drawing(box=True))
    rv = client.post("/api/reviews", headers=admin, json={"document_ids": [doc["id"]]})
    assert rv.status_code == 201, rv.text
    item = client.get(f"/api/reviews/{rv.json()['id']}", headers=admin).json()["items"][0]
    released = next(v for v in vs if v["released_at"])
    assert item["version"]["id"] == vs[0]["id"] and item["base_version_id"] == released["id"]

    other = upload(client, admin, "RSH320AL0000", "軸套", "drawing_2d", "a.pdf", drawing())
    assert client.post(f"/api/documents/{other['id']}/release", headers=admin).status_code == 200
    released = versions(client, admin, other)[0]
    ecn = client.post("/api/changes/ecn", headers=admin, json={"title": "改孔", "document_ids": [other["id"]]})
    assert ecn.status_code == 201, ecn.text
    it = ecn.json()["items"][0]
    assert it["from_revision"] == released["revision"] and it["from_version_id"] == released["id"]

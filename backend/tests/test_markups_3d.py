"""P94：3D 模型標註（kind="pin3d"），沿用 P20 審查意見的流程。"""

import io

import pytest
from openpyxl import load_workbook

from tests.p3_helpers import decide, make_group, make_template
from tests.test_markups import notes, reply
from tests.test_ocr import fake_ocr, upload, versions  # noqa: F401  fake_ocr 是 fixture
from tests.test_visual_compare import drawing

pytestmark = pytest.mark.usefixtures("fake_ocr")

STEP = b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n"
PIN = {
    "kind": "pin3d",
    "geometry": {"p": [12.5, -3, 40], "n": [0, 0, 1], "view": {"pos": [200, 150, 300], "target": [0, 0, 20]}, "part": "凸輪軸"},
    "comment": "滾子與凸輪間隙看起來太小",
}


def setup(client, admin, make_user):
    eng = make_user("eng1")
    rev = make_user("rev1", "viewer")
    g = make_group(client, admin, "審查組", ["rev1"])
    make_template(client, admin, "一關", [{"name": "審查", "groups": [{"group_id": g["id"]}]}], is_default=True)
    doc = upload(client, eng, "RT250A010000", "凸輪轉台組立", "model_3d", "RT250.step", STEP)
    r = client.post("/api/reviews", headers=eng, json={"document_ids": [doc["id"]]})
    assert r.status_code == 201, r.text
    return eng, rev, doc, r.json()


def add(client, headers, doc, **extra):
    body = {**PIN, **extra}
    return client.post(f"/api/documents/{doc['id']}/markups", headers=headers, json=body)


def test_create_and_clean(client, admin, make_user):
    eng, rev, doc, review = setup(client, admin, make_user)
    r = add(client, rev, doc)
    assert r.status_code == 201, r.text
    m = r.json()
    assert m["kind"] == "pin3d" and m["review_id"] == review["id"] and m["page"] == 0
    assert m["geometry"] == {"p": [12.5, -3.0, 40.0], "n": [0.0, 0.0, 1.0], "view": {"pos": [200.0, 150.0, 300.0], "target": [0.0, 0.0, 20.0]},
                             "part": "凸輪軸"}
    assert m["where"] == "3D：凸輪軸"
    # 座標是模型座標，不夾到 0～1；法向與視角可省略
    r = add(client, rev, doc, geometry={"p": [-500, 0.123456, 1e5]})
    assert r.status_code == 201 and r.json()["geometry"] == {"p": [-500.0, 0.1235, 100000.0], "part": ""}
    assert r.json()["where"] == "3D"
    # 格式錯誤
    for g in ({}, {"p": [1, 2]}, {"p": [1, "x", 3]}, {"p": [1, 2, 1e12]}, {"p": [1, 2, True]},
              {"p": [1, 2, 3], "n": [0, 1]}, {"p": [1, 2, 3], "view": {"pos": [1, 2, 3]}}):
        assert add(client, rev, doc, geometry=g).status_code == 422, g
    # 3D 模型沒有頁面，不能標 2D 類型
    assert add(client, rev, doc, kind="rect", geometry={"x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2}).status_code == 422
    # 修改位置也會清理
    r = client.put(f"/api/markups/{m['id']}", headers=rev, json={"geometry": {"p": [1, 2, 3], "part": "滾子"}})
    assert r.status_code == 200 and r.json()["geometry"] == {"p": [1.0, 2.0, 3.0], "part": "滾子"}
    assert client.put(f"/api/markups/{m['id']}", headers=rev, json={"geometry": {"p": "x"}}).status_code == 422


def test_pdf_cannot_take_pin(client, admin):
    doc = upload(client, admin, "RT250A020000", "主殼", "drawing_2d", "a.pdf", drawing(pages=1))
    r = add(client, admin, doc)
    assert r.status_code == 422 and "不是 3D 模型" in r.json()["detail"]
    # 版本清單照常
    assert versions(client, admin, doc)


def test_flow_blocks_approval_and_export(client, admin, make_user):
    eng, rev, doc, review = setup(client, admin, make_user)
    rid = review["id"]
    m = add(client, rev, doc).json()
    r = decide(client, rev, rid, "approve")
    assert r.status_code == 409 and "未結案" in r.json()["detail"]
    r = reply(client, eng, m, "answered", "已加大間隙 0.2 mm")
    assert r.status_code == 200 and r.json()["status"] == "answered"
    assert any("已修改" in n["title"] for n in notes(client, rev))
    assert reply(client, rev, m, "closed").json()["status"] == "closed"
    x = client.get(f"/api/reviews/{rid}/markups/export.xlsx", headers=eng)
    ws = load_workbook(io.BytesIO(x.content)).active
    assert ws.cell(2, 5).value == "位置"
    row = next(ws.iter_rows(min_row=3, values_only=True))
    assert row[4] == "3D：凸輪軸" and row[5] == PIN["comment"]
    lst = client.get(f"/api/documents/{doc['id']}/markups", headers=rev).json()
    assert lst["items"][0]["where"] == "3D：凸輪軸"
    assert decide(client, rev, rid, "approve").status_code == 200


def test_model_source(client, admin):
    doc = upload(client, admin, "RT250A030000", "凸輪", "model_3d", "cam.stp", STEP)
    v = versions(client, admin, doc)[0]
    r = client.get(f"/api/documents/{doc['id']}/versions/{v['id']}/model", headers=admin).json()
    assert r["is_model"] and r["ext"] == "step" and r["url"].endswith("/download?inline=true") and r["fallback"] is None
    pdf = upload(client, admin, "RT250A040000", "主殼", "drawing_2d", "a.pdf", drawing(pages=1))
    pv = versions(client, admin, pdf)[0]
    assert client.get(f"/api/documents/{pdf['id']}/versions/{pv['id']}/model", headers=admin).json()["is_model"] is False

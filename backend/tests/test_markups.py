"""P20：圖面審查意見（紅線標註）。"""

import io

import pytest
from openpyxl import load_workbook
from PIL import Image

from tests.p3_helpers import decide, make_group, make_template
from tests.test_ocr import fake_ocr, upload, versions  # noqa: F401  fake_ocr 是 fixture
from tests.test_visual_compare import drawing, new_version

pytestmark = pytest.mark.usefixtures("fake_ocr")

RECT = {"kind": "rect", "geometry": {"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.1}, "comment": "孔位尺寸缺公差"}


def notes(client, headers):
    return client.get("/api/notifications", headers=headers).json()["items"]


def setup_review(client, admin, make_user, number="RSH320MA0000"):
    """eng1 送審、rev1 審查（一關）。"""
    eng = make_user("eng1")
    rev = make_user("rev1", "viewer")
    g = make_group(client, admin, "審查組", ["rev1"])
    make_template(client, admin, "一關", [{"name": "審查", "groups": [{"group_id": g["id"]}]}], is_default=True)
    doc = upload(client, eng, number, "主殼", "drawing_2d", "a.pdf", drawing(pages=2))
    r = client.post("/api/reviews", headers=eng, json={"document_ids": [doc["id"]]})
    assert r.status_code == 201, r.text
    return eng, rev, doc, r.json()


def add(client, headers, doc, **extra):
    return client.post(f"/api/documents/{doc['id']}/markups", headers=headers, json={**RECT, **extra})


def reply(client, headers, m, action, text=""):
    return client.post(f"/api/markups/{m['id']}/reply", headers=headers, json={"action": action, "text": text})


def test_pages_and_png(client, admin):
    doc = upload(client, admin, "RSH320MB0000", "蓋板", "drawing_2d", "a.pdf", drawing(pages=2))
    v = versions(client, admin, doc)[0]
    r = client.get(f"/api/documents/{doc['id']}/versions/{v['id']}/pages", headers=admin)
    assert r.status_code == 200, r.text
    meta = r.json()
    assert meta["count"] == 2 and len(meta["pages"]) == 2 and meta["pages"][0]["width"] > meta["pages"][0]["height"]
    png = client.get(f"/api/documents/{doc['id']}/versions/{v['id']}/pages/1.png", headers=admin)
    assert png.status_code == 200 and png.headers["content-type"] == "image/png"
    img = Image.open(io.BytesIO(png.content))
    ratio = meta["pages"][1]["width"] / meta["pages"][1]["height"]
    assert abs(img.size[0] / img.size[1] - ratio) < 0.01  # 說明列畫在圖內，尺寸不變，座標才對得上
    assert client.get(f"/api/documents/{doc['id']}/versions/{v['id']}/pages/5.png", headers=admin).status_code == 404

    other = upload(client, admin, "RSH320MC0000", "說明", "drawing_2d", "a.txt", b"hello")
    ov = versions(client, admin, other)[0]
    assert client.get(f"/api/documents/{other['id']}/versions/{ov['id']}/pages", headers=admin).status_code == 422


def test_permissions_and_edit(client, admin, make_user):
    eng, rev, doc, review = setup_review(client, admin, make_user)
    other_viewer = make_user("view1", "viewer")
    # 審查人（viewer 角色）在審核中的文件上標註，會自動掛到審核單
    r = add(client, rev, doc)
    assert r.status_code == 201, r.text
    m = r.json()
    assert m["review_id"] == review["id"] and m["status"] == "open" and m["version"]["label"]
    # 不是審查人的檢視者不能標
    assert add(client, other_viewer, doc).status_code == 403
    # 格式檢查
    assert add(client, rev, doc, kind="star").status_code == 422
    assert add(client, rev, doc, comment=" ").status_code == 422
    assert add(client, rev, doc, page=9).status_code == 422
    pen = add(client, rev, doc, kind="pen", geometry={"points": [[0.1, 0.1], [2, -1]]})
    assert pen.status_code == 201 and pen.json()["geometry"]["points"][1] == [1.0, 0.0]
    # 只有作者能改、能刪
    assert client.put(f"/api/markups/{m['id']}", headers=eng, json={"comment": "x"}).status_code == 403
    r = client.put(f"/api/markups/{m['id']}", headers=rev, json={"comment": "孔位缺公差 ±0.05"})
    assert r.status_code == 200 and r.json()["comment"] == "孔位缺公差 ±0.05"
    assert client.delete(f"/api/markups/{pen.json()['id']}", headers=eng).status_code == 403
    assert client.delete(f"/api/markups/{pen.json()['id']}", headers=rev).status_code == 204
    # 有回覆後不能刪
    assert reply(client, other_viewer, m, "comment", "同意").status_code == 200
    assert client.delete(f"/api/markups/{m['id']}", headers=rev).status_code == 409
    # 列表與權限旗標
    lst = client.get(f"/api/reviews/{review['id']}/markups", headers=rev).json()
    assert lst["counts"]["unresolved"] == 1 and lst["items"][0]["can_close"] and not lst["items"][0]["can_answer"]
    lst = client.get(f"/api/reviews/{review['id']}/markups", headers=eng).json()
    assert lst["items"][0]["can_answer"]
    # 沒有審核單時，只有工程師可以在文件上標
    free = upload(client, eng, "RSH320MD0000", "底座", "drawing_2d", "a.pdf", drawing())
    assert add(client, rev, free).status_code == 403
    r = add(client, eng, free)
    assert r.status_code == 201 and r.json()["review_id"] is None


def test_status_flow_and_notifications(client, admin, make_user):
    eng, rev, doc, review = setup_review(client, admin, make_user)
    m = add(client, rev, doc).json()
    # 審查人不能標「已修改」（不是送審人，也不是工程師）
    assert reply(client, rev, m, "answered").status_code == 403
    r = reply(client, eng, m, "answered", "已補公差")
    assert r.status_code == 200 and r.json()["status"] == "answered"
    assert any("已修改" in n["title"] for n in notes(client, rev))
    assert reply(client, eng, m, "answered").status_code == 409
    # 送審人不能自己結案
    assert reply(client, eng, m, "closed").status_code == 403
    r = reply(client, rev, m, "closed")
    assert r.status_code == 200 and r.json()["status"] == "closed" and r.json()["closed_by"]["username"] == "rev1"
    assert any("已結案" in n["title"] for n in notes(client, eng))
    r = reply(client, rev, m, "reopened", "再確認一次")
    assert r.json()["status"] == "open" and r.json()["closed_by"] is None
    assert reply(client, rev, m, "rejected").status_code == 422  # 不採納要寫原因
    r = reply(client, rev, m, "rejected", "誤標")
    assert r.json()["status"] == "rejected"
    assert [x["action"] for x in r.json()["replies"]] == ["answered", "closed", "reopened", "rejected"]
    cnt = client.get(f"/api/reviews/{review['id']}/markups", headers=rev).json()["counts"]
    assert cnt["unresolved"] == 0 and cnt["rejected"] == 1


def test_block_approval_and_settings(client, admin, make_user):
    eng, rev, doc, review = setup_review(client, admin, make_user)
    rid = review["id"]
    m = add(client, rev, doc).json()
    assert client.get(f"/api/reviews/{rid}", headers=rev).json()["open_markups"] == 1
    assert client.get("/api/reviews", headers=rev).json()["items"][0]["open_markups"] == 1
    r = decide(client, rev, rid, "approve")
    assert r.status_code == 409 and "1 則未結案" in r.json()["detail"]
    # 退回不受限制，意見自動附上標註數
    r = decide(client, rev, rid, "return_submitter", "請修改")
    assert r.status_code == 200, r.text
    assert "附 1 則" in r.json()["returned"]["comment"]
    # 退回後送審人改新版、標已修改、重新送出
    new_version(client, eng, doc, drawing(pages=2, box=True))
    assert reply(client, eng, m, "answered", "已修改").status_code == 200
    r = client.post(f"/api/reviews/{rid}/resubmit", headers=eng, json={"comment": ""})
    assert r.status_code == 200, r.text
    lst = client.get(f"/api/reviews/{rid}/markups", headers=rev).json()
    item_version = client.get(f"/api/reviews/{rid}", headers=rev).json()["items"][0]["version"]["id"]
    assert lst["items"][0]["version"]["id"] != item_version  # 舊版上的標註仍列在審核單
    # 已修改但還沒結案也算未結案
    assert decide(client, rev, rid, "approve").status_code == 409
    # 只有管理員能改設定；改成只提醒後可以核准並回傳警告
    assert client.put("/api/system/markup-settings", headers=eng, json={"block_approval": False}).status_code == 403
    r = client.put("/api/system/markup-settings", headers=admin, json={"block_approval": False})
    assert r.status_code == 200 and r.json() == {"block_approval": False}
    assert client.get("/api/system/markup-settings", headers=eng).json()["block_approval"] is False
    r = decide(client, rev, rid, "approve")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved" and r.json()["warnings"]
    # 審核單結束後不能再加標註，也不能重新開啟
    assert add(client, rev, doc, review_id=rid).status_code == 409


def test_approve_after_all_closed_and_export(client, admin, make_user):
    eng, rev, doc, review = setup_review(client, admin, make_user)
    rid = review["id"]
    a = add(client, rev, doc).json()
    b = add(client, rev, doc, page=1, kind="arrow", geometry={"x1": 0.1, "y1": 0.1, "x2": 0.5, "y2": 0.5}, comment="箭頭處倒角").json()
    reply(client, rev, a, "closed")
    assert decide(client, rev, rid, "approve").status_code == 409
    reply(client, rev, b, "rejected", "不需要")
    r = client.get(f"/api/reviews/{rid}/markups/export.xlsx", headers=eng)
    assert r.status_code == 200
    ws = load_workbook(io.BytesIO(r.content)).active
    rows = list(ws.iter_rows(min_row=3, values_only=True))
    assert len(rows) == 2 and rows[1][4] == "第 2 頁" and rows[1][5] == "箭頭處倒角" and rows[1][8] == "不採納"
    r = decide(client, rev, rid, "approve")
    assert r.status_code == 200 and r.json()["warnings"] == []
    assert reply(client, rev, a, "reopened").status_code == 409
    lst = client.get(f"/api/reviews/{rid}/markups", headers=rev).json()
    assert not any(m["can_reopen"] for m in lst["items"])


def test_no_markups_flow_unchanged(client, admin, make_user):
    eng, rev, doc, review = setup_review(client, admin, make_user)
    r = decide(client, rev, review["id"], "return_submitter", "請修改")
    assert r.json()["returned"]["comment"] == "請修改"
    client.post(f"/api/reviews/{review['id']}/resubmit", headers=eng, json={"comment": ""})
    r = decide(client, rev, review["id"], "approve")
    assert r.status_code == 200 and r.json()["status"] == "approved" and r.json()["open_markups"] == 0


def test_migration_downgrade():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0014")
    names = inspect(engine).get_table_names()
    assert "markups" not in names and "markup_replies" not in names
    command.upgrade(cfg, "head")
    assert {"markups", "markup_replies"} <= set(inspect(engine).get_table_names())

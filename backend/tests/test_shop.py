"""P74：現場平板看圖。"""

import pytest
import sys

from app.db import engine
from app.services import qr, reports
from app.tools import perf_bench
from tests.bom_helpers import part, purchased, put_bom, release
from tests.p3_helpers import upload
from tests.clock import freeze_today

T = reports.today()


@pytest.fixture(autouse=True)
def _freeze_today(monkeypatch):
    freeze_today(monkeypatch, sys.modules[__name__])


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json() if r.content else None


def look(client, headers, code):
    return client.get("/api/shop/lookup", headers=headers, params={"code": code})


def versions(client, headers, doc_id):
    return ok(client.get(f"/api/documents/{doc_id}/versions", headers=headers))


def revise_release(client, admin, doc_id):
    ok(client.post(f"/api/documents/{doc_id}/revise", headers=admin, json={"comment": "改版"}))
    release(client, admin, doc_id)


def test_lookup_numbers_qr_and_release_only(client, admin, make_user):
    viewer = make_user("op", role="viewer")
    d2 = upload(client, admin, number="RSH320AB0000", title="驅動軸", doc_type="drawing_2d")
    d3 = upload(client, admin, number="RSH320AB0000", title="驅動軸", doc_type="model_3d")

    # 未發行：只回狀態，不給版本
    r = ok(look(client, viewer, "RSH320AB00"))
    assert r["kind"] == "document" and [m["doc_type"] for m in r["matches"]] == ["drawing_2d", "model_3d"]
    assert all(m["verdict"] == "unreleased" and m["latest"] is None for m in r["matches"])

    release(client, admin, d2["id"])
    release(client, admin, d3["id"])
    r = ok(look(client, viewer, "rsh320ab0000"))  # 小寫、含版次
    m = r["matches"][0]
    assert m["verdict"] == "latest" and m["latest"]["revision"] == "00" and m["number"] == "RSH320AB0000"
    assert m["latest"]["pdf_url"].endswith("/download?inline=true") and m["latest"]["qr_token"]
    v0 = m["latest"]["id"]

    # 01 發行後：輸入 00 的圖號 → 已有新版；QR 網址掃到 00 一樣
    revise_release(client, admin, d2["id"])
    m = ok(look(client, viewer, "RSH320AB0000"))["matches"][0]
    assert m["verdict"] == "superseded" and m["scanned"]["revision"] == "00" and m["latest"]["revision"] == "01"
    r = ok(look(client, viewer, f"https://pdm.example.com/q/{qr.token_for(v0)}?x=1"))
    assert r["kind"] == "qr" and r["matches"][0]["verdict"] == "superseded" and r["matches"][0]["latest"]["revision"] == "01"
    assert ok(look(client, viewer, qr.token_for(r["matches"][0]["latest"]["id"])))["matches"][0]["verdict"] == "latest"
    # 不存在的版次、無效 QR、找不到
    m = ok(look(client, viewer, "RSH320AB0009"))["matches"][0]
    assert m["verdict"] == "unknown_revision" and m["latest"]["revision"] == "01"
    assert look(client, viewer, "1-abcdefghijkl").status_code == 404
    assert look(client, viewer, "https://pdm/q/xx").status_code == 404
    r = look(client, viewer, "ZZZ999")
    assert r.status_code == 404 and "找不到" in r.json()["detail"]
    assert look(client, viewer, "  ").status_code == 422

    # 開新版次修改中：仍顯示 01 發行版，列出進行中的審核
    eng = make_user("eng")
    ok(client.post(f"/api/documents/{d2['id']}/revise", headers=eng, json={"comment": "再改"}))
    ok(client.post("/api/reviews", headers=eng, json={"document_ids": [d2["id"]]}), 201)
    m = ok(look(client, viewer, "RSH320AB00"))["matches"][0]
    assert m["verdict"] == "latest" and m["latest"]["revision"] == "01" and m["changes"][0]["kind"] == "review"

    # 看圖頁：預設最新發行版；指定工作版本會被拒絕
    d = ok(client.get(f"/api/shop/documents/{d2['id']}", headers=viewer))
    assert d["selected"]["revision"] == "01"
    d = ok(client.get(f"/api/shop/documents/{d2['id']}", headers=viewer, params={"v": v0}))
    assert d["selected"]["id"] == v0
    work = versions(client, admin, d2["id"])[0]
    assert work["released_at"] is None
    assert client.get(f"/api/shop/documents/{d2['id']}", headers=viewer, params={"v": work["id"]}).status_code == 404

    # 未登入
    client.cookies.clear()
    assert client.get("/api/shop/lookup", params={"code": "RSH320AB00"}).status_code == 401


def test_obsolete(client, admin, make_user):
    viewer = make_user("op", role="viewer")
    d = upload(client, admin, number="RSH320AD0000", title="蓋板")
    release(client, admin, d["id"])
    ok(client.post(f"/api/documents/{d['id']}/obsolete", headers=admin))
    assert ok(look(client, viewer, "RSH320AD00"))["matches"][0]["verdict"] == "obsolete"


def model(client, admin):
    top = part(client, admin, "RSH320AA0000", "轉台 RT-320")
    shaft = part(client, admin, "RSH320AB0000", "蝸桿軸")
    seat = part(client, admin, "RSH320AC0000", "軸承座")
    brg = purchased(client, admin, "BRG-7206", "斜角滾珠軸承")
    lines = [{"child_document_id": shaft["id"], "quantity": 1}, {"child_document_id": seat["id"], "quantity": 2},
             {"child_part_id": brg["id"], "quantity": 4}]
    assert put_bom(client, admin, top["id"], lines).status_code == 200
    for x in (shaft, seat, top):
        release(client, admin, x["id"])
    return top, shaft, seat


def test_machine_view_frozen_vs_latest(client, admin, make_user):
    viewer = make_user("op", role="viewer")
    top, shaft, seat = model(client, admin)
    shipped = ok(client.post("/api/machines", headers=admin, json={"serial": "RT-2027-001", "model_document_id": top["id"],
                                                                   "status": "shipped", "customer": "大成機械"}), 201)
    assert shipped["config_frozen_at"]
    ok(client.post("/api/machines", headers=admin, json={"serial": "RT-2027-002", "model_document_id": top["id"], "status": "building"}), 201)

    r = ok(look(client, viewer, "rt-2027-001"))
    assert r["kind"] == "machine" and r["serial"] == "RT-2027-001"

    revise_release(client, admin, shaft["id"])
    f = ok(client.get("/api/shop/machines/RT-2027-001", headers=viewer))
    assert f["basis"] == "frozen" and f["rows"][0]["level"] == 0 and len(f["rows"]) == 4
    s = next(x for x in f["rows"] if x["number"].startswith("RSH320AB00"))
    assert s["revision"] == "00" and s["current_revision"] == "01" and s["lag"] and s["version"]["revision"] == "00"
    assert f["lag_count"] == 1
    assert next(x for x in f["rows"] if x["kind"] == "part")["version"] is None

    b = ok(client.get("/api/shop/machines/RT-2027-002", headers=viewer))
    s = next(x for x in b["rows"] if x["number"].startswith("RSH320AB00"))
    assert b["basis"] == "latest" and s["revision"] == "01" and not s["lag"] and s["number"] == "RSH320AB0001"
    assert client.get("/api/shop/machines/NOPE", headers=viewer).status_code == 404


def test_machine_view_query_count_flat(client, admin):
    counter = perf_bench.QueryCounter(engine)
    try:
        top = part(client, admin, "RSH500AA0000", "搖擺頭 SW-500")
        kids = [part(client, admin, f"RSH500B{i:03d}00", f"零件{i}") for i in range(12)]
        assert put_bom(client, admin, top["id"], [{"child_document_id": k["id"], "quantity": 1} for k in kids[:3]]).status_code == 200
        for k in kids:
            release(client, admin, k["id"])
        release(client, admin, top["id"])
        ok(client.post("/api/machines", headers=admin, json={"serial": "SW-1", "model_document_id": top["id"], "status": "shipped"}), 201)

        def count():
            with counter.capture():
                ok(client.get("/api/shop/machines/SW-1", headers=admin))
            return len(counter.items)

        small = count()
        ok(client.post(f"/api/documents/{top['id']}/revise", headers=admin, json={"comment": "加零件"}))
        assert put_bom(client, admin, top["id"], [{"child_document_id": k["id"], "quantity": 1} for k in kids]).status_code == 200
        release(client, admin, top["id"])
        ok(client.post("/api/machines/1/freeze", headers=admin, json={"reason": "加零件"}))
        big = count()
        assert big <= small + 2, (small, big)
    finally:
        counter.close()


def test_views_recent_check_and_settings(client, admin, make_user):
    viewer = make_user("op", role="viewer")
    other = make_user("op2", role="viewer")
    a = upload(client, admin, number="RSH320AE0000", title="分度盤")
    b = upload(client, admin, number="RSH320AF0000", title="夾緊環")
    for d in (a, b):
        release(client, admin, d["id"])
    va = versions(client, admin, a["id"])[0]["id"]
    vb = versions(client, admin, b["id"])[0]["id"]
    for doc, v in ((a, va), (b, vb), (a, va)):
        assert client.post("/api/shop/views", headers=viewer, json={"document_id": doc["id"], "version_id": v, "source": "scan"}).status_code == 204
    rec = ok(client.get("/api/shop/recent", headers=viewer))
    assert [x["document_id"] for x in rec] == [a["id"], b["id"]] and rec[0]["viewed_revision"] == "00"
    assert ok(client.get("/api/shop/recent", headers=other)) == []
    # 工作版本、錯配的版本不能記錄
    ok(client.post(f"/api/documents/{a['id']}/revise", headers=admin, json={"comment": "x"}))
    work = versions(client, admin, a["id"])[0]["id"]
    assert client.post("/api/shop/views", headers=viewer, json={"document_id": a["id"], "version_id": work}).status_code == 409
    assert client.post("/api/shop/views", headers=viewer, json={"document_id": a["id"], "version_id": vb}).status_code == 404

    release(client, admin, a["id"])
    c = ok(client.get("/api/shop/check", headers=viewer, params={"ids": f"{a['id']},{b['id']},999,x"}))
    assert c[str(a["id"])]["latest_revision"] == "01" and c[str(b["id"])]["latest_revision"] == "00" and "999" not in c

    assert ok(client.get("/api/shop/settings", headers=viewer)) == {"offline_limit": 20, "idle_logout_minutes": 0}
    assert client.put("/api/shop/settings", headers=viewer, json={"offline_limit": 5}).status_code == 403
    assert client.put("/api/shop/settings", headers=admin, json={"offline_limit": 101}).status_code == 422
    assert client.put("/api/shop/settings", headers=admin, json={"idle_logout_minutes": "x"}).status_code == 422
    assert ok(client.put("/api/shop/settings", headers=admin, json={"offline_limit": 5, "idle_logout_minutes": 15})) == {
        "offline_limit": 5, "idle_logout_minutes": 15}
    assert ok(client.get("/api/shop/settings", headers=viewer))["offline_limit"] == 5

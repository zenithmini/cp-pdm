# ruff: noqa: E501
"""P67：舊圖匯入精靈。"""

import io

import pytest
from openpyxl import load_workbook

from app.config import get_settings
from tests.test_calcs import ok


@pytest.fixture
def nas(tmp_path, monkeypatch):
    root = tmp_path / "nas"
    m = root / "RT250"
    (m / "C軸").mkdir(parents=True)
    (m / "C軸" / "RSH320AB0002 主殼.SLDPRT").write_bytes(b"part rev 02")
    (m / "C軸" / "RSH320AB0003 主殼.SLDPRT").write_bytes(b"part rev 03")
    (m / "C軸" / "RSH320AB0003 主殼.SLDDRW").write_bytes(b"drawing rev 03")
    (m / "C軸" / "RSH320AC0001_蓋板.STEP").write_bytes(b"step cover")
    (m / "C軸" / "蝸桿規格書.pdf").write_bytes(b"%PDF-1.4 spec")
    (m / "C軸" / "Thumbs.db").write_bytes(b"x")
    (m / "共用").mkdir()
    (m / "共用" / "bad 舊圖.dwg").write_bytes(b"dwg without number")
    (m / "共用" / "RSH320AB0003 主殼.SLDPRT").write_bytes(b"part rev 03")  # 與 C軸 的同檔名同內容
    (root / "RT500").mkdir()
    monkeypatch.setattr(get_settings(), "import_root", str(root))
    return root


def rows(client, h, bid, tab=""):
    return ok(client.get(f"/api/imports/{bid}/rows", headers=h, params={"tab": tab}))


def by_name(r):
    return {x["rel_path"]: x for x in r["items"]}


def test_browse_and_permissions(client, admin, make_user, nas):
    eng = make_user("eng")
    ok(client.get("/api/imports/browse", headers=eng), 403)
    ok(client.get("/api/imports", headers=eng), 403)
    top = ok(client.get("/api/imports/browse", headers=admin))
    assert top["available"] and top["dirs"] == ["RT250", "RT500"] and top["files"] == 7  # 略過 Thumbs.db
    sub = ok(client.get("/api/imports/browse", headers=admin, params={"path": "RT250"}))
    assert sub["path"] == "RT250" and sub["dirs"] == ["C軸", "共用"] and len(sub["samples"]) >= 3
    ok(client.get("/api/imports/browse", headers=admin, params={"path": "../"}), 422)
    ok(client.get("/api/imports/browse", headers=admin, params={"path": "nope"}), 404)
    ok(client.post("/api/imports", headers=admin, json={"source": "mount", "source_path": "../etc"}), 422)
    # 圖號規則試算
    t = ok(client.post("/api/imports/regex-test", headers=admin, json={"regex": r"^([A-Z0-9][A-Z0-9-]*)(?=[\s_]|$)", "names": ["RSH320AB0003 主殼.SLDPRT", "bad 舊圖.dwg", "RSH320AC0001_蓋板.STEP"]}))
    assert t[0]["number"] == "RSH320AB0003" and t[0]["title"] == "主殼" and t[0]["revision"] == "03"
    assert t[1]["number"] == "" and "自動編號" in t[1]["problem"]
    assert t[2]["number"] == "RSH320AC0001" and t[2]["title"] == "蓋板"
    ok(client.post("/api/imports/regex-test", headers=admin, json={"regex": "([", "names": []}), 422)


def test_wizard_full_flow(client, admin, nas):
    # 既有料號：RSH320AC00 已有 3D 與料號；匯入的 STEP 是 01 版（新版次）
    client.post("/api/documents", headers=admin, data={"title": "蓋板", "doc_type": "model_3d", "doc_number": "RSH320AC0000"}, files={"file": ("a.step", b"old cover")})
    ok(client.post("/api/items", headers=admin, json={"number": "RSH320AC00"}), 201)
    b = ok(client.post("/api/imports", headers=admin, json={"source": "mount", "source_path": "RT250", "project_code": "RT250", "released": True}))
    bid = b["id"]
    assert b["status"] == "draft" and b["name"] == "RT250" and b["project"]["code"] == "RT250"
    ok(client.post(f"/api/imports/{bid}/start", headers=admin), 409)  # 還沒預覽
    b = ok(client.post(f"/api/imports/{bid}/analyze", headers=admin))
    assert b["status"] == "ready", b["message"]
    c = b["counts"]
    assert c["files"] == 7 and c["new"] == 4 and c["revision"] == 2 and c["skip"] == 1
    allr = by_name(rows(client, admin, bid))
    p2, p3 = allr["C軸/RSH320AB0002 主殼.SLDPRT"], allr["C軸/RSH320AB0003 主殼.SLDPRT"]
    assert p2["action"] == "new" and p2["doc_number"] == "RSH320AB0002" and p2["title"] == "主殼"
    assert p3["action"] == "revision" and p3["revision"] == "03" and p3["seq"] > p2["seq"]
    assert allr["C軸/RSH320AB0003 主殼.SLDDRW"]["action"] == "new"  # 工程圖與零件同號是不同文件
    assert allr["C軸/RSH320AC0001_蓋板.STEP"]["action"] == "revision" and allr["C軸/RSH320AC0001_蓋板.STEP"]["item_match"] == "existing"
    assert allr["共用/RSH320AB0003 主殼.SLDPRT"]["action"] == "skip"
    bad = allr["共用/bad 舊圖.dwg"]
    assert bad["action"] == "new" and bad["doc_number"] == "" and "自動編號" in bad["problem"]
    assert p2["item_match"] == "missing"
    assert {r["rel_path"] for r in rows(client, admin, bid, "problem")["items"]} == {"共用/bad 舊圖.dwg"}

    # 逐筆修正：替擷取不到的舊圖填圖號、排除規格書、勾選建立料號
    r = ok(client.patch(f"/api/imports/{bid}/rows/{bad['id']}", headers=admin, json={"fix_number": "RSH320AD0000", "fix_title": "舊底板"}))
    assert r["row"]["doc_number"] == "RSH320AD0000" and r["row"]["title"] == "舊底板" and r["row"]["problem"] == ""
    pdf = allr["C軸/蝸桿規格書.pdf"]
    assert ok(client.patch(f"/api/imports/{bid}/rows/{pdf['id']}", headers=admin, json={"excluded": True}))["row"]["action"] == "excluded"
    ok(client.patch(f"/api/imports/{bid}/rows/{allr['C軸/RSH320AC0001_蓋板.STEP']['id']}", headers=admin, json={"create_item": True}), 422)
    ok(client.patch(f"/api/imports/{bid}/rows/{p2['id']}", headers=admin, json={"create_item": True}))
    xl = load_workbook(io.BytesIO(client.get(f"/api/imports/{bid}/report.xlsx", headers=admin).content))
    assert xl.sheetnames == ["總覽", "檔案"] and xl["檔案"].max_row == 8

    # 匯入（測試是 inline，同步完成）
    b = ok(client.post(f"/api/imports/{bid}/start", headers=admin))
    assert b["status"] == "done", b["message"]
    c = b["counts"]
    assert c["done"] == 5 and c["error"] == 0 and c["excluded"] == 1
    pp = b["postprocess"]
    assert pp["items_created"] + pp["items_existing"] == 1 and not pp["item_errors"] and pp["versions"] == 5
    ok(client.post(f"/api/imports/{bid}/start", headers=admin), 409)
    ok(client.patch(f"/api/imports/{bid}/rows/{p2['id']}", headers=admin, json={"fix_title": "x"}), 409)
    allr = by_name(rows(client, admin, bid))
    part = allr["C軸/RSH320AB0003 主殼.SLDPRT"]["document"]
    assert part["number"] == "RSH320AB0003" and part["revision"] == "03"
    d = ok(client.get(f"/api/documents/{part['id']}", headers=admin))
    assert d["state"] == "released" and d["project"]["code"] == "RT250"
    assert d["attributes"]["來源路徑"] == "RT250/C軸/RSH320AB0002 主殼.SLDPRT"
    assert allr["C軸/RSH320AC0001_蓋板.STEP"]["document"]["revision"] == "01"
    assert allr["共用/bad 舊圖.dwg"]["document"]["number"] == "RSH320AD0000"
    assert ok(client.get("/api/items", headers=admin, params={"q": "RSH320AB00"}))["items"][0]["number"] == "RSH320AB00"

    # 抽查：寫回上線驗收
    ok(client.post("/api/go-live/defaults", headers=admin))
    s = ok(client.post(f"/api/imports/{bid}/sample", headers=admin, json={"size": 3}))
    assert s["added"] == 3
    sampled = rows(client, admin, bid, "sampled")["items"]
    ok(client.patch(f"/api/imports/{bid}/rows/{sampled[0]['id']}/check", headers=admin, json={"result": "wrong"}), 422)
    ok(client.patch(f"/api/imports/{bid}/rows/{sampled[0]['id']}/check", headers=admin, json={"result": "wrong", "note": "名稱應為主殼體"}))
    for x in sampled[1:]:
        ok(client.patch(f"/api/imports/{bid}/rows/{x['id']}/check", headers=admin, json={"result": "ok"}))
    ov = ok(client.get("/api/go-live", headers=admin))
    nas_item = next(i for i in ov["items"] if i["code"] == "import.nas")
    spot = next(i for i in ov["items"] if i["code"] == "import.spot_check")
    assert nas_item["latest"]["status"] == "pass" and nas_item["latest"]["source"] == "import"
    assert spot["latest"]["status"] == "fail" and "名稱應為主殼體" in spot["latest"]["note"]
    ok(client.patch(f"/api/imports/{bid}/rows/{sampled[0]['id']}/check", headers=admin, json={"result": "ok"}))
    spot = next(i for i in ok(client.get("/api/go-live", headers=admin))["items"] if i["code"] == "import.spot_check")
    assert spot["latest"]["status"] == "pass"

    # 重複匯入同一個資料夾：全部跳過
    b2 = ok(client.post("/api/imports", headers=admin, json={"source": "mount", "source_path": "RT250"}))
    b2 = ok(client.post(f"/api/imports/{b2['id']}/analyze", headers=admin))
    assert b2["counts"]["skip"] == 6 and b2["counts"]["new"] == 1  # 被排除的規格書這次會匯入
    assert len(ok(client.get("/api/imports", headers=admin))) == 2


def test_upload_source_errors_and_retry(client, admin, monkeypatch):
    b = ok(client.post("/api/imports", headers=admin, json={"source": "upload", "source_path": "舊圖", "name": "上傳測試", "folder_as_project": True}))
    bid = b["id"]
    ok(client.post(f"/api/imports/{bid}/analyze", headers=admin), 422)  # 還沒上傳
    files = [("files", ("a", b"m1", "application/octet-stream")), ("files", ("b", b"d1", "application/octet-stream")), ("files", ("c", b"z", "application/octet-stream"))]
    paths = ["P-01/MD-0100 馬達座.SLDPRT", "P-01/MD-0100 馬達座.SLDDRW", "P-01/~$lock.docx"]
    r = ok(client.post(f"/api/imports/{bid}/upload", headers=admin, files=files, data={"paths": paths}))
    assert r["added"] == 2 and r["files"] == 2
    ok(client.post(f"/api/imports/{bid}/upload", headers=admin, files=files[:1], data={"paths": ["../x.dwg"]}), 422)
    b = ok(client.post(f"/api/imports/{bid}/analyze", headers=admin))
    assert b["counts"]["new"] == 2 and b["counts"]["item_missing"] == 2
    assert ok(client.post(f"/api/imports/{bid}/create-items", headers=admin, json={"on": True}))["counts"]["item_create"] == 2

    # 第一個檔案匯入失敗 → 其他照常；修正後重試
    from app.services import importer

    real = importer.import_file
    calls = {"n": 0}

    def flaky(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ValueError("模擬讀取失敗")
        return real(*a, **k)

    monkeypatch.setattr(importer, "import_file", flaky)
    b = ok(client.post(f"/api/imports/{bid}/start", headers=admin))
    assert b["status"] == "done" and b["counts"]["done"] == 1 and b["counts"]["error"] == 1
    assert b["postprocess"]["items_created"] == 1  # 未發行的圖也可以先建料號（草稿）
    err = rows(client, admin, bid, "error")["items"][0]
    assert "模擬讀取失敗" in err["error"]
    b = ok(client.post(f"/api/imports/{bid}/retry", headers=admin))
    assert b["counts"]["done"] == 2 and b["counts"]["error"] == 0
    assert b["postprocess"]["items_created"] == 0 and b["postprocess"]["items_existing"] == 1  # 零件與工程圖同一個料號
    d = next(x for x in rows(client, admin, bid)["items"])["document"]
    assert ok(client.get(f"/api/documents/{d['id']}", headers=admin))["project"]["code"] == "P-01"
    ok(client.delete(f"/api/imports/{bid}", headers=admin))
    ok(client.get(f"/api/imports/{bid}", headers=admin), 404)


def test_cancel(client, admin, nas, monkeypatch):
    b = ok(client.post("/api/imports", headers=admin, json={"source": "mount", "source_path": "RT250"}))
    bid = b["id"]
    ok(client.post(f"/api/imports/{bid}/analyze", headers=admin))
    ok(client.post(f"/api/imports/{bid}/cancel", headers=admin), 409)
    from app.services import importer

    real = importer.import_file

    def cancel_after_first(db, *a, **k):
        res = real(db, *a, **k)
        from app.models import ImportBatch

        db.get(ImportBatch, bid).cancel_requested = True
        return res

    monkeypatch.setattr(importer, "import_file", cancel_after_first)
    b = ok(client.post(f"/api/imports/{bid}/start", headers=admin))
    assert b["status"] == "cancelled" and b["counts"]["done"] == 1 and b["counts"]["pending"] >= 4
    monkeypatch.setattr(importer, "import_file", real)
    b = ok(client.post(f"/api/imports/{bid}/retry", headers=admin))
    assert b["status"] == "done" and b["counts"]["pending"] == 0


def test_migration_downgrade():
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import inspect

    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0052")
    assert "import_batches" not in inspect(engine).get_table_names()
    command.upgrade(cfg, "head")
    assert {"import_batches", "import_rows"} <= set(inspect(engine).get_table_names())

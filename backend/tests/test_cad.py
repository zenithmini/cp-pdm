"""P6：CAD Worker 工作佇列、參考檔、回寫衍生檔／BOM／屬性、權限。"""

import io
import json
from datetime import timedelta

import pytest
from PIL import Image

from app.db import SessionLocal
from app.models import CadJob, utcnow
from tests.bom_helpers import purchased, put_bom, release
from tests.pdf_helpers import make_pdf
from tests.test_ai_index_qa import upload_file
from tests.test_similar import box, stl_binary


def png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), "steelblue").save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture
def worker(client, admin):
    key = client.post("/api/api-keys", headers=admin, json={"name": "CAD Worker", "scopes": ["cad_worker"]}).json()["key"]
    return {"X-API-Key": key}


def claim(client, worker, name="cad-pc"):
    r = client.post("/api/cad/jobs/claim", headers=worker, json={"worker_name": name, "adapters": ["fake"]})
    assert r.status_code in (200, 204), r.text
    return r.json() if r.status_code == 200 else None


def complete(client, worker, job, result=None, **files):
    r = client.post(
        f"/api/cad/jobs/{job['id']}/complete",
        headers=worker,
        data={"attempt": str(job["attempt"]), "result": json.dumps(result or {})},
        files={k: (f"x.{k}", v) for k, v in files.items()},
    )
    return r


def test_enqueue_kinds_and_dedupe(client, admin, worker):
    upload_file(client, admin, "RSH320AB0000", "主殼", "model_3d", "RSH320AB0000 主殼.SLDPRT", b"sw-part-1")
    upload_file(client, admin, "RSH320AC0000", "底座", "drawing_2d", "RSH320AC0000.dwg", b"dwg-1")
    upload_file(client, admin, "RSH320AD0000", "說明", "drawing_2d", "a.pdf", b"%PDF")  # 不是 CAD 原檔
    st = client.get("/api/cad/status", headers=admin).json()
    assert st["counts"]["pending"] == 2

    j1 = claim(client, worker)
    assert j1["kind"] == "sw_part" and j1["file"]["filename"] == "RSH320AB0000 主殼.SLDPRT" and j1["attempt"] == 1
    j2 = claim(client, worker)
    assert j2["kind"] == "dwg"
    assert claim(client, worker) is None
    assert client.get("/api/cad/status", headers=admin).json()["workers"][0]["name"] == "cad-pc"

    # Worker 只能下載處理中工作的檔案
    assert client.get(f"/api/cad/files/{j1['file']['file_id']}", headers=worker).content == b"sw-part-1"
    assert complete(client, worker, j1, {"properties": {}}, step=b"ISO-10303-21;").status_code == 200
    assert client.get(f"/api/cad/files/{j1['file']['file_id']}", headers=worker).status_code == 403

    # 同內容的檔案再上傳到另一份文件：直接沿用結果，不再排工作
    doc = upload_file(client, admin, "RSH320AE0000", "主殼複製", "model_3d", "copy.sldprt", b"sw-part-1")
    v = client.get(f"/api/documents/{doc['id']}/versions", headers=admin).json()[0]
    assert v["cad"]["status"] == "done" and v["renditions"] == ["step"]


def test_worker_key_scope_and_admin_only(client, admin, make_user):
    erp = client.post("/api/api-keys", headers=admin, json={"name": "ERP"}).json()["key"]
    assert client.post("/api/cad/jobs/claim", headers={"X-API-Key": erp}, json={"worker_name": "x"}).status_code == 403
    assert client.post("/api/cad/jobs/claim", json={"worker_name": "x"}).status_code == 401
    eng = make_user("eng")
    assert client.get("/api/cad/status", headers=eng).status_code == 403
    assert client.post("/api/cad/requeue", headers=eng).status_code == 403


def test_assembly_bom_properties_and_renditions(client, admin, worker):
    shell = upload_file(client, admin, "RSH320AB0000", "主殼", "model_3d", "RSH320AB0000.sldprt", b"shell")
    brg = purchased(client, admin)
    asm = upload_file(client, admin, "RSH320AA0000", "組立", "model_3d", "RSH320AA0000 組立.sldasm", b"asm")
    while (j := claim(client, worker))["kind"] != "sw_assembly":
        complete(client, worker, j)
    result = {
        "bom": [
            {"find_no": "1", "number": "RSH320AB0000", "name": "主殼", "quantity": 1},
            {"find_no": "2", "number": "BRG-6204ZZ", "name": "軸承", "quantity": 2},
            {"find_no": "3", "number": "XX-1", "name": "未知", "quantity": 4},
        ],
        "properties": {"描述": "主機組立", "材質": "SS400", "Other": "x"},
        "notes": ["2 個元件被抑制，未列入 BOM"],
    }
    r = complete(client, worker, j, result, step=b"ISO-10303-21;", stl=stl_binary(box(10, 20, 30)), png=png_bytes())
    assert r.status_code == 200, r.text

    v = client.get(f"/api/documents/{asm['id']}/versions", headers=admin).json()[0]
    assert sorted(v["renditions"]) == ["png", "step", "stl"] and v["has_thumbnail"] and v["cad"]["notes"]
    tree = client.get(f"/api/documents/{asm['id']}/bom", headers=admin).json()
    assert tree["bom_source"] == "cad" and tree["unresolved"] == 1
    assert {ln["document"]["id"] if ln["document"] else ln["part"]["id"] for ln in tree["lines"] if ln["document"] or ln["part"]} == {shell["id"], brg["id"]}
    # 屬性：名稱不同 → 建議；材質原本空白 → 自動套用；沒對照的屬性略過
    d = client.get(f"/api/documents/{asm['id']}", headers=admin).json()
    assert d["attributes"]["材質"] == "SS400" and d["title"] == "組立"
    sugg = client.get("/api/ai/suggestions", headers=admin, params={"target_type": "document", "target_id": asm["id"]}).json()
    assert [(s["field"], s["value"], s["provider"]) for s in sugg] == [("title", "主機組立", "cad")]
    # 衍生檔下載
    r = client.get(f"/api/documents/{asm['id']}/versions/{v['id']}/rendition/step", headers=admin)
    assert r.content == b"ISO-10303-21;" and "RSH320AA0000" in r.headers["content-disposition"]
    assert client.get(f"/api/documents/{asm['id']}/versions/{v['id']}/rendition/pdf", headers=admin).status_code == 404
    # STL 產生外形特徵
    from app.models import GeometrySignature

    with SessionLocal() as db:
        from app.models import DocumentVersion

        assert db.get(GeometrySignature, db.get(DocumentVersion, v["id"]).file_id) is not None


def test_bom_policy_if_empty_and_released(client, admin, worker):
    asm = upload_file(client, admin, "RSH320AA0000", "組立", "model_3d", "a.sldasm", b"asm")
    put_bom(client, admin, asm["id"], [{"number": "MANUAL-1", "quantity": 1}])
    assert client.put("/api/cad/settings", headers=admin, json={"bom_policy": "if_empty"}).status_code == 200
    j = claim(client, worker)
    complete(client, worker, j, {"bom": [{"number": "CAD-1", "quantity": 1}]})
    lines = client.get(f"/api/documents/{asm['id']}/bom", headers=admin).json()["lines"]
    assert [ln["number"] for ln in lines] == ["MANUAL-1"]

    # 已發行且有 BOM 的版本凍結；重新轉檔也不覆寫
    client.put("/api/cad/settings", headers=admin, json={"bom_policy": "overwrite"})
    release(client, admin, asm["id"])
    v = client.get(f"/api/documents/{asm['id']}/versions", headers=admin).json()[0]
    assert client.post(f"/api/documents/{asm['id']}/versions/{v['id']}/cad/retry", headers=admin).status_code == 200
    j = claim(client, worker)
    complete(client, worker, j, {"bom": [{"number": "CAD-1", "quantity": 1}]})
    lines = client.get(f"/api/documents/{asm['id']}/bom", headers=admin).json()["lines"]
    assert [ln["number"] for ln in lines] == ["MANUAL-1"]


def test_drawing_references(client, admin, worker):
    part = upload_file(client, admin, "RSH320AB0000", "主殼", "model_3d", "RSH320AB0000.sldprt", b"part")
    asm = upload_file(client, admin, "RSH320AA0000", "組立", "model_3d", "RSH320AA0000.sldasm", b"asm")
    put_bom(client, admin, asm["id"], [{"child_document_id": part["id"], "quantity": 2}])
    upload_file(client, admin, "RSH320AA0000", "組立圖", "drawing_2d", "RSH320AA0000.slddrw", b"drw")
    jobs = {}
    while j := claim(client, worker):
        jobs[j["kind"]] = j
    assert [r["filename"] for r in jobs["sw_assembly"]["references"]] == ["RSH320AB0000.sldprt"]
    refs = sorted((r["filename"], r["role"]) for r in jobs["sw_drawing"]["references"])
    assert refs == [("RSH320AA0000.sldasm", "model"), ("RSH320AB0000.sldprt", "component")]
    for r in jobs["sw_drawing"]["references"]:
        assert client.get(f"/api/cad/files/{r['file_id']}", headers=worker).status_code == 200
    pdf = make_pdf(["名稱：組立圖"])
    assert complete(client, worker, jobs["sw_drawing"], {"properties": {"設計者": "王小明"}}, pdf=pdf).status_code == 200
    doc_id = jobs["sw_drawing"]["document"]["id"]
    v = client.get(f"/api/documents/{doc_id}/versions", headers=admin).json()[0]
    assert v["renditions"] == ["pdf"] and v["has_thumbnail"]  # PDF 第一頁當縮圖
    assert client.get(f"/api/documents/{doc_id}", headers=admin).json()["attributes"]["設計者"] == "王小明"


def test_fail_retry_lease_and_stale_worker(client, admin, worker):
    doc = upload_file(client, admin, "RSH320AB0000", "主殼", "model_3d", "a.sldprt", b"part")
    j = claim(client, worker)
    r = client.post(f"/api/cad/jobs/{j['id']}/fail", headers=worker, json={"attempt": 1, "error": "SolidWorks 無法開啟"})
    assert r.json()["status"] == "pending"
    j = claim(client, worker)
    assert j["attempt"] == 2
    # 心跳延長租約；舊的 attempt 不能回寫
    assert client.post(f"/api/cad/jobs/{j['id']}/heartbeat", headers=worker, json={"attempt": 2}).status_code == 200
    assert client.post(f"/api/cad/jobs/{j['id']}/heartbeat", headers=worker, json={"attempt": 1}).status_code == 409

    # Worker 當掉：租約過期後被另一個 Worker 領走
    with SessionLocal() as db:
        db.get(CadJob, j["id"]).lease_until = utcnow() - timedelta(seconds=1)
        db.commit()
    j3 = claim(client, worker, "cad-pc-2")
    assert j3["id"] == j["id"] and j3["attempt"] == 3
    assert complete(client, worker, j).status_code == 409  # 舊 Worker 的結果不採用
    r = client.post(f"/api/cad/jobs/{j3['id']}/fail", headers=worker, json={"attempt": 3, "error": "還是打不開"})
    assert r.json()["status"] == "failed"  # 超過 3 次

    st = client.get("/api/cad/status", headers=admin).json()
    assert st["counts"]["failed"] == 1 and st["failed"][0]["error"] == "還是打不開"
    v = client.get(f"/api/documents/{doc['id']}/versions", headers=admin).json()[0]
    assert v["cad"]["status"] == "failed"
    assert client.post(f"/api/cad/jobs/{j3['id']}/retry", headers=admin).json()["status"] == "pending"
    j = claim(client, worker)
    assert j["attempt"] == 1
    r = client.post(f"/api/cad/jobs/{j['id']}/fail", headers=worker, json={"attempt": 1, "error": "檔案損毀", "permanent": True})
    assert r.json()["status"] == "failed"


def test_requeue_existing_and_settings_validation(client, admin, worker):
    from app.db import SessionLocal as S

    upload_file(client, admin, "RSH320AB0000", "主殼", "model_3d", "a.sldprt", b"part")
    with S() as db:  # 模擬 P6 之前匯入、沒有工作的檔案
        db.query(CadJob).delete()
        db.commit()
    assert client.post("/api/cad/requeue", headers=admin).json() == {"queued": 1}
    assert client.post("/api/cad/requeue", headers=admin).json() == {"queued": 0}
    bad = client.put("/api/cad/settings", headers=admin, json={"property_map": [{"property": "材質", "field": "material"}]})
    assert bad.status_code == 422
    ok = client.put("/api/cad/settings", headers=admin, json={"property_map": [{"property": "Mat", "field": "attr:材質"}], "auto_apply_empty": False})
    assert ok.json()["property_map"] == [{"property": "Mat", "field": "attr:材質"}]
    j = claim(client, worker)
    assert j["property_names"] == ["Mat"]
    assert complete(client, worker, j, {"properties": {"mat": "S45C"}}).status_code == 200

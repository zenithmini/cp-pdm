"""P5：版本比較、ECN 變更摘要、送審前檢查。"""

from tests.bom_helpers import part, purchased, put_bom, release
from tests.pdf_helpers import make_pdf
from tests.test_ai_index_qa import set_ai, upload_file


def _assembly(client, admin):
    asm = part(client, admin, "RSH320AA0000", "組立")
    p1 = part(client, admin, "RSH320AB0000", "主殼")
    p2 = part(client, admin, "RSH320AC0000", "蓋板")
    brg = purchased(client, admin)
    r = put_bom(
        client,
        admin,
        asm["id"],
        [
            {"child_document_id": p1["id"], "quantity": 1},
            {"child_document_id": p2["id"], "quantity": 2},
            {"number": "XX-999", "name": "不明零件", "quantity": 1},
        ],
    )
    assert r.status_code == 200, r.text
    return asm, p1, p2, brg


def test_compare_and_ecn_summary(client, admin):
    asm, p1, p2, brg = _assembly(client, admin)
    release(client, admin, asm["id"])
    ecn = client.post("/api/changes/ecn", headers=admin, json={"title": "改用軸承", "description": "蓋板減為一片", "document_ids": [asm["id"]]}).json()
    assert client.post(f"/api/changes/ecn/{ecn['id']}/execute", headers=admin).status_code == 200
    r = put_bom(
        client,
        admin,
        asm["id"],
        [
            {"child_document_id": p1["id"], "quantity": 1},
            {"child_document_id": p2["id"], "quantity": 1},
            {"child_part_id": brg["id"], "quantity": 2},
        ],
    )
    assert r.status_code == 200, r.text

    d = client.get(f"/api/documents/{asm['id']}/compare", headers=admin).json()
    assert d["from"]["revision"] == "00" and d["to"]["revision"] == "01"
    assert [x["number"] for x in d["bom"]["added"]] == ["BRG-6204ZZ"]
    assert [x["number"] for x in d["bom"]["removed"]] == ["XX-999"]
    ch = d["bom"]["changed"][0]
    assert ch["number"] == "RSH320AC00" and ch["from_quantity"] == 2 and ch["quantity"] == 1

    # AI 關閉：草稿就是程式產生的條列
    out = client.post(f"/api/changes/ecn/{ecn['id']}/summary", headers=admin).json()
    assert out["ai"] is False and out["error"] is None
    assert "BOM 新增：BRG-6204ZZ" in out["draft"] and "BOM 刪除：XX-999" in out["draft"] and "2 PCS → 1 PCS" in out["draft"]

    set_ai(client, admin, provider="fake")
    out = client.post(f"/api/changes/ecn/{ecn['id']}/summary", headers=admin).json()
    assert out["ai"] is True and out["draft"].startswith("（測試回答）")

    set_ai(client, admin, provider="manual")
    out = client.post(f"/api/changes/ecn/{ecn['id']}/summary", headers=admin).json()
    assert out["manual"]["task"] == "summary" and "BRG-6204ZZ" in out["manual"]["prompt"] and "改用軸承" in out["manual"]["prompt"]


def test_compare_specific_versions(client, admin):
    doc = upload_file(client, admin, "RSH320AB0000", "主殼", "drawing_2d", "a.pdf", b"%PDF-1")
    v1 = doc["latest_version"]["id"]
    assert client.post(f"/api/documents/{doc['id']}/checkout", headers=admin).status_code == 200
    v2 = client.post(f"/api/documents/{doc['id']}/checkin", headers=admin, files={"file": ("b.pdf", b"%PDF-2")}).json()["id"]
    d = client.get(f"/api/documents/{doc['id']}/compare", headers=admin, params={"from": v1, "to": v2}).json()
    assert d["file_changed"] and d["filename_changed"] and not d["has_bom"]
    assert client.get(f"/api/documents/{doc['id']}/compare", headers=admin, params={"from": 99999}).status_code == 404


def test_precheck_rules(client, admin):
    asm, p1, p2, _ = _assembly(client, admin)
    # 作廢的規範與引用它的圖面
    std = upload_file(client, admin, "STD-OLD-01", "舊版螺栓規範", "standard", "s.pdf", make_pdf(["舊規範"]))
    release(client, admin, std["id"])
    assert client.post(f"/api/documents/{std['id']}/obsolete", headers=admin, json={"reason": "改版"}).status_code == 200
    dwg = upload_file(
        client, admin, "RSH320AD0000", "支架", "drawing_2d", "RSH320AD0001 支架.pdf", make_pdf(["名稱：支架\n依 STD-OLD-01 鎖附"])
    )
    wrong = upload_file(client, admin, "RSH320AE0000", "底板", "drawing_2d", "RSH320AF0000.pdf", make_pdf(["名稱：底板"]))

    r = client.post("/api/ai/precheck", headers=admin, json={"document_ids": [asm["id"], dwg["id"], wrong["id"]]})
    assert r.status_code == 200, r.text
    out = r.json()
    codes = {(f["number"], f["code"]) for f in out["findings"]}
    assert ("RSH320AA00", "bom_unresolved") in codes or any(c == "bom_unresolved" for _, c in codes)
    assert any(c == "obsolete_reference" for _, c in codes)
    assert any(c == "filename_revision" for _, c in codes)
    assert any(c == "filename_number" for _, c in codes)
    assert out["findings"][0]["level"] == "error"  # 錯誤排前面

    # AI 讀標題欄：缺欄位與圖號不一致
    set_ai(client, admin, provider="fake")
    out = client.post("/api/ai/precheck", headers=admin, json={"document_ids": [dwg["id"]], "use_ai": True}).json()
    ai_codes = [f["code"] for f in out["findings"] if f["basis"] == "AI 讀取標題欄"]
    assert ai_codes.count("titleblock_empty") >= 3  # 圖號、版次、材質…讀不到

    set_ai(client, admin, provider="manual")
    out = client.post("/api/ai/precheck", headers=admin, json={"document_ids": [dwg["id"]], "use_ai": True}).json()
    assert out["manual"][0]["task"] == "precheck"
    body = {"task": "precheck", "target_type": "document", "target_id": dwg["id"], "data": {"doc_number": "RSH320AD0009", "revision": "00", "title": "支架", "material": "SS400", "designer": "王", "date": "2026-12-01"}}
    findings = client.post("/api/ai/manual-result", headers=admin, json=body).json()["findings"]
    assert [f["code"] for f in findings] == ["titleblock_number"]


def test_update_ecn_description(client, admin, make_user):
    doc = upload_file(client, admin, "RSH320AB0000", "主殼", "drawing_2d", "a.pdf", b"%PDF")
    ecn = client.post("/api/changes/ecn", headers=admin, json={"title": "改孔位", "document_ids": [doc["id"]]}).json()
    viewer = make_user("viewer", role="viewer")
    assert client.patch(f"/api/changes/ecn/{ecn['id']}", headers=viewer, json={"description": "x"}).status_code == 403
    r = client.patch(f"/api/changes/ecn/{ecn['id']}", headers=admin, json={"description": "■ 主殼 孔位調整"})
    assert r.status_code == 200 and r.json()["description"] == "■ 主殼 孔位調整" and r.json()["title"] == "改孔位"

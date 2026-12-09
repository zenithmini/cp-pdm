"""P5：AI 擷取 metadata → 建議 → 人工套用／忽略。"""

from tests.pdf_helpers import make_pdf
from tests.test_ai_index_qa import set_ai, upload_file
from tests.test_parts import make_class, make_part

TITLE_BLOCK = "名稱：主殼體\n圖號：RSH320AB0000\n版次：00\n材質：SUS304\n表面處理：鈍化\n比例：1:2\n設計者：王小明\n日期：2026-11-30"


def drawing(client, headers, text=TITLE_BLOCK, number="RSH320AB0000", title="主殼"):
    return upload_file(client, headers, number, title, "drawing_2d", f"{number}.pdf", make_pdf([text]))


def suggestions(client, headers, target_type, target_id):
    return client.get("/api/ai/suggestions", headers=headers, params={"target_type": target_type, "target_id": target_id}).json()


def test_extract_drawing_creates_suggestions_only_for_changes(client, admin):
    set_ai(client, admin, provider="fake")
    doc = drawing(client, admin)
    r = client.post(f"/api/documents/{doc['id']}/ai/extract", headers=admin)
    assert r.status_code == 200, r.text
    out = r.json()
    fields = {s["field"]: s for s in out["suggestions"]}
    assert fields["title"]["value"] == "主殼體" and fields["title"]["current_value"] == "主殼"
    assert fields["attr:材質"]["value"] == "SUS304" and fields["attr:材質"]["label"] == "材質"
    assert {"attr:設計者", "attr:日期", "attr:比例", "attr:表面處理"} <= set(fields)
    # 圖號與版次只核對，不建立建議
    checks = {c["label"]: c for c in out["checks"]}
    assert checks["圖號"]["match"] and checks["版次"]["match"]

    # 套用名稱（可修改值）與材質；忽略設計者
    assert client.post(f"/api/ai/suggestions/{fields['title']['id']}/accept", headers=admin, json={"value": "主殼體 A"}).status_code == 200
    assert client.post(f"/api/ai/suggestions/{fields['attr:材質']['id']}/accept", headers=admin).status_code == 200
    assert client.post(f"/api/ai/suggestions/{fields['attr:設計者']['id']}/reject", headers=admin).status_code == 200
    assert client.post(f"/api/ai/suggestions/{fields['attr:設計者']['id']}/accept", headers=admin).status_code == 409

    d = client.get(f"/api/documents/{doc['id']}", headers=admin).json()
    assert d["title"] == "主殼體 A" and d["attributes"]["材質"] == "SUS304" and "設計者" not in d["attributes"]
    left = {s["field"] for s in suggestions(client, admin, "document", doc["id"])}
    assert "title" not in left and "attr:設計者" not in left and "attr:日期" in left

    logs = client.get("/api/audit", headers=admin, params={"action": "ai_accept"}).json()
    assert len(logs) == 2

    # 再擷取一次：已套用的欄位不再建議，舊的未處理建議被取代
    out = client.post(f"/api/documents/{doc['id']}/ai/extract", headers=admin).json()
    fields = {s["field"] for s in out["suggestions"]}
    assert "attr:材質" not in fields and "attr:日期" in fields
    assert len(suggestions(client, admin, "document", doc["id"])) == len(out["suggestions"])


def test_number_mismatch_reported(client, admin):
    set_ai(client, admin, provider="fake")
    doc = drawing(client, admin, text="名稱：主殼\n圖號：RSH320AB9901\n版次：01")
    out = client.post(f"/api/documents/{doc['id']}/ai/extract", headers=admin).json()
    checks = {c["label"]: c for c in out["checks"]}
    assert checks["圖號"]["match"] is False and checks["版次"]["match"] is False
    assert out["suggestions"] == []  # 名稱相同 → 不建議


def test_checked_out_by_other_blocks_accept(client, admin, make_user):
    set_ai(client, admin, provider="fake")
    eng = make_user("eng")
    doc = drawing(client, admin)
    s = client.post(f"/api/documents/{doc['id']}/ai/extract", headers=admin).json()["suggestions"][0]
    assert client.post(f"/api/documents/{doc['id']}/checkout", headers=admin).status_code == 200
    r = client.post(f"/api/ai/suggestions/{s['id']}/accept", headers=eng)
    assert r.status_code == 409 and "簽出" in r.json()["detail"]


def test_non_pdf_rejected(client, admin):
    set_ai(client, admin, provider="fake")
    doc = upload_file(client, admin, "RSH320AB0000", "主殼", "model_3d", "a.step", b"ISO-10303-21;")
    r = client.post(f"/api/documents/{doc['id']}/ai/extract", headers=admin)
    assert r.status_code == 422 and "PDF" in r.json()["detail"]


def test_part_specs_from_datasheet(client, admin):
    set_ai(client, admin, provider="fake")
    pc = make_class(client, admin)
    part = make_part(client, admin, part_class_id=pc["id"], specs={"bore": 20}).json()
    assert client.post(f"/api/parts/{part['id']}/ai/extract", headers=admin).status_code == 422  # 沒有規格書
    sheet = make_pdf(["型號：6204ZZ\n廠牌：NSK\n內徑：20\n外徑：47\n密封：ZZ\n備註：高速用"])
    r = client.post(f"/api/parts/{part['id']}/documents", headers=admin, data={"role": "datasheet"}, files={"file": ("6204.pdf", sheet)})
    assert r.status_code == 201, r.text

    out = client.post(f"/api/parts/{part['id']}/ai/extract", headers=admin).json()
    fields = {s["field"]: s for s in out["suggestions"]}
    assert "spec:bore" not in fields  # 20 == 20.0
    assert fields["spec:od"]["value"] == "47" and fields["spec:seal"]["value"] == "ZZ" and fields["spec:note"]["label"] == "備註"
    assert "model_no" not in fields and "manufacturer" not in fields
    for f in ("spec:od", "spec:seal"):
        assert client.post(f"/api/ai/suggestions/{fields[f]['id']}/accept", headers=admin).status_code == 200
    p = client.get(f"/api/parts/{part['id']}", headers=admin).json()
    assert p["specs"]["od"] == 47 and p["specs"]["seal"] == "ZZ" and p["specs"]["bore"] == 20

    # 規格驗證：選項外的值不能套用
    out = client.post("/api/ai/manual-result", headers=admin, json={"task": "extract", "target_type": "part", "target_id": part["id"], "data": {"spec_seal": "XX"}}).json()
    s = out["suggestions"][0]
    r = client.post(f"/api/ai/suggestions/{s['id']}/accept", headers=admin)
    assert r.status_code in (409, 422)


def test_manual_mode_extract_and_paste_back(client, admin):
    set_ai(client, admin, provider="manual")
    doc = drawing(client, admin)
    out = client.post(f"/api/documents/{doc['id']}/ai/extract", headers=admin).json()
    m = out["manual"]
    assert m["expects_json"] and m["attachments"] == ["RSH320AB0000.pdf"]
    assert "材質" in m["prompt"] and m["target"] == {"type": "document", "id": doc["id"]}

    body = {"task": "extract", "target_type": "document", "target_id": doc["id"], "data": {"material": "S45C", "title": ""}}
    r = client.post("/api/ai/manual-result", headers=admin, json=body)
    assert r.status_code == 200, r.text
    assert [(s["field"], s["value"], s["provider"]) for s in r.json()["suggestions"]] == [("attr:材質", "S45C", "manual")]
    body["data"] = {"weight": "1kg"}
    assert client.post("/api/ai/manual-result", headers=admin, json=body).status_code == 422


def test_auto_extract_after_upload(client, admin):
    set_ai(client, admin, provider="fake", auto_extract=True)
    doc = drawing(client, admin)
    fields = {s["field"] for s in suggestions(client, admin, "document", doc["id"])}
    assert "attr:材質" in fields
    # 一般文件（規範）擷取標準編號與摘要
    std = upload_file(client, admin, "STD-009", "規範", "standard", "s.pdf", make_pdf(["名稱：螺栓鎖附規範\n標準編號：CNS 4355\n摘要：M8 扭力 25 N·m"]))
    fields = {s["field"]: s["value"] for s in suggestions(client, admin, "document", std["id"])}
    assert fields["attr:標準編號"] == "CNS 4355" and fields["description"].startswith("M8")


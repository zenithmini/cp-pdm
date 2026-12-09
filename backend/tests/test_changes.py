from app.config import get_settings
from p3_helpers import checkin, decide, doc, make_group, upload


def test_ecr_ecn_full_cycle(client, admin, make_user):
    """草稿 → 審核 → 發行 00 → ECR → ECN → 01 版 → 審核 → 發行 01、ECN 與 ECR 結案。"""
    eng = make_user("eng")
    lead = make_user("lead")
    # 把 lead 加進預設流程的「審核人員」群組
    group = client.get("/api/groups", headers=admin).json()[0]
    ids = [m["id"] for m in group["members"]]
    lead_id = next(x["id"] for x in client.get("/api/users", headers=admin).json() if x["username"] == "lead")
    client.put(f"/api/groups/{group['id']}", headers=admin, json={"name": group["name"], "member_ids": ids + [lead_id]})

    d = upload(client, eng, "RSH320AB0000")
    rv = client.post("/api/reviews", headers=eng, json={"document_ids": [d["id"]]}).json()
    assert decide(client, lead, rv["id"]).json()["status"] == "approved"
    assert doc(client, eng, d["id"])["doc_number"] == "RSH320AB0000"

    # ECR
    r = client.post(
        "/api/changes/ecr",
        headers=eng,
        json={"title": "主殼開孔位置修正", "reason": "組裝干涉", "priority": "high", "document_ids": [d["id"]]},
    )
    assert r.status_code == 201, r.text
    ecr = r.json()
    assert ecr["number"].startswith("ECR-") and ecr["status"] == "draft"
    # 未核准的 ECR 不能開 ECN
    assert client.post("/api/changes/ecn", headers=eng, json={"ecr_id": ecr["id"]}).status_code == 409

    r = client.post(f"/api/changes/ecr/{ecr['id']}/submit", headers=eng)
    assert r.status_code == 201, r.text
    ecr_review = r.json()
    assert ecr_review["kind"] == "ecr"
    assert client.get(f"/api/changes/ecr/{ecr['id']}", headers=eng).json()["status"] == "in_review"
    assert client.patch(f"/api/changes/ecr/{ecr['id']}", headers=eng, json={"title": "x"}).status_code == 409
    decide(client, lead, ecr_review["id"])
    assert client.get(f"/api/changes/ecr/{ecr['id']}", headers=eng).json()["status"] == "approved"

    # ECN：從 ECR 帶入受影響文件，執行後開新版次 01
    r = client.post("/api/changes/ecn", headers=eng, json={"ecr_id": ecr["id"]})
    assert r.status_code == 201, r.text
    ecn = r.json()
    assert ecn["title"] == "主殼開孔位置修正"
    assert [i["document"]["doc_number"] for i in ecn["items"]] == ["RSH320AB0000"]
    r = client.post(f"/api/changes/ecn/{ecn['id']}/execute", headers=eng)
    assert r.status_code == 200, r.text
    ecn = r.json()
    assert ecn["items"][0]["from_revision"] == "00"
    assert ecn["items"][0]["to_version"]["full_number"] == "RSH320AB0001"
    assert ecn["items"][0]["done"] is False
    assert client.post(f"/api/changes/ecn/{ecn['id']}/execute", headers=eng).status_code == 409

    d1 = doc(client, eng, d["id"])
    assert d1["state"] == "in_work" and d1["doc_number"] == "RSH320AB0001"
    assert d1["latest_version"]["ecn"]["number"] == ecn["number"]
    assert d1["latest_released_version"]["full_number"] == "RSH320AB0000"

    # 修改後送審：審核單自動掛上 ECN；核准後 01 發行、ECN 與 ECR 結案
    checkin(client, eng, d["id"], b"rev 01 fixed")
    rv = client.post("/api/reviews", headers=eng, json={"document_ids": [d["id"]]}).json()
    assert rv["ecn"]["number"] == ecn["number"]
    decide(client, lead, rv["id"])
    d2 = doc(client, eng, d["id"])
    assert d2["state"] == "released" and d2["latest_released_version"]["label"] == "01.2"
    ecn = client.get(f"/api/changes/ecn/{ecn['id']}", headers=eng).json()
    assert ecn["status"] == "closed" and ecn["items"][0]["done"]
    assert client.get(f"/api/changes/ecr/{ecr['id']}", headers=eng).json()["status"] == "closed"


def test_require_ecn_for_revise(client, admin, monkeypatch):
    d = upload(client, admin)
    client.post(f"/api/documents/{d['id']}/release", headers=admin)
    monkeypatch.setattr(get_settings(), "require_ecn_for_revise", True)
    r = client.post(f"/api/documents/{d['id']}/revise", headers=admin)
    assert r.status_code == 409 and "ECN" in r.json()["detail"]
    # 不需要 ECR 也可以直接開 ECN 執行
    ecn = client.post(
        "/api/changes/ecn", headers=admin, json={"title": "直接變更", "document_ids": [d["id"]]}
    ).json()
    r = client.post(f"/api/changes/ecn/{ecn['id']}/execute", headers=admin)
    assert r.status_code == 200, r.text
    assert doc(client, admin, d["id"])["revision"] == "01"


def test_ecn_requires_released_documents(client, admin):
    d = upload(client, admin)
    ecn = client.post("/api/changes/ecn", headers=admin, json={"title": "x", "document_ids": [d["id"]]}).json()
    r = client.post(f"/api/changes/ecn/{ecn['id']}/execute", headers=admin)
    assert r.status_code == 409 and "RSH320AB0000" in r.json()["detail"]

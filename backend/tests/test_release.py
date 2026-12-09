from app.import_nas import main as import_main
from app.services.versioning import next_revision


def upload(client, headers, title="鈑金設計規範", content=b"spec v1", doc_type="standard"):
    r = client.post(
        "/api/documents", headers=headers, data={"title": title, "doc_type": doc_type}, files={"file": ("spec.pdf", content)}
    )
    assert r.status_code == 201, r.text
    return r.json()


def checkin(client, headers, doc_id, content):
    client.post(f"/api/documents/{doc_id}/checkout", headers=headers)
    r = client.post(f"/api/documents/{doc_id}/checkin", headers=headers, data={"comment": "修訂"}, files={"file": ("spec.pdf", content)})
    assert r.status_code == 201, r.text
    return r.json()


def test_next_revision_numeric():
    assert [next_revision(r) for r in ["00", "01", "09", "10", "98"]] == ["01", "02", "10", "11", "99"]


def test_next_revision_alpha_skips_confusing_letters():
    assert [next_revision(r) for r in ["A", "H", "N", "P", "R", "W", "Y", "AA", "AY"]] == [
        "B", "J", "P", "R", "T", "Y", "AA", "AB", "BA"
    ]


def test_release_revise_cycle(client, admin):
    doc = upload(client, admin)
    doc_id = doc["id"]
    checkin(client, admin, doc_id, b"spec v2")
    checkin(client, admin, doc_id, b"spec v3")

    r = client.post(f"/api/documents/{doc_id}/release", headers=admin)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["state"] == "released"
    assert d["latest_released_version"]["label"] == "00.3"
    assert d["latest_released_version"]["released_by"]["username"] == "admin"

    # 發行後唯讀
    assert client.post(f"/api/documents/{doc_id}/checkout", headers=admin).status_code == 409
    assert client.post(f"/api/documents/{doc_id}/release", headers=admin).status_code == 409

    # 開新版次：01.1，內容沿用 00 版
    r = client.post(f"/api/documents/{doc_id}/revise", headers=admin, json={"comment": "依客戶要求修訂"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["state"] == "in_work"
    assert d["latest_version"]["label"] == "01.1"
    assert d["latest_version"]["sha256"] == d["latest_released_version"]["sha256"]
    assert d["latest_released_version"]["label"] == "00.3"  # 工作中時，最新發行版仍是 00

    v2 = checkin(client, admin, doc_id, b"spec rev 01")
    assert v2["label"] == "01.2"
    d = client.post(f"/api/documents/{doc_id}/release", headers=admin).json()
    assert d["latest_released_version"]["label"] == "01.2"

    versions = client.get(f"/api/documents/{doc_id}/versions", headers=admin).json()
    assert [(v["label"], bool(v["released_at"])) for v in versions] == [
        ("01.2", True), ("01.1", False), ("00.3", True), ("00.2", False), ("00.1", False)
    ]
    actions = [h["action"] for h in client.get(f"/api/documents/{doc_id}/history", headers=admin).json()]
    assert actions.count("direct_release") == 2 and "revise" in actions


def test_release_rules(client, admin, make_user):
    eng = make_user("erin")
    doc_id = upload(client, eng)["id"]
    assert client.post(f"/api/documents/{doc_id}/release", headers=eng).status_code == 403  # P2 只限管理員
    assert client.post(f"/api/documents/{doc_id}/revise", headers=eng).status_code == 409  # 還沒發行

    client.post(f"/api/documents/{doc_id}/checkout", headers=eng)
    r = client.post(f"/api/documents/{doc_id}/release", headers=admin)
    assert r.status_code == 409 and "簽出" in r.json()["detail"]
    client.post(f"/api/documents/{doc_id}/undo-checkout", headers=eng)

    assert client.post(f"/api/documents/{doc_id}/obsolete", headers=eng).status_code == 403
    assert client.post(f"/api/documents/{doc_id}/obsolete", headers=admin).json()["state"] == "obsolete"
    assert client.post(f"/api/documents/{doc_id}/revise", headers=admin).status_code == 409
    assert client.post(f"/api/documents/{doc_id}/checkout", headers=admin).status_code == 409


def test_released_only_filter(client, admin):
    a = upload(client, admin, title="規範 A", content=b"a")["id"]
    upload(client, admin, title="規範 B（草稿）", content=b"b")
    form = upload(client, admin, title="出圖申請單", content=b"form", doc_type="form")["id"]
    client.post(f"/api/documents/{a}/release", headers=admin)
    client.post(f"/api/documents/{form}/release", headers=admin)
    client.post(f"/api/documents/{a}/revise", headers=admin)  # 開新版次後仍有 A 版發行版

    def titles(**params):
        return [d["title"] for d in client.get("/api/documents", headers=admin, params=params).json()["items"]]

    assert titles(doc_type="standard", released_only=True) == ["規範 A"]
    assert titles(doc_type="form", released_only=True) == ["出圖申請單"]
    client.post(f"/api/documents/{form}/obsolete", headers=admin)
    assert titles(doc_type="form", released_only=True, include_obsolete=False) == []


def test_import_strips_number_from_title(client, admin, tmp_path):
    src = tmp_path / "nas"
    src.mkdir()
    (src / "RSH320AB0003 主殼.SLDPRT").write_bytes(b"shell")
    (src / "RTB320BLC420LFE0000 原點視窗蓋.SLDPRT").write_bytes(b"cover")
    (src / "無編號零件.SLDPRT").write_bytes(b"plain")
    assert import_main([str(src), "--number-regex", r"^([A-Z0-9]+)\s"]) == 0
    items = client.get("/api/documents", headers=admin).json()["items"]
    got = sorted((d["doc_number"], d["title"]) for d in items)
    assert ("RSH320AB0003", "主殼") in got
    assert ("RTB320BLC420LFE0000", "原點視窗蓋") in got
    assert any(n.startswith("DOC-") and t == "無編號零件" for n, t in got)

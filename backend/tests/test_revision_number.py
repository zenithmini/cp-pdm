"""數字版次與圖號綁定：RSH320AB0003 = 主體 RSH320AB00 + 版次 03。"""

from app.config import get_settings
from app.import_nas import main as import_main


def upload(client, headers, number, doc_type="drawing_2d", content=None, title="主殼"):
    return client.post(
        "/api/documents",
        headers=headers,
        data={"title": title, "doc_type": doc_type, "doc_number": number},
        files={"file": ("a.pdf", content or number.encode())},
    )


def test_full_number_splits_into_base_and_revision(client, admin):
    r = upload(client, admin, "RSH320AB0003")
    assert r.status_code == 201, r.text
    d = r.json()
    assert (d["doc_number"], d["base_number"], d["revision"]) == ("RSH320AB0003", "RSH320AB00", "03")
    assert d["latest_version"]["label"] == "03.1"
    assert d["latest_version"]["full_number"] == "RSH320AB0003"

    # 同類型同主體不能重複（不論版次）；不同類型（3D 與工程圖同號）可以
    assert upload(client, admin, "RSH320AB0005").status_code == 409
    assert upload(client, admin, "RSH320AB0003", doc_type="model_3d").status_code == 201

    # 末兩碼不是數字
    r = upload(client, admin, "RSH320ABXX")
    assert r.status_code == 422 and "版次" in r.json()["detail"]

    # 發行 → 開新版次後完整圖號變成 …04
    doc_id = d["id"]
    assert client.post(f"/api/documents/{doc_id}/release", headers=admin).status_code == 200
    d = client.post(f"/api/documents/{doc_id}/revise", headers=admin).json()
    assert d["doc_number"] == "RSH320AB0004"
    assert d["latest_version"]["label"] == "04.1"
    assert d["latest_released_version"]["full_number"] == "RSH320AB0003"


def test_search_by_full_number_or_base(client, admin):
    doc_id = upload(client, admin, "RTB320BLC420LFE0000", title="原點視窗蓋").json()["id"]
    upload(client, admin, "RSH320AB0003")
    for q in ["RTB320BLC420LFE0000", "RTB320BLC420LFE00", "rtb320blc420lfe0000", "原點視窗蓋"]:
        items = client.get("/api/documents", headers=admin, params={"q": q}).json()["items"]
        assert [i["id"] for i in items] == [doc_id], q


def test_other_types_keep_number_as_is(client, admin):
    d = upload(client, admin, "STD-001", doc_type="standard").json()
    assert (d["doc_number"], d["base_number"], d["revision"]) == ("STD-001", "STD-001", "00")
    assert d["revision_in_number"] is False


def test_pattern_applies_to_full_number(client, admin, monkeypatch):
    monkeypatch.setattr(get_settings(), "doc_number_pattern", r"[A-Z0-9]{10,20}")
    assert upload(client, admin, "RSH320AB0003").status_code == 201
    assert upload(client, admin, "rsh-1").status_code == 422


def test_alpha_scheme_still_available(client, admin, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "revision_scheme", "alpha")
    monkeypatch.setattr(s, "revision_start", "A")
    d = upload(client, admin, "AB-100").json()
    assert (d["doc_number"], d["revision"], d["revision_in_number"]) == ("AB-100", "A", False)
    client.post(f"/api/documents/{d['id']}/release", headers=admin)
    d = client.post(f"/api/documents/{d['id']}/revise", headers=admin).json()
    assert d["latest_version"]["label"] == "B.1"


def test_import_groups_revisions_of_same_drawing(client, admin, tmp_path):
    src = tmp_path / "nas"
    src.mkdir()
    # 故意讓新版次的檔名排在前面（資料夾不同），匯入時仍依版次由舊到新
    (src / "a").mkdir()
    (src / "b").mkdir()
    (src / "a" / "RSH320AB0003 主殼.SLDDRW").write_bytes(b"rev 03")
    (src / "b" / "RSH320AB0002 主殼.SLDDRW").write_bytes(b"rev 02")
    (src / "a" / "RSH320AB0003 主殼.SLDPRT").write_bytes(b"part rev 03")

    assert import_main([str(src), "--number-regex", r"^([A-Z0-9]+)\s", "--released"]) == 0
    items = client.get("/api/documents", headers=admin, params={"limit": 50}).json()["items"]
    assert len(items) == 2  # 工程圖一份（兩個版次）＋ 3D 一份
    drawing = next(i for i in items if i["doc_type"] == "drawing_2d")
    assert drawing["doc_number"] == "RSH320AB0003"
    assert drawing["title"] == "主殼"
    assert drawing["state"] == "released"
    versions = client.get(f"/api/documents/{drawing['id']}/versions", headers=admin).json()
    assert [(v["label"], bool(v["released_at"])) for v in versions] == [("03.1", True), ("02.1", True)]
    history = client.get(f"/api/documents/{drawing['id']}/history", headers=admin).json()
    assert "import_release" in {h["action"] for h in history}

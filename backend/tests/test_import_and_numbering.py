import csv

from app.config import get_settings
from app.import_nas import main as import_main


def make_tree(root):
    (root / "PRJ-01").mkdir()
    (root / "PRJ-01" / "AB-1001-001 底座.SLDPRT").write_bytes(b"sw part")
    (root / "PRJ-01" / "AB-1001-001 底座.SLDDRW").write_bytes(b"sw drawing")
    (root / "PRJ-02").mkdir()
    (root / "PRJ-02" / "馬達規格書.pdf").write_bytes(b"%PDF-spec")
    (root / "PRJ-02" / "~$暫存.docx").write_bytes(b"lock")
    (root / "Thumbs.db").write_bytes(b"x")
    (root / "#recycle").mkdir()
    (root / "#recycle" / "old.dwg").write_bytes(b"deleted")


def docs(client, admin, **params):
    return client.get("/api/documents", headers=admin, params={"limit": 200, **params}).json()


def test_manual_doc_number(client, admin, monkeypatch):
    def upload(number):
        return client.post(
            "/api/documents",
            headers=admin,
            data={"title": "底座", "doc_type": "model_3d", "doc_number": number},
            files={"file": ("a.step", number.encode() or b"x")},
        )

    assert upload("AB-1001-001").json()["doc_number"] == "AB-1001-001"
    assert upload("AB-1001-001").status_code == 409  # 不能重複
    assert upload("").json()["doc_number"].startswith("DOC-")  # 留空自動編號

    monkeypatch.setattr(get_settings(), "doc_number_pattern", r"[A-Z]{2}-\d{4}-\d{3}")
    r = upload("bad-number")
    assert r.status_code == 422
    assert "編碼規則" in r.json()["detail"]


def test_import_nas(client, admin, tmp_path):
    src = tmp_path / "nas"
    src.mkdir()
    make_tree(src)
    report = tmp_path / "report.csv"

    # dry-run 不寫入
    assert import_main([str(src), "--dry-run"]) == 0
    assert docs(client, admin)["total"] == 0

    code = import_main(
        [str(src), "--folder-as-project", "--number-regex", r"^([A-Z]{2}-\d{4}-\d{3})", "--report", str(report)]
    )
    assert code == 0
    items = {d["latest_version"]["filename"]: d for d in docs(client, admin)["items"]}
    assert set(items) == {"AB-1001-001 底座.SLDPRT", "AB-1001-001 底座.SLDDRW", "馬達規格書.pdf"}

    part = items["AB-1001-001 底座.SLDPRT"]
    drawing = items["AB-1001-001 底座.SLDDRW"]
    assert part["doc_type"] == "model_3d" and drawing["doc_type"] == "drawing_2d"
    assert part["project"]["code"] == "PRJ-01"
    assert part["attributes"]["來源路徑"] == "PRJ-01/AB-1001-001 底座.SLDPRT"
    # 零件與工程圖同號：類型不同，是兩份文件，都保留原編號；末兩碼是版次
    assert part["doc_number"] == drawing["doc_number"] == "AB-1001-001"
    assert part["base_number"] == "AB-1001-0" and part["revision"] == "01"
    assert items["馬達規格書.pdf"]["latest_version"]["label"] == "00.1"

    with open(report, encoding="utf-8-sig") as f:
        assert [r["result"] for r in csv.DictReader(f)] == ["imported"] * 3

    # 重複執行不會重複匯入
    assert import_main([str(src), "--folder-as-project"]) == 0
    assert docs(client, admin)["total"] == 3

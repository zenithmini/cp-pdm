"""P111：上傳後立刻送審，和背景的標題欄檢查、標註檢查、內容索引同時處理同一版時，不能出錯或重複新增。"""

import threading

import pytest
from reportlab.pdfgen.canvas import Canvas
from sqlalchemy import delete, func, select, update

from app.db import SessionLocal, engine
from app.models import AnnotationCheck, DocumentVersion, TitleblockCheck, VersionPage
from app.services import content, drawing_std, titleblock


def pdf(tmp_path, text="RSH320AB0000 HOUSING SCALE 1:1 MATERIAL SCM415"):
    p = tmp_path / "d.pdf"
    c = Canvas(str(p))
    c.drawString(72, 700, text)
    c.save()
    return p.read_bytes()


def upload(client, admin, data):
    r = client.post("/api/documents", headers=admin, data={"title": "主殼", "doc_type": "drawing_2d"},
                    files={"file": ("d.pdf", data, "application/pdf")})
    assert r.status_code == 201, r.text
    with SessionLocal() as db:  # 回到剛上傳、背景還沒處理的樣子；直接改資料表，不觸發重新索引
        vid = db.scalar(select(DocumentVersion.id).where(DocumentVersion.document_id == r.json()["id"]))
        for m in (TitleblockCheck, AnnotationCheck, VersionPage):
            db.execute(delete(m).where(m.version_id == vid))
        db.execute(update(DocumentVersion).where(DocumentVersion.id == vid).values(content_status=""))
        db.commit()
        return vid


@pytest.mark.skipif(engine.dialect.name != "postgresql", reason="SQLite 同時只有一個寫入，要用 PostgreSQL 測")
@pytest.mark.parametrize("func_name", ["titleblock", "drawing_std", "both"])
def test_parallel_checks(client, admin, tmp_path, func_name):
    data = pdf(tmp_path)
    funcs = {"titleblock": [titleblock.check_version] * 4, "drawing_std": [drawing_std.check_version] * 4,
             "both": [titleblock.check_version, drawing_std.check_version, content.ensure_pages, titleblock.check_version]}[func_name]
    for _ in range(5):
        vid = upload(client, admin, data)
        gate, errors = threading.Barrier(len(funcs)), []

        def work(fn):
            try:
                with SessionLocal() as db:
                    v = db.get(DocumentVersion, vid)
                    v.titleblock, v.annotation_check, v.pages, v.content_status  # 都先讀到「還沒處理」
                    gate.wait(20)
                    fn(db, v)
                    db.commit()
            except Exception as e:  # noqa: BLE001
                errors.append(repr(e))

        ts = [threading.Thread(target=work, args=(f,)) for f in funcs]
        [t.start() for t in ts]
        [t.join(60) for t in ts]
        assert not errors
        with SessionLocal() as db:
            assert db.scalar(select(func.count()).select_from(VersionPage).where(VersionPage.version_id == vid)) == 1
            n = [db.scalar(select(func.count()).select_from(m).where(m.version_id == vid)) for m in (TitleblockCheck, AnnotationCheck)]
            assert n == {"titleblock": [1, 0], "drawing_std": [0, 1], "both": [1, 1]}[func_name]


def test_waiting_side_uses_the_result(client, admin, tmp_path, monkeypatch):
    """等到鎖之後要重新讀：另一個工作已經做完，就不再新增一筆。"""
    vid = upload(client, admin, pdf(tmp_path))
    real, done = content.lock_version, []

    def other_first(db, v):
        if not done:
            done.append(1)
            db.commit()  # SQLite：放掉讀取，讓另一個連線先寫入
            with SessionLocal() as other:
                titleblock.check_version(other, other.get(DocumentVersion, vid))
                other.commit()
        real(db, v)

    monkeypatch.setattr(content, "lock_version", other_first)
    with SessionLocal() as db:
        v = db.get(DocumentVersion, vid)
        assert v.titleblock is None and not v.pages
        titleblock.check_version(db, v)
        db.commit()
        assert db.scalar(select(func.count()).select_from(TitleblockCheck).where(TitleblockCheck.version_id == vid)) == 1
        assert db.scalar(select(func.count()).select_from(VersionPage).where(VersionPage.version_id == vid)) == 1

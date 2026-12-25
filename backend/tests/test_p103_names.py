"""P103：檔名含版次的組合件打包（兩版都放）與康普編碼規則。"""

import importlib.util
import re
from datetime import timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy import select

from app.db import SessionLocal
from app.models import DocType, Document, DocumentVersion
from app.services import bom, cad, importer, numbering, versioning
from tests.test_pack_names import pack, set_bom
from tests.test_transmittals import release, upload

NAMES = [
    ("RSH320AB0003 主殼.sldprt", "RSH320AB00", "03", "主殼"),
    ("RTD320BB2405 轉塔.sldprt", "RTD320BB24", "05", "轉塔"),
    ("RTD170BAL003 煞車滑塊.sldprt", "RTD170BAL0", "03", "煞車滑塊"),
    ("RTD250BAJ002 環抱脹圈.sldprt", "RTD250BAJ0", "02", "環抱脹圈"),
    ("RTB320BSC320BB2400 轉塔.sldprt", "RTB320BSC320BB24", "00", "轉塔"),
    ("RTB320BLA230CB2400 凸輪.sldprt", "RTB320BLA230CB24", "00", "凸輪"),
    ("RTB250C250AB0000 主殼.sldprt", "RTB250C250AB00", "00", "主殼"),
    ("RTA100C100AB0A00 主殼.sldprt", "RTA100C100AB0A", "00", "主殼"),
]


@pytest.fixture
def db(client):
    with SessionLocal() as s:
        yield s


def sw(client, admin, number, title, filename, data=b"x", doc_type="model_3d"):
    return upload(client, admin, number, title, doc_type, filename=filename, data=data)


def new_file(client, admin, doc, filename, data):
    r = client.post(f"/api/documents/{doc['id']}/checkout", headers=admin)
    assert r.status_code == 200, r.text
    r = client.post(
        f"/api/documents/{doc['id']}/checkin", headers=admin, data={"comment": "另存新檔名"},
        files={"file": (filename, data)},
    )
    assert r.status_code == 201, r.text


def revise(client, admin, doc, filename, data):
    """發行 → 開新版次 → 簽入另存的新檔名。"""
    release(client, admin, doc)
    r = client.post(f"/api/documents/{doc['id']}/revise", headers=admin, json={"comment": "改版"})
    assert r.status_code in (200, 201), r.text
    new_file(client, admin, doc, filename, data)


def set_files(db, asm_id, names):
    """模擬 CAD Worker 回報組合件參照的檔名。"""
    v = db.get(Document, asm_id).latest_version
    for ln in v.bom_lines:
        ln.file_name = names.get(ln.child_document.doc_number, "")
    db.commit()


def shift(db, doc_id, hours, revision=None):
    for v in db.scalars(select(DocumentVersion).where(DocumentVersion.document_id == doc_id)):
        if revision is None or v.revision == revision:
            v.created_at = v.created_at + timedelta(hours=hours)
    db.commit()


@pytest.fixture
def shell(client, admin):
    """組合件用 00 版主殼；主殼 00 發行後另存成 01 版並發行。"""
    part = sw(client, admin, "RSH320AB0000", "主殼", "RSH320AB0000 主殼.sldprt", b"v00")
    draw = sw(client, admin, "RSH320AB0000", "主殼圖", "RSH320AB0000 主殼.slddrw", b"d00", "drawing_2d")
    asm = sw(client, admin, "RSH320AA0000", "轉台", "RSH320AA0000 轉台.sldasm", b"asm")
    set_bom(client, admin, asm, part)
    revise(client, admin, part, "RSH320AB0001 主殼.sldprt", b"v01")
    revise(client, admin, draw, "RSH320AB0001 主殼.slddrw", b"d01")
    release(client, admin, part)
    release(client, admin, draw)
    return {"part": part, "draw": draw, "asm": asm}


BOTH = {
    "RSH320AA0000 轉台.sldasm", "RSH320AB0000 主殼.sldprt", "RSH320AB0000 主殼.slddrw",
    "較新版本/RSH320AB0001 主殼.sldprt", "較新版本/RSH320AB0001 主殼.slddrw",
}


@pytest.mark.parametrize("filename,base,rev,title", NAMES)
def test_real_names(filename, base, rev, title):
    number, name = bom.split_number_name(filename)
    assert versioning.split_number(number, DocType.model_3d) == (base, rev) and name == title
    m = importer.extract(Path(filename).stem, re.compile(importer.DEFAULT_REGEX))
    assert m == (base + rev, title)


def test_pack_both_revisions(client, admin, db, shell):
    set_files(db, shell["asm"]["id"], {"RSH320AB00": "rsh320ab0000 主殼.SLDPRT"})  # Windows 不分大小寫
    files, rows = pack(client, admin, shell["asm"], originals="true")
    assert set(files) == BOTH
    assert files["RSH320AB0000 主殼.sldprt"] == b"v00" and files["較新版本/RSH320AB0001 主殼.sldprt"] == b"v01"
    notes = {r[5]: r[6] or "" for r in rows}
    assert notes["RSH320AB0000 主殼.sldprt"] == "組合件使用"
    assert "組合件使用的是 00 版" in notes["較新版本/RSH320AB0001 主殼.sldprt"]


def test_bom_reminder(client, admin, db, shell):
    set_files(db, shell["asm"]["id"], {"RSH320AB00": "RSH320AB0000 主殼.sldprt"})
    tree = client.get(f"/api/documents/{shell['asm']['id']}/bom", headers=admin).json()
    assert tree["outdated"] == 1
    assert tree["lines"][0]["uses"] == {
        "used": "00", "newer": "01", "used_file": "RSH320AB0000 主殼.sldprt",
        "newer_file": "RSH320AB0001 主殼.sldprt", "inferred": False,
    }
    set_files(db, shell["asm"]["id"], {"RSH320AB00": "RSH320AB0001 主殼.sldprt"})
    tree = client.get(f"/api/documents/{shell['asm']['id']}/bom", headers=admin).json()
    assert tree["outdated"] == 0 and tree["lines"][0]["uses"] is None
    files, _ = pack(client, admin, shell["asm"], originals="true")
    assert set(files) == {"RSH320AA0000 轉台.sldasm", "RSH320AB0001 主殼.sldprt", "RSH320AB0001 主殼.slddrw"}


def test_infer_by_upload_time(client, admin, db, shell):
    """沒有 CAD Worker：用組合件上傳當時的零件版本。"""
    files, rows = pack(client, admin, shell["asm"], originals="true")
    assert set(files) == BOTH
    assert any("依上傳時間推定" in (r[6] or "") for r in rows)
    tree = client.get(f"/api/documents/{shell['asm']['id']}/bom", headers=admin).json()
    assert tree["lines"][0]["uses"]["inferred"] is True


def test_unknown_and_missing(client, admin, db, shell):
    shift(db, shell["part"]["id"], 5)  # 零件全部比組合件晚上傳
    files, rows = pack(client, admin, shell["asm"], originals="true")
    assert "RSH320AB0001 主殼.sldprt" in files
    assert any("無法確認組合件使用的版本" in (r[6] or "") for r in rows)
    set_files(db, shell["asm"]["id"], {"RSH320AB00": "RSH320AB0007 主殼.sldprt"})
    _, rows = pack(client, admin, shell["asm"], originals="true")
    assert any("PDM 沒有組合件使用的檔案「RSH320AB0007 主殼.sldprt」" in (r[6] or "") for r in rows)


def test_subassembly(client, admin, db, shell):
    top = sw(client, admin, "RSH320AD0000", "總組", "RSH320AD0000 總組.sldasm", b"top")
    set_bom(client, admin, top, shell["asm"])
    set_files(db, shell["asm"]["id"], {"RSH320AB00": "RSH320AB0000 主殼.sldprt"})
    files, _ = pack(client, admin, top, originals="true")
    assert set(files) == BOTH | {"RSH320AD0000 總組.sldasm"}


def test_newer_subassembly_brings_its_parts(client, admin, db, shell):
    top = sw(client, admin, "RSH320AD0000", "總組", "RSH320AD0000 總組.sldasm", b"top")
    set_bom(client, admin, top, shell["asm"])
    set_files(db, shell["asm"]["id"], {"RSH320AB00": "RSH320AB0000 主殼.sldprt"})
    revise(client, admin, shell["asm"], "RSH320AA0001 轉台.sldasm", b"asm01")
    extra = sw(client, admin, "RSH320AE0000", "蓋板", "RSH320AE0000 蓋板.sldprt", b"cover")
    set_bom(client, admin, shell["asm"], shell["part"], extra)
    set_files(db, shell["asm"]["id"], {"RSH320AB00": "RSH320AB0001 主殼.sldprt"})
    release(client, admin, shell["asm"])
    set_files(db, top["id"], {"RSH320AA00": "RSH320AA0000 轉台.sldasm"})
    files, _ = pack(client, admin, top, originals="true")
    assert set(files) == BOTH | {"RSH320AD0000 總組.sldasm", "較新版本/RSH320AA0001 轉台.sldasm", "較新版本/RSH320AE0000 蓋板.sldprt"}


def test_revision_opened_without_new_file(client, admin, db, shell):
    """開新版次但還沒換檔案時，新版次沿用舊檔案：不能把 00 版的檔案說成 02 版。"""
    r = client.post(f"/api/documents/{shell['part']['id']}/revise", headers=admin, json={"comment": "再改"})
    assert r.status_code in (200, 201), r.text
    ln = db.get(Document, shell["asm"]["id"]).latest_version.bom_lines[0]
    for name, rev in (("RSH320AB0000 主殼.sldprt", "00"), ("RSH320AB0001 主殼.sldprt", "01")):
        ln.file_name = name
        assert bom.referenced_version(ln, ln.version).version.revision == rev


def test_drawing_falls_back(client, admin, db):
    part = sw(client, admin, "RSH320AB0000", "主殼", "主殼.sldprt", b"p")
    draw = sw(client, admin, "RSH320AB0000", "主殼圖", "主殼.slddrw", b"d", "drawing_2d")
    asm = sw(client, admin, "RSH320AA0000", "轉台", "轉台.sldasm", b"asm")
    set_bom(client, admin, asm, part)
    revise(client, admin, part, "主殼.sldprt", b"p1")
    release(client, admin, part)
    files, rows = pack(client, admin, asm, originals="true")
    assert files == {"轉台.sldasm": b"asm", "主殼.sldprt": b"p1", "主殼.slddrw": b"d"}  # 檔名沒變，直接放新版
    assert any("沒有 01 版的圖面，放 00 版" in (r[6] or "") for r in rows)
    assert draw


def test_viewer_unchanged(client, admin, db, shell, make_user):
    view = make_user("view", role="viewer")
    set_files(db, shell["asm"]["id"], {"RSH320AB00": "RSH320AB0000 主殼.sldprt"})
    files, rows = pack(client, view, shell["asm"])
    assert files == {} and any("無權限下載原檔" in r[4] for r in rows)
    assert client.get(f"/api/documents/{shell['asm']['id']}/pack", headers=view, params={"originals": "true"}).status_code == 403
    files, _ = pack(client, admin, shell["asm"])
    assert set(files) == {"RSH320AA0000 轉台.sldasm", "RSH320AB0001 主殼.sldprt", "RSH320AB0001 主殼.slddrw"}


def test_file_name_survives_edit_and_revise(client, admin, db, shell):
    asm = shell["asm"]
    doc = db.get(Document, asm["id"])
    set_files(db, asm["id"], {"RSH320AB00": "RSH320AB0000 主殼.sldprt"})
    set_bom(client, admin, asm, shell["part"])  # 畫面編輯 BOM 不會送檔名
    db.expire_all()
    assert doc.latest_version.bom_lines[0].file_name == "RSH320AB0000 主殼.sldprt"
    release(client, admin, asm)
    client.post(f"/api/documents/{asm['id']}/revise", headers=admin, json={"comment": "改版"})
    db.expire_all()
    assert doc.latest_version.revision == "01"
    assert doc.latest_version.bom_lines[0].file_name == "RSH320AB0000 主殼.sldprt"  # 同一個檔案
    new_file(client, admin, asm, "RSH320AA0001 轉台.sldasm", b"asm2")
    db.expire_all()
    assert doc.latest_version.bom_lines[0].file_name == ""  # 換了檔案，等 CAD Worker 重新讀取


def test_worker_rows_and_references(client, admin, db, shell):
    from app.models import User

    doc = db.get(Document, shell["asm"]["id"])
    user = db.scalar(select(User))
    row = {"number": "RSH320AB0000 主殼", "file": r"D:\NAS\轉台\RSH320AB0000 主殼.SLDPRT", "quantity": 1}
    bom.replace_lines(db, doc, doc.latest_version, [row], user, "cad")
    assert doc.latest_version.bom_lines[0].file_name == "RSH320AB0000 主殼.SLDPRT"
    bom.replace_lines(db, doc, doc.latest_version, [{"number": "RSH320AB0000", "quantity": 1}], user, "cad")  # 舊版 Worker
    assert doc.latest_version.bom_lines[0].file_name == ""
    bom.fill_file_names(db, doc.latest_version, [row])  # BOM 已凍結時只補檔名
    assert doc.latest_version.bom_lines[0].file_name == "RSH320AB0000 主殼.SLDPRT"
    job = cad.enqueue(db, doc.latest_version)
    if job is None:
        from app.models import CadJob

        job = db.scalar(select(CadJob).where(CadJob.version_id == doc.latest_version.id))
    names = [r["filename"] for r in cad.references(db, job)]
    assert names == ["RSH320AB0001 主殼.sldprt", "RSH320AB0000 主殼.sldprt"]  # 兩個檔名都給，開檔才不會缺零件


def test_drawing_references_old_name(client, admin, db, shell):
    from app.models import CadJob

    v = db.get(Document, shell["draw"]["id"]).versions[0]
    job = db.scalar(select(CadJob).where(CadJob.version_id == v.id)) or cad.enqueue(db, v)
    assert [r["filename"] for r in cad.references(db, job)] == ["RSH320AB0001 主殼.sldprt", "RSH320AB0000 主殼.sldprt"]


def rules(client, admin):
    return {r["name"]: r for r in client.get("/api/number-rules", headers=admin).json()}


def test_campower_rules(client, admin, make_user):
    eng = make_user("eng1")
    assert client.post("/api/number-rules/campower", headers=eng).status_code == 403
    r = client.post("/api/number-rules/campower", headers=admin).json()
    assert len(r["created"]) == 6 and r["skipped"] == []
    r = client.post("/api/number-rules/campower", headers=admin).json()
    assert r["created"] == [] and len(r["skipped"]) == 6
    rs = rules(client, admin)
    assert [rs[n]["example"] for n in ("單軸－一般零件", "單軸－三碼部位", "雙軸－一般零件")] == ["RSH320AB00", "RSH320BAL0", "RTB320BSC320AB00"]
    cases = [
        ("單軸－一般零件", ["RSH320", "AB", None], "RSH320AB00"),
        ("單軸－依滾子數", ["RTD320", "BB", "24"], "RTD320BB24"),
        ("單軸－三碼部位", ["RTD170", "BAL", None], "RTD170BAL0"),
        ("單軸－三碼部位", ["RTD250", "BAJ", None], "RTD250BAJ0"),
        ("雙軸－依滾子數", ["RTB320BS", "C320", "BB", "24"], "RTB320BSC320BB24"),
        ("雙軸－依滾子數", ["RTB320BL", "A230", "CB", "24"], "RTB320BLA230CB24"),
        ("雙軸－一般零件", ["RTB250", "C250", "AB", None], "RTB250C250AB00"),
    ]
    for name, values, number in cases:
        r = client.post("/api/numbers/reserve", headers=eng, json={"rule_id": rs[name]["id"], "values": values, "title": "x"})
        assert r.status_code == 201 and r.json()[0]["number"] == number, r.text


def test_rule_without_seq(client, admin, make_user):
    eng, other = make_user("eng1"), make_user("eng2")
    client.post("/api/number-rules/campower", headers=admin)
    rid = rules(client, admin)["單軸－依滾子數"]["id"]
    body = {"rule_id": rid, "values": ["RTD320", "BB", "24"], "title": "轉塔"}
    url = f"/api/number-rules/{rid}/preview"
    assert client.post(url, headers=eng, json=body).json()["numbers"] == ["RTD320BB24"]
    assert client.post("/api/numbers/reserve", headers=eng, json={**body, "values": ["RTD320", "BB", "2A"]}).status_code == 422
    assert client.post("/api/numbers/reserve", headers=eng, json={**body, "count": 2}).status_code == 422
    assert client.post("/api/numbers/reserve", headers=eng, json=body).status_code == 201
    r = client.post("/api/numbers/reserve", headers=other, json=body)
    assert r.status_code == 409 and "預約" in r.json()["detail"]
    sw(client, eng, "RTD320BB2400", "轉塔", "RTD320BB2400 轉塔.sldprt")
    p = client.post(url, headers=other, json=body).json()
    assert p["exhausted"] and "開新版次" in p["message"] and p["numbers"] == []
    # 直接上傳沒申請的號碼也會對到規則；特殊代號 0A 照樣登記
    sw(client, eng, "RTD320CB3600", "凸輪", "RTD320CB3600 凸輪.sldprt")
    sw(client, eng, "RTA100C100AB0A00", "主殼", "RTA100C100AB0A00 主殼.sldprt")
    items = {i["number"]: i for i in client.get("/api/numbers", headers=eng).json()["items"]}
    assert items["RTD320CB36"]["status"] == "used" and items["RTA100C100AB0A"]["status"] == "used"
    r = rules(client, admin)["單軸－依滾子數"]
    assert r["issued"] == 2 and r["counters"] == [] and r["has_seq"] is False
    assert client.get("/api/numbers/export.xlsx", headers=eng).status_code == 200


def test_released_number_can_be_reused(client, admin, make_user):
    eng = make_user("eng1")
    client.post("/api/number-rules/campower", headers=admin)
    body = {"rule_id": rules(client, admin)["單軸－依滾子數"]["id"], "values": ["RTD320", "BB", "24"]}
    n = client.post("/api/numbers/reserve", headers=eng, json=body).json()[0]
    assert client.post(f"/api/numbers/{n['id']}/release", headers=admin, json={}).status_code == 200
    assert client.post("/api/numbers/reserve", headers=eng, json=body).status_code == 201


def test_text_only_rule_rejected(client, admin):
    r = client.post("/api/number-rules", headers=admin, json={"name": "固定", "segments": [{"type": "text", "value": "ABC"}]})
    assert r.status_code == 422


@pytest.mark.parametrize("filename,number,part", [
    ("RSH320AB0003 主殼.sldprt", "RSH320AB0004", "檔名是 03 版，這份文件是 04 版"),
    ("RSH320AC0003 蓋板.sldprt", "RSH320AB0003", "檔名的圖號是 RSH320AC0003"),
    ("RSH320AB0003 主殼.sldprt", "RSH320AB0003", ""),
    ("rsh320ab0003.sldprt", "RSH320AB0003", ""),
    ("滾齒凸輪.sldprt", "RSH320AB0003", ""),
    ("part01.sldprt", "RSH320AB0003", ""),
])
def test_filename_warning(filename, number, part):
    msg = numbering.filename_warning(filename, number, DocType.model_3d)
    assert (part in msg) if part else msg == ""


def test_filename_check_api(client, admin):
    r = client.get("/api/numbers/filename-check", headers=admin,
                   params={"filename": "RSH320AB0003 主殼.sldprt", "number": "RSH320AB0004", "doc_type": "model_3d"})
    assert "03 版" in r.json()["message"]


def test_migration_0083():
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    path = next((Path(__file__).parents[1] / "alembic/versions").glob("0083_*.py"))
    spec = importlib.util.spec_from_file_location("m0083", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE bom_lines (id INTEGER PRIMARY KEY, raw_name VARCHAR(255))"))
        conn.execute(sa.text("INSERT INTO bom_lines VALUES (1, '主殼')"))
        with Operations.context(MigrationContext.configure(conn)):
            mod.upgrade()
            assert conn.execute(sa.text("SELECT raw_name, file_name FROM bom_lines")).one() == ("主殼", "")
            mod.downgrade()
        assert [c["name"] for c in sa.inspect(conn).get_columns("bom_lines")] == ["id", "raw_name"]

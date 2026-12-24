"""打包時保留 CAD 原始檔名：SolidWorks 組合件依檔名找零件，改名就找不到。"""

import io
import zipfile

import pytest
from openpyxl import load_workbook

from app.services.bom import PackNames
from tests.pdf_helpers import make_pdf
from tests.test_transmittals import add, create, recipient, release, upload


@pytest.fixture
def turntable(client, admin):
    """組合件、兩個零件、零件的 2D 圖；檔名和圖號無關。"""
    asm = upload(client, admin, "RSH320AA0000", "五軸轉台", "model_3d", filename="五軸轉台.sldasm", data=b"asm")
    cam = upload(client, admin, "RSH320AB0000", "滾齒凸輪", "model_3d", filename="滾齒凸輪.SLDPRT", data=b"cam")
    turret = upload(client, admin, "RSH320AC0000", "轉塔", "model_3d", filename="RSH320AC0000.sldprt", data=b"turret")
    pdf = upload(client, admin, "RSH320AB0000", "滾齒凸輪圖", filename="凸輪圖.pdf", data=make_pdf(["cam"]))
    set_bom(client, admin, asm, cam, turret)
    return {"asm": asm, "cam": cam, "turret": turret, "pdf": pdf}


def set_bom(client, admin, asm, *children):
    lines = [{"find_no": str(n), "child_document_id": c["id"], "quantity": 1} for n, c in enumerate(children, 1)]
    r = client.put(f"/api/documents/{asm['id']}/bom", headers=admin, json={"lines": lines})
    assert r.status_code == 200, r.text


def pack(client, headers, asm, **params):
    r = client.get(f"/api/documents/{asm['id']}/pack", headers=headers, params=params)
    assert r.status_code == 200, r.text
    z = zipfile.ZipFile(io.BytesIO(r.content))
    rows = list(load_workbook(io.BytesIO(z.read("BOM.xlsx")))["檔案清單"].iter_rows(min_row=2, values_only=True))
    return {n: z.read(n) for n in z.namelist() if n != "BOM.xlsx"}, rows


def test_originals_keep_every_name(client, admin, turntable):
    files, rows = pack(client, admin, turntable["asm"], originals="true")
    assert set(files) == {"五軸轉台.sldasm", "滾齒凸輪.SLDPRT", "RSH320AC0000.sldprt", "凸輪圖.pdf"}
    assert files["滾齒凸輪.SLDPRT"] == b"cam"
    # 圖號仍可由清單查到
    assert any(r[0] == "RSH320AB0000" and "滾齒凸輪.SLDPRT" in r for r in rows)


def test_watermarked_pack_keeps_cad_names_only(client, admin, turntable):
    files, _ = pack(client, admin, turntable["asm"])
    assert set(files) == {"五軸轉台.sldasm", "滾齒凸輪.SLDPRT", "RSH320AC0000.sldprt", "RSH320AB0000_凸輪圖.pdf"}


def test_same_name_goes_to_subfolder(client, admin, turntable):
    dup = upload(client, admin, "RSH320AD0000", "另一個凸輪", "model_3d", filename="滾齒凸輪.sldprt", data=b"other")
    set_bom(client, admin, turntable["asm"], turntable["cam"], turntable["turret"], dup)
    files, rows = pack(client, admin, turntable["asm"], originals="true")
    assert files["滾齒凸輪.SLDPRT"] == b"cam"  # Windows 不分大小寫，也算同名
    assert files["RSH320AD0000/滾齒凸輪.sldprt"] == b"other"
    status = {r[0]: " ".join(str(c) for c in r) for r in rows if r[0] == "RSH320AD0000"}
    assert "同名檔案，請確認組合件使用哪一個" in status["RSH320AD0000"]


def test_viewer_gets_no_cad(client, turntable, make_user):
    view = make_user("view", role="viewer")
    files, _ = pack(client, view, turntable["asm"])
    assert set(files) == {"RSH320AB0000_凸輪圖.pdf"}
    assert client.get(f"/api/documents/{turntable['asm']['id']}/pack", headers=view, params={"originals": "true"}).status_code == 403


def test_transmittal_package_and_portal(client, admin, turntable, make_user):
    eng = make_user("eng1")
    dup = upload(client, admin, "RSH320AD0000", "另一個凸輪", "model_3d", filename="滾齒凸輪.sldprt", data=b"other")
    docs = [turntable["asm"], turntable["cam"], turntable["pdf"], dup]
    t = create(client, eng, recipient_id=recipient(client, eng)["id"], purpose="for_construction", subject="製造圖", file_format="both")
    for d in docs:
        release(client, admin, d)
        assert add(client, eng, t, d).status_code in (200, 201)
    t = client.post(f"/api/transmittals/{t['id']}/issue", headers=eng).json()
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/api/transmittals/{t['id']}/package.zip", headers=eng).content))
    assert set(z.namelist()) == {
        f"{t['number']}_發圖單.pdf", "清單.xlsx", "五軸轉台.sldasm", "滾齒凸輪.SLDPRT", "RSH320AB0000_凸輪圖.pdf", "RSH320AD0000/滾齒凸輪.sldprt",
    }
    text = " ".join(str(c) for ws in load_workbook(io.BytesIO(z.read("清單.xlsx"))) for r in ws.iter_rows(values_only=True) for c in r if c)
    assert "同名檔案，請確認組合件使用哪一個" in text
    # 廠商入口單檔下載的檔名相同
    v = client.get(f"/api/portal/{t['portal']['url'].rsplit('/', 1)[1]}").json()
    assert [f["name"] for i in v["items"] for f in i["files"]] == ["五軸轉台.sldasm", "滾齒凸輪.SLDPRT", "RSH320AB0000_凸輪圖.pdf", "滾齒凸輪.sldprt"]


def test_reserved_and_repeated_names():
    n = PackNames()
    assert n.add("BOM.xlsx", None) == ("BOM.xlsx", False)
    assert n.add("bom.xlsx", "A01") == ("A01/bom.xlsx", True)  # 不會蓋掉系統的清單
    assert n.add("BOM.xlsx", "A01") == ("A01(2)/BOM.xlsx", True)
    n.discard("A01/bom.xlsx")
    assert n.add("bom.xlsx", "A01") == ("A01/bom.xlsx", True)

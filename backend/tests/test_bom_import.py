"""BOM 匯入（Excel、STEP、CAD Worker）、匯出 Excel 與打包下載。"""

import io
import json
import zipfile

from openpyxl import Workbook, load_workbook

from app.services.bom import parse_step
from tests.bom_helpers import get_bom, part, purchased, put_bom, release

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def xlsx(rows) -> bytes:
    wb = Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def setup_parts(client, admin):
    shell = part(client, admin, "RSH320AB0003", "主殼")
    cover = part(client, admin, "RSH320AB0100", "蓋板")
    bearing = purchased(client, admin)
    asm = part(client, admin, "RSH320AA0000", "主機組立")
    return shell, cover, bearing, asm


def import_excel(client, headers, doc_id, data, commit=False):
    return client.post(
        f"/api/documents/{doc_id}/bom/import-excel",
        headers=headers,
        files={"file": ("bom.xlsx", data, XLSX)},
        data={"commit": "true" if commit else "false"},
    )


def test_import_solidworks_excel_preview_then_commit(client, admin):
    shell, cover, bearing, asm = setup_parts(client, admin)
    data = xlsx(
        [
            ["主機組立 BOM"],  # 表頭前的標題列
            [],
            ["ITEM NO.", "PART NUMBER", "DESCRIPTION", "QTY."],
            [1, "RSH320AB0003", "主殼", 1],
            [2, "RSH320AB0100", "蓋板", 2],
            ["2.1", "RSH320AB0200", "蓋板子件", 1],  # 子階：蓋板變成子組立
            [3, "BRG-6204ZZ", "軸承", 4],
            [4, "ZZZ-0001", "未建檔零件", "兩"],
        ]
    )
    r = import_excel(client, admin, asm["id"], data)
    assert r.status_code == 200, r.text
    p = r.json()
    assert not p["committed"] and len(p["rows"]) == 4 and p["unresolved"] == 1
    assert p["rows"][0]["document"]["id"] == shell["id"]
    assert p["rows"][1]["document"]["id"] == cover["id"] and p["rows"][1]["quantity"] == 2
    assert p["rows"][2]["part"]["id"] == bearing["id"]
    assert any("不是數字" in n for n in p["notes"])
    assert p["rows"][1]["is_assembly"] and not p["rows"][0]["is_assembly"]
    [sub] = p["subassemblies"]
    assert sub["number"] == "RSH320AB0100" and sub["status"] == "new" and sub["default_selected"]
    assert sub["unresolved"] == 1 and sub["rows"][0]["find_no"] == "1"
    assert get_bom(client, admin, asm["id"])["lines"] == []  # 預覽不寫入

    r = import_excel(client, admin, asm["id"], data, commit=True)
    assert r.json()["committed"]
    tree = get_bom(client, admin, asm["id"])
    assert [ln["find_no"] for ln in tree["lines"]] == ["1", "2", "3", "4"]
    assert tree["bom_source"] == "excel" and tree["unresolved"] == 1


def test_import_chinese_headers(client, admin):
    shell, cover, bearing, asm = setup_parts(client, admin)
    data = xlsx(
        [
            ["項次", "圖號／料號", "名稱", "數量", "單位", "備註"],
            ["1", "RSH320AB0003", "主殼", 1, "PCS", ""],
            ["2", "BRG-6204ZZ", "軸承", 2, "EA", "NSK"],
        ]
    )
    p = import_excel(client, admin, asm["id"], data).json()
    assert p["rows"][1]["unit"] == "EA" and p["rows"][1]["note"] == "NSK"
    assert p["unresolved"] == 0

    bad = xlsx([["甲", "乙"], [1, 2]])
    r = import_excel(client, admin, asm["id"], bad)
    assert r.status_code == 422 and "表頭" in r.json()["detail"]
    r = import_excel(client, admin, asm["id"], b"not excel")
    assert r.status_code == 422


# 最小的 AP214 組立：主機組立含主殼 x1、軸承 x2（同一子件出現兩次）、子組立 x1（子組立含蓋板）
STEP = """ISO-10303-21;
HEADER;
FILE_DESCRIPTION((''),'2;1');
FILE_NAME('asm.step','2026-01-01T00:00:00',(''),(''),'','','');
FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));
ENDSEC;
DATA;
#1=PRODUCT('RSH320AA0000','RSH320AA0000 \\X2\\4E3B6A5F7D447ACB\\X0\\','',(#100));
#2=PRODUCT('RSH320AB0003','RSH320AB0003_\\X2\\4E3B6BBC\\X0\\.SLDPRT','',(#100));
#3=PRODUCT('BRG-6204ZZ','BRG-6204ZZ','',(#100));
#4=PRODUCT('SUB','RSH320AA0100 sub; assy','',(#100));
#5=PRODUCT('RSH320AB0100','RSH320AB0100','',(#100));
#11=PRODUCT_DEFINITION_FORMATION_WITH_SPECIFIED_SOURCE('','',#1,.NOT_KNOWN.);
#12=PRODUCT_DEFINITION_FORMATION('','',#2);
#13=PRODUCT_DEFINITION_FORMATION('','',#3);
#14=PRODUCT_DEFINITION_FORMATION('','',#4);
#15=PRODUCT_DEFINITION_FORMATION('','',#5);
#21=PRODUCT_DEFINITION('design','',#11,#200);
#22=PRODUCT_DEFINITION('design','',#12,#200);
#23=PRODUCT_DEFINITION('design','',#13,#200);
#24=PRODUCT_DEFINITION('design','',#14,#200);
#25=PRODUCT_DEFINITION('design','',#15,#200);
/* comment; with semicolon */
#31=NEXT_ASSEMBLY_USAGE_OCCURRENCE('1','','',#21,#22,$);
#32=NEXT_ASSEMBLY_USAGE_OCCURRENCE('2','','',#21,#23,$);
#33=NEXT_ASSEMBLY_USAGE_OCCURRENCE('3','','',#21,#23,$);
#34=NEXT_ASSEMBLY_USAGE_OCCURRENCE('4','','',#21,#24,$);
#35=NEXT_ASSEMBLY_USAGE_OCCURRENCE('5','','',#24,#25,$);
#40=(GEOMETRIC_REPRESENTATION_CONTEXT(3) REPRESENTATION_CONTEXT('',''));
ENDSEC;
END-ISO-10303-21;
"""


def test_parse_step():
    r = parse_step(STEP.encode())
    assert r.top == "RSH320AA0000 主機組立"
    assert [(x["number"], x["name"], x["quantity"]) for x in r.rows] == [
        ("RSH320AB0003", "主殼", 1),
        ("BRG-6204ZZ", "BRG-6204ZZ", 2),
        ("RSH320AA0100", "sub; assy", 1),
    ]
    assert r.rows[2]["is_assembly"]
    assert r.subassemblies[0]["number"] == "RSH320AA0100" and r.subassemblies[0]["rows"][0]["number"] == "RSH320AB0100"


def test_bom_from_step_upload_and_document_file(client, admin):
    shell, cover, bearing, asm = setup_parts(client, admin)
    r = client.post(
        f"/api/documents/{asm['id']}/bom/from-step",
        headers=admin,
        files={"file": ("asm.step", STEP.encode(), "model/step")},
        data={"commit": "true"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["subassemblies"][0]["number"] == "RSH320AA0100"
    tree = get_bom(client, admin, asm["id"])
    assert tree["bom_source"] == "step"
    assert [(ln["kind"], ln["quantity"]) for ln in tree["lines"]] == [("document", 1), ("part", 2), ("unresolved", 1)]

    # 文件本身的檔案不是 STEP
    r = client.post(f"/api/documents/{asm['id']}/bom/from-step", headers=admin)
    assert r.status_code == 422
    # 文件本身就是 STEP：直接解析
    r = client.post(
        "/api/documents",
        headers=admin,
        data={"title": "組立 STEP", "doc_type": "model_3d", "doc_number": "RSH320AA0300"},
        files={"file": ("RSH320AA0300.step", STEP.encode(), "model/step")},
    )
    step_doc = r.json()
    r = client.post(f"/api/documents/{step_doc['id']}/bom/from-step", headers=admin)
    assert r.status_code == 200 and len(r.json()["rows"]) == 3 and not r.json()["committed"]

    bad = client.post(
        f"/api/documents/{asm['id']}/bom/from-step", headers=admin, files={"file": ("x.step", b"hello", "model/step")}
    )
    assert bad.status_code == 422


def test_export_excel_single_and_multi(client, admin):
    screw = purchased(client, admin, "SCR-M3X8", "螺絲")
    plate = part(client, admin, "RSH320AB0000", "板")
    sub = part(client, admin, "RSH320AA0100", "子組立")
    top = part(client, admin, "RSH320AA0000", "主機")
    put_bom(client, admin, sub["id"], [{"find_no": "1", "child_document_id": plate["id"], "quantity": 2}])
    put_bom(client, admin, top["id"], [
        {"find_no": "1", "child_document_id": sub["id"], "quantity": 3},
        {"find_no": "2", "child_part_id": screw["id"], "quantity": 2},
        {"find_no": "3", "number": "??", "name": "未知"},
    ])

    r = client.get(f"/api/documents/{top['id']}/bom/export", headers=admin, params={"mode": "multi"})
    assert r.status_code == 200 and r.headers["content-type"] == XLSX
    ws = load_workbook(io.BytesIO(r.content)).active
    rows = [list(row) for row in ws.iter_rows(min_row=4, values_only=True)]
    assert [(x[0], x[1], x[2], x[7], x[8]) for x in rows] == [
        (1, "1", "RSH320AA0100", 3, 3),
        (2, "1.1", "RSH320AB0000", 2, 6),
        (1, "2", "SCR-M3X8", 2, 2),
        (1, "3", "??", 1, 1),
    ]
    assert ws["C3"].value == "圖號／料號" and rows[3][4] == "未對應"

    r = client.get(f"/api/documents/{top['id']}/bom/export", headers=admin)
    ws = load_workbook(io.BytesIO(r.content)).active
    assert ws.max_row == 6
    # 匯出的單階 Excel 可以再匯入
    other = part(client, admin, "RSH320AA0200", "複製組立")
    p = import_excel(client, admin, other["id"], r.content).json()
    assert [x["number"] for x in p["rows"]] == ["RSH320AA0100", "SCR-M3X8", "??"]
    assert client.get(f"/api/documents/{top['id']}/bom/export", headers=admin, params={"mode": "x"}).status_code == 422


def test_pack_zip(client, admin):
    plate = part(client, admin, "RSH320AB0000", "板")
    part(client, admin, "RSH320AB0000", "板圖", doc_type="drawing_2d")
    sub = part(client, admin, "RSH320AA0100", "子組立")
    top = part(client, admin, "RSH320AA0000", "主機")
    put_bom(client, admin, sub["id"], [{"child_document_id": plate["id"], "quantity": 2}])
    put_bom(client, admin, top["id"], [{"child_document_id": sub["id"]}])
    release(client, admin, plate["id"])

    r = client.get(f"/api/documents/{top['id']}/pack", headers=admin)
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    names = zf.namelist()
    assert "BOM.xlsx" in names and len(names) == 5
    assert all(n.startswith("RSH320A") for n in names if n != "BOM.xlsx")
    assert len({n for n in names}) == 5
    wb = load_workbook(io.BytesIO(zf.read("BOM.xlsx")))
    files = [list(r) for r in wb["檔案清單"].iter_rows(min_row=2, values_only=True)]
    status = {(f[0], f[2]): f[4] for f in files}
    assert status[("RSH320AB0000", "3D 模型")] == "已發行"
    assert status[("RSH320AA0000", "3D 模型")].startswith("未發行")
    assert ("RSH320AB0000", "2D 圖面") in status


def test_cad_worker_endpoint(client, admin):
    shell, cover, bearing, asm = setup_parts(client, admin)
    body = {"filename": "RSH320AA0000.SLDASM", "lines": [{"number": "RSH320AB0003", "quantity": 1}, {"number": "BRG-6204ZZ", "quantity": 2}]}
    assert client.post(f"/api/documents/{asm['id']}/bom/cad", json=body).status_code == 401
    erp_key = client.post("/api/api-keys", headers=admin, json={"name": "ERP"}).json()["key"]
    assert client.post(f"/api/documents/{asm['id']}/bom/cad", json=body, headers={"X-API-Key": erp_key}).status_code == 403
    key = client.post("/api/api-keys", headers=admin, json={"name": "CAD Worker", "scopes": ["cad_worker"]}).json()["key"]
    assert client.get("/api/erp/items/RSH320AB0003", headers={"X-API-Key": key}).status_code == 403  # 沒有 ERP 用途
    r = client.post(f"/api/documents/{asm['id']}/bom/cad", json=body, headers={"X-API-Key": key})
    assert r.status_code == 200, r.text
    tree = get_bom(client, admin, asm["id"])
    assert tree["bom_source"] == "cad" and len(tree["lines"]) == 2


# ---------------------------------------------------------------- 多階匯入


def multi_setup(client, admin):
    top = part(client, admin, "MCA00", "機台")
    frame = part(client, admin, "MCB00", "機架組立")
    motor = part(client, admin, "MCC00", "馬達組立")
    plate = part(client, admin, "MCD00", "馬達座")
    leg = part(client, admin, "MCE00", "腳座")
    bearing = purchased(client, admin)
    return top, frame, motor, plate, leg, bearing


MULTI = [
    ["ITEM NO.", "PART NUMBER", "DESCRIPTION", "QTY."],
    ["1", "MCB00", "機架組立", 1],
    ["1.1", "MCE00", "腳座", 4],
    ["1.2", "MCC00", "馬達組立", 2],
    ["1.2.1", "MCD00", "馬達座", 1],
    ["1.2.2", "BRG-6204ZZ", "軸承", 2],
    ["2", "MCZ00", "未建檔子組立", 1],
    ["2.1", "MCY00", "未建檔零件", 3],
    ["3", "BRG-6204ZZ", "軸承", 8],
]


def import_multi(client, headers, doc_id, data, commit=False, subs=None):
    form = {"commit": "true" if commit else "false"}
    if subs is not None:
        form["subassemblies"] = json.dumps(subs)
    return client.post(
        f"/api/documents/{doc_id}/bom/import-excel",
        headers=headers,
        files={"file": ("bom.xlsx", data, XLSX)},
        data=form,
    )


def test_multilevel_excel_preview_and_commit(client, admin):
    top, frame, motor, plate, leg, bearing = multi_setup(client, admin)
    data = xlsx(MULTI)
    p = import_multi(client, admin, top["id"], data).json()
    assert [r["number"] for r in p["rows"]] == ["MCB00", "MCZ00", "BRG-6204ZZ"]
    subs = {s["number"]: s for s in p["subassemblies"]}
    assert set(subs) == {"MCB00", "MCC00", "MCZ00"}
    assert subs["MCB00"]["status"] == "new" and [r["find_no"] for r in subs["MCB00"]["rows"]] == ["1", "2"]
    assert subs["MCC00"]["status"] == "new" and subs["MCC00"]["document"]["id"] == motor["id"]
    assert subs["MCZ00"]["status"] == "missing" and not subs["MCZ00"]["default_selected"]
    assert p["missing"] == 1

    # 只勾機架：馬達組立不寫；送了找不到文件的 ID 也不會怎樣
    r = import_multi(client, admin, top["id"], data, commit=True, subs=[frame["id"], 999999])
    assert r.status_code == 200, r.text
    assert r.json()["written"] == ["MCB00"]
    assert len(get_bom(client, admin, frame["id"])["lines"]) == 2
    assert get_bom(client, admin, motor["id"])["lines"] == []

    # 再匯入一次：機架相同、馬達新增
    p = import_multi(client, admin, top["id"], data).json()
    subs = {s["number"]: s for s in p["subassemblies"]}
    assert subs["MCB00"]["status"] == "same" and subs["MCC00"]["status"] == "new"
    r = import_multi(client, admin, top["id"], data, commit=True, subs=[frame["id"], motor["id"]])
    assert r.json()["written"] == ["MCC00"]

    tree = get_bom(client, admin, top["id"], levels=10)
    nodes = {}

    def walk(lines):
        for n in lines:
            nodes[n["path"]] = n
            walk(n.get("children") or [])

    walk(tree["lines"])
    assert nodes["1.2.2"]["number"] == "BRG-6204ZZ" and nodes["1.2.2"]["total_quantity"] == 4

    audit_rows = client.get("/api/audit", headers=admin, params={"action": "bom_update"}).json()
    top_number = get_bom(client, admin, top["id"])["number"]
    assert any(a["detail"].get("via") == top_number for a in audit_rows["items"])


def test_multilevel_level_column(client, admin):
    top, frame, motor, plate, leg, bearing = multi_setup(client, admin)
    data = xlsx(
        [
            ["階層", "項次", "料號", "名稱", "數量"],
            [1, 1, "MCB00", "機架組立", 1],
            [2, 1, "MCE00", "腳座", 4],
            [2, 2, "MCC00", "馬達組立", 1],
            [3, 1, "MCD00", "馬達座", 1],
            [5, 1, "X", "跳階", 1],
            [1, 2, "BRG-6204ZZ", "軸承", 2],
        ]
    )
    p = import_multi(client, admin, top["id"], data).json()
    assert [r["number"] for r in p["rows"]] == ["MCB00", "BRG-6204ZZ"]
    subs = {s["number"]: s for s in p["subassemblies"]}
    assert [r["number"] for r in subs["MCC00"]["rows"]] == ["MCD00"]
    assert any("找不到上一階" in n for n in p["notes"])

    jump = xlsx([["項次", "料號", "數量"], ["1", "MCB00", 1], ["1.1.1", "MCD00", 1]])
    p = import_multi(client, admin, top["id"], jump).json()
    assert any("找不到上一階" in n for n in p["notes"]) and p["subassemblies"] == []


def test_multilevel_existing_released_and_checked_out(client, admin, make_user):
    top, frame, motor, plate, leg, bearing = multi_setup(client, admin)
    put_bom(client, admin, frame["id"], [{"child_document_id": leg["id"], "quantity": 2}])
    put_bom(client, admin, motor["id"], [{"child_document_id": plate["id"], "quantity": 1}])
    release(client, admin, motor["id"])
    data = xlsx(MULTI)
    p = import_multi(client, admin, top["id"], data).json()
    subs = {s["number"]: s for s in p["subassemblies"]}
    f = subs["MCB00"]
    assert f["status"] == "diff" and not f["default_selected"]
    assert f["diff"] == {"added": 1, "removed": 0, "changed": 1}
    m = subs["MCC00"]
    assert m["status"] == "locked" and "工作中" in m["reason"] and m["diff"]["added"] == 1

    r = import_multi(client, admin, top["id"], data, commit=True, subs=[frame["id"], motor["id"]])
    assert r.json()["written"] == ["MCB00"]
    assert len(get_bom(client, admin, motor["id"])["lines"]) == 1  # 已發行不動

    # 被別人簽出
    eng = make_user("eng1", "engineer")
    assert client.post(f"/api/documents/{frame['id']}/checkout", headers=eng).status_code == 200
    p = import_multi(client, admin, top["id"], data).json()
    f = next(s for s in p["subassemblies"] if s["number"] == "MCB00")
    assert f["status"] == "locked" and "簽出" in f["reason"]


def test_multilevel_self_cycle_and_duplicates(client, admin):
    top, frame, motor, plate, leg, bearing = multi_setup(client, admin)
    # 機架的 BOM 已包含機台 → 匯入「機台」底下的機架子件時會循環
    put_bom(client, admin, motor["id"], [{"child_document_id": top["id"], "quantity": 1}])
    data = xlsx(
        [
            ["項次", "料號", "名稱", "數量"],
            ["1", "MCA00", "自己", 1],
            ["1.1", "MCE00", "腳座", 1],
            ["2", "MCB00", "機架組立", 1],
            ["2.1", "MCC00", "馬達組立", 1],
            ["3", "MCB00", "機架組立", 1],
            ["3.1", "MCE00", "腳座", 9],
        ]
    )
    p = import_multi(client, admin, top["id"], data).json()
    subs = {s["number"]: s for s in p["subassemblies"]}
    assert subs["MCA00"]["status"] == "self"
    assert subs["MCB00"]["status"] == "locked" and "循環" in subs["MCB00"]["reason"]
    assert any("出現多次且內容不同" in n for n in p["notes"])


def test_multilevel_failure_rolls_back_everything(client, admin, monkeypatch):
    from app.services import bom as bom_service

    top, frame, motor, plate, leg, bearing = multi_setup(client, admin)
    real = bom_service.set_lines

    def flaky(db, doc, lines, user, source="manual", via=""):
        if doc.id == motor["id"]:
            raise bom_service.VersioningError(409, "模擬失敗")
        return real(db, doc, lines, user, source, via=via)

    monkeypatch.setattr(bom_service, "set_lines", flaky)
    r = import_multi(client, admin, top["id"], xlsx(MULTI), commit=True, subs=[frame["id"], motor["id"]])
    assert r.status_code == 409 and "MCC00" in r.json()["detail"]
    assert get_bom(client, admin, top["id"])["lines"] == []
    assert get_bom(client, admin, frame["id"])["lines"] == []


def test_multilevel_export_roundtrip(client, admin):
    top, frame, motor, plate, leg, bearing = multi_setup(client, admin)
    data = xlsx(MULTI)
    import_multi(client, admin, top["id"], data, commit=True, subs=[frame["id"], motor["id"]])
    r = client.get(f"/api/documents/{top['id']}/bom/export", headers=admin, params={"mode": "multi"})
    assert r.status_code == 200
    p = import_multi(client, admin, top["id"], r.content).json()
    assert [x["number"] for x in p["rows"]] == ["MCB00", "MCZ00", "BRG-6204ZZ"]
    assert [x["quantity"] for x in p["rows"]] == [1, 1, 8]
    statuses = {s["number"]: s["status"] for s in p["subassemblies"]}
    assert statuses["MCB00"] == "same" and statuses["MCC00"] == "same"


def test_multilevel_step(client, admin):
    shell, cover, bearing, asm = setup_parts(client, admin)
    sub = part(client, admin, "RSH320AA0100", "子組立")
    r = client.post(
        f"/api/documents/{asm['id']}/bom/from-step",
        headers=admin,
        files={"file": ("asm.step", STEP.encode(), "application/step")},
        data={"commit": "false"},
    )
    p = r.json()
    [s] = p["subassemblies"]
    assert s["status"] == "new" and s["document"]["id"] == sub["id"]
    r = client.post(
        f"/api/documents/{asm['id']}/bom/from-step",
        headers=admin,
        files={"file": ("asm.step", STEP.encode(), "application/step")},
        data={"commit": "true", "subassemblies": json.dumps([sub["id"]])},
    )
    assert r.json()["written"] == ["RSH320AA0100"]
    assert get_bom(client, admin, sub["id"])["lines"][0]["document"]["id"] == cover["id"]

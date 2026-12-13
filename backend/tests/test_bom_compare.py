"""P35：BOM 版次比較。"""

import io

from openpyxl import load_workbook

from tests.bom_helpers import part, purchased, put_bom, release


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json()


def revise(client, headers, doc_id):
    return ok(client.post(f"/api/documents/{doc_id}/revise", headers=headers, json={"comment": "改版"}))


def versions(client, headers, doc_id):
    return ok(client.get(f"/api/documents/{doc_id}/versions", headers=headers))


def bom_versions(client, headers, doc_id):
    """各版次最後一個版本（版次 → version id）。"""
    out = {}
    for v in versions(client, headers, doc_id):
        out[v["revision"]] = v["id"]
    return out


def cmp(client, headers, left_doc, left_version=None, **params):
    return ok(client.get("/api/bom/compare", headers=headers,
                         params={"left_doc": left_doc, **({"left_version": left_version} if left_version else {}), **params}))


def by_number(rows):
    out = {}

    def walk(rs):
        for r in rs:
            out[r["number"]] = r
            walk(r["children"])
    walk(rows)
    return out


def line(doc=None, part_=None, qty=1, unit="PCS", find_no="", note=""):
    d = {"quantity": qty, "unit": unit, "find_no": find_no, "note": note}
    if doc:
        d["child_document_id"] = doc["id"]
    if part_:
        d["child_part_id"] = part_["id"]
    return d


def test_same_assembly_revisions(client, admin, make_user):
    viewer = make_user("view", role="viewer")
    asm = part(client, admin, "RSH320AA0000", "輸送機組立")
    shaft = part(client, admin, "RSH320AB0000", "傳動軸")
    cover = part(client, admin, "RSH320AC0000", "蓋板")
    brg = purchased(client, admin, "BRG-6204ZZ", "深溝滾珠軸承")
    oring = purchased(client, admin, "OR-P20", "O 型環")
    bolt = purchased(client, admin, "BLT-M6X20", "內六角螺栓")
    assert put_bom(client, admin, asm["id"], [line(shaft, find_no="1"), line(cover, find_no="2"), line(part_=brg, qty=2, find_no="3"),
                                              line(part_=bolt, qty=4, find_no="4")]).status_code == 200
    release(client, admin, shaft["id"])
    release(client, admin, cover["id"])
    release(client, admin, asm["id"])
    left = bom_versions(client, admin, asm["id"])["00"]
    revise(client, admin, asm["id"])
    # 軸承 2→4、拿掉蓋板、加 O 型環、螺栓改單位、傳動軸備註改
    assert put_bom(client, admin, asm["id"], [line(shaft, find_no="1", note="改材質"), line(part_=brg, qty=4, find_no="3"),
                                              line(part_=bolt, qty=4, unit="SET", find_no="4"), line(part_=oring, qty=2, find_no="5")]).status_code == 200

    r = cmp(client, viewer, asm["id"], left)
    assert r["left"]["revision"] == "00" and r["right"]["revision"] == "01" and r["same_document"]
    rows = by_number(r["rows"])
    assert rows["BRG-6204ZZ"]["changes"] == ["qty"] and rows["BRG-6204ZZ"]["delta"] == 2
    assert rows["BRG-6204ZZ"]["left"]["quantity"] == 2 and rows["BRG-6204ZZ"]["right"]["quantity"] == 4
    assert rows["RSH320AC0000"]["status"] == "removed" and rows["OR-P20"]["status"] == "added"
    assert rows["BLT-M6X20"]["changes"] == ["unit"]
    assert rows["RSH320AB0000"]["status"] == "same"
    s = r["summary"]
    assert (s["added"], s["removed"], s["qty"], s["unit"], s["revision"], s["meta"]) == (1, 1, 1, 1, 0, 0)
    # 刪除的項目排在原本的位置（傳動軸之後）
    assert [x["number"] for x in r["rows"]][:3] == ["RSH320AB0000", "RSH320AC0000", "BRG-6204ZZ"]
    # 顯示細節變更時，備註也算
    r = cmp(client, viewer, asm["id"], left, details=True)
    assert by_number(r["rows"])["RSH320AB0000"]["changes"] == ["meta"] and r["summary"]["meta"] == 1

    # 版本不屬於文件 → 404
    assert client.get("/api/bom/compare", headers=viewer, params={"left_doc": asm["id"], "left_version": 999999}).status_code == 404
    assert client.get("/api/bom/compare", headers=viewer, params={"left_doc": asm["id"], "mode": "x"}).status_code == 422
    # 沒有 BOM 的文件：空結果
    r = cmp(client, viewer, shaft["id"])
    assert r["rows"] == [] and r["left"]["has_bom"] is False

    resp = client.get("/api/bom/compare.xlsx", headers=viewer, params={"left_doc": asm["id"], "left_version": left})
    assert resp.status_code == 200
    wb = load_workbook(io.BytesIO(resp.content))
    assert wb.sheetnames == ["差異", "完整對照", "說明"]
    assert wb["差異"].max_row == 1 + 4 and wb["完整對照"].max_row == 1 + 5
    logs = ok(client.get("/api/audit", headers=admin, params={"action": "bom_compare_export"}))
    logs = logs["items"] if isinstance(logs, dict) else logs
    assert logs and logs[0]["action"] == "bom_compare_export"


def test_subassembly_as_of_and_flat(client, admin):
    top = part(client, admin, "RSH320AA0000", "輸送機")
    sub1 = part(client, admin, "RSH320AD0000", "驅動組")
    sub2 = part(client, admin, "RSH320AE0000", "從動組")
    shaft = part(client, admin, "RSH320AB0000", "傳動軸")
    brg = purchased(client, admin, "BRG-6204ZZ", "深溝滾珠軸承")
    put_bom(client, admin, sub1["id"], [line(shaft), line(part_=brg, qty=2)])
    put_bom(client, admin, sub2["id"], [line(part_=brg, qty=2)])
    put_bom(client, admin, top["id"], [line(sub1), line(sub2)])
    for d in (shaft, sub1, sub2, top):
        release(client, admin, d["id"])
    top00 = bom_versions(client, admin, top["id"])["00"]

    # 驅動組改 01：軸承 2→4；傳動軸改 01 版
    revise(client, admin, shaft["id"])
    release(client, admin, shaft["id"])
    revise(client, admin, sub1["id"])
    put_bom(client, admin, sub1["id"], [line(shaft), line(part_=brg, qty=4)])
    release(client, admin, sub1["id"])
    revise(client, admin, top["id"])

    # 頂層 00 仍以當時的驅動組 00 展開
    old = ok(client.get(f"/api/documents/{top['id']}/bom", headers=admin, params={"version_id": top00, "levels": 0}))
    assert old["lines"][0]["children"][1]["quantity"] == 4  # 一般展開用最新發行版（不受影響）
    r = cmp(client, admin, top["id"], top00)
    tree = r["rows"]
    drive = tree[0]
    assert drive["changes"] == ["revision"] and drive["left"]["revision"] == "00" and drive["right"]["revision"] == "01"
    assert drive["inner_changes"] is True
    inner = {c["number"]: c for c in drive["children"]}
    assert inner["BRG-6204ZZ"]["changes"] == ["qty"] and inner["BRG-6204ZZ"]["delta"] == 2
    assert inner["RSH320AB0001"]["changes"] == ["revision"]
    assert tree[1]["status"] == "same" and tree[1]["inner_changes"] is False
    # 同一個軸承在不同子組立底下分開比對
    assert {c["key"] for c in drive["children"]} != {c["key"] for c in tree[1]["children"]}

    # 只比第一階
    r1 = cmp(client, admin, top["id"], top00, levels=1)
    assert all(not x["children"] for x in r1["rows"]) and r1["summary"]["revision"] == 1

    # 總量：軸承 4 → 6，組立節點不列
    f = cmp(client, admin, top["id"], top00, mode="flat")
    rows = by_number(f["rows"])
    assert set(rows) == {"BRG-6204ZZ", "RSH320AB0001"}
    assert rows["BRG-6204ZZ"]["left"]["total_quantity"] == 4 and rows["BRG-6204ZZ"]["right"]["total_quantity"] == 6
    assert rows["BRG-6204ZZ"]["changes"] == ["qty"] and rows["RSH320AB0001"]["changes"] == ["revision"]


def test_compare_two_assemblies(client, admin):
    a = part(client, admin, "RSH320AA0000", "輸送機 A 型")
    b = part(client, admin, "RSH320BA0000", "輸送機 B 型")
    brg = purchased(client, admin, "BRG-6204ZZ", "深溝滾珠軸承")
    brg2 = purchased(client, admin, "BRG-6205ZZ", "深溝滾珠軸承")
    put_bom(client, admin, a["id"], [line(part_=brg, qty=2), {"number": "XX-001", "name": "未建檔件", "quantity": 1}])
    put_bom(client, admin, b["id"], [line(part_=brg2, qty=2), {"number": "xx-001", "name": "未建檔件", "quantity": 3}])
    r = cmp(client, admin, a["id"], right_doc=b["id"])
    assert r["same_document"] is False and r["right"]["number"] == "RSH320BA0000"
    rows = by_number(r["rows"])
    assert rows["BRG-6204ZZ"]["status"] == "removed" and rows["BRG-6205ZZ"]["status"] == "added"
    # 未對應料號不分大小寫
    assert rows["xx-001"]["changes"] == ["qty"]


def test_ecn_bom_diff(client, admin):
    asm = part(client, admin, "RSH320AA0000", "輸送機組立")
    shaft = part(client, admin, "RSH320AB0000", "傳動軸")
    brg = purchased(client, admin, "BRG-6204ZZ", "深溝滾珠軸承")
    put_bom(client, admin, asm["id"], [line(shaft), line(part_=brg, qty=2)])
    release(client, admin, shaft["id"])
    release(client, admin, asm["id"])
    ecn = ok(client.post("/api/changes/ecn", headers=admin, json={"title": "軸承加大", "document_ids": [asm["id"], shaft["id"]]}), 201)
    d = ok(client.get(f"/api/changes/ecn/{ecn['id']}/bom-diff", headers=admin))
    assert d["executed"] is False and d["items"] == []
    ok(client.post(f"/api/changes/ecn/{ecn['id']}/execute", headers=admin))
    put_bom(client, admin, asm["id"], [line(shaft), line(part_=brg, qty=4)])
    d = ok(client.get(f"/api/changes/ecn/{ecn['id']}/bom-diff", headers=admin))
    assert d["executed"] is True and len(d["items"]) == 1  # 傳動軸沒有 BOM，不列
    it = d["items"][0]
    assert it["from_revision"] == "00" and it["left"]["revision"] == "00" and it["right"]["revision"] == "01"
    assert it["summary"]["qty"] == 1 and [r["number"] for r in it["rows"]] == ["BRG-6204ZZ"]
    # 傳動軸的 01 版還沒發行，新版本仍以 00 版展開，不算換版；總量也只有軸承數量變更
    assert it["flat_summary"]["qty"] == 1

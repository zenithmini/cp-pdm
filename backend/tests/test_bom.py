"""BOM：手動編輯、料號對應、版本複製、多階展開、Where-used。"""

from tests.bom_helpers import get_bom, part, purchased, put_bom, release
from tests.p3_helpers import checkin, doc


def test_manual_bom_resolves_numbers(client, admin):
    shell = part(client, admin, "RSH320AB0003", "主殼")
    drawing = part(client, admin, "RSH320AB0003", "主殼圖", doc_type="drawing_2d")
    cover = part(client, admin, "RSH320AB0100", "蓋板")
    bearing = purchased(client, admin)
    asm = part(client, admin, "RSH320AA0000", "主機組立")

    r = put_bom(
        client,
        admin,
        asm["id"],
        [
            {"find_no": "1", "number": "RSH320AB0003", "quantity": 1},  # 完整圖號
            {"find_no": "2", "number": "RSH320AB01", "quantity": 2},  # 圖號主體
            {"find_no": "3", "number": "BRG-6204ZZ", "quantity": 4},  # 外購件
            {"find_no": "4", "number": "XYZ-999", "name": "不明零件", "quantity": 1},  # 未對應
            {"find_no": "5", "number": "", "name": ""},  # 空白行略過
        ],
    )
    assert r.status_code == 200, r.text
    tree = r.json()
    lines = tree["lines"]
    assert [ln["kind"] for ln in lines] == ["document", "document", "part", "unresolved"]
    # 同號的 3D 與 2D 優先對應 3D
    assert lines[0]["document"]["id"] == shell["id"] != drawing["id"]
    assert lines[1]["document"]["id"] == cover["id"]
    assert lines[1]["number"] == "RSH320AB0100"
    assert lines[2]["part"]["id"] == bearing["id"]
    assert lines[3]["number"] == "XYZ-999" and lines[3]["name"] == "不明零件"
    assert tree["unresolved"] == 1 and tree["editable"] and tree["bom_source"] == "manual"

    # 手動對應未對應行
    fixed = [{"find_no": ln["find_no"], "quantity": ln["quantity"], "child_document_id": ln["document"]["id"] if ln["document"] else None,
              "child_part_id": ln["part"]["id"] if ln["part"] else None} for ln in lines[:3]]
    fixed.append({"find_no": "4", "quantity": 1, "child_document_id": drawing["id"]})
    tree = put_bom(client, admin, asm["id"], fixed).json()
    assert tree["unresolved"] == 0
    hist = client.get(f"/api/documents/{asm['id']}/history", headers=admin).json()
    assert hist[0]["action"] == "bom_update" and hist[0]["detail"]["lines"] == 4


def test_bom_guards(client, admin, make_user):
    asm = part(client, admin, "RSH320AA0000", "主機組立")
    sub = part(client, admin, "RSH320AA0100", "子組立")
    viewer = make_user("view", role="viewer")

    r = put_bom(client, admin, asm["id"], [{"child_document_id": asm["id"]}])
    assert r.status_code == 422 and "自己" in r.json()["detail"]
    assert put_bom(client, admin, asm["id"], [{"child_document_id": sub["id"]}]).status_code == 200
    r = put_bom(client, admin, sub["id"], [{"child_document_id": asm["id"]}])
    assert r.status_code == 422 and "循環" in r.json()["detail"]
    assert put_bom(client, admin, asm["id"], [{"child_document_id": sub["id"], "quantity": 0}]).status_code == 422
    assert put_bom(client, viewer, asm["id"], []).status_code == 403
    assert put_bom(client, admin, asm["id"], [{"child_document_id": 9999}]).status_code == 404

    release(client, admin, asm["id"])
    r = put_bom(client, admin, asm["id"], [])
    assert r.status_code == 409


def test_bom_copied_to_new_versions_and_release_frozen(client, admin):
    shell = part(client, admin, "RSH320AB0000", "主殼")
    cover = part(client, admin, "RSH320AB0100", "蓋板")
    asm = part(client, admin, "RSH320AA0000", "主機組立")
    put_bom(client, admin, asm["id"], [{"child_document_id": shell["id"], "quantity": 1}])

    checkin(client, admin, asm["id"], b"asm v2")  # 簽入新工作版本，BOM 跟著複製
    tree = get_bom(client, admin, asm["id"])
    assert len(tree["lines"]) == 1 and tree["version_label"].endswith(".2")

    release(client, admin, asm["id"])
    released_version = tree["version_id"]
    assert client.post(f"/api/documents/{asm['id']}/revise", headers=admin).status_code == 200
    d = doc(client, admin, asm["id"])
    assert d["doc_number"] == "RSH320AA0001"
    tree = get_bom(client, admin, asm["id"])
    assert tree["revision"] == "01" and len(tree["lines"]) == 1 and tree["editable"]

    put_bom(client, admin, asm["id"], [{"child_document_id": shell["id"]}, {"child_document_id": cover["id"], "quantity": 2}])
    assert len(get_bom(client, admin, asm["id"])["lines"]) == 2
    old = get_bom(client, admin, asm["id"], version_id=released_version)
    assert len(old["lines"]) == 1 and old["released"] and not old["editable"]
    assert old["number"] == "RSH320AA0000"


def test_multilevel_expand_and_cycle(client, admin):
    screw = purchased(client, admin, "SCR-M3X8", "螺絲")
    plate = part(client, admin, "RSH320AB0000", "板")
    sub = part(client, admin, "RSH320AA0100", "子組立")
    top = part(client, admin, "RSH320AA0000", "主機")
    put_bom(client, admin, sub["id"], [{"child_document_id": plate["id"], "quantity": 2}, {"child_part_id": screw["id"], "quantity": 4}])
    put_bom(client, admin, top["id"], [{"child_document_id": sub["id"], "quantity": 3}, {"child_part_id": screw["id"], "quantity": 2}])

    one = get_bom(client, admin, top["id"])
    assert one["lines"][0]["children"] == [] and one["lines"][0]["has_bom"]
    tree = get_bom(client, admin, top["id"], levels=0)
    sub_node = tree["lines"][0]
    assert sub_node["kind"] == "document" and len(sub_node["children"]) == 2
    plate_node, screw_node = sub_node["children"]
    assert plate_node["level"] == 2 and plate_node["total_quantity"] == 6
    assert screw_node["total_quantity"] == 12 and screw_node["path"] == "1.2"
    assert plate_node["revision"] == "00" and plate_node["released"] is False

    # released_only：子組立沒發行就不展開
    ro = get_bom(client, admin, top["id"], levels=0, released_only=True)
    assert ro["lines"][0]["children"] == [] and ro["lines"][0]["revision"] is None

    # 資料庫裡已存在的循環參照（例如舊資料）不會無限展開
    from app.db import SessionLocal
    from app.models import BomLine, Document

    with SessionLocal() as db:
        v = db.get(Document, sub["id"]).latest_version
        v.bom_lines.append(BomLine(line_no=3, child_document_id=top["id"], quantity=1))
        db.commit()
    tree = get_bom(client, admin, top["id"], levels=0)
    loop = tree["lines"][0]["children"][2]
    assert loop["cycle"] and loop["children"] == []


def test_where_used(client, admin):
    screw = purchased(client, admin, "SCR-M3X8", "螺絲")
    plate = part(client, admin, "RSH320AB0000", "板")
    sub = part(client, admin, "RSH320AA0100", "子組立")
    top = part(client, admin, "RSH320AA0000", "主機")
    other = part(client, admin, "RSH320AA0200", "另一組立")
    put_bom(client, admin, sub["id"], [{"child_document_id": plate["id"], "quantity": 2}, {"child_part_id": screw["id"]}])
    put_bom(client, admin, top["id"], [{"child_document_id": sub["id"]}])
    put_bom(client, admin, other["id"], [{"child_document_id": plate["id"], "quantity": 1}, {"child_document_id": plate["id"], "quantity": 1}])

    used = client.get(f"/api/documents/{plate['id']}/where-used", headers=admin).json()
    assert {u["number"] for u in used} == {"RSH320AA0100", "RSH320AA0200"}
    by = {u["number"]: u for u in used}
    assert by["RSH320AA0200"]["quantity"] == 2
    assert [u["number"] for u in by["RSH320AA0100"]["used_in"]] == ["RSH320AA0000"]

    used = client.get(f"/api/parts/{screw['id']}/where-used", headers=admin).json()
    assert used[0]["number"] == "RSH320AA0100" and used[0]["used_in"][0]["number"] == "RSH320AA0000"

    # 只看最新版本：新版本拿掉後就不再列出
    put_bom(client, admin, other["id"], [])
    used = client.get(f"/api/documents/{plate['id']}/where-used", headers=admin).json()
    assert [u["number"] for u in used] == ["RSH320AA0100"]


def test_item_search_and_resolve(client, admin):
    part(client, admin, "RSH320AB0000", "主殼")
    part(client, admin, "RSH320AB0000", "主殼圖", doc_type="drawing_2d")
    purchased(client, admin)
    items = client.get("/api/bom/items", headers=admin, params={"q": "RSH"}).json()
    assert len(items) == 1 and items[0]["doc_type"] == "model_3d"
    items = client.get("/api/bom/items", headers=admin, params={"q": "6204"}).json()
    assert items[0]["kind"] == "part"
    r = client.post("/api/bom/resolve", headers=admin, json={"lines": [{"number": "RSH320AB0000 主殼"}, {"number": "nope"}]}).json()
    assert r[0]["document"]["number"] == "RSH320AB0000" and r[0]["name"] == "主殼"
    assert r[1]["document"] is None and r[1]["part"] is None

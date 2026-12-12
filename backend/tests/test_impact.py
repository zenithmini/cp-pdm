"""P22：設計變更影響分析。"""

import io

from openpyxl import load_workbook

from tests.bom_helpers import purchased, put_bom
from tests.p3_helpers import checkin, decide, user_id
from tests.p3_helpers import upload as up
from tests.test_transmittals import add as add_item
from tests.test_transmittals import create as create_tr
from tests.test_transmittals import notifications, recipient


def released(client, admin, number, title, doc_type="model_3d"):
    d = up(client, admin, number=number, title=title, doc_type=doc_type)
    r = client.post(f"/api/documents/{d['id']}/release", headers=admin)
    assert r.status_code == 200, r.text
    return d


def reviewers(client, admin, username):
    group = client.get("/api/groups", headers=admin).json()[0]
    ids = [m["id"] for m in group["members"]] + [user_id(client, admin, username)]
    client.put(f"/api/groups/{group['id']}", headers=admin, json={"name": group["name"], "member_ids": ids})


def setup_tree(client, admin):
    """零件 3D＋同號 2D → 組立 → 頂層組立；零件掛在外購件上，並發給甲機械。"""
    part3d = up(client, admin, number="RSH320AB0100", title="蓋板", doc_type="model_3d")
    part2d = up(client, admin, number="RSH320AB0100", title="蓋板", doc_type="drawing_2d")
    asm = up(client, admin, number="RSH320AA0000", title="主機組立", doc_type="model_3d")
    top = up(client, admin, number="RSH320A00000", title="整機", doc_type="model_3d")
    assert put_bom(client, admin, asm["id"], [{"find_no": "1", "number": "RSH320AB01", "quantity": 2}]).status_code == 200
    assert put_bom(client, admin, top["id"], [{"find_no": "1", "number": "RSH320AA00", "quantity": 1}]).status_code == 200
    for d in (part3d, part2d, asm, top):
        assert client.post(f"/api/documents/{d['id']}/release", headers=admin).status_code == 200
    return part3d, part2d, asm, top


def test_analyze_document(client, admin, make_user):
    eng = make_user("eng")
    part3d, part2d, asm, top = setup_tree(client, admin)
    brg = purchased(client, admin)
    r = client.post(f"/api/parts/{brg['id']}/documents/link", headers=admin, json={"document_id": part3d["id"], "role": "model"})
    assert r.status_code == 200, r.text
    rc = recipient(client, admin)
    t = create_tr(client, admin, recipient_id=rc["id"], purpose="for_construction")
    assert add_item(client, admin, t, part3d).status_code == 201
    assert client.post(f"/api/transmittals/{t['id']}/issue", headers=admin).status_code == 200
    draft = create_tr(client, admin, recipient_id=rc["id"])
    add_item(client, admin, draft, part3d)  # 草稿不列

    r = client.get(f"/api/documents/{part3d['id']}/impact", headers=eng)
    assert r.status_code == 200, r.text
    res = r.json()
    sug = {s["id"]: s for s in res["suggestions"]}
    assert sug[part2d["id"]]["kind"] == "companion" and sug[part2d["id"]]["suggest"] is True
    assert sug[asm["id"]]["kind"] == "parent" and sug[asm["id"]]["suggest"] is False
    assert sug[top["id"]]["suggest"] is False and "頂層" in sug[top["id"]]["reason"]
    parents = {p["id"]: p for p in res["parents"]}
    assert parents[asm["id"]]["level"] == 1 and not parents[asm["id"]]["top"]
    assert parents[top["id"]]["level"] == 2 and parents[top["id"]]["top"]
    assert parents[top["id"]]["path"] == ["RSH320AB0100", "RSH320AA0000", "RSH320A00000"]
    assert [x["number"] for x in res["transmittals"]] == [t["number"]]
    assert res["transmittals"][0]["recipient_name"] == "甲機械" and res["transmittals"][0]["revision"] == "00"
    assert res["parts"][0]["part_number"] == "BRG-6204ZZ" and res["parts"][0]["role_label"] == "3D 模型"
    assert res["warnings"] == []
    s = res["summary"]
    assert s["parents"] == 2 and s["top_assemblies"] == 1 and s["recipients"] == 1 and s["suggestions"] == 3

    # 臨時分析多份：來源文件不列進建議
    res = client.post("/api/impact", headers=eng, json={"document_ids": [part3d["id"], part2d["id"]]}).json()
    assert part2d["id"] not in {s["id"] for s in res["suggestions"]}
    assert client.post("/api/impact", headers=eng, json={"document_ids": [99999]}).status_code == 404

    r = client.get(f"/api/documents/{part3d['id']}/impact.xlsx", headers=eng)
    wb = load_workbook(io.BytesIO(r.content))
    assert {"摘要", "建議一起改", "上層組立", "發圖紀錄", "料號與外購件", "進行中的工作"} <= set(wb.sheetnames)
    rows = list(wb["上層組立"].values)
    assert rows[2][4] == "RSH320AB0100 > RSH320AA0000 > RSH320A00000"


def test_cycle_and_warnings(client, admin, make_user):
    eng = make_user("eng")
    a = up(client, admin, number="RSH320AC0000", title="A", doc_type="model_3d")
    b = up(client, admin, number="RSH320AD0000", title="B", doc_type="model_3d")
    put_bom(client, admin, a["id"], [{"number": "RSH320AD00"}])
    # 直接寫入循環（API 會擋，模擬舊資料）
    from app.db import SessionLocal
    from app.models import BomLine, Document

    with SessionLocal() as db:
        v = db.get(Document, b["id"]).latest_version
        db.add(BomLine(version_id=v.id, line_no=1, child_document_id=a["id"], quantity=1))
        db.commit()
    res = client.get(f"/api/documents/{a['id']}/impact", headers=eng).json()
    assert any(p["cycle"] for p in res["parents"])

    # 警示：工作中、簽出中、其他 ECR
    assert client.post(f"/api/documents/{a['id']}/checkout", headers=admin).status_code == 200
    ecr = client.post("/api/changes/ecr", headers=eng, json={"title": "別的變更", "document_ids": [a["id"]]}).json()
    kinds = {w["kind"] for w in client.get(f"/api/documents/{a['id']}/impact", headers=eng).json()["warnings"]}
    assert {"state", "checkout", "ecr"} <= kinds
    # 自己這張 ECR 不列為重複變更
    live = client.get(f"/api/changes/ecr/{ecr['id']}/impact", headers=eng).json()["live"]
    assert "ecr" not in {w["kind"] for w in live["warnings"]}


def test_ecr_snapshot_diff_and_ecn_reissue(client, admin, make_user):
    eng = make_user("eng")
    make_user("lead")
    lead = make_user("lead2")
    reviewers(client, admin, "lead2")
    part3d, part2d, asm, top = setup_tree(client, admin)
    rc = recipient(client, admin)
    rc2 = recipient(client, admin, name="乙精密")
    t1 = create_tr(client, admin, recipient_id=rc["id"], purpose="for_construction")
    add_item(client, admin, t1, part3d)
    add_item(client, admin, t1, part2d)
    client.post(f"/api/transmittals/{t1['id']}/issue", headers=admin)
    t2 = create_tr(client, admin, recipient_id=rc2["id"], purpose="for_reference")
    add_item(client, admin, t2, part2d)
    client.post(f"/api/transmittals/{t2['id']}/issue", headers=admin)

    ecr = client.post("/api/changes/ecr", headers=eng, json={"title": "蓋板加厚", "document_ids": [part3d["id"]]}).json()
    view = client.get(f"/api/changes/ecr/{ecr['id']}/impact", headers=eng).json()
    assert view["snapshot"] is None and view["diff"] is None
    # 依建議加入同圖號 2D
    assert [s["id"] for s in view["live"]["suggestions"] if s["suggest"]] == [part2d["id"]]
    r = client.patch(f"/api/changes/ecr/{ecr['id']}", headers=eng, json={"document_ids": [part3d["id"], part2d["id"]]})
    assert r.status_code == 200

    rv = client.post(f"/api/changes/ecr/{ecr['id']}/submit", headers=eng).json()
    view = client.get(f"/api/changes/ecr/{ecr['id']}/impact", headers=eng).json()
    assert view["snapshot_at"] and view["snapshot"]["summary"]["recipients"] == 2
    assert view["diff"]["changed"] is False

    # 送審後又多一個組立用到它：差異列為新增
    asm2 = released(client, admin, "RSH320AE0000", "副組立")
    client.post(f"/api/documents/{asm2['id']}/revise", headers=admin)
    put_bom(client, admin, asm2["id"], [{"number": "RSH320AB01"}])
    view = client.get(f"/api/changes/ecr/{ecr['id']}/impact", headers=eng).json()
    assert view["diff"]["changed"] and f"p{part3d['id']}-{asm2['id']}" in view["diff"]["parents"]["added"]
    assert f"s{asm2['id']}" in view["diff"]["suggestions"]["added"]

    # 退回後重新送出：重新凍結
    decide(client, lead, rv["id"], "return_submitter", "請補說明")
    r = client.post(f"/api/reviews/{rv['id']}/resubmit", headers=eng, json={"comment": ""})
    assert r.status_code == 200, r.text
    view = client.get(f"/api/changes/ecr/{ecr['id']}/impact", headers=eng).json()
    assert view["diff"]["changed"] is False
    wb = load_workbook(io.BytesIO(client.get(f"/api/changes/ecr/{ecr['id']}/impact.xlsx?frozen=true", headers=eng).content))
    assert "送審時" in wb["摘要"]["A1"].value
    decide(client, lead, rv["id"])

    ecn = client.post("/api/changes/ecn", headers=eng, json={"ecr_id": ecr["id"]}).json()
    # 執行前：待重發列出，但新版還沒有
    groups = client.get(f"/api/changes/ecn/{ecn['id']}/reissue", headers=eng).json()
    assert {g["recipient_name"] for g in groups} == {"甲機械", "乙精密"}
    client.post(f"/api/changes/ecn/{ecn['id']}/execute", headers=eng)
    res = client.get(f"/api/changes/ecn/{ecn['id']}/impact", headers=eng).json()
    assert not any(w["kind"] in ("state", "ecr", "ecn") for w in res["warnings"])
    groups = {g["recipient_name"]: g for g in client.get(f"/api/changes/ecn/{ecn['id']}/reissue", headers=eng).json()}
    assert len(groups["甲機械"]["rows"]) == 2 and groups["甲機械"]["ready"] == 0
    assert groups["甲機械"]["rows"][0]["new_revision"] == "01"
    r = client.post(f"/api/changes/ecn/{ecn['id']}/reissue", headers=eng, json={"group_key": groups["甲機械"]["key"]})
    assert r.status_code == 409

    # 兩份新版發行 → ECN 結案，通知開立人待重發
    for d in (part3d, part2d):
        checkin(client, eng, d["id"], f"{d['id']} rev01".encode())
    rv2 = client.post("/api/reviews", headers=eng, json={"document_ids": [part3d["id"], part2d["id"]]}).json()
    decide(client, lead, rv2["id"])
    assert client.get(f"/api/changes/ecn/{ecn['id']}", headers=eng).json()["status"] == "closed"
    assert any("待重發" in n["title"] and "2 個收件單位" in n["title"] for n in notifications(client, eng))

    groups = {g["recipient_name"]: g for g in client.get(f"/api/changes/ecn/{ecn['id']}/reissue", headers=eng).json()}
    g = groups["甲機械"]
    assert g["ready"] == 2 and g["purpose"] == "for_construction"
    r = client.post(f"/api/changes/ecn/{ecn['id']}/reissue", headers=eng, json={"group_key": g["key"]})
    assert r.status_code == 201, r.text
    tr = client.get(f"/api/transmittals/{r.json()['id']}", headers=eng).json()
    assert tr["status"] == "draft" and tr["recipient_name"] == "甲機械" and tr["ecn"]["number"] == ecn["number"]
    assert sorted(i["revision"] for i in tr["items"]) == ["01", "01"] and ecn["number"] in tr["subject"]
    groups = {g["recipient_name"]: g for g in client.get(f"/api/changes/ecn/{ecn['id']}/reissue", headers=eng).json()}
    assert groups["甲機械"]["ready"] == 0 and groups["甲機械"]["reissued"][0]["number"] == tr["number"]
    assert all(r["reissued"] for r in groups["甲機械"]["rows"])
    assert groups["乙精密"]["ready"] == 1
    assert client.post(f"/api/changes/ecn/{ecn['id']}/reissue", headers=eng, json={"group_key": g["key"]}).status_code == 409
    assert client.post(f"/api/changes/ecn/{ecn['id']}/reissue", headers=eng, json={"group_key": "r999"}).status_code == 404

    # 重發的發圖單發出後，甲機械不再出現在待重發
    client.post(f"/api/transmittals/{tr['id']}/issue", headers=eng)
    names = {g["recipient_name"] for g in client.get(f"/api/changes/ecn/{ecn['id']}/reissue", headers=eng).json()}
    assert names == {"乙精密"}


def test_migration_downgrade():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0016")
    assert "ecn_id" not in {c["name"] for c in inspect(engine).get_columns("transmittals")}
    command.upgrade(cfg, "head")
    assert "impact_snapshot" in {c["name"] for c in inspect(engine).get_columns("change_requests")}

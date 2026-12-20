"""P51：試作樣機問題追蹤。"""

import io
from datetime import date, timedelta

from openpyxl import load_workbook
from PIL import Image

from app.db import SessionLocal
from app.services import prototypes
from tests.bom_helpers import part, put_bom


def ok(r, code=200):
    assert r.status_code == code, r.text
    return r.json() if r.content else None


def jpeg():
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), (200, 30, 30)).save(buf, "JPEG")
    return buf.getvalue()


def machine(client, h):
    """整機 RSH320AA00 → 1 傳動單元 RSH320AB00（1.1 軸 RSH320AC00、1.2 軸套 RSH320AD00）、2 底板 RSH320AE00。"""
    top = part(client, h, "RSH320AA0000", "整機")
    unit = part(client, h, "RSH320AB0000", "傳動單元")
    shaft = part(client, h, "RSH320AC0000", "傳動軸")
    bush = part(client, h, "RSH320AD0000", "軸套")
    plate = part(client, h, "RSH320AE0000", "底板")
    ok(put_bom(client, h, unit["id"], [{"find_no": "1", "child_document_id": shaft["id"], "quantity": 1},
                                       {"find_no": "2", "child_document_id": bush["id"], "quantity": 2}]))
    ok(put_bom(client, h, top["id"], [{"find_no": "1", "child_document_id": unit["id"], "quantity": 1},
                                      {"find_no": "2", "child_document_id": plate["id"], "quantity": 1}]))
    return {"top": top, "unit": unit, "shaft": shaft, "bush": bush, "plate": plate}


def notes(client, h):
    return [n["title"] for n in ok(client.get("/api/notifications", headers=h))["items"]]


def test_build_freeze_and_issue_flow(client, admin, make_user):
    eng = make_user("eng")
    eng2 = make_user("eng2")
    viewer = make_user("viewer", "viewer")
    d = machine(client, eng)
    u2 = next(u for u in ok(client.get("/api/users", headers=admin)) if u["username"] == "eng2")

    assert client.post("/api/prototypes", headers=viewer, json={"code": "PT-01"}).status_code == 403
    b1 = ok(client.post("/api/prototypes", headers=eng, json={"code": "pt-01", "name": "第一台樣機", "top_document_id": d["top"]["id"]}), 201)
    assert b1["code"] == "PT-01" and b1["seq"] == 1 and b1["status"] == "planning" and "RSH320AA0000" in b1["bom_label"]
    paths = {r["path"]: r for r in b1["bom"]}
    assert set(paths) == {"1", "1.1", "1.2", "2"} and paths["1.2"]["number"] == "RSH320AD0000" and paths["1.2"]["total_quantity"] == 2
    assert b1["bom_changed"] == 0
    assert client.post("/api/prototypes", headers=eng, json={"code": "PT-01"}).status_code == 409

    # 新增問題：依 BOM 位置帶入圖號與版次
    assert client.post(f"/api/prototypes/{b1['id']}/issues", headers=viewer, json={"title": "x"}).status_code == 403
    assert client.post(f"/api/prototypes/{b1['id']}/issues", headers=eng, json={"title": "x", "bom_path": "9"}).status_code == 422
    assert client.post(f"/api/prototypes/{b1['id']}/issues", headers=eng, json={"title": "x", "severity": "D"}).status_code == 422
    i1 = ok(client.post(f"/api/prototypes/{b1['id']}/issues", headers=eng, json={
        "title": "軸套與軸承座干涉", "description": "組裝時軸套外徑頂到軸承座", "category": "interference", "severity": "A",
        "bom_path": "1.2", "assignee_id": u2["id"], "due_date": "2027-03-01"}), 201)
    year = prototypes.today().year
    assert i1["number"] == f"PI-{year}-0001" and i1["document"]["id"] == d["bush"]["id"] and i1["document_version_label"] == "00"
    assert i1["status"] == "open" and i1["assignee"]["username"] == "eng2"
    assert any("指派給你" in t for t in notes(client, eng2))
    i2 = ok(client.post(f"/api/prototypes/{b1['id']}/issues", headers=eng, json={
        "title": "底板噪音", "category": "noise", "severity": "C", "document_id": d["plate"]["id"]}), 201)
    assert i2["number"] == f"PI-{year}-0002" and i2["bom_path"] == "" and i2["document"]["id"] == d["plate"]["id"]

    # 狀態流程的必填檢查
    st = lambda i, s, reason="", h=eng: client.post(f"/api/prototypes/issues/{i['id']}/status", headers=h, json={"status": s, "reason": reason})  # noqa: E731
    assert st(i1, "verifying").status_code == 422
    assert st(i1, "closed").status_code == 422
    assert st(i2, "rejected").status_code == 422
    assert ok(st(i2, "rejected", "噪音在規格內，不處理"))["status"] == "rejected"
    ok(client.patch(f"/api/prototypes/issues/{i1['id']}", headers=eng2, json={
        "root_cause": "軸套外徑公差與軸承座孔重疊", "countermeasure": "軸套外徑改 Ø34.9，軸承座孔改 H7", "countermeasure_type": "design"}))

    # 轉 ECR
    r = ok(client.post(f"/api/prototypes/issues/{i1['id']}/ecr", headers=eng2), 201)
    assert r["issue"]["status"] == "countermeasure" and r["issue"]["ecr"]["number"] == r["ecr"]["number"]
    ecr = ok(client.get(f"/api/changes/ecr/{r['ecr']['id']}", headers=eng))
    assert [x["id"] for x in ecr["documents"]] == [d["bush"]["id"]] and ecr["priority"] == "high"
    assert "試作問題" in ecr["reason"] and "1.2" in ecr["reason"] and ecr["prototype_issues"][0]["number"] == i1["number"]
    assert client.post(f"/api/prototypes/issues/{i1['id']}/ecr", headers=eng2).status_code == 409
    assert ok(st(i1, "verifying"))["status"] == "verifying"

    # 下一台樣機帶入待驗證問題
    b2 = ok(client.post("/api/prototypes", headers=eng, json={"code": "PT-02", "top_document_id": d["top"]["id"], "carry_over": True}), 201)
    assert b2["seq"] == 2 and b2["to_verify"] == 1
    got = ok(client.get("/api/prototypes/issues", headers=eng, params={"verify_build_id": b2["id"]}))
    assert [x["id"] for x in got] == [i1["id"]] and got[0]["verify_build"]["code"] == "PT-02"

    # 驗證 NG 退回對策中，再驗證 OK 結案
    v = ok(client.post(f"/api/prototypes/issues/{i1['id']}/verify", headers=eng, json={"result": "ng", "note": "仍有輕微接觸"}))
    assert v["status"] == "countermeasure" and v["verify_result"] == "ng"
    assert client.post(f"/api/prototypes/issues/{i1['id']}/verify", headers=eng, json={"result": "maybe"}).status_code == 422
    v = ok(client.post(f"/api/prototypes/issues/{i1['id']}/verify", headers=eng, json={"result": "ok", "note": "PT-02 組裝順利"}))
    assert v["status"] == "closed" and v["closed_at"] and v["verified_by"]["username"] == "eng"
    kinds = [c["kind"] for c in v["comments"]]
    assert kinds.count("verify") == 2 and "ecr" in kinds
    assert any("驗證" in t for t in notes(client, eng2))
    assert client.post(f"/api/prototypes/issues/{i1['id']}/verify", headers=eng, json={"result": "ok"}).status_code == 409

    # 留言、照片
    assert client.post(f"/api/prototypes/issues/{i1['id']}/comments", headers=viewer, json={"body": "x"}).status_code == 403
    ok(client.post(f"/api/prototypes/issues/{i1['id']}/comments", headers=eng2, json={"body": "已確認"}))
    r = client.post(f"/api/prototypes/issues/{i1['id']}/photos", headers=eng, files=[("photos", ("a.jpg", jpeg())), ("photos", ("b.jpg", jpeg()))])
    photos = ok(r)["photos"]
    assert len(photos) == 2
    img = client.get(f"/api/prototypes/issues/{i1['id']}/photos/{photos[0]['id']}", headers=viewer)
    assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"
    assert client.post(f"/api/prototypes/issues/{i1['id']}/photos", headers=eng, files=[("photos", ("x.jpg", b"nope"))]).status_code == 422
    ok(client.delete(f"/api/prototypes/issues/{i1['id']}/photos/{photos[0]['id']}", headers=eng), 204)
    assert ok(client.get(f"/api/prototypes/issues/{i1['id']}", headers=viewer))["photo_count"] == 1

    # 文件頁：子件的問題也列在組立
    unit_issues = ok(client.get(f"/api/documents/{d['unit']['id']}/prototype-issues", headers=viewer))
    assert [(x["number"], x["via"]) for x in unit_issues] == [(i1["number"], "子件")]
    assert [x["via"] for x in ok(client.get(f"/api/documents/{d['bush']['id']}/prototype-issues", headers=viewer))] == [""]

    # 試作不能刪除（有問題）；BOM 改了顯示差異，可重新凍結
    assert client.delete(f"/api/prototypes/{b1['id']}", headers=eng).status_code == 409
    ok(put_bom(client, eng, d["unit"]["id"], [{"find_no": "1", "child_document_id": d["shaft"]["id"], "quantity": 1}]))
    assert ok(client.get(f"/api/prototypes/{b2['id']}", headers=eng))["bom_changed"] == 1
    assert ok(client.post(f"/api/prototypes/{b2['id']}/freeze", headers=eng))["bom_changed"] == 0
    b3 = ok(client.post("/api/prototypes", headers=eng, json={"code": "PT-99"}), 201)
    ok(client.delete(f"/api/prototypes/{b3['id']}", headers=eng), 204)

    acts = {a["action"] for a in ok(client.get("/api/audit", headers=admin, params={"limit": 100}))["items"]}
    assert {"prototype_build_create", "prototype_issue_create", "prototype_issue_status", "prototype_issue_ecr",
            "prototype_issue_verify", "prototype_build_delete", "prototype_build_freeze"} <= acts


def test_reminders_stats_and_export(client, admin, make_user):
    eng = make_user("eng")
    d = machine(client, eng)
    me = next(u for u in ok(client.get("/api/users", headers=admin)) if u["username"] == "eng")
    b1 = ok(client.post("/api/prototypes", headers=eng, json={"code": "PT-01", "top_document_id": d["top"]["id"]}), 201)
    t = prototypes.today()
    rows = [("干涉一", "interference", "A", "1.1", t - timedelta(days=2)), ("干涉二", "interference", "B", "1.1", t),
            ("功能", "function", "B", "2", None), ("外觀", "appearance", "C", "", None)]
    made = []
    for title, cat, sev, path, due in rows:
        made.append(ok(client.post(f"/api/prototypes/{b1['id']}/issues", headers=admin, json={
            "title": title, "category": cat, "severity": sev, "bom_path": path, "assignee_id": me["id"],
            "due_date": due.isoformat() if due else None}), 201))
    ok(client.patch(f"/api/prototypes/issues/{made[2]['id']}", headers=eng, json={"countermeasure": "改加工順序", "countermeasure_type": "process"}))
    ok(client.post(f"/api/prototypes/issues/{made[2]['id']}/status", headers=eng, json={"status": "verifying"}))
    ok(client.post(f"/api/prototypes/issues/{made[2]['id']}/verify", headers=eng, json={"result": "ok"}))

    with SessionLocal() as db:
        r = prototypes.send_reminders(db, t)
        db.commit()
        assert r == {"proto_due": 1, "proto_overdue": 1}
        assert prototypes.send_reminders(db, t) == {"proto_due": 0, "proto_overdue": 0}
    titles = notes(client, eng)
    assert any("逾期 2 天" in x for x in titles) and any("今天到期" in x for x in titles)
    assert ok(client.get("/api/prototypes/issues", headers=eng, params={"status": "active"}))[0]["overdue"] in (True, False)

    s = ok(client.get("/api/prototypes/stats", headers=eng))
    assert s["total"] == 4 and s["open"] == 3 and s["closed_rate"] == 25
    assert s["builds"][0]["by_severity"] == {"A": 1, "B": 2, "C": 1}
    assert s["by_category"][0] == {"category": "interference", "label": "干涉", "count": 2}
    assert s["curve"][-1]["found"] == 4 and s["curve"][-1]["closed"] == 1 and s["curve"][-1]["open"] == 3
    assert s["top_parts"][0]["number"] == "RSH320AC0000" and s["top_parts"][0]["count"] == 2
    assert s["owners"][0]["name"] == "Eng" and s["owners"][0]["open"] == 3 and s["owners"][0]["overdue"] == 1
    lst = ok(client.get("/api/prototypes", headers=eng))
    assert lst[0]["counts"]["total"] == 4 and lst[0]["counts"]["open_by_severity"] == {"A": 1, "B": 1, "C": 1}
    assert [x["title"] for x in ok(client.get("/api/prototypes/issues", headers=eng, params={"severity": "A"}))] == ["干涉一"]
    assert len(ok(client.get("/api/prototypes/issues", headers=eng, params={"q": "干涉"}))) == 2

    r = client.get("/api/prototypes/issues.xlsx", headers=eng, params={"build_id": b1["id"]})
    assert r.status_code == 200
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["試作問題", "各次試作", "收斂", "問題最多的零件"]
    ws = wb["試作問題"]
    assert ws["A1"].value == "編號" and ws["C2"].value == "干涉一" and ws["H2"].value == "RSH320AC0000"
    assert ws.max_row == 5

    # 已結束的試作不能新增問題
    ok(client.patch(f"/api/prototypes/{b1['id']}", headers=eng, json={"status": "closed", "finish_date": date.today().isoformat()}))
    assert client.post(f"/api/prototypes/{b1['id']}/issues", headers=eng, json={"title": "x"}).status_code == 409


def test_migration_downgrade(client, admin):
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    ok(client.post("/api/prototypes", headers=admin, json={"code": "PT-01"}), 201)
    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0043")
    assert "prototype_issues" not in inspect(engine).get_table_names()
    command.upgrade(cfg, "head")
    assert "prototype_builds" in inspect(engine).get_table_names()

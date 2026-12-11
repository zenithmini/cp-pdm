"""P21：圖號申請與預約。"""

import io
from datetime import timedelta

from openpyxl import load_workbook

from app.db import SessionLocal
from app.models import NumberReservation, utcnow
from tests.p3_helpers import upload
from tests.test_deliverables import add, project

RULE = {
    "name": "整機零件",
    "doc_types": ["model_3d", "drawing_2d"],
    "segments": [
        {"type": "text", "value": "RSH320"},
        {"type": "select", "label": "部位", "options": [{"value": "AB", "label": "主體"}, {"value": "AC", "label": "蓋板"}]},
        {"type": "seq", "width": 2, "start": 0},
    ],
}


def make_rule(client, admin, **over):
    r = client.post("/api/number-rules", headers=admin, json={**RULE, **over})
    assert r.status_code == 201, r.text
    return r.json()


def reserve(client, headers, rule, part="AB", count=1, **extra):
    return client.post(
        "/api/numbers/reserve", headers=headers, json={"rule_id": rule["id"], "values": [None, part, None], "count": count, **extra}
    )


def numbers(r):
    assert r.status_code == 201, r.text
    return [x["number"] for x in r.json()]


def notes(client, headers):
    return client.get("/api/notifications", headers=headers).json()["items"]


def set_expiry(number, delta):
    with SessionLocal() as db:
        for r in db.query(NumberReservation).filter_by(number=number, status="reserved"):
            r.expires_at = utcnow() + delta
        db.commit()


def test_rule_validation_and_preview(client, admin, make_user):
    eng = make_user("eng1")
    bad = [
        {"segments": [{"type": "text", "value": "A"}]},
        {"segments": [{"type": "seq", "width": 2}, {"type": "seq", "width": 2}]},
        {"segments": [{"type": "select", "options": []}, {"type": "seq", "width": 2}]},
        {"segments": [{"type": "text", "value": "A B"}, {"type": "seq", "width": 2}]},
        {"segments": [{"type": "seq", "width": 2, "start": 100}]},
    ]
    for b in bad:
        assert client.post("/api/number-rules", headers=admin, json={**RULE, **b}).status_code == 422, b
    assert client.post("/api/number-rules", headers=eng, json=RULE).status_code == 403
    rule = make_rule(client, admin)
    assert rule["example"] == "RSH320AB00" and rule["issued"] == 0
    assert client.post("/api/number-rules", headers=admin, json=RULE).status_code == 409  # 同名
    r = client.post(f"/api/number-rules/{rule['id']}/preview", headers=eng, json={"values": [None, "AC", None], "count": 3})
    assert r.json()["numbers"] == ["RSH320AC00", "RSH320AC01", "RSH320AC02"]
    assert client.post(f"/api/number-rules/{rule['id']}/preview", headers=eng, json={"values": [None, "ZZ", None]}).status_code == 422
    # 預覽不佔號
    assert numbers(reserve(client, eng, rule, "AC")) == ["RSH320AC00"]
    # 發出號碼後不能改結構、不能刪選項，但可以新增選項與改名
    seg = [dict(s) for s in RULE["segments"]]
    seg[2] = {"type": "seq", "width": 3, "start": 0}
    assert client.put(f"/api/number-rules/{rule['id']}", headers=admin, json={**RULE, "segments": seg}).status_code == 409
    seg = [dict(s) for s in RULE["segments"]]
    seg[1] = {**seg[1], "options": [{"value": "AB", "label": "主體"}]}
    assert client.put(f"/api/number-rules/{rule['id']}", headers=admin, json={**RULE, "segments": seg}).status_code == 409
    seg[1] = {**seg[1], "options": RULE["segments"][1]["options"] + [{"value": "AD", "label": "底座"}]}
    r = client.put(f"/api/number-rules/{rule['id']}", headers=admin, json={**RULE, "name": "整機零件（新）", "segments": seg})
    assert r.status_code == 200, r.text
    assert r.json()["issued"] == 1 and r.json()["counters"][0]["next"] == "RSH320AC01"


def test_reserve_sequence_skip_and_exhaust(client, admin, make_user):
    eng = make_user("eng1")
    viewer = make_user("view1", "viewer")
    # 規則建立前就存在的舊圖號：申請時要跳過
    upload(client, admin, "RSH320AC0100", "舊蓋板", "drawing_2d")
    rule = make_rule(client, admin)
    assert numbers(reserve(client, eng, rule, "AB", 3)) == ["RSH320AB00", "RSH320AB01", "RSH320AB02"]
    assert numbers(reserve(client, eng, rule, "AC", 2)) == ["RSH320AC00", "RSH320AC02"]
    assert numbers(reserve(client, eng, rule, "AB")) == ["RSH320AB03"]
    assert reserve(client, viewer, rule).status_code == 403
    assert reserve(client, eng, rule, count=51).status_code == 422
    small = make_rule(client, admin, name="小規則", segments=[{"type": "text", "value": "Z"}, {"type": "seq", "width": 1, "start": 8}])
    r = client.post("/api/numbers/reserve", headers=eng, json={"rule_id": small["id"], "values": [None, None], "count": 2})
    assert numbers(r) == ["Z8", "Z9"]
    r = client.post("/api/numbers/reserve", headers=eng, json={"rule_id": small["id"], "values": [None, None]})
    assert r.status_code == 409 and "用完" in r.json()["detail"]
    lst = client.get("/api/numbers", headers=eng, params={"mine": True}).json()
    assert lst["total"] == 8 and lst["items"][0]["display_status"] == "reserved"


def test_upload_claims_numbers(client, admin, make_user):
    eng = make_user("eng1")
    eng2 = make_user("eng2")
    rule = make_rule(client, admin)
    assert numbers(reserve(client, eng, rule, "AB")) == ["RSH320AB00"]
    chk = client.get("/api/numbers/check", headers=eng2, params={"number": "RSH320AB0000", "doc_type": "drawing_2d"}).json()
    assert chk["status"] == "reserved_other" and not chk["ok"] and "Eng1" in chk["message"]
    r = client.post("/api/documents", headers=eng2, data={"title": "主殼", "doc_type": "drawing_2d", "doc_number": "RSH320AB0000"},
                    files={"file": ("a.pdf", b"x")})
    assert r.status_code == 409 and "預約" in r.json()["detail"]
    avail = client.get("/api/numbers/mine-available", headers=eng, params={"doc_type": "model_3d"}).json()
    assert [x["number"] for x in avail["items"]] == ["RSH320AB00"] and avail["revision_start"] == "00"
    doc = upload(client, eng, "RSH320AB0000", "主殼", "model_3d")
    item = client.get("/api/numbers", headers=eng, params={"q": "RSH320AB00"}).json()["items"][0]
    assert item["status"] == "used" and item["used_document"]["id"] == doc["id"]
    # 同號的 2D 圖可以由別人建立（同一料號）
    upload(client, eng2, "RSH320AB0000", "主殼", "drawing_2d")
    # 沒預約、符合規則：登記為已使用，計數器往後推
    upload(client, eng2, "RSH320AB0700", "支架", "drawing_2d")
    rows = client.get("/api/numbers", headers=admin, params={"q": "RSH320AB07"}).json()["items"]
    assert rows[0]["status"] == "used" and rows[0]["rule"]["name"] == "整機零件" and rows[0]["seq"] == 7
    assert numbers(reserve(client, eng, rule, "AB")) == ["RSH320AB08"]
    # 不符合規則的號碼也登記
    upload(client, eng2, "XYZ12300", "其他", "drawing_2d")
    assert client.get("/api/numbers", headers=admin, params={"q": "XYZ123"}).json()["items"][0]["rule"] is None
    # 必須先申請
    assert client.put("/api/numbering/settings", headers=eng, json={"require_reservation": True}).status_code == 403
    r = client.put("/api/numbering/settings", headers=admin, json={"require_reservation": True, "reserve_days": 30})
    assert r.json() == {"require_reservation": True, "reserve_days": 30, "remind_days_before": 14}
    chk = client.get("/api/numbers/check", headers=eng, params={"number": "RSH320AB2000", "doc_type": "drawing_2d"}).json()
    assert chk["status"] == "required"
    r = client.post("/api/documents", headers=eng, data={"title": "x", "doc_type": "drawing_2d", "doc_number": "RSH320AB2000"},
                    files={"file": ("a.pdf", b"x")})
    assert r.status_code == 422 and "先申請" in r.json()["detail"]
    upload(client, eng, "STD-001", "規範", "standard")  # 規範不受限制
    upload(client, admin, "RSH320AB2000", "舊圖", "drawing_2d")  # 管理員不受限制
    upload(client, eng, "RSH320AB0800", "新件", "drawing_2d")  # 用自己預約的號碼
    chk = client.get("/api/numbers/check", headers=eng, params={"number": "RSH320AB0000", "doc_type": "drawing_2d"}).json()
    assert chk["status"] == "exists"


def test_lifecycle_expiry_and_admin(client, admin, make_user):
    eng = make_user("eng1")
    eng2 = make_user("eng2")
    rule = make_rule(client, admin)
    ids = {x["number"]: x["id"] for x in reserve(client, eng, rule, "AB", 4).json()}
    a, b, c, d = (ids[f"RSH320AB0{i}"] for i in range(4))
    # 延長一次
    r = client.post(f"/api/numbers/{a}/extend", headers=eng)
    assert r.status_code == 200 and r.json()["extend_count"] == 1 and not r.json()["can_extend"]
    assert client.post(f"/api/numbers/{a}/extend", headers=eng).status_code == 409
    # 作廢：別人不行；作廢的號碼不再發出，也不能上傳
    assert client.post(f"/api/numbers/{b}/void", headers=eng2).status_code == 403
    assert client.post(f"/api/numbers/{b}/void", headers=eng, json={"note": "不需要"}).json()["status"] == "void"
    r = client.post("/api/documents", headers=eng, data={"title": "x", "doc_type": "drawing_2d", "doc_number": "RSH320AB0100"},
                    files={"file": ("a.pdf", b"x")})
    assert r.status_code == 409 and "作廢" in r.json()["detail"]
    # 過期：狀態仍是預約，預約人不能自己延長，只有管理員能處理
    set_expiry("RSH320AB02", timedelta(days=-1))
    set_expiry("RSH320AB03", timedelta(days=-1))
    exp = client.get("/api/numbers", headers=admin, params={"expired": True}).json()
    assert {x["number"] for x in exp["items"]} == {"RSH320AB02", "RSH320AB03"}
    assert all(x["status"] == "reserved" and x["display_status"] == "expired" and x["can_admin"] for x in exp["items"])
    assert client.post(f"/api/numbers/{c}/extend", headers=eng).status_code == 409
    assert client.post(f"/api/numbers/{c}/reassign", headers=eng, json={"user_id": 1}).status_code == 403
    assert client.post(f"/api/numbers/{c}/release", headers=eng).status_code == 403
    eng2_id = next(u["id"] for u in client.get("/api/users", headers=admin).json() if u["username"] == "eng2")
    r = client.post(f"/api/numbers/{c}/reassign", headers=admin, json={"user_id": eng2_id, "note": "接手"})
    assert r.status_code == 200 and r.json()["reserved_by"]["username"] == "eng2" and r.json()["display_status"] == "reserved"
    assert any("轉移" in n["title"] for n in notes(client, eng)) and any("取得" in n["title"] for n in notes(client, eng2))
    r = client.post(f"/api/numbers/{d}/release", headers=admin, json={"note": "專案取消"})
    assert r.json()["status"] == "released"
    assert any("釋出" in n["title"] for n in notes(client, eng))
    r = client.post(f"/api/numbers/{a}/extend", headers=admin, json={"days": 10})
    assert r.status_code == 200
    # 釋出的號碼優先再發出；作廢的不會
    assert numbers(reserve(client, eng2, rule, "AB", 2)) == ["RSH320AB03", "RSH320AB04"]
    assert client.post(f"/api/numbers/{d}/release", headers=admin).status_code == 409


def test_reminders_and_dashboard(client, admin, make_user):
    from app.services import numbering

    eng = make_user("eng1")
    rule = make_rule(client, admin)
    reserve(client, eng, rule, "AB", 2)
    set_expiry("RSH320AB00", timedelta(days=5))
    assert client.get("/api/dashboard/me", headers=eng).json()["counts"]["numbers_expiring"] == 1
    with SessionLocal() as db:
        assert numbering.send_reminders(db) == {"numbers_soon": 1, "numbers_expired": 0}
        db.commit()
        assert numbering.send_reminders(db) == {"numbers_soon": 0, "numbers_expired": 0}
        db.commit()
    assert any("即將到期" in n["title"] and "RSH320AB00" in n["body"] for n in notes(client, eng))
    set_expiry("RSH320AB00", timedelta(days=-1))
    r = client.post("/api/system/deliverable-reminders", headers=admin)
    assert r.json()["numbers_expired"] == 1, r.text
    assert client.post("/api/system/deliverable-reminders", headers=admin).json()["numbers_expired"] == 0
    assert any("已過期" in n["title"] for n in notes(client, eng))
    assert any("已過期" in n["title"] and "eng1" in n["body"].lower() for n in notes(client, admin))


def test_deliverable_and_export(client, admin, make_user):
    eng = make_user("eng1")
    rule = make_rule(client, admin)
    p = project(client, admin)
    d = add(client, admin, p["id"], doc_type="drawing_2d", title="底座").json()
    r = reserve(client, eng, rule, "AC", deliverable_id=d["id"])
    assert numbers(r) == ["RSH320AC00"] and r.json()[0]["title"] == "底座" and r.json()[0]["project"]["id"] == p["id"]
    lst = client.get(f"/api/projects/{p['id']}/deliverables", headers=eng).json()
    rows = lst["items"] if isinstance(lst, dict) else lst
    assert rows[0]["doc_number"] == "RSH320AC00"
    assert reserve(client, eng, rule, "AC", deliverable_id=d["id"]).status_code == 409
    x = client.get("/api/numbers/export.xlsx", headers=eng)
    assert x.status_code == 200
    ws = load_workbook(io.BytesIO(x.content)).active
    row = list(ws.iter_rows(min_row=2, values_only=True))[0]
    assert row[0] == "RSH320AC00" and row[1] == "已預約" and row[4] == "底座"


def test_migration_downgrade():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0015")
    names = set(inspect(engine).get_table_names())
    assert not names & {"number_rules", "number_counters", "number_reservations"}
    command.upgrade(cfg, "head")
    assert {"number_rules", "number_counters", "number_reservations"} <= set(inspect(engine).get_table_names())

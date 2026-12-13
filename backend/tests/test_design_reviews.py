"""P36：設計審查會議與待辦追蹤。"""

import io
from datetime import date

from openpyxl import load_workbook

from tests.p3_helpers import submit, upload, user_id


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json()


def notes(client, headers):
    n = ok(client.get("/api/notifications", headers=headers))
    return n["items"] if isinstance(n, dict) else n


def setup(client, admin, make_user):
    eng = make_user("eng")
    lead = make_user("lead")
    co = make_user("co")
    viewer = make_user("view", role="viewer")
    ids = {u: user_id(client, admin, u) for u in ("eng", "lead", "co")}
    p = ok(client.post("/api/projects", headers=admin, json={"code": "PRJ-01", "name": "輸送機"}), 201)
    shaft = upload(client, eng, "RSH320AB0000", "傳動軸", "model_3d", project_id=p["id"])
    asm = upload(client, eng, "RSH320AA0000", "輸送機組立", "drawing_2d", project_id=p["id"])
    return eng, lead, co, viewer, ids, p, shaft, asm


def new_review(client, eng, ids, p, docs, **kw):
    body = {"title": "輸送機 DR2 細部設計審查", "stage": "dr2", "project_id": p["id"], "location": "二樓會議室",
            "attendee_ids": [ids["lead"], ids["co"]], "document_ids": [d["id"] for d in docs], **kw}
    return ok(client.post("/api/design-reviews", headers=eng, json=body), 201)


def test_review_crud_and_notify(client, admin, make_user):
    eng, lead, co, viewer, ids, p, shaft, asm = setup(client, admin, make_user)
    body = {"title": "x", "stage": "dr2"}
    assert client.post("/api/design-reviews", headers=viewer, json=body).status_code == 403
    assert client.post("/api/design-reviews", headers=eng, json={"title": " "}).status_code == 422

    r = new_review(client, eng, ids, p, [shaft, asm])
    assert r["number"] == f"DR-{r['id']:05d}" and r["status"] == "planned" and r["chair"]["display_name"] == "Eng"
    assert [d["reviewed_revision"] for d in r["documents"]] == ["00", "00"] and r["documents"][0]["revised"] is False
    assert {u["display_name"] for u in r["attendees"]} == {"Lead", "Co"} and r["can_manage"] is True
    assert any("設計審查會議" in n["title"] for n in notes(client, lead))

    # 只有主持人、建立人、管理員可以改；檢視者可以看
    assert ok(client.get(f"/api/design-reviews/{r['id']}", headers=viewer))["can_manage"] is False
    assert client.put(f"/api/design-reviews/{r['id']}", headers=lead, json={"location": "x"}).status_code == 403
    # 開會前沒日期不能改成 held
    assert client.post(f"/api/design-reviews/{r['id']}/status", headers=eng, json={"status": "held"}).status_code == 422
    before = len(notes(client, co))
    r = ok(client.put(f"/api/design-reviews/{r['id']}", headers=eng, json={"held_on": "2026-12-10"}))
    assert len(notes(client, co)) == before + 1  # 排定日期時再通知一次
    r = ok(client.post(f"/api/design-reviews/{r['id']}/status", headers=eng, json={"status": "held"}))
    r = ok(client.put(f"/api/design-reviews/{r['id']}", headers=eng, json={"minutes": "軸承座剛性不足", "conclusion": "conditional"}))
    assert r["status"] == "held" and r["conclusion"] == "conditional"

    # 文件改版後標「已改版」
    client.post(f"/api/documents/{shaft['id']}/release", headers=admin)
    ok(client.post(f"/api/documents/{shaft['id']}/revise", headers=admin, json={"comment": "加厚"}))
    r = ok(client.get(f"/api/design-reviews/{r['id']}", headers=eng))
    d = next(x for x in r["documents"] if x["id"] == shaft["id"])
    assert d["reviewed_revision"] == "00" and d["revision"] == "01" and d["revised"] is True

    # 清單與篩選
    other = ok(client.post("/api/design-reviews", headers=lead, json={"title": "減速機構想", "stage": "dr0"}), 201)
    lst = ok(client.get("/api/design-reviews", headers=viewer))
    assert {x["number"] for x in lst["items"]} == {r["number"], other["number"]} and lst["stages"]["dr0"] == "DR0 構想審查"
    assert [x["id"] for x in ok(client.get("/api/design-reviews", headers=eng, params={"stage": "dr0"}))["items"]] == [other["id"]]
    assert [x["id"] for x in ok(client.get("/api/design-reviews", headers=eng, params={"q": "軸承座"}))["items"]] == [r["id"]]
    assert [x["id"] for x in ok(client.get("/api/design-reviews", headers=co, params={"mine": True}))["items"]] == [r["id"]]

    # 刪除：非管理員只能刪預定、沒待辦的會議
    assert client.delete(f"/api/design-reviews/{r['id']}", headers=eng).status_code == 409
    assert client.delete(f"/api/design-reviews/{other['id']}", headers=eng).status_code == 409  # 不是主持人
    assert client.delete(f"/api/design-reviews/{other['id']}", headers=lead).status_code == 204
    assert client.get(f"/api/design-reviews/{other['id']}", headers=lead).status_code == 404
    logs = ok(client.get("/api/audit", headers=admin, params={"action": "dr_delete"}))
    assert (logs["items"] if isinstance(logs, dict) else logs)


def test_actions_flow_and_close_meeting(client, admin, make_user):
    eng, lead, co, viewer, ids, p, shaft, asm = setup(client, admin, make_user)
    r = new_review(client, eng, ids, p, [shaft, asm], held_on="2026-12-10")
    url = f"/api/design-reviews/{r['id']}/actions"
    assert client.post(url, headers=lead, json={"title": "x"}).status_code == 403
    assert client.post(url, headers=eng, json={"title": ""}).status_code == 422
    a1 = ok(client.post(url, headers=eng, json={"title": "軸承座加厚至 12 mm", "owner_id": ids["lead"], "due_date": "2026-12-20",
                                               "severity": "important", "document_id": shaft["id"]}), 201)
    a2 = ok(client.post(url, headers=eng, json={"title": "確認 O 型環溝槽尺寸", "owner_id": ids["eng"]}), 201)
    assert a1["label"] == f"{r['number']}-1" and a2["seq"] == 2 and a1["document"]["full_number"] == "RSH320AB0000"
    n = [x for x in notes(client, lead) if "設計審查待辦" in x["title"]]
    assert n and "軸承座加厚" in n[0]["body"] and n[0]["link"] == f"/design-reviews/{r['id']}"

    # 換負責人時通知新負責人
    ok(client.put(f"/api/dr-actions/{a2['id']}", headers=eng, json={"owner_id": ids["co"]}))
    assert any(f"{r['number']}-2" in x["title"] for x in notes(client, co))
    ok(client.put(f"/api/dr-actions/{a2['id']}", headers=eng, json={"owner_id": ids["eng"]}))

    # 結案權限與處理說明
    assert client.post(f"/api/dr-actions/{a1['id']}/close", headers=co, json={"resolution": "x"}).status_code == 403
    assert client.post(f"/api/dr-actions/{a1['id']}/close", headers=lead, json={"resolution": " "}).status_code == 422
    # 會議有未結待辦不能結案
    res = client.post(f"/api/design-reviews/{r['id']}/status", headers=eng, json={"status": "closed"})
    assert res.status_code == 409 and f"{r['number']}-1" in res.json()["detail"]
    c = ok(client.post(f"/api/dr-actions/{a1['id']}/close", headers=lead, json={"resolution": "已改 12 mm，見 01 版"}))
    assert c["status"] == "done" and c["closed_by"]["display_name"] == "Lead" and c["can_close"] is True
    assert any("待辦已完成" in x["title"] for x in notes(client, eng))
    assert client.put(f"/api/dr-actions/{a1['id']}", headers=eng, json={"title": "y"}).status_code == 409
    ok(client.post(f"/api/dr-actions/{a1['id']}/reopen", headers=lead))
    ok(client.post(f"/api/dr-actions/{a1['id']}/close", headers=lead, json={"resolution": "已改 12 mm"}))
    ok(client.post(f"/api/dr-actions/{a2['id']}/close", headers=eng, json={"status": "cancelled", "resolution": "沿用標準溝槽"}))

    r = ok(client.post(f"/api/design-reviews/{r['id']}/status", headers=eng, json={"status": "closed"}))
    assert r["status"] == "closed" and r["open_actions"] == 0 and [a["status"] for a in r["actions"]] == ["done", "cancelled"]
    # 結案後不能改、不能加待辦、待辦不能重開
    assert client.put(f"/api/design-reviews/{r['id']}", headers=eng, json={"location": "x"}).status_code == 409
    assert client.post(url, headers=eng, json={"title": "x"}).status_code == 409
    assert client.post(f"/api/dr-actions/{a1['id']}/reopen", headers=lead).status_code == 409
    r = ok(client.post(f"/api/design-reviews/{r['id']}/status", headers=eng, json={"status": "held"}))
    assert r["status"] == "held"

    # 轉設計經驗草稿
    d = ok(client.get("/api/lessons/draft", headers=lead, params={"source_type": "design_review", "source_id": a1["id"]}))
    assert d["title"] == "軸承座加厚至 12 mm" and d["recommendation"] == "已改 12 mm"
    assert d["source_label"] == f"{r['number']}-1" and shaft["id"] in d["document_ids"]
    lesson = ok(client.post("/api/lessons", headers=lead, json={**d, "category": "design"}), 201)
    assert lesson["source"]["type"] == "design_review" and lesson["source"]["link"] == f"/design-reviews/{r['id']}"


def test_submit_check_modes(client, admin, make_user):
    eng, lead, co, viewer, ids, p, shaft, asm = setup(client, admin, make_user)
    gear = upload(client, eng, "RSH320AC0000", "齒輪", "model_3d")
    r = new_review(client, eng, ids, p, [shaft, asm])
    url = f"/api/design-reviews/{r['id']}/actions"
    a1 = ok(client.post(url, headers=eng, json={"title": "軸承座加厚", "owner_id": ids["lead"], "document_id": shaft["id"]}), 201)
    a2 = ok(client.post(url, headers=eng, json={"title": "整體重量確認", "owner_id": ids["eng"]}), 201)

    pre = ok(client.get("/api/design-reviews/precheck", headers=eng, params={"document_ids": [shaft["id"]]}))
    assert pre["on_submit"] == "warn" and pre["blocked"] is False
    assert {x["label"] for x in pre["items"]} == {a1["label"], a2["label"]}
    # 沒指定文件的待辦以會議審查文件判定；組立圖只受 a2 影響；齒輪不在會議中
    pre = ok(client.get("/api/design-reviews/precheck", headers=eng, params={"document_ids": [asm["id"]]}))
    assert [x["label"] for x in pre["items"]] == [a2["label"]] and pre["items"][0]["for_document"]["id"] == asm["id"]
    assert ok(client.get("/api/design-reviews/precheck", headers=eng, params={"document_ids": [gear["id"]]}))["items"] == []

    ok(submit(client, eng, asm["id"]), 201)  # warn：放行
    assert client.put("/api/design-reviews/settings", headers=eng, json={"on_submit": "block"}).status_code == 403
    assert client.put("/api/design-reviews/settings", headers=admin, json={"on_submit": "stop"}).status_code == 422
    cfg = ok(client.put("/api/design-reviews/settings", headers=admin, json={"on_submit": "block", "remind_days": 2}))
    assert cfg == {"enabled": True, "on_submit": "block", "remind_days": 2}
    assert ok(client.get("/api/design-reviews/settings", headers=admin))["on_submit"] == "block"
    res = submit(client, eng, shaft["id"])
    assert res.status_code == 422 and "設計審查待辦未結案" in res.json()["detail"] and "2 項" in res.json()["detail"]
    ok(submit(client, eng, gear["id"]), 201)

    ok(client.put("/api/design-reviews/settings", headers=admin, json={"on_submit": "off"}))
    assert ok(client.get("/api/design-reviews/precheck", headers=eng, params={"document_ids": [shaft["id"]]}))["items"] == []

    ok(client.put("/api/design-reviews/settings", headers=admin, json={"on_submit": "block"}))
    ok(client.post(f"/api/dr-actions/{a1['id']}/close", headers=lead, json={"resolution": "已加厚"}))
    ok(client.post(f"/api/dr-actions/{a2['id']}/close", headers=eng, json={"resolution": "12.4 kg，符合"}))
    ok(submit(client, eng, shaft["id"]), 201)

    # 文件頁
    t = ok(client.get(f"/api/documents/{shaft['id']}/design-reviews", headers=viewer))
    assert [x["number"] for x in t["reviews"]] == [r["number"]] and t["reviews"][0]["reviewed_revision"] == "00"
    assert t["open"] == 0 and len(t["actions"]) == 2 and t["config"]["on_submit"] == "block"
    assert ok(client.get(f"/api/documents/{gear['id']}/design-reviews", headers=viewer))["reviews"] == []


def test_reminders(client, admin, make_user):
    from app.db import SessionLocal
    from app.services import design_reviews as dr

    eng, lead, co, viewer, ids, p, shaft, asm = setup(client, admin, make_user)
    r = new_review(client, eng, ids, p, [shaft])
    url = f"/api/design-reviews/{r['id']}/actions"
    ok(client.post(url, headers=eng, json={"title": "軸承座加厚", "owner_id": ids["lead"], "due_date": "2026-12-20"}), 201)
    ok(client.post(url, headers=eng, json={"title": "沒期限", "owner_id": ids["co"]}), 201)

    def run(day):
        with SessionLocal() as db:
            stats = dr.send_reminders(db, day)
            db.commit()
        return stats

    assert run(date(2026, 12, 16)) == {"dr_due": 0, "dr_overdue": 0}  # 4 天前還不提醒
    assert run(date(2026, 12, 17)) == {"dr_due": 1, "dr_overdue": 0}
    assert run(date(2026, 12, 17)) == {"dr_due": 0, "dr_overdue": 0}  # 同一天不重複
    hit = [n for n in notes(client, lead) if "3 天後到期" in n["title"]]
    assert hit and hit[0]["link"] == f"/design-reviews/{r['id']}"
    chair_before = len(notes(client, eng))
    assert run(date(2026, 12, 22)) == {"dr_due": 0, "dr_overdue": 1}
    assert any("逾期 2 天" in n["title"] for n in notes(client, lead))
    assert len(notes(client, eng)) == chair_before + 1  # 逾期也通知主持人
    assert notes(client, co) == [] or all("到期" not in n["title"] for n in notes(client, co))

    ok(client.put("/api/design-reviews/settings", headers=admin, json={"enabled": False, "on_submit": "warn", "remind_days": 3}))
    assert run(date(2026, 12, 23)) == {"dr_due": 0, "dr_overdue": 0}
    stats = ok(client.post("/api/system/deliverable-reminders", headers=admin))
    assert "dr_overdue" in stats or "dr_overdue" in str(stats)


def test_action_list_and_exports(client, admin, make_user):
    eng, lead, co, viewer, ids, p, shaft, asm = setup(client, admin, make_user)
    r = new_review(client, eng, ids, p, [shaft, asm], held_on="2026-12-10", minutes="軸承座剛性不足")
    url = f"/api/design-reviews/{r['id']}/actions"
    a1 = ok(client.post(url, headers=eng, json={"title": "軸承座加厚", "owner_id": ids["lead"], "due_date": "2020-01-01"}), 201)
    a2 = ok(client.post(url, headers=eng, json={"title": "O 型環溝槽", "owner_id": ids["eng"], "due_date": "2099-01-01"}), 201)
    a3 = ok(client.post(url, headers=eng, json={"title": "螺栓強度", "owner_id": ids["lead"]}), 201)
    ok(client.post(f"/api/dr-actions/{a3['id']}/close", headers=lead, json={"resolution": "M8 改 M10"}))

    def labels(**params):
        return [x["label"] for x in ok(client.get("/api/dr-actions", headers=lead, params=params))["items"]]

    assert labels() == [a1["label"], a2["label"]]
    assert labels(mine=True) == [a1["label"]]
    assert labels(status="overdue") == [a1["label"]]
    assert labels(status="closed") == [a3["label"]]
    assert len(labels(status="all")) == 3
    assert labels(q="溝槽") == [a2["label"]]
    assert labels(project_id=p["id"] + 99) == []
    item = ok(client.get("/api/dr-actions", headers=lead, params={"status": "overdue"}))["items"][0]
    assert item["overdue_days"] > 0 and item["project"]["code"] == "PRJ-01" and item["can_close"] is True

    wb = load_workbook(io.BytesIO(client.get(f"/api/design-reviews/{r['id']}/export.xlsx", headers=viewer).content))
    assert wb.sheetnames == ["會議紀錄", "審查文件", "待辦"]
    assert wb["審查文件"].max_row == 3 and wb["待辦"].max_row == 4
    wb = load_workbook(io.BytesIO(client.get("/api/dr-actions/export.xlsx", headers=lead, params={"status": "all"}).content))
    assert wb.sheetnames == ["設計審查待辦"] and wb.active.max_row == 4


def test_migration_downgrade(client, admin):
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    ok(client.post("/api/design-reviews", headers=admin, json={"title": "DR"}), 201)
    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0028")
    assert "design_reviews" not in inspect(engine).get_table_names()
    command.upgrade(cfg, "head")
    assert {"design_reviews", "design_review_actions", "design_review_documents", "design_review_attendees"} <= set(inspect(engine).get_table_names())

"""P31：紙本圖發放、改版回收與正本借閱。"""

import io
from datetime import timedelta

import pytest
from openpyxl import load_workbook

from app.services import paper_copies
from tests.pdf_helpers import make_pdf
from tests.test_submittals import uid
from tests.test_transmittals import add, create, new_revision, notifications, recipient, release, upload


@pytest.fixture
def team(client, admin, make_user):
    return {"eng": make_user("eng1"), "eng2": make_user("eng2"), "viewer": make_user("view1", role="viewer"),
            "eng2_id": uid(client, admin, "eng2")}


def register(client, headers, doc, **kw):
    return client.post("/api/paper-copies", headers=headers, json={"document_id": doc["id"], **kw})


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json()


def issue(client, eng, doc, purpose="for_construction", copies=2, name="甲機械"):
    rcp = recipient(client, eng, name)
    t = create(client, eng, purpose=purpose, recipient_id=rcp["id"], subject="製造圖")
    item = ok(add(client, eng, t, doc), 201)["items"][0]
    client.put(f"/api/transmittals/{t['id']}/items/{item['id']}", headers=eng, json={"copies": copies})
    ok(client.post(f"/api/transmittals/{t['id']}/issue", headers=eng))
    return t


def doc_copies(client, headers, doc):
    return client.get(f"/api/documents/{doc['id']}/paper-copies", headers=headers).json()["items"]


def test_manual_register_rules(client, admin, team):
    eng = team["eng"]
    doc = upload(client, eng, "RSH320AB0000")
    assert register(client, eng, doc, holder_name="三廠").status_code == 422  # 未發行
    release(client, admin, doc)
    assert register(client, team["viewer"], doc, holder_name="三廠").status_code == 403
    assert register(client, eng, doc).status_code == 422  # 沒有持有者
    assert register(client, eng, doc, holder_name="三廠", copies=0).status_code == 422
    c = ok(register(client, eng, doc, holder_name="三廠組裝線", copies=3, location="組裝線看板"), 201)
    assert c["number"].startswith("PC-") and c["status"] == "active" and c["revision"] == "00" and c["copies"] == 3
    assert c["document"]["number"] == "RSH320AB0000" and c["responsible"]["name"] == "Eng1"
    m = ok(register(client, eng, doc, kind="master", location="資料室 A-3"), 201)
    assert m["holder_name"] == "資料室" and m["kind"] == "master"
    u = ok(register(client, eng, doc, holder_user_id=team["eng2_id"]), 201)
    assert u["holder_name"] == "Eng2" and u["holder_user"]["id"] == team["eng2_id"]

    # 發行 01 版：00 版的紙本全部待回收；登記 00 版直接是待回收
    new_revision(client, eng, doc, make_pdf(["RSH320AB0001"]))
    release(client, admin, doc)
    rows = doc_copies(client, eng, doc)
    assert {x["status"] for x in rows} == {"recall"} and all(x["recall_reason"] == "superseded" for x in rows)
    assert rows[0]["recall_due"] == str(paper_copies.today() + timedelta(days=14)) and rows[0]["latest_revision"] == "01"
    old = next(v for v in client.get(f"/api/documents/{doc['id']}/versions", headers=eng).json() if v["revision"] == "00")
    late = ok(register(client, eng, doc, holder_name="組裝線發現", version_id=old["id"]), 201)
    assert late["status"] == "recall" and late["revision"] == "00"
    new = ok(register(client, eng, doc, holder_name="三廠組裝線"), 201)
    assert new["status"] == "active" and new["revision"] == "01"
    assert client.get(f"/api/documents/{doc['id']}", headers=eng).json()["paper_recall_count"] == 4
    # 被通知回收的是登記人與內部持有者（發行者自己不通知）
    assert any("請回收舊版紙本" in n["title"] for n in notifications(client, eng))
    assert any("請回收舊版紙本" in n["title"] for n in notifications(client, team["eng2"]))

    # 修改、作廢登記
    r = ok(client.put(f"/api/paper-copies/{new['id']}", headers=eng, json={"location": "二樓", "copies": 2}))
    assert r["location"] == "二樓" and r["copies"] == 2 and r["holder_name"] == "三廠組裝線"
    assert client.post(f"/api/paper-copies/{new['id']}/cancel", headers=eng, json={"reason": ""}).status_code == 422
    assert ok(client.post(f"/api/paper-copies/{new['id']}/cancel", headers=eng, json={"reason": "登記錯"}))["status"] == "cancelled"
    assert client.put(f"/api/paper-copies/{new['id']}", headers=eng, json={"location": "x"}).status_code == 409

    # 作廢文件：剩下使用中的也待回收（這裡已無），再登記也是待回收
    assert client.post(f"/api/documents/{doc['id']}/obsolete", headers=admin).status_code == 200
    again = ok(register(client, eng, doc, holder_name="資料室"), 201)
    assert again["status"] == "recall" and again["recall_reason"] == "obsolete"


def test_from_transmittal_and_recall(client, admin, team):
    eng = team["eng"]
    doc = upload(client, eng, "RSH320AB0000")
    release(client, admin, doc)
    t = issue(client, eng, doc, copies=2)
    rows = doc_copies(client, eng, doc)
    assert len(rows) == 1 and rows[0]["copies"] == 2 and rows[0]["holder_name"] == "甲機械 林經理"
    assert rows[0]["transmittal"]["number"] == t["number"] and rows[0]["kind"] == "issued"
    assert client.get(f"/api/transmittals/{t['id']}", headers=eng).json()["paper_copies"] == {"count": 1, "copies": 2}
    assert client.get("/api/paper-copies", headers=eng, params={"transmittal_id": t["id"]}).json()["total"] == 1

    # 參考用途預設不登記；開啟後會登記
    issue(client, eng, doc, purpose="for_reference", name="乙精密")
    assert len(doc_copies(client, eng, doc)) == 1
    assert client.put("/api/paper-copies/settings", headers=eng, json={}).status_code == 403
    assert client.put("/api/paper-copies/settings", headers=admin, json={"recall_days": 0}).status_code == 422
    ok(client.put("/api/paper-copies/settings", headers=admin, json={"include_reference": True, "recall_days": 10}))
    issue(client, eng, doc, purpose="for_reference", name="丙精密", copies=1)
    assert len(doc_copies(client, eng, doc)) == 2

    # 發圖單作廢：它帶入的紙本待回收
    ok(client.post(f"/api/transmittals/{t['id']}/cancel", headers=eng, json={"reason": "發錯單位"}))
    rows = {x["holder_name"]: x for x in doc_copies(client, eng, doc)}
    assert rows["甲機械 林經理"]["status"] == "recall" and rows["甲機械 林經理"]["recall_reason"] == "transmittal_cancelled"
    assert rows["丙精密 林經理"]["status"] == "active"

    # 新版發行：發圖單的發出人收到回收通知，期限依設定
    new_revision(client, eng, doc, make_pdf(["RSH320AB0001"]))
    release(client, admin, doc)
    rows = {x["holder_name"]: x for x in doc_copies(client, eng, doc)}
    assert rows["丙精密 林經理"]["status"] == "recall" and rows["丙精密 林經理"]["recall_due"] == str(paper_copies.today() + timedelta(days=10))
    assert any("請回收舊版紙本" in n["title"] and "丙精密" in n["body"] for n in notifications(client, eng))

    # 發圖單關閉自動登記
    ok(client.put("/api/paper-copies/settings", headers=admin, json={"from_transmittals": False}))
    issue(client, eng, doc, name="丁機械")
    assert len(doc_copies(client, eng, doc)) == 2


def test_mark_and_bulk(client, admin, team):
    eng = team["eng"]
    doc = upload(client, eng, "RSH320AB0000")
    release(client, admin, doc)
    ids = [ok(register(client, eng, doc, holder_name=f"組裝線{i}"), 201)["id"] for i in range(3)]
    new_revision(client, eng, doc, make_pdf(["RSH320AB0001"]))
    release(client, admin, doc)
    assert client.post(f"/api/paper-copies/{ids[0]}/mark", headers=team["viewer"], json={"status": "returned"}).status_code == 403
    assert client.post(f"/api/paper-copies/{ids[0]}/mark", headers=eng, json={"status": "recall"}).status_code == 422
    r = ok(client.post(f"/api/paper-copies/{ids[0]}/mark", headers=eng, json={"status": "destroyed", "note": "現場銷毀"}))
    assert r["status"] == "destroyed" and r["returned_by"] == "Eng1" and r["return_note"] == "現場銷毀"
    assert client.post(f"/api/paper-copies/{ids[0]}/mark", headers=eng, json={"status": "returned"}).status_code == 409
    # 多筆：其中一筆已結束就整批不處理
    assert client.post("/api/paper-copies/bulk-mark", headers=eng, json={"ids": ids, "status": "returned"}).status_code == 409
    assert client.post("/api/paper-copies/bulk-mark", headers=eng, json={"ids": [], "status": "returned"}).status_code == 422
    assert ok(client.post("/api/paper-copies/bulk-mark", headers=eng, json={"ids": ids[1:], "status": "returned"}))["count"] == 2
    page = client.get("/api/paper-copies", headers=eng).json()
    assert page["counts"]["recall"] == 0 and page["counts"]["closed"] == 3
    assert client.get(f"/api/documents/{doc['id']}", headers=eng).json()["paper_recall_count"] == 0


def test_master_loans(client, admin, team, monkeypatch):
    eng, eng2 = team["eng"], team["eng2"]
    doc = upload(client, eng, "RSH320AB0000")
    release(client, admin, doc)
    issued = ok(register(client, eng, doc, holder_name="組裝線"), 201)
    m = ok(register(client, eng, doc, kind="master", location="A-3"), 201)
    assert client.post(f"/api/paper-copies/{issued['id']}/lend", headers=eng, json={"borrower_name": "x"}).status_code == 422
    assert client.post(f"/api/paper-copies/{m['id']}/lend", headers=eng, json={}).status_code == 422
    past = str(paper_copies.today() - timedelta(days=1))
    assert client.post(f"/api/paper-copies/{m['id']}/lend", headers=eng, json={"borrower_name": "x", "due_on": past}).status_code == 422
    r = ok(client.post(f"/api/paper-copies/{m['id']}/lend", headers=eng, json={"borrower_user_id": team["eng2_id"]}), 201)
    loan = r["loan"]
    assert loan["borrower"] == "Eng2" and loan["due_on"] == str(paper_copies.today() + timedelta(days=7))
    assert any("借閱紙本正本" in n["title"] for n in notifications(client, eng2))
    assert client.post(f"/api/paper-copies/{m['id']}/lend", headers=eng, json={"borrower_name": "y"}).status_code == 409
    dash = client.get("/api/dashboard/me", headers=eng2).json()
    assert dash["counts"]["paper_loans"] == 1 and dash["paper_loans"][0]["role"] == "borrower"
    assert client.get("/api/paper-copies", headers=eng, params={"status": "lent"}).json()["total"] == 1
    # 借出中不能標回收結果或作廢
    assert client.post(f"/api/paper-copies/{m['id']}/mark", headers=eng, json={"status": "returned"}).status_code == 409
    assert client.post(f"/api/paper-copies/{m['id']}/cancel", headers=eng, json={"reason": "x"}).status_code == 409

    # 逾期：提醒借閱人與登記人，三天內不重複；延期後清除
    later = paper_copies.today() + timedelta(days=9)
    monkeypatch.setattr(paper_copies, "today", lambda: later)
    assert client.get(f"/api/paper-copies/{m['id']}", headers=eng).json()["overdue"] == "loan"
    stats = ok(client.post("/api/system/deliverable-reminders", headers=admin))
    assert stats["paper_loan_overdue"] == 1
    assert any("借閱逾期" in n["title"] for n in notifications(client, eng2))
    assert any("借閱逾期" in n["title"] for n in notifications(client, eng))
    assert ok(client.post("/api/system/deliverable-reminders", headers=admin))["paper_loan_overdue"] == 0
    assert client.get("/api/dashboard/me", headers=eng).json()["paper_loans"][0]["role"] == "lender"
    assert client.post(f"/api/paper-loans/{loan['id']}/extend", headers=eng, json={"due_on": str(later - timedelta(days=1))}).status_code == 422
    r = ok(client.post(f"/api/paper-loans/{loan['id']}/extend", headers=eng, json={"due_on": str(later + timedelta(days=3))}))
    assert r["overdue"] == "" and r["loan"]["due_on"] == str(later + timedelta(days=3))
    r = ok(client.post(f"/api/paper-loans/{loan['id']}/return", headers=eng, json={"note": "完好"}))
    assert r["loan"] is None and r["loans"][0]["returned_at"] and r["loans"][0]["received_by"] == "Eng1"
    assert client.post(f"/api/paper-loans/{loan['id']}/return", headers=eng, json={}).status_code == 409

    # 舊版正本（待回收）不能借
    monkeypatch.setattr(paper_copies, "today", lambda: later - timedelta(days=9))
    new_revision(client, eng, doc, make_pdf(["RSH320AB0001"]))
    release(client, admin, doc)
    assert client.post(f"/api/paper-copies/{m['id']}/lend", headers=eng, json={"borrower_name": "y"}).status_code == 409


def test_recall_reminders_dashboard_export(client, admin, team, monkeypatch):
    eng = team["eng"]
    doc = upload(client, eng, "RSH320AB0000", title="主殼")
    release(client, admin, doc)
    issue(client, eng, doc, copies=3)
    ok(register(client, eng, doc, holder_name="三廠", location="組裝線"), 201)
    new_revision(client, eng, doc, make_pdf(["RSH320AB0001"]))
    release(client, admin, doc)
    dash = client.get("/api/dashboard/me", headers=eng).json()
    assert dash["counts"]["paper_recall"] == 2 and len(dash["paper_recall"]) == 2
    assert client.get("/api/dashboard/me", headers=team["eng2"]).json()["counts"]["paper_recall"] == 0

    page = client.get("/api/paper-copies", headers=eng, params={"status": "recall"}).json()
    assert page["total"] == 2 and page["counts"]["recall"] == 2 and page["counts"]["recall_overdue"] == 0
    assert client.get("/api/paper-copies", headers=eng, params={"q": "三廠"}).json()["total"] == 1
    assert client.get("/api/paper-copies", headers=eng, params={"q": "RSH320AB"}).json()["total"] == 2

    later = paper_copies.today() + timedelta(days=15)
    monkeypatch.setattr(paper_copies, "today", lambda: later)
    page = client.get("/api/paper-copies", headers=eng, params={"overdue": True}).json()
    assert page["total"] == 2 and page["counts"]["recall_overdue"] == 2 and page["items"][0]["overdue"] == "recall"
    stats = ok(client.post("/api/system/deliverable-reminders", headers=admin))
    assert stats["paper_recall_overdue"] == 2
    notes = [n for n in notifications(client, eng) if "逾期未回收" in n["title"]]
    assert len(notes) == 1 and "（2 筆）" in notes[0]["title"]  # 同一人合併成一則
    assert ok(client.post("/api/system/deliverable-reminders", headers=admin))["paper_recall_overdue"] == 0

    wb = load_workbook(io.BytesIO(client.get("/api/paper-copies/export.xlsx", headers=eng).content))
    rows = list(wb.active.iter_rows(values_only=True))
    assert rows[0][:4] == ("編號", "圖號", "版次", "名稱") and len(rows) == 3
    assert {r[9] for r in rows[1:]} == {"待回收"} and {r[10] for r in rows[1:]} == {"已有新版"}

    # 關閉功能：不能手動登記、不再提醒
    ok(client.put("/api/paper-copies/settings", headers=admin, json={"enabled": False}))
    assert register(client, eng, doc, holder_name="x").status_code == 403
    assert client.get("/api/paper-copies/settings", headers=admin).json()["enabled"] is False


def test_migration_downgrade():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0024")
    names = set(inspect(engine).get_table_names())
    assert "paper_copies" not in names and "paper_loans" not in names and "submittals" in names
    command.upgrade(cfg, "head")
    assert {"paper_copies", "paper_loans"} <= set(inspect(engine).get_table_names())

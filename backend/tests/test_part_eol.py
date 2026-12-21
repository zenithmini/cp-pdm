"""P46：外購件停產與替代料。"""

import io
from datetime import timedelta
import sys

import pytest
from openpyxl import load_workbook

from app.services import reports
from tests.bom_helpers import part, purchased, put_bom, release
from tests.p3_helpers import submit
from tests.clock import freeze_today

T = reports.today()


@pytest.fixture(autouse=True)
def _freeze_today(monkeypatch):
    freeze_today(monkeypatch, sys.modules[__name__])


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json()


def notes(client, headers):
    n = ok(client.get("/api/notifications", headers=headers))
    return n["items"] if isinstance(n, dict) else n


def me(client, headers):
    return ok(client.get("/api/auth/me", headers=headers))


def d(days):
    return (T + timedelta(days=days)).isoformat()


def lifecycle(client, headers, pid, lc, status=200, **kw):
    return ok(client.put(f"/api/parts/{pid}/lifecycle", headers=headers, json={"lifecycle": lc, **kw}), status)


def setup_model(client, admin, eng):
    """工程師的輸送機 CV-320：驅動軸、軸承 BRG-6204ZZ ×4；兩台已出貨、一台組裝中。"""
    top = part(client, eng, "RSH320AA0000", "輸送機 CV-320")
    shaft = part(client, eng, "RSH320AB0000", "驅動軸")
    brg = purchased(client, admin, "BRG-6204ZZ", "深溝滾珠軸承")
    alt = purchased(client, admin, "BRG-6204-2RS", "深溝滾珠軸承（雙面橡膠密封）")
    assert put_bom(client, eng, top["id"], [{"child_document_id": shaft["id"], "quantity": 1},
                                            {"child_part_id": brg["id"], "quantity": 4}]).status_code == 200
    for x in (shaft, top):
        release(client, admin, x["id"])
    for serial, status in (("M-2027-001", "shipped"), ("M-2027-002", "shipped"), ("M-2027-003", "building")):
        ok(client.post("/api/machines", headers=admin, json={"serial": serial, "model_document_id": top["id"], "status": status,
                                                            "customer": "大成機械"}), 201)
    return top, shaft, brg, alt


def test_lifecycle_validation_sync_and_erp(client, admin, make_user):
    eng = make_user("eng")
    viewer = make_user("view", role="viewer")
    p = purchased(client, admin, "MTR-0400", "伺服馬達 400W")
    assert p["lifecycle"] == "active"

    assert client.put(f"/api/parts/{p['id']}/lifecycle", headers=viewer, json={"lifecycle": "eol", "last_buy_date": d(30)}).status_code == 403
    lifecycle(client, eng, p["id"], "eol", 422)  # 沒有日期
    lifecycle(client, eng, p["id"], "eol", 422, eol_notice_date=d(10), last_buy_date=d(5))
    lifecycle(client, eng, p["id"], "eol", 422, last_buy_date=d(30), obsolete_date=d(20))
    lifecycle(client, eng, p["id"], "gone", 422)

    # 沒有 BOM 用到：不開處理案
    out = lifecycle(client, eng, p["id"], "eol", eol_notice_date=d(-5), last_buy_date=d(30), obsolete_date=d(90), source="原廠通知")
    assert out["created_case_id"] is None and out["lifecycle"] == "eol" and out["days_left"] == 30 and out["lifecycle_source"] == "原廠通知"
    got = ok(client.get(f"/api/parts/{p['id']}", headers=eng))
    assert got["status"] == "active" and got["last_buy_date"] == d(30)

    # 已停產同步停產狀態，ERP 送 inactivated；改回量產清掉日期
    lifecycle(client, eng, p["id"], "obsolete", obsolete_date=d(0))
    assert ok(client.get(f"/api/parts/{p['id']}", headers=eng))["status"] == "discontinued"
    rows = ok(client.get("/api/erp/outbox", headers=admin, params={"number": "MTR-0400"}))["items"]
    assert any(r["event"] == "item.inactivated" and r["payload"]["lifecycle"] == "obsolete" for r in rows)
    assert any(r["payload"]["lifecycle"] == "eol" and r["payload"]["last_buy_date"] == d(30) for r in rows)
    out = lifecycle(client, eng, p["id"], "active")
    assert out["last_buy_date"] is None and ok(client.get(f"/api/parts/{p['id']}", headers=eng))["status"] == "active"

    # 料號頁直接改停產：同步成已停產；清單可依生命週期篩選
    ok(client.patch(f"/api/parts/{p['id']}", headers=eng, json={"status": "discontinued"}))
    assert ok(client.get(f"/api/parts/{p['id']}", headers=eng))["lifecycle"] == "obsolete"
    assert [x["part_number"] for x in ok(client.get("/api/parts", headers=eng, params={"lifecycle": "obsolete"}))["items"]] == ["MTR-0400"]
    ok(client.patch(f"/api/parts/{p['id']}", headers=eng, json={"status": "active"}))
    assert ok(client.get(f"/api/parts/{p['id']}", headers=eng))["lifecycle"] == "active"
    created = ok(client.post("/api/parts", headers=eng, json={"part_number": "MTR-0200", "name": "舊型馬達", "status": "discontinued"}), 201)
    assert created["lifecycle"] == "obsolete"

    # 替代料：不能是自己、不能重複；ERP payload 帶替代料
    alt = purchased(client, admin, "MTR-0400B", "伺服馬達 400W（新款）")
    assert client.post(f"/api/parts/{p['id']}/alternates", headers=eng, json={"alt_part_id": p["id"]}).status_code == 422
    assert client.post(f"/api/parts/{p['id']}/alternates", headers=eng, json={"alt_part_id": 99999}).status_code == 404
    assert client.post(f"/api/parts/{p['id']}/alternates", headers=eng, json={"alt_part_id": alt["id"], "compatibility": "x"}).status_code == 422
    assert client.post(f"/api/parts/{p['id']}/alternates", headers=viewer, json={"alt_part_id": alt["id"]}).status_code == 403
    det = ok(client.post(f"/api/parts/{p['id']}/alternates", headers=eng,
                         json={"alt_part_id": alt["id"], "compatibility": "form_fit", "note": "法蘭孔距不同"}), 201)
    assert det["alternates"][0]["part"]["part_number"] == "MTR-0400B" and det["alternates"][0]["compatibility_label"] == "需改圖"
    assert client.post(f"/api/parts/{p['id']}/alternates", headers=eng, json={"alt_part_id": alt["id"]}).status_code == 409
    rows = ok(client.get("/api/erp/outbox", headers=admin, params={"number": "MTR-0400"}))["items"]
    assert any(r["payload"]["alternates"] == [{"number": "MTR-0400B", "compatibility": "form_fit", "verified": False}] for r in rows)
    aid = det["alternates"][0]["id"]
    det = ok(client.put(f"/api/parts/alternates/{aid}", headers=eng, json={"verified": True, "compatibility": "drop_in"}))
    assert det["alternates"][0]["verified"] and det["alternates"][0]["verified_by"]["display_name"] == "Eng"
    assert det["suggest"] == "MTR-0400B"
    rev = ok(client.get(f"/api/parts/{alt['id']}/eol", headers=eng))
    assert [x["part"]["part_number"] for x in rev["alternate_of"]] == ["MTR-0400"]
    # 替代料本身停產時警告，也不再建議
    lifecycle(client, eng, alt["id"], "eol", last_buy_date=d(10))
    det = ok(client.get(f"/api/parts/{p['id']}/eol", headers=eng))
    assert det["alternates"][0]["warning"] == "替代料本身即將停產" and det["suggest"] == ""
    det = ok(client.delete(f"/api/parts/alternates/{aid}", headers=eng))
    assert det["alternates"] == []

    audits = ok(client.get("/api/audit", headers=admin, params={"entity_type": "part", "limit": 200}))
    actions = {a["action"] for a in (audits["items"] if isinstance(audits, dict) else audits)}
    assert {"part_lifecycle", "part_alternate"} <= actions


def test_case_impact_ecn_and_close(client, admin, make_user):
    eng = make_user("eng")
    buy = make_user("buy")
    viewer = make_user("view", role="viewer")
    top, shaft, brg, alt = setup_model(client, admin, eng)

    ok(client.post(f"/api/parts/{brg['id']}/alternates", headers=buy,
                   json={"alt_part_id": alt["id"], "compatibility": "drop_in", "verified": True, "note": "尺寸相同"}), 201)
    out = lifecycle(client, buy, brg["id"], "eol", eol_notice_date=d(-3), last_buy_date=d(60), source="NSK 停產通知")
    cid = out["created_case_id"]
    assert cid and out["open_case_id"] == cid
    n = [x for x in notes(client, eng) if x["title"].startswith("外購件即將停產")]
    assert n and "RSH320AA00" in n[0]["body"] and "BRG-6204-2RS" in n[0]["body"] and n[0]["link"] == f"/eol/{cid}"
    assert not any(x["title"].startswith("外購件即將停產") for x in notes(client, buy))  # 修改的人不通知
    # 再改日期、改成已停產都不重開
    assert lifecycle(client, buy, brg["id"], "eol", last_buy_date=d(60))["created_case_id"] is None
    assert len(ok(client.get("/api/eol-cases", headers=eng))) == 1

    # 影響範圍：直接與頂層組立、已出貨機台與用量、組裝中機台
    imp = out["impact"]
    assert imp["counts"] == {"assemblies": 1, "tops": 1, "projects": 0, "machines": 2, "machine_quantity": 8, "building": 1,
                             "spare_models": 0, "spare_quantity": 0}
    assert imp["assemblies"][0]["number"].startswith("RSH320AA00") and imp["assemblies"][0]["quantity"] == 4
    assert [m["serial"] for m in imp["machines"]] == ["M-2027-001", "M-2027-002"]

    c = ok(client.get(f"/api/eol-cases/{cid}", headers=eng))
    assert c["number"] == f"EOL-{cid:05d}" and c["status"] == "open" and c["due_date"] == d(60) and c["days_left"] == 60
    assert c["owner"]["display_name"] == "Buy" and c["suggest"] == "BRG-6204-2RS" and c["counts"]["machines"] == 2
    lst = ok(client.get("/api/eol-cases", headers=eng, params={"status": "active", "lifecycle": "eol"}))
    assert [x["id"] for x in lst] == [cid] and lst[0]["counts"]["assemblies"] == 1
    assert ok(client.get("/api/eol-cases", headers=eng, params={"status": "closed"})) == []
    assert client.post(f"/api/parts/{brg['id']}/eol-case", headers=eng).status_code == 409

    # 結案前要有決定；改用替代料要指定替代料
    assert client.put(f"/api/eol-cases/{cid}", headers=viewer, json={"decision": "replace"}).status_code == 403
    assert client.post(f"/api/eol-cases/{cid}/close", headers=eng, json={}).status_code == 422
    c = ok(client.put(f"/api/eol-cases/{cid}", headers=eng, json={"decision": "replace"}))
    assert c["status"] == "in_progress"
    assert client.post(f"/api/eol-cases/{cid}/close", headers=eng, json={}).status_code == 422
    assert client.put(f"/api/eol-cases/{cid}", headers=eng, json={"alt_part_id": brg["id"]}).status_code == 422
    assert client.put(f"/api/eol-cases/{cid}", headers=eng, json={"decision": "nope"}).status_code == 422
    c = ok(client.put(f"/api/eol-cases/{cid}", headers=eng, json={"alt_part_id": alt["id"], "owner_id": me(client, eng)["id"],
                                                                  "note": "改用雙面橡膠密封"}))
    assert c["alt_part"]["part_number"] == "BRG-6204-2RS" and c["owner"]["display_name"] == "Eng"

    # 開 ECN：帶入已發行的組立，自動連結
    r = ok(client.post(f"/api/eol-cases/{cid}/ecn", headers=eng, json={}), 201)
    ecn = r["ecn"]
    assert r["case"]["ecns"][0]["number"] == ecn["number"]
    e = ok(client.get(f"/api/changes/ecn/{ecn['id']}", headers=eng))
    assert e["title"] == "外購件停產：BRG-6204ZZ 深溝滾珠軸承"
    assert [it["document"]["doc_number"] for it in e["items"]] == [top["doc_number"]]
    assert "BRG-6204-2RS" in e["description"] and "直接替換，已驗證" in e["description"] and c["number"] in e["description"]
    assert [x["id"] for x in ok(client.get("/api/eol-cases", headers=eng, params={"ecn_id": ecn["id"]}))] == [cid]
    # 連結既有 ECN、解除連結
    other = ok(client.post("/api/changes/ecn", headers=admin, json={"title": "驅動軸加長", "document_ids": [shaft["id"]]}), 201)
    c = ok(client.post(f"/api/eol-cases/{cid}/ecns", headers=eng, json={"ecn_id": other["id"]}))
    assert len(c["ecns"]) == 2
    assert client.post(f"/api/eol-cases/{cid}/ecns", headers=eng, json={"ecn_id": other["id"]}).status_code == 409
    c = ok(client.delete(f"/api/eol-cases/{cid}/ecns/{other['id']}", headers=eng))
    assert [x["number"] for x in c["ecns"]] == [ecn["number"]]

    # 結案、重開
    c = ok(client.post(f"/api/eol-cases/{cid}/close", headers=eng, json={"note": "ECN 已開"}))
    assert c["status"] == "closed" and c["closed_by"]["display_name"] == "Eng" and c["days_left"] is None
    assert any(x["title"].startswith("停產處理案已結案") for x in notes(client, buy))
    assert client.put(f"/api/eol-cases/{cid}", headers=eng, json={"note": "x"}).status_code == 409
    assert client.post(f"/api/eol-cases/{cid}/reopen", headers=eng, json={}).status_code == 422
    c = ok(client.post(f"/api/eol-cases/{cid}/reopen", headers=eng, json={"reason": "替代料交期太長"}))
    assert c["status"] == "in_progress" and "重開：替代料交期太長" in c["note"]
    # 料號改回量產：處理案標示
    lifecycle(client, buy, brg["id"], "active")
    assert ok(client.get(f"/api/eol-cases/{cid}", headers=eng))["part_restored"] is True

    # 影響範圍匯出
    r = client.get(f"/api/eol-cases/{cid}/impact.xlsx", headers=eng)
    assert r.status_code == 200
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["處理案", "替代料", "直接用到的組立", "頂層組立", "專案", "已出貨機台"]
    assert wb["已出貨機台"].max_row == 3 and wb["替代料"]["A2"].value == "BRG-6204-2RS"


def test_submit_check_and_bom_flags(client, admin, make_user):
    eng = make_user("eng")
    top, shaft, brg, alt = setup_model(client, admin, eng)
    ok(client.post(f"/api/parts/{brg['id']}/alternates", headers=eng, json={"alt_part_id": alt["id"], "compatibility": "verify"}), 201)
    lifecycle(client, eng, brg["id"], "eol", last_buy_date="2027-03-31")

    b = ok(client.get(f"/api/documents/{top['id']}/bom", headers=eng))
    ln = next(x for x in b["lines"] if x.get("part"))
    assert ln["lifecycle"] == "eol" and ln["lifecycle_message"] == "即將停產（最後採購日 2027-03-31）"
    assert ln["lifecycle_suggest"] == "BRG-6204-2RS" and ln["last_buy_date"] == "2027-03-31"
    assert next(x for x in b["lines"] if x.get("document"))["lifecycle"] is None

    pc = ok(client.get("/api/reuse/precheck", headers=eng, params={"document_ids": [top["id"]]}))
    x = pc["items"][0]["lines"][0]
    assert x["reason"] == "eol" and x["alt_number"] == "BRG-6204-2RS" and "2027-03-31" in x["note"] and not pc["blocked"]

    # 擋下模式：送審被擋
    ok(client.post(f"/api/documents/{top['id']}/revise", headers=admin, json={"comment": "換軸承"}))
    ok(client.put("/api/reuse/settings", headers=admin, json={"restricted_check": "block", "min_score": 0.45, "dup_score": 0.8}))
    r = submit(client, eng, top["id"])
    assert r.status_code == 422 and "停產料號" in r.json()["detail"] and "BRG-6204-2RS" in r.json()["detail"]
    r = put_bom(client, eng, top["id"], [{"child_document_id": shaft["id"], "quantity": 1}, {"child_part_id": brg["id"], "quantity": 4}])
    assert any("即將停產" in w for w in r.json()["warnings"])
    # 已停產也擋；不建議新設計不擋
    lifecycle(client, eng, brg["id"], "obsolete")
    assert ok(client.get("/api/reuse/precheck", headers=eng, params={"document_ids": [top["id"]]}))["items"][0]["lines"][0]["note"] == "已停產"
    lifecycle(client, eng, brg["id"], "nrnd")
    assert ok(client.get("/api/reuse/precheck", headers=eng, params={"document_ids": [top["id"]]}))["items"] == []
    assert submit(client, eng, top["id"]).status_code == 201


def test_reminders_overview_export_and_migration(client, admin, make_user, monkeypatch):
    eng = make_user("eng")
    buy = make_user("buy")
    top, shaft, brg, alt = setup_model(client, admin, eng)
    cid = lifecycle(client, buy, brg["id"], "eol", last_buy_date=d(100))["created_case_id"]

    def run(day):
        monkeypatch.setattr(reports, "today", lambda: T + timedelta(days=day))
        return ok(client.post("/api/system/deliverable-reminders", headers=admin))["eol_reminders"]

    def titles():
        return [x["title"] for x in notes(client, buy) if x["title"].startswith("停產處理")]

    assert run(0) == 0  # 還剩 100 天
    assert run(10) == 1 and titles() == ["停產處理剩 90 天：BRG-6204ZZ 深溝滾珠軸承"]
    assert run(11) == 0
    assert run(75) == 1 and "停產處理剩 25 天：BRG-6204ZZ 深溝滾珠軸承" in titles()
    assert run(76) == 0
    assert run(101) == 1 and "停產處理逾期：BRG-6204ZZ 深溝滾珠軸承" in titles()
    assert run(102) == 0
    # 改預定日重新提醒；關掉提醒就不送
    monkeypatch.setattr(reports, "today", lambda: T)
    ok(client.put(f"/api/eol-cases/{cid}", headers=eng, json={"due_date": d(20)}))
    assert client.put("/api/eol/settings", headers=eng, json={"remind": False}).status_code == 403
    assert client.put("/api/eol/settings", headers=admin, json={"remind_days": [0]}).status_code == 422
    assert client.put("/api/eol/settings", headers=admin, json={"remind_days": [90, 60, 30, 7]}).status_code == 422
    ok(client.put("/api/eol/settings", headers=admin, json={"remind": False, "remind_days": [60, 14]}))
    assert ok(client.get("/api/eol/settings", headers=eng)) == {"remind": False, "remind_days": [60, 14]}
    assert run(0) == 0
    ok(client.put("/api/eol/settings", headers=admin, json={"remind": True, "remind_days": [60, 14]}))
    assert run(0) == 1

    # 總覽與匯出
    monkeypatch.setattr(reports, "today", lambda: T)
    lifecycle(client, eng, alt["id"], "nrnd")
    ov = ok(client.get("/api/eol/overview", headers=eng))
    counts = {x["key"]: x["count"] for x in ov["lifecycle"]}
    assert counts["eol"] == 1 and counts["nrnd"] == 1 and ov["open_cases"] == 1 and ov["due_30"] == 1
    assert ov["countdown"][0]["days_left"] == 20 and ov["top"][0]["part_number"] == "BRG-6204ZZ" and ov["top"][0]["machines"] == 2
    r = client.get("/api/eol/export.xlsx", headers=eng)
    ws = load_workbook(io.BytesIO(r.content))["停產料號"]
    rows = {ws.cell(i, 1).value: [c.value for c in ws[i]] for i in range(2, ws.max_row + 1)}
    assert set(rows) == {"BRG-6204ZZ", "BRG-6204-2RS"}
    assert rows["BRG-6204ZZ"][4] == "即將停產" and rows["BRG-6204ZZ"][10] == 1 and rows["BRG-6204ZZ"][12] == 2

    # migration：既有停產料號轉成已停產；可以 downgrade
    from alembic.config import Config
    from sqlalchemy import inspect, text

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0038")
    insp = inspect(engine)
    assert "eol_cases" not in insp.get_table_names() and "part_alternates" not in insp.get_table_names()
    assert "lifecycle" not in {c["name"] for c in insp.get_columns("purchased_parts")}
    with engine.begin() as conn:
        conn.execute(text("UPDATE purchased_parts SET status = 'discontinued' WHERE part_number = 'BRG-6204-2RS'"))
    command.upgrade(cfg, "head")
    with engine.begin() as conn:
        got = dict(conn.execute(text("SELECT part_number, lifecycle FROM purchased_parts")).all())
    assert got == {"BRG-6204ZZ": "active", "BRG-6204-2RS": "obsolete"}

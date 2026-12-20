# ruff: noqa: E501
"""P71：例行維護排程。"""

import io
from datetime import date, timedelta

from openpyxl import load_workbook

from p3_helpers import user_id
from tests.test_calcs import ok
from tests.test_go_live import PNG, item


def tasks(client, h):
    return {t["code"]: t for t in ok(client.get("/api/maintenance", headers=h))["items"]}


def titles(client, h):
    return [n["title"] for n in ok(client.get("/api/notifications", headers=h))["items"]]


def test_period_math():
    from app.services import maintenance as m

    assert m.first_due("weekly", date(2026, 12, 19)) == date(2026, 12, 21)  # 週六 → 下週一
    assert m.first_due("weekly", date(2026, 12, 21)) == date(2026, 12, 21)
    assert m.first_due("monthly", date(2026, 12, 19)) == date(2027, 1, 1)
    assert m.first_due("quarterly", date(2026, 11, 5)) == date(2027, 1, 1)
    assert m.first_due("quarterly", date(2026, 4, 1)) == date(2026, 4, 1)
    assert m.first_due("yearly", date(2026, 12, 19)) == date(2027, 12, 1)
    assert m.next_after("monthly", date(2027, 1, 31)) == date(2027, 2, 28)
    assert m.next_after("yearly", date(2028, 2, 29)) == date(2029, 2, 28)
    assert m.prev_before("quarterly", date(2027, 1, 1)) == date(2026, 10, 1)

    class T:
        frequency = "weekly"
        next_due = date(2026, 12, 21)

    assert m.advance(T, date(2026, 12, 18)) == date(2026, 12, 28)  # 提早做 → 下一期
    assert m.advance(T, date(2027, 1, 6)) == date(2027, 1, 11)  # 晚做：推到今天之後的下一個週一，不往後延


def test_defaults_assign_record_and_permissions(client, admin, make_user):
    from app.services.reports import today

    it = make_user("it")
    bk = make_user("bk")
    other = make_user("other")
    ok(client.post("/api/maintenance/defaults", headers=it), 403)
    r = ok(client.post("/api/maintenance/defaults", headers=admin))
    assert r["added"] == 12
    assert ok(client.post("/api/maintenance/defaults", headers=admin))["added"] == 0
    all_ = tasks(client, admin)
    restore = all_["quarterly.restore"]
    assert restore["frequency"] == "quarterly" and restore["auto_check"] == "" and restore["assignee"] is None
    assert date.fromisoformat(restore["next_due"]).day == 1 and date.fromisoformat(restore["next_due"]) >= today()
    assert all_["weekly.backup"]["auto_label"] == "備份"

    # 非管理員只看到自己負責或代理的項目
    assert ok(client.get("/api/maintenance", headers=it))["items"] == []
    ok(client.put(f"/api/maintenance/{restore['id']}", headers=it, json={"assignee_id": 1}), 403)
    ok(client.put(f"/api/maintenance/{restore['id']}", headers=admin, json={"link": "http://x"}), 422)
    due = today() + timedelta(days=3)
    d = ok(client.put(f"/api/maintenance/{restore['id']}", headers=admin, json={
        "assignee_id": user_id(client, admin, "it"), "backup_id": user_id(client, admin, "bk"), "next_due": due.isoformat()}))
    assert d["assignee"]["name"] == "It" and d["state"] == "due_soon" and not d["edited"]
    assert [t["code"] for t in ok(client.get("/api/maintenance", headers=bk))["items"]] == ["quarterly.restore"]
    assert ok(client.get("/api/dashboard/me", headers=it))["counts"]["maintenance_due"] == 1

    # 紀錄：有問題要寫說明；他人不能記錄；附件限制
    rid = restore["id"]
    ok(client.post(f"/api/maintenance/{rid}/runs", headers=it, data={"status": "issue"}), 422)
    ok(client.post(f"/api/maintenance/{rid}/runs", headers=other, data={"status": "done"}), 403)
    ok(client.post(f"/api/maintenance/{rid}/runs", headers=it, data={"status": "done"}, files={"file": ("a.txt", b"x", "text/plain")}), 422)
    d = ok(client.post(f"/api/maintenance/{rid}/runs", headers=it, data={"status": "issue", "note": "還原花了 40 分鐘，縮圖缺幾張"},
                       files={"file": ("shot.png", PNG, "image/png")}), 201)
    assert d["history"][0]["status"] == "issue" and d["history"][0]["attachment"]["name"] == "shot.png"
    assert d["history"][0]["due_on"] == due.isoformat()
    nd = date.fromisoformat(d["next_due"])
    assert nd > today() and nd.day == due.day and (nd - due).days in range(89, 93)  # 推一季
    assert any(t.startswith("例行維護有問題") for t in titles(client, admin))
    att = client.get(f"/api/maintenance/runs/{d['history'][0]['id']}/attachment", headers=bk)
    assert att.status_code == 200 and att.content == PNG
    ok(client.get(f"/api/maintenance/runs/{d['history'][0]['id']}/attachment", headers=other), 403)
    assert ok(client.get("/api/dashboard/me", headers=it))["counts"]["maintenance_due"] == 0

    # 內建項目改內容標示 edited，重新載入不覆蓋
    ok(client.put(f"/api/maintenance/{rid}", headers=admin, json={"steps": "公司自己的步驟"}))
    from app import maintenance_defaults

    maintenance_defaults.REV += 1
    try:
        r = ok(client.post("/api/maintenance/defaults", headers=admin))
        assert r["updated"] == 11 and r["kept"] == 1
    finally:
        maintenance_defaults.REV -= 1
    assert tasks(client, admin)["quarterly.restore"]["steps"] == "公司自己的步驟"

    # 自訂項目
    c = ok(client.post("/api/maintenance", headers=admin, json={"title": "檢查 ERP 介面錯誤佇列", "frequency": "weekly"}), 201)
    assert c["code"].startswith("custom.") and c["next_due"]
    ok(client.post("/api/maintenance", headers=admin, json={"title": "x", "frequency": "daily"}), 422)


def test_auto_checks_and_verify(client, admin, make_user, monkeypatch):
    from app.db import SessionLocal
    from app.models import MaintenanceTask
    from app.services import maintenance as m
    from app.services.reports import today

    ith = make_user("it")
    ok(client.post("/api/maintenance/defaults", headers=admin))
    for code in ("weekly.backup", "weekly.verify"):
        t = tasks(client, admin)[code]
        ok(client.put(f"/api/maintenance/{t['id']}", headers=admin, json={"assignee_id": user_id(client, admin, "it")}))

    # 測試環境沒有備份紀錄 → 不通過，通知負責人一次
    r = ok(client.post("/api/maintenance/auto-run", headers=admin))
    assert r["maintenance_auto_failed"] >= 1
    b = tasks(client, admin)["weekly.backup"]
    assert b["state"] == "auto_failed" and "備份" in b["auto_message"] and b["runs"] == 0
    ok(client.post("/api/maintenance/auto-run", headers=admin))
    assert sum(t.startswith("例行維護自動檢查未通過：備份") for t in titles(client, ith)) == 1
    # 系統狀態、磁碟、CAD 在測試環境為正常 → 自動完成；AD 未啟用 → 自動略過
    t = tasks(client, admin)
    assert (t["weekly.system"]["last"] or {}).get("source") == "auto" or t["weekly.system"]["state"] == "auto_failed"
    assert t["weekly.ldap"]["last"]["status"] == "skipped" and t["weekly.ldap"]["last"]["note"] == "未啟用 AD"
    assert t["weekly.cad"]["last"]["status"] == "done"
    # 同一期不重複完成
    n = t["weekly.cad"]["runs"]
    ok(client.post("/api/maintenance/auto-run", headers=admin))
    assert tasks(client, admin)["weekly.cad"]["runs"] == n

    # 備份恢復 → 自動完成並清除失敗狀態
    monkeypatch.setattr(m, "evaluate", lambda db, kind: ("pass", "最近成功：剛剛"))
    with SessionLocal() as db:
        bt = db.query(MaintenanceTask).filter_by(code="weekly.backup").one()
        bt.next_due = today() + timedelta(days=2)
        db.commit()
    ok(client.post("/api/maintenance/auto-run", headers=admin))
    b = tasks(client, admin)["weekly.backup"]
    assert b["last"]["source"] == "auto" and b["last"]["status"] == "done" and b["auto_message"] == ""

    # verify.sh 回寫：有不通過 → 失敗；全部通過 → 完成
    ok(client.post("/api/go-live/defaults", headers=admin))
    ok(client.post("/api/go-live/auto-results", headers=admin, json={"host": "pdm01", "results": [{"code": "deploy.https", "status": "fail", "note": "x"}]}))
    v = tasks(client, admin)["weekly.verify"]
    assert v["state"] == "auto_failed" and "deploy.https" in v["auto_message"]
    ok(client.post("/api/go-live/auto-results", headers=admin, json={"host": "pdm01", "results": [{"code": "deploy.https", "status": "pass"}]}))
    v = tasks(client, admin)["weekly.verify"]
    assert v["last"]["source"] == "auto" and "全部通過" in v["last"]["note"] and v["state"] != "auto_failed"


def test_reminders_go_live_and_report(client, admin, make_user):
    from app.db import SessionLocal
    from app.models import MaintenanceTask
    from app.services import maintenance as m
    from app.services.reports import today

    ith = make_user("it")
    ok(client.post("/api/maintenance/defaults", headers=admin))
    ok(client.post("/api/go-live/defaults", headers=admin))
    r = ok(client.post("/api/maintenance/record-go-live", headers=admin))
    assert r["status"] == "fail" and "未指派負責人" in r["note"]
    mon = item(ok(client.get("/api/go-live", headers=admin)), "rollout.monitoring")
    assert mon["latest"]["source"] == "maintenance" and mon["latest"]["status"] == "fail"

    uid = user_id(client, admin, "it")
    for t in tasks(client, admin).values():
        ok(client.put(f"/api/maintenance/{t['id']}", headers=admin, json={"assignee_id": uid}))
    on = today()
    with SessionLocal() as db:
        for t in db.query(MaintenanceTask):
            t.next_due = on + timedelta(days=60)  # 其他項目都還沒到提醒時間
        nas = db.query(MaintenanceTask).filter_by(code="monthly.nas").one()
        nas.next_due = on + timedelta(days=3)  # 即將到期（提前 7 天提醒）
        upd = db.query(MaintenanceTask).filter_by(code="monthly.update").one()
        upd.next_due = on - timedelta(days=1)  # 逾期 1 天
        crt = db.query(MaintenanceTask).filter_by(code="yearly.cert").one()
        crt.next_due = on - timedelta(days=5)  # 逾期 5 天 → 也通知管理員
        db.commit()
        s = m.send_reminders(db, on)
        assert s == {"maintenance_due": 1, "maintenance_overdue": 2}
        assert m.send_reminders(db, on) == {"maintenance_due": 0, "maintenance_overdue": 0}  # 一天一次
        s2 = m.send_reminders(db, on + timedelta(days=1))
        assert s2 == {"maintenance_due": 0, "maintenance_overdue": 2}  # 即將到期一期只提醒一次，逾期每天
        db.commit()
    adm = titles(client, admin)
    assert any(t.startswith("例行維護逾期 5 天：公司憑證") for t in adm) and not any("更新系統映像" in t for t in adm)
    r = ok(client.post("/api/maintenance/record-go-live", headers=admin))
    assert r["status"] == "fail" and "逾期" in r["note"]
    with SessionLocal() as db:
        for t in db.query(MaintenanceTask):
            t.next_due = m.first_due(t.frequency, on + timedelta(days=1))
        db.commit()
    r = ok(client.post("/api/maintenance/record-go-live", headers=admin))
    assert r["status"] == "pass"
    assert item(ok(client.get("/api/go-live", headers=admin)), "rollout.monitoring")["latest"]["status"] == "pass"

    rid = tasks(client, admin)["quarterly.apikeys"]["id"]
    ok(client.post(f"/api/maintenance/{rid}/runs", headers=admin, data={"status": "skipped", "note": "本季沒有新金鑰"}), 201)
    resp = client.get("/api/maintenance/report.xlsx", headers=admin)
    assert resp.status_code == 200 and resp.content[:2] == b"PK"
    wb = load_workbook(io.BytesIO(resp.content))
    assert wb.sheetnames == ["總覽", "每週", "每月", "每季", "每年"]
    rows = [[c.value for c in r] for r in wb["每季"].iter_rows(min_row=2)]
    assert rows[0][0] == "檢查 API 金鑰" and rows[0][2] == "略過" and rows[0][6] == "本季沒有新金鑰"
    ok(client.get("/api/maintenance/report.xlsx", headers=ith), 403)


def test_migration_downgrade():
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import inspect

    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0055")
    assert "maintenance_tasks" not in inspect(engine).get_table_names()
    command.upgrade(cfg, "head")
    assert {"maintenance_tasks", "maintenance_runs"} <= set(inspect(engine).get_table_names())

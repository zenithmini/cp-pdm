"""P7：系統狀態頁與備份回報。"""

from datetime import timedelta

from app.db import SessionLocal
from app.models import AuditLog, Notification, SystemSetting, utcnow
from app.services import system


def items(client, admin):
    r = client.get("/api/system/status", headers=admin)
    assert r.status_code == 200, r.text
    return {i["key"]: i for i in r.json()["items"]}


def test_status_admin_only(client, admin, make_user):
    eng = make_user("eng")
    assert client.get("/api/system/status", headers=eng).status_code == 403
    it = items(client, admin)
    assert it["database"]["status"] == "ok" and "使用者 2" in it["database"]["message"]
    assert it["storage"]["status"] == "ok"
    assert it["queue"]["message"].startswith("同步模式")
    assert it["email"]["status"] == "warn"
    assert it["backup"]["status"] == "warn"
    assert it["cad"]["message"] == "未使用"
    assert it["security"]["status"] == "warn"
    assert {"status", "items", "checked_at"} <= set(client.get("/api/system/status", headers=admin).json())


def test_backup_report_and_alerts(client, admin):
    body = {"ok": True, "db_size": 5 * 1024**2, "files": 12, "file_bytes": 999, "target": "/backup", "dump": "pdm-1.dump"}
    assert client.post("/api/system/backup-report", json=body).status_code == 403
    assert client.post("/api/system/backup-report", json=body, headers={"X-Backup-Token": "nope"}).status_code == 403
    tok = {"X-Backup-Token": system.backup_token()}
    assert client.post("/api/system/backup-report", json=body, headers=tok).status_code == 200
    b = items(client, admin)["backup"]
    assert b["status"] == "ok" and "檔案 12 個" in b["message"]

    # 失敗：狀態變紅、通知管理員、稽核紀錄
    r = client.post("/api/system/backup-report", json={"ok": False, "error": "NAS 未掛載"}, headers=tok)
    assert r.status_code == 200 and r.json()["last_success_at"]  # 保留上次成功時間
    b = items(client, admin)["backup"]
    assert b["status"] == "error" and "NAS 未掛載" in b["message"]
    with SessionLocal() as db:
        assert db.query(Notification).filter(Notification.title == "PDM 備份失敗").count() == 1
        assert db.query(AuditLog).filter(AuditLog.action == "backup").count() == 2


def test_backup_too_old():
    with SessionLocal() as db:
        db.add(SystemSetting(key="backup_status", value={"ok": True, "last_success_at": (utcnow() - timedelta(hours=30)).isoformat()}))
        db.commit()
        assert system.check_backup(db)["status"] == "error"
        assert system.check_backup(db, now=utcnow() - timedelta(hours=10))["status"] == "ok"


def test_test_email_requires_smtp(client, admin):
    r = client.post("/api/system/test-email", headers=admin)
    assert r.status_code == 422 and "SMTP" in r.json()["detail"]

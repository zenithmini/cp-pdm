"""P7：登入 Cookie、登入失敗限制、正式環境設定檢查。"""

import pytest

from app.config import Settings, production_problems
from app.db import SessionLocal
from app.models import AuditLog, LoginAttempt


def do_login(client, username="admin", password="admin123", **kw):
    return client.post("/api/auth/login", data={"username": username, "password": password}, **kw)


def test_cookie_only_for_reads(client):
    r = do_login(client)
    assert r.status_code == 200
    cookie = r.headers["set-cookie"]
    assert "pdm_session=" in cookie and "HttpOnly" in cookie and "Path=/api" in cookie and "samesite=lax" in cookie.lower()
    assert "Secure" not in cookie  # 測試用 http

    assert client.get("/api/auth/me").status_code == 200  # GET：Cookie 有效
    # 寫入：只有 Cookie 不算登入（防 CSRF）
    r = client.post("/api/projects", json={"code": "P1", "name": "x"})
    assert r.status_code == 401

    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/auth/me").status_code == 401


def test_secure_cookie_behind_https_proxy(client):
    r = do_login(client, headers={"X-Forwarded-Proto": "https"})
    # TestClient 的來源不是 IP，不在信任代理清單內 → 不採信 X-Forwarded-Proto
    assert "Secure" not in r.headers["set-cookie"]


def test_session_endpoint_issues_cookie_from_header(client, admin):
    client.cookies.clear()
    assert client.get("/api/auth/me").status_code == 401
    r = client.post("/api/auth/session", headers=admin)
    assert r.status_code == 200 and "pdm_session=" in r.headers["set-cookie"]
    assert client.get("/api/auth/me").status_code == 200
    assert client.post("/api/auth/session").status_code == 401


def test_query_token_no_longer_accepted(client, admin):
    token = admin["Authorization"].split()[1]
    assert client.get(f"/api/auth/me?access_token={token}").status_code == 401


def test_login_lockout(client, make_user):
    make_user("bob")
    for _ in range(10):
        assert do_login(client, "admin", "wrong").status_code == 401
    r = do_login(client, "admin", "admin123")
    assert r.status_code == 429 and "15 分鐘" in r.json()["detail"]
    with SessionLocal() as db:
        assert db.query(LoginAttempt).count() == 10
        failed = db.query(AuditLog).filter(AuditLog.action == "login_failed").all()
        assert len(failed) == 10 and failed[0].detail["username"] == "admin"
    # 同一個 IP 也被暫停（擋密碼噴灑）
    assert do_login(client, "bob", "password123").status_code == 429


def test_lockout_is_per_user_when_ips_differ(client, make_user, monkeypatch):
    make_user("bob")
    from app.services import login_guard

    ips = iter(f"10.1.0.{i}" for i in range(100))
    monkeypatch.setattr(login_guard, "client_ip", lambda request: next(ips))
    for _ in range(10):
        do_login(client, "admin", "wrong")
    assert do_login(client, "admin", "admin123").status_code == 429
    assert do_login(client, "bob", "password123").status_code == 200  # 別的帳號不受影響


def test_successful_login_resets_counter(client):
    for _ in range(9):
        do_login(client, "admin", "wrong")
    assert do_login(client).status_code == 200
    with SessionLocal() as db:
        assert db.query(LoginAttempt).count() == 0


class FakeRequest:
    def __init__(self, host, headers=None, scheme="http"):
        self.client = type("C", (), {"host": host})()
        self.headers = headers or {}
        self.url = type("U", (), {"scheme": scheme})()


def test_forwarded_for_only_from_trusted_proxy():
    from app.services.login_guard import client_ip, is_https

    assert client_ip(FakeRequest("203.0.113.9", {"x-forwarded-for": "1.2.3.4"})) == "203.0.113.9"
    assert client_ip(FakeRequest("172.18.0.5", {"x-forwarded-for": "198.51.100.7"})) == "198.51.100.7"
    # 使用者偽造的 X-Forwarded-For 在最左邊，代理附加真實位址在右邊
    assert client_ip(FakeRequest("172.18.0.5", {"x-forwarded-for": "6.6.6.6, 198.51.100.7"})) == "198.51.100.7"
    assert is_https(FakeRequest("172.18.0.5", {"x-forwarded-proto": "https"}))
    assert not is_https(FakeRequest("203.0.113.9", {"x-forwarded-proto": "https"}))


def test_production_settings_check():
    assert production_problems(Settings(env="development")) == []
    weak = production_problems(Settings(env="production", storage_backend="s3", _env_file=None))
    assert any("PDM_SECRET_KEY" in p for p in weak) and any("PDM_ADMIN_PASSWORD" in p for p in weak)
    assert any("S3_SECRET_KEY" in p for p in weak)
    bad = production_problems(
        Settings(env="production", secret_key="x" * 40, admin_password="Strong-Pass-2026", s3_secret_key="change-me-minio", _env_file=None)
    )
    assert bad == ["PDM_S3_SECRET_KEY 仍是範例值（含 change-me），請改成自己的設定"]
    ok = production_problems(
        Settings(env="production", secret_key="x" * 40, admin_password="Strong-Pass-2026", s3_secret_key="Rand0m-S3-key", _env_file=None)
    )
    assert ok == []


def test_startup_refuses_weak_production(monkeypatch):
    from app import main
    from app.config import get_settings

    monkeypatch.setenv("PDM_ENV", "production")
    get_settings.cache_clear()
    try:
        with pytest.raises(RuntimeError, match="拒絕啟動"):
            main.check_production()
    finally:
        monkeypatch.delenv("PDM_ENV")
        get_settings.cache_clear()

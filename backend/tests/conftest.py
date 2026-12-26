import os
import tempfile

# 必須在匯入 app 之前設定：測試用 SQLite、本機檔案儲存、同步產生縮圖
# PDM_TEST_PG_URL 指向空的 Postgres 測試資料庫時改用 Postgres（P73，驗證 trigram 索引與查詢改寫；每個測試會清空資料庫）
_tmp = tempfile.mkdtemp(prefix="pdm-test-")
os.environ.update(
    PDM_DATABASE_URL=os.environ.get("PDM_TEST_PG_URL") or f"sqlite:///{_tmp}/test.db",
    PDM_STORAGE_BACKEND="local",
    PDM_LOCAL_STORAGE_DIR=f"{_tmp}/files",
    PDM_TASK_MODE="inline",
    PDM_ADMIN_USERNAME="admin",
    PDM_ADMIN_PASSWORD="admin123",
    PDM_AI_FAKE="true",
)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.db import Base, engine  # noqa: E402
from app.main import app, init_db  # noqa: E402
from app.storage import LocalStorage, set_storage  # noqa: E402


def pytest_configure(config):
    config.addinivalue_line("markers", "job_permissions: 套用真正的職務權限規則（P104）")


@pytest.fixture(autouse=True)
def fresh_db(tmp_path):
    Base.metadata.drop_all(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
    init_db()
    set_storage(LocalStorage(str(tmp_path / "files")))
    yield
    set_storage(None)


@pytest.fixture(autouse=True)
def full_access_without_job(request, monkeypatch):
    """P104：舊功能的測試帳號沒有設定職務，當成全部模組可用；test_p104 用 job_permissions 標記測真正的規則。"""
    from app.services import permissions

    if not request.node.get_closest_marker("job_permissions"):
        monkeypatch.setattr(permissions, "UNASSIGNED", permissions.FULL)


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def login(client, username="admin", password="admin123") -> dict:
    r = client.post("/api/auth/login", data={"username": username, "password": password})
    assert r.status_code == 200, r.text
    # 登入會設定下載用 Cookie；測試一律明確帶標頭，避免不同使用者的 Cookie 互相干擾
    client.cookies.clear()
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture
def admin(client):
    return login(client)


@pytest.fixture
def make_user(client, admin):
    def _make(username, role="engineer"):
        r = client.post(
            "/api/users",
            headers=admin,
            json={"username": username, "display_name": username.title(), "password": "temp-pass-1", "role": role},
        )
        assert r.status_code == 201, r.text
        # 管理員建立的帳號第一次登入要先改密碼
        headers = login(client, username, "temp-pass-1")
        r = client.post(
            "/api/auth/change-password", headers=headers, json={"old_password": "temp-pass-1", "new_password": "password123"}
        )
        assert r.status_code == 200, r.text
        return headers

    return _make

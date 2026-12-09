"""P9：帳號申請、改密碼、忘記密碼、強制改密碼。"""

from conftest import login

from app.config import get_settings


def signup(client, username="newbie", password="my-secret-1", **extra):
    body = {"username": username, "display_name": "新人", "department": "機構課", "password": password, **extra}
    return client.post("/api/auth/signup", json=body)


def do_login(client, username, password):
    r = client.post("/api/auth/login", data={"username": username, "password": password})
    client.cookies.clear()
    return r


def users(client, admin):
    return {u["username"]: u for u in client.get("/api/users", headers=admin).json()}


def test_signup_needs_approval(client, admin, make_user):
    assert client.get("/api/auth/config").json()["allow_signup"] is True
    r = signup(client, "Newbie")
    assert r.status_code == 201, r.text
    # 申請中：密碼正確 403、密碼錯誤 401（不透露申請狀態）
    r = do_login(client, "newbie", "my-secret-1")
    assert r.status_code == 403 and "審核中" in r.json()["detail"]
    assert do_login(client, "newbie", "wrong-pass").status_code == 401
    # 管理員收到通知；待核准的申請一般使用者看不到
    notes = client.get("/api/notifications", headers=admin).json()["items"]
    assert notes[0]["title"].startswith("帳號申請：新人（newbie）")
    u = users(client, admin)["newbie"]
    assert u["pending_approval"] and not u["is_active"] and u["role"] == "viewer" and u["department"] == "機構課"
    eng = make_user("eng")
    assert "newbie" not in users(client, eng)
    assert client.post(f"/api/users/{u['id']}/approve", headers=eng, json={"role": "engineer"}).status_code == 403

    r = client.post(f"/api/users/{u['id']}/approve", headers=admin, json={"role": "engineer"})
    assert r.status_code == 200 and r.json()["role"] == "engineer" and r.json()["is_active"]
    headers = login(client, "newbie", "my-secret-1")
    me = client.get("/api/auth/me", headers=headers).json()
    assert me["must_change_password"] is False  # 自己設的密碼，不用再改
    assert client.get("/api/documents", headers=headers).status_code == 200
    assert client.post(f"/api/users/{u['id']}/approve", headers=admin, json={}).status_code == 409


def test_default_role_is_viewer(client, admin):
    signup(client)
    uid = users(client, admin)["newbie"]["id"]
    assert client.post(f"/api/users/{uid}/approve", headers=admin, json={}).json()["role"] == "viewer"


def test_reject_deletes_application(client, admin):
    signup(client)
    uid = users(client, admin)["newbie"]["id"]
    assert client.post(f"/api/users/{uid}/reject", headers=admin).status_code == 204
    assert "newbie" not in users(client, admin)
    assert signup(client).status_code == 201  # 帳號可以再申請
    admin_id = users(client, admin)["admin"]["id"]
    assert client.post(f"/api/users/{admin_id}/reject", headers=admin).status_code == 409  # 不是申請中的不能用這個刪


def test_signup_validation_and_limits(client, admin):
    assert signup(client, "admin").status_code == 409
    assert signup(client, "a").status_code == 422
    assert signup(client, "bad name").status_code == 422
    assert signup(client, "shorty", password="1234567").status_code == 422
    for i in range(4):
        signup(client, f"user{i}")
    assert signup(client, "user9").status_code == 429  # 同一 IP 每小時 5 次


def test_signup_can_be_disabled(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "allow_signup", False)
    assert client.get("/api/auth/config").json()["allow_signup"] is False
    assert signup(client).status_code == 403
    monkeypatch.setattr(get_settings(), "allow_signup", True)
    monkeypatch.setattr(get_settings(), "ldap_enabled", True)  # AD 登入時由 AD 自動建帳號
    assert signup(client).status_code == 403


def test_admin_created_account_must_change_password(client, admin):
    r = client.post(
        "/api/users",
        headers=admin,
        json={"username": "bob", "display_name": "Bob", "password": "initial-pw", "role": "engineer"},
    )
    assert r.status_code == 201
    bob = login(client, "bob", "initial-pw")
    me = client.get("/api/auth/me", headers=bob)
    assert me.status_code == 200 and me.json()["must_change_password"] is True
    r = client.get("/api/documents", headers=bob)
    assert r.status_code == 403 and r.json()["detail"] == "請先修改密碼"
    assert client.post("/api/auth/change-password", headers=bob, json={"old_password": "wrong", "new_password": "bob-own-pw"}).status_code == 400
    assert client.post("/api/auth/change-password", headers=bob, json={"old_password": "initial-pw", "new_password": "initial-pw"}).status_code == 422
    assert client.post("/api/auth/change-password", headers=bob, json={"old_password": "initial-pw", "new_password": "bob-own-pw"}).status_code == 200
    assert client.get("/api/documents", headers=bob).status_code == 200
    assert do_login(client, "bob", "initial-pw").status_code == 401
    assert do_login(client, "bob", "bob-own-pw").status_code == 200


def test_forgot_password_flow(client, admin, make_user):
    make_user("bob")
    r1 = client.post("/api/auth/forgot", json={"username": "bob", "note": "我是 Bob，分機 123"})
    r2 = client.post("/api/auth/forgot", json={"username": "ghost"})
    assert r1.status_code == r2.status_code == 200 and r1.json() == r2.json()  # 不透露帳號是否存在
    notes = [n for n in client.get("/api/notifications", headers=admin).json()["items"] if n["title"].startswith("重設密碼申請")]
    assert len(notes) == 1 and "分機 123" in notes[0]["body"]
    u = users(client, admin)["bob"]
    assert u["reset_requested_at"]
    # 舊密碼在管理員重設前仍可用
    assert do_login(client, "bob", "password123").status_code == 200

    r = client.post(f"/api/users/{u['id']}/reset-password", headers=admin)
    assert r.status_code == 200
    temp = r.json()["temporary_password"]
    assert len(temp) == 10 and not set(temp) & set("0O1lI")
    audit = client.get(f"/api/audit?action=reset_password&entity_id={u['id']}", headers=admin).json()["items"][0]
    assert temp not in str(audit["detail"])
    assert users(client, admin)["bob"]["reset_requested_at"] is None
    assert do_login(client, "bob", "password123").status_code == 401
    bob = login(client, "bob", temp)
    assert client.get("/api/documents", headers=bob).status_code == 403
    client.post("/api/auth/change-password", headers=bob, json={"old_password": temp, "new_password": "bob-new-pw"})
    assert client.get("/api/documents", headers=bob).status_code == 200


def test_reset_password_rules(client, admin, make_user):
    eng = make_user("eng")
    eng_id = users(client, admin)["eng"]["id"]
    admin_id = users(client, admin)["admin"]["id"]
    assert client.post(f"/api/users/{eng_id}/reset-password", headers=eng).status_code == 403
    assert client.post(f"/api/users/{admin_id}/reset-password", headers=admin).status_code == 409
    # 管理員在編輯畫面直接設密碼也要求本人改密碼
    client.patch(f"/api/users/{eng_id}", headers=admin, json={"password": "set-by-admin"})
    eng = login(client, "eng", "set-by-admin")
    assert client.get("/api/auth/me", headers=eng).json()["must_change_password"] is True


def test_update_me(client, make_user):
    eng = make_user("eng")
    r = client.patch("/api/auth/me", headers=eng, json={"email": "unit@co.local", "department": "電控課"})
    assert r.status_code == 200 and r.json()["email"] == "unit@co.local" and r.json()["department"] == "電控課"
    assert r.json()["role"] == "engineer"
    r = client.patch("/api/auth/me", headers=eng, json={"role": "admin"})  # 不能改自己的角色
    assert client.get("/api/auth/me", headers=eng).json()["role"] == "engineer"


def test_admin_sets_department_and_own_password(client, admin):
    r = client.post(
        "/api/users",
        headers=admin,
        json={"username": "dept1", "display_name": "部門一", "password": "temp-pass-1", "department": "機構課"},
    )
    assert r.status_code == 201 or r.status_code == 200, r.text
    assert r.json()["department"] == "機構課"
    uid = r.json()["id"]
    assert client.patch(f"/api/users/{uid}", headers=admin, json={"department": "電控課"}).json()["department"] == "電控課"
    # 管理員改自己的密碼不會被要求再改一次
    me = client.get("/api/auth/me", headers=admin).json()
    r = client.patch(f"/api/users/{me['id']}", headers=admin, json={"password": "admin-new-pw-1"})
    assert r.status_code == 200 and r.json()["must_change_password"] is False

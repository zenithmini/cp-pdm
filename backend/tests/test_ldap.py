"""P9：AD／LDAP 登入與同步（用 ldap3 的 MOCK_SYNC 假目錄模擬 AD）。"""

import pytest
from conftest import login
from ldap3 import MOCK_SYNC, OFFLINE_AD_2012_R2, Connection, Server

from app.config import get_settings, production_problems
from app.services import ldap_auth

BASE = "DC=co,DC=local"
SVC = f"CN=svc-pdm,OU=Service,{BASE}"
G_ADMIN = f"CN=PDM-Admins,OU=Groups,{BASE}"
G_ENG = f"CN=PDM-Engineers,OU=Groups,{BASE}"
G_VIEW = f"CN=PDM-Viewers,OU=Groups,{BASE}"
G_DEPT = f"CN=Mech-Dept,OU=Groups,{BASE}"  # 巢狀：部門群組放在工程師群組裡
G_QA = f"CN=QA-Team,OU=Groups,{BASE}"


def dn(cn):
    return f"CN={cn},OU=Users,{BASE}"


class FakeAD:
    def __init__(self):
        self.server = Server("fake-ad", get_info=OFFLINE_AD_2012_R2)
        self.conn = Connection(self.server, user=SVC, password="svcpw", client_strategy=MOCK_SYNC)
        self.add(SVC, {"objectClass": ["top", "user"], "sAMAccountName": "svc-pdm", "userPassword": "svcpw"})
        self.groups: dict[str, list[str]] = {}
        for g in (G_ADMIN, G_ENG, G_VIEW, G_DEPT, G_QA):
            self.groups[g] = []
        self.users: dict[str, dict] = {}
        self.down = False

    def add(self, d, attrs):
        self.conn.strategy.add_entry(d, attrs)

    def user(self, sam, name, groups=(), mail=None, password="pw", uac=512):
        d = dn(name)
        self.users[d] = {
            "objectClass": ["top", "person", "organizationalPerson", "user"],
            "sAMAccountName": sam,
            "displayName": name,
            "mail": mail or f"{sam}@co.local",
            "userPassword": password,
            "userAccountControl": uac,
        }
        for g in groups:
            self.groups[g].append(d)
        return d

    def nest(self, child, parent):
        self.groups[parent].append(child)

    def publish(self):
        """把使用者與群組寫進假目錄（memberOf 依群組成員自動計算）。"""
        for d in [*self.users, *self.groups]:
            self.conn.strategy.remove_entry(d)
        for d, attrs in self.users.items():
            member_of = [g for g, ms in self.groups.items() if d in ms]
            self.add(d, {**attrs, "memberOf": member_of} if member_of else attrs)
        for g, ms in self.groups.items():
            self.add(g, {"objectClass": ["top", "group"], "cn": g.split(",")[0][3:], **({"member": ms} if ms else {})})


@pytest.fixture
def ad(monkeypatch):
    fake = FakeAD()
    s = get_settings()
    for k, v in {
        "ldap_enabled": True,
        "ldap_url": "ldaps://fake-ad",
        "ldap_bind_dn": SVC,
        "ldap_bind_password": "svcpw",
        "ldap_base_dn": BASE,
        "ldap_admin_group": G_ADMIN,
        "ldap_engineer_group": G_ENG,
        "ldap_viewer_group": G_VIEW,
        "ldap_domain_hint": "CO",
    }.items():
        monkeypatch.setattr(s, k, v)
    monkeypatch.setattr(ldap_auth, "STRATEGY", MOCK_SYNC)

    def server():
        if fake.down:
            from ldap3.core.exceptions import LDAPSocketOpenError

            raise LDAPSocketOpenError("connection refused")
        return fake.server

    monkeypatch.setattr(ldap_auth, "_server", server)
    return fake


def ad_login(client, username, password="pw"):
    return client.post("/api/auth/login", data={"username": username, "password": password})


def users_by_name(client, admin):
    return {u["username"]: u for u in client.get("/api/users", headers=admin).json()}


def test_first_ad_login_creates_account(client, admin, ad):
    ad.user("amy", "王小美", [G_ENG])
    ad.publish()
    assert client.get("/api/auth/config").json() == {"ldap_enabled": True, "domain_hint": "CO", "allow_signup": False, "trial": False}

    r = ad_login(client, "CO\\Amy")
    assert r.status_code == 200, r.text
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"}).json()
    assert (me["username"], me["display_name"], me["email"], me["role"]) == ("amy", "王小美", "amy@co.local", "engineer")
    assert me["auth_source"] == "ldap" and me["synced_at"]
    # 其他寫法也是同一個人
    assert ad_login(client, "amy@co.local").status_code == 200
    assert ad_login(client, "AMY").status_code == 200
    assert len([u for u in users_by_name(client, admin) if u == "amy"]) == 1
    audit = client.get("/api/audit?entity_type=user&action=create", headers=admin).json()["items"]
    assert audit[0]["detail"]["source"] == "AD"


def test_wrong_password_and_empty_password(client, admin, ad):
    ad.user("amy", "王小美", [G_ENG])
    ad.publish()
    assert ad_login(client, "amy", "bad").status_code == 401
    assert ad_login(client, "amy", "").status_code in (401, 422)
    assert ad_login(client, "nobody", "pw").status_code == 401
    audit = client.get("/api/audit?action=login_failed", headers=admin).json()
    assert audit["total"] >= 2


def test_lockout_applies_to_ad_logins(client, ad):
    ad.user("amy", "王小美", [G_ENG])
    ad.publish()
    for _ in range(get_settings().login_max_failures):
        ad_login(client, "amy", "bad")
    assert ad_login(client, "amy").status_code == 429


def test_not_in_role_group_is_denied(client, admin, ad):
    ad.user("bob", "Bob", [G_QA])
    ad.publish()
    r = ad_login(client, "bob")
    assert r.status_code == 403 and "沒有 PDM 使用權限" in r.json()["detail"]
    assert "bob" not in users_by_name(client, admin)
    assert client.get("/api/audit?action=login_denied", headers=admin).json()["total"] == 1


def test_role_priority_and_nested_groups(client, admin, ad):
    ad.user("boss", "Boss", [G_ADMIN, G_VIEW])
    ad.user("carl", "Carl", [G_DEPT])  # 只在部門群組，部門群組在工程師群組裡
    ad.nest(G_DEPT, G_ENG)
    ad.publish()
    assert ad_login(client, "boss").status_code == 200
    assert ad_login(client, "carl").status_code == 200
    u = users_by_name(client, admin)
    assert u["boss"]["role"] == "admin" and u["carl"]["role"] == "engineer"


def test_nested_groups_can_be_turned_off(client, admin, ad, monkeypatch):
    monkeypatch.setattr(get_settings(), "ldap_nested_groups", False)
    ad.user("carl", "Carl", [G_DEPT])
    ad.nest(G_DEPT, G_ENG)
    ad.publish()
    assert ad_login(client, "carl").status_code == 403


def test_ad_unavailable_local_admin_still_works(client, ad):
    ad.user("amy", "王小美", [G_ENG])
    ad.publish()
    ad.down = True
    r = ad_login(client, "amy")
    assert r.status_code == 503 and "AD" in r.json()["detail"]
    assert client.post("/api/auth/login", data={"username": "admin", "password": "admin123"}).status_code == 200


def test_wrong_service_password_is_unavailable(client, ad, monkeypatch):
    ad.user("amy", "王小美", [G_ENG])
    ad.publish()
    monkeypatch.setattr(get_settings(), "ldap_bind_password", "wrong")
    assert ad_login(client, "amy").status_code == 503


def test_filter_injection_is_escaped(client, ad):
    ad.user("amy", "王小美", [G_ENG])
    ad.publish()
    for name in ["*", "am*", "amy)(sAMAccountName=*", "*)(objectClass=*"]:
        assert ad_login(client, name).status_code == 401, name


def test_ldap_account_fields_are_managed_by_ad(client, admin, ad):
    ad.user("amy", "王小美", [G_ENG])
    ad.publish()
    ad_login(client, "amy")
    uid = users_by_name(client, admin)["amy"]["id"]
    for body in ({"password": "newpassword1"}, {"role": "admin"}, {"display_name": "x"}):
        assert client.patch(f"/api/users/{uid}", headers=admin, json=body).status_code == 409
    # 管理員手動停用：AD 登入成功也進不來，同步也不會恢復
    assert client.patch(f"/api/users/{uid}", headers=admin, json={"is_active": False}).status_code == 200
    assert ad_login(client, "amy").status_code == 401
    client.post("/api/system/ldap-sync", headers=admin)
    assert users_by_name(client, admin)["amy"]["is_active"] is False
    assert client.patch(f"/api/users/{uid}", headers=admin, json={"is_active": True}).status_code == 200
    assert ad_login(client, "amy").status_code == 200


def test_mapped_group_members_follow_ad(client, admin, ad):
    ad.user("amy", "王小美", [G_ENG, G_QA])
    ad.user("dan", "Dan", [G_ENG])
    ad.publish()
    ad_login(client, "amy")
    ad_login(client, "dan")
    dan_id = users_by_name(client, admin)["dan"]["id"]
    # 設定對應時立即帶入成員；手動成員清單被忽略
    r = client.post("/api/groups", headers=admin, json={"name": "品保", "ldap_group": G_QA, "member_ids": [dan_id]})
    assert r.status_code == 201, r.text
    assert [m["username"] for m in r.json()["members"]] == ["amy"]
    manual = client.post("/api/groups", headers=admin, json={"name": "手動群組", "member_ids": [dan_id]}).json()

    # AD 調整：amy 離開 QA、dan 加入 → 登入時同步
    ad.groups[G_QA] = [dn("Dan")]
    ad.publish()
    ad_login(client, "amy")
    ad_login(client, "dan")
    groups = {g["name"]: g for g in client.get("/api/groups", headers=admin).json()}
    assert [m["username"] for m in groups["品保"]["members"]] == ["dan"]
    assert groups["品保"]["ldap_group"] == G_QA
    assert [m["username"] for m in groups["手動群組"]["members"]] == ["dan"]  # 沒有對應的不受影響
    assert manual["ldap_group"] is None


def test_sync_all_creates_and_disables(client, admin, ad):
    ad.user("amy", "王小美", [G_ENG])
    ad.user("eve", "Eve", [G_VIEW])
    ad.user("gone", "Gone", [G_ENG])
    ad.publish()
    assert ad_login(client, "gone").status_code == 200
    gone_token = {"Authorization": f"Bearer {ad_login(client, 'gone').json()['access_token']}"}
    client.cookies.clear()

    r = client.post("/api/system/ldap-sync", headers=admin)
    assert r.status_code == 200, r.text
    assert r.json()["created"] == 2
    u = users_by_name(client, admin)
    assert u["eve"]["role"] == "viewer" and u["eve"]["auth_source"] == "ldap"

    # gone 被移出群組、eve 在 AD 被停用 → 同步後停用，舊登入立即失效
    ad.groups[G_ENG] = [dn("王小美")]
    ad.users[dn("Eve")]["userAccountControl"] = 514
    ad.publish()
    r = client.post("/api/system/ldap-sync", headers=admin).json()
    assert r["disabled"] == 2
    u = users_by_name(client, admin)
    assert u["gone"]["is_active"] is False and u["eve"]["is_active"] is False and u["amy"]["is_active"] is True
    assert client.get("/api/auth/me", headers=gone_token).status_code == 401

    status = {i["key"]: i for i in client.get("/api/system/status", headers=admin).json()["items"]}
    assert status["ldap"]["status"] == "ok"


def test_sync_aborts_without_disabling_when_ad_down(client, admin, ad):
    ad.user("amy", "王小美", [G_ENG])
    ad.publish()
    ad_login(client, "amy")
    ad.down = True
    r = client.post("/api/system/ldap-sync", headers=admin)
    assert r.status_code == 503
    assert users_by_name(client, admin)["amy"]["is_active"] is True
    status = {i["key"]: i for i in client.get("/api/system/status", headers=admin).json()["items"]}
    assert status["ldap"]["status"] == "error"


def test_convert_local_account_to_ad(client, admin, ad, make_user):
    make_user("amy")  # 既有本機帳號，同名
    ad.user("amy", "王小美", [G_ENG], password="adpw")
    ad.publish()
    # 本機帳號仍用本機密碼，AD 密碼無效
    assert ad_login(client, "amy", "adpw").status_code == 401
    assert ad_login(client, "amy", "password123").status_code == 200
    uid = users_by_name(client, admin)["amy"]["id"]
    r = client.post(f"/api/users/{uid}/use-ldap", headers=admin)
    assert r.status_code == 200, r.text
    assert r.json()["auth_source"] == "ldap" and r.json()["display_name"] == "王小美"
    assert ad_login(client, "amy", "password123").status_code == 401
    assert ad_login(client, "amy", "adpw").status_code == 200
    # 不能轉換自己；AD 沒有的帳號不能轉
    admin_id = users_by_name(client, admin)["admin"]["id"]
    assert client.post(f"/api/users/{admin_id}/use-ldap", headers=admin).status_code == 409
    make_user("zed")
    zed = users_by_name(client, admin)["zed"]["id"]
    assert client.post(f"/api/users/{zed}/use-ldap", headers=admin).status_code == 404


def test_test_ldap_endpoint(client, admin, ad, make_user):
    ad.user("amy", "王小美", [G_DEPT])
    ad.nest(G_DEPT, G_ENG)
    ad.publish()
    r = client.post("/api/system/test-ldap", headers=admin, json={"username": "CO\\amy"}).json()
    assert r["service_bind"] and r["found"] and r["role"] == "engineer"
    assert G_ENG.lower() in r["groups"]
    eng = make_user("eng")
    assert client.post("/api/system/test-ldap", headers=eng, json={"username": "amy"}).status_code == 403
    ad.down = True
    assert client.post("/api/system/test-ldap", headers=admin, json={"username": "amy"}).json()["service_bind"] is False


def test_ldap_disabled_by_default(client, admin):
    assert client.get("/api/auth/config").json()["ldap_enabled"] is False
    assert client.post("/api/system/ldap-sync", headers=admin).status_code == 409
    r = client.post("/api/groups", headers=admin, json={"name": "x", "ldap_group": G_QA})
    assert r.status_code == 409
    status = {i["key"]: i for i in client.get("/api/system/status", headers=admin).json()["items"]}
    assert status["ldap"]["message"].startswith("未啟用")


def test_production_checks_for_ldap():
    s = get_settings().model_copy(
        update={
            "env": "production",
            "secret_key": "x" * 40,
            "admin_password": "S0mething-Strong",
            "ldap_enabled": True,
            "ldap_url": "ldap://dc01",
            "ldap_base_dn": BASE,
        }
    )
    problems = production_problems(s)
    assert any("ldaps" in p for p in problems)
    assert any("角色群組" in p for p in problems)
    ok = s.model_copy(update={"ldap_url": "ldaps://dc01,ldaps://dc02", "ldap_engineer_group": G_ENG})
    assert not [p for p in production_problems(ok) if "AD" in p or "LDAP" in p]


def test_local_login_unchanged(client):
    assert login(client)  # 初始管理員是本機帳號

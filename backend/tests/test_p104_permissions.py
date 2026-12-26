"""P104 職務權限：模組等級、待設定職務、批次指定、跨模組過濾、登記完整性。"""

import io
import re
from pathlib import Path

import pytest
from fastapi.routing import APIRoute

from app.db import SessionLocal
from app.main import app
from app.models import Notification
from app.services import permissions as P

pytestmark = pytest.mark.job_permissions
NAV = Path(__file__).resolve().parents[2] / "frontend/src/lib/nav.tsx"


def ok(r, code=200):
    assert r.status_code == code, r.text
    return r.json() if r.content else None


def uid(client, h):
    return ok(client.get("/api/auth/me", headers=h))["id"]


def job(client, admin, name, perms, *members):
    return ok(client.post("/api/groups", headers=admin, json={"name": name, "permissions": perms, "member_ids": list(members)}), 201)


def test_every_api_is_registered():
    """新增 API 檔時要在 ROUTER_MODULE 登記；例外清單的路徑都要真的存在。"""
    routes = [(r.endpoint.__module__, m, r.path) for r in app.routes if isinstance(r, APIRoute) for m in r.methods]
    missing = {mod for mod, m, p in routes if P.route_module(mod, m, p) is None}
    assert not missing
    assert {P.route_module(*r) for r in routes} <= {*P.MODULES, P.COMMON, P.ACCOUNT}
    paths = {(m, p) for _, m, p in routes}
    for method, pat, _ in P.PATH_MODULE:
        assert any((method in ("*", m)) and re.fullmatch(pat, p) for m, p in paths), pat
    for pat in P.WRITE_AT_VIEW:
        assert any(m != "GET" and re.fullmatch(pat, p) for m, p in paths), pat


def test_nav_matches_page_modules():
    """前端選單的 module 要和後端 PAGE_MODULE 一致。"""
    nav = {}
    for line in NAV.read_text(encoding="utf-8").splitlines():
        if m := re.search(r'href: "([^"?]+)', line):
            mod = re.search(r'module: "(\w+)"', line)
            nav[m[1]] = mod[1] if mod else None
    assert len(nav) > 50
    for href, mod in nav.items():
        assert mod == P.PAGE_MODULE.get(href), href
    assert set(P.PAGE_MODULE) - set(nav) == set()


def test_templates_are_valid():
    for t in P.TEMPLATES:
        assert P.clean(t["permissions"]) and set(t["permissions"]) <= set(P.MODULES)


def test_pending_user_only_account(client, admin, make_user):
    eng = make_user("eng1")
    me = ok(client.get("/api/auth/me", headers=eng))
    assert me["needs_job"] and me["permissions"] == {} and me["jobs"] == []
    for path in ("/api/documents", "/api/projects", "/api/dashboard/me", "/api/users", "/api/notifications", "/api/feedback"):
        r = client.get(path, headers=eng)
        assert r.status_code == 403 and "還沒有設定職務" in r.json()["detail"], path
        assert r.headers["X-PDM-No-Permission"] == "1"
    ok(client.patch("/api/auth/me", headers=eng, json={"email": "e@x.com"}))
    # 只用於審核流程的群組不算職務
    job(client, admin, "審核甲", {}, me["id"])
    assert ok(client.get("/api/auth/me", headers=eng))["needs_job"]


def test_assign_job_and_password_kept(client, admin, make_user):
    a, b = make_user("eng1"), make_user("eng2")
    ids = [uid(client, a), uid(client, b)]
    assert ok(client.get("/api/dashboard/me", headers=admin))["users_need_job"] == 2
    empty = job(client, admin, "空群組", {})
    assert client.post("/api/users/assign-job", headers=admin, json={"user_ids": ids, "group_id": empty["id"]}).status_code == 409
    g = job(client, admin, "工程師", {"documents": "edit"})
    assert client.post("/api/users/assign-job", headers=a, json={"user_ids": ids, "group_id": g["id"]}).status_code == 403
    out = ok(client.post("/api/users/assign-job", headers=admin, json={"user_ids": ids, "group_id": g["id"]}))
    assert [u["jobs"] for u in out] == [["工程師"], ["工程師"]] and not any(u["needs_job"] for u in out)
    ok(client.post("/api/users/assign-job", headers=admin, json={"user_ids": ids, "group_id": g["id"]}))  # 重複指定不會出錯
    assert client.post("/api/auth/login", data={"username": "eng1", "password": "password123"}).status_code == 200
    client.cookies.clear()
    ok(client.get("/api/documents", headers=a))
    assert ok(client.get("/api/dashboard/me", headers=admin))["users_need_job"] == 0


def test_levels(client, admin, make_user):
    eng = make_user("eng1")
    g = job(client, admin, "看料件", {"parts": "view"}, uid(client, eng))
    vendor = {"code": "V1", "name": "甲廠"}
    ok(client.get("/api/vendors", headers=eng))
    r = client.post("/api/vendors", headers=eng, json=vendor)
    assert r.status_code == 403 and "料件與供應商" in r.json()["detail"] and "編輯" in r.json()["detail"]
    assert client.get("/api/documents", headers=eng).status_code == 403
    ok(client.get("/api/projects", headers=eng))  # 下拉選單來源
    ok(client.put(f"/api/groups/{g['id']}", headers=admin,
                  json={"name": "看料件", "member_ids": [uid(client, eng)], "permissions": {"parts": "edit", "quality": "none"}}))
    assert ok(client.get("/api/auth/me", headers=eng))["permissions"] == {"parts": "edit"}
    ok(client.post("/api/vendors", headers=eng, json=vendor), 201)
    # 沒送 permissions 就不變更；不認得的模組擋下
    ok(client.put(f"/api/groups/{g['id']}", headers=admin, json={"name": "料件", "member_ids": [uid(client, eng)]}))
    assert ok(client.get("/api/auth/me", headers=eng))["permissions"] == {"parts": "edit"}
    assert client.put(f"/api/groups/{g['id']}", headers=admin, json={"name": "料件", "permissions": {"xx": "view"}}).status_code == 422
    log = ok(client.get("/api/audit", headers=admin, params={"entity_type": "group"}))
    assert "before" in str(log) and "parts" in str(log)


def test_highest_level_and_role_ceiling(client, admin, make_user):
    eng, viewer = make_user("eng1"), make_user("v1", "viewer")
    ids = [uid(client, eng), uid(client, viewer)]
    job(client, admin, "甲", {"parts": "view", "documents": "edit"}, *ids)
    job(client, admin, "乙", {"parts": "manage"}, *ids)
    assert ok(client.get("/api/auth/me", headers=eng))["permissions"] == {"documents": "edit", "parts": "manage"}
    ok(client.post("/api/vendors", headers=eng, json={"code": "V1", "name": "甲廠"}), 201)
    assert client.post("/api/vendors", headers=viewer, json={"code": "V2", "name": "乙廠"}).status_code == 403  # 檢視者仍受原本角色限制
    assert ok(client.get("/api/auth/me", headers=admin))["permissions"] == P.FULL


def test_read_only_post_allowed_at_view(client, admin, make_user):
    eng = make_user("eng1")
    job(client, admin, "看計算", {"design": "view"}, uid(client, eng))
    r = client.post("/api/fmeas/ap", headers=eng, json={"s": 9, "o": 5, "d": 5})
    assert r.status_code != 403, r.text
    assert client.post("/api/lessons", headers=eng, json={}).status_code == 403


def test_view_only_flags_and_role_not_saved(client, admin, make_user):
    """只能看的模組，畫面用的 can_edit 也要是 False；而且不會把角色寫回資料庫。"""
    eng = make_user("eng1")
    g = job(client, admin, "看量具", {"quality": "view"}, uid(client, eng))
    assert ok(client.get("/api/gauges/meta", headers=eng))["can_edit"] is False
    ok(client.get("/api/gauges", headers=eng))
    assert next(u for u in ok(client.get("/api/users", headers=admin)) if u["username"] == "eng1")["role"] == "engineer"
    ok(client.put(f"/api/groups/{g['id']}", headers=admin,
                  json={"name": "量具", "member_ids": [uid(client, eng)], "permissions": {"quality": "edit"}}))
    assert ok(client.get("/api/gauges/meta", headers=eng))["can_edit"] is True


def test_cross_module_filters(client, admin, make_user):
    ok(client.post("/api/projects", headers=admin, json={"code": "P1", "name": "轉台"}), 201)
    sales = make_user("sales1")
    sid = uid(client, sales)
    job(client, admin, "業務", {"design": "view", "reports": "view", "projects": "view", "ai": "view", "service": "view"}, sid)
    # 知識搜尋只列得出有權限的來源
    keys = {s["key"] for s in ok(client.get("/api/knowledge/sources", headers=sales))}
    assert keys == {"calc", "mech", "lesson", "fmea", "cam", "field"}
    assert len(ok(client.get("/api/knowledge/sources", headers=admin))) == 12
    doc = client.post("/api/documents", headers=admin, data={"number": "RTB9", "title": "機密外殼", "doc_type": "other"},
                      files={"file": ("a.txt", io.BytesIO(b"x"), "text/plain")})
    ok(doc, 201)
    q = {"q": "機密外殼"}
    assert ok(client.get("/api/knowledge/search", headers=admin, params=q))["total"] >= 1
    assert ok(client.get("/api/knowledge/search", headers=sales, params=q))["total"] == 0
    r = client.post("/api/ai/ask", headers=sales, json={"question": "規範"})
    assert r.status_code == 403 and "圖面與文件" in r.json()["detail"]
    # 報表：看不到的部分標示出來
    s = ok(client.get("/api/reports/summary", headers=sales))
    assert s["hidden"] == ["圖面與文件", "審核與發行", "變更管理"]
    assert sum(s["trend"]["series"]["documents"]) == 0 and all(not p["unreleased"] for p in s["projects"])
    full = ok(client.get("/api/reports/summary", headers=admin))
    assert full["hidden"] == [] and sum(full["trend"]["series"]["documents"]) == 1
    assert client.get("/api/reports/export.xlsx", headers=sales).status_code == 200
    # 通知：看不到的模組不顯示，但資料保留
    with SessionLocal() as db:
        db.add_all([Notification(user_id=sid, title="圖面發行", link="/documents/1"),
                    Notification(user_id=sid, title="回報", link="/field-reports?id=1")])
        db.commit()
    page = ok(client.get("/api/notifications", headers=sales))
    assert [n["title"] for n in page["items"]] == ["回報"] and page["unread"] == 1
    ok(client.post("/api/notifications/read-all", headers=sales))
    with SessionLocal() as db:
        assert db.query(Notification).filter_by(title="圖面發行").one().read_at is None


def test_dashboard_filter(client, admin, make_user):
    eng = make_user("eng1")
    job(client, admin, "品保", {"quality": "edit"}, uid(client, eng))
    assert client.post("/api/documents", headers=eng, data={"number": "A1", "title": "a", "doc_type": "other"},
                       files={"file": ("a.txt", io.BytesIO(b"x"), "text/plain")}).status_code == 403
    d = ok(client.get("/api/dashboard/me", headers=eng))
    assert d["checkouts"] == [] and d["released"] == [] and d["users_need_job"] == 0
    # 首頁每個項目都要歸類，沒歸類的是個人項目
    personal = {"unread", "go_live", "feedback", "feedback_replies", "maintenance_due", "import_plans_due", "signoff_pending",
                "training_left", "training_confirm", "training_sign"}
    assert set(d["counts"]) - set(P.DASHBOARD) == personal
    assert {k for k, v in d.items() if isinstance(v, list)} - set(P.DASHBOARD) == {"delegations"}


def test_access_review_shows_permissions(client, admin, make_user):
    a, b = make_user("eng1"), make_user("eng2")
    ids = [uid(client, a), uid(client, b)]
    groups = ok(client.get("/api/groups", headers=admin))
    rv = next(g for g in groups if g["name"] == "審核人員")
    ok(client.put(f"/api/groups/{rv['id']}", headers=admin, json={"name": "審核人員", "member_ids": [ids[0]]}))
    job(client, admin, "品保", {"quality": "edit"}, ids[0])
    o = ok(client.get("/api/access-review/overview", headers=admin))
    rows = {r["username"]: r for r in o["rows"]}
    assert rows["eng1"]["permissions"] == ["品質管理：可編輯"] and rows["eng2"]["permissions"] == ["待設定職務"]
    codes = {c["code"] for c in ok(client.get("/api/access-review/checks", headers=admin))["items"]}
    assert {"missing_job", "approver_no_release"} <= codes


def test_new_signup_needs_job(client, admin):
    ok(client.post("/api/auth/signup", json={"username": "newbie", "display_name": "新人", "password": "password123"}), 201)
    u = next(x for x in ok(client.get("/api/users", headers=admin)) if x["username"] == "newbie")
    ok(client.post(f"/api/users/{u['id']}/approve", headers=admin, json={"role": "engineer"}))
    u = next(x for x in ok(client.get("/api/users", headers=admin)) if x["username"] == "newbie")
    assert u["needs_job"]


def test_qr_lookup_like_anonymous_without_documents(client, admin, make_user):
    from tests.test_transmittals import release, upload

    doc = upload(client, admin, "RTB8800")
    release(client, admin, doc)
    token = ok(client.get(f"/api/documents/{doc['id']}", headers=admin))["latest_version"]["qr_token"]
    eng = make_user("eng1")
    anon = ok(client.get(f"/api/qr/{token}"))
    assert ok(client.get(f"/api/qr/{token}", headers=eng)) == anon
    job(client, admin, "看圖", {"documents": "view"}, uid(client, eng))
    assert ok(client.get(f"/api/qr/{token}", headers=eng)) != anon

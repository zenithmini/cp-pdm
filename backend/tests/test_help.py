# ruff: noqa: E501
"""P69：說明中心。"""

from pathlib import Path

from tests.test_calcs import ok
from tests.test_go_live import PNG

FRONT = Path(__file__).resolve().parents[2] / "frontend" / "src" / "app"


def slugs(r):
    return [a["slug"] for a in r["items"]]


def test_defaults_visibility_search_and_read(client, admin, make_user):
    from app import help_defaults as d

    eng = make_user("eng")
    view = make_user("view", role="viewer")
    boss = make_user("boss")
    me_boss = ok(client.get("/api/auth/me", headers=boss))
    ok(client.post("/api/groups", headers=admin, json={"name": "設計主管", "member_ids": [me_boss["id"]]}), 201)
    assert ok(client.get("/api/help", headers=eng))["items"] == []
    ok(client.post("/api/help/defaults", headers=eng), 403)
    r = ok(client.post("/api/help/defaults", headers=admin))
    assert r["added"] == len(d.ARTICLES) >= 20
    assert ok(client.post("/api/help/defaults", headers=admin)) == {"added": 0, "updated": 0, "kept": 0}
    # 對象
    e = slugs(ok(client.get("/api/help", headers=eng)))
    v = slugs(ok(client.get("/api/help", headers=view)))
    b = slugs(ok(client.get("/api/help", headers=boss)))
    assert "doc-checkout" in e and "admin-users" not in e and "flow-review" in e
    assert "doc-checkout" not in v and "start-search" in v and "admin-users" not in v and "flow-review" not in v
    assert "flow-review" in b  # 屬於群組＝審核者
    # 「全部」：一般使用者仍看不到管理員專用文章
    va = slugs(ok(client.get("/api/help?scope=all", headers=view)))
    assert "doc-checkout" in va and "admin-users" not in va
    ok(client.get("/api/help/admin-users", headers=view), 404)
    assert "admin-users" in slugs(ok(client.get("/api/help?scope=all", headers=admin)))
    # 搜尋（多個詞都要出現）、分類
    assert "flow-change" in slugs(ok(client.get("/api/help?q=ECN", headers=eng)))
    assert sorted(slugs(ok(client.get("/api/help?q=ECN 生效", headers=eng)))) == ["ecr-ai", "flow-change"]  # P90 影響分析也提到生效後
    assert set(a["category"] for a in ok(client.get("/api/help?category=calc", headers=eng))["items"]) == {"calc"}
    # 讀過
    a = ok(client.get("/api/help/flow-change", headers=eng))
    assert a["read"] is True and "## ECR" in a["body"]
    lst = ok(client.get("/api/help", headers=eng))["items"]
    assert next(x for x in lst if x["slug"] == "flow-change")["read"] is True
    assert next(x for x in lst if x["slug"] == "doc-number")["read"] is False
    ok(client.get("/api/help/flow-change", headers=eng))  # 重讀不重複記
    # 閱讀情形
    ok(client.get("/api/help/stats", headers=eng), 403)
    s = ok(client.get("/api/help/stats", headers=admin))
    assert next(x for x in s["articles"] if x["slug"] == "flow-change")["readers"] == 1
    ue = next(x for x in s["users"] if x["name"] == "Eng")
    assert ue["read"] == 1 and ue["required"] == len(e) and len(ue["unread"]) == len(e) - 1
    assert next(x for x in s["users"] if x["name"] == "Boss")["approver"] is True


def test_for_path(client, admin, make_user):
    eng = make_user("eng")
    view = make_user("view", role="viewer")
    ok(client.post("/api/help/defaults", headers=admin))

    def fp(h, path):
        a = ok(client.get("/api/help/for-path", headers=h, params={"path": path}))["article"]
        return a and a["slug"]

    assert fp(eng, "/numbers") == "doc-number"
    assert fp(eng, "/numbers?tab=list") == "doc-number"
    assert fp(eng, "/documents") == "start-search"  # 同分數取排序較前
    assert fp(eng, "/documents/12") == "doc-checkout"  # "/documents/" 只比對詳細頁，較長
    assert fp(eng, "/mech-calc/packs/3") == "calc-packs"
    assert fp(eng, "/mech-calc") == "calc-tools"
    assert fp(eng, "/go-live") is None  # 管理員專用
    assert fp(admin, "/go-live") == "admin-go-live"
    assert fp(view, "/documents/5") == "doc-download"  # 唯讀看不到簽出教學
    assert fp(eng, "/nothing-here") is None


def test_edit_upgrade_reset_images_and_permissions(client, admin, make_user, monkeypatch):
    from app import help_defaults as d

    eng = make_user("eng")
    ok(client.post("/api/help/defaults", headers=admin))
    items = ok(client.get("/api/help?scope=all", headers=admin))["items"]
    num = next(a for a in items if a["slug"] == "doc-number")
    chk = next(a for a in items if a["slug"] == "doc-checkout")
    # 自訂文章
    ok(client.post("/api/help", headers=eng, json={"slug": "x", "title": "x"}), 403)
    ok(client.post("/api/help", headers=admin, json={"slug": "Bad Slug", "title": "x"}), 422)
    c = ok(client.post("/api/help", headers=admin, json={"slug": "cnc-rules", "title": "加工廠送圖規則", "category": "flow", "audience": ["engineer"], "paths": ["transmittals"], "body": "內容"}), 201)
    assert c["paths"] == ["/transmittals"] and c["builtin"] is False
    ok(client.post("/api/help", headers=admin, json={"slug": "cnc-rules", "title": "x"}), 409)
    ok(client.put(f"/api/help/articles/{c['id']}", headers=admin, json={"audience": ["nobody"]}), 422)
    ok(client.put(f"/api/help/articles/{c['id']}", headers=admin, json={"published": False}))
    assert "cnc-rules" not in slugs(ok(client.get("/api/help?scope=all", headers=eng)))
    ok(client.get("/api/help/cnc-rules", headers=eng), 404)
    assert client.delete(f"/api/help/articles/{c['id']}", headers=admin).status_code == 204
    # 內建：不能刪；修改後標示 edited
    assert client.delete(f"/api/help/articles/{num['id']}", headers=admin).status_code == 409
    ok(client.put(f"/api/help/articles/{num['id']}", headers=eng, json={"body": "x"}), 403)
    a = ok(client.put(f"/api/help/articles/{num['id']}", headers=admin, json={"body": "公司自訂的圖號說明"}))
    assert a["edited"] is True and a["default"]["slug"] == "doc-number"
    ok(client.put(f"/api/help/articles/{chk['id']}", headers=admin, json={"sort": 999}))  # 只改排序不算改內容
    assert ok(client.get(f"/api/help/articles/{chk['id']}", headers=admin))["edited"] is False
    # 新版預設內容：沒改過的更新、改過的保留並標示
    new = [dict(x) for x in d.ARTICLES]
    for x in new:
        if x["slug"] in ("doc-number", "doc-checkout"):
            x["body"] = "新版：" + x["body"]
    monkeypatch.setattr(d, "ARTICLES", new)
    monkeypatch.setattr(d, "REV", d.REV + 1)
    from app.services import help as hs

    monkeypatch.setattr(hs, "DEFAULTS", {x["slug"]: x for x in new})
    assert ok(client.post("/api/help/defaults", headers=admin)) == {"added": 0, "updated": len(new) - 1, "kept": 1}
    assert ok(client.get("/api/help/doc-checkout", headers=eng))["body"].startswith("新版：")
    a = ok(client.get(f"/api/help/articles/{num['id']}", headers=admin))
    assert a["body"] == "公司自訂的圖號說明" and a["default_newer"] is True and a["default"]["body"].startswith("新版：")
    a = ok(client.post(f"/api/help/articles/{num['id']}/reset", headers=admin))
    assert a["body"].startswith("新版：") and a["edited"] is False and a["default_newer"] is False
    # 圖片
    im = ok(client.post("/api/help/images", headers=admin, files={"file": ("shot.png", PNG, "image/png")}), 201)
    assert client.get(im["url"], headers=eng).content == PNG
    ok(client.post("/api/help/images", headers=admin, files={"file": ("a.pdf", b"%PDF", "application/pdf")}), 422)
    ok(client.post("/api/help/images", headers=admin, files={"file": ("b.png", b"0" * (10 * 1024 * 1024 + 1), "image/png")}), 413)
    ok(client.post("/api/help/images", headers=eng, files={"file": ("shot.png", PNG, "image/png")}), 403)


def test_default_articles_are_valid():
    """每篇內建文章的對應頁面都存在、代號不重複、分類與對象正確。"""
    from app import help_defaults as d
    from app.services.help import AUDIENCES

    seen = set()
    for a in d.ARTICLES:
        assert a["slug"] not in seen
        seen.add(a["slug"])
        assert a["category"] in d.CATEGORIES and set(a["audience"]) <= set(AUDIENCES) and a["body"].strip()
        for p in a["paths"]:
            rel = p.strip("/")
            found = any((base / rel).is_dir() for base in (FRONT / "(main)", FRONT))
            assert found, f"{a['slug']} 的頁面 {p} 不存在"


def test_go_live_training_step(client, admin):
    ov = ok(client.post("/api/go-live/defaults", headers=admin))
    it = next(i for i in ov["items"] if i["code"] == "rollout.training") if "items" in ov else None
    if it is None:
        it = next(i for i in ok(client.get("/api/go-live", headers=admin))["items"] if i["code"] == "rollout.training")
    assert "說明中心" in it["steps"]


def test_migration_downgrade():
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import inspect

    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0054")
    assert "help_articles" not in inspect(engine).get_table_names()
    command.upgrade(cfg, "head")
    assert {"help_articles", "help_images", "help_reads"} <= set(inspect(engine).get_table_names())

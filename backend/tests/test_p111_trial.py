"""P111 試用版：只有試用機能產生與清空資料、每個職務都有事可做、每種狀態都有、重來後管理員密碼不變。"""

import re
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app import help_defaults
from app.config import get_settings
from app.db import SessionLocal
from app.models import AuditLog, Document, Project, SystemSetting, User
from app.security import hash_password, verify_password
from app.services import go_live
from app.storage import get_storage
from app.tools import trial

pytestmark = pytest.mark.job_permissions
PW = "trial-pw-2026"


def ok(r, code=200):
    assert r.status_code == code, r.text
    return r.json() if r.content else None


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(get_settings(), "trial", True)
    monkeypatch.setattr(get_settings(), "trial_password", PW)


def login(client, who, password=PW):
    r = ok(client.post("/api/auth/login", data={"username": who, "password": password}))
    client.cookies.clear()
    return {"Authorization": f"Bearer {r['access_token']}"}


def count(model) -> int:
    with SessionLocal() as db:
        return db.scalar(select(func.count(model.id)))


def test_refuses_on_a_real_system(client, admin, capsys, monkeypatch):
    """沒有試用標記：產生、清空、列帳號都拒絕，資料不變。"""
    monkeypatch.setattr(get_settings(), "trial_password", PW)
    ok(client.post("/api/projects", headers=admin, json={"code": "REAL", "name": "正式專案"}), 201)
    for argv in (["seed"], ["reset"], ["reset", "--empty"], ["accounts"]):
        assert trial.main(argv) == 1
        assert "拒絕執行" in capsys.readouterr().err
    assert count(Project) == 1 and count(User) == 1
    with pytest.raises(trial.TrialError):
        trial.wipe()
    assert ok(client.get("/api/system/notice", headers=admin))["trial"] is False
    assert client.get("/api/auth/config").json()["trial"] is False


def test_seed_does_not_mix_with_existing_data(client, admin, on, capsys, monkeypatch):
    ok(client.post("/api/projects", headers=admin, json={"code": "REAL", "name": "自己建立的專案"}), 201)
    assert trial.main(["seed"]) == 1 and "已經有資料" in capsys.readouterr().err
    assert count(User) == 1 and count(Project) == 1
    assert trial.main(["accounts"]) == 1  # 還沒有試用資料
    monkeypatch.setattr(get_settings(), "trial_password", "short")
    assert trial.main(["seed"]) == 1 and "至少 8 個字" in capsys.readouterr().err


def test_seed_gives_every_job_something_to_do(client, admin, on, capsys):
    assert trial.main(["seed"]) == 0
    out = capsys.readouterr().out
    assert PW in out and all(p[0] in out for p in trial.PEOPLE)
    assert ok(client.get("/api/system/notice", headers=admin))["trial"] is True
    assert client.get("/api/auth/config").json()["trial"] is True
    h = {p[0]: login(client, p[0]) for p in trial.PEOPLE}
    counts = {}
    for who, x in h.items():
        me = ok(client.get("/api/auth/me", headers=x))
        assert not me["must_change_password"] and not me["needs_job"] and len(me["jobs"]) == 1
        counts[who] = {k: v for k, v in ok(client.get("/api/dashboard/me", headers=x))["counts"].items() if v}
        assert counts[who].get("go_live"), who  # 每個人都有要試的項目
        assert set(counts[who]) - {"go_live", "unread"}, who  # 也都有要處理的事
    lead = counts["rd-lead"]
    assert lead["requests_to_dispatch"] == 2 and lead["orders_at_risk"] == 2 and lead["orders_wrong"] == 1
    assert lead["overtime_to_approve"] == 1 and lead["weekly_to_finalize"] == 1 and lead["pending"] == 2
    assert counts["eng1"]["inquiry_eval"] == 1 and counts["eng1"]["tasks_overdue"] >= 1 and counts["eng2"]["checkouts"] == 1
    assert counts["sales1"]["requests_to_confirm"] == 1 and counts["sales2"]["requests_need_info"] == 1
    assert counts["qa1"]["service_assigned"] == 1 and counts["shop1"]["quality_actions"] == 1

    # 需求單：每種狀態都有（退回的也是進行中）
    reqs = ok(client.get("/api/sales-requests", headers=h["sales-lead"], params={"tab": "all"}))["items"]
    assert {x["status"] for x in reqs} == {"waiting", "need_info", "doing", "confirming", "closed"}
    tasks = [ok(client.get(f"/api/tasks/{ok(client.get('/api/sales-requests/%d' % x['id'], headers=h['rd-lead']))['task']['id']}",
                           headers=h["rd-lead"])) for x in reqs if x["status"] == "doing"]
    assert any("總高" in t["rework"] for t in tasks)
    # 訂單：正常、可能延誤、已逾期、分批出貨、已出貨、待核對、要修改
    rows = {x["number"]: x for x in ok(client.get("/api/sales-orders", headers=h["sales-lead"], params={"tab": "all"}))["items"]}
    assert len(rows) == 8 and rows["TEST-1001"]["status"] == "shipped"
    assert {x["risk"] for x in rows.values()} == {"ok", "risk", "late"}
    assert {x["check_status"] for x in rows.values()} == {"ok", "pending", "wrong"}
    part = ok(client.get(f"/api/sales-orders/{rows['TEST-1002']['id']}", headers=h["sales1"]))
    ship = next(s for s in part["stages"] if s["key"] == "ship")
    assert ship["count"] == {"done": 1, "total": 3} and part["risk"] == "ok"
    # 業務只看得到自己的
    mine = ok(client.get("/api/sales-orders", headers=h["sales1"], params={"tab": "all"}))["items"]
    assert {x["customer"] for x in mine} == {"示範精機", "範例航太"}
    # 工作：完成、進行中、逾期、卡住都有
    ov = ok(client.get("/api/reports/work-overview", headers=h["rd-lead"]))
    assert "等客戶提供夾具" in str(ov) and len({p["code"] for p in ov["projects"]}) == 3
    # 完成的工作照排定日期完成，不會每一項都顯示逾期
    finished = [t for t in ok(client.get("/api/tasks?closed_days=60", headers=h["rd-lead"]))["items"] if t["status"] == "done" and t["project"]]
    assert len(finished) == 5 and not any(t["late"] for t in finished)
    # 圖面可以預覽與下載
    docs = ok(client.get("/api/documents", headers=h["eng1"]))
    assert docs["total"] == 12
    d = docs["items"][0]
    v = ok(client.get(f"/api/documents/{d['id']}/versions", headers=h["eng1"]))[0]
    assert client.get(f"/api/documents/{d['id']}/versions/{v['id']}/download", headers=h["eng1"]).content[:4] == b"%PDF"
    # 說明中心：每個人都看得到試用指南，提到的帳號與單號都存在；正式機的內建文章沒有這一篇
    for x in (admin, *h.values()):
        assert client.get("/api/help/trial-guide", headers=x).status_code == 200
    guide = ok(client.get("/api/help/trial-guide", headers=admin))["body"]
    assert all(p[0] in guide and p[1] in guide for p in trial.PEOPLE)
    assert set(re.findall(r"TEST-1\d{3}", guide)) <= set(rows) and set(re.findall(r"T[45]\d{3}A[A-Z]\d{4}", guide)) <= {
        x["doc_number"] for x in docs["items"]}
    assert "trial-guide" not in {a["slug"] for a in help_defaults.ARTICLES}
    # 已經有試用資料時不會再加一份
    assert trial.main(["seed"]) == 1 and "已經有試用資料" in capsys.readouterr().err
    assert trial.main(["accounts"]) == 0 and "rd-lead" in capsys.readouterr().out
    # 密碼不寫進資料庫
    with SessionLocal() as db:
        assert PW not in str([s.value for s in db.scalars(select(SystemSetting))]) + str([a.detail for a in db.scalars(select(AuditLog))])


def test_reset_clears_everything_but_the_admin_password(client, admin, on, capsys):
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.username == "admin"))
        u.password_hash, u.email, u.must_change_password = hash_password("changed-by-admin"), "it@example.com", False
        db.commit()
    # 任何資料都可以重來：這裡是同仁自己加的
    ok(client.post("/api/projects", headers=admin, json={"code": "MINE", "name": "試用時加的專案"}), 201)
    get_storage().put_bytes("objects/aa/old", b"old", "application/pdf")
    assert trial.main(["reset"]) == 0
    root = Path(get_storage().root)
    assert not (root / "objects/aa/old").exists()
    with SessionLocal() as db:
        assert "MINE" not in set(db.scalars(select(Project.code)))
        u = db.scalar(select(User).where(User.username == "admin"))
        assert verify_password("changed-by-admin", u.password_hash) and u.email == "it@example.com" and not u.must_change_password
        assert db.scalar(select(func.count(User.id))) == 1 + len(trial.PEOPLE)
    assert trial.main(["reset", "--empty"]) == 0
    assert "試用資料已建立" not in capsys.readouterr().out.split("清空資料")[-1]
    assert count(User) == 1 and count(Document) == 0 and trial.marker() is None and not list(root.iterdir())
    login(client, "admin", "changed-by-admin")


def test_dates_are_workdays():
    for today in (date(2027, 1, 1), date(2027, 1, 2), date(2027, 1, 3), date(2027, 2, 28)):  # 五、六、日、月底的星期日
        day = trial.Days(today)
        days = [date.fromisoformat(day(n)) for n in range(-30, 31)]
        assert all(d.weekday() < 5 for d in days) and days == sorted(days)
        assert date.fromisoformat(day(1)) > today > date.fromisoformat(day(-1))
        sat = date.fromisoformat(day.saturday())
        assert sat.weekday() == 5 and 0 < (sat - today).days <= 7


def test_content_is_fictional_and_items_exist():
    text = Path(trial.__file__).read_text(encoding="utf-8")
    for real in ("大同", "永進", "台中精機", "東台", "程泰", "亞崴", "友嘉", "上銀", "鴻海", "台積", "康普", "CAMPOWER", "漢翔", "和大"):
        assert real not in text, real
    codes = {i[0]: i for i in go_live.DEFAULT_ITEMS}
    assert set(trial.ASSIGN) <= set(codes) and set(trial.ASSIGN.values()) == {"admin", *(p[0] for p in trial.PEOPLE)}
    assert all(not codes[c][8] for c in trial.ASSIGN)  # 需要外部系統的項目不先指派
    assert {codes[c][1] for c in trial.ASSIGN} == {"pilot"}

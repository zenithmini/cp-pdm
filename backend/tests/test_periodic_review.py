"""P27：規範與型錄定期複審。"""

from datetime import date, datetime, timedelta, timezone

from app.services import periodic_review as pr
from tests.pdf_helpers import make_pdf

PDF = make_pdf(["螺栓鎖附規範\n"])


def upload(client, headers, number, title, doc_type):
    r = client.post(
        "/api/documents",
        headers=headers,
        data={"title": title, "doc_type": doc_type, "doc_number": number},
        files={"file": (f"{number}.pdf", PDF)},
    )
    assert r.status_code == 201, r.text
    return r.json()


def release(client, admin, doc):
    r = client.post(f"/api/documents/{doc['id']}/release", headers=admin)
    assert r.status_code == 200, r.text
    return r.json()


def get(client, headers, doc):
    return client.get(f"/api/documents/{doc['id']}", headers=headers).json()["periodic_review"]


def uid(client, admin, username):
    return next(u["id"] for u in client.get("/api/users", headers=admin).json() if u["username"] == username)


def notes(client, headers):
    return client.get("/api/notifications", headers=headers).json()["items"]


def backdate(doc_id, days):
    """把最新發行日往前移，模擬很久以前發行的文件。"""
    from app.db import SessionLocal
    from app.models import Document

    with SessionLocal() as s:
        d = s.get(Document, doc_id)
        d.latest_released_version.released_at = datetime.now(timezone.utc) - timedelta(days=days)
        pr.recompute(s, d)
        s.commit()


def test_add_months():
    assert pr.add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert pr.add_months(date(2024, 2, 29), 12) == date(2025, 2, 28)
    assert pr.add_months(date(2026, 11, 15), 2) == date(2027, 1, 15)
    assert pr.add_months(date(2026, 5, 1), 0) == date(2026, 5, 1)


def test_due_dates_confirm_and_revise(client, admin, make_user):
    eng = make_user("eng")
    viewer = make_user("viewer", role="viewer")
    std = upload(client, eng, "STD-001", "螺栓鎖附規範", "standard")
    cat = upload(client, eng, "CAT-001", "氣壓缸型錄", "catalog")
    drw = upload(client, eng, "RSH320AC0100", "主殼", "drawing_2d")
    assert get(client, eng, std)["status"] == "none" and get(client, eng, std)["due"] is None  # 未發行
    for d in (std, cat, drw):
        release(client, admin, d)
    today = pr.today()
    s = get(client, eng, std)
    assert s["status"] == "ok" and s["due"] == str(pr.add_months(today, 24)) and s["months_source"] == "default"
    assert s["owner"]["username"] == "eng"
    assert get(client, eng, cat)["due"] == str(pr.add_months(today, 12))
    assert get(client, eng, drw) is None  # 圖面不需複審

    # 很久以前發行：逾期
    backdate(cat["id"], 400)
    c = get(client, eng, cat)
    assert c["status"] == "overdue" and c["days_left"] < 0
    lst = client.get("/api/periodic-review", headers=eng, params={"status": "overdue"}).json()
    assert [x["id"] for x in lst["items"]] == [cat["id"]]
    assert client.get("/api/dashboard/me", headers=eng).json()["counts"]["periodic_review"] == 1
    assert client.get("/api/documents", headers=eng, params={"doc_type": "catalog"}).json()["items"][0]["periodic_review"]["status"] == "overdue"

    # 確認仍有效
    url = f"/api/documents/{cat['id']}/periodic-review"
    assert client.post(url + "/confirm", headers=viewer, json={"comment": "ok"}).status_code == 403
    assert client.post(url + "/confirm", headers=eng, json={"comment": " "}).status_code == 422
    r = client.post(url + "/confirm", headers=eng, json={"comment": "型號仍在產，規格未變"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["periodic_review"]["status"] == "ok" and out["periodic_review"]["due"] == str(pr.add_months(today, 12))
    assert out["history"][0]["result"] == "valid" and out["history"][0]["revision"] == "00"
    assert client.get("/api/dashboard/me", headers=eng).json()["counts"]["periodic_review"] == 0

    # 需改版：開新版次，狀態改版中；新版發行後從發行日重算
    backdate(std["id"], 800)
    r = client.post(f"/api/documents/{std['id']}/periodic-review/revise", headers=eng, json={"comment": "CNS 已改版"})
    assert r.status_code == 200, r.text
    assert r.json()["revision"] == "01" and r.json()["periodic_review"]["status"] == "revising"
    assert client.get("/api/periodic-review", headers=eng, params={"status": "revising"}).json()["total"] == 1
    assert client.post(f"/api/documents/{std['id']}/periodic-review/confirm", headers=eng, json={"comment": "x"}).status_code == 409
    release(client, admin, std)
    s = get(client, eng, std)
    assert s["status"] == "ok" and s["due"] == str(pr.add_months(today, 24))

    # 個別週期與負責人；0 = 不需複審
    r = client.put(url, headers=eng, json={"owner_id": uid(client, admin, "admin"), "months": 6})
    assert r.status_code == 200, r.text
    c = r.json()["periodic_review"]
    assert c["months"] == 6 and c["months_source"] == "custom" and c["owner"]["username"] == "admin"
    assert client.put(url, headers=eng, json={"owner_id": uid(client, admin, "viewer")}).status_code == 422
    assert client.put(url, headers=eng, json={"months": 0}).json()["periodic_review"]["status"] == "none"
    assert client.put(f"/api/documents/{drw['id']}/periodic-review", headers=eng, json={"months": 3}).status_code == 422

    # 作廢後不再複審
    client.put(url, headers=eng, json={})
    assert client.post(f"/api/documents/{cat['id']}/obsolete", headers=admin).status_code == 200
    assert get(client, eng, cat)["status"] == "none"

    actions = {x["action"] for x in client.get("/api/audit", headers=admin, params={"entity_type": "document"}).json()["items"]}
    assert {"periodic_review_confirm", "periodic_review_revise", "periodic_review_update"} <= actions


def test_revise_requires_ecn(client, admin, make_user, monkeypatch):
    from app.config import get_settings

    eng = make_user("eng")
    form = upload(client, eng, "FRM-001", "檢驗表", "form")
    release(client, admin, form)
    monkeypatch.setattr(get_settings(), "require_ecn_for_revise", True)
    r = client.post(f"/api/documents/{form['id']}/periodic-review/revise", headers=eng, json={"comment": "欄位要增加批號"})
    assert r.status_code == 200, r.text
    ecr = client.get(f"/api/changes/ecr/{r.json()['ecr_id']}", headers=eng).json()
    assert ecr["title"].startswith("定期複審：FRM-001 檢驗表") and "欄位要增加批號" in ecr["reason"]
    assert [d["id"] for d in ecr["documents"]] == [form["id"]] and ecr["status"] == "draft"
    assert client.get(f"/api/documents/{form['id']}", headers=eng).json()["state"] == "released"


def test_settings_and_reminders(client, admin, make_user):
    from app.db import SessionLocal

    eng = make_user("eng")
    cat = upload(client, eng, "CAT-001", "氣壓缸型錄", "catalog")
    release(client, admin, cat)
    assert client.put("/api/periodic-review/settings", headers=eng, json={}).status_code == 403
    assert client.put("/api/periodic-review/settings", headers=admin, json={"months": {"catalog": 200}}).status_code == 422
    r = client.put("/api/periodic-review/settings", headers=admin, json={"months": {"catalog": 1}, "remind_days": 10})
    assert r.status_code == 200 and r.json()["months"] == {"standard": 24, "form": 24, "catalog": 1}
    due = date.fromisoformat(get(client, eng, cat)["due"])
    assert due == pr.add_months(pr.today(), 1)

    def run(day):
        with SessionLocal() as s:
            out = pr.send_reminders(s, day)
            s.commit()
        return out

    assert run(due - timedelta(days=20))["periodic_review_due"] == 0  # 還沒到提醒期
    assert run(due - timedelta(days=5))["periodic_review_due"] == 1
    assert notes(client, eng)[0]["title"] == "即將複審：CAT-001 氣壓缸型錄"
    assert run(due - timedelta(days=4))["periodic_review_due"] == 0  # 只提醒一次
    out = run(due + timedelta(days=1))
    assert out["periodic_review_overdue"] == 1 and out["periodic_review_digest"] is True
    assert notes(client, eng)[0]["title"].startswith("逾期未複審")
    assert notes(client, admin)[0]["title"] == "1 份文件逾期未複審"
    assert run(due + timedelta(days=3)) == {"periodic_review_due": 0, "periodic_review_overdue": 0, "periodic_review_digest": False}
    assert run(due + timedelta(days=8))["periodic_review_overdue"] == 1  # 每 7 天一次

    # 確認並延長週期後，到期日往後移，不再提醒
    client.post(f"/api/documents/{cat['id']}/periodic-review/confirm", headers=eng, json={"comment": "仍有效"})
    client.put(f"/api/documents/{cat['id']}/periodic-review", headers=eng, json={"months": 2})
    assert run(due + timedelta(days=16)) == {"periodic_review_due": 0, "periodic_review_overdue": 0, "periodic_review_digest": False}

    # 關閉後全部不需複審
    client.put("/api/periodic-review/settings", headers=admin, json={"enabled": False})
    assert get(client, eng, cat)["status"] == "none"
    assert client.get("/api/periodic-review", headers=eng).json()["enabled"] is False


def test_migration_backfill_and_downgrade(client, admin):
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import SessionLocal, engine
    from app.main import ALEMBIC_INI
    from app.models import Document

    std = upload(client, admin, "STD-001", "螺栓鎖附規範", "standard")
    release(client, admin, std)
    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0020")
    assert "review_due" not in {c["name"] for c in inspect(engine).get_columns("documents")}
    assert "document_periodic_reviews" not in inspect(engine).get_table_names()
    command.upgrade(cfg, "head")
    with SessionLocal() as s:
        d = s.get(Document, std["id"])
        assert d.review_due is not None and abs((d.review_due - pr.add_months(pr.today(), 24)).days) <= 1

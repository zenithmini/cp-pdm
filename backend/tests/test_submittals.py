"""P30：廠商送審。"""

import io
import zipfile
from datetime import date, timedelta

import pytest
from openpyxl import load_workbook

from app.config import get_settings
from app.services import notify as notify_mod
from app.services import submittals
from tests.test_transmittals import notifications, recipient


@pytest.fixture
def mail(monkeypatch):
    sent = []
    monkeypatch.setattr(get_settings(), "smtp_host", "smtp.example.test")
    monkeypatch.setattr(notify_mod, "send_email", lambda to, subject, body, link="", raise_errors=False: sent.append((to, subject, body)))
    return sent


def uid(client, admin, username):
    return next(u["id"] for u in client.get("/api/users", headers=admin).json() if u["username"] == username)


def token_of(s):
    return s["portal"]["url"].rsplit("/s/", 1)[1]


def new(client, headers, rcp, reviewer_id, **kw):
    r = client.post("/api/submittals", headers=headers, json={"title": "馬達座製造圖", "recipient_id": rcp["id"], "reviewer_id": reviewer_id, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def submit(client, token, name="陳工", files=(("a.pdf", b"%PDF-1.4 a"), ("b.dwg", b"AC1032")), note=""):
    return client.post(f"/api/vendor/s/{token}/submit", data={"name": name, "note": note},
                       files=[("files", (n, d)) for n, d in files])


@pytest.fixture
def team(client, admin, make_user):
    eng = make_user("eng1")
    lead = make_user("lead")
    co = make_user("co")
    viewer = make_user("view1", role="viewer")
    return {"eng": eng, "lead": lead, "co": co, "viewer": viewer,
            "lead_id": uid(client, admin, "lead"), "co_id": uid(client, admin, "co"), "viewer_id": uid(client, admin, "view1")}


def test_create_link_and_email(client, admin, team, mail):
    eng = team["eng"]
    rcp = recipient(client, eng, email="pm@vendor.test")
    assert client.post("/api/submittals", headers=team["viewer"], json={}).status_code == 403
    assert client.post("/api/submittals", headers=eng, json={"title": "x", "recipient_id": rcp["id"]}).status_code == 422  # 沒主審
    assert client.post("/api/submittals", headers=eng,
                       json={"title": "x", "recipient_id": rcp["id"], "reviewer_id": team["viewer_id"]}).status_code == 422
    s = new(client, eng, rcp, team["lead_id"], spec_ref="RSH320AC0100", due_date="2027-01-10", co_reviewer_ids=[team["co_id"]])
    assert s["number"].startswith("SB-") and s["status"] == "waiting" and s["review_days"] == 7
    assert s["portal"]["state"] == "active" and s["portal"]["sent_at"] and len(token_of(s)) == 24
    assert len(mail) == 1 and mail[0][0] == "pm@vendor.test" and s["portal"]["url"] in mail[0][2] and "2027-01-10" in mail[0][2]
    assert [c["name"] for c in s["co_reviewers"]] == ["Co"] and s["reviewer"]["name"] == "Lead"

    # 沒有 Email：不寄、手動寄 422
    other = recipient(client, eng, "乙廠")
    s2 = new(client, eng, other, team["lead_id"])
    assert s2["portal"]["sent_at"] is None and len(mail) == 1
    assert client.post(f"/api/submittals/{s2['id']}/portal", headers=eng, json={"action": "send"}).status_code == 422

    assert client.put("/api/submittals/settings", headers=eng, json={}).status_code == 403
    assert client.put("/api/submittals/settings", headers=admin, json={"review_days": 0}).status_code == 422
    cfg = client.put("/api/submittals/settings", headers=admin, json={"enabled": True, "review_days": 5, "expire_days": 30, "auto_email": False}).json()
    assert cfg["review_days"] == 5
    s3 = new(client, eng, rcp, team["lead_id"])
    assert s3["review_days"] == 5 and s3["portal"]["sent_at"] is None and len(mail) == 1


def test_full_review_cycle(client, admin, team, mail):
    eng, lead, co = team["eng"], team["lead"], team["co"]
    rcp = recipient(client, eng, email="pm@vendor.test")
    s = new(client, eng, rcp, team["lead_id"], co_reviewer_ids=[team["co_id"]])
    token = token_of(s)

    client.cookies.clear()
    v = client.get(f"/api/vendor/s/{token}").json()
    assert v["can_submit"] and v["rounds"] == [] and v["title"] == "馬達座製造圖" and "reviewer" not in v
    assert submit(client, token, name="").status_code == 422
    assert submit(client, token, files=()).status_code == 422
    r = submit(client, token, note="第一次送審")
    assert r.status_code == 200, r.text
    v = r.json()
    assert v["status"] == "reviewing" and not v["can_submit"] and len(v["rounds"][0]["files"]) == 2
    assert submit(client, token).status_code == 409  # 審查中不能再送
    assert any("廠商送審" in n["title"] for n in notifications(client, lead))
    assert any("廠商送審" in n["title"] for n in notifications(client, co))

    d = client.get(f"/api/submittals/{s['id']}", headers=lead).json()
    rd = d["rounds"][0]
    assert d["status"] == "reviewing" and d["can_decide"] and rd["review_due"] == str(submittals.today() + timedelta(days=7))
    # 檔案下載與整版 zip
    f0 = rd["files"][0]
    assert client.get(f"/api/submittals/files/{f0['id']}", headers=team["viewer"]).content == b"%PDF-1.4 a"
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/api/submittals/rounds/{rd['id']}/package.zip", headers=lead).content))
    assert sorted(z.namelist()) == ["a.pdf", "b.dwg"]

    # 會簽意見：廠商看不到
    c = client.post(f"/api/submittals/rounds/{rd['id']}/comments", headers=co, json={"body": "螺栓規格不足"})
    assert c.status_code == 200 and c.json()["rounds"][0]["comments"][0]["body"] == "螺栓規格不足"
    assert client.post(f"/api/submittals/rounds/{rd['id']}/comments", headers=team["viewer"], json={"body": "x"}).status_code == 403
    assert any("新意見" in n["title"] for n in notifications(client, lead))
    assert "螺栓規格不足" not in str(client.get(f"/api/vendor/s/{token}").json())

    # 只有主審能給結果；B／C 要有意見
    assert client.post(f"/api/submittals/rounds/{rd['id']}/decision", headers=co, data={"code": "A"}).status_code == 403
    assert client.post(f"/api/submittals/rounds/{rd['id']}/decision", headers=lead, data={"code": "C"}).status_code == 422
    assert client.post(f"/api/submittals/rounds/{rd['id']}/decision", headers=lead, data={"code": "X", "comment": "x"}).status_code == 422
    n_mail = len(mail)
    r = client.post(f"/api/submittals/rounds/{rd['id']}/decision", headers=lead, data={"code": "c", "comment": "請加大螺栓"},
                    files={"file": ("標註.pdf", b"%PDF-1.4 mark")})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["status"] == "revise" and d["rounds"][0]["code"] == "C" and d["rounds"][0]["decided_by"] == "Lead"
    assert len(mail) == n_mail + 1 and "C 退回修改" in mail[-1][1] and "請加大螺栓" in mail[-1][2]
    assert any("送審結果" in n["title"] for n in notifications(client, eng))
    assert client.get(f"/api/submittals/rounds/{rd['id']}/result-file", headers=eng).content == b"%PDF-1.4 mark"

    v = client.get(f"/api/vendor/s/{token}").json()
    assert v["can_submit"] and v["rounds"][0]["code"] == "C" and v["rounds"][0]["result_filename"] == "標註.pdf"
    assert client.get(f"/api/vendor/s/{token}/rounds/{rd['id']}/result-file").content == b"%PDF-1.4 mark"
    assert client.get(f"/api/vendor/s/{token}/files/{f0['id']}").content == b"%PDF-1.4 a"
    assert client.get(f"/api/vendor/s/{token}/files/999999").status_code == 404

    # 第 2 版 → A 結案
    v = submit(client, token, files=(("a2.pdf", b"%PDF-1.4 a2"),)).json()
    assert v["status"] == "reviewing" and [x["seq"] for x in v["rounds"]] == [1, 2]
    d = client.get(f"/api/submittals/{s['id']}", headers=lead).json()
    assert client.post(f"/api/submittals/rounds/{rd['id']}/decision", headers=lead, data={"code": "A"}).status_code == 409  # 舊版
    d = client.post(f"/api/submittals/rounds/{d['rounds'][1]['id']}/decision", headers=admin, data={"code": "A"}).json()
    assert d["status"] == "approved" and d["closed_at"] and d["last_code"] == "A"
    assert submit(client, token).status_code == 409
    assert client.put(f"/api/submittals/{s['id']}", headers=eng, json={"title": "改"}).status_code == 409

    acts = [a["action"] for a in d["activity"]]
    assert acts.count("submittal_portal_submit") == 2 and "submittal_portal_view" in acts and "submittal_portal_download" in acts


def test_link_management_and_cancel(client, admin, team):
    eng = team["eng"]
    rcp = recipient(client, eng)
    s = new(client, eng, rcp, team["lead_id"])
    old = token_of(s)
    assert client.post(f"/api/submittals/{s['id']}/portal", headers=team["viewer"], json={"action": "revoke"}).status_code == 403
    s = client.post(f"/api/submittals/{s['id']}/portal", headers=eng, json={"action": "regenerate"}).json()
    new_tok = token_of(s)
    assert new_tok != old and client.get(f"/api/vendor/s/{old}").status_code == 404 and client.get(f"/api/vendor/s/{new_tok}").status_code == 200

    from app.db import SessionLocal
    from app.models import Submittal, utcnow

    with SessionLocal() as db:
        db.get(Submittal, s["id"]).portal_expires_at = utcnow() - timedelta(days=1)
        db.commit()
    assert client.get(f"/api/vendor/s/{new_tok}").status_code == 410
    assert client.post(f"/api/submittals/{s['id']}/portal", headers=eng, json={"action": "extend"}).json()["portal"]["state"] == "active"
    s = client.post(f"/api/submittals/{s['id']}/portal", headers=eng, json={"action": "revoke"}).json()
    assert s["portal"]["state"] == "none" and client.get(f"/api/vendor/s/{new_tok}").status_code == 404
    s = client.post(f"/api/submittals/{s['id']}/portal", headers=eng, json={"action": "create"}).json()
    tok = token_of(s)

    assert client.post(f"/api/submittals/{s['id']}/cancel", headers=eng, json={"reason": ""}).status_code == 422
    s = client.post(f"/api/submittals/{s['id']}/cancel", headers=eng, json={"reason": "改由他廠"}).json()
    assert s["status"] == "cancelled"
    v = client.get(f"/api/vendor/s/{tok}").json()
    assert v["status"] == "cancelled" and v["cancel_reason"] == "改由他廠" and not v["can_submit"]
    assert submit(client, tok).status_code == 410

    client.put("/api/submittals/settings", headers=admin, json={"enabled": False})
    assert client.get(f"/api/vendor/s/{tok}").status_code == 403
    assert client.post("/api/submittals", headers=eng, json={"title": "x", "recipient_id": rcp["id"], "reviewer_id": team["lead_id"]}).status_code == 403


def test_reminders_search_export_dashboard(client, admin, team, monkeypatch):
    eng, lead = team["eng"], team["lead"]
    rcp = recipient(client, eng)
    new(client, eng, rcp, team["lead_id"], title="計算書", due_date=str(date.today() + timedelta(days=3)))
    b = new(client, eng, rcp, team["lead_id"], title="型錄", co_reviewer_ids=[team["co_id"]])
    submit(client, token_of(b))

    home = client.get("/api/dashboard/me", headers=lead).json()
    assert home["counts"]["submittals"] == 1 and home["submittals"][0]["title"] == "型錄"
    assert client.get("/api/dashboard/me", headers=team["co"]).json()["counts"]["submittals"] == 1

    # 清單與篩選
    page = client.get("/api/submittals", headers=eng).json()
    assert page["total"] == 2 and page["counts"]["waiting"] == 1 and page["counts"]["reviewing"] == 1
    assert [x["title"] for x in client.get("/api/submittals", headers=eng, params={"status": "reviewing"}).json()["items"]] == ["型錄"]
    assert client.get("/api/submittals", headers=team["co"], params={"mine": True}).json()["total"] == 1
    assert client.get("/api/submittals", headers=eng, params={"q": "計算"}).json()["total"] == 1

    # 時間往後：審查逾期提醒主審、廠商逾期提醒建立人；不重複
    later = submittals.today() + timedelta(days=10)
    monkeypatch.setattr(submittals, "today", lambda: later)
    assert {x["title"]: x["overdue"] for x in client.get("/api/submittals", headers=eng).json()["items"]} == {"計算書": "vendor", "型錄": "review"}
    assert client.get("/api/submittals", headers=eng, params={"overdue": True}).json()["total"] == 2
    stats = client.post("/api/system/deliverable-reminders", headers=admin).json()
    assert stats["submittal_review_overdue"] == 1 and stats["submittal_vendor_overdue"] == 1
    assert any("審查逾期" in n["title"] for n in notifications(client, lead))
    assert any("逾期未送審" in n["title"] for n in notifications(client, eng))
    stats = client.post("/api/system/deliverable-reminders", headers=admin).json()
    assert stats["submittal_review_overdue"] == 0 and stats["submittal_vendor_overdue"] == 0

    wb = load_workbook(io.BytesIO(client.get("/api/submittals/export.xlsx", headers=eng).content))
    rows = list(wb.active.iter_rows(values_only=True))
    assert rows[0][0] == "單號" and len(rows) == 3 and {r[1] for r in rows[1:]} == {"計算書", "型錄"}


def test_rate_limit(client, admin, team):
    s = new(client, team["eng"], recipient(client, team["eng"]), team["lead_id"])
    tok = token_of(s)
    for _ in range(22):
        last = submit(client, tok, name="")
    assert last.status_code == 429


def test_migration_downgrade_0023():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0023")
    assert "submittals" not in inspect(engine).get_table_names()
    command.upgrade(cfg, "head")
    assert {"submittals", "submittal_rounds", "submittal_files", "submittal_comments", "submittal_reviewers"} <= set(inspect(engine).get_table_names())

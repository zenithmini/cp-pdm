import smtplib

from app.config import get_settings
from p3_helpers import decide, make_group, make_template, upload


class FakeSMTP:
    sent: list = []

    def __init__(self, host, port, timeout=None):
        self.host = host

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self):
        pass

    def login(self, user, password):
        pass

    def send_message(self, msg):
        FakeSMTP.sent.append(msg)


def test_notifications_and_email(client, admin, make_user, monkeypatch):
    FakeSMTP.sent = []
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    s = get_settings()
    monkeypatch.setattr(s, "smtp_host", "smtp.example.test")
    monkeypatch.setattr(s, "smtp_from", "pdm@example.test")

    eng = make_user("eng")
    lead = make_user("lead")
    users = client.get("/api/users", headers=admin).json()
    lead_id = next(u["id"] for u in users if u["username"] == "lead")
    eng_id = next(u["id"] for u in users if u["username"] == "eng")
    client.patch(f"/api/users/{lead_id}", headers=admin, json={"email": "lead@example.test"})
    client.patch(f"/api/users/{eng_id}", headers=admin, json={"email": "eng@example.test"})
    g = make_group(client, admin, "設計主管", ["lead"])
    make_template(client, admin, "主管", [{"name": "主管審核", "group_id": g["id"]}], is_default=True)

    d = upload(client, eng)
    rv = client.post("/api/reviews", headers=eng, json={"document_ids": [d["id"]]}).json()

    # 輪到的群組成員收到系統內通知與 Email
    page = client.get("/api/notifications", headers=lead).json()
    assert page["unread"] == 1
    n = page["items"][0]
    assert rv["number"] in n["title"] and n["link"] == f"/reviews/{rv['id']}"
    assert [m["To"] for m in FakeSMTP.sent] == ["lead@example.test"]
    assert f"/reviews/{rv['id']}" in FakeSMTP.sent[0].get_content()

    # 標記已讀
    client.post(f"/api/notifications/{n['id']}/read", headers=lead)
    assert client.get("/api/notifications/unread-count", headers=lead).json() == {"count": 0}
    assert client.post(f"/api/notifications/{n['id']}/read", headers=eng).status_code == 404  # 別人的通知

    # 核准後通知送審人
    decide(client, lead, rv["id"])
    page = client.get("/api/notifications", headers=eng).json()
    assert page["unread"] == 1 and "已核准" in page["items"][0]["title"]
    assert FakeSMTP.sent[-1]["To"] == "eng@example.test"


def test_no_email_without_smtp(client, admin, make_user, monkeypatch):
    FakeSMTP.sent = []
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    eng = make_user("eng")
    d = upload(client, eng)
    client.post("/api/reviews", headers=eng, json={"document_ids": [d["id"]]})
    assert client.get("/api/notifications/unread-count", headers=admin).json() == {"count": 1}
    assert FakeSMTP.sent == []


def test_audit_query_and_export(client, admin, make_user):
    eng = make_user("eng")
    d = upload(client, eng)
    client.post("/api/reviews", headers=eng, json={"document_ids": [d["id"]]})

    assert client.get("/api/audit", headers=eng).status_code == 403
    page = client.get("/api/audit", headers=admin, params={"entity_type": "document", "entity_id": d["id"]}).json()
    assert [i["action"] for i in page["items"]] == ["submit_review", "create"]
    page = client.get("/api/audit", headers=admin, params={"action": "submit"}).json()
    assert page["total"] == 1 and page["items"][0]["entity_type"] == "review"
    assert "submit" in client.get("/api/audit/actions", headers=admin).json()["actions"]

    r = client.get("/api/audit/export", headers=admin, params={"entity_type": "review"})
    assert r.status_code == 200
    text = r.content.decode("utf-8-sig")
    assert text.splitlines()[0].startswith("時間")
    assert "RV-00001" in text

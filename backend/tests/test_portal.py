"""P29：發圖單廠商入口。"""

import io
import zipfile
from datetime import timedelta

import pytest

from app.config import get_settings
from app.services import notify as notify_mod
from tests.pdf_helpers import make_pdf
from tests.test_transmittals import add, create, notifications, pdf_text, recipient, release, upload


@pytest.fixture
def mail(monkeypatch):
    sent = []
    monkeypatch.setattr(get_settings(), "smtp_host", "smtp.example.test")
    monkeypatch.setattr(notify_mod, "send_email", lambda to, subject, body, link="", raise_errors=False: sent.append((to, subject, body)))
    return sent


def token_of(t):
    return t["portal"]["url"].rsplit("/t/", 1)[1]


def issued(client, admin, eng, purpose="for_approval", rcp=None, **kw):
    number = kw.pop("number", "RSH320AB0000")
    rcp = rcp or recipient(client, eng, f"廠商{number[-6:]}", email="pm@vendor.test")
    doc = upload(client, eng, number, "主殼", data=make_pdf(["主殼 組立圖"]))
    release(client, admin, doc)
    t = create(client, eng, recipient_id=rcp["id"], purpose=purpose, subject="送審圖", **kw)
    add(client, eng, t, doc)
    r = client.post(f"/api/transmittals/{t['id']}/issue", headers=eng)
    assert r.status_code == 200, r.text
    return r.json(), doc


def test_issue_creates_link_and_emails(client, admin, make_user, mail):
    eng = make_user("eng1")
    t, _ = issued(client, admin, eng)
    p = t["portal"]
    assert p["state"] == "active" and "/t/" in p["url"] and p["sent_at"]
    assert len(token_of(t)) == 24
    assert len(mail) == 1 and mail[0][0] == "pm@vendor.test" and p["url"] in mail[0][2] and t["number"] in mail[0][1]
    # 有效期 90 天
    from datetime import datetime, timezone
    exp = datetime.fromisoformat(p["expires_at"].replace("Z", "+00:00"))
    exp = exp if exp.tzinfo else exp.replace(tzinfo=timezone.utc)
    assert 89 <= (exp - datetime.now(timezone.utc)).days <= 90

    # 收件單位沒有 Email：仍產生連結，不寄信；手動寄送回 422
    other = recipient(client, eng, "乙精密")
    t2, _ = issued(client, admin, eng, rcp=other, number="RSH320AC0000")
    assert t2["portal"]["state"] == "active" and t2["portal"]["sent_at"] is None and len(mail) == 1
    r = client.post(f"/api/transmittals/{t2['id']}/portal", headers=eng, json={"action": "send"})
    assert r.status_code == 422 and "Email" in r.json()["detail"]

    # 關閉自動寄信
    assert client.put("/api/portal/settings", headers=admin, json={"enabled": True, "expire_days": 30, "auto_email": False}).status_code == 200
    t3, _ = issued(client, admin, eng, number="RSH320AD0000")
    assert t3["portal"]["state"] == "active" and t3["portal"]["sent_at"] is None and len(mail) == 1
    r = client.post(f"/api/transmittals/{t3['id']}/portal", headers=eng, json={"action": "send"})
    assert r.status_code == 200 and r.json()["portal"]["sent_at"] and len(mail) == 2
    assert client.put("/api/portal/settings", headers=eng, json={}).status_code == 403
    assert client.put("/api/portal/settings", headers=admin, json={"expire_days": 0}).status_code == 422


def test_public_view_and_downloads(client, admin, make_user):
    client.put("/api/watermark/settings", headers=admin, json={"company": "甲設計"})
    eng = make_user("eng1")
    rcp = recipient(client, eng, email="pm@vendor.test")
    pdf_doc = upload(client, eng, "RSH320AB0000", "主殼", data=make_pdf(["主殼 組立圖"]))
    release(client, admin, pdf_doc)
    cad = upload(client, eng, "RSH320AC0000", "蓋板", filename="蓋板.dwg", data=b"AC1032 fake dwg")
    release(client, admin, cad)
    t = create(client, eng, recipient_id=rcp["id"], purpose="for_construction", subject="製造圖", file_format="both", note="請轉知組裝線")
    add(client, eng, t, pdf_doc, copies=2)
    add(client, eng, t, cad)
    t = client.post(f"/api/transmittals/{t['id']}/issue", headers=eng).json()
    token = token_of(t)
    assert t["portal"]["opened_at"] is None

    client.cookies.clear()
    v = client.get(f"/api/portal/{token}")
    assert v.status_code == 200, v.text
    body = v.json()
    assert body["company"] == "甲設計" and body["number"] == t["number"] and body["note"] == "請轉知組裝線"
    assert body["can_reply"] is False and body["acknowledged_at"] is None
    assert "created_by" not in body and "portal" not in body
    pdf_item, cad_item = body["items"]
    assert [f["name"] for f in pdf_item["files"]][0].startswith("RSH320AB0000") and pdf_item["copies"] == 2
    assert [f["kind"] for f in cad_item["files"]] == ["original"] and cad_item["file_notes"] == ["沒有 PDF（CAD Worker 尚未轉出）"]

    # 第一次開啟有記錄
    detail = client.get(f"/api/transmittals/{t['id']}", headers=eng).json()
    assert detail["portal"]["opened_at"] is not None and detail["portal_opened_at"] is not None

    # 單檔：PDF 有發圖浮水印、CAD 給原檔
    r = client.get(f"/api/portal/{token}/items/{pdf_item['id']}/files/0")
    assert r.status_code == 200 and "製造用" in pdf_text(r.content) and "發給 甲機械" in pdf_text(r.content)
    r = client.get(f"/api/portal/{token}/items/{cad_item['id']}/files/0")
    assert r.status_code == 200 and r.content == b"AC1032 fake dwg"
    assert client.get(f"/api/portal/{token}/items/{cad_item['id']}/files/5").status_code == 404
    assert client.get(f"/api/portal/{token}/items/999999/files/0").status_code == 404

    # 整包：與內部工程師下載的檔名一致
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/api/portal/{token}/package.zip").content))
    zi = zipfile.ZipFile(io.BytesIO(client.get(f"/api/transmittals/{t['id']}/package.zip", headers=eng).content))
    assert sorted(z.namelist()) == sorted(zi.namelist()) and any(n.endswith(".dwg") for n in z.namelist())
    cover = client.get(f"/api/portal/{token}/cover.pdf")
    assert cover.status_code == 200 and t["number"] in pdf_text(cover.content)

    # 只給 PDF 的發圖單
    t2 = create(client, eng, recipient_id=rcp["id"], purpose="for_reference", file_format="pdf", stamp=False)
    add(client, eng, t2, cad)
    add(client, eng, t2, pdf_doc)
    t2 = client.post(f"/api/transmittals/{t2['id']}/issue", headers=eng).json()
    b2 = client.get(f"/api/portal/{token_of(t2)}").json()
    assert b2["items"][0]["files"] == [] and b2["items"][1]["files"][0]["kind"] == "pdf"
    plain = client.get(f"/api/portal/{token_of(t2)}/items/{b2['items'][1]['id']}/files/0")
    assert "參考用" not in pdf_text(plain.content)

    acts = client.get(f"/api/transmittals/{t['id']}/portal/activity", headers=eng).json()
    kinds = [a["action"] for a in acts]
    assert kinds.count("portal_view") == 1 and kinds.count("portal_download") == 3 and "portal_link" in kinds
    assert all(a["detail"].get("ip") for a in acts if a["action"] in ("portal_view", "portal_download"))
    # 同一天同一 IP 再開不重複記錄
    client.get(f"/api/portal/{token}")
    kinds = [a["action"] for a in client.get(f"/api/transmittals/{t['id']}/portal/activity", headers=eng).json()]
    assert kinds.count("portal_view") == 1


def test_acknowledge_and_reply(client, admin, make_user):
    eng = make_user("eng1")
    eng2 = make_user("eng2")
    t, _ = issued(client, admin, eng2)
    # eng2 建立並發出；另一張由 eng 發出
    token = token_of(t)
    assert client.post(f"/api/portal/{token}/acknowledge", json={"name": "  "}).status_code == 422
    r = client.post(f"/api/portal/{token}/acknowledge", json={"name": "王經理"})
    assert r.status_code == 200 and r.json()["acknowledged_name"] == "王經理"
    assert client.post(f"/api/portal/{token}/acknowledge", json={"name": "王經理"}).status_code == 409
    assert any("已簽收" in n["title"] for n in notifications(client, eng2))

    assert client.post(f"/api/portal/{token}/reply", data={"name": "王經理", "code": "X"}).status_code == 422
    assert client.post(f"/api/portal/{token}/reply", data={"name": "", "code": "B"}).status_code == 422
    r = client.post(
        f"/api/portal/{token}/reply",
        data={"name": "王經理", "code": "b", "note": "第 3 頁尺寸請確認"},
        files={"file": ("意見.pdf", make_pdf(["意見"]))},
    )
    assert r.status_code == 200, r.text
    rep = r.json()["reply"]
    assert rep["code"] == "B" and rep["name"] == "王經理" and rep["source"] == "portal" and rep["filename"] == "意見.pdf"
    assert r.json()["can_reply"] is False
    assert client.post(f"/api/portal/{token}/reply", data={"name": "王經理", "code": "A"}).status_code == 409

    d = client.get(f"/api/transmittals/{t['id']}", headers=eng).json()
    assert d["status"] == "replied" and d["reply_code"] == "B" and d["reply_source"] == "portal" and d["replied_by"] == "王經理"
    assert d["reply_note"] == "第 3 頁尺寸請確認"
    rf = client.get(f"/api/transmittals/{t['id']}/reply-file", headers=eng)
    assert rf.status_code == 200 and rf.content.startswith(b"%PDF")
    assert client.get(f"/api/portal/{token}/reply-file").status_code == 200
    assert any("線上回覆" in n["title"] for n in notifications(client, eng2))

    # 不需回覆的用途：可簽收、不能回覆；未簽收就回覆時視同簽收
    t2, _ = issued(client, admin, eng, purpose="for_reference", number="RSH320AC0000")
    assert client.post(f"/api/portal/{token_of(t2)}/reply", data={"name": "王", "code": "A"}).status_code == 409
    t3, _ = issued(client, admin, eng, number="RSH320AD0000")
    r = client.post(f"/api/portal/{token_of(t3)}/reply", data={"name": "陳工", "code": "C", "note": "退回"})
    assert r.status_code == 200 and r.json()["acknowledged_name"] == "陳工"
    assert any("退回修改" in n["title"] for n in notifications(client, eng))

    actions = [a["action"] for a in client.get("/api/audit", headers=admin, params={"entity_type": "transmittal"}).json()["items"]]
    assert "portal_ack" in actions and actions.count("portal_reply") == 2


def test_link_management(client, admin, make_user):
    eng = make_user("eng1")
    viewer = make_user("view1", role="viewer")
    t, _ = issued(client, admin, eng)
    old = token_of(t)
    assert client.post(f"/api/transmittals/{t['id']}/portal", headers=viewer, json={"action": "regenerate"}).status_code == 403

    t = client.post(f"/api/transmittals/{t['id']}/portal", headers=eng, json={"action": "regenerate"}).json()
    new = token_of(t)
    assert new != old
    assert client.get(f"/api/portal/{old}").status_code == 404
    assert client.get(f"/api/portal/{new}").status_code == 200

    # 過期 → 410；延長後恢復
    from app.db import SessionLocal
    from app.models import Transmittal, utcnow

    with SessionLocal() as db:
        db.get(Transmittal, t["id"]).portal_expires_at = utcnow() - timedelta(days=1)
        db.commit()
    assert client.get(f"/api/portal/{new}").status_code == 410
    assert client.get(f"/api/transmittals/{t['id']}", headers=eng).json()["portal"]["state"] == "expired"
    assert client.post(f"/api/transmittals/{t['id']}/portal", headers=eng, json={"action": "extend"}).status_code == 200
    assert client.get(f"/api/portal/{new}").status_code == 200

    # 收回
    t = client.post(f"/api/transmittals/{t['id']}/portal", headers=eng, json={"action": "revoke"}).json()
    assert t["portal"]["state"] == "none" and t["portal"]["url"] == "" and t["portal_link"] is False
    assert client.get(f"/api/portal/{new}").status_code == 404
    assert client.post(f"/api/transmittals/{t['id']}/portal", headers=eng, json={"action": "revoke"}).status_code == 409
    t = client.post(f"/api/transmittals/{t['id']}/portal", headers=eng, json={"action": "create"}).json()
    assert t["portal"]["state"] == "active"

    # 作廢：顯示作廢，不能下載、簽收
    tok = token_of(t)
    assert client.post(f"/api/transmittals/{t['id']}/cancel", headers=eng, json={"reason": "版次錯誤"}).status_code == 200
    v = client.get(f"/api/portal/{tok}").json()
    assert v["cancelled"] is True and v["cancel_reason"] == "版次錯誤" and v["items"][0]["files"] == []
    assert client.get(f"/api/portal/{tok}/package.zip").status_code == 410
    assert client.post(f"/api/portal/{tok}/acknowledge", json={"name": "王"}).status_code == 410

    # 草稿不能產生連結
    rcp = recipient(client, eng, "丙廠")
    d = create(client, eng, recipient_id=rcp["id"], purpose="for_reference")
    assert client.post(f"/api/transmittals/{d['id']}/portal", headers=eng, json={"action": "create"}).status_code == 409

    # 關閉入口 → 403；發出時不產生連結
    client.put("/api/portal/settings", headers=admin, json={"enabled": False, "expire_days": 90, "auto_email": True})
    assert client.get(f"/api/portal/{tok}").status_code == 403
    t4, _ = issued(client, admin, eng, number="RSH320AE0000")
    assert t4["portal"]["state"] == "none"


def test_superseded_warning_and_rate_limit(client, admin, make_user):
    from tests.test_transmittals import new_revision

    eng = make_user("eng1")
    t, doc = issued(client, admin, eng, purpose="for_reference")
    token = token_of(t)
    new_revision(client, eng, doc, make_pdf(["主殼 01 版"]))
    release(client, admin, doc)
    item = client.get(f"/api/portal/{token}").json()["items"][0]
    assert item["revision"] == "00" and item["newer_revision"] == "01"

    for _ in range(25):
        last = client.post(f"/api/portal/{token}/acknowledge", json={"name": ""})
    assert last.status_code == 429
    for _ in range(300):
        last = client.get("/api/portal/nonexistent-token")
        if last.status_code == 429:
            break
    assert last.status_code == 429


def test_internal_reply_still_works(client, admin, make_user):
    eng = make_user("eng1")
    t, _ = issued(client, admin, eng)
    r = client.post(f"/api/transmittals/{t['id']}/reply", headers=eng, data={"code": "A", "note": "ok"})
    assert r.status_code == 200
    d = client.get(f"/api/transmittals/{t['id']}", headers=eng).json()
    assert d["reply_source"] == "internal" and d["replied_by"] == "Eng1"
    # 內部已登記：入口不能再回覆
    assert client.post(f"/api/portal/{token_of(t)}/reply", data={"name": "王", "code": "B"}).status_code == 409


def test_migration_downgrade_0022():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0022")
    cols = {c["name"] for c in inspect(engine).get_columns("transmittals")}
    assert "portal_token" not in cols and "reply_source" not in cols
    command.upgrade(cfg, "head")
    cols = {c["name"] for c in inspect(engine).get_columns("transmittals")}
    assert {"portal_token", "acknowledged_at", "reply_source", "reply_name"} <= cols

"""P19：料號主檔與 ERP 料號同步。"""

import hashlib
import hmac
import io
import json
import threading
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from openpyxl import Workbook, load_workbook

from app.config import get_settings
from app.db import SessionLocal
from app.models import ErpOutbox, Notification, utcnow
from app.services import erp
from tests.bom_helpers import part, purchased, put_bom, release
from tests.p3_helpers import checkin, upload


def outbox(client, admin, **params):
    r = client.get("/api/erp/outbox", headers=admin, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def find_item(client, headers, number):
    items = client.get("/api/items", headers=headers, params={"q": number}).json()["items"]
    return next((i for i in items if i["number"] == number), None)


def revise_release(client, admin, doc_id):
    assert client.post(f"/api/documents/{doc_id}/revise", headers=admin).status_code == 200
    checkin(client, admin, doc_id, b"new content")
    return release(client, admin, doc_id)


class _Hook(BaseHTTPRequestHandler):
    received: list = []

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        _Hook.received.append(({k.lower(): v for k, v in self.headers.items()}, body))
        self.send_response(200)
        self.end_headers()

    def log_message(self, *a):
        pass


@pytest.fixture
def hook(monkeypatch):
    srv = HTTPServer(("127.0.0.1", 0), _Hook)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    _Hook.received = []
    s = get_settings()
    url = f"http://127.0.0.1:{srv.server_port}/items"
    monkeypatch.setattr(s, "item_webhook_url", url)
    monkeypatch.setattr(s, "webhook_secret", "s3cret")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    yield _Hook.received, url
    srv.shutdown()


def test_item_crud_and_permissions(client, admin, make_user):
    eng = make_user("eng")
    viewer = make_user("view", role="viewer")
    part(client, admin, "RSH320AB0000", "主殼")
    part(client, admin, "RSH320AC0000", "蓋板")
    upload(client, admin, "STD-001", "設計規範", "standard")

    body = {"number": "RSH320AB0000", "spec": "t=2", "material": "SPCC"}
    assert client.post("/api/items", headers=viewer, json=body).status_code == 403
    r = client.post("/api/items", headers=eng, json=body)
    assert r.status_code == 201, r.text
    item = r.json()
    assert item["number"] == "RSH320AB00" and item["name"] == "主殼" and item["status"] == "draft" and item["unit"] == "PCS"
    assert item["documents"][0]["number"] == "RSH320AB0000" and item["erp"]["status"] == "none" and item["warnings"] == []
    assert client.post("/api/items", headers=eng, json={"number": "RSH320AB00"}).status_code == 409
    assert client.post("/api/items", headers=eng, json={"number": "NOPE0000"}).status_code == 422

    # 同品名＋規格：提示但不阻擋
    r = client.post("/api/items", headers=eng, json={"number": "RSH320AC00", "name": "主殼", "spec": "T=2"})
    assert r.status_code == 201 and "RSH320AB00" in r.json()["warnings"][0]
    # 和外購件料號互斥
    r = client.post("/api/parts", headers=eng, json={"part_number": "RSH320AB00", "name": "x"})
    assert r.status_code == 409 and "自製件" in r.json()["detail"]

    url = f"/api/items/{item['id']}"
    assert client.put(url, headers=viewer, json={"spec": "t=3"}).status_code == 403
    r = client.put(url, headers=eng, json={"spec": "t=3", "weight": 1.25})
    assert r.json()["spec"] == "t=3" and r.json()["weight"] == 1.25
    assert client.put(url, headers=eng, json={"name": "  "}).status_code == 422
    assert client.get(url, headers=viewer).json()["spec"] == "t=3"
    assert outbox(client, admin)["total"] == 0  # 草稿不送 ERP
    log = client.get("/api/audit", headers=admin, params={"entity_type": "item", "action": "item_update"}).json()["items"][0]
    assert log["detail"]["before"]["spec"] == "t=2" and log["detail"]["after"]["spec"] == "t=3"

    # 文件頁：建議值與不適用的類型
    std = client.get("/api/documents", headers=admin, params={"q": "STD-001"}).json()["items"][0]
    assert client.get(f"/api/documents/{std['id']}/item", headers=viewer).json()["applicable"] is False
    d = part(client, admin, "RSH320AD0000", "支架")
    r = client.get(f"/api/documents/{d['id']}/item", headers=viewer).json()
    assert r["item"] is None and r["suggest"]["number"] == "RSH320AD00" and r["suggest"]["name"] == "支架"


def test_release_lifecycle(client, admin, monkeypatch):
    plate = part(client, admin, "RSH320AB0000", "板")
    drw = upload(client, admin, "RSH320AB0000", "板", "drawing_2d")
    release(client, admin, plate["id"])
    item = find_item(client, admin, "RSH320AB00")
    assert item["status"] == "active" and item["released_revision"] == "00" and item["erp"]["status"] == "skipped"
    ev = outbox(client, admin)["items"]
    assert len(ev) == 1 and ev[0]["event"] == "item.upsert"  # 建立＋啟用在同一個交易，只有一筆
    p = ev[0]["payload"]
    assert p["kind"] == "make" and p["revision"] == "00" and p["documents"] == [{"number": "RSH320AB0000", "doc_type": "model_3d", "revision": "00"}]

    release(client, admin, drw["id"])  # 同號 2D 發行：再送一次，含兩份文件
    assert len(outbox(client, admin)["items"][0]["payload"]["documents"]) == 2
    revise_release(client, admin, plate["id"])
    item = find_item(client, admin, "RSH320AB00")
    assert item["released_revision"] == "01"
    assert outbox(client, admin)["total"] == 3

    url = f"/api/items/{item['id']}"
    client.put(url, headers=admin, json={"note": "只改備註"})
    assert outbox(client, admin)["total"] == 3
    client.put(url, headers=admin, json={"material": "SUS304"})
    latest = outbox(client, admin)["items"][0]
    assert latest["event"] == "item.upsert" and latest["payload"]["material"] == "SUS304"

    assert client.post(f"{url}/inactivate", headers=admin).json()["status"] == "inactive"
    assert outbox(client, admin)["items"][0]["event"] == "item.inactivated"
    assert client.post(f"{url}/inactivate", headers=admin).status_code == 409
    revise_release(client, admin, plate["id"])  # 停用的料號：發行不會重新啟用
    item = client.get(url, headers=admin).json()
    assert item["status"] == "inactive" and item["released_revision"] == "01" and outbox(client, admin)["total"] == 5
    r = client.post(f"{url}/activate", headers=admin).json()
    assert r["status"] == "active" and r["released_revision"] == "02" and outbox(client, admin)["items"][0]["event"] == "item.upsert"

    # 組立：payload 標 assembly
    top = part(client, admin, "RSH320AA0000", "主機")
    put_bom(client, admin, top["id"], [{"child_document_id": plate["id"], "quantity": 2}])
    release(client, admin, top["id"])
    assert outbox(client, admin, number="RSH320AA00")["items"][0]["payload"]["assembly"] is True

    # 關掉自動建立
    monkeypatch.setattr(get_settings(), "item_auto_create", False)
    other = part(client, admin, "RSH320AE0000", "其他")
    release(client, admin, other["id"])
    assert find_item(client, admin, "RSH320AE00") is None
    # 已發行的圖面建立料號：直接是使用中
    r = client.post("/api/items", headers=admin, json={"number": "RSH320AE00"}).json()
    assert r["status"] == "active" and r["released_revision"] == "00" and r["erp"]["status"] == "skipped"


def test_part_events(client, admin):
    p = purchased(client, admin, "BRG-6204ZZ")
    ev = outbox(client, admin)["items"]
    assert len(ev) == 1 and ev[0]["entity_type"] == "part" and ev[0]["payload"]["kind"] == "buy"
    assert ev[0]["payload"]["unit"] == "PCS" and ev[0]["payload"]["manufacturer"] == "NSK"
    url = f"/api/parts/{p['id']}"
    r = client.patch(url, headers=admin, json={"unit_price": 85.5, "unit": "SET"})
    assert r.json()["unit"] == "SET" and r.json()["erp"]["status"] == "skipped"
    assert outbox(client, admin)["items"][0]["payload"]["unit_price"] == 85.5
    client.patch(url, headers=admin, json={"unit_price": 85.5})  # 沒有改變
    assert outbox(client, admin)["total"] == 2
    client.patch(url, headers=admin, json={"status": "discontinued"})
    assert outbox(client, admin)["items"][0]["event"] == "item.inactivated"
    client.patch(url, headers=admin, json={"notes": "停產後修改"})  # 停產的外購件不再送
    assert outbox(client, admin)["total"] == 3


def test_push_retry_and_resend(client, admin, make_user, hook, monkeypatch):
    received, url = hook
    eng = make_user("eng")
    plate = part(client, admin, "RSH320AB0000", "板")
    release(client, admin, plate["id"])
    assert len(received) == 1
    headers, body = received[0]
    assert headers["x-pdm-signature"] == "sha256=" + hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()
    msg = json.loads(body)
    assert msg["event"] == "item.upsert" and msg["item"]["number"] == "RSH320AB00" and msg["id"] > 0
    item = find_item(client, admin, "RSH320AB00")
    assert item["erp"]["status"] == "sent"

    monkeypatch.setattr(get_settings(), "item_webhook_url", "http://127.0.0.1:9/down")
    client.put(f"/api/items/{item['id']}", headers=admin, json={"spec": "t=2"})
    row = outbox(client, admin, status="failed")["items"][0]
    assert row["attempts"] == 1 and row["last_error"]
    with SessionLocal() as db:
        r = db.get(ErpOutbox, row["id"])
        gap = r.next_attempt_at.replace(tzinfo=None) - utcnow().replace(tzinfo=None)
        assert timedelta(minutes=4) < gap <= timedelta(minutes=5)
        assert erp.retry_due(db) == 0  # 還沒到時間
        for n in range(2, erp.MAX_ATTEMPTS + 1):
            assert erp.retry_due(db, utcnow() + timedelta(days=1)) == 1
            assert r.attempts == n
        assert r.next_attempt_at is None and r.push_status == "failed"
        assert erp.retry_due(db, utcnow() + timedelta(days=30)) == 0  # 用完次數不再自動重試
        db.commit()
        notes = db.query(Notification).filter(Notification.title.like("%RSH320AB00%")).all()
        assert len(notes) == 1

    assert client.post("/api/erp/outbox/resend-failed", headers=eng).status_code == 403
    monkeypatch.setattr(get_settings(), "item_webhook_url", url)
    r = client.post("/api/erp/outbox/resend-failed", headers=admin).json()
    assert r == {"count": 1, "ok": 1} and len(received) == 2
    assert outbox(client, admin, status="failed")["total"] == 0
    r = client.post(f"/api/erp/outbox/{row['id']}/resend", headers=admin).json()
    assert r["event"]["push_status"] == "sent" and r["event"]["attempts"] == erp.MAX_ATTEMPTS + 2
    monkeypatch.setattr(get_settings(), "item_webhook_url", "")
    assert client.post(f"/api/erp/outbox/{row['id']}/resend", headers=admin).status_code == 409
    assert client.get("/api/erp/outbox", headers=eng).status_code == 403


def test_pull_changes_and_ack(client, admin):
    key = client.post("/api/api-keys", headers=admin, json={"name": "ERP"}).json()["key"]
    cad = client.post("/api/api-keys", headers=admin, json={"name": "CAD", "scopes": ["cad_worker"]}).json()["key"]
    h = {"X-API-Key": key}
    assert client.get("/api/erp/changes").status_code == 401
    assert client.get("/api/erp/changes", headers={"X-API-Key": cad}).status_code == 403
    for n in ("A-1", "A-2", "A-3"):
        purchased(client, admin, n, n)
    r = client.get("/api/erp/changes", headers=h, params={"limit": 2}).json()
    assert [e["item"]["number"] for e in r["events"]] == ["A-1", "A-2"] and r["has_more"] is True
    r2 = client.get("/api/erp/changes", headers=h, params={"after": r["next_after"]}).json()
    assert [e["item"]["number"] for e in r2["events"]] == ["A-3"] and r2["has_more"] is False
    assert client.get("/api/erp/changes", headers=h, params={"after": r2["next_after"]}).json()["events"] == []

    ids = [e["id"] for e in r["events"]]
    a = client.post("/api/erp/changes/ack", headers=h, json={"ids": ids + [999]}).json()
    assert a == {"acked": 2, "not_found": [999]}
    client.post("/api/erp/changes/ack", headers=h, json={"ids": [r2["events"][0]["id"]], "status": "error", "message": "單位不存在"})
    parts = {p["part_number"]: p for p in client.get("/api/parts", headers=admin).json()["items"]}
    states = {n: client.get(f"/api/parts/{parts[n]['id']}", headers=admin).json()["erp"] for n in parts}
    assert states["A-1"]["status"] == "acked" and states["A-3"]["status"] == "ack_error" and states["A-3"]["error"] == "單位不存在"
    assert outbox(client, admin, status="unacked")["total"] == 0
    # 料號查詢帶主檔欄位
    assert client.get("/api/erp/items/A-1", headers=h).json()["unit"] == "PCS"


def test_backfill(client, admin, make_user, monkeypatch):
    eng = make_user("eng")
    monkeypatch.setattr(get_settings(), "item_auto_create", False)
    for n in ("RSH320AB0000", "RSH320AC0000"):
        release(client, admin, part(client, admin, n)["id"])
    upload(client, admin, "RSH320AD0000", "未發行")
    assert client.post("/api/items/backfill", headers=eng).status_code == 403
    assert client.post("/api/items/backfill", headers=admin).json() == {"created": 2}
    assert client.post("/api/items/backfill", headers=admin).json() == {"created": 0}
    r = client.get("/api/items", headers=admin, params={"status": "active"}).json()
    assert r["total"] == 2 and all(i["erp"]["status"] == "skipped" for i in r["items"])
    assert client.get("/api/items", headers=admin, params={"erp": "sent"}).json()["total"] == 0
    assert client.get("/api/items", headers=admin, params={"erp": "skipped"}).json()["total"] == 2


def test_excel_import_export(client, admin, make_user):
    viewer = make_user("view", role="viewer")
    release(client, admin, part(client, admin, "RSH320AB0000", "板")["id"])
    part(client, admin, "RSH320AC0000", "蓋")
    purchased(client, admin, "BRG-6204ZZ")
    wb = Workbook()
    ws = wb.active
    ws.append(["物料匯入"])
    ws.append(["料號", "品名", "規格", "材質", "單位", "重量"])
    ws.append(["RSH320AB0000", "板", "t=3", "SPCC", "PCS", 1.5])  # 完整圖號也可以
    ws.append(["RSH320AC00", "蓋", "", "AL6061", "", ""])
    ws.append(["NOPE00", "不存在", "", "", "", ""])
    ws.append(["RSH320AB00", "重複", "", "", "", "abc"])
    buf = io.BytesIO()
    wb.save(buf)
    url = "/api/items/import-excel"
    assert client.post(url, headers=viewer, files={"file": ("a.xlsx", buf.getvalue())}).status_code == 403
    pv = client.post(url, headers=admin, files={"file": ("a.xlsx", buf.getvalue())}).json()
    rows = {r["row"]: r for r in pv["rows"]}
    assert rows[3]["action"] == "update" and rows[3]["number"] == "RSH320AB00" and "material" in rows[3]["changes"]
    assert rows[4]["action"] == "create"
    assert rows[5]["action"] == "error" and "找不到" in rows[5]["errors"][0]
    assert rows[6]["action"] == "error" and any("重複" in e for e in rows[6]["errors"]) and any("重量" in e for e in rows[6]["errors"])
    assert find_item(client, admin, "RSH320AC00") is None  # 預覽不寫入
    r = client.post(url, headers=admin, files={"file": ("a.xlsx", buf.getvalue())}, data={"commit": "true"}).json()
    assert r["committed"] == {"created": 1, "updated": 1, "skipped": 2}
    b = find_item(client, admin, "RSH320AB00")
    assert b["material"] == "SPCC" and b["weight"] == 1.5
    assert find_item(client, admin, "RSH320AC00")["status"] == "draft"
    again = client.post(url, headers=admin, files={"file": ("a.xlsx", buf.getvalue())}).json()
    assert again["counts"]["unchanged"] == 2

    x = load_workbook(io.BytesIO(client.get("/api/items/export.xlsx", headers=viewer).content)).active
    rows = [[c.value for c in r] for r in x.iter_rows(min_row=2)]
    assert ["自製", "RSH320AB00", "板", "t=3", "SPCC", "PCS"] == rows[0][:6]
    assert any(r[0] == "外購" and r[1] == "BRG-6204ZZ" and r[10] == "NSK" for r in rows)
    x = load_workbook(io.BytesIO(client.get("/api/items/export.xlsx", headers=viewer, params={"active_only": True}).content)).active
    assert [r[1].value for r in x.iter_rows(min_row=2)] == ["RSH320AB00", "BRG-6204ZZ"]


def test_migration_downgrade():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0013")
    names = inspect(engine).get_table_names()
    assert "items" not in names and "erp_outbox" not in names
    assert "unit" not in {c["name"] for c in inspect(engine).get_columns("purchased_parts")}
    command.upgrade(cfg, "head")
    assert {"items", "erp_outbox"} <= set(inspect(engine).get_table_names())

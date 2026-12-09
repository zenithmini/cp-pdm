"""ERP 通用 API：API 金鑰、已發行 BOM 查詢、料號查詢、發行 webhook。"""

import hashlib
import hmac
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.config import get_settings
from tests.bom_helpers import part, purchased, put_bom, release


def make_key(client, admin, name="ERP"):
    r = client.post("/api/api-keys", headers=admin, json={"name": name})
    assert r.status_code == 201, r.text
    return r.json()


def test_api_key_management(client, admin, make_user):
    eng = make_user("eng")
    assert client.post("/api/api-keys", headers=eng, json={"name": "x"}).status_code == 403
    k = make_key(client, admin)
    assert k["key"].startswith(f"pdm_{k['prefix']}_")
    listed = client.get("/api/api-keys", headers=admin).json()
    assert listed[0]["name"] == "ERP" and "key" not in listed[0] and listed[0]["last_used_at"] is None

    h = {"X-API-Key": k["key"]}
    assert client.get("/api/erp/items/NOPE", headers=h).status_code == 404
    assert client.get("/api/api-keys", headers=admin).json()[0]["last_used_at"] is not None
    assert client.get("/api/erp/items/NOPE").status_code == 401
    assert client.get("/api/erp/items/NOPE", headers={"X-API-Key": "pdm_bad"}).status_code == 401

    assert client.delete(f"/api/api-keys/{k['id']}", headers=admin).json()["is_active"] is False
    assert client.get("/api/erp/items/NOPE", headers=h).status_code == 401
    # JWT 不能用在 ERP 端點
    assert client.get("/api/erp/items/NOPE", headers=admin).status_code == 401


def test_erp_bom_only_released(client, admin):
    h = {"X-API-Key": make_key(client, admin)["key"]}
    screw = purchased(client, admin, "SCR-M3X8", "螺絲")
    plate = part(client, admin, "RSH320AB0000", "板")
    top = part(client, admin, "RSH320AA0000", "主機")
    put_bom(client, admin, top["id"], [{"find_no": "1", "child_document_id": plate["id"], "quantity": 2}, {"find_no": "2", "child_part_id": screw["id"], "quantity": 8}])

    assert client.get("/api/erp/bom/RSH320AA0000", headers=h).status_code == 404  # 還沒發行
    release(client, admin, plate["id"])
    release(client, admin, top["id"])
    r = client.get("/api/erp/bom/RSH320AA0000", headers=h)
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["revision"] == "00" and b["number"] == "RSH320AA0000"
    assert [(x["number"], x["quantity"], x["kind"], x["revision"]) for x in b["lines"]] == [
        ("RSH320AB0000", 2, "document", "00"),
        ("SCR-M3X8", 8, "part", None),
    ]

    # 開新版次改 BOM：未發行前 ERP 仍拿到 00 版；用主體查也是最新發行版
    client.post(f"/api/documents/{top['id']}/revise", headers=admin)
    put_bom(client, admin, top["id"], [{"child_part_id": screw["id"], "quantity": 4}])
    assert len(client.get("/api/erp/bom/RSH320AA00", headers=h).json()["lines"]) == 2
    assert client.get("/api/erp/bom/RSH320AA0001", headers=h).status_code == 404
    release(client, admin, top["id"])
    assert client.get("/api/erp/bom/RSH320AA0001", headers=h).json()["lines"][0]["quantity"] == 4
    assert len(client.get("/api/erp/bom/RSH320AA0000", headers=h).json()["lines"]) == 2  # 舊版仍可查

    item = client.get("/api/erp/items/RSH320AA0001", headers=h).json()
    assert item["kind"] == "document" and item["released_revision"] == "01" and item["released_number"] == "RSH320AA0001"
    item = client.get("/api/erp/items/SCR-M3X8", headers=h).json()
    assert item["kind"] == "part" and item["model_no"] == "6204ZZ"


class _Hook(BaseHTTPRequestHandler):
    received: list = []

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        _Hook.received.append(({k.lower(): v for k, v in self.headers.items()}, body))
        self.send_response(204)
        self.end_headers()

    def log_message(self, *a):
        pass


@pytest.fixture
def hook_server(monkeypatch):
    srv = HTTPServer(("127.0.0.1", 0), _Hook)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    _Hook.received = []
    s = get_settings()
    monkeypatch.setattr(s, "webhook_url", f"http://127.0.0.1:{srv.server_port}/hook")
    monkeypatch.setattr(s, "webhook_secret", "s3cret")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    yield _Hook.received
    srv.shutdown()


def test_webhook_on_assembly_release(client, admin, hook_server):
    plate = part(client, admin, "RSH320AB0000", "板")
    top = part(client, admin, "RSH320AA0000", "主機")
    put_bom(client, admin, top["id"], [{"child_document_id": plate["id"], "quantity": 2}])
    release(client, admin, plate["id"])  # 沒有 BOM：不通知
    assert hook_server == []
    release(client, admin, top["id"])
    assert len(hook_server) == 1
    headers, body = hook_server[0]
    expected = "sha256=" + hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()
    assert headers["x-pdm-signature"] == expected
    payload = json.loads(body)
    assert payload["event"] == "bom.released" and payload["number"] == "RSH320AA0000"
    assert payload["lines"][0]["number"] == "RSH320AB0000" and payload["lines"][0]["quantity"] == 2


def test_webhook_failure_does_not_block_release(client, admin, monkeypatch):
    monkeypatch.setattr(get_settings(), "webhook_url", "http://127.0.0.1:9/unreachable")
    plate = part(client, admin, "RSH320AB0000", "板")
    top = part(client, admin, "RSH320AA0000", "主機")
    put_bom(client, admin, top["id"], [{"child_document_id": plate["id"]}])
    assert release(client, admin, top["id"])["state"] == "released"

"""P110 LINE 連線程式：連上中繼、回報收到、驗證簽章、斷線重連與狀態回報。中繼本身的測試在 line-relay/test。"""

import asyncio
import base64
import json

import pytest
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

from app.config import get_settings
from app.db import SessionLocal
from app.services.line import config
from app.tools import line_relay
from tests import line_helpers as lh


@pytest.fixture(autouse=True)
def world(client, monkeypatch):
    return lh.install(monkeypatch)


def envelope(text: str, uid: str, now, sign_ok=True, mid="m1") -> str:
    import hashlib
    import hmac

    e = {"type": "message", "mode": "active", "timestamp": int(now.timestamp() * 1000), "source": {"type": "user", "userId": uid},
         "webhookEventId": mid, "replyToken": "tok", "message": {"type": "text", "id": "1", "text": text}}
    raw = json.dumps({"destination": "U0", "events": [e]}, ensure_ascii=False).encode()
    sign = base64.b64encode(hmac.new(lh.SECRET.encode() if sign_ok else b"x", raw, hashlib.sha256).digest()).decode()
    return json.dumps({"id": mid, "signature": sign, "body": base64.b64encode(raw).decode()})


def state() -> dict:
    with SessionLocal() as db:
        return config.value(db, config.RELAY)


async def until(check, seconds=8.0):
    for _ in range(int(seconds / 0.05)):
        if check():
            return
        await asyncio.sleep(0.05)
    raise AssertionError("等不到預期的狀態")


def run(scenario):
    """在同一個事件迴圈裡跑假中繼與連線程式。"""

    async def go():
        me = asyncio.create_task(line_relay.Client().run())
        try:
            await asyncio.wait_for(scenario(), 30)
        finally:
            me.cancel()
            await asyncio.gather(me, return_exceptions=True)

    asyncio.run(go())


def test_connect_url(monkeypatch):
    monkeypatch.setattr(get_settings(), "line_relay_url", "https://pdm-line-relay.example.workers.dev/")
    assert line_relay.connect_url() == "wss://pdm-line-relay.example.workers.dev/connect" and line_relay.ready()
    monkeypatch.setattr(get_settings(), "line_relay_token", "")
    assert not line_relay.ready()


def test_receive_ack_and_reconnect(world, monkeypatch):
    from app.services.line import chat

    monkeypatch.setattr(chat, "utcnow", lambda: world.now)
    monkeypatch.setattr(line_relay.random, "uniform", lambda a, b: 0.02)
    heads, acks, links = [], [], []

    async def relay(ws):
        heads.append((ws.request.path, ws.request.headers.get("Authorization")))
        links.append(ws)
        try:
            async for m in ws:
                acks.append(json.loads(m)["ack"])
        except ConnectionClosed:
            pass

    async def scenario():
        async with serve(relay, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            monkeypatch.setattr(get_settings(), "line_relay_url", f"http://127.0.0.1:{port}")
            await until(lambda: links)
            await until(lambda: state().get("connected"))
            await links[0].send("看不懂的內容")
            await links[0].send(envelope("說明", lh.uid(1), world.now))
            await until(lambda: acks == ["m1"] and world.fake.replies)
            assert "請先綁定" in lh.words(world.fake.replies[0]["messages"])
            await links[0].send(envelope("說明", lh.uid(1), world.now, sign_ok=False, mid="m2"))  # 簽章不對：不處理
            await until(lambda: acks == ["m1", "m2"])
            await links[0].close()
            await until(lambda: len(links) > 1)
            await links[-1].send(envelope("說明", lh.uid(1), world.now, mid="m3"))
            await until(lambda: len(world.fake.replies) == 2)
            await links[-1].close(4000, "replaced")
            await until(lambda: "另一台 PDM" in state().get("error", "") and not state()["connected"])

    monkeypatch.setattr(get_settings(), "line_relay_url", "http://127.0.0.1:9")  # 一開始連不到
    run(scenario)
    assert heads[0] == ("/connect", "Bearer " + "r" * 40) and len(world.fake.replies) == 2


def test_wrong_token_and_dead_link(world, monkeypatch):
    monkeypatch.setattr(line_relay.random, "uniform", lambda a, b: 0.02)
    monkeypatch.setattr(line_relay, "PING_EVERY", 0.1)
    monkeypatch.setattr(line_relay, "PONG_WITHIN", 0.2)
    links, reject = [], [True]

    def check(connection, request):
        return connection.respond(401, "unauthorized") if reject[0] else None

    async def relay(ws):
        links.append(ws)
        async for _ in ws:
            pass  # 不回 pong：連線看起來開著，其實已經斷了

    async def scenario():
        async with serve(relay, "127.0.0.1", 0, process_request=check) as server:
            monkeypatch.setattr(get_settings(), "line_relay_url", f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}")
            await until(lambda: "金鑰不正確" in state().get("error", ""))
            reject[0] = False
            await until(lambda: len(links) >= 2)  # 自己發現沒有回應並重新連線

    run(scenario)

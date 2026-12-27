"""模擬 LINE 伺服器與時間，給 P110 測試用。"""

import base64
import hashlib
import hmac
import itertools
import json
from datetime import datetime, timedelta, timezone

import httpx

from app.config import get_settings
from app.db import SessionLocal
from app.models import LineAccount
from app.services import deliverables, reports
from app.services.line import api, chat, config, link, notices, sender

SECRET = "test-channel-secret"
TPE = timezone(timedelta(hours=8))
_ids = itertools.count(1)


class FakeLine:
    """記下 PDM 送出的內容；status 可以排定接下來幾次的回應。"""

    def __init__(self):
        self.pushes: list[dict] = []
        self.replies: list[dict] = []
        self.keys: list[str] = []
        self.calls: list[tuple[str, str]] = []
        self.next: list = []  # (status, message) 或 Exception，依序用在 push
        self.limit, self.used = 3000, 0
        self.endpoint, self.active = "", True
        self.menus: dict[str, dict] = {}
        self.default_menu = ""
        self.token_ok = True

    def __call__(self, r: httpx.Request) -> httpx.Response:
        path = r.url.path
        self.calls.append((r.method, path))
        if not self.token_ok or r.headers.get("authorization") != "Bearer test-token":
            return httpx.Response(401, json={"message": "Authentication failed due to the expired access token"})
        body = json.loads(r.content) if r.content and r.headers.get("content-type", "").startswith("application/json") else {}
        if path == "/v2/bot/message/push":
            self.keys.append(r.headers["x-line-retry-key"])
            if self.next:
                got = self.next.pop(0)
                if isinstance(got, Exception):
                    raise got
                if got[0] != 200:
                    return httpx.Response(got[0], json={"message": got[1]})
            self.pushes.append(body)
            self.used += 1
            return httpx.Response(200, json={"sentMessages": [{"id": "1"}]})
        if path == "/v2/bot/message/reply":
            self.replies.append(body)
            return httpx.Response(200, json={})
        if path == "/v2/bot/message/quota":
            return httpx.Response(200, json={"type": "limited", "value": self.limit} if self.limit else {"type": "none"})
        if path == "/v2/bot/message/quota/consumption":
            return httpx.Response(200, json={"totalUsage": self.used})
        if path == "/v2/bot/info":
            return httpx.Response(200, json={"userId": "U0", "basicId": "@123abcde", "displayName": "康普業務通知", "chatMode": "bot",
                                             "markAsReadMode": "auto"})
        if path == "/v2/bot/channel/webhook/endpoint":
            if r.method == "PUT":
                self.endpoint = body["endpoint"]
                return httpx.Response(200, json={})
            return httpx.Response(200, json={"endpoint": self.endpoint, "active": self.active}) if self.endpoint else httpx.Response(
                404, json={"message": "Not found"})
        if path == "/v2/bot/channel/webhook/test":
            return httpx.Response(200, json={"success": True, "statusCode": 200, "reason": "OK", "detail": "200", "timestamp": "2026-12-09"})
        if path == "/v2/bot/richmenu":
            mid = f"richmenu-{len(self.menus) + 1}"
            self.menus[mid] = {"menu": body, "image": b""}
            return httpx.Response(200, json={"richMenuId": mid})
        if path.endswith("/content"):
            assert r.url.host == "api-data.line.me"
            self.menus[path.split("/")[-2]]["image"] = r.content
            return httpx.Response(200, json={})
        if path.startswith("/v2/bot/user/all/richmenu/"):
            self.default_menu = path.rsplit("/", 1)[-1]
            return httpx.Response(200, json={})
        if r.method == "DELETE" and path.startswith("/v2/bot/richmenu/"):
            self.menus.pop(path.rsplit("/", 1)[-1])
            return httpx.Response(200, json={})
        return httpx.Response(404, json={"message": "Not found"})


class World:
    """時間與 LINE 使用者的操作。"""

    def __init__(self, fake: FakeLine):
        self.fake = fake
        self.now = at(9, 10)

    def go(self, day: int, hour: int, minute: int = 0) -> None:
        self.now = at(day, hour, minute)

    def later(self, minutes: float) -> None:
        self.now += timedelta(minutes=minutes)

    def tick(self) -> dict:
        with SessionLocal() as db:
            return sender.tick(db, self.now)

    def flush(self) -> list[dict]:
        """過了合併時間後送出，回傳這次送出的訊息。"""
        n = len(self.fake.pushes)
        self.later(3)
        self.tick()
        return self.fake.pushes[n:]

    def event(self, uid: str, type: str = "message", text: str | None = None, sign: str = SECRET, eid: str = "", age: float = 0,
              **extra) -> list[dict]:
        """LINE 使用者傳訊息，回傳 PDM 的回覆。"""
        e = {"type": type, "mode": "active", "timestamp": int((self.now.timestamp() - age) * 1000), "source": {"type": "user", "userId": uid},
             "webhookEventId": eid or f"01EV{next(_ids):08d}", "deliveryContext": {"isRedelivery": False},
             "replyToken": f"token-{next(_ids)}", **extra}
        if text is not None:
            e["message"] = {"type": "text", "id": "1", "text": text}
        raw = json.dumps({"destination": "U0", "events": [e]}, ensure_ascii=False).encode()
        n = len(self.fake.replies)
        chat.receive(SessionLocal, raw, base64.b64encode(hmac.new(sign.encode(), raw, hashlib.sha256).digest()).decode(), self.now)
        return self.fake.replies[n:]

    def ask(self, uid: str, text: str) -> str:
        """回覆的全部文字。"""
        got = self.event(uid, text=text)
        return words(got[0]["messages"]) if got else ""

    def tap(self, uid: str, data: str) -> str:
        got = self.event(uid, "postback", postback={"data": data})
        return words(got[0]["messages"]) if got else ""


def at(day: int, hour: int, minute: int = 0) -> datetime:
    """2026 年 12 月某日的台灣時間（9 日是星期三）。"""
    return datetime(2026, 12, day, hour, minute, tzinfo=TPE).astimezone(timezone.utc)


def uid(n: int) -> str:
    return f"U{n:032x}"


def words(x) -> str:
    """訊息裡看得到的文字（含 altText 與按鈕）。"""
    if isinstance(x, list):
        return "\n".join(filter(None, map(words, x)))
    if isinstance(x, dict):
        own = [x[k] for k in ("altText", "text", "label") if isinstance(x.get(k), str)]
        return "\n".join([*own, *filter(None, (words(v) for v in x.values() if isinstance(v, (dict, list))))])
    return ""


def install(monkeypatch) -> World:
    s = get_settings()
    for k, v in {"line_channel_secret": SECRET, "line_access_token": "test-token", "line_relay_url": "https://relay.test",
                 "line_relay_token": "r" * 40, "app_base_url": "https://pdm.test"}.items():
        monkeypatch.setattr(s, k, v)
    fake = FakeLine()
    world = World(fake)
    monkeypatch.setattr(api, "client", lambda: httpx.Client(transport=httpx.MockTransport(fake)))
    for m in (notices, link, sender):
        monkeypatch.setattr(m, "utcnow", lambda: world.now)
    for m in (reports, deliverables):
        monkeypatch.setattr(m, "today", lambda: world.now.astimezone(TPE).date())
    with SessionLocal() as db:
        config.put(db, config.KEY, {"basic_id": "@123abcde", "bot_name": "康普業務通知"})
        db.commit()
    return world


def bind(user_id: int, n: int, muted=(), day: int = 9) -> str:
    """直接建立綁定（綁定流程另外測）；第一次彙整是 day 的隔天早上。"""
    with SessionLocal() as db:
        db.add(LineAccount(user_id=user_id, line_user_id=uid(n), muted=list(muted), digest_on=at(day, 0).astimezone(TPE).date()))
        db.commit()
    return uid(n)

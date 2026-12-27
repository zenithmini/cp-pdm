"""呼叫 LINE Messaging API。規格：https://github.com/line/line-openapi"""

import logging

import httpx

from app.config import get_settings

log = logging.getLogger("pdm.line")
TIMEOUT = httpx.Timeout(10, connect=5)
MONTHLY = "monthly limit"  # 429 有兩種：當月額度用完、呼叫太頻繁


class LineError(Exception):
    """LINE 沒有接受。status 是 0 代表連不到，不確定有沒有送達。"""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message

    @property
    def out_of_quota(self) -> bool:
        return self.status == 429 and MONTHLY in self.message.lower()

    @property
    def retry(self) -> bool:
        return self.status == 0 or self.status >= 500 or (self.status == 429 and not self.out_of_quota)


def client() -> httpx.Client:
    return httpx.Client(timeout=TIMEOUT)


def call(method: str, path: str, json: dict | None = None, retry_key: str = "", content: bytes | None = None, ctype: str = "") -> dict:
    """成功回傳內容；409 代表同一則已經收過，也算成功。"""
    s = get_settings()
    headers = {"Authorization": f"Bearer {s.line_access_token}"}
    if retry_key:
        headers["X-Line-Retry-Key"] = retry_key
    if content is not None:
        headers["Content-Type"] = ctype
    base = s.line_data_base if content is not None else s.line_api_base
    try:
        with client() as c:
            r = c.request(method, base.rstrip("/") + path, json=json, content=content, headers=headers)
    except httpx.HTTPError as e:
        raise LineError(0, f"連不到 LINE：{type(e).__name__}") from e
    if r.status_code == 409 and retry_key:
        return {}
    if r.status_code >= 400:
        raise LineError(r.status_code, _message(r))
    try:
        return r.json() if r.content else {}
    except ValueError:
        return {}


def _message(r: httpx.Response) -> str:
    try:
        body = r.json()
        details = "；".join(f"{d.get('property', '')} {d.get('message', '')}".strip() for d in body.get("details") or [])
        return f"{body.get('message', '')}{'：' + details if details else ''}"[:300]
    except ValueError:
        return f"HTTP {r.status_code}"


def reply(token: str, messages: list[dict]) -> None:
    """回覆查詢，不計入每月則數。回覆憑證約一分鐘內有效且只能用一次，失敗不重試。"""
    try:
        call("POST", "/v2/bot/message/reply", {"replyToken": token, "messages": messages[:5]})
    except LineError as e:
        log.warning("LINE 回覆失敗：%s %s", e.status, e.message)

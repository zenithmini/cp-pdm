"""LINE 連線程式（docker compose 的 line 容器）：python -m app.tools.line_relay

PDM 不對外開放。這支程式主動用 WebSocket 連到 Cloudflare 上的中繼（line-relay/），LINE 的訊息由中繼轉過來：
收到後馬上回報已收到，再驗證簽章、處理並直接向 LINE 回覆。斷線會自動重連；沒有設定時只是待命。
發送通知不經過這裡（背景 Worker 直接呼叫 LINE），所以中繼故障時通知照常。
"""

import asyncio
import base64
import json
import logging
import random
import signal
from datetime import datetime, timezone

from app.config import get_settings

log = logging.getLogger("pdm.line.relay")
PING_EVERY = 25  # 秒；中繼會自動回 pong，不會喚醒它
PONG_WITHIN = 20
REPORT_EVERY = 60
WORKERS = 4  # 同時處理幾則；回覆憑證約一分鐘有效
MAX_QUEUE = 200
REPLACED = 4000  # 中繼只保留最新的一條連線


class Replaced(Exception):
    """另一個 PDM 用同一把金鑰連上了。"""


def ready() -> bool:
    s = get_settings()
    return bool(s.line_channel_secret and s.line_access_token and s.line_relay_url and s.line_relay_token)


def connect_url() -> str:
    """https://… → wss://…/connect"""
    base = get_settings().line_relay_url.strip().rstrip("/")
    return base.replace("https://", "wss://", 1).replace("http://", "ws://", 1) + "/connect"


class Client:
    def __init__(self):
        self.state = {"connected": False, "since": None, "error": "", "last_event_at": None}
        self.queue: asyncio.Queue = asyncio.Queue(MAX_QUEUE)
        self.pong = asyncio.Event()
        self.saving = asyncio.Lock()

    # -------------------------------------------------- 狀態寫回資料庫，設定頁才看得到

    def _save(self) -> None:
        from app.db import SessionLocal
        from app.services.line import config

        with SessionLocal() as db:
            config.put(db, config.RELAY, {**self.state, "at": datetime.now(timezone.utc).isoformat()})
            db.commit()

    async def report(self, **changes) -> None:
        self.state.update(changes)
        async with self.saving:  # 定時回報和連線變化可能同時發生
            try:
                await asyncio.to_thread(self._save)
            except Exception:  # noqa: BLE001  資料庫暫時連不到，下一分鐘再寫
                log.exception("寫入連線狀態失敗")

    async def heartbeat(self) -> None:
        while True:
            await self.report()
            await asyncio.sleep(REPORT_EVERY)

    # -------------------------------------------------- 處理訊息

    async def work(self) -> None:
        from app.db import SessionLocal
        from app.services.line import chat

        while True:
            raw, signature = await self.queue.get()
            try:
                n = await asyncio.to_thread(chat.receive, SessionLocal, raw, signature)
                if n:
                    await self.report(last_event_at=datetime.now(timezone.utc).isoformat())
            except Exception:  # noqa: BLE001
                log.exception("處理 LINE 訊息失敗")
            finally:
                self.queue.task_done()

    async def take(self, ws, text: str) -> None:
        if text == "pong":
            self.pong.set()
            return
        try:
            m = json.loads(text)
            raw, signature, mid = base64.b64decode(m["body"], validate=True), m["signature"], m["id"]
        except (ValueError, KeyError, TypeError):
            log.warning("中繼送來看不懂的內容，已略過")
            return
        try:
            self.queue.put_nowait((raw, signature))
        except asyncio.QueueFull:
            log.warning("待處理的 LINE 訊息太多，請 LINE 稍後重送")
            return  # 不回報收到，中繼會回 503
        await ws.send(json.dumps({"ack": mid}))

    async def keep(self, ws) -> None:
        """定時確認連線還活著；沒有回應就關掉重連。"""
        while True:
            await asyncio.sleep(PING_EVERY)
            self.pong.clear()
            await ws.send("ping")
            try:
                await asyncio.wait_for(self.pong.wait(), PONG_WITHIN)
            except asyncio.TimeoutError:
                log.warning("中繼沒有回應，重新連線")
                await ws.close(code=1011)
                return

    async def session(self) -> None:
        from websockets.asyncio.client import connect
        from websockets.exceptions import ConnectionClosed

        head = {"Authorization": f"Bearer {get_settings().line_relay_token}"}
        async with connect(connect_url(), additional_headers=head, ping_interval=None, open_timeout=15, close_timeout=5,
                           max_size=2 * 1024 * 1024) as ws:
            log.info("已連上 LINE 中繼")
            await self.report(connected=True, since=datetime.now(timezone.utc).isoformat(), error="")
            keep = asyncio.create_task(self.keep(ws))
            try:
                async for text in ws:
                    await self.take(ws, text if isinstance(text, str) else text.decode())
            except ConnectionClosed:
                pass  # 斷線的原因看下面的代碼
            finally:
                keep.cancel()
            if ws.close_code == REPLACED:
                raise Replaced

    async def run(self) -> None:
        tasks = [asyncio.create_task(self.heartbeat()), *[asyncio.create_task(self.work()) for _ in range(WORKERS)]]
        wait = 1.0
        try:
            while True:
                started = asyncio.get_running_loop().time()
                error, replaced = "連線中斷，正在重新連線", False
                try:
                    await self.session()
                except Exception as e:  # noqa: BLE001
                    error = explain(e)
                    log.warning("LINE 中繼：%s", error)
                    replaced = isinstance(e, Replaced)
                await self.report(connected=False, since=None, error=error)
                stable = asyncio.get_running_loop().time() - started > 60
                wait = 60.0 if replaced else 1.0 if stable else min(60.0, wait * 2)  # 被取代時不要兩邊一直互搶
                await asyncio.sleep(wait * random.uniform(0.7, 1.3))
        finally:
            for t in tasks:
                t.cancel()


def explain(e: Exception) -> str:
    from websockets.exceptions import InvalidStatus

    if isinstance(e, Replaced):
        return "另一台 PDM 用同一把金鑰連上了中繼。測試機與正式機要各用自己的中繼與官方帳號"
    if isinstance(e, InvalidStatus):
        code = e.response.status_code
        return "中繼的金鑰不正確（PDM_LINE_RELAY_TOKEN 要和中繼的 RELAY_TOKEN 相同）" if code == 401 else f"中繼回應 HTTP {code}，請確認網址"
    return f"連不到中繼：{type(e).__name__}"


async def main() -> None:
    loop, me = asyncio.get_running_loop(), asyncio.current_task()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, me.cancel)
    try:
        if not ready():
            log.info("還沒設定 LINE（PDM_LINE_*），待命中")
            await asyncio.Event().wait()
        await Client().run()
    except asyncio.CancelledError:
        log.info("結束")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    asyncio.run(main())

"""P73 效能監看：每個請求的耗時與 SQL 查詢數（Server-Timing 標頭），超過門檻的請求記到 slow_requests。

- 只記路由樣板（例 /api/documents/{doc_id}），不記實際 ID 與查詢字串，避免存到個資。
- 寫入用另一個 session，失敗只寫 log，不影響原本的請求。
- 保留 30 天，由每日排程清理。
"""

import logging
import statistics
import threading
import time
from collections import defaultdict
from contextvars import ContextVar
from datetime import timedelta

from sqlalchemy import delete, event, func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import SlowRequest, User, utcnow

log = logging.getLogger("pdm.perf")

KEEP_DAYS = 30
WARN_PER_DAY = 50  # 最近 24 小時超過這個數量時，系統狀態顯示警告

# 目前請求的 [查詢數, SQL 秒數]；不在請求中時為 None
_stats: ContextVar[list | None] = ContextVar("pdm_request_sql", default=None)
_installed: set[int] = set()
_lock = threading.Lock()


def threshold_ms() -> int:
    return get_settings().slow_request_ms


def install(engine) -> None:
    """在 engine 上掛 SQL 計數（每個 engine 只掛一次）。"""
    with _lock:
        if id(engine) in _installed:
            return
        _installed.add(id(engine))

    @event.listens_for(engine, "before_cursor_execute")
    def _before(conn, cursor, statement, parameters, context, executemany):
        if _stats.get() is not None:
            conn.info.setdefault("pdm_t0", []).append(time.perf_counter())

    @event.listens_for(engine, "after_cursor_execute")
    def _after(conn, cursor, statement, parameters, context, executemany):
        st = _stats.get()
        starts = conn.info.get("pdm_t0")
        if st is not None and starts:
            st[0] += 1
            st[1] += time.perf_counter() - starts.pop()


def start() -> tuple:
    """請求開始：回傳 token（給 finish）。"""
    st = [0, 0.0]
    return _stats.set(st), st, time.perf_counter()


def finish(token) -> tuple[float, int, float]:
    """請求結束：回傳（總毫秒, 查詢數, SQL 毫秒）。"""
    var_token, st, t0 = token
    _stats.reset(var_token)
    return (time.perf_counter() - t0) * 1000, st[0], st[1] * 1000


def server_timing(total_ms: float, queries: int, db_ms: float) -> str:
    return f'app;dur={total_ms:.1f}, db;dur={db_ms:.1f};desc="{queries} queries"'


def route_template(scope: dict) -> str:
    """路由樣板（不含 ID 與查詢字串）；找不到路由時只留前兩層路徑。"""
    path = getattr(scope.get("route"), "path", None)
    if path:
        return path[:255]
    parts = [p for p in (scope.get("path") or "").split("/") if p][:2]
    return ("/" + "/".join(parts) + "/…")[:255]


class TimingMiddleware:
    """ASGI middleware：加上 Server-Timing 標頭，超過門檻的 /api 請求寫入 slow_requests。"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        token = start()
        status = {"code": 0}

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                queries, db_ms = token[1][0], token[1][1] * 1000
                total_ms = (time.perf_counter() - token[2]) * 1000
                headers = list(message.get("headers", []))
                headers.append((b"server-timing", server_timing(total_ms, queries, db_ms).encode()))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            total_ms, queries, db_ms = finish(token)
            path = scope.get("path") or ""
            if path.startswith("/api/") and path != "/api/health" and total_ms >= threshold_ms():
                from anyio import to_thread

                user_id = (scope.get("state") or {}).get("pdm_user_id")
                await to_thread.run_sync(record, scope.get("method", ""), route_template(scope), status["code"], total_ms, queries,
                                         db_ms, user_id)


def record(method: str, route: str, status_code: int, total_ms: float, queries: int, db_ms: float, user_id: int | None) -> None:
    """寫入一筆慢請求（另開 session；任何錯誤都吞掉只寫 log）。"""
    from app.db import SessionLocal

    try:
        with SessionLocal() as db:
            db.add(SlowRequest(method=method[:8], route=route, status_code=status_code, duration_ms=int(total_ms),
                               queries=queries, db_ms=int(db_ms), user_id=user_id))
            db.commit()
    except Exception:  # noqa: BLE001  監看失敗不能影響原本的請求
        log.warning("寫入慢請求紀錄失敗", exc_info=True)


def purge(db: Session) -> dict:
    """刪除超過 30 天的紀錄（每日排程）。"""
    n = db.execute(delete(SlowRequest).where(SlowRequest.created_at < utcnow() - timedelta(days=KEEP_DAYS))).rowcount or 0
    return {"slow_requests_purged": n}


def count_since(db: Session, hours: int = 24) -> int:
    return db.scalar(select(func.count()).select_from(SlowRequest).where(SlowRequest.created_at >= utcnow() - timedelta(hours=hours))) or 0


def _p95(values: list[int]) -> int:
    if len(values) < 2:
        return values[0] if values else 0
    return int(statistics.quantiles(values, n=20, method="inclusive")[18])


def summary(db: Session, days: int = 7, recent: int = 50) -> dict:
    """依路由彙總最近 days 天的慢請求，附最近 recent 筆明細。"""
    since = utcnow() - timedelta(days=days)
    rows = db.execute(
        select(SlowRequest.method, SlowRequest.route, SlowRequest.duration_ms, SlowRequest.queries, SlowRequest.created_at)
        .where(SlowRequest.created_at >= since)
    ).all()
    groups: dict[tuple, list] = defaultdict(list)
    for method, route, ms, q, at in rows:
        groups[(method, route)].append((ms, q, at))
    routes = []
    for (method, route), vals in groups.items():
        ms = sorted(v[0] for v in vals)
        routes.append({
            "method": method, "route": route, "count": len(vals), "p95_ms": _p95(ms), "max_ms": ms[-1],
            "avg_queries": round(sum(v[1] for v in vals) / len(vals), 1), "last_at": max(v[2] for v in vals),
        })
    routes.sort(key=lambda r: (-r["count"], -r["max_ms"]))
    latest = db.execute(
        select(SlowRequest, User.display_name).outerjoin(User, SlowRequest.user_id == User.id)
        .order_by(SlowRequest.id.desc()).limit(recent)
    ).all()
    return {
        "threshold_ms": threshold_ms(),
        "days": days,
        "total": len(rows),
        "last_24h": count_since(db),
        "routes": routes,
        "recent": [
            {"id": r.id, "created_at": r.created_at, "method": r.method, "route": r.route, "status_code": r.status_code,
             "duration_ms": r.duration_ms, "queries": r.queries, "db_ms": r.db_ms, "user": name}
            for r, name in latest
        ],
    }

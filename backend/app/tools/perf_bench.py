# ruff: noqa: E501
"""P73 效能量測工具：在同一個行程內用 TestClient 打常用 API，記錄耗時與 SQL 查詢數。

    python -m app.tools.perf_bench --rounds 5 --out bench.json --md bench.md [--compare old.json]

- 先用 perf_seed 產生資料；以第一位管理員（perf000）與一般工程師兩種身分量測。
- 每個情境先暖機一次，再量測 rounds 次，記錄 p50／p95／最大毫秒數、SQL 查詢數、最慢的 3 條 SQL、回應大小。
- 預算：一般 API p95 300 ms，搜尋與報表 800 ms，全部專案的年度彙總報表 1500 ms；有情境超過預算時結束代碼為 1。
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field

from sqlalchemy import event, func, select

FAST, SLOW, HEAVY = 300, 800, 1500  # HEAVY：全部專案、整年度的彙總報表


@dataclass
class Case:
    name: str
    path: str
    who: str = "admin"  # admin / engineer
    budget: int = FAST
    method: str = "GET"
    json: dict | None = None


@dataclass
class Result:
    name: str
    path: str
    who: str
    budget: int
    status: int = 0
    times: list[float] = field(default_factory=list)
    queries: int = 0
    slowest: list[tuple[float, str]] = field(default_factory=list)
    size: int = 0
    error: str = ""

    @property
    def p50(self) -> float:
        return statistics.median(self.times) if self.times else 0.0

    @property
    def p95(self) -> float:
        if not self.times:
            return 0.0
        s = sorted(self.times)
        return s[min(len(s) - 1, int(round(0.95 * (len(s) - 1))))]

    @property
    def ok(self) -> bool:
        return not self.error and self.status < 400 and self.p95 <= self.budget

    def to_dict(self) -> dict:
        return {"name": self.name, "path": self.path, "who": self.who, "budget": self.budget, "status": self.status, "p50": round(self.p50, 1), "p95": round(self.p95, 1),
                "max": round(max(self.times), 1) if self.times else 0, "queries": self.queries, "size": self.size, "ok": self.ok, "error": self.error,
                "slowest": [{"ms": round(ms, 1), "sql": sql} for ms, sql in self.slowest]}


class QueryCounter:
    """以 SQLAlchemy 事件計數與計時。只計算目前執行緒（TestClient 的請求在別的執行緒跑，所以用全域開關）。"""

    def __init__(self, engine):
        self.engine = engine
        self.active = False
        self.lock = threading.Lock()
        self.items: list[tuple[float, str]] = []
        event.listen(engine, "before_cursor_execute", self._before)
        event.listen(engine, "after_cursor_execute", self._after)

    def _before(self, conn, cursor, statement, parameters, context, executemany):
        conn.info.setdefault("_perf_t", []).append(time.perf_counter())

    def _after(self, conn, cursor, statement, parameters, context, executemany):
        t0 = conn.info["_perf_t"].pop()
        if self.active:
            with self.lock:
                self.items.append(((time.perf_counter() - t0) * 1000, " ".join(statement.split())[:400]))

    @contextmanager
    def capture(self):
        self.items = []
        self.active = True
        try:
            yield self
        finally:
            self.active = False

    def close(self):
        event.remove(self.engine, "before_cursor_execute", self._before)
        event.remove(self.engine, "after_cursor_execute", self._after)


def build_cases(db) -> list[Case]:
    from app import models as m

    def one(stmt):
        return db.scalar(stmt.limit(1))

    doc = one(select(m.Document.id).where(m.Document.doc_type == m.DocType.drawing_2d).order_by(m.Document.id.desc()))
    top = one(select(m.BomLine.version_id).group_by(m.BomLine.version_id).order_by(func.count().desc()))
    top_doc = db.scalar(select(m.DocumentVersion.document_id).where(m.DocumentVersion.id == top)) if top else None
    child = one(select(m.BomLine.child_document_id).where(m.BomLine.child_document_id.is_not(None)).order_by(m.BomLine.id.desc()))
    body = one(select(m.Document.doc_number).where(m.Document.revision_in_number.is_(True)).order_by(m.Document.id))
    fname = one(select(m.DocumentVersion.filename).order_by(m.DocumentVersion.id.desc()))
    proj = one(select(m.Project.id).order_by(m.Project.id))
    cases = [
        Case("文件清單 第 1 頁", "/api/documents?limit=50"),
        Case("文件清單 第 50 頁", "/api/documents?limit=50&offset=2450"),
        Case("文件清單（工程師）", "/api/documents?limit=50", "engineer"),
        Case("搜尋 圖號", f"/api/documents?q={body[:8] if body else 'RSH'}", budget=SLOW),
        Case("搜尋 完整圖號", f"/api/documents?q={(body or 'RSH000A0000') + '00'}", budget=SLOW),
        Case("搜尋 標題", "/api/documents?q=蝸桿", budget=SLOW),
        Case("搜尋 檔名", f"/api/documents?q={(fname or 'x.SLDDRW').split(' ')[0][-6:]}", budget=SLOW),
        Case("搜尋 沒有結果", "/api/documents?q=不存在的零件XYZ", budget=SLOW),
        Case("全文搜尋", "/api/documents?q=表面粗度&content=true", budget=SLOW),
        Case("只看已發行", "/api/documents?released_only=true&limit=50"),
        Case("依專案與類型", f"/api/documents?project_id={proj}&doc_type=drawing_2d&limit=50"),
        Case("文件明細", f"/api/documents/{doc}"),
        Case("文件版次", f"/api/documents/{doc}/versions"),
        Case("BOM 展開 全部層", f"/api/documents/{top_doc}/bom?levels=10", budget=SLOW),
        Case("反查用在哪裡", f"/api/documents/{child}/where-used"),
        Case("料號清單", "/api/items?limit=50"),
        Case("料號搜尋", "/api/items?q=蝸", budget=SLOW),
        Case("外購件清單", "/api/parts?limit=50"),
        Case("外購件搜尋", "/api/parts?q=BNK", budget=SLOW),
        Case("首頁（管理員）", "/api/dashboard/me", budget=SLOW),
        Case("首頁（工程師）", "/api/dashboard/me", "engineer", budget=SLOW),
        Case("通知清單", "/api/notifications", "engineer"),
        Case("未讀通知數", "/api/notifications/unread-count", "engineer"),
        Case("審核單清單", "/api/reviews"),
        Case("我的審核待辦", "/api/reviews/inbox", "engineer"),
        Case("ECR 清單", "/api/changes/ecr"),
        Case("ECN 清單", "/api/changes/ecn"),
        Case("稽核紀錄", "/api/audit", budget=SLOW),
        Case("稽核紀錄 依動作", "/api/audit?action=login", budget=SLOW),
        Case("報表統計", "/api/reports/summary", budget=HEAVY),
        Case("報表統計 單一專案", f"/api/reports/summary?project_id={proj}", budget=SLOW),
        Case("帳號權限總覽", "/api/access-review/overview", budget=SLOW),
        Case("圖號申請清單", "/api/numbers"),
        Case("例行維護", "/api/maintenance"),
        Case("上線驗收總覽", "/api/go-live"),
    ]
    return cases


def run(rounds: int = 5, only: str = "", out=print) -> list[Result]:
    from fastapi.testclient import TestClient

    from app import models as m
    from app.db import SessionLocal, engine
    from app.main import app
    from app.security import create_access_token

    with SessionLocal() as db:
        admin = db.scalar(select(m.User).where(m.User.username == "perf000")) or db.scalar(select(m.User).where(m.User.role == m.Role.admin).order_by(m.User.id))
        eng = db.scalar(select(m.User).where(m.User.role == m.Role.engineer, m.User.is_active.is_(True)).order_by(m.User.id))
        if not admin or not eng:
            sys.exit("找不到管理員或工程師帳號，請先執行 perf_seed")
        tokens = {"admin": create_access_token(admin.id), "engineer": create_access_token(eng.id)}
        cases = build_cases(db)
    if only:
        keys = [k for k in only.split(",") if k]
        cases = [c for c in cases if any(k in c.name for k in keys)]
    counter = QueryCounter(engine)
    results = []
    try:
        with TestClient(app) as client:
            for c in cases:
                res = Result(c.name, c.path, c.who, c.budget)
                h = {"Authorization": f"Bearer {tokens[c.who]}"}
                try:
                    client.request(c.method, c.path, headers=h, json=c.json)  # 暖機
                    for _ in range(rounds):
                        with counter.capture():
                            t0 = time.perf_counter()
                            r = client.request(c.method, c.path, headers=h, json=c.json)
                            ms = (time.perf_counter() - t0) * 1000
                        res.times.append(ms)
                        res.status, res.size, res.queries = r.status_code, len(r.content), len(counter.items)
                        res.slowest = sorted(counter.items, reverse=True)[:3]
                        if r.status_code >= 400:
                            res.error = r.text[:200]
                            break
                except Exception as e:  # noqa: BLE001
                    res.error = f"{type(e).__name__}: {e}"[:200]
                results.append(res)
                mark = "OK " if res.ok else "!! "
                out(f"{mark}{c.name:18s} p50 {res.p50:7.1f}  p95 {res.p95:7.1f} ms  查詢 {res.queries:4d}  {res.size / 1024:7.1f} KB  {res.error[:80]}")
    finally:
        counter.close()
    return results


def to_markdown(results: list[Result], compare: dict | None = None) -> str:
    head = "| 情境 | 身分 | p50 (ms) | p95 (ms) | 預算 | SQL 數 | 回應 KB | 判定 |" + (" 與前次比 |" if compare else "")
    lines = [head, "|" + "---|" * (8 + (1 if compare else 0))]
    for r in results:
        row = f"| {r.name} | {'管理員' if r.who == 'admin' else '工程師'} | {r.p50:.0f} | {r.p95:.0f} | {r.budget} | {r.queries} | {r.size / 1024:.1f} | {'✅' if r.ok else '❌ ' + (r.error[:40] or '超過預算')} |"
        if compare:
            old = compare.get(r.name)
            row += f" {_delta(old, r)} |"
        lines.append(row)
    return "\n".join(lines) + "\n"


def _delta(old: dict | None, r: Result) -> str:
    if not old or not old.get("p95"):
        return "—"
    pct = (r.p95 - old["p95"]) / old["p95"] * 100
    return f"{old['p95']:.0f} → {r.p95:.0f}（{pct:+.0f}%）；SQL {old['queries']} → {r.queries}"


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description="量測常用 API 的速度與 SQL 查詢數")
    p.add_argument("--rounds", type=int, default=5)
    p.add_argument("--only", default="", help="只跑名稱包含這些文字的情境（逗號分隔）")
    p.add_argument("--out", help="輸出 JSON")
    p.add_argument("--md", help="輸出 Markdown 表格")
    p.add_argument("--compare", help="和先前的 JSON 比較")
    a = p.parse_args(argv)
    results = run(a.rounds, a.only)
    old = None
    if a.compare:
        with open(a.compare, encoding="utf-8") as f:
            old = {x["name"]: x for x in json.load(f)["results"]}
    if a.out:
        from app.db import engine

        with open(a.out, "w", encoding="utf-8") as f:
            json.dump({"dialect": engine.dialect.name, "rounds": a.rounds, "results": [r.to_dict() for r in results]}, f, ensure_ascii=False, indent=1)
    if a.md:
        with open(a.md, "w", encoding="utf-8") as f:
            f.write(to_markdown(results, old))
    bad = [r for r in results if not r.ok]
    print(f"\n{len(results) - len(bad)}/{len(results)} 個情境在預算內")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()

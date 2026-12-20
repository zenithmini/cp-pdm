"""P73 大量資料效能：查詢數不隨筆數增加、批次查詢結果與逐筆相同、慢請求紀錄、量測工具可執行。"""

from argparse import Namespace
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.db import SessionLocal, engine
from app.tools import perf_bench, perf_seed
from tests.conftest import login


def seed(docs=120, users=8, projects=3, versions=3.0):
    args = Namespace(docs=docs, versions_per_doc=versions, users=users, projects=projects, notifications_per_user=20, audit=300, seed=7)
    with engine.begin() as conn:
        counts = perf_seed.Seeder(conn, args, out=lambda *a, **k: None).run()
        perf_seed._fix_sequences(conn)  # Postgres：明確指定 id 寫入後要調整序號
    return counts


def perf_user(client, i=0):
    return login(client, f"perf{i:03d}", "password123")


@pytest.fixture
def counter():
    c = perf_bench.QueryCounter(engine)
    yield c
    c.close()


def queries(client, counter, path, headers) -> int:
    with counter.capture():
        r = client.get(path, headers=headers)
    assert r.status_code == 200, r.text
    return len(counter.items)


# ---------------------------------------------------------------- 查詢數


def test_list_query_counts_do_not_grow_with_page_size(client, counter):
    seed()
    admin = perf_user(client, 0)
    for path in ("/api/documents?limit={n}", "/api/documents?q=RSH&limit={n}", "/api/items?limit={n}", "/api/parts?limit={n}",
                 "/api/changes/ecn?limit={n}"):
        small = queries(client, counter, path.format(n=5), admin)
        big = queries(client, counter, path.format(n=60), admin)
        assert big <= small + 2, f"{path}：每頁 5 筆 {small} 個查詢，60 筆 {big} 個"
    assert queries(client, counter, "/api/documents?limit=50", admin) <= 30


def test_dashboard_and_inbox_query_counts_are_bounded(client, counter):
    seed()
    eng = perf_user(client, 3)
    admin = perf_user(client, 0)
    assert queries(client, counter, "/api/reviews/inbox", eng) <= 40
    assert queries(client, counter, "/api/dashboard/me", admin) <= 120
    assert queries(client, counter, "/api/notifications", eng) <= 10
    assert queries(client, counter, "/api/reports/summary", admin) <= 90


# ---------------------------------------------------------------- 批次查詢與逐筆結果相同


def test_batch_helpers_match_single_versions(client):
    seed(docs=150)
    from app.models import Document, FieldReport, Item, PurchasedPart
    from app.services import field_reports, periodic_review, reuse

    with SessionLocal() as db:
        docs = db.scalars(select(Document).order_by(Document.id)).all()
        cfg = periodic_review.get_config(db)
        many = periodic_review.info_many(db, docs, cfg)
        assert any(v for v in many.values())
        for d in docs:
            assert many[d.id] == periodic_review.info(db, d, cfg)

        full = reuse.usage_map(db)
        numbers = set(db.scalars(select(Item.number)).all())
        part_ids = set(db.scalars(select(PurchasedPart.id)).all())
        some = reuse.usage_for(db, numbers, part_ids)
        assert some and some == {k: v for k, v in full.items() if (k[0] == "item" and k[1] in numbers) or (k[0] == "part" and k[1] in part_ids)}

        reports = db.scalars(select(FieldReport)).all()
        old = field_reports._old_report_ids(db, [r.id for r in reports])
        assert old == {r.id for r in reports if field_reports._is_old(r)}


def test_report_lists_are_capped_on_screen_but_complete_in_export(client, monkeypatch):
    seed(docs=150)
    admin = perf_user(client, 0)
    from app.api import reports as reports_api

    monkeypatch.setattr(reports_api, "LIST_CAP", 3)
    data = client.get("/api/reports/summary", headers=admin).json()
    totals = data["list_totals"]
    assert totals, "測試資料應該有超過 3 筆的清單"
    for key, n in totals.items():
        sec, name = key.split(".")
        assert len(data[sec][name]) == 3 and n > 3
    assert all(len(p["unreleased"]) <= 20 for p in data["projects"])
    r = client.get("/api/reports/export.xlsx", headers=admin)
    assert r.status_code == 200


def test_monthly_trend_sql_matches_python(client, monkeypatch):
    """Postgres 用 SQL 依月份分組；sqlite 走 Python。兩種算法用同一份資料比對（sqlite 上強制走 Python 兩次也要一致）。"""
    seed(docs=150)
    from app.services import reports

    with SessionLocal() as db:
        start, end = reports.default_range()
        a = reports.monthly_trend(db, start, end, None)
        monkeypatch.setattr(reports, "_sql_zone", lambda db: None)
        assert reports.monthly_trend(db, start, end, None) == a
        assert sum(a["series"]["documents"]) > 0


# ---------------------------------------------------------------- 慢請求


def test_slow_requests_recorded_without_ids(client, make_user, monkeypatch):
    from app.config import get_settings
    from app.models import Document, SlowRequest, utcnow

    seed(docs=20)
    admin = perf_user(client, 0)
    with SessionLocal() as db:
        doc_id = db.scalar(select(Document.id).order_by(Document.id.desc()))
    r = client.get(f"/api/documents/{doc_id}", headers=admin)
    assert "app;dur=" in r.headers["server-timing"] and "queries" in r.headers["server-timing"]
    with SessionLocal() as db:
        assert db.scalar(select(SlowRequest.id)) is None  # 預設門檻 1000 毫秒，不會記錄

    monkeypatch.setattr(get_settings(), "slow_request_ms", 0)
    client.get(f"/api/documents/{doc_id}?secret=abc", headers=admin)
    client.get("/api/health")
    data = client.get("/api/system/slow-requests", headers=admin).json()
    routes = {x["route"] for x in data["routes"]}
    assert "/api/documents/{doc_id}" in routes
    assert not any(str(doc_id) in x or "secret" in x for x in routes)
    assert "/api/health" not in routes
    row = next(x for x in data["recent"] if x["route"] == "/api/documents/{doc_id}")
    assert row["user"] and row["queries"] > 0 and row["status_code"] == 200
    assert data["threshold_ms"] == 0 and data["last_24h"] >= 1

    eng = make_user("lin")
    assert client.get("/api/system/slow-requests", headers=eng).status_code == 403

    status = {i["key"]: i for i in client.get("/api/system/status", headers=admin).json()["items"]}
    assert status["performance"]["status"] == "ok"
    from app.services import perf

    with SessionLocal() as db:
        db.add_all([SlowRequest(method="GET", route="/api/x", duration_ms=2000) for _ in range(perf.WARN_PER_DAY + 1)])
        db.add(SlowRequest(method="GET", route="/api/old", duration_ms=2000, created_at=utcnow() - timedelta(days=31)))
        db.commit()
    status = {i["key"]: i for i in client.get("/api/system/status", headers=admin).json()["items"]}
    assert status["performance"]["status"] == "warn"
    with SessionLocal() as db:
        assert perf.purge(db)["slow_requests_purged"] == 1
        db.commit()
        assert db.scalar(select(SlowRequest.id).where(SlowRequest.route == "/api/old")) is None


# ---------------------------------------------------------------- 工具與 migration


def test_small_seed_and_bench_run(client, tmp_path):
    counts = seed(docs=200)
    assert counts["documents"] == 200 and counts["document_versions"] >= 200
    results = perf_bench.run(rounds=1, out=lambda *a: None)
    assert len(results) >= 30
    bad = [(r.name, r.error) for r in results if r.error]
    assert not bad, bad
    md = perf_bench.to_markdown(results, {r.name: {"p95": r.p95, "queries": r.queries} for r in results})
    assert "| 文件清單 第 1 頁 |" in md


def test_seed_refuses_non_perf_database():
    with pytest.raises(SystemExit):
        perf_seed._guard("postgresql+psycopg://pdm@localhost/pdm", False)
    perf_seed._guard("postgresql+psycopg://pdm@localhost/pdm_perf", False)


def test_migration_downgrade():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0057")
    insp = inspect(engine)
    assert "slow_requests" not in insp.get_table_names()
    assert "ix_documents_updated_id" not in {i["name"] for i in insp.get_indexes("documents")}
    command.upgrade(cfg, "head")
    insp = inspect(engine)
    assert "slow_requests" in insp.get_table_names()
    assert "ix_documents_updated_id" in {i["name"] for i in insp.get_indexes("documents")}

"""設計知識搜尋的收藏、團隊常見問題、搜尋紀錄與統計（P86）。"""

from __future__ import annotations

import io
from collections import Counter
from datetime import date, datetime, time, timedelta

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from app.models import KnowledgeQuery, KnowledgeSaved, Role, User, utcnow
from app.services import audit
from app.services.versioning import VersioningError

KEEP_DAYS = 365
MAX_SAVED = 100


def fail(status: int, msg: str):
    raise VersioningError(status, msg)


def _editor(user: User) -> bool:
    return user.role in (Role.admin, Role.engineer)


# ---------------------------------------------------------------- 收藏


def saved_out(x: KnowledgeSaved, user: User) -> dict:
    return {"id": x.id, "q": x.q, "types": x.types or [], "title": x.title or x.q, "shared": x.shared,
            "mine": x.user_id == user.id, "owner": x.user.display_name if x.user else "",
            "can_delete": x.user_id == user.id or user.role == Role.admin, "created_at": x.created_at.isoformat()}


def saved_list(db: Session, user: User) -> dict:
    rows = db.scalars(select(KnowledgeSaved).where(or_(KnowledgeSaved.user_id == user.id, KnowledgeSaved.shared.is_(True)))
                      .order_by(KnowledgeSaved.id.desc())).all()
    return {"shared": [saved_out(x, user) for x in rows if x.shared],
            "mine": [saved_out(x, user) for x in rows if not x.shared and x.user_id == user.id]}


def save(db: Session, user: User, data: dict) -> KnowledgeSaved:
    q = str(data.get("q") or "").strip()[:200]
    if not q:
        fail(422, "請輸入要收藏的搜尋")
    shared = bool(data.get("shared"))
    if shared and not _editor(user):
        fail(403, "只有工程師以上可以設為團隊常見問題")
    n = len(db.scalars(select(KnowledgeSaved.id).where(KnowledgeSaved.user_id == user.id)).all())
    if n >= MAX_SAVED:
        fail(422, f"每人最多收藏 {MAX_SAVED} 筆")
    from app.services.knowledge import ADAPTERS

    types = [t for t in (data.get("types") or []) if t in ADAPTERS]
    x = KnowledgeSaved(user_id=user.id, q=q, types=types, title=str(data.get("title") or "").strip()[:200], shared=shared)
    db.add(x)
    db.flush()
    audit.log(db, user, "knowledge_save", "knowledge_saved", x.id, q=q, shared=shared)
    return x


def unsave(db: Session, user: User, sid: int) -> None:
    x = db.get(KnowledgeSaved, sid)
    if not x:
        fail(404, "找不到這筆收藏")
    if x.user_id != user.id and user.role != Role.admin:
        fail(403, "只能刪除自己的收藏")
    audit.log(db, user, "knowledge_unsave", "knowledge_saved", x.id, q=x.q)
    db.delete(x)
    db.flush()


# ---------------------------------------------------------------- 點擊紀錄


def click(db: Session, user: User, query_id: int, type_: str, ref_id: int, rank: int | None) -> None:
    from app.services.knowledge import ADAPTERS

    row = db.get(KnowledgeQuery, query_id)
    if not row or row.user_id != user.id:
        fail(404, "找不到這筆搜尋紀錄")
    if type_ not in ADAPTERS:
        fail(422, "來源類型不正確")
    if not row.clicked_type:  # 只記第一次點擊（統計「找得到」與名次）
        row.clicked_type, row.clicked_id = type_, int(ref_id)
        row.clicked_rank = max(1, int(rank)) if rank else None
    db.flush()


# ---------------------------------------------------------------- 統計


def _range(since: date | None, until: date | None) -> tuple[date, date]:
    from app.services import reports

    until = until or reports.today()
    since = since or until - timedelta(days=89)
    if since > until:
        fail(422, "起日不能晚於迄日")
    return since, until


def _rows(db: Session, since: date, until: date) -> list[KnowledgeQuery]:
    from app.services import reports

    tz = reports.tz()
    start = datetime.combine(since, time.min, tzinfo=tz)
    end = datetime.combine(until + timedelta(days=1), time.min, tzinfo=tz)
    return list(db.scalars(select(KnowledgeQuery).where(KnowledgeQuery.created_at >= start, KnowledgeQuery.created_at < end)
                           .order_by(KnowledgeQuery.id)).all())


def _norm(q: str) -> str:
    return " ".join(q.lower().split())


def stats(db: Session, user: User, since: date | None = None, until: date | None = None) -> dict:
    if not _editor(user):
        fail(403, "只有工程師以上可以看搜尋統計")
    since, until = _range(since, until)
    rows = _rows(db, since, until)
    from app.services import reports
    from app.services.knowledge import SOURCES

    label = {}
    for r in rows:
        label.setdefault(_norm(r.q), r.q)
    top = Counter(_norm(r.q) for r in rows)
    zero = Counter(_norm(r.q) for r in rows if r.total == 0)
    clicked = [r for r in rows if r.clicked_type]
    ranks = [r.clicked_rank for r in clicked if r.clicked_rank]
    by_source = Counter(r.clicked_type for r in clicked)
    weeks: Counter = Counter()
    for r in rows:
        d = reports.local(r.created_at).date() if r.created_at else since
        weeks[(d - timedelta(days=d.weekday())).isoformat()] += 1
    users = len({r.user_id for r in rows if r.user_id})
    return {
        "since": since.isoformat(), "until": until.isoformat(),
        "searches": len(rows), "users": users,
        "zero_count": sum(1 for r in rows if r.total == 0),
        "click_rate": round(len(clicked) / len(rows), 3) if rows else None,
        "avg_rank": round(sum(ranks) / len(ranks), 2) if ranks else None,
        "semantic_rate": round(sum(1 for r in rows if r.semantic) / len(rows), 3) if rows else None,
        "top": [{"q": label[k], "count": n, "zero": zero.get(k, 0)} for k, n in top.most_common(20)],
        "zero": [{"q": label[k], "count": n} for k, n in zero.most_common(20)],
        "by_source": [{"type": t, "label": SOURCES.get(t, t), "count": n} for t, n in by_source.most_common()],
        "weekly": [{"week": w, "count": weeks[w]} for w in sorted(weeks)],
    }


def export_stats(db: Session, user: User, since: date | None = None, until: date | None = None) -> bytes:
    from openpyxl import Workbook

    from app.services import reports
    from app.services.ecn_effectivity import _sheet

    st = stats(db, user, since, until)
    wb = Workbook()
    _sheet(wb, "熱門查詢", ["查詢", "次數", "其中零結果"], [[x["q"], x["count"], x["zero"]] for x in st["top"]], [40, 10, 12], first=True)
    _sheet(wb, "零結果查詢", ["查詢", "次數"], [[x["q"], x["count"]] for x in st["zero"]], [40, 10])
    _sheet(wb, "各來源點擊", ["來源", "點擊次數"], [[x["label"], x["count"]] for x in st["by_source"]], [20, 12])
    _sheet(wb, "每週搜尋量", ["週（週一）", "搜尋次數"], [[x["week"], x["count"]] for x in st["weekly"]], [16, 12])
    rows = _rows(db, date.fromisoformat(st["since"]), date.fromisoformat(st["until"]))
    from app.services.knowledge import SOURCES

    names = dict(db.execute(select(User.id, User.display_name).where(User.id.in_({r.user_id for r in rows if r.user_id}))).all())

    _sheet(wb, "搜尋紀錄", ["時間", "使用者", "查詢", "結果數", "語意", "點擊來源", "點擊名次"],
           [[reports.local(r.created_at).strftime("%Y-%m-%d %H:%M") if r.created_at else "", names.get(r.user_id, ""), r.q, r.total,
             "是" if r.semantic else "", SOURCES.get(r.clicked_type, ""), r.clicked_rank or ""] for r in rows],
           [18, 10, 40, 10, 8, 16, 10])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def purge(db: Session, days: int = KEEP_DAYS) -> int:
    """刪除超過保留天數的搜尋紀錄。"""
    n = db.execute(delete(KnowledgeQuery).where(KnowledgeQuery.created_at < utcnow() - timedelta(days=days))).rowcount or 0
    db.commit()
    return n

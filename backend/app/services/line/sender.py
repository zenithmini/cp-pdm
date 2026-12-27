"""送出 LINE 通知。每分鐘執行一次（tick）。

- 同一人短時間內的多件事合併成一則；下班時間與假日的留到早上彙整
- 內容在第一次送出時固定，重試用同一把 retry key，LINE 不會重複送達；23 小時後放棄
- 當月用量達八成只馬上送緊急的，其餘併入彙整；用完就停止（系統內通知照常），並提醒管理員
"""

import logging
import uuid
from collections import defaultdict
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session, selectinload

from app.models import (
    Inquiry,
    LineAccount,
    LineCode,
    LineEvent,
    LineNotice,
    LinePush,
    Role,
    SalesOrder,
    SalesRequest,
    User,
    utcnow,
)
from app.services import permissions, reports
from app.services.line import api, cards, config
from app.services.notify import notify

log = logging.getLogger("pdm.line")
GIVE_UP = timedelta(hours=23)  # LINE 保留 retry key 24 小時
CLAIM = timedelta(minutes=5)  # 送出中；程式中斷時過了這段時間再試
KEEP_DAYS = 90
SOFT = 0.8


# ---------------------------------------------------------------- 用量


def month(now: datetime) -> str:
    return f"{reports.local(now):%Y-%m}"


def usage(db: Session, now: datetime, refresh: bool = False) -> dict:
    """當月額度與用量：每小時向 LINE 查一次，中間加上自己送出的則數。limit 是 None 代表沒有上限或查不到。"""
    u = config.value(db, config.USAGE)
    stale = u.get("month") != month(now) or not u.get("at") or now - datetime.fromisoformat(u["at"]) > timedelta(hours=1)
    if stale or refresh:
        told = u.get("told", []) if u.get("month") == month(now) else []
        try:
            quota = api.call("GET", "/v2/bot/message/quota")
            used = api.call("GET", "/v2/bot/message/quota/consumption").get("totalUsage", 0)
            u = {"limit": quota.get("value") if quota.get("type") == "limited" else None, "used": used, "error": ""}
        except api.LineError as e:
            log.warning("查不到 LINE 用量：%s", e.message)
            last = known(db, now) or {}  # 查不到時用上次的數字加上之後送出的
            u = {"limit": u.get("limit"), "used": last.get("used", 0), "error": e.message}
        u = {**u, "month": month(now), "at": now.isoformat(), "told": told}
        config.put(db, config.USAGE, u)
        db.commit()
    return _add_sent(db, u)


def _add_sent(db: Session, u: dict) -> dict:
    # 含等於：同一次執行是先查用量再送出，時間相同
    sent = db.scalar(select(func.count()).select_from(LinePush).where(
        LinePush.status == "sent", LinePush.sent_at >= datetime.fromisoformat(u["at"]))) or 0
    return {**u, "used": u["used"] + sent}


def known(db: Session, now: datetime) -> dict | None:
    """目前所知的用量，不向 LINE 查詢；這個月還沒查過時回傳 None。"""
    u = config.value(db, config.USAGE)
    return _add_sent(db, u) if u.get("month") == month(now) and u.get("at") else None


def level(u: dict) -> str:
    """ok／soft（達八成）／full（用完）。"""
    if not u.get("limit"):
        return "ok"
    return "full" if u["used"] >= u["limit"] else "soft" if u["used"] >= u["limit"] * SOFT else "ok"


def _warn_admins(db: Session, u: dict, lv: str) -> None:
    """每月每個階段提醒管理員一次。"""
    if lv == "ok":
        return
    stored = config.value(db, config.USAGE)
    if lv in stored.get("told", []):
        return
    admins = db.scalars(select(User).where(User.role == Role.admin, User.is_active.is_(True))).all()
    if lv == "full":
        title, body = "LINE 本月則數已用完", "下個月之前只在 PDM 內通知，LINE 查詢不受影響。需要時請到 LINE 官方帳號管理後台調整方案。"
    else:
        title, body = "LINE 本月則數已用八成", "接下來只馬上通知要處理與交期有狀況的，其餘併入每天早上的彙整。"
    notify(db, admins, title, f"已用 {u['used']}／{u['limit']} 則。{body}", "/line-settings")
    config.put(db, config.USAGE, {**stored, "told": [*stored.get("told", []), lv]})
    db.commit()


# ---------------------------------------------------------------- 送出


def visible(db: Session, user: User, card: cards.Card) -> bool:
    """送出前再確認：職務改了或訂單換人負責就不送。"""
    from app.services import sales_common as sc
    from app.services import sales_orders, sales_requests

    kind, oid = card.ref or ("", 0)
    if kind == "order":
        return db.scalar(select(SalesOrder.id).where(SalesOrder.id == oid, sales_orders.scope(user))) is not None
    if kind == "request":
        return db.scalar(select(SalesRequest.id).where(SalesRequest.id == oid, sales_requests.scope(user))) is not None
    if kind == "inquiry":
        return sc.sees_inquiry(user, db.get(Inquiry, oid))
    if kind == "service":
        return permissions.can(user, "service")
    return True


def make_push(db: Session, acc: LineAccount, message: dict, kind: str, items: int, now: datetime) -> LinePush:
    p = LinePush(user_id=acc.user_id, line_user_id=acc.line_user_id, kind=kind, items=items, payload=message, retry_key=str(uuid.uuid4()),
                 status="pending", attempts=0, next_at=now, error="", created_at=now)
    db.add(p)
    db.flush()
    return p


def _finish(db: Session, p: LinePush, status: str, now: datetime, error: str = "") -> None:
    """送完就清掉內容；待發的那幾件事跟著結案。"""
    p.status, p.error, p.payload = status, error[:300], None
    if status == "sent":
        p.sent_at = now
    db.execute(update(LineNotice).where(LineNotice.push_id == p.id).values(status="sent" if status == "sent" else "skipped", card={}))
    db.commit()


def deliver(db: Session, p: LinePush, now: datetime) -> bool:
    """送出一則。先占用再送，兩個背景工作同時執行也不會重複。"""
    done = db.execute(update(LinePush).where(LinePush.id == p.id, LinePush.status == "pending", LinePush.attempts == p.attempts)
                      .values(attempts=p.attempts + 1, next_at=now + CLAIM))
    db.commit()
    if done.rowcount != 1:
        return False
    db.refresh(p)
    acc = db.scalar(select(LineAccount).where(LineAccount.user_id == p.user_id).options(selectinload(LineAccount.user).selectinload(User.groups)))
    if acc is None or acc.line_user_id != p.line_user_id or not config.usable(acc.user):
        _finish(db, p, "cancelled", now, "已解除綁定或不能使用")
        return False
    if p.attempts > 1 and now - config.utc(p.created_at) > GIVE_UP:
        _finish(db, p, "failed", now, p.error or "超過 23 小時沒有送成功")
        return False
    try:
        api.call("POST", "/v2/bot/message/push", {"to": p.line_user_id, "messages": [p.payload]}, retry_key=p.retry_key)
    except api.LineError as e:
        if e.out_of_quota:
            stored = config.value(db, config.USAGE)
            used = stored.get("limit") or stored.get("used", 0)
            config.put(db, config.USAGE, {**stored, "month": month(now), "at": now.isoformat(), "used": used})
            _finish(db, p, "skipped", now, "本月則數已用完")
        elif e.retry or e.status in (401, 403):  # 金鑰有問題時保留，管理員修正後還送得到
            p.next_at = now + timedelta(minutes=min(60, 2**p.attempts))
            p.error = e.message[:300]
            db.commit()
        else:
            log.warning("LINE 不接受這則訊息：%s %s", e.status, e.message)
            _finish(db, p, "failed", now, f"{e.status} {e.message}")
        return False
    _finish(db, p, "sent", now)
    return True


def bundle(db: Session, now: datetime) -> list[LinePush]:
    """把該送的事情依人合併成一則。"""
    cfg = config.get(db)
    if config.quiet(db, now, cfg):  # 下班時間累積的，明天早上一起看
        db.execute(update(LineNotice).where(LineNotice.status == "pending", LineNotice.push_id.is_(None), LineNotice.ready_at <= now)
                   .values(hold=True))
        db.commit()
        return []
    rows = db.scalars(select(LineNotice).where(LineNotice.status == "pending", LineNotice.push_id.is_(None)).order_by(LineNotice.id)).all()
    if not rows:
        return []
    u = usage(db, now)
    lv = level(u)
    _warn_admins(db, u, lv)
    by: dict[int, list[LineNotice]] = defaultdict(list)
    for n in rows:
        by[n.user_id].append(n)
    accounts = {a.user_id: a for a in db.scalars(select(LineAccount).where(LineAccount.user_id.in_(by)).options(
        selectinload(LineAccount.user).selectinload(User.groups)))}
    out = []
    for uid, mine in by.items():
        acc = accounts.get(uid)
        if acc is None or not config.usable(acc.user):
            skip(mine)
            continue
        no_digest = "digest" in (acc.muted or [])  # 關閉彙整的人，留下來的也用一般通知送
        send = []
        for n in mine:
            if lv == "soft" and not n.urgent and not no_digest:
                n.hold = True
            if not n.hold or no_digest:
                send.append(n)
        if not any(config.utc(n.ready_at) <= now for n in send):
            continue
        good = [(n, c) for n in send if n.kind not in acc.muted and visible(db, acc.user, c := cards.load(n.card))]
        skip([n for n in send if n not in [g for g, _ in good]])
        if lv == "full":
            skip([n for n, _ in good])
        elif good:
            p = make_push(db, acc, cards.notices([c for _, c in good], cfg["show_link"]), "notice", len(good), now)
            take(db, p, [n for n, _ in good])
            out.append(p)
        db.commit()
    return [p for p in out if p.status == "pending"]


def take(db: Session, p: LinePush, rows: list[LineNotice]) -> None:
    """把事情歸到這則訊息；別的背景工作已經拿走時整則作廢。"""
    if not rows:
        return
    ids = [n.id for n in rows]
    got = db.execute(update(LineNotice).where(LineNotice.id.in_(ids), LineNotice.push_id.is_(None), LineNotice.status == "pending")
                     .values(push_id=p.id)).rowcount
    if got != len(ids):
        db.execute(update(LineNotice).where(LineNotice.push_id == p.id).values(push_id=None))
        p.status, p.payload, p.error = "cancelled", None, "重複執行"


def skip(rows: list[LineNotice]) -> None:
    for n in rows:
        n.status, n.card = "skipped", {}


def tick(db: Session, now: datetime | None = None) -> dict:
    """每分鐘：彙整 → 合併 → 送出（含重試）。"""
    from app.services.line import digest

    if not config.on(db):
        return {}
    now = now or utcnow()
    made = digest.run(db, now)
    made += len(bundle(db, now))
    sent = 0
    if not config.quiet(db, now):
        for p in db.scalars(select(LinePush).where(LinePush.status == "pending", LinePush.next_at <= now).order_by(LinePush.id).limit(50)).all():
            sent += deliver(db, p, now)
    return {"made": made, "sent": sent}


def purge(db: Session, now: datetime | None = None) -> None:
    """每日清除舊紀錄；過期的綁定碼一起刪。"""
    now = now or utcnow()
    old = now - timedelta(days=KEEP_DAYS)
    db.execute(delete(LineNotice).where(LineNotice.created_at < old))
    db.execute(delete(LinePush).where(LinePush.created_at < old))
    db.execute(delete(LineEvent).where(LineEvent.at < now - timedelta(days=7)))
    db.execute(delete(LineCode).where(LineCode.expires_at < now))
    db.flush()

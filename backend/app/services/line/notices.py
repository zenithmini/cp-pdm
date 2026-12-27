"""把各模組發生的事記成待發的 LINE 通知（和資料同一個交易；送出由 sender 處理）。

只通知負責業務：需求單的業務、訂單的負責業務、詢價的登記人、客戶機台的負責業務。做這個動作的本人不通知。
urgent：要業務處理，或交期有狀況；當月用量超過八成時仍馬上送。hold：不急，併入早上彙整。
"""

from dataclasses import replace
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Inquiry, LineAccount, LineNotice, Machine, QualityIssue, SalesEvent, SalesOrder, SalesRequest, ServiceOrder, User, utcnow
from app.services import permissions
from app.services.line import config
from app.services.line.cards import Card


def add(db: Session, user: User | None, key: str, card: Card, urgent: bool = False, hold: bool = False, actor: User | None = None,
        now: datetime | None = None) -> LineNotice | None:
    if user is None or (actor is not None and actor.id == user.id) or not config.on(db):
        return None
    acc = db.scalar(select(LineAccount).where(LineAccount.user_id == user.id))
    if acc is None or card.kind in (acc.muted or []) or not config.usable(user):
        return None
    if db.scalar(select(LineNotice.id).where(LineNotice.user_id == user.id, LineNotice.key == key)):
        return None
    now = now or utcnow()
    n = LineNotice(user_id=user.id, key=key, kind=card.kind, card=card.data(), urgent=urgent, hold=hold, status="pending",
                   ready_at=now + timedelta(minutes=config.get(db)["combine_minutes"]), created_at=now)
    db.add(n)
    db.flush()
    return n


# ---------------------------------------------------------------- 需求單與訂單


def _rows(*pairs) -> tuple[tuple[str, str], ...]:
    return tuple((k, str(v)) for k, v in pairs if v)


def request_card(r: SalesRequest, title: str, tone: str = "info", rows=()) -> Card:
    name = r.kind + (f"（訂單 {r.order.number}）" if r.order else "")
    return Card("request", title, r.number, r.customer, name, rows, tone=tone, path=f"/sales-requests?id={r.id}", ref=("request", r.id))


def order_card(o: SalesOrder, title: str, tone: str = "info", rows=(), notes=()) -> Card:
    from app.services.sales_orders import models_text

    return Card("order", title, o.number, o.customer, models_text(o), rows, tuple(notes), tone, f"/orders?id={o.id}", ("order", o.id))


def _request(r: SalesRequest, e: SalesEvent) -> tuple[Card, bool, bool] | None:
    who = r.task.owner.display_name if r.task else ""
    match e.action:
        case "dispatch":
            rows = _rows(("負責組員", who), ("預計完成", r.promised_on), ("希望完成", r.wanted_on))
            return request_card(r, "需求單已派工", rows=rows), False, False
        case "done":
            return replace(request_card(r, "需求單已完成，請你確認", "good", _rows(("負責組員", who))), todo=True), True, False
        case "need_info":
            return replace(request_card(r, "需求單請你補充資料", "warn", _rows(("希望完成", r.wanted_on))), todo=True), True, False
        case "date":
            rows = _rows(("預計完成", e.data.get("after")), ("原預計完成", e.data.get("before")), ("希望完成", r.wanted_on))
            return request_card(r, "需求單的預計完成日有變", "warn", rows), False, False
        case "reopen":
            rows = _rows(("負責組員", who), ("預計完成", r.promised_on))
            return request_card(r, "需求單還在處理，先不用確認", rows=rows), False, False
        case "cancel":
            return request_card(r, "需求單已取消", "warn"), False, False
        case "auto_close":
            return request_card(r, "需求單已自動結案"), False, True
    return None


def _order(o: SalesOrder, e: SalesEvent) -> tuple[Card, bool, bool] | None:
    due = ("交期", o.due_on)
    match e.action:
        case "create":
            return replace(order_card(o, "藍單已登錄，請核對", rows=_rows(due)), todo=True), True, False
        case "revise":
            changes = e.data.get("changes") or []
            names = [c["label"] for c in changes]
            rows = [due, *[("原交期", c["before"]) for c in changes if c["label"] == "交期"]]
            if "預計出貨日" in names and o.expected_on:
                late = (o.expected_on - o.due_on).days
                rows.append(("預計出貨", f"{o.expected_on}（比交期晚 {late} 天）" if late > 0 else o.expected_on))
            others = "、".join(x for x in names if x not in ("交期", "預計出貨日"))
            again = o.check_status == "pending" and e.data.get("was_wrong")
            title = "藍單已更正，請再核對" if again else "訂單有變更"
            return replace(order_card(o, title, "warn", _rows(*rows, ("變更項目", others))), todo=bool(again)), True, False
        case "risk" | "late":
            notes = [x for x in e.text.split("；") if x]
            title = "訂單已逾期" if e.action == "late" else "訂單可能延誤"
            return order_card(o, title, "bad" if e.action == "late" else "warn", _rows(due), notes), True, False
        case "shipped":
            return order_card(o, "訂單已全部出貨", "good", _rows(("出貨日", o.shipped_on), due)), False, False
        case "part_shipped":
            return order_card(o, "訂單部分出貨", rows=_rows(("已出台數", f"{e.data.get('done')}／{e.data.get('total')}"), due)), False, False
        case "stage_done":
            return order_card(o, "訂單階段完成", "good", _rows(("已完成", e.text), due)), False, True
        case "recovered":
            return order_card(o, "訂單已回到正常進度", "good", _rows(due)), False, True
        case "cancel":
            return order_card(o, "訂單已取消", "warn"), False, False
        case "restore":
            return order_card(o, "訂單已恢復", rows=_rows(due)), False, False
    return None


def on_sales_event(db: Session, target: SalesRequest | SalesOrder, e: SalesEvent) -> None:
    """sales_common.event 呼叫。"""
    if isinstance(target, SalesRequest):
        made, user = _request(target, e), target.requester
    else:
        made, user = _order(target, e), target.sales
    if made:
        card, urgent, hold = made
        add(db, user, f"sales:{e.id}", card, urgent, hold, e.user)


# ---------------------------------------------------------------- 詢價、客訴與維修


def on_inquiry_reply(db: Session, q: Inquiry, actor: User) -> None:
    from app.services.inquiries import VERDICT

    verdict = VERDICT.get((q.evaluation or {}).get("verdict"), "")
    card = Card("inquiry", "詢價已有評估結果", q.number, q.customer, q.title, _rows(("結論", verdict)), tone="good", path=f"/inquiries/{q.id}",
                ref=("inquiry", q.id))
    add(db, q.created_by, f"inquiry:{q.id}:{len(q.history or [])}", card, False, False, actor)


def machine_owner(db: Session, m: Machine | None) -> User | None:
    """客戶機台由哪位業務負責：先看訂單，沒有就看客戶負責業務。"""
    from app.services import sales_common as sc

    if m is None:
        return None
    if m.order and m.order.sales and m.order.sales.is_active:
        return m.order.sales
    return sc.owner_of(db, m.customer)


def machine_name(m: Machine) -> str:
    return f"{m.serial}　{m.model_document.title}" if m.model_document else m.serial


def on_service(db: Session, o: ServiceOrder, action: str, actor: User) -> None:
    from app.services.service import TYPES

    done = action == "done"
    rows = _rows(("類型", TYPES.get(o.type, "")), ("完成日", _local_day(o.completed_at)) if done else ("預定日", o.scheduled_on))
    card = Card("service", "服務工單已完成" if done else "客戶機台開立服務工單", o.number, o.machine.customer, machine_name(o.machine), rows,
                tone="good" if done else "warn", path=f"/service/{o.id}", ref=("service", o.id))
    # 完成後可能重開再完成，所以用完成時間當識別
    add(db, machine_owner(db, o.machine), f"service:{o.id}:{action}{int(o.completed_at.timestamp()) if done else ''}", card, False, False, actor)


def on_quality(db: Session, x: QualityIssue, actor: User) -> None:
    """已出貨機台的品質異常就是客訴；廠內的不通知業務。"""
    from app.services.quality import CATEGORIES

    m = db.get(Machine, x.machine_id) if x.machine_id else None
    user = machine_owner(db, m) if m and m.status == "shipped" else None
    if user is None:
        return
    # 業務的職務通常看不到品質管理，連結改開機台頁
    path = f"/quality/{x.id}" if permissions.can(user, "quality") else f"/machines/{m.id}" if permissions.can(user, "production") else ""
    card = Card("service", "客戶機台有品質異常", x.number, m.customer, machine_name(m),
                _rows(("類別", CATEGORIES.get(x.category, "")), ("處理期限", x.due_on)), tone="warn", path=path, ref=("quality", x.id))
    add(db, user, f"quality:{x.id}", card, True, False, actor)


def _local_day(at: datetime | None) -> str:
    from app.services import reports

    return str(reports.local(at).date()) if at else ""

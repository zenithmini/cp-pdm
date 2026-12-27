"""每天早上一則彙整：要你處理的、有狀況的訂單、快到期的，以及昨晚到今早的變動。只在工作日、有內容時送。"""

import logging
from dataclasses import replace
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import Inquiry, LineAccount, LineNotice, Machine, ServiceOrder, SpareQuote, User
from app.services import permissions, reports
from app.services.line import cards, config
from app.services.line.cards import Item, Section

log = logging.getLogger("pdm.line")
TOP = 5  # 每一段最多列幾件
SOON = 7
WARRANTY_AT = (30, 7)  # 保固剩幾天時提醒


def section(title: str, items: list[Item], tone: str = "info", total: int | None = None) -> Section | None:
    n = len(items) if total is None else total
    return Section(f"{title}（{n}）", items[:TOP], max(0, n - TOP), tone) if n else None


def day(d: date | None) -> str:
    return f"{d.month}/{d.day}" if d else ""


def order_item(d: dict) -> Item:
    """d 是 sales_orders.out 的結果。"""
    from app.services.line import chat

    left = d["days_left"]
    when = f"交期 {day(d['due_on'])}"
    if left is not None:
        when += f"（已超過 {-left} 天）" if left < 0 else f"（剩 {left} 天）"
    state = d["stage_label"] or d["status_label"]
    count = d["shipped_count"]
    if count and 0 < count["done"] < count["total"]:
        state += f"，已出 {count['done']}／{count['total']} 台"
    tone = {"late": "bad", "risk": "warn"}.get(d["risk"], "info") if d["status"] == "open" else "good"
    return Item(f"{d['number']}　{d['customer']}", f"{state}　{when}" if d["status"] == "open" else f"{state}　{day(d['shipped_on'])}", tone,
                cards.postback(d["number"], f"{chat.ORDER}#{d['id']}", f"訂單 {d['number']}"))


def check_item(d: dict) -> Item:
    """核對用：看機型、數量與交期。"""
    return replace(order_item(d), sub=f"{cards.clip(d['models'], 50)}　交期 {day(d['due_on'])}", tone="info")


def request_item(d: dict) -> Item:
    from app.services.line import chat

    due = d["promised_on"] or d["wanted_on"]
    who = f"　{d['assignee']['display_name']}" if d["assignee"] else ""
    when = f"　{'預計' if d['promised_on'] else '希望'} {day(due)}" if d["status"] in ("waiting", "need_info", "doing") else ""
    return Item(f"{d['number']}　{d['customer']}　{d['kind']}".strip("　"), f"{d['status_label']}{who}{when}",
                "bad" if d["overdue"] else "warn" if d["status"] in ("confirming", "need_info") else "info",
                cards.postback(d["number"], f"{chat.REQUEST}#{d['id']}", f"需求單 {d['number']}"))


# ---------------------------------------------------------------- 各段內容


def sales_sections(db: Session, user: User, muted: list[str]) -> list[Section | None]:
    """需求單與訂單中要處理與有狀況的；「待處理」查詢也用這段。"""
    from app.services import sales_common as sc
    from app.services import sales_orders, sales_requests

    out: list[Section | None] = []
    if "request" not in muted:
        todo = [sales_requests.out(r, user) for r in sales_requests.search(db, user, "todo")]
        out.append(section("需求單等你處理", [request_item(d) for d in todo], "warn"))
    if "order" not in muted:
        everyone = permissions.can(user, "sales", "manage") or sc.is_lead(user)
        rows = [d for d in sales_orders.search(db, user, "open") if everyone or (d["sales"] and d["sales"]["id"] == user.id)]
        rows = [d for d in rows if d["status"] == "open"]
        mine = [d for d in rows if d["sales"] and d["sales"]["id"] == user.id]
        out.append(section("藍單等你核對", [check_item(d) for d in mine if d["check_status"] == "pending"], "warn"))
        bad = [d for d in rows if d["risk"] != "ok"]
        out.append(section("交期有狀況", [order_item(d) for d in bad], "bad"))
        soon = [d for d in rows if d["risk"] == "ok" and d["days_left"] <= SOON]
        out.append(section(f"{SOON} 天內到交期", [order_item(d) for d in soon]))
    return out


def _inquiries(db: Session, user: User, now: date) -> list[Section | None]:
    rows = db.scalars(select(Inquiry).where(Inquiry.created_by_id == user.id, Inquiry.status == "evaluating", Inquiry.reply_due < now)
                      .order_by(Inquiry.reply_due)).all() if permissions.can(user, "inquiry") else []
    late = [Item(f"{q.number}　{q.customer}", f"{cards.clip(q.title, 40)}　回覆期限 {day(q.reply_due)}", "warn") for q in rows]
    quotes: list[Item] = []
    if permissions.can(user, "service"):
        from app.services import sales_common as sc

        for q in db.scalars(select(SpareQuote).where(SpareQuote.status == "sent", SpareQuote.valid_until >= now,
                                                     SpareQuote.valid_until <= now + timedelta(days=SOON)).order_by(SpareQuote.valid_until)):
            owner = sc.owner_of(db, q.customer)
            if (owner.id if owner else q.created_by_id) == user.id:
                quotes.append(Item(f"{q.number}　{q.customer}", f"備品報價有效到 {day(q.valid_until)}", "warn"))
    return [section("詢價還沒回覆", late, "warn"), section("備品報價快到期", quotes)]


def _service(db: Session, user: User, now: date, last: date | None) -> list[Section | None]:
    """自己客戶的機台：逾期工單，以及這次剛好剩 30 天或 7 天的保固。"""
    from app.services import service
    from app.services.line.notices import machine_name, machine_owner

    owners: dict[tuple, int | None] = {}

    def mine(m: Machine) -> bool:
        key = (m.order_id, (m.customer or "").lower())
        if key not in owners:
            u = machine_owner(db, m)
            owners[key] = u.id if u else None
        return owners[key] == user.id

    late = []
    if permissions.can(user, "service"):
        for o in db.scalars(select(ServiceOrder).where(ServiceOrder.status.in_(service.OPEN), ServiceOrder.scheduled_on < now)
                            .options(selectinload(ServiceOrder.machine).selectinload(Machine.model_document)).order_by(ServiceOrder.scheduled_on)):
            if mine(o.machine):
                what = f"{service.TYPES.get(o.type, '')}　{machine_name(o.machine)}　預定 {day(o.scheduled_on)}"
                late.append(Item(f"{o.number}　{o.machine.customer}", what, "bad"))
    since, ending = last or now - timedelta(days=1), []
    cfg = service.get_config(db)
    ms = db.scalars(select(Machine).where(Machine.status == "shipped").options(selectinload(Machine.model_document))).all()
    policies = service.policies(db, {m.model_document_id for m in ms}) if ms else {}
    for m in ms:
        w = service.warranty(m, cfg, policies.get(m.model_document_id), now)
        end = date.fromisoformat(w["end"]) if w["end"] else None
        if end and end >= now and any(since < end - timedelta(days=n) <= now for n in WARRANTY_AT) and mine(m):
            ending.append((end, Item(f"{m.customer}　{m.serial}", f"保固到 {day(end)}，剩 {(end - now).days} 天", "warn")))
    return [section("服務工單逾期", late, "bad"), section("保固快到期", [i for _, i in sorted(ending, key=lambda x: x[0])])]


def _short(v: str) -> str:
    try:
        return day(date.fromisoformat(v))
    except ValueError:
        return v


def _held(db: Session, user: User, rows: list[LineNotice], muted: list[str]) -> tuple[Section | None, list[LineNotice]]:
    """昨晚到現在的變動。等本人處理的已經列在上面，不重複；看不到的也不列。"""
    from app.services.line.sender import skip, visible

    items, used, rest = [], [], []
    for n in rows:
        c = cards.load(n.card)
        if c.todo or n.kind in muted or not visible(db, user, c):
            rest.append(n)
            continue
        detail = "，".join(f"{k} {_short(v)}" for k, v in c.rows[:2])
        items.append(Item(c.title, "　".join(x for x in (c.number, c.customer, detail) if x), c.tone))
        used.append(n)
    skip(rest)
    return section("上次彙整之後的變動", items), used


def build(db: Session, acc: LineAccount, now: datetime) -> tuple[dict | None, list[LineNotice], int]:
    """某個人的彙整：（訊息, 併入的變動, 件數）。沒有事情時訊息是 None。"""
    user, muted, on = acc.user, acc.muted or [], reports.local(now).date()
    waiting = select(LineNotice).where(LineNotice.user_id == user.id, LineNotice.status == "pending", LineNotice.push_id.is_(None),
                                       LineNotice.hold.is_(True)).order_by(LineNotice.id)
    parts = sales_sections(db, user, muted)
    held, used = _held(db, user, db.scalars(waiting).all(), muted)
    parts.append(held)
    if "inquiry" not in muted:
        parts += _inquiries(db, user, on)
    if "service" not in muted:
        parts += _service(db, user, on, acc.digest_on)
    found = [p for p in parts if p]
    if not found:
        return None, [], 0
    title = f"{on.month}/{on.day} 早上彙整"
    summary = "、".join(p.title for p in found[:4])
    link = cards.link_action("/home") if config.get(db)["show_link"] else None
    return cards.listing(title, "info", found, [link], alt_text=f"{title}：{summary}"), used, sum(len(p.items) + p.more for p in found)


def run(db: Session, now: datetime) -> int:
    """到了時間就替每個人整理一則；已經送過的不重複。回傳產生的則數。"""
    from app.services.line import sender

    on = config.digest_day(db, now)
    if on is None:
        return 0
    accounts = db.scalars(select(LineAccount).where((LineAccount.digest_on.is_(None)) | (LineAccount.digest_on < on))
                          .options(selectinload(LineAccount.user).selectinload(User.groups))).all()
    if not accounts:
        return 0
    full = sender.level(sender.usage(db, now)) == "full"
    if full:  # PDM 內已經通知過；不留到下個月才一次跳出來
        held = select(LineNotice).where(LineNotice.status == "pending", LineNotice.push_id.is_(None), LineNotice.hold.is_(True))
        sender.skip(db.scalars(held).all())
    made = 0
    for acc in accounts:
        message, used, n = None, [], 0
        if not full and "digest" not in (acc.muted or []) and config.usable(acc.user):
            try:
                message, used, n = build(db, acc, now)
            except Exception:  # noqa: BLE001  一個人的資料有問題，不影響其他人
                log.exception("整理 LINE 彙整失敗：user %s", acc.user_id)
                db.rollback()
        acc.digest_on = on
        if message:
            sender.take(db, sender.make_push(db, acc, message, "digest", n, now), used)
            made += 1
        db.commit()
    return made


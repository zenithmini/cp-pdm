"""處理 LINE 送來的訊息：查詢、綁定與解除綁定。回覆不計入每月則數。

查詢結果和本人在 PDM 看得到的範圍相同：每次都重新讀取帳號、職務與資料，停用或改職務後立即生效。
只處理一對一聊天；群組裡的訊息一律不理會。
"""

import base64
import hashlib
import hmac
import json
import logging
import re
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.models import LineAccount, LineEvent, User, utcnow
from app.services import permissions
from app.services import sales_common as sc
from app.services.line import api, cards, config, digest, link
from app.services.line.cards import Item, Section, message_action, postback, say
from app.services.notify import notify
from app.services.work_error import TaskError

log = logging.getLogger("pdm.line")
TODO, ORDER, REQUEST, DUE, REPAIR, HELP, BIND, UNBIND, SURE = "待處理", "訂單", "需求單", "交期", "維修", "說明", "綁定", "解除綁定", "確定解除綁定"
WORDS = {"待辦": TODO, "藍單": ORDER, "工單": REPAIR, "客訴": REPAIR, "指令": HELP, "選單": HELP, "help": HELP, "?": HELP, "取消綁定": UNBIND}
PAGE = 5
DUE_DAYS = 14
STALE = timedelta(minutes=5)  # 斷線期間累積的舊查詢不再回答
UID = re.compile(r"^U[0-9a-f]{32}$")


def verify(raw: bytes, signature: str | None) -> bool:
    """LINE 用 Channel secret 對原始內容簽章；中繼檢查過一次，PDM 再檢查一次。"""
    secret = get_settings().line_channel_secret
    want = base64.b64encode(hmac.new(secret.encode(), raw, hashlib.sha256).digest()).decode()
    return bool(secret) and hmac.compare_digest(want, signature or "")


def receive(factory, raw: bytes, signature: str | None, now: datetime | None = None) -> int:
    """處理一次 webhook；簽章不對就丟棄。回傳處理的事件數。"""
    if not verify(raw, signature):
        log.warning("LINE 訊息簽章不正確，已丟棄")
        return 0
    try:
        events = json.loads(raw).get("events") or []
    except (ValueError, AttributeError):
        return 0
    n = 0
    for e in events:
        try:
            with factory() as db:
                n += handle(db, e, now or utcnow())
        except Exception:  # noqa: BLE001  一個事件有問題，不影響其他事件
            log.exception("處理 LINE 事件失敗")
    return n


def handle(db: Session, e: dict, now: datetime) -> int:
    src = e.get("source") or {}
    uid = src.get("userId") or ""
    if src.get("type") != "user" or not UID.match(uid) or e.get("mode") == "standby":
        return 0
    if not _first_time(db, e, uid, now):
        return 0
    kind, token = e.get("type"), e.get("replyToken") or ""
    acc = db.scalar(select(LineAccount).where(LineAccount.line_user_id == uid).options(selectinload(LineAccount.user).selectinload(User.groups)))
    if kind == "unfollow":  # 封鎖官方帳號：停止發送
        if acc:
            user = acc.user
            link.unbind(db, acc, None, "unfollow")
            notify(db, [user], "LINE 通知已停止", "你封鎖了官方帳號，綁定已解除。要繼續收通知請解除封鎖後重新綁定。", "/account")
            db.commit()
        return 1
    if kind == "follow":
        words = ""
    elif kind == "message" and (e.get("message") or {}).get("type") == "text":
        words = e["message"].get("text") or ""
    elif kind == "postback":
        words = (e.get("postback") or {}).get("data") or ""
    else:
        return 0
    at = datetime.fromtimestamp((e.get("timestamp") or 0) / 1000, timezone.utc)
    if now - at > STALE and not words.strip().startswith(BIND):
        return 0
    messages = answer(db, acc, uid, words, now, event_id=e.get("webhookEventId") or "")
    if acc is not None and db.is_active and acc in db:
        acc.seen_at = now
    db.commit()
    if token and messages:
        api.reply(token, messages)
    return 1


def _first_time(db: Session, e: dict, uid: str, now: datetime) -> bool:
    """LINE 可能重送同一個事件，用事件編號判斷。"""
    db.add(LineEvent(id=(e.get("webhookEventId") or uuid.uuid4().hex)[:64], line_user_id=uid, at=now))
    try:
        db.commit()
        return True
    except IntegrityError:
        db.rollback()
        return False


# ---------------------------------------------------------------- 指令


def parse(text: str) -> tuple[str, str, int]:
    """拆成（指令, 關鍵字, 頁碼）。全形、大小寫與多餘空白都可以。頁碼由「下一頁」帶在最後：訂單 大同|2"""
    s = " ".join(unicodedata.normalize("NFKC", text or "").split())
    s, _, page = s.partition("|")
    n = int(page) if page.isdigit() and len(page) < 4 else 1
    if "#" in s:  # 清單點選：訂單#12
        name, _, oid = s.partition("#")
        if name in (ORDER, REQUEST) and oid.isdigit() and len(oid) < 10:
            return name + "#", oid, 1
    for word in sorted([TODO, ORDER, REQUEST, DUE, REPAIR, HELP, BIND, UNBIND, SURE, *WORDS], key=len, reverse=True):
        if s.lower().startswith(word):
            return WORDS.get(word, word), s[len(word):].strip(), max(1, n)
    return "", s, 1


def answer(db: Session, acc: LineAccount | None, uid: str, text: str, now: datetime, event_id: str = "") -> list[dict]:
    cmd, q, page = parse(text)
    if not config.on(db):
        return [say("LINE 通知目前停用", ["請到 PDM 查看，或聯絡管理員。"])]
    if cmd == BIND and q:
        made, why = link.bind(db, uid, q, now)
        if made:
            return [welcome(made.user)]
        ev = db.get(LineEvent, event_id[:64])
        if ev:
            ev.bad = True
        return [say("沒有綁定成功", [why], tone="warn")]
    if acc is None:
        return [how_to_bind()]
    if not config.usable(acc.user):
        return [say("目前不能查詢", ["你的 PDM 帳號已停用，或職務沒有「需求單與訂單」的權限，請聯絡管理員。"], tone="warn")]
    user = acc.user
    db.info["pdm_user"] = user  # 跨模組查詢依這個人的職務過濾
    if cmd == SURE:
        link.unbind(db, acc, user, "line")
        return [say("已解除綁定", ["不會再收到 PDM 的通知。要重新綁定請到 PDM「我的帳號」。"])]
    if cmd == UNBIND:
        quick = [message_action("解除綁定", SURE), message_action("先不要", HELP)]
        return [say("要解除綁定嗎？", ["解除後不會再收到 LINE 通知，PDM 內的通知照常。"], quick=quick)]
    if cmd == BIND:
        return [say("已經綁定", [f"目前綁定的帳號是 {user.display_name}。"], quick=cards.MENU)]
    if cmd in (ORDER + "#", REQUEST + "#"):
        return [detail(db, user, cmd[:-1], int(q))]
    if cmd == TODO:
        return [todo(db, user)]
    if cmd == ORDER:
        return [orders(db, user, q, page)]
    if cmd == REQUEST:
        return [requests(db, user, q, page)]
    if cmd == DUE:
        return [due(db, user, page)]
    if cmd == REPAIR:
        return [repairs(db, user, q, page)]
    if not cmd and q and len(q) <= 64:  # 直接輸入藍單號或需求單號
        found = _by_number(db, user, q)
        if found:
            return [found]
    return [usage()]


# ---------------------------------------------------------------- 說明


def welcome(user: User) -> dict:
    return say("綁定完成", [f"{user.display_name}，之後需求單、訂單、詢價與客戶機台有變動時會在這裡通知你。",
                        "想知道進度時，直接按下面的按鈕或輸入藍單號。"], quick=cards.MENU, tone="good")


def how_to_bind() -> dict:
    return say("請先綁定 PDM 帳號", ["1. 用電腦登入 PDM，按右上角自己的名字，選「我的帳號」", "2. 按「綁定 LINE」",
                               "3. 用手機掃描 QR 碼，把帶出來的文字直接送出"])


def usage() -> dict:
    rows = [("待處理", "等你處理與有狀況的"), ("訂單 大同", "依客戶、機型或藍單號查進度"), ("需求單", "設計部處理到哪裡"),
            ("交期", f"{DUE_DAYS} 天內要出貨的"), ("維修 大同", "依客戶或機台序號查工單"), ("解除綁定", "停止接收通知")]
    body = [cards.text("可以這樣問", "lg", weight="bold"), *[cards.row(k, v) for k, v in rows],
            cards.text("直接輸入藍單號也可以。通知種類在 PDM「我的帳號」調整。", "xs", cards.GREY)]
    quick = [message_action(x, x) for x in (TODO, ORDER, REQUEST, DUE, REPAIR)]
    return cards.flex("PDM 查詢說明", cards.bubble("PDM", "info", body), quick)


# ---------------------------------------------------------------- 查詢


def paged(title: str, items: list[Item], page: int, cmd: str, q: str = "", empty: str = "", total: int | None = None) -> dict:
    n = len(items) if total is None else total
    if not n:
        return say(title, [empty or "目前沒有資料"], quick=cards.MENU)
    pages = (n + PAGE - 1) // PAGE
    page = min(page, pages)
    part = items[(page - 1) * PAGE: page * PAGE]
    ask = f"{cmd} {q}".strip()
    quick = [postback("下一頁", f"{ask}|{page + 1}", "下一頁")] if page < pages else []
    head = f"共 {n} 筆" + (f"，第 {page}／{pages} 頁" if pages > 1 else "")
    return cards.listing(title, "info", [Section(head, part)], quick=[*quick, *cards.MENU], alt_text=f"{title}：{head}")


def todo(db: Session, user: User) -> dict:
    found = [s for s in digest.sales_sections(db, user, []) if s]
    if not found:
        return say("目前沒有要處理的", ["需求單與訂單都正常。"], quick=cards.MENU, tone="good")
    return cards.listing("待處理", "info", found, alt_text="待處理：" + "、".join(s.title for s in found))


def orders(db: Session, user: User, q: str, page: int) -> dict:
    from app.services import sales_orders

    rows = sales_orders.search(db, user, "all" if q else "open", q)
    rows = [d for d in rows if d["status"] == "open"] + ([d for d in rows if d["status"] == "shipped"] if q else [])
    if q and len(rows) == 1:
        return detail(db, user, ORDER, rows[0]["id"])
    return paged(f"訂單「{cards.clip(q, 20)}」" if q else "進行中的訂單", [digest.order_item(d) for d in rows], page, ORDER, q,
                 "找不到符合的訂單" if q else "目前沒有進行中的訂單")


def requests(db: Session, user: User, q: str, page: int) -> dict:
    from app.services import sales_requests

    rows = [sales_requests.out(r, user) for r in sales_requests.search(db, user, "all" if q else "open", q)]
    if q and len(rows) == 1:
        return detail(db, user, REQUEST, rows[0]["id"])
    return paged(f"需求單「{cards.clip(q, 20)}」" if q else "進行中的需求單", [digest.request_item(d) for d in rows], page, REQUEST, q,
                 "找不到符合的需求單" if q else "目前沒有進行中的需求單")


def due(db: Session, user: User, page: int) -> dict:
    from app.services import sales_orders

    rows = [d for d in sales_orders.search(db, user, "open") if d["status"] == "open" and d["days_left"] <= DUE_DAYS]
    rows.sort(key=lambda d: (d["due_on"], d["id"]))
    return paged(f"{DUE_DAYS} 天內到交期", [digest.order_item(d) for d in rows], page, DUE, "", f"{DUE_DAYS} 天內沒有要出貨的訂單")


def repairs(db: Session, user: User, q: str, page: int) -> dict:
    """服務工單。沒有關鍵字時只列未完成的；不顯示問題與處理內容。"""
    from app.services import service

    if not permissions.can(user, "service"):
        return say("不能查詢維修", ["你的職務沒有「售後服務」的權限。"], quick=cards.MENU, tone="warn")
    rows = [o for o in service.search(db, None if q else "open", q=q) if o["status"] != "cancelled"
            # 工單的問題描述也會被搜尋到，這裡只認編號、序號與客戶
            and (not q or any(q.lower() in (x or "").lower() for x in (o["number"], o["machine"]["serial"], o["machine"]["customer"])))]
    items = []
    for o in rows:
        m = o["machine"]
        planned = o["scheduled_on"] if o["status"] in service.OPEN else None
        when = f"預定 {planned}" if planned else f"報修 {o['reported_on']}" if o["reported_on"] else ""
        items.append(Item(f"{m['customer']}　{m['serial']}", f"{o['number']}　{o['type_label']}　{o['status_label']}　{when}",
                          "bad" if o["overdue"] else "good" if o["status"] == "done" else "warn"))
    empty = "找不到符合的工單" if q else "目前沒有未完成的服務工單"
    return paged(f"維修「{cards.clip(q, 20)}」" if q else "未完成的服務工單", items, page, REPAIR, q, empty)


MARK = {"done": ("●", "good"), "in_progress": ("◐", "warn"), "not_started": ("○", "info"), "skip": ("－", "info")}


def detail(db: Session, user: User, kind: str, oid: int) -> dict:
    try:
        return _order_detail(db, user, oid) if kind == ORDER else _request_detail(db, user, oid)
    except TaskError:
        return say("找不到這筆資料", ["可能已刪除，或改由其他人負責。"], quick=cards.MENU, tone="warn")


def _order_detail(db: Session, user: User, oid: int) -> dict:
    from app.services import sales_orders

    o = sales_orders.get(db, user, oid)
    d = sales_orders.out(o, user, ctx := sales_orders.Context(db, [o]))
    body = [cards.text(f"{o.number}　{cards.clip(o.customer)}", "lg", weight="bold"), cards.text(cards.clip(d["models"], 80), "sm", cards.GREY),
            cards.row("交期", str(o.due_on))]
    if o.expected_on and o.status == "open":
        body.append(cards.row("預計出貨", str(o.expected_on)))
    if d["shipped_on"]:
        body.append(cards.row("出貨日", str(d["shipped_on"])))
    elif d["shipped_count"] and d["shipped_count"]["done"]:
        body.append(cards.row("已出台數", f"{d['shipped_count']['done']}／{d['shipped_count']['total']}"))
    if sc.sees_all(user) and o.sales:
        body.append(cards.row("負責業務", o.sales.display_name))
    body.append({"type": "separator", "color": cards.LINE, "margin": "md"})
    if o.status != "cancelled":
        for s in sales_orders.stages_of(o, ctx):
            mark, tone = MARK[s["status"]]
            late = f"，超過 {s['late_days']} 天" if s["late_days"] else ""
            when = f"{s['done_on']}" if s["done_on"] else f"預定 {s['planned_on']}{late}" if s["planned_on"] and s["status"] != "done" else ""
            state = sales_orders.STATE[s["status"]]
            body.append(cards.text(f"{mark} {s['label']}　{state}　{when}".rstrip(), "sm", cards.TONE["bad" if late else tone]))
    body += [cards.text(f"・{x}", "sm", cards.TONE["bad"]) for x in d["reasons"][:4]]
    tone = {"late": "bad", "risk": "warn"}.get(d["risk"], "info") if d["status"] == "open" else "good" if d["status"] == "shipped" else "info"
    state = d["status_label"] if d["status"] != "open" else d["risk_label"]
    show = config.get(db)["show_link"]
    return cards.flex(f"{o.number} {o.customer}：{state}", cards.bubble(f"訂單　{state}", tone, body,
                      [cards.link_action(f"/orders?id={o.id}") if show else None]), cards.MENU)


def _request_detail(db: Session, user: User, rid: int) -> dict:
    from app.services import sales_requests

    r = sales_requests.get(db, user, rid)
    d = sales_requests.out(r, user)
    whose = "　".join(x for x in (r.customer, f"訂單 {r.order.number}" if r.order else "") if x)
    body = [cards.text(f"{r.number}　{cards.clip(r.kind)}", "lg", weight="bold"), cards.text(cards.clip(whose) or "沒有指定客戶", "sm", cards.GREY),
            cards.row("狀態", d["status_label"])]
    if d["assignee"]:
        body.append(cards.row("負責組員", d["assignee"]["display_name"]))
    body.append(cards.row("希望完成", str(r.wanted_on)))
    if r.promised_on:
        body.append(cards.row("預計完成", str(r.promised_on)))
    note = {"confirming": "請到 PDM 看成果，按「符合，結案」或「不符合，退回」。", "need_info": "設計部需要你補充資料，請到 PDM 查看。"}.get(r.status)
    if note and r.requester_id == user.id:
        body.append(cards.text(note, "sm", cards.ACCENT))
    show = config.get(db)["show_link"]
    return cards.flex(f"{r.number}：{d['status_label']}", cards.bubble(f"需求單　{d['status_label']}", "bad" if d["overdue"] else "info", body,
                      [cards.link_action(f"/sales-requests?id={r.id}") if show else None]), cards.MENU)


def _by_number(db: Session, user: User, q: str) -> dict | None:
    from app.services import sales_orders, sales_requests

    for kind, rows in ((ORDER, [(o["id"], o["number"]) for o in sales_orders.search(db, user, "all", q)]),
                       (REQUEST, [(r.id, r.number) for r in sales_requests.search(db, user, "all", q)])):
        exact = [i for i, n in rows if n.lower() == q.lower()]
        if exact or len(rows) == 1:
            return detail(db, user, kind, exact[0] if exact else rows[0][0])
        if rows and kind == ORDER:
            return orders(db, user, q, 1)
    return None

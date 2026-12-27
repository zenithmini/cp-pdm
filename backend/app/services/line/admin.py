"""管理員的「LINE 通知」頁：連線檢查、用量、已綁定人員、測試發送。金鑰只顯示有沒有設定。"""

from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.models import LineAccount, LineNotice, LinePush, User, utcnow
from app.services import audit, permissions, reports
from app.services.line import api, cards, config, link, sender
from app.services.work_error import TaskError

PUSH_STATUS = {"pending": "等待送出", "sent": "已送出", "failed": "沒有送成功", "skipped": "額度用完", "cancelled": "已取消"}
PUSH_KIND = {"notice": "通知", "digest": "早上彙整", "test": "測試"}
RELAY_FRESH = timedelta(seconds=180)


def webhook_url() -> str:
    base = get_settings().line_relay_url.strip().rstrip("/")
    return f"{base}/webhook" if base else ""


def _insecure(url: str) -> bool:
    """正式環境一定要 https；開發時可以用本機的 http 中繼。"""
    return not url.startswith("https://") and get_settings().env.lower() == "production"


def relay_state(db: Session, now: datetime | None = None) -> dict:
    """line 容器每分鐘回報一次；太久沒回報就當成沒有執行。"""
    now = now or utcnow()
    v = config.value(db, config.RELAY)
    at = datetime.fromisoformat(v["at"]) if v.get("at") else None
    alive = at is not None and now - at < RELAY_FRESH
    error = v.get("error", "") if alive else "" if at is None else "連線程式沒有回報，請確認 line 容器有在執行"
    return {"running": alive, "connected": alive and bool(v.get("connected")), "at": at, "since": v.get("since"),
            "last_event_at": v.get("last_event_at"), "error": error}


def missing() -> list[str]:
    s = get_settings()
    need = {"PDM_LINE_CHANNEL_SECRET": s.line_channel_secret, "PDM_LINE_ACCESS_TOKEN": s.line_access_token,
            "PDM_LINE_RELAY_URL": s.line_relay_url, "PDM_LINE_RELAY_TOKEN": s.line_relay_token}
    out = [k for k, v in need.items() if not v]
    if s.line_relay_token and len(s.line_relay_token) < 32:
        out.append("PDM_LINE_RELAY_TOKEN（至少 32 字元）")
    if s.line_relay_url and _insecure(s.line_relay_url):
        out.append("PDM_LINE_RELAY_URL（要用 https://）")
    return out


def _person(a: LineAccount) -> dict:
    return {"id": a.id, "user": {"id": a.user.id, "display_name": a.user.display_name, "username": a.user.username}, "usable": config.usable(a.user),
            "jobs": [g.name for g in a.user.groups if g.permissions], "muted": [config.KINDS[k] for k in a.muted or [] if k in config.KINDS],
            "bound_at": a.created_at, "seen_at": a.seen_at}


def overview(db: Session) -> dict:
    now, cfg = utcnow(), config.get(db)
    accounts = db.scalars(select(LineAccount).options(selectinload(LineAccount.user).selectinload(User.groups)).order_by(LineAccount.id)).all()
    pushes = db.scalars(select(LinePush).options(selectinload(LinePush.user)).order_by(LinePush.id.desc()).limit(50)).all()
    start = reports.local(now).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    sent = db.scalar(select(func.count()).select_from(LinePush).where(LinePush.status == "sent", LinePush.sent_at >= start)) or 0
    current = sender.known(db, now) or {}
    bound = {a.user_id for a in accounts}
    others = [u for u in db.scalars(select(User).where(User.is_active.is_(True)).options(selectinload(User.groups)).order_by(User.display_name))
              if u.id not in bound and config.usable(u) and not permissions.can(u, "projects", "edit")]
    return {
        "settings": {k: cfg[k] for k in config.EDITABLE}, "missing": missing(), "bot": {"id": cfg["basic_id"], "name": cfg["bot_name"]},
        "webhook_url": webhook_url(), "relay": relay_state(db, now), "menu": bool(cfg["menu_id"]),
        "usage": {"limit": current.get("limit"), "used": current.get("used"), "at": current.get("at"), "error": current.get("error", ""),
                  "sent": sent, "level": sender.level(current) if current else "ok"},
        "waiting": db.scalar(select(func.count()).select_from(LineNotice).where(LineNotice.status == "pending", LineNotice.push_id.is_(None))) or 0,
        "accounts": [_person(a) for a in accounts], "unbound": [{"id": u.id, "display_name": u.display_name} for u in others],
        "pushes": [{"id": p.id, "user": p.user.display_name, "kind": PUSH_KIND.get(p.kind, p.kind), "items": p.items, "status": p.status,
                    "status_label": PUSH_STATUS[p.status], "attempts": p.attempts, "error": p.error, "created_at": p.created_at, "sent_at": p.sent_at}
                   for p in pushes],
    }


def check(db: Session, user: User) -> list[dict]:
    """逐項檢查，回傳每一項的結果與該怎麼處理。"""
    out: list[dict] = []

    def add(name: str, ok: bool, text: str, fix: str = "") -> bool:
        out.append({"name": name, "ok": ok, "text": text, "fix": "" if ok else fix})
        return ok

    lack = missing()
    add("金鑰", not lack, "四項都已設定" if not lack else f"還沒設定：{'、'.join(lack)}", "依安裝步驟說明書填入 .env 後重新啟動")
    if not config.has_token():
        return out
    try:
        bot = api.call("GET", "/v2/bot/info")
    except api.LineError as e:
        bad_key = e.status in (401, 403)
        add("官方帳號", False, e.message, "確認 Channel access token 是否正確、有沒有被重新發行" if bad_key else "確認主機可以連到 api.line.me")
        return out
    cfg = {**config.get(db), "basic_id": bot.get("premiumId") or bot.get("basicId") or "", "bot_name": bot.get("displayName") or ""}
    config.put(db, config.KEY, cfg)
    add("官方帳號", True, f"{cfg['bot_name']}（{cfg['basic_id']}）")
    if bot.get("chatMode") == "chat":
        add("回應模式", False, "聊天功能開著，官方帳號可能要人工回覆", "到 LINE 官方帳號管理後台的「回應設定」關閉聊天、開啟 Webhook")
    _check_webhook(add)
    r = relay_state(db)
    add("中繼連線", r["connected"], "已連線" if r["connected"] else r["error"] or "尚未連線",
        "確認 line 容器有在執行，以及中繼的網址與金鑰和 .env 相同")
    u = sender.usage(db, utcnow(), refresh=True)
    limit = f"／{u['limit']} 則" if u.get("limit") else " 則（沒有上限）"
    add("本月用量", not u["error"] and sender.level(u) != "full", u["error"] or f"{u['used']}{limit}", "額度用完時請到 LINE 官方帳號管理後台調整方案")
    add("聊天室選單", bool(cfg["menu_id"]), "已建立" if cfg["menu_id"] else "還沒建立", "按「建立選單」")
    audit.log(db, user, "line_check", "system", None, failed=[x["name"] for x in out if not x["ok"]])
    return out


def _check_webhook(add) -> None:
    want = webhook_url()
    try:
        now = api.call("GET", "/v2/bot/channel/webhook/endpoint")
    except api.LineError as e:
        if e.status != 404:
            add("Webhook 網址", False, e.message)
            return
        now = {}
    if now.get("endpoint") != want:
        add("Webhook 網址", False, f"目前是 {now.get('endpoint') or '（沒有設定）'}", "按「設定 Webhook」")
        return
    if not add("Webhook 網址", bool(now.get("active")), want if now.get("active") else "網址正確，但沒有啟用",
               "到 LINE Developers 的 Messaging API 頁開啟「Use webhook」"):
        return
    try:
        t = api.call("POST", "/v2/bot/channel/webhook/test", {"endpoint": want})
        add("Webhook 測試", bool(t.get("success")), "LINE 到 PDM 連通" if t.get("success") else f"{t.get('statusCode')} {t.get('reason')}",
            "503 代表 PDM 還沒連上中繼；401 代表中繼的 LINE_CHANNEL_SECRET 不正確")
    except api.LineError as e:
        add("Webhook 測試", False, e.message)


def set_webhook(db: Session, user: User) -> str:
    """把官方帳號的 webhook 指到自己的中繼。已經指到別的系統時由管理員確認後才改（前端會先詢問）。"""
    url = webhook_url()
    if not url or _insecure(url):
        raise TaskError(422, "PDM_LINE_RELAY_URL 要填中繼的 https 網址")
    try:
        api.call("PUT", "/v2/bot/channel/webhook/endpoint", {"endpoint": url})
    except api.LineError as e:
        raise TaskError(502, f"LINE 沒有接受：{e.message}") from e
    audit.log(db, user, "line_webhook", "system", None, url=url)
    return url


def test(db: Session, user: User) -> dict:
    """送一則測試給自己（算一則用量）。"""
    acc = link.account(db, user)
    if acc is None:
        raise TaskError(409, "請先到「我的帳號」綁定自己的 LINE")
    if not config.on(db):
        raise TaskError(409, "LINE 通知目前停用")
    now = utcnow()
    p = sender.make_push(db, acc, cards.say("測試訊息", ["收到這則代表 PDM 可以送通知到 LINE。"], quick=cards.MENU, tone="good"), "test", 1, now)
    audit.log(db, user, "line_test", "user", user.id)
    db.commit()
    if not sender.deliver(db, p, now):
        db.refresh(p)
        raise TaskError(502, f"沒有送成功：{p.error or PUSH_STATUS[p.status]}")
    return {"ok": True}

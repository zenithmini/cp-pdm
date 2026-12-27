"""LINE 的設定與時間判斷。金鑰在環境變數，其他由管理員在網頁設定。"""

from datetime import date, datetime, time, timezone

from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import SystemSetting, User
from app.services import audit, permissions, reports, workcal
from app.services.work_error import TaskError

KEY = "line"  # 設定
USAGE = "line_usage"  # 當月用量（由 LINE 查回）
RELAY = "line_relay"  # 中繼連線狀態（line 容器寫入）
# 用戶可以各自關閉的種類
KINDS = {"request": "需求單", "order": "訂單與交期", "inquiry": "詢價與報價", "service": "客訴與維修", "digest": "每天早上彙整"}
DEFAULTS = {"enabled": True, "digest_time": "08:30", "quiet_from": "20:00", "combine_minutes": 2, "show_link": True,
            "basic_id": "", "bot_name": "", "menu_id": ""}
EDITABLE = ("enabled", "digest_time", "quiet_from", "combine_minutes", "show_link")
DIGEST_HOURS = 4  # 主機沒開時，過了彙整時間幾小時內仍補送


def value(db: Session, key: str) -> dict:
    row = db.get(SystemSetting, key)
    return dict(row.value) if row else {}


def put(db: Session, key: str, data: dict) -> None:
    row = db.get(SystemSetting, key)
    if row:
        row.value = data
    else:
        db.add(SystemSetting(key=key, value=data))
    db.flush()


def get(db: Session) -> dict:
    return {**DEFAULTS, **value(db, KEY)}


def has_token() -> bool:
    return bool(get_settings().line_access_token)


def relay_ready() -> bool:
    s = get_settings()
    return bool(s.line_channel_secret and s.line_access_token and s.line_relay_url and s.line_relay_token)


def on(db: Session) -> bool:
    return has_token() and get(db)["enabled"]


def usable(user: User | None) -> bool:
    """可以綁定、查詢與接收：帳號啟用，而且職務看得到需求單與訂單。"""
    return user is not None and user.is_active and permissions.can(user, "sales")


# ---------------------------------------------------------------- 時間


def utc(dt: datetime) -> datetime:
    """SQLite 讀回來沒有時區，存的是 UTC。"""
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def clock(text: str) -> time:
    try:
        h, m = str(text).split(":")
        return time(int(h), int(m))
    except ValueError as e:
        raise TaskError(422, "時間格式要像 08:30") from e


def quiet(db: Session, now: datetime, cfg: dict | None = None) -> bool:
    """下班時間、假日：先不打擾，併入下一個工作日早上。"""
    cfg, at = cfg or get(db), reports.local(now)
    return not (clock(cfg["digest_time"]) <= at.time() < clock(cfg["quiet_from"])) or not workcal.load(db).is_workday(at.date())


def digest_day(db: Session, now: datetime, cfg: dict | None = None) -> date | None:
    """現在該送哪一天的彙整；不是時候回傳 None。"""
    cfg, at = cfg or get(db), reports.local(now)
    start = clock(cfg["digest_time"])
    minutes = (at.hour * 60 + at.minute) - (start.hour * 60 + start.minute)
    return at.date() if 0 <= minutes < DIGEST_HOURS * 60 and workcal.load(db).is_workday(at.date()) else None


# ---------------------------------------------------------------- 儲存


def save(db: Session, user: User, data: dict) -> dict:
    cfg = get(db)
    new = {**cfg, **{k: data[k] for k in EDITABLE if k in data}}
    start, end = clock(new["digest_time"]), clock(new["quiet_from"])
    if not time(6, 0) <= start <= time(11, 0):
        raise TaskError(422, "早上彙整的時間要在 06:00～11:00")
    if not time(15, 0) <= end <= time(23, 0):
        raise TaskError(422, "開始不打擾的時間要在 15:00～23:00")
    if not 0 <= new["combine_minutes"] <= 30:
        raise TaskError(422, "合併時間要在 0～30 分鐘")
    new["digest_time"], new["quiet_from"] = f"{start:%H:%M}", f"{end:%H:%M}"
    put(db, KEY, new)
    audit.log(db, user, "line_settings", "system", None, **{k: new[k] for k in EDITABLE})
    return new

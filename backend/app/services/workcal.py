"""工作行事曆（P106）：國定假日、補班日與請假。

- 平常週一到週五上班；calendar_days 只存例外（平日放假、週末補班）。沒匯入日曆的年度就只看週末
- 請假不記假別與原因，只有本人與主管看得到日期；專案負責人派工時只看到「有請假」
"""

import csv
import io
import re
from collections import defaultdict
from datetime import date, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import CalendarDay, LeaveDay, Overtime, Role, User
from app.services import audit
from app.services.work_error import TaskError

DAY_HOURS = 8.0
PARTS = {"full": ("全天", 8.0), "am": ("上午", 4.0), "pm": ("下午", 4.0)}


class Calendar:
    """例外日對照。預設（沒有資料）就是週一到週五。"""

    def __init__(self, days: dict[date, str] | None = None):
        self.days = days or {}

    def is_workday(self, d: date) -> bool:
        kind = self.days.get(d)
        return kind == "workday" if kind else d.weekday() < 5

    def next_workday(self, d: date) -> date:
        return self.add_workdays(d, 1)

    def add_workdays(self, d: date, n: int) -> date:
        step = timedelta(days=1 if n >= 0 else -1)
        for _ in range(abs(n)):
            d += step
            while not self.is_workday(d):
                d += step
        return d

    def workdays(self, a: date, b: date) -> list[date]:
        """a 到 b（都含）的工作天。"""
        return [d for k in range((b - a).days + 1) if self.is_workday(d := a + timedelta(days=k))]

    def workdays_between(self, a: date, b: date) -> int:
        """a 之後到 b（含）有幾個工作天；b 不晚於 a 時為 0。"""
        return len(self.workdays(a + timedelta(days=1), b))


WEEKDAYS = Calendar()


def load(db: Session) -> Calendar:
    return Calendar({x.day: x.kind for x in db.scalars(select(CalendarDay)).all()})


def imported_years(db: Session) -> list[int]:
    return sorted({d.year for d in db.scalars(select(CalendarDay.day).where(CalendarDay.kind == "holiday")).all()})


# ---------------------------------------------------------------- 每週可用時數


def available_hours(db: Session, cal: Calendar, user_ids, first: date, weeks: int) -> dict[int, list[dict]]:
    """每人每週可用時數 ＝ 工作天 × 8 − 請假 ＋ 已核准的加班。回傳 {user_id: [{hours, leave, overtime}]}。"""
    end = first + timedelta(days=7 * weeks)
    base = [len(cal.workdays(first + timedelta(days=7 * k), first + timedelta(days=7 * k + 6))) * DAY_HOURS for k in range(weeks)]
    leave: dict[tuple[int, int], float] = defaultdict(float)
    extra: dict[tuple[int, int], float] = defaultdict(float)
    for x in db.scalars(select(LeaveDay).where(LeaveDay.day >= first, LeaveDay.day < end)).all():
        if cal.is_workday(x.day):
            leave[x.user_id, (x.day - first).days // 7] += PARTS[x.part][1]
    t0 = datetime.combine(first, datetime.min.time())
    for o in db.scalars(select(Overtime).where(Overtime.status == "approved", Overtime.start_at >= t0,
                                               Overtime.start_at < t0 + timedelta(days=7 * weeks))).all():
        extra[o.user_id, (o.start_at.date() - first).days // 7] += o.minutes / 60
    return {
        u: [{"hours": round(base[k] - leave[u, k] + extra[u, k], 1), "leave": round(leave[u, k], 1), "overtime": round(extra[u, k], 1)}
            for k in range(weeks)]
        for u in user_ids
    }


# ---------------------------------------------------------------- 日曆維護（管理員）


def _admin(user: User) -> None:
    if user.role != Role.admin:
        raise TaskError(403, "只有管理員可以維護國定假日")


def set_day(db: Session, user: User, day: date, off: bool, name: str) -> None:
    """設定某天放假或上班；和平常一樣時就移除例外。"""
    _admin(user)
    row = db.get(CalendarDay, day)
    if off == (day.weekday() >= 5):
        if row:
            db.delete(row)
    else:
        row = row or CalendarDay(day=day)
        row.kind, row.name = ("holiday" if off else "workday"), name.strip()
        db.add(row)
    audit.log(db, user, "calendar_set", "system", None, day=str(day), off=off, name=name)
    db.flush()


def parse_csv(data: bytes) -> dict[date, tuple[bool, str]]:
    """行政院人事行政總處「政府行政機關辦公日曆表」：西元日期、星期、是否放假（0 上班、2 放假）、備註。"""
    for enc in ("utf-8-sig", "cp950"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise TaskError(422, "檔案編碼讀不出來，請使用原始的 CSV 檔")
    rows = [[c.strip() for c in r] for r in csv.reader(io.StringIO(text)) if any(c.strip() for c in r)]
    if not rows:
        raise TaskError(422, "檔案是空的")

    def find(*names: str) -> int | None:
        return next((i for i, h in enumerate(rows[0]) if any(n in h for n in names)), None)

    c_day, c_off, c_note = find("日期"), find("是否放假"), find("備註", "說明")
    if c_day is None or c_off is None:
        raise TaskError(422, "找不到「西元日期」與「是否放假」欄位，請使用行政院人事行政總處的辦公日曆表 CSV")
    out = {}
    for n, r in enumerate(rows[1:], start=2):
        m = re.fullmatch(r"(\d{4})[-/]?(\d{1,2})[-/]?(\d{1,2})", r[c_day] if c_day < len(r) else "")
        flag = r[c_off] if c_off < len(r) else ""
        try:
            d = date(int(m[1]), int(m[2]), int(m[3])) if m else None
        except ValueError:
            d = None
        if d is None or flag not in ("0", "1", "2", "是", "否"):
            raise TaskError(422, f"第 {n} 列的日期或「是否放假」看不懂：{'、'.join(r)[:80]}")
        out[d] = (flag in ("2", "是"), r[c_note] if c_note is not None and c_note < len(r) else "")
    if not out:
        raise TaskError(422, "檔案裡沒有日期")
    return out


def import_csv(db: Session, user: User, data: bytes, save: bool) -> dict:
    """先預覽再寫入；只取代檔案裡有的年度。"""
    _admin(user)
    parsed = parse_csv(data)
    years = sorted({d.year for d in parsed})
    days = [{"day": d, "kind": "holiday" if off else "workday", "name": name}
            for d, (off, name) in sorted(parsed.items()) if off != (d.weekday() >= 5)]
    warn = [f"{y} 年只有 {n} 天，檔案可能不完整" for y in years if (n := sum(d.year == y for d in parsed)) < 365]
    if save:
        for y in years:
            db.execute(delete(CalendarDay).where(CalendarDay.day >= date(y, 1, 1), CalendarDay.day <= date(y, 12, 31)))
        db.add_all(CalendarDay(**x) for x in days)
        audit.log(db, user, "calendar_import", "system", None, years=years, days=len(days))
        db.flush()
    return {"years": years, "days": days, "warnings": warn, "saved": save}


# ---------------------------------------------------------------- 請假


def add_leave(db: Session, user: User, target: User, start: date, end: date, part: str, manager: bool) -> int:
    if target.id != user.id and not manager:
        raise TaskError(403, "只能登記自己的請假日期")
    if part not in PARTS:
        raise TaskError(422, "請選全天、上午或下午")
    if end < start or (end - start).days > 366:
        raise TaskError(422, "結束日期不正確")
    days = load(db).workdays(start, end)
    if not days:
        raise TaskError(422, "這段期間都是放假日，不用登記")
    have = {x.day: x for x in db.scalars(select(LeaveDay).where(LeaveDay.user_id == target.id, LeaveDay.day.in_(days))).all()}
    for d in days:
        x = have.get(d)
        if x is None:
            db.add(LeaveDay(user_id=target.id, day=d, part=part))
        else:  # 上午再加下午就是全天
            x.part = part if x.part == part else "full"
    audit.log(db, user, "leave_add", "user", target.id, start=str(start), end=str(end), part=part, days=len(days))
    db.flush()
    return len(days)


def remove_leave(db: Session, user: User, lid: int, manager: bool) -> None:
    x = db.get(LeaveDay, lid)
    if x is None or (x.user_id != user.id and not manager):
        raise TaskError(404, "找不到這筆請假日期")
    audit.log(db, user, "leave_remove", "user", x.user_id, day=str(x.day), part=x.part)
    db.delete(x)
    db.flush()


def leave_in(db: Session, user_id: int, start: date, end: date) -> list[LeaveDay]:
    return list(db.scalars(select(LeaveDay).where(LeaveDay.user_id == user_id, LeaveDay.day >= start, LeaveDay.day <= end)
                           .order_by(LeaveDay.day)).all())

"""潤滑與油品管理（P101）。

- 油品主檔：潤滑油、油脂、油壓油、齒輪油；ISO VG、NLGI 稠度、基油、40／100 °C 黏度、廠牌型號與替代品
- 機種潤滑點（凸輪箱、主軸承、滾子、夾緊油壓…）：指定油品、加注量與方式、換油週期（月數與運轉時數擇先到，
  可設首次換油時數）、回廠檢查項目（外觀與油位、污染與金屬粉、黏度變化、漏油），每項可設選填
- 機台潤滑紀錄（LB-00001）：組裝加注、出貨加注、換油、回廠檢查，每個潤滑點一筆（動作、油品、批號、量、檢查值）
- 換油到期：以最後一次加注或換油的日期與時數為基準；運轉時數用最近兩次讀值的每日平均外推，沒有讀值時用機種的每日運轉時數
- 組裝紀錄（P75）的「潤滑加注」檢查項、出貨文件包的「潤滑加注紀錄與保養表」區段、服務工單（P77）的回廠檢查、
  到期提醒與一鍵建立保養工單
"""

from __future__ import annotations

import io
import math
import re
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    AssemblyRecord,
    CalcRun,
    Document,
    LubeOil,
    LubeRecord,
    LubeRecordItem,
    LubeSpec,
    Machine,
    Role,
    ServiceOrder,
    SystemSetting,
    User,
    utcnow,
)
from app.services import audit, i18n
from app.services.versioning import VersioningError

STATUS = {"open": "填寫中", "accepted": "已接受", "cancelled": "已作廢"}
KIND = {"assembly": "組裝加注", "ship": "出貨加注", "change": "換油", "service": "回廠檢查"}
JUDGE = {"pass": "合格", "fail": "不合格", "incomplete": "未完成"}
RESULTS = {"pass": "合格", "deviation": "特採"}
CATEGORIES = {"oil": "潤滑油", "gear": "齒輪油", "grease": "油脂", "hydraulic": "油壓油"}
BASES = {"mineral": "礦物油", "pao": "合成油（PAO）", "ester": "酯類合成油"}
NLGI = ("000", "00", "0", "1", "2", "3", "4", "5", "6")
PARTS = {"cambox": "凸輪箱", "bearing": "主軸承", "roller": "滾子", "clamp": "夾緊油壓", "other": "其他"}
METHODS = {"bath": "油浴", "nipple": "注油嘴", "oilair": "油氣", "unit": "油壓單元"}
UNITS = ("L", "cc", "g", "kg")
ACTIONS = {"filled": "加注", "changed": "換油", "topped": "補油", "checked": "只檢查"}
FILL_ACTIONS = ("filled", "changed", "topped")
CHECKS = {"appearance": "外觀與油位", "contamination": "污染與金屬粉", "viscosity": "黏度變化", "leak": "漏油"}
COLORS = {"normal": "正常", "dark": "變深", "milky": "乳化"}
LEVELS = {"ok": "正常", "low": "偏低", "high": "偏高"}
METAL = {"none": "無", "slight": "少量", "much": "多量"}
DUE_STATE = {"ok": "正常", "due_soon": "快到期", "overdue": "已逾期", "none": "未出貨"}
DEFAULT_CHECKS = {
    "appearance": {"enabled": True, "required": True},
    "contamination": {"enabled": True, "required": False, "iso_max": "18/16/13", "metal_max": "slight"},
    "viscosity": {"enabled": True, "required": False, "change_max": 10.0},
    "leak": {"enabled": True, "required": True},
}
SOON_DAYS = 30
NOTIFIED_KEY = "lube_due_notified"
ISO_RE = re.compile(r"^\d{1,2}(/\d{1,2}){1,2}$")
EPS = 1e-9


def fail(status: int, message: str):
    raise VersioningError(status, message)


def today() -> date:
    from app.services import reports

    return reports.today()


def _num(v, label: str) -> float | None:
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    try:
        x = float(str(v).strip().replace(",", "")) if isinstance(v, str) else float(v)
    except (TypeError, ValueError):
        fail(422, f"{label}要是數字")
    if not math.isfinite(x):
        fail(422, f"{label}要是數字")
    return x


def _pos(v, label: str, allow_zero: bool = False) -> float | None:
    x = _num(v, label)
    if x is not None and (x < 0 or (x == 0 and not allow_zero)):
        fail(422, f"{label}要大於 0")
    return x


def _check_editor(user: User) -> None:
    if user.role not in (Role.admin, Role.engineer):
        fail(403, "只有工程師與管理員可以處理潤滑資料")


def _r(x: float | None, d: int = 2) -> float | None:
    return None if x is None else round(float(x), d)


def _g(x) -> str:
    return "" if x is None else f"{x:g}"


def _add_months(d: date, n: int) -> date:
    from app.services.maintenance import _add_months as add

    return add(d, n)


# ---------------------------------------------------------------- 油品主檔


def oil_out(o: LubeOil, names: dict[int, str] | None = None) -> dict:
    return {"id": o.id, "code": o.code, "name": o.name, "category": o.category, "category_label": CATEGORIES.get(o.category, ""),
            "vg": o.vg, "nlgi": o.nlgi, "base": o.base, "base_label": BASES.get(o.base, ""), "nu40": o.nu40, "nu100": o.nu100,
            "maker": o.maker, "model": o.model, "alternates": list(o.alternates or []),
            "alternate_names": [names.get(i, "") for i in o.alternates or []] if names else [],
            "active": o.active, "note": o.note, "label": oil_label(o)}


def oil_label(o: LubeOil | None) -> str:
    if not o:
        return ""
    grade = f"VG {_g(o.vg)}" if o.vg else (f"NLGI {o.nlgi}" if o.nlgi else "")
    return f"{o.code} {o.name}" + (f"（{grade}）" if grade else "")


def oils(db: Session, active_only: bool = False) -> list[dict]:
    q = select(LubeOil).order_by(LubeOil.code)
    if active_only:
        q = q.where(LubeOil.active.is_(True))
    rows = db.scalars(q).all()
    names = {o.id: o.code for o in db.scalars(select(LubeOil)).all()}
    return [oil_out(o, names) for o in rows]


def _oil_map(db: Session) -> dict[int, LubeOil]:
    return {o.id: o for o in db.scalars(select(LubeOil)).all()}


def save_oil(db: Session, user: User, data: dict, oid: int | None = None) -> LubeOil:
    _check_editor(user)
    o = db.get(LubeOil, oid) if oid else None
    if oid and not o:
        fail(404, "找不到油品")
    code = str(data.get("code") or "").strip().upper()[:40]
    if not code or not re.fullmatch(r"[A-Z0-9][A-Z0-9_.-]*", code):
        fail(422, "油品代號要填，只能用英數字、底線、點與減號")
    dup = db.scalar(select(LubeOil).where(LubeOil.code == code))
    if dup and (not o or dup.id != o.id):
        fail(409, f"油品代號 {code} 已經有了")
    name = str(data.get("name") or "").strip()[:120]
    if not name:
        fail(422, "油品要有名稱")
    cat = data.get("category") or "oil"
    if cat not in CATEGORIES:
        fail(422, "油品種類不對")
    base = data.get("base") or "mineral"
    if base not in BASES:
        fail(422, "基油種類不對")
    nlgi = str(data.get("nlgi") or "").strip()
    if nlgi and nlgi not in NLGI:
        fail(422, "NLGI 稠度要是 000、00、0～6")
    if cat == "grease" and not nlgi:
        fail(422, "油脂要填 NLGI 稠度")
    vg = _pos(data.get("vg"), "ISO VG")
    if cat != "grease" and vg is None:
        fail(422, "潤滑油要填 ISO VG")
    nu40 = _pos(data.get("nu40"), "40 °C 黏度")
    nu100 = _pos(data.get("nu100"), "100 °C 黏度")
    if nu40 is None and vg is not None:
        nu40 = vg  # ISO VG 的標稱值就是 40 °C 動黏度
    if nu40 is not None and nu100 is not None and nu100 >= nu40:
        fail(422, "100 °C 黏度要小於 40 °C 黏度")
    alts = []
    for a in data.get("alternates") or []:
        try:
            a = int(a)
        except (TypeError, ValueError):
            fail(422, "替代品不對")
        if o and a == o.id:
            fail(422, "替代品不能是自己")
        if not db.get(LubeOil, a):
            fail(422, "找不到替代品")
        if a not in alts:
            alts.append(a)
    if not o:
        o = LubeOil(code=code)
        db.add(o)
    o.code, o.name, o.category, o.base, o.nlgi, o.vg, o.nu40, o.nu100 = code, name, cat, base, nlgi, vg, nu40, nu100
    o.maker = str(data.get("maker") or "").strip()[:80]
    o.model = str(data.get("model") or "").strip()[:80]
    o.alternates = alts
    o.active = bool(data.get("active", True))
    o.note = str(data.get("note") or "").strip()[:2000]
    o.updated_by_id, o.updated_at = user.id, utcnow()
    db.flush()
    audit.log(db, user, "lube_oil_save", "lube_oil", o.id, code=o.code)
    return o


def calc_runs(db: Session) -> list[dict]:
    """可帶入黏度等級的「潤滑選定與修正壽命」計算（P62）。"""
    rs = db.scalars(select(CalcRun).where(CalcRun.tool == "lubrication").order_by(CalcRun.id.desc()).limit(20)).all()
    out = []
    for r in rs:
        x = r.inputs or {}
        out.append({"id": r.id, "number": r.number, "title": r.title, "vg": _safe(x.get("vg")), "nu40": _safe(x.get("nu40")),
                    "nu100": _safe(x.get("nu100"))})
    return out


def _safe(v) -> float | None:
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- 機種潤滑點


def default_point(key: str = "p1", name: str = "凸輪箱", part: str = "cambox", oil_id: int | None = None) -> dict:
    return {"key": key, "name": name, "part": part, "oil_id": oil_id, "method": "bath" if part != "bearing" else "nipple",
            "qty": 2.0 if part != "bearing" else 10.0, "unit": "L" if part != "bearing" else "g", "level": "油位計中線",
            "months": 12, "hours": 4000, "break_in": 500 if part == "cambox" else None, "fill_required": True,
            "checks": {k: dict(v) for k, v in DEFAULT_CHECKS.items()}}


def _iso(v: str, label: str) -> str:
    s = str(v or "").strip().replace(" ", "")
    if s and not ISO_RE.match(s):
        fail(422, f"{label}要寫成 ISO 4406 代碼，例如 18/16/13")
    return s


def clean_point(db: Session, raw: dict, n: int, oils_: dict[int, LubeOil]) -> dict:
    raw = raw or {}
    name = str(raw.get("name") or "").strip()[:60]
    if not name:
        fail(422, f"第 {n} 個潤滑點要有名稱")
    key = str(raw.get("key") or "").strip()[:40] or f"p{n}"
    if not re.fullmatch(r"[A-Za-z0-9_-]+", key):
        fail(422, f"潤滑點「{name}」的代號只能用英數字")
    part = raw.get("part") or "other"
    if part not in PARTS:
        fail(422, f"潤滑點「{name}」的部位不對")
    method = raw.get("method") or "bath"
    if method not in METHODS:
        fail(422, f"潤滑點「{name}」的加注方式不對")
    try:
        oid = int(raw.get("oil_id")) if raw.get("oil_id") not in (None, "") else None
    except (TypeError, ValueError):
        oid = -1
    if oid is None:
        fail(422, f"潤滑點「{name}」要指定油品")
    if oid not in oils_:
        fail(422, f"潤滑點「{name}」的油品不在油品主檔")
    unit = raw.get("unit") or "L"
    if unit not in UNITS:
        fail(422, f"潤滑點「{name}」的加注量單位要是 L、cc、g 或 kg")
    qty = _pos(raw.get("qty"), f"「{name}」的加注量")
    if qty is None:
        fail(422, f"潤滑點「{name}」要填加注量")
    months = _pos(raw.get("months"), f"「{name}」的換油月數")
    hours = _pos(raw.get("hours"), f"「{name}」的換油時數")
    if not months and not hours:
        fail(422, f"潤滑點「{name}」的換油週期月數和運轉時數至少要填一個")
    if months is not None and (months != int(months) or months > 120):
        fail(422, f"「{name}」的換油月數要是 1～120 的整數")
    brk = _pos(raw.get("break_in"), f"「{name}」的首次換油時數")
    src = raw.get("checks") or {}
    checks = {}
    for k, label in CHECKS.items():
        s = src.get(k) if k in src else DEFAULT_CHECKS[k]
        s = s or {}
        it = {"enabled": bool(s.get("enabled", True)), "required": bool(s.get("required", False))}
        if k == "contamination":
            it["iso_max"] = _iso(s.get("iso_max", DEFAULT_CHECKS[k]["iso_max"]), f"「{name}」的清淨度上限")
            mm = s.get("metal_max") or "slight"
            if mm not in METAL:
                fail(422, f"「{name}」的金屬粉上限不對")
            it["metal_max"] = mm
        if k == "viscosity":
            cm = _pos(s.get("change_max", 10), f"「{name}」的黏度變化上限")
            it["change_max"] = cm if cm is not None else 10.0
        if not it["enabled"]:
            it["required"] = False
        checks[k] = it
    return {"key": key, "name": name, "part": part, "oil_id": oid, "method": method, "qty": qty, "unit": unit,
            "level": str(raw.get("level") or "").strip()[:60], "months": int(months) if months else None, "hours": hours,
            "break_in": brk, "fill_required": bool(raw.get("fill_required", True)), "checks": checks}


def clean_points(db: Session, rows: list | None) -> list[dict]:
    rows = rows or []
    if not rows:
        fail(422, "至少要有一個潤滑點")
    if len(rows) > 20:
        fail(422, "潤滑點最多 20 個")
    om = _oil_map(db)
    out = [clean_point(db, x, i, om) for i, x in enumerate(rows, 1)]
    keys = [p["key"] for p in out]
    if len(set(keys)) != len(keys):
        fail(422, "潤滑點代號不能重複")
    return out


def load_model(db: Session, model_id: int) -> Document:
    d = db.get(Document, model_id)
    if not d:
        fail(404, "找不到機種文件")
    return d


def get_spec(db: Session, model_id: int | None) -> LubeSpec | None:
    if not model_id:
        return None
    return db.scalar(select(LubeSpec).where(LubeSpec.model_document_id == model_id))


def defaults(db: Session) -> dict:
    first = db.scalar(select(LubeOil.id).where(LubeOil.active.is_(True)).order_by(LubeOil.code).limit(1))
    return {"points": [default_point(oil_id=first)], "hours_per_day": 16.0, "note": ""}


def spec_data(s: LubeSpec | None, db: Session | None = None) -> dict | None:
    if not s:
        return None
    pts = list(s.points or [])
    if db is not None:  # 快照時把油品資料一起存，之後油品主檔改了也看得到當時的油品
        om = _oil_map(db)
        pts = [{**p, "oil": oil_out(om[p["oil_id"]]) if p.get("oil_id") in om else None} for p in pts]
    return {"points": pts, "hours_per_day": s.hours_per_day, "note": s.note, "rev": s.rev}


def spec_out(db: Session, model: Document, s: LubeSpec | None) -> dict:
    return {
        "model": {"id": model.id, "doc_number": model.doc_number, "title": model.title},
        "spec": spec_data(s, db),
        "updated_by": s.updated_by.display_name if s and s.updated_by else None,
        "updated_at": s.updated_at.isoformat() if s and s.updated_at else None,
    }


def save_spec(db: Session, user: User, model: Document, data: dict) -> LubeSpec:
    _check_editor(user)
    pts = clean_points(db, data.get("points"))
    hpd = _pos(data.get("hours_per_day", 16), "每日運轉時數")
    if hpd is None or hpd > 24:
        fail(422, "每日運轉時數要在 0～24 之間")
    s = get_spec(db, model.id)
    if not s:
        s = LubeSpec(model_document_id=model.id, rev=1)
        db.add(s)
    else:
        s.rev = (s.rev or 1) + 1
    s.points, s.hours_per_day = pts, hpd
    s.note = str(data.get("note") or "").strip()[:2000]
    s.updated_by_id, s.updated_at = user.id, utcnow()
    db.flush()
    audit.log(db, user, "lube_spec_save", "document", model.id, rev=s.rev, points=len(pts))
    return s


# ---------------------------------------------------------------- 檢查判定


def parse_iso(s: str) -> list[int]:
    return [int(x) for x in s.split("/")] if s else []


def iso_over(code: str, limit: str) -> bool:
    """ISO 4406：從右邊對齊（≥4／≥6／≥14 µm），任一段超過上限就算超標。"""
    a, b = parse_iso(code), parse_iso(limit)
    n = min(len(a), len(b))
    return any(x > y for x, y in zip(a[-n:], b[-n:]))


def clean_data(raw: dict) -> dict:
    raw = raw or {}
    d = {}
    if raw.get("color"):
        if raw["color"] not in COLORS:
            fail(422, "油的顏色不對")
        d["color"] = raw["color"]
    if raw.get("level"):
        if raw["level"] not in LEVELS:
            fail(422, "油位不對")
        d["level"] = raw["level"]
    iso = _iso(raw.get("iso"), "清淨度")
    if iso:
        d["iso"] = iso
    if raw.get("metal"):
        if raw["metal"] not in METAL:
            fail(422, "金屬粉不對")
        d["metal"] = raw["metal"]
    nu = _pos(raw.get("nu40"), "量測黏度")
    if nu is not None:
        d["nu40"] = nu
    if raw.get("leak") in (True, False):
        d["leak"] = raw["leak"]
        if raw["leak"]:
            d["leak_where"] = str(raw.get("leak_where") or "").strip()[:200]
            d["seal"] = str(raw.get("seal") or "").strip()[:80]
    return d


def evaluate(point: dict, kind: str, action: str, oil: LubeOil | None, oil_id: int | None, qty: float | None, note: str,
             data: dict) -> tuple[dict, str]:
    """一個潤滑點的判定。回傳（各項結果, 判定）；選填沒填不判定，必填沒填是 incomplete。"""
    res: dict = {}
    missing: list[str] = []
    spec_oil = point.get("oil") or {}
    if action in FILL_ACTIONS:
        f = {"judge": "pass", "notes": []}
        if not oil_id:
            missing.append("油品")
        elif not oil:
            f["judge"] = "fail"
            f["notes"].append("油品不在油品主檔")
        else:
            f["oil"] = oil_label(oil)
            alts = spec_oil.get("alternates") or []
            if oil.id == point.get("oil_id"):
                f["match"] = "spec"
            elif oil.id in alts:
                f["match"] = "alternate"
                if not note:
                    missing.append("替代品說明")
            else:
                f["match"] = "other"
                f["judge"] = "fail"
                f["notes"].append("不是指定油品或替代品")
        if qty is None:
            missing.append("加注量")
        else:
            f["qty"] = qty
        res["fill"] = f
    checks = point.get("checks") or {}
    check_kind = kind == "service"

    def done(k: str, x: dict | None):
        it = checks.get(k) or {}
        if not it.get("enabled"):
            return
        if x is None:
            if it.get("required") and check_kind:
                missing.append(CHECKS[k])
            return
        res[k] = x

    if data.get("color") or data.get("level"):
        j, notes = "pass", []
        if data.get("color") == "milky":
            j = "fail"
            notes.append("乳化（混入水或切削液）")
        elif data.get("color") == "dark":
            notes.append("顏色變深，留意劣化")
        if data.get("level") in ("low", "high"):
            j = "fail"
            notes.append(f"油位{LEVELS[data['level']]}")
        done("appearance", {"color": data.get("color"), "level": data.get("level"), "judge": j, "notes": notes})
    else:
        done("appearance", None)
    it = checks.get("contamination") or {}
    if data.get("iso") or data.get("metal"):
        j, notes = "pass", []
        if data.get("iso") and it.get("iso_max") and iso_over(data["iso"], it["iso_max"]):
            j = "fail"
            notes.append(f"清淨度超過 {it['iso_max']}")
        order = list(METAL)
        if data.get("metal") and order.index(data["metal"]) > order.index(it.get("metal_max") or "slight"):
            j = "fail"
            notes.append(f"金屬粉{METAL[data['metal']]}")
        done("contamination", {"iso": data.get("iso"), "metal": data.get("metal"), "iso_max": it.get("iso_max"), "judge": j,
                               "notes": notes})
    else:
        done("contamination", None)
    it = checks.get("viscosity") or {}
    if data.get("nu40") is not None:
        ref = (oil.nu40 if oil and action in ("changed",) else None) or spec_oil.get("nu40")
        x = {"nu40": data["nu40"], "ref": ref, "judge": "pass", "notes": []}
        if ref:
            ch = (data["nu40"] - ref) / ref * 100
            x["change"] = _r(ch, 1)
            if abs(ch) > (it.get("change_max") or 10) + EPS:
                x["judge"] = "fail"
                x["notes"].append(f"黏度變化超過 ±{_g(it.get('change_max') or 10)} %")
        else:
            x["notes"].append("新油沒有 40 °C 黏度，無法比較")
        done("viscosity", x)
    else:
        done("viscosity", None)
    if data.get("leak") is not None:
        done("leak", {"leak": data["leak"], "where": data.get("leak_where", ""), "seal": data.get("seal", ""),
                      "judge": "fail" if data["leak"] else "pass"})
    else:
        done("leak", None)
    if any(isinstance(x, dict) and x.get("judge") == "fail" for x in res.values()):
        judge = "fail"
    elif missing:
        judge = "incomplete"
    else:
        judge = "pass"
    if missing:
        res["_missing"] = missing
    return res, judge


# ---------------------------------------------------------------- 紀錄


def _options():
    return (selectinload(LubeRecord.items).selectinload(LubeRecordItem.oil), selectinload(LubeRecord.machine))


def load(db: Session, rid: int) -> LubeRecord:
    r = db.scalar(select(LubeRecord).where(LubeRecord.id == rid).options(*_options()))
    if not r:
        fail(404, "找不到潤滑紀錄")
    return r


def load_machine(db: Session, mid: int) -> Machine:
    m = db.get(Machine, mid)
    if not m:
        fail(404, "找不到機台")
    return m


def _next_number(db: Session) -> str:
    last = db.scalar(select(LubeRecord.number).order_by(LubeRecord.id.desc()).limit(1))
    n = int(last.split("-")[1]) + 1 if last else 1
    return f"LB-{n:05d}"


def create(db: Session, user: User, m: Machine, kind: str = "ship", assembly: tuple[int, int, str] | None = None,
           service_order_id: int | None = None, note: str = "", run_hours=None, done_on=None) -> LubeRecord:
    _check_editor(user)
    if m.status == "retired":
        fail(409, "已報廢的機台不能建立潤滑紀錄")
    s = get_spec(db, m.model_document_id)
    if not s or not s.points:
        fail(422, "這個機種還沒有設定潤滑點，請先到機種的潤滑點設定")
    if kind not in KIND:
        fail(422, "紀錄種類不對")
    r = LubeRecord(number=_next_number(db), machine_id=m.id, model_document_id=m.model_document_id, kind=kind,
                   spec_snapshot=spec_data(s, db), created_by_id=user.id, note=str(note or "").strip()[:2000],
                   run_hours=_pos(run_hours, "運轉時數", allow_zero=True), done_on=_date(done_on) or today())
    if assembly:
        r.assembly_record_id, r.assembly_step_seq, r.assembly_check_key = assembly
    r.service_order_id = service_order_id
    db.add(r)
    db.flush()
    audit.log(db, user, "lube_record_create", "lube_record", r.id, number=r.number, machine=m.serial, kind=kind)
    return r


def _date(v) -> date | None:
    if v in (None, ""):
        return None
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        fail(422, "日期格式不對")


def _check_open(r: LubeRecord) -> None:
    if r.status != "open":
        fail(409, "紀錄已接受或作廢，要修改請先重新開啟")


def point(r: LubeRecord, key: str) -> dict:
    p = next((p for p in r.spec_snapshot.get("points") or [] if p["key"] == key), None)
    if not p:
        fail(404, "找不到這個潤滑點")
    return p


def _item(r: LubeRecord, key: str) -> LubeRecordItem | None:
    return next((x for x in r.items if x.point_key == key), None)


def _default_action(kind: str) -> str:
    return {"assembly": "filled", "ship": "filled", "change": "changed"}.get(kind, "checked")


def compute(db: Session, r: LubeRecord, key: str, body: dict) -> dict:
    p = point(r, key)
    action = body.get("action") or _default_action(r.kind)
    if action not in ACTIONS:
        fail(422, "動作要是加注、換油、補油或只檢查")
    if r.kind in ("assembly", "ship") and action not in ("filled", "topped"):
        fail(422, "出貨或組裝紀錄只能選加注或補油")
    oid = body.get("oil_id")
    try:
        oid = int(oid) if oid not in (None, "") else None
    except (TypeError, ValueError):
        fail(422, "油品不對")
    oil = db.get(LubeOil, oid) if oid else None
    qty = _pos(body.get("qty"), "加注量") if action in FILL_ACTIONS else None
    data = clean_data(body.get("data") or {})
    note = str(body.get("note") or "").strip()[:1000]
    results, judge = evaluate(p, r.kind, action, oil, oid if action in FILL_ACTIONS else None, qty, note, data)
    return {"key": key, "action": action, "oil_id": oid if action in FILL_ACTIONS else None, "qty": qty,
            "lot": str(body.get("lot") or "").strip()[:60] if action in FILL_ACTIONS else "", "note": note, "data": data,
            "results": results, "judge": judge}


def save_item(db: Session, user: User, r: LubeRecord, key: str, body: dict) -> LubeRecordItem:
    _check_editor(user)
    _check_open(r)
    c = compute(db, r, key, body)
    x = _item(r, key)
    if not x:
        x = LubeRecordItem(point_key=key)
        r.items.append(x)
    x.action, x.oil_id, x.qty, x.lot, x.note = c["action"], c["oil_id"], c["qty"], c["lot"], c["note"]
    x.data, x.results, x.judge = c["data"], c["results"], c["judge"]
    x.by_id, x.at = user.id, utcnow()
    db.flush()
    audit.log(db, user, "lube_record_item", "lube_record", r.id, point=key, act=x.action, judge=x.judge)
    return x


def save_header(db: Session, user: User, r: LubeRecord, data: dict) -> LubeRecord:
    _check_editor(user)
    _check_open(r)
    if "run_hours" in data:
        r.run_hours = _pos(data.get("run_hours"), "運轉時數", allow_zero=True)
    if data.get("done_on"):
        d = _date(data["done_on"])
        if d > today():
            fail(422, "日期不能晚於今天")
        r.done_on = d
    if "note" in data:
        r.note = str(data.get("note") or "").strip()[:2000]
    db.flush()
    return r


def save_photo(db: Session, user: User, r: LubeRecord, key: str, data: bytes) -> LubeRecordItem:
    import uuid

    from app.services.field_reports import process_photo
    from app.storage import get_storage

    _check_editor(user)
    _check_open(r)
    x = _item(r, key)
    if not x:
        fail(422, "請先存這個潤滑點再加照片")
    jpg, _w, _h = process_photo(data)
    k = f"lube/{r.id}/{uuid.uuid4().hex[:16]}.jpg"
    get_storage().put_bytes(k, jpg, "image/jpeg")
    x.photo_key = k
    db.flush()
    return x


def _needs(r: LubeRecord, p: dict) -> bool:
    if r.kind in ("assembly", "ship"):
        return bool(p.get("fill_required", True))
    if r.kind == "service":
        return any(it.get("enabled") and it.get("required") for it in (p.get("checks") or {}).values())
    return False


def overall(r: LubeRecord) -> tuple[str, list[str]]:
    judges, missing = [], []
    for p in r.spec_snapshot.get("points") or []:
        x = _item(r, p["key"])
        if x is None:
            if _needs(r, p):
                missing.append(p["name"])
            continue
        judges.append(x.judge)
        if x.judge == "incomplete":
            missing.append(p["name"] + "：" + "、".join((x.results or {}).get("_missing") or []))
    if "fail" in judges:
        return "fail", missing
    if missing:
        return "incomplete", missing
    if not judges:
        return "incomplete", ["還沒有任何潤滑點"]
    return "pass", missing


def summary_text(r: LubeRecord) -> str:
    parts = [r.number]
    for p in r.spec_snapshot.get("points") or []:
        x = _item(r, p["key"])
        if not x:
            continue
        if x.action in FILL_ACTIONS:
            parts.append(f"{p['name']} {x.oil.code if x.oil else ''} {_g(x.qty)} {p['unit']}" + (f"（批號 {x.lot}）" if x.lot else ""))
        else:
            parts.append(f"{p['name']} {JUDGE.get(x.judge, '')}")
    return "、".join(parts)


def _assembly_fill(db: Session, user: User, r: LubeRecord, clear: bool = False) -> None:
    if not r.assembly_record_id:
        return
    from app.services import assembly

    a = db.get(AssemblyRecord, r.assembly_record_id)
    if not a or a.status != "in_progress":
        return
    e = assembly._entry_map(a).get((r.assembly_step_seq, r.assembly_check_key))
    if clear:
        if e:
            a.entries.remove(e)
            db.delete(e)
        assembly._undone(db, a, r.assembly_step_seq)
        db.flush()
        return
    e = assembly._entry(db, a, r.assembly_step_seq, r.assembly_check_key)
    e.text = summary_text(r)
    e.result = "pass"
    e.note = f"特採：{r.deviation_note}" if r.result == "deviation" else ""
    e.by_id, e.at = user.id, utcnow()
    db.flush()
    audit.log(db, user, "assembly_entry", "assembly_record", a.id, step=r.assembly_step_seq, key=r.assembly_check_key,
              after={"text": e.text, "result": "pass"}, lube_record=r.number)


def accept(db: Session, user: User, r: LubeRecord, deviation_note: str = "") -> LubeRecord:
    from app.services import ship_docs

    _check_editor(user)
    _check_open(r)
    j, missing = overall(r)
    if missing:  # 有不合格也要先把必填項目填完
        fail(422, "還有必填項目沒填：" + "；".join(missing))
    if r.kind == "service" and r.run_hours is None:
        fail(422, "回廠檢查要填運轉時數讀值")
    note = str(deviation_note or "").strip()[:2000]
    if j == "fail":
        if not note:
            fail(422, "有潤滑點不合格，要寫特採說明才能接受")
        if not ship_docs.can_approve(db, user):
            fail(403, "不合格的潤滑紀錄只有品保核准人可以特採接受")
    r.status = "accepted"
    r.result = "deviation" if j == "fail" else "pass"
    r.deviation_note = note if j == "fail" else ""
    r.accepted_by_id, r.accepted_at = user.id, utcnow()
    db.flush()
    _assembly_fill(db, user, r)
    audit.log(db, user, "lube_record_accept", "lube_record", r.id, number=r.number, result=r.result)
    return r


def reopen(db: Session, user: User, r: LubeRecord, reason: str) -> LubeRecord:
    _check_editor(user)
    if r.status != "accepted":
        fail(409, "只有已接受的紀錄可以重新開啟")
    reason = str(reason or "").strip()
    if not reason:
        fail(422, "請填寫重新開啟的原因")
    r.status, r.result, r.accepted_by_id, r.accepted_at = "open", "", None, None
    db.flush()
    _assembly_fill(db, user, r, clear=True)
    audit.log(db, user, "lube_record_reopen", "lube_record", r.id, number=r.number, reason=reason)
    return r


def cancel(db: Session, user: User, r: LubeRecord, reason: str) -> LubeRecord:
    _check_editor(user)
    if r.status != "open":
        fail(409, "只有填寫中的紀錄可以作廢")
    reason = str(reason or "").strip()
    if not reason:
        fail(422, "請填寫作廢原因")
    r.status, r.cancel_reason = "cancelled", reason[:2000]
    db.flush()
    audit.log(db, user, "lube_record_cancel", "lube_record", r.id, number=r.number, reason=reason)
    return r


def for_assembly(db: Session, user: User, a: AssemblyRecord, seq: int, key: str) -> LubeRecord:
    from app.services import assembly

    step = assembly._step(a, seq)
    c = next((c for c in step["checks"] if c["key"] == key), None)
    if not c:
        fail(404, "找不到這個檢查項")
    if c["kind"] != "lube":
        fail(422, "這個檢查項不是潤滑加注")
    exist = db.scalar(select(LubeRecord).where(LubeRecord.assembly_record_id == a.id, LubeRecord.assembly_step_seq == seq,
                                               LubeRecord.assembly_check_key == key, LubeRecord.status != "cancelled"))
    if exist:
        return exist
    assembly._check_open(a)
    return create(db, user, load_machine(db, a.machine_id), "assembly", (a.id, seq, key))


def for_service(db: Session, user: User, o: ServiceOrder) -> LubeRecord:
    exist = db.scalar(select(LubeRecord).where(LubeRecord.service_order_id == o.id, LubeRecord.status != "cancelled"))
    if exist:
        return exist
    if o.status in ("done", "cancelled"):
        fail(409, "工單已結案或取消，不能建立潤滑回廠檢查")
    return create(db, user, o.machine, "service", service_order_id=o.id)


def current_fill(db: Session, m: Machine) -> LubeRecord | None:
    return db.scalar(select(LubeRecord).where(LubeRecord.machine_id == m.id, LubeRecord.status == "accepted",
                                              LubeRecord.kind.in_(("assembly", "ship")))
                     .order_by(LubeRecord.accepted_at.desc(), LubeRecord.id.desc()).limit(1))


def ship_section(db: Session, m: Machine) -> dict:
    """出貨文件包的「潤滑加注紀錄與保養表」：機種有潤滑點時必須有已接受的組裝或出貨加注紀錄。"""
    s = get_spec(db, m.model_document_id)
    r = current_fill(db, m)
    if r:
        return {"status": "ok", "note": f"{r.number} {RESULTS.get(r.result, '')}", "record_id": r.id}
    if not s or not s.points:
        return {"status": "warn", "note": "機種沒有設定潤滑點", "record_id": None}
    pending = db.scalar(select(LubeRecord).where(LubeRecord.machine_id == m.id, LubeRecord.status == "open",
                                                 LubeRecord.kind.in_(("assembly", "ship"))).order_by(LubeRecord.id.desc()).limit(1))
    if pending:
        return {"status": "incomplete", "note": f"{pending.number} {STATUS['open']}", "record_id": pending.id}
    return {"status": "incomplete", "note": "還沒有出貨加注紀錄", "record_id": None}


# ---------------------------------------------------------------- 換油到期


def _accepted(db: Session, mid: int) -> list[LubeRecord]:
    return db.scalars(select(LubeRecord).where(LubeRecord.machine_id == mid, LubeRecord.status == "accepted")
                      .options(*_options()).order_by(LubeRecord.done_on, LubeRecord.id)).all()


def _readings(m: Machine, recs: list[LubeRecord]) -> list[tuple[date, float]]:
    pts: dict[date, float] = {}
    if m.shipped_on:
        pts[m.shipped_on] = 0.0
    for r in recs:
        if r.run_hours is not None and r.done_on:
            pts[r.done_on] = max(pts.get(r.done_on, 0.0), r.run_hours)
    return sorted(pts.items())


def hour_rate(readings: list[tuple[date, float]], hpd: float) -> float:
    """每日運轉時數：最近兩次讀值的平均，沒有兩次讀值時用機種的每日運轉時數。"""
    if len(readings) >= 2:
        (d1, h1), (d2, h2) = readings[-2], readings[-1]
        days = (d2 - d1).days
        if days > 0 and h2 >= h1:
            return (h2 - h1) / days
    return hpd


def due(db: Session, m: Machine, on: date | None = None, spec: LubeSpec | None = None, recs: list[LubeRecord] | None = None) -> list[dict]:
    """逐潤滑點計算下次換油：時間（基準日＋月數）與運轉時數（基準時數＋週期或首次換油時數）擇先到。"""
    on = on or today()
    s = spec or get_spec(db, m.model_document_id)
    if not s or not s.points:
        return []
    recs = recs if recs is not None else _accepted(db, m.id)
    om = _oil_map(db)
    rd = _readings(m, recs)
    rate = hour_rate(rd, s.hours_per_day or 16.0)
    last_d, last_h = rd[-1] if rd else (None, None)
    est_now = last_h + rate * (on - last_d).days if last_d else None
    out = []
    for p in s.points:
        base_d, base_h, changed, last_rec = None, None, False, None
        for r in recs:
            x = _item(r, p["key"])
            if x and x.action in ("filled", "changed"):
                d0 = r.done_on or (r.accepted_at.date() if r.accepted_at else None)
                if r.kind in ("assembly", "ship") and m.shipped_on and d0 and d0 < m.shipped_on:
                    d0 = m.shipped_on  # 出廠前加的油從出貨日開始算
                base_d, last_rec = d0, r.number
                base_h = r.run_hours if r.run_hours is not None else (0.0 if r.kind in ("assembly", "ship") else None)
                changed = changed or x.action == "changed"
        oil = om.get(p.get("oil_id"))
        row = {"key": p["key"], "name": p["name"], "part": p["part"], "part_label": PARTS.get(p["part"], ""),
               "oil": oil_label(oil), "qty": p["qty"], "unit": p["unit"], "months": p.get("months"), "hours": p.get("hours"),
               "base_date": None, "base_hours": None, "base_record": last_rec, "due_date": None, "due_hours": None,
               "by": None, "est_hours": _r(est_now, 0), "state": "none", "days": None}
        if m.status != "shipped" or not m.shipped_on:
            out.append(row)
            continue
        if base_d is None:
            base_d, base_h = m.shipped_on, 0.0
        if base_h is None:
            base_h = round(last_h + rate * (base_d - last_d).days, 1) if last_d else 0.0
        row["base_date"], row["base_hours"] = base_d.isoformat(), _r(base_h, 0)
        cands = []
        if p.get("months"):
            cands.append((_add_months(base_d, int(p["months"])), "time"))
        interval = p.get("break_in") if (not changed and p.get("break_in")) else p.get("hours")
        if interval:
            dh = base_h + interval
            row["due_hours"] = _r(dh, 0)
            row["first_change"] = bool(not changed and p.get("break_in"))
            if rate > EPS and last_d:
                cands.append((last_d + timedelta(days=math.ceil(max(dh - last_h, 0) / rate)), "hours"))
        if not cands:
            out.append(row)
            continue
        d_due, by = min(cands)
        days = (d_due - on).days
        row.update({"due_date": d_due.isoformat(), "by": by, "days": days,
                    "state": "overdue" if days <= 0 else ("due_soon" if days <= SOON_DAYS else "ok")})
        out.append(row)
    return out


def due_all(db: Session, on: date | None = None, state: str = "") -> list[dict]:
    on = on or today()
    specs = {s.model_document_id: s for s in db.scalars(select(LubeSpec)).all()}
    ms = db.scalars(select(Machine).where(Machine.status == "shipped", Machine.model_document_id.in_(list(specs) or [-1]))
                    .order_by(Machine.serial)).all()
    rows = []
    for m in ms:
        for d in due(db, m, on, specs[m.model_document_id]):
            if d["due_date"] and (not state or d["state"] == state):
                rows.append({**d, "machine": {"id": m.id, "serial": m.serial, "customer": m.customer or ""}})
    rows.sort(key=lambda x: x["due_date"])
    return rows


def due_xlsx(db: Session) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "換油到期"
    ws.append(["機台", "客戶", "潤滑點", "油品", "加注量", "基準日", "基準時數", "預估目前時數", "到期日", "到期時數", "依", "狀態"])
    for d in due_all(db):
        ws.append([d["machine"]["serial"], d["machine"]["customer"], d["name"], d["oil"], f"{_g(d['qty'])} {d['unit']}", d["base_date"],
                   d["base_hours"], d["est_hours"], d["due_date"], d["due_hours"], "時間" if d["by"] == "time" else "運轉時數",
                   DUE_STATE[d["state"]]])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _engineers(db: Session) -> list[User]:
    return db.scalars(select(User).where(User.role.in_((Role.engineer, Role.admin)), User.is_active.is_(True))).all()


def send_reminders(db: Session, now: date | None = None) -> dict:
    """已出貨機台的潤滑點快到期或逾期時，通知工程師（每個到期日只通知一次）。"""
    from app.services.notify import notify

    now = now or today()
    row = db.get(SystemSetting, NOTIFIED_KEY)
    done = set((row.value or {}).get("keys", [])) if row else set()
    users = None
    n = 0
    by_machine: dict[int, list[dict]] = {}
    for d in due_all(db, now):
        if d["state"] not in ("due_soon", "overdue"):
            continue
        k = f"{d['machine']['id']}:{d['key']}:{d['due_date']}"
        if k in done:
            continue
        done.add(k)
        by_machine.setdefault(d["machine"]["id"], []).append(d)
    for mid, ds in by_machine.items():
        users = users if users is not None else _engineers(db)
        serial = ds[0]["machine"]["serial"]
        body = "；".join(f"{d['name']}（{d['oil']}）{DUE_STATE[d['state']]} {d['due_date']}" for d in ds)
        notify(db, users, f"換油到期：{serial}", body, f"/machines/{mid}")
        n += len(ds)
    if by_machine:
        if row:
            row.value = {"keys": sorted(done)[-5000:]}
        else:
            db.add(SystemSetting(key=NOTIFIED_KEY, value={"keys": sorted(done)}))
        db.flush()
    return {"lube_due": n}


def maintenance_order(db: Session, user: User, m: Machine) -> ServiceOrder:
    """把快到期或逾期的潤滑點開成保養工單。"""
    from app.services import service

    ds = [d for d in due(db, m) if d["state"] in ("due_soon", "overdue")]
    if not ds:
        fail(422, "這台機台沒有快到期或逾期的潤滑點")
    problem = "換油保養：" + "；".join(f"{d['name']} {d['oil']} {_g(d['qty'])} {d['unit']}（到期 {d['due_date']}）" for d in ds)
    o = service.create(db, user, m, {"type": "maintenance", "problem": problem})
    audit.log(db, user, "lube_maintenance_order", "machine", m.id, order=o.number, points=[d["key"] for d in ds])
    return o


# ---------------------------------------------------------------- 輸出


def item_out(r: LubeRecord, p: dict) -> dict:
    from app.services.assembly import image_url

    x = _item(r, p["key"])
    return {"point": p, "part_label": PARTS.get(p["part"], ""), "method_label": METHODS.get(p["method"], ""),
            "action": x.action if x else _default_action(r.kind), "action_label": ACTIONS[x.action] if x else "",
            "oil_id": x.oil_id if x else None, "oil": oil_label(x.oil) if x and x.oil else "", "lot": x.lot if x else "",
            "qty": x.qty if x else None, "data": x.data if x else None, "results": x.results if x else None,
            "judge": x.judge if x else "", "judge_label": JUDGE.get(x.judge, "") if x else "", "note": x.note if x else "",
            "photo_url": image_url(x.photo_key) if x and x.photo_key else None,
            "by": x.by.display_name if x and x.by else None, "at": x.at.isoformat() if x and x.at else None}


def brief(r: LubeRecord) -> dict:
    m = r.machine
    j, _ = overall(r)
    return {
        "id": r.id, "number": r.number, "kind": r.kind, "kind_label": KIND[r.kind], "status": r.status, "status_label": STATUS[r.status],
        "result": r.result, "result_label": RESULTS.get(r.result, ""),
        "machine": {"id": m.id, "serial": m.serial, "customer": m.customer or ""}, "model_document_id": r.model_document_id,
        "judge": j, "judge_label": JUDGE[j], "summary": summary_text(r), "run_hours": r.run_hours,
        "done_on": r.done_on.isoformat() if r.done_on else None,
        "measured": len(r.items), "points": len(r.spec_snapshot.get("points") or []),
        "assembly_record_id": r.assembly_record_id, "service_order_id": r.service_order_id,
        "created_by": r.created_by.display_name if r.created_by else None, "created_at": r.created_at.isoformat() if r.created_at else None,
        "accepted_at": r.accepted_at.isoformat() if r.accepted_at else None,
    }


def compare(db: Session, r: LubeRecord) -> list[dict]:
    """回廠檢查：同一潤滑點和上一次有檢查值的紀錄比較黏度與清淨度。"""
    prev = [x for x in _accepted(db, r.machine_id) if x.id != r.id and (x.done_on or date.min) <= (r.done_on or date.max)]
    out = []
    for p in r.spec_snapshot.get("points") or []:
        now = _item(r, p["key"])
        last = None
        for pr in reversed(prev):
            x = _item(pr, p["key"])
            if x and (x.data or {}):
                last = (pr, x)
                break
        nd, ld = (now.data if now else None) or {}, (last[1].data if last else None) or {}
        out.append({"key": p["key"], "name": p["name"], "prev_number": last[0].number if last else None,
                    "prev_hours": last[0].run_hours if last else None, "prev_nu40": ld.get("nu40"), "nu40": nd.get("nu40"),
                    "ref_nu40": (p.get("oil") or {}).get("nu40"), "prev_iso": ld.get("iso"), "iso": nd.get("iso"),
                    "leak": nd.get("leak")})
    return out


def view(db: Session, r: LubeRecord, user: User | None = None) -> dict:
    from app.services import ship_docs

    a = db.get(AssemblyRecord, r.assembly_record_id) if r.assembly_record_id else None
    so = r.service_order
    editor = bool(user and user.role in (Role.admin, Role.engineer))
    _, missing = overall(r)
    return {
        **brief(r),
        "spec": r.spec_snapshot,
        "items": [item_out(r, p) for p in r.spec_snapshot.get("points") or []],
        "missing": missing,
        "deviation_note": r.deviation_note, "note": r.note, "cancel_reason": r.cancel_reason,
        "accepted_by": r.accepted_by.display_name if r.accepted_by else None,
        "assembly": {"id": a.id, "number": a.number, "step_seq": r.assembly_step_seq} if a else None,
        "service_order": {"id": so.id, "number": so.number} if so else None,
        "compare": compare(db, r) if r.kind == "service" else [],
        "oils": oils(db, active_only=True),
        "can_edit": editor and r.status == "open",
        "can_reopen": editor and r.status == "accepted",
        "can_approve": bool(user and ship_docs.can_approve(db, user)),
    }


def machine_view(db: Session, m: Machine) -> dict:
    s = get_spec(db, m.model_document_id)
    return {"items": search(db, machine_id=m.id), "has_spec": s is not None, "model_document_id": m.model_document_id,
            "due": due(db, m, spec=s) if s else [], "shipped": m.status == "shipped"}


def search(db: Session, status: str = "", model_id: int | None = None, machine_id: int | None = None, kind: str = "") -> list[dict]:
    q = select(LubeRecord).options(*_options()).order_by(LubeRecord.id.desc()).limit(500)
    if status:
        q = q.where(LubeRecord.status == status)
    if model_id:
        q = q.where(LubeRecord.model_document_id == model_id)
    if machine_id:
        q = q.where(LubeRecord.machine_id == machine_id)
    if kind:
        q = q.where(LubeRecord.kind == kind)
    return [brief(r) for r in db.scalars(q).all()]


def stats(db: Session, model_id: int) -> dict:
    rs = db.scalars(select(LubeRecord).where(LubeRecord.model_document_id == model_id, LubeRecord.status == "accepted")
                    .options(*_options()).order_by(LubeRecord.done_on, LubeRecord.id)).all()
    s = get_spec(db, model_id)
    per = []
    for p in (s.points if s else []) or []:
        visc, iso_hi, leaks, fails, n, intervals = [], [], 0, 0, 0, []
        last_change: dict[int, float] = {}
        for r in rs:
            x = _item(r, p["key"])
            if not x:
                continue
            res = x.results or {}
            if r.kind == "service":
                n += 1
                if x.judge == "fail":
                    fails += 1
            if (res.get("viscosity") or {}).get("change") is not None:
                visc.append(res["viscosity"]["change"])
            if (x.data or {}).get("iso"):
                iso_hi.append(parse_iso(x.data["iso"])[-2] if len(parse_iso(x.data["iso"])) >= 2 else parse_iso(x.data["iso"])[0])
            if (x.data or {}).get("leak"):
                leaks += 1
            if x.action in ("filled", "changed") and r.run_hours is not None:
                if x.action == "changed" and r.machine_id in last_change:
                    intervals.append(r.run_hours - last_change[r.machine_id])
                last_change[r.machine_id] = r.run_hours
            elif x.action == "filled" and r.kind in ("assembly", "ship"):
                last_change[r.machine_id] = 0.0
        per.append({"key": p["key"], "name": p["name"], "part_label": PARTS.get(p["part"], ""), "count": n, "fail": fails,
                    "fail_rate": _r(fails / n, 3) if n else None, "viscosity_change": visc, "iso6": iso_hi, "leaks": leaks,
                    "intervals": intervals, "hours": p.get("hours")})
    return {"count": len(rs), "service": sum(1 for r in rs if r.kind == "service"), "change": sum(1 for r in rs if r.kind == "change"),
            "deviation": sum(1 for r in rs if r.result == "deviation"), "points": per}


def export_xlsx(db: Session, r: LubeRecord) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "潤滑紀錄"
    m = r.machine
    for k, v in (("單號", r.number), ("機台序號", m.serial), ("種類", KIND[r.kind]), ("日期", r.done_on.isoformat() if r.done_on else ""),
                 ("運轉時數", r.run_hours), ("狀態", STATUS[r.status]), ("判定", RESULTS.get(r.result, "")), ("特採說明", r.deviation_note)):
        ws.append([k, v])
    ws.append([])
    ws.append(["潤滑點", "部位", "動作", "油品", "批號", "量", "單位", "顏色", "油位", "清淨度", "金屬粉", "黏度（40 °C）", "黏度變化 %",
               "漏油", "漏油位置", "油封", "判定", "備註"])
    for c in ws[ws.max_row]:
        c.font = Font(bold=True)
    for p in r.spec_snapshot.get("points") or []:
        x = _item(r, p["key"])
        d, res = (x.data if x else None) or {}, (x.results if x else None) or {}
        ws.append([p["name"], PARTS.get(p["part"], ""), ACTIONS.get(x.action, "") if x else "未填", oil_label(x.oil) if x and x.oil else "",
                   x.lot if x else "", x.qty if x else None, p["unit"], COLORS.get(d.get("color"), ""), LEVELS.get(d.get("level"), ""),
                   d.get("iso", ""), METAL.get(d.get("metal"), ""), d.get("nu40"), (res.get("viscosity") or {}).get("change"),
                   ("是" if d["leak"] else "否") if "leak" in d else "", d.get("leak_where", ""), d.get("seal", ""),
                   JUDGE.get(x.judge, "") if x else "", x.note if x else ""])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def stats_xlsx(db: Session, model_id: int) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "潤滑統計"
    ws.append(["單號", "機台", "種類", "日期", "運轉時數", "潤滑點", "動作", "油品", "量", "清淨度", "黏度變化 %", "漏油", "判定"])
    rs = db.scalars(select(LubeRecord).where(LubeRecord.model_document_id == model_id, LubeRecord.status == "accepted")
                    .options(*_options()).order_by(LubeRecord.id)).all()
    for r in rs:
        for p in r.spec_snapshot.get("points") or []:
            x = _item(r, p["key"])
            if not x:
                continue
            d = x.data or {}
            ws.append([r.number, r.machine.serial, KIND[r.kind], r.done_on.isoformat() if r.done_on else "", r.run_hours, p["name"],
                       ACTIONS[x.action], x.oil.code if x.oil else "", x.qty, d.get("iso", ""),
                       ((x.results or {}).get("viscosity") or {}).get("change"), ("是" if d["leak"] else "否") if "leak" in d else "",
                       JUDGE.get(x.judge, "")])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _pdf_base(db: Session, m: Machine, title: str):
    from app.services import ship_docs, transmittals, watermark

    tr = i18n.Translator(db, ship_docs.machine_lang(m), bool(m.doc_bilingual))
    st = ship_docs._styles()
    company = transmittals._company(db)
    font = watermark._font_name(watermark.font_path())
    buf, doc = ship_docs._doc(f"{m.serial} {tr.label(title)}", company)
    return tr.label, st, company, font, buf, doc


def _build(doc, story, font: str, footer: str, draft: bool, L) -> None:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm

    A4W, A4H = A4

    def on_page(c, d):
        c.saveState()
        c.setFont(font, 7.5)
        c.setFillColor(colors.HexColor("#666666"))
        c.drawString(14 * mm, 7 * mm, footer)
        c.drawRightString(A4W - 14 * mm, 7 * mm, f"{d.page}")
        if draft:
            c.setFont(font, 80)
            c.setFillColor(colors.Color(0.85, 0.2, 0.2, alpha=0.12))
            c.translate(A4W / 2, A4H / 2)
            c.rotate(40)
            c.drawCentredString(0, 0, L("草稿"))
        c.restoreState()

    doc.build(story, onFirstPage=on_page, onLaterPages=on_page)


def report_pdf(db: Session, r: LubeRecord) -> bytes:
    from reportlab.lib.units import mm
    from reportlab.platypus import Spacer

    from app.services import ship_docs

    m = r.machine
    L, st, company, font, buf, doc = _pdf_base(db, m, "潤滑加注紀錄")
    title = L("潤滑加注紀錄") if r.kind in ("assembly", "ship", "change") else L("潤滑回廠檢查紀錄")
    story = [ship_docs._p(company, st["center"])] if company else []
    story += [ship_docs._p(title, st["title"]), Spacer(1, 3 * mm)]
    head = [[L("機台序號"), m.serial, L("紀錄單號"), r.number],
            [L("種類"), L(KIND[r.kind]), L("日期"), r.done_on.isoformat() if r.done_on else ""],
            [L("運轉時數"), "" if r.run_hours is None else f"{_g(r.run_hours)} h", L("狀態"),
             L(STATUS[r.status]) + (f"（{L(RESULTS[r.result])}）" if r.result else "")]]
    story += [ship_docs._table(head, [34, 56, 34, 58], st, header=False), Spacer(1, 3 * mm)]
    if r.kind == "service":
        rows = [[L("潤滑點"), L("外觀與油位"), L("清淨度"), L("黏度變化"), L("漏油"), L("判定")]]
        for p in r.spec_snapshot.get("points") or []:
            x = _item(r, p["key"])
            d, res = (x.data if x else None) or {}, (x.results if x else None) or {}
            ap = "／".join(L(v) for v in (COLORS.get(d.get("color"), ""), LEVELS.get(d.get("level"), "")) if v)
            vc = (res.get("viscosity") or {}).get("change")
            lk = (L("是") + (f"：{d.get('leak_where')}" if d.get("leak_where") else "") + (f"（{d['seal']}）" if d.get("seal") else "")) \
                if d.get("leak") else (L("否") if "leak" in d else "")
            rows.append([p["name"], ap, d.get("iso", ""), "" if vc is None else f"{vc:+g} %", lk, L(JUDGE.get(x.judge, "")) if x else "—"])
        story += [ship_docs._table(rows, [36, 30, 24, 24, 46, 22], st)]
    else:
        rows = [[L("潤滑點"), L("部位"), L("油品"), L("批號"), L("加注量"), L("判定")]]
        for p in r.spec_snapshot.get("points") or []:
            x = _item(r, p["key"])
            rows.append([p["name"], L(PARTS.get(p["part"], "")), oil_label(x.oil) if x and x.oil else "", x.lot if x else "",
                         f"{_g(x.qty)} {p['unit']}" if x and x.qty is not None else "", L(JUDGE.get(x.judge, "")) if x else "—"])
        story += [ship_docs._table(rows, [32, 22, 52, 28, 24, 24], st)]
    if r.deviation_note:
        story += [Spacer(1, 2 * mm), ship_docs._p(f"{L('特採說明')}：{r.deviation_note}", st["small"])]
    sign = [[L("填寫"), L("接受")],
            [f"{r.created_by.display_name if r.created_by else ''}  {ship_docs._local(r.created_at)}",
             f"{r.accepted_by.display_name if r.accepted_by else ''}  {ship_docs._local(r.accepted_at)}"]]
    story += [Spacer(1, 6 * mm), ship_docs._table(sign, [91, 91], st)]
    _build(doc, story, font, f"{m.serial}  {r.number}", r.status != "accepted", L)
    return buf.getvalue()


def _brand(o: LubeOil) -> str:
    return o.code + (f" {o.maker} {o.model}".rstrip() if o.maker else "")


def chart_pdf(db: Session, m: Machine) -> bytes:
    """給客戶的潤滑保養表：各潤滑點的油品與替代品、加注量與方式、換油週期，以及下次換油。"""
    from reportlab.lib.units import mm
    from reportlab.platypus import Spacer

    from app.services import ship_docs

    s = get_spec(db, m.model_document_id)
    if not s or not s.points:
        fail(422, "這個機種還沒有設定潤滑點")
    om = _oil_map(db)
    L, st, company, font, buf, doc = _pdf_base(db, m, "潤滑保養表")
    story = [ship_docs._p(company, st["center"])] if company else []
    story += [ship_docs._p(L("潤滑保養表"), st["title"]), Spacer(1, 3 * mm)]
    head = [[L("機台序號"), m.serial, L("出貨日期"), m.shipped_on.isoformat() if m.shipped_on else ""],
            [L("客戶"), m.customer or "", L("每日運轉時數"), f"{_g(s.hours_per_day)} h"]]
    story += [ship_docs._table(head, [34, 56, 34, 58], st, header=False), Spacer(1, 3 * mm)]
    rows = [[L("潤滑點"), L("油品"), L("替代品"), L("加注量"), L("加注方式"), L("換油週期")]]
    for p in s.points:
        o = om.get(p["oil_id"])
        alts = "、".join(_brand(om[a]) for a in (o.alternates or []) if a in om) if o else ""
        cyc = []
        if p.get("months"):
            cyc.append(f"{p['months']} {L('個月')}")
        if p.get("hours"):
            cyc.append(f"{_g(p['hours'])} h")
        period = (" " + L("或") + " ").join(cyc) + (f"\n{L('首次')} {_g(p['break_in'])} h" if p.get("break_in") else "")
        oil_txt = oil_label(o) + (f"\n{o.maker} {o.model}".rstrip() if o and o.maker else "")
        part = L(PARTS.get(p["part"], ""))
        rows.append([L(p["name"]) + (f"\n{part}" if part and part != L(p["name"]) else ""), oil_txt, alts, f"{_g(p['qty'])} {p['unit']}",
                     L(METHODS.get(p["method"], "")) + (f"\n{p['level']}" if p.get("level") else ""), period])
    story += [ship_docs._table(rows, [30, 46, 34, 18, 26, 28], st)]
    ds = due(db, m, spec=s)
    if any(d["due_date"] for d in ds):
        nrows = [[L("潤滑點"), L("下次換油日期"), L("下次換油時數")]]
        for d in ds:
            nrows.append([d["name"], d["due_date"] or "", "" if d["due_hours"] is None else f"{_g(d['due_hours'])} h"])
        story += [Spacer(1, 4 * mm), ship_docs._p(L("下次換油") + "（" + L("時間與運轉時數擇先到") + "）", st["small"]),
                  ship_docs._table(nrows, [60, 60, 62], st)]
    story += [Spacer(1, 3 * mm), ship_docs._p(L("換油週期以時間與運轉時數先到者為準；請使用指定油品或替代品，不同油品不可混用。"), st["small"])]
    _build(doc, story, font, m.serial, False, L)
    return buf.getvalue()

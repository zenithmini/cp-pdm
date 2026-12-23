"""夾緊與剎車扭矩測試紀錄（P100）。

- 機種一份夾緊器規格，可設多組夾緊器（液壓夾緊、氣壓夾緊、彈簧夾緊油壓釋放、電磁剎車），
  每組有設計夾緊扭矩、額定供給壓力、量錶半徑 r 與滑動門檻，以及各量測項目的容許值（可設選填）
- 機台的測試單（組裝、出貨或回廠複測），每組夾緊器一筆量測：
  - 保持扭矩：多點「扭矩－角位移」（量錶 µm 換算角秒：θ″＝δ ÷ r × 206265），
    角位移第一次超過滑動門檻時用前後兩點內插出滑動扭矩；加載到最後都沒滑動記為「≥ 最大加載扭矩」；
    安全係數＝滑動扭矩 ÷ 設計扭矩；門檻內的點用最小平方算夾緊剛性（N·m/arcmin）
  - 夾緊時的角度偏移（各位置夾緊前後的讀值差，取最大）
  - 夾緊／釋放動作時間（各 n 次，平均、最大、全距）
  - 壓力與洩漏（供給壓力、保壓起始與結束壓力 → 壓降與每分鐘壓降）
  - 耐久動作（選填：動作次數、動作後保持扭矩衰退）
- 組裝紀錄（P75）的「夾緊測試」檢查項：測試單接受後自動填入；出貨文件包有「夾緊與剎車測試報告」區段；
  服務工單（P77）可建立回廠複測並對照出廠的保持扭矩
"""

from __future__ import annotations

import io
import math
import re

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    AssemblyRecord,
    CalcRun,
    ClampSpec,
    ClampTest,
    ClampTestItem,
    Document,
    Machine,
    Role,
    ServiceOrder,
    User,
    utcnow,
)
from app.services import audit, i18n
from app.services.versioning import VersioningError

RAD2SEC = 206264.806
STATUS = {"open": "測試中", "accepted": "已接受", "cancelled": "已作廢"}
KIND = {"assembly": "組裝", "ship": "出貨", "service": "回廠複測"}
JUDGE = {"pass": "合格", "fail": "不合格", "incomplete": "未完成"}
RESULTS = {"pass": "合格", "deviation": "特採"}
TYPES = {"hydraulic": "液壓夾緊", "pneumatic": "氣壓夾緊", "spring": "彈簧夾緊（油壓釋放）", "electromagnetic": "電磁剎車"}
ITEMS = {
    "holding": "保持扭矩",
    "shift": "夾緊角度偏移",
    "timing": "夾緊／釋放動作時間",
    "leak": "壓力與洩漏",
    "cycles": "耐久動作",
}
# 每個項目可以設定的容許值：key → (中文, 單位)
LIMIT_KEYS = {
    "holding": {"min": ("保持扭矩下限", "N·m"), "sf_min": ("安全係數下限", ""), "threshold": ("滑動門檻", "″")},
    "shift": {"max": ("角度偏移上限", "″")},
    "timing": {"clamp_max": ("夾緊時間上限", "ms"), "release_max": ("釋放時間上限", "ms"), "count": ("量測次數", "次")},
    "leak": {"hold_min": ("保壓時間", "min"), "drop_max": ("壓降上限", "MPa"), "p_min": ("供給壓力下限", "MPa"),
             "p_max": ("供給壓力上限", "MPa")},
    "cycles": {"count_min": ("動作次數下限", "次"), "decay_max": ("保持扭矩衰退上限", "%")},
}
DEFAULT_LIMITS = {
    "holding": {"enabled": True, "required": True, "min": None, "sf_min": 1.0, "threshold": 10.0},
    "shift": {"enabled": True, "required": False, "max": 5.0},
    "timing": {"enabled": True, "required": False, "clamp_max": 500.0, "release_max": 500.0, "count": 5},
    "leak": {"enabled": True, "required": False, "hold_min": 5.0, "drop_max": 0.3, "p_min": None, "p_max": None},
    "cycles": {"enabled": False, "required": False, "count_min": 1000, "decay_max": 10.0},
}
FLUID = ("hydraulic", "pneumatic", "spring")
EPS = 1e-9


def fail(status: int, message: str):
    raise VersioningError(status, message)


def _num(v, label: str) -> float | None:
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    try:
        x = float(str(v).strip().replace("，", "").replace(",", "")) if isinstance(v, str) else float(v)
    except (TypeError, ValueError):
        fail(422, f"{label}要是數字")
    if not math.isfinite(x):
        fail(422, f"{label}要是數字")
    return x


def _check_editor(user: User) -> None:
    if user.role not in (Role.admin, Role.engineer):
        fail(403, "只有工程師與管理員可以處理夾緊測試")


def _r(x: float | None, d: int = 3) -> float | None:
    return None if x is None else round(float(x), d)


def _g(x: float) -> str:
    return f"{x:g}"


# ---------------------------------------------------------------- 規格


def default_clamper(key: str = "c1", name: str = "C 軸夾緊", axis: str = "C", typ: str = "hydraulic") -> dict:
    lim = {k: dict(v) for k, v in DEFAULT_LIMITS.items()}
    if typ not in FLUID:
        lim["leak"]["enabled"] = False
    return {"key": key, "name": name, "axis": axis, "type": typ, "design_torque": 500.0, "pressure": 3.5 if typ != "pneumatic" else 0.5,
            "indicator_r": 100.0, "calc": None, "items": lim}


def clean_clamper(raw: dict, n: int) -> dict:
    raw = raw or {}
    name = str(raw.get("name") or "").strip()[:60]
    if not name:
        fail(422, f"第 {n} 組夾緊器要有名稱")
    key = str(raw.get("key") or "").strip()[:40] or f"c{n}"
    if not re.fullmatch(r"[A-Za-z0-9_-]+", key):
        fail(422, f"夾緊器「{name}」的代號只能用英數字")
    typ = str(raw.get("type") or "hydraulic")
    if typ not in TYPES:
        fail(422, f"夾緊器「{name}」的種類不對")
    dt = _num(raw.get("design_torque"), f"「{name}」的設計夾緊扭矩")
    if dt is not None and dt <= 0:
        fail(422, f"「{name}」的設計夾緊扭矩要大於 0")
    pr = _num(raw.get("pressure"), f"「{name}」的額定供給壓力")
    ir = _num(raw.get("indicator_r", 100), f"「{name}」的量錶半徑")
    if ir is None or ir <= 0:
        fail(422, f"「{name}」的量錶半徑要大於 0")
    src = raw.get("items") or {}
    items = {}
    for k, label in ITEMS.items():
        s = src.get(k) if k in src else DEFAULT_LIMITS[k]
        s = s or {}
        it = {"enabled": bool(s.get("enabled", DEFAULT_LIMITS[k]["enabled"])), "required": bool(s.get("required", False))}
        for lk, (ll, _u) in LIMIT_KEYS[k].items():
            v = _num(s.get(lk, DEFAULT_LIMITS[k].get(lk)), f"「{name}」的{ll}")
            if v is not None and v < 0:
                fail(422, f"「{name}」的{ll}不能是負的")
            it[lk] = v
        if not it["enabled"]:
            it["required"] = False
        items[k] = it
    h = items["holding"]
    if not h["threshold"]:
        h["threshold"] = 10.0
    if h["enabled"] and h["min"] is None and dt is None:
        fail(422, f"「{name}」的保持扭矩要有下限或設計夾緊扭矩")
    t = items["timing"]
    t["count"] = int(t["count"] or 5)
    if not 1 <= t["count"] <= 20:
        fail(422, f"「{name}」的動作時間量測次數要在 1～20 之間")
    lk_ = items["leak"]
    if lk_["enabled"] and typ == "electromagnetic":
        fail(422, f"電磁剎車「{name}」沒有壓力洩漏項目")
    if lk_["p_min"] is not None and lk_["p_max"] is not None and lk_["p_min"] > lk_["p_max"]:
        fail(422, f"「{name}」的供給壓力下限不能大於上限")
    if not any(it["enabled"] for it in items.values()):
        fail(422, f"「{name}」至少要量一個項目")
    calc = raw.get("calc") if isinstance(raw.get("calc"), dict) else None
    return {"key": key, "name": name, "axis": str(raw.get("axis") or "").strip()[:8], "type": typ, "design_torque": dt,
            "pressure": pr, "indicator_r": ir, "calc": {"id": calc.get("id"), "number": calc.get("number")} if calc else None,
            "items": items}


def clean_clampers(rows: list | None) -> list[dict]:
    rows = rows or []
    if not rows:
        fail(422, "至少要有一組夾緊器")
    if len(rows) > 12:
        fail(422, "夾緊器最多 12 組")
    out = [clean_clamper(x, i) for i, x in enumerate(rows, 1)]
    keys = [c["key"] for c in out]
    if len(set(keys)) != len(keys):
        fail(422, "夾緊器代號不能重複")
    return out


def load_model(db: Session, model_id: int) -> Document:
    d = db.get(Document, model_id)
    if not d:
        fail(404, "找不到機種文件")
    return d


def get_spec(db: Session, model_id: int) -> ClampSpec | None:
    return db.scalar(select(ClampSpec).where(ClampSpec.model_document_id == model_id))


def defaults() -> dict:
    return {"clampers": [default_clamper()], "note": ""}


def spec_data(s: ClampSpec | None) -> dict | None:
    if not s:
        return None
    return {"clampers": list(s.clampers or []), "note": s.note, "rev": s.rev}


def spec_out(model: Document, s: ClampSpec | None) -> dict:
    return {
        "model": {"id": model.id, "doc_number": model.doc_number, "title": model.title},
        "spec": spec_data(s),
        "updated_by": s.updated_by.display_name if s and s.updated_by else None,
        "updated_at": s.updated_at.isoformat() if s and s.updated_at else None,
    }


def save_spec(db: Session, user: User, model: Document, data: dict) -> ClampSpec:
    _check_editor(user)
    cl = clean_clampers(data.get("clampers"))
    s = get_spec(db, model.id)
    if not s:
        s = ClampSpec(model_document_id=model.id, rev=1)
        db.add(s)
    else:
        s.rev = (s.rev or 1) + 1
    s.clampers = cl
    s.note = str(data.get("note") or "").strip()[:2000]
    s.updated_by_id = user.id
    s.updated_at = utcnow()
    db.flush()
    audit.log(db, user, "clamp_spec_save", "document", model.id, rev=s.rev, clampers=len(cl))
    return s


CALC_TOOLS = ("clamp", "clamp_cylinder")


def calc_runs(db: Session, model_id: int) -> list[dict]:
    """可帶入設計夾緊扭矩的計算（P55 夾緊、P59 夾緊油壓缸）。"""
    rs = db.scalars(select(CalcRun).where(CalcRun.tool.in_(CALC_TOOLS), CalcRun.document_id == model_id)
                    .order_by(CalcRun.id.desc()).limit(20)).all()
    return [{"id": r.id, "number": r.number, "title": r.title, "tool": r.tool, "torque": _calc_torque(r)} for r in rs]


def _calc_torque(r: CalcRun) -> float | None:
    v = next((o.get("value") for o in r.outputs or [] if isinstance(o, dict) and o.get("key") == "torque"), None)
    try:
        return _r(float(v), 1) if v is not None else None
    except (TypeError, ValueError):
        return None


def from_calc(db: Session, run_id: int) -> dict:
    r = db.get(CalcRun, run_id)
    if not r or r.tool not in CALC_TOOLS:
        fail(404, "找不到夾緊計算")
    t = _calc_torque(r)
    if not t:
        fail(422, "這筆計算沒有夾緊扭矩")
    x = r.inputs or {}
    out = {"design_torque": t, "calc": {"id": r.id, "number": r.number}}
    p = x.get("pressure")
    try:
        if p not in (None, ""):
            out["pressure"] = float(p)
    except (TypeError, ValueError):
        pass
    typ = x.get("type")
    if typ in TYPES:
        out["type"] = typ
    return out


# ---------------------------------------------------------------- 量測資料與評估


def _list(v, label: str, n: int = 40) -> list[float]:
    if v is None:
        return []
    if isinstance(v, str):
        from app.services.precision import numbers

        v = numbers(v, label) if v.strip() else []
    return [x for x in (_num(x, label) for x in list(v)[:n]) if x is not None]


def clean_data(raw: dict) -> dict:
    """整理一組夾緊器的輸入。角位移以量錶讀值輸入（unit＝um）或直接輸入角秒（unit＝sec）。"""
    raw = raw or {}
    unit = raw.get("unit") or "um"
    if unit not in ("um", "sec"):
        fail(422, "角位移單位要是 µm 或角秒")
    d = {"unit": unit, "holding": [], "shift": _list(raw.get("shift"), "角度偏移"),
         "timing": {"clamp": _list((raw.get("timing") or {}).get("clamp"), "夾緊時間"),
                    "release": _list((raw.get("timing") or {}).get("release"), "釋放時間")},
         "leak": {k: _num((raw.get("leak") or {}).get(k), lbl) for k, lbl in
                  (("supply", "供給壓力"), ("p_start", "保壓起始壓力"), ("p_end", "保壓結束壓力"), ("minutes", "保壓時間"))},
         "cycles": {k: _num((raw.get("cycles") or {}).get(k), lbl) for k, lbl in (("count", "動作次數"), ("holding_after", "動作後保持扭矩"))}}
    for p in raw.get("holding") or []:
        if p is None or len(p) < 2:
            continue
        t, a = _num(p[0], "保持扭矩"), _num(p[1], "角位移")
        if t is not None and a is not None:
            if t < 0:
                fail(422, "保持扭矩不能是負的")
            d["holding"].append([t, a])
    if len(d["holding"]) > 60:
        fail(422, "保持扭矩最多 60 點")
    for v in d["timing"]["clamp"] + d["timing"]["release"]:
        if v < 0:
            fail(422, "動作時間不能是負的")
    return d


def _sec(v: float, unit: str, r: float) -> float:
    return v / 1000 / r * RAD2SEC if unit == "um" else v


def holding_curve(points: list[list[float]], unit: str, r: float, threshold: float) -> dict | None:
    """保持扭矩：以第一點為零點換算角秒，找出超過滑動門檻的位置並內插滑動扭矩。"""
    if len(points) < 2:
        return None
    a0 = _sec(points[0][1], unit, r)
    curve = [[p[0], _sec(p[1], unit, r) - a0] for p in points]
    slip, slipped, idx = None, False, len(curve)
    for i in range(1, len(curve)):
        if abs(curve[i][1]) > threshold + EPS:
            t0, a0_ = curve[i - 1][0], abs(curve[i - 1][1])
            t1, a1 = curve[i][0], abs(curve[i][1])
            slip = t0 + (threshold - a0_) / (a1 - a0_) * (t1 - t0) if a1 - a0_ > EPS else t1
            slipped, idx = True, i
            break
    tmax = max(p[0] for p in curve)
    if not slipped:
        slip = tmax
    pre = curve[:idx]
    k = None
    if len(pre) >= 2:
        a = np.array([abs(p[1]) / 60 for p in pre], dtype=float)
        t = np.array([p[0] for p in pre], dtype=float)
        if np.ptp(a) > EPS:
            k = abs(float(np.polyfit(a, t, 1)[0]))
    return {"curve": [[_r(t, 2), _r(a, 2)] for t, a in curve], "slip_torque": _r(slip, 1), "slipped": slipped, "max_torque": _r(tmax, 1),
            "stiffness": _r(k, 1), "threshold": threshold}


def _cmp(v, lo, hi) -> str:
    if v is None:
        return ""
    if lo is not None and v < lo - EPS:
        return "fail"
    if hi is not None and v > hi + EPS:
        return "fail"
    return "pass"


def evaluate(cl: dict, data: dict) -> tuple[dict, str]:
    """依夾緊器規格評估；回傳（各項結果, 判定）。選填沒填的項目不判定。"""
    items = cl["items"]
    res: dict = {}
    missing: list[str] = []
    r = cl["indicator_r"]
    unit = data.get("unit") or "um"

    def done(k: str, x: dict | None):
        it = items[k]
        if not it["enabled"]:
            return
        if x is None:
            if it["required"]:
                missing.append(ITEMS[k])
            return
        res[k] = x

    it = items["holding"]
    hc = holding_curve(data.get("holding") or [], unit, r, it["threshold"]) if it["enabled"] else None
    if hc:
        lo = it["min"] if it["min"] is not None else cl.get("design_torque")
        sf = hc["slip_torque"] / cl["design_torque"] if cl.get("design_torque") else None
        notes = []
        j = "pass"
        if lo is not None and hc["slip_torque"] < lo - EPS:
            j = "fail"
            notes.append("加載扭矩未達下限，還沒滑動" if not hc["slipped"] else "滑動扭矩低於下限")
        if sf is not None and it["sf_min"] is not None and sf < it["sf_min"] - EPS:
            j = "fail"
            notes.append("安全係數不足")
        done("holding", {**hc, "min": lo, "sf": _r(sf, 2), "judge": j, "notes": notes})
    else:
        done("holding", None)
    sh = data.get("shift") or []
    if sh:
        vals = [abs(_sec(v, unit, r)) for v in sh]
        mx = max(vals)
        done("shift", {"values": [_r(v, 2) for v in vals], "max": _r(mx, 2), "judge": _cmp(mx, None, items["shift"]["max"])})
    else:
        done("shift", None)
    tm = data.get("timing") or {}
    c, rl = tm.get("clamp") or [], tm.get("release") or []
    if c or rl:
        it = items["timing"]
        x = {}
        j = "pass"
        for k, vals, lim in (("clamp", c, it["clamp_max"]), ("release", rl, it["release_max"])):
            if vals:
                x[k] = {"mean": _r(sum(vals) / len(vals), 1), "max": _r(max(vals), 1), "range": _r(max(vals) - min(vals), 1), "count": len(vals)}
                if _cmp(max(vals), None, lim) == "fail":
                    j = "fail"
        if j == "pass" and (not c or not rl) and it["required"]:
            missing.append(ITEMS["timing"] + ("（釋放）" if c else "（夾緊）"))
        done("timing", {**x, "judge": j})
    else:
        done("timing", None)
    lk = data.get("leak") or {}
    if lk.get("p_start") is not None and lk.get("p_end") is not None:
        it = items["leak"]
        drop = lk["p_start"] - lk["p_end"]
        mins = lk.get("minutes") or it["hold_min"]
        j = _cmp(drop, None, it["drop_max"])
        if _cmp(lk.get("supply"), it["p_min"], it["p_max"]) == "fail":
            j = "fail"
        done("leak", {"supply": lk.get("supply"), "drop": _r(drop, 3), "minutes": mins, "per_min": _r(drop / mins, 4) if mins else None,
                      "judge": j})
    else:
        done("leak", None)
    cy = data.get("cycles") or {}
    if cy.get("count") is not None:
        it = items["cycles"]
        j = _cmp(cy["count"], it["count_min"], None)
        decay = None
        if cy.get("holding_after") is not None and hc and hc["slip_torque"]:
            decay = (hc["slip_torque"] - cy["holding_after"]) / hc["slip_torque"] * 100
            if _cmp(decay, None, it["decay_max"]) == "fail":
                j = "fail"
        done("cycles", {"count": cy["count"], "holding_after": cy.get("holding_after"), "decay": _r(decay, 1), "judge": j})
    else:
        done("cycles", None)
    if any(x.get("judge") == "fail" for x in res.values()):
        judge = "fail"
    elif missing:
        judge = "incomplete"
    else:
        judge = "pass"
    if missing:
        res["_missing"] = missing
    return res, judge


def needs_any(cl: dict) -> bool:
    return any(it["enabled"] and it["required"] for it in cl["items"].values())


# ---------------------------------------------------------------- 測試單


def _options():
    return (selectinload(ClampTest.items), selectinload(ClampTest.machine))


def load(db: Session, tid: int) -> ClampTest:
    t = db.scalar(select(ClampTest).where(ClampTest.id == tid).options(*_options()))
    if not t:
        fail(404, "找不到夾緊測試單")
    return t


def load_machine(db: Session, mid: int) -> Machine:
    m = db.get(Machine, mid)
    if not m:
        fail(404, "找不到機台")
    return m


def _next_number(db: Session) -> str:
    last = db.scalar(select(ClampTest.number).order_by(ClampTest.id.desc()).limit(1))
    n = int(last.split("-")[1]) + 1 if last else 1
    return f"CT-{n:05d}"


def create(db: Session, user: User, m: Machine, kind: str = "ship", assembly: tuple[int, int, str] | None = None,
           service_order_id: int | None = None, note: str = "") -> ClampTest:
    _check_editor(user)
    if m.status == "retired":
        fail(409, "已報廢的機台不能建立夾緊測試")
    if not m.model_document_id:
        fail(422, "機台沒有指定機種，無法套用夾緊器規格")
    s = get_spec(db, m.model_document_id)
    if not s or not s.clampers:
        fail(422, "這個機種還沒有設定夾緊器規格，請先到機種的夾緊器規格設定")
    if kind not in KIND:
        fail(422, "測試種類不對")
    t = ClampTest(number=_next_number(db), machine_id=m.id, model_document_id=m.model_document_id, kind=kind,
                  spec_snapshot=spec_data(s), created_by_id=user.id, note=str(note or "").strip()[:2000])
    if assembly:
        t.assembly_record_id, t.assembly_step_seq, t.assembly_check_key = assembly
    t.service_order_id = service_order_id
    db.add(t)
    db.flush()
    audit.log(db, user, "clamp_test_create", "clamp_test", t.id, number=t.number, machine=m.serial, kind=kind)
    return t


def _check_open(t: ClampTest) -> None:
    if t.status != "open":
        fail(409, "測試單已接受或作廢，要修改請先重新開啟")


def clamper(t: ClampTest, key: str) -> dict:
    c = next((c for c in t.spec_snapshot.get("clampers") or [] if c["key"] == key), None)
    if not c:
        fail(404, "找不到這組夾緊器")
    return c


def _item(t: ClampTest, key: str) -> ClampTestItem | None:
    return next((x for x in t.items if x.clamper_key == key), None)


def compute(t: ClampTest, key: str, raw: dict) -> dict:
    c = clamper(t, key)
    data = clean_data(raw or {})
    results, judge = evaluate(c, data)
    return {"key": key, "data": data, "results": results, "judge": judge}


def save_item(db: Session, user: User, t: ClampTest, key: str, body: dict) -> ClampTestItem:
    _check_editor(user)
    _check_open(t)
    c = compute(t, key, body.get("data") or {})
    x = _item(t, key)
    if not x:
        x = ClampTestItem(clamper_key=key)
        t.items.append(x)
    x.data, x.results, x.judge = c["data"], c["results"], c["judge"]
    x.note = str(body.get("note") or "").strip()[:1000]
    x.by_id, x.at = user.id, utcnow()
    db.flush()
    audit.log(db, user, "clamp_test_item", "clamp_test", t.id, clamper=key, judge=x.judge,
              slip=(x.results.get("holding") or {}).get("slip_torque"))
    return x


def save_photo(db: Session, user: User, t: ClampTest, key: str, data: bytes) -> ClampTestItem:
    import uuid

    from app.services.field_reports import process_photo
    from app.storage import get_storage

    _check_editor(user)
    _check_open(t)
    x = _item(t, key)
    if not x:
        fail(422, "請先存這組夾緊器的量測再加照片")
    jpg, _w, _h = process_photo(data)
    k = f"clamp/{t.id}/{uuid.uuid4().hex[:16]}.jpg"
    get_storage().put_bytes(k, jpg, "image/jpeg")
    x.photo_key = k
    db.flush()
    return x


def overall(t: ClampTest) -> tuple[str, list[str]]:
    """整張測試單的判定與未完成的夾緊器。"""
    judges, missing = [], []
    for c in t.spec_snapshot.get("clampers") or []:
        x = _item(t, c["key"])
        if x is None:
            if needs_any(c):
                missing.append(c["name"])
            continue
        judges.append(x.judge)
        if x.judge == "incomplete":
            missing.append(c["name"] + "：" + "、".join((x.results or {}).get("_missing") or []))
    if "fail" in judges:
        return "fail", missing
    if missing:
        return "incomplete", missing
    if not judges:
        return "incomplete", ["還沒有任何量測"]
    return "pass", missing


def summary_text(t: ClampTest) -> str:
    parts = [t.number]
    for c in t.spec_snapshot.get("clampers") or []:
        x = _item(t, c["key"])
        h = (x.results or {}).get("holding") if x else None
        if h:
            parts.append(f"{c['name']} {'≥ ' if not h['slipped'] else ''}{_g(h['slip_torque'])} N·m"
                         + (f"（SF {_g(h['sf'])}）" if h.get("sf") is not None else ""))
        elif x:
            parts.append(f"{c['name']} {JUDGE.get(x.judge, '')}")
    return "、".join(parts)


def _assembly_fill(db: Session, user: User, t: ClampTest, clear: bool = False) -> None:
    """接受後把結果填進組裝紀錄的「夾緊測試」檢查項；重開時清掉。"""
    if not t.assembly_record_id:
        return
    from app.services import assembly

    a = db.get(AssemblyRecord, t.assembly_record_id)
    if not a or a.status != "in_progress":
        return
    e = assembly._entry_map(a).get((t.assembly_step_seq, t.assembly_check_key))
    if clear:
        if e:
            a.entries.remove(e)
            db.delete(e)
        assembly._undone(db, a, t.assembly_step_seq)
        db.flush()
        return
    e = assembly._entry(db, a, t.assembly_step_seq, t.assembly_check_key)
    e.text = summary_text(t)
    e.result = "pass"
    e.note = f"特採：{t.deviation_note}" if t.result == "deviation" else ""
    e.by_id, e.at = user.id, utcnow()
    db.flush()
    audit.log(db, user, "assembly_entry", "assembly_record", a.id, step=t.assembly_step_seq, key=t.assembly_check_key,
              after={"text": e.text, "result": "pass"}, clamp_test=t.number)


def accept(db: Session, user: User, t: ClampTest, deviation_note: str = "") -> ClampTest:
    from app.services import ship_docs

    _check_editor(user)
    _check_open(t)
    j, missing = overall(t)
    if j == "incomplete":
        fail(422, "還有必填項目沒量：" + "；".join(missing))
    note = str(deviation_note or "").strip()[:2000]
    if j == "fail":
        if not note:
            fail(422, "有夾緊器不合格，要寫特採說明才能接受")
        if not ship_docs.can_approve(db, user):
            fail(403, "不合格的夾緊測試只有品保核准人可以特採接受")
    t.status = "accepted"
    t.result = "deviation" if j == "fail" else "pass"
    t.deviation_note = note if j == "fail" else ""
    t.accepted_by_id, t.accepted_at = user.id, utcnow()
    db.flush()
    _assembly_fill(db, user, t)
    audit.log(db, user, "clamp_test_accept", "clamp_test", t.id, number=t.number, result=t.result)
    return t


def reopen(db: Session, user: User, t: ClampTest, reason: str) -> ClampTest:
    _check_editor(user)
    if t.status != "accepted":
        fail(409, "只有已接受的測試單可以重新開啟")
    reason = str(reason or "").strip()
    if not reason:
        fail(422, "請填寫重新開啟的原因")
    t.status, t.result, t.accepted_by_id, t.accepted_at = "open", "", None, None
    db.flush()
    _assembly_fill(db, user, t, clear=True)
    audit.log(db, user, "clamp_test_reopen", "clamp_test", t.id, number=t.number, reason=reason)
    return t


def cancel(db: Session, user: User, t: ClampTest, reason: str) -> ClampTest:
    _check_editor(user)
    if t.status != "open":
        fail(409, "只有測試中的測試單可以作廢")
    reason = str(reason or "").strip()
    if not reason:
        fail(422, "請填寫作廢原因")
    t.status, t.cancel_reason = "cancelled", reason[:2000]
    db.flush()
    audit.log(db, user, "clamp_test_cancel", "clamp_test", t.id, number=t.number, reason=reason)
    return t


def for_assembly(db: Session, user: User, a: AssemblyRecord, seq: int, key: str) -> ClampTest:
    """組裝紀錄的「夾緊測試」檢查項：開啟已有的測試單或建立新的。"""
    from app.services import assembly

    step = assembly._step(a, seq)
    c = next((c for c in step["checks"] if c["key"] == key), None)
    if not c:
        fail(404, "找不到這個檢查項")
    if c["kind"] != "clamp":
        fail(422, "這個檢查項不是夾緊測試")
    exist = db.scalar(select(ClampTest).where(ClampTest.assembly_record_id == a.id, ClampTest.assembly_step_seq == seq,
                                              ClampTest.assembly_check_key == key, ClampTest.status != "cancelled"))
    if exist:
        return exist
    assembly._check_open(a)
    return create(db, user, load_machine(db, a.machine_id), "assembly", (a.id, seq, key))


def for_service(db: Session, user: User, o: ServiceOrder) -> ClampTest:
    exist = db.scalar(select(ClampTest).where(ClampTest.service_order_id == o.id, ClampTest.status != "cancelled"))
    if exist:
        return exist
    if o.status in ("done", "cancelled"):
        fail(409, "工單已結案或取消，不能建立夾緊複測")
    return create(db, user, o.machine, "service", service_order_id=o.id)


def current(db: Session, m: Machine) -> ClampTest | None:
    """出貨用：這台機台最新一張已接受、不是回廠複測的測試單。"""
    return db.scalar(select(ClampTest).where(ClampTest.machine_id == m.id, ClampTest.status == "accepted", ClampTest.kind != "service")
                     .order_by(ClampTest.accepted_at.desc(), ClampTest.id.desc()).limit(1))


def ship_section(db: Session, m: Machine) -> dict:
    """出貨文件包的「夾緊與剎車測試報告」：機種有規格時必須有已接受的測試單。"""
    s = get_spec(db, m.model_document_id) if m.model_document_id else None
    t = current(db, m)
    if t:
        return {"status": "ok", "note": f"{t.number} {RESULTS.get(t.result, '')}", "test_id": t.id}
    if not s or not s.clampers:
        return {"status": "warn", "note": "機種沒有夾緊器規格", "test_id": None}
    pending = db.scalar(select(ClampTest).where(ClampTest.machine_id == m.id, ClampTest.status == "open", ClampTest.kind != "service")
                        .order_by(ClampTest.id.desc()).limit(1))
    if pending:
        return {"status": "incomplete", "note": f"{pending.number} {STATUS['open']}", "test_id": pending.id}
    return {"status": "incomplete", "note": "還沒有夾緊與剎車測試", "test_id": None}


# ---------------------------------------------------------------- 輸出


def item_out(t: ClampTest, c: dict) -> dict:
    from app.services.assembly import image_url

    x = _item(t, c["key"])
    return {"clamper": c, "type_label": TYPES.get(c["type"], ""),
            "data": x.data if x else None, "results": x.results if x else None, "judge": x.judge if x else "",
            "judge_label": JUDGE.get(x.judge, "") if x else "", "note": x.note if x else "",
            "photo_url": image_url(x.photo_key) if x and x.photo_key else None,
            "by": x.by.display_name if x and x.by else None, "at": x.at.isoformat() if x and x.at else None}


def _holding(t: ClampTest) -> dict:
    out = {}
    for x in t.items:
        h = (x.results or {}).get("holding")
        if h:
            out[x.clamper_key] = h["slip_torque"]
    return out


def brief(t: ClampTest) -> dict:
    m = t.machine
    j, _ = overall(t)
    return {
        "id": t.id, "number": t.number, "kind": t.kind, "kind_label": KIND[t.kind], "status": t.status, "status_label": STATUS[t.status],
        "result": t.result, "result_label": RESULTS.get(t.result, ""),
        "machine": {"id": m.id, "serial": m.serial, "customer": m.customer or ""},
        "model_document_id": t.model_document_id,
        "judge": j, "judge_label": JUDGE[j], "summary": summary_text(t), "holding": _holding(t),
        "measured": len(t.items), "clampers": len(t.spec_snapshot.get("clampers") or []),
        "assembly_record_id": t.assembly_record_id, "service_order_id": t.service_order_id,
        "created_by": t.created_by.display_name if t.created_by else None, "created_at": t.created_at.isoformat() if t.created_at else None,
        "accepted_at": t.accepted_at.isoformat() if t.accepted_at else None,
    }


def machine_history(db: Session, machine_id: int, exclude_id: int | None = None) -> list[dict]:
    ts = db.scalars(select(ClampTest).where(ClampTest.machine_id == machine_id, ClampTest.status == "accepted")
                    .options(*_options()).order_by(ClampTest.accepted_at)).all()
    return [brief(t) for t in ts if t.id != exclude_id]


def decay(t: ClampTest, history: list[dict]) -> list[dict]:
    """回廠複測：各夾緊器的保持扭矩與出廠值（最早一筆）比較。"""
    if not history:
        return []
    base = history[0]
    now = _holding(t)
    out = []
    for c in t.spec_snapshot.get("clampers") or []:
        b = base["holding"].get(c["key"])
        n = now.get(c["key"])
        out.append({"key": c["key"], "name": c["name"], "base": b, "base_number": base["number"], "now": n,
                    "decay": _r((b - n) / b * 100, 1) if b and n is not None else None})
    return out


def test_out(db: Session, t: ClampTest, user: User | None = None) -> dict:
    from app.services import ship_docs

    a = db.get(AssemblyRecord, t.assembly_record_id) if t.assembly_record_id else None
    so = t.service_order
    editor = bool(user and user.role in (Role.admin, Role.engineer))
    j, missing = overall(t)
    hist = machine_history(db, t.machine_id, t.id)
    return {
        **brief(t),
        "spec": t.spec_snapshot,
        "items": [item_out(t, c) for c in t.spec_snapshot.get("clampers") or []],
        "missing": missing,
        "deviation_note": t.deviation_note, "note": t.note, "cancel_reason": t.cancel_reason,
        "accepted_by": t.accepted_by.display_name if t.accepted_by else None,
        "assembly": {"id": a.id, "number": a.number, "step_seq": t.assembly_step_seq} if a else None,
        "service_order": {"id": so.id, "number": so.number} if so else None,
        "machine_history": hist,
        "decay": decay(t, hist) if t.kind == "service" else [],
        "can_edit": editor and t.status == "open",
        "can_reopen": editor and t.status == "accepted",
        "can_approve": bool(user and ship_docs.can_approve(db, user)),
    }


def search(db: Session, status: str = "", model_id: int | None = None, machine_id: int | None = None, kind: str = "") -> list[dict]:
    q = select(ClampTest).options(*_options()).order_by(ClampTest.id.desc()).limit(500)
    if status:
        q = q.where(ClampTest.status == status)
    if model_id:
        q = q.where(ClampTest.model_document_id == model_id)
    if machine_id:
        q = q.where(ClampTest.machine_id == machine_id)
    if kind:
        q = q.where(ClampTest.kind == kind)
    return [brief(t) for t in db.scalars(q).all()]


def stats(db: Session, model_id: int) -> dict:
    ts = db.scalars(select(ClampTest).where(ClampTest.model_document_id == model_id, ClampTest.status == "accepted")
                    .options(*_options())).all()
    s = get_spec(db, model_id)
    per = []
    for c in (s.clampers if s else []) or []:
        hold, sf, tc, tr, fails, n = [], [], [], [], 0, 0
        for t in ts:
            x = _item(t, c["key"])
            if not x:
                continue
            n += 1
            res = x.results or {}
            if x.judge == "fail":
                fails += 1
            if res.get("holding"):
                hold.append(res["holding"]["slip_torque"])
                if res["holding"].get("sf") is not None:
                    sf.append(res["holding"]["sf"])
            tm = res.get("timing") or {}
            if tm.get("clamp"):
                tc.append(tm["clamp"]["max"])
            if tm.get("release"):
                tr.append(tm["release"]["max"])
        per.append({"key": c["key"], "name": c["name"], "type_label": TYPES.get(c["type"], ""), "design_torque": c.get("design_torque"),
                    "count": n, "fail": fails, "fail_rate": _r(fails / n, 3) if n else None,
                    "holding": hold, "sf": sf, "clamp_ms": tc, "release_ms": tr})
    return {"count": len(ts), "deviation": sum(1 for t in ts if t.result == "deviation"),
            "service": sum(1 for t in ts if t.kind == "service"), "clampers": per}


def export_xlsx(db: Session, t: ClampTest) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "夾緊測試"
    m = t.machine
    for k, v in (("單號", t.number), ("機台序號", m.serial), ("種類", KIND[t.kind]), ("狀態", STATUS[t.status]),
                 ("判定", RESULTS.get(t.result, "")), ("特採說明", t.deviation_note)):
        ws.append([k, v])
    ws.append([])
    ws.append(["夾緊器", "種類", "設計扭矩（N·m）", "滑動扭矩（N·m）", "已滑動", "安全係數", "夾緊剛性（N·m/arcmin）", "角度偏移最大（″）",
               "夾緊時間最大（ms）", "釋放時間最大（ms）", "壓降（MPa）", "判定", "量測人"])
    for c in ws[ws.max_row]:
        c.font = Font(bold=True)
    for c in t.spec_snapshot.get("clampers") or []:
        x = _item(t, c["key"])
        res = (x.results if x else None) or {}
        h, tm = res.get("holding") or {}, res.get("timing") or {}
        ws.append([c["name"], TYPES.get(c["type"], ""), c.get("design_torque"), h.get("slip_torque"),
                   ("是" if h.get("slipped") else "否") if h else None, h.get("sf"), h.get("stiffness"), (res.get("shift") or {}).get("max"),
                   (tm.get("clamp") or {}).get("max"), (tm.get("release") or {}).get("max"), (res.get("leak") or {}).get("drop"),
                   JUDGE.get(x.judge, "") if x else "未量測", x.by.display_name if x and x.by else ""])
    s2 = wb.create_sheet("保持扭矩曲線")
    s2.append(["夾緊器", "扭矩（N·m）", "角位移（″）"])
    for c in t.spec_snapshot.get("clampers") or []:
        x = _item(t, c["key"])
        for p in ((x.results or {}).get("holding") or {}).get("curve") or [] if x else []:
            s2.append([c["name"], p[0], p[1]])
    for col, w in zip("ABCDEFGHIJKLM", (16, 16, 14, 14, 8, 10, 18, 16, 16, 16, 12, 8, 10)):
        ws.column_dimensions[col].width = w
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def stats_xlsx(db: Session, model_id: int) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "夾緊測試統計"
    s = get_spec(db, model_id)
    cl = (s.clampers if s else []) or []
    ws.append(["單號", "機台", "種類", "判定"] + [f"{c['name']} 滑動扭矩" for c in cl] + [f"{c['name']} 安全係數" for c in cl] + ["接受日期"])
    ts = db.scalars(select(ClampTest).where(ClampTest.model_document_id == model_id, ClampTest.status == "accepted")
                    .options(*_options()).order_by(ClampTest.id)).all()
    for t in ts:
        hs = [((_item(t, c["key"]).results or {}).get("holding") or {}) if _item(t, c["key"]) else {} for c in cl]
        ws.append([t.number, t.machine.serial, KIND[t.kind], RESULTS.get(t.result, "")] + [h.get("slip_torque") for h in hs]
                  + [h.get("sf") for h in hs] + [t.accepted_at.date().isoformat() if t.accepted_at else ""])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _chart(t: ClampTest, L, font: str):
    """保持扭矩曲線：橫軸角位移（″），縱軸扭矩，每組夾緊器一條線，滑動門檻為虛線。"""
    from reportlab.graphics.shapes import Drawing, Line, PolyLine, String
    from reportlab.lib import colors
    from reportlab.lib.units import mm

    rows = []
    for c in t.spec_snapshot.get("clampers") or []:
        x = _item(t, c["key"])
        h = ((x.results or {}).get("holding") if x else None) or {}
        if h.get("curve"):
            rows.append((c["name"], [(abs(p[1]), p[0]) for p in h["curve"]], h["threshold"]))
    if not rows:
        return None
    W, H = 180 * mm, 62 * mm
    pl, pr, pt, pb = 16 * mm, 4 * mm, 8 * mm, 12 * mm
    xmax = max(max(a for a, _ in pts) for _, pts, _ in rows) * 1.1 or 1
    xmax = max(xmax, max(th for _, _, th in rows) * 1.2)
    ymax = max(max(v for _, v in pts) for _, pts, _ in rows) * 1.1 or 1
    d = Drawing(W, H)
    palette = ["#2a78d6", "#f08a3c", "#19a57d", "#b66dde", "#e0b81f", "#4cb3c9"]

    def X(v):
        return pl + v / xmax * (W - pl - pr)

    def Y(v):
        return pb + v / ymax * (H - pt - pb)

    grey = colors.HexColor("#666666")
    for v in (0, ymax / 2, ymax):
        d.add(Line(pl, Y(v), W - pr, Y(v), strokeColor=colors.HexColor("#e6e6e6"), strokeWidth=0.5))
        d.add(String(pl - 2, Y(v) - 2.5, f"{v:.0f}", fontName=font, fontSize=6.5, textAnchor="end", fillColor=grey))
    for v in (0, xmax / 2, xmax):
        d.add(String(X(v), pb - 10, f"{v:.1f}″", fontName=font, fontSize=6.5, textAnchor="middle", fillColor=grey))
    th = rows[0][2]
    d.add(Line(X(th), pb, X(th), H - pt, strokeColor=colors.HexColor("#d9534f"), strokeWidth=0.6, strokeDashArray=[2, 2]))
    for k, (name, pts, _) in enumerate(rows):
        c = colors.HexColor(palette[k % len(palette)])
        d.add(PolyLine([p for a, v in pts for p in (X(a), Y(v))], strokeColor=c, strokeWidth=1.2))
        d.add(Line(pl + 30 * mm + k * 34 * mm, H - 4, pl + 36 * mm + k * 34 * mm, H - 4, strokeColor=c, strokeWidth=2))
        d.add(String(pl + 37 * mm + k * 34 * mm, H - 6.5, name, fontName=font, fontSize=7, fillColor=colors.HexColor("#191919")))
    d.add(String(2, H - 6.5, L("保持扭矩") + "（N·m）", fontName=font, fontSize=7, fillColor=colors.HexColor("#191919")))
    return d


def _timing_text(tm: dict) -> str:
    if not tm.get("clamp") and not tm.get("release"):
        return ""
    return "／".join(_g(tm[k]["max"]) if tm.get(k) else "—" for k in ("clamp", "release")) + " ms"


def report_pdf(db: Session, t: ClampTest) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.platypus import Spacer

    from app.services import ship_docs, transmittals, watermark

    m = t.machine
    tr = i18n.Translator(db, ship_docs.machine_lang(m), bool(m.doc_bilingual))
    L = tr.label
    st = ship_docs._styles()
    company = transmittals._company(db)
    font = watermark._font_name(watermark.font_path())
    title = L("夾緊與剎車測試報告")
    buf, doc = ship_docs._doc(f"{m.serial} {title}", company)
    story = []
    if company:
        story.append(ship_docs._p(company, st["center"]))
    story += [ship_docs._p(title, st["title"]), Spacer(1, 3 * mm)]
    head = [
        [L("機台序號"), m.serial, L("測試單號"), t.number],
        [L("種類"), L(KIND[t.kind]), L("狀態"), L(STATUS[t.status]) + (f"（{L(RESULTS[t.result])}）" if t.result else "")],
    ]
    story += [ship_docs._table(head, [34, 56, 34, 58], st, header=False), Spacer(1, 3 * mm)]
    rows = [[L("夾緊器"), L("設計扭矩"), L("滑動扭矩"), L("安全係數"), L("角度偏移"), L("夾緊／釋放"), L("判定")]]
    for c in t.spec_snapshot.get("clampers") or []:
        x = _item(t, c["key"])
        res = (x.results if x else None) or {}
        h, tm, sh = res.get("holding"), res.get("timing") or {}, res.get("shift")
        rows.append([
            f"{c['name']}\n{L(TYPES.get(c['type'], ''))}",
            f"{_g(c['design_torque'])} N·m" if c.get("design_torque") else "",
            (("≥ " if not h["slipped"] else "") + f"{_g(h['slip_torque'])} N·m") if h else "",
            _g(h["sf"]) if h and h.get("sf") is not None else "",
            f"{_g(sh['max'])}″" if sh else "",
            _timing_text(tm),
            L(JUDGE.get(x.judge, "")) if x else "—",
        ])
    story += [ship_docs._table(rows, [36, 24, 28, 18, 22, 32, 22], st)]
    leaks = []
    for c in t.spec_snapshot.get("clampers") or []:
        x = _item(t, c["key"])
        lk = ((x.results or {}).get("leak") if x else None)
        if lk:
            leaks.append([c["name"], "" if lk.get("supply") is None else f"{_g(lk['supply'])} MPa", f"{_g(lk['drop'])} MPa",
                          f"{_g(lk['minutes'])} min", "OK" if lk["judge"] == "pass" else "NG"])
    if leaks:
        story += [Spacer(1, 3 * mm), ship_docs._table([[L("夾緊器"), L("供給壓力"), L("壓降"), L("保壓時間"), L("判定")]] + leaks,
                                                      [50, 34, 34, 34, 30], st)]
    ch = _chart(t, L, font)
    if ch:
        story += [Spacer(1, 3 * mm), ch, ship_docs._p(L("滑動門檻") + "（″）：" + L("虛線"), st["small"])]
    if t.deviation_note:
        story += [Spacer(1, 2 * mm), ship_docs._p(f"{L('特採說明')}：{t.deviation_note}", st["small"])]
    sign = [[L("測試"), L("接受")],
            [f"{t.created_by.display_name if t.created_by else ''}  {ship_docs._local(t.created_at)}",
             f"{t.accepted_by.display_name if t.accepted_by else ''}  {ship_docs._local(t.accepted_at)}"]]
    story += [Spacer(1, 6 * mm), ship_docs._table(sign, [91, 91], st)]
    draft = t.status != "accepted"
    A4W, A4H = A4

    def on_page(c, d):
        c.saveState()
        c.setFont(font, 7.5)
        c.setFillColor(colors.HexColor("#666666"))
        c.drawString(14 * mm, 7 * mm, f"{m.serial}  {t.number}")
        c.drawRightString(A4W - 14 * mm, 7 * mm, f"{d.page}")
        if draft:
            c.setFont(font, 80)
            c.setFillColor(colors.Color(0.85, 0.2, 0.2, alpha=0.12))
            c.translate(A4W / 2, A4H / 2)
            c.rotate(40)
            c.drawCentredString(0, 0, L("草稿"))
        c.restoreState()

    doc.build(story, onFirstPage=on_page, onLaterPages=on_page)
    return buf.getvalue()

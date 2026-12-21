"""量測統計與製程能力 SPC（P80）。

- 管制項目：從首件／進料檢驗項目、組裝與出廠檢驗量測項、精度校正量測項，或手動輸入／Excel 匯入彙整量測值
- 管制圖：子群組 n≥2 用 X̄-R，n=1 用個別值 I-MR；管制界限可自動以前 N 組計算或凍結
- 製程能力：Cp、Cpk（組內 σ）、Pp、Ppk（整體 σ）、超規格數與估計不良 ppm；支援單邊規格
- 判異規則（Western Electric／Nelson）：新異常通知負責人與 SPC 群組，可確認、結案或一鍵開品質異常單
- 進料檢驗依廠商計算 Cpk，併入廠商品質；首頁待辦與每週摘要
"""

from __future__ import annotations

import io
import math
import re
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.models import (
    AssemblyEntry,
    AssemblyRecord,
    Document,
    Gauge,
    Group,
    Inspection,
    InspectionItem,
    Role,
    SpcAlarm,
    SpcCharacteristic,
    SpcPoint,
    SystemSetting,
    User,
    utcnow,
)
from app.services import audit
from app.services.notify import notify
from app.services.versioning import VersioningError

KEY = "spc_settings"
STATE_KEY = "spc_state"
RULES = {
    "r1": "超出管制界限",
    "r2": "連續 3 點中有 2 點超出 2σ（同側）",
    "r3": "連續 5 點中有 4 點超出 1σ（同側）",
    "r4": "連續 9 點在中心線同一側",
    "r5": "連續 6 點持續上升或下降",
    "r6": "全距／移動全距超出管制上限",
    "r7": "量測值超出規格",
    "r8": "Cpk 低於目標",
}
DEFAULTS = {"group_id": None, "cpk_target": 1.33, "min_points": 20, "rules": list(RULES), "weekly_digest": True}
SOURCES = {"inspection": "檢驗項目", "assembly": "組裝／出廠檢驗", "calibration": "精度校正", "manual": "手動輸入"}
STATUS = {"active": "啟用", "paused": "暫停"}
ALARM_STATUS = {"open": "未處理", "acknowledged": "已確認", "closed": "已結案"}
INSPECTION_KINDS = {"": "全部", "first_article": "首件檢驗", "incoming": "進料抽驗", "prototype": "試作檢驗"}
ASSEMBLY_KINDS = {"": "全部", "assembly": "組裝", "final_test": "出廠檢驗"}
# X̄-R 常數（n = 2～10）
A2 = {2: 1.880, 3: 1.023, 4: 0.729, 5: 0.577, 6: 0.483, 7: 0.419, 8: 0.373, 9: 0.337, 10: 0.308}
D3 = {2: 0, 3: 0, 4: 0, 5: 0, 6: 0, 7: 0.076, 8: 0.136, 9: 0.184, 10: 0.223}
D4 = {2: 3.267, 3: 2.574, 4: 2.282, 5: 2.114, 6: 2.004, 7: 1.924, 8: 1.864, 9: 1.816, 10: 1.777}
D2 = {2: 1.128, 3: 1.693, 4: 2.059, 5: 2.326, 6: 2.534, 7: 2.704, 8: 2.847, 9: 2.970, 10: 3.078}
MIN_LIMIT_POINTS = 5  # 少於 5 組不計算管制界限
RECENT = 5  # 只對最近幾點發出異常，避免建立時把歷史資料全部報出來
SUGGEST_MIN = 5
MAX_SUBGROUP = 10


def fail(status: int, message: str):
    raise VersioningError(status, message)


def today() -> date:
    from app.services import reports

    return reports.today()


def _local_date(dt: datetime) -> date:
    from app.services.quality import _local_date as ld

    return ld(dt)


def _iso(v: datetime | None) -> str | None:
    from app.services.vendor_link import aware

    return aware(v).isoformat() if v else None


def _name(u: User | None) -> str:
    return (u.display_name or u.username) if u else ""


def _is_editor(user: User) -> bool:
    return user.role in (Role.admin, Role.engineer)


def _check_editor(user: User) -> None:
    if not _is_editor(user):
        fail(403, "只有工程師與管理員可以管理 SPC 管制項目")


def _num(v, label: str) -> float | None:
    if v in (None, ""):
        return None
    if isinstance(v, str):
        try:
            v = float(v.strip())
        except ValueError:
            fail(422, f"{label}要是數字")
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or abs(v) > 1e9:
        fail(422, f"{label}要是數字")
    return float(v)


def _date(v, label: str) -> date | None:
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v).strip()[:10])
    except ValueError:
        fail(422, f"{label}日期格式不正確")


def _float(v) -> float | None:
    if isinstance(v, bool) or v in (None, ""):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _r(v: float | None, nd: int = 6) -> float | None:
    return None if v is None else round(v, nd)


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = {**DEFAULTS, **(dict(row.value) if row else {})}
    t = v["cpk_target"]
    mp = v["min_points"]
    return {
        "group_id": v["group_id"] if isinstance(v["group_id"], int) else None,
        "cpk_target": float(t) if isinstance(t, (int, float)) and not isinstance(t, bool) and 0.5 <= t <= 5 else 1.33,
        "min_points": mp if isinstance(mp, int) and not isinstance(mp, bool) and 5 <= mp <= 500 else 20,
        "rules": [r for r in v["rules"] if r in RULES] if isinstance(v["rules"], list) else list(RULES),
        "weekly_digest": bool(v["weekly_digest"]),
    }


def save_config(db: Session, value: dict, user: User) -> dict:
    v = {**DEFAULTS, **(value or {})}
    if v["group_id"] is not None and (not isinstance(v["group_id"], int) or not db.get(Group, v["group_id"])):
        fail(422, "找不到 SPC 群組")
    t = v["cpk_target"]
    if isinstance(t, bool) or not isinstance(t, (int, float)) or not 0.5 <= t <= 5:
        fail(422, "Cpk 目標要在 0.5～5 之間")
    mp = v["min_points"]
    if isinstance(mp, bool) or not isinstance(mp, int) or not 5 <= mp <= 500:
        fail(422, "最少點數要是 5～500 的整數")
    if not isinstance(v["rules"], list) or any(r not in RULES for r in v["rules"]):
        fail(422, "判異規則不正確")
    cfg = {"group_id": v["group_id"], "cpk_target": float(t), "min_points": mp, "rules": [r for r in RULES if r in v["rules"]],
           "weekly_digest": bool(v["weekly_digest"])}
    row = db.get(SystemSetting, KEY) or SystemSetting(key=KEY)
    row.value = cfg
    row.updated_by_id = user.id
    db.add(row)
    audit.log(db, user, "spc_settings", "system", None, **cfg)
    db.flush()
    return cfg


def settings_out(db: Session) -> dict:
    cfg = get_config(db)
    g = db.get(Group, cfg["group_id"]) if cfg["group_id"] else None
    return {**cfg, "group": {"id": g.id, "name": g.name} if g else None, "rule_labels": RULES}


def _managers(db: Session, cfg: dict | None = None) -> list[User]:
    cfg = cfg or get_config(db)
    if cfg["group_id"]:
        g = db.get(Group, cfg["group_id"])
        if g:
            return [u for u in g.members if u.is_active]
    return list(db.scalars(select(User).where(User.role == Role.admin, User.is_active.is_(True))).all())


def _is_manager(db: Session, user: User, cfg: dict | None = None) -> bool:
    cfg = cfg or get_config(db)
    if not cfg["group_id"]:
        return user.role == Role.admin
    return user.role == Role.admin or any(u.id == user.id for u in _managers(db, cfg))


# ---------------------------------------------------------------- 取點


def load(db: Session, cid: int) -> SpcCharacteristic:
    c = db.scalar(select(SpcCharacteristic).where(SpcCharacteristic.id == cid)
                  .options(selectinload(SpcCharacteristic.document), selectinload(SpcCharacteristic.owner)))
    if not c:
        fail(404, "找不到管制項目")
    return c


def _inspection_match(key: str):
    if key.startswith("b:"):
        return InspectionItem.balloon == key[2:]
    return InspectionItem.characteristic == key[2:]


def _split_key(key: str) -> tuple[int, str]:
    seq, _, ck = key.partition(":")
    try:
        return int(seq), ck
    except ValueError:
        fail(422, "量測項代碼不正確")


def _record_kinds(c: SpcCharacteristic) -> tuple[str, ...]:
    if c.source == "calibration":
        return ("calibration",)
    return (c.kind_filter,) if c.kind_filter in ("assembly", "final_test") else ("assembly", "final_test")


def raw_points(db: Session, c: SpcCharacteristic) -> list[dict]:
    """來源的量測點（依日期排序），每點一組 values。"""
    out: list[dict] = []
    if c.source == "inspection":
        if not c.document_id or not c.match_key:
            return []
        stmt = (select(InspectionItem, Inspection).join(Inspection, InspectionItem.inspection_id == Inspection.id)
                .where(Inspection.document_id == c.document_id, Inspection.status == "completed", InspectionItem.item_type == "variable",
                       _inspection_match(c.match_key)))
        if c.kind_filter:
            stmt = stmt.where(Inspection.kind == c.kind_filter)
        if c.supplier:
            stmt = stmt.where(Inspection.supplier == c.supplier)
        for it, x in db.execute(stmt).all():
            vals = [f for f in (_float(v) for v in (it.values or [])[:max(x.sample_size, 1)]) if f is not None]
            if not vals:
                continue
            on = x.inspected_on or (_local_date(x.completed_at) if x.completed_at else _local_date(x.created_at))
            out.append({"key": f"q{it.id}", "label": x.lot_no or x.number, "date": on, "values": vals, "supplier": x.supplier or "",
                        "gauge_id": it.gauge_id, "ref": x.number, "link": f"/inspections/{x.id}", "order": (on, x.id, it.id)})
    elif c.source in ("assembly", "calibration"):
        if not c.document_id or not c.match_key:
            return []
        seq, ck = _split_key(c.match_key)
        stmt = (select(AssemblyEntry, AssemblyRecord).join(AssemblyRecord, AssemblyEntry.record_id == AssemblyRecord.id)
                .where(AssemblyRecord.document_id == c.document_id, AssemblyRecord.kind.in_(_record_kinds(c)),
                       AssemblyEntry.step_seq == seq, AssemblyEntry.check_key == ck, AssemblyEntry.value.is_not(None))
                .options(joinedload(AssemblyRecord.machine)))
        for e, r in db.execute(stmt).all():
            on = _local_date(e.at)
            out.append({"key": f"a{e.id}", "label": r.machine.serial if r.machine else r.number, "date": on, "values": [e.value],
                        "supplier": "", "gauge_id": e.gauge_id, "ref": r.number, "link": f"/assembly/records/{r.id}",
                        "order": (on, r.id, e.id)})
    else:
        for p in db.scalars(select(SpcPoint).where(SpcPoint.characteristic_id == c.id)):
            vals = [f for f in (_float(v) for v in p.values or []) if f is not None]
            if vals:
                out.append({"key": f"m{p.id}", "label": p.label or p.measured_on.isoformat(), "date": p.measured_on, "values": vals,
                            "supplier": "", "gauge_id": None, "ref": p.note, "link": None, "order": (p.measured_on, p.id, 0),
                            "point_id": p.id, "by_id": p.by_id})
    out.sort(key=lambda p: p["order"])
    for p in out:
        p.pop("order")
    return out


def subgroups(c: SpcCharacteristic, raw: list[dict]) -> list[dict]:
    """依子群組大小整理：n=1 時多樣品展開成個別點；n≥2 時取前 n 個值，不足的標示樣品數不足。"""
    n = _n(c)
    ex = c.excluded or {}
    out = []
    for p in raw:
        if n == 1 and len(p["values"]) > 1:
            for k, v in enumerate(p["values"]):
                out.append({**p, "key": f"{p['key']}:{k}", "label": f"{p['label']}#{k + 1}", "values": [v]})
        else:
            out.append({**p, "values": p["values"][:n], "short": len(p["values"]) < n})
    for p in out:
        p.setdefault("short", False)
        info = ex.get(p["key"])
        p["excluded"] = bool(info)
        p["exclude_reason"] = (info or {}).get("reason", "") if info else ("樣品數不足" if p["short"] else "")
    return out


def _n(c: SpcCharacteristic) -> int:
    return 1 if c.source in ("assembly", "calibration") else max(1, min(MAX_SUBGROUP, c.subgroup_size or 1))


def filter_points(pts: list[dict], since: date | None = None, until: date | None = None, supplier: str = "",
                  gauge_id: int | None = None) -> list[dict]:
    return [p for p in pts if (not since or p["date"] >= since) and (not until or p["date"] <= until)
            and (not supplier or p["supplier"] == supplier) and (not gauge_id or p["gauge_id"] == gauge_id)]


# ---------------------------------------------------------------- 計算


def _mean(xs: list[float]) -> float:
    return sum(xs) / len(xs)


def _stdev(xs: list[float]) -> float | None:
    if len(xs) < 2:
        return None
    m = _mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def _phi(z: float) -> float:
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def compute_limits(mode: str, n: int, base: list[dict]) -> dict | None:
    """以 base（已排除的點不在內）計算管制界限。"""
    if len(base) < MIN_LIMIT_POINTS:
        return None
    xs = [p["x"] for p in base]
    if mode == "xbar_r":
        rbar = _mean([p["r"] for p in base])
        xbb = _mean(xs)
        return {"cl": xbb, "ucl": xbb + A2[n] * rbar, "lcl": xbb - A2[n] * rbar, "r_cl": rbar, "r_ucl": D4[n] * rbar,
                "r_lcl": D3[n] * rbar, "sigma": rbar / D2[n], "based_on": len(base)}
    mrs = [abs(xs[i] - xs[i - 1]) for i in range(1, len(xs))]
    mrbar = _mean(mrs)
    xb = _mean(xs)
    return {"cl": xb, "ucl": xb + 2.66 * mrbar, "lcl": xb - 2.66 * mrbar, "r_cl": mrbar, "r_ucl": 3.267 * mrbar, "r_lcl": 0.0,
            "sigma": mrbar / 1.128, "based_on": len(base)}


def capability(values: list[float], sigma_within: float | None, usl: float | None, lsl: float | None, min_points: int) -> dict:
    cnt = len(values)
    mean = _mean(values) if values else None
    sd = _stdev(values)
    out_spec = sum(1 for v in values if (usl is not None and v > usl + 1e-12) or (lsl is not None and v < lsl - 1e-12))

    def idx(sig):
        if not sig or mean is None:
            return None, None
        cp = (usl - lsl) / (6 * sig) if usl is not None and lsl is not None else None
        sides = [s for s in ((usl - mean) / (3 * sig) if usl is not None else None,
                             (mean - lsl) / (3 * sig) if lsl is not None else None) if s is not None]
        return cp, (min(sides) if sides else None)

    cp, cpk = idx(sigma_within)
    pp, ppk = idx(sd)
    ppm = None
    if sd and mean is not None and (usl is not None or lsl is not None):
        p = (1 - _phi((usl - mean) / sd) if usl is not None else 0) + (_phi((lsl - mean) / sd) if lsl is not None else 0)
        ppm = p * 1e6
    return {"count": cnt, "mean": _r(mean), "std": _r(sd), "sigma_within": _r(sigma_within), "cp": _r(cp, 3), "cpk": _r(cpk, 3),
            "pp": _r(pp, 3), "ppk": _r(ppk, 3), "out_of_spec": out_spec, "out_rate": round(out_spec / cnt, 4) if cnt else None,
            "ppm": round(ppm, 1) if ppm is not None else None, "enough": cnt >= min_points, "min_points": min_points,
            "min": _r(min(values)) if values else None, "max": _r(max(values)) if values else None}


def histogram(values: list[float], usl: float | None, lsl: float | None, mean: float | None, sd: float | None) -> dict:
    if not values:
        return {"bins": [], "curve": []}
    lo = min(values + [x for x in (lsl,) if x is not None])
    hi = max(values + [x for x in (usl,) if x is not None])
    if hi - lo < 1e-12:
        lo, hi = lo - 0.5, hi + 0.5
    k = max(5, min(20, math.ceil(math.sqrt(len(values)))))
    w = (hi - lo) / k
    counts = [0] * k
    for v in values:
        counts[min(k - 1, max(0, int((v - lo) / w)))] += 1
    bins = [{"lo": _r(lo + i * w), "hi": _r(lo + (i + 1) * w), "count": counts[i]} for i in range(k)]
    curve = []
    if sd and mean is not None:
        for i in range(41):
            x = lo + (hi - lo) * i / 40
            y = len(values) * w * math.exp(-0.5 * ((x - mean) / sd) ** 2) / (sd * math.sqrt(2 * math.pi))
            curve.append({"x": _r(x), "y": round(y, 4)})
    return {"bins": bins, "curve": curve}


def _flags(mode: str, inc: list[dict], lim: dict | None, usl: float | None, lsl: float | None) -> list[dict]:
    """判異規則：回傳每個觸發的（規則, 點）。r1～r6 需要管制界限。"""
    hits: list[dict] = []

    def hit(rule, p, value=None):
        hits.append({"rule": rule, "key": p["key"], "label": p["label"], "date": p["date"], "value": p["x"] if value is None else value})

    xs = [p["x"] for p in inc]
    for i, p in enumerate(inc):
        bad = [v for v in p["values"] if (usl is not None and v > usl + 1e-12) or (lsl is not None and v < lsl - 1e-12)]
        if bad:
            hit("r7", p, max(bad, key=lambda v: abs(v - (p["x"]))))
        if not lim:
            continue
        cl, ucl, lcl = lim["cl"], lim["ucl"], lim["lcl"]
        su, sl = (ucl - cl) / 3, (cl - lcl) / 3
        x = xs[i]
        if x > ucl + 1e-12 or x < lcl - 1e-12:
            hit("r1", p)
        for side in (1, -1):
            def beyond(v, k):
                return v > cl + k * su if side == 1 else v < cl - k * sl
            if i >= 2 and beyond(x, 2) and sum(beyond(v, 2) for v in xs[i - 2:i + 1]) >= 2:
                hit("r2", p)
            if i >= 4 and beyond(x, 1) and sum(beyond(v, 1) for v in xs[i - 4:i + 1]) >= 4:
                hit("r3", p)
            if i >= 8 and all(beyond(v, 0) for v in xs[i - 8:i + 1]):
                hit("r4", p)
        if i >= 5:
            d = [xs[j] - xs[j - 1] for j in range(i - 4, i + 1)]
            if all(v > 0 for v in d) or all(v < 0 for v in d):
                hit("r5", p)
        if p.get("r") is not None and p["r"] > lim["r_ucl"] + 1e-12:
            hit("r6", p, p["r"])
    # 同一點同一規則只留一筆（r2/r3/r4 兩側都可能判到）
    seen, out = set(), []
    for h in hits:
        if (h["rule"], h["key"]) not in seen:
            seen.add((h["rule"], h["key"]))
            out.append(h)
    return out


def analyze(db: Session, c: SpcCharacteristic, pts: list[dict], cfg: dict | None = None) -> dict:
    cfg = cfg or get_config(db)
    n = _n(c)
    mode = "imr" if n == 1 else "xbar_r"
    for p in pts:
        p["x"] = _mean(p["values"])
        p["r"] = (max(p["values"]) - min(p["values"])) if mode == "xbar_r" and len(p["values"]) >= 2 else None
    inc = [p for p in pts if not p["excluded"] and not p["short"]]
    if mode == "imr":
        for i, p in enumerate(inc):
            p["r"] = abs(p["x"] - inc[i - 1]["x"]) if i else None
    frozen = (c.baseline or {}).get("mode") == "frozen"
    if frozen:
        b = c.baseline
        lim = {k: b.get(k) for k in ("cl", "ucl", "lcl", "r_cl", "r_ucl", "r_lcl", "sigma", "based_on")}
        if any(lim[k] is None for k in ("cl", "ucl", "lcl", "r_ucl")):
            lim = None
    else:
        lim = compute_limits(mode, n, inc[:max(MIN_LIMIT_POINTS, c.baseline_size or 25)])
    if lim:
        lim = {**{k: _r(v) if isinstance(v, float) else v for k, v in lim.items()}, "source": "frozen" if frozen else "auto",
               "at": (c.baseline or {}).get("at") if frozen else None, "by": (c.baseline or {}).get("by") if frozen else None}
    # 製程能力：組內 σ 用全部納入點的 R̄／MR̄
    rs = [p["r"] for p in inc if p["r"] is not None]
    sigma_w = (_mean(rs) / (D2[n] if mode == "xbar_r" else 1.128)) if rs else None
    values = [v for p in inc for v in p["values"]]
    cap = capability(values, sigma_w, c.usl, c.lsl, cfg["min_points"])
    cap["target"] = c.cpk_target
    cap["low"] = bool(cap["enough"] and cap["cpk"] is not None and cap["cpk"] < c.cpk_target)
    hits = _flags(mode, inc, lim, c.usl, c.lsl)
    hit_map: dict[str, list[str]] = {}
    for h in hits:
        hit_map.setdefault(h["key"], []).append(h["rule"])
    return {"mode": mode, "n": n, "limits": lim, "capability": cap,
            "histogram": histogram(values, c.usl, c.lsl, cap["mean"], cap["std"]), "hits": hits,
            "points": [{"key": p["key"], "label": p["label"], "date": p["date"].isoformat(), "values": [_r(v) for v in p["values"]],
                        "x": _r(p["x"]), "r": _r(p["r"]), "excluded": p["excluded"], "short": p["short"],
                        "exclude_reason": p["exclude_reason"], "supplier": p["supplier"], "gauge_id": p["gauge_id"], "ref": p["ref"],
                        "link": p["link"], "point_id": p.get("point_id"), "rules": hit_map.get(p["key"], [])} for p in pts]}


def points(db: Session, c: SpcCharacteristic) -> list[dict]:
    return subgroups(c, raw_points(db, c))


# ---------------------------------------------------------------- 判異與異常


def evaluate(db: Session, c: SpcCharacteristic, cfg: dict | None = None, notify_users: bool = True) -> list[SpcAlarm]:
    """評估最近的點，建立新的異常並通知（每筆一次）。"""
    if c.status != "active":
        return []
    cfg = cfg or get_config(db)
    pts = points(db, c)
    res = analyze(db, c, pts, cfg)
    enabled = set(c.rules or [])
    inc = [p for p in res["points"] if not p["excluded"] and not p["short"]]
    recent = {p["key"] for p in inc[-RECENT:]}
    existing = {(a.rule, a.point_key): a for a in db.scalars(select(SpcAlarm).where(SpcAlarm.characteristic_id == c.id))}
    on = today()
    new: list[SpcAlarm] = []
    for h in res["hits"]:
        if h["rule"] in enabled and h["key"] in recent and (h["rule"], h["key"]) not in existing:
            a = SpcAlarm(characteristic_id=c.id, rule=h["rule"], point_key=h["key"], point_label=h["label"][:200], detected_on=on,
                         value=h["value"])
            db.add(a)
            existing[(h["rule"], h["key"])] = a
            new.append(a)
    cap = res["capability"]
    if "r8" in enabled and cap["low"] and inc:
        if not any(a.rule == "r8" and a.status != "closed" for a in existing.values()):
            k = f"cpk:{inc[-1]['key']}"[:64]
            if ("r8", k) not in existing:
                a = SpcAlarm(characteristic_id=c.id, rule="r8", point_key=k, point_label=f"Cpk {cap['cpk']:.2f}（目標 {c.cpk_target:g}）",
                             detected_on=on, value=cap["cpk"])
                db.add(a)
                new.append(a)
    if new:
        db.flush()
        if notify_users:
            lines = [f"- {RULES[a.rule]}：{a.point_label}" + (f"（{a.value:g}）" if a.value is not None and a.rule != "r8" else "")
                     for a in new]
            notify(db, [c.owner] + _managers(db, cfg), f"SPC 異常：{c.number} {c.name}", "\n".join(lines[:10]), f"/spc/{c.id}")
    return new


def _chars_for(db: Session, **where) -> list[SpcCharacteristic]:
    stmt = select(SpcCharacteristic).where(SpcCharacteristic.status == "active").options(selectinload(SpcCharacteristic.owner))
    for k, v in where.items():
        stmt = stmt.where(getattr(SpcCharacteristic, k) == v)
    return list(db.scalars(stmt).all())


def on_inspection(db: Session, x: Inspection) -> None:
    """檢驗單完成時：評估同一份文件的檢驗管制項目。"""
    cfg = None
    for c in _chars_for(db, source="inspection", document_id=x.document_id):
        cfg = cfg or get_config(db)
        evaluate(db, c, cfg)


def on_entry(db: Session, r: AssemblyRecord, e: AssemblyEntry) -> None:
    """組裝、出廠檢驗或精度校正量測儲存時：評估對應的管制項目。"""
    if e.value is None:
        return
    src = "calibration" if r.kind == "calibration" else "assembly"
    cfg = None
    for c in _chars_for(db, source=src, document_id=r.document_id, match_key=f"{e.step_seq}:{e.check_key}"):
        if r.kind in _record_kinds(c):
            cfg = cfg or get_config(db)
            evaluate(db, c, cfg)


def load_alarm(db: Session, aid: int) -> SpcAlarm:
    a = db.scalar(select(SpcAlarm).where(SpcAlarm.id == aid).options(joinedload(SpcAlarm.characteristic)))
    if not a:
        fail(404, "找不到 SPC 異常")
    return a


def _check_alarm(db: Session, user: User, a: SpcAlarm) -> None:
    if not (_is_editor(user) or a.characteristic.owner_id == user.id):
        fail(403, "只有負責人、工程師與管理員可以處理 SPC 異常")


def acknowledge(db: Session, user: User, a: SpcAlarm, note: str) -> SpcAlarm:
    _check_alarm(db, user, a)
    note = (note or "").strip()
    if not note:
        fail(422, "請說明原因或處置")
    if a.status != "open":
        fail(409, "這筆異常已經處理過")
    a.status, a.note, a.by_id, a.acknowledged_at = "acknowledged", note[:2000], user.id, utcnow()
    db.flush()
    audit.log(db, user, "spc_alarm_ack", "spc_characteristic", a.characteristic_id, alarm=a.id, rule=a.rule, note=note)
    return a


def close_alarm(db: Session, user: User, a: SpcAlarm, note: str = "") -> SpcAlarm:
    _check_alarm(db, user, a)
    if a.status == "closed":
        fail(409, "這筆異常已經結案")
    note = (note or "").strip()
    if a.status == "open" and not note:
        fail(422, "請說明原因或處置")
    if note:
        a.note = (a.note + "\n" + note).strip()[:2000] if a.note else note[:2000]
    a.status, a.by_id = "closed", user.id
    a.acknowledged_at = a.acknowledged_at or utcnow()
    db.flush()
    audit.log(db, user, "spc_alarm_close", "spc_characteristic", a.characteristic_id, alarm=a.id, rule=a.rule)
    return a


def alarm_out(a: SpcAlarm, qi: dict | None = None) -> dict:
    c = a.characteristic
    return {"id": a.id, "characteristic": {"id": c.id, "number": c.number, "name": c.name, "unit": c.unit}, "rule": a.rule,
            "rule_label": RULES.get(a.rule, a.rule), "point_key": a.point_key, "point_label": a.point_label,
            "detected_on": a.detected_on.isoformat(), "value": a.value, "status": a.status, "status_label": ALARM_STATUS[a.status],
            "note": a.note, "by": _name(a.by), "acknowledged_at": _iso(a.acknowledged_at), "created_at": _iso(a.created_at),
            "quality_issue": qi or ({"id": a.quality_issue.id, "number": a.quality_issue.number, "status": a.quality_issue.status}
                                    if a.quality_issue else None)}


def list_alarms(db: Session, status: str | None = None, characteristic_id: int | None = None, mine: User | None = None,
                limit: int = 500) -> list[dict]:
    stmt = (select(SpcAlarm).options(joinedload(SpcAlarm.characteristic), selectinload(SpcAlarm.by), selectinload(SpcAlarm.quality_issue))
            .order_by(SpcAlarm.id.desc()).limit(limit))
    if status == "pending":
        stmt = stmt.where(SpcAlarm.status != "closed")
    elif status:
        stmt = stmt.where(SpcAlarm.status == status)
    if characteristic_id:
        stmt = stmt.where(SpcAlarm.characteristic_id == characteristic_id)
    if mine is not None:
        stmt = stmt.join(SpcCharacteristic, SpcAlarm.characteristic_id == SpcCharacteristic.id).where(SpcCharacteristic.owner_id == mine.id)
    return [alarm_out(a) for a in db.scalars(stmt).unique().all()]


def quality_draft(db: Session, aid: int) -> tuple[dict, dict]:
    """品質異常單來源：SPC 異常。"""
    from app.services import quality

    a = load_alarm(db, aid)
    c = load(db, a.characteristic_id)
    pts = points(db, c)
    res = analyze(db, c, pts)
    cap, lim = res["capability"], res["limits"]
    by_key = {p["key"]: p for p in res["points"]}
    p = by_key.get(a.point_key) or by_key.get(a.point_key.removeprefix("cpk:"))
    inc = [q for q in res["points"] if not q["excluded"] and not q["short"]]
    spec = _spec_text(c)
    lines = [f"管制項目 {c.number} {c.name}（{SOURCES[c.source]}）", f"判異規則：{RULES.get(a.rule, a.rule)}",
             f"異常點：{a.point_label}" + (f"，值 {a.value:g} {c.unit}" if a.value is not None and a.rule != "r8" else ""),
             f"規格：{spec or '—'}"]
    if lim:
        lines.append(f"管制界限：CL {lim['cl']:g}，UCL {lim['ucl']:g}，LCL {lim['lcl']:g}（{'凍結' if lim['source'] == 'frozen' else '自動'}）")
    lines.append("製程能力：" + "，".join(f"{k.upper()} {cap[k]:.2f}" for k in ("cp", "cpk", "pp", "ppk") if cap[k] is not None)
                 + f"（{cap['count']} 個值{'，資料不足' if not cap['enough'] else ''}）")
    if p:
        lines.append(f"相關紀錄：{p['ref']}" + (f"（廠商 {p['supplier']}）" if p["supplier"] else ""))
    lines.append("最近量測：" + "、".join(f"{q['label']} {q['x']:g}" for q in inc[-10:]))
    supplier = (p or {}).get("supplier") or c.supplier
    vendor = quality._vendor_by_name(db, supplier) if supplier else None
    category = {"inspection": "dimension", "assembly": "assembly", "calibration": "accuracy"}.get(c.source, "dimension")
    return ({"title": f"SPC 異常：{c.name}（{RULES.get(a.rule, a.rule)}）"[:200], "description": "\n".join(lines),
             "document_id": c.document_id, "vendor_id": vendor.id if vendor else None, "category": category,
             "responsibility": "vendor" if vendor else "unknown", "severity": "major" if a.rule in ("r1", "r7") else "minor",
             "lot_no": (p or {}).get("label", "")[:64] if c.source == "inspection" else ""},
            {"type": "spc_alarm", "id": a.id, "label": f"{c.number} {a.point_label}"[:100], "files": []})


def link_issue(db: Session, aid: int, issue_id: int) -> None:
    a = db.get(SpcAlarm, aid)
    if a:
        a.quality_issue_id = issue_id
        if a.status == "open":
            a.status, a.acknowledged_at = "acknowledged", utcnow()
            a.note = (a.note + "\n" if a.note else "") + "已開品質異常單"


# ---------------------------------------------------------------- 管制項目


def _spec_text(c: SpcCharacteristic) -> str:
    u = c.unit or ""
    if c.usl is not None and c.lsl is not None:
        return f"{c.lsl:g}～{c.usl:g} {u}".strip() + (f"（{c.nominal:g}）" if c.nominal is not None else "")
    if c.usl is not None:
        return f"≤ {c.usl:g} {u}".strip()
    if c.lsl is not None:
        return f"≥ {c.lsl:g} {u}".strip()
    return ""


def _next_number(db: Session) -> str:
    n = 0
    for (num,) in db.execute(select(SpcCharacteristic.number).where(SpcCharacteristic.number.like("SPC-%"))):
        m = re.fullmatch(r"SPC-(\d+)", num)
        if m:
            n = max(n, int(m.group(1)))
    return f"SPC-{n + 1:04d}"


def _latest_inspection_item(db: Session, document_id: int, key: str) -> tuple[InspectionItem, Inspection] | None:
    row = db.execute(select(InspectionItem, Inspection).join(Inspection, InspectionItem.inspection_id == Inspection.id)
                     .where(Inspection.document_id == document_id, InspectionItem.item_type == "variable", _inspection_match(key))
                     .order_by(Inspection.id.desc()).limit(1)).first()
    return (row[0], row[1]) if row else None


def _latest_check(db: Session, document_id: int, key: str, kinds: tuple[str, ...]) -> tuple[dict, dict] | None:
    seq, ck = _split_key(key)
    for r in db.scalars(select(AssemblyRecord).where(AssemblyRecord.document_id == document_id, AssemblyRecord.kind.in_(kinds))
                        .order_by(AssemblyRecord.id.desc()).limit(5)):
        for s in (r.snapshot or {}).get("steps") or []:
            if s.get("seq") == seq:
                c = next((c for c in s.get("checks") or [] if c.get("key") == ck), None)
                if c:
                    return s, c
    return None


def source_defaults(db: Session, source: str, document_id: int, key: str) -> dict:
    """從來源最近一次的規格帶入名稱、規格與子群組大小。"""
    from app.services import assembly, inspections

    doc = db.get(Document, document_id)
    if not doc:
        fail(404, "找不到文件")
    if source == "inspection":
        if not key.startswith(("b:", "n:")) or len(key) < 3:
            fail(422, "檢驗項目代碼不正確")
        found = _latest_inspection_item(db, document_id, key)
        if not found:
            fail(404, "這份文件找不到這個計量檢驗項目")
        it, x = found
        lo, hi = inspections.limits(it)
        name = f"{doc.full_number} " + (f"#{it.balloon} " if it.balloon else "") + it.characteristic
        return {"name": name.strip(), "nominal": it.nominal, "usl": hi, "lsl": lo, "unit": it.unit or "mm",
                "subgroup_size": max(1, min(MAX_SUBGROUP, x.sample_size or 1))}
    kinds = ("calibration",) if source == "calibration" else ("assembly", "final_test")
    found = _latest_check(db, document_id, key, kinds)
    if not found:
        fail(404, "這份指導書的紀錄找不到這個量測項")
    s, chk = found
    if chk.get("kind") not in assembly.NUMERIC:
        fail(422, "只有扭力或量測項目可以建立管制項目")
    lo, hi = assembly.limits(chk)
    return {"name": f"{doc.full_number} {s.get('title') or ('步驟 ' + str(s.get('seq')))}／{chk.get('label') or assembly.KINDS[chk['kind']]}",
            "nominal": chk.get("nominal"), "usl": hi, "lsl": lo, "unit": chk.get("unit") or "", "subgroup_size": 1}


def _apply(db: Session, c: SpcCharacteristic, data: dict, user: User) -> None:
    reset = False
    if "name" in data:
        c.name = str(data["name"] or "").strip()[:200]
    for k in ("nominal", "usl", "lsl"):
        if k in data:
            v = _num(data[k], {"nominal": "公稱值", "usl": "規格上限", "lsl": "規格下限"}[k])
            if v != getattr(c, k):
                setattr(c, k, v)
    if "unit" in data:
        c.unit = str(data["unit"] or "").strip()[:16]
    if "subgroup_size" in data:
        n = data["subgroup_size"]
        if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= MAX_SUBGROUP:
            fail(422, f"子群組大小要是 1～{MAX_SUBGROUP} 的整數")
        if c.source in ("assembly", "calibration") and n != 1:
            fail(422, "組裝與精度校正每台只有一個值，子群組大小固定為 1")
        if n != c.subgroup_size:
            reset = c.subgroup_size is not None
            c.subgroup_size = n
    if "baseline_size" in data:
        n = data["baseline_size"]
        if isinstance(n, bool) or not isinstance(n, int) or not MIN_LIMIT_POINTS <= n <= 500:
            fail(422, f"計算界限的組數要是 {MIN_LIMIT_POINTS}～500 的整數")
        c.baseline_size = n
    if "cpk_target" in data:
        t = _num(data["cpk_target"], "Cpk 目標")
        if t is None or not 0.5 <= t <= 5:
            fail(422, "Cpk 目標要在 0.5～5 之間")
        c.cpk_target = t
    if "rules" in data:
        rs = data["rules"]
        if not isinstance(rs, list) or any(r not in RULES for r in rs):
            fail(422, "判異規則不正確")
        c.rules = [r for r in RULES if r in rs]
    if "owner_id" in data:
        uid = data["owner_id"]
        if uid in (None, ""):
            c.owner_id = None
        else:
            u = db.get(User, uid) if isinstance(uid, int) else None
            if not u or not u.is_active:
                fail(422, "找不到負責人")
            c.owner_id = u.id
    if "kind_filter" in data:
        kf = str(data["kind_filter"] or "")
        allowed = INSPECTION_KINDS if c.source == "inspection" else ASSEMBLY_KINDS if c.source == "assembly" else {"": ""}
        if kf not in allowed:
            fail(422, "檢驗種類篩選不正確")
        if kf != c.kind_filter:
            c.kind_filter, reset = kf, True
    if "supplier" in data:
        sp = str(data["supplier"] or "").strip()[:200]
        if sp and c.source != "inspection":
            fail(422, "只有檢驗項目可以指定廠商")
        if sp != c.supplier:
            c.supplier, reset = sp, True
    if "note" in data:
        c.note = str(data["note"] or "").strip()[:2000]
    if c.usl is None and c.lsl is None:
        fail(422, "請至少填寫規格上限或下限")
    if c.usl is not None and c.lsl is not None and c.usl <= c.lsl:
        fail(422, "規格上限要大於下限")
    if reset and (c.baseline or {}).get("mode") == "frozen":
        c.baseline = {}


def create(db: Session, user: User, data: dict) -> SpcCharacteristic:
    _check_editor(user)
    cfg = get_config(db)
    source = data.get("source") or "manual"
    if source not in SOURCES:
        fail(422, "來源只能是檢驗項目、組裝／出廠檢驗、精度校正或手動輸入")
    c = SpcCharacteristic(source=source, number=_next_number(db), created_by_id=user.id, cpk_target=cfg["cpk_target"],
                          rules=list(cfg["rules"]), baseline={}, excluded={}, subgroup_size=1, baseline_size=25, kind_filter="",
                          supplier="", unit="mm", owner_id=user.id)
    body = dict(data)
    if source != "manual":
        doc_id, key = body.get("document_id"), str(body.get("match_key") or "").strip()
        if not isinstance(doc_id, int) or not key:
            fail(422, "請指定文件與量測項")
        c.document_id, c.match_key = doc_id, key[:240]
        body = {**source_defaults(db, source, doc_id, key), **{k: v for k, v in body.items() if v not in (None, "")}}
        dup = db.scalar(select(SpcCharacteristic).where(
            SpcCharacteristic.source == source, SpcCharacteristic.document_id == doc_id, SpcCharacteristic.match_key == c.match_key,
            SpcCharacteristic.kind_filter == str(body.get("kind_filter") or ""),
            SpcCharacteristic.supplier == str(body.get("supplier") or "").strip()))
        if dup:
            fail(409, f"這個量測項已經有管制項目 {dup.number}")
    else:
        if not str(body.get("name") or "").strip():
            fail(422, "請填寫名稱")
        if isinstance(body.get("document_id"), int):
            if not db.get(Document, body["document_id"]):
                fail(404, "找不到文件")
            c.document_id = body["document_id"]
    c.subgroup_size = None  # 讓 _apply 不把第一次設定當成變更
    body.setdefault("subgroup_size", 1)
    _apply(db, c, {k: v for k, v in body.items() if k not in ("source", "document_id", "match_key")}, user)
    if not c.name:
        fail(422, "請填寫名稱")
    db.add(c)
    db.flush()
    audit.log(db, user, "spc_create", "spc_characteristic", c.id, number=c.number, source=source, match_key=c.match_key)
    if source != "manual":
        evaluate(db, c, cfg, notify_users=False)
    return c


def update(db: Session, user: User, c: SpcCharacteristic, data: dict) -> SpcCharacteristic:
    _check_editor(user)
    before = {"usl": c.usl, "lsl": c.lsl, "subgroup_size": c.subgroup_size, "cpk_target": c.cpk_target, "rules": c.rules}
    _apply(db, c, data, user)
    db.flush()
    audit.log(db, user, "spc_update", "spc_characteristic", c.id, before=before,
              after={"usl": c.usl, "lsl": c.lsl, "subgroup_size": c.subgroup_size, "cpk_target": c.cpk_target, "rules": c.rules})
    return c


def set_status(db: Session, user: User, c: SpcCharacteristic, status: str) -> SpcCharacteristic:
    _check_editor(user)
    if status not in STATUS:
        fail(422, "狀態只能是啟用或暫停")
    c.status = status
    db.flush()
    audit.log(db, user, "spc_status", "spc_characteristic", c.id, status=status)
    return c


def delete(db: Session, user: User, c: SpcCharacteristic) -> None:
    if user.role != Role.admin:
        fail(403, "只有管理員可以刪除管制項目")
    audit.log(db, user, "spc_delete", "spc_characteristic", c.id, number=c.number)
    db.delete(c)
    db.flush()


def freeze(db: Session, user: User, c: SpcCharacteristic) -> SpcCharacteristic:
    """以目前自動計算的界限凍結。"""
    _check_editor(user)
    c.baseline = {}
    res = analyze(db, c, points(db, c))
    lim = res["limits"]
    if not lim:
        fail(422, f"至少要有 {MIN_LIMIT_POINTS} 組未排除的資料才能凍結管制界限")
    c.baseline = {"mode": "frozen", **{k: lim[k] for k in ("cl", "ucl", "lcl", "r_cl", "r_ucl", "r_lcl", "sigma", "based_on")},
                  "at": utcnow().isoformat(), "by": _name(user)}
    db.flush()
    audit.log(db, user, "spc_freeze", "spc_characteristic", c.id, cl=lim["cl"], ucl=lim["ucl"], lcl=lim["lcl"], based_on=lim["based_on"])
    return c


def unfreeze(db: Session, user: User, c: SpcCharacteristic) -> SpcCharacteristic:
    _check_editor(user)
    c.baseline = {}
    db.flush()
    audit.log(db, user, "spc_recalc", "spc_characteristic", c.id)
    return c


def exclude(db: Session, user: User, c: SpcCharacteristic, key: str, reason: str) -> SpcCharacteristic:
    _check_editor(user)
    reason = (reason or "").strip()
    if not reason:
        fail(422, "排除點要說明原因")
    if not any(p["key"] == key for p in points(db, c)):
        fail(404, "找不到這個量測點")
    c.excluded = {**(c.excluded or {}), key: {"reason": reason[:500], "by": _name(user), "at": utcnow().isoformat()}}
    db.flush()
    audit.log(db, user, "spc_exclude", "spc_characteristic", c.id, key=key, reason=reason)
    return c


def include(db: Session, user: User, c: SpcCharacteristic, key: str) -> SpcCharacteristic:
    _check_editor(user)
    ex = dict(c.excluded or {})
    if key not in ex:
        fail(404, "這個點沒有被排除")
    ex.pop(key)
    c.excluded = ex
    db.flush()
    audit.log(db, user, "spc_include", "spc_characteristic", c.id, key=key)
    return c


# ---------------------------------------------------------------- 手動點與匯入


def _point_values(c: SpcCharacteristic, vals) -> list[float]:
    n = _n(c)
    if not isinstance(vals, list):
        fail(422, "請輸入量測值")
    out = [_num(v, "量測值") for v in vals if v not in (None, "")]
    if len(out) != n:
        fail(422, f"每組要有 {n} 個量測值")
    return out


def add_point(db: Session, user: User, c: SpcCharacteristic, data: dict) -> SpcPoint:
    _check_editor(user)
    if c.source != "manual":
        fail(422, "只有手動輸入的管制項目可以新增量測點")
    on = _date(data.get("measured_on"), "量測") or today()
    p = SpcPoint(characteristic_id=c.id, label=str(data.get("label") or "").strip()[:100], measured_on=on,
                 values=_point_values(c, data.get("values")), note=str(data.get("note") or "").strip()[:255], by_id=user.id)
    db.add(p)
    db.flush()
    audit.log(db, user, "spc_point_add", "spc_characteristic", c.id, point=p.id, values=p.values)
    evaluate(db, c)
    return p


def delete_point(db: Session, user: User, c: SpcCharacteristic, pid: int) -> None:
    p = db.get(SpcPoint, pid)
    if not p or p.characteristic_id != c.id:
        fail(404, "找不到量測點")
    if not (user.role == Role.admin or (p.by_id == user.id and _is_editor(user))):
        fail(403, "只能刪除自己新增的量測點")
    audit.log(db, user, "spc_point_delete", "spc_characteristic", c.id, point=p.id, values=p.values)
    db.delete(p)
    db.flush()


def import_excel(db: Session, user: User, c: SpcCharacteristic, data: bytes, apply: bool = False) -> dict:
    """匯入量測點：第一列標題，欄位為 日期、標籤、值1…值n、備註。apply=False 只檢查。"""
    from openpyxl import load_workbook

    _check_editor(user)
    if c.source != "manual":
        fail(422, "只有手動輸入的管制項目可以匯入量測點")
    try:
        ws = load_workbook(io.BytesIO(data), read_only=True, data_only=True).worksheets[0]
    except Exception:  # 不是 Excel 檔
        fail(422, "無法讀取 Excel 檔")
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        fail(422, "檔案是空的")
    head = [str(h or "").strip() for h in rows[0]]
    if "日期" not in head:
        fail(422, "第一列要有「日期」欄")
    di = head.index("日期")
    li = head.index("標籤") if "標籤" in head else None
    ni = head.index("備註") if "備註" in head else None
    vi = [i for i, h in enumerate(head) if re.fullmatch(r"值\s*\d*", h)]
    if not vi:
        fail(422, "第一列要有「值1」等量測值欄")
    out = {"rows": [], "ok": 0, "errors": 0, "applied": False}
    good = []
    for r, raw in enumerate(rows[1:], start=2):
        raw = list(raw) + [None] * (len(head) - len(raw))
        if all(v in (None, "") for v in raw):
            continue
        row = {"row": r, "date": None, "label": "", "values": [], "error": ""}
        try:
            on = _date(raw[di], "")
            if not on:
                fail(422, "缺少日期")
            vals = _point_values(c, [raw[i] for i in vi])
            row.update(date=on.isoformat(), label=str(raw[li] or "").strip()[:100] if li is not None else "", values=vals)
            good.append((on, row["label"], vals, str(raw[ni] or "").strip()[:255] if ni is not None else ""))
            out["ok"] += 1
        except VersioningError as e:
            row["error"] = e.message or "格式不正確"
            out["errors"] += 1
        out["rows"].append(row)
    if apply:
        if out["errors"]:
            fail(422, f"有 {out['errors']} 列有錯誤，請修正後再匯入")
        if not good:
            fail(422, "沒有可匯入的資料")
        for on, label, vals, note in good:
            db.add(SpcPoint(characteristic_id=c.id, label=label, measured_on=on, values=vals, note=note, by_id=user.id))
        db.flush()
        audit.log(db, user, "spc_import", "spc_characteristic", c.id, rows=len(good))
        evaluate(db, c)
        out["applied"] = True
    return out


# ---------------------------------------------------------------- 輸出


def brief(c: SpcCharacteristic, res: dict | None = None, open_alarms: int = 0, special: str = "") -> dict:
    cap = (res or {}).get("capability") or {}
    d = c.document
    return {"id": c.id, "number": c.number, "name": c.name, "source": c.source, "source_label": SOURCES[c.source],
            "document": {"id": d.id, "full_number": d.full_number, "title": d.title} if d else None, "match_key": c.match_key,
            "kind_filter": c.kind_filter, "supplier": c.supplier, "nominal": c.nominal, "usl": c.usl, "lsl": c.lsl, "unit": c.unit,
            "spec_text": _spec_text(c), "subgroup_size": _n(c), "status": c.status, "status_label": STATUS[c.status],
            "owner": {"id": c.owner.id, "name": _name(c.owner)} if c.owner else None, "cpk_target": c.cpk_target,
            "cpk": cap.get("cpk"), "ppk": cap.get("ppk"), "count": cap.get("count", 0), "enough": cap.get("enough", False),
            "cpk_low": cap.get("low", False), "open_alarms": open_alarms, "frozen": (c.baseline or {}).get("mode") == "frozen",
            "special": special}


def _open_counts(db: Session) -> dict[int, int]:
    return dict(db.execute(select(SpcAlarm.characteristic_id, func.count()).where(SpcAlarm.status == "open")
                           .group_by(SpcAlarm.characteristic_id)).all())


def search(db: Session, source: str | None = None, status: str | None = None, alarm: bool = False, low: bool = False,
           owner_id: int | None = None, q: str = "", document_id: int | None = None) -> list[dict]:
    cfg = get_config(db)
    stmt = (select(SpcCharacteristic).options(selectinload(SpcCharacteristic.document), selectinload(SpcCharacteristic.owner))
            .order_by(SpcCharacteristic.number))
    if source:
        stmt = stmt.where(SpcCharacteristic.source == source)
    if status:
        stmt = stmt.where(SpcCharacteristic.status == status)
    if owner_id:
        stmt = stmt.where(SpcCharacteristic.owner_id == owner_id)
    if document_id:
        stmt = stmt.where(SpcCharacteristic.document_id == document_id)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(SpcCharacteristic.name.ilike(like) | SpcCharacteristic.number.ilike(like))
    from app.services import control_plans

    oc = _open_counts(db)
    sp = control_plans.special_index(db)
    out = []
    for c in db.scalars(stmt).all():
        if alarm and not oc.get(c.id):
            continue
        b = brief(c, analyze(db, c, points(db, c), cfg), oc.get(c.id, 0), sp.get((c.document_id, c.match_key), ""))
        if low and not b["cpk_low"]:
            continue
        out.append(b)
    return out


def by_document(db: Session, document_id: int) -> list[dict]:
    """文件的管制項目（檢驗單頁與指導書頁用來顯示 SPC 連結）。"""
    return [{"id": c.id, "number": c.number, "source": c.source, "match_key": c.match_key, "kind_filter": c.kind_filter,
             "supplier": c.supplier, "status": c.status}
            for c in db.scalars(select(SpcCharacteristic).where(SpcCharacteristic.document_id == document_id)
                                .order_by(SpcCharacteristic.number))]


def detail(db: Session, c: SpcCharacteristic, user: User, since: date | None = None, until: date | None = None, supplier: str = "",
           gauge_id: int | None = None) -> dict:
    cfg = get_config(db)
    allp = points(db, c)
    pts = filter_points(allp, since, until, supplier, gauge_id)
    res = analyze(db, c, pts, cfg)
    gids = sorted({p["gauge_id"] for p in allp if p["gauge_id"]})
    gauges = {g.id: g for g in db.scalars(select(Gauge).where(Gauge.id.in_(gids)))} if gids else {}
    for p in res["points"]:
        g = gauges.get(p["gauge_id"])
        p["gauge"] = g.number if g else ""
    from app.services import control_plans

    oc = _open_counts(db)
    special = control_plans.special_map(db, c.document_id).get(c.match_key, "") if c.document_id else ""
    return {**brief(c, res, oc.get(c.id, 0), special), **res, "baseline_size": c.baseline_size, "rules": c.rules or [], "note": c.note,
            "rule_labels": RULES, "created_by": _name(c.created_by), "created_at": _iso(c.created_at),
            "filters": {"suppliers": sorted({p["supplier"] for p in allp if p["supplier"]}),
                        "gauges": [{"id": g.id, "number": g.number, "name": g.name} for g in gauges.values()]},
            "alarms": list_alarms(db, characteristic_id=c.id, limit=200),
            "can_edit": _is_editor(user), "can_handle": _is_editor(user) or c.owner_id == user.id,
            "can_delete": user.role == Role.admin, "user_id": user.id}


def suggestions(db: Session) -> list[dict]:
    """資料達 5 組以上、尚未建立管制項目的檢驗項目與量測項。"""
    from app.services import assembly, inspections

    have = {(c.source, c.document_id, c.match_key) for c in db.scalars(select(SpcCharacteristic))}
    groups: dict[tuple, dict] = {}
    rows = db.execute(select(Inspection.document_id, InspectionItem.balloon, InspectionItem.characteristic,
                             func.count(func.distinct(Inspection.id)), func.max(InspectionItem.id))
                      .join(Inspection, InspectionItem.inspection_id == Inspection.id)
                      .where(Inspection.status == "completed", InspectionItem.item_type == "variable")
                      .group_by(Inspection.document_id, InspectionItem.balloon, InspectionItem.characteristic)).all()
    for doc_id, balloon, ch, cnt, last in rows:
        key = f"b:{balloon}" if balloon else f"n:{ch}"
        g = groups.setdefault(("inspection", doc_id, key), {"count": 0, "last": 0})
        g["count"] += cnt
        g["last"] = max(g["last"], last)
    rows = db.execute(select(AssemblyRecord.document_id, AssemblyRecord.kind, AssemblyEntry.step_seq, AssemblyEntry.check_key,
                             func.count(), func.max(AssemblyRecord.id))
                      .join(AssemblyRecord, AssemblyEntry.record_id == AssemblyRecord.id).where(AssemblyEntry.value.is_not(None))
                      .group_by(AssemblyRecord.document_id, AssemblyRecord.kind, AssemblyEntry.step_seq, AssemblyEntry.check_key)).all()
    for doc_id, kind, seq, ck, cnt, last in rows:
        src = "calibration" if kind == "calibration" else "assembly"
        g = groups.setdefault((src, doc_id, f"{seq}:{ck}"), {"count": 0, "last": 0})
        g["count"] += cnt
        g["last"] = max(g["last"], last)
    cand = {k: v for k, v in groups.items() if v["count"] >= SUGGEST_MIN and k not in have}
    if not cand:
        return []
    docs = {d.id: d for d in db.scalars(select(Document).where(Document.id.in_({k[1] for k in cand})))}
    items = {it.id: it for it in db.scalars(select(InspectionItem).where(InspectionItem.id.in_(
        [v["last"] for k, v in cand.items() if k[0] == "inspection"])))}
    recs = {r.id: r for r in db.scalars(select(AssemblyRecord).where(AssemblyRecord.id.in_(
        [v["last"] for k, v in cand.items() if k[0] != "inspection"])))}
    out = []
    for (src, doc_id, key), v in cand.items():
        d = docs.get(doc_id)
        if not d:
            continue
        label, spec, unit = "", "", ""
        if src == "inspection":
            it = items.get(v["last"])
            if it:
                label = (f"#{it.balloon} " if it.balloon else "") + it.characteristic
                lo, hi = inspections.limits(it)
                unit = it.unit
                spec = f"{lo:g}～{hi:g} {unit}" if lo is not None else ""
        else:
            r = recs.get(v["last"])
            seq, ck = _split_key(key)
            s = next((s for s in ((r.snapshot or {}).get("steps") or [] if r else []) if s.get("seq") == seq), None)
            chk = next((x for x in (s or {}).get("checks") or [] if x.get("key") == ck), None)
            if not chk or chk.get("kind") not in assembly.NUMERIC:
                continue
            label = f"{s.get('title') or ('步驟 ' + str(seq))}／{chk.get('label') or assembly.KINDS[chk['kind']]}"
            spec = assembly.spec_text(chk)
            unit = chk.get("unit") or ""
        out.append({"source": src, "source_label": SOURCES[src], "document": {"id": d.id, "full_number": d.full_number, "title": d.title},
                    "match_key": key, "label": label, "spec_text": spec, "unit": unit, "count": v["count"]})
    out.sort(key=lambda s: (-s["count"], s["document"]["full_number"], s["match_key"]))
    return out


def vendor_capability(db: Session, cfg: dict | None = None) -> list[dict]:
    """進料／首件檢驗的管制項目依廠商計算 Cpk。"""
    from app.services import quality

    cfg = cfg or get_config(db)
    by_sup: dict[str, list[dict]] = {}
    for c in db.scalars(select(SpcCharacteristic).where(SpcCharacteristic.source == "inspection", SpcCharacteristic.status == "active")
                        .order_by(SpcCharacteristic.number)):
        pts = points(db, c)
        sups = sorted({p["supplier"] for p in pts if p["supplier"]})
        for s in sups:
            res = analyze(db, c, [p for p in pts if p["supplier"] == s], cfg)
            cap = res["capability"]
            by_sup.setdefault(s, []).append({"characteristic": {"id": c.id, "number": c.number, "name": c.name}, "count": cap["count"],
                                             "enough": cap["enough"], "cpk": cap["cpk"], "ppk": cap["ppk"], "target": c.cpk_target,
                                             "low": cap["low"], "out_of_spec": cap["out_of_spec"]})
    out = []
    for s, items in by_sup.items():
        v = quality._vendor_by_name(db, s)
        ev = [i for i in items if i["enough"] and i["cpk"] is not None]
        out.append({"supplier": s, "vendor": {"id": v.id, "name": v.name, "code": v.code} if v else None, "items": items,
                    "cpk_items": len(ev), "cpk_low": sum(1 for i in ev if i["low"]),
                    "worst_cpk": min((i["cpk"] for i in ev), default=None)})
    out.sort(key=lambda e: (-e["cpk_low"], e["worst_cpk"] if e["worst_cpk"] is not None else 99, e["supplier"]))
    return out


def counts_for(db: Session, user: User) -> dict:
    stmt = select(func.count()).select_from(SpcAlarm).where(SpcAlarm.status == "open")
    if _is_manager(db, user):
        return {"spc_alarms": db.scalar(stmt) or 0}
    n = db.scalar(stmt.join(SpcCharacteristic, SpcAlarm.characteristic_id == SpcCharacteristic.id)
                  .where(SpcCharacteristic.owner_id == user.id)) or 0
    return {"spc_alarms": n}


def weekly_digest(db: Session, now: date | None = None, cfg: dict | None = None) -> int:
    """每週一寄 SPC 每週摘要給 SPC 群組（站內通知＋Email），一週一次。"""
    now = now or today()
    cfg = cfg or get_config(db)
    if not cfg["weekly_digest"] or now.weekday() != 0:
        return 0
    row = db.get(SystemSetting, STATE_KEY)
    state = dict(row.value) if row else {}
    if state.get("last_digest") == now.isoformat():
        return 0
    new = db.scalars(select(SpcAlarm).where(SpcAlarm.detected_on >= now - timedelta(days=7), SpcAlarm.detected_on < now)
                     .options(joinedload(SpcAlarm.characteristic))).unique().all()
    pending = db.scalar(select(func.count()).select_from(SpcAlarm).where(SpcAlarm.status == "open")) or 0
    low = [b for b in search(db, status="active") if b["cpk_low"]]
    row = row or SystemSetting(key=STATE_KEY)
    row.value = {**state, "last_digest": now.isoformat()}
    db.add(row)
    if not new and not pending and not low:
        db.flush()
        return 0
    lines = [f"上週新異常 {len(new)} 筆，未處理 {pending} 筆，Cpk 不足 {len(low)} 項。"]
    if new:
        lines.append("\n上週新異常：")
        lines += [f"- {a.characteristic.number} {a.characteristic.name}：{RULES.get(a.rule, a.rule)}（{a.point_label}）" for a in new[:15]]
    if low:
        lines.append("\nCpk 不足：")
        lines += [f"- {b['number']} {b['name']}：Cpk {b['cpk']:.2f}（目標 {b['cpk_target']:g}）" for b in low[:15]]
    start = now - timedelta(days=7)
    notify(db, _managers(db, cfg), f"SPC 每週摘要（{start.isoformat()} 起）", "\n".join(lines), "/spc")
    db.flush()
    return 1


def daily(db: Session, now: date | None = None) -> dict:
    cfg = get_config(db)
    n = 0
    for c in _chars_for(db):
        n += len(evaluate(db, c, cfg))
    d = weekly_digest(db, now, cfg)
    db.flush()
    return {"spc_alarms": n, "spc_digest": d}


# ---------------------------------------------------------------- Excel 與 PDF


def export_excel(db: Session, c: SpcCharacteristic, **filters) -> bytes:
    from openpyxl import Workbook

    from app.services.ecn_effectivity import _sheet

    pts = filter_points(points(db, c), **filters)
    res = analyze(db, c, pts)
    n = res["n"]
    wb = Workbook()
    xl, rl = ("X̄", "R") if res["mode"] == "xbar_r" else ("I", "MR")
    _sheet(wb, "點資料", ["日期", "標籤", *[f"值{i + 1}" for i in range(n)], xl, rl, "排除", "原因", "廠商", "紀錄", "判異"], [
        [p["date"], p["label"], *(p["values"] + [None] * (n - len(p["values"]))), p["x"], p["r"], "是" if p["excluded"] or p["short"] else "",
         p["exclude_reason"], p["supplier"], p["ref"] or "", "、".join(RULES[r] for r in p["rules"])] for p in res["points"]],
        [12, 16, *[10] * n, 10, 10, 6, 20, 16, 16, 30], first=True)
    lim, cap = res["limits"] or {}, res["capability"]
    rows = [["管制項目", f"{c.number} {c.name}"], ["來源", SOURCES[c.source]], ["規格", _spec_text(c)], ["子群組大小", n],
            ["管制圖", "X̄-R" if res["mode"] == "xbar_r" else "I-MR"],
            ["管制界限", "凍結" if lim.get("source") == "frozen" else "自動" if lim else "資料不足"]]
    for k, label in (("cl", "中心線 CL"), ("ucl", "UCL"), ("lcl", "LCL"), ("r_cl", f"{rl} 中心線"), ("r_ucl", f"{rl} UCL")):
        rows.append([label, lim.get(k)])
    for k, label in (("count", "值的個數"), ("mean", "平均"), ("std", "整體標準差"), ("sigma_within", "組內 σ"), ("cp", "Cp"),
                     ("cpk", "Cpk"), ("pp", "Pp"), ("ppk", "Ppk"), ("out_of_spec", "超規格數"), ("ppm", "估計不良 ppm")):
        rows.append([label, cap.get(k)])
    rows.append(["Cpk 目標", c.cpk_target])
    rows.append(["判定", "資料不足" if not cap["enough"] else ("Cpk 不足" if cap["low"] else "符合目標")])
    _sheet(wb, "計算結果", ["項目", "值"], rows, [18, 30])
    al = list_alarms(db, characteristic_id=c.id)
    _sheet(wb, "異常", ["發生日", "規則", "點", "值", "狀態", "說明", "品質異常單"], [
        [a["detected_on"], a["rule_label"], a["point_label"], a["value"], a["status_label"], a["note"],
         a["quality_issue"]["number"] if a["quality_issue"] else ""] for a in al], [12, 28, 20, 10, 8, 40, 14])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def report_pdf(db: Session, c: SpcCharacteristic, **filters) -> bytes:
    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas

    from app.services import watermark

    pts = filter_points(points(db, c), **filters)
    res = analyze(db, c, pts)
    lim, cap = res["limits"], res["capability"]
    font = watermark._font_name(watermark.font_path())
    buf = io.BytesIO()
    cv = canvas.Canvas(buf, pagesize=A4)
    cv.setTitle(f"SPC 報告 {c.number}")
    W, H = A4
    x0, y = 18 * mm, H - 20 * mm
    cv.setFont(font, 15)
    cv.drawString(x0, y, f"SPC 報告　{c.number} {c.name}"[:60])
    y -= 8 * mm
    cv.setFont(font, 9)
    info = [f"來源：{SOURCES[c.source]}" + (f"　文件：{c.document.full_number}" if c.document else ""),
            f"規格：{_spec_text(c) or '—'}　子群組：{res['n']}　管制圖：{'X̄-R' if res['mode'] == 'xbar_r' else 'I-MR'}"
            f"　輸出日：{today().isoformat()}"]
    if lim:
        info.append(f"管制界限（{'凍結' if lim['source'] == 'frozen' else '自動'}，{lim['based_on']} 組）："
                    f"CL {lim['cl']:g}　UCL {lim['ucl']:g}　LCL {lim['lcl']:g}")
    else:
        info.append(f"管制界限：資料不足（至少 {MIN_LIMIT_POINTS} 組）")

    def f(v, nd=2):
        return "—" if v is None else f"{v:.{nd}f}"

    info.append(f"值 {cap['count']} 個　平均 {f(cap['mean'], 4)}　整體 σ {f(cap['std'], 4)}　組內 σ {f(cap['sigma_within'], 4)}")
    info.append(f"Cp {f(cap['cp'])}　Cpk {f(cap['cpk'])}　Pp {f(cap['pp'])}　Ppk {f(cap['ppk'])}　超規格 {cap['out_of_spec']}　"
                f"估計不良 {f(cap['ppm'], 0)} ppm　目標 Cpk {c.cpk_target:g}"
                + ("（資料不足）" if not cap["enough"] else "（Cpk 不足）" if cap["low"] else ""))
    for line in info:
        cv.drawString(x0, y, line)
        y -= 5.5 * mm
    inc = [p for p in res["points"] if not p["excluded"] and not p["short"]]

    def chart(top, height, key, cl, ucl, lcl, title, spec=None):
        w = W - 2 * x0
        vals = [p[key] for p in inc if p[key] is not None]
        if not vals:
            return
        ref = [v for v in (cl, ucl, lcl) if v is not None] + [v for v in (spec or []) if v is not None]
        lo, hi = min(vals + ref), max(vals + ref)
        if hi - lo < 1e-12:
            lo, hi = lo - 1, hi + 1
        pad = (hi - lo) * 0.08
        lo, hi = lo - pad, hi + pad
        bottom = top - height
        cv.setFont(font, 9)
        cv.setFillColor(HexColor("#222222"))
        cv.drawString(x0, top + 2 * mm, title)
        cv.setStrokeColor(HexColor("#bbbbbb"))
        cv.setLineWidth(0.4)
        cv.rect(x0, bottom, w, height)

        def ys(v):
            return bottom + (v - lo) / (hi - lo) * height

        def xs(i):
            return x0 + 4 * mm + (w - 8 * mm) * (i / max(1, len(inc) - 1))

        for v, color, dash, label in ((cl, "#555555", None, "CL"), (ucl, "#c0392b", (3, 2), "UCL"), (lcl, "#c0392b", (3, 2), "LCL"),
                                      *[(s, "#8e44ad", (1, 2), n) for s, n in zip(spec or [], ("USL", "LSL"))]):
            if v is None:
                continue
            cv.setStrokeColor(HexColor(color))
            cv.setDash(*(dash or (1, 0)))
            cv.line(x0, ys(v), x0 + w, ys(v))
            cv.setFillColor(HexColor(color))
            cv.setFont(font, 6.5)
            cv.drawRightString(x0 + w - 1 * mm, ys(v) + 1, f"{label} {v:g}")
        cv.setDash(1, 0)
        cv.setStrokeColor(HexColor("#2a6fdb"))
        cv.setLineWidth(0.9)
        prev = None
        for i, p in enumerate(inc):
            if p[key] is None:
                prev = None
                continue
            pt = (xs(i), ys(p[key]))
            if prev:
                cv.line(*prev, *pt)
            prev = pt
        for i, p in enumerate(inc):
            if p[key] is None:
                continue
            bad = bool(p["rules"]) if key == "x" else "r6" in p["rules"]
            cv.setFillColor(HexColor("#c0392b" if bad else "#2a6fdb"))
            cv.circle(xs(i), ys(p[key]), 1.6 if not bad else 2.2, stroke=0, fill=1)

    top = y - 6 * mm
    lim = lim or {}
    xl, rl = ("X̄", "R") if res["mode"] == "xbar_r" else ("I", "MR")
    chart(top, 70 * mm, "x", lim.get("cl"), lim.get("ucl"), lim.get("lcl"), f"{xl} 管制圖", [c.usl, c.lsl])
    top -= 82 * mm
    chart(top, 40 * mm, "r", lim.get("r_cl"), lim.get("r_ucl"), lim.get("r_lcl"), f"{rl} 管制圖")
    y = top - 50 * mm
    cv.setFillColor(HexColor("#222222"))
    cv.setFont(font, 10)
    cv.drawString(x0, y, "異常")
    y -= 5.5 * mm
    cv.setFont(font, 8)
    al = list_alarms(db, characteristic_id=c.id, limit=30)
    if not al:
        cv.drawString(x0, y, "無")
    for a in al:
        if y < 15 * mm:
            cv.showPage()
            cv.setFont(font, 8)
            y = H - 20 * mm
        qi = f"　品質異常單 {a['quality_issue']['number']}" if a["quality_issue"] else ""
        cv.drawString(x0, y, f"{a['detected_on']}　{a['rule_label']}　{a['point_label']}　{a['status_label']}{qi}"[:110])
        y -= 4.8 * mm
    cv.showPage()
    cv.save()
    return buf.getvalue()

"""滾齒凸輪預壓調整紀錄（P99）。

- 機種一份預壓規格：偏心套偏心量 e、刻度、轉盤滾子節圓半徑 R、壓力角 α、量錶半徑 r、凸輪軸向係數；
  量測位置數；各量測項目的容許值（可設選填）
- 機台的預壓調整紀錄（組裝或回廠重調），依回合記錄偏心套角度、凸輪軸向位置與量測值：
  - 各位置背隙（量錶 µm 換算角秒：θ″＝δ ÷ r × 206265）
  - 各位置輸入軸啟動扭矩（N·cm）
  - 輸出軸扭轉剛性（扭矩與角位移，最小平方斜率）、軸承摩擦扭矩、試運轉溫升
- 偏心套：中心距 a(φ)＝e·cos φ（φ＝0° 為中心距最大），Δa＝e·(cos φ₁ − cos φ₀)
- 理論係數：背隙變化 Δj″ ≈ 2·Δa·tan α ÷ R × 206265；軸向位置用規格的 ″/mm
- 同機種歷史回歸：已接受紀錄相鄰回合的（Δa、Δ軸向）→（Δ平均背隙、Δ平均扭矩），
  資料 ≥ 6 組且 R² ≥ 0.5 時改用回歸係數
- 組裝紀錄（P75）的「預壓調整」檢查項：紀錄接受後自動填入；服務工單（P77）可建立回廠重調紀錄
"""

from __future__ import annotations

import io
import math

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    AssemblyRecord,
    CalcRun,
    Document,
    Machine,
    PreloadRecord,
    PreloadRound,
    PreloadSpec,
    Role,
    ServiceOrder,
    User,
    utcnow,
)
from app.services import audit, i18n
from app.services.versioning import VersioningError

RAD2SEC = 206264.806
STATUS = {"open": "調整中", "accepted": "已接受", "cancelled": "已作廢"}
KIND = {"assembly": "組裝", "service": "回廠重調"}
JUDGE = {"pass": "合格", "fail": "不合格", "incomplete": "未完成"}
RESULTS = {"pass": "合格", "deviation": "特採"}
ITEMS = {
    "backlash": "各位置背隙",
    "start_torque": "輸入軸啟動扭矩",
    "stiffness": "輸出軸扭轉剛性",
    "bearing_torque": "軸承摩擦扭矩",
    "temp_rise": "試運轉溫升",
}
UNITS = {"backlash": "″", "start_torque": "N·cm", "stiffness": "N·m/arcmin", "bearing_torque": "N·m", "temp_rise": "°C"}
# 每個項目可以設定的容許值
LIMIT_KEYS = {
    "backlash": ("max", "spread"),
    "start_torque": ("min", "max", "spread"),
    "stiffness": ("min",),
    "bearing_torque": ("min", "max"),
    "temp_rise": ("max",),
}
DEFAULT_GEOMETRY = {"R": 80.0, "alpha": 30.0, "ecc": 0.1, "scale_deg": 5.0, "indicator_r": 100.0, "axial_coef": None, "target_ratio": 0.6}
DEFAULT_ITEMS = {
    "backlash": {"enabled": True, "required": True, "max": 10.0, "spread": 4.0},
    "start_torque": {"enabled": True, "required": True, "min": 20.0, "max": 60.0, "spread": 20.0},
    "stiffness": {"enabled": True, "required": False, "min": 100.0},
    "bearing_torque": {"enabled": True, "required": False, "min": None, "max": 15.0},
    "temp_rise": {"enabled": True, "required": False, "max": 20.0},
}
MIN_HISTORY = 6
MIN_R2 = 0.5
LOW_SENS_DEG = 20.0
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
        fail(403, "只有工程師與管理員可以處理預壓調整")


def _r(x: float | None, d: int = 3) -> float | None:
    return None if x is None else round(float(x), d)


# ---------------------------------------------------------------- 規格


def clean_geometry(raw: dict | None) -> dict:
    raw = raw or {}
    g = {}
    for k, label in (("R", "轉盤滾子節圓半徑 R"), ("alpha", "壓力角 α"), ("ecc", "偏心套偏心量 e"),
                     ("scale_deg", "偏心套刻度每格角度"), ("indicator_r", "量錶半徑 r")):
        v = _num(raw.get(k, DEFAULT_GEOMETRY[k]), label)
        if v is None or v <= 0:
            fail(422, f"{label}要大於 0")
        g[k] = v
    if g["alpha"] >= 80:
        fail(422, "壓力角 α 要小於 80°")
    g["axial_coef"] = _num(raw.get("axial_coef"), "凸輪軸向係數")
    tr = _num(raw.get("target_ratio", DEFAULT_GEOMETRY["target_ratio"]), "目標背隙比例")
    if tr is None or not 0.1 <= tr <= 1:
        fail(422, "目標背隙比例要在 0.1～1 之間")
    g["target_ratio"] = tr
    return g


def clean_items(raw: dict | None) -> dict:
    raw = raw or {}
    out = {}
    for k, label in ITEMS.items():
        src = raw.get(k) if k in raw else DEFAULT_ITEMS[k]
        src = src or {}
        it = {"enabled": bool(src.get("enabled", True)), "required": bool(src.get("required", False))}
        for lk in LIMIT_KEYS[k]:
            it[lk] = _num(src.get(lk), f"{label}的容許值")
        if it.get("min") is not None and it.get("max") is not None and it["min"] > it["max"]:
            fail(422, f"{label}的下限不能大於上限")
        if not it["enabled"]:
            it["required"] = False
        out[k] = it
    if not out["backlash"]["enabled"] and not out["start_torque"]["enabled"]:
        fail(422, "背隙與啟動扭矩至少要量一項")
    return out


def clean_positions(v) -> int:
    n = int(_num(v, "量測位置數") or 8)
    if not 2 <= n <= 36:
        fail(422, "量測位置數要在 2～36 之間")
    return n


def theory_coef(g: dict) -> float:
    """中心距每變化 1 mm，背隙變化的角秒數。"""
    return 2 * math.tan(math.radians(g["alpha"])) / g["R"] * RAD2SEC


def load_model(db: Session, model_id: int) -> Document:
    d = db.get(Document, model_id)
    if not d:
        fail(404, "找不到機種文件")
    return d


def get_spec(db: Session, model_id: int) -> PreloadSpec | None:
    return db.scalar(select(PreloadSpec).where(PreloadSpec.model_document_id == model_id))


def defaults() -> dict:
    return {"geometry": dict(DEFAULT_GEOMETRY), "positions": 8, "items": {k: dict(v) for k, v in DEFAULT_ITEMS.items()}, "note": ""}


def spec_data(s: PreloadSpec | None) -> dict | None:
    if not s:
        return None
    return {"geometry": dict(s.geometry or {}), "positions": s.positions, "items": dict(s.items or {}), "note": s.note, "rev": s.rev}


def spec_out(db: Session, model: Document, s: PreloadSpec | None) -> dict:
    d = spec_data(s)
    return {
        "model": {"id": model.id, "doc_number": model.doc_number, "title": model.title},
        "spec": d,
        "theory_coef": _r(theory_coef(d["geometry"]), 2) if d else None,
        "updated_by": s.updated_by.display_name if s and s.updated_by else None,
        "updated_at": s.updated_at.isoformat() if s and s.updated_at else None,
        "history": history_coef(db, model.id) if s else None,
    }


def save_spec(db: Session, user: User, model: Document, data: dict) -> PreloadSpec:
    _check_editor(user)
    g = clean_geometry(data.get("geometry"))
    items = clean_items(data.get("items"))
    n = clean_positions(data.get("positions"))
    s = get_spec(db, model.id)
    if not s:
        s = PreloadSpec(model_document_id=model.id, rev=1)
        db.add(s)
    else:
        s.rev = (s.rev or 1) + 1
    s.geometry, s.items, s.positions = g, items, n
    s.note = str(data.get("note") or "").strip()[:2000]
    s.updated_by_id = user.id
    s.updated_at = utcnow()
    db.flush()
    audit.log(db, user, "preload_spec_save", "document", model.id, rev=s.rev)
    return s


def calc_runs(db: Session, model_id: int) -> list[dict]:
    """可帶入 R 與 α 的扭轉剛性計算（P60）。"""
    rs = db.scalars(select(CalcRun).where(CalcRun.tool == "torsion_stiffness", CalcRun.document_id == model_id)
                    .order_by(CalcRun.id.desc()).limit(20)).all()
    return [{"id": r.id, "number": r.number, "title": r.title, "R": _num((r.inputs or {}).get("turret_r"), "R"),
             "alpha": _num((r.inputs or {}).get("pressure_angle"), "α")} for r in rs]


def from_calc(db: Session, run_id: int) -> dict:
    r = db.get(CalcRun, run_id)
    if not r or r.tool != "torsion_stiffness":
        fail(404, "找不到扭轉剛性計算")
    x = r.inputs or {}
    out = {}
    if _num(x.get("turret_r"), "R"):
        out["R"] = _num(x.get("turret_r"), "R")
    if _num(x.get("pressure_angle"), "α"):
        out["alpha"] = _num(x.get("pressure_angle"), "α")
    if not out:
        fail(422, "這筆計算沒有滾子節圓半徑或壓力角")
    return {"geometry": out, "calc": {"id": r.id, "number": r.number}}


# ---------------------------------------------------------------- 回合資料與評估


def _list(v, label: str, n: int) -> list[float | None]:
    if v is None:
        return [None] * n
    if isinstance(v, str):
        from app.services.precision import numbers

        v = numbers(v, label) if v.strip() else []
    vals = [_num(x, label) for x in list(v)[:n]]
    return vals + [None] * (n - len(vals))


def clean_round(raw: dict, spec: dict) -> dict:
    """整理一回合的輸入。背隙以量錶讀值（µm）輸入。"""
    raw = raw or {}
    n = spec["positions"]
    d = {
        "backlash_um": _list(raw.get("backlash_um"), "背隙量錶讀值", n),
        "torque": _list(raw.get("torque"), "啟動扭矩", n),
        "stiffness": [],
        "bearing_torque": _num(raw.get("bearing_torque"), "軸承摩擦扭矩"),
        "temp": {k: _num((raw.get("temp") or {}).get(k), "溫度") for k in ("start", "end", "minutes")},
    }
    for p in raw.get("stiffness") or []:
        if p is None or len(p) < 2:
            continue
        t, a = _num(p[0], "剛性扭矩"), _num(p[1], "剛性角位移")
        if t is not None and a is not None:
            d["stiffness"].append([t, a])
    for v in d["backlash_um"]:
        if v is not None and v < 0:
            fail(422, "背隙量錶讀值不能是負的")
    for v in d["torque"]:
        if v is not None and v < 0:
            fail(422, "啟動扭矩不能是負的")
    return d


def _cmp(v, lo, hi) -> str:
    if v is None:
        return ""
    if lo is not None and v < lo - EPS:
        return "fail"
    if hi is not None and v > hi + EPS:
        return "fail"
    return "pass"


def evaluate(spec: dict, data: dict) -> tuple[dict, str]:
    """依規格評估一回合；回傳（各項結果, 整體判定）。選填沒填的項目不判定。"""
    items, g = spec["items"], spec["geometry"]
    res: dict = {}
    missing = []

    def done(k: str, r: dict | None):
        it = items[k]
        if not it["enabled"]:
            return
        if r is None:
            if it["required"]:
                missing.append(ITEMS[k])
            return
        res[k] = r

    um = data.get("backlash_um") or []
    if um and all(v is not None for v in um):
        sec = [v / 1000 / g["indicator_r"] * RAD2SEC for v in um]
        mx, mn = max(sec), min(sec)
        it = items["backlash"]
        j = _cmp(mx, None, it.get("max"))
        if j == "pass" and it.get("spread") is not None and mx - mn > it["spread"] + EPS:
            j = "fail"
        done("backlash", {"values": [_r(x, 2) for x in sec], "max": _r(mx, 2), "min": _r(mn, 2), "mean": _r(sum(sec) / len(sec), 2),
                          "range": _r(mx - mn, 2), "judge": j})
    else:
        done("backlash", None)
    tq = data.get("torque") or []
    if tq and all(v is not None for v in tq):
        it = items["start_torque"]
        mx, mn = max(tq), min(tq)
        j = "fail" if _cmp(mx, None, it.get("max")) == "fail" or _cmp(mn, it.get("min"), None) == "fail" else "pass"
        if j == "pass" and it.get("spread") is not None and mx - mn > it["spread"] + EPS:
            j = "fail"
        done("start_torque", {"values": tq, "max": _r(mx, 2), "min": _r(mn, 2), "mean": _r(sum(tq) / len(tq), 2), "range": _r(mx - mn, 2),
                              "judge": j})
    else:
        done("start_torque", None)
    pairs = data.get("stiffness") or []
    if len(pairs) >= 2:
        t = np.array([p[0] for p in pairs], dtype=float)
        a = np.array([p[1] for p in pairs], dtype=float)
        if np.ptp(a) <= EPS:
            fail(422, "剛性的角位移都相同，算不出剛性")
        slope, icpt = np.polyfit(a, t, 1)
        pred = slope * a + icpt
        ss = float(((t - t.mean()) ** 2).sum())
        r2 = 1 - float(((t - pred) ** 2).sum()) / ss if ss > EPS else 1.0
        k = abs(float(slope))
        done("stiffness", {"value": _r(k, 2), "r2": _r(r2, 4), "count": len(pairs), "judge": _cmp(k, items["stiffness"].get("min"), None)})
    else:
        done("stiffness", None)
    bt = data.get("bearing_torque")
    it = items["bearing_torque"]
    done("bearing_torque", None if bt is None else {"value": bt, "judge": _cmp(bt, it.get("min"), it.get("max"))})
    tp = data.get("temp") or {}
    if tp.get("start") is not None and tp.get("end") is not None:
        rise = tp["end"] - tp["start"]
        done("temp_rise", {"value": _r(rise, 2), "minutes": tp.get("minutes"), "judge": _cmp(rise, None, items["temp_rise"].get("max"))})
    else:
        done("temp_rise", None)
    if any(r.get("judge") == "fail" for r in res.values()):
        judge = "fail"
    elif missing:
        judge = "incomplete"
    else:
        judge = "pass"
    if missing:
        res["_missing"] = missing
    return res, judge


# ---------------------------------------------------------------- 偏心套與建議


def center_shift(e: float, phi0: float, phi1: float) -> float:
    """偏心套從 φ0 轉到 φ1 的中心距變化（mm），φ＝0° 為中心距最大。"""
    return e * (math.cos(math.radians(phi1)) - math.cos(math.radians(phi0)))


def angle_for(e: float, phi0: float, da: float) -> tuple[float, bool]:
    """偏心套在 φ0 時要改變 da 的中心距，回傳（新角度, 是否到極限）。保持在 φ0 同一側（0～180° 或 180～360°）。"""
    c = math.cos(math.radians(phi0)) + da / e
    limit = c > 1 or c < -1
    c = max(-1.0, min(1.0, c))
    ang = math.degrees(math.acos(c))
    if phi0 % 360 > 180 + EPS:
        ang = 360 - ang
    return ang, limit


def _fit(x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, float]:
    """通過原點的最小平方；R² 以 y 的變異計算。"""
    coef, *_ = np.linalg.lstsq(x, y, rcond=None)
    pred = x @ coef
    ss = float(((y - y.mean()) ** 2).sum())
    r2 = 1 - float(((y - pred) ** 2).sum()) / ss if ss > EPS else 0.0
    return coef, r2


def history_pairs(db: Session, model_id: int, exclude_id: int | None = None) -> list[dict]:
    """同機種已接受紀錄的相鄰回合變化。背隙兩回合都接近 0（已預壓）時不算背隙。"""
    recs = db.scalars(select(PreloadRecord).where(PreloadRecord.model_document_id == model_id, PreloadRecord.status == "accepted")
                      .options(selectinload(PreloadRecord.rounds))).all()
    out = []
    for r in recs:
        if r.id == exclude_id:
            continue
        e = ((r.spec_snapshot or {}).get("geometry") or {}).get("ecc")
        if not e:
            continue
        rs = [x for x in r.rounds if x.ecc_angle is not None]
        for a, b in zip(rs, rs[1:]):
            ra, rb = a.results or {}, b.results or {}
            da = center_shift(e, a.ecc_angle, b.ecc_angle)
            dx = (b.axial_pos or 0) - (a.axial_pos or 0)
            p = {"da": da, "dx": dx, "db": None, "dt": None}
            if "backlash" in ra and "backlash" in rb and max(ra["backlash"]["mean"], rb["backlash"]["mean"]) > 0.5:
                p["db"] = rb["backlash"]["mean"] - ra["backlash"]["mean"]
            if "start_torque" in ra and "start_torque" in rb:
                p["dt"] = rb["start_torque"]["mean"] - ra["start_torque"]["mean"]
            if abs(da) > EPS or abs(dx) > EPS:
                out.append(p)
    return out


def history_coef(db: Session, model_id: int, exclude_id: int | None = None) -> dict:
    """回歸係數：背隙（″/mm 中心距、″/mm 軸向）、扭矩（N·cm/mm 中心距）。"""
    ps = history_pairs(db, model_id, exclude_id)
    out = {"n_backlash": 0, "n_torque": 0, "backlash": None, "torque": None}
    for key, ykey in (("backlash", "db"), ("torque", "dt")):
        rows = [p for p in ps if p[ykey] is not None]
        out[f"n_{key}"] = len(rows)
        if len(rows) < MIN_HISTORY:
            continue
        use_axial = key == "backlash" and any(abs(p["dx"]) > EPS for p in rows)
        x = np.array([[p["da"], p["dx"]] if use_axial else [p["da"]] for p in rows], dtype=float)
        y = np.array([p[ykey] for p in rows], dtype=float)
        coef, r2 = _fit(x, y)
        out[key] = {"per_mm": _r(coef[0], 2), "axial": _r(coef[1], 2) if use_axial else None, "r2": _r(r2, 3), "n": len(rows),
                    "used": r2 >= MIN_R2}
    return out


def suggest(spec: dict, results: dict, ecc_angle: float | None, axial_pos: float | None, hist: dict | None = None) -> dict:
    """依本回合結果建議下一回合的偏心套角度。"""
    g, items = spec["geometry"], spec["items"]
    hist = hist or {}
    k_theory = theory_coef(g)
    hb = hist.get("backlash") or {}
    k_b = hb["per_mm"] if hb.get("used") and hb.get("per_mm") else k_theory
    ht = hist.get("torque") or {}
    k_t = ht["per_mm"] if ht.get("used") and ht.get("per_mm") else None
    out = {"source": "history" if k_b != k_theory else "theory", "k_theory": _r(k_theory, 2), "k_used": _r(k_b, 2),
           "k_torque": _r(k_t, 2), "history": {"n": hb.get("n") or hist.get("n_backlash") or 0, "r2": hb.get("r2")},
           "action": "", "da": None, "angle": None, "divisions": None, "axial_pos": axial_pos, "predicted": {}, "warnings": []}
    b, t = results.get("backlash"), results.get("start_torque")
    bi, ti = items["backlash"], items["start_torque"]
    t_mid = None
    if ti.get("min") is not None and ti.get("max") is not None:
        t_mid = (ti["min"] + ti["max"]) / 2
    too_tight = t is not None and ti.get("max") is not None and t["max"] > ti["max"] + EPS
    too_loose_t = t is not None and ti.get("min") is not None and t["min"] < ti["min"] - EPS
    b_over = b is not None and bi.get("max") is not None and b["max"] > bi["max"] + EPS
    da = None
    if too_tight:
        out["action"] = "loosen"
        if k_t and t_mid is not None:
            da = (t_mid - t["mean"]) / k_t
        else:
            target = (bi.get("max") or 2.0) * g["target_ratio"] * 0.5
            da = max(target, 1.0) / k_b
    elif b_over:
        out["action"] = "tighten"
        target = bi["max"] * g["target_ratio"]
        # 背隙不均時以平均為準：中心距只能整體移動
        da = (target - b["mean"]) / k_b if b["mean"] > target else (target - b["max"]) / k_b
    elif too_loose_t:
        out["action"] = "tighten"
        if k_t and t_mid is not None:
            da = (t_mid - t["mean"]) / k_t
        else:
            da = -max(b["mean"] if b else 0.0, 1.0) / k_b
    else:
        out["action"] = "keep"
    if b is not None and bi.get("spread") is not None and b["range"] > bi["spread"] + EPS:
        out["warnings"].append(f"各位置背隙差 {b['range']:g}″ 超過 {bi['spread']:g}″：中心距只能整體調整，請檢查滾子偏轉、凸輪軸向位置與轉盤軸承")
    if t is not None and ti.get("spread") is not None and t["range"] > ti["spread"] + EPS:
        out["warnings"].append(f"各位置啟動扭矩差 {t['range']:g} N·cm 超過 {ti['spread']:g}：請檢查凸輪軸向位置與滾子是否有局部過緊")
    if da is not None:
        out["da"] = _r(da, 4)
        if b is not None:
            out["predicted"]["backlash_mean"] = _r(max(0.0, b["mean"] + k_b * da), 2)
        if t is not None and k_t:
            out["predicted"]["torque_mean"] = _r(t["mean"] + k_t * da, 2)
        if ecc_angle is not None:
            ang, limit = angle_for(g["ecc"], ecc_angle, da)
            out["angle"] = _r(ang, 1)
            out["divisions"] = _r((ang - ecc_angle) / g["scale_deg"], 1)
            if limit:
                out["warnings"].append("偏心套已轉到極限（中心距最小或最大），無法再調整；請檢查零件尺寸或改用其他偏心套")
            if abs(math.sin(math.radians(ecc_angle))) < math.sin(math.radians(LOW_SENS_DEG)):
                out["warnings"].append(f"偏心套角度 {ecc_angle:g}° 接近 0°／180°，每轉一格中心距變化很小，建議值可能偏大")
        else:
            out["warnings"].append("沒有填偏心套角度，只能給中心距變化量")
    if k_t is None and too_tight:
        out["warnings"].append("同機種扭矩資料還不夠，放鬆量用背隙係數估算")
    return out


# ---------------------------------------------------------------- 紀錄


def _options():
    return (selectinload(PreloadRecord.rounds), selectinload(PreloadRecord.machine))


def load(db: Session, rid: int) -> PreloadRecord:
    r = db.scalar(select(PreloadRecord).where(PreloadRecord.id == rid).options(*_options()))
    if not r:
        fail(404, "找不到預壓調整紀錄")
    return r


def load_machine(db: Session, mid: int) -> Machine:
    m = db.get(Machine, mid)
    if not m:
        fail(404, "找不到機台")
    return m


def _next_number(db: Session) -> str:
    last = db.scalar(select(PreloadRecord.number).order_by(PreloadRecord.id.desc()).limit(1))
    n = int(last.split("-")[1]) + 1 if last else 1
    return f"PL-{n:05d}"


def create(db: Session, user: User, m: Machine, kind: str = "assembly", assembly: tuple[int, int, str] | None = None,
           service_order_id: int | None = None, note: str = "") -> PreloadRecord:
    _check_editor(user)
    if m.status == "retired":
        fail(409, "已報廢的機台不能建立預壓調整紀錄")
    if not m.model_document_id:
        fail(422, "機台沒有指定機種，無法套用預壓規格")
    s = get_spec(db, m.model_document_id)
    if not s:
        fail(422, "這個機種還沒有設定預壓規格，請先到機種的預壓規格設定")
    if kind not in KIND:
        fail(422, "紀錄種類不對")
    r = PreloadRecord(number=_next_number(db), machine_id=m.id, model_document_id=m.model_document_id, kind=kind,
                      spec_snapshot=spec_data(s), created_by_id=user.id, note=str(note or "").strip()[:2000])
    if assembly:
        r.assembly_record_id, r.assembly_step_seq, r.assembly_check_key = assembly
    r.service_order_id = service_order_id
    db.add(r)
    db.flush()
    audit.log(db, user, "preload_create", "preload_record", r.id, number=r.number, machine=m.serial, kind=kind)
    return r


def _check_open(r: PreloadRecord) -> None:
    if r.status != "open":
        fail(409, "紀錄已接受或作廢，要修改請先重新開啟")


def _round(r: PreloadRecord, seq: int) -> PreloadRound:
    x = next((x for x in r.rounds if x.seq == seq), None)
    if not x:
        fail(404, f"找不到第 {seq} 回合")
    return x


def compute_round(db: Session, r: PreloadRecord, body: dict) -> dict:
    spec = r.spec_snapshot
    ecc = _num(body.get("ecc_angle"), "偏心套角度")
    if ecc is not None and not 0 <= ecc < 360:
        fail(422, "偏心套角度要在 0～360° 之間")
    ax = _num(body.get("axial_pos"), "凸輪軸向位置")
    data = clean_round(body.get("data") or {}, spec)
    results, judge = evaluate(spec, data)
    hist = history_coef(db, r.model_document_id, r.id) if r.model_document_id else None
    sug = suggest(spec, results, ecc, ax, hist) if results else None
    return {"ecc_angle": ecc, "axial_pos": ax, "data": data, "results": results, "judge": judge, "suggestion": sug}


def save_round(db: Session, user: User, r: PreloadRecord, body: dict, seq: int | None = None) -> PreloadRound:
    _check_editor(user)
    _check_open(r)
    c = compute_round(db, r, body)
    if seq is None:
        x = PreloadRound(seq=(max((y.seq for y in r.rounds), default=0) + 1))
        r.rounds.append(x)
    else:
        x = _round(r, seq)
    x.ecc_angle, x.axial_pos, x.data, x.results, x.judge, x.suggestion = (
        c["ecc_angle"], c["axial_pos"], c["data"], c["results"], c["judge"], c["suggestion"])
    x.note = str(body.get("note") or "").strip()[:1000]
    x.by_id, x.at = user.id, utcnow()
    db.flush()
    audit.log(db, user, "preload_round", "preload_record", r.id, seq=x.seq, ecc=x.ecc_angle, judge=x.judge)
    return x


def save_photo(db: Session, user: User, r: PreloadRecord, seq: int, data: bytes) -> PreloadRound:
    import uuid

    from app.services.field_reports import process_photo
    from app.storage import get_storage

    _check_editor(user)
    _check_open(r)
    x = _round(r, seq)
    jpg, _w, _h = process_photo(data)
    key = f"preload/{r.id}/{uuid.uuid4().hex[:16]}.jpg"
    get_storage().put_bytes(key, jpg, "image/jpeg")
    x.photo_key = key
    db.flush()
    return x


def _last(r: PreloadRecord) -> PreloadRound | None:
    return r.rounds[-1] if r.rounds else None


def final_text(r: PreloadRecord) -> str:
    x = _last(r) if r.final_round is None else next((y for y in r.rounds if y.seq == r.final_round), None)
    if not x:
        return r.number
    parts = [r.number]
    if x.ecc_angle is not None:
        parts.append(f"偏心套 {x.ecc_angle:g}°")
    if x.axial_pos is not None:
        parts.append(f"軸向 {x.axial_pos:g} mm")
    res = x.results or {}
    if "backlash" in res:
        parts.append(f"背隙最大 {res['backlash']['max']:g}″")
    if "start_torque" in res:
        parts.append(f"啟動扭矩 {res['start_torque']['min']:g}～{res['start_torque']['max']:g} N·cm")
    return "、".join(parts)


def _assembly_fill(db: Session, user: User, r: PreloadRecord, clear: bool = False) -> None:
    """接受後把結果填進組裝紀錄的「預壓調整」檢查項；重開時清掉。"""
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
    e.text = final_text(r)
    e.result = "pass"
    e.note = f"特採：{r.deviation_note}" if r.result == "deviation" else ""
    e.by_id, e.at = user.id, utcnow()
    db.flush()
    audit.log(db, user, "assembly_entry", "assembly_record", a.id, step=r.assembly_step_seq, key=r.assembly_check_key,
              after={"text": e.text, "result": "pass"}, preload=r.number)


def accept(db: Session, user: User, r: PreloadRecord, deviation_note: str = "") -> PreloadRecord:
    from app.services import ship_docs

    _check_editor(user)
    _check_open(r)
    x = _last(r)
    if not x:
        fail(422, "還沒有任何回合")
    if x.judge == "incomplete":
        fail(422, "最後一回合還有必填項目沒量：" + "、".join((x.results or {}).get("_missing") or []))
    note = str(deviation_note or "").strip()[:2000]
    if x.judge == "fail":
        if not note:
            fail(422, "最後一回合不合格，要寫特採說明才能接受")
        if not ship_docs.can_approve(db, user):
            fail(403, "不合格的預壓調整只有品保核准人可以特採接受")
    r.status = "accepted"
    r.result = "deviation" if x.judge == "fail" else "pass"
    r.deviation_note = note if x.judge == "fail" else ""
    r.final_round = x.seq
    r.accepted_by_id, r.accepted_at = user.id, utcnow()
    db.flush()
    _assembly_fill(db, user, r)
    audit.log(db, user, "preload_accept", "preload_record", r.id, number=r.number, result=r.result, round=x.seq)
    return r


def reopen(db: Session, user: User, r: PreloadRecord, reason: str) -> PreloadRecord:
    _check_editor(user)
    if r.status != "accepted":
        fail(409, "只有已接受的紀錄可以重新開啟")
    reason = str(reason or "").strip()
    if not reason:
        fail(422, "請填寫重新開啟的原因")
    r.status, r.result, r.final_round, r.accepted_by_id, r.accepted_at = "open", "", None, None, None
    db.flush()
    _assembly_fill(db, user, r, clear=True)
    audit.log(db, user, "preload_reopen", "preload_record", r.id, number=r.number, reason=reason)
    return r


def cancel(db: Session, user: User, r: PreloadRecord, reason: str) -> PreloadRecord:
    _check_editor(user)
    if r.status != "open":
        fail(409, "只有調整中的紀錄可以作廢")
    reason = str(reason or "").strip()
    if not reason:
        fail(422, "請填寫作廢原因")
    r.status, r.cancel_reason = "cancelled", reason[:2000]
    db.flush()
    audit.log(db, user, "preload_cancel", "preload_record", r.id, number=r.number, reason=reason)
    return r


def for_assembly(db: Session, user: User, a: AssemblyRecord, seq: int, key: str) -> PreloadRecord:
    """組裝紀錄的「預壓調整」檢查項：開啟已有的紀錄或建立新的。"""
    from app.services import assembly

    step = assembly._step(a, seq)
    c = next((c for c in step["checks"] if c["key"] == key), None)
    if not c:
        fail(404, "找不到這個檢查項")
    if c["kind"] != "preload":
        fail(422, "這個檢查項不是預壓調整")
    exist = db.scalar(select(PreloadRecord).where(PreloadRecord.assembly_record_id == a.id, PreloadRecord.assembly_step_seq == seq,
                                                  PreloadRecord.assembly_check_key == key, PreloadRecord.status != "cancelled"))
    if exist:
        return exist
    assembly._check_open(a)
    return create(db, user, load_machine(db, a.machine_id), "assembly", (a.id, seq, key))


def for_service(db: Session, user: User, o: ServiceOrder) -> PreloadRecord:
    exist = db.scalar(select(PreloadRecord).where(PreloadRecord.service_order_id == o.id, PreloadRecord.status != "cancelled"))
    if exist:
        return exist
    if o.status in ("done", "cancelled"):
        fail(409, "工單已結案或取消，不能建立預壓重調紀錄")
    return create(db, user, o.machine, "service", service_order_id=o.id)


def round_out(x: PreloadRound) -> dict:
    from app.services.assembly import image_url

    return {"seq": x.seq, "ecc_angle": x.ecc_angle, "axial_pos": x.axial_pos, "data": x.data, "results": x.results, "judge": x.judge,
            "judge_label": JUDGE.get(x.judge, ""), "suggestion": x.suggestion, "note": x.note,
            "photo_url": image_url(x.photo_key) if x.photo_key else None,
            "by": x.by.display_name if x.by else None, "at": x.at.isoformat() if x.at else None}


def _final(r: PreloadRecord) -> dict | None:
    x = next((y for y in r.rounds if y.seq == r.final_round), None) if r.final_round else None
    if not x:
        return None
    res = x.results or {}
    return {"seq": x.seq, "ecc_angle": x.ecc_angle, "axial_pos": x.axial_pos,
            "backlash_max": res.get("backlash", {}).get("max"), "backlash_mean": res.get("backlash", {}).get("mean"),
            "torque_mean": res.get("start_torque", {}).get("mean"), "torque_max": res.get("start_torque", {}).get("max")}


def brief(r: PreloadRecord) -> dict:
    m = r.machine
    last = _last(r)
    return {
        "id": r.id, "number": r.number, "kind": r.kind, "kind_label": KIND[r.kind], "status": r.status, "status_label": STATUS[r.status],
        "result": r.result, "result_label": RESULTS.get(r.result, ""),
        "machine": {"id": m.id, "serial": m.serial, "customer": m.customer or ""},
        "model_document_id": r.model_document_id,
        "rounds": len(r.rounds), "last_judge": last.judge if last else "",
        "final": _final(r),
        "assembly_record_id": r.assembly_record_id, "service_order_id": r.service_order_id,
        "created_by": r.created_by.display_name if r.created_by else None, "created_at": r.created_at.isoformat() if r.created_at else None,
        "accepted_at": r.accepted_at.isoformat() if r.accepted_at else None,
    }


def machine_history(db: Session, machine_id: int, exclude_id: int | None = None) -> list[dict]:
    """同一台機台已接受的紀錄（出廠與每次回廠）最終值，依時間排序。"""
    rs = db.scalars(select(PreloadRecord).where(PreloadRecord.machine_id == machine_id, PreloadRecord.status == "accepted")
                    .options(*_options()).order_by(PreloadRecord.accepted_at)).all()
    return [{**brief(r), "accepted_at": r.accepted_at.isoformat() if r.accepted_at else None} for r in rs if r.id != exclude_id]


def record_out(db: Session, r: PreloadRecord, user: User | None = None) -> dict:
    from app.services import ship_docs

    hist = history_coef(db, r.model_document_id, r.id) if r.model_document_id else None
    a = db.get(AssemblyRecord, r.assembly_record_id) if r.assembly_record_id else None
    so = r.service_order
    editor = bool(user and user.role in (Role.admin, Role.engineer))
    return {
        **brief(r),
        "spec": r.spec_snapshot,
        "theory_coef": _r(theory_coef(r.spec_snapshot["geometry"]), 2),
        "history_coef": hist,
        "rounds_detail": [round_out(x) for x in r.rounds],
        "deviation_note": r.deviation_note, "note": r.note, "cancel_reason": r.cancel_reason,
        "accepted_by": r.accepted_by.display_name if r.accepted_by else None,
        "assembly": {"id": a.id, "number": a.number, "step_seq": r.assembly_step_seq} if a else None,
        "service_order": {"id": so.id, "number": so.number} if so else None,
        "machine_history": machine_history(db, r.machine_id, r.id),
        "can_edit": editor and r.status == "open",
        "can_reopen": editor and r.status == "accepted",
        "can_approve": bool(user and ship_docs.can_approve(db, user)),
    }


def search(db: Session, status: str = "", model_id: int | None = None, machine_id: int | None = None, kind: str = "") -> list[dict]:
    q = select(PreloadRecord).options(*_options()).order_by(PreloadRecord.id.desc()).limit(500)
    if status:
        q = q.where(PreloadRecord.status == status)
    if model_id:
        q = q.where(PreloadRecord.model_document_id == model_id)
    if machine_id:
        q = q.where(PreloadRecord.machine_id == machine_id)
    if kind:
        q = q.where(PreloadRecord.kind == kind)
    return [brief(r) for r in db.scalars(q).all()]


def stats(db: Session, model_id: int) -> dict:
    recs = db.scalars(select(PreloadRecord).where(PreloadRecord.model_document_id == model_id, PreloadRecord.status == "accepted")
                      .options(*_options())).all()
    finals = [f for f in (_final(r) for r in recs) if f]
    s = get_spec(db, model_id)

    def vals(k):
        return [f[k] for f in finals if f.get(k) is not None]

    return {
        "count": len(recs),
        "assembly": sum(1 for r in recs if r.kind == "assembly"),
        "service": sum(1 for r in recs if r.kind == "service"),
        "deviation": sum(1 for r in recs if r.result == "deviation"),
        "avg_rounds": _r(sum(len(r.rounds) for r in recs) / len(recs), 2) if recs else None,
        "ecc_angles": vals("ecc_angle"),
        "backlash_max": vals("backlash_max"),
        "torque_mean": vals("torque_mean"),
        "theory_coef": _r(theory_coef(s.geometry), 2) if s else None,
        "history": history_coef(db, model_id),
    }


# ---------------------------------------------------------------- 匯出


def export_xlsx(db: Session, r: PreloadRecord) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "預壓調整"
    m = r.machine
    g = r.spec_snapshot["geometry"]
    for k, v in (("單號", r.number), ("機台序號", m.serial), ("種類", KIND[r.kind]), ("狀態", STATUS[r.status]),
                 ("判定", RESULTS.get(r.result, "")), ("偏心量 e（mm）", g["ecc"]), ("R（mm）", g["R"]), ("α（°）", g["alpha"]),
                 ("量錶半徑 r（mm）", g["indicator_r"]), ("理論係數（″/mm）", _r(theory_coef(g), 2)), ("特採說明", r.deviation_note)):
        ws.append([k, v])
    ws.append([])
    ws.append(["回合", "偏心套角度（°）", "軸向位置（mm）", "背隙最大（″）", "背隙平均（″）", "背隙差（″）", "扭矩最小（N·cm）",
               "扭矩最大（N·cm）", "剛性", "軸承摩擦扭矩", "溫升", "判定", "建議角度（°）", "量測人"])
    for c in ws[ws.max_row]:
        c.font = Font(bold=True)
    for x in r.rounds:
        res = x.results or {}
        b, t = res.get("backlash") or {}, res.get("start_torque") or {}
        ws.append([x.seq, x.ecc_angle, x.axial_pos, b.get("max"), b.get("mean"), b.get("range"), t.get("min"), t.get("max"),
                   (res.get("stiffness") or {}).get("value"), (res.get("bearing_torque") or {}).get("value"),
                   (res.get("temp_rise") or {}).get("value"), JUDGE.get(x.judge, ""), (x.suggestion or {}).get("angle"),
                   x.by.display_name if x.by else ""])
    n = r.spec_snapshot["positions"]
    s2 = wb.create_sheet("各位置")
    s2.append(["回合", "項目"] + [f"{i * 360 / n:g}°" for i in range(n)])
    for x in r.rounds:
        res = x.results or {}
        if "backlash" in res:
            s2.append([x.seq, "背隙（″）"] + res["backlash"]["values"])
        s2.append([x.seq, "量錶讀值（µm）"] + list((x.data or {}).get("backlash_um") or []))
        s2.append([x.seq, "啟動扭矩（N·cm）"] + list((x.data or {}).get("torque") or []))
    for col, w in zip("ABCDEFGHIJKLMN", (6, 14, 14, 12, 12, 10, 14, 14, 10, 12, 8, 8, 12, 10)):
        ws.column_dimensions[col].width = w
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def stats_xlsx(db: Session, model_id: int) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "預壓調整統計"
    ws.append(["單號", "機台", "種類", "判定", "回合數", "最終偏心套角度", "最終軸向位置", "背隙最大", "扭矩平均", "接受日期"])
    recs = db.scalars(select(PreloadRecord).where(PreloadRecord.model_document_id == model_id, PreloadRecord.status == "accepted")
                      .options(*_options()).order_by(PreloadRecord.id)).all()
    for r in recs:
        f = _final(r) or {}
        ws.append([r.number, r.machine.serial, KIND[r.kind], RESULTS.get(r.result, ""), len(r.rounds), f.get("ecc_angle"),
                   f.get("axial_pos"), f.get("backlash_max"), f.get("torque_mean"), r.accepted_at.date().isoformat() if r.accepted_at else ""])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _chart(r: PreloadRecord, L, font: str):
    """各位置背隙：每回合一條線。"""
    from reportlab.graphics.shapes import Drawing, Line, PolyLine, String
    from reportlab.lib import colors
    from reportlab.lib.units import mm

    rows = [(x.seq, (x.results or {}).get("backlash", {}).get("values")) for x in r.rounds]
    rows = [(s, v) for s, v in rows if v]
    if not rows:
        return None
    W, H = 180 * mm, 58 * mm
    pl, pr, pt, pb = 14 * mm, 4 * mm, 8 * mm, 12 * mm
    n = len(rows[0][1])
    hi = max(max(v) for _, v in rows) * 1.15 or 1
    d = Drawing(W, H)
    palette = ["#2a78d6", "#f08a3c", "#19a57d", "#b66dde", "#e0b81f", "#d9534f", "#4cb3c9", "#8c6d31"]

    def X(i):
        return pl + i * (W - pl - pr) / max(1, n - 1)

    def Y(v):
        return pb + v / hi * (H - pt - pb)

    for v in (0, hi / 2, hi):
        d.add(Line(pl, Y(v), W - pr, Y(v), strokeColor=colors.HexColor("#e6e6e6"), strokeWidth=0.5))
        d.add(String(pl - 2, Y(v) - 2.5, f"{v:.1f}", fontName=font, fontSize=6.5, textAnchor="end", fillColor=colors.HexColor("#666666")))
    for i in range(n):
        d.add(String(X(i), pb - 10, f"{i * 360 / n:g}°", fontName=font, fontSize=6.5, textAnchor="middle", fillColor=colors.HexColor("#666666")))
    lim = (r.spec_snapshot["items"]["backlash"] or {}).get("max")
    if lim and lim <= hi:
        d.add(Line(pl, Y(lim), W - pr, Y(lim), strokeColor=colors.HexColor("#d9534f"), strokeWidth=0.6, strokeDashArray=[2, 2]))
    for k, (seq, v) in enumerate(rows):
        c = colors.HexColor(palette[k % len(palette)])
        d.add(PolyLine([p for i, y in enumerate(v) for p in (X(i), Y(y))], strokeColor=c, strokeWidth=1.2))
        d.add(Line(pl + k * 26 * mm, H - 4, pl + k * 26 * mm + 6 * mm, H - 4, strokeColor=c, strokeWidth=2))
        d.add(String(pl + k * 26 * mm + 7 * mm, H - 6.5, f"{L('回合')} {seq}", fontName=font, fontSize=7, fillColor=colors.HexColor("#191919")))
    d.add(String(2, H - 6.5, L("背隙") + "（″）", fontName=font, fontSize=7, fillColor=colors.HexColor("#191919")))
    return d


def report_pdf(db: Session, r: PreloadRecord) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.platypus import Spacer

    from app.services import ship_docs, transmittals, watermark

    m = r.machine
    tr = i18n.Translator(db, ship_docs.machine_lang(m), bool(m.doc_bilingual))
    L = tr.label
    st = ship_docs._styles()
    company = transmittals._company(db)
    font = watermark._font_name(watermark.font_path())
    title = L("預壓調整紀錄")
    buf, doc = ship_docs._doc(f"{m.serial} {title}", company)
    g = r.spec_snapshot["geometry"]
    story = []
    if company:
        story.append(ship_docs._p(company, st["center"]))
    story += [ship_docs._p(title, st["title"]), Spacer(1, 3 * mm)]
    head = [
        [L("機台序號"), m.serial, L("紀錄單號"), r.number],
        [L("種類"), L(KIND[r.kind]), L("狀態"), L(STATUS[r.status]) + (f"（{L(RESULTS[r.result])}）" if r.result else "")],
        [L("偏心量"), f"{g['ecc']:g} mm", L("壓力角"), f"{g['alpha']:g}°"],
        [L("滾子節圓半徑"), f"{g['R']:g} mm", L("量錶半徑"), f"{g['indicator_r']:g} mm"],
    ]
    story += [ship_docs._table(head, [34, 56, 34, 58], st, header=False), Spacer(1, 3 * mm)]
    rows = [[L("回合"), L("偏心套角度"), L("軸向位置"), L("背隙") + "（″）", L("啟動扭矩") + "（N·cm）", L("判定")]]
    for x in r.rounds:
        res = x.results or {}
        b, t = res.get("backlash"), res.get("start_torque")
        rows.append([str(x.seq), "" if x.ecc_angle is None else f"{x.ecc_angle:g}°", "" if x.axial_pos is None else f"{x.axial_pos:g} mm",
                     f"{b['max']:g}／{b['range']:g}" if b else "", f"{t['min']:g}～{t['max']:g}" if t else "", L(JUDGE.get(x.judge, ""))])
    story += [ship_docs._table(rows, [16, 30, 28, 40, 40, 28], st), Spacer(1, 1 * mm),
              ship_docs._p(L("背隙") + "：" + L("最大") + "／" + L("各位置差"), st["small"])]
    ch = _chart(r, L, font)
    if ch:
        story += [Spacer(1, 3 * mm), ch]
    last = next((x for x in r.rounds if x.seq == r.final_round), None) or _last(r)
    if last:
        res = last.results or {}
        extra = []
        for k in ("stiffness", "bearing_torque", "temp_rise"):
            if k in res:
                extra.append([L(ITEMS[k]), f"{res[k]['value']:g} {UNITS[k]}", "OK" if res[k]["judge"] == "pass" else "NG"])
        if extra:
            story += [Spacer(1, 3 * mm), ship_docs._table([[L("項目"), L("實測"), L("判定")]] + extra, [80, 60, 42], st)]
    if r.deviation_note:
        story += [Spacer(1, 2 * mm), ship_docs._p(f"{L('特採說明')}：{r.deviation_note}", st["small"])]
    sign = [[L("調整"), L("接受")],
            [f"{r.created_by.display_name if r.created_by else ''}  {ship_docs._local(r.created_at)}",
             f"{r.accepted_by.display_name if r.accepted_by else ''}  {ship_docs._local(r.accepted_at)}"]]
    story += [Spacer(1, 6 * mm), ship_docs._table(sign, [91, 91], st)]
    draft = r.status != "accepted"
    A4W, A4H = A4

    def on_page(c, d):
        c.saveState()
        c.setFont(font, 7.5)
        c.setFillColor(colors.HexColor("#666666"))
        c.drawString(14 * mm, 7 * mm, f"{m.serial}  {r.number}")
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

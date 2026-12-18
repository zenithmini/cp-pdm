"""凸輪曲線與輪廓（P59）：分度凸輪、等導程滾齒凸輪、筒型凸輪。

壓力角與曲率在展開平面上計算：節曲線 x = r·θ、y = 從動件弧長位移，
tan α = dy/dx、ρ = (1 + y′²)^1.5 ÷ |y″|。筒型凸輪為精確解，滾齒凸輪以喉部節圓半徑 rc = C − R 近似。
"""

from __future__ import annotations

import math

import numpy as np

from app.services import cam_curves as cc

GROUP_CAM = "凸輪曲線"
FOLLOWERS = {"translating": "直動（沿凸輪軸移動）", "oscillating": "擺動（擺臂）", "indexing": "分度（筒型分割器）"}
MAX_ROWS = 20000
CHART_POINTS = 361
ANALYSIS_STEP = 0.25  # 分析用凸輪角間距（°）

CAM_DEFAULTS = {
    "cam_index": {"pressure_max": 30.0, "undercut_factor": 1.0},
    "cam_lead": {"pressure_max": 30.0},
    "cam_barrel": {"pressure_translating": 30.0, "pressure_oscillating": 45.0, "pressure_indexing": 45.0, "undercut_factor": 1.0},
}
CAM_LABELS = {
    "cam_index": {"pressure_max": "容許壓力角 °", "undercut_factor": "最小曲率半徑 ÷ 滾子半徑下限（根切）"},
    "cam_lead": {"pressure_max": "容許壓力角（導程角）°"},
    "cam_barrel": {"pressure_translating": "直動從動容許壓力角 °", "pressure_oscillating": "擺動從動容許壓力角 °",
                   "pressure_indexing": "分度從動容許壓力角 °", "undercut_factor": "最小曲率半徑 ÷ 滾子半徑下限（根切）"},
}


def _f(key, label, unit="", default=None, required=True, kind="number", options=None, help="", show=None):
    return {"key": key, "label": label, "unit": unit, "default": default, "required": required, "type": kind,
            "options": options or [], "help": help, "show": show or {}}


CURVE_OPTS = [{"value": k, "label": v} for k, v in cc.CURVES.items()]
CV_HELP = "修正等速曲線中間等速段占的比例（0.1～0.8）"
STEP_FIELD = _f("step", "輪廓點間距（凸輪角）", "°", 1.0, help="匯出 CSV／DXF 的點間距，0.25～5°")

CAM_TOOLS = {
    "cam_index": {
        "label": "分度凸輪（分割器）", "group": GROUP_CAM,
        "standard": "無因次運動曲線；壓力角與曲率以喉部節圓 rc = C − R 展開近似",
        "fields": [
            _f("curve", "運動曲線", kind="select", default="ms", options=CURVE_OPTS),
            _f("cv_ratio", "等速段比例", "", 0.5, show={"curve": ["mcv"]}, help=CV_HELP),
            _f("stops", "分度數 N", "等分", 12, help="每次轉位 β = 360° ÷ N；滾子數通常等於分度數"),
            _f("theta_h", "分度期凸輪角 θh", "°", 120, help="凸輪每轉中轉塔轉動的角度，其餘為停留"),
            _f("cam_rpm", "凸輪軸轉速", "rpm", 60),
            _f("turret_r", "轉塔滾子節圓半徑 R", "mm", 80), _f("center", "中心距 C", "mm", 150),
            _f("roller_d", "滾子外徑", "mm", 30),
            _f("load_j", "負載慣量（轉塔側）", "kg·m²", 0.5, help="轉塔、轉盤、工件與治具合計"),
            _f("friction_t", "摩擦扭矩（轉塔側）", "N·m", 0, required=False),
            _f("eff", "機械效率", "", 0.9),
            STEP_FIELD,
        ],
    },
    "cam_lead": {
        "label": "等導程滾齒凸輪（NC 轉台、搖擺頭）", "group": GROUP_CAM,
        "standard": "等導程螺旋；導程角即壓力角 tan α = R·n ÷ (Z·(C − R))",
        "fields": [
            _f("z", "轉塔滾子數 Z", "顆", 24), _f("starts", "凸輪頭數 n", "頭", 1),
            _f("turret_r", "滾子節圓半徑 R", "mm", 80), _f("center", "中心距 C", "mm", 150),
            _f("roller_d", "滾子外徑", "mm", 30), _f("roller_w", "滾子寬度", "mm", 14),
            _f("wrap", "凸輪包角（轉塔側）", "°", 60, help="凸輪包覆轉塔的角度，決定同時嚙合滾子數"),
            _f("index_angle", "伺服分度角（轉塔）", "°", 90), _f("index_time", "分度時間", "s", 0.8),
            _f("curve", "伺服運動曲線", kind="select", default="mt", options=CURVE_OPTS),
            _f("cv_ratio", "等速段比例", "", 0.5, show={"curve": ["mcv"]}, help=CV_HELP),
            _f("load_j", "負載慣量（轉塔側）", "kg·m²", None, required=False, help="填了才算分度時的慣性扭矩"),
            _f("cam_max_rpm", "凸輪軸容許最高轉速", "rpm", 1500),
            STEP_FIELD,
        ],
    },
    "cam_barrel": {
        "label": "筒型凸輪（圓柱凸輪）", "group": GROUP_CAM,
        "standard": "圓柱展開平面精確解；壓力角以溝槽內側半徑 rp − w/2 計算",
        "fields": [
            _f("follower", "從動型式", kind="select", default="translating", options=[{"value": k, "label": v} for k, v in FOLLOWERS.items()]),
            _f("rp", "凸輪節圓半徑 rp", "mm", 70, help="滾子中心所在圓柱半徑"),
            _f("roller_d", "溝槽滾子外徑", "mm", 20), _f("roller_w", "滾子寬度（溝深方向）", "mm", 12),
            _f("stroke", "行程 h", "mm", 40, show={"follower": ["translating"]}),
            _f("psi", "擺角 ψ", "°", 25, show={"follower": ["oscillating"]}),
            _f("arm_l", "擺臂長 L", "mm", 150, show={"follower": ["oscillating"]}),
            _f("stops", "分度數 N", "等分", 8, show={"follower": ["indexing"]}),
            _f("turret_r", "轉塔滾子節圓半徑 R", "mm", 60, show={"follower": ["indexing"]}),
            _f("rise_angle", "升程角", "°", 120, show={"follower": ["translating", "oscillating"]}),
            _f("dwell_high", "高停留角", "°", 60, show={"follower": ["translating", "oscillating"]}),
            _f("return_angle", "回程角", "°", 120, show={"follower": ["translating", "oscillating"]}, help="其餘凸輪角為低停留"),
            _f("theta_h", "分度期凸輪角 θh", "°", 120, show={"follower": ["indexing"]}),
            _f("rise_curve", "升程曲線", kind="select", default="ms", options=CURVE_OPTS),
            _f("return_curve", "回程曲線", kind="select", default="ms", options=CURVE_OPTS, show={"follower": ["translating", "oscillating"]}),
            _f("cv_ratio", "等速段比例", "", 0.5, required=False, help="只用於修正等速曲線"),
            _f("cam_rpm", "凸輪轉速", "rpm", 60),
            _f("mass", "從動件質量", "kg", 5, show={"follower": ["translating"]}),
            _f("ext_force", "外力或彈簧力", "N", 50, required=False, show={"follower": ["translating"]}, help="一律視為阻礙運動的方向"),
            _f("inertia", "負載慣量", "kg·m²", 0.2, show={"follower": ["oscillating", "indexing"]}),
            _f("ext_torque", "外加扭矩", "N·m", 0, required=False, show={"follower": ["oscillating", "indexing"]}),
            _f("eff", "機械效率", "", 0.9),
            _f("margin", "凸輪長度兩側餘量", "mm", 10, required=False),
            STEP_FIELD,
        ],
    },
}


# ---------------------------------------------------------------- 共用


def _helpers():
    from app.services.mech_calc import _choice, _num, fail

    return _num, _choice, fail


def _int(x, label, lo=1):
    _, _, fail = _helpers()
    if not float(x).is_integer() or x < lo:
        fail(422, f"{label}要是大於等於 {lo} 的整數")
    return int(x)


def _cv(x: dict, curves: list[str]) -> float:
    _num, _, fail = _helpers()
    v = _num(x, "cv_ratio", "等速段比例", required="mcv" in curves)
    if v is None:
        return 0.5
    if "mcv" in curves and not 0.1 <= v <= 0.8:
        fail(422, "等速段比例要在 0.1～0.8 之間")
    return v


def _step(x: dict) -> float:
    _num, _, fail = _helpers()
    s = _num(x, "step", "輪廓點間距")
    if not 0.25 <= s <= 5:
        fail(422, "輪廓點間距要在 0.25～5° 之間")
    return s


def _eff(x: dict) -> float:
    _num, _, fail = _helpers()
    e = _num(x, "eff", "機械效率")
    if e > 1:
        fail(422, "機械效率要在 0～1 之間")
    return e


def program(theta: np.ndarray, segs: list[tuple], cv: float, y_start: float = 0.0):
    """分段運動程式。segs：[(起點 rad, 長度 rad, 曲線, 位移變化量)]，段外為停留。

    回傳 y 與對凸輪角（rad）的一～三階導數。
    """
    y = np.full_like(theta, y_start, dtype=float)
    y1, y2, y3 = np.zeros_like(y), np.zeros_like(y), np.zeros_like(y)
    level = y_start
    for t0, length, curve, dy in segs:
        m = (theta >= t0) & (theta <= t0 + length)
        after = theta > t0 + length
        s, v, a, j = cc.evaluate(curve, (theta[m] - t0) / length, cv)
        y[m] = level + dy * s
        y1[m] = dy * v / length
        y2[m] = dy * a / length**2
        y3[m] = dy * j / length**3
        y[after] = level + dy
        level += dy
    return y, y1, y2, y3


def plane(y1: np.ndarray, y2: np.ndarray, r: float):
    """展開平面 x = r·θ：回傳壓力角（°）與曲率半徑（mm，直線段為 inf）。"""
    yp = y1 / r
    ypp = y2 / r**2
    alpha = np.degrees(np.arctan(np.abs(yp)))
    with np.errstate(divide="ignore"):
        rho = np.where(np.abs(ypp) > 1e-12, (1 + yp**2) ** 1.5 / np.maximum(np.abs(ypp), 1e-300), np.inf)
    return alpha, rho


def _pick(arr: np.ndarray, n: int = CHART_POINTS) -> np.ndarray:
    idx = np.unique(np.linspace(0, len(arr) - 1, min(n, len(arr))).round().astype(int))
    return arr[idx]


def _lst(arr, digits=4):
    return [None if not math.isfinite(float(v)) else round(float(v), digits) for v in arr]


def _chart(c, *, curve: str, curves: list[str], cv: float, x, x_label: str, x_unit: str, series: list[tuple],
           pressure=None, rho=None, pressure_max=None, rho_min=None, notes=None):
    rho_c = None
    if rho is not None:
        cap = 6 * float(np.nanmin(rho[np.isfinite(rho)])) if np.isfinite(rho).any() else None
        rho_c = _lst(_pick(np.where(np.isfinite(rho) & (rho <= (cap or np.inf)), rho, np.nan)), 2)
    c.extra["cam"] = {
        "curve": curve, "curves": curves, "cv_ratio": cv,
        "compare": cc.compare(cv), "dimless": cc.dimless_accel(cv),
        "x": _lst(_pick(np.asarray(x)), 4), "x_label": x_label, "x_unit": x_unit,
        "series": [{"key": k, "label": lab, "unit": u, "values": _lst(_pick(np.asarray(v)), 5)} for k, lab, u, v in series],
        "pressure": None if pressure is None else _lst(_pick(pressure), 3),
        "rho": rho_c, "pressure_max": pressure_max, "rho_min": rho_min,
    }


def _roller_gear_rows(theta: np.ndarray, phi: np.ndarray, rr: float, cc_: float, alpha: np.ndarray):
    """滾齒凸輪：滾子中心在凸輪座標系的位置與滾子軸方向向量（凸輪軸為 x 軸）。"""
    d = cc_ - rr * np.cos(phi)
    pts = np.column_stack([rr * np.sin(phi), d * np.cos(theta), -d * np.sin(theta)])
    ax = np.column_stack([np.sin(phi), -np.cos(phi) * np.cos(theta), np.cos(phi) * np.sin(theta)])
    rows = []
    for i in range(len(theta)):
        rows.append([round(math.degrees(theta[i]), 4), round(math.degrees(phi[i]), 5), *[round(float(v), 4) for v in pts[i]],
                     *[round(float(v), 6) for v in ax[i]], round(float(alpha[i]), 3)])
    return rows


def _grid(span_deg: float, step: float, start_deg: float = 0.0) -> np.ndarray:
    n = int(round(span_deg / step))
    _, _, fail = _helpers()
    if n + 1 > MAX_ROWS:
        fail(422, f"輪廓點數超過 {MAX_ROWS}，請加大點間距")
    return np.radians(start_deg + np.linspace(0.0, span_deg, n + 1))


# ---------------------------------------------------------------- 分度凸輪


def _index_motion(theta, beta, th_rad, curve, cv):
    return program(theta, [(0.0, th_rad, curve, beta)], cv, -beta / 2)


def cam_index(x: dict, cfg: dict, c) -> dict:
    _num, _choice, fail = _helpers()
    curve = _choice(x, "curve", "運動曲線", cc.CURVES)
    cv = _cv(x, [curve])
    n_st = _int(_num(x, "stops", "分度數"), "分度數", 2)
    th_deg = _num(x, "theta_h", "分度期凸輪角")
    if th_deg >= 360:
        fail(422, "分度期凸輪角要小於 360°")
    rpm = _num(x, "cam_rpm", "凸輪軸轉速")
    rr, cdist, rd = _num(x, "turret_r", "滾子節圓半徑"), _num(x, "center", "中心距"), _num(x, "roller_d", "滾子外徑")
    rc = cdist - rr
    if rc <= rd / 2:
        fail(422, "中心距要大於滾子節圓半徑加滾子半徑")
    jl = _num(x, "load_j", "負載慣量", allow_zero=True)
    tf = _num(x, "friction_t", "摩擦扭矩", required=False, allow_zero=True) or 0.0
    eff, step = _eff(x), _step(x)

    d = cc.sample(curve, cv=cv)
    beta = 2 * math.pi / n_st
    th_rad = math.radians(th_deg)
    wc = 2 * math.pi * rpm / 60
    c.out("beta", "每次轉位角 β", 360 / n_st, "°", "360° ÷ N", 3)
    tim = c.out("index_time", "分度時間", th_deg / 360 * 60 / rpm, "s", "θh ÷ 360 × 60 ÷ n", 4)
    c.out("dwell_time", "停留時間", (360 - th_deg) / 360 * 60 / rpm, "s", "(360 − θh) ÷ 360 × 60 ÷ n", 4)
    c.out("w_max", "轉塔最大角速度", d["vm"] * beta / tim, "rad/s", "Vm·β ÷ th", 4)
    a_max = c.out("a_max", "轉塔最大角加速度", d["am"] * beta / tim**2, "rad/s²", "Am·β ÷ th²", 3)
    if d["jm"] is not None:
        c.out("j_max", "轉塔最大角躍度", d["jm"] * beta / tim**3, "rad/s³", "Jm·β ÷ th³", 1)
    c.out("t_out", "轉塔最大扭矩", jl * a_max + tf, "N·m", "J·α + 摩擦扭矩", 2)

    theta = np.radians(np.arange(0.0, 360.0 + 1e-9, ANALYSIS_STEP))
    phi, p1, p2, p3 = _index_motion(theta, beta, th_rad, curve, cv)
    tq = (jl * p2 * wc**2 + tf * np.sign(p1)) * p1 / eff
    t_cam = c.out("t_cam", "凸輪軸峰值扭矩", float(np.max(np.abs(tq))), "N·m", "max|(J·α + 摩擦)·dφ/dθ| ÷ 效率（依 (AV)m）", 2)
    c.out("power", "所需輸入功率（峰值）", t_cam * wc / 1000, "kW", "T凸輪 × ω凸輪", 3)
    c.out("cam_d", "凸輪喉部節圓直徑", 2 * rc, "mm", "2·(C − R)", 2)
    alpha, rho = plane(rr * p1, rr * p2, rc)
    pa = c.out("pressure_angle", "最大壓力角", float(alpha.max()), "°", "tan α = R·dφ/dθ ÷ rc（rc = C − R）", 2)
    rmin = float(rho.min())
    c.out("rho_min", "節曲線最小曲率半徑", rmin, "mm", "ρ = (1 + y′²)^1.5 ÷ |y″|（展開平面）", 2)
    c.check("最大壓力角", pa, "<=", cfg["pressure_max"], "°", "壓力角太大時受力與磨耗增加")
    c.check("最小曲率半徑 ÷ 滾子半徑", rmin / (rd / 2), ">=", cfg["undercut_factor"], "", "小於 1 會根切")
    if curve in cc.INFINITE_JERK:
        c.notes.append("簡諧曲線在起點與終點加速度不連續（躍度無限大），高速分度不建議使用")
    _chart(c, curve=curve, curves=[curve], cv=cv, x=np.degrees(theta), x_label="凸輪角", x_unit="°",
           series=[("s", "轉塔角位移", "°", np.degrees(phi + beta / 2)), ("v", "角速度", "rad/s", p1 * wc),
                   ("a", "角加速度", "rad/s²", p2 * wc**2), ("j", "角躍度", "rad/s³", p3 * wc**3)],
           pressure=alpha, rho=rho, pressure_max=cfg["pressure_max"], rho_min=round(rd / 2 * cfg["undercut_factor"], 3))
    # 輪廓
    tg = _grid(360.0, step)
    g_phi, g1, g2, _ = _index_motion(tg, beta, th_rad, curve, cv)
    g_alpha, _ = plane(rr * g1, rr * g2, rc)
    c.cam = {"kind": "roller_gear", "columns": ["theta_deg", "phi_deg", "x", "y", "z", "axis_x", "axis_y", "axis_z", "pressure_deg"],
             "rows": _roller_gear_rows(tg, g_phi, rr, cdist, g_alpha),
             "plane": {"x": rc * tg, "y": rr * g_phi, "rr": rd / 2}}
    return {"curve": curve, "cv_ratio": cv, "stops": n_st, "theta_h": th_deg, "cam_rpm": rpm, "turret_r": rr, "center": cdist,
            "roller_d": rd, "load_j": jl, "friction_t": tf, "eff": eff, "step": step}


# ---------------------------------------------------------------- 等導程滾齒凸輪


def cam_lead(x: dict, cfg: dict, c) -> dict:
    _num, _choice, fail = _helpers()
    z = _int(_num(x, "z", "轉塔滾子數"), "轉塔滾子數", 3)
    n = _int(_num(x, "starts", "凸輪頭數"), "凸輪頭數", 1)
    rr, cdist = _num(x, "turret_r", "滾子節圓半徑"), _num(x, "center", "中心距")
    rd, rw = _num(x, "roller_d", "滾子外徑"), _num(x, "roller_w", "滾子寬度")
    rc = cdist - rr
    if rc <= rd / 2:
        fail(422, "中心距要大於滾子節圓半徑加滾子半徑")
    wrap = _num(x, "wrap", "凸輪包角")
    if wrap >= 180:
        fail(422, "凸輪包角要小於 180°")
    ang, tim = _num(x, "index_angle", "伺服分度角"), _num(x, "index_time", "分度時間")
    curve = _choice(x, "curve", "伺服運動曲線", cc.CURVES)
    cv = _cv(x, [curve])
    jl = _num(x, "load_j", "負載慣量", required=False, allow_zero=True)
    nmax = _num(x, "cam_max_rpm", "凸輪軸容許最高轉速")
    step = _step(x)

    i = c.out("ratio", "減速比 i", z / n, "", "Z ÷ n", 3)
    pitch = c.out("pitch_angle", "滾子間距角", 360 / z, "°", "360° ÷ Z", 3)
    c.out("cam_d", "凸輪喉部節圓直徑", 2 * rc, "mm", "2·(C − R)", 2)
    c.out("lead", "凸輪導程（轉塔節圓上）", 2 * math.pi * rr * n / z, "mm", "2π·R·n ÷ Z", 3)
    pa = c.out("pressure_angle", "導程角（壓力角）", math.degrees(math.atan(rr * n / (z * rc))), "°", "tan α = R·n ÷ (Z·(C − R))", 3)
    c.out("engaged", "同時嚙合滾子數", wrap / pitch, "顆", "包角 ÷ 滾子間距角", 2)
    c.out("cam_len", "凸輪軸向長度估算", 2 * rr * math.sin(math.radians(wrap / 2)) + rd, "mm", "2R·sin(包角/2) + 滾子外徑", 1)
    d = cc.sample(curve, cv=cv)
    a_rad = math.radians(ang)
    w = c.out("w_max", "轉塔最大角速度", d["vm"] * a_rad / tim, "rad/s", "Vm·Φ ÷ t", 4)
    a_max = c.out("a_max", "轉塔最大角加速度", d["am"] * a_rad / tim**2, "rad/s²", "Am·Φ ÷ t²", 3)
    if jl:
        c.out("t_out", "分度時轉塔慣性扭矩", jl * a_max, "N·m", "J·α", 2)
    rpm = c.out("cam_rpm", "凸輪軸所需最高轉速", w * i * 60 / (2 * math.pi), "rpm", "ω·i × 60 ÷ 2π", 0)
    c.check("導程角（壓力角）", pa, "<=", cfg["pressure_max"], "°")
    c.check("凸輪軸轉速", rpm, "<=", nmax, "rpm", "超過時加長分度時間或改用多頭凸輪")
    if rd > 0 and rw / rd > 1.0:
        c.notes.append("滾子寬度大於外徑，請確認滾子型錄的寬度")
    if curve in cc.INFINITE_JERK:
        c.notes.append("簡諧曲線在起點與終點加速度不連續（躍度無限大）")
    tt = np.linspace(0, 1, 721)
    s, v, a, j = cc.evaluate(curve, tt, cv)
    _chart(c, curve=curve, curves=[curve], cv=cv, x=tt * tim, x_label="時間", x_unit="s",
           series=[("s", "轉塔角位移", "°", s * ang), ("v", "角速度", "rad/s", v * a_rad / tim),
                   ("a", "角加速度", "rad/s²", a * a_rad / tim**2),
                   ("j", "角躍度", "rad/s³", j * a_rad / tim**3)])
    # 輪廓：轉塔角 −包角/2～包角/2，凸輪角 θ = i·φ
    tg = _grid(i * wrap, step, -i * wrap / 2)
    phi = tg / i
    alpha = np.full_like(tg, pa)
    c.cam = {"kind": "roller_gear", "columns": ["theta_deg", "phi_deg", "x", "y", "z", "axis_x", "axis_y", "axis_z", "pressure_deg"],
             "rows": _roller_gear_rows(tg, phi, rr, cdist, alpha),
             "plane": {"x": rc * tg, "y": rr * phi, "rr": rd / 2}}
    return {"z": z, "starts": n, "turret_r": rr, "center": cdist, "roller_d": rd, "roller_w": rw, "wrap": wrap, "index_angle": ang,
            "index_time": tim, "curve": curve, "cv_ratio": cv, "load_j": jl, "cam_max_rpm": nmax, "step": step}


# ---------------------------------------------------------------- 筒型凸輪


def _barrel_program(f: str, p: dict):
    """回傳 (segs, 起始值, 弧長係數 k, 軸向位置函式)。從動量：直動 mm、擺動／分度 rad。"""
    if f == "indexing":
        beta = 2 * math.pi / p["stops"]
        segs = [(0.0, math.radians(p["theta_h"]), p["rise_curve"], beta)]
        return segs, 0.0, p["turret_r"], lambda q: p["turret_r"] * np.sin(q - beta / 2)
    if f == "oscillating":
        amp = math.radians(p["psi"])
        k, axial = p["arm_l"], (lambda q: p["arm_l"] * np.sin(q - amp / 2))
    else:
        amp = p["stroke"]
        k, axial = 1.0, (lambda q: q - amp / 2)
    r1, dh, r2 = (math.radians(p[k_]) for k_ in ("rise_angle", "dwell_high", "return_angle"))
    segs = [(0.0, r1, p["rise_curve"], amp), (r1 + dh, r2, p["return_curve"], -amp)]
    return segs, 0.0, k, axial


def cam_barrel(x: dict, cfg: dict, c) -> dict:
    _num, _choice, fail = _helpers()
    f = _choice(x, "follower", "從動型式", FOLLOWERS)
    rp, rd, rw = _num(x, "rp", "凸輪節圓半徑"), _num(x, "roller_d", "溝槽滾子外徑"), _num(x, "roller_w", "滾子寬度")
    ri = rp - rw / 2
    if ri <= 0:
        fail(422, "凸輪節圓半徑要大於滾子寬度的一半")
    p: dict = {"follower": f, "rp": rp, "roller_d": rd, "roller_w": rw}
    p["rise_curve"] = _choice(x, "rise_curve", "升程曲線", cc.CURVES)
    if f == "indexing":
        p["stops"] = _int(_num(x, "stops", "分度數"), "分度數", 2)
        p["turret_r"] = _num(x, "turret_r", "轉塔滾子節圓半徑")
        p["theta_h"] = _num(x, "theta_h", "分度期凸輪角")
        if p["theta_h"] >= 360:
            fail(422, "分度期凸輪角要小於 360°")
        curves = [p["rise_curve"]]
    else:
        if f == "translating":
            p["stroke"] = _num(x, "stroke", "行程")
        else:
            p["psi"], p["arm_l"] = _num(x, "psi", "擺角"), _num(x, "arm_l", "擺臂長")
            if p["psi"] >= 120:
                fail(422, "擺角要小於 120°")
        p["rise_angle"] = _num(x, "rise_angle", "升程角")
        p["dwell_high"] = _num(x, "dwell_high", "高停留角", allow_zero=True)
        p["return_angle"] = _num(x, "return_angle", "回程角")
        if p["rise_angle"] + p["dwell_high"] + p["return_angle"] > 360 + 1e-9:
            fail(422, "升程角、高停留角與回程角合計不能超過 360°")
        p["return_curve"] = _choice(x, "return_curve", "回程曲線", cc.CURVES)
        curves = [p["rise_curve"], p["return_curve"]]
    cv = _cv(x, curves)
    p["cv_ratio"] = cv
    rpm = p["cam_rpm"] = _num(x, "cam_rpm", "凸輪轉速")
    rot = f != "translating"
    if rot:
        p["inertia"] = _num(x, "inertia", "負載慣量", allow_zero=True)
        p["ext_torque"] = _num(x, "ext_torque", "外加扭矩", required=False, allow_zero=True) or 0.0
    else:
        p["mass"] = _num(x, "mass", "從動件質量", allow_zero=True)
        p["ext_force"] = _num(x, "ext_force", "外力", required=False, allow_zero=True) or 0.0
    p["eff"] = _eff(x)
    p["margin"] = _num(x, "margin", "兩側餘量", required=False, allow_zero=True) or 0.0
    p["step"] = _step(x)

    segs, y0, k, axial = _barrel_program(f, p)
    wc = 2 * math.pi * rpm / 60
    theta = np.radians(np.arange(0.0, 360.0 + 1e-9, ANALYSIS_STEP))
    q, q1, q2, q3 = program(theta, segs, cv, y0)
    vel, acc, jerk = q1 * wc, q2 * wc**2, q3 * wc**3
    # 滾子處沿從動方向的力（N）
    if rot:
        force = (p["inertia"] * acc + p["ext_torque"] * np.sign(q1)) / (k / 1000)
        c.out("v_max", "從動件最大角速度", float(np.abs(vel).max()), "rad/s", "max|dq/dθ|·ω", 4)
        c.out("a_max", "從動件最大角加速度", float(np.abs(acc).max()), "rad/s²", "max|d²q/dθ²|·ω²", 3)
    else:
        force = p["mass"] * acc / 1000 + p["ext_force"] * np.sign(q1)
        c.out("v_max", "從動件最大速度", float(np.abs(vel).max()), "mm/s", "max|ds/dθ|·ω", 2)
        c.out("a_max", "從動件最大加速度", float(np.abs(acc).max()) / 1000, "m/s²", "max|d²s/dθ²|·ω²", 3)
    y1, y2 = k * q1, k * q2
    alpha_i, _ = plane(y1, y2, ri)
    _, rho = plane(y1, y2, rp)
    c.out("f_max", "滾子處最大推力", float(np.abs(force).max()), "N",
          "直動 m·a + F外；擺動／分度 (J·α + T外) ÷ 臂長", 1)
    fn = np.abs(force) / np.cos(np.radians(alpha_i))
    c.out("fn_max", "滾子最大法向力", float(fn.max()), "N", "F ÷ cos α（內側壓力角）", 1)
    tq = np.abs(force * y1) / 1000 / p["eff"]
    t_cam = c.out("t_cam", "凸輪軸峰值扭矩", float(tq.max()), "N·m", "max|F·dy/dθ| ÷ 效率", 3)
    c.out("power", "所需輸入功率（峰值）", t_cam * wc / 1000, "kW", "T凸輪 × ω凸輪", 3)
    pa = c.out("pressure_angle", "最大壓力角（溝槽內側）", float(alpha_i.max()), "°", "tan α = dy/dθ ÷ (rp − w/2)", 2)
    rmin = float(rho.min())
    c.out("rho_min", "節曲線最小曲率半徑", rmin, "mm", "ρ = (1 + y′²)^1.5 ÷ |y″|（節圓展開）", 2)
    y_rng = float(k * (q.max() - q.min()))
    c.out("cam_len", "凸輪最小長度估算", y_rng + rd + 2 * p["margin"], "mm", "從動件弧長行程 + 滾子外徑 + 兩側餘量", 1)
    lim = cfg[f"pressure_{f}"]
    c.check("最大壓力角", pa, "<=", lim, "°", "以溝槽內側半徑計算（最陡）")
    c.check("最小曲率半徑 ÷ 滾子半徑", rmin / (rd / 2), ">=", cfg["undercut_factor"], "", "小於 1 會根切")
    if any(cv_ in cc.INFINITE_JERK for cv_ in curves):
        c.notes.append("簡諧曲線與停留段接合處加速度不連續（躍度無限大）")
    if f == "oscillating":
        c.notes.append("擺動從動以擺臂端弧長 L·ψ 展開計算壓力角；擺角大時與實際略有差異")
    u = "°" if rot else "mm"
    disp = np.degrees(q) if rot else q
    _chart(c, curve=p["rise_curve"], curves=curves, cv=cv, x=np.degrees(theta), x_label="凸輪角", x_unit="°",
           series=[("s", "從動件位移", u, disp), ("v", "速度", "rad/s" if rot else "mm/s", vel),
                   ("a", "加速度", "rad/s²" if rot else "m/s²", acc if rot else acc / 1000),
                   ("j", "躍度", "rad/s³" if rot else "m/s³", jerk if rot else jerk / 1000)],
           pressure=alpha_i, rho=rho, pressure_max=lim, rho_min=round(rd / 2 * cfg["undercut_factor"], 3))
    # 輪廓：溝槽中心線
    tg = _grid(360.0, p["step"])
    g, g1, g2, _ = program(tg, segs, cv, y0)
    ga, _ = plane(k * g1, k * g2, ri)
    ax = axial(g)
    rows = [[round(math.degrees(tg[i]), 4), round(rp * math.cos(tg[i]), 4), round(rp * math.sin(tg[i]), 4), round(float(ax[i]), 4),
             round(math.degrees(g[i]) if rot else float(g[i]), 5), round(float(ga[i]), 3)] for i in range(len(tg))]
    c.cam = {"kind": "barrel", "columns": ["theta_deg", "x", "y", "z", "follower_deg" if rot else "follower_mm", "pressure_deg"],
             "rows": rows, "plane": {"x": rp * tg, "y": k * g, "rr": rd / 2}}
    return p


CAM_FUNCS = {"cam_index": cam_index, "cam_lead": cam_lead, "cam_barrel": cam_barrel}


# ---------------------------------------------------------------- 匯出


def to_csv(cam: dict) -> bytes:
    lines = [",".join(cam["columns"])]
    lines += [",".join(f"{v:g}" if isinstance(v, (int, float)) else str(v) for v in r) for r in cam["rows"]]
    return ("\n".join(lines) + "\n").encode("utf-8")


def _dxf_line(out: list, layer: str, p1, p2):
    out += ["0", "LINE", "8", layer, "10", f"{p1[0]:.4f}", "20", f"{p1[1]:.4f}", "30", "0.0",
            "11", f"{p2[0]:.4f}", "21", f"{p2[1]:.4f}", "31", "0.0"]


def to_dxf(cam: dict) -> bytes:
    """展開平面的節曲線（PITCH）與兩側溝壁 ±滾子半徑（WALL），R12 LINE。"""
    x, y, r = np.asarray(cam["plane"]["x"], float), np.asarray(cam["plane"]["y"], float), float(cam["plane"]["rr"])
    dy = np.gradient(y, x)
    nrm = np.sqrt(1 + dy**2)
    nx, ny = -dy / nrm, 1 / nrm
    out = ["0", "SECTION", "2", "HEADER", "9", "$ACADVER", "1", "AC1009", "9", "$INSUNITS", "70", "4", "0", "ENDSEC",
           "0", "SECTION", "2", "TABLES", "0", "TABLE", "2", "LAYER", "70", "2"]
    for name, color in (("PITCH", 1), ("WALL", 5)):
        out += ["0", "LAYER", "2", name, "70", "0", "62", str(color), "6", "CONTINUOUS"]
    out += ["0", "ENDTAB", "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES"]
    paths = [("PITCH", x, y), ("WALL", x + r * nx, y + r * ny), ("WALL", x - r * nx, y - r * ny)]
    for layer, px, py in paths:
        for i in range(len(px) - 1):
            _dxf_line(out, layer, (px[i], py[i]), (px[i + 1], py[i + 1]))
    out += ["0", "ENDSEC", "0", "EOF"]
    return ("\n".join(out) + "\n").encode("ascii")

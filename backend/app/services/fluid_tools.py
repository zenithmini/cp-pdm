"""油壓與氣壓迴路（P63）：夾緊缸與夾緊扭矩、油壓缸與泵浦、配管壓損與管徑、蓄壓器、耗氣量與空壓機。"""

from __future__ import annotations

import math

import numpy as np

from app.services.spindle_tools import _curve, _f, _opts

GROUP_FLUID = "油壓與氣壓"
P_ATM = 0.1013  # MPa

CLAMP_TYPES = {"hydraulic": "油壓夾緊", "pneumatic": "氣壓夾緊", "booster": "氣壓增壓夾緊",
               "spring_hyd": "碟形彈簧夾緊、油壓鬆開", "spring_air": "碟形彈簧夾緊、氣壓鬆開"}
PRESSURE_CLAMP = ("hydraulic", "pneumatic", "booster")
SPRING_CLAMP = ("spring_hyd", "spring_air")
MOUNTS = {"pin_pin": ("兩端鉸接（K = 1）", 1.0), "fix_pin": ("一端固定一端鉸接（K = 0.7）", 0.7),
          "fix_fix": ("兩端固定（K = 0.5）", 0.5), "fix_free": ("一端固定一端自由（K = 2）", 2.0)}
LINES = {"suction": "吸入管", "pressure": "壓力管", "return": "回油管"}
PIPE_IDS = [4, 6, 8, 10, 12.7, 15, 19, 25, 32, 38, 50]
ACC_SIZES = [0.16, 0.32, 0.5, 0.7, 1.0, 1.4, 2.5, 4.0, 5.0, 10.0, 20.0]

FLUID_DEFAULTS = {
    "clamp_cylinder": {"sf": 1.5, "release_margin": 1.2},
    "hyd_cylinder": {"thrust_margin": 1.25, "buckle_sf": 3.5},
    "pipe_loss": {"v_suction": 1.2, "v_pressure": 4.5, "v_return": 3.0, "k_elbow": 1.2, "k_tee": 1.5, "k_valve": 0.2},
    "accumulator": {"p0_ratio": 0.9, "p2_p0_max": 4.0},
    "air_consumption": {"comp_margin": 1.3, "nozzle_ce": 0.8},
}
FLUID_LABELS = {
    "clamp_cylinder": {"sf": "夾緊安全係數下限", "release_margin": "供給壓力 ÷ 鬆開所需壓力下限"},
    "hyd_cylinder": {"thrust_margin": "推力（拉力）÷ 負荷下限", "buckle_sf": "挫曲安全係數下限"},
    "pipe_loss": {"v_suction": "吸入管建議流速上限（m/s）", "v_pressure": "壓力管建議流速上限（m/s）", "v_return": "回油管建議流速上限（m/s）",
                  "k_elbow": "90° 彎頭損失係數 K", "k_tee": "三通損失係數 K", "k_valve": "球閥（全開）損失係數 K"},
    "accumulator": {"p0_ratio": "預充壓 ÷ 最低工作壓上限（絕對壓）", "p2_p0_max": "最高工作壓 ÷ 預充壓上限（絕對壓）"},
    "air_consumption": {"comp_margin": "空壓機容量餘裕倍數", "nozzle_ce": "噴嘴有效斷面積係數（÷ 幾何面積）"},
}

_P = {"type": list(PRESSURE_CLAMP)}
_S = {"type": list(SPRING_CLAMP)}


def _air_groups():
    out = []
    for i in range(1, 5):
        req = i == 1
        p = f"a{i}_"
        out += [
            _f(f"{p}bore", f"第 {i} 組缸徑", "mm", 63 if req else None, required=req),
            _f(f"{p}stroke", f"第 {i} 組行程", "mm", 100 if req else None, required=False),
            _f(f"{p}cpm", f"第 {i} 組每分鐘循環次數", "次/min", 6 if req else None, required=False),
            _f(f"{p}act", f"第 {i} 組動作", kind="select", default="double", options=_opts({"double": "雙動", "single": "單動（彈簧回位）"})),
            _f(f"{p}n", f"第 {i} 組個數", "支", 2 if req else 1, required=False),
        ]
    return out


FLUID_TOOLS = {
    "clamp_cylinder": {
        "label": "夾緊缸與夾緊扭矩", "group": GROUP_FLUID, "standard": "壓力 × 面積、碟形彈簧型錄力；摩擦夾緊 T = μ·F·R·z",
        "fields": [
            _f("type", "夾緊方式", kind="select", default="hydraulic", options=_opts(CLAMP_TYPES)),
            _f("piston_od", "活塞外徑", "mm", 260), _f("piston_id", "活塞內徑", "mm", 200, required=False, help="環形活塞；實心活塞填 0"),
            _f("pressure", "供給壓力", "MPa", 3.5, help="氣壓增壓夾緊填氣壓"),
            _f("booster", "增壓比", "", 10, show={"type": ["booster"]}),
            _f("seal_loss", "密封摩擦損失", "%", 5, required=False),
            _f("return_f", "回位彈簧力", "N", None, required=False, show=_P),
            _f("spring_f", "碟形彈簧單組型錄力（工作變形時）", "N", 4000, show=_S),
            _f("spring_n", "並聯組數", "組", 12, show=_S),
            _f("spring_k", "單組彈簧率", "N/mm", 2000, show=_S),
            _f("wear", "磨耗與調整裕度", "mm", 0.2, required=False, show=_S, help="摩擦面磨耗後彈簧伸長、夾緊力下降"),
            _f("release_s", "鬆開所需額外壓縮量", "mm", 0.5, required=False, show=_S),
            _f("ring_od", "摩擦環外徑", "mm", 300), _f("ring_id", "摩擦環內徑", "mm", 220),
            _f("faces", "摩擦面數", "面", 2), _f("mu", "摩擦係數", "", 0.15),
            _f("required", "需求扭矩（轉盤側）", "N·m", 500, help="可從轉台馬達選型紀錄帶入加工時保持扭矩"),
            _f("stroke", "夾緊（鬆開）行程", "mm", 1.0),
            _f("flow", "供油（供氣）流量", "L/min", None, required=False, help="填了算夾緊時間"),
        ],
    },
    "hyd_cylinder": {
        "label": "油壓缸與泵浦選定", "group": GROUP_FLUID, "standard": "推力 = p·A·η；Euler 挫曲",
        "fields": [
            _f("bore", "缸徑 D", "mm", 63), _f("rod", "桿徑 d", "mm", 36), _f("stroke", "行程", "mm", 300),
            _f("load_push", "推出負荷", "N", 15000), _f("load_pull", "拉回負荷", "N", 10000, required=False),
            _f("v_push", "推出速度", "mm/s", 50), _f("v_pull", "拉回速度", "mm/s", 80),
            _f("pressure", "系統壓力", "MPa", 7), _f("eff", "缸效率", "", 0.9),
            _f("mount", "安裝方式（挫曲）", kind="select", default="pin_pin", options=[{"value": k, "label": v[0]} for k, v in MOUNTS.items()]),
            _f("buckle_l", "挫曲長度（全伸出時安裝點間距）", "mm", 600),
            _f("e_mod", "活塞桿楊氏係數", "GPa", 206),
            _f("count", "同時動作缸數", "支", 1),
            _f("vol_eff", "泵浦容積效率", "", 0.92), _f("total_eff", "泵浦總效率", "", 0.85),
            _f("motor_rpm", "馬達轉速", "rpm", 1450), _f("pump_rated", "泵浦額定壓力", "MPa", 14),
        ],
    },
    "pipe_loss": {
        "label": "配管壓損與管徑", "group": GROUP_FLUID, "standard": "Darcy–Weisbach（層流 75/Re、紊流 Blasius）",
        "fields": [
            _f("flow", "流量", "L/min", 11, help="可從油壓缸紀錄帶入泵浦流量"),
            _f("pipe_id", "管內徑", "mm", 8), _f("length", "管長", "m", 3),
            _f("line", "管路種類", kind="select", default="pressure", options=_opts(LINES)),
            _f("rho", "油密度", "kg/m³", 870), _f("visc", "運轉動黏度", "mm²/s", 32, help="可從潤滑選定紀錄帶入"),
            _f("elbows", "90° 彎頭數", "個", 4, required=False), _f("tees", "三通數", "個", 1, required=False),
            _f("valves", "球閥數", "個", 1, required=False),
            _f("valve_dp", "閥類壓降（型錄值）", "MPa", 0.3, required=False, help="方向閥、過濾器等合計"),
            _f("allow_dp", "允許總壓降", "MPa", 1.0),
        ],
    },
    "accumulator": {
        "label": "蓄壓器容量", "group": GROUP_FLUID, "standard": "波以耳定律 p·Vⁿ = 常數（絕對壓）",
        "fields": [
            _f("p0", "預充壓 p0", "MPa", 4), _f("p1", "最低工作壓 p1", "MPa", 5), _f("p2", "最高工作壓 p2", "MPa", 7),
            _f("dv", "每次排出油量", "cm³", 200, help="可從夾緊缸紀錄帶入每次夾緊油量"),
            _f("cycles", "需連續供給次數", "次", 1),
            _f("process", "過程", kind="select", default="adiabatic",
               options=_opts({"adiabatic": "絕熱（快速放出，n = 1.4）", "isothermal": "等溫（緩慢，n = 1）"})),
            _f("leak", "洩漏量", "cm³/min", None, required=False, help="填了算保壓時間"),
        ],
    },
    "air_consumption": {
        "label": "耗氣量與空壓機", "group": GROUP_FLUID, "standard": "Q = A·行程·(p + 0.1013) ÷ 0.1013 × 次數（ANR）",
        "fields": [
            *_air_groups(),
            _f("pressure", "使用壓力", "MPa", 0.5),
            _f("nozzle_d", "吹氣噴嘴口徑", "mm", 1.5, required=False), _f("nozzle_n", "噴嘴個數", "個", 2, required=False),
            _f("nozzle_duty", "噴嘴使用率", "", 0.2, required=False, help="0～1，吹氣時間 ÷ 循環時間"),
            _f("leak", "管路洩漏比例", "", 0.1, required=False),
            _f("comp", "空壓機供氣量", "L/min（ANR）", 500),
        ],
    },
}


def _helpers():
    from app.services.mech_calc import _choice, _cyl_r, _num, fail

    return _num, _choice, fail, _cyl_r


# ---------------------------------------------------------------- 夾緊缸


def clamp_cylinder(x: dict, cfg: dict, c) -> dict:
    _num, _choice, fail, _cyl_r = _helpers()
    typ = _choice(x, "type", "夾緊方式", CLAMP_TYPES)
    po = _num(x, "piston_od", "活塞外徑")
    pi = _num(x, "piston_id", "活塞內徑", required=False, allow_zero=True) or 0.0
    p = _num(x, "pressure", "供給壓力")
    loss = (_num(x, "seal_loss", "密封摩擦損失", required=False, allow_zero=True) or 0.0) / 100
    od, id_ = _num(x, "ring_od", "摩擦環外徑"), _num(x, "ring_id", "摩擦環內徑", allow_zero=True)
    z, mu, req = _num(x, "faces", "摩擦面數"), _num(x, "mu", "摩擦係數"), _num(x, "required", "需求扭矩")
    stroke = _num(x, "stroke", "行程")
    flow = _num(x, "flow", "流量", required=False)
    if pi >= po:
        fail(422, "活塞內徑要小於外徑")
    if id_ >= od:
        fail(422, "摩擦環內徑要小於外徑")
    if loss >= 1:
        fail(422, "密封摩擦損失要小於 100 %")
    clean = {"type": typ, "piston_od": po, "piston_id": pi, "pressure": p, "seal_loss": loss * 100, "ring_od": od, "ring_id": id_,
             "faces": z, "mu": mu, "required": req, "stroke": stroke, "flow": flow}
    area = c.out("area", "受壓面積", math.pi / 4 * (po**2 - pi**2), "mm²", "π/4·(外徑² − 內徑²)", 0)
    r = c.out("r_eff", "有效摩擦半徑", _cyl_r(od, id_), "mm", "⅔·(ro³ − ri³) ÷ (ro² − ri²)", 2)
    k_t = mu * r * z / 1000  # N·m per N
    sf = cfg["sf"]
    need_t = req * sf
    if typ in PRESSURE_CLAMP:
        ratio = 1.0
        if typ == "booster":
            ratio = _num(x, "booster", "增壓比")
            clean["booster"] = ratio
        ret = _num(x, "return_f", "回位彈簧力", required=False, allow_zero=True) or 0.0
        clean["return_f"] = ret or None
        pc = c.out("p_cyl", "缸內壓力", p * ratio, "MPa", "供給壓力 × 增壓比" if typ == "booster" else "供給壓力", 2)
        f = c.out("force", "夾緊力", pc * area * (1 - loss) - ret, "N", "p·A·(1 − 摩擦損失) − 回位彈簧力", 0)
        t = c.out("torque", "夾緊扭矩", k_t * f, "N·m", "μ·F·R·z", 1)
        c.out("p_need", "達到安全係數所需供給壓力", (need_t / k_t + ret) / (area * (1 - loss)) / ratio, "MPa",
              "(需求 × 安全係數 ÷ (μ·R·z) + 回位彈簧) ÷ (A·(1 − 損失)) ÷ 增壓比", 3)
        ps = np.linspace(0, 2 * p, 101)
        ts = k_t * np.maximum(ps * ratio * area * (1 - loss) - ret, 0)
        _curve(c, "夾緊扭矩－供給壓力", "N·m", ps, "供給壓力", "MPa", [("夾緊扭矩", ts)],
               limits=[{"value": round(need_t, 3), "label": "下限"}], markers=[{"x": round(p, 3), "y": round(t, 2), "label": "使用點"}])
        if typ in ("pneumatic", "booster") and p > 1.0:
            c.notes.append("氣壓一般在 0.4～0.7 MPa，請確認供氣壓力")
    else:
        fs1, n, k1 = _num(x, "spring_f", "碟形彈簧力"), _num(x, "spring_n", "並聯組數"), _num(x, "spring_k", "彈簧率")
        wear = _num(x, "wear", "磨耗裕度", required=False, allow_zero=True) or 0.0
        rel = _num(x, "release_s", "鬆開壓縮量", required=False, allow_zero=True) or 0.0
        clean.update({"spring_f": fs1, "spring_n": n, "spring_k": k1, "wear": wear, "release_s": rel})
        fs, k = c.out("spring_total", "彈簧總力（工作變形時）", fs1 * n, "N", "單組力 × 組數", 0), k1 * n
        f = c.out("force", "夾緊力（磨耗後）", max(fs - k * wear, 0.0), "N", "Fs − k·磨耗裕度", 0)
        t = c.out("torque", "夾緊扭矩", k_t * f, "N·m", "μ·F·R·z", 1)
        pr = c.out("p_release", "鬆開所需壓力", (fs + k * rel) / (area * (1 - loss)), "MPa", "(Fs + k·鬆開壓縮量) ÷ (A·(1 − 摩擦損失))", 3)
        c.check("供給壓力 ÷ 鬆開所需壓力", p / pr, ">=", cfg["release_margin"], "", "壓力不足時無法完全鬆開，分度會拖磨")
        ws = np.linspace(0, max(1.0, 5 * wear, fs / k), 101)
        ts = k_t * np.maximum(fs - k * ws, 0)
        _curve(c, "夾緊扭矩－磨耗量", "N·m", ws, "磨耗量", "mm", [("夾緊扭矩", ts)],
               limits=[{"value": round(need_t, 3), "label": "下限"}], markers=[{"x": round(wear, 3), "y": round(t, 2), "label": "設計點"}])
        if typ == "spring_air" and p > 1.0:
            c.notes.append("氣壓一般在 0.4～0.7 MPa，請確認供氣壓力")
        c.notes.append("停電或失壓時由碟形彈簧保持夾緊")
    c.check("夾緊安全係數", t / req, ">=", sf, "", "夾緊扭矩 ÷ 需求扭矩")
    vol = c.out("vol_clamp", "每次夾緊（鬆開）油量", area * stroke / 1000, "cm³", "A·行程", 2)
    if flow:
        c.out("t_clamp", "夾緊（鬆開）時間", vol / 1000 / flow * 60, "s", "油量 ÷ 流量", 2)
    return clean


# ---------------------------------------------------------------- 油壓缸


def hyd_cylinder(x: dict, cfg: dict, c) -> dict:
    _num, _choice, fail, _ = _helpers()
    d, dr, st = _num(x, "bore", "缸徑"), _num(x, "rod", "桿徑"), _num(x, "stroke", "行程")
    fpush = _num(x, "load_push", "推出負荷")
    fpull = _num(x, "load_pull", "拉回負荷", required=False, allow_zero=True) or 0.0
    vpush, vpull = _num(x, "v_push", "推出速度"), _num(x, "v_pull", "拉回速度")
    p, eff = _num(x, "pressure", "系統壓力"), _num(x, "eff", "缸效率")
    mount = _choice(x, "mount", "安裝方式", MOUNTS)
    bl, e = _num(x, "buckle_l", "挫曲長度"), _num(x, "e_mod", "楊氏係數") * 1000
    n = _num(x, "count", "缸數")
    ve, te = _num(x, "vol_eff", "容積效率"), _num(x, "total_eff", "總效率")
    rpm, rated = _num(x, "motor_rpm", "馬達轉速"), _num(x, "pump_rated", "泵浦額定壓力")
    if dr >= d:
        fail(422, "桿徑要小於缸徑")
    for v, lab in ((eff, "缸效率"), (ve, "容積效率"), (te, "總效率")):
        if v > 1:
            fail(422, f"{lab}要在 0～1 之間")
    clean = {"bore": d, "rod": dr, "stroke": st, "load_push": fpush, "load_pull": fpull, "v_push": vpush, "v_pull": vpull, "pressure": p,
             "eff": eff, "mount": mount, "buckle_l": bl, "e_mod": e / 1000, "count": n, "vol_eff": ve, "total_eff": te, "motor_rpm": rpm,
             "pump_rated": rated}
    a1 = c.out("a_push", "推出面積", math.pi / 4 * d * d, "mm²", "π/4·D²", 0)
    a2 = c.out("a_pull", "拉回面積", math.pi / 4 * (d * d - dr * dr), "mm²", "π/4·(D² − d²)", 0)
    fp = c.out("f_push", "推力", p * a1 * eff, "N", "p·A₁·η", 0)
    fl = c.out("f_pull", "拉力", p * a2 * eff, "N", "p·A₂·η", 0)
    c.out("p_push", "推出所需壓力", fpush / (a1 * eff), "MPa", "負荷 ÷ (A₁·η)", 2)
    if fpull:
        c.out("p_pull", "拉回所需壓力", fpull / (a2 * eff), "MPa", "負荷 ÷ (A₂·η)", 2)
    q1 = c.out("q_push", "推出流量", a1 * vpush * n * 60 / 1e6, "L/min", "A₁·v·缸數", 2)
    q2 = c.out("q_pull", "拉回流量", a2 * vpull * n * 60 / 1e6, "L/min", "A₂·v·缸數", 2)
    qp = c.out("pump_flow", "泵浦所需流量", max(q1, q2) / ve, "L/min", "max(推出, 拉回) ÷ 容積效率", 2)
    c.out("pump_disp", "泵浦排量", qp / rpm * 1000, "cc/rev", "流量 ÷ 轉速", 2)
    kw = c.out("motor_kw", "馬達所需功率", p * qp / (60 * te), "kW", "p·Q ÷ (60·η總)", 2)
    c.out("heat_loss", "損失發熱", kw * (1 - te) * 1000, "W", "功率 × (1 − η總)", 0)
    c.out("t_push", "推出時間", st / vpush, "s", "行程 ÷ 速度", 2)
    kf = MOUNTS[mount][1]
    inertia = math.pi * dr**4 / 64
    fcr = c.out("f_buckle", "挫曲臨界負荷", math.pi**2 * e * inertia / (kf * bl) ** 2, "N", "π²·E·I ÷ (K·L)²", 0)
    c.check("推力 ÷ 推出負荷", fp / fpush, ">=", cfg["thrust_margin"])
    if fpull:
        c.check("拉力 ÷ 拉回負荷", fl / fpull, ">=", cfg["thrust_margin"])
    c.check("挫曲安全係數", fcr / fpush, ">=", cfg["buckle_sf"], "", "臨界負荷 ÷ 推出負荷")
    c.check("系統壓力", p, "<=", rated, "MPa")
    if kf * bl / (dr / 4) < 100:
        c.notes.append("細長比小於 100，Euler 公式偏不保守，可改用 Tetmajer／Johnson 公式檢討")
    c.extra["bars"] = [{"title": "各動作所需流量", "unit": "L/min", "items": [
        {"label": "推出", "value": round(q1, 4), "share": None}, {"label": "拉回", "value": round(q2, 4), "share": None}]}]
    return clean


# ---------------------------------------------------------------- 配管


def pipe_dp(q_lpm, d_mm, length_m, rho, visc, k_sum):
    """回傳（流速 m/s、Re、λ、直管壓損 MPa、接頭壓損 MPa）。"""
    a = math.pi / 4 * (d_mm / 1000) ** 2
    v = q_lpm / 60000 / a
    re = v * d_mm / 1000 / (visc * 1e-6)
    lam = 75 / re if re < 2300 else 0.3164 * re**-0.25
    dyn = rho * v * v / 2
    return v, re, lam, lam * length_m / (d_mm / 1000) * dyn / 1e6, k_sum * dyn / 1e6


def pipe_loss(x: dict, cfg: dict, c) -> dict:
    _num, _choice, fail, _ = _helpers()
    q, d, ln = _num(x, "flow", "流量"), _num(x, "pipe_id", "管內徑"), _num(x, "length", "管長", allow_zero=True)
    line = _choice(x, "line", "管路種類", LINES)
    rho, visc = _num(x, "rho", "油密度"), _num(x, "visc", "動黏度")
    ne = _num(x, "elbows", "彎頭數", required=False, allow_zero=True) or 0
    nt = _num(x, "tees", "三通數", required=False, allow_zero=True) or 0
    nv = _num(x, "valves", "球閥數", required=False, allow_zero=True) or 0
    vdp = _num(x, "valve_dp", "閥類壓降", required=False, allow_zero=True) or 0.0
    allow = _num(x, "allow_dp", "允許壓降")
    clean = {"flow": q, "pipe_id": d, "length": ln, "line": line, "rho": rho, "visc": visc, "elbows": ne, "tees": nt, "valves": nv,
             "valve_dp": vdp, "allow_dp": allow}
    ks = ne * cfg["k_elbow"] + nt * cfg["k_tee"] + nv * cfg["k_valve"]
    v, re, lam, dp_l, dp_k = pipe_dp(q, d, ln, rho, visc, ks)
    vv = c.out("v", "流速", v, "m/s", "Q ÷ A", 2)
    c.out("re", "雷諾數 Re", re, "", "v·d ÷ ν", 0)
    c.out("lam", "管摩擦係數 λ", lam, "", "層流 75 ÷ Re；紊流 0.3164·Re^−0.25", 4)
    c.out("dp_pipe", "直管壓損", dp_l, "MPa", "λ·(L/d)·ρv²/2", 4)
    c.out("dp_fit", "接頭壓損", dp_k, "MPa", "ΣK·ρv²/2", 4)
    tot = c.out("dp_total", "總壓降", dp_l + dp_k + vdp, "MPa", "直管 + 接頭 + 閥類", 4)
    vmax = cfg[f"v_{line}"]
    a_need = q / 60000 / vmax
    sug = next((s for s in PIPE_IDS if math.pi / 4 * (s / 1000) ** 2 >= a_need), None)
    if sug is not None:
        c.out("id_suggest", "建議最小管內徑", sug, "mm", f"流速 ≤ {vmax:g} m/s 的標準管內徑", 1)
    c.check("流速", vv, "<=", vmax, "m/s", f"{LINES[line]}建議值")
    c.check("總壓降", tot, "<=", allow, "MPa")
    if re >= 2300:
        c.notes.append("紊流：壓損隨流量約 1.75 次方增加")
    items = [("直管", dp_l), ("接頭", dp_k), ("閥類", vdp)]
    c.extra["bars"] = [{"title": "壓降組成", "unit": "MPa", "items": [
        {"label": lab, "value": round(v_, 5), "share": round(v_ / tot * 100, 1) if tot > 0 else None} for lab, v_ in items if v_ > 0]}]
    qs = np.linspace(q * 0.05, q * 2, 120)
    dps = [sum(pipe_dp(float(qq), d, ln, rho, visc, ks)[3:]) + vdp for qq in qs]
    _curve(c, "總壓降－流量", "MPa", qs, "流量", "L/min", [("總壓降", dps)], limits=[{"value": allow, "label": "允許"}],
           markers=[{"x": round(q, 3), "y": round(tot, 4), "label": "使用點"}])
    return clean


# ---------------------------------------------------------------- 蓄壓器


def acc_v0(p0, p1, p2, dv, n):
    """所需蓄壓器容量（與 dv 同單位）；壓力為表壓 MPa。"""
    a0, a1, a2 = p0 + P_ATM, p1 + P_ATM, p2 + P_ATM
    return dv / ((a0 / a1) ** (1 / n) - (a0 / a2) ** (1 / n))


def accumulator(x: dict, cfg: dict, c) -> dict:
    _num, _choice, fail, _ = _helpers()
    p0, p1, p2 = _num(x, "p0", "預充壓"), _num(x, "p1", "最低工作壓"), _num(x, "p2", "最高工作壓")
    dv1, cyc = _num(x, "dv", "排出油量"), _num(x, "cycles", "次數")
    proc = _choice(x, "process", "過程", ("adiabatic", "isothermal"))
    leak = _num(x, "leak", "洩漏量", required=False)
    if not p0 < p1 < p2:
        fail(422, "壓力要符合 預充壓 < 最低工作壓 < 最高工作壓")
    clean = {"p0": p0, "p1": p1, "p2": p2, "dv": dv1, "cycles": cyc, "process": proc, "leak": leak}
    n = 1.4 if proc == "adiabatic" else 1.0
    dv = c.out("dv_total", "所需排出油量", dv1 * cyc, "cm³", "每次 × 次數", 1)
    v0 = c.out("v0", "所需蓄壓器容量 V0", acc_v0(p0, p1, p2, dv, n) / 1000, "L", "ΔV ÷ ((p0/p1)^(1/n) − (p0/p2)^(1/n))（絕對壓）", 3)
    sug = next((s for s in ACC_SIZES if s >= v0), None)
    if sug is not None:
        a0, a1, a2 = p0 + P_ATM, p1 + P_ATM, p2 + P_ATM
        c.out("v_suggest", "建議標準容量", sug, "L", "不小於 V0 的最小標準容量", 2)
        c.out("dv_suggest", "建議容量可用油量", sug * 1000 * ((a0 / a1) ** (1 / n) - (a0 / a2) ** (1 / n)), "cm³", "", 1)
    else:
        c.notes.append("所需容量超過 20 L，請考慮多個蓄壓器並聯或加大壓力差")
    if leak:
        c.out("hold", "保壓時間（p2 降到 p1）", dv / leak, "min", "ΔV ÷ 洩漏量", 1)
    c.check("預充壓 ÷ 最低工作壓", (p0 + P_ATM) / (p1 + P_ATM), "<=", cfg["p0_ratio"], "", "預充壓太接近最低壓時可用油量很少")
    c.check("最高工作壓 ÷ 預充壓", (p2 + P_ATM) / (p0 + P_ATM), "<=", cfg["p2_p0_max"], "", "囊式蓄壓器的壓縮比限制")
    k = dv / (v0 * 1000)
    vs = np.linspace(0, 2 * max(sug or v0, v0), 101)
    mk = [{"x": round(sug, 3), "y": round(sug * 1000 * k, 2), "label": "建議容量"}] if sug else []
    _curve(c, "可用油量－蓄壓器容量", "cm³", vs, "蓄壓器容量", "L", [("可用油量", vs * 1000 * k)],
           limits=[{"value": round(dv, 3), "label": "所需"}], markers=mk)
    return clean


# ---------------------------------------------------------------- 耗氣量


def air_consumption(x: dict, cfg: dict, c) -> dict:
    _num, _choice, fail, _ = _helpers()
    p = _num(x, "pressure", "使用壓力")
    comp = _num(x, "comp", "空壓機供氣量")
    leak = _num(x, "leak", "洩漏比例", required=False, allow_zero=True) or 0.0
    clean: dict = {"pressure": p, "comp": comp, "leak": leak}
    ratio = (p + P_ATM) / P_ATM
    items = []
    for i in range(1, 5):
        pre = f"a{i}_"
        bore = _num(x, f"{pre}bore", f"第 {i} 組缸徑", required=i == 1)
        if not bore:
            continue
        st, cpm = _num(x, f"{pre}stroke", f"第 {i} 組行程"), _num(x, f"{pre}cpm", f"第 {i} 組循環次數")
        act = _choice(x, f"{pre}act", f"第 {i} 組動作", ("double", "single"))
        n = _num(x, f"{pre}n", f"第 {i} 組個數", required=False) or 1
        clean.update({f"{pre}bore": bore, f"{pre}stroke": st, f"{pre}cpm": cpm, f"{pre}act": act, f"{pre}n": n})
        q = math.pi / 4 * bore**2 * st / 1e6 * ratio * cpm * (2 if act == "double" else 1) * n
        qi = c.out(f"q{i}", f"第 {i} 組耗氣量", q, "L/min", "A·行程·(p + 0.1013) ÷ 0.1013 × 次數 × 動作 × 個數", 2)
        items.append((f"第 {i} 組缸（ø{bore:g}）", qi))
    nd = _num(x, "nozzle_d", "噴嘴口徑", required=False)
    if nd:
        nn = _num(x, "nozzle_n", "噴嘴個數", required=False) or 1
        duty = _num(x, "nozzle_duty", "噴嘴使用率", required=False) or 1.0
        if duty > 1:
            fail(422, "噴嘴使用率要在 0～1 之間")
        clean.update({"nozzle_d": nd, "nozzle_n": nn, "nozzle_duty": duty})
        s = cfg["nozzle_ce"] * math.pi / 4 * nd**2
        qn = c.out("q_nozzle", "吹氣耗氣量", 120 * s * (p + P_ATM) * nn * duty, "L/min", "120·S·(p + 0.1013) × 個數 × 使用率（音速流）", 2)
        items.append(("吹氣噴嘴", qn))
    base = sum(v for _, v in items)
    if leak:
        items.append(("管路洩漏", c.out("q_leak", "洩漏量", base * leak, "L/min", "合計 × 洩漏比例", 2)))
    tot = c.out("q_total", "總耗氣量", base * (1 + leak), "L/min", "（ANR）", 2)
    need = c.out("comp_need", "需求空壓機容量", tot * cfg["comp_margin"], "L/min", "總耗氣量 × 餘裕", 1)
    c.check("空壓機供氣量", comp, ">=", round(need, 3), "L/min")
    c.extra["bars"] = [{"title": "耗氣量組成", "unit": "L/min", "items": sorted(
        [{"label": lab, "value": round(v, 4), "share": round(v / tot * 100, 1)} for lab, v in items], key=lambda r: -r["value"])}]
    return clean


FLUID_FUNCS = {"clamp_cylinder": clamp_cylinder, "hyd_cylinder": hyd_cylinder, "pipe_loss": pipe_loss, "accumulator": accumulator,
               "air_consumption": air_consumption}

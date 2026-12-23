"""熱變位與潤滑（P62）：軸承發熱與溫升、熱伸長與預壓變化、潤滑選定與修正壽命、冷卻系統容量。"""

from __future__ import annotations

import math

import numpy as np

from app.services.spindle_tools import _curve, _f, _opts

GROUP_THERMAL = "熱變位與潤滑"
ARCSEC = 206264.806

BTYPES = {"angular": "角接觸球軸承", "deep": "深溝球軸承", "roller": "圓筒滾子軸承", "cross": "交叉滾子軸承"}
LUBES = {"grease": "油脂", "oilair": "油氣", "bath": "油浴"}
# 線膨脹係數（10⁻⁶/K）
ALPHA = {"steel": 11.5, "cast": 10.5, "sus": 17.3, "al": 23.0, "direct": None}
ALPHA_LABELS = {"steel": "鋼 11.5", "cast": "鑄鐵 10.5", "sus": "不鏽鋼 17.3", "al": "鋁合金 23", "direct": "直接填"}
# ISO VG → 100 °C 動黏度（mm²/s），礦物油 VI 約 95～100 的代表值
NU100 = {10: 2.6, 15: 3.3, 22: 4.2, 32: 5.3, 46: 6.7, 68: 8.6, 100: 11.1, 150: 14.6, 220: 18.6}
VGS = list(NU100)
EC = {"1": "極潔淨（1）", "0.8": "潔淨（0.8）", "0.5": "一般（0.5）", "0.3": "輕微汙染（0.3）", "0.1": "汙染（0.1）"}
A1 = {"90": 1.0, "95": 0.64, "96": 0.55, "97": 0.47, "98": 0.37, "99": 0.25}
MEDIA = {"water": ("水", 1000.0, 4.18), "oil": ("切削油／潤滑油", 870.0, 1.9)}
GREASE_K = {"ball": 10.0, "roller": 5.0, "taper": 1.0}

_F0 = {f"f0_{t}_{lb}": v for t, vals in {"angular": (2.0, 1.0, 3.3), "deep": (1.5, 1.0, 2.0), "roller": (1.0, 1.0, 2.2),
                                          "cross": (3.0, 3.0, 4.5)}.items() for lb, v in zip(LUBES, vals)}
THERMAL_DEFAULTS = {
    "bearing_heat": {"h_conv": 15.0, "t_max": 70.0, "dt_max": 25.0, **_F0},
    "thermal_growth": {"preload_factor": 3.0},
    "lubrication": {"kappa_min": 1.0},
    "cooling": {"cap_margin": 1.2},
}
THERMAL_LABELS = {
    "bearing_heat": {"h_conv": "外殼熱傳係數（W/m²K）", "t_max": "軸承容許溫度（°C）", "dt_max": "容許溫升（K）",
                     **{k: f"黏性摩擦係數 f₀：{BTYPES[k.split('_')[1]]}（{LUBES[k.split('_')[2]]}）" for k in _F0}},
    "thermal_growth": {"preload_factor": "運轉中預壓 ÷ 初始預壓上限"},
    "lubrication": {"kappa_min": "黏度比 κ 下限"},
    "cooling": {"cap_margin": "冷卻容量餘裕倍數"},
}


def _bearing_fields(i: int, label: str, btype: str, n: int, d: float, od: float, c0, fr: float, fa: float, required=True):
    p = f"b{i}_"
    types = BTYPES if required else {"none": "不計", **BTYPES}
    show = {} if required else {f"{p}type": list(BTYPES)}
    return [
        _f(f"{p}type", f"{label}型式", kind="select", default=btype, options=_opts(types)),
        _f(f"{p}n", f"{label}個數", "顆", n, show=show), _f(f"{p}d", f"{label}內徑 d", "mm", d, show=show),
        _f(f"{p}od", f"{label}外徑 D", "mm", od, show=show),
        _f(f"{p}c0", f"{label}單顆 C0", "kN", c0, show={f"{p}type": ["angular", "deep"]}),
        _f(f"{p}fr", f"{label}單顆徑向負荷 Fr", "N", fr, show=show),
        _f(f"{p}fa", f"{label}單顆軸向負荷 Fa（含預壓）", "N", fa, required=False, show=show),
    ]


def _alpha_fields(key: str, label: str, default: str, show=None):
    s = dict(show or {})
    return [_f(key, f"{label}材料", kind="select", default=default, options=_opts(ALPHA_LABELS), show=s),
            _f(f"{key}_a", f"{label}線膨脹係數", "10⁻⁶/K", None, required=False, show={**s, key: ["direct"]})]


THERMAL_TOOLS = {
    "bearing_heat": {
        "label": "軸承發熱與溫升", "group": GROUP_THERMAL, "standard": "Palmgren 摩擦力矩（簡化，以軸承型錄計算為準）",
        "fields": [
            *_bearing_fields(1, "前軸承", "angular", 2, 70, 110, 44, 1333, 1400),
            *_bearing_fields(2, "後軸承", "roller", 1, 60, 95, None, 667, 0, required=False),
            _f("rpm", "轉速", "rpm", 5000, help="可從主軸軸承配置紀錄帶入"),
            _f("lube", "潤滑方式", kind="select", default="oilair", options=_opts(LUBES)),
            _f("visc", "運轉黏度 ν", "mm²/s", 22, help="運轉溫度下潤滑油（或油脂基油）的動黏度"),
            _f("area", "外殼散熱面積", "m²", 0.35),
            _f("cool_share", "冷卻帶走比例", "", 0.6, required=False, help="0～1；沒有冷卻填 0"),
            _f("ambient", "環境溫度", "°C", 20),
        ],
    },
    "thermal_growth": {
        "label": "熱伸長與預壓變化", "group": GROUP_THERMAL, "standard": "線膨脹估算（簡化）",
        "fields": [
            _f("target", "對象", kind="select", default="spindle", options=_opts({"spindle": "主軸", "turntable": "滾齒凸輪轉台"})),
            *_alpha_fields("shaft_mat", "主軸", "steel", {"target": ["spindle"]}),
            *_alpha_fields("house_mat", "箱體", "cast"),
            _f("dt_shaft", "主軸溫升", "K", 20, show={"target": ["spindle"]}, help="可從軸承發熱紀錄帶入"),
            _f("dt_house", "箱體溫升", "K", 12),
            _f("span", "軸承跨距 L", "mm", 300, show={"target": ["spindle"]}),
            _f("nose", "懸伸 a", "mm", 100, show={"target": ["spindle"]}),
            _f("fixed", "軸向固定側", kind="select", default="front", options=_opts({"front": "前軸承固定（後側游動）", "rear": "後軸承固定"}),
               show={"target": ["spindle"]}),
            _f("dt_io", "前軸承內外圈溫差", "K", 3, required=False, show={"target": ["spindle"]}),
            _f("angle", "前軸承接觸角", "°", 15, show={"target": ["spindle"]}),
            _f("dm", "前軸承節圓徑 dm", "mm", 90, show={"target": ["spindle"]}),
            _f("ka", "前軸承組軸向剛性", "N/μm", 100, show={"target": ["spindle"]}, help="型錄值（依預壓等級）"),
            _f("sp_preload", "初始預壓", "N", 400, show={"target": ["spindle"]}),
            _f("allow_um", "容許刀尖 Z 向位移", "μm", 20, show={"target": ["spindle"]}),
            *_alpha_fields("cam_mat", "凸輪", "steel", {"target": ["turntable"]}),
            *_alpha_fields("turret_mat", "轉塔", "steel", {"target": ["turntable"]}),
            _f("turret_r", "滾子節圓半徑 R", "mm", 80, show={"target": ["turntable"]}),
            _f("cam_d", "凸輪節圓直徑", "mm", 70, show={"target": ["turntable"]}),
            _f("center_c", "中心距 C", "mm", None, required=False, show={"target": ["turntable"]}, help="空白時以 R + 凸輪節圓半徑估算"),
            _f("dt_cam", "凸輪溫升", "K", 12, show={"target": ["turntable"]}),
            _f("dt_turret", "轉塔溫升", "K", 8, show={"target": ["turntable"]}),
            _f("k_contact", "每顆滾子接觸剛性", "N/μm", 500, show={"target": ["turntable"]}, help="可從扭轉剛性紀錄帶入"),
            _f("preload", "每顆滾子初始預壓", "N", 1500, show={"target": ["turntable"]}),
        ],
    },
    "lubrication": {
        "label": "潤滑選定與修正壽命", "group": GROUP_THERMAL, "standard": "ISO 281:2007 修正壽命（以軸承型錄計算為準）",
        "fields": [
            _f("kind", "軸承種類", kind="select", default="ball", options=_opts({"ball": "球軸承", "roller": "滾子軸承"})),
            _f("dm", "軸承節圓徑 dm", "mm", 90), _f("rpm", "轉速", "rpm", 5000),
            _f("temp", "運轉溫度", "°C", 40, help="可從軸承發熱紀錄帶入"),
            _f("vg", "潤滑油（或油脂基油）黏度等級", kind="select", default="22", options=[{"value": str(v), "label": f"ISO VG {v}"} for v in VGS]),
            _f("nu40", "型錄 40 °C 黏度", "mm²/s", None, required=False, help="填油品型錄值時優先使用；空白用 VG 標稱值"),
            _f("nu100", "型錄 100 °C 黏度", "mm²/s", None, required=False, help="空白時用礦物油（VI 約 95）的代表值"),
            _f("ec", "汙染程度 ec", kind="select", default="0.5", options=_opts(EC)),
            _f("cu", "疲勞極限負荷 Cu", "kN", 1.8), _f("p_load", "等價負荷 P", "N", 2449, help="可從主軸軸承配置紀錄帶入"),
            _f("l10h", "基本額定壽命 L10h", "h", 25000), _f("hours", "需求壽命", "h", 20000),
            _f("rel", "可靠度", kind="select", default="90", options=[{"value": k, "label": f"{k} %"} for k in A1]),
            _f("lube", "潤滑方式", kind="select", default="oil", options=_opts({"oil": "油潤滑（油浴、油氣）", "grease": "油脂"})),
            _f("grease_type", "油脂補充：軸承型式", kind="select", default="ball",
               options=_opts({"ball": "球軸承（K = 10）", "roller": "圓筒滾子（K = 5）", "taper": "圓錐／球面滾子（K = 1）"}),
               show={"lube": ["grease"]}),
            _f("gd", "軸承內徑 d", "mm", 70, show={"lube": ["grease"]}), _f("god", "軸承外徑 D", "mm", 110, show={"lube": ["grease"]}),
            _f("gb", "軸承寬 B", "mm", 20, show={"lube": ["grease"]}),
        ],
    },
    "cooling": {
        "label": "冷卻系統容量", "group": GROUP_THERMAL, "standard": "熱平衡 Q = ρ·c·V̇·ΔT",
        "fields": [
            _f("motor_kw", "主軸馬達輸出功率", "kW", 3.8, required=False, help="可從切削功率紀錄帶入"),
            _f("motor_eff", "馬達效率", "", 0.9, required=False),
            _f("heat_bearing", "軸承發熱", "W", 280, required=False, help="可從軸承發熱紀錄帶入"),
            _f("heat_hyd", "油壓單元發熱", "W", None, required=False),
            _f("heat_other", "其他發熱", "W", 100, required=False),
            _f("share", "冷卻帶走比例", "", 0.8),
            _f("medium", "冷卻媒體", kind="select", default="water", options=_opts({**{k: v[0] for k, v in MEDIA.items()}, "direct": "直接填"})),
            _f("rho", "密度", "kg/m³", None, required=False, show={"medium": ["direct"]}),
            _f("cp", "比熱", "kJ/kg·K", None, required=False, show={"medium": ["direct"]}),
            _f("allow_dt", "允許出入口溫差", "K", 3),
            _f("flow", "實際流量", "L/min", 5, required=False),
            _f("chiller_kw", "冷卻機額定容量", "kW", 1.0),
        ],
    },
}


def _helpers():
    from app.services.mech_calc import _choice, _num, fail

    return _num, _choice, fail


def _alpha(x, key, label):
    _num, _choice, _ = _helpers()
    m = _choice(x, key, f"{label}材料", ALPHA)
    a = _num(x, f"{key}_a", f"{label}線膨脹係數") if m == "direct" else ALPHA[m]
    return m, a


# ---------------------------------------------------------------- 軸承發熱


def bearing_moment(btype, f0, visc, rpm, dm, fr, fa, c0_kn):
    """單顆軸承摩擦力矩（N·mm）：(M₀ 黏性項, M₁ 負荷項)。"""
    vn = visc * rpm
    m0 = 1e-7 * f0 * vn ** (2 / 3) * dm**3 if vn >= 2000 else 160e-7 * f0 * dm**3
    if btype == "angular":
        p0 = max(fr, 0.5 * fr + 0.46 * fa)
        f1 = 0.001 * (p0 / (c0_kn * 1000)) ** 0.33
        p1 = max(fr, fa - 0.1 * fr)
    elif btype == "deep":
        p0 = max(fr, 0.6 * fr + 0.5 * fa)
        f1 = 0.0007 * (p0 / (c0_kn * 1000)) ** 0.5
        p1 = max(fr, 3.3 * fa - 0.1 * fr)
    elif btype == "roller":
        f1, p1 = 0.0003, fr
    else:
        f1, p1 = 0.0005, fr + fa
    return m0, f1 * p1 * dm


def bearing_heat(x: dict, cfg: dict, c) -> dict:
    _num, _choice, fail = _helpers()
    rpm, visc, area = _num(x, "rpm", "轉速"), _num(x, "visc", "運轉黏度"), _num(x, "area", "散熱面積")
    lube = _choice(x, "lube", "潤滑方式", LUBES)
    share = _num(x, "cool_share", "冷卻帶走比例", required=False, allow_zero=True) or 0.0
    amb = _num(x, "ambient", "環境溫度", positive=False)
    if share >= 1:
        fail(422, "冷卻帶走比例要小於 1")
    clean = {"rpm": rpm, "visc": visc, "area": area, "lube": lube, "cool_share": share, "ambient": amb}
    groups = []
    for i, name in ((1, "前軸承"), (2, "後軸承")):
        p = f"b{i}_"
        t = _choice(x, f"{p}type", f"{name}型式", BTYPES if i == 1 else {"none": "", **BTYPES})
        clean[f"{p}type"] = t
        if t == "none":
            continue
        n, d, od = _num(x, f"{p}n", f"{name}個數"), _num(x, f"{p}d", f"{name}內徑"), _num(x, f"{p}od", f"{name}外徑")
        fr = _num(x, f"{p}fr", f"{name}徑向負荷", allow_zero=True)
        fa = _num(x, f"{p}fa", f"{name}軸向負荷", required=False, allow_zero=True) or 0.0
        c0 = _num(x, f"{p}c0", f"{name} C0") if t in ("angular", "deep") else None
        if od <= d:
            fail(422, f"{name}外徑要大於內徑")
        clean.update({f"{p}n": n, f"{p}d": d, f"{p}od": od, f"{p}fr": fr, f"{p}fa": fa, f"{p}c0": c0})
        groups.append((i, name, t, n, (d + od) / 2, fr, fa, c0))
    f0 = {g[0]: cfg[f"f0_{g[2]}_{lube}"] for g in groups}

    def heat(n_rpm):
        out = []
        for i, name, t, cnt, dm, fr, fa, c0 in groups:
            m0, m1 = bearing_moment(t, f0[i], visc, n_rpm, dm, fr, fa, c0)
            out.append((i, name, cnt * m0 * n_rpm / 9550, cnt * m1 * n_rpm / 9550, cnt * (m0 + m1)))
        return out

    items, total = [], 0.0
    for i, name, h0, h1, m in heat(rpm):
        c.out(f"m{i}", f"{name}摩擦力矩（合計）", m / 1000, "N·m", "個數 × (M₀ + M₁)", 4)
        h = c.out(f"h{i}", f"{name}發熱", h0 + h1, "W", "M·n ÷ 9550", 1)
        total += h
        items += [{"label": f"{name}：黏性", "value": round(h0, 3), "tag": "M₀"}, {"label": f"{name}：負荷", "value": round(h1, 3), "tag": "M₁"}]
    c.out("dm", "前軸承節圓徑 dm", groups[0][4], "mm", "(d + D) ÷ 2", 1)
    ht = c.out("h_total", "軸承總發熱", total, "W", "各組相加", 1)
    dt = c.out("dt", "穩態溫升", ht * (1 - share) / (cfg["h_conv"] * area), "K", "H·(1 − 冷卻比例) ÷ (h·A)", 1)
    tb = c.out("t_bearing", "軸承溫度", amb + dt, "°C", "環境 + 溫升", 1)
    c.check("軸承溫度", tb, "<=", cfg["t_max"], "°C")
    c.check("溫升", dt, "<=", cfg["dt_max"], "K")
    for it in items:
        it["share"] = round(it["value"] / ht * 100, 1) if ht > 0 else None
    c.extra["bars"] = [{"title": "發熱組成", "unit": "W", "items": sorted(items, key=lambda r: -r["value"])}]
    ns = np.linspace(rpm * 0.02, rpm * 2, 200)
    hs = [sum(g[2] + g[3] for g in heat(float(n))) for n in ns]
    _curve(c, "軸承發熱－轉速", "W", ns, "轉速", "rpm", [("總發熱", hs)], markers=[{"x": round(rpm, 1), "y": round(ht, 3), "label": "運轉點"}])
    if items and max(items, key=lambda r: r["value"])["tag"] == "M₀":
        c.notes.append("黏性摩擦占最大，降低黏度或減少給油量可減少發熱")
    return clean


# ---------------------------------------------------------------- 熱伸長


def spindle_growth(a_s, a_h, dt_s, dt_h, span, nose, fixed):
    """回傳（刀尖 Z 向位移 μm、主軸伸長 μm、箱體伸長 μm、後側游動量 μm）；α 單位 10⁻⁶/K。"""
    ln = nose if fixed == "front" else span + nose
    shaft = a_s * ln * dt_s / 1000
    house = a_h * ln * dt_h / 1000
    float_ = (a_s * dt_s - a_h * dt_h) * span / 1000
    return shaft - house, shaft, house, float_


def turntable_delta(a_h, a_c, a_t, c_dist, cam_r, r, dt_h, dt_c, dt_t):
    """回傳（中心距變化 μm、徑向伸長 μm、干涉變化 μm）。"""
    dc = a_h * c_dist * dt_h / 1000
    dr = (a_c * cam_r * dt_c + a_t * r * dt_t) / 1000
    return dc, dr, dr - dc


def thermal_growth(x: dict, cfg: dict, c) -> dict:
    _num, _choice, fail = _helpers()
    tgt = _choice(x, "target", "對象", ("spindle", "turntable"))
    hm, ah = _alpha(x, "house_mat", "箱體")
    dth = _num(x, "dt_house", "箱體溫升", positive=False)
    clean: dict = {"target": tgt, "house_mat": hm, "house_mat_a": ah if hm == "direct" else None, "dt_house": dth}
    fac = cfg["preload_factor"]
    if tgt == "spindle":
        sm, a_s = _alpha(x, "shaft_mat", "主軸")
        dts = _num(x, "dt_shaft", "主軸溫升", positive=False)
        span, nose = _num(x, "span", "跨距"), _num(x, "nose", "懸伸")
        fixed = _choice(x, "fixed", "固定側", ("front", "rear"))
        dio = _num(x, "dt_io", "內外圈溫差", required=False, positive=False) or 0.0
        ang, dm = _num(x, "angle", "接觸角"), _num(x, "dm", "節圓徑")
        ka, p0, allow = _num(x, "ka", "軸向剛性"), _num(x, "sp_preload", "初始預壓"), _num(x, "allow_um", "容許位移")
        if ang >= 90:
            fail(422, "接觸角要小於 90°")
        clean.update({"shaft_mat": sm, "shaft_mat_a": a_s if sm == "direct" else None, "dt_shaft": dts, "span": span, "nose": nose,
                      "fixed": fixed, "dt_io": dio, "angle": ang, "dm": dm, "ka": ka, "sp_preload": p0, "allow_um": allow})
        tip, shaft, house, flo = spindle_growth(a_s, ah, dts, dth, span, nose, fixed)
        c.out("shaft_growth", "主軸伸長（固定側到鼻端）", shaft, "μm", "α_s·ℓ·ΔT_s", 2)
        c.out("house_growth", "箱體伸長（同段）", house, "μm", "α_h·ℓ·ΔT_h", 2)
        t = c.out("tip_z", "刀尖 Z 向位移", tip, "μm", "主軸伸長 − 箱體伸長", 2)
        c.out("float_need", "後側需要的游動量", flo, "μm", "(α_s·ΔT_s − α_h·ΔT_h)·L", 2)
        dr = c.out("dr", "內外圈徑向干涉變化", a_s * dm * dio / 2 / 1000, "μm", "α·dm·ΔT_io ÷ 2", 3)
        da = c.out("da", "換算軸向位移", dr / math.tan(math.radians(ang)), "μm", "Δr ÷ tan α", 3)
        dp = c.out("dp", "預壓增加", ka * da, "N", "Ka·Δa（線性化）", 0)
        pr = c.out("preload_run", "運轉中預壓", p0 + dp, "N", "初始 + 增加", 0)
        c.check("刀尖 Z 向位移", abs(t), "<=", allow, "μm")
        c.check("運轉中預壓 ÷ 初始預壓", pr / p0, "<=", fac, "", "預壓過大會使發熱增加甚至燒付")
        if fixed == "rear":
            c.notes.append("後軸承固定時，整段跨距的伸長都會反映到刀尖；一般主軸以前軸承固定、後側游動")
        c.notes.append("預壓增加以軸向剛性線性化估算，實際受接觸非線性影響")
        c.extra["bars"] = [{"title": "刀尖 Z 向位移組成", "unit": "μm", "items": [
            {"label": "主軸伸長", "value": round(shaft, 3), "share": None},
            {"label": "箱體伸長", "value": round(house, 3), "share": None, "tag": "抵消"}]}]
        ks = np.linspace(0, 2, 101)
        tips = [spindle_growth(a_s, ah, dts * k, dth * k, span, nose, fixed)[0] for k in ks]
        _curve(c, "刀尖 Z 向位移－主軸溫升", "μm", ks * dts, "主軸溫升（箱體同比例）", "K", [("刀尖位移", tips)],
               limits=[{"value": allow, "label": "容許"}], markers=[{"x": round(dts, 2), "y": round(tip, 3), "label": "運轉點"}])
        ios = np.linspace(0, max(2 * dio, 5.0), 101)
        pre = p0 + ka * a_s * dm * ios / 2 / 1000 / math.tan(math.radians(ang))
        _curve(c, "運轉中預壓－內外圈溫差", "N", ios, "內外圈溫差", "K", [("運轉中預壓", pre)],
               limits=[{"value": p0 * fac, "label": "上限"}], markers=[{"x": round(dio, 2), "y": round(pr, 1), "label": "運轉點"}])
        return clean
    cm, ac = _alpha(x, "cam_mat", "凸輪")
    tm, at = _alpha(x, "turret_mat", "轉塔")
    r, cd = _num(x, "turret_r", "滾子節圓半徑"), _num(x, "cam_d", "凸輪節圓直徑")
    cc = _num(x, "center_c", "中心距", required=False) or r + cd / 2
    dtc, dtt = _num(x, "dt_cam", "凸輪溫升", positive=False), _num(x, "dt_turret", "轉塔溫升", positive=False)
    k, p0 = _num(x, "k_contact", "滾子接觸剛性"), _num(x, "preload", "初始預壓")
    clean.update({"cam_mat": cm, "cam_mat_a": ac if cm == "direct" else None, "turret_mat": tm, "turret_mat_a": at if tm == "direct" else None,
                  "turret_r": r, "cam_d": cd, "center_c": cc, "dt_cam": dtc, "dt_turret": dtt, "k_contact": k, "preload": p0})
    dc, dr, d = turntable_delta(ah, ac, at, cc, cd / 2, r, dth, dtc, dtt)
    c.out("dc", "中心距變化", dc, "μm", "α_h·C·ΔT_h", 2)
    c.out("dr", "凸輪與轉塔徑向伸長", dr, "μm", "α_c·r_c·ΔT_c + α_t·R·ΔT_t", 2)
    c.out("delta", "干涉變化", d, "μm", "徑向伸長 − 中心距變化（正值：預壓增加）", 2)
    dp = c.out("dp", "每顆滾子預壓變化", k * d, "N", "k·δ", 0)
    pr = c.out("preload_run", "運轉中預壓", p0 + dp, "N", "初始 + 變化", 0)
    if pr < 0:
        gap = -pr / k
        c.out("backlash", "背隙（估計）", gap / (r * 1000) * ARCSEC, "″", "−預壓 ÷ k ÷ R", 1)
    c.check("運轉中預壓", pr, ">=", 0, "N", "小於 0 表示預壓消失、出現背隙")
    c.check("運轉中預壓 ÷ 初始預壓", pr / p0, "<=", fac)
    c.notes.append("中心距方向的干涉變化以滾子接觸剛性換算預壓（簡化）；箱體溫升比凸輪與轉塔高時預壓會減少")
    hs = np.linspace(0, max(2 * dth, 10.0), 101)
    ps = [p0 + k * turntable_delta(ah, ac, at, cc, cd / 2, r, h, dtc, dtt)[2] for h in hs]
    _curve(c, "運轉中預壓－箱體溫升", "N", hs, "箱體溫升", "K", [("運轉中預壓", ps)],
           limits=[{"value": p0 * fac, "label": "上限"}, {"value": 0, "label": "背隙"}],
           markers=[{"x": round(dth, 2), "y": round(pr, 1), "label": "運轉點"}])
    return clean


# ---------------------------------------------------------------- 潤滑


def nu1(rpm, dm):
    """ISO 281 需求黏度 ν₁（mm²/s）。"""
    return 45000 * rpm**-0.83 * dm**-0.5 if rpm < 1000 else 4500 * rpm**-0.5 * dm**-0.5


def visc_at(v40, v100, temp):
    """Walther 式：log log(ν + 0.7) = A − B·log T（黏度等級依 ISO 3448／JIS K 2001）。"""
    def z(v):
        return math.log10(math.log10(v + 0.7))
    t1, t2 = math.log10(313.15), math.log10(373.15)
    b = (z(v40) - z(v100)) / (t2 - t1)
    a = z(v40) + b * t1
    return 10 ** (10 ** (a - b * math.log10(temp + 273.15))) - 0.7


def a_iso(kind, kappa, x):
    """ISO 281 壽命修正係數；x = ec·Cu ÷ P。"""
    k = min(max(kappa, 0.1), 4.0)
    if kind == "ball":
        base = 2.5671 - (2.2649 / k**0.054381 if k < 0.4 else 1.9987 / k**0.19087 if k < 1 else 1.9987 / k**0.071739)
        inner = 1 - base**0.83 * x ** (1 / 3)
        ex = -9.3
    else:
        base = 1.5859 - (1.3993 / k**0.054381 if k < 0.4 else 1.2348 / k**0.19087 if k < 1 else 1.2348 / k**0.071739)
        inner = 1 - base * x**0.4
        ex = -9.185
    if inner <= 0:
        return 50.0
    return min(50.0, 0.1 * inner**ex)


def lubrication(x: dict, cfg: dict, c) -> dict:
    _num, _choice, fail = _helpers()
    kind = _choice(x, "kind", "軸承種類", ("ball", "roller"))
    dm, rpm, temp = _num(x, "dm", "節圓徑"), _num(x, "rpm", "轉速"), _num(x, "temp", "運轉溫度")
    vg = int(_choice(x, "vg", "黏度等級", [str(v) for v in VGS]))
    n40 = _num(x, "nu40", "40 °C 黏度", required=False)
    n100 = _num(x, "nu100", "100 °C 黏度", required=False)
    ec = float(_choice(x, "ec", "汙染程度", EC))
    cu, p = _num(x, "cu", "疲勞極限負荷"), _num(x, "p_load", "等價負荷")
    l10, hours = _num(x, "l10h", "基本額定壽命"), _num(x, "hours", "需求壽命")
    rel = _choice(x, "rel", "可靠度", A1)
    lube = _choice(x, "lube", "潤滑方式", ("oil", "grease"))
    if n40 and n100 and n100 >= n40:
        fail(422, "100 °C 黏度要小於 40 °C 黏度")
    clean = {"kind": kind, "dm": dm, "rpm": rpm, "temp": temp, "vg": str(vg), "nu40": n40, "nu100": n100, "ec": x["ec"], "cu": cu,
             "p_load": p, "l10h": l10, "hours": hours, "rel": rel, "lube": lube}

    def nu(g, t, own=False):
        if own:
            return visc_at(n40 or g, n100 or NU100[g], t)
        return visc_at(g, NU100[g], t)

    n1 = c.out("nu1", "需求黏度 ν₁", nu1(rpm, dm), "mm²/s", "n < 1000：45000·n^−0.83·dm^−0.5；否則 4500·n^−0.5·dm^−0.5", 2)
    v = c.out("nu", "運轉黏度 ν", nu(vg, temp, True), "mm²/s", "40 °C 與 100 °C 黏度以 Walther 式內插（ISO 3448／JIS K 2001 黏度等級）", 2)
    k = c.out("kappa", "黏度比 κ", v / n1, "", "ν ÷ ν₁", 3)
    xx = ec * cu * 1000 / p
    c.out("x", "ec·Cu ÷ P", xx, "", "", 4)
    a = c.out("a_iso", "壽命修正係數 a_ISO", a_iso(kind, k, xx), "", "ISO 281（κ 限 0.1～4、上限 50）", 3)
    a1 = A1[rel]
    lnm = c.out("lnm", "修正額定壽命 L_nm", a1 * a * l10, "h", "a₁·a_ISO·L10h", 0)
    sug = next((g for g in VGS if nu(g, temp) / n1 >= cfg["kappa_min"]), None)
    if sug is not None:
        c.out("vg_suggest", "建議最小黏度等級（ISO VG）", sug, "", f"κ ≥ {cfg['kappa_min']:g} 的最小等級", 0)
        if nu(sug, temp) / n1 > 4:
            c.notes.append("建議等級的 κ 已超過 4，黏度再高也不會再延長壽命，反而增加發熱")
    else:
        c.notes.append("VG 220 仍達不到 κ 下限，請降低運轉溫度或改用含極壓添加劑的潤滑")
    if k > 4:
        c.notes.append("κ 超過 4，以 4 計算；黏度偏高會增加攪油發熱")
    c.check("黏度比 κ", k, ">=", cfg["kappa_min"])
    c.check("修正額定壽命", lnm, ">=", hours, "h")
    if lube == "grease":
        gt = _choice(x, "grease_type", "油脂補充型式", GREASE_K)
        gd, god, gb = _num(x, "gd", "內徑"), _num(x, "god", "外徑"), _num(x, "gb", "寬")
        clean.update({"grease_type": gt, "gd": gd, "god": god, "gb": gb})
        tf0 = GREASE_K[gt] * (14e6 / (rpm * math.sqrt(gd)) - 4 * gd)
        tf = tf0 * 0.5 ** max(0.0, (temp - 70) / 15)
        if tf0 <= 0:
            c.notes.append("轉速過高，油脂潤滑不適用（補充週期公式為負），請改用油氣潤滑")
        c.out("tf", "油脂補充週期", max(tf, 0.0), "h", "K·(14×10⁶ ÷ (n·√d) − 4d)，70 °C 以上每 15 K 減半", 0)
        c.out("g_fill", "每次補充量", 0.005 * god * gb, "g", "0.005·D·B", 1)
    c.notes.append("簡化計算，以軸承型錄計算為準")
    ts = np.linspace(20, 100, 81)
    lines = [(f"ISO VG {vg}", [nu(vg, float(t), True) for t in ts])]
    if sug is not None and sug != vg:
        lines.append((f"ISO VG {sug}（建議）", [nu(sug, float(t)) for t in ts]))
    _curve(c, "黏度－溫度", "mm²/s", ts, "溫度", "°C", lines, limits=[{"value": round(n1, 3), "label": "ν₁"}],
           markers=[{"x": round(temp, 1), "y": round(v, 3), "label": "運轉點"}])
    return clean


# ---------------------------------------------------------------- 冷卻


def cooling(x: dict, cfg: dict, c) -> dict:
    _num, _choice, fail = _helpers()
    mkw = _num(x, "motor_kw", "馬達輸出功率", required=False, allow_zero=True)
    eff = _num(x, "motor_eff", "馬達效率", required=False)
    hb = _num(x, "heat_bearing", "軸承發熱", required=False, allow_zero=True)
    hh = _num(x, "heat_hyd", "油壓單元發熱", required=False, allow_zero=True)
    ho = _num(x, "heat_other", "其他發熱", required=False, allow_zero=True)
    share, adt, cap = _num(x, "share", "冷卻帶走比例"), _num(x, "allow_dt", "允許溫差"), _num(x, "chiller_kw", "冷卻機容量")
    flow = _num(x, "flow", "實際流量", required=False)
    med = _choice(x, "medium", "冷卻媒體", (*MEDIA, "direct"))
    if share > 1:
        fail(422, "冷卻帶走比例要在 0～1 之間")
    if med == "direct":
        rho, cp = _num(x, "rho", "密度"), _num(x, "cp", "比熱")
    else:
        _, rho, cp = MEDIA[med]
    if mkw and not eff:
        fail(422, "請填馬達效率")
    if eff is not None and eff > 1:
        fail(422, "馬達效率要在 0～1 之間")
    clean = {"motor_kw": mkw, "motor_eff": eff, "heat_bearing": hb, "heat_hyd": hh, "heat_other": ho, "share": share, "medium": med,
             "rho": rho if med == "direct" else None, "cp": cp if med == "direct" else None, "allow_dt": adt, "flow": flow, "chiller_kw": cap}
    src = []
    if mkw:
        src.append(("主軸馬達損失", c.out("h_motor", "主軸馬達損失", mkw * 1000 * (1 / eff - 1), "W", "P·(1 ÷ η − 1)", 1)))
    for lab, v in (("軸承發熱", hb), ("油壓單元", hh), ("其他", ho)):
        if v:
            src.append((lab, v))
    if not src:
        fail(422, "請至少填一項發熱")
    tot = c.out("h_sum", "總發熱", sum(v for _, v in src), "W", "各項相加", 1)
    q = c.out("q", "冷卻需帶走熱量", tot * share, "W", "總發熱 × 帶走比例", 1)
    k = rho * cp * 1000 / 60000  # W/K per (L/min)
    need = c.out("flow_need", "需求流量", q / (k * adt), "L/min", "Q ÷ (ρ·c·ΔT)", 2)
    capn = c.out("cap_need", "需求冷卻容量", q * cfg["cap_margin"] / 1000, "kW", "Q × 餘裕", 3)
    c.check("冷卻機額定容量", cap, ">=", round(capn, 4), "kW")
    if flow:
        dt = c.out("dt_actual", "實際出入口溫差", q / (k * flow), "K", "Q ÷ (ρ·c·V̇)", 2)
        c.check("實際出入口溫差", dt, "<=", adt, "K")
    c.extra["bars"] = [{"title": "發熱來源", "unit": "W", "items": sorted(
        [{"label": lab, "value": round(v, 3), "share": round(v / tot * 100, 1)} for lab, v in src], key=lambda r: -r["value"])}]
    fs = np.linspace(need * 0.25, max(need * 3, (flow or 0) * 1.5), 120)
    mk = [{"x": round(flow, 3), "y": round(q / (k * flow), 3), "label": "實際流量"}] if flow else []
    _curve(c, "出入口溫差－流量", "K", fs, "流量", "L/min", [("出入口溫差", q / (k * fs))], limits=[{"value": adt, "label": "允許"}], markers=mk)
    return clean


THERMAL_FUNCS = {"bearing_heat": bearing_heat, "thermal_growth": thermal_growth, "lubrication": lubrication, "cooling": cooling}

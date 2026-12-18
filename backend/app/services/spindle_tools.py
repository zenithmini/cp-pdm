"""搖擺頭主軸（P61）：切削功率與扭矩、主軸軸承配置與壽命、主軸剛性與刀尖偏移、搖擺軸重力平衡。"""

from __future__ import annotations

import math

import numpy as np

GROUP_SPINDLE = "搖擺頭與主軸"
G = 9.80665

SPINDLE_DEFAULTS = {
    "cutting_power": {"power_margin": 0.8},
    "spindle_bearing": {"static_sf": 2.0, "dmn_ball_grease": 1.0e6, "dmn_ball_oilair": 1.6e6, "dmn_roller_grease": 0.6e6,
                        "dmn_roller_oilair": 1.0e6},
    "spindle_stiffness": {},
    "swivel_balance": {"torque_margin": 0.8, "brake_sf": 1.5},
}
SPINDLE_LABELS = {
    "cutting_power": {"power_margin": "所需功率 ÷ S1 可用功率上限"},
    "spindle_bearing": {"static_sf": "靜安全係數下限", "dmn_ball_grease": "角接觸球軸承 dmn 上限（油脂）",
                        "dmn_ball_oilair": "角接觸球軸承 dmn 上限（油氣）", "dmn_roller_grease": "圓筒滾子軸承 dmn 上限（油脂）",
                        "dmn_roller_oilair": "圓筒滾子軸承 dmn 上限（油氣）"},
    "spindle_stiffness": {},
    "swivel_balance": {"torque_margin": "馬達所需扭矩 ÷ 可用扭矩上限", "brake_sf": "煞車保持扭矩 ÷ 最大殘餘扭矩下限"},
}


def _f(key, label, unit="", default=None, required=True, kind="number", options=None, help="", show=None):
    return {"key": key, "label": label, "unit": unit, "default": default, "required": required, "type": kind,
            "options": options or [], "help": help, "show": show or {}}


def _opts(d: dict) -> list[dict]:
    return [{"value": k, "label": v} for k, v in d.items()]


# 比切削力 kc（N/mm²，已含一般切屑厚度的修正，概估用）
KC = {"S45C": 2500.0, "SCM440": 2800.0, "FC250": 1500.0, "FCD450": 1800.0, "SUS304": 3000.0, "AL": 800.0, "TI": 2500.0}
MATERIALS = {"S45C": "S45C 中碳鋼", "SCM440": "SCM440 合金鋼（調質）", "FC250": "FC250 灰鑄鐵", "FCD450": "FCD450 球墨鑄鐵",
             "SUS304": "SUS304 不鏽鋼", "AL": "鋁合金", "TI": "鈦合金", "direct": "直接填 kc"}
OPS = {"mill": "銑削", "drill": "鑽孔", "tap": "攻牙"}
DRIVES = {"builtin": "內藏式電主軸", "belt": "皮帶驅動", "gear": "齒輪驅動"}
FRONT_ARR = {"db2": "DB 背對背 2 列", "dbb3": "DBB 3 列（2 列同向）", "dbdb4": "DBDB 4 列"}
ARR_N = {"db2": (2, 1), "dbb3": (3, 2), "dbdb4": (4, 2)}  # (列數, 承受單方向軸向力的列數)
# 接觸角 → (e, X, Y, Y0)，單列角接觸球軸承（概略值）
ANGLE = {"15": (0.42, 0.44, 1.33, 0.46), "25": (0.68, 0.41, 0.87, 0.38)}
BALANCES = {"none": "無平衡", "weight": "配重", "cylinder": "平衡缸（氮氣彈簧或油壓缸）"}

SPINDLE_TOOLS = {
    "cutting_power": {
        "label": "切削功率與扭矩", "group": GROUP_SPINDLE, "standard": "比切削力 kc 概估（以刀具型錄為準）",
        "fields": [
            _f("op", "加工種類", kind="select", default="mill", options=_opts(OPS)),
            _f("material", "工件材料", kind="select", default="S45C", options=_opts(MATERIALS)),
            _f("kc", "比切削力 kc", "N/mm²", None, required=False, show={"material": ["direct"]}),
            _f("tool_d", "刀徑 D", "mm", 63, show={"op": ["mill", "drill"]}),
            _f("teeth", "刃數 z", "刃", 5, show={"op": ["mill"]}), _f("fz", "每刃進給 fz", "mm/刃", 0.15, show={"op": ["mill"]}),
            _f("ap", "切深 ap", "mm", 3, show={"op": ["mill"]}), _f("ae", "切寬 ae", "mm", 40, show={"op": ["mill"]}),
            _f("vc", "切削速度 vc", "m/min", 200, show={"op": ["mill", "drill"]}),
            _f("fr_ratio", "徑向力 ÷ 主切削力", "", 0.4, show={"op": ["mill"]}),
            _f("feed", "每轉進給 f", "mm/rev", 0.25, show={"op": ["drill"]}),
            _f("tap_d", "螺紋徑", "mm", 16, show={"op": ["tap"]}), _f("pitch", "螺距 p", "mm", 2, show={"op": ["tap"]}),
            _f("wear", "磨耗係數", "", 1.5, show={"op": ["tap"]}), _f("tap_rpm", "攻牙轉速", "rpm", 300, show={"op": ["tap"]}),
            _f("drive", "主軸驅動", kind="select", default="builtin", options=_opts(DRIVES)),
            _f("ratio", "減速比（馬達 ÷ 主軸）", "", 1.5, show={"drive": ["belt", "gear"]}),
            _f("eff", "傳動效率", "", 0.95, show={"drive": ["belt", "gear"]}),
            _f("p_s1", "馬達 S1 連續功率", "kW", 15), _f("p_s6", "馬達 S6 功率", "kW", 22),
            _f("base_rpm", "馬達基底轉速", "rpm", 1500), _f("max_rpm", "馬達最高轉速", "rpm", 12000),
        ],
    },
    "spindle_bearing": {
        "label": "主軸軸承配置與壽命", "group": GROUP_SPINDLE, "standard": "簡化計算（以軸承型錄計算為準）",
        "fields": [
            _f("front_arr", "前軸承配置", kind="select", default="db2", options=_opts(FRONT_ARR)),
            _f("front_angle", "前軸承接觸角", kind="select", default="15", options=_opts({"15": "15°", "25": "25°"})),
            _f("front_d", "前軸承內徑 d", "mm", 70), _f("front_od", "前軸承外徑 D", "mm", 110),
            _f("front_c", "前軸承單顆 C", "kN", 48), _f("front_c0", "前軸承單顆 C0", "kN", 44),
            _f("front_pre", "前軸承預壓", "N", 400, required=False),
            _f("rear_type", "後軸承型式", kind="select", default="roller",
               options=_opts({"roller": "圓筒滾子 NN30（自由端）", "angular": "角接觸球軸承 DB 對"})),
            _f("rear_d", "後軸承內徑 d", "mm", 60), _f("rear_od", "後軸承外徑 D", "mm", 95),
            _f("rear_c", "後軸承 C（單顆）", "kN", 64), _f("rear_c0", "後軸承 C0（單顆）", "kN", 91),
            _f("rear_pre", "後軸承預壓", "N", 300, required=False, show={"rear_type": ["angular"]}),
            _f("span", "軸承跨距 L", "mm", 300, help="前軸承組中心到後軸承中心"), _f("nose", "懸伸 a", "mm", 100, help="前軸承組中心到主軸鼻端"),
            _f("fr_cut", "刀尖徑向力", "N", 2000, help="可從切削功率紀錄帶入"),
            _f("fa_cut", "刀尖軸向力", "N", 1000, required=False),
            _f("drive", "主軸驅動", kind="select", default="builtin", options=_opts(DRIVES)),
            _f("drive_kw", "傳遞功率", "kW", 15, show={"drive": ["belt", "gear"]}),
            _f("drive_d", "皮帶輪或齒輪節圓徑", "mm", 150, show={"drive": ["belt", "gear"]}),
            _f("belt_factor", "皮帶張力係數", "", 2.0, show={"drive": ["belt"]}, help="軸負荷 = 係數 × 有效張力；同步皮帶約 1.3～1.5、V 皮帶約 2"),
            _f("gear_angle", "齒輪壓力角", "°", 20, show={"drive": ["gear"]}),
            _f("drive_c", "驅動件離後軸承距離", "mm", 60, show={"drive": ["belt", "gear"]}),
            _f("rpm_avg", "平均轉速", "rpm", 5000), _f("rpm_max", "最高轉速", "rpm", 12000),
            _f("lube", "潤滑方式", kind="select", default="oilair", options=_opts({"grease": "油脂", "oilair": "油氣"})),
            _f("hours", "需求壽命", "h", 20000),
        ],
    },
    "spindle_stiffness": {
        "label": "主軸剛性與刀尖偏移", "group": GROUP_SPINDLE, "standard": "懸伸樑＋彈性支承疊加",
        "fields": [
            _f("kf", "前軸承組徑向剛性", "N/μm", 400, help="型錄值（依預壓等級）"), _f("kr", "後軸承徑向剛性", "N/μm", 250),
            _f("span", "軸承跨距 L", "mm", 250, help="可從軸承配置紀錄帶入"), _f("nose", "懸伸 a", "mm", 100),
            _f("shaft_d", "跨距段主軸外徑", "mm", 80), _f("shaft_id", "跨距段內孔", "mm", 30, required=False),
            _f("nose_d", "懸伸段主軸外徑", "mm", 90), _f("nose_id", "懸伸段內孔", "mm", 30, required=False),
            _f("tool_l", "刀把＋刀具伸出長 t", "mm", 80), _f("tool_d", "刀把＋刀具等效直徑", "mm", 40),
            _f("e_mod", "楊氏係數 E", "GPa", 206),
            _f("force", "刀尖徑向力", "N", 1500, help="可從切削功率紀錄帶入"),
            _f("allow_um", "容許刀尖偏移", "μm", 50),
        ],
    },
    "swivel_balance": {
        "label": "搖擺軸重力平衡", "group": GROUP_SPINDLE, "standard": "重力扭矩 m·g·r·sin(θ + φ₀) 與平衡扭矩逐角計算",
        "fields": [
            _f("mass", "擺頭質量", "kg", 250, help="可從傾斜軸馬達選型紀錄帶入"),
            _f("cg_r", "重心離擺動軸距離", "mm", 80),
            _f("cg_phase", "擺角 0° 時重心方向", "°", 0, required=False, help="自擺動軸正上方起算（逆時針為正）；0 表示重心在正上方"),
            _f("min_angle", "擺角下限", "°", -110, required=False), _f("max_angle", "擺角上限", "°", 110),
            _f("balance", "平衡方式", kind="select", default="none", options=_opts(BALANCES)),
            _f("weight_m", "配重質量", "kg", 100, show={"balance": ["weight"]}),
            _f("weight_r", "配重半徑", "mm", 150, show={"balance": ["weight"]}, help="裝在重心反側"),
            _f("cyl_d", "缸固定點離擺動軸距離", "mm", 300, show={"balance": ["cylinder"]}),
            _f("cyl_phase", "缸固定點方向", "°", 0, required=False, show={"balance": ["cylinder"]}, help="自擺動軸正上方起算"),
            _f("cyl_rb", "缸在擺頭上的安裝半徑", "mm", 100, show={"balance": ["cylinder"]}),
            _f("cyl_beta", "安裝點相位（擺角 0° 時）", "°", 180, required=False, show={"balance": ["cylinder"]}),
            _f("cyl_f0", "缸推力 F₀（長度 l₀ 時）", "N", 2000, show={"balance": ["cylinder"]}),
            _f("cyl_l0", "基準長度 l₀", "mm", 400, show={"balance": ["cylinder"]}),
            _f("cyl_k", "彈簧率", "N/mm", 2, required=False, show={"balance": ["cylinder"]}, help="油壓缸（定壓）填 0"),
            _f("friction_t", "擺動軸摩擦扭矩", "N·m", 20, required=False),
            _f("load_j", "擺頭慣量", "kg·m²", None, required=False), _f("alpha", "最大角加速度", "rad/s²", None, required=False),
            _f("motor_t", "馬達可用扭矩（擺動軸側）", "N·m", 600), _f("brake_t", "煞車保持扭矩（擺動軸側）", "N·m", 250),
        ],
    },
}


def _helpers():
    from app.services.mech_calc import _choice, _num, fail

    return _num, _choice, fail


def _lst(arr, digits=4):
    return [None if not math.isfinite(float(v)) else round(float(v), digits) for v in arr]


def _curve(c, title, unit, x, x_label, x_unit, lines, limits=None, markers=None):
    c.extra.setdefault("curves", []).append({
        "title": title, "unit": unit, "x": _lst(x, 4), "x_label": x_label, "x_unit": x_unit,
        "lines": [{"name": n, "values": _lst(v, 4)} for n, v in lines],
        "limits": limits or [], "markers": markers or [],
    })


# ---------------------------------------------------------------- 切削功率


def _motor_avail(p_kw, n_motor, base):
    """馬達在轉速 n 的可用功率（kW）：基底轉速以下為恆扭矩。"""
    return p_kw * np.minimum(1.0, np.asarray(n_motor, float) / base)


def cutting_power(x: dict, cfg: dict, c) -> dict:
    _num, _choice, fail = _helpers()
    op = _choice(x, "op", "加工種類", OPS)
    mat = _choice(x, "material", "工件材料", MATERIALS)
    kc = _num(x, "kc", "比切削力") if mat == "direct" else KC[mat]
    clean: dict = {"op": op, "material": mat, "kc": kc if mat == "direct" else None}
    if op == "mill":
        d, z = _num(x, "tool_d", "刀徑"), _num(x, "teeth", "刃數")
        fz, ap, ae, vc = _num(x, "fz", "每刃進給"), _num(x, "ap", "切深"), _num(x, "ae", "切寬"), _num(x, "vc", "切削速度")
        rr = _num(x, "fr_ratio", "徑向力比", allow_zero=True)
        if ae > d:
            fail(422, "切寬不能大於刀徑")
        clean.update({"tool_d": d, "teeth": z, "fz": fz, "ap": ap, "ae": ae, "vc": vc, "fr_ratio": rr})
        n = c.out("rpm", "主軸轉速", 1000 * vc / (math.pi * d), "rpm", "1000·vc ÷ (πD)", 0)
        vf = c.out("vf", "進給速度 vf", fz * z * n, "mm/min", "fz·z·n", 0)
        c.out("mrr", "金屬去除率 Q", ap * ae * vf / 1000, "cm³/min", "ap·ae·vf ÷ 1000", 1)
        pc = c.out("pc", "切削功率 Pc", ap * ae * vf * kc / 60e6, "kW", "ap·ae·vf·kc ÷ (60×10⁶)", 3)
        tq = c.out("torque", "切削扭矩", pc * 9550 / n, "N·m", "Pc × 9550 ÷ n", 2)
        fc = c.out("fc", "主切削力（切線）", 2000 * tq / d, "N", "2T ÷ D", 0)
        c.out("f_radial", "刀尖徑向合力", fc * math.sqrt(1 + rr**2), "N", "Fc·√(1 + (Fr/Fc)²)", 0)
        c.out("f_axial", "刀尖軸向力", 0.0, "N", "銑削不計", 0)
    elif op == "drill":
        d, f, vc = _num(x, "tool_d", "鑽頭徑"), _num(x, "feed", "每轉進給"), _num(x, "vc", "切削速度")
        clean.update({"tool_d": d, "feed": f, "vc": vc})
        n = c.out("rpm", "主軸轉速", 1000 * vc / (math.pi * d), "rpm", "1000·vc ÷ (πD)", 0)
        c.out("vf", "進給速度 vf", f * n, "mm/min", "f·n", 0)
        pc = c.out("pc", "切削功率 Pc", f * vc * d * kc / 240000, "kW", "f·vc·D·kc ÷ 240000", 3)
        c.out("torque", "切削扭矩", pc * 9550 / n, "N·m", "Pc × 9550 ÷ n", 2)
        c.out("f_radial", "刀尖徑向合力", 0.0, "N", "鑽孔不計", 0)
        c.out("f_axial", "推力（概估）", kc * f * d / 4, "N", "kc·f·D ÷ 4", 0)
    else:
        d, p, wear = _num(x, "tap_d", "螺紋徑"), _num(x, "pitch", "螺距"), _num(x, "wear", "磨耗係數")
        n = _num(x, "tap_rpm", "攻牙轉速")
        clean.update({"tap_d": d, "pitch": p, "wear": wear, "tap_rpm": n})
        c.out("rpm", "主軸轉速", n, "rpm", "攻牙轉速", 0)
        tq = c.out("torque", "攻牙扭矩", p**2 * d * kc / 8000 * wear, "N·m", "p²·D·kc ÷ 8000 × 磨耗係數", 2)
        pc = c.out("pc", "切削功率 Pc", tq * n / 9550, "kW", "T·n ÷ 9550", 3)
        c.out("f_radial", "刀尖徑向合力", 0.0, "N", "攻牙不計", 0)
        c.out("f_axial", "刀尖軸向力", 0.0, "N", "攻牙不計", 0)
    tq = pc * 9550 / n
    drive = _choice(x, "drive", "主軸驅動", DRIVES)
    if drive == "builtin":
        ratio, eff = 1.0, 1.0
    else:
        ratio, eff = _num(x, "ratio", "減速比"), _num(x, "eff", "傳動效率")
        if eff > 1:
            fail(422, "傳動效率要在 0～1 之間")
    p1, p6 = _num(x, "p_s1", "S1 功率"), _num(x, "p_s6", "S6 功率")
    nb, nmax = _num(x, "base_rpm", "基底轉速"), _num(x, "max_rpm", "最高轉速")
    if p6 < p1:
        fail(422, "S6 功率要大於等於 S1 功率")
    if nb >= nmax:
        fail(422, "基底轉速要小於最高轉速")
    clean.update({"drive": drive, "ratio": ratio if drive != "builtin" else None, "eff": eff if drive != "builtin" else None,
                  "p_s1": p1, "p_s6": p6, "base_rpm": nb, "max_rpm": nmax})
    nm = c.out("motor_rpm", "馬達轉速", n * ratio, "rpm", "主軸轉速 × 減速比", 0)
    a1 = float(_motor_avail(p1, nm, nb)) * eff
    a6 = float(_motor_avail(p6, nm, nb)) * eff
    c.out("p_need", "所需馬達功率", pc / eff, "kW", "Pc ÷ 傳動效率", 3)
    c.out("p_avail_s1", "此轉速 S1 可用功率（主軸側）", a1, "kW", "P·min(1, n ÷ n_b) × 效率", 2)
    c.out("t_avail_s6", "此轉速 S6 可用扭矩（主軸側）", a6 * 9550 / n, "N·m", "", 1)
    c.check("所需功率 ÷ S1 可用功率", pc / a1, "<=", cfg["power_margin"], "", "連續加工以 S1 為準")
    c.check("切削扭矩 ÷ S6 可用扭矩", tq / (a6 * 9550 / n), "<=", 1.0, "", "短時加工以 S6 為準")
    c.check("馬達轉速", nm, "<=", nmax, "rpm")
    ns = np.linspace(1, nmax / ratio, 241)
    av1 = _motor_avail(p1, ns * ratio, nb) * eff
    av6 = _motor_avail(p6, ns * ratio, nb) * eff
    mk = [{"x": round(n, 1), "y": round(tq, 3), "label": "加工點"}]
    _curve(c, "主軸扭矩－轉速", "N·m", ns, "主軸轉速", "rpm", [("S1 連續", av1 * 9550 / ns), ("S6", av6 * 9550 / ns)], markers=mk)
    _curve(c, "主軸功率－轉速", "kW", ns, "主軸轉速", "rpm", [("S1 連續", av1), ("S6", av6)],
           markers=[{"x": round(n, 1), "y": round(pc, 4), "label": "加工點"}])
    if op == "drill":
        c.notes.append("鑽孔推力為概估值，正式設計請依刀具型錄")
    return clean


# ---------------------------------------------------------------- 主軸軸承


def _angular_life(fr, fa, cap_kn, c0_kn, angle, rpm):
    e, xx, yy, y0 = ANGLE[angle]
    p = fr if fr <= 0 or fa / fr <= e else xx * fr + yy * fa
    p = max(p, fr)
    p0 = max(fr, 0.5 * fr + y0 * fa)
    life = (cap_kn * 1000 / p) ** 3 * 1e6 / (60 * rpm) if p > 0 else math.inf
    return p, p0, life


def spindle_bearing(x: dict, cfg: dict, c) -> dict:
    _num, _choice, fail = _helpers()
    arr = _choice(x, "front_arr", "前軸承配置", FRONT_ARR)
    ang = _choice(x, "front_angle", "前軸承接觸角", ANGLE)
    fd, fod = _num(x, "front_d", "前軸承內徑"), _num(x, "front_od", "前軸承外徑")
    fc, fc0 = _num(x, "front_c", "前軸承 C"), _num(x, "front_c0", "前軸承 C0")
    fpre = _num(x, "front_pre", "前軸承預壓", required=False, allow_zero=True) or 0.0
    rt = _choice(x, "rear_type", "後軸承型式", ("roller", "angular"))
    rd, rod = _num(x, "rear_d", "後軸承內徑"), _num(x, "rear_od", "後軸承外徑")
    rc, rc0 = _num(x, "rear_c", "後軸承 C"), _num(x, "rear_c0", "後軸承 C0")
    rpre = (_num(x, "rear_pre", "後軸承預壓", required=False, allow_zero=True) or 0.0) if rt == "angular" else 0.0
    for d_, od_, nm in ((fd, fod, "前"), (rd, rod, "後")):
        if od_ <= d_:
            fail(422, f"{nm}軸承外徑要大於內徑")
    span, nose = _num(x, "span", "軸承跨距"), _num(x, "nose", "懸伸")
    fr, fa = _num(x, "fr_cut", "刀尖徑向力", allow_zero=True), _num(x, "fa_cut", "刀尖軸向力", required=False, allow_zero=True) or 0.0
    drive = _choice(x, "drive", "主軸驅動", DRIVES)
    navg, nmax = _num(x, "rpm_avg", "平均轉速"), _num(x, "rpm_max", "最高轉速")
    if navg > nmax:
        fail(422, "平均轉速不能大於最高轉速")
    lube = _choice(x, "lube", "潤滑方式", ("grease", "oilair"))
    hours = _num(x, "hours", "需求壽命")
    clean = {"front_arr": arr, "front_angle": ang, "front_d": fd, "front_od": fod, "front_c": fc, "front_c0": fc0, "front_pre": fpre,
             "rear_type": rt, "rear_d": rd, "rear_od": rod, "rear_c": rc, "rear_c0": rc0, "rear_pre": rpre if rt == "angular" else None,
             "span": span, "nose": nose, "fr_cut": fr, "fa_cut": fa, "drive": drive, "rpm_avg": navg, "rpm_max": nmax, "lube": lube,
             "hours": hours}
    ra = c.out("ra_cut", "前軸承反力（切削）", fr * (span + nose) / span, "N", "F·(L + a) ÷ L", 0)
    rb = c.out("rb_cut", "後軸承反力（切削）", fr * nose / span, "N", "F·a ÷ L", 0)
    if drive != "builtin":
        kw, dd, dc = _num(x, "drive_kw", "傳遞功率"), _num(x, "drive_d", "節圓徑"), _num(x, "drive_c", "驅動件距離", allow_zero=True)
        t = 9550 * kw / navg
        ft = 2000 * t / dd
        if drive == "belt":
            bf = _num(x, "belt_factor", "皮帶張力係數")
            fd_ = c.out("f_drive", "皮帶軸負荷", bf * ft, "N", "係數 × 2T ÷ d（T 為平均轉速時）", 0)
            clean["belt_factor"] = bf
        else:
            ga = _num(x, "gear_angle", "齒輪壓力角")
            fd_ = c.out("f_drive", "齒輪法向力", ft / math.cos(math.radians(ga)), "N", "2T ÷ d ÷ cos α", 0)
            clean["gear_angle"] = ga
        clean.update({"drive_kw": kw, "drive_d": dd, "drive_c": dc})
        ra += c.out("ra_drive", "前軸承反力（驅動）", fd_ * dc / span, "N", "F驅·c ÷ L", 0)
        rb += c.out("rb_drive", "後軸承反力（驅動）", fd_ * (span + dc) / span, "N", "F驅·(L + c) ÷ L", 0)
        c.notes.append("切削力與驅動力的反力以同方向相加（保守）")
    n_rows, n_load = ARR_N[arr]
    fr1 = ra / n_rows
    fa1 = fa / n_load + fpre
    p, p0, life = _angular_life(fr1, fa1, fc, fc0, ang, navg)
    c.out("front_fr", "前軸承單顆徑向負荷", fr1, "N", f"R_A ÷ {n_rows} 列", 0)
    c.out("front_fa", "前軸承單顆軸向負荷", fa1, "N", f"Fa ÷ {n_load} 列 + 預壓", 0)
    c.out("front_p", "前軸承等價負荷 P", p, "N", "Fa/Fr > e 時 X·Fr + Y·Fa", 0)
    fl = c.out("front_life", "前軸承壽命 L10h", life, "h", "(C/P)³ × 10⁶ ÷ (60·n平均)", 0)
    fs = c.out("front_s0", "前軸承靜安全係數", fc0 * 1000 / p0, "", "C0 ÷ P0", 2)
    if rt == "roller":
        rp = rb
        rlife = (rc * 1000 / rp) ** (10 / 3) * 1e6 / (60 * navg) if rp > 0 else math.inf
        rs = rc0 * 1000 / rp if rp > 0 else math.inf
        c.out("rear_p", "後軸承等價負荷 P", rp, "N", "圓筒滾子只受徑向力", 0)
        rl = c.out("rear_life", "後軸承壽命 L10h", rlife, "h", "(C/P)^(10/3) × 10⁶ ÷ (60·n平均)", 0)
    else:
        rp, rp0, rlife = _angular_life(rb / 2, rpre, rc, rc0, ang, navg)
        rs = rc0 * 1000 / rp0
        c.out("rear_p", "後軸承等價負荷 P", rp, "N", "R_B ÷ 2 列、軸向為預壓", 0)
        rl = c.out("rear_life", "後軸承壽命 L10h", rlife, "h", "(C/P)³ × 10⁶ ÷ (60·n平均)", 0)
    rs = c.out("rear_s0", "後軸承靜安全係數", rs, "", "C0 ÷ P0", 2)
    fdmn = c.out("front_dmn", "前軸承 dmn", (fd + fod) / 2 * nmax, "", "(d + D) ÷ 2 × n最高", 0)
    rdmn = c.out("rear_dmn", "後軸承 dmn", (rd + rod) / 2 * nmax, "", "(d + D) ÷ 2 × n最高", 0)
    lim_f = cfg[f"dmn_ball_{lube}"]
    lim_r = cfg[f"dmn_{'roller' if rt == 'roller' else 'ball'}_{lube}"]
    c.check("前軸承壽命", min(fl, 1e9), ">=", hours, "h")
    c.check("後軸承壽命", min(rl, 1e9), ">=", hours, "h")
    c.check("前軸承靜安全係數", min(fs, 1e6), ">=", cfg["static_sf"])
    c.check("後軸承靜安全係數", min(rs, 1e6), ">=", cfg["static_sf"])
    c.check("前軸承 dmn", fdmn, "<=", lim_f, "", "油脂或油氣的容許值在設定調整")
    c.check("後軸承 dmn", rdmn, "<=", lim_r)
    if fdmn > lim_f and lube == "grease" and fdmn <= cfg["dmn_ball_oilair"]:
        c.notes.append("前軸承 dmn 超過油脂潤滑容許值，改用油氣潤滑即可")
    return clean


# ---------------------------------------------------------------- 主軸剛性


def _inertia(d, di=0.0):
    return math.pi * (d**4 - (di or 0.0) ** 4) / 64


def tip_parts(f, kf, kr, span, nose, ei_l, ei_a, ei_t, t):
    """刀尖偏移各項（mm）：F N、剛性 N/mm、長度 mm、EI N·mm²。"""
    a = nose + t
    return {
        "刀具彎曲": f * t**3 / (3 * ei_t),
        "主軸懸伸彎曲": f * (a**3 - t**3) / (3 * ei_a),
        "跨距段彎曲": f * a**2 * span / (3 * ei_l),
        "前軸承": f * (1 + a / span) ** 2 / kf,
        "後軸承": f * (a / span) ** 2 / kr,
    }


def spindle_stiffness(x: dict, cfg: dict, c) -> dict:
    _num, _, fail = _helpers()
    kf, kr = _num(x, "kf", "前軸承剛性"), _num(x, "kr", "後軸承剛性")
    span, nose = _num(x, "span", "跨距"), _num(x, "nose", "懸伸")
    sd, sid = _num(x, "shaft_d", "跨距段外徑"), _num(x, "shaft_id", "跨距段內孔", required=False, allow_zero=True) or 0.0
    nd, nid = _num(x, "nose_d", "懸伸段外徑"), _num(x, "nose_id", "懸伸段內孔", required=False, allow_zero=True) or 0.0
    t, td = _num(x, "tool_l", "伸出長", allow_zero=True), _num(x, "tool_d", "刀具等效直徑")
    e = _num(x, "e_mod", "楊氏係數") * 1000  # N/mm²
    f, allow = _num(x, "force", "刀尖徑向力"), _num(x, "allow_um", "容許偏移")
    if sid >= sd or nid >= nd:
        fail(422, "內孔要小於外徑")
    ei_l, ei_a, ei_t = e * _inertia(sd, sid), e * _inertia(nd, nid), e * _inertia(td)
    kfm, krm = kf * 1000, kr * 1000  # N/mm
    parts = tip_parts(f, kfm, krm, span, nose, ei_l, ei_a, ei_t, t)
    for (k, lab), v in zip((("d_tool", "刀具彎曲"), ("d_nose", "主軸懸伸彎曲"), ("d_span", "跨距段彎曲"), ("d_front", "前軸承"),
                            ("d_rear", "後軸承")), parts.values()):
        c.out(k, f"偏移：{lab}", v * 1000, "μm", "", 2)
    dt = sum(parts.values()) * 1000
    c.out("delta", "刀尖偏移", dt, "μm", "五項相加", 2)
    c.out("k_tip", "刀尖徑向剛性", f / dt, "N/μm", "F ÷ δ", 1)
    a = nose + t
    ls = np.linspace(max(0.5 * a, 30.0), 6 * max(span, a), 600)
    ds = np.array([sum(tip_parts(f, kfm, krm, L, nose, ei_l, ei_a, ei_t, t).values()) * 1000 for L in ls])
    i = int(np.argmin(ds))
    lopt = c.out("l_opt", "最佳跨距 L_opt", float(ls[i]), "mm", "使刀尖偏移最小的跨距（數值搜尋）", 0)
    c.out("delta_opt", "最佳跨距時刀尖偏移", float(ds[i]), "μm", "", 2)
    c.check("刀尖偏移", dt, "<=", allow, "μm")
    if span < 0.7 * lopt:
        c.notes.append(f"目前跨距 {span:g} mm 比最佳跨距 {lopt:.0f} mm 短很多，加長跨距可提高刀尖剛性")
    elif span > 1.4 * lopt:
        c.notes.append(f"目前跨距 {span:g} mm 比最佳跨距 {lopt:.0f} mm 長很多，縮短跨距可提高刀尖剛性")
    c.extra["bars"] = [{"title": "刀尖偏移組成", "unit": "μm", "items": sorted(
        [{"label": k, "value": round(v * 1000, 4), "share": round(v * 1000 / dt * 100, 1)} for k, v in parts.items()],
        key=lambda r: -r["value"])}]
    _curve(c, "刀尖偏移－軸承跨距", "μm", ls, "跨距 L", "mm", [("刀尖偏移", ds)],
           markers=[{"x": round(span, 1), "y": round(dt, 3), "label": "目前"}, {"x": round(lopt, 1), "y": round(float(ds[i]), 3), "label": "最佳"}])
    return {"kf": kf, "kr": kr, "span": span, "nose": nose, "shaft_d": sd, "shaft_id": sid, "nose_d": nd, "nose_id": nid, "tool_l": t,
            "tool_d": td, "e_mod": e / 1000, "force": f, "allow_um": allow}


# ---------------------------------------------------------------- 搖擺軸重力平衡


def _pos(angle_deg, r):
    """自正上方起算、逆時針為正的角度 → (x, y)。"""
    a = np.radians(angle_deg)
    return -r * np.sin(a), r * np.cos(a)


def cylinder_torque(theta_deg, d, phase, rb, beta, f0, l0, k):
    """平衡缸對擺動軸的扭矩（N·m，逆時針為正）；長度 mm、力 N。"""
    px, py = _pos(phase, d)
    ax, ay = _pos(theta_deg + beta, rb)
    vx, vy = ax - px, ay - py
    ln = np.hypot(vx, vy)
    force = np.maximum(0.0, f0 + k * (ln - l0))
    fx, fy = force * vx / ln, force * vy / ln
    return (ax * fy - ay * fx) / 1000, ln


def swivel_balance(x: dict, cfg: dict, c) -> dict:
    _num, _choice, fail = _helpers()
    m, r = _num(x, "mass", "擺頭質量"), _num(x, "cg_r", "重心距離", allow_zero=True)
    ph = _num(x, "cg_phase", "重心方向", required=False, positive=False) or 0.0
    lo = _num(x, "min_angle", "擺角下限", required=False, positive=False)
    lo = -110.0 if lo is None else lo
    hi = _num(x, "max_angle", "擺角上限", positive=False)
    if lo >= hi:
        fail(422, "擺角下限要小於上限")
    bal = _choice(x, "balance", "平衡方式", BALANCES)
    tf = _num(x, "friction_t", "摩擦扭矩", required=False, allow_zero=True) or 0.0
    jl = _num(x, "load_j", "擺頭慣量", required=False)
    al = _num(x, "alpha", "角加速度", required=False)
    mt, bt = _num(x, "motor_t", "馬達可用扭矩"), _num(x, "brake_t", "煞車保持扭矩")
    clean = {"mass": m, "cg_r": r, "cg_phase": ph, "min_angle": lo, "max_angle": hi, "balance": bal, "friction_t": tf, "load_j": jl,
             "alpha": al, "motor_t": mt, "brake_t": bt}
    th = np.arange(lo, hi + 1e-9, 1.0)
    tg = m * G * r / 1000 * np.sin(np.radians(th + ph))
    tb = np.zeros_like(th)
    gmax = c.out("t_gravity", "最大重力扭矩", float(np.abs(tg).max()), "N·m", "max|m·g·r·sin(θ + φ₀)|", 1)
    if bal == "weight":
        wm, wr = _num(x, "weight_m", "配重質量"), _num(x, "weight_r", "配重半徑")
        clean.update({"weight_m": wm, "weight_r": wr})
        tb = -wm * G * wr / 1000 * np.sin(np.radians(th + ph))
        c.out("weight_full", "全平衡配重質量（此半徑）", m * r / wr, "kg", "m·r ÷ 配重半徑", 1)
    elif bal == "cylinder":
        geo = {"d": _num(x, "cyl_d", "缸固定點距離"), "phase": _num(x, "cyl_phase", "缸固定點方向", required=False, positive=False) or 0.0,
               "rb": _num(x, "cyl_rb", "安裝半徑"), "beta": _num(x, "cyl_beta", "安裝點相位", required=False, positive=False) or 0.0,
               "l0": _num(x, "cyl_l0", "基準長度"), "k": _num(x, "cyl_k", "彈簧率", required=False, allow_zero=True) or 0.0}
        f0 = _num(x, "cyl_f0", "缸推力", allow_zero=True)
        clean.update({f"cyl_{k}": v for k, v in geo.items()} | {"cyl_f0": f0})
        tb, ln = cylinder_torque(th, f0=f0, **geo)
        if ln.min() <= 0:
            fail(422, "平衡缸幾何不正確（安裝點與固定點重疊）")
        c.out("cyl_stroke", "缸長變化範圍", float(ln.max() - ln.min()), "mm", "max l − min l", 1)
        c.out("cyl_lmin", "缸最短長度", float(ln.min()), "mm", "", 1)
        # 建議 F₀：使最大殘餘扭矩最小
        cand = np.linspace(0, max(4 * m * G * r / max(geo["rb"], 1.0), f0 * 2, 1.0), 801)
        best = min(cand, key=lambda f: float(np.abs(tg + cylinder_torque(th, f0=f, **geo)[0]).max()))
        bres = float(np.abs(tg + cylinder_torque(th, f0=best, **geo)[0]).max())
        c.out("f0_suggest", "建議缸推力 F₀", float(best), "N", "使最大殘餘扭矩最小（一維搜尋）", 0)
        c.out("res_suggest", "建議 F₀ 時最大殘餘扭矩", bres, "N·m", "", 1)
    res = tg + tb
    rmax = c.out("t_residual", "最大殘餘扭矩", float(np.abs(res).max()), "N·m", "max|重力 + 平衡|", 1)
    if bal != "none" and gmax > 0:
        c.out("reduction", "殘餘扭矩降低", (1 - rmax / gmax) * 100, "%", "1 − 殘餘 ÷ 重力", 1)
    acc = (jl or 0.0) * (al or 0.0)
    if acc:
        c.out("t_acc", "加速扭矩", acc, "N·m", "J·α", 1)
    need = c.out("t_motor", "馬達所需最大扭矩", rmax + tf + acc, "N·m", "殘餘 + 摩擦 + J·α", 1)
    c.check("馬達所需扭矩 ÷ 可用扭矩", need / mt, "<=", cfg["torque_margin"])
    c.check("煞車保持扭矩 ÷ 最大殘餘扭矩", bt / rmax if rmax > 0 else 1e6, ">=", cfg["brake_sf"], "", "停電時擺頭不能自行下垂")
    lines = [("重力扭矩", tg)]
    if bal != "none":
        lines += [("平衡扭矩", tb), ("殘餘扭矩", res)]
    _curve(c, "扭矩－擺角", "N·m", th, "擺角", "°", lines,
           limits=[{"value": bt, "label": "煞車"}, {"value": -bt, "label": "煞車"}])
    return clean


SPINDLE_FUNCS = {"cutting_power": cutting_power, "spindle_bearing": spindle_bearing, "spindle_stiffness": spindle_stiffness,
                 "swivel_balance": swivel_balance}

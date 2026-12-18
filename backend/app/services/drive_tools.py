"""工件支撐與其他傳動（P64）：頭座與尾座工件撓度、蝸桿蝸輪、背隙消除齒輪、傳動方式比較。

齒輪強度提供「簡化」與「完整」兩種計算方法：
- 簡化：Lewis 齒根＋Hertz 齒面，容許應力放在設定；
- 完整：背隙消除齒輪依 ISO 6336 方法 B 的主要係數；蝸桿蝸輪依 ISO/TS 14521 方法 B 的主要項目。
兩者都是設計初期的比較用，最終以型錄或專業軟體為準。
"""

from __future__ import annotations

import math

import numpy as np

from app.services.spindle_tools import _curve, _f, _opts

GROUP_DRIVE = "工件支撐與傳動"
RAD_ARCMIN = 180 / math.pi * 60  # 1 rad = 3437.75′

SUPPORTS = {"cantilever": "頭座夾持、一端自由（懸臂）", "chuck_center": "頭座夾持＋尾座頂心", "center_center": "兩頂心"}
# 一階彎曲 βL、自重最大撓度係數（× wL⁴/EI）
BETA_L = {"cantilever": 1.875, "chuck_center": 3.927, "center_center": math.pi}
SELF_K = {"cantilever": 1 / 8, "chuck_center": 1 / 185, "center_center": 5 / 384}
METHODS = {"simple": "簡化", "full": "完整"}
BL_TYPES = {"scissors": "剪式雙片齒輪（彈簧預壓）", "dual_motor": "雙馬達電氣預壓"}
GEAR_MATS = {"carburized": "滲碳淬火鋼", "nitrided": "氮化鋼", "qt": "調質鋼"}
WHEEL_MATS = {"CuSn12": "CuSn12 錫青銅", "CuSn12Ni": "CuSn12Ni 鎳錫青銅", "CuAl10Ni": "CuAl10Ni 鋁青銅", "GJL250": "GJL-250 灰鑄鐵"}
# 蝸輪材質：σHlim、τFlim（MPa）、E（MPa）— ISO/TS 14521 常用值
WHEEL_DATA = {"CuSn12": (425.0, 92.0, 88300.0), "CuSn12Ni": (520.0, 100.0, 98100.0),
              "CuAl10Ni": (660.0, 128.0, 122600.0), "GJL250": (350.0, 70.0, 98100.0)}
OILS = {"mineral": "礦物油", "pag": "合成油（PAG）"}
OIL_Z = {"mineral": 0.89, "pag": 1.0}
OIL_MU = {"mineral": 1.0, "pag": 0.85}
# 青銅蝸輪對淬火研磨蝸桿：滑動速度 m/s → 摩擦係數（常用值）
MU_TABLE = [(0.1, 0.08), (0.5, 0.055), (1.0, 0.045), (2.0, 0.035), (3.0, 0.031), (5.0, 0.026), (10.0, 0.02), (15.0, 0.018)]
# 外齒標準齒形（x = 0）齒頂負荷的齒形係數 YFa 與應力修正係數 YSa
YFS_TABLE = [(14, 3.22, 1.47), (17, 2.97, 1.52), (20, 2.80, 1.55), (25, 2.62, 1.59), (30, 2.52, 1.625), (40, 2.40, 1.67),
             (50, 2.32, 1.70), (60, 2.28, 1.73), (80, 2.22, 1.77), (100, 2.18, 1.79), (200, 2.12, 1.87), (400, 2.07, 1.97)]
# ISO 6336-1 方法 B 的 KV 係數 K1（正齒輪），依 ISO 1328 精度等級
KV_K1 = {4: 3.9, 5: 7.5, 6: 14.9, 7: 26.8, 8: 39.1}
KHA = {4: 1.0, 5: 1.0, 6: 1.0, 7: 1.1, 8: 1.2}
DRIVES = {"cam": "滾齒凸輪", "worm": "蝸桿蝸輪", "gear": "背隙消除齒輪", "dd": "直驅馬達"}

DRIVE_DEFAULTS = {
    "tailstock": {"grip_sf": 2.0, "ld_tail": 4.0},
    "worm_gear": {"sh_allow": 300.0, "sf_allow": 90.0, "ze": 155.0, "yf": 2.5, "vs_max": 10.0, "k_heat": 15.0,
                  "sh_min": 1.0, "sf_min": 1.1, "sd_min": 1.0},
    "backlash_gear": {"sh_allow": 1200.0, "sf_allow": 300.0, "ze": 189.8, "c_mesh": 14.0, "free_margin": 1.2,
                      "hlim_carburized": 1500.0, "flim_carburized": 500.0, "hlim_nitrided": 1250.0, "flim_nitrided": 420.0,
                      "hlim_qt": 750.0, "flim_qt": 300.0, "zlvr": 0.95, "sh_min": 1.0, "sf_min": 1.4},
    "drive_compare": {},
}
DRIVE_LABELS = {
    "tailstock": {"grip_sf": "夾頭保持扭矩 ÷ 切削扭矩下限", "ld_tail": "懸臂時建議加尾座的長徑比 L/D"},
    "worm_gear": {"sh_allow": "簡化：蝸輪容許齒面應力（MPa）", "sf_allow": "簡化：蝸輪容許齒根應力（MPa）",
                  "ze": "簡化：彈性係數 ZE（鋼對青銅，√MPa）", "yf": "簡化：蝸輪齒形係數 YF", "vs_max": "滑動速度上限（m/s）",
                  "k_heat": "箱體散熱係數（W/m²·K）", "sh_min": "完整：齒面安全係數下限 SH", "sf_min": "完整：齒根安全係數下限 SF",
                  "sd_min": "完整：蝸桿撓度安全係數下限 Sδ"},
    "backlash_gear": {"sh_allow": "簡化：容許齒面應力（MPa）", "sf_allow": "簡化：容許齒根應力（MPa）", "ze": "彈性係數 ZE（鋼對鋼，√MPa）",
                      "c_mesh": "單齒嚙合剛性 c′（N/mm/μm）", "free_margin": "無背隙範圍 ÷ 最大負荷扭矩下限",
                      "hlim_carburized": "完整：滲碳鋼 σHlim（MPa）", "flim_carburized": "完整：滲碳鋼 σFlim（MPa）",
                      "hlim_nitrided": "完整：氮化鋼 σHlim（MPa）", "flim_nitrided": "完整：氮化鋼 σFlim（MPa）",
                      "hlim_qt": "完整：調質鋼 σHlim（MPa）", "flim_qt": "完整：調質鋼 σFlim（MPa）",
                      "zlvr": "完整：潤滑、速度與粗糙度係數 ZL·ZV·ZR", "sh_min": "完整：齒面安全係數下限 SH",
                      "sf_min": "完整：齒根安全係數下限 SF"},
    "drive_compare": {},
}

_FULL = {"method": ["full"]}


def _compare_fields():
    d = {  # 效率、背隙″、剛性 N·m/arcmin、最高轉速 rpm、成本
        "cam": (0.85, 0, 1500, 100, 4), "worm": (0.7, 60, 400, 30, 2), "gear": (0.95, 0, 800, 60, 3), "dd": (1.0, 0, 300, 300, 5),
    }
    out = []
    for k, (eff, bl, kt, rpm, cost) in d.items():
        name = DRIVES[k]
        out += [
            _f(f"{k}_eff", f"{name}：效率", "", eff, help={"worm": "可從蝸桿蝸輪紀錄帶入"}.get(k, "")),
            _f(f"{k}_backlash", f"{name}：背隙", "″", bl, required=False),
            _f(f"{k}_k", f"{name}：扭轉剛性", "N·m/arcmin", kt,
               help={"cam": "可從扭轉剛性紀錄帶入", "gear": "可從背隙消除齒輪紀錄帶入", "dd": "伺服剛性（依增益而定）"}.get(k, "")),
            _f(f"{k}_rpm", f"{name}：轉盤最高轉速", "rpm", rpm),
            _f(f"{k}_cost", f"{name}：相對成本（1～5）", "", cost),
        ]
    return out


DRIVE_TOOLS = {
    "tailstock": {
        "label": "頭座與尾座工件撓度", "group": GROUP_DRIVE, "standard": "樑公式（懸臂、固定－簡支、簡支）；一階彎曲自然頻率",
        "fields": [
            _f("support", "支撐方式", kind="select", default="chuck_center", options=_opts(SUPPORTS)),
            _f("od", "工件外徑", "mm", 60), _f("bore", "工件內孔", "mm", 0, required=False),
            _f("length", "支撐長度 L（頭座夾持端到尾座頂心）", "mm", 500),
            _f("e_mod", "楊氏係數", "GPa", 206), _f("density", "密度", "kg/m³", 7850),
            _f("mass", "工件質量（直接填）", "kg", None, required=False, help="填了以此計算自重"),
            _f("f_radial", "徑向切削力", "N", 800, help="可從切削功率紀錄帶入"),
            _f("f_tang", "切線切削力", "N", 1500, required=False, help="用來算夾頭保持扭矩；可從切削功率紀錄帶入"),
            _f("pos", "加工位置 a（離頭座）", "mm", 250),
            _f("allow", "容許撓度", "μm", 20),
            _f("thrust", "尾座頂心推力", "N", 3000, required=False, show={"support": ["chuck_center", "center_center"]},
               help="同時是轉台主軸承要承受的軸向力"),
            _f("center_allow", "頂心容許徑向負荷", "N", 2000, required=False, show={"support": ["chuck_center", "center_center"]}),
            _f("grip", "夾頭夾持力（合計）", "N", 20000, required=False, show={"support": ["cantilever", "chuck_center"]}),
            _f("grip_mu", "夾持摩擦係數", "", 0.2, required=False, show={"support": ["cantilever", "chuck_center"]}),
            _f("grip_d", "夾持直徑", "mm", None, required=False, show={"support": ["cantilever", "chuck_center"]}, help="空白用工件外徑"),
        ],
    },
    "worm_gear": {
        "label": "蝸桿蝸輪強度與效率", "group": GROUP_DRIVE, "standard": "簡化：Hertz＋Lewis；完整：ISO/TS 14521 方法 B 主要項目",
        "fields": [
            _f("method", "計算方法", kind="select", default="simple", options=_opts(METHODS)),
            _f("module", "軸向模數 m", "mm", 5), _f("z1", "蝸桿頭數 z1", "頭", 1), _f("z2", "蝸輪齒數 z2", "齒", 40),
            _f("d1", "蝸桿節圓徑 d1", "mm", 50), _f("b2", "蝸輪齒寬 b2", "mm", 40), _f("alpha", "法向壓力角", "°", 20),
            _f("torque", "常用輸出扭矩（蝸輪）", "N·m", 150, help="用來算發熱"),
            _f("torque_max", "最大輸出扭矩（蝸輪）", "N·m", 400, help="用來算強度；可從馬達選型紀錄帶入"),
            _f("rpm", "蝸桿轉速", "rpm", 1000), _f("duty", "運轉率", "", 0.5, help="0～1，分度運轉時間 ÷ 循環時間"),
            _f("mu", "動摩擦係數", "", None, required=False, help="空白依滑動速度查表"),
            _f("mu_static", "靜摩擦係數", "", 0.1, help="自鎖判定用"),
            _f("ka", "使用係數 KA", "", 1.25), _f("area", "箱體散熱面積", "m²", 0.6), _f("dt_allow", "容許溫升", "K", 50),
            _f("wheel_mat", "蝸輪材質", kind="select", default="CuSn12Ni", options=_opts(WHEEL_MATS), show=_FULL),
            _f("hours", "需求壽命", "h", 20000, show=_FULL),
            _f("span", "蝸桿軸承跨距", "mm", 160, show=_FULL),
            _f("oil", "潤滑油", kind="select", default="mineral", options=_opts(OILS), show=_FULL),
            _f("pm", "平均 Hertz 參數 p*m", "", 1.0, show=_FULL, help="依幾何查 ISO/TS 14521，標準齒形約 0.9～1.1"),
        ],
    },
    "backlash_gear": {
        "label": "背隙消除齒輪", "group": GROUP_DRIVE, "standard": "簡化：Lewis＋Hertz；完整：ISO 6336 方法 B 主要係數",
        "fields": [
            _f("method", "計算方法", kind="select", default="simple", options=_opts(METHODS)),
            _f("type", "預壓方式", kind="select", default="scissors", options=_opts(BL_TYPES)),
            _f("module", "模數 m", "mm", 3), _f("z1", "小齒輪齒數 z1", "齒", 20), _f("z2", "大齒輪齒數 z2", "齒", 120),
            _f("width", "齒寬 b", "mm", 30, help="剪式時為兩片合計，每片取一半"), _f("alpha", "壓力角", "°", 20),
            _f("torque", "最大負荷扭矩（大齒輪、轉盤側）", "N·m", 200, help="可從馬達選型紀錄帶入"),
            _f("ka", "使用係數 KA", "", 1.25),
            _f("springs", "彈簧數", "支", 8, show={"type": ["scissors"]}),
            _f("spring_k", "單支彈簧率", "N/mm", 80, show={"type": ["scissors"]}),
            _f("spring_s", "預壓壓縮量", "mm", 3, show={"type": ["scissors"]}),
            _f("spring_r", "彈簧作用半徑（小齒輪）", "mm", 25, show={"type": ["scissors"]}),
            _f("bias", "每顆馬達偏壓扭矩（馬達側）", "N·m", 2.5, show={"type": ["dual_motor"]}),
            _f("ratio_m", "馬達到小齒輪減速比", "", 10, show={"type": ["dual_motor"]}),
            _f("motor_rated", "馬達額定扭矩", "N·m", None, required=False, show={"type": ["dual_motor"]}),
            _f("backlash", "無預壓時背隙", "arcmin", 2, required=False, help="畫圖比較用（轉盤側）"),
            _f("grade", "精度等級（ISO 1328）", kind="select", default="6",
               options=[{"value": str(g), "label": f"{g} 級"} for g in KV_K1], show=_FULL),
            _f("khb", "齒寬方向負荷分布 KHβ", "", None, required=False, show=_FULL, help="空白依齒寬比估算"),
            _f("material", "材料", kind="select", default="carburized", options=_opts(GEAR_MATS), show=_FULL),
            _f("hours", "需求壽命", "h", 20000, show=_FULL), _f("pinion_rpm", "小齒輪平均轉速", "rpm", 300, show=_FULL),
        ],
    },
    "drive_compare": {
        "label": "傳動方式比較表", "group": GROUP_DRIVE, "standard": "效率、背隙、剛性、發熱、轉速、成本並列比較",
        "fields": [
            _f("choice", "採用方式", kind="select", default="cam", options=_opts(DRIVES)),
            _f("rpm_need", "需求轉盤最高轉速", "rpm", 30, help="可從馬達選型紀錄帶入"),
            _f("backlash_allow", "容許背隙", "″", 10), _f("k_need", "需求扭轉剛性", "N·m/arcmin", 500),
            _f("torque", "轉盤側常用扭矩", "N·m", 150), _f("rpm_avg", "轉盤平均轉速", "rpm", 5, help="用來算發熱"),
            *_compare_fields(),
        ],
    },
}


def _helpers():
    from app.services.mech_calc import _choice, _num, fail

    return _num, _choice, fail


def _interp_log(x: float, table) -> float:
    xs = [math.log(t[0]) for t in table]
    return float(np.interp(math.log(max(x, table[0][0])), xs, [t[1] for t in table]))


def yfs(z: float) -> tuple[float, float]:
    zs = [t[0] for t in YFS_TABLE]
    return float(np.interp(z, zs, [t[1] for t in YFS_TABLE])), float(np.interp(z, zs, [t[2] for t in YFS_TABLE]))


# ---------------------------------------------------------------- 頭座與尾座


def beam_defl(support: str, p: float, a: float, length: float, ei: float) -> float:
    """集中力 P 在離頭座 a 處，該點的撓度（mm）。"""
    b = length - a
    if support == "cantilever":
        return p * a**3 / (3 * ei)
    if support == "center_center":
        return p * a * a * b * b / (3 * ei * length)
    return p * a**3 * b * b * (3 * length + b) / (12 * ei * length**3)


def tail_reaction(support: str, p: float, a: float, length: float, w: float) -> float:
    """尾座反力（N）：自重 w（N/mm）＋切削力 P。"""
    if support == "center_center":
        return w * length / 2 + p * a / length
    if support == "chuck_center":
        return 3 * w * length / 8 + p * a * a * (3 * length - a) / (2 * length**3)
    return 0.0


def tailstock(x: dict, cfg: dict, c) -> dict:
    _num, _choice, fail = _helpers()
    sup = _choice(x, "support", "支撐方式", SUPPORTS)
    od, bore = _num(x, "od", "工件外徑"), _num(x, "bore", "工件內孔", required=False, allow_zero=True) or 0.0
    ln, e = _num(x, "length", "支撐長度"), _num(x, "e_mod", "楊氏係數") * 1000
    rho = _num(x, "density", "密度")
    mass = _num(x, "mass", "工件質量", required=False)
    fr = _num(x, "f_radial", "徑向切削力", allow_zero=True)
    ft = _num(x, "f_tang", "切線切削力", required=False, allow_zero=True) or 0.0
    a, allow = _num(x, "pos", "加工位置"), _num(x, "allow", "容許撓度")
    if bore >= od:
        fail(422, "工件內孔要小於外徑")
    if a > ln:
        fail(422, "加工位置要在支撐長度以內")
    clean = {"support": sup, "od": od, "bore": bore, "length": ln, "e_mod": e / 1000, "density": rho, "mass": mass, "f_radial": fr,
             "f_tang": ft, "pos": a, "allow": allow}
    area = math.pi / 4 * (od**2 - bore**2)
    inertia = c.out("inertia", "斷面二次矩 I", math.pi / 64 * (od**4 - bore**4), "mm⁴", "π/64·(D⁴ − d⁴)", 0)
    ei = e * inertia
    m = mass if mass else rho * area * ln * 1e-9
    w = c.out("weight", "工件自重", m * 9.81, "N", "m·g", 1) / ln
    c.out("ld", "長徑比 L/D", ln / od, "", "", 2)
    d_self = c.out("d_self", "自重撓度（最大）", SELF_K[sup] * w * ln**4 / ei * 1000, "μm",
                   {"cantilever": "wL⁴ ÷ 8EI", "chuck_center": "wL⁴ ÷ 185EI", "center_center": "5wL⁴ ÷ 384EI"}[sup], 2)
    d_cut = c.out("d_cut", "切削點撓度", beam_defl(sup, fr, a, ln, ei) * 1000, "μm",
                  {"cantilever": "P·a³ ÷ 3EI", "chuck_center": "P·a³·b²·(3L + b) ÷ 12EIL³", "center_center": "P·a²·b² ÷ 3EIL"}[sup], 2)
    tot = c.out("d_total", "總撓度", d_self + d_cut, "μm", "自重 + 切削（保守相加）", 2)
    rho_lin = m / ln * 1000  # kg/m
    fn = BETA_L[sup] ** 2 / (2 * math.pi * (ln / 1000) ** 2) * math.sqrt(ei * 1e-6 / rho_lin)  # EI: N·mm² → N·m²
    c.out("fn", "一階彎曲自然頻率", fn, "Hz", "(βL)² ÷ 2πL² · √(EI ÷ ρA)", 1)
    c.check("總撓度", tot, "<=", allow, "μm")
    if sup != "cantilever":
        thrust = _num(x, "thrust", "頂心推力", required=False, allow_zero=True) or 0.0
        callow = _num(x, "center_allow", "頂心容許徑向負荷", required=False)
        clean.update({"thrust": thrust, "center_allow": callow})
        rt = c.out("r_tail", "尾座頂心徑向反力", tail_reaction(sup, fr, a, ln, w), "N",
                   "簡支：wL/2 + Pa/L；固定－簡支：3wL/8 + Pa²(3L − a)/2L³", 0)
        if thrust:
            c.out("fa_bearing", "轉台主軸承軸向力（頂心推力）", thrust, "N", "", 0)
        if callow:
            c.check("尾座頂心徑向反力", rt, "<=", callow, "N")
    elif ln / od > cfg["ld_tail"]:
        c.notes.append(f"長徑比 {ln / od:.1f} 大於 {cfg['ld_tail']:g}，建議加尾座頂心支撐")
    if sup != "center_center":
        grip = _num(x, "grip", "夾持力", required=False)
        if grip and ft:
            mu = _num(x, "grip_mu", "夾持摩擦係數", required=False) or 0.2
            gd = _num(x, "grip_d", "夾持直徑", required=False) or od
            clean.update({"grip": grip, "grip_mu": mu, "grip_d": gd})
            tg = c.out("t_grip", "夾頭保持扭矩", mu * grip * gd / 2 / 1000, "N·m", "μ·F·d ÷ 2", 1)
            tc = c.out("t_cut", "切削扭矩", ft * od / 2 / 1000, "N·m", "切線力 × 工件半徑", 1)
            c.check("夾頭保持扭矩 ÷ 切削扭矩", tg / tc, ">=", cfg["grip_sf"])
    else:
        c.notes.append("兩頂心支撐時由撥爪或驅動頂心傳遞扭矩，請另行確認")
    pos = np.linspace(0, ln, 101)
    ds = np.array([beam_defl(sup, fr, p, ln, ei) for p in pos]) * 1000 + d_self
    _curve(c, "刀尖處撓度－加工位置", "μm", pos, "加工位置（離頭座）", "mm", [("總撓度", ds)],
           limits=[{"value": allow, "label": "容許"}], markers=[{"x": round(a, 2), "y": round(tot, 3), "label": "加工點"}])
    c.extra["bars"] = [{"title": "撓度組成", "unit": "μm", "items": [
        {"label": "自重", "value": round(d_self, 4), "share": round(d_self / tot * 100, 1) if tot else None},
        {"label": "切削力", "value": round(d_cut, 4), "share": round(d_cut / tot * 100, 1) if tot else None}]}]
    return clean


# ---------------------------------------------------------------- 蝸桿蝸輪


def worm_eff(gamma: float, rho: float) -> tuple[float, float]:
    """正向（蝸桿驅動）與逆向（蝸輪驅動）效率；角度單位 rad。"""
    fwd = math.tan(gamma) / math.tan(gamma + rho)
    back = math.tan(gamma - rho) / math.tan(gamma) if gamma > rho else 0.0
    return fwd, back


def worm_gear(x: dict, cfg: dict, c) -> dict:
    _num, _choice, fail = _helpers()
    method = _choice(x, "method", "計算方法", METHODS)
    m, z1, z2 = _num(x, "module", "模數"), _num(x, "z1", "蝸桿頭數"), _num(x, "z2", "蝸輪齒數")
    d1, b2, an = _num(x, "d1", "蝸桿節圓徑"), _num(x, "b2", "蝸輪齒寬"), _num(x, "alpha", "壓力角")
    t2, t2max = _num(x, "torque", "常用輸出扭矩"), _num(x, "torque_max", "最大輸出扭矩")
    n1, duty = _num(x, "rpm", "蝸桿轉速"), _num(x, "duty", "運轉率")
    mu_in = _num(x, "mu", "動摩擦係數", required=False)
    mu0, ka = _num(x, "mu_static", "靜摩擦係數"), _num(x, "ka", "使用係數")
    area, dt_allow = _num(x, "area", "散熱面積"), _num(x, "dt_allow", "容許溫升")
    if duty > 1:
        fail(422, "運轉率要在 0～1 之間")
    clean = {"method": method, "module": m, "z1": z1, "z2": z2, "d1": d1, "b2": b2, "alpha": an, "torque": t2, "torque_max": t2max,
             "rpm": n1, "duty": duty, "mu": mu_in, "mu_static": mu0, "ka": ka, "area": area, "dt_allow": dt_allow}
    oil = "mineral"
    if method == "full":
        oil = _choice(x, "oil", "潤滑油", OILS)
    c.notes.append("計算方法：" + ("簡化（Hertz 齒面＋Lewis 齒根）" if method == "simple" else "完整（ISO/TS 14521 方法 B 主要項目）"))
    ratio = c.out("ratio", "減速比", z2 / z1, "", "z2 ÷ z1", 2)
    gam = math.atan(z1 * m / d1)
    c.out("gamma", "導程角 γ", math.degrees(gam), "°", "atan(z1·m ÷ d1)", 3)
    d2 = c.out("d2", "蝸輪節圓徑 d2", m * z2, "mm", "m·z2", 1)
    c.out("center", "中心距", (d1 + d2) / 2, "mm", "(d1 + d2) ÷ 2", 1)
    vs = c.out("vs", "滑動速度", math.pi * d1 * n1 / (60000 * math.cos(gam)), "m/s", "π·d1·n1 ÷ (60000·cos γ)", 3)
    if mu_in:
        mu = c.out("mu_used", "動摩擦係數", mu_in, "", "輸入值", 4)
    else:
        how = "依滑動速度查表" + ("（PAG × 0.85）" if oil == "pag" else "")
        mu = c.out("mu_used", "動摩擦係數", _interp_log(vs, MU_TABLE) * OIL_MU[oil], "", how, 4)
    can = math.cos(math.radians(an))
    rho = math.atan(mu / can)
    rho0 = math.atan(mu0 / can)
    fwd, back = worm_eff(gam, rho)
    eta = c.out("eff", "正向效率（蝸桿驅動）", fwd, "", "tan γ ÷ tan(γ + ρ′)，ρ′ = atan(μ ÷ cos αn)", 4)
    c.out("eff_back", "逆向效率（蝸輪驅動）", back, "", "tan(γ − ρ′) ÷ tan γ", 4)
    lock = gam <= rho0
    c.out("self_lock", "靜態自鎖", 1.0 if lock else 0.0, "", "γ ≤ atan(μ0 ÷ cos αn) 時為 1", 0)
    n2 = n1 / ratio
    p2 = t2 * n2 * 2 * math.pi / 60
    c.out("t_in", "輸入扭矩（最大）", t2max / ratio / fwd, "N·m", "T2 ÷ i ÷ η", 3)
    loss = c.out("p_loss", "損失功率（運轉中）", p2 * (1 / fwd - 1), "W", "P2·(1/η − 1)", 1)
    dt = c.out("dt", "箱體溫升", loss * duty / (cfg["k_heat"] * area), "K", "損失 × 運轉率 ÷ (k·A)", 1)
    ft2 = c.out("ft2", "蝸輪切線力（最大）", 2000 * t2max / d2, "N", "2T2 ÷ d2", 0)
    if method == "simple":
        sh = c.out("sigma_h", "齒面應力 σH", cfg["ze"] * math.sqrt(ft2 * ka / (d2 * b2)), "MPa", "ZE·√(Ft2·KA ÷ (d2·b2))", 1)
        sf = c.out("sigma_f", "齒根應力 σF", ft2 * ka * cfg["yf"] / (b2 * m), "MPa", "Ft2·KA·YF ÷ (b2·m)", 1)
        c.check("齒面應力 σH", sh, "<=", cfg["sh_allow"], "MPa")
        c.check("齒根應力 σF", sf, "<=", cfg["sf_allow"], "MPa")
    else:
        mat = _choice(x, "wheel_mat", "蝸輪材質", WHEEL_MATS)
        hours, span, pm = _num(x, "hours", "需求壽命"), _num(x, "span", "軸承跨距"), _num(x, "pm", "p*m")
        clean.update({"wheel_mat": mat, "hours": hours, "span": span, "oil": oil, "pm": pm})
        hlim, tflim, e2 = WHEEL_DATA[mat]
        e1, nu = 210000.0, 0.3
        ered = c.out("e_red", "等效楊氏係數 Ered", 2 / ((1 - nu**2) / e1 + (1 - nu**2) / e2), "MPa", "2 ÷ ((1−ν²)/E1 + (1−ν²)/E2)", 0)
        a = (d1 + d2) / 2
        shm = c.out("sigma_hm", "平均 Hertz 應力 σHm", 4 / math.pi * math.sqrt(pm * t2max * ka * 1000 * ered / a**3), "MPa",
                    "(4/π)·√(p*m·T2·KA·Ered ÷ a³)", 1)
        zn = c.out("z_n", "壽命係數 ZN", min(1.6, (25000 / hours) ** (1 / 6)), "", "(25000 ÷ Lh)^(1/6) ≤ 1.6", 3)
        zv = c.out("z_v", "滑動速度係數 Zv", math.sqrt(5 / (4 + vs)), "", "√(5 ÷ (4 + vs))", 3)
        zs = c.out("z_s", "尺寸係數 ZS", math.sqrt(3000 / (2900 + a)), "", "√(3000 ÷ (2900 + a))", 3)
        zoil = c.out("z_oil", "潤滑油係數 Zoil", OIL_Z[oil], "", "礦物油 0.89、PAG 1.0", 2)
        shg = c.out("sigma_hg", "齒面極限應力 σHG", hlim * zn * zv * zs * zoil, "MPa", "σHlim·ZN·Zv·ZS·Zoil", 1)
        c.check("齒面安全係數 SH", shg / shm, ">=", cfg["sh_min"], "", "σHG ÷ σHm")
        yeps, yf, ygam = 0.5, 1.5, 1 / math.cos(gam)
        tf = c.out("tau_f", "齒根剪應力 τF", ft2 * ka / (b2 * m) * yeps * yf * ygam, "MPa", "Ft2·KA ÷ (b2·mx)·Yε·YF·Yγ（Yε 0.5、YF 1.5、YK 1）", 1)
        c.check("齒根安全係數 SF", tflim / tf, ">=", cfg["sf_min"], "", "τFlim ÷ τF")
        ft1 = ft2 * math.tan(gam + rho)
        frad = ft2 * math.tan(math.radians(an)) / math.cos(gam)
        df1 = d1 - 2.4 * m
        delta = c.out("delta", "蝸桿軸撓度", math.hypot(ft1, frad) * span**3 / (48 * e1 * math.pi * df1**4 / 64) * 1000, "μm",
                      "F·l³ ÷ 48EI（齒根圓徑 df1 = d1 − 2.4m）", 2)
        c.check("蝸桿撓度安全係數 Sδ", 0.01 * m * 1000 / delta, ">=", cfg["sd_min"], "", "0.01·m ÷ δ")
    c.check("滑動速度", vs, "<=", cfg["vs_max"], "m/s")
    c.check("箱體溫升", dt, "<=", dt_allow, "K")
    if lock:
        c.notes.append("靜態自鎖：停止時不會被反推，但不能當煞車使用；運轉中受振動仍可能反轉")
    c.notes.append("蝸桿蝸輪會隨磨耗產生背隙，高精度用途請考慮雙導程蝸桿或其他傳動")
    gs = np.linspace(1, 30, 117)
    fw = [worm_eff(math.radians(g), rho)[0] * 100 for g in gs]
    bk = [worm_eff(math.radians(g), rho)[1] * 100 for g in gs]
    _curve(c, "效率－導程角", "%", gs, "導程角", "°", [("正向（蝸桿驅動）", np.array(fw)), ("逆向（蝸輪驅動）", np.array(bk))],
           markers=[{"x": round(math.degrees(gam), 3), "y": round(eta * 100, 2), "label": "設計點"}])
    return clean


# ---------------------------------------------------------------- 背隙消除齒輪


def contact_ratio(z1: float, z2: float, m: float, alpha: float) -> float:
    r1, r2 = m * z1 / 2, m * z2 / 2
    rb1, rb2 = r1 * math.cos(alpha), r2 * math.cos(alpha)
    ra1, ra2 = r1 + m, r2 + m
    return (math.sqrt(ra1**2 - rb1**2) + math.sqrt(ra2**2 - rb2**2) - (r1 + r2) * math.sin(alpha)) / (math.pi * m * math.cos(alpha))


def _znt(nl: float) -> float:
    if nl <= 1e5:
        return 1.6
    if nl >= 5e7:
        return 1.0
    return 1.6 ** (math.log10(5e7 / nl) / math.log10(5e7 / 1e5))


def _ynt(nl: float) -> float:
    if nl <= 1e3:
        return 2.5
    if nl >= 3e6:
        return 1.0
    return 2.5 ** (math.log10(3e6 / nl) / math.log10(3e6 / 1e3))


def backlash_gear(x: dict, cfg: dict, c) -> dict:
    _num, _choice, fail = _helpers()
    method = _choice(x, "method", "計算方法", METHODS)
    typ = _choice(x, "type", "預壓方式", BL_TYPES)
    m, z1, z2 = _num(x, "module", "模數"), _num(x, "z1", "小齒輪齒數"), _num(x, "z2", "大齒輪齒數")
    b, al = _num(x, "width", "齒寬"), math.radians(_num(x, "alpha", "壓力角"))
    tl, ka = _num(x, "torque", "最大負荷扭矩"), _num(x, "ka", "使用係數")
    bl = _num(x, "backlash", "背隙", required=False, allow_zero=True) or 0.0
    if z1 < 14:
        fail(422, "小齒輪齒數至少 14（標準齒形不根切）")
    clean = {"method": method, "type": typ, "module": m, "z1": z1, "z2": z2, "width": b, "alpha": math.degrees(al), "torque": tl,
             "ka": ka, "backlash": bl}
    c.notes.append("計算方法：" + ("簡化（Lewis 齒根＋Hertz 齒面）" if method == "simple" else "完整（ISO 6336 方法 B 主要係數）"))
    u = z2 / z1
    d1, d2 = m * z1, m * z2
    c.out("u", "齒數比 u", u, "", "z2 ÷ z1", 3)
    c.out("d1", "小齒輪節圓徑", d1, "mm", "m·z1", 1)
    c.out("d2", "大齒輪節圓徑", d2, "mm", "m·z2", 1)
    if typ == "scissors":
        ns, ks, ss, rs = (_num(x, k, lab) for k, lab in (("springs", "彈簧數"), ("spring_k", "彈簧率"), ("spring_s", "壓縮量"),
                                                          ("spring_r", "作用半徑")))
        clean.update({"springs": ns, "spring_k": ks, "spring_s": ss, "spring_r": rs})
        tp = c.out("t_pre", "預壓扭矩（大齒輪側）", ns * ks * ss * rs / 1000 * u, "N·m", "n·k·δ·r × u", 2)
        tfree = c.out("t_free", "無背隙範圍", tp, "N·m", "負荷 ≤ 彈簧預壓扭矩", 2)
        t_mesh = tl + tp
        b_eff = b / 2
        c.notes.append("剪式齒輪：負荷方向由固定片承受，反向負荷超過彈簧預壓時背隙會出現")
    else:
        tb, rm = _num(x, "bias", "偏壓扭矩"), _num(x, "ratio_m", "減速比")
        rated = _num(x, "motor_rated", "馬達額定扭矩", required=False)
        clean.update({"bias": tb, "ratio_m": rm, "motor_rated": rated})
        tp = c.out("t_pre", "偏壓扭矩（大齒輪側，每顆）", tb * rm * u, "N·m", "偏壓 × 減速比 × u", 2)
        tfree = c.out("t_free", "無背隙範圍", 2 * tp, "N·m", "2 × 偏壓扭矩", 2)
        t_mesh = tl / 2 + tp
        b_eff = b
        if rated:
            c.check("偏壓扭矩", tb, "<=", rated, "N·m", "持續偏壓不可超過馬達額定")
    ft = c.out("ft", "負荷側切線力", 2000 * t_mesh / d2, "N", "剪式 (T + Tp)、雙馬達 (T/2 + Tb) × 2 ÷ d2", 0)
    yfa, ysa = yfs(z1)
    zh = math.sqrt(2 / (math.cos(al) * math.sin(al)))
    if method == "simple":
        sfv = c.out("sigma_f", "齒根應力 σF", ft * ka * yfa / (b_eff * m), "MPa", "Ft·KA·YF ÷ (b·m)", 1)
        shv = c.out("sigma_h", "齒面應力 σH", cfg["ze"] * zh * math.sqrt(ft * ka * (u + 1) / (d1 * b_eff * u)), "MPa",
                    "ZE·ZH·√(Ft·KA·(u + 1) ÷ (d1·b·u))", 1)
        c.check("齒根應力 σF", sfv, "<=", cfg["sf_allow"], "MPa")
        c.check("齒面應力 σH", shv, "<=", cfg["sh_allow"], "MPa")
    else:
        grade = int(_choice(x, "grade", "精度等級", [str(g) for g in KV_K1]))
        mat = _choice(x, "material", "材料", GEAR_MATS)
        hours, n1 = _num(x, "hours", "需求壽命"), _num(x, "pinion_rpm", "小齒輪轉速")
        khb_in = _num(x, "khb", "KHβ", required=False)
        clean.update({"grade": str(grade), "material": mat, "hours": hours, "pinion_rpm": n1, "khb": khb_in})
        v = math.pi * d1 * n1 / 60000
        w = max(ka * ft / b_eff, 100.0)
        kv = c.out("kv", "動負荷係數 KV", 1 + (KV_K1[grade] / w + 0.0193) * z1 * v / 100 * math.sqrt(u * u / (1 + u * u)), "",
                   "1 + (K1 ÷ (KA·Ft/b) + K2)·z1·v/100·√(u²/(1+u²))", 3)
        khb = c.out("khb", "齒寬負荷分布 KHβ", khb_in or 1.1 + 0.3 * (b_eff / d1) ** 2, "", "輸入值" if khb_in else "1.1 + 0.3·(b/d1)²（概估）", 3)
        kha = c.out("kha", "齒間負荷分配 KHα", KHA[grade], "", "依精度等級", 2)
        bh = b_eff / (2.25 * m)
        kfb = c.out("kfb", "KFβ", khb ** (bh * bh / (1 + bh + bh * bh)), "", "KHβ^N，N = (b/h)² ÷ (1 + b/h + (b/h)²)", 3)
        eps = c.out("eps", "接觸比 εα", contact_ratio(z1, z2, m, al), "", "", 3)
        zeps = c.out("z_eps", "接觸比係數 Zε", math.sqrt((4 - eps) / 3), "", "√((4 − εα) ÷ 3)", 3)
        c.out("zh", "區域係數 ZH", zh, "", "√(2 ÷ (cos α·sin α))", 3)
        nl = 60 * n1 * hours
        c.out("nl", "負荷循環數 NL", nl, "次", "60·n·Lh", 0)
        znt = c.out("znt", "壽命係數 ZNT", _znt(nl), "", "1e5 次 1.6 → 5e7 次 1.0（表面硬化）", 3)
        ynt = c.out("ynt", "壽命係數 YNT", _ynt(nl), "", "1e3 次 2.5 → 3e6 次 1.0（表面硬化）", 3)
        c.out("yfa", "齒形係數 YF", yfa, "", "依齒數查表（x = 0）", 3)
        c.out("ysa", "應力修正係數 YS", ysa, "", "依齒數查表（x = 0）", 3)
        yeps = c.out("y_eps", "接觸比係數 Yε", 0.25 + 0.75 / eps, "", "0.25 + 0.75 ÷ εα", 3)
        yx = c.out("yx", "尺寸係數 YX", 1.0 if m <= 5 else max(0.85, 1.03 - 0.006 * m), "", "m ≤ 5 為 1", 3)
        k_h = ka * kv * khb * kha
        shv = c.out("sigma_h", "齒面應力 σH", cfg["ze"] * zh * zeps * math.sqrt(ft / (d1 * b_eff) * (u + 1) / u * k_h), "MPa",
                    "ZE·ZH·Zε·√(Ft ÷ (d1·b)·(u + 1)/u·KA·KV·KHβ·KHα)", 1)
        shg = c.out("sigma_hg", "齒面極限應力 σHG", cfg[f"hlim_{mat}"] * znt * cfg["zlvr"], "MPa", "σHlim·ZNT·ZL·ZV·ZR（ZW、ZX 取 1）", 1)
        sfv = c.out("sigma_f", "齒根應力 σF", ft / (b_eff * m) * yfa * ysa * yeps * ka * kv * kfb * kha, "MPa",
                    "Ft ÷ (b·m)·YF·YS·Yε·KA·KV·KFβ·KFα", 1)
        sfg = c.out("sigma_fg", "齒根極限應力 σFG", cfg[f"flim_{mat}"] * 2 * ynt * yx, "MPa", "σFlim·YST·YNT·YX（YST = 2，YδrelT、YRrelT 取 1）", 1)
        c.check("齒面安全係數 SH", shg / shv, ">=", cfg["sh_min"], "", "σHG ÷ σH")
        c.check("齒根安全係數 SF", sfg / sfv, ">=", cfg["sf_min"], "", "σFG ÷ σF")
    rb2 = d2 / 2 * math.cos(al) / 1000  # m
    k1 = cfg["c_mesh"] * b_eff * 1e6 * rb2 * rb2 / RAD_ARCMIN  # N·m/arcmin
    if typ == "dual_motor":
        k1 *= 2  # 兩顆小齒輪並聯
    c.out("kt_single", "單側齒面扭轉剛性（無預壓）", k1, "N·m/arcmin", "c′·b·rb² × 嚙合數", 1)
    kp = c.out("kt_arcmin", "預壓時扭轉剛性", 2 * k1, "N·m/arcmin", "兩側齒面同時接觸 × 2", 1)
    c.check("無背隙範圍 ÷ 最大負荷扭矩", tfree / tl, ">=", cfg["free_margin"], "", "超過時反向負荷會出現背隙")
    ts = np.linspace(-1.5 * tl, 1.5 * tl, 121)
    th_pre = np.where(np.abs(ts) <= tfree, ts / kp, np.sign(ts) * (tfree / kp + (np.abs(ts) - tfree) / k1))
    th_no = np.sign(ts) * (bl / 2 + np.abs(ts) / k1)
    _curve(c, "轉盤角度偏移－負荷扭矩", "arcmin", ts, "負荷扭矩", "N·m", [("有預壓", th_pre), ("無預壓（含背隙）", th_no)],
           markers=[{"x": round(tl, 2), "y": round(float(np.interp(tl, ts, th_pre)), 4), "label": "最大負荷"}])
    return clean


# ---------------------------------------------------------------- 傳動方式比較


def drive_compare(x: dict, cfg: dict, c) -> dict:
    _num, _choice, fail = _helpers()
    choice = _choice(x, "choice", "採用方式", DRIVES)
    rpm_need, bl_allow = _num(x, "rpm_need", "需求轉速"), _num(x, "backlash_allow", "容許背隙", allow_zero=True)
    k_need, tq, rpm_avg = _num(x, "k_need", "需求剛性"), _num(x, "torque", "常用扭矩"), _num(x, "rpm_avg", "平均轉速")
    clean = {"choice": choice, "rpm_need": rpm_need, "backlash_allow": bl_allow, "k_need": k_need, "torque": tq, "rpm_avg": rpm_avg}
    p_use = tq * rpm_avg * 2 * math.pi / 60
    rows = {}
    for k, name in DRIVES.items():
        eff = _num(x, f"{k}_eff", f"{name}效率")
        if eff > 1:
            fail(422, f"{name}效率要在 0～1 之間")
        bl = _num(x, f"{k}_backlash", f"{name}背隙", required=False, allow_zero=True) or 0.0
        kt, rpm, cost = _num(x, f"{k}_k", f"{name}剛性"), _num(x, f"{k}_rpm", f"{name}轉速"), _num(x, f"{k}_cost", f"{name}成本")
        clean.update({f"{k}_eff": eff, f"{k}_backlash": bl, f"{k}_k": kt, f"{k}_rpm": rpm, f"{k}_cost": cost})
        heat = c.out(f"{k}_heat", f"{name}：損失發熱", p_use * (1 / eff - 1), "W", "常用功率 × (1/η − 1)", 1)
        bad = [lab for ok, lab in ((rpm >= rpm_need, "轉速"), (bl <= bl_allow, "背隙"), (kt >= k_need, "剛性")) if not ok]
        rows[k] = {"eff": eff, "bl": bl, "kt": kt, "rpm": rpm, "cost": cost, "heat": heat, "bad": bad}
        if k == choice:
            c.check(f"{name}：轉盤最高轉速", rpm, ">=", rpm_need, "rpm")
            c.check(f"{name}：背隙", bl, "<=", bl_allow, "″")
            c.check(f"{name}：扭轉剛性", kt, ">=", k_need, "N·m/arcmin")
    ok = [DRIVES[k] for k, r in rows.items() if not r["bad"]]
    c.notes.append("符合全部需求的方式：" + ("、".join(ok) if ok else "無"))

    def bars(title, unit, key, scale=1.0):
        items = []
        for k, r in rows.items():
            tag = ("採用" if k == choice else "") + ("・" if k == choice and r["bad"] else "") + ("不符：" + "、".join(r["bad"]) if r["bad"] else "")
            items.append({"label": DRIVES[k], "value": round(r[key] * scale, 4), "share": None, **({"tag": tag} if tag else {})})
        return {"title": title, "unit": unit, "items": items}

    c.extra["bars"] = [bars("效率", "%", "eff", 100), bars("背隙", "″", "bl"), bars("扭轉剛性", "N·m/arcmin", "kt"),
                       bars("損失發熱", "W", "heat"), bars("轉盤最高轉速", "rpm", "rpm"), bars("相對成本", "", "cost")]
    return clean


DRIVE_FUNCS = {"tailstock": tailstock, "worm_gear": worm_gear, "backlash_gear": backlash_gear, "drive_compare": drive_compare}

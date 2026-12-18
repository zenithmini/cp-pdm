"""剛性與分度精度（P60）：扭轉剛性、傾覆剛性、分度誤差預算、ISO 230-2 量測評估。"""

from __future__ import annotations

import math
import re

import numpy as np

GROUP_STIFF = "剛性與精度"
ARCSEC = 180 / math.pi * 3600  # rad → ″
PALMGREN = 3.84e-5  # 線接觸 δ = 3.84×10⁻⁵·Q^0.9 ÷ L^0.8（mm）
MAX_ROWS = 500

STIFF_DEFAULTS = {
    "torsion_stiffness": {"fn_factor": 3.0},
    "tilt_stiffness": {},
    "index_budget": {},
    "iso230": {"min_runs": 5.0},
}
STIFF_LABELS = {
    "torsion_stiffness": {"fn_factor": "扭轉自然頻率 ÷ 伺服速度迴路頻寬下限"},
    "tilt_stiffness": {},
    "index_budget": {},
    "iso230": {"min_runs": "建議往返次數（少於時提醒）"},
}


def _f(key, label, unit="", default=None, required=True, kind="number", options=None, help="", show=None):
    return {"key": key, "label": label, "unit": unit, "default": default, "required": required, "type": kind,
            "options": options or [], "help": help, "show": show or {}}


def _opts(d: dict) -> list[dict]:
    return [{"value": k, "label": v} for k, v in d.items()]


KINDS = {"sys": "系統誤差", "rand": "隨機誤差"}
SAMPLE_ISO = """# 目標角度, 第1次正向, 第1次反向, 第2次正向, 第2次反向, …（偏差單位 ″）
0, 0.0, -1.2, 0.4, -0.8, -0.2, -1.0, 0.3, -1.1, 0.1, -0.9
45, 2.1, 0.6, 2.5, 1.0, 1.9, 0.8, 2.3, 0.9, 2.2, 0.7
90, 3.0, 1.4, 3.4, 1.8, 2.8, 1.5, 3.1, 1.6, 3.2, 1.7
135, 1.5, -0.2, 1.8, 0.1, 1.2, -0.4, 1.6, 0.0, 1.4, -0.1
180, -0.8, -2.4, -0.5, -2.0, -1.0, -2.6, -0.7, -2.2, -0.6, -2.3
225, -2.2, -3.6, -1.9, -3.3, -2.5, -3.9, -2.0, -3.5, -2.1, -3.4
270, -1.0, -2.6, -0.6, -2.2, -1.2, -2.8, -0.9, -2.4, -0.8, -2.5
315, 0.6, -0.9, 0.9, -0.6, 0.4, -1.1, 0.7, -0.8, 0.5, -0.7"""

STIFF_TOOLS = {
    "torsion_stiffness": {
        "label": "扭轉剛性與分度偏移", "group": GROUP_STIFF,
        "standard": "Palmgren 線接觸剛性、串聯彈簧；fn = √(K/J) ÷ 2π",
        "fields": [
            _f("z", "轉塔滾子數 Z", "顆", 24), _f("turret_r", "滾子節圓半徑 R", "mm", 80),
            _f("engaged", "同時受力滾子數", "顆", 2), _f("pressure_angle", "壓力角", "°", 0, help="可從滾齒凸輪紀錄帶入"),
            _f("preload", "每顆滾子預壓力", "N", 1500, required=False, help="沒有預壓時以切削扭矩換算的滾子力計算"),
            _f("roller_d", "滾子外徑", "mm", 30), _f("roller_w", "滾子有效寬度", "mm", 14),
            _f("contact", "滾子接觸剛性", kind="select", default="hertz",
               options=_opts({"hertz": "依 Hertz 線接觸估算（Palmgren）", "direct": "直接填型錄值"})),
            _f("roller_k", "每顆滾子接觸剛性", "N/μm", None, required=False, show={"contact": ["direct"]}),
            _f("roller_bearing_k", "滾子內部軸承剛性", "N/μm", None, required=False, help="凸輪從動滾子本身的徑向剛性，串聯；空白不計"),
            _f("ratio", "凸輪減速比 i", "", 24, help="凸輪軸扭轉與馬達側剛性 × i² 反映到轉盤側"),
            _f("shaft_d", "凸輪軸扭轉段直徑", "mm", 40), _f("shaft_l", "凸輪軸扭轉段長度", "mm", 120,
                                                       help="從聯軸器到凸輪中央的長度"),
            _f("shear_g", "剪力彈性係數 G", "GPa", 79),
            _f("coupling_k", "聯軸器扭轉剛性", "N·m/rad", None, required=False),
            _f("ratio2", "前段減速比", "", 1),
            _f("table_k", "轉盤本體扭轉剛性", "N·m/rad", None, required=False, help="有 FEM 或量測值時填"),
            _f("cut_t", "加工時切削扭矩（轉盤側）", "N·m", 250, help="可從馬達選型紀錄帶入"),
            _f("load_j", "轉盤側總慣量", "kg·m²", 1.0, help="可從馬達選型紀錄帶入"),
            _f("servo_bw", "伺服速度迴路頻寬", "Hz", None, required=False),
            _f("allow_arcsec", "容許角度偏移", "″", 10), _f("work_r", "工件半徑", "mm", 150),
            _f("allow_um", "工件處容許位移", "μm", 10),
        ],
    },
    "tilt_stiffness": {
        "label": "傾覆剛性", "group": GROUP_STIFF, "standard": "主軸承力矩剛性（型錄值）與軸向、徑向剛性",
        "fields": [
            _f("km", "主軸承力矩剛性", "N·m/arcmin", 3000, help="交叉滾子軸承型錄的力矩剛性"),
            _f("km_extra", "夾緊面或本體附加力矩剛性", "N·m/arcmin", None, required=False, help="串聯；空白不計"),
            _f("ka", "主軸承軸向剛性", "N/μm", None, required=False), _f("kr", "主軸承徑向剛性", "N/μm", None, required=False),
            _f("moment", "傾覆力矩 M", "N·m", 500, help="可從主軸承紀錄帶入"),
            _f("fa", "軸向負荷 Fa", "N", 2000, required=False), _f("fr", "徑向負荷 Fr", "N", 3000, required=False),
            _f("work_h", "工件高度（離軸承中心面）", "mm", 150), _f("work_r", "工件半徑", "mm", 150),
            _f("allow_um", "容許位移", "μm", 10),
        ],
    },
    "index_budget": {
        "label": "分度精度誤差預算", "group": GROUP_STIFF, "standard": "誤差項 RSS 與最壞情況合成",
        "fields": [
            _f("turret_r", "滾子節圓半徑 R", "mm", 80, help="μm 誤差換算角度用"),
            _f("pitch_err", "凸輪節距誤差", "″", 3), _f("cum_err", "凸輪累積誤差", "″", 6),
            _f("roller_dia", "滾子外徑差", "μm", 2, required=False), _f("roller_runout", "滾子軸承跳動", "μm", 2, required=False),
            _f("eccentric", "轉塔偏心", "μm", 3, required=False), _f("bearing_runout", "主軸承跳動", "μm", 2, required=False),
            _f("backlash", "背隙", "″", 0, required=False, help="有預壓時填 0"),
            _f("thermal", "熱變位", "″", 2, required=False),
            _f("encoder_ppr", "編碼器每轉脈波數", "p/rev", 1048576, required=False, help="馬達端；空白不計"),
            _f("ratio_total", "總減速比", "", 24, required=False),
            _f("torsion", "加工時扭轉偏移", "″", 0, required=False, help="可從扭轉剛性紀錄帶入"),
            _f("other", "其他", "″", 0, required=False),
            _f("other_kind", "其他的類別", kind="select", default="sys", options=_opts(KINDS)),
            _f("acc_spec", "分度精度規格 ±", "″", 20), _f("rep_spec", "重複精度規格 ±", "″", 10),
        ],
    },
    "iso230": {
        "label": "分度精度量測評估（ISO 230-2）", "group": GROUP_STIFF, "standard": "ISO 230-2:2014 旋轉軸定位精度",
        "fields": [
            _f("data", "量測資料", kind="textarea", default=SAMPLE_ISO,
               help="每列：目標角度, 第1次正向, 第1次反向, 第2次正向, 第2次反向, …（偏差 ″）；# 開頭為註解；可上傳 CSV／TXT"),
            _f("spec_a", "定位精度 A 規格", "″", 15), _f("spec_r", "重複精度 R 規格", "″", 6),
        ],
    },
}


def _helpers():
    from app.services.mech_calc import _choice, _num, fail

    return _num, _choice, fail


def _bars(c, title: str, unit: str, items: list[tuple[str, float]], *, share=True, sort=True):
    tot = sum(v for _, v in items) or 1.0
    rows = [{"label": k, "value": round(v, 4), "share": round(v / tot * 100, 1) if share else None} for k, v in items]
    if sort:
        rows.sort(key=lambda r: -r["value"])
    c.extra.setdefault("bars", []).append({"title": title, "unit": unit, "items": rows})


# ---------------------------------------------------------------- 扭轉剛性


def palmgren_k(q: float, length: float) -> float:
    """Palmgren 線接觸在負荷 q（N）的切線剛性，N/μm。"""
    return q**0.1 * length**0.8 / (0.9 * PALMGREN) / 1000


def torsion_stiffness(x: dict, cfg: dict, c) -> dict:
    _num, _choice, fail = _helpers()
    z = _num(x, "z", "轉塔滾子數")
    rr, n = _num(x, "turret_r", "滾子節圓半徑"), _num(x, "engaged", "同時受力滾子數")
    alpha = _num(x, "pressure_angle", "壓力角", allow_zero=True)
    if alpha >= 60:
        fail(422, "壓力角要小於 60°")
    pre = _num(x, "preload", "預壓力", required=False, allow_zero=True) or 0.0
    rd, rw = _num(x, "roller_d", "滾子外徑"), _num(x, "roller_w", "滾子有效寬度")
    mode = _choice(x, "contact", "滾子接觸剛性", ("hertz", "direct"))
    kb = _num(x, "roller_bearing_k", "滾子內部軸承剛性", required=False)
    i = _num(x, "ratio", "凸輪減速比")
    sd, sl, g = _num(x, "shaft_d", "凸輪軸直徑"), _num(x, "shaft_l", "凸輪軸長度"), _num(x, "shear_g", "剪力彈性係數")
    kc = _num(x, "coupling_k", "聯軸器扭轉剛性", required=False)
    i2 = _num(x, "ratio2", "前段減速比")
    kt = _num(x, "table_k", "轉盤本體扭轉剛性", required=False)
    t = _num(x, "cut_t", "切削扭矩", allow_zero=True)
    jl = _num(x, "load_j", "轉盤側總慣量")
    bw = _num(x, "servo_bw", "伺服頻寬", required=False)
    a_allow, wr, u_allow = _num(x, "allow_arcsec", "容許角度偏移"), _num(x, "work_r", "工件半徑"), _num(x, "allow_um", "容許位移")
    cos = math.cos(math.radians(alpha))

    if mode == "direct":
        k_c = _num(x, "roller_k", "每顆滾子接觸剛性")
        src = "型錄值"
    else:
        q = pre if pre > 0 else t * 1000 / (rr * n) / cos
        if q <= 0:
            fail(422, "沒有預壓時請填切削扭矩，才能估算接觸剛性")
        c.out("q", "估算接觸剛性用的滾子負荷", q, "N", "預壓；沒有預壓時 T ÷ (R·受力數) ÷ cos α", 0)
        k_c = c.out("k_contact", "每顆滾子接觸剛性", palmgren_k(q, rw), "N/μm", "Q^0.1·L^0.8 ÷ (0.9 × 3.84×10⁻⁵)（Palmgren）", 1)
        src = "Palmgren"
    k_r = 1 / (1 / k_c + (1 / kb if kb else 0))
    if kb:
        c.out("k_roller", "每顆滾子合成剛性", k_r, "N/μm", "接觸與滾子軸承串聯", 1)
    parts = []
    k1 = c.out("k_rollers", "滾子部扭轉剛性（轉盤側）", k_r * 1e6 * n * (rr / 1000) ** 2 * cos**2, "N·m/rad",
               f"k·受力數·R²·cos²α（{src}）", 0)
    parts.append(("凸輪與滾子接觸", k1))
    ip = math.pi * (sd / 1000) ** 4 / 32
    ks = c.out("k_shaft", "凸輪軸扭轉剛性（轉盤側）", g * 1e9 * ip / (sl / 1000) * i**2, "N·m/rad", "G·πd⁴/32 ÷ L × i²", 0)
    parts.append(("凸輪軸扭轉", ks))
    if kc:
        parts.append(("聯軸器", c.out("k_coupling", "聯軸器扭轉剛性（轉盤側）", kc * (i * i2) ** 2, "N·m/rad", "K聯 × (i·i₂)²", 0)))
    if kt:
        parts.append(("轉盤本體", kt))
    k = c.out("k_total", "總扭轉剛性（轉盤側）", 1 / sum(1 / v for _, v in parts), "N·m/rad", "1/K = Σ 1/Kᵢ（串聯）", 0)
    c.out("k_total_arcmin", "總扭轉剛性", k / (ARCSEC / 60), "N·m/arcmin", "K ÷ 3437.7", 1)
    dth = t / k
    da = c.out("defl_arcsec", "加工時扭轉偏移", dth * ARCSEC, "″", "T ÷ K", 2)
    du = c.out("defl_um", "工件半徑處位移", dth * wr * 1000, "μm", "r·Δθ", 2)
    fn = c.out("fn", "扭轉自然頻率", math.sqrt(k / jl) / (2 * math.pi), "Hz", "√(K/J) ÷ 2π", 1)
    c.check("加工時扭轉偏移", da, "<=", a_allow, "″")
    c.check("工件處位移", du, "<=", u_allow, "μm")
    if bw:
        c.check("扭轉自然頻率 ÷ 伺服頻寬", fn / bw, ">=", cfg["fn_factor"], "", "太低時伺服增益提不高，加工容易振動")
    _bars(c, "各部扭轉偏移（加工時切削扭矩）", "″", [(name, t / kv * ARCSEC) for name, kv in parts])
    weakest = max(parts, key=lambda p: 1 / p[1])[0]
    c.notes.append(f"最軟的是「{weakest}」，提高剛性從這裡著手效果最大")
    if src == "Palmgren":
        c.notes.append("Palmgren 估算只含滾子與凸輪的接觸變形，凸輪面與滾子軸承變形請以型錄或實測修正")
    return {"z": z, "turret_r": rr, "engaged": n, "pressure_angle": alpha, "preload": pre, "roller_d": rd, "roller_w": rw,
            "contact": mode, "roller_k": k_c if mode == "direct" else None, "roller_bearing_k": kb, "ratio": i,
            "shaft_d": sd, "shaft_l": sl, "shear_g": g, "coupling_k": kc, "ratio2": i2, "table_k": kt, "cut_t": t, "load_j": jl,
            "servo_bw": bw, "allow_arcsec": a_allow, "work_r": wr, "allow_um": u_allow}


# ---------------------------------------------------------------- 傾覆剛性


def tilt_stiffness(x: dict, cfg: dict, c) -> dict:
    _num, _, _ = _helpers()
    km = _num(x, "km", "主軸承力矩剛性")
    kx = _num(x, "km_extra", "附加力矩剛性", required=False)
    ka, kr = _num(x, "ka", "軸向剛性", required=False), _num(x, "kr", "徑向剛性", required=False)
    m = _num(x, "moment", "傾覆力矩", allow_zero=True)
    fa = _num(x, "fa", "軸向負荷", required=False, allow_zero=True) or 0.0
    fr = _num(x, "fr", "徑向負荷", required=False, allow_zero=True) or 0.0
    h, r, allow = _num(x, "work_h", "工件高度", allow_zero=True), _num(x, "work_r", "工件半徑", allow_zero=True), _num(x, "allow_um", "容許位移")
    k = c.out("km_total", "合成力矩剛性", 1 / (1 / km + (1 / kx if kx else 0)), "N·m/arcmin", "串聯" if kx else "主軸承", 1)
    tmin = m / k
    c.out("tilt_arcsec", "傾斜角", tmin * 60, "″", "M ÷ K_M", 2)
    th = tmin / 60 * math.pi / 180
    dh_t = c.out("dh_tilt", "傾斜造成的水平位移", th * h * 1000, "μm", "θ·H", 2)
    da_t = c.out("da_tilt", "傾斜造成的軸向位移（工件外緣）", th * r * 1000, "μm", "θ·r", 2)
    dr = c.out("dr", "徑向位移", fr / kr, "μm", "Fr ÷ K_r", 2) if kr else 0.0
    da = c.out("da", "軸向下沉", fa / ka, "μm", "Fa ÷ K_a", 2) if ka else 0.0
    h_tot = c.out("dh_total", "工件水平位移", dh_t + dr, "μm", "θ·H + Fr ÷ K_r", 2)
    a_tot = c.out("da_total", "工件軸向位移", da_t + da, "μm", "θ·r + Fa ÷ K_a", 2)
    c.check("工件水平位移", h_tot, "<=", allow, "μm")
    c.check("工件軸向位移", a_tot, "<=", allow, "μm")
    items = [("傾斜 × 工件高度", dh_t), ("傾斜 × 工件半徑", da_t)]
    if kr:
        items.append(("徑向位移", dr))
    if ka:
        items.append(("軸向下沉", da))
    _bars(c, "位移組成", "μm", items)
    if not (ka and kr):
        c.notes.append("沒有填軸向或徑向剛性時，該方向只計傾斜造成的位移")
    return {"km": km, "km_extra": kx, "ka": ka, "kr": kr, "moment": m, "fa": fa, "fr": fr, "work_h": h, "work_r": r, "allow_um": allow}


# ---------------------------------------------------------------- 誤差預算


BUDGET_ITEMS = [  # (欄位, 名稱, 單位, 類別)
    ("pitch_err", "凸輪節距誤差", "″", "sys"), ("cum_err", "凸輪累積誤差", "″", "sys"),
    ("roller_dia", "滾子外徑差", "μm", "sys"), ("roller_runout", "滾子軸承跳動", "μm", "rand"),
    ("eccentric", "轉塔偏心", "μm", "sys"), ("bearing_runout", "主軸承跳動", "μm", "rand"),
    ("backlash", "背隙", "″", "rand"), ("thermal", "熱變位", "″", "rand"), ("torsion", "加工時扭轉偏移", "″", "rand"),
]


def index_budget(x: dict, cfg: dict, c) -> dict:
    _num, _choice, _ = _helpers()
    rr = _num(x, "turret_r", "滾子節圓半徑")
    clean: dict = {"turret_r": rr}
    rows: list[tuple[str, float, str]] = []
    for key, label, unit, kind in BUDGET_ITEMS:
        v = _num(x, key, label, required=key in ("pitch_err", "cum_err"), allow_zero=True) or 0.0
        clean[key] = v
        rows.append((label, v / rr * ARCSEC / 1000 if unit == "μm" else v, kind))
    ppr = _num(x, "encoder_ppr", "編碼器每轉脈波數", required=False)
    it = _num(x, "ratio_total", "總減速比", required=False)
    clean.update({"encoder_ppr": ppr, "ratio_total": it})
    if ppr and it:
        rows.append(("編碼器解析度", c.out("resolution", "轉盤側解析度", 1296000 / (ppr * it), "″", "360 × 3600 ÷ (脈波數 × 總減速比)", 4), "rand"))
    other = _num(x, "other", "其他", required=False, allow_zero=True) or 0.0
    ok = _choice(x, "other_kind", "其他的類別", KINDS)
    clean.update({"other": other, "other_kind": ok})
    if other:
        rows.append(("其他", other, ok))
    acc, rep = _num(x, "acc_spec", "分度精度規格"), _num(x, "rep_spec", "重複精度規格")
    clean.update({"acc_spec": acc, "rep_spec": rep})
    for key, label, unit, _k in BUDGET_ITEMS:
        if unit == "μm" and clean[key]:
            c.out(f"{key}_arcsec", f"{label}換算", clean[key] / rr * ARCSEC / 1000, "″", "μm ÷ R（rad）× 206265", 2)
    worst = c.out("worst", "最壞情況", sum(abs(v) for _, v, _ in rows), "″", "Σ|eᵢ|", 2)
    rss = c.out("rss", "預估分度精度（RSS）", math.sqrt(sum(v * v for _, v, _ in rows)), "″", "√Σeᵢ²", 2)
    rep_e = c.out("repeat", "預估重複精度（隨機項 RSS）", math.sqrt(sum(v * v for _, v, k in rows if k == "rand")), "″", "√Σe²（隨機誤差）", 2)
    c.check("預估分度精度（RSS）", rss, "<=", acc, "″", "與規格 ± 值比較")
    c.check("預估重複精度", rep_e, "<=", rep, "″")
    if worst > acc:
        c.notes.append(f"最壞情況 {worst:.1f}″ 超過規格 ±{acc:g}″；各項同時最大的機率低，但請確認主要誤差項")
    tot = sum(v * v for _, v, _ in rows) or 1.0
    big = max(rows, key=lambda r: abs(r[1]))
    c.notes.append(f"最大誤差項是「{big[0]}」，占 RSS 平方和的 {big[1] ** 2 / tot * 100:.0f}%")
    c.extra["bars"] = [{"title": "誤差項（占 RSS 平方和比例）", "unit": "″", "items": sorted(
        [{"label": n, "value": round(abs(v), 4), "share": round(v * v / tot * 100, 1), "tag": KINDS[k]} for n, v, k in rows if v],
        key=lambda r: -r["value"])}]
    return clean


# ---------------------------------------------------------------- ISO 230-2


def parse_iso(text: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """回傳 (目標, 正向 [位置×次], 反向 [位置×次])。"""
    _, _, fail = _helpers()
    rows = []
    for ln, line in enumerate(str(text or "").splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        parts = [p for p in re.split(r"[,\t;\s]+", s) if p]
        try:
            vals = [float(p) for p in parts]
        except ValueError:
            if not rows:  # 標題列
                continue
            fail(422, f"量測資料第 {ln} 行有非數字")
        if any(not math.isfinite(v) for v in vals):
            fail(422, f"量測資料第 {ln} 行有非數字")
        rows.append((ln, vals))
    if len(rows) < 2:
        fail(422, "量測資料至少要 2 個目標位置")
    if len(rows) > MAX_ROWS:
        fail(422, f"量測資料最多 {MAX_ROWS} 個目標位置")
    width = len(rows[0][1])
    if width < 5 or (width - 1) % 2:
        fail(422, "每列要有目標角度與成對的正向、反向偏差，至少 2 次往返")
    for ln, v in rows:
        if len(v) != width:
            fail(422, f"量測資料第 {ln} 行欄數與第一列不同")
    a = np.array([v for _, v in rows])
    if len(set(a[:, 0])) != len(a):
        fail(422, "目標角度不能重複")
    a = a[np.argsort(a[:, 0])]
    return a[:, 0], a[:, 1::2], a[:, 2::2]


def iso230_eval(tgt: np.ndarray, up: np.ndarray, dn: np.ndarray) -> dict:
    mu, md = up.mean(axis=1), dn.mean(axis=1)
    su, sd = up.std(axis=1, ddof=1), dn.std(axis=1, ddof=1)
    b = mu - md
    ru, rd = 4 * su, 4 * sd
    ri = np.maximum.reduce([2 * su + 2 * sd + np.abs(b), ru, rd])
    mean_bi = (mu + md) / 2
    return {
        "mu": mu, "md": md, "su": su, "sd": sd, "b": b, "ru": ru, "rd": rd, "ri": ri,
        "a": float(max((mu + 2 * su).max(), (md + 2 * sd).max()) - min((mu - 2 * su).min(), (md - 2 * sd).min())),
        "a_up": float((mu + 2 * su).max() - (mu - 2 * su).min()),
        "a_down": float((md + 2 * sd).max() - (md - 2 * sd).min()),
        "r": float(ri.max()), "r_up": float(ru.max()), "r_down": float(rd.max()),
        "b_max": float(np.abs(b).max()), "b_mean": float(b.mean()),
        "e": float(max(mu.max(), md.max()) - min(mu.min(), md.min())),
        "m": float(mean_bi.max() - mean_bi.min()),
    }


def iso230(x: dict, cfg: dict, c) -> dict:
    _num, _, _ = _helpers()
    data = str(x.get("data") or "")
    tgt, up, dn = parse_iso(data)
    spec_a, spec_r = _num(x, "spec_a", "定位精度規格"), _num(x, "spec_r", "重複精度規格")
    r = iso230_eval(tgt, up, dn)
    runs = up.shape[1]
    c.out("targets", "目標位置數", len(tgt), "點", "", 0)
    c.out("runs", "往返次數", runs, "次", "", 0)
    a = c.out("a", "雙向定位精度 A", r["a"], "″", "max(x̄↑+2s↑, x̄↓+2s↓) − min(x̄↑−2s↑, x̄↓−2s↓)", 2)
    c.out("a_up", "單向定位精度 A↑", r["a_up"], "″", "max(x̄↑+2s↑) − min(x̄↑−2s↑)", 2)
    c.out("a_down", "單向定位精度 A↓", r["a_down"], "″", "max(x̄↓+2s↓) − min(x̄↓−2s↓)", 2)
    rr = c.out("r", "雙向重複精度 R", r["r"], "″", "max[2s↑+2s↓+|B|, R↑, R↓]", 2)
    c.out("r_up", "單向重複精度 R↑", r["r_up"], "″", "max 4s↑", 2)
    c.out("r_down", "單向重複精度 R↓", r["r_down"], "″", "max 4s↓", 2)
    c.out("b", "反向差 B", r["b_max"], "″", "max|x̄↑ − x̄↓|", 2)
    c.out("b_mean", "平均反向差 B̄", r["b_mean"], "″", "Σ(x̄↑ − x̄↓) ÷ m", 2)
    c.out("e", "雙向系統偏差 E", r["e"], "″", "max(x̄↑, x̄↓) − min(x̄↑, x̄↓)", 2)
    c.out("m", "平均雙向偏差 M", r["m"], "″", "max x̄ − min x̄（x̄ = (x̄↑ + x̄↓) ÷ 2）", 2)
    c.check("雙向定位精度 A", a, "<=", spec_a, "″")
    c.check("雙向重複精度 R", rr, "<=", spec_r, "″")
    if runs < cfg["min_runs"]:
        c.notes.append(f"只有 {runs} 次往返，ISO 230-2 建議每個目標位置量 {cfg['min_runs']:g} 次")
    rd = lambda arr: [round(float(v), 3) for v in arr]  # noqa: E731
    c.extra["iso230"] = {
        "targets": rd(tgt), "up": [rd(col) for col in up.T], "down": [rd(col) for col in dn.T],
        "mean_up": rd(r["mu"]), "mean_down": rd(r["md"]), "s_up": rd(r["su"]), "s_down": rd(r["sd"]),
        "b": rd(r["b"]), "r_i": rd(r["ri"]), "spec_a": spec_a,
    }
    return {"data": data.strip(), "spec_a": spec_a, "spec_r": spec_r}


STIFF_FUNCS = {"torsion_stiffness": torsion_stiffness, "tilt_stiffness": tilt_stiffness, "index_budget": index_budget, "iso230": iso230}

"""配合與公差（P56）：ISO 286-1／-2（JIS B 0401-1／-2）的偏差查表、孔軸配合、軸承內外圈公差與公司常用配合。

標準公差 IT1～IT18 與軸的基礎偏差直接內建表值（公式取整後和標準表不一致）；孔的基礎偏差依標準的換算規則：
A～H：EI = −es；J～N（IT8 以下）與 P～U（IT7 以下）：ES = −ei + Δ，Δ = ITn − IT(n−1)；JS：±IT/2。
範圍：公稱尺寸 1～500 mm；基礎偏差 a～u（v 以上、cd、ef、fg 少用，不內建）。單位一律 μm。
"""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import CommonFit, Role, User
from app.services import audit
from app.services.versioning import VersioningError

# 主區間上限（mm），用於 IT 值；區間為 (前一個, 上限]
MAIN = [3, 6, 10, 18, 30, 50, 80, 120, 180, 250, 315, 400, 500]
# 細分區間上限（mm），用於 a、b、c、r、s、t、u
FINE = [3, 6, 10, 14, 18, 24, 30, 40, 50, 65, 80, 100, 120, 140, 160, 180, 200, 225, 250, 280, 315, 355, 400, 450, 500]

# 標準公差 IT1～IT18（μm），ISO 286-1 表 1
IT = [
    [0.8, 1.2, 2, 3, 4, 6, 10, 14, 25, 40, 60, 100, 140, 250, 400, 600, 1000, 1400],
    [1, 1.5, 2.5, 4, 5, 8, 12, 18, 30, 48, 75, 120, 180, 300, 480, 750, 1200, 1800],
    [1, 1.5, 2.5, 4, 6, 9, 15, 22, 36, 58, 90, 150, 220, 360, 580, 900, 1500, 2200],
    [1.2, 2, 3, 5, 8, 11, 18, 27, 43, 70, 110, 180, 270, 430, 700, 1100, 1800, 2700],
    [1.5, 2.5, 4, 6, 9, 13, 21, 33, 52, 84, 130, 210, 330, 520, 840, 1300, 2100, 3300],
    [1.5, 2.5, 4, 7, 11, 16, 25, 39, 62, 100, 160, 250, 390, 620, 1000, 1600, 2500, 3900],
    [2, 3, 5, 8, 13, 19, 30, 46, 74, 120, 190, 300, 460, 740, 1200, 1900, 3000, 4600],
    [2.5, 4, 6, 10, 15, 22, 35, 54, 87, 140, 220, 350, 540, 870, 1400, 2200, 3500, 5400],
    [3.5, 5, 8, 12, 18, 25, 40, 63, 100, 160, 250, 400, 630, 1000, 1600, 2500, 4000, 6300],
    [4.5, 7, 10, 14, 20, 29, 46, 72, 115, 185, 290, 460, 720, 1150, 1850, 2900, 4600, 7200],
    [6, 8, 12, 16, 23, 32, 52, 81, 130, 210, 320, 520, 810, 1300, 2100, 3200, 5200, 8100],
    [7, 9, 13, 18, 25, 36, 57, 89, 140, 230, 360, 570, 890, 1400, 2300, 3600, 5700, 8900],
    [8, 10, 15, 20, 27, 40, 63, 97, 155, 250, 400, 630, 970, 1550, 2500, 4000, 6300, 9700],
]

# 軸的上偏差 es（a～h，μm）；a、b、c 依細分區間，其他依主區間
ES_FINE = {
    "a": [-270, -270, -280, -290, -290, -300, -300, -310, -320, -340, -360, -380, -410, -460, -520, -580, -660, -740, -820, -920, -1050,
          -1200, -1350, -1500, -1650],
    "b": [-140, -140, -150, -150, -150, -160, -160, -170, -180, -190, -200, -220, -240, -260, -280, -310, -340, -380, -420, -480, -540,
          -600, -680, -760, -840],
    "c": [-60, -70, -80, -95, -95, -110, -110, -120, -130, -140, -150, -170, -180, -200, -210, -230, -240, -260, -280, -300, -330,
          -360, -400, -440, -480],
}
ES_MAIN = {
    "d": [-20, -30, -40, -50, -65, -80, -100, -120, -145, -170, -190, -210, -230],
    "e": [-14, -20, -25, -32, -40, -50, -60, -72, -85, -100, -110, -125, -135],
    "f": [-6, -10, -13, -16, -20, -25, -30, -36, -43, -50, -56, -62, -68],
    "g": [-2, -4, -5, -6, -7, -9, -10, -12, -14, -15, -17, -18, -20],
    "h": [0] * 13,
}
# 軸的下偏差 ei（k～u，μm）；k 為 IT4～IT7 的值（IT3 以下、IT8 以上為 0）
EI_MAIN = {
    "k": [0, 1, 1, 1, 2, 2, 2, 3, 3, 4, 4, 4, 5],
    "m": [2, 4, 6, 7, 8, 9, 11, 13, 15, 17, 20, 21, 23],
    "n": [4, 8, 10, 12, 15, 17, 20, 23, 27, 31, 34, 37, 40],
    "p": [6, 12, 15, 18, 22, 26, 32, 37, 43, 50, 56, 62, 68],
}
EI_FINE = {
    "r": [10, 15, 19, 23, 23, 28, 28, 34, 34, 41, 43, 51, 54, 63, 65, 68, 77, 80, 84, 94, 98, 108, 114, 126, 132],
    "s": [14, 19, 23, 28, 28, 35, 35, 43, 43, 53, 59, 71, 79, 92, 100, 108, 122, 130, 140, 158, 170, 190, 208, 232, 252],
    "t": [None, None, None, None, None, None, 41, 48, 54, 66, 75, 91, 104, 122, 134, 146, 166, 180, 196, 218, 240, 268, 294, 330, 360],
    "u": [18, 23, 28, 33, 33, 41, 48, 60, 70, 87, 102, 124, 144, 170, 190, 210, 236, 258, 284, 315, 350, 390, 435, 490, 540],
}
# j 軸的下偏差（IT5／IT6、IT7、IT8），j8 只有 3 mm 以下
J_SHAFT = [(-2, -4, -6), (-2, -4, None), (-2, -5, None), (-3, -6, None), (-4, -8, None), (-5, -10, None), (-7, -12, None),
           (-9, -15, None), (-11, -18, None), (-13, -21, None), (-16, -26, None), (-18, -28, None), (-20, -32, None)]
# J 孔的上偏差（J6、J7、J8）
J_HOLE = [(2, 4, 6), (5, 6, 10), (5, 8, 12), (6, 10, 15), (8, 12, 20), (10, 14, 24), (13, 18, 28), (16, 22, 34), (18, 26, 41),
          (22, 30, 47), (25, 36, 55), (29, 39, 60), (33, 43, 66)]

SHAFT_LETTERS = ["a", "b", "c", "d", "e", "f", "g", "h", "js", "j", "k", "m", "n", "p", "r", "s", "t", "u"]
HOLE_LETTERS = [x.upper() for x in SHAFT_LETTERS]
MIN_SIZE, MAX_SIZE = 1.0, 500.0
RE_CODE = re.compile(r"^(js|JS|[a-hjkmnprstu]|[A-HJKMNPRSTU])(\d{1,2})$")


def fail(status: int, msg: str):
    raise VersioningError(status, msg)


def _idx(bounds: list[int], size: float) -> int:
    for i, b in enumerate(bounds):
        if size <= b:
            return i
    fail(422, f"公稱尺寸超過 {MAX_SIZE:g} mm")


def _size(size) -> float:
    try:
        s = float(size)
    except (TypeError, ValueError):
        fail(422, "公稱尺寸要填數字")
    if not MIN_SIZE <= s <= MAX_SIZE:
        fail(422, f"公稱尺寸要在 {MIN_SIZE:g}～{MAX_SIZE:g} mm（ISO 286 表值範圍）")
    return s


# ---------------------------------------------------------------- 一般公差（JIS B 0405／ISO 2768-1，長度尺寸，±mm）
GENERAL_BOUNDS = [3, 6, 30, 120, 400, 1000, 2000, 4000]  # 區間上限，下限 0.5 mm
GENERAL = {
    "f": [0.05, 0.05, 0.1, 0.15, 0.2, 0.3, 0.5, None],
    "m": [0.1, 0.1, 0.2, 0.3, 0.5, 0.8, 1.2, 2.0],
    "c": [0.2, 0.3, 0.5, 0.8, 1.2, 2.0, 3.0, 4.0],
    "v": [None, 0.5, 1.0, 1.5, 2.5, 4.0, 6.0, 8.0],
}
GENERAL_LABELS = {"f": "精級 f", "m": "中級 m", "c": "粗級 c", "v": "極粗級 v"}


def general_tol(size, cls: str) -> float:
    """一般公差（JIS B 0405／ISO 2768-1）長度尺寸的容許差 ±（mm）。"""
    if cls not in GENERAL:
        fail(422, "一般公差等級要是 f、m、c 或 v")
    try:
        s = abs(float(size))
    except (TypeError, ValueError):
        fail(422, "公稱尺寸要填數字")
    if s < 0.5:
        fail(422, "0.5 mm 以下的尺寸沒有一般公差，請直接標註公差")
    for b, v in zip(GENERAL_BOUNDS, GENERAL[cls]):
        if s <= b:
            if v is None:
                fail(422, f"{GENERAL_LABELS[cls]}沒有規定 {s:g} mm 的一般公差")
            return v
    fail(422, "一般公差只規定到 4000 mm")


def it_value(size: float, grade: int) -> float:
    if not 1 <= grade <= 18:
        fail(422, "公差等級要在 IT1～IT18")
    return IT[_idx(MAIN, size)][grade - 1]


def split(code: str) -> tuple[str, int]:
    m = RE_CODE.match(str(code or "").strip())
    if not m:
        fail(422, f"公差記號「{code}」不正確（例：H7、g6、JS7；孔用大寫、軸用小寫）")
    return m.group(1), int(m.group(2))


def _shaft_dev(s: float, letter: str, g: int) -> tuple[float, float, float]:
    """回傳 (es, ei, 基礎偏差)。"""
    it = it_value(s, g)
    mi, fi = _idx(MAIN, s), _idx(FINE, s)
    if letter in ("a", "b") and s <= 1:
        fail(422, "a、b 只用在 1 mm 以上")
    if letter in ES_FINE or letter in ES_MAIN:
        es = ES_FINE[letter][fi] if letter in ES_FINE else ES_MAIN[letter][mi]
        return es, es - it, es
    if letter == "js":
        half = it / 2
        if 7 <= g <= 11 and float(it).is_integer() and int(it) % 2:
            half = (it - 1) / 2  # ISO 286-2：IT7～IT11 的 IT 值為奇數時取下方偶數
        return half, -half, 0
    if letter == "j":
        col = {5: 0, 6: 0, 7: 1, 8: 2}.get(g)
        ei = J_SHAFT[mi][col] if col is not None else None
        if ei is None:
            fail(422, f"j{g} 不是標準公差帶（j 只有 j5、j6、j7，3 mm 以下另有 j8）")
        return ei + it, ei, ei
    if letter == "k":
        ei = EI_MAIN["k"][mi] if 4 <= g <= 7 else 0
    elif letter in EI_MAIN:
        ei = EI_MAIN[letter][mi]
    else:
        ei = EI_FINE[letter][fi]
        if ei is None:
            fail(422, f"{letter} 只用在 24 mm 以上")
    return ei + it, ei, ei


def _delta(s: float, g: int) -> float:
    if s <= 3:
        return 0
    if g < 3:
        fail(422, "IT3 以下的 K～U 孔不在內建範圍")
    return it_value(s, g) - it_value(s, g - 1)


def _hole_dev(s: float, letter: str, g: int) -> tuple[float, float, float]:
    """回傳 (ES, EI, 基礎偏差)。"""
    it = it_value(s, g)
    mi = _idx(MAIN, s)
    low = letter.lower()
    if low in ES_FINE or low in ES_MAIN:
        ei = -_shaft_dev(s, low, g)[0]
        return ei + it, ei, ei
    if letter == "JS":
        es, ei, _ = _shaft_dev(s, "js", g)
        return es, ei, 0
    if letter == "J":
        if g not in (6, 7, 8):
            fail(422, f"J{g} 不是標準公差帶（J 只有 J6、J7、J8）")
        es = J_HOLE[mi][g - 6]
        return es, es - it, es
    if letter == "K":
        es = -EI_MAIN["k"][mi] + _delta(s, g) if g <= 8 else 0
    elif letter == "M":
        es = -EI_MAIN["m"][mi] + (_delta(s, g) if g <= 8 else 0)
    elif letter == "N":
        es = -EI_MAIN["n"][mi] + _delta(s, g) if g <= 8 else 0
    else:  # P～U
        ei_shaft = _shaft_dev(s, low, max(g, 1))[1]
        es = -ei_shaft + (_delta(s, g) if g <= 7 else 0)
    return es, es - it, es


def deviation(size, code: str) -> dict:
    s = _size(size)
    letter, g = split(code)
    hole = letter[0].isupper()
    up, lo, fd = (_hole_dev if hole else _shaft_dev)(s, letter, g)
    return {"size": s, "code": f"{letter}{g}", "kind": "hole" if hole else "shaft", "it": it_value(s, g), "grade": g,
            "upper": round(up, 1), "lower": round(lo, 1), "fundamental": round(fd, 1),
            "max": round(s + up / 1000, 4), "min": round(s + lo / 1000, 4)}


def classify(max_clear: float, min_clear: float) -> str:
    if min_clear >= 0:
        return "clearance"
    if max_clear <= 0:
        return "interference"
    return "transition"


FIT_KINDS = {"clearance": "餘隙配合", "transition": "過渡配合", "interference": "干涉配合"}


def fit(size, hole: str, shaft: str) -> dict:
    h, sh = deviation(size, hole), deviation(size, shaft)
    if h["kind"] != "hole":
        fail(422, "孔的公差記號要用大寫（例：H7）")
    if sh["kind"] != "shaft":
        fail(422, "軸的公差記號要用小寫（例：g6）")
    mx = h["upper"] - sh["lower"]
    mn = h["lower"] - sh["upper"]
    kind = classify(mx, mn)
    system = "基孔制" if hole.startswith("H") else "基軸制" if shaft.startswith("h") else "非基準配合"
    return {"size": h["size"], "hole": h, "shaft": sh, "max_clearance": round(mx, 1), "min_clearance": round(mn, 1),
            "mean_clearance": round((mx + mn) / 2, 2), "kind": kind, "kind_label": FIT_KINDS[kind], "system": system}


_FW = str.maketrans("０１２３４５６７８９．／", "0123456789./")
RE_PARSE_PAIR = re.compile(r"(\d+(?:\.\d+)?)\s*(JS\d{1,2}|[A-HJKMNPRSTU]\d{1,2})\s*/\s*(js\d{1,2}|[a-hjkmnprstu]\d{1,2})(?![A-Za-z0-9])")
RE_PARSE_ONE = re.compile(r"(\d+(?:\.\d+)?)\s*(JS\d{1,2}|js\d{1,2}|[A-HJKMNPRSTUa-hjkmnprstu]\d{1,2})(?![A-Za-z0-9])")


def parse(text: str) -> dict:
    """「Ø20H7」「20 h6」「Ø50H7/k6」→ 尺寸與公差記號，附換算後的偏差。"""
    t = str(text or "").translate(_FW).replace("Ø", " ").replace("φ", " ").replace("⌀", " ").replace("ø", " ").strip()
    m = RE_PARSE_PAIR.search(t)
    if m:
        f = fit(m.group(1), m.group(2), m.group(3))
        return {"size": f["size"], "hole": m.group(2), "shaft": m.group(3), "fit": f}
    m = RE_PARSE_ONE.search(t)
    if not m:
        fail(422, f"看不懂「{text}」，請寫成 Ø20H7、20 h6 或 Ø50H7/k6")
    d = deviation(m.group(1), m.group(2))
    return {"size": d["size"], "code": d["code"], "deviation": d,
            "nominal": d["size"], "upper_tol": round(d["upper"] / 1000, 4), "lower_tol": round(d["lower"] / 1000, 4)}


def try_parse_tol(text) -> dict | None:
    """其他模組用：公稱欄寫「20H7」時換算公稱與上下公差（mm）；不是配合寫法回傳 None。"""
    if text is None or isinstance(text, (int, float)):
        return None
    s = str(text).strip()
    if not re.search(r"[A-Za-z]", s):
        return None
    try:
        r = parse(s)
    except VersioningError:
        return None
    return r if "code" in r else None


def table(size) -> dict:
    """一個尺寸下常用孔、軸公差帶（IT5～IT11）的偏差，給查表頁。"""
    s = _size(size)
    rows = []
    for letters, grades in ((HOLE_LETTERS, range(6, 12)), (SHAFT_LETTERS, range(5, 12))):
        for le in letters:
            for g in grades:
                try:
                    d = deviation(s, f"{le}{g}")
                except VersioningError:
                    continue
                rows.append({"code": d["code"], "kind": d["kind"], "upper": d["upper"], "lower": d["lower"]})
    return {"size": s, "it": {f"IT{g}": it_value(s, g) for g in range(1, 19)}, "rows": rows}


# ---------------------------------------------------------------- 滾動軸承內外圈公差（0 級，JIS B 1514／ISO 492）

BEARING_BORE = [(10, -8), (18, -8), (30, -10), (50, -12), (80, -15), (120, -20), (180, -25), (250, -30), (315, -35), (400, -40), (500, -45)]
BEARING_OD = [(18, -8), (30, -9), (50, -11), (80, -13), (120, -15), (150, -18), (180, -25), (250, -30), (315, -35), (400, -40),
              (500, -45)]


def bearing_ring(kind: str, dia: float) -> dict:
    """內圈內徑（bore）或外圈外徑（od）的平均直徑容許差 Δdmp／ΔDmp：上 0、下表值（μm）。"""
    tbl, lo_lim = (BEARING_BORE, 2.5) if kind == "bore" else (BEARING_OD, 6)
    if dia <= lo_lim:
        fail(422, "軸承尺寸太小，不在內建公差表範圍")
    for hi, lo in tbl:
        if dia <= hi:
            return {"upper": 0.0, "lower": float(lo)}
    fail(422, f"軸承尺寸超過 {tbl[-1][0]} mm，請依型錄填寫")


# ---------------------------------------------------------------- 公司常用配合


def common_fits(db: Session, active_only: bool = False) -> list[dict]:
    q = select(CommonFit).order_by(CommonFit.sort, CommonFit.id)
    if active_only:
        q = q.where(CommonFit.is_active.is_(True))
    out = []
    for r in db.scalars(q):
        try:
            k = fit(25, r.hole, r.shaft)["kind"]
        except VersioningError:
            k = None
        out.append({"id": r.id, "hole": r.hole, "shaft": r.shaft, "usage": r.usage, "sort": r.sort, "is_active": r.is_active,
                    "kind": k, "kind_label": FIT_KINDS.get(k, "")})
    return out


def _check_pair(hole: str, shaft: str) -> None:
    if split(hole)[0][0].islower():
        fail(422, "孔的公差記號要用大寫（例：H7）")
    if split(shaft)[0][0].isupper():
        fail(422, "軸的公差記號要用小寫（例：g6）")


def save_common(db: Session, user: User, data: dict, row: CommonFit | None = None) -> CommonFit:
    if user.role != Role.admin:
        fail(403, "只有管理員可以修改常用配合")
    hole, shaft = str(data.get("hole") or "").strip(), str(data.get("shaft") or "").strip()
    _check_pair(hole, shaft)
    new = row is None
    if new:
        row = CommonFit()
        db.add(row)
    row.hole, row.shaft = hole, shaft
    row.usage = str(data.get("usage") or "")[:255]
    row.sort = int(data.get("sort") or 0)
    row.is_active = bool(data.get("is_active", True))
    db.flush()
    audit.log(db, user, "common_fit_create" if new else "common_fit_update", "common_fit", row.id, fit=f"{hole}/{shaft}")
    return row


def delete_common(db: Session, user: User, row: CommonFit) -> None:
    if user.role != Role.admin:
        fail(403, "只有管理員可以修改常用配合")
    audit.log(db, user, "common_fit_delete", "common_fit", row.id, fit=f"{row.hole}/{row.shaft}")
    db.delete(row)
    db.flush()


def apply_to_row(r: dict) -> dict:
    """檢驗項目、尺寸鏈的公稱欄寫「20H7」時換算：公稱填尺寸，上下公差沒填時用 ISO 286 偏差（mm）。"""
    t = try_parse_tol(r.get("nominal"))
    if t is None:
        return r
    r = dict(r)
    r["nominal"] = t["nominal"]
    if r.get("upper_tol") in (None, "") and r.get("lower_tol") in (None, ""):
        r["upper_tol"], r["lower_tol"] = t["upper_tol"], t["lower_tol"]
    return r

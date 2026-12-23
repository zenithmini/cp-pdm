"""出貨精度檢驗報告（P97）。

- 機種（頂層組立）一份精度檢驗範本：項目、標準、容許值、量測方式；項目可設為選填
- 機台建立檢驗單時從範本複製項目；機台可以覆寫容許值（要寫原因，放寬的要核准人確認）
- 項目種類：
  - iso230：ISO 230-2 旋轉軸定位，目標角度 × 往返次數 × 正反向偏差，沿用 P60 `stiffness_tools.iso230_eval` 算 A、R、B
  - value：單一量測值（背隙、夾緊保持扭矩、噪音）與上下限比較
  - readings：多點讀值，TIR（最大−最小）或最大絕對值（端面偏轉、平面度、垂直度）
  - temp：空轉溫升，各感測器最高溫度−起始溫度，最後 30 分鐘變化 ≤ 1 °C 為穩定
  - stiffness：扭矩與角位移成對，最小平方斜率為扭轉剛性
- 完成 → 品保核准（沿用出貨文件包的核准人）；不合格要特採說明才能核准
- 報告 PDF 依機台出貨語言（繁中／英文／簡中、雙語），納入出貨文件包
"""

from __future__ import annotations

import io
import math
import re
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    Document,
    Gauge,
    Machine,
    PrecisionTemplate,
    PrecisionTemplateItem,
    PrecisionTest,
    PrecisionTestItem,
    Role,
    User,
    utcnow,
)
from app.services import audit, i18n
from app.services.versioning import VersioningError

GROUPS = {"index": "分度精度", "geometry": "幾何精度", "backlash": "背隙與剛性", "run": "運轉測試"}
KINDS = {"iso230": "ISO 230-2 定位與重複精度", "value": "單一量測值", "readings": "多點讀值", "temp": "溫升", "stiffness": "扭轉剛性"}
READ_MODES = {"tir": "TIR（最大−最小）", "absmax": "最大絕對值", "max": "最大值"}
ISO_UNITS = {"arcsec": 1.0, "deg": 3600.0, "mdeg": 3.6}  # 換算成角秒
STATUS = {"draft": "量測中", "completed": "待核准", "approved": "已核准", "cancelled": "已作廢"}
RESULTS = {"pass": "合格", "fail": "不合格", "deviation": "特採"}
SPEC_KEYS = ("spec_max", "spec_min", "spec_a", "spec_r", "spec_b")
LOOSER = {"spec_max": 1, "spec_a": 1, "spec_r": 1, "spec_b": 1, "spec_min": -1}  # 數值變大（或下限變小）為放寬
MAX_TARGETS = 72
MAX_RUNS = 10
MAX_POINTS = 500
EPS = 1e-9
REF_NOTE = "參考值，請依機種規格修改"

# 轉台常用項目：容許值是參考值（請依機種規格修改）
DEFAULT_ITEMS = [
    {"group": "index", "name": "分度定位與重複精度", "kind": "iso230", "unit": "″", "standard": "ISO 230-2",
     "method": "雷射干涉儀加旋轉軸校正器，目標角度 0～315° 每 45°，正反向各 5 次往返", "spec_a": 15, "spec_r": 4, "spec_b": 6,
     "params": {"targets": [0, 45, 90, 135, 180, 225, 270, 315], "runs": 5, "unit": "arcsec"}},
    {"group": "geometry", "name": "轉台面端面偏轉", "kind": "readings", "unit": "mm", "standard": "ISO 230-1／JIS B 6336",
     "method": "量表觸頭垂直轉台面、距外緣 10 mm，轉一圈讀 8 點", "spec_max": 0.01, "params": {"mode": "tir", "points": 8}},
    {"group": "geometry", "name": "中心孔徑向偏轉", "kind": "readings", "unit": "mm", "standard": "ISO 230-1／JIS B 6336",
     "method": "量表觸頭垂直中心孔內壁，轉一圈讀 8 點", "spec_max": 0.005, "params": {"mode": "tir", "points": 8}},
    {"group": "geometry", "name": "工作台面平面度", "kind": "readings", "unit": "mm", "standard": "ISO 230-1",
     "method": "平尺加量表或電子水平儀，依十字與對角線取點", "spec_max": 0.01, "params": {"mode": "tir", "points": 9}},
    {"group": "geometry", "name": "T 型槽與基準面平行度", "kind": "readings", "unit": "mm", "standard": "ISO 230-1", "required": False,
     "method": "量表沿 T 型槽側面移動全長", "spec_max": 0.015, "params": {"mode": "tir", "points": 5}},
    {"group": "geometry", "name": "傾斜軸對轉台軸垂直度", "kind": "readings", "unit": "mm", "standard": "ISO 230-1", "required": False,
     "method": "五軸轉台或搖擺頭：檢驗棒裝在轉台中心，傾斜軸在 ±90° 讀值，測長 100 mm", "spec_max": 0.01,
     "params": {"mode": "tir", "points": 2}},
    {"group": "backlash", "name": "背隙（未夾緊）", "kind": "value", "unit": "″", "standard": "ISO 230-2",
     "method": "未夾緊時正反向施加額定扭矩的 10%，讀角度差", "spec_max": 10},
    {"group": "backlash", "name": "扭轉剛性", "kind": "stiffness", "unit": "N·m/arcmin", "standard": "", "required": False,
     "method": "夾緊或伺服鎖定時分段加扭矩，讀角位移（arcmin）", "spec_min": 100, "params": {"disp_unit": "arcmin"}},
    {"group": "backlash", "name": "夾緊保持扭矩", "kind": "value", "unit": "N·m", "standard": "", "required": False,
     "method": "夾緊後加扭矩到滑動前的最大值", "spec_min": 500},
    {"group": "run", "name": "空轉溫升", "kind": "temp", "unit": "°C", "standard": "", "required": False,
     "method": "最高轉速 50% 連續運轉，每 15 分鐘記錄軸承座與馬達溫度，直到 30 分鐘內變化 ≤ 1 °C", "spec_max": 20,
     "params": {"sensors": ["軸承座", "馬達"], "window": 30, "stable": 1.0}},
    {"group": "run", "name": "噪音", "kind": "value", "unit": "dB(A)", "standard": "ISO 230-5", "required": False,
     "method": "距轉台 1 m、高 1.5 m，最高轉速空轉", "spec_max": 70},
]


def fail(status: int, message: str):
    raise VersioningError(status, message)


def today() -> date:
    from app.services import machines

    return machines.today()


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
        fail(403, "只有工程師、品保與管理員可以處理精度檢驗")


def can_approve(db: Session, user: User) -> bool:
    from app.services import ship_docs

    return ship_docs.can_approve(db, user)


# ---------------------------------------------------------------- 文字解析


_SPLIT = re.compile(r"[,\t;\s]+")
_UP = {"+", "↑", "f", "fwd", "forward", "up", "pos", "正", "正向"}
_DN = {"-", "−", "↓", "b", "bwd", "backward", "down", "neg", "反", "反向"}


def numbers(text: str, label: str = "量測資料") -> list[float]:
    """Excel 貼上或手打的一串數字（換行、Tab、逗號、空白分隔）。"""
    out = []
    for tok in _SPLIT.split(str(text or "").strip()):
        if not tok:
            continue
        v = _num(tok, label)
        out.append(v)
    if len(out) > MAX_POINTS:
        fail(422, f"{label}最多 {MAX_POINTS} 個數字")
    return out


def rows(text: str, label: str = "量測資料") -> list[list[float]]:
    """每行一列；第一行不是數字時當作標題略過。"""
    out = []
    for ln, line in enumerate(str(text or "").splitlines(), 1):
        parts = [p for p in _SPLIT.split(line.strip()) if p]
        if not parts:
            continue
        try:
            out.append([float(p) for p in parts])
        except ValueError:
            if not out:
                continue
            fail(422, f"{label}第 {ln} 行有非數字")
    if len(out) > MAX_POINTS:
        fail(422, f"{label}最多 {MAX_POINTS} 列")
    return out


def _dir(tok: str) -> int | None:
    t = tok.strip().lower()
    if t in _UP:
        return 1
    if t in _DN:
        return -1
    return None


def parse_iso_text(text: str, unit: str = "arcsec") -> dict:
    """ISO 230-2 資料轉成格子 {targets, up[目標][次], down[目標][次]}（單位換成角秒）。

    寬表：目標, 正1, 反1, 正2, 反2…（P60 的格式）
    長表：目標, 次數, 方向（+／−／↑／↓／fwd／bwd）, 偏差（雷射干涉儀軟體匯出常見的格式）
    """
    from app.services import stiffness_tools

    if unit not in ISO_UNITS:
        fail(422, "單位只能是角秒、度或毫度")
    k = ISO_UNITS[unit]
    lines = []
    for ln, line in enumerate(str(text or "").splitlines(), 1):
        parts = [p for p in _SPLIT.split(line.strip()) if p]
        if parts and not parts[0].startswith("#"):
            lines.append((ln, parts))
    long_rows = [(ln, p) for ln, p in lines if len(p) in (4, 5) and _dir(p[2]) is not None and _isnum(p[0]) and _isnum(p[1]) and _isnum(p[3])]
    if long_rows and len(long_rows) >= len([1 for _, p in lines if _isnum(p[0])]) * 0.9:
        cells: dict[tuple[float, int, int], float] = {}
        for ln, p in long_rows:
            key = (float(p[0]), int(float(p[1])), _dir(p[2]))
            if key in cells:
                fail(422, f"第 {ln} 行重複：目標 {p[0]} 第 {p[1]} 次 {p[2]}")
            cells[key] = float(p[3]) * k
        targets = sorted({t for t, _, _ in cells})
        runs = sorted({r for _, r, _ in cells})
        if len(targets) < 2:
            fail(422, "量測資料至少要 2 個目標位置")
        if len(targets) > MAX_TARGETS or len(runs) > MAX_RUNS:
            fail(422, f"最多 {MAX_TARGETS} 個目標位置、{MAX_RUNS} 次往返")
        up = [[cells.get((t, r, 1)) for r in runs] for t in targets]
        dn = [[cells.get((t, r, -1)) for r in runs] for t in targets]
        missing = sum(v is None for row in up + dn for v in row)
        if missing:
            fail(422, f"長表資料缺 {missing} 格（每個目標、每次往返都要有正向與反向）")
        return {"targets": targets, "up": up, "down": dn}
    tgt, up, dn = stiffness_tools.parse_iso(text)
    if len(tgt) > MAX_TARGETS or up.shape[1] > MAX_RUNS:
        fail(422, f"最多 {MAX_TARGETS} 個目標位置、{MAX_RUNS} 次往返")
    return {"targets": [float(t) for t in tgt], "up": (up * k).tolist(), "down": (dn * k).tolist()}


def _isnum(s: str) -> bool:
    try:
        float(s)
        return True
    except ValueError:
        return False


def blank_grid(params: dict) -> dict:
    targets = [float(t) for t in (params or {}).get("targets") or [0, 90, 180, 270]]
    runs = int((params or {}).get("runs") or 5)
    return {"targets": targets, "up": [[None] * runs for _ in targets], "down": [[None] * runs for _ in targets]}


def clean_grid(g: dict) -> dict:
    """平板逐格輸入：容許空格（量測中），數字檢查。"""
    if not isinstance(g, dict):
        fail(422, "ISO 230-2 資料格式不對")
    targets = [_num(t, "目標角度") for t in g.get("targets") or []]
    if len(targets) < 2 or any(t is None for t in targets):
        fail(422, "至少要 2 個目標角度")
    if len(set(targets)) != len(targets):
        fail(422, "目標角度不能重複")
    if len(targets) > MAX_TARGETS:
        fail(422, f"最多 {MAX_TARGETS} 個目標位置")
    out = {"targets": targets}
    for key in ("up", "down"):
        grid = g.get(key) or []
        if len(grid) != len(targets):
            fail(422, "每個目標角度都要有正向與反向的資料列")
        runs = {len(r) for r in grid}
        if len(runs) != 1 or not 2 <= runs.pop() <= MAX_RUNS:
            fail(422, f"每個目標的往返次數要相同，2～{MAX_RUNS} 次")
        out[key] = [[_num(v, "偏差") for v in r] for r in grid]
    if len(out["up"][0]) != len(out["down"][0]):
        fail(422, "正向與反向的次數要相同")
    return out


# ---------------------------------------------------------------- 計算與判定


def _cmp(v: float | None, lo: float | None, hi: float | None) -> str:
    if v is None:
        return ""
    if hi is not None and v > hi + EPS:
        return "fail"
    if lo is not None and v < lo - EPS:
        return "fail"
    return "pass"


def evaluate(it) -> tuple[dict | None, str]:
    """回傳（計算結果, 判定）。資料不完整時判定為空白。"""
    import numpy as np

    data = it.data or {}
    kind = it.kind
    if kind == "iso230":
        g = data.get("grid")
        if not g or any(v is None for k in ("up", "down") for row in g[k] for v in row):
            filled = sum(v is not None for k in ("up", "down") for row in (g or {}).get(k, []) for v in row)
            total = sum(len(row) for k in ("up", "down") for row in (g or {}).get(k, []))
            return ({"filled": filled, "total": total} if g else None), ""
        from app.services import stiffness_tools

        tgt = np.array(g["targets"], dtype=float)
        order = np.argsort(tgt)
        up = np.array(g["up"], dtype=float)[order]
        dn = np.array(g["down"], dtype=float)[order]
        r = stiffness_tools.iso230_eval(tgt[order], up, dn)
        rd = lambda arr: [round(float(v), 3) for v in arr]  # noqa: E731
        res = {
            "a": round(r["a"], 3), "r": round(r["r"], 3), "b": round(r["b_max"], 3), "e": round(r["e"], 3), "m": round(r["m"], 3),
            "a_up": round(r["a_up"], 3), "a_down": round(r["a_down"], 3), "r_up": round(r["r_up"], 3), "r_down": round(r["r_down"], 3),
            "targets": rd(tgt[order]), "mean_up": rd(r["mu"]), "mean_down": rd(r["md"]), "s_up": rd(r["su"]), "s_down": rd(r["sd"]),
            "runs": int(up.shape[1]),
        }
        checks = [_cmp(res["a"], None, it.spec_a), _cmp(res["r"], None, it.spec_r), _cmp(res["b"], None, it.spec_b)]
        res["checks"] = {"a": checks[0] if it.spec_a is not None else "", "r": checks[1] if it.spec_r is not None else "",
                         "b": checks[2] if it.spec_b is not None else ""}
        return res, "fail" if "fail" in checks else "pass"
    if kind == "value":
        v = data.get("value")
        return ({"value": v} if v is not None else None), _cmp(v, it.spec_min, it.spec_max)
    if kind == "readings":
        vals = [v for v in data.get("values") or [] if v is not None]
        if not vals:
            return None, ""
        mode = (it.params or {}).get("mode") or "tir"
        v = max(vals) - min(vals) if mode == "tir" else max(abs(x) for x in vals) if mode == "absmax" else max(vals)
        need = int((it.params or {}).get("points") or 0)
        res = {"value": round(v, 6), "count": len(vals), "min": min(vals), "max": max(vals), "mode": mode}
        if need and len(vals) < need:
            res["short"] = need - len(vals)
            return res, ""
        return res, _cmp(res["value"], it.spec_min, it.spec_max)
    if kind == "temp":
        rs = [r for r in data.get("rows") or [] if r and r[0] is not None]
        if len(rs) < 2:
            return None, ""
        rs.sort(key=lambda r: r[0])
        p = it.params or {}
        names = list(p.get("sensors") or [])
        ncol = max(len(r) for r in rs) - 1
        names = (names + [f"感測器 {i + 1}" for i in range(len(names), ncol)])[:ncol]
        ambient = data.get("ambient")
        window, stable = float(p.get("window") or 30), float(p.get("stable") or 1.0)
        sensors = []
        for i, name in enumerate(names):
            pts = [(r[0], r[i + 1]) for r in rs if len(r) > i + 1 and r[i + 1] is not None]
            if len(pts) < 2:
                continue
            base = ambient if ambient is not None else pts[0][1]
            rise = max(v for _, v in pts) - base
            t_end = pts[-1][0]
            last = [v for t, v in pts if t >= t_end - window - EPS]
            drift = max(last) - min(last) if t_end - pts[0][0] >= window - EPS else None
            sensors.append({"name": name, "rise": round(rise, 2), "max": max(v for _, v in pts), "drift": None if drift is None else round(drift, 2),
                            "stable": drift is not None and drift <= stable + EPS})
        if not sensors:
            return None, ""
        rise = max(s["rise"] for s in sensors)
        res = {"value": rise, "sensors": sensors, "minutes": rs[-1][0] - rs[0][0], "stable": all(s["stable"] for s in sensors)}
        j = _cmp(rise, it.spec_min, it.spec_max)
        return res, "fail" if j == "fail" or not res["stable"] else j
    if kind == "stiffness":
        pairs = [(t, d) for t, d in (data.get("pairs") or []) if t is not None and d is not None]
        if len(pairs) < 2:
            return None, ""
        t = np.array([x for x, _ in pairs], dtype=float)
        d = np.array([y for _, y in pairs], dtype=float)
        if np.ptp(d) <= EPS:
            return {"error": "角位移都相同，算不出剛性"}, ""
        slope, icpt = np.polyfit(d, t, 1)
        unit = (it.params or {}).get("disp_unit") or "arcmin"
        k = float(slope) * (60 if unit == "arcsec" else 1)  # N·m/arcmin
        pred = slope * d + icpt
        ss = float(((t - t.mean()) ** 2).sum())
        r2 = 1 - float(((t - pred) ** 2).sum()) / ss if ss > EPS else 1.0
        res = {"value": round(abs(k), 3), "r2": round(r2, 4), "count": len(pairs)}
        return res, _cmp(res["value"], it.spec_min, it.spec_max)
    return None, ""


def clean_data(it, raw: dict) -> dict:
    """依項目種類整理輸入資料（逐格、Excel 貼上文字、數字清單）。"""
    raw = raw or {}
    k = it.kind
    if k == "iso230":
        if raw.get("text"):
            unit = raw.get("unit") or (it.params or {}).get("unit") or "arcsec"
            return {"grid": parse_iso_text(raw["text"], unit), "source": raw.get("source") or "paste"}
        if raw.get("grid"):
            return {"grid": clean_grid(raw["grid"]), "source": raw.get("source") or "tablet"}
        return {"grid": blank_grid(it.params or {}), "source": ""}
    if k == "value":
        return {"value": _num(raw.get("value"), it.name)}
    if k == "readings":
        vals = numbers(raw["text"], it.name) if raw.get("text") else [_num(v, it.name) for v in raw.get("values") or []]
        return {"values": vals}
    if k == "temp":
        rs = rows(raw["text"], it.name) if raw.get("text") else [[_num(v, it.name) for v in r] for r in raw.get("rows") or []]
        return {"rows": rs, "ambient": _num(raw.get("ambient"), "環境溫度")}
    if k == "stiffness":
        if raw.get("text"):
            ps = rows(raw["text"], it.name)
        else:
            ps = [[_num(v, it.name) for v in p] for p in raw.get("pairs") or []]
        for p in ps:
            if len(p) < 2:
                fail(422, "扭轉剛性每列要有扭矩與角位移")
        return {"pairs": [p[:2] for p in ps]}
    return {}


# ---------------------------------------------------------------- 範本


def _item_cols(it) -> dict:
    return {"group": it.group, "name": it.name, "method": it.method, "standard": it.standard, "unit": it.unit, "kind": it.kind,
            **{k: getattr(it, k) for k in SPEC_KEYS}, "required": bool(it.required), "params": dict(it.params or {})}


def clean_template_items(rows_: list) -> list[dict]:
    out = []
    for i, r in enumerate(rows_ or []):
        r = r or {}
        name = str(r.get("name") or "").strip()
        if not name:
            fail(422, f"第 {i + 1} 項請填項目名稱")
        label = f"第 {i + 1} 項（{name}）"
        group = r.get("group") or "geometry"
        if group not in GROUPS:
            fail(422, f"{label}分類不對")
        kind = r.get("kind") or "value"
        if kind not in KINDS:
            fail(422, f"{label}種類不對")
        spec = {k: _num(r.get(k), f"{label}容許值") for k in SPEC_KEYS}
        if spec["spec_min"] is not None and spec["spec_max"] is not None and spec["spec_min"] > spec["spec_max"]:
            fail(422, f"{label}下限不能大於上限")
        params = dict(r.get("params") or {})
        if kind == "iso230":
            tg = [_num(t, f"{label}目標角度") for t in params.get("targets") or [0, 90, 180, 270]]
            if len(tg) < 2 or None in tg or len(set(tg)) != len(tg) or len(tg) > MAX_TARGETS:
                fail(422, f"{label}目標角度要 2～{MAX_TARGETS} 個且不能重複")
            runs = int(_num(params.get("runs"), f"{label}往返次數") or 5)
            if not 2 <= runs <= MAX_RUNS:
                fail(422, f"{label}往返次數要在 2～{MAX_RUNS} 之間")
            unit = params.get("unit") or "arcsec"
            if unit not in ISO_UNITS:
                fail(422, f"{label}單位不對")
            params = {"targets": tg, "runs": runs, "unit": unit}
        elif kind == "readings":
            mode = params.get("mode") or "tir"
            if mode not in READ_MODES:
                fail(422, f"{label}判定方式不對")
            pts = int(_num(params.get("points"), f"{label}點數") or 0)
            params = {"mode": mode, "points": max(0, min(pts, MAX_POINTS))}
        elif kind == "temp":
            params = {"sensors": [str(s).strip()[:40] for s in params.get("sensors") or [] if str(s).strip()][:12],
                      "window": _num(params.get("window"), f"{label}穩定判定時間") or 30,
                      "stable": _num(params.get("stable"), f"{label}穩定判定溫差") or 1.0}
        elif kind == "stiffness":
            du = params.get("disp_unit") or "arcmin"
            if du not in ("arcmin", "arcsec"):
                fail(422, f"{label}角位移單位只能是 arcmin 或 arcsec")
            params = {"disp_unit": du}
        else:
            params = {}
        out.append({"group": group, "name": name[:200], "method": str(r.get("method") or "").strip(),
                    "standard": str(r.get("standard") or "").strip()[:100], "unit": str(r.get("unit") or "").strip()[:16],
                    "kind": kind, **spec, "required": r.get("required", True) is not False, "params": params})
    if len(out) > 100:
        fail(422, "範本最多 100 項")
    return out


def load_model(db: Session, model_id: int) -> Document:
    d = db.get(Document, model_id)
    if d is None:
        fail(404, "找不到機種文件")
    return d


def get_template(db: Session, model_id: int) -> PrecisionTemplate | None:
    return db.scalar(select(PrecisionTemplate).where(PrecisionTemplate.model_document_id == model_id)
                     .options(selectinload(PrecisionTemplate.items), selectinload(PrecisionTemplate.updated_by)))


def template_out(db: Session, model: Document, t: PrecisionTemplate | None) -> dict:
    return {
        "model": {"id": model.id, "doc_number": model.doc_number, "title": model.title},
        "exists": t is not None,
        "name": t.name if t else "", "description": t.description if t else "", "environment": t.environment if t else "",
        "rev": t.rev if t else 0,
        "updated_by": t.updated_by.display_name if t and t.updated_by else None,
        "updated_at": t.updated_at.isoformat() if t and t.updated_at else None,
        "items": [{"id": it.id, "seq": it.seq, **_item_cols(it)} for it in (t.items if t else [])],
        "tests": len(_tests_for_model(db, model.id)) if t else 0,
    }


def _tests_for_model(db: Session, model_id: int) -> list[int]:
    return list(db.scalars(select(PrecisionTest.id).join(Machine, Machine.id == PrecisionTest.machine_id)
                           .where(Machine.model_document_id == model_id)))


def save_template(db: Session, user: User, model: Document, data: dict) -> PrecisionTemplate:
    _check_editor(user)
    items = clean_template_items(data.get("items") or [])
    t = get_template(db, model.id)
    if t is None:
        t = PrecisionTemplate(model_document_id=model.id, rev=0)
        db.add(t)
    t.name = str(data.get("name") or f"{model.title} 出貨精度檢驗").strip()[:200]
    t.description = str(data.get("description") or "").strip()
    t.environment = str(data.get("environment") or "").strip()
    t.rev = (t.rev or 0) + 1
    t.updated_by_id = user.id
    t.updated_at = utcnow()
    t.items.clear()
    db.flush()
    t.items.extend(PrecisionTemplateItem(seq=i + 1, **r) for i, r in enumerate(items))
    db.flush()
    audit.log(db, user, "precision_template_save", "document", model.id, items=len(items), rev=t.rev)
    return t


def default_template_data(model: Document) -> dict:
    items = [{"required": True, **x, "method": f"{x['method']}（容許值為{REF_NOTE}）"} for x in DEFAULT_ITEMS]
    return {"name": f"{model.title} 出貨精度檢驗", "environment": "環境溫度 20 ± 2 °C，量測前機台與量具在室內放置 12 小時以上",
            "items": items}


def copy_template(db: Session, user: User, model: Document, src: Document) -> PrecisionTemplate:
    s = get_template(db, src.id)
    if s is None:
        fail(404, "來源機種沒有精度檢驗範本")
    return save_template(db, user, model, {"name": f"{model.title} 出貨精度檢驗", "description": s.description,
                                           "environment": s.environment, "items": [_item_cols(i) for i in s.items]})


# ---------------------------------------------------------------- 檢驗單


def _options():
    return (selectinload(PrecisionTest.items).selectinload(PrecisionTestItem.measured_by),
            selectinload(PrecisionTest.machine).selectinload(Machine.model_document),
            selectinload(PrecisionTest.tested_by), selectinload(PrecisionTest.approved_by), selectinload(PrecisionTest.created_by))


def load(db: Session, tid: int) -> PrecisionTest:
    t = db.scalar(select(PrecisionTest).where(PrecisionTest.id == tid).options(*_options()))
    if t is None:
        fail(404, "找不到精度檢驗單")
    return t


def load_machine(db: Session, mid: int) -> Machine:
    m = db.get(Machine, mid)
    if m is None:
        fail(404, "找不到機台")
    return m


def for_machine(db: Session, m: Machine) -> list[PrecisionTest]:
    return list(db.scalars(select(PrecisionTest).where(PrecisionTest.machine_id == m.id).options(*_options())
                           .order_by(PrecisionTest.id.desc())))


def current(db: Session, m: Machine) -> PrecisionTest | None:
    """出貨用的檢驗單：最新一張未作廢、不是補償再驗單（P98）的。"""
    return next((t for t in for_machine(db, m) if t.status != "cancelled" and not t.comp_job_id), None)


def create(db: Session, user: User, m: Machine, only_kinds: tuple[str, ...] | None = None) -> PrecisionTest:
    _check_editor(user)
    if not m.model_document_id:
        fail(422, "機台沒有機種，無法套用精度檢驗範本")
    tpl = get_template(db, m.model_document_id)
    if tpl is None or not tpl.items:
        fail(422, "機種還沒有精度檢驗範本，請先在機種建立範本")
    src = [it for it in tpl.items if only_kinds is None or it.kind in only_kinds]
    if not src:
        fail(422, "機種範本沒有 ISO 230-2 定位精度項目")
    t = PrecisionTest(machine_id=m.id, number="", template_rev=tpl.rev, tested_on=today(), created_by_id=user.id,
                      tested_by_id=user.id, gauge_ids=[], note=tpl.environment)
    db.add(t)
    db.flush()
    t.number = f"PT-{t.id:05d}"
    for it in src:
        cols = _item_cols(it)
        x = PrecisionTestItem(seq=it.seq, **cols, template_spec={k: cols[k] for k in SPEC_KEYS})
        x.data = clean_data(x, {})
        t.items.append(x)
    db.flush()
    audit.log(db, user, "precision_create", "precision_test", t.id, number=t.number, machine=m.serial)
    return t


def _check_draft(t: PrecisionTest) -> None:
    if t.status != "draft":
        fail(409, "檢驗單已完成或核准，請先重開再修改")


def loosened(it: PrecisionTestItem) -> list[str]:
    ts = it.template_spec or {}
    out = []
    for k, d in LOOSER.items():
        a, b = ts.get(k), getattr(it, k)
        if a is None and b is None:
            continue
        if b is None or (a is not None and (b - a) * d > EPS):
            out.append(k)
    return out


def overridden(it: PrecisionTestItem) -> bool:
    ts = it.template_spec or {}
    return any((ts.get(k) is None) != (getattr(it, k) is None) or
               (ts.get(k) is not None and abs(ts[k] - getattr(it, k)) > EPS) for k in SPEC_KEYS)


def update_header(db: Session, user: User, t: PrecisionTest, data: dict) -> PrecisionTest:
    _check_editor(user)
    _check_draft(t)
    if "ambient_temp" in data:
        v = _num(data.get("ambient_temp"), "環境溫度")
        if v is not None and not -10 <= v <= 50:
            fail(422, "環境溫度要在 −10～50 °C 之間")
        t.ambient_temp = v
    if "tested_on" in data:
        try:
            t.tested_on = date.fromisoformat(str(data["tested_on"])) if data.get("tested_on") else None
        except ValueError:
            fail(422, "檢驗日期格式不對")
    if "gauge_ids" in data:
        ids = [int(x) for x in data.get("gauge_ids") or []]
        found = set(db.scalars(select(Gauge.id).where(Gauge.id.in_(ids)))) if ids else set()
        if set(ids) - found:
            fail(404, "找不到量具")
        t.gauge_ids = ids
    if "note" in data:
        t.note = str(data.get("note") or "").strip()
    db.flush()
    return t


def update_item(db: Session, user: User, t: PrecisionTest, iid: int, data: dict) -> PrecisionTestItem:
    _check_editor(user)
    _check_draft(t)
    it = next((x for x in t.items if x.id == iid), None)
    if it is None:
        fail(404, "找不到檢驗項目")
    if "na" in data:
        if data["na"] and it.required:
            fail(422, f"「{it.name}」是必填項目，不能標不適用")
        it.na = bool(data["na"])
    if any(k in data for k in SPEC_KEYS):
        for k in SPEC_KEYS:
            if k in data:
                setattr(it, k, _num(data[k], f"「{it.name}」容許值"))
        if it.spec_min is not None and it.spec_max is not None and it.spec_min > it.spec_max:
            fail(422, f"「{it.name}」下限不能大於上限")
    if "override_reason" in data:
        it.override_reason = str(data.get("override_reason") or "").strip()
    if overridden(it) and not it.override_reason:
        fail(422, f"「{it.name}」的容許值和機種範本不同，請填寫覆寫原因")
    if not overridden(it):
        it.override_reason = ""
    if "data" in data:
        it.data = clean_data(it, data["data"] or {})
        it.measured_by_id = user.id
        it.measured_at = utcnow()
        if it.na and _has_data(it):
            it.na = False
    if "photo_key" in data:
        it.photo_key = str(data.get("photo_key") or "")[:255]
    it.results, it.judge = evaluate(it)
    if it.na:
        it.judge = ""
    t.updated_at = utcnow()
    db.flush()
    return it


def _has_data(it) -> bool:
    d = it.data or {}
    if it.kind == "iso230":
        return any(v is not None for k in ("up", "down") for row in (d.get("grid") or {}).get(k, []) for v in row)
    return any(d.get(k) not in (None, [], "") for k in ("value", "values", "rows", "pairs"))


def save_photo(db: Session, user: User, t: PrecisionTest, iid: int, data: bytes) -> PrecisionTestItem:
    import uuid

    from app.services.field_reports import process_photo
    from app.storage import get_storage

    _check_editor(user)
    _check_draft(t)
    if next((x for x in t.items if x.id == iid), None) is None:
        fail(404, "找不到檢驗項目")
    jpg, _, _ = process_photo(data)
    key = f"precision/{t.id}/{uuid.uuid4().hex[:16]}.jpg"
    get_storage().put_bytes(key, jpg, "image/jpeg")
    return update_item(db, user, t, iid, {"photo_key": key})


def problems(t: PrecisionTest) -> list[str]:
    out = []
    for it in t.items:
        if it.na:
            continue
        if not it.judge:
            out.append(f"「{it.name}」{'還沒量測' if not _has_data(it) else '資料不完整'}" + ("" if it.required else "（選填，可標不適用）"))
    return out


def overall(t: PrecisionTest) -> str:
    return "fail" if any(it.judge == "fail" and not it.na for it in t.items) else "pass"


def complete(db: Session, user: User, t: PrecisionTest) -> PrecisionTest:
    _check_editor(user)
    _check_draft(t)
    p = problems(t)
    if p:
        fail(422, "還不能完成：" + "；".join(p[:5]))
    t.status, t.result = "completed", overall(t)
    t.completed_at = utcnow()
    t.tested_by_id = t.tested_by_id or user.id
    if t.comp_job_id:
        from app.services import index_comp

        index_comp.on_test_completed(db, t)
    db.flush()
    audit.log(db, user, "precision_complete", "precision_test", t.id, number=t.number, result=t.result)
    return t


def approve(db: Session, user: User, t: PrecisionTest, deviation_note: str = "", confirm_loosened: bool = False) -> PrecisionTest:
    if not can_approve(db, user):
        fail(403, "只有品保核准人可以核准精度檢驗")
    if t.status != "completed":
        fail(409, "檢驗單要先完成才能核准")
    loose = [it.name for it in t.items if not it.na and loosened(it)]
    if loose and not confirm_loosened:
        fail(422, "以下項目放寬了機種範本的容許值，請確認後再核准：" + "、".join(loose))
    note = (deviation_note or "").strip()
    if t.result == "fail" or (t.result == "deviation"):
        if not note:
            fail(422, "有不合格項目，請填寫特採說明才能核准")
        t.result, t.deviation_note = "deviation", note
    t.status = "approved"
    t.approved_by_id, t.approved_at = user.id, utcnow()
    db.flush()
    audit.log(db, user, "precision_approve", "precision_test", t.id, number=t.number, result=t.result, loosened=loose)
    return t


def reopen(db: Session, user: User, t: PrecisionTest, reason: str = "") -> PrecisionTest:
    if t.status == "approved":
        if not can_approve(db, user):
            fail(403, "已核准的檢驗單只有品保核准人可以重開")
        if not (reason or "").strip():
            fail(422, "請填寫重開原因")
    elif t.status == "completed":
        _check_editor(user)
    else:
        fail(409, "只有已完成或已核准的檢驗單可以重開")
    t.status, t.result = "draft", ""
    t.approved_by_id = t.approved_at = None
    t.completed_at = None
    t.deviation_note = ""
    db.flush()
    audit.log(db, user, "precision_reopen", "precision_test", t.id, number=t.number, reason=(reason or "").strip())
    return t


def cancel(db: Session, user: User, t: PrecisionTest, reason: str) -> PrecisionTest:
    if t.status == "approved":
        if not can_approve(db, user):
            fail(403, "已核准的檢驗單只有品保核准人可以作廢")
    else:
        _check_editor(user)
    if t.status == "cancelled":
        fail(409, "檢驗單已作廢")
    if not (reason or "").strip():
        fail(422, "請填寫作廢原因")
    t.status, t.cancel_reason = "cancelled", reason.strip()
    db.flush()
    audit.log(db, user, "precision_cancel", "precision_test", t.id, number=t.number, reason=t.cancel_reason)
    return t


# ---------------------------------------------------------------- 輸出


def spec_text(it, L=lambda s: s) -> str:
    u = it.unit or ""
    if it.kind == "iso230":
        parts = [f"A ≤ {it.spec_a:g}" if it.spec_a is not None else "", f"R ≤ {it.spec_r:g}" if it.spec_r is not None else "",
                 f"B ≤ {it.spec_b:g}" if it.spec_b is not None else ""]
        s = "、".join(p for p in parts if p)
        return f"{s} {u}".strip() if s else "—"
    lo, hi = it.spec_min, it.spec_max
    if lo is not None and hi is not None:
        return f"{lo:g} ～ {hi:g} {u}".strip()
    if hi is not None:
        return f"≤ {hi:g} {u}".strip()
    if lo is not None:
        return f"≥ {lo:g} {u}".strip()
    return "—"


def measured_text(it) -> str:
    r = it.results or {}
    u = it.unit or ""
    if it.na:
        return ""
    if it.kind == "iso230":
        if "a" not in r:
            return f"{r.get('filled', 0)}/{r.get('total', 0)}" if r else ""
        return f"A {r['a']:g}、R {r['r']:g}、B {r['b']:g} {u}".strip()
    if it.kind == "temp" and "value" in r:
        return f"{r['value']:g} {u}".strip() + ("" if r.get("stable") else "（未穩定）")
    if r.get("value") is not None:
        return f"{r['value']:g} {u}".strip()
    return ""


def _user(u) -> dict | None:
    return {"id": u.id, "display_name": u.display_name} if u else None


def item_out(it: PrecisionTestItem) -> dict:
    return {
        "id": it.id, "seq": it.seq, **_item_cols(it), "group_label": GROUPS.get(it.group, it.group), "kind_label": KINDS.get(it.kind, it.kind),
        "template_spec": it.template_spec or {}, "overridden": overridden(it), "loosened": loosened(it), "override_reason": it.override_reason,
        "na": bool(it.na), "data": it.data or {}, "results": it.results, "judge": it.judge, "spec_text": spec_text(it),
        "measured_text": measured_text(it), "photo_key": it.photo_key,
        "measured_by": it.measured_by.display_name if it.measured_by else None,
        "measured_at": it.measured_at.isoformat() if it.measured_at else None,
    }


def gauges_of(db: Session, t: PrecisionTest) -> list[dict]:
    ids = list(t.gauge_ids or [])
    gs = {g.id: g for g in db.scalars(select(Gauge).where(Gauge.id.in_(ids)))} if ids else {}
    out = []
    for i in ids:
        g = gs.get(i)
        if g is None:
            continue
        on = t.tested_on or today()
        expired = bool(g.next_due_on and g.next_due_on < on)
        out.append({"id": g.id, "number": g.number, "name": g.name, "model_no": g.model_no, "serial_no": g.serial_no,
                    "next_due_on": g.next_due_on.isoformat() if g.next_due_on else None, "expired": expired})
    return out


def brief(t: PrecisionTest) -> dict:
    m = t.machine
    done = sum(1 for it in t.items if it.judge or it.na)
    return {
        "id": t.id, "number": t.number, "status": t.status, "status_label": STATUS[t.status], "result": t.result, "comp_job_id": t.comp_job_id,
        "result_label": RESULTS.get(t.result, ""),
        "machine": {"id": m.id, "serial": m.serial, "customer": m.customer,
                    "model": {"id": m.model_document.id, "doc_number": m.model_document.doc_number, "title": m.model_document.title}
                    if m.model_document else None},
        "tested_on": t.tested_on.isoformat() if t.tested_on else None,
        "progress": {"done": done, "total": len(t.items), "fail": sum(1 for it in t.items if it.judge == "fail" and not it.na)},
        "approved_by": _user(t.approved_by), "approved_at": t.approved_at.isoformat() if t.approved_at else None,
        "created_at": t.created_at.isoformat() if t.created_at else None,
    }


def test_out(db: Session, t: PrecisionTest, user: User | None = None) -> dict:
    tpl = get_template(db, t.machine.model_document_id) if t.machine.model_document_id else None
    out = {
        **brief(t),
        "template_rev": t.template_rev, "template_now": tpl.rev if tpl else None,
        "ambient_temp": t.ambient_temp, "gauge_ids": list(t.gauge_ids or []), "gauges": gauges_of(db, t), "note": t.note,
        "deviation_note": t.deviation_note, "cancel_reason": t.cancel_reason,
        "tested_by": _user(t.tested_by), "completed_at": t.completed_at.isoformat() if t.completed_at else None,
        "created_by": _user(t.created_by), "lang": _lang(t.machine), "lang_label": i18n.LANGS[_lang(t.machine)],
        "items": [item_out(it) for it in t.items], "problems": problems(t) if t.status == "draft" else [],
        "comp_job": _comp_job(db, t.comp_job_id), "comp_jobs": _comp_jobs_from(db, t),
        "groups": GROUPS, "kinds": KINDS,
    }
    if user is not None:
        out["can_edit"] = user.role in (Role.admin, Role.engineer) and t.status == "draft"
        out["can_approve"] = can_approve(db, user)
    return out


def _comp_job(db: Session, jid: int | None) -> dict | None:
    from app.models import CompJob

    j = db.get(CompJob, jid) if jid else None
    return {"id": j.id, "number": j.number, "status": j.status} if j else None


def _comp_jobs_from(db: Session, t: PrecisionTest) -> list[dict]:
    from app.models import CompJob

    return [{"id": j.id, "number": j.number, "status": j.status}
            for j in db.scalars(select(CompJob).where(CompJob.source_test_id == t.id).order_by(CompJob.id))]


def _lang(m: Machine) -> str:
    from app.services import ship_docs

    return ship_docs.machine_lang(m)


def search(db: Session, status: str = "", model_id: int | None = None, q: str = "", since: date | None = None,
           until: date | None = None, limit: int = 500) -> list[PrecisionTest]:
    stmt = select(PrecisionTest).join(Machine, Machine.id == PrecisionTest.machine_id).options(*_options())
    if status:
        stmt = stmt.where(PrecisionTest.status == status)
    if model_id:
        stmt = stmt.where(Machine.model_document_id == model_id)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where((PrecisionTest.number.ilike(like)) | (Machine.serial.ilike(like)) | (Machine.customer.ilike(like)))
    if since:
        stmt = stmt.where(PrecisionTest.tested_on >= since)
    if until:
        stmt = stmt.where(PrecisionTest.tested_on <= until)
    return list(db.scalars(stmt.order_by(PrecisionTest.id.desc()).limit(limit)))


def machine_summary(db: Session, m: Machine) -> dict:
    tpl = get_template(db, m.model_document_id) if m.model_document_id else None
    return {"has_template": bool(tpl and tpl.items), "tests": [brief(t) for t in for_machine(db, m)]}


# ---------------------------------------------------------------- 出貨文件包


def ship_section(db: Session, m: Machine) -> dict | None:
    """出貨文件包的「精度檢驗報告」部分：機種有範本時必須有已核准的檢驗單。"""
    tpl = get_template(db, m.model_document_id) if m.model_document_id else None
    t = current(db, m)
    if tpl is None or not tpl.items:
        if t and t.status == "approved":
            return {"status": "ok", "note": f"{t.number} {RESULTS.get(t.result, '')}", "test_id": t.id}
        return {"status": "warn", "note": "機種沒有精度檢驗範本", "test_id": None}
    if t is None:
        return {"status": "incomplete", "note": "還沒有精度檢驗單", "test_id": None}
    if t.status != "approved":
        return {"status": "incomplete", "note": f"{t.number} {STATUS[t.status]}", "test_id": t.id}
    return {"status": "ok", "note": f"{t.number} {RESULTS.get(t.result, '')}", "test_id": t.id}


# ---------------------------------------------------------------- 報告


def _iso_chart(res: dict, spec_a, unit: str, L, font: str):
    """各目標的正反向平均偏差與 ±2s 帶（reportlab Drawing）。"""
    from reportlab.graphics.shapes import Drawing, Line, PolyLine, Polygon, String
    from reportlab.lib import colors
    from reportlab.lib.units import mm

    W, H = 175 * mm, 62 * mm
    pl, pr, pt, pb = 14 * mm, 4 * mm, 6 * mm, 12 * mm
    d = Drawing(W, H)
    tg = res["targets"]
    mu, md, su, sd = res["mean_up"], res["mean_down"], res["s_up"], res["s_down"]
    lo = min(min(m - 2 * s for m, s in zip(mu, su)), min(m - 2 * s for m, s in zip(md, sd)))
    hi = max(max(m + 2 * s for m, s in zip(mu, su)), max(m + 2 * s for m, s in zip(md, sd)))
    if spec_a is not None:
        mid = (lo + hi) / 2
        lo, hi = min(lo, mid - spec_a / 2), max(hi, mid + spec_a / 2)
    span = (hi - lo) or 1.0
    lo, hi = lo - span * 0.08, hi + span * 0.08
    t0, t1 = min(tg), max(tg)
    X = lambda v: pl + (v - t0) / ((t1 - t0) or 1) * (W - pl - pr)  # noqa: E731
    Y = lambda v: pb + (v - lo) / (hi - lo) * (H - pt - pb)  # noqa: E731
    grid = colors.HexColor("#d9d9d9")
    d.add(Line(pl, pb, W - pr, pb, strokeColor=grid))
    if lo < 0 < hi:
        d.add(Line(pl, Y(0), W - pr, Y(0), strokeColor=grid, strokeDashArray=[2, 2]))
    for v in (lo, (lo + hi) / 2, hi):
        d.add(String(pl - 2, Y(v) - 3, f"{v:.1f}", fontName=font, fontSize=6.5, textAnchor="end", fillColor=colors.HexColor("#666666")))
    for t in tg:
        d.add(String(X(t), pb - 10 * mm, f"{t:g}°", fontName=font, fontSize=6.5, textAnchor="middle", fillColor=colors.HexColor("#666666")))
    series = [(mu, su, colors.HexColor("#257de0"), L("正向")), (md, sd, colors.HexColor("#f47230"), L("反向"))]
    for m, s, c, _ in series:
        band = [(X(t), Y(a + 2 * b)) for t, a, b in zip(tg, m, s)] + [(X(t), Y(a - 2 * b)) for t, a, b in reversed(list(zip(tg, m, s)))]
        d.add(Polygon([v for p in band for v in p], fillColor=colors.Color(c.red, c.green, c.blue, alpha=0.15), strokeColor=None))
        d.add(PolyLine([v for t, a in zip(tg, m) for v in (X(t), Y(a))], strokeColor=c, strokeWidth=1.5))
    lx = W - pr - 70 * mm
    for i, (_, _, c, name) in enumerate(series):
        d.add(Line(lx + i * 32 * mm, H - 3 * mm, lx + i * 32 * mm + 6 * mm, H - 3 * mm, strokeColor=c, strokeWidth=2))
        d.add(String(lx + i * 32 * mm + 8 * mm, H - 4.5 * mm, f"{name} {L('平均')} ± 2s", fontName=font, fontSize=7))
    d.add(String(pl, H - 4.5 * mm, f"{L('偏差')}（{unit}）", fontName=font, fontSize=7))
    return d


def report_pdf(db: Session, t: PrecisionTest) -> tuple[bytes, list[str]]:
    """回傳（PDF, 缺翻譯的項目名稱）。"""
    from reportlab.lib import colors
    from reportlab.lib.units import mm
    from reportlab.platypus import KeepTogether, Spacer

    from app.services import ship_docs, transmittals, watermark

    m = t.machine
    lang = _lang(m)
    tr = i18n.Translator(db, lang, bool(m.doc_bilingual))
    L = tr.label
    st = ship_docs._styles()
    company = transmittals._company(db)
    font = watermark._font_name(watermark.font_path())
    title = L("出貨精度檢驗報告")
    buf, doc = ship_docs._doc(f"{m.serial} {title}", company)
    story = []
    if company:
        story.append(ship_docs._p(company, st["center"]))
    story += [ship_docs._p(title, st["title"]), Spacer(1, 3 * mm)]
    md = m.model_document
    model_name = f"{md.doc_number} {tr.name('document', md.id, md.title)}" if md else ""
    head = [
        [L("機台序號"), m.serial, L("檢驗單號"), t.number],
        [L("機種"), model_name, L("客戶"), m.customer or ""],
        [L("檢驗日期"), t.tested_on.isoformat() if t.tested_on else "", L("環境溫度"),
         f"{t.ambient_temp:g} °C" if t.ambient_temp is not None else ""],
        [L("判定"), L(RESULTS.get(t.result, "")) if t.result else L(STATUS[t.status]), L("狀態"), L(STATUS[t.status])],
    ]
    story += [ship_docs._table(head, [30, 56, 38, 58], st, header=False), Spacer(1, 3 * mm)]
    gs = gauges_of(db, t)
    if gs:
        rows_ = [[L("量具"), L("型號"), L("序號"), L("校正有效日")]]
        for g in gs:
            rows_.append([f"{g['number']} {tr.phrase(g['name'])}", g["model_no"], g["serial_no"],
                          (g["next_due_on"] or "") + (f"（{L('已過期')}）" if g["expired"] else "")])
        story += [ship_docs._table(rows_, [70, 40, 36, 36], st), Spacer(1, 3 * mm)]
    for gk, gl in GROUPS.items():
        its = [it for it in t.items if it.group == gk]
        if not its:
            continue
        story.append(ship_docs._p(L(gl), st["h2"]))
        rows_ = [[L("項目"), L("標準"), L("容許值"), L("實測"), L("判定")]]
        for it in its:
            name = tr.phrase(it.name, sep="\n")
            judge = L("不適用") if it.na else {"pass": "OK", "fail": "NG"}.get(it.judge, "")
            rows_.append([name, it.standard, spec_text(it), measured_text(it), judge])
        story.append(ship_docs._table(rows_, [58, 34, 34, 40, 16], st))
        for it in its:
            if it.override_reason and lang == "zh-TW":
                story.append(ship_docs._p(f"※ {it.name}：容許值依本機台規格（{it.override_reason}）", st["small"]))
        for it in its:
            r = it.results or {}
            if it.kind == "iso230" and "a" in r and not it.na:
                story.append(KeepTogether([
                    Spacer(1, 2 * mm), ship_docs._p(f"{tr.phrase(it.name)}（ISO 230-2，{r['runs']} {L('次往返')}）", st["base"]),
                    _iso_chart(r, it.spec_a, it.unit or "″", L, font),
                    ship_docs._table([[L("目標"), f"{L('平均')}↑", f"{L('平均')}↓", "s↑", "s↓", "B"]] +
                                     [[f"{tg:g}°", f"{a:.2f}", f"{b:.2f}", f"{c:.2f}", f"{e:.2f}", f"{a - b:.2f}"]
                                      for tg, a, b, c, e in zip(r["targets"], r["mean_up"], r["mean_down"], r["s_up"], r["s_down"])],
                                     [24, 30, 30, 30, 30, 30], st),
                    Spacer(1, 1.5 * mm),
                    ship_docs._p(f"A {r['a']:g}／A↑ {r['a_up']:g}／A↓ {r['a_down']:g}　R {r['r']:g}／R↑ {r['r_up']:g}／R↓ {r['r_down']:g}　"
                                 f"B {r['b']:g}　E {r['e']:g}　M {r['m']:g}（{it.unit or '″'}）", st["small"]),
                ]))
            if it.kind == "temp" and r.get("sensors") and not it.na:
                story.append(ship_docs._table([[L("感測器"), L("溫升"), L("最高溫度"), L("最後 30 分鐘變化")]] +
                                              [[tr.phrase(s["name"]), f"{s['rise']:g} °C", f"{s['max']:g} °C",
                                                "" if s["drift"] is None else f"{s['drift']:g} °C"] for s in r["sensors"]],
                                              [50, 40, 40, 52], st))
    notes = [f"{g['number']} {L('校正已過期')}" for g in gs if g["expired"]]
    if t.deviation_note:
        notes.append(f"{L('特採說明')}：{t.deviation_note}")
    if t.note and lang == "zh-TW":
        notes.append(t.note)
    if notes:
        story += [Spacer(1, 3 * mm)] + [ship_docs._p(n, st["small"]) for n in notes]
    sign = [[L("檢驗"), L("核准")],
            [f"{t.tested_by.display_name if t.tested_by else ''}  {ship_docs._local(t.completed_at)}",
             f"{t.approved_by.display_name if t.approved_by else ''}  {ship_docs._local(t.approved_at)}"]]
    story += [Spacer(1, 6 * mm), ship_docs._table(sign, [91, 91], st)]
    draft = t.status != "approved"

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

    from reportlab.lib.pagesizes import A4

    A4W, A4H = A4
    doc.build(story, onFirstPage=on_page, onLaterPages=on_page)
    return buf.getvalue(), sorted(tr.phrase_missing)


def export_xlsx(db: Session, t: PrecisionTest) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "檢驗結果"
    m = t.machine
    for k, v in (("檢驗單號", t.number), ("機台序號", m.serial), ("客戶", m.customer or ""), ("狀態", STATUS[t.status]),
                 ("判定", RESULTS.get(t.result, "")), ("檢驗日期", t.tested_on.isoformat() if t.tested_on else ""),
                 ("環境溫度", t.ambient_temp), ("特採說明", t.deviation_note)):
        ws.append([k, v])
    ws.append([])
    ws.append(["分類", "項目", "種類", "標準", "容許值", "實測", "判定", "必填", "覆寫原因", "量測人"])
    for c in ws[ws.max_row]:
        c.font = Font(bold=True)
    for it in t.items:
        ws.append([GROUPS.get(it.group), it.name, KINDS.get(it.kind), it.standard, spec_text(it), measured_text(it),
                   "不適用" if it.na else {"pass": "OK", "fail": "NG"}.get(it.judge, ""), "是" if it.required else "選填",
                   it.override_reason, it.measured_by.display_name if it.measured_by else ""])
    for col, w in zip("ABCDEFGHIJ", (10, 26, 18, 18, 20, 26, 8, 6, 24, 12)):
        ws.column_dimensions[col].width = w
    for it in t.items:
        d = it.data or {}
        if it.na or not _has_data(it):
            continue
        name = re.sub(r"[\\/*?:\[\]]", "", f"{it.seq}_{it.name}")[:31]
        s = wb.create_sheet(name)
        if it.kind == "iso230":
            g = d["grid"]
            runs = len(g["up"][0])
            s.append(["目標（°）"] + [f"正向 {i + 1}" for i in range(runs)] + [f"反向 {i + 1}" for i in range(runs)])
            for tg, u, dn in zip(g["targets"], g["up"], g["down"]):
                s.append([tg, *u, *dn])
            r = it.results or {}
            if "a" in r:
                s.append([])
                for k in ("a", "a_up", "a_down", "r", "r_up", "r_down", "b", "e", "m"):
                    s.append([k.upper().replace("_UP", "↑").replace("_DOWN", "↓"), r[k]])
        elif it.kind == "readings":
            s.append(["點", "讀值"])
            for i, v in enumerate(d.get("values") or [], 1):
                s.append([i, v])
        elif it.kind == "temp":
            s.append(["時間（分）"] + list((it.params or {}).get("sensors") or []))
            for r in d.get("rows") or []:
                s.append(r)
        elif it.kind == "stiffness":
            s.append(["扭矩（N·m）", f"角位移（{(it.params or {}).get('disp_unit', 'arcmin')}）"])
            for p in d.get("pairs") or []:
                s.append(p)
        else:
            s.append(["量測值", d.get("value")])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

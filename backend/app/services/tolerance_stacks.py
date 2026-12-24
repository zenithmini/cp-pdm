"""公差疊加分析（P38）。

- 一張分析掛在一份組立文件上，逐項列出尺寸鏈：方向（＋／−）、公稱、上下公差，可指定零件文件
- 計算最差狀況（WC）與統計法（RSS，假設 ±3σ 常態分佈）的封閉尺寸範圍、估計合格率與各項貢獻度
- 對照設計要求判定：WC 在要求內＝合格；WC 超出但 RSS 在要求內＝統計合格；都超出＝不合格
- 確認時記下組立與各零件的最新發行版次；之後任一份改版發行就標示「需重新確認」並通知建立人

P96 強化（依 ISO／JIS）：
- 項目種類：尺寸、幾何公差（JIS B 0021／ISO 1101，公差域寬度 t 折成尺寸鏈方向的上下限）、一般公差（JIS B 0405／ISO 2768-1）
- 統計：每項可選分佈（常態依 Cpk、均勻、三角、偏斜）與平均偏移，或用 SPC 管制項目的實績平均與標準差
- 蒙地卡羅模擬（numpy，固定種子可重現）：不良率 ppm、分位數、直方圖、封閉尺寸 Cpk
- 公差分配（依 ISO 286 公差單位 i = 0.45∛D + 0.001D，加工難度加權）與墊片分級
- 熱膨脹修正：每項線膨脹係數 α 與溫度差 ΔT；轉台常用範本；結果寫入計算書
"""

import hashlib
import io
import json
import math

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    BomLine,
    DocType,
    Document,
    Inspection,
    Role,
    ToleranceStack,
    ToleranceStackItem,
    User,
    number_with_revision,
    utcnow,
)
from app.services import audit, fits, pdf_brand
from app.services.notify import notify
from app.services.versioning import VersioningError

STATUS = {"draft": "編輯中", "confirmed": "已確認"}
RESULTS = {"pass": "合格", "statistical": "統計合格", "fail": "不合格"}
TARGET_TYPES = (DocType.model_3d, DocType.drawing_2d)
MAX_ITEMS = 50
EPS = 1e-9
KINDS = {"dim": "尺寸", "gdt": "幾何公差", "general": "一般公差"}
# 幾何公差（JIS B 0021／ISO 1101）：sym＝沿尺寸方向 ±t/2；uni＝0～+t（單邊，方向依尺寸鏈）
GDT_TYPES = {
    "position": ("位置度", "⌖", "sym"), "concentricity": ("同心度", "◎", "sym"), "symmetry": ("對稱度", "⌯", "sym"),
    "runout": ("圓偏轉", "↗", "sym"), "total_runout": ("全偏轉", "⌰", "sym"),
    "parallelism": ("平行度", "∥", "uni"), "perpendicularity": ("垂直度", "⊥", "uni"), "angularity": ("傾斜度", "∠", "uni"),
    "flatness": ("平面度", "⏥", "uni"), "straightness": ("真直度", "⏤", "uni"),
}
GDT_NOTE = {"sym": "公差域 t 對稱於理論位置，尺寸鏈方向取 ±t/2", "uni": "公差域 t 在基準一側，尺寸鏈方向取 0～+t"}
DISTS = {"normal": "常態", "uniform": "均勻", "triangular": "三角", "skew": "偏斜"}
COST_GRADES = {1: "容易", 2: "一般", 3: "困難"}
COST_WEIGHT = {1: 0.8, 2: 1.0, 3: 1.3}  # 公差分配：加工越難分到越寬的公差
MC_MIN, MC_MAX, MC_DEFAULT = 1000, 1_000_000, 100_000


def fail(status: int, message: str):
    raise VersioningError(status, message)


# ---------------------------------------------------------------- 計算


def _g(it, key):
    return it.get(key) if isinstance(it, dict) else getattr(it, key)


def item_calc(it, delta_t: float | None = None) -> dict | None:
    """單一尺寸對封閉尺寸的貢獻；公稱未填時回 None。delta_t 有值且項目有線膨脹係數時，公稱依 α·L·ΔT 修正。"""
    nominal = _g(it, "nominal")
    if nominal is None:
        return None
    alpha = _opt(it, "alpha", None)
    if delta_t and alpha and _opt(it, "kind", "dim") != "gdt":
        nominal = nominal * (1 + alpha * 1e-6 * delta_t)
    up, lo = _g(it, "upper_tol") or 0.0, _g(it, "lower_tol") or 0.0
    d = -1 if _g(it, "direction") == -1 else 1
    hi_v, lo_v = nominal + up, nominal + lo
    return {
        "max": hi_v if d == 1 else -lo_v,
        "min": lo_v if d == 1 else -hi_v,
        "nominal": d * nominal,
        "mid": d * (nominal + (up + lo) / 2),
        "half": (up - lo) / 2,
        "d": d,
    }


def _opt(it, key, default):
    v = it.get(key, default) if isinstance(it, dict) else getattr(it, key, default)
    return default if v is None else v


def item_stat(it, p: dict, spc: dict | None = None) -> dict:
    """單一項目的統計平均（帶方向）與標準差 σ。
    常態：σ = 半公差 ÷ (3·Cpk)；均勻：半公差 ÷ √3；三角：半公差 ÷ √6；偏斜：峰值在上限（平均偏移為負時在下限）的三角分佈。
    平均偏移以半公差的 % 表示，正值往上限。SPC 有足夠資料時用實績平均與標準差。"""
    d, half, mid = p["d"], p["half"], p["mid"]
    if spc and spc.get("std") is not None and spc.get("mean") is not None:
        return {"mean": d * spc["mean"], "sigma": spc["std"], "source": "spc"}
    dist = _opt(it, "dist", "normal")
    shift = _opt(it, "mean_shift", 0.0) / 100 * half
    if dist == "uniform":
        return {"mean": mid + d * shift, "sigma": half / math.sqrt(3), "source": "uniform"}
    if dist == "triangular":
        return {"mean": mid + d * shift, "sigma": half / math.sqrt(6), "source": "triangular"}
    if dist == "skew":
        side = -1 if shift < 0 else 1
        return {"mean": mid + d * side * half / 3, "sigma": 2 * half / math.sqrt(18), "source": "skew"}
    cpk = _opt(it, "cpk", 1.0) or 1.0
    return {"mean": mid + d * shift, "sigma": half / (3 * cpk), "source": "normal"}


def _phi(z: float) -> float:
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def _within(lo: float, hi: float, req_lower, req_upper) -> bool:
    tol = EPS * max(1.0, abs(lo), abs(hi))
    return (req_lower is None or lo >= req_lower - tol) and (req_upper is None or hi <= req_upper + tol)


def calculate(items, req_lower=None, req_upper=None, delta_t: float | None = None, spc: list | None = None) -> dict:
    """封閉尺寸的 WC／統計範圍、估計合格率、貢獻度與判定。
    統計範圍 = 各項平均和 ± 3·√Σσ²；全部預設（常態、Cpk 1、無偏移）時就是傳統 RSS。"""
    parts = [item_calc(it, delta_t) for it in items]
    spc = spc or [None] * len(parts)
    ok = [(it, p, sp) for it, p, sp in zip(items, parts, spc) if p is not None]
    missing = len(parts) - len(ok)
    if not ok:
        return {"count": len(parts), "missing": missing, "nominal": None, "wc": None, "rss": None, "yield_pct": None,
                "contributions": [None] * len(parts), "stats": [None] * len(parts), "result": ""}
    stats = [item_stat(it, p, sp) if p is not None else None for it, p, sp in zip(items, parts, spc)]
    nominal = sum(p["nominal"] for _, p, _ in ok)
    wc_min, wc_max = sum(p["min"] for _, p, _ in ok), sum(p["max"] for _, p, _ in ok)
    sum_t = sum(p["half"] for _, p, _ in ok)
    var = sum(st["sigma"] ** 2 for st in stats if st)
    mean = sum(st["mean"] for st in stats if st)
    sigma = math.sqrt(var)
    rss = 3 * sigma
    contributions = []
    for p, st in zip(parts, stats):
        if p is None:
            contributions.append(None)
            continue
        contributions.append({
            "wc_pct": round(p["half"] / sum_t * 100, 2) if sum_t else 0.0,
            "rss_pct": round(st["sigma"] ** 2 / var * 100, 2) if var else 0.0,
        })
    # 還有項目沒填公稱值時不判定，避免用不完整的尺寸鏈下結論
    has_req = (req_lower is not None or req_upper is not None) and not missing
    yield_pct = None
    if has_req:
        if sigma <= EPS:
            yield_pct = 100.0 if _within(mean, mean, req_lower, req_upper) else 0.0
        else:
            hi = _phi((req_upper - mean) / sigma) if req_upper is not None else 1.0
            lo = _phi((req_lower - mean) / sigma) if req_lower is not None else 0.0
            yield_pct = round(max(0.0, hi - lo) * 100, 4)
    result = ""
    if has_req:
        if _within(wc_min, wc_max, req_lower, req_upper):
            result = "pass"
        elif _within(mean - rss, mean + rss, req_lower, req_upper):
            result = "statistical"
        else:
            result = "fail"
    return {
        "count": len(parts),
        "missing": missing,
        "nominal": nominal,
        "wc": {"min": wc_min, "max": wc_max, "tol": sum_t},
        "rss": {"mean": mean, "min": mean - rss, "max": mean + rss, "tol": rss, "sigma": sigma},
        "yield_pct": yield_pct,
        "contributions": contributions,
        "stats": [{"mean": st["mean"], "sigma": st["sigma"], "source": st["source"]} if st else None for st in stats],
        "result": result,
    }


def worst(*results: str) -> str:
    order = {"fail": 3, "statistical": 2, "pass": 1, "": 0}
    return max(results, key=lambda r: order.get(r, 0))


# ---------------------------------------------------------------- 輸入整理


def _num(v, label: str) -> float | None:
    if v is None or v == "":
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        fail(422, f"{label}要是數字")
    if math.isnan(f) or math.isinf(f):
        fail(422, f"{label}要是數字")
    return f


def clean_requirement(lower, upper) -> tuple[float | None, float | None]:
    lo, hi = _num(lower, "設計要求下限"), _num(upper, "設計要求上限")
    if lo is not None and hi is not None and hi < lo:
        fail(422, "設計要求上限不能小於下限")
    return lo, hi


def gdt_limits(gdt_type: str, t: float) -> tuple[float, float]:
    """幾何公差折成尺寸鏈的上下限（公稱 0）。"""
    return (t / 2, -t / 2) if GDT_TYPES[gdt_type][2] == "sym" else (t, 0.0)


def clean_items(db: Session, rows: list) -> list[dict]:
    from app.models import SpcCharacteristic

    out = []
    for i, r in enumerate(rows or []):
        r = r or {}
        kind = r.get("kind") or "dim"
        if kind not in KINDS:
            fail(422, f"第 {i + 1} 項的種類只能是尺寸、幾何公差或一般公差")
        if kind == "dim":
            r = fits.apply_to_row(r)
        name = (r.get("label") or "").strip()
        nominal_raw = r.get("nominal")
        gdt_type = (r.get("gdt_type") or "").strip()
        gdt_value = r.get("gdt_value")
        if kind == "gdt" and not name and gdt_type in GDT_TYPES and gdt_value not in (None, ""):
            name = GDT_TYPES[gdt_type][0]
        if not name and nominal_raw in (None, "") and not r.get("document_id") and gdt_value in (None, ""):
            continue  # 空白列略過
        label = f"第 {i + 1} 項（{name or '未命名'}）"
        if not name:
            fail(422, f"{label}請填寫尺寸名稱")
        direction = r.get("direction", 1)
        if direction not in (1, -1, "1", "-1", "+"):
            fail(422, f"{label}方向只能是 ＋ 或 −")
        general_class = ""
        t = None
        if kind == "gdt":
            if gdt_type not in GDT_TYPES:
                fail(422, f"{label}請選幾何公差種類")
            t = _num(gdt_value, f"{label}幾何公差值")
            if t is None or t <= 0:
                fail(422, f"{label}幾何公差值要大於 0")
            nominal = 0.0
            up, lo = gdt_limits(gdt_type, t)
        else:
            gdt_type = ""
            nominal = _num(nominal_raw, f"{label}公稱值")
            if kind == "general":
                general_class = (r.get("general_class") or "m").strip().lower()
                if nominal is None:
                    fail(422, f"{label}一般公差要先填公稱值")
                g = fits.general_tol(nominal, general_class)
                up, lo = g, -g
            else:
                up = _num(r.get("upper_tol"), f"{label}上公差") or 0.0
                lo = _num(r.get("lower_tol"), f"{label}下公差") or 0.0
        if up < lo:
            fail(422, f"{label}上公差不能小於下公差")
        doc_id = r.get("document_id") or None
        if doc_id and not db.get(Document, doc_id):
            fail(404, f"{label}找不到零件文件")
        dist = r.get("dist") or "normal"
        if dist not in DISTS:
            fail(422, f"{label}分佈只能是常態、均勻、三角或偏斜")
        cpk = _num(r.get("cpk"), f"{label}Cpk")
        cpk = 1.0 if cpk is None else cpk
        if not 0.3 <= cpk <= 3:
            fail(422, f"{label}Cpk 要在 0.3～3 之間")
        shift = _num(r.get("mean_shift"), f"{label}平均偏移") or 0.0
        if not -100 <= shift <= 100:
            fail(422, f"{label}平均偏移要在 −100%～100% 之間")
        cost = r.get("cost_grade") or 2
        if cost not in COST_GRADES:
            fail(422, f"{label}加工難度只能是 1～3")
        alpha = _num(r.get("alpha"), f"{label}線膨脹係數")
        if alpha is not None and not -50 <= alpha <= 50:
            fail(422, f"{label}線膨脹係數要在 −50～50 ×10⁻⁶/K 之間")
        spc_id = r.get("spc_id") or None
        if spc_id and not db.get(SpcCharacteristic, spc_id):
            fail(404, f"{label}找不到 SPC 管制項目")
        out.append({
            "label": name[:200], "balloon": str(r.get("balloon") or "").strip()[:16],
            "direction": -1 if str(direction) == "-1" else 1, "nominal": nominal,
            "upper_tol": up, "lower_tol": lo, "document_id": doc_id, "note": (r.get("note") or "").strip()[:255],
            "kind": kind, "gdt_type": gdt_type, "gdt_value": t, "general_class": general_class, "dist": dist, "cpk": cpk,
            "mean_shift": shift, "spc_id": spc_id, "adjust": bool(r.get("adjust")), "cost_grade": cost, "alpha": alpha,
        })
    if len(out) > MAX_ITEMS:
        fail(422, f"尺寸鏈最多 {MAX_ITEMS} 項")
    if sum(1 for x in out if x["adjust"]) > 1:
        fail(422, "調整項（墊片）只能有一項")
    return out


# ---------------------------------------------------------------- 載入與輸出


def _options():
    return (
        selectinload(ToleranceStack.document).selectinload(Document.versions),
        selectinload(ToleranceStack.document).selectinload(Document.project),
        selectinload(ToleranceStack.created_by),
        selectinload(ToleranceStack.confirmed_by),
        selectinload(ToleranceStack.calc_document).selectinload(Document.versions),
        selectinload(ToleranceStack.items).selectinload(ToleranceStackItem.document).selectinload(Document.versions),
    )


def load(db: Session, sid: int) -> ToleranceStack:
    s = db.scalar(select(ToleranceStack).where(ToleranceStack.id == sid).options(*_options()))
    if not s:
        fail(404, "找不到公差分析")
    return s


def _user(u: User | None) -> dict | None:
    return {"id": u.id, "display_name": u.display_name} if u else None


def _rel_rev(d: Document | None) -> str | None:
    v = d.latest_released_version if d else None
    return v.revision if v else None


def can_edit(s: ToleranceStack, user: User) -> bool:
    return user.role == Role.admin or user.id == s.created_by_id


def changes(s: ToleranceStack) -> list[dict]:
    """已確認的分析中，組立或零件的發行版次和確認時不同的清單。"""
    if s.status != "confirmed":
        return []
    out, seen = [], set()

    def chk(d: Document | None, rev: str | None):
        if not d or d.id in seen:
            return
        seen.add(d.id)
        now = _rel_rev(d)
        if now != rev:
            out.append({"document_id": d.id, "doc_number": d.doc_number, "title": d.title, "from": rev, "to": now,
                        "text": f"{d.doc_number} 由 {rev + ' 版' if rev else '未發行'}變為 {now + ' 版' if now else '未發行'}"})

    chk(s.document, s.confirmed_revision)
    for it in s.items:
        chk(it.document, it.confirmed_revision)
    return out


def _doc_brief(d: Document) -> dict:
    return {"id": d.id, "doc_number": d.doc_number, "title": d.title, "doc_type": d.doc_type.value,
            "full_number": d.full_number, "released_revision": _rel_rev(d)}


def item_out(it: ToleranceStackItem) -> dict:
    p = item_calc(it)
    g = GDT_TYPES.get(it.gdt_type)
    return {
        "id": it.id, "seq": it.seq, "label": it.label, "balloon": it.balloon, "direction": it.direction,
        "nominal": it.nominal, "upper_tol": it.upper_tol, "lower_tol": it.lower_tol, "note": it.note,
        "document": _doc_brief(it.document) if it.document else None, "confirmed_revision": it.confirmed_revision,
        "max": p["max"] if p else None, "min": p["min"] if p else None,
        "kind": it.kind or "dim", "gdt_type": it.gdt_type, "gdt_value": it.gdt_value, "general_class": it.general_class,
        "gdt_symbol": g[1] if g else "", "gdt_note": GDT_NOTE[g[2]] if g else "",
        "dist": it.dist or "normal", "cpk": it.cpk if it.cpk is not None else 1.0, "mean_shift": it.mean_shift or 0.0,
        "spc_id": it.spc_id, "adjust": bool(it.adjust), "cost_grade": it.cost_grade or 2, "alpha": it.alpha,
    }


def spc_stats(db: Session | None, items) -> list[dict | None]:
    """尺寸鏈項目對應 SPC 管制項目的實績平均與標準差（資料點不足時回 None，改用分佈設定）。"""
    from app.models import SpcCharacteristic
    from app.services import spc

    out = []
    for it in items:
        sid = _opt(it, "spc_id", None)
        c = db.get(SpcCharacteristic, sid) if (db is not None and sid) else None
        if c is None:
            out.append(None)
            continue
        cap = spc.analyze(db, c, spc.points(db, c))["capability"]
        if not cap.get("enough") or cap.get("std") is None:
            out.append({"number": c.number, "name": c.name, "enough": False, "count": cap.get("count")})
            continue
        out.append({"number": c.number, "name": c.name, "enough": True, "count": cap["count"], "mean": cap["mean"],
                    "std": cap["std"], "cpk": cap.get("cpk"), "low": bool(cap.get("cpk") is not None and cap["cpk"] < c.cpk_target)})
    return out


def _usable(sp: list) -> list:
    return [x if x and x.get("enough") else None for x in sp]


def inputs_hash(s: ToleranceStack) -> str:
    raw = [[it.kind, it.nominal, it.upper_tol, it.lower_tol, it.direction, it.dist, it.cpk, it.mean_shift, it.spc_id, it.alpha]
           for it in s.items]
    return hashlib.sha1(json.dumps([raw, s.req_lower, s.req_upper, s.delta_t, s.mc_runs, s.mc_seed], default=str).encode()).hexdigest()[:16]


def stack_out(s: ToleranceStack, user: User | None = None, full: bool = True) -> dict:
    from sqlalchemy.orm import object_session

    d = s.document
    sp = spc_stats(object_session(s), s.items) if any(it.spc_id for it in s.items) else [None] * len(s.items)
    calc = calculate(s.items, s.req_lower, s.req_upper, spc=_usable(sp))
    hot = calculate(s.items, s.req_lower, s.req_upper, s.delta_t, _usable(sp)) if s.delta_t and any(it.alpha for it in s.items) else None
    ch = changes(s)
    out = {
        "id": s.id,
        "number": s.number,
        "title": s.title,
        "document": _doc_brief(d),
        "project": {"id": d.project.id, "code": d.project.code, "name": d.project.name} if d.project else None,
        "description": s.description,
        "req_lower": s.req_lower,
        "req_upper": s.req_upper,
        "unit": s.unit,
        "status": s.status,
        "result": s.result if s.status == "confirmed" else worst(calc["result"], hot["result"] if hot else ""),
        "confirmed_by": _user(s.confirmed_by),
        "confirmed_at": s.confirmed_at.isoformat() if s.confirmed_at else None,
        "confirmed_revision": s.confirmed_revision,
        "created_by": _user(s.created_by),
        "created_at": s.created_at.isoformat(),
        "updated_at": s.updated_at.isoformat() if s.updated_at else None,
        "item_count": len(s.items),
        "calc": {k: v for k, v in calc.items() if k not in ("contributions", "stats")},
        "calc_hot": {k: v for k, v in hot.items() if k not in ("contributions", "stats")} if hot else None,
        "stale": bool(ch),
        "changes": ch,
        "template": s.template or "",
        "template_name": TEMPLATES[s.template]["name"] if s.template in TEMPLATES else "",
        "delta_t": s.delta_t,
        "mc_runs": s.mc_runs or MC_DEFAULT,
        "mc_seed": s.mc_seed or 1,
        "mc": ({**s.mc_result, "outdated": s.mc_result.get("hash") != inputs_hash(s)} if s.mc_result else None),
        "shim_step": (s.shim or {}).get("step"),
        "calc_document": _doc_brief(s.calc_document) if s.calc_document else None,
    }
    if full:
        rows = [item_out(it) for it in s.items]
        for r, c, st, x in zip(rows, calc["contributions"], calc["stats"], sp):
            r["contribution"] = c
            r["stat"] = st
            r["spc"] = x
        out["items"] = rows
    if user is not None:
        out["can_edit"] = can_edit(s, user) and s.status == "draft"
        out["can_reopen"] = can_edit(s, user) and s.status == "confirmed"
        out["can_delete"] = user.role == Role.admin or (can_edit(s, user) and s.status == "draft")
    return out


# ---------------------------------------------------------------- 建立與修改


def _apply_header(s: ToleranceStack, data: dict) -> None:
    if "title" in data:
        title = (data.get("title") or "").strip()
        if not title:
            fail(422, "請填寫標題")
        s.title = title[:255]
    if "description" in data:
        s.description = data.get("description") or ""
    if "unit" in data:
        s.unit = (data.get("unit") or "mm").strip()[:16] or "mm"
    if "req_lower" in data or "req_upper" in data:
        s.req_lower, s.req_upper = clean_requirement(data.get("req_lower", s.req_lower), data.get("req_upper", s.req_upper))
    if "delta_t" in data:
        dt = _num(data.get("delta_t"), "溫度差 ΔT")
        if dt is not None and not -100 <= dt <= 200:
            fail(422, "溫度差 ΔT 要在 −100～200 °C 之間")
        s.delta_t = dt or None
    if "mc_runs" in data and data.get("mc_runs") is not None:
        n = int(_num(data["mc_runs"], "模擬次數") or MC_DEFAULT)
        if not MC_MIN <= n <= MC_MAX:
            fail(422, f"模擬次數要在 {MC_MIN:,}～{MC_MAX:,} 之間")
        s.mc_runs = n
    if "mc_seed" in data and data.get("mc_seed") is not None:
        s.mc_seed = int(_num(data["mc_seed"], "亂數種子") or 1)
    if "shim_step" in data:
        st = _num(data.get("shim_step"), "墊片級距")
        if st is not None and not 0.001 <= st <= 5:
            fail(422, "墊片級距要在 0.001～5 mm 之間")
        s.shim = {"step": st} if st else None


def _set_items(s: ToleranceStack, rows: list[dict]) -> None:
    s.items = [ToleranceStackItem(seq=i + 1, **r) for i, r in enumerate(rows)]


def bom_rows(db: Session, doc: Document) -> list[dict]:
    """組立 BOM（最新發行版，沒有就用目前版本）的子件，每個子件一列，尺寸待填。"""
    v = doc.latest_released_version or doc.latest_version
    if not v:
        return []
    lines = db.scalars(select(BomLine).where(BomLine.version_id == v.id)
                       .options(selectinload(BomLine.child_document), selectinload(BomLine.child_part))
                       .order_by(BomLine.line_no)).all()
    rows, seen = [], set()
    for ln in lines:
        if ln.child_document:
            if ln.child_document_id in seen:
                continue
            seen.add(ln.child_document_id)
            label, doc_id = ln.child_document.title or ln.child_document.doc_number, ln.child_document_id
        elif ln.child_part:
            label, doc_id = f"{ln.child_part.part_number} {ln.child_part.name}".strip(), None
        else:
            label, doc_id = f"{ln.raw_number} {ln.raw_name}".strip(), None
        if not label:
            continue
        rows.append({"label": label[:200], "balloon": ln.find_no[:16], "direction": 1, "nominal": None, "upper_tol": 0.0,
                     "lower_tol": 0.0, "document_id": doc_id, "note": ""})
    return rows[:MAX_ITEMS]


def create(db: Session, user: User, data: dict) -> ToleranceStack:
    doc = db.scalar(select(Document).where(Document.id == data.get("document_id")).options(selectinload(Document.versions)))
    if not doc:
        fail(404, "找不到組立文件")
    if doc.doc_type not in TARGET_TYPES:
        fail(422, "公差分析只能掛在 3D 模型或 2D 圖面上")
    s = ToleranceStack(document=doc, created_by_id=user.id, status="draft", unit="mm")
    _apply_header(s, {"title": data.get("title"), **{k: data[k] for k in ("description", "unit", "req_lower", "req_upper", "delta_t",
                                                                          "mc_runs", "mc_seed", "shim_step") if k in data}})
    tpl = data.get("template") or ""
    if tpl and tpl not in TEMPLATES:
        fail(422, "不認得的範本")
    s.template = tpl
    rows = clean_items(db, data.get("items") or [])
    if tpl:
        rows = clean_items(db, [dict(x) for x in TEMPLATES[tpl]["items"]]) + rows
        if not s.description:
            s.description = TEMPLATES[tpl]["description"]
    if data.get("from_bom"):
        rows += bom_rows(db, doc)
    if len(rows) > MAX_ITEMS:
        fail(422, f"尺寸鏈最多 {MAX_ITEMS} 項")
    db.add(s)
    _set_items(s, rows)
    db.flush()
    s.number = f"TS-{s.id:05d}"
    db.flush()
    audit.log(db, user, "ts_create", "tolerance_stack", s.id, number=s.number, document=doc.doc_number, items=len(rows))
    return s


def update(db: Session, s: ToleranceStack, user: User, data: dict) -> None:
    if not can_edit(s, user):
        fail(403, "只有建立人或管理員可以修改公差分析")
    if s.status != "draft":
        fail(409, "公差分析已確認，請先重新開啟")
    _apply_header(s, data)
    if data.get("items") is not None:
        _set_items(s, clean_items(db, data["items"]))
    db.flush()
    audit.log(db, user, "ts_update", "tolerance_stack", s.id, number=s.number, fields=sorted(data.keys()))


def delete(db: Session, s: ToleranceStack, user: User) -> None:
    if user.role != Role.admin and (s.status != "draft" or not can_edit(s, user)):
        fail(409, "只能刪除自己編輯中的公差分析；已確認的請找管理員")
    audit.log(db, user, "ts_delete", "tolerance_stack", s.id, number=s.number)
    db.delete(s)
    db.flush()


def confirm(db: Session, s: ToleranceStack, user: User) -> None:
    if not can_edit(s, user):
        fail(403, "只有建立人或管理員可以確認公差分析")
    if s.status != "draft":
        fail(409, "公差分析已經確認")
    if not s.items:
        fail(422, "請先填寫尺寸鏈")
    missing = [it for it in s.items if it.nominal is None]
    if missing:
        fail(422, f"還有 {len(missing)} 項沒填公稱值：" + "、".join(it.label for it in missing[:5]))
    sp = _usable(spc_stats(db, s.items))
    calc = calculate(s.items, s.req_lower, s.req_upper, spc=sp)
    res = calc["result"]
    if s.delta_t and any(it.alpha for it in s.items):
        res = worst(res, calculate(s.items, s.req_lower, s.req_upper, s.delta_t, sp)["result"])
    if res == "fail":
        fail(422, "判定為不合格，不能確認；請調整尺寸或公差後再確認")
    s.status, s.result = "confirmed", res
    s.confirmed_by_id, s.confirmed_at = user.id, utcnow()
    s.confirmed_revision = _rel_rev(s.document)
    for it in s.items:
        it.confirmed_revision = _rel_rev(it.document)
    db.flush()
    db.refresh(s)
    audit.log(db, user, "ts_confirm", "tolerance_stack", s.id, number=s.number, result=s.result or None,
              revision=s.confirmed_revision)


def reopen(db: Session, s: ToleranceStack, user: User) -> None:
    if not can_edit(s, user):
        fail(403, "只有建立人或管理員可以重新開啟")
    if s.status != "confirmed":
        fail(409, "公差分析尚未確認")
    s.status, s.result = "draft", ""
    s.confirmed_by_id, s.confirmed_at = None, None
    db.flush()
    audit.log(db, user, "ts_reopen", "tolerance_stack", s.id, number=s.number)


def copy(db: Session, s: ToleranceStack, user: User) -> ToleranceStack:
    rows = [{"label": it.label, "balloon": it.balloon, "direction": it.direction, "nominal": it.nominal,
             "upper_tol": it.upper_tol, "lower_tol": it.lower_tol, "document_id": it.document_id, "note": it.note,
             "kind": it.kind or "dim", "gdt_type": it.gdt_type, "gdt_value": it.gdt_value, "general_class": it.general_class,
             "dist": it.dist or "normal", "cpk": it.cpk, "mean_shift": it.mean_shift, "spc_id": it.spc_id, "adjust": it.adjust,
             "cost_grade": it.cost_grade or 2, "alpha": it.alpha}
            for it in s.items]
    new = create(db, user, {"document_id": s.document_id, "title": f"{s.title}（複本）"[:255], "description": s.description,
                            "unit": s.unit, "req_lower": s.req_lower, "req_upper": s.req_upper, "delta_t": s.delta_t,
                            "mc_runs": s.mc_runs, "mc_seed": s.mc_seed, "shim_step": (s.shim or {}).get("step")})
    new.template = s.template
    _set_items(new, rows)
    db.flush()
    audit.log(db, user, "ts_copy", "tolerance_stack", new.id, number=new.number, source=s.number)
    return new


def dims(db: Session, doc_id: int) -> list[dict]:
    """零件最近一張有項目的檢驗單（P37）中的計量項目，供帶入尺寸。"""
    stmt = (select(Inspection).where(Inspection.document_id == doc_id).options(selectinload(Inspection.items),
            selectinload(Inspection.version)).order_by(Inspection.id.desc()))
    for x in db.scalars(stmt):
        rows = [{"balloon": it.balloon, "label": it.characteristic, "nominal": it.nominal, "upper_tol": it.upper_tol or 0.0,
                 "lower_tol": it.lower_tol or 0.0, "unit": it.unit, "source": f"{x.number}（{x.version.revision} 版）"}
                for it in x.items if it.item_type == "variable" and it.nominal is not None]
        if rows:
            return rows
    return []


# ---------------------------------------------------------------- P96 蒙地卡羅、公差分配、墊片、範本、計算書


def simulate(items, req_lower=None, req_upper=None, runs: int = MC_DEFAULT, seed: int = 1, delta_t: float | None = None,
             spc: list | None = None) -> dict:
    """蒙地卡羅：依各項分佈抽樣加總封閉尺寸。逐項累加，記憶體只用一個長度 runs 的陣列。"""
    import numpy as np

    if not MC_MIN <= runs <= MC_MAX:
        fail(422, f"模擬次數要在 {MC_MIN:,}～{MC_MAX:,} 之間")
    parts = [item_calc(it, delta_t) for it in items]
    if not parts or any(p is None for p in parts):
        fail(422, "還有項目沒填公稱值，不能模擬")
    spc = spc or [None] * len(parts)
    rng = np.random.default_rng(seed)
    total = np.zeros(runs)
    for it, p, sp in zip(items, parts, spc):
        d, half = p["d"], p["half"]
        mid = d * p["mid"]  # 項目本身（不帶方向）的中心
        if half <= EPS and not (sp and sp.get("std")):
            total += d * mid
            continue
        if sp and sp.get("std") is not None:
            x = rng.normal(sp["mean"], sp["std"], runs)
        else:
            dist = _opt(it, "dist", "normal")
            shift = _opt(it, "mean_shift", 0.0) / 100 * half
            if dist == "uniform":
                x = rng.uniform(mid + shift - half, mid + shift + half, runs)
            elif dist == "triangular":
                x = rng.triangular(mid + shift - half, mid + shift, mid + shift + half, runs)
            elif dist == "skew":
                lo_, hi_ = mid - half, mid + half
                x = rng.triangular(lo_, lo_ if shift < 0 else hi_, hi_, runs)
            else:
                x = rng.normal(mid + shift, half / (3 * (_opt(it, "cpk", 1.0) or 1.0)), runs)
        total += d * x
    mean, std = float(total.mean()), float(total.std(ddof=1))
    lo_n = int((total < req_lower).sum()) if req_lower is not None else 0
    hi_n = int((total > req_upper).sum()) if req_upper is not None else 0
    counts, edges = np.histogram(total, bins=40)
    sides = []
    if std > EPS:
        if req_upper is not None:
            sides.append((req_upper - mean) / (3 * std))
        if req_lower is not None:
            sides.append((mean - req_lower) / (3 * std))
    return {
        "runs": runs, "seed": seed, "mean": mean, "std": std, "min": float(total.min()), "max": float(total.max()),
        "q_low": float(np.quantile(total, 0.00135)), "q_high": float(np.quantile(total, 0.99865)),
        "ppm_low": lo_n / runs * 1e6, "ppm_high": hi_n / runs * 1e6, "ppm": (lo_n + hi_n) / runs * 1e6,
        "cpk": min(sides) if sides else None,
        "histogram": {"counts": [int(c) for c in counts], "edges": [float(e) for e in edges]},
    }


def run_simulation(db: Session, s: ToleranceStack, user: User) -> dict:
    if not can_edit(s, user):
        fail(403, "只有建立人或管理員可以執行模擬")
    sp = _usable(spc_stats(db, s.items))
    r = simulate(s.items, s.req_lower, s.req_upper, s.mc_runs or MC_DEFAULT, s.mc_seed or 1, spc=sp)
    if s.delta_t and any(it.alpha for it in s.items):
        h = simulate(s.items, s.req_lower, s.req_upper, s.mc_runs or MC_DEFAULT, s.mc_seed or 1, s.delta_t, sp)
        r["hot"] = {k: h[k] for k in ("mean", "std", "ppm", "ppm_low", "ppm_high", "cpk", "q_low", "q_high")}
    r["hash"] = inputs_hash(s)
    r["at"] = utcnow().isoformat()
    s.mc_result = r
    db.flush()
    audit.log(db, user, "ts_simulate", "tolerance_stack", s.id, number=s.number, runs=r["runs"], ppm=round(r["ppm"], 1))
    return r


def tol_unit(d: float) -> float:
    """ISO 286 公差單位 i（μm）= 0.45∛D + 0.001D。"""
    d = max(abs(d), 1.0)
    return 0.45 * d ** (1 / 3) + 0.001 * d


def it_grade_for(d: float, width: float) -> int | None:
    """公差帶寬 width（mm）可以做到的最嚴 IT 等級（IT 值 ≤ 寬度的最大等級）；500 mm 以上不判。"""
    if not 0 < abs(d) <= 500 or width <= 0:
        return None
    best = None
    for g in range(1, 19):
        if fits.it_value(max(abs(d), 0.0001), g) / 1000 <= width + EPS:
            best = g
    return best


def allocate(items, req_lower, req_upper, method: str = "wc") -> dict:
    """公差分配：可調整的尺寸項（尺寸、一般公差，非調整項）依 ISO 286 公差單位 × 加工難度權重分配，
    讓 WC（或統計 3σ）剛好落在設計要求內。幾何公差與調整項視為固定。"""
    if req_lower is None or req_upper is None:
        fail(422, "公差分配需要設計要求的上下限")
    if method not in ("wc", "rss"):
        fail(422, "分配方法只能是 WC 或 RSS")
    parts = [item_calc(it) for it in items]
    if not parts or any(p is None for p in parts):
        fail(422, "還有項目沒填公稱值，不能分配")
    calc = calculate(items, req_lower, req_upper)
    half_req = (req_upper - req_lower) / 2
    center = (req_upper + req_lower) / 2
    mean = sum(p["mid"] for p in parts)
    offset = mean - center
    usable = half_req - abs(offset)
    var_idx = [i for i, it in enumerate(items) if _opt(it, "kind", "dim") in ("dim", "general") and not _opt(it, "adjust", False)
               and abs(_opt(it, "nominal", 0.0)) > EPS]
    fixed = [parts[i]["half"] for i in range(len(items)) if i not in var_idx]
    w = {i: COST_WEIGHT.get(_opt(items[i], "cost_grade", 2), 1.0) * tol_unit(_opt(items[i], "nominal", 1.0)) for i in var_idx}
    if method == "wc":
        remain = usable - sum(fixed)
        k = remain / sum(w.values()) if w else 0.0
    else:
        remain2 = usable ** 2 - sum(f * f for f in fixed)
        remain = math.sqrt(remain2) if remain2 > 0 else -1.0
        k = remain / math.sqrt(sum(x * x for x in w.values())) if w else 0.0
    advice = []
    if abs(offset) > EPS:
        advice.append(f"尺寸鏈中心 {mean:.4g} 和設計要求中心 {center:.4g} 差 {offset:+.4g}，建議先調整公稱值或用調整項（墊片）補正")
    if not var_idx:
        advice.append("沒有可以分配的尺寸項（幾何公差與調整項不分配）")
    if remain <= EPS:
        advice.append("固定項目（幾何公差、調整項）加上中心偏移已經用完設計要求，請放寬要求、收緊幾何公差或改用調整項")
        k = 0.0
    contrib = calc["contributions"]
    rows = []
    for i in var_idx:
        it, p = items[i], parts[i]
        h = math.floor(k * w[i] * 1e4) / 1e4 if k > 0 else 0.0
        nom = _opt(it, "nominal", 0.0)
        cur = p["half"]
        rows.append({
            "index": i, "label": _opt(it, "label", ""), "nominal": nom, "current_half": cur, "suggested_half": h,
            "it_grade": it_grade_for(nom, 2 * h) if h > 0 else None, "cost_grade": _opt(it, "cost_grade", 2),
            "contribution_pct": (contrib[i] or {}).get("wc_pct" if method == "wc" else "rss_pct"),
            "action": "tighten" if h < cur - EPS else ("loosen" if h > cur + EPS else "keep"),
        })
    priority = sorted([r for r in rows if r["action"] == "tighten"], key=lambda r: (-(r["contribution_pct"] or 0), r["cost_grade"]))
    return {"method": method, "half_req": half_req, "offset": offset, "usable_half": usable, "fixed_half": sum(fixed),
            "k": k, "items": rows, "priority": [r["index"] for r in priority], "advice": advice, "result": calc["result"]}


def shim_plan(items, req_lower, req_upper, step: float | None = None) -> dict | None:
    """墊片分級：調整項以外的尺寸合計（WC 範圍）分成幾區，每區用一種厚度，讓封閉尺寸落在設計要求內。"""
    idx = [i for i, it in enumerate(items) if _opt(it, "adjust", False)]
    if not idx:
        return None
    if req_lower is None or req_upper is None:
        return {"error": "墊片分級需要設計要求的上下限"}
    a = idx[0]
    rest = [item_calc(it) for i, it in enumerate(items) if i != a]
    adj = items[a]
    if any(p is None for p in rest):
        return {"error": "還有項目沒填公稱值"}
    d = -1 if _opt(adj, "direction", 1) == -1 else 1
    up_s, lo_s = _opt(adj, "upper_tol", 0.0), _opt(adj, "lower_tol", 0.0)
    rmin, rmax = sum(p["min"] for p in rest), sum(p["max"] for p in rest)
    width = req_upper - req_lower
    max_step = width - (up_s - lo_s)
    if max_step <= EPS:
        return {"error": f"設計要求寬 {width:.4g} 不大於墊片本身的公差 {up_s - lo_s:.4g}，無法分級"}
    auto = math.floor(max_step * 100) / 100 or math.floor(max_step * 1000) / 1000
    st = step or auto
    if st > max_step + EPS:
        return {"error": f"級距 {st:g} 超過可用的最大級距 {max_step:.4g}"}
    n = max(1, math.ceil((rmax - rmin) / st - EPS))
    classes = []
    for k in range(n):
        lo_r = rmin + k * st
        hi_r = min(lo_r + st, rmax) if k < n - 1 else rmax
        if d == 1:
            lb, ub = req_lower - lo_r - lo_s, req_upper - hi_r - up_s
        else:
            lb, ub = hi_r - req_upper - lo_s, lo_r - req_lower - up_s
        t = math.ceil(lb * 100 - EPS) / 100
        if t > ub + EPS:
            t = lb
        classes.append({"from": lo_r, "to": hi_r, "thickness": round(t, 4)})
    warning = ""
    neg = min(c["thickness"] for c in classes)
    if neg < 0:
        warning = (f"有 {sum(1 for c in classes if c['thickness'] < 0)} 級的墊片厚度是負值，實際做不到；"
                   f"請把墊片公稱加大到至少 {math.ceil(-neg * 100 - EPS) / 100:g}，並把相對的固定尺寸調整同樣的量")
    return {"index": a, "label": _opt(adj, "label", ""), "direction": d, "rest_min": rmin, "rest_max": rmax, "step": st,
            "max_step": max_step, "count": n, "classes": classes, "warning": warning}


def analysis(db: Session | None, s: ToleranceStack, method: str = "wc") -> dict:
    out: dict = {"shim": shim_plan(s.items, s.req_lower, s.req_upper, (s.shim or {}).get("step"))}
    try:
        out["allocation"] = allocate(s.items, s.req_lower, s.req_upper, method)
    except VersioningError as e:
        out["allocation"] = {"error": e.message}
    return out


# 轉台與搖擺頭常用尺寸鏈（公稱留空，請依圖面填；幾何公差給常用值，請依圖面修改）
TEMPLATES = {
    "axial_gap": {
        "name": "轉台軸向間隙（軸承端蓋）",
        "description": "封閉尺寸＝軸承端蓋壓住外環後的軸向間隙，正值為間隙。設計要求例：0.02～0.08 mm。"
                       "調整墊片是調整項，可算墊片分級。",
        "items": [
            {"label": "箱體軸承座深度", "direction": 1, "kind": "dim", "cost_grade": 2},
            {"label": "端蓋凸台高", "direction": -1, "kind": "dim", "cost_grade": 1},
            {"label": "軸承外環寬", "direction": -1, "kind": "dim", "note": "依軸承型錄寬度公差"},
            {"label": "隔環寬", "direction": -1, "kind": "dim", "cost_grade": 1},
            {"label": "調整墊片", "direction": 1, "kind": "dim", "nominal": 0.0, "upper_tol": 0.005, "lower_tol": -0.005, "adjust": True},
            {"label": "端蓋接合面垂直度", "direction": 1, "kind": "gdt", "gdt_type": "perpendicularity", "gdt_value": 0.01},
        ],
    },
    "crb_preload": {
        "name": "交叉滾子軸承預壓（壓入量）",
        "description": "封閉尺寸＝壓板壓住交叉滾子軸承外環的壓入量，正值為壓入（預壓）。設計要求例：0.01～0.03 mm。",
        "items": [
            {"label": "軸承外環寬", "direction": 1, "kind": "dim", "note": "依軸承型錄寬度公差"},
            {"label": "壓板凸台高", "direction": 1, "kind": "dim", "cost_grade": 2},
            {"label": "箱體台階深度", "direction": -1, "kind": "dim", "cost_grade": 2},
            {"label": "調整墊片", "direction": -1, "kind": "dim", "nominal": 0.0, "upper_tol": 0.005, "lower_tol": -0.005, "adjust": True},
            {"label": "座面平行度", "direction": -1, "kind": "gdt", "gdt_type": "parallelism", "gdt_value": 0.005},
        ],
    },
    "cam_center": {
        "name": "滾齒凸輪與轉盤滾子中心距",
        "description": "封閉尺寸＝凸輪軸心到轉盤滾子節圓的實際中心距偏差，影響背隙與預壓。設計要求例：−0.01～+0.01 mm。",
        "items": [
            {"label": "箱體凸輪軸孔到轉盤軸心距", "direction": 1, "kind": "dim", "cost_grade": 3},
            {"label": "轉盤滾子節圓半徑", "direction": -1, "kind": "dim", "cost_grade": 3},
            {"label": "凸輪節圓半徑", "direction": -1, "kind": "dim", "cost_grade": 3},
            {"label": "凸輪軸承座位置度", "direction": 1, "kind": "gdt", "gdt_type": "position", "gdt_value": 0.01},
            {"label": "轉盤軸承徑向偏轉", "direction": 1, "kind": "gdt", "gdt_type": "runout", "gdt_value": 0.005},
            {"label": "凸輪軸偏心調整", "direction": 1, "kind": "dim", "nominal": 0.0, "upper_tol": 0.002, "lower_tol": -0.002,
             "adjust": True},
        ],
    },
    "swivel_coaxial": {
        "name": "搖擺頭兩側軸承座同軸",
        "description": "封閉尺寸＝兩側轉軸中心的偏差（公稱 0），影響轉軸卡滯與精度。設計要求例：−0.01～+0.01 mm。",
        "items": [
            {"label": "左側軸承座同心度", "direction": 1, "kind": "gdt", "gdt_type": "concentricity", "gdt_value": 0.01},
            {"label": "右側軸承座同心度", "direction": -1, "kind": "gdt", "gdt_type": "concentricity", "gdt_value": 0.01},
            {"label": "箱體兩孔位置度", "direction": 1, "kind": "gdt", "gdt_type": "position", "gdt_value": 0.01},
            {"label": "軸承徑向偏轉", "direction": 1, "kind": "gdt", "gdt_type": "runout", "gdt_value": 0.004},
        ],
    },
}


def templates_out() -> list[dict]:
    return [{"code": k, "name": v["name"], "description": v["description"],
             "items": [{"label": x["label"], "direction": x["direction"], "kind": x["kind"], "gdt_type": x.get("gdt_type", ""),
                        "adjust": bool(x.get("adjust"))} for x in v["items"]]} for k, v in TEMPLATES.items()]


def to_calc(db: Session, user: User, s: ToleranceStack, calc_document_id: int | None = None, new: dict | None = None) -> Document:
    """結果寫入計算書（P34）：名稱前綴分析編號，重寫時取代同編號的項目；建立和組立的關聯。"""
    from app.models import CalcLink, DocState
    from app.services import calcs, mech_calc, versioning

    if not can_edit(s, user):
        fail(403, "只有建立人或管理員可以寫入計算書")
    if any(it.nominal is None for it in s.items) or not s.items:
        fail(422, "尺寸鏈還沒填完，不能寫入計算書")
    if calc_document_id:
        calc = db.get(Document, calc_document_id)
        if calc is None:
            fail(404, "找不到計算書")
        if calc.doc_type != DocType.calculation:
            fail(422, "請選「計算書」類型的文件")
    else:
        title = ((new or {}).get("title") or "").strip() or f"{s.title}公差分析計算書"
        upload = mech_calc._upload(export_report(s), f"{s.number}.xlsx")
        calc = versioning.create_document(db, user, title=title[:255], doc_type=DocType.calculation, upload=upload,
                                          doc_number=(new or {}).get("doc_number") or None, description=f"由公差分析 {s.number} 建立")
    if calc.state != DocState.in_work:
        fail(409, "計算書已發行或審核中，請先開新版次再寫入")
    o = stack_out(s)
    c, mc = o["calc"], o["mc"]
    prefix = f"{s.number} "
    rows = [
        {"name": "WC 最小", "value": c["wc"]["min"], "unit": s.unit}, {"name": "WC 最大", "value": c["wc"]["max"], "unit": s.unit},
        {"name": "統計 3σ 最小", "value": c["rss"]["min"], "unit": s.unit, "criterion": ">=" if s.req_lower is not None else "",
         "limit": s.req_lower},
        {"name": "統計 3σ 最大", "value": c["rss"]["max"], "unit": s.unit, "criterion": "<=" if s.req_upper is not None else "",
         "limit": s.req_upper},
        {"name": "估計合格率", "value": c["yield_pct"], "unit": "%"},
    ]
    if mc and not mc["outdated"]:
        rows += [{"name": "蒙地卡羅不良率", "value": round(mc["ppm"], 2), "unit": "ppm"},
                 {"name": "封閉尺寸 Cpk", "value": round(mc["cpk"], 3) if mc["cpk"] is not None else None, "unit": ""}]
    if o["calc_hot"]:
        h = o["calc_hot"]
        rows += [{"name": f"ΔT {s.delta_t:g}°C 統計最小", "value": h["rss"]["min"], "unit": s.unit,
                  "criterion": ">=" if s.req_lower is not None else "", "limit": s.req_lower},
                 {"name": f"ΔT {s.delta_t:g}°C 統計最大", "value": h["rss"]["max"], "unit": s.unit,
                  "criterion": "<=" if s.req_upper is not None else "", "limit": s.req_upper}]
    sheet = calcs.get_sheet(db, calc)
    old = [r for r in (sheet.results if sheet else []) if not str(r.get("name", "")).startswith(prefix)]
    new_rows = [{**r, "name": f"{prefix}{r['name']}"[:100], "value": None if r["value"] is None else round(r["value"], 6)} for r in rows]
    summary = (sheet.summary if sheet and sheet.summary else "") or \
        f"公差疊加分析 {s.number} {s.title}：{RESULTS.get(o['result'], '未判定')}（JIS B 0401／ISO 286、JIS B 0405、JIS B 0021／ISO 1101）"
    kind = sheet.kind if sheet and sheet.kind != "other" else "fit"
    calcs.save_sheet(db, calc, user, {"kind": kind, "summary": summary, "results": old + new_rows})
    if not db.scalar(select(CalcLink.id).where(CalcLink.calc_document_id == calc.id, CalcLink.target_document_id == s.document_id)):
        calcs.add_link(db, calc, s.document, user, note=f"公差分析 {s.number}")
    s.calc_document_id = calc.id
    db.flush()
    audit.log(db, user, "ts_to_calc", "tolerance_stack", s.id, number=s.number, calc=calc.full_number)
    return calc


# ---------------------------------------------------------------- 發行通知


def _related(db: Session, doc_id: int) -> list[ToleranceStack]:
    ids = set(db.scalars(select(ToleranceStack.id).where(ToleranceStack.document_id == doc_id)).all())
    ids |= set(db.scalars(select(ToleranceStackItem.stack_id).where(ToleranceStackItem.document_id == doc_id)).all())
    if not ids:
        return []
    return list(db.scalars(select(ToleranceStack).where(ToleranceStack.id.in_(ids)).options(*_options())
                           .order_by(ToleranceStack.id.desc())).all())


def on_released(db: Session, doc: Document, user: User) -> None:
    """組立或零件發行新版次：通知用到它的已確認分析的建立人與確認人。"""
    for s in _related(db, doc.id):
        if s.status != "confirmed":
            continue
        if not any(c["document_id"] == doc.id for c in changes(s)):
            continue
        notify(db, [s.created_by, s.confirmed_by], f"公差分析需重新確認：{s.number}",
               f"{doc.doc_number} {doc.title} 已發行 {_rel_rev(doc)} 版，請確認公差分析 {s.number} {s.title} 是否仍適用",
               f"/tolerance-stacks/{s.id}", exclude=user)


# ---------------------------------------------------------------- 查詢


def search(db: Session, user: User, *, q: str = "", project_id: int | None = None, result: str = "", stale: bool = False,
           mine: bool = False) -> list[ToleranceStack]:
    stmt = select(ToleranceStack).join(Document, ToleranceStack.document_id == Document.id).options(*_options())
    if project_id:
        stmt = stmt.where(Document.project_id == project_id)
    if result == "draft":
        stmt = stmt.where(ToleranceStack.status == "draft")
    elif result:
        stmt = stmt.where(ToleranceStack.status == "confirmed", ToleranceStack.result == result)
    if mine:
        stmt = stmt.where(ToleranceStack.created_by_id == user.id)
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(ToleranceStack.number.ilike(like), ToleranceStack.title.ilike(like), Document.doc_number.ilike(like),
                              Document.title.ilike(like)))
    rows = list(db.scalars(stmt.order_by(ToleranceStack.id.desc())).all())
    if stale:
        rows = [s for s in rows if changes(s)]
    return rows


def for_document(db: Session, doc: Document, user: User) -> dict:
    rows = _related(db, doc.id)
    items = [stack_out(s, user, full=False) | {"role": "assembly" if s.document_id == doc.id else "part"} for s in rows]
    return {"items": items, "stale": sum(1 for r in items if r["stale"]), "applicable": doc.doc_type in TARGET_TYPES}


def for_impact(db: Session, doc: Document) -> list[dict]:
    return [{"id": s.id, "number": s.number, "title": s.title, "status": s.status, "result": s.result,
             "role": "assembly" if s.document_id == doc.id else "part"} for s in _related(db, doc.id)]


# ---------------------------------------------------------------- 匯出


def _style(ws, widths):
    from openpyxl.styles import Font, PatternFill

    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = w
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor=pdf_brand.XLSX_HEAD)
    ws.freeze_panes = "A2"


def _r(v, n=4):
    return None if v is None else round(v, n)


def _req_text(s: ToleranceStack) -> str:
    lo, hi = s.req_lower, s.req_upper
    if lo is None and hi is None:
        return "未設定"
    if hi is None:
        return f"≥ {lo:g} {s.unit}"
    if lo is None:
        return f"≤ {hi:g} {s.unit}"
    return f"{lo:g} ～ {hi:g} {s.unit}"


def export_report(s: ToleranceStack) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    o = stack_out(s)
    c = o["calc"]
    d = s.document
    wb = Workbook()
    ws = wb.active
    ws.title = "分析結果"
    head = [
        ("分析編號", s.number), ("標題", s.title), ("組立", number_with_revision(d, _rel_rev(d)) if _rel_rev(d) else d.full_number),
        ("組立名稱", d.title), ("設計要求", _req_text(s)), ("狀態", STATUS.get(s.status, s.status)),
        ("確認人", s.confirmed_by.display_name if s.confirmed_by else ""),
        ("確認時間", s.confirmed_at.strftime("%Y-%m-%d %H:%M") if s.confirmed_at else ""),
        ("需重新確認", "、".join(x["text"] for x in o["changes"]) or ""),
        ("", ""),
        ("公稱封閉尺寸", _r(c["nominal"])),
        ("WC 最小", _r(c["wc"]["min"]) if c["wc"] else None), ("WC 最大", _r(c["wc"]["max"]) if c["wc"] else None),
        ("WC 總公差 ±", _r(c["wc"]["tol"]) if c["wc"] else None),
        ("RSS 中心值", _r(c["rss"]["mean"]) if c["rss"] else None),
        ("RSS 最小", _r(c["rss"]["min"]) if c["rss"] else None), ("RSS 最大", _r(c["rss"]["max"]) if c["rss"] else None),
        ("RSS 總公差 ±", _r(c["rss"]["tol"]) if c["rss"] else None),
        ("估計合格率 %", c["yield_pct"]), ("判定", RESULTS.get(o["result"], "未判定")), ("說明", s.description),
    ]
    for k, val in head:
        ws.append([k, val])
        ws.cell(row=ws.max_row, column=1).font = Font(bold=True)
    ws.column_dimensions["A"].width = 14
    ws.column_dimensions["B"].width = 50

    it_ws = wb.create_sheet("尺寸鏈")
    it_ws.append(["項次", "泡泡號", "尺寸名稱", "零件", "方向", "公稱", "上公差", "下公差", "最大", "最小",
                  "WC 貢獻 %", "RSS 貢獻 %", "備註"])
    for r in o["items"]:
        cb = r["contribution"] or {}
        it_ws.append([r["seq"], r["balloon"], r["label"], r["document"]["doc_number"] if r["document"] else "",
                      "+" if r["direction"] == 1 else "-", r["nominal"], r["upper_tol"], r["lower_tol"], _r(r["max"]),
                      _r(r["min"]), cb.get("wc_pct"), cb.get("rss_pct"), r["note"]])
    _style(it_ws, [6, 8, 24, 16, 6, 10, 9, 9, 10, 10, 10, 10, 20])

    # P96：統計設定與幾何公差折算、蒙地卡羅、公差分配與墊片
    st_ws = wb.create_sheet("統計與幾何公差")
    st_ws.append(["項次", "尺寸名稱", "種類", "幾何公差／一般公差", "折算說明", "分佈", "Cpk", "平均偏移 %", "SPC", "σ", "加工難度",
                  "線膨脹係數 ×10⁻⁶/K", "調整項"])
    for r in o["items"]:
        g = GDT_TYPES.get(r["gdt_type"])
        spec = f"{g[1]} {g[0]} {r['gdt_value']:g}" if g else (f"JIS B 0405 {r['general_class']} 級" if r["kind"] == "general" else "")
        st_ws.append([r["seq"], r["label"], KINDS.get(r["kind"], r["kind"]), spec, r["gdt_note"], DISTS.get(r["dist"], r["dist"]),
                      r["cpk"], r["mean_shift"], (r["spc"] or {}).get("number", ""), _r((r["stat"] or {}).get("sigma"), 6),
                      COST_GRADES.get(r["cost_grade"], ""), r["alpha"], "是" if r["adjust"] else ""])
    _style(st_ws, [6, 24, 10, 22, 36, 8, 6, 10, 12, 10, 8, 14, 8])
    mc = o["mc"]
    if mc:
        mc_ws = wb.create_sheet("蒙地卡羅")
        for k, v in (("模擬次數", mc["runs"]), ("亂數種子", mc["seed"]), ("平均", _r(mc["mean"], 6)), ("標準差", _r(mc["std"], 6)),
                     ("最小", _r(mc["min"], 6)), ("最大", _r(mc["max"], 6)), ("0.135% 分位", _r(mc["q_low"], 6)),
                     ("99.865% 分位", _r(mc["q_high"], 6)), ("低於下限 ppm", _r(mc["ppm_low"], 2)), ("高於上限 ppm", _r(mc["ppm_high"], 2)),
                     ("不良率 ppm", _r(mc["ppm"], 2)), ("封閉尺寸 Cpk", _r(mc["cpk"], 3)),
                     ("輸入已變更需重跑", "是" if mc["outdated"] else "")):
            mc_ws.append([k, v])
        mc_ws.append([])
        mc_ws.append(["區間下限", "區間上限", "次數"])
        e = mc["histogram"]["edges"]
        for i, n in enumerate(mc["histogram"]["counts"]):
            mc_ws.append([_r(e[i], 6), _r(e[i + 1], 6), n])
        mc_ws.column_dimensions["A"].width = 16
        mc_ws.column_dimensions["B"].width = 16
    if s.req_lower is not None and s.req_upper is not None and all(it.nominal is not None for it in s.items) and s.items:
        an = analysis(None, s)
        al_ws = wb.create_sheet("公差分配與墊片")
        al = an["allocation"]
        if al.get("error"):
            al_ws.append(["公差分配", al["error"]])
        else:
            al_ws.append(["方法", "WC（依 ISO 286 公差單位 × 加工難度）"])
            for t in al["advice"]:
                al_ws.append(["建議", t])
            al_ws.append([])
            al_ws.append(["尺寸名稱", "公稱", "目前 ±", "建議 ±", "可做到 IT 等級", "貢獻 %", "建議"])
            for r in al["items"]:
                al_ws.append([r["label"], r["nominal"], _r(r["current_half"]), _r(r["suggested_half"]),
                              f"IT{r['it_grade']}" if r["it_grade"] else "", r["contribution_pct"],
                              {"tighten": "收緊", "loosen": "可放寬", "keep": "維持"}[r["action"]]])
        sh = an["shim"]
        if sh:
            al_ws.append([])
            if sh.get("error"):
                al_ws.append(["墊片分級", sh["error"]])
            else:
                al_ws.append([f"墊片分級（{sh['label']}，級距 {sh['step']:g}）", "其他尺寸合計從", "到", "墊片厚度"])
                for i, c in enumerate(sh["classes"], 1):
                    al_ws.append([f"第 {i} 級", _r(c["from"]), _r(c["to"]), c["thickness"]])
        _style(al_ws, [26, 12, 12, 12, 14, 10, 10])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_list(rows: list[ToleranceStack]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "公差分析"
    ws.append(["編號", "標題", "組立", "組立名稱", "項數", "設計要求", "WC 最小", "WC 最大", "RSS 最小", "RSS 最大", "估計合格率 %",
               "判定", "狀態", "需重新確認", "建立人"])
    for s in rows:
        o = stack_out(s, full=False)
        c = o["calc"]
        ws.append([s.number, s.title, s.document.doc_number, s.document.title, len(s.items), _req_text(s),
                   _r(c["wc"]["min"]) if c["wc"] else None, _r(c["wc"]["max"]) if c["wc"] else None,
                   _r(c["rss"]["min"]) if c["rss"] else None, _r(c["rss"]["max"]) if c["rss"] else None, c["yield_pct"],
                   RESULTS.get(o["result"], ""), STATUS.get(s.status, s.status), "是" if o["stale"] else "",
                   s.created_by.display_name if s.created_by else ""])
    _style(ws, [11, 28, 16, 20, 6, 16, 10, 10, 10, 10, 11, 9, 8, 10, 10])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

"""分度補償表產生（P98）。

由 P97 精度檢驗的 ISO 230-2 實測（角秒）算旋轉軸的螺距誤差補償與反向間隙補償：

- 誤差曲線 e(θ)＝（正向平均＋反向平均）÷2；補償點不在量測點上時線性內插，旋轉軸 360° 循環；以參考點歸零
- 螺距補償（絕對值）＝−e(θ)，可疊加機台參數裡目前的補償（量測時補償已啟用）
- 反向間隙補償＝各點反向差平均的絕對值（可疊加目前的背隙值）
- 換成控制器單位與格式：FANUC（增量值、倍率 3623、一圈總和為 0）、Siemens 840D（$AA_ENC_COMP 絕對值，度）、
  Heidenhain（.COM 表，度）、三菱 M80／M800（#4000 組＋#5001 起補償資料，絕對值）
- 每種輸出都用 `cnc_params.parse` 讀回比對，確認補償點數與數值一致
- 預估補償後的 A、R、B、E（每次往返減去實際寫入的補償量，含捨入）
- 寫入：在 P83 機台參數存新版；再驗：建立只含分度項目的 P97 檢驗單，完成後補償工作改為已驗證
"""

from __future__ import annotations

import io
import math

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import CompJob, Machine, MachineParamSet, PrecisionTest, PrecisionTestItem, Role, User, utcnow
from app.services import audit, i18n, pdf_brand
from app.services import cnc_params as cp
from app.services.versioning import VersioningError

CONTROLLERS = cp.CONTROLLERS
STATUS = {"draft": "草稿", "written": "已寫入參數", "verified": "已再驗", "cancelled": "已作廢"}
DEFAULT_AXIS = {"fanuc": "4", "siemens": "AX4", "heidenhain": "C", "mitsubishi": "C"}
FANUC_LIMITS = (7, 127, 32767)
EPS = 1e-9


def fail(status: int, message: str):
    raise VersioningError(status, message)


def _check_editor(user: User) -> None:
    if user.role not in (Role.admin, Role.engineer):
        fail(403, "只有工程師與管理員可以處理分度補償")


def _num(v, label: str, lo: float | None = None, hi: float | None = None) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        fail(422, f"{label}要是數字")
    if not math.isfinite(x) or (lo is not None and x < lo) or (hi is not None and x > hi):
        rng = f"（{lo:g}～{hi:g}）" if lo is not None and hi is not None else ""
        fail(422, f"{label}超出範圍{rng}")
    return x


# ---------------------------------------------------------------- 設定


def clean_settings(raw: dict | None, grid: dict) -> dict:
    raw = raw or {}
    tg = sorted(grid["targets"])
    span = tg[-1] - tg[0]
    step0 = min(b - a for a, b in zip(tg, tg[1:])) if len(tg) > 1 else 15
    interval = _num(raw.get("interval", step0), "補償間隔", 0.1, 180)
    rotary = raw.get("rotary", True) is not False
    ref = _num(raw.get("ref_angle", tg[0]), "參考點角度", -360, 360)
    if rotary:
        if abs(360 / interval - round(360 / interval)) > 1e-6:
            fail(422, "旋轉軸的補償間隔要能整除 360°")
        if span < 360 - 2 * step0 - EPS:
            fail(422, "旋轉軸的量測要涵蓋整圈（目標角度間隔一致、最後一點接近 360°）")
    unit = _num(raw.get("unit_deg", 0.001), "檢出單位", 1e-6, 0.1)
    limit = int(raw.get("fanuc_limit", 7))
    if limit not in FANUC_LIMITS:
        fail(422, "FANUC 每點增量上限只能是 7、127 或 32767")
    axes = {**DEFAULT_AXIS, **{k: str(v).strip()[:16] for k, v in (raw.get("axes") or {}).items() if k in CONTROLLERS and str(v).strip()}}
    if not axes["fanuc"].isdigit() or not 1 <= int(axes["fanuc"]) <= 32:
        fail(422, "FANUC 的軸要填軸號（1～32）")
    if not cp._AX.match(axes["siemens"]):
        fail(422, "Siemens 的軸名要像 AX4 或 C")
    for k in ("heidenhain", "mitsubishi"):
        if not cp._MIT_AX.match(axes[k]):
            fail(422, f"{CONTROLLERS[k]} 的軸名要像 A、B、C")
    return {
        "interval": interval, "rotary": rotary, "ref_angle": ref, "unit_deg": unit, "fanuc_limit": limit,
        "fanuc_start": int(_num(raw.get("fanuc_start", 0), "FANUC 補償點起始編號", 0, 1023)),
        "mit_group": int(_num(raw.get("mit_group", 0), "三菱補償組", 0, 9)),
        "mit_start": int(_num(raw.get("mit_start", 1), "三菱補償資料起始編號", 1, 4000)),
        "hh_mp_index": int(_num(raw.get("hh_mp_index", 4), "Heidenhain 軸序", 0, 8)),
        "backlash": raw.get("backlash", True) is not False,
        "stack": raw.get("stack", False) is True,
        "axes": axes,
    }


# ---------------------------------------------------------------- 計算


def _interp(xs: list[float], ys: list[float], x: float, rotary: bool) -> float:
    """線性內插；旋轉軸把第一點接到 +360°。"""
    if rotary:
        x0 = xs[0]
        x = x0 + ((x - x0) % 360.0)
        if xs[-1] < x0 + 360 - EPS:
            xs, ys = xs + [x0 + 360.0], ys + [ys[0]]
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    for i in range(1, len(xs)):
        if x <= xs[i] + EPS:
            a, b = xs[i - 1], xs[i]
            t = (x - a) / (b - a) if b - a > EPS else 0
            return ys[i - 1] + t * (ys[i] - ys[i - 1])
    return ys[-1]


def comp_points(s: dict, grid: dict) -> list[float]:
    tg = sorted(grid["targets"])
    if s["rotary"]:
        n = int(round(360 / s["interval"]))
        return [round(s["ref_angle"] + i * s["interval"], 6) for i in range(n + 1)]
    n = int(math.floor((tg[-1] - s["ref_angle"]) / s["interval"] + EPS))
    start = s["ref_angle"]
    return [round(start + i * s["interval"], 6) for i in range(n + 1)]


def _eval(tgt, up, dn) -> dict:
    import numpy as np

    from app.services import stiffness_tools

    r = stiffness_tools.iso230_eval(np.array(tgt, dtype=float), np.array(up, dtype=float), np.array(dn, dtype=float))
    rd = lambda a: [round(float(v), 3) for v in a]  # noqa: E731
    return {"a": round(r["a"], 3), "r": round(r["r"], 3), "b": round(r["b_max"], 3), "e": round(r["e"], 3), "m": round(r["m"], 3),
            "mean_up": rd(r["mu"]), "mean_down": rd(r["md"]), "s_up": rd(r["su"]), "s_down": rd(r["sd"])}


def existing_comp(cur: MachineParamSet | None, controller: str, axis: str, unit_deg: float) -> dict:
    """目前機台參數裡同軸的補償，換成（角度 → 角秒絕對值）與背隙角秒。"""
    out = {"pitch": None, "backlash": None, "version": cur.version if cur else None}
    if cur is None or cur.controller != controller:
        return out
    mag = 1.0
    if controller == "fanuc":
        mag = next((cp.num(p["value"]) or 1.0 for p in cur.params or [] if p["no"] == "3623" and p["axis"] == axis), 1.0)
    for c in cur.comp or []:
        if c["axis"] != axis:
            continue
        if c["kind"] == "pitch" and c["points"]:
            vals = [p["value"] for p in c["points"]]
            if controller == "fanuc":
                acc, vals2 = 0.0, []
                for v in vals:
                    acc += v * mag
                    vals2.append(acc)
                vals = vals2
            k = 3600.0 if controller in ("siemens", "heidenhain") else 3600.0 * unit_deg
            pos = [p["pos"] * (unit_deg if controller == "fanuc" else 1.0) for p in c["points"]]
            out["pitch"] = {"pos": pos, "arcsec": [v * k for v in vals]}
        if c["kind"] == "backlash" and c["points"]:
            k = 3600.0 if controller in ("siemens", "heidenhain") else 3600.0 * unit_deg
            out["backlash"] = c["points"][0]["value"] * k
    return out


def compute(grid: dict, settings: dict, controller: str, existing: dict | None = None) -> dict:
    """回傳補償表、各控制器數值與預估。grid 單位為角秒，目標依角度排序。"""
    s = settings
    order = sorted(range(len(grid["targets"])), key=lambda i: grid["targets"][i])
    tg = [float(grid["targets"][i]) for i in order]
    up = [[float(v) for v in grid["up"][i]] for i in order]
    dn = [[float(v) for v in grid["down"][i]] for i in order]
    before = _eval(tg, up, dn)
    e = [(a + b) / 2 for a, b in zip(before["mean_up"], before["mean_down"])]
    rev = [a - b for a, b in zip(before["mean_up"], before["mean_down"])]
    e_ref = _interp(tg, e, s["ref_angle"], s["rotary"])
    pts = comp_points(s, grid)
    corr = [-(_interp(tg, e, p, s["rotary"]) - e_ref) for p in pts]  # 本次修正量（角秒）
    if s["rotary"]:
        corr[-1] = corr[0]
    ex = existing or {}
    base = [0.0] * len(pts)
    stacked = bool(s["stack"] and ex.get("pitch"))
    if stacked:
        xp, yp = ex["pitch"]["pos"], ex["pitch"]["arcsec"]
        base = [_interp(xp, yp, p, s["rotary"]) for p in pts]
        b0 = base[0]
        base = [b - b0 for b in base]
    total = [b + c for b, c in zip(base, corr)]
    warnings: list[str] = []
    rbar = sum(rev) / len(rev)
    if any(r * rbar < 0 for r in rev) and abs(rbar) > EPS:
        warnings.append("各點反向差的正負號不一致，背隙補償只能修正平均值，請檢查機械")
    bl_delta = abs(rbar) if s["backlash"] else 0.0
    bl_base = ex.get("backlash") if (s["stack"] and ex.get("backlash") is not None) else 0.0
    bl_total = bl_base + bl_delta if s["backlash"] else None

    unit = s["unit_deg"] * 3600  # 一個檢出單位等於幾角秒
    ctrl: dict = {}
    # FANUC：增量、倍率
    counts = [round(t / unit) for t in total]
    incs = [counts[i] - counts[i - 1] for i in range(1, len(counts))]
    mag = 1
    while max((abs(x) for x in incs), default=0) / mag > s["fanuc_limit"] and mag < 100:
        mag += 1
    abs_m = [round(c / mag) for c in counts]
    f_inc = [0] + [abs_m[i] - abs_m[i - 1] for i in range(1, len(abs_m))]
    if max((abs(x) for x in f_inc), default=0) > s["fanuc_limit"]:
        warnings.append(f"FANUC 增量超出 ±{s['fanuc_limit']}（倍率已到 100），請縮小補償間隔或改用較大的上限")
    if mag > 1:
        warnings.append(f"FANUC 倍率 {mag}：補償解析度為 {mag} 個檢出單位（{mag * unit:.2f}″）")
    ctrl["fanuc"] = {"values": f_inc, "applied": [a * mag * unit for a in abs_m], "mag": mag,
                     "backlash": round(bl_total / unit) if bl_total is not None else None}
    ctrl["mitsubishi"] = {"values": counts, "applied": [c * unit for c in counts],
                          "backlash": round(bl_total / unit) if bl_total is not None else None}
    deg = [round(t / 3600, 6) for t in total]
    for k in ("siemens", "heidenhain"):
        ctrl[k] = {"values": deg, "applied": [d * 3600 for d in deg], "backlash": round(bl_total / 3600, 6) if bl_total is not None else None}

    # 預估：量測時已有的補償（base）＋本次實際寫入（applied − base）
    applied = ctrl[controller]["applied"]
    delta_at = lambda t: _interp(pts, [a - b for a, b in zip(applied, base)], t, s["rotary"])  # noqa: E731
    sign = 1 if rbar >= 0 else -1
    bl_applied = 0.0
    if bl_total is not None:
        bv = ctrl[controller]["backlash"]
        bl_applied = (bv * (unit if controller in ("fanuc", "mitsubishi") else 3600)) - (bl_base or 0)
    up2 = [[v + delta_at(t) - sign * bl_applied / 2 for v in row] for t, row in zip(tg, up)]
    dn2 = [[v + delta_at(t) + sign * bl_applied / 2 for v in row] for t, row in zip(tg, dn)]
    after = _eval(tg, up2, dn2)
    return {
        "targets": tg, "before": before, "predicted": after,
        "error": [round(x, 3) for x in e], "reversal": [round(x, 3) for x in rev], "reversal_mean": round(rbar, 3),
        "points": [{"pos": p, "correction": round(c, 3), "existing": round(b, 3), "total": round(t, 3)}
                   for p, c, b, t in zip(pts, corr, base, total)],
        "backlash": {"measured": round(abs(rbar), 3), "existing": None if bl_base is None else round(bl_base, 3),
                     "total": None if bl_total is None else round(bl_total, 3)} if s["backlash"] else None,
        "stacked": stacked, "controllers": ctrl, "warnings": warnings,
    }


# ---------------------------------------------------------------- 控制器格式


def render(controller: str, s: dict, res: dict) -> dict:
    """回傳 {files: [{name, text}], params: [{no, axis, value}], comp: [...]}；comp 為寫入 P83 的內容。"""
    ax = s["axes"][controller]
    c = res["controllers"][controller]
    pts = [p["pos"] for p in res["points"]]
    n = len(pts) - 1
    bl = c["backlash"]
    files, params, comp = [], [], []
    if controller == "fanuc":
        st = s["fanuc_start"]
        if st + n > 1023:
            fail(422, f"FANUC 補償點編號超過 1023（起始 {st}＋{n} 點）")
        step = round(s["interval"] / s["unit_deg"])
        params = [("3620", st), ("3621", st), ("3622", st + n), ("3623", c["mag"]), ("3624", step)]
        if s["rotary"]:
            params.append(("3625", round(360 / s["unit_deg"])))
        if bl is not None:
            params.append(("1851", bl))
        lines = ["%", f"(P98 {ax} AXIS PITCH ERROR COMPENSATION)"]
        lines += [f"N{no}A{ax}P{v}" for no, v in params]
        lines += [f"N{10000 + st + i}P{v}" for i, v in enumerate(c["values"])]
        lines.append("%")
        files.append({"name": f"PITCH_{ax}.TXT", "text": "\n".join(lines) + "\n"})
        params = [{"no": no, "axis": ax, "value": str(v)} for no, v in params]
        comp.append({"axis": ax, "kind": "pitch", "ref_pos": 0, "interval": step, "unit": "檢出單位",
                     "points": [{"pos": i * step, "value": v} for i, v in enumerate(c["values"])]})
    elif controller == "siemens":
        lines = [f"; P98 {ax} 軸螺距補償（度）", "CHANDATA(1)"]
        lines += [f"$AA_ENC_COMP[0,{i},{ax}]={v:.6f}" for i, v in enumerate(c["values"])]
        lines += [f"$AA_ENC_COMP_STEP[0,{ax}]={s['interval']:g}", f"$AA_ENC_COMP_MIN[0,{ax}]={pts[0]:g}",
                  f"$AA_ENC_COMP_MAX[0,{ax}]={pts[-1]:g}"]
        if s["rotary"]:
            lines.append(f"$AA_ENC_COMP_IS_MODULO[0,{ax}]=1")
        if bl is not None:
            lines.append(f"$MA_BACKLASH[0,{ax}]={bl:.6f}")
            params.append({"no": "MA_BACKLASH[0]", "axis": ax, "value": f"{bl:.6f}"})
        lines.append("M17")
        files.append({"name": f"ENC_COMP_{ax}.ARC", "text": "\n".join(lines) + "\n"})
        params += [{"no": "AA_ENC_COMP_STEP[0]", "axis": ax, "value": f"{s['interval']:g}"},
                   {"no": "AA_ENC_COMP_MIN[0]", "axis": ax, "value": f"{pts[0]:g}"},
                   {"no": "AA_ENC_COMP_MAX[0]", "axis": ax, "value": f"{pts[-1]:g}"}]
        comp.append({"axis": ax, "kind": "pitch", "ref_pos": pts[0], "interval": s["interval"], "unit": "mm",
                     "points": [{"pos": p, "value": v} for p, v in zip(pts, c["values"])]})
    elif controller == "heidenhain":
        lines = [f"BEGIN {ax}.COM     DATUM: 0", f"NR    {ax}             ADJUST"]
        lines += [f"{i:<5} {p:+.4f}  {v:+.6f}" for i, (p, v) in enumerate(zip(pts, c["values"]))]
        lines.append("[END]")
        files.append({"name": f"{ax}.COM", "text": "\n".join(lines) + "\n"})
        if bl is not None:
            note = f"; P98 {ax} 軸反向間隙補償（度）；新式控制器請改填對應的機械參數"
            files.append({"name": f"MP710_{ax}.MP", "text": f"{note}\nMP710.{s['hh_mp_index']}: {bl:+.6f}\n"})
            params.append({"no": "MP710", "axis": str(s["hh_mp_index"]), "value": f"{bl:+.6f}"})
        comp.append({"axis": ax, "kind": "pitch", "ref_pos": 0, "interval": None, "unit": "mm",
                     "points": [{"pos": p, "value": v} for p, v in zip(pts, c["values"])]})
    elif controller == "mitsubishi":
        g, st = 4000 + s["mit_group"] * 10, s["mit_start"]
        if st + n > 4999:
            fail(422, "三菱補償資料編號超過 #9999")
        p_ = [(g + 1, ax), (g + 3, st), (g + 4, st), (g + 5, st + n), (g + 7, f"{s['interval']:g}")]
        lines = [f"; P98 {ax} 軸螺距誤差補償（設定單位 {s['unit_deg']:g}°）"]
        lines += [f"#{no} {v}" for no, v in p_]
        lines += [f"#{5000 + st + i} {v}" for i, v in enumerate(c["values"])]
        if bl is not None:
            lines.append(f"#2011 {ax} {bl}")
        files.append({"name": f"PITCH_{ax}.PRM", "text": "\n".join(lines) + "\n"})
        params = [{"no": str(no), "axis": "", "value": str(v)} for no, v in p_]
        params += [{"no": str(5000 + st + i), "axis": "", "value": str(v)} for i, v in enumerate(c["values"])]
        if bl is not None:
            params.append({"no": "2011", "axis": ax, "value": str(bl)})
        comp.append({"axis": ax, "kind": "pitch", "ref_pos": 0, "interval": s["interval"], "unit": "設定單位",
                     "points": [{"pos": round(i * s["interval"], 6), "value": v} for i, v in enumerate(c["values"])]})
    if bl is not None:
        bax = ax
        comp.append({"axis": bax, "kind": "backlash", "unit": comp[0]["unit"], "points": [{"pos": 0, "value": bl}]})
    return {"files": files, "params": params, "comp": comp, "check": roundtrip(controller, s, files, c)}


def roundtrip(controller: str, s: dict, files: list[dict], c: dict) -> dict:
    """用 P83 的解析器讀回輸出檔，比對補償點數與數值。"""
    ax = s["axes"][controller]
    got_vals, got_bl = None, None
    for f in files:
        try:
            r = cp.parse(controller, f["text"].encode())
        except cp.ParseError as e:
            return {"ok": False, "message": f"{f['name']} 讀不回來：{e}"}
        for x in r["comp"]:
            if x["kind"] == "pitch" and x["axis"] == ax:
                got_vals = [p["value"] for p in x["points"]]
            if x["kind"] == "backlash":
                got_bl = x["points"][0]["value"]
    if got_vals is None or len(got_vals) != len(c["values"]):
        return {"ok": False, "message": "讀回的補償點數和計算不同"}
    if any(abs(a - b) > 1e-6 for a, b in zip(got_vals, c["values"])):
        return {"ok": False, "message": "讀回的補償值和計算不同"}
    if c["backlash"] is not None and (got_bl is None or abs(got_bl - c["backlash"]) > 1e-6):
        return {"ok": False, "message": "讀回的背隙值和計算不同"}
    if controller == "fanuc" and s["rotary"] and sum(c["values"]) != 0:
        return {"ok": False, "message": "FANUC 旋轉軸一圈的增量總和不為 0"}
    return {"ok": True, "message": f"已用 {CONTROLLERS[controller]} 解析器讀回 {len(got_vals)} 點，數值一致"}


# ---------------------------------------------------------------- 來源與預覽


def _grid_of(item: PrecisionTestItem) -> dict:
    if item.kind != "iso230":
        fail(422, "只有 ISO 230-2 定位精度項目可以產生分度補償")
    g = (item.data or {}).get("grid")
    if not g or any(v is None for k in ("up", "down") for row in g[k] for v in row):
        fail(422, "ISO 230-2 資料還沒填完")
    return g


def load_source(db: Session, test_id: int, item_id: int | None) -> tuple[PrecisionTest, PrecisionTestItem]:
    from app.services import precision

    t = precision.load(db, test_id)
    its = [x for x in t.items if x.kind == "iso230" and (item_id is None or x.id == item_id)]
    if not its:
        fail(404, "找不到 ISO 230-2 項目")
    return t, its[0]


def _current_set(db: Session, m: Machine) -> MachineParamSet | None:
    from app.services import machine_params

    return machine_params.current(db, m.id)


def preview(db: Session, test_id: int, item_id: int | None, controller: str, raw: dict | None) -> dict:
    if controller not in CONTROLLERS:
        fail(422, "控制器不對")
    t, it = load_source(db, test_id, item_id)
    grid = _grid_of(it)
    s = clean_settings(raw, grid)
    cur = _current_set(db, t.machine)
    ex = existing_comp(cur, controller, s["axes"][controller], s["unit_deg"])
    res = compute(grid, s, controller, ex)
    outs = {k: render(k, s, compute(grid, s, k, existing_comp(cur, k, s["axes"][k], s["unit_deg"]))) for k in CONTROLLERS}
    spec_a = it.spec_a
    if spec_a is not None and res["predicted"]["a"] > spec_a + EPS:
        res["warnings"].append(f"預估補償後 A＝{res['predicted']['a']}″ 仍超過容許值 {spec_a:g}″；單向重複精度（分散）不會因補償變好，請先檢查機械")
    if cur is not None and cur.controller != controller:
        res["warnings"].append(f"機台目前參數是 {CONTROLLERS.get(cur.controller, cur.controller)}，寫入時要選相同的控制器")
    return {"settings": s, "result": res, "outputs": outs, "controller": controller,
            "current": {"version": cur.version, "controller": cur.controller} if cur else None,
            "spec": {"a": it.spec_a, "r": it.spec_r, "b": it.spec_b}, "unit": it.unit or "″",
            "source": {"test_id": t.id, "number": t.number, "item_id": it.id, "name": it.name}}


# ---------------------------------------------------------------- 補償工作


def _opts():
    return (selectinload(CompJob.machine), selectinload(CompJob.source_test), selectinload(CompJob.verify_test).selectinload(PrecisionTest.items),
            selectinload(CompJob.created_by), selectinload(CompJob.written_by))


def load(db: Session, jid: int) -> CompJob:
    j = db.scalar(select(CompJob).where(CompJob.id == jid).options(*_opts()))
    if j is None:
        fail(404, "找不到分度補償工作")
    return j


def create(db: Session, user: User, body: dict) -> CompJob:
    _check_editor(user)
    controller = body.get("controller") or "fanuc"
    p = preview(db, int(body.get("test_id") or 0), body.get("item_id"), controller, body.get("settings"))
    t, it = load_source(db, p["source"]["test_id"], p["source"]["item_id"])
    j = CompJob(number="", machine_id=t.machine_id, source_test_id=t.id, source_item_id=it.id, controller=controller,
                axis=p["settings"]["axes"][controller], settings=p["settings"],
                source={"grid": it.data["grid"], "spec": p["spec"], "current": p["current"], "unit": p["unit"]},
                table={"points": p["result"]["points"], "backlash": p["result"]["backlash"], "controllers": p["result"]["controllers"],
                       "stacked": p["result"]["stacked"]},
                predicted={k: p["result"][k] for k in ("targets", "before", "predicted", "error", "reversal", "reversal_mean", "warnings")},
                note=str(body.get("note") or "").strip(), created_by_id=user.id)
    db.add(j)
    db.flush()
    j.number = f"CJ-{j.id:05d}"
    db.flush()
    audit.log(db, user, "index_comp_create", "comp_job", j.id, number=j.number, machine=t.machine.serial, controller=controller)
    return j


def outputs(j: CompJob) -> dict:
    res = {**j.predicted, "points": j.table["points"], "backlash": j.table["backlash"], "controllers": j.table["controllers"]}
    return render(j.controller, j.settings, res)


def write(db: Session, user: User, j: CompJob) -> CompJob:
    from app.services import machine_params

    _check_editor(user)
    if j.status != "draft":
        fail(409, "只有草稿可以寫入機台參數")
    out = outputs(j)
    if not out["check"]["ok"]:
        fail(422, out["check"]["message"])
    m = j.machine
    cur = _current_set(db, m)
    if cur is not None and cur.controller != j.controller:
        fail(422, f"機台目前參數是 {CONTROLLERS.get(cur.controller, cur.controller)}，和補償工作的控制器不同")
    if cur is not None and (cur.version != (j.source.get("current") or {}).get("version")) and j.table.get("stacked"):
        fail(409, "建立補償後機台參數已改版，疊加的現有補償可能已不同，請重新產生補償")
    params = {(p["no"], p["axis"]): p["value"] for p in (cur.params if cur else [])}
    for p in out["params"]:
        params[(p["no"], p["axis"])] = p["value"]
    keys = {(c["axis"], c["kind"]) for c in out["comp"]}
    comp = [c for c in (cur.comp if cur else []) if (c["axis"], c["kind"]) not in keys] + out["comp"]
    s = machine_params.save(db, user, m, {
        "controller": j.controller, "source": "calibration",
        "reason": f"{j.number} 分度補償（依 {j.source_test.number if j.source_test else ''} ISO 230-2 實測）",
        "params": [{"no": k[0], "axis": k[1], "value": v} for k, v in params.items()], "comp": comp,
    })
    j.status, j.param_set_version = "written", s.version
    j.written_by_id, j.written_at = user.id, utcnow()
    db.flush()
    audit.log(db, user, "index_comp_write", "comp_job", j.id, number=j.number, version=s.version)
    return j


def create_verify(db: Session, user: User, j: CompJob) -> PrecisionTest:
    from app.services import precision

    _check_editor(user)
    if j.status != "written":
        fail(409, "寫入機台參數後才能建立再驗單")
    if j.verify_test and j.verify_test.status != "cancelled":
        fail(409, f"已有再驗單 {j.verify_test.number}")
    t = precision.create(db, user, j.machine, only_kinds=("iso230",))
    t.comp_job_id = j.id
    t.note = f"{j.number} 分度補償後再驗"
    j.verify_test_id = t.id
    db.flush()
    return t


def on_test_completed(db: Session, t: PrecisionTest) -> None:
    """P97 檢驗單完成時：若是再驗單，補償工作改為已再驗。"""
    if not t.comp_job_id:
        return
    j = db.get(CompJob, t.comp_job_id)
    if j and j.status == "written" and j.verify_test_id == t.id:
        j.status, j.verified_at = "verified", utcnow()


def cancel(db: Session, user: User, j: CompJob, reason: str) -> CompJob:
    _check_editor(user)
    if j.status != "draft":
        fail(409, "已寫入機台參數的補償不能作廢；要回復請在機台參數還原舊版")
    if not (reason or "").strip():
        fail(422, "請填寫作廢原因")
    j.status, j.cancel_reason = "cancelled", reason.strip()
    db.flush()
    audit.log(db, user, "index_comp_cancel", "comp_job", j.id, number=j.number, reason=j.cancel_reason)
    return j


def after_result(j: CompJob) -> dict | None:
    """再驗結果（ISO 230-2 評估）。"""
    t = j.verify_test
    if t is None:
        return None
    it = next((x for x in t.items if x.kind == "iso230"), None)
    r = (it.results or {}) if it else {}
    if "a" not in r:
        return {"test": {"id": t.id, "number": t.number, "status": t.status}, "result": None}
    keep = ("a", "r", "b", "e", "m", "mean_up", "mean_down", "s_up", "s_down", "targets")
    return {"test": {"id": t.id, "number": t.number, "status": t.status}, "result": {k: r[k] for k in keep if k in r}}


def brief(j: CompJob) -> dict:
    p = j.predicted or {}
    return {
        "id": j.id, "number": j.number, "status": j.status, "status_label": STATUS[j.status],
        "machine": {"id": j.machine.id, "serial": j.machine.serial, "customer": j.machine.customer},
        "controller": j.controller, "controller_label": CONTROLLERS.get(j.controller, j.controller), "axis": j.axis,
        "source_test": {"id": j.source_test.id, "number": j.source_test.number} if j.source_test else None,
        "before": {k: p.get("before", {}).get(k) for k in ("a", "r", "b")},
        "predicted": {k: p.get("predicted", {}).get(k) for k in ("a", "r", "b")},
        "param_set_version": j.param_set_version,
        "created_by": j.created_by.display_name if j.created_by else None,
        "created_at": j.created_at.isoformat() if j.created_at else None,
    }


def job_out(db: Session, j: CompJob, user: User | None = None) -> dict:
    out = outputs(j)
    return {
        **brief(j), "settings": j.settings, "table": j.table, "result": j.predicted, "source": j.source,
        "files": out["files"], "check": out["check"], "params": out["params"],
        "after": after_result(j), "note": j.note, "cancel_reason": j.cancel_reason,
        "verify_test": {"id": j.verify_test.id, "number": j.verify_test.number, "status": j.verify_test.status} if j.verify_test else None,
        "written_by": j.written_by.display_name if j.written_by else None,
        "written_at": j.written_at.isoformat() if j.written_at else None,
        "can_edit": bool(user and user.role in (Role.admin, Role.engineer)),
    }


def search(db: Session, machine_id: int | None = None, status: str = "") -> list[CompJob]:
    st = select(CompJob).options(*_opts())
    if machine_id:
        st = st.where(CompJob.machine_id == machine_id)
    if status:
        st = st.where(CompJob.status == status)
    return list(db.scalars(st.order_by(CompJob.id.desc()).limit(500)))


def latest_verified(db: Session, m: Machine) -> CompJob | None:
    return db.scalar(select(CompJob).where(CompJob.machine_id == m.id, CompJob.status == "verified").options(*_opts())
                     .order_by(CompJob.id.desc()).limit(1))


# ---------------------------------------------------------------- 匯出


def export_xlsx(j: CompJob) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "補償表"
    s = j.settings
    for k, v in (("補償工作", j.number), ("機台", j.machine.serial), ("控制器", CONTROLLERS.get(j.controller)), ("軸", j.axis),
                 ("補償間隔（°）", s["interval"]), ("參考點（°）", s["ref_angle"]), ("檢出單位（°）", s["unit_deg"]),
                 ("疊加現有補償", "是" if j.table.get("stacked") else "否")):
        ws.append([k, v])
    ws.append([])
    c = j.table["controllers"][j.controller]
    ws.append(["補償點", "角度（°）", "本次修正（″）", "現有補償（″）", "合計（″）", f"{CONTROLLERS.get(j.controller)} 數值"])
    for cell in ws[ws.max_row]:
        cell.font = Font(bold=True)
    for i, (p, v) in enumerate(zip(j.table["points"], c["values"])):
        ws.append([i, p["pos"], p["correction"], p["existing"], p["total"], v])
    if j.table.get("backlash"):
        ws.append([])
        ws.append(["反向間隙補償（″）", j.table["backlash"]["total"], f"{CONTROLLERS.get(j.controller)} 數值", c["backlash"]])
    r = wb.create_sheet("精度")
    r.append(["", "A（″）", "R（″）", "B（″）", "E（″）"])
    rows = [("補償前", j.predicted["before"]), ("預估", j.predicted["predicted"])]
    aft = after_result(j)
    if aft and aft["result"]:
        rows.append(("再驗", aft["result"]))
    for name, x in rows:
        r.append([name, x.get("a"), x.get("r"), x.get("b"), x.get("e")])
    for f in outputs(j)["files"]:
        w = wb.create_sheet(f["name"][:31].replace("/", "_"))
        for line in f["text"].splitlines():
            w.append([line])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _sec(v: float) -> str:
    return f"{v:+.2f}".replace("-0.00", "+0.00")


def report_pdf(db: Session, j: CompJob) -> bytes:
    from reportlab.graphics.shapes import Drawing, Line, PolyLine, String
    from reportlab.lib import colors
    from reportlab.lib.units import mm
    from reportlab.platypus import Spacer

    from app.services import ship_docs, transmittals, watermark

    m = j.machine
    lang = ship_docs.machine_lang(m)
    tr = i18n.Translator(db, lang, bool(m.doc_bilingual))
    L = tr.label
    st = ship_docs._styles()
    company = transmittals._company(db)
    font = watermark._font_name(watermark.font_path())
    title = L("分度補償報告")
    buf, doc = ship_docs._doc(f"{m.serial} {title}", company)
    story = []
    if company:
        story.append(ship_docs._p(company, st["center"]))
    story += [ship_docs._p(title, st["title"]), Spacer(1, 3 * mm)]
    s = j.settings
    head = [[L("機台序號"), m.serial, L("補償單號"), j.number],
            [L("控制器"), f"{CONTROLLERS.get(j.controller)}（{j.axis}）", L("狀態"), L(STATUS[j.status])],
            [L("補償間隔"), f"{s['interval']:g}°", L("檢出單位"), f"{s['unit_deg']:g}°"]]
    story += [ship_docs._table(head, [30, 61, 30, 61], st, header=False), Spacer(1, 3 * mm)]
    aft = after_result(j)
    rows = [["", "A（″）", "R（″）", "B（″）", "E（″）"],
            [L("補償前"), *[f"{j.predicted['before'][k]:g}" for k in "arbe"]],
            [L("預估"), *[f"{j.predicted['predicted'][k]:g}" for k in "arbe"]]]
    if aft and aft["result"]:
        rows.append([L("補償後再驗"), *[f"{aft['result'][k]:g}" for k in "arbe"]])
    story += [ship_docs._table(rows, [42, 35, 35, 35, 35], st), Spacer(1, 3 * mm)]

    # 三條曲線：補償前、預估、再驗（雙向平均）
    W, H = 175 * mm, 60 * mm
    pl, pr, pt, pb = 14 * mm, 4 * mm, 8 * mm, 12 * mm
    d = Drawing(W, H)
    tg = j.predicted["targets"]
    series = [(L("補償前"), j.predicted["before"], colors.HexColor("#257de0")), (L("預估"), j.predicted["predicted"], colors.HexColor("#f47230"))]
    if aft and aft["result"] and aft["result"].get("targets"):
        series.append((L("補償後再驗"), aft["result"], colors.HexColor("#00b894")))
    curves = []
    for name, r, col in series:
        t2 = r.get("targets") or tg
        curves.append((name, t2, [(a + b) / 2 for a, b in zip(r["mean_up"], r["mean_down"])], col))
    lo = min(min(c[2]) for c in curves)
    hi = max(max(c[2]) for c in curves)
    span = (hi - lo) or 1.0
    lo, hi = lo - span * 0.1, hi + span * 0.1
    t0, t1 = min(tg), max(tg)
    X = lambda v: pl + (v - t0) / ((t1 - t0) or 1) * (W - pl - pr)  # noqa: E731
    Y = lambda v: pb + (v - lo) / (hi - lo) * (H - pt - pb)  # noqa: E731
    grey = colors.HexColor("#d9d9d9")
    d.add(Line(pl, pb, W - pr, pb, strokeColor=grey))
    if lo < 0 < hi:
        d.add(Line(pl, Y(0), W - pr, Y(0), strokeColor=grey, strokeDashArray=[2, 2]))
    for v in (lo, hi):
        d.add(String(pl - 2, Y(v) - 3, f"{v:.1f}", fontName=font, fontSize=6.5, textAnchor="end", fillColor=colors.HexColor("#666666")))
    for t in tg:
        d.add(String(X(t), pb - 10 * mm + 6, f"{t:g}°", fontName=font, fontSize=6.5, textAnchor="middle", fillColor=colors.HexColor("#666666")))
    for i, (name, t2, ys, col) in enumerate(curves):
        d.add(PolyLine([v for t, y in zip(t2, ys) for v in (X(t), Y(y))], strokeColor=col, strokeWidth=1.5))
        x0 = W - pr - 120 * mm + i * 40 * mm
        d.add(Line(x0, H - 3 * mm, x0 + 6 * mm, H - 3 * mm, strokeColor=col, strokeWidth=2))
        d.add(String(x0 + 8 * mm, H - 4.5 * mm, name, fontName=font, fontSize=7))
    d.add(String(pl, H - 4.5 * mm, f"{L('偏差')}（″，{L('雙向平均')}）", fontName=font, fontSize=7))
    story += [d, Spacer(1, 3 * mm)]

    c = j.table["controllers"][j.controller]
    rows = [[L("補償點"), L("角度"), L("修正量") + "（″）", L("合計") + "（″）", CONTROLLERS.get(j.controller)]]
    for i, (p, v) in enumerate(zip(j.table["points"], c["values"])):
        rows.append([str(i), f"{p['pos']:g}°", _sec(p["correction"]), _sec(p["total"]), f"{v:g}" if isinstance(v, int) else f"{v:+.6f}"])
    story.append(ship_docs._table(rows, [22, 30, 40, 40, 50], st))
    if j.table.get("backlash"):
        bl = j.table["backlash"]["total"]
        story.append(ship_docs._p(f"{L('反向間隙補償')}：{bl:g}″（{CONTROLLERS.get(j.controller)} {c['backlash']}）", st["small"]))
    if j.controller == "fanuc":
        story.append(ship_docs._p(f"FANUC {L('倍率')} 3623＝{c['mag']}", st["small"]))
    story.append(ship_docs._p(L("寫入控制器前請依控制器手冊確認軸號、補償點編號、單位與正負號。"), st["small"]))
    sign = [[L("產生"), L("寫入參數")],
            [f"{j.created_by.display_name if j.created_by else ''}  {ship_docs._local(j.created_at)}",
             f"{j.written_by.display_name if j.written_by else ''}  {ship_docs._local(j.written_at)}"]]
    story += [Spacer(1, 5 * mm), ship_docs._table(sign, [91, 91], st)]
    pdf_brand.build(doc, story)
    return buf.getvalue()

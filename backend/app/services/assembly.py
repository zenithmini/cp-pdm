"""組立作業指導書與組裝紀錄（P75）。

- 工程師替組立（或零件）寫作業指導書：步驟、圖片、注意事項、工具與治具、零件、要確認的扭力／量測／確認／記錄項目
- 現場依機台序號在平板上逐步組裝並留下紀錄：數值依規格自動判定 OK／NG，NG 要寫說明，可拍照；每步完成要簽名
- 紀錄開始時凍結指導書內容，指導書之後改版不影響進行中的紀錄
- 有 NG 的紀錄要工程師以上寫原因特採放行才能完成；已完成的紀錄只有管理員能重新開啟
- 機台改成已出貨時檢查應做的組裝紀錄（關閉／提醒／擋下）

P95：
- 步驟可存 3D 畫面（視角、隱藏與本步新裝零件的 path、爆炸、剖面），依據的模型版次記在指導書上
- 零件改由 BOM 勾選（bom_items），「用料檢查」列出漏用與數量不符的 BOM 項目，發行時只提醒
- 螺絲鎖付（fasteners）依鎖緊扭力表帶入扭力，可自動產生扭力檢查項；扭力表管理員可修改
- PDF 指導書見 wi_pdf.py，AI 草擬見 ai/wi_ai.py
"""

from __future__ import annotations

import io
import math
import uuid
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    AssemblyEntry,
    AssemblyRecord,
    Document,
    Machine,
    Role,
    SystemSetting,
    User,
    WorkInstruction,
    WorkInstructionStep,
    utcnow,
)
from app.services import audit, bom
from app.services import mech_tables as T
from app.services.notify import notify
from app.services.versioning import VersioningError

KEY = "assembly_settings"
DEFAULTS = {"ship_check": "warn"}
# 鎖緊扭力表（N·m）：依 JIS B 1083，T = K·d·Ff、Ff = 0.7·σy·As（強度等級 ISO 898-1／JIS B 1051、不鏽鋼 ISO 3506／JIS B 1054），
# 粗牙 M3～M30 加常用細牙（JIS B 0205）；公司實際值請品保確認後在組裝設定修改
TORQUE_GRADES = ["4.8", "6.8", "8.8", "10.9", "12.9", "A2-70", "A4-80"]
TORQUE_K, TORQUE_RATIO = 0.17, 0.7
TORQUE_TOL = 10.0  # 扭力檢查項預設上下公差 ±%
MAX_PATHS = 3000
MAX_BOM_ITEMS = 200
MAX_FASTENERS = 30
SHIP_CHECK = {"off": "關閉", "warn": "提醒", "block": "擋下"}
WI_STATUS = {"draft": "草稿", "released": "已發行", "obsolete": "已作廢"}
WI_KINDS = {"assembly": "組裝", "final_test": "出廠檢驗"}
REC_KINDS = {**WI_KINDS, "calibration": "精度校正"}  # P77：精度校正紀錄沿用出廠檢驗指導書，屬於服務工單
REC_STATUS = {"in_progress": "進行中", "completed": "已完成"}
KINDS = {"torque": "扭力", "measure": "量測", "check": "確認", "text": "記錄", "preload": "預壓調整", "clamp": "夾緊測試", "lube": "潤滑加注"}
NUMERIC = ("torque", "measure")
DEFAULT_UNIT = {"torque": "N·m", "measure": "mm"}
DONE = "_done"
MAX_STEPS = 100
MAX_CHECKS = 30
EPS = 1e-9


def fail(status: int, message: str):
    raise VersioningError(status, message)


def _iso(v: datetime | None) -> str | None:
    return bom._aware(v).isoformat() if v else None


def _name(u: User | None) -> str:
    return (u.display_name or u.username) if u else ""


def _is_editor(user: User) -> bool:
    return user.role in (Role.admin, Role.engineer)


def _check_editor(user: User) -> None:
    if not _is_editor(user):
        fail(403, "只有工程師與管理員可以編輯作業指導書")


# ---------------------------------------------------------------- 設定


def default_torque(k: float = TORQUE_K, ratio: float = TORQUE_RATIO, tol: float = TORQUE_TOL) -> dict:
    """依 JIS B 1083 產生扭力表；不適用的組合（不鏽鋼超過 M24）留空。"""
    if not 0.08 <= k <= 0.4:
        fail(422, "扭力係數 K 要在 0.08～0.4 之間")
    if not 0.3 <= ratio <= 0.9:
        fail(422, "鎖緊力比例要在 0.3～0.9 之間")
    rows = []
    for size in sorted(T.ALL_THREADS, key=lambda x: (T.nominal_d(x), "×" in x, -T.ALL_THREADS[x][0])):
        vals = {g: v for g in TORQUE_GRADES if (v := T.jis_torque(size, g, k, ratio)) is not None}
        rows.append({"size": size, "values": vals})
    return {"grades": list(TORQUE_GRADES), "tol": tol, "rows": rows,
            "basis": {"standard": "JIS B 1083", "k": k, "ratio": ratio}}


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = dict(row.value) if row else {}
    mode = v.get("ship_check", DEFAULTS["ship_check"])
    return {"ship_check": mode if mode in SHIP_CHECK else DEFAULTS["ship_check"], "torque": v.get("torque") or default_torque()}


def clean_torque(raw) -> dict:
    """扭力表：grades 強度等級或材質（8.8、10.9、A2-70…），rows 每個規格一列，values 依等級填 N·m（可空白）。"""
    if not isinstance(raw, dict):
        fail(422, "扭力表格式不正確")
    grades = []
    for g in raw.get("grades") or []:
        g = str(g or "").strip()[:12]
        if g and g not in grades:
            grades.append(g)
    if not grades or len(grades) > 10:
        fail(422, "扭力表要有 1～10 個強度等級")
    tol = _num(raw.get("tol"), "扭力公差")
    tol = TORQUE_TOL if tol is None else tol
    if not 0 < tol <= 50:
        fail(422, "扭力公差要在 0～50% 之間")
    rows, seen = [], set()
    for r in raw.get("rows") or []:
        if not isinstance(r, dict):
            fail(422, "扭力表格式不正確")
        size = T.norm_size(str(r.get("size") or ""))[:20]
        if not size:
            continue
        if size in seen:
            fail(422, f"扭力表規格 {size} 重複")
        seen.add(size)
        vals = {}
        for g in grades:
            x = _num((r.get("values") or {}).get(g), f"{size} {g} 的扭力")
            if x is not None:
                if not 0 < x < 100000:
                    fail(422, f"{size} {g} 的扭力要大於 0")
                vals[g] = x
        rows.append({"size": size, "values": vals})
    if len(rows) > 100:
        fail(422, "扭力表最多 100 個規格")
    out = {"grades": grades, "tol": tol, "rows": rows}
    b = raw.get("basis")
    if isinstance(b, dict):
        k, ratio = _num(b.get("k"), "扭力係數 K"), _num(b.get("ratio"), "鎖緊力比例")
        if k is not None and ratio is not None:
            out["basis"] = {"standard": str(b.get("standard") or "JIS B 1083")[:40], "k": k, "ratio": ratio}
    return out


def save_config(db: Session, value: dict, user: User) -> dict:
    value = value or {}
    mode = value.get("ship_check", DEFAULTS["ship_check"])
    if mode not in SHIP_CHECK:
        fail(422, "出貨檢查要是關閉、提醒或擋下")
    row = db.get(SystemSetting, KEY) or SystemSetting(key=KEY)
    cfg = {"ship_check": mode, "torque": (dict(row.value or {}).get("torque") if row.value else None) or default_torque()}
    if value.get("torque") is not None:
        cfg["torque"] = default_torque() if value["torque"] == "default" else clean_torque(value["torque"])
    row.value = cfg
    row.updated_by_id = user.id
    db.add(row)
    audit.log(db, user, "assembly_settings", "system", None, ship_check=mode, torque_rows=len(cfg["torque"]["rows"]))
    db.flush()
    return cfg


def torque_for(table: dict, size: str, grade: str) -> float | None:
    size = T.norm_size(size)
    base = size.split("×")[0]  # 細牙沒有另列時用粗牙值
    for key in (size, base):
        for r in table.get("rows") or []:
            if T.norm_size(r["size"]) == key and grade in r["values"]:
                return r["values"][grade]
    return None


# ---------------------------------------------------------------- 檢查項規格與判定


def _num(v, label: str) -> float | None:
    if v is None or v == "":
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        fail(422, f"{label}要是數字")
    if not math.isfinite(x):
        fail(422, f"{label}要是數字")
    return x


def clean_check(raw: dict, n: int) -> dict:
    """整理一個檢查項。key 沒給就自動編；數值類 upper／lower 是相對公稱的上下公差（lower 通常是負值或 0）。"""
    if not isinstance(raw, dict):
        fail(422, "檢查項格式不正確")
    kind = raw.get("kind") or "check"
    if kind not in KINDS:
        fail(422, "檢查項種類要是扭力、量測、確認、記錄、預壓調整、夾緊測試或潤滑加注")
    label = str(raw.get("label") or "").strip()[:100]
    key = str(raw.get("key") or "").strip()[:30] or f"c{n}"
    if key == DONE or not key.replace("_", "").replace("-", "").isalnum():
        fail(422, "檢查項代號只能用英數字")
    out = {
        "key": key,
        "label": label,
        "kind": kind,
        "nominal": None,
        "upper": None,
        "lower": None,
        "unit": str(raw.get("unit") or "").strip()[:12],
        "required": bool(raw.get("required", True)),
        "photo": bool(raw.get("photo", False)),
    }
    if kind in ("preload", "clamp", "lube"):
        out["required"] = True
    if kind in NUMERIC:
        lbl = label or KINDS[kind]
        out["nominal"] = _num(raw.get("nominal"), f"「{lbl}」的規定值")
        out["upper"] = _num(raw.get("upper"), f"「{lbl}」的上公差")
        out["lower"] = _num(raw.get("lower"), f"「{lbl}」的下公差")
        if out["upper"] is not None and out["lower"] is not None and out["upper"] < out["lower"]:
            fail(422, f"「{lbl}」的上公差不能小於下公差")
        out["unit"] = out["unit"] or DEFAULT_UNIT[kind]
    return out


def limits(c: dict) -> tuple[float | None, float | None]:
    nom = c.get("nominal")
    if nom is None:
        return None, None
    lo = nom + c["lower"] if c.get("lower") is not None else None
    hi = nom + c["upper"] if c.get("upper") is not None else None
    return lo, hi


def spec_text(c: dict) -> str:
    if c["kind"] not in NUMERIC or c.get("nominal") is None:
        return ""
    lo, hi = limits(c)
    u = c.get("unit") or ""

    def f(x):
        return f"{x:g}"

    if lo is not None and hi is not None:
        return f"{f(lo)}～{f(hi)} {u}（{f(c['nominal'])}）".strip()
    if lo is not None:
        return f"≥ {f(lo)} {u}".strip()
    if hi is not None:
        return f"≤ {f(hi)} {u}".strip()
    return f"{f(c['nominal'])} {u}".strip()


def judge(c: dict, value: float) -> str:
    lo, hi = limits(c)
    tol = EPS * max(1.0, abs(value), abs(lo or 0), abs(hi or 0))
    if lo is not None and value < lo - tol:
        return "fail"
    if hi is not None and value > hi + tol:
        return "fail"
    return "pass"


def _paths(v, label: str) -> list[str]:
    if v is None:
        return []
    if not isinstance(v, list) or len(v) > MAX_PATHS:
        fail(422, f"3D 畫面的{label}格式不正確")
    out = []
    for x in v:
        if not isinstance(x, str) or not x or len(x) > 500:
            fail(422, f"3D 畫面的{label}格式不正確")
        out.append(x)
    return list(dict.fromkeys(out))


def clean_view3d(v) -> dict | None:
    """步驟 3D 畫面：pos／target 視角、hidden 隱藏零件、highlight 本步新裝零件（零件 path）、explode、section。"""
    from app.services.markups import _vec

    if v in (None, {}):
        return None
    if not isinstance(v, dict):
        fail(422, "3D 畫面格式不正確")
    out = {"pos": _vec(v.get("pos"), True), "target": _vec(v.get("target"), True),
           "hidden": _paths(v.get("hidden"), "隱藏零件"), "highlight": _paths(v.get("highlight"), "本步零件")}
    ex = v.get("explode") or {}
    if not isinstance(ex, dict):
        fail(422, "爆炸設定格式不正確")
    f = _num(ex.get("f"), "爆炸程度") or 0.0
    if not 0 <= f <= 1:
        fail(422, "爆炸程度要在 0～1 之間")
    out["explode"] = {"f": round(f, 3), "level": "all" if ex.get("level") == "all" else "top"}
    sec = v.get("section")
    if sec:
        if not isinstance(sec, dict) or sec.get("axis") not in ("x", "y", "z"):
            fail(422, "剖面設定格式不正確")
        pos = _num(sec.get("pos"), "剖面位置")
        out["section"] = {"axis": sec["axis"], "pos": round(pos or 0.0, 4), "flip": bool(sec.get("flip"))}
    else:
        out["section"] = None
    return out


def clean_bom_items(v) -> list[dict]:
    if not v:
        return []
    if not isinstance(v, list) or len(v) > MAX_BOM_ITEMS:
        fail(422, f"每個步驟的 BOM 零件最多 {MAX_BOM_ITEMS} 項")
    out = []
    for x in v:
        if not isinstance(x, dict):
            fail(422, "BOM 零件格式不正確")
        number = str(x.get("number") or "").strip()[:64]
        name = str(x.get("name") or "").strip()[:255]
        if not number and not name:
            fail(422, "BOM 零件要有料號或名稱")
        qty = _num(x.get("qty"), f"「{name or number}」的數量")
        if qty is None or not 0 < qty <= 1e6:
            fail(422, f"「{name or number}」的數量要大於 0")
        lid, did = x.get("line_id"), x.get("document_id")
        out.append({"line_id": lid if isinstance(lid, int) and not isinstance(lid, bool) else None,
                    "find_no": str(x.get("find_no") or "").strip()[:20], "number": number, "name": name,
                    "qty": qty, "unit": str(x.get("unit") or "PCS").strip()[:16] or "PCS",
                    "document_id": did if isinstance(did, int) and not isinstance(did, bool) else None})
    return out


def clean_fasteners(v, table: dict | None = None) -> list[dict]:
    """螺絲鎖付：規格、等級、數量、扭力（沒填時依扭力表帶入）、備註（例如塗螺絲膠、對角鎖付）。"""
    if not v:
        return []
    if not isinstance(v, list) or len(v) > MAX_FASTENERS:
        fail(422, f"每個步驟的螺絲最多 {MAX_FASTENERS} 種")
    out = []
    for x in v:
        if not isinstance(x, dict):
            fail(422, "螺絲格式不正確")
        size = T.norm_size(str(x.get("size") or ""))[:20]
        if not size:
            fail(422, "螺絲要填規格（例如 M8、M10×1.25）")
        grade = str(x.get("grade") or "").strip()[:12]
        qty = _num(x.get("qty"), f"{size} 的數量")
        if qty is None or qty != int(qty) or not 1 <= qty <= 999:
            fail(422, f"{size} 的數量要是 1～999 的整數")
        torque = _num(x.get("torque"), f"{size} 的扭力")
        if torque is None and table is not None:
            torque = torque_for(table, size, grade)
        if torque is not None and not 0 < torque < 100000:
            fail(422, f"{size} 的扭力要大於 0")
        out.append({"size": size, "grade": grade, "qty": int(qty), "torque": torque, "note": str(x.get("note") or "").strip()[:200]})
    return out


def torque_check(f: dict, n: int, tol: float = TORQUE_TOL) -> dict:
    """依螺絲鎖付產生扭力檢查項（上下公差 ±tol%）。"""
    nom = f["torque"]
    d = round(nom * tol / 100, 3)
    return clean_check({"key": f"t{n}", "label": f"{f['size']}{' ' + f['grade'] if f['grade'] else ''} 鎖付扭力（{f['qty']} 處）",
                        "kind": "torque", "nominal": nom, "upper": d, "lower": -d, "unit": "N·m"}, n)


def release_problems(steps: list[dict]) -> list[str]:
    out = []
    if not steps:
        out.append("至少要有一個步驟")
    for s in steps:
        if not (s.get("title") or "").strip():
            out.append(f"步驟 {s['seq']} 沒有標題")
        for c in s.get("checks") or []:
            name = f"步驟 {s['seq']}「{c['label'] or KINDS[c['kind']]}」"
            if not c["label"]:
                out.append(f"步驟 {s['seq']} 有檢查項沒寫名稱")
            if c["kind"] in NUMERIC and (c["nominal"] is None or (c["upper"] is None and c["lower"] is None)):
                out.append(f"{name} 要填規定值與上公差或下公差")
        for f in s.get("fasteners") or []:
            if f.get("torque") is None:
                out.append(f"步驟 {s['seq']} 的螺絲 {f['size']} 沒有扭力（扭力表查不到，請自己填）")
    return out


# ---------------------------------------------------------------- 指導書


def _wi_options():
    return (
        selectinload(WorkInstruction.steps),
        selectinload(WorkInstruction.document),
        selectinload(WorkInstruction.created_by),
        selectinload(WorkInstruction.released_by),
    )


def load_wi(db: Session, wi_id: int) -> WorkInstruction:
    wi = db.scalar(select(WorkInstruction).where(WorkInstruction.id == wi_id).options(*_wi_options()))
    if not wi:
        fail(404, "找不到作業指導書")
    return wi


def _next_number(db: Session, model, prefix: str) -> str:
    year = utcnow().year
    head = f"{prefix}-{year}-"
    last = db.scalar(select(func.max(model.number)).where(model.number.like(f"{head}%")))
    n = int(last[len(head):]) + 1 if last and last[len(head):].isdigit() else 1
    return f"{head}{n:04d}"


def _doc_brief(d: Document | None) -> dict | None:
    if not d:
        return None
    latest = d.latest_released_version
    return {"id": d.id, "doc_number": d.doc_number, "full_number": d.full_number, "title": d.title,
            "doc_type": d.doc_type.value, "released_revision": latest.revision if latest else None}


def is_stale(wi: WorkInstruction) -> bool:
    if wi.status != "released":
        return False
    latest = wi.document.latest_released_version
    return bool(latest and wi.based_on_revision and latest.revision != wi.based_on_revision)


def image_url(key: str) -> str | None:
    return f"/api/assembly/photos/{key}" if key else None


def step_out(s: WorkInstructionStep | dict) -> dict:
    g = s.get if isinstance(s, dict) else lambda k, d=None: getattr(s, k, d)
    checks = [dict(c, spec=spec_text(c), kind_label=KINDS.get(c["kind"], c["kind"])) for c in (g("checks") or [])]
    key = g("image_key") or ""
    return {"seq": g("seq"), "title": g("title") or "", "body": g("body") or "", "caution": g("caution") or "",
            "tools": g("tools") or "", "parts": g("parts") or "", "image_key": key, "image_url": image_url(key),
            "image_w": g("image_w") or 0, "image_h": g("image_h") or 0, "checks": checks,
            "view3d": g("view3d") or None, "bom_items": list(g("bom_items") or []), "fasteners": list(g("fasteners") or [])}


def wi_brief(wi: WorkInstruction) -> dict:
    return {
        "id": wi.id,
        "number": wi.number,
        "kind": wi.kind,
        "kind_label": WI_KINDS.get(wi.kind, wi.kind),
        "rev": wi.rev,
        "title": wi.title,
        "status": wi.status,
        "status_label": WI_STATUS.get(wi.status, wi.status),
        "document": _doc_brief(wi.document),
        "based_on_revision": wi.based_on_revision,
        "stale": is_stale(wi),
        "step_count": len(wi.steps),
        "check_count": sum(len(s.checks or []) for s in wi.steps),
        "created_by": _name(wi.created_by),
        "released_by": _name(wi.released_by),
        "released_at": _iso(wi.released_at),
        "updated_at": _iso(wi.updated_at),
    }


def wi_out(wi: WorkInstruction) -> dict:
    from app.services import control_plans

    db = control_plans.session_of(wi)
    steps = [step_out(s) for s in wi.steps]
    control_plans.annotate_steps(db, wi.document_id, steps)  # P81：CC／SC 標記
    usage = bom_usage(db, wi, steps) if wi.kind == "assembly" else None
    return {**wi_brief(wi), "note": wi.note, "steps": steps, "model": wi_model(db, wi),
            "problems": release_problems([{**s, "checks": s["checks"]} for s in steps]) if wi.status == "draft" else [],
            "warnings": usage["warnings"] if usage and wi.status == "draft" else []}


# ---------------------------------------------------------------- P95：模型與用料檢查


def _model_version(db: Session, wi: WorkInstruction):
    """3D 畫面依據的版次：指導書記錄的版次；沒有時用文件最新版（可 3D 檢視時）。"""
    from app.services import markups

    if wi.model_version_id:
        return wi.model_version
    v = wi.document.latest_version
    return v if v and markups.is_model(db, v) else None


def model_info(db: Session, doc: Document, v) -> dict | None:
    from app.services import markups

    if not v:
        return None
    src = markups.model_source(db, v)
    if not src["is_model"]:
        return None
    latest = doc.latest_version
    return {**src, "version": {"id": v.id, "label": v.label}, "document_id": doc.id,
            "stale": bool(latest and latest.id != v.id and markups.is_model(db, latest))}


def wi_model(db: Session, wi: WorkInstruction) -> dict | None:
    return model_info(db, wi.document, _model_version(db, wi))


def bom_lines(db: Session, wi: WorkInstruction) -> list[dict]:
    """組立第一階 BOM（依 3D 模型版次，沒有時用最新版）。"""
    v = _model_version(db, wi) or wi.document.latest_version
    if not v:
        return []
    tree = bom.expand(db, wi.document, v, levels=1)
    return [{"line_id": n["line_id"], "find_no": n["find_no"], "number": n["number"], "name": n["name"], "qty": n["quantity"],
             "unit": n["unit"], "kind": n["kind"], "document_id": (n.get("document") or {}).get("id")} for n in tree["lines"]]


def _match(item: dict, line: dict) -> bool:
    if item.get("line_id") and item["line_id"] == line["line_id"]:
        return True
    return not item.get("line_id") and bool(item.get("number")) and item["number"] == line["number"]


def bom_usage(db: Session, wi: WorkInstruction, steps: list[dict] | None = None) -> dict:
    """用料檢查：每個 BOM 項目用在哪些步驟、合計數量；漏用與數量不符列為警告（發行時只提醒）。"""
    steps = steps if steps is not None else [step_out(s) for s in wi.steps]
    lines = bom_lines(db, wi)
    rows, warnings, extra = [], [], []
    for ln in lines:
        used, seqs = 0.0, []
        for s in steps:
            for it in s.get("bom_items") or []:
                if _match(it, ln):
                    used += it["qty"]
                    seqs.append(s["seq"])
        state = "missing" if not seqs else "ok" if abs(used - ln["qty"]) < 1e-6 else "over" if used > ln["qty"] else "short"
        rows.append({**ln, "used": round(used, 6), "steps": sorted(set(seqs)), "state": state})
        label = f"{ln['find_no'] + ' ' if ln['find_no'] else ''}{ln['number']} {ln['name']}".strip()
        if state == "missing":
            warnings.append(f"BOM {label} 沒有任何步驟用到")
        elif state != "ok":
            warnings.append(f"BOM {label} 數量 {ln['qty']:g}，步驟合計 {used:g}")
    for s in steps:
        for it in s.get("bom_items") or []:
            if not any(_match(it, ln) for ln in lines):
                extra.append({"seq": s["seq"], **it})
    for x in extra:
        warnings.append(f"步驟 {x['seq']} 的零件 {x['number'] or x['name']} 不在 BOM 裡")
    return {"lines": rows, "extra": extra, "warnings": warnings,
            "summary": {"total": len(rows), "missing": sum(r["state"] == "missing" for r in rows),
                        "mismatch": sum(r["state"] in ("over", "short") for r in rows), "extra": len(extra)}}


def _kind(kind: str | None) -> str:
    kind = kind or "assembly"
    if kind not in WI_KINDS:
        fail(422, "指導書種類要是組裝或出廠檢驗")
    return kind


def for_document(db: Session, doc_id: int, kind: str = "assembly") -> dict:
    kind = _kind(kind)
    doc = db.get(Document, doc_id)
    if not doc:
        fail(404, "找不到文件")
    rows = db.scalars(
        select(WorkInstruction).where(WorkInstruction.document_id == doc_id, WorkInstruction.kind == kind)
        .options(*_wi_options()).order_by(WorkInstruction.rev.desc())
    ).all()
    others = db.execute(select(WorkInstruction.kind, func.count()).where(WorkInstruction.document_id == doc_id,
                                                                         WorkInstruction.status != "obsolete")
                        .group_by(WorkInstruction.kind)).all()
    released = next((w for w in rows if w.status == "released"), None)
    draft = next((w for w in rows if w.status == "draft"), None)
    n_records = db.scalar(select(func.count()).select_from(AssemblyRecord).where(AssemblyRecord.document_id == doc_id,
                                                                                 AssemblyRecord.kind == kind)) or 0
    return {
        "kind": kind,
        "kinds": {k: n for k, n in others},
        "document": _doc_brief(doc),
        "released": wi_out(released) if released else None,
        "draft": wi_out(draft) if draft else None,
        "history": [wi_brief(w) for w in rows],
        "record_count": n_records,
    }


def search_wi(db: Session, q: str = "", status: str | None = None, stale: bool = False, kind: str | None = None) -> list[dict]:
    stmt = select(WorkInstruction).join(WorkInstruction.document).options(*_wi_options()).order_by(WorkInstruction.id.desc())
    if kind:
        stmt = stmt.where(WorkInstruction.kind == _kind(kind))
    if status:
        stmt = stmt.where(WorkInstruction.status == status)
    elif not stale:
        stmt = stmt.where(WorkInstruction.status != "obsolete")
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(WorkInstruction.number.ilike(like) | WorkInstruction.title.ilike(like)
                          | Document.doc_number.ilike(like) | Document.title.ilike(like))
    rows = [wi_brief(w) for w in db.scalars(stmt.limit(500)).all()]
    return [r for r in rows if r["stale"]] if stale else rows


def create_wi(db: Session, user: User, document_id: int, title: str = "", kind: str = "assembly") -> WorkInstruction:
    _check_editor(user)
    kind = _kind(kind)
    doc = db.get(Document, document_id)
    if not doc:
        fail(404, "找不到文件")
    same = (WorkInstruction.document_id == doc.id, WorkInstruction.kind == kind)
    if db.scalar(select(WorkInstruction.id).where(*same, WorkInstruction.status == "draft")):
        fail(409, f"這份文件已經有{WI_KINDS[kind]}指導書草稿")
    if db.scalar(select(WorkInstruction.id).where(*same, WorkInstruction.status == "released")):
        fail(409, f"這份文件已經有發行的{WI_KINDS[kind]}指導書，請用「開新版」修改")
    latest = doc.latest_released_version
    default_title = f"{doc.title} 組裝作業指導書" if kind == "assembly" else f"{doc.title} 出廠檢驗"
    wi = WorkInstruction(number=_next_number(db, WorkInstruction, "WI"), document=doc, rev=1, kind=kind,
                         title=(title or "").strip()[:200] or default_title,
                         based_on_revision=latest.revision if latest else None, created_by_id=user.id)
    db.add(wi)
    db.flush()
    audit.log(db, user, "wi_create", "work_instruction", wi.id, number=wi.number, document=doc.id)
    return wi


def _check_draft(wi: WorkInstruction) -> None:
    if wi.status != "draft":
        fail(409, "只有草稿可以修改，已發行的請用「開新版」")


def update_wi(db: Session, wi: WorkInstruction, user: User, data: dict) -> WorkInstruction:
    """整份草稿一起存：標題、備註、步驟（依傳入順序重新編號）。"""
    _check_editor(user)
    _check_draft(wi)
    if "title" in data:
        title = str(data.get("title") or "").strip()[:200]
        if not title:
            fail(422, "請填寫指導書名稱")
        wi.title = title
    if "note" in data:
        wi.note = str(data.get("note") or "")[:4000]
    if "model_version_id" in data:
        mv = data.get("model_version_id")
        if mv is None:
            wi.model_version_id = None
        else:
            from app.models import DocumentVersion

            v = db.get(DocumentVersion, mv) if isinstance(mv, int) and not isinstance(mv, bool) else None
            if not v or v.document_id != wi.document_id:
                fail(422, "3D 模型版次要是這份文件的版本")
            wi.model_version_id = v.id
    if "steps" in data:
        table = get_config(db)["torque"]
        raw = data.get("steps") or []
        if len(raw) > MAX_STEPS:
            fail(422, f"步驟最多 {MAX_STEPS} 個")
        old_keys = {s.image_key for s in wi.steps if s.image_key}
        steps = []
        for i, s in enumerate(raw, 1):
            if not isinstance(s, dict):
                fail(422, "步驟格式不正確")
            checks_raw = s.get("checks") or []
            if len(checks_raw) > MAX_CHECKS:
                fail(422, f"每個步驟的檢查項最多 {MAX_CHECKS} 個")
            checks = [clean_check(c, n) for n, c in enumerate(checks_raw, 1)]
            keys = [c["key"] for c in checks]
            if len(set(keys)) != len(keys):
                fail(422, f"步驟 {i} 的檢查項代號重複")
            key = str(s.get("image_key") or "")
            if key and key not in old_keys and not key.startswith(f"assembly/wi/{wi.id}/"):
                fail(422, "步驟圖片不正確，請重新上傳")
            fasteners = clean_fasteners(s.get("fasteners"), table)
            if s.get("torque_checks"):  # 依螺絲產生扭力檢查項（同規格已有的不重複產生）
                have = {c["label"] for c in checks}
                for f in fasteners:
                    if f["torque"] is None:
                        continue
                    c = torque_check(f, len(checks) + 1, table.get("tol") or TORQUE_TOL)
                    while c["key"] in keys:
                        c["key"] += "x"
                    if c["label"] not in have and len(checks) < MAX_CHECKS:
                        checks.append(c)
                        keys.append(c["key"])
            steps.append(WorkInstructionStep(
                seq=i, title=str(s.get("title") or "").strip()[:200], body=str(s.get("body") or "")[:4000],
                caution=str(s.get("caution") or "")[:2000], tools=str(s.get("tools") or "")[:2000],
                parts=str(s.get("parts") or "")[:2000], image_key=key, image_w=int(s.get("image_w") or 0),
                image_h=int(s.get("image_h") or 0), checks=checks, view3d=clean_view3d(s.get("view3d")),
                bom_items=clean_bom_items(s.get("bom_items")), fasteners=fasteners,
            ))
        wi.steps.clear()
        db.flush()
        wi.steps.extend(steps)
    wi.updated_at = utcnow()
    db.flush()
    audit.log(db, user, "wi_update", "work_instruction", wi.id, number=wi.number, steps=len(wi.steps))
    return wi


def upload_image(db: Session, wi: WorkInstruction, user: User, data: bytes) -> dict:
    from app.services.field_reports import process_photo
    from app.storage import get_storage

    _check_editor(user)
    _check_draft(wi)
    jpg, w, h = process_photo(data)
    key = f"assembly/wi/{wi.id}/{uuid.uuid4().hex[:16]}.jpg"
    get_storage().put_bytes(key, jpg, "image/jpeg")
    return {"image_key": key, "image_url": image_url(key), "image_w": w, "image_h": h}


def release_wi(db: Session, wi: WorkInstruction, user: User) -> WorkInstruction:
    _check_editor(user)
    _check_draft(wi)
    problems = release_problems([step_out(s) for s in wi.steps])
    if problems:
        fail(422, "還不能發行：" + "；".join(problems[:5]))
    latest = wi.document.latest_released_version
    if not latest:
        fail(409, "文件還沒有發行版，請先發行文件再發行作業指導書")
    for old in db.scalars(select(WorkInstruction).where(WorkInstruction.document_id == wi.document_id, WorkInstruction.kind == wi.kind,
                                                        WorkInstruction.status == "released")).all():
        old.status = "obsolete"
    if not wi.model_version_id and any(st.view3d for st in wi.steps):
        mv = _model_version(db, wi)
        wi.model_version_id = mv.id if mv else None  # 發行時固定 3D 畫面依據的版次
    wi.status = "released"
    wi.released_by_id = user.id
    wi.released_at = utcnow()
    wi.based_on_revision = latest.revision
    db.flush()
    audit.log(db, user, "wi_release", "work_instruction", wi.id, number=wi.number, rev=wi.rev, revision=latest.revision)
    from app.services import control_plans

    control_plans.on_wi_released(db, wi, user)  # P81：管制計畫需重新確認
    return wi


def revise_wi(db: Session, wi: WorkInstruction, user: User) -> WorkInstruction:
    _check_editor(user)
    if wi.status != "released":
        fail(409, "只有發行中的作業指導書可以開新版")
    if db.scalar(select(WorkInstruction.id).where(WorkInstruction.document_id == wi.document_id, WorkInstruction.kind == wi.kind,
                                                  WorkInstruction.status == "draft")):
        fail(409, f"這份文件已經有{WI_KINDS[wi.kind]}指導書草稿")
    latest = wi.document.latest_released_version
    new = WorkInstruction(number=wi.number, document_id=wi.document_id, rev=wi.rev + 1, kind=wi.kind, title=wi.title, note=wi.note,
                          based_on_revision=latest.revision if latest else wi.based_on_revision, created_by_id=user.id,
                          model_version_id=wi.model_version_id)
    new.steps = [WorkInstructionStep(seq=s.seq, title=s.title, body=s.body, caution=s.caution, tools=s.tools, parts=s.parts,
                                     image_key=s.image_key, image_w=s.image_w, image_h=s.image_h,
                                     checks=[dict(c) for c in s.checks or []], view3d=s.view3d,
                                     bom_items=[dict(x) for x in s.bom_items or []],
                                     fasteners=[dict(x) for x in s.fasteners or []]) for s in wi.steps]
    db.add(new)
    db.flush()
    audit.log(db, user, "wi_revise", "work_instruction", new.id, number=new.number, rev=new.rev, from_id=wi.id)
    return new


def obsolete_wi(db: Session, wi: WorkInstruction, user: User) -> WorkInstruction:
    _check_editor(user)
    if wi.status == "obsolete":
        fail(409, "這份作業指導書已經作廢")
    if wi.status == "draft":
        audit.log(db, user, "wi_delete_draft", "work_instruction", wi.id, number=wi.number)
        db.delete(wi)
        db.flush()
        return wi
    wi.status = "obsolete"
    db.flush()
    audit.log(db, user, "wi_obsolete", "work_instruction", wi.id, number=wi.number)
    return wi


def on_released(db: Session, doc: Document, user: User) -> None:
    """文件發行新版次：通知發行中指導書的作者與發行人確認內容。"""
    wis = db.scalars(select(WorkInstruction).where(WorkInstruction.document_id == doc.id, WorkInstruction.status == "released")).all()
    latest = doc.latest_released_version
    for wi in wis:
        if latest and wi.based_on_revision and latest.revision != wi.based_on_revision:
            notify(db, [wi.created_by, wi.released_by], f"文件已改版，請確認作業指導書 {wi.number}",
                   f"{doc.full_number} {doc.title} 已發行 {latest.revision} 版，作業指導書是依 {wi.based_on_revision} 版撰寫。"
                   "請確認內容，需要修改請開新版。", f"/documents/{doc.id}?tab=wi&kind={wi.kind}", exclude=user)


# ---------------------------------------------------------------- 組裝紀錄


def _rec_options():
    return (
        selectinload(AssemblyRecord.entries).selectinload(AssemblyEntry.by),
        selectinload(AssemblyRecord.machine),
        selectinload(AssemblyRecord.document),
        selectinload(AssemblyRecord.started_by),
        selectinload(AssemblyRecord.completed_by),
        selectinload(AssemblyRecord.deviation_by),
    )


def load_record(db: Session, rid: int) -> AssemblyRecord:
    r = db.scalar(select(AssemblyRecord).where(AssemblyRecord.id == rid).options(*_rec_options()))
    if not r:
        fail(404, "找不到組裝紀錄")
    return r


def _released_wi(db: Session, doc_id: int, kind: str) -> WorkInstruction | None:
    return db.scalar(select(WorkInstruction).where(WorkInstruction.document_id == doc_id, WorkInstruction.kind == kind,
                                                   WorkInstruction.status == "released")
                     .options(selectinload(WorkInstruction.steps)))


def start(db: Session, user: User, machine_id: int, document_id: int, kind: str = "assembly",
          service_order_id: int | None = None) -> AssemblyRecord:
    """開始（或回到已有的）紀錄。精度校正（P77）用出廠檢驗指導書、掛在服務工單上，每張工單各一份。"""
    calibration = kind == "calibration"
    if calibration and not service_order_id:
        fail(422, "精度校正紀錄要從服務工單開始")
    wi_kind = "final_test" if calibration else _kind(kind)
    kind = "calibration" if calibration else wi_kind
    slot = service_order_id if calibration else 0
    m = db.get(Machine, machine_id)
    if not m:
        fail(404, "找不到機台")
    if m.status == "retired":
        fail(409, "已報廢的機台不能開始組裝紀錄")
    wi = _released_wi(db, document_id, wi_kind)
    if not wi:
        fail(404, f"這份文件沒有發行中的{WI_KINDS[wi_kind]}指導書")
    exist = db.scalar(select(AssemblyRecord).where(AssemblyRecord.machine_id == m.id, AssemblyRecord.document_id == document_id,
                                                   AssemblyRecord.kind == kind, AssemblyRecord.slot == slot))
    if exist:
        return exist
    mv = _model_version(db, wi)
    snap = {"wi_id": wi.id, "number": wi.number, "rev": wi.rev, "title": wi.title, "based_on_revision": wi.based_on_revision,
            "model_version_id": mv.id if mv else None,
            "steps": [{k: v for k, v in step_out(s).items() if k != "image_url"} for s in wi.steps]}
    for s in snap["steps"]:
        for c in s["checks"]:
            c.pop("spec", None)
            c.pop("kind_label", None)
    r = AssemblyRecord(number=_next_number(db, AssemblyRecord, "AR"), machine_id=m.id, wi_id=wi.id, document_id=document_id, kind=kind,
                       slot=slot, service_order_id=service_order_id if calibration else None, snapshot=snap, started_by_id=user.id)
    db.add(r)
    db.flush()
    audit.log(db, user, "assembly_start", "assembly_record", r.id, number=r.number, machine=m.serial, wi=wi.number)
    return r


def _steps(r: AssemblyRecord) -> list[dict]:
    return list((r.snapshot or {}).get("steps") or [])


def _step(r: AssemblyRecord, seq: int) -> dict:
    s = next((s for s in _steps(r) if s["seq"] == seq), None)
    if not s:
        fail(404, f"找不到步驟 {seq}")
    return s


def _entry_map(r: AssemblyRecord) -> dict[tuple[int, str], AssemblyEntry]:
    return {(e.step_seq, e.check_key): e for e in r.entries}


def _check_open(r: AssemblyRecord) -> None:
    if r.status != "in_progress":
        fail(409, "組裝紀錄已完成，要修改請管理員重新開啟")


def _entry(db: Session, r: AssemblyRecord, seq: int, key: str) -> AssemblyEntry:
    e = _entry_map(r).get((seq, key))
    if not e:
        e = AssemblyEntry(step_seq=seq, check_key=key)
        r.entries.append(e)
    return e


def _undone(db: Session, r: AssemblyRecord, seq: int) -> None:
    done = _entry_map(r).get((seq, DONE))
    if done:
        r.entries.remove(done)
        db.delete(done)


def save_entry(db: Session, r: AssemblyRecord, user: User, data: dict) -> AssemblyEntry:
    """填寫一個檢查項；已完成的步驟被修改時要重新簽名。"""
    _check_open(r)
    seq = int(data.get("step_seq") or 0)
    step = _step(r, seq)
    key = str(data.get("key") or "")
    c = next((c for c in step["checks"] if c["key"] == key), None)
    if not c:
        fail(404, "找不到這個檢查項")
    if c["kind"] == "preload":
        fail(422, "預壓調整要在預壓調整紀錄接受後自動填入，請按「開啟預壓調整」")
    if c["kind"] == "clamp":
        fail(422, "夾緊測試要在夾緊測試單接受後自動填入，請按「開啟夾緊測試」")
    if c["kind"] == "lube":
        fail(422, "潤滑加注要在加注紀錄接受後自動填入，請按「開啟加注紀錄」")
    note = str(data.get("note") or "").strip()[:1000]
    e = _entry(db, r, seq, key)
    before = {"value": e.value, "text": e.text, "result": e.result}
    if c["kind"] in NUMERIC:
        v = _num(data.get("value"), c["label"] or KINDS[c["kind"]])
        if v is None:
            fail(422, "請輸入數值")
        e.value, e.result = v, judge(c, v)
    elif c["kind"] == "check":
        res = data.get("result") or "pass"
        if res not in ("pass", "fail", "na"):
            fail(422, "確認結果要是 OK、NG 或不適用")
        if res == "na" and c.get("required"):
            fail(422, "必填的確認項目不能選不適用")
        e.result = res
    else:
        text = str(data.get("text") or "").strip()[:1000]
        if not text and c.get("required"):
            fail(422, "請填寫內容")
        e.text, e.result = text, "pass"
    if e.result == "fail" and not note:
        fail(422, "NG 請說明狀況與處理方式")
    e.note = note
    e.by_id = user.id
    e.at = utcnow()
    if "gauge_id" in data and c["kind"] in NUMERIC:
        from app.services import gauges

        db.flush()
        gauges.on_entry(db, user, r, e, data.get("gauge_id"), str(data.get("override_reason") or ""),
                        f"步驟 {seq} {c['label'] or KINDS[c['kind']]}")
    _undone(db, r, seq)
    db.flush()
    audit.log(db, user, "assembly_entry", "assembly_record", r.id, step=seq, key=key, before=before,
              after={"value": e.value, "text": e.text, "result": e.result})
    if c["kind"] in NUMERIC:
        from app.services import spc

        spc.on_entry(db, r, e)  # P80：評估對應的 SPC 管制項目
    return e


def save_photo(db: Session, r: AssemblyRecord, user: User, seq: int, key: str, data: bytes) -> AssemblyEntry:
    from app.services.field_reports import process_photo
    from app.storage import get_storage

    _check_open(r)
    step = _step(r, seq)
    if not any(c["key"] == key for c in step["checks"]):
        fail(404, "找不到這個檢查項")
    jpg, _w, _h = process_photo(data)
    pk = f"assembly/records/{r.id}/{uuid.uuid4().hex[:16]}.jpg"
    get_storage().put_bytes(pk, jpg, "image/jpeg")
    e = _entry(db, r, seq, key)
    e.photo_key = pk
    e.by_id = user.id
    e.at = utcnow()
    _undone(db, r, seq)
    db.flush()
    audit.log(db, user, "assembly_photo", "assembly_record", r.id, step=seq, key=key)
    return e


def _filled(c: dict, e: AssemblyEntry | None) -> bool:
    if not e:
        return False
    if c["kind"] in NUMERIC:
        return e.value is not None
    if c["kind"] in ("text", "preload", "clamp", "lube"):
        return bool(e.text) and bool(e.result)
    return bool(e.result)


def step_missing(c_step: dict, em: dict) -> list[str]:
    out = []
    for c in c_step["checks"]:
        e = em.get((c_step["seq"], c["key"]))
        name = c["label"] or KINDS[c["kind"]]
        if c.get("required") and not _filled(c, e):
            out.append(f"「{name}」未填")
        if c.get("photo") and not (e and e.photo_key):
            out.append(f"「{name}」要拍照")
    return out


def finish_step(db: Session, r: AssemblyRecord, user: User, seq: int) -> AssemblyEntry:
    _check_open(r)
    step = _step(r, seq)
    em = _entry_map(r)
    missing = step_missing(step, em)
    if missing:
        fail(422, f"步驟 {seq} 還不能完成：" + "、".join(missing))
    e = _entry(db, r, seq, DONE)
    e.result = "pass"
    e.by_id = user.id
    e.at = utcnow()
    db.flush()
    audit.log(db, user, "assembly_step_done", "assembly_record", r.id, step=seq)
    return e


def counts(r: AssemblyRecord) -> dict:
    steps = _steps(r)
    em = _entry_map(r)
    keys = {(s["seq"], c["key"]) for s in steps for c in s["checks"]}
    done = sum(1 for s in steps if (s["seq"], DONE) in em)
    fails = sum(1 for k, e in em.items() if k in keys and e.result == "fail")
    return {"step_total": len(steps), "done": done, "fail": fails}


def complete(db: Session, r: AssemblyRecord, user: User, deviation_note: str = "") -> AssemblyRecord:
    _check_open(r)
    n = counts(r)
    if n["done"] < n["step_total"]:
        fail(422, f"還有 {n['step_total'] - n['done']} 個步驟沒完成")
    note = (deviation_note or "").strip()[:2000]
    if n["fail"]:
        if not _is_editor(user):
            fail(403, f"有 {n['fail']} 個 NG 項目，需要工程師特採放行")
        if not note:
            fail(422, "有 NG 項目，特採放行請寫原因")
        r.deviation_note = note
        r.deviation_by_id = user.id
    r.status = "completed"
    r.completed_by_id = user.id
    r.completed_at = utcnow()
    db.flush()
    audit.log(db, user, "assembly_complete", "assembly_record", r.id, number=r.number, fail=n["fail"], deviation=note or None)
    if not n["fail"] or r.started_by_id == user.id:
        return r
    starter = db.get(User, r.started_by_id) if r.started_by_id else None
    notify(db, [starter], f"組裝紀錄 {r.number} 已特採放行", f"{_name(user)}：{note}", f"/assembly/records/{r.id}", exclude=user)
    return r


def reopen(db: Session, r: AssemblyRecord, user: User, reason: str) -> AssemblyRecord:
    if user.role != Role.admin:
        fail(403, "只有管理員可以重新開啟組裝紀錄")
    if r.status != "completed":
        fail(409, "組裝紀錄還沒完成")
    reason = (reason or "").strip()
    if not reason:
        fail(422, "請寫重新開啟的原因")
    old = {"completed_by": _name(r.completed_by), "deviation": r.deviation_note}
    r.status = "in_progress"
    r.completed_at = None
    r.completed_by_id = None
    r.deviation_note = ""
    r.deviation_by_id = None
    db.flush()
    audit.log(db, user, "assembly_reopen", "assembly_record", r.id, number=r.number, reason=reason[:500], before=old)
    return r


def delete_record(db: Session, r: AssemblyRecord, user: User, reason: str) -> None:
    if user.role != Role.admin:
        fail(403, "只有管理員可以刪除組裝紀錄")
    reason = (reason or "").strip()
    if not reason:
        fail(422, "請寫刪除的原因")
    audit.log(db, user, "assembly_delete", "assembly_record", r.id, number=r.number, machine=r.machine.serial, reason=reason[:500])
    db.delete(r)
    db.flush()


def _entry_out(e: AssemblyEntry | None) -> dict | None:
    if not e:
        return None
    return {"value": e.value, "text": e.text, "result": e.result, "note": e.note, "photo_url": image_url(e.photo_key),
            "gauge_id": e.gauge_id, "by": _name(e.by), "at": _iso(e.at)}


def record_brief(r: AssemblyRecord) -> dict:
    snap = r.snapshot or {}
    return {
        "id": r.id,
        "number": r.number,
        "kind": r.kind,
        "kind_label": REC_KINDS.get(r.kind, r.kind),
        "service_order_id": r.service_order_id,
        "status": r.status,
        "status_label": REC_STATUS.get(r.status, r.status),
        "machine": {"id": r.machine.id, "serial": r.machine.serial, "customer": r.machine.customer},
        "document": _doc_brief(r.document),
        "wi": {"id": r.wi_id, "number": snap.get("number"), "rev": snap.get("rev"), "title": snap.get("title")},
        **counts(r),
        "deviation": bool(r.deviation_note),
        "started_by": _name(r.started_by),
        "started_at": _iso(r.started_at),
        "completed_by": _name(r.completed_by),
        "completed_at": _iso(r.completed_at),
    }


def record_out(r: AssemblyRecord) -> dict:
    em = _entry_map(r)
    steps = []
    for s in _steps(r):
        out = step_out(s)
        for c in out["checks"]:
            c["entry"] = _entry_out(em.get((s["seq"], c["key"])))
        out["done"] = _entry_out(em.get((s["seq"], DONE)))
        out["missing"] = step_missing(s, em)
        steps.append(out)
    from app.services import control_plans

    control_plans.annotate_steps(control_plans.session_of(r), r.document_id, steps)  # P81：CC／SC 標記
    db = control_plans.session_of(r)
    mvid = (r.snapshot or {}).get("model_version_id")
    from app.models import DocumentVersion

    model = model_info(db, r.document, db.get(DocumentVersion, mvid)) if mvid else None
    if model:
        model["stale"] = False  # 紀錄凍結在開始時的模型版次
    return {**record_brief(r), "based_on_revision": (r.snapshot or {}).get("based_on_revision"), "steps": steps, "model": model,
            "deviation_note": r.deviation_note, "deviation_by": _name(r.deviation_by)}


def search_records(db: Session, q: str = "", status: str | None = None, fail_only: bool = False) -> list[dict]:
    stmt = (select(AssemblyRecord).join(AssemblyRecord.machine).join(AssemblyRecord.document)
            .options(*_rec_options()).order_by(AssemblyRecord.id.desc()))
    if status:
        stmt = stmt.where(AssemblyRecord.status == status)
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(AssemblyRecord.number.ilike(like) | Machine.serial.ilike(like) | Document.doc_number.ilike(like)
                          | Document.title.ilike(like))
    rows = [record_brief(r) for r in db.scalars(stmt.limit(500)).all()]
    return [r for r in rows if r["fail"]] if fail_only else rows


def counts_for(db: Session, user: User) -> dict:
    n = db.scalar(select(func.count()).select_from(AssemblyRecord).where(AssemblyRecord.started_by_id == user.id,
                                                                         AssemblyRecord.status == "in_progress")) or 0
    return {"assembly_open": n}


# ---------------------------------------------------------------- 機台應做的組裝紀錄


def _machine_doc_ids(db: Session, m: Machine) -> list[int]:
    """機台組態裡的文件（依 BOM 順序，不重複）：凍結用實際組態，未凍結用機種最新發行版展開。"""
    ids: list[int] = []
    if m.config_frozen_at:
        ids = [ln.document_id for ln in m.config_lines if ln.document_id]
    else:
        model = m.model_document
        ids.append(model.id)
        top = model.latest_released_version
        if top:
            tree = bom.expand(db, model, top, released_only=True)
            ids += [n["document"]["id"] for n in bom.iter_nodes(tree["lines"]) if n.get("document")]
    seen: set[int] = set()
    return [i for i in ids if not (i in seen or seen.add(i))]


def machine_status(db: Session, m: Machine) -> dict:
    """應做與已做的紀錄：組裝依 BOM 順序在前，出廠檢驗在後；鍵是（文件, 種類）。"""
    doc_ids = _machine_doc_ids(db, m)
    wis = {(w.document_id, w.kind): w for w in db.scalars(
        select(WorkInstruction).where(WorkInstruction.document_id.in_(doc_ids), WorkInstruction.status == "released")
        .options(selectinload(WorkInstruction.document), selectinload(WorkInstruction.steps))
    ).all()} if doc_ids else {}
    recs = {(r.document_id, r.kind): r for r in db.scalars(
        select(AssemblyRecord).where(AssemblyRecord.machine_id == m.id, AssemblyRecord.slot == 0).options(*_rec_options())
    ).all()}
    keys = [(d, k) for k in WI_KINDS for d in doc_ids if (d, k) in wis]
    keys += [k for k in recs if k not in keys]
    items = []
    for key in keys:
        wi = wis.get(key)
        r = recs.get(key)
        doc = wi.document if wi else r.document
        state = "not_started"
        if r:
            state = ("deviation" if r.deviation_note else "completed") if r.status == "completed" else "in_progress"
        items.append({
            "kind": key[1],
            "kind_label": WI_KINDS.get(key[1], key[1]),
            "document": _doc_brief(doc),
            "wi": wi_brief(wi) if wi else None,
            "record": record_brief(r) if r else None,
            "state": state,
            "required": key[0] in doc_ids and wi is not None,
        })
    missing = [x for x in items if x["required"] and x["state"] in ("not_started", "in_progress")]
    return {"machine": {"id": m.id, "serial": m.serial, "status": m.status}, "items": items, "missing": len(missing)}


def ship_problems(db: Session, m: Machine) -> list[str]:
    st = machine_status(db, m)
    out = []
    for x in st["items"]:
        if not x["required"] or x["state"] not in ("not_started", "in_progress"):
            continue
        label = "未開始" if x["state"] == "not_started" else f"進行中 {x['record']['done']}/{x['record']['step_total']}"
        out.append(f"{x['kind_label']}：{x['document']['full_number']} {x['document']['title']}（{label}）")
    return out


def ship_check(db: Session, m: Machine, user: User) -> list[str]:
    """機台改成已出貨前呼叫：組裝與出廠檢驗紀錄、出貨文件包（P76）。擋下模式有缺項丟 409；提醒模式回傳缺項並寫稽核紀錄。"""
    from app.services import ship_docs

    mode = get_config(db)["ship_check"]
    if mode == "off":
        return []
    problems = ship_problems(db, m) + ship_docs.ship_problems(db, m)
    if not problems:
        return []
    if mode == "block":
        fail(409, f"還有 {len(problems)} 項出貨前要完成的項目，不能改成已出貨：" + "；".join(problems[:10]))
    audit.log(db, user, "assembly_ship_warning", "machine", m.id, serial=m.serial, missing=problems[:50])
    return problems


# ---------------------------------------------------------------- 匯出


def _record_rows(r: AssemblyRecord) -> list[list]:
    em = _entry_map(r)
    rows = []
    for s in _steps(r):
        done = em.get((s["seq"], DONE))
        for c in s["checks"]:
            e = em.get((s["seq"], c["key"]))
            rows.append([
                r.machine.serial, r.number, s["seq"], s["title"], c["label"], KINDS.get(c["kind"], c["kind"]), spec_text(c),
                e.value if e and e.value is not None else (e.text if e else ""), c.get("unit") or "",
                {"pass": "OK", "fail": "NG", "na": "不適用"}.get(e.result, "") if e else "", e.note if e else "",
                "有" if e and e.photo_key else "", _name(e.by) if e else "",
                bom._aware(e.at).strftime("%Y-%m-%d %H:%M") if e else "", _name(done.by) if done else "",
            ])
    return rows


HEAD = ["機台", "紀錄", "步驟", "步驟名稱", "檢查項", "種類", "規格", "實測／內容", "單位", "判定", "說明", "照片", "填寫人", "時間", "步驟簽名"]
WIDTHS = [14, 14, 6, 20, 20, 8, 22, 14, 8, 8, 30, 6, 10, 16, 10]


def export_record(r: AssemblyRecord) -> bytes:
    from openpyxl import Workbook

    from app.services.ecn_effectivity import _sheet

    b = record_brief(r)
    wb = Workbook()
    _sheet(wb, "基本資料", ["項目", "內容"], [
        ["紀錄編號", r.number], ["機台序號", r.machine.serial], ["客戶", r.machine.customer],
        ["文件", f"{b['document']['full_number']} {b['document']['title']}"],
        ["作業指導書", f"{b['wi']['number']} 第 {b['wi']['rev']} 版 {b['wi']['title']}"],
        ["狀態", b["status_label"]], ["步驟", f"{b['done']}/{b['step_total']}"], ["NG 項目", b["fail"]],
        ["開始", f"{b['started_by']} {(b['started_at'] or '')[:16].replace('T', ' ')}"],
        ["完成", f"{b['completed_by']} {(b['completed_at'] or '')[:16].replace('T', ' ')}"],
        ["特採放行", f"{_name(r.deviation_by)}：{r.deviation_note}" if r.deviation_note else ""],
    ], [14, 60], first=True)
    _sheet(wb, "檢查紀錄", HEAD, _record_rows(r), WIDTHS)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_machine(db: Session, m: Machine) -> bytes:
    from openpyxl import Workbook

    from app.services.ecn_effectivity import _sheet

    st = machine_status(db, m)
    recs = db.scalars(select(AssemblyRecord).where(AssemblyRecord.machine_id == m.id).options(*_rec_options())
                      .order_by(AssemblyRecord.id)).all()
    wb = Workbook()
    state = {"not_started": "未開始", "in_progress": "進行中", "completed": "已完成", "deviation": "特採放行"}
    _sheet(wb, "組裝紀錄總表", ["種類", "文件", "名稱", "作業指導書", "紀錄", "狀態", "步驟", "NG", "完成人", "完成時間"], [
        [x["kind_label"], x["document"]["full_number"], x["document"]["title"], x["wi"]["number"] if x["wi"] else "",
         x["record"]["number"] if x["record"] else "", state[x["state"]],
         f"{x['record']['done']}/{x['record']['step_total']}" if x["record"] else "", x["record"]["fail"] if x["record"] else "",
         x["record"]["completed_by"] if x["record"] else "", (x["record"]["completed_at"] or "")[:16].replace("T", " ") if x["record"] else ""]
        for x in st["items"]
    ], [10, 20, 24, 14, 14, 10, 8, 6, 10, 16], first=True)
    _sheet(wb, "檢查紀錄", HEAD, [row for r in recs for row in _record_rows(r)], WIDTHS)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

"""P58 標準件規格化：內建標準件分類範本、命名樣板、標準系列檢查、既有料件規格清理、機構計算帶出料號。

命名樣板語法：
- `{key}`：規格值（數字去掉多餘的 0）
- `{key:bore}`：軸承內徑代號（10→00、12→01、15→02、17→03、20 以上 ÷5）
- `{key|A=x,B=y}`：選項對照（沒列到的值原樣輸出）

標準系列 series：
- `values`：{欄位: [允許值]}，數字欄位比對數值
- `rows`：允許的尺寸組合（例如軸承 系列×內徑×外徑×寬），規格中有出現的欄位要能對到其中一列
"""

from __future__ import annotations

import math
import re

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import CalcRun, PartClass, PartStatus, PurchasedPart, Role, SystemSetting, User
from app.services import audit
from app.services import mech_tables as T
from app.services.versioning import VersioningError

KEY = "std_parts_config"
MODES = ("warn", "block")
DEFAULTS = {"on_nonstandard": "warn", "require_reason": True}
STD_LABEL = {"standard": "標準", "nonstandard": "非標準", "unchecked": "未檢查"}


def fail(status: int, msg: str):
    raise VersioningError(status, msg)


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = dict(row.value) if row else {}
    mode = v.get("on_nonstandard", DEFAULTS["on_nonstandard"])
    return {"on_nonstandard": mode if mode in MODES else "warn", "require_reason": bool(v.get("require_reason", True))}


def save_config(db: Session, user: User, value: dict) -> dict:
    value = value or {}
    mode = value.get("on_nonstandard", "warn")
    if mode not in MODES:
        fail(422, "非標準件處理只能是 warn（提醒並要求原因）或 block（只有管理員可建立）")
    cfg = {"on_nonstandard": mode, "require_reason": bool(value.get("require_reason", True))}
    row = db.get(SystemSetting, KEY)
    if row:
        row.value = cfg
    else:
        db.add(SystemSetting(key=KEY, value=cfg))
    audit.log(db, user, "std_parts_settings", "system", None, **cfg)
    db.flush()
    return cfg


# ---------------------------------------------------------------- 內建範本


def _num_f(key, label, unit="mm", required=True):
    return {"key": key, "label": label, "type": "number", "unit": unit, "options": [], "required": required}


def _sel(key, label, options, required=True):
    return {"key": key, "label": label, "type": "select", "unit": "", "options": list(options), "required": required}


def _txt(key, label, required=False):
    return {"key": key, "label": label, "type": "text", "unit": "", "options": [], "required": required}


# 深溝滾珠軸承 60／62／63 系列（內徑 10～60），系列、內徑、外徑、寬
_BRG = {
    "60": [(10, 26, 8), (12, 28, 8), (15, 32, 9), (17, 35, 10), (20, 42, 12), (25, 47, 12), (30, 55, 13), (35, 62, 14), (40, 68, 15),
           (45, 75, 16), (50, 80, 16), (55, 90, 18), (60, 95, 18)],
    "62": [(10, 30, 9), (12, 32, 10), (15, 35, 11), (17, 40, 12), (20, 47, 14), (25, 52, 15), (30, 62, 16), (35, 72, 17), (40, 80, 18),
           (45, 85, 19), (50, 90, 20), (55, 100, 21), (60, 110, 22)],
    "63": [(10, 35, 11), (12, 37, 12), (15, 42, 13), (17, 47, 14), (20, 52, 15), (25, 62, 17), (30, 72, 19), (35, 80, 21), (40, 90, 23),
           (45, 100, 25), (50, 110, 27), (55, 120, 29), (60, 130, 31)],
}
BOLT_L = [6, 8, 10, 12, 16, 20, 25, 30, 35, 40, 45, 50, 55, 60, 65, 70, 80, 90, 100, 110, 120]
KEY_L = [6, 8, 10, 12, 14, 16, 18, 20, 22, 25, 28, 32, 36, 40, 45, 50, 56, 63, 70, 80, 90, 100, 110, 125, 140, 160, 180, 200]
PIN_D = [2, 3, 4, 5, 6, 8, 10, 12, 16, 20]
PIN_L = [6, 8, 10, 12, 14, 16, 18, 20, 25, 30, 35, 40, 45, 50, 60, 70, 80, 100]
LOCKNUTS = ["M10x0.75", "M12x1", "M15x1", "M17x1", "M20x1", "M25x1.5", "M30x1.5", "M35x1.5", "M40x1.5", "M45x1.5", "M50x1.5",
            "M55x2", "M60x2", "M65x2", "M70x2", "M75x2", "M80x2", "M85x2", "M90x2", "M100x2"]
SEAL_MAP = "OPEN=,ZZ=ZZ,2RS=-2RS"

BUILTIN = [
    {
        "code": "BRG", "name": "深溝滾珠軸承", "keywords": "深溝,滾珠軸承,ball bearing,軸承",
        "description": "60／62／63 系列；型號依「系列＋內徑代號＋密封」產生，例如 6205-2RS",
        "spec_fields": [_sel("series", "系列", ["60", "62", "63"]), _num_f("d", "內徑"), _num_f("D", "外徑"), _num_f("B", "寬"),
                        _sel("seal", "密封", ["OPEN", "ZZ", "2RS"]), _num_f("Cr", "動額定負荷", "kN", False),
                        _num_f("C0r", "靜額定負荷", "kN", False)],
        "name_template": "深溝滾珠軸承 {series}{d:bore}{seal|" + SEAL_MAP + "}",
        "model_template": "{series}{d:bore}{seal|" + SEAL_MAP + "}",
        "series": {"rows": [{"series": s, "d": d, "D": D, "B": B} for s, rows in _BRG.items() for d, D, B in rows]},
    },
    {
        "code": "XRB", "name": "交叉滾子軸承", "keywords": "交叉滾子,cross roller,crossed roller,主軸承",
        "description": "轉台與搖擺頭主軸承；dp、Cr、C0r 會帶入主軸承計算",
        "spec_fields": [_num_f("d", "內徑"), _num_f("D", "外徑"), _num_f("B", "寬"), _num_f("dp", "滾子節圓直徑", "mm", False),
                        _num_f("Cr", "動額定負荷", "kN"), _num_f("C0r", "靜額定負荷", "kN")],
        "name_template": "交叉滾子軸承 {d}x{D}x{B}", "model_template": "",
        "series": {},
    },
    {
        "code": "CAMR", "name": "凸輪從動滾子", "keywords": "凸輪從動,cam follower,滾子從動,滾齒凸輪滾子,從動滾子",
        "description": "滾齒凸輪轉塔滾子；外徑、寬、Cr、C0r 會帶入滾齒凸輪計算",
        "spec_fields": [_num_f("D", "外徑"), _num_f("W", "寬度"), _num_f("d", "軸徑", "mm", False), _num_f("Cr", "動額定負荷", "kN"),
                        _num_f("C0r", "靜額定負荷", "kN")],
        "name_template": "凸輪從動滾子 D{D}x{W}", "model_template": "",
        "series": {"values": {"D": [10, 12, 13, 16, 19, 22, 26, 30, 32, 35, 40, 47, 52, 62, 72, 80, 90]}},
    },
    {
        "code": "SCREW", "name": "六角承窩螺栓", "keywords": "內六角,六角承窩,螺栓,螺絲,cap screw,socket head",
        "description": "JIS B 1176／ISO 4762；品名例如 內六角螺栓 M8x20-12.9",
        "spec_fields": [_sel("size", "螺紋", list(T.THREADS)), _num_f("L", "長度"), _sel("grade", "強度等級", ["8.8", "10.9", "12.9"]),
                        _sel("finish", "表面處理", ["黑皮", "鍍鋅", "不鏽鋼"], False)],
        "name_template": "內六角螺栓 {size}x{L}-{grade}", "model_template": "{size}x{L}",
        "series": {"values": {"L": BOLT_L}},
    },
    {
        "code": "OSEAL", "name": "油封", "keywords": "油封,oil seal",
        "description": "JIS B 2402；型號例如 TC30x47x7，常用尺寸組合沿用油封計算的尺寸表",
        "spec_fields": [_sel("type", "型式", list(T.SEAL_TYPES)), _num_f("d", "軸徑"), _num_f("D", "外徑"), _num_f("b", "寬"),
                        _sel("lip", "唇材質", list(T.SEAL_MATERIALS))],
        "name_template": "油封 {type}{d}x{D}x{b} {lip}", "model_template": "{type}{d}x{D}x{b}",
        "series": {"rows": [{"d": d, "D": D, "b": b} for d, rows in T._SEALS.items() for D, b in rows]},
    },
    {
        "code": "ORING", "name": "O 型環", "keywords": "o型環,o 型環,o-ring,oring,o環",
        "description": "JIS B 2401 P／G 號",
        "spec_fields": [_sel("size", "號碼", list(T.ORINGS)), _sel("material", "材質", ["NBR", "FKM", "VMQ", "EPDM"]),
                        _sel("hardness", "硬度", ["70", "90"])],
        "name_template": "O 型環 {size} {material} Hs{hardness}", "model_template": "{size}",
        "series": {},
    },
    {
        "code": "KEY", "name": "平行鍵", "keywords": "平行鍵,鍵,key",
        "description": "JIS B 1301；b×h 依軸徑，長度用標準系列",
        "spec_fields": [_num_f("b", "鍵寬"), _num_f("h", "鍵高"), _num_f("L", "長度")],
        "name_template": "平行鍵 {b}x{h}x{L}", "model_template": "{b}x{h}x{L}",
        "series": {"values": {"L": KEY_L}, "rows": [{"b": b, "h": h} for _, _, b, h, _ in T.KEYS]},
    },
    {
        "code": "PIN", "name": "定位銷", "keywords": "定位銷,平行銷,dowel,pin",
        "description": "JIS B 1354",
        "spec_fields": [_num_f("d", "直徑"), _num_f("L", "長度"), _sel("tol", "公差", ["m6", "h7"])],
        "name_template": "定位銷 {d}x{L} {tol}", "model_template": "{d}x{L}",
        "series": {"values": {"d": PIN_D, "L": PIN_L}},
    },
    {
        "code": "SPRING", "name": "壓縮彈簧", "keywords": "壓縮彈簧,彈簧,spring",
        "description": "線徑、外徑、自由長、彈簧常數",
        "spec_fields": [_num_f("wire", "線徑"), _num_f("OD", "外徑"), _num_f("free_len", "自由長"), _num_f("rate", "彈簧常數", "N/mm", False)],
        "name_template": "壓縮彈簧 {wire}x{OD}x{free_len}", "model_template": "",
        "series": {},
    },
    {
        "code": "MOTOR", "name": "伺服馬達", "keywords": "伺服馬達,馬達,servo motor,dd motor",
        "description": "額定／最大扭矩、轉子慣量、轉速會帶入軸馬達選型",
        "spec_fields": [_num_f("power", "額定功率", "kW"), _num_f("rated_t", "額定扭矩", "N·m"), _num_f("max_t", "最大扭矩", "N·m"),
                        _num_f("inertia", "轉子慣量", "kg·cm²"), _num_f("rated_rpm", "額定轉速", "rpm"),
                        _num_f("max_rpm", "最高轉速", "rpm", False)],
        "name_template": "伺服馬達 {power}kW", "model_template": "",
        "series": {},
    },
    {
        "code": "LOCKNUT", "name": "鎖緊螺帽", "keywords": "鎖緊螺帽,軸承螺帽,lock nut,locknut",
        "description": "軸承固定用精密鎖緊螺帽",
        "spec_fields": [_sel("thread", "螺紋", LOCKNUTS)],
        "name_template": "鎖緊螺帽 {thread}", "model_template": "",
        "series": {},
    },
]
BUILTIN_BY_CODE = {b["code"]: b for b in BUILTIN}


def builtin_out(db: Session) -> list[dict]:
    names = {c.name: c for c in db.scalars(select(PartClass))}
    return [{"code": b["code"], "name": b["name"], "description": b["description"], "field_count": len(b["spec_fields"]),
             "exists": b["name"] in names, "class_id": names[b["name"]].id if b["name"] in names else None} for b in BUILTIN]


def load_builtin(db: Session, user: User, codes: list[str] | None = None) -> list[PartClass]:
    """載入內建範本。同名分類已存在時：補上缺少的規格欄位，空白的代號、樣板、系列、關鍵字才填入，不覆蓋既有設定。"""
    codes = codes or list(BUILTIN_BY_CODE)
    bad = [c for c in codes if c not in BUILTIN_BY_CODE]
    if bad:
        fail(422, f"沒有內建範本 {', '.join(bad)}")
    out = []
    for code in codes:
        b = BUILTIN_BY_CODE[code]
        pc = db.scalar(select(PartClass).where(PartClass.name == b["name"]))
        if pc is None:
            pc = PartClass(name=b["name"], description=b["description"], spec_fields=[dict(f) for f in b["spec_fields"]], code=code,
                           name_template=b["name_template"], model_template=b["model_template"], series=b["series"], parse_patterns=[],
                           keywords=b["keywords"], is_builtin=True)
            db.add(pc)
            action = "create"
        else:
            have = {f["key"] for f in pc.spec_fields or []}
            pc.spec_fields = [*(pc.spec_fields or []), *[dict(f) for f in b["spec_fields"] if f["key"] not in have]]
            pc.code = pc.code or code
            pc.description = pc.description or b["description"]
            pc.name_template = pc.name_template or b["name_template"]
            pc.model_template = pc.model_template or b["model_template"]
            pc.series = pc.series or b["series"]
            pc.keywords = pc.keywords or b["keywords"]
            pc.is_builtin = True
            action = "merge"
        db.flush()
        audit.log(db, user, "std_builtin", "part_class", pc.id, code=code, mode=action)
        out.append(pc)
    return out


# ---------------------------------------------------------------- 分類設定驗證

TPL_RE = re.compile(r"\{(\w+)(?::(\w+))?(?:\|([^}]*))?\}")
FORMATS = {"bore"}


def clean_std(fields: list[dict], body: dict) -> dict:
    """檢查分類的命名樣板、標準系列、解析樣式、關鍵字。回傳要寫入的欄位。"""
    by_key = {f["key"]: f for f in fields}
    out = {}
    for k in ("name_template", "model_template"):
        tpl = str(body.get(k) or "").strip()
        for m in TPL_RE.finditer(tpl):
            if m.group(1) not in by_key:
                fail(422, f"命名樣板的 {{{m.group(1)}}} 不是這個分類的規格欄位")
            if m.group(2) and m.group(2) not in FORMATS:
                fail(422, f"命名樣板格式 :{m.group(2)} 不認得（可用 :bore）")
        out[k] = tpl
    out["code"] = str(body.get("code") or "").strip().upper()
    if out["code"] and not re.fullmatch(r"[A-Z0-9_]{1,32}", out["code"]):
        fail(422, "分類代號只能用英文大寫、數字與底線")
    out["keywords"] = str(body.get("keywords") or "").strip()
    if body.get("series") is not None:
        series = body["series"] or {}
        if not isinstance(series, dict):
            fail(422, "標準系列格式不正確")
        values = {}
        for k, vals in (series.get("values") or {}).items():
            f = by_key.get(k)
            if not f:
                fail(422, f"標準系列的欄位 {k} 不是這個分類的規格欄位")
            if not isinstance(vals, list):
                fail(422, f"標準系列「{f['label']}」要是清單")
            clean = []
            for v in vals:
                if v in (None, ""):
                    continue
                if f["type"] == "number":
                    try:
                        x = float(v)
                    except (TypeError, ValueError):
                        fail(422, f"標準系列「{f['label']}」要填數字")
                    if not math.isfinite(x):
                        fail(422, f"標準系列「{f['label']}」要填數字")
                    clean.append(x)
                else:
                    clean.append(str(v).strip())
            if clean:
                values[k] = sorted(set(clean)) if f["type"] == "number" else list(dict.fromkeys(clean))
        rows = []
        for r in series.get("rows") or []:
            if not isinstance(r, dict) or not r:
                fail(422, "標準尺寸組合格式不正確")
            row = {}
            for k, v in r.items():
                f = by_key.get(k)
                if not f:
                    fail(422, f"標準尺寸組合的欄位 {k} 不是這個分類的規格欄位")
                row[k] = _conv(f, v)
            rows.append(row)
        out["series"] = {k: v for k, v in (("values", values), ("rows", rows)) if v}
    if body.get("parse_patterns") is not None:
        pats = []
        for p in body["parse_patterns"] or []:
            p = str(p).strip()
            if not p:
                continue
            try:
                rx = re.compile(p, re.I)
            except re.error as e:
                fail(422, f"解析樣式「{p}」不是正確的正規表示式：{e}")
            if not rx.groupindex:
                fail(422, f"解析樣式「{p}」要用具名群組 (?P<欄位>…) 指定規格欄位")
            unknown = [g for g in rx.groupindex if g not in by_key]
            if unknown:
                fail(422, f"解析樣式的群組 {', '.join(unknown)} 不是這個分類的規格欄位")
            pats.append(p)
        out["parse_patterns"] = pats
    return out


def _conv(f: dict, v):
    if f["type"] == "number":
        try:
            return float(v)
        except (TypeError, ValueError):
            fail(422, f"「{f['label']}」必須是數字")
    return str(v).strip()


# ---------------------------------------------------------------- 命名與檢查


def fmt(v) -> str:
    if isinstance(v, float) or isinstance(v, int):
        x = float(v)
        return str(int(x)) if x.is_integer() else f"{x:g}"
    return str(v)


def bore_code(d) -> str:
    try:
        x = float(d)
    except (TypeError, ValueError):
        return str(d)
    special = {10: "00", 12: "01", 15: "02", 17: "03"}
    if x in special:
        return special[x]
    if 20 <= x < 500 and x % 5 == 0:
        return f"{int(x // 5):02d}"
    return "/" + fmt(x)


def render_template(tpl: str, specs: dict) -> tuple[str, list[str]]:
    missing: list[str] = []

    def rep(m):
        key, form, mapping = m.group(1), m.group(2), m.group(3)
        v = specs.get(key)
        if v in (None, ""):
            missing.append(key)
            return ""
        if form == "bore":
            return bore_code(v)
        s = fmt(v)
        if mapping is not None:
            for pair in mapping.split(","):
                a, _, b = pair.partition("=")
                if a.strip() == s:
                    return b.strip()
        return s

    text = TPL_RE.sub(rep, tpl or "")
    return re.sub(r"\s+", " ", text).strip(), list(dict.fromkeys(missing))


def has_std(pc: PartClass | None) -> bool:
    if pc is None:
        return False
    series = pc.series or {}
    return bool(pc.name_template or pc.model_template or series.get("values") or series.get("rows")
                or any(f.get("required") for f in pc.spec_fields or []))


def _same(a, b) -> bool:
    try:
        return abs(float(a) - float(b)) < 1e-6
    except (TypeError, ValueError):
        return str(a).strip().upper() == str(b).strip().upper()


def check(pc: PartClass | None, specs: dict, name: str | None = None, model_no: str | None = None) -> dict:
    """回傳 {checked, standard, issues: [{key, label, msg}], warnings: [...], name, model, missing}。
    issues 造成非標準：必要欄位缺、數值不在系列、組合不在允許表。warnings 只提醒：品名或型號與樣板不同。"""
    if not has_std(pc):
        return {"checked": False, "standard": None, "issues": [], "warnings": [], "name": "", "model": "", "missing": []}
    specs = specs or {}
    fields = {f["key"]: f for f in pc.spec_fields or []}
    label = lambda k: fields.get(k, {}).get("label") or k  # noqa: E731
    issues, warnings = [], []
    for k, f in fields.items():
        if f.get("required") and specs.get(k) in (None, ""):
            issues.append({"key": k, "label": f["label"], "msg": f"缺少「{f['label']}」"})
    series = pc.series or {}
    for k, vals in (series.get("values") or {}).items():
        v = specs.get(k)
        if v in (None, "") or not vals:
            continue
        if not any(_same(v, s) for s in vals):
            issues.append({"key": k, "label": label(k), "msg": f"「{label(k)}」{fmt(v)} 不在標準系列（{'、'.join(fmt(s) for s in vals[:12])}"
                                                               f"{'…' if len(vals) > 12 else ''}）"})
    rows = series.get("rows") or []
    if rows:
        keys = list(dict.fromkeys(k for r in rows for k in r))
        present = [k for k in keys if specs.get(k) not in (None, "")]
        if present and not any(all(k not in r or _same(specs[k], r[k]) for k in present) for r in rows):
            combo = "×".join(f"{label(k)} {fmt(specs[k])}" for k in present)
            issues.append({"key": present[0], "label": label(present[0]), "msg": f"{combo} 不在標準尺寸組合表"})
    nm, miss1 = render_template(pc.name_template, specs)
    md, miss2 = render_template(pc.model_template, specs)
    missing = list(dict.fromkeys(miss1 + miss2))
    if pc.name_template and not miss1 and name is not None and name.strip() != nm:
        warnings.append({"key": "name", "label": "品名", "msg": f"品名與命名規則不同，建議「{nm}」"})
    if pc.model_template and not miss2 and model_no is not None and model_no.strip() != md:
        warnings.append({"key": "model_no", "label": "型號", "msg": f"型號與命名規則不同，建議「{md}」"})
    return {"checked": True, "standard": not issues, "issues": issues, "warnings": warnings, "name": nm if not miss1 else "",
            "model": md if not miss2 else "", "missing": [label(k) for k in missing]}


def apply_status(db: Session, user: User, p: PurchasedPart, pc: PartClass | None, reason: str | None) -> dict:
    """建立或修改外購件時呼叫：依檢查結果寫 std_status，非標準時依設定要求原因或只讓管理員建立。"""
    res = check(pc, p.specs or {})
    if not res["checked"]:
        p.std_status, p.std_reason = "unchecked", ""
        return res
    if res["standard"]:
        p.std_status, p.std_reason = "standard", ""
        return res
    cfg = get_config(db)
    msg = "；".join(i["msg"] for i in res["issues"])
    if cfg["on_nonstandard"] == "block" and user.role != Role.admin:
        fail(422, f"規格不符合標準：{msg}。目前設定只有管理員可以建立非標準件")
    reason = (p.std_reason if reason is None else reason).strip()
    if cfg["require_reason"] and not reason:
        fail(422, f"規格不符合標準：{msg}。請填寫非標準原因")
    p.std_status, p.std_reason = "nonstandard", reason
    return res


# ---------------------------------------------------------------- 文字解析

SEAL_ALIAS = {"ZZ": "ZZ", "2Z": "ZZ", "Z": "ZZ", "2RS": "2RS", "2RS1": "2RS", "LLU": "2RS", "DDU": "2RS", "2RSH": "2RS", "RS": "2RS",
              "LLB": "2RS", "OPEN": "OPEN"}
X = r"\s*[xX×*]\s*"
NUM = r"(\d+(?:\.\d+)?)"


def _bore_from_code(code: str) -> float | None:
    special = {"00": 10, "01": 12, "02": 15, "03": 17}
    if code in special:
        return float(special[code])
    return float(int(code) * 5) if code.isdigit() and 4 <= int(code) <= 96 else None


def _p_brg(text: str) -> dict:
    m = re.search(r"(?<![\dA-Za-z])(6[023])(\d{2})(?:\s*[-/]?\s*(2RS1|2RSH|2RS|LLU|LLB|DDU|ZZ|2Z|RS|Z))?(?![\d])", text, re.I)
    if not m:
        return {}
    d = _bore_from_code(m.group(2))
    if d is None:
        return {}
    out = {"series": m.group(1), "d": d}
    out["seal"] = SEAL_ALIAS.get((m.group(3) or "OPEN").upper(), "OPEN")
    return out


def _p_screw(text: str) -> dict:
    m = re.search(r"\b(M\d{1,2})" + X + NUM + r"(?:\s*[-\s]\s*(8\.8|10\.9|12\.9))?", text, re.I)
    if not m:
        return {}
    out = {"size": m.group(1).upper(), "L": float(m.group(2))}
    g = m.group(3) or (re.search(r"\b(8\.8|10\.9|12\.9)\b", text) or [None, None])[1]
    if g:
        out["grade"] = g
    return out


def _p_oseal(text: str) -> dict:
    m = re.search(r"\b(TCV|TC|SC)?\s*-?\s*" + NUM + X + NUM + X + NUM, text, re.I)
    if not m:
        return {}
    out = {"d": float(m.group(2)), "D": float(m.group(3)), "b": float(m.group(4))}
    if m.group(1):
        out["type"] = m.group(1).upper()
    lip = re.search(r"\b(NBR|ACM|VMQ|FKM)\b", text, re.I)
    if lip:
        out["lip"] = lip.group(1).upper()
    return out


def _p_oring(text: str) -> dict:
    m = re.search(r"(?<![A-Za-z0-9])([PG]\d{1,3}A?)(?![\d])", text.upper())
    if not m or m.group(1) not in T.ORINGS:
        return {}
    out = {"size": m.group(1)}
    mat = re.search(r"\b(NBR|FKM|VMQ|EPDM)\b", text, re.I)
    if mat:
        out["material"] = mat.group(1).upper()
    hs = re.search(r"(?:Hs|硬度)\s*(70|90)", text, re.I)
    if hs:
        out["hardness"] = hs.group(1)
    return out


def _p_3d(keys):
    def p(text: str) -> dict:
        m = re.search(NUM + X + NUM + X + NUM, text)
        return {k: float(v) for k, v in zip(keys, m.groups())} if m else {}
    return p


def _p_pin(text: str) -> dict:
    m = re.search(r"(?<![\d.])" + NUM + X + NUM, text)
    if not m:
        return {}
    out = {"d": float(m.group(1)), "L": float(m.group(2))}
    t = re.search(r"\b(m6|h7)\b", text, re.I)
    if t:
        out["tol"] = t.group(1).lower()
    return out


def _p_locknut(text: str) -> dict:
    m = re.search(r"\b(M\d{2,3})" + X + NUM, text, re.I)
    return {"thread": f"{m.group(1).upper()}x{fmt(float(m.group(2)))}"} if m else {}


PARSERS = {"BRG": _p_brg, "SCREW": _p_screw, "OSEAL": _p_oseal, "ORING": _p_oring, "KEY": _p_3d(("b", "h", "L")),
           "XRB": _p_3d(("d", "D", "B")), "PIN": _p_pin, "LOCKNUT": _p_locknut, "SPRING": _p_3d(("wire", "OD", "free_len"))}


def parse(pc: PartClass, text: str) -> dict:
    """從品名、型號文字解析規格：先用分類自訂的解析樣式，再用內建解析；能對到唯一一列標準尺寸時補齊其他尺寸。"""
    fields = {f["key"]: f for f in pc.spec_fields or []}
    out: dict = {}
    for pat in pc.parse_patterns or []:
        try:
            m = re.search(pat, text, re.I)
        except re.error:
            continue
        if m:
            for k, v in m.groupdict().items():
                if v not in (None, "") and k in fields and k not in out:
                    out[k] = v
    parser = PARSERS.get(pc.code or "")
    if parser:
        for k, v in parser(text).items():
            if k in fields and k not in out:
                out[k] = v
    clean = {}
    for k, v in out.items():
        f = fields[k]
        if f["type"] == "number":
            try:
                clean[k] = float(v)
            except (TypeError, ValueError):
                continue
        elif f["type"] == "select":
            match = next((o for o in f["options"] if o.upper() == str(v).upper()), None)
            if match is not None:
                clean[k] = match
        else:
            clean[k] = str(v).strip()
    rows = (pc.series or {}).get("rows") or []
    if rows and clean:
        hits = [r for r in rows if all(k not in clean or _same(clean[k], v) for k, v in r.items())
                and any(k in clean for k in r)]
        if len(hits) == 1:
            for k, v in hits[0].items():
                if k in fields:
                    clean.setdefault(k, v)
    return clean


def guess_class(classes: list[PartClass], text: str) -> PartClass | None:
    """依品名關鍵字與能否解析出規格猜分類。"""
    low = text.lower()
    best, score = None, 0
    for pc in classes:
        kws = [k.strip().lower() for k in (pc.keywords or "").split(",") if k.strip()]
        hit = max((len(k) for k in kws if k in low), default=0)
        if not hit:
            continue
        s = hit * 10 + len(parse(pc, text))
        if s > score:
            best, score = pc, s
    return best


# ---------------------------------------------------------------- 既有料件清理


def _part_text(p: PurchasedPart) -> str:
    return " ".join(x for x in (p.name, p.model_no) if x)


def _suggest(p: PurchasedPart, classes: list[PartClass]) -> dict | None:
    pc = p.part_class
    guessed = None
    if pc is None:
        guessed = guess_class(classes, _part_text(p))
        if guessed is None:
            return None
    target = pc or guessed
    fields = {f["key"]: f for f in target.spec_fields or []}
    now = dict(p.specs or {}) if pc is not None else {}
    parsed = parse(target, _part_text(p))
    changes, conflicts = [], []
    specs = dict(now)
    for k, v in parsed.items():
        old = now.get(k)
        if old in (None, ""):
            specs[k] = v
            changes.append({"key": k, "label": fields[k]["label"], "old": None, "new": v})
        elif not _same(old, v):
            conflicts.append({"key": k, "label": fields[k]["label"], "spec": old, "text": v})
    res = check(target, specs, p.name, p.model_no)
    name_s = res["name"] if res["name"] and res["name"] != p.name else ""
    model_s = res["model"] if res["model"] and res["model"] != (p.model_no or "") else ""
    std_after = "unchecked" if not res["checked"] else ("standard" if res["standard"] else "nonstandard")
    if not (guessed or changes or conflicts or name_s or model_s or std_after != p.std_status):
        return None
    problems = []
    if guessed:
        problems.append("沒有分類")
    if changes:
        problems.append("規格欄空白")
    if conflicts:
        problems.append("規格與品名或型號不一致")
    if name_s or model_s:
        problems.append("品名或型號不符命名規則")
    if std_after != p.std_status:
        problems.append("標準狀態需更新")
    return {
        "part_id": p.id, "part_number": p.part_number, "name": p.name, "model_no": p.model_no or "",
        "class_now": {"id": pc.id, "name": pc.name} if pc else None,
        "class_suggest": {"id": guessed.id, "name": guessed.name} if guessed else None,
        "specs_now": now, "specs_suggest": specs, "changes": changes, "conflicts": conflicts,
        "name_suggest": name_s, "model_suggest": model_s, "std_now": p.std_status, "std_after": std_after,
        "issues": [i["msg"] for i in res["issues"]], "problems": problems,
    }


def cleanup(db: Session, part_class_id: int | None = None, problem: str = "") -> list[dict]:
    classes = list(db.scalars(select(PartClass).order_by(PartClass.id)))
    stmt = select(PurchasedPart).options(selectinload(PurchasedPart.part_class)).order_by(PurchasedPart.part_number)
    if part_class_id:
        stmt = stmt.where(PurchasedPart.part_class_id == part_class_id)
    out = []
    for p in db.scalars(stmt):
        s = _suggest(p, classes)
        if s and (not problem or problem in s["problems"]):
            out.append(s)
    return out


def apply_cleanup(db: Session, user: User, items_in: list[dict]) -> dict:
    from app.services import items as item_svc
    from app.services import parts as part_svc

    classes = list(db.scalars(select(PartClass).order_by(PartClass.id)))
    done = []
    for it in items_in or []:
        p = db.get(PurchasedPart, it.get("part_id"))
        if p is None:
            fail(404, f"找不到外購件 {it.get('part_id')}")
        s = _suggest(p, classes)
        if s is None:
            continue
        cls = p.part_class or db.get(PartClass, s["class_suggest"]["id"])
        before = {"part_class_id": p.part_class_id, "specs": dict(p.specs or {}), "name": p.name, "model_no": p.model_no}
        p.part_class_id = cls.id
        p.part_class = cls
        p.specs = part_svc.validate_specs(cls, s["specs_suggest"])
        if it.get("rename", True):
            if s["name_suggest"]:
                p.name = s["name_suggest"]
            if s["model_suggest"]:
                p.model_no = s["model_suggest"]
        res = check(cls, p.specs)
        if not res["checked"]:
            p.std_status, p.std_reason = "unchecked", ""
        elif res["standard"]:
            p.std_status, p.std_reason = "standard", ""
        else:
            p.std_status = "nonstandard"
            p.std_reason = p.std_reason or "（規格清理）" + "；".join(i["msg"] for i in res["issues"])
        changed = before["name"] != p.name or before["model_no"] != p.model_no or before["specs"] != p.specs \
            or before["part_class_id"] != p.part_class_id
        audit.log(db, user, "std_cleanup", "part", p.id, part_number=p.part_number, std_status=p.std_status,
                  renamed=before["name"] != p.name or before["model_no"] != p.model_no)
        if changed and p.status == PartStatus.active:
            db.flush()
            item_svc.on_part_saved(db, p, p.status)
        done.append(p.part_number)
    db.flush()
    return {"updated": len(done), "part_numbers": done}


# ---------------------------------------------------------------- 統計


def stats(db: Session) -> dict:
    classes = {c.id: c for c in db.scalars(select(PartClass))}
    rows: dict = {}
    reasons = []
    total = {"standard": 0, "nonstandard": 0, "unchecked": 0}
    for p in db.scalars(select(PurchasedPart).where(PurchasedPart.status == PartStatus.active).order_by(PurchasedPart.part_number)):
        cid = p.part_class_id or 0
        r = rows.setdefault(cid, {"class_id": cid or None, "class_name": classes[cid].name if cid in classes else "（未分類）",
                                  "has_std": has_std(classes.get(cid)), "standard": 0, "nonstandard": 0, "unchecked": 0, "total": 0})
        st = p.std_status if p.std_status in total else "unchecked"
        r[st] += 1
        r["total"] += 1
        total[st] += 1
        if st == "nonstandard":
            reasons.append({"part_id": p.id, "part_number": p.part_number, "name": p.name, "class_name": r["class_name"],
                            "reason": p.std_reason})
    for r in rows.values():
        checked = r["standard"] + r["nonstandard"]
        r["rate"] = round(r["standard"] / checked * 100, 1) if checked else None
    checked = total["standard"] + total["nonstandard"]
    return {"total": {**total, "all": sum(total.values()), "rate": round(total["standard"] / checked * 100, 1) if checked else None},
            "classes": sorted(rows.values(), key=lambda r: (-r["total"], r["class_name"])), "nonstandard": reasons}


# ---------------------------------------------------------------- 機構計算帶出料號

ALIASES = {
    "Cr": ("Cr", "C", "動額定負荷", "基本動額定負荷"), "C0r": ("C0r", "C0", "靜額定負荷", "基本靜額定負荷"),
    "d": ("d", "內徑", "軸徑", "bore"), "D": ("D", "外徑", "OD"), "B": ("B", "寬", "寬度"), "W": ("W", "寬度", "寬", "B"),
    "b": ("b", "寬", "鍵寬"), "h": ("h", "鍵高", "高"), "L": ("L", "長度", "長"), "dp": ("dp", "pcd", "節圓直徑", "滾子節圓直徑"),
    "size": ("size", "螺紋", "號碼", "尺寸"), "grade": ("grade", "強度等級"), "hardness": ("hardness", "硬度"), "type": ("type", "型式"),
}
KN = {"Cr", "C0r"}
GRADE_RANK = {"4.8": 0, "8.8": 1, "10.9": 2, "12.9": 3}
TOOL_CLASS = {"bearing": "BRG", "main_bearing": "XRB", "roller_cam": "CAMR", "oil_seal": "OSEAL", "oring": "ORING", "key": "KEY",
              "bolt": "SCREW"}


def spec_val(p: PurchasedPart, name: str):
    """依別名找外購件規格：先比對欄位代號（大小寫須相同，d 與 D 不同），再比對標籤。"""
    specs = {k: v for k, v in (p.specs or {}).items() if v not in (None, "")}
    labels = {f["key"]: (f.get("label") or "").lower() for f in (p.part_class.spec_fields if p.part_class else [])}
    aliases = ALIASES.get(name, (name,))
    key = next((k for k in specs if k in aliases), None)
    if key is None:
        low = {a.lower() for a in aliases if len(a) > 1}
        key = next((k for k in specs if labels.get(k) in low), None)
    if key is None:
        return None
    v = specs[key]
    if name in KN:
        from app.services.mech_calc import _parse_kn

        return _parse_kn(v)
    if name in ("size", "grade", "hardness", "type"):
        return str(v).strip()
    try:
        return float(v)
    except (TypeError, ValueError):
        m = re.search(r"\d+(?:\.\d+)?", str(v))
        return float(m.group()) if m else None


def _check_val(run: CalcRun, name_part: str):
    return next((c for c in run.checks or [] if name_part in c["name"]), None)


def _out(run: CalcRun, key: str):
    return next((o.get("value") for o in run.outputs or [] if o.get("key") == key), None)


def criteria(run: CalcRun) -> list[dict] | None:
    """依計算結果產生找料條件：[{key, label, op: ">=", "=", "~", value, unit}]。不支援的工具回傳 None。"""
    x = run.inputs or {}
    t = run.tool
    if t == "bearing":
        p = _out(run, "p")
        if not p or not x.get("rpm") or not x.get("hours"):
            return []
        exp = 3 if x.get("type") == "ball" else 10 / 3
        a1 = T.RELIABILITY.get(str(x.get("reliability", "90")), 1.0)
        c_req = p * (float(x["hours"]) * 60 * float(x["rpm"]) / 1e6 / a1) ** (1 / exp) / 1000
        out = [{"key": "Cr", "label": "動額定負荷 Cr", "op": ">=", "value": round(c_req, 2), "unit": "kN"}]
        if run.part is not None and spec_val(run.part, "d"):
            out.append({"key": "d", "label": "內徑", "op": "=", "value": spec_val(run.part, "d"), "unit": "mm"})
        return out
    if t in ("main_bearing", "roller_cam"):
        ck, c0k = ("c", "c0") if t == "main_bearing" else ("roller_c", "roller_c0")
        life, st = _check_val(run, "壽命"), _check_val(run, "靜安全係數")
        out = []
        if x.get(ck) and life and life["value"] > 0:
            out.append({"key": "Cr", "label": "動額定負荷 Cr", "op": ">=", "unit": "kN",
                        "value": round(float(x[ck]) * (life["limit"] / life["value"]) ** 0.3, 2)})
        if x.get(c0k) and st and st["value"] > 0:
            out.append({"key": "C0r", "label": "靜額定負荷 C0r", "op": ">=", "unit": "kN",
                        "value": round(float(x[c0k]) * st["limit"] / st["value"], 2)})
        if t == "main_bearing" and x.get("dp"):
            out.append({"key": "dp", "label": "滾子節圓直徑", "op": "~", "value": float(x["dp"]), "unit": "mm"})
        if t == "roller_cam" and x.get("roller_d"):
            out.append({"key": "D", "label": "外徑", "op": "=", "value": float(x["roller_d"]), "unit": "mm"})
        return out
    if t == "oil_seal":
        out = [{"key": "d", "label": "軸徑", "op": "=", "value": float(x["d"]), "unit": "mm"}] if x.get("d") else []
        if x.get("bore"):
            out.append({"key": "D", "label": "外徑", "op": "=", "value": float(x["bore"]), "unit": "mm"})
        if x.get("width"):
            out.append({"key": "b", "label": "寬", "op": "=", "value": float(x["width"]), "unit": "mm"})
        if x.get("type"):
            out.append({"key": "type", "label": "型式", "op": "=", "value": x["type"], "unit": ""})
        return out
    if t == "oring":
        if not x.get("size") or x.get("size") == "custom":
            return []
        out = [{"key": "size", "label": "號碼", "op": "=", "value": x["size"], "unit": ""}]
        if x.get("hardness"):
            out.append({"key": "hardness", "label": "硬度", "op": "=", "value": str(x["hardness"]), "unit": ""})
        return out
    if t == "key":
        k = (run.source or {}).get("extra", {}).get("key") or {}
        if not k and x.get("d"):
            kk = T.key_for(float(x["d"]))
            k = {"b": kk[0], "h": kk[1]} if kk else {}
        if not k:
            return []
        out = [{"key": "b", "label": "鍵寬", "op": "=", "value": k["b"], "unit": "mm"},
               {"key": "h", "label": "鍵高", "op": "=", "value": k["h"], "unit": "mm"}]
        lmin = _out(run, "l_min")
        if lmin:
            out.append({"key": "L", "label": "長度", "op": ">=", "value": round(lmin, 1), "unit": "mm"})
        return out
    if t == "bolt":
        out = [{"key": "size", "label": "螺紋", "op": "=", "value": x.get("size"), "unit": ""}] if x.get("size") else []
        if x.get("grade"):
            out.append({"key": "grade", "label": "強度等級", "op": ">=", "value": x["grade"], "unit": ""})
        return out
    return None


def _meets(p: PurchasedPart, c: dict) -> bool:
    v = spec_val(p, c["key"])
    if v is None:
        return False
    if c["key"] == "grade":
        return GRADE_RANK.get(str(v), -1) >= GRADE_RANK.get(str(c["value"]), 99)
    if isinstance(c["value"], str):
        return str(v).upper() == c["value"].upper()
    if c["op"] == ">=":
        return float(v) >= float(c["value"]) - 1e-9
    if c["op"] == "~":
        return abs(float(v) - float(c["value"])) <= 0.15 * float(c["value"])
    return _same(v, c["value"])


def _rank(p: PurchasedPart) -> int:
    if p.preference == "restricted" or p.lifecycle in ("eol", "obsolete") or p.status == PartStatus.discontinued:
        return 2
    return 0 if p.preference == "preferred" else 1


def find_parts(db: Session, run: CalcRun) -> dict:
    crit = criteria(run)
    if crit is None:
        return {"supported": False, "criteria": [], "items": [], "prefill": None}
    items_out = []
    if crit:
        stmt = select(PurchasedPart).options(selectinload(PurchasedPart.part_class))
        code = TOOL_CLASS.get(run.tool)
        for p in db.scalars(stmt):
            if p.part_class is not None and p.part_class.code and code and p.part_class.code != code:
                continue
            if all(_meets(p, c) for c in crit):
                warn = []
                if p.preference == "restricted":
                    warn.append("限用" + (f"，建議改用 {p.alt_number}" if p.alt_number else ""))
                if p.lifecycle in ("eol", "obsolete") or p.status == PartStatus.discontinued:
                    warn.append("停產或即將停產")
                margin = None
                first = next((c for c in crit if c["op"] == ">=" and not isinstance(c["value"], str)), None)
                if first:
                    margin = round(float(spec_val(p, first["key"])) / float(first["value"]), 2) if float(first["value"]) else None
                items_out.append({"id": p.id, "part_number": p.part_number, "name": p.name, "model_no": p.model_no or "",
                                  "manufacturer": p.manufacturer or "", "class_name": p.part_class.name if p.part_class else "",
                                  "preference": p.preference, "std_status": p.std_status, "lifecycle": p.lifecycle,
                                  "warnings": warn, "margin": margin, "selected": run.part_id == p.id,
                                  "_rank": (_rank(p), margin if margin is not None else 0, p.part_number)})
        items_out.sort(key=lambda r: r.pop("_rank"))
    return {"supported": True, "criteria": crit, "items": items_out[:30], "prefill": prefill(db, run, crit)}


def prefill(db: Session, run: CalcRun, crit: list[dict]) -> dict | None:
    """沒有合適料號時，預填新外購件：分類、規格（等號條件）、樣板品名。"""
    code = TOOL_CLASS.get(run.tool)
    pc = db.scalar(select(PartClass).where(PartClass.code == code)) if code else None
    specs = {}
    fields = {f["key"]: f for f in (pc.spec_fields if pc else [])}
    for c in crit:
        if c["op"] == "=" and c["key"] in fields:
            specs[c["key"]] = c["value"]
    x = run.inputs or {}
    if pc is not None:
        if run.tool == "oil_seal" and x.get("lip") and "lip" in fields:
            specs["lip"] = x["lip"]
        if run.tool == "bolt" and x.get("grade") and "grade" in fields and x["grade"] in fields["grade"]["options"]:
            specs["grade"] = x["grade"]
        if run.tool == "key" and "L" in fields:
            lmin = next((c["value"] for c in crit if c["key"] == "L"), None)
            want = max(float(x.get("length") or 0), float(lmin or 0))
            vals = ((pc.series or {}).get("values") or {}).get("L") or KEY_L
            specs["L"] = next((v for v in vals if v >= want - 1e-9), want)
        if run.tool == "roller_cam" and x.get("roller_w") and "W" in fields:
            specs["W"] = float(x["roller_w"])
        if run.tool == "main_bearing" and x.get("dp") and "dp" in fields:
            specs["dp"] = float(x["dp"])
    nm = render_template(pc.name_template, specs)[0] if pc and pc.name_template else ""
    md = render_template(pc.model_template, specs)[0] if pc and pc.model_template else ""
    notes = [f"{c['label']} {c['op'].replace('~', '約')} {fmt(c['value'])} {c['unit']}".strip() for c in crit if c["op"] != "="]
    return {"part_class_id": pc.id if pc else None, "class_name": pc.name if pc else "", "class_code": code or "",
            "specs": {k: v for k, v in specs.items()}, "name": nm, "model_no": md,
            "notes": f"由機構計算 {run.number} 帶出" + (f"；需求：{'、'.join(notes)}" if notes else "")}


def use_part(db: Session, user: User, run: CalcRun, part: PurchasedPart) -> None:
    run.part_id = part.id
    run.part = part
    audit.log(db, user, "mech_calc_use_part", "calc_run", run.id, number=run.number, part_number=part.part_number)
    db.flush()

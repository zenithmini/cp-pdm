"""P83 控制器參數備份檔解析、範本檢查、版本比對（純函式，不碰資料庫）。

支援四家控制器的文字備份檔：
- FANUC：CNC-PARA.TXT（`N01020A1P88A2P89`、`N00000Q1P2`）；螺距補償資料 `N1xxxx`（PITCH.TXT 或同一檔），
  依參數 3620～3624 轉成每軸逐點補償；反向間隙取 1851。
- Siemens 840D：機床資料 .ARC／.INI 文字（`$MA_xxx[0,AX1]=v`、`$MN_`、`$MC_`、`$SN_`）；
  補償取 `$AA_ENC_COMP[0,n,AXk]` 與 `_STEP`／`_MIN`；反向間隙取 `$MA_BACKLASH`。
- Heidenhain：舊式 MP（`MP1010.0: +3000`）、TNC640 config（`key:value`）；補償表 .COM／.CMP（編號、位置、補償量）；反向間隙取 MP710。
- 三菱 M80／M800：`#參數號 [名稱] 值` 或 `#參數號 [名稱] X 值 Y 值`；螺距補償依 #4000 起的設定組與 #5001 起的補償量；反向間隙取 #2011。

讀不懂的行不擋存檔，收在 warnings 讓使用者看。
"""

from __future__ import annotations

import io
import math
import re

CONTROLLERS = {"fanuc": "FANUC", "siemens": "Siemens 840D", "heidenhain": "Heidenhain", "mitsubishi": "三菱 M80／M800"}
COMP_KINDS = {"pitch": "螺距誤差補償", "backlash": "反向間隙補償"}
MAX_WARN = 50
MAX_PARAMS = 20000
MAX_POINTS = 2000


class ParseError(ValueError):
    pass


def num(v) -> float | None:
    """字串轉數字；FANUC 位元型（P00000010）照十進位讀不影響比對，因為比對時兩邊用同一規則。"""
    if v is None:
        return None
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(v) else None
    s = str(v).strip().replace(",", "")
    if not s:
        return None
    try:
        f = float(s)
    except ValueError:
        return None
    return f if math.isfinite(f) else None


def _put(params: dict, no: str, axis: str, value: str) -> None:
    params[(str(no).strip(), str(axis or "").strip())] = str(value).strip()[:200]


def _result(params: dict, comp: list, warnings: list) -> dict:
    if len(params) > MAX_PARAMS:
        raise ParseError(f"參數超過 {MAX_PARAMS} 項，請確認檔案")
    out = [{"no": k[0], "axis": k[1], "value": v} for k, v in params.items()]
    return {"params": out, "comp": normalize_comp(comp), "warnings": warnings[:MAX_WARN] + (
        [f"另有 {len(warnings) - MAX_WARN} 行無法解析"] if len(warnings) > MAX_WARN else [])}


def _warn(warnings: list, lineno: int, line: str) -> None:
    warnings.append(f"第 {lineno} 行無法解析：{line.strip()[:60]}")


def _skip(line: str) -> bool:
    s = line.strip()
    return not s or s in ("%",) or s.startswith(("(", ";", "//", "'"))


# ---------------------------------------------------------------- FANUC

_FANUC = re.compile(r"^N(\d{1,6})(?:Q\d)?(.*)$")
_FANUC_AX = re.compile(r"([AL])(\d+)P([-+]?[\d.]+)")
_FANUC_P = re.compile(r"^P([-+]?[\d.]+)$")


def parse_fanuc(text: str) -> dict:
    params: dict = {}
    pitch: dict[int, float] = {}
    warnings: list[str] = []
    for i, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip().replace(" ", "")
        if _skip(line):
            continue
        m = _FANUC.match(line)
        if not m:
            _warn(warnings, i, raw)
            continue
        no, rest = int(m.group(1)), m.group(2)
        pm = _FANUC_P.match(rest)
        if no >= 10000:  # 螺距誤差補償資料
            if pm:
                pitch[no - 10000] = num(pm.group(1)) or 0.0
            else:
                _warn(warnings, i, raw)
            continue
        if pm:
            _put(params, f"{no:04d}", "", pm.group(1))
            continue
        pairs = _FANUC_AX.findall(rest)
        if not pairs or "".join(f"{a}{n}P{v}" for a, n, v in pairs) != rest:
            _warn(warnings, i, raw)
            continue
        for kind, idx, val in pairs:
            _put(params, f"{no:04d}", f"{'L' if kind == 'L' else ''}{idx}", val)
    comp: list[dict] = []
    if pitch:
        comp += _fanuc_pitch(params, pitch, warnings)
    for (no, axis), v in params.items():
        if no == "1851" and axis:
            comp.append({"axis": axis, "kind": "backlash", "unit": "檢出單位", "points": [{"pos": 0, "value": num(v) or 0}]})
    return _result(params, comp, warnings)


def _fanuc_pitch(params: dict, pitch: dict[int, float], warnings: list) -> list[dict]:
    axes = sorted({a for (no, a) in params if no == "3620" and a}, key=lambda x: (len(x), x))
    out = []
    used: set[int] = set()
    for a in axes:
        ref = num(params.get(("3620", a)))
        lo = num(params.get(("3621", a)))
        hi = num(params.get(("3622", a)))
        step = num(params.get(("3624", a)))
        if ref is None or lo is None or hi is None or not step:
            warnings.append(f"第 {a} 軸缺少 3620～3624 參數，無法換算螺距補償位置")
            continue
        pts = []
        for n in range(int(lo), int(hi) + 1):
            if n in pitch:
                pts.append({"pos": round((n - ref) * step, 6), "value": pitch[n]})
                used.add(n)
        if pts:
            out.append({"axis": a, "kind": "pitch", "ref_pos": 0, "interval": step, "unit": "檢出單位", "points": pts})
    rest = sorted(set(pitch) - used)
    if rest:
        if not axes:
            warnings.append("沒有 3620～3624 參數，螺距補償依補償點編號列出")
        out.append({"axis": "?", "kind": "pitch", "ref_pos": 0, "interval": 1, "unit": "檢出單位",
                    "points": [{"pos": n, "value": pitch[n]} for n in rest]})
    return out


# ---------------------------------------------------------------- Siemens 840D

_SIE = re.compile(r"^(?:N\d+\s+)?\$(M[ANCD]|S[NCA]|AA|AN|MM)_([A-Z0-9_]+)(?:\[([^\]]*)\])?\s*=\s*(.+?)\s*(?:;.*)?$", re.I)
_AX = re.compile(r"^(AX\d+|[XYZABCUVW]\d?)$", re.I)


def parse_siemens(text: str) -> dict:
    params: dict = {}
    warnings: list[str] = []
    enc: dict[str, dict[int, float]] = {}
    enc_cfg: dict[tuple[str, str], float] = {}
    for i, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if _skip(line) or line.upper().startswith(("CHANDATA", "M17", "M30", "[", "%")):
            continue
        m = _SIE.match(line)
        if not m:
            _warn(warnings, i, raw)
            continue
        area, name, idx, val = m.group(1).upper(), m.group(2).upper(), m.group(3), m.group(4).strip().strip('"')
        parts = [p.strip() for p in idx.split(",")] if idx else []
        axis = ""
        if parts and _AX.match(parts[-1]):
            axis = parts.pop().upper()
        if area == "AA" and name == "ENC_COMP" and len(parts) >= 2:
            n = int(num(parts[1]) or 0)
            enc.setdefault(axis or "?", {})[n] = num(val) or 0.0
            continue
        if area == "AA" and name in ("ENC_COMP_STEP", "ENC_COMP_MIN", "ENC_COMP_MAX"):
            enc_cfg[(axis or "?", name)] = num(val) or 0.0
        no = f"{area}_{name}" + (f"[{','.join(parts)}]" if parts else "")
        _put(params, no, axis, val)
    comp = []
    for axis, pts in enc.items():
        step = enc_cfg.get((axis, "ENC_COMP_STEP")) or 1.0
        start = enc_cfg.get((axis, "ENC_COMP_MIN")) or 0.0
        comp.append({"axis": axis, "kind": "pitch", "ref_pos": start, "interval": step, "unit": "mm",
                     "points": [{"pos": round(start + n * step, 6), "value": v} for n, v in sorted(pts.items())]})
    for (no, axis), v in params.items():
        if no.startswith("MA_BACKLASH") and axis:
            comp.append({"axis": axis, "kind": "backlash", "unit": "mm", "points": [{"pos": 0, "value": num(v) or 0}]})
    return _result(params, comp, warnings)


# ---------------------------------------------------------------- Heidenhain

_MP = re.compile(r"^MP(\d+)(?:\.(\d+))?\s*:\s*(\S+)", re.I)
_CFG = re.compile(r"^\s*([A-Za-z][\w]*)\s*:\s*(.+?)\s*,?\s*$")
_BLOCK = re.compile(r"^\s*([A-Za-z][\w]*)\s*\(?\s*(?:\(|$)")
_COM_BEGIN = re.compile(r"^BEGIN\s+(\S+?)\.(COM|CMP)", re.I)


def parse_heidenhain(text: str) -> dict:
    params: dict = {}
    warnings: list[str] = []
    comp: list[dict] = []
    lines = text.splitlines()
    first = next((ln.strip() for ln in lines if ln.strip()), "")
    cm = _COM_BEGIN.match(first)
    if cm:  # 補償表 .COM／.CMP
        axis = cm.group(1).upper()
        pts = []
        for i, raw in enumerate(lines[1:], start=2):
            s = raw.strip()
            if not s or s.upper().startswith(("NR", "[END]", "END")):
                continue
            nums = [num(x) for x in s.split()]
            vals = [x for x in nums if x is not None]
            if len(vals) >= 2:
                pts.append({"pos": vals[-2], "value": vals[-1]})
            else:
                _warn(warnings, i, raw)
        comp.append({"axis": axis, "kind": "pitch", "ref_pos": 0, "interval": None, "unit": "mm", "points": pts})
        return _result(params, comp, warnings)
    stack: list[str] = []
    for i, raw in enumerate(lines, start=1):
        line = raw.strip()
        if _skip(line) or line.upper().startswith(("BEGIN", "END", "[END]")):
            continue
        m = _MP.match(line)
        if m:
            _put(params, f"MP{m.group(1)}", m.group(2) or "", m.group(3).lstrip("+"))
            continue
        if line in (")", "),", "},", "}"):
            if stack:
                stack.pop()
            continue
        c = _CFG.match(line)
        if c and not line.endswith("("):
            val = c.group(2).strip().strip('"')
            if val.endswith("(") or val.endswith("{"):
                stack.append(c.group(1))
                continue
            _put(params, ".".join(stack + [c.group(1)]), "", val)
            continue
        b = re.match(r"^([A-Za-z][\w]*)\s*[({]\s*$", line)
        if b:
            stack.append(b.group(1))
            continue
        _warn(warnings, i, raw)
    for (no, axis), v in params.items():
        if no == "MP710" and axis:
            comp.append({"axis": axis, "kind": "backlash", "unit": "mm", "points": [{"pos": 0, "value": num(v) or 0}]})
    return _result(params, comp, warnings)


# ---------------------------------------------------------------- 三菱 M80／M800

_MIT = re.compile(r"^#\s*(\d{1,5})\s+(.*)$")
_MIT_AX = re.compile(r"^[XYZABCUVW]\d?$")


def parse_mitsubishi(text: str) -> dict:
    params: dict = {}
    warnings: list[str] = []
    for i, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if _skip(line):
            continue
        m = _MIT.match(line)
        if not m:
            _warn(warnings, i, raw)
            continue
        no, toks = m.group(1), m.group(2).split()
        if len(toks) >= 2 and not _MIT_AX.match(toks[0]) and num(toks[0]) is None:
            toks = toks[1:]  # 去掉參數名稱
        if len(toks) >= 2 and len(toks) % 2 == 0 and all(_MIT_AX.match(t) for t in toks[0::2]):
            for a, v in zip(toks[0::2], toks[1::2]):
                _put(params, no, a, v)
        elif toks:
            _put(params, no, "", " ".join(toks))
        else:
            _warn(warnings, i, raw)
    comp = []
    # 補償量 #5001 起，補償點編號 n 對應 #(5000+n)
    data = {int(no) - 5000: num(v) for (no, a), v in params.items() if not a and no.isdigit() and 5001 <= int(no) <= 9999}
    used: set[int] = set()
    for k in range(10):
        base = 4000 + k * 10
        axis = params.get((str(base + 1), ""))
        ref, lo, hi, step = (num(params.get((str(base + d), ""))) for d in (3, 4, 5, 7))
        if not axis or None in (ref, lo, hi) or not step:
            continue
        pts = []
        for n in range(int(lo), int(hi) + 1):
            if n in data and data[n] is not None:
                pts.append({"pos": round((n - ref) * step, 6), "value": data[n]})
                used.add(n)
        if pts:
            comp.append({"axis": axis, "kind": "pitch", "ref_pos": 0, "interval": step, "unit": "設定單位", "points": pts})
    rest = sorted(n for n in data if n not in used and data[n] is not None)
    if rest:
        warnings.append("有螺距補償資料沒有對應的 #4000 設定組，依補償點編號列出")
        comp.append({"axis": "?", "kind": "pitch", "ref_pos": 0, "interval": 1, "unit": "設定單位",
                     "points": [{"pos": n, "value": data[n]} for n in rest]})
    for (no, axis), v in params.items():
        if no == "2011" and axis:
            comp.append({"axis": axis, "kind": "backlash", "unit": "設定單位", "points": [{"pos": 0, "value": num(v) or 0}]})
    return _result(params, comp, warnings)


PARSERS = {"fanuc": parse_fanuc, "siemens": parse_siemens, "heidenhain": parse_heidenhain, "mitsubishi": parse_mitsubishi}


def decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp950", "shift_jis", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", "replace")


def parse(controller: str, data: bytes | str) -> dict:
    if controller not in PARSERS:
        raise ParseError("控制器要是 FANUC、Siemens 840D、Heidenhain 或三菱")
    text = decode(data) if isinstance(data, bytes) else data
    if "\x00" in text[:2000]:
        raise ParseError("看起來是二進位檔，請上傳控制器輸出的文字備份檔")
    out = PARSERS[controller](text)
    if not out["params"] and not out["comp"]:
        raise ParseError(f"檔案裡讀不到 {CONTROLLERS[controller]} 參數或補償資料，請確認控制器種類與檔案")
    return out


# ---------------------------------------------------------------- 整理、檢查、比對


def normalize_params(items) -> list[dict]:
    if not isinstance(items, list):
        raise ParseError("參數要是清單")
    seen: dict = {}
    for x in items:
        if not isinstance(x, dict):
            raise ParseError("參數格式錯誤")
        no = str(x.get("no") or "").strip()[:80]
        if not no:
            continue
        seen[(no, str(x.get("axis") or "").strip()[:16])] = str(x.get("value") if x.get("value") is not None else "").strip()[:200]
    if len(seen) > MAX_PARAMS:
        raise ParseError(f"參數最多 {MAX_PARAMS} 項")
    return [{"no": k[0], "axis": k[1], "value": v} for k, v in seen.items()]


def normalize_comp(items) -> list[dict]:
    if not isinstance(items, list):
        raise ParseError("補償表要是清單")
    out = []
    for c in items:
        if not isinstance(c, dict):
            raise ParseError("補償表格式錯誤")
        kind = c.get("kind") or "pitch"
        if kind not in COMP_KINDS:
            raise ParseError("補償種類要是螺距誤差或反向間隙")
        axis = str(c.get("axis") or "").strip()[:16]
        if not axis:
            raise ParseError("補償表要填軸")
        pts = []
        for p in c.get("points") or []:
            pos, val = num(p.get("pos")) if isinstance(p, dict) else None, num(p.get("value")) if isinstance(p, dict) else None
            if pos is None or val is None:
                raise ParseError(f"{axis} 軸補償點的位置與補償量要是數字")
            pts.append({"pos": pos, "value": val})
        if len(pts) > MAX_POINTS:
            raise ParseError(f"每軸補償點最多 {MAX_POINTS} 點")
        pts.sort(key=lambda p: p["pos"])
        out.append({"axis": axis, "kind": kind, "ref_pos": num(c.get("ref_pos")), "interval": num(c.get("interval")),
                    "unit": str(c.get("unit") or "")[:16], "points": pts})
    keys = [(c["axis"], c["kind"]) for c in out]
    if len(keys) != len(set(keys)):
        raise ParseError("同一軸同一種補償只能有一份")
    return out


def comp_stats(c: dict) -> dict:
    vals = [p["value"] for p in c["points"]]
    return {"count": len(vals), "min": min(vals) if vals else None, "max": max(vals) if vals else None,
            "span": round(max(vals) - min(vals), 6) if vals else None}


STATUS = {"ok": "符合", "out_of_range": "超出範圍", "differ": "與標準值不同", "missing": "機台沒有這個參數"}


def _same(a: str, b: str) -> bool:
    na, nb = num(a), num(b)
    if na is not None and nb is not None:
        return abs(na - nb) <= 1e-9 * max(1.0, abs(na), abs(nb))
    return (a or "").strip().upper() == (b or "").strip().upper()


def check(params: list[dict], items: list) -> list[dict]:
    """依範本逐項檢查。items 可為 ParamTemplateItem 或 dict（param_no、axis、value、min_value、max_value、critical）。"""
    pm: dict[tuple[str, str], str] = {(p["no"], p["axis"]): p["value"] for p in params}
    by_no: dict[str, list[tuple[str, str]]] = {}
    for no, ax in pm:
        by_no.setdefault(no, []).append((ax, pm[(no, ax)]))
    rows = []
    for it in items:
        g = it.get if isinstance(it, dict) else lambda k, _it=it: getattr(_it, k)
        no, axis = g("param_no"), g("axis") or ""
        if (no, axis) in pm:
            targets = [(axis, pm[(no, axis)])]
        elif not axis and by_no.get(no):
            targets = by_no[no]
        else:
            targets = [(axis, None)]
        lo, hi, std = g("min_value"), g("max_value"), g("value") or ""
        for ax, val in targets:
            if val is None:
                st = "missing"
            elif lo is not None or hi is not None:
                v = num(val)
                st = "ok" if v is not None and (lo is None or v >= lo - 1e-12) and (hi is None or v <= hi + 1e-12) else "out_of_range"
            elif std != "":
                st = "ok" if _same(val, std) else "differ"
            else:
                st = "ok"
            rows.append({"no": no, "axis": ax, "name": g("name") or "", "standard": std, "min": lo, "max": hi, "unit": g("unit") or "",
                         "critical": bool(g("critical")), "value": val, "status": st, "status_label": STATUS[st]})
    return rows


def diff(a: dict, b: dict) -> dict:
    """a 舊版、b 新版：參數新增／移除／變更，補償逐點差異。"""
    pa = {(p["no"], p["axis"]): p["value"] for p in a.get("params") or []}
    pb = {(p["no"], p["axis"]): p["value"] for p in b.get("params") or []}
    rows = []
    for k in sorted(set(pa) | set(pb), key=lambda k: (k[0].zfill(8) if k[0].isdigit() else k[0], k[1])):
        x, y = pa.get(k), pb.get(k)
        if x is None:
            rows.append({"no": k[0], "axis": k[1], "old": None, "new": y, "change": "added"})
        elif y is None:
            rows.append({"no": k[0], "axis": k[1], "old": x, "new": None, "change": "removed"})
        elif not _same(x, y):
            d = (num(y) - num(x)) if num(x) is not None and num(y) is not None else None
            rows.append({"no": k[0], "axis": k[1], "old": x, "new": y, "change": "changed", "delta": round(d, 9) if d is not None else None})
    ca = {(c["axis"], c["kind"]): c for c in a.get("comp") or []}
    cb = {(c["axis"], c["kind"]): c for c in b.get("comp") or []}
    comps = []
    for k in sorted(set(ca) | set(cb)):
        old, new = ca.get(k), cb.get(k)
        om = {p["pos"]: p["value"] for p in (old or {}).get("points", [])}
        nm = {p["pos"]: p["value"] for p in (new or {}).get("points", [])}
        pts = []
        for pos in sorted(set(om) | set(nm)):
            o, n = om.get(pos), nm.get(pos)
            pts.append({"pos": pos, "old": o, "new": n, "delta": round(n - o, 9) if o is not None and n is not None else None})
        deltas = [abs(p["delta"]) for p in pts if p["delta"] is not None]
        changed = sum(1 for p in pts if p["delta"] is None or abs(p["delta"]) > 1e-12)
        comps.append({"axis": k[0], "kind": k[1], "kind_label": COMP_KINDS[k[1]], "unit": (new or old)["unit"], "points": pts,
                      "changed": changed, "max_delta": max(deltas) if deltas else None,
                      "old_stats": comp_stats(old) if old else None, "new_stats": comp_stats(new) if new else None})
    return {"params": rows, "comp": comps,
            "summary": {"added": sum(1 for r in rows if r["change"] == "added"), "removed": sum(1 for r in rows if r["change"] == "removed"),
                        "changed": sum(1 for r in rows if r["change"] == "changed"),
                        "comp_changed": sum(1 for c in comps if c["changed"])}}


# ---------------------------------------------------------------- Excel


def _cell(v) -> str:
    return "" if v is None else str(v).strip()


def read_excel(data: bytes) -> dict:
    """讀「參數」與「補償」兩個工作表（名稱或欄名對得上即可）。

    參數欄：參數號、軸、值、名稱、下限、上限、單位、重要；補償欄：軸、種類、位置、補償量、單位。
    """
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as e:  # noqa: BLE001
        raise ParseError("讀不到 Excel 檔，請確認是 .xlsx") from e
    params, items, comp, warnings = [], [], {}, []
    for ws in wb.worksheets:
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            continue
        head = [_cell(h) for h in rows[0]]
        col = {h: i for i, h in enumerate(head) if h}

        def get(r, *names):
            for n in names:
                if n in col and col[n] < len(r):
                    return r[col[n]]
            return None

        if "參數號" in col:
            for i, r in enumerate(rows[1:], start=2):
                no = _cell(get(r, "參數號"))
                if not no:
                    continue
                axis, val = _cell(get(r, "軸")), _cell(get(r, "值", "標準值"))
                params.append({"no": no, "axis": axis, "value": val})
                crit = _cell(get(r, "重要")).upper() in ("Y", "V", "是", "TRUE", "1", "★", "✓")
                items.append({"param_no": no, "axis": axis, "value": val, "name": _cell(get(r, "名稱")), "unit": _cell(get(r, "單位")),
                              "min_value": num(get(r, "下限")), "max_value": num(get(r, "上限")), "critical": crit})
        elif "位置" in col and ("補償量" in col or "補償" in col):
            for i, r in enumerate(rows[1:], start=2):
                axis = _cell(get(r, "軸"))
                pos, val = num(get(r, "位置")), num(get(r, "補償量", "補償"))
                if not axis and pos is None:
                    continue
                if not axis or pos is None or val is None:
                    warnings.append(f"{ws.title} 第 {i} 列缺軸、位置或補償量")
                    continue
                k = _cell(get(r, "種類"))
                kind = "backlash" if k in ("backlash", "反向間隙", "反向間隙補償", "背隙") else "pitch"
                c = comp.setdefault((axis, kind), {"axis": axis, "kind": kind, "unit": _cell(get(r, "單位")), "points": []})
                c["points"].append({"pos": pos, "value": val})
    if not params and not comp:
        raise ParseError("Excel 裡找不到「參數號」或「軸／位置／補償量」欄")
    return {"params": normalize_params(params), "items": items, "comp": normalize_comp(list(comp.values())), "warnings": warnings}

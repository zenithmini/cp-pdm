"""核對 AI 回答裡的數字與型號（P107）：在參考資料與問題裡找不到的就標出來，不呼叫 AI、不改回答。

- 數值加單位、公差、有小數的數字、硬度等：數值與單位都要對得上；資料是表格、單位寫在表頭時，數值單獨出現也算
- 型號、標準編號、配合代號：統一全形、空白與連字號後要完全相同，尾碼不同視為不同
- 換算或計算得到的數字也會標出來，由人判斷
- 資料裡的日期不算數值的出處
"""

from __future__ import annotations

import re
import unicodedata

from app.services.ai.text import model_keys, normalize

MAX_FLAGS = 40

# 單位的各種寫法 → 統一寫法。長的先比
_UNITS = {
    "N·m": r"N\s?[·．・.\-*×]?\s?m(?![a-zA-Z/²³2])", "kgf·m": r"kgf?\s?[·．・.\-*×]\s?m(?![a-zA-Z])", "kgf·cm": r"kgf?\s?[·．・.\-*×]\s?cm",
    "N/mm²": r"N/mm[²2]", "N/m": r"N/m(?![a-zA-Z])", "kgf/cm²": r"kgf?/cm[²2]", "MPa": r"MPa", "GPa": r"GPa", "kPa": r"kPa", "bar": r"bar",
    "m/s²": r"m/s[²2]", "m/s": r"m/s", "m/min": r"m/min", "mm/s": r"mm/s", "mm/min": r"mm/min", "rpm": r"rpm|r/min|min-1|min⁻¹|轉/分",
    "mm²": r"mm[²2]", "mm": r"mm", "cm": r"cm", "µm": r"[µμu]m", "nm": r"nm", "kN": r"kN", "N": r"N", "kgf": r"kgf", "kg": r"kg", "g": r"g",
    "kW": r"kW", "W": r"W", "V": r"V", "A": r"A", "kHz": r"kHz", "Hz": r"Hz", "°C": r"°\s?C|℃",
    "角秒": r"arc-?sec|角秒|″|秒", "角分": r"arc-?min|角分|′",
    "度": r"°|度|deg", "%": r"%", "小時": r"小時|hrs?|h", "分鐘": r"分鐘|min", "L": r"L", "mL": r"m[lL]", "cSt": r"cSt|mm²/s", "dB": r"dB", "m": r"m",
}
_UNIT_RE = re.compile("|".join(f"(?P<u{i}>{p})" for i, p in enumerate(sorted(_UNITS.values(), key=len, reverse=True))))
_UNIT_NAME = [next(k for k, v in _UNITS.items() if v == p) for p in sorted(_UNITS.values(), key=len, reverse=True)]
_NUM = re.compile(r"(?<![A-Za-z0-9.])(±|[+\-−](?=\d))?\s?(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?![0-9])")
_HARD = re.compile(r"(?<![A-Za-z])(HRC|HRB|HRA|HV|HB|HS|Ra|Rz|Ry|IT)\s?(\d+(?:\.\d+)?)(?:\s?[~～\-–至]\s?(?:\1\s?)?(\d+(?:\.\d+)?))?")
_STD = re.compile(r"(?<![A-Za-z])((?:ISO|JIS|DIN|CNS|ANSI|ASME)[\s/]*(?:TR\s?|TS\s?)?[A-Z]?[\s-]*\d{2,6}(?:-\d+)*(?:\s?[:：]\s?\d{4})?)")
_MODEL = re.compile(r"(?<![A-Za-z0-9])(?=[A-Za-z0-9.\-/]*[A-Za-z])(?=[A-Za-z0-9.\-/]*\d)[A-Za-z0-9]+(?:[.\-/][A-Za-z0-9]+)*(?![A-Za-z0-9])")
_SPACED_MODEL = re.compile(r"(?<![A-Za-z0-9])[A-Z]{1,4} \d{3,}[A-Za-z0-9]*(?:-[A-Za-z0-9]+)*(?![A-Za-z0-9])")
_WITH_SUFFIX = re.compile(r"(?<![A-Za-z0-9])[A-Z]{1,4}\s?\d{3,}[A-Za-z0-9]* [A-Z]{1,3}\d?(?![A-Za-z0-9])")  # HR 30208 J
_WIDE = {0xFF01 + i: 0x21 + i for i in range(94)}  # 全形英數轉半形，字數不變，位置才對得回原文
_CITE = re.compile(r"\[\d+(?:\s*[,，、]\s*\d+)*\]")
# 日期（含民國年）與後面的時間：發行日 2026-12-28 不能讓「28 N·m」變成有出處
_MONTH, _DAY = r"(?:0?[1-9]|1[0-2])", r"(?:0?[1-9]|[12]\d|3[01])"
_DATE = re.compile(
    rf"(?<![\d.])(?:(?:(?:19|20)\d{{2}})([-/.]){_MONTH}\1{_DAY}|1\d{{2}}([/.]){_MONTH}\2{_DAY})(?![\d.]?\d)(?:[ T]\d{{1,2}}:\d{{2}}(?::\d{{2}})?)?"
    rf"|(?<!\d)\d{{2,4}}\s?年(?:\s?{_MONTH}\s?月(?:\s?{_DAY}\s?日)?)?|(?<!\d){_MONTH}\s?月\s?{_DAY}\s?日")
_LIST_NO = re.compile(r"(?m)^\s*(?:#+\s*)?\d+[.)、]\s+")


def _nfkc(text: str) -> str:
    # ² 與 μ 用 NFKC 會變成 2 與希臘字母；先統一寫法再比
    return unicodedata.normalize("NFKC", (text or "").replace("²", "2").replace("℃", "°C").replace("″", "角秒").replace("′", "角分"))


def _float(s: str) -> float:
    return round(float(s.replace(",", "")), 9)


def _unit_at(text: str, pos: int) -> tuple[str, int]:
    """數字後面緊接的單位（可隔一個空白）；沒有回傳空字串。"""
    i = pos + 1 if text[pos : pos + 1] == " " else pos
    m = _UNIT_RE.match(text, i)
    if not m:
        return "", pos
    end = m.end()
    if m.group(0)[-1].isascii() and m.group(0)[-1].isalpha() and re.match(r"[A-Za-z]", text[end : end + 1]):
        return "", pos  # 例如 5 minutes、3 models
    return _UNIT_NAME[int(m.lastgroup[1:])], end


def _numbers(text: str):
    """(開始, 結束, 正負號, 數值, 單位)；「10～20 mm」的 10 也算 mm。"""
    found = []
    for m in _NUM.finditer(text):
        unit, end = _unit_at(text, m.end())
        found.append([m.start(), end, m.group(1) or "", _float(m.group(2)), unit, m.end()])
    for a, b in zip(found, found[1:]):
        if not a[4] and b[4] and re.fullmatch(r"\s?[~～\-–至/]\s?", text[a[5] : b[0]] or "x"):
            a[4] = b[4]
    return found


def _squeeze(s: str) -> str:
    return re.sub(r"[\s\-]", "", s).lower()


class _Known:
    def __init__(self, texts: list[str]):
        self.pairs: set[tuple[float, str]] = set()
        self.bare: set[float] = set()
        self.hard: set[tuple[str, float]] = set()
        self.words: set[str] = set()
        for raw in texts:
            t = _nfkc(raw)
            for _, _, _, v, u, _ in _numbers(_DATE.sub(" ", t)):
                (self.pairs.add((v, u)) if u else self.bare.add(v))
            for m in _HARD.finditer(t):
                self.hard |= {(m.group(1), _float(x)) for x in m.groups()[1:] if x}
            self.words |= {_squeeze(m.group(0)) for r in (_MODEL, _SPACED_MODEL, _WITH_SUFFIX) for m in r.finditer(t)}
            self.words |= {_squeeze(m.group(1)).replace("：", ":") for m in _STD.finditer(t)}
            self.words |= {k.replace("-", "") for k in model_keys(normalize(raw))}
        # 標準有年版時，不寫年版也算對
        self.words |= {w.split(":")[0] for w in self.words}

    def number(self, v: float, unit: str) -> bool:
        return (v, unit) in self.pairs or v in self.bare or (not unit and any(v == x for x, _ in self.pairs))


def check(answer: str, sources: list[str]) -> list[dict]:
    """回傳回答中在 sources 找不到的 [{"text", "kind"}]；text 是回答裡的原字，前端用來標示。"""
    if not (answer or "").strip():
        return []
    known = _Known(sources)
    text = answer.translate(_WIDE)
    text = _LIST_NO.sub(lambda m: " " * len(m.group(0)), _CITE.sub(lambda m: " " * len(m.group(0)), text))
    used: list[tuple[int, int]] = []
    flags: dict[str, str] = {}

    def free(a: int, b: int) -> bool:
        return not any(a < y and b > x for x, y in used)

    def flag(a: int, b: int, kind: str):
        t = answer[a:b].strip()
        if t:
            flags.setdefault(t, kind)

    for m in _STD.finditer(text):
        used.append(m.span())
        if _squeeze(_nfkc(m.group(1))) not in known.words:
            flag(*m.span(), "standard")
    for m in _HARD.finditer(text):
        if free(*m.span()):
            used.append(m.span())
            if any((m.group(1), _float(x)) not in known.hard for x in m.groups()[1:] if x):
                flag(*m.span(), "number")
    for r in (_SPACED_MODEL, _MODEL):
        for m in r.finditer(text):
            if not free(*m.span()):
                continue
            unit = re.fullmatch(r"(\d+(?:\.\d+)?)(.*)", m.group(0))
            if unit and _unit_at(unit.group(2), 0)[1] == len(unit.group(2)):
                continue  # 25mm 之類，下面當數字處理
            used.append(m.span())
            if _squeeze(_nfkc(m.group(0))) not in known.words:
                flag(*m.span(), "model")
    for a, b, sign, v, u, _ in _numbers(text):
        if not free(a, b) or not (u or sign == "±" or v != int(v)):
            continue  # 「3 個」「第 2 頁」這類沒有單位的整數不核對
        if not known.number(v, u):
            flag(a, b, "number")
    return [{"text": t, "kind": k} for t, k in list(flags.items())[:MAX_FLAGS]]

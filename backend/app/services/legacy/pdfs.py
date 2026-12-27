"""知識庫 PDF 的重新整理（P108）：建議名稱、分類、標準編號、年版與廠牌，找出重複與舊版。

全部用規則判斷（檔名、舊系統登記的資料、前兩頁文字），不使用 AI，資料不會外送。建議一律要由管理員確認才會匯入。
"""

import io
import re
import unicodedata
from collections import defaultdict
from pathlib import PurePath
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import DocState, DocType, Document, DocumentVersion, FileObject

if TYPE_CHECKING:
    from app.services.legacy.plan import Ctx

TYPES = {"standard": "規範", "catalog": "型錄", "form": "表單", "other": "其他文件"}
ACTIONS = {"import": "匯入", "revision": "當作現有文件的新版", "existing": "使用現有文件", "skip": "不匯入"}
FLAGS = {
    "same_file": "PDM 已有相同檔案",
    "same_standard": "PDM 已有同一標準",
    "editions": "同一標準有多個年版",
    "scan": "可能是掃描檔",
    "pending": "舊系統尚未發佈",
    "archived": "舊系統已封存",
    "no_name": "檔名看不出內容",
    "missing": "備份裡沒有檔案",
}
_BLANK = ("未標示", "未標示版次", "-", "—", "無")  # 舊系統沒填年版時的字樣
FIELDS = ("action", "title", "doc_type", "standard_no", "edition", "maker", "document_id", "obsolete")

_STD = re.compile(
    r"(?<![A-Za-z])(ISO(?:/T[RS])?|JIS|DIN(?:\s*EN)?(?:\s*ISO)?|CNS|ASME|ANSI(?:/AGMA)?|AGMA|VDI(?:/VDE)?|EN(?:\s*ISO)?)"
    r"[\s_-]*([A-Z])?[\s_-]*(\d{1,5}(?:\.\d{1,3})?)(?:\s*-\s*(\d{1,3})(?!\d))?(?:[\s:：_,(（-]*((?:19|20)\d{2})(?!\d))?",
    re.IGNORECASE,
)
_YEAR = re.compile(r"(?<!\d)((?:19[5-9]|20[0-4])\d)(?!\d)")
_FORM = re.compile(r"表單|申請單|紀錄表|記錄表|檢查表|點檢表|查檢表|簽核單")
_CATALOG = re.compile(r"型錄|目錄|catalog", re.IGNORECASE)
_NOISE = re.compile(r"^(?:scan|img|image|doc|document|file|untitled|未命名|新文件|掃描|下載|download)?[\s_\-\d().]*$", re.IGNORECASE)
_COPY = re.compile(r"(?:\s*[-_ ]\s*(?:複製|副本|copy))+(?:\s*\(\d+\))?$|\s*\(\d{1,2}\)$", re.IGNORECASE)
STANDARD_SYSTEMS = {"ISO", "ASME", "JIS", "DIN", "CNS"}
# 廠牌：顯示名稱 → 可能出現的寫法
MAKERS = {
    "HIWIN": "HIWIN|上銀",
    "THK": "THK",
    "NSK": "NSK",
    "NTN": "NTN",
    "SKF": "SKF",
    "INA": "INA",
    "FAG": "FAG",
    "Schaeffler": "SCHAEFFLER|舍弗勒",
    "IKO": "IKO",
    "KOYO": "KOYO|JTEKT",
    "NACHI": "NACHI",
    "TIMKEN": "TIMKEN",
    "PMI": "PMI|銀泰",
    "TBI": "TBI MOTION|TBI",
    "SMC": "SMC",
    "FESTO": "FESTO",
    "CKD": "CKD",
    "FANUC": "FANUC|發那科",
    "SIEMENS": "SIEMENS|西門子",
    "MITSUBISHI": "MITSUBISHI|三菱",
    "HEIDENHAIN": "HEIDENHAIN|海德漢",
    "RENISHAW": "RENISHAW|雷尼紹",
    "YASKAWA": "YASKAWA|安川",
    "NOK": "NOK",
    "Parker": "PARKER",
    "Trelleborg": "TRELLEBORG",
    "Harmonic Drive": "HARMONIC DRIVE",
    "Nabtesco": "NABTESCO",
    "SUMITOMO": "SUMITOMO|住友",
    "Klüber": "KLUBER|KLÜBER",
    "Mobil": "MOBIL|美孚",
    "Shell": "SHELL",
    "MISUMI": "MISUMI",
    "AIRTAC": "AIRTAC|亞德客",
    "DELTA": "DELTA ELECTRONICS|台達",
}
_MAKERS = {k: re.compile(rf"(?<![A-Za-z])(?:{v})(?![A-Za-z])", re.IGNORECASE) for k, v in MAKERS.items()}


def nfkc(v) -> str:
    return unicodedata.normalize("NFKC", v if isinstance(v, str) else "").strip()


def find_standard(text: str) -> tuple[str, str]:
    """（標準編號, 年版）。JIS B 0401-1:2016 → ("JIS B 0401-1", "2016")；ISO 1101-2017 的 2017 是年版。"""
    m = _STD.search(nfkc(text).replace("–", "-").replace("—", "-"))
    if not m:
        return "", ""
    org, letter, no, part, year = m.groups()
    org = re.sub(r"\s+", " ", org.upper())
    letter = (letter or "").upper()
    if org not in ("AGMA", "ANSI/AGMA") and not part and not year and not letter and _YEAR.fullmatch(no):
        return "", ""  # 「ISO 2015」這種只有年份的不是編號
    body = f"{letter} {no}" if org in ("JIS", "CNS") and letter else f"{letter}{no}"
    return f"{org} {body}{f'-{part}' if part else ''}", year or ""


def key(standard_no: str) -> str:
    """比對用：去掉空白與大小寫。分冊不同（230-1、230-2）是不同的標準。"""
    std, _ = find_standard(standard_no)
    return re.sub(r"[\s_]", "", std or nfkc(standard_no)).lower()


def clean_title(filename: str) -> str:
    stem = PurePath(nfkc(filename).replace("\\", "/")).name
    stem = re.sub(r"\.pdf$", "", stem, flags=re.IGNORECASE)
    prev = None
    while prev != stem:
        prev, stem = stem, _COPY.sub("", stem).strip()
    return re.sub(r"\s+", " ", stem.replace("_", " ")).strip(" -.")


def _first_line(text: str) -> str:
    for line in text.splitlines():
        line = re.sub(r"\s+", " ", line).strip()
        if 4 <= len(line) <= 80 and re.search(r"[A-Za-z\u4e00-\u9fff]{2}", line):
            return line
    return ""


def suggest(info: dict, text: str) -> dict:
    """單看這份 PDF 本身的建議；和其他文件的重複與新舊由 plan_of 判斷。"""
    name = clean_title(info.get("filename") or "")
    old_title = nfkc(info.get("title"))
    old_title = clean_title(old_title) if old_title.lower().endswith(".pdf") else old_title
    category, system = nfkc(info.get("category")), nfkc(info.get("system"))
    flags = []
    title = old_title or name
    if not title or _NOISE.match(title):
        title = _first_line(text) or title or "未命名文件"
        flags.append("no_name")
    catalog = category == "零件型錄" or system == "原廠資料" or bool(_CATALOG.search(name))
    std, year = find_standard(info.get("standard_code") or "")
    if not std:
        std, year = find_standard(f"{name}")
    if not std and old_title:
        std, year = find_standard(old_title)
    if not std and not catalog and (category in ("幾何公差", "設計規範") or system in STANDARD_SYSTEMS):
        std, year = find_standard(text[:1500])
    if catalog and category != "零件型錄" and std and not _CATALOG.search(name):
        catalog = False
    if catalog:
        std, year, kind = "", "", "catalog"
    elif std or category in ("幾何公差", "設計規範") or system in STANDARD_SYSTEMS | {"公司規範"}:
        kind = "standard"
    else:
        kind = "form" if _FORM.search(name) else "other"
    if category == "設變紀錄":  # 一律歸其他文件，不會因此可以送雲端 AI
        std, year, kind = "", "", "other"
    if std and not year and (m := _YEAR.search(nfkc(info.get("edition")))):
        year = m.group(1)
    maker = ""
    if kind == "catalog":
        head = f"{name} {old_title}"
        maker = next((k for k, rx in _MAKERS.items() if rx.search(head)), "") or next((k for k, rx in _MAKERS.items() if rx.search(text[:1500])), "")
    pages = info.get("pages") if isinstance(info.get("pages"), int) else 0
    empty = info.get("empty_pages")
    empty = len(empty) if isinstance(empty, list) else empty if isinstance(empty, int) else 0
    if pages and empty / pages >= 0.5:
        flags.append("scan")
    if info.get("status") in ("pending", "archived"):
        flags.append(info["status"])
    if info.get("missing"):
        flags.append("missing")
    return {
        "title": title[:255],
        "doc_type": kind,
        "standard_no": std,
        "edition": year or ("" if std or nfkc(info.get("edition")) in _BLANK else nfkc(info.get("edition"))[:40]),
        "maker": maker,
        "flags": flags,
    }


# ---------------------------------------------------------------- 和 PDM 與同批文件比對


class Matcher:
    def __init__(self, ctx: "Ctx"):
        db, rows = ctx.db, ctx.rows["pdf"]
        self.ctx = ctx
        shas = {r.body.get("sha256") for r in rows.values()} - {None, ""}
        self.by_sha: dict[str, dict] = {}
        for part in _chunks(sorted(shas), 500):
            q = (
                select(FileObject.sha256, Document.id, Document.doc_number, Document.title)
                .join(DocumentVersion, DocumentVersion.file_id == FileObject.id)
                .join(Document, DocumentVersion.document_id == Document.id)
                .where(FileObject.sha256.in_(part), Document.state != DocState.obsolete)
            )
            for sha, i, no, title in db.execute(q):
                self.by_sha.setdefault(sha, {"id": i, "number": no or "", "title": title})
        self.pdm: dict[str, dict] = {}
        for i, no, title, attrs in db.execute(
            select(Document.id, Document.doc_number, Document.title, Document.attributes)
            .where(Document.doc_type == DocType.standard, Document.state != DocState.obsolete)
            .order_by(Document.id)
        ):
            attrs = attrs or {}
            std, year = find_standard(str(attrs.get("標準編號") or ""))
            if not std:
                std, year = find_standard(title)
            if std:
                self.pdm[key(std)] = {"id": i, "number": no or "", "title": title, "edition": str(attrs.get("年版") or "")[:4] or year}
        self.batch: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for lid, r in rows.items():
            v = {**r.body.get("suggest", {}), **{k: x for k, x in ctx.choices.get(("pdf", lid), {}).items() if k in FIELDS}}
            if v.get("standard_no") and v.get("doc_type") == "standard" and v.get("action") != "skip" and not r.body.get("missing"):
                self.batch[key(v["standard_no"])].append((v.get("edition") or "", lid))

    def plan_of(self, r) -> dict:
        """這份 PDF 目前的處理方式：管理員確認過的，或系統建議。"""
        g = dict(r.body.get("suggest") or {})
        flags = list(g.pop("flags", []))
        choice = self.ctx.choices.get(("pdf", r.legacy_id)) or {}
        p = {"action": "import", "document_id": None, "obsolete": False, **g}
        same = self.by_sha.get(r.body.get("sha256") or "")
        k = key(p["standard_no"]) if p.get("standard_no") and p.get("doc_type") == "standard" else ""
        mine, target = p.get("edition") or "", None
        if same:
            flags.insert(0, "same_file")
            p |= {"action": "existing", "document_id": same["id"]}
            target = same
        elif k and k in self.pdm:
            flags.insert(0, "same_standard")
            target = self.pdm[k]
            if mine and target["edition"] and mine < target["edition"]:
                p["obsolete"] = True
            elif mine and target["edition"] and mine > target["edition"]:
                p |= {"action": "revision", "document_id": target["id"]}
            elif mine == target["edition"]:
                p |= {"action": "existing", "document_id": target["id"]}
        others = [y for y, lid in self.batch.get(k, []) if lid != r.legacy_id] if k else []
        if others:
            flags.append("editions")
            if mine and any(y > mine for y in others) and p["action"] == "import":
                p["obsolete"] = True
        if "archived" in flags and p["action"] == "import":
            p["action"] = "skip"
        if "missing" in flags:
            p["action"] = "skip"
        return {**p, **{x: choice[x] for x in FIELDS if x in choice}, "confirmed": bool(choice), "flags": flags, "match": target}


def _chunks(items: list, n: int):
    for i in range(0, len(items), n):
        yield items[i : i + n]


def problem_of(db: Session, p: dict) -> str:
    if p["action"] in ("revision", "existing"):
        d = db.get(Document, p.get("document_id") or 0)
        if d is None:
            return "請選擇 PDM 的文件"
        if p["action"] == "revision" and d.state != DocState.released:
            return f"{d.doc_number or d.title} 不是「已發行」，不能加新版"
        if p["action"] == "revision" and d.doc_type.value != p.get("doc_type"):
            return f"{d.doc_number or d.title} 的類型是{TYPES.get(d.doc_type.value, '圖面')}，和選的分類不同"
    elif p["action"] == "import":
        if not (p.get("title") or "").strip():
            return "請填名稱"
        if p.get("doc_type") not in TYPES:
            return "請選分類"
    return ""


def decide(ctx: "Ctx") -> None:
    from app.services.legacy.plan import _set

    m = ctx.matcher = Matcher(ctx)
    for r in ctx.rows["pdf"].values():
        if r.result == "done":
            continue
        if r.body.get("missing"):
            _set(r, "skip", "備份裡沒有這個檔案")
            continue
        p = m.plan_of(r)
        if not p["confirmed"]:
            _set(r, "", "尚未確認")
            continue
        if bad := problem_of(ctx.db, p):
            _set(r, "", "尚未確認", bad)
        elif p["action"] == "skip":
            _set(r, "skip", "管理員選擇不匯入")
        else:
            notes = [ACTIONS[p["action"]]] + (["匯入後標為作廢（舊年版）"] if p["action"] == "import" and p.get("obsolete") else [])
            _set(r, "import", "", "", notes)


# ---------------------------------------------------------------- 首頁預覽


def render_first_page(path: str, width: int = 900) -> bytes:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(path)
    try:
        page = pdf[0]
        img = page.render(scale=min(4.0, width / max(1.0, page.get_width()))).to_pil().convert("RGB")
    finally:
        pdf.close()
    out = io.BytesIO()
    img.save(out, "JPEG", quality=80)
    return out.getvalue()

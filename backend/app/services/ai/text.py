"""文字抽取、切段落與關鍵字搜尋（中文用字元雙連詞，英數用詞，BM25 排序）。

搜尋前先統一寫法（P107）：全形轉半形、合併掃描檔中文字間的空白、型號與標準編號去掉空白和連字號另外成為一個詞。
型號只統一寫法，不做近似比對：HR 30208 不會等於 HL 30208，6205-ZZ 不會等於 6205-2RS。
"""

import io
import math
import re
import unicodedata
from collections import Counter
from pathlib import PurePath

CHUNK_CHARS = 800
OVERLAP = 120

_CJK = r"㐀-䶿一-鿿豈-﫿"
_TOKEN_RE = re.compile(rf"[{_CJK}]+|[a-z0-9][a-z0-9._/-]*")


def extract_pages(data: bytes, filename: str) -> list[tuple[int, str]]:
    """回傳 [(頁碼, 文字)]；PDF 頁碼從 1 起算，其他格式為 0。無法抽取時回傳空清單。"""
    ext = PurePath(filename).suffix.lower()
    if ext == ".pdf":
        import pypdfium2 as pdfium

        try:
            pdf = pdfium.PdfDocument(data)
        except Exception:  # noqa: BLE001
            return []
        try:
            pages = []
            for i in range(len(pdf)):
                t = pdf[i].get_textpage().get_text_bounded()
                if t.strip():
                    pages.append((i + 1, t))
            return pages
        finally:
            pdf.close()
    if ext == ".docx":
        from docx import Document as Docx

        d = Docx(io.BytesIO(data))
        lines = [p.text for p in d.paragraphs]
        for table in d.tables:
            for row in table.rows:
                lines.append("｜".join(c.text.strip() for c in row.cells))
        text = "\n".join(lines)
        return [(0, text)] if text.strip() else []
    if ext in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook

        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        lines = []
        for ws in wb.worksheets:
            lines.append(f"# {ws.title}")
            for row in ws.iter_rows(values_only=True):
                cells = [str(c) for c in row if c is not None and str(c).strip()]
                if cells:
                    lines.append("｜".join(cells))
        wb.close()
        text = "\n".join(lines)
        return [(0, text)] if text.strip() else []
    if ext in (".txt", ".md", ".csv"):
        for enc in ("utf-8-sig", "big5", "cp950", "latin-1"):
            try:
                text = data.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        return [(0, text)] if text.strip() else []
    return []


def chunk_pages(pages: list[tuple[int, str]]) -> list[tuple[int, int, str]]:
    """切成約 800 字的段落（優先在換行處切），保留頁碼。回傳 [(頁碼, 序號, 文字)]。"""
    out: list[tuple[int, int, str]] = []
    seq = 0
    for page, text in pages:
        text = re.sub(r"[ \t\r\f\v]+", " ", text)
        text = re.sub(r"\n\s*\n+", "\n", text).strip()
        start = 0
        while start < len(text):
            end = min(len(text), start + CHUNK_CHARS)
            if end < len(text):
                cut = text.rfind("\n", start + CHUNK_CHARS // 2, end)
                if cut > start:
                    end = cut
            piece = text[start:end].strip()
            if piece:
                out.append((page, seq, piece))
                seq += 1
            if end >= len(text):
                break
            start = max(end - OVERLAP, start + 1)
    return out


# ---------------------------------------------------------------- 統一寫法

_GAP = re.compile(rf"(?<=[{_CJK}])\s+(?=[{_CJK}])")
_SPACED = re.compile(rf"(?:[{_CJK}][ \t]){{2,}}[{_CJK}]")
_DASHES = str.maketrans({c: "-" for c in "\u2010\u2011\u2012\u2013\u2014\u2212\ufe63\uff0d"})
_IDENT = re.compile(r"(?<![a-z0-9._-])(?:[a-z]+[ \t]+\d+[a-z0-9]*|[a-z0-9]+(?:(?:\s*-\s*|[._])[a-z0-9]+)*)(?![a-z0-9])")
_SPLIT_SUFFIX = re.compile(r"(?<![a-z0-9._-])(\d{3,5})[ \t]+([a-z]{1,3}\d?|\d[a-z]{1,3}\d?)(?![a-z0-9])")  # 7014 C、6205 2RS
_STANDARD = re.compile(r"(?<![a-z])(iso|jis|din|cns|ansi|asme|en)[ \t]*([a-z])?[ \t-]*(\d{2,5})(?:-(\d+))?(?![\d])")
_UNIT = re.compile(r"\d+(?:\.\d+)?(?:mm|cm|m|um|kg|g|n|nm|kn|mpa|bar|rpm|hz|khz|v|vdc|a|w|kw|gb|mb|kb|ms|s|h|min|deg|db|c|l)")
_KEYS_AT = "\n@"  # search_text 後面接的型號詞


def normalize(text: str) -> str:
    """搜尋用的統一寫法；只用來比對，不拿來顯示。"""
    return _GAP.sub("", unicodedata.normalize("NFKC", text or "").lower().translate(_DASHES))


def join_spaced(text: str) -> str:
    """掃描檔辨識出的「真 圓 度」接回「真圓度」（連續三個字都隔空白才算），其他空白不動。"""
    return _SPACED.sub(lambda m: re.sub(r"[ \t]", "", m.group(0)), text or "")


def model_keys(text: str) -> list[str]:
    """型號與標準編號，去掉空白與連字號（6205-ZZ → 6205zz、ISO 230-2 → iso230-2 與 iso230）。text 要先 normalize。"""
    keys: dict[str, None] = {}
    for m in _IDENT.finditer(text):
        raw = m.group(0)
        key = re.sub(r"[\s-]", "", raw)
        if re.search(r"[a-z]", key) and re.search(r"\d", key) and not _UNIT.fullmatch(re.sub(r"\s", "", raw)):
            keys[key] = None
    for m in _SPLIT_SUFFIX.finditer(text):
        if not _UNIT.fullmatch("1" + m.group(2)) or m.group(2) == "c":  # 7014 C 是接觸角代號
            keys[m.group(1) + m.group(2)] = None
    for m in _STANDARD.finditer(text):
        base = f"{m.group(1)}{m.group(2) or ''}{m.group(3)}"
        keys[base] = None
        if m.group(4):
            keys[f"{base}-{m.group(4)}"] = None
    return list(keys)


def search_text(text: str) -> str:
    """存在段落上的搜尋文字：統一寫法後的內文，後面接型號詞（@ 開頭）。"""
    norm = normalize(text)
    keys = model_keys(norm)
    return norm + (_KEYS_AT + " @".join(keys) if keys else "")


def _pieces(token: str) -> list[str]:
    """型號的部分：6205-zz → 6205、zz；hgsr352b → 352b。用較低的權重，只記得一部分時也找得到。"""
    out = [x for x in re.split(r"[-./_]", token) if len(x) >= 2] if re.search(r"[-./_]", token) else []
    out += re.findall(r"\d{3,}(?=[a-z])", token) + [x for x in re.findall(r"\d{3,}[a-z]*", token)]
    return [x for x in dict.fromkeys(out) if x != token]


def tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    for m in _TOKEN_RE.finditer(normalize(text)):
        t = m.group(0)
        if re.match(rf"[{_CJK}]", t):
            if len(t) == 1:
                tokens.append(t)
            else:
                tokens += [t[i : i + 2] for i in range(len(t) - 1)]
        else:
            tokens.append(t.rstrip("._/-"))
    return [t for t in tokens if t]


def search_tokens(text: str) -> list[str]:
    """排序用的詞：一般詞、型號詞（@）與型號的部分（~）。text 可以是原文，也可以是 search_text 的結果。"""
    head, _, tail = text.partition(_KEYS_AT)
    norm = normalize(head)
    base = tokenize(norm)
    keys = ["@" + k.strip() for k in tail.split("@")] if tail else ["@" + k for k in model_keys(norm)]
    return base + keys + ["~" + p for t in base for p in _pieces(t)] + ["~" + t for t in base if re.fullmatch(r"\d{3,}[a-z]*", t)]


_WEIGHT = {"@": 2.5, "~": 0.5}

# 問句裡沒有查詢意義的說法；留著會擠掉「預壓」「啟動扭矩」這類關鍵詞
_FILLER = re.compile(
    "想請教一下|想請問|請教一下|請問一下|請問|請教|我想知道|想知道|告訴我|幫我|麻煩|應該要|應該|需要|可不可以|可以|能不能|是不是|是否|有沒有|"
    "為什麼|為何|什麼時候|什麼|甚麼|怎麼樣|怎麼辦|怎麼|怎樣|如何|哪一個|哪一種|哪些|哪個|哪裡|哪種|多少|多久|多大|多長|幾次|幾度|幾個|"
    "之後|以後|完成後|完成以後|的時候|範圍內|才算|才能|我們|你們|公司的|目前|一下|到底|大概|左右|規定是|標準是|要求是|"
    "[的嗎呢吧了嘛啊]"
)


def clean_question(question: str) -> str:
    """去掉問句贅詞，用 | 隔開（不能用空白：中文字間的空白會被合併，前後的字又接在一起）。"""
    q = _FILLER.sub("|", normalize(question))
    return q if tokenize(q) else normalize(question)


def query_terms(question: str, limit: int = 24) -> list[str]:
    """SQL 預先篩選用的字串（去重）。型號、英數詞在前，中文依原順序；問句的贅詞先去掉。"""
    codes: list[str] = []
    words: list[str] = []
    for t in tokenize(clean_question(question)):
        if re.match(rf"[{_CJK}]", t):
            words.append(t)
        elif len(t) >= 2:
            codes += [t, *_pieces(t)]
    return list(dict.fromkeys(codes + words))[:limit]


def bm25_rank(query: str, docs: list[str], total_docs: int | None = None, k1: float = 1.4, b: float = 0.75) -> list[float]:
    q = Counter(search_tokens(clean_question(query)))
    toks = [search_tokens(d) for d in docs]
    n = max(total_docs or len(docs), len(docs), 1)
    avg = (sum(len(t) for t in toks) / len(toks)) if toks else 1
    df: Counter = Counter()
    for t in toks:
        df.update(set(t))
    scores = []
    for t in toks:
        tf = Counter(t)
        s = 0.0
        for term in q:
            if term not in tf:
                continue
            idf = math.log(1 + (n - df[term] + 0.5) / (df[term] + 0.5))
            s += _WEIGHT.get(term[0], 1.0) * idf * tf[term] * (k1 + 1) / (tf[term] + k1 * (1 - b + b * len(t) / (avg or 1)))
        scores.append(s)
    return scores

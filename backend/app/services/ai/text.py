"""文字抽取、切段落與關鍵字搜尋（中文用字元雙連詞，英數用詞，BM25 排序）。"""

import io
import math
import re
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


def tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    for m in _TOKEN_RE.finditer(text.lower()):
        t = m.group(0)
        if re.match(rf"[{_CJK}]", t):
            if len(t) == 1:
                tokens.append(t)
            else:
                tokens += [t[i : i + 2] for i in range(len(t) - 1)]
        else:
            tokens.append(t.rstrip("._/-"))
    return [t for t in tokens if t]


def query_terms(question: str) -> list[str]:
    """SQL 預先篩選用的字串（去重，最多 12 個）。"""
    seen: list[str] = []
    for t in tokenize(question):
        if t not in seen and (len(t) >= 2 or re.match(rf"[{_CJK}]", t)):
            seen.append(t)
    return seen[:12]


def bm25_rank(query: str, docs: list[str], total_docs: int | None = None, k1: float = 1.4, b: float = 0.75) -> list[float]:
    q = Counter(tokenize(query))
    toks = [tokenize(d) for d in docs]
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
            s += idf * tf[term] * (k1 + 1) / (tf[term] + k1 * (1 - b + b * len(t) / (avg or 1)))
        scores.append(s)
    return scores

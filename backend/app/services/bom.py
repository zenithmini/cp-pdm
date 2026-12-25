"""BOM（物料清單）。

- BOM 掛在組立文件的「版本」上：發行版的 BOM 跟著凍結；簽入新工作版本、開新版次時自動複製上一版的 BOM
- BOM 行指向文件或外購件（不指向特定版本）；找不到的保留原始料號與名稱，標成「未對應」
- 料號對應：先找文件（完整圖號或圖號主體，同號優先 3D 模型），再找外購件料號
- 多階展開：子組立用最新發行版的 BOM，沒有發行版就用最新版本；偵測循環參照
"""

import io
import logging
import re
import tempfile
import zipfile
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, Callable

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.models import (
    BomLine,
    Document,
    DocState,
    DocType,
    DocumentVersion,
    PurchasedPart,
    User,
    number_with_revision,
    utcnow,
)
from app.services import audit, pdf_brand
from app.services.versioning import VersioningError, find_by_number

log = logging.getLogger("pdm.bom")

# 同一個號碼有多種文件時的優先順序：3D 模型（組立／零件本體）優先
DOC_TYPE_PRIORITY = [DocType.model_3d, DocType.drawing_2d, DocType.standard, DocType.form, DocType.catalog, DocType.calculation, DocType.other]

CAD_EXTENSIONS = re.compile(r"\.(sldprt|sldasm|slddrw|ipt|iam|idw|step|stp|prt|asm|x_t|igs|iges)$", re.IGNORECASE)


# ---------------------------------------------------------------- 料號對應


@dataclass
class Resolved:
    document: Document | None
    part: PurchasedPart | None
    number: str
    name: str


def split_number_name(text: str) -> tuple[str, str]:
    """「RSH320AB0003 主殼」→（RSH320AB0003, 主殼）；擷取不到料號時回傳（"", 原文）。"""
    text = CAD_EXTENSIONS.sub("", (text or "").strip())
    m = re.match(get_settings().bom_number_regex, text)
    if not m:
        return "", text
    number = m.group(1).rstrip("._-")
    rest = text[m.start(1) + len(number) :].strip(" ._-\t")
    return number, rest


def find_document(db: Session, number: str) -> Document | None:
    for t in DOC_TYPE_PRIORITY:
        doc = find_by_number(db, number, t)
        if doc:
            return doc
    return None


def find_part(db: Session, number: str) -> PurchasedPart | None:
    return db.scalar(select(PurchasedPart).where(PurchasedPart.part_number == number)) or db.scalar(
        select(PurchasedPart).where(PurchasedPart.part_number == number.upper())
    )


def resolve_number(db: Session, number: str, name: str = "") -> Resolved:
    """用料號（或「料號 名稱」字串）找文件或外購件。"""
    number = (number or "").strip()
    if not number and name:
        number, rest = split_number_name(name)
        name = rest or name
    elif number and " " in number:
        number, rest = split_number_name(number)
        name = name or rest
    number = CAD_EXTENSIONS.sub("", number)
    if not number:
        return Resolved(None, None, "", name)
    doc = find_document(db, number)
    if doc:
        return Resolved(doc, None, number, name or doc.title)
    part = find_part(db, number)
    if part:
        return Resolved(None, part, number, name or part.name)
    return Resolved(None, None, number, name)


def _ref(db: Session, doc_id: int | None, part_id: int | None) -> tuple[Document | None, PurchasedPart | None]:
    doc = db.get(Document, doc_id) if doc_id else None
    part = db.get(PurchasedPart, part_id) if part_id else None
    if doc_id and not doc:
        raise VersioningError(404, f"找不到文件 #{doc_id}")
    if part_id and not part:
        raise VersioningError(404, f"找不到外購件 #{part_id}")
    if doc and part:
        raise VersioningError(422, "一行 BOM 只能指向文件或外購件其中之一")
    return doc, part


def doc_brief(doc: Document | None) -> dict | None:
    if not doc:
        return None
    rel = doc.latest_released_version
    return {
        "id": doc.id,
        "number": doc.full_number,
        "base_number": doc.doc_number,
        "title": doc.title,
        "doc_type": doc.doc_type.value,
        "state": doc.state.value,
        "revision": doc.revision,
        "released_revision": rel.revision if rel else None,
    }


def part_brief(part: PurchasedPart | None) -> dict | None:
    if not part:
        return None
    return {
        "id": part.id,
        "number": part.part_number,
        "title": part.name,
        "status": part.status.value,
        "manufacturer": part.manufacturer,
        "model_no": part.model_no,
        "vendor": part.vendor.name if part.vendor else "",
        "preference": part.preference or "normal",
    }


def preview_rows(db: Session, rows: list[dict]) -> list[dict]:
    """匯入資料（Excel／STEP／CAD）逐行對應，回傳預覽。"""
    out = []
    for r in rows:
        res = resolve_number(db, str(r.get("number") or ""), str(r.get("name") or ""))
        out.append(
            {
                "find_no": str(r.get("find_no") or ""),
                "number": res.number,
                "name": res.name,
                "quantity": r.get("quantity", 1),
                "unit": r.get("unit") or "PCS",
                "note": r.get("note") or "",
                "document": doc_brief(res.document),
                "part": part_brief(res.part),
                "is_assembly": bool(r.get("is_assembly")),
            }
        )
    return out


# ---------------------------------------------------------------- 寫入、複製


def bom_version(doc: Document, version_id: int | None = None) -> DocumentVersion:
    if version_id is None:
        v = doc.latest_version
    else:
        v = next((x for x in doc.versions if x.id == version_id), None)
    if not v:
        raise VersioningError(404, "找不到版本")
    return v


def _would_cycle(db: Session, root: Document, child: Document) -> bool:
    """child 的 BOM（往下所有階）是否含有 root。"""
    seen: set[int] = set()
    stack = [child]
    while stack:
        d = stack.pop()
        if d.id == root.id:
            return True
        if d.id in seen:
            continue
        seen.add(d.id)
        v = structure_version(d)
        if v:
            stack.extend(ln.child_document for ln in v.bom_lines if ln.child_document)
    return False


def set_lines(
    db: Session, doc: Document, lines: list[dict], user: User, source: str = "manual", via: str = ""
) -> DocumentVersion:
    """整份取代最新版本的 BOM。只有「工作中」的文件可以修改。

    每行：find_no, quantity, unit, note, 以及 child_document_id / child_part_id 擇一；
    兩者都沒給時用 number（與 name）自動對應，找不到就是未對應行。
    """
    reason = locked_reason(doc, user)
    if reason:
        raise VersioningError(409, f"{reason}，不能修改 BOM" + ("（已發行請先開新版次）" if doc.state != DocState.in_work else ""))
    return replace_lines(db, doc, doc.latest_version, lines, user, source, via=via)


def locked_reason(doc: Document, user: User) -> str | None:
    """這份文件的 BOM 不能由 user 修改的原因；可以修改時回傳 None。"""
    if doc.state != DocState.in_work:
        return "文件不是「工作中」狀態"
    if doc.checkout and doc.checkout.user_id != user.id:
        return f"文件被 {doc.checkout.user.display_name} 簽出中"
    return None


def replace_lines(
    db: Session, doc: Document, v: DocumentVersion, lines: list[dict], user: User, source: str, via: str = ""
) -> DocumentVersion:
    """整份取代指定版本的 BOM（不檢查文件狀態；CAD Worker 依原檔內容回寫時使用）。"""
    new_lines: list[BomLine] = []
    # 手動改 BOM 時畫面不會送檔名，沿用 CAD Worker 之前讀到的
    known = {} if source == "cad" else {_child_key(x): x.file_name for x in v.bom_lines if x.file_name}
    for i, ln in enumerate(lines):
        child_doc, child_part = _ref(db, ln.get("child_document_id"), ln.get("child_part_id"))
        raw_number = str(ln.get("number") or ln.get("raw_number") or "").strip()
        raw_name = str(ln.get("name") or ln.get("raw_name") or "").strip()
        if not child_doc and not child_part and (raw_number or raw_name):
            res = resolve_number(db, raw_number, raw_name)
            child_doc, child_part = res.document, res.part
            raw_number, raw_name = res.number or raw_number, res.name or raw_name
        if not child_doc and not child_part and not raw_number and not raw_name:
            continue  # 空白行
        if child_doc and child_doc.id == doc.id:
            raise VersioningError(422, f"第 {i + 1} 行：不能把文件自己加進 BOM")
        if child_doc and _would_cycle(db, doc, child_doc):
            raise VersioningError(422, f"第 {i + 1} 行：{child_doc.full_number} 的 BOM 已經包含這份文件，會造成循環參照")
        try:
            qty = float(ln.get("quantity", 1) if ln.get("quantity") not in (None, "") else 1)
        except (TypeError, ValueError):
            raise VersioningError(422, f"第 {i + 1} 行：數量必須是數字")
        if qty <= 0:
            raise VersioningError(422, f"第 {i + 1} 行：數量必須大於 0")
        if child_doc:
            raw_number = raw_number or child_doc.full_number
            raw_name = raw_name or child_doc.title
        elif child_part:
            raw_number = raw_number or child_part.part_number
            raw_name = raw_name or child_part.name
        file = base_name(ln.get("file")) or known.get((child_doc.id, "") if child_doc else (None, raw_number), "")
        new_lines.append(
            BomLine(
                line_no=len(new_lines) + 1,
                find_no=str(ln.get("find_no") or "")[:20],
                quantity=qty,
                unit=(str(ln.get("unit") or "PCS"))[:16],
                child_document=child_doc,
                child_part=child_part,
                raw_number=raw_number[:64],
                raw_name=raw_name[:255],
                file_name=file[:255],
                note=str(ln.get("note") or ""),
                source=source,
            )
        )
    v.bom_lines = new_lines
    v.bom_source = source if new_lines else ""
    v.bom_updated_at = utcnow()
    db.flush()
    unresolved = sum(1 for x in new_lines if not x.child_document_id and not x.child_part_id)
    extra = {"via": via} if via else {}
    audit.log(
        db,
        user,
        "bom_update",
        "document",
        doc.id,
        version=v.label,
        source=source,
        lines=len(new_lines),
        unresolved=unresolved,
        **extra,
    )
    return v


def base_name(path) -> str:
    """路徑只留檔名（Windows 與 Linux 的路徑都可以）。"""
    return re.split(r"[\\/]", str(path or "").strip())[-1]


def _child_key(ln: BomLine) -> tuple:
    return (ln.child_document_id, "") if ln.child_document_id else (None, ln.raw_number)


def fill_file_names(db: Session, v: DocumentVersion, rows: list[dict]) -> None:
    """BOM 不覆寫時（已凍結，或設定只在空白時寫入），只補上組合件參照的檔名，BOM 內容不動。"""
    lines = {_child_key(ln): ln for ln in v.bom_lines}
    for row in rows:
        file = base_name(row.get("file"))
        if not file:
            continue
        res = resolve_number(db, str(row.get("number") or ""), str(row.get("name") or ""))
        ln = lines.get((res.document.id, "") if res.document else (None, res.number))
        if ln:
            ln.file_name = file[:255]
    db.flush()


def copy_bom(src: DocumentVersion | None, dst: DocumentVersion) -> None:
    if not src or not src.bom_lines:
        return
    # 換了檔案的新版組合件可能已經換過零件：參照的檔名要等 CAD Worker 重新讀取；同一個檔案（開新版次）才沿用
    same_file = dst.file is not None and src.file is dst.file
    dst.bom_lines = [
        BomLine(
            line_no=ln.line_no,
            find_no=ln.find_no,
            quantity=ln.quantity,
            unit=ln.unit,
            child_document_id=ln.child_document_id,
            child_part_id=ln.child_part_id,
            raw_number=ln.raw_number,
            raw_name=ln.raw_name,
            file_name=ln.file_name if same_file else "",
            note=ln.note,
            source=ln.source,
        )
        for ln in src.bom_lines
    ]
    dst.bom_source = src.bom_source
    dst.bom_updated_at = src.bom_updated_at


# ---------------------------------------------------------------- 展開、Where-used


def _aware(dt):
    """SQLite 讀回來的時間沒有時區（存的是 UTC），比較前補上。"""
    from datetime import timezone

    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def version_as_of(doc: Document, at) -> DocumentVersion | None:
    """某個時間點當時的發行版（at 之前或同時發行的最後一版）；沒有則 None。"""
    at = _aware(at)
    released = [v for v in doc.versions if v.released_at and _aware(v.released_at) <= at]
    return released[-1] if released else None


def structure_version(doc: Document, released_only: bool = False, as_of=None) -> DocumentVersion | None:
    """子組立展開時用的版本：最新發行版；沒有發行版時用最新版本（released_only 時不展開）。
    as_of 指定時取當時的發行版（版本比較用）；當時還沒發行過就用當時之前建立的最新版本。"""
    if as_of is not None:
        rel = version_as_of(doc, as_of)
        if rel:
            return rel
        older = [v for v in doc.versions if v.created_at and _aware(v.created_at) <= _aware(as_of)]
        return older[-1] if older else None
    rel = doc.latest_released_version
    if rel or released_only:
        return rel
    return doc.latest_version


@dataclass
class Used:
    """組合件實際使用的子件版本。

    state：exact＝檔名相符；only＝子件只有一種檔名；inferred＝依上傳時間推定；
    missing＝組合件參照的檔案不在 PDM；unknown＝無法確認。
    """

    version: DocumentVersion
    target: DocumentVersion  # 目前該用的版本：最新發行版，沒有才用最新版本
    state: str
    file_name: str = ""

    @property
    def newer(self) -> DocumentVersion | None:
        """比組合件使用的更新、而且檔名不同的版本（檔名相同時組合件會直接開到新版）。"""
        vs = self.version.document.versions
        if self.version.filename.lower() == self.target.filename.lower() or vs.index(self.target) <= vs.index(self.version):
            return None
        return self.target

    @property
    def note(self) -> str:
        return {
            "inferred": "依上傳時間推定",
            "missing": f"PDM 沒有組合件使用的檔案「{self.file_name}」，請確認",
            "unknown": "無法確認組合件使用的版本",
        }.get(self.state, "")


def _uploaded_at(v: DocumentVersion):
    """這個檔案最早上傳的時間（開新版次會沿用同一個檔案）。"""
    times = [_aware(x.created_at) for x in v.document.versions if x.file_id == v.file_id and x.created_at]
    return min(times) if times else None


def referenced_version(ln: BomLine, parent: DocumentVersion) -> Used | None:
    """組合件 parent 的這一行實際使用子件的哪個版本。

    公司改版時會另存新檔名（03 → 04），組合件還是找舊檔名，所以不能一律取最新版。
    """
    child = ln.child_document
    if not child or not child.versions:
        return None
    versions = child.versions
    target = structure_version(child)

    def used(hits: list[DocumentVersion], state: str) -> Used:
        last = hits[-1]
        if target.filename.lower() == last.filename.lower():
            v = target  # 檔名相同，組合件會開到同一個檔名的這一版
        else:  # 開新版次會沿用舊檔案，要指到最早使用這個檔案的版次
            v = next(x for x in versions if x.file_id == last.file_id and x.filename == last.filename)
        return Used(v, target, state, ln.file_name)

    if ln.file_name:
        hits = [v for v in versions if v.filename.lower() == ln.file_name.lower()]
        if hits:
            return used(hits, "exact")
    elif len({v.filename.lower() for v in versions}) == 1:
        return Used(target, target, "only")
    at = _uploaded_at(parent)
    older = [v for v in versions if at and v.created_at and _aware(v.created_at) <= at]
    if older:
        return used(older, "missing" if ln.file_name else "inferred")
    return Used(target, target, "missing" if ln.file_name else "unknown", ln.file_name)


def _uses(u: Used | None) -> dict | None:
    """BOM 畫面的提醒：組合件還在使用舊檔名的零件。"""
    newer = u.newer if u else None
    if not newer:
        return None
    a, b = u.version, newer
    same_rev = a.revision == b.revision
    return {
        "used": a.label if same_rev else a.revision,
        "newer": b.label if same_rev else b.revision,
        "used_file": a.filename,
        "newer_file": b.filename,
        "inferred": u.state != "exact",
    }


def _node(ln: BomLine, level: int, parent_qty: float, path: str) -> dict:
    doc, part = ln.child_document, ln.child_part
    node = {
        "line_id": ln.id,
        "level": level,
        "path": path,
        "find_no": ln.find_no,
        "quantity": ln.quantity,
        "total_quantity": round(ln.quantity * parent_qty, 6),
        "unit": ln.unit,
        "note": ln.note,
        "source": ln.source,
        "kind": "document" if doc else "part" if part else "unresolved",
        "number": doc.full_number if doc else part.part_number if part else ln.raw_number,
        "name": doc.title if doc else part.name if part else ln.raw_name,
        "raw_number": ln.raw_number,
        "raw_name": ln.raw_name,
        "document": doc_brief(doc),
        "part": part_brief(part),
        "revision": None,
        "released": None,
        "vendor": part.vendor.name if part and part.vendor else "",
        "cycle": False,
        "has_bom": False,
        "uses": None,
        "children": [],
    }
    return node


def expand(
    db: Session,
    doc: Document,
    version: DocumentVersion | None = None,
    levels: int = 0,
    released_only: bool = False,
    as_of=None,
    on_used: Callable[[Used], None] | None = None,
) -> dict:
    """多階展開。levels=0 表示展開到底；released_only 時子組立只看發行版（給 ERP）；
    as_of 指定時子件取當時的發行版（版本比較用）。
    on_used 指定時子件取組合件實際使用的版本，並逐一回報（打包原檔用）。"""
    version = version or doc.latest_version

    def walk(v: DocumentVersion, level: int, parent_qty: float, ancestors: tuple[int, ...], prefix: str) -> list[dict]:
        out = []
        for i, ln in enumerate(v.bom_lines, start=1):
            seg = ln.find_no or str(i)
            node = _node(ln, level, parent_qty, f"{prefix}.{seg}" if prefix else seg)
            child = ln.child_document
            if child:
                ref = None if released_only or as_of is not None else referenced_version(ln, v)
                node["uses"] = _uses(ref)
                if on_used and ref:
                    on_used(ref)
                    sv = ref.version
                else:
                    sv = structure_version(child, released_only, as_of)
                node["revision"] = sv.revision if sv else (None if released_only else child.revision)
                node["released"] = bool(sv and sv.released_at)
                node["has_bom"] = bool(sv and sv.bom_lines)
                if child.id in ancestors:
                    node["cycle"] = True
                elif sv and sv.bom_lines and (levels == 0 or level < levels):
                    node["children"] = walk(sv, level + 1, node["total_quantity"], ancestors + (child.id,), node["path"])
            out.append(node)
        return out

    lines = walk(version, 1, 1.0, (doc.id,), "")
    return {
        "document": doc_brief(doc),
        "version_id": version.id,
        "version_label": version.label,
        "revision": version.revision,
        "number": number_with_revision(doc, version.revision),
        "released": bool(version.released_at),
        "editable": doc.state == DocState.in_work and version.id == doc.latest_version.id,
        "bom_source": version.bom_source,
        "bom_updated_at": version.bom_updated_at.isoformat() if version.bom_updated_at else None,
        "unresolved": sum(1 for n in iter_nodes(lines) if n["kind"] == "unresolved"),
        "outdated": len({n["document"]["id"] for n in iter_nodes(lines) if n["uses"]}),
        "lines": lines,
    }


def iter_nodes(lines: list[dict]):
    for n in lines:
        yield n
        yield from iter_nodes(n["children"])


def where_used(
    db: Session, document: Document | None = None, part: PurchasedPart | None = None, recursive: bool = True
) -> list[dict]:
    """哪些組立用到這份文件／外購件。只看每份組立的最新版本；recursive 時往上追到頂層。"""

    def parents(cond) -> list[dict]:
        rows = db.execute(
            select(BomLine, DocumentVersion)
            .join(DocumentVersion, BomLine.version_id == DocumentVersion.id)
            .where(cond)
            .options(selectinload(DocumentVersion.document).selectinload(Document.versions))
        ).all()
        found: "OrderedDict[int, dict]" = OrderedDict()
        for ln, v in rows:
            parent = v.document
            if parent.latest_version.id != v.id:
                continue
            entry = found.get(parent.id)
            if entry:
                entry["quantity"] += ln.quantity
                continue
            found[parent.id] = {
                **doc_brief(parent),
                "version_label": v.label,
                "version_released": bool(v.released_at),
                "quantity": ln.quantity,
                "unit": ln.unit,
                "used_in": [],
                "cycle": False,
            }
        return list(found.values())

    def climb(doc_id: int, ancestors: tuple[int, ...]) -> list[dict]:
        result = parents(BomLine.child_document_id == doc_id)
        for e in result:
            if e["id"] in ancestors:
                e["cycle"] = True
            elif recursive:
                e["used_in"] = climb(e["id"], ancestors + (e["id"],))
        return result

    if document is not None:
        return climb(document.id, (document.id,))
    if part is not None:
        result = parents(BomLine.child_part_id == part.id)
        if recursive:
            for e in result:
                e["used_in"] = climb(e["id"], (e["id"],))
        return result
    return []


# ---------------------------------------------------------------- 多階匯入：子組立


def lines_from_preview(preview: list[dict]) -> list[dict]:
    """preview_rows 的結果轉成 set_lines 的輸入。"""
    return [
        {
            "find_no": r["find_no"],
            "quantity": r["quantity"],
            "unit": r["unit"],
            "note": r["note"],
            "child_document_id": r["document"]["id"] if r["document"] else None,
            "child_part_id": r["part"]["id"] if r["part"] else None,
            "number": r["number"],
            "name": r["name"],
        }
        for r in preview
    ]


def _line_key(doc_id, part_id, number: str) -> tuple:
    if doc_id:
        return ("d", doc_id)
    if part_id:
        return ("p", part_id)
    return ("n", (number or "").upper())


def _bom_totals(items) -> dict[tuple, tuple[float, str]]:
    out: dict[tuple, tuple[float, str]] = {}
    for key, qty, unit in items:
        q, _ = out.get(key, (0.0, unit))
        out[key] = (q + float(qty), unit)
    return out


def bom_diff(current: list[BomLine], preview: list[dict]) -> dict:
    """目前的 BOM 與匯入內容的差異：新增、移除、數量或單位改變的項目數。"""
    old = _bom_totals((_line_key(ln.child_document_id, ln.child_part_id, ln.raw_number), ln.quantity, ln.unit) for ln in current)
    new = _bom_totals(
        (
            _line_key(r["document"]["id"] if r["document"] else None, r["part"]["id"] if r["part"] else None, r["number"]),
            r["quantity"],
            r["unit"],
        )
        for r in preview
    )
    changed = sum(1 for k in old.keys() & new.keys() if abs(old[k][0] - new[k][0]) > 1e-9 or old[k][1] != new[k][1])
    return {"added": len(new.keys() - old.keys()), "removed": len(old.keys() - new.keys()), "changed": changed}


SUB_STATUS_LABEL = {
    "missing": "找不到文件",
    "self": "就是這份文件",
    "locked": "不能修改",
    "new": "新增",
    "same": "相同",
    "diff": "有差異",
}


def _cycles(db: Session, parent: Document, child_id: int) -> bool:
    return child_id == parent.id or _would_cycle(db, parent, db.get(Document, child_id))


def plan_subassemblies(db: Session, top: Document, subs: list[dict], user: User) -> list[dict]:
    """多階匯入時每個子組立的處理方式。

    status：missing 找不到文件（或是外購件）、self 就是頂層文件、locked 已發行／被別人簽出／會循環、
    new 目前沒有 BOM（預設寫入）、same 與目前相同、diff 有差異（預設不寫入）。
    """
    out: list[dict] = []
    seen_docs: dict[int, str] = {}
    for sub in subs:
        res = resolve_number(db, str(sub.get("number") or ""), str(sub.get("name") or ""))
        preview = preview_rows(db, sub["rows"])
        entry = {
            "number": res.number or sub.get("number") or "",
            "name": sub.get("name") or res.name,
            "path": sub.get("path", ""),
            "document": doc_brief(res.document),
            "rows": preview,
            "unresolved": sum(1 for r in preview if not r["document"] and not r["part"]),
            "diff": None,
            "reason": "",
        }
        doc = res.document
        if not doc:
            entry["status"] = "missing"
            entry["reason"] = "是外購件，不是組立文件" if res.part else "PDM 裡沒有這個圖號的文件"
        elif doc.id == top.id:
            entry["status"], entry["reason"] = "self", "子組立就是匯入的這份文件"
        elif doc.id in seen_docs:
            entry["status"], entry["reason"] = "self", f"與 {seen_docs[doc.id]} 對應到同一份文件，只處理第一個"
        else:
            seen_docs[doc.id] = entry["number"]
            v = doc.latest_version
            current = list(v.bom_lines) if v else []
            diff = bom_diff(current, preview)
            entry["diff"] = diff
            reason = locked_reason(doc, user)
            if not reason:
                # 匯入後頂層會包含這個子組立，所以子件的 BOM 含頂層也算循環
                cyc = next(
                    (
                        r["document"]["number"]
                        for r in preview
                        if r["document"] and (_cycles(db, doc, r["document"]["id"]) or _cycles(db, top, r["document"]["id"]))
                    ),
                    None,
                )
                if cyc:
                    reason = f"{cyc} 會造成循環參照"
            if reason:
                entry["status"], entry["reason"] = "locked", reason
            elif not current:
                entry["status"] = "new"
            elif not any(diff.values()):
                entry["status"] = "same"
            else:
                entry["status"] = "diff"
        entry["default_selected"] = entry["status"] == "new"
        out.append(entry)
    return out


# ---------------------------------------------------------------- Excel 匯入


HEADER_ALIASES = {
    "find_no": ["ITEMNO", "ITEM", "ITEMNUMBER", "項次", "項目", "序號", "NO", "FINDNO"],
    "number": ["PARTNUMBER", "PARTNO", "PN", "料號", "圖號", "品號", "零件號碼", "零件編號", "NUMBER"],
    "name": ["DESCRIPTION", "名稱", "描述", "品名", "說明", "PARTNAME", "NAME", "TITLE"],
    "quantity": ["QTY", "QUANTITY", "數量", "用量"],
    "unit": ["單位", "UNIT", "UOM"],
    "note": ["備註", "REMARK", "REMARKS", "NOTE", "NOTES", "COMMENT"],
    "level": ["階層", "階次", "階", "LEVEL", "LVL", "BOMLEVEL"],
}


def _norm(h) -> str:
    return re.sub(r"[\s._:：。]", "", str(h or "")).upper()


def _match_header(cell) -> str | None:
    text = str(cell or "")
    parts = [text] + re.split(r"[/／、]", text)
    for p in parts:
        n = _norm(p)
        if not n:
            continue
        for key, aliases in HEADER_ALIASES.items():
            if n in aliases:
                return key
    return None


@dataclass
class ParseResult:
    rows: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    subassemblies: list[dict] = field(default_factory=list)
    top: str = ""


def _cell_text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def parse_excel(fp: BinaryIO | Path | str) -> ParseResult:
    """讀 SolidWorks／Inventor 匯出的 BOM Excel（第一個工作表），支援多階。

    階層依「階層／LEVEL」欄；沒有這欄時依項次的點數（1.2.3 是第 3 階）。
    第一階放 rows；有子行的行是子組立，它的直接子件放進 subassemblies。
    """
    from openpyxl import load_workbook

    try:
        wb = load_workbook(fp, read_only=True, data_only=True)
    except Exception:  # noqa: BLE001
        raise VersioningError(422, "無法讀取 Excel 檔（請使用 .xlsx 格式）")
    ws = wb.worksheets[0]
    result = ParseResult()
    cols: dict[str, int] = {}
    header_row = None
    all_rows = list(ws.iter_rows(values_only=True))
    wb.close()
    for idx, row in enumerate(all_rows[:30]):
        found = {}
        for ci, cell in enumerate(row):
            key = _match_header(cell)
            if key and key not in found:
                found[key] = ci
        if ("number" in found or "name" in found) and len(found) >= 2:
            cols, header_row = found, idx
            break
    if header_row is None:
        raise VersioningError(422, "找不到表頭：需要「料號／PART NUMBER」或「名稱／DESCRIPTION」欄位，以及數量等欄位")

    def get(row, key):
        ci = cols.get(key)
        return _cell_text(row[ci]) if ci is not None and ci < len(row) else ""

    top: list[dict] = []
    stack: list[dict] = []  # stack[i]：最近一行第 i+1 階
    for row in all_rows[header_row + 1 :]:
        if not row or all(c is None or str(c).strip() == "" for c in row):
            continue
        find_no, number, name = get(row, "find_no").strip().rstrip("."), get(row, "number"), get(row, "name")
        if not number and not name:
            continue
        level_text = get(row, "level")
        if "level" in cols and level_text:
            try:
                level = int(float(level_text))
            except ValueError:
                result.notes.append(f"項次 {find_no or '?'} 的階層「{level_text}」不是數字，略過")
                continue
        else:
            level = find_no.count(".") + 1 if find_no else 1
        if level < 1 or level > len(stack) + 1:
            result.notes.append(f"項次 {find_no or '?'}（{number or name}）找不到上一階，略過")
            continue
        qty_text = get(row, "quantity")
        try:
            qty = float(qty_text) if qty_text else 1.0
        except ValueError:
            result.notes.append(f"項次 {find_no or '?'} 的數量「{qty_text}」不是數字，以 1 計")
            qty = 1.0
        if qty.is_integer():
            qty = int(qty)
        node = {
            "path": find_no,
            "row": {
                "find_no": find_no.rsplit(".", 1)[-1] if find_no else "",
                "number": number,
                "name": name,
                "quantity": qty,
                "unit": get(row, "unit") or "PCS",
                "note": get(row, "note"),
            },
            "children": [],
        }
        if level == 1:
            top.append(node)
        else:
            stack[level - 2]["children"].append(node)
        del stack[level - 1 :]
        stack.append(node)

    result.rows = _rows_marking_assemblies(top)
    seen: dict[str, dict] = {}

    def walk(nodes: list[dict]) -> None:
        for n in nodes:
            if not n["children"]:
                continue
            r = n["row"]
            number = r["number"] or split_number_name(r["name"])[0]
            entry = {"number": number, "name": r["name"], "path": n["path"], "rows": _rows_marking_assemblies(n["children"])}
            key = (number or f"#{n['path']}").upper()
            if key in seen:
                if _row_signature(seen[key]["rows"]) != _row_signature(entry["rows"]):
                    result.notes.append(
                        f"子組立 {number} 在 BOM 中出現多次且內容不同，採用項次 {seen[key]['path'] or '?'} 的內容"
                    )
            else:
                seen[key] = entry
                result.subassemblies.append(entry)
            walk(n["children"])

    walk(top)
    if "quantity" not in cols:
        result.notes.append("沒有數量欄，數量一律以 1 計")
    return result


def _rows_marking_assemblies(nodes: list[dict]) -> list[dict]:
    return [{**n["row"], "is_assembly": bool(n["children"])} for n in nodes]


def _row_signature(rows: list[dict]) -> list[tuple]:
    return [(str(r["number"]).upper(), str(r["name"]), float(r["quantity"]), r["unit"]) for r in rows]


# ---------------------------------------------------------------- STEP 解析


def _decode_step_string(s: str) -> str:
    """STEP 字串：'' 代表單引號，\\X2\\…\\X0\\ 是 UTF-16 十六進位，\\X\\hh 是 ISO-8859-1。"""

    def x2(m):
        h = m.group(1)
        return "".join(chr(int(h[i : i + 4], 16)) for i in range(0, len(h) - len(h) % 4, 4))

    s = re.sub(r"\\X2\\([0-9A-Fa-f]*)\\X0\\", x2, s)
    s = re.sub(r"\\X4\\([0-9A-Fa-f]*)\\X0\\", lambda m: "".join(chr(int(m.group(1)[i : i + 8], 16)) for i in range(0, len(m.group(1)), 8)), s)
    s = re.sub(r"\\X\\([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), s)
    s = s.replace("\\S\\", "").replace("''", "'")
    return s


def _split_args(text: str) -> list:
    """拆開 STEP 參數（只處理到第一層；巢狀括號整段保留為字串）。"""
    args, buf, depth, in_str, i = [], [], 0, False, 0
    while i < len(text):
        c = text[i]
        if in_str:
            if c == "'":
                if i + 1 < len(text) and text[i + 1] == "'":
                    buf.append("''")
                    i += 2
                    continue
                in_str = False
            buf.append(c)
        elif c == "'":
            in_str = True
            buf.append(c)
        elif c == "(":
            depth += 1
            buf.append(c)
        elif c == ")":
            depth -= 1
            buf.append(c)
        elif c == "," and depth == 0:
            args.append("".join(buf).strip())
            buf = []
        else:
            buf.append(c)
        i += 1
    args.append("".join(buf).strip())
    return args


def _arg_str(a: str) -> str:
    if len(a) >= 2 and a[0] == "'" and a[-1] == "'":
        return _decode_step_string(a[1:-1])
    return ""


def _arg_ref(a: str) -> int | None:
    m = re.fullmatch(r"#(\d+)", a.strip())
    return int(m.group(1)) if m else None


def _step_entities(text: str):
    """逐一取出 DATA 區段的 #id=TYPE(args); 。字串裡的分號不會被誤判。"""
    m = re.search(r"\bDATA\s*;", text)
    if m:
        text = text[m.end() :]
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    buf, in_str = [], False
    for c in text:
        if c == "'":
            in_str = not in_str  # '' 會切換兩次，結果正確
        if c == ";" and not in_str:
            stmt = "".join(buf).strip()
            buf = []
            em = re.match(r"#(\d+)\s*=\s*([A-Z_][A-Z0-9_]*)\s*\((.*)\)\s*$", stmt, re.DOTALL)
            if em:
                yield int(em.group(1)), em.group(2), em.group(3)
            elif stmt.startswith("ENDSEC"):
                return
            continue
        buf.append(c)


def parse_step(data: bytes) -> ParseResult:
    """從組立 STEP（AP203／AP214／AP242）解析產品結構。

    PRODUCT → PRODUCT_DEFINITION_FORMATION → PRODUCT_DEFINITION 建立零件表，
    NEXT_ASSEMBLY_USAGE_OCCURRENCE 建立父子關係；同一子件出現幾次就是數量。
    """
    text = data.decode("utf-8", errors="replace")
    if "ISO-10303-21" not in text[:200]:
        raise VersioningError(422, "不是 STEP 檔（缺少 ISO-10303-21 檔頭）")
    products: dict[int, str] = {}
    formations: dict[int, int] = {}
    definitions: dict[int, int] = {}
    nauo: list[tuple[int, int]] = []
    for eid, etype, body in _step_entities(text):
        if etype == "PRODUCT":
            a = _split_args(body)
            pid, name = _arg_str(a[0]) if a else "", _arg_str(a[1]) if len(a) > 1 else ""
            products[eid] = (name or pid).strip()
        elif etype.startswith("PRODUCT_DEFINITION_FORMATION"):
            a = _split_args(body)
            ref = _arg_ref(a[2]) if len(a) > 2 else None
            if ref:
                formations[eid] = ref
        elif etype in ("PRODUCT_DEFINITION", "PRODUCT_DEFINITION_WITH_ASSOCIATED_DOCUMENTS"):
            a = _split_args(body)
            ref = _arg_ref(a[2]) if len(a) > 2 else None
            if ref:
                definitions[eid] = ref
        elif etype == "NEXT_ASSEMBLY_USAGE_OCCURRENCE":
            a = _split_args(body)
            parent, child = (_arg_ref(a[3]), _arg_ref(a[4])) if len(a) > 4 else (None, None)
            if parent and child:
                nauo.append((parent, child))

    def name_of(pd: int) -> str:
        return products.get(formations.get(definitions.get(pd, -1), -1), "") or f"#{pd}"

    result = ParseResult()
    if not nauo:
        if products:
            result.top = next(iter(products.values()))
        result.notes.append("STEP 檔沒有組立結構（可能是單一零件）")
        return result

    children_of: "OrderedDict[int, OrderedDict[int, int]]" = OrderedDict()
    child_set = set()
    for parent, child in nauo:
        children_of.setdefault(parent, OrderedDict())
        children_of[parent][child] = children_of[parent].get(child, 0) + 1
        child_set.add(child)
    tops = [p for p in children_of if p not in child_set]
    if not tops:
        raise VersioningError(422, "STEP 組立結構有循環，無法判斷頂層組立")
    top = tops[0]
    if len(tops) > 1:
        result.notes.append(f"檔案有 {len(tops)} 個頂層組立，只取第一個：{name_of(top)}")
    result.top = name_of(top)

    def rows_for(parent: int) -> list[dict]:
        rows = []
        for i, (child, count) in enumerate(children_of[parent].items(), start=1):
            number, name = split_number_name(name_of(child))
            rows.append(
                {
                    "find_no": str(i),
                    "number": number,
                    "name": name or name_of(child),
                    "quantity": count,
                    "unit": "PCS",
                    "note": "",
                    "is_assembly": child in children_of,
                }
            )
        return rows

    result.rows = rows_for(top)
    seen = {top}
    queue = [c for c in children_of[top] if c in children_of]
    while queue:
        sub = queue.pop(0)
        if sub in seen:
            continue
        seen.add(sub)
        number, name = split_number_name(name_of(sub))
        result.subassemblies.append({"number": number, "name": name or name_of(sub), "rows": rows_for(sub)})
        queue.extend(c for c in children_of[sub] if c in children_of)
    return result


# ---------------------------------------------------------------- 匯出 Excel、打包


KIND_LABEL = {"document": "文件", "part": "外購件", "unresolved": "未對應"}
DOC_TYPE_LABEL = {
    "model_3d": "3D 模型",
    "drawing_2d": "2D 圖面",
    "standard": "設計規範",
    "form": "文書表單",
    "catalog": "型錄",
    "calculation": "計算書",
    "other": "其他",
}


def export_excel(tree: dict, mode: str = "single", files: list[dict] | None = None, db: Session | None = None,
                 lang: str = "zh-TW", bilingual: bool = False) -> bytes:
    """BOM 樹輸出成 Excel。single 只輸出第一階；multi 輸出所有階（項次用 1.2.3 表示階層）。
    P84：lang 為 en／zh-CN 時表頭與名稱換成譯名（bilingual 時名稱後面多一欄譯名），缺確認譯名的標黃。"""
    from openpyxl import Workbook, load_workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    from app.services import i18n

    foreign = lang != "zh-TW"
    bilingual = bilingual and foreign
    tr = i18n.Translator(db, lang) if foreign else None

    def L(zh: str) -> str:
        return i18n.label(zh, lang, bilingual) if foreign else zh

    def nm(kind: str, ref: int | None, zh: str) -> tuple[str, bool]:
        if not foreign:
            return zh, False
        t, state = tr.resolve(kind, ref, zh) if ref else (zh, "missing")
        return (t if state != "missing" else ("" if bilingual else zh)), state == "missing"

    yellow = PatternFill("solid", fgColor=i18n.YELLOW)
    wb = Workbook()
    ws = wb.active
    ws.title = "BOM"
    doc = tree["document"]
    title = nm("document", doc["id"], doc["title"])[0] if foreign else doc["title"]
    if bilingual and title and title != doc["title"]:
        title = f"{title}／{doc['title']}"
    ws.append([f"BOM：{tree['number']} {title or doc['title']}", None, None, f"{L('版次')} {tree['revision']}",
               L("已發行") if tree["released"] else L("未發行")])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([])
    headers = [L(h) for h in ["階層", "項次", "圖號／料號", "名稱", "類型", "版次", "狀態", "數量", "累計數量", "單位", "供應商", "備註"]]
    if bilingual:
        headers.insert(4, f"{i18n.label('名稱', lang)} ({i18n.LANGS[lang]})")
    ws.append(headers)
    for c in ws[3]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor=pdf_brand.XLSX_HEAD)
    red = Font(color="C00000")
    nodes = list(iter_nodes(tree["lines"])) if mode == "multi" else tree["lines"]
    for n in nodes:
        if n["kind"] == "document":
            kind = DOC_TYPE_LABEL.get(n["document"]["doc_type"], "文件")
            state = "已發行" if n["released"] else "未發行"
        elif n["kind"] == "part":
            kind, state = "外購件", ""
        else:
            kind, state = "未對應", ""
        qty = n["quantity"]
        total = n["total_quantity"]
        ref = n["document"]["id"] if n["kind"] == "document" else n["part"]["id"] if n["kind"] == "part" else None
        name, missing = nm(n["kind"], ref, n["name"])
        names = [n["name"], name] if bilingual else [name]
        ws.append(
            [
                n["level"],
                n["path"] if mode == "multi" else (n["find_no"] or n["path"]),
                n["number"],
                *names,
                i18n.label(kind, lang) if foreign else kind,
                n["revision"] or "",
                i18n.label(state, lang) if foreign and state else state,
                int(qty) if float(qty).is_integer() else qty,
                int(total) if float(total).is_integer() else total,
                n["unit"],
                n["vendor"],
                n["note"] + ((" " + i18n.label("（循環參照）", lang)) if n["cycle"] else ""),
            ]
        )
        row = ws[ws.max_row]
        if missing:
            row[4 if bilingual else 3].fill = yellow
        if mode == "multi" and n["level"] > 1:
            row[2].alignment = Alignment(indent=(n["level"] - 1) * 2)
        if n["kind"] == "unresolved":
            for c in row:
                c.font = red
    widths = [6, 10, 22, 30, 10, 6, 8, 8, 10, 6, 16, 24]
    if bilingual:
        widths.insert(4, 34)
    for col, width in zip("ABCDEFGHIJKLM", widths):
        ws.column_dimensions[col].width = width
    ws.freeze_panes = "A4"
    if files is not None:
        fs = wb.create_sheet("檔案清單")
        fs.append(["圖號", "名稱", "類型", "版次", "狀態", "檔名（壓縮檔內）", "說明"])
        for c in fs[1]:
            c.font = Font(bold=True)
        for f in files:
            fs.append([f["number"], f["title"], DOC_TYPE_LABEL.get(f["doc_type"], ""), f["revision"], f["status"], f["path"], f.get("note", "")])
        for col, width in zip("ABCDEFG", [22, 30, 10, 6, 14, 50, 50]):
            fs.column_dimensions[col].width = width
    buf = io.BytesIO()
    wb.save(buf)
    data = buf.getvalue()
    load_workbook(io.BytesIO(data)).close()  # 確認輸出的檔案可以開啟
    return data


def _safe(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|]', "_", name).strip() or "file"


# CAD 原檔：組合件與工程圖依檔名找零件，改名就會找不到（或開到別處的舊版），所以打包時不能改檔名
CAD_SOURCE = re.compile(r"\.(sldprt|sldasm|slddrw|ipt|iam|idw|prt|asm|dwg)$", re.IGNORECASE)


class PackNames:
    """壓縮檔裡的檔名。CAD 原檔保留上傳時的檔名，其他檔案開頭加圖號。

    同名（Windows 不分大小寫）時，後面的檔案放進以圖號命名的子資料夾，檔名不變。
    """

    def __init__(self) -> None:
        self._used: set[str] = set()

    @staticmethod
    def file_name(filename: str, number: str | None, keep: bool = False) -> str:
        if keep or CAD_SOURCE.search(filename) or not number or filename.startswith(number):
            return filename
        return f"{number}_{filename}"

    def add(self, name: str, number: str | None, folder: str = "") -> tuple[str, bool]:
        """回傳（壓縮檔內的路徑, 是否與前面的檔案同名）。folder 指定時放在這個子資料夾裡。"""
        name = _safe(name)
        prefix = f"{folder}/" if folder else ""
        path = first = prefix + name
        k = 1
        while path.lower() in self._used:
            sub = _safe(number or "同名檔案")
            path = f"{prefix}{sub}/{name}" if k == 1 else f"{prefix}{sub}({k})/{name}"
            k += 1
        self._used.add(path.lower())
        return path, path != first

    def discard(self, path: str) -> None:
        self._used.discard(path.lower())


def duplicate_note(path: str) -> str:
    return "同名檔案，請確認組合件使用哪一個" if CAD_SOURCE.search(path) else "同名檔案，放在子資料夾"


NEWER_DIR = "較新版本"


@dataclass
class PackEntry:
    document: Document
    version: DocumentVersion
    folder: str = ""
    note: str = ""


def _drawings(db: Session, models: list[Document]) -> dict[str, list[Document]]:
    """和 3D 同圖號的 2D 圖面。"""
    bases = {d.doc_number for d in models if d.doc_type == DocType.model_3d and d.doc_number}
    out: dict[str, list[Document]] = {}
    if bases:
        for d in db.scalars(select(Document).where(Document.doc_type == DocType.drawing_2d, Document.doc_number.in_(bases))).all():
            out.setdefault(d.doc_number, []).append(d)
    return out


def _same_revision(d: Document, revision: str) -> DocumentVersion | None:
    same = [v for v in d.versions if v.revision == revision]
    return next((v for v in reversed(same) if v.released_at), same[-1] if same else None)


def _pack_latest(db: Session, doc: Document) -> tuple[dict, list[PackEntry]]:
    """每份文件取最新發行版，沒有才取最新版本（PDF 加浮水印、檢視者）。"""
    tree = expand(db, doc)
    docs: "OrderedDict[int, Document]" = OrderedDict([(doc.id, doc)])
    for n in iter_nodes(tree["lines"]):
        if n["document"] and n["document"]["id"] not in docs:
            docs[n["document"]["id"]] = db.get(Document, n["document"]["id"])
    for ds in _drawings(db, list(docs.values())).values():
        for d in ds:
            docs.setdefault(d.id, d)
    return tree, [PackEntry(d, structure_version(d)) for d in docs.values()]


def _pack_used(db: Session, doc: Document) -> tuple[dict, list[PackEntry]]:
    """原檔：最上層是組合件與它實際使用的零件版本，解壓縮後可以直接開；檔名不同的較新版本放子資料夾。"""
    root = structure_version(doc)
    top: "OrderedDict[int, PackEntry]" = OrderedDict([(root.id, PackEntry(doc, root))])
    newer: "OrderedDict[int, PackEntry]" = OrderedDict()
    pending: list[tuple[DocumentVersion, DocumentVersion]] = []

    def on_used(u: Used) -> None:
        v = u.version
        if v.id not in top:
            top[v.id] = PackEntry(v.document, v, note="；".join(x for x in ("組合件使用", u.note) if x))
        if u.newer:
            pending.append((u.newer, v))

    tree = expand(db, doc, root, on_used=on_used)
    seen: set[int] = set()
    while pending:
        v, old = pending.pop(0)
        if v.id in seen or v.id in top:
            continue
        seen.add(v.id)
        used = old.revision if old.revision != v.revision else old.label
        newer[v.id] = PackEntry(v.document, v, NEWER_DIR, f"較新版本，組合件使用的是 {used} 版")
        if v.bom_lines:  # 較新版的子組立可能用到上層沒有的零件

            def on_newer(u: Used, parent: DocumentVersion = v) -> None:
                x = u.version
                if x.id not in top and x.id not in newer:
                    newer[x.id] = PackEntry(x.document, x, NEWER_DIR, f"較新版本 {number_with_revision(parent.document, parent.revision)} 使用")
                if u.newer:
                    pending.append((u.newer, x))

            expand(db, v.document, v, on_used=on_newer)

    drawings = _drawings(db, [e.document for e in (*top.values(), *newer.values())])
    listed = {e.document.id for e in top.values()}
    for group in (top, newer):
        for e in list(group.values()):
            if e.document.doc_type != DocType.model_3d:
                continue
            for d in drawings.get(e.document.doc_number or "", []):
                if d.id in listed:
                    continue
                v = _same_revision(d, e.version.revision)
                note = ""
                if v is None and group is top:
                    v = structure_version(d)
                    note = f"沒有 {e.version.revision} 版的圖面，放 {v.revision} 版" if v else ""
                if v and v.id not in top and v.id not in newer:
                    group[v.id] = PackEntry(d, v, e.folder, note)
    return tree, [*top.values(), *newer.values()]


def pack(db: Session, doc: Document, user: "User | None" = None, originals: bool = False) -> tuple[Path, str]:
    """把整個 BOM 樹（含同號的 2D 圖面）的檔案打包成 zip，附 BOM.xlsx。回傳（暫存檔路徑, 下載檔名）。

    每份文件取最新發行版；沒有發行版的用最新版本，並在檔案清單標示「未發行」。
    P103：originals=True 時零件取組合件實際使用的版本，檔名不同的較新版本放「較新版本」子資料夾。
    P13：PDF 依設定蓋浮水印；originals=True（工程師以上）放無浮水印原檔。
    檔名：CAD 原檔保留上傳時的檔名（originals=True 時全部保留），組合件才找得到零件；其他檔案開頭加圖號。
    檢視者拿不到 CAD 原檔：改放 CAD Worker 轉出的 PDF，沒有 PDF 就不放並在清單註明。
    """
    from app.services import approval_stamp, watermark
    from app.storage import get_storage

    cfg = watermark.get(db)
    allowed = user is None or watermark.can_download_original(user)
    if originals and not allowed:
        raise VersioningError(403, "只有工程師與管理員可以打包原檔")

    tree, entries = _pack_used(db, doc) if originals else _pack_latest(db, doc)

    storage = get_storage()
    files: list[dict] = []
    names = PackNames()
    names.add("BOM.xlsx", None)
    tmp = tempfile.NamedTemporaryFile(prefix="pdm-pack-", suffix=".zip", delete=False)
    tmp.close()
    with zipfile.ZipFile(tmp.name, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
        for e in entries:
            d, v = e.document, e.version
            status = "已發行" if v.released_at else "未發行（最新版本）" if v is d.latest_version else "未發行"
            if d.state == DocState.obsolete:
                status = "作廢"
            number = number_with_revision(d, v.revision)
            src_key, src_name = v.file.storage_key, v.filename
            if not originals and not watermark.is_pdf(src_name) and not allowed:
                pdf = next((r for r in v.file.renditions if r.kind == "pdf"), None)
                if not pdf:
                    files.append(
                        {"number": number, "title": d.title, "doc_type": d.doc_type.value, "revision": v.revision,
                         "status": f"{status}；無權限下載原檔，未附檔", "path": "", "note": e.note}
                    )
                    continue
                src_key, src_name = pdf.rendition_file.storage_key, Path(v.filename).stem + ".pdf"
            path, duplicate = names.add(PackNames.file_name(src_name, number, keep=originals), number, e.folder)
            if duplicate:
                status = f"{status}；{duplicate_note(path)}"
            stamped = None
            wm = user is not None and cfg["enabled"] and cfg["apply"]["pack"]
            planned = approval_stamp.plan(db, d, v) if not originals and watermark.is_pdf(src_name) else None
            if not originals and watermark.is_pdf(src_name) and (wm or planned):
                try:
                    data = storage.read_bytes(src_key)
                    if planned:
                        data = approval_stamp.apply(db, d, v, data, planned)
                    stamped = watermark.apply_to(cfg, "pack", d, v, user, data) if wm else data
                except watermark.WatermarkError as err:
                    if not allowed:
                        files.append(
                            {"number": number, "title": d.title, "doc_type": d.doc_type.value, "revision": v.revision,
                             "status": f"{status}；無法加浮水印，未附檔", "path": "", "note": e.note}
                        )
                        names.discard(path)
                        continue
                    log.warning("打包時浮水印失敗，改放原檔：%s %s", number, err)
            if stamped is not None:
                zf.writestr(path, stamped)
            else:
                with zf.open(path, "w", force_zip64=True) as out:
                    for chunk in storage.open_stream(src_key):
                        out.write(chunk)
            files.append(
                {"number": number, "title": d.title, "doc_type": d.doc_type.value, "revision": v.revision,
                 "status": status, "path": path, "note": e.note}
            )
        zf.writestr("BOM.xlsx", export_excel(tree, "multi", files))
    return Path(tmp.name), f"{tree['number'] or doc.title}_pack.zip"


# ---------------------------------------------------------------- ERP 用的扁平結構


def erp_lines(tree: dict) -> list[dict]:
    def conv(n):
        return {
            "find_no": n["find_no"],
            "level": n["level"],
            "kind": n["kind"],
            "number": n["number"],
            "name": n["name"],
            "revision": n["revision"],
            "released": n["released"],
            "quantity": n["quantity"],
            "total_quantity": n["total_quantity"],
            "unit": n["unit"],
            "vendor": n["vendor"],
            "note": n["note"],
            "children": [conv(c) for c in n["children"]],
        }

    return [conv(n) for n in tree["lines"]]


def search_items(db: Session, q: str, limit: int = 20) -> list[dict]:
    """BOM 編輯用：同時搜尋文件與外購件。"""
    q = q.strip()
    if not q:
        return []
    like = f"%{q}%"
    docs = db.scalars(
        select(Document)
        .where(
            or_(Document.doc_number.ilike(like), Document.title.ilike(like)),
            Document.doc_type.in_([DocType.model_3d, DocType.drawing_2d]),
            Document.state != DocState.obsolete,
        )
        .options(selectinload(Document.versions))
        .order_by(Document.doc_number)
        .limit(limit)
    ).all()
    parts = db.scalars(
        select(PurchasedPart)
        .where(or_(PurchasedPart.part_number.ilike(like), PurchasedPart.name.ilike(like), PurchasedPart.model_no.ilike(like)))
        .order_by(PurchasedPart.part_number)
        .limit(limit)
    ).all()
    # 同號的 3D 與 2D 只列 3D
    seen: set[str] = set()
    items = []
    for d in sorted(docs, key=lambda d: DOC_TYPE_PRIORITY.index(d.doc_type)):
        if d.doc_number in seen:
            continue
        seen.add(d.doc_number)
        items.append({"kind": "document", **doc_brief(d)})
    items.sort(key=lambda x: x["number"])
    items += [{"kind": "part", **part_brief(p)} for p in parts]
    return items

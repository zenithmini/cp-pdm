"""版本差異與 ECN 變更摘要。差異一律由程式計算；AI 只負責把差異寫成中文說明草稿，不會直接寫入 ECN。"""

from sqlalchemy.orm import Session

from app.models import BomLine, ChangeNotice, Document, DocumentVersion, User
from app.services.ai.providers import AiError, ManualPrompt
from app.services.ai.run import run
from app.services.versioning import VersioningError


def _fmt_qty(q: float) -> str:
    return str(int(q)) if float(q).is_integer() else f"{q:g}"


def _line_key(ln: BomLine) -> tuple:
    if ln.child_document_id:
        return ("doc", ln.child_document_id)
    if ln.child_part_id:
        return ("part", ln.child_part_id)
    return ("raw", (ln.raw_number or ln.raw_name).strip().upper())


def _line_label(ln: BomLine) -> dict:
    if ln.child_document:
        return {"number": ln.child_document.doc_number or "", "name": ln.child_document.title}
    if ln.child_part:
        return {"number": ln.child_part.part_number, "name": ln.child_part.name}
    return {"number": ln.raw_number, "name": ln.raw_name}


def _bom_map(v: DocumentVersion | None) -> dict:
    out: dict = {}
    for ln in v.bom_lines if v else []:
        key = _line_key(ln)
        if key in out:  # 同一子件出現多行：數量合併
            out[key]["quantity"] += ln.quantity
        else:
            out[key] = {**_line_label(ln), "quantity": ln.quantity, "unit": ln.unit, "find_no": ln.find_no}
    return out


def diff_versions(doc: Document, v_from: DocumentVersion | None, v_to: DocumentVersion) -> dict:
    """兩個版本之間的差異：檔案、BOM 增刪與數量／單位變更。"""
    a, b = _bom_map(v_from), _bom_map(v_to)
    added = [b[k] for k in b if k not in a]
    removed = [a[k] for k in a if k not in b]
    changed = []
    for k in a.keys() & b.keys():
        if a[k]["quantity"] != b[k]["quantity"] or a[k]["unit"] != b[k]["unit"]:
            changed.append({**b[k], "from_quantity": a[k]["quantity"], "from_unit": a[k]["unit"]})
    sort = lambda rows: sorted(rows, key=lambda r: (r["number"], r["name"]))  # noqa: E731
    return {
        "document": {"id": doc.id, "number": doc.full_number, "title": doc.title},
        "from": _ver(v_from),
        "to": _ver(v_to),
        "file_changed": bool(v_from) and v_from.file_id != v_to.file_id,
        "filename_changed": bool(v_from) and v_from.filename != v_to.filename,
        "bom": {"added": sort(added), "removed": sort(removed), "changed": sort(changed)},
        "has_bom": bool(a or b),
    }


def _ver(v: DocumentVersion | None) -> dict | None:
    if not v:
        return None
    return {
        "id": v.id,
        "revision": v.revision,
        "label": v.label,
        "number": v.full_number,
        "filename": v.filename,
        "comment": v.comment,
        "released": bool(v.released_at),
        "created_at": v.created_at,
    }


def compare(doc: Document, from_id: int | None, to_id: int | None) -> dict:
    by_id = {v.id: v for v in doc.versions}
    if not doc.versions:
        raise VersioningError(404, "這份文件沒有版本")
    v_to = by_id.get(to_id) if to_id else doc.latest_version
    if not v_to:
        raise VersioningError(404, "找不到要比較的版本")
    if from_id:
        v_from = by_id.get(from_id)
        if not v_from:
            raise VersioningError(404, "找不到要比較的版本")
    else:
        earlier = [v for v in doc.versions if v.id < v_to.id]
        v_from = earlier[-1] if earlier else None
    return diff_versions(doc, v_from, v_to)


# ---------------------------------------------------------------- ECN 摘要


def _from_version(doc: Document, revision: str) -> DocumentVersion | None:
    """ECN 的舊版次：該版次最後一個已發行的版本，沒有就取該版次最後一個版本。"""
    same = [v for v in doc.versions if v.revision == revision]
    released = [v for v in same if v.released_at]
    return (released or same or [None])[-1]


def ecn_diffs(ecn: ChangeNotice) -> list[dict]:
    out = []
    for item in ecn.items:
        doc = item.document
        v_to = item.to_version or doc.latest_version
        v_from = _from_version(doc, item.from_revision) if item.from_revision else None
        if v_from and v_to and v_from.id == v_to.id:
            v_from = None
        d = diff_versions(doc, v_from, v_to) if v_to else None
        if d:
            d["new_comments"] = [
                f"{v.label}：{v.comment}" for v in doc.versions if v_from and v.id > v_from.id and v.id <= v_to.id and v.comment.strip()
            ]
        out.append(d)
    return [d for d in out if d]


def describe(diffs: list[dict]) -> str:
    """把差異寫成條列文字：沒有 AI 時直接當草稿，有 AI 時當作輸入。"""
    lines = []
    for d in diffs:
        head = f"■ {d['document']['number']} {d['document']['title']}"
        if d["from"]:
            head += f"（{d['from']['revision']} → {d['to']['revision']}）"
        lines.append(head)
        if d["file_changed"]:
            lines.append("  - 檔案已更新" + (f"（{d['from']['filename']} → {d['to']['filename']}）" if d["filename_changed"] else ""))
        elif d["from"]:
            lines.append("  - 檔案內容沒有變更")
        for r in d["bom"]["added"]:
            lines.append(f"  - BOM 新增：{r['number']} {r['name']} × {_fmt_qty(r['quantity'])} {r['unit']}")
        for r in d["bom"]["removed"]:
            lines.append(f"  - BOM 刪除：{r['number']} {r['name']}")
        for r in d["bom"]["changed"]:
            lines.append(
                f"  - BOM 數量變更：{r['number']} {r['name']} {_fmt_qty(r['from_quantity'])} {r['from_unit']} → {_fmt_qty(r['quantity'])} {r['unit']}"
            )
        for c in d.get("new_comments", []):
            lines.append(f"  - 簽入說明 {c}")
    return "\n".join(lines)


SYSTEM_SUMMARY = (
    "你是機械設計單位的工程變更助理。根據系統算出的差異與工程師的簽入說明，寫一段給審核者與製造單位看的 ECN 變更說明草稿。"
    "用繁體中文，依文件分段，條列變更內容與可能影響（例如需要更新的組立或庫存）；"
    "只根據提供的資料，不要編造沒有提到的尺寸或原因，不確定的地方寫「（請補充）」。"
)


def ecn_summary(db: Session, user: User, ecn: ChangeNotice) -> dict:
    diffs = ecn_diffs(ecn)
    facts = describe(diffs)
    out = {"diffs": diffs, "facts": facts, "draft": facts, "ai": False, "manual": None, "error": None}
    context = f"ECN：{ecn.number} {ecn.title}\n原因／說明：{ecn.description or '（未填）'}"
    if ecn.ecr:
        context += f"\n來源 ECR：{ecn.ecr.number} {ecn.ecr.title}；理由：{ecn.ecr.reason or '（未填）'}"
    parts = [{"kind": "text", "text": f"{context}\n\n系統計算的差異：\n{facts or '（沒有差異資料）'}\n\n請寫變更說明草稿。"}]
    try:
        result = run(db, user, "summary", SYSTEM_SUMMARY, parts, max_tokens=3000, data=["drawing", "change"])
        out.update(draft=result.text.strip() or facts, ai=True)
        db.commit()
    except ManualPrompt as m:
        from app.services.ai.qa import manual_payload

        out["manual"] = manual_payload(m, "summary", {"type": "ecn", "id": ecn.id})
    except AiError as e:
        if e.status_code != 409:  # 409 = AI 未開啟：直接用程式產生的條列
            out["error"] = e.message
    return out

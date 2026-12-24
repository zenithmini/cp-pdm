"""BOM 版次比較（P35）。

- 任兩個版本（同一組立的不同版次，或兩個不同組立）的多階 BOM 比較
- 子組立用「當時」的版次：比較的版本已發行時，子件取該版本發行時當時的發行版；未發行時同目前展開規則
- 結構比較：保留階層，以「父組立底下的子件身分」比對（文件／外購件／未對應料號），同一子件多行時數量加總
- 總量比較：全部展開後依子件彙總總數量（只比零件與外購件，不含有展開 BOM 的組立節點）
- 差異類型：新增、刪除、數量、換版、單位、項次或備註（細節，選擇性顯示）
"""

import io

from sqlalchemy.orm import Session

from app.models import ChangeNotice, Document, DocumentVersion, number_with_revision
from app.services import bom, pdf_brand
from app.services.versioning import VersioningError

CHANGE_LABEL = {"added": "新增", "removed": "刪除", "qty": "數量", "revision": "換版", "unit": "單位", "meta": "項次／備註"}
EPS = 1e-9


def _key(node: dict) -> str:
    if node["document"]:
        return f"d{node['document']['id']}"
    if node["part"]:
        return f"p{node['part']['id']}"
    return "n" + (node["raw_number"] or node["number"] or "").strip().upper()


def _as_of(v: DocumentVersion):
    return v.released_at


def side_header(doc: Document, v: DocumentVersion) -> dict:
    return {
        "document_id": doc.id,
        "version_id": v.id,
        "number": number_with_revision(doc, v.revision),
        "title": doc.title,
        "revision": v.revision,
        "label": f"{v.revision} 版" if v.released_at else f"{v.revision} 版・第 {v.iteration} 次修改",
        "released": bool(v.released_at),
        "released_at": v.released_at.isoformat() if v.released_at else None,
        "has_bom": bool(v.bom_lines),
    }


def _expand(db: Session, doc: Document, v: DocumentVersion, levels: int) -> list[dict]:
    return bom.expand(db, doc, v, levels, as_of=_as_of(v))["lines"]


def _group(nodes: list[dict]) -> dict[str, dict]:
    """同一層依子件身分分組：數量加總、項次與備註合併、下層合併。"""
    out: dict[str, dict] = {}
    for n in nodes:
        k = _key(n)
        g = out.get(k)
        if g is None:
            out[k] = {
                "node": n,
                "qty": float(n["quantity"]),
                "total": float(n["total_quantity"]),
                "unit": n["unit"],
                "revision": n["revision"],
                "find_no": [n["find_no"]] if n["find_no"] else [],
                "note": [n["note"]] if n["note"] else [],
                "children": list(n["children"]),
            }
        else:
            g["qty"] += float(n["quantity"])
            g["total"] += float(n["total_quantity"])
            if n["find_no"]:
                g["find_no"].append(n["find_no"])
            if n["note"]:
                g["note"].append(n["note"])
            g["children"].extend(n["children"])
    return out


def _side(g: dict | None) -> dict | None:
    if g is None:
        return None
    return {
        "quantity": round(g["qty"], 6),
        "total_quantity": round(g["total"], 6),
        "unit": g["unit"],
        "revision": g["revision"],
        "find_no": "、".join(g["find_no"]),
        "note": "；".join(g["note"]),
    }


def _display(db: Session, node: dict, revision: str | None) -> tuple[str, str]:
    if node["document"]:
        d = db.get(Document, node["document"]["id"])
        return (number_with_revision(d, revision) if revision and d.revision_in_number else (d.doc_number or d.title)), d.title
    return node["number"], node["name"]


def _changes(lg: dict | None, rg: dict | None, details: bool, qty_field: str) -> list[str]:
    if lg is None:
        return ["added"]
    if rg is None:
        return ["removed"]
    out = []
    if abs(lg[qty_field] - rg[qty_field]) > EPS:
        out.append("qty")
    if lg["node"]["document"] and lg["revision"] != rg["revision"]:
        out.append("revision")
    if lg["unit"] != rg["unit"]:
        out.append("unit")
    if details and (sorted(lg["find_no"]) != sorted(rg["find_no"]) or sorted(lg["note"]) != sorted(rg["note"])):
        out.append("meta")
    return out


def _row(db: Session, key: str, lg: dict | None, rg: dict | None, level: int, path: str, details: bool, qty_field: str) -> dict:
    g = rg or lg
    node = g["node"]
    number, name = _display(db, node, g["revision"])
    changes = _changes(lg, rg, details, qty_field)
    ls, rs = _side(lg), _side(rg)
    f = "quantity" if qty_field == "qty" else "total_quantity"
    delta = None
    if ls and rs:
        delta = round(rs[f] - ls[f], 6)
    elif rs:
        delta = rs[f]
    elif ls:
        delta = -ls[f]
    return {
        "key": path,
        "level": level,
        "kind": node["kind"],
        "document_id": node["document"]["id"] if node["document"] else None,
        "part_id": node["part"]["id"] if node["part"] else None,
        "number": number,
        "name": name,
        "status": "added" if lg is None else "removed" if rg is None else ("changed" if changes else "same"),
        "changes": changes,
        "left": ls,
        "right": rs,
        "delta": delta,
        "inner_changes": False,
        "children": [],
    }


def _merge_keys(left: dict, right: dict) -> list[str]:
    """右邊（新）的順序為主，刪除的項目插在它原本前一個項目之後。"""
    keys = list(right.keys())
    prev = None
    for k in left.keys():
        if k not in right:
            pos = keys.index(prev) + 1 if prev in keys else 0
            keys.insert(pos, k)
        prev = k
    return keys


def _tree(db: Session, lnodes: list[dict], rnodes: list[dict], level: int, prefix: str, details: bool) -> list[dict]:
    lg, rg = _group(lnodes), _group(rnodes)
    rows = []
    for k in _merge_keys(lg, rg):
        path = f"{prefix}>{k}" if prefix else k
        row = _row(db, path, lg.get(k), rg.get(k), level, path, details, "qty")
        lc = lg[k]["children"] if k in lg else []
        rc = rg[k]["children"] if k in rg else []
        if lc or rc:
            row["children"] = _tree(db, lc, rc, level + 1, path, details)
            row["inner_changes"] = any(c["status"] != "same" or c["inner_changes"] for c in row["children"])
        rows.append(row)
    return rows


def _leaves(nodes: list[dict]) -> list[dict]:
    out = []
    for n in bom.iter_nodes(nodes):
        if not n["children"]:
            out.append(n)
    return out


def _flat(db: Session, lnodes: list[dict], rnodes: list[dict], details: bool) -> list[dict]:
    lg, rg = _group(_leaves(lnodes)), _group(_leaves(rnodes))
    rows = [_row(db, k, lg.get(k), rg.get(k), 1, k, details, "total") for k in _merge_keys(lg, rg)]
    for r in rows:
        r["children"] = []
    return rows


def iter_rows(rows: list[dict]):
    for r in rows:
        yield r
        yield from iter_rows(r["children"])


def summary(rows: list[dict]) -> dict:
    out = {k: 0 for k in CHANGE_LABEL}
    changed = 0
    for r in iter_rows(rows):
        if r["changes"]:
            changed += 1
        for c in r["changes"]:
            out[c] += 1
    out["changed_rows"] = changed
    return out


def compare(db: Session, left_doc: Document, left_ver: DocumentVersion, right_doc: Document, right_ver: DocumentVersion,
            *, levels: int = 0, mode: str = "tree", details: bool = False) -> dict:
    if mode not in ("tree", "flat"):
        raise VersioningError(422, "mode 只能是 tree 或 flat")
    if levels < 0 or levels > 50:
        raise VersioningError(422, "levels 必須在 0～50")
    lnodes = _expand(db, left_doc, left_ver, 0 if mode == "flat" else levels)
    rnodes = _expand(db, right_doc, right_ver, 0 if mode == "flat" else levels)
    rows = _flat(db, lnodes, rnodes, details) if mode == "flat" else _tree(db, lnodes, rnodes, 1, "", details)
    return {
        "left": side_header(left_doc, left_ver),
        "right": side_header(right_doc, right_ver),
        "same_document": left_doc.id == right_doc.id,
        "mode": mode,
        "levels": levels,
        "details": details,
        "rows": rows,
        "summary": summary(rows),
        "labels": CHANGE_LABEL,
    }


# ---------------------------------------------------------------- ECN


def _from_version(doc: Document, revision: str) -> DocumentVersion | None:
    vs = [v for v in doc.versions if v.revision == revision]
    rel = [v for v in vs if v.released_at]
    return (rel or vs or [None])[-1]


def _changed_only(rows: list[dict]) -> list[dict]:
    out = []
    for r in iter_rows(rows):
        if r["changes"]:
            out.append({**r, "children": []})
    return out


def for_ecn(db: Session, ecn: ChangeNotice) -> dict:
    items = []
    for it in ecn.items:
        doc = it.document
        base = {"document_id": doc.id, "number": doc.full_number, "title": doc.title, "from_revision": it.from_revision}
        left = _from_version(doc, it.from_revision) if it.from_revision else None
        right = it.to_version
        if not left or not right:
            continue
        if not (left.bom_lines or right.bom_lines):
            continue
        tree = compare(db, doc, left, doc, right, levels=1, mode="tree")
        flat = compare(db, doc, left, doc, right, levels=0, mode="flat")
        items.append({**base, "left": tree["left"], "right": tree["right"], "summary": tree["summary"],
                      "rows": _changed_only(tree["rows"]), "flat_summary": flat["summary"], "flat_rows": _changed_only(flat["rows"])})
    return {"executed": ecn.executed_at is not None, "items": items}


# ---------------------------------------------------------------- 匯出


def _fmt_side(s: dict | None, field: str = "quantity"):
    return None if s is None else s[field]


def export_excel(result: dict) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    head_fill = PatternFill("solid", fgColor=pdf_brand.XLSX_HEAD)
    fills = {"added": PatternFill("solid", fgColor="E2EFDA"), "removed": PatternFill("solid", fgColor="FCE4D6"),
             "changed": PatternFill("solid", fgColor="FFF2CC")}
    qty_field = "total_quantity" if result["mode"] == "flat" else "quantity"
    heads = ["階層", "料號", "名稱", "舊數量", "新數量", "差額", "舊版次", "新版次", "單位", "變更", "舊項次", "新項次", "舊備註", "新備註"]

    def fill(ws, rows):
        ws.append(heads)
        for r in rows:
            ls, rs = r["left"], r["right"]
            ws.append([
                r["level"], ("  " * (r["level"] - 1)) + r["number"], r["name"],
                _fmt_side(ls, qty_field), _fmt_side(rs, qty_field), r["delta"],
                _fmt_side(ls, "revision"), _fmt_side(rs, "revision"),
                (rs or ls)["unit"] if (ls and rs and ls["unit"] == rs["unit"]) or not (ls and rs) else f"{ls['unit']}→{rs['unit']}",
                "、".join(CHANGE_LABEL[c] for c in r["changes"]) or ("內含變更" if r["inner_changes"] else ""),
                _fmt_side(ls, "find_no"), _fmt_side(rs, "find_no"), _fmt_side(ls, "note"), _fmt_side(rs, "note"),
            ])
            f = fills.get(r["status"])
            if f:
                for c in ws[ws.max_row]:
                    c.fill = f

    all_rows = list(iter_rows(result["rows"]))
    ws = wb.active
    ws.title = "差異"
    fill(ws, [r for r in all_rows if r["changes"]])
    ws2 = wb.create_sheet("完整對照")
    fill(ws2, all_rows)
    for sh in (ws, ws2):
        for c in sh[1]:
            c.font = Font(bold=True)
            c.fill = head_fill
        widths = [6, 26, 28, 9, 9, 9, 8, 8, 10, 16, 8, 8, 20, 20]
        for i, w in enumerate(widths):
            sh.column_dimensions[chr(65 + i)].width = w
        sh.freeze_panes = "A2"

    ws3 = wb.create_sheet("說明")
    left, right, s = result["left"], result["right"], result["summary"]
    info = [
        ("比較方式", "總量比較（全部展開依子件彙總）" if result["mode"] == "flat" else
         ("結構比較（只比第一階）" if result["levels"] == 1 else "結構比較（多階）")),
        ("舊（左）", f"{left['number']} {left['title']}（{left['label']}）"),
        ("新（右）", f"{right['number']} {right['title']}（{right['label']}）"),
        ("新增", s["added"]), ("刪除", s["removed"]), ("數量變更", s["qty"]), ("換版", s["revision"]), ("單位變更", s["unit"]),
        ("子組立版次", "已發行的版本以發行當時的子件發行版展開；未發行的版本以目前的最新發行版（沒有則最新版本）展開"),
    ]
    for k, v in info:
        ws3.append([k, v])
    ws3.column_dimensions["A"].width = 14
    ws3.column_dimensions["B"].width = 90
    for row in ws3.iter_rows():
        row[0].font = Font(bold=True)
        row[1].alignment = Alignment(wrap_text=True)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

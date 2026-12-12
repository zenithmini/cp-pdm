"""BOM 重量與成本彙總（P33）。

沿用 bom.expand() 的多階樹。最底層的子件：自製件取料號的重量與單價（手填或依材料估算），
外購件取重量與單價；有子件的組立＝子件加總（組立本身料號填的重量另外列出，給 CAD 量測值比對）。
只加總新台幣；其他幣別列為未換算。
"""

import io

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import Document, DocumentVersion, Item, PurchasedPart
from app.services import bom, materials

BASE_CURRENCY = "TWD"


def _r(v: float | None, n: int = 3) -> float | None:
    return None if v is None else round(v, n)


def rollup(db: Session, doc: Document, version: DocumentVersion | None = None) -> dict:
    tree = bom.expand(db, doc, version)
    nodes = list(bom.iter_nodes(tree["lines"]))
    doc_ids = {n["document"]["id"] for n in nodes if n["document"]}
    part_ids = {n["part"]["id"] for n in nodes if n["part"]}
    base_of = dict(db.execute(select(Document.id, Document.doc_number).where(Document.id.in_(doc_ids))).all()) if doc_ids else {}
    items = {
        i.number: i
        for i in db.scalars(select(Item).where(Item.number.in_(set(base_of.values()))).options(selectinload(Item.material_ref))).all()
    } if base_of else {}
    parts = {p.id: p for p in db.scalars(select(PurchasedPart).where(PurchasedPart.id.in_(part_ids))).all()} if part_ids else {}
    prices = materials.option_prices(db)

    missing_w: list[dict] = []
    missing_c: list[dict] = []
    foreign: dict[str, float] = {}
    cats = {"make": {"weight": 0.0, "cost": 0.0, "count": 0}, "buy": {"weight": 0.0, "cost": 0.0, "count": 0}}
    by_material: dict[str, dict] = {}

    def miss(lst: list, n: dict, reason: str):
        lst.append({"path": n["path"], "number": n["number"], "name": n["name"], "total_quantity": n["total_quantity"], "reason": reason})

    def leaf(n: dict) -> None:
        r = n["rollup"]
        if n["kind"] == "document":
            item = items.get(base_of.get(n["document"]["id"]))
            r["category"] = "make"
            if not item:
                miss(missing_w, n, "沒有料號主檔")
                miss(missing_c, n, "沒有料號主檔")
                return
            r["material"] = item.material
            r["heat_treatment"], r["surface_treatment"] = item.heat_treatment, item.surface_treatment
            if item.weight is not None:
                r["unit_weight"], r["weight_source"] = item.weight, "item"
            else:
                miss(missing_w, n, "料號未填重量")
            cost, src, note = materials.item_cost(item, prices)
            r["unit_cost"], r["cost_source"], r["cost_note"] = cost, src, note
            if cost is None:
                miss(missing_c, n, note)
        elif n["kind"] == "part":
            p = parts.get(n["part"]["id"])
            r["category"] = "buy"
            if p.weight is not None:
                r["unit_weight"], r["weight_source"] = p.weight, "part"
            else:
                miss(missing_w, n, "外購件未填重量")
            if p.unit_price is None:
                miss(missing_c, n, "外購件沒有單價")
            elif (p.currency or BASE_CURRENCY) != BASE_CURRENCY:
                r["cost_note"] = f"{p.currency} {p.unit_price:g}，未換算"
                foreign[p.currency] = foreign.get(p.currency, 0) + p.unit_price * n["total_quantity"]
                miss(missing_c, n, f"外幣（{p.currency}）未換算")
            else:
                r["unit_cost"], r["cost_source"] = p.unit_price, "part"
        else:
            miss(missing_w, n, "BOM 行未對應到文件或外購件")
            miss(missing_c, n, "BOM 行未對應到文件或外購件")

    def walk(n: dict) -> None:
        n["rollup"] = r = {
            "category": None, "material": "", "heat_treatment": "", "surface_treatment": "",
            "unit_weight": None, "weight_source": None, "weight_partial": False, "measured_weight": None,
            "unit_cost": None, "cost_source": None, "cost_partial": False, "cost_note": "",
        }
        if n["children"]:
            for c in n["children"]:
                walk(c)
            ws = [c["rollup"]["unit_weight"] for c in n["children"]]
            cs = [c["rollup"]["unit_cost"] for c in n["children"]]
            r["unit_weight"] = _r(sum(c["quantity"] * w for c, w in zip(n["children"], ws) if w is not None))
            r["unit_cost"] = _r(sum(c["quantity"] * v for c, v in zip(n["children"], cs) if v is not None), 2)
            r["weight_partial"] = any(w is None or c["rollup"]["weight_partial"] for c, w in zip(n["children"], ws))
            r["cost_partial"] = any(v is None or c["rollup"]["cost_partial"] for c, v in zip(n["children"], cs))
            r["weight_source"] = r["cost_source"] = "sum"
            item = items.get(base_of.get(n["document"]["id"])) if n["document"] else None
            r["measured_weight"] = item.weight if item else None
        else:
            leaf(n)
            tq = n["total_quantity"]
            cat = cats.get(r["category"]) if r["category"] else None
            if cat is not None:
                cat["count"] += 1
                if r["unit_weight"] is not None:
                    cat["weight"] += r["unit_weight"] * tq
                if r["unit_cost"] is not None:
                    cat["cost"] += r["unit_cost"] * tq
            if r["category"] == "make" and r["unit_weight"] is not None:
                key = r["material"] or ""
                g = by_material.setdefault(key, {"material": key, "weight": 0.0, "count": 0})
                g["weight"] += r["unit_weight"] * tq
                g["count"] += 1
        r["total_weight"] = _r(r["unit_weight"] * n["total_quantity"]) if r["unit_weight"] is not None else None
        r["total_cost"] = _r(r["unit_cost"] * n["total_quantity"], 2) if r["unit_cost"] is not None else None

    for n in tree["lines"]:
        walk(n)

    total_w = _r(sum(n["rollup"]["total_weight"] or 0 for n in tree["lines"]))
    total_c = _r(sum(n["rollup"]["total_cost"] or 0 for n in tree["lines"]), 2)
    make_w = sum(g["weight"] for g in by_material.values()) or 0
    mats = sorted(by_material.values(), key=lambda g: -g["weight"])
    for g in mats:
        g["weight"] = _r(g["weight"])
        g["share"] = round(g["weight"] / make_w, 4) if make_w else 0
    for c in cats.values():
        c["weight"], c["cost"] = _r(c["weight"]), _r(c["cost"], 2)
    own = items.get(doc.doc_number)
    return {
        **{k: tree[k] for k in ("document", "version_id", "version_label", "revision", "number", "released", "unresolved")},
        "lines": tree["lines"],
        "total_weight": total_w,
        "total_cost": total_c,
        "currency": BASE_CURRENCY,
        "measured_weight": own.weight if own else None,
        "weight_complete": not missing_w,
        "cost_complete": not missing_c,
        "categories": cats,
        "materials": mats,
        "missing_weight": missing_w,
        "missing_cost": missing_c,
        "foreign": [{"currency": k, "amount": round(v, 2)} for k, v in sorted(foreign.items())],
    }


SOURCE = {"item": "料號", "part": "外購件", "sum": "子件加總", "manual": "手填", "estimate": "估算"}
CATEGORY = {"make": "自製件", "buy": "外購件"}


def export_excel(data: dict) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "明細"
    ws.append(["項次", "階層", "圖號／料號", "名稱", "類型", "材質", "熱處理", "表面處理", "數量", "合計數量",
               "單重(kg)", "合計重(kg)", "重量來源", "單價(TWD)", "合計(TWD)", "成本來源", "說明"])
    for n in bom.iter_nodes(data["lines"]):
        r = n["rollup"]
        kind = "組立" if n["children"] else CATEGORY.get(r["category"] or "", "未對應")
        notes = [x for x in (r["cost_note"], "部分子件缺重量" if r["weight_partial"] else "", "部分子件缺成本" if r["cost_partial"] else "") if x]
        ws.append([n["path"], n["level"], n["number"], n["name"], kind, r["material"], r["heat_treatment"], r["surface_treatment"],
                   n["quantity"], n["total_quantity"], r["unit_weight"], r["total_weight"], SOURCE.get(r["weight_source"] or "", "缺"),
                   r["unit_cost"], r["total_cost"], SOURCE.get(r["cost_source"] or "", "缺"), "；".join(notes)])
    ws.append([])
    ws.append(["", "", "合計", "", "", "", "", "", "", "", None, data["total_weight"], "", None, data["total_cost"]])
    ws2 = wb.create_sheet("分類小計")
    ws2.append(["分類", "項數", "重量(kg)", "成本(TWD)"])
    for k, c in data["categories"].items():
        ws2.append([CATEGORY[k], c["count"], c["weight"], c["cost"]])
    ws2.append(["合計", None, data["total_weight"], data["total_cost"]])
    for f in data["foreign"]:
        ws2.append([f"外幣未換算（{f['currency']}）", None, None, f["amount"]])
    ws3 = wb.create_sheet("材料分佈")
    ws3.append(["材質", "項數", "重量(kg)", "佔自製件重量"])
    for g in data["materials"]:
        ws3.append([g["material"] or "未指定", g["count"], g["weight"], g["share"]])
        ws3.cell(ws3.max_row, 4).number_format = "0.0%"
    ws4 = wb.create_sheet("缺資料")
    ws4.append(["缺", "項次", "圖號／料號", "名稱", "合計數量", "原因"])
    for label, rows in (("重量", data["missing_weight"]), ("成本", data["missing_cost"])):
        for m in rows:
            ws4.append([label, m["path"], m["number"], m["name"], m["total_quantity"], m["reason"]])
    for sheet in wb.worksheets:
        for c in sheet[1]:
            c.font = Font(bold=True)
    ws.column_dimensions["C"].width = 18
    ws.column_dimensions["D"].width = 24
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

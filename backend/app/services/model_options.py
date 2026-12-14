"""機種選配 BOM（P48）。

- 機種（頂層組立）定義選配群組（單選／複選、必選）與選項；選項對應到 BOM 子件（圖號主體或外購件）
- 被任何選項對應到的子件是「受控子件」，只有選到對應選項的機台才會裝；其他子件是標準件，每台都有
- 選項之間的規則：requires 需要、excludes 不能同時選
- 機台凍結組態時只放入選到的子件，並快照當時的配置
"""

import io
import re
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    Document,
    Machine,
    OptionGroup,
    OptionItem,
    OptionRule,
    OptionValue,
    PurchasedPart,
    User,
    number_with_revision,
)
from app.services import audit, bom
from app.services.versioning import VersioningError

MODE = {"single": "單選", "multi": "複選"}
RULE = {"requires": "需要", "excludes": "不能同時選"}
CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9_\-]{0,31}$")


def fail(status: int, message: str):
    raise VersioningError(status, message)


def _num(v: float) -> float | int:
    return int(v) if float(v).is_integer() else round(v, 6)


# ---------------------------------------------------------------- 載入


def load_model(db: Session, doc_id: int) -> Document:
    d = db.get(Document, doc_id)
    if not d:
        fail(404, "找不到文件")
    return d


def groups(db: Session, model_id: int) -> list[OptionGroup]:
    return list(db.scalars(
        select(OptionGroup).where(OptionGroup.model_document_id == model_id).order_by(OptionGroup.seq, OptionGroup.id)
        .options(selectinload(OptionGroup.values).selectinload(OptionValue.items).selectinload(OptionItem.document),
                 selectinload(OptionGroup.values).selectinload(OptionValue.items).selectinload(OptionItem.part),
                 selectinload(OptionGroup.values).selectinload(OptionValue.rules).selectinload(OptionRule.target)
                 .selectinload(OptionValue.group))
    ).all())


def load_group(db: Session, gid: int) -> OptionGroup:
    g = db.get(OptionGroup, gid)
    if not g:
        fail(404, "找不到選配群組")
    return g


def load_value(db: Session, vid: int) -> OptionValue:
    v = db.get(OptionValue, vid)
    if not v:
        fail(404, "找不到選項")
    return v


def load_rule(db: Session, rid: int) -> OptionRule:
    r = db.get(OptionRule, rid)
    if not r:
        fail(404, "找不到規則")
    return r


def _values(gs: list[OptionGroup]) -> dict[int, OptionValue]:
    return {v.id: v for g in gs for v in g.values}


def label(v: OptionValue) -> str:
    return f"{v.group.name}：{v.name}"


# ---------------------------------------------------------------- 定義


def _code(raw) -> str:
    code = str(raw or "").strip().upper()
    if not CODE_RE.match(code):
        fail(422, "代碼只能用英文字母、數字、- 與 _，最多 32 字")
    return code


def _name(raw, what: str) -> str:
    name = str(raw or "").strip()
    if not name:
        fail(422, f"請填寫{what}名稱")
    return name[:100]


def _machines_of(db: Session, model_id: int) -> list[Machine]:
    return list(db.scalars(select(Machine).where(Machine.model_document_id == model_id)).all())


def machines_using(db: Session, model_id: int, value_ids: set[int]) -> list[Machine]:
    return [m for m in _machines_of(db, model_id) if value_ids & set(m.options or [])]


def _block_if_used(db: Session, model_id: int, value_ids: set[int], what: str) -> None:
    used = machines_using(db, model_id, value_ids)
    if used:
        serials = "、".join(sorted(m.serial for m in used)[:10])
        fail(409, f"{what}已經有 {len(used)} 台機台選用（{serials}），不能刪除")


def add_group(db: Session, user: User, model: Document, data: dict) -> OptionGroup:
    code = _code(data.get("code"))
    if db.scalar(select(OptionGroup.id).where(OptionGroup.model_document_id == model.id, OptionGroup.code == code)):
        fail(409, f"群組代碼 {code} 已經用過")
    mode = data.get("mode") or "single"
    if mode not in MODE:
        fail(422, "選擇方式只能是單選或複選")
    seq = max([g.seq for g in groups(db, model.id)] or [0]) + 1
    g = OptionGroup(model_document_id=model.id, code=code, name=_name(data.get("name"), "群組"), mode=mode,
                    required=bool(data.get("required")), note=(data.get("note") or "").strip()[:2000], seq=seq)
    db.add(g)
    db.flush()
    audit.log(db, user, "option_group_create", "document", model.id, code=code, name=g.name, mode=mode, required=g.required)
    return g


def update_group(db: Session, user: User, g: OptionGroup, data: dict) -> OptionGroup:
    if data.get("code") is not None:
        code = _code(data["code"])
        dup = db.scalar(select(OptionGroup.id).where(OptionGroup.model_document_id == g.model_document_id, OptionGroup.code == code,
                                                     OptionGroup.id != g.id))
        if dup:
            fail(409, f"群組代碼 {code} 已經用過")
        g.code = code
    if data.get("name") is not None:
        g.name = _name(data["name"], "群組")
    if data.get("mode") is not None:
        if data["mode"] not in MODE:
            fail(422, "選擇方式只能是單選或複選")
        if data["mode"] == "single" and sum(1 for v in g.values if v.is_default) > 1:
            fail(422, "單選群組只能有一個預設選項，請先取消多餘的預設")
        g.mode = data["mode"]
    if data.get("required") is not None:
        g.required = bool(data["required"])
    if data.get("note") is not None:
        g.note = data["note"].strip()[:2000]
    if data.get("seq") is not None:
        g.seq = int(data["seq"])
    db.flush()
    audit.log(db, user, "option_group_update", "document", g.model_document_id, code=g.code, fields=sorted(data))
    return g


def delete_group(db: Session, user: User, g: OptionGroup) -> None:
    _block_if_used(db, g.model_document_id, {v.id for v in g.values}, f"群組 {g.name} 的選項")
    audit.log(db, user, "option_group_delete", "document", g.model_document_id, code=g.code, name=g.name)
    db.delete(g)
    db.flush()


def _items(db: Session, raw: list[dict]) -> list[OptionItem]:
    out, seen = [], set()
    for i, x in enumerate(raw or [], 1):
        did, pid = x.get("document_id"), x.get("part_id")
        if bool(did) == bool(pid):
            fail(422, f"第 {i} 個對應子件要指定圖號或外購件其中一個")
        if did and not db.get(Document, did):
            fail(404, "找不到對應的文件")
        if pid and not db.get(PurchasedPart, pid):
            fail(404, "找不到對應的外購件")
        key = ("document", did) if did else ("part", pid)
        if key in seen:
            fail(422, "同一個子件重複對應")
        seen.add(key)
        q = x.get("quantity_override")
        if q is not None and q <= 0:
            fail(422, "覆寫數量要大於 0")
        out.append(OptionItem(document_id=did or None, part_id=pid or None, quantity_override=q))
    return out


def _set_default(g: OptionGroup, v: OptionValue) -> None:
    if g.mode == "single":
        for o in g.values:
            if o.id != v.id:
                o.is_default = False


def add_value(db: Session, user: User, g: OptionGroup, data: dict) -> OptionValue:
    code = _code(data.get("code"))
    if any(v.code == code for v in g.values):
        fail(409, f"選項代碼 {code} 已經用過")
    v = OptionValue(code=code, name=_name(data.get("name"), "選項"), is_default=bool(data.get("is_default")),
                    note=(data.get("note") or "").strip()[:2000], seq=max([x.seq for x in g.values] or [0]) + 1)
    v.items = _items(db, data.get("items") or [])
    g.values.append(v)
    db.flush()
    if v.is_default:
        _set_default(g, v)
    db.flush()
    audit.log(db, user, "option_value_create", "document", g.model_document_id, group=g.code, code=code, name=v.name,
              items=len(v.items))
    return v


def update_value(db: Session, user: User, v: OptionValue, data: dict) -> OptionValue:
    g = v.group
    if data.get("code") is not None:
        code = _code(data["code"])
        if any(o.code == code and o.id != v.id for o in g.values):
            fail(409, f"選項代碼 {code} 已經用過")
        v.code = code
    if data.get("name") is not None:
        v.name = _name(data["name"], "選項")
    if data.get("note") is not None:
        v.note = data["note"].strip()[:2000]
    if data.get("is_default") is not None:
        v.is_default = bool(data["is_default"])
        if v.is_default:
            _set_default(g, v)
    if data.get("items") is not None:
        v.items[:] = _items(db, data["items"])
    db.flush()
    audit.log(db, user, "option_value_update", "document", g.model_document_id, group=g.code, code=v.code, fields=sorted(data))
    return v


def delete_value(db: Session, user: User, v: OptionValue) -> None:
    g = v.group
    _block_if_used(db, g.model_document_id, {v.id}, f"選項 {v.name}")
    for r in db.scalars(select(OptionRule).where(OptionRule.target_value_id == v.id)):
        db.delete(r)
    audit.log(db, user, "option_value_delete", "document", g.model_document_id, group=g.code, code=v.code, name=v.name)
    g.values.remove(v)
    db.flush()


def add_rule(db: Session, user: User, v: OptionValue, data: dict) -> OptionRule:
    kind = data.get("kind")
    if kind not in RULE:
        fail(422, "規則只能是需要或不能同時選")
    t = db.get(OptionValue, data.get("target_value_id") or 0)
    if not t or t.group.model_document_id != v.group.model_document_id:
        fail(422, "規則的對象要是同一個機種的選項")
    if t.id == v.id:
        fail(422, "規則不能指向自己")
    if kind == "requires" and t.group_id == v.group_id and v.group.mode == "single":
        fail(422, "單選群組裡的選項不能互相需要")
    if any(r.kind == kind and r.target_value_id == t.id for r in v.rules):
        fail(409, "這條規則已經有了")
    r = OptionRule(kind=kind, target_value_id=t.id, note=(data.get("note") or "").strip()[:500])
    v.rules.append(r)
    db.flush()
    audit.log(db, user, "option_rule_create", "document", v.group.model_document_id, rule=f"{label(v)} {RULE[kind]} {label(t)}")
    return r


def delete_rule(db: Session, user: User, r: OptionRule) -> int:
    v = r.value
    model_id = v.group.model_document_id
    audit.log(db, user, "option_rule_delete", "document", model_id, rule=f"{label(v)} {RULE[r.kind]} {label(r.target)}")
    v.rules.remove(r)
    db.flush()
    return model_id


# ---------------------------------------------------------------- 配置


def defaults(gs: list[OptionGroup]) -> list[int]:
    return [v.id for g in gs for v in g.values if v.is_default]


def parse(gs: list[OptionGroup], raw) -> list[int]:
    """value id 清單，或 Excel／ERP 用的字串 `MOTOR=M15;GUARD=A,B`（代碼大小寫不分）。"""
    if raw is None:
        return defaults(gs)
    if isinstance(raw, str):
        raw = raw.strip()
        if not raw:
            return []
        by_code = {g.code: g for g in gs}
        ids = []
        for part in re.split(r"[;；\n]+", raw):
            if not part.strip():
                continue
            if "=" not in part:
                fail(422, f"選配格式要是「群組=選項」：{part.strip()}")
            gc, vals = part.split("=", 1)
            g = by_code.get(gc.strip().upper())
            if not g:
                fail(422, f"找不到選配群組 {gc.strip()}")
            for vc in re.split(r"[,，、]+", vals):
                if not vc.strip():
                    continue
                v = next((x for x in g.values if x.code == vc.strip().upper()), None)
                if not v:
                    fail(422, f"群組 {g.code} 沒有選項 {vc.strip()}")
                ids.append(v.id)
        return list(dict.fromkeys(ids))
    try:
        return list(dict.fromkeys(int(x) for x in raw))
    except (TypeError, ValueError):
        fail(422, "選配格式不正確")


def validate(gs: list[OptionGroup], ids: list[int]) -> list[str]:
    vals = _values(gs)
    errors = []
    unknown = [i for i in ids if i not in vals]
    if unknown:
        errors.append("有選項不屬於這個機種")
    chosen = {i for i in ids if i in vals}
    for g in gs:
        picked = [v for v in g.values if v.id in chosen]
        if g.required and not picked:
            errors.append(f"「{g.name}」必須選一個")
        if g.mode == "single" and len(picked) > 1:
            errors.append(f"「{g.name}」只能選一個（選了 {'、'.join(v.name for v in picked)}）")
    for i in sorted(chosen):
        v = vals[i]
        for r in v.rules:
            if r.kind == "requires" and r.target_value_id not in chosen:
                errors.append(f"選了「{label(v)}」需要「{label(r.target)}」{('（' + r.note + '）') if r.note else ''}")
            if r.kind == "excludes" and r.target_value_id in chosen:
                errors.append(f"「{label(v)}」和「{label(r.target)}」不能同時選{('（' + r.note + '）') if r.note else ''}")
    return errors


def snapshot(gs: list[OptionGroup], ids: list[int]) -> list[dict]:
    chosen = set(ids)
    return [{"value_id": v.id, "group_code": g.code, "group_name": g.name, "code": v.code, "name": v.name}
            for g in gs for v in g.values if v.id in chosen]


def snapshot_text(snap: list[dict] | None) -> str:
    """配置的文字：`MOTOR=M15;GUARD=A,B`（給 Excel 與 ERP）。"""
    by = defaultdict(list)
    for x in snap or []:
        by[x["group_code"]].append(x["code"])
    return ";".join(f"{g}={','.join(v)}" for g, v in by.items())


def _key(n: dict) -> tuple | None:
    if n.get("document"):
        return ("document", n["document"]["id"])
    if n.get("part"):
        return ("part", n["part"]["id"])
    return None


def controlled(gs: list[OptionGroup]) -> dict[tuple, list[tuple[int, float | None]]]:
    out: dict[tuple, list] = defaultdict(list)
    for g in gs:
        for v in g.values:
            for it in v.items:
                key = ("document", it.document_id) if it.document_id else ("part", it.part_id)
                out[key].append((v.id, it.quantity_override))
    return out


def apply(lines: list[dict], gs: list[OptionGroup], ids: list[int]) -> list[dict]:
    """把多階展開結果套上配置：沒選到的受控子件連同子樹移除；有覆寫數量的改數量並重算子樹總數。"""
    if not gs:
        return lines
    ctl = controlled(gs)
    chosen = set(ids)

    def walk(nodes: list[dict], parent_total: float) -> list[dict]:
        out = []
        for n in nodes:
            key = _key(n)
            if key in ctl:
                hits = [q for vid, q in ctl[key] if vid in chosen]
                if not hits:
                    continue
                override = next((q for q in hits if q is not None), None)
                if override is not None:
                    n = {**n, "quantity": override, "option_quantity": True}
            n = {**n, "total_quantity": round(n["quantity"] * parent_total, 6)}
            n["children"] = walk(n["children"], n["total_quantity"])
            out.append(n)
        return out

    return walk(lines, 1.0)


def model_version(model: Document):
    v = bom.structure_version(model)
    if not v or not v.bom_lines:
        fail(422, "這份文件沒有 BOM")
    return v


def check(db: Session, model: Document, gs: list[OptionGroup] | None = None) -> list[dict]:
    gs = groups(db, model.id) if gs is None else gs
    out = []
    if not gs:
        return out
    v = bom.structure_version(model)
    keys = set()
    if v and v.bom_lines:
        keys = {_key(n) for n in bom.iter_nodes(bom.expand(db, model, v)["lines"])}
    for g in gs:
        if not g.values:
            out.append({"level": "warning", "message": f"「{g.name}」還沒有選項"})
        if g.required and g.values and not any(x.is_default for x in g.values):
            out.append({"level": "info", "message": f"「{g.name}」是必選但沒有預設選項，登記機台時一定要選"})
        if g.mode == "single":
            seen: dict[tuple, str] = {}
            for x in g.values:
                for it in x.items:
                    k = ("document", it.document_id) if it.document_id else ("part", it.part_id)
                    if k in seen:
                        out.append({"level": "warning", "message": f"「{g.name}」的選項 {seen[k]} 和 {x.name} 對應到同一個子件 {_item_number(it)}"})
                    seen[k] = x.name
        for x in g.values:
            if not x.items:
                out.append({"level": "info", "message": f"「{label(x)}」沒有對應子件（只記錄配置，不影響 BOM）"})
            for it in x.items:
                k = ("document", it.document_id) if it.document_id else ("part", it.part_id)
                if keys and k not in keys:
                    out.append({"level": "warning", "message": f"「{label(x)}」對應的 {_item_number(it)} 不在機種目前的 BOM 裡"})
            for r in x.rules:
                if r.kind == "requires" and any(o.kind == "excludes" and o.target_value_id == r.target_value_id for o in x.rules):
                    out.append({"level": "error", "message": f"「{label(x)}」同時需要又不能同時選「{label(r.target)}」"})
                if r.kind == "requires" and any(o.kind == "excludes" and o.target_value_id == x.id for o in r.target.rules):
                    out.append({"level": "error", "message": f"「{label(x)}」需要「{label(r.target)}」，但後者不能和它同時選"})
    if v is None or not v.bom_lines:
        out.append({"level": "warning", "message": "機種還沒有 BOM，選配只會記錄在機台上"})
    return out


def _item_number(it: OptionItem) -> str:
    return it.document.doc_number if it.document else it.part.part_number


def _item_out(it: OptionItem) -> dict:
    if it.document:
        return {"id": it.id, "kind": "document", "target_id": it.document_id, "number": it.document.doc_number,
                "name": it.document.title, "quantity_override": it.quantity_override, "link": f"/documents/{it.document_id}"}
    return {"id": it.id, "kind": "part", "target_id": it.part_id, "number": it.part.part_number, "name": it.part.name,
            "quantity_override": it.quantity_override, "link": f"/parts/{it.part_id}"}


def usage(db: Session, model_id: int) -> dict[int, dict]:
    out: dict[int, dict] = defaultdict(lambda: {"shipped": 0, "building": 0, "total": 0})
    for m in _machines_of(db, model_id):
        for vid in m.options or []:
            u = out[vid]
            u["total"] += 1
            if m.status in ("shipped", "building"):
                u[m.status] += 1
    return out


def out(db: Session, model: Document) -> dict:
    gs = groups(db, model.id)
    use = usage(db, model.id)
    machines = _machines_of(db, model.id)
    return {
        "model": {"id": model.id, "doc_number": model.doc_number, "title": model.title},
        "groups": [{
            "id": g.id, "code": g.code, "name": g.name, "mode": g.mode, "mode_label": MODE[g.mode], "required": g.required,
            "note": g.note, "seq": g.seq,
            "values": [{
                "id": v.id, "code": v.code, "name": v.name, "is_default": v.is_default, "note": v.note,
                "items": [_item_out(it) for it in v.items],
                "rules": [{"id": r.id, "kind": r.kind, "kind_label": RULE[r.kind], "target_value_id": r.target_value_id,
                           "target": label(r.target), "note": r.note} for r in v.rules],
                "usage": dict(use.get(v.id, {"shipped": 0, "building": 0, "total": 0})),
            } for v in g.values],
        } for g in gs],
        "defaults": defaults(gs),
        "checks": check(db, model, gs),
        "machines": len(machines),
        "machines_without_options": sum(1 for m in machines if not m.options) if gs else 0,
    }


def candidates(db: Session, model: Document) -> list[dict]:
    """可以對應到選項的子件：第一、二階的子組立、零件與外購件。"""
    v = model_version(model)
    tree = bom.expand(db, model, v, levels=2)
    gs = groups(db, model.id)
    mapped: dict[tuple, list[str]] = defaultdict(list)
    for g in gs:
        for x in g.values:
            for it in x.items:
                mapped[("document", it.document_id) if it.document_id else ("part", it.part_id)].append(label(x))
    out, seen = [], set()
    for n in bom.iter_nodes(tree["lines"]):
        key = _key(n)
        if not key or key in seen:
            continue
        seen.add(key)
        d = n.get("document")
        out.append({"kind": key[0], "id": key[1], "number": (d["base_number"] if d else n["part"]["number"]) or n["number"],
                    "name": n["name"], "level": n["level"], "path": n["path"], "quantity": _num(n["quantity"]), "unit": n["unit"],
                    "has_bom": n.get("has_bom", False), "mapped": mapped.get(key, [])})
    return out


def _flat(lines: list[dict]) -> list[dict]:
    return [{"path": n["path"], "level": n["level"], "kind": n["kind"], "number": n["number"], "name": n["name"],
             "revision": n.get("revision"), "quantity": _num(n["quantity"]), "total_quantity": _num(n["total_quantity"]),
             "unit": n["unit"], "key": _key(n)} for n in bom.iter_nodes(lines)]


def preview(db: Session, model: Document, raw) -> dict:
    gs = groups(db, model.id)
    ids = parse(gs, raw)
    errors = validate(gs, ids)
    v = model_version(model)
    full = bom.expand(db, model, v)
    conf = apply(full["lines"], gs, ids)
    kept = {(x["path"]): x for x in _flat(conf)}
    ctl = controlled(gs)
    rows = []
    for x in _flat(full["lines"]):
        k = kept.get(x["path"])
        status = "removed" if not k else "changed" if k["quantity"] != x["quantity"] else "kept"
        rows.append({**{kk: vv for kk, vv in x.items() if kk != "key"}, "option": x["key"] in ctl, "status": status,
                     "configured_quantity": k["quantity"] if k else None,
                     "configured_total": k["total_quantity"] if k else None})
    return {
        "values": ids,
        "snapshot": snapshot(gs, ids),
        "text": snapshot_text(snapshot(gs, ids)),
        "errors": errors,
        "number": number_with_revision(model, v.revision),
        "lines": rows,
        "counts": {"total": len(rows), "kept": sum(1 for r in rows if r["status"] != "removed"),
                   "removed": sum(1 for r in rows if r["status"] == "removed"),
                   "changed": sum(1 for r in rows if r["status"] == "changed")},
    }


def export_bom(db: Session, model: Document, raw) -> bytes:
    from openpyxl import Workbook

    from app.services.ecn_effectivity import _sheet

    p = preview(db, model, raw)
    wb = Workbook()
    rows = [[r["path"], r["level"], r["number"], r["name"], r["revision"] or "", r["configured_quantity"], r["configured_total"], r["unit"],
             "選配" if r["option"] else ""] for r in p["lines"] if r["status"] != "removed"]
    _sheet(wb, "配置BOM", ["項次", "階層", "圖號／料號", "名稱", "版次", "數量", "總數", "單位", "選配件"], rows,
           [10, 6, 20, 30, 6, 8, 8, 6, 8], first=True)
    _sheet(wb, "配置", ["群組", "選項代碼", "選項"], [[s["group_name"], s["code"], s["name"]] for s in p["snapshot"]], [20, 14, 30])
    if p["errors"]:
        _sheet(wb, "規則錯誤", ["錯誤"], [[e] for e in p["errors"]], [80])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

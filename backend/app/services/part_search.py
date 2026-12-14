"""相似零件搜尋（P49）。

- 零件族（軸、軸套、法蘭、平板……）定義參數範本；料號填參數後可以用範圍搜尋（外徑 18～22、長度 140～160、S45C）
- 參數可以從料號 3D 文件的外框尺寸帶入（範本欄位的 bbox：由大到小第幾個尺寸），零件族可依品名關鍵字建議
- 拿 3D 檔找相似件：庫內模型、上傳 STL（伺服器即時計算，不保存）或瀏覽器算好的 STEP／glTF 外形特徵，比對整個庫
"""

import io
import math
import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import DocState, DocType, Document, DocumentVersion, GeometrySignature, Item, ItemFamily, ItemStatus, User
from app.services import audit, reuse
from app.services.ai.similar import (
    MAX_LAZY,
    ensure_stl,
    geometry_distance,
    parse_stl,
    signature_from_triangles,
    validate_signature,
)
from app.services.versioning import VersioningError

FIELD_TYPES = {"number": "數字", "select": "選單", "text": "文字"}
CODE_RE = re.compile(r"^[A-Z][A-Z0-9_-]{0,31}$")
KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,15}$")
NEAR_PCT = 0.10  # 範圍外但偏差 10% 以內：列在「接近的料號」
MAX_STL_UPLOAD = 50 * 1024 * 1024


def fail(status: int, msg: str):
    raise VersioningError(status, msg)


# ---------------------------------------------------------------- 零件族


def _clean_fields(raw) -> list[dict]:
    if not isinstance(raw, list):
        fail(422, "參數範本格式錯誤")
    out, keys = [], set()
    for i, f in enumerate(raw, start=1):
        if not isinstance(f, dict):
            fail(422, f"第 {i} 個參數格式錯誤")
        key = str(f.get("key") or "").strip()
        label = str(f.get("label") or "").strip()
        ftype = f.get("type") or "number"
        if not KEY_RE.match(key):
            fail(422, f"第 {i} 個參數的代號「{key}」不合規則（英文字母開頭，最多 16 個英數字）")
        if key.upper() in keys:
            fail(422, f"參數代號 {key} 重複")
        keys.add(key.upper())
        if not label:
            fail(422, f"參數 {key} 沒有名稱")
        if ftype not in FIELD_TYPES:
            fail(422, f"參數 {key} 的型別只能是數字、選單或文字")
        bbox = f.get("bbox")
        if bbox in ("", None) or ftype != "number":
            bbox = None
        elif bbox not in (0, 1, 2):
            fail(422, f"參數 {key} 的外框對應只能是第 1～3 大的尺寸")
        item = {"key": key, "label": label[:40], "unit": str(f.get("unit") or "").strip()[:16], "type": ftype,
                "required": bool(f.get("required")), "bbox": bbox}
        if ftype == "select":
            opts = [str(o).strip() for o in (f.get("options") or []) if str(o).strip()]
            if not opts:
                fail(422, f"選單參數 {key} 至少要有一個選項")
            if len(set(opts)) != len(opts):
                fail(422, f"選單參數 {key} 的選項重複")
            item["options"] = opts
        out.append(item)
    return out


def _keywords(text: str) -> str:
    parts = [p.strip() for p in re.split(r"[,，、;\s]+", text or "") if p.strip()]
    return ",".join(dict.fromkeys(parts))[:255]


def _family_stats(db: Session) -> dict[int, dict]:
    stats: dict[int, dict] = {}
    for it in db.scalars(select(Item).where(Item.family_id.is_not(None), Item.status != ItemStatus.inactive)).all():
        s = stats.setdefault(it.family_id, {"items": 0, "complete": 0})
        s["items"] += 1
        if not missing_params(it.family, it.params or {}):
            s["complete"] += 1
    return stats


def family_brief(f: ItemFamily | None) -> dict | None:
    return {"id": f.id, "code": f.code, "name": f.name, "active": f.active} if f else None


def family_out(f: ItemFamily, stats: dict | None = None) -> dict:
    s = (stats or {}).get(f.id, {"items": 0, "complete": 0})
    return {
        "id": f.id, "code": f.code, "name": f.name, "description": f.description, "keywords": f.keywords,
        "fields": f.fields or [], "seq": f.seq, "active": f.active, "item_count": s["items"], "complete_count": s["complete"],
    }


def families(db: Session, active_only: bool = False) -> list[dict]:
    stmt = select(ItemFamily).order_by(ItemFamily.seq, ItemFamily.id)
    if active_only:
        stmt = stmt.where(ItemFamily.active.is_(True))
    stats = _family_stats(db)
    return [family_out(f, stats) for f in db.scalars(stmt).all()]


def overview(db: Session) -> dict:
    total = db.scalar(select(func.count()).select_from(Item).where(Item.status != ItemStatus.inactive)) or 0
    classified = db.scalar(select(func.count()).select_from(Item).where(Item.status != ItemStatus.inactive, Item.family_id.is_not(None))) or 0
    return {"families": families(db), "items": total, "classified": classified, "unclassified": total - classified}


def load_family(db: Session, fid: int) -> ItemFamily:
    f = db.get(ItemFamily, fid)
    if not f:
        fail(404, "找不到零件族")
    return f


def _check_code(db: Session, code: str, exclude: int | None = None) -> str:
    code = (code or "").strip().upper()
    if not CODE_RE.match(code):
        fail(422, "代碼要用英文大寫開頭，最多 32 個英數字")
    stmt = select(ItemFamily.id).where(ItemFamily.code == code)
    if exclude:
        stmt = stmt.where(ItemFamily.id != exclude)
    if db.scalar(stmt):
        fail(409, f"零件族代碼 {code} 已經存在")
    return code


def add_family(db: Session, user: User, data: dict) -> ItemFamily:
    name = (data.get("name") or "").strip()
    if not name:
        fail(422, "請填寫零件族名稱")
    seq = db.scalar(select(func.max(ItemFamily.seq))) or 0
    f = ItemFamily(code=_check_code(db, data.get("code")), name=name[:100], description=(data.get("description") or "").strip(),
                   keywords=_keywords(data.get("keywords", "")), fields=_clean_fields(data.get("fields") or []),
                   seq=seq + 1, active=True)
    db.add(f)
    db.flush()
    audit.log(db, user, "item_family_create", "item_family", f.id, code=f.code, name=f.name)
    return f


def update_family(db: Session, user: User, f: ItemFamily, data: dict) -> ItemFamily:
    before = family_out(f)
    if "code" in data:
        f.code = _check_code(db, data["code"], f.id)
    if "name" in data:
        name = (data["name"] or "").strip()
        if not name:
            fail(422, "請填寫零件族名稱")
        f.name = name[:100]
    if "description" in data:
        f.description = (data["description"] or "").strip()
    if "keywords" in data:
        f.keywords = _keywords(data["keywords"])
    if "fields" in data:
        f.fields = _clean_fields(data["fields"])
    if "active" in data:
        f.active = bool(data["active"])
    if "seq" in data and data["seq"] is not None:
        f.seq = int(data["seq"])
    after = family_out(f)
    changed = [k for k in ("code", "name", "description", "keywords", "fields", "active", "seq") if before[k] != after[k]]
    if changed:
        audit.log(db, user, "item_family_update", "item_family", f.id, code=f.code, changed=changed)
    return f


def delete_family(db: Session, user: User, f: ItemFamily) -> None:
    n = db.scalar(select(func.count()).select_from(Item).where(Item.family_id == f.id)) or 0
    if n:
        fail(409, f"零件族「{f.name}」有 {n} 個料號使用，不能刪除；可以改成停用")
    audit.log(db, user, "item_family_delete", "item_family", f.id, code=f.code, name=f.name)
    db.delete(f)


# ---------------------------------------------------------------- 料號參數


def _num(v):
    if isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def fmt(v) -> str:
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def parse_params_text(text: str) -> dict:
    """「D=20;L=150;KEY=單鍵槽」→ dict（Excel 匯入用）。"""
    out = {}
    for part in re.split(r"[;；\n]+", text or ""):
        if not part.strip():
            continue
        if "=" not in part:
            fail(422, f"參數「{part.strip()}」要寫成 代號=值")
        k, v = part.split("=", 1)
        if k.strip():
            out[k.strip()] = v.strip()
    return out


def clean_params(family: ItemFamily, raw: dict, strict: bool = True) -> dict:
    """依範本驗證。strict：必填欄位要有值。範本沒有的參數保留（範本改過時不丟資料）。"""
    raw = dict(raw or {})
    out = {}
    fields = {f["key"]: f for f in family.fields or []}
    upper = {k.upper(): k for k in fields}
    for k, v in raw.items():
        key = k if k in fields else upper.get(str(k).upper(), k)
        f = fields.get(key)
        if v is None or (isinstance(v, str) and not v.strip()):
            continue
        if not f:
            out[key] = v
            continue
        if f["type"] == "number":
            x = _num(v)
            if x is None:
                fail(422, f"{f['label']}（{key}）要填數字")
            if x < 0:
                fail(422, f"{f['label']}（{key}）不能是負數")
            out[key] = round(x, 4)
        elif f["type"] == "select":
            s = str(v).strip()
            if s not in f.get("options", []):
                fail(422, f"{f['label']}（{key}）只能是 {'、'.join(f.get('options', []))}")
            out[key] = s
        else:
            out[key] = str(v).strip()[:100]
    if strict:
        missing = [f"{f['label']}（{f['key']}）" for f in family.fields or [] if f.get("required") and f["key"] not in out]
        if missing:
            fail(422, f"零件族「{family.name}」必須填：{'、'.join(missing)}")
    return out


def missing_params(family: ItemFamily | None, params: dict) -> list[str]:
    if not family:
        return []
    return [f["label"] for f in family.fields or [] if f.get("required") and params.get(f["key"]) in (None, "")]


def params_text(family: ItemFamily | None, params: dict | None) -> str:
    params = params or {}
    if not params:
        return ""
    order = [f["key"] for f in (family.fields if family else []) or []]
    keys = [k for k in order if k in params] + [k for k in params if k not in order]
    return ";".join(f"{k}={fmt(params[k])}" for k in keys)


def params_label(family: ItemFamily | None, params: dict | None) -> str:
    """「外徑 20 mm、長度 150 mm、鍵槽 單鍵槽」"""
    params = params or {}
    out = []
    for f in (family.fields if family else []) or []:
        if f["key"] in params:
            unit = f" {f['unit']}" if f.get("unit") and f["type"] == "number" else ""
            out.append(f"{f['label']} {fmt(params[f['key']])}{unit}")
    return "、".join(out)


def item_params_out(item: Item) -> dict:
    fam = item.family
    params = item.params or {}
    keys = {f["key"] for f in (fam.fields if fam else []) or []}
    return {
        "family": family_brief(fam),
        "params": params,
        "params_text": params_text(fam, params),
        "params_label": params_label(fam, params),
        "params_missing": missing_params(fam, params),
        "params_orphans": {k: v for k, v in params.items() if k not in keys} if fam else {},
    }


def set_params(db: Session, user: User, item: Item, family_id: int | None, params: dict | None, strict: bool = True,
               action: str = "item_params") -> bool:
    fam = load_family(db, family_id) if family_id else None
    if fam and not fam.active and item.family_id != fam.id:
        fail(422, f"零件族「{fam.name}」已停用")
    new = clean_params(fam, params or {}, strict) if fam else {}
    before = (item.family_id, item.params or {})
    if before == (family_id, new):
        return False
    old_fam = item.family
    item.family_id, item.params = (fam.id if fam else None), new
    item.family = fam
    audit.log(db, user, action, "item", item.id, number=item.number,
              before={"family": old_fam.code if old_fam else None, "params": params_text(old_fam, before[1])},
              after={"family": fam.code if fam else None, "params": params_text(fam, new)})
    return True


def suggest_family(fams: list[ItemFamily], name: str) -> ItemFamily | None:
    """品名包含零件族關鍵字時建議（最長的關鍵字優先，例如「軸套」先於「軸」）。"""
    name = name or ""
    best, best_len = None, 0
    for f in fams:
        if not f.active:
            continue
        for kw in (f.keywords or "").split(","):
            kw = kw.strip()
            if kw and kw in name and len(kw) > best_len:
                best, best_len = f, len(kw)
    return best


def item_signature(db: Session, item: Item) -> GeometrySignature | None:
    doc = db.scalar(select(Document).where(Document.doc_number == item.number, Document.doc_type == DocType.model_3d)
                    .order_by(Document.id))
    v = doc.latest_version if doc else None
    return ensure_stl(db, v) if v else None


def bbox_values(fam: ItemFamily | None, dims: list[float] | None) -> dict:
    if not fam or not dims:
        return {}
    return {f["key"]: round(float(dims[f["bbox"]]), 1) for f in fam.fields or []
            if f["type"] == "number" and f.get("bbox") is not None and f["bbox"] < len(dims)}


def suggest(db: Session, item: Item) -> dict:
    fams = list(db.scalars(select(ItemFamily).order_by(ItemFamily.seq)).all())
    sig = item_signature(db, item)
    sug = suggest_family(fams, item.name)
    fam = item.family or sug
    dims = [round(float(x), 2) for x in sig.dims] if sig else None
    return {
        "family": family_brief(sug),
        "dims": dims,
        "params": bbox_values(fam, dims),
        "hint": None if sig else "這個料號的 3D 還沒有外形特徵：STL 會自動計算；STEP 請在 3D 預覽開啟一次",
    }


def unclassified(db: Session, limit: int = 300) -> dict:
    fams = list(db.scalars(select(ItemFamily).order_by(ItemFamily.seq)).all())
    items = db.scalars(select(Item).where(Item.family_id.is_(None), Item.status != ItemStatus.inactive).order_by(Item.number)).all()
    docs = reuse._docs_by_number(db, {i.number for i in items[:limit]})
    fids = {d.latest_version.file_id for d in docs.values() if d.latest_version and d.doc_type == DocType.model_3d}
    sigs = {s.file_id: s for s in db.scalars(select(GeometrySignature).where(GeometrySignature.file_id.in_(fids))).all()} if fids else {}
    rows, lazy = [], 0
    for i in items[:limit]:
        d = docs.get(i.number)
        v = d.latest_version if d else None
        sig = sigs.get(v.file_id) if v and d.doc_type == DocType.model_3d else None
        if v and d.doc_type == DocType.model_3d and not sig and v.filename.lower().endswith(".stl") and lazy < MAX_LAZY:
            lazy += 1
            sig = ensure_stl(db, v)
            db.flush()
        sug = suggest_family(fams, i.name)
        dims = [round(float(x), 2) for x in sig.dims] if sig else None
        rows.append({
            "id": i.id, "number": i.number, "name": i.name, "spec": i.spec, "material": i.material,
            "document_id": d.id if d else None, "version_id": v.id if v else None,
            "has_thumbnail": bool(v and v.file and v.file.thumbnail_key), "dims": dims,
            "suggested_family": family_brief(sug), "suggested_params": bbox_values(sug, dims),
        })
    return {"total": len(items), "items": rows}


def bulk_apply(db: Session, user: User, rows: list[dict]) -> dict:
    """批次套用零件族與參數。先全部驗證，有一筆錯就全部不存。必填欄位不擋（之後再補），清單會顯示缺的參數。"""
    plan = []
    for r in rows:
        item = db.get(Item, r.get("item_id"))
        if not item:
            fail(404, f"找不到料號 #{r.get('item_id')}")
        fam = load_family(db, r.get("family_id")) if r.get("family_id") else None
        try:
            params = clean_params(fam, r.get("params") or {}, strict=False) if fam else {}
        except VersioningError as e:
            fail(e.status_code, f"{item.number}：{e.message}")
        plan.append((item, fam, params))
    changed = 0
    for item, fam, params in plan:
        if set_params(db, user, item, fam.id if fam else None, params, strict=False, action="item_params_bulk"):
            changed += 1
    return {"changed": changed, "skipped": len(plan) - changed}


# ---------------------------------------------------------------- 參數搜尋


def _cands_by_id(db: Session, ids: set[int]) -> dict[int, dict]:
    mats = reuse.material_codes(db)
    return {c["id"]: c for c in reuse.item_cands(db, mats) if c["id"] in ids}


def search_params(db: Session, family_id: int, ranges: dict | None = None, selects: dict | None = None, material: str = "",
                  surface: str = "", q: str = "", include_restricted: bool = True, near_pct: float = NEAR_PCT) -> dict:
    fam = load_family(db, family_id)
    fields = {f["key"]: f for f in fam.fields or []}
    ranges = {k: v for k, v in (ranges or {}).items() if k in fields and (v[0] is not None or v[1] is not None)}
    selects = {k: v for k, v in (selects or {}).items() if k in fields and v not in (None, "")}
    items = db.scalars(select(Item).where(Item.family_id == fam.id, Item.status != ItemStatus.inactive).order_by(Item.number)).all()
    mat = (material or "").strip().upper()
    surf = (surface or "").strip().lower()
    qq = (q or "").strip().lower()
    hits = []
    for it in items:
        p = it.params or {}
        if mat and (it.material or "").upper() != mat:
            continue
        if surf and surf not in (it.surface_treatment or "").lower():
            continue
        if qq and not any(qq in (x or "").lower() for x in (it.number, it.name, it.spec)):
            continue
        if not include_restricted and it.preference == "restricted":
            continue
        if any(str(p.get(k, "")) != str(v) for k, v in selects.items()):
            continue
        devs, closeness, out = [], [], False
        for k, (lo, hi) in ranges.items():
            v = _num(p.get(k))
            f = fields[k]
            if v is None:
                out = True
                break
            if lo is not None and v < lo:
                pct = (lo - v) / lo if lo else 1.0
                devs.append({"key": k, "label": f["label"], "value": v, "limit": lo, "diff": round(v - lo, 4), "pct": round(-pct, 4)})
            elif hi is not None and v > hi:
                pct = (v - hi) / hi if hi else 1.0
                devs.append({"key": k, "label": f["label"], "value": v, "limit": hi, "diff": round(v - hi, 4), "pct": round(pct, 4)})
            if lo is not None and hi is not None:
                center, half = (lo + hi) / 2, max((hi - lo) / 2, 1e-9)
                closeness.append(max(0.0, 1 - abs(v - center) / (half * 4)))
            else:
                ref = lo if lo is not None else hi
                closeness.append(max(0.0, 1 - abs(v - ref) / max(abs(ref), 1e-9)))
        if out or any(abs(d["pct"]) > near_pct for d in devs):
            continue
        score = sum(closeness) / len(closeness) if closeness else 1.0
        hits.append((it, devs, score))
    usage = reuse.usage_map(db) if hits else {}
    cands = _cands_by_id(db, {it.id for it, _, _ in hits})
    alts: dict = {}
    matches, near = [], []
    for it, devs, score in hits:
        c = cands.get(it.id)
        if not c:
            continue
        o = reuse.cand_out(db, c, usage, alts)
        row = {**o, "surface_treatment": it.surface_treatment, **item_params_out(it), "score": round(score, 3),
               "rank": round(reuse._rank(score - 0.3 * sum(abs(d["pct"]) for d in devs), it.preference or "normal", o["uses"]), 3),
               "deviations": [{**d, "text": _dev_text(d, fields[d["key"]])} for d in devs]}
        (near if devs else matches).append(row)
    for lst in (matches, near):
        lst.sort(key=lambda r: (-r["rank"], r["number"]))
    return {"family": family_out(fam), "matches": matches, "near": near, "searched": len(items), "near_pct": near_pct}


def _dev_text(d: dict, f: dict) -> str:
    sign = "+" if d["diff"] > 0 else ""
    unit = f.get("unit") or ""
    side = "上限" if d["diff"] > 0 else "下限"
    return f"{f['label']} {fmt(d['value'])}（{side} {fmt(d['limit'])}，{sign}{fmt(round(d['diff'], 2))}{unit}，{d['pct']:+.0%}）"


def parse_range_args(r: list[str], s: list[str]) -> tuple[dict, dict]:
    """查詢字串：r=D:18:22（任一邊可留空）、s=KEY:單鍵槽。"""
    ranges, selects = {}, {}
    for x in r or []:
        parts = x.split(":")
        if len(parts) != 3:
            fail(422, f"範圍「{x}」要寫成 代號:最小:最大")
        lo, hi = (_num(parts[1]) if parts[1] != "" else None), (_num(parts[2]) if parts[2] != "" else None)
        if (parts[1] != "" and lo is None) or (parts[2] != "" and hi is None):
            fail(422, f"範圍「{x}」要填數字")
        if lo is not None and hi is not None and lo > hi:
            lo, hi = hi, lo
        ranges[parts[0]] = (lo, hi)
    for x in s or []:
        if ":" not in x:
            fail(422, f"條件「{x}」要寫成 代號:值")
        k, v = x.split(":", 1)
        selects[k] = v
    return ranges, selects


# ---------------------------------------------------------------- 依參數推薦（申請圖號、新增料號）


def param_similarity(fam: ItemFamily, q: dict, p: dict) -> tuple[float | None, list[str]]:
    scores, reasons = [], []
    for f in fam.fields or []:
        a, b = q.get(f["key"]), p.get(f["key"])
        if a in (None, "") or b in (None, ""):
            continue
        if f["type"] == "number":
            x, y = _num(a), _num(b)
            if x is None or y is None:
                continue
            s = 1.0 if x == y else max(0.0, 1 - abs(x - y) / max(abs(x), abs(y)) * 3)
            reasons.append(f"{f['key']} {fmt(x)} vs {fmt(y)}")
        else:
            s = 1.0 if str(a).strip() == str(b).strip() else 0.0
            if s:
                reasons.append(f"{f['label']}相同")
        scores.append(s)
    if not scores:
        return None, []
    return sum(scores) / len(scores), reasons


# ---------------------------------------------------------------- 3D 相似搜尋


class _Sig:
    def __init__(self, d: dict):
        self.dims, self.d2, self.volume, self.area = d["dims"], d["d2"], d.get("volume", 0), d.get("area", 0)


def signature_from_stl(data: bytes) -> dict:
    if len(data) > MAX_STL_UPLOAD:
        fail(413, "STL 檔太大（上限 50 MB）")
    return signature_from_triangles(parse_stl(data))


def doc_signature(db: Session, doc_id: int) -> tuple[Document, dict]:
    doc = db.get(Document, doc_id)
    if not doc:
        fail(404, "找不到文件")
    v = doc.latest_version
    sig = ensure_stl(db, v) if v and doc.doc_type == DocType.model_3d else None
    db.flush()
    if not sig:
        fail(422, f"{doc.full_number} 還沒有外形特徵：STL 會自動計算；STEP 請在 3D 預覽開啟一次")
    return doc, {"dims": list(sig.dims), "d2": list(sig.d2), "volume": sig.volume, "area": sig.area}


def _latest_3d(db: Session) -> list[DocumentVersion]:
    latest = select(func.max(DocumentVersion.id)).group_by(DocumentVersion.document_id)
    return list(db.scalars(
        select(DocumentVersion).join(Document, DocumentVersion.document_id == Document.id)
        .where(DocumentVersion.id.in_(latest), Document.doc_type == DocType.model_3d, Document.state != DocState.obsolete)
    ).all())


def coverage(db: Session) -> dict:
    vs = _latest_3d(db)
    fids = {v.file_id for v in vs}
    have = set(db.scalars(select(GeometrySignature.file_id).where(GeometrySignature.file_id.in_(fids))).all()) if fids else set()
    missing = [v for v in vs if v.file_id not in have]
    return {"total": len(vs), "with_signature": len(vs) - len(missing),
            "missing_stl": sum(v.filename.lower().endswith(".stl") for v in missing),
            "missing_other": sum(not v.filename.lower().endswith(".stl") for v in missing)}


def compute_missing_stl(db: Session, limit: int | None = None) -> int:
    n = 0
    for v in _latest_3d(db):
        if limit is not None and n >= limit:
            break
        if v.filename.lower().endswith(".stl") and not db.get(GeometrySignature, v.file_id):
            if ensure_stl(db, v):
                n += 1
                db.commit()
    return n


def search_geometry(db: Session, sig: dict, size_min: float | None = None, size_max: float | None = None, material: str = "",
                    family_id: int | None = None, released_only: bool = False, include_restricted: bool = True,
                    exclude_doc_id: int | None = None, limit: int = 30) -> dict:
    sig = validate_signature(sig)
    query = _Sig(sig)
    vs = _latest_3d(db)
    fids = {v.file_id for v in vs}
    sigs = {s.file_id: s for s in db.scalars(select(GeometrySignature).where(GeometrySignature.file_id.in_(fids))).all()} if fids else {}
    lazy = 0
    for v in vs:
        if v.file_id not in sigs and v.filename.lower().endswith(".stl") and lazy < MAX_LAZY:
            lazy += 1
            row = ensure_stl(db, v)
            db.flush()
            if row:
                sigs[v.file_id] = row
    db.commit()
    items = {i.number: i for i in db.scalars(select(Item).where(Item.number.in_({v.document.doc_number for v in vs}))).all()} if vs else {}
    mat = (material or "").strip().upper()
    found = []
    for v in vs:
        doc = v.document
        if doc.id == exclude_doc_id:
            continue
        s = sigs.get(v.file_id)
        if not s:
            continue
        big = float(s.dims[0])
        if (size_min is not None and big < size_min) or (size_max is not None and big > size_max):
            continue
        if released_only and not doc.latest_released_version:
            continue
        it = items.get(doc.doc_number)
        if mat and (not it or (it.material or "").upper() != mat):
            continue
        if family_id and (not it or it.family_id != family_id):
            continue
        if not include_restricted and it and it.preference == "restricted":
            continue
        sim = 1 - geometry_distance(query, s)
        found.append((sim, v, s, it))
    found.sort(key=lambda x: -x[0])
    usage = reuse.usage_map(db) if found else {}
    alts: dict = {}
    out = []
    for sim, v, s, it in found[:limit]:
        doc = v.document
        u = usage.get(("item", doc.doc_number), reuse.EMPTY_USAGE)
        out.append({
            "document_id": doc.id, "number": doc.full_number, "title": doc.title, "state": doc.state.value,
            "released": bool(doc.latest_released_version), "version_id": v.id, "has_thumbnail": bool(v.file and v.file.thumbnail_key),
            "score": round(sim, 3), "dims": [round(float(x), 2) for x in s.dims],
            "item": {"id": it.id, "number": it.number, "name": it.name, "material": it.material, "status": it.status.value,
                     **item_params_out(it), **reuse.preference_out(db, it, alts)} if it else None,
            **u,
        })
    return {"query": {"dims": [round(x, 2) for x in sig["dims"]], "volume": round(sig["volume"], 2), "area": round(sig["area"], 2)},
            "items": out, "coverage": coverage(db)}


# ---------------------------------------------------------------- 匯出


def _book(sheets: list[tuple[str, list[str], list[list]]]) -> bytes:
    from openpyxl import Workbook

    from app.services.ecn_effectivity import _sheet

    wb = Workbook()
    for i, (title, headers, rows) in enumerate(sheets):
        _sheet(wb, title[:31], headers, rows, [max(10, min(30, len(h) * 2 + 4)) for h in headers], first=i == 0)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


PREF_LABEL = reuse.PREFERENCE


def export_params(result: dict) -> bytes:
    fam = result["family"]
    fields = fam["fields"]
    headers = ["料號", "品名", "材質", "表面處理", *[f"{f['label']}（{f['key']}）" for f in fields], "標記", "使用次數", "超出範圍"]

    def row(r):
        p = r["params"] or {}
        return [r["number"], r["name"], r["material"], r.get("surface_treatment", ""), *[p.get(f["key"]) for f in fields],
                PREF_LABEL.get(r["preference"], ""), r["uses"], "；".join(d["text"] for d in r["deviations"])]

    return _book([(f"{fam['name']}（符合）", headers, [row(r) for r in result["matches"]]),
                  ("接近的料號", headers, [row(r) for r in result["near"]])])


def export_geometry(result: dict) -> bytes:
    q = result["query"]["dims"]
    headers = ["圖號", "名稱", "相似度", "外框尺寸", "查詢件外框", "料號", "材質", "零件族", "參數", "標記", "使用次數"]
    rows = []
    for r in result["items"]:
        it = r["item"] or {}
        rows.append([r["number"], r["title"], f"{r['score']:.0%}", " × ".join(fmt(x) for x in r["dims"]), " × ".join(fmt(x) for x in q),
                     it.get("number", ""), it.get("material", ""), (it.get("family") or {}).get("name", ""), it.get("params_text", ""),
                     PREF_LABEL.get(it.get("preference", ""), ""), r["uses"]])
    return _book([("3D 相似件", headers, rows)])

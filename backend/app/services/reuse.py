"""標準件與共用件推薦（P41）。

- 料號（自製件 Item、外購件 PurchasedPart）可以標成優選（公司標準、常用件）或限用（新設計不要用，附建議改用的料號）
- 新建料號、申請圖號、BOM 加料時，依品名、規格中的尺寸數字、材質（外購件看分類規格）推薦現有料號，優選件與常用件排前面
- 使用統計只看各組立最新版本的 BOM：自製件依圖號主體歸到料號（3D 與 2D 合併），外購件依料號
- 列出可能重複的料號配對給管理員處理：合併時把不保留的料號標成限用並指向保留的料號；BOM 不自動替換，要走變更流程
"""

import io
import math
import re
from collections import defaultdict
from datetime import timedelta
from types import SimpleNamespace

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, aliased, selectinload

from app.models import (
    BomLine,
    DocState,
    DocType,
    Document,
    DocumentVersion,
    GeometrySignature,
    Item,
    ItemFamily,
    ItemStatus,
    Material,
    PartClass,
    PartStatus,
    Project,
    PurchasedPart,
    ReusePair,
    SystemSetting,
    User,
    utcnow,
)
from app.services import audit
from app.services.ai.similar import geometry_distance, spec_similarity
from app.services.ai.text import tokenize
from app.services.notify import notify
from app.services.versioning import VersioningError

KEY = "reuse_settings"
KINDS = ("item", "part")
PREFERENCE = {"normal": "一般", "preferred": "優選", "restricted": "限用"}
PAIR_STATUS = {"dismissed": "不是重複", "merged": "已合併"}
CHECK_MODES = {"off": "不檢查", "warn": "提示", "block": "擋下"}
DEFAULTS = {"restricted_check": "warn", "min_score": 0.45, "dup_score": 0.8}
PREF_RANK = {"preferred": 0, "normal": 1, "restricted": 2}
NOTIFY_DAYS = 90
MAX_PAIRS = 200

# 常見材質代號（材料主檔以外的也要排除，避免 S45C 的 45 被當成尺寸）
_MATERIAL_RE = re.compile(
    r"\b(?:S\d{2}C|SS\d{3}|SUS\d{3}[A-Z]?|SCM\d{3}|SNCM\d{3}|SKD\d{1,2}|SKS\d{1,2}|SK\d{1,2}|SUJ\d|FCD?\d{3}|A\d{4}(?:-T\d+)?|C\d{4}|SPCC|SECC|SPHC|POM|MC\d{3}|PA\d{1,2})\b",
    re.IGNORECASE,
)
_NUM_RE = re.compile(r"\d+(?:\.\d+)?")


def fail(status: int, msg: str):
    raise VersioningError(status, msg)


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = dict(row.value) if row else {}
    mode = v.get("restricted_check", DEFAULTS["restricted_check"])
    return {
        "restricted_check": mode if mode in CHECK_MODES else DEFAULTS["restricted_check"],
        "min_score": float(v.get("min_score", DEFAULTS["min_score"])),
        "dup_score": float(v.get("dup_score", DEFAULTS["dup_score"])),
    }


def save_config(db: Session, value: dict, user: User) -> dict:
    value = value or {}
    mode = value.get("restricted_check", DEFAULTS["restricted_check"])
    if mode not in CHECK_MODES:
        fail(422, "限用件送審檢查只能是不檢查、提示或擋下")
    try:
        min_score = float(value.get("min_score", DEFAULTS["min_score"]))
        dup_score = float(value.get("dup_score", DEFAULTS["dup_score"]))
    except (TypeError, ValueError):
        fail(422, "門檻必須是數字")
    if not 0.3 <= min_score <= 0.9:
        fail(422, "推薦門檻要在 0.3～0.9 之間")
    if not 0.5 <= dup_score <= 0.99:
        fail(422, "重複候選門檻要在 0.5～0.99 之間")
    cfg = {"restricted_check": mode, "min_score": round(min_score, 2), "dup_score": round(dup_score, 2)}
    row = db.get(SystemSetting, KEY)
    if row:
        row.value = cfg
    else:
        db.add(SystemSetting(key=KEY, value=cfg))
    audit.log(db, user, "reuse_settings", "system", None, **cfg)
    db.flush()
    return cfg


# ---------------------------------------------------------------- 相似度


def material_codes(db: Session) -> set[str]:
    return {m.upper() for m in db.scalars(select(Material.code)).all() if m}


def _strip_materials(text: str, mats: set[str]) -> str:
    text = _MATERIAL_RE.sub(" ", text or "")
    for m in sorted(mats, key=len, reverse=True):
        text = re.sub(re.escape(m), " ", text, flags=re.IGNORECASE)
    return text


def detect_material(text: str, mats: set[str]) -> str:
    """從品名或規格文字找出材質代號（材料主檔優先）。"""
    up = (text or "").upper()
    for m in sorted(mats, key=len, reverse=True):
        if re.search(rf"(?<![A-Z0-9]){re.escape(m)}(?![A-Z0-9])", up):
            return m
    hit = _MATERIAL_RE.search(text or "")
    return hit.group(0).upper() if hit else ""


def spec_numbers(text: str, mats: set[str] | None = None) -> list[float]:
    """品名或規格裡的尺寸數字，例如 Ø20×150 → [20, 150]、M10×30 → [10, 30]、6204ZZ → [6204]、L=120 → [120]。"""
    clean = _strip_materials(text or "", mats or set())
    return sorted(float(x) for x in _NUM_RE.findall(clean))


def name_tokens(text: str, mats: set[str] | None = None) -> set[str]:
    """品名的字詞（去掉含數字的字詞與材質代號，尺寸另外比）。"""
    clean = _strip_materials(text or "", mats or set())
    return {t for t in tokenize(clean) if not any(c.isdigit() for c in t)}


def _jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def dims_similarity(a: list[float], b: list[float]) -> float | None:
    """尺寸數字的接近程度：差 25% 以上視為完全不同；個數不同時以少的那邊逐一配對並打折。"""
    if not a or not b:
        return None
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    rest = list(long_)
    scores = []
    for x in short:
        best_i, best = 0, -1.0
        for i, y in enumerate(rest):
            s = 1.0 if x == y else max(0.0, 1 - 4 * abs(x - y) / max(abs(x), abs(y)))
            if s > best:
                best_i, best = i, s
        scores.append(best)
        rest.pop(best_i)
    return sum(scores) / len(scores) * math.sqrt(len(short) / len(long_))


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "").upper()


def _fmt_dims(d: list[float]) -> str:
    return "×".join(f"{x:g}" for x in d[:4])


def item_similarity(a: dict, b: dict) -> tuple[float, list[str]]:
    """兩個自製件（或查詢條件與自製件）的相似度。a、b：name、spec、material、tokens、dims、sig（可無）。"""
    name = _jaccard(a["tokens"], b["tokens"])
    geo = 1 - geometry_distance(a["sig"], b["sig"]) if a.get("sig") is not None and b.get("sig") is not None else None
    if name == 0 and (geo is None or geo < 0.8):
        return 0.0, []
    comps, reasons = [(name, 0.45)], []
    if name >= 0.3:
        reasons.append(f"名稱相似 {name:.0%}")
    dims = dims_similarity(a["dims"], b["dims"])
    if dims is not None:
        comps.append((dims, 0.3))
        if dims >= 0.6:
            reasons.append("尺寸相同（" + _fmt_dims(b["dims"]) + "）" if dims >= 0.999 else f"尺寸接近（{_fmt_dims(a['dims'])}／{_fmt_dims(b['dims'])}）")
    ma, mb = _norm(a.get("material", "")), _norm(b.get("material", ""))
    differ = False
    if ma and mb:
        same = ma == mb
        comps.append((1.0 if same else 0.0, 0.25))
        if same:
            reasons.append(f"同材質 {b['material']}")
        else:
            differ = True
            reasons.append(f"材質不同（{a['material']}／{b['material']}）")
    if geo is not None:
        comps.append((geo, 0.35))
        if geo >= 0.6:
            reasons.append(f"外形相似 {geo:.0%}")
    score = sum(s * w for s, w in comps) / sum(w for _, w in comps)
    if differ:
        score *= 0.7
    return score, reasons


def part_similarity(a: dict, b: dict, pc: PartClass | None = None) -> tuple[float, list[str]]:
    """外購件（或查詢條件與外購件）：品名、尺寸數字、同分類規格；型號出現在查詢文字中視為幾乎相同。"""
    reasons = []
    model = _norm(b.get("model_no", ""))
    text = _norm(a.get("text", "") or (a.get("name", "") + a.get("model_no", "")))
    if model and len(model) >= 3 and (model in text or model == _norm(a.get("model_no", ""))):
        reasons.append(f"型號相同 {b['model_no']}")
        return 0.95, reasons
    name = _jaccard(a["tokens"], b["tokens"])
    comps = [(name, 0.5)]
    if name >= 0.3:
        reasons.append(f"品名相似 {name:.0%}")
    dims = dims_similarity(a["dims"], b["dims"])
    if dims is not None:
        comps.append((dims, 0.3))
        if dims >= 0.6:
            reasons.append(f"尺寸接近（{_fmt_dims(b['dims'])}）")
    spec = None
    if pc is not None and a.get("specs") and b.get("part_class_id") == pc.id:
        spec, same = spec_similarity(SimpleNamespace(part_class=pc, part_class_id=pc.id, specs=a["specs"]),
                                     SimpleNamespace(part_class_id=b["part_class_id"], specs=b["specs"]))
        if spec is not None:
            comps.append((spec, 0.5))
            reasons.append(f"規格接近 {spec:.0%}" + (f"（相同：{'、'.join(same[:4])}）" if same else ""))
    if name == 0 and not spec:
        return 0.0, []
    if a.get("manufacturer") and a.get("manufacturer") == b.get("manufacturer"):
        reasons.append("同廠牌")
    return sum(s * w for s, w in comps) / sum(w for _, w in comps), reasons


# ---------------------------------------------------------------- 使用統計


def bom_rows(db: Session, project_id: int | None = None) -> list[dict]:
    """各組立最新版本的 BOM 行（已對應的）：上層組立、專案、子件 (kind, key)、數量。"""
    latest = select(func.max(DocumentVersion.id)).group_by(DocumentVersion.document_id)
    stmt = (
        select(BomLine.child_document_id, BomLine.child_part_id, BomLine.quantity, Document.id, Document.doc_number, Document.project_id)
        .join(DocumentVersion, BomLine.version_id == DocumentVersion.id)
        .join(Document, DocumentVersion.document_id == Document.id)
        .where(BomLine.version_id.in_(latest), Document.state != DocState.obsolete)
    )
    if project_id:
        stmt = stmt.where(Document.project_id == project_id)
    raw = db.execute(stmt).all()
    child_ids = {r[0] for r in raw if r[0]}
    numbers = dict(db.execute(select(Document.id, Document.doc_number).where(Document.id.in_(child_ids))).all()) if child_ids else {}
    out = []
    for doc_id, part_id, qty, pid, pnum, proj in raw:
        if doc_id:
            key = ("item", numbers.get(doc_id) or f"#{doc_id}")
        elif part_id:
            key = ("part", part_id)
        else:
            continue
        out.append({"parent_id": pid, "parent": pnum or f"#{pid}", "project_id": proj, "key": key, "quantity": qty or 0})
    return out


def usage_map(db: Session, rows: list[dict] | None = None, project_id: int | None = None) -> dict:
    """(kind, key) → {uses：上層組立數（同號 3D／2D 算一個）, projects：專案數, quantity：總數量}。"""
    rows = bom_rows(db, project_id) if rows is None else rows
    acc: dict = defaultdict(lambda: {"parents": set(), "projects": set(), "quantity": 0.0})
    for r in rows:
        a = acc[r["key"]]
        a["parents"].add(r["parent"])
        if r["project_id"]:
            a["projects"].add(r["project_id"])
        a["quantity"] += r["quantity"]
    return {k: {"uses": len(v["parents"]), "projects": len(v["projects"]), "quantity": round(v["quantity"], 4)} for k, v in acc.items()}


def usage_for(db: Session, item_numbers: set[str] | None = None, part_ids: set[int] | None = None) -> dict:
    """只計算指定料號／外購件的使用統計（清單分頁用）。結果與 usage_map 相同，但不掃描全部 BOM。"""
    item_numbers = {n for n in (item_numbers or set()) if n}
    part_ids = set(part_ids or set())
    if not item_numbers and not part_ids:
        return {}
    newer = aliased(DocumentVersion)
    conds = []
    child_numbers: dict[int, str] = {}
    if item_numbers:
        child_numbers = dict(db.execute(select(Document.id, Document.doc_number).where(Document.doc_number.in_(item_numbers))).all())
        if child_numbers:
            conds.append(BomLine.child_document_id.in_(list(child_numbers)))
    if part_ids:
        conds.append(BomLine.child_part_id.in_(list(part_ids)))
    if not conds:
        return {}
    stmt = (
        select(BomLine.child_document_id, BomLine.child_part_id, BomLine.quantity, Document.id, Document.doc_number, Document.project_id)
        .join(DocumentVersion, BomLine.version_id == DocumentVersion.id)
        .join(Document, DocumentVersion.document_id == Document.id)
        .where(or_(*conds), Document.state != DocState.obsolete,
               ~select(newer.id).where(newer.document_id == DocumentVersion.document_id, newer.id > DocumentVersion.id).exists())
    )
    rows = []
    for doc_id, part_id, qty, pid, pnum, proj in db.execute(stmt).all():
        key = ("item", child_numbers.get(doc_id) or f"#{doc_id}") if doc_id else ("part", part_id)
        rows.append({"parent_id": pid, "parent": pnum or f"#{pid}", "project_id": proj, "key": key, "quantity": qty or 0})
    return usage_map(db, rows)


EMPTY_USAGE = {"uses": 0, "projects": 0, "quantity": 0}


def item_key(item: Item) -> tuple:
    return ("item", item.number)


def part_key(part: PurchasedPart) -> tuple:
    return ("part", part.id)


# ---------------------------------------------------------------- 候選料號


def _docs_by_number(db: Session, numbers: set[str]) -> dict[str, Document]:
    if not numbers:
        return {}
    docs = db.scalars(
        select(Document)
        .where(Document.doc_number.in_(numbers), Document.doc_type.in_([DocType.model_3d, DocType.drawing_2d]))
        .options(selectinload(Document.versions))
        .order_by(Document.id)
    ).all()
    out: dict[str, Document] = {}
    for d in sorted(docs, key=lambda d: d.doc_type != DocType.model_3d):
        out.setdefault(d.doc_number, d)
    return out


def item_cands(db: Session, mats: set[str], with_sig: bool = False, include_inactive: bool = False) -> list[dict]:
    stmt = select(Item).order_by(Item.number)
    if not include_inactive:
        stmt = stmt.where(Item.status != ItemStatus.inactive)
    items = db.scalars(stmt).all()
    docs = _docs_by_number(db, {i.number for i in items})
    sigs: dict[int, GeometrySignature] = {}
    if with_sig:
        fids = {d.latest_version.file_id for d in docs.values() if d.latest_version and d.doc_type == DocType.model_3d}
        if fids:
            sigs = {s.file_id: s for s in db.scalars(select(GeometrySignature).where(GeometrySignature.file_id.in_(fids))).all()}
    out = []
    for i in items:
        d = docs.get(i.number)
        v = d.latest_version if d else None
        text = f"{i.name} {i.spec}"
        out.append({
            "kind": "item", "id": i.id, "number": i.number, "name": i.name, "spec": i.spec, "material": i.material,
            "category": i.category, "preference": i.preference or "normal", "preference_note": i.preference_note, "alt_number": i.alt_number,
            "status": i.status.value, "document_id": d.id if d else None, "version_id": v.id if v else None,
            "has_thumbnail": bool(v and v.file and v.file.thumbnail_key),
            "tokens": name_tokens(text, mats), "dims": spec_numbers(text, mats),
            "sig": sigs.get(v.file_id) if v and d.doc_type == DocType.model_3d else None,
        })
    return out


def part_cands(db: Session, mats: set[str], include_inactive: bool = False) -> list[dict]:
    stmt = select(PurchasedPart).options(selectinload(PurchasedPart.part_class)).order_by(PurchasedPart.part_number)
    if not include_inactive:
        stmt = stmt.where(PurchasedPart.status == PartStatus.active)
    out = []
    for p in db.scalars(stmt).all():
        text = f"{p.name} {p.model_no}"
        out.append({
            "kind": "part", "id": p.id, "number": p.part_number, "name": p.name, "spec": p.model_no, "material": "",
            "category": p.part_class.name if p.part_class else "", "part_class_id": p.part_class_id, "specs": p.specs or {},
            "manufacturer": p.manufacturer, "model_no": p.model_no, "preference": p.preference or "normal",
            "preference_note": p.preference_note, "alt_number": p.alt_number, "status": p.status.value,
            "document_id": None, "version_id": None, "has_thumbnail": False,
            "tokens": name_tokens(text, mats), "dims": spec_numbers(text, mats), "sig": None,
        })
    return out


def find_number(db: Session, number: str) -> tuple[str, Item | PurchasedPart] | None:
    """料號 → 自製件或外購件（先找自製件）。"""
    number = (number or "").strip()
    if not number:
        return None
    item = db.scalar(select(Item).where(func.upper(Item.number) == number.upper()))
    if item:
        return "item", item
    part = db.scalar(select(PurchasedPart).where(func.upper(PurchasedPart.part_number) == number.upper()))
    return ("part", part) if part else None


def alt_out(db: Session, number: str, cache: dict | None = None) -> dict | None:
    if not number:
        return None
    if cache is not None and number in cache:
        return cache[number]
    hit = find_number(db, number)
    out = None
    if hit:
        kind, obj = hit
        if kind == "item":
            d = _docs_by_number(db, {obj.number}).get(obj.number)
            out = {"kind": "item", "id": obj.id, "number": obj.number, "name": obj.name, "document_id": d.id if d else None,
                   "link": f"/documents/{d.id}" if d else f"/items?q={obj.number}"}
        else:
            out = {"kind": "part", "id": obj.id, "number": obj.part_number, "name": obj.name, "document_id": None, "link": f"/parts/{obj.id}"}
    if cache is not None:
        cache[number] = out
    return out


def link_of(c: dict) -> str:
    if c["kind"] == "part":
        return f"/parts/{c['id']}"
    return f"/documents/{c['document_id']}" if c.get("document_id") else f"/items?q={c['number']}"


def cand_out(db: Session, c: dict, usage: dict, alts: dict | None = None) -> dict:
    u = usage.get((c["kind"], c["number"] if c["kind"] == "item" else c["id"]), EMPTY_USAGE)
    return {
        "kind": c["kind"], "id": c["id"], "number": c["number"], "name": c["name"], "spec": c["spec"], "material": c["material"],
        "category": c["category"], "manufacturer": c.get("manufacturer", ""), "preference": c["preference"],
        "preference_note": c["preference_note"], "alt_number": c["alt_number"],
        "alt": alt_out(db, c["alt_number"], alts if alts is not None else {}) if c["preference"] == "restricted" else None,
        "status": c["status"], "document_id": c["document_id"], "version_id": c["version_id"], "has_thumbnail": c["has_thumbnail"],
        "link": link_of(c), **u,
    }


# ---------------------------------------------------------------- 推薦


def _rank(score: float, pref: str, uses: int) -> float:
    bonus = 0.15 if pref == "preferred" else -0.2 if pref == "restricted" else 0.0
    return score + bonus + min(0.1, 0.03 * math.log2(1 + uses))


def recommend(db: Session, kind: str = "any", name: str = "", spec: str = "", material: str = "", part_class_id: int | None = None,
              specs: dict | None = None, exclude_kind: str = "", exclude_id: int | None = None, limit: int = 10,
              family_id: int | None = None, params: dict | None = None) -> dict:
    cfg = get_config(db)
    mats = material_codes(db)
    text = f"{name} {spec}".strip()
    fam = db.get(ItemFamily, family_id) if family_id and kind in ("any", "item") else None
    qparams = {k: v for k, v in (params or {}).items() if v not in (None, "")} if fam else {}
    if len(text) < 2 and not qparams:
        return {"items": [], "material": "", "min_score": cfg["min_score"]}
    mat = (material or "").strip() or detect_material(text, mats)
    q = {"name": name, "spec": spec, "material": mat, "text": text, "tokens": name_tokens(text, mats), "dims": spec_numbers(text, mats),
         "specs": specs or {}, "part_class_id": part_class_id, "sig": None}
    usage = usage_map(db)
    pc = db.get(PartClass, part_class_id) if part_class_id else None
    found = []
    if kind in ("any", "item"):
        fam_items = {i.id: i for i in db.scalars(select(Item).where(Item.family_id == fam.id)).all()} if qparams else {}
        for c in item_cands(db, mats):
            if exclude_kind == "item" and c["id"] == exclude_id:
                continue
            s, reasons = item_similarity(q, c) if len(text) >= 2 else (0.0, [])
            other = fam_items.get(c["id"])
            if other is not None:  # P49：同零件族時用參數比對
                from app.services.part_search import param_similarity

                ps, preasons = param_similarity(fam, qparams, other.params or {})
                if ps is not None:
                    if mat and c["material"]:
                        if c["material"].upper() == mat.upper():
                            preasons.append("同材質")
                        else:
                            ps *= 0.85
                    s, reasons = max(s, ps), [f"同為{fam.name}"] + preasons
            found.append((s, reasons, c))
    if kind in ("any", "part"):
        for c in part_cands(db, mats):
            if exclude_kind == "part" and c["id"] == exclude_id:
                continue
            s, reasons = part_similarity(q, c, pc)
            found.append((s, reasons, c))
    alts: dict = {}
    out = []
    for s, reasons, c in found:
        if s < cfg["min_score"]:
            continue
        o = cand_out(db, c, usage, alts)
        if o["uses"]:
            reasons = reasons + [f"用在 {o['uses']} 個組立"]
        out.append({**o, "score": round(s, 3), "rank": round(_rank(s, c["preference"], o["uses"]), 3), "reasons": reasons})
    out.sort(key=lambda x: (-x["rank"], x["number"]))
    return {"items": out[:limit], "material": mat, "min_score": cfg["min_score"]}


# ---------------------------------------------------------------- 標記


def _load(db: Session, kind: str, obj_id: int) -> Item | PurchasedPart:
    if kind not in KINDS:
        fail(422, "kind 只能是 item 或 part")
    obj = db.get(Item if kind == "item" else PurchasedPart, obj_id)
    if not obj:
        fail(404, "找不到料號" if kind == "item" else "找不到外購件")
    return obj


def number_of(kind: str, obj) -> str:
    return obj.number if kind == "item" else obj.part_number


def users_of(db: Session, kind: str, obj, days: int = NOTIFY_DAYS) -> tuple[list[User], list[Document]]:
    """最新 BOM 用到這個料號、而且還在設計中（工作中或最近 days 天改過 BOM）的組立，以及它們的建立人。"""
    latest = select(func.max(DocumentVersion.id)).group_by(DocumentVersion.document_id)
    stmt = select(DocumentVersion).join(BomLine, BomLine.version_id == DocumentVersion.id).where(DocumentVersion.id.in_(latest))
    if kind == "item":
        ids = [d.id for d in db.scalars(select(Document).where(Document.doc_number == obj.number)).all()]
        if not ids:
            return [], []
        stmt = stmt.where(BomLine.child_document_id.in_(ids))
    else:
        stmt = stmt.where(BomLine.child_part_id == obj.id)
    since = utcnow() - timedelta(days=days)
    parents: dict[int, Document] = {}
    for v in db.scalars(stmt.options(selectinload(DocumentVersion.document))).unique().all():
        d = v.document
        touched = v.bom_updated_at and (v.bom_updated_at if v.bom_updated_at.tzinfo else v.bom_updated_at.replace(tzinfo=since.tzinfo)) >= since
        if d.state == DocState.in_work or touched:
            parents[d.id] = d
    docs = list(parents.values())
    users = [d.created_by for d in docs] + [d.checkout.user for d in docs if d.checkout]
    return users, docs


def set_preference(db: Session, user: User, kind: str, obj_id: int, preference: str, note: str = "", alt_number: str = "",
                   action: str = "reuse_preference") -> Item | PurchasedPart:
    obj = _load(db, kind, obj_id)
    if preference not in PREFERENCE:
        fail(422, "標記只能是一般、優選或限用")
    note = (note or "").strip()[:500]
    alt_number = (alt_number or "").strip()
    number = number_of(kind, obj)
    if preference == "restricted":
        if not note:
            fail(422, "限用要寫原因")
        if alt_number:
            hit = find_number(db, alt_number)
            if not hit:
                fail(422, f"找不到建議改用的料號 {alt_number}")
            if hit[0] == kind and hit[1].id == obj.id:
                fail(422, "建議改用的料號不能是自己")
            alt_number = number_of(*hit)
    else:
        alt_number = ""
    old = obj.preference or "normal"
    obj.preference, obj.preference_note, obj.alt_number = preference, note, alt_number
    audit.log(db, user, action, kind, obj.id, number=number, preference=preference, old=old, alt=alt_number)
    if preference == "restricted" and old != "restricted":
        users, docs = users_of(db, kind, obj)
        if users:
            alt = f"，建議改用 {alt_number}" if alt_number else ""
            names = "、".join(d.full_number for d in docs[:5]) + (f" 等 {len(docs)} 份" if len(docs) > 5 else "")
            notify(db, users, f"料號已限用：{number} {obj.name}", f"{note}{alt}。用到的組立：{names}",
                   f"/parts/{obj.id}" if kind == "part" else "/reuse?tab=usage", exclude=user)
    db.flush()
    return obj


def preference_out(db: Session, obj, cache: dict | None = None) -> dict:
    pref = obj.preference or "normal"
    return {"preference": pref, "preference_note": obj.preference_note or "", "alt_number": obj.alt_number or "",
            "alt": alt_out(db, obj.alt_number, cache) if pref == "restricted" and obj.alt_number else None}


def lookup(db: Session, numbers: set[str], part_ids: set[int]) -> dict:
    """(kind, key) → (preference, note, alt_number)，key 為自製件的圖號主體或外購件 id。"""
    out = {}
    if numbers:
        for n, p, note, alt in db.execute(select(Item.number, Item.preference, Item.preference_note, Item.alt_number).where(Item.number.in_(numbers))):
            out[("item", n)] = (p or "normal", note or "", alt or "")
    if part_ids:
        for i, p, note, alt in db.execute(select(PurchasedPart.id, PurchasedPart.preference, PurchasedPart.preference_note,
                                                 PurchasedPart.alt_number).where(PurchasedPart.id.in_(part_ids))):
            out[("part", i)] = (p or "normal", note or "", alt or "")
    return out


# ---------------------------------------------------------------- BOM 整合


def annotate_bom(db: Session, result: dict) -> dict:
    """BOM 展開結果的每一行加上 preference、preference_note、alt_number、alt。"""
    from app.services.bom import iter_nodes

    nodes = list(iter_nodes(result.get("lines") or []))
    numbers = {n["document"]["base_number"] for n in nodes if n.get("document") and n["document"].get("base_number")}
    pids = {n["part"]["id"] for n in nodes if n.get("part")}
    prefs = lookup(db, numbers, pids)
    alts: dict = {}
    for n in nodes:
        key = ("item", n["document"].get("base_number")) if n.get("document") else ("part", n["part"]["id"]) if n.get("part") else None
        p, note, alt = prefs.get(key, ("normal", "", ""))
        n["preference"], n["preference_note"], n["alt_number"] = p, note, alt
        n["alt"] = alt_out(db, alt, alts) if p == "restricted" and alt else None
    # P46 外購件生命週期
    from app.services import part_eol

    lc = part_eol.flags(db, pids)
    for n in nodes:
        f = lc.get(n["part"]["id"]) if n.get("part") else None
        n["lifecycle"] = f["lifecycle"] if f else ("active" if n.get("part") else None)
        n["lifecycle_label"] = f["lifecycle_label"] if f else ""
        n["lifecycle_message"] = f["message"] if f else ""
        n["lifecycle_suggest"] = f["suggest"] if f else ""
        n["last_buy_date"] = f["last_buy_date"] if f else None
    return result


def bom_warnings(result: dict) -> list[str]:
    out = []
    for n in result.get("lines") or []:
        if n.get("preference") == "restricted":
            alt = f"，建議改用 {n['alt']['number']} {n['alt']['name']}" if n.get("alt") else ""
            out.append(f"{n['number']} {n['name']} 已限用（{n['preference_note']}）{alt}")
        elif n.get("lifecycle") in ("eol", "obsolete"):
            alt = f"，建議改用 {n['lifecycle_suggest']}" if n.get("lifecycle_suggest") else ""
            out.append(f"{n['number']} {n['name']} {n['lifecycle_message']}{alt}")
    return out


def annotate_search(db: Session, items: list[dict]) -> list[dict]:
    """BOM 加料搜尋結果加上標記與使用次數：優選件在前、限用件在後，同級依使用次數多到少。"""
    numbers = {x["base_number"] for x in items if x.get("kind") == "document" and x.get("base_number")}
    pids = {x["id"] for x in items if x.get("kind") == "part"}
    prefs = lookup(db, numbers, pids)
    usage = usage_map(db)
    alts: dict = {}
    for x in items:
        key = ("item", x.get("base_number")) if x.get("kind") == "document" else ("part", x["id"])
        p, note, alt = prefs.get(key, ("normal", "", ""))
        x["preference"], x["preference_note"], x["alt_number"] = p, note, alt
        x["alt"] = alt_out(db, alt, alts) if p == "restricted" and alt else None
        x["uses"] = usage.get(key, EMPTY_USAGE)["uses"]
    items.sort(key=lambda x: (PREF_RANK.get(x["preference"], 1), -x["uses"]))
    return items


def annotate_similar(db: Session, result: dict) -> dict:
    """文件頁相似件加上標記與使用次數。"""
    items = result.get("items") or []
    docs = {d.id: d.doc_number for d in db.scalars(select(Document).where(Document.id.in_([x["id"] for x in items]))).all()} if items else {}
    prefs = lookup(db, {n for n in docs.values() if n}, set())
    usage = usage_map(db)
    for x in items:
        key = ("item", docs.get(x["id"]))
        x["preference"] = prefs.get(key, ("normal", "", ""))[0]
        x["preference_note"] = prefs.get(key, ("normal", "", ""))[1]
        x["uses"] = usage.get(key, EMPTY_USAGE)["uses"]
    return result


# ---------------------------------------------------------------- 重複候選


def _pair_key(kind: str, x: int, y: int) -> tuple[int, int]:
    return (x, y) if x < y else (y, x)


def decided_keys(db: Session) -> set[tuple]:
    return {(r.a_kind, r.a_id, r.b_id) for r in db.scalars(select(ReusePair)).all()}


def duplicates(db: Session, kind: str = "item", usage: dict | None = None) -> list[dict]:
    if kind not in KINDS:
        fail(422, "kind 只能是 item 或 part")
    cfg = get_config(db)
    mats = material_codes(db)
    usage = usage_map(db) if usage is None else usage
    done = decided_keys(db)
    pairs = []
    if kind == "item":
        cands = item_cands(db, mats, with_sig=True)
        groups: dict = defaultdict(list)
        for c in cands:
            groups[_norm(c["material"]) or "cat:" + _norm(c["category"])].append(c)
        for group in groups.values():
            for i, a in enumerate(group):
                for b in group[i + 1:]:
                    if not (a["tokens"] & b["tokens"]) and not (a["sig"] and b["sig"]):
                        continue
                    s, reasons = item_similarity(a, b)
                    if s >= cfg["dup_score"]:
                        pairs.append((s, reasons, a, b))
    else:
        cands = part_cands(db, mats)
        by_class: dict = defaultdict(list)
        classes = {pc.id: pc for pc in db.scalars(select(PartClass)).all()}
        for c in cands:
            by_class[c["part_class_id"]].append(c)
        seen = set()
        for cid, group in by_class.items():
            pc = classes.get(cid)
            for i, a in enumerate(group):
                for b in group[i + 1:]:
                    reasons = []
                    s = 0.0
                    if a["model_no"] and _norm(a["model_no"]) == _norm(b["model_no"]):
                        s, reasons = 1.0, [f"型號相同 {b['model_no']}"]
                    elif pc is not None:
                        spec, same = spec_similarity(SimpleNamespace(part_class=pc, part_class_id=pc.id, specs=a["specs"]),
                                                     SimpleNamespace(part_class_id=b["part_class_id"], specs=b["specs"]))
                        if spec is not None and spec >= 0.95:
                            s, reasons = spec, [f"同分類「{pc.name}」規格相同 {spec:.0%}" + (f"（{'、'.join(same[:4])}）" if same else "")]
                    if s and a["manufacturer"] and a["manufacturer"] == b["manufacturer"]:
                        reasons.append("同廠牌")
                    if s:
                        pairs.append((s, reasons, a, b))
                        seen.add((a["id"], b["id"]))
        # 型號相同但分類不同（或沒分類）
        by_model: dict = defaultdict(list)
        for c in cands:
            if c["model_no"]:
                by_model[_norm(c["model_no"])].append(c)
        for group in by_model.values():
            for i, a in enumerate(group):
                for b in group[i + 1:]:
                    if (a["id"], b["id"]) not in seen and (b["id"], a["id"]) not in seen:
                        pairs.append((1.0, [f"型號相同 {b['model_no']}"], a, b))
    alts: dict = {}
    out = []
    for s, reasons, a, b in pairs:
        if a["id"] > b["id"]:
            a, b = b, a
        if (kind, a["id"], b["id"]) in done:
            continue
        ao, bo = cand_out(db, a, usage, alts), cand_out(db, b, usage, alts)
        out.append({"kind": kind, "key": f"{kind}:{a['id']}:{b['id']}", "a": ao, "b": bo, "score": round(s, 3), "reasons": reasons,
                    "suggest_keep": suggest_keep(ao, bo)})
    out.sort(key=lambda x: (-x["score"], x["a"]["number"]))
    return out[:MAX_PAIRS]


def suggest_keep(a: dict, b: dict) -> str:
    """建議保留的一邊：限用的不保留；優選優先；再看使用次數；都一樣保留料號較早的（a）。"""
    def rank(x):
        return (PREF_RANK.get(x["preference"], 1), -x["uses"], -x["projects"])

    return "b" if rank(b) < rank(a) else "a"


def where_used_of(db: Session, kind: str, obj) -> list[dict]:
    from app.services import bom

    if kind == "part":
        return [{"id": e["id"], "number": e["number"], "title": e["title"], "state": e["state"]} for e in bom.where_used(db, part=obj, recursive=False)]
    out: dict[int, dict] = {}
    for d in db.scalars(select(Document).where(Document.doc_number == obj.number)).all():
        for e in bom.where_used(db, document=d, recursive=False):
            out.setdefault(e["id"], {"id": e["id"], "number": e["number"], "title": e["title"], "state": e["state"]})
    return list(out.values())


def decide(db: Session, user: User, kind: str, a_id: int, b_id: int, status: str, keep_id: int | None = None, note: str = "") -> dict:
    if status not in PAIR_STATUS:
        fail(422, "處理方式只能是合併或不是重複")
    if a_id == b_id:
        fail(422, "兩個料號不能相同")
    a_id, b_id = _pair_key(kind, a_id, b_id)
    a, b = _load(db, kind, a_id), _load(db, kind, b_id)
    if db.scalar(select(ReusePair).where(ReusePair.a_kind == kind, ReusePair.a_id == a_id, ReusePair.b_kind == kind, ReusePair.b_id == b_id)):
        fail(409, "這一對料號已經處理過")
    note = (note or "").strip()[:500]
    row = ReusePair(a_kind=kind, a_id=a_id, b_kind=kind, b_id=b_id, status=status, note=note, decided_by_id=user.id)
    used: list[dict] = []
    if status == "merged":
        if keep_id not in (a_id, b_id):
            fail(422, "請選擇要保留的料號")
        keep, drop = (a, b) if keep_id == a_id else (b, a)
        row.keep_kind, row.keep_id = kind, keep.id
        reason = f"與 {number_of(kind, keep)} 重複，已合併" + (f"：{note}" if note else "")
        set_preference(db, user, kind, drop.id, "restricted", reason, number_of(kind, keep), action="reuse_preference")
        used = where_used_of(db, kind, drop)
    db.add(row)
    db.flush()
    audit.log(db, user, "reuse_merge" if status == "merged" else "reuse_dismiss", kind, a_id,
              a=number_of(kind, a), b=number_of(kind, b), keep=number_of(kind, a if keep_id == a_id else b) if status == "merged" else "")
    return {"pair": pair_out(db, row), "where_used": used}


def _brief(db: Session, kind: str, obj_id: int | None) -> dict | None:
    if not obj_id:
        return None
    obj = db.get(Item if kind == "item" else PurchasedPart, obj_id)
    if not obj:
        return {"kind": kind, "id": obj_id, "number": f"#{obj_id}（已刪除）", "name": "", "preference": "normal", "link": ""}
    number = number_of(kind, obj)
    if kind == "item":
        d = _docs_by_number(db, {number}).get(number)
        link = f"/documents/{d.id}" if d else f"/items?q={number}"
    else:
        link = f"/parts/{obj.id}"
    return {"kind": kind, "id": obj.id, "number": number, "name": obj.name, "preference": obj.preference or "normal", "link": link}


def pair_out(db: Session, r: ReusePair) -> dict:
    return {"id": r.id, "kind": r.a_kind, "a": _brief(db, r.a_kind, r.a_id), "b": _brief(db, r.b_kind, r.b_id), "status": r.status,
            "keep": _brief(db, r.keep_kind, r.keep_id) if r.keep_id else None, "note": r.note,
            "decided_by": {"id": r.decided_by.id, "display_name": r.decided_by.display_name}, "decided_at": r.decided_at}


def decisions(db: Session, status: str | None = None) -> list[dict]:
    stmt = select(ReusePair).options(selectinload(ReusePair.decided_by)).order_by(ReusePair.decided_at.desc(), ReusePair.id.desc())
    if status:
        stmt = stmt.where(ReusePair.status == status)
    return [pair_out(db, r) for r in db.scalars(stmt).all()]


def undo(db: Session, user: User, pair_id: int) -> None:
    r = db.get(ReusePair, pair_id)
    if not r:
        fail(404, "找不到處理紀錄")
    audit.log(db, user, "reuse_undo", r.a_kind, r.a_id, status=r.status, b=r.b_id)
    db.delete(r)
    db.flush()


# ---------------------------------------------------------------- 使用清單與統計


def usage_list(db: Session, q: str = "", kind: str = "", preference: str = "", min_uses: int = 0, project_id: int | None = None) -> list[dict]:
    mats = material_codes(db)
    usage = usage_map(db, project_id=project_id)
    cands = []
    if kind in ("", "item"):
        cands += item_cands(db, mats)
    if kind in ("", "part"):
        cands += part_cands(db, mats)
    q = (q or "").strip().lower()
    alts: dict = {}
    out = []
    for c in cands:
        if q and q not in f"{c['number']} {c['name']} {c['spec']} {c['material']}".lower():
            continue
        if preference and c["preference"] != preference:
            continue
        o = cand_out(db, c, usage, alts)
        if o["uses"] < (min_uses or 0):
            continue
        out.append(o)
    out.sort(key=lambda x: (-x["uses"], -x["projects"], x["number"]))
    return out


def _restricted_boms(db: Session, rows: list[dict], prefs: dict) -> list[dict]:
    by_parent: dict[int, list] = defaultdict(list)
    for r in rows:
        if prefs.get(r["key"], ("normal",))[0] == "restricted":
            by_parent[r["parent_id"]].append(r["key"])
    if not by_parent:
        return []
    docs = {d.id: d for d in db.scalars(select(Document).where(Document.id.in_(by_parent)).options(selectinload(Document.versions),
                                                                                                 selectinload(Document.project))).all()}
    names = _names(db, {k for ks in by_parent.values() for k in ks})
    out = []
    for pid, keys in by_parent.items():
        d = docs[pid]
        out.append({"document_id": d.id, "number": d.full_number, "title": d.title, "state": d.state.value,
                    "project": d.project.code if d.project else "",
                    "lines": [{"number": names.get(k, ("", ""))[0], "name": names.get(k, ("", ""))[1], "alt_number": prefs[k][2]}
                              for k in dict.fromkeys(keys)]})
    out.sort(key=lambda x: x["number"])
    return out


def _names(db: Session, keys: set[tuple]) -> dict:
    out = {}
    nums = {k[1] for k in keys if k[0] == "item"}
    pids = {k[1] for k in keys if k[0] == "part"}
    if nums:
        for n, name in db.execute(select(Item.number, Item.name).where(Item.number.in_(nums))):
            out[("item", n)] = (n, name)
    if pids:
        for i, n, name in db.execute(select(PurchasedPart.id, PurchasedPart.part_number, PurchasedPart.name).where(PurchasedPart.id.in_(pids))):
            out[("part", i)] = (n, name)
    return out


def _rate(n: int, total: int) -> float | None:
    return round(n / total, 4) if total else None


def stats(db: Session) -> dict:
    rows = bom_rows(db)
    usage = usage_map(db, rows)
    items = db.execute(select(Item.number, Item.preference).where(Item.status != ItemStatus.inactive)).all()
    parts = db.execute(select(PurchasedPart.id, PurchasedPart.preference).where(PurchasedPart.status == PartStatus.active)).all()

    def summary(keys: list[tuple]) -> dict:
        uses = [usage.get(k, EMPTY_USAGE)["uses"] for k in keys]
        total = len(keys)
        shared = sum(1 for u in uses if u >= 2)
        single = sum(1 for u in uses if u == 1)
        unused = sum(1 for u in uses if u == 0)
        return {"total": total, "shared": shared, "single": single, "unused": unused, "shared_rate": _rate(shared, total),
                "single_rate": _rate(single, total)}

    prefs = lookup(db, {k[1] for k in (r["key"] for r in rows) if k[0] == "item"}, {k[1] for k in (r["key"] for r in rows) if k[0] == "part"})
    preferred_lines = sum(1 for r in rows if prefs.get(r["key"], ("normal",))[0] == "preferred")
    restricted_lines = sum(1 for r in rows if prefs.get(r["key"], ("normal",))[0] == "restricted")
    restricted_boms = _restricted_boms(db, rows, prefs)

    top_keys = sorted(usage, key=lambda k: (-usage[k]["uses"], -usage[k]["projects"]))
    top_keys = [k for k in top_keys if usage[k]["uses"] >= 2][:20]
    names = _names(db, set(top_keys))
    top_prefs = lookup(db, {k[1] for k in top_keys if k[0] == "item"}, {k[1] for k in top_keys if k[0] == "part"})
    top = []
    for k in top_keys:
        number, name = names.get(k, (str(k[1]), ""))
        top.append({"kind": k[0], "number": number, "name": name, "preference": top_prefs.get(k, ("normal",))[0], **usage[k],
                    "link": f"/parts/{k[1]}" if k[0] == "part" else f"/items?q={k[1]}"})

    by_project: dict = defaultdict(lambda: {"children": set(), "lines": 0, "restricted": 0, "preferred": 0})
    for r in rows:
        if not r["project_id"]:
            continue
        p = by_project[r["project_id"]]
        p["children"].add(r["key"])
        p["lines"] += 1
        pref = prefs.get(r["key"], ("normal",))[0]
        p["restricted"] += pref == "restricted"
        p["preferred"] += pref == "preferred"
    projects = {p.id: p for p in db.scalars(select(Project).where(Project.id.in_(by_project))).all()} if by_project else {}
    proj_out = []
    for pid, v in by_project.items():
        n = len(v["children"])
        shared = sum(1 for k in v["children"] if usage.get(k, EMPTY_USAGE)["uses"] >= 2)
        pr = projects.get(pid)
        proj_out.append({"project_id": pid, "code": pr.code if pr else "", "name": pr.name if pr else "", "child_count": n, "shared": shared,
                         "shared_rate": _rate(shared, n), "lines": v["lines"], "preferred_rate": _rate(v["preferred"], v["lines"]),
                         "restricted": v["restricted"]})
    proj_out.sort(key=lambda x: x["code"])

    return {
        "items": summary([("item", n) for n, _ in items]),
        "parts": summary([("part", i) for i, _ in parts]),
        "preferred_count": sum(1 for _, p in items if p == "preferred") + sum(1 for _, p in parts if p == "preferred"),
        "restricted_count": sum(1 for _, p in items if p == "restricted") + sum(1 for _, p in parts if p == "restricted"),
        "bom_lines": len(rows),
        "preferred_lines": preferred_lines,
        "preferred_rate": _rate(preferred_lines, len(rows)),
        "restricted_lines": restricted_lines,
        "restricted_boms": restricted_boms,
        "top": top,
        "projects": proj_out,
        "pending_duplicates": {"item": len(duplicates(db, "item", usage)), "part": len(duplicates(db, "part", usage))},
    }


# ---------------------------------------------------------------- 送審檢查


def precheck(db: Session, docs: list[Document]) -> dict:
    from app.services import part_eol

    cfg = get_config(db)
    mode = cfg["restricted_check"]
    items = []
    if mode != "off":
        for d in docs:
            v = d.latest_version
            if not v or not v.bom_lines:
                continue
            lines = [ln for ln in v.bom_lines if ln.child_document_id or ln.child_part_id]
            numbers = {ln.child_document.doc_number for ln in lines if ln.child_document and ln.child_document.doc_number}
            pids = {ln.child_part_id for ln in lines if ln.child_part_id}
            prefs = lookup(db, numbers, pids)
            lc = part_eol.flags(db, pids)  # P46：即將停產、已停產的外購件也列入
            bad = []
            for ln in lines:
                key = ("item", ln.child_document.doc_number) if ln.child_document else ("part", ln.child_part_id)
                p, note, alt = prefs.get(key, ("normal", "", ""))
                f = lc.get(ln.child_part_id) if not ln.child_document else None
                if p == "restricted":
                    bad.append({"number": ln.raw_number, "name": ln.raw_name, "note": note, "alt_number": alt, "reason": "restricted"})
                elif f and f["lifecycle"] in part_eol.BAD:
                    bad.append({"number": ln.raw_number, "name": ln.raw_name, "note": f["message"], "alt_number": f["suggest"],
                                "reason": f["lifecycle"]})
            if bad:
                items.append({"document_id": d.id, "full_number": d.full_number, "title": d.title, "lines": bad})
    return {"mode": mode, "enabled": mode != "off", "items": items, "blocked": mode == "block" and bool(items)}


def submit_guard(db: Session, docs: list[Document]) -> None:
    p = precheck(db, docs)
    if p["blocked"]:
        x = p["items"][0]
        ln = x["lines"][0]
        more = f" 等 {sum(len(i['lines']) for i in p['items'])} 項" if len(p["items"]) > 1 or len(x["lines"]) > 1 else ""
        alt = f"，建議改用 {ln['alt_number']}" if ln["alt_number"] else ""
        if ln.get("reason", "restricted") == "restricted":
            fail(422, f"BOM 含限用料號：{x['full_number']} 的 {ln['number']} {ln['name']}{alt}{more}，請先修改 BOM")
        fail(422, f"BOM 含停產料號：{x['full_number']} 的 {ln['number']} {ln['name']} {ln['note']}{alt}{more}，請先修改 BOM")


# ---------------------------------------------------------------- 匯出


def export_stats(db: Session) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "料號使用次數"
    ws.append(["類型", "料號", "品名", "規格", "材質", "標記", "原因", "建議改用", "上層組立數", "專案數", "總數量"])
    for x in usage_list(db):
        ws.append(["自製件" if x["kind"] == "item" else "外購件", x["number"], x["name"], x["spec"], x["material"],
                   PREFERENCE.get(x["preference"], ""), x["preference_note"], x["alt_number"], x["uses"], x["projects"], x["quantity"]])
    ws2 = wb.create_sheet("重複候選")
    ws2.append(["類型", "料號 A", "品名 A", "使用 A", "料號 B", "品名 B", "使用 B", "相似度", "理由", "建議保留"])
    usage = usage_map(db)
    for k in KINDS:
        for p in duplicates(db, k, usage):
            a, b = p["a"], p["b"]
            ws2.append(["自製件" if k == "item" else "外購件", a["number"], a["name"], a["uses"], b["number"], b["name"], b["uses"],
                        p["score"], "；".join(p["reasons"]), (a if p["suggest_keep"] == "a" else b)["number"]])
    ws3 = wb.create_sheet("含限用件的 BOM")
    ws3.append(["組立", "名稱", "專案", "狀態", "限用料號", "品名", "建議改用"])
    for r in stats_restricted(db):
        for ln in r["lines"]:
            ws3.append([r["number"], r["title"], r["project"], r["state"], ln["number"], ln["name"], ln["alt_number"]])
    for sheet, widths in ((ws, [8, 16, 24, 18, 10, 6, 28, 16, 10, 8, 8]), (ws2, [8, 16, 22, 8, 16, 22, 8, 8, 40, 16]),
                          (ws3, [18, 24, 10, 10, 16, 22, 16])):
        for i, w in enumerate(widths, start=1):
            sheet.column_dimensions[sheet.cell(row=1, column=i).column_letter].width = w
        for c in sheet[1]:
            c.font = Font(bold=True)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def stats_restricted(db: Session) -> list[dict]:
    rows = bom_rows(db)
    prefs = lookup(db, {r["key"][1] for r in rows if r["key"][0] == "item"}, {r["key"][1] for r in rows if r["key"][0] == "part"})
    return _restricted_boms(db, rows, prefs)

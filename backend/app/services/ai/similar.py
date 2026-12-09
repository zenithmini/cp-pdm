"""相似件搜尋（不需要語言模型）。

- 3D 文件：外形特徵 = 主軸方向的外框尺寸、體積、表面積、D2 形狀分布（表面隨機兩點距離的直方圖，
  除以最大距離，所以與縮放、旋轉無關）。STL 在伺服器計算；STEP 由瀏覽器檢視器計算後回寫。
- 名稱相似度：標題的中文雙字詞＋英數詞 Jaccard。
- 外購件：同分類的數值規格正規化距離＋品名／型號相似度。
"""

import math
import struct

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Document, DocState, DocType, DocumentVersion, GeometrySignature, PurchasedPart
from app.services.ai.text import tokenize
from app.services.versioning import VersioningError
from app.storage import get_storage

BINS = 32
SAMPLES = 4096
MAX_STL_BYTES = 200 * 1024 * 1024
MAX_LAZY = 30  # 一次查詢最多補算幾個 STL 特徵


# ---------------------------------------------------------------- STL 與幾何特徵


def parse_stl(data: bytes) -> np.ndarray:
    """回傳三角形 (N, 3, 3)。支援二進位與 ASCII STL。"""
    if len(data) >= 84:
        n = struct.unpack_from("<I", data, 80)[0]
        if 84 + n * 50 == len(data) and n > 0:
            rec = np.dtype([("normal", "<f4", 3), ("v", "<f4", (3, 3)), ("attr", "<u2")])
            return np.frombuffer(data, dtype=rec, count=n, offset=84)["v"].astype(np.float64)
    text = data.decode("ascii", errors="ignore")
    if "vertex" not in text:
        raise VersioningError(422, "無法解析 STL 檔")
    verts = [list(map(float, line.split()[1:4])) for line in text.splitlines() if line.strip().startswith("vertex")]
    if not verts or len(verts) % 3:
        raise VersioningError(422, "STL 檔的三角形資料不完整")
    return np.asarray(verts, dtype=np.float64).reshape(-1, 3, 3)


def signature_from_triangles(tris: np.ndarray) -> dict:
    tris = np.asarray(tris, dtype=np.float64).reshape(-1, 3, 3)
    a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
    cross = np.cross(b - a, c - a)
    areas = 0.5 * np.linalg.norm(cross, axis=1)
    total = float(areas.sum())
    if total <= 0:
        raise VersioningError(422, "模型沒有面積，無法計算外形特徵")
    volume = float(abs(np.einsum("ij,ij->i", a, np.cross(b, c)).sum()) / 6.0)

    # 依面積在表面取樣（固定亂數種子，結果可重現）
    rng = np.random.default_rng(12345)
    idx = rng.choice(len(tris), size=SAMPLES, p=areas / total)
    r1, r2 = rng.random(SAMPLES), rng.random(SAMPLES)
    s = np.sqrt(r1)
    pts = (1 - s)[:, None] * a[idx] + (s * (1 - r2))[:, None] * b[idx] + (s * r2)[:, None] * c[idx]

    # 主軸方向的外框（與擺放方向無關）
    # 表面的面積加權二次矩（解析解），求主軸
    ssum = a + b + c
    center = (areas[:, None] * ssum / 3).sum(axis=0) / total
    outer = lambda x: np.einsum("ni,nj->nij", x, x)  # noqa: E731
    m2 = (areas[:, None, None] / 12 * (outer(a) + outer(b) + outer(c) + outer(ssum))).sum(axis=0) / total
    _, vecs = np.linalg.eigh(m2 - np.outer(center, center))
    proj = (tris.reshape(-1, 3) - center) @ vecs  # 外框用原始頂點，比取樣點準確
    dims = sorted((float(x) for x in proj.max(axis=0) - proj.min(axis=0)), reverse=True)

    i, j = rng.integers(0, SAMPLES, size=(2, SAMPLES * 2))
    dist = np.linalg.norm(pts[i] - pts[j], axis=1)
    hist, _ = np.histogram(dist / max(float(dist.max()), 1e-12), bins=BINS, range=(0.0, 1.0))
    return {"dims": dims, "volume": volume, "area": total, "d2": (hist / hist.sum()).round(6).tolist()}


def validate_signature(sig: dict) -> dict:
    """驗證瀏覽器回寫的特徵。"""
    try:
        dims = sorted((float(x) for x in sig["dims"]), reverse=True)
        d2 = [float(x) for x in sig["d2"]]
        volume, area = float(sig.get("volume", 0)), float(sig.get("area", 0))
    except (KeyError, TypeError, ValueError):
        raise VersioningError(422, "外形特徵格式錯誤") from None
    if len(dims) != 3 or len(d2) != BINS:
        raise VersioningError(422, f"外形特徵需要 3 個尺寸與 {BINS} 格分布")
    if any(not math.isfinite(x) or x < 0 for x in [*dims, *d2, volume, area]) or dims[0] <= 0 or sum(d2) <= 0:
        raise VersioningError(422, "外形特徵數值不合理")
    total = sum(d2)
    return {"dims": dims, "volume": volume, "area": area, "d2": [round(x / total, 6) for x in d2]}


def save_signature(db: Session, file_id: int, sig: dict, source: str) -> GeometrySignature:
    row = db.get(GeometrySignature, file_id) or GeometrySignature(file_id=file_id)
    row.dims, row.volume, row.area, row.d2, row.source = sig["dims"], sig["volume"], sig["area"], sig["d2"], source
    db.add(row)
    return row


def ensure_stl(db: Session, v: DocumentVersion) -> GeometrySignature | None:
    if not v.filename.lower().endswith(".stl"):
        return db.get(GeometrySignature, v.file_id)
    row = db.get(GeometrySignature, v.file_id)
    if row or v.file.size > MAX_STL_BYTES:
        return row
    try:
        sig = signature_from_triangles(parse_stl(get_storage().read_bytes(v.file.storage_key)))
    except Exception:  # noqa: BLE001  壞檔就略過
        return None
    return save_signature(db, v.file_id, sig, "server")


def geometry_distance(a, b) -> float:
    """0（相同）～1（完全不同）。D2 分布差異為主，外框比例與尺寸大小為輔。"""
    d2 = 0.5 * float(np.abs(np.asarray(a.d2) - np.asarray(b.d2)).sum())
    pa, pb = np.asarray(a.dims) / max(a.dims[0], 1e-9), np.asarray(b.dims) / max(b.dims[0], 1e-9)
    prop = float(np.abs(pa - pb).mean())
    size = abs(math.log(max(a.dims[0], 1e-9) / max(b.dims[0], 1e-9)))
    size = min(size / math.log(4), 1.0)  # 大小差 4 倍以上視為完全不同
    return min(1.0, 0.6 * min(d2 * 2, 1.0) + 0.25 * min(prop * 2, 1.0) + 0.15 * size)


# ---------------------------------------------------------------- 名稱相似度


def name_similarity(a: str, b: str) -> float:
    ta, tb = set(tokenize(a)), set(tokenize(b))
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


# ---------------------------------------------------------------- 相似文件


def _doc_out(doc: Document, score: float, reasons: list[str], thumb_file_id: int | None) -> dict:
    v = doc.latest_version
    return {
        "id": doc.id,
        "number": doc.full_number,
        "title": doc.title,
        "doc_type": doc.doc_type.value,
        "state": doc.state.value,
        "version_id": v.id if v else None,
        "has_thumbnail": bool(v and v.file.thumbnail_key),
        "score": round(score, 3),
        "reasons": reasons,
    }


def similar_documents(db: Session, doc: Document, limit: int = 12) -> dict:
    v = doc.latest_version
    own = ensure_stl(db, v) if v else None

    # 候選：其他文件的最新版本
    latest_ids = {d.id: d.latest_version for d in db.scalars(select(Document).where(Document.id != doc.id, Document.state != DocState.obsolete)).all()}
    candidates = {i: lv for i, lv in latest_ids.items() if lv}

    sigs: dict[int, GeometrySignature] = {}
    if own:
        file_ids = {lv.file_id for lv in candidates.values()}
        sigs = {s.file_id: s for s in db.scalars(select(GeometrySignature).where(GeometrySignature.file_id.in_(file_ids))).all()} if file_ids else {}
        missing = [lv for lv in candidates.values() if lv.file_id not in sigs and lv.filename.lower().endswith(".stl")]
        for lv in missing[:MAX_LAZY]:
            row = ensure_stl(db, lv)
            if row:
                sigs[lv.file_id] = row
    db.commit()

    results = []
    for doc_id, lv in candidates.items():
        other = lv.document
        reasons, geo = [], None
        sig = sigs.get(lv.file_id)
        if own and sig:
            geo = 1 - geometry_distance(own, sig)
            reasons.append(f"外形相似 {geo:.0%}")
            if lv.file_id == v.file_id:
                reasons.append("檔案內容相同")
        same_kind = other.doc_type == doc.doc_type or {other.doc_type, doc.doc_type} == {DocType.model_3d, DocType.drawing_2d}
        name = name_similarity(doc.title, other.title) if same_kind else 0.0
        if name >= 0.2:
            reasons.append(f"名稱相似 {name:.0%}")
        score = 0.75 * geo + 0.25 * name if geo is not None else 0.6 * name
        if score >= 0.3 and reasons:
            results.append(_doc_out(other, score, reasons, lv.file_id))
    results.sort(key=lambda r: -r["score"])
    return {
        "has_geometry": own is not None,
        "geometry_hint": None if own or not v else "這個檔案還沒有外形特徵：STL 會自動計算；STEP 請在 3D 預覽開啟一次",
        "items": results[:limit],
    }


# ---------------------------------------------------------------- 相似外購件


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def spec_similarity(part: PurchasedPart, other: PurchasedPart) -> tuple[float | None, list[str]]:
    if not part.part_class or other.part_class_id != part.part_class_id:
        return None, []
    scores, close = [], []
    for f in part.part_class.spec_fields:
        a, b = (part.specs or {}).get(f["key"]), (other.specs or {}).get(f["key"])
        if a in (None, "") or b in (None, ""):
            continue
        if f["type"] == "number" and _num(a) is not None and _num(b) is not None:
            a, b = _num(a), _num(b)
            s = 1.0 if a == b else max(0.0, 1 - abs(a - b) / max(abs(a), abs(b)))
        else:
            s = 1.0 if str(a).strip().lower() == str(b).strip().lower() else 0.0
        scores.append(s)
        if s >= 0.999:
            close.append(f["label"])
    if not scores:
        return None, []
    return sum(scores) / len(scores), close


def similar_parts(db: Session, part: PurchasedPart, limit: int = 12) -> list[dict]:
    q = select(PurchasedPart).where(PurchasedPart.id != part.id)
    out = []
    for other in db.scalars(q).all():
        spec, same = spec_similarity(part, other)
        name = max(name_similarity(part.name, other.name), name_similarity(part.model_no or "", other.model_no or ""))
        reasons = []
        if spec is not None:
            reasons.append(f"規格接近 {spec:.0%}" + (f"（相同：{'、'.join(same[:4])}）" if same else ""))
        if name >= 0.2:
            reasons.append(f"品名／型號相似 {name:.0%}")
        if other.manufacturer and other.manufacturer == part.manufacturer and reasons:
            reasons.append("同廠牌")
        score = 0.7 * spec + 0.3 * name if spec is not None else 0.6 * name
        if score >= 0.3 and reasons:
            out.append(
                {
                    "id": other.id,
                    "number": other.part_number,
                    "title": other.name,
                    "manufacturer": other.manufacturer,
                    "model_no": other.model_no,
                    "status": other.status.value,
                    "class_name": other.part_class.name if other.part_class else "",
                    "specs": other.specs or {},
                    "score": round(score, 3),
                    "reasons": reasons,
                }
            )
    out.sort(key=lambda r: -r["score"])
    return out[:limit]

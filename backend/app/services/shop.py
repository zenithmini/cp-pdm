"""現場平板看圖（P74）：掃描或輸入圖號、料號、機台序號，直接開最新發行版圖面。

現場只看發行版：沒有發行版的文件只回狀態，不給工作中的版本。
"""

from __future__ import annotations

import re
from pathlib import PurePath
from urllib.parse import unquote

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import AuditLog, Document, DocState, DocType, DocumentVersion, FileObject, SystemSetting, User
from app.services import audit, bom, impact, machines, qr
from app.services.versioning import VersioningError, find_by_number

KEY = "shop"
DEFAULTS = {"offline_limit": 20, "idle_logout_minutes": 0}
LIMITS = {"offline_limit": (0, 100), "idle_logout_minutes": (0, 480)}
RECENT = 20
SOURCES = ("scan", "number", "machine", "recent")
# 現場先看 2D 工程圖，其次 3D，再來其他文件
PRIORITY = [DocType.drawing_2d, DocType.model_3d, DocType.standard, DocType.form, DocType.catalog, DocType.calculation, DocType.other]
TYPE_LABEL = {
    "drawing_2d": "2D 工程圖", "model_3d": "3D 模型", "standard": "規範", "form": "表單",
    "catalog": "型錄", "calculation": "計算書", "other": "其他",
}
QR_TOKEN = re.compile(r"^\d{1,12}-[A-Za-z0-9_-]{6,}$")


def fail(status: int, message: str):
    raise VersioningError(status, message)


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = dict(row.value) if row else {}
    return {**DEFAULTS, **{k: v[k] for k in DEFAULTS if k in v}}


def save_config(db: Session, value: dict, user: User) -> dict:
    value = value or {}
    cfg = get_config(db)
    for k, (lo, hi) in LIMITS.items():
        if k not in value:
            continue
        try:
            n = int(value[k])
        except (TypeError, ValueError):
            fail(422, "設定值要是整數")
        if not lo <= n <= hi:
            label = "離線快取份數" if k == "offline_limit" else "閒置自動登出分鐘數"
            fail(422, f"{label}要在 {lo}～{hi} 之間")
        cfg[k] = n
    row = db.get(SystemSetting, KEY) or SystemSetting(key=KEY)
    row.value = cfg
    row.updated_by_id = user.id
    db.add(row)
    audit.log(db, user, "shop_settings", "system", None, **cfg)
    db.flush()
    return cfg


# ---------------------------------------------------------------- 文件


def _ext(v: DocumentVersion) -> str:
    return PurePath(v.filename).suffix.lower().lstrip(".")


def pdf_url(v: DocumentVersion) -> str | None:
    """看圖用的 PDF：檔案本身是 PDF 就用預覽，否則用 CAD 轉出的 PDF；都沒有回 None。"""
    base = f"/api/documents/{v.document_id}/versions/{v.id}"
    if _ext(v) == "pdf":
        return f"{base}/download?inline=true"
    if any(r.kind == "pdf" for r in v.file.renditions):
        return f"{base}/rendition/pdf"
    return None


def version_brief(v: DocumentVersion | None) -> dict | None:
    if not v:
        return None
    return {
        "id": v.id,
        "revision": v.revision,
        "full_number": v.full_number,
        "filename": v.filename,
        "ext": _ext(v),
        "released_at": v.released_at.isoformat() if v.released_at else None,
        "pdf_url": pdf_url(v),
        "thumbnail_url": f"/api/documents/{v.document_id}/versions/{v.id}/thumbnail",
        "qr_token": qr.token_for(v.id),
    }


def released_revision(doc: Document, revision: str | None) -> DocumentVersion | None:
    if not revision:
        return None
    rows = [v for v in doc.versions if v.released_at and v.revision == revision]
    return rows[-1] if rows else None


def verdict_of(doc: Document, scanned: DocumentVersion | None = None) -> str:
    latest = doc.latest_released_version
    if doc.state == DocState.obsolete:
        return "obsolete"
    if scanned is not None:
        if scanned.released_at is None:
            return "unreleased"
        return "latest" if latest and latest.id == scanned.id else "superseded"
    return "latest" if latest else "unreleased"


def doc_match(db: Session, doc: Document, scanned: DocumentVersion | None = None) -> dict:
    latest = doc.latest_released_version
    work = impact.open_work(db, doc)
    changes = [
        {"kind": kind, "label": label, "number": r.number, "title": r.title}
        for kind, label, rows in (
            ("review", "發行審核", work["reviews"]), ("ecr", "變更申請 ECR", work["ecrs"]), ("ecn", "變更通知 ECN", work["ecns"])
        )
        for r in rows
    ]
    return {
        "document_id": doc.id,
        "doc_number": doc.doc_number,
        "number": latest.full_number if latest else doc.full_number,
        "title": doc.title,
        "doc_type": doc.doc_type.value,
        "doc_type_label": TYPE_LABEL.get(doc.doc_type.value, doc.doc_type.value),
        "state": doc.state.value,
        "verdict": verdict_of(doc, scanned),
        "scanned": version_brief(scanned) if scanned is not None and scanned.released_at else None,
        "scanned_revision": scanned.revision if scanned is not None else None,
        "latest": version_brief(latest),
        "changes": changes,
    }


def _qr_version(db: Session, code: str) -> DocumentVersion | None:
    token = code
    if "/q/" in code:
        token = code.split("/q/", 1)[1]
        token = re.split(r"[/?#\s]", token, maxsplit=1)[0]
    if not QR_TOKEN.match(token):
        return None
    vid = qr.parse(token)
    return db.get(DocumentVersion, vid) if vid else None


def _docs_by_number(db: Session, code: str) -> list[tuple[Document, str | None]]:
    """同編號的各類文件；輸入含版次時一起回傳輸入的版次。"""
    out: list[tuple[Document, str | None]] = []
    seen: set[int] = set()
    for text in dict.fromkeys([code, code.upper()]):
        for t in PRIORITY:
            doc = find_by_number(db, text, t)
            if not doc or doc.id in seen:
                continue
            seen.add(doc.id)
            rev = None
            if doc.revision_in_number and text != doc.doc_number and text.startswith(doc.doc_number):
                rev = text[len(doc.doc_number):] or None
            out.append((doc, rev))
        if out:
            break
    return out


def lookup(db: Session, user: User, code: str) -> dict:
    code = (code or "").strip()
    if not code:
        fail(422, "請掃描或輸入圖號、料號或機台序號")
    v = _qr_version(db, code)
    if v is not None:
        return {"kind": "qr", "code": code, "matches": [doc_match(db, v.document, scanned=v)]}
    if "/q/" in code or QR_TOKEN.match(code):
        fail(404, "這個 QR 碼無效")
    found = _docs_by_number(db, code)
    if found:
        matches = []
        for doc, rev in found:
            scanned = None
            if rev:
                scanned = next((x for x in reversed(doc.versions) if x.revision == rev), None)
            m = doc_match(db, doc, scanned=scanned)
            if rev and scanned is None:
                m["scanned_revision"] = rev
                m["verdict"] = "unknown_revision" if m["verdict"] != "obsolete" else "obsolete"
            matches.append(m)
        return {"kind": "document", "code": code, "matches": matches}
    m = machines.by_serial(db, code)
    if m:
        return {"kind": "machine", "code": code, "serial": m.serial, "matches": []}
    from app.services import gauges

    gm = re.search(r"[?&]g=([^&#]+)", code)
    g = gauges.by_number(db, unquote(gm.group(1)) if gm else code)
    if g:
        return {"kind": "gauge", "code": code, "gauge_id": g.id, "number": g.number, "matches": []}
    fail(404, f"找不到「{code}」：請確認圖號、料號、機台序號或量具編號")


# ---------------------------------------------------------------- 機台


def _load_docs(db: Session, ids) -> dict[int, Document]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    rows = db.scalars(
        select(Document)
        .where(Document.id.in_(ids))
        .options(selectinload(Document.versions).selectinload(DocumentVersion.file).selectinload(FileObject.renditions))
    ).all()
    return {d.id: d for d in rows}


def _row(doc: Document | None, revision: str | None, **base) -> dict:
    v = released_revision(doc, revision) if doc else None
    latest = doc.latest_released_version if doc else None
    return {
        **base,
        "document_id": doc.id if doc else None,
        "revision": revision,
        "current_revision": latest.revision if latest else None,
        "lag": bool(v and latest and latest.id != v.id),
        "obsolete": bool(doc and doc.state == DocState.obsolete),
        "version": version_brief(v),
    }


def machine_view(db: Session, serial: str) -> dict:
    m = machines.by_serial(db, serial)
    if not m:
        fail(404, f"找不到機台序號 {serial}")
    model = m.model_document
    rows: list[dict] = []
    if m.config_frozen_at:
        lines = list(m.config_lines)
        docs = _load_docs(db, [ln.document_id for ln in lines])
        for ln in lines:
            rows.append(_row(docs.get(ln.document_id), ln.revision, level=ln.level, path=ln.path, find_no=ln.find_no, kind=ln.kind,
                             number=ln.number, name=ln.name, quantity=ln.quantity, total_quantity=ln.total_quantity, unit=ln.unit))
        basis = "frozen"
    else:
        top = model.latest_released_version
        if top:
            tree = bom.expand(db, model, top, released_only=True)
            nodes = list(bom.iter_nodes(tree["lines"]))
            docs = _load_docs(db, [model.id] + [n["document"]["id"] for n in nodes if n.get("document")])
            rows.append(_row(docs[model.id], top.revision, level=0, path="", find_no="", kind="document", number=top.full_number,
                             name=model.title, quantity=1, total_quantity=1, unit="SET"))
            for n in nodes:
                d = docs.get(n["document"]["id"]) if n.get("document") else None
                number = n["number"]
                if d and n.get("revision"):
                    number = f"{d.doc_number}{n['revision']}" if d.revision_in_number else d.doc_number
                rows.append(_row(d, n.get("revision"), level=n["level"], path=n["path"], find_no=n["find_no"] or "", kind=n["kind"],
                                 number=number, name=n["name"] or "", quantity=n["quantity"], total_quantity=n["total_quantity"],
                                 unit=n["unit"] or "PCS"))
        basis = "latest"
    return {
        "id": m.id,
        "serial": m.serial,
        "status": m.status,
        "status_label": machines.STATUS.get(m.status, m.status),
        "customer": m.customer,
        "site": m.site,
        "order_no": m.order_no,
        "shipped_on": m.shipped_on.isoformat() if m.shipped_on else None,
        "config_frozen_at": m.config_frozen_at.isoformat() if m.config_frozen_at else None,
        "config_as_of": m.config_as_of.isoformat() if m.config_as_of else None,
        "options_label": "、".join(x["name"] for x in m.options_snapshot or []),
        "model": {"id": model.id, "number": model.full_number, "title": model.title},
        "basis": basis,
        "rows": rows,
        "lag_count": sum(1 for r in rows if r["lag"]),
    }


# ---------------------------------------------------------------- 看圖紀錄


def record_view(db: Session, user: User, document_id: int, version_id: int, source: str) -> None:
    doc = db.get(Document, document_id)
    v = db.get(DocumentVersion, version_id)
    if not doc or not v or v.document_id != doc.id:
        fail(404, "找不到這份圖面")
    if not v.released_at:
        fail(409, "現場只能看發行版")
    audit.log(db, user, "shop_view", "document", doc.id, version=v.label, revision=v.revision, version_id=v.id,
              source=source if source in SOURCES else "number")


def recent(db: Session, user: User, limit: int = RECENT) -> list[dict]:
    logs = db.scalars(
        select(AuditLog)
        .where(AuditLog.user_id == user.id, AuditLog.action == "shop_view")
        .order_by(AuditLog.id.desc())
        .limit(limit * 10)
    ).all()
    picked: dict[int, AuditLog] = {}
    for lg in logs:
        if lg.entity_id and lg.entity_id not in picked:
            picked[lg.entity_id] = lg
            if len(picked) >= limit:
                break
    docs = _load_docs(db, picked)
    out = []
    for doc_id, lg in picked.items():
        doc = docs.get(doc_id)
        if not doc:
            continue
        latest = doc.latest_released_version
        viewed = (lg.detail or {}).get("revision")
        out.append({
            "document_id": doc.id,
            "number": latest.full_number if latest else doc.full_number,
            "title": doc.title,
            "doc_type_label": TYPE_LABEL.get(doc.doc_type.value, doc.doc_type.value),
            "viewed_at": lg.created_at.isoformat(),
            "viewed_revision": viewed,
            "viewed_version_id": (lg.detail or {}).get("version_id"),
            "latest": version_brief(latest),
            "verdict": verdict_of(doc),
        })
    return out


def check(db: Session, ids: list[int]) -> dict[str, dict]:
    docs = _load_docs(db, ids[:200])
    out = {}
    for d in docs.values():
        latest = d.latest_released_version
        out[str(d.id)] = {"latest_version_id": latest.id if latest else None, "latest_revision": latest.revision if latest else None,
                          "verdict": verdict_of(d)}
    return out


def document_view(db: Session, document_id: int, version_id: int | None = None) -> dict:
    """看圖頁：預設最新發行版；機台頁會指定該機台組態的版次（必須是發行版）。"""
    doc = _load_docs(db, [document_id]).get(document_id)
    if not doc:
        fail(404, "找不到這份圖面")
    out = doc_match(db, doc)
    if version_id:
        v = next((x for x in doc.versions if x.id == version_id), None)
        if not v or not v.released_at:
            fail(404, "這個版次不是發行版")
        out["selected"] = version_brief(v)
    else:
        out["selected"] = out["latest"]
    return out


"""圖面 QR 碼查詢（P25）：現場用手機掃描圖面上的 QR 碼，確認手上這張是不是最新版。

不登入只看狀態（管理員可關閉）；登入後另外給文件 id 與最新發行版，供開啟 PDF。
"""

from fastapi import APIRouter, HTTPException, Request

from app.deps import DB, OptionalUser
from app.models import DocState, DocumentVersion
from app.services import approval_stamp, audit, field_reports, impact, login_guard, qr

router = APIRouter(prefix="/api/qr", tags=["qr"])


def _rev(v: DocumentVersion | None) -> dict | None:
    if not v:
        return None
    return {"revision": v.revision, "released_at": v.released_at, "full_number": v.full_number}


def _report_enabled(db, user) -> bool:
    fr = field_reports.get_config(db)
    return bool(fr["enabled"] and (user is not None or fr["public"]))


@router.get("/{token}")
def lookup(db: DB, user: OptionalUser, token: str, request: Request):
    ip = login_guard.client_ip(request)
    if login_guard.rate_limited(db, "qr", ip, limit=120, minutes=10):
        db.commit()
        raise HTTPException(429, "查詢太頻繁，請稍後再試")
    cfg = approval_stamp.get_config(db)
    if user is None and not cfg["qr_public"]:
        db.commit()
        raise HTTPException(401, "請先登入")
    vid = qr.parse(token)
    v = db.get(DocumentVersion, vid) if vid else None
    if not v:
        db.commit()
        raise HTTPException(404, "這個 QR 碼無效")
    doc = v.document
    latest = doc.latest_released_version
    if doc.state == DocState.obsolete:
        verdict = "obsolete"
    elif v.released_at is None:
        verdict = "unreleased"
    elif latest and latest.id == v.id:
        verdict = "latest"
    else:
        verdict = "superseded"

    work = impact.open_work(db, doc)
    changes = []
    for kind, label, rows, link in (
        ("review", "發行審核", work["reviews"], "/reviews/{}"),
        ("ecr", "變更申請 ECR", work["ecrs"], "/changes/ecr/{}"),
        ("ecn", "變更通知 ECN", work["ecns"], "/changes/ecn/{}"),
    ):
        for r in rows:
            item = {"kind": kind, "label": label, "number": r.number}
            if user:
                item |= {"title": r.title, "link": link.format(r.id)}
            changes.append(item)

    out = {
        "number": v.full_number or doc.doc_number or "",
        "title": doc.title,
        "doc_type": doc.doc_type.value,
        "scanned": _rev(v),
        "latest": _rev(latest),
        "is_latest": verdict == "latest",
        "state": doc.state.value,
        "verdict": verdict,
        "changes": changes,
        "logged_in": user is not None,
        "report_enabled": _report_enabled(db, user),
    }
    if user:
        out |= {"document_id": doc.id, "latest_version_id": latest.id if latest else None, "version_id": v.id}
    audit.log(db, user, "qr_scan", "document", doc.id, version=v.label, verdict=verdict, ip=ip if user is None else None)
    db.commit()
    return out

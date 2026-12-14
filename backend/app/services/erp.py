"""ERP 通用介面：API 金鑰與發行 webhook。

- API 金鑰格式 pdm_<前綴8碼>_<隨機>，資料庫只存 SHA-256；建立時只顯示一次完整金鑰
- webhook（選用）：設定 PDM_WEBHOOK_URL 後，有 BOM 的文件發行時 POST JSON 通知，
  Header X-PDM-Signature: sha256=<HMAC-SHA256(PDM_WEBHOOK_SECRET, body)>；
  在資料庫 commit 之後才送出，失敗只記錄，不影響發行
"""

import hashlib
import hmac
import json
import logging
import secrets
import urllib.error
import urllib.request
from datetime import timedelta

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    ApiKey,
    Document,
    DocumentVersion,
    ErpOutbox,
    Item,
    PartStatus,
    PurchasedPart,
    Role,
    User,
    number_with_revision,
    utcnow,
)

log = logging.getLogger("pdm.erp")

_PENDING = "pdm_pending_webhooks"


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def create_key(db: Session, name: str, user: User, scopes: list[str] | None = None) -> tuple[ApiKey, str]:
    prefix = secrets.token_hex(4)
    key = f"pdm_{prefix}_{secrets.token_urlsafe(24)}"
    row = ApiKey(name=name, prefix=prefix, key_hash=hash_key(key), created_by=user, scopes=scopes or ["erp"])
    db.add(row)
    db.flush()
    return row, key


def verify_key(db: Session, key: str | None) -> ApiKey | None:
    if not key:
        return None
    row = db.scalar(select(ApiKey).where(ApiKey.key_hash == hash_key(key.strip())))
    if not row or not row.is_active:
        return None
    row.last_used_at = utcnow()
    return row


# ---------------------------------------------------------------- webhook


def sign(body: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def released_payload(db: Session, doc: Document, version: DocumentVersion) -> dict:
    from app.services import bom

    tree = bom.expand(db, doc, version, levels=1, released_only=True)
    return {
        "event": "bom.released",
        "number": number_with_revision(doc, version.revision),
        "base_number": doc.doc_number,
        "title": doc.title,
        "doc_type": doc.doc_type.value,
        "revision": version.revision,
        "released_at": version.released_at.isoformat() if version.released_at else None,
        "lines": bom.erp_lines(tree),
    }


def on_released(db: Session, doc: Document, version: DocumentVersion) -> None:
    """發行時呼叫：有 BOM 而且設定了 webhook，就排入 commit 後送出。"""
    if not get_settings().webhook_url or not version.bom_lines:
        return
    db.info.setdefault(_PENDING, []).append(released_payload(db, doc, version))


def post_json(url: str, payload: dict) -> str:
    """POST JSON（附 HMAC 簽章）。成功回傳空字串，失敗回傳錯誤訊息。"""
    s = get_settings()
    body = json.dumps(payload, ensure_ascii=False, default=str).encode()
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Content-Type", "application/json; charset=utf-8")
    req.add_header("User-Agent", "PDM-Webhook/1.0")
    if s.webhook_secret:
        req.add_header("X-PDM-Signature", sign(body, s.webhook_secret))
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            if 200 <= resp.status < 300:
                return ""
            return f"HTTP {resp.status}"
    except urllib.error.HTTPError as e:
        return f"HTTP {e.code} {e.reason}"
    except Exception as e:  # noqa: BLE001
        return f"{type(e).__name__}: {getattr(e, 'reason', None) or e}"[:500]


def send_webhook(payload: dict) -> bool:
    err = post_json(get_settings().webhook_url, payload)
    if err:
        log.error("webhook 送出失敗：%s %s：%s", payload.get("event"), payload.get("number"), err)
    return not err


@event.listens_for(Session, "after_commit")
def _send_after_commit(session: Session) -> None:
    pending = session.info.pop(_PENDING, None)
    if not pending:
        return
    from app.tasks import schedule_webhook

    for payload in pending:
        schedule_webhook(payload)


@event.listens_for(Session, "after_rollback")
def _drop_after_rollback(session: Session) -> None:
    session.info.pop(_PENDING, None)
    session.info.pop(_OUTBOX, None)
    session.info.pop(_QUEUED, None)


# ---------------------------------------------------------------- 料號同步（P19）

_OUTBOX = "pdm_pending_outbox"  # commit 後要推送的 outbox id
_QUEUED = "pdm_queued_outbox"  # 這個交易裡已排入的事件，同一筆料號合併成一筆
BACKOFF_MINUTES = [5, 30, 120, 720, 720]  # 第 1～5 次失敗後隔多久重試
MAX_ATTEMPTS = 6
UPSERT, INACTIVATED = "item.upsert", "item.inactivated"


def item_payload(db: Session, item: Item) -> dict:
    from app.services import items

    docs = items.documents_for(db, item.number)
    rel = [d for d in docs if d.latest_released_version]
    assembly = any(d.latest_released_version.bom_lines for d in rel)
    return {
        "kind": "make",
        "number": item.number,
        "name": item.name,
        "spec": item.spec,
        "material": item.material,
        "unit": item.unit,
        "category": item.category,
        "weight": item.weight,
        "heat_treatment": item.heat_treatment,
        "surface_treatment": item.surface_treatment,
        "status": item.status.value,
        "revision": item.released_revision or None,
        "assembly": assembly,
        "documents": [
            {
                "number": number_with_revision(d, d.latest_released_version.revision),
                "doc_type": d.doc_type.value,
                "revision": d.latest_released_version.revision,
            }
            for d in rel
        ],
        "updated_at": (item.updated_at or utcnow()).isoformat(),
    }


def part_payload(part: PurchasedPart) -> dict:
    return {
        "kind": "buy",
        "number": part.part_number,
        "name": part.name,
        "spec": "、".join(f"{k}={v}" for k, v in (part.specs or {}).items() if v not in (None, "")),
        "specs": part.specs or {},
        "unit": part.unit or "PCS",
        "status": "inactive" if part.status == PartStatus.discontinued else "active",
        "manufacturer": part.manufacturer,
        "model_no": part.model_no,
        "vendor_code": part.vendor.code if part.vendor else "",
        "vendor_name": part.vendor.name if part.vendor else "",
        "unit_price": part.unit_price,
        "currency": part.currency,
        "lead_time_days": part.lead_time_days,
        # P46 生命週期與替代料
        "lifecycle": part.lifecycle or "active",
        "eol_notice_date": part.eol_notice_date.isoformat() if part.eol_notice_date else None,
        "last_buy_date": part.last_buy_date.isoformat() if part.last_buy_date else None,
        "obsolete_date": part.obsolete_date.isoformat() if part.obsolete_date else None,
        "alternates": [
            {"number": a.alt_part.part_number, "compatibility": a.compatibility, "verified": a.verified_at is not None}
            for a in part.alternates
        ],
        "updated_at": (part.updated_at or utcnow()).isoformat(),
    }


def queue(db: Session, entity_type: str, entity, event: str, payload: dict | None = None) -> ErpOutbox:
    """排入一筆同步事件。同一個交易裡同一筆料號只留一筆（內容取最新）；commit 後推送。

    entity_type：item 自製件、part 外購件、ecn 工程變更生效（P44，payload 由呼叫端提供，同一事件類型合併）、
    spare_quote 備品報價單下單（P47，payload 由呼叫端提供）。
    """
    db.flush()
    if payload is None:
        payload = item_payload(db, entity) if entity_type == "item" else part_payload(entity)
    number = entity.part_number if entity_type == "part" else entity.number
    key = (entity_type, entity.id, event) if entity_type == "ecn" else (entity_type, entity.id)
    queued: dict = db.info.setdefault(_QUEUED, {})
    row = queued.get(key)
    if row is None:
        row = ErpOutbox(entity_type=entity_type, entity_id=entity.id, attempts=0, last_error="", ack_status="", ack_message="")
        db.add(row)
        queued[key] = row
    row.number, row.event, row.payload = number, event, payload
    row.push_status = "pending" if get_settings().item_webhook_url else "skipped"
    db.flush()
    if row.push_status == "pending" and row.id not in db.info.setdefault(_OUTBOX, []):
        db.info[_OUTBOX].append(row.id)
    return row


def message(row: ErpOutbox) -> dict:
    """推送與拉取共用的事件格式。"""
    body_key = row.entity_type if row.entity_type in ("ecn", "spare_quote") else "item"
    return {"id": row.id, "event": row.event, "created_at": row.created_at.isoformat() if row.created_at else None, body_key: row.payload}


def push(db: Session, row: ErpOutbox) -> bool:
    """推送一筆事件並記錄結果；失敗依退避排下次重試，最後一次失敗通知管理員。"""
    url = get_settings().item_webhook_url
    if not url:
        row.push_status = "skipped"
        return False
    err = post_json(url, message(row))
    row.attempts += 1
    now = utcnow()
    if not err:
        row.push_status, row.sent_at, row.last_error, row.next_attempt_at = "sent", now, "", None
        return True
    row.push_status, row.last_error = "failed", err
    if row.attempts < MAX_ATTEMPTS:
        row.next_attempt_at = now + timedelta(minutes=BACKOFF_MINUTES[min(row.attempts, len(BACKOFF_MINUTES)) - 1])
    else:
        row.next_attempt_at = None
        from app.services.notify import notify

        admins = db.scalars(select(User).where(User.role == Role.admin, User.is_active.is_(True))).all()
        notify(db, admins, f"料號 {row.number} 送 ERP 失敗", f"已重試 {row.attempts} 次：{err}", "/items?tab=erp")
    log.warning("料號事件 %s（%s）推送失敗：%s", row.id, row.number, err)
    return False


def deliver(ids: list[int]) -> None:
    """背景工作：推送指定的事件（各自 commit）。"""
    from app.db import SessionLocal

    with SessionLocal() as db:
        for i in ids:
            row = db.get(ErpOutbox, i)
            if row and row.push_status == "pending":
                push(db, row)
                db.commit()


def retry_due(db: Session, now=None) -> int:
    """重送到了重試時間的失敗事件，回傳處理件數。"""
    now = now or utcnow()
    db.flush()
    rows = db.scalars(
        select(ErpOutbox)
        .where(ErpOutbox.push_status == "failed", ErpOutbox.next_attempt_at.is_not(None), ErpOutbox.next_attempt_at <= now)
        .order_by(ErpOutbox.id)
    ).all()
    for row in rows:
        push(db, row)
    return len(rows)


@event.listens_for(Session, "after_commit")
def _push_after_commit(session: Session) -> None:
    session.info.pop(_QUEUED, None)
    ids = session.info.pop(_OUTBOX, None)
    if not ids:
        return
    from app.tasks import schedule_erp_push

    schedule_erp_push(ids)

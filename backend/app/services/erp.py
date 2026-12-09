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
import urllib.request

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import ApiKey, Document, DocumentVersion, User, number_with_revision, utcnow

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


def send_webhook(payload: dict) -> bool:
    s = get_settings()
    body = json.dumps(payload, ensure_ascii=False).encode()
    req = urllib.request.Request(s.webhook_url, data=body, method="POST")
    req.add_header("Content-Type", "application/json; charset=utf-8")
    req.add_header("User-Agent", "PDM-Webhook/1.0")
    if s.webhook_secret:
        req.add_header("X-PDM-Signature", sign(body, s.webhook_secret))
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return 200 <= resp.status < 300
    except Exception:  # noqa: BLE001
        log.exception("webhook 送出失敗：%s %s", payload.get("event"), payload.get("number"))
        return False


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

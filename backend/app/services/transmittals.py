"""發圖單（P17）：登記發給客戶、製造廠、協力廠的文件與版次。

- 草稿可以增刪文件；發出後版次鎖定，產生封面 PDF 與檔案包（PDF 依設定蓋發圖浮水印）
- 登記對方回覆代碼與意見（可附檔）；代碼 C（退回修改）通知發出人
- 文件發行新版次時，通知拿到舊版的發圖單發出人考慮重發
- 送審核可的發圖單超過期望回覆日仍未回覆，每日提醒發出人（之後每 7 天一次）
"""

import io
import logging
import tempfile
import zipfile
from collections import Counter
from datetime import date
from pathlib import Path

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    DocState,
    Document,
    DocumentVersion,
    Project,
    Recipient,
    Transmittal,
    TransmittalItem,
    TransmittalPurpose,
    TransmittalStatus,
    User,
    number_with_revision,
    utcnow,
)
from app.services import audit, pdf_brand, reports
from app.services.notify import notify

log = logging.getLogger("pdm.transmittals")

PURPOSE_LABEL = {
    "for_approval": "送審核可",
    "for_construction": "製造／加工",
    "for_reference": "參考",
    "for_quotation": "報價",
}
STAMP_LABEL = {"for_approval": "送審用", "for_construction": "製造用", "for_reference": "參考用", "for_quotation": "報價用"}
STATUS_LABEL = {"draft": "草稿", "issued": "已發出", "replied": "已回覆", "cancelled": "作廢"}
REPLY_CODES = {"A": "核可", "B": "依意見修改後核可", "C": "退回修改", "D": "僅供參考／不需回覆"}
FORMATS = {"pdf": "PDF", "original": "原檔", "both": "PDF＋原檔"}
FORMAT_KEYS = tuple(FORMATS)
UNRELEASED_OK = {TransmittalPurpose.for_reference, TransmittalPurpose.for_quotation}
WEEKLY = 7
TYPE_LABEL = reports.TYPE_LABEL


class TransmittalError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def today() -> date:
    return reports.today()


def _local_date(dt) -> date | None:
    d = reports.local(dt)
    return d.date() if d else None


# ---------------------------------------------------------------- 收件單位


def recipient_out(r: Recipient) -> dict:
    return {
        "id": r.id, "name": r.name, "contact": r.contact, "email": r.email, "phone": r.phone,
        "note": r.note, "is_active": r.is_active,
    }


def save_recipient(db: Session, data: dict, r: Recipient | None = None) -> Recipient:
    name = (data.get("name") or "").strip()
    if not name:
        raise TransmittalError(422, "請輸入收件單位名稱")
    dup = db.scalar(select(Recipient).where(Recipient.name == name))
    if dup and (r is None or dup.id != r.id):
        raise TransmittalError(409, f"收件單位「{name}」已存在")
    if r is None:
        r = Recipient(name=name)
        db.add(r)
    for k in ("contact", "email", "phone", "note"):
        if k in data and data[k] is not None:
            setattr(r, k, data[k].strip())
    r.name = name
    if "is_active" in data and data["is_active"] is not None:
        r.is_active = bool(data["is_active"])
    db.flush()
    return r


# ---------------------------------------------------------------- 查詢與輸出


def load(db: Session, transmittal_id: int) -> Transmittal:
    t = db.scalar(
        select(Transmittal)
        .where(Transmittal.id == transmittal_id)
        .options(
            selectinload(Transmittal.items).selectinload(TransmittalItem.document).selectinload(Document.versions),
            selectinload(Transmittal.items).selectinload(TransmittalItem.version),
        )
    )
    if not t:
        raise TransmittalError(404, "找不到發圖單")
    return t


def newer_release(item: TransmittalItem) -> DocumentVersion | None:
    """這一項發出的版本之後，文件又發行了新版：回傳最新發行版，否則 None。"""
    latest = item.document.latest_released_version
    if latest and latest.id != item.version_id and latest.id > item.version_id:
        return latest
    return None


def is_active(t: Transmittal) -> bool:
    return t.status in (TransmittalStatus.issued, TransmittalStatus.replied)


def needs_reply(t: Transmittal) -> bool:
    return t.status == TransmittalStatus.issued and t.purpose == TransmittalPurpose.for_approval


def is_overdue(t: Transmittal, now: date | None = None) -> bool:
    return needs_reply(t) and t.reply_due is not None and t.reply_due < (now or today())


def item_out(i: TransmittalItem, t: Transmittal | None = None) -> dict:
    d, v = i.document, i.version
    newer = newer_release(i) if t is None or is_active(t) else None
    return {
        "id": i.id,
        "document": {
            "id": d.id, "number": d.doc_number, "title": d.title, "doc_type": d.doc_type.value, "state": d.state.value,
        },
        "version_id": v.id,
        "number": number_with_revision(d, v.revision),
        "revision": v.revision,
        "released": v.released_at is not None,
        "filename": v.filename,
        "copies": i.copies,
        "note": i.note,
        "newer_revision": newer.revision if newer else None,
    }


def brief(t: Transmittal, now: date | None = None) -> dict:
    now = now or today()
    return {
        "id": t.id,
        "number": t.number,
        "project": {"id": t.project.id, "code": t.project.code, "name": t.project.name} if t.project else None,
        "recipient_id": t.recipient_id,
        "recipient_name": t.recipient_name,
        "recipient_contact": t.recipient_contact,
        "purpose": t.purpose.value,
        "subject": t.subject,
        "status": t.status.value,
        "issued_at": t.issued_at,
        "issued_on": _local_date(t.issued_at),
        "issued_by": t.issued_by.display_name if t.issued_by else None,
        "reply_due": t.reply_due,
        "reply_code": t.reply_code,
        "reply_on": t.reply_on,
        "item_count": len(t.items),
        "needs_reply": needs_reply(t),
        "overdue": is_overdue(t, now),
        "superseded": is_active(t) and any(newer_release(i) for i in t.items),
        "created_by": t.created_by.display_name,
        "created_at": t.created_at,
        "acknowledged_at": t.acknowledged_at,
        "portal_opened_at": t.portal_opened_at,
        "portal_link": bool(t.portal_token),
        "reply_source": t.reply_source or "internal",
    }


def out(t: Transmittal) -> dict:
    return {
        **brief(t),
        "note": t.note,
        "file_format": t.file_format,
        "stamp": t.stamp,
        "reply_note": t.reply_note,
        "reply_filename": t.reply_filename if t.reply_file_id else "",
        "replied_by": t.replied_by.display_name if t.replied_by else (t.reply_name or None),
        "cancel_reason": t.cancel_reason,
        "ecn": {"id": t.ecn.id, "number": t.ecn.number} if t.ecn else None,
        "items": [item_out(i, t) for i in t.items],
    }


def search(
    db: Session,
    *,
    project_id: int | None = None,
    recipient_id: int | None = None,
    status: str | None = None,
    purpose: str | None = None,
    q: str = "",
    flag: str = "",
) -> list[Transmittal]:
    """列表篩選。flag：pending（待回覆）、overdue（回覆逾期）、superseded（含已有新版的文件）。"""
    stmt = select(Transmittal).options(
        selectinload(Transmittal.items).selectinload(TransmittalItem.document).selectinload(Document.versions),
        selectinload(Transmittal.project),
        selectinload(Transmittal.issued_by),
        selectinload(Transmittal.created_by),
    )
    if project_id is not None:
        stmt = stmt.where(Transmittal.project_id == project_id) if project_id else stmt.where(Transmittal.project_id.is_(None))
    if recipient_id:
        stmt = stmt.where(Transmittal.recipient_id == recipient_id)
    if status:
        stmt = stmt.where(Transmittal.status == TransmittalStatus(status))
    if purpose:
        stmt = stmt.where(Transmittal.purpose == TransmittalPurpose(purpose))
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Transmittal.number.ilike(like), Transmittal.subject.ilike(like), Transmittal.recipient_name.ilike(like)))
    rows = list(db.scalars(stmt.order_by(Transmittal.id.desc())).all())
    now = today()
    if flag == "pending":
        rows = [t for t in rows if needs_reply(t)]
    elif flag == "overdue":
        rows = [t for t in rows if is_overdue(t, now)]
    elif flag == "superseded":
        rows = [t for t in rows if is_active(t) and any(newer_release(i) for i in t.items)]
    return rows


def for_document(db: Session, doc: Document) -> list[dict]:
    """文件頁的發圖紀錄：草稿不列。"""
    items = db.scalars(
        select(TransmittalItem)
        .join(Transmittal)
        .where(TransmittalItem.document_id == doc.id, Transmittal.status != TransmittalStatus.draft)
        .order_by(Transmittal.id.desc())
    ).all()
    out_rows = []
    for i in items:
        t = i.transmittal
        newer = newer_release(i) if is_active(t) else None
        out_rows.append(
            {
                "transmittal_id": t.id, "number": t.number, "status": t.status.value, "purpose": t.purpose.value,
                "recipient_name": t.recipient_name, "issued_on": _local_date(t.issued_at), "revision": i.version.revision,
                "copies": i.copies, "reply_code": t.reply_code, "reply_on": t.reply_on,
                "newer_revision": newer.revision if newer else None,
            }
        )
    return out_rows


def latest_for_documents(db: Session, doc_ids: list[int]) -> dict[int, dict]:
    """每份文件最近一次（未作廢）發圖的單號、版次、回覆代碼，給交付清單用。"""
    if not doc_ids:
        return {}
    rows = db.execute(
        select(TransmittalItem.document_id, Transmittal.id, Transmittal.number, Transmittal.reply_code, DocumentVersion.revision, Transmittal.issued_at)
        .join(Transmittal, TransmittalItem.transmittal_id == Transmittal.id)
        .join(DocumentVersion, TransmittalItem.version_id == DocumentVersion.id)
        .where(
            TransmittalItem.document_id.in_(doc_ids),
            Transmittal.status.in_([TransmittalStatus.issued, TransmittalStatus.replied]),
        )
        .order_by(Transmittal.issued_at.desc(), Transmittal.id.desc())
    ).all()
    out_map: dict[int, dict] = {}
    for doc_id, tid, number, code, rev, issued_at in rows:
        out_map.setdefault(
            doc_id, {"id": tid, "number": number, "reply_code": code, "revision": rev, "issued_on": _local_date(issued_at)}
        )
    return out_map


def for_user(db: Session, user: User, limit: int = 10) -> tuple[int, int, list[dict]]:
    """首頁：我發出、等待對方回覆的發圖單（逾期在前）。回傳（數量, 逾期數, 前 limit 筆）。"""
    now = today()
    rows = db.scalars(
        select(Transmittal)
        .where(
            Transmittal.issued_by_id == user.id,
            Transmittal.status == TransmittalStatus.issued,
            Transmittal.purpose == TransmittalPurpose.for_approval,
        )
        .options(selectinload(Transmittal.items), selectinload(Transmittal.project))
    ).all()
    items = [brief(t, now) for t in rows]
    items.sort(key=lambda b: (not b["overdue"], b["reply_due"] or date.max, b["id"]))
    return len(items), sum(b["overdue"] for b in items), items[:limit]


# ---------------------------------------------------------------- 草稿


def _ensure_draft(t: Transmittal) -> None:
    if t.status != TransmittalStatus.draft:
        raise TransmittalError(409, "發圖單已發出，不能修改")


def _snapshot_recipient(t: Transmittal) -> None:
    if t.recipient:
        t.recipient_name = t.recipient.name
        t.recipient_contact = t.recipient.contact


def apply(db: Session, t: Transmittal, data: dict) -> None:
    """套用表頭欄位（新增或草稿修改）。"""
    if "project_id" in data:
        pid = data["project_id"]
        if pid and not db.get(Project, pid):
            raise TransmittalError(404, "找不到專案")
        t.project_id = pid or None
    if "recipient_id" in data:
        rid = data["recipient_id"]
        r = db.get(Recipient, rid) if rid else None
        if rid and not r:
            raise TransmittalError(404, "找不到收件單位")
        t.recipient_id = rid or None
        t.recipient = r
        if r:
            _snapshot_recipient(t)
        else:
            t.recipient_name = t.recipient_contact = ""
    if data.get("purpose"):
        t.purpose = TransmittalPurpose(data["purpose"])
    if data.get("file_format"):
        if data["file_format"] not in FORMAT_KEYS:
            raise TransmittalError(422, "檔案格式只能是 pdf、original 或 both")
        t.file_format = data["file_format"]
    for k in ("subject", "note"):
        if k in data and data[k] is not None:
            setattr(t, k, data[k])
    if "stamp" in data and data["stamp"] is not None:
        t.stamp = bool(data["stamp"])
    if "reply_due" in data:
        t.reply_due = data["reply_due"]


def create(db: Session, user: User, data: dict) -> Transmittal:
    t = Transmittal(purpose=TransmittalPurpose(data.get("purpose") or "for_approval"), created_by=user, status=TransmittalStatus.draft)
    db.add(t)
    apply(db, t, data)
    db.flush()
    t.number = f"TR-{t.id:05d}"
    audit.log(db, user, "transmittal_create", "transmittal", t.id, number=t.number)
    return t


def update(db: Session, t: Transmittal, user: User, data: dict) -> None:
    _ensure_draft(t)
    apply(db, t, data)
    # 改成製造／送審用途時，已加入的未發行版本要先移除
    if t.purpose not in UNRELEASED_OK:
        bad = [number_with_revision(i.document, i.version.revision) for i in t.items if i.version.released_at is None]
        if bad:
            raise TransmittalError(409, f"{PURPOSE_LABEL[t.purpose.value]}用途不能發未發行的版本：{'、'.join(bad)}")
    db.flush()


def _pick_version(db: Session, t: Transmittal, doc: Document, version_id: int | None) -> DocumentVersion:
    if doc.state == DocState.obsolete:
        raise TransmittalError(409, f"{doc.full_number} 已作廢，不能發圖")
    if version_id:
        v = next((x for x in doc.versions if x.id == version_id), None)
        if v is None:
            raise TransmittalError(404, "找不到這個版本")
    else:
        v = doc.latest_released_version or doc.latest_version
    if v is None:
        raise TransmittalError(409, f"{doc.full_number} 沒有任何版本")
    if v.released_at is None and t.purpose not in UNRELEASED_OK:
        raise TransmittalError(
            409, f"{number_with_revision(doc, v.revision)} 尚未發行；{PURPOSE_LABEL[t.purpose.value]}用途只能發已發行的版本（參考、報價用途可以發未發行版）"
        )
    if t.purpose == TransmittalPurpose.for_construction and v.id != (doc.latest_released_version.id if doc.latest_released_version else None):
        raise TransmittalError(409, f"製造／加工用途只能發最新發行版（{doc.full_number} 最新是 {doc.latest_released_version.revision} 版）")
    return v


def add_item(db: Session, t: Transmittal, document_id: int, version_id: int | None = None, copies: int = 1, note: str = "") -> TransmittalItem:
    _ensure_draft(t)
    doc = db.get(Document, document_id)
    if not doc:
        raise TransmittalError(404, "找不到文件")
    if any(i.document_id == doc.id for i in t.items):
        raise TransmittalError(409, f"{doc.full_number} 已在這張發圖單裡")
    v = _pick_version(db, t, doc, version_id)
    item = TransmittalItem(document=doc, version=v, copies=max(1, copies), note=note, sort=len(t.items))
    t.items.append(item)
    db.flush()
    return item


def update_item(db: Session, t: Transmittal, item: TransmittalItem, data: dict) -> None:
    _ensure_draft(t)
    if data.get("version_id"):
        item.version = _pick_version(db, t, item.document, data["version_id"])
    if data.get("copies") is not None:
        item.copies = max(1, int(data["copies"]))
    if data.get("note") is not None:
        item.note = data["note"]
    db.flush()


def remove_item(db: Session, t: Transmittal, item: TransmittalItem) -> None:
    _ensure_draft(t)
    t.items.remove(item)
    db.flush()


def add_from_deliverables(db: Session, t: Transmittal) -> dict:
    """把專案交付清單裡已連結文件的項目加入（略過不需交付、已在單裡、不符用途的）。"""
    from app.services import deliverables

    _ensure_draft(t)
    if not t.project_id:
        raise TransmittalError(409, "請先選擇專案")
    items = deliverables.load(db, t.project_id)
    deliverables.link_documents(db, items)
    added, skipped = 0, []
    present = {i.document_id for i in t.items}
    for d in items:
        if d.waived or d.document is None or d.document_id in present:
            continue
        try:
            add_item(db, t, d.document_id)
            present.add(d.document_id)
            added += 1
        except TransmittalError as e:
            skipped.append(e.detail)
    return {"added": added, "skipped": skipped}


def delete_draft(db: Session, t: Transmittal, user: User) -> None:
    _ensure_draft(t)
    audit.log(db, user, "transmittal_delete", "transmittal", t.id, number=t.number)
    db.delete(t)


# ---------------------------------------------------------------- 發出、回覆、作廢


def issue(db: Session, t: Transmittal, user: User) -> None:
    _ensure_draft(t)
    if t.recipient is None:
        raise TransmittalError(422, "請選擇收件單位")
    if not t.items:
        raise TransmittalError(422, "發圖單裡沒有文件")
    for i in t.items:
        db.refresh(i.document)
        _pick_version(db, t, i.document, i.version_id)  # 再檢查一次：作廢、製造用途須為最新發行版
    _snapshot_recipient(t)
    t.status = TransmittalStatus.issued
    t.issued_at = utcnow()
    t.issued_by = user
    audit.log(
        db, user, "transmittal_issue", "transmittal", t.id, number=t.number, recipient=t.recipient_name,
        purpose=t.purpose.value, documents=[number_with_revision(i.document, i.version.revision) for i in t.items],
    )
    db.flush()
    from app.services import paper_copies, portal

    paper_copies.on_transmittal_issued(db, t, user)
    portal.on_issued(db, t, user)


def record_reply(db: Session, t: Transmittal, user: User, code: str, reply_on: date | None, note: str, upload=None) -> None:
    code = apply_reply(db, t, code, reply_on, note, upload)
    t.replied_by = user
    t.reply_source = "internal"
    t.reply_name = ""
    audit.log(db, user, "transmittal_reply", "transmittal", t.id, number=t.number, code=code)
    if code == "C":
        notify(
            db,
            [t.issued_by, t.created_by],
            f"發圖單被退回修改：{t.number} {t.recipient_name}",
            f"回覆代碼 C（退回修改），回覆日 {t.reply_on}。\n{t.reply_note}".strip(),
            f"/transmittals/{t.id}",
            exclude=user,
        )
    db.flush()


def apply_reply(db: Session, t: Transmittal, code: str, reply_on: date | None, note: str, upload=None) -> str:
    """寫入回覆內容（內部登記與廠商入口共用），回傳正規化後的代碼。"""
    from app.services.versioning import store_file

    if not is_active(t):
        raise TransmittalError(409, "只有已發出的發圖單可以登記回覆")
    code = (code or "").strip().upper()
    if code not in REPLY_CODES:
        raise TransmittalError(422, "回覆代碼只能是 A、B、C、D")
    t.reply_code = code
    t.reply_on = reply_on or today()
    t.reply_note = note or ""
    if upload is not None:
        t.reply_file = store_file(db, upload)
        t.reply_filename = upload.filename
    t.status = TransmittalStatus.replied
    return code


def cancel(db: Session, t: Transmittal, user: User, reason: str) -> None:
    if not is_active(t):
        raise TransmittalError(409, "只有已發出的發圖單可以作廢；草稿請直接刪除")
    if not (reason or "").strip():
        raise TransmittalError(422, "請填寫作廢原因")
    t.status = TransmittalStatus.cancelled
    t.cancel_reason = reason.strip()
    audit.log(db, user, "transmittal_cancel", "transmittal", t.id, number=t.number, reason=t.cancel_reason)
    db.flush()
    from app.services import paper_copies

    paper_copies.on_transmittal_cancelled(db, t, user)


# ---------------------------------------------------------------- 提醒


def on_released(db: Session, doc: Document, user: User) -> None:
    """文件發行新版次後，通知拿到舊版的發圖單發出人考慮重發。"""
    v = doc.latest_released_version
    if v is None:
        return
    items = db.scalars(
        select(TransmittalItem)
        .join(Transmittal)
        .where(
            TransmittalItem.document_id == doc.id,
            TransmittalItem.version_id != v.id,
            Transmittal.status.in_([TransmittalStatus.issued, TransmittalStatus.replied]),
        )
    ).all()
    for i in items:
        t = i.transmittal
        notify(
            db,
            [t.issued_by],
            f"已發圖的文件出新版：{doc.full_number}",
            f"{doc.full_number} {doc.title} 已發行 {v.revision} 版；{t.number} 發給 {t.recipient_name} 的是 {i.version.revision} 版，請考慮重發。",
            f"/transmittals/{t.id}",
        )


def send_reminders(db: Session, now: date | None = None) -> dict:
    """送審核可的發圖單超過期望回覆日仍未回覆：提醒發出人一次，之後每 7 天一次（呼叫端負責 commit）。"""
    now = now or today()
    rows = db.scalars(
        select(Transmittal).where(
            Transmittal.status == TransmittalStatus.issued,
            Transmittal.purpose == TransmittalPurpose.for_approval,
            Transmittal.reply_due.is_not(None),
            Transmittal.reply_due < now,
        )
    ).all()
    n = 0
    for t in rows:
        if t.reminded_on is not None and (now - t.reminded_on).days < WEEKLY:
            continue
        days = (now - t.reply_due).days
        notify(
            db,
            [t.issued_by],
            f"發圖單逾期未回覆：{t.number} {t.recipient_name}",
            f"期望回覆日 {t.reply_due}，已逾期 {days} 天。收到回覆後請到發圖單登記。",
            f"/transmittals/{t.id}",
        )
        t.reminded_on = now
        n += 1
    db.flush()
    return {"transmittal_overdue": n}


# ---------------------------------------------------------------- 封面、檔案包、Excel


def _company(db: Session) -> str:
    from app.services import watermark

    return watermark.get(db)["company"]


def cover_pdf(db: Session, t: Transmittal) -> bytes:
    """發圖單封面（A4 直式）：表頭資訊、文件清單、簽收欄。"""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from app.services import watermark

    font = watermark._font_name(watermark.font_path())
    base = ParagraphStyle("base", fontName=font, fontSize=9.5, leading=13, wordWrap="CJK")
    title_style = ParagraphStyle("title", parent=base, fontSize=17, leading=22, alignment=1)
    small = ParagraphStyle("small", parent=base, fontSize=8.5, leading=11)

    def p(text, style=base):
        from xml.sax.saxutils import escape

        return Paragraph(escape(str(text or "")).replace("\n", "<br/>"), style)

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm, topMargin=14 * mm, bottomMargin=14 * mm,
                            title=f"{t.number} 發圖單", author=_company(db) or "PDM")
    draft = t.status == TransmittalStatus.draft
    story = []
    company = _company(db)
    if company:
        story.append(p(company, ParagraphStyle("co", parent=base, fontSize=11, alignment=1)))
    story.append(p("發圖單" + ("（草稿預覽）" if draft else "（已作廢）" if t.status == TransmittalStatus.cancelled else ""), title_style))
    story.append(Spacer(1, 4 * mm))
    issued = _local_date(t.issued_at)
    head = [
        [p("發圖單號"), p(t.number), p("發出日期"), p(issued or "—")],
        [p("收件單位"), p(t.recipient_name or (t.recipient.name if t.recipient else "—")), p("聯絡人"), p(t.recipient_contact or "—")],
        [p("專案"), p(f"{t.project.code} {t.project.name}" if t.project else "—"), p("用途"), p(PURPOSE_LABEL[t.purpose.value])],
        [p("主旨"), p(t.subject or "—"), p("期望回覆日"), p(t.reply_due or "—")],
        [p("發出人"), p(t.issued_by.display_name if t.issued_by else "—"), p("檔案格式"), p(FORMATS.get(t.file_format, t.file_format))],
    ]
    grid = TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#999999")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor(pdf_brand.LABEL_BG)),
        ("BACKGROUND", (2, 0), (2, -1), colors.HexColor(pdf_brand.LABEL_BG)),
    ])
    story.append(Table(head, colWidths=[24 * mm, 64 * mm, 24 * mm, 66 * mm], style=grid))
    if t.note:
        story.append(Spacer(1, 3 * mm))
        story.append(p(f"說明：{t.note}"))
    story.append(Spacer(1, 5 * mm))
    rows = [[p(h, small) for h in ("項次", "編號", "版次", "名稱", "類型", "份數", "備註")]]
    for n, i in enumerate(t.items, 1):
        status = "" if i.version.released_at else "未發行"
        rows.append([
            p(n, small), p(number_with_revision(i.document, i.version.revision), small), p(i.version.revision, small),
            p(i.document.title, small), p(TYPE_LABEL.get(i.document.doc_type.value, ""), small), p(i.copies, small),
            p("；".join(x for x in (status, i.note) if x), small),
        ])
    items_style = TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#999999")),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(pdf_brand.HEAD_BG)),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ])
    story.append(Table(rows, colWidths=[11 * mm, 40 * mm, 12 * mm, 56 * mm, 20 * mm, 11 * mm, 28 * mm], style=items_style, repeatRows=1))
    story.append(Spacer(1, 4 * mm))
    story.append(p(f"共 {len(t.items)} 項，{sum(i.copies for i in t.items)} 份。", small))
    story.append(p("回覆代碼：A 核可　B 依意見修改後核可　C 退回修改　D 僅供參考／不需回覆", small))
    story.append(Spacer(1, 8 * mm))
    sign = [[p("收件簽收"), p(""), p("簽收日期"), p("")], [p("回覆代碼"), p("A　B　C　D"), p("意見"), p("")]]
    story.append(Table(sign, colWidths=[24 * mm, 64 * mm, 24 * mm, 66 * mm], rowHeights=[16 * mm, 16 * mm], style=grid))
    pdf_brand.build(doc, story)
    return buf.getvalue()


def _footer(company: str, t: Transmittal, i: TransmittalItem) -> str:
    parts = [company, f"{number_with_revision(i.document, i.version.revision)} {i.version.revision} 版", f"發給 {t.recipient_name}",
             f"{t.number} {_local_date(t.issued_at) or ''}".strip()]
    return "｜".join(x for x in parts if x)


def item_sources(t: Transmittal, i: TransmittalItem, fmt: str) -> tuple[list[tuple[str, str, str]], list[str]]:
    """這一項要給的檔案：([(storage_key, 檔名, 種類 pdf/original)], 備註)。檔名以圖號開頭。"""
    from app.services import watermark

    d, v = i.document, i.version
    number = number_with_revision(d, v.revision)
    original_is_pdf = watermark.is_pdf(v.filename)
    sources: list[tuple[str, str, str]] = []
    notes: list[str] = []
    if fmt in ("pdf", "both"):
        if original_is_pdf:
            sources.append((v.file.storage_key, v.filename, "pdf"))
        else:
            pdf = next((r for r in v.file.renditions if r.kind == "pdf"), None)
            if pdf:
                sources.append((pdf.rendition_file.storage_key, Path(v.filename).stem + ".pdf", "pdf"))
            else:
                notes.append("沒有 PDF（CAD Worker 尚未轉出）")
    if fmt in ("original", "both") and not (original_is_pdf and fmt == "both"):
        sources.append((v.file.storage_key, v.filename, "pdf" if original_is_pdf else "original"))
    return [(key, fname if fname.startswith(number) else f"{number}_{fname}", kind) for key, fname, kind in sources], notes


def processed_pdf(db: Session, t: Transmittal, i: TransmittalItem, key: str, do_stamp: bool, cfg: dict) -> tuple[bytes | None, str]:
    """PDF 依設定加核准章與發圖浮水印。不需處理時回 (None, "PDF")；處理失敗丟 WatermarkError。"""
    from app.services import approval_stamp, watermark
    from app.storage import get_storage

    d, v = i.document, i.version
    planned = approval_stamp.plan(db, d, v)
    if not (do_stamp or planned):
        return None, "PDF"
    data = get_storage().read_bytes(key)
    if planned:
        data = approval_stamp.apply(db, d, v, data, planned)
    if do_stamp:
        data = watermark.stamp_pdf(data, STAMP_LABEL[t.purpose.value], _footer(cfg["company"], t, i), cfg["opacity"])
    return data, "PDF（" + "、".join(x for x in ("核准章" if planned else "", "浮水印" if do_stamp else "") if x) + "）"


def package_options(db: Session, t: Transmittal, user: User | None) -> tuple[str, bool, bool, dict]:
    """(格式, 可拿原檔, 加浮水印, 浮水印設定)。user 為 None 代表廠商入口：完全依發圖單設定。"""
    from app.services import watermark

    cfg = watermark.get(db)
    allowed = True if user is None else watermark.can_download_original(user)
    fmt = t.file_format if allowed else "pdf"
    do_stamp = cfg["enabled"] and (t.stamp or not allowed)
    return fmt, allowed, do_stamp, cfg


def package(db: Session, t: Transmittal, user: User | None) -> tuple[Path, str]:
    """封面 PDF＋文件檔案＋清單.xlsx 打包成 zip。回傳（暫存檔路徑, 下載檔名）。

    file_format 決定放 PDF（CAD 檔用 CAD Worker 轉出的 PDF）、原檔或兩者。PDF 依設定蓋發圖浮水印。
    檢視者一律只拿 PDF 並強制加浮水印（浮水印總開關關閉時除外）。user 為 None 時是廠商入口下載。
    """
    from app.services import watermark
    from app.services.bom import _safe
    from app.storage import get_storage

    if not is_active(t):
        raise TransmittalError(409, "草稿或作廢的發圖單不能下載檔案包")
    fmt, allowed, do_stamp, cfg = package_options(db, t, user)
    storage = get_storage()
    used: set[str] = set()
    listing: list[list] = []

    def unique(name: str) -> str:
        path = _safe(name)
        stem, suffix = Path(path).stem, Path(path).suffix
        k = 2
        while path in used:
            path = f"{stem}({k}){suffix}"
            k += 1
        used.add(path)
        return path

    tmp = tempfile.NamedTemporaryFile(prefix="pdm-transmittal-", suffix=".zip", delete=False)
    tmp.close()
    with zipfile.ZipFile(tmp.name, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
        zf.writestr(unique(f"{t.number}_發圖單.pdf"), cover_pdf(db, t))
        for n, i in enumerate(t.items, 1):
            d, v = i.document, i.version
            number = number_with_revision(d, v.revision)
            sources, notes = item_sources(t, i, fmt)
            for key, name, kind in sources:
                path = unique(name)
                if kind == "pdf":
                    try:
                        data, label = processed_pdf(db, t, i, key, do_stamp, cfg)
                        if data is not None:
                            zf.writestr(path, data)
                            listing.append([n, number, v.revision, d.title, path, label, i.copies])
                            continue
                    except watermark.WatermarkError as e:
                        if not allowed:
                            used.discard(path)
                            notes.append("PDF 無法加浮水印，未附檔")
                            continue
                        log.warning("發圖單浮水印或核准章失敗，改放原檔：%s %s", number, e)
                with zf.open(path, "w", force_zip64=True) as fp:
                    for chunk in storage.open_stream(key):
                        fp.write(chunk)
                listing.append([n, number, v.revision, d.title, path, "PDF" if kind == "pdf" else "原檔", i.copies])
            for note in notes:
                listing.append([n, number, v.revision, d.title, "", note, i.copies])
        zf.writestr(unique("清單.xlsx"), _listing_xlsx(t, listing))
    return Path(tmp.name), f"{t.number}_{_safe(t.recipient_name or '發圖')}.zip"


def _listing_xlsx(t: Transmittal, rows: list[list]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "清單"
    ws.append([f"{t.number} 發給 {t.recipient_name}（{PURPOSE_LABEL[t.purpose.value]}）"])
    ws.append(["項次", "編號", "版次", "名稱", "檔案", "說明", "份數"])
    for r in rows:
        ws.append(r)
    for col, width in zip("ABCDEFG", [6, 22, 6, 30, 40, 22, 6]):
        ws.column_dimensions[col].width = width
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_excel(rows: list[Transmittal]) -> bytes:
    """發圖登記表：每份文件一列。"""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "發圖登記"
    ws.append(["發圖單號", "狀態", "發出日期", "專案", "收件單位", "聯絡人", "用途", "主旨", "編號", "版次", "名稱", "份數",
               "期望回覆日", "回覆代碼", "回覆日", "已有新版"])
    for c in ws[1]:
        c.font = Font(bold=True)
    for t in rows:
        for i in t.items or [None]:
            newer = newer_release(i) if i is not None and is_active(t) else None
            ws.append([
                t.number, STATUS_LABEL[t.status.value], _local_date(t.issued_at), f"{t.project.code} {t.project.name}" if t.project else "",
                t.recipient_name, t.recipient_contact, PURPOSE_LABEL[t.purpose.value], t.subject,
                number_with_revision(i.document, i.version.revision) if i else "", i.version.revision if i else "",
                i.document.title if i else "", i.copies if i else None, t.reply_due,
                f"{t.reply_code} {REPLY_CODES[t.reply_code]}" if t.reply_code else "", t.reply_on, newer.revision if newer else "",
            ])
    for col, width in zip("ABCDEFGHIJKLMNOP", [12, 8, 12, 22, 22, 12, 12, 24, 20, 6, 28, 6, 12, 20, 12, 8]):
        ws.column_dimensions[col].width = width
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def counts(rows: list[Transmittal]) -> dict:
    c = Counter(t.status.value for t in rows)
    return {k: c.get(k, 0) for k in STATUS_LABEL}


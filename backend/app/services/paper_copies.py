"""紙本圖發放、改版回收與正本借閱（P31）。

- 每一筆登記代表某一版發給某個持有者的若干份（發出），或資料室的正本（可借閱）
- 發圖單發出時，依每一項的份數自動登記（製造、送審用途；參考、報價看設定）
- 文件發行新版：舊版的紙本改為待回收；文件作廢：全部待回收；發圖單作廢：它帶入的紙本待回收
- 回收結果：已回收、已銷毀、遺失；回收逾期每 7 天提醒一次
- 正本借閱：同一份同時只能借給一人；待回收（舊版）的正本不能借；借閱逾期每 3 天提醒
"""

import io
from datetime import date, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    DocState,
    Document,
    PaperCopy,
    PaperLoan,
    Recipient,
    SystemSetting,
    Transmittal,
    TransmittalPurpose,
    User,
    number_with_revision,
    utcnow,
)
from app.services import audit
from app.services.notify import notify
from app.services.versioning import VersioningError

KEY = "paper_copies"
DEFAULTS = {"enabled": True, "from_transmittals": True, "recall_days": 14, "loan_days": 7, "include_reference": False}
STATUS_LABEL = {"active": "使用中", "recall": "待回收", "returned": "已回收", "destroyed": "已銷毀", "lost": "遺失", "cancelled": "作廢"}
OPEN = ("active", "recall")
CLOSED = ("returned", "destroyed", "lost", "cancelled")
MARKS = ("returned", "destroyed", "lost")
KIND_LABEL = {"issued": "發出", "master": "資料室正本"}
REASON_LABEL = {"superseded": "已有新版", "obsolete": "文件作廢", "transmittal_cancelled": "發圖單作廢"}
AUTO_PURPOSES = {TransmittalPurpose.for_construction, TransmittalPurpose.for_approval}
RECALL_REMIND_EVERY = 7
LOAN_REMIND_EVERY = 3
MASTER_HOLDER = "資料室"


def fail(status: int, message: str):
    raise VersioningError(status, message)


def today() -> date:
    from app.services.periodic_review import local_date

    return local_date(utcnow())


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = dict(row.value) if row else {}
    return {
        "enabled": bool(v.get("enabled", DEFAULTS["enabled"])),
        "from_transmittals": bool(v.get("from_transmittals", DEFAULTS["from_transmittals"])),
        "recall_days": int(v.get("recall_days", DEFAULTS["recall_days"])),
        "loan_days": int(v.get("loan_days", DEFAULTS["loan_days"])),
        "include_reference": bool(v.get("include_reference", DEFAULTS["include_reference"])),
    }


def save_config(db: Session, value: dict, user: User) -> dict:
    value = value or {}
    try:
        recall_days = int(value.get("recall_days", DEFAULTS["recall_days"]))
        loan_days = int(value.get("loan_days", DEFAULTS["loan_days"]))
    except (TypeError, ValueError):
        fail(422, "天數必須是整數")
    if not 1 <= recall_days <= 180:
        fail(422, "回收期限要在 1～180 天之間")
    if not 1 <= loan_days <= 90:
        fail(422, "借期要在 1～90 天之間")
    cfg = {
        "enabled": bool(value.get("enabled", True)),
        "from_transmittals": bool(value.get("from_transmittals", True)),
        "recall_days": recall_days,
        "loan_days": loan_days,
        "include_reference": bool(value.get("include_reference", False)),
    }
    row = db.get(SystemSetting, KEY)
    if row:
        row.value = cfg
    else:
        db.add(SystemSetting(key=KEY, value=cfg))
    audit.log(db, user, "paper_settings", "system", None, **cfg)
    db.flush()
    return cfg


def _ensure_enabled(db: Session) -> dict:
    cfg = get_config(db)
    if not cfg["enabled"]:
        fail(403, "紙本圖登記目前沒有開放")
    return cfg


# ---------------------------------------------------------------- 讀取與輸出


def _options():
    return (
        selectinload(PaperCopy.document).selectinload(Document.versions),
        selectinload(PaperCopy.version),
        selectinload(PaperCopy.loans).selectinload(PaperLoan.borrower_user),
        selectinload(PaperCopy.transmittal),
    )


def load(db: Session, cid: int) -> PaperCopy:
    c = db.scalar(select(PaperCopy).where(PaperCopy.id == cid).options(*_options()))
    if not c:
        fail(404, "找不到紙本登記")
    return c


def load_loan(db: Session, lid: int) -> PaperLoan:
    loan = db.get(PaperLoan, lid)
    if not loan:
        fail(404, "找不到借閱紀錄")
    return loan


def responsible(c: PaperCopy) -> User:
    """追回收的人：發圖單帶入的是發出人，手動登記的是登記人。"""
    if c.transmittal is not None and c.transmittal.issued_by is not None:
        return c.transmittal.issued_by
    return c.created_by


def overdue_kind(c: PaperCopy, now: date | None = None) -> str:
    """'' / recall（回收逾期）/ loan（借閱逾期）。"""
    now = now or today()
    if c.status == "recall" and c.recall_due and c.recall_due < now:
        return "recall"
    loan = c.open_loan
    if loan and loan.due_on < now:
        return "loan"
    return ""


def _user(u: User | None) -> dict | None:
    return {"id": u.id, "name": u.display_name} if u else None


def loan_out(loan: PaperLoan, now: date | None = None) -> dict:
    now = now or today()
    return {
        "id": loan.id,
        "borrower": loan.borrower_label,
        "borrower_user_id": loan.borrower_user_id,
        "borrowed_at": loan.borrowed_at,
        "due_on": loan.due_on,
        "returned_at": loan.returned_at,
        "received_by": loan.received_by.display_name if loan.received_by else None,
        "note": loan.note,
        "overdue": loan.returned_at is None and loan.due_on < now,
    }


def brief(c: PaperCopy, now: date | None = None) -> dict:
    now = now or today()
    d, v = c.document, c.version
    latest = d.latest_released_version
    loan = c.open_loan
    return {
        "id": c.id,
        "number": c.number,
        "document": {"id": d.id, "number": number_with_revision(d, v.revision), "title": d.title, "doc_type": d.doc_type.value,
                     "state": d.state.value},
        "revision": v.revision,
        "latest_revision": latest.revision if latest else "",
        "copies": c.copies,
        "holder_name": c.holder_name,
        "holder_user": _user(c.holder_user),
        "recipient_id": c.recipient_id,
        "location": c.location,
        "kind": c.kind,
        "transmittal": {"id": c.transmittal.id, "number": c.transmittal.number} if c.transmittal else None,
        "status": c.status,
        "recall_reason": c.recall_reason,
        "recalled_at": c.recalled_at,
        "recall_due": c.recall_due,
        "returned_at": c.returned_at,
        "returned_by": c.returned_by.display_name if c.returned_by else None,
        "return_note": c.return_note,
        "note": c.note,
        "responsible": _user(responsible(c)),
        "created_by": c.created_by.display_name,
        "created_at": c.created_at,
        "loan": loan_out(loan, now) if loan else None,
        "overdue": overdue_kind(c, now),
    }


def out(c: PaperCopy) -> dict:
    now = today()
    return {**brief(c, now), "loans": [loan_out(x, now) for x in reversed(c.loans)]}


# ---------------------------------------------------------------- 回收


def _recall(db: Session, c: PaperCopy, reason: str, cfg: dict, now: date) -> None:
    c.status = "recall"
    c.recall_reason = reason
    c.recalled_at = utcnow()
    c.recall_due = now + timedelta(days=cfg["recall_days"])
    c.reminded_on = None


def _notify_recall(db: Session, copies: list[PaperCopy], doc: Document, lead: str, actor: User | None) -> None:
    """依負責人分組通知：每人一則，列出要回收的紙本。"""
    by_user: dict[int, tuple[User, list[PaperCopy]]] = {}
    for c in copies:
        for u in {responsible(c), c.holder_user}:
            if u is not None:
                by_user.setdefault(u.id, (u, []))[1].append(c)
    for u, cs in by_user.values():
        lines = [f"{c.number} {c.version.revision} 版 {c.holder_name} {c.copies} 份" for c in cs]
        notify(db, [u], f"請回收舊版紙本：{doc.full_number}（{len(cs)} 筆）",
               f"{lead}\n請於 {cs[0].recall_due} 前回收或請對方銷毀：\n" + "\n".join(lines), "/paper-copies?tab=recall", exclude=actor)


def _active_copies(db: Session, doc: Document) -> list[PaperCopy]:
    return list(db.scalars(select(PaperCopy).where(PaperCopy.document_id == doc.id, PaperCopy.status == "active").options(*_options())).all())


def on_released(db: Session, doc: Document, user: User | None) -> None:
    """文件發行新版：非最新發行版、使用中的紙本改為待回收。"""
    cfg = get_config(db)
    v = doc.latest_released_version
    if not cfg["enabled"] or v is None:
        return
    rows = [c for c in _active_copies(db, doc) if c.version_id != v.id]
    if not rows:
        return
    now = today()
    for c in rows:
        _recall(db, c, "superseded", cfg, now)
    audit.log(db, user, "paper_recall", "document", doc.id, number=doc.full_number, reason="superseded", revision=v.revision,
              copies=[c.number for c in rows])
    db.flush()
    _notify_recall(db, rows, doc, f"{doc.full_number} {doc.title} 已發行 {v.revision} 版，下列舊版紙本要回收。", user)


def on_obsolete(db: Session, doc: Document, user: User | None) -> None:
    cfg = get_config(db)
    if not cfg["enabled"]:
        return
    rows = _active_copies(db, doc)
    if not rows:
        return
    now = today()
    for c in rows:
        _recall(db, c, "obsolete", cfg, now)
    audit.log(db, user, "paper_recall", "document", doc.id, number=doc.full_number, reason="obsolete", copies=[c.number for c in rows])
    db.flush()
    _notify_recall(db, rows, doc, f"{doc.full_number} {doc.title} 已作廢，所有紙本都要回收。", user)


def on_transmittal_issued(db: Session, t: Transmittal, user: User) -> list[PaperCopy]:
    """發圖單發出：依每一項的份數登記紙本，持有者為收件單位。"""
    cfg = get_config(db)
    if not cfg["enabled"] or not cfg["from_transmittals"]:
        return []
    if t.purpose not in AUTO_PURPOSES and not cfg["include_reference"]:
        return []
    holder = " ".join(x for x in (t.recipient_name, t.recipient_contact) if x)[:200]
    rows = []
    for i in t.items:
        if i.copies <= 0:
            continue
        c = PaperCopy(document=i.document, version=i.version, copies=i.copies, holder_name=holder, recipient_id=t.recipient_id,
                      kind="issued", transmittal=t, status="active", created_by=user)
        db.add(c)
        rows.append(c)
    if not rows:
        return []
    db.flush()
    for c in rows:
        c.number = f"PC-{c.id:05d}"
    audit.log(db, user, "paper_from_transmittal", "transmittal", t.id, number=t.number, copies=[c.number for c in rows],
              total=sum(c.copies for c in rows))
    db.flush()
    return rows


def on_transmittal_cancelled(db: Session, t: Transmittal, user: User) -> None:
    cfg = get_config(db)
    rows = list(db.scalars(select(PaperCopy).where(PaperCopy.transmittal_id == t.id, PaperCopy.status == "active").options(*_options())).all())
    if not rows:
        return
    now = today()
    for c in rows:
        _recall(db, c, "transmittal_cancelled", cfg, now)
    audit.log(db, user, "paper_recall", "transmittal", t.id, number=t.number, reason="transmittal_cancelled", copies=[c.number for c in rows])
    db.flush()


def count_for_transmittal(db: Session, tid: int) -> tuple[int, int]:
    """發圖單帶入的紙本：（筆數, 份數）。"""
    row = db.execute(
        select(func.count(PaperCopy.id), func.coalesce(func.sum(PaperCopy.copies), 0)).where(
            PaperCopy.transmittal_id == tid, PaperCopy.status != "cancelled")
    ).one()
    return int(row[0]), int(row[1])


# ---------------------------------------------------------------- 手動登記與處理


def _apply_holder(db: Session, c: PaperCopy, data: dict) -> None:
    rid = data.get("recipient_id")
    uid = data.get("holder_user_id")
    name = (data.get("holder_name") or "").strip()
    r = db.get(Recipient, rid) if rid else None
    if rid and r is None:
        fail(404, "找不到收件單位")
    u = db.get(User, uid) if uid else None
    if uid and u is None:
        fail(404, "找不到使用者")
    c.recipient = r
    c.holder_user = u
    if not name:
        if r is not None:
            name = " ".join(x for x in (r.name, r.contact) if x)
        elif u is not None:
            name = u.display_name
        elif c.kind == "master":
            name = MASTER_HOLDER
    if not name:
        fail(422, "請填寫持有者（通訊錄、同仁或自填，例如「三廠組裝線」）")
    c.holder_name = name[:200]


def _copies(value) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        fail(422, "份數必須是整數")
    if not 1 <= n <= 999:
        fail(422, "份數要在 1～999 之間")
    return n


def create(db: Session, user: User, data: dict) -> PaperCopy:
    cfg = _ensure_enabled(db)
    doc = db.get(Document, data.get("document_id") or 0)
    if doc is None:
        fail(404, "找不到文件")
    released = [v for v in doc.versions if v.released_at]
    if not released:
        fail(422, "這份文件還沒有發行版，紙本只能登記已發行的版次")
    vid = data.get("version_id")
    v = next((x for x in released if x.id == vid), None) if vid else released[-1]
    if v is None:
        fail(422, "只能登記這份文件已發行的版次")
    kind = data.get("kind") or "issued"
    if kind not in KIND_LABEL:
        fail(422, "種類只能是發出或資料室正本")
    c = PaperCopy(document=doc, version=v, kind=kind, copies=_copies(data.get("copies", 1)), status="active", created_by=user,
                  location=(data.get("location") or "").strip()[:200], note=(data.get("note") or "").strip())
    _apply_holder(db, c, data)
    db.add(c)
    db.flush()
    c.number = f"PC-{c.id:05d}"
    now = today()
    if doc.state == DocState.obsolete:
        _recall(db, c, "obsolete", cfg, now)
    elif v.id != released[-1].id:
        _recall(db, c, "superseded", cfg, now)
    audit.log(db, user, "paper_create", "paper_copy", c.id, number=c.number, document=number_with_revision(doc, v.revision),
              holder=c.holder_name, copies=c.copies, kind=kind, status=c.status)
    db.flush()
    return c


def _ensure_open(c: PaperCopy) -> None:
    if c.status not in OPEN:
        fail(409, f"這筆紙本已{STATUS_LABEL[c.status]}")


def update(db: Session, c: PaperCopy, user: User, data: dict) -> None:
    _ensure_open(c)
    if "copies" in data and data["copies"] is not None:
        c.copies = _copies(data["copies"])
    if any(k in data for k in ("holder_name", "holder_user_id", "recipient_id")):
        _apply_holder(db, c, {"holder_name": data.get("holder_name", c.holder_name), "holder_user_id": data.get("holder_user_id", c.holder_user_id),
                              "recipient_id": data.get("recipient_id", c.recipient_id)})
    for k in ("location", "note"):
        if k in data and data[k] is not None:
            setattr(c, k, data[k].strip()[:200] if k == "location" else data[k].strip())
    audit.log(db, user, "paper_update", "paper_copy", c.id, number=c.number)
    db.flush()


def cancel(db: Session, c: PaperCopy, user: User, reason: str) -> None:
    _ensure_open(c)
    if not (reason or "").strip():
        fail(422, "請填寫作廢原因")
    if c.open_loan:
        fail(409, "正本借出中，請先登記歸還")
    c.status = "cancelled"
    c.return_note = reason.strip()
    c.returned_at = utcnow()
    c.returned_by = user
    audit.log(db, user, "paper_cancel", "paper_copy", c.id, number=c.number, reason=c.return_note)
    db.flush()


def _check_mark(c: PaperCopy, status: str) -> None:
    if status not in MARKS:
        fail(422, "結果只能是已回收、已銷毀或遺失")
    if c.status not in OPEN:
        fail(409, f"{c.number} 已{STATUS_LABEL[c.status]}")
    loan = c.open_loan
    if loan:
        fail(409, f"{c.number} 正本借給 {loan.borrower_label} 中，請先登記歸還")


def mark(db: Session, c: PaperCopy, user: User, status: str, note: str = "") -> None:
    _check_mark(c, status)
    c.status = status
    c.returned_at = utcnow()
    c.returned_by = user
    c.return_note = (note or "").strip()
    audit.log(db, user, "paper_mark", "paper_copy", c.id, number=c.number, result=status, note=c.return_note)
    db.flush()


def bulk_mark(db: Session, ids: list[int], user: User, status: str, note: str = "") -> int:
    ids = list(dict.fromkeys(ids))
    if not ids:
        fail(422, "請勾選要處理的紙本")
    rows = [load(db, i) for i in ids]
    for c in rows:
        _check_mark(c, status)
    for c in rows:
        mark(db, c, user, status, note)
    return len(rows)


# ---------------------------------------------------------------- 正本借閱


def lend(db: Session, c: PaperCopy, user: User, data: dict) -> PaperLoan:
    cfg = _ensure_enabled(db)
    if c.kind != "master":
        fail(422, "只有資料室正本可以借閱")
    if c.status == "recall":
        fail(409, "這份正本是舊版（待回收），不能借出")
    _ensure_open(c)
    if c.open_loan:
        fail(409, f"這份正本已借給 {c.open_loan.borrower_label}")
    uid = data.get("borrower_user_id")
    u = db.get(User, uid) if uid else None
    if uid and (u is None or not u.is_active):
        fail(404, "找不到借閱人")
    name = (data.get("borrower_name") or "").strip()
    if u is None and not name:
        fail(422, "請選擇借閱的同仁或填寫借閱人")
    now = today()
    due = data.get("due_on") or now + timedelta(days=cfg["loan_days"])
    if due < now:
        fail(422, "歸還日不能早於今天")
    loan = PaperLoan(borrower_user=u, borrower_name=name[:100], due_on=due, note=(data.get("note") or "").strip(), created_by=user)
    c.loans.append(loan)
    db.flush()
    audit.log(db, user, "paper_lend", "paper_copy", c.id, number=c.number, borrower=loan.borrower_label, due=due.isoformat())
    if u is not None:
        notify(db, [u], f"借閱紙本正本：{c.document.full_number}",
               f"{c.number} {number_with_revision(c.document, c.version.revision)} {c.document.title}，請於 {due} 前歸還資料室。",
               "/paper-copies?tab=master", exclude=user)
    db.flush()
    return loan


def _ensure_loan_open(loan: PaperLoan) -> None:
    if loan.returned_at is not None:
        fail(409, "這筆借閱已歸還")


def receive(db: Session, loan: PaperLoan, user: User, note: str = "") -> None:
    _ensure_loan_open(loan)
    loan.returned_at = utcnow()
    loan.received_by = user
    if (note or "").strip():
        loan.note = "\n".join(x for x in (loan.note, note.strip()) if x)
    c = loan.copy
    audit.log(db, user, "paper_return", "paper_copy", c.id, number=c.number, borrower=loan.borrower_label)
    db.flush()


def extend(db: Session, loan: PaperLoan, user: User, due_on: date) -> None:
    _ensure_loan_open(loan)
    if due_on is None or due_on < today():
        fail(422, "新的歸還日不能早於今天")
    loan.due_on = due_on
    loan.reminded_on = None
    c = loan.copy
    audit.log(db, user, "paper_extend", "paper_copy", c.id, number=c.number, borrower=loan.borrower_label, due=due_on.isoformat())
    db.flush()


# ---------------------------------------------------------------- 查詢


def search(db: Session, *, status: str = "", kind: str = "", project_id: int | None = None, document_id: int | None = None,
           transmittal_id: int | None = None, q: str = "", overdue: bool = False) -> tuple[list[PaperCopy], dict]:
    stmt = select(PaperCopy).join(Document, PaperCopy.document_id == Document.id).options(*_options())
    if project_id:
        stmt = stmt.where(Document.project_id == project_id)
    if document_id:
        stmt = stmt.where(PaperCopy.document_id == document_id)
    if transmittal_id:
        stmt = stmt.where(PaperCopy.transmittal_id == transmittal_id)
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(PaperCopy.number.ilike(like), PaperCopy.holder_name.ilike(like), PaperCopy.location.ilike(like),
                              Document.doc_number.ilike(like), Document.title.ilike(like)))
    rows = list(db.scalars(stmt.order_by(PaperCopy.id.desc())).all())
    now = today()
    kinds = {c.id: overdue_kind(c, now) for c in rows}
    counts = {
        "recall": sum(1 for c in rows if c.status == "recall"),
        "recall_overdue": sum(1 for c in rows if kinds[c.id] == "recall"),
        "active": sum(1 for c in rows if c.status == "active" and c.kind == "issued"),
        "master": sum(1 for c in rows if c.kind == "master" and c.status in OPEN),
        "lent": sum(1 for c in rows if c.open_loan is not None),
        "loan_overdue": sum(1 for c in rows if kinds[c.id] == "loan"),
        "closed": sum(1 for c in rows if c.status in CLOSED),
        "all": len(rows),
    }
    if kind:
        rows = [c for c in rows if c.kind == kind]
    if status == "open":
        rows = [c for c in rows if c.status in OPEN]
    elif status == "closed":
        rows = [c for c in rows if c.status in CLOSED]
    elif status == "lent":
        rows = [c for c in rows if c.open_loan is not None]
    elif status:
        rows = [c for c in rows if c.status == status]
    if overdue:
        rows = [c for c in rows if kinds[c.id]]
    if status == "recall" or overdue:
        rows.sort(key=lambda c: (not kinds[c.id], c.recall_due or date.max, c.id))
    return rows, counts


def for_document(db: Session, doc: Document) -> list[dict]:
    rows = db.scalars(select(PaperCopy).where(PaperCopy.document_id == doc.id).options(*_options()).order_by(PaperCopy.id.desc())).all()
    return [out(c) for c in rows]


def recall_count(db: Session, doc_id: int) -> int:
    return db.scalar(select(func.count(PaperCopy.id)).where(PaperCopy.document_id == doc_id, PaperCopy.status == "recall")) or 0


def for_user(db: Session, user: User, limit: int = 10) -> tuple[int, int, list[dict], list[dict]]:
    """首頁：我要追回收的紙本、我借的（或我登記而逾期未還的）正本。回傳（回收數, 借閱數, 回收清單, 借閱清單）。"""
    now = today()
    recall = db.scalars(select(PaperCopy).where(PaperCopy.status == "recall").options(*_options())).all()
    mine = [c for c in recall if responsible(c).id == user.id or c.holder_user_id == user.id]
    mine.sort(key=lambda c: (not overdue_kind(c, now), c.recall_due or date.max, c.id))
    loans = db.scalars(
        select(PaperLoan).where(PaperLoan.returned_at.is_(None), or_(PaperLoan.borrower_user_id == user.id, PaperLoan.created_by_id == user.id))
    ).all()
    loans = [x for x in loans if x.borrower_user_id == user.id or x.due_on < now]
    loans.sort(key=lambda x: (x.due_on, x.id))
    loan_rows = []
    for x in loans[:limit]:
        b = brief(x.copy, now)
        b["role"] = "borrower" if x.borrower_user_id == user.id else "lender"
        loan_rows.append(b)
    return len(mine), len(loans), [brief(c, now) for c in mine[:limit]], loan_rows


def send_reminders(db: Session, now: date | None = None) -> dict:
    now = now or today()
    if not get_config(db)["enabled"]:
        return {"paper_recall_overdue": 0, "paper_loan_overdue": 0}
    rows = db.scalars(select(PaperCopy).where(PaperCopy.status == "recall", PaperCopy.recall_due < now).options(*_options())).all()
    groups: dict[int, tuple[User, list[PaperCopy]]] = {}
    n_recall = 0
    for c in rows:
        if c.reminded_on is not None and (now - c.reminded_on).days < RECALL_REMIND_EVERY:
            continue
        c.reminded_on = now
        n_recall += 1
        for u in {responsible(c), c.holder_user}:
            if u is not None:
                groups.setdefault(u.id, (u, []))[1].append(c)
    for u, cs in groups.values():
        lines = [f"{c.number} {number_with_revision(c.document, c.version.revision)} {c.holder_name} {c.copies} 份（期限 {c.recall_due}）" for c in cs]
        notify(db, [u], f"舊版紙本逾期未回收（{len(cs)} 筆）", "請盡快回收或請對方銷毀，並在系統登記結果：\n" + "\n".join(lines),
               "/paper-copies?tab=recall")
    loans = db.scalars(select(PaperLoan).where(PaperLoan.returned_at.is_(None), PaperLoan.due_on < now)).all()
    n_loan = 0
    for x in loans:
        if x.reminded_on is not None and (now - x.reminded_on).days < LOAN_REMIND_EVERY:
            continue
        c = x.copy
        users = [u for u in (x.borrower_user, x.created_by) if u is not None]
        notify(db, users, f"紙本正本借閱逾期：{c.document.full_number}",
               f"{c.number} {number_with_revision(c.document, c.version.revision)} {c.document.title}，借閱人 {x.borrower_label}，"
               f"應於 {x.due_on} 歸還，已逾期 {(now - x.due_on).days} 天。", "/paper-copies?tab=master")
        x.reminded_on = now
        n_loan += 1
    db.flush()
    return {"paper_recall_overdue": n_recall, "paper_loan_overdue": n_loan}


# ---------------------------------------------------------------- 匯出


def export_excel(rows: list[PaperCopy]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    from app.services.periodic_review import local_date

    now = today()
    wb = Workbook()
    ws = wb.active
    ws.title = "紙本圖"
    ws.append(["編號", "圖號", "版次", "名稱", "最新版", "種類", "持有者", "份數", "位置", "狀態", "回收原因", "回收期限",
               "結果日期", "經手人", "說明", "發圖單", "借閱人", "應還日", "登記人", "登記日"])
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for c in rows:
        b = brief(c, now)
        loan = c.open_loan
        ws.append([c.number, b["document"]["number"], b["revision"], c.document.title, b["latest_revision"], KIND_LABEL.get(c.kind, c.kind),
                   c.holder_name, c.copies, c.location, STATUS_LABEL[c.status], REASON_LABEL.get(c.recall_reason, ""), c.recall_due,
                   local_date(c.returned_at) if c.returned_at else None, c.returned_by.display_name if c.returned_by else "",
                   c.return_note, c.transmittal.number if c.transmittal else "", loan.borrower_label if loan else "",
                   loan.due_on if loan else None, c.created_by.display_name, local_date(c.created_at)])
    for col, width in zip("ABCDEFGHIJKLMNOPQRST", [10, 18, 6, 28, 6, 10, 24, 6, 16, 8, 10, 11, 11, 10, 24, 11, 10, 11, 10, 11]):
        ws.column_dimensions[col].width = width
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


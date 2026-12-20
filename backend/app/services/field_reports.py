"""現場回報（P26）：現場人員掃描圖面 QR 碼後，回報圖面問題並附照片。

- 免登入可回報（填姓名與聯絡方式），管理員可關閉；登入者自動帶入身分
- 通知文件建立者、最新版建立者、最新發行版送審人與「現場回報處理」群組
- 工程師以上可以認領、回覆（公開或僅內部）、結案、重新開啟或轉成 ECR 草稿
- 回報者用追蹤連結查看處理狀態與公開回覆
"""

import io
import secrets

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models import (
    Document,
    DocumentVersion,
    FieldReport,
    FieldReportPhoto,
    FieldReportReply,
    Group,
    ReviewItem,
    ReviewKind,
    ReviewRequest,
    ReviewStatus,
    Role,
    SystemSetting,
    User,
    utcnow,
)
from app.services import audit
from app.services.notify import notify
from app.services.versioning import VersioningError

KEY = "field_report"
DEFAULTS: dict = {"enabled": True, "public": True, "group_id": None}
CATEGORIES = {
    "dimension": "尺寸問題",
    "conflict": "干涉衝突",
    "unbuildable": "無法加工或組裝",
    "unclear": "圖面不清楚",
    "other": "其他",
}
STATUS_LABEL = {"open": "待處理", "acknowledged": "處理中", "resolved": "已結案", "converted": "已轉 ECR"}
OPEN = ("open", "acknowledged")
MAX_PHOTOS = 5
MAX_PHOTO_BYTES = 15 * 1024 * 1024
MAX_SIDE = 2000


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = dict(row.value) if row else {}
    return {**DEFAULTS, **{k: v[k] for k in DEFAULTS if k in v}}


def save_config(db: Session, value: dict, user: User) -> dict:
    value = value or {}
    gid = value.get("group_id")
    if gid in ("", 0):
        gid = None
    if gid is not None:
        try:
            gid = int(gid)
        except (TypeError, ValueError):
            raise VersioningError(422, "處理群組不正確")
        if not db.get(Group, gid):
            raise VersioningError(422, "找不到這個群組")
    cfg = {"enabled": bool(value.get("enabled", True)), "public": bool(value.get("public", True)), "group_id": gid}
    row = db.get(SystemSetting, KEY) or SystemSetting(key=KEY)
    row.value = cfg
    row.updated_by_id = user.id
    db.add(row)
    audit.log(db, user, "field_report_settings", "system", None, **cfg)
    db.flush()
    return cfg


# ---------------------------------------------------------------- 負責人


def _release_submitter(db: Session, v: DocumentVersion | None) -> User | None:
    if not v:
        return None
    req = db.scalars(
        select(ReviewRequest)
        .join(ReviewItem, ReviewItem.request_id == ReviewRequest.id)
        .where(ReviewItem.version_id == v.id, ReviewRequest.kind == ReviewKind.release, ReviewRequest.status == ReviewStatus.approved)
        .order_by(ReviewRequest.id.desc())
    ).first()
    return req.submitted_by if req else None


def owners(db: Session, doc: Document) -> list[User]:
    """圖面負責人：文件建立者、最新版建立者、最新發行版的送審人（依序、去重複）。"""
    out: list[User] = []
    for u in (doc.created_by, doc.latest_version.created_by if doc.latest_version else None, _release_submitter(db, doc.latest_released_version)):
        if u and u.is_active and u not in out:
            out.append(u)
    return out


def handlers(db: Session, doc: Document) -> list[User]:
    """收到回報通知的人：負責人＋處理群組成員。"""
    users = owners(db, doc)
    gid = get_config(db)["group_id"]
    group = db.get(Group, gid) if gid else None
    for u in group.members if group else []:
        if u.is_active and u not in users:
            users.append(u)
    return users


def _link(r: FieldReport) -> str:
    return f"/field-reports/{r.id}"


def _subject(r: FieldReport) -> str:
    d, v = r.document, r.version
    return f"{r.number} {v.full_number or d.doc_number or ''} {d.title}（{v.revision} 版）"


# ---------------------------------------------------------------- 照片


def process_photo(data: bytes) -> tuple[bytes, int, int]:
    """依 EXIF 轉正、移除 EXIF（含 GPS）、縮到長邊 2000 px，存成 JPEG。打不開的檔案丟 422。"""
    from PIL import Image, ImageOps, UnidentifiedImageError

    if len(data) > MAX_PHOTO_BYTES:
        raise VersioningError(422, "照片太大（每張最多 15 MB）")
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except (UnidentifiedImageError, OSError, ValueError):
        raise VersioningError(422, "照片格式不支援，請上傳 JPEG 或 PNG")
    img = ImageOps.exif_transpose(img)
    if img.mode not in ("RGB", "L"):
        bg = Image.new("RGB", img.size, (255, 255, 255))
        rgba = img.convert("RGBA")
        bg.paste(rgba, mask=rgba.split()[-1])
        img = bg
    img.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    img.convert("RGB").save(out, "JPEG", quality=85, optimize=True)  # 不帶 exif 參數，等於移除所有 EXIF
    return out.getvalue(), img.width, img.height


# ---------------------------------------------------------------- 建立


def create(
    db: Session,
    v: DocumentVersion,
    *,
    category: str,
    description: str,
    name: str = "",
    company: str = "",
    contact: str = "",
    photos: list[bytes] | None = None,
    user: User | None = None,
    ip: str = "",
    machine_serial: str = "",
) -> FieldReport:
    from app.storage import get_storage

    cfg = get_config(db)
    if not cfg["enabled"]:
        raise VersioningError(403, "系統目前不接受現場回報")
    if user is None and not cfg["public"]:
        raise VersioningError(401, "請先登入再回報")
    description = (description or "").strip()
    if not description:
        raise VersioningError(422, "請說明問題")
    if len(description) > 2000:
        raise VersioningError(422, "說明最多 2000 字")
    if category not in CATEGORIES:
        raise VersioningError(422, "問題類別不正確")
    name, company, contact = (name or "").strip()[:100], (company or "").strip()[:100], (contact or "").strip()[:200]
    if user is None and (not name or not contact):
        raise VersioningError(422, "請填寫姓名與聯絡方式（電話或 Email），設計人員才能和你聯絡")
    photos = photos or []
    if len(photos) > MAX_PHOTOS:
        raise VersioningError(422, f"照片最多 {MAX_PHOTOS} 張")
    processed = [process_photo(p) for p in photos]

    r = FieldReport(
        document=v.document,
        version=v,
        category=category,
        description=description,
        reporter_user=user,
        reporter_name=name or ((user.display_name or user.username) if user else ""),
        reporter_company=company,
        reporter_contact=contact or ((user.email or "") if user else ""),
        reporter_ip=ip[:64],
        track_token=secrets.token_urlsafe(18)[:24],
    )
    db.add(r)
    db.flush()
    r.number = f"FR-{r.id:05d}"
    if (machine_serial or "").strip():
        from app.services import machines

        machines.match_field_report(db, r, machine_serial)
    st = get_storage()
    for n, (data, w, h) in enumerate(processed, 1):
        key = f"field-reports/{r.id}/{n}.jpg"
        st.put_bytes(key, data, "image/jpeg")
        r.photos.append(FieldReportPhoto(storage_key=key, content_type="image/jpeg", width=w, height=h, size=len(data)))
    db.flush()

    doc = v.document
    latest = doc.latest_released_version
    old = latest is not None and v.released_at is not None and latest.id != v.id
    who = r.reporter_name + (f"（{r.reporter_company}）" if r.reporter_company else "")
    body = f"{who} 回報「{CATEGORIES[category]}」：{description[:200]}"
    if old:
        body += f"\n注意：回報的是舊版 {v.revision}，最新版是 {latest.revision}。"
    if r.machine_serial_text:
        body += f"\n機台序號：{r.machine_serial_text}" + ("" if r.machine_id else "（系統裡沒有這台機台）")
    if processed:
        body += f"\n附 {len(processed)} 張照片。"
    notify(db, handlers(db, doc), f"現場回報：{_subject(r)}", body, _link(r), exclude=user)
    audit.log(db, user, "field_report_create", "field_report", r.id, number=r.number, document=doc.id, version=v.label, ip=ip if user is None else None)
    return r


# ---------------------------------------------------------------- 處理


def _responded(r: FieldReport) -> None:
    if r.first_response_at is None:
        r.first_response_at = utcnow()


def _check_editor(user: User) -> None:
    if user.role not in (Role.admin, Role.engineer):
        raise VersioningError(403, "只有工程師與管理員可以處理現場回報")


def _notify_others(db: Session, r: FieldReport, user: User, title: str, body: str) -> None:
    users = handlers(db, r.document)
    if r.assignee and r.assignee not in users:
        users.append(r.assignee)
    if r.reporter_user and r.reporter_user not in users:
        users.append(r.reporter_user)
    notify(db, users, title, body, _link(r), exclude=user)


def acknowledge(db: Session, r: FieldReport, user: User) -> FieldReport:
    _check_editor(user)
    if r.status not in OPEN:
        raise VersioningError(409, "這筆回報已經結案")
    r.status = "acknowledged"
    r.assignee = user
    _responded(r)
    audit.log(db, user, "field_report_acknowledge", "field_report", r.id, number=r.number)
    _notify_others(db, r, user, f"現場回報處理中：{_subject(r)}", f"{user.display_name} 已認領這筆回報。")
    return r


def reply(db: Session, r: FieldReport, user: User, body: str, public: bool = True) -> FieldReportReply:
    _check_editor(user)
    body = (body or "").strip()
    if not body:
        raise VersioningError(422, "請填寫回覆內容")
    if len(body) > 2000:
        raise VersioningError(422, "回覆最多 2000 字")
    rep = FieldReportReply(user=user, body=body, public=bool(public))
    r.replies.append(rep)
    _responded(r)
    if r.status == "open":
        r.status = "acknowledged"
        r.assignee = r.assignee or user
    db.flush()
    audit.log(db, user, "field_report_reply", "field_report", r.id, number=r.number, public=bool(public))
    _notify_others(db, r, user, f"現場回報有新回覆：{_subject(r)}", f"{user.display_name}：{body[:200]}")
    return rep


def resolve(db: Session, r: FieldReport, user: User, resolution: str) -> FieldReport:
    _check_editor(user)
    resolution = (resolution or "").strip()
    if not resolution:
        raise VersioningError(422, "請填寫結案說明（例如：已確認圖面無誤、已現場說明、下一版修正）")
    if r.status not in OPEN:
        raise VersioningError(409, "這筆回報已經結案")
    r.status = "resolved"
    r.resolution = resolution[:2000]
    r.resolved_by = user
    r.resolved_at = utcnow()
    _responded(r)
    audit.log(db, user, "field_report_resolve", "field_report", r.id, number=r.number)
    _notify_others(db, r, user, f"現場回報已結案：{_subject(r)}", f"{user.display_name}：{resolution[:200]}")
    return r


def reopen(db: Session, r: FieldReport, user: User) -> FieldReport:
    _check_editor(user)
    if r.status != "resolved":
        raise VersioningError(409, "只有已結案的回報可以重新開啟")
    r.status = "acknowledged" if r.assignee_id else "open"
    r.resolved_by, r.resolved_at = None, None
    audit.log(db, user, "field_report_reopen", "field_report", r.id, number=r.number)
    _notify_others(db, r, user, f"現場回報重新開啟：{_subject(r)}", f"{user.display_name} 重新開啟這筆回報。")
    return r


def convert_to_ecr(db: Session, r: FieldReport, user: User):
    from app.services import changes

    _check_editor(user)
    if r.status not in OPEN:
        raise VersioningError(409, "這筆回報已經結案或已轉 ECR")
    v = r.version
    who = r.reporter_name + (f"（{r.reporter_company}）" if r.reporter_company else "")
    reason = (
        f"現場回報 {r.number}（{CATEGORIES.get(r.category, r.category)}）\n"
        f"回報者：{who}{('，聯絡方式：' + r.reporter_contact) if r.reporter_contact else ''}\n"
        f"圖面：{v.full_number or r.document.doc_number or ''} {r.document.title}（{v.revision} 版）\n\n{r.description}"
    )
    title = f"現場回報 {r.number}：{r.description[:40]}"
    ecr = changes.create_ecr(
        db, user, title=title[:255], reason=reason, project_id=r.document.project_id, document_ids=[r.document_id]
    )
    r.status = "converted"
    r.ecr = ecr
    r.assignee = r.assignee or user
    r.resolved_by, r.resolved_at = user, utcnow()
    r.resolution = f"已轉成 {ecr.number}"
    _responded(r)
    db.flush()
    audit.log(db, user, "field_report_convert", "field_report", r.id, number=r.number, ecr=ecr.number)
    _notify_others(db, r, user, f"現場回報已轉 ECR：{_subject(r)}", f"{user.display_name} 已轉成 {ecr.number}，將依變更流程處理。")
    return ecr


# ---------------------------------------------------------------- 查詢


def _user_brief(u: User | None) -> dict | None:
    return {"id": u.id, "username": u.username, "display_name": u.display_name} if u else None


def out(r: FieldReport, detail: bool = False) -> dict:
    d, v = r.document, r.version
    latest = d.latest_released_version
    o = {
        "id": r.id,
        "number": r.number,
        "category": r.category,
        "category_label": CATEGORIES.get(r.category, r.category),
        "description": r.description,
        "status": r.status,
        "status_label": STATUS_LABEL.get(r.status, r.status),
        "document": {"id": d.id, "doc_number": d.doc_number, "title": d.title, "doc_type": d.doc_type.value},
        "version": {"id": v.id, "revision": v.revision, "full_number": v.full_number, "label": v.label},
        "old_version": bool(latest and v.released_at is not None and latest.id != v.id),
        "latest_revision": latest.revision if latest else None,
        "reporter": {
            "name": r.reporter_name,
            "company": r.reporter_company,
            "contact": r.reporter_contact,
            "user": _user_brief(r.reporter_user),
        },
        "assignee": _user_brief(r.assignee),
        "machine": {"id": r.machine.id, "serial": r.machine.serial, "customer": r.machine.customer} if r.machine else None,
        "machine_serial_text": r.machine_serial_text,
        "photo_count": len(r.photos),
        "ecr": {"id": r.ecr.id, "number": r.ecr.number, "status": r.ecr.status.value} if r.ecr else None,
        "resolution": r.resolution,
        "resolved_by": _user_brief(r.resolved_by),
        "resolved_at": r.resolved_at,
        "first_response_at": r.first_response_at,
        "created_at": r.created_at,
        "updated_at": r.updated_at,
    }
    if detail:
        o["photos"] = [{"n": n, "width": p.width, "height": p.height, "size": p.size} for n, p in enumerate(r.photos, 1)]
        o["replies"] = [
            {"id": x.id, "user": _user_brief(x.user), "body": x.body, "public": x.public, "created_at": x.created_at} for x in r.replies
        ]
        o["reporter"]["ip"] = r.reporter_ip
    return o


def track(db: Session, token: str) -> dict | None:
    """回報者的追蹤頁：只給公開資訊。"""
    if not token or len(token) > 32:
        return None
    r = db.scalar(select(FieldReport).where(FieldReport.track_token == token))
    if not r:
        return None
    d, v = r.document, r.version
    return {
        "number": r.number,
        "status": r.status,
        "status_label": STATUS_LABEL.get(r.status, r.status),
        "category_label": CATEGORIES.get(r.category, r.category),
        "description": r.description,
        "document": {"number": v.full_number or d.doc_number or "", "title": d.title, "revision": v.revision},
        "created_at": r.created_at,
        "photo_count": len(r.photos),
        "assignee": r.assignee.display_name if r.assignee else None,
        "replies": [
            {"by": x.user.display_name, "body": x.body, "created_at": x.created_at} for x in r.replies if x.public
        ],
        "resolution": r.resolution if r.status in ("resolved", "converted") else "",
        "resolved_at": r.resolved_at,
        "ecr_number": r.ecr.number if r.ecr else None,
    }


def mine_filter(db: Session, user: User):
    """「我負責的」：我被指派的、我是圖面負責人、或我在處理群組。"""
    conds = [FieldReport.assignee_id == user.id, Document.created_by_id == user.id]
    gid = get_config(db)["group_id"]
    group = db.get(Group, gid) if gid else None
    if group and user in group.members:
        conds.append(FieldReport.id.isnot(None))
    latest_creator = (
        select(DocumentVersion.document_id)
        .where(DocumentVersion.created_by_id == user.id)
        .scalar_subquery()
    )
    conds.append(FieldReport.document_id.in_(latest_creator))
    return or_(*conds)


def search(db: Session, user: User, status: str | None = None, document_id: int | None = None, mine: bool = False,
           page: int = 1, page_size: int = 50) -> dict:
    stmt = select(FieldReport).join(Document, Document.id == FieldReport.document_id)
    if status == "open":
        stmt = stmt.where(FieldReport.status.in_(OPEN))
    elif status == "closed":
        stmt = stmt.where(FieldReport.status.in_(("resolved", "converted")))
    elif status in STATUS_LABEL:
        stmt = stmt.where(FieldReport.status == status)
    if document_id:
        stmt = stmt.where(FieldReport.document_id == document_id)
    if mine:
        stmt = stmt.where(mine_filter(db, user))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(FieldReport.id.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    return {"total": total, "items": [out(r) for r in rows]}


def open_count(db: Session, document_id: int) -> int:
    return db.scalar(
        select(func.count(FieldReport.id)).where(FieldReport.document_id == document_id, FieldReport.status.in_(OPEN))
    ) or 0


def for_user(db: Session, user: User, limit: int = 10) -> tuple[int, list[dict]]:
    """首頁：我負責的未結回報。"""
    stmt = select(FieldReport).join(Document, Document.id == FieldReport.document_id).where(
        FieldReport.status.in_(OPEN), mine_filter(db, user)
    )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(FieldReport.id.desc()).limit(limit)).all()
    return total, [out(r) for r in rows]


# ---------------------------------------------------------------- 統計（P28）

SLOW_RESPONSE_DAYS = 3


def _days(a, b) -> float | None:
    from app.services.reports import days_between

    return days_between(a, b) if a and b else None


def _stat(values: list[float]) -> dict:
    import statistics

    from app.services.reports import _round

    if not values:
        return {"count": 0, "avg_days": None, "median_days": None, "max_days": None}
    return {
        "count": len(values),
        "avg_days": _round(statistics.mean(values)),
        "median_days": _round(statistics.median(values)),
        "max_days": _round(max(values)),
    }


def _ratio(n: int, total: int) -> float | None:
    return round(n / total, 3) if total else None


def _source(r: FieldReport) -> str:
    if r.reporter_company:
        return r.reporter_company
    return "內部同仁" if r.reporter_user_id else "未填公司"


def _old_report_ids(db: Session, ids: list[int]) -> set[int]:
    """_is_old 的批次版：回報當下已有更新發行版的回報 id。"""
    from sqlalchemy.orm import aliased

    mine, newer = aliased(DocumentVersion), aliased(DocumentVersion)
    out: set[int] = set()
    for i in range(0, len(ids), 1000):
        chunk = ids[i : i + 1000]
        newer_exists = select(newer.id).where(
            newer.document_id == FieldReport.document_id, newer.id != FieldReport.version_id,
            newer.released_at > mine.released_at, newer.released_at <= FieldReport.created_at,
        ).exists()
        out |= set(db.scalars(select(FieldReport.id).join(mine, mine.id == FieldReport.version_id)
                              .where(FieldReport.id.in_(chunk), mine.released_at.is_not(None), newer_exists)).all())
    return out


def _is_old(r: FieldReport) -> bool:
    """回報當下是否已經有更新的發行版（現場拿舊圖）。"""
    from app.services.reports import _aware

    mine = r.version.released_at
    if mine is None:
        return False
    at = _aware(r.created_at)
    return any(
        v.id != r.version_id and v.released_at and _aware(mine) < _aware(v.released_at) <= at for v in r.document.versions
    )


def report_stats(db: Session, start, end, project_id: int | None = None, top: int = 10) -> dict:
    """管理報表的現場回報統計：期間依回報建立時間；未結清單反映目前狀態、不受期間限制。"""
    from sqlalchemy.orm import selectinload

    from app.models import Project
    from app.models import number_with_revision
    from app.services.reports import NO_PROJECT, _in_range, _round, _utc_bounds, latest_revisions, local, months

    lo, hi = _utc_bounds(start, end)
    now = utcnow()
    stmt = select(FieldReport).options(
        selectinload(FieldReport.document),
        selectinload(FieldReport.version),
        selectinload(FieldReport.photos),
        selectinload(FieldReport.assignee),
        selectinload(FieldReport.ecr),
    )
    # P73：只載入期間內建立、期間內結案，或目前未結的回報
    from datetime import timedelta

    from sqlalchemy import or_

    pad = timedelta(days=1)
    stmt = stmt.where(or_(FieldReport.created_at.between(lo - pad, hi + pad), FieldReport.resolved_at.between(lo - pad, hi + pad),
                          FieldReport.status.in_(list(OPEN))))
    if project_id is not None:  # P73：先在資料庫依專案篩選
        proj = Document.project_id == project_id if project_id else Document.project_id.is_(None)
        stmt = stmt.where(FieldReport.document_id.in_(select(Document.id).where(proj)))
    rows = db.scalars(stmt).all()
    if project_id is not None:
        rows = [r for r in rows if (r.document.project_id or NO_PROJECT) == project_id]
    period = [r for r in rows if _in_range(r.created_at, lo, hi)]
    # P73：「舊圖」與文件目前圖號用 SQL 一次算好，不載入每份文件的全部版本
    old_ids = _old_report_ids(db, [r.id for r in rows])
    revs = latest_revisions(db, list({r.document_id for r in period}))

    def _is_old(r: FieldReport) -> bool:
        return r.id in old_ids

    closed = [r for r in period if r.status in ("resolved", "converted")]
    total = len(period)
    resolve_days = [_days(r.created_at, r.resolved_at) for r in closed if r.resolved_at]
    response_days = [_days(r.created_at, r.first_response_at) for r in period if r.first_response_at]
    slow = [
        r for r in period
        if (r.first_response_at and _days(r.created_at, r.first_response_at) > SLOW_RESPONSE_DAYS)
        or (not r.first_response_at and _days(r.created_at, now) > SLOW_RESPONSE_DAYS)
    ]

    by_cat = []
    for key, label in CATEGORIES.items():
        rs = [r for r in period if r.category == key]
        days = [_days(r.created_at, r.resolved_at) for r in rs if r.status in ("resolved", "converted") and r.resolved_at]
        by_cat.append({"category": key, "label": label, "count": len(rs), "converted": sum(r.status == "converted" for r in rs),
                       "avg_resolve_days": _stat(days)["avg_days"]})

    docs: dict[int, dict] = {}
    for r in period:
        d = docs.setdefault(r.document_id, {
            "id": r.document_id, "doc_number": number_with_revision(r.document, revs.get(r.document_id, "")) or r.document.doc_number or "",
            "title": r.document.title,
            "count": 0, "open": 0, "converted": 0, "old_version": 0,
        })
        d["count"] += 1
        d["open"] += r.status in OPEN
        d["converted"] += r.status == "converted"
        d["old_version"] += _is_old(r)
    top_docs = sorted(docs.values(), key=lambda d: (-d["count"], -d["open"], d["doc_number"]))[:top]

    projects = {p.id: p for p in db.scalars(select(Project)).all()}
    by_proj: dict[int, dict] = {}
    for r in period:
        pid = r.document.project_id or NO_PROJECT
        p = projects.get(pid)
        e = by_proj.setdefault(pid, {"project_id": pid, "code": p.code if p else "", "name": p.name if p else "未指定專案", "count": 0, "open": 0})
        e["count"] += 1
        e["open"] += r.status in OPEN

    by_src: dict[str, dict] = {}
    for r in period:
        e = by_src.setdefault(_source(r), {"source": _source(r), "count": 0, "converted": 0})
        e["count"] += 1
        e["converted"] += r.status == "converted"

    by_handler: dict[int, dict] = {}
    for r in period:
        if not r.assignee:
            continue
        e = by_handler.setdefault(r.assignee_id, {"user": r.assignee.display_name, "count": 0, "open": 0, "_days": []})
        e["count"] += 1
        e["open"] += r.status in OPEN
        if r.status in ("resolved", "converted") and r.resolved_at:
            e["_days"].append(_days(r.created_at, r.resolved_at))
    handlers_out = [
        {"user": e["user"], "count": e["count"], "open": e["open"], "avg_resolve_days": _stat(e.pop("_days"))["avg_days"]}
        for e in sorted(by_handler.values(), key=lambda e: -e["count"])
    ]
    unassigned = sum(1 for r in period if not r.assignee_id)

    ms = months(start, end)
    new_series = dict.fromkeys(ms, 0)
    closed_series = dict.fromkeys(ms, 0)
    for r in period:
        m = local(r.created_at).strftime("%Y-%m")
        new_series[m] = new_series.get(m, 0) + 1
    for r in rows:
        if r.status in ("resolved", "converted") and _in_range(r.resolved_at, lo, hi):
            m = local(r.resolved_at).strftime("%Y-%m")
            if m in closed_series:
                closed_series[m] += 1

    open_rows = sorted((r for r in rows if r.status in OPEN), key=lambda r: r.created_at)
    return {
        "total": total,
        "status": {s: sum(r.status == s for r in period) for s in STATUS_LABEL},
        "converted_ratio": _ratio(sum(r.status == "converted" for r in period), total),
        "old_version": sum(_is_old(r) for r in period),
        "old_version_ratio": _ratio(sum(_is_old(r) for r in period), total),
        "with_photos_ratio": _ratio(sum(bool(r.photos) for r in period), total),
        "response": _stat(response_days),
        "resolve": _stat(resolve_days),
        "slow_response": len(slow),
        "slow_response_days": SLOW_RESPONSE_DAYS,
        "categories": by_cat,
        "documents": top_docs,
        "projects": sorted(by_proj.values(), key=lambda e: -e["count"]),
        "sources": sorted(by_src.values(), key=lambda e: (-e["count"], e["source"])),
        "handlers": handlers_out,
        "unassigned": unassigned,
        "trend": {"months": ms, "new": [new_series[m] for m in ms], "closed": [closed_series[m] for m in ms]},
        "open": [
            {"id": r.id, "number": r.number, "doc_number": r.version.full_number or r.document.doc_number or "", "title": r.document.title,
             "revision": r.version.revision, "category_label": CATEGORIES.get(r.category, r.category), "status": r.status,
             "assignee": r.assignee.display_name if r.assignee else None, "age_days": _round(_days(r.created_at, now)),
             "old_version": _is_old(r)}
            for r in open_rows
        ],
        "_rows": period,  # 匯出明細用，API 回傳前移除
        "_old_ids": old_ids,
    }


def detail_rows(period: list[FieldReport], old_ids: set[int] | None = None) -> list[list]:
    """Excel「現場回報明細」。"""
    from app.services.reports import _round, local

    out = []
    for r in sorted(period, key=lambda r: r.id):
        out.append([
            r.number, local(r.created_at).strftime("%Y-%m-%d %H:%M"), r.version.full_number or r.document.doc_number or "", r.document.title,
            r.version.revision, "是" if (r.id in old_ids if old_ids is not None else _is_old(r)) else "",
            CATEGORIES.get(r.category, r.category), r.description,
            r.reporter_name, _source(r), STATUS_LABEL.get(r.status, r.status), r.assignee.display_name if r.assignee else "",
            _round(_days(r.created_at, r.first_response_at)), _round(_days(r.created_at, r.resolved_at)) if r.status in ("resolved", "converted") else None,
            r.ecr.number if r.ecr else "",
        ])
    return out

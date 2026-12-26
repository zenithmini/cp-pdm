"""工程變更：ECR（申請）→ 審核核准 → ECN（通知）→ 執行：受影響文件開新版次 → 修改後送審發行 → ECN 自動結案。"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    ChangeNotice,
    ChangeNoticeItem,
    ChangeRequest,
    Document,
    DocState,
    ECNStatus,
    ECRStatus,
    Role,
    User,
    utcnow,
)
from app.services import audit, versioning
from app.services.notify import notify
from app.services.versioning import VersioningError

PRIORITIES = ("low", "normal", "high", "urgent")


def _docs(db: Session, ids: list[int]) -> list[Document]:
    ids = list(dict.fromkeys(ids))
    docs = db.scalars(select(Document).where(Document.id.in_(ids))).all() if ids else []
    if len(docs) != len(ids):
        raise VersioningError(404, "找不到部分文件")
    by_id = {d.id: d for d in docs}
    return [by_id[i] for i in ids]


def _check_editor(ecr: ChangeRequest, user: User) -> None:
    if ecr.raised_by_id != user.id and user.role != Role.admin:
        raise VersioningError(403, "只有提出人或管理員可以修改")


def create_ecr(
    db: Session,
    user: User,
    *,
    title: str,
    reason: str = "",
    before_text: str = "",
    after_text: str = "",
    description: str = "",
    priority: str = "normal",
    project_id: int | None = None,
    document_ids: list[int] | None = None,
) -> ChangeRequest:
    if priority not in PRIORITIES:
        raise VersioningError(422, "優先順序不正確")
    ecr = ChangeRequest(
        title=title,
        reason=reason,
        before_text=before_text,
        after_text=after_text,
        description=description,
        priority=priority,
        project_id=project_id,
        raised_by=user,
        documents=_docs(db, document_ids or []),
    )
    db.add(ecr)
    db.flush()
    ecr.number = f"ECR-{ecr.id:05d}"
    audit.log(db, user, "create", "ecr", ecr.id, number=ecr.number)
    return ecr


def update_ecr(db: Session, ecr: ChangeRequest, user: User, data: dict) -> ChangeRequest:
    _check_editor(ecr, user)
    if ecr.status not in (ECRStatus.draft, ECRStatus.rejected, ECRStatus.returned):
        raise VersioningError(409, "只有草稿或被退回的 ECR 可以修改")
    if "priority" in data and data["priority"] not in PRIORITIES:
        raise VersioningError(422, "優先順序不正確")
    if "document_ids" in data:
        ecr.documents = _docs(db, data.pop("document_ids") or [])
    for k, v in data.items():
        setattr(ecr, k, v)
    audit.log(db, user, "update", "ecr", ecr.id, fields=sorted(data))
    return ecr


def create_ecn(
    db: Session,
    user: User,
    *,
    title: str = "",
    description: str = "",
    ecr: ChangeRequest | None = None,
    document_ids: list[int] | None = None,
) -> ChangeNotice:
    if ecr is not None and ecr.status != ECRStatus.approved:
        raise VersioningError(409, "ECR 必須先核准才能開立 ECN")
    docs = _docs(db, document_ids) if document_ids else list(ecr.documents if ecr else [])
    if not docs:
        raise VersioningError(422, "ECN 至少要有一份受影響的文件")
    for d in docs:
        if d.state == DocState.obsolete:
            raise VersioningError(409, f"{d.full_number} 已作廢")
    ecn = ChangeNotice(
        title=title.strip() or (ecr.title if ecr else ""),
        description=description or ((ecr.description or ecr.reason) if ecr else ""),
        ecr=ecr,
        created_by=user,
        items=[ChangeNoticeItem(document=d, from_revision=d.revision) for d in docs],
    )
    if not ecn.title:
        raise VersioningError(422, "請填寫 ECN 標題")
    db.add(ecn)
    db.flush()
    ecn.number = f"ECN-{ecn.id:05d}"
    audit.log(db, user, "create", "ecn", ecn.id, number=ecn.number, ecr=ecr.number if ecr else None)
    return ecn


def execute_ecn(db: Session, ecn: ChangeNotice, user: User) -> ChangeNotice:
    """對每份受影響文件開新版次（00 → 01），版次掛上這張 ECN。"""
    if ecn.executed_at:
        raise VersioningError(409, "ECN 已經執行過")
    if ecn.status != ECNStatus.open:
        raise VersioningError(409, "ECN 已結案")
    from app.services import ecn_effectivity

    ecn_effectivity.check_before_execute(db, ecn)
    not_released = [i.document.full_number for i in ecn.items if i.document.state != DocState.released]
    if not_released:
        raise VersioningError(409, f"以下文件不是「已發行」狀態，不能開新版次：{'、'.join(not_released)}")
    for item in ecn.items:
        doc = item.document
        item.from_revision = doc.latest_released_version.revision
        item.to_version = versioning.revise(db, doc, user, ecn=ecn)
    ecn.executed_at = utcnow()
    db.flush()
    ecn_effectivity.queue_erp(db, ecn, ecn_effectivity.EVENT_EFFECTIVITY)
    from app.services import machines

    machines.sync_retrofits(db, ecn)
    audit.log(db, user, "execute", "ecn", ecn.id, number=ecn.number, documents=[i.document.full_number for i in ecn.items])
    recipients = [i.document.created_by for i in ecn.items]
    if ecn.ecr:
        recipients.append(ecn.ecr.raised_by)
    notify(
        db,
        recipients,
        f"ECN 已開立：{ecn.number} {ecn.title}",
        "以下文件已開新版次，請修改後送審：\n" + "\n".join(f"- {i.document.full_number} {i.document.title}" for i in ecn.items),
        f"/changes/ecn/{ecn.id}",
        exclude=user,
    )
    return ecn


def item_done(item: ChangeNoticeItem) -> bool:
    """這份文件的新版次是否已發行。"""
    if not item.to_version:
        return False
    released = item.document.latest_released_version
    return bool(released and versioning.revision_key(released.revision) >= versioning.revision_key(item.to_version.revision))


def on_released(db: Session, doc: Document, user: User) -> None:
    """文件發行後檢查相關的 ECN：所有文件的新版次都已發行就自動結案，ECR 一併結案。"""
    items = db.scalars(
        select(ChangeNoticeItem)
        .join(ChangeNotice)
        .where(ChangeNoticeItem.document_id == doc.id, ChangeNotice.status == ECNStatus.open)
    ).all()
    for ecn in {i.ecn for i in items}:
        if ecn.executed_at and all(item_done(i) for i in ecn.items):
            ecn.status = ECNStatus.closed
            ecn.closed_at = utcnow()
            audit.log(db, user, "close", "ecn", ecn.id, number=ecn.number)
            if ecn.ecr and all(n.status == ECNStatus.closed for n in ecn.ecr.notices):
                ecn.ecr.status = ECRStatus.closed
                audit.log(db, user, "close", "ecr", ecn.ecr.id, number=ecn.ecr.number)
            notify(
                db,
                [ecn.created_by] + ([ecn.ecr.raised_by] if ecn.ecr else []),
                f"ECN 已結案：{ecn.number} {ecn.title}",
                "所有受影響文件的新版次都已發行。",
                f"/changes/ecn/{ecn.id}",
            )
            from app.services import impact

            groups = [g for g in impact.reissue_groups(db, ecn) if g["ready"]]
            if groups:
                notify(
                    db,
                    [ecn.created_by],
                    f"{ecn.number} 待重發：{len(groups)} 個收件單位拿到舊版",
                    "以下收件單位先前收到的是舊版次，可在 ECN 頁「待重發」開發圖單草稿：\n"
                    + "\n".join(f"- {g['recipient_name']}（{len(g['rows'])} 份）" for g in groups),
                    f"/changes/ecn/{ecn.id}",
                )

"""需求單與訂單共用（P109）：誰看得到、經過紀錄、附件、設定、客戶負責業務。

- 業務只看自己的；「需求單與訂單」可管理的人與設計部（專案與進度可編輯）看全部
- 派工與改交期要「專案與進度」可管理（設計主管）；登錄藍單與回報進度是設計部
"""

import uuid
from datetime import date
from pathlib import Path
from typing import BinaryIO

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import CustomerOwner, Inquiry, Machine, Role, SalesEvent, SalesFile, SalesOrder, SalesRequest, SystemSetting, User
from app.services import audit, permissions
from app.services.work_error import TaskError
from app.storage import get_storage, spool_upload

KEY = "sales"
DEFAULTS = {"kinds": ["外形圖", "配置修改", "規格確認", "報價用圖", "技術資料", "其他"], "confirm_days": 7}
MAX_MB = 50
MAX_FILES = 20


def today() -> date:
    from app.services import reports

    return reports.today()


# ---------------------------------------------------------------- 誰可以做什麼


def is_design(user: User) -> bool:
    """設計部：登錄藍單、回報進度。"""
    return user.role != Role.viewer and permissions.can(user, "projects", "edit") and permissions.can(user, "sales", "edit")


def is_lead(user: User) -> bool:
    """設計主管：派工、修改交期。"""
    return is_design(user) and permissions.can(user, "projects", "manage")


def sees_all(user: User) -> bool:
    return permissions.can(user, "sales", "manage") or (permissions.can(user, "sales") and permissions.can(user, "projects", "edit"))


def sees_inquiry(user: User, q: Inquiry | None) -> bool:
    """和客戶詢價頁相同：工程師看全部，其他人只看自己登記的。"""
    return q is not None and permissions.can(user, "inquiry") and (
        q.created_by_id == user.id or (user.role != Role.viewer and permissions.can(user, "inquiry", "edit")))


def acts_for(user: User, owner_id: int | None) -> bool:
    """業務本人，或業務主管代為處理。"""
    return permissions.can(user, "sales", "edit") and (owner_id == user.id or permissions.can(user, "sales", "manage"))


def leads(db: Session) -> list[User]:
    """設計主管（不含只因為是管理員而有權限的人；一個都沒有時才通知管理員）。"""
    rows = db.scalars(select(User).where(User.is_active.is_(True)).options(selectinload(User.groups))).all()
    return [u for u in rows if u.role != Role.admin and is_lead(u)] or [u for u in rows if u.role == Role.admin]


def sales_people(db: Session) -> list[dict]:
    """可以當負責業務的人；設計部的人排在後面（小公司可能由主管兼任）。"""
    rows = db.scalars(select(User).where(User.is_active.is_(True)).options(selectinload(User.groups)).order_by(User.display_name)).all()
    out = [{"id": u.id, "display_name": u.display_name, "is_sales": not permissions.can(u, "projects", "edit")}
           for u in rows if permissions.can(u, "sales", "edit")]
    return sorted(out, key=lambda x: not x["is_sales"])


def sales_person(db: Session, uid: int | None) -> User | None:
    if uid is None:
        return None
    u = db.get(User, uid)
    if u is None or not u.is_active:
        raise TaskError(404, "找不到這位業務")
    if not permissions.can(u, "sales", "edit"):
        raise TaskError(422, f"{u.display_name} 的職務不能使用「需求單與訂單」，請管理員先調整職務權限")
    return u


# ---------------------------------------------------------------- 經過


def event(db: Session, user: User | None, target: SalesRequest | SalesOrder, action: str, text: str = "", tell: bool = True, **data) -> SalesEvent:
    """記一筆經過，同時寫稽核紀錄與待發的 LINE 通知。user 是 None 代表系統自動判斷；tell=False 只記錄不通知。"""
    kind = "request" if isinstance(target, SalesRequest) else "order"
    e = SalesEvent(action=action, text=text, data=data, user=user, user_id=user.id if user else None)
    target.events.append(e)
    db.flush()
    audit.log(db, user, f"sales_{kind}_{action}", f"sales_{kind}", target.id, number=target.number, text=text, **data)
    if tell:
        from app.services.line import notices

        notices.on_sales_event(db, target, e)
    return e


def event_out(e: SalesEvent) -> dict:
    return {"id": e.id, "action": e.action, "text": e.text, "data": e.data, "by": e.user.display_name if e.user else "系統", "at": e.at}


def person(u: User | None) -> dict | None:
    return {"id": u.id, "display_name": u.display_name} if u else None


# ---------------------------------------------------------------- 附件


def file_out(f: SalesFile, deletable: bool) -> dict:
    from app.services.task_files import INLINE

    return {"id": f.id, "name": f.name, "size": f.size, "inline": f.ctype in INLINE, "image": f.ctype.startswith("image/"), "scan": f.scan,
            "by": f.by.display_name if f.by else "", "at": f.at, "can_delete": deletable}


def add_file(db: Session, user: User, target: SalesRequest | SalesOrder, src: BinaryIO, filename: str, scan: bool = False) -> SalesFile:
    """存附件；呼叫端先檢查權限。"""
    import mimetypes

    from app.services.task_files import clean_name

    if len(target.files) >= MAX_FILES:
        raise TaskError(409, f"最多 {MAX_FILES} 個附件")
    try:
        path, _, size = spool_upload(src, MAX_MB * 1024 * 1024)
    except ValueError as e:
        raise TaskError(413, f"單一附件上限 {MAX_MB} MB") from e
    try:
        if not size:
            raise TaskError(422, "檔案是空的")
        name = clean_name(filename)
        ctype, key = mimetypes.guess_type(name)[0] or "application/octet-stream", _key(target, name)
        get_storage().put(key, Path(path), ctype)
    finally:
        path.unlink(missing_ok=True)
    f = SalesFile(key=key, name=name, ctype=ctype, size=size, by=user, by_id=user.id, scan=scan)
    target.files.append(f)
    db.flush()
    event(db, user, target, "file_add", name)
    return f


def _key(target, name: str) -> str:
    ext = name.rsplit(".", 1)[-1].lower()[:10] if "." in name else "bin"
    kind = "requests" if isinstance(target, SalesRequest) else "orders"
    return f"sales/{kind}/{target.id}/{uuid.uuid4().hex}.{ext if ext.isalnum() else 'bin'}"


def remove_file(db: Session, user: User, target: SalesRequest | SalesOrder, f: SalesFile) -> str:
    """刪除紀錄，回傳儲存位置；呼叫端 commit 之後再刪實體檔案。"""
    key, name = f.key, f.name
    target.files.remove(f)
    event(db, user, target, "file_delete", name)
    return key


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    return {**DEFAULTS, **(row.value if row else {})}


def save_config(db: Session, user: User, kinds: list[str], confirm_days: int) -> dict:
    if user.role != Role.admin:
        raise TaskError(403, "只有管理員可以修改需求單設定")
    kinds = list(dict.fromkeys(k.strip()[:50] for k in kinds if k.strip()))
    if not kinds:
        raise TaskError(422, "至少要有一種需求類型")
    if not 1 <= confirm_days <= 60:
        raise TaskError(422, "自動結案天數要在 1～60 個工作天之間")
    value = {"kinds": kinds, "confirm_days": confirm_days}
    row = db.get(SystemSetting, KEY)
    if row:
        row.value = value
    else:
        db.add(SystemSetting(key=KEY, value=value))
    audit.log(db, user, "sales_settings", "system", None, **value)
    db.flush()
    return value


# ---------------------------------------------------------------- 客戶


def owner_of(db: Session, customer: str) -> User | None:
    """這個客戶由誰負責：先看設定，沒有就看最近一張訂單。"""
    name = (customer or "").strip()
    if not name:
        return None
    x = db.scalar(select(CustomerOwner).where(func.lower(CustomerOwner.customer) == name.lower()))
    if x:
        return x.user if x.user.is_active else None
    o = db.scalar(select(SalesOrder).where(func.lower(SalesOrder.customer) == name.lower(), SalesOrder.sales_id.is_not(None))
                  .order_by(SalesOrder.id.desc()).limit(1))
    return o.sales if o and o.sales and o.sales.is_active else None


def customers(db: Session, user: User) -> list[dict]:
    """輸入客戶名稱時的建議。業務只看得到自己的客戶，其他人的不列出來。"""
    names: dict[str, str] = {}

    def add(rows) -> None:
        for n in rows:
            if n and n.strip():
                names.setdefault(n.strip().lower(), n.strip())

    everything = sees_all(user)
    add(db.scalars(select(CustomerOwner.customer).where(True if everything else CustomerOwner.user_id == user.id)))
    add(db.scalars(select(SalesOrder.customer).where(True if everything else SalesOrder.sales_id == user.id).distinct()))
    add(db.scalars(select(SalesRequest.customer).where(True if everything else SalesRequest.requester_id == user.id).distinct()))
    add(db.scalars(select(Inquiry.customer).where(True if everything else Inquiry.created_by_id == user.id).distinct()))
    if everything:
        add(db.scalars(select(Machine.customer).distinct()))
    owners = {x.customer.lower(): x.user for x in db.scalars(select(CustomerOwner).options(selectinload(CustomerOwner.user)))}
    latest: dict[str, User] = {}
    if everything:
        rows = select(SalesOrder).where(SalesOrder.sales_id.is_not(None)).options(selectinload(SalesOrder.sales))
        for o in db.scalars(rows.order_by(SalesOrder.id)):
            latest[o.customer.lower()] = o.sales
    out = []
    for k in sorted(names):
        u = owners.get(k) or latest.get(k)
        out.append({"customer": names[k], "sales": person(u) if u and u.is_active else None, "assigned": k in owners})
    return out


def set_owners(db: Session, user: User, items: list[dict]) -> None:
    """設定客戶負責業務（逐筆更新；user_id 空白 = 移除）。"""
    if not (user.role == Role.admin or permissions.can(user, "sales", "manage")):
        raise TaskError(403, "只有主管與管理員可以設定客戶負責業務")
    for i in items:
        name = (i.get("customer") or "").strip()[:200]
        if not name:
            raise TaskError(422, "客戶名稱不能空白")
        x = db.scalar(select(CustomerOwner).where(func.lower(CustomerOwner.customer) == name.lower()))
        u = sales_person(db, i.get("user_id"))
        if u is None:
            if x:
                db.delete(x)
        elif x:
            x.user, x.user_id = u, u.id
        else:
            db.add(CustomerOwner(customer=name, user=u, user_id=u.id))
        audit.log(db, user, "customer_owner", "system", None, customer=name, owner=u.display_name if u else "")
        db.flush()


def like(col_list, q: str):
    pattern = "%" + q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    return or_(*[c.ilike(pattern, escape="\\") for c in col_list])

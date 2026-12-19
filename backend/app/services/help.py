# ruff: noqa: E501
"""P69 說明中心：操作教學文章、對應頁面、閱讀紀錄。

- 內建文章來自 app/help_defaults.py；管理員載入後可修改，沒改過的會隨新版更新，改過的標示「有新版預設內容」；
- 一般使用者看已發布、對象符合自己的文章（工程師、唯讀、管理員；屬於任何群組的人也算審核者）；
- 頁首「這頁怎麼用」用最長前綴比對文章的對應頁面路徑。
"""

from __future__ import annotations

import re

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import help_defaults as defaults
from app.models import HelpArticle, HelpImage, HelpRead, Role, User, group_members, utcnow
from app.services import audit

CATEGORIES = defaults.CATEGORIES
AUDIENCES = {"all": "所有人", "engineer": "工程師", "approver": "審核者", "viewer": "唯讀", "admin": "管理員"}
IMAGE_TYPES = ("image/png", "image/jpeg", "image/gif", "image/webp")
MAX_IMAGE = 10 * 1024 * 1024
DEFAULTS = {a["slug"]: a for a in defaults.ARTICLES}


def is_admin(user: User) -> bool:
    return user.role == Role.admin


def _admin(user: User) -> None:
    if not is_admin(user):
        raise HTTPException(403, "只有管理員可以編輯說明文章")


def user_audiences(db: Session, user: User) -> set[str]:
    tags = {"all", user.role.value if hasattr(user.role, "value") else str(user.role)}
    if db.scalar(select(group_members.c.group_id).where(group_members.c.user_id == user.id).limit(1)) is not None:
        tags.add("approver")
    return tags


def _admin_only(a: HelpArticle) -> bool:
    return set(a.audience or ["all"]) == {"admin"}


def _clean_paths(paths: list[str] | None) -> list[str]:
    out = []
    for p in paths or []:
        p = (p or "").strip()
        if not p:
            continue
        if not p.startswith("/"):
            p = "/" + p
        out.append(p[:200])
    return out[:20]


def _default_outdated(a: HelpArticle) -> bool:
    return a.builtin and a.slug in DEFAULTS and a.builtin_rev < defaults.REV


def out(a: HelpArticle, read_ids: set[int] | None = None, body: bool = False, admin: bool = False) -> dict:
    o = {
        "id": a.id, "slug": a.slug, "title": a.title, "category": a.category, "category_label": CATEGORIES.get(a.category, a.category),
        "audience": a.audience or ["all"], "paths": a.paths or [], "sort": a.sort, "published": a.published,
        "builtin": a.builtin, "edited": a.edited, "updated_at": a.updated_at,
        "updated_by": a.updated_by.display_name if a.updated_by else None,
        "read": a.id in read_ids if read_ids is not None else False,
    }
    if admin:
        o["default_newer"] = bool(a.builtin and a.edited and _default_outdated(a))
    if body:
        o["body"] = a.body
    return o


def _read_ids(db: Session, user: User) -> set[int]:
    return set(db.scalars(select(HelpRead.article_id).where(HelpRead.user_id == user.id)).all())


def search(db: Session, user: User, q: str = "", category: str = "", scope: str = "mine") -> dict:
    admin = is_admin(user)
    tags = user_audiences(db, user)
    rows = list(db.scalars(select(HelpArticle).order_by(HelpArticle.sort, HelpArticle.id)).all())
    if not admin:
        rows = [a for a in rows if a.published and not _admin_only(a)]
    if scope == "mine":
        rows = [a for a in rows if a.published and set(a.audience or ["all"]) & tags]
    if category:
        rows = [a for a in rows if a.category == category]
    if q.strip():
        words = [w.lower() for w in q.split() if w]
        rows = [a for a in rows if all(w in (a.title + "\n" + a.body).lower() for w in words)]
    read = _read_ids(db, user)
    return {
        "items": [out(a, read, admin=admin) for a in rows],
        "categories": CATEGORIES, "audiences": AUDIENCES, "has_defaults": bool(db.scalar(select(func.count()).select_from(HelpArticle).where(HelpArticle.builtin.is_(True)))),
    }


def _get_visible(db: Session, user: User, a: HelpArticle | None) -> HelpArticle:
    if not a:
        raise HTTPException(404, "找不到這篇說明")
    admin = is_admin(user)
    if not admin and (not a.published or _admin_only(a)):
        raise HTTPException(404, "找不到這篇說明")
    return a


def read(db: Session, user: User, slug: str) -> dict:
    a = _get_visible(db, user, db.scalar(select(HelpArticle).where(HelpArticle.slug == slug)))
    r = db.scalar(select(HelpRead).where(HelpRead.user_id == user.id, HelpRead.article_id == a.id))
    if r:
        r.read_at = utcnow()
    else:
        db.add(HelpRead(user_id=user.id, article_id=a.id, read_at=utcnow()))
    db.flush()
    return out(a, {a.id}, body=True, admin=is_admin(user))


def for_path(db: Session, user: User, path: str) -> dict | None:
    path = (path or "").split("?")[0].split("#")[0] or "/"
    tags = user_audiences(db, user)
    admin = is_admin(user)
    best: tuple[int, int, HelpArticle] | None = None
    for a in db.scalars(select(HelpArticle).where(HelpArticle.published.is_(True)).order_by(HelpArticle.sort, HelpArticle.id)).all():
        if not admin and not (set(a.audience or ["all"]) & tags):
            continue
        for p in a.paths or []:
            base = p.rstrip("/")
            # "/documents/" 只比對子頁（文件詳細頁），"/documents" 比對本頁
            if p.endswith("/") and len(p) > 1:
                hit = path.startswith(p)
            else:
                hit = path == base or path.startswith(base + "/")
            if hit:
                score = len(p) + (1 if p.endswith("/") else 0)
                if best is None or score > best[0] or (score == best[0] and a.sort < best[1]):
                    best = (score, a.sort, a)
    return out(best[2], _read_ids(db, user), admin=admin) if best else None


# ---------------------------------------------------------------- 管理


_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")


def _apply(a: HelpArticle, data: dict) -> None:
    if "title" in data and data["title"] is not None:
        t = data["title"].strip()
        if not t:
            raise HTTPException(422, "請填寫標題")
        a.title = t[:200]
    if data.get("category") is not None:
        if data["category"] not in CATEGORIES:
            raise HTTPException(422, "分類不正確")
        a.category = data["category"]
    if data.get("audience") is not None:
        aud = [x for x in data["audience"] if x in AUDIENCES]
        if not aud:
            raise HTTPException(422, "請至少選一個對象")
        a.audience = aud
    if data.get("paths") is not None:
        a.paths = _clean_paths(data["paths"])
    if data.get("body") is not None:
        a.body = data["body"][:200000]
    if data.get("sort") is not None:
        a.sort = int(data["sort"])
    if data.get("published") is not None:
        a.published = bool(data["published"])


def create(db: Session, user: User, data: dict) -> HelpArticle:
    _admin(user)
    slug = (data.get("slug") or "").strip().lower()
    if not _SLUG.match(slug):
        raise HTTPException(422, "代號只能用小寫英文、數字與連字號（2～63 字）")
    if db.scalar(select(HelpArticle.id).where(HelpArticle.slug == slug)):
        raise HTTPException(409, "代號已經有人用了")
    a = HelpArticle(slug=slug, title="", category="basics", audience=["all"], paths=[], body="", sort=1000,
                    published=True, builtin=False, updated_by_id=user.id, updated_at=utcnow())
    _apply(a, {"category": "basics", "audience": ["all"], **data})
    if not a.title:
        raise HTTPException(422, "請填寫標題")
    db.add(a)
    db.flush()
    audit.log(db, user, "help_article_create", "help", a.id, slug=slug, title=a.title)
    return a


def get_by_id(db: Session, aid: int) -> HelpArticle:
    a = db.get(HelpArticle, aid)
    if not a:
        raise HTTPException(404, "找不到這篇說明")
    return a


def update(db: Session, user: User, a: HelpArticle, data: dict) -> HelpArticle:
    _admin(user)
    content_changed = any(k in data and data[k] is not None and data[k] != getattr(a, k) for k in ("title", "body", "category", "audience", "paths"))
    _apply(a, data)
    if a.builtin and content_changed:
        a.edited = True
    a.updated_by_id, a.updated_at = user.id, utcnow()
    db.flush()
    audit.log(db, user, "help_article_update", "help", a.id, slug=a.slug, fields=sorted(k for k, v in data.items() if v is not None))
    return a


def delete(db: Session, user: User, a: HelpArticle) -> None:
    _admin(user)
    if a.builtin:
        raise HTTPException(409, "內建文章不能刪除，可以取消發布")
    audit.log(db, user, "help_article_delete", "help", a.id, slug=a.slug, title=a.title)
    db.delete(a)
    db.flush()


def _from_default(a: HelpArticle, d: dict) -> None:
    a.title, a.category, a.audience = d["title"], d["category"], list(d["audience"])
    a.paths, a.body, a.sort = list(d["paths"]), d["body"].strip() + "\n", d["sort"]
    a.builtin, a.edited, a.builtin_rev = True, False, defaults.REV


def load_defaults(db: Session, user: User) -> dict:
    _admin(user)
    have = {a.slug: a for a in db.scalars(select(HelpArticle)).all()}
    added = updated = kept = 0
    for d in defaults.ARTICLES:
        a = have.get(d["slug"])
        if a is None:
            a = HelpArticle(slug=d["slug"], published=True, updated_at=utcnow(), updated_by_id=user.id)
            _from_default(a, d)
            db.add(a)
            added += 1
        elif a.builtin and a.builtin_rev < defaults.REV:
            if a.edited:
                kept += 1  # 管理員改過：不覆蓋，標示有新版預設內容
            else:
                _from_default(a, d)
                a.updated_at, a.updated_by_id = utcnow(), user.id
                updated += 1
    db.flush()
    audit.log(db, user, "help_defaults", "help", None, added=added, updated=updated, kept=kept)
    return {"added": added, "updated": updated, "kept": kept}


def default_for(a: HelpArticle) -> dict | None:
    d = DEFAULTS.get(a.slug) if a.builtin else None
    return {**d, "body": d["body"].strip() + "\n"} if d else None


def reset(db: Session, user: User, a: HelpArticle) -> HelpArticle:
    _admin(user)
    d = DEFAULTS.get(a.slug)
    if not a.builtin or not d:
        raise HTTPException(409, "這篇不是內建文章")
    _from_default(a, d)
    a.updated_at, a.updated_by_id = utcnow(), user.id
    db.flush()
    audit.log(db, user, "help_article_update", "help", a.id, slug=a.slug, fields=["reset"])
    return a


def add_image(db: Session, user: User, name: str, ctype: str, data: bytes) -> HelpImage:
    _admin(user)
    if ctype not in IMAGE_TYPES:
        raise HTTPException(422, "只能上傳圖片（PNG、JPEG、GIF、WebP）")
    if len(data) > MAX_IMAGE:
        raise HTTPException(413, "圖片不能超過 10 MB")
    from app.storage import get_storage

    img = HelpImage(key="", name=(name or "圖片")[-255:], content_type=ctype, size=len(data), created_by_id=user.id, created_at=utcnow())
    db.add(img)
    db.flush()
    img.key = f"help/{img.id}-{img.name[-80:]}"
    get_storage().put_bytes(img.key, data, ctype)
    return img


def image(db: Session, iid: int) -> tuple[HelpImage, bytes]:
    img = db.get(HelpImage, iid)
    if not img:
        raise HTTPException(404, "找不到圖片")
    from app.storage import get_storage

    return img, get_storage().read_bytes(img.key)


def stats(db: Session, user: User) -> dict:
    """教育訓練檢查：每篇讀過人數；每位在職同仁讀過幾篇、該讀（對象符合）未讀幾篇。"""
    _admin(user)
    arts = [a for a in db.scalars(select(HelpArticle).where(HelpArticle.published.is_(True)).order_by(HelpArticle.sort, HelpArticle.id)).all()]
    users = db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.id)).all()
    reads = db.execute(select(HelpRead.user_id, HelpRead.article_id)).all()
    by_user: dict[int, set[int]] = {}
    for uid, aid in reads:
        by_user.setdefault(uid, set()).add(aid)
    group_users = set(db.scalars(select(group_members.c.user_id)).all())
    people = []
    for u in users:
        tags = {"all", u.role.value}
        if u.id in group_users:
            tags.add("approver")
        mine = [a for a in arts if set(a.audience or ["all"]) & tags]
        done = by_user.get(u.id, set())
        people.append({
            "id": u.id, "name": u.display_name, "role": u.role.value, "approver": "approver" in tags,
            "required": len(mine), "read": sum(1 for a in mine if a.id in done),
            "unread": [{"slug": a.slug, "title": a.title} for a in mine if a.id not in done],
        })
    return {
        "articles": [{"id": a.id, "slug": a.slug, "title": a.title, "category_label": CATEGORIES.get(a.category, a.category),
                      "readers": sum(1 for s in by_user.values() if a.id in s)} for a in arts],
        "users": people,
    }

"""把確認過的對應與 PDF 整理結果匯出成檔案，帶到另一台主機（測試機 → 正式機）使用（P108）。

兩台主機的內部編號不同，所以檔案裡用帳號、職務名稱、專案代號與文件編號；匯入時再換成該主機的編號，找不到的列出來請管理員補選。
檔案只有帳號名稱與對應關係，沒有密碼，也沒有工作內容。
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import DocType, Document, Group, LegacyChoice, Project, User, utcnow
from app.services import audit
from app.services.legacy import pdfs, plan
from app.services.legacy.reader import LegacyError

FORMAT = "campower-pdm-legacy-choices"


def dump(db: Session) -> dict:
    out = {"format": FORMAT, "version": 1, "exported_at": utcnow().isoformat(), "user": [], "project": [], "pdf": []}
    for c in db.scalars(select(LegacyChoice).order_by(LegacyChoice.kind, LegacyChoice.id)):
        d = {k: v for k, v in (c.data or {}).items() if k != "kept_user_id"}
        if c.kind == "user":
            u, g = db.get(User, d.pop("user_id", None) or 0), db.get(Group, d.pop("group_id", None) or 0)
            if u is not None and plan.own_account(c.data, u):
                d |= {"action": "create", "username": u.username}
                u = None
            d |= {"pdm_username": u.username if u else "", "job": g.name if g else ""}
        elif c.kind == "project":
            p = db.get(Project, d.pop("project_id", None) or 0)
            d["pdm_code"] = p.code if p else ""
        else:
            x = db.get(Document, d.pop("document_id", None) or 0)
            d |= {"pdm_number": x.doc_number if x else "", "pdm_type": x.doc_type.value if x else ""}
        out[c.kind].append({"legacy_id": c.legacy_id, **d})
    return out


def load(db: Session, user: User, data) -> dict:
    """回傳 {套用的筆數, 找不到對應的說明}。同一筆已經有決定的，以檔案為準。"""
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise LegacyError(422, "這不是「匯出整理結果」產生的檔案")
    have = {(c.kind, c.legacy_id): c for c in db.scalars(select(LegacyChoice))}
    users = {u.username.lower(): u.id for u in db.scalars(select(User))}
    groups = {g.name: g.id for g in db.scalars(select(Group))}
    projects = {p.code.lower(): p.id for p in db.scalars(select(Project))}
    n, missing = {"user": 0, "project": 0, "pdf": 0}, []
    for kind in n:
        rows = data.get(kind)
        for r in rows if isinstance(rows, list) else []:
            lid = r.get("legacy_id") if isinstance(r, dict) else None
            if not isinstance(lid, str) or not 0 < len(lid) <= 100:
                continue
            d = _entry(db, kind, r, users, groups, projects, missing)
            if d is None:
                continue
            c = have.get((kind, lid))
            if c is None:
                db.add(LegacyChoice(kind=kind, legacy_id=lid, data=d, updated_by_id=user.id))
            else:
                keep = {k: v for k, v in (c.data or {}).items() if k == "kept_user_id"}
                c.data, c.updated_by_id = {**d, **keep}, user.id
            n[kind] += 1
    db.flush()
    audit.log(db, user, "legacy_choices_import", "legacy_import", None, users=n["user"], projects=n["project"], pdfs=n["pdf"])
    return {"applied": n, "missing": missing[:200]}


def _str(r: dict, k: str, limit: int = 255) -> str:
    v = r.get(k)
    return v.strip()[:limit] if isinstance(v, str) else ""


def _entry(db: Session, kind: str, r: dict, users: dict, groups: dict, projects: dict, missing: list[str]) -> dict | None:
    act = _str(r, "action", 16)
    if kind == "user":
        if act not in ("link", "create", "skip"):
            return None
        name, job = _str(r, "pdm_username", 64), _str(r, "job", 100)
        d = {
            "action": act,
            "username": _str(r, "username", 64),
            "heir": _str(r, "heir", 100),
            "user_id": users.get(name.lower()),
            "group_id": groups.get(job),
        }
        if act == "link" and d["user_id"] is None:
            missing.append(f"人員：這台主機沒有帳號 {name}，請重新選擇")
        if job and d["group_id"] is None:
            missing.append(f"人員：這台主機沒有職務「{job}」（{name or d['username']}）")
        # 測試機建立、正式機已經有的帳號：直接改成對應現有帳號
        if act == "create" and d["username"].lower() in users:
            d |= {"action": "link", "user_id": users[d["username"].lower()]}
        return d
    if kind == "project":
        if act not in ("create", "merge", "archive"):
            return None
        code = _str(r, "pdm_code", 32)
        d = {"action": act, "code": _str(r, "code", 100), "project_id": projects.get(code.lower())}
        if act == "merge" and d["project_id"] is None:
            missing.append(f"專案：這台主機沒有專案 {code}，請重新選擇")
        return d
    if act not in pdfs.ACTIONS:
        return None
    d = {k: _str(r, k) for k in ("title", "doc_type", "standard_no", "edition", "maker")} | {
        "action": act,
        "obsolete": r.get("obsolete") is True,
        "document_id": None,
    }
    if act in ("revision", "existing"):
        no, dt = _str(r, "pdm_number", 64), _str(r, "pdm_type", 16)
        d["document_id"] = (
            db.scalar(select(Document.id).where(Document.doc_number == no, Document.doc_type == DocType(dt)))
            if no and dt in {t.value for t in DocType}
            else None
        )
        if d["document_id"] is None:
            missing.append(f"PDF：這台主機沒有文件 {no or '（未填）'}，「{d['title']}」請重新選擇")
    return d

"""P51：試作樣機問題追蹤。

每次樣機組裝建立一筆試作（PT-01、PT-02…），凍結當時的整機 BOM；
組裝與試車發現的問題連到 BOM 位置與圖號，分析原因、擬定對策、轉 ECR，到下一台樣機驗證。
"""

from __future__ import annotations

import io
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models import (
    Document,
    PrototypeBuild,
    PrototypeIssue,
    PrototypeIssueComment,
    PrototypeIssuePhoto,
    Role,
    User,
    utcnow,
)
from app.services import audit
from app.services.notify import notify
from app.services.versioning import VersioningError

BUILD_STATUS = {"planning": "準備中", "building": "組裝中", "testing": "試車中", "closed": "已結束"}
CATEGORIES = {
    "interference": "干涉",
    "assembly": "組裝困難",
    "function": "功能不良",
    "strength": "強度／變形",
    "noise": "噪音振動",
    "safety": "安全",
    "appearance": "外觀",
    "other": "其他",
}
SEVERITY = {"A": "A 停機／安全", "B": "B 影響功能", "C": "C 輕微"}
STATUS = {
    "open": "待處理",
    "analyzing": "分析中",
    "countermeasure": "對策中",
    "verifying": "待驗證",
    "closed": "已結案",
    "rejected": "不處理",
}
OPEN = ("open", "analyzing", "countermeasure", "verifying")
CM_TYPES = {"design": "改圖", "process": "改加工／組裝方式", "purchase": "換外購件", "none": "不需對策"}
MAX_PHOTOS = 10


def fail(status: int, msg: str):
    raise VersioningError(status, msg)


def today() -> date:
    from app.services import reports

    return reports.today()


def _check_editor(user: User) -> None:
    if user.role not in (Role.admin, Role.engineer):
        fail(403, "只有工程師與管理員可以處理試作問題")


def _user(u: User | None) -> dict | None:
    return {"id": u.id, "username": u.username, "display_name": u.display_name} if u else None


def _doc(d: Document | None) -> dict | None:
    return {"id": d.id, "full_number": d.full_number, "doc_number": d.doc_number, "title": d.title} if d else None


def _date(v) -> date | None:
    if v in (None, ""):
        return None
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        fail(422, f"日期格式不正確：{v}")


# ---------------------------------------------------------------- 試作與凍結 BOM


def _flatten(lines: list[dict]) -> list[dict]:
    out = []
    for n in lines:
        out.append({
            "path": n["path"],
            "level": n["level"],
            "kind": n["kind"],
            "number": n["number"] or "",
            "name": n["name"] or "",
            "revision": n.get("revision") or "",
            "quantity": n["quantity"],
            "total_quantity": n["total_quantity"],
            "document_id": n["document"]["id"] if n.get("document") else None,
            "part_id": n["part"]["id"] if n.get("part") else None,
        })
        out += _flatten(n["children"])
    return out


def freeze(db: Session, b: PrototypeBuild) -> None:
    """展開整機 BOM 並凍結在試作上。"""
    from app.services import bom

    doc = b.top_document
    if doc is None or doc.latest_version is None:
        b.bom_snapshot, b.bom_label, b.bom_frozen_at = [], "", None
        return
    tree = bom.expand(db, doc)
    b.bom_snapshot = _flatten(tree["lines"])
    b.bom_label = f"{tree['number']}（{tree['version_label']} 版）"
    b.bom_frozen_at = utcnow()


def _clean_build(db: Session, data: dict, b: PrototypeBuild | None = None) -> dict:
    d = dict(data)
    if "code" in d:
        d["code"] = (d["code"] or "").strip().upper()
        if not d["code"]:
            fail(422, "請填寫試作代號（例如 PT-01）")
        dup = db.scalar(select(PrototypeBuild).where(PrototypeBuild.code == d["code"]))
        if dup is not None and (b is None or dup.id != b.id):
            fail(409, f"試作代號 {d['code']} 已存在")
    if "status" in d and d["status"] not in BUILD_STATUS:
        fail(422, "試作狀態不正確")
    if d.get("top_document_id") and not db.get(Document, d["top_document_id"]):
        fail(404, "找不到整機組立圖號")
    for k in ("start_date", "finish_date"):
        if k in d:
            d[k] = _date(d[k])
    return d


BUILD_FIELDS = ("code", "name", "project_id", "top_document_id", "machine_id", "status", "start_date", "finish_date", "note")


def create_build(db: Session, user: User, data: dict) -> PrototypeBuild:
    _check_editor(user)
    if not data.get("code"):
        fail(422, "請填寫試作代號（例如 PT-01）")
    d = _clean_build(db, data)
    b = PrototypeBuild(**{k: d.get(k) for k in BUILD_FIELDS if d.get(k) is not None}, created_by=user)
    b.status = b.status or "planning"
    if b.top_document_id and not b.project_id:
        b.project_id = db.get(Document, b.top_document_id).project_id
    prev = None
    if b.top_document_id:
        prev = db.scalar(select(PrototypeBuild).where(PrototypeBuild.top_document_id == b.top_document_id)
                         .order_by(PrototypeBuild.seq.desc(), PrototypeBuild.id.desc()))
    b.seq = (prev.seq + 1) if prev else 1
    db.add(b)
    db.flush()
    freeze(db, b)
    carried = 0
    if data.get("carry_over") and b.top_document_id:
        rows = db.scalars(select(PrototypeIssue).join(PrototypeBuild, PrototypeIssue.build_id == PrototypeBuild.id)
                          .where(PrototypeBuild.top_document_id == b.top_document_id, PrototypeBuild.id != b.id,
                                 PrototypeIssue.status.in_(("countermeasure", "verifying")))).all()
        for i in rows:
            if i.verify_build_id and i.verify_build and i.verify_build.status != "closed":
                continue
            i.verify_build_id = b.id
            _log(db, i, user, "status", f"排到 {b.code} 驗證")
            carried += 1
    db.flush()
    audit.log(db, user, "prototype_build_create", "prototype_build", b.id, code=b.code, carried=carried)
    return b


def update_build(db: Session, user: User, b: PrototypeBuild, data: dict) -> PrototypeBuild:
    _check_editor(user)
    d = _clean_build(db, data, b)
    changed = []
    for k in BUILD_FIELDS:
        if k in d and getattr(b, k) != d[k]:
            setattr(b, k, d[k])
            changed.append(k)
    if "top_document_id" in changed:
        freeze(db, b)
    db.flush()
    if changed:
        audit.log(db, user, "prototype_build_update", "prototype_build", b.id, code=b.code, fields=changed)
    return b


def refreeze(db: Session, user: User, b: PrototypeBuild) -> PrototypeBuild:
    _check_editor(user)
    if b.status == "closed":
        fail(409, "已結束的試作不能重新凍結 BOM")
    freeze(db, b)
    db.flush()
    audit.log(db, user, "prototype_build_freeze", "prototype_build", b.id, code=b.code, bom=b.bom_label)
    return b


def delete_build(db: Session, user: User, b: PrototypeBuild) -> None:
    _check_editor(user)
    if b.issues:
        fail(409, "這次試作已有問題紀錄，不能刪除（可改成「已結束」）")
    audit.log(db, user, "prototype_build_delete", "prototype_build", b.id, code=b.code)
    db.delete(b)
    db.flush()


def _counts(issues: list[PrototypeIssue]) -> dict:
    total = len(issues)
    closed = sum(1 for i in issues if i.status in ("closed", "rejected"))
    open_sev = Counter(i.severity for i in issues if i.status in OPEN)
    return {
        "total": total,
        "open": total - closed,
        "closed": closed,
        "closed_rate": round(closed / total * 100) if total else None,
        "open_by_severity": {s: open_sev.get(s, 0) for s in SEVERITY},
    }


def _current_bom_diff(db: Session, b: PrototypeBuild) -> int | None:
    """凍結 BOM 與目前 BOM 不同的列數（圖號、版次、數量）。"""
    from app.services import bom

    doc = b.top_document
    if doc is None or doc.latest_version is None or not b.bom_snapshot:
        return None
    now = {(r["path"], r["number"], r["revision"], r["quantity"]) for r in _flatten(bom.expand(db, doc)["lines"])}
    then = {(r["path"], r["number"], r["revision"], r["quantity"]) for r in b.bom_snapshot}
    return len(now ^ then)


def build_out(db: Session, b: PrototypeBuild, detail: bool = False) -> dict:
    o = {
        "id": b.id,
        "code": b.code,
        "name": b.name,
        "seq": b.seq,
        "status": b.status,
        "status_label": BUILD_STATUS.get(b.status, b.status),
        "project": {"id": b.project.id, "name": b.project.name} if b.project else None,
        "top_document": _doc(b.top_document),
        "machine": {"id": b.machine.id, "serial": b.machine.serial} if b.machine else None,
        "start_date": b.start_date.isoformat() if b.start_date else None,
        "finish_date": b.finish_date.isoformat() if b.finish_date else None,
        "note": b.note,
        "bom_label": b.bom_label,
        "bom_frozen_at": b.bom_frozen_at.isoformat() if b.bom_frozen_at else None,
        "created_by": _user(b.created_by),
        "counts": _counts(b.issues),
        "to_verify": db.scalar(select(func.count()).select_from(PrototypeIssue).where(
            PrototypeIssue.verify_build_id == b.id, PrototypeIssue.status.in_(("countermeasure", "verifying")))) or 0,
    }
    if detail:
        per_path = Counter(i.bom_path for i in b.issues if i.bom_path)
        open_path = Counter(i.bom_path for i in b.issues if i.bom_path and i.status in OPEN)
        o["bom"] = [{**r, "issues": per_path.get(r["path"], 0), "open_issues": open_path.get(r["path"], 0)} for r in b.bom_snapshot or []]
        o["bom_changed"] = _current_bom_diff(db, b)
    return o


def list_builds(db: Session, project_id: int | None = None, status: str | None = None) -> list[dict]:
    q = select(PrototypeBuild).order_by(PrototypeBuild.created_at.desc(), PrototypeBuild.id.desc())
    if project_id:
        q = q.where(PrototypeBuild.project_id == project_id)
    if status:
        q = q.where(PrototypeBuild.status == status)
    return [build_out(db, b) for b in db.scalars(q).all()]


# ---------------------------------------------------------------- 問題


def _log(db: Session, i: PrototypeIssue, user: User | None, kind: str, body: str) -> None:
    i.comments.append(PrototypeIssueComment(kind=kind, body=body, user_id=user.id if user else None))


def _next_number(db: Session) -> str:
    year = today().year
    prefix = f"PI-{year}-"
    last = db.scalar(select(func.max(PrototypeIssue.number)).where(PrototypeIssue.number.like(prefix + "%")))
    n = int(last.rsplit("-", 1)[1]) + 1 if last else 1
    return f"{prefix}{n:04d}"


def _locate(db: Session, b: PrototypeBuild, d: dict) -> None:
    """依 BOM 位置帶入圖號與版次；沒有位置時用直接選的圖號。"""
    path = (d.get("bom_path") or "").strip()
    d["bom_path"] = path
    if path:
        row = next((r for r in b.bom_snapshot or [] if r["path"] == path), None)
        if row is None:
            fail(422, f"凍結的 BOM 沒有位置 {path}")
        if row["document_id"]:
            d["document_id"] = row["document_id"]
            d["document_version_label"] = row["revision"] or ""
        elif not d.get("document_id"):
            d["document_id"] = None
            d["document_version_label"] = ""
        return
    if d.get("document_id"):
        doc = db.get(Document, d["document_id"]) or fail(404, "找不到圖號")
        d["document_version_label"] = doc.revision
    else:
        d["document_id"], d["document_version_label"] = None, ""


ISSUE_FIELDS = ("title", "description", "category", "severity", "bom_path", "document_id", "document_version_label",
                "assignee_id", "due_date", "root_cause", "countermeasure", "countermeasure_type", "verify_build_id")


def _clean_issue(db: Session, d: dict) -> dict:
    d = dict(d)
    if "title" in d:
        d["title"] = (d["title"] or "").strip()
        if not d["title"]:
            fail(422, "請填寫問題標題")
    if "category" in d and d["category"] not in CATEGORIES:
        fail(422, "問題分類不正確")
    if "severity" in d and d["severity"] not in SEVERITY:
        fail(422, "嚴重度要是 A、B 或 C")
    if d.get("countermeasure_type") not in (None, "", *CM_TYPES):
        fail(422, "對策類型不正確")
    if d.get("assignee_id"):
        u = db.get(User, d["assignee_id"])
        if u is None or not u.is_active:
            fail(404, "找不到負責人")
    if d.get("verify_build_id") and not db.get(PrototypeBuild, d["verify_build_id"]):
        fail(404, "找不到驗證的試作")
    if "due_date" in d:
        d["due_date"] = _date(d["due_date"])
    return d


def _assign_notify(db: Session, i: PrototypeIssue, user: User) -> None:
    if i.assignee and i.assignee.id != user.id:
        notify(db, [i.assignee], f"試作問題指派給你：{i.number} {i.title}",
               f"{i.build.code}・{SEVERITY[i.severity]}・{CATEGORIES[i.category]}" + (f"，期限 {i.due_date}" if i.due_date else ""),
               f"/prototypes/{i.build_id}?issue={i.id}")


def create_issue(db: Session, user: User, b: PrototypeBuild, data: dict) -> PrototypeIssue:
    _check_editor(user)
    if b.status == "closed":
        fail(409, "這次試作已結束，不能再新增問題")
    d = _clean_issue(db, {"category": "other", "severity": "B", **data})
    if not d.get("title"):
        fail(422, "請填寫問題標題")
    _locate(db, b, d)
    i = PrototypeIssue(build=b, created_by=user, **{k: d.get(k) for k in ISSUE_FIELDS if d.get(k) is not None})
    i.number = _next_number(db)
    db.add(i)
    db.flush()
    _log(db, i, user, "status", "建立問題")
    audit.log(db, user, "prototype_issue_create", "prototype_issue", i.id, number=i.number, build=b.code, severity=i.severity)
    _assign_notify(db, i, user)
    db.flush()
    return i


def update_issue(db: Session, user: User, i: PrototypeIssue, data: dict) -> PrototypeIssue:
    _check_editor(user)
    d = _clean_issue(db, data)
    if "bom_path" in d or "document_id" in d:
        d.setdefault("bom_path", i.bom_path if "document_id" not in d else "")
        _locate(db, i.build, d)
    old_assignee = i.assignee_id
    changed = []
    for k in ISSUE_FIELDS:
        if k in d and getattr(i, k) != d[k]:
            setattr(i, k, d[k])
            changed.append(k)
    db.flush()
    if changed:
        audit.log(db, user, "prototype_issue_update", "prototype_issue", i.id, number=i.number, fields=changed)
    if "assignee_id" in changed and i.assignee_id and i.assignee_id != old_assignee:
        db.refresh(i, ["assignee"])
        _log(db, i, user, "status", f"指派給 {i.assignee.display_name}")
        _assign_notify(db, i, user)
        db.flush()
    return i


def set_status(db: Session, user: User, i: PrototypeIssue, status: str, reason: str = "") -> PrototypeIssue:
    _check_editor(user)
    if status not in STATUS:
        fail(422, "狀態不正確")
    if status == i.status:
        return i
    reason = (reason or "").strip()
    if status == "verifying" and not (i.countermeasure.strip() and i.countermeasure_type):
        fail(422, "請先填寫對策內容與對策類型，再送去驗證")
    if status == "closed" and i.verify_result != "ok" and i.countermeasure_type != "none":
        fail(422, "要在樣機上驗證 OK 才能結案（或對策類型是「不需對策」）")
    if status == "rejected":
        if not reason:
            fail(422, "請填寫不處理的原因")
        i.reject_reason = reason
    old = i.status
    i.status = status
    i.closed_at = utcnow() if status in ("closed", "rejected") else None
    _log(db, i, user, "status", f"{STATUS[old]} → {STATUS[status]}" + (f"：{reason}" if reason else ""))
    db.flush()
    audit.log(db, user, "prototype_issue_status", "prototype_issue", i.id, number=i.number, status=status, reason=reason)
    if i.created_by_id != user.id or (i.assignee_id and i.assignee_id != user.id):
        notify(db, [i.created_by, i.assignee], f"試作問題 {STATUS[status]}：{i.number} {i.title}",
               f"{user.display_name}：{STATUS[old]} → {STATUS[status]}" + (f"（{reason}）" if reason else ""),
               f"/prototypes/{i.build_id}?issue={i.id}", exclude=user)
    return i


def verify(db: Session, user: User, i: PrototypeIssue, result: str, note: str = "", build_id: int | None = None) -> PrototypeIssue:
    _check_editor(user)
    if result not in ("ok", "ng"):
        fail(422, "驗證結果要是 ok 或 ng")
    if i.status not in ("verifying", "countermeasure"):
        fail(409, "只有對策中或待驗證的問題可以填驗證結果")
    if result == "ok" and not i.countermeasure.strip():
        fail(422, "沒有對策內容，不能驗證 OK")
    if build_id:
        i.verify_build_id = (db.get(PrototypeBuild, build_id) or fail(404, "找不到驗證的試作")).id
    vb = db.get(PrototypeBuild, i.verify_build_id) if i.verify_build_id else None
    i.verify_result, i.verify_note = result, (note or "").strip()
    i.verified_by_id, i.verified_at = user.id, utcnow()
    where = f"在 {vb.code} " if vb else ""
    if result == "ok":
        i.status, i.closed_at = "closed", utcnow()
        _log(db, i, user, "verify", f"{where}驗證 OK，結案" + (f"：{i.verify_note}" if i.verify_note else ""))
    else:
        i.status, i.closed_at = "countermeasure", None
        _log(db, i, user, "verify", f"{where}驗證 NG，退回對策中" + (f"：{i.verify_note}" if i.verify_note else ""))
    db.flush()
    audit.log(db, user, "prototype_issue_verify", "prototype_issue", i.id, number=i.number, result=result,
              build=vb.code if vb else None)
    notify(db, [i.created_by, i.assignee], f"試作問題驗證 {'OK' if result == 'ok' else 'NG'}：{i.number} {i.title}",
           i.verify_note or "", f"/prototypes/{i.build_id}?issue={i.id}", exclude=user)
    return i


def convert_to_ecr(db: Session, user: User, i: PrototypeIssue):
    from app.services import changes

    _check_editor(user)
    if i.ecr_id:
        fail(409, f"這個問題已轉成 {i.ecr.number}")
    if i.status not in OPEN:
        fail(409, "已結案或不處理的問題不能轉 ECR")
    if not i.document_id:
        fail(422, "請先指定問題的圖號（BOM 位置或直接選圖號），才能轉 ECR")
    doc = i.document
    reason = (
        f"試作問題 {i.number}（{i.build.code}，{CATEGORIES[i.category]}，{SEVERITY[i.severity]}）\n"
        f"位置：{(i.bom_path + ' ') if i.bom_path else ''}{doc.full_number} {doc.title}（{i.document_version_label or doc.revision} 版）\n\n"
        f"{i.description}"
        + (f"\n\n原因：{i.root_cause}" if i.root_cause else "")
        + (f"\n對策：{i.countermeasure}" if i.countermeasure else "")
    )
    ecr = changes.create_ecr(db, user, title=f"試作問題 {i.number}：{i.title}"[:255], reason=reason,
                             priority="high" if i.severity == "A" else "normal",
                             project_id=i.build.project_id or doc.project_id, document_ids=[doc.id])
    i.ecr = ecr
    if i.status in ("open", "analyzing"):
        i.status = "countermeasure"
    if not i.countermeasure_type:
        i.countermeasure_type = "design"
    _log(db, i, user, "ecr", f"轉成 {ecr.number}")
    db.flush()
    audit.log(db, user, "prototype_issue_ecr", "prototype_issue", i.id, number=i.number, ecr=ecr.number)
    return ecr


def add_comment(db: Session, user: User, i: PrototypeIssue, body: str) -> PrototypeIssue:
    if user.role == Role.viewer:
        fail(403, "檢視者不能留言")
    body = (body or "").strip()
    if not body:
        fail(422, "請填寫內容")
    _log(db, i, user, "comment", body)
    db.flush()
    notify(db, [i.created_by, i.assignee], f"試作問題有新留言：{i.number} {i.title}", f"{user.display_name}：{body[:200]}",
           f"/prototypes/{i.build_id}?issue={i.id}", exclude=user)
    return i


def add_photos(db: Session, user: User, i: PrototypeIssue, files: list[bytes]) -> PrototypeIssue:
    from app.services.field_reports import process_photo
    from app.storage import get_storage

    _check_editor(user)
    if not files:
        fail(422, "請選擇照片")
    if len(i.photos) + len(files) > MAX_PHOTOS:
        fail(422, f"每個問題最多 {MAX_PHOTOS} 張照片")
    processed = [process_photo(f) for f in files]
    st = get_storage()
    for data, w, h in processed:
        p = PrototypeIssuePhoto(issue=i, storage_key="", width=w, height=h, size=len(data), uploaded_by_id=user.id)
        db.add(p)
        db.flush()
        p.storage_key = f"prototype-issues/{i.id}/{p.id}.jpg"
        st.put_bytes(p.storage_key, data, "image/jpeg")
    db.flush()
    audit.log(db, user, "prototype_issue_photo", "prototype_issue", i.id, number=i.number, added=len(files))
    return i


def delete_photo(db: Session, user: User, i: PrototypeIssue, photo_id: int) -> None:
    _check_editor(user)
    p = next((x for x in i.photos if x.id == photo_id), None) or fail(404, "找不到這張照片")
    i.photos.remove(p)  # 儲存區沒有刪除介面，檔案留著（與其他附件一致）
    db.flush()
    audit.log(db, user, "prototype_issue_photo", "prototype_issue", i.id, number=i.number, removed=photo_id)


def issue_out(i: PrototypeIssue, detail: bool = False) -> dict:
    d = i.document
    overdue = bool(i.due_date and i.status in OPEN and i.due_date < today())
    o = {
        "id": i.id,
        "number": i.number,
        "build": {"id": i.build.id, "code": i.build.code},
        "title": i.title,
        "category": i.category,
        "category_label": CATEGORIES.get(i.category, i.category),
        "severity": i.severity,
        "status": i.status,
        "status_label": STATUS.get(i.status, i.status),
        "bom_path": i.bom_path,
        "document": _doc(d),
        "document_version_label": i.document_version_label,
        "assignee": _user(i.assignee),
        "due_date": i.due_date.isoformat() if i.due_date else None,
        "overdue": overdue,
        "countermeasure_type": i.countermeasure_type,
        "ecr": {"id": i.ecr.id, "number": i.ecr.number, "status": i.ecr.status.value} if i.ecr else None,
        "verify_build": {"id": i.verify_build.id, "code": i.verify_build.code} if i.verify_build else None,
        "verify_result": i.verify_result,
        "photo_count": len(i.photos),
        "created_by": _user(i.created_by),
        "created_at": i.created_at.isoformat(),
        "closed_at": i.closed_at.isoformat() if i.closed_at else None,
    }
    if detail:
        o.update({
            "description": i.description,
            "root_cause": i.root_cause,
            "countermeasure": i.countermeasure,
            "reject_reason": i.reject_reason,
            "verify_note": i.verify_note,
            "verified_by": _user(i.verified_by),
            "verified_at": i.verified_at.isoformat() if i.verified_at else None,
            "photos": [{"id": p.id, "width": p.width, "height": p.height, "size": p.size} for p in i.photos],
            "comments": [
                {"id": c.id, "kind": c.kind, "body": c.body, "user": _user(c.user), "created_at": c.created_at.isoformat()}
                for c in i.comments
            ],
        })
    return o


def search(
    db: Session,
    build_id: int | None = None,
    status: str | None = None,
    severity: str | None = None,
    category: str | None = None,
    assignee_id: int | None = None,
    document_id: int | None = None,
    verify_build_id: int | None = None,
    project_id: int | None = None,
    q: str | None = None,
) -> list[PrototypeIssue]:
    stmt = select(PrototypeIssue).join(PrototypeBuild, PrototypeIssue.build_id == PrototypeBuild.id)
    if build_id:
        stmt = stmt.where(PrototypeIssue.build_id == build_id)
    if status == "active":
        stmt = stmt.where(PrototypeIssue.status.in_(OPEN))
    elif status:
        stmt = stmt.where(PrototypeIssue.status == status)
    if severity:
        stmt = stmt.where(PrototypeIssue.severity == severity)
    if category:
        stmt = stmt.where(PrototypeIssue.category == category)
    if assignee_id:
        stmt = stmt.where(PrototypeIssue.assignee_id == assignee_id)
    if document_id:
        stmt = stmt.where(PrototypeIssue.document_id == document_id)
    if verify_build_id:
        stmt = stmt.where(PrototypeIssue.verify_build_id == verify_build_id)
    if project_id:
        stmt = stmt.where(PrototypeBuild.project_id == project_id)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(PrototypeIssue.title.ilike(like), PrototypeIssue.number.ilike(like), PrototypeIssue.description.ilike(like)))
    return list(db.scalars(stmt.order_by(PrototypeIssue.id.desc())).all())


def doc_issues(db: Session, doc: Document) -> list[dict]:
    """文件頁：這個圖號與它在各次試作 BOM 下的子件的問題。"""
    out: dict[int, dict] = {}
    for i in db.scalars(select(PrototypeIssue).where(PrototypeIssue.document_id == doc.id)).all():
        out[i.id] = {**issue_out(i), "via": ""}
    builds = db.scalars(select(PrototypeBuild)).all()
    for b in builds:
        paths = [r["path"] for r in b.bom_snapshot or [] if r["document_id"] == doc.id]
        if not paths:
            continue
        for i in b.issues:
            if i.id in out or not i.bom_path:
                continue
            if any(i.bom_path.startswith(p + ".") for p in paths):
                out[i.id] = {**issue_out(i), "via": "子件"}
    return sorted(out.values(), key=lambda x: -x["id"])


def ecr_sources(db: Session, ecr_id: int) -> list[dict]:
    rows = db.scalars(select(PrototypeIssue).where(PrototypeIssue.ecr_id == ecr_id)).all()
    return [{"id": i.id, "number": i.number, "title": i.title, "build_id": i.build_id, "build_code": i.build.code,
             "status": i.status, "status_label": STATUS[i.status]} for i in rows]


# ---------------------------------------------------------------- 提醒


def send_reminders(db: Session, now: date | None = None) -> dict:
    now = now or today()
    limit = now + timedelta(days=1)
    rows = db.scalars(select(PrototypeIssue).where(
        PrototypeIssue.status.in_(OPEN), PrototypeIssue.due_date.is_not(None), PrototypeIssue.due_date <= limit,
        PrototypeIssue.assignee_id.is_not(None))).all()
    due = overdue = 0
    for i in rows:
        if i.reminded_on == now:
            continue
        late = (now - i.due_date).days
        if late > 0:
            overdue += 1
            title = f"試作問題逾期 {late} 天：{i.number} {i.title}"
        else:
            due += 1
            title = f"試作問題{'今天' if late == 0 else '明天'}到期：{i.number} {i.title}"
        notify(db, [i.assignee], title, f"{i.build.code}・{SEVERITY[i.severity]}・{STATUS[i.status]}（期限 {i.due_date}）",
               f"/prototypes/{i.build_id}?issue={i.id}")
        i.reminded_on = now
    db.flush()
    return {"proto_due": due, "proto_overdue": overdue}


# ---------------------------------------------------------------- 統計與匯出


def _local_day(dt: datetime) -> date:
    from app.services import reports

    return reports.local(dt).date()


def stats(db: Session, project_id: int | None = None, top_document_id: int | None = None) -> dict:
    q = select(PrototypeBuild).order_by(PrototypeBuild.seq, PrototypeBuild.id)
    if project_id:
        q = q.where(PrototypeBuild.project_id == project_id)
    if top_document_id:
        q = q.where(PrototypeBuild.top_document_id == top_document_id)
    builds = db.scalars(q).all()
    issues = [i for b in builds for i in b.issues]
    total = len(issues)
    closed = [i for i in issues if i.status in ("closed", "rejected")]
    days = [(i.closed_at - i.created_at).total_seconds() / 86400 for i in closed if i.closed_at]
    # 收斂曲線：依日期累計發現與結案
    found = Counter(_local_day(i.created_at) for i in issues)
    done = Counter(_local_day(i.closed_at) for i in closed if i.closed_at)
    curve = []
    cf = cc = 0
    for day in sorted(set(found) | set(done)):
        cf += found.get(day, 0)
        cc += done.get(day, 0)
        curve.append({"date": day.isoformat(), "found": cf, "closed": cc, "open": cf - cc})
    parts: dict[str, dict] = {}
    for i in issues:
        if not i.document:
            continue
        p = parts.setdefault(i.document.full_number, {"number": i.document.full_number, "title": i.document.title,
                                                      "document_id": i.document_id, "count": 0, "open": 0})
        p["count"] += 1
        p["open"] += 1 if i.status in OPEN else 0
    owners: dict[str, Counter] = defaultdict(Counter)
    for i in issues:
        if i.status in OPEN:
            key = i.assignee.display_name if i.assignee else "（未指派）"
            owners[key]["open"] += 1
            owners[key]["overdue"] += 1 if i.due_date and i.due_date < today() else 0
    return {
        "total": total,
        "open": total - len(closed),
        "closed_rate": round(len(closed) / total * 100) if total else None,
        "avg_days": round(sum(days) / len(days), 1) if days else None,
        "builds": [
            {"id": b.id, "code": b.code, "total": len(b.issues),
             "by_severity": {s: sum(1 for i in b.issues if i.severity == s) for s in SEVERITY},
             "by_category": {c: n for c, n in Counter(i.category for i in b.issues).items()},
             "open": sum(1 for i in b.issues if i.status in OPEN)}
            for b in builds
        ],
        "by_category": [{"category": c, "label": CATEGORIES[c], "count": n} for c, n in Counter(i.category for i in issues).most_common()],
        "curve": curve,
        "top_parts": sorted(parts.values(), key=lambda r: (-r["count"], r["number"]))[:10],
        "owners": sorted(({"name": k, **v} for k, v in owners.items()), key=lambda r: (-r["open"], r["name"])),
    }


def export(db: Session, issues: list[PrototypeIssue], project_id: int | None = None) -> bytes:
    from openpyxl import Workbook

    from app.services.ecn_effectivity import _sheet

    wb = Workbook()
    _sheet(wb, "試作問題", ["編號", "試作", "標題", "分類", "嚴重度", "狀態", "BOM 位置", "圖號", "版次", "負責人", "期限",
                        "原因", "對策類型", "對策", "ECR", "驗證試作", "驗證結果", "照片數", "建立", "結案"],
           [[i.number, i.build.code, i.title, CATEGORIES[i.category], i.severity, STATUS[i.status], i.bom_path,
             i.document.full_number if i.document else "", i.document_version_label,
             i.assignee.display_name if i.assignee else "", i.due_date.isoformat() if i.due_date else "",
             i.root_cause, CM_TYPES.get(i.countermeasure_type, ""), i.countermeasure, i.ecr.number if i.ecr else "",
             i.verify_build.code if i.verify_build else "", {"ok": "OK", "ng": "NG"}.get(i.verify_result, ""),
             len(i.photos), i.created_at.strftime("%Y-%m-%d"), i.closed_at.strftime("%Y-%m-%d") if i.closed_at else ""]
            for i in issues],
           [13, 9, 36, 10, 7, 8, 10, 16, 6, 10, 11, 30, 12, 30, 11, 9, 8, 7, 11, 11], first=True)
    s = stats(db, project_id)
    _sheet(wb, "各次試作", ["試作", "問題數", "A", "B", "C", "未結"],
           [[b["code"], b["total"], b["by_severity"]["A"], b["by_severity"]["B"], b["by_severity"]["C"], b["open"]] for b in s["builds"]],
           [10, 8, 6, 6, 6, 6])
    _sheet(wb, "收斂", ["日期", "累計發現", "累計結案", "未結"],
           [[c["date"], c["found"], c["closed"], c["open"]] for c in s["curve"]], [12, 10, 10, 8])
    _sheet(wb, "問題最多的零件", ["圖號", "名稱", "問題數", "未結"],
           [[p["number"], p["title"], p["count"], p["open"]] for p in s["top_parts"]], [18, 24, 8, 6])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

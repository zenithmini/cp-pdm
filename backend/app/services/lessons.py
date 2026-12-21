"""設計經驗庫與送審檢查表（P32）。

- 設計經驗：發生了什麼、原因、下次怎麼做，可從現場回報、ECR、廠商送審 B／C 一鍵轉入
- 適用範圍：文件類型、類別（含下層類別）、專案，或直接關聯的文件；
  沒有設定任何範圍的經驗只對關聯的文件提示，避免每次送審都跳出
- 檢查表：依類型、類別、專案適用，送審時逐項勾選
- 送審時必勾：檢查表所有項目＋嚴重度達門檻的經驗；設定為只提示時不擋送出。勾選結果存在審核單上
"""

import io

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    Category,
    ChangeRequest,
    Checklist,
    ChecklistItem,
    DocType,
    Document,
    FieldReport,
    Lesson,
    Project,
    Role,
    Submittal,
    SystemSetting,
    User,
    lesson_documents,
    utcnow,
)
from app.services import audit
from app.services.versioning import VersioningError

KEY = "lessons"
DEFAULTS = {"enabled": True, "enforce": True, "lesson_min_severity": "important", "self_check": True}
# 檢查表項目的出現條件（P39 逐份自檢用）
CONDITIONS = {"": "一律", "heat_treatment": "料號有熱處理", "surface_treatment": "料號有表面處理", "material": "料號有材質",
              "assembly": "文件有 BOM（組立）", "titleblock_issue": "圖框檢查有錯誤或警告"}
SEVERITY = {"info": "參考", "important": "重要", "critical": "必看"}
RANK = {"info": 0, "important": 1, "critical": 2}
SOURCES = {"manual": "手動", "field_report": "現場回報", "ecr": "ECR", "submittal": "廠商送審", "design_review": "設計審查", "inspection": "首件檢驗", "fmea_row": "DFMEA", "quality_issue": "品質異常"}
DOC_TYPES = {t.value for t in DocType}
MAX_TAGS = 10


def fail(status: int, message: str):
    raise VersioningError(status, message)


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = dict(row.value) if row else {}
    sev = v.get("lesson_min_severity", DEFAULTS["lesson_min_severity"])
    return {
        "enabled": bool(v.get("enabled", DEFAULTS["enabled"])),
        "enforce": bool(v.get("enforce", DEFAULTS["enforce"])),
        "lesson_min_severity": sev if sev in RANK else DEFAULTS["lesson_min_severity"],
        "self_check": bool(v.get("self_check", DEFAULTS["self_check"])),
    }


def save_config(db: Session, value: dict, user: User) -> dict:
    value = value or {}
    sev = value.get("lesson_min_severity", DEFAULTS["lesson_min_severity"])
    if sev not in RANK:
        fail(422, "嚴重度門檻只能是 info、important、critical")
    cfg = {"enabled": bool(value.get("enabled", True)), "enforce": bool(value.get("enforce", True)), "lesson_min_severity": sev,
           "self_check": bool(value.get("self_check", True))}
    row = db.get(SystemSetting, KEY)
    if row:
        row.value = cfg
    else:
        db.add(SystemSetting(key=KEY, value=cfg))
    audit.log(db, user, "lesson_settings", "system", None, **cfg)
    db.flush()
    return cfg


# ---------------------------------------------------------------- 共用


def _scope(db: Session, obj, data: dict) -> None:
    if "doc_types" in data:
        types = [t for t in dict.fromkeys(data.get("doc_types") or []) if t]
        bad = [t for t in types if t not in DOC_TYPES]
        if bad:
            fail(422, f"不認得的文件類型：{', '.join(bad)}")
        obj.doc_types = types
    if "category_id" in data:
        cid = data.get("category_id")
        if cid and not db.get(Category, cid):
            fail(404, "找不到類別")
        obj.category_id = cid or None
    if "project_id" in data:
        pid = data.get("project_id")
        if pid and not db.get(Project, pid):
            fail(404, "找不到專案")
        obj.project_id = pid or None


def _ancestors(db: Session, category_id: int | None, cache: dict) -> set[int]:
    if category_id is None:
        return set()
    if category_id in cache:
        return cache[category_id]
    out, cur, seen = set(), category_id, set()
    while cur and cur not in seen:
        seen.add(cur)
        out.add(cur)
        c = db.get(Category, cur)
        cur = c.parent_id if c else None
    cache[category_id] = out
    return out


def _has_scope(obj) -> bool:
    return bool(obj.doc_types or obj.category_id or obj.project_id)


def _matches(obj, doc: Document, cats: set[int]) -> bool:
    if obj.doc_types and doc.doc_type.value not in obj.doc_types:
        return False
    if obj.category_id and obj.category_id not in cats:
        return False
    if obj.project_id and obj.project_id != doc.project_id:
        return False
    return True


def scope_label(obj) -> str:
    from app.services.reports import TYPE_LABEL

    parts = []
    if obj.doc_types:
        parts.append("、".join(TYPE_LABEL.get(t, t) for t in obj.doc_types))
    if obj.category_id and obj.category:
        parts.append(f"類別 {obj.category.name}")
    if obj.project_id and obj.project:
        parts.append(f"專案 {obj.project.code}")
    return "；".join(parts)


# ---------------------------------------------------------------- 設計經驗


def _lesson_options():
    return (selectinload(Lesson.documents), selectinload(Lesson.category), selectinload(Lesson.project))


def load(db: Session, lid: int) -> Lesson:
    x = db.scalar(select(Lesson).where(Lesson.id == lid).options(*_lesson_options()))
    if not x:
        fail(404, "找不到設計經驗")
    return x


def source_link(x: Lesson) -> str:
    if not x.source_id:
        return ""
    if x.source_type == "design_review":
        from sqlalchemy.orm import object_session

        from app.models import DesignReviewAction

        sess = object_session(x)
        a = sess.get(DesignReviewAction, x.source_id) if sess else None
        return f"/design-reviews/{a.review_id}" if a else ""
    if x.source_type == "fmea_row":
        from sqlalchemy.orm import object_session

        from app.models import FmeaRow

        sess = object_session(x)
        r = sess.get(FmeaRow, x.source_id) if sess else None
        return f"/fmeas/{r.fmea_id}" if r else ""
    return {"field_report": f"/field-reports/{x.source_id}", "ecr": f"/changes/ecr/{x.source_id}",
            "submittal": f"/submittals/{x.source_id}", "inspection": f"/inspections/{x.source_id}",
            "quality_issue": f"/quality/{x.source_id}"}.get(x.source_type, "")


def can_edit(x: Lesson, user: User) -> bool:
    return user.role == Role.admin or (user.role == Role.engineer and x.created_by_id == user.id)


def out(x: Lesson, user: User | None = None, linked: bool | None = None) -> dict:
    d = {
        "id": x.id,
        "number": x.number,
        "title": x.title,
        "problem": x.problem,
        "cause": x.cause,
        "recommendation": x.recommendation,
        "severity": x.severity,
        "tags": list(x.tags or []),
        "doc_types": list(x.doc_types or []),
        "category": {"id": x.category.id, "name": x.category.name} if x.category else None,
        "project": {"id": x.project.id, "code": x.project.code, "name": x.project.name} if x.project else None,
        "scope": scope_label(x),
        "status": x.status,
        "source": {"type": x.source_type, "id": x.source_id, "label": x.source_label, "link": source_link(x)},
        "documents": [{"id": d.id, "number": d.full_number, "title": d.title} for d in x.documents],
        "created_by": x.created_by.display_name,
        "created_at": x.created_at,
        "updated_at": x.updated_at,
        "can_edit": bool(user and can_edit(x, user)),
    }
    if linked is not None:
        d["linked"] = linked
    return d


def _apply(db: Session, x: Lesson, data: dict) -> None:
    if "title" in data:
        title = (data.get("title") or "").strip()
        if not title:
            fail(422, "請填寫標題")
        x.title = title[:255]
    for k in ("problem", "cause", "recommendation"):
        if k in data and data[k] is not None:
            setattr(x, k, data[k].strip())
    if "severity" in data and data["severity"] is not None:
        if data["severity"] not in SEVERITY:
            fail(422, "嚴重度只能是參考、重要或必看")
        x.severity = data["severity"]
    if "tags" in data:
        tags = [t.strip()[:30] for t in (data.get("tags") or []) if t and t.strip()]
        x.tags = list(dict.fromkeys(tags))[:MAX_TAGS]
    _scope(db, x, data)
    if "document_ids" in data:
        ids = list(dict.fromkeys(data.get("document_ids") or []))
        docs = db.scalars(select(Document).where(Document.id.in_(ids))).all() if ids else []
        if len(docs) != len(ids):
            fail(404, "找不到部分文件")
        x.documents = sorted(docs, key=lambda d: d.id)


def create(db: Session, user: User, data: dict) -> Lesson:
    x = Lesson(created_by=user, status="active", tags=[], doc_types=[])
    src = data.get("source_type") or "manual"
    if src not in SOURCES:
        fail(422, "來源不正確")
    x.source_type, x.source_id = src, data.get("source_id") if src != "manual" else None
    x.source_label = (data.get("source_label") or "")[:100] if src != "manual" else ""
    db.add(x)
    _apply(db, x, {"title": "", "severity": "important", **data})
    if not (x.problem or x.recommendation):
        fail(422, "請填寫「發生了什麼」或「下次怎麼做」")
    db.flush()
    x.number = f"LS-{x.id:05d}"
    audit.log(db, user, "lesson_create", "lesson", x.id, number=x.number, title=x.title, source=x.source_label or None)
    if src == "fmea_row" and x.source_id:
        from app.models import FmeaRow

        row = db.get(FmeaRow, x.source_id)
        if row and not row.lesson_id:
            row.lesson_id = x.id  # DFMEA 這一列關聯到整理出的設計經驗
    if src == "quality_issue" and x.source_id:
        from app.models import QualityIssue

        qi = db.get(QualityIssue, x.source_id)
        if qi and not qi.lesson_id:
            qi.lesson_id = x.id  # 品質異常單關聯到整理出的設計經驗
    db.flush()
    return x


def update(db: Session, x: Lesson, user: User, data: dict) -> None:
    if not can_edit(x, user):
        fail(403, "只有建立人或管理員可以修改")
    _apply(db, x, data)
    audit.log(db, user, "lesson_update", "lesson", x.id, number=x.number)
    db.flush()


def set_status(db: Session, x: Lesson, user: User, status: str) -> None:
    if not can_edit(x, user):
        fail(403, "只有建立人或管理員可以封存")
    if x.status == status:
        fail(409, "已經是這個狀態")
    x.status = status
    audit.log(db, user, "lesson_archive" if status == "archived" else "lesson_restore", "lesson", x.id, number=x.number)
    db.flush()


def draft_from(db: Session, source_type: str, source_id: int) -> dict:
    """從既有紀錄產生經驗草稿（不存檔）。"""
    if source_type == "field_report":
        from app.services.field_reports import CATEGORIES

        fr = db.get(FieldReport, source_id)
        if not fr:
            fail(404, "找不到現場回報")
        d = fr.document
        cat = CATEGORIES.get(fr.category, fr.category)
        return {"title": f"{d.full_number} {d.title}：{cat}", "problem": fr.description, "cause": "", "recommendation": fr.resolution,
                "severity": "important", "tags": [cat], "doc_types": [d.doc_type.value], "project_id": d.project_id,
                "document_ids": [d.id], "documents": [{"id": d.id, "number": d.full_number, "title": d.title}],
                "source_type": "field_report", "source_id": fr.id, "source_label": fr.number or ""}
    if source_type == "ecr":
        ecr = db.get(ChangeRequest, source_id)
        if not ecr:
            fail(404, "找不到 ECR")
        return {"title": ecr.title, "problem": ecr.description, "cause": ecr.reason, "recommendation": "", "severity": "important",
                "tags": ["設計變更"], "doc_types": [], "project_id": ecr.project_id,
                "document_ids": [d.id for d in ecr.documents],
                "documents": [{"id": d.id, "number": d.full_number, "title": d.title} for d in ecr.documents],
                "source_type": "ecr", "source_id": ecr.id, "source_label": ecr.number or ""}
    if source_type == "submittal":
        s = db.get(Submittal, source_id)
        if not s:
            fail(404, "找不到送審項目")
        r = next((x for x in reversed(s.rounds) if x.code in ("B", "C")), None)
        if r is None:
            fail(422, "這個送審項目沒有 B／C 的審查結果")
        return {"title": s.title, "problem": r.comment, "cause": "", "recommendation": "", "severity": "important",
                "tags": ["廠商送審"], "doc_types": [], "project_id": s.project_id, "document_ids": [], "documents": [],
                "source_type": "submittal", "source_id": s.id, "source_label": f"{s.number} 第{r.seq}次（{r.code}）"}
    if source_type == "design_review":
        from app.models import DesignReviewAction

        a = db.get(DesignReviewAction, source_id)
        if not a:
            fail(404, "找不到設計審查待辦")
        r = a.review
        docs = [a.document] if a.document else [x.document for x in r.documents]
        return {"title": a.title, "problem": a.detail or a.title, "cause": "", "recommendation": a.resolution, "severity": "important",
                "tags": ["設計審查"], "doc_types": [], "project_id": r.project_id, "document_ids": [d.id for d in docs],
                "documents": [{"id": d.id, "number": d.full_number, "title": d.title} for d in docs],
                "source_type": "design_review", "source_id": a.id, "source_label": f"{r.number}-{a.seq}"}
    if source_type == "inspection":
        from app.services import inspections

        x = inspections.load(db, source_id)
        if x.status != "completed" or x.result not in ("fail", "conditional"):
            fail(422, "只有判定為不合格或特採的檢驗單可以整理成設計經驗")
        d = x.document
        lines = inspections._ng_lines(x)
        return {"title": f"{d.title} {inspections.KINDS[x.kind]}{inspections.RESULTS[x.result]}",
                "problem": "\n".join(lines) or x.disposition, "cause": "", "recommendation": x.disposition,
                "severity": "important", "tags": ["首件檢驗"], "doc_types": [d.doc_type.value], "project_id": d.project_id,
                "document_ids": [d.id], "documents": [{"id": d.id, "number": d.full_number, "title": d.title}],
                "source_type": "inspection", "source_id": x.id, "source_label": x.number}
    if source_type == "fmea_row":
        from app.services import fmea

        return fmea.lesson_draft(db, source_id)
    if source_type == "quality_issue":
        from app.services import quality

        return quality.lesson_draft(db, source_id)
    fail(422, "來源只能是現場回報、ECR、廠商送審、設計審查、首件檢驗、DFMEA 或品質異常")


def search(db: Session, *, q: str = "", tag: str = "", doc_type: str = "", severity: str = "", source_type: str = "",
           status: str = "active", document_id: int | None = None) -> tuple[list[Lesson], dict]:
    stmt = select(Lesson).options(*_lesson_options())
    if status and status != "all":
        stmt = stmt.where(Lesson.status == status)
    if source_type:
        stmt = stmt.where(Lesson.source_type == source_type)
    if document_id:
        stmt = stmt.where(Lesson.id.in_(select(lesson_documents.c.lesson_id).where(lesson_documents.c.document_id == document_id)))
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Lesson.number.ilike(like), Lesson.title.ilike(like), Lesson.problem.ilike(like), Lesson.cause.ilike(like),
                              Lesson.recommendation.ilike(like), Lesson.source_label.ilike(like)))
    rows = list(db.scalars(stmt.order_by(Lesson.id.desc())).all())
    if tag:
        rows = [x for x in rows if tag in (x.tags or [])]
    if doc_type:
        rows = [x for x in rows if not x.doc_types or doc_type in x.doc_types]
    counts = {k: sum(1 for x in rows if x.severity == k) for k in SEVERITY}
    if severity:
        rows = [x for x in rows if x.severity == severity]
    return rows, counts


def all_tags(db: Session) -> list[str]:
    tags: dict[str, int] = {}
    for t in db.scalars(select(Lesson.tags)).all():
        for x in t or []:
            tags[x] = tags.get(x, 0) + 1
    return sorted(tags, key=lambda k: (-tags[k], k))


def for_document(db: Session, doc: Document, user: User) -> list[dict]:
    rows = db.scalars(select(Lesson).where(Lesson.status == "active").options(*_lesson_options())).all()
    cats = _ancestors(db, doc.category_id, {})
    res = []
    for x in rows:
        linked = any(d.id == doc.id for d in x.documents)
        if linked or (_has_scope(x) and _matches(x, doc, cats)):
            res.append(out(x, user, linked=linked))
    res.sort(key=lambda d: (-RANK[d["severity"]], not d["linked"], -d["id"]))
    return res


def export_excel(rows: list[Lesson]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font

    from app.services.periodic_review import local_date

    wb = Workbook()
    ws = wb.active
    ws.title = "設計經驗"
    ws.append(["編號", "標題", "嚴重度", "發生了什麼", "原因", "下次怎麼做", "標籤", "適用範圍", "關聯文件", "來源", "狀態", "建立人", "建立日"])
    for c in ws[1]:
        c.font = Font(bold=True)
    for x in rows:
        ws.append([x.number, x.title, SEVERITY[x.severity], x.problem, x.cause, x.recommendation, "、".join(x.tags or []), scope_label(x),
                   "、".join(d.full_number for d in x.documents), f"{SOURCES.get(x.source_type, '')} {x.source_label}".strip(),
                   "有效" if x.status == "active" else "封存", x.created_by.display_name, local_date(x.created_at)])
    for col, width in zip("ABCDEFGHIJKLM", [10, 30, 8, 40, 30, 40, 16, 20, 24, 20, 6, 10, 11]):
        ws.column_dimensions[col].width = width
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------- 檢查表


def load_checklist(db: Session, cid: int) -> Checklist:
    c = db.scalar(select(Checklist).where(Checklist.id == cid).options(selectinload(Checklist.items)))
    if not c:
        fail(404, "找不到檢查表")
    return c


def checklist_out(c: Checklist) -> dict:
    return {
        "id": c.id,
        "name": c.name,
        "description": c.description,
        "doc_types": list(c.doc_types or []),
        "category": {"id": c.category.id, "name": c.category.name} if c.category else None,
        "project": {"id": c.project.id, "code": c.project.code, "name": c.project.name} if c.project else None,
        "scope": scope_label(c) or "所有文件",
        "is_active": c.is_active,
        "items": [{"id": i.id, "text": i.text, "hint": i.hint or "", "condition": i.condition or "",
                   "condition_label": CONDITIONS.get(i.condition or "", "")} for i in c.items],
        "created_by": c.created_by.display_name,
        "updated_at": c.updated_at,
    }


def list_checklists(db: Session) -> list[Checklist]:
    return list(db.scalars(select(Checklist).options(selectinload(Checklist.items)).order_by(Checklist.is_active.desc(), Checklist.name)).all())


def save_checklist(db: Session, user: User, data: dict, c: Checklist | None = None) -> Checklist:
    name = (data.get("name") or "").strip()
    if not name:
        fail(422, "請填寫檢查表名稱")
    rows = []
    for t in data.get("items") or []:
        r = {"text": t} if isinstance(t, str) else dict(t or {})
        text = (r.get("text") or "").strip()
        if not text:
            continue
        cond = r.get("condition") or ""
        if cond not in CONDITIONS:
            fail(422, f"出現條件不正確：{cond}")
        rows.append({"text": text, "hint": (r.get("hint") or "").strip(), "condition": cond})
    texts = [r["text"] for r in rows]
    if not texts:
        fail(422, "檢查表至少要有一個項目")
    created = c is None
    if created:
        c = Checklist(created_by=user, doc_types=[])
        db.add(c)
    c.name = name[:100]
    c.description = (data.get("description") or "").strip()
    if "is_active" in data and data["is_active"] is not None:
        c.is_active = bool(data["is_active"])
    _scope(db, c, data)
    # 項目依文字比對沿用原本的 id，讓已存的勾選 key 在改順序時仍對得上
    old = {i.text: i for i in c.items}
    keep = []
    for n, r in enumerate(rows):
        item = old.pop(r["text"], None) or ChecklistItem(text=r["text"])
        item.sort = n
        item.hint, item.condition = r["hint"], r["condition"]
        keep.append(item)
    c.items = keep
    db.flush()
    audit.log(db, user, "checklist_create" if created else "checklist_update", "checklist", c.id, name=c.name, items=len(keep))
    db.flush()
    return c


def delete_checklist(db: Session, c: Checklist, user: User) -> str:
    """檢查表沒有被審核單用過就刪除，用過就停用（保留紀錄可查）。"""
    from app.models import ReviewRequest

    used = any(
        (r or {}).get("items") and any(i.get("checklist_id") == c.id for i in r["items"])
        for r in db.scalars(select(ReviewRequest.checklist).where(ReviewRequest.checklist.is_not(None))).all()
    )
    if used:
        c.is_active = False
        audit.log(db, user, "checklist_update", "checklist", c.id, name=c.name, is_active=False)
        db.flush()
        return "deactivated"
    audit.log(db, user, "checklist_delete", "checklist", c.id, name=c.name)
    db.delete(c)
    db.flush()
    return "deleted"


# ---------------------------------------------------------------- 送審


def applicable(db: Session, docs: list[Document]) -> dict:
    """送審視窗：這些文件適用的檢查表與設計經驗（依 key 合併，記下涉及的圖號）。"""
    cfg = get_config(db)
    if not cfg["enabled"] or not docs:
        return {**cfg, "checklists": [], "lessons": [], "required": 0}
    cache: dict = {}
    min_rank = RANK[cfg["lesson_min_severity"]]
    checklists = db.scalars(select(Checklist).where(Checklist.is_active.is_(True)).options(selectinload(Checklist.items))
                            .order_by(Checklist.name)).all()
    lessons = db.scalars(select(Lesson).where(Lesson.status == "active").options(*_lesson_options())).all()
    cl_out: dict[int, dict] = {}
    ls_out: dict[int, dict] = {}
    for d in docs:
        cats = _ancestors(db, d.category_id, cache)
        for c in checklists:
            # 逐份自檢（P39）開啟時，檢查表改在文件頁逐份填寫，送審視窗只列設計經驗
            if cfg["self_check"]:
                break
            if c.items and _matches(c, d, cats):
                g = cl_out.setdefault(c.id, {"id": c.id, "name": c.name, "description": c.description, "documents": [],
                                             "items": [{"key": f"c:{i.id}", "text": i.text, "required": True} for i in c.items]})
                g["documents"].append(d.full_number)
        for x in lessons:
            linked = any(ld.id == d.id for ld in x.documents)
            if linked or (_has_scope(x) and _matches(x, d, cats)):
                e = ls_out.setdefault(x.id, {"key": f"l:{x.id}", "id": x.id, "number": x.number, "title": x.title,
                                             "problem": x.problem, "recommendation": x.recommendation, "severity": x.severity,
                                             "required": RANK[x.severity] >= min_rank, "documents": [], "linked": False})
                e["documents"].append(d.full_number)
                e["linked"] = e["linked"] or linked
    ls = sorted(ls_out.values(), key=lambda e: (-RANK[e["severity"]], not e["linked"], -e["id"]))
    cl = list(cl_out.values())
    required = sum(len(g["items"]) for g in cl) + sum(1 for e in ls if e["required"])
    return {**cfg, "checklists": cl, "lessons": ls, "required": required}


def submit_guard(db: Session, docs: list[Document], user: User, confirmed: list[str] | None) -> dict | None:
    """送審前檢查：必勾項目沒勾完時擋下（設定為只提示時不擋），回傳要存在審核單上的快照。"""
    app = applicable(db, docs)
    if not app["enabled"] or not (app["checklists"] or app["lessons"]):
        return None
    checked = set(confirmed or [])
    items = []
    for g in app["checklists"]:
        for i in g["items"]:
            items.append({"key": i["key"], "kind": "check", "checklist_id": g["id"], "group": g["name"], "text": i["text"],
                          "required": True, "checked": i["key"] in checked, "documents": g["documents"]})
    for e in app["lessons"]:
        items.append({"key": e["key"], "kind": "lesson", "lesson_id": e["id"], "number": e["number"], "group": "設計經驗",
                      "text": f"{e['number']} {e['title']}",
                      "recommendation": e["recommendation"], "severity": e["severity"], "required": e["required"],
                      "checked": e["key"] in checked, "documents": e["documents"]})
    missing = [i for i in items if i["required"] and not i["checked"]]
    if missing and app["enforce"]:
        fail(422, f"送審前檢查還有 {len(missing)} 項未勾選：{missing[0]['group']}「{missing[0]['text'][:40]}」")
    return {"confirmed_at": utcnow().isoformat(), "by": user.display_name, "enforce": app["enforce"], "items": items,
            "missing": len(missing)}

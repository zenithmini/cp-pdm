"""清除試匯（P108）：刪除試匯建立的資料，並先列出試用期間另外掛上去、會一起刪除的資料。

依資料表的外鍵找出所有相關的列，不用逐一列舉，之後新增功能也不會漏：
- 外鍵不能空白，或設定為一起刪除的 → 一起刪除
- 外鍵可以空白的 → 只解除連結，那筆資料保留
- 帳號：只要還有其他資料提到（例如登入紀錄、自己建立的文件），改成停用並記住，下次匯入沿用
"""

import re
from collections import defaultdict
from datetime import date, datetime

from sqlalchemy import Table, delete, func, select, update
from sqlalchemy.orm import Session

from app.db import Base
from app.models import (
    DocState,
    Document,
    DocumentVersion,
    FileObject,
    LegacyChoice,
    LegacyImport,
    LegacyRow,
    Notification,
    User,
    WorkTaskFile,
    group_members,
)
from app.services import audit
from app.services.legacy import plan
from app.services.legacy.reader import LegacyError

CHUNK = 500
# 清除時不列給管理員看的附屬資料（跟著主資料一起刪，或系統自動產生）
QUIET = {
    "work_task_members",
    "work_task_dependencies",
    "work_task_documents",
    "document_versions",
    "version_pages",
    "doc_chunks",
    "project_milestones",
    "notifications",
    "group_members",
    "file_objects",
    "renditions",
    "geometry_signatures",
    "cad_jobs",
    "titleblock_checks",
    "annotation_checks",
    "ai_suggestions",
}
LABEL = {
    "work_tasks": "工作",
    "deliverables": "交付項目",
    "projects": "專案",
    "change_requests": "ECR",
    "change_notices": "ECN",
    "overtimes": "加班",
    "leave_days": "請假",
    "documents": "文件",
    "work_task_files": "工作附件",
    "timesheet_entries": "工時",
    "weekly_reports": "週報",
    "review_requests": "審核單",
    "calendar_days": "假日",
    "number_reservations": "圖號申請",
    "ai_conversations": "AI 助理對話",
    "ai_messages": "AI 助理對話內容",
}
AFTER = {"users"}  # 帳號另外處理


def label(table: str) -> str:
    """資料表的中文名稱：沒有另外列的，用資料模型說明的第一段。"""
    if table in LABEL:
        return LABEL[table]
    doc = next((m.class_.__doc__ or "" for m in Base.registry.mappers if m.local_table is not None and m.local_table.name == table), "")
    return re.split(r"[（(：:。，,\n]", doc.strip(), maxsplit=1)[0].strip() or table


def _parts(ids):
    ids = list(ids)
    for i in range(0, len(ids), CHUNK):
        yield ids[i : i + CHUNK]


def _pk(t: Table):
    cols = list(t.primary_key.columns)
    return cols[0] if len(cols) == 1 else None


def _links() -> dict[str, list[tuple[Table, object, bool]]]:
    """被指到的資料表 → [(指過來的資料表, 欄位, 要不要一起刪)]。"""
    out: dict[str, list] = defaultdict(list)
    for t in Base.metadata.tables.values():
        for c in t.columns:
            for fk in c.foreign_keys:
                out[fk.column.table.name].append((t, c, not c.nullable or (fk.ondelete or "").upper() == "CASCADE"))
    return out


class Purge:
    def __init__(self, db: Session, imp: LegacyImport):
        self.db, self.imp, self.links = db, imp, _links()
        self.tables = Base.metadata.tables
        self.made = {k: list(v) for k, v in (imp.created or {}).items() if k in self.tables and k not in AFTER | {"group_members"}}
        self.gone: dict[str, set] = {k: set(v) for k, v in self.made.items()}
        self.rows: dict[str, list] = defaultdict(list)  # 主鍵有兩欄以上的關聯表：[(欄位, ids)]
        self.unlink: list[tuple[Table, object, list]] = []
        self._days = "calendar_days" in self.gone
        if self._days:
            self.gone["calendar_days"] = {date.fromisoformat(d) for d in self.gone["calendar_days"]}
        self._grow({k: set(v) for k, v in self.gone.items()})

    def _grow(self, todo: dict[str, set]) -> None:
        while todo:
            name, ids = todo.popitem()
            for t, c, together in self.links.get(name, []):
                if t.name in ("legacy_rows", "legacy_imports", "legacy_choices"):
                    continue
                pk = _pk(t)
                for part in _parts(ids):
                    if not together:
                        self.unlink.append((t, c, part))
                    elif pk is None:
                        self.rows[t.name].append((c, part))
                    else:
                        have = self.gone.setdefault(t.name, set())
                        new = set(self.db.scalars(select(pk).where(c.in_(part)))) - have
                        if new and t.name not in AFTER:
                            have |= new
                            todo.setdefault(t.name, set()).update(new)

    # ---- 預覽

    def extra(self) -> list[dict]:
        """不是試匯建立、但會一起刪除的資料（試用期間新增的）。"""
        out = []
        for name, ids in sorted(self.gone.items()):
            more = ids - set(self.made.get(name, [])) if name != "calendar_days" else set()
            if not more or name in QUIET:
                continue
            t = self.tables[name]
            col = next((t.c[x] for x in ("title", "name", "number", "content") if x in t.c), None)
            names = []
            if col is not None:
                names = [str(x)[:60] for x in self.db.scalars(select(col).where(_pk(t).in_(sorted(more)[:5]))) if x]
            out.append({"table": name, "label": label(name), "count": len(more), "samples": names})
        return out

    def loose(self) -> list[dict]:
        """不會刪除、只解除連結的資料（例如試用時把既有文件放進試匯的專案）。"""
        found: dict[str, set] = defaultdict(set)
        for t, c, part in self.unlink:
            pk = _pk(t)
            if pk is not None and t.name not in QUIET:
                found[t.name] |= set(self.db.scalars(select(pk).where(c.in_(part)))) - self.gone.get(t.name, set())
        return [{"table": k, "label": label(k), "count": len(v)} for k, v in sorted(found.items()) if v]

    def summary(self) -> dict:
        made = {k: len(v) for k, v in (self.imp.created or {}).items() if k in LABEL or k == "users"}
        return {"made": [{"label": LABEL.get(k, "帳號"), "count": n} for k, n in made.items()], "extra": self.extra(), "loose": self.loose()}

    # ---- 執行

    def run(self, admin: User) -> list[str]:
        """回傳要刪除的檔案位置；呼叫端 commit 之後才刪。"""
        db, imp = self.db, self.imp
        created = imp.created or {}
        keys = [
            k for part in _parts(self.gone.get("work_task_files", ())) for k in db.scalars(select(WorkTaskFile.key).where(WorkTaskFile.id.in_(part)))
        ]
        keys += [k for k in db.scalars(select(LegacyRow.file_key).where(LegacyRow.import_id == imp.id, LegacyRow.file_key != ""))]
        links = [f"/tasks?task={i}" for i in self.gone.get("work_tasks", ())] + [f"/changes/ecr/{i}" for i in self.gone.get("change_requests", ())]
        for part in _parts(links):
            db.execute(delete(Notification).where(Notification.link.in_(part)))
        for pid in self.gone.get("projects", ()):
            db.execute(delete(Notification).where(Notification.link.like(f"/projects/{pid}?%") | (Notification.link == f"/projects/{pid}")))
        for doc_id, was in created.get("_revisions", []):
            if d := db.get(Document, doc_id):
                d.state, d.attributes = DocState(was["state"]), was["attributes"]
                for k in ("updated_at", "last_reviewed_at"):
                    setattr(d, k, datetime.fromisoformat(was[k]) if was[k] else None)
                for k in ("review_due", "review_reminded_on"):
                    setattr(d, k, date.fromisoformat(was[k]) if was[k] else None)
        db.flush()
        for t, c, part in self.unlink:
            db.execute(update(t).where(c.in_(part)).values({c.name: None}))
        order = [t for t in reversed(Base.metadata.sorted_tables)]
        # 互相指來指去的欄位先解開，刪除順序才不會卡住
        for t in order:
            if ids := self.gone.get(t.name):
                for c in t.columns:
                    if c.nullable and any(fk.column.table.name in self.gone for fk in c.foreign_keys):
                        for part in _parts(ids):
                            db.execute(update(t).where(_pk(t).in_(part)).values({c.name: None}))
        for t in order:
            for c, part in self.rows.get(t.name, []):
                db.execute(delete(t).where(c.in_(part)))
            if t.name != "file_objects":
                for part in _parts(self.gone.get(t.name, ())):
                    db.execute(delete(t).where(_pk(t).in_(part)))
        db.expire_all()
        keys += self._files(created.get("file_objects", []))
        self._people(created, admin)
        db.execute(update(LegacyRow).where(LegacyRow.import_id == imp.id).values(result="", error="", target_type="", target_id=None, file_key=""))
        audit.log(db, admin, "legacy_import_purge", "legacy_import", imp.id, file=imp.name, extra={x["label"]: x["count"] for x in self._extra})
        imp.mode, imp.core_done, imp.created, imp.status, imp.message = "", False, {}, "ready", ""
        imp.progress = imp.total = 0
        imp.summary = {k: v for k, v in (imp.summary or {}).items() if k != "applied"}
        imp.finished_at = None
        db.flush()
        db.expire_all()
        plan.decide(plan.Ctx(db, imp))
        return keys

    def _files(self, ids: list[int]) -> list[str]:
        """試匯新增、現在沒有人用的實體檔案。"""
        db, keys = self.db, []
        for part in _parts(ids):
            used = set()
            for t, c, _ in self.links["file_objects"]:
                if t.name in ("renditions", "geometry_signatures"):  # 由檔案產生的，不算使用中
                    continue
                used |= set(db.scalars(select(c).where(c.in_(part))))
            used |= set(db.scalars(select(DocumentVersion.file_id).where(DocumentVersion.file_id.in_(part))))
            for f in db.scalars(select(FileObject).where(FileObject.id.in_([i for i in part if i not in used]))):
                keys += [k for k in (f.storage_key, f.thumbnail_key) if k]
                for t, c, together in self.links["file_objects"]:
                    db.execute(delete(t).where(c == f.id) if together else update(t).where(c == f.id).values({c.name: None}))
                db.execute(delete(FileObject).where(FileObject.id == f.id))
        return keys

    def _people(self, created: dict, admin: User) -> None:
        db = self.db
        for gid, uid in created.get("group_members", []):
            db.execute(delete(group_members).where(group_members.c.group_id == gid, group_members.c.user_id == uid))
        rows = {r.target_id: r for r in db.scalars(select(LegacyRow).where(LegacyRow.import_id == self.imp.id, LegacyRow.kind == "user"))}
        quiet = {"group_members", "notifications"}
        for uid in created.get("users", []):
            u = db.get(User, uid)
            if u is None:
                continue
            busy = any(t.name not in quiet and db.scalar(select(func.count()).select_from(t).where(c == uid)) for t, c, _ in self.links["users"])
            if busy:
                u.is_active = False
                r = rows.get(uid)
                if r is not None:
                    c = db.scalar(select(LegacyChoice).where(LegacyChoice.kind == "user", LegacyChoice.legacy_id == r.legacy_id))
                    if c is not None:
                        c.data = {**(c.data or {}), "kept_user_id": uid}
            else:
                db.execute(delete(group_members).where(group_members.c.user_id == uid))
                db.execute(delete(Notification).where(Notification.user_id == uid))
                db.execute(delete(User).where(User.id == uid))
        db.flush()


def _check(imp: LegacyImport) -> None:
    if imp.mode == "final":
        raise LegacyError(409, "正式匯入不能清除；要退回請還原匯入前的 PDM 備份")
    if imp.mode != "trial" or not imp.core_done:
        raise LegacyError(409, "沒有試匯資料可以清除")
    if imp.status == "importing":
        raise LegacyError(409, "還在匯入附件與 PDF，請等完成後再清除")


def preview(db: Session, imp: LegacyImport) -> dict:
    _check(imp)
    return Purge(db, imp).summary()


def run(db: Session, admin: User, imp: LegacyImport, confirm_extra: bool = False) -> list[str]:
    _check(imp)
    p = Purge(db, imp)
    p._extra = p.extra()
    if p._extra and not confirm_extra:
        raise LegacyError(409, "試用期間另外新增的資料也會一起刪除，請先確認：" + "、".join(f"{x['label']} {x['count']} 筆" for x in p._extra))
    return p.run(admin)

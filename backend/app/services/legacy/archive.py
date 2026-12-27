"""舊系統封存（P108）：已結案專案、取消的工作、已結束的變更單、舊週報與過去的加班，只能查詢。

權限：能看「專案與進度」的人可以看專案、工作、問題、變更單與附件；不屬於專案的工作只有相關的人與主管看得到；
個人週報與加班只有本人、主管和管理員看得到。
"""

from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import LegacyImport, LegacyRow, User
from app.services import overtime
from app.services.legacy import plan, run
from app.services.legacy.plan import lst, s, when
from app.services.legacy.reader import LegacyError

KINDS = ("project", "task", "issue", "form", "report", "overtime")
PAGE = 50
LINK = {"task": "/tasks?task={}", "project": "/projects/{}", "ecr": "/changes/ecr/{}", "document": "/documents/{}"}


def source(db: Session) -> LegacyImport | None:
    imp = run.current(db)
    return imp if imp is not None and imp.core_done else None


class View:
    def __init__(self, db: Session, user: User):
        self.db, self.user, self.imp = db, user, source(db)
        self.manager = overtime.is_manager(user)
        self.names: dict[str, str] = {}
        self.me: set[str] = set()
        self.projects: dict[str, str] = {}
        self._tasks: dict[str, bool] | None = None
        if self.imp is None:
            return
        for lid, title, kind, tid in db.execute(
            select(LegacyRow.legacy_id, LegacyRow.title, LegacyRow.kind, LegacyRow.target_id).where(
                LegacyRow.import_id == self.imp.id, LegacyRow.kind.in_(("user", "project"))
            )
        ):
            if kind == "project":
                self.projects[lid] = title
            else:
                self.names[lid] = title
                if tid == user.id:
                    self.me.add(lid)

    def rows(self, *kinds: str):
        return select(LegacyRow).where(LegacyRow.import_id == self.imp.id, LegacyRow.kind.in_(kinds))

    def tasks(self) -> dict[str, bool]:
        """工作的舊編號 → 看不看得到。"""
        if self._tasks is None:
            self._tasks = {}
            for lid, pid, owner in self.db.execute(
                select(LegacyRow.legacy_id, LegacyRow.parent_id, LegacyRow.owner_id).where(
                    LegacyRow.import_id == self.imp.id, LegacyRow.kind == "task", LegacyRow.status != "已刪除"
                )
            ):
                self._tasks[lid] = self.manager or pid in self.projects or owner in self.me
            hidden = [k for k, ok in self._tasks.items() if not ok]
            if hidden and self.me:  # 協作的也看得到
                for r in self.db.scalars(self.rows("task").where(LegacyRow.parent_id.not_in(list(self.projects) or [""]))):
                    if r.legacy_id in self._tasks and self.me & {*lst(r.body, "collaborators"), s(r.body, "reviewer_id")}:
                        self._tasks[r.legacy_id] = True
        return self._tasks

    def can(self, r) -> bool:
        if self.manager:
            return True
        if r.kind == "project":
            return True
        if r.kind == "task":
            return self.tasks().get(r.legacy_id, False)
        if r.kind in ("issue", "file"):
            return self.tasks().get(r.parent_id, False)
        if r.kind == "form":
            return r.parent_id in self.projects or r.owner_id in self.me
        if r.kind == "report":  # 部門週報定稿後大家可看，和 PDM 的週報相同
            return r.owner_id in self.me if r.owner_id else r.status == "已定稿"
        return r.kind == "overtime" and r.owner_id in self.me


def info(db: Session, user: User) -> dict:
    v = View(db, user)
    if v.imp is None:
        return {"available": False, "kinds": []}
    cols = (LegacyRow.id, LegacyRow.kind, LegacyRow.legacy_id, LegacyRow.parent_id, LegacyRow.owner_id, LegacyRow.status)
    n = Counter(
        r.kind
        for r in db.execute(select(*cols).where(LegacyRow.import_id == v.imp.id, LegacyRow.kind.in_(KINDS), LegacyRow.action == "archive"))
        if v.can(r)
    )
    return {
        "available": True,
        "trial": v.imp.mode == "trial",
        "backup_at": (v.imp.summary or {}).get("backup_at", ""),
        "kinds": [{"key": k, "label": plan.KIND_LABEL[k], "count": n[k]} for k in KINDS],
        "projects": [{"id": k, "title": t} for k, t in sorted(v.projects.items(), key=lambda x: x[1])],
    }


def _brief(v: View, r) -> dict:
    return {
        "id": r.id,
        "kind": r.kind,
        "title": r.title,
        "status": r.status,
        "day": r.day,
        "owner": v.names.get(r.owner_id, "部門" if r.kind == "report" else ""),
        "project": v.projects.get(r.parent_id, "") if r.kind != "issue" else "",
        "reason": r.reason,
        "link": LINK[r.target_type].format(r.target_id) if r.action == "import" and r.target_type in LINK and r.target_id else "",
    }


def search(db: Session, user: User, kind: str = "project", q: str = "", project: str = "", page: int = 1) -> dict:
    v = View(db, user)
    if v.imp is None:
        return {"items": [], "total": 0, "page": 1, "size": PAGE}
    if kind not in KINDS:
        raise LegacyError(422, "沒有這個類別")
    cols = (
        LegacyRow.id,
        LegacyRow.kind,
        LegacyRow.legacy_id,
        LegacyRow.parent_id,
        LegacyRow.owner_id,
        LegacyRow.title,
        LegacyRow.status,
        LegacyRow.day,
        LegacyRow.reason,
        LegacyRow.action,
        LegacyRow.target_type,
        LegacyRow.target_id,
    )
    stmt = select(*cols).where(LegacyRow.import_id == v.imp.id, LegacyRow.kind == kind, LegacyRow.action == "archive")
    for word in q.lower().split()[:5]:
        stmt = stmt.where(LegacyRow.search_text.contains(word, autoescape=True))
    if project and kind in ("task", "form", "overtime"):
        stmt = stmt.where(LegacyRow.parent_id == project)
    elif project and kind == "issue":
        stmt = stmt.where(
            LegacyRow.parent_id.in_(
                select(LegacyRow.legacy_id).where(LegacyRow.import_id == v.imp.id, LegacyRow.kind == "task", LegacyRow.parent_id == project)
            )
        )
    rows = [r for r in db.execute(stmt.order_by(LegacyRow.day.desc(), LegacyRow.id.desc())) if v.can(r)]
    page = max(1, page)
    return {"items": [_brief(v, r) for r in rows[(page - 1) * PAGE : page * PAGE]], "total": len(rows), "page": page, "size": PAGE}


def _get(v: View, rid: int) -> LegacyRow:
    r = v.db.get(LegacyRow, rid) if v.imp is not None else None
    if r is None or r.import_id != v.imp.id or r.kind not in (*KINDS, "file") or r.status == "已刪除" or not v.can(r):
        raise LegacyError(404, "找不到這筆資料")
    return r


def _people(v: View, ids: list[str]) -> str:
    return "、".join(v.names.get(i, "已刪除的帳號") for i in ids)


FIELDS = {
    "project": (("代號", "code"), ("階段", "stage"), ("開始", "start"), ("預定結束", "end"), ("優先度", "priority")),
    "task": (("階段", "stage"), ("開始", "start"), ("完成日", "end"), ("優先度", "priority")),
    "issue": (("期限", "end"), ("嚴重度", "severity")),
    "form": (
        ("單號", "code"),
        ("日期", "date"),
        ("機型", "model"),
        ("料號", "part_no"),
        ("圖號", "drawing_no"),
        ("原版次", "revision_before"),
        ("新版次", "revision_after"),
        ("紙本", "paper_status"),
    ),
    "overtime": (("日期", "date"), ("開始", "start_time"), ("結束", "end_time"), ("紙本", "paper_status")),
    "report": (),
}
TEXTS = {
    "project": (("說明", "description"),),
    "task": (("說明", "note"), ("卡住原因", "blocked")),
    "issue": (("原因", "cause"), ("對策", "solution"), ("驗證", "verification")),
    "form": (
        ("變更原因", "reason"),
        ("變更前", "before"),
        ("變更後", "after"),
        ("影響範圍", "impact"),
        ("驗證方式", "verification"),
        ("參考資料", "reference"),
        ("備註", "notes"),
    ),
    "overtime": (("內容", "content"),),
    "report": (("主管備註", "note"),),
}
SECTIONS = (
    ("本期完成", "completed"),
    ("持續進行", "ongoing"),
    ("逾期事項", "overdue"),
    ("受阻／待協調", "blocked"),
    ("下期工作", "next"),
    ("本期未更新", "stale"),
)


def detail(db: Session, user: User, rid: int) -> dict:
    v = View(db, user)
    r = _get(v, rid)
    b = r.body or {}
    fields = [(label, s(b, k)) for label, k in FIELDS.get(r.kind, ())]
    if r.kind == "task":
        fields += [
            ("協作者", _people(v, lst(b, "collaborators"))),
            ("審查人", _people(v, [s(b, "reviewer_id")]) if s(b, "reviewer_id") else ""),
            ("實際完成", when(b.get("completed_at"))),
            ("預估工時", f"{b['hours']:g} 小時" if isinstance(b.get("hours"), int | float) and b["hours"] else ""),
            ("里程碑", "是" if b.get("milestone") is True else ""),
        ]
    if r.kind == "overtime":
        fields += [
            ("隔天結束", "是" if b.get("next_day") is True else ""),
            ("預計時數", f"{b['planned_minutes'] / 60:.1f} 小時" if isinstance(b.get("planned_minutes"), int) else ""),
        ]
    if r.kind == "report":
        fields += [("期間", f"{when(b.get('period_start'))} ～ {when(b.get('cutoff'))}")]
    fields += [("建立", when(b.get("created_at"))), ("最後更新", when(b.get("updated_at")))]
    out = {
        **_brief(v, r),
        "fields": [{"label": k, "value": x} for k, x in fields if x],
        "related": [],
        "files": [],
        "sections": [],
        "texts": [{"label": k, "text": s(b, x)} for k, x in TEXTS.get(r.kind, ()) if s(b, x)],
    }
    if r.kind == "report":
        out["sections"] = [
            {
                "title": "專案進度",
                "rows": [
                    f"{p.get('code', '')} {p.get('name', '')}".strip() + (f"：{p['progress']}%" if isinstance(p.get("progress"), int | float) else "")
                    for p in b.get("projects") or []
                    if isinstance(p, dict)
                ],
            }
        ]
        out["sections"] += [
            {
                "title": title,
                "rows": [
                    "・".join(x for x in (s(t, "project_code") or s(t, "project"), s(t, "name"), s(t, "owner"), s(t, "end"), s(t, "blocked")) if x)
                    for t in b.get(k) or []
                    if isinstance(t, dict)
                ],
            }
            for title, k in SECTIONS
        ]
        out["sections"] = [x for x in out["sections"] if x["rows"]]
    kids = {"project": ("task", "form"), "task": ("issue", "file")}.get(r.kind, ())
    if kids:
        rows = [
            x
            for x in db.scalars(v.rows(*kids).where(LegacyRow.parent_id == r.legacy_id).order_by(LegacyRow.day, LegacyRow.id))
            if x.status != "已刪除" and v.can(x)
        ]
        out["related"] = [_brief(v, x) for x in rows if x.kind != "file"]
        out["files"] = [
            {"id": x.id, "name": x.title, "size": x.body.get("bytes") or 0, "by": v.names.get(x.owner_id, ""), "at": when(x.body.get("at"))}
            for x in rows
            if x.kind == "file" and x.file_key
        ]
    if r.kind == "issue":
        t = db.scalar(v.rows("task").where(LegacyRow.legacy_id == r.parent_id))
        out["related"] = [_brief(v, t)] if t is not None and t.status != "已刪除" else []
    return out


def file(db: Session, user: User, rid: int) -> LegacyRow:
    v = View(db, user)
    r = _get(v, rid)
    if r.kind != "file" or not r.file_key:
        raise LegacyError(404, "找不到這個附件")
    return r

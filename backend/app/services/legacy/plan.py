"""舊系統資料的歸類、對應與對帳（P108）。只寫匯入用的暫存表，不動正式資料。

每一筆都要歸到一類：import 帶入／archive 唯讀封存／skip 不帶入（附原因）；PDF 沒確認前是空白（待整理）。
task_spec／issue_spec／form_spec／overtime_spec 同時給預覽與正式寫入（run.py）使用，畫面看到的就是會寫進去的。
"""

import re
import unicodedata
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import delete, insert, select
from sqlalchemy.orm import Session, selectinload

from app.models import CalendarDay, DocState, DocType, Document, Group, LeaveDay, LegacyChoice, LegacyImport, LegacyRow, Overtime, Project, User
from app.schemas import USERNAME_PATTERN
from app.services import work_tasks
from app.services.legacy import pdfs
from app.services.legacy.reader import Backup

KIND_LABEL = {
    "user": "人員",
    "project": "專案",
    "task": "工作",
    "issue": "問題追蹤",
    "form": "設計變更單",
    "overtime": "加班",
    "leave": "請假",
    "holiday": "假日",
    "report": "週報",
    "file": "工作附件",
    "pdf": "知識庫 PDF",
    "other": "其他",
}
ACTION_LABEL = {"import": "帶入", "archive": "封存", "skip": "不帶入", "": "待整理"}
RECORD_KIND = {
    "projects": "project",
    "tasks": "task",
    "issues": "issue",
    "forms": "form",
    "overtime": "overtime",
    "reports": "report",
    "deleted_tasks": "task",
}
STAGES = ["需求確認", "方案設計", "細部設計", "圖面發行", "設計驗證", "結案"]
PROJECT_STATUS = {"進行中": "active", "暫停": "paused", "已結案": "closed"}
TASK_CLOSED = ("已完成", "已取消")
CODE_MAX = 32
LOCAL = timezone(timedelta(hours=8))
MAX_LINKS = 10


# ---------------------------------------------------------------- 小工具


def clean(v):
    """去掉資料庫存不進去的字元（整個內容逐層處理）。"""
    if isinstance(v, str):
        return "".join(c for c in v if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cs"))
    if isinstance(v, list):
        return [clean(x) for x in v]
    if isinstance(v, dict):
        return {clean(str(k)): clean(x) for k, x in v.items()}
    return v


def s(b: dict, key: str) -> str:
    v = b.get(key)
    return v.strip() if isinstance(v, str) else ""


def lst(b: dict, key: str) -> list[str]:
    v = b.get(key)
    return [x for x in v if isinstance(x, str) and x] if isinstance(v, list) else []


def to_date(v) -> date | None:
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def to_time(v) -> datetime | None:
    """舊系統的時間含 +08:00；沒寫時區的當成台灣時間。"""
    try:
        t = datetime.fromisoformat(str(v))
    except ValueError:
        return None
    return (t if t.tzinfo else t.replace(tzinfo=LOCAL)).astimezone(timezone.utc)


def num(v) -> float:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and 0 <= v < 1e6 else 0.0


def when(v) -> str:
    t = to_time(v)
    return t.astimezone(LOCAL).strftime("%Y-%m-%d %H:%M") if t else ""


# ---------------------------------------------------------------- 讀進暫存表


def _user_body(b: dict) -> dict:
    keep = ("username", "name", "job_title", "role", "admin", "active", "capacity", "leave", "created_at")
    return {k: b[k] for k in keep if k in b}


def _row(kind: str, lid: str, version: int, body: dict, **kw) -> dict:
    title = (kw.pop("title", "") or "（沒有名稱）")[:255]
    text = kw.pop("text", "")
    return {
        "kind": kind,
        "legacy_id": lid[:100],
        "version": version,
        "body": body,
        "title": title,
        "status": kw.pop("status", "")[:32],
        "parent_id": kw.pop("parent_id", "")[:100],
        "owner_id": kw.pop("owner_id", "")[:100],
        "day": kw.pop("day", None),
        "search_text": f"{title}\n{text}".lower()[:20000],
        "notes": [],
        "action": kw.pop("action", ""),
        "reason": kw.pop("reason", ""),
        "problem": "",
        "result": "",
        "error": "",
        "target_type": "",
        "file_key": "",
    }


BROKEN = "資料損壞，無法讀取"


def rows_of(bk: Backup) -> list[dict]:
    """備份裡的每一筆 → 暫存表的一列。"""
    out: list[dict] = []
    for uid, ver, raw in bk.users():
        b = _user_body(clean(raw or {}))
        if raw is None:
            out.append(_row("user", uid, ver, {}, status="損壞", reason=BROKEN, action="skip"))
            continue
        out.append(
            _row(
                "user",
                uid,
                ver,
                b,
                title=s(b, "name") or s(b, "username"),
                status="使用中" if b.get("active", True) else "已停用",
                text=s(b, "username"),
            )
        )
        for d in sorted(set(lst(b, "leave"))):
            out.append(_row("leave", f"{uid}:{d}"[:100], ver, {"date": d}, title=f"{s(b, 'name')} {d}", owner_id=uid, day=to_date(d)))
    seen = {("user", r["legacy_id"]) for r in out}
    for kind, rid, ver, raw in bk.records():
        k = RECORD_KIND.get(kind, "other")
        b = clean(raw or {})
        b.pop("version", None)
        kw: dict = {}
        if k == "project":
            kw = {
                "title": f"{s(b, 'code')} {s(b, 'name')}".strip(),
                "status": s(b, "status"),
                "owner_id": s(b, "owner_id"),
                "day": to_date(b.get("end")),
                "text": s(b, "description"),
            }
        elif k == "task":
            kw = {
                "title": s(b, "name"),
                "status": s(b, "status"),
                "owner_id": s(b, "owner_id"),
                "parent_id": s(b, "project_id"),
                "day": to_date(b.get("end")),
                "text": f"{s(b, 'note')}\n{s(b, 'blocked')}",
            }
        elif k == "issue":
            kw = {
                "title": s(b, "name"),
                "status": s(b, "status"),
                "owner_id": s(b, "owner_id"),
                "parent_id": s(b, "task_id"),
                "day": to_date(b.get("end")),
                "text": "\n".join(s(b, x) for x in ("cause", "solution", "verification")),
            }
        elif k == "form":
            kw = {
                "title": f"{s(b, 'code')} {s(b, 'title')}".strip(),
                "status": s(b, "status"),
                "owner_id": s(b, "author_id"),
                "parent_id": s(b, "project_id"),
                "day": to_date(b.get("date")),
                "text": "\n".join(s(b, x) for x in ("model", "part_no", "drawing_no", "reason", "before", "after", "impact", "notes")),
            }
        elif k == "overtime":
            kw = {
                "title": s(b, "content")[:120],
                "status": s(b, "status"),
                "owner_id": s(b, "user_id"),
                "parent_id": s(b, "project_id"),
                "day": to_date(b.get("date")),
                "text": s(b, "content"),
            }
        elif k == "report":
            names = [x.get("name", "") for sec in ("projects", "completed", "ongoing") for x in (b.get(sec) or []) if isinstance(x, dict)]
            kw = {
                "title": f"{s(b, 'title')} {when(b.get('cutoff'))[:10]}".strip(),
                "status": s(b, "status"),
                "owner_id": s(b, "user_id"),
                "day": to_date(b.get("cutoff")),
                "text": "\n".join(str(n) for n in names),
            }
        else:
            kw = {"title": s(b, "name") or s(b, "title") or kind, "status": kind, "action": "skip", "reason": f"不認得的資料類別（{kind[:40]}）"}
        if raw is None:
            kw.update(action="skip", reason=BROKEN, title=f"{KIND_LABEL[k]} {rid}", status="損壞")
        elif kind == "deleted_tasks":
            kw.update(action="skip", reason="舊系統已經刪除", status="已刪除")
        rid = rid[:100]
        if (k, rid) in seen:
            rid = f"{kind}:{rid}"[:100]
        seen.add((k, rid))
        out.append(_row(k, rid, ver, b, **kw))
    for a in bk.attachments():
        b = clean({k: a[k] for k in ("name", "size", "actor", "at")})
        name = bk.attachment_name(str(a["id"]))
        b["missing"] = not bk.has(name)
        b["bytes"] = bk.size(name)
        out.append(
            _row(
                "file",
                str(a["id"]),
                1,
                b,
                title=str(b["name"] or "附件"),
                parent_id=str(a["task_id"] or ""),
                owner_id=str(a["actor"] or ""),
                day=to_date(a["at"]),
            )
        )
    for d in sorted(set(lst(bk.settings(), "holidays"))):
        out.append(_row("holiday", d[:100], 1, {"date": d}, title=d, day=to_date(d)))
    texts = bk.first_pages()
    for did, ver, sha, raw in bk.documents():
        b = clean(raw or {})
        name = bk.pdf_name(did)
        info = {
            k: b.get(k)
            for k in (
                "filename",
                "title",
                "category",
                "system",
                "standard_code",
                "edition",
                "scope",
                "status",
                "pages",
                "empty_pages",
                "size",
                "uploaded_at",
                "imported_at",
                "created_at",
            )
            if b.get(k) not in (None, "")
        }
        info |= {"sha256": sha, "missing": not bk.has(name), "bytes": bk.size(name)}
        info["suggest"] = pdfs.suggest(info, clean(texts.get(did, "")))
        out.append(
            _row(
                "pdf",
                did,
                ver,
                info,
                title=info["suggest"]["title"],
                status={"active": "已發佈", "pending": "尚未發佈", "archived": "已封存"}.get(s(b, "status"), s(b, "status")),
                text=f"{s(b, 'filename')}\n{s(b, 'title')}\n{s(b, 'standard_code')}",
            )
        )
    return out


def load(db: Session, imp: LegacyImport, bk: Backup) -> None:
    db.execute(delete(LegacyRow).where(LegacyRow.import_id == imp.id))
    rows = rows_of(bk)
    for i in range(0, len(rows), 1000):
        db.execute(insert(LegacyRow), [{**r, "import_id": imp.id} for r in rows[i : i + 1000]])
    cfg = bk.settings()
    imp.summary = {
        "backup_at": when(bk.manifest.get("created_at")),
        "raw": bk.counts(),
        "ignored": bk.ignored(),
        "workdays": [d for d in (cfg.get("workdays") if isinstance(cfg.get("workdays"), list) else [0, 1, 2, 3, 4]) if d in range(7)],
        "workload": bool(cfg.get("workload_enabled")),
    }
    db.flush()


# ---------------------------------------------------------------- 對應與歸類


class DocIndex:
    """PDM 現有的圖號，用來把工作與變更單裡寫的圖號連過去。"""

    _TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{4,}")

    def __init__(self, db: Session):
        self.base: dict[str, tuple[int, bool, int]] = {}
        q = select(Document.id, Document.doc_number, Document.doc_type, Document.revision_in_number).where(
            Document.doc_type.in_((DocType.drawing_2d, DocType.model_3d)), Document.state != DocState.obsolete, Document.doc_number.is_not(None)
        )
        for i, no, dt, rin in db.execute(q):
            key, rank = no.upper(), 0 if dt == DocType.drawing_2d else 1  # 同一個圖號先連 2D 圖
            if key not in self.base or rank < self.base[key][2]:
                self.base[key] = (i, rin, rank)

    def find(self, text: str) -> dict[str, int]:
        """文字裡提到的圖號 → 文件 id。"""
        from app.services.versioning import revision_width

        out: dict[str, int] = {}
        if not self.base:
            return out
        w = revision_width()
        for raw in dict.fromkeys(m.group(0).strip("._-") for m in self._TOKEN.finditer(unicodedata.normalize("NFKC", text or ""))):
            t = raw.upper()
            hit = self.base.get(t)
            if hit is None and t[-w:].isdigit() and (x := self.base.get(t[:-w])) and x[1]:
                hit = x
            if hit and hit[0] not in out.values():
                out[raw] = hit[0]
            if len(out) >= MAX_LINKS:
                break
        return out


def own_account(choice: dict, u: User) -> bool:
    """對應到的是上次試匯留下、清除時停用的那個帳號：要重新啟用，不能當成別人的現有帳號。"""
    return choice.get("action") == "link" and choice.get("user_id") == u.id == choice.get("kept_user_id") and not u.is_active


class Ctx:
    """一次歸類或匯入用到的資料。"""

    def __init__(self, db: Session, imp: LegacyImport):
        self.db, self.imp = db, imp
        self.rows: dict[str, dict[str, LegacyRow]] = {k: {} for k in KIND_LABEL}
        for r in db.scalars(select(LegacyRow).where(LegacyRow.import_id == imp.id).order_by(LegacyRow.id)):
            self.rows[r.kind][r.legacy_id] = r
        self.choices = {(c.kind, c.legacy_id): dict(c.data or {}) for c in db.scalars(select(LegacyChoice))}
        self.today = work_tasks.today()
        self.users = {u.id: u for u in db.scalars(select(User).options(selectinload(User.groups)))}
        self.by_username = {u.username.lower(): u for u in self.users.values()}
        self.by_name: dict[str, list[User]] = defaultdict(list)
        for u in self.users.values():
            self.by_name[u.display_name.strip()].append(u)
        self.groups = {g.id: g for g in db.scalars(select(Group))}
        self.projects = {p.id: p for p in db.scalars(select(Project))}
        self.by_code = {p.code.strip().lower(): p for p in self.projects.values()}
        self.docs = DocIndex(db)
        self._user: dict[str, dict] = {}
        self._project: dict[str, dict] = {}
        self.open_items: Counter = Counter()  # 每位舊人員還沒做完、要帶入的項目數
        # 匯入之後固定用當時的決定：PDM 已經有這些帳號與專案，重新判斷會變成「代號重複」
        applied = (imp.summary or {}).get("applied") if imp.mode and imp.core_done else None
        self.frozen = bool(applied)
        if applied:
            self._user.update(applied["user"])
            self._project.update(applied["project"])
            self.open_items.update(applied["open"])

    def snapshot(self) -> dict:
        return {
            "user": {k: self.user_plan(k) for k in self.rows["user"]},
            "project": {k: self.project_plan(k) for k in self.rows["project"]},
            "open": dict(self.open_items),
        }

    def name(self, lid: str) -> str:
        r = self.rows["user"].get(lid)
        return r.title if r else "已刪除的帳號"

    # ---- 人員

    def user_plan(self, lid: str) -> dict:
        """這個人怎麼處理：link 對應現有帳號／create 建立新帳號／skip 不帶入（heir 是接手的人）。"""
        if lid not in self._user:
            self._user[lid] = self._plan_user(lid)
        return self._user[lid]

    def _plan_user(self, lid: str) -> dict:
        r = self.rows["user"].get(lid)
        if r is None or r.status == "損壞":
            return {"action": "skip", "suggested": True, "why": "", "heir": ""}
        b, active = r.body, r.status == "使用中"
        username, choice = s(b, "username"), self.choices.get(("user", lid))
        same = self.by_username.get(username.lower())
        named = [u for u in self.by_name.get(r.title, []) if u.is_active]
        if same:
            base = {"action": "link", "user_id": same.id, "why": "帳號名稱相同"}
        elif len(named) == 1:
            base = {"action": "link", "user_id": named[0].id, "why": "姓名相同"}
        elif not active:
            base = {"action": "skip", "why": "舊系統已停用"}
        else:
            base = {"action": "create", "why": "PDM 沒有這個人"}
        p = {"username": username if re.fullmatch(USERNAME_PATTERN, username) else "", "group_id": None, "user_id": None, "heir": "", **base}
        p["suggested"] = choice is None
        p["confirm"] = choice is None and base.get("why") == "姓名相同"
        p |= choice or {}
        u = self.users.get(p.get("user_id") or 0)
        if u is not None and own_account(p, u):
            p |= {"action": "create", "username": u.username, "user_id": None}
        return p

    def kept(self, p: dict) -> User | None:
        """清除試匯時留下來的停用帳號（試用期間有登入或建立過資料），再次匯入時沿用。"""
        u = self.users.get(p.get("kept_user_id") or 0)
        return u if u is not None and u.username.lower() == p.get("username", "").lower() else None

    def user_problem(self, lid: str) -> str:
        from app.services import permissions

        p, r = self.user_plan(lid), self.rows["user"][lid]
        g = self.groups.get(p.get("group_id") or 0)
        if p.get("group_id") and (g is None or not g.permissions or g.ldap_group):
            return "選的職務不能用，請重新選擇"
        if p["action"] == "link":
            u = self.users.get(p.get("user_id") or 0)
            if u is None:
                return "請選擇要對應的 PDM 帳號"
            if p.get("confirm"):
                return f"PDM 有同名的帳號 {u.username}，請確認是不是同一個人"
            if r.status == "使用中" and permissions.needs_job(u) and g is None:
                return f"{u.username} 還沒有職務，請選擇"
        elif p["action"] == "create":
            name = p.get("username", "")
            if not re.fullmatch(USERNAME_PATTERN, name):
                return "帳號名稱只能用英文、數字與 _ . -，請修改"
            if name.lower() in self.by_username and self.kept(p) is None:
                return f"PDM 已經有帳號 {name}，請改成對應現有帳號，或換一個名稱"
            if any(
                x != lid and self.user_plan(x)["action"] == "create" and self.user_plan(x).get("username", "").lower() == name.lower()
                for x in self.rows["user"]
            ):
                return f"有兩個人都要用帳號 {name}，請修改其中一個"
            if g is None:
                return "請選擇職務"
        elif n := self.open_items[lid]:
            heir = p.get("heir") or ""
            if not heir or heir == lid or heir not in self.rows["user"] or self.user_plan(heir)["action"] == "skip":
                return f"還有 {n} 項未完成的工作或專案，請指定接手的人"
        return ""

    def takes(self, lid: str) -> str:
        """這個人的項目最後歸誰：本人、接手的人，或空白（沒有人）。"""
        p = self.user_plan(lid)
        if p["action"] != "skip":
            return lid if lid in self.rows["user"] else ""
        heir = p.get("heir") or ""
        return heir if heir in self.rows["user"] and self.user_plan(heir)["action"] != "skip" else ""

    # ---- 專案

    def project_plan(self, lid: str) -> dict:
        """create 建立／merge 併入現有專案／archive 只封存。"""
        if lid not in self._project:
            r = self.rows["project"].get(lid)
            if r is None or r.reason == BROKEN:
                self._project[lid] = {"action": "", "suggested": True}
            elif r.status == "已結案":
                self._project[lid] = {"action": "archive", "suggested": True, "closed": True}
            else:
                code, choice = s(r.body, "code"), self.choices.get(("project", lid))
                same = self.by_code.get(code.lower())
                base = {"action": "merge", "project_id": same.id} if same else {"action": "create", "project_id": None}
                self._project[lid] = {"code": code, **base, "suggested": choice is None, **(choice or {})}
        return self._project[lid]

    def project_problem(self, lid: str) -> str:
        p = self.project_plan(lid)
        if p["action"] == "merge":
            x = self.projects.get(p.get("project_id") or 0)
            if x is None:
                return "請選擇要併入的 PDM 專案"
            if x.status == "closed":
                return f"PDM 專案 {x.code} 已結案，不能併入"
            if p["suggested"]:
                return f"PDM 已經有相同代號的專案「{x.code} {x.name}」，請選擇併入或改代號"
        elif p["action"] == "create":
            code = (p.get("code") or "").strip()
            if not code:
                return "請填專案代號"
            if len(code) > CODE_MAX:
                return f"代號超過 {CODE_MAX} 個字，請改短"
            if code.lower() in self.by_code:
                return f"PDM 已經有專案代號 {code}，請換一個或改成併入"
            if any(
                x != lid and self.project_plan(x)["action"] == "create" and (self.project_plan(x).get("code") or "").strip().lower() == code.lower()
                for x in self.rows["project"]
            ):
                return f"有兩個專案都要用代號 {code}，請修改其中一個"
        return ""

    def project_live(self, lid: str) -> bool:
        return self.project_plan(lid)["action"] in ("create", "merge")

    def project_owner(self, lid: str) -> str:
        r = self.rows["project"].get(lid)
        return self.takes(r.owner_id) if r else ""

    # ---- 逐類歸類。回傳（action, reason）；spec 在下面

    def task_action(self, r: LegacyRow) -> tuple[str, str]:
        pid = r.parent_id
        p = self.rows["project"].get(pid)
        if r.status == "已取消":
            return "archive", "工作已取消"
        if pid and p is not None and not self.project_live(pid):
            return "archive", "專案已結案" if p.status == "已結案" else "專案選擇只封存"
        if r.status == "已完成" and not (pid and p is not None):
            return "archive", "不屬於專案的工作，已完成"
        return "import", ""

    def _owner(self, lid: str, project: str, notes: list[str], lines: list[str], done: bool = False) -> str:
        """這項工作在 PDM 的負責人。本人不帶入時：未完成的給接手的人，已完成的記在專案負責人名下。"""
        to = self.takes(lid)
        if self.user_plan(lid)["action"] == "skip":
            to = to or (self.project_owner(project) if project else "")
            lines.append(f"原負責人：{self.name(lid)}")
            who = self.name(to) if to else "執行匯入的管理員"
            notes.append(f"{self.name(lid)} 不帶入，" + (f"完成紀錄記在 {who} 名下" if done else f"改由 {who} 負責"))
        return to

    def task_spec(self, r: LegacyRow) -> dict:
        b, notes, lines = r.body, [], []
        project = r.parent_id if self.rows["project"].get(r.parent_id) is not None else ""
        if r.parent_id and not project:
            notes.append("原本的專案已經不存在，改為不屬於專案的工作")
        done = r.status == "已完成"
        owner = self._owner(r.owner_id, project, notes, lines, done)
        members = [self.takes(x) for x in lst(b, "collaborators") if self.user_plan(x)["action"] != "skip"]
        lost = [self.name(x) for x in lst(b, "collaborators") if self.user_plan(x)["action"] == "skip"]
        if lost:
            lines.append(f"原協作者：{'、'.join(lost)}")
        reviewer = s(b, "reviewer_id")
        if r.status in ("待審查", "待修改"):
            lines.append(f"原狀態：{r.status}" + (f"，審查人：{self.name(reviewer)}" if reviewer else ""))
            notes.append(f"「{r.status}」改為進行中，原狀態寫在說明")
        elif reviewer and not done:
            lines.append(f"原審查人：{self.name(reviewer)}")
        if s(b, "priority") == "急件":
            lines.append("原優先度：急件")
        start, due = to_date(b.get("start")), to_date(b.get("end"))
        if start and due and start > due:
            notes.append(f"開始日 {start} 晚於完成日，不帶入開始日")
            start = None
        milestone = b.get("milestone") is True
        alloc = b.get("allocations") if isinstance(b.get("allocations"), dict) else {}
        hours = 0 if milestone else (num(b.get("hours")) or sum(num(v) for v in alloc.values()) or None)
        if milestone:
            notes.append("里程碑，工時設為 0，不計進度")
        lag = b.get("lag")
        if lst(b, "dependencies") and isinstance(lag, int) and lag:
            lines.append(f"原前置間隔：{lag} 個工作天")
        note = s(b, "note")
        links = self.docs.find(f"{r.title}\n{note}") if not done else {}
        if links:
            notes.append(f"連結圖面（僅參考）：{'、'.join(links)}")
        return {
            "title": r.title,
            "project": project,
            "owner": owner,
            "members": [m for m in dict.fromkeys(members) if m and m != owner],
            "stage": s(b, "stage")[:100],
            "start_date": start,
            "due_date": due,
            "hours": hours,
            "priority": "high" if s(b, "priority") in ("高", "急件") else "normal",
            "status": "done" if done else "not_started" if r.status == "未開始" else "in_progress",
            "blocked": "" if done else s(b, "blocked"),
            "completed_at": (to_time(b.get("completed_at")) or to_time(b.get("updated_at"))) if done else None,
            "note": join_note(note, lines),
            "links": links,
            "notes": notes,
        }

    def issue_action(self, r: LegacyRow) -> tuple[str, str]:
        return ("archive", "問題已結案") if r.status == "已結案" else ("import", "")

    def issue_spec(self, r: LegacyRow) -> dict:
        b, notes, lines = r.body, ["改為一項工作，標題加「問題：」"], []
        task = self.rows["task"].get(r.parent_id)
        project = task.parent_id if task and self.rows["project"].get(task.parent_id) is not None and self.project_live(task.parent_id) else ""
        if task and task.parent_id and not project:
            p = self.rows["project"].get(task.parent_id)
            lines.append(f"原專案：{p.title if p else '已不存在'}")
            notes.append("原本的專案沒有帶入，改為不屬於專案的工作")
        owner = self._owner(r.owner_id, project, notes, lines)
        body = [f"相關工作：{task.title}" if task else "", f"嚴重度：{s(b, 'severity')}" if s(b, "severity") else "", f"原狀態：{r.status}"]
        body += [f"【{label}】\n{s(b, k)}" for k, label in (("cause", "原因"), ("solution", "對策"), ("verification", "驗證")) if s(b, k)]
        note = "\n".join(x for x in body if x)
        links = self.docs.find(f"{r.title}\n{note}")
        if links:
            notes.append(f"連結圖面（僅參考）：{'、'.join(links)}")
        return {
            "title": f"問題：{r.title}"[:255],
            "project": project,
            "owner": owner,
            "members": [],
            "stage": s(task.body, "stage")[:100] if task and project else "",
            "start_date": None,
            "due_date": to_date(b.get("end")),
            "hours": None,
            "priority": "high" if s(b, "severity") in ("重大", "阻礙交付") else "normal",
            "status": "not_started" if r.status == "待處理" else "in_progress",
            "blocked": "",
            "completed_at": None,
            "note": join_note(note, lines),
            "links": links,
            "notes": notes,
        }

    def form_action(self, r: LegacyRow) -> tuple[str, str]:
        if r.status == "已作廢":
            return "archive", "已作廢"
        if s(r.body, "paper_status") == "紙本已確認":
            return "archive", "紙本已簽核完成"
        return "import", ""

    def form_spec(self, r: LegacyRow) -> dict:
        b, notes, lines = r.body, ["改為 ECR 草稿"], []
        project = r.parent_id if r.parent_id and self.rows["project"].get(r.parent_id) is not None and self.project_live(r.parent_id) else ""
        if r.parent_id and not project:
            p = self.rows["project"].get(r.parent_id)
            lines.append(f"原專案：{p.title if p else '已不存在'}")
            notes.append("原本的專案沒有帶入，ECR 不指定專案")
        owner = self._owner(r.owner_id, project, notes, lines)
        rev = [s(b, "revision_before"), s(b, "revision_after")]
        info = [
            ("舊單號", s(b, "code")),
            ("日期", s(b, "date")),
            ("機型", s(b, "model")),
            ("料號", s(b, "part_no")),
            ("圖號", s(b, "drawing_no")),
            ("版次", " → ".join(x or "未填" for x in rev) if any(rev) else ""),
            ("原狀態", r.status),
        ]
        desc = [f"{k}：{v}" for k, v in info if v]
        desc += [
            f"【{label}】\n{s(b, k)}"
            for k, label in (("impact", "影響範圍"), ("verification", "驗證方式"), ("reference", "參考資料"), ("notes", "備註"))
            if s(b, k)
        ]
        links = self.docs.find(s(b, "drawing_no"))
        if s(b, "drawing_no"):
            notes.append(f"連結文件：{'、'.join(links)}" if links else f"圖號 {s(b, 'drawing_no')} 在 PDM 找不到，請自行補上文件")
        return {
            "title": (s(b, "title") or r.title)[:255],
            "project": project,
            "owner": owner,
            "reason": s(b, "reason"),
            "before_text": s(b, "before"),
            "after_text": s(b, "after"),
            "description": join_note("\n".join(desc), lines),
            "links": links,
            "notes": notes,
        }

    def overtime_spec(self, r: LegacyRow) -> dict | None:
        b, day = r.body, r.day
        try:
            t0, t1 = (datetime.strptime(s(b, k), "%H:%M").time() for k in ("start_time", "end_time"))
        except ValueError:
            return None
        if day is None:
            return None
        start, end = datetime.combine(day, t0), datetime.combine(day, t1)
        if b.get("next_day") is True or end <= start:
            end += timedelta(days=1)
        rest = b.get("break_minutes")
        rest = rest if isinstance(rest, int) and 0 <= rest < (end - start).total_seconds() / 60 else 0
        return {
            "owner": r.owner_id,
            "start_at": start,
            "end_at": end,
            "break_minutes": rest,
            "content": s(b, "content"),
            "project": r.parent_id if self.rows["project"].get(r.parent_id) is not None and self.project_live(r.parent_id) else "",
            "task": s(b, "task_id"),
        }

    def overtime_action(self, r: LegacyRow, busy: dict[int, list]) -> tuple[str, str]:
        from app.services.overtime import MAX_HOURS

        if r.status == "已取消":
            return "archive", "已取消"
        spec = self.overtime_spec(r)
        if spec is None:
            return "archive", "日期或時間不完整"
        if spec["start_at"].date() < self.today:
            return "archive", "已經過去"
        p = self.user_plan(r.owner_id)
        if p["action"] == "skip":
            return "archive", f"{self.name(r.owner_id)} 不帶入"
        if spec["end_at"] - spec["start_at"] > timedelta(hours=MAX_HOURS):
            return "archive", f"超過 {MAX_HOURS} 小時，請重新登記"
        if p["action"] == "link" and any(a < spec["end_at"] and z > spec["start_at"] for a, z in busy.get(p.get("user_id") or 0, [])):
            return "archive", "PDM 已經有重疊的加班"
        return "import", ""

    def leave_action(self, r: LegacyRow, have: set[tuple[int, date]]) -> tuple[str, str]:
        if r.day is None:
            return "skip", "日期格式不正確"
        if r.day < self.today:
            return "skip", "已經過去"
        p = self.user_plan(r.owner_id)
        if p["action"] == "skip":
            return "skip", f"{self.name(r.owner_id)} 不帶入"
        if p["action"] == "link" and (p.get("user_id"), r.day) in have:
            return "skip", "PDM 已經有這天的請假"
        return "import", ""

    @staticmethod
    def holiday_action(r: LegacyRow, have: set[date]) -> tuple[str, str]:
        if r.day is None:
            return "skip", "日期格式不正確"
        if r.day.weekday() >= 5:
            return "skip", "週末本來就放假"
        return ("skip", "PDM 行事曆已經有這天") if r.day in have else ("import", "")

    def file_action(self, r: LegacyRow) -> tuple[str, str]:
        t = self.rows["task"].get(r.parent_id)
        if r.body.get("missing"):
            return "skip", "備份裡沒有這個檔案"
        if t is None or t.action == "skip":
            return "skip", "所屬的工作在舊系統已經刪除"
        return (t.action, t.reason) if t.action == "archive" else ("import", "")


def join_note(note: str, lines: list[str]) -> str:
    return "\n\n".join(x for x in (note, "【舊系統】\n" + "\n".join(dict.fromkeys(lines)) if lines else "") if x)


def _set(r: LegacyRow, action: str, reason: str = "", problem: str = "", notes: list[str] | None = None) -> None:
    r.action, r.reason, r.problem = action, reason, problem
    if list(r.notes or []) != (notes or []):
        r.notes = notes or []


def decide(ctx: Ctx) -> Ctx:
    """依目前的對應把每一筆歸類，並算出對帳與問題。"""
    db, rows = ctx.db, ctx.rows
    ctx.open_items = Counter()
    for lid, r in rows["project"].items():
        if r.reason == BROKEN:
            continue
        p = ctx.project_plan(lid)
        if p["action"] == "archive":
            _set(r, "archive", "專案已結案" if p.get("closed") else "選擇只封存")
            continue
        notes = []
        if ctx.user_plan(r.owner_id)["action"] == "skip":
            ctx.open_items[r.owner_id] += 1
            to = ctx.takes(r.owner_id)
            notes.append(f"原負責人 {ctx.name(r.owner_id)} 不帶入，" + (f"改由 {ctx.name(to)} 負責" if to else "請指定接手的人"))
        if p["action"] == "merge" and (x := ctx.projects.get(p.get("project_id") or 0)):
            notes.append(f"併入 PDM 專案 {x.code} {x.name}，名稱與負責人不變")
        elif (p.get("code") or "").strip() != s(r.body, "code"):
            notes.append(f"代號由 {s(r.body, 'code')} 改為 {p.get('code')}")
        _set(r, "import", "", ctx.project_problem(lid), notes)
    for kind, act, spec in (
        ("task", ctx.task_action, ctx.task_spec),
        ("issue", ctx.issue_action, ctx.issue_spec),
        ("form", ctx.form_action, ctx.form_spec),
    ):
        for r in rows[kind].values():
            if r.status in ("已刪除", "損壞"):
                continue
            action, reason = act(r)
            if action == "import" and r.status != "已完成" and ctx.user_plan(r.owner_id)["action"] == "skip" and r.owner_id in rows["user"]:
                ctx.open_items[r.owner_id] += 1
            _set(r, action, reason, "", spec(r)["notes"] if action == "import" else [])
    for r in rows["file"].values():
        _set(r, *ctx.file_action(r))
    busy: dict[int, list] = defaultdict(list)
    for uid, a, z in db.execute(
        select(Overtime.user_id, Overtime.start_at, Overtime.end_at).where(
            Overtime.end_at >= datetime.combine(ctx.today, datetime.min.time()), Overtime.status.in_(("pending", "approved"))
        )
    ):
        busy[uid].append((a, z))
    for r in rows["overtime"].values():
        if r.reason != BROKEN:
            action, reason = ctx.overtime_action(r, busy)
            _set(r, action, reason, "", ["改為待核准，由主管重新核准"] if action == "import" else [])
    away = {(u, d) for u, d in db.execute(select(LeaveDay.user_id, LeaveDay.day).where(LeaveDay.day >= ctx.today))}
    for r in rows["leave"].values():
        _set(r, *ctx.leave_action(r, away))
    off = set(db.scalars(select(CalendarDay.day)))
    for r in rows["holiday"].values():
        _set(r, *ctx.holiday_action(r, off))
    for r in rows["report"].values():
        if r.reason != BROKEN:
            _set(r, "archive", "舊週報")
    pdfs.decide(ctx)
    for lid, r in rows["user"].items():  # 最後才算人員：要先知道還有多少未完成的項目
        if r.reason == BROKEN:
            continue
        p = ctx.user_plan(lid)
        notes = ["舊系統的管理員，PDM 管理員權限請另外設定"] if r.body.get("admin") and p["action"] == "create" else []
        if p["action"] == "link" and (u := ctx.users.get(p.get("user_id") or 0)) and not u.is_active:
            notes.append(f"PDM 帳號 {u.username} 目前停用")
        if p["action"] == "create" and ctx.kept(p) is not None:
            notes.append("沿用試匯時的帳號，匯入時重新啟用")
        _set(r, "archive" if p["action"] == "skip" else "import", "只在封存顯示姓名" if p["action"] == "skip" else "", ctx.user_problem(lid), notes)
    ctx.imp.summary = {**(ctx.imp.summary or {}), "counts": reconcile(ctx), "problems": problems(ctx), "warnings": warnings(ctx)}
    db.flush()
    return ctx


# ---------------------------------------------------------------- 對帳


def reconcile(ctx: Ctx) -> list[dict]:
    """每一類的總數必須等於舊系統用 SQL 直接數出來的筆數。"""
    raw = (ctx.imp.summary or {}).get("raw", {})
    known = {
        "user": "users",
        "project": "projects",
        "issue": "issues",
        "form": "forms",
        "overtime": "overtime",
        "report": "reports",
        "file": "attachments",
        "pdf": "pdfs",
    }
    expect = {k: raw.get(v, 0) for k, v in known.items()}
    expect["task"] = raw.get("tasks", 0) + raw.get("deleted_tasks", 0)
    expect["other"] = sum(n for k, n in raw.items() if k not in RECORD_KIND and k not in ("users", "attachments", "pdfs"))
    out = []
    for kind, label in KIND_LABEL.items():
        rows = ctx.rows[kind].values()
        c = Counter(r.action for r in rows)
        total = len(rows)
        if not total and not expect.get(kind):
            continue
        want = expect.get(kind, total)  # 請假與假日存在人員與設定裡，沒有獨立的筆數
        out.append(
            {
                "kind": kind,
                "label": label,
                "expected": want,
                "total": total,
                "ok": want == total,
                "import": c["import"],
                "archive": c["archive"],
                "skip": c["skip"],
                "pending": c[""],
            }
        )
    return out


def problems(ctx: Ctx) -> dict[str, int]:
    return {k: n for k in ("user", "project") if (n := sum(bool(r.problem) for r in ctx.rows[k].values()))}


def warnings(ctx: Ctx) -> list[str]:
    out = []
    days = set((ctx.imp.summary or {}).get("workdays") or range(5))
    extra, less = sorted(days - set(range(5))), sorted(set(range(5)) - days)
    week = "一二三四五六日"
    if extra:
        out.append(f"舊系統把週{'、'.join(week[d] for d in extra)}也當成工作日；PDM 以週一到週五為準，補班請到工作行事曆設定")
    if less:
        out.append(f"舊系統的週{'、'.join(week[d] for d in less)}不是工作日；PDM 以週一到週五為準，請到工作行事曆設定放假日")
    years = Counter(r.day.year for r in ctx.rows["holiday"].values() if r.day and r.action == "import")
    for y, n in sorted(years.items()):
        if y >= ctx.today.year and n < 8:
            out.append(f"舊系統的 {y} 年只有 {n} 天平日假日，可能不完整，匯入後請到工作行事曆匯入國定假日")
    broken = sum(r.reason == BROKEN for k in ctx.rows for r in ctx.rows[k].values())
    if broken:
        out.append(f"有 {broken} 筆資料損壞無法讀取，已列在「不帶入」")
    lost = sum(bool(r.body.get("missing")) for k in ("file", "pdf") for r in ctx.rows[k].values())
    if lost:
        out.append(f"有 {lost} 個附件或 PDF 在備份裡找不到檔案")
    linked = [lid for lid in ctx.rows["user"] if ctx.user_plan(lid)["action"] == "link"]
    links = Counter(ctx.user_plan(lid).get("user_id") for lid in linked)
    for uid, n in links.items():
        if n > 1 and uid in ctx.users:
            out.append(f"有 {n} 個舊帳號對應到同一個 PDM 帳號 {ctx.users[uid].username}")
    mapped = (ctx.users.get(ctx.user_plan(lid).get("user_id") or 0) for lid in linked if ctx.rows["user"][lid].status == "使用中")
    off = [u.username for u in mapped if u is not None and not u.is_active]
    if off:
        out.append(f"{'、'.join(off)} 是停用的 PDM 帳號，匯入後仍不能登入；要使用請到「使用者」啟用")
    return out


def progress(ctx: Ctx) -> list[dict]:
    """進行中專案的新舊進度：舊系統用權重，PDM 用預估工時。"""
    by: dict[str, list[LegacyRow]] = defaultdict(list)
    for r in ctx.rows["task"].values():
        if r.status not in ("已取消", "已刪除", "損壞"):
            by[r.parent_id].append(r)
    issues: dict[str, int] = Counter()
    for r in ctx.rows["issue"].values():
        if r.action == "import" and (x := ctx.issue_spec(r)["project"]):
            issues[x] += 1
    out = []
    for lid, r in ctx.rows["project"].items():
        if r.action != "import":
            continue
        tasks = by.get(lid, [])
        weigh = [t for t in tasks if t.body.get("milestone") is not True]
        total = sum(num(t.body.get("weight")) for t in weigh)
        old = round(sum(num(t.body.get("weight")) for t in weigh if t.status == "已完成"), 1) if weigh and abs(total - 100) <= 0.001 else None
        hours = [(work_tasks.DEFAULT_HOURS if (h := ctx.task_spec(t)["hours"]) is None else h, t.status == "已完成") for t in tasks]
        full = sum(h for h, _ in hours) + issues[lid] * work_tasks.DEFAULT_HOURS
        new = round(sum(h for h, d in hours if d) / full * 100, 1) if full else None
        out.append(
            {
                "legacy_id": lid,
                "title": r.title,
                "tasks": len(tasks),
                "done": sum(t.status == "已完成" for t in tasks),
                "issues": issues[lid],
                "old": old,
                "new": new,
                "merge": ctx.project_plan(lid)["action"] == "merge",
            }
        )
    return out

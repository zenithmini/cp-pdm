"""產生舊專案管理系統（campower-rd-ms）的備份 ZIP（P108 測試用）。

資料表、欄位與檔案位置照舊系統原始程式的 Store、Knowledge 與 backup()；另以舊系統實際執行產生的備份核對過。
"""

import hashlib
import io
import json
import sqlite3
import tempfile
import zipfile
from datetime import date, timedelta
from pathlib import Path

STAMP = "2026-12-08T10:00:00+08:00"
SECRET = "pbkdf2$SHOULD-NEVER-BE-READ"

DB = """
CREATE TABLE users(id TEXT PRIMARY KEY, body TEXT NOT NULL, password TEXT NOT NULL, version INTEGER NOT NULL);
CREATE TABLE records(kind TEXT NOT NULL,id TEXT NOT NULL,body TEXT NOT NULL,version INTEGER NOT NULL,PRIMARY KEY(kind,id));
CREATE TABLE events(seq INTEGER PRIMARY KEY AUTOINCREMENT,at TEXT NOT NULL,actor TEXT NOT NULL,kind TEXT NOT NULL,
  id TEXT NOT NULL,action TEXT NOT NULL,body TEXT NOT NULL);
CREATE TABLE sessions(token TEXT PRIMARY KEY,user_id TEXT NOT NULL,csrf TEXT NOT NULL,expires REAL NOT NULL);
CREATE TABLE settings(id INTEGER PRIMARY KEY CHECK(id=1),body TEXT NOT NULL,version INTEGER NOT NULL);
CREATE TABLE gantt_orders(scope TEXT PRIMARY KEY,ids TEXT NOT NULL,version INTEGER NOT NULL);
CREATE TABLE deleted_reports(id TEXT PRIMARY KEY,deleted_at TEXT NOT NULL,deleted_by TEXT NOT NULL);
CREATE TABLE attachments(id TEXT PRIMARY KEY,task_id TEXT NOT NULL,name TEXT NOT NULL,size INTEGER NOT NULL,actor TEXT NOT NULL,at TEXT NOT NULL);
"""
KB = """
CREATE TABLE documents(id TEXT PRIMARY KEY,sha256 TEXT UNIQUE NOT NULL,body TEXT NOT NULL,version INTEGER NOT NULL);
CREATE TABLE chunks(id INTEGER PRIMARY KEY,doc_id TEXT NOT NULL,page INTEGER NOT NULL,text TEXT NOT NULL);
"""


def pdf_bytes(*pages: str) -> bytes:
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, invariant=1)
    for text in pages:
        for i, line in enumerate(text.split("\n")):
            c.drawString(60, 760 - 18 * i, line)
        c.showPage()
    c.save()
    return buf.getvalue()


class Old:
    def __init__(self, today: date):
        self.today = today
        self.users: dict[str, tuple[dict, int]] = {}
        self.records: list[tuple[str, str, object, int]] = []
        self.files: list[tuple[str, str, str, bytes | None, str]] = []
        self.pdfs: list[tuple[str, dict, bytes | None, list[str]]] = []
        self.settings = {
            "company": "CAMPOWER",
            "holidays": [],
            "workdays": [0, 1, 2, 3, 4],
            "workload_enabled": True,
            "leave_enabled": True,
            "backup_path": "D:\\backup",
            "created_at": STAMP,
        }

    def d(self, n: int) -> str:
        return (self.today + timedelta(days=n)).isoformat()

    def user(self, uid: str, name: str, username: str | None = None, role: str = "工程師", **kw) -> str:
        self.users[uid] = (
            {
                "name": name,
                "username": username or uid,
                "job_title": "機構工程師",
                "role": role,
                "admin": False,
                "active": True,
                "capacity": 8,
                "leave": [],
                "created_at": STAMP,
                **kw,
            },
            1,
        )
        return uid

    def rec(self, kind: str, rid: str, body: dict, version: int = 1) -> str:
        self.records.append((kind, rid, {"created_at": STAMP, "updated_at": STAMP, **body, "id": rid, "version": version}, version))
        return rid

    def project(self, rid: str, code: str, owner: str, **kw) -> str:
        return self.rec(
            "projects",
            rid,
            {
                "name": f"專案{code}",
                "code": code,
                "owner_id": owner,
                "start": self.d(-60),
                "end": self.d(60),
                "stage": "細部設計",
                "priority": "一般",
                "description": "",
                "status": "進行中",
                **kw,
            },
        )

    def task(self, rid: str, name: str, project: str, owner: str, **kw) -> str:
        return self.rec(
            "tasks",
            rid,
            {
                "name": name,
                "project_id": project,
                "owner_id": owner,
                "collaborators": [],
                "stage": "細部設計",
                "start": self.d(-5),
                "end": self.d(5),
                "hours": 8,
                "allocations": {},
                "weight": 0,
                "dependencies": [],
                "lag": 0,
                "reviewer_id": "",
                "milestone": False,
                "priority": "一般",
                "status": "進行中",
                "blocked": "",
                "note": "",
                **kw,
            },
        )

    def issue(self, rid: str, name: str, task: str, owner: str, **kw) -> str:
        return self.rec(
            "issues",
            rid,
            {
                "name": name,
                "task_id": task,
                "owner_id": owner,
                "end": self.d(7),
                "severity": "一般",
                "status": "改善中",
                "cause": "",
                "solution": "",
                "verification": "",
                **kw,
            },
        )

    def form(self, rid: str, code: str, project: str, author: str, **kw) -> str:
        return self.rec(
            "forms",
            rid,
            {
                "code": code,
                "title": f"設變{code}",
                "project_id": project,
                "author_id": author,
                "type": "設計變更單",
                "date": self.d(-3),
                "model": "RT-250",
                "part_no": "",
                "drawing_no": "",
                "revision_before": "A",
                "revision_after": "B",
                "reason": "剛性不足",
                "before": "20",
                "after": "25",
                "impact": "",
                "verification": "",
                "reference": "",
                "notes": "",
                "status": "草稿",
                "paper_status": "待紙本確認",
                **kw,
            },
        )

    def overtime(self, rid: str, user: str, day: str, **kw) -> str:
        return self.rec(
            "overtime",
            rid,
            {
                "user_id": user,
                "date": day,
                "start_time": "18:00",
                "end_time": "21:00",
                "next_day": False,
                "break_minutes": 30,
                "project_id": "",
                "task_id": "",
                "content": "趕圖",
                "status": "規劃中",
                "paper_status": "待紙本確認",
                "planned_minutes": 150,
                **kw,
            },
        )

    def report(self, rid: str, user: str = "", **kw) -> str:
        return self.rec(
            "reports",
            rid,
            {
                "title": "週報",
                "user_id": user,
                "period_start": f"{self.d(-9)}T16:00:00+08:00",
                "cutoff": f"{self.d(-2)}T16:00:00+08:00",
                "status": "已定稿",
                "automatic": True,
                "note": "",
                "projects": [],
                "completed": [],
                "ongoing": [],
                "overdue": [],
                "blocked": [],
                "next": [],
                "stale": [],
                **kw,
            },
        )

    def attach(self, fid: str, task: str, name: str, raw: bytes | None, by: str) -> str:
        """raw 給 None 時，資料庫有登記但備份裡沒有檔案。"""
        self.files.append((fid, task, name, raw, by))
        return fid

    def pdf(self, did: str, filename: str, *pages: str, raw: bytes | None = b"", **kw) -> str:
        data = pdf_bytes(*pages) if raw == b"" else raw
        body = {
            "filename": filename,
            "title": filename.rsplit(".", 1)[0],
            "category": "其他",
            "system": "未確認",
            "standard_code": "",
            "edition": "",
            "scope": "",
            "status": "active",
            "pages": len(pages),
            "empty_pages": [i for i, t in enumerate(pages, 1) if len(t.strip()) < 20],
            "uploaded_at": STAMP,
            **kw,
        }
        self.pdfs.append((did, body, data, list(pages)))
        return did

    def build(self, path: Path, *, drop: str = "") -> Path:
        dump = lambda v: v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)  # noqa: E731
        with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            db = sqlite3.connect(Path(tmp) / "campower.db")
            db.executescript(DB)
            db.executemany("INSERT INTO users VALUES(?,?,?,?)", [(k, dump(b), SECRET, v) for k, (b, v) in self.users.items()])
            db.executemany("INSERT INTO records VALUES(?,?,?,?)", [(k, i, dump(b), v) for k, i, b, v in self.records])
            db.execute("INSERT INTO settings VALUES(1,?,1)", (dump(self.settings),))
            db.execute("INSERT INTO events(at,actor,kind,id,action,body) VALUES(?,?,?,?,?,?)", (STAMP, "system", "tasks", "x", "更新", "{}"))
            db.executemany("INSERT INTO attachments VALUES(?,?,?,?,?,?)", [(i, t, n, len(raw or b""), by, STAMP) for i, t, n, raw, by in self.files])
            if drop:
                db.execute(f"DROP TABLE {drop}")
            db.commit()
            db.close()
            z.write(Path(tmp) / "campower.db", "campower.db")
            for i, _, _, raw, _ in self.files:
                if raw is not None:
                    z.writestr(f"attachments/{i}", raw)
            kb = sqlite3.connect(Path(tmp) / "knowledge.db")
            kb.executescript(KB)
            for did, body, raw, pages in self.pdfs:
                kb.execute(
                    "INSERT INTO documents VALUES(?,?,?,1)", (did, hashlib.sha256(raw if raw is not None else did.encode()).hexdigest(), dump(body))
                )
                kb.executemany("INSERT INTO chunks(doc_id,page,text) VALUES(?,?,?)", [(did, i, t) for i, t in enumerate(pages, 1) if t])
                if raw is not None:
                    z.writestr(f"knowledge/originals/{did}.pdf", raw)
            kb.commit()
            kb.close()
            z.write(Path(tmp) / "knowledge.db", "knowledge/knowledge.db")
            z.writestr("manifest.json", json.dumps({"version": 2, "created_at": STAMP, "knowledge_included": True}))
        return path


def sample(today: date) -> Old:
    """一份包含各種情況的備份。"""
    o = Old(today)
    o.user("u-mgr", "林主管", "mgr", role="主管", admin=True)
    o.user("u-ann", "陳安", "ann", leave=[o.d(3), o.d(-20)])
    o.user("u-ben", "吳本", "ben.wu")
    o.user("u-gone", "離職員", "gone", active=False)
    o.settings["holidays"] = [o.d(9), o.d(10), o.d(-300)]  # 五（帶入）、六（不帶入）、已過（帶入）
    o.project("p1", "RT-250", "u-ann", description="客戶指定交期")
    o.project("p2", "SH-100", "u-ben", status="暫停")
    o.project("p3", "RT-170", "u-gone", status="已結案", end=o.d(-90))
    o.task(
        "t1",
        "需求規格確認",
        "p1",
        "u-gone",
        stage="需求確認",
        status="已完成",
        completed_at=f"{o.d(-30)}T09:00:00+08:00",
        weight=40,
        start=o.d(-50),
        end=o.d(-31),
    )
    o.task(
        "t2",
        "心軸設計",
        "p1",
        "u-ann",
        collaborators=["u-ben", "u-gone"],
        dependencies=["t1"],
        weight=60,
        start=o.d(-20),
        end=o.d(-2),
        hours=24,
        blocked="等軸承交期",
        note="依 RT250-1001 修改",
    )
    o.task("t3", "送審圖面", "p1", "u-ben", status="待審查", reviewer_id="u-ann", priority="急件", stage="圖面發行", dependencies=["t2"], lag=1)
    o.task("t4", "試車", "p1", "u-ann", milestone=True, status="未開始", stage="設計驗證", start=o.d(30), end=o.d(30), hours=0)
    o.task("t5", "暫停中的工作", "p2", "u-ben", status="未開始")
    o.task("t6", "取消的", "p2", "u-ben", status="已取消")
    o.task("t7", "舊案設計", "p3", "u-gone", status="已完成")
    o.task("t8", "整理規範", "", "u-ann", start="", end="")
    o.task("t9", "非專案已完成", "", "u-ann", status="已完成")
    o.rec("deleted_tasks", "t0", {"name": "刪掉的", "project_id": "p1", "owner_id": "u-ann", "status": "進行中", "deleted_at": STAMP})
    o.issue("i1", "背隙過大", "t2", "u-ann", severity="重大", cause="預壓不足", solution="重磨凸輪")
    o.issue("i2", "漏油", "t7", "u-gone", status="已結案", verification="已確認")
    o.form("f1", "EC-1", "p1", "u-ann", drawing_no="RT250-1001")
    o.form("f2", "EC-2", "p1", "u-ben", status="待紙本簽核")
    o.form("f3", "EC-3", "p3", "u-gone", status="待紙本簽核", paper_status="紙本已確認")
    o.form("f4", "EC-4", "", "u-ben", status="已作廢")
    o.overtime("o1", "u-ann", o.d(2), project_id="p1", task_id="t2")
    o.overtime("o2", "u-ben", o.d(3), start_time="20:00", end_time="01:00", next_day=True)
    o.overtime("o3", "u-ann", o.d(-6))
    o.report("r1", note="請注意交期")
    o.report("r2", "u-ann")
    o.report("r3", "u-ben", status="草稿")
    o.attach("a1", "t2", "心軸檢討.txt", "軸承配合".encode(), "u-ann")
    o.attach("a2", "t7", "舊圖.txt", b"old", "u-gone")
    o.attach("a3", "t0", "刪掉的.txt", b"x", "u-ann")
    o.attach("a4", "t2", "遺失.txt", None, "u-ann")
    o.pdf("k1", "ISO 230-2-2006.pdf", "ISO 230-2:2006 Test code for machine tools", system="ISO", category="設計規範")
    o.pdf("k2", "ISO 230-2-2014.pdf", "ISO 230-2:2014 Test code for machine tools", system="ISO", category="設計規範")
    o.pdf("k3", "NSK catalog.pdf", "NSK Rolling Bearings Catalog E1102", system="原廠資料", category="零件型錄")
    o.pdf("k4", "scan0001.pdf", "", "", status="pending")
    o.pdf("k5", "設變紀錄2023.pdf", "Engineering change records of 2023", category="設變紀錄", system="公司規範")
    return o

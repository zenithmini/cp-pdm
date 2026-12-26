# ruff: noqa: E501
"""P73 大量資料產生工具：在空的測試資料庫建立接近實務規模的資料，給 perf_bench 量測效能。

    python -m app.tools.perf_seed --docs 100000 --versions-per-doc 5 --users 60 --projects 40 --reset

- 只寫入名稱含「perf」的資料庫（Postgres 資料庫名稱或 sqlite 檔名），避免誤寫正式資料。
- --reset 會清空整個資料庫（Postgres 重建 public schema；sqlite 刪除檔案）再建立資料表。
- 只建立資料列：版次的檔案用假的 sha256，不寫實際檔案，下載與預覽不能用。
- 名稱貼近機械設計實務：轉台（RT）、搖擺頭（SW）機種，零件名稱用主殼、蝸桿、軸承座等組合。
"""

from __future__ import annotations

import argparse
import hashlib
import random
import sys
import time
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, insert, select, text
from sqlalchemy.engine import Connection

PARTS = ["主殼", "蓋板", "蝸桿", "蝸輪", "主軸", "軸承座", "底座", "夾緊環", "油封座", "馬達座", "編碼器座", "分度盤", "搖擺座", "滾齒凸輪", "從動盤", "滾子軸", "迴轉台面", "尾座", "支撐架", "端蓋",
         "隔環", "墊片", "固定塊", "油環溝蓋", "冷卻水套", "煞車盤", "氣壓缸座", "感測器支架", "防塵蓋", "配線板"]
SUFFIX = ["", "（左）", "（右）", "A 型", "B 型", "加長型", "改良型", "重負荷型"]
SPEC_TITLES = ["設計規範", "加工標準", "熱處理規範", "檢驗基準", "組裝作業標準", "潤滑規範", "包裝規範"]
FORM_TITLES = ["設計變更單", "試作申請表", "檢驗紀錄表", "外包加工單", "出圖申請單"]
EXT = {"model_3d": ".SLDPRT", "drawing_2d": ".SLDDRW", "standard": ".pdf", "form": ".xlsx", "other": ".pdf"}
DEPTS = ["機構課", "電控課", "品保課", "生管課", "製造課", "研發部"]
AUDIT_ACTIONS = ["login", "document_download", "document_view", "document_checkin", "document_checkout", "document_create", "review_approve", "bom_update"]
FIRST = "陳林黃張李王吳劉蔡楊許鄭謝郭洪曾邱廖賴周"
GIVEN = ["志明", "淑芬", "建宏", "雅婷", "俊傑", "美玲", "家豪", "怡君", "冠宇", "佩珊", "宗翰", "欣怡", "承恩", "詩涵", "柏翰"]

BATCH = 5000


def _now() -> datetime:
    return datetime.now(UTC)


class Seeder:
    def __init__(self, conn: Connection, args, out=print):
        from app import models as m

        self.m = m
        self.conn = conn
        self.a = args
        self.r = random.Random(args.seed)
        self.out = out
        self.start = _now() - timedelta(days=365 * 3)
        self.counts: dict[str, int] = {}

    # ------------------------------------------------------------ 共用
    def when(self, lo: float = 0.0, hi: float = 1.0) -> datetime:
        span = (_now() - self.start).total_seconds()
        return self.start + timedelta(seconds=span * (lo + (hi - lo) * self.r.random()))

    def next_id(self, table) -> int:
        return (self.conn.scalar(select(func.max(table.c.id))) or 0) + 1

    def put(self, model, rows, label: str | None = None) -> None:
        t = model.__table__ if hasattr(model, "__table__") else model
        label = label or t.name
        t0 = time.time()
        n = 0
        buf = []
        for row in rows:
            buf.append(row)
            if len(buf) >= BATCH:
                self.conn.execute(insert(t), buf)
                n += len(buf)
                buf = []
                self.out(f"  {label}: {n:,}", end="\r")
        if buf:
            self.conn.execute(insert(t), buf)
            n += len(buf)
        self.counts[label] = self.counts.get(label, 0) + n
        self.out(f"  {label}: {n:,}（{time.time() - t0:.1f} 秒）")

    # ------------------------------------------------------------ 資料
    def run(self) -> dict[str, int]:
        m, a, r = self.m, self.a, self.r
        from app.security import hash_password

        pw = hash_password("password123")
        # 使用者與群組
        uid0 = self.next_id(m.User.__table__)
        users = []
        for i in range(a.users):
            name = r.choice(FIRST) + r.choice(GIVEN)
            role = m.Role.admin if i < 2 else (m.Role.viewer if i % 9 == 8 else m.Role.engineer)
            users.append({"id": uid0 + i, "username": f"perf{i:03d}", "display_name": f"{name}{i:03d}", "password_hash": pw, "role": role,
                          "email": f"perf{i:03d}@example.com", "department": DEPTS[i % len(DEPTS)], "created_at": self.when(0, 0.1)})
        self.put(m.User, users)
        self.user_ids = [u["id"] for u in users]
        self.engineers = [u["id"] for u in users if u["role"] == m.Role.engineer]
        gid0 = self.next_id(m.Group.__table__)
        groups = [{"id": gid0 + i, "name": f"{d}審核"} for i, d in enumerate(DEPTS)]
        self.put(m.Group, groups)
        self.put(m.Base.metadata.tables["group_members"], ({"group_id": gid0 + (i % len(DEPTS)), "user_id": u} for i, u in enumerate(self.user_ids)))
        self.group_ids = [g["id"] for g in groups]
        # 機種專案與分類
        pid0 = self.next_id(m.Project.__table__)
        projects = []
        for i in range(a.projects):
            kind = "RT" if i % 3 else "SW"
            projects.append({"id": pid0 + i, "code": f"{kind}{100 + i * 10}", "name": f"{'轉台' if kind == 'RT' else '搖擺頭'} {100 + i * 10}", "created_at": self.when(0, 0.3)})
        self.put(m.Project, projects)
        self.project_ids = [p["id"] for p in projects]
        cid0 = self.next_id(m.Category.__table__)
        cats = [{"id": cid0 + i, "name": n, "parent_id": None} for i, n in enumerate(["機構", "電控", "外購", "治具", "規範"])]
        self.put(m.Category, cats)
        self.cat_ids = [c["id"] for c in cats]
        self.documents()
        self.items_and_bom()
        self.parts()
        self.reviews()
        self.changes()
        self.field_reports()
        self.work_tasks()
        self.notifications()
        self.audit()
        return self.counts

    def documents(self) -> None:
        m, a, r = self.m, self.a, self.r
        did0 = self.next_id(m.Document.__table__)
        vid0 = self.next_id(m.DocumentVersion.__table__)
        fid0 = self.next_id(m.FileObject.__table__)
        n = a.docs
        types = []
        # 3D 與 2D 成對（同圖號），其餘為規範、表單
        pairs = int(n * 0.42)
        for i in range(pairs):
            types += [("model_3d", i), ("drawing_2d", i)]
        rest = n - len(types)
        for i in range(rest):
            types.append(("standard" if i % 3 else "form", pairs + i))
        types = types[:n]
        docs, versions, files = [], [], []
        self.doc_meta = []  # (doc_id, doc_type, project_id, latest_version_id, released, doc_number)
        vid = vid0
        fid = fid0
        for k, (dt, num) in enumerate(types):
            did = did0 + k
            proj = self.project_ids[num % len(self.project_ids)]
            created = self.when(0.02, 0.9)
            if dt in ("model_3d", "drawing_2d"):
                body = f"RSH{(num // 100) % 1000:03d}A{num % 100:02d}{num // 100000:02d}"
                title = r.choice(PARTS) + r.choice(SUFFIX)
                rin = True
            elif dt == "standard":
                body = f"STD-{num:06d}"
                title = r.choice(SPEC_TITLES) + f"（{r.choice(PARTS)}）"
                rin = False
            else:
                body = f"FRM-{num:06d}"
                title = r.choice(FORM_TITLES)
                rin = False
            nv = max(1, min(12, int(r.expovariate(1 / a.versions_per_doc)) + 1))
            released_any = r.random() < 0.7
            owner = r.choice(self.engineers)
            t = created
            last_vid = None
            released = False
            for j in range(nv):
                t = t + timedelta(days=r.randint(1, 60))
                if t > _now():
                    t = _now() - timedelta(minutes=r.randint(1, 10000))
                rev = f"{j // 3:02d}" if dt in ("model_3d", "drawing_2d") else chr(65 + j // 3)
                iteration = j % 3 + 1
                rel = released_any and iteration == 3 or (released_any and j == nv - 1)
                sha = hashlib.sha256(f"perf-{did}-{j}".encode()).hexdigest()
                files.append({"id": fid, "sha256": sha, "size": r.randint(20_000, 30_000_000), "storage_key": f"perf/{sha[:2]}/{sha}", "preview_status": "none", "created_at": t})
                versions.append({"id": vid, "document_id": did, "revision": rev, "iteration": iteration, "file_id": fid, "filename": f"{body}{rev if rin else ''} {title}{EXT[dt]}",
                                 "content_type": "application/octet-stream", "comment": r.choice(["", "修改尺寸", "加工註記", "依 ECN 修正", "新增倒角"]), "released_at": t if rel else None,
                                 "released_by_id": owner if rel else None, "created_by_id": owner, "created_at": t})
                released = released or rel
                last_vid = vid
                vid += 1
                fid += 1
            doc = {"id": did, "doc_number": body, "revision_in_number": rin, "title": title, "doc_type": getattr(m.DocType, dt),
                   "state": m.DocState.released if released else m.DocState.in_work, "description": f"{title}，{r.choice(['四軸轉台', '五軸轉台', '搖擺頭'])}用",
                   "attributes": {"材質": r.choice(["S45C", "SCM440", "FC300", "AL6061", "SUS304"])}, "project_id": proj, "category_id": r.choice(self.cat_ids),
                   "created_by_id": owner, "created_at": created, "updated_at": t, "review_months": None, "review_due": None, "review_owner_id": None}
            if dt == "standard":
                doc["review_months"] = 24
                doc["review_due"] = (t + timedelta(days=730)).date()
                doc["review_owner_id"] = owner
            docs.append(doc)
            self.doc_meta.append((did, dt, proj, last_vid, released, doc["doc_number"]))
            if len(versions) >= BATCH * 4:
                self.put(m.FileObject, files, "file_objects")
                self.put(m.Document, docs, "documents")
                self.put(m.DocumentVersion, versions, "document_versions")
                docs, versions, files = [], [], []
        self.put(m.FileObject, files, "file_objects")
        self.put(m.Document, docs, "documents")
        self.put(m.DocumentVersion, versions, "document_versions")
        # 簽出 2%
        picked = r.sample(self.doc_meta, max(1, len(self.doc_meta) // 50))
        self.put(m.CheckOut, ({"document_id": d[0], "user_id": r.choice(self.engineers), "checked_out_at": self.when(0.95, 1)} for d in picked))
        # 內容文字：10% 的規範與圖面最新版
        pages = []
        pid = self.next_id(m.VersionPage.__table__)
        for d in self.doc_meta:
            if r.random() < 0.1:
                for p in (1, 2):
                    words = " ".join(r.choice(PARTS + SPEC_TITLES + ["公差 ±0.01", "表面粗度 Ra0.8", "硬度 HRC58", "預壓", "背隙 10 秒"]) for _ in range(60))
                    pages.append({"id": pid, "version_id": d[3], "page": p, "text": words, "ocr": False})
                    pid += 1
        self.put(m.VersionPage, pages)
        # 定期複審紀錄：規範各一筆
        self.put(m.PeriodicReview, ({"document_id": d[0], "result": "ok", "user_id": r.choice(self.engineers), "created_at": self.when(0.5, 0.9)} for d in self.doc_meta if d[1] == "standard"),
                 "document_periodic_reviews")

    def items_and_bom(self) -> None:
        m, r = self.m, self.r
        models = [d for d in self.doc_meta if d[1] == "model_3d"]
        iid0 = self.next_id(m.Item.__table__)
        items = []
        for k, d in enumerate(models[: int(len(models) * 0.8)]):
            # 自製件料號 = 3D 圖號主體（與 BOM 使用統計的鍵相同）
            items.append({"id": iid0 + k, "number": d[5], "name": r.choice(PARTS), "material": r.choice(["S45C", "SCM440", "FC300"]), "status": m.ItemStatus.active,
                          "created_by_id": r.choice(self.engineers), "created_at": self.when(0.1, 0.9)})
        self.put(m.Item, items)
        # BOM：每個機種挑一個頂層，3～4 層，每層 4～8 個子件
        by_proj: dict[int, list] = {}
        for d in models:
            by_proj.setdefault(d[2], []).append(d)
        lines = []
        lid = self.next_id(m.BomLine.__table__)
        self.top_docs = []
        for proj, ds in by_proj.items():
            pool = ds[:]
            r.shuffle(pool)
            if len(pool) < 10:
                continue
            top = pool.pop()
            self.top_docs.append(top[0])
            frontier = [(top, 0)]
            while frontier and pool:
                parent, depth = frontier.pop(0)
                for ln in range(r.randint(4, 8)):
                    if not pool:
                        break
                    child = pool.pop()
                    lines.append({"id": lid, "version_id": parent[3], "line_no": ln + 1, "find_no": str(ln + 1), "quantity": r.choice([1, 1, 2, 4]), "unit": "PCS",
                                  "child_document_id": child[0], "raw_number": "", "raw_name": "", "note": "", "source": "manual"})
                    lid += 1
                    if depth < 3:
                        frontier.append((child, depth + 1))
        self.put(m.BomLine, lines)

    def parts(self) -> None:
        m, a, r = self.m, self.a, self.r
        vid0 = self.next_id(m.Vendor.__table__)
        vendors = [{"id": vid0 + i, "code": f"V{i:03d}", "name": n} for i, n in enumerate(["THK", "NSK", "HIWIN", "SKF", "SMC", "MISUMI", "NOK", "FANUC", "上銀", "直得"])]
        self.put(m.Vendor, vendors)
        n = max(10, a.docs // 5)
        pid0 = self.next_id(m.PurchasedPart.__table__)
        kinds = [("滾珠螺桿", "BNK"), ("線性滑軌", "HSR"), ("角接觸軸承", "7014"), ("交叉滾子軸承", "RU"), ("油封", "TC"), ("O 型環", "P"), ("氣壓缸", "CDQ2"), ("伺服馬達", "αiF")]
        self.put(m.PurchasedPart, ({"id": pid0 + i, "part_number": f"PP{i:07d}", "name": (k := r.choice(kinds))[0], "model_no": f"{k[1]}{r.randint(10, 999)}-{r.randint(1, 99)}",
                                    "vendor_id": r.choice(vendors)["id"], "created_by_id": r.choice(self.engineers), "created_at": self.when(0, 0.9)} for i in range(n)))

    def reviews(self) -> None:
        m, a, r = self.m, self.a, self.r
        n = max(10, a.docs // 20)
        rid0 = self.next_id(m.ReviewRequest.__table__)
        sid0 = self.next_id(m.ReviewStep.__table__)
        reqs, steps, sgroups, ritems = [], [], [], []
        sgid = self.next_id(m.ReviewStepGroup.__table__)
        riid = self.next_id(m.ReviewItem.__table__)
        released = [d for d in self.doc_meta if d[4]]
        for i in range(n):
            rid = rid0 + i
            open_ = i >= n - max(5, n // 20)
            st = m.ReviewStatus.in_progress if open_ else r.choice([m.ReviewStatus.approved] * 8 + [m.ReviewStatus.rejected, m.ReviewStatus.returned])
            t = self.when(0.9 if open_ else 0.05, 1 if open_ else 0.95)
            reqs.append({"id": rid, "number": f"RV{i:06d}", "kind": m.ReviewKind.release, "title": f"發行 {r.choice(PARTS)}", "status": st, "current_step": 1 if open_ else 2,
                         "submitted_by_id": r.choice(self.engineers), "created_at": t, "closed_at": None if open_ else t + timedelta(days=r.randint(1, 10)), "template_name": "預設流程"})
            for o in range(2):
                sid = sid0 + i * 2 + o
                sst = (m.StepStatus.approved if o == 0 else m.StepStatus.active) if open_ else m.StepStatus.approved
                steps.append({"id": sid, "request_id": rid, "order": o, "name": ["設計審查", "主管核准"][o], "status": sst, "round": 0})
                sgroups.append({"id": sgid, "step_id": sid, "group_id": r.choice(self.group_ids), "mode": m.StepMode.any})
                sgid += 1
            for d in r.sample(released, min(len(released), r.randint(1, 4))):
                ritems.append({"id": riid, "request_id": rid, "document_id": d[0], "version_id": d[3]})
                riid += 1
        self.put(m.ReviewRequest, reqs)
        self.put(m.ReviewStep, steps)
        self.put(m.ReviewStepGroup, sgroups)
        self.put(m.ReviewItem, ritems)

    def changes(self) -> None:
        m, a, r = self.m, self.a, self.r
        n = max(5, a.docs // 50)
        eid0 = self.next_id(m.ChangeRequest.__table__)
        self.put(m.ChangeRequest, ({"id": eid0 + i, "number": f"ECR{i:06d}", "title": f"{r.choice(PARTS)}{r.choice(['干涉修正', '加工改善', '降低成本', '強度不足'])}",
                                    "reason": "現場回饋", "status": r.choice(list(m.ECRStatus)), "priority": r.choice(["normal", "high", "low"]), "project_id": r.choice(self.project_ids),
                                    "raised_by_id": r.choice(self.engineers), "created_at": (t := self.when(0.05, 1)), "updated_at": t} for i in range(n)))
        nid0 = self.next_id(m.ChangeNotice.__table__)
        self.put(m.ChangeNotice, ({"id": nid0 + i, "number": f"ECN{i:06d}", "ecr_id": eid0 + i, "title": f"ECN {i}", "status": r.choice(list(m.ECNStatus)),
                                   "created_by_id": r.choice(self.engineers), "created_at": self.when(0.05, 1)} for i in range(n // 2)))

    def field_reports(self) -> None:
        m, a, r = self.m, self.a, self.r
        n = max(5, a.docs // 30)
        fid0 = self.next_id(m.FieldReport.__table__)
        released = [d for d in self.doc_meta if d[4]] or self.doc_meta
        rows = []
        for i in range(n):
            d = r.choice(released)
            rows.append({"id": fid0 + i, "number": f"FR{i:06d}", "document_id": d[0], "version_id": d[3], "category": r.choice(["dimension", "assembly", "other"]),
                         "description": f"{r.choice(PARTS)}組裝{r.choice(['干涉', '尺寸不符', '孔位偏移'])}", "reporter_name": "現場", "status": r.choice(["open", "open", "resolved", "closed"]),
                         "assignee_id": r.choice(self.engineers), "track_token": hashlib.md5(f"fr{i}".encode()).hexdigest(), "created_at": (t := self.when(0.3, 1)), "updated_at": t})
        self.put(m.FieldReport, rows)
        did0 = self.next_id(m.Deliverable.__table__)
        self.put(m.Deliverable, ({"id": did0 + i, "project_id": r.choice(self.project_ids), "title": f"{r.choice(PARTS)}圖面", "created_by_id": r.choice(self.engineers),
                                  "owner_id": r.choice(self.engineers), "due_date": (self.when(0.8, 1) + timedelta(days=60)).date(), "created_at": self.when(0.5, 1)} for i in range(n)))

    def work_tasks(self) -> None:
        """P105：每個專案 20 項工作，一半連結圖面，部分有前置工作。"""
        m, r = self.m, self.r
        tid0, tasks, links, deps = self.next_id(m.WorkTask.__table__), [], [], []
        lid = self.next_id(m.WorkTaskDocument.__table__)
        for pid in self.project_ids:
            for k in range(20):
                i = tid0 + len(tasks)
                due = (self.when(0.7, 1) + timedelta(days=60)).date()
                done = k < 8
                tasks.append({"id": i, "project_id": pid, "stage": ["方案設計", "細部設計", "圖面發行"][k // 7], "title": f"{r.choice(PARTS)}設計 {k}", "note": "",
                              "owner_id": r.choice(self.engineers), "assigned_by_id": self.engineers[0], "start_date": due - timedelta(days=9), "due_date": due,
                              "hours": r.choice([None, 8, 16, 40]), "priority": "normal", "status": "done" if done else "not_started", "blocked": "",
                              "completed_at": self.when(0.8, 1) if done else None})
                if k % 2:
                    links.append({"id": lid + len(links), "task_id": i, "document_id": r.choice(self.doc_meta)[0], "reference": False})
                if k % 4 == 3:
                    deps.append({"task_id": i, "depends_on_id": i - 1})
        self.put(m.WorkTask, tasks)
        self.put(m.WorkTaskDocument, links)
        self.put(m.work_task_dependencies, deps)

    def notifications(self) -> None:
        m, a, r = self.m, self.a, self.r
        nid = self.next_id(m.Notification.__table__)

        def gen():
            k = nid
            for u in self.user_ids:
                for _ in range(a.notifications_per_user):
                    t = self.when(0.2, 1)
                    yield {"id": k, "user_id": u, "title": r.choice(["請審核：發行", "文件已發行", "ECR 已核准", "交付項目即將到期", "現場回報"]) + f" {r.choice(PARTS)}",
                           "body": "", "link": "/reviews", "read_at": None if r.random() < 0.05 else t + timedelta(hours=2), "created_at": t}
                    k += 1

        self.put(m.Notification, gen())

    def audit(self) -> None:
        m, a, r = self.m, self.a, self.r
        aid = self.next_id(m.AuditLog.__table__)
        doc_ids = [d[0] for d in self.doc_meta]

        def gen():
            k = aid
            for _ in range(a.audit):
                act = r.choice(AUDIT_ACTIONS)
                u = r.choice(self.user_ids)
                if act == "login":
                    row = {"user_id": u, "action": act, "entity_type": "user", "entity_id": u, "detail": {"ip": "10.0.0.1"}}
                else:
                    row = {"user_id": u, "action": act, "entity_type": "document", "entity_id": r.choice(doc_ids), "detail": {}}
                row.update(id=k, created_at=self.when(0, 1))
                yield row
                k += 1

        self.put(m.AuditLog, gen())


def _guard(url: str, reset: bool) -> None:
    from sqlalchemy.engine import make_url

    u = make_url(url)
    name = (u.database or "").lower()
    if "perf" not in name:
        sys.exit(f"資料庫名稱「{u.database}」不含 perf，為避免寫入正式資料而停止。請建立例如 pdm_perf 的測試資料庫。")


def _reset(engine) -> None:
    if engine.dialect.name == "postgresql":
        with engine.begin() as c:
            c.execute(text("DROP SCHEMA public CASCADE"))
            c.execute(text("CREATE SCHEMA public"))
    else:
        from pathlib import Path

        db = engine.url.database
        engine.dispose()
        if db and db != ":memory:":
            Path(db).unlink(missing_ok=True)


def _fix_sequences(conn: Connection) -> None:
    if conn.dialect.name != "postgresql":
        return
    from app.models import Base

    for t in Base.metadata.sorted_tables:
        if "id" in t.c and t.c.id.primary_key and t.c.id.autoincrement in (True, "auto"):
            conn.execute(text(f"SELECT setval(pg_get_serial_sequence('{t.name}', 'id'), COALESCE((SELECT MAX(id) FROM {t.name}), 0) + 1, false)"))


def seed(args, out=print) -> dict[str, int]:
    from app.config import get_settings
    from app.db import engine

    url = get_settings().database_url
    _guard(url, args.reset)
    if args.reset:
        _reset(engine)
    from app.main import init_db
    from app.models import Document

    init_db()
    with engine.begin() as conn:
        if not args.reset and conn.scalar(select(func.count()).select_from(Document.__table__)):
            sys.exit("資料庫已有文件，請加 --reset 清空後再產生")
    t0 = time.time()
    with engine.begin() as conn:
        counts = Seeder(conn, args, out).run()
        _fix_sequences(conn)
    if engine.dialect.name == "postgresql":
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text("ANALYZE"))
    out(f"完成，共 {time.time() - t0:.0f} 秒")
    return counts


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description="產生效能測試用的大量資料（只寫入名稱含 perf 的資料庫）")
    p.add_argument("--docs", type=int, default=100_000)
    p.add_argument("--versions-per-doc", type=float, default=5)
    p.add_argument("--users", type=int, default=60)
    p.add_argument("--projects", type=int, default=40)
    p.add_argument("--notifications-per-user", type=int, default=2000)
    p.add_argument("--audit", type=int, default=1_000_000)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--reset", action="store_true", help="先清空整個資料庫")
    args = p.parse_args(argv)

    def out(msg, end="\n"):
        print(msg, end=end, flush=True)

    counts = seed(args, out)
    for k, v in counts.items():
        print(f"{k:32s}{v:>12,}")


if __name__ == "__main__":
    main()

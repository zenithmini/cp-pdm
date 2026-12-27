"""自動週報（P106）。

- 每週固定時間產生部門與個人週報，期間是截止時間往前 7 天；內容存成快照，之後改工作不影響
- 完成與發行依實際時間計；進行中、逾期、卡住是產生當時的狀況。漏掉的只補最近一期，並記下實際產生時間
- 同一對象同一截止時間只有一份；草稿一週內可以重新產生（保留說明），定稿後不能改
"""

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session, defer, selectinload

from app.models import Document, DocType, DocumentVersion, Project, SystemSetting, User, WeeklyReport, utcnow
from app.services import audit, overtime, pdf_brand, permissions, project_status, reports, work_tasks
from app.services.notify import notify
from app.services.work_error import TaskError

KEY = "weekly_report"
STATE_KEY = "weekly_report_state"
DEFAULTS = {"enabled": True, "weekday": 4, "time": "16:00"}
WEEKDAY = "一二三四五六日"
WEEK = timedelta(days=7)
MAX_RELEASED = 100  # 舊圖匯入可能一次發行很多，只列前面這些
STATUS = {"draft": "草稿", "final": "已定稿"}


def now_local() -> datetime:
    return datetime.now(reports.tz())


# ---------------------------------------------------------------- 設定


def _setting(db: Session, key: str) -> dict:
    row = db.get(SystemSetting, key)
    return dict(row.value) if row else {}


def _put(db: Session, key: str, value: dict) -> None:
    row = db.get(SystemSetting, key)
    if row:
        row.value = value
    else:
        db.add(SystemSetting(key=key, value=value))
    db.flush()


def get_config(db: Session) -> dict:
    return {**DEFAULTS, **_setting(db, KEY)}


def save_config(db: Session, user: User, cfg: dict) -> dict:
    if not overtime.can_decide(user):
        raise TaskError(403, "只有主管與管理員可以修改週報設定")
    try:
        datetime.strptime(cfg["time"], "%H:%M")
    except ValueError:
        raise TaskError(422, "時間格式不正確") from None
    _put(db, KEY, {k: cfg[k] for k in DEFAULTS})
    _put(db, STATE_KEY, {"since": now_local().isoformat()})  # 改時間後從下一次開始，不補產生
    audit.log(db, user, "weekly_report_settings", "system", None, **cfg)
    return get_config(db)


def last_cutoff(cfg: dict, now: datetime) -> datetime:
    h, m = map(int, cfg["time"].split(":"))
    d = now.date() - timedelta(days=(now.weekday() - cfg["weekday"]) % 7)
    t = datetime(d.year, d.month, d.day, h, m, tzinfo=reports.tz())
    return t if t <= now else t - WEEK


# ---------------------------------------------------------------- 產生


def _iso(x):
    return x.isoformat() if isinstance(x, (date, datetime)) else x


def _pack(i: dict) -> dict:
    return {
        "kind": i["kind"], "id": i["id"], "title": i["title"], "stage": i["stage"], "status": i["status"], "progress": round(i["progress"], 2),
        "project": i["project"]["code"] if i["project"] else "", "project_id": i["project"]["id"] if i["project"] else None,
        "owner": i["owner"]["display_name"] if i["owner"] else "", "start_date": _iso(i["start_date"]), "due_date": _iso(i["due_date"]),
        "done_on": _iso(i["done_on"]), "overdue_days": i["overdue_days"], "blocked": i["blocked"], "late": i["late"],
    }


class Source:
    """一次產生多份週報時共用的資料。"""

    def __init__(self, db: Session, cutoff: datetime):
        cutoff = cutoff.astimezone(timezone.utc)  # 資料庫一律存 UTC
        self.db, self.start, self.cutoff = db, cutoff - WEEK, cutoff
        self.today = work_tasks.today()
        tasks = work_tasks.load(db)
        self.items = []
        for t in tasks:
            i = {"kind": "task", **work_tasks.brief(t, self.today)}
            done = [v.released_at for x in t.documents if not x.reference for v in x.document.versions if v.released_at]
            self.items.append((i, t.completed_at or max(done, default=None), {t.owner_id, *(m.id for m in t.members)}))
        for d in work_tasks.loose_deliverables(db, tasks):
            first = min((v.released_at for v in d.document.versions if v.released_at), default=None) if d.document else None
            self.items.append((work_tasks._deliverable_brief(d, self.today), first, {d.owner_id}))
        projects = list(db.scalars(select(Project).options(selectinload(Project.owner)).order_by(Project.code)).all())
        self.live_ids = {p.id for p in projects if project_status.is_live(p)}
        # 個人週報的專案進度也是整個專案的，不是只算自己那幾項
        self.projects = work_tasks.project_rows(db, projects, [i for i, _, _ in self.items])
        stmt = select(DocumentVersion).join(Document, DocumentVersion.document_id == Document.id).where(
            DocumentVersion.released_at > self.start, DocumentVersion.released_at <= cutoff,
            Document.doc_type.in_((DocType.model_3d, DocType.drawing_2d)))
        self.released_stmt = stmt

    def _released(self, user_id: int | None) -> tuple[list[dict], int]:
        stmt = self.released_stmt if user_id is None else self.released_stmt.where(DocumentVersion.created_by_id == user_id)
        n = self.db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = self.db.scalars(stmt.order_by(DocumentVersion.released_at, DocumentVersion.id).limit(MAX_RELEASED).options(
            selectinload(DocumentVersion.document).selectinload(Document.project), selectinload(DocumentVersion.created_by))).all() if n else []
        return [{"id": v.document_id, "number": v.document.doc_number or "", "title": v.document.title, "revision": v.revision,
                 "project": v.document.project.code if v.document.project else "", "by": v.created_by.display_name,
                 "on": _iso(reports.local(v.released_at).date())} for v in rows], n

    def snapshot(self, user_id: int | None) -> dict:
        mine = [(i, done) for i, done, who in self.items if user_id is None or user_id in who]
        end = reports.local(self.cutoff).date()
        completed, live = [], []
        for i, done in mine:
            if i["status"] == "cancelled":
                continue
            at = reports.local(done)
            if i["status"] == "done" and (at is None or at <= self.cutoff):
                if at is not None and at > self.start:
                    completed.append(i)
            elif not i["project"] or i["project"]["status"] == "active":  # 暫停與結案的專案不列未完成事項
                live.append(i)
        attention = [i for i in live if i["blocked"] or i["overdue"]]
        rest = [i for i in live if not (i["blocked"] or i["overdue"])]
        soon = end + WEEK
        ids = {i["project"]["id"] for i, _ in mine if i["project"]}
        finished = {i["project"]["id"] for i in completed if i["project"]}
        rows = [r for r in self.projects if r["id"] in ids and (r["id"] in finished or (r["id"] in self.live_ids and (
            user_id is not None or r["done"] < r["total"])))]
        fields = ("id", "code", "name", "progress", "done", "total", "stage", "expected_end", "overdue", "blocked")
        before = self._before(user_id)
        released, n = self._released(user_id)

        def by_due(xs):
            return [_pack(i) for i in sorted(xs, key=lambda i: (i["due_date"] or date.max, i["id"]))]

        a, b = (reports.local(x).replace(tzinfo=None) for x in (self.start, self.cutoff))
        return {
            "completed": [_pack(i) for i in sorted(completed, key=lambda i: (i["done_on"] or date.min, i["id"]))],
            "released": released, "released_total": n,
            "overdue": by_due(i for i in attention if i["overdue"]),
            "blocked": by_due(i for i in attention if i["blocked"]),
            "ongoing": by_due(i for i in rest if i["status"] in ("in_progress", "in_review", "done")),
            "next": by_due(i for i in rest if i["status"] == "not_started" and (i["start_date"] or i["due_date"])
                           and (i["start_date"] or i["due_date"]) <= soon),
            "projects": [{**{k: _iso(r[k]) for k in fields}, "owner": r["owner"]["display_name"] if r["owner"] else "",
                          "before": before.get(r["id"])} for r in rows],
            "overtime": overtime.approved_hours(self.db, a, b) if user_id is None else [],
        }

    def _before(self, user_id: int | None) -> dict[int, float | None]:
        """上週的進度：找一到兩週前的那一份，手動多產生的不算。"""
        when = WeeklyReport.cutoff.between(self.start - WEEK, self.start + timedelta(days=1))
        last = self.db.scalar(select(WeeklyReport).where(WeeklyReport.target == _target(user_id), when).order_by(WeeklyReport.cutoff.desc()).limit(1))
        return {p["id"]: p["progress"] for p in last.data["projects"]} if last else {}


SECTIONS = ("completed", "released", "overdue", "blocked", "ongoing", "next")


def _target(user_id: int | None) -> str:
    return f"u{user_id}" if user_id else "dept"


def generate(db: Session, cutoff: datetime, automatic: bool = True) -> list[WeeklyReport]:
    """產生部門與每個人的週報；已經有的略過，期間沒有任何內容的人不產生。"""
    src = Source(db, cutoff)
    cutoff = src.cutoff
    have = set(db.scalars(select(WeeklyReport.target).where(WeeklyReport.cutoff == cutoff)).all())
    people = db.scalars(select(User).where(User.is_active.is_(True)).options(selectinload(User.groups)).order_by(User.id)).all()
    made = []
    for uid in [None, *(u.id for u in people if permissions.can(u, "projects"))]:
        if _target(uid) in have:
            continue
        data = src.snapshot(uid)
        if not any(data[k] for k in SECTIONS):
            continue
        r = WeeklyReport(target=_target(uid), user_id=uid, period_start=src.start, cutoff=cutoff, generated_at=utcnow(),
                         automatic=automatic, data=data)
        db.add(r)
        made.append(r)
    db.flush()
    for r in made:
        when = f"{reports.local(r.cutoff):%m/%d}"
        if r.user_id is None:
            notify(db, overtime.approvers(db), f"部門週報已產生（{when}）", "請補充說明後定稿。", _link(r))
        else:
            notify(db, [db.get(User, r.user_id)], f"你的週報已產生（{when}）", "可以補一段說明給主管；沒有要補充的不用處理。", _link(r))
    return made


def _link(r: WeeklyReport) -> str:
    return f"/weekly-reports?id={r.id}"


def run_due(db: Session, now: datetime | None = None) -> dict:
    """排程每 10 分鐘呼叫：到了設定時間就產生；主機當時沒開的，開機後補最近一期。"""
    cfg = get_config(db)
    if not cfg["enabled"]:
        return {"weekly_reports": 0}
    now = now or now_local()
    state = _setting(db, STATE_KEY)
    if not state.get("since"):  # 剛更新的系統從現在開始算，不補以前的
        _put(db, STATE_KEY, {"since": now.isoformat()})
        return {"weekly_reports": 0}
    cutoff = last_cutoff(cfg, now)
    if cutoff < datetime.fromisoformat(state["since"]) or state.get("last") == cutoff.isoformat():
        return {"weekly_reports": 0}
    made = generate(db, cutoff)
    _put(db, STATE_KEY, {**state, "last": cutoff.isoformat()})
    return {"weekly_reports": len(made)}


def generate_now(db: Session, user: User) -> list[WeeklyReport]:
    if not overtime.can_decide(user):
        raise TaskError(403, "只有主管可以產生週報")
    # 進位到下一分鐘：剛剛才完成的也算進來，同一分鐘內重按不會多一份
    made = generate(db, (now_local() + timedelta(minutes=1)).replace(second=0, microsecond=0), automatic=False)
    if not made:
        raise TaskError(409, "這段期間沒有工作、交付項目或發行的圖面，或剛剛已經產生過")
    audit.log(db, user, "weekly_report_generate", "weekly_report", None, count=len(made))
    return made


# ---------------------------------------------------------------- 讀取與定稿


def can_view(user: User, r: WeeklyReport) -> bool:
    if overtime.is_manager(user):
        return True
    return r.user_id == user.id if r.user_id else r.status == "final"


def get(db: Session, user: User, rid: int) -> WeeklyReport:
    r = db.get(WeeklyReport, rid)
    if r is None or not can_view(user, r):
        raise TaskError(404, "找不到這份週報")
    return r


def visible(db: Session, user: User, limit: int = 1000) -> list[WeeklyReport]:
    stmt = select(WeeklyReport).options(
        defer(WeeklyReport.data), selectinload(WeeklyReport.user), selectinload(WeeklyReport.finalized_by))
    if not overtime.is_manager(user):
        stmt = stmt.where((WeeklyReport.user_id == user.id) | (WeeklyReport.user_id.is_(None) & (WeeklyReport.status == "final")))
    return list(db.scalars(stmt.order_by(WeeklyReport.cutoff.desc(), WeeklyReport.user_id.is_not(None), WeeklyReport.id).limit(limit)).all())


def title(r: WeeklyReport) -> str:
    return f"{r.user.display_name if r.user else '部門'}週報"


def _fresh(r: WeeklyReport) -> bool:
    return now_local() - reports.local(r.cutoff) < WEEK


def brief(r: WeeklyReport, user: User) -> dict:
    boss = overtime.can_decide(user)
    draft = r.status == "draft"
    return {
        "id": r.id, "title": title(r), "user_id": r.user_id, "period_start": reports.local(r.period_start), "cutoff": reports.local(r.cutoff),
        "generated_at": reports.local(r.generated_at), "late": reports.local(r.generated_at) - reports.local(r.cutoff) > timedelta(hours=1),
        "automatic": r.automatic, "status": r.status, "finalized_by": r.finalized_by.display_name if r.finalized_by else None,
        "finalized_at": reports.local(r.finalized_at), "can_note": draft and r.user_id == user.id, "can_finalize": draft and boss,
        "can_regenerate": draft and boss and _fresh(r),
    }


def data_for(r: WeeklyReport, user: User) -> dict:
    """依看的人過濾：加班與不屬於專案的工作只給主管（個人週報是本人的），圖面要有「圖面與文件」權限。"""
    data = dict(r.data)
    if not overtime.is_manager(user):
        data["overtime"] = []
        if r.user_id is None:
            data.update({k: [i for i in data[k] if i["project_id"]] for k in SECTIONS if k != "released"})
    if not permissions.can(user, "documents"):
        data["released"], data["released_total"] = [], 0
    return data


def out(r: WeeklyReport, user: User) -> dict:
    return {**brief(r, user), "note": r.note, "manager_note": r.manager_note, "data": data_for(r, user)}


def _draft(r: WeeklyReport) -> None:
    if r.status != "draft":
        raise TaskError(409, "週報已經定稿，不能再修改")


def set_note(db: Session, user: User, r: WeeklyReport, text: str, manager: bool) -> None:
    _draft(r)
    if manager and not overtime.can_decide(user):
        raise TaskError(403, "只有主管可以補充")
    if not manager and r.user_id != user.id:
        raise TaskError(403, "只能填自己的週報說明")
    setattr(r, "manager_note" if manager else "note", text.strip())
    audit.log(db, user, "weekly_report_note", "weekly_report", r.id, manager=manager)
    db.flush()


def regenerate(db: Session, user: User, r: WeeklyReport) -> None:
    if not overtime.can_decide(user):
        raise TaskError(403, "只有主管可以重新產生")
    _draft(r)
    if not _fresh(r):
        raise TaskError(409, "截止超過一週的週報不能重新產生，否則會混進現在的狀況")
    r.data = Source(db, reports.local(r.cutoff)).snapshot(r.user_id)
    r.generated_at = utcnow()
    audit.log(db, user, "weekly_report_regenerate", "weekly_report", r.id)
    db.flush()


def finalize(db: Session, user: User, r: WeeklyReport, with_personal: bool = False) -> int:
    """定稿。部門週報可以連同這一期所有個人週報一起定稿。"""
    if not overtime.can_decide(user):
        raise TaskError(403, "只有主管可以定稿")
    _draft(r)
    rows = [r]
    if with_personal and r.user_id is None:
        rows += db.scalars(select(WeeklyReport).where(WeeklyReport.cutoff == r.cutoff, WeeklyReport.user_id.is_not(None),
                                                      WeeklyReport.status == "draft")).all()
    for x in rows:
        x.status, x.finalized_by_id, x.finalized_at = "final", user.id, utcnow()
        audit.log(db, user, "weekly_report_finalize", "weekly_report", x.id, title=title(x))
    db.flush()
    return len(rows)


def delete(db: Session, user: User, r: WeeklyReport) -> None:
    if not overtime.can_decide(user):
        raise TaskError(403, "只有主管可以刪除週報草稿")
    _draft(r)
    audit.log(db, user, "weekly_report_delete", "weekly_report", r.id, title=title(r), cutoff=str(reports.local(r.cutoff)))
    db.delete(r)
    db.flush()


def counts_for(db: Session, user: User) -> dict:
    if not overtime.can_decide(user) or all(u.id != user.id for u in overtime.approvers(db)):
        return {"weekly_to_finalize": 0}
    return {"weekly_to_finalize": db.scalar(select(func.count()).select_from(WeeklyReport).where(
        WeeklyReport.status == "draft", WeeklyReport.user_id.is_(None))) or 0}


# ---------------------------------------------------------------- 匯出


def _pct(x: float | None) -> str:
    return "—" if x is None else f"{round(x * 100)}%"


def _change(p: dict) -> str:
    if p["before"] is None or p["progress"] is None:
        return _pct(p["progress"])
    return f"{_pct(p['before'])} → {_pct(p['progress'])}"


def _state(i: dict) -> str:
    if i["status"] == "done":  # 列在進行中的已完成項目，是截止時間之後才完成的
        return "截止後才完成"
    return work_tasks.STATUS_LABEL.get(i["status"], i["status"])


def sections(r: WeeklyReport, user: User) -> list[tuple[str, list[str], list[list], list[int], str]]:
    """（標題、表頭、資料列、PDF 欄寬 mm、沒有資料時的文字），Word 與 PDF 共用。寬度合計 186 mm。"""
    d = data_for(r, user)
    dept = r.user_id is None

    def rows(key, last):
        return [[i["project"] or "—", i["title"], *([i["owner"] or "—"] if dept else []), i["due_date"] or "未定", last(i)] for i in d[key]]

    def head(last):
        return ["專案", "工作", *(["負責人"] if dept else []), "完成日", last]

    w = [26, 72, 22, 24, 42] if dept else [28, 88, 26, 44]
    more = f"（共 {d['released_total']} 份，列出前 {MAX_RELEASED} 份）" if d["released_total"] > len(d["released"]) else ""
    out_ = [
        ("各專案進度", ["專案", "負責人", "進度（上週 → 本週）", "完成項數", "目前階段", "預計完成日", "逾期／卡住"],
         [[f"{p['code']} {p['name']}", p["owner"] or "—", _change(p), f"{p['done']}/{p['total']}", p["stage"] or "—", p["expected_end"] or "—",
           f"{p['overdue']}／{p['blocked']}"] for p in d["projects"]], [42, 20, 37, 18, 22, 24, 23], "沒有進行中的專案"),
        ("本週完成", head("完成情形"), rows("completed", lambda i: f"{i['done_on'] or ''}{'（逾期）' if i['late'] else ''}"), w,
         "本週沒有完成的工作"),
        (f"本週發行的圖面{more}", ["圖號", "名稱", "版次", "專案", "設計", "發行日"],
         [[x["number"], x["title"], x["revision"], x["project"] or "—", x["by"], x["on"]] for x in d["released"]],
         [38, 60, 14, 26, 24, 24], "本週沒有發行的圖面"),
        ("卡住", head("原因"), rows("blocked", lambda i: i["blocked"]), w, "沒有卡住的工作"),
        ("逾期", head("狀況"), rows("overdue", lambda i: f"{_state(i)}，逾期 {i['overdue_days']} 天"), w, "沒有逾期的工作"),
        ("進行中", head("狀況"), rows("ongoing", lambda i: f"{_state(i)} {_pct(i['progress']) if 0 < i['progress'] < 1 else ''}".strip()), w,
         "沒有進行中的工作"),
        ("下週預定", head("預定開始"), rows("next", lambda i: i["start_date"] or "—"), w, "下週沒有預定開始的工作"),
    ]
    if d["overtime"]:
        out_.append(("已核准加班", ["人員", "時數"], [[x["name"], x["hours"]] for x in d["overtime"]], [40, 30], ""))
    return out_


def _meta(r: WeeklyReport) -> list[str]:
    a, b, g = (reports.local(x) for x in (r.period_start, r.cutoff, r.generated_at))
    lines = [f"期間：{a:%Y-%m-%d %H:%M} ～ {b:%Y-%m-%d %H:%M}　狀態：{STATUS[r.status]}"
             + (f"（{r.finalized_by.display_name} {reports.local(r.finalized_at):%Y-%m-%d}）" if r.finalized_by else "")]
    if g - b > timedelta(hours=1):
        lines.append(f"實際產生時間：{g:%Y-%m-%d %H:%M}，進行中、逾期與卡住是這個時間的狀況。")
    return lines


def notes(r: WeeklyReport) -> list[tuple[str, str]]:
    return [(k, v) for k, v in (("主管補充", r.manager_note), ("本人說明", r.note)) if v]


def filename(r: WeeklyReport, ext: str) -> str:
    return f"{title(r)}_{reports.local(r.cutoff):%Y%m%d}.{ext}"


def to_pdf(r: WeeklyReport, user: User) -> bytes:
    pdf = pdf_brand.Simple(title(r))
    for x in _meta(r):
        pdf.text(x)
    for k, v in notes(r):
        pdf.heading(k)
        pdf.text(v)
    for name, head, rows, widths, empty in sections(r, user):
        pdf.heading(name)
        pdf.table(head, rows, widths, empty=empty)
    return pdf.render()


def to_docx(r: WeeklyReport, user: User) -> bytes:
    import io

    from docx import Document as Docx
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Mm, Pt

    font = "Microsoft JhengHei"
    doc = Docx()
    for name in ("Normal", "Title", "Heading 1", "Heading 2"):
        st = doc.styles[name]
        st.font.name = font
        st.element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), font)
    doc.styles["Normal"].font.size = Pt(10)
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Mm(210), Mm(297)
    sec.left_margin = sec.right_margin = Mm(12)
    sec.top_margin = sec.bottom_margin = Mm(15)
    doc.core_properties.title, doc.core_properties.author = title(r), "PDM"
    if pdf_brand.LOGO.exists():
        sec.header.paragraphs[0].add_run().add_picture(str(pdf_brand.LOGO), width=Mm(pdf_brand.LOGO_W))
    doc.add_heading(title(r), level=1)
    for x in _meta(r):
        doc.add_paragraph(x)
    for k, v in notes(r):
        doc.add_heading(k, level=2)
        doc.add_paragraph(v)
    for name, head, rows, widths, empty in sections(r, user):
        doc.add_heading(name, level=2)
        if not rows:
            doc.add_paragraph(empty)
            continue
        t = doc.add_table(rows=0, cols=len(head), style="Table Grid")
        t.autofit = False
        for c, w in zip(t.columns, widths):  # Word 與 LibreOffice 認的欄寬位置不同，兩個都要設
            c.width = Mm(w)
        for n, row in enumerate([head, *rows]):
            cells = t.add_row().cells
            for c, v, w in zip(cells, row, widths):
                c.width = Mm(w)
                c.text = f"{v:g}" if isinstance(v, float) else str(v)
                if n == 0:
                    c.paragraphs[0].runs[0].bold = True
                    shade = OxmlElement("w:shd")
                    for k, x in (("w:val", "clear"), ("w:color", "auto"), ("w:fill", pdf_brand.HEAD_BG[1:])):
                        shade.set(qn(k), x)
                    c._tc.get_or_add_tcPr().append(shade)
        head_row = OxmlElement("w:tblHeader")
        head_row.set(qn("w:val"), "true")
        t.rows[0]._tr.get_or_add_trPr().append(head_row)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()

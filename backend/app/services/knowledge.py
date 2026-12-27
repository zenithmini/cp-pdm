"""設計知識搜尋（P85）：一個搜尋框同時找文件（含 PDF 內容）、計算書、機構計算、設計經驗、品質異常 8D、
ECR／ECN、現場回報、DFMEA、試作問題與設計審查待辦；AI 彙整時把最相關的幾筆交給 AI 回答並標出處。

權限：只找得到職務有查看權限的模組（P104，SOURCE_MODULE）；搜尋不增加任何權限，也不帶出品質損失成本。
效能：每個來源固定一個候選查詢（ILIKE 預先篩選，最多 300 筆）加上少數 selectinload，查詢數不隨結果筆數增加；
所有候選一起用 BM25 排序，各來源的分數才能互相比較。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from sqlalchemy import false, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    CalcRun,
    CalcSheet,
    CamCase,
    ChangeNotice,
    ChangeRequest,
    DesignReview,
    DesignReviewAction,
    DocState,
    Document,
    DocumentVersion,
    ECNStatus,
    ECRStatus,
    FieldReport,
    FieldReportReply,
    Fmea,
    FmeaRow,
    Lesson,
    PrototypeBuild,
    PrototypeIssue,
    QualityIssue,
    QualityIssueAction,
    User,
    VersionPage,
)
from app.services import audit, permissions
from app.services.ai import policy
from app.services.ai import settings as ai_settings
from app.services.ai.index import hit_count
from app.services.ai.providers import AiError, ManualPrompt
from app.services.ai.qa import manual_payload
from app.services.ai.run import run
from app.services.ai.text import bm25_rank, query_terms
from app.services.content import is_latest_version
from app.services.versioning import VersioningError

log = logging.getLogger("pdm.knowledge")

CAND_LIMIT = 300
ASK_SOURCES = 10

SOURCES = {
    "document": "文件",
    "calc": "計算書",
    "mech": "機構計算",
    "lesson": "設計經驗",
    "quality": "品質異常／8D",
    "ecr": "ECR",
    "ecn": "ECN",
    "field": "現場回報",
    "fmea": "DFMEA",
    "proto": "試作問題",
    "review": "設計審查待辦",
    "cam": "凸輪案例",
}

DOC_STATE = {"in_work": "工作中", "in_review": "審核中", "released": "已發行", "obsolete": "作廢"}
ECR_STATUS = {"draft": "草稿", "in_review": "審核中", "approved": "已核准", "rejected": "退回", "closed": "結案", "returned": "退回修改"}
ECN_STATUS = {"open": "進行中", "closed": "結案"}

SYSTEM = (
    "你是機械設計單位（滾齒凸輪轉台、搖擺頭等精密機構）的設計知識助理，用繁體中文（台灣用語）回答。"
    "只根據提供的參考資料回答：設計經驗、品質異常 8D、ECR／ECN、現場回報、DFMEA、試作問題、設計審查待辦、計算書與文件內容。"
    "先直接回答問題，再整理類似案例：當時的現象、原因與對策，以及相關的圖號、計算或規範。"
    "每個重點都要用 [n] 標示出處；資料沒有提到的就說「參考資料中沒有找到」，不要自行推測規格數值。"
)


def fail(status: int, msg: str):
    raise VersioningError(status, msg)


@dataclass
class Hit:
    type: str
    id: int
    number: str
    title: str
    status: str
    status_label: str
    date: date | None
    link: str
    body: list[str]  # 排序與片段用的內文（依重要性）
    extra: dict = field(default_factory=dict)
    page: int | None = None
    is_open: bool | None = None

    def text(self) -> str:
        # 編號、標題重複一次，命中時加權
        head = f"{self.number} {self.title}"
        return f"{head} {head} " + " ".join(b for b in self.body if b)


@dataclass
class Filters:
    terms: list[str]
    project_id: int | None = None
    open_only: bool = False
    date_from: date | None = None
    date_to: date | None = None
    ids: list[int] | None = None  # 指定 id（語意命中、向量同步）時不做關鍵字篩選
    extra: list[str] = field(default_factory=list)  # 同義詞擴展出來的詞（P86）


def _match(f: Filters, idcol, cond):
    return idcol.in_(f.ids) if f.ids is not None else cond


def _lim(f: Filters) -> int | None:
    return None if f.ids is not None else CAND_LIMIT


def _like(cols, terms):
    return or_(*[c.ilike(f"%{t}%") for c in cols for t in terms]) if terms else false()


def _best(f: Filters, idcol, cols):
    """候選超過上限時先留命中多的，再依新到舊；不然常見詞會讓最新的 300 筆擠掉真正相關的。"""
    if f.ids is not None or not f.terms:
        return [idcol.desc()]
    text = cols[0]
    for c in cols[1:]:
        text = func.coalesce(text, "") + " " + func.coalesce(c, "")
    return [hit_count(text, f.terms[:10]).desc(), idcol.desc()]


def _day(v) -> date | None:
    if v is None:
        return None
    return v.date() if isinstance(v, datetime) else v


def _date_range(stmt, col, f: Filters):
    if f.date_from:
        stmt = stmt.where(col >= datetime.combine(f.date_from, time.min))
    if f.date_to:
        stmt = stmt.where(col < datetime.combine(f.date_to + timedelta(days=1), time.min))
    return stmt


# ---------------------------------------------------------------- 各來源


def _documents(db: Session, f: Filters) -> list[Hit]:
    base = select(Document).where(Document.state != DocState.obsolete)
    if f.project_id:
        base = base.where(Document.project_id == f.project_id)
    base = _date_range(base, Document.updated_at, f)
    # 內容（最新版本頁面文字）：每份文件取命中最多的頁
    pages = [] if f.ids is not None else db.execute(
        select(DocumentVersion.document_id, VersionPage.page, VersionPage.text)
        .join(VersionPage, VersionPage.version_id == DocumentVersion.id)
        .where(_like([VersionPage.text], f.terms), is_latest_version())
        .order_by(*([hit_count(VersionPage.text, f.terms[:10]).desc()] if f.terms else []), DocumentVersion.document_id.desc(), VersionPage.page)
        .limit(CAND_LIMIT)
    ).all()
    page_of: dict[int, tuple[int, str]] = {}
    for did, page, text in pages:
        page_of.setdefault(did, (page, text))
    cond = _like([Document.doc_number, Document.title, Document.description], f.terms)
    if page_of:
        cond = or_(cond, Document.id.in_(list(page_of)))
    docs = db.scalars(base.where(_match(f, Document.id, cond)).order_by(*_best(f, Document.id, [Document.doc_number, Document.title, Document.description])).limit(_lim(f))
                      .options(selectinload(Document.versions))).all()
    out = []
    for d in docs:
        page, text = page_of.get(d.id, (None, ""))
        v = d.versions[-1] if d.versions else None
        number = f"{d.doc_number or ''}{'-' + v.revision if v else ''}".strip("-")
        out.append(Hit("document", d.id, number, d.title, d.state.value, DOC_STATE.get(d.state.value, ""), _day(d.updated_at),
                       f"/documents/{d.id}", [d.description, text], {"doc_type": d.doc_type.value}, page=page))
    return out


def _calcs(db: Session, f: Filters) -> list[Hit]:
    stmt = select(CalcSheet).join(Document, CalcSheet.document_id == Document.id).where(Document.state != DocState.obsolete)
    if f.project_id:
        stmt = stmt.where(Document.project_id == f.project_id)
    stmt = _date_range(stmt, CalcSheet.updated_at, f)
    rows = db.scalars(stmt.where(_match(f, CalcSheet.id, _like([Document.doc_number, Document.title, CalcSheet.summary], f.terms)))
                      .order_by(*_best(f, CalcSheet.id, [Document.doc_number, Document.title, CalcSheet.summary])).limit(_lim(f)).options(selectinload(CalcSheet.document))).all()
    out = []
    for c in rows:
        d = c.document
        results = "；".join(f"{r.get('name', '')} {r.get('value', '')}{r.get('unit', '')}" for r in (c.results or []) if isinstance(r, dict))
        out.append(Hit("calc", c.id, d.doc_number or "", d.title, d.state.value, DOC_STATE.get(d.state.value, ""), _day(c.updated_at),
                       f"/documents/{d.id}", [c.summary, results]))
    return out


def _mech(db: Session, f: Filters) -> list[Hit]:
    from app.services.mech_calc import TOOLS

    stmt = select(CalcRun)
    if f.project_id:
        stmt = stmt.join(Document, CalcRun.document_id == Document.id).where(Document.project_id == f.project_id)
    stmt = _date_range(stmt, CalcRun.updated_at, f)
    rows = db.scalars(stmt.where(_match(f, CalcRun.id, _like([CalcRun.number, CalcRun.title, CalcRun.note], f.terms)))
                      .order_by(*_best(f, CalcRun.id, [CalcRun.number, CalcRun.title, CalcRun.note])).limit(_lim(f))).all()
    out = []
    for r in rows:
        tool = TOOLS.get(r.tool, {}).get("label", r.tool)
        out.append(Hit("mech", r.id, r.number, r.title or tool, "ok" if r.ok else "ng", "合格" if r.ok else "NG", _day(r.updated_at),
                       f"/mech-calc/runs/{r.id}", [tool, r.note], {"tool": tool}))
    return out


def _lessons(db: Session, f: Filters) -> list[Hit]:
    from app.services.lessons import SEVERITY

    stmt = select(Lesson).where(Lesson.status == "active")
    if f.project_id:
        stmt = stmt.where(Lesson.project_id == f.project_id)
    stmt = _date_range(stmt, Lesson.created_at, f)
    cols = [Lesson.number, Lesson.title, Lesson.problem, Lesson.cause, Lesson.recommendation]
    rows = db.scalars(stmt.where(_match(f, Lesson.id, _like(cols, f.terms)))
                      .order_by(*_best(f, Lesson.id, cols)).limit(_lim(f))).all()
    return [
        Hit("lesson", x.id, x.number, x.title, x.severity, SEVERITY.get(x.severity, ""), _day(x.created_at),
            f"/lessons?q={x.number}", [x.problem, x.cause, x.recommendation, " ".join(x.tags or [])], {"tags": x.tags or []})
        for x in rows
    ]


def _quality(db: Session, f: Filters) -> list[Hit]:
    from app.services.quality import OPEN, STATUS

    stmt = select(QualityIssue).where(QualityIssue.status != "cancelled")
    if f.project_id:
        stmt = stmt.where(QualityIssue.document_id.in_(select(Document.id).where(Document.project_id == f.project_id)))
    if f.open_only:
        stmt = stmt.where(QualityIssue.status.in_(OPEN))
    stmt = _date_range(stmt, QualityIssue.created_at, f)
    cols = [QualityIssue.number, QualityIssue.title, QualityIssue.description, QualityIssue.containment, QualityIssue.root_cause,
            QualityIssue.corrective, QualityIssue.preventive, QualityIssue.closing_note]
    cond = or_(_like(cols, f.terms), QualityIssue.id.in_(select(QualityIssueAction.issue_id).where(_like([QualityIssueAction.text], f.terms))))
    rows = db.scalars(stmt.where(_match(f, QualityIssue.id, cond)).order_by(*_best(f, QualityIssue.id, cols)).limit(_lim(f))
                      .options(selectinload(QualityIssue.actions))).all()
    out = []
    for x in rows:
        actions = "；".join(a.text for a in x.actions if a.text)
        body = [x.description, f"原因：{x.root_cause}" if x.root_cause else "", f"對策：{x.corrective}" if x.corrective else "",
                f"預防：{x.preventive}" if x.preventive else "", x.containment, actions, x.closing_note]
        out.append(Hit("quality", x.id, x.number, x.title, x.status, STATUS.get(x.status, ""), _day(x.created_at),
                       f"/quality/{x.id}", body, is_open=x.status in OPEN))
    return out


def _ecrs(db: Session, f: Filters) -> list[Hit]:
    stmt = select(ChangeRequest)
    if f.project_id:
        stmt = stmt.where(ChangeRequest.project_id == f.project_id)
    if f.open_only:
        stmt = stmt.where(ChangeRequest.status.not_in([ECRStatus.closed, ECRStatus.rejected]))
    stmt = _date_range(stmt, ChangeRequest.created_at, f)
    cols = [ChangeRequest.number, ChangeRequest.title, ChangeRequest.reason, ChangeRequest.description, ChangeRequest.before_text,
            ChangeRequest.after_text]
    rows = db.scalars(stmt.where(_match(f, ChangeRequest.id, _like(cols, f.terms)))
                      .order_by(*_best(f, ChangeRequest.id, cols)).limit(_lim(f))).all()
    return [
        Hit("ecr", x.id, x.number or "", x.title, x.status.value, ECR_STATUS.get(x.status.value, ""), _day(x.created_at),
            f"/changes/ecr/{x.id}", [f"原因：{x.reason}" if x.reason else "",
                                         f"變更前：{x.before_text}" if x.before_text else "", f"變更後：{x.after_text}" if x.after_text else "",
                                         x.description],
            is_open=x.status not in (ECRStatus.closed, ECRStatus.rejected))
        for x in rows
    ]


def _ecns(db: Session, f: Filters) -> list[Hit]:
    stmt = select(ChangeNotice)
    if f.project_id:
        stmt = stmt.where(ChangeNotice.ecr_id.in_(select(ChangeRequest.id).where(ChangeRequest.project_id == f.project_id)))
    if f.open_only:
        stmt = stmt.where(ChangeNotice.status == ECNStatus.open)
    stmt = _date_range(stmt, ChangeNotice.created_at, f)
    rows = db.scalars(stmt.where(_match(f, ChangeNotice.id, _like([ChangeNotice.number, ChangeNotice.title, ChangeNotice.description], f.terms)))
                      .order_by(*_best(f, ChangeNotice.id, [ChangeNotice.number, ChangeNotice.title, ChangeNotice.description])).limit(_lim(f))).all()
    return [
        Hit("ecn", x.id, x.number or "", x.title, x.status.value, ECN_STATUS.get(x.status.value, ""), _day(x.created_at),
            f"/changes/ecn/{x.id}", [x.description], is_open=x.status == ECNStatus.open)
        for x in rows
    ]


def _field(db: Session, f: Filters) -> list[Hit]:
    from app.services.field_reports import STATUS_LABEL

    stmt = select(FieldReport)
    if f.project_id:
        stmt = stmt.where(FieldReport.document_id.in_(select(Document.id).where(Document.project_id == f.project_id)))
    if f.open_only:
        stmt = stmt.where(FieldReport.status.in_(["open", "acknowledged"]))
    stmt = _date_range(stmt, FieldReport.created_at, f)
    cond = or_(_like([FieldReport.number, FieldReport.description, FieldReport.resolution], f.terms),
               FieldReport.id.in_(select(FieldReportReply.report_id).where(_like([FieldReportReply.body], f.terms))))
    rows = db.scalars(stmt.where(_match(f, FieldReport.id, cond)).order_by(*_best(f, FieldReport.id, [FieldReport.number, FieldReport.description, FieldReport.resolution])).limit(_lim(f))
                      .options(selectinload(FieldReport.document), selectinload(FieldReport.replies))).all()
    out = []
    for x in rows:
        d = x.document
        title = f"{d.doc_number or ''} {d.title}".strip() if d else ""
        body = [x.description, f"處理：{x.resolution}" if x.resolution else "", "；".join(r.body for r in x.replies if r.body)]
        out.append(Hit("field", x.id, x.number or "", title, x.status, STATUS_LABEL.get(x.status, ""), _day(x.created_at),
                       f"/field-reports/{x.id}", body, is_open=x.status in ("open", "acknowledged")))
    return out


def _fmea(db: Session, f: Filters) -> list[Hit]:
    from app.services.fmea import ACTION_STATUS

    stmt = select(FmeaRow).join(Fmea, FmeaRow.fmea_id == Fmea.id)
    if f.project_id:
        stmt = stmt.where(Fmea.document_id.in_(select(Document.id).where(Document.project_id == f.project_id)))
    if f.open_only:
        stmt = stmt.where(FmeaRow.action_status == "open")
    stmt = _date_range(stmt, Fmea.updated_at, f)
    cols = [FmeaRow.item, FmeaRow.failure_mode, FmeaRow.effect, FmeaRow.cause, FmeaRow.prevention, FmeaRow.action, FmeaRow.action_taken]
    rows = db.scalars(stmt.where(_match(f, FmeaRow.id, _like(cols, f.terms))).order_by(*_best(f, FmeaRow.id, cols)).limit(_lim(f))
                      .options(selectinload(FmeaRow.fmea))).all()
    out = []
    for r in rows:
        fm = r.fmea
        title = f"{r.item}：{r.failure_mode}".strip("：") if r.item else r.failure_mode
        body = [f"效應：{r.effect}" if r.effect else "", f"原因：{r.cause}" if r.cause else "", f"預防：{r.prevention}" if r.prevention else "",
                f"建議措施：{r.action}" if r.action else "", f"已採取：{r.action_taken}" if r.action_taken else ""]
        st = r.action_status or ""
        out.append(Hit("fmea", r.id, fm.number, title[:200], st, ACTION_STATUS.get(st, "") or (f"AP {r.ap}" if r.ap else ""), _day(fm.updated_at),
                       f"/fmeas/{fm.id}", body, {"fmea": fm.title, "ap": r.ap}, is_open=st == "open"))
    return out


def _proto(db: Session, f: Filters) -> list[Hit]:
    from app.services.prototypes import OPEN, STATUS

    stmt = select(PrototypeIssue).join(PrototypeBuild, PrototypeIssue.build_id == PrototypeBuild.id)
    if f.project_id:
        stmt = stmt.where(PrototypeBuild.project_id == f.project_id)
    if f.open_only:
        stmt = stmt.where(PrototypeIssue.status.in_(OPEN))
    stmt = _date_range(stmt, PrototypeIssue.created_at, f)
    cols = [PrototypeIssue.number, PrototypeIssue.title, PrototypeIssue.description, PrototypeIssue.root_cause, PrototypeIssue.countermeasure,
            PrototypeIssue.verify_note]
    rows = db.scalars(stmt.where(_match(f, PrototypeIssue.id, _like(cols, f.terms))).order_by(*_best(f, PrototypeIssue.id, cols)).limit(_lim(f))
                      .options(selectinload(PrototypeIssue.build))).all()
    return [
        Hit("proto", x.id, x.number or "", x.title, x.status, STATUS.get(x.status, ""), _day(x.created_at),
            f"/prototypes/{x.build_id}?issue={x.id}",
            [x.description, f"原因：{x.root_cause}" if x.root_cause else "", f"對策：{x.countermeasure}" if x.countermeasure else "", x.verify_note],
            {"build": x.build.code}, is_open=x.status in OPEN)
        for x in rows
    ]


def _reviews(db: Session, f: Filters) -> list[Hit]:
    from app.services.design_reviews import ACTION_STATUS

    stmt = select(DesignReviewAction).join(DesignReview, DesignReviewAction.review_id == DesignReview.id)
    if f.project_id:
        stmt = stmt.where(DesignReview.project_id == f.project_id)
    if f.open_only:
        stmt = stmt.where(DesignReviewAction.status == "open")
    stmt = _date_range(stmt, DesignReviewAction.created_at, f)
    cols = [DesignReviewAction.title, DesignReviewAction.detail, DesignReviewAction.resolution]
    rows = db.scalars(stmt.where(_match(f, DesignReviewAction.id, _like(cols, f.terms)))
                      .order_by(*_best(f, DesignReviewAction.id, cols)).limit(_lim(f)).options(selectinload(DesignReviewAction.review))).all()
    return [
        Hit("review", x.id, f"{x.review.number}-{x.seq}" if x.review.number else str(x.seq), x.title, x.status, ACTION_STATUS.get(x.status, ""),
            _day(x.created_at), f"/design-reviews/{x.review_id}", [x.detail, f"處理：{x.resolution}" if x.resolution else ""],
            {"review": x.review.title}, is_open=x.status == "open")
        for x in rows
    ]


def _cams(db: Session, f: Filters) -> list[Hit]:
    from app.services.cam_cases import CAM_TYPES, VERDICT

    stmt = select(CamCase).options(selectinload(CamCase.model_document))
    if f.project_id:
        stmt = stmt.where(CamCase.project_id == f.project_id)
    if f.open_only:
        stmt = stmt.where(CamCase.status != "obsolete")
    stmt = _date_range(stmt, CamCase.updated_at, f)
    cols = [CamCase.number, CamCase.title, CamCase.summary, CamCase.cam_material, CamCase.preload_note]
    rows = db.scalars(stmt.where(_match(f, CamCase.id, _like(cols, f.terms))).order_by(*_best(f, CamCase.id, cols)).limit(_lim(f))).all()
    out = []
    for c in rows:
        spec = "、".join(x for x in [f"Z={c.z}" if c.z else "", f"N={c.stops}" if c.stops else "",
                                     f"C={c.center:g}" if c.center else "", f"R={c.turret_r:g}" if c.turret_r else ""] if x)
        out.append(Hit("cam", c.id, c.number, c.title, c.verdict, VERDICT.get(c.verdict, ""), _day(c.updated_at), f"/cam-cases/{c.id}",
                       [c.summary, CAM_TYPES.get(c.cam_type, ""), c.model_document.title if c.model_document else "", spec,
                        c.cam_material, c.preload_note], {"spec": spec}, is_open=c.status != "obsolete"))
    return out


ADAPTERS = {
    "document": _documents, "calc": _calcs, "mech": _mech, "lesson": _lessons, "quality": _quality, "ecr": _ecrs, "ecn": _ecns,
    "field": _field, "fmea": _fmea, "proto": _proto, "review": _reviews,
    "cam": _cams,
}
# P104：來源所屬的模組；目前使用者沒有該模組的查看權限時，搜尋、AI 彙整與 AI 引用都不會用到這個來源
SOURCE_MODULE = {
    "document": "documents", "calc": "design", "mech": "design", "lesson": "design", "fmea": "design", "cam": "design", "quality": "quality",
    "proto": "quality", "ecr": "change", "ecn": "change", "field": "service", "review": "release",
}


def _guard(kind: str, fn):
    return lambda db, f: fn(db, f) if permissions.session_can(db, SOURCE_MODULE[kind]) else []


ADAPTERS = {k: _guard(k, fn) for k, fn in ADAPTERS.items()}


# ---------------------------------------------------------------- 搜尋


def snippet(text: str, terms: list[str], width: int = 80) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    low = text.lower()
    pos = [p for p in (low.find(t.lower()) for t in terms) if p >= 0]
    if not pos:
        return text[: width * 2] + ("…" if len(text) > width * 2 else "")
    i = min(pos)
    start, end = max(0, i - width), min(len(text), i + width)
    return ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")


def _types(types) -> list[str]:
    if isinstance(types, str):
        types = [t for t in types.split(",") if t]
    picked = [t for t in (types or []) if t in ADAPTERS]
    return picked or list(ADAPTERS)


EXTRA_WEIGHT = 0.7  # 同義詞擴展詞的權重（原詞為 1）
RRF_K = 60


def _keyword(q: str, f: Filters, hits: list[Hit]) -> list[tuple[Hit, float]]:
    scores = bm25_rank(q, [h.text() for h in hits], total_docs=len(hits) * 4)
    if f.extra:
        more = bm25_rank(" ".join(f.extra), [h.text() for h in hits], total_docs=len(hits) * 4)
        scores = [a + EXTRA_WEIGHT * b for a, b in zip(scores, more)]
    return sorted([(h, sc) for h, sc in zip(hits, scores) if sc > 0], key=lambda x: (-x[1], x[0].type, -x[0].id))


def _rank(db: Session, q: str, f: Filters, types: list[str], semantic: bool = False, outside: bool = True) -> tuple[list[tuple[Hit, float]], dict[str, int], dict]:
    """關鍵字（含同義詞）排序；semantic 時再與向量最相近的記錄以 RRF 融合。回傳（結果, 各來源筆數, 語意資訊）。"""
    hits: list[Hit] = []
    for t in types:
        hits += ADAPTERS[t](db, f)
    ranked = _keyword(q, f, hits) if hits else []
    for h, _ in ranked:
        h.extra = {**h.extra, "match": "keyword"}
    info: dict = {"used": False}
    if semantic:
        from app.services import knowledge_vectors as kv

        if kv.enabled(db) and policy.may_query(ai_settings.get(db), outside):
            try:
                near = kv.nearest(db, q, types)
                info["used"] = True
            except Exception as e:  # noqa: BLE001
                log.warning("知識語意查詢失敗，改用關鍵字：%s", e)
                near, info["error"] = [], getattr(e, "message", None) or "向量查詢失敗，已改用關鍵字搜尋"
            if near:
                ranked = _fuse(db, f, ranked, near)
    counts = {t: 0 for t in types}
    for h, _ in ranked:
        counts[h.type] += 1
    return ranked, counts, info


def _fuse(db: Session, f: Filters, ranked: list[tuple[Hit, float]], near: list[tuple[str, int, float]]) -> list[tuple[Hit, float]]:
    """Reciprocal Rank Fusion；只有語意命中的記錄依來源一次載入（篩選條件照樣套用）。"""
    by_key = {(h.type, h.id): h for h, _ in ranked}
    missing: dict[str, list[int]] = {}
    for t, rid, _ in near:
        if (t, rid) not in by_key:
            missing.setdefault(t, []).append(rid)
    for t, ids in missing.items():
        g = Filters(f.terms, f.project_id, f.open_only, f.date_from, f.date_to, ids=ids, extra=f.extra)
        for h in ADAPTERS[t](db, g):
            h.extra = {**h.extra, "match": "semantic"}
            by_key[(h.type, h.id)] = h
    score: dict[tuple[str, int], float] = {}
    for rank, (h, _) in enumerate(ranked):
        score[(h.type, h.id)] = 1.0 / (RRF_K + rank)
    for rank, (t, rid, sim) in enumerate(near):
        h = by_key.get((t, rid))
        if not h:
            continue  # 被篩選條件排除（作廢、封存、專案、日期、已結案）
        if h.extra.get("match") == "keyword":
            h.extra = {**h.extra, "match": "both"}
        h.extra = {**h.extra, "similarity": round(sim, 3)}
        score[(t, rid)] = score.get((t, rid), 0.0) + 1.0 / (RRF_K + rank)
    out = [(by_key[k], v) for k, v in score.items()]
    return sorted(out, key=lambda x: (-x[1], x[0].type, -x[0].id))


def _out(h: Hit, score: float, terms: list[str], n: int | None = None) -> dict:
    body = " ".join(b for b in h.body if b)
    d = {
        "type": h.type, "type_label": SOURCES[h.type], "id": h.id, "number": h.number, "title": h.title,
        "snippet": snippet(body, terms) if body else "", "status": h.status, "status_label": h.status_label,
        "date": h.date.isoformat() if h.date else None, "link": h.link, "page": h.page, "extra": h.extra, "score": round(score, 3),
        "match": h.extra.get("match", "keyword"),
    }
    if n is not None:
        d["n"] = n
    return d


def _filters(db: Session, q: str, project_id=None, open_only=False, date_from=None, date_to=None) -> Filters:
    from app.services import knowledge_synonyms

    extra = knowledge_synonyms.expand(db, q)
    terms = query_terms(q)
    for w in extra:
        for t in query_terms(w):
            if t not in terms:
                terms.append(t)
    return Filters(terms[:40], project_id or None, bool(open_only), date_from, date_to, extra=extra)


def search(db: Session, user: User, q: str, types=None, project_id: int | None = None, open_only: bool = False,
           date_from: date | None = None, date_to: date | None = None, limit: int = 50, log_query: bool = True) -> dict:
    q = (q or "").strip()[:200]
    picked = _types(types)
    f = _filters(db, q, project_id, open_only, date_from, date_to)
    if not q or not f.terms:
        return {"q": q, "terms": [], "expanded": [], "total": 0, "counts": {t: 0 for t in picked}, "results": [], "query_id": None,
                "semantic": False}
    ranked, counts, info = _rank(db, q, f, picked, semantic=True)
    limit = max(1, min(int(limit or 50), 200))
    out = {"q": q, "terms": f.terms, "expanded": f.extra, "total": len(ranked), "counts": counts,
           "results": [_out(h, sc, f.terms) for h, sc in ranked[:limit]], "semantic": info["used"], "query_id": None}
    if info.get("error"):
        out["semantic_error"] = info["error"]
    if log_query:
        from app.models import KnowledgeQuery

        row = KnowledgeQuery(user_id=user.id, q=q, types=picked if types else [], total=len(ranked), semantic=info["used"])
        db.add(row)
        db.flush()
        out["query_id"] = row.id
    db.commit()
    return out


def sources(db: Session) -> list[dict]:
    return [{"key": k, "label": v} for k, v in SOURCES.items() if permissions.session_can(db, SOURCE_MODULE[k])]


def _source_text(h: Hit) -> str:
    lines = [f"{SOURCES[h.type]}｜{h.number} {h.title}".strip(), f"狀態：{h.status_label}" if h.status_label else ""]
    if h.date:
        lines.append(f"日期：{h.date.isoformat()}")
    if h.page:
        lines.append(f"第 {h.page} 頁")
    lines += [b for b in h.body if b]
    return "\n".join(x for x in lines if x)[:3000]


def ask(db: Session, user: User, q: str, types=None, project_id: int | None = None, open_only: bool = False) -> dict:
    q = (q or "").strip()
    if not q:
        fail(422, "請輸入問題")
    f = _filters(db, q, project_id, open_only)
    ranked = _rank(db, q, f, _types(types), semantic=True)[0] if f.terms else []
    top = ranked[:ASK_SOURCES]
    sources_ = [_out(h, s, f.terms, n=i + 1) for i, (h, s) in enumerate(top)]
    audit.log(db, user, "knowledge_ask", "knowledge", None, question=q[:200], sources=len(sources_))
    if not top:
        db.commit()
        return {"answer": "設計知識中沒有找到相關資料。請換個說法，或放寬來源與篩選條件。", "sources": [], "cited": []}
    parts = [{"kind": "source", "title": f"[{i + 1}] {SOURCES[h.type]} {h.number} {h.title}".strip(), "text": _source_text(h)}
             for i, (h, _) in enumerate(top)]
    parts.append({"kind": "text", "text": f"問題：{q}"})
    try:
        result = run(db, user, "ask", SYSTEM, parts, cite=True, max_tokens=4000, data={policy.hit_class(h.type, h.extra) for h, _ in top})
    except ManualPrompt as m:
        db.commit()
        return {"answer": "", "sources": sources_, "cited": [], "manual": manual_payload(m, "ask")}
    except AiError:
        db.commit()
        raise
    db.commit()
    return {"answer": result.text, "sources": sources_, "cited": result.cited, "provider": result.provider, "model": result.model}

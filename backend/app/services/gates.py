"""設計階段閘門（P57）。

每個專案依選用的範本分成幾個階段（預設 DR0 構想、DR1 基本設計、DR2 細部設計、DR3 試作）。
每個階段的閘門：
- 自動檢查：彙整交付、設計審查、需求、計算書、機構計算、DFMEA、試作問題、成本、圖面標註、自檢表
- 人工確認項目：工程師勾選
- 簽核：專案核准人（沒設時為管理員）簽通過／有條件通過（附條件）／不通過，留下當時的檢查快照
- 下一階段的文件送審時，前面階段閘門沒過會提醒（設定可改成擋下）
"""

from datetime import date, datetime, timezone
from io import BytesIO

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import (
    AnnotationCheck,
    CalcLink,
    CalcRun,
    CalcSheet,
    CostEstimate,
    Deliverable,
    DesignReview,
    DesignReviewAction,
    Document,
    Fmea,
    GateTemplate,
    Project,
    ProjectGate,
    ProjectGateSetting,
    PrototypeBuild,
    PrototypeIssue,
    Requirement,
    Role,
    SelfCheck,
    SystemSetting,
    User,
)
from app.services import audit
from app.services.notify import notify
from app.services.versioning import VersioningError

KEY = "gate_settings"
DEFAULTS = {"enabled": True, "on_submit": "warn", "remind_days": 3}
ON_SUBMIT = ("off", "warn", "block")
DR_STAGES = ("dr0", "dr1", "dr2", "dr3")
STATUS = {"open": "未簽核", "passed": "通過", "conditional": "有條件通過", "failed": "不通過", "waived": "豁免"}
PASSED = ("passed", "conditional", "waived")
DECISIONS = ("passed", "conditional", "failed")
LIGHT = {"green": "可簽核", "yellow": "可簽核（有提醒）", "red": "尚未符合"}
CHECK_STATUS = {"ok": "符合", "ng": "未符合", "na": "不適用"}
SEVERITIES = ("A", "B", "C")
MAX_STAGES = 10
MAX_ITEMS = 30

# 自動檢查種類：標籤、說明、預設參數
CHECKS: dict[str, dict] = {
    "deliverables_done": {"label": "交付項目已發行", "help": "這個階段（對應交付階段名稱）的交付項目都已發行或豁免", "params": {}},
    "dr_held": {"label": "設計審查已開會且通過", "help": "對應的設計審查已開會或結案，結論為通過或有條件通過", "params": {}},
    "dr_actions_closed": {"label": "設計審查待辦已結案", "help": "指定階段（空白為這個階段，all 為全部）的審查待辦都已結案",
                          "params": {"stages": []}},
    "requirements_approved": {"label": "必須需求已核定", "help": "專案「必須」的需求都已核定（沒有必須需求時不符合）", "params": {}},
    "requirements_verified": {"label": "必須需求已驗證", "help": "「必須」需求都已驗證合格，且不需重新確認", "params": {}},
    "calcs_approved": {"label": "計算書已發行且有效", "help": "專案的計算書都已發行，與圖面的關聯都是「有效」", "params": {}},
    "mech_runs_ok": {"label": "機構計算合格且最新", "help": "專案的機構計算紀錄都合格，沒有「需重新計算」", "params": {}},
    "fmea_exists": {"label": "已建立 DFMEA", "help": "專案至少有一份 DFMEA", "params": {}},
    "fmea_high_closed": {"label": "DFMEA 高優先項目已處理", "help": "AP=H 的項目都有對策並已完成或註明不採取", "params": {}},
    "proto_issues_closed": {"label": "試作問題已結案", "help": "指定嚴重度（預設 A、B）的試作問題都已結案或不處理",
                            "params": {"severities": ["A", "B"]}},
    "cost_within_target": {"label": "成本在目標內", "help": "專案最新的成本估算（優先已核定）總成本不超過專案目標成本", "params": {}},
    "annotation_clean": {"label": "圖面標註檢查無錯誤", "help": "交付文件最新版的圖面標註檢查沒有錯誤（已豁免的不算）", "params": {}},
    "self_checks_done": {"label": "自檢表已完成", "help": "交付文件的自檢表都已完成並對應最新版本", "params": {}},
}


def _c(type_: str, required: bool = True, **params) -> dict:
    return {"type": type_, "required": required, "params": {**CHECKS[type_]["params"], **params}}


DEFAULT_TEMPLATE_NAME = "機構設計一般（轉台／搖擺頭）"
DEFAULT_STAGES = [
    {"key": "dr0", "name": "DR0 構想", "dr_stage": "dr0", "milestone": "構想設計",
     "checks": [_c("deliverables_done"), _c("dr_held"), _c("requirements_approved")],
     "manual": [{"text": "客戶規格（精度、負荷、轉速、介面）已確認", "hint": "規格書或客戶會議紀錄"},
                {"text": "已比較既有機種，確認沿用與新設計範圍", "hint": "相似機種、共用件"}]},
    {"key": "dr1", "name": "DR1 基本設計", "dr_stage": "dr1", "milestone": "基本設計",
     "checks": [_c("deliverables_done"), _c("dr_held"), _c("dr_actions_closed", stages=["dr0", "dr1"]), _c("mech_runs_ok"),
                _c("cost_within_target"), _c("fmea_exists", required=False)],
     "manual": [{"text": "主要外購件（馬達、軸承、滾齒凸輪／減速機）選型已確認", "hint": "機構計算紀錄與型錄"}]},
    {"key": "dr2", "name": "DR2 細部設計", "dr_stage": "dr2", "milestone": "細部設計",
     "checks": [_c("deliverables_done"), _c("dr_held"), _c("dr_actions_closed"), _c("requirements_verified"), _c("calcs_approved"),
                _c("fmea_high_closed"), _c("annotation_clean"), _c("self_checks_done"), _c("cost_within_target", required=False)],
     "manual": []},
    {"key": "dr3", "name": "DR3 試作", "dr_stage": "dr3", "milestone": "試作",
     "checks": [_c("dr_held"), _c("proto_issues_closed"), _c("dr_actions_closed", stages=["all"]), _c("requirements_verified")],
     "manual": [{"text": "試作機精度與運轉測試報告已確認", "hint": "分度精度、重複定位、溫升、噪音"}]},
]


def fail(status: int, message: str):
    raise VersioningError(status, message)


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def today() -> date:
    from app.services import reports

    return reports.today()


def _user(u: User | None) -> dict | None:
    return {"id": u.id, "username": u.username, "display_name": u.display_name} if u else None


# ---------------------------------------------------------------- 系統設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = dict(row.value) if row else {}
    mode = v.get("on_submit", DEFAULTS["on_submit"])
    try:
        days = int(v.get("remind_days", DEFAULTS["remind_days"]))
    except (TypeError, ValueError):
        days = DEFAULTS["remind_days"]
    return {"enabled": bool(v.get("enabled", True)), "on_submit": mode if mode in ON_SUBMIT else "warn", "remind_days": max(0, min(days, 30))}


def save_config(db: Session, value: dict, user: User) -> dict:
    value = value or {}
    mode = value.get("on_submit", "warn")
    if mode not in ON_SUBMIT:
        fail(422, "送審提醒只能是 off、warn、block")
    days = value.get("remind_days", 3)
    if not isinstance(days, int) or not 0 <= days <= 30:
        fail(422, "提前提醒天數必須是 0～30")
    cfg = {"enabled": bool(value.get("enabled", True)), "on_submit": mode, "remind_days": days}
    row = db.get(SystemSetting, KEY)
    if row:
        row.value = cfg
    else:
        db.add(SystemSetting(key=KEY, value=cfg))
    audit.log(db, user, "gate_settings", "system", None, **cfg)
    db.flush()
    return cfg


# ---------------------------------------------------------------- 範本


def clean_stages(stages) -> list[dict]:
    if not isinstance(stages, list) or not stages:
        fail(422, "範本至少要有一個階段")
    if len(stages) > MAX_STAGES:
        fail(422, f"階段最多 {MAX_STAGES} 個")
    out, keys = [], set()
    for i, s in enumerate(stages, 1):
        if not isinstance(s, dict):
            fail(422, f"第 {i} 個階段格式錯誤")
        name = str(s.get("name") or "").strip()[:60]
        key = str(s.get("key") or "").strip()[:32] or f"s{i}"
        if not name:
            fail(422, f"第 {i} 個階段沒有名稱")
        if key in keys:
            fail(422, f"階段代碼「{key}」重複")
        keys.add(key)
        dr = str(s.get("dr_stage") or "")
        if dr and dr not in DR_STAGES:
            fail(422, f"{name}：對應設計審查階段只能是 {'、'.join(DR_STAGES)} 或空白")
        checks, types = [], set()
        for c in s.get("checks") or []:
            t = (c or {}).get("type")
            if t not in CHECKS:
                fail(422, f"{name}：不認得的檢查「{t}」")
            if t in types:
                fail(422, f"{name}：檢查「{CHECKS[t]['label']}」重複")
            types.add(t)
            params = dict(CHECKS[t]["params"])
            raw = (c or {}).get("params") or {}
            if t == "dr_actions_closed":
                st = [x for x in (raw.get("stages") or []) if x]
                if any(x not in (*DR_STAGES, "all") for x in st):
                    fail(422, f"{name}：待辦階段只能是 {'、'.join(DR_STAGES)} 或 all")
                params["stages"] = st
            if t == "proto_issues_closed":
                sv = [x for x in (raw.get("severities") or ["A", "B"]) if x]
                if not sv or any(x not in SEVERITIES for x in sv):
                    fail(422, f"{name}：試作問題嚴重度只能是 A、B、C")
                params["severities"] = sv
            if t in ("dr_held",) and not dr:
                fail(422, f"{name}：「{CHECKS[t]['label']}」需要設定對應的設計審查階段")
            checks.append({"type": t, "required": bool(c.get("required", True)), "params": params})
        manual, texts = [], set()
        for m in s.get("manual") or []:
            text = str((m or {}).get("text") or "").strip()[:200]
            if not text:
                continue
            if text in texts:
                fail(422, f"{name}：人工項目「{text}」重複")
            texts.add(text)
            manual.append({"text": text, "hint": str((m or {}).get("hint") or "").strip()[:200]})
        if len(checks) + len(manual) > MAX_ITEMS:
            fail(422, f"{name}：檢查與人工項目合計最多 {MAX_ITEMS} 項")
        out.append({"key": key, "name": name, "dr_stage": dr, "milestone": str(s.get("milestone") or "").strip()[:100],
                    "checks": checks, "manual": manual})
    return out


def template_out(t: GateTemplate, db: Session | None = None) -> dict:
    o = {"id": t.id, "name": t.name, "description": t.description, "stages": t.stages or [], "is_default": t.is_default,
         "is_active": t.is_active, "updated_at": t.updated_at}
    if db is not None:
        o["project_count"] = len(db.scalars(select(ProjectGateSetting.id).where(ProjectGateSetting.template_id == t.id)).all())
    return o


def templates(db: Session, active_only: bool = False) -> list[GateTemplate]:
    stmt = select(GateTemplate).order_by(GateTemplate.is_default.desc(), GateTemplate.name)
    if active_only:
        stmt = stmt.where(GateTemplate.is_active.is_(True))
    return list(db.scalars(stmt).all())


def load_template(db: Session, tid: int) -> GateTemplate:
    t = db.get(GateTemplate, tid)
    if not t:
        fail(404, "找不到閘門範本")
    return t


def save_template(db: Session, user: User, data: dict, t: GateTemplate | None = None) -> GateTemplate:
    name = str(data.get("name") or "").strip()[:100]
    if not name:
        fail(422, "請填範本名稱")
    dup = db.scalar(select(GateTemplate).where(GateTemplate.name == name, GateTemplate.id != (t.id if t else 0)))
    if dup:
        fail(409, f"已有範本「{name}」")
    stages = clean_stages(data.get("stages"))
    created = t is None
    if t is None:
        t = GateTemplate()
        db.add(t)
    t.name, t.description, t.stages = name, str(data.get("description") or ""), stages
    t.is_active = bool(data.get("is_active", True))
    if data.get("is_default"):
        for other in db.scalars(select(GateTemplate).where(GateTemplate.is_default.is_(True))).all():
            if other is not t:
                other.is_default = False
        t.is_default = True
    elif not created:
        t.is_default = False
    db.flush()
    audit.log(db, user, "gate_template_create" if created else "gate_template_update", "gate_template", t.id, name=name,
              stages=len(stages))
    return t


def delete_template(db: Session, user: User, t: GateTemplate) -> None:
    used = db.scalars(select(ProjectGateSetting).where(ProjectGateSetting.template_id == t.id)).all()
    if used:
        fail(409, f"有 {len(used)} 個專案使用這個範本，請先改用其他範本或停用")
    audit.log(db, user, "gate_template_delete", "gate_template", t.id, name=t.name)
    db.delete(t)
    db.flush()


def default_template(db: Session) -> GateTemplate | None:
    return db.scalar(select(GateTemplate).where(GateTemplate.is_default.is_(True), GateTemplate.is_active.is_(True)))


# ---------------------------------------------------------------- 專案設定


def load_project(db: Session, pid: int) -> Project:
    p = db.get(Project, pid)
    if not p:
        fail(404, "找不到專案")
    return p


def setting_of(db: Session, p: Project) -> ProjectGateSetting | None:
    return db.scalar(select(ProjectGateSetting).where(ProjectGateSetting.project_id == p.id))


def template_of(db: Session, p: Project) -> GateTemplate | None:
    s = setting_of(db, p)
    if s and s.template_id:
        return s.template
    return default_template(db)


def approvers(db: Session, p: Project) -> list[User]:
    s = setting_of(db, p)
    ids = (s.approver_ids if s else None) or []
    users = [u for u in (db.get(User, i) for i in ids) if u is not None and u.is_active]
    return users


def can_decide(db: Session, p: Project, user: User) -> bool:
    if user.role == Role.admin:
        return True
    return any(u.id == user.id for u in approvers(db, p))


def setting_out(db: Session, p: Project) -> dict:
    s = setting_of(db, p)
    t = template_of(db, p)
    return {"project_id": p.id, "template_id": s.template_id if s else None, "template": {"id": t.id, "name": t.name} if t else None,
            "approvers": [_user(u) for u in approvers(db, p)], "cost_target": s.cost_target if s else None}


def save_setting(db: Session, p: Project, user: User, data: dict) -> dict:
    s = setting_of(db, p)
    if s is None:
        s = ProjectGateSetting(project_id=p.id, approver_ids=[])
        db.add(s)
    if "template_id" in data:
        tid = data.get("template_id")
        if tid is not None:
            t = load_template(db, tid)
            if not t.is_active:
                fail(422, "範本已停用")
        s.template_id = tid
    if "approver_ids" in data:
        ids = []
        for i in data.get("approver_ids") or []:
            u = db.get(User, i)
            if not u or not u.is_active:
                fail(422, "核准人不存在或已停用")
            if u.role == Role.viewer:
                fail(422, f"{u.display_name} 是唯讀帳號，不能當核准人")
            if i not in ids:
                ids.append(i)
        s.approver_ids = ids
    if "cost_target" in data:
        v = data.get("cost_target")
        if v is not None and (not isinstance(v, (int, float)) or v <= 0):
            fail(422, "目標成本必須大於 0")
        s.cost_target = v
    db.flush()
    audit.log(db, user, "gate_project_settings", "project", p.id, template_id=s.template_id, approver_ids=s.approver_ids,
              cost_target=s.cost_target)
    return setting_out(db, p)


# ---------------------------------------------------------------- 自動檢查


class _Ctx:
    """一個專案的檢查資料（同一次評估共用查詢結果）。"""

    def __init__(self, db: Session, p: Project):
        self.db, self.p = db, p
        self._cache: dict = {}

    def get(self, key, fn):
        if key not in self._cache:
            self._cache[key] = fn()
        return self._cache[key]

    def docs(self) -> list[Document]:
        return self.get("docs", lambda: list(self.db.scalars(select(Document).where(Document.project_id == self.p.id)).all()))

    def deliverables(self, milestone: str) -> list[Deliverable]:
        return self.get(("deliv", milestone), lambda: list(self.db.scalars(
            select(Deliverable).where(Deliverable.project_id == self.p.id, Deliverable.milestone == milestone)
            .order_by(Deliverable.sort, Deliverable.id)).all()) if milestone else [])

    def stage_docs(self, stage: dict) -> list[Document]:
        """階段範圍的文件：有交付階段時用交付項目連結的文件，否則用專案全部文件。"""
        if stage.get("milestone"):
            seen, out = set(), []
            for d in self.deliverables(stage["milestone"]):
                if d.document is not None and d.document.id not in seen:
                    seen.add(d.document.id)
                    out.append(d.document)
            return out
        return self.docs()

    def reviews(self) -> list[DesignReview]:
        return self.get("reviews", lambda: list(self.db.scalars(
            select(DesignReview).where(DesignReview.project_id == self.p.id).order_by(DesignReview.id)).all()))

    def requirements(self) -> list[Requirement]:
        return self.get("reqs", lambda: [r for r in self.db.scalars(
            select(Requirement).where(Requirement.project_id == self.p.id).order_by(Requirement.id)).all()
            if r.priority == "must" and r.status != "cancelled"])


def _doc_item(d: Document, note: str = "") -> dict:
    return {"label": f"{d.full_number} {d.title}", "note": note, "link": f"/documents/{d.id}"}


def _res(status: str, detail: str, items: list | None = None) -> dict:
    return {"status": status, "detail": detail, "items": (items or [])[:50], "item_count": len(items or [])}


def _deliverables_done(cx: _Ctx, stage: dict, params: dict) -> dict:
    from app.services import deliverables

    if not stage.get("milestone"):
        return _res("na", "這個階段沒有設定對應的交付階段")
    ds = cx.deliverables(stage["milestone"])
    if not ds:
        return _res("na", f"交付清單沒有「{stage['milestone']}」階段的項目")
    bad = []
    for d in ds:
        st = deliverables.status_of(d)
        if st["status"] not in ("done", "waived"):
            label = {"not_started": "未開始", "in_work": "工作中", "in_review": "審核中"}.get(st["status"], st["status"])
            bad.append({"label": f"{d.doc_number or ''} {d.title}".strip(), "note": label + ("（逾期）" if st["overdue"] else ""),
                        "link": f"/documents/{d.document_id}" if d.document_id else f"/projects/{cx.p.id}"})
    if bad:
        return _res("ng", f"{len(ds)} 項交付中 {len(bad)} 項尚未發行", bad)
    return _res("ok", f"{len(ds)} 項交付都已發行或豁免")


def _dr_held(cx: _Ctx, stage: dict, params: dict) -> dict:
    from app.services import design_reviews as dr

    st = stage.get("dr_stage")
    rs = [r for r in cx.reviews() if r.stage == st]
    if not rs:
        return _res("ng", f"尚未建立「{dr.STAGES.get(st, st)}」")
    good = [r for r in rs if r.status in ("held", "closed") and r.conclusion in ("pass", "conditional")]
    if good:
        r = good[-1]
        return _res("ok", f"{r.number} {dr.CONCLUSIONS.get(r.conclusion, '')}（{r.held_on or '—'}）")
    items = [{"label": f"{r.number} {r.title}", "note": f"{dr.STATUS.get(r.status, r.status)}"
              + (f"，結論{dr.CONCLUSIONS.get(r.conclusion)}" if r.conclusion else ""), "link": f"/design-reviews/{r.id}"} for r in rs]
    return _res("ng", "設計審查尚未開會或結論不是通過", items)


def _dr_actions_closed(cx: _Ctx, stage: dict, params: dict) -> dict:
    from app.services import design_reviews as dr

    stages = params.get("stages") or ([stage["dr_stage"]] if stage.get("dr_stage") else ["all"])
    rs = [r for r in cx.reviews() if "all" in stages or r.stage in stages]
    if not rs:
        return _res("na", "沒有相關的設計審查")
    ids = [r.id for r in rs]
    acts = cx.db.scalars(select(DesignReviewAction).where(DesignReviewAction.review_id.in_(ids), DesignReviewAction.status == "open")
                         .order_by(DesignReviewAction.review_id, DesignReviewAction.seq)).all()
    if acts:
        items = []
        for a in acts:
            late = dr.overdue_days(a)
            items.append({"label": f"{a.review.number}-{a.seq} {a.title}",
                          "note": f"負責人 {a.owner.display_name if a.owner else '—'}" + (f"，逾期 {late} 天" if late > 0 else ""),
                          "link": f"/design-reviews/{a.review_id}"})
        return _res("ng", f"{len(acts)} 項審查待辦未結案", items)
    return _res("ok", f"{len(rs)} 場審查的待辦都已結案")


def _requirements_approved(cx: _Ctx, stage: dict, params: dict) -> dict:
    reqs = cx.requirements()
    if not reqs:
        return _res("ng", "專案沒有「必須」的需求")
    bad = [{"label": f"{r.code or r.number} {r.title}", "note": "草稿", "link": f"/requirements/{r.id}"} for r in reqs if r.status != "active"]
    if bad:
        return _res("ng", f"{len(reqs)} 項必須需求中 {len(bad)} 項尚未核定", bad)
    return _res("ok", f"{len(reqs)} 項必須需求都已核定")


def _requirements_verified(cx: _Ctx, stage: dict, params: dict) -> dict:
    from app.services import requirements as rq

    reqs = cx.requirements()
    if not reqs:
        return _res("na", "專案沒有「必須」的需求")
    infos = rq.resolve(cx.db, [lk for r in reqs for lk in r.links])
    bad = []
    for r in reqs:
        v = rq.verify_of(r, infos)
        if v["verify"] != "verified" or r.status != "active":
            note = v["verify_label"] + ("，草稿" if r.status != "active" else "") + (f"，{v['stale']} 項需重新確認" if v["stale"] else "")
            bad.append({"label": f"{r.code or r.number} {r.title}", "note": note, "link": f"/requirements/{r.id}"})
    if bad:
        return _res("ng", f"{len(reqs)} 項必須需求中 {len(bad)} 項尚未驗證完成", bad)
    return _res("ok", f"{len(reqs)} 項必須需求都已驗證")


def _calcs_approved(cx: _Ctx, stage: dict, params: dict) -> dict:
    from app.services import calcs

    ids = [d.id for d in cx.docs()]
    sheets = cx.db.scalars(select(CalcSheet).where(CalcSheet.document_id.in_(ids))).all() if ids else []
    if not sheets:
        return _res("na", "專案沒有計算書")
    bad = []
    for s in sheets:
        d = s.document
        if d.state.value == "obsolete":
            continue
        if not d.latest_released_version:
            bad.append(_doc_item(d, "計算書尚未發行"))
    links = cx.db.scalars(select(CalcLink).where(CalcLink.calc_document_id.in_([s.document_id for s in sheets]))).all()
    for lk in links:
        st = calcs.link_status(lk)
        if st == "pending":
            bad.append(_doc_item(lk.target_document, f"圖面改版後尚未重新確認（計算書 {lk.calc_document.full_number}）"))
    if bad:
        return _res("ng", f"{len(sheets)} 份計算書中有 {len(bad)} 項未完成", bad)
    return _res("ok", f"{len(sheets)} 份計算書都已發行，關聯有效")


def _mech_runs_ok(cx: _Ctx, stage: dict, params: dict) -> dict:
    from app.services import mech_calc

    ids = [d.id for d in cx.docs()]
    if not ids:
        return _res("na", "專案沒有文件，也就沒有機構計算紀錄")
    runs = cx.db.scalars(select(CalcRun).where(or_(CalcRun.document_id.in_(ids), CalcRun.calc_document_id.in_(ids)))
                         .order_by(CalcRun.id)).all()
    if not runs:
        return _res("na", "專案沒有機構計算紀錄")
    bad = []
    for r in runs:
        notes = []
        if not r.ok:
            notes.append("判定不合格")
        if mech_calc.stale_fields(cx.db, r):
            notes.append("需重新計算")
        if notes:
            tool = mech_calc.TOOLS.get(r.tool, {}).get("label", r.tool)
            bad.append({"label": f"{r.number} {r.title or tool}", "note": "、".join(notes), "link": f"/mech-calc/runs/{r.id}"})
    if bad:
        return _res("ng", f"{len(runs)} 筆機構計算中 {len(bad)} 筆不合格或需重新計算", bad)
    return _res("ok", f"{len(runs)} 筆機構計算都合格且最新")


def _fmeas(cx: _Ctx) -> list[Fmea]:
    ids = [d.id for d in cx.docs()]
    return cx.get("fmeas", lambda: list(cx.db.scalars(select(Fmea).where(Fmea.document_id.in_(ids))).all()) if ids else [])


def _fmea_exists(cx: _Ctx, stage: dict, params: dict) -> dict:
    fs = _fmeas(cx)
    if not fs:
        return _res("ng", "專案還沒有 DFMEA")
    return _res("ok", f"已有 {len(fs)} 份 DFMEA")


def _fmea_high_closed(cx: _Ctx, stage: dict, params: dict) -> dict:
    from app.services import fmea

    fs = _fmeas(cx)
    if not fs:
        return _res("na", "專案沒有 DFMEA")
    bad = []
    for f in fs:
        for r in f.rows:
            if r.ap != "H":
                continue
            if not fmea.has_action(r):
                bad.append({"label": f"{f.number} {r.item or ''} {r.failure_mode or ''}".strip(), "note": "高優先項目沒有對策",
                            "link": f"/fmeas/{f.id}"})
            elif fmea.is_open_h(r):
                bad.append({"label": f"{f.number} {r.item or ''} {r.failure_mode or ''}".strip(), "note": "對策尚未完成",
                            "link": f"/fmeas/{f.id}"})
    if bad:
        return _res("ng", f"{len(bad)} 項 AP=H 尚未處理", bad)
    return _res("ok", f"{len(fs)} 份 DFMEA 的高優先項目都已處理")


def _proto_issues_closed(cx: _Ctx, stage: dict, params: dict) -> dict:
    from app.services import prototypes

    sev = params.get("severities") or ["A", "B"]
    builds = cx.db.scalars(select(PrototypeBuild).where(PrototypeBuild.project_id == cx.p.id)).all()
    if not builds:
        return _res("na", "專案沒有試作紀錄")
    issues = cx.db.scalars(select(PrototypeIssue).where(PrototypeIssue.build_id.in_([b.id for b in builds]),
                                                        PrototypeIssue.severity.in_(sev), PrototypeIssue.status.in_(prototypes.OPEN))
                           .order_by(PrototypeIssue.id)).all()
    if issues:
        items = [{"label": f"{i.number or ''} {i.title}".strip(), "note": f"{i.severity}，{prototypes.STATUS.get(i.status, i.status)}",
                  "link": f"/prototypes/{i.build_id}"} for i in issues]
        return _res("ng", f"{len(issues)} 項嚴重度 {'、'.join(sev)} 的試作問題未結案", items)
    return _res("ok", f"嚴重度 {'、'.join(sev)} 的試作問題都已結案")


def _cost_within_target(cx: _Ctx, stage: dict, params: dict) -> dict:
    from app.services import costing

    s = setting_of(cx.db, cx.p)
    target = s.cost_target if s else None
    if not target:
        return _res("na", "專案沒有設定目標成本")
    ests = [e for e in cx.db.scalars(select(CostEstimate).where(CostEstimate.project_id == cx.p.id)
                                     .order_by(CostEstimate.updated_at.desc(), CostEstimate.id.desc())).all() if e.status != "void"]
    if not ests:
        return _res("ng", f"目標成本 {target:,.0f}，但專案沒有成本估算")
    e = next((x for x in ests if x.status == "approved"), ests[0])
    cost = costing.summary(e)["total_cost"]
    detail = f"{e.number}（{costing.STATUS.get(e.status, e.status)}）總成本 {cost:,.0f}，目標 {target:,.0f}"
    if cost > target:
        return _res("ng", detail + f"，超出 {cost - target:,.0f}", [{"label": f"{e.number} {e.title}", "note": "超出目標",
                                                                  "link": f"/estimates/{e.id}"}])
    return _res("ok", detail)


def _annotation_clean(cx: _Ctx, stage: dict, params: dict) -> dict:
    docs = [d for d in cx.stage_docs(stage) if d.latest_version is not None]
    vids = {d.latest_version.id: d for d in docs}
    checks = cx.db.scalars(select(AnnotationCheck).where(AnnotationCheck.version_id.in_(list(vids)))).all() if vids else []
    if not checks:
        return _res("na", "沒有做過標註檢查的文件")
    bad = [_doc_item(vids[c.version_id], f"{sum(1 for f in (c.findings or []) if f.get('level') == 'error')} 項錯誤")
           for c in checks if c.status == "error" and not c.waived_at]
    if bad:
        return _res("ng", f"{len(bad)} 份文件的標註檢查有錯誤", bad)
    return _res("ok", f"{len(checks)} 份文件的標註檢查都沒有錯誤")


def _self_checks_done(cx: _Ctx, stage: dict, params: dict) -> dict:
    from app.services import self_checks

    if not self_checks.enabled(cx.db):
        return _res("na", "自檢表功能未啟用")
    total, bad = 0, []
    for d in cx.stage_docs(stage):
        if d.state.value == "obsolete":
            continue
        sc = cx.db.scalar(select(SelfCheck).where(SelfCheck.document_id == d.id))
        st = self_checks.state(cx.db, d, sc)
        if not st["applicable"]:
            continue
        total += 1
        if not st["complete"]:
            bad.append(_doc_item(d, st["label"] or "未填寫" + ("（版本已更新）" if st["stale"] else "")))
    if not total:
        return _res("na", "沒有需要自檢表的文件")
    if bad:
        return _res("ng", f"{total} 份文件中 {len(bad)} 份自檢表未完成", bad)
    return _res("ok", f"{total} 份文件的自檢表都已完成")


FUNCS = {
    "deliverables_done": _deliverables_done, "dr_held": _dr_held, "dr_actions_closed": _dr_actions_closed,
    "requirements_approved": _requirements_approved, "requirements_verified": _requirements_verified,
    "calcs_approved": _calcs_approved, "mech_runs_ok": _mech_runs_ok, "fmea_exists": _fmea_exists,
    "fmea_high_closed": _fmea_high_closed, "proto_issues_closed": _proto_issues_closed,
    "cost_within_target": _cost_within_target, "annotation_clean": _annotation_clean, "self_checks_done": _self_checks_done,
}


def run_checks(cx: _Ctx, stage: dict) -> list[dict]:
    out = []
    for c in stage.get("checks") or []:
        info = CHECKS.get(c["type"])
        if not info:
            continue
        r = FUNCS[c["type"]](cx, stage, c.get("params") or {})
        out.append({"type": c["type"], "label": info["label"], "help": info["help"], "required": c.get("required", True),
                    "status_label": CHECK_STATUS[r["status"]], **r})
    return out


def light_of(checks: list[dict], manual: list[dict]) -> tuple[str, list[str]]:
    missing = [c["label"] for c in checks if c["required"] and c["status"] == "ng"]
    missing += [f"人工：{m['text']}" for m in manual if not m["done"]]
    if missing:
        return "red", missing
    if any(c["status"] == "ng" for c in checks):
        return "yellow", []
    return "green", []


# ---------------------------------------------------------------- 閘門


def _stage(t: GateTemplate | None, key: str) -> tuple[int, dict]:
    for i, s in enumerate((t.stages if t else None) or []):
        if s["key"] == key:
            return i, s
    fail(404, "找不到這個階段")


def gate_row(db: Session, p: Project, key: str, create: bool = False) -> ProjectGate | None:
    g = db.scalar(select(ProjectGate).where(ProjectGate.project_id == p.id, ProjectGate.stage_key == key))
    if g is None and create:
        g = ProjectGate(project_id=p.id, stage_key=key, manual={}, conditions=[], history=[], status="open")
        db.add(g)
        db.flush()
    return g


def _manual(stage: dict, g: ProjectGate | None) -> list[dict]:
    got = (g.manual if g else None) or {}
    return [{"text": m["text"], "hint": m.get("hint", ""), "done": bool((got.get(m["text"]) or {}).get("done")),
             "by": (got.get(m["text"]) or {}).get("by"), "at": (got.get(m["text"]) or {}).get("at")} for m in stage.get("manual") or []]


def _conditions_out(db: Session, g: ProjectGate | None, now: date | None = None) -> list[dict]:
    now = now or today()
    out = []
    for i, c in enumerate((g.conditions if g else None) or []):
        owner = db.get(User, c["owner_id"]) if c.get("owner_id") else None
        due = date.fromisoformat(c["due_date"]) if c.get("due_date") else None
        out.append({"index": i, "text": c.get("text", ""), "owner": _user(owner), "due_date": due, "done": bool(c.get("done")),
                    "done_at": c.get("done_at"), "overdue": bool(due and not c.get("done") and due < now)})
    return out


def stage_eval(db: Session, p: Project, stage: dict, g: ProjectGate | None, cx: _Ctx | None = None) -> dict:
    cx = cx or _Ctx(db, p)
    checks = run_checks(cx, stage)
    manual = _manual(stage, g)
    light, missing = light_of(checks, manual)
    return {"checks": checks, "manual": manual, "light": light, "light_label": LIGHT[light], "missing": missing}


def gate_out(db: Session, p: Project, stage: dict, g: ProjectGate | None, user: User | None, ev: dict | None = None,
             index: int = 0) -> dict:
    ev = ev or stage_eval(db, p, stage, g)
    status = g.status if g else "open"
    conds = _conditions_out(db, g)
    changed = []
    if g and status in ("passed", "conditional") and g.snapshot:
        before = {c["type"]: c["status"] for c in g.snapshot.get("checks") or []}
        changed = [c["label"] for c in ev["checks"] if before.get(c["type"]) == "ok" and c["status"] == "ng"]
    return {
        "key": stage["key"], "name": stage["name"], "index": index, "dr_stage": stage.get("dr_stage", ""),
        "milestone": stage.get("milestone", ""), **ev,
        "status": status, "status_label": STATUS[status], "comment": g.comment if g else "",
        "conditions": conds, "conditions_open": sum(1 for c in conds if not c["done"]),
        "conditions_overdue": sum(1 for c in conds if c["overdue"]),
        "requested_by": _user(g.requested_by) if g else None, "requested_at": g.requested_at if g else None,
        "decided_by": _user(g.decided_by) if g else None, "decided_at": g.decided_at if g else None,
        "snapshot": g.snapshot if g and g.snapshot else None, "changed_since": changed,
        "history": (g.history if g else None) or [],
        "ai_check": g.ai_check if g else None,
        "can_decide": bool(user and can_decide(db, p, user)),
        "can_edit": bool(user and user.role in (Role.admin, Role.engineer)),
        "can_waive": bool(user and user.role == Role.admin),
    }


def project_gates(db: Session, p: Project, user: User | None) -> dict:
    t = template_of(db, p)
    cx = _Ctx(db, p)
    stages = []
    for i, s in enumerate((t.stages if t else None) or []):
        g = gate_row(db, p, s["key"])
        stages.append(gate_out(db, p, s, g, user, stage_eval(db, p, s, g, cx), i))
    return {"project": {"id": p.id, "code": p.code, "name": p.name}, "setting": setting_out(db, p), "stages": stages,
            "can_setting": bool(user and user.role == Role.admin)}


def one_gate(db: Session, p: Project, key: str, user: User | None) -> dict:
    t = template_of(db, p)
    i, s = _stage(t, key)
    return gate_out(db, p, s, gate_row(db, p, key), user, index=i)


def _require_editor(user: User) -> None:
    if user.role not in (Role.admin, Role.engineer):
        fail(403, "沒有權限")


def _require_open(g: ProjectGate) -> None:
    if g.status in PASSED:
        fail(409, f"閘門已{STATUS[g.status]}，要修改請先重開")


def set_manual(db: Session, p: Project, key: str, user: User, text: str, done: bool) -> dict:
    _require_editor(user)
    _, s = _stage(template_of(db, p), key)
    if text not in [m["text"] for m in s.get("manual") or []]:
        fail(404, "找不到這個人工項目")
    g = gate_row(db, p, key, create=True)
    _require_open(g)
    m = dict(g.manual or {})
    m[text] = {"done": bool(done), "by": user.display_name, "at": now_utc().isoformat()} if done else {"done": False}
    g.manual = m
    db.flush()
    audit.log(db, user, "gate_manual", "project", p.id, stage=key, item=text[:60], done=bool(done))
    return one_gate(db, p, key, user)


def _approver_users(db: Session, p: Project) -> list[User]:
    us = approvers(db, p)
    if not us:
        us = list(db.scalars(select(User).where(User.role == Role.admin, User.is_active.is_(True))).all())
    return us


def request_sign(db: Session, p: Project, key: str, user: User, note: str = "") -> dict:
    _require_editor(user)
    _, s = _stage(template_of(db, p), key)
    g = gate_row(db, p, key, create=True)
    _require_open(g)
    ev = stage_eval(db, p, s, g)
    g.requested_by_id, g.requested_at = user.id, now_utc()
    db.flush()
    warn = "" if ev["light"] != "red" else f"（尚有 {len(ev['missing'])} 項未符合）"
    notify(db, _approver_users(db, p), f"請簽核閘門：{p.code} {s['name']}",
           f"{user.display_name} 請求簽核 {p.code} {p.name} 的「{s['name']}」閘門，目前{ev['light_label']}{warn}。{note}".strip(),
           f"/projects/{p.id}?tab=gates&stage={key}", exclude=user)
    audit.log(db, user, "gate_request", "project", p.id, stage=key, light=ev["light"])
    return one_gate(db, p, key, user)


def _clean_conditions(db: Session, conds) -> list[dict]:
    out = []
    for i, c in enumerate(conds or [], 1):
        text = str((c or {}).get("text") or "").strip()[:255]
        if not text:
            continue
        oid = c.get("owner_id")
        if oid is not None:
            u = db.get(User, oid)
            if not u or not u.is_active:
                fail(422, f"第 {i} 個條件的負責人不存在")
        due = c.get("due_date")
        if due:
            try:
                due = date.fromisoformat(str(due)[:10]).isoformat()
            except ValueError:
                fail(422, f"第 {i} 個條件的期限格式錯誤")
        out.append({"text": text, "owner_id": oid, "due_date": due or None, "done": False, "done_at": None})
    return out


def _hist(g: ProjectGate, action: str, user: User, **kw) -> None:
    g.history = [*(g.history or []), {"action": action, "status": g.status, "by": user.display_name, "at": now_utc().isoformat(), **kw}]


def decide(db: Session, p: Project, key: str, user: User, decision: str, comment: str = "", conditions=None) -> dict:
    if not can_decide(db, p, user):
        fail(403, "只有專案的閘門核准人或管理員可以簽核")
    if decision not in DECISIONS:
        fail(422, "簽核結果只能是通過、有條件通過、不通過")
    _, s = _stage(template_of(db, p), key)
    g = gate_row(db, p, key, create=True)
    _require_open(g)
    comment = (comment or "").strip()
    conds = _clean_conditions(db, conditions) if decision == "conditional" else []
    if decision == "conditional" and not conds:
        fail(422, "有條件通過必須填附帶條件")
    if decision == "failed" and not comment:
        fail(422, "不通過請填意見")
    ev = stage_eval(db, p, s, g)
    g.status, g.comment, g.conditions = decision, comment, conds
    g.decided_by_id, g.decided_at = user.id, now_utc()
    g.snapshot = {"light": ev["light"], "missing": ev["missing"], "at": g.decided_at.isoformat(),
                  "checks": [{k: c[k] for k in ("type", "label", "required", "status", "detail", "item_count")} for c in ev["checks"]],
                  "manual": [{"text": m["text"], "done": m["done"]} for m in ev["manual"]]}
    _hist(g, "decide", user, comment=comment, light=ev["light"], conditions=len(conds))
    db.flush()
    who = [g.requested_by] + [db.get(User, c["owner_id"]) for c in conds if c.get("owner_id")]
    notify(db, who, f"閘門{STATUS[decision]}：{p.code} {s['name']}",
           f"{user.display_name} 簽核「{s['name']}」為{STATUS[decision]}。{comment}" + (f"附帶條件 {len(conds)} 項。" if conds else ""),
           f"/projects/{p.id}?tab=gates&stage={key}", exclude=user)
    audit.log(db, user, "gate_decide", "project", p.id, stage=key, decision=decision, light=ev["light"], conditions=len(conds))
    return one_gate(db, p, key, user)


def set_condition(db: Session, p: Project, key: str, user: User, index: int, done: bool) -> dict:
    _stage(template_of(db, p), key)
    g = gate_row(db, p, key)
    if not g or not 0 <= index < len(g.conditions or []):
        fail(404, "找不到這個條件")
    c = dict(g.conditions[index])
    if not (can_decide(db, p, user) or (c.get("owner_id") == user.id)):
        fail(403, "只有條件負責人或核准人可以更新")
    c["done"], c["done_at"] = bool(done), now_utc().isoformat() if done else None
    conds = list(g.conditions)
    conds[index] = c
    g.conditions = conds
    db.flush()
    audit.log(db, user, "gate_condition", "project", p.id, stage=key, index=index, done=bool(done))
    return one_gate(db, p, key, user)


def reopen(db: Session, p: Project, key: str, user: User, reason: str) -> dict:
    if not can_decide(db, p, user):
        fail(403, "只有專案的閘門核准人或管理員可以重開")
    _stage(template_of(db, p), key)
    g = gate_row(db, p, key)
    if not g or g.status == "open":
        fail(409, "閘門還沒有簽核")
    reason = (reason or "").strip()
    if not reason:
        fail(422, "請填重開原因")
    _hist(g, "reopen", user, reason=reason, previous=g.status)
    g.status, g.comment, g.conditions, g.decided_by_id, g.decided_at = "open", "", [], None, None
    g.requested_by_id = g.requested_at = None
    g.history[-1]["status"] = "open"
    db.flush()
    audit.log(db, user, "gate_reopen", "project", p.id, stage=key, reason=reason)
    return one_gate(db, p, key, user)


def waive(db: Session, p: Project, key: str, user: User, reason: str) -> dict:
    if user.role != Role.admin:
        fail(403, "只有管理員可以豁免閘門")
    _stage(template_of(db, p), key)
    reason = (reason or "").strip()
    if not reason:
        fail(422, "豁免請填原因")
    g = gate_row(db, p, key, create=True)
    _require_open(g)
    g.status, g.comment, g.conditions = "waived", reason, []
    g.decided_by_id, g.decided_at = user.id, now_utc()
    _hist(g, "waive", user, reason=reason)
    db.flush()
    audit.log(db, user, "gate_waive", "project", p.id, stage=key, reason=reason)
    return one_gate(db, p, key, user)


# ---------------------------------------------------------------- 總覽


def overview(db: Session, user: User, mine: bool = False, overdue: bool = False) -> dict:
    rows, names = [], []
    for p in db.scalars(select(Project).where(Project.status == "active").order_by(Project.code)).all():
        t = template_of(db, p)
        if not t:
            continue
        decider = can_decide(db, p, user)
        cx = _Ctx(db, p)
        cells = []
        for i, s in enumerate(t.stages or []):
            g = gate_row(db, p, s["key"])
            status = g.status if g else "open"
            light = None
            if status in ("open", "failed"):
                light = stage_eval(db, p, s, g, cx)["light"]
            conds = _conditions_out(db, g)
            cells.append({"key": s["key"], "name": s["name"], "index": i, "status": status, "status_label": STATUS[status],
                          "light": light, "requested": bool(g and g.requested_at and status in ("open", "failed")),
                          "conditions_open": sum(1 for c in conds if not c["done"]),
                          "conditions_overdue": sum(1 for c in conds if c["overdue"]),
                          "decided_at": g.decided_at if g else None})
            if s["name"] not in names:
                names.append(s["name"])
        to_sign = [c for c in cells if c["requested"]] if decider else []
        if mine and not to_sign:
            continue
        if overdue and not any(c["conditions_overdue"] for c in cells):
            continue
        current = next((c for c in cells if c["status"] not in PASSED), None)
        rows.append({"project": {"id": p.id, "code": p.code, "name": p.name}, "template": {"id": t.id, "name": t.name},
                     "cells": cells, "current": current["name"] if current else "全部通過", "to_sign": len(to_sign)})
    return {"rows": rows, "stage_names": names}


def my_counts(db: Session, user: User) -> dict:
    """首頁待辦：待我簽核的閘門、我負責的附帶條件。"""
    to_sign, conds = [], []
    gs = db.scalars(select(ProjectGate).where(ProjectGate.status.in_(("open", "failed", "conditional")))).all()
    now = today()
    for g in gs:
        p = g.project
        if p.status != "active":
            continue
        t = template_of(db, p)
        name = next((s["name"] for s in (t.stages if t else []) if s["key"] == g.stage_key), g.stage_key)
        link = f"/projects/{p.id}?tab=gates&stage={g.stage_key}"
        if g.status in ("open", "failed") and g.requested_at and can_decide(db, p, user):
            to_sign.append({"project_code": p.code, "project_name": p.name, "stage": name, "requested_at": g.requested_at, "link": link})
        if g.status == "conditional":
            for c in _conditions_out(db, g, now):
                if not c["done"] and c["owner"] and c["owner"]["id"] == user.id:
                    conds.append({"project_code": p.code, "stage": name, "text": c["text"], "due_date": c["due_date"],
                                  "overdue": c["overdue"], "link": link})
    return {"gates_to_sign": to_sign, "gate_conditions": conds}


# ---------------------------------------------------------------- 送審提醒


def _stage_of_doc(db: Session, d: Document) -> tuple[Project, GateTemplate, int, dict] | None:
    if not d.project_id:
        return None
    p = d.project if getattr(d, "project", None) is not None else db.get(Project, d.project_id)
    t = template_of(db, p)
    if not t:
        return None
    ms = db.scalars(select(Deliverable.milestone).where(Deliverable.document_id == d.id)).all()
    for i, s in enumerate(t.stages or []):
        if s.get("milestone") and s["milestone"] in ms:
            return p, t, i, s
    return None


def precheck(db: Session, docs: list[Document]) -> dict:
    cfg = get_config(db)
    out = {"enabled": cfg["enabled"], "on_submit": cfg["on_submit"], "items": [], "blocked": False}
    if not cfg["enabled"] or cfg["on_submit"] == "off" or not docs:
        return out
    seen = set()
    for d in docs:
        hit = _stage_of_doc(db, d)
        if not hit:
            continue
        p, t, idx, stage = hit
        for prev in (t.stages or [])[:idx]:
            g = gate_row(db, p, prev["key"])
            status = g.status if g else "open"
            if status in PASSED or (p.id, prev["key"]) in seen:
                continue
            seen.add((p.id, prev["key"]))
            out["items"].append({"project": {"id": p.id, "code": p.code}, "stage_key": prev["key"], "stage": prev["name"],
                                 "status": status, "status_label": STATUS[status], "for_stage": stage["name"],
                                 "for_document": {"id": d.id, "full_number": d.full_number},
                                 "link": f"/projects/{p.id}?tab=gates&stage={prev['key']}"})
    out["blocked"] = cfg["on_submit"] == "block" and bool(out["items"])
    return out


def submit_guard(db: Session, docs: list[Document]) -> None:
    r = precheck(db, docs)
    if r["blocked"]:
        x = r["items"][0]
        more = f" 等 {len(r['items'])} 個閘門" if len(r["items"]) > 1 else ""
        fail(422, f"{x['for_document']['full_number']} 屬於「{x['for_stage']}」，但 {x['project']['code']} 的「{x['stage']}」閘門"
                  f"{x['status_label']}{more}，請先完成閘門簽核")


# ---------------------------------------------------------------- 提醒


def send_reminders(db: Session, now: date | None = None) -> dict:
    now = now or today()
    cfg = get_config(db)
    if not cfg["enabled"]:
        return {"gate_conditions_due": 0, "gate_conditions_overdue": 0}
    from datetime import timedelta

    limit = now + timedelta(days=cfg["remind_days"])
    due = overdue = 0
    for g in db.scalars(select(ProjectGate).where(ProjectGate.status == "conditional")).all():
        if g.reminded_on == now:
            continue
        p = g.project
        t = template_of(db, p)
        name = next((s["name"] for s in (t.stages if t else []) if s["key"] == g.stage_key), g.stage_key)
        sent = False
        for c in _conditions_out(db, g, now):
            if c["done"] or not c["due_date"] or c["due_date"] > limit:
                continue
            owner = db.get(User, c["owner"]["id"]) if c["owner"] else None
            late = (now - c["due_date"]).days
            if late > 0:
                overdue += 1
                title = f"閘門附帶條件逾期 {late} 天：{p.code} {name}"
                users = [owner, *approvers(db, p)]
            else:
                due += 1
                title = f"閘門附帶條件{'今天' if late == 0 else f'{-late} 天後'}到期：{p.code} {name}"
                users = [owner]
            notify(db, users, title, f"{c['text']}（期限 {c['due_date']}）", f"/projects/{p.id}?tab=gates&stage={g.stage_key}")
            sent = True
        if sent:
            g.reminded_on = now
    db.flush()
    return {"gate_conditions_due": due, "gate_conditions_overdue": overdue}


# ---------------------------------------------------------------- 匯出


def export_gate(db: Session, p: Project, key: str, user: User) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    from app.services import reports

    o = one_gate(db, p, key, user)
    wb = Workbook()
    ws = wb.active
    ws.title = "閘門審查表"
    bold = Font(bold=True)
    fills = {"ok": "C6EFCE", "ng": "F8CBAD", "na": "EDEDED"}
    ws.append([f"{p.code} {p.name}：{o['name']} 閘門審查表"])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append(["狀態", o["status_label"], "燈號", o["light_label"]])
    ws.append(["簽核人", (o["decided_by"] or {}).get("display_name", ""), "簽核時間",
               reports.local(o["decided_at"]).strftime("%Y-%m-%d %H:%M") if o["decided_at"] else ""])
    ws.append(["意見", o["comment"]])
    ws.append([])
    ws.append(["自動檢查", "必要", "結果", "說明", "未符合項目"])
    for c in ws[ws.max_row]:
        c.font = bold
    for c in o["checks"]:
        ws.append([c["label"], "必要" if c["required"] else "提醒", c["status_label"], c["detail"],
                   "\n".join(f"{i['label']}（{i['note']}）" if i.get("note") else i["label"] for i in c["items"])])
        ws.cell(ws.max_row, 3).fill = PatternFill("solid", fgColor=fills[c["status"]])
        ws.cell(ws.max_row, 5).alignment = Alignment(wrap_text=True, vertical="top")
    if o["manual"]:
        ws.append([])
        ws.append(["人工確認", "", "結果", "確認人"])
        for c in ws[ws.max_row]:
            c.font = bold
        for m in o["manual"]:
            ws.append([m["text"], "", "已確認" if m["done"] else "未確認", m["by"] or ""])
    if o["conditions"]:
        ws.append([])
        ws.append(["附帶條件", "負責人", "期限", "完成"])
        for c in ws[ws.max_row]:
            c.font = bold
        for c in o["conditions"]:
            ws.append([c["text"], (c["owner"] or {}).get("display_name", ""), str(c["due_date"] or ""), "已完成" if c["done"] else "未完成"])
    for col, w in zip("ABCDE", (34, 12, 12, 44, 60)):
        ws.column_dimensions[col].width = w
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()

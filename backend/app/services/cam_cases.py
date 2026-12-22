"""P87 滾齒凸輪設計案例庫：每個滾齒凸輪設計一筆案例（關鍵參數、設計與實測精度、判定、經驗摘要），
連到機構計算紀錄與圖面；彙整這些圖面與機種後來出過的問題；依參數找相似案例、並排比較、設計範圍統計。

效能：清單的問題數用彙總查詢（各來源一個 GROUP BY），相關問題用 P85 知識搜尋的轉接函式依 id 載入。
"""

from __future__ import annotations

import io
import statistics
from urllib.parse import urlencode

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    CalcRun,
    CamCase,
    CamCaseLink,
    ChangeNoticeItem,
    Document,
    FieldReport,
    Lesson,
    Machine,
    Project,
    PrototypeIssue,
    PurchasedPart,
    QualityIssue,
    Role,
    User,
    lesson_documents,
)
from app.services import audit

CAM_TYPES = {"lead": "等導程滾齒凸輪（NC 轉台、搖擺頭）", "index": "分度凸輪（分割器）"}
AXES = {"c": "C 軸（旋轉）", "tilt": "A／B 傾斜軸", "head": "搖擺頭"}
STATUS = {"design": "設計中", "prototype": "試作", "production": "量產", "obsolete": "停用"}
VERDICT = {"good": "良好", "issue": "有問題", "unknown": "未評估"}
ROLES = {"cam": "凸輪圖", "turret": "轉塔圖", "assembly": "組立", "other": "其他"}

# key、中文、單位、型別（int / float / str）
FIELDS: list[tuple[str, str, str, str]] = [
    ("z", "轉塔滾子數 Z", "顆", "int"), ("starts", "凸輪頭數 n", "頭", "int"), ("stops", "分度數 N", "等分", "int"),
    ("turret_r", "滾子節圓半徑 R", "mm", "float"), ("center", "中心距 C", "mm", "float"),
    ("roller_d", "滾子外徑", "mm", "float"), ("roller_w", "滾子寬度", "mm", "float"), ("wrap", "凸輪包角", "°", "float"),
    ("theta_h", "分度期凸輪角 θh", "°", "float"), ("curve", "運動曲線", "", "str"),
    ("pressure_max", "最大壓力角", "°", "float"), ("preload", "每顆滾子預壓力", "N", "float"), ("preload_note", "預壓調整方式", "", "str"),
    ("ratio", "減速比 i", "", "float"), ("max_rpm", "轉盤最高轉速", "rpm", "float"),
    ("t_rated", "常用輸出扭矩", "N·m", "float"), ("t_max", "最大輸出扭矩", "N·m", "float"),
    ("cam_material", "凸輪材料", "", "str"), ("cam_hardness", "凸輪硬度", "", "str"),
    ("acc_design", "分度精度（設計）", "″", "float"), ("acc_measured", "分度精度（實測）", "″", "float"),
    ("repeat_measured", "重複精度（實測）", "″", "float"), ("backlash", "背隙", "″", "float"),
]
FIELD = {k: (label, unit, kind) for k, label, unit, kind in FIELDS}
NUMERIC = [k for k, _, _, kind in FIELDS if kind != "str"]

# 從計算紀錄帶入：工具 → [(案例欄位, "in"／"out", 鍵)]
RUN_MAP: dict[str, list[tuple[str, str, str]]] = {
    "cam_lead": [("z", "in", "z"), ("starts", "in", "starts"), ("turret_r", "in", "turret_r"), ("center", "in", "center"),
                 ("roller_d", "in", "roller_d"), ("roller_w", "in", "roller_w"), ("wrap", "in", "wrap"), ("curve", "in", "curve"),
                 ("pressure_max", "out", "pressure_angle"), ("ratio", "out", "ratio")],
    "cam_index": [("stops", "in", "stops"), ("theta_h", "in", "theta_h"), ("turret_r", "in", "turret_r"), ("center", "in", "center"),
                  ("roller_d", "in", "roller_d"), ("curve", "in", "curve"), ("pressure_max", "out", "pressure_angle")],
    "roller_cam": [("z", "in", "z"), ("starts", "in", "starts"), ("turret_r", "in", "turret_r"), ("roller_d", "in", "roller_d"),
                   ("roller_w", "in", "roller_w"), ("preload", "in", "preload"), ("t_rated", "in", "torque"), ("t_max", "in", "torque_max"),
                   ("ratio", "out", "ratio"), ("max_rpm", "out", "table_rpm")],
    "axis_motor": [("max_rpm", "out", "table_rpm")],
    "index_budget": [("acc_design", "out", "rss")],
    "iso230": [("acc_measured", "out", "a"), ("repeat_measured", "out", "r")],
}
CAM_TYPE_OF_TOOL = {"cam_lead": "lead", "cam_index": "index"}

# 相似度權重（滾子數與分度數視為同一項：等導程用 Z、分度凸輪用 N）
WEIGHTS = {"center": 3, "turret_r": 3, "count": 2, "roller_d": 2, "wrap": 1, "preload": 1, "t_max": 1, "max_rpm": 1}
WEIGHT_LABEL = {"center": "中心距 C", "turret_r": "滾子節圓半徑 R", "count": "滾子數／分度數", "roller_d": "滾子外徑",
                "wrap": "凸輪包角", "preload": "預壓力", "t_max": "最大輸出扭矩", "max_rpm": "轉盤最高轉速"}
MIN_WEIGHT = 0.4
OTHER_TYPE = 0.7

ISSUE_TYPES = ("quality", "field", "proto", "lesson", "ecn")
ISSUE_LABEL = {"quality": "品質異常／8D", "field": "現場回報", "proto": "試作問題", "lesson": "設計經驗", "ecn": "ECN"}


def fail(status: int, message: str):
    raise HTTPException(status, message)


def _editor(user: User) -> None:
    if user.role not in (Role.admin, Role.engineer):
        fail(403, "只有工程師與管理員可以編輯凸輪案例")


def _num(v):
    return None if v is None else (f"{v:g}" if isinstance(v, float) else str(v))


# ---------------------------------------------------------------- 載入與輸出


def _opts():
    return (selectinload(CamCase.model_document), selectinload(CamCase.project), selectinload(CamCase.roller_part),
            selectinload(CamCase.created_by), selectinload(CamCase.links))


def get(db: Session, cid: int) -> CamCase:
    c = db.scalar(select(CamCase).where(CamCase.id == cid).options(*_opts()))
    if c is None:
        fail(404, "找不到凸輪案例")
    return c


def _count(c: CamCase) -> int | None:
    return c.z if c.cam_type == "lead" else c.stops


def out(c: CamCase, issues: dict | None = None) -> dict:
    d = {
        "id": c.id, "number": c.number, "title": c.title, "cam_type": c.cam_type, "cam_type_label": CAM_TYPES.get(c.cam_type, c.cam_type),
        "axis": c.axis, "axis_label": AXES.get(c.axis, c.axis), "status": c.status, "status_label": STATUS.get(c.status, c.status),
        "verdict": c.verdict, "verdict_label": VERDICT.get(c.verdict, c.verdict), "summary": c.summary,
        "model": {"id": c.model_document.id, "number": c.model_document.full_number, "title": c.model_document.title}
        if c.model_document else None,
        "project": {"id": c.project.id, "code": c.project.code, "name": c.project.name} if c.project else None,
        "roller_part": {"id": c.roller_part.id, "part_number": c.roller_part.part_number, "name": c.roller_part.name,
                        "model_no": c.roller_part.model_no} if c.roller_part else None,
        "created_by": c.created_by.display_name if c.created_by else "",
        "updated_at": c.updated_at.isoformat() if c.updated_at else None,
        **{k: getattr(c, k) for k, *_ in FIELDS},
        "checks": c.checks or [],
        "acc_over": c.acc_design is not None and c.acc_measured is not None and c.acc_measured > c.acc_design,
    }
    if issues is not None:
        d["issues"] = issues.get(c.id, {"total": 0, "open": 0})
    return d


def _clean(db: Session, data: dict, c: CamCase) -> None:
    if "title" in data:
        c.title = (data.get("title") or "").strip()[:200]
    for key, allowed in (("cam_type", CAM_TYPES), ("axis", AXES), ("status", STATUS), ("verdict", VERDICT)):
        if key in data:
            if data[key] not in allowed:
                fail(422, f"{key} 不正確")
            setattr(c, key, data[key])
    if "summary" in data:
        c.summary = (data.get("summary") or "").strip()
    for k, (label, _, kind) in FIELD.items():
        if k not in data:
            continue
        v = data[k]
        if kind == "str":
            setattr(c, k, (str(v) if v is not None else "").strip()[:200])
            continue
        if v in (None, ""):
            setattr(c, k, None)
            continue
        try:
            v = float(v)
        except (TypeError, ValueError):
            fail(422, f"{label}要填數字")
        if kind == "int":
            if v != int(v) or v < 1:
                fail(422, f"{label}要填正整數")
            v = int(v)
        elif v < 0:
            fail(422, f"{label}不能是負數")
        setattr(c, k, v)
    if c.center is not None and c.turret_r is not None and c.center <= c.turret_r:
        fail(422, "中心距 C 要大於滾子節圓半徑 R")
    for key, model, msg in (("model_document_id", Document, "機種"), ("project_id", Project, "專案"), ("roller_part_id", PurchasedPart, "滾子料號")):
        if key in data:
            v = data[key] or None
            if v is not None and db.get(model, v) is None:
                fail(422, f"找不到{msg}")
            setattr(c, key, v)
    if not c.title:
        fail(422, "請輸入案例名稱")


def _next_number(db: Session) -> str:
    last = db.scalar(select(func.max(CamCase.number)).where(CamCase.number.like("CC-%")))
    n = int(last[3:]) + 1 if last and last[3:].isdigit() else 1
    return f"CC-{n:04d}"


def _set_links(db: Session, c: CamCase, links: list[dict]) -> None:
    seen = set()
    keep = []
    for ln in links:
        kind, ref = ln.get("kind"), ln.get("ref_id")
        if kind not in ("calc", "document") or not isinstance(ref, int) or (kind, ref) in seen:
            fail(422, "連結不正確")
        if db.get(CalcRun if kind == "calc" else Document, ref) is None:
            fail(422, "找不到連結的計算紀錄或圖面")
        role = ln.get("role") or ("" if kind == "calc" else "other")
        if kind == "document" and role not in ROLES:
            fail(422, "圖面用途不正確")
        seen.add((kind, ref))
        old = next((x for x in c.links if x.kind == kind and x.ref_id == ref), None)
        if old:
            old.role = role
            keep.append(old)
        else:
            keep.append(CamCaseLink(kind=kind, ref_id=ref, role=role))
    c.links = keep


def create(db: Session, user: User, data: dict) -> CamCase:
    _editor(user)
    c = CamCase(number=_next_number(db), created_by_id=user.id, links=[])
    _clean(db, {"cam_type": "lead", "axis": "c", "status": "design", "verdict": "unknown", **data}, c)
    if "links" in data:
        _set_links(db, c, data["links"] or [])
    db.add(c)
    db.flush()
    audit.log(db, user, "cam_case_create", "cam_case", c.id, number=c.number)
    db.commit()
    return get(db, c.id)


def update(db: Session, user: User, c: CamCase, data: dict) -> CamCase:
    _editor(user)
    _clean(db, data, c)
    if "checks" in data:
        from app.services.ai.cam_ai import clean_checks

        c.checks = clean_checks(data["checks"], c.checks)
    if "links" in data:
        _set_links(db, c, data["links"] or [])
    audit.log(db, user, "cam_case_update", "cam_case", c.id, number=c.number)
    db.commit()
    return get(db, c.id)


def delete(db: Session, user: User, c: CamCase) -> None:
    _editor(user)
    audit.log(db, user, "cam_case_delete", "cam_case", c.id, number=c.number)
    db.delete(c)
    db.commit()


# ---------------------------------------------------------------- 連結明細


def links_out(db: Session, c: CamCase) -> list[dict]:
    from app.services.mech_calc import TOOLS

    calc_ids = [x.ref_id for x in c.links if x.kind == "calc"]
    doc_ids = [x.ref_id for x in c.links if x.kind == "document"]
    runs = {r.id: r for r in db.scalars(select(CalcRun).where(CalcRun.id.in_(calc_ids)))} if calc_ids else {}
    docs = {d.id: d for d in db.scalars(select(Document).where(Document.id.in_(doc_ids)))} if doc_ids else {}
    out_ = []
    for x in c.links:
        if x.kind == "calc" and x.ref_id in runs:
            r = runs[x.ref_id]
            out_.append({"kind": "calc", "ref_id": r.id, "role": "", "number": r.number, "title": r.title,
                         "tool": r.tool, "tool_label": TOOLS.get(r.tool, {}).get("label", r.tool), "ok": r.ok, "link": f"/mech-calc/runs/{r.id}"})
        elif x.kind == "document" and x.ref_id in docs:
            d = docs[x.ref_id]
            out_.append({"kind": "document", "ref_id": d.id, "role": x.role, "role_label": ROLES.get(x.role, x.role),
                         "number": d.full_number, "title": d.title, "link": f"/documents/{d.id}"})
    return out_


# ---------------------------------------------------------------- 從計算紀錄帶入


def from_runs(db: Session, run_ids: list[int]) -> dict:
    """依工具對照表取出建議值；同一欄位以後面的計算紀錄為準。前端確認後才寫入。"""
    if not run_ids or len(run_ids) > 20:
        fail(422, "請選 1～20 筆計算紀錄")
    runs = db.scalars(select(CalcRun).where(CalcRun.id.in_(run_ids)).order_by(CalcRun.id)).all()
    if len(runs) != len(set(run_ids)):
        fail(404, "找不到計算紀錄")
    values: dict = {}
    sources: dict = {}
    cam_type = None
    skipped = []
    for r in runs:
        mp = RUN_MAP.get(r.tool)
        if not mp:
            skipped.append(r.number)
            continue
        cam_type = CAM_TYPE_OF_TOOL.get(r.tool, cam_type)
        outs = {o["key"]: o.get("value") for o in (r.outputs or [])}
        for field_, where, key in mp:
            v = (r.inputs or {}).get(key) if where == "in" else outs.get(key)
            if v in (None, ""):
                continue
            kind = FIELD[field_][2]
            if kind == "int":
                v = int(round(float(v)))
            elif kind == "float":
                v = round(float(v), 4)
            values[field_] = v
            sources[field_] = {"run_id": r.id, "number": r.number, "tool": r.tool}
    if cam_type:
        values["cam_type"] = cam_type
    return {"values": values, "sources": sources, "skipped": skipped,
            "links": [{"kind": "calc", "ref_id": r.id} for r in runs if r.tool in RUN_MAP]}


def calc_query(c: CamCase) -> str:
    """帶進凸輪計算：/mech-calc 的預填 query。"""
    if c.cam_type == "index":
        keys = ["stops", "theta_h", "turret_r", "center", "roller_d", "curve"]
        tool = "cam_index"
    else:
        keys = ["z", "starts", "turret_r", "center", "roller_d", "roller_w", "wrap", "curve"]
        tool = "cam_lead"
    q = {"tool": tool}
    for k in keys:
        v = getattr(c, k)
        if v not in (None, ""):
            q[k] = _num(v) if not isinstance(v, str) else v
    return urlencode(q)


# ---------------------------------------------------------------- 相關問題


def _issue_ids(db: Session, doc_ids: list[int], model_ids: list[int]) -> dict[str, list[tuple[int, int]]]:
    """回傳各來源 (記錄 id, 案例關聯鍵) 用的 id 清單；doc_ids／model_ids 為空時略過該條件。"""
    res: dict[str, set[int]] = {t: set() for t in ISSUE_TYPES}
    machine_ids = list(db.scalars(select(Machine.id).where(Machine.model_document_id.in_(model_ids)))) if model_ids else []
    conds = []
    if doc_ids:
        conds.append(QualityIssue.document_id.in_(doc_ids))
    if machine_ids:
        conds.append(QualityIssue.machine_id.in_(machine_ids))
    if conds:
        res["quality"] |= set(db.scalars(select(QualityIssue.id).where(or_(*conds), QualityIssue.status != "cancelled")))
    conds = []
    if doc_ids:
        conds.append(FieldReport.document_id.in_(doc_ids))
    if machine_ids:
        conds.append(FieldReport.machine_id.in_(machine_ids))
    if conds:
        res["field"] |= set(db.scalars(select(FieldReport.id).where(or_(*conds))))
    if doc_ids:
        res["proto"] |= set(db.scalars(select(PrototypeIssue.id).where(PrototypeIssue.document_id.in_(doc_ids))))
        res["lesson"] |= set(db.scalars(select(lesson_documents.c.lesson_id).join(Lesson, Lesson.id == lesson_documents.c.lesson_id)
                                        .where(lesson_documents.c.document_id.in_(doc_ids), Lesson.status == "active")))
        res["ecn"] |= set(db.scalars(select(ChangeNoticeItem.ecn_id).where(ChangeNoticeItem.document_id.in_(doc_ids))))
    return {t: sorted(v) for t, v in res.items()}


def related(db: Session, c: CamCase, top: int = 10) -> dict:
    from app.services.knowledge import ADAPTERS, Filters

    doc_ids = [x.ref_id for x in c.links if x.kind == "document"]
    if c.model_document_id:
        doc_ids.append(c.model_document_id)
    ids = _issue_ids(db, doc_ids, [c.model_document_id] if c.model_document_id else [])
    groups = []
    for t in ISSUE_TYPES:
        hits = ADAPTERS[t](db, Filters([], ids=ids[t])) if ids[t] else []
        hits.sort(key=lambda h: (not h.is_open, -(h.id)))
        groups.append({"type": t, "label": ISSUE_LABEL[t], "total": len(hits), "open": sum(1 for h in hits if h.is_open),
                       "items": [{"id": h.id, "number": h.number, "title": h.title, "status_label": h.status_label,
                                  "is_open": bool(h.is_open), "date": h.date.isoformat() if h.date else None, "link": h.link}
                                 for h in hits[:top]]})
    return {"groups": groups, "total": sum(g["total"] for g in groups), "open": sum(g["open"] for g in groups)}


def issue_counts(db: Session, cases: list[CamCase]) -> dict[int, dict]:
    """清單用：各案例的問題數與未結案數（不含設計經驗；固定查詢數）。"""
    if not cases:
        return {}
    links = db.execute(select(CamCaseLink.case_id, CamCaseLink.ref_id).where(
        CamCaseLink.case_id.in_([c.id for c in cases]), CamCaseLink.kind == "document")).all()
    docs_of: dict[int, set[int]] = {c.id: ({c.model_document_id} if c.model_document_id else set()) for c in cases}
    for cid, ref in links:
        docs_of[cid].add(ref)
    all_docs = set().union(*docs_of.values())
    model_ids = {c.model_document_id for c in cases if c.model_document_id}
    mach = dict(db.execute(select(Machine.id, Machine.model_document_id).where(Machine.model_document_id.in_(model_ids))).all()) \
        if model_ids else {}
    from app.services.quality import OPEN as Q_OPEN

    rows: list[tuple[int | None, int | None, bool]] = []  # (document_id, machine_id, is_open)
    if all_docs or mach:
        conds = [QualityIssue.document_id.in_(all_docs)] + ([QualityIssue.machine_id.in_(list(mach))] if mach else [])
        rows += [(d, m, s in Q_OPEN) for d, m, s in db.execute(select(QualityIssue.document_id, QualityIssue.machine_id, QualityIssue.status)
                                                               .where(or_(*conds), QualityIssue.status != "cancelled"))]
        conds = [FieldReport.document_id.in_(all_docs)] + ([FieldReport.machine_id.in_(list(mach))] if mach else [])
        rows += [(d, m, s in ("open", "acknowledged")) for d, m, s in db.execute(
            select(FieldReport.document_id, FieldReport.machine_id, FieldReport.status).where(or_(*conds)))]
    if all_docs:
        from app.services.prototypes import OPEN as P_OPEN

        rows += [(d, None, s in P_OPEN) for d, s in db.execute(
            select(PrototypeIssue.document_id, PrototypeIssue.status).where(PrototypeIssue.document_id.in_(all_docs)))]
    res = {}
    for c in cases:
        ds = docs_of[c.id]
        mine = [o for d, m, o in rows if d in ds or (m is not None and mach.get(m) == c.model_document_id and c.model_document_id)]
        res[c.id] = {"total": len(mine), "open": sum(1 for o in mine if o)}
    return res


# ---------------------------------------------------------------- 清單


def listing(db: Session, q: str = "", cam_type: str = "", axis: str = "", status: str = "", verdict: str = "",
            model_document_id: int | None = None) -> list[dict]:
    stmt = select(CamCase).options(*_opts()).order_by(CamCase.number.desc())
    if cam_type:
        stmt = stmt.where(CamCase.cam_type == cam_type)
    if axis:
        stmt = stmt.where(CamCase.axis == axis)
    if status:
        stmt = stmt.where(CamCase.status == status)
    if verdict:
        stmt = stmt.where(CamCase.verdict == verdict)
    if model_document_id:
        stmt = stmt.where(CamCase.model_document_id == model_document_id)
    if q.strip():
        k = f"%{q.strip()}%"
        stmt = stmt.where(or_(CamCase.number.ilike(k), CamCase.title.ilike(k), CamCase.summary.ilike(k),
                              CamCase.cam_material.ilike(k), CamCase.preload_note.ilike(k)))
    rows = db.scalars(stmt).all()
    counts = issue_counts(db, rows)
    return [out(c, counts) for c in rows]


# ---------------------------------------------------------------- 相似案例


def _params(src) -> dict:
    get_ = (lambda k: src.get(k)) if isinstance(src, dict) else (lambda k: getattr(src, k, None))
    ct = get_("cam_type") or "lead"
    d = {k: get_(k) for k in ("center", "turret_r", "roller_d", "wrap", "preload", "t_max", "max_rpm")}
    d["count"] = get_("z") if ct == "lead" else get_("stops")
    out_ = {}
    for k, v in d.items():
        try:
            out_[k] = float(v) if v not in (None, "") else None
        except (TypeError, ValueError):
            fail(422, f"{WEIGHT_LABEL[k]}要填數字")
    return {"cam_type": ct, **out_}


def score(a: dict, b: dict) -> tuple[float | None, list[dict]]:
    total = sum(WEIGHTS.values())
    used = 0.0
    acc = 0.0
    diffs = []
    for k, w in WEIGHTS.items():
        x, y = a.get(k), b.get(k)
        if x is None or y is None:
            continue
        m = max(abs(x), abs(y))
        d = 0.0 if m == 0 else min(abs(x - y) / m, 1.0)
        used += w
        acc += w * d
        diffs.append({"key": k, "label": WEIGHT_LABEL[k], "query": x, "case": y,
                      "pct": None if x == 0 else round((y - x) / abs(x) * 100, 1)})
    if used < total * MIN_WEIGHT:
        return None, diffs
    s = 1 - acc / used
    if a.get("cam_type") != b.get("cam_type"):
        s *= OTHER_TYPE
    return round(s, 3), diffs


def similar(db: Session, params: dict, exclude_id: int | None = None, top: int = 10, cam_type_only: bool = False) -> dict:
    a = _params(params)
    if sum(WEIGHTS[k] for k in WEIGHTS if a.get(k) is not None) < sum(WEIGHTS.values()) * MIN_WEIGHT:
        fail(422, "參數太少：至少要填中心距、滾子節圓半徑與滾子數（或分度數）")
    stmt = select(CamCase).options(*_opts())
    if exclude_id:
        stmt = stmt.where(CamCase.id != exclude_id)
    if cam_type_only:
        stmt = stmt.where(CamCase.cam_type == a["cam_type"])
    cand = []
    for c in db.scalars(stmt).all():
        s, diffs = score(a, _params(c))
        if s is not None:
            cand.append((s, c, diffs))
    cand.sort(key=lambda x: (-x[0], x[1].number))
    cand = cand[:top]
    counts = issue_counts(db, [c for _, c, _ in cand])
    return {"query": a, "results": [{**out(c, counts), "similarity": s, "diffs": diffs} for s, c, diffs in cand]}


# ---------------------------------------------------------------- 比較與範圍


def compare(db: Session, ids: list[int]) -> dict:
    ids = list(dict.fromkeys(ids))
    if not 2 <= len(ids) <= 4:
        fail(422, "請選 2～4 筆案例比較")
    cases = db.scalars(select(CamCase).where(CamCase.id.in_(ids)).options(*_opts())).all()
    if len(cases) != len(ids):
        fail(404, "找不到凸輪案例")
    cases.sort(key=lambda c: ids.index(c.id))
    counts = issue_counts(db, cases)
    extra = [("cam_type", "型式", "", lambda c: CAM_TYPES.get(c.cam_type)), ("axis", "軸", "", lambda c: AXES.get(c.axis)),
             ("model", "機種", "", lambda c: c.model_document.full_number if c.model_document else None),
             ("status", "狀態", "", lambda c: STATUS.get(c.status)), ("verdict", "判定", "", lambda c: VERDICT.get(c.verdict)),
             ("roller_part", "滾子料號", "", lambda c: c.roller_part.part_number if c.roller_part else None),
             ("issues", "問題數（未結案）", "", lambda c: f"{counts[c.id]['total']}（{counts[c.id]['open']}）")]
    rows = []
    for key, label, unit, fn in extra + [(k, lb, u, (lambda c, k=k: getattr(c, k))) for k, lb, u, _ in FIELDS]:
        vals = [fn(c) for c in cases]
        present = [v for v in vals if v not in (None, "")]
        rows.append({"key": key, "label": label, "unit": unit, "values": vals,
                     "differs": len(present) > 1 and len(set(map(str, present))) > 1})
    return {"cases": [out(c, counts) for c in cases], "rows": rows}


def ranges(db: Session) -> list[dict]:
    rows = db.execute(select(CamCase.cam_type, CamCase.verdict, *[getattr(CamCase, k) for k in NUMERIC])).all()
    res = []
    for ct, label in CAM_TYPES.items():
        mine = [r for r in rows if r[0] == ct]
        params = []
        for i, k in enumerate(NUMERIC):
            vals = [r[2 + i] for r in mine if r[2 + i] is not None]
            if vals:
                params.append({"key": k, "label": FIELD[k][0], "unit": FIELD[k][1], "n": len(vals), "min": min(vals), "max": max(vals),
                               "median": round(statistics.median(vals), 3)})
        res.append({"cam_type": ct, "label": label, "count": len(mine), "good": sum(1 for r in mine if r[1] == "good"),
                    "issue": sum(1 for r in mine if r[1] == "issue"), "params": params})
    return res


# ---------------------------------------------------------------- Excel

HEAD = (["編號", "名稱", "型式", "軸", "機種圖號", "狀態", "判定", "滾子料號"]
        + [f"{lb}" + (f"（{u}）" if u else "") for _, lb, u, _ in FIELDS] + ["經驗摘要"])


def export_xlsx(db: Session) -> bytes:
    from openpyxl import Workbook

    from app.services.ecn_effectivity import _sheet

    cases = db.scalars(select(CamCase).options(*_opts()).order_by(CamCase.number)).all()
    wb = Workbook()
    _sheet(wb, "凸輪案例", HEAD,
           [[c.number, c.title, CAM_TYPES.get(c.cam_type), AXES.get(c.axis), c.model_document.full_number if c.model_document else "",
             STATUS.get(c.status), VERDICT.get(c.verdict), c.roller_part.part_number if c.roller_part else ""]
            + [getattr(c, k) for k, *_ in FIELDS] + [c.summary] for c in cases],
           [10, 24, 16, 12, 16, 8, 8, 14] + [12] * len(FIELDS) + [40], first=True)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def compare_xlsx(db: Session, ids: list[int]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import PatternFill

    from app.services.ecn_effectivity import _sheet

    d = compare(db, ids)
    wb = Workbook()
    ws = _sheet(wb, "案例比較", ["項目", "單位"] + [f"{c['number']} {c['title']}" for c in d["cases"]],
                [[r["label"], r["unit"]] + [v if v is not None else "" for v in r["values"]] for r in d["rows"]],
                [22, 8] + [24] * len(d["cases"]), first=True)
    for i, r in enumerate(d["rows"], start=2):
        if r["differs"]:
            for cell in ws[i]:
                cell.fill = PatternFill("solid", fgColor="FFF2CC")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def import_xlsx(db: Session, user: User, content: bytes) -> dict:
    from openpyxl import load_workbook

    _editor(user)
    try:
        ws = load_workbook(io.BytesIO(content), read_only=True, data_only=True).active
    except Exception:
        fail(422, "無法讀取 Excel 檔")
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        fail(422, "Excel 是空的")
    head = [str(h or "").strip() for h in rows[0]]
    idx = {h: i for i, h in enumerate(head)}
    if "名稱" not in idx:
        fail(422, "找不到「名稱」欄")
    rev = {v: k for k, v in CAM_TYPES.items()} | {"等導程": "lead", "分度": "index"}
    rev_axis = {v: k for k, v in AXES.items()}
    rev_status = {v: k for k, v in STATUS.items()}
    rev_verdict = {v: k for k, v in VERDICT.items()}
    created = updated = 0
    warnings = []
    for n, r in enumerate(rows[1:], start=2):
        def col(h, r=r):
            i = idx.get(h)
            v = r[i] if i is not None and i < len(r) else None
            return v.strip() if isinstance(v, str) else v

        if not col("名稱"):
            continue
        data: dict = {"title": col("名稱")}
        for h, key, mp in (("型式", "cam_type", rev), ("軸", "axis", rev_axis), ("狀態", "status", rev_status), ("判定", "verdict", rev_verdict)):
            v = col(h)
            if v:
                if v in mp.values():
                    data[key] = v
                elif v in mp:
                    data[key] = mp[v]
                else:
                    warnings.append(f"第 {n} 列「{h}」看不懂：{v}")
        # 空白儲存格＝不變（更新時保留原值）
        for (k, lb, u, _), h in zip(FIELDS, HEAD[8:-1]):
            if h in idx and col(h) not in (None, ""):
                data[k] = col(h)
        if col("經驗摘要"):
            data["summary"] = col("經驗摘要")
        v = col("機種圖號")
        if v:
            from app.services.items import resolve_number

            docs = resolve_number(db, str(v))[1]
            ids_ = [x.id for x in docs]
            used = set(db.scalars(select(Machine.model_document_id).where(Machine.model_document_id.in_(ids_)))) if ids_ else set()
            d = next((x for x in docs if x.id in used), docs[0] if docs else None)
            if d:
                data["model_document_id"] = d.id
            else:
                warnings.append(f"第 {n} 列找不到機種圖號 {v}，略過")
        v = col("滾子料號")
        if v:
            p = db.scalar(select(PurchasedPart).where(PurchasedPart.part_number == str(v)))
            if p:
                data["roller_part_id"] = p.id
            else:
                warnings.append(f"第 {n} 列找不到滾子料號 {v}，略過")
        number = col("編號")
        c = db.scalar(select(CamCase).where(CamCase.number == str(number))) if number else None
        try:
            if c is None:
                c = CamCase(number=_next_number(db), created_by_id=user.id, links=[])
                _clean(db, {"cam_type": "lead", "axis": "c", "status": "design", "verdict": "unknown", **data}, c)
                db.add(c)
                created += 1
            else:
                _clean(db, data, c)
                updated += 1
            db.flush()
        except HTTPException as e:
            db.rollback()
            fail(422, f"第 {n} 列：{e.detail}")
    audit.log(db, user, "cam_case_import", "cam_case", None, created=created, updated=updated)
    db.commit()
    return {"created": created, "updated": updated, "warnings": warnings}

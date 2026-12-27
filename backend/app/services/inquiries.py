"""P93 客戶詢價技術評估。

- 業務（檢視者也可以）或工程師登記客戶需求（項目取自機種規格表範本 SPEC_TEMPLATES，或自訂文字項目），送出給評估工程師。
- 自動對照：各機種計算包最新發行版規格表（逐項判定符合／勉強／不符／無資料與餘裕）、滾齒凸輪案例的經驗範圍與可滿足的案例、
  相關設計經驗、過去類似詢價。
- 工程師填寫評估（結論、建議機種、摘要、風險、待確認事項、回覆內容、內部備註），回覆後通知建立者；每次回覆留在 history。
- 接單：建立專案並把需求寫入專案需求清單，可同時開成本估算單；技術評估書 PDF（不含內部備註）。
"""

from __future__ import annotations

import io
import statistics
from datetime import date, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models import (
    CalcPack,
    CalcPackSpec,
    CamCase,
    CostEstimate,
    Document,
    Inquiry,
    Lesson,
    Project,
    SalesOrder,
    Role,
    SystemSetting,
    User,
    utcnow,
)
from app.services import audit, pdf_brand
from app.services.calc_packs import SPEC_TEMPLATES
from app.services.line import notices as line_notices
from app.services.notify import notify
from app.services.versioning import VersioningError

KEY = "inquiry"
DEFAULTS = {"margin_tight": 10, "remind_days": 2, "assignee_ids": []}
TEMPLATE = {t["key"]: t for t in SPEC_TEMPLATES}
PRODUCT_TYPES = {"rotary4": "四軸轉台", "rotary5": "五軸轉台", "head": "搖擺頭", "other": "其他"}
STATUS = {"draft": "草稿", "evaluating": "評估中", "replied": "已回覆", "won": "接單", "lost": "未成交", "cancelled": "已取消"}
VERDICT = {"feasible": "可行", "conditional": "有條件可行", "infeasible": "不可行"}
STATE = {"ok": "符合", "tight": "勉強", "ng": "不符", "unknown": "無資料"}
CRITERIA = {">=": "≥", "<=": "≤", "text": "文字"}
PRIORITY = {"must": "必須", "should": "希望"}
MAX_ITEMS = 30
# 詢價項目 → 凸輪案例欄位（依序取第一個有值的）
CAM_MAP = {"table_rpm": ("max_rpm",), "t_peak": ("t_max",), "index_acc": ("acc_measured", "acc_design"),
           "repeat": ("repeat_measured",), "ratio": ("ratio",)}
EVAL_FIELDS = ("verdict", "pack_id", "summary", "risks", "questions", "reply", "internal_note")


def fail(status: int, message: str):
    raise VersioningError(status, message)


def today() -> date:
    return date.today()


def _s(v, n: int = 2000) -> str:
    return str(v if v is not None else "").strip()[:n]


def _num(v, label: str) -> float | None:
    if v in (None, ""):
        return None
    if isinstance(v, bool):
        fail(422, f"「{label}」必須是數字")
    try:
        return float(v)
    except (TypeError, ValueError):
        fail(422, f"「{label}」必須是數字")


# ---------------------------------------------------------------- 設定與權限


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = dict(row.value) if row else {}
    m, d = v.get("margin_tight", 10), v.get("remind_days", 2)
    ids = [x for x in v.get("assignee_ids") or [] if isinstance(x, int) and not isinstance(x, bool)]
    return {"margin_tight": m if isinstance(m, int) and 0 <= m <= 50 else 10,
            "remind_days": d if isinstance(d, int) and 0 <= d <= 30 else 2, "assignee_ids": ids}


def save_config(db: Session, user: User, value: dict) -> dict:
    if user.role != Role.admin:
        fail(403, "只有管理員可以修改詢價設定")
    m, d = value.get("margin_tight", 10), value.get("remind_days", 2)
    if isinstance(m, bool) or not isinstance(m, int) or not 0 <= m <= 50:
        fail(422, "勉強門檻必須是 0～50 %")
    if isinstance(d, bool) or not isinstance(d, int) or not 0 <= d <= 30:
        fail(422, "提前提醒天數必須是 0～30")
    ids = []
    for x in value.get("assignee_ids") or []:
        u = db.get(User, x) if isinstance(x, int) else None
        if u is None or not u.is_active or u.role == Role.viewer:
            fail(422, "評估工程師必須是在職的工程師或管理員")
        if u.id not in ids:
            ids.append(u.id)
    cfg = {"margin_tight": m, "remind_days": d, "assignee_ids": ids}
    row = db.get(SystemSetting, KEY)
    if row is None:
        db.add(SystemSetting(key=KEY, value=cfg))
    else:
        row.value = cfg
    audit.log(db, user, "inquiry_settings", "system_setting", None, **cfg)
    db.commit()
    return settings_out(db)


def settings_out(db: Session) -> dict:
    cfg = get_config(db)
    users = [db.get(User, i) for i in cfg["assignee_ids"]]
    return {**cfg, "assignees": [{"id": u.id, "name": u.display_name} for u in users if u]}


def assignees(db: Session) -> list[dict]:
    """可指派的評估工程師：設定名單，沒設定就是所有在職的工程師與管理員。"""
    ids = get_config(db)["assignee_ids"]
    stmt = select(User).where(User.is_active.is_(True), User.role != Role.viewer)
    if ids:
        stmt = stmt.where(User.id.in_(ids))
    return [{"id": u.id, "name": u.display_name} for u in db.scalars(stmt.order_by(User.display_name))]


def is_engineer(user: User) -> bool:
    return user.role in (Role.admin, Role.engineer)


def _engineer(user: User) -> None:
    if not is_engineer(user):
        fail(403, "只有工程師或管理員可以評估詢價")


def can_view(inq: Inquiry, user: User) -> bool:
    return is_engineer(user) or inq.created_by_id == user.id


def get(db: Session, iid: int, user: User | None = None) -> Inquiry:
    inq = db.get(Inquiry, iid)
    if inq is None or (user is not None and not can_view(inq, user)):
        fail(404, "找不到詢價單")
    return inq


def spec_keys() -> list[dict]:
    return [{"key": t["key"], "label": t["label"], "label_en": t["label_en"], "unit": t["unit"],
             "criterion": "<=" if t["better"] == "low" else ">="} for t in SPEC_TEMPLATES]


# ---------------------------------------------------------------- 建立與修改


def clean_items(raw) -> list[dict]:
    if not isinstance(raw, list):
        fail(422, "需求項目格式不正確")
    if len(raw) > MAX_ITEMS:
        fail(422, f"需求項目最多 {MAX_ITEMS} 項")
    out = []
    for i, x in enumerate(raw, 1):
        if not isinstance(x, dict):
            fail(422, "需求項目格式不正確")
        key = _s(x.get("key"), 64)
        t = TEMPLATE.get(key)
        label = _s(x.get("label"), 100) or (t["label"] if t else "")
        if not label:
            fail(422, f"第 {i} 項需求請填項目名稱")
        crit = _s(x.get("criterion")) or (("<=" if t["better"] == "low" else ">=") if t else "text")
        if crit not in CRITERIA:
            fail(422, f"「{label}」的判定只能是 >=、<= 或 text")
        value = _num(x.get("value"), label)
        if crit != "text" and value is None:
            fail(422, f"「{label}」請填需求數值")
        pr = _s(x.get("priority")) or "must"
        if pr not in PRIORITY:
            fail(422, "優先度只能是 must 或 should")
        unit = _s(x.get("unit"), 20) if "unit" in x else (t["unit"] if t else "")
        out.append({"key": key if t else "", "label": label, "unit": unit, "value": value if crit != "text" else None,
                    "criterion": crit, "priority": pr, "note": _s(x.get("note"), 500)})
    return out


def _assignee(db: Session, uid) -> int | None:
    if uid in (None, ""):
        return None
    u = db.get(User, uid) if isinstance(uid, int) and not isinstance(uid, bool) else None
    if u is None or not u.is_active or u.role == Role.viewer:
        fail(422, "評估工程師必須是在職的工程師或管理員")
    ids = get_config(db)["assignee_ids"]
    if ids and u.id not in ids:
        fail(422, "這位同仁不在詢價設定的評估工程師名單中")
    return u.id


def _apply_fields(db: Session, inq: Inquiry, data: dict) -> None:
    for k, n in (("title", 200), ("customer", 200), ("contact", 200), ("application", 5000), ("notes", 5000)):
        if k in data:
            setattr(inq, k, _s(data[k], n))
    if "product_type" in data:
        pt = _s(data["product_type"]) or "rotary4"
        if pt not in PRODUCT_TYPES:
            fail(422, "產品類型不正確")
        inq.product_type = pt
    if "quantity" in data:
        q = data["quantity"]
        if q not in (None, "") and (isinstance(q, bool) or not isinstance(q, int) or q < 1):
            fail(422, "數量必須是正整數")
        inq.quantity = q or None
    if "reply_due" in data:
        v = data["reply_due"]
        try:
            inq.reply_due = date.fromisoformat(v) if v else None
        except (TypeError, ValueError):
            fail(422, "回覆期限格式不正確")
    if "items" in data:
        inq.items = clean_items(data["items"])
    if "assignee_id" in data:
        inq.assignee_id = _assignee(db, data["assignee_id"])
    if "document_ids" in data:
        ids = []
        for d in data["document_ids"] or []:
            if not isinstance(d, int) or isinstance(d, bool) or not db.get(Document, d):
                fail(404, "找不到關聯的文件")
            if d not in ids:
                ids.append(d)
        inq.document_ids = ids[:20]
    if not inq.title:
        fail(422, "請填寫詢價標題")
    if not inq.customer:
        fail(422, "請填寫客戶名稱")


def _next_number(db: Session) -> str:
    prefix = f"INQ-{today().year}-"
    last = db.scalar(select(func.max(Inquiry.number)).where(Inquiry.number.like(prefix + "%")))
    return f"{prefix}{(int(last.rsplit('-', 1)[1]) + 1) if last else 1:04d}"


def create(db: Session, user: User, data: dict) -> Inquiry:
    inq = Inquiry(number=_next_number(db), created_by_id=user.id, status="draft", items=[], document_ids=[], history=[])
    _apply_fields(db, inq, data)
    db.add(inq)
    db.flush()
    audit.log(db, user, "inquiry_create", "inquiry", inq.id, number=inq.number, customer=inq.customer)
    db.commit()
    return inq


def can_edit(inq: Inquiry, user: User) -> bool:
    if inq.status == "draft":
        return inq.created_by_id == user.id or is_engineer(user)
    return inq.status == "evaluating" and is_engineer(user)


def update(db: Session, user: User, inq: Inquiry, data: dict) -> Inquiry:
    if not can_edit(inq, user):
        fail(409 if is_engineer(user) or inq.created_by_id == user.id else 403,
             "送出評估後只有工程師能修改需求" if inq.status == "evaluating" else f"詢價單{STATUS[inq.status]}，不能修改")
    _apply_fields(db, inq, data)
    audit.log(db, user, "inquiry_update", "inquiry", inq.id, number=inq.number)
    db.commit()
    return inq


def delete(db: Session, user: User, inq: Inquiry) -> None:
    if not (user.role == Role.admin or (inq.status == "draft" and inq.created_by_id == user.id)):
        fail(403, "只有管理員，或建立者在草稿階段可以刪除")
    audit.log(db, user, "inquiry_delete", "inquiry", inq.id, number=inq.number)
    db.delete(inq)
    db.commit()


# ---------------------------------------------------------------- 流程


def submit(db: Session, user: User, inq: Inquiry) -> Inquiry:
    if inq.status != "draft":
        fail(409, "只有草稿可以送出評估")
    if not (inq.created_by_id == user.id or is_engineer(user)):
        fail(403, "只有建立者或工程師可以送出")
    if not inq.assignee_id:
        fail(422, "請選擇評估工程師")
    if not inq.items:
        fail(422, "請至少填一項客戶需求")
    if not inq.reply_due:
        fail(422, "請填回覆期限")
    inq.status, inq.submitted_at = "evaluating", utcnow()
    audit.log(db, user, "inquiry_submit", "inquiry", inq.id, number=inq.number, assignee=inq.assignee_id)
    notify(db, [inq.assignee], f"詢價待評估：{inq.number} {inq.customer}",
           f"{inq.title}，{len(inq.items)} 項需求，請在 {inq.reply_due.isoformat()} 前回覆。", f"/inquiries/{inq.id}")
    db.commit()
    return inq


def save_evaluation(db: Session, user: User, inq: Inquiry, data: dict) -> Inquiry:
    _engineer(user)
    if inq.status not in ("evaluating", "replied"):
        fail(409, "只有評估中或已回覆的詢價可以修改評估")
    ev = dict(inq.evaluation or {})
    if "verdict" in data:
        v = _s(data["verdict"])
        if v and v not in VERDICT:
            fail(422, "結論只能是 feasible、conditional、infeasible")
        ev["verdict"] = v
    if "pack_id" in data:
        pid = data["pack_id"]
        if pid not in (None, "") and (not isinstance(pid, int) or isinstance(pid, bool) or not db.get(CalcPack, pid)):
            fail(404, "找不到建議的機種計算包")
        ev["pack_id"] = pid or None
    for k, n in (("summary", 4000), ("reply", 8000), ("internal_note", 4000)):
        if k in data:
            ev[k] = _s(data[k], n)
    for k in ("risks", "questions"):
        if k in data:
            rows = data[k] if isinstance(data[k], list) else []
            ev[k] = [x for x in (_s(r, 500) for r in rows) if x][:20]
    ev["by"], ev["at"] = user.display_name, utcnow().isoformat()
    inq.evaluation = ev
    audit.log(db, user, "inquiry_evaluate", "inquiry", inq.id, number=inq.number, verdict=ev.get("verdict"))
    db.commit()
    return inq


def reply(db: Session, user: User, inq: Inquiry) -> Inquiry:
    _engineer(user)
    if inq.status not in ("evaluating", "replied"):
        fail(409, "只有評估中的詢價可以回覆")
    ev = inq.evaluation or {}
    if not ev.get("verdict"):
        fail(422, "請先填寫評估結論")
    if not ev.get("reply"):
        fail(422, "請先填寫回覆客戶的內容")
    again = inq.status == "replied"
    inq.history = [*(inq.history or []), {k: ev.get(k) for k in EVAL_FIELDS} | {"by": user.display_name, "at": utcnow().isoformat()}]
    inq.status, inq.replied_at = "replied", utcnow()
    audit.log(db, user, "inquiry_reply", "inquiry", inq.id, number=inq.number, verdict=ev["verdict"], again=again)
    notify(db, [u for u in (inq.created_by, inq.assignee) if u and u.id != user.id],
           f"詢價{'重新' if again else '已'}回覆：{inq.number} {VERDICT[ev['verdict']]}", f"{inq.customer}：{inq.title}", f"/inquiries/{inq.id}")
    line_notices.on_inquiry_reply(db, inq, user)
    db.commit()
    return inq


def can_reopen(inq: Inquiry) -> bool:
    """接單後還沒有專案的也可以：藍單連錯詢價時才改得回來。"""
    return inq.status in ("replied", "lost", "cancelled") or (inq.status == "won" and inq.project_id is None)


def reopen(db: Session, user: User, inq: Inquiry) -> Inquiry:
    _engineer(user)
    if not can_reopen(inq):
        fail(409, "只有已回覆、未成交或已取消的詢價可以重新評估")
    inq.status = "evaluating" if inq.assignee_id and inq.items and inq.reply_due else "draft"
    audit.log(db, user, "inquiry_reopen", "inquiry", inq.id, number=inq.number)
    db.commit()
    return inq


def mark_lost(db: Session, user: User, inq: Inquiry, reason: str) -> Inquiry:
    _engineer(user)
    if inq.status not in ("evaluating", "replied"):
        fail(409, "只有評估中或已回覆的詢價可以標示未成交")
    if not _s(reason):
        fail(422, "請填寫未成交原因")
    inq.status, inq.lost_reason = "lost", _s(reason, 2000)
    audit.log(db, user, "inquiry_lost", "inquiry", inq.id, number=inq.number)
    db.commit()
    return inq


def cancel(db: Session, user: User, inq: Inquiry) -> Inquiry:
    if not (inq.created_by_id == user.id or is_engineer(user)):
        fail(403, "只有建立者或工程師可以取消")
    if inq.status not in ("draft", "evaluating"):
        fail(409, "只有草稿或評估中的詢價可以取消")
    inq.status = "cancelled"
    audit.log(db, user, "inquiry_cancel", "inquiry", inq.id, number=inq.number)
    db.commit()
    return inq


REQ_CATEGORY = {"max_work_mass": "負載", "work_e": "負載", "t_peak": "負載", "clamp_torque": "負載", "t_residual": "負載",
                "bearing_life": "壽命", "sp_life": "壽命"}


def can_convert(inq: Inquiry) -> bool:
    """已回覆，或登錄藍單時標成接單、但還沒有專案的（P109）。"""
    return inq.status == "replied" or (inq.status == "won" and inq.project_id is None)


def convert(db: Session, user: User, inq: Inquiry, data: dict) -> Inquiry:
    from app.services import costing, requirements

    _engineer(user)
    if not can_convert(inq):
        fail(409, "這張詢價已經有專案" if inq.project_id else "詢價回覆後才能接單轉專案")
    code, name = _s(data.get("code"), 32), _s(data.get("name"), 200)
    if not code or not name:
        fail(422, "請填專案代號與名稱")
    if db.scalar(select(Project).where(Project.code == code)):
        fail(409, "專案代號已存在")
    pid = data.get("pack_id") or (inq.evaluation or {}).get("pack_id")
    pack = db.get(CalcPack, pid) if isinstance(pid, int) and not isinstance(pid, bool) else None
    if pid and pack is None:
        fail(404, "找不到機種計算包")
    if data.get("make_estimate") and pack is None:
        fail(422, "開成本估算單要先選建議機種")
    p = Project(code=code, name=name, description=f"由詢價 {inq.number}（{inq.customer}）接單建立。\n{inq.application}".strip())
    db.add(p)
    db.flush()
    cats = requirements.get_config(db)["categories"]
    for i, it in enumerate(inq.items, 1):
        cat = REQ_CATEGORY.get(it["key"], "性能")
        req = {"title": it["label"], "code": f"{inq.number}-{i:02d}", "description": it.get("note") or "",
               "category": cat if cat in cats else None, "priority": it["priority"], "criterion": it["criterion"],
               "target": it.get("value"), "unit": it.get("unit") or "", "source": f"詢價 {inq.number}"}
        if it["criterion"] == "text":
            req["description"] = (it.get("note") or it["label"])
        requirements.create(db, user, {"project_id": p.id, **req})
    est = None
    if data.get("make_estimate"):
        est = costing.create(db, user, {"top_document_id": pack.model_document_id, "project_id": p.id, "customer": inq.customer,
                                        "title": f"{inq.number} {inq.customer} {inq.title}"[:200]})
    inq.status, inq.project_id, inq.estimate_id = "won", p.id, est.id if est else None
    for o in db.scalars(select(SalesOrder).where(SalesOrder.inquiry_id == inq.id, SalesOrder.project_id.is_(None))):
        o.project_id = p.id  # 已經登錄的藍單接到同一個專案
    audit.log(db, user, "create", "project", p.id, code=p.code)
    audit.log(db, user, "inquiry_convert", "inquiry", inq.id, number=inq.number, project=p.code, estimate=est.number if est else None)
    notify(db, [u for u in (inq.created_by, inq.assignee) if u and u.id != user.id], f"詢價接單：{inq.number}",
           f"已建立專案 {p.code} {p.name}", f"/inquiries/{inq.id}")
    db.commit()
    return inq


# ---------------------------------------------------------------- 對照


def _pack_type(p: CalcPack) -> str:
    types = {a.axis_type for a in p.axes}
    return "head" if "head" in types else ("rotary5" if "tilt" in types else "rotary4")


def _pack_values(db: Session, p: CalcPack) -> tuple[dict[str, list[float]], int | None]:
    """機種規格表各項目的數值（同一項目多軸時全列）；有發行版用最新發行版快照。"""
    from app.services.calc_packs import spec_row

    by_label = {t["label"]: t["key"] for t in SPEC_TEMPLATES}
    vals: dict[str, list[float]] = {}
    if p.releases:
        rel = p.releases[-1]
        rows = (rel.snapshot or {}).get("specs", [])
        for x in rows:
            s = db.get(CalcPackSpec, x.get("id")) if x.get("id") else None
            key = s.key if s is not None and s.pack_id == p.id and s.key else by_label.get(x.get("label"), "")
            if key and isinstance(x.get("value"), (int, float)):
                vals.setdefault(key, []).append(float(x["value"]))
        return vals, rel.rev
    for s in p.specs:
        v = spec_row(db, s, {})["value"]
        key = s.key or by_label.get(s.label, "")
        if key and isinstance(v, (int, float)):
            vals.setdefault(key, []).append(float(v))
    return vals, None


def judge(item: dict, vals: list[float] | None, tight: float) -> dict:
    if item["criterion"] == "text" or not item.get("key"):
        return {"state": None, "value": None, "margin": None}
    if not vals:
        return {"state": "unknown", "value": None, "margin": None}
    ge = item["criterion"] == ">="
    v = min(vals) if ge else max(vals)  # 多軸取保守值
    req = item["value"]
    diff = (v - req) if ge else (req - v)
    margin = diff / abs(req) if req else (0.0 if diff >= 0 else -1.0)
    state = "ng" if diff < -1e-9 else ("tight" if margin < tight / 100 else "ok")
    return {"state": state, "value": v, "margin": round(margin * 100, 1)}


def match_packs(db: Session, inq: Inquiry, tight: float) -> list[dict]:
    packs = db.scalars(select(CalcPack).order_by(CalcPack.number)).all()
    rows = []
    for p in packs:
        ptype = _pack_type(p)
        if inq.product_type != "other" and ptype != inq.product_type:
            continue
        vals, rev = _pack_values(db, p)
        details = [judge(it, vals.get(it["key"]), tight) | {"i": i} for i, it in enumerate(inq.items)]
        cmp = [d for d in details if d["state"]]
        cnt = {k: sum(1 for d in cmp if d["state"] == k) for k in STATE}
        must_ng = sum(1 for d in cmp if d["state"] == "ng" and inq.items[d["i"]]["priority"] == "must")
        margins = [d["margin"] for d in cmp if d["margin"] is not None]
        med = statistics.median(margins) if margins else None
        fit = "ng" if cnt["ng"] else ("unknown" if cnt["unknown"] else ("tight" if cnt["tight"] else "ok"))
        rows.append({"id": p.id, "number": p.number, "title": p.title, "variant": p.variant, "type": ptype,
                     "model": f"{p.model_document.full_number} {p.model_document.title}" if p.model_document else "",
                     "rev": rev, "released": rev is not None, "counts": cnt, "must_ng": must_ng, "fit": fit,
                     "median_margin": round(med, 1) if med is not None else None, "details": details})
    rows.sort(key=lambda r: (r["must_ng"] > 0, r["must_ng"], r["counts"]["ng"], r["counts"]["unknown"], r["counts"]["tight"],
                             -(r["median_margin"] if r["median_margin"] is not None else -1e9), r["number"]))
    return rows[:10]


def _cam_value(c: CamCase, fields: tuple) -> float | None:
    for f in fields:
        v = getattr(c, f)
        if isinstance(v, (int, float)):
            return float(v)
    return None


def match_cams(db: Session, inq: Inquiry) -> dict:
    axes = ("head",) if inq.product_type == "head" else (("c", "tilt") if inq.product_type in ("rotary4", "rotary5") else None)
    stmt = select(CamCase).where(CamCase.cam_type == "lead", CamCase.status != "obsolete")
    cases = db.scalars(stmt.where(CamCase.axis.in_(axes)) if axes else stmt).all()
    if axes and not cases:
        cases = db.scalars(stmt).all()
    items = [(i, it) for i, it in enumerate(inq.items) if it["key"] in CAM_MAP and it["criterion"] != "text"]
    ranges = []
    for i, it in items:
        vals = [v for c in cases if (v := _cam_value(c, CAM_MAP[it["key"]])) is not None]
        if not vals:
            ranges.append({"i": i, "label": it["label"], "unit": it["unit"], "value": it["value"], "n": 0, "min": None, "max": None,
                           "within": None})
            continue
        lo, hi = min(vals), max(vals)
        within = it["value"] <= hi if it["criterion"] == ">=" else it["value"] >= lo
        ranges.append({"i": i, "label": it["label"], "unit": it["unit"], "value": it["value"], "n": len(vals), "min": lo, "max": hi,
                       "within": within})
    good, issues = [], []
    for c in cases:
        checks = []
        for i, it in items:
            v = _cam_value(c, CAM_MAP[it["key"]])
            if v is not None:
                checks.append(v >= it["value"] if it["criterion"] == ">=" else v <= it["value"])
        if not checks:
            continue
        row = {"id": c.id, "number": c.number, "title": c.title, "axis": c.axis, "verdict": c.verdict, "summary": (c.summary or "")[:300],
               "met": sum(checks), "checked": len(checks),
               "model": c.model_document.full_number if c.model_document else ""}
        if c.verdict == "issue":
            issues.append(row)
        elif all(checks):
            good.append(row)
    good.sort(key=lambda r: (r["verdict"] != "good", -r["checked"], r["number"]))
    issues.sort(key=lambda r: (-r["met"], r["number"]))
    return {"case_count": len(cases), "ranges": ranges, "out_of_range": [r["label"] for r in ranges if r["within"] is False],
            "cases": good[:8], "issues": issues[:5]}


def match_lessons(db: Session, inq: Inquiry, extra: list[str]) -> list[dict]:
    words = (["搖擺頭"] if inq.product_type == "head" else ["滾齒凸輪", "轉台"]) + extra
    words = [w for i, w in enumerate(words) if w and w not in words[:i]]
    cols = (Lesson.title, Lesson.problem, Lesson.cause, Lesson.recommendation)
    conds = [c.ilike(f"%{w}%") for w in words for c in cols]
    rows = db.scalars(select(Lesson).where(Lesson.status == "active", or_(*conds)).limit(200)).all()

    def score(x: Lesson) -> int:
        text = f"{x.title} {x.problem} {x.cause} {x.recommendation}"
        return sum(3 if w in extra else 1 for w in words if w in text)

    rows = sorted(rows, key=lambda x: (-score(x), x.number))[:8]
    return [{"id": x.id, "number": x.number, "title": x.title, "severity": x.severity, "problem": (x.problem or "")[:200],
             "recommendation": (x.recommendation or "")[:200]} for x in rows]


def match_similar(db: Session, inq: Inquiry) -> list[dict]:
    mine = {it["key"]: it["value"] for it in inq.items if it["key"] and it["value"] is not None}
    if not mine:
        return []
    out = []
    for o in db.scalars(select(Inquiry).where(Inquiry.id != inq.id, Inquiry.product_type == inq.product_type,
                                              Inquiry.status.in_(("replied", "won", "lost"))).order_by(Inquiry.id.desc()).limit(300)):
        theirs = {it["key"]: it["value"] for it in o.items or [] if it.get("key") and it.get("value") is not None}
        common = [k for k in mine if k in theirs]
        if not common:
            continue
        d = sum(abs(mine[k] - theirs[k]) / max(abs(mine[k]), abs(theirs[k]), 1e-9) for k in common) / len(common)
        if d < 0.2:
            out.append({"id": o.id, "number": o.number, "title": o.title, "customer": o.customer, "status": o.status,
                        "verdict": (o.evaluation or {}).get("verdict"), "project": o.project.code if o.project else None,
                        "common": len(common), "diff": round(d * 100, 1)})
    out.sort(key=lambda r: (-r["common"], r["diff"]))
    return out[:5]


def match(db: Session, user: User, inq: Inquiry) -> dict:
    _engineer(user)
    tight = get_config(db)["margin_tight"]
    packs = match_packs(db, inq, tight)
    cams = match_cams(db, inq)
    weak = set(cams["out_of_range"])
    if packs:
        weak |= {inq.items[d["i"]]["label"] for d in packs[0]["details"] if d["state"] in ("tight", "ng")}
    return {"margin_tight": tight, "items": inq.items, "packs": packs, "cam": cams,
            "lessons": match_lessons(db, inq, sorted(weak)), "similar": match_similar(db, inq)}


# ---------------------------------------------------------------- 輸出


def _user(u: User | None) -> dict | None:
    return {"id": u.id, "name": u.display_name} if u else None


def _days_left(inq: Inquiry) -> int | None:
    return (inq.reply_due - today()).days if inq.reply_due and inq.status == "evaluating" else None


def out(db: Session, inq: Inquiry, user: User, detail: bool = False) -> dict:
    eng = is_engineer(user)
    ev = dict(inq.evaluation or {})
    show_ev = eng or inq.status in ("replied", "won", "lost")
    if not eng:
        ev.pop("internal_note", None)
    pack = db.get(CalcPack, ev["pack_id"]) if ev.get("pack_id") else None
    d = {
        "id": inq.id, "number": inq.number, "title": inq.title, "customer": inq.customer, "contact": inq.contact,
        "product_type": inq.product_type, "product_label": PRODUCT_TYPES[inq.product_type], "quantity": inq.quantity,
        "reply_due": inq.reply_due.isoformat() if inq.reply_due else None, "days_left": _days_left(inq),
        "status": inq.status, "status_label": STATUS[inq.status], "assignee": _user(inq.assignee), "created_by": _user(inq.created_by),
        "verdict": ev.get("verdict") if show_ev else None, "item_count": len(inq.items or []),
        "project": {"id": inq.project.id, "code": inq.project.code, "name": inq.project.name} if inq.project else None,
        "created_at": inq.created_at.isoformat() if inq.created_at else None,
        "submitted_at": inq.submitted_at.isoformat() if inq.submitted_at else None,
        "replied_at": inq.replied_at.isoformat() if inq.replied_at else None,
    }
    if not detail:
        return d
    est = db.get(CostEstimate, inq.estimate_id) if inq.estimate_id else None
    docs = [db.get(Document, i) for i in inq.document_ids or []]
    return d | {
        "application": inq.application, "notes": inq.notes, "items": inq.items, "lost_reason": inq.lost_reason,
        "documents": [{"id": x.id, "number": x.full_number, "title": x.title} for x in docs if x],
        "evaluation": (ev | {"pack": {"id": pack.id, "number": pack.number, "title": pack.title} if pack else None}) if show_ev and ev else None,
        "history": (inq.history or []) if eng else [],
        "estimate": {"id": est.id, "number": est.number} if est else None,
        "can": {"edit": can_edit(inq, user), "submit": inq.status == "draft" and (inq.created_by_id == user.id or eng),
                "evaluate": eng and inq.status in ("evaluating", "replied"), "convert": eng and can_convert(inq),
                "reopen": eng and can_reopen(inq),
                "cancel": inq.status in ("draft", "evaluating") and (inq.created_by_id == user.id or eng),
                "delete": user.role == Role.admin or (inq.status == "draft" and inq.created_by_id == user.id),
                "pdf": bool(ev.get("verdict")) and (eng or inq.status in ("replied", "won", "lost"))},
    }


def _scope(stmt, user: User):
    return stmt if is_engineer(user) else stmt.where(Inquiry.created_by_id == user.id)


def search(db: Session, user: User, status: str = "", q: str = "", tab: str = "") -> list[dict]:
    stmt = _scope(select(Inquiry), user)
    if status and status != "all":
        stmt = stmt.where(Inquiry.status == status)
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Inquiry.number.ilike(like), Inquiry.title.ilike(like), Inquiry.customer.ilike(like)))
    if tab == "mine":
        stmt = stmt.where(or_(Inquiry.created_by_id == user.id, Inquiry.assignee_id == user.id))
    elif tab == "todo":
        stmt = stmt.where(Inquiry.assignee_id == user.id, Inquiry.status == "evaluating")
    rows = db.scalars(stmt.order_by(Inquiry.id.desc()).limit(500)).all()
    return [out(db, x, user) for x in rows]


def stats(db: Session, user: User) -> dict:
    rows = db.scalars(_scope(select(Inquiry), user)).all()
    by = {k: sum(1 for r in rows if r.status == k) for k in STATUS}
    days = [(r.replied_at - r.submitted_at).total_seconds() / 86400 for r in rows if r.replied_at and r.submitted_at]
    closed = by["won"] + by["lost"]
    verdicts = {k: sum(1 for r in rows if (r.evaluation or {}).get("verdict") == k and r.status in ("replied", "won", "lost"))
                for k in VERDICT}
    overdue = sum(1 for r in rows if r.status == "evaluating" and r.reply_due and r.reply_due < today())
    return {"total": len(rows), "by_status": by, "win_rate": round(by["won"] / closed * 100, 1) if closed else None,
            "avg_reply_days": round(sum(days) / len(days), 1) if days else None, "verdicts": verdicts, "overdue": overdue}


def export_xlsx(db: Session, user: User) -> bytes:
    from openpyxl import Workbook

    from app.services.ecn_effectivity import _sheet

    rows = db.scalars(_scope(select(Inquiry), user).order_by(Inquiry.id)).all()
    eng = is_engineer(user)
    wb = Workbook()
    _sheet(wb, "詢價", ["編號", "客戶", "標題", "產品", "狀態", "評估工程師", "回覆期限", "結論", "建議機種", "專案", "未成交原因"],
           [[r.number, r.customer, r.title, PRODUCT_TYPES[r.product_type], STATUS[r.status], r.assignee.display_name if r.assignee else "",
             r.reply_due, VERDICT.get((r.evaluation or {}).get("verdict") or "", "") if eng or r.status in ("replied", "won", "lost") else "",
             (p.number if (p := db.get(CalcPack, (r.evaluation or {}).get("pack_id") or 0)) else ""),
             r.project.code if r.project else "", r.lost_reason] for r in rows],
           [14, 20, 30, 10, 8, 10, 12, 12, 12, 12, 30], first=True)
    _sheet(wb, "需求項目", ["編號", "項目", "判定", "數值", "單位", "優先度", "說明"],
           [[r.number, it["label"], CRITERIA[it["criterion"]], it.get("value"), it.get("unit"), PRIORITY[it["priority"]], it.get("note")]
            for r in rows for it in r.items or []], [14, 20, 6, 10, 10, 8, 30])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _fmt(v) -> str:
    if v is None:
        return "—"
    return f"{v:g}" if isinstance(v, float) else str(v)


def export_pdf(db: Session, user: User, inq: Inquiry) -> bytes:
    """技術評估書：客戶需求、建議機種逐項對照、結論、風險、待確認事項與回覆；不含內部備註與內部案例。"""
    from xml.sax.saxutils import escape

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from app.services import watermark

    ev = inq.evaluation or {}
    if not ev.get("verdict") or not (is_engineer(user) or inq.status in ("replied", "won", "lost")):
        fail(409, "評估完成後才能產生技術評估書")
    font = watermark._font_name(watermark.font_path())
    base = ParagraphStyle("base", fontName=font, fontSize=9.5, leading=13, wordWrap="CJK")
    title_style = ParagraphStyle("title", parent=base, fontSize=16, leading=22, alignment=1)
    h2 = ParagraphStyle("h2", parent=base, fontSize=11.5, leading=16, spaceBefore=4)
    small = ParagraphStyle("small", parent=base, fontSize=8.5, leading=11, textColor=colors.HexColor("#555555"))

    def para(text, style=base):
        return Paragraph(escape(str(text if text is not None else "")).replace("\n", "<br/>"), style)

    grid = [("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#999999")), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm, topMargin=14 * mm, bottomMargin=14 * mm,
                            title=f"{inq.number} 技術評估書", author="PDM")
    story = [para("技術評估書 Technical Evaluation", title_style), Spacer(1, 3 * mm)]
    head = [[para("詢價編號"), para(inq.number), para("日期"), para(today().isoformat())],
            [para("客戶"), para(f"{inq.customer} {inq.contact}".strip()), para("產品"), para(PRODUCT_TYPES[inq.product_type])],
            [para("主旨"), para(inq.title), para("數量"), para(inq.quantity or "—")]]
    story.append(Table(head, colWidths=[22 * mm, 80 * mm, 20 * mm, 56 * mm],
                       style=TableStyle(grid + [("BACKGROUND", (0, 0), (0, -1), colors.HexColor(pdf_brand.LABEL_BG)),
                                                ("BACKGROUND", (2, 0), (2, -1), colors.HexColor(pdf_brand.LABEL_BG))])))
    if inq.application:
        story += [Spacer(1, 3 * mm), para("應用說明", h2), para(inq.application)]
    pack = db.get(CalcPack, ev.get("pack_id")) if ev.get("pack_id") else None
    res = {}
    if pack is not None:
        vals, rev = _pack_values(db, pack)
        tight = get_config(db)["margin_tight"]
        res = {i: judge(it, vals.get(it["key"]), tight) for i, it in enumerate(inq.items)}
    story += [Spacer(1, 3 * mm), para("客戶需求與建議機種對照", h2)]
    if pack is not None:
        story.append(para(f"建議機種：{pack.model_document.full_number} {pack.model_document.title} {pack.variant}".strip()))
    data = [[para("項目"), para("需求"), para("單位"), para("優先度"), para("建議機種"), para("判定")]]
    for i, it in enumerate(inq.items):
        r = res.get(i) or {}
        need = it.get("note") if it["criterion"] == "text" else f"{CRITERIA[it['criterion']]} {_fmt(it['value'])}"
        data.append([para(it["label"]), para(need), para(it.get("unit") or ""), para(PRIORITY[it["priority"]]),
                     para(_fmt(r.get("value")) if r.get("state") else "—"), para(STATE.get(r.get("state") or "", "—"))])
    story.append(Table(data, colWidths=[44 * mm, 36 * mm, 22 * mm, 16 * mm, 30 * mm, 30 * mm], repeatRows=1,
                       style=TableStyle(grid + [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(pdf_brand.HEAD_BG))])))
    story += [Spacer(1, 3 * mm), para(f"結論：{VERDICT[ev['verdict']]}", h2)]
    if ev.get("summary"):
        story.append(para(ev["summary"]))
    for k, label in (("risks", "風險與注意事項"), ("questions", "需請貴公司確認事項")):
        if ev.get(k):
            story += [Spacer(1, 2 * mm), para(label, h2)] + [para(f"{n}. {x}") for n, x in enumerate(ev[k], 1)]
    if ev.get("reply"):
        story += [Spacer(1, 2 * mm), para("回覆", h2), para(ev["reply"])]
    story += [Spacer(1, 4 * mm), para(f"評估：{ev.get('by') or ''}　數值為設計計算值，實際性能依使用條件而異。", small)]
    pdf_brand.build(doc, story)
    return buf.getvalue()


# ---------------------------------------------------------------- 提醒與待辦


def send_reminders(db: Session, now: date | None = None) -> dict:
    now = now or today()
    limit = now + timedelta(days=get_config(db)["remind_days"])
    due = overdue = 0
    for inq in db.scalars(select(Inquiry).where(Inquiry.status == "evaluating", Inquiry.reply_due.is_not(None),
                                                Inquiry.reply_due <= limit)):
        if inq.reminded_on == now or inq.assignee is None:
            continue
        late = (now - inq.reply_due).days
        if late > 0:
            overdue += 1
            title = f"詢價回覆逾期 {late} 天：{inq.number}"
        else:
            due += 1
            title = f"詢價{'今天' if late == 0 else f'{-late} 天後'}要回覆：{inq.number}"
        notify(db, [inq.assignee], title, f"{inq.customer}：{inq.title}", f"/inquiries/{inq.id}")
        inq.reminded_on = now
    db.flush()
    return {"inquiry_due": due, "inquiry_overdue": overdue}


def todo_count(db: Session, user: User) -> dict:
    rows = db.scalars(select(Inquiry).where(Inquiry.assignee_id == user.id, Inquiry.status == "evaluating")).all()
    return {"inquiry_eval": len(rows), "inquiry_overdue": sum(1 for r in rows if r.reply_due and r.reply_due < today())}

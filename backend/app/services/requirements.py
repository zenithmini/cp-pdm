"""設計規格書與需求追溯（P42）。

- 一條需求掛在專案下：條號、標題、類別、優先度、目標（>=、<=、範圍、=、文字敘述）、來源與負責人
- 需求關聯「實現」的文件（圖面、組立）與「驗證」的紀錄（計算書結果、公差分析、DFMEA、檢驗單）
- 驗證狀態直接讀既有模組的判定：計算書 OK／NG、公差分析與檢驗的合格與否、DFMEA 是否還有未結案的 H 項目
- 已核定的需求改了關鍵欄位要寫修改說明並加版次，所有關聯變成「需重新確認」，並通知相關人員
"""

import io
import math
from types import SimpleNamespace

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    CalcSheet,
    DocType,
    Document,
    Fmea,
    Inspection,
    Project,
    Requirement,
    RequirementLink,
    Role,
    SystemSetting,
    ToleranceStack,
    User,
    utcnow,
)
from app.services import audit, pdf_brand
from app.services.notify import notify
from app.services.versioning import VersioningError

KEY = "requirement_settings"
DEFAULT_CATEGORIES = ["性能", "負載", "壽命", "尺寸介面", "安全法規", "環境", "其他"]
DEFAULTS = {"categories": DEFAULT_CATEGORIES, "require_owner": True}
PRIORITY = {"must": "必須", "should": "應該", "nice": "希望"}
STATUS = {"draft": "草稿", "active": "已核定", "cancelled": "取消"}
CRITERIA = {">=": "≥", "<=": "≤", "range": "範圍", "=": "等於", "text": "文字敘述"}
VERIFY = {"verified": "已驗證", "verifying": "驗證中", "unverified": "未驗證", "failed": "不符合"}
TARGET_TYPES = {"document": "實現文件", "calc": "計算書", "stack": "公差分析", "fmea": "DFMEA", "inspection": "檢驗"}
LINK_STATUS = {"ok": "已驗證", "ng": "不符合", "pending": "驗證中", "realized": "已實現", "designing": "設計中",
               "missing": "目標已刪除"}
KEY_FIELDS = ("title", "description", "criterion", "target", "lower", "upper", "unit", "priority")
FIELD_LABEL = {"title": "標題", "description": "說明", "criterion": "判定", "target": "目標值", "lower": "下限", "upper": "上限",
               "unit": "單位", "priority": "優先度", "code": "條號", "category": "類別", "source": "來源"}
MAX_CATEGORIES = 20


def fail(status: int, message: str):
    raise VersioningError(status, message)


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = dict(row.value) if row else {}
    cats = v.get("categories")
    if not isinstance(cats, list) or not cats:
        cats = list(DEFAULT_CATEGORIES)
    return {"categories": [str(c) for c in cats], "require_owner": bool(v.get("require_owner", DEFAULTS["require_owner"]))}


def save_config(db: Session, value: dict, user: User) -> dict:
    value = value or {}
    cats, seen = [], set()
    for c in value.get("categories") or []:
        c = str(c or "").strip()[:32]
        if c and c not in seen:
            seen.add(c)
            cats.append(c)
    if not cats:
        fail(422, "至少要有一個需求類別")
    if len(cats) > MAX_CATEGORIES:
        fail(422, f"需求類別最多 {MAX_CATEGORIES} 個")
    cfg = {"categories": cats, "require_owner": bool(value.get("require_owner", True))}
    row = db.get(SystemSetting, KEY)
    if row:
        row.value = cfg
    else:
        db.add(SystemSetting(key=KEY, value=cfg))
    audit.log(db, user, "requirement_settings", "system", None, categories=len(cats), require_owner=cfg["require_owner"])
    db.flush()
    return cfg


# ---------------------------------------------------------------- 目標格式與輸入整理


def fmt_num(v: float | None) -> str:
    if v is None:
        return ""
    if float(v).is_integer():
        return f"{int(v):,}" if abs(v) >= 10000 else str(int(v))
    return f"{v:g}"


def target_text(r) -> str:
    unit = f" {r.unit}" if r.unit else ""
    if r.criterion in (">=", "<=", "="):
        return f"{CRITERIA[r.criterion] if r.criterion != '=' else '='} {fmt_num(r.target)}{unit}"
    if r.criterion == "range":
        return f"{fmt_num(r.lower)} ～ {fmt_num(r.upper)}{unit}"
    return ""


def _num(v, label: str) -> float | None:
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    try:
        x = float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        fail(422, f"{label}必須是數字")
    if not math.isfinite(x):
        fail(422, f"{label}必須是數字")
    return x


def _user_id(db: Session, v) -> int | None:
    if not v:
        return None
    u = db.get(User, v)
    if not u or not u.is_active:
        fail(404, "找不到負責人")
    return u.id


def clean(db: Session, data: dict, base: dict | None = None) -> dict:
    """把輸入整理成欄位值；base 是目前的值（修改時只帶部分欄位）。"""
    v = dict(base or {})
    for k in ("code", "title", "description", "category", "priority", "criterion", "unit", "source"):
        if k in data:
            v[k] = str(data.get(k) or "").strip()
    for k in ("target", "lower", "upper"):
        if k in data:
            v[k] = _num(data.get(k), FIELD_LABEL[k])
    if "owner_id" in data:
        v["owner_id"] = _user_id(db, data.get("owner_id"))
    if "source_document_id" in data:
        sid = data.get("source_document_id")
        if sid and not db.get(Document, sid):
            fail(404, "找不到來源文件")
        v["source_document_id"] = sid or None
    if not v.get("title"):
        fail(422, "請填寫需求標題")
    v["title"] = v["title"][:255]
    v["code"] = (v.get("code") or "")[:64]
    v["unit"] = (v.get("unit") or "")[:20]
    v["source"] = (v.get("source") or "")[:255]
    cats = get_config(db)["categories"]
    v["category"] = v.get("category") or ("其他" if "其他" in cats else cats[-1])
    if v["category"] not in cats:
        fail(422, f"不認得的需求類別「{v['category']}」，可用：{'、'.join(cats)}")
    v["priority"] = v.get("priority") or "must"
    if v["priority"] not in PRIORITY:
        fail(422, "優先度只能是 must、should、nice")
    v["criterion"] = v.get("criterion") or "text"
    crit = v["criterion"]
    if crit not in CRITERIA:
        fail(422, "判定只能是 >=、<=、range、=、text")
    if crit in (">=", "<=", "="):
        if v.get("target") is None:
            fail(422, f"判定為「{CRITERIA[crit]}」時請填目標值")
        v["lower"] = v["upper"] = None
    elif crit == "range":
        if v.get("lower") is None or v.get("upper") is None:
            fail(422, "範圍判定請填下限與上限")
        if v["lower"] > v["upper"]:
            fail(422, "下限不能大於上限")
        v["target"] = None
    else:
        v["target"] = v["lower"] = v["upper"] = None
    return v


def _values(r: Requirement) -> dict:
    return {k: getattr(r, k) for k in ("code", "title", "description", "category", "priority", "criterion", "target", "lower",
                                       "upper", "unit", "source", "owner_id", "source_document_id")}


# ---------------------------------------------------------------- 載入、權限


def _options():
    return (
        selectinload(Requirement.project),
        selectinload(Requirement.owner),
        selectinload(Requirement.created_by),
        selectinload(Requirement.approved_by),
        selectinload(Requirement.source_document).selectinload(Document.versions),
        selectinload(Requirement.links).selectinload(RequirementLink.confirmed_by),
    )


def load(db: Session, rid: int) -> Requirement:
    r = db.scalar(select(Requirement).where(Requirement.id == rid).options(*_options()))
    if not r:
        fail(404, "找不到需求")
    return r


def can_edit(r: Requirement, user: User) -> bool:
    if user.role == Role.viewer:
        return False
    return user.role == Role.admin or user.id in (r.created_by_id, r.owner_id)


def _require_edit(r: Requirement, user: User) -> None:
    if not can_edit(r, user):
        fail(403, "只有需求的建立人、負責人或管理員可以修改")


def _user(u: User | None) -> dict | None:
    return {"id": u.id, "display_name": u.display_name} if u else None


# ---------------------------------------------------------------- 關聯目標與驗證狀態


def _ids(links, t: str) -> set[int]:
    return {lk.target_id for lk in links if lk.target_type == t}


def resolve(db: Session, links) -> dict:
    """一次載入所有關聯目標，回傳 {(type, id): info}；info 含 label、title、link、status、summary、creator、document_id。"""
    links = list(links)
    out: dict = {}
    doc_ids = _ids(links, "document") | _ids(links, "calc")
    docs = {d.id: d for d in db.scalars(select(Document).where(Document.id.in_(doc_ids))
                                        .options(selectinload(Document.versions), selectinload(Document.created_by)))} if doc_ids else {}
    calc_ids = _ids(links, "calc")
    sheets = {s.document_id: s for s in db.scalars(select(CalcSheet).where(CalcSheet.document_id.in_(calc_ids)))} if calc_ids else {}
    for i in _ids(links, "document"):
        d = docs.get(i)
        if d:
            released = d.latest_released_version is not None
            out[("document", i)] = {"label": d.full_number, "title": d.title, "link": f"/documents/{d.id}",
                                    "status": "realized" if released else "designing",
                                    "summary": f"{d.revision} 版" + ("已發行" if released else "，尚未發行"),
                                    "creator": d.created_by, "document_id": d.id}
    for i in calc_ids:
        d = docs.get(i)
        if d:
            out[("calc", i)] = {"label": d.full_number, "title": d.title, "link": f"/documents/{d.id}?tab=calc",
                                "creator": d.created_by, "document_id": d.id, "released": d.latest_released_version is not None,
                                "results": list(sheets[i].results or []) if i in sheets else []}
    sids = _ids(links, "stack")
    for s in db.scalars(select(ToleranceStack).where(ToleranceStack.id.in_(sids)).options(selectinload(ToleranceStack.created_by))) if sids else []:
        from app.services.tolerance_stacks import RESULTS as TS_RESULTS

        if s.status == "confirmed":
            st = "ng" if s.result == "fail" else "ok" if s.result in ("pass", "statistical") else "pending"
            summary = f"已確認：{TS_RESULTS.get(s.result, s.result or '未判定')}"
        else:
            st, summary = "pending", "編輯中，尚未確認"
        out[("stack", s.id)] = {"label": s.number, "title": s.title, "link": f"/tolerance-stacks/{s.id}", "status": st,
                                "summary": summary, "creator": s.created_by, "document_id": s.document_id}
    fids = _ids(links, "fmea")
    for f in db.scalars(select(Fmea).where(Fmea.id.in_(fids)).options(selectinload(Fmea.rows), selectinload(Fmea.created_by))) if fids else []:
        from app.services.fmea import is_open_h

        open_h = sum(1 for r in f.rows if is_open_h(r))
        if f.status != "active":
            st, summary = "pending", "編輯中，尚未確認"
        elif f.needs_review:
            st, summary = "pending", "需重新檢討"
        elif open_h:
            st, summary = "pending", f"已確認，{open_h} 項 H 未結案"
        else:
            st, summary = "ok", "已確認，沒有未結案的 H 項目"
        out[("fmea", f.id)] = {"label": f.number, "title": f.title, "link": f"/fmeas/{f.id}", "status": st, "summary": summary,
                               "creator": f.created_by, "document_id": f.document_id}
    iids = _ids(links, "inspection")
    for x in db.scalars(select(Inspection).where(Inspection.id.in_(iids))
                        .options(selectinload(Inspection.created_by), selectinload(Inspection.document))) if iids else []:
        from app.services.inspections import KINDS as INS_KINDS
        from app.services.inspections import RESULTS as INS_RESULTS

        if x.status == "completed":
            st = "ng" if x.result == "fail" else "ok" if x.result in ("pass", "conditional") else "pending"
            summary = f"已完成：{INS_RESULTS.get(x.result, x.result or '未判定')}"
        else:
            st, summary = "pending", "檢驗中"
        out[("inspection", x.id)] = {"label": x.number, "title": f"{INS_KINDS.get(x.kind, x.kind)} {x.document.full_number if x.document else ''}".strip(),
                                     "link": f"/inspections/{x.id}", "status": st, "summary": summary, "creator": x.created_by,
                                     "document_id": x.document_id}
    return out


def _calc_status(info: dict, result_name: str) -> tuple[str, str]:
    results = info["results"]
    if result_name:
        r = next((x for x in results if x.get("name") == result_name), None)
        if not r:
            return "pending", f"找不到結果「{result_name}」"
        res = [r]
    else:
        res = results
    if not res:
        return "pending", "計算書還沒有關鍵結果"
    parts = []
    for r in res[:3]:
        unit = f" {r.get('unit')}" if r.get("unit") else ""
        mark = " OK" if r.get("ok") is True else " NG" if r.get("ok") is False else ""
        parts.append(f"{r.get('name')} = {fmt_num(r.get('value'))}{unit}{mark}")
    summary = "；".join(parts) + (f" 等 {len(res)} 項" if len(res) > 3 else "")
    if any(r.get("ok") is False for r in res):
        return "ng", summary
    if not info["released"]:
        return "pending", summary + "（計算書未發行）"
    if all(r.get("ok") is True for r in res):
        return "ok", summary
    return "pending", summary + "（沒有判定）"


def link_state(lk: RequirementLink, infos: dict) -> dict:
    info = infos.get((lk.target_type, lk.target_id))
    if not info:
        return {"status": "missing", "summary": "目標已刪除", "info": None}
    if lk.target_type == "calc":
        st, summary = _calc_status(info, lk.result_name)
    else:
        st, summary = info["status"], info["summary"]
    return {"status": st, "summary": summary, "info": info}


def link_out(lk: RequirementLink, r: Requirement, infos: dict) -> dict:
    s = link_state(lk, infos)
    info = s["info"]
    return {
        "id": lk.id,
        "target_type": lk.target_type,
        "type_label": TARGET_TYPES.get(lk.target_type, lk.target_type),
        "kind": "realize" if lk.target_type == "document" else "verify",
        "target_id": lk.target_id,
        "result_name": lk.result_name,
        "note": lk.note,
        "label": info["label"] if info else f"#{lk.target_id}",
        "title": info["title"] if info else "",
        "link": info["link"] if info else "",
        "missing": info is None,
        "status": s["status"],
        "status_label": LINK_STATUS[s["status"]],
        "summary": s["summary"],
        "stale": lk.confirmed_revision < r.revision,
        "confirmed_revision": lk.confirmed_revision,
        "confirmed_by": _user(lk.confirmed_by),
        "confirmed_at": lk.confirmed_at.isoformat() if lk.confirmed_at else None,
    }


def verify_of(r: Requirement, infos: dict) -> dict:
    ok = ng = pending = stale = 0
    realized = designing = 0
    for lk in r.links:
        st = link_state(lk, infos)["status"]
        is_stale = lk.confirmed_revision < r.revision
        stale += is_stale
        if lk.target_type == "document":
            realized += st == "realized"
            designing += st != "realized"
            continue
        if st == "ng":
            ng += 1
        elif st == "ok" and not is_stale:
            ok += 1
        else:
            pending += 1
    total = ok + ng + pending
    if ng:
        v = "failed"
    elif not total:
        v = "unverified"
    elif ok == total:
        v = "verified"
    else:
        v = "verifying"
    return {"verify": v, "verify_label": VERIFY[v], "verify_links": total, "ok": ok, "ng": ng, "pending": pending,
            "stale": stale, "realize_links": realized + designing, "realized": realized}


def req_out(r: Requirement, user: User | None, infos: dict, full: bool = True) -> dict:
    v = verify_of(r, infos)
    out = {
        "id": r.id,
        "number": r.number,
        "code": r.code,
        "title": r.title,
        "description": r.description,
        "category": r.category,
        "priority": r.priority,
        "priority_label": PRIORITY.get(r.priority, r.priority),
        "criterion": r.criterion,
        "target": r.target,
        "lower": r.lower,
        "upper": r.upper,
        "unit": r.unit,
        "target_text": target_text(r),
        "source": r.source,
        "source_document": {"id": r.source_document.id, "full_number": r.source_document.full_number,
                            "title": r.source_document.title} if r.source_document else None,
        "project": {"id": r.project.id, "code": r.project.code, "name": r.project.name},
        "owner": _user(r.owner),
        "status": r.status,
        "status_label": STATUS.get(r.status, r.status),
        "revision": r.revision,
        "cancel_reason": r.cancel_reason,
        "approved_by": _user(r.approved_by),
        "approved_at": r.approved_at.isoformat() if r.approved_at else None,
        "created_by": _user(r.created_by),
        "created_at": r.created_at.isoformat(),
        "updated_at": r.updated_at.isoformat() if r.updated_at else None,
        **v,
    }
    if full:
        out["links"] = [link_out(lk, r, infos) for lk in r.links]
        out["history"] = list(r.history or [])
    if user is not None:
        editable = can_edit(r, user)
        out["can_edit"] = editable and r.status != "cancelled"
        out["can_approve"] = editable and r.status == "draft"
        out["can_cancel"] = editable and r.status != "cancelled"
        out["can_reopen"] = editable and r.status == "cancelled"
        out["can_delete"] = editable and r.status == "draft" and not r.links
    return out


def outs(db: Session, reqs: list[Requirement], user: User | None, full: bool = False) -> list[dict]:
    infos = resolve(db, [lk for r in reqs for lk in r.links])
    return [req_out(r, user, infos, full) for r in reqs]


def one_out(db: Session, r: Requirement, user: User | None) -> dict:
    return req_out(r, user, resolve(db, r.links), True)


# ---------------------------------------------------------------- 建立、修改、狀態


def create(db: Session, user: User, data: dict) -> Requirement:
    if not data.get("project_id") or not db.get(Project, data["project_id"]):
        fail(422, "請選擇專案")
    v = clean(db, data)
    r = Requirement(project_id=data["project_id"], created_by_id=user.id, status="draft", revision=1, history=[], **v)
    db.add(r)
    db.flush()
    r.number = f"REQ-{r.id:05d}"
    db.flush()
    audit.log(db, user, "requirement_create", "requirement", r.id, number=r.number, title=r.title)
    return r


def _notify_users(db: Session, r: Requirement) -> list[User]:
    users = [r.owner, r.created_by]
    for info in resolve(db, r.links).values():
        users.append(info.get("creator"))
    return [u for u in users if u]


def update(db: Session, r: Requirement, user: User, data: dict) -> dict:
    _require_edit(r, user)
    if r.status == "cancelled":
        fail(409, "需求已取消，請先重新開啟")
    before = _values(r)
    v = clean(db, data, before)
    changed = [k for k in v if v[k] != before.get(k)]
    if not changed:
        return {"revised": False, "changed": []}
    key_changed = [k for k in changed if k in KEY_FIELDS]
    note = str(data.get("change_note") or "").strip()
    if r.status == "active":
        if get_config(db)["require_owner"] and not v.get("owner_id"):
            fail(422, "已核定的需求要有負責人")
        if key_changed and not note:
            fail(422, "已核定的需求修改了" + "、".join(FIELD_LABEL[k] for k in key_changed) + "，請填寫修改說明")
    for k in changed:
        setattr(r, k, v[k])
    revised = r.status == "active" and bool(key_changed)
    if revised:
        def show(k, x):
            return fmt_num(x) if k in ("target", "lower", "upper") else (PRIORITY.get(x, x) if k == "priority" else CRITERIA.get(x, x) if k == "criterion" else x)

        r.history = list(r.history or []) + [{
            "revision": r.revision + 1, "at": utcnow().isoformat(), "by": user.display_name, "note": note[:500],
            "changes": [{"field": k, "label": FIELD_LABEL[k], "before": show(k, before.get(k)), "after": show(k, v[k])} for k in key_changed],
        }]
        r.revision += 1
        db.flush()
        db.refresh(r)
        notify(db, _notify_users(db, r), f"需求已修訂：{r.number} v{r.revision}",
               f"{user.display_name} 修改了 {r.code + ' ' if r.code else ''}{r.title}（{'、'.join(FIELD_LABEL[k] for k in key_changed)}）：{note[:120]}。"
               "請確認相關的設計與驗證是否仍符合", f"/requirements/{r.id}", exclude=user)
        audit.log(db, user, "requirement_revise", "requirement", r.id, number=r.number, revision=r.revision,
                  fields=key_changed, note=note[:200])
    else:
        db.flush()
        audit.log(db, user, "requirement_update", "requirement", r.id, number=r.number, fields=changed)
    return {"revised": revised, "changed": changed}


def approve(db: Session, r: Requirement, user: User) -> None:
    _require_edit(r, user)
    if r.status != "draft":
        fail(409, "只有草稿可以核定")
    if get_config(db)["require_owner"] and not r.owner_id:
        fail(422, "核定前請指定負責人")
    r.status = "active"
    r.approved_by_id, r.approved_at = user.id, utcnow()
    db.flush()
    audit.log(db, user, "requirement_approve", "requirement", r.id, number=r.number, revision=r.revision)


def cancel(db: Session, r: Requirement, user: User, reason: str) -> None:
    _require_edit(r, user)
    if r.status == "cancelled":
        fail(409, "需求已經取消")
    reason = (reason or "").strip()
    if not reason:
        fail(422, "請填寫取消原因")
    r.status, r.cancel_reason = "cancelled", reason
    db.flush()
    audit.log(db, user, "requirement_cancel", "requirement", r.id, number=r.number, reason=reason[:200])


def reopen(db: Session, r: Requirement, user: User) -> None:
    _require_edit(r, user)
    if r.status != "cancelled":
        fail(409, "只有已取消的需求可以重新開啟")
    r.status, r.cancel_reason = "draft", ""
    r.approved_by_id, r.approved_at = None, None
    db.flush()
    audit.log(db, user, "requirement_reopen", "requirement", r.id, number=r.number)


def delete(db: Session, r: Requirement, user: User) -> None:
    _require_edit(r, user)
    if r.status != "draft" or r.links:
        fail(409, "只能刪除沒有關聯的草稿；其他需求請改用取消")
    audit.log(db, user, "requirement_delete", "requirement", r.id, number=r.number)
    db.delete(r)
    db.flush()


# ---------------------------------------------------------------- 關聯


def _target(db: Session, t: str, tid: int):
    model = {"document": Document, "calc": Document, "stack": ToleranceStack, "fmea": Fmea, "inspection": Inspection}.get(t)
    if not model:
        fail(422, "關聯類型只能是 document、calc、stack、fmea、inspection")
    obj = db.get(model, tid) if tid else None
    if not obj:
        fail(404, f"找不到{TARGET_TYPES[t]}")
    return obj


def add_link(db: Session, r: Requirement, user: User, data: dict) -> RequirementLink:
    _require_edit(r, user)
    if r.status == "cancelled":
        fail(409, "需求已取消")
    t = data.get("target_type") or ""
    obj = _target(db, t, data.get("target_id"))
    name = str(data.get("result_name") or "").strip()
    if t == "calc":
        if obj.doc_type != DocType.calculation:
            fail(422, "請選擇「計算書」類型的文件")
        if name:
            sheet = db.scalar(select(CalcSheet).where(CalcSheet.document_id == obj.id))
            if not sheet or not any(x.get("name") == name for x in sheet.results or []):
                fail(422, f"計算書沒有「{name}」這個結果")
    else:
        name = ""
        if t == "document" and obj.doc_type == DocType.calculation:
            fail(422, "計算書請用「計算書」類型關聯，才會讀取計算結果")
    if any(lk.target_type == t and lk.target_id == obj.id and lk.result_name == name for lk in r.links):
        fail(409, "已經關聯過了")
    lk = RequirementLink(target_type=t, target_id=obj.id, result_name=name[:100], note=str(data.get("note") or "").strip(),
                         confirmed_revision=r.revision, confirmed_by_id=user.id, confirmed_at=utcnow(), created_by_id=user.id)
    r.links.append(lk)
    db.flush()
    audit.log(db, user, "requirement_link", "requirement", r.id, number=r.number, target=f"{t}:{obj.id}", result=name or None)
    return lk


def _link(r: Requirement, lid: int) -> RequirementLink:
    lk = next((x for x in r.links if x.id == lid), None)
    if not lk:
        fail(404, "找不到這筆關聯")
    return lk


def remove_link(db: Session, r: Requirement, user: User, lid: int) -> None:
    _require_edit(r, user)
    lk = _link(r, lid)
    r.links.remove(lk)
    db.flush()
    audit.log(db, user, "requirement_unlink", "requirement", r.id, number=r.number, target=f"{lk.target_type}:{lk.target_id}")


def confirm_link(db: Session, r: Requirement, user: User, lid: int) -> None:
    _require_edit(r, user)
    lk = _link(r, lid)
    lk.confirmed_revision = r.revision
    lk.confirmed_by_id, lk.confirmed_at = user.id, utcnow()
    db.flush()
    audit.log(db, user, "requirement_confirm", "requirement", r.id, number=r.number, target=f"{lk.target_type}:{lk.target_id}",
              revision=r.revision)


# ---------------------------------------------------------------- 查詢


def _sort_key(r: Requirement):
    parts = []
    for p in (r.code or "").replace("-", ".").split("."):
        parts.append((0, int(p), "") if p.isdigit() else (1, 0, p))
    return (not r.code, parts, r.id)


def query(db: Session, *, project_id: int | None = None, category: str = "", priority: str = "", status: str = "",
          owner_id: int | None = None, q: str = "") -> list[Requirement]:
    stmt = select(Requirement).options(*_options())
    if project_id:
        stmt = stmt.where(Requirement.project_id == project_id)
    if category:
        stmt = stmt.where(Requirement.category == category)
    if priority:
        stmt = stmt.where(Requirement.priority == priority)
    if status == "open":
        stmt = stmt.where(Requirement.status != "cancelled")
    elif status:
        stmt = stmt.where(Requirement.status == status)
    if owner_id:
        stmt = stmt.where(Requirement.owner_id == owner_id)
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Requirement.number.ilike(like), Requirement.code.ilike(like), Requirement.title.ilike(like),
                              Requirement.description.ilike(like), Requirement.source.ilike(like)))
    return sorted(db.scalars(stmt).all(), key=_sort_key)


def search(db: Session, user: User, *, verify: str = "", stale: bool = False, **kw) -> list[dict]:
    rows = outs(db, query(db, **kw), user)
    if verify:
        rows = [r for r in rows if r["verify"] == verify]
    if stale:
        rows = [r for r in rows if r["stale"]]
    return rows


MATRIX_COLS = ("document", "calc", "stack", "fmea", "inspection")


def matrix(db: Session, project_id: int) -> dict:
    reqs = [r for r in query(db, project_id=project_id) if r.status != "cancelled"]
    infos = resolve(db, [lk for r in reqs for lk in r.links])
    rows = []
    for r in reqs:
        cells = {c: [] for c in MATRIX_COLS}
        for lk in r.links:
            o = link_out(lk, r, infos)
            cells[lk.target_type].append({k: o[k] for k in ("id", "label", "title", "link", "status", "status_label", "summary",
                                                             "stale", "result_name", "missing")})
        v = verify_of(r, infos)
        rows.append({"id": r.id, "number": r.number, "code": r.code, "title": r.title, "category": r.category,
                     "priority": r.priority, "priority_label": PRIORITY.get(r.priority, r.priority), "status": r.status,
                     "target_text": target_text(r), "revision": r.revision, "cells": cells, **v})
    return {"columns": [{"key": c, "label": TARGET_TYPES[c]} for c in MATRIX_COLS], "rows": rows}


def stats(db: Session, project_id: int | None = None) -> dict:
    reqs = [r for r in query(db, project_id=project_id) if r.status != "cancelled"]
    infos = resolve(db, [lk for r in reqs for lk in r.links])
    blank = {"total": 0, "verified": 0, "verifying": 0, "unverified": 0, "failed": 0, "stale": 0, "no_realization": 0}
    total = dict(blank)
    projects: dict = {}
    cats: dict = {}
    pris = {k: dict(blank) for k in PRIORITY}
    must_open = []
    for r in reqs:
        v = verify_of(r, infos)
        p = projects.setdefault(r.project_id, {"project": {"id": r.project.id, "code": r.project.code, "name": r.project.name}, **blank})
        c = cats.setdefault(r.category, {"category": r.category, **blank})
        for bucket in (total, p, c, pris[r.priority]):
            bucket["total"] += 1
            bucket[v["verify"]] += 1
            bucket["stale"] += 1 if v["stale"] else 0
            bucket["no_realization"] += 1 if not v["realize_links"] else 0
        if r.priority == "must" and v["verify"] != "verified":
            must_open.append({"id": r.id, "number": r.number, "code": r.code, "title": r.title, "verify": v["verify"],
                              "verify_label": v["verify_label"], "project_code": r.project.code})

    def rate(b):
        return {**b, "rate": round(b["verified"] / b["total"] * 100, 1) if b["total"] else 0.0}

    return {
        "total": rate(total),
        "projects": sorted((rate(p) for p in projects.values()), key=lambda x: (x["rate"], -x["total"])),
        "categories": [rate(c) for c in sorted(cats.values(), key=lambda x: -x["total"])],
        "priorities": [{"priority": k, "label": PRIORITY[k], **rate(pris[k])} for k in PRIORITY],
        "must_open": must_open[:50],
        "must_open_count": len(must_open),
    }


def _doc_target_ids(db: Session, doc: Document) -> list[tuple[str, int, str]]:
    """這份文件相關的關聯目標：(type, id, 經由說明)。"""
    out = [("document", doc.id, "實現文件"), ("calc", doc.id, "計算書")]
    for s in db.scalars(select(ToleranceStack).where(ToleranceStack.document_id == doc.id)):
        out.append(("stack", s.id, f"公差分析 {s.number}"))
    for f in db.scalars(select(Fmea).where(Fmea.document_id == doc.id)):
        out.append(("fmea", f.id, f"DFMEA {f.number}"))
    for x in db.scalars(select(Inspection).where(Inspection.document_id == doc.id)):
        out.append(("inspection", x.id, f"檢驗 {x.number}"))
    return out


def related(db: Session, doc: Document) -> list[tuple[Requirement, list[str]]]:
    targets = _doc_target_ids(db, doc)
    via: dict[int, list[str]] = {}
    conds = [((RequirementLink.target_type == t) & (RequirementLink.target_id == i)) for t, i, _ in targets]
    lookup = {(t, i): label for t, i, label in targets}
    for lk in db.scalars(select(RequirementLink).where(or_(*conds))):
        label = lookup[(lk.target_type, lk.target_id)]
        if lk.result_name:
            label += f"（{lk.result_name}）"
        via.setdefault(lk.requirement_id, [])
        if label not in via[lk.requirement_id]:
            via[lk.requirement_id].append(label)
    for rid in db.scalars(select(Requirement.id).where(Requirement.source_document_id == doc.id)):
        via.setdefault(rid, []).append("來源規格書")
    if not via:
        return []
    reqs = db.scalars(select(Requirement).where(Requirement.id.in_(via)).options(*_options())).all()
    return [(r, via[r.id]) for r in sorted(reqs, key=_sort_key)]


def for_document(db: Session, doc: Document, user: User) -> dict:
    rel = related(db, doc)
    infos = resolve(db, [lk for r, _ in rel for lk in r.links])
    items = [req_out(r, user, infos, False) | {"via": via} for r, via in rel]
    return {"items": items, "failed": sum(1 for x in items if x["verify"] == "failed" and x["status"] != "cancelled"),
            "stale": sum(1 for x in items if x["stale"])}


def for_impact(db: Session, doc: Document) -> list[dict]:
    rel = [(r, via) for r, via in related(db, doc) if r.status != "cancelled"]
    infos = resolve(db, [lk for r, _ in rel for lk in r.links])
    out = []
    for r, via in rel:
        v = verify_of(r, infos)
        out.append({"id": r.id, "number": r.number, "code": r.code, "title": r.title, "status": r.status,
                    "status_label": STATUS.get(r.status, r.status), "priority_label": PRIORITY.get(r.priority, r.priority),
                    "target_text": target_text(r), "verify": v["verify"], "verify_label": v["verify_label"], "via": "、".join(via)})
    return out


def targets(db: Session, t: str, q: str = "", project_id: int | None = None, limit: int = 20) -> list[dict]:
    """新增關聯時搜尋目標。"""
    like = f"%{q.strip()}%" if q.strip() else None
    out = []
    if t in ("document", "calc"):
        stmt = select(Document).options(selectinload(Document.versions))
        stmt = stmt.where(Document.doc_type == DocType.calculation) if t == "calc" else stmt.where(Document.doc_type != DocType.calculation)
        if project_id:
            stmt = stmt.where(Document.project_id == project_id)
        if like:
            stmt = stmt.where(or_(Document.doc_number.ilike(like), Document.title.ilike(like)))
        docs = db.scalars(stmt.order_by(Document.id.desc()).limit(limit)).all()
        sheets = {}
        if t == "calc" and docs:
            sheets = {s.document_id: s for s in db.scalars(select(CalcSheet).where(CalcSheet.document_id.in_([d.id for d in docs])))}
        for d in docs:
            row = {"id": d.id, "label": d.full_number, "title": d.title, "status_label": "已發行" if d.latest_released_version else "未發行"}
            if t == "calc":
                row["results"] = [{"name": x.get("name"), "value": x.get("value"), "unit": x.get("unit"), "ok": x.get("ok")}
                                  for x in (sheets[d.id].results if d.id in sheets else [])]
            out.append(row)
        return out
    model = {"stack": ToleranceStack, "fmea": Fmea, "inspection": Inspection}.get(t)
    if not model:
        fail(422, "關聯類型只能是 document、calc、stack、fmea、inspection")
    stmt = select(model).join(Document, model.document_id == Document.id).options(selectinload(model.document).selectinload(Document.versions))
    if project_id:
        stmt = stmt.where(Document.project_id == project_id)
    if like:
        conds = [model.number.ilike(like), Document.doc_number.ilike(like), Document.title.ilike(like)]
        if hasattr(model, "title"):
            conds.append(model.title.ilike(like))
        stmt = stmt.where(or_(*conds))
    from app.services import fmea as fm
    from app.services import inspections as ins
    from app.services import tolerance_stacks as ts

    labels = {"stack": ts.STATUS, "fmea": fm.STATUS, "inspection": ins.STATUS}[t]
    for x in db.scalars(stmt.order_by(model.id.desc()).limit(limit)):
        title = getattr(x, "title", "") or ""
        out.append({"id": x.id, "label": x.number, "title": f"{title} · {x.document.full_number} {x.document.title}".strip(" ·"),
                    "status_label": labels.get(x.status, x.status)})
    return out


# ---------------------------------------------------------------- Excel


def _style(ws, widths):
    from openpyxl.styles import Alignment, Font, PatternFill

    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = w
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor=pdf_brand.XLSX_HEAD)
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "C2"


VERIFY_FILL = {"verified": "C6EFCE", "verifying": "DDEBF7", "unverified": "EDEDED", "failed": "F8CBAD"}


def export_excel(db: Session, project_id: int) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import PatternFill

    reqs = query(db, project_id=project_id)
    infos = resolve(db, [lk for r in reqs for lk in r.links])
    wb = Workbook()
    ws = wb.active
    ws.title = "需求清單"
    ws.append(["編號", "條號", "標題", "類別", "優先度", "判定", "目標", "下限", "上限", "單位", "來源", "說明", "負責人", "狀態", "版次",
               "驗證狀態", "需重新確認"])
    for r in reqs:
        v = verify_of(r, infos)
        ws.append([r.number, r.code, r.title, r.category, PRIORITY.get(r.priority), CRITERIA.get(r.criterion), r.target, r.lower,
                   r.upper, r.unit, r.source, r.description, r.owner.display_name if r.owner else "", STATUS.get(r.status), r.revision,
                   v["verify_label"], v["stale"] or None])
        ws.cell(row=ws.max_row, column=16).fill = PatternFill("solid", fgColor=VERIFY_FILL[v["verify"]])
    _style(ws, [11, 8, 28, 9, 7, 8, 9, 8, 8, 6, 20, 30, 9, 7, 5, 9, 9])
    m = matrix(db, project_id)
    ws2 = wb.create_sheet("追溯矩陣")
    ws2.append(["條號", "需求", "目標", *[c["label"] for c in m["columns"]], "驗證狀態"])
    for row in m["rows"]:
        cells = []
        for c in MATRIX_COLS:
            cells.append("\n".join(f"{x['label']}{'（' + x['result_name'] + '）' if x['result_name'] else ''} {x['status_label']}"
                                   + ("（需重新確認）" if x["stale"] else "") for x in row["cells"][c]))
        ws2.append([row["code"] or row["number"], row["title"], row["target_text"], *cells, row["verify_label"]])
        ws2.cell(row=ws2.max_row, column=4 + len(MATRIX_COLS)).fill = PatternFill("solid", fgColor=VERIFY_FILL[row["verify"]])
    _style(ws2, [9, 28, 14, 22, 26, 18, 14, 14, 9])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


IMPORT_HEADERS = {
    "code": ("條號", "項次", "編號", "code"),
    "title": ("標題", "需求", "需求名稱", "項目", "title"),
    "category": ("類別", "分類", "category"),
    "priority": ("優先度", "優先", "priority"),
    "criterion": ("判定", "判定方式", "criterion"),
    "target": ("目標", "目標值", "target"),
    "lower": ("下限", "lower"),
    "upper": ("上限", "upper"),
    "unit": ("單位", "unit"),
    "source": ("來源", "source"),
    "description": ("說明", "描述", "備註", "description"),
}
PRIORITY_ALIAS = {"必須": "must", "應該": "should", "希望": "nice", "must": "must", "should": "should", "nice": "nice"}
CRITERIA_ALIAS = {">=": ">=", "≥": ">=", "以上": ">=", "<=": "<=", "≤": "<=", "以下": "<=", "range": "range", "範圍": "range",
                  "~": "range", "～": "range", "=": "=", "等於": "=", "text": "text", "文字": "text", "文字敘述": "text"}


def parse_excel(data: bytes) -> list[dict]:
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:  # noqa: BLE001
        fail(422, "無法讀取 Excel 檔（請使用 .xlsx 格式）")
    rows = list(wb.worksheets[0].iter_rows(values_only=True))
    wb.close()
    cols, header = {}, None
    for idx, row in enumerate(rows[:20]):
        found = {}
        for ci, cell in enumerate(row):
            text = str(cell or "").strip().lower()
            for key, names in IMPORT_HEADERS.items():
                if text and text in [n.lower() for n in names] and key not in found:
                    found[key] = ci
        if "title" in found:
            cols, header = found, idx
            break
    if header is None:
        fail(422, "找不到表頭：需要「標題」欄，以及條號、類別、優先度、判定、目標、單位等欄位")
    out = []
    for idx, row in enumerate(rows[header + 1:], start=header + 2):
        if not row or all(c is None or str(c).strip() == "" for c in row):
            continue
        out.append({"row": idx, **{k: (row[ci] if ci < len(row) else None) for k, ci in cols.items()}})
    if len(out) > 500:
        fail(422, "一次最多匯入 500 條需求")
    return out


def _import_value(raw: dict) -> dict:
    d = {}
    for k in ("code", "title", "category", "unit", "source", "description"):
        if k in raw:
            val = raw[k]
            d[k] = fmt_num(val) if isinstance(val, float) else str(val if val is not None else "").strip()
    for k in ("target", "lower", "upper"):
        if k in raw:
            d[k] = raw[k]
    if "priority" in raw:
        p = str(raw["priority"] or "").strip()
        d["priority"] = PRIORITY_ALIAS.get(p.lower(), PRIORITY_ALIAS.get(p, p)) if p else "must"
    crit = str(raw.get("criterion") or "").strip()
    if crit:
        d["criterion"] = CRITERIA_ALIAS.get(crit.lower(), crit)
    elif raw.get("lower") not in (None, "") and raw.get("upper") not in (None, ""):
        d["criterion"] = "range"
    elif raw.get("target") in (None, ""):
        d["criterion"] = "text"
    else:
        d["criterion"] = ""  # 有目標值卻沒有判定：交給檢查報錯
    return d


def preview_import(db: Session, project_id: int, raw: list[dict]) -> list[dict]:
    existing = {r.code: r for r in db.scalars(select(Requirement).where(Requirement.project_id == project_id,
                                                                       Requirement.code != "").options(*_options()))}
    out, seen = [], set()
    for x in raw:
        d = _import_value(x)
        row = {"row": x["row"], "code": d.get("code", ""), "title": d.get("title", ""), "action": "create", "errors": [],
               "changes": [], "data": d, "target_id": None}
        try:
            if d.get("criterion") == "":
                fail(422, "有目標值時請填判定（>=、<=、範圍、=）")
            cur = existing.get(d.get("code") or "")
            base = _values(cur) if cur else None
            v = clean(db, d, base)
            row["title"] = v["title"]
            row["data"] = v
            row["target_text"] = target_text(SimpleNamespace(**v))
            if d.get("code"):
                if d["code"] in seen:
                    fail(422, f"條號 {d['code']} 在檔案中重複")
                seen.add(d["code"])
            if cur:
                row["target_id"] = cur.id
                row["number"] = cur.number
                diff = [k for k in v if k not in ("owner_id", "source_document_id") and v[k] != base.get(k)]
                row["changes"] = [FIELD_LABEL.get(k, k) for k in diff]
                if not diff:
                    row["action"] = "unchanged"
                elif cur.status != "draft":
                    row["action"] = "locked"
                else:
                    row["action"] = "update"
        except VersioningError as e:
            row["action"] = "error"
            row["errors"].append(e.message)
        out.append(row)
    return out


def commit_import(db: Session, project_id: int, rows: list[dict], user: User) -> dict:
    created = updated = 0
    for row in rows:
        if row["action"] == "create":
            v = row["data"]
            r = Requirement(project_id=project_id, created_by_id=user.id, status="draft", revision=1, history=[], **v)
            db.add(r)
            db.flush()
            r.number = f"REQ-{r.id:05d}"
            created += 1
        elif row["action"] == "update":
            r = db.get(Requirement, row["target_id"])
            for k, val in row["data"].items():
                setattr(r, k, val)
            updated += 1
    db.flush()
    audit.log(db, user, "requirement_import", "project", project_id, created=created, updated=updated)
    return {"created": created, "updated": updated}

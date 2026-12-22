"""P92 新進工程師訓練：學習路徑、學員訓練、小測驗、導師階段簽核與主管結訓、進度看板。

- 路徑分階段，每階段有項目（help 說明文章、lesson 設計經驗、cam 凸輪案例、document 規範與文件、task 實作任務）與小測驗。
- 指派時把路徑複製到 path_snapshot，之後修改路徑不影響進行中的學員。
- help 依說明中心閱讀紀錄（HelpRead）自動完成；lesson／cam／document 學員按「已讀完」；task 學員提出、導師確認或退回。
- 階段：必修項目都完成且小測驗及格，導師（或主管）才能簽核；全部簽核後主管結訓。
- 主管＝管理員，或訓練設定 manager_ids 中的人。
"""

from __future__ import annotations

import copy
import io
import re
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    CamCase,
    Document,
    HelpArticle,
    HelpRead,
    Lesson,
    Role,
    SystemSetting,
    TrainingEnrollment,
    TrainingPath,
    User,
    utcnow,
)
from app.services import audit
from app.services.notify import notify
from app.services.versioning import VersioningError

KEY = "training"
DEFAULTS = {"manager_ids": [], "remind_days": 3, "default_pass_score": 80}
TYPES = {"help": "說明文章", "lesson": "設計經驗", "cam": "凸輪案例", "document": "規範與文件", "task": "實作任務"}
STATUS = {"active": "進行中", "completed": "已結訓", "cancelled": "已取消"}
ITEM_STATE = {"todo": "未完成", "submitted": "待導師確認", "rejected": "退回", "done": "已完成"}
MAX_STAGES, MAX_ITEMS, MAX_QUESTIONS = 12, 30, 20


def fail(status: int, message: str):
    raise VersioningError(status, message)


def today() -> date:
    return date.today()


# ---------------------------------------------------------------- 設定與權限


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = dict(row.value) if row else {}
    ids = [int(x) for x in v.get("manager_ids") or [] if isinstance(x, int) and not isinstance(x, bool)]
    days, score = v.get("remind_days", 3), v.get("default_pass_score", 80)
    return {"manager_ids": ids, "remind_days": days if isinstance(days, int) and 0 <= days <= 30 else 3,
            "default_pass_score": score if isinstance(score, int) and 50 <= score <= 100 else 80}


def save_config(db: Session, user: User, value: dict) -> dict:
    if user.role != Role.admin:
        fail(403, "只有管理員可以修改訓練設定")
    ids = []
    for x in value.get("manager_ids") or []:
        u = db.get(User, x) if isinstance(x, int) else None
        if u is None or not u.is_active:
            fail(422, "訓練主管必須是在職的使用者")
        if u.id not in ids:
            ids.append(u.id)
    days, score = value.get("remind_days", 3), value.get("default_pass_score", 80)
    if not isinstance(days, int) or not 0 <= days <= 30:
        fail(422, "提前提醒天數必須是 0～30")
    if not isinstance(score, int) or not 50 <= score <= 100:
        fail(422, "預設及格分數必須是 50～100")
    cfg = {"manager_ids": ids, "remind_days": days, "default_pass_score": score}
    row = db.get(SystemSetting, KEY)
    if row:
        row.value = cfg
    else:
        db.add(SystemSetting(key=KEY, value=cfg))
    audit.log(db, user, "training_settings", "system", None, **cfg)
    db.commit()
    return settings_out(db)


def settings_out(db: Session) -> dict:
    cfg = get_config(db)
    users = [db.get(User, i) for i in cfg["manager_ids"]]
    return {**cfg, "managers": [{"id": u.id, "display_name": u.display_name} for u in users if u]}


def is_manager(db: Session, user: User) -> bool:
    return user.role == Role.admin or user.id in get_config(db)["manager_ids"]


def _manager(db: Session, user: User) -> None:
    if not is_manager(db, user):
        fail(403, "只有管理員或訓練主管可以操作")


def _managers(db: Session, e: TrainingEnrollment) -> list[User]:
    if e.manager:
        return [e.manager]
    ids = get_config(db)["manager_ids"]
    return list(db.scalars(select(User).where((User.role == Role.admin) | User.id.in_(ids or [0]), User.is_active.is_(True))))


# ---------------------------------------------------------------- 路徑


def _s(v, n: int) -> str:
    return (v if isinstance(v, str) else "").strip()[:n]


def _ref_title(db: Session, t: str, ref_id) -> str | None:
    if not isinstance(ref_id, int) or isinstance(ref_id, bool):
        return None
    if t == "help":
        a = db.get(HelpArticle, ref_id)
        return a.title if a and a.published else None
    if t == "lesson":
        x = db.get(Lesson, ref_id)
        return f"{x.number} {x.title}" if x else None
    if t == "cam":
        x = db.get(CamCase, ref_id)
        return f"{x.number} {x.title}" if x else None
    if t == "document":
        x = db.get(Document, ref_id)
        return f"{x.full_number} {x.title}" if x else None
    return None


def _clean_question(q, i: int) -> dict:
    if not isinstance(q, dict):
        fail(422, f"第 {i} 題格式不正確")
    text = _s(q.get("q"), 300)
    opts = q.get("options")
    if not text:
        fail(422, f"第 {i} 題沒有題目")
    if not isinstance(opts, list) or len(opts) != 4 or any(not _s(o, 200) for o in opts):
        fail(422, f"第 {i} 題要有 4 個選項")
    ans = q.get("answer")
    if isinstance(ans, bool) or not isinstance(ans, int) or not 0 <= ans <= 3:
        fail(422, f"第 {i} 題的答案要是第 1～4 個選項")
    return {"q": text, "options": [_s(o, 200) for o in opts], "answer": ans, "explain": _s(q.get("explain"), 500)}


def clean_stages(db: Session, stages, default_score: int) -> list[dict]:
    if not isinstance(stages, list) or not 1 <= len(stages) <= MAX_STAGES:
        fail(422, f"學習路徑要有 1～{MAX_STAGES} 個階段")
    out, keys = [], set()
    for n, s in enumerate(stages, 1):
        if not isinstance(s, dict):
            fail(422, f"第 {n} 階段格式不正確")
        name = _s(s.get("name"), 100)
        if not name:
            fail(422, f"第 {n} 階段沒有名稱")
        key = _s(s.get("key"), 32) or f"s{n}"
        if not re.fullmatch(r"[A-Za-z0-9_-]+", key) or key in keys:
            key = f"s{n}"
            while key in keys:
                key += "x"
        keys.add(key)
        items_in = s.get("items") or []
        if not isinstance(items_in, list) or len(items_in) > MAX_ITEMS:
            fail(422, f"「{name}」最多 {MAX_ITEMS} 個項目")
        items, ikeys = [], set()
        for m, it in enumerate(items_in, 1):
            if not isinstance(it, dict) or it.get("type") not in TYPES:
                fail(422, f"「{name}」第 {m} 項的類型不正確")
            t = it["type"]
            title = _s(it.get("title"), 200)
            ref = it.get("ref_id")
            if t == "task":
                ref = None
                if not title:
                    fail(422, f"「{name}」第 {m} 項實作任務要填內容")
            else:
                found = _ref_title(db, t, ref)
                if found is None:
                    fail(422, f"「{name}」第 {m} 項找不到對應的{TYPES[t]}")
                title = title or found[:200]
            ik = _s(it.get("key"), 32) or f"i{m}"
            if not re.fullmatch(r"[A-Za-z0-9_-]+", ik) or ik in ikeys:
                ik = f"i{m}"
                while ik in ikeys:
                    ik += "x"
            ikeys.add(ik)
            items.append({"key": ik, "type": t, "ref_id": ref, "title": title, "note": _s(it.get("note"), 500),
                          "required": it.get("required", True) is not False})
        quiz = s.get("quiz") if isinstance(s.get("quiz"), dict) else {}
        qs = quiz.get("questions") or []
        if not isinstance(qs, list) or len(qs) > MAX_QUESTIONS:
            fail(422, f"「{name}」最多 {MAX_QUESTIONS} 題")
        score = quiz.get("pass_score", default_score)
        if isinstance(score, bool) or not isinstance(score, int) or not 50 <= score <= 100:
            fail(422, f"「{name}」及格分數必須是 50～100")
        if not items and not qs:
            fail(422, f"「{name}」至少要有一個項目或一題測驗")
        out.append({"key": key, "name": name, "items": items,
                    "quiz": {"pass_score": score, "questions": [_clean_question(q, i) for i, q in enumerate(qs, 1)]}})
    return out


def path_out(db: Session, p: TrainingPath, full: bool = True) -> dict:
    active = db.query(TrainingEnrollment).filter(TrainingEnrollment.path_id == p.id, TrainingEnrollment.status == "active").count()
    d = {"id": p.id, "name": p.name, "description": p.description, "audience": p.audience, "is_active": p.is_active,
         "stage_count": len(p.stages or []), "item_count": sum(len(s["items"]) for s in p.stages or []),
         "question_count": sum(len(s["quiz"]["questions"]) for s in p.stages or []), "active_enrollments": active,
         "created_by": p.created_by.display_name if p.created_by else "", "updated_at": p.updated_at.isoformat() if p.updated_at else None}
    if full:
        d["stages"] = p.stages
    return d


def list_paths(db: Session, user: User) -> list[dict]:
    _manager(db, user)
    return [path_out(db, p, full=False) for p in db.scalars(select(TrainingPath).order_by(TrainingPath.is_active.desc(), TrainingPath.name))]


def get_path(db: Session, pid: int) -> TrainingPath:
    p = db.get(TrainingPath, pid)
    if p is None:
        fail(404, "找不到學習路徑")
    return p


def _apply_path(db: Session, p: TrainingPath, data: dict) -> None:
    name = _s(data.get("name"), 100)
    if not name:
        fail(422, "請填路徑名稱")
    dup = db.scalar(select(TrainingPath.id).where(TrainingPath.name == name, TrainingPath.id != (p.id or 0)))
    if dup:
        fail(409, "已有同名的學習路徑")
    p.name, p.description, p.audience = name, _s(data.get("description"), 2000), _s(data.get("audience"), 100)
    p.is_active = data.get("is_active", True) is not False
    p.stages = clean_stages(db, data.get("stages"), get_config(db)["default_pass_score"])


def create_path(db: Session, user: User, data: dict) -> dict:
    _manager(db, user)
    p = TrainingPath(created_by_id=user.id)
    _apply_path(db, p, data)
    db.add(p)
    db.flush()
    audit.log(db, user, "training_path_create", "training_path", p.id, name=p.name, stages=len(p.stages))
    db.commit()
    return path_out(db, p)


def update_path(db: Session, user: User, p: TrainingPath, data: dict) -> dict:
    _manager(db, user)
    _apply_path(db, p, data)
    p.updated_at = utcnow()
    audit.log(db, user, "training_path_update", "training_path", p.id, name=p.name, stages=len(p.stages))
    db.commit()
    return path_out(db, p)


def delete_path(db: Session, user: User, p: TrainingPath) -> None:
    _manager(db, user)
    if db.scalar(select(TrainingEnrollment.id).where(TrainingEnrollment.path_id == p.id, TrainingEnrollment.status == "active").limit(1)):
        fail(409, "還有學員進行中，請改成停用")
    audit.log(db, user, "training_path_delete", "training_path", p.id, name=p.name)
    db.delete(p)
    db.commit()


def copy_path(db: Session, user: User, p: TrainingPath) -> dict:
    _manager(db, user)
    name = f"{p.name}（複製）"[:100]
    while db.scalar(select(TrainingPath.id).where(TrainingPath.name == name)):
        name = (name[:95] + "＋")[:100]
    q = TrainingPath(name=name, description=p.description, audience=p.audience, stages=copy.deepcopy(p.stages), created_by_id=user.id)
    db.add(q)
    db.flush()
    audit.log(db, user, "training_path_create", "training_path", q.id, name=q.name, copy_of=p.id)
    db.commit()
    return path_out(db, q)


TEMPLATE = [
    ("認識系統", ["start-login", "start-home", "navigation", "start-search"], []),
    ("圖面與發行", ["doc-number", "doc-create", "doc-checkout", "flow-review", "flow-change"],
     ["建立一份練習用 2D 圖面，簽出、簽入後送自檢"]),
    ("凸輪與轉台計算", ["calc-tools", "cam-cases", "calc-packs"],
     ["用機構計算工具完成一次滾齒凸輪（分度）計算並存成計算紀錄，請導師確認輸入條件"]),
    ("設計審查與變更", ["flow-design-review", "dr-ai", "ecr-ai"], ["參加一場設計審查會議，負責記錄一項待辦並追蹤到結案"]),
]


def create_template(db: Session, user: User) -> dict:
    """建立內建的「機構設計新人」路徑（只放存在的說明文章）。"""
    _manager(db, user)
    arts = {a.slug: a for a in db.scalars(select(HelpArticle).where(HelpArticle.published.is_(True)))}
    stages = []
    for name, slugs, tasks in TEMPLATE:
        items = [{"type": "help", "ref_id": arts[s].id} for s in slugs if s in arts] + [{"type": "task", "title": t} for t in tasks]
        if items:
            stages.append({"name": name, "items": items})
    name = "機構設計新人"
    while db.scalar(select(TrainingPath.id).where(TrainingPath.name == name)):
        name += "＋"
    return create_path(db, user, {"name": name, "audience": "新進機構設計工程師",
                                  "description": "滾齒凸輪轉台與搖擺頭設計新人的基本訓練：系統操作、圖面發行、凸輪計算、設計審查與變更。",
                                  "stages": stages})


# ---------------------------------------------------------------- 學員訓練


def get_enrollment(db: Session, eid: int) -> TrainingEnrollment:
    e = db.get(TrainingEnrollment, eid)
    if e is None:
        fail(404, "找不到這筆訓練")
    return e


def _role(db: Session, e: TrainingEnrollment, user: User) -> dict:
    return {"trainee": e.user_id == user.id, "mentor": e.mentor_id == user.id, "manager": is_manager(db, user)}


def _can_view(db: Session, e: TrainingEnrollment, user: User) -> dict:
    r = _role(db, e, user)
    if not any(r.values()):
        fail(403, "只有學員本人、導師與主管可以查看")
    return r


def _read_help(db: Session, uid: int) -> set[int]:
    return set(db.scalars(select(HelpRead.article_id).where(HelpRead.user_id == uid)))


def _item_state(e: TrainingEnrollment, stage: dict, item: dict, read: set[int]) -> dict:
    p = (e.progress or {}).get(stage["key"], {}).get(item["key"], {})
    if item["type"] == "help" and item["ref_id"] in read:
        return {**p, "state": "done", "auto": True}
    return {"state": "todo", **p}


def _quiz_state(e: TrainingEnrollment, stage: dict) -> dict:
    n = len(stage["quiz"]["questions"])
    q = (e.quiz or {}).get(stage["key"], {})
    return {"count": n, "pass_score": stage["quiz"]["pass_score"], "tries": q.get("tries", 0), "best": q.get("best"),
            "last": q.get("last"), "passed": n == 0 or bool(q.get("passed"))}


def _stage_eval(e: TrainingEnrollment, stage: dict, read: set[int]) -> dict:
    items = []
    for it in stage["items"]:
        st = dict(_item_state(e, stage, it, read))
        items.append({**it, "type_label": TYPES[it["type"]], "memo": st.pop("note", ""), **st})  # memo：學員提出說明
    req = [x for x in items if x["required"]]
    quiz = _quiz_state(e, stage)
    done = sum(1 for x in req if x["state"] == "done")
    missing = [x["title"] for x in req if x["state"] != "done"]
    if not quiz["passed"]:
        missing.append(f"小測驗未及格（{quiz['pass_score']} 分）")
    total = len(req) + (1 if quiz["count"] else 0)
    finished = done + (1 if quiz["count"] and quiz["passed"] else 0)
    return {"key": stage["key"], "name": stage["name"], "items": items, "quiz": quiz, "ready": not missing, "missing": missing,
            "done": finished, "total": total, "signoff": (e.stage_signoff or {}).get(stage["key"]),
            "pending": sum(1 for x in items if x["state"] == "submitted")}


def _summary(db: Session, e: TrainingEnrollment, read: set[int] | None = None) -> dict:
    read = _read_help(db, e.user_id) if read is None else read
    stages = [_stage_eval(e, s, read) for s in e.path_snapshot or []]
    total = sum(s["total"] for s in stages) or 1
    signed = sum(1 for s in stages if s["signoff"])
    cur = next((s for s in stages if not s["signoff"]), None)
    overdue = e.status == "active" and e.due_on is not None and e.due_on < today()
    best = [s["quiz"]["best"] for s in stages if s["quiz"]["count"] and s["quiz"]["best"] is not None]
    return {"id": e.id, "user": {"id": e.user.id, "display_name": e.user.display_name},
            "path_id": e.path_id, "path_name": e.path_name,
            "mentor": {"id": e.mentor.id, "display_name": e.mentor.display_name} if e.mentor else None,
            "manager": {"id": e.manager.id, "display_name": e.manager.display_name} if e.manager else None,
            "start_on": e.start_on.isoformat(), "due_on": e.due_on.isoformat() if e.due_on else None, "overdue": overdue,
            "days_left": (e.due_on - today()).days if e.due_on else None,
            "status": e.status, "status_label": STATUS[e.status], "percent": round(100 * sum(s["done"] for s in stages) / total),
            "stages_signed": signed, "stage_count": len(stages), "current_stage": cur["name"] if cur else "",
            "pending_confirm": sum(s["pending"] for s in stages), "ready_to_sign": sum(1 for s in stages if s["ready"] and not s["signoff"]),
            "quiz_avg": round(sum(best) / len(best)) if best else None, "final_signoff": e.final_signoff,
            "_stages": stages}


def _link(db: Session, it: dict) -> str:
    t, ref = it["type"], it.get("ref_id")
    if t == "help" and (a := db.get(HelpArticle, ref)):
        return f"/help?a={a.slug}"
    if t == "lesson" and (x := db.get(Lesson, ref)):
        return f"/lessons?q={x.number}"
    if t == "cam" and ref:
        return f"/cam-cases/{ref}"
    if t == "document" and ref:
        return f"/documents/{ref}"
    return ""


def enrollment_out(db: Session, e: TrainingEnrollment, user: User) -> dict:
    r = _can_view(db, e, user)
    s = _summary(db, e)
    stages = s.pop("_stages")
    for st in stages:
        for it in st["items"]:
            it["link"] = _link(db, it)
    return {**s, "stages": stages, "role": r, "can_final": r["manager"] and e.status == "active" and all(x["signoff"] for x in stages),
            "can_sign": (r["mentor"] or r["manager"]) and e.status == "active"}


def create_enrollment(db: Session, user: User, data: dict) -> dict:
    _manager(db, user)
    p = get_path(db, data.get("path_id") or 0)
    if not p.is_active:
        fail(409, "這條學習路徑已停用")
    trainee = db.get(User, data.get("user_id") or 0)
    if trainee is None or not trainee.is_active:
        fail(422, "找不到這位學員")
    mentor = db.get(User, data.get("mentor_id") or 0) if data.get("mentor_id") else None
    if data.get("mentor_id") and (mentor is None or not mentor.is_active or mentor.role == Role.viewer):
        fail(422, "導師必須是在職的工程師或管理員")
    if mentor and mentor.id == trainee.id:
        fail(422, "導師不能是學員本人")
    if db.scalar(select(TrainingEnrollment.id).where(TrainingEnrollment.user_id == trainee.id, TrainingEnrollment.path_id == p.id,
                                                     TrainingEnrollment.status == "active")):
        fail(409, f"{trainee.display_name} 已經在進行「{p.name}」")
    start = data.get("start_on") or today()
    due = data.get("due_on")
    if due and due < start:
        fail(422, "到期日不能早於開始日")
    e = TrainingEnrollment(user_id=trainee.id, path_id=p.id, path_name=p.name, path_snapshot=copy.deepcopy(p.stages),
                           mentor_id=mentor.id if mentor else None, manager_id=user.id, start_on=start, due_on=due,
                           progress={}, quiz={}, stage_signoff={}, created_by_id=user.id)
    db.add(e)
    db.flush()
    db.refresh(e)
    link = f"/training?e={e.id}"
    notify(db, [trainee], f"新人訓練：{p.name}", f"{user.display_name} 為你安排了學習路徑「{p.name}」"
           + (f"，導師 {mentor.display_name}" if mentor else "") + (f"，請在 {due} 前完成" if due else "") + "。", link)
    if mentor:
        notify(db, [mentor], f"你是 {trainee.display_name} 的訓練導師", f"學習路徑「{p.name}」，請協助確認實作任務並簽核各階段。", link)
    audit.log(db, user, "training_enroll", "training_enrollment", e.id, trainee=trainee.username, path=p.name,
              mentor=mentor.username if mentor else None, due=str(due) if due else None)
    db.commit()
    return enrollment_out(db, e, user)


def update_enrollment(db: Session, user: User, e: TrainingEnrollment, data: dict) -> dict:
    _manager(db, user)
    if e.status != "active":
        fail(409, "這筆訓練已結束")
    changes = {}
    if "mentor_id" in data:
        m = db.get(User, data["mentor_id"]) if data["mentor_id"] else None
        if data["mentor_id"] and (m is None or not m.is_active or m.role == Role.viewer or m.id == e.user_id):
            fail(422, "導師必須是學員以外、在職的工程師或管理員")
        if (m.id if m else None) != e.mentor_id:
            e.mentor_id = m.id if m else None
            changes["mentor"] = m.username if m else None
            if m:
                notify(db, [m], f"你是 {e.user.display_name} 的訓練導師", f"學習路徑「{e.path_name}」。", f"/training?e={e.id}")
    if "due_on" in data:
        if data["due_on"] and data["due_on"] < e.start_on:
            fail(422, "到期日不能早於開始日")
        e.due_on, e.reminded_on = data["due_on"], None
        changes["due"] = str(data["due_on"]) if data["due_on"] else None
    if data.get("status") == "cancelled":
        e.status = "cancelled"
        changes["status"] = "cancelled"
    audit.log(db, user, "training_enroll_update", "training_enrollment", e.id, **changes)
    db.commit()
    db.refresh(e)
    return enrollment_out(db, e, user)


def _stage(e: TrainingEnrollment, key: str) -> dict:
    s = next((x for x in e.path_snapshot or [] if x["key"] == key), None)
    if s is None:
        fail(404, "找不到這個階段")
    return s


def _open(e: TrainingEnrollment, key: str) -> None:
    if e.status != "active":
        fail(409, "這筆訓練已結束")
    if (e.stage_signoff or {}).get(key):
        fail(409, "這個階段已簽核，要修改請先撤回簽核")


def item_action(db: Session, user: User, e: TrainingEnrollment, stage_key: str, item_key: str, action: str, note: str = "") -> dict:
    r = _can_view(db, e, user)
    s = _stage(e, stage_key)
    it = next((x for x in s["items"] if x["key"] == item_key), None)
    if it is None:
        fail(404, "找不到這個項目")
    _open(e, stage_key)
    note = (note or "").strip()[:1000]
    cur = _item_state(e, s, it, _read_help(db, e.user_id))
    now = utcnow().isoformat()
    rec = {k: v for k, v in cur.items() if k != "auto"}
    if action == "read":
        if not r["trainee"]:
            fail(403, "只有學員本人可以標記已讀")
        if it["type"] == "task":
            fail(422, "實作任務要用「提出完成」")
        if it["type"] == "help":
            a = db.get(HelpArticle, it["ref_id"])
            if a and not db.scalar(select(HelpRead.id).where(HelpRead.user_id == user.id, HelpRead.article_id == a.id)):
                db.add(HelpRead(user_id=user.id, article_id=a.id))
        rec = {"state": "done", "at": now, "by": user.display_name}
    elif action == "submit":
        if not r["trainee"]:
            fail(403, "只有學員本人可以提出")
        if it["type"] != "task":
            fail(422, "只有實作任務需要提出")
        if cur["state"] in ("submitted", "done"):
            fail(409, "這個任務已提出")
        if not note:
            fail(422, "請說明做了什麼（可附文件號或連結）")
        rec = {"state": "submitted", "at": now, "by": user.display_name, "note": note}
        if e.mentor:
            notify(db, [e.mentor], f"{e.user.display_name} 提出實作任務", f"「{it['title']}」：{note}", f"/training?e={e.id}")
    elif action in ("confirm", "reject"):
        if not (r["mentor"] or r["manager"]) or r["trainee"]:
            fail(403, "只有導師或主管可以確認實作任務")
        if it["type"] != "task" or cur["state"] != "submitted":
            fail(409, "這個任務還沒提出")
        if action == "reject":
            if not note:
                fail(422, "請填退回原因")
            rec = {**rec, "state": "rejected", "reason": note, "checked_by": user.display_name, "checked_at": now}
            notify(db, [e.user], f"實作任務被退回：{it['title']}", f"{user.display_name}：{note}", f"/training?e={e.id}")
        else:
            rec = {**rec, "state": "done", "checked_by": user.display_name, "checked_at": now, "comment": note}
            notify(db, [e.user], f"實作任務已確認：{it['title']}", note, f"/training?e={e.id}")
    elif action == "undo":
        if it["type"] == "help" and cur.get("auto"):
            fail(409, "說明文章依閱讀紀錄自動完成，不能取消")
        if it["type"] == "task" and cur["state"] == "done" and not (r["mentor"] or r["manager"]):
            fail(403, "已確認的任務只有導師或主管可以取消")
        if not (r["trainee"] or r["mentor"] or r["manager"]):
            fail(403, "沒有權限")
        rec = {"state": "todo"}
    else:
        fail(422, "不認得的動作")
    prog = copy.deepcopy(e.progress or {})
    prog.setdefault(stage_key, {})[item_key] = rec
    e.progress = prog
    audit.log(db, user, "training_task_confirm" if action in ("confirm", "reject") else "training_item_done", "training_enrollment", e.id,
              stage=stage_key, item=item_key, op=action, title=it["title"][:80])
    _notify_ready(db, e, stage_key)
    db.commit()
    db.refresh(e)
    return enrollment_out(db, e, user)


def _notify_ready(db: Session, e: TrainingEnrollment, stage_key: str) -> None:
    ev = _stage_eval(e, _stage(e, stage_key), _read_help(db, e.user_id))
    if ev["ready"] and not ev["signoff"]:
        notify(db, [e.mentor] if e.mentor else _managers(db, e), f"{e.user.display_name} 的「{ev['name']}」可以簽核",
               f"學習路徑「{e.path_name}」的這個階段項目都已完成。", f"/training?e={e.id}")


# ---------------------------------------------------------------- 小測驗


def quiz_get(db: Session, user: User, e: TrainingEnrollment, stage_key: str) -> dict:
    _can_view(db, e, user)
    s = _stage(e, stage_key)
    qs = s["quiz"]["questions"]
    if not qs:
        fail(404, "這個階段沒有測驗")
    return {"stage": s["name"], "pass_score": s["quiz"]["pass_score"], **_quiz_state(e, s),
            "questions": [{"q": q["q"], "options": q["options"]} for q in qs]}


def quiz_submit(db: Session, user: User, e: TrainingEnrollment, stage_key: str, answers: list) -> dict:
    if e.user_id != user.id:
        fail(403, "只有學員本人可以作答")
    s = _stage(e, stage_key)
    _open(e, stage_key)
    qs = s["quiz"]["questions"]
    if not qs:
        fail(404, "這個階段沒有測驗")
    if not isinstance(answers, list) or len(answers) != len(qs):
        fail(422, "每一題都要作答")
    results, right = [], 0
    for q, a in zip(qs, answers):
        ok = a == q["answer"] and not isinstance(a, bool)
        right += ok
        results.append({"correct": ok, "answer": q["answer"], "chosen": a, "explain": q.get("explain", "")})
    score = round(100 * right / len(qs))
    passed = score >= s["quiz"]["pass_score"]
    data = copy.deepcopy(e.quiz or {})
    old = data.get(stage_key, {})
    best = max(score, old.get("best") or 0)
    data[stage_key] = {"tries": old.get("tries", 0) + 1, "best": best, "last": score, "passed": best >= s["quiz"]["pass_score"],
                       "at": utcnow().isoformat()}
    e.quiz = data
    audit.log(db, user, "training_quiz", "training_enrollment", e.id, stage=stage_key, score=score, passed=passed)
    if passed:
        _notify_ready(db, e, stage_key)
    db.commit()
    return {"score": score, "passed": passed, "best": best, "pass_score": s["quiz"]["pass_score"], "results": results}


# ---------------------------------------------------------------- 簽核


def sign_stage(db: Session, user: User, e: TrainingEnrollment, stage_key: str, comment: str = "", undo: bool = False) -> dict:
    r = _can_view(db, e, user)
    if not (r["mentor"] or r["manager"]) or (r["trainee"] and not r["manager"]):
        fail(403, "只有導師或主管可以簽核階段")
    if e.status != "active":
        fail(409, "這筆訓練已結束")
    s = _stage(e, stage_key)
    signs = copy.deepcopy(e.stage_signoff or {})
    if undo:
        if stage_key not in signs:
            fail(409, "這個階段還沒簽核")
        signs.pop(stage_key)
    else:
        if stage_key in signs:
            fail(409, "這個階段已簽核")
        ev = _stage_eval(e, s, _read_help(db, e.user_id))
        if not ev["ready"]:
            fail(409, "還有未完成：" + "、".join(ev["missing"][:6]))
        signs[stage_key] = {"by": user.display_name, "by_id": user.id, "at": utcnow().isoformat(), "comment": (comment or "").strip()[:500]}
        notify(db, [e.user], f"「{s['name']}」已簽核", f"{user.display_name} 簽核了學習路徑「{e.path_name}」的這個階段。", f"/training?e={e.id}")
        if all(x["key"] in signs for x in e.path_snapshot):
            notify(db, _managers(db, e), f"{e.user.display_name} 可以結訓", f"學習路徑「{e.path_name}」各階段都已簽核。", f"/training?e={e.id}")
    e.stage_signoff = signs
    audit.log(db, user, "training_stage_sign", "training_enrollment", e.id, stage=stage_key, undo=undo or None)
    db.commit()
    db.refresh(e)
    return enrollment_out(db, e, user)


def final_sign(db: Session, user: User, e: TrainingEnrollment, comment: str = "") -> dict:
    _manager(db, user)
    if e.status != "active":
        fail(409, "這筆訓練已結束")
    left = [s["name"] for s in e.path_snapshot if s["key"] not in (e.stage_signoff or {})]
    if left:
        fail(409, "還有階段未簽核：" + "、".join(left))
    e.final_signoff = {"by": user.display_name, "by_id": user.id, "at": utcnow().isoformat(), "comment": (comment or "").strip()[:500]}
    e.status = "completed"
    notify(db, [e.user, e.mentor], f"{e.user.display_name} 已結訓：{e.path_name}", comment or "", f"/training?e={e.id}")
    audit.log(db, user, "training_final_sign", "training_enrollment", e.id, trainee=e.user.username, path=e.path_name)
    db.commit()
    db.refresh(e)
    return enrollment_out(db, e, user)


# ---------------------------------------------------------------- 清單、看板、提醒


def mine(db: Session, user: User) -> dict:
    rows = db.scalars(select(TrainingEnrollment).where(TrainingEnrollment.user_id == user.id, TrainingEnrollment.status != "cancelled")
                      .order_by(TrainingEnrollment.status, TrainingEnrollment.id.desc())).all()
    mentees = db.scalars(select(TrainingEnrollment).where(TrainingEnrollment.mentor_id == user.id, TrainingEnrollment.status == "active")
                         .order_by(TrainingEnrollment.id)).all()

    def brief(e):
        s = _summary(db, e)
        s.pop("_stages")
        return s

    return {"trainee": [enrollment_out(db, e, user) for e in rows], "mentees": [brief(e) for e in mentees],
            "is_manager": is_manager(db, user)}


def board(db: Session, user: User, status: str = "active") -> dict:
    _manager(db, user)
    q = select(TrainingEnrollment).order_by(TrainingEnrollment.id.desc())
    if status in STATUS:
        q = q.where(TrainingEnrollment.status == status)
    rows = []
    for e in db.scalars(q):
        s = _summary(db, e)
        s.pop("_stages")
        rows.append(s)
    active = [r for r in rows if r["status"] == "active"]
    return {"rows": rows, "stats": {"active": len(active), "overdue": sum(1 for r in active if r["overdue"]),
                                    "pending_confirm": sum(r["pending_confirm"] for r in active),
                                    "ready_final": sum(1 for r in active if r["stage_count"] and r["stages_signed"] == r["stage_count"])}}


def send_reminders(db: Session, now: date | None = None) -> dict:
    now = now or today()
    limit = now + timedelta(days=get_config(db)["remind_days"])
    due = overdue = 0
    for e in db.scalars(select(TrainingEnrollment).where(TrainingEnrollment.status == "active", TrainingEnrollment.due_on.is_not(None),
                                                       TrainingEnrollment.due_on <= limit)):
        if e.reminded_on == now:
            continue
        s = _summary(db, e)
        late = (now - e.due_on).days
        if late > 0:
            overdue += 1
            title = f"新人訓練逾期 {late} 天：{e.path_name}"
        else:
            due += 1
            title = f"新人訓練{'今天' if late == 0 else f'{-late} 天後'}到期：{e.path_name}"
        body = f"{e.user.display_name} 目前完成 {s['percent']}%，已簽核 {s['stages_signed']}／{s['stage_count']} 階段。"
        notify(db, [e.user, e.mentor], title, body, f"/training?e={e.id}")
        e.reminded_on = now
    db.flush()
    return {"training_due": due, "training_overdue": overdue}


def todo_count(db: Session, user: User) -> dict:
    """首頁待辦：自己的訓練未完成項目、導師待確認任務與待簽核階段。"""
    mine_rows = db.scalars(select(TrainingEnrollment).where(TrainingEnrollment.user_id == user.id, TrainingEnrollment.status == "active")).all()
    mentees = db.scalars(select(TrainingEnrollment).where(TrainingEnrollment.mentor_id == user.id, TrainingEnrollment.status == "active")).all()
    left = 0
    for e in mine_rows:
        s = _summary(db, e)
        left += sum(st["total"] - st["done"] for st in s["_stages"] if not st["signoff"])
    confirm = sign = 0
    for e in mentees:
        s = _summary(db, e)
        confirm += s["pending_confirm"]
        sign += s["ready_to_sign"]
    return {"training_left": left, "training_confirm": confirm, "training_sign": sign}


# ---------------------------------------------------------------- 匯出


def export(db: Session, user: User, e: TrainingEnrollment) -> bytes:
    _can_view(db, e, user)
    from openpyxl import Workbook

    from app.services.design_reviews import _style

    s = _summary(db, e)
    stages = s.pop("_stages")
    wb = Workbook()
    ws = wb.active
    ws.title = "訓練紀錄"
    ws.append(["項目", "內容"])
    fs = e.final_signoff or {}
    for k, v in (("學員", e.user.display_name), ("學習路徑", e.path_name), ("導師", e.mentor.display_name if e.mentor else ""),
                 ("開始日", e.start_on.isoformat()), ("到期日", e.due_on.isoformat() if e.due_on else ""), ("狀態", STATUS[e.status]),
                 ("完成率", f"{s['percent']}%"), ("結訓簽核", f"{fs.get('by', '')} {fs.get('at', '')[:16].replace('T', ' ')}".strip()),
                 ("結訓意見", fs.get("comment", ""))):
        ws.append([k, v])
    _style(ws, [14, 60])
    ws2 = wb.create_sheet("項目")
    ws2.append(["階段", "類型", "項目", "必修", "狀態", "完成時間", "說明", "導師確認"])
    for st in stages:
        for it in st["items"]:
            ws2.append([st["name"], it["type_label"], it["title"], "是" if it["required"] else "", ITEM_STATE.get(it["state"], it["state"]),
                        (it.get("at") or "")[:16].replace("T", " ") if not it.get("auto") else "依閱讀紀錄", it.get("memo", ""),
                        it.get("checked_by", "")])
    _style(ws2, [16, 12, 50, 6, 12, 18, 40, 12])
    ws3 = wb.create_sheet("測驗與簽核")
    ws3.append(["階段", "題數", "及格分數", "作答次數", "最高分", "及格", "階段簽核", "簽核時間", "意見"])
    for st in stages:
        q, sg = st["quiz"], st["signoff"] or {}
        ws3.append([st["name"], q["count"], q["pass_score"] if q["count"] else "", q["tries"], q["best"] if q["best"] is not None else "",
                    "是" if q["passed"] and q["count"] else "", sg.get("by", ""), (sg.get("at") or "")[:16].replace("T", " "), sg.get("comment", "")])
    _style(ws3, [16, 8, 10, 10, 8, 6, 12, 18, 40])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

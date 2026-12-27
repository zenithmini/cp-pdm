"""P91 設計審查 AI 助理：會前審查重點（prep）、會後決議與待辦（minutes）、閘門過關檢查（gate）。

結果存成草稿（dr_ai_reviews），人工勾選後才套用：
- prep → design_reviews.ai_prep（審查重點、提問清單，會中可勾「已提問」）
- minutes → 結論、會議紀錄附加「決議」段落、用 design_reviews.add_action 建立待辦（沿用指派通知）
- gate → project_gates.ai_check（缺漏項目與建議附帶條件，核准人簽核時參考；AI 不會簽核）
出處只能引用提供的記錄編號 [n]；負責人只能選 U 編號（與會人）、文件只能選 D 編號（審查文件）。
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    CalcRun,
    DesignReview,
    Document,
    DrAiReview,
    Fmea,
    FmeaRow,
    Project,
    Requirement,
    Role,
    User,
    utcnow,
)
from app.services import audit
from app.services.ai import policy
from app.services.ai.ecr_ai import _doc_line, _items, _ref_meta, _refs, _s
from app.services.ai.providers import AiError, ManualPrompt
from app.services.ai.run import obj, run
from app.services.versioning import VersioningError

MAX_SOURCES = 30
KINDS = ("prep", "minutes", "gate")
TASK = {"prep": "dr_prep", "minutes": "dr_minutes", "gate": "gate_check"}
TOPICS = {"spec": "功能與規格", "strength": "強度與計算", "accuracy": "精度與剛性", "thermal": "潤滑與熱", "manufacture": "製造與組裝",
          "quality": "品質與檢驗", "cost": "成本", "other": "其他"}
CONCLUSIONS = {"pass": "通過", "conditional": "有條件通過", "fail": "不通過"}
LEVELS = {"ready": "可以過關", "conditional": "建議有條件通過", "not_ready": "尚未準備好"}
SEVERITY = ("normal", "important")

ROLE = ("你是滾齒凸輪轉台（四軸、五軸）與搖擺頭等精密機構的設計審查助理，使用繁體中文與台灣用語。"
        "只根據提供的內容回答，不要編造數值、圖號或記錄裡沒有的事；出處只能填提供的記錄編號 [1]、[2]…。")
SYSTEM = {
    "prep": ROLE + (
        "使用者會提供一場設計審查會議（DR）的審查文件、專案需求、計算結果、DFMEA 與過去相關記錄。請整理會前審查重點："
        "summary：200 字內說明這次審查最該注意什麼；"
        "focus：審查重點（最多 10 項），topic 只能是 spec、strength、accuracy、thermal、manufacture、quality、cost、other，"
        "text 說明要看什麼、為什麼，refs 填依據；"
        "questions：會議上要問設計者的問題（最多 15 題），要具體，例如「凸輪接觸應力的安全係數取多少、依據為何？」，refs 填依據。"),
    "minutes": ROLE + (
        "使用者會提供一場設計審查會議的會議紀錄、與會人（U1、U2…）與審查文件（D1、D2…）。請整理會後決議與待辦："
        "conclusion 只能是 pass、conditional、fail；decision：300 字內的決議摘要；"
        "actions：會議紀錄中提到要做的事（最多 15 項），title 簡短、detail 補充說明，owner 只能填與會人編號（例如 U2，不確定就留空），"
        "due_days 是幾天內完成（1～180，紀錄沒提就填 14），severity 只能是 normal 或 important，doc 只能填審查文件編號（例如 D1，沒有就留空）。"
        "不要加入會議紀錄沒有提到的待辦。"),
    "gate": ROLE + (
        "使用者會提供專案一個設計階段閘門的自動檢查結果、人工確認項目、附帶條件與相關記錄。請判斷是否可以過關："
        "level 只能是 ready、conditional、not_ready；summary：200 字內說明判斷理由；"
        "gaps：還沒完成或有風險的項目（最多 12 項），text 要具體，refs 填依據；"
        "conditions：如果建議有條件通過，列出附帶條件（最多 8 條，例如「DR2 待辦 DR-00003-2 於試作前結案」）；可以過關時留空陣列。"
        "最後的簽核由核准人決定。"),
}
REFS = {"type": "array", "items": {"type": "integer"}, "description": "引用的記錄編號"}
SCHEMA = {
    "prep": obj({
        "summary": {"type": "string", "description": "審查摘要"},
        "focus": {"type": "array", "items": obj({"topic": {"type": "string", "enum": list(TOPICS), "description": "面向"},
                                                 "text": {"type": "string", "description": "審查重點"}, "refs": REFS})},
        "questions": {"type": "array", "items": obj({"text": {"type": "string", "description": "提問"}, "refs": REFS})},
    }),
    "minutes": obj({
        "conclusion": {"type": "string", "enum": list(CONCLUSIONS), "description": "結論"},
        "decision": {"type": "string", "description": "決議摘要"},
        "actions": {"type": "array", "items": obj({
            "title": {"type": "string", "description": "待辦"},
            "detail": {"type": "string", "description": "說明"},
            "owner": {"type": "string", "description": "負責人編號，例如 U1"},
            "due_days": {"type": "integer", "description": "幾天內完成"},
            "severity": {"type": "string", "enum": list(SEVERITY), "description": "嚴重度"},
            "doc": {"type": "string", "description": "文件編號，例如 D1"},
        })},
    }),
    "gate": obj({
        "level": {"type": "string", "enum": list(LEVELS), "description": "判斷"},
        "summary": {"type": "string", "description": "判斷理由"},
        "gaps": {"type": "array", "items": obj({"text": {"type": "string", "description": "缺漏或風險"}, "refs": REFS})},
        "conditions": {"type": "array", "items": {"type": "string"}, "description": "建議附帶條件"},
    }),
}


def fail(status: int, message: str):
    raise VersioningError(status, message)


def _engineer(user: User) -> None:
    if user.role not in (Role.admin, Role.engineer):
        fail(403, "只有工程師與管理員可以使用設計審查 AI 助理")


def _manage(r: DesignReview, user: User) -> None:
    from app.services.design_reviews import can_manage

    if not can_manage(r, user):
        fail(403, "只有主持人、建立人或管理員可以套用")
    if r.status == "closed":
        fail(409, "會議已結案，請先重新開啟")


# ---------------------------------------------------------------- 輸入組成


def _requirements(db: Session, project_id: int | None) -> list[str]:
    if not project_id:
        return []
    rows = db.scalars(select(Requirement).where(Requirement.project_id == project_id, Requirement.status != "cancelled")
                      .order_by(Requirement.priority != "must", Requirement.id).limit(25)).all()
    out = []
    for q in rows:
        rng = " ".join(x for x in (f"目標 {q.target:g}" if q.target is not None else "", f"下限 {q.lower:g}" if q.lower is not None else "",
                                   f"上限 {q.upper:g}" if q.upper is not None else "") if x)
        out.append(f"－{q.code or q.number} {q.title}（{'必要' if q.priority == 'must' else q.priority}）{rng} {q.unit}".rstrip())
    return out


def _calc_lines(db: Session, doc_ids: list[int]) -> list[str]:
    from app.services.mech_calc import TOOLS

    if not doc_ids:
        return []
    out = []
    for r in db.scalars(select(CalcRun).where(CalcRun.document_id.in_(doc_ids)).order_by(CalcRun.ok, CalcRun.id.desc()).limit(15)):
        ng = [c.get("name", "") for c in r.checks or [] if isinstance(c, dict) and not c.get("ok")]
        tool = TOOLS.get(r.tool, {}).get("label", r.tool)
        out.append(f"－計算 {r.number} {tool}：" + ("通過" if r.ok else f"不通過（{'、'.join(ng[:6])}）"))
    return out


def _fmea_lines(db: Session, doc_ids: list[int]) -> list[str]:
    if not doc_ids:
        return []
    rows = db.execute(select(Fmea.number, FmeaRow).join(Fmea, FmeaRow.fmea_id == Fmea.id)
                      .where(Fmea.document_id.in_(doc_ids), FmeaRow.ap == "H").order_by(FmeaRow.id).limit(15)).all()
    return [f"－DFMEA {n} AP=H：{x.item} {x.failure_mode}（S{x.severity or '-'}/O{x.occurrence or '-'}/D{x.detection or '-'}）"
            f"對策：{x.action or '未填'}（{x.action_status or '未開始'}）" for n, x in rows]


def _docs_of(r: DesignReview) -> list[Document]:
    return [x.document for x in r.documents]


def _users_of(r: DesignReview) -> list[dict]:
    seen, out = set(), []
    for u in [r.chair, *r.attendees]:
        if u is not None and u.id not in seen:
            seen.add(u.id)
            out.append({"u": f"U{len(out) + 1}", "id": u.id, "name": u.display_name})
    return out


def _dr_head(r: DesignReview) -> list[str]:
    from app.services.design_reviews import STAGES

    head = [f"設計審查 {r.number} {r.title}", f"階段：{STAGES.get(r.stage, r.stage)}"]
    if r.project:
        head.append(f"專案：{r.project.code} {r.project.name}")
    return head


def _prep_parts(db: Session, r: DesignReview) -> tuple[list[dict], list, dict]:
    docs = _docs_of(r)
    if not docs:
        fail(422, "請先在會議加入審查文件，再執行 AI 審查重點")
    ids = [d.id for d in docs]
    lines = _dr_head(r) + ["審查文件："] + [_doc_line(d) for d in docs]
    for title, rows in (("專案需求：", _requirements(db, r.project_id)), ("計算結果：", _calc_lines(db, ids)),
                        ("DFMEA 高優先項目：", _fmea_lines(db, ids))):
        if rows:
            lines += ["", title, *rows]
    from app.services.ai.related import collect

    hits = collect(db, ids, ids, limit=MAX_SOURCES)
    return [{"kind": "text", "text": "\n".join(lines)}], hits, {}


def _minutes_parts(db: Session, r: DesignReview) -> tuple[list[dict], list, dict]:
    if not (r.minutes or "").strip():
        fail(422, "請先填寫會議紀錄，再讓 AI 整理決議與待辦")
    users = _users_of(r)
    docs = [{"d": f"D{i + 1}", "id": d.id, "number": d.full_number, "title": d.title} for i, d in enumerate(_docs_of(r))]
    lines = _dr_head(r) + ["", "與會人："] + [f"{u['u']} {u['name']}" for u in users]
    if r.external_attendees:
        lines.append(f"外部與會者（不能指派）：{r.external_attendees}")
    lines += ["", "審查文件："] + ([f"{d['d']} {d['number']} {d['title']}" for d in docs] or ["（無）"])
    if r.ai_prep:
        lines += ["", "會前審查重點："] + [f"－{q['text']}{'（已提問）' if q.get('asked') else ''}" for q in r.ai_prep.get("questions") or []]
    lines += ["", "會議紀錄：", r.minutes.strip()[:12000]]
    return [{"kind": "text", "text": "\n".join(lines)}], [], {"users": users, "docs": docs}


def _gate_context(db: Session, p: Project, key: str):
    from app.services import gates

    t = gates.template_of(db, p)
    _, stage = gates._stage(t, key)
    g = gates.gate_row(db, p, key)
    cx = gates._Ctx(db, p)
    return stage, g, gates.stage_eval(db, p, stage, g, cx), cx


def _gate_parts(db: Session, p: Project, key: str) -> tuple[list[dict], list, dict]:
    from app.services import gates
    from app.services.design_reviews import STAGES
    from app.services.design_reviews import STATUS as DR_STATUS

    stage, g, ev, cx = _gate_context(db, p, key)
    lines = [f"專案 {p.code} {p.name}", f"閘門：{stage['name']}（目前燈號：{ev['light_label']}，狀態：{gates.STATUS[g.status if g else 'open']}）",
             "", "自動檢查："]
    for c in ev["checks"]:
        lines.append(f"－{c['label']}（{'必要' if c['required'] else '選擇性'}）：{c['status_label']}，{c['detail']}")
        lines += [f"　・{x['label']} {x.get('note', '')}".rstrip() for x in c.get("items", [])[:8]]
    if ev["manual"]:
        lines += ["", "人工確認項目："] + [f"－{m['text']}：{'已確認' if m['done'] else '未確認'}" for m in ev["manual"]]
    conds = gates._conditions_out(db, g)
    if conds:
        lines += ["", "既有附帶條件："] + [f"－{c['text']}：{'已完成' if c['done'] else '未完成'}" for c in conds]
    if stage.get("dr_stage"):
        drs = [r for r in cx.reviews() if r.stage == stage["dr_stage"]]
        name = STAGES.get(stage["dr_stage"], "")
        if drs:
            lines += ["", f"{name} 會議："]
            for r in drs:
                n_open = sum(1 for a in r.actions if a.status == "open")
                lines.append(f"－{r.number} {r.title}：{DR_STATUS.get(r.status, r.status)}，結論 {CONCLUSIONS.get(r.conclusion, '未填')}，"
                             f"未結待辦 {n_open} 項")
        else:
            lines += ["", f"{name}：尚未開會"]
    ids = [d.id for d in (cx.stage_docs(stage) or cx.docs())][:200]  # 交付清單沒有這階段的文件時用專案全部文件
    from app.services.ai.related import collect

    hits = collect(db, ids, ids, limit=MAX_SOURCES) if ids else []
    return [{"kind": "text", "text": "\n".join(lines)}], hits, {}


def build_parts(db: Session, kind: str, target) -> tuple[list[dict], list[dict], dict]:
    from app.services.ai.related import source_meta, source_parts

    if kind == "prep":
        parts, hits, cands = _prep_parts(db, target)
    elif kind == "minutes":
        parts, hits, cands = _minutes_parts(db, target)
    else:
        p, key = target
        parts, hits, cands = _gate_parts(db, p, key)
    sources = source_meta(hits)
    parts += source_parts(sources, hits)
    if kind != "minutes" and not hits:
        parts.append({"kind": "text", "text": "（沒有相關的過去記錄，refs 請留空）"})
    parts.append({"kind": "text", "text": "請依上述內容以 JSON 回覆。"})
    return parts, sources, cands


# ---------------------------------------------------------------- 回應檢查


def clean(kind: str, data, n: int, cands: dict | None = None) -> dict:
    d = data if isinstance(data, dict) else {}
    if kind == "prep":
        focus = [{"topic": x.get("topic") if x.get("topic") in TOPICS else "other", "text": t, "refs": _refs(x.get("refs"), n)}
                 for x in _items(d, "focus") if (t := _s(x.get("text"), 500))]
        qs, seen = [], set()
        for x in _items(d, "questions"):
            t = _s(x.get("text"), 300)
            if t and t not in seen:
                seen.add(t)
                qs.append({"text": t, "refs": _refs(x.get("refs"), n)})
        return {"summary": _s(d.get("summary"), 1000), "focus": focus[:10], "questions": qs[:15]}
    if kind == "minutes":
        users = {u["u"]: u for u in (cands or {}).get("users", [])}
        docs = {x["d"]: x for x in (cands or {}).get("docs", [])}
        acts = []
        for x in _items(d, "actions"):
            title = _s(x.get("title"), 255)
            if not title:
                continue
            try:
                days = int(x.get("due_days"))
            except (TypeError, ValueError):
                days = 14
            owner = _s(x.get("owner"), 8).upper()
            doc = _s(x.get("doc"), 8).upper()
            acts.append({"title": title, "detail": _s(x.get("detail"), 1000), "owner": owner if owner in users else "",
                         "due_days": days if 1 <= days <= 180 else 14,
                         "severity": x.get("severity") if x.get("severity") in SEVERITY else "normal", "doc": doc if doc in docs else ""})
        return {"conclusion": d.get("conclusion") if d.get("conclusion") in CONCLUSIONS else "",
                "decision": _s(d.get("decision"), 1500), "actions": acts[:15]}
    gaps = [{"text": t, "refs": _refs(x.get("refs"), n)} for x in _items(d, "gaps") if (t := _s(x.get("text"), 400))]
    conds = []
    for x in d.get("conditions") if isinstance(d.get("conditions"), list) else []:
        t = _s(x, 300)
        if t and t not in conds:
            conds.append(t)
    return {"level": d.get("level") if d.get("level") in LEVELS else "not_ready", "summary": _s(d.get("summary"), 1000),
            "gaps": gaps[:12], "conditions": conds[:8]}


# ---------------------------------------------------------------- 草稿


def _iso(t) -> str | None:
    return t.isoformat() if t else None


def review_out(r: DrAiReview | None) -> dict | None:
    if r is None:
        return None
    return {"id": r.id, "kind": r.kind, "target_type": r.target_type, "target_id": r.target_id, "gate_key": r.gate_key,
            "status": r.status, "data": r.data, "sources": r.sources, "candidates": r.candidates, "provider": r.provider, "model": r.model,
            "applied": r.applied, "created_by": r.created_by.display_name if r.created_by else "", "created_at": _iso(r.created_at),
            "decided_by": r.decided_by.display_name if r.decided_by else "", "decided_at": _iso(r.decided_at)}


def _key(kind: str, target) -> tuple[str, int, str]:
    if kind == "gate":
        p, key = target
        return "gate", p.id, key
    return "dr", target.id, ""


def _drafts(db: Session, kind: str, target):
    tt, tid, gk = _key(kind, target)
    return select(DrAiReview).where(DrAiReview.target_type == tt, DrAiReview.target_id == tid, DrAiReview.gate_key == gk,
                                    DrAiReview.kind == kind)


def _save(db: Session, user: User, kind: str, target, data: dict, sources: list, cands: dict, provider: str, model: str,
          manual: bool) -> DrAiReview:
    for old in db.scalars(_drafts(db, kind, target).where(DrAiReview.status == "draft")):
        old.status, old.decided_by_id, old.decided_at = "dismissed", user.id, utcnow()
    tt, tid, gk = _key(kind, target)
    r = DrAiReview(target_type=tt, target_id=tid, gate_key=gk, kind=kind, data=data, sources=sources, candidates=cands,
                   provider=provider, model=model, status="draft", created_by_id=user.id)
    db.add(r)
    db.flush()
    audit.log(db, user, "dr_ai_review", "design_review" if tt == "dr" else "project", tid, kind=kind, gate=gk or None, review=r.id,
              sources=len(sources), manual=manual)
    db.commit()
    db.refresh(r)
    return r


def _check_target(kind: str, target) -> None:
    if kind not in KINDS:
        fail(404, "不認得的分析種類")
    if kind in ("prep", "minutes") and target.status == "closed":
        fail(409, "會議已結案，請先重新開啟")


def review(db: Session, user: User, kind: str, target) -> dict:
    _engineer(user)
    _check_target(kind, target)
    parts, sources, cands = build_parts(db, kind, target)
    try:
        result = run(db, user, "dr", SYSTEM[kind], parts, schema=SCHEMA[kind], max_tokens=5000, data=policy.FEATURE_DATA["dr"])
    except ManualPrompt as m:
        from app.services.ai.qa import manual_payload

        tt, tid, gk = _key(kind, target)
        tgt = {"type": tt, "id": tid, **({"key": gk} if gk else {}), "kind": kind}
        return {"review": None, "manual": manual_payload(m, TASK[kind], target=tgt)}
    except AiError:
        db.commit()
        raise
    r = _save(db, user, kind, target, clean(kind, result.data, len(sources), cands), sources, cands, result.provider, result.model, False)
    return {"review": review_out(r), "manual": None}


def from_manual(db: Session, user: User, kind: str, target, data: dict) -> dict:
    _engineer(user)
    _check_target(kind, target)
    _, sources, cands = build_parts(db, kind, target)
    r = _save(db, user, kind, target, clean(kind, data, len(sources), cands), sources, cands, "manual", "", True)
    return {"review": review_out(r), "manual": None}


def current(db: Session, kind: str, target) -> dict:
    rows = list(db.scalars(_drafts(db, kind, target).order_by(DrAiReview.id.desc()).limit(6)))
    draft = next((r for r in rows if r.status == "draft"), None)
    return {"draft": review_out(draft), "history": [review_out(r) for r in rows if r.status != "draft"][:5]}


def get_review(db: Session, rid: int) -> DrAiReview:
    r = db.get(DrAiReview, rid)
    if r is None:
        fail(404, "找不到 AI 草稿")
    return r


def _pick(take_list, items: list, label: str) -> list[tuple[int, dict]]:
    out = []
    for t in take_list or []:
        i = t.get("i") if isinstance(t, dict) else t
        if isinstance(i, bool) or not isinstance(i, int) or not 0 <= i < len(items):
            fail(422, f"勾選的{label}不正確")
        out.append((i, t if isinstance(t, dict) else {}))
    return out


def _text(take, default: str) -> str:
    return (take if isinstance(take, str) else default if take else "").strip()


def _target_of(db: Session, r: DrAiReview):
    from app.services import design_reviews, gates

    if r.target_type == "dr":
        return design_reviews.load(db, r.target_id)
    return gates.load_project(db, r.target_id), r.gate_key


def apply(db: Session, user: User, r: DrAiReview, take: dict) -> dict:
    """take：prep {summary, focus:[{i,text}], questions:[{i,text}]}；minutes {conclusion, decision, actions:[{i, title, owner_id,
    due_date, severity, document_id}]}；gate {summary, gaps:[i], conditions:[{i,text}]}。"""
    _engineer(user)
    if r.status != "draft":
        fail(409, "這份 AI 草稿已處理過")
    data, done = r.data or {}, {}
    stamp = {"by": user.display_name, "at": utcnow().isoformat(), "review_id": r.id}
    if r.kind == "prep":
        dr = _target_of(db, r)
        _manage(dr, user)
        picked = _pick(take.get("focus"), data.get("focus") or [], "審查重點")
        focus = [{"topic": data["focus"][i]["topic"], "text": _s(t.get("text") or data["focus"][i]["text"], 500),
                  "refs": _ref_meta(r.sources, data["focus"][i].get("refs") or [])} for i, t in picked]
        qs = [{"text": _s(t.get("text") or data["questions"][i]["text"], 300), "refs": _ref_meta(r.sources, data["questions"][i].get("refs") or []),
               "asked": False} for i, t in _pick(take.get("questions"), data.get("questions") or [], "提問")]
        dr.ai_prep = {"text": _text(take.get("summary"), data.get("summary", ""))[:2000], "focus": focus, "questions": qs, **stamp}
        done = {"summary": bool(take.get("summary")), "focus": len(focus), "questions": len(qs)}
        target_type, tid = "design_review", dr.id
    elif r.kind == "minutes":
        from app.services import design_reviews

        dr = _target_of(db, r)
        _manage(dr, user)
        acts = _pick(take.get("actions"), data.get("actions") or [], "待辦")
        users = {u["u"]: u["id"] for u in (r.candidates or {}).get("users", [])}
        docs = {x["d"]: x["id"] for x in (r.candidates or {}).get("docs", [])}
        if take.get("conclusion") and data.get("conclusion"):
            dr.conclusion = data["conclusion"]
            done["conclusion"] = data["conclusion"]
        dec = _text(take.get("decision"), data.get("decision", ""))
        if dec:
            dr.minutes = (dr.minutes or "").rstrip() + f"\n\n【決議】\n{dec}"
            done["decision"] = True
        created = []
        for i, t in acts:
            a = data["actions"][i]
            due = t.get("due_date") or (design_reviews.today() + timedelta(days=a["due_days"])).isoformat()
            try:
                due_d = date.fromisoformat(str(due)[:10])
            except ValueError:
                fail(422, "期限格式不正確")
            x = design_reviews.add_action(db, dr, user, {
                "title": _s(t.get("title") or a["title"], 255), "detail": a.get("detail", ""),
                "owner_id": t["owner_id"] if "owner_id" in t else users.get(a.get("owner")),
                "due_date": due_d, "severity": t.get("severity") if t.get("severity") in SEVERITY else a["severity"],
                "document_id": t["document_id"] if "document_id" in t else docs.get(a.get("doc"))})
            created.append(f"{dr.number}-{x.seq}")
        done["actions"] = created
        target_type, tid = "design_review", dr.id
    else:
        from app.services import gates

        p, key = _target_of(db, r)
        if user.role not in (Role.admin, Role.engineer) and not gates.can_decide(db, p, user):
            fail(403, "沒有權限")
        g = gates.gate_row(db, p, key, create=True)
        if g.status in gates.PASSED:
            fail(409, f"閘門已{gates.STATUS[g.status]}，要修改請先重開")
        gaps = [{"text": data["gaps"][i]["text"], "refs": _ref_meta(r.sources, data["gaps"][i].get("refs") or [])}
                for i, _ in _pick(take.get("gaps"), data.get("gaps") or [], "缺漏項目")]
        conds = [_s(t.get("text") or data["conditions"][i], 300) for i, t in _pick(take.get("conditions"), data.get("conditions") or [], "附帶條件")]
        g.ai_check = {"level": data.get("level", "not_ready"), "text": _text(take.get("summary"), data.get("summary", ""))[:2000],
                      "gaps": gaps, "conditions": [c for c in conds if c], **stamp}
        done = {"summary": bool(take.get("summary")), "gaps": len(gaps), "conditions": len(conds)}
        target_type, tid = "project", p.id
    r.status, r.applied, r.decided_by_id, r.decided_at = "applied", done, user.id, utcnow()
    audit.log(db, user, "dr_ai_apply", target_type, tid, kind=r.kind, gate=r.gate_key or None, review=r.id, **done)
    db.commit()
    db.refresh(r)
    return {"review": review_out(r), "applied": done}


def dismiss(db: Session, user: User, r: DrAiReview) -> dict:
    _engineer(user)
    if r.status != "draft":
        fail(409, "這份 AI 草稿已處理過")
    r.status, r.decided_by_id, r.decided_at = "dismissed", user.id, utcnow()
    audit.log(db, user, "dr_ai_dismiss", "design_review" if r.target_type == "dr" else "project", r.target_id, kind=r.kind, review=r.id)
    db.commit()
    db.refresh(r)
    return review_out(r)


def mark_question(db: Session, user: User, dr: DesignReview, i: int, asked: bool) -> dict:
    _engineer(user)
    prep = dict(dr.ai_prep or {})
    qs = [dict(q) for q in prep.get("questions") or []]
    if not 0 <= i < len(qs):
        fail(404, "找不到這個提問")
    qs[i]["asked"] = bool(asked)
    prep["questions"] = qs
    dr.ai_prep = prep
    audit.log(db, user, "dr_ai_asked", "design_review", dr.id, number=dr.number, question=qs[i]["text"][:80], asked=bool(asked))
    db.commit()
    return prep

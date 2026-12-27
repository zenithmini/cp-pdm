"""P92 訓練測驗 AI 草擬：依學習路徑某階段的項目內容草擬四選一題目，存成草稿，主管勾選後才加入題庫。"""

from __future__ import annotations

import copy

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import CamCase, Document, HelpArticle, Lesson, TrainingPath, TrainingQuizDraft, User, utcnow
from app.services import audit
from app.services.ai import policy
from app.services.ai.ecr_ai import _items, _refs, _s
from app.services.ai.providers import AiError, ManualPrompt
from app.services.ai.run import obj, run
from app.services.training import MAX_QUESTIONS, TYPES, _manager, fail, get_path

MAX_DRAFT = 8
SYSTEM = (
    "你是滾齒凸輪轉台（四軸、五軸）與搖擺頭機構設計單位的新人訓練講師，使用繁體中文與台灣用語。"
    "使用者會提供一個訓練階段要讀的資料（說明文章、設計經驗、凸輪案例、文件、實作任務），編號 [1]、[2]…。"
    "請出最多 8 題四選一的小測驗，確認新人真的讀懂：題目要具體、只根據提供的內容，不要考資料裡沒有的數值或規定；"
    "options 剛好 4 個，只有一個正確，answer 是正確選項的位置（0～3）；explain 用一兩句說明為什麼；refs 填依據的資料編號。"
)
SCHEMA = obj({"questions": {"type": "array", "items": obj({
    "q": {"type": "string", "description": "題目"},
    "options": {"type": "array", "items": {"type": "string"}, "description": "四個選項"},
    "answer": {"type": "integer", "description": "正確選項位置 0～3"},
    "explain": {"type": "string", "description": "解說"},
    "refs": {"type": "array", "items": {"type": "integer"}, "description": "依據的資料編號"},
})}})


def _stage(p: TrainingPath, key: str) -> dict:
    s = next((x for x in p.stages or [] if x["key"] == key), None)
    if s is None:
        fail(404, "找不到這個階段")
    return s


def build_parts(db: Session, p: TrainingPath, stage: dict) -> tuple[list[dict], list[dict]]:
    sources, texts = [], []
    for it in stage["items"]:
        t, ref = it["type"], it.get("ref_id")
        body, link = "", ""
        if t == "help" and (a := db.get(HelpArticle, ref)):
            body, link = a.body, f"/help?a={a.slug}"
        elif t == "lesson" and (x := db.get(Lesson, ref)):
            body, link = f"問題：{x.problem}\n原因：{x.cause}\n建議：{x.recommendation}", f"/lessons?q={x.number}"
        elif t == "cam" and (x := db.get(CamCase, ref)):
            body = f"類型：{x.cam_type}，曲線：{x.curve}，材質：{x.cam_material} {x.cam_hardness}，結果：{x.verdict}\n{x.summary}"
            link = f"/cam-cases/{x.id}"
        elif t == "document" and (x := db.get(Document, ref)):
            body, link = f"文件 {x.full_number} {x.title}（只有標題，請只出認識這份文件用途的題目）", f"/documents/{x.id}"
        elif t == "task":
            body = f"實作任務：{it['title']}"
        n = len(sources) + 1
        sources.append({"n": n, "type": t, "type_label": TYPES[t], "id": ref, "number": "", "title": it["title"], "link": link})
        texts.append(f"[{n}] {TYPES[t]}：{it['title']}\n{(body or '').strip()[:3000]}")
    if not sources:
        fail(422, "這個階段沒有項目，無法出題")
    head = f"學習路徑「{p.name}」，階段「{stage['name']}」，現有題目 {len(stage['quiz']['questions'])} 題（不要重複）：\n" + "\n".join(
        f"－{q['q']}" for q in stage["quiz"]["questions"])
    return [{"kind": "text", "text": head}, {"kind": "text", "text": "\n\n".join(texts)},
            {"kind": "text", "text": "請依上述內容以 JSON 回覆。"}], sources


def clean(data, n: int) -> dict:
    d = data if isinstance(data, dict) else {}
    out, seen = [], set()
    for x in _items(d, "questions"):
        q = _s(x.get("q"), 300)
        opts = x.get("options") if isinstance(x.get("options"), list) else []
        opts = [_s(o, 200) for o in opts]
        ans = x.get("answer")
        if not q or q in seen or len(opts) != 4 or any(not o for o in opts) or len(set(opts)) != 4:
            continue
        if isinstance(ans, bool) or not isinstance(ans, int) or not 0 <= ans <= 3:
            continue
        seen.add(q)
        out.append({"q": q, "options": opts, "answer": ans, "explain": _s(x.get("explain"), 500), "refs": _refs(x.get("refs"), n)})
    return {"questions": out[:MAX_DRAFT]}


def draft_out(r: TrainingQuizDraft | None) -> dict | None:
    if r is None:
        return None
    return {"id": r.id, "path_id": r.path_id, "stage_key": r.stage_key, "status": r.status, "data": r.data, "sources": r.sources,
            "provider": r.provider, "model": r.model, "applied": r.applied,
            "created_by": r.created_by.display_name if r.created_by else "", "created_at": r.created_at.isoformat() if r.created_at else None}


def _save(db: Session, user: User, p: TrainingPath, key: str, data: dict, sources: list, provider: str, model: str) -> TrainingQuizDraft:
    for old in db.scalars(select(TrainingQuizDraft).where(TrainingQuizDraft.path_id == p.id, TrainingQuizDraft.stage_key == key,
                                                          TrainingQuizDraft.status == "draft")):
        old.status = "dismissed"
    r = TrainingQuizDraft(path_id=p.id, stage_key=key, data=data, sources=sources, provider=provider, model=model, created_by_id=user.id)
    db.add(r)
    db.flush()
    audit.log(db, user, "training_ai_quiz", "training_path", p.id, stage=key, draft=r.id, questions=len(data["questions"]),
              manual=provider == "manual")
    db.commit()
    db.refresh(r)
    return r


def generate(db: Session, user: User, p: TrainingPath, key: str) -> dict:
    _manager(db, user)
    stage = _stage(p, key)
    parts, sources = build_parts(db, p, stage)
    try:
        result = run(db, user, "training", SYSTEM, parts, schema=SCHEMA, max_tokens=4000,
                     data={policy.TRAINING.get(s["type"], "project") for s in sources})
    except ManualPrompt as m:
        from app.services.ai.qa import manual_payload

        return {"draft": None, "manual": manual_payload(m, "training_quiz", target={"type": "training_path", "id": p.id, "key": key})}
    except AiError:
        db.commit()
        raise
    r = _save(db, user, p, key, clean(result.data, len(sources)), sources, result.provider, result.model)
    return {"draft": draft_out(r), "manual": None}


def from_manual(db: Session, user: User, p: TrainingPath, key: str, data: dict) -> dict:
    _manager(db, user)
    _, sources = build_parts(db, p, _stage(p, key))
    r = _save(db, user, p, key, clean(data, len(sources)), sources, "manual", "")
    return {"draft": draft_out(r), "manual": None}


def current(db: Session, user: User, p: TrainingPath, key: str) -> dict:
    _manager(db, user)
    r = db.scalar(select(TrainingQuizDraft).where(TrainingQuizDraft.path_id == p.id, TrainingQuizDraft.stage_key == key,
                                                  TrainingQuizDraft.status == "draft").order_by(TrainingQuizDraft.id.desc()))
    return {"draft": draft_out(r)}


def get_draft(db: Session, did: int) -> TrainingQuizDraft:
    r = db.get(TrainingQuizDraft, did)
    if r is None:
        fail(404, "找不到 AI 草稿")
    return r


def apply(db: Session, user: User, r: TrainingQuizDraft, take: list) -> dict:
    """take：[{i, q?, options?, answer?, explain?}]，勾選的題目（可先修改）加到路徑該階段的題庫最後。"""
    _manager(db, user)
    if r.status != "draft":
        fail(409, "這份 AI 草稿已處理過")
    p = get_path(db, r.path_id)
    stages = copy.deepcopy(p.stages)
    stage = next((x for x in stages if x["key"] == r.stage_key), None)
    if stage is None:
        fail(409, "路徑已沒有這個階段")
    qs = r.data.get("questions") or []
    picked = []
    for t in take if isinstance(take, list) else []:
        i = t.get("i") if isinstance(t, dict) else t
        if isinstance(i, bool) or not isinstance(i, int) or not 0 <= i < len(qs):
            fail(422, "勾選的題目不正確")
        q = {**qs[i], **{k: t[k] for k in ("q", "options", "answer", "explain") if isinstance(t, dict) and k in t}}
        q.pop("refs", None)
        picked.append(q)
    if len(stage["quiz"]["questions"]) + len(picked) > MAX_QUESTIONS:
        fail(422, f"每個階段最多 {MAX_QUESTIONS} 題")
    from app.services.training import _clean_question

    stage["quiz"]["questions"] += [_clean_question(q, n) for n, q in enumerate(picked, len(stage["quiz"]["questions"]) + 1)]
    p.stages, p.updated_at = stages, utcnow()
    r.status, r.applied = "applied", {"questions": len(picked), "by": user.display_name, "at": utcnow().isoformat()}
    audit.log(db, user, "training_ai_apply", "training_path", p.id, stage=r.stage_key, draft=r.id, questions=len(picked))
    db.commit()
    return {"draft": draft_out(r), "added": len(picked)}


def dismiss(db: Session, user: User, r: TrainingQuizDraft) -> dict:
    _manager(db, user)
    if r.status != "draft":
        fail(409, "這份 AI 草稿已處理過")
    r.status = "dismissed"
    audit.log(db, user, "training_ai_dismiss", "training_path", r.path_id, draft=r.id)
    db.commit()
    return draft_out(r)

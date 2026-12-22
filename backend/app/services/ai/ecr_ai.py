"""P90 設計變更影響 AI 分析：AI 讀 ECR 內容、規則式影響分析結果與相關的過去記錄，草擬
影響評估摘要、變更檢查清單、過去類似變更與問題、建議補加的受影響文件；結果存成草稿，人工勾選套用後才寫入 ECR。

- 出處只能引用提供給 AI 的記錄編號 [n]；建議補加文件只能從候選清單（D1、D2…）選，不能自己編造文件。
- 回應一律經過 clean() 檢查（程度、面向、階段、出處範圍、長度與筆數）。
- 變更檢查清單（ChangeRequest.checklist）也可以手動維護，審核中、ECN 執行中都能勾選完成。
"""

from __future__ import annotations

import io
import uuid

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import (
    CalcRun,
    CamCase,
    CamCaseLink,
    ChangeNotice,
    ChangeRequest,
    ControlPlan,
    ControlPlanRow,
    Document,
    EcrAiReview,
    ECRStatus,
    Machine,
    Role,
    User,
    ecr_documents,
    utcnow,
)
from app.services import audit, impact
from app.services.ai.providers import AiError, ManualPrompt
from app.services.ai.run import obj, run
from app.services.versioning import VersioningError

MAX_SOURCES = 30
SOURCE_CHARS = 2000
MAX_CANDIDATES = 30
MAX_AREAS = 8
MAX_CHECKS = 15
MAX_HISTORY = 8
MAX_ADD_DOCS = 10
MAX_ECR_CHECKS = 40
CHECK_CHARS = 300

LEVELS = {"low": "低", "medium": "中", "high": "高"}
AREAS = {"drawing": "圖面", "bom": "BOM／料號", "calc": "計算與強度", "quality": "品質與管制", "production": "生產與庫存",
         "machine": "出貨機台與售後", "supplier": "供應商與發圖"}
PHASES = {"review": "ECR 審核", "execute": "ECN 執行", "after": "生效後"}
SOURCE_LABEL = {"quality": "品質異常／8D", "field": "現場回報", "proto": "試作問題", "lesson": "設計經驗", "ecn": "ECN", "ecr": "ECR",
                "cam": "凸輪案例", "calc": "計算書"}
SOURCE_ORDER = ("ecr", "ecn", "quality", "field", "proto", "lesson", "cam", "calc")

SYSTEM = (
    "你是滾齒凸輪轉台（四軸、五軸）與搖擺頭等精密機構的設計變更審查助理，使用繁體中文與台灣用語。"
    "使用者會提供一份設計變更需求（ECR）、系統依 BOM 與關聯整理的影響範圍，以及受影響零件過去的相關記錄（編號 [1]、[2]…），"
    "還有可能需要一起修改、但還沒加入 ECR 的候選文件（編號 D1、D2…）。請只根據這些內容回答，不要編造數值、圖號或記錄裡沒有的事。"
    "level：整體影響程度，只能是 low、medium、high；summary：300 字內說明變更影響了什麼、主要風險在哪裡。"
    "areas：各面向的影響（最多 8 項），area 只能是 drawing、bom、calc、quality、production、machine、supplier，"
    "text 說明影響與建議，refs 填依據的記錄編號。"
    "checks：審核與執行這次變更時要確認的具體項目（最多 15 項），例如「重新計算凸輪接觸應力並附計算書」「更新管制計畫中的 CC 特性」；"
    "phase 只能是 review（ECR 審核時）、execute（ECN 執行時）或 after（生效後追蹤），refs 填依據的記錄編號（沒有就空陣列）。"
    "history：過去類似的變更或問題（最多 8 項），ref 填記錄編號，note 說明這次要注意的地方。"
    "add_docs：建議一起加入 ECR 的文件（最多 10 項），doc 只能填候選清單中的編號（例如 D1），reason 說明理由；沒有就空陣列。"
)

REFS = {"type": "array", "items": {"type": "integer"}, "description": "引用的記錄編號"}
SCHEMA = obj({
    "level": {"type": "string", "enum": list(LEVELS), "description": "整體影響程度"},
    "summary": {"type": "string", "description": "影響評估摘要（300 字內）"},
    "areas": {"type": "array", "items": obj({
        "area": {"type": "string", "enum": list(AREAS), "description": "面向"},
        "text": {"type": "string", "description": "影響與建議"},
        "refs": REFS,
    })},
    "checks": {"type": "array", "items": obj({
        "text": {"type": "string", "description": "檢查項目"},
        "phase": {"type": "string", "enum": list(PHASES), "description": "階段"},
        "refs": REFS,
    })},
    "history": {"type": "array", "items": obj({
        "ref": {"type": "integer", "description": "記錄編號"},
        "note": {"type": "string", "description": "這次要注意的地方"},
    })},
    "add_docs": {"type": "array", "items": obj({
        "doc": {"type": "string", "description": "候選文件編號，例如 D1"},
        "reason": {"type": "string", "description": "理由"},
    })},
})

EDITABLE = (ECRStatus.draft, ECRStatus.rejected, ECRStatus.returned)


def fail(status: int, message: str):
    raise VersioningError(status, message)


def _engineer(user: User) -> None:
    if user.role not in (Role.admin, Role.engineer):
        fail(403, "只有工程師與管理員可以執行 AI 影響分析與維護檢查清單")


def get_ecr(db: Session, ecr_id: int) -> ChangeRequest:
    e = db.get(ChangeRequest, ecr_id)
    if e is None:
        fail(404, "找不到 ECR")
    return e


# ---------------------------------------------------------------- 輸入組成


def _doc_line(d: Document) -> str:
    bits = [f"{d.full_number} {d.title}", f"類型 {d.doc_type.value if hasattr(d.doc_type, 'value') else d.doc_type}",
            f"版次 {d.revision}"]
    mat = (d.attributes or {}).get("材質")
    if mat:
        bits.append(f"材質 {mat}")
    return "－" + "，".join(bits)


def _context(db: Session, e: ChangeRequest, imp: dict) -> str:
    """ECR 本身與規則式影響分析的重點（文字）。"""
    pri = {"low": "低", "normal": "一般", "high": "高", "urgent": "緊急"}.get(e.priority, e.priority)
    lines = [f"ECR {e.number or '（未編號）'} {e.title}", f"優先順序：{pri}"]
    if e.reason:
        lines.append(f"變更原因：{e.reason}")
    if e.description:
        lines.append(f"變更內容：{e.description}")
    lines.append("受影響文件：")
    lines += [_doc_line(d) for d in e.documents] or ["（尚未加入）"]

    s = imp["summary"]
    lines.append("")
    lines.append("系統影響分析（依 BOM 與關聯整理）：")
    tops = [p for p in imp["parents"] if p.get("top")]
    lines.append(f"－上層組立 {s['parents']} 個（頂層 {s['top_assemblies']} 個）" +
                 ("：" + "、".join(f"{p['number']} {p['title']}" for p in tops[:8]) if tops else ""))
    if imp["transmittals"]:
        names = sorted({t["recipient_name"] for t in imp["transmittals"] if t.get("recipient_name")})
        lines.append(f"－已發圖 {s['transmittals']} 張、收件單位 {s['recipients']} 個：{'、'.join(names[:10])}")
    if imp["deliverables"]:
        lines.append(f"－專案交付項目 {len(imp['deliverables'])} 項")
    for it in imp["items"]:
        lines.append(f"－料號 {it['number']} {it['name']}（{it['status_label']}）{it.get('note') or ''}")
    for x in imp["parts"][:5]:
        lines.append(f"－外購件 {x['part_number']} {x['name']}（{x['role_label']}）")
    for x in imp["stacks"][:5]:
        lines.append(f"－公差分析 {x.get('number', '')} {x.get('title', '')}（{x.get('result_label') or x.get('status_label', '')}）")
    for x in imp["fmeas"][:5]:
        lines.append(f"－DFMEA {x.get('number', '')} {x.get('title', '')}（{x.get('status_label', '')}）")
    for x in imp["requirements"][:5]:
        lines.append(f"－需求 {x.get('number', '')} {x.get('title', '')}")
    for w in imp["warnings"][:8]:
        lines.append(f"－注意：{w['source_number']} {w['text']}")

    doc_ids = [d.id for d in e.documents]
    if doc_ids:
        plans = db.scalars(select(ControlPlan).where(ControlPlan.document_id.in_(doc_ids), ControlPlan.status == "released")).all()
        for p in plans:
            n_cc = db.scalar(select(ControlPlanRow.id).where(ControlPlanRow.plan_id == p.id, ControlPlanRow.special != "").limit(1))
            specials = [r.characteristic for r in db.scalars(select(ControlPlanRow).where(ControlPlanRow.plan_id == p.id,
                                                                                         ControlPlanRow.special != ""))][:6] if n_cc else []
            lines.append(f"－管制計畫 {p.number}" + (f"，特殊特性：{'、'.join(specials)}" if specials else ""))
        runs = db.scalars(select(CalcRun).where(CalcRun.document_id.in_(doc_ids)).order_by(CalcRun.id.desc()).limit(8)).all()
        if runs:
            from app.services.mech_calc import TOOLS

            for r in runs:
                lines.append(f"－計算 {r.number} {TOOLS.get(r.tool, {}).get('label', r.tool)}：{'通過' if r.ok else '有不通過項目'}")
    model_ids = _model_ids(e, imp)
    if model_ids:
        rows = db.execute(select(Machine.status).where(Machine.model_document_id.in_(model_ids))).scalars().all()
        if rows:
            shipped = sum(1 for x in rows if x == "shipped")
            lines.append(f"－使用這些機種的機台 {len(rows)} 台（已出貨 {shipped} 台）")
    return "\n".join(lines)


def _model_ids(e: ChangeRequest, imp: dict) -> list[int]:
    return sorted({p["id"] for p in imp["parents"] if p.get("top")} | {d.id for d in e.documents})


def collect(db: Session, e: ChangeRequest, imp: dict) -> list:
    """相關記錄（knowledge.Hit）：過去的 ECR／ECN、8D、現場回報、試作問題、設計經驗、凸輪案例、計算書；
    未結案優先、同狀態依來源順序與新到舊；最多 MAX_SOURCES 筆。"""
    from app.services.cam_cases import _issue_ids
    from app.services.knowledge import ADAPTERS, Filters

    doc_ids = sorted({d.id for d in e.documents} | {p["id"] for p in imp["parents"]})
    if not doc_ids:
        return []
    ids = {k: set(v) for k, v in _issue_ids(db, doc_ids, _model_ids(e, imp)).items()}
    ids["ecr"] = set(db.scalars(select(ecr_documents.c.ecr_id).where(ecr_documents.c.document_id.in_(doc_ids)))) - {e.id}
    ids["ecn"] -= {n.id for n in db.scalars(select(ChangeNotice).where(ChangeNotice.ecr_id == e.id))}
    ids["cam"] = set(db.scalars(select(CamCase.id).where(or_(
        CamCase.model_document_id.in_(doc_ids),
        CamCase.id.in_(select(CamCaseLink.case_id).where(CamCaseLink.kind == "document", CamCaseLink.ref_id.in_(doc_ids)))))))
    ids["calc"] = set(db.scalars(select(CalcRun.id).where(CalcRun.document_id.in_([d.id for d in e.documents]))))
    hits = []
    for i, t in enumerate(SOURCE_ORDER):
        if ids.get(t) and t in ADAPTERS:
            for h in ADAPTERS[t](db, Filters([], ids=sorted(ids[t]))):
                hits.append((i, h))
    hits.sort(key=lambda x: (not x[1].is_open, x[0], -(x[1].date.toordinal() if x[1].date else 0), -x[1].id))
    return [h for _, h in hits[:MAX_SOURCES]]


def _source_meta(hits: list) -> list[dict]:
    from app.services.knowledge import SOURCES

    return [{"n": i + 1, "type": h.type, "type_label": SOURCE_LABEL.get(h.type) or SOURCES.get(h.type, h.type), "id": h.id,
             "number": h.number, "title": h.title, "link": h.link, "is_open": bool(h.is_open)} for i, h in enumerate(hits)]


def candidates(e: ChangeRequest, imp: dict) -> list[dict]:
    """建議補加文件的候選：同圖號文件與上層組立中還沒加入 ECR 的（同圖號優先）。"""
    have = {d.id for d in e.documents}
    out = []
    for s in sorted(imp["suggestions"], key=lambda x: x["kind"] != "companion"):
        if s["id"] in have or s.get("state") == "obsolete":
            continue
        out.append({"d": f"D{len(out) + 1}", "id": s["id"], "number": s["number"], "title": s["title"], "reason": s["reason"]})
        if len(out) >= MAX_CANDIDATES:
            break
    return out


def build_parts(db: Session, e: ChangeRequest) -> tuple[list[dict], list[dict], list[dict]]:
    from app.services.knowledge import _source_text

    if not e.documents:
        fail(422, "請先在 ECR 加入受影響文件，再執行 AI 影響分析")
    imp = impact.for_ecr(db, e)
    hits = collect(db, e, imp)
    cands = candidates(e, imp)
    sources = _source_meta(hits)
    parts = [{"kind": "text", "text": _context(db, e, imp)}]
    parts += [{"kind": "source", "title": f"[{s['n']}] {s['type_label']} {h.number} {h.title}".strip(),
               "text": _source_text(h)[:SOURCE_CHARS]} for s, h in zip(sources, hits)]
    if cands:
        parts.append({"kind": "text", "text": "候選文件（可能需要一起修改、還沒加入 ECR）：\n" +
                      "\n".join(f"{c['d']} {c['number']} {c['title']}：{c['reason']}" for c in cands)})
    else:
        parts.append({"kind": "text", "text": "候選文件：無（add_docs 請回空陣列）"})
    if not hits:
        parts.append({"kind": "text", "text": "（這些文件沒有相關的過去記錄，history 請回空陣列，refs 也留空）"})
    parts.append({"kind": "text", "text": "請依上述內容整理影響程度、摘要、各面向影響、變更檢查清單、過去類似變更與問題、"
                                          "建議補加文件，以 JSON 回覆。"})
    return parts, sources, cands


# ---------------------------------------------------------------- 回應檢查


def _s(v, n: int) -> str:
    return (v if isinstance(v, str) else "").strip()[:n]


def _refs(v, n: int) -> list[int]:
    out: list[int] = []
    for x in v if isinstance(v, list) else []:
        if isinstance(x, bool):
            continue
        try:
            i = int(x)
        except (TypeError, ValueError):
            continue
        if 1 <= i <= n and i not in out and float(x) == i:
            out.append(i)
    return out


def _items(d: dict, key: str) -> list[dict]:
    return [x for x in (d.get(key) if isinstance(d.get(key), list) else []) if isinstance(x, dict)]


def clean(data, n_sources: int, cands: list[dict]) -> dict:
    d = data if isinstance(data, dict) else {}
    level = d.get("level") if d.get("level") in LEVELS else "medium"
    areas = []
    for x in _items(d, "areas"):
        text = _s(x.get("text"), 500)
        if text and x.get("area") in AREAS:
            areas.append({"area": x["area"], "text": text, "refs": _refs(x.get("refs"), n_sources)})
    checks, seen = [], set()
    for x in _items(d, "checks"):
        text = _s(x.get("text"), CHECK_CHARS)
        if text and text not in seen:
            seen.add(text)
            checks.append({"text": text, "phase": x.get("phase") if x.get("phase") in PHASES else "review",
                           "refs": _refs(x.get("refs"), n_sources)})
    history, seen_ref = [], set()
    for x in _items(d, "history"):
        r = _refs([x.get("ref")], n_sources)
        note = _s(x.get("note"), 300)
        if r and note and r[0] not in seen_ref:
            seen_ref.add(r[0])
            history.append({"ref": r[0], "note": note})
    by_d = {c["d"]: c for c in cands}
    add_docs, seen_d = [], set()
    for x in _items(d, "add_docs"):
        key = _s(x.get("doc"), 10).upper()
        if key in by_d and key not in seen_d:
            seen_d.add(key)
            add_docs.append({"doc": key, "reason": _s(x.get("reason"), 300)})
    return {"level": level, "summary": _s(d.get("summary"), 1000), "areas": areas[:MAX_AREAS], "checks": checks[:MAX_CHECKS],
            "history": history[:MAX_HISTORY], "add_docs": add_docs[:MAX_ADD_DOCS]}


# ---------------------------------------------------------------- 草稿


def _iso(t) -> str | None:
    return t.isoformat() if t else None


def review_out(r: EcrAiReview | None) -> dict | None:
    if r is None:
        return None
    return {"id": r.id, "ecr_id": r.ecr_id, "status": r.status, "data": r.data, "sources": r.sources, "candidates": r.candidates,
            "provider": r.provider, "model": r.model, "applied": r.applied,
            "created_by": r.created_by.display_name if r.created_by else "", "created_at": _iso(r.created_at),
            "decided_by": r.decided_by.display_name if r.decided_by else "", "decided_at": _iso(r.decided_at)}


def _save(db: Session, user: User, e: ChangeRequest, data: dict, sources: list[dict], cands: list[dict], provider: str, model: str,
          manual: bool) -> EcrAiReview:
    for old in db.scalars(select(EcrAiReview).where(EcrAiReview.ecr_id == e.id, EcrAiReview.status == "draft")):
        old.status, old.decided_by_id, old.decided_at = "dismissed", user.id, utcnow()
    r = EcrAiReview(ecr_id=e.id, data=data, sources=sources, candidates=cands, provider=provider, model=model, status="draft",
                    created_by_id=user.id)
    db.add(r)
    db.flush()
    audit.log(db, user, "ecr_ai_review", "ecr", e.id, number=e.number, review=r.id, sources=len(sources), candidates=len(cands),
              manual=manual)
    db.commit()
    db.refresh(r)
    return r


def review(db: Session, user: User, e: ChangeRequest) -> dict:
    _engineer(user)
    parts, sources, cands = build_parts(db, e)
    try:
        result = run(db, user, "ecr", SYSTEM, parts, schema=SCHEMA, max_tokens=5000)
    except ManualPrompt as m:
        from app.services.ai.qa import manual_payload

        return {"review": None, "manual": manual_payload(m, "ecr_review", target={"type": "ecr", "id": e.id})}
    except AiError:
        db.commit()
        raise
    r = _save(db, user, e, clean(result.data, len(sources), cands), sources, cands, result.provider, result.model, manual=False)
    return {"review": review_out(r), "manual": None}


def from_manual(db: Session, user: User, e: ChangeRequest, data: dict) -> dict:
    _engineer(user)
    if not e.documents:
        fail(422, "請先在 ECR 加入受影響文件")
    imp = impact.for_ecr(db, e)
    sources, cands = _source_meta(collect(db, e, imp)), candidates(e, imp)
    r = _save(db, user, e, clean(data, len(sources), cands), sources, cands, "manual", "", manual=True)
    return {"review": review_out(r), "manual": None}


def current(db: Session, e: ChangeRequest) -> dict:
    rows = list(db.scalars(select(EcrAiReview).where(EcrAiReview.ecr_id == e.id).order_by(EcrAiReview.id.desc()).limit(6)))
    draft = next((r for r in rows if r.status == "draft"), None)
    return {"draft": review_out(draft), "history": [review_out(r) for r in rows if r.status != "draft"][:5],
            "summary": e.ai_summary, "checklist": checklist_out(e)}


def get_review(db: Session, rid: int) -> EcrAiReview:
    r = db.get(EcrAiReview, rid)
    if r is None:
        fail(404, "找不到 AI 影響分析草稿")
    return r


def _ref_meta(sources: list[dict], refs: list[int]) -> list[dict]:
    by_n = {s["n"]: s for s in sources}
    return [{"type": by_n[n]["type"], "id": by_n[n]["id"], "number": by_n[n]["number"], "link": by_n[n]["link"]} for n in refs if n in by_n]


def _pick(take_list, items: list, label: str) -> list[tuple[int, dict]]:
    out = []
    for t in take_list or []:
        i = t.get("i") if isinstance(t, dict) else t
        if isinstance(i, bool) or not isinstance(i, int) or not 0 <= i < len(items):
            fail(422, f"勾選的{label}不正確")
        out.append((i, t if isinstance(t, dict) else {}))
    return out


def apply(db: Session, user: User, r: EcrAiReview, take: dict) -> dict:
    """take：summary（True 或修改後文字）、areas（[i]）、checks（[{i, text?}]）、history（[i]）、add_docs（[i]）。"""
    _engineer(user)
    if r.status != "draft":
        fail(409, "這份 AI 影響分析已處理過")
    e = get_ecr(db, r.ecr_id)
    data, done = r.data or {}, {}

    adds = _pick(take.get("add_docs"), data.get("add_docs") or [], "補加文件")
    if adds:
        if e.status not in EDITABLE:
            fail(409, "ECR 已送審或核准，不能再加入文件；請退回後再補加")
        if e.raised_by_id != user.id and user.role != Role.admin:
            fail(403, "只有 ECR 提出人或管理員可以加入受影響文件")

    s = take.get("summary")
    areas = [data["areas"][i] for i, _ in _pick(take.get("areas"), data.get("areas") or [], "影響面向")]
    history = [data["history"][i] for i, _ in _pick(take.get("history"), data.get("history") or [], "過去記錄")]
    if s or areas or history:
        text = (s if isinstance(s, str) else data.get("summary", "") if s else (e.ai_summary or {}).get("text", "")).strip()
        e.ai_summary = {
            "level": data.get("level", "medium"), "text": text[:2000],
            "areas": [{"area": a["area"], "text": a["text"], "refs": _ref_meta(r.sources, a.get("refs") or [])} for a in areas],
            "history": [{"note": h["note"], "refs": _ref_meta(r.sources, [h["ref"]])} for h in history],
            "review_id": r.id, "by": user.display_name, "at": utcnow().isoformat(),
        }
        done["summary"] = bool(s)
        done["areas"], done["history"] = len(areas), len(history)

    items = data.get("checks") or []
    existing = list(e.checklist or [])
    have = {x.get("text") for x in existing}
    added = 0
    for i, t in _pick(take.get("checks"), items, "檢查項目"):
        text = _s(t.get("text") or items[i]["text"], CHECK_CHARS)
        if not text or text in have:
            continue
        if len(existing) >= MAX_ECR_CHECKS:
            fail(422, f"每份 ECR 最多 {MAX_ECR_CHECKS} 條檢查項目")
        existing.append(_new_item(text, items[i].get("phase", "review"), _ref_meta(r.sources, items[i].get("refs") or []), "ai"))
        have.add(text)
        added += 1
    if added:
        e.checklist = existing
    done["checks"] = added

    if adds:
        by_d = {c["d"]: c for c in r.candidates or []}
        ids = [by_d[data["add_docs"][i]["doc"]]["id"] for i, _ in adds if data["add_docs"][i]["doc"] in by_d]
        new_docs = [d for d in db.scalars(select(Document).where(Document.id.in_(ids))) if d not in e.documents]
        for d in new_docs:
            e.documents.append(d)
        done["add_docs"] = [d.full_number for d in new_docs]

    r.status, r.applied, r.decided_by_id, r.decided_at = "applied", done, user.id, utcnow()
    audit.log(db, user, "ecr_ai_apply", "ecr", e.id, number=e.number, review=r.id, **{k: v for k, v in done.items() if k != "add_docs"},
              add_docs=done.get("add_docs", []))
    db.commit()
    db.refresh(r)
    return {"review": review_out(r), **current(db, e)}


def dismiss(db: Session, user: User, r: EcrAiReview) -> dict:
    _engineer(user)
    if r.status != "draft":
        fail(409, "這份 AI 影響分析已處理過")
    r.status, r.decided_by_id, r.decided_at = "dismissed", user.id, utcnow()
    audit.log(db, user, "ecr_ai_dismiss", "ecr", r.ecr_id, review=r.id)
    db.commit()
    db.refresh(r)
    return review_out(r)


# ---------------------------------------------------------------- 變更檢查清單


def _new_item(text: str, phase: str, refs: list, source: str) -> dict:
    return {"id": uuid.uuid4().hex[:12], "text": text, "phase": phase if phase in PHASES else "review", "refs": refs, "source": source,
            "done": False, "done_by": "", "done_at": None, "note": ""}


def checklist_out(e: ChangeRequest) -> dict:
    items = list(e.checklist or [])
    return {"items": items, "total": len(items), "done": sum(1 for x in items if x.get("done")),
            "open_execute": sum(1 for x in items if not x.get("done") and x.get("phase") == "execute")}


def set_checklist(db: Session, user: User, e: ChangeRequest, raw) -> dict:
    """整份清單更新（新增、修改文字與階段、刪除、排序）：保留原有 id、出處、來源與完成狀態；新條目 source=manual。"""
    _engineer(user)
    if not isinstance(raw, list):
        fail(422, "檢查清單格式不正確")
    if len(raw) > MAX_ECR_CHECKS:
        fail(422, f"每份 ECR 最多 {MAX_ECR_CHECKS} 條檢查項目")
    by_id = {x.get("id"): x for x in e.checklist or []}
    out, seen = [], set()
    for x in raw:
        if not isinstance(x, dict):
            fail(422, "檢查清單格式不正確")
        text = _s(x.get("text"), CHECK_CHARS)
        if not text or text in seen:
            continue
        seen.add(text)
        old = by_id.get(x.get("id"))
        phase = x.get("phase") if x.get("phase") in PHASES else (old or {}).get("phase", "review")
        out.append({**old, "text": text, "phase": phase} if old else _new_item(text, phase, [], "manual"))
    e.checklist = out
    audit.log(db, user, "ecr_checklist", "ecr", e.id, number=e.number, items=len(out))
    db.commit()
    return checklist_out(e)


def mark(db: Session, user: User, e: ChangeRequest, item_id: str, done: bool, note: str = "") -> dict:
    _engineer(user)
    if e.status == ECRStatus.closed and done is False:
        fail(409, "ECR 已結案")
    items = [dict(x) for x in e.checklist or []]
    it = next((x for x in items if x.get("id") == item_id), None)
    if it is None:
        fail(404, "找不到檢查項目")
    it["done"] = bool(done)
    it["note"] = _s(note, 300) if done else ""
    it["done_by"], it["done_at"] = (user.display_name, utcnow().isoformat()) if done else ("", None)
    e.checklist = items
    audit.log(db, user, "ecr_checklist_done" if done else "ecr_checklist_undo", "ecr", e.id, number=e.number, item=it["text"][:80])
    db.commit()
    return checklist_out(e)


def checklist_xlsx(e: ChangeRequest) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "變更檢查清單"
    ws.append([f"{e.number or ''} {e.title}".strip()])
    ws["A1"].font = Font(bold=True, size=13)
    if e.ai_summary:
        ws.append([f"影響程度：{LEVELS.get(e.ai_summary.get('level'), '')}　{e.ai_summary.get('text', '')}"])
    ws.append([])
    head = ["#", "階段", "檢查項目", "來源", "出處", "完成", "完成者", "完成時間", "備註"]
    ws.append(head)
    hr = ws.max_row
    for c in ws[hr]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="E8EEF8")
    for i, x in enumerate(e.checklist or [], 1):
        ws.append([i, PHASES.get(x.get("phase"), ""), x.get("text", ""), "AI 建議" if x.get("source") == "ai" else "手動",
                   "、".join(r.get("number", "") for r in x.get("refs") or []), "✔" if x.get("done") else "",
                   x.get("done_by", ""), (x.get("done_at") or "")[:16].replace("T", " "), x.get("note", "")])
    for col, w in zip("ABCDEFGHI", (5, 10, 60, 10, 24, 6, 12, 17, 30)):
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows(min_row=hr + 1):
        row[2].alignment = Alignment(wrap_text=True, vertical="top")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

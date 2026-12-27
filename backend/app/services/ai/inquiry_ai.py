"""P93 詢價評估 AI 草擬：依客戶需求與自動對照結果（機種規格、凸輪案例範圍、設計經驗、類似詢價）草擬結論、建議機種、
風險、待確認事項與回覆內容，存成草稿，工程師逐欄勾選後才寫入評估。"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import CalcPack, Inquiry, InquiryAiDraft, User, utcnow
from app.services import audit
from app.services.ai import policy
from app.services.ai.ecr_ai import _items, _refs, _s
from app.services.ai.providers import AiError, ManualPrompt
from app.services.ai.run import obj, run
from app.services.inquiries import CRITERIA, PRIORITY, PRODUCT_TYPES, STATE, VERDICT, _engineer, fail, match

FIELDS = ("verdict", "pack", "summary", "risks", "questions", "reply")
SYSTEM = (
    "你是滾齒凸輪轉台（四軸、五軸）與搖擺頭製造商的資深設計工程師，負責客戶詢價的技術評估，使用繁體中文與台灣用語。"
    "使用者會提供客戶需求、各機種規格表逐項對照（符合／勉強／不符／無資料與餘裕 %）、滾齒凸輪案例的經驗範圍、相關設計經驗與過去類似詢價，"
    "資料編號 [1]、[2]…。請只根據這些資料評估："
    "verdict 填 feasible（可行）、conditional（有條件可行，例如需確認條件或小幅修改設計）或 infeasible（不可行）；"
    "pack_number 填最建議的機種計算包編號（必須是資料裡出現的，沒有合適的就空白）；"
    "summary 用三到五句說明理由；risks 列出風險或注意事項並附依據編號；questions 列出需要向客戶確認的事項（例如工件偏心、切削負荷、使用時數）；"
    "reply 寫一段可以直接回覆客戶的文字（客氣、具體，不要透露內部案例編號與內部問題）。不要編造資料裡沒有的數值。"
)
SCHEMA = obj({
    "verdict": {"type": "string", "description": "feasible / conditional / infeasible"},
    "pack_number": {"type": "string", "description": "建議的機種計算包編號"},
    "summary": {"type": "string"},
    "risks": {"type": "array", "items": obj({"text": {"type": "string"}, "refs": {"type": "array", "items": {"type": "integer"}}})},
    "questions": {"type": "array", "items": {"type": "string"}},
    "reply": {"type": "string"},
})


def _need(it: dict) -> str:
    if it["criterion"] == "text":
        return f"{it['label']}：{it.get('note') or ''}（{PRIORITY[it['priority']]}）"
    return f"{it['label']} {CRITERIA[it['criterion']]} {it['value']:g} {it.get('unit') or ''}（{PRIORITY[it['priority']]}）".strip()


def build_parts(db: Session, user: User, inq: Inquiry) -> tuple[list[dict], list[dict], dict]:
    m = match(db, user, inq)
    sources, texts = [], []

    def add(kind: str, label: str, number: str, title: str, link: str, body: str):
        n = len(sources) + 1
        sources.append({"n": n, "type": kind, "type_label": label, "number": number, "title": title, "link": link})
        texts.append(f"[{n}] {label} {number} {title}\n{body.strip()}")

    for p in m["packs"][:5]:
        lines = []
        for d in p["details"]:
            it = inq.items[d["i"]]
            if not d["state"]:
                continue
            val = f"{d['value']:g}" if d["value"] is not None else "無資料"
            mg = f"，餘裕 {d['margin']}%" if d["margin"] is not None else ""
            need = f"{CRITERIA[it['criterion']]} {it['value']:g}"
            lines.append(f"- {it['label']}：需求 {need}，機種 {val} {it.get('unit') or ''} → {STATE[d['state']]}{mg}")
        rel = f"第 {p['rev']} 版" if p["released"] else "未發行"
        add("pack", "機種規格", p["number"], f"{p['model']} {p['variant']}".strip(), f"/mech-calc/packs/{p['id']}",
            f"規格表 {rel}\n" + "\n".join(lines))
    cam = m["cam"]
    if cam["ranges"]:
        lines = [f"- {r['label']}：需求 {r['value']:g}，案例範圍 {r['min']:g}～{r['max']:g} {r['unit']}（{r['n']} 件）"
                 + ("，超出經驗範圍" if r["within"] is False else "") for r in cam["ranges"] if r["n"]]
        if lines:
            add("cam_range", "凸輪經驗範圍", "", f"滾齒凸輪案例 {cam['case_count']} 件", "/cam-cases", "\n".join(lines))
    for c in cam["cases"][:4] + cam["issues"][:3]:
        add("cam", "凸輪案例", c["number"], c["title"], f"/cam-cases/{c['id']}",
            f"判定：{'有問題' if c['verdict'] == 'issue' else c['verdict']}\n{c['summary']}")
    for x in m["lessons"][:6]:
        add("lesson", "設計經驗", x["number"], x["title"], f"/lessons?q={x['number']}", f"問題：{x['problem']}\n建議：{x['recommendation']}")
    for x in m["similar"]:
        add("inquiry", "類似詢價", x["number"], f"{x['customer']} {x['title']}", f"/inquiries/{x['id']}",
            f"結論：{VERDICT.get(x['verdict'] or '', '未評估')}，狀態：{x['status']}" + (f"，專案 {x['project']}" if x["project"] else ""))
    head = (f"詢價 {inq.number}：{inq.customer}「{inq.title}」，產品 {PRODUCT_TYPES[inq.product_type]}"
            + (f"，數量 {inq.quantity}" if inq.quantity else "") + f"\n應用：{inq.application or '（未填）'}\n客戶需求：\n"
            + "\n".join(f"- {_need(it)}" for it in inq.items) + (f"\n備註：{inq.notes}" if inq.notes else ""))
    parts = [{"kind": "text", "text": head},
             {"kind": "text", "text": "\n\n".join(texts) if texts else "（沒有可對照的機種規格、案例或經驗，請依需求本身評估並列出待確認事項）"},
             {"kind": "text", "text": "請依上述內容以 JSON 回覆。"}]
    return parts, sources, m


def clean(data, sources: list[dict], packs: list[dict]) -> dict:
    d = data if isinstance(data, dict) else {}
    n = len(sources)
    verdict = _s(d.get("verdict"), 20)
    num = _s(d.get("pack_number"), 20)
    pack = next((p for p in packs if p["number"] == num), None)
    risks = []
    for x in _items(d, "risks"):
        t = _s(x.get("text") if isinstance(x, dict) else x, 500)
        if t:
            risks.append({"text": t, "refs": _refs(x.get("refs") if isinstance(x, dict) else None, n)})
    questions = [q for q in (_s(x, 300) for x in (d.get("questions") if isinstance(d.get("questions"), list) else [])) if q]
    return {"verdict": verdict if verdict in VERDICT else "",
            "pack": {"id": pack["id"], "number": pack["number"], "title": pack["model"]} if pack else None,
            "summary": _s(d.get("summary"), 3000), "risks": risks[:10], "questions": questions[:10], "reply": _s(d.get("reply"), 6000)}


def draft_out(r: InquiryAiDraft | None) -> dict | None:
    if r is None:
        return None
    return {"id": r.id, "inquiry_id": r.inquiry_id, "status": r.status, "data": r.data, "sources": r.sources, "provider": r.provider,
            "model": r.model, "applied": r.applied, "created_by": r.created_by.display_name if r.created_by else "",
            "created_at": r.created_at.isoformat() if r.created_at else None}


def _save(db: Session, user: User, inq: Inquiry, data: dict, sources: list, provider: str, model: str) -> InquiryAiDraft:
    for old in db.scalars(select(InquiryAiDraft).where(InquiryAiDraft.inquiry_id == inq.id, InquiryAiDraft.status == "draft")):
        old.status = "dismissed"
    r = InquiryAiDraft(inquiry_id=inq.id, data=data, sources=sources, provider=provider, model=model, created_by_id=user.id)
    db.add(r)
    db.flush()
    audit.log(db, user, "inquiry_ai_eval", "inquiry", inq.id, draft=r.id, verdict=data["verdict"], manual=provider == "manual")
    db.commit()
    db.refresh(r)
    return r


def _check(user: User, inq: Inquiry) -> None:
    _engineer(user)
    if inq.status not in ("evaluating", "replied"):
        fail(409, "只有評估中或已回覆的詢價可以用 AI 草擬")
    if not inq.items:
        fail(422, "詢價沒有需求項目")


def generate(db: Session, user: User, inq: Inquiry) -> dict:
    _check(user, inq)
    parts, sources, m = build_parts(db, user, inq)
    try:
        result = run(db, user, "inquiry", SYSTEM, parts, schema=SCHEMA, max_tokens=4000, data=policy.FEATURE_DATA["inquiry"])
    except ManualPrompt as mp:
        from app.services.ai.qa import manual_payload

        return {"draft": None, "manual": manual_payload(mp, "inquiry_eval", target={"type": "inquiry", "id": inq.id})}
    except AiError:
        db.commit()
        raise
    r = _save(db, user, inq, clean(result.data, sources, m["packs"]), sources, result.provider, result.model)
    return {"draft": draft_out(r), "manual": None}


def from_manual(db: Session, user: User, inq: Inquiry, data: dict) -> dict:
    _check(user, inq)
    _, sources, m = build_parts(db, user, inq)
    r = _save(db, user, inq, clean(data, sources, m["packs"]), sources, "manual", "")
    return {"draft": draft_out(r), "manual": None}


def current(db: Session, user: User, inq: Inquiry) -> dict:
    _engineer(user)
    r = db.scalar(select(InquiryAiDraft).where(InquiryAiDraft.inquiry_id == inq.id, InquiryAiDraft.status == "draft")
                  .order_by(InquiryAiDraft.id.desc()))
    return {"draft": draft_out(r)}


def get_draft(db: Session, did: int) -> InquiryAiDraft:
    r = db.get(InquiryAiDraft, did)
    if r is None:
        fail(404, "找不到 AI 草稿")
    return r


def apply(db: Session, user: User, r: InquiryAiDraft, fields: list, edits: dict | None = None) -> dict:
    """fields：要套用的欄位（verdict、pack、summary、risks、questions、reply）；edits 可先修改草稿內容。"""
    from app.services import inquiries

    _engineer(user)
    if r.status != "draft":
        fail(409, "這份 AI 草稿已處理過")
    inq = inquiries.get(db, r.inquiry_id)
    if inq.status not in ("evaluating", "replied"):
        fail(409, "詢價目前不能修改評估")
    picked = [f for f in fields if f in FIELDS] if isinstance(fields, list) else []
    if not picked:
        fail(422, "請勾選要套用的欄位")
    d = {**r.data, **{k: v for k, v in (edits or {}).items() if k in FIELDS}}
    data = {}
    if "verdict" in picked:
        data["verdict"] = d.get("verdict") or ""
    if "pack" in picked:
        pid = (d.get("pack") or {}).get("id")
        data["pack_id"] = pid if pid and db.get(CalcPack, pid) else None
    for k in ("summary", "reply"):
        if k in picked:
            data[k] = d.get(k) or ""
    if "risks" in picked:
        data["risks"] = [x["text"] if isinstance(x, dict) else str(x) for x in d.get("risks") or []]
    if "questions" in picked:
        data["questions"] = list(d.get("questions") or [])
    inquiries.save_evaluation(db, user, inq, data)
    r.status, r.applied = "applied", {"fields": picked, "by": user.display_name, "at": utcnow().isoformat()}
    audit.log(db, user, "inquiry_ai_apply", "inquiry", inq.id, draft=r.id, fields=picked)
    db.commit()
    return {"draft": draft_out(r)}


def dismiss(db: Session, user: User, r: InquiryAiDraft) -> dict:
    _engineer(user)
    if r.status != "draft":
        fail(409, "這份 AI 草稿已處理過")
    r.status = "dismissed"
    audit.log(db, user, "inquiry_ai_dismiss", "inquiry", r.inquiry_id, draft=r.id)
    db.commit()
    return draft_out(r)

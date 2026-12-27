"""P95 作業指導書 AI 草擬：依指導書目前的步驟（標題、BOM 零件、螺絲扭力）、組立 BOM，以及這份組立與子件的品質異常／8D、
現場回報、試作問題、設計經驗等相關記錄，草擬每一步的說明、注意事項、工具與治具、建議檢查項與整份的共通注意事項。
存成草稿，工程師逐步、逐欄勾選後才寫入指導書草稿。"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import User, WorkInstruction, WorkInstructionAiDraft, utcnow
from app.services import assembly as asm
from app.services import audit
from app.services.ai import policy
from app.services.ai.ecr_ai import _items, _refs, _s
from app.services.ai.providers import AiError, ManualPrompt
from app.services.ai.run import obj, run

MAX_SOURCES = 20
SOURCE_CHARS = 1500
STEP_FIELDS = ("body", "caution", "tools", "checks")
TYPES = ("quality", "field", "proto", "lesson", "review", "fmea")  # 與組裝相關的記錄類型
SYSTEM = (
    "你是滾齒凸輪轉台（四軸、五軸）與搖擺頭製造商的資深組裝工程師，負責撰寫組裝作業指導書，使用繁體中文與台灣用語。"
    "使用者會提供指導書目前的步驟（標題、本步零件、螺絲與鎖付扭力）、組立的 BOM，以及這份組立與子件過去的品質異常、現場回報、"
    "試作問題、設計經驗等記錄，資料編號 [1]、[2]…。請依每個步驟草擬："
    "body 寫作業員看得懂的具體作業說明（動作順序、方向、對位基準），兩到五句；"
    "caution 寫注意事項（例如軸承壓入方向、預壓確認、螺絲對角分次鎖付、塗螺絲膠、清潔、避免刮傷），過去記錄裡發生過的問題要特別提醒並附依據編號；"
    "tools 列出需要的工具與治具，用「、」分隔；"
    "checks 建議要記錄的檢查項（kind 用 torque 扭力、measure 量測、check 確認、text 記錄），量測類只有在資料裡有依據時才填數值，"
    "扭力檢查項系統會依螺絲自動產生，不要重複；"
    "notes 列出整份指導書的共通注意事項。seq 要對應輸入的步驟號，不要新增或刪除步驟，不要編造資料裡沒有的數值。"
)
SCHEMA = obj({
    "steps": {"type": "array", "items": obj({
        "seq": {"type": "integer"},
        "body": {"type": "string"},
        "caution": {"type": "string"},
        "tools": {"type": "string"},
        "checks": {"type": "array", "items": obj({
            "label": {"type": "string"}, "kind": {"type": "string"}, "nominal": {"type": ["number", "null"]},
            "upper": {"type": ["number", "null"]}, "lower": {"type": ["number", "null"]}, "unit": {"type": "string"}})},
        "refs": {"type": "array", "items": {"type": "integer"}},
    })},
    "notes": {"type": "array", "items": obj({"text": {"type": "string"}, "refs": {"type": "array", "items": {"type": "integer"}}})},
})


def fail(status: int, message: str):
    asm.fail(status, message)


def _check(user: User, wi: WorkInstruction) -> None:
    asm._check_editor(user)
    if wi.status != "draft":
        fail(409, "只有草稿可以用 AI 草擬，已發行的請先開新版")
    if not wi.steps:
        fail(422, "請先建立步驟（可以從 3D 組立樹或 BOM 產生），再用 AI 草擬說明")


def _step_line(s: dict) -> str:
    parts = [f"步驟 {s['seq']}：{s['title'] or '（未命名）'}"]
    items = [f"{x['number']} {x['name']} × {x['qty']:g}".strip() for x in s["bom_items"]]
    if items or s["parts"]:
        parts.append("  零件：" + "；".join(items + ([s["parts"]] if s["parts"] else [])))
    if s["fasteners"]:
        parts.append("  螺絲：" + "；".join(f"{f['size']} {f['grade']} × {f['qty']}" + (f"，{f['torque']:g} N·m" if f["torque"] else "")
                                         for f in s["fasteners"]))
    if s["body"]:
        parts.append(f"  目前說明：{s['body']}")
    if s["caution"]:
        parts.append(f"  目前注意事項：{s['caution']}")
    return "\n".join(parts)


def build_parts(db: Session, wi: WorkInstruction) -> tuple[list[dict], list[dict], list[dict]]:
    from app.services.ai.related import collect, source_meta
    from app.services.knowledge import _source_text

    steps = [asm.step_out(s) for s in wi.steps]
    lines = asm.bom_lines(db, wi)
    doc_ids = sorted({wi.document_id} | {ln["document_id"] for ln in lines if ln.get("document_id")})
    hits = collect(db, doc_ids, [wi.document_id], limit=MAX_SOURCES, types=TYPES)
    sources = source_meta(hits)
    d = wi.document
    head = (f"作業指導書 {wi.number}：{wi.title}\n組立：{d.full_number} {d.title}\n"
            + ("BOM：\n" + "\n".join(f"- {ln['find_no']} {ln['number']} {ln['name']} × {ln['qty']:g} {ln['unit']}" for ln in lines)
               if lines else "BOM：（沒有）")
            + "\n\n目前步驟：\n" + "\n".join(_step_line(s) for s in steps))
    parts = [{"kind": "text", "text": head}]
    parts += [{"kind": "source", "title": f"[{s['n']}] {s['type_label']} {h.number} {h.title}".strip(),
               "text": _source_text(h)[:SOURCE_CHARS]} for s, h in zip(sources, hits)]
    if not hits:
        parts.append({"kind": "text", "text": "（這份組立與子件沒有相關的過去記錄，refs 請留空）"})
    parts.append({"kind": "text", "text": "請依上述內容草擬每一步的說明、注意事項、工具與治具、建議檢查項與共通注意事項，以 JSON 回覆。"})
    return parts, sources, steps


def _check_item(x: dict, n: int) -> dict | None:
    kind = x.get("kind") if x.get("kind") in asm.KINDS else "check"
    if kind == "torque":
        return None  # 扭力檢查項由螺絲自動產生
    raw = {"label": _s(x.get("label"), 100), "kind": kind, "unit": _s(x.get("unit"), 12), "key": f"a{n}"}
    if not raw["label"]:
        return None
    if kind == "measure":
        for k in ("nominal", "upper", "lower"):
            v = x.get(k)
            raw[k] = v if isinstance(v, (int, float)) and not isinstance(v, bool) else None
    try:
        return asm.clean_check(raw, n)
    except Exception:
        return asm.clean_check({"label": raw["label"], "kind": "check", "key": f"a{n}"}, n)


def clean(data, n_sources: int, steps: list[dict]) -> dict:
    d = data if isinstance(data, dict) else {}
    seqs = {s["seq"] for s in steps}
    out_steps, seen = [], set()
    for x in _items(d, "steps"):
        if not isinstance(x, dict):
            continue
        seq = x.get("seq")
        if not isinstance(seq, int) or seq not in seqs or seq in seen:
            continue
        seen.add(seq)
        checks = [c for c in (_check_item(c, i) for i, c in enumerate(x.get("checks") if isinstance(x.get("checks"), list) else [], 1)
                              if isinstance(c, dict)) if c][:10]
        out_steps.append({"seq": seq, "body": _s(x.get("body"), 2000), "caution": _s(x.get("caution"), 1000),
                          "tools": _s(x.get("tools"), 500), "checks": checks, "refs": _refs(x.get("refs"), n_sources)})
    notes = []
    for x in _items(d, "notes"):
        t = _s(x.get("text") if isinstance(x, dict) else x, 500)
        if t:
            notes.append({"text": t, "refs": _refs(x.get("refs") if isinstance(x, dict) else None, n_sources)})
    return {"steps": sorted(out_steps, key=lambda s: s["seq"]), "notes": notes[:10]}


def draft_out(r: WorkInstructionAiDraft | None) -> dict | None:
    if r is None:
        return None
    return {"id": r.id, "wi_id": r.wi_id, "status": r.status, "data": r.data, "sources": r.sources, "provider": r.provider,
            "model": r.model, "applied": r.applied, "created_by": r.created_by.display_name if r.created_by else "",
            "created_at": r.created_at.isoformat() if r.created_at else None}


def _save(db: Session, user: User, wi: WorkInstruction, data: dict, sources: list, provider: str, model: str) -> WorkInstructionAiDraft:
    for old in db.scalars(select(WorkInstructionAiDraft).where(WorkInstructionAiDraft.wi_id == wi.id,
                                                               WorkInstructionAiDraft.status == "draft")):
        old.status = "dismissed"
    r = WorkInstructionAiDraft(wi_id=wi.id, data=data, sources=sources, provider=provider, model=model, created_by_id=user.id)
    db.add(r)
    db.flush()
    audit.log(db, user, "wi_ai_draft", "work_instruction", wi.id, draft=r.id, steps=len(data["steps"]), manual=provider == "manual")
    db.commit()
    db.refresh(r)
    return r


def generate(db: Session, user: User, wi: WorkInstruction) -> dict:
    _check(user, wi)
    parts, sources, steps = build_parts(db, wi)
    try:
        result = run(db, user, "wi", SYSTEM, parts, schema=SCHEMA, max_tokens=8000, data=policy.FEATURE_DATA["wi"])
    except ManualPrompt as mp:
        from app.services.ai.qa import manual_payload

        return {"draft": None, "manual": manual_payload(mp, "wi_draft", target={"type": "work_instruction", "id": wi.id})}
    except AiError:
        db.commit()
        raise
    r = _save(db, user, wi, clean(result.data, len(sources), steps), sources, result.provider, result.model)
    return {"draft": draft_out(r), "manual": None}


def from_manual(db: Session, user: User, wi: WorkInstruction, data: dict) -> dict:
    _check(user, wi)
    _, sources, steps = build_parts(db, wi)
    r = _save(db, user, wi, clean(data, len(sources), steps), sources, "manual", "")
    return {"draft": draft_out(r), "manual": None}


def current(db: Session, user: User, wi: WorkInstruction) -> dict:
    asm._check_editor(user)
    r = db.scalar(select(WorkInstructionAiDraft).where(WorkInstructionAiDraft.wi_id == wi.id, WorkInstructionAiDraft.status == "draft")
                  .order_by(WorkInstructionAiDraft.id.desc()))
    return {"draft": draft_out(r)}


def get_draft(db: Session, did: int) -> WorkInstructionAiDraft:
    r = db.get(WorkInstructionAiDraft, did)
    if r is None:
        fail(404, "找不到 AI 草稿")
    return r


def apply(db: Session, user: User, r: WorkInstructionAiDraft, take: dict) -> dict:
    """take：{"steps": {"<seq>": ["body","caution","tools","checks"]}, "notes": [索引]}。說明、注意事項、工具取代原內容，
    檢查項接在原有檢查項後面，共通注意事項接在指導書備註後面。"""
    asm._check_editor(user)
    if r.status != "draft":
        fail(409, "這份 AI 草稿已處理過")
    wi = asm.load_wi(db, r.wi_id)
    asm._check_draft(wi)
    take = take if isinstance(take, dict) else {}
    pick = take.get("steps") if isinstance(take.get("steps"), dict) else {}
    by_seq = {s["seq"]: s for s in r.data.get("steps") or []}
    changed: dict[int, list[str]] = {}
    for st in wi.steps:
        fields = pick.get(str(st.seq)) or pick.get(st.seq) or []
        fields = [f for f in fields if f in STEP_FIELDS] if isinstance(fields, list) else []
        ai = by_seq.get(st.seq)
        if not ai or not fields:
            continue
        for f in ("body", "caution", "tools"):
            if f in fields:
                setattr(st, f, ai[f])
        if "checks" in fields and ai["checks"]:
            checks = [dict(c) for c in st.checks or []]
            keys = {c["key"] for c in checks}
            for c in ai["checks"]:
                if len(checks) >= asm.MAX_CHECKS:
                    break
                c = dict(c)
                n = len(checks) + 1
                while f"a{n}" in keys:
                    n += 1
                c["key"] = f"a{n}"
                keys.add(c["key"])
                checks.append(c)
            st.checks = checks
        changed[st.seq] = fields
    notes = r.data.get("notes") or []
    idx = [i for i in (take.get("notes") or []) if isinstance(i, int) and 0 <= i < len(notes)]
    if idx:
        add = "\n".join(f"・{notes[i]['text']}" for i in idx)
        wi.note = ((wi.note + "\n") if wi.note else "") + add
        wi.note = wi.note[:4000]
    if not changed and not idx:
        fail(422, "請勾選要套用的內容")
    wi.updated_at = utcnow()
    r.status, r.applied = "applied", {"steps": {str(k): v for k, v in changed.items()}, "notes": idx, "by": user.display_name,
                                      "at": utcnow().isoformat()}
    audit.log(db, user, "wi_ai_apply", "work_instruction", wi.id, draft=r.id, steps=sorted(changed), notes=len(idx))
    db.commit()
    return {"draft": draft_out(r)}


def dismiss(db: Session, user: User, r: WorkInstructionAiDraft) -> dict:
    asm._check_editor(user)
    if r.status != "draft":
        fail(409, "這份 AI 草稿已處理過")
    r.status = "dismissed"
    db.commit()
    return {"draft": draft_out(r)}

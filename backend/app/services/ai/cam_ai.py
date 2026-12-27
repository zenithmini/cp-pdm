"""P88 凸輪案例 AI 經驗彙整：AI 讀案例參數與相關記錄（8D、現場回報、試作問題、設計經驗、ECN），
草擬經驗摘要、判定建議、主要問題與設計檢查重點；結果存成草稿，人工勾選套用後才寫入案例。

出處只能引用提供給 AI 的記錄編號；回應一律經過 clean() 檢查（判定、出處範圍、長度與筆數）。
另提供「新設計檢查清單」：合併相似案例的檢查重點與未結案問題，可選擇再請 AI 整併。
"""

from __future__ import annotations

import io
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import CalcRun, CamCase, CamCaseReview, User, utcnow
from app.services import audit, cam_cases
from app.services.ai import policy
from app.services.ai.providers import AiError, ManualPrompt
from app.services.ai.run import obj, run

MAX_SOURCES = 30
SOURCE_CHARS = 2000
MAX_ISSUES = 8
MAX_CHECKS = 10
MAX_CASE_CHECKS = 30
CHECK_CHARS = 300
MERGE_MAX = 15
CHECKLIST_MAX_CASES = 8

SYSTEM = (
    "你是滾齒凸輪轉台（四軸、五軸）與搖擺頭的機械設計審查助理，使用繁體中文與台灣用語。"
    "使用者會提供一個滾齒凸輪設計案例的參數，以及這個設計的圖面與機種後來出過的問題記錄（編號 [1]、[2]…）。"
    "請只根據這些內容整理經驗，不要編造數值或記錄裡沒有的事。"
    "summary：300 字內的經驗摘要，說明這個設計出過什麼問題、原因與後來怎麼改；沒有問題時說明目前狀況。"
    "verdict：只能是 good（良好）、issue（有問題）或 unknown（資料不足）；verdict_reason 用一兩句說明理由。"
    "key_issues：主要問題（最多 8 項），每項寫問題、原因、對策，refs 填引用的記錄編號（整數）。"
    "checks：新設計時可以檢查的具體項目（最多 10 項），例如「預壓設定依中心距實測調整，並記錄調整量」，"
    "每項的 refs 填依據的記錄編號；沒有記錄依據的項目不要寫。"
)

SYSTEM_MERGE = (
    "你是滾齒凸輪轉台與搖擺頭的設計審查助理，使用繁體中文與台灣用語。"
    "使用者會提供從多個相似設計案例收集的設計檢查重點（編號 [1]、[2]…）。"
    "請把意思相同或重疊的項目整併，整理成 15 項以內、可直接拿來檢查新設計的清單；"
    "每項的 refs 填它整併自哪些原條目編號（整數）。不要加入原條目沒有的內容。"
)

REFS = {"type": "array", "items": {"type": "integer"}, "description": "引用的記錄編號"}
SCHEMA = obj({
    "summary": {"type": "string", "description": "經驗摘要（300 字內）"},
    "verdict": {"type": "string", "enum": ["good", "issue", "unknown"], "description": "判定"},
    "verdict_reason": {"type": "string", "description": "判定理由"},
    "key_issues": {"type": "array", "items": obj({
        "issue": {"type": "string", "description": "問題"},
        "cause": {"type": "string", "description": "原因"},
        "countermeasure": {"type": "string", "description": "對策"},
        "refs": REFS,
    })},
    "checks": {"type": "array", "items": obj({"text": {"type": "string", "description": "檢查項目"}, "refs": REFS})},
})
SCHEMA_MERGE = obj({"items": {"type": "array", "items": obj({"text": {"type": "string", "description": "檢查項目"}, "refs": REFS})}})


def fail(status: int, message: str):
    cam_cases.fail(status, message)


# ---------------------------------------------------------------- 輸入組成


def _case_text(db: Session, c: CamCase) -> str:
    lines = [f"凸輪案例 {c.number} {c.title}", f"型式：{cam_cases.CAM_TYPES.get(c.cam_type, c.cam_type)}",
             f"軸：{cam_cases.AXES.get(c.axis, c.axis)}", f"狀態：{cam_cases.STATUS.get(c.status, c.status)}"]
    if c.model_document:
        lines.append(f"機種：{c.model_document.full_number} {c.model_document.title}")
    for k, label, unit, _ in cam_cases.FIELDS:
        v = getattr(c, k)
        if v not in (None, ""):
            lines.append(f"{label}：{cam_cases._num(v) if not isinstance(v, str) else v}{(' ' + unit) if unit else ''}")
    if c.acc_design is not None and c.acc_measured is not None:
        lines.append(f"分度精度：設計 {c.acc_design:g}″，實測 {c.acc_measured:g}″（{'超過設計值' if c.acc_measured > c.acc_design else '符合'}）")
    lines.append(f"目前判定：{cam_cases.VERDICT.get(c.verdict, c.verdict)}")
    if c.summary:
        lines.append(f"目前經驗摘要：{c.summary}")
    calc_ids = [x.ref_id for x in c.links if x.kind == "calc"]
    if calc_ids:
        from app.services.mech_calc import TOOLS

        lines.append("連結的計算紀錄：")
        for r in db.scalars(select(CalcRun).where(CalcRun.id.in_(calc_ids)).order_by(CalcRun.id)):
            ng = [x["name"] for x in r.checks or [] if not x.get("ok")]
            lines.append(f"- {r.number} {TOOLS.get(r.tool, {}).get('label', r.tool)}：{'全部通過' if r.ok else '不通過：' + '、'.join(ng)}")
    return "\n".join(lines)


def collect(db: Session, c: CamCase) -> list:
    """相關記錄（Hit），未結案優先、同狀態依來源順序與新到舊；最多 MAX_SOURCES 筆。"""
    from app.services.knowledge import ADAPTERS, Filters

    doc_ids = [x.ref_id for x in c.links if x.kind == "document"]
    if c.model_document_id:
        doc_ids.append(c.model_document_id)
    ids = cam_cases._issue_ids(db, doc_ids, [c.model_document_id] if c.model_document_id else [])
    hits = []
    for i, t in enumerate(cam_cases.ISSUE_TYPES):
        for h in ADAPTERS[t](db, Filters([], ids=ids[t])) if ids[t] else []:
            hits.append((i, h))
    hits.sort(key=lambda x: (not x[1].is_open, x[0], -(x[1].date.toordinal() if x[1].date else 0), -x[1].id))
    return [h for _, h in hits[:MAX_SOURCES]]


def _source_meta(hits: list) -> list[dict]:
    return [{"n": i + 1, "type": h.type, "type_label": cam_cases.ISSUE_LABEL.get(h.type, h.type), "id": h.id, "number": h.number,
             "title": h.title, "link": h.link, "is_open": bool(h.is_open)} for i, h in enumerate(hits)]


def build_parts(db: Session, c: CamCase) -> tuple[list[dict], list[dict]]:
    from app.services.knowledge import _source_text

    hits = collect(db, c)
    if not hits and not c.summary:
        fail(422, "沒有可彙整的記錄：這個案例的圖面與機種還沒有相關問題，也沒有經驗摘要")
    parts = [{"kind": "text", "text": _case_text(db, c)}]
    parts += [{"kind": "source", "title": f"[{i + 1}] {cam_cases.ISSUE_LABEL.get(h.type, h.type)} {h.number} {h.title}".strip(),
               "text": _source_text(h)[:SOURCE_CHARS]} for i, h in enumerate(hits)]
    parts.append({"kind": "text", "text": "請依上述案例與記錄整理經驗摘要、判定建議、主要問題與設計檢查重點，以 JSON 回覆。"})
    return parts, _source_meta(hits)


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


def clean(data, n_sources: int) -> dict:
    d = data if isinstance(data, dict) else {}
    verdict = d.get("verdict") if d.get("verdict") in cam_cases.VERDICT else "unknown"
    issues = []
    for x in d.get("key_issues") if isinstance(d.get("key_issues"), list) else []:
        if not isinstance(x, dict):
            continue
        it = {"issue": _s(x.get("issue"), 200), "cause": _s(x.get("cause"), 300), "countermeasure": _s(x.get("countermeasure"), 300),
              "refs": _refs(x.get("refs"), n_sources)}
        if it["issue"]:
            issues.append(it)
    checks = []
    for x in d.get("checks") if isinstance(d.get("checks"), list) else []:
        text = _s(x.get("text"), CHECK_CHARS) if isinstance(x, dict) else _s(x, CHECK_CHARS)
        if text and text not in [c["text"] for c in checks]:
            checks.append({"text": text, "refs": _refs(x.get("refs"), n_sources) if isinstance(x, dict) else []})
    return {"summary": _s(d.get("summary"), 1000), "verdict": verdict, "verdict_reason": _s(d.get("verdict_reason"), 300),
            "key_issues": issues[:MAX_ISSUES], "checks": checks[:MAX_CHECKS]}


# ---------------------------------------------------------------- 草稿


def review_out(r: CamCaseReview | None) -> dict | None:
    if r is None:
        return None
    return {"id": r.id, "case_id": r.case_id, "status": r.status, "data": r.data, "sources": r.sources, "provider": r.provider,
            "model": r.model, "applied": r.applied, "created_by": r.created_by.display_name if r.created_by else "",
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "decided_by": r.decided_by.display_name if r.decided_by else "",
            "decided_at": r.decided_at.isoformat() if r.decided_at else None}


def _save(db: Session, user: User, c: CamCase, data: dict, sources: list[dict], provider: str, model: str, manual: bool) -> CamCaseReview:
    for old in db.scalars(select(CamCaseReview).where(CamCaseReview.case_id == c.id, CamCaseReview.status == "draft")):
        old.status, old.decided_by_id, old.decided_at = "dismissed", user.id, utcnow()
    r = CamCaseReview(case_id=c.id, data=data, sources=sources, provider=provider, model=model, status="draft", created_by_id=user.id)
    db.add(r)
    db.flush()
    audit.log(db, user, "cam_case_ai_review", "cam_case", c.id, number=c.number, review=r.id, sources=len(sources), manual=manual)
    db.commit()
    db.refresh(r)
    return r


def review(db: Session, user: User, c: CamCase) -> dict:
    cam_cases._editor(user)
    parts, sources = build_parts(db, c)
    try:
        result = run(db, user, "cam", SYSTEM, parts, schema=SCHEMA, max_tokens=4000, data=policy.FEATURE_DATA["cam"])
    except ManualPrompt as m:
        from app.services.ai.qa import manual_payload

        return {"review": None, "manual": manual_payload(m, "cam_review", target={"type": "cam_case", "id": c.id})}
    except AiError:
        db.commit()
        raise
    data = clean(result.data, len(sources))
    r = _save(db, user, c, data, sources, result.provider, result.model, manual=False)
    return {"review": review_out(r), "manual": None}


def from_manual(db: Session, user: User, c: CamCase, data: dict) -> dict:
    cam_cases._editor(user)
    hits = collect(db, c)
    sources = _source_meta(hits)
    r = _save(db, user, c, clean(data, len(sources)), sources, "manual", "", manual=True)
    return {"review": review_out(r), "manual": None}


def current(db: Session, c: CamCase) -> dict:
    rows = list(db.scalars(select(CamCaseReview).where(CamCaseReview.case_id == c.id).order_by(CamCaseReview.id.desc()).limit(6)))
    draft = next((r for r in rows if r.status == "draft"), None)
    return {"draft": review_out(draft), "history": [review_out(r) for r in rows if r.status != "draft"][:5]}


def get_review(db: Session, rid: int) -> CamCaseReview:
    r = db.get(CamCaseReview, rid)
    if r is None:
        fail(404, "找不到 AI 彙整草稿")
    return r


def _ref_meta(sources: list[dict], refs: list[int]) -> list[dict]:
    by_n = {s["n"]: s for s in sources}
    return [{"type": by_n[n]["type"], "id": by_n[n]["id"], "number": by_n[n]["number"], "link": by_n[n]["link"]} for n in refs if n in by_n]


def apply(db: Session, user: User, r: CamCaseReview, take: dict) -> dict:
    """take：summary（True 或修改後文字）、verdict（bool）、checks（[{i, text?}]）。"""
    cam_cases._editor(user)
    if r.status != "draft":
        fail(409, "這份 AI 彙整已處理過")
    c = cam_cases.get(db, r.case_id)
    done: dict = {}
    s = take.get("summary")
    if s:
        text = (s if isinstance(s, str) else r.data.get("summary", "")).strip()
        if text:
            c.summary = text[:5000]
            done["summary"] = True
    if take.get("verdict") and r.data.get("verdict") in cam_cases.VERDICT:
        c.verdict = r.data["verdict"]
        done["verdict"] = c.verdict
    items = r.data.get("checks") or []
    existing = list(c.checks or [])
    have = {x.get("text") for x in existing}
    added = 0
    for t in take.get("checks") or []:
        i = t.get("i") if isinstance(t, dict) else t
        if not isinstance(i, int) or not 0 <= i < len(items):
            fail(422, "勾選的檢查重點不正確")
        text = _s(t.get("text") if isinstance(t, dict) and t.get("text") else items[i]["text"], CHECK_CHARS)
        if not text or text in have:
            continue
        if len(existing) >= MAX_CASE_CHECKS:
            fail(422, f"每個案例最多 {MAX_CASE_CHECKS} 條檢查重點")
        existing.append({"id": uuid.uuid4().hex[:12], "text": text, "refs": _ref_meta(r.sources, items[i].get("refs") or []), "source": "ai"})
        have.add(text)
        added += 1
    if added:
        c.checks = existing
    done["checks"] = added
    r.status, r.applied, r.decided_by_id, r.decided_at = "applied", done, user.id, utcnow()
    audit.log(db, user, "cam_case_ai_apply", "cam_case", c.id, number=c.number, review=r.id, **done)
    db.commit()
    db.refresh(r)
    return {"review": review_out(r), "case": cam_cases.out(cam_cases.get(db, c.id))}


def dismiss(db: Session, user: User, r: CamCaseReview) -> dict:
    cam_cases._editor(user)
    if r.status != "draft":
        fail(409, "這份 AI 彙整已處理過")
    r.status, r.decided_by_id, r.decided_at = "dismissed", user.id, utcnow()
    audit.log(db, user, "cam_case_ai_dismiss", "cam_case", r.case_id, review=r.id)
    db.commit()
    db.refresh(r)
    return review_out(r)


def clean_checks(raw, old: list) -> list[dict]:
    """案例 PUT 的 checks：保留原有 id 與出處；新條目 source=manual。"""
    if not isinstance(raw, list):
        fail(422, "檢查重點格式不正確")
    if len(raw) > MAX_CASE_CHECKS:
        fail(422, f"每個案例最多 {MAX_CASE_CHECKS} 條檢查重點")
    by_id = {x.get("id"): x for x in old or []}
    out, seen = [], set()
    for x in raw:
        text = _s(x.get("text") if isinstance(x, dict) else x, 10_000)
        if len(text) > CHECK_CHARS:
            fail(422, f"檢查重點每條最多 {CHECK_CHARS} 字")
        if not text or text in seen:
            continue
        seen.add(text)
        prev = by_id.get(x.get("id")) if isinstance(x, dict) else None
        if prev:
            out.append({**prev, "text": text})
        else:
            out.append({"id": uuid.uuid4().hex[:12], "text": text, "refs": [], "source": "manual"})
    return out


# ---------------------------------------------------------------- 新設計檢查清單


def _merged(db: Session, ids: list[int]) -> tuple[list[CamCase], list[dict], list[dict]]:
    ids = list(dict.fromkeys(ids))
    if not 1 <= len(ids) <= CHECKLIST_MAX_CASES:
        fail(422, f"請選 1～{CHECKLIST_MAX_CASES} 個案例")
    cases = list(db.scalars(select(CamCase).where(CamCase.id.in_(ids)).options(*cam_cases._opts())))
    if len(cases) != len(ids):
        fail(404, "找不到凸輪案例")
    cases.sort(key=lambda c: ids.index(c.id))
    items: dict[str, dict] = {}
    for c in cases:
        for x in c.checks or []:
            key = " ".join((x.get("text") or "").split())
            if not key:
                continue
            it = items.setdefault(key, {"text": x["text"], "cases": [], "refs": [], "issue": False})
            if c.number not in [k["number"] for k in it["cases"]]:
                it["cases"].append({"id": c.id, "number": c.number, "title": c.title, "verdict": c.verdict,
                                    "verdict_label": cam_cases.VERDICT.get(c.verdict, c.verdict)})
            it["issue"] = it["issue"] or c.verdict == "issue"
            for ref in x.get("refs") or []:
                if ref not in it["refs"]:
                    it["refs"].append(ref)
    rows = sorted(items.values(), key=lambda it: (not it["issue"], -len(it["cases"])))
    rows = [{"n": i + 1, **it} for i, it in enumerate(rows)]
    open_issues = []
    for c in cases:
        rel = cam_cases.related(db, c, top=50)
        for g in rel["groups"]:
            for it in g["items"]:
                if it["is_open"] and (g["type"], it["id"]) not in [(o["type"], o["id"]) for o in open_issues]:
                    open_issues.append({"type": g["type"], "type_label": g["label"], **it, "case": c.number})
    return cases, rows, open_issues


def checklist(db: Session, user: User, ids: list[int], ai: bool = False) -> dict:
    cases, rows, open_issues = _merged(db, ids)
    res = {"cases": [{"id": c.id, "number": c.number, "title": c.title, "verdict": c.verdict,
                      "verdict_label": cam_cases.VERDICT.get(c.verdict, c.verdict)} for c in cases],
           "items": rows, "open_issues": open_issues, "merged": None, "manual": None, "note": ""}
    if not ai:
        return res
    if not rows:
        res["note"] = "這些案例還沒有設計檢查重點，無法整併"
        return res
    parts = [{"kind": "source", "title": f"[{r['n']}] " + "、".join(k["number"] for k in r["cases"]), "text": r["text"]} for r in rows]
    parts.append({"kind": "text", "text": "請整併上述檢查重點，以 JSON 回覆。"})
    try:
        result = run(db, user, "cam", SYSTEM_MERGE, parts, schema=SCHEMA_MERGE, max_tokens=3000, data=["design"])
    except ManualPrompt as m:
        from app.services.ai.qa import manual_payload

        res["manual"] = manual_payload(m, "cam_merge")
        return res
    except AiError as e:
        db.commit()
        res["note"] = f"AI 整併失敗（{e.message}），以下是未整併的清單"
        return res
    db.commit()
    merged = []
    for x in (result.data or {}).get("items") or []:
        if not isinstance(x, dict):
            continue
        text = _s(x.get("text"), CHECK_CHARS)
        if text and text not in [m["text"] for m in merged]:
            merged.append({"text": text, "refs": _refs(x.get("refs"), len(rows))})
    res["merged"] = merged[:MERGE_MAX]
    if not res["merged"]:
        res["note"] = "AI 沒有回傳整併結果，以下是未整併的清單"
    return res


def checklist_xlsx(db: Session, user: User, ids: list[int]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font

    cases, rows, open_issues = _merged(db, ids)
    wb = Workbook()
    ws = wb.active
    ws.title = "設計檢查重點"
    ws.append(["#", "檢查項目", "來自案例", "判定", "出處", "確認"])
    for r in rows:
        ws.append([r["n"], r["text"], "、".join(k["number"] for k in r["cases"]),
                   "、".join(sorted({k["verdict_label"] for k in r["cases"]})), "、".join(x.get("number", "") for x in r["refs"]), ""])
    ws2 = wb.create_sheet("未結案問題")
    ws2.append(["類型", "編號", "標題", "狀態", "案例"])
    for o in open_issues:
        ws2.append([o["type_label"], o["number"], o["title"], o["status_label"], o["case"]])
    for sh, widths in ((ws, (5, 60, 24, 12, 30, 8)), (ws2, (14, 16, 40, 12, 12))):
        for cell in sh[1]:
            cell.font = Font(bold=True)
        for i, w in enumerate(widths):
            sh.column_dimensions[chr(65 + i)].width = w
    for row in ws.iter_rows(min_row=2, min_col=2, max_col=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

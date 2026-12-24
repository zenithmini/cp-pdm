"""圖面發行前逐份自檢（P39）。

- 每份文件一張自檢表，對應最新版本；項目來自適用的送審檢查表（P32），依出現條件過濾
  （料號的熱處理、表面處理、材質，文件有沒有 BOM，圖框檢查有沒有錯誤或警告）
- 每項判定：符合／不適用（要寫原因）／待修正；全部符合或不適用才能完成
- 版本更新或檢查表增減項目時要「更新項目」：判定依 key 保留，狀態回到填寫中
- 送審（含退回後重新送出）時，每份有適用項目的文件都要完成自檢；設定為只提示時不擋
- 審核中，目前關卡的審核人可以逐項確認或打回；退回送審人時，被打回的項目清空要重新填寫
"""

import io

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    BomLine,
    Checklist,
    DocState,
    DocType,
    Document,
    Item,
    ReviewKind,
    ReviewRequest,
    ReviewStatus,
    Role,
    SelfCheck,
    SelfCheckItem,
    User,
    utcnow,
)
from app.services import audit, lessons, pdf_brand
from app.services.notify import notify
from app.services.versioning import VersioningError

RESULTS = {"ok": "符合", "na": "不適用", "fix": "待修正"}
STATUS = {"todo": "未開始", "draft": "填寫中", "done": "已完成", "rejected": "有打回"}
EXCLUDED_TYPES = (DocType.catalog,)


def fail(status: int, message: str):
    raise VersioningError(status, message)


def enabled(db: Session) -> bool:
    cfg = lessons.get_config(db)
    return cfg["enabled"] and cfg["self_check"]


# ---------------------------------------------------------------- 適用項目


def _context(db: Session, doc: Document) -> dict:
    from app.services import titleblock

    v = doc.latest_version
    item = db.scalar(select(Item).where(Item.number == doc.doc_number)) if doc.doc_number else None
    bom = db.scalar(select(func.count(BomLine.id)).where(BomLine.version_id == v.id)) if v else 0
    tb = titleblock.summary(v) if v else None
    return {"item": item, "bom": bom or 0, "titleblock": tb}


def _condition(cond: str, ctx: dict) -> tuple[bool, str]:
    """(是否出現, 目前資料提示)"""
    it, tb = ctx["item"], ctx["titleblock"]
    if cond == "heat_treatment":
        v = it.heat_treatment if it else ""
        return bool(v), f"料號熱處理：{v}" if v else ""
    if cond == "surface_treatment":
        v = it.surface_treatment if it else ""
        return bool(v), f"料號表面處理：{v}" if v else ""
    if cond == "material":
        v = (it.material if it else "") or ""
        return bool(v), f"料號材質：{v}" if v else ""
    if cond == "assembly":
        return ctx["bom"] > 0, f"BOM {ctx['bom']} 行" if ctx["bom"] else ""
    if cond == "titleblock_issue":
        n = (tb["errors"] + tb["warnings"]) if tb else 0
        return n > 0, ("圖框檢查：" + "；".join(tb["messages"][:3])) if n else ""
    return True, ""


def items_for(db: Session, doc: Document, ctx: dict | None = None) -> list[dict]:
    """這份文件現在適用的自檢項目（依檢查表名稱、項目順序）。"""
    if doc.doc_type in EXCLUDED_TYPES:
        return []
    ctx = ctx or _context(db, doc)
    cats = lessons._ancestors(db, doc.category_id, {})
    out = []
    checklists = db.scalars(select(Checklist).where(Checklist.is_active.is_(True)).options(selectinload(Checklist.items))
                            .order_by(Checklist.name)).all()
    for c in checklists:
        if not c.items or not lessons._matches(c, doc, cats):
            continue
        for i in c.items:
            show, data = _condition(i.condition or "", ctx)
            if show:
                out.append({"key": f"c:{i.id}", "checklist_id": c.id, "checklist_item_id": i.id, "group": c.name[:100],
                            "text": i.text, "hint": i.hint or "", "sort": len(out), "data": data})
    return out


# ---------------------------------------------------------------- 載入與輸出


def _options():
    return (
        selectinload(SelfCheck.document).selectinload(Document.versions),
        selectinload(SelfCheck.document).selectinload(Document.project),
        selectinload(SelfCheck.items).selectinload(SelfCheckItem.reviewed_by),
        selectinload(SelfCheck.completed_by),
        selectinload(SelfCheck.created_by),
        selectinload(SelfCheck.review_request),
    )


def load(db: Session, sid: int) -> SelfCheck:
    sc = db.scalar(select(SelfCheck).where(SelfCheck.id == sid).options(*_options()))
    if not sc:
        fail(404, "找不到自檢表")
    return sc


def get_for(db: Session, doc_id: int) -> SelfCheck | None:
    return db.scalar(select(SelfCheck).where(SelfCheck.document_id == doc_id).options(*_options()))


def _user(u: User | None) -> dict | None:
    return {"id": u.id, "display_name": u.display_name} if u else None


def counts(sc: SelfCheck) -> dict:
    res = [i.result for i in sc.items]
    return {"total": len(res), "ok": res.count("ok"), "na": res.count("na"), "fix": res.count("fix"), "blank": res.count(""),
            "rejected": sum(1 for i in sc.items if i.review_status == "rejected"),
            "rejected_open": sum(1 for i in sc.items if i.review_status == "rejected" and not i.result)}


def state(db: Session, doc: Document, sc: SelfCheck | None, current: list[dict] | None = None) -> dict:
    """自檢表與目前適用項目的比較：版本是否過期、項目是否需要更新、目前狀態。"""
    current = items_for(db, doc) if current is None else current
    latest = doc.latest_version
    stale = bool(sc and latest and sc.version_id != latest.id)
    changed = bool(sc and {i["key"] for i in current} != {i.key for i in sc.items})
    if not sc:
        key = "todo" if current else ""
    elif any(i.review_status == "rejected" and not i.result for i in sc.items):
        key = "rejected"
    elif sc.status == "done" and not stale and not changed:
        key = "done"
    else:
        key = "draft"
    return {"applicable": bool(current) or bool(sc), "stale": stale, "changed": changed, "needs_sync": stale or changed,
            "key": key, "label": STATUS.get(key, ""), "complete": key == "done"}


def item_out(i: SelfCheckItem, data: str = "") -> dict:
    return {"id": i.id, "key": i.key, "group": i.group, "text": i.text, "hint": i.hint, "data": data, "result": i.result,
            "note": i.note, "review_status": i.review_status, "review_note": i.review_note, "reviewed_by": _user(i.reviewed_by),
            "reviewed_at": i.reviewed_at.isoformat() if i.reviewed_at else None, "rejected_count": i.rejected_count}


def sc_out(db: Session, sc: SelfCheck, user: User | None = None, current: list[dict] | None = None) -> dict:
    d = sc.document
    current = items_for(db, d) if current is None else current
    st = state(db, d, sc, current)
    data = {i["key"]: i["data"] for i in current}
    v = sc.version
    out = {
        "id": sc.id,
        "document": {"id": d.id, "doc_number": d.doc_number, "full_number": d.full_number, "title": d.title,
                     "doc_type": d.doc_type.value, "state": d.state.value},
        "project": {"id": d.project.id, "code": d.project.code, "name": d.project.name} if d.project else None,
        "version": {"id": v.id, "label": v.label, "revision": v.revision} if v else None,
        "latest_version": {"id": d.latest_version.id, "label": d.latest_version.label} if d.latest_version else None,
        "status": sc.status,
        **{k: st[k] for k in ("stale", "changed", "needs_sync")},
        "state": st["key"],
        "state_label": st["label"],
        "counts": counts(sc),
        "completed_by": _user(sc.completed_by),
        "completed_at": sc.completed_at.isoformat() if sc.completed_at else None,
        "review": {"id": sc.review_request.id, "number": sc.review_request.number, "status": sc.review_request.status.value}
        if sc.review_request else None,
        "created_by": _user(sc.created_by),
        "updated_at": sc.updated_at.isoformat() if sc.updated_at else None,
        "items": [item_out(i, data.get(i.key, "")) for i in sc.items],
    }
    if user is not None:
        editor = user.role in (Role.admin, Role.engineer)
        out["can_edit"] = editor and sc.status == "draft" and d.state != DocState.obsolete
        out["can_reopen"] = editor and sc.status == "done"
        out["can_sync"] = editor
    return out


def for_document(db: Session, doc: Document, user: User) -> dict:
    current = items_for(db, doc)
    sc = get_for(db, doc.id)
    st = state(db, doc, sc, current)
    return {
        "enabled": enabled(db),
        "applicable": st["applicable"],
        "state": st["key"],
        "state_label": st["label"],
        "preview": current if not sc else [],
        "self_check": sc_out(db, sc, user, current) if sc else None,
        "can_start": not sc and bool(current) and user.role in (Role.admin, Role.engineer) and doc.state != DocState.obsolete,
    }


# ---------------------------------------------------------------- 填寫


def _require_editor(user: User) -> None:
    if user.role not in (Role.admin, Role.engineer):
        fail(403, "只有工程師以上可以填寫自檢表")


def _build(sc: SelfCheck, current: list[dict]) -> None:
    keep = {i.key: i for i in sc.items}
    rows = []
    for c in current:
        it = keep.pop(c["key"], None) or SelfCheckItem(key=c["key"])
        it.checklist_id, it.checklist_item_id = c["checklist_id"], c["checklist_item_id"]
        it.group, it.text, it.hint, it.sort = c["group"], c["text"], c["hint"], c["sort"]
        rows.append(it)
    sc.items = rows


def start(db: Session, doc: Document, user: User) -> SelfCheck:
    _require_editor(user)
    if doc.state == DocState.obsolete:
        fail(409, "文件已作廢")
    if get_for(db, doc.id):
        fail(409, "這份文件已經有自檢表")
    current = items_for(db, doc)
    if not current:
        fail(422, "這份文件沒有適用的檢查項目")
    sc = SelfCheck(document=doc, version=doc.latest_version, status="draft", created_by_id=user.id)
    db.add(sc)
    _build(sc, current)
    db.flush()
    audit.log(db, user, "sc_start", "self_check", sc.id, document=doc.full_number, items=len(current))
    return sc


def sync(db: Session, sc: SelfCheck, user: User) -> None:
    _require_editor(user)
    d = sc.document
    current = items_for(db, d)
    st = state(db, d, sc, current)
    before = {i.key for i in sc.items}
    _build(sc, current)
    if st["stale"]:
        sc.version = d.latest_version
    if st["needs_sync"] and sc.status == "done":
        sc.status, sc.completed_by_id, sc.completed_at = "draft", None, None
    db.flush()
    after = {i["key"] for i in current}
    audit.log(db, user, "sc_sync", "self_check", sc.id, document=d.full_number, added=len(after - before) or None,
              removed=len(before - after) or None, version=d.latest_version.label if st["stale"] else None)


def save(db: Session, sc: SelfCheck, user: User, rows: list[dict]) -> None:
    _require_editor(user)
    if sc.status != "draft":
        fail(409, "自檢表已完成，請先重新開啟")
    if state(db, sc.document, sc)["needs_sync"]:
        fail(409, "文件版本或檢查項目已更新，請先按「更新項目」")
    by_id = {i.id: i for i in sc.items}
    for r in rows or []:
        it = by_id.get(r.get("id"))
        if not it:
            fail(404, "找不到自檢項目")
        result = r.get("result") or ""
        if result not in ("", *RESULTS):
            fail(422, "判定只能是符合、不適用或待修正")
        note = (r.get("note") or "").strip()
        if result == "na" and not note:
            fail(422, f"「{it.text[:30]}」選不適用時請寫原因")
        it.result, it.note = result, note
    db.flush()
    c = counts(sc)
    audit.log(db, user, "sc_save", "self_check", sc.id, document=sc.document.full_number, ok=c["ok"], na=c["na"], fix=c["fix"])


def complete(db: Session, sc: SelfCheck, user: User) -> None:
    _require_editor(user)
    if sc.status != "draft":
        fail(409, "自檢表已經完成")
    if state(db, sc.document, sc)["needs_sync"]:
        fail(409, "文件版本或檢查項目已更新，請先按「更新項目」")
    todo = [i for i in sc.items if i.result not in ("ok", "na")]
    if todo:
        fix = [i for i in todo if i.result == "fix"]
        head = f"還有 {len(fix)} 項待修正" if fix else f"還有 {len(todo)} 項未填"
        fail(422, f"{head}：" + "、".join(i.text[:20] for i in todo[:3]))
    sc.status, sc.completed_by_id, sc.completed_at = "done", user.id, utcnow()
    db.flush()
    db.refresh(sc)
    audit.log(db, user, "sc_complete", "self_check", sc.id, document=sc.document.full_number, version=sc.version.label if sc.version else None)


def reopen(db: Session, sc: SelfCheck, user: User) -> None:
    _require_editor(user)
    if sc.status != "done":
        fail(409, "自檢表尚未完成")
    sc.status, sc.completed_by_id, sc.completed_at = "draft", None, None
    db.flush()
    audit.log(db, user, "sc_reopen", "self_check", sc.id, document=sc.document.full_number)


# ---------------------------------------------------------------- 送審


def precheck(db: Session, docs: list[Document]) -> dict:
    """送審視窗與送審檢查：每份文件的自檢狀態。"""
    cfg = lessons.get_config(db)
    on = cfg["enabled"] and cfg["self_check"]
    rows = []
    if on:
        for d in docs:
            current = items_for(db, d)
            sc = get_for(db, d.id)
            if not current and not sc:
                continue
            st = state(db, d, sc, current)
            rows.append({"document_id": d.id, "full_number": d.full_number, "title": d.title, "state": st["key"],
                         "state_label": st["label"], "complete": st["complete"], "needs_sync": st["needs_sync"],
                         "self_check_id": sc.id if sc else None, "counts": counts(sc) if sc else None})
    return {"enabled": on, "enforce": cfg["enforce"], "items": rows, "missing": sum(1 for r in rows if not r["complete"])}


def submit_guard(db: Session, docs: list[Document]) -> None:
    p = precheck(db, docs)
    if not p["enabled"] or not p["enforce"]:
        return
    missing = [r for r in p["items"] if not r["complete"]]
    if missing:
        names = "、".join(f"{r['full_number']}（{r['state_label'] if not r['needs_sync'] else '需更新項目'}）" for r in missing[:5])
        fail(422, f"{len(missing)} 份文件尚未完成自檢：{names}")


def on_submitted(db: Session, req: ReviewRequest) -> None:
    if req.kind != ReviewKind.release:
        return
    for item in req.items:
        sc = get_for(db, item.document_id)
        if sc:
            sc.review_request_id = req.id
    db.flush()


def on_returned(db: Session, req: ReviewRequest, user: User) -> None:
    """退回送審人修改：被打回的項目清空，自檢表回到填寫中。"""
    if req.kind != ReviewKind.release:
        return
    for item in req.items:
        sc = get_for(db, item.document_id)
        if not sc or sc.review_request_id != req.id:
            continue
        rejected = [i for i in sc.items if i.review_status == "rejected"]
        if not rejected:
            continue
        for i in rejected:
            i.result = ""
        sc.status, sc.completed_by_id, sc.completed_at = "draft", None, None
        audit.log(db, user, "sc_reopen", "self_check", sc.id, document=sc.document.full_number, review=req.number,
                  rejected=len(rejected))
    db.flush()


def _can_review(db: Session, req: ReviewRequest, user: User) -> bool:
    from app.services import workflow

    if req.status != ReviewStatus.in_progress:
        return False
    return user.role == Role.admin or bool(workflow.acting_options(db, req, user))


def for_review(db: Session, req: ReviewRequest, user: User) -> dict:
    p = precheck(db, [i.document for i in req.items]) if req.kind == ReviewKind.release else {"enabled": False, "items": []}
    sheets = []
    for r in p["items"]:
        sc = load(db, r["self_check_id"]) if r["self_check_id"] else None
        sheets.append({**r, "self_check": sc_out(db, sc) if sc else None})
    return {"enabled": p["enabled"], "items": sheets, "can_review": _can_review(db, req, user) if req.kind == ReviewKind.release else False}


def review_item(db: Session, sc: SelfCheck, item_id: int, user: User, status: str, note: str) -> None:
    req = sc.review_request
    if not req:
        fail(409, "這張自檢表還沒有送審")
    if not _can_review(db, req, user):
        fail(403, "只有目前關卡的審核人可以確認或打回自檢項目")
    it = next((i for i in sc.items if i.id == item_id), None)
    if not it:
        fail(404, "找不到自檢項目")
    if status not in ("accepted", "rejected", ""):
        fail(422, "只能確認或打回")
    note = (note or "").strip()
    if status == "rejected" and not note:
        fail(422, "打回時請寫原因")
    if status == "rejected" and it.review_status != "rejected":
        it.rejected_count += 1
    it.review_status, it.review_note = status, note
    it.reviewed_by_id, it.reviewed_at = (user.id, utcnow()) if status else (None, None)
    db.flush()
    d = sc.document
    audit.log(db, user, "sc_review", "self_check", sc.id, document=d.full_number, item=it.text[:60], status=status or "clear",
              note=note or None, review=req.number)
    if status == "rejected":
        notify(db, [req.submitted_by], f"自檢項目被打回：{d.full_number}",
               f"{user.display_name} 在審核單 {req.number} 打回「{it.text[:60]}」：{note}", f"/documents/{d.id}?tab=selfcheck",
               exclude=user)


# ---------------------------------------------------------------- 查詢


def search(db: Session, user: User, *, status: str = "", project_id: int | None = None, q: str = "", mine: bool = False) -> list[dict]:
    rows = []
    sheets = db.scalars(select(SelfCheck).options(*_options()).order_by(SelfCheck.updated_at.desc())).all()
    have = set()
    for sc in sheets:
        d = sc.document
        have.add(d.id)
        if project_id and d.project_id != project_id:
            continue
        if mine and user.id not in (sc.created_by_id, d.created_by_id):
            continue
        if q.strip() and q.strip().lower() not in f"{d.doc_number} {d.title}".lower():
            continue
        o = sc_out(db, sc)
        o.pop("items")
        rows.append(o)
    if status in ("", "todo"):
        stmt = (select(Document).where(Document.state == DocState.in_work, Document.doc_type.not_in(EXCLUDED_TYPES))
                .options(selectinload(Document.versions), selectinload(Document.project)))
        if project_id:
            stmt = stmt.where(Document.project_id == project_id)
        if mine:
            stmt = stmt.where(Document.created_by_id == user.id)
        for d in db.scalars(stmt):
            if d.id in have or (q.strip() and q.strip().lower() not in f"{d.doc_number} {d.title}".lower()):
                continue
            n = len(items_for(db, d))
            if n:
                rows.append({"id": None, "document": {"id": d.id, "doc_number": d.doc_number, "full_number": d.full_number,
                                                      "title": d.title, "doc_type": d.doc_type.value, "state": d.state.value},
                             "project": {"id": d.project.id, "code": d.project.code, "name": d.project.name} if d.project else None,
                             "state": "todo", "state_label": STATUS["todo"], "status": "", "needs_sync": False,
                             "counts": {"total": n, "ok": 0, "na": 0, "fix": 0, "blank": n, "rejected": 0, "rejected_open": 0},
                             "completed_by": None, "completed_at": None, "review": None, "updated_at": None, "version": None})
    if status:
        rows = [r for r in rows if r["state"] == status]
    return rows


def stats(db: Session) -> list[dict]:
    """依檢查表項目統計：使用次數、不適用、待修正、被打回與打回率。"""
    texts = {i.id: (i.text, c.name) for c in db.scalars(select(Checklist).options(selectinload(Checklist.items))) for i in c.items}
    agg: dict = {}
    for it in db.scalars(select(SelfCheckItem)):
        k = it.checklist_item_id or f"t:{it.group}:{it.text}"
        text, group = texts.get(it.checklist_item_id, (it.text, it.group))
        a = agg.setdefault(k, {"checklist_item_id": it.checklist_item_id, "group": group, "text": text, "used": 0, "ok": 0,
                               "na": 0, "fix": 0, "rejected": 0, "rejected_sheets": 0})
        a["used"] += 1
        if it.result in RESULTS:
            a[it.result] += 1
        a["rejected"] += it.rejected_count
        a["rejected_sheets"] += 1 if it.rejected_count else 0
    rows = list(agg.values())
    for a in rows:
        a["reject_rate"] = round(a["rejected_sheets"] / a["used"] * 100, 1) if a["used"] else 0.0
        a["na_rate"] = round(a["na"] / a["used"] * 100, 1) if a["used"] else 0.0
    rows.sort(key=lambda a: (-a["rejected"], -a["reject_rate"], -a["used"], a["text"]))
    return rows


# ---------------------------------------------------------------- 匯出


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
    ws.freeze_panes = "A2"


def export_sheet(db: Session, sc: SelfCheck) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import PatternFill

    o = sc_out(db, sc)
    wb = Workbook()
    ws = wb.active
    ws.title = "自檢表"
    ws.append(["分組", "項目", "說明", "目前資料", "判定", "備註", "審核", "審核意見", "打回次數"])
    red = PatternFill("solid", fgColor="F8CBAD")
    for i in o["items"]:
        ws.append([i["group"], i["text"], i["hint"], i["data"], RESULTS.get(i["result"], ""), i["note"],
                   {"accepted": "確認", "rejected": "打回"}.get(i["review_status"], ""), i["review_note"], i["rejected_count"] or None])
        if i["result"] == "fix" or i["review_status"] == "rejected":
            for c in ws[ws.max_row]:
                c.fill = red
    _style(ws, [16, 40, 30, 24, 8, 30, 8, 30, 8])
    info = wb.create_sheet("摘要")
    for k, v in [("文件", f"{o['document']['full_number']} {o['document']['title']}"), ("版本", o["version"]["label"] if o["version"] else ""),
                 ("狀態", o["state_label"]), ("完成人", o["completed_by"]["display_name"] if o["completed_by"] else ""),
                 ("完成時間", (o["completed_at"] or "")[:16].replace("T", " ")), ("審核單", o["review"]["number"] if o["review"] else "")]:
        info.append([k, v])
    info.column_dimensions["A"].width = 10
    info.column_dimensions["B"].width = 50
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_stats(rows: list[dict]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "自檢項目統計"
    ws.append(["檢查表", "項目", "使用次數", "符合", "不適用", "待修正", "打回次數", "被打回的自檢表", "打回率 %", "不適用率 %"])
    for a in rows:
        ws.append([a["group"], a["text"], a["used"], a["ok"], a["na"], a["fix"], a["rejected"], a["rejected_sheets"], a["reject_rate"],
                   a["na_rate"]])
    _style(ws, [18, 44, 9, 7, 8, 8, 9, 13, 9, 10])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


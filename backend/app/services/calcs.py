"""設計計算書（P34）。

- 計算書是文件類型 calculation：編號、版次、簽入簽出、送審發行都沿用文件流程
- 計算資料：類別、摘要、關鍵結果（數值、單位、判定方式 >=／<=、限值），合格與否由系統判定
- 關聯：計算書 → 零件或組立文件。確認時記下對方的版次；對方版次變了就是「待確認」
- 對方發行新版次時通知計算書建立人與最後確認人；送審時檢查待確認的計算書（設定：不檢查／提醒／擋下）
"""

import io
import math

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import CalcLink, CalcSheet, DocState, DocType, Document, SystemSetting, User, utcnow
from app.services import audit, pdf_brand
from app.services.versioning import VersioningError

KEY = "calcs"
DEFAULTS = {"enabled": True, "on_submit": "warn", "notify_on_release": True}
ON_SUBMIT = ("off", "warn", "block")
KINDS = {"strength": "強度", "bearing": "軸承壽命", "motor": "馬達選型", "bolt": "螺栓", "spring": "彈簧", "seal": "密封", "fit": "配合", "other": "其他"}
CRITERIA = ("", ">=", "<=")
STATUS_LABEL = {"valid": "有效", "pending": "待確認", "unreleased": "計算書未發行"}
MAX_RESULTS = 50


def fail(status: int, message: str):
    raise VersioningError(status, message)


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = dict(row.value) if row else {}
    mode = v.get("on_submit", DEFAULTS["on_submit"])
    return {
        "enabled": bool(v.get("enabled", DEFAULTS["enabled"])),
        "on_submit": mode if mode in ON_SUBMIT else DEFAULTS["on_submit"],
        "notify_on_release": bool(v.get("notify_on_release", DEFAULTS["notify_on_release"])),
    }


def save_config(db: Session, value: dict, user: User) -> dict:
    value = value or {}
    mode = value.get("on_submit", DEFAULTS["on_submit"])
    if mode not in ON_SUBMIT:
        fail(422, "送審檢查只能是 off、warn、block")
    cfg = {"enabled": bool(value.get("enabled", True)), "on_submit": mode,
           "notify_on_release": bool(value.get("notify_on_release", True))}
    row = db.get(SystemSetting, KEY)
    if row:
        row.value = cfg
    else:
        db.add(SystemSetting(key=KEY, value=cfg))
    audit.log(db, user, "calc_settings", "system", None, **cfg)
    db.flush()
    return cfg


# ---------------------------------------------------------------- 計算資料


def _require_calc(doc: Document) -> None:
    if doc.doc_type != DocType.calculation:
        fail(422, "只有「計算書」類型的文件可以填計算資料")


def _num(v, label: str) -> float | None:
    if v is None or v == "":
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        fail(422, f"{label}必須是數字")
    if not math.isfinite(x):
        fail(422, f"{label}必須是數字")
    return x


def judge(value: float | None, criterion: str, limit: float | None) -> bool | None:
    """依判定方式算合格與否；沒有判定方式或缺數值時回 None（只記錄）。"""
    if not criterion or value is None or limit is None:
        return None
    return value >= limit if criterion == ">=" else value <= limit


def clean_results(rows: list) -> list[dict]:
    if len(rows or []) > MAX_RESULTS:
        fail(422, f"關鍵結果最多 {MAX_RESULTS} 項")
    out = []
    for i, r in enumerate(rows or [], 1):
        r = r or {}
        name = str(r.get("name") or "").strip()[:100]
        if not name:
            if any(r.get(k) not in (None, "") for k in ("value", "limit")):
                fail(422, f"第 {i} 項結果請填名稱")
            continue
        crit = str(r.get("criterion") or "").strip()
        if crit not in CRITERIA:
            fail(422, f"「{name}」的判定方式只能是 >=、<= 或空白")
        value = _num(r.get("value"), f"「{name}」的數值")
        limit = _num(r.get("limit"), f"「{name}」的限值")
        if crit and limit is None:
            fail(422, f"「{name}」有判定方式時請填限值")
        out.append({"name": name, "value": value, "unit": str(r.get("unit") or "").strip()[:20], "criterion": crit,
                    "limit": limit, "ok": judge(value, crit, limit)})
    return out


def get_sheet(db: Session, doc: Document) -> CalcSheet | None:
    return db.scalar(select(CalcSheet).where(CalcSheet.document_id == doc.id))


def save_sheet(db: Session, doc: Document, user: User, data: dict) -> CalcSheet:
    _require_calc(doc)
    if doc.state != DocState.in_work:
        fail(409, "只有「工作中」的計算書可以修改計算資料；已發行的請先開新版次")
    kind = data.get("kind") or "other"
    if kind not in KINDS:
        fail(422, "不認得的計算類別")
    sheet = get_sheet(db, doc)
    if sheet is None:
        sheet = CalcSheet(document_id=doc.id)
        db.add(sheet)
    sheet.kind = kind
    sheet.summary = str(data.get("summary") or "").strip()
    sheet.results = clean_results(data.get("results") or [])
    sheet.updated_by_id = user.id
    sheet.updated_at = utcnow()
    db.flush()
    ng = sum(1 for r in sheet.results if r["ok"] is False)
    audit.log(db, user, "calc_sheet_save", "document", doc.id, number=doc.full_number, kind=kind, results=len(sheet.results), ng=ng)
    return sheet


def _min_safety(results: list[dict]) -> float | None:
    vals = [r["value"] for r in results if "安全係數" in r["name"] and r.get("value") is not None]
    return min(vals) if vals else None


def sheet_out(doc: Document, sheet: CalcSheet | None) -> dict:
    results = list(sheet.results or []) if sheet else []
    return {
        "document_id": doc.id,
        "kind": sheet.kind if sheet else "other",
        "kind_label": KINDS.get(sheet.kind if sheet else "other", "其他"),
        "summary": sheet.summary if sheet else "",
        "results": results,
        "ng_count": sum(1 for r in results if r.get("ok") is False),
        "min_safety": _min_safety(results),
        "updated_by": sheet.updated_by.display_name if sheet and sheet.updated_by else None,
        "updated_at": sheet.updated_at.isoformat() if sheet else None,
        "exists": sheet is not None,
    }


# ---------------------------------------------------------------- 關聯


def _link_options():
    return (
        selectinload(CalcLink.calc_document).selectinload(Document.versions),
        selectinload(CalcLink.target_document).selectinload(Document.versions),
        selectinload(CalcLink.checked_by),
        selectinload(CalcLink.created_by),
    )


def load_link(db: Session, link_id: int) -> CalcLink:
    link = db.scalar(select(CalcLink).where(CalcLink.id == link_id).options(*_link_options()))
    if not link:
        fail(404, "找不到計算書關聯")
    return link


def link_status(link: CalcLink) -> str:
    if not link.calc_document.latest_released_version:
        return "unreleased"
    if link.checked_revision is None or link.checked_revision != link.target_document.revision:
        return "pending"
    return "valid"


def _doc_brief(d: Document) -> dict:
    return {"id": d.id, "full_number": d.full_number, "title": d.title, "doc_type": d.doc_type.value, "state": d.state.value,
            "revision": d.revision}


def link_out(link: CalcLink, sheet: CalcSheet | None = None) -> dict:
    st = link_status(link)
    out = {
        "id": link.id,
        "calc": _doc_brief(link.calc_document),
        "target": _doc_brief(link.target_document),
        "note": link.note,
        "checked_revision": link.checked_revision,
        "checked_calc_revision": link.checked_calc_revision,
        "checked_by": link.checked_by.display_name if link.checked_by else None,
        "checked_at": link.checked_at.isoformat() if link.checked_at else None,
        "created_by": link.created_by.display_name if link.created_by else None,
        "status": st,
        "status_label": STATUS_LABEL[st],
    }
    if sheet is not None or link.calc_document.doc_type == DocType.calculation:
        out["sheet"] = sheet_out(link.calc_document, sheet)
    return out


def _check(link: CalcLink, user: User) -> None:
    link.checked_revision = link.target_document.revision
    link.checked_calc_revision = link.calc_document.revision
    link.checked_by_id = user.id
    link.checked_by = user
    link.checked_at = utcnow()


def add_link(db: Session, calc: Document, target: Document, user: User, note: str = "") -> CalcLink:
    _require_calc(calc)
    if calc.id == target.id:
        fail(422, "計算書不能關聯到自己")
    if target.doc_type == DocType.calculation:
        fail(422, "計算書只能關聯到零件或組立文件，不能關聯到另一份計算書")
    if target.state == DocState.obsolete:
        fail(409, f"{target.full_number} 已作廢，不能關聯")
    dup = db.scalar(select(CalcLink).where(CalcLink.calc_document_id == calc.id, CalcLink.target_document_id == target.id))
    if dup:
        fail(409, f"已經關聯到 {target.full_number}")
    link = CalcLink(calc_document=calc, target_document=target, note=(note or "").strip(), created_by_id=user.id, created_by=user)
    _check(link, user)
    db.add(link)
    db.flush()
    audit.log(db, user, "calc_link_add", "document", calc.id, number=calc.full_number, target=target.full_number,
              revision=link.checked_revision)
    return link


def remove_link(db: Session, link: CalcLink, user: User) -> None:
    audit.log(db, user, "calc_link_remove", "document", link.calc_document_id, number=link.calc_document.full_number,
              target=link.target_document.full_number)
    db.delete(link)
    db.flush()


def confirm(db: Session, link: CalcLink, user: User, note: str = "") -> CalcLink:
    before = link.checked_revision
    _check(link, user)
    if note and note.strip():
        link.note = note.strip()
    db.flush()
    audit.log(db, user, "calc_confirm", "document", link.calc_document_id, number=link.calc_document.full_number,
              target=link.target_document.full_number, from_revision=before, revision=link.checked_revision, note=(note or "").strip())
    return link


def _sheets(db: Session, doc_ids) -> dict[int, CalcSheet]:
    ids = list(set(doc_ids))
    if not ids:
        return {}
    rows = db.scalars(select(CalcSheet).where(CalcSheet.document_id.in_(ids)).options(selectinload(CalcSheet.updated_by))).all()
    return {s.document_id: s for s in rows}


def links_for_target(db: Session, doc: Document) -> list[dict]:
    links = db.scalars(select(CalcLink).where(CalcLink.target_document_id == doc.id).options(*_link_options())
                       .order_by(CalcLink.id)).all()
    links = [x for x in links if x.calc_document.state != DocState.obsolete]
    sheets = _sheets(db, [x.calc_document_id for x in links])
    return [link_out(x, sheets.get(x.calc_document_id)) for x in links]


def links_for_calc(db: Session, doc: Document) -> list[dict]:
    links = db.scalars(select(CalcLink).where(CalcLink.calc_document_id == doc.id).options(*_link_options())
                       .order_by(CalcLink.id)).all()
    sheet = get_sheet(db, doc)
    return [link_out(x, sheet) for x in links]


# ---------------------------------------------------------------- 改版通知


def on_released(db: Session, doc: Document, user: User) -> None:
    """被關聯的文件發行新版次：通知計算書建立人與最後確認人重新確認。"""
    cfg = get_config(db)
    if not (cfg["enabled"] and cfg["notify_on_release"]) or doc.doc_type == DocType.calculation:
        return
    from app.services.notify import notify

    links = db.scalars(select(CalcLink).where(CalcLink.target_document_id == doc.id).options(*_link_options())).all()
    for link in links:
        calc = link.calc_document
        if calc.state == DocState.obsolete or link.checked_revision == doc.revision:
            continue
        users = [calc.created_by, link.checked_by]
        notify(db, users, f"計算書待確認：{calc.full_number}",
               f"{doc.full_number} {doc.title} 已發行 {doc.revision} 版，請確認計算書 {calc.full_number} {calc.title} 是否仍適用",
               f"/documents/{calc.id}?tab=calc", exclude=user)


# ---------------------------------------------------------------- 送審檢查


def precheck(db: Session, docs: list[Document]) -> dict:
    cfg = get_config(db)
    out = {"enabled": cfg["enabled"], "on_submit": cfg["on_submit"], "pending": [], "ng": [], "blocked": False}
    if not cfg["enabled"] or cfg["on_submit"] == "off":
        return out
    for d in docs:
        if d.doc_type == DocType.calculation:
            s = get_sheet(db, d)
            ng = [r["name"] for r in (s.results if s else []) if r.get("ok") is False]
            if ng:
                out["ng"].append({"document_id": d.id, "full_number": d.full_number, "title": d.title, "items": ng})
            continue
        for x in links_for_target(db, d):
            if x["status"] != "valid":
                out["pending"].append({"link_id": x["id"], "document_id": d.id, "full_number": d.full_number, "calc": x["calc"],
                                       "status": x["status"], "status_label": x["status_label"],
                                       "checked_revision": x["checked_revision"]})
    out["blocked"] = cfg["on_submit"] == "block" and bool(out["pending"])
    return out


def submit_guard(db: Session, docs: list[Document]) -> None:
    """送審前：關聯的計算書待確認時，設定為擋下就回 422；提醒模式放行。計算書本身有 NG 一律只提醒。"""
    r = precheck(db, docs)
    if r["blocked"]:
        p = r["pending"][0]
        more = f" 等 {len(r['pending'])} 項" if len(r["pending"]) > 1 else ""
        fail(422, f"計算書待確認：{p['full_number']} 的計算書 {p['calc']['full_number']}（{p['status_label']}）{more}，"
                  "請先到文件頁「計算書」分頁確認仍適用")


# ---------------------------------------------------------------- 清單與匯出


def search(db: Session, user: User, *, q: str = "", kind: str = "", status: str = "", mine: bool = False) -> list[dict]:
    stmt = (select(Document).where(Document.doc_type == DocType.calculation)
            .options(selectinload(Document.versions), selectinload(Document.created_by)).order_by(Document.doc_number, Document.id))
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Document.doc_number.ilike(like), Document.title.ilike(like), Document.description.ilike(like)))
    if mine:
        stmt = stmt.where(Document.created_by_id == user.id)
    docs = db.scalars(stmt).all()
    ids = [d.id for d in docs]
    sheets = _sheets(db, ids)
    links: dict[int, list[CalcLink]] = {}
    if ids:
        for x in db.scalars(select(CalcLink).where(CalcLink.calc_document_id.in_(ids)).options(*_link_options())).all():
            links.setdefault(x.calc_document_id, []).append(x)
    rows = []
    for d in docs:
        s = sheets.get(d.id)
        if kind and (s.kind if s else "other") != kind:
            continue
        info = sheet_out(d, s)
        ls = links.get(d.id, [])
        pending = sum(1 for x in ls if link_status(x) == "pending")
        row = {**_doc_brief(d), "kind": info["kind"], "kind_label": info["kind_label"], "summary": info["summary"],
               "ng_count": info["ng_count"], "min_safety": info["min_safety"], "results": info["results"],
               "released_revision": d.latest_released_version.revision if d.latest_released_version else None,
               "link_count": len(ls), "pending_count": pending,
               "targets": [x.target_document.full_number for x in ls],
               "owner": d.created_by.display_name if d.created_by else None}
        if status == "pending" and not pending:
            continue
        if status == "ng" and not info["ng_count"]:
            continue
        rows.append(row)
    return rows


STATE_LABEL = {"in_work": "工作中", "in_review": "審核中", "released": "已發行", "obsolete": "作廢"}


def export_excel(rows: list[dict]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "計算書"
    head_fill = PatternFill("solid", fgColor=pdf_brand.XLSX_HEAD)
    heads = ["編號", "名稱", "類別", "版次", "發行版", "狀態", "NG 數", "最小安全係數", "關聯件數", "待確認", "關聯文件", "建立人", "摘要"]
    ws.append(heads)
    for r in rows:
        ws.append([r["full_number"], r["title"], r["kind_label"], r["revision"], r["released_revision"] or "",
                   STATE_LABEL.get(r["state"], r["state"]), r["ng_count"], r["min_safety"], r["link_count"], r["pending_count"],
                   "、".join(r["targets"]), r["owner"] or "", r["summary"]])
    ws2 = wb.create_sheet("關鍵結果")
    ws2.append(["編號", "名稱", "項目", "數值", "單位", "判定", "限值", "結果"])
    for r in rows:
        for x in r["results"]:
            ok = "" if x.get("ok") is None else ("合格" if x["ok"] else "NG")
            ws2.append([r["full_number"], r["title"], x["name"], x.get("value"), x.get("unit") or "", x.get("criterion") or "",
                        x.get("limit"), ok])
    for sh in (ws, ws2):
        for c in sh[1]:
            c.font = Font(bold=True)
            c.fill = head_fill
        for col in sh.columns:
            width = max(len(str(c.value or "")) for c in col)
            sh.column_dimensions[col[0].column_letter].width = min(max(10, width * 1.6), 50)
        sh.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

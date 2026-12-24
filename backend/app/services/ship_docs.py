"""出貨文件包（P76）：機種的隨機文件清單、每台機台的文件包（合格證、組態、出廠檢驗、組裝紀錄、隨機文件、備品）、
品保核准後產生合併 PDF 與 zip、客戶免登入下載連結，並納入出貨檢查。
"""

from __future__ import annotations

import io
import secrets
import zipfile
from datetime import date, timedelta
from pathlib import PurePath
from xml.sax.saxutils import escape

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    AssemblyRecord,
    Document,
    DocumentVersion,
    FileObject,
    Group,
    Machine,
    Role,
    ShipDocDef,
    ShipPackage,
    ShipPackageDownload,
    SystemSetting,
    User,
    number_with_revision,
    utcnow,
)
from app.services import assembly, audit, bom, i18n, pdf_brand
from app.services.versioning import VersioningError

KEY = "ship_docs_settings"
DEFAULT_CERT = "本機台已依本公司作業指導書完成組裝與出廠檢驗，檢驗結果符合規格，特此證明。"
DEFAULTS = {
    "require_package": True,
    "qa_group_id": None,
    "link_days": 30,
    "watermark": True,
    "watermark_text": "客戶隨機文件",
    "cert_note": DEFAULT_CERT,
    "require_translations": True,  # P84：外語機台的品名要有確認過的譯名才能核准
    "include_comp_report": True,  # P98：有已再驗的分度補償時附上補償報告
}
STATUS = {"draft": "待核准", "approved": "已核准", "cancelled": "已作廢"}
REV_MODES = {"machine": "照機台組態版次", "latest": "最新發行版"}
SECTION_STATUS = {"ok": "完成", "warn": "提醒", "missing": "缺少", "incomplete": "未完成"}
BLOCKING = ("missing", "incomplete")
MAX_DEFS = 50
PREFIX = "ship-packages"


def fail(status: int, message: str):
    raise VersioningError(status, message)


_iso = assembly._iso
_name = assembly._name


def today() -> date:
    from app.services import machines

    return machines.today()


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = {**DEFAULTS, **(dict(row.value) if row else {})}
    return {
        "require_package": bool(v["require_package"]),
        "qa_group_id": v["qa_group_id"] if isinstance(v["qa_group_id"], int) else None,
        "link_days": int(v["link_days"]) if isinstance(v["link_days"], int) and 1 <= v["link_days"] <= 365 else 30,
        "watermark": bool(v["watermark"]),
        "watermark_text": str(v["watermark_text"] or "")[:40],
        "cert_note": str(v["cert_note"] or "")[:2000],
        "require_translations": bool(v["require_translations"]),
        "include_comp_report": bool(v["include_comp_report"]),
    }


def save_config(db: Session, value: dict, user: User) -> dict:
    value = {**DEFAULTS, **(value or {})}
    gid = value.get("qa_group_id")
    if gid is not None and not db.get(Group, gid):
        fail(422, "找不到品保核准群組")
    days = value.get("link_days")
    if not isinstance(days, int) or not 1 <= days <= 365:
        fail(422, "客戶連結有效天數要在 1 到 365 天之間")
    text = str(value.get("watermark_text") or "").strip()
    if value.get("watermark") and not text:
        fail(422, "請填浮水印文字，或關閉客戶版浮水印")
    cfg = {
        "require_package": bool(value.get("require_package")),
        "qa_group_id": gid,
        "link_days": days,
        "watermark": bool(value.get("watermark")),
        "watermark_text": text[:40],
        "cert_note": str(value.get("cert_note") or "").strip()[:2000],
        "require_translations": bool(value.get("require_translations")),
        "include_comp_report": bool(value.get("include_comp_report")),
    }
    row = db.get(SystemSetting, KEY) or SystemSetting(key=KEY)
    row.value = cfg
    row.updated_by_id = user.id
    db.add(row)
    audit.log(db, user, "ship_docs_settings", "system", None, **cfg)
    db.flush()
    return cfg


def settings_out(db: Session) -> dict:
    cfg = get_config(db)
    g = db.get(Group, cfg["qa_group_id"]) if cfg["qa_group_id"] else None
    return {**cfg, "qa_group_name": g.name if g else None}


def can_approve(db: Session, user: User, cfg: dict | None = None) -> bool:
    cfg = cfg or get_config(db)
    if user.role not in (Role.admin, Role.engineer):
        return False
    if not cfg["qa_group_id"]:
        return True
    g = db.get(Group, cfg["qa_group_id"])
    return bool(g and any(u.id == user.id for u in g.members))


def _check_editor(user: User) -> None:
    if user.role not in (Role.admin, Role.engineer):
        fail(403, "只有工程師與管理員可以處理出貨文件包")


# ---------------------------------------------------------------- 隨機文件清單


def load_model(db: Session, doc_id: int) -> Document:
    d = db.get(Document, doc_id)
    if not d:
        fail(404, "找不到機種文件")
    return d


def _doc_options():
    return selectinload(ShipDocDef.document).selectinload(Document.versions).selectinload(DocumentVersion.file).selectinload(
        FileObject.renditions)


def defs(db: Session, model_id: int) -> list[ShipDocDef]:
    return list(db.scalars(select(ShipDocDef).where(ShipDocDef.model_document_id == model_id).options(_doc_options())
                           .order_by(ShipDocDef.sort, ShipDocDef.id)).all())


def def_out(d: ShipDocDef) -> dict:
    return {"id": d.id, "document": assembly._doc_brief(d.document), "label": d.label, "revision_mode": d.revision_mode,
            "revision_mode_label": REV_MODES.get(d.revision_mode, d.revision_mode), "sort": d.sort, "lang": d.lang or ""}


def defs_out(db: Session, model: Document) -> dict:
    return {"model": assembly._doc_brief(model), "items": [def_out(d) for d in defs(db, model.id)],
            "models": [assembly._doc_brief(x) for x in db.scalars(
                select(Document).where(Document.id.in_(select(ShipDocDef.model_document_id).distinct()), Document.id != model.id)
                .order_by(Document.doc_number)).all()]}


def put_defs(db: Session, user: User, model: Document, items: list[dict]) -> list[ShipDocDef]:
    """整份取代：[{document_id, label, revision_mode, lang}]，順序即排序；lang 空白表示所有語言都附。"""
    _check_editor(user)
    if len(items) > MAX_DEFS:
        fail(422, f"隨機文件最多 {MAX_DEFS} 份")
    seen: set[int] = set()
    clean = []
    for n, it in enumerate(items, 1):
        did = it.get("document_id")
        doc = db.get(Document, did) if isinstance(did, int) else None
        if not doc:
            fail(422, f"第 {n} 項找不到文件")
        if did in seen:
            fail(422, f"{doc.full_number} 重複了")
        seen.add(did)
        mode = it.get("revision_mode") or "machine"
        if mode not in REV_MODES:
            fail(422, "版次方式要是照機台組態或最新發行版")
        label = str(it.get("label") or "").strip()[:100]
        lang = it.get("lang") or ""
        if lang and lang not in i18n.LANGS:
            fail(422, "語言只能是空白（全部）、zh-TW、en、zh-CN")
        clean.append((doc, label or doc.title, mode, lang))
    old = {d.document_id: d for d in db.scalars(select(ShipDocDef).where(ShipDocDef.model_document_id == model.id)).all()}
    for did, d in old.items():
        if did not in seen:
            db.delete(d)
    db.flush()
    for sort, (doc, label, mode, lang) in enumerate(clean):
        d = old.get(doc.id) or ShipDocDef(model_document_id=model.id, document_id=doc.id)
        d.sort, d.label, d.revision_mode, d.lang = sort, label, mode, lang
        db.add(d)
    audit.log(db, user, "ship_doc_defs", "document", model.id, count=len(clean))
    db.flush()
    db.expire_all()
    return defs(db, model.id)


# ---------------------------------------------------------------- 預覽（各部分與缺項）


def _pdf_source(v: DocumentVersion) -> tuple[str, str] | None:
    """(storage_key, 檔名)；沒有 PDF 回 None。"""
    if PurePath(v.filename).suffix.lower() == ".pdf":
        return v.file.storage_key, v.filename
    r = next((r for r in v.file.renditions if r.kind == "pdf"), None)
    if r:
        return r.rendition_file.storage_key, PurePath(v.filename).stem + ".pdf"
    return None


def _config_revs(m: Machine) -> dict[int, str]:
    return {ln.document_id: ln.revision for ln in m.config_lines if ln.document_id and ln.revision}


def _resolve_doc(d: ShipDocDef, revs: dict[int, str]) -> dict:
    from app.services import shop

    doc = d.document
    v, note = None, ""
    if d.revision_mode == "machine":
        rev = revs.get(doc.id)
        v = shop.released_revision(doc, rev)
        if not v:
            v = doc.latest_released_version
            if v:
                note = f"組態裡沒有 {rev} 版發行版，用最新發行版" if rev else "機台組態沒有這份文件，用最新發行版"
    else:
        v = doc.latest_released_version
    out = {"def_id": d.id, "label": d.label, "document": assembly._doc_brief(doc), "revision_mode": d.revision_mode,
           "version": None, "status": "ok", "note": note}
    if not v:
        out.update(status="missing", note="沒有發行版")
        return out
    out["version"] = {"id": v.id, "revision": v.revision, "full_number": number_with_revision(doc, v.revision), "filename": v.filename}
    if not _pdf_source(v):
        out.update(status="missing", note="沒有 PDF（CAD Worker 尚未轉出）")
    return out


def _machine_options():
    return (selectinload(Machine.config_lines), selectinload(Machine.model_document))


def load_machine(db: Session, serial: str) -> Machine:
    m = db.scalar(select(Machine).where(Machine.serial == serial).options(*_machine_options()))
    if not m:
        fail(404, f"找不到機台 {serial}")
    return m


def _section(key: str, label: str, status: str, note: str = "", **extra) -> dict:
    return {"key": key, "label": label, "status": status, "status_label": SECTION_STATUS[status], "note": note, **extra}


def preview(db: Session, m: Machine) -> dict:
    """依序組出各部分與狀態；blocking 的部分不能核准。"""
    from app.services import spares

    frozen = bool(m.config_frozen_at)
    sections = [_section("cert", "合格證", "ok", "核准後填入品保姓名與日期")]
    lines = [ln for ln in m.config_lines]
    sections.append(_section("config", "出貨組態清單", "ok" if frozen else "missing",
                             f"{len(lines)} 列" if frozen else "機台還沒凍結組態，請先凍結", count=len(lines) if frozen else 0))
    st = assembly.machine_status(db, m)
    for kind, label, empty in (("final_test", "出廠檢驗報告", "機種沒有發行中的出廠檢驗指導書"),
                               ("assembly", "組裝紀錄摘要", "組態裡沒有發行中的組裝作業指導書")):
        items = [x for x in st["items"] if x["kind"] == kind]
        undone = [x for x in items if x["required"] and x["state"] in ("not_started", "in_progress")]
        if undone:
            status, note = "incomplete", f"{len(undone)} 份未完成：" + "、".join(x["document"]["full_number"] for x in undone[:5])
        elif not any(x["record"] for x in items):
            status, note = "warn", empty
        else:
            status, note = "ok", f"{sum(1 for x in items if x['record'])} 份紀錄"
        sections.append(_section(kind, label, status, note, items=[
            {"document": x["document"], "state": x["state"], "required": x["required"],
             "record": {k: x["record"][k] for k in ("id", "number", "status", "done", "step_total", "fail", "deviation",
                                                    "completed_by", "completed_at")} if x["record"] else None}
            for x in items]))
    from app.services import precision

    ps = precision.ship_section(db, m)
    sections.append(_section("precision", "出貨精度檢驗報告", ps["status"], ps["note"], test_id=ps["test_id"]))
    from app.services import clamping

    cs = clamping.ship_section(db, m)
    sections.append(_section("clamp", "夾緊與剎車測試報告", cs["status"], cs["note"], test_id=cs["test_id"]))
    from app.services import lubrication

    ls = lubrication.ship_section(db, m)
    sections.append(_section("lube", "潤滑加注紀錄與保養表", ls["status"], ls["note"], record_id=ls["record_id"]))
    revs = _config_revs(m)
    lang = machine_lang(m)
    docs = [_resolve_doc(d, revs) for d in defs(db, m.model_document_id) if not d.lang or d.lang == lang]
    bad = [x for x in docs if x["status"] != "ok"]
    if not docs:
        sections.append(_section("docs", "隨機文件", "warn", "機種還沒設定隨機文件清單", items=[]))
    else:
        sections.append(_section("docs", "隨機文件", "missing" if bad else "ok",
                                 f"{len(bad)} 份不能附上" if bad else f"{len(docs)} 份", items=docs))
    if frozen:
        sp = spares.machine_spares(db, m)
        sections.append(_section("spares", "備品清單", "ok", f"{len(sp['lines'])} 項" if sp["lines"] else "機種沒有設定備品",
                                 count=len(sp["lines"])))
    else:
        sections.append(_section("spares", "備品清單", "missing", "機台還沒凍結組態，無法產生備品清單", count=0))
    if lang != "zh-TW":
        sections.append(_translation_section(db, m, lang))
    problems = [f"{s['label']}：{s['note']}" for s in sections if s["status"] in BLOCKING]
    return {"sections": sections, "problems": problems, "ready": not problems, "lang": lang, "bilingual": bool(m.doc_bilingual),
            "lang_label": i18n.LANGS[lang]}


def machine_lang(m: Machine) -> str:
    return m.doc_lang if m.doc_lang in i18n.LANGS else "zh-TW"


def _translation_section(db: Session, m: Machine, lang: str) -> dict:
    """外語機台：出貨組態與備品的品名要有確認過的譯名（簡中自動轉換不算缺）。"""
    g = i18n.machine_gaps(db, m, lang)
    todo = g["missing"] + g["suggested"]
    label = f"品名翻譯（{i18n.LANGS[lang]}{'＋中文雙語' if m.doc_bilingual else ''}）"
    extra = {"lang": lang, "missing": g["missing"], "suggested": g["suggested"], "total": g["total"], "samples": g["samples"],
             "link": f"/translations?lang={lang}&scope=machine:{m.serial}&status=todo"}
    if not todo:
        return _section("translation", label, "ok", f"{g['total']} 個品名都有譯名", **extra)
    note = f"{g['missing']} 個缺譯名、{g['suggested']} 個 AI 建議未確認"
    return _section("translation", label, "missing" if get_config(db)["require_translations"] else "warn", note, **extra)


# ---------------------------------------------------------------- 文件包


def _pkg_options():
    return (selectinload(ShipPackage.machine).selectinload(Machine.model_document), selectinload(ShipPackage.approved_by),
            selectinload(ShipPackage.created_by), selectinload(ShipPackage.downloads))


def load_package(db: Session, pid: int) -> ShipPackage:
    p = db.scalar(select(ShipPackage).where(ShipPackage.id == pid).options(*_pkg_options()))
    if not p:
        fail(404, "找不到出貨文件包")
    return p


def current(db: Session, m: Machine) -> ShipPackage | None:
    return db.scalar(select(ShipPackage).where(ShipPackage.machine_id == m.id, ShipPackage.status != "cancelled")
                     .options(*_pkg_options()).order_by(ShipPackage.id.desc()))


def changes(db: Session, p: ShipPackage) -> list[str]:
    """核准後內容有沒有變：機台重新凍結、紀錄被重新開啟或刪除。"""
    if p.status != "approved":
        return []
    snap = p.snapshot or {}
    m = p.machine
    out = []
    if "lang" in snap and (snap.get("lang") != machine_lang(m) or bool(snap.get("bilingual")) != bool(m.doc_bilingual)):
        out.append("機台的出貨文件語言已變更")
    elif snap.get("names") and snap["names"] != _names_hash(db, m):
        out.append("品名譯名已變更")
    if snap.get("config_frozen_at") != _iso(m.config_frozen_at):
        out.append("機台組態已重新凍結" if m.config_frozen_at else "機台組態已解除凍結")
    recs = snap.get("records") or {}
    if recs:
        now = {str(r.id): r for r in db.scalars(select(AssemblyRecord).where(AssemblyRecord.id.in_([int(k) for k in recs]))).all()}
        for rid, info in recs.items():
            r = now.get(rid)
            if not r:
                out.append(f"紀錄 {info.get('number')} 已刪除")
            elif r.status != "completed":
                out.append(f"紀錄 {r.number} 已重新開啟")
            elif _iso(r.completed_at) != info.get("completed_at"):
                out.append(f"紀錄 {r.number} 已重新完成")
    return out


def _names_hash(db: Session, m: Machine) -> str:
    import hashlib

    lang = machine_lang(m)
    if lang == "zh-TW":
        return ""
    return hashlib.sha1("\n".join(i18n.machine_gaps(db, m, lang)["fingerprint"]).encode()).hexdigest()


def link_state(p: ShipPackage) -> str:
    if not p.token:
        return "none"
    if p.token_expires_on and p.token_expires_on < today():
        return "expired"
    return "active"


def link_url(p: ShipPackage) -> str | None:
    from app.services import vendor_link

    return f"{vendor_link.base_url()}/sp/{p.token}" if p.token else None


def package_brief(db: Session, p: ShipPackage, with_changes: bool = True) -> dict:
    m = p.machine
    return {
        "id": p.id,
        "number": p.number,
        "status": p.status,
        "status_label": STATUS.get(p.status, p.status),
        "machine": {"id": m.id, "serial": m.serial, "customer": m.customer, "status": m.status, "shipped_on": _iso_d(m.shipped_on),
                    "model": {"id": m.model_document.id, "doc_number": m.model_document.doc_number, "title": m.model_document.title}},
        "approved_by": _name(p.approved_by),
        "approved_at": _iso(p.approved_at),
        "created_by": _name(p.created_by),
        "created_at": _iso(p.created_at),
        "pdf_pages": p.pdf_pages,
        "cancel_reason": p.cancel_reason,
        "link": {"state": link_state(p), "url": link_url(p), "expires_on": _iso_d(p.token_expires_on)},
        "downloads": len(p.downloads),
        "changes": changes(db, p) if with_changes else [],
        "lang": (p.snapshot or {}).get("lang") or "zh-TW",
        "bilingual": bool((p.snapshot or {}).get("bilingual")),
    }


def _iso_d(d: date | None) -> str | None:
    return d.isoformat() if d else None


def package_out(db: Session, p: ShipPackage) -> dict:
    snap = p.snapshot or {}
    return {**package_brief(db, p), "cert_note": p.cert_note, "contents": snap.get("contents") or [],
            "download_log": [{"at": _iso(x.at), "kind": x.kind, "ip": x.ip} for x in p.downloads[-50:]][::-1]}


def machine_view(db: Session, m: Machine, user: User) -> dict:
    cfg = get_config(db)
    cur = current(db, m)
    history = db.scalars(select(ShipPackage).where(ShipPackage.machine_id == m.id, ShipPackage.status == "cancelled")
                         .options(*_pkg_options()).order_by(ShipPackage.id.desc())).all()
    return {
        "machine": {"id": m.id, "serial": m.serial, "status": m.status, "frozen": bool(m.config_frozen_at)},
        "preview": preview(db, m),
        "package": package_out(db, cur) if cur else None,
        "history": [package_brief(db, p, with_changes=False) for p in history],
        "can_edit": user.role in (Role.admin, Role.engineer),
        "can_approve": can_approve(db, user, cfg),
        "settings": {"require_package": cfg["require_package"], "link_days": cfg["link_days"]},
    }


def create(db: Session, user: User, m: Machine, cert_note: str | None = None) -> ShipPackage:
    _check_editor(user)
    if current(db, m):
        fail(409, f"機台 {m.serial} 已經有出貨文件包，要重做請先作廢")
    p = ShipPackage(number=assembly._next_number(db, ShipPackage, "SP"), machine_id=m.id, status="draft",
                    cert_note=(cert_note if cert_note is not None else get_config(db)["cert_note"]).strip()[:2000],
                    snapshot={}, created_by_id=user.id)
    db.add(p)
    db.flush()
    audit.log(db, user, "ship_package_create", "machine", m.id, number=p.number, serial=m.serial)
    return load_package(db, p.id)


def update(db: Session, user: User, p: ShipPackage, cert_note: str) -> ShipPackage:
    _check_editor(user)
    if p.status != "draft":
        fail(409, "只有待核准的文件包可以修改合格聲明")
    p.cert_note = (cert_note or "").strip()[:2000]
    db.flush()
    return p


def cancel(db: Session, user: User, p: ShipPackage, reason: str) -> ShipPackage:
    _check_editor(user)
    if p.status == "cancelled":
        fail(409, "這份文件包已經作廢")
    reason = (reason or "").strip()
    if not reason:
        fail(422, "請填寫作廢原因")
    p.status = "cancelled"
    p.cancel_reason = reason[:1000]
    p.token = None
    p.token_expires_on = None
    db.flush()
    audit.log(db, user, "ship_package_cancel", "machine", p.machine_id, number=p.number, reason=reason[:200])
    return p


def approve(db: Session, user: User, p: ShipPackage) -> ShipPackage:
    cfg = get_config(db)
    if not can_approve(db, user, cfg):
        fail(403, "只有品保核准群組的成員可以核准出貨文件包")
    if p.status != "draft":
        fail(409, "只有待核准的文件包可以核准")
    m = db.scalar(select(Machine).where(Machine.id == p.machine_id).options(*_machine_options()))
    pv = preview(db, m)
    if pv["problems"]:
        fail(409, f"還有 {len(pv['problems'])} 項缺少，不能核准：" + "；".join(pv["problems"][:10]))
    p.approved_by_id = user.id
    p.approved_at = utcnow()
    db.flush()
    db.refresh(p)
    from app.storage import get_storage

    pdf, pages, contents, parts = build(db, p, m, pv, cfg)
    zdata = build_zip(db, p, m, pdf, parts, contents)
    st = get_storage()
    p.pdf_key = f"{PREFIX}/{p.id}/{p.number}.pdf"
    p.zip_key = f"{PREFIX}/{p.id}/{p.number}.zip"
    st.put_bytes(p.pdf_key, pdf, "application/pdf")
    st.put_bytes(p.zip_key, zdata, "application/zip")
    recs = db.scalars(select(AssemblyRecord).where(AssemblyRecord.machine_id == m.id, AssemblyRecord.status == "completed",
                                                  AssemblyRecord.slot == 0)).all()
    p.snapshot = {
        "config_frozen_at": _iso(m.config_frozen_at),
        "records": {str(r.id): {"number": r.number, "kind": r.kind, "completed_at": _iso(r.completed_at)} for r in recs},
        "contents": contents,
        "lang": machine_lang(m),
        "bilingual": bool(m.doc_bilingual),
        "names": _names_hash(db, m),
        "docs": [{"document_id": x["document"]["id"], "version_id": x["version"]["id"], "label": x["label"]}
                 for s in pv["sections"] if s["key"] == "docs" for x in s["items"]],
    }
    p.pdf_pages = pages
    p.status = "approved"
    db.flush()
    audit.log(db, user, "ship_package_approve", "machine", m.id, number=p.number, serial=m.serial, pages=pages)
    return load_package(db, p.id)


# ---------------------------------------------------------------- 產生 PDF


def _styles():
    from reportlab.lib.styles import ParagraphStyle

    from app.services import watermark

    font = watermark._font_name(watermark.font_path())
    base = ParagraphStyle("base", fontName=font, fontSize=9.5, leading=13, wordWrap="CJK")
    return {
        "base": base,
        "title": ParagraphStyle("title", parent=base, fontSize=17, leading=22, alignment=1),
        "h2": ParagraphStyle("h2", parent=base, fontSize=12, leading=16, spaceBefore=4, spaceAfter=4),
        "small": ParagraphStyle("small", parent=base, fontSize=8, leading=10.5),
        "center": ParagraphStyle("center", parent=base, fontSize=11, alignment=1),
    }


def _p(text, style):
    from reportlab.platypus import Paragraph

    return Paragraph(escape(str(text if text is not None else "")).replace("\n", "<br/>"), style)


def _doc(title: str, author: str):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate

    buf = io.BytesIO()
    return buf, SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=14 * mm,
                                  bottomMargin=14 * mm, title=title, author=author or "PDM")


def _grid(header: bool = True, label_cols: tuple = ()):
    from reportlab.lib import colors
    from reportlab.platypus import TableStyle

    cmds = [("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#999999")), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]
    if header:
        cmds.append(("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(pdf_brand.HEAD_BG)))
    for c in label_cols:
        cmds.append(("BACKGROUND", (c, 0), (c, -1), colors.HexColor(pdf_brand.LABEL_BG)))
    return TableStyle(cmds)


def _table(rows: list[list], widths_mm: list[float], st, header: bool = True):
    from reportlab.lib.units import mm
    from reportlab.platypus import Table

    style = st["small"]
    data = [[_p(c, style) for c in r] for r in rows]
    return Table(data, colWidths=[w * mm for w in widths_mm], style=_grid(header), repeatRows=1 if header else 0)


def _local(dt) -> str:
    if not dt:
        return ""
    from app.services import machines

    return bom._aware(dt).astimezone(machines._tz()).strftime("%Y-%m-%d %H:%M")


def cert_pdf(db: Session, p: ShipPackage, m: Machine, contents: list[dict], company: str, tr: i18n.Translator | None = None) -> bytes:
    from reportlab.lib.units import mm
    from reportlab.platypus import Spacer, Table

    tr = tr or i18n.Translator(db, "zh-TW")
    L = tr.label
    st = _styles()
    buf, doc = _doc(f"{m.serial} {L('合格證')}", company)
    story = []
    if company:
        story.append(_p(company, st["center"]))
    story += [_p(L("出廠合格證"), st["title"]), Spacer(1, 5 * mm)]
    sep = "; " if tr.lang == "en" else "、"
    opts = sep.join(f"{tr.phrase(o.get('group_name', ''))}：{tr.phrase(o.get('name', ''))}" for o in (m.options_snapshot or [])
                    if isinstance(o, dict))
    md = m.model_document
    head = [
        [L("機台序號"), m.serial, L("文件包編號"), p.number],
        [L("機種"), f"{md.full_number} {tr.name('document', md.id, md.title)}", L("客戶"), m.customer or "—"],
        [L("訂單編號"), m.order_no or "—", L("出貨日期"), _iso_d(m.shipped_on) or "—"],
        [L("組裝完成"), _iso_d(m.built_on) or "—", L("組態凍結"), _local(m.config_frozen_at) or "—"],
    ]
    data = [[_p(c, st["base"]) for c in r] for r in head]
    story.append(Table(data, colWidths=[28 * mm, 62 * mm, 28 * mm, 64 * mm], style=_grid(False, (0, 2))))
    if opts:
        story += [Spacer(1, 3 * mm), _p(f"{L('選配')}：{opts}", st["base"])]
    note = p.cert_note or DEFAULT_CERT
    note = tr.label(note) if note in i18n.LABELS else tr.phrase(note, sep="\n")
    story += [Spacer(1, 6 * mm), _p(L("合格聲明"), st["h2"]), _p(note, st["base"]), Spacer(1, 6 * mm), _p(L("文件內容"), st["h2"])]
    story.append(_table([[L("項次"), L("內容"), L("說明")]] + [[n, c["label"], c.get("note", "")] for n, c in enumerate(contents, 1)],
                        [12, 80, 90], st))
    story.append(Spacer(1, 10 * mm))
    sign = [[L("品保核准"), _name(p.approved_by), L("核准日期"), _local(p.approved_at)[:10]]]
    story.append(Table([[_p(c, st["base"]) for c in r] for r in sign], colWidths=[28 * mm, 62 * mm, 28 * mm, 64 * mm],
                       rowHeights=[16 * mm], style=_grid(False, (0, 2))))
    pdf_brand.build(doc, story)
    return buf.getvalue()


def config_pdf(m: Machine, company: str, tr: i18n.Translator | None = None) -> bytes:
    from reportlab.lib.units import mm
    from reportlab.platypus import Spacer

    tr = tr or i18n.Translator(None, "zh-TW")
    L = tr.label
    st = _styles()
    buf, doc = _doc(f"{m.serial} {L('出貨組態清單')}", company)
    rows = [[L("階層"), L("項次"), L("圖號／料號"), L("版次"), L("名稱"), L("數量"), L("總數"), L("單位")]]
    for ln in m.config_lines:
        ref = ln.document_id if ln.kind == "document" else ln.part_id if ln.kind == "part" else None
        rows.append([ln.level, ln.find_no, ("　" * min(ln.level, 6)) + ln.number, ln.revision or "", tr.name(ln.kind, ref, ln.name, "\n"),
                     _n(ln.quantity), _n(ln.total_quantity), tr.phrase(ln.unit)])
    story = [_p(f"{L('出貨組態清單')}　{m.serial}", st["h2"]), _p(f"{L('凍結時間')}：{_local(m.config_frozen_at)}", st["small"]),
             Spacer(1, 3 * mm), _table(rows, [10, 12, 48, 10, 62, 12, 14, 14], st)]
    pdf_brand.build(doc, story)
    return buf.getvalue()


def _n(v) -> str:
    if v is None:
        return ""
    return str(int(v)) if float(v).is_integer() else f"{v:g}"


def records_pdf(db: Session, m: Machine, kind: str, company: str, tr: i18n.Translator | None = None) -> bytes:
    """出廠檢驗報告（每項數值）或組裝紀錄摘要（每份紀錄一列加上量測與扭力值）。"""
    from reportlab.lib.units import mm
    from reportlab.platypus import Spacer

    tr = tr or i18n.Translator(db, "zh-TW")
    L = tr.label
    st = _styles()
    title = L("出廠檢驗報告" if kind == "final_test" else "組裝紀錄摘要")
    buf, doc = _doc(f"{m.serial} {title}", company)
    recs = db.scalars(select(AssemblyRecord).where(AssemblyRecord.machine_id == m.id, AssemblyRecord.kind == kind)
                      .options(*assembly._rec_options()).order_by(AssemblyRecord.id)).all()
    story = [_p(f"{title}　{m.serial}", st["h2"])]
    if kind == "assembly":
        rows = [[L("文件"), L("名稱"), L("紀錄"), L("步驟"), "NG", L("完成人"), L("完成時間"), L("特採")]]
        for r in recs:
            b = assembly.record_brief(r)
            rows.append([b["document"]["full_number"], tr.name("document", b["document"]["id"], b["document"]["title"], "\n"), r.number,
                         f"{b['done']}/{b['step_total']}", b["fail"], b["completed_by"], _local(r.completed_at),
                         L("是") if r.deviation_note else ""])
        story += [_table(rows, [30, 42, 24, 12, 8, 18, 28, 10], st), Spacer(1, 4 * mm), _p(L("關鍵扭力與量測值"), st["h2"])]
    for r in recs:
        out = assembly.record_out(r)
        rows = [[L("步驟"), L("檢查項"), L("規格"), L("實測"), L("判定"), L("紀錄人"), L("時間")]]
        for s in out["steps"]:
            for c in s["checks"]:
                if kind == "assembly" and c["kind"] not in assembly.NUMERIC:
                    continue
                e = c.get("entry") or {}
                val = e.get("value") if e.get("value") is not None else e.get("text") or ""
                unit = c.get("unit") or ""
                shown = f"{_n(val) if isinstance(val, float) else val} {unit}".strip()
                rows.append([f"{s['seq']}. {tr.phrase(s['title'], sep=chr(10))}", tr.phrase(c["label"], sep="\n"), assembly.spec_text(c), shown,
                             {"pass": "OK", "fail": "NG", "na": L("不適用")}.get(e.get("result"), ""), e.get("by") or "",
                             _local_s(e.get("at"))])
        if kind == "assembly" and len(rows) == 1:
            continue
        d = out["document"]
        story += [Spacer(1, 3 * mm), _p(f"{r.number}　{d['full_number']} {tr.name('document', d.get('id'), d['title'])}"
                                        f"（{out['wi']['number']} {L('版次')} {out['wi']['rev']}）", st["base"]),
                  _p(f"{L('完成')}：{out['completed_by']} {_local(r.completed_at)}", st["small"]),
                  _table(rows, [38, 34, 30, 24, 12, 18, 26], st)]
        if r.deviation_note:
            story.append(_p(f"{L('特採說明')}（{out['deviation_by']}）：{r.deviation_note}", st["small"]))
    if not recs:
        story.append(_p(L("沒有紀錄。"), st["base"]))
    pdf_brand.build(doc, story)
    return buf.getvalue()


def _local_s(s: str | None) -> str:
    from datetime import datetime

    return _local(datetime.fromisoformat(s)) if s else ""


def spares_pdf(data: dict, m: Machine, company: str, tr: i18n.Translator | None = None) -> bytes:
    tr = tr or i18n.Translator(None, "zh-TW")
    L = tr.label
    st = _styles()
    buf, doc = _doc(f"{m.serial} {L('備品清單')}", company)
    rows = [[L("類別"), L("圖號／料號"), L("名稱"), L("版次"), L("建議數量"), L("單位"), L("更換週期（月）"), L("說明")]]
    for x in data["lines"]:
        rows.append([tr.label(x["category_label"]), x["number"], tr.name(x["kind"], x["id"], x["name"], "\n"), x["revision"] or "",
                     _n(x["quantity"]), tr.phrase(x["unit"]), x["interval_months"] or "", tr.phrase(x["note"], sep="\n")])
    story = [_p(f"{L('備品清單')}　{m.serial}", st["h2"]), _table(rows, [16, 32, 50, 10, 16, 12, 18, 28], st)]
    if not data["lines"]:
        story.append(_p(L("機種沒有設定備品。"), st["base"]))
    pdf_brand.build(doc, story)
    return buf.getvalue()


def doc_pdf(db: Session, x: dict, cfg: dict, company: str) -> bytes:
    """隨機文件：發行 PDF 加核准章，再依設定加客戶版浮水印。"""
    from app.services import approval_stamp, watermark
    from app.storage import get_storage

    v = db.get(DocumentVersion, x["version"]["id"])
    key, _ = _pdf_source(v)
    data = get_storage().read_bytes(key)
    try:
        data = approval_stamp.apply(db, v.document, v, data)
        if cfg["watermark"] and cfg["watermark_text"]:
            data = watermark.stamp_pdf(data, cfg["watermark_text"], f"{company} {x['version']['full_number']}".strip(), 0.12)
    except watermark.WatermarkError as e:
        fail(422, f"{x['version']['full_number']} 的 PDF 無法處理：{e}")
    return data


def build(db: Session, p: ShipPackage, m: Machine, pv: dict, cfg: dict) -> tuple[bytes, int, list[dict], list[tuple[str, bytes]]]:
    """回傳（合併 PDF, 頁數, 內容清單, [(檔名, 個別 PDF)]）；每部分一個書籤。P84：依機台的出貨文件語言與雙語設定產生。"""
    from pypdf import PdfReader, PdfWriter

    from app.services import spares, transmittals

    company = transmittals._company(db)
    lang = machine_lang(m)
    tr = i18n.Translator(db, lang, bool(m.doc_bilingual))
    L = tr.label

    def F(zh: str) -> str:  # 檔名只用單一語言
        return _safe(i18n.label(zh, lang))

    def note(key: str) -> str:  # 外語版的說明只留數字資訊
        return sec[key]["note"] if lang == "zh-TW" else ""

    sec = {s["key"]: s for s in pv["sections"]}
    parts: list[tuple[str, str, bytes, str]] = []  # (書籤, 檔名, 資料, 說明)
    parts.append((L("出貨組態清單"), f"02_{F('出貨組態清單')}.pdf", config_pdf(m, company, tr), note("config")))
    if sec["final_test"]["items"]:
        parts.append((L("出廠檢驗報告"), f"03_{F('出廠檢驗報告')}.pdf", records_pdf(db, m, "final_test", company, tr), note("final_test")))
    if sec.get("precision", {}).get("test_id") and sec["precision"]["status"] == "ok":
        from app.services import precision

        pdf, _ = precision.report_pdf(db, precision.load(db, sec["precision"]["test_id"]))
        parts.append((L("出貨精度檢驗報告"), f"03b_{F('出貨精度檢驗報告')}.pdf", pdf, note("precision")))
    if sec.get("clamp", {}).get("test_id") and sec["clamp"]["status"] == "ok":
        from app.services import clamping

        parts.append((L("夾緊與剎車測試報告"), f"03d_{F('夾緊與剎車測試報告')}.pdf",
                      clamping.report_pdf(db, clamping.load(db, sec["clamp"]["test_id"])), note("clamp")))
    if sec.get("lube", {}).get("record_id") and sec["lube"]["status"] == "ok":
        from app.services import lubrication

        parts.append((L("潤滑加注紀錄"), f"03e_{F('潤滑加注紀錄')}.pdf",
                      lubrication.report_pdf(db, lubrication.load(db, sec["lube"]["record_id"])), note("lube")))
        parts.append((L("潤滑保養表"), f"03f_{F('潤滑保養表')}.pdf", lubrication.chart_pdf(db, m), note("lube")))
    if cfg.get("include_comp_report"):
        from app.services import index_comp

        cj = index_comp.latest_verified(db, m)
        if cj is not None:
            parts.append((L("分度補償報告"), f"03c_{F('分度補償報告')}.pdf", index_comp.report_pdf(db, cj), ""))
    if sec["assembly"]["items"]:
        parts.append((L("組裝紀錄摘要"), f"04_{F('組裝紀錄摘要')}.pdf", records_pdf(db, m, "assembly", company, tr), note("assembly")))
    for n, x in enumerate(sec["docs"]["items"], 1):
        fname = f"05_{F('隨機文件')}/{n:02d}_{x['version']['full_number']}_{_safe(x['label'])}.pdf"
        parts.append((f"{x['label']}（{x['version']['full_number']}）", fname, doc_pdf(db, x, cfg, company), x["version"]["full_number"]))
    sp = spares.machine_spares(db, m)
    parts.append((L("備品清單"), f"06_{F('備品清單')}.pdf", spares_pdf(sp, m, company, tr), note("spares")))
    contents = [{"label": L("合格證"), "note": ""}] + [{"label": t, "note": nt} for t, _, _, nt in parts]
    cert = cert_pdf(db, p, m, contents, company, tr)
    parts.insert(0, (L("合格證"), f"01_{F('合格證')}.pdf", cert, ""))
    w = PdfWriter()
    page = 0
    for title, _, data, _ in parts:
        reader = PdfReader(io.BytesIO(data))
        w.append(reader, outline_item=title)
        page += len(reader.pages)
    w.add_metadata({"/Title": f"{m.serial} {L('出貨文件包')} {p.number}", "/Author": company or "PDM"})
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue(), page, contents, [(f, d) for _, f, d, _ in parts]


def _safe(s: str) -> str:
    return "".join(c for c in s if c not in '\\/:*?"<>|').strip()[:40] or "文件"


def build_zip(db: Session, p: ShipPackage, m: Machine, pdf: bytes, parts: list[tuple[str, bytes]], contents: list[dict]) -> bytes:
    from openpyxl import Workbook

    from app.services import spares
    from app.services.ecn_effectivity import _sheet

    lang = machine_lang(m)

    def F(zh: str) -> str:
        return _safe(i18n.label(zh, lang))

    L = i18n.Translator(db, lang, bool(m.doc_bilingual)).label
    wb = Workbook()
    _sheet(wb, F("清單"), [L("項次"), L("內容"), L("說明")], [[n, c["label"], c["note"]] for n, c in enumerate(contents, 1)],
           [6, 40, 50], first=True)
    lst = io.BytesIO()
    wb.save(lst)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{m.serial}_{F('出貨文件包')}.pdf", pdf)
        for fname, data in parts:
            z.writestr(f"{F('個別文件')}/{fname}", data)
        z.writestr("組裝與出廠檢驗紀錄.xlsx", assembly.export_machine(db, m))
        z.writestr(f"{F('備品清單')}.xlsx", spares.export_machine(spares.machine_spares(db, m), db, lang, bool(m.doc_bilingual)))
        z.writestr(f"{F('清單')}.xlsx", lst.getvalue())
    return buf.getvalue()


# ---------------------------------------------------------------- 下載與客戶連結


def file_of(p: ShipPackage, kind: str) -> tuple[str, str, str]:
    """(storage_key, 檔名, content_type)"""
    if p.status != "approved" or not p.pdf_key:
        fail(409, "文件包核准後才有檔案")
    name = _safe(i18n.label("出貨文件包", (p.snapshot or {}).get("lang") or "zh-TW"))
    if kind == "zip":
        return p.zip_key, f"{p.machine.serial}_{name}_{p.number}.zip", "application/zip"
    return p.pdf_key, f"{p.machine.serial}_{name}_{p.number}.pdf", "application/pdf"


def create_link(db: Session, user: User, p: ShipPackage, days: int | None = None) -> ShipPackage:
    """產生或重新產生客戶連結（舊代碼立即失效）。"""
    _check_editor(user)
    if p.status != "approved":
        fail(409, "文件包核准後才能產生客戶連結")
    days = days or get_config(db)["link_days"]
    if not 1 <= days <= 365:
        fail(422, "有效天數要在 1 到 365 天之間")
    while True:
        token = secrets.token_urlsafe(18)
        if not db.scalar(select(ShipPackage.id).where(ShipPackage.token == token)):
            break
    p.token = token
    p.token_expires_on = today() + timedelta(days=days)
    db.flush()
    audit.log(db, user, "ship_package_link", "machine", p.machine_id, number=p.number, expires_on=p.token_expires_on.isoformat())
    return p


def disable_link(db: Session, user: User, p: ShipPackage) -> ShipPackage:
    _check_editor(user)
    p.token = None
    p.token_expires_on = None
    db.flush()
    audit.log(db, user, "ship_package_unlink", "machine", p.machine_id, number=p.number)
    return p


def resolve(db: Session, token: str) -> ShipPackage:
    p = db.scalar(select(ShipPackage).where(ShipPackage.token == token).options(*_pkg_options())) if token else None
    if not p or p.status != "approved":
        fail(404, "連結無效或已停用，請洽原廠業務")
    if link_state(p) == "expired":
        fail(410, f"連結已在 {p.token_expires_on.isoformat()} 到期，請洽原廠業務重新提供")
    return p


def public_out(db: Session, p: ShipPackage) -> dict:
    from app.services import transmittals

    m = p.machine
    lang = (p.snapshot or {}).get("lang") or "zh-TW"
    md = m.model_document
    return {
        "company": transmittals._company(db),
        "number": p.number,
        "serial": m.serial,
        "model": i18n.Translator(db, lang, bool((p.snapshot or {}).get("bilingual"))).name("document", md.id, md.title),
        "customer": m.customer,
        "shipped_on": _iso_d(m.shipped_on),
        "approved_at": _iso(p.approved_at),
        "expires_on": _iso_d(p.token_expires_on),
        "pages": p.pdf_pages,
        "contents": (p.snapshot or {}).get("contents") or [],
        "lang": (p.snapshot or {}).get("lang") or "zh-TW",
        "bilingual": bool((p.snapshot or {}).get("bilingual")),
    }


def log_download(db: Session, p: ShipPackage, kind: str, ip: str) -> None:
    db.add(ShipPackageDownload(package_id=p.id, kind=kind, ip=(ip or "")[:64]))
    db.flush()


# ---------------------------------------------------------------- 清單、出貨檢查、待辦


def search(db: Session, status: str | None = None, q: str = "", changed: bool = False) -> list[dict]:
    stmt = select(ShipPackage).join(ShipPackage.machine).options(*_pkg_options()).order_by(ShipPackage.id.desc())
    if status:
        stmt = stmt.where(ShipPackage.status == status)
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(ShipPackage.number.ilike(like) | Machine.serial.ilike(like) | Machine.customer.ilike(like))
    rows = [package_brief(db, p) for p in db.scalars(stmt.limit(500)).all()]
    return [r for r in rows if r["changes"]] if changed else rows


def ship_problems(db: Session, m: Machine) -> list[str]:
    if not get_config(db)["require_package"]:
        return []
    p = db.scalar(select(ShipPackage).where(ShipPackage.machine_id == m.id, ShipPackage.status == "approved")
                  .options(*_pkg_options()).order_by(ShipPackage.id.desc()))
    if not p:
        draft = db.scalar(select(ShipPackage.number).where(ShipPackage.machine_id == m.id, ShipPackage.status == "draft"))
        return [f"出貨文件包：{draft} 尚未核准" if draft else "出貨文件包：尚未建立"]
    ch = changes(db, p)
    return [f"出貨文件包：{p.number} 內容已變更（{'、'.join(ch[:3])}），請作廢後重做"] if ch else []


def counts_for(db: Session, user: User) -> dict:
    if not can_approve(db, user):
        return {"ship_packages_pending": 0}
    n = db.scalar(select(func.count()).select_from(ShipPackage).where(ShipPackage.status == "draft")) or 0
    return {"ship_packages_pending": n}

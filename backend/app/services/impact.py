"""P22：設計變更影響分析。

對一組要變更的文件，列出連帶影響：同圖號文件、上層組立、發圖紀錄、交付項目、料號、外購件，
以及進行中的工作（簽出、審核、其他變更單、未結的審查意見）。ECR 送審時凍結一份，ECN 結案後列出待重發的收件單位。
"""

import io
from collections import OrderedDict

from openpyxl import Workbook
from openpyxl.styles import Font
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    ChangeNotice,
    ChangeNoticeItem,
    ChangeRequest,
    Deliverable,
    DocState,
    Document,
    ECNStatus,
    ECRStatus,
    Item,
    ItemStatus,
    Markup,
    MarkupStatus,
    PartDocument,
    ReviewItem,
    ReviewKind,
    ReviewRequest,
    ReviewStatus,
    Transmittal,
    TransmittalItem,
    TransmittalStatus,
    User,
    ecr_documents,
    utcnow,
)
from app.services import audit, bom, transmittals, versioning
from app.services.versioning import VersioningError

CATEGORIES = ("suggestions", "parents", "transmittals", "deliverables", "items", "parts", "stacks", "fmeas", "requirements", "warnings")
OPEN_ECR = (ECRStatus.draft, ECRStatus.in_review, ECRStatus.approved, ECRStatus.returned)
STATE_LABEL = {"in_work": "工作中", "in_review": "審核中", "released": "已發行", "obsolete": "已作廢"}
ITEM_STATUS_LABEL = {"draft": "草稿", "active": "使用中", "inactive": "停用"}
ROLE_LABEL = {"datasheet": "規格書／型錄", "model": "3D 模型", "drawing": "2D 圖面", "other": "其他"}
WARNING_LABEL = {
    "state": "狀態",
    "checkout": "簽出中",
    "review": "審核中",
    "ecr": "其他 ECR",
    "ecn": "其他 ECN",
    "markups": "審查意見",
}


def _brief(doc: Document) -> dict:
    return bom.doc_brief(doc)


def _flatten(entries: list[dict], path: list[str], level: int, out: "OrderedDict[int, dict]") -> None:
    for e in entries:
        p = path + [e["number"]]
        top = not e["used_in"] and not e["cycle"]
        prev = out.get(e["id"])
        if prev is None or level < prev["level"]:
            out[e["id"]] = {
                "id": e["id"],
                "number": e["number"],
                "title": e["title"],
                "doc_type": e["doc_type"],
                "state": e["state"],
                "released_revision": e["released_revision"],
                "level": level,
                "path": p,
                "quantity": e["quantity"],
                "unit": e["unit"],
                "top": top,
                "cycle": e["cycle"],
            }
        if not e["cycle"]:
            _flatten(e["used_in"], p, level + 1, out)


def open_work(db: Session, d: Document) -> dict:
    """文件進行中的工作：發行審核單（審核中或退回修改）、未結的 ECR、進行中的 ECN。"""
    reviews = db.scalars(
        select(ReviewRequest)
        .join(ReviewItem, ReviewItem.request_id == ReviewRequest.id)
        .where(
            ReviewItem.document_id == d.id,
            ReviewRequest.kind == ReviewKind.release,
            ReviewRequest.status.in_([ReviewStatus.in_progress, ReviewStatus.returned]),
        )
    ).all()
    ecrs = db.scalars(
        select(ChangeRequest)
        .join(ecr_documents, ecr_documents.c.ecr_id == ChangeRequest.id)
        .where(ecr_documents.c.document_id == d.id, ChangeRequest.status.in_(OPEN_ECR))
        .order_by(ChangeRequest.id)
    ).all()
    ecns = db.scalars(
        select(ChangeNotice)
        .join(ChangeNoticeItem)
        .where(ChangeNoticeItem.document_id == d.id, ChangeNotice.status == ECNStatus.open)
        .order_by(ChangeNotice.id)
    ).all()
    return {"reviews": list(reviews), "ecrs": list(ecrs), "ecns": list(ecns)}


def analyze(
    db: Session,
    docs: list[Document],
    *,
    exclude_ecr_id: int | None = None,
    exclude_ecn_id: int | None = None,
    executed: bool = False,
) -> dict:
    """分析一組文件的變更影響。executed=True 表示 ECN 已執行（文件本來就在修改中），不再列狀態、簽出與審核警示。"""
    source_ids = {d.id for d in docs}
    suggestions: "OrderedDict[int, dict]" = OrderedDict()
    parents, trans, delivs, items, parts, stacks, fmeas, reqs, warnings = [], [], [], [], [], [], [], [], []

    def src(d: Document) -> dict:
        return {"source_id": d.id, "source_number": d.full_number}

    for d in docs:
        # 同圖號文件（3D ↔ 2D）
        if d.doc_number:
            comps = db.scalars(
                select(Document).where(
                    Document.doc_number == d.doc_number, Document.id != d.id, Document.state != DocState.obsolete
                )
            ).all()
            for c in comps:
                if c.id in source_ids:
                    continue
                s = suggestions.get(c.id)
                if s is None or s["kind"] != "companion":
                    suggestions[c.id] = {
                        **_brief(c), "key": f"s{c.id}", "kind": "companion", "suggest": True,
                        "reason": f"與 {d.full_number} 同圖號", "source_ids": [d.id],
                    }
                elif d.id not in s["source_ids"]:
                    s["source_ids"].append(d.id)

        # 上層組立
        flat: "OrderedDict[int, dict]" = OrderedDict()
        _flatten(bom.where_used(db, document=d, recursive=True), [d.full_number], 1, flat)
        for p in flat.values():
            parents.append({**src(d), **p, "key": f"p{d.id}-{p['id']}"})
            if p["id"] in source_ids:
                continue
            s = suggestions.get(p["id"])
            if s is None:
                suggestions[p["id"]] = {
                    **{k: p[k] for k in ("id", "number", "title", "doc_type", "state", "released_revision")},
                    "revision": "", "key": f"s{p['id']}", "kind": "parent", "suggest": False,
                    "reason": f"組立用到 {d.full_number}" + ("（頂層）" if p["top"] else ""), "source_ids": [d.id],
                }
            elif d.id not in s["source_ids"]:
                s["source_ids"].append(d.id)

        # 發圖紀錄：仍有效（已發出／已回覆）的發圖單
        tis = db.scalars(
            select(TransmittalItem)
            .join(Transmittal)
            .where(
                TransmittalItem.document_id == d.id,
                Transmittal.status.in_([TransmittalStatus.issued, TransmittalStatus.replied]),
            )
            .order_by(Transmittal.id)
        ).all()
        for i in tis:
            t = i.transmittal
            trans.append(
                {
                    **src(d), "key": f"t{d.id}-{t.id}", "transmittal_id": t.id, "number": t.number,
                    "recipient_id": t.recipient_id, "recipient_name": t.recipient_name, "purpose": t.purpose.value,
                    "purpose_label": transmittals.PURPOSE_LABEL[t.purpose.value], "status": t.status.value,
                    "revision": i.version.revision, "reply_code": t.reply_code,
                    "issued_on": t.issued_at.date().isoformat() if t.issued_at else None,
                    "project_id": t.project_id,
                }
            )

        # 交付項目
        for dv in db.scalars(select(Deliverable).where(Deliverable.document_id == d.id).order_by(Deliverable.id)).all():
            delivs.append(
                {
                    **src(d), "key": f"d{d.id}-{dv.id}", "id": dv.id, "project_id": dv.project_id,
                    "project": f"{dv.project.code} {dv.project.name}" if dv.project else "", "milestone": dv.milestone,
                    "title": dv.title, "due_date": dv.due_date.isoformat() if dv.due_date else None, "waived": dv.waived,
                }
            )

        # 料號
        if d.doc_number:
            it = db.scalar(select(Item).where(Item.number == d.doc_number))
            if it and not any(x["id"] == it.id for x in items):
                items.append(
                    {
                        **src(d), "key": f"i{it.id}", "id": it.id, "number": it.number, "name": it.name,
                        "status": it.status.value, "status_label": ITEM_STATUS_LABEL[it.status.value],
                        "released_revision": it.released_revision,
                        "note": "新版發行後會同步 ERP" if it.status == ItemStatus.active else "",
                    }
                )

        # 外購件
        for link in db.scalars(select(PartDocument).where(PartDocument.document_id == d.id)).all():
            parts.append(
                {
                    **src(d), "key": f"x{d.id}-{link.part_id}", "id": link.part_id, "part_number": link.part.part_number,
                    "name": link.part.name, "role": link.role.value, "role_label": ROLE_LABEL[link.role.value],
                }
            )

        # 公差分析（P38）
        from app.services import tolerance_stacks

        for st in tolerance_stacks.for_impact(db, d):
            stacks.append({**src(d), "key": f"ts{d.id}-{st['id']}", **st,
                           "role_label": "組立" if st["role"] == "assembly" else "尺寸鏈零件",
                           "status_label": tolerance_stacks.STATUS.get(st["status"], st["status"]),
                           "result_label": tolerance_stacks.RESULTS.get(st["result"], "")})

        # DFMEA（P40）
        from app.services import fmea

        for fm in fmea.for_impact(db, d):
            fmeas.append({**src(d), "key": f"fm{d.id}-{fm['id']}", **fm,
                          "role_label": "分析對象" if fm["role"] == "target" else "對策關聯文件",
                          "status_label": fmea.STATUS.get(fm["status"], fm["status"]) + ("（需重新檢討）" if fm["needs_review"] else "")})

        # 需求追溯（P42）
        from app.services import requirements

        for rq in requirements.for_impact(db, d):
            reqs.append({**src(d), "key": f"rq{d.id}-{rq['id']}", **rq})

        # 進行中的工作
        def warn(kind: str, text: str, link: str = "") -> None:
            warnings.append({**src(d), "key": f"w{d.id}-{kind}-{text}", "kind": kind, "label": WARNING_LABEL[kind], "text": text, "link": link})

        if not executed:
            if d.state == DocState.obsolete:
                warn("state", "已作廢，不能變更", f"/documents/{d.id}")
            elif d.state != DocState.released:
                warn("state", f"目前是「{STATE_LABEL[d.state.value]}」，ECN 執行時必須是已發行", f"/documents/{d.id}")
            if d.checkout:
                warn("checkout", f"{d.checkout.user.display_name} 簽出中", f"/documents/{d.id}")
        work = open_work(db, d)
        if not executed:
            for req in work["reviews"]:
                warn("review", f"發行審核單 {req.number} 進行中", f"/reviews/{req.id}")
        for e in work["ecrs"]:
            if e.id != exclude_ecr_id and not (exclude_ecn_id and any(n.id == exclude_ecn_id for n in e.notices)):
                warn("ecr", f"{e.number} {e.title} 也在變更這份文件", f"/changes/ecr/{e.id}")
        for n in work["ecns"]:
            if n.id != exclude_ecn_id:
                warn("ecn", f"{n.number} {n.title} 進行中", f"/changes/ecn/{n.id}")
        cnt = db.scalar(
            select(func.count(Markup.id)).where(
                Markup.document_id == d.id, Markup.status.in_([MarkupStatus.open, MarkupStatus.answered])
            )
        )
        if cnt:
            warn("markups", f"{cnt} 條審查意見未結", f"/documents/{d.id}?tab=markups")

    recipients = {t["recipient_id"] or f"n:{t['recipient_name']}" for t in trans}
    projects = {x["project_id"] for x in delivs} | {d.project_id for d in docs if d.project_id}
    return {
        "generated_at": utcnow().isoformat(),
        "sources": [_brief(d) for d in docs],
        "suggestions": list(suggestions.values()),
        "parents": parents,
        "transmittals": trans,
        "deliverables": delivs,
        "items": items,
        "parts": parts,
        "stacks": stacks,
        "fmeas": fmeas,
        "requirements": reqs,
        "warnings": warnings,
        "summary": {
            "documents": len(docs),
            "suggestions": len(suggestions),
            "parents": len({p["id"] for p in parents}),
            "top_assemblies": len({p["id"] for p in parents if p["top"]}),
            "recipients": len(recipients),
            "transmittals": len({t["transmittal_id"] for t in trans}),
            "projects": len(projects),
            "warnings": len(warnings),
            "stacks": len({x["id"] for x in stacks}),
            "fmeas": len({x["id"] for x in fmeas}),
            "requirements": len({x["id"] for x in reqs}),
        },
    }


def diff(snapshot: dict | None, live: dict) -> dict | None:
    """凍結版與目前結果的差異：每一類列出新增的 key 與已移除的整列。"""
    if not snapshot:
        return None
    out = {}
    for cat in CATEGORIES:
        old = {r["key"]: r for r in snapshot.get(cat, [])}
        new = {r["key"] for r in live.get(cat, [])}
        out[cat] = {"added": [k for k in new if k not in old], "removed": [r for k, r in old.items() if k not in new]}
    out["changed"] = any(v["added"] or v["removed"] for v in out.values() if isinstance(v, dict))
    return out


def for_ecr(db: Session, ecr: ChangeRequest) -> dict:
    return analyze(db, list(ecr.documents), exclude_ecr_id=ecr.id)


def freeze(db: Session, ecr: ChangeRequest) -> None:
    """ECR 送審（含退回後重新送出）時凍結影響清單。"""
    ecr.impact_snapshot = for_ecr(db, ecr)
    ecr.impact_at = utcnow()


def for_ecn(db: Session, ecn: ChangeNotice) -> dict:
    return analyze(
        db,
        [i.document for i in ecn.items],
        exclude_ecn_id=ecn.id,
        exclude_ecr_id=ecn.ecr_id,
        executed=bool(ecn.executed_at),
    )


# ---------------------------------------------------------------- 待重發


def _group_key(t: Transmittal) -> str:
    return f"r{t.recipient_id}" if t.recipient_id else f"n:{t.recipient_name}"


def reissue_groups(db: Session, ecn: ChangeNotice) -> list[dict]:
    """ECN 的文件中，拿到舊版的收件單位，依收件單位分組。"""
    from app.services.changes import item_done

    reissued = db.scalars(
        select(Transmittal).where(Transmittal.ecn_id == ecn.id, Transmittal.status != TransmittalStatus.cancelled).order_by(Transmittal.id)
    ).all()
    groups: "OrderedDict[str, dict]" = OrderedDict()

    def group_for(t: Transmittal) -> dict:
        key = _group_key(t)
        g = groups.get(key)
        if g is None:
            g = groups[key] = {
                "key": key, "recipient_id": t.recipient_id, "recipient_name": t.recipient_name,
                "purpose": t.purpose.value, "purpose_label": transmittals.PURPOSE_LABEL[t.purpose.value],
                "project_ids": [], "rows": [], "reissued": [], "ready": 0, "pending": 0,
            }
        return g

    for item in ecn.items:
        doc = item.document
        new_rev = item.to_version.revision if item.to_version else None
        done = item_done(item)
        latest: dict[str, TransmittalItem] = {}
        for ti in db.scalars(
            select(TransmittalItem)
            .join(Transmittal)
            .where(
                TransmittalItem.document_id == doc.id,
                Transmittal.status.in_([TransmittalStatus.issued, TransmittalStatus.replied]),
            )
            .order_by(Transmittal.id)
        ).all():
            latest[_group_key(ti.transmittal)] = ti
        for key, ti in latest.items():
            t = ti.transmittal
            old = ti.version.revision
            if new_rev and versioning.revision_key(old) >= versioning.revision_key(new_rev):
                continue  # 已經拿到新版
            if not new_rev and t.ecn_id == ecn.id:
                continue
            g = group_for(t)
            if t.id > max((x["transmittal_id"] for x in g["rows"]), default=0):
                g["purpose"], g["purpose_label"] = t.purpose.value, transmittals.PURPOSE_LABEL[t.purpose.value]
            if t.project_id and t.project_id not in g["project_ids"]:
                g["project_ids"].append(t.project_id)
            rel = doc.latest_released_version
            g["rows"].append(
                {
                    "document_id": doc.id, "number": doc.doc_number, "title": doc.title, "doc_type": doc.doc_type.value,
                    "old_revision": old, "old_number": ti.version.full_number, "transmittal_id": t.id,
                    "transmittal_number": t.number, "new_revision": rel.revision if done and rel else new_rev,
                    "ready": done, "reissued": False,
                }
            )
    for t in reissued:
        g = groups.get(_group_key(t))
        if g is None:
            continue
        g["reissued"].append({"id": t.id, "number": t.number, "status": t.status.value})
        ids = {i.document_id for i in t.items}
        for r in g["rows"]:
            if r["document_id"] in ids:
                r["reissued"] = True
    for g in groups.values():
        g["ready"] = sum(1 for r in g["rows"] if r["ready"] and not r["reissued"])
        g["pending"] = sum(1 for r in g["rows"] if not r["reissued"])
    return list(groups.values())


def create_reissue(db: Session, user: User, ecn: ChangeNotice, key: str) -> Transmittal:
    g = next((x for x in reissue_groups(db, ecn) if x["key"] == key), None)
    if g is None:
        raise VersioningError(404, "找不到這個收件單位")
    rows = [r for r in g["rows"] if r["ready"] and not r["reissued"]]
    if not rows:
        raise VersioningError(409, "沒有可重發的文件：新版次還沒發行，或已經開過重發的發圖單")
    data = {
        "purpose": g["purpose"],
        "subject": f"依 {ecn.number} 重發：{ecn.title}"[:255],
        "note": f"{ecn.number} 變更後的新版次，取代先前發出的舊版。",
    }
    if g["recipient_id"]:
        data["recipient_id"] = g["recipient_id"]
    if len(g["project_ids"]) == 1:
        data["project_id"] = g["project_ids"][0]
    try:
        t = transmittals.create(db, user, data)
        if not g["recipient_id"]:
            t.recipient_name = g["recipient_name"]
        t.ecn_id = ecn.id
        for r in rows:
            transmittals.add_item(db, t, r["document_id"], note=f"取代 {r['old_number']}"[:255])
    except transmittals.TransmittalError as e:
        raise VersioningError(e.status, e.detail) from e
    audit.log(db, user, "transmittal_reissue", "transmittal", t.id, number=t.number, ecn=ecn.number, documents=len(rows))
    return t


def pending_reissue(db: Session, ecn: ChangeNotice) -> int:
    return sum(1 for g in reissue_groups(db, ecn) if g["ready"])


# ---------------------------------------------------------------- 匯出


def export_excel(result: dict, title: str) -> bytes:
    from app.services.bom import DOC_TYPE_LABEL

    wb = Workbook()
    ws = wb.active
    ws.title = "摘要"
    s = result["summary"]
    ws.append([title])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append(["分析時間", result["generated_at"][:16].replace("T", " ")])
    ws.append(["變更文件", "、".join(f"{d['number']} {d['title']}" for d in result["sources"])])
    for label, k in (
        ("建議一起改", "suggestions"), ("上層組立", "parents"), ("頂層組立", "top_assemblies"),
        ("收件單位", "recipients"), ("發圖單", "transmittals"), ("專案", "projects"), ("警示", "warnings"),
    ):
        ws.append([label, s[k]])
    sheets = [
        ("建議一起改", ["圖號", "品名", "類型", "狀態", "原因", "預設勾選"],
         lambda r: [r["number"], r["title"], DOC_TYPE_LABEL.get(r["doc_type"], ""), STATE_LABEL.get(r["state"], ""), r["reason"], "是" if r["suggest"] else ""],
         "suggestions"),
        ("上層組立", ["變更文件", "組立", "品名", "階層", "路徑", "用量", "狀態", "頂層"],
         lambda r: [r["source_number"], r["number"], r["title"], r["level"], " > ".join(r["path"]), r["quantity"],
                    STATE_LABEL.get(r["state"], ""), "是" if r["top"] else ""],
         "parents"),
        ("發圖紀錄", ["變更文件", "發圖單", "收件單位", "目的", "發出版次", "發出日", "回覆"],
         lambda r: [r["source_number"], r["number"], r["recipient_name"], r["purpose_label"], r["revision"], r["issued_on"] or "", r["reply_code"]],
         "transmittals"),
        ("交付項目", ["變更文件", "專案", "階段", "交付項目", "到期日"],
         lambda r: [r["source_number"], r["project"], r["milestone"], r["title"], r["due_date"] or ""],
         "deliverables"),
        ("料號與外購件", ["變更文件", "種類", "編號", "名稱", "狀態／關係", "說明"],
         None, None),
        ("公差分析", ["變更文件", "分析", "標題", "關係", "狀態", "判定"],
         lambda r: [r["source_number"], r["number"], r["title"], r["role_label"], r["status_label"], r["result_label"]],
         "stacks"),
        ("DFMEA", ["變更文件", "分析", "標題", "關係", "狀態", "AP 高", "未結案 H"],
         lambda r: [r["source_number"], r["number"], r["title"], r["role_label"], r["status_label"], r["h"], r["open_h"]],
         "fmeas"),
        ("需求", ["變更文件", "需求", "條號", "標題", "目標", "優先度", "驗證狀態", "關聯方式"],
         lambda r: [r["source_number"], r["number"], r["code"], r["title"], r["target_text"], r["priority_label"], r["verify_label"], r["via"]],
         "requirements"),
        ("進行中的工作", ["變更文件", "種類", "說明"],
         lambda r: [r["source_number"], r["label"], r["text"]],
         "warnings"),
    ]
    for name, header, row, cat in sheets:
        w = wb.create_sheet(name)
        w.append(header)
        for c in w[1]:
            c.font = Font(bold=True)
        if cat:
            for r in result.get(cat, []):
                w.append(row(r))
        else:
            for r in result["items"]:
                w.append([r["source_number"], "料號", r["number"], r["name"], r["status_label"], r["note"]])
            for r in result["parts"]:
                w.append([r["source_number"], "外購件", r["part_number"], r["name"], r["role_label"], ""])
        for col in w.columns:
            w.column_dimensions[col[0].column_letter].width = 18
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

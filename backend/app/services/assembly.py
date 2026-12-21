"""組立作業指導書與組裝紀錄（P75）。

- 工程師替組立（或零件）寫作業指導書：步驟、圖片、注意事項、工具與治具、零件、要確認的扭力／量測／確認／記錄項目
- 現場依機台序號在平板上逐步組裝並留下紀錄：數值依規格自動判定 OK／NG，NG 要寫說明，可拍照；每步完成要簽名
- 紀錄開始時凍結指導書內容，指導書之後改版不影響進行中的紀錄
- 有 NG 的紀錄要工程師以上寫原因特採放行才能完成；已完成的紀錄只有管理員能重新開啟
- 機台改成已出貨時檢查應做的組裝紀錄（關閉／提醒／擋下）
"""

from __future__ import annotations

import io
import math
import uuid
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    AssemblyEntry,
    AssemblyRecord,
    Document,
    Machine,
    Role,
    SystemSetting,
    User,
    WorkInstruction,
    WorkInstructionStep,
    utcnow,
)
from app.services import audit, bom
from app.services.notify import notify
from app.services.versioning import VersioningError

KEY = "assembly_settings"
DEFAULTS = {"ship_check": "warn"}
SHIP_CHECK = {"off": "關閉", "warn": "提醒", "block": "擋下"}
WI_STATUS = {"draft": "草稿", "released": "已發行", "obsolete": "已作廢"}
WI_KINDS = {"assembly": "組裝", "final_test": "出廠檢驗"}
REC_KINDS = {**WI_KINDS, "calibration": "精度校正"}  # P77：精度校正紀錄沿用出廠檢驗指導書，屬於服務工單
REC_STATUS = {"in_progress": "進行中", "completed": "已完成"}
KINDS = {"torque": "扭力", "measure": "量測", "check": "確認", "text": "記錄"}
NUMERIC = ("torque", "measure")
DEFAULT_UNIT = {"torque": "N·m", "measure": "mm"}
DONE = "_done"
MAX_STEPS = 100
MAX_CHECKS = 30
EPS = 1e-9


def fail(status: int, message: str):
    raise VersioningError(status, message)


def _iso(v: datetime | None) -> str | None:
    return bom._aware(v).isoformat() if v else None


def _name(u: User | None) -> str:
    return (u.display_name or u.username) if u else ""


def _is_editor(user: User) -> bool:
    return user.role in (Role.admin, Role.engineer)


def _check_editor(user: User) -> None:
    if not _is_editor(user):
        fail(403, "只有工程師與管理員可以編輯作業指導書")


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = dict(row.value) if row else {}
    mode = v.get("ship_check", DEFAULTS["ship_check"])
    return {"ship_check": mode if mode in SHIP_CHECK else DEFAULTS["ship_check"]}


def save_config(db: Session, value: dict, user: User) -> dict:
    mode = (value or {}).get("ship_check", DEFAULTS["ship_check"])
    if mode not in SHIP_CHECK:
        fail(422, "出貨檢查要是關閉、提醒或擋下")
    cfg = {"ship_check": mode}
    row = db.get(SystemSetting, KEY) or SystemSetting(key=KEY)
    row.value = cfg
    row.updated_by_id = user.id
    db.add(row)
    audit.log(db, user, "assembly_settings", "system", None, **cfg)
    db.flush()
    return cfg


# ---------------------------------------------------------------- 檢查項規格與判定


def _num(v, label: str) -> float | None:
    if v is None or v == "":
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        fail(422, f"{label}要是數字")
    if not math.isfinite(x):
        fail(422, f"{label}要是數字")
    return x


def clean_check(raw: dict, n: int) -> dict:
    """整理一個檢查項。key 沒給就自動編；數值類 upper／lower 是相對公稱的上下公差（lower 通常是負值或 0）。"""
    if not isinstance(raw, dict):
        fail(422, "檢查項格式不正確")
    kind = raw.get("kind") or "check"
    if kind not in KINDS:
        fail(422, "檢查項種類要是扭力、量測、確認或記錄")
    label = str(raw.get("label") or "").strip()[:100]
    key = str(raw.get("key") or "").strip()[:30] or f"c{n}"
    if key == DONE or not key.replace("_", "").replace("-", "").isalnum():
        fail(422, "檢查項代號只能用英數字")
    out = {
        "key": key,
        "label": label,
        "kind": kind,
        "nominal": None,
        "upper": None,
        "lower": None,
        "unit": str(raw.get("unit") or "").strip()[:12],
        "required": bool(raw.get("required", True)),
        "photo": bool(raw.get("photo", False)),
    }
    if kind in NUMERIC:
        lbl = label or KINDS[kind]
        out["nominal"] = _num(raw.get("nominal"), f"「{lbl}」的規定值")
        out["upper"] = _num(raw.get("upper"), f"「{lbl}」的上公差")
        out["lower"] = _num(raw.get("lower"), f"「{lbl}」的下公差")
        if out["upper"] is not None and out["lower"] is not None and out["upper"] < out["lower"]:
            fail(422, f"「{lbl}」的上公差不能小於下公差")
        out["unit"] = out["unit"] or DEFAULT_UNIT[kind]
    return out


def limits(c: dict) -> tuple[float | None, float | None]:
    nom = c.get("nominal")
    if nom is None:
        return None, None
    lo = nom + c["lower"] if c.get("lower") is not None else None
    hi = nom + c["upper"] if c.get("upper") is not None else None
    return lo, hi


def spec_text(c: dict) -> str:
    if c["kind"] not in NUMERIC or c.get("nominal") is None:
        return ""
    lo, hi = limits(c)
    u = c.get("unit") or ""

    def f(x):
        return f"{x:g}"

    if lo is not None and hi is not None:
        return f"{f(lo)}～{f(hi)} {u}（{f(c['nominal'])}）".strip()
    if lo is not None:
        return f"≥ {f(lo)} {u}".strip()
    if hi is not None:
        return f"≤ {f(hi)} {u}".strip()
    return f"{f(c['nominal'])} {u}".strip()


def judge(c: dict, value: float) -> str:
    lo, hi = limits(c)
    tol = EPS * max(1.0, abs(value), abs(lo or 0), abs(hi or 0))
    if lo is not None and value < lo - tol:
        return "fail"
    if hi is not None and value > hi + tol:
        return "fail"
    return "pass"


def release_problems(steps: list[dict]) -> list[str]:
    out = []
    if not steps:
        out.append("至少要有一個步驟")
    for s in steps:
        if not (s.get("title") or "").strip():
            out.append(f"步驟 {s['seq']} 沒有標題")
        for c in s.get("checks") or []:
            name = f"步驟 {s['seq']}「{c['label'] or KINDS[c['kind']]}」"
            if not c["label"]:
                out.append(f"步驟 {s['seq']} 有檢查項沒寫名稱")
            if c["kind"] in NUMERIC and (c["nominal"] is None or (c["upper"] is None and c["lower"] is None)):
                out.append(f"{name} 要填規定值與上公差或下公差")
    return out


# ---------------------------------------------------------------- 指導書


def _wi_options():
    return (
        selectinload(WorkInstruction.steps),
        selectinload(WorkInstruction.document),
        selectinload(WorkInstruction.created_by),
        selectinload(WorkInstruction.released_by),
    )


def load_wi(db: Session, wi_id: int) -> WorkInstruction:
    wi = db.scalar(select(WorkInstruction).where(WorkInstruction.id == wi_id).options(*_wi_options()))
    if not wi:
        fail(404, "找不到作業指導書")
    return wi


def _next_number(db: Session, model, prefix: str) -> str:
    year = utcnow().year
    head = f"{prefix}-{year}-"
    last = db.scalar(select(func.max(model.number)).where(model.number.like(f"{head}%")))
    n = int(last[len(head):]) + 1 if last and last[len(head):].isdigit() else 1
    return f"{head}{n:04d}"


def _doc_brief(d: Document | None) -> dict | None:
    if not d:
        return None
    latest = d.latest_released_version
    return {"id": d.id, "doc_number": d.doc_number, "full_number": d.full_number, "title": d.title,
            "doc_type": d.doc_type.value, "released_revision": latest.revision if latest else None}


def is_stale(wi: WorkInstruction) -> bool:
    if wi.status != "released":
        return False
    latest = wi.document.latest_released_version
    return bool(latest and wi.based_on_revision and latest.revision != wi.based_on_revision)


def image_url(key: str) -> str | None:
    return f"/api/assembly/photos/{key}" if key else None


def step_out(s: WorkInstructionStep | dict) -> dict:
    g = s.get if isinstance(s, dict) else lambda k, d=None: getattr(s, k, d)
    checks = [dict(c, spec=spec_text(c), kind_label=KINDS.get(c["kind"], c["kind"])) for c in (g("checks") or [])]
    key = g("image_key") or ""
    return {"seq": g("seq"), "title": g("title") or "", "body": g("body") or "", "caution": g("caution") or "",
            "tools": g("tools") or "", "parts": g("parts") or "", "image_key": key, "image_url": image_url(key),
            "image_w": g("image_w") or 0, "image_h": g("image_h") or 0, "checks": checks}


def wi_brief(wi: WorkInstruction) -> dict:
    return {
        "id": wi.id,
        "number": wi.number,
        "kind": wi.kind,
        "kind_label": WI_KINDS.get(wi.kind, wi.kind),
        "rev": wi.rev,
        "title": wi.title,
        "status": wi.status,
        "status_label": WI_STATUS.get(wi.status, wi.status),
        "document": _doc_brief(wi.document),
        "based_on_revision": wi.based_on_revision,
        "stale": is_stale(wi),
        "step_count": len(wi.steps),
        "check_count": sum(len(s.checks or []) for s in wi.steps),
        "created_by": _name(wi.created_by),
        "released_by": _name(wi.released_by),
        "released_at": _iso(wi.released_at),
        "updated_at": _iso(wi.updated_at),
    }


def wi_out(wi: WorkInstruction) -> dict:
    from app.services import control_plans

    steps = [step_out(s) for s in wi.steps]
    control_plans.annotate_steps(control_plans.session_of(wi), wi.document_id, steps)  # P81：CC／SC 標記
    return {**wi_brief(wi), "note": wi.note, "steps": steps,
            "problems": release_problems([{**s, "checks": s["checks"]} for s in steps]) if wi.status == "draft" else []}


def _kind(kind: str | None) -> str:
    kind = kind or "assembly"
    if kind not in WI_KINDS:
        fail(422, "指導書種類要是組裝或出廠檢驗")
    return kind


def for_document(db: Session, doc_id: int, kind: str = "assembly") -> dict:
    kind = _kind(kind)
    doc = db.get(Document, doc_id)
    if not doc:
        fail(404, "找不到文件")
    rows = db.scalars(
        select(WorkInstruction).where(WorkInstruction.document_id == doc_id, WorkInstruction.kind == kind)
        .options(*_wi_options()).order_by(WorkInstruction.rev.desc())
    ).all()
    others = db.execute(select(WorkInstruction.kind, func.count()).where(WorkInstruction.document_id == doc_id,
                                                                         WorkInstruction.status != "obsolete")
                        .group_by(WorkInstruction.kind)).all()
    released = next((w for w in rows if w.status == "released"), None)
    draft = next((w for w in rows if w.status == "draft"), None)
    n_records = db.scalar(select(func.count()).select_from(AssemblyRecord).where(AssemblyRecord.document_id == doc_id,
                                                                                 AssemblyRecord.kind == kind)) or 0
    return {
        "kind": kind,
        "kinds": {k: n for k, n in others},
        "document": _doc_brief(doc),
        "released": wi_out(released) if released else None,
        "draft": wi_out(draft) if draft else None,
        "history": [wi_brief(w) for w in rows],
        "record_count": n_records,
    }


def search_wi(db: Session, q: str = "", status: str | None = None, stale: bool = False, kind: str | None = None) -> list[dict]:
    stmt = select(WorkInstruction).join(WorkInstruction.document).options(*_wi_options()).order_by(WorkInstruction.id.desc())
    if kind:
        stmt = stmt.where(WorkInstruction.kind == _kind(kind))
    if status:
        stmt = stmt.where(WorkInstruction.status == status)
    elif not stale:
        stmt = stmt.where(WorkInstruction.status != "obsolete")
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(WorkInstruction.number.ilike(like) | WorkInstruction.title.ilike(like)
                          | Document.doc_number.ilike(like) | Document.title.ilike(like))
    rows = [wi_brief(w) for w in db.scalars(stmt.limit(500)).all()]
    return [r for r in rows if r["stale"]] if stale else rows


def create_wi(db: Session, user: User, document_id: int, title: str = "", kind: str = "assembly") -> WorkInstruction:
    _check_editor(user)
    kind = _kind(kind)
    doc = db.get(Document, document_id)
    if not doc:
        fail(404, "找不到文件")
    same = (WorkInstruction.document_id == doc.id, WorkInstruction.kind == kind)
    if db.scalar(select(WorkInstruction.id).where(*same, WorkInstruction.status == "draft")):
        fail(409, f"這份文件已經有{WI_KINDS[kind]}指導書草稿")
    if db.scalar(select(WorkInstruction.id).where(*same, WorkInstruction.status == "released")):
        fail(409, f"這份文件已經有發行的{WI_KINDS[kind]}指導書，請用「開新版」修改")
    latest = doc.latest_released_version
    default_title = f"{doc.title} 組裝作業指導書" if kind == "assembly" else f"{doc.title} 出廠檢驗"
    wi = WorkInstruction(number=_next_number(db, WorkInstruction, "WI"), document=doc, rev=1, kind=kind,
                         title=(title or "").strip()[:200] or default_title,
                         based_on_revision=latest.revision if latest else None, created_by_id=user.id)
    db.add(wi)
    db.flush()
    audit.log(db, user, "wi_create", "work_instruction", wi.id, number=wi.number, document=doc.id)
    return wi


def _check_draft(wi: WorkInstruction) -> None:
    if wi.status != "draft":
        fail(409, "只有草稿可以修改，已發行的請用「開新版」")


def update_wi(db: Session, wi: WorkInstruction, user: User, data: dict) -> WorkInstruction:
    """整份草稿一起存：標題、備註、步驟（依傳入順序重新編號）。"""
    _check_editor(user)
    _check_draft(wi)
    if "title" in data:
        title = str(data.get("title") or "").strip()[:200]
        if not title:
            fail(422, "請填寫指導書名稱")
        wi.title = title
    if "note" in data:
        wi.note = str(data.get("note") or "")[:4000]
    if "steps" in data:
        raw = data.get("steps") or []
        if len(raw) > MAX_STEPS:
            fail(422, f"步驟最多 {MAX_STEPS} 個")
        old_keys = {s.image_key for s in wi.steps if s.image_key}
        steps = []
        for i, s in enumerate(raw, 1):
            if not isinstance(s, dict):
                fail(422, "步驟格式不正確")
            checks_raw = s.get("checks") or []
            if len(checks_raw) > MAX_CHECKS:
                fail(422, f"每個步驟的檢查項最多 {MAX_CHECKS} 個")
            checks = [clean_check(c, n) for n, c in enumerate(checks_raw, 1)]
            keys = [c["key"] for c in checks]
            if len(set(keys)) != len(keys):
                fail(422, f"步驟 {i} 的檢查項代號重複")
            key = str(s.get("image_key") or "")
            if key and key not in old_keys and not key.startswith(f"assembly/wi/{wi.id}/"):
                fail(422, "步驟圖片不正確，請重新上傳")
            steps.append(WorkInstructionStep(
                seq=i, title=str(s.get("title") or "").strip()[:200], body=str(s.get("body") or "")[:4000],
                caution=str(s.get("caution") or "")[:2000], tools=str(s.get("tools") or "")[:2000],
                parts=str(s.get("parts") or "")[:2000], image_key=key, image_w=int(s.get("image_w") or 0),
                image_h=int(s.get("image_h") or 0), checks=checks,
            ))
        wi.steps.clear()
        db.flush()
        wi.steps.extend(steps)
    wi.updated_at = utcnow()
    db.flush()
    audit.log(db, user, "wi_update", "work_instruction", wi.id, number=wi.number, steps=len(wi.steps))
    return wi


def upload_image(db: Session, wi: WorkInstruction, user: User, data: bytes) -> dict:
    from app.services.field_reports import process_photo
    from app.storage import get_storage

    _check_editor(user)
    _check_draft(wi)
    jpg, w, h = process_photo(data)
    key = f"assembly/wi/{wi.id}/{uuid.uuid4().hex[:16]}.jpg"
    get_storage().put_bytes(key, jpg, "image/jpeg")
    return {"image_key": key, "image_url": image_url(key), "image_w": w, "image_h": h}


def release_wi(db: Session, wi: WorkInstruction, user: User) -> WorkInstruction:
    _check_editor(user)
    _check_draft(wi)
    problems = release_problems([step_out(s) for s in wi.steps])
    if problems:
        fail(422, "還不能發行：" + "；".join(problems[:5]))
    latest = wi.document.latest_released_version
    if not latest:
        fail(409, "文件還沒有發行版，請先發行文件再發行作業指導書")
    for old in db.scalars(select(WorkInstruction).where(WorkInstruction.document_id == wi.document_id, WorkInstruction.kind == wi.kind,
                                                        WorkInstruction.status == "released")).all():
        old.status = "obsolete"
    wi.status = "released"
    wi.released_by_id = user.id
    wi.released_at = utcnow()
    wi.based_on_revision = latest.revision
    db.flush()
    audit.log(db, user, "wi_release", "work_instruction", wi.id, number=wi.number, rev=wi.rev, revision=latest.revision)
    from app.services import control_plans

    control_plans.on_wi_released(db, wi, user)  # P81：管制計畫需重新確認
    return wi


def revise_wi(db: Session, wi: WorkInstruction, user: User) -> WorkInstruction:
    _check_editor(user)
    if wi.status != "released":
        fail(409, "只有發行中的作業指導書可以開新版")
    if db.scalar(select(WorkInstruction.id).where(WorkInstruction.document_id == wi.document_id, WorkInstruction.kind == wi.kind,
                                                  WorkInstruction.status == "draft")):
        fail(409, f"這份文件已經有{WI_KINDS[wi.kind]}指導書草稿")
    latest = wi.document.latest_released_version
    new = WorkInstruction(number=wi.number, document_id=wi.document_id, rev=wi.rev + 1, kind=wi.kind, title=wi.title, note=wi.note,
                          based_on_revision=latest.revision if latest else wi.based_on_revision, created_by_id=user.id)
    new.steps = [WorkInstructionStep(seq=s.seq, title=s.title, body=s.body, caution=s.caution, tools=s.tools, parts=s.parts,
                                     image_key=s.image_key, image_w=s.image_w, image_h=s.image_h,
                                     checks=[dict(c) for c in s.checks or []]) for s in wi.steps]
    db.add(new)
    db.flush()
    audit.log(db, user, "wi_revise", "work_instruction", new.id, number=new.number, rev=new.rev, from_id=wi.id)
    return new


def obsolete_wi(db: Session, wi: WorkInstruction, user: User) -> WorkInstruction:
    _check_editor(user)
    if wi.status == "obsolete":
        fail(409, "這份作業指導書已經作廢")
    if wi.status == "draft":
        audit.log(db, user, "wi_delete_draft", "work_instruction", wi.id, number=wi.number)
        db.delete(wi)
        db.flush()
        return wi
    wi.status = "obsolete"
    db.flush()
    audit.log(db, user, "wi_obsolete", "work_instruction", wi.id, number=wi.number)
    return wi


def on_released(db: Session, doc: Document, user: User) -> None:
    """文件發行新版次：通知發行中指導書的作者與發行人確認內容。"""
    wis = db.scalars(select(WorkInstruction).where(WorkInstruction.document_id == doc.id, WorkInstruction.status == "released")).all()
    latest = doc.latest_released_version
    for wi in wis:
        if latest and wi.based_on_revision and latest.revision != wi.based_on_revision:
            notify(db, [wi.created_by, wi.released_by], f"文件已改版，請確認作業指導書 {wi.number}",
                   f"{doc.full_number} {doc.title} 已發行 {latest.revision} 版，作業指導書是依 {wi.based_on_revision} 版撰寫。"
                   "請確認內容，需要修改請開新版。", f"/documents/{doc.id}?tab=wi&kind={wi.kind}", exclude=user)


# ---------------------------------------------------------------- 組裝紀錄


def _rec_options():
    return (
        selectinload(AssemblyRecord.entries).selectinload(AssemblyEntry.by),
        selectinload(AssemblyRecord.machine),
        selectinload(AssemblyRecord.document),
        selectinload(AssemblyRecord.started_by),
        selectinload(AssemblyRecord.completed_by),
        selectinload(AssemblyRecord.deviation_by),
    )


def load_record(db: Session, rid: int) -> AssemblyRecord:
    r = db.scalar(select(AssemblyRecord).where(AssemblyRecord.id == rid).options(*_rec_options()))
    if not r:
        fail(404, "找不到組裝紀錄")
    return r


def _released_wi(db: Session, doc_id: int, kind: str) -> WorkInstruction | None:
    return db.scalar(select(WorkInstruction).where(WorkInstruction.document_id == doc_id, WorkInstruction.kind == kind,
                                                   WorkInstruction.status == "released")
                     .options(selectinload(WorkInstruction.steps)))


def start(db: Session, user: User, machine_id: int, document_id: int, kind: str = "assembly",
          service_order_id: int | None = None) -> AssemblyRecord:
    """開始（或回到已有的）紀錄。精度校正（P77）用出廠檢驗指導書、掛在服務工單上，每張工單各一份。"""
    calibration = kind == "calibration"
    if calibration and not service_order_id:
        fail(422, "精度校正紀錄要從服務工單開始")
    wi_kind = "final_test" if calibration else _kind(kind)
    kind = "calibration" if calibration else wi_kind
    slot = service_order_id if calibration else 0
    m = db.get(Machine, machine_id)
    if not m:
        fail(404, "找不到機台")
    if m.status == "retired":
        fail(409, "已報廢的機台不能開始組裝紀錄")
    wi = _released_wi(db, document_id, wi_kind)
    if not wi:
        fail(404, f"這份文件沒有發行中的{WI_KINDS[wi_kind]}指導書")
    exist = db.scalar(select(AssemblyRecord).where(AssemblyRecord.machine_id == m.id, AssemblyRecord.document_id == document_id,
                                                   AssemblyRecord.kind == kind, AssemblyRecord.slot == slot))
    if exist:
        return exist
    snap = {"wi_id": wi.id, "number": wi.number, "rev": wi.rev, "title": wi.title, "based_on_revision": wi.based_on_revision,
            "steps": [{k: v for k, v in step_out(s).items() if k != "image_url"} for s in wi.steps]}
    for s in snap["steps"]:
        for c in s["checks"]:
            c.pop("spec", None)
            c.pop("kind_label", None)
    r = AssemblyRecord(number=_next_number(db, AssemblyRecord, "AR"), machine_id=m.id, wi_id=wi.id, document_id=document_id, kind=kind,
                       slot=slot, service_order_id=service_order_id if calibration else None, snapshot=snap, started_by_id=user.id)
    db.add(r)
    db.flush()
    audit.log(db, user, "assembly_start", "assembly_record", r.id, number=r.number, machine=m.serial, wi=wi.number)
    return r


def _steps(r: AssemblyRecord) -> list[dict]:
    return list((r.snapshot or {}).get("steps") or [])


def _step(r: AssemblyRecord, seq: int) -> dict:
    s = next((s for s in _steps(r) if s["seq"] == seq), None)
    if not s:
        fail(404, f"找不到步驟 {seq}")
    return s


def _entry_map(r: AssemblyRecord) -> dict[tuple[int, str], AssemblyEntry]:
    return {(e.step_seq, e.check_key): e for e in r.entries}


def _check_open(r: AssemblyRecord) -> None:
    if r.status != "in_progress":
        fail(409, "組裝紀錄已完成，要修改請管理員重新開啟")


def _entry(db: Session, r: AssemblyRecord, seq: int, key: str) -> AssemblyEntry:
    e = _entry_map(r).get((seq, key))
    if not e:
        e = AssemblyEntry(step_seq=seq, check_key=key)
        r.entries.append(e)
    return e


def _undone(db: Session, r: AssemblyRecord, seq: int) -> None:
    done = _entry_map(r).get((seq, DONE))
    if done:
        r.entries.remove(done)
        db.delete(done)


def save_entry(db: Session, r: AssemblyRecord, user: User, data: dict) -> AssemblyEntry:
    """填寫一個檢查項；已完成的步驟被修改時要重新簽名。"""
    _check_open(r)
    seq = int(data.get("step_seq") or 0)
    step = _step(r, seq)
    key = str(data.get("key") or "")
    c = next((c for c in step["checks"] if c["key"] == key), None)
    if not c:
        fail(404, "找不到這個檢查項")
    note = str(data.get("note") or "").strip()[:1000]
    e = _entry(db, r, seq, key)
    before = {"value": e.value, "text": e.text, "result": e.result}
    if c["kind"] in NUMERIC:
        v = _num(data.get("value"), c["label"] or KINDS[c["kind"]])
        if v is None:
            fail(422, "請輸入數值")
        e.value, e.result = v, judge(c, v)
    elif c["kind"] == "check":
        res = data.get("result") or "pass"
        if res not in ("pass", "fail", "na"):
            fail(422, "確認結果要是 OK、NG 或不適用")
        if res == "na" and c.get("required"):
            fail(422, "必填的確認項目不能選不適用")
        e.result = res
    else:
        text = str(data.get("text") or "").strip()[:1000]
        if not text and c.get("required"):
            fail(422, "請填寫內容")
        e.text, e.result = text, "pass"
    if e.result == "fail" and not note:
        fail(422, "NG 請說明狀況與處理方式")
    e.note = note
    e.by_id = user.id
    e.at = utcnow()
    if "gauge_id" in data and c["kind"] in NUMERIC:
        from app.services import gauges

        db.flush()
        gauges.on_entry(db, user, r, e, data.get("gauge_id"), str(data.get("override_reason") or ""),
                        f"步驟 {seq} {c['label'] or KINDS[c['kind']]}")
    _undone(db, r, seq)
    db.flush()
    audit.log(db, user, "assembly_entry", "assembly_record", r.id, step=seq, key=key, before=before,
              after={"value": e.value, "text": e.text, "result": e.result})
    if c["kind"] in NUMERIC:
        from app.services import spc

        spc.on_entry(db, r, e)  # P80：評估對應的 SPC 管制項目
    return e


def save_photo(db: Session, r: AssemblyRecord, user: User, seq: int, key: str, data: bytes) -> AssemblyEntry:
    from app.services.field_reports import process_photo
    from app.storage import get_storage

    _check_open(r)
    step = _step(r, seq)
    if not any(c["key"] == key for c in step["checks"]):
        fail(404, "找不到這個檢查項")
    jpg, _w, _h = process_photo(data)
    pk = f"assembly/records/{r.id}/{uuid.uuid4().hex[:16]}.jpg"
    get_storage().put_bytes(pk, jpg, "image/jpeg")
    e = _entry(db, r, seq, key)
    e.photo_key = pk
    e.by_id = user.id
    e.at = utcnow()
    _undone(db, r, seq)
    db.flush()
    audit.log(db, user, "assembly_photo", "assembly_record", r.id, step=seq, key=key)
    return e


def _filled(c: dict, e: AssemblyEntry | None) -> bool:
    if not e:
        return False
    if c["kind"] in NUMERIC:
        return e.value is not None
    if c["kind"] == "text":
        return bool(e.text)
    return bool(e.result)


def step_missing(c_step: dict, em: dict) -> list[str]:
    out = []
    for c in c_step["checks"]:
        e = em.get((c_step["seq"], c["key"]))
        name = c["label"] or KINDS[c["kind"]]
        if c.get("required") and not _filled(c, e):
            out.append(f"「{name}」未填")
        if c.get("photo") and not (e and e.photo_key):
            out.append(f"「{name}」要拍照")
    return out


def finish_step(db: Session, r: AssemblyRecord, user: User, seq: int) -> AssemblyEntry:
    _check_open(r)
    step = _step(r, seq)
    em = _entry_map(r)
    missing = step_missing(step, em)
    if missing:
        fail(422, f"步驟 {seq} 還不能完成：" + "、".join(missing))
    e = _entry(db, r, seq, DONE)
    e.result = "pass"
    e.by_id = user.id
    e.at = utcnow()
    db.flush()
    audit.log(db, user, "assembly_step_done", "assembly_record", r.id, step=seq)
    return e


def counts(r: AssemblyRecord) -> dict:
    steps = _steps(r)
    em = _entry_map(r)
    keys = {(s["seq"], c["key"]) for s in steps for c in s["checks"]}
    done = sum(1 for s in steps if (s["seq"], DONE) in em)
    fails = sum(1 for k, e in em.items() if k in keys and e.result == "fail")
    return {"step_total": len(steps), "done": done, "fail": fails}


def complete(db: Session, r: AssemblyRecord, user: User, deviation_note: str = "") -> AssemblyRecord:
    _check_open(r)
    n = counts(r)
    if n["done"] < n["step_total"]:
        fail(422, f"還有 {n['step_total'] - n['done']} 個步驟沒完成")
    note = (deviation_note or "").strip()[:2000]
    if n["fail"]:
        if not _is_editor(user):
            fail(403, f"有 {n['fail']} 個 NG 項目，需要工程師特採放行")
        if not note:
            fail(422, "有 NG 項目，特採放行請寫原因")
        r.deviation_note = note
        r.deviation_by_id = user.id
    r.status = "completed"
    r.completed_by_id = user.id
    r.completed_at = utcnow()
    db.flush()
    audit.log(db, user, "assembly_complete", "assembly_record", r.id, number=r.number, fail=n["fail"], deviation=note or None)
    if not n["fail"] or r.started_by_id == user.id:
        return r
    starter = db.get(User, r.started_by_id) if r.started_by_id else None
    notify(db, [starter], f"組裝紀錄 {r.number} 已特採放行", f"{_name(user)}：{note}", f"/assembly/records/{r.id}", exclude=user)
    return r


def reopen(db: Session, r: AssemblyRecord, user: User, reason: str) -> AssemblyRecord:
    if user.role != Role.admin:
        fail(403, "只有管理員可以重新開啟組裝紀錄")
    if r.status != "completed":
        fail(409, "組裝紀錄還沒完成")
    reason = (reason or "").strip()
    if not reason:
        fail(422, "請寫重新開啟的原因")
    old = {"completed_by": _name(r.completed_by), "deviation": r.deviation_note}
    r.status = "in_progress"
    r.completed_at = None
    r.completed_by_id = None
    r.deviation_note = ""
    r.deviation_by_id = None
    db.flush()
    audit.log(db, user, "assembly_reopen", "assembly_record", r.id, number=r.number, reason=reason[:500], before=old)
    return r


def delete_record(db: Session, r: AssemblyRecord, user: User, reason: str) -> None:
    if user.role != Role.admin:
        fail(403, "只有管理員可以刪除組裝紀錄")
    reason = (reason or "").strip()
    if not reason:
        fail(422, "請寫刪除的原因")
    audit.log(db, user, "assembly_delete", "assembly_record", r.id, number=r.number, machine=r.machine.serial, reason=reason[:500])
    db.delete(r)
    db.flush()


def _entry_out(e: AssemblyEntry | None) -> dict | None:
    if not e:
        return None
    return {"value": e.value, "text": e.text, "result": e.result, "note": e.note, "photo_url": image_url(e.photo_key),
            "gauge_id": e.gauge_id, "by": _name(e.by), "at": _iso(e.at)}


def record_brief(r: AssemblyRecord) -> dict:
    snap = r.snapshot or {}
    return {
        "id": r.id,
        "number": r.number,
        "kind": r.kind,
        "kind_label": REC_KINDS.get(r.kind, r.kind),
        "service_order_id": r.service_order_id,
        "status": r.status,
        "status_label": REC_STATUS.get(r.status, r.status),
        "machine": {"id": r.machine.id, "serial": r.machine.serial, "customer": r.machine.customer},
        "document": _doc_brief(r.document),
        "wi": {"id": r.wi_id, "number": snap.get("number"), "rev": snap.get("rev"), "title": snap.get("title")},
        **counts(r),
        "deviation": bool(r.deviation_note),
        "started_by": _name(r.started_by),
        "started_at": _iso(r.started_at),
        "completed_by": _name(r.completed_by),
        "completed_at": _iso(r.completed_at),
    }


def record_out(r: AssemblyRecord) -> dict:
    em = _entry_map(r)
    steps = []
    for s in _steps(r):
        out = step_out(s)
        for c in out["checks"]:
            c["entry"] = _entry_out(em.get((s["seq"], c["key"])))
        out["done"] = _entry_out(em.get((s["seq"], DONE)))
        out["missing"] = step_missing(s, em)
        steps.append(out)
    from app.services import control_plans

    control_plans.annotate_steps(control_plans.session_of(r), r.document_id, steps)  # P81：CC／SC 標記
    return {**record_brief(r), "based_on_revision": (r.snapshot or {}).get("based_on_revision"), "steps": steps,
            "deviation_note": r.deviation_note, "deviation_by": _name(r.deviation_by)}


def search_records(db: Session, q: str = "", status: str | None = None, fail_only: bool = False) -> list[dict]:
    stmt = (select(AssemblyRecord).join(AssemblyRecord.machine).join(AssemblyRecord.document)
            .options(*_rec_options()).order_by(AssemblyRecord.id.desc()))
    if status:
        stmt = stmt.where(AssemblyRecord.status == status)
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(AssemblyRecord.number.ilike(like) | Machine.serial.ilike(like) | Document.doc_number.ilike(like)
                          | Document.title.ilike(like))
    rows = [record_brief(r) for r in db.scalars(stmt.limit(500)).all()]
    return [r for r in rows if r["fail"]] if fail_only else rows


def counts_for(db: Session, user: User) -> dict:
    n = db.scalar(select(func.count()).select_from(AssemblyRecord).where(AssemblyRecord.started_by_id == user.id,
                                                                         AssemblyRecord.status == "in_progress")) or 0
    return {"assembly_open": n}


# ---------------------------------------------------------------- 機台應做的組裝紀錄


def _machine_doc_ids(db: Session, m: Machine) -> list[int]:
    """機台組態裡的文件（依 BOM 順序，不重複）：凍結用實際組態，未凍結用機種最新發行版展開。"""
    ids: list[int] = []
    if m.config_frozen_at:
        ids = [ln.document_id for ln in m.config_lines if ln.document_id]
    else:
        model = m.model_document
        ids.append(model.id)
        top = model.latest_released_version
        if top:
            tree = bom.expand(db, model, top, released_only=True)
            ids += [n["document"]["id"] for n in bom.iter_nodes(tree["lines"]) if n.get("document")]
    seen: set[int] = set()
    return [i for i in ids if not (i in seen or seen.add(i))]


def machine_status(db: Session, m: Machine) -> dict:
    """應做與已做的紀錄：組裝依 BOM 順序在前，出廠檢驗在後；鍵是（文件, 種類）。"""
    doc_ids = _machine_doc_ids(db, m)
    wis = {(w.document_id, w.kind): w for w in db.scalars(
        select(WorkInstruction).where(WorkInstruction.document_id.in_(doc_ids), WorkInstruction.status == "released")
        .options(selectinload(WorkInstruction.document), selectinload(WorkInstruction.steps))
    ).all()} if doc_ids else {}
    recs = {(r.document_id, r.kind): r for r in db.scalars(
        select(AssemblyRecord).where(AssemblyRecord.machine_id == m.id, AssemblyRecord.slot == 0).options(*_rec_options())
    ).all()}
    keys = [(d, k) for k in WI_KINDS for d in doc_ids if (d, k) in wis]
    keys += [k for k in recs if k not in keys]
    items = []
    for key in keys:
        wi = wis.get(key)
        r = recs.get(key)
        doc = wi.document if wi else r.document
        state = "not_started"
        if r:
            state = ("deviation" if r.deviation_note else "completed") if r.status == "completed" else "in_progress"
        items.append({
            "kind": key[1],
            "kind_label": WI_KINDS.get(key[1], key[1]),
            "document": _doc_brief(doc),
            "wi": wi_brief(wi) if wi else None,
            "record": record_brief(r) if r else None,
            "state": state,
            "required": key[0] in doc_ids and wi is not None,
        })
    missing = [x for x in items if x["required"] and x["state"] in ("not_started", "in_progress")]
    return {"machine": {"id": m.id, "serial": m.serial, "status": m.status}, "items": items, "missing": len(missing)}


def ship_problems(db: Session, m: Machine) -> list[str]:
    st = machine_status(db, m)
    out = []
    for x in st["items"]:
        if not x["required"] or x["state"] not in ("not_started", "in_progress"):
            continue
        label = "未開始" if x["state"] == "not_started" else f"進行中 {x['record']['done']}/{x['record']['step_total']}"
        out.append(f"{x['kind_label']}：{x['document']['full_number']} {x['document']['title']}（{label}）")
    return out


def ship_check(db: Session, m: Machine, user: User) -> list[str]:
    """機台改成已出貨前呼叫：組裝與出廠檢驗紀錄、出貨文件包（P76）。擋下模式有缺項丟 409；提醒模式回傳缺項並寫稽核紀錄。"""
    from app.services import ship_docs

    mode = get_config(db)["ship_check"]
    if mode == "off":
        return []
    problems = ship_problems(db, m) + ship_docs.ship_problems(db, m)
    if not problems:
        return []
    if mode == "block":
        fail(409, f"還有 {len(problems)} 項出貨前要完成的項目，不能改成已出貨：" + "；".join(problems[:10]))
    audit.log(db, user, "assembly_ship_warning", "machine", m.id, serial=m.serial, missing=problems[:50])
    return problems


# ---------------------------------------------------------------- 匯出


def _record_rows(r: AssemblyRecord) -> list[list]:
    em = _entry_map(r)
    rows = []
    for s in _steps(r):
        done = em.get((s["seq"], DONE))
        for c in s["checks"]:
            e = em.get((s["seq"], c["key"]))
            rows.append([
                r.machine.serial, r.number, s["seq"], s["title"], c["label"], KINDS.get(c["kind"], c["kind"]), spec_text(c),
                e.value if e and e.value is not None else (e.text if e else ""), c.get("unit") or "",
                {"pass": "OK", "fail": "NG", "na": "不適用"}.get(e.result, "") if e else "", e.note if e else "",
                "有" if e and e.photo_key else "", _name(e.by) if e else "",
                bom._aware(e.at).strftime("%Y-%m-%d %H:%M") if e else "", _name(done.by) if done else "",
            ])
    return rows


HEAD = ["機台", "紀錄", "步驟", "步驟名稱", "檢查項", "種類", "規格", "實測／內容", "單位", "判定", "說明", "照片", "填寫人", "時間", "步驟簽名"]
WIDTHS = [14, 14, 6, 20, 20, 8, 22, 14, 8, 8, 30, 6, 10, 16, 10]


def export_record(r: AssemblyRecord) -> bytes:
    from openpyxl import Workbook

    from app.services.ecn_effectivity import _sheet

    b = record_brief(r)
    wb = Workbook()
    _sheet(wb, "基本資料", ["項目", "內容"], [
        ["紀錄編號", r.number], ["機台序號", r.machine.serial], ["客戶", r.machine.customer],
        ["文件", f"{b['document']['full_number']} {b['document']['title']}"],
        ["作業指導書", f"{b['wi']['number']} 第 {b['wi']['rev']} 版 {b['wi']['title']}"],
        ["狀態", b["status_label"]], ["步驟", f"{b['done']}/{b['step_total']}"], ["NG 項目", b["fail"]],
        ["開始", f"{b['started_by']} {(b['started_at'] or '')[:16].replace('T', ' ')}"],
        ["完成", f"{b['completed_by']} {(b['completed_at'] or '')[:16].replace('T', ' ')}"],
        ["特採放行", f"{_name(r.deviation_by)}：{r.deviation_note}" if r.deviation_note else ""],
    ], [14, 60], first=True)
    _sheet(wb, "檢查紀錄", HEAD, _record_rows(r), WIDTHS)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_machine(db: Session, m: Machine) -> bytes:
    from openpyxl import Workbook

    from app.services.ecn_effectivity import _sheet

    st = machine_status(db, m)
    recs = db.scalars(select(AssemblyRecord).where(AssemblyRecord.machine_id == m.id).options(*_rec_options())
                      .order_by(AssemblyRecord.id)).all()
    wb = Workbook()
    state = {"not_started": "未開始", "in_progress": "進行中", "completed": "已完成", "deviation": "特採放行"}
    _sheet(wb, "組裝紀錄總表", ["種類", "文件", "名稱", "作業指導書", "紀錄", "狀態", "步驟", "NG", "完成人", "完成時間"], [
        [x["kind_label"], x["document"]["full_number"], x["document"]["title"], x["wi"]["number"] if x["wi"] else "",
         x["record"]["number"] if x["record"] else "", state[x["state"]],
         f"{x['record']['done']}/{x['record']['step_total']}" if x["record"] else "", x["record"]["fail"] if x["record"] else "",
         x["record"]["completed_by"] if x["record"] else "", (x["record"]["completed_at"] or "")[:16].replace("T", " ") if x["record"] else ""]
        for x in st["items"]
    ], [10, 20, 24, 14, 14, 10, 8, 6, 10, 16], first=True)
    _sheet(wb, "檢查紀錄", HEAD, [row for r in recs for row in _record_rows(r)], WIDTHS)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

"""P83 控制器參數與精度補償版本。

- 機種標準參數範本：一個機種＋一種控制器一份；標準值、允許範圍、重要參數；可從備份檔或 Excel 帶入。
- 機台參數版本：手動編輯、上傳備份檔、從範本建立、還原舊版，每次存檔都是新版本（reason 必填）；
  依範本檢查偏離，重要參數超出範圍時通知；兩版比對（參數與補償逐點）。
- 精度校正工單：校正前／後版本，機台已有參數版本時，完成前要存校正後版本（設定可關）。
- 工程師以上可以存版；精度校正工單被指派的人可以存掛在該工單上的版本；其他人只能看和下載。
"""

from __future__ import annotations

import hashlib
import io
import re
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models import Document, Machine, MachineParamSet, ParamTemplate, ParamTemplateItem, Role, ServiceOrder, SystemSetting, User
from app.services import audit
from app.services import cnc_params as cp
from app.services.notify import notify
from app.services.versioning import VersioningError

KEY = "machine_params"
DEFAULTS = {"require_after": True}
SOURCES = {"manual": "手動編輯", "file": "上傳備份檔", "template": "從範本建立", "restore": "還原舊版", "calibration": "精度校正"}
PHASES = {"before": "校正前", "after": "校正後"}
MAX_FILE = 20 * 1024 * 1024
MAX_ITEMS = 3000


def fail(status: int, message: str):
    raise VersioningError(status, message)


def is_editor(user: User) -> bool:
    return user.role in (Role.admin, Role.engineer)


def _name(u: User | None) -> str:
    return u.display_name if u else ""


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    v = {**DEFAULTS, **(dict(row.value) if row and isinstance(row.value, dict) else {})}
    return {"require_after": bool(v["require_after"])}


def save_config(db: Session, value: dict, user: User) -> dict:
    v = value or {}
    if not isinstance(v.get("require_after", True), bool):
        fail(422, "require_after 要是 true 或 false")
    cfg = {"require_after": v.get("require_after", True)}
    row = db.get(SystemSetting, KEY) or SystemSetting(key=KEY)
    row.value, row.updated_by_id = cfg, user.id
    db.add(row)
    audit.log(db, user, "machine_params_settings", "system", None, **cfg)
    db.flush()
    return cfg


# ---------------------------------------------------------------- 範本


def _check_controller(c: str) -> str:
    if c not in cp.CONTROLLERS:
        fail(422, "控制器要是 FANUC、Siemens 840D、Heidenhain 或三菱")
    return c


def template_brief(t: ParamTemplate) -> dict:
    d = t.model_document
    return {"id": t.id, "model": {"id": d.id, "number": d.full_number, "title": d.title}, "controller": t.controller,
            "controller_label": cp.CONTROLLERS.get(t.controller, t.controller), "controller_model": t.controller_model, "name": t.name,
            "rev": t.rev, "note": t.note, "item_count": len(t.items), "critical_count": sum(1 for i in t.items if i.critical),
            "updated_by": _name(t.updated_by), "updated_at": t.updated_at}


def item_out(i: ParamTemplateItem) -> dict:
    return {"id": i.id, "seq": i.seq, "param_no": i.param_no, "axis": i.axis, "name": i.name, "value": i.value, "min_value": i.min_value,
            "max_value": i.max_value, "unit": i.unit, "critical": i.critical, "note": i.note}


def template_out(t: ParamTemplate) -> dict:
    return {**template_brief(t), "items": [item_out(i) for i in t.items]}


def _tpl_options():
    return (selectinload(ParamTemplate.items), selectinload(ParamTemplate.model_document).selectinload(Document.versions),
            selectinload(ParamTemplate.updated_by))


def list_templates(db: Session, model_id: int | None = None, controller: str = "") -> list[dict]:
    q = select(ParamTemplate).options(*_tpl_options())
    if model_id:
        q = q.where(ParamTemplate.model_document_id == model_id)
    if controller:
        q = q.where(ParamTemplate.controller == controller)
    rows = db.scalars(q).all()
    return [template_brief(t) for t in sorted(rows, key=lambda t: (t.model_document.doc_number or "", t.controller))]


def load_template(db: Session, tid: int) -> ParamTemplate:
    t = db.scalar(select(ParamTemplate).where(ParamTemplate.id == tid).options(*_tpl_options()))
    if not t:
        fail(404, "找不到參數範本")
    return t


def _clean_items(items) -> list[dict]:
    if not isinstance(items, list):
        fail(422, "範本項目要是清單")
    if len(items) > MAX_ITEMS:
        fail(422, f"範本最多 {MAX_ITEMS} 項")
    out, seen = [], set()
    for n, x in enumerate(items, start=1):
        if not isinstance(x, dict):
            fail(422, "範本項目格式錯誤")
        no = str(x.get("param_no") or "").strip()[:80]
        if not no:
            fail(422, f"第 {n} 項沒有參數號")
        axis = str(x.get("axis") or "").strip()[:16]
        if (no, axis) in seen:
            fail(422, f"參數 {no}{'（' + axis + ' 軸）' if axis else ''} 重複")
        seen.add((no, axis))
        lo, hi = x.get("min_value"), x.get("max_value")
        lo = cp.num(lo) if lo not in (None, "") else None
        hi = cp.num(hi) if hi not in (None, "") else None
        if (x.get("min_value") not in (None, "") and lo is None) or (x.get("max_value") not in (None, "") and hi is None):
            fail(422, f"參數 {no} 的上下限要是數字")
        if lo is not None and hi is not None and lo > hi:
            fail(422, f"參數 {no} 的下限大於上限")
        out.append({"param_no": no, "axis": axis, "name": str(x.get("name") or "").strip()[:200],
                    "value": str(x.get("value") if x.get("value") is not None else "").strip()[:200], "min_value": lo, "max_value": hi,
                    "unit": str(x.get("unit") or "").strip()[:16], "critical": bool(x.get("critical")), "note": str(x.get("note") or "")[:2000]})
    return out


def create_template(db: Session, user: User, body: dict) -> ParamTemplate:
    doc = db.get(Document, body.get("model_document_id") or 0)
    if not doc:
        fail(422, "找不到機種文件")
    ctrl = _check_controller(body.get("controller") or "")
    if db.scalar(select(ParamTemplate.id).where(ParamTemplate.model_document_id == doc.id, ParamTemplate.controller == ctrl)):
        fail(409, "這個機種已經有這種控制器的範本")
    t = ParamTemplate(model_document_id=doc.id, controller=ctrl, controller_model=str(body.get("controller_model") or "")[:60],
                      name=str(body.get("name") or "").strip()[:200] or f"{doc.title} 標準參數", note=str(body.get("note") or "")[:4000],
                      rev=1, updated_by_id=user.id)
    for i, x in enumerate(_clean_items(body.get("items") or []), start=1):
        t.items.append(ParamTemplateItem(seq=i, **x))
    db.add(t)
    db.flush()
    audit.log(db, user, "param_template_create", "param_template", t.id, model=doc.full_number, controller=ctrl, items=len(t.items))
    return t


def update_template(db: Session, user: User, t: ParamTemplate, body: dict) -> ParamTemplate:
    for k, n in (("controller_model", 60), ("name", 200), ("note", 4000)):
        if k in body and body[k] is not None:
            setattr(t, k, str(body[k]).strip()[:n])
    if "items" in body and body["items"] is not None:
        items = _clean_items(body["items"])
        t.items.clear()
        db.flush()
        for i, x in enumerate(items, start=1):
            t.items.append(ParamTemplateItem(seq=i, **x))
    t.rev += 1
    t.updated_by_id = user.id
    db.flush()
    audit.log(db, user, "param_template_update", "param_template", t.id, rev=t.rev, items=len(t.items))
    return t


def delete_template(db: Session, user: User, t: ParamTemplate) -> None:
    audit.log(db, user, "param_template_delete", "param_template", t.id, model=t.model_document.full_number, controller=t.controller)
    db.delete(t)
    db.flush()


def parse_upload(controller: str, filename: str, data: bytes) -> dict:
    """備份檔或 Excel → {params, comp, warnings, items}。"""
    if len(data) > MAX_FILE:
        fail(413, "檔案超過 20 MB")
    if not data:
        fail(422, "檔案是空的")
    try:
        if (filename or "").lower().endswith((".xlsx", ".xlsm")):
            return cp.read_excel(data)
        out = cp.parse(controller, data)
    except cp.ParseError as e:
        fail(422, str(e))
    out["items"] = [{"param_no": p["no"], "axis": p["axis"], "value": p["value"]} for p in out["params"]]
    return out


def import_into_template(db: Session, user: User, t: ParamTemplate, filename: str, data: bytes, replace: bool = False) -> dict:
    """把備份檔／Excel 的參數帶入範本：已有的項目只更新標準值（Excel 有填的上下限、名稱也帶入），沒有的新增。"""
    parsed = parse_upload(t.controller, filename, data)
    cur = {(i.param_no, i.axis): item_out(i) for i in ([] if replace else t.items)}
    added = updated = 0
    for x in parsed["items"]:
        k = (x["param_no"], x["axis"])
        if k in cur:
            cur[k]["value"] = x["value"]
            for f in ("name", "unit", "min_value", "max_value"):
                if x.get(f) not in (None, ""):
                    cur[k][f] = x[f]
            if x.get("critical"):
                cur[k]["critical"] = True
            updated += 1
        else:
            cur[k] = {"param_no": x["param_no"], "axis": x["axis"], "value": x["value"], "name": x.get("name") or "", "unit": x.get("unit") or "",
                      "min_value": x.get("min_value"), "max_value": x.get("max_value"), "critical": bool(x.get("critical")), "note": ""}
            added += 1
    update_template(db, user, t, {"items": list(cur.values())})
    return {"added": added, "updated": updated, "warnings": parsed["warnings"]}


def template_for(db: Session, model_id: int, controller: str) -> ParamTemplate | None:
    return db.scalar(select(ParamTemplate).where(ParamTemplate.model_document_id == model_id, ParamTemplate.controller == controller)
                     .options(selectinload(ParamTemplate.items)))


# ---------------------------------------------------------------- 機台版本


def machine(db: Session, mid: int) -> Machine:
    m = db.get(Machine, mid)
    if not m:
        fail(404, "找不到機台")
    return m


def _sets(db: Session, m: Machine) -> list[MachineParamSet]:
    return list(db.scalars(select(MachineParamSet).where(MachineParamSet.machine_id == m.id).order_by(MachineParamSet.version.desc())
                           .options(selectinload(MachineParamSet.created_by), selectinload(MachineParamSet.service_order))).all())


def load_set(db: Session, m: Machine, ver: int) -> MachineParamSet:
    s = db.scalar(select(MachineParamSet).where(MachineParamSet.machine_id == m.id, MachineParamSet.version == ver))
    if not s:
        fail(404, f"找不到第 {ver} 版參數")
    return s


def current(db: Session, machine_id: int) -> MachineParamSet | None:
    return db.scalar(select(MachineParamSet).where(MachineParamSet.machine_id == machine_id).order_by(MachineParamSet.version.desc()).limit(1))


def set_brief(s: MachineParamSet) -> dict:
    o = s.service_order
    return {"id": s.id, "version": s.version, "controller": s.controller, "controller_label": cp.CONTROLLERS.get(s.controller, s.controller),
            "source": s.source, "source_label": SOURCES.get(s.source, s.source), "reason": s.reason, "phase": s.phase,
            "phase_label": PHASES.get(s.phase, ""), "service_order": {"id": o.id, "number": o.number} if o else None,
            "restored_from": s.restored_from, "file_name": s.file_name, "file_size": s.file_size, "has_file": bool(s.file_key),
            "param_count": len(s.params or []), "comp_axes": [f"{c['axis']} {cp.COMP_KINDS.get(c['kind'], '')}" for c in s.comp or []],
            "warning_count": len(s.warnings or []), "template_rev": s.template_rev, "deviation_count": s.deviation_count,
            "critical_count": s.critical_count, "created_by": _name(s.created_by), "created_at": s.created_at}


def _check(db: Session, m: Machine, controller: str, params: list[dict]) -> tuple[ParamTemplate | None, list[dict]]:
    t = template_for(db, m.model_document_id, controller)
    return t, (cp.check(params, t.items) if t else [])


def set_out(db: Session, m: Machine, s: MachineParamSet) -> dict:
    t, rows = _check(db, m, s.controller, s.params or [])
    names = {(i.param_no, i.axis): i.name for i in t.items} if t else {}
    names_no = {i.param_no: i.name for i in t.items} if t else {}
    params = [{**p, "name": names.get((p["no"], p["axis"])) or names_no.get(p["no"], "")} for p in s.params or []]
    return {**set_brief(s), "params": params, "comp": [{**c, "kind_label": cp.COMP_KINDS.get(c["kind"], ""), "stats": cp.comp_stats(c)}
                                                       for c in s.comp or []],
            "warnings": s.warnings or [], "check": rows,
            "template": {"id": t.id, "name": t.name, "rev": t.rev} if t else None}


def summary(db: Session, m: Machine, user: User | None = None) -> dict:
    sets = _sets(db, m)
    cur = sets[0] if sets else None
    tpls = db.scalars(select(ParamTemplate).where(ParamTemplate.model_document_id == m.model_document_id)).all()
    return {"machine": {"id": m.id, "serial": m.serial}, "current": set_brief(cur) if cur else None, "versions": [set_brief(s) for s in sets],
            "templates": [{"id": t.id, "controller": t.controller, "controller_label": cp.CONTROLLERS[t.controller], "name": t.name,
                           "rev": t.rev} for t in tpls],
            "can_edit": bool(user and is_editor(user)), "controllers": cp.CONTROLLERS}


def _order_for(db: Session, user: User, m: Machine, order_id) -> ServiceOrder | None:
    if not order_id:
        return None
    o = db.get(ServiceOrder, order_id)
    if not o or o.machine_id != m.id:
        fail(422, "找不到這台機台的服務工單")
    if o.type != "calibration":
        fail(422, "只有精度校正工單可以掛參數版本")
    if o.status not in ("open", "in_progress"):
        fail(409, "工單已完成或作廢，不能再存參數版本")
    return o


def _check_save(user: User, o: ServiceOrder | None) -> None:
    from app.services import service

    if is_editor(user):
        return
    if o is not None and service.can_work(user, o):
        return
    fail(403, "只有工程師以上，或精度校正工單被指派的人可以存參數版本")


def save(db: Session, user: User, m: Machine, body: dict, file: tuple[str, bytes] | None = None) -> MachineParamSet:
    """存新版。body：controller、reason、source、params、comp、restore_from、template_id、service_order_id、phase。"""
    o = _order_for(db, user, m, body.get("service_order_id"))
    _check_save(user, o)
    reason = str(body.get("reason") or "").strip()
    if not reason:
        fail(422, "請填寫修改原因")
    phase = body.get("phase") or ""
    if o is not None and phase not in PHASES:
        fail(422, "精度校正工單的版本要標記校正前或校正後")
    if o is None:
        phase = ""
    source = body.get("source") or "manual"
    cur = current(db, m.id)
    controller = body.get("controller") or (cur.controller if cur else "")
    restored_from, warnings, key, fname, sha, size = None, [], "", "", "", 0
    if file is not None:
        fname, data = file
        _check_controller(controller)
        parsed = parse_upload(controller, fname, data)
        params, comp, warnings = parsed["params"], parsed["comp"], parsed["warnings"]
        sha, size = hashlib.sha256(data).hexdigest(), len(data)
        safe = re.sub(r"[^\w.\-]+", "_", fname or "backup.txt")[-80:]
        key = f"params/{m.id}/{uuid.uuid4().hex[:16]}_{safe}"
        from app.storage import get_storage

        get_storage().put_bytes(key, data, "application/octet-stream")
        source = "file"
    elif source == "restore":
        old = load_set(db, m, int(body.get("restore_from") or 0))
        controller, params, comp = old.controller, list(old.params or []), list(old.comp or [])
        key, fname, sha, size, restored_from = old.file_key, old.file_name, old.file_sha, old.file_size, old.version
    elif source == "template":
        t = db.scalar(select(ParamTemplate).where(ParamTemplate.id == (body.get("template_id") or 0)).options(selectinload(ParamTemplate.items)))
        if not t or t.model_document_id != m.model_document_id:
            fail(422, "找不到這個機種的參數範本")
        controller = t.controller
        params = [{"no": i.param_no, "axis": i.axis, "value": i.value} for i in t.items if i.value != ""]
        comp = list(cur.comp or []) if cur and cur.controller == controller else []
    elif source in ("manual", "calibration"):
        _check_controller(controller)
        try:
            params = cp.normalize_params(body.get("params") if body.get("params") is not None else (cur.params if cur else []))
            comp = cp.normalize_comp(body.get("comp") if body.get("comp") is not None else (cur.comp if cur else []))
        except cp.ParseError as e:
            fail(422, str(e))
        if o is not None:
            source = "calibration"
    else:
        fail(422, "存版方式要是手動編輯、上傳備份檔、從範本建立或還原舊版")
    _check_controller(controller)
    t, rows = _check(db, m, controller, params)
    bad = [r for r in rows if r["status"] != "ok"]
    crit = [r for r in bad if r["critical"]]
    ver = (db.scalar(select(func.max(MachineParamSet.version)).where(MachineParamSet.machine_id == m.id)) or 0) + 1
    s = MachineParamSet(machine_id=m.id, version=ver, controller=controller, source=source, reason=reason[:4000],
                        service_order_id=o.id if o else None, phase=phase, restored_from=restored_from, file_key=key, file_name=fname[:255],
                        file_sha=sha, file_size=size, params=params, comp=comp, warnings=warnings[:60],
                        template_id=t.id if t else None, template_rev=t.rev if t else None, deviation_count=len(bad), critical_count=len(crit),
                        created_by_id=user.id)
    db.add(s)
    db.flush()
    audit.log(db, user, "machine_params_save", "machine", m.id, serial=m.serial, version=ver, source=source, reason=reason[:200],
              deviations=len(bad), critical=len(crit), order=o.number if o else None)
    if crit:
        ids = {m.created_by_id, t.updated_by_id if t else None, o.assignee_id if o else None, o.created_by_id if o else None}
        to = [db.get(User, i) for i in ids if i]
        names = "、".join(f"{r['no']}{('/' + r['axis']) if r['axis'] else ''}" for r in crit[:8])
        notify(db, to, f"機台 {m.serial} 參數第 {ver} 版有 {len(crit)} 項重要參數偏離範本", f"{names}；原因：{reason[:150]}",
               f"/machines/{m.id}?params={ver}", exclude=user)
    return s


def diff(db: Session, m: Machine, a: int, b: int) -> dict:
    sa, sb = load_set(db, m, a), load_set(db, m, b)
    return {"a": set_brief(sa), "b": set_brief(sb), **cp.diff({"params": sa.params, "comp": sa.comp}, {"params": sb.params, "comp": sb.comp})}


def counts_for(db: Session, user: User) -> dict:
    latest = select(MachineParamSet.machine_id, func.max(MachineParamSet.version).label("v")).group_by(MachineParamSet.machine_id).subquery()
    n = db.scalar(select(func.count()).select_from(MachineParamSet).join(
        latest, (latest.c.machine_id == MachineParamSet.machine_id) & (latest.c.v == MachineParamSet.version)).join(
        Machine, Machine.id == MachineParamSet.machine_id).where(
        MachineParamSet.critical_count > 0, (MachineParamSet.created_by_id == user.id) | (Machine.created_by_id == user.id))) or 0
    return {"machine_params_deviation": n}


def deviations_for(db: Session, user: User, limit: int = 20) -> list[dict]:
    latest = select(MachineParamSet.machine_id, func.max(MachineParamSet.version).label("v")).group_by(MachineParamSet.machine_id).subquery()
    rows = db.execute(select(MachineParamSet, Machine).join(
        latest, (latest.c.machine_id == MachineParamSet.machine_id) & (latest.c.v == MachineParamSet.version)).join(
        Machine, Machine.id == MachineParamSet.machine_id).where(
        MachineParamSet.critical_count > 0, (MachineParamSet.created_by_id == user.id) | (Machine.created_by_id == user.id))
        .order_by(MachineParamSet.created_at.desc()).limit(limit)).all()
    return [{"machine_id": m.id, "serial": m.serial, "version": s.version, "critical_count": s.critical_count,
             "deviation_count": s.deviation_count, "created_at": s.created_at} for s, m in rows]


# ---------------------------------------------------------------- 精度校正工單


def order_sets(db: Session, o: ServiceOrder) -> dict:
    """校正前／後版本：校正前取標記 before 的版本，沒有則取開工前（或工單建立前）最後一版；校正後取標記 after 的最新版。"""
    sets = list(db.scalars(select(MachineParamSet).where(MachineParamSet.machine_id == o.machine_id).order_by(MachineParamSet.version)
                           .options(selectinload(MachineParamSet.created_by), selectinload(MachineParamSet.service_order))).all())
    mine = [s for s in sets if s.service_order_id == o.id]
    after = next((s for s in reversed(mine) if s.phase == "after"), None)
    before = next((s for s in reversed(mine) if s.phase == "before"), None)
    if before is None:
        t0 = o.started_at or o.created_at
        cands = [s for s in sets if s.service_order_id != o.id and _aware(s.created_at) <= _aware(t0)]
        if after is not None:
            cands = [s for s in sets if s.version < after.version and s.service_order_id != o.id] or cands
        before = cands[-1] if cands else None
    return {"before": before, "after": after, "has_any": bool(sets)}


def _aware(d):
    from datetime import timezone

    return d if d is None or d.tzinfo else d.replace(tzinfo=timezone.utc)


def order_params(db: Session, o: ServiceOrder) -> dict | None:
    x = order_sets(db, o)
    if not x["has_any"] and not x["after"]:
        return None
    b, a = x["before"], x["after"]
    out = {"before": set_brief(b) if b else None, "after": set_brief(a) if a else None, "diff": None, "after_check": [],
           "required": get_config(db)["require_after"]}
    if b and a:
        out["diff"] = cp.diff({"params": b.params, "comp": b.comp}, {"params": a.params, "comp": a.comp})
    if a:
        m = db.get(Machine, o.machine_id)
        out["after_check"] = [r for r in _check(db, m, a.controller, a.params or [])[1] if r["status"] != "ok"]
    return out


def check_complete(db: Session, o: ServiceOrder) -> None:
    if o.type != "calibration" or not get_config(db)["require_after"]:
        return
    x = order_sets(db, o)
    if x["has_any"] and not x["after"]:
        fail(409, "這台機台有控制器參數紀錄，請先存「校正後」的參數與補償版本（沒有修改也請存一版確認）")


# ---------------------------------------------------------------- 匯出


def export_set(m: Machine, s: MachineParamSet, check_rows: list[dict]) -> bytes:
    from openpyxl import Workbook

    from app.services.ecn_effectivity import _sheet

    wb = Workbook()
    _sheet(wb, "參數", ["參數號", "軸", "值"], [[p["no"], p["axis"], p["value"]] for p in s.params or []], [16, 8, 24], first=True)
    rows = []
    for c in s.comp or []:
        for p in c["points"]:
            rows.append([c["axis"], cp.COMP_KINDS.get(c["kind"], c["kind"]), p["pos"], p["value"], c.get("unit") or ""])
    _sheet(wb, "補償", ["軸", "種類", "位置", "補償量", "單位"], rows, [8, 14, 12, 12, 10])
    if check_rows:
        _sheet(wb, "範本檢查", ["參數號", "軸", "名稱", "標準值", "下限", "上限", "單位", "重要", "機台值", "判定"],
               [[r["no"], r["axis"], r["name"], r["standard"], r["min"], r["max"], r["unit"], "是" if r["critical"] else "", r["value"],
                 r["status_label"]] for r in check_rows], [14, 8, 24, 14, 10, 10, 8, 6, 14, 16])
    info = wb.create_sheet("版本")
    for k, v in (("機台", m.serial), ("版本", f"第 {s.version} 版"), ("控制器", cp.CONTROLLERS.get(s.controller, s.controller)),
                 ("來源", SOURCES.get(s.source, s.source)), ("原因", s.reason), ("原始檔", s.file_name or "—"),
                 ("建立", f"{_name(s.created_by)} {s.created_at:%Y-%m-%d %H:%M}"),
                 ("偏離範本", f"{s.deviation_count} 項（重要 {s.critical_count} 項）")):
        info.append([k, v])
    info.column_dimensions["A"].width = 12
    info.column_dimensions["B"].width = 60
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_template(t: ParamTemplate) -> bytes:
    from openpyxl import Workbook

    from app.services.ecn_effectivity import _sheet

    wb = Workbook()
    _sheet(wb, "參數", ["參數號", "軸", "名稱", "標準值", "下限", "上限", "單位", "重要", "備註"],
           [[i.param_no, i.axis, i.name, i.value, i.min_value, i.max_value, i.unit, "是" if i.critical else "", i.note] for i in t.items],
           [14, 8, 28, 14, 10, 10, 8, 6, 30], first=True)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

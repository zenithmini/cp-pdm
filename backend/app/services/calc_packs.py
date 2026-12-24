"""機種計算包與規格表（P65）。

一個機種（頂層組立）可以有多個計算包（標準版、重載版…）；計算包依軸分組放機構計算紀錄，
規格表依範本自動從紀錄取值，可改成對外公告值、關聯 P42 需求、發行凍結版次，並整包寫成 P34 計算書。
"""

from __future__ import annotations

import io
from datetime import date

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.orm.attributes import flag_modified

from app.models import (
    CalcLink,
    CalcPack,
    CalcPackAxis,
    CalcPackRelease,
    CalcPackRun,
    CalcPackSpec,
    CalcRun,
    DocState,
    DocType,
    Document,
    Project,
    Requirement,
    RequirementLink,
    Role,
    User,
    utcnow,
)
from app.services import audit, mech_calc, pdf_brand

AXIS_TYPES = {"c": "C 軸（旋轉）", "tilt": "A／B 傾斜軸", "head": "搖擺頭", "spindle": "主軸", "common": "共用（油壓、氣壓、冷卻）"}
ROTARY = ("c", "tilt", "head")
BETTER = {"high": "越大越好", "low": "越小越好", "": "不判斷"}

# 規格表範本：key、中文、英文、預設單位、來源（工具, 輸出鍵）依優先順序、better、小數位數、適用軸
SPEC_TEMPLATES: list[dict] = [
    {"key": "max_work_mass", "label": "最大工件質量", "label_en": "Max. workpiece mass", "unit": "kg",
     "sources": [("main_bearing", "max_work_mass")], "better": "high", "digits": 0, "axes": ("c", "tilt")},
    {"key": "work_e", "label": "容許工件偏心", "label_en": "Allowable workpiece eccentricity", "unit": "mm",
     "sources": [("main_bearing", "work_e")], "better": "high", "digits": 0, "axes": ("c", "tilt")},
    {"key": "t_peak", "label": "最大輸出扭矩", "label_en": "Max. output torque", "unit": "N·m",
     "sources": [("axis_motor", "t_table_peak")], "better": "high", "digits": 0, "axes": ROTARY},
    {"key": "table_rpm", "label": "最高轉速", "label_en": "Max. rotation speed", "unit": "rpm",
     "sources": [("axis_motor", "table_rpm"), ("roller_cam", "table_rpm")], "better": "high", "digits": 1, "axes": ROTARY},
    {"key": "clamp_torque", "label": "夾緊扭矩", "label_en": "Clamping torque", "unit": "N·m",
     "sources": [("clamp_cylinder", "torque"), ("clamp", "torque")], "better": "high", "digits": 0, "axes": ROTARY},
    {"key": "ratio", "label": "減速比", "label_en": "Reduction ratio", "unit": "",
     "sources": [("roller_cam", "ratio"), ("worm_gear", "ratio")], "better": "", "digits": 0, "axes": ROTARY},
    {"key": "index_acc", "label": "分度精度", "label_en": "Indexing accuracy", "unit": "″",
     "sources": [("iso230", "a"), ("index_budget", "rss")], "better": "low", "digits": 1, "axes": ROTARY},
    {"key": "repeat", "label": "重複精度", "label_en": "Repeatability", "unit": "″",
     "sources": [("iso230", "r"), ("index_budget", "repeat")], "better": "low", "digits": 1, "axes": ROTARY},
    {"key": "k_torsion", "label": "扭轉剛性", "label_en": "Torsional stiffness", "unit": "N·m/arcmin",
     "sources": [("torsion_stiffness", "k_total_arcmin")], "better": "high", "digits": 0, "axes": ROTARY},
    {"key": "k_tilt", "label": "傾覆剛性", "label_en": "Tilting stiffness", "unit": "N·m/arcmin",
     "sources": [("tilt_stiffness", "km_total")], "better": "high", "digits": 0, "axes": ("c", "tilt")},
    {"key": "bearing_life", "label": "主軸承壽命", "label_en": "Main bearing life", "unit": "h",
     "sources": [("main_bearing", "life")], "better": "high", "digits": 0, "axes": ("c", "tilt")},
    {"key": "t_residual", "label": "最大殘餘扭矩", "label_en": "Max. residual unbalance torque", "unit": "N·m",
     "sources": [("swivel_balance", "t_residual")], "better": "low", "digits": 1, "axes": ("tilt", "head")},
    {"key": "sp_rpm", "label": "主軸轉速", "label_en": "Spindle speed", "unit": "rpm",
     "sources": [("cutting_power", "rpm")], "better": "high", "digits": 0, "axes": ("spindle", "head")},
    {"key": "sp_power", "label": "切削功率", "label_en": "Cutting power", "unit": "kW",
     "sources": [("cutting_power", "pc")], "better": "high", "digits": 1, "axes": ("spindle", "head")},
    {"key": "sp_torque", "label": "切削扭矩", "label_en": "Cutting torque", "unit": "N·m",
     "sources": [("cutting_power", "torque")], "better": "high", "digits": 1, "axes": ("spindle", "head")},
    {"key": "sp_life", "label": "主軸前軸承壽命", "label_en": "Spindle front bearing life", "unit": "h",
     "sources": [("spindle_bearing", "front_life")], "better": "high", "digits": 0, "axes": ("spindle", "head")},
    {"key": "sp_k", "label": "刀尖剛性", "label_en": "Tool-tip stiffness", "unit": "N/μm",
     "sources": [("spindle_stiffness", "k_tip")], "better": "high", "digits": 0, "axes": ("spindle", "head")},
    {"key": "pump_flow", "label": "油壓泵浦流量", "label_en": "Hydraulic pump flow", "unit": "L/min",
     "sources": [("hyd_cylinder", "pump_flow")], "better": "", "digits": 1, "axes": ("common",)},
    {"key": "hyd_kw", "label": "油壓馬達功率", "label_en": "Hydraulic motor power", "unit": "kW",
     "sources": [("hyd_cylinder", "motor_kw")], "better": "", "digits": 2, "axes": ("common",)},
    {"key": "air_need", "label": "壓縮空氣需求", "label_en": "Compressed air demand", "unit": "L/min (ANR)",
     "sources": [("air_consumption", "comp_need")], "better": "", "digits": 0, "axes": ("common",)},
    {"key": "cool_need", "label": "冷卻容量", "label_en": "Cooling capacity", "unit": "W",
     "sources": [("cooling", "cap_need")], "better": "", "digits": 0, "axes": ("common",)},
]
TEMPLATE = {t["key"]: t for t in SPEC_TEMPLATES}


def fail(status: int, message: str):
    raise HTTPException(status, message)


def _editor(user: User) -> None:
    if user.role not in (Role.admin, Role.engineer):
        fail(403, "只有工程師與管理員可以編輯機種計算包")


def _fmt_num(v) -> str:
    if v is None:
        return ""
    return f"{v:g}" if isinstance(v, float) else str(v)


# ---------------------------------------------------------------- 載入


def load(db: Session, pid: int) -> CalcPack:
    p = db.scalar(select(CalcPack).where(CalcPack.id == pid).options(
        selectinload(CalcPack.model_document), selectinload(CalcPack.project), selectinload(CalcPack.calc_document),
        selectinload(CalcPack.created_by),
        selectinload(CalcPack.axes).selectinload(CalcPackAxis.runs).selectinload(CalcPackRun.run),
        selectinload(CalcPack.specs).selectinload(CalcPackSpec.run), selectinload(CalcPack.specs).selectinload(CalcPackSpec.requirement),
        selectinload(CalcPack.releases).selectinload(CalcPackRelease.released_by)))
    if p is None:
        fail(404, "找不到計算包")
    return p


def load_axis(db: Session, aid: int) -> CalcPackAxis:
    a = db.get(CalcPackAxis, aid)
    if a is None:
        fail(404, "找不到軸")
    return a


def load_spec(db: Session, sid: int) -> CalcPackSpec:
    s = db.get(CalcPackSpec, sid)
    if s is None:
        fail(404, "找不到規格項目")
    return s


def _next_number(db: Session) -> str:
    prefix = f"CP-{date.today().year}-"
    last = db.scalar(select(func.max(CalcPack.number)).where(CalcPack.number.like(prefix + "%")))
    n = int(last.rsplit("-", 1)[1]) + 1 if last else 1
    return f"{prefix}{n:04d}"


def _model(db: Session, doc_id) -> Document:
    d = db.get(Document, doc_id) if doc_id else None
    if d is None:
        fail(422, "請選擇機種（頂層組立文件）")
    if d.doc_type == DocType.calculation:
        fail(422, "機種要選頂層組立文件，不是計算書")
    return d


def _project(db: Session, pid) -> Project | None:
    if not pid:
        return None
    p = db.get(Project, pid)
    if p is None:
        fail(404, "找不到專案")
    return p


# ---------------------------------------------------------------- 計算包、軸、紀錄


def create(db: Session, user: User, data: dict) -> CalcPack:
    _editor(user)
    model = _model(db, data.get("model_document_id"))
    proj = _project(db, data.get("project_id"))
    title = str(data.get("title") or "").strip() or f"{model.title} 計算包"
    p = CalcPack(number=_next_number(db), model_document_id=model.id, project_id=proj.id if proj else None, title=title[:200],
                 variant=str(data.get("variant") or "").strip()[:100], note=str(data.get("note") or ""), created_by_id=user.id)
    db.add(p)
    db.flush()
    for i, a in enumerate(data.get("axes") or []):
        add_axis(db, user, p, a, sort=i, log=False)
    audit.log(db, user, "calc_pack_create", "calc_pack", p.id, number=p.number, model=model.full_number)
    return p


def update(db: Session, user: User, p: CalcPack, data: dict) -> None:
    _editor(user)
    if "model_document_id" in data and data["model_document_id"] != p.model_document_id:
        p.model_document_id = _model(db, data["model_document_id"]).id
    if "project_id" in data:
        proj = _project(db, data["project_id"])
        p.project_id = proj.id if proj else None
    for k, n in (("title", 200), ("variant", 100)):
        if k in data:
            setattr(p, k, str(data[k] or "").strip()[:n])
    if "note" in data:
        p.note = str(data["note"] or "")
    audit.log(db, user, "calc_pack_update", "calc_pack", p.id, number=p.number)


def delete(db: Session, user: User, p: CalcPack) -> None:
    _editor(user)
    if user.role != Role.admin and p.created_by_id != user.id:
        fail(403, "只有建立人或管理員可以刪除計算包")
    audit.log(db, user, "calc_pack_delete", "calc_pack", p.id, number=p.number)
    db.delete(p)


def add_axis(db: Session, user: User, p: CalcPack, data: dict, sort: int | None = None, log: bool = True) -> CalcPackAxis:
    _editor(user)
    t = str(data.get("axis_type") or "c")
    if t not in AXIS_TYPES:
        fail(422, "軸型式不正確")
    name = str(data.get("name") or "").strip() or AXIS_TYPES[t].split("（")[0]
    if sort is None:
        sort = max((a.sort for a in p.axes), default=-1) + 1
    a = CalcPackAxis(pack=p, axis_type=t, name=name[:100], sort=sort)
    db.add(a)
    db.flush()
    if log:
        audit.log(db, user, "calc_pack_axis", "calc_pack", p.id, number=p.number, axis=a.name)
    return a


def update_axis(db: Session, user: User, a: CalcPackAxis, data: dict) -> None:
    _editor(user)
    if "name" in data:
        a.name = str(data["name"] or "").strip()[:100] or a.name
    if "sort" in data:
        a.sort = int(data["sort"] or 0)


def delete_axis(db: Session, user: User, a: CalcPackAxis) -> None:
    _editor(user)
    p = a.pack
    for s in list(p.specs):
        if s.axis_id == a.id:
            p.specs.remove(s)
    audit.log(db, user, "calc_pack_axis_delete", "calc_pack", a.pack_id, axis=a.name)
    p.axes.remove(a)


def _template_rank(key: str, tool: str) -> int:
    src = TEMPLATE[key]["sources"]
    return next((i for i, (t, _) in enumerate(src) if t == tool), 99)


def _apply_templates(db: Session, a: CalcPackAxis, run: CalcRun) -> list[CalcPackSpec]:
    """依範本建立（或改用優先度較高的來源）規格項目。"""
    p = a.pack
    made = []
    for t in SPEC_TEMPLATES:
        if a.axis_type not in t["axes"]:
            continue
        vk = next((k for tool, k in t["sources"] if tool == run.tool), None)
        if vk is None:
            continue
        if mech_calc._run_value(run, vk) is None:
            continue
        unit = next((o["unit"] for o in run.outputs or [] if o["key"] == vk), None) or t["unit"]
        cur = next((s for s in p.specs if s.axis_id == a.id and s.key == t["key"]), None)
        if cur is not None:
            if cur.run is None or _template_rank(t["key"], run.tool) < _template_rank(t["key"], cur.run.tool):
                cur.run_id, cur.run, cur.value_key, cur.unit = run.id, run, vk, unit
            continue
        s = CalcPackSpec(pack=p, axis=a, key=t["key"], label=t["label"], label_en=t["label_en"], unit=unit, run=run, value_key=vk,
                         better=t["better"], digits=t["digits"], sort=max((x.sort for x in p.specs), default=-1) + 1)
        db.add(s)
        made.append(s)
    db.flush()
    return made


def add_run(db: Session, user: User, a: CalcPackAxis, run_id: int) -> dict:
    _editor(user)
    run = mech_calc.load(db, run_id)
    if any(r.run_id == run.id for r in a.runs):
        fail(409, f"{run.number} 已經在這個軸")
    a.runs.append(CalcPackRun(run_id=run.id, run=run, sort=max((r.sort for r in a.runs), default=-1) + 1))
    db.flush()
    made = _apply_templates(db, a, run)
    audit.log(db, user, "calc_pack_add_run", "calc_pack", a.pack_id, axis=a.name, run=run.number)
    return {"specs_added": [s.label for s in made]}


def remove_run(db: Session, user: User, a: CalcPackAxis, run_id: int) -> None:
    _editor(user)
    pr = next((r for r in a.runs if r.run_id == run_id), None)
    if pr is None:
        fail(404, "這個軸沒有這筆紀錄")
    for s in a.pack.specs:
        if s.axis_id == a.id and s.run_id == run_id:
            s.run_id, s.run = None, None
    a.runs.remove(pr)
    db.delete(pr)
    audit.log(db, user, "calc_pack_remove_run", "calc_pack", a.pack_id, axis=a.name, run_id=run_id)


def forget_run(db: Session, run: CalcRun) -> None:
    """計算紀錄刪除前呼叫：從所有計算包移除，規格項目改為沒有來源。"""
    for pr in db.scalars(select(CalcPackRun).where(CalcPackRun.run_id == run.id)).all():
        db.delete(pr)
    for s in db.scalars(select(CalcPackSpec).where(CalcPackSpec.run_id == run.id)).all():
        s.run_id = None


# ---------------------------------------------------------------- 規格項目


def _clean_spec(db: Session, p: CalcPack, data: dict, s: CalcPackSpec) -> None:
    for k, n in (("label", 100), ("label_en", 100), ("unit", 20), ("value_key", 64)):
        if k in data:
            setattr(s, k, str(data[k] or "").strip()[:n])
    if not s.label:
        fail(422, "請填規格項目名稱")
    if "axis_id" in data:
        aid = data["axis_id"]
        if aid and not any(a.id == aid for a in p.axes):
            fail(422, "軸不屬於這個計算包")
        s.axis_id = aid or None
    if "run_id" in data:
        rid = data["run_id"]
        if rid:
            run = db.get(CalcRun, rid)
            if run is None:
                fail(404, "找不到計算紀錄")
            s.run_id, s.run = run.id, run
        else:
            s.run_id, s.run = None, None
    if "mode" in data:
        if data["mode"] not in ("auto", "public"):
            fail(422, "取值方式只能是 auto 或 public")
        s.mode = data["mode"]
    if "public_value" in data:
        v = data["public_value"]
        try:
            s.public_value = None if v in (None, "") else float(v)
        except (TypeError, ValueError):
            fail(422, "對外值要是數字")
    if s.mode == "public" and s.public_value is None:
        fail(422, "對外公告值請填數值")
    if "better" in data:
        if data["better"] not in BETTER:
            fail(422, "比較方向不正確")
        s.better = data["better"]
    if "digits" in data:
        s.digits = max(0, min(6, int(data["digits"] or 0)))
    if "requirement_id" in data:
        rid = data["requirement_id"]
        if rid:
            r = db.get(Requirement, rid)
            if r is None:
                fail(404, "找不到需求")
            if p.project_id and r.project_id != p.project_id:
                fail(422, "需求要屬於計算包的專案")
            s.requirement_id, s.requirement = r.id, r
        else:
            s.requirement_id, s.requirement = None, None


def add_spec(db: Session, user: User, p: CalcPack, data: dict) -> CalcPackSpec:
    _editor(user)
    s = CalcPackSpec(pack=p, sort=max((x.sort for x in p.specs), default=-1) + 1, mode="auto", digits=1)
    _clean_spec(db, p, {"digits": 1, **data}, s)
    db.add(s)
    db.flush()
    return s


def update_spec(db: Session, user: User, s: CalcPackSpec, data: dict) -> None:
    _editor(user)
    _clean_spec(db, s.pack, data, s)


def delete_spec(db: Session, user: User, s: CalcPackSpec) -> None:
    _editor(user)
    s.pack.specs.remove(s)


def reorder_specs(db: Session, user: User, p: CalcPack, ids: list[int]) -> None:
    _editor(user)
    by = {s.id: s for s in p.specs}
    if set(ids) != set(by):
        fail(422, "排序要包含全部規格項目")
    for i, sid in enumerate(ids):
        by[sid].sort = i


# ---------------------------------------------------------------- 計算值與狀態


def _req_ok(r: Requirement, v: float | None) -> bool | None:
    if v is None or r.criterion == "text":
        return None
    if r.criterion == ">=" and r.target is not None:
        return v >= r.target - 1e-9
    if r.criterion == "<=" and r.target is not None:
        return v <= r.target + 1e-9
    if r.criterion == "=" and r.target is not None:
        return abs(v - r.target) < 1e-9
    if r.criterion == "range":
        return (r.lower is None or v >= r.lower - 1e-9) and (r.upper is None or v <= r.upper + 1e-9)
    return None


def _req_text(r: Requirement) -> str:
    from app.services.requirements import target_text

    return target_text(r)


def spec_row(db: Session, s: CalcPackSpec, stale_cache: dict) -> dict:
    run = s.run
    calc = None
    if run is not None and s.value_key:
        v = mech_calc._run_value(run, s.value_key)
        calc = float(v) if isinstance(v, (int, float)) else None
    shown = s.public_value if s.mode == "public" else (round(calc, s.digits) if calc is not None else None)
    warns = []
    if s.mode == "public" and calc is not None and s.public_value is not None:
        if s.better == "high" and s.public_value > calc + 1e-9:
            warns.append("對外值大於計算值（不保守）")
        if s.better == "low" and s.public_value < calc - 1e-9:
            warns.append("對外值小於計算值（不保守）")
    if run is None:
        warns.append("沒有來源紀錄")
    elif calc is None:
        warns.append(f"來源紀錄沒有「{s.value_key}」數值")
    stale = False
    if run is not None:
        if run.id not in stale_cache:
            stale_cache[run.id] = bool(mech_calc.stale_fields(db, run))
        stale = stale_cache[run.id]
    req = None
    if s.requirement is not None:
        r = s.requirement
        ok = _req_ok(r, shown)
        req = {"id": r.id, "number": r.number, "code": r.code, "title": r.title, "target": _req_text(r), "revision": r.revision,
               "status": r.status, "ok": ok, "project_id": r.project_id}
        if ok is False:
            warns.append("不符合需求")
    return {
        "id": s.id, "axis_id": s.axis_id, "axis": s.axis.name if s.axis else "", "key": s.key, "label": s.label, "label_en": s.label_en,
        "unit": s.unit, "run_id": s.run_id, "value_key": s.value_key, "mode": s.mode, "public_value": s.public_value, "better": s.better,
        "digits": s.digits, "sort": s.sort, "calc_value": calc, "value": shown,
        "run": {"id": run.id, "number": run.number, "tool": run.tool, "tool_label": mech_calc.TOOLS[run.tool]["label"], "ok": run.ok,
                "stale": stale} if run else None,
        "requirement": req, "warnings": warns,
    }


def _snapshot(p: CalcPack, rows: list[dict]) -> dict:
    runs = {}
    for a in p.axes:
        for pr in a.runs:
            r = pr.run
            runs[str(r.id)] = {"number": r.number, "tool": r.tool, "title": r.title, "ok": r.ok,
                               "updated_at": r.updated_at.isoformat() if r.updated_at else None}
    return {"specs": [{"id": x["id"], "axis": x["axis"], "label": x["label"], "label_en": x["label_en"], "unit": x["unit"],
                       "value": x["value"], "calc_value": x["calc_value"], "run": x["run"]["number"] if x["run"] else None,
                       "requirement": {"number": x["requirement"]["number"], "revision": x["requirement"]["revision"]}
                       if x["requirement"] else None} for x in rows],
            "runs": runs}


def diff(p: CalcPack, rows: list[dict]) -> dict:
    """目前規格表與最新發行版的差異。"""
    if not p.releases:
        return {"rev": None, "specs": [], "runs": [], "changed": bool(rows)}
    last = p.releases[-1]
    old = {x["id"]: x for x in (last.snapshot or {}).get("specs", [])}
    now = _snapshot(p, rows)
    specs = []
    for x in now["specs"]:
        o = old.pop(x["id"], None)
        if o is None:
            specs.append({"label": x["label"], "axis": x["axis"], "kind": "added", "old": None, "new": x["value"]})
            continue
        if o.get("value") != x["value"] or o.get("label") != x["label"] or o.get("unit") != x["unit"]:
            specs.append({"label": x["label"], "axis": x["axis"], "kind": "changed", "old": o.get("value"), "new": x["value"]})
        oreq, nreq = o.get("requirement"), x["requirement"]
        if oreq and nreq and oreq.get("revision") != nreq.get("revision"):
            specs.append({"label": x["label"], "axis": x["axis"], "kind": "requirement",
                          "old": f"{oreq['number']} 第 {oreq['revision']} 版", "new": f"{nreq['number']} 第 {nreq['revision']} 版"})
    for o in old.values():
        specs.append({"label": o["label"], "axis": o.get("axis", ""), "kind": "removed", "old": o.get("value"), "new": None})
    oruns = (last.snapshot or {}).get("runs", {})
    runs = []
    for rid, r in now["runs"].items():
        o = oruns.get(rid)
        if o is None:
            runs.append({"number": r["number"], "kind": "added"})
        elif o.get("updated_at") != r["updated_at"]:
            runs.append({"number": r["number"], "kind": "updated"})
    for rid, o in oruns.items():
        if rid not in now["runs"]:
            runs.append({"number": o["number"], "kind": "removed"})
    return {"rev": last.rev, "specs": specs, "runs": runs, "changed": bool(specs or runs)}


def _doc(d: Document | None) -> dict | None:
    return {"id": d.id, "full_number": d.full_number, "title": d.title, "state": d.state.value} if d else None


def pack_out(db: Session, p: CalcPack, detail: bool = True) -> dict:
    cache: dict = {}
    axes = []
    n_ng = n_stale = n_runs = 0
    for a in p.axes:
        runs = []
        for pr in a.runs:
            r = pr.run
            if r.id not in cache:
                cache[r.id] = bool(mech_calc.stale_fields(db, r))
            n_runs += 1
            n_ng += not r.ok
            n_stale += cache[r.id]
            runs.append({"id": r.id, "number": r.number, "tool": r.tool, "tool_label": mech_calc.TOOLS[r.tool]["label"], "title": r.title,
                         "ok": r.ok, "ng": [c["name"] for c in r.checks or [] if not c["ok"]], "stale": cache[r.id],
                         "updated_at": r.updated_at.isoformat() if r.updated_at else None})
        axes.append({"id": a.id, "axis_type": a.axis_type, "axis_label": AXIS_TYPES[a.axis_type], "name": a.name, "sort": a.sort,
                     "runs": runs})
    rows = [spec_row(db, s, cache) for s in p.specs]
    d = diff(p, rows)
    status = {"runs": n_runs, "ng": n_ng, "stale": n_stale, "warnings": sum(1 for r in rows if r["warnings"]),
              "unmet": sum(1 for r in rows if r["requirement"] and r["requirement"]["ok"] is False),
              "released": bool(p.releases), "rev": p.releases[-1].rev if p.releases else None, "changed": d["changed"]}
    o = {"id": p.id, "number": p.number, "title": p.title, "variant": p.variant, "note": p.note,
         "model_document": _doc(p.model_document),
         "project": {"id": p.project.id, "code": p.project.code, "name": p.project.name} if p.project else None,
         "calc_document": _doc(p.calc_document), "created_by": p.created_by.display_name if p.created_by else None,
         "created_at": p.created_at.isoformat() if p.created_at else None,
         "updated_at": p.updated_at.isoformat() if p.updated_at else None, "status": status}
    if detail:
        o.update({"axes": axes, "specs": rows, "diff": d,
                  "releases": [{"rev": r.rev, "note": r.note, "released_by": r.released_by.display_name if r.released_by else None,
                                "released_at": r.released_at.isoformat() if r.released_at else None,
                                "count": len((r.snapshot or {}).get("specs", []))} for r in p.releases]})
    return o


def search(db: Session, *, model_document_id: int | None = None, project_id: int | None = None, q: str = "") -> list[dict]:
    stmt = select(CalcPack).order_by(CalcPack.id.desc())
    if model_document_id:
        stmt = stmt.where(CalcPack.model_document_id == model_document_id)
    if project_id:
        stmt = stmt.where(CalcPack.project_id == project_id)
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(CalcPack.number.ilike(like) | CalcPack.title.ilike(like) | CalcPack.variant.ilike(like))
    return [pack_out(db, load(db, p.id), detail=False) for p in db.scalars(stmt).all()]


def packs_of_run(db: Session, run_id: int) -> list[dict]:
    rows = db.execute(select(CalcPack.id, CalcPack.number, CalcPack.title, CalcPack.variant, CalcPackAxis.name)
                      .join(CalcPackAxis, CalcPackAxis.pack_id == CalcPack.id)
                      .join(CalcPackRun, CalcPackRun.axis_id == CalcPackAxis.id).where(CalcPackRun.run_id == run_id)
                      .order_by(CalcPack.id)).all()
    return [{"id": r[0], "number": r[1], "title": r[2], "variant": r[3], "axis": r[4]} for r in rows]


# ---------------------------------------------------------------- 發行


def release(db: Session, user: User, p: CalcPack, note: str = "") -> CalcPackRelease:
    _editor(user)
    if not p.specs:
        fail(422, "規格表沒有項目，無法發行")
    rows = [spec_row(db, s, {}) for s in p.specs]
    if p.releases and not diff(p, rows)["changed"]:
        fail(409, f"規格表和第 {p.releases[-1].rev} 版相同，不需要再發行")
    rev = (p.releases[-1].rev if p.releases else 0) + 1
    r = CalcPackRelease(pack=p, rev=rev, snapshot=_snapshot(p, rows), note=str(note or "").strip(), released_by_id=user.id,
                        released_at=utcnow())
    db.add(r)
    db.flush()
    audit.log(db, user, "calc_pack_release", "calc_pack", p.id, number=p.number, rev=rev)
    return r


def release_out(p: CalcPack, rev: int) -> dict:
    r = next((x for x in p.releases if x.rev == rev), None)
    if r is None:
        fail(404, "找不到這個版次")
    return {"rev": r.rev, "note": r.note, "released_by": r.released_by.display_name if r.released_by else None,
            "released_at": r.released_at.isoformat() if r.released_at else None, "snapshot": r.snapshot}


def _rows_for(db: Session, p: CalcPack, rev: int | None) -> tuple[list[dict], str]:
    """匯出用：rev 指定時用凍結的快照，否則用目前值。"""
    if rev:
        snap = release_out(p, rev)
        return [{**x, "warnings": [], "requirement": x.get("requirement")} for x in snap["snapshot"].get("specs", [])], \
            f"第 {rev} 版（{(snap['released_at'] or '')[:10]}）"
    rows = [spec_row(db, s, {}) for s in p.specs]
    label = f"第 {p.releases[-1].rev} 版後未發行的變更" if p.releases and diff(p, rows)["changed"] else \
        (f"第 {p.releases[-1].rev} 版" if p.releases else "草稿（未發行）")
    return rows, label


# ---------------------------------------------------------------- 匯出


def _sheet_rows(rows: list[dict]) -> list[list]:
    return [[x.get("axis") or "", x["label"], x.get("label_en") or "", x.get("value"), x.get("unit") or ""] for x in rows]


def export_xlsx(db: Session, p: CalcPack, audience: str = "customer", rev: int | None = None) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    rows, label = _rows_for(db, p, rev)
    wb = Workbook()
    ws = wb.active
    ws.title = "規格表"
    ws.append([f"{p.model_document.title}　{p.title}" + (f"（{p.variant}）" if p.variant else "")])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([f"機種 Model：{p.model_document.full_number}　計算包：{p.number}　{label}　輸出日：{date.today().isoformat()}"])
    ws.append([])
    head = ["軸 Axis", "項目", "Item", "數值 Value", "單位 Unit"]
    if audience == "internal":
        head += ["計算值", "來源紀錄", "工具", "紀錄判定", "需重新計算", "需求", "需求目標", "需求判定", "注意"]
    ws.append(head)
    fill = PatternFill("solid", fgColor=pdf_brand.XLSX_HEAD)
    for c in ws[ws.max_row]:
        c.font = Font(bold=True)
        c.fill = fill
    for x, base in zip(rows, _sheet_rows(rows)):
        if audience == "internal":
            run, req = x.get("run"), x.get("requirement")
            if isinstance(run, dict):
                base += [x.get("calc_value"), run["number"], run["tool_label"], "合格" if run["ok"] else "不合格", "是" if run["stale"] else ""]
            else:
                base += [x.get("calc_value"), run or "", "", "", ""]
            if req:
                ok = req.get("ok")
                base += [f"{req['number']} 第 {req['revision']} 版", req.get("target", ""),
                         "符合" if ok is True else "不符合" if ok is False else ""]
            else:
                base += ["", "", ""]
            base += ["；".join(x.get("warnings") or [])]
        ws.append(base)
    widths = (14, 22, 32, 14, 14, 12, 16, 22, 10, 12, 22, 16, 10, 30)
    for i, w in enumerate(widths[:len(head)]):
        ws.column_dimensions[chr(65 + i)].width = w
    for r in ws.iter_rows(min_row=5):
        r[3].alignment = Alignment(horizontal="right")
    if p.note and audience == "internal":
        ws.append([])
        ws.append(["備註", p.note])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_pdf(db: Session, p: CalcPack, rev: int | None = None) -> bytes:
    from xml.sax.saxutils import escape

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from app.services import watermark

    rows, label = _rows_for(db, p, rev)
    font = watermark._font_name(watermark.font_path())
    base = ParagraphStyle("base", fontName=font, fontSize=9.5, leading=13, wordWrap="CJK")
    title_style = ParagraphStyle("title", parent=base, fontSize=16, leading=22, alignment=1)
    small = ParagraphStyle("small", parent=base, fontSize=8.5, leading=11, textColor=colors.HexColor("#555555"))
    right = ParagraphStyle("right", parent=base, alignment=2)

    def para(text, style=base):
        return Paragraph(escape(str(text if text is not None else "")).replace("\n", "<br/>"), style)

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm, topMargin=14 * mm, bottomMargin=14 * mm,
                            title=f"{p.number} 規格表", author="PDM")
    story = [para(f"{p.model_document.title} 規格表 Specifications", title_style), Spacer(1, 3 * mm)]
    head = [
        [para("機種 Model"), para(f"{p.model_document.full_number} {p.model_document.title}"), para("版本 Variant"), para(p.variant or "—")],
        [para("計算包 Pack"), para(f"{p.number} {p.title}"), para("版次 Revision"), para(label)],
        [para("專案 Project"), para(f"{p.project.code} {p.project.name}" if p.project else "—"), para("輸出日 Date"),
         para(date.today().isoformat())],
    ]
    grid = TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#999999")), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                       ("BACKGROUND", (0, 0), (0, -1), colors.HexColor(pdf_brand.LABEL_BG)),
                       ("BACKGROUND", (2, 0), (2, -1), colors.HexColor(pdf_brand.LABEL_BG))])
    story.append(Table(head, colWidths=[26 * mm, 70 * mm, 26 * mm, 56 * mm], style=grid))
    story.append(Spacer(1, 5 * mm))
    data = [[para("軸 Axis"), para("項目 Item"), para("數值 Value"), para("單位 Unit")]]
    for x in rows:
        v = x.get("value")
        data.append([para(x.get("axis") or ""), Paragraph(f"{escape(x['label'])}<br/><font size=8 color='#666666'>"
                                                          f"{escape(x.get('label_en') or '')}</font>", base),
                     para(_fmt_num(v) if v is not None else "—", right), para(x.get("unit") or "")])
    t = Table(data, colWidths=[28 * mm, 86 * mm, 32 * mm, 32 * mm], repeatRows=1)
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#999999")), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                           ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(pdf_brand.HEAD_BG))]))
    story.append(t)
    story.append(Spacer(1, 4 * mm))
    story.append(para("數值為設計計算值或公告值，實際性能依使用條件而異。Values are design values; actual performance depends on "
                      "operating conditions.", small))
    pdf_brand.build(doc, story)
    return buf.getvalue()


def pack_workbook(db: Session, p: CalcPack) -> bytes:
    """整包計算書附件：總表（規格表與各紀錄判定）＋每筆紀錄一頁。"""
    from openpyxl import Workbook, load_workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "總表"
    ws.append([f"{p.number} {p.title}" + (f"（{p.variant}）" if p.variant else "")])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([f"機種：{p.model_document.full_number} {p.model_document.title}"])
    ws.append([])
    ws.append(["規格項目", "數值", "單位", "來源紀錄"])
    for c in ws[ws.max_row]:
        c.font = Font(bold=True)
    for x in (spec_row(db, s, {}) for s in p.specs):
        ws.append([f"{x['axis']} {x['label']}".strip(), x["value"], x["unit"], x["run"]["number"] if x["run"] else ""])
    ws.append([])
    ws.append(["軸", "紀錄", "工具", "標題", "判定"])
    for c in ws[ws.max_row]:
        c.font = Font(bold=True)
    seen = []
    for a in p.axes:
        for pr in a.runs:
            r = pr.run
            ws.append([a.name, r.number, mech_calc.TOOLS[r.tool]["label"], r.title, "合格" if r.ok else "不合格"])
            if r.id not in [x.id for x in seen]:
                seen.append(r)
    for col, w in zip("ABCDE", (28, 16, 24, 30, 10)):
        ws.column_dimensions[col].width = w
    for r in seen:
        src = load_workbook(io.BytesIO(mech_calc.export_run(r))).active
        dst = wb.create_sheet(r.number[-12:])
        for row in src.iter_rows(values_only=True):
            dst.append(list(row))
        for col, dim in src.column_dimensions.items():
            dst.column_dimensions[col].width = dim.width
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------- 整包計算書（P34）與需求連動（P42）


def _spec_result_name(x: dict) -> str:
    return f"規格：{(x['axis'] + ' ') if x['axis'] else ''}{x['label']}"[:100]


def to_calc(db: Session, user: User, p: CalcPack, calc_document_id: int | None = None, new: dict | None = None) -> Document:
    from app.services import calcs, versioning
    from app.services.calcs import MAX_RESULTS

    _editor(user)
    if not any(a.runs for a in p.axes):
        fail(422, "計算包還沒有計算紀錄")
    calc_id = calc_document_id or (p.calc_document_id if not new or not new.get("force_new") else None)
    if calc_id:
        calc = db.get(Document, calc_id)
        if calc is None:
            fail(404, "找不到計算書")
        if calc.doc_type != DocType.calculation:
            fail(422, "請選「計算書」類型的文件")
    else:
        title = ((new or {}).get("title") or "").strip() or f"{p.model_document.title} {p.variant or ''} 計算書".replace("  ", " ")
        upload = mech_calc._upload(pack_workbook(db, p), f"{p.number}.xlsx")
        calc = versioning.create_document(db, user, title=title[:255], doc_type=DocType.calculation, upload=upload,
                                          doc_number=(new or {}).get("doc_number") or None, project_id=p.project_id,
                                          description=f"由機種計算包 {p.number} 建立")
    if calc.state != DocState.in_work:
        fail(409, "計算書已發行或審核中，請先開新版次再寫入")
    rows = [spec_row(db, s, {}) for s in p.specs]
    results = []
    for x in rows:
        if x["value"] is None:
            continue
        crit, limit = "", None
        r = x["requirement"]
        if r is not None:
            req = next(s.requirement for s in p.specs if s.id == x["id"])
            if req.criterion in (">=", "<=") and req.target is not None:
                crit, limit = req.criterion, req.target
        results.append({"name": _spec_result_name(x), "value": x["value"], "unit": x["unit"][:20], "criterion": crit, "limit": limit})
    seen = set()
    for a in p.axes:
        for pr in a.runs:
            r = pr.run
            if r.id in seen:
                continue
            seen.add(r.id)
            for c in r.checks or []:
                results.append({"name": f"{r.number} {c['name']}"[:100], "value": c["value"], "unit": c["unit"], "criterion": c["criterion"],
                                "limit": c["limit"]})
    if len(results) > MAX_RESULTS:
        results = results[:MAX_RESULTS]
    sheet = calcs.get_sheet(db, calc)
    summary = (sheet.summary if sheet and sheet.summary else "") or f"機種計算包 {p.number}：{p.title}"
    calcs.save_sheet(db, calc, user, {"kind": "strength", "summary": summary, "results": results})
    if not db.scalar(select(CalcLink.id).where(CalcLink.calc_document_id == calc.id, CalcLink.target_document_id == p.model_document_id)):
        if p.model_document.state != DocState.obsolete:
            calcs.add_link(db, calc, p.model_document, user, note=f"機種計算包 {p.number}")
    for a in p.axes:
        for pr in a.runs:
            if pr.run.calc_document_id != calc.id:
                # 只改計算書指向，不算紀錄更新（保留 updated_at，否則規格表會誤判與發行版不同）
                kept = pr.run.updated_at
                pr.run.calc_document_id, pr.run.calc_document = calc.id, calc
                pr.run.updated_at = kept
                flag_modified(pr.run, "updated_at")
    p.calc_document_id, p.calc_document = calc.id, calc
    # 需求連動：規格項目關聯的需求自動建立「計算書」驗證關聯
    linked = []
    for x in rows:
        if not x["requirement"] or x["value"] is None:
            continue
        req = db.get(Requirement, x["requirement"]["id"])
        name = _spec_result_name(x)
        if req.status == "cancelled" or any(lk.target_type == "calc" and lk.target_id == calc.id and lk.result_name == name
                                            for lk in req.links):
            continue
        req.links.append(RequirementLink(target_type="calc", target_id=calc.id, result_name=name, note=f"機種計算包 {p.number}",
                                         confirmed_revision=req.revision, confirmed_by_id=user.id, confirmed_at=utcnow(),
                                         created_by_id=user.id))
        linked.append(req.number)
    db.flush()
    audit.log(db, user, "calc_pack_to_calc", "calc_pack", p.id, number=p.number, calc=calc.full_number, requirements=linked or None)
    return calc

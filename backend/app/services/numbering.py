"""P21：圖號申請與預約。

管理員設定編碼規則（分段：固定文字、下拉選單、專案代碼、輸入、流水號），工程師依規則申請圖號，
系統取下一個流水號並預留給申請人。號碼一律指「圖號主體」，不含版次（版次綁在末碼的類型上傳時再加）。

P103：規則可以沒有流水號（例如凸輪用滾子數編號），圖號由選項直接組成，一個組合只有一個號碼。

流水號依「前綴組合」各自計數：組合以 key 表示，流水號的位置寫成 {#}，例如 RSH320AB{#}。
"""

import io
import re
from datetime import datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    Deliverable,
    DocType,
    Document,
    NumberCounter,
    NumberReservation,
    NumberRule,
    NumberStatus,
    Project,
    Role,
    SystemSetting,
    User,
    utcnow,
)
from app.services import audit, pdf_brand, versioning
from app.services.notify import notify
from app.services.versioning import VersioningError

SETTINGS_KEY = "numbering"
DEFAULTS = {"require_reservation": False, "reserve_days": 90, "remind_days_before": 14}
SEGMENT_TYPES = {"text", "select", "project", "input", "seq"}
SEQ = "{#}"
MAX_BATCH = 50
ACTIVE = (NumberStatus.reserved, NumberStatus.used, NumberStatus.void)  # 佔用中，不會再發出
STATUS_LABEL = {"reserved": "已預約", "expiring": "即將到期", "expired": "已過期", "used": "已使用", "released": "已釋出", "void": "作廢"}
LINK = "/numbers"


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, SETTINGS_KEY)
    v = dict(row.value) if row else {}
    return {k: v.get(k, d) for k, d in DEFAULTS.items()}


def save_config(db: Session, user: User, data: dict) -> dict:
    cfg = get_config(db)
    if "require_reservation" in data:
        cfg["require_reservation"] = bool(data["require_reservation"])
    for k, lo, hi in (("reserve_days", 1, 3650), ("remind_days_before", 0, 365)):
        if k in data and data[k] is not None:
            n = int(data[k])
            if not lo <= n <= hi:
                raise VersioningError(422, f"{'預約天數' if k == 'reserve_days' else '提醒天數'}必須在 {lo}～{hi} 之間")
            cfg[k] = n
    row = db.get(SystemSetting, SETTINGS_KEY) or SystemSetting(key=SETTINGS_KEY)
    row.value = cfg
    row.updated_by_id = user.id
    db.add(row)
    audit.log(db, user, "number_settings", "system", None, **cfg)
    return cfg


# ---------------------------------------------------------------- 規則


def _clean_segments(segments) -> list[dict]:
    if not isinstance(segments, list) or not segments:
        raise VersioningError(422, "規則至少要有一個分段")
    out = []
    for i, s in enumerate(segments, 1):
        if not isinstance(s, dict) or s.get("type") not in SEGMENT_TYPES:
            raise VersioningError(422, f"第 {i} 段的種類不正確")
        t = s["type"]
        if t == "text":
            v = str(s.get("value") or "").strip()
            if not v or not re.fullmatch(r"[A-Za-z0-9._\-]+", v):
                raise VersioningError(422, f"第 {i} 段固定文字只能用英數字與 . _ -")
            out.append({"type": t, "value": v})
        elif t == "select":
            opts = []
            for o in s.get("options") or []:
                val = str((o or {}).get("value") or "").strip()
                if not val:
                    continue
                if not re.fullmatch(r"[A-Za-z0-9._\-]+", val):
                    raise VersioningError(422, f"第 {i} 段選項「{val}」只能用英數字與 . _ -")
                if val in {x["value"] for x in opts}:
                    raise VersioningError(422, f"第 {i} 段選項「{val}」重複")
                opts.append({"value": val, "label": str(o.get("label") or "").strip()})
            if not opts:
                raise VersioningError(422, f"第 {i} 段下拉選單至少要有一個選項")
            out.append({"type": t, "label": str(s.get("label") or f"第 {i} 段").strip(), "options": opts})
        elif t == "project":
            out.append({"type": t})
        elif t == "input":
            length = int(s.get("length") or 0)
            if not 1 <= length <= 10:
                raise VersioningError(422, f"第 {i} 段輸入長度必須是 1～10")
            pattern = str(s.get("pattern") or "").strip()
            if pattern:
                try:
                    re.compile(pattern)
                except re.error:
                    raise VersioningError(422, f"第 {i} 段的格式（正規表示式）不正確")
            out.append({"type": t, "label": str(s.get("label") or f"第 {i} 段").strip(), "length": length, "pattern": pattern})
        else:
            width = int(s.get("width") or 0)
            start = int(s.get("start") or 0)
            if not 1 <= width <= 8:
                raise VersioningError(422, "流水號位數必須是 1～8")
            if not 0 <= start < 10**width:
                raise VersioningError(422, "流水號起始值超過位數")
            out.append({"type": t, "width": width, "start": start})
    if sum(1 for s in out if s["type"] == "seq") > 1:
        raise VersioningError(422, "一個規則只能有一個流水號分段")
    if all(s["type"] == "text" for s in out):
        raise VersioningError(422, "規則不能只有固定文字；請加上選單、輸入、專案代碼或流水號分段")
    return out


def _structure(segments: list[dict]) -> list:
    """發出號碼後不能改變的部分：分段種類、固定文字、輸入長度與格式、流水號位數。"""
    return [
        (s["type"], s.get("value"), s.get("length"), s.get("pattern"), s.get("width"))
        for s in segments
    ]


def issued_count(db: Session, rule: NumberRule) -> int:
    return db.scalar(select(func.count(NumberReservation.id)).where(NumberReservation.rule_id == rule.id)) or 0


def save_rule(db: Session, user: User, rule: NumberRule | None, data: dict) -> NumberRule:
    name = str(data.get("name") or "").strip()
    if not name:
        raise VersioningError(422, "請填寫規則名稱")
    dup = db.scalar(select(NumberRule.id).where(NumberRule.name == name))
    if dup and (rule is None or dup != rule.id):
        raise VersioningError(409, f"規則「{name}」已存在")
    segments = _clean_segments(data.get("segments"))
    doc_types = []
    for t in data.get("doc_types") or []:
        try:
            doc_types.append(DocType(t).value)
        except ValueError:
            raise VersioningError(422, f"不支援的文件類型 {t}")
    if rule is not None and issued_count(db, rule):
        if _structure(segments) != _structure(rule.segments):
            raise VersioningError(409, "這個規則已經發出號碼，不能改變分段結構；只能改名稱、說明、新增選單選項或停用")
        for old, new in zip(rule.segments, segments):
            if old["type"] == "select":
                missing = {o["value"] for o in old["options"]} - {o["value"] for o in new["options"]}
                if missing:
                    raise VersioningError(409, f"已經發出號碼的選項不能刪除：{'、'.join(sorted(missing))}")
            if old["type"] == "seq" and old.get("start") != new.get("start"):
                raise VersioningError(409, "已經發出號碼，不能改流水號起始值")
    created = rule is None
    if created:
        rule = NumberRule(created_by_id=user.id)
        db.add(rule)
    rule.name = name
    rule.description = str(data.get("description") or "")
    rule.segments = segments
    rule.doc_types = doc_types
    rule.is_active = bool(data.get("is_active", True))
    rule.sort = int(data.get("sort") or 0)
    db.flush()
    audit.log(db, user, "number_rule_create" if created else "number_rule_update", "number_rule", rule.id, name=name)
    return rule


# 康普的圖號：機種＋部位＋號碼＋版次。選項只放已經確認過的機種與部位，其餘由管理員在畫面上補
_SINGLE = [("RSH320", ""), ("RTD320", ""), ("RTD170", ""), ("RTD250", "")]
_TILT = [("RTB320BS", ""), ("RTB320BL", ""), ("RTB250", ""), ("RTA100", "")]
_ROTARY = [("C320", ""), ("A230", ""), ("C250", ""), ("C100", "")]


def _select(label: str, options: list[tuple[str, str]]) -> dict:
    return {"type": "select", "label": label, "options": [{"value": v, "label": t} for v, t in options]}


def campower_rules() -> list[dict]:
    """康普編碼規則：單軸與雙軸各三種（一般零件、依滾子數、三碼部位）。"""
    kinds = [
        ("一般零件", [("AB", "主殼")], {"type": "seq", "width": 2, "start": 0},
         "最後兩碼是流水號。特殊代號（例如 0A）不自動發號，上傳時直接輸入完整圖號。"),
        ("依滾子數", [("BB", "轉塔"), ("CB", "凸輪")], {"type": "input", "label": "滾子數或分割數", "length": 2, "pattern": r"\d{2}"},
         "最後兩碼是滾子數或分割數，不是流水號；同樣的圖號已經存在時，請到那份文件開新版次。"),
        ("三碼部位", [("BAL", "煞車滑塊"), ("BAJ", "環抱脹圈")], {"type": "seq", "width": 1, "start": 0},
         "部位三碼，流水號一碼。"),
    ]
    axes = [
        ("單軸", [_select("機種", _SINGLE)], "機種"),
        ("雙軸", [_select("搖擺軸機種", _TILT), _select("旋轉軸機種", _ROTARY)], "搖擺軸機種＋旋轉軸機種"),
    ]
    return [
        {
            "name": f"{axis}－{kind}",
            "description": f"{prefix}＋部位＋號碼。{note}",
            "doc_types": ["model_3d", "drawing_2d"],
            "segments": [*heads, _select("部位", parts), tail],
        }
        for axis, heads, prefix in axes
        for kind, parts, tail, note in kinds
    ]


def load_campower(db: Session, user: User) -> dict:
    """建立康普編碼規則；已經有同名規則的跳過，不會改到管理員調整過的內容。"""
    names = set(db.scalars(select(NumberRule.name)).all())
    sort = (db.scalar(select(func.max(NumberRule.sort))) or 0) + 1
    created, skipped = [], []
    for i, data in enumerate(campower_rules()):
        if data["name"] in names:
            skipped.append(data["name"])
            continue
        save_rule(db, user, None, {**data, "sort": sort + i})
        created.append(data["name"])
    return {"created": created, "skipped": skipped}


def filename_warning(filename: str, number: str, doc_type: DocType) -> str:
    """檔名開頭的圖號或版次和文件不同時的提醒；檔名看不出圖號就不提醒。"""
    from app.services.bom import split_number_name

    found, _ = split_number_name(filename)
    if not found or not number.strip() or not versioning.revision_in_number(doc_type):
        return ""
    try:
        base, rev = versioning.split_number(found.upper(), doc_type)
        doc_base, doc_rev = versioning.split_number(number, doc_type)
    except VersioningError:
        return ""
    if base == doc_base.upper():
        if rev == doc_rev:
            return ""
        return f"檔名是 {rev} 版，這份文件是 {doc_rev} 版。"
    if len(base) < 6 or not re.search(r"[A-Z]", base) or not re.search(r"\d", base):
        return ""  # 不像圖號，例如 part01
    return f"檔名的圖號是 {found}，這份文件是 {number}。"


def _seq(rule: NumberRule) -> dict | None:
    """流水號分段；沒有流水號的規則回傳 None。"""
    return next((s for s in rule.segments if s["type"] == "seq"), None)


def make_key(db: Session, rule: NumberRule, values: list, project_id: int | None) -> str:
    """依申請人填的值組出 key（流水號位置寫成 {#}）。values 與 segments 一一對應。"""
    values = list(values or [])
    parts = []
    for i, s in enumerate(rule.segments):
        v = str(values[i] if i < len(values) and values[i] is not None else "").strip()
        t = s["type"]
        if t == "text":
            parts.append(s["value"])
        elif t == "seq":
            parts.append(SEQ)
        elif t == "select":
            if v not in {o["value"] for o in s["options"]}:
                raise VersioningError(422, f"請選擇「{s['label']}」")
            parts.append(v)
        elif t == "project":
            p = db.get(Project, project_id) if project_id else None
            if not p:
                raise VersioningError(422, "這個規則的編號含專案代碼，請選擇專案")
            parts.append(p.code)
        else:
            v = v.upper()
            if len(v) != s["length"] or (s["pattern"] and not re.fullmatch(s["pattern"], v)) or not re.fullmatch(r"[A-Z0-9._\-]+", v):
                raise VersioningError(422, f"「{s['label']}」要填 {s['length']} 碼" + ("，格式不符" if v else ""))
            parts.append(v)
    key = "".join(parts)
    seq = _seq(rule)
    if len(key) + (seq["width"] - len(SEQ) if seq else 0) > 32:
        raise VersioningError(422, "組出的圖號超過 32 碼")
    return key


def _format(key: str, rule: NumberRule, n: int) -> str:
    return key.replace(SEQ, str(n).zfill(_seq(rule)["width"]))


def _pattern(db: Session, rule: NumberRule) -> re.Pattern:
    parts = []
    for s in rule.segments:
        t = s["type"]
        if t == "text":
            parts.append(re.escape(s["value"]))
        elif t == "select":
            parts.append("(?:" + "|".join(re.escape(o["value"]) for o in sorted(s["options"], key=lambda o: -len(o["value"]))) + ")")
        elif t == "project":
            codes = db.scalars(select(Project.code)).all()
            parts.append("(?:" + "|".join(re.escape(c) for c in sorted(codes, key=len, reverse=True)) + ")" if codes else "(?!)")
        elif t == "input":
            parts.append(f"(?:{s['pattern']})" if s["pattern"] else f"[A-Z0-9._\\-]{{{s['length']}}}")
        else:
            parts.append(f"(?P<seq>\\d{{{s['width']}}})")
    return re.compile("".join(parts))


def match_rule(db: Session, number: str, doc_type: DocType | None) -> tuple[NumberRule, str, int | None] | None:
    """號碼符合哪個規則：回傳（規則, key, 流水號）；沒有流水號的規則，key 就是號碼、流水號是 None。"""
    rules = db.scalars(select(NumberRule).where(NumberRule.is_active.is_(True)).order_by(NumberRule.sort, NumberRule.id)).all()
    for r in rules:
        if doc_type is not None and r.doc_types and doc_type.value not in r.doc_types:
            continue
        m = _pattern(db, r).fullmatch(number)
        if m and _seq(r) is None:
            return r, number, None
        if m:
            a, b = m.span("seq")
            return r, number[:a] + SEQ + number[b:], int(m.group("seq"))
    return None


def _counter(db: Session, rule: NumberRule, key: str, lock: bool = True) -> NumberCounter:
    stmt = select(NumberCounter).where(NumberCounter.rule_id == rule.id, NumberCounter.key == key)
    c = db.scalar(stmt.with_for_update() if lock else stmt)
    if c is None:
        c = NumberCounter(rule_id=rule.id, key=key, next_value=_seq(rule)["start"])
        db.add(c)
        db.flush()
    return c


def _taken(db: Session, number: str) -> bool:
    if db.scalar(select(Document.id).where(Document.doc_number == number).limit(1)):
        return True
    return bool(
        db.scalar(select(NumberReservation.id).where(NumberReservation.number == number, NumberReservation.status.in_(ACTIVE)).limit(1))
    )


def _candidates(db: Session, rule: NumberRule, key: str, count: int, counter: NumberCounter | None, consume: bool) -> list[tuple[str, int]]:
    """依序取號：先用釋出的號碼，再從計數器往下取；跳過已經存在或佔用中的號碼。"""
    out: list[tuple[str, int]] = []
    seen: set[str] = set()
    released = db.scalars(
        select(NumberReservation)
        .where(NumberReservation.rule_id == rule.id, NumberReservation.key == key, NumberReservation.status == NumberStatus.released)
        .order_by(NumberReservation.seq, NumberReservation.id)
    ).all()
    for r in released:
        if len(out) >= count:
            break
        if r.number not in seen and not _taken(db, r.number):
            out.append((r.number, r.seq))
            seen.add(r.number)
    nxt = counter.next_value if counter else _seq(rule)["start"]
    limit = 10 ** _seq(rule)["width"]
    while len(out) < count:
        if nxt >= limit:
            if consume:
                raise VersioningError(409, f"{key.replace(SEQ, '#' * _seq(rule)['width'])} 的流水號已經用完")
            break
        num = _format(key, rule, nxt)
        nxt += 1
        if num in seen or _taken(db, num):
            continue
        out.append((num, nxt - 1))
        seen.add(num)
    if consume and counter is not None:
        counter.next_value = max(counter.next_value, nxt)
    return out


def _taken_message(db: Session, number: str) -> str | None:
    """沒有流水號的規則：號碼已經被誰、哪份文件使用；還可以用時回傳 None。"""
    doc = db.scalar(select(Document).where(Document.doc_number == number).order_by(Document.id).limit(1))
    if doc:
        return f"圖號 {number} 已經有文件「{doc.title}」（{doc.full_number}）；要改版請到那份文件用「開新版次」"
    r = active_for(db, number)
    if r is None:
        return None
    if r.status == NumberStatus.void:
        return f"圖號 {number} 已作廢，不能使用"
    who = r.reserved_by.display_name if r.reserved_by else "其他人"
    title = f"（{r.title}）" if r.title else ""
    return f"圖號 {number} 已由 {who} {'使用' if r.status == NumberStatus.used else '預約'}{title}"


def preview(db: Session, rule: NumberRule, values: list, project_id: int | None, count: int = 1) -> dict:
    key = make_key(db, rule, values, project_id)
    if _seq(rule) is None:
        msg = _taken_message(db, key)
        return {"key": key, "numbers": [] if msg else [key], "exhausted": bool(msg), "message": msg or ""}
    c = db.scalar(select(NumberCounter).where(NumberCounter.rule_id == rule.id, NumberCounter.key == key))
    nums = _candidates(db, rule, key, max(1, min(count, MAX_BATCH)), c, consume=False)
    return {"key": key, "numbers": [n for n, _ in nums], "exhausted": len(nums) < count, "message": ""}


def reserve(db: Session, user: User, rule: NumberRule, data: dict) -> list[NumberReservation]:
    if not rule.is_active:
        raise VersioningError(409, "這個規則已停用")
    count = int(data.get("count") or 1)
    if not 1 <= count <= MAX_BATCH:
        raise VersioningError(422, f"一次最多申請 {MAX_BATCH} 個號碼")
    doc_type = DocType(data["doc_type"]) if data.get("doc_type") else None
    if doc_type and rule.doc_types and doc_type.value not in rule.doc_types:
        raise VersioningError(422, "這個規則不適用這種文件類型")
    deliverable = db.get(Deliverable, data["deliverable_id"]) if data.get("deliverable_id") else None
    if data.get("deliverable_id") and not deliverable:
        raise VersioningError(404, "找不到交付項目")
    if deliverable and deliverable.doc_number:
        raise VersioningError(409, "這個交付項目已經有預定編號")
    if deliverable and count != 1:
        raise VersioningError(422, "依交付清單申請時一次一個號碼")
    project_id = data.get("project_id") or (deliverable.project_id if deliverable else None)
    title = str(data.get("title") or (deliverable.title if deliverable else "")).strip()[:255]
    if deliverable and not doc_type:
        doc_type = deliverable.doc_type
    key = make_key(db, rule, data.get("values") or [], project_id)
    if _seq(rule) is None:
        if count != 1:
            raise VersioningError(422, "這個規則沒有流水號，一次只能申請一個號碼")
        db.scalar(select(NumberRule.id).where(NumberRule.id == rule.id).with_for_update())  # 同時申請同一個號碼時排隊
        msg = _taken_message(db, key)
        if msg:
            raise VersioningError(409, msg)
        nums = [(key, None)]
    else:
        nums = _candidates(db, rule, key, count, _counter(db, rule, key), consume=True)
    cfg = get_config(db)
    now = utcnow()
    out = []
    for number, seq in nums:
        r = NumberReservation(
            number=number,
            rule_id=rule.id,
            key=key,
            seq=seq,
            doc_type=doc_type,
            title=title,
            project_id=project_id,
            deliverable_id=deliverable.id if deliverable else None,
            note=str(data.get("note") or ""),
            status=NumberStatus.reserved,
            reserved_by_id=user.id,
            reserved_at=now,
            expires_at=now + timedelta(days=cfg["reserve_days"]),
        )
        db.add(r)
        out.append(r)
    if deliverable:
        deliverable.doc_number = nums[0][0]
        if doc_type and not deliverable.doc_type:
            deliverable.doc_type = doc_type
    db.flush()
    audit.log(db, user, "number_reserve", "number_rule", rule.id, numbers=[n for n, _ in nums], title=title or None,
              deliverable=deliverable.id if deliverable else None)
    return out


# ---------------------------------------------------------------- 上傳時登記


def active_for(db: Session, number: str) -> NumberReservation | None:
    return db.scalar(
        select(NumberReservation)
        .where(NumberReservation.number == number, NumberReservation.status.in_(ACTIVE))
        .order_by(NumberReservation.id.desc())
    )


def check(db: Session, user: User, base: str, doc_type: DocType) -> dict:
    """上傳前檢查圖號主體：mine／used／free 可以用；reserved_other／void／required 不行。"""
    r = active_for(db, base)
    if r is not None:
        if r.status == NumberStatus.void:
            return {"status": "void", "ok": False, "message": f"圖號 {base} 已作廢，不能使用"}
        if r.status == NumberStatus.used:
            return {"status": "used", "ok": True, "message": f"圖號 {base} 已登記使用（同號的其他類型文件可以共用）"}
        if r.reserved_by_id == user.id:
            return {"status": "mine", "ok": True, "message": "你預約的圖號，上傳後登記為已使用", "reservation_id": r.id}
        return {"status": "reserved_other", "ok": False, "message": f"圖號 {base} 已由 {r.reserved_by.display_name} 預約"}
    m = match_rule(db, base, doc_type)
    if (
        get_config(db)["require_reservation"]
        and versioning.revision_in_number(doc_type)
        and user.role != Role.admin
    ):
        return {"status": "required", "ok": False, "message": "系統設定新圖面與 3D 必須先申請圖號"}
    if m:
        return {"status": "free", "ok": True, "message": f"符合規則「{m[0].name}」，上傳後登記為已使用", "rule": m[0].name}
    return {"status": "free", "ok": True, "message": "不符合任何編碼規則，上傳後登記為已使用", "rule": None}


def claim(db: Session, user: User, doc: Document, mode: str = "upload") -> None:
    """文件用手動輸入的編號建立後登記號碼。mode="import" 是舊圖匯入：不檢查預約與強制設定。"""
    base = doc.doc_number
    now = utcnow()
    r = active_for(db, base)
    if r is not None:
        if r.status == NumberStatus.used:
            return
        if mode != "import":
            if r.status == NumberStatus.void:
                raise VersioningError(409, f"圖號 {base} 已作廢，不能使用")
            if r.reserved_by_id != user.id:
                raise VersioningError(409, f"圖號 {base} 已由 {r.reserved_by.display_name} 預約，請改用自己申請的號碼")
        r.status = NumberStatus.used
        r.used_document_id = doc.id
        r.used_at = now
        if not r.title:
            r.title = doc.title
        return
    if (
        mode != "import"
        and user.role != Role.admin
        and versioning.revision_in_number(doc.doc_type)
        and get_config(db)["require_reservation"]
    ):
        raise VersioningError(422, "系統設定新圖面與 3D 必須先申請圖號，請到「圖號申請」申請後再上傳")
    m = match_rule(db, base, doc.doc_type)
    rule, key, seq = m if m else (None, "", None)
    db.add(
        NumberReservation(
            number=base,
            rule_id=rule.id if rule else None,
            key=key,
            seq=seq,
            doc_type=doc.doc_type,
            title=doc.title,
            project_id=doc.project_id,
            status=NumberStatus.used,
            reserved_by_id=user.id,
            reserved_at=now,
            used_document_id=doc.id,
            used_at=now,
            note="上傳時自動登記" if mode != "import" else "舊圖匯入時自動登記",
        )
    )
    if rule and seq is not None:
        c = _counter(db, rule, key)
        if seq >= c.next_value:
            c.next_value = seq + 1
    db.flush()


# ---------------------------------------------------------------- 預約人與管理員的處理


def _is_expired(r: NumberReservation, now: datetime | None = None) -> bool:
    now = now or utcnow()
    return r.status == NumberStatus.reserved and r.expires_at is not None and _aware(r.expires_at) < now


def _aware(d: datetime) -> datetime:
    from datetime import timezone

    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _need_reserved(r: NumberReservation) -> None:
    if r.status != NumberStatus.reserved:
        raise VersioningError(409, f"圖號 {r.number} 不是「已預約」狀態")


def void(db: Session, r: NumberReservation, user: User, note: str = "") -> None:
    _need_reserved(r)
    if r.reserved_by_id != user.id and user.role != Role.admin:
        raise VersioningError(403, "只有預約人或管理員可以作廢")
    r.status = NumberStatus.void
    r.released_by_id = user.id
    r.released_at = utcnow()
    r.release_note = note
    audit.log(db, user, "number_void", "number", r.id, number=r.number, note=note or None)
    if r.reserved_by_id != user.id:
        notify(db, [r.reserved_by], f"預約圖號已作廢：{r.number}", f"{user.display_name} 作廢了你預約的圖號 {r.number}。{note}", LINK)


def extend(db: Session, r: NumberReservation, user: User, days: int | None = None) -> None:
    """預約人在到期前可以延長一次（延長同樣天數）；管理員可以隨時延長指定天數。"""
    _need_reserved(r)
    cfg = get_config(db)
    now = utcnow()
    if user.role == Role.admin:
        days = int(days or cfg["reserve_days"])
        if not 1 <= days <= 3650:
            raise VersioningError(422, "延長天數必須在 1～3650 之間")
    else:
        if r.reserved_by_id != user.id:
            raise VersioningError(403, "只有預約人或管理員可以延長")
        if _is_expired(r, now):
            raise VersioningError(409, "預約已過期，請管理員處理")
        if r.extend_count >= 1:
            raise VersioningError(409, "已經延長過一次，要再延長請找管理員")
        days = cfg["reserve_days"]
    base = max(_aware(r.expires_at), now) if r.expires_at else now
    r.expires_at = base + timedelta(days=days)
    r.extend_count += 1
    r.reminded_stage = ""
    audit.log(db, user, "number_extend", "number", r.id, number=r.number, days=days, expires=r.expires_at.date().isoformat())
    if r.reserved_by_id != user.id:
        notify(db, [r.reserved_by], f"預約圖號已延長：{r.number}",
               f"{user.display_name} 把圖號 {r.number} 的預約延長到 {r.expires_at:%Y-%m-%d}。", LINK)


def reassign(db: Session, r: NumberReservation, user: User, to: User, note: str = "") -> None:
    if user.role != Role.admin:
        raise VersioningError(403, "只有管理員可以轉移預約")
    _need_reserved(r)
    if not to.is_active or to.role == Role.viewer:
        raise VersioningError(422, "只能轉給啟用中的工程師或管理員")
    old = r.reserved_by
    r.reserved_by_id = to.id
    r.reserved_by = to
    r.expires_at = utcnow() + timedelta(days=get_config(db)["reserve_days"])
    r.extend_count = 0
    r.reminded_stage = ""
    audit.log(db, user, "number_reassign", "number", r.id, number=r.number, frm=old.display_name, to=to.display_name, note=note or None)
    notify(db, [old], f"預約圖號已轉移：{r.number}", f"{user.display_name} 把圖號 {r.number} 轉給 {to.display_name}。{note}", LINK)
    notify(db, [to], f"你取得預約圖號：{r.number}",
           f"{user.display_name} 把圖號 {r.number}（{r.title or '未填品名'}）轉給你，期限 {r.expires_at:%Y-%m-%d}。{note}", LINK)


def release(db: Session, r: NumberReservation, user: User, note: str = "") -> None:
    if user.role != Role.admin:
        raise VersioningError(403, "只有管理員可以釋出號碼")
    _need_reserved(r)
    r.status = NumberStatus.released
    r.released_by_id = user.id
    r.released_at = utcnow()
    r.release_note = note
    audit.log(db, user, "number_release", "number", r.id, number=r.number, note=note or None)
    notify(db, [r.reserved_by], f"預約圖號已釋出：{r.number}",
           f"{user.display_name} 釋出了你預約的圖號 {r.number}，之後可能發給其他人。{note}", LINK)


# ---------------------------------------------------------------- 提醒


def send_reminders(db: Session, now: datetime | None = None) -> dict:
    """到期前提醒預約人一次；過期時通知預約人與管理員一次。過期不改狀態，由管理員處理。"""
    from app.models import User as U

    now = now or utcnow()
    cfg = get_config(db)
    soon_cut = now + timedelta(days=cfg["remind_days_before"])
    rows = db.scalars(
        select(NumberReservation)
        .where(NumberReservation.status == NumberStatus.reserved, NumberReservation.expires_at.is_not(None))
        .options(selectinload(NumberReservation.reserved_by))
    ).all()
    soon, expired = [], []
    for r in rows:
        exp = _aware(r.expires_at)
        if exp < now and r.reminded_stage != "expired":
            r.reminded_stage, r.reminded_at = "expired", now
            expired.append(r)
        elif now <= exp <= soon_cut and r.reminded_stage == "" and cfg["remind_days_before"] > 0:
            r.reminded_stage, r.reminded_at = "soon", now
            soon.append(r)
    by_user: dict[int, list] = {}
    for r in soon:
        by_user.setdefault(r.reserved_by_id, []).append(r)
    for rs in by_user.values():
        lines = "、".join(f"{r.number}（{_aware(r.expires_at):%m-%d} 到期）" for r in rs)
        notify(db, [rs[0].reserved_by], f"預約圖號即將到期：{len(rs)} 個",
               f"{lines}。還要用請在到期前延長，或改作廢。", LINK)
    by_user = {}
    for r in expired:
        by_user.setdefault(r.reserved_by_id, []).append(r)
    for rs in by_user.values():
        notify(db, [rs[0].reserved_by], f"預約圖號已過期：{len(rs)} 個",
               f"{'、'.join(r.number for r in rs)} 已過期，號碼仍保留給你；要繼續使用請找管理員延長。", LINK)
    if expired:
        admins = db.scalars(select(U).where(U.role == Role.admin, U.is_active.is_(True))).all()
        notify(db, admins, f"有 {len(expired)} 個預約圖號已過期",
               "、".join(f"{r.number}（{r.reserved_by.display_name}）" for r in expired[:30])
               + "。請到「圖號申請」的號碼清單選「已過期」處理：延長、轉給別人或釋出。", LINK + "?expired=1")
    return {"numbers_soon": len(soon), "numbers_expired": len(expired)}


# ---------------------------------------------------------------- 查詢與輸出


def display_status(r: NumberReservation, now: datetime | None = None, cfg: dict | None = None) -> str:
    if r.status != NumberStatus.reserved:
        return r.status.value
    now = now or utcnow()
    if r.expires_at is None:
        return "reserved"
    exp = _aware(r.expires_at)
    if exp < now:
        return "expired"
    days = (cfg or {}).get("remind_days_before", DEFAULTS["remind_days_before"])
    return "expiring" if exp <= now + timedelta(days=days) else "reserved"


def _user(u: User | None) -> dict | None:
    return {"id": u.id, "username": u.username, "display_name": u.display_name} if u else None


def out(r: NumberReservation, user: User, now: datetime | None = None, cfg: dict | None = None) -> dict:
    now = now or utcnow()
    st = display_status(r, now, cfg)
    admin = user.role == Role.admin
    reserved = r.status == NumberStatus.reserved
    mine = r.reserved_by_id == user.id
    doc = r.used_document
    return {
        "id": r.id,
        "number": r.number,
        "rule": {"id": r.rule.id, "name": r.rule.name} if r.rule else None,
        "seq": r.seq,
        "doc_type": r.doc_type.value if r.doc_type else None,
        "title": r.title,
        "project": {"id": r.project.id, "code": r.project.code, "name": r.project.name} if r.project else None,
        "deliverable_id": r.deliverable_id,
        "note": r.note,
        "status": r.status.value,
        "display_status": st,
        "reserved_by": _user(r.reserved_by),
        "reserved_at": r.reserved_at,
        "expires_at": r.expires_at,
        "extend_count": r.extend_count,
        "used_document": {"id": doc.id, "doc_number": doc.full_number, "doc_type": doc.doc_type.value, "title": doc.title} if doc else None,
        "used_at": r.used_at,
        "released_by": _user(r.released_by),
        "released_at": r.released_at,
        "release_note": r.release_note,
        "can_void": reserved and (mine or admin),
        "can_extend": reserved and (admin or (mine and r.extend_count == 0 and st != "expired")),
        "can_admin": reserved and admin,
    }


def query(db: Session, user: User, status: str | None = None, mine: bool = False, rule_id: int | None = None,
          q: str | None = None, expired: bool = False):
    stmt = select(NumberReservation).options(
        selectinload(NumberReservation.rule),
        selectinload(NumberReservation.project),
        selectinload(NumberReservation.reserved_by),
        selectinload(NumberReservation.released_by),
        selectinload(NumberReservation.used_document),
    )
    now = utcnow()
    if expired:
        stmt = stmt.where(NumberReservation.status == NumberStatus.reserved, NumberReservation.expires_at < now)
    elif status == "expiring":
        cut = now + timedelta(days=get_config(db)["remind_days_before"])
        stmt = stmt.where(NumberReservation.status == NumberStatus.reserved, NumberReservation.expires_at >= now,
                          NumberReservation.expires_at <= cut)
    elif status:
        stmt = stmt.where(NumberReservation.status == NumberStatus(status))
    if mine:
        stmt = stmt.where(NumberReservation.reserved_by_id == user.id)
    if rule_id:
        stmt = stmt.where(NumberReservation.rule_id == rule_id)
    if q and q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(NumberReservation.number.ilike(like), NumberReservation.title.ilike(like)))
    return stmt.order_by(NumberReservation.id.desc())


def mine_available(db: Session, user: User, doc_type: DocType | None = None) -> list[NumberReservation]:
    stmt = (
        select(NumberReservation)
        .where(NumberReservation.reserved_by_id == user.id, NumberReservation.status == NumberStatus.reserved)
        .options(selectinload(NumberReservation.project), selectinload(NumberReservation.rule))
        .order_by(NumberReservation.number)
    )
    rows = db.scalars(stmt).all()
    if doc_type is not None:
        rows = [r for r in rows if r.doc_type in (None, doc_type) and (not r.rule or not r.rule.doc_types or doc_type.value in r.rule.doc_types)]
    return rows


def expiring_count(db: Session, user: User) -> int:
    cut = utcnow() + timedelta(days=get_config(db)["remind_days_before"])
    return db.scalar(
        select(func.count(NumberReservation.id)).where(
            NumberReservation.reserved_by_id == user.id,
            NumberReservation.status == NumberStatus.reserved,
            NumberReservation.expires_at <= cut,
        )
    ) or 0


def rule_out(db: Session, rule: NumberRule) -> dict:
    counters = db.scalars(select(NumberCounter).where(NumberCounter.rule_id == rule.id).order_by(NumberCounter.key)).all()
    seq = _seq(rule)
    w = seq["width"] if seq else 0
    return {
        "id": rule.id,
        "name": rule.name,
        "description": rule.description,
        "doc_types": rule.doc_types,
        "segments": rule.segments,
        "is_active": rule.is_active,
        "sort": rule.sort,
        "issued": issued_count(db, rule),
        "has_seq": seq is not None,
        "example": "".join(
            s.get("value") or (s["options"][0]["value"] if s["type"] == "select" else "PRJ" if s["type"] == "project"
                               else "X" * s.get("length", 0) if s["type"] == "input" else str(s.get("start", 0)).zfill(w))
            for s in rule.segments
        ),
        "counters": [
            {"key": c.key.replace(SEQ, "#" * w), "next": _format(c.key, rule, c.next_value) if c.next_value < 10**w else "（已用完）",
             "next_value": c.next_value}
            for c in counters
        ],
    }


def export_excel(db: Session, user: User, rows: list[NumberReservation]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    from app.services import watermark

    tz = watermark._now().tzinfo

    def t(d):
        return _aware(d).astimezone(tz).strftime("%Y-%m-%d") if d else ""

    wb = Workbook()
    ws = wb.active
    ws.title = "圖號"
    ws.append(["圖號", "狀態", "規則", "類型", "品名", "專案", "預約人", "預約日", "到期日", "使用文件", "使用日", "處理人", "處理日", "說明"])
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor=pdf_brand.XLSX_HEAD_DARK)
    from app.services.bom import DOC_TYPE_LABEL

    cfg = get_config(db)
    now = utcnow()
    for r in rows:
        ws.append([
            r.number, STATUS_LABEL[display_status(r, now, cfg)], r.rule.name if r.rule else "",
            DOC_TYPE_LABEL.get(r.doc_type.value, "") if r.doc_type else "", r.title,
            r.project.code if r.project else "", r.reserved_by.display_name, t(r.reserved_at), t(r.expires_at),
            r.used_document.full_number if r.used_document else "", t(r.used_at),
            r.released_by.display_name if r.released_by else "", t(r.released_at), r.release_note or r.note,
        ])
    for col, w in zip("ABCDEFGHIJKLMN", [16, 9, 14, 9, 24, 10, 10, 12, 12, 18, 12, 10, 12, 30]):
        ws.column_dimensions[col].width = w
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

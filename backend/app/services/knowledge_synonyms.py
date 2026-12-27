"""設計知識搜尋的同義詞庫（P86）。

公司主力是滾齒凸輪轉台與搖擺頭，同一件事常有好幾種寫法（滾子凸輪／滾齒凸輪／roller gear cam、
轉塔滾子／從動滾子／cam follower、剝離／點蝕／pitting）。查詢中出現同組任一詞時，其他詞一起搜尋，
原詞權重 1、擴展詞 0.7（見 knowledge._rank）。不需要 AI，一定可用。
"""

from __future__ import annotations

import io
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import GlossaryTerm, KnowledgeSynonym, SystemSetting, User
from app.services import audit
from app.services.versioning import VersioningError

MAX_TERMS = 12
MAX_LEN = 50
SEED_KEY = "knowledge_synonyms_seeded"
SPLIT = re.compile(r"[、,，/／;；\n]+")

# 用詞對齊 P59 app/services/cam_tools.py（滾齒凸輪、轉塔滾子、中心距、預壓、壓力角、包角、根切）
DEFAULTS: list[list[str]] = [
    ["滾齒凸輪", "滾子凸輪", "滾柱凸輪", "roller gear cam", "globoidal cam"],
    ["轉塔滾子", "從動滾子", "凸輪從動件", "滾子軸承從動件", "cam follower"],
    ["轉塔", "從動盤", "分度盤", "turret"],
    ["分度", "轉位", "indexing"],
    ["預壓", "預緊", "preload"],
    ["中心距", "軸間距", "center distance"],
    ["背隙", "間隙", "游隙", "backlash"],
    ["凸輪曲線", "運動曲線", "位移曲線", "cam profile"],
    ["壓力角", "導程角", "pressure angle"],
    ["剝離", "點蝕", "麻點", "pitting"],
    ["磨耗", "磨損", "wear"],
    ["滾子包角", "嚙合包角", "wrap angle"],
    ["根切", "過切", "undercut"],
    ["分度精度", "定位精度", "indexing accuracy"],
    ["異音", "噪音", "noise"],
    ["剛性", "剛度", "stiffness"],
    ["熱變位", "熱變形", "thermal displacement"],
    ["夾緊", "鎖緊", "clamp"],
]


# P107 補充：每列第一個詞已在某組時把其他詞加進那組，否則新增一組。改內容時換 SEED_MORE_KEY
MORE: list[list[str]] = [
    ["凸輪從動件", "滾子從動件", "從動件"],
    ["扭矩", "扭力", "力矩", "torque"],
    ["剎車", "煞車", "制動", "brake"],
    ["潤滑脂", "黃油", "牛油", "grease"],
    ["真圓度", "圓度", "roundness"],
    ["同軸度", "同心度", "concentricity"],
    ["搖擺頭", "擺頭", "擺動頭"],
    ["轉台", "旋轉工作台", "迴轉工作台", "rotary table"],
    ["編碼器", "encoder"],
    ["油封", "oil seal"],
    ["粗糙度", "光潔度", "roughness"],
    ["斜角滾珠軸承", "角接觸軸承", "angular contact"],
]
SEED_MORE_KEY = "knowledge_synonyms_p107"


def fail(status: int, msg: str):
    raise VersioningError(status, msg)


def _key(w: str) -> str:
    return re.sub(r"\s+", " ", w.strip()).lower()


def clean_terms(raw) -> list[str]:
    if isinstance(raw, str):
        raw = SPLIT.split(raw)
    out: list[str] = []
    seen: set[str] = set()
    for w in raw or []:
        w = re.sub(r"\s+", " ", str(w or "")).strip()
        if not w:
            continue
        if len(w) > MAX_LEN:
            fail(422, f"「{w[:20]}…」太長（最多 {MAX_LEN} 字）")
        if _key(w) not in seen:
            seen.add(_key(w))
            out.append(w)
    if len(out) < 2:
        fail(422, "同義詞組至少要 2 個詞")
    if len(out) > MAX_TERMS:
        fail(422, f"同義詞組最多 {MAX_TERMS} 個詞")
    return out


def groups(db: Session) -> list[KnowledgeSynonym]:
    return list(db.scalars(select(KnowledgeSynonym).order_by(KnowledgeSynonym.id)).all())


def _owner(db: Session, exclude_id: int | None = None) -> dict[str, KnowledgeSynonym]:
    return {_key(w): g for g in groups(db) if g.id != exclude_id for w in g.terms or []}


def _check_unique(db: Session, terms: list[str], exclude_id: int | None = None) -> None:
    owner = _owner(db, exclude_id)
    for w in terms:
        g = owner.get(_key(w))
        if g:
            fail(422, f"「{w}」已在另一組同義詞（{'、'.join(g.terms)}）")


def out(g: KnowledgeSynonym) -> dict:
    return {"id": g.id, "terms": list(g.terms or []), "note": g.note,
            "updated_at": g.updated_at.isoformat() if g.updated_at else None}


def create(db: Session, user: User, data: dict) -> KnowledgeSynonym:
    terms = clean_terms(data.get("terms"))
    _check_unique(db, terms)
    g = KnowledgeSynonym(terms=terms, note=str(data.get("note") or "")[:500], created_by_id=user.id)
    db.add(g)
    db.flush()
    audit.log(db, user, "knowledge_synonym_create", "knowledge_synonym", g.id, terms="、".join(terms))
    return g


def update(db: Session, user: User, g: KnowledgeSynonym, data: dict) -> KnowledgeSynonym:
    terms = clean_terms(data.get("terms"))
    _check_unique(db, terms, g.id)
    g.terms = terms
    if "note" in data:
        g.note = str(data.get("note") or "")[:500]
    db.flush()
    audit.log(db, user, "knowledge_synonym_update", "knowledge_synonym", g.id, terms="、".join(terms))
    return g


def delete(db: Session, user: User, g: KnowledgeSynonym) -> None:
    audit.log(db, user, "knowledge_synonym_delete", "knowledge_synonym", g.id, terms="、".join(g.terms or []))
    db.delete(g)
    db.flush()


def seed_defaults(db: Session) -> int:
    """第一次啟動時建立預設同義組（只建一次；之後使用者刪改不會再補回）。"""
    if db.get(SystemSetting, SEED_KEY):
        return 0
    owner = _owner(db)
    n = 0
    for terms in DEFAULTS:
        if any(_key(w) in owner for w in terms):
            continue
        g = KnowledgeSynonym(terms=list(terms), note="預設（滾齒凸輪機構常用說法）")
        db.add(g)
        for w in terms:
            owner[_key(w)] = g
        n += 1
    db.add(SystemSetting(key=SEED_KEY, value={"count": n}))
    db.commit()
    return n


def seed_more(db: Session) -> int:
    """P107 補充的常用說法（只做一次）。已被使用者放在別組的詞不動。"""
    if db.get(SystemSetting, SEED_MORE_KEY):
        return 0
    n = 0
    for terms in MORE:
        owner = _owner(db)
        free = [w for w in terms if _key(w) not in owner]
        home = owner.get(_key(terms[0]))
        if home and free:
            home.terms = [*home.terms, *free][:MAX_TERMS]
        elif not home and len(free) >= 2:
            db.add(KnowledgeSynonym(terms=free, note="預設（機械設計常用說法）"))
        else:
            continue
        db.flush()
        n += 1
    db.add(SystemSetting(key=SEED_MORE_KEY, value={"count": n}))
    db.commit()
    return n


# ---------------------------------------------------------------- 查詢擴展


def expand(db: Session, q: str, cache: list[KnowledgeSynonym] | None = None) -> list[str]:
    """查詢中出現的詞所屬同義組的其他詞（不含查詢裡已有的），依詞庫順序。"""
    low = _key(q)
    if not low:
        return []
    extra: list[str] = []
    for g in cache if cache is not None else groups(db):
        words = g.terms or []
        if any(_key(w) and _key(w) in low for w in words):
            for w in words:
                if _key(w) not in low and w not in extra:
                    extra.append(w)
    return extra[:24]


# ---------------------------------------------------------------- 對照詞庫、Excel


def from_glossary(db: Session, user: User) -> dict:
    """把 P84 對照詞庫已確認的英文譯名帶入：中文＋英文成一組；中文已在某組時把英文加進那組。"""
    owner = _owner(db)
    created = merged = 0
    for t in db.scalars(select(GlossaryTerm).where(GlossaryTerm.en_status == "confirmed", GlossaryTerm.en != "")).all():
        zh, en = t.zh.strip(), t.en.strip()
        if not zh or not en or len(zh) > MAX_LEN or len(en) > MAX_LEN or _key(en) in owner:
            continue
        g = owner.get(_key(zh))
        if g:
            if len(g.terms or []) >= MAX_TERMS:
                continue
            g.terms = [*g.terms, en]
            merged += 1
        else:
            g = KnowledgeSynonym(terms=[zh, en], note="由對照詞庫帶入", created_by_id=user.id)
            db.add(g)
            owner[_key(zh)] = g
            created += 1
        owner[_key(en)] = g
    db.flush()
    audit.log(db, user, "knowledge_synonym_glossary", "knowledge_synonym", None, created=created, merged=merged)
    return {"created": created, "merged": merged}


def export_xlsx(db: Session) -> bytes:
    from openpyxl import Workbook

    from app.services.ecn_effectivity import _sheet

    wb = Workbook()
    _sheet(wb, "同義詞庫", ["同義詞", "備註"], [["、".join(g.terms or []), g.note] for g in groups(db)], [70, 30], first=True)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def import_xlsx(db: Session, user: User, data: bytes) -> dict:
    """每列一組（詞用「、」或逗號分隔）；與現有某一組有重疊時併入那組，同時重疊兩組以上的列略過。"""
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        fail(422, "無法讀取 Excel 檔")
    rows = list(wb.worksheets[0].iter_rows(values_only=True))
    if not rows:
        fail(422, "檔案是空的")
    head = [str(c or "").strip() for c in rows[0]]
    if "同義詞" not in head:
        fail(422, "第一列要有「同義詞」欄位")
    ci, ni = head.index("同義詞"), head.index("備註") if "備註" in head else None
    created = merged = 0
    skipped: list[str] = []
    for n, r in enumerate(rows[1:], start=2):
        raw = str(r[ci] or "").strip() if ci < len(r) else ""
        if not raw:
            continue
        try:
            terms = clean_terms(raw)
        except VersioningError as e:
            skipped.append(f"第 {n} 列：{e.message}")
            continue
        owner = _owner(db)
        hit = {owner[_key(w)].id: owner[_key(w)] for w in terms if _key(w) in owner}
        note = str(r[ni] or "").strip() if ni is not None and ni < len(r) and r[ni] else ""
        if len(hit) > 1:
            skipped.append(f"第 {n} 列：詞分屬不同的同義組")
            continue
        if hit:
            g = next(iter(hit.values()))
            union = list(g.terms) + [w for w in terms if _key(w) not in {_key(x) for x in g.terms}]
            if len(union) > MAX_TERMS:
                skipped.append(f"第 {n} 列：併入後超過 {MAX_TERMS} 個詞")
                continue
            if len(union) > len(g.terms):
                g.terms = union
                merged += 1
            if note:
                g.note = note[:500]
        else:
            db.add(KnowledgeSynonym(terms=terms, note=note[:500], created_by_id=user.id))
            created += 1
        db.flush()
    audit.log(db, user, "knowledge_synonym_import", "knowledge_synonym", None, created=created, merged=merged, skipped=len(skipped))
    return {"created": created, "merged": merged, "skipped": skipped}

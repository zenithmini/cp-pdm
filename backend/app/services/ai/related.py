"""AI 分析共用：依文件（與機種）找相關的過去記錄（P90 設計變更、P91 設計審查共用）。

回傳 knowledge.Hit，未結案優先、同狀態依來源順序與新到舊；交給 AI 時用 knowledge._source_text 取內文。
- mech：機構計算紀錄（CalcRun.document_id）；calc：計算書（CalcLink 關聯到這些文件的計算書 CalcSheet）。
- review：設計審查待辦；fmea：DFMEA 的 AP 高／中項目。
"""

from __future__ import annotations

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import (
    CalcLink,
    CalcRun,
    CalcSheet,
    CamCase,
    CamCaseLink,
    Fmea,
    FmeaRow,
    ecr_documents,
)

ORDER = ("ecr", "ecn", "quality", "field", "proto", "lesson", "review", "fmea", "cam", "mech", "calc")
LABEL = {"quality": "品質異常／8D", "field": "現場回報", "proto": "試作問題", "lesson": "設計經驗", "ecn": "ECN", "ecr": "ECR",
         "cam": "凸輪案例", "calc": "計算書", "mech": "機構計算", "review": "設計審查待辦", "fmea": "DFMEA"}


def related_ids(db: Session, doc_ids: list[int], model_ids: list[int] | None = None, *, exclude_ecr: int | None = None,
                exclude_ecn: set[int] | None = None, types: tuple[str, ...] = ORDER) -> dict[str, set[int]]:
    from app.services.cam_cases import _issue_ids

    doc_ids = sorted(set(doc_ids))
    if not doc_ids:
        return {}
    ids = {k: set(v) for k, v in _issue_ids(db, doc_ids, sorted(set(model_ids or []))).items()}
    if "ecr" in types:
        ids["ecr"] = set(db.scalars(select(ecr_documents.c.ecr_id).where(ecr_documents.c.document_id.in_(doc_ids)))) - {exclude_ecr}
    ids["ecn"] = ids.get("ecn", set()) - (exclude_ecn or set())
    if "cam" in types:
        ids["cam"] = set(db.scalars(select(CamCase.id).where(or_(
            CamCase.model_document_id.in_(doc_ids),
            CamCase.id.in_(select(CamCaseLink.case_id).where(CamCaseLink.kind == "document", CamCaseLink.ref_id.in_(doc_ids)))))))
    if "mech" in types:
        ids["mech"] = set(db.scalars(select(CalcRun.id).where(CalcRun.document_id.in_(doc_ids))))
    if "calc" in types:
        ids["calc"] = set(db.scalars(select(CalcSheet.id).where(or_(
            CalcSheet.document_id.in_(doc_ids),
            CalcSheet.document_id.in_(select(CalcLink.calc_document_id).where(CalcLink.target_document_id.in_(doc_ids)))))))
    if "review" in types:
        from app.services.design_reviews import _related_actions

        ids["review"] = {a.id for a in _related_actions(db, doc_ids)}
    if "fmea" in types:
        ids["fmea"] = set(db.scalars(select(FmeaRow.id).join(Fmea, FmeaRow.fmea_id == Fmea.id)
                                     .where(Fmea.document_id.in_(doc_ids), FmeaRow.ap.in_(("H", "M")))))
    return {t: ids.get(t, set()) for t in types}


def collect(db: Session, doc_ids: list[int], model_ids: list[int] | None = None, *, limit: int = 30, **kw) -> list:
    from app.services.knowledge import ADAPTERS, Filters

    ids = related_ids(db, doc_ids, model_ids, **kw)
    hits = []
    for i, t in enumerate(ORDER):
        if ids.get(t) and t in ADAPTERS:
            for h in ADAPTERS[t](db, Filters([], ids=sorted(ids[t]))):
                hits.append((i, h))
    hits.sort(key=lambda x: (not x[1].is_open, x[0], -(x[1].date.toordinal() if x[1].date else 0), -x[1].id))
    return [h for _, h in hits[:limit]]


def source_meta(hits: list) -> list[dict]:
    from app.services.knowledge import SOURCES

    return [{"n": i + 1, "type": h.type, "type_label": LABEL.get(h.type) or SOURCES.get(h.type, h.type), "id": h.id,
             "number": h.number, "title": h.title, "link": h.link, "is_open": bool(h.is_open)} for i, h in enumerate(hits)]


def source_parts(sources: list[dict], hits: list, chars: int = 2000) -> list[dict]:
    from app.services.knowledge import _source_text

    return [{"kind": "source", "title": f"[{s['n']}] {s['type_label']} {h.number} {h.title}".strip(), "text": _source_text(h)[:chars]}
            for s, h in zip(sources, hits)]

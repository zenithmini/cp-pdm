"""P107：找資料的題庫。改搜尋程式時，命中率不能低於 FLOOR。"""

import json
from pathlib import Path

import pytest

from app.db import SessionLocal
from app.services.ai import index
from tests.pdf_helpers import make_pdf
from tests.test_ai_index_qa import upload_file

DATA = json.loads((Path(__file__).parent / "retrieval_cases.json").read_text(encoding="utf-8"))
FLOOR = {"top1": 0.93, "top3": 0.95, "hold3": 0.93}


@pytest.fixture
def library(client, admin):
    return {d["number"]: upload_file(client, admin, d["number"], d["title"], d["type"], f"{d['number']}.pdf", make_pdf(d["pages"]))["id"]
            for d in DATA["docs"]}


def rank_of(db, ids: dict, case: dict) -> int | None:
    hits = index.search(db, case["q"], None, None, limit=5)
    for i, (c, _) in enumerate(hits, 1):
        if c.document_id == ids[case["doc"]] and c.page == case["page"]:
            return i
    return None


def run_bank(db, ids, cases, label):
    ranks = [(c, rank_of(db, ids, c)) for c in cases]
    score = {f"top{k}": sum(1 for _, r in ranks if r and r <= k) / len(ranks) for k in (1, 3, 5)}
    print(f"\n{label}", len(ranks), "題", {k: f"{v:.0%}" for k, v in score.items()})
    for c, r in ranks:
        if r != 1:
            print("  ", r or "找不到", c["q"], c["doc"], c["page"])
    return score


def test_question_bank(library):
    with SessionLocal() as db:
        a = run_bank(db, library, DATA["cases"], "題庫")
        b = run_bank(db, library, DATA["holdout"], "保留題")  # 調整搜尋時不看這一組，避免只對題庫有效
    assert a["top1"] >= FLOOR["top1"] and a["top3"] >= FLOOR["top3"]
    assert b["top3"] >= FLOOR["hold3"]

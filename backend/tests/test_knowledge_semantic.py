"""P86：知識搜尋語意強化（滾齒凸輪同義詞、向量語意比對、收藏、搜尋紀錄與統計）。"""

import io
from datetime import timedelta

from openpyxl import Workbook, load_workbook
from sqlalchemy import select

from app.db import SessionLocal, engine
from app.models import (
    ChangeNotice,
    GlossaryTerm,
    KnowledgeQuery,
    KnowledgeSynonym,
    KnowledgeVector,
    Lesson,
    QualityIssue,
    SystemSetting,
    User,
    utcnow,
)
from app.services import knowledge_log, knowledge_synonyms, knowledge_vectors
from app.services.ai import providers
from app.tools import perf_bench

K = "/api/knowledge"


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json() if r.content else None


def uid():
    with SessionLocal() as db:
        return db.scalar(select(User.id).where(User.username == "admin"))


def seed():
    """滾齒凸輪轉台的案例，故意用和查詢不同的寫法。"""
    u = uid()
    with SessionLocal() as db:
        db.add(Lesson(number="LL-0101", title="滾齒凸輪凸輪面剝離", problem="RT-320 運轉 3000 小時後凸輪面剝離",
                      cause="轉塔滾子預壓過大、潤滑不足", recommendation="預壓改依中心距實測調整", created_by_id=u))
        db.add(Lesson(number="LL-0102", title="轉塔滾子表層剝落", problem="分度時有週期性振動", cause="滾子材質熱處理不良",
                      recommendation="改用滲碳滾子", created_by_id=u))
        db.add(Lesson(number="LL-0103", title="夾緊油壓不足", problem="切削時轉台微動", cause="油壓單元洩漏", created_by_id=u))
        db.add(QualityIssue(number="QI-0101", title="搖擺頭分度後凸輪面剝離", description="客戶端 B 軸異音", status="analysis",
                            created_by_id=u))
        db.add(ChangeNotice(number="ECN-0101", title="轉塔滾子預壓不足改善", description="追加偏心軸調整中心距", created_by_id=u))
        db.commit()


def types_of(r):
    return {(x["type"], x["number"]) for x in r["results"]}


def test_synonyms_expand_roller_cam_terms(client, admin, make_user):
    viewer = make_user("view", role="viewer")
    eng = make_user("eng")
    seed()
    # 預設詞庫：滾齒凸輪機構用語，只建一次
    groups = ok(client.get(f"{K}/synonyms", headers=viewer))
    assert any("滾子凸輪" in g["terms"] and "roller gear cam" in g["terms"] for g in groups)
    assert any("cam follower" in g["terms"] and "轉塔滾子" in g["terms"] for g in groups)
    assert not any("蝸桿" in w for g in groups for w in g["terms"])
    with SessionLocal() as db:
        assert db.get(SystemSetting, knowledge_synonyms.SEED_KEY)
        assert knowledge_synonyms.seed_defaults(db) == 0

    # 「滾子凸輪 點蝕」找得到寫成「滾齒凸輪凸輪面剝離」的經驗與 8D
    r = ok(client.get(f"{K}/search", headers=viewer, params={"q": "滾子凸輪 點蝕"}))
    assert ("lesson", "LL-0101") in types_of(r) and ("quality", "QI-0101") in types_of(r)
    assert "滾齒凸輪" in r["expanded"] and "剝離" in r["expanded"] and r["query_id"]
    assert r["results"][0]["number"] == "LL-0101" and r["results"][0]["match"] == "keyword"
    # 「cam follower 預緊」找得到「轉塔滾子預壓不足」的 ECN
    r = ok(client.get(f"{K}/search", headers=viewer, params={"q": "cam follower 預緊"}))
    assert ("ecn", "ECN-0101") in types_of(r) and {"轉塔滾子", "預壓"} <= set(r["expanded"])

    # 維護：檢視者不能改；重複詞 422；至少 2 詞
    body = {"terms": ["夾緊力", "clamping force"], "note": ""}
    assert client.post(f"{K}/synonyms", headers=viewer, json=body).status_code == 403
    g = ok(client.post(f"{K}/synonyms", headers=eng, json=body), 201)
    r = client.post(f"{K}/synonyms", headers=eng, json={"terms": "點蝕、表面疲勞"})
    assert r.status_code == 422 and "已在另一組" in r.text
    assert client.post(f"{K}/synonyms", headers=eng, json={"terms": ["只有一個"]}).status_code == 422
    g = ok(client.put(f"{K}/synonyms/{g['id']}", headers=eng, json={"terms": "夾緊力、clamping force、鎖緊力"}))
    assert g["terms"] == ["夾緊力", "clamping force", "鎖緊力"]
    ok(client.delete(f"{K}/synonyms/{g['id']}", headers=eng), 204)

    # Excel 匯出、匯入（重疊一組時併入，分屬兩組時略過）
    x = load_workbook(io.BytesIO(client.get(f"{K}/synonyms/export.xlsx", headers=viewer).content)).active
    assert x.cell(1, 1).value == "同義詞" and any("滾子凸輪" in str(c.value) for c in x["A"])
    wb = Workbook()
    for row in (["同義詞", "備註"], ["點蝕、表面疲勞", ""], ["凸輪軸承, 凸輪滾子軸承", "新"], ["預壓、背隙", ""]):
        wb.active.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    out = ok(client.post(f"{K}/synonyms/import", headers=eng, files={"file": ("s.xlsx", buf.getvalue())}))
    assert out["merged"] == 1 and out["created"] == 1 and len(out["skipped"]) == 1
    groups = ok(client.get(f"{K}/synonyms", headers=viewer))
    assert any("表面疲勞" in g["terms"] and "pitting" in g["terms"] for g in groups)

    # 從對照詞庫帶入（已確認的英文）
    with SessionLocal() as db:
        db.add(GlossaryTerm(zh="偏心軸", en="eccentric shaft", en_status="confirmed"))
        db.add(GlossaryTerm(zh="中心距", en="shaft center distance", en_status="confirmed"))
        db.add(GlossaryTerm(zh="止推環", en="thrust ring", en_status="suggested"))
        db.commit()
    out = ok(client.post(f"{K}/synonyms/from-glossary", headers=eng))
    assert out == {"created": 1, "merged": 1}
    groups = ok(client.get(f"{K}/synonyms", headers=viewer))
    assert any(g["terms"] == ["偏心軸", "eccentric shaft"] for g in groups)
    assert any("中心距" in g["terms"] and "shaft center distance" in g["terms"] for g in groups)
    assert not any("thrust ring" in g["terms"] for g in groups)


CONCEPTS = [
    ["剝離", "剝落", "表面疲勞", "點蝕", "pitting"],
    ["預壓", "預緊", "preload"],
    ["振動", "異音", "vibration"],
    ["夾緊", "油壓"],
]


class ConceptProvider(providers.Provider):
    """假的向量：依概念表計數（表層剝落與表面疲勞屬同一概念，但字面不重疊）。"""

    model = "concept"

    def __init__(self, fail=False):
        self.fail = fail
        self.calls = 0

    def embed(self, texts, model):
        self.calls += 1
        if self.fail:
            raise providers.AiError(502, "向量服務連不上")
        return [[float(sum(t.count(w) for w in c)) for c in CONCEPTS] + [0.01] for t in texts]


def vectors_on(client, admin):
    ok(client.put("/api/ai/settings", headers=admin, json={"provider": "fake", "embedding": {"enabled": True, "provider": "ollama"}}))
    p = ConceptProvider()
    providers.override("fake", p)
    return p


def test_vectors_sync_semantic_hits_and_fallback(client, admin, make_user):
    eng = make_user("eng")
    seed()
    # 未開啟：同步跳過、搜尋不用語意
    with SessionLocal() as db:
        assert knowledge_vectors.sync(db)["skipped"]
    assert client.post(f"{K}/vectors/sync", headers=admin).status_code == 409
    assert client.get(f"{K}/vectors", headers=eng).status_code == 403
    assert ok(client.get(f"{K}/search", headers=eng, params={"q": "表面疲勞"}))["semantic"] is False

    p = vectors_on(client, admin)
    try:
        st = ok(client.get(f"{K}/vectors", headers=admin))
        assert st["enabled"] and st["records"] == 5 and st["vectors"] == 0 and st["pending"] == 5
        out = ok(client.post(f"{K}/vectors/sync", headers=admin))
        assert out["embedded"] == 5 and out["removed"] == 0
        assert ok(client.post(f"{K}/vectors/sync", headers=admin))["embedded"] == 0  # 沒變更不重算
        assert ok(client.get(f"{K}/vectors", headers=admin))["pending"] == 0

        # 「表面疲勞」與「凸輪面剝離」「表層剝落」字面上不重疊（預設詞庫也沒有），只能靠語意找到
        r = ok(client.get(f"{K}/search", headers=eng, params={"q": "表面疲勞"}))
        assert r["semantic"] is True
        by = {x["number"]: x for x in r["results"]}
        assert by["LL-0102"]["match"] == "semantic" and by["LL-0102"]["extra"]["similarity"] > 0.3
        assert "LL-0103" not in by  # 不相關的不列
        assert by["LL-0101"]["match"] == "semantic" and by["QI-0101"]["match"] == "semantic"
        # 字面也命中時標 both
        r = ok(client.get(f"{K}/search", headers=eng, params={"q": "剝離"}))
        assert {x["number"]: x["match"] for x in r["results"]}["LL-0101"] == "both"
        # 篩選條件照樣套用到語意命中
        r = ok(client.get(f"{K}/search", headers=eng, params={"q": "表面疲勞", "types": "quality"}))
        assert {x["type"] for x in r["results"]} == {"quality"}

        # 改內文重算；封存刪除
        with SessionLocal() as db:
            les = db.scalar(select(Lesson).where(Lesson.number == "LL-0103"))
            les.problem = "夾緊時有振動"
            db.scalar(select(Lesson).where(Lesson.number == "LL-0102")).status = "archived"
            db.commit()
            out = knowledge_vectors.sync(db)
            assert out["embedded"] == 1 and out["removed"] == 1
            assert db.scalar(select(KnowledgeVector).where(KnowledgeVector.type == "lesson", KnowledgeVector.ref_id == les.id))

        # 查詢數固定（開啟向量時）
        qc = perf_bench.QueryCounter(engine)
        try:
            with qc.capture():
                ok(client.get(f"{K}/search", headers=eng, params={"q": "振動"}))
            n1 = len(qc.items)
            u = uid()
            with SessionLocal() as db:
                for i in range(15):
                    db.add(Lesson(number=f"LL-9{i:03d}", title=f"轉塔振動案例 {i}", created_by_id=u))
                db.commit()
                knowledge_vectors.sync(db)
            qc.items.clear()
            with qc.capture():
                r = ok(client.get(f"{K}/search", headers=eng, params={"q": "振動"}))
            assert r["counts"]["lesson"] >= 16 and len(qc.items) <= n1
        finally:
            qc.close()

        # 向量服務失敗：退回關鍵字，附說明
        providers.override("fake", ConceptProvider(fail=True))
        r = ok(client.get(f"{K}/search", headers=eng, params={"q": "滾齒凸輪"}))
        assert r["semantic"] is False and "向量服務連不上" in r["semantic_error"] and r["total"] >= 1
    finally:
        providers.override("fake", None)
    assert p.calls >= 3


def test_saved_queries_log_and_stats(client, admin, make_user):
    viewer = make_user("view", role="viewer")
    eng = make_user("eng")
    seed()
    # 收藏：檢視者可以收藏自己的，不能設共用；共用的大家都看得到
    assert client.post(f"{K}/saved", headers=viewer, json={"q": "凸輪面剝離", "shared": True}).status_code == 403
    mine = ok(client.post(f"{K}/saved", headers=viewer, json={"q": "凸輪面剝離", "types": ["lesson", "bogus"]}), 201)
    assert mine["types"] == ["lesson"] and mine["mine"]
    team = ok(client.post(f"{K}/saved", headers=eng, json={"q": "轉塔滾子預壓", "title": "預壓怎麼調", "shared": True}), 201)
    s = ok(client.get(f"{K}/saved", headers=viewer))
    assert [x["title"] for x in s["shared"]] == ["預壓怎麼調"] and [x["q"] for x in s["mine"]] == ["凸輪面剝離"]
    assert client.delete(f"{K}/saved/{team['id']}", headers=viewer).status_code == 403
    ok(client.delete(f"{K}/saved/{mine['id']}", headers=viewer), 204)
    assert ok(client.get(f"{K}/saved", headers=eng))["mine"] == []

    # 搜尋紀錄與點擊（只能回填自己的）
    r1 = ok(client.get(f"{K}/search", headers=viewer, params={"q": "凸輪面剝離"}))
    hit = r1["results"][0]
    other = {"query_id": r1["query_id"], "type": hit["type"], "id": hit["id"], "rank": 1}
    assert client.post(f"{K}/click", headers=eng, json=other).status_code == 404
    ok(client.post(f"{K}/click", headers=viewer, json={"query_id": r1["query_id"], "type": hit["type"], "id": hit["id"], "rank": 2}), 204)
    ok(client.post(f"{K}/click", headers=viewer, json={"query_id": r1["query_id"], "type": "ecn", "id": 1, "rank": 5}), 204)  # 只記第一次
    ok(client.get(f"{K}/search", headers=eng, params={"q": "凸輪面剝離 "}))
    for _ in range(2):
        assert ok(client.get(f"{K}/search", headers=eng, params={"q": "諧波減速機"}))["total"] == 0
    ok(client.get(f"{K}/search", headers=eng, params={"q": "  "}))  # 空白不記
    with SessionLocal() as db:
        assert db.query(KnowledgeQuery).count() == 4
        row = db.get(KnowledgeQuery, r1["query_id"])
        assert (row.clicked_type, row.clicked_rank) == (hit["type"], 2)

    assert client.get(f"{K}/stats", headers=viewer).status_code == 403
    st = ok(client.get(f"{K}/stats", headers=eng))
    assert st["searches"] == 4 and st["users"] == 2 and st["zero_count"] == 2
    assert st["top"][0] == {"q": "凸輪面剝離", "count": 2, "zero": 0}
    assert st["zero"] == [{"q": "諧波減速機", "count": 2}]
    assert st["click_rate"] == 0.25 and st["avg_rank"] == 2 and st["by_source"][0]["count"] == 1 and len(st["weekly"]) >= 1
    assert client.get(f"{K}/stats", headers=eng, params={"since": "2027-01-02", "until": "2027-01-01"}).status_code == 422
    wb = load_workbook(io.BytesIO(client.get(f"{K}/stats/export.xlsx", headers=eng).content))
    assert wb.sheetnames == ["熱門查詢", "零結果查詢", "各來源點擊", "每週搜尋量", "搜尋紀錄"]
    assert wb["零結果查詢"].cell(2, 1).value == "諧波減速機" and wb["搜尋紀錄"].max_row == 5

    # 保留 365 天
    with SessionLocal() as db:
        db.get(KnowledgeQuery, r1["query_id"]).created_at = utcnow() - timedelta(days=400)
        db.commit()
        assert knowledge_log.purge(db) == 1
        assert db.query(KnowledgeQuery).count() == 3


def test_migration_downgrade():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0067")
    names = set(inspect(engine).get_table_names())
    assert not names & {"knowledge_synonyms", "knowledge_vectors", "knowledge_saved", "knowledge_queries"} and "glossary_terms" in names
    command.upgrade(cfg, "head")
    assert {"knowledge_synonyms", "knowledge_vectors", "knowledge_saved", "knowledge_queries"} <= set(inspect(engine).get_table_names())
    with SessionLocal() as db:
        assert db.query(KnowledgeSynonym).count() >= 0

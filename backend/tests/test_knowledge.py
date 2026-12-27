"""P85：設計知識搜尋整合（跨來源搜尋、篩選、權限、AI 彙整）。"""

from sqlalchemy import select

from app.services.ai.policy import CLASSES as ALL_DATA
from app.db import SessionLocal, engine
from app.models import (
    CalcRun,
    CalcSheet,
    ChangeNotice,
    ChangeRequest,
    DesignReview,
    DesignReviewAction,
    Document,
    FieldReport,
    Fmea,
    FmeaRow,
    Lesson,
    Project,
    PrototypeBuild,
    PrototypeIssue,
    QualityIssue,
    QualityIssueAction,
    QualityIssueCost,
    User,
    VersionPage,
)
from app.services.ai import providers
from app.services.ai.providers import AiResult
from app.tools import perf_bench
from tests.p3_helpers import upload

K = "/api/knowledge"
ALL = ["document", "calc", "mech", "lesson", "quality", "ecr", "ecn", "field", "fmea", "proto", "review"]


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json()


def seed(client, admin):
    """每個來源各一筆談「蝸輪磨耗」的資料，另加一份不相關與一份作廢的文件。"""
    worm = upload(client, admin, "RSH320AB0000", "蝸輪", "drawing_2d")
    calc = upload(client, admin, "CAL-0001", "蝸輪強度計算書", "calculation")
    upload(client, admin, "RSH320AC0000", "底座")
    old = upload(client, admin, "RSH320AD0000", "舊蝸輪磨耗對策圖")
    with SessionLocal() as db:
        uid = db.scalar(select(User.id).where(User.username == "admin"))
        prj = Project(code="P-RT", name="五軸轉台")
        db.add(prj)
        db.flush()
        d = db.get(Document, worm["id"])
        d.project_id = prj.id
        v = d.versions[-1]
        db.add(VersionPage(version_id=v.id, page=3, text="第三章 潤滑：蝸輪齒面磨耗通常來自潤滑油黏度不足與背隙調整過緊。"))
        db.get(Document, old["id"]).state = "obsolete"
        db.add(CalcSheet(document_id=calc["id"], kind="strength", summary="蝸輪齒面接觸應力與磨耗壽命檢討",
                         results=[{"name": "安全係數", "value": 1.6, "unit": "", "ok": True}]))
        db.add(CalcRun(number="MC-0001", tool="bolt", title="蝸輪座螺栓", note="蝸輪磨耗後重新檢討預壓", created_by_id=uid))
        db.add(Lesson(number="LL-0001", title="蝸輪磨耗導致背隙變大", problem="出貨半年後分度精度變差", cause="蝸輪材質硬度不足",
                      recommendation="蝸輪改用 CuSn12Ni2 並做磨合", tags=["蝸輪"], project_id=prj.id, created_by_id=uid))
        db.add(Lesson(number="LL-0002", title="封存的蝸輪磨耗經驗", status="archived", created_by_id=uid))
        qi = QualityIssue(number="QI-0001", title="分度台定位超差", created_by_id=uid, description="客戶反映蝸輪磨耗", root_cause="潤滑油路堵塞",
                          corrective="加大油孔", status="analysis")
        db.add(qi)
        db.flush()
        db.add(QualityIssueAction(issue_id=qi.id, text="清查同批蝸輪"))
        db.add(QualityIssueCost(issue_id=qi.id, amount=987654, note="成本機密 SECRETCOST"))
        db.add(QualityIssue(number="QI-0002", title="已作廢的蝸輪磨耗", status="cancelled", created_by_id=uid))
        ecr = ChangeRequest(number="ECR-0001", title="蝸輪材質變更", reason="蝸輪磨耗過快", raised_by_id=uid, project_id=prj.id)
        db.add(ecr)
        db.flush()
        db.add(ChangeNotice(number="ECN-0001", ecr_id=ecr.id, title="蝸輪改材質", description="因應蝸輪磨耗改用錫青銅", created_by_id=uid,
                            status="closed"))
        db.add(FieldReport(number="FR-0001", document_id=worm["id"], version_id=v.id, description="現場蝸輪磨耗異音",
                           track_token="tok-knowledge-1", status="resolved", resolution="更換蝸輪"))
        fm = Fmea(number="FM-0001", document_id=worm["id"], title="蝸輪組 DFMEA", created_by_id=uid)
        db.add(fm)
        db.flush()
        db.add(FmeaRow(fmea_id=fm.id, item="蝸輪", failure_mode="齒面磨耗", cause="潤滑不足", action="加油量監控", action_status="open"))
        b = PrototypeBuild(code="PB-01", name="T1 試作", created_by_id=uid, project_id=prj.id)
        db.add(b)
        db.flush()
        db.add(PrototypeIssue(number="PI-0001", build_id=b.id, title="跑合後蝸輪磨耗", countermeasure="調整中心距", created_by_id=uid))
        dr = DesignReview(number="DR-0001", title="T1 設計審查", created_by_id=uid, project_id=prj.id)
        db.add(dr)
        db.flush()
        db.add(DesignReviewAction(review_id=dr.id, seq=1, title="確認蝸輪磨耗餘裕", detail="檢討磨耗量對背隙的影響"))
        db.commit()
        return {"worm": worm["id"], "calc": calc["id"], "old": old["id"], "project": prj.id}


def test_search_all_sources_filters_and_permissions(client, admin, make_user):
    viewer = make_user("view", role="viewer")
    ids = seed(client, admin)
    assert [s["key"] for s in ok(client.get(f"{K}/sources", headers=viewer))] == ALL + ["cam"]  # P87 凸輪案例

    r = ok(client.get(f"{K}/search", headers=viewer, params={"q": "蝸輪磨耗"}))
    types = {x["type"] for x in r["results"]}
    assert types == set(ALL), types
    assert all(r["counts"][t] >= 1 for t in ALL) and r["total"] == len(r["results"])
    assert "蝸輪" in r["terms"] and "磨耗" in r["terms"]
    # 作廢文件、封存經驗、作廢 8D 不出現；品質成本不帶出
    numbers = {x["number"] for x in r["results"]}
    assert not any(n.startswith("RSH320AD") for n in numbers) and "LL-0002" not in numbers and "QI-0002" not in numbers
    assert "SECRETCOST" not in str(r) and "987654" not in str(r)
    # 不相關文件不出現；PDF 內容命中帶頁碼與片段
    assert not any(n.startswith("RSH320AC") for n in numbers)
    doc = next(x for x in r["results"] if x["type"] == "document" and x["id"] == ids["worm"])
    assert doc["page"] == 3 and "磨耗" in doc["snippet"] and doc["link"] == f"/documents/{ids['worm']}"
    les = next(x for x in r["results"] if x["type"] == "lesson")
    assert les["link"] == "/lessons?q=LL-0001" and les["status_label"] == "重要"
    q8d = next(x for x in r["results"] if x["type"] == "quality")
    assert q8d["link"].startswith("/quality/") and q8d["status_label"] == "D4 原因分析"
    proto = next(x for x in r["results"] if x["type"] == "proto")
    assert "?issue=" in proto["link"] and proto["extra"]["build"] == "PB-01"

    # 來源篩選、專案、只看未結案、日期
    r = ok(client.get(f"{K}/search", headers=viewer, params={"q": "蝸輪磨耗", "types": "lesson,ecn"}))
    assert {x["type"] for x in r["results"]} == {"lesson", "ecn"} and set(r["counts"]) == {"lesson", "ecn"}
    r = ok(client.get(f"{K}/search", headers=viewer, params={"q": "蝸輪磨耗", "project_id": ids["project"]}))
    assert {x["type"] for x in r["results"]} == {"document", "lesson", "ecr", "ecn", "proto", "review", "field", "fmea"}
    r = ok(client.get(f"{K}/search", headers=viewer, params={"q": "蝸輪磨耗", "open_only": True}))
    got = {x["type"] for x in r["results"]}
    assert "ecn" not in got and "field" not in got and {"quality", "fmea", "proto", "review", "ecr", "lesson"} <= got
    r = ok(client.get(f"{K}/search", headers=viewer, params={"q": "蝸輪磨耗", "date_to": "2000-01-01"}))
    assert r["total"] == 0
    # 空白查詢不搜尋
    assert ok(client.get(f"{K}/search", headers=viewer, params={"q": "  "}))["results"] == []
    assert client.get(f"{K}/search", params={"q": "蝸輪"}).status_code == 401


def test_search_query_count_is_flat(client, admin):
    seed(client, admin)
    qc = perf_bench.QueryCounter(engine)
    try:
        with qc.capture():
            ok(client.get(f"{K}/search", headers=admin, params={"q": "蝸輪磨耗"}))
        n1 = len(qc.items)
        with SessionLocal() as db:
            uid = db.scalar(select(User.id).where(User.username == "admin"))
            for i in range(20):
                db.add(Lesson(number=f"LL-1{i:03d}", title=f"蝸輪磨耗案例 {i}", created_by_id=uid))
                qi = QualityIssue(number=f"QI-1{i:03d}", title=f"蝸輪磨耗 {i}", created_by_id=uid)
                db.add(qi)
                db.flush()
                db.add(QualityIssueAction(issue_id=qi.id, text="對策"))
            db.commit()
        qc.items.clear()
        with qc.capture():
            r = ok(client.get(f"{K}/search", headers=admin, params={"q": "蝸輪磨耗", "limit": 200}))
        assert r["counts"]["lesson"] == 21 and len(qc.items) <= n1
    finally:
        qc.close()


class CiteProvider(providers.Provider):
    model = "fake-cite"

    def __init__(self):
        self.parts = []

    def complete(self, system, parts, schema=None, cite=False, max_tokens=8000):
        self.parts = parts
        return AiResult(text="蝸輪磨耗多半是材質與潤滑問題 [1][2]。", cited=[1, 2], provider="fake", model="fake-cite")


def test_ai_summary_with_sources_manual_and_empty(client, admin, make_user):
    eng = make_user("eng")
    seed(client, admin)
    ok(client.put("/api/ai/settings", headers=admin, json={"provider": "fake"}))
    p = CiteProvider()
    providers.override("fake", p)
    try:
        r = ok(client.post(f"{K}/ask", headers=eng, json={"q": "蝸輪磨耗的原因與對策", "types": ["lesson", "quality", "ecn"]}))
        assert r["cited"] == [1, 2] and "[1]" in r["answer"]
        assert [s["n"] for s in r["sources"]] == list(range(1, len(r["sources"]) + 1)) and 3 <= len(r["sources"]) <= 10
        assert {s["type"] for s in r["sources"]} <= {"lesson", "quality", "ecn"}
        srcs = [x for x in p.parts if x["kind"] == "source"]
        assert len(srcs) == len(r["sources"]) and p.parts[-1]["text"].startswith("問題：")
        assert "SECRETCOST" not in str(p.parts)
        # 沒有結果時不呼叫 AI
        p.parts = []
        r = ok(client.post(f"{K}/ask", headers=eng, json={"q": "完全不相干的液壓剎車"}))
        assert r["sources"] == [] and "沒有找到" in r["answer"] and p.parts == []
    finally:
        providers.override("fake", None)
    # 手動模式：回傳提示讓使用者貼到自己的 AI
    ok(client.put("/api/ai/settings", headers=admin, json={"provider": "manual", "cloud_data": list(ALL_DATA)}))
    r = ok(client.post(f"{K}/ask", headers=eng, json={"q": "蝸輪磨耗"}))
    assert r["answer"] == "" and r["manual"]["task"] == "ask" and "蝸輪" in r["manual"]["prompt"] and r["sources"]
    assert client.post(f"{K}/ask", headers=eng, json={"q": " "}).status_code == 422
    assert "knowledge_ask" in str(ok(client.get("/api/audit", headers=admin, params={"action": "knowledge_ask"})))

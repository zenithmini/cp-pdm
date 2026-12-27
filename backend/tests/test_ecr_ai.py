"""P90：設計變更影響 AI 分析（影響摘要、變更檢查清單、過去類似變更與問題、建議補加文件）。"""

import io

from openpyxl import load_workbook
from sqlalchemy import select

from app.services.ai.policy import CLASSES as ALL_DATA
from app.db import SessionLocal
from app.models import ControlPlan, ControlPlanRow, Document, EcrAiReview, FieldReport, Machine, QualityIssue, User
from app.services.ai import ecr_ai, providers
from app.services.ai.providers import AiResult
from tests.p3_helpers import upload
from tests.test_impact import reviewers, setup_tree

E = "/api/changes/ecr"


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json() if r.content else None


class P:
    def __init__(self, data):
        self.data, self.calls = data, []
        self.model = "fake-ecr"

    def complete(self, system, parts, schema=None, cite=False, max_tokens=8000):
        self.calls.append({"system": system, "parts": parts, "schema": schema})
        return AiResult(data=self.data, provider="fake", model="fake-ecr", input_tokens=10, output_tokens=5)


def seed(client, admin, eng):
    part3d, part2d, asm, top = setup_tree(client, admin)
    old = ok(client.post(E, headers=eng, json={"title": "蓋板改孔位（舊案）", "reason": "干涉", "document_ids": [part3d["id"]]}), 201)
    with SessionLocal() as db:
        u = db.scalar(select(User.id).where(User.username == "admin"))
        m = Machine(serial="M-2027-009", model_document_id=top["id"], status="shipped")
        db.add(m)
        db.flush()
        db.add(QualityIssue(number="QI-OPEN", title="蓋板變形", document_id=part3d["id"], status="analysis", root_cause="板厚不足",
                            created_by_id=u))
        db.add(QualityIssue(number="QI-M", title="整機異音", machine_id=m.id, status="closed", created_by_id=u))
        d = db.get(Document, part3d["id"])
        db.add(FieldReport(number="FR-9", document_id=d.id, version_id=d.versions[-1].id, track_token="t-ecr-ai", category="other",
                           description="鎖附孔滑牙", reporter_name="現場", status="open"))
        cp = ControlPlan(number="CP-0001", document_id=d.id, status="released", title="蓋板", created_by_id=u)
        db.add(cp)
        db.flush()
        db.add(ControlPlanRow(plan_id=cp.id, seq=1, characteristic="板厚 12±0.05", special="CC"))
        db.commit()
    return part3d, part2d, asm, top, old


def test_parts_clean_apply_checklist(client, admin, make_user):
    eng = make_user("eng")
    other = make_user("eng2")
    viewer = make_user("view", role="viewer")
    part3d, part2d, asm, top, old = seed(client, admin, eng)
    e = ok(client.post(E, headers=eng, json={"title": "蓋板加厚 12→15", "reason": "現場變形", "description": "板厚加厚並改材質 S45C",
                                              "document_ids": [part3d["id"]]}), 201)
    url = f"{E}/{e['id']}/ai-review"
    empty = ok(client.post(E, headers=eng, json={"title": "空的"}), 201)

    # AI 未開啟 409；檢視者 403；沒有文件 422
    assert client.post(url, headers=eng).status_code == 409
    ok(client.put("/api/ai/settings", headers=admin, json={"provider": "fake"}))
    assert client.post(url, headers=viewer).status_code == 403
    r = client.post(f"{E}/{empty['id']}/ai-review", headers=eng)
    assert r.status_code == 422 and "受影響文件" in r.text

    p = P({"level": "extreme", "summary": "蓋板加厚影響組立與整機。",
           "areas": [{"area": "drawing", "text": "2D 圖要一起改", "refs": [1, 99]}, {"area": "space", "text": "x"}, {"area": "bom", "text": ""}],
           "checks": [{"text": "重新確認組立干涉", "phase": "review", "refs": [1]}, {"text": "重新確認組立干涉", "phase": "execute"},
                      {"text": "更新管制計畫 CC 板厚", "phase": "later", "refs": ["2"]}, {"text": "通知已出貨機台客戶", "phase": "after"}]
           + [{"text": f"項目 {i}"} for i in range(20)],
           "history": [{"ref": 1, "note": "上次同一零件變形"}, {"ref": 1, "note": "重複"}, {"ref": 77, "note": "不存在"}],
           "add_docs": [{"doc": "d1", "reason": "同圖號 2D"}, {"doc": "D99", "reason": "編造"}, {"doc": "D2", "reason": "上層組立"}]})
    providers.override("fake", p)
    try:
        res = ok(client.post(url, headers=eng))
    finally:
        providers.override("fake", None)
    d = res["review"]
    text = "\n".join(x["text"] for x in p.calls[0]["parts"])
    for s in ("蓋板加厚 12→15", "S45C", "RSH320AB0100", "上層組立 2 個", "頂層 1 個", "CP-0001", "板厚 12±0.05", "機台 1 台（已出貨 1 台）",
              "D1 RSH320AB0100", "QI-OPEN", "FR-9", "蓋板改孔位", "QI-M"):
        assert s in text, s
    nums = [s["number"] for s in d["sources"]]
    assert nums[0] == old["number"]  # 未結案優先，同狀態 ECR 排前面
    assert nums.index("QI-OPEN") < nums.index("QI-M") and e["number"] not in nums and old["number"] in nums
    assert [c["id"] for c in d["candidates"]][:1] == [part2d["id"]] and {c["id"] for c in d["candidates"]} >= {asm["id"], top["id"]}
    data = d["data"]
    assert data["level"] == "medium" and len(data["areas"]) == 1 and data["areas"][0]["refs"] == [1]
    assert len(data["checks"]) == 15 and data["checks"][1] == {"text": "更新管制計畫 CC 板厚", "phase": "review", "refs": [2]}
    assert data["history"] == [{"ref": 1, "note": "上次同一零件變形"}]
    assert [x["doc"] for x in data["add_docs"]] == ["D1", "D2"]

    # 套用：只寫勾選項目；其他工程師不能補加文件
    rid = d["id"]
    r = client.post(f"{E}/reviews/{rid}/apply", headers=other, json={"add_docs": [0]})
    assert r.status_code == 403
    assert client.post(f"{E}/reviews/{rid}/apply", headers=eng, json={"checks": [99]}).status_code == 422
    out = ok(client.post(f"{E}/reviews/{rid}/apply", headers=eng, json={
        "summary": "改過的摘要", "areas": [0], "history": [0], "checks": [{"i": 0}, {"i": 2, "text": "通知客戶（已出貨 1 台）"}], "add_docs": [0]}))
    assert out["review"]["status"] == "applied" and out["review"]["applied"]["add_docs"] == ["RSH320AB0100"]
    s = out["summary"]
    assert s["text"] == "改過的摘要" and s["level"] == "medium" and s["areas"][0]["refs"][0]["number"] == old["number"]
    assert s["history"][0]["note"] == "上次同一零件變形"
    items = out["checklist"]["items"]
    assert [x["text"] for x in items] == ["重新確認組立干涉", "通知客戶（已出貨 1 台）"] and items[1]["phase"] == "after"
    assert items[0]["source"] == "ai" and items[0]["refs"][0]["number"] == old["number"] and out["checklist"]["done"] == 0
    assert {x["id"] for x in ok(client.get(f"{E}/{e['id']}", headers=eng))["documents"]} == {part3d["id"], part2d["id"]}
    assert client.post(f"{E}/reviews/{rid}/apply", headers=eng, json={}).status_code == 409

    # 再跑一次：舊草稿被取代；不採用；送審後不能補加文件
    providers.override("fake", p)
    try:
        d2 = ok(client.post(url, headers=eng))["review"]
        d3 = ok(client.post(url, headers=eng))["review"]
    finally:
        providers.override("fake", None)
    assert part2d["id"] not in [c["id"] for c in d3["candidates"]]
    with SessionLocal() as db:
        assert db.get(EcrAiReview, d2["id"]).status == "dismissed"
    reviewers(client, admin, "eng2")
    rv = ok(client.post(f"{E}/{e['id']}/submit", headers=eng), 201)
    r = client.post(f"{E}/reviews/{d3['id']}/apply", headers=eng, json={"add_docs": [0]})
    assert r.status_code == 409 and "送審" in r.text
    ok(client.post(f"{E}/reviews/{d3['id']}/apply", headers=eng, json={"checks": [{"i": 0}, {"i": 2}]}))
    cur = ok(client.get(url, headers=viewer))
    assert cur["draft"] is None
    assert [x["text"] for x in cur["checklist"]["items"]] == ["重新確認組立干涉", "通知客戶（已出貨 1 台）", "通知已出貨機台客戶"]
    d4 = None
    providers.override("fake", p)
    try:
        d4 = ok(client.post(url, headers=eng))["review"]
    finally:
        providers.override("fake", None)
    assert ok(client.post(f"{E}/reviews/{d4['id']}/dismiss", headers=eng))["status"] == "dismissed"

    # 檢查清單：審核中也能勾選完成、手動維護；檢視者不能改
    items = cur["checklist"]["items"]
    assert client.post(f"{E}/{e['id']}/checklist/{items[0]['id']}/done", headers=viewer, json={"done": True}).status_code == 403
    c = ok(client.post(f"{E}/{e['id']}/checklist/{items[0]['id']}/done", headers=other, json={"done": True, "note": "已用 3D 檢查"}))
    assert c["done"] == 1 and c["items"][0]["done_by"] and c["items"][0]["note"] == "已用 3D 檢查"
    assert client.post(f"{E}/{e['id']}/checklist/nope/done", headers=eng, json={"done": True}).status_code == 404
    new = [{"id": items[2]["id"], "text": "通知已出貨機台客戶", "phase": "execute"}, {"text": "庫存品處置"}, {"text": "庫存品處置"},
           {"id": items[0]["id"], "text": "重新確認組立干涉"}]
    c = ok(client.put(f"{E}/{e['id']}/checklist", headers=eng, json={"items": new}))
    assert [x["text"] for x in c["items"]] == ["通知已出貨機台客戶", "庫存品處置", "重新確認組立干涉"]
    assert c["items"][0]["phase"] == "execute" and c["items"][0]["source"] == "ai" and c["items"][1]["source"] == "manual"
    assert c["items"][2]["done"] and c["open_execute"] == 1
    assert client.put(f"{E}/{e['id']}/checklist", headers=eng, json={"items": [{"text": f"{i}"} for i in range(41)]}).status_code == 422
    wb = load_workbook(io.BytesIO(client.get(f"{E}/{e['id']}/checklist.xlsx", headers=viewer).content))
    rows = [r for r in wb.active.iter_rows(values_only=True)]
    assert "影響程度：中" in rows[1][0] and any(r[2] == "重新確認組立干涉" and r[5] == "✔" for r in rows)

    # 核准後開 ECN：ECN 看得到來源 ECR 的檢查清單；ECR 也帶出摘要與清單
    ok(client.post(f"/api/reviews/{rv['id']}/decide", headers=other, json={"decision": "approve", "comment": ""}))
    ecr = ok(client.get(f"{E}/{e['id']}", headers=viewer))
    assert ecr["ai_summary"]["level"] == "medium" and ecr["checklist"]["total"] == 3 and ecr["checklist"]["done"] == 1
    n = ok(client.post("/api/changes/ecn", headers=eng, json={"ecr_id": e["id"]}), 201)
    n = ok(client.get(f"/api/changes/ecn/{n['id']}", headers=viewer))
    assert n["ecr_checklist"]["open_execute"] == 1 and n["ecr_checklist"]["items"][0]["text"] == "通知已出貨機台客戶"
    c = ok(client.post(f"{E}/{e['id']}/checklist/{items[2]['id']}/done", headers=eng, json={"done": True}))
    assert c["open_execute"] == 0

    acts = str(ok(client.get("/api/audit", headers=admin, params={"entity_type": "ecr"})))
    for a in ("ecr_ai_review", "ecr_ai_apply", "ecr_ai_dismiss", "ecr_checklist", "ecr_checklist_done"):
        assert a in acts


def test_manual_mode_and_no_history(client, admin, make_user):
    eng = make_user("eng")
    pid = upload(client, eng, "RSH900AB0100", "新零件", doc_type="drawing_2d")["id"]
    e = ok(client.post(E, headers=eng, json={"title": "新零件改公差", "document_ids": [pid]}), 201)
    ok(client.put("/api/ai/settings", headers=admin, json={"provider": "fake"}))
    p = P({})
    providers.override("fake", p)
    try:
        d = ok(client.post(f"{E}/{e['id']}/ai-review", headers=eng))["review"]
    finally:
        providers.override("fake", None)
    text = "\n".join(x["text"] for x in p.calls[0]["parts"])
    assert "沒有相關的過去記錄" in text and "候選文件：無" in text
    assert d["sources"] == [] and d["data"] == {"level": "medium", "summary": "", "areas": [], "checks": [], "history": [], "add_docs": []}

    ok(client.put("/api/ai/settings", headers=admin, json={"provider": "manual", "cloud_data": list(ALL_DATA)}))
    r = ok(client.post(f"{E}/{e['id']}/ai-review", headers=eng))
    assert r["review"] is None and r["manual"]["task"] == "ecr_review" and r["manual"]["target"] == {"type": "ecr", "id": e["id"]}
    body = {"task": "ecr_review", "target_type": "ecr", "target_id": e["id"],
            "data": {"level": "high", "summary": "手動", "checks": [{"text": "重算", "phase": "execute", "refs": [3]}], "add_docs": [{"doc": "D1"}]}}
    m = ok(client.post("/api/ai/manual-result", headers=eng, json=body))["review"]
    assert m["provider"] == "manual" and m["data"]["level"] == "high" and m["data"]["checks"] == [{"text": "重算", "phase": "execute", "refs": []}]
    assert m["data"]["add_docs"] == []
    assert client.post("/api/ai/manual-result", headers=eng, json={**body, "task": "cam_review"}).status_code == 422


def test_clean_limits():
    cands = [{"d": f"D{i}", "id": i} for i in range(1, 13)]
    d = ecr_ai.clean({"level": "low", "areas": [{"area": "calc", "text": "x" * 900, "refs": [True, 1.5, 2]}] * 10,
                      "history": [{"ref": i, "note": "n"} for i in range(1, 12)],
                      "add_docs": [{"doc": f"D{i}"} for i in range(1, 13)]}, 20, cands)
    assert d["level"] == "low" and len(d["areas"]) == 8 and len(d["areas"][0]["text"]) == 500 and d["areas"][0]["refs"] == [2]
    assert len(d["history"]) == 8 and len(d["add_docs"]) == 10
    assert ecr_ai.clean("壞掉", 3, [])["areas"] == []


def test_migration_downgrade():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0071")
    assert "ecr_ai_reviews" not in inspect(engine).get_table_names()
    assert "checklist" not in {c["name"] for c in inspect(engine).get_columns("change_requests")}
    command.upgrade(cfg, "head")
    assert "ecr_ai_reviews" in inspect(engine).get_table_names()

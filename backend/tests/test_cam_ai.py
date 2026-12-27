"""P88：凸輪案例 AI 經驗彙整、設計檢查重點、新設計檢查清單。"""

import io

from openpyxl import load_workbook
from sqlalchemy import select

from app.services.ai.policy import CLASSES as ALL_DATA
from app.db import SessionLocal, engine
from app.models import CamCaseReview, Document, FieldReport, Machine, QualityIssue, User
from app.services.ai import providers
from app.services.ai.providers import AiError, AiResult
from tests.p3_helpers import upload

C = "/api/cam-cases"


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json() if r.content else None


def case(client, headers, **body):
    return ok(client.post(C, headers=headers, json={"title": "案例", **body}), 201)


class P:
    def __init__(self, data=None, error=None):
        self.data, self.error, self.calls = data, error, []
        self.model = "fake-cam"

    def complete(self, system, parts, schema=None, cite=False, max_tokens=8000):
        self.calls.append({"system": system, "parts": parts, "schema": schema})
        if self.error:
            raise AiError(502, self.error)
        return AiResult(data=self.data, provider="fake", model="fake-cam", input_tokens=10, output_tokens=5)


def seed(client, eng, n_quality=2):
    model = upload(client, eng, "RT320AB0000", "RT-320 轉台", doc_type="model_3d")
    cam_doc = upload(client, eng, "RT320CM0100", "滾齒凸輪", doc_type="drawing_2d")
    with SessionLocal() as db:
        u = db.scalar(select(User.id).where(User.username == "admin"))
        m = Machine(serial="M-2027-001", model_document_id=model["id"], status="shipped")
        db.add(m)
        db.flush()
        db.add(QualityIssue(number="QI-CLOSED", title="客戶端異音", machine_id=m.id, status="closed", root_cause="滾子間隙過大",
                            created_by_id=u))
        for i in range(n_quality - 1):
            db.add(QualityIssue(number=f"QI-{i:02d}", title="凸輪面剝離", document_id=cam_doc["id"], status="analysis",
                                root_cause="表面硬度不足 HRC52", corrective="改滲碳淬火 HRC60", created_by_id=u))
        cam = db.get(Document, cam_doc["id"])
        db.add(FieldReport(number="FR-1", document_id=cam.id, version_id=cam.versions[-1].id, track_token="t-fr-ai", category="other",
                           description="分度偏差 8 秒", reporter_name="現場", status="open"))
        db.commit()
    return model, cam_doc


def set_ai(client, admin, provider):
    ok(client.put("/api/ai/settings", headers=admin, json={"provider": provider, "cloud_data": list(ALL_DATA)}))


def test_review_parts_clean_apply_and_dismiss(client, admin, make_user):
    eng = make_user("eng")
    viewer = make_user("view", role="viewer")
    model, cam_doc = seed(client, eng)
    c = case(client, eng, title="RT-320 C 軸", center=150, turret_r=80, z=24, acc_design=6, acc_measured=7.5, model_document_id=model["id"],
             links=[{"kind": "document", "ref_id": cam_doc["id"], "role": "cam"}])
    empty = case(client, eng, title="沒有記錄", center=150, turret_r=80, z=24)
    url = f"{C}/{c['id']}/ai-review"

    # AI 未開啟：409；檢視者：403；沒有記錄：422
    assert client.post(url, headers=eng).status_code == 409
    set_ai(client, admin, "fake")
    assert client.post(url, headers=viewer).status_code == 403
    r = client.post(f"{C}/{empty['id']}/ai-review", headers=eng)
    assert r.status_code == 422 and "沒有可彙整" in r.text

    p = P({"summary": "凸輪面剝離後改滲碳。" * 5, "verdict": "bad", "verdict_reason": "有未結案 8D",
           "key_issues": [{"issue": "凸輪面剝離", "cause": "硬度不足", "countermeasure": "改滲碳", "refs": [1, 9, "x", True]},
                          {"issue": "", "cause": "", "countermeasure": "", "refs": []}],
           "checks": [{"text": "凸輪表面硬度 HRC58 以上", "refs": [1, 2, 0]}, {"text": "  ", "refs": [1]},
                      {"text": "凸輪表面硬度 HRC58 以上", "refs": [3]}, {"text": "預壓依中心距實測調整", "refs": [3]}]})
    providers.override("fake", p)
    try:
        d = ok(client.post(url, headers=eng))["review"]
    finally:
        providers.override("fake", None)
    parts = p.calls[0]["parts"]
    assert parts[0]["kind"] == "text" and "中心距 C：150 mm" in parts[0]["text"] and "超過設計值" in parts[0]["text"]
    srcs = [x for x in parts if x["kind"] == "source"]
    # 未結案優先：QI-00（analysis）、FR-1（open），已結案 QI-CLOSED 最後
    assert [s["number"] for s in d["sources"]] == ["QI-00", "FR-1", "QI-CLOSED"] and len(srcs) == 3
    assert "改滲碳淬火" in srcs[0]["text"] and srcs[0]["title"].startswith("[1] 品質異常")
    data = d["data"]
    assert data["verdict"] == "unknown" and len(data["key_issues"]) == 1 and data["key_issues"][0]["refs"] == [1]
    assert [x["text"] for x in data["checks"]] == ["凸輪表面硬度 HRC58 以上", "預壓依中心距實測調整"]
    assert data["checks"][0]["refs"] == [1, 2] and d["status"] == "draft" and d["model"] == "fake-cam"

    # 新的彙整讓舊草稿失效
    p2 = P({"summary": "第二次", "verdict": "issue", "verdict_reason": "", "key_issues": [],
            "checks": [{"text": "凸輪表面硬度 HRC58 以上", "refs": [1]}, {"text": "滾子間隙檢查", "refs": [3]}, {"text": "第三條", "refs": []}]})
    providers.override("fake", p2)
    try:
        d2 = ok(client.post(url, headers=eng))["review"]
    finally:
        providers.override("fake", None)
    cur = ok(client.get(url, headers=viewer))
    assert cur["draft"]["id"] == d2["id"] and cur["history"][0]["id"] == d["id"] and cur["history"][0]["status"] == "dismissed"

    # 套用：只寫勾選項目，摘要可修改，checks 不重複
    assert client.post(f"{C}/reviews/{d2['id']}/apply", headers=viewer, json={"summary": True}).status_code == 403
    assert client.post(f"{C}/reviews/{d2['id']}/apply", headers=eng, json={"checks": [{"i": 9}]}).status_code == 422
    ok(client.put(f"{C}/{c['id']}", headers=eng, json={"checks": [{"text": "凸輪表面硬度 HRC58 以上"}]}))
    a = ok(client.post(f"{C}/reviews/{d2['id']}/apply", headers=eng,
                       json={"summary": "人工修改的摘要", "verdict": True, "checks": [{"i": 0}, {"i": 1, "text": "滾子間隙 0.01 mm 以下"}]}))
    cc = a["case"]
    assert cc["summary"] == "人工修改的摘要" and cc["verdict"] == "issue" and a["review"]["status"] == "applied"
    assert [x["text"] for x in cc["checks"]] == ["凸輪表面硬度 HRC58 以上", "滾子間隙 0.01 mm 以下"]
    assert cc["checks"][0]["source"] == "manual" and cc["checks"][1]["source"] == "ai"
    assert cc["checks"][1]["refs"][0]["number"] == "QI-CLOSED" and a["review"]["applied"]["checks"] == 1
    assert client.post(f"{C}/reviews/{d2['id']}/apply", headers=eng, json={}).status_code == 409

    # 不採用
    providers.override("fake", p2)
    try:
        d3 = ok(client.post(url, headers=eng))["review"]
    finally:
        providers.override("fake", None)
    assert ok(client.post(f"{C}/reviews/{d3['id']}/dismiss", headers=eng))["status"] == "dismissed"
    assert ok(client.get(url, headers=eng))["draft"] is None
    assert ok(client.get(f"{C}/{c['id']}", headers=eng))["summary"] == "人工修改的摘要"
    acts = str(ok(client.get("/api/audit", headers=admin, params={"entity_type": "cam_case"})))
    assert "cam_case_ai_review" in acts and "cam_case_ai_apply" in acts and "cam_case_ai_dismiss" in acts

    # 案例 PUT 的 checks：上限、字數、保留 id
    keep = ok(client.get(f"{C}/{c['id']}", headers=eng))["checks"]
    assert client.put(f"{C}/{c['id']}", headers=eng, json={"checks": [{"text": f"項目 {i}"} for i in range(31)]}).status_code == 422
    assert client.put(f"{C}/{c['id']}", headers=eng, json={"checks": [{"text": "長" * 301}]}).status_code == 422
    assert client.put(f"{C}/{c['id']}", headers=viewer, json={"checks": []}).status_code == 403
    after = ok(client.put(f"{C}/{c['id']}", headers=eng, json={"checks": [{**keep[1], "text": "改過的文字"}, {"text": "新增"}]}))["checks"]
    assert after[0]["id"] == keep[1]["id"] and after[0]["source"] == "ai" and after[0]["refs"] and after[1]["source"] == "manual"


def test_sources_cap_and_manual_mode(client, admin, make_user):
    eng = make_user("eng")
    model, cam_doc = seed(client, eng, n_quality=35)
    c = case(client, eng, title="RT-320", center=150, turret_r=80, z=24, model_document_id=model["id"],
             links=[{"kind": "document", "ref_id": cam_doc["id"], "role": "cam"}])
    set_ai(client, admin, "fake")
    p = P({})
    providers.override("fake", p)
    try:
        d = ok(client.post(f"{C}/{c['id']}/ai-review", headers=eng))["review"]
    finally:
        providers.override("fake", None)
    assert len(d["sources"]) == 30 and "QI-CLOSED" not in [s["number"] for s in d["sources"]]
    assert d["data"] == {"summary": "", "verdict": "unknown", "verdict_reason": "", "key_issues": [], "checks": []}

    # 手動模式：回傳提示，不寫入草稿；貼回後存成草稿（同樣經過 clean）
    set_ai(client, admin, "manual")
    with SessionLocal() as db:
        before = len(db.scalars(select(CamCaseReview)).all())
    r = ok(client.post(f"{C}/{c['id']}/ai-review", headers=eng))
    assert r["review"] is None and r["manual"]["task"] == "cam_review" and r["manual"]["expects_json"]
    assert r["manual"]["target"] == {"type": "cam_case", "id": c["id"]} and "滾齒凸輪" in r["manual"]["prompt"]
    with SessionLocal() as db:
        assert len(db.scalars(select(CamCaseReview)).all()) == before
    body = {"task": "cam_review", "target_type": "cam_case", "target_id": c["id"],
            "data": {"summary": "手動貼回", "verdict": "issue", "checks": [{"text": "檢查硬度", "refs": [1, 99]}], "key_issues": "壞掉"}}
    m = ok(client.post("/api/ai/manual-result", headers=eng, json=body))["review"]
    assert m["provider"] == "manual" and m["data"]["verdict"] == "issue" and m["data"]["checks"][0]["refs"] == [1]
    assert m["data"]["key_issues"] == [] and len(m["sources"]) == 30
    assert client.post("/api/ai/manual-result", headers=eng, json={**body, "task": "extract"}).status_code == 422


def test_checklist_merge_ai_and_excel(client, admin, make_user):
    eng = make_user("eng")
    model, cam_doc = seed(client, eng)
    a = case(client, eng, title="A 良好", center=150, turret_r=80, z=24, verdict="good")
    b = case(client, eng, title="B 有問題", center=151, turret_r=80, z=24, verdict="issue", model_document_id=model["id"],
             links=[{"kind": "document", "ref_id": cam_doc["id"], "role": "cam"}])
    ok(client.put(f"{C}/{a['id']}", headers=eng, json={"checks": [{"text": "潤滑油路確認"}, {"text": "凸輪硬度 HRC58 以上"}]}))
    ok(client.put(f"{C}/{b['id']}", headers=eng, json={"checks": [{"text": "凸輪硬度  HRC58 以上"}, {"text": "預壓調整量記錄"}]}))
    assert client.post(f"{C}/checklist", headers=eng, json={"ids": []}).status_code == 422
    assert client.post(f"{C}/checklist", headers=eng, json={"ids": list(range(1, 10))}).status_code == 422
    assert client.post(f"{C}/checklist", headers=eng, json={"ids": [a["id"], 9999]}).status_code == 404
    r = ok(client.post(f"{C}/checklist", headers=eng, json={"ids": [a["id"], b["id"]]}))
    texts = [x["text"] for x in r["items"]]
    # 兩案共有（含 issue 案）最前，其次 issue 案獨有，最後良好案獨有
    assert texts == ["凸輪硬度 HRC58 以上", "預壓調整量記錄", "潤滑油路確認"]
    assert [k["number"] for k in r["items"][0]["cases"]] == [a["number"], b["number"]] and r["merged"] is None
    assert {o["number"] for o in r["open_issues"]} == {"QI-00", "FR-1"} and all(o["case"] == b["number"] for o in r["open_issues"])

    # AI 整併
    set_ai(client, admin, "fake")
    p = P({"items": [{"text": "凸輪硬度與潤滑", "refs": [1, 3, 7]}, {"text": "", "refs": []}, {"text": "預壓調整量記錄", "refs": [2]}]})
    providers.override("fake", p)
    try:
        r = ok(client.post(f"{C}/checklist", headers=eng, json={"ids": [a["id"], b["id"]], "ai": True}))
        assert r["merged"] == [{"text": "凸輪硬度與潤滑", "refs": [1, 3]}, {"text": "預壓調整量記錄", "refs": [2]}]
        assert len([x for x in p.calls[0]["parts"] if x["kind"] == "source"]) == 3
        providers.override("fake", P(error="連線逾時"))
        r = ok(client.post(f"{C}/checklist", headers=eng, json={"ids": [a["id"], b["id"]], "ai": True}))
        assert r["merged"] is None and "AI 整併失敗" in r["note"] and len(r["items"]) == 3
    finally:
        providers.override("fake", None)

    x = client.get(f"{C}/checklist.xlsx", headers=eng, params={"ids": f"{a['id']},{b['id']}"})
    assert x.status_code == 200
    wb = load_workbook(io.BytesIO(x.content))
    assert wb.sheetnames == ["設計檢查重點", "未結案問題"]
    assert wb["設計檢查重點"]["B2"].value == "凸輪硬度 HRC58 以上" and wb["未結案問題"].max_row == 3


def test_ai_feature_setting_and_migration(client, admin):
    s = ok(client.get("/api/ai/settings", headers=admin))
    assert s["features"]["cam"] == "凸輪案例經驗彙整" and s["config"]["features"]["cam"] == ""
    ok(client.put("/api/ai/settings", headers=admin, json={"provider": "fake", "features": {"cam": "manual"}, "cloud_data": list(ALL_DATA)}))
    assert ok(client.get("/api/ai/settings", headers=admin))["config"]["features"]["cam"] == "manual"

    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0069")
    insp = inspect(engine)
    assert "cam_case_reviews" not in insp.get_table_names() and "checks" not in {c["name"] for c in insp.get_columns("cam_cases")}
    command.upgrade(cfg, "head")
    insp = inspect(engine)
    assert "cam_case_reviews" in insp.get_table_names() and "checks" in {c["name"] for c in insp.get_columns("cam_cases")}

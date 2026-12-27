"""P91：設計審查 AI 助理（會前審查重點、會後決議與待辦、閘門過關檢查）。"""

import io
from datetime import date, timedelta

from openpyxl import load_workbook
from sqlalchemy import select

from app.services.ai.policy import CLASSES as ALL_DATA
from app.db import SessionLocal
from app.models import CalcLink, CalcRun, CalcSheet, DrAiReview, Fmea, FmeaRow, QualityIssue, Requirement, User
from app.services.ai import dr_ai, providers
from app.services.ai.providers import AiResult
from tests.p3_helpers import upload, user_id


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json() if r.content else None


class P:
    def __init__(self, data):
        self.data, self.calls = data, []
        self.model = "fake-dr"

    def complete(self, system, parts, schema=None, cite=False, max_tokens=8000):
        self.calls.append({"system": system, "parts": parts, "schema": schema})
        return AiResult(data=self.data, provider="fake", model="fake-dr", input_tokens=10, output_tokens=5)


def ai(client, p, method, url, headers):
    providers.override("fake", p)
    try:
        return ok(getattr(client, method)(url, headers=headers))
    finally:
        providers.override("fake", None)


def text_of(p):
    return "\n".join(x["text"] for x in p.calls[-1]["parts"])


def seed(client, admin, make_user):
    eng, lead, co = make_user("eng"), make_user("lead"), make_user("co")
    viewer = make_user("view", role="viewer")
    ids = {u: user_id(client, admin, u) for u in ("eng", "lead", "co")}
    p = ok(client.post("/api/projects", headers=admin, json={"code": "RT-320", "name": "RT320 四軸轉台"}), 201)
    cam = upload(client, eng, "RT320CM0100", "滾齒凸輪", "drawing_2d", project_id=p["id"])
    base = upload(client, eng, "RT320AB0200", "轉塔座", "model_3d", project_id=p["id"])
    sheet = upload(client, eng, "RT320CA0001", "凸輪強度計算書", "calculation", project_id=p["id"])
    with SessionLocal() as db:
        uid = db.scalar(select(User.id).where(User.username == "admin"))
        db.add(Requirement(number="REQ-0001", project_id=p["id"], code="R-01", title="分度精度", priority="must", criterion="le", upper=15,
                           unit="秒", status="approved", created_by_id=uid))
        db.add(CalcRun(number="MC-0101", tool="bolt", title="凸輪鎖附螺栓", ok=False, document_id=cam["id"], created_by_id=uid,
                       checks=[{"name": "安全係數", "ok": False}, {"name": "預壓", "ok": True}]))
        db.add(CalcSheet(document_id=sheet["id"], kind="strength", summary="凸輪面接觸應力 1150 MPa"))
        db.add(CalcLink(calc_document_id=sheet["id"], target_document_id=cam["id"], created_by_id=uid))
        f = Fmea(number="FM-0001", document_id=cam["id"], title="凸輪 DFMEA", created_by_id=uid)
        db.add(f)
        db.flush()
        db.add(FmeaRow(fmea_id=f.id, item="凸輪面", failure_mode="剝離", severity=9, occurrence=4, detection=5, ap="H", action="改滲碳"))
        db.add(QualityIssue(number="QI-0301", title="凸輪面剝離", document_id=cam["id"], status="analysis", created_by_id=uid))
        db.commit()
    body = {"title": "RT320 DR2 細部設計審查", "stage": "dr2", "project_id": p["id"], "attendee_ids": [ids["lead"], ids["co"]],
            "document_ids": [cam["id"], base["id"]]}
    r = ok(client.post("/api/design-reviews", headers=eng, json=body), 201)
    return eng, lead, co, viewer, ids, p, cam, base, r


def test_prep_and_minutes(client, admin, make_user):
    eng, lead, co, viewer, ids, p, cam, base, r = seed(client, admin, make_user)
    rid = r["id"]
    url = f"/api/design-reviews/{rid}/ai"
    assert client.post(f"{url}/prep", headers=eng).status_code == 409  # AI 未開啟
    ok(client.put("/api/ai/settings", headers=admin, json={"provider": "fake"}))
    assert client.post(f"{url}/prep", headers=viewer).status_code == 403
    assert client.post(f"{url}/nope", headers=eng).status_code == 422
    empty = ok(client.post("/api/design-reviews", headers=eng, json={"title": "空的", "stage": "dr0"}), 201)
    r2 = client.post(f"/api/design-reviews/{empty['id']}/ai/prep", headers=eng)
    assert r2.status_code == 422 and "審查文件" in r2.text

    # 會前審查重點
    pp = P({"summary": "凸輪強度與精度是重點。",
            "focus": [{"topic": "strength", "text": "凸輪面接觸應力", "refs": [1, 99]}, {"topic": "nope", "text": "其他事"},
                      {"topic": "cost", "text": ""}],
            "questions": [{"text": "螺栓安全係數為何不足？", "refs": [2]}, {"text": "螺栓安全係數為何不足？"},
                          {"text": "滲碳深度多少？", "refs": []}]})
    d = ai(client, pp, "post", f"{url}/prep", eng)["review"]
    t = text_of(pp)
    for s in ("DR2 細部設計審查", "RT320CM0100", "R-01 分度精度", "上限 15 秒", "MC-0101", "不通過（安全係數）", "FM-0001 AP=H", "QI-0301",
              "凸輪面接觸應力 1150"):
        assert s in t, s
    nums = [s["number"] for s in d["sources"]]
    assert nums[0] == "QI-0301" and "MC-0101" in nums and "RT320CA0001" in nums
    assert d["data"]["focus"][0] == {"topic": "strength", "text": "凸輪面接觸應力", "refs": [1]} and d["data"]["focus"][1]["topic"] == "other"
    assert len(d["data"]["focus"]) == 2 and [q["text"] for q in d["data"]["questions"]] == ["螺栓安全係數為何不足？", "滲碳深度多少？"]
    assert client.post(f"/api/dr-ai/{d['id']}/apply", headers=co, json={"focus": [0]}).status_code == 403  # 不是主持人
    assert client.post(f"/api/dr-ai/{d['id']}/apply", headers=eng, json={"focus": [5]}).status_code == 422
    take = {"summary": "修改過", "focus": [{"i": 0}], "questions": [{"i": 1, "text": "滲碳深度？"}]}
    out = ok(client.post(f"/api/dr-ai/{d['id']}/apply", headers=eng, json=take))
    assert out["applied"] == {"summary": True, "focus": 1, "questions": 1}
    prep = ok(client.get(f"/api/design-reviews/{rid}", headers=viewer))["ai_prep"]
    assert prep["text"] == "修改過" and prep["focus"][0]["refs"][0]["number"] == "QI-0301" and prep["questions"] == [
        {"text": "滲碳深度？", "refs": [], "asked": False}]
    assert ok(client.put(f"/api/design-reviews/{rid}/ai-prep/questions/0", headers=co, json={"asked": True}))["questions"][0]["asked"]
    assert client.put(f"/api/design-reviews/{rid}/ai-prep/questions/5", headers=eng, json={"asked": True}).status_code == 404
    wb = load_workbook(io.BytesIO(client.get(f"/api/design-reviews/{rid}/export.xlsx", headers=viewer).content))
    rows = list(wb["審查重點"].iter_rows(values_only=True))
    assert ("提問", "", "滲碳深度？", "", "✔") in [tuple(x or "" for x in r) for r in rows]

    # 會後決議與待辦：沒有紀錄 422
    r3 = client.post(f"{url}/minutes", headers=eng)
    assert r3.status_code == 422 and "會議紀錄" in r3.text
    ok(client.put(f"/api/design-reviews/{rid}", headers=eng, json={"minutes": "陳課長：螺栓改 M10，下週前重算。林：轉塔座加肋。"}))
    pm = P({"conclusion": "conditional", "decision": "螺栓重算後通過。",
            "actions": [{"title": "螺栓改 M10 重算", "owner": "u2", "due_days": 7, "severity": "important", "doc": "D1"},
                        {"title": "轉塔座加肋", "owner": "U9", "due_days": 999, "severity": "bad", "doc": "D7"}, {"title": ""}]})
    d = ai(client, pm, "post", f"{url}/minutes", eng)["review"]
    t = text_of(pm)
    assert "U2 陳" in t or "U2 " in t
    assert "D1 RT320CM0100" in t and "螺栓改 M10" in t and "滲碳深度？（已提問）" in t
    acts = d["data"]["actions"]
    assert acts[0] == {"title": "螺栓改 M10 重算", "detail": "", "owner": "U2", "due_days": 7, "severity": "important", "doc": "D1"}
    assert acts[1]["owner"] == "" and acts[1]["due_days"] == 14 and acts[1]["severity"] == "normal" and acts[1]["doc"] == "" and len(acts) == 2
    assert [u["name"] for u in d["candidates"]["users"]][:1] == [ok(client.get(f"/api/design-reviews/{rid}", headers=eng))["chair"]["display_name"]]
    due = (date.today() + timedelta(days=30)).isoformat()
    out = ok(client.post(f"/api/dr-ai/{d['id']}/apply", headers=eng, json={
        "conclusion": True, "decision": True, "actions": [{"i": 0}, {"i": 1, "owner_id": ids["co"], "due_date": due}]}))
    assert out["applied"]["conclusion"] == "conditional" and len(out["applied"]["actions"]) == 2
    rv = ok(client.get(f"/api/design-reviews/{rid}", headers=eng))
    assert rv["conclusion"] == "conditional" and rv["minutes"].endswith("【決議】\n螺栓重算後通過。")
    a0, a1 = rv["actions"]
    owner_u2 = d["candidates"]["users"][1]["id"]
    assert a0["owner"]["id"] == owner_u2 and a0["severity"] == "important" and a0["document"]["id"] == cam["id"]
    assert a1["owner"]["id"] == ids["co"] and a1["due_date"] == due and a1["document"] is None
    notes = ok(client.get("/api/notifications", headers=co))
    notes = notes["items"] if isinstance(notes, dict) else notes
    assert any("轉塔座加肋" in n["body"] for n in notes)

    # 重跑取代舊草稿、不採用；結案後不能跑
    d1 = ai(client, pm, "post", f"{url}/minutes", eng)["review"]
    d2 = ai(client, pm, "post", f"{url}/minutes", eng)["review"]
    with SessionLocal() as db:
        assert db.get(DrAiReview, d1["id"]).status == "dismissed"
    assert ok(client.get(f"{url}/minutes", headers=viewer))["draft"]["id"] == d2["id"]
    assert ok(client.post(f"/api/dr-ai/{d2['id']}/dismiss", headers=eng))["status"] == "dismissed"
    assert client.post(f"/api/dr-ai/{d2['id']}/apply", headers=eng, json={}).status_code == 409

    # 手動模式
    ok(client.put("/api/ai/settings", headers=admin, json={"provider": "manual", "cloud_data": list(ALL_DATA)}))
    m = ok(client.post(f"{url}/prep", headers=eng))
    assert m["review"] is None and m["manual"]["task"] == "dr_prep" and m["manual"]["target"]["type"] == "dr"
    body = {"task": "dr_prep", "target_type": "dr", "target_id": rid,
            "data": {"summary": "手動", "focus": [{"topic": "cost", "text": "成本", "refs": [77]}]}}
    x = ok(client.post("/api/ai/manual-result", headers=eng, json=body))["review"]
    assert x["provider"] == "manual" and x["data"]["focus"] == [{"topic": "cost", "text": "成本", "refs": []}]
    assert client.post("/api/ai/manual-result", headers=eng, json={**body, "target_type": "gate"}).status_code == 422

    acts = str(ok(client.get("/api/audit", headers=admin, params={"entity_type": "design_review"})))
    for a in ("dr_ai_review", "dr_ai_apply", "dr_ai_dismiss", "dr_ai_asked"):
        assert a in acts


def test_gate_check(client, admin, make_user):
    eng, lead, co, viewer, ids, p, cam, base, r = seed(client, admin, make_user)
    pid = p["id"]
    ok(client.put("/api/ai/settings", headers=admin, json={"provider": "fake"}))
    url = f"/api/projects/{pid}/gates/dr2/ai"
    assert client.post(f"/api/projects/{pid}/gates/zz/ai", headers=eng).status_code == 404
    assert client.post(url, headers=viewer).status_code == 403
    pg = P({"level": "maybe", "summary": "DR2 待辦未結，FMEA 高風險未完成。",
            "gaps": [{"text": "DFMEA AP=H 對策未完成", "refs": [1, 50]}, {"text": ""}],
            "conditions": ["凸輪剝離對策於試作前完成", "凸輪剝離對策於試作前完成", ""]})
    d = ai(client, pg, "post", url, eng)["review"]
    t = text_of(pg)
    assert "閘門：" in t and "自動檢查：" in t and "RT320 DR2 細部設計審查" in t and "QI-0301" in t
    assert d["data"] == {"level": "not_ready", "summary": "DR2 待辦未結，FMEA 高風險未完成。",
                         "gaps": [{"text": "DFMEA AP=H 對策未完成", "refs": [1]}], "conditions": ["凸輪剝離對策於試作前完成"]}
    assert d["target_type"] == "gate" and d["gate_key"] == "dr2"
    take = {"summary": True, "gaps": [0], "conditions": [{"i": 0, "text": "改過的條件"}]}
    out = ok(client.post(f"/api/dr-ai/{d['id']}/apply", headers=eng, json=take))
    assert out["applied"] == {"summary": True, "gaps": 1, "conditions": 1}
    g = ok(client.get(f"/api/projects/{pid}/gates/dr2", headers=viewer))
    assert g["ai_check"]["level"] == "not_ready" and g["ai_check"]["conditions"] == ["改過的條件"] and g["ai_check"]["gaps"][0]["refs"]
    assert ok(client.get(url, headers=viewer))["history"][0]["status"] == "applied"

    ok(client.put("/api/ai/settings", headers=admin, json={"provider": "manual", "cloud_data": list(ALL_DATA)}))
    m = ok(client.post(url, headers=eng))
    assert m["manual"]["task"] == "gate_check" and m["manual"]["target"] == {"type": "gate", "id": pid, "key": "dr2", "kind": "gate"}
    x = ok(client.post("/api/ai/manual-result", headers=eng, json={"task": "gate_check", "target_type": "gate", "target_id": pid,
                                                                    "target_key": "dr2", "data": {"level": "ready"}}))["review"]
    assert x["data"]["level"] == "ready" and x["gate_key"] == "dr2"


def test_clean_and_related():
    d = dr_ai.clean("prep", {"focus": [{"topic": "spec", "text": "x"}] * 12, "questions": [{"text": f"q{i}"} for i in range(20)]}, 3)
    assert len(d["focus"]) == 10 and len(d["questions"]) == 15
    assert dr_ai.clean("minutes", "壞掉", 0, {})["actions"] == []
    g = dr_ai.clean("gate", {"conditions": [f"c{i}" for i in range(10)], "gaps": [{"text": "g"}] * 20}, 0)
    assert len(g["conditions"]) == 8 and len(g["gaps"]) == 12 and g["level"] == "not_ready"


def test_migration_downgrade():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0072")
    assert "dr_ai_reviews" not in inspect(engine).get_table_names()
    assert "ai_prep" not in {c["name"] for c in inspect(engine).get_columns("design_reviews")}
    command.upgrade(cfg, "head")
    assert "ai_check" in {c["name"] for c in inspect(engine).get_columns("project_gates")}

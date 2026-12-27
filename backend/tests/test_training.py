"""P92：新進工程師訓練（學習路徑、小測驗、導師階段簽核、主管結訓、看板、AI 草擬題目）。"""

import io
from datetime import date, timedelta

from openpyxl import load_workbook
from sqlalchemy import select

from app.services.ai.policy import CLASSES as ALL_DATA
from app.db import SessionLocal
from app.models import HelpArticle, Lesson, TrainingEnrollment, User
from app.services import training
from app.services.ai import providers, training_ai
from app.services.ai.providers import AiResult
from tests.p3_helpers import user_id


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json() if r.content else None


def notes(client, h):
    n = ok(client.get("/api/notifications", headers=h))
    return n["items"] if isinstance(n, dict) else n


Q = [{"q": "滾齒凸輪的滾子與凸輪是什麼接觸？", "options": ["線接觸", "面接觸", "沒有接觸", "點接觸"], "answer": 0, "explain": "滾子與凸輪面為線接觸"},
     {"q": "圖面發行後要修改要先提什麼？", "options": ["ECR", "發圖單", "自檢", "請購"], "answer": 0, "explain": ""}]


def seed(client, admin, make_user):
    ok(client.post("/api/help/defaults", headers=admin))
    eng, mentor, boss = make_user("newbie"), make_user("mentor"), make_user("boss")
    other = make_user("other")
    ids = {u: user_id(client, admin, u) for u in ("newbie", "mentor", "boss", "other")}
    with SessionLocal() as db:
        art = db.scalar(select(HelpArticle).where(HelpArticle.slug == "cam-cases"))
        uid = db.scalar(select(User.id).where(User.username == "admin"))
        les = Lesson(number="LL-0001", title="凸輪面剝離", problem="滾子邊緣應力集中", cause="冠狀修整不足", recommendation="滾子加冠狀",
                     created_by_id=uid)
        db.add(les)
        db.commit()
        art_id, art_slug, les_id = art.id, art.slug, les.id
    path = {"name": "凸輪設計新人", "audience": "新進機構工程師", "stages": [
        {"name": "凸輪基礎", "items": [{"type": "help", "ref_id": art_id}, {"type": "lesson", "ref_id": les_id},
                                     {"type": "task", "title": "完成一次分度凸輪計算"}, {"type": "task", "title": "選修", "required": False}],
         "quiz": {"pass_score": 100, "questions": Q}},
        {"name": "設計審查", "items": [{"type": "task", "title": "參加一場 DR"}]},
    ]}
    return eng, mentor, boss, other, ids, path, art_slug


def test_paths_and_permissions(client, admin, make_user):
    eng, mentor, boss, other, ids, path, _ = seed(client, admin, make_user)
    assert client.post("/api/training/paths", headers=boss, json=path).status_code == 403
    assert client.get("/api/training/board", headers=boss).status_code == 403
    assert client.put("/api/training/settings", headers=boss, json={"manager_ids": []}).status_code == 403
    ok(client.put("/api/training/settings", headers=admin, json={"manager_ids": [ids["boss"]], "remind_days": 5, "default_pass_score": 70}))
    bad = [
        {**path, "stages": []},
        {**path, "stages": [{"name": "", "items": [{"type": "task", "title": "x"}]}]},
        {**path, "stages": [{"name": "a", "items": [{"type": "nope"}]}]},
        {**path, "stages": [{"name": "a", "items": [{"type": "help", "ref_id": 99999}]}]},
        {**path, "stages": [{"name": "a", "items": [{"type": "task", "title": ""}]}]},
        {**path, "stages": [{"name": "a", "items": [], "quiz": {"questions": []}}]},
        {**path, "stages": [{"name": "a", "quiz": {"questions": [{**Q[0], "options": ["1", "2", "3"]}]}}]},
        {**path, "stages": [{"name": "a", "quiz": {"questions": [{**Q[0], "answer": 4}]}}]},
        {**path, "stages": [{"name": "a", "quiz": {"pass_score": 30, "questions": Q}}]},
    ]
    for b in bad:
        assert client.post("/api/training/paths", headers=boss, json=b).status_code == 422, b
    p = ok(client.post("/api/training/paths", headers=boss, json=path), 201)
    s0 = p["stages"][0]
    assert [i["key"] for i in s0["items"]] == ["i1", "i2", "i3", "i4"] and s0["items"][1]["title"] == "LL-0001 凸輪面剝離"
    assert p["stages"][1]["quiz"]["pass_score"] == 70 and s0["items"][3]["required"] is False
    assert client.post("/api/training/paths", headers=boss, json=path).status_code == 409
    c = ok(client.post(f"/api/training/paths/{p['id']}/copy", headers=boss), 201)
    assert c["name"] == "凸輪設計新人（複製）" and c["stage_count"] == 2
    t = ok(client.post("/api/training/paths/template", headers=admin), 201)
    assert [s["name"] for s in t["stages"]] == ["認識系統", "圖面與發行", "凸輪與轉台計算", "設計審查與變更"]
    assert any(i["type"] == "task" for i in t["stages"][2]["items"])
    assert {x["name"] for x in ok(client.get("/api/training/paths", headers=boss))} >= {"凸輪設計新人", "機構設計新人"}
    ok(client.delete(f"/api/training/paths/{c['id']}", headers=boss), 204)


def test_enroll_progress_sign_and_final(client, admin, make_user):
    eng, mentor, boss, other, ids, path, art_slug = seed(client, admin, make_user)
    ok(client.put("/api/training/settings", headers=admin, json={"manager_ids": [ids["boss"]]}))
    p = ok(client.post("/api/training/paths", headers=boss, json=path), 201)
    due = (date.today() + timedelta(days=30)).isoformat()
    body = {"user_id": ids["newbie"], "path_id": p["id"], "mentor_id": ids["mentor"], "due_on": due}
    assert client.post("/api/training/enrollments", headers=mentor, json=body).status_code == 403
    assert client.post("/api/training/enrollments", headers=boss, json={**body, "mentor_id": ids["newbie"]}).status_code == 422
    e = ok(client.post("/api/training/enrollments", headers=boss, json=body), 201)
    eid = e["id"]
    assert client.post("/api/training/enrollments", headers=boss, json=body).status_code == 409
    assert any("新人訓練" in n["title"] for n in notes(client, eng)) and any("訓練導師" in n["title"] for n in notes(client, mentor))
    # 改路徑不影響已指派
    ok(client.put(f"/api/training/paths/{p['id']}", headers=boss, json={**path, "stages": [path["stages"][1]]}))
    e = ok(client.get(f"/api/training/enrollments/{eid}", headers=eng))
    assert e["stage_count"] == 2 and e["role"] == {"trainee": True, "mentor": False, "manager": False}
    assert client.get(f"/api/training/enrollments/{eid}", headers=other).status_code == 403
    assert "answer" not in str(e["stages"][0]["quiz"])

    url = f"/api/training/enrollments/{eid}"
    st = e["stages"][0]
    assert [i["state"] for i in st["items"]] == ["todo", "todo", "todo", "todo"] and st["total"] == 4
    # 說明文章讀過就自動完成
    ok(client.get(f"/api/help/{art_slug}", headers=eng))
    e = ok(client.get(url, headers=eng))
    assert e["stages"][0]["items"][0]["state"] == "done" and e["stages"][0]["items"][0]["auto"]
    assert client.post(f"{url}/items/s1/i1", headers=eng, json={"action": "undo"}).status_code == 409
    assert client.post(f"{url}/items/s1/i2", headers=mentor, json={"action": "read"}).status_code == 403
    ok(client.post(f"{url}/items/s1/i2", headers=eng, json={"action": "read"}))
    # 實作任務：提出 → 退回 → 再提出 → 確認
    assert client.post(f"{url}/items/s1/i3", headers=eng, json={"action": "submit"}).status_code == 422
    ok(client.post(f"{url}/items/s1/i3", headers=eng, json={"action": "submit", "note": "MC-0001 分度凸輪"}))
    assert any("提出實作任務" in n["title"] for n in notes(client, mentor))
    assert client.post(f"{url}/items/s1/i3", headers=eng, json={"action": "confirm"}).status_code == 403
    assert client.post(f"{url}/items/s1/i3", headers=mentor, json={"action": "reject"}).status_code == 422
    e = ok(client.post(f"{url}/items/s1/i3", headers=mentor, json={"action": "reject", "note": "壓力角沒檢查"}))
    assert e["stages"][0]["items"][2]["state"] == "rejected" and e["stages"][0]["items"][2]["reason"] == "壓力角沒檢查"
    ok(client.post(f"{url}/items/s1/i3", headers=eng, json={"action": "submit", "note": "已補壓力角"}))
    e = ok(client.get(url, headers=mentor))
    assert e["pending_confirm"] == 1
    ok(client.post(f"{url}/items/s1/i3", headers=mentor, json={"action": "confirm", "note": "OK"}))
    # 測驗：不及格不能簽核，保留最高分
    assert client.post(f"{url}/sign/s1", headers=mentor, json={}).status_code == 409
    qz = ok(client.get(f"{url}/quiz/s1", headers=eng))
    assert len(qz["questions"]) == 2 and "answer" not in qz["questions"][0]
    assert client.post(f"{url}/quiz/s1", headers=eng, json={"answers": [0]}).status_code == 422
    assert client.post(f"{url}/quiz/s1", headers=mentor, json={"answers": [0, 0]}).status_code == 403
    r = ok(client.post(f"{url}/quiz/s1", headers=eng, json={"answers": [0, 1]}))
    assert r["score"] == 50 and not r["passed"] and r["results"][1]["answer"] == 0
    r = ok(client.post(f"{url}/quiz/s1", headers=eng, json={"answers": [0, 0]}))
    assert r["score"] == 100 and r["passed"]
    ok(client.post(f"{url}/quiz/s1", headers=eng, json={"answers": [1, 1]}))
    e = ok(client.get(url, headers=eng))
    assert e["stages"][0]["quiz"]["best"] == 100 and e["stages"][0]["quiz"]["tries"] == 3 and e["stages"][0]["ready"]
    assert any("可以簽核" in n["title"] for n in notes(client, mentor))
    # 階段簽核
    assert client.post(f"{url}/sign/s1", headers=eng, json={}).status_code == 403
    assert client.post(f"{url}/sign/s1", headers=other, json={}).status_code == 403
    e = ok(client.post(f"{url}/sign/s1", headers=mentor, json={"comment": "觀念正確"}))
    assert e["stages"][0]["signoff"]["by"] and e["stages_signed"] == 1
    assert client.post(f"{url}/items/s1/i2", headers=eng, json={"action": "undo"}).status_code == 409
    assert client.post(f"{url}/final", headers=boss, json={}).status_code == 409
    ok(client.post(f"{url}/items/s2/i1", headers=eng, json={"action": "submit", "note": "DR-00001"}))
    ok(client.post(f"{url}/items/s2/i1", headers=mentor, json={"action": "confirm"}))
    ok(client.post(f"{url}/sign/s2", headers=mentor, json={}))
    assert any("可以結訓" in n["title"] for n in notes(client, boss))
    # 看板
    b = ok(client.get("/api/training/board", headers=boss))
    row = b["rows"][0]
    assert row["percent"] == 100 and row["stages_signed"] == 2 and row["quiz_avg"] == 100 and b["stats"]["ready_final"] == 1
    assert client.post(f"{url}/final", headers=mentor, json={}).status_code == 403
    e = ok(client.post(f"{url}/final", headers=boss, json={"comment": "可獨立作業"}))
    assert e["status"] == "completed" and e["final_signoff"]["comment"] == "可獨立作業"
    wb = load_workbook(io.BytesIO(client.get(f"{url}/export.xlsx", headers=boss).content))
    assert wb.sheetnames == ["訓練紀錄", "項目", "測驗與簽核"]
    assert ("學員", user_name(ids["newbie"])) in [r[:2] for r in wb["訓練紀錄"].iter_rows(values_only=True)]
    assert ok(client.get("/api/training/board", headers=boss, params={"status": "completed"}))["rows"][0]["id"] == eid
    mine = ok(client.get("/api/training/mine", headers=eng))
    assert mine["trainee"][0]["status"] == "completed" and not mine["is_manager"]

    acts = str(ok(client.get("/api/audit", headers=admin, params={"entity_type": "training_enrollment"})))
    for a in ("training_enroll", "training_item_done", "training_task_confirm", "training_quiz", "training_stage_sign", "training_final_sign"):
        assert a in acts, a


def user_name(uid):
    with SessionLocal() as db:
        return db.get(User, uid).display_name


def test_reminders_and_todo(client, admin, make_user):
    eng, mentor, boss, other, ids, path, _ = seed(client, admin, make_user)
    p = ok(client.post("/api/training/paths", headers=admin, json=path), 201)
    e = ok(client.post("/api/training/enrollments", headers=admin, json={"user_id": ids["newbie"], "path_id": p["id"],
                                                                         "mentor_id": ids["mentor"], "due_on": date.today().isoformat()}), 201)
    ok(client.post(f"/api/training/enrollments/{e['id']}/items/s1/i3", headers=eng, json={"action": "submit", "note": "x"}))
    assert ok(client.get("/api/training/todo", headers=mentor))["training_confirm"] == 1
    assert ok(client.get("/api/training/todo", headers=eng))["training_left"] == 5
    with SessionLocal() as db:
        assert training.send_reminders(db) == {"training_due": 1, "training_overdue": 0}
        assert training.send_reminders(db) == {"training_due": 0, "training_overdue": 0}  # 同一天不重複
        x = db.get(TrainingEnrollment, e["id"])
        x.reminded_on = None
        db.commit()
        assert training.send_reminders(db, date.today() + timedelta(days=3)) == {"training_due": 0, "training_overdue": 1}
        db.commit()
    assert any("新人訓練逾期 3 天" in n["title"] for n in notes(client, mentor))
    ok(client.put(f"/api/training/enrollments/{e['id']}", headers=admin, json={"status": "cancelled"}))
    assert client.post(f"/api/training/enrollments/{e['id']}/items/s1/i2", headers=eng, json={"action": "read"}).status_code == 409


class P:
    model = "fake-tr"

    def __init__(self, data):
        self.data, self.calls = data, []

    def complete(self, system, parts, schema=None, cite=False, max_tokens=8000):
        self.calls.append(parts)
        return AiResult(data=self.data, provider="fake", model="fake-tr", input_tokens=1, output_tokens=1)


def test_ai_quiz(client, admin, make_user):
    eng, mentor, boss, other, ids, path, _ = seed(client, admin, make_user)
    p = ok(client.post("/api/training/paths", headers=admin, json=path), 201)
    url = f"/api/training/paths/{p['id']}/ai-quiz/s1"
    ok(client.put("/api/ai/settings", headers=admin, json={"provider": "fake"}))
    assert client.post(url, headers=eng).status_code == 403
    fake = P({"questions": [
        {"q": "凸輪面剝離的建議對策？", "options": ["滾子加冠狀", "加大凸輪", "改鋁合金", "不用處理"], "answer": 0, "explain": "LL-0001",
         "refs": [2, 9]},
        {"q": "選項不足", "options": ["a", "b"], "answer": 0},
        {"q": "答案超出", "options": ["a", "b", "c", "d"], "answer": 5},
        {"q": "選項重複", "options": ["a", "a", "c", "d"], "answer": 1},
    ]})
    providers.override("fake", fake)
    try:
        d = ok(client.post(url, headers=admin))["draft"]
    finally:
        providers.override("fake", None)
    text = "\n".join(x["text"] for x in fake.calls[-1])
    assert "滾子邊緣應力集中" in text and "完成一次分度凸輪計算" in text and "滾齒凸輪的滾子" in text
    assert len(d["data"]["questions"]) == 1 and d["data"]["questions"][0]["refs"] == [2]
    assert d["sources"][1]["link"] == "/lessons?q=LL-0001"
    assert client.post(f"/api/training/ai-quiz/{d['id']}/apply", headers=admin, json={"questions": [3]}).status_code == 422
    r = ok(client.post(f"/api/training/ai-quiz/{d['id']}/apply", headers=admin, json={"questions": [{"i": 0, "q": "改過的題目"}]}))
    assert r["added"] == 1
    pp = ok(client.get(f"/api/training/paths/{p['id']}", headers=admin))
    assert pp["stages"][0]["quiz"]["questions"][-1]["q"] == "改過的題目" and len(pp["stages"][0]["quiz"]["questions"]) == 3
    assert client.post(f"/api/training/ai-quiz/{d['id']}/dismiss", headers=admin).status_code == 409

    ok(client.put("/api/ai/settings", headers=admin, json={"provider": "manual", "cloud_data": list(ALL_DATA)}))
    m = ok(client.post(url, headers=admin))
    assert m["manual"]["task"] == "training_quiz" and m["manual"]["target"] == {"type": "training_path", "id": p["id"], "key": "s1"}
    x = ok(client.post("/api/ai/manual-result", headers=admin, json={"task": "training_quiz", "target_type": "training_path", "target_id": p["id"],
                                                                      "target_key": "s1", "data": fake.data}))["draft"]
    assert x["provider"] == "manual" and len(x["data"]["questions"]) == 1
    assert ok(client.get(url, headers=admin))["draft"]["id"] == x["id"]
    assert training_ai.clean({"questions": [{"q": "q", "options": ["1", "2", "3", "4"], "answer": True}]}, 1)["questions"] == []


def test_migration_downgrade():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0073")
    assert "training_paths" not in inspect(engine).get_table_names()
    command.upgrade(cfg, "head")
    assert {"training_paths", "training_enrollments", "training_quiz_drafts"} <= set(inspect(engine).get_table_names())

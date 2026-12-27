"""P93：客戶詢價技術評估（對照機種規格、凸輪案例與經驗、AI 草擬、回覆、接單轉專案、技術評估書）。"""

import io
from datetime import date, timedelta

from openpyxl import load_workbook
from pypdf import PdfReader
from sqlalchemy import select

from app.services.ai.policy import CLASSES as ALL_DATA
from app.db import SessionLocal
from app.models import Inquiry, Lesson, Requirement, User
from app.services import inquiries
from app.services.ai import inquiry_ai, providers
from app.services.ai.providers import AiResult
from tests.p3_helpers import upload, user_id


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json() if r.content else None


def notes(client, h):
    n = ok(client.get("/api/notifications", headers=h))
    return n["items"] if isinstance(n, dict) else n


def pack(client, h, number, title, axes, specs, release=True):
    model = upload(client, h, number, title, "model_3d")
    p = ok(client.post("/api/calc-packs", headers=h, json={"model_document_id": model["id"], "axes": [{"axis_type": a} for a in axes]}))
    for label, unit, v in specs:
        p = ok(client.post(f"/api/calc-packs/{p['id']}/specs", headers=h, json={"label": label, "unit": unit, "mode": "public",
                                                                                  "public_value": v, "axis_id": p["axes"][0]["id"]}))
    if release:
        ok(client.post(f"/api/calc-packs/{p['id']}/release", headers=h, json={}))
    return p


ITEMS = [{"key": "max_work_mass", "value": 320},
         {"key": "index_acc", "value": 10},
         {"key": "table_rpm", "value": 30, "priority": "should"},
         {"label": "介面", "criterion": "text", "note": "FANUC 第四軸介面"}]


def seed(client, admin, make_user):
    eng, sales, eng2 = make_user("eng"), make_user("sales", role="viewer"), make_user("eng2")
    p1 = pack(client, eng, "RT250A000000", "RT250 四軸轉台", ["c"], [("最大工件質量", "kg", 300), ("分度精度", "″", 15), ("最高轉速", "rpm", 40)])
    p2 = pack(client, eng, "RT320A000000", "RT320 四軸轉台", ["c"], [("最大工件質量", "kg", 500), ("分度精度", "″", 8), ("最高轉速", "rpm", 32)])
    p3 = pack(client, eng, "TT250A000000", "TT250 五軸轉台", ["c", "tilt"], [("最大工件質量", "kg", 900)])
    p4 = pack(client, eng, "RT400A000000", "RT400 四軸轉台", ["c"], [("最大工件質量", "kg", 400)], release=False)
    for body in ({"title": "RT320 C 軸", "cam_type": "lead", "axis": "c", "max_rpm": 33, "t_max": 900, "acc_measured": 7, "verdict": "good",
                  "summary": "量產穩定"},
                 {"title": "RT250 C 軸", "cam_type": "lead", "axis": "c", "max_rpm": 44, "acc_measured": 12, "verdict": "issue",
                  "summary": "高速時滾子打滑"},
                 {"title": "搖擺頭 B 軸", "cam_type": "lead", "axis": "head", "max_rpm": 60, "acc_measured": 5, "verdict": "good"}):
        ok(client.post("/api/cam-cases", headers=eng, json=body), 201)
    with SessionLocal() as db:
        uid = db.scalar(select(User.id).where(User.username == "admin"))
        db.add(Lesson(number="LL-0009", title="轉台分度精度不足", problem="滾齒凸輪預壓不足造成分度精度超差", cause="預壓調整",
                      recommendation="提高預壓並量測", created_by_id=uid))
        db.commit()
    ids = {u: user_id(client, admin, u) for u in ("eng", "eng2", "sales")}
    return eng, sales, eng2, ids, (p1, p2, p3, p4)


def new(client, h, ids, **over):
    body = {"title": "加工中心第四軸", "customer": "大明精機", "contact": "王經理", "product_type": "rotary4", "quantity": 5,
            "application": "鋁合金殼體五面加工", "items": ITEMS, "assignee_id": ids["eng"],
            "reply_due": (date.today() + timedelta(days=5)).isoformat(), **over}
    return ok(client.post("/api/inquiries", headers=h, json=body), 201)


def test_create_permissions_and_submit(client, admin, make_user):
    eng, sales, eng2, ids, _ = seed(client, admin, make_user)
    other = make_user("other", role="viewer")
    keys = ok(client.get("/api/inquiries/spec-keys", headers=sales))["keys"]
    assert {a["id"] for a in ok(client.get("/api/inquiries/assignees", headers=sales))} >= {ids["eng"], ids["eng2"]}
    assert next(k for k in keys if k["key"] == "index_acc")["criterion"] == "<="
    for bad, msg in (({"customer": ""}, "客戶"), ({"items": [{"key": "max_work_mass"}]}, "請填需求數值"),
                     ({"items": [{"label": "", "criterion": "text"}]}, "項目名稱"), ({"product_type": "x"}, "產品類型"),
                     ({"assignee_id": ids["sales"]}, "評估工程師"), ({"items": [{"key": "t_peak", "value": 1, "criterion": ">"}]}, "判定")):
        r = client.post("/api/inquiries", headers=sales, json={"title": "t", "customer": "c", **bad})
        assert r.status_code == 422 and msg in r.text, (bad, r.text)
    d = new(client, sales, ids)
    assert d["number"].startswith(f"INQ-{date.today().year}-") and d["status"] == "draft"
    it = d["items"]
    assert [x["criterion"] for x in it] == [">=", "<=", ">=", "text"] and it[0]["unit"] == "kg" and it[0]["label"] == "最大工件質量"
    assert it[2]["priority"] == "should" and it[3]["value"] is None
    # 別的業務看不到；業務不能看對照、不能評估
    assert client.get(f"/api/inquiries/{d['id']}", headers=other).status_code == 404
    assert ok(client.get("/api/inquiries", headers=other)) == []
    assert client.get(f"/api/inquiries/{d['id']}/match", headers=sales).status_code == 403
    assert client.put(f"/api/inquiries/{d['id']}/evaluation", headers=sales, json={"verdict": "feasible"}).status_code == 403
    # 缺回覆期限不能送出
    ok(client.put(f"/api/inquiries/{d['id']}", headers=sales, json={"reply_due": None}))
    r = client.post(f"/api/inquiries/{d['id']}/submit", headers=sales)
    assert r.status_code == 422 and "回覆期限" in r.text
    ok(client.put(f"/api/inquiries/{d['id']}", headers=sales, json={"reply_due": (date.today() + timedelta(days=1)).isoformat()}))
    s = ok(client.post(f"/api/inquiries/{d['id']}/submit", headers=sales))
    assert s["status"] == "evaluating" and s["can"]["edit"] is False
    assert any("詢價待評估" in n["title"] for n in notes(client, eng))
    # 送出後業務不能改，工程師可以
    assert client.put(f"/api/inquiries/{d['id']}", headers=sales, json={"notes": "x"}).status_code == 409
    ok(client.put(f"/api/inquiries/{d['id']}", headers=eng2, json={"notes": "客戶要 CE"}))
    # 設定評估工程師名單
    assert client.put("/api/inquiries/settings", headers=eng, json={}).status_code == 403
    ok(client.put("/api/inquiries/settings", headers=admin, json={"margin_tight": 10, "remind_days": 3, "assignee_ids": [ids["eng2"]]}))
    r = client.post("/api/inquiries", headers=sales, json={"title": "t", "customer": "c", "assignee_id": ids["eng"]})
    assert r.status_code == 422 and "名單" in r.text
    assert [a["id"] for a in ok(client.get("/api/inquiries/assignees", headers=sales))] == [ids["eng2"]]
    # 刪除：業務只能刪自己的草稿
    d2 = new(client, sales, ids, assignee_id=ids["eng2"])
    assert client.delete(f"/api/inquiries/{d['id']}", headers=sales).status_code == 403
    ok(client.delete(f"/api/inquiries/{d2['id']}", headers=sales), 204)
    # 待我評估
    assert [x["id"] for x in ok(client.get("/api/inquiries", headers=eng, params={"tab": "todo"}))] == [d["id"]]


def test_match(client, admin, make_user):
    eng, sales, eng2, ids, (p1, p2, p3, p4) = seed(client, admin, make_user)
    d = new(client, sales, ids)
    m = ok(client.get(f"/api/inquiries/{d['id']}/match", headers=eng))
    nums = [p["number"] for p in m["packs"]]
    assert p3["number"] not in nums  # 五軸不列入四軸詢價
    assert nums[0] == p2["number"] and set(nums) == {p1["number"], p2["number"], p4["number"]}
    best = m["packs"][0]
    st = {x["i"]: x for x in best["details"]}
    assert st[0]["state"] == "ok" and st[0]["margin"] == 56.2 and st[1]["state"] == "ok" and st[1]["margin"] == 20.0
    assert st[2]["state"] == "tight" and st[2]["margin"] == 6.7 and st[3]["state"] is None
    assert best["fit"] == "tight" and best["released"] is True and best["rev"] == 1
    worst = next(p for p in m["packs"] if p["number"] == p1["number"])
    assert worst["must_ng"] == 2 and worst["fit"] == "ng" and nums[-1] == p1["number"]
    unrel = next(p for p in m["packs"] if p["number"] == p4["number"])
    assert unrel["released"] is False and unrel["counts"]["unknown"] == 2 and unrel["details"][0]["state"] == "ok"
    # 勉強門檻改 5% → 轉速改為符合
    ok(client.put("/api/inquiries/settings", headers=admin, json={"margin_tight": 5, "remind_days": 2, "assignee_ids": []}))
    assert ok(client.get(f"/api/inquiries/{d['id']}/match", headers=eng))["packs"][0]["fit"] == "ok"
    # 凸輪：只看 C／傾斜軸案例；轉速 30 在範圍內、精度 10 在範圍內
    cam = m["cam"]
    assert cam["case_count"] == 2 and {r["label"]: r["within"] for r in cam["ranges"]} == {"分度精度": True, "最高轉速": True}
    assert [c["title"] for c in cam["cases"]] == ["RT320 C 軸"] and [c["title"] for c in cam["issues"]] == ["RT250 C 軸"]
    assert m["lessons"][0]["number"] == "LL-0009"
    # 超出經驗範圍
    d2 = new(client, sales, ids, items=[{"key": "index_acc", "value": 3}, {"key": "table_rpm", "value": 100}])
    m2 = ok(client.get(f"/api/inquiries/{d2['id']}/match", headers=eng))
    assert set(m2["cam"]["out_of_range"]) == {"分度精度", "最高轉速"} and m2["cam"]["cases"] == []
    # 搖擺頭詢價：沒有搖擺頭計算包、案例用搖擺頭
    d3 = new(client, sales, ids, product_type="head")
    m3 = ok(client.get(f"/api/inquiries/{d3['id']}/match", headers=eng))
    assert m3["packs"] == [] and m3["cam"]["case_count"] == 1


def test_evaluate_reply_convert_and_export(client, admin, make_user):
    eng, sales, eng2, ids, (p1, p2, p3, p4) = seed(client, admin, make_user)
    d = new(client, sales, ids)
    ok(client.post(f"/api/inquiries/{d['id']}/submit", headers=sales))
    url = f"/api/inquiries/{d['id']}"
    r = client.post(f"{url}/reply", headers=eng)
    assert r.status_code == 422 and "結論" in r.text
    assert client.put(f"{url}/evaluation", headers=eng, json={"verdict": "maybe"}).status_code == 422
    assert client.put(f"{url}/evaluation", headers=eng, json={"pack_id": 99999}).status_code == 404
    ev = {"verdict": "conditional", "pack_id": p2["id"], "summary": "RT320 可滿足，轉速餘裕小", "risks": ["轉速只有 6.7% 餘裕", ""],
          "questions": ["工件偏心多少？"], "reply": "建議採用 RT320，請確認工件偏心。", "internal_note": "RT250 有高速打滑問題"}
    e = ok(client.put(f"{url}/evaluation", headers=eng, json=ev))
    assert e["evaluation"]["risks"] == ["轉速只有 6.7% 餘裕"] and e["evaluation"]["pack"]["number"] == p2["number"]
    # 回覆前業務看不到評估
    v = ok(client.get(url, headers=sales))
    assert v["evaluation"] is None and v["verdict"] is None and v["can"]["pdf"] is False
    assert client.get(f"{url}/report.pdf", headers=sales).status_code == 409
    r = ok(client.post(f"{url}/reply", headers=eng))
    assert r["status"] == "replied" and len(r["history"]) == 1
    assert any("詢價已回覆" in n["title"] for n in notes(client, sales))
    v = ok(client.get(url, headers=sales))
    assert v["verdict"] == "conditional" and "internal_note" not in v["evaluation"] and v["history"] == []
    # 技術評估書：業務可下載，不含內部備註
    pdf = client.get(f"{url}/report.pdf", headers=sales)
    assert pdf.status_code == 200
    text = "".join(pg.extract_text() for pg in PdfReader(io.BytesIO(pdf.content)).pages)
    assert "技術評估書" in text and "大明精機" in text and "RT320" in text and "有條件可行" in text and "打滑" not in text
    # 重新評估後再回覆，保留兩次
    ok(client.put(f"{url}/evaluation", headers=eng, json={"verdict": "feasible"}))
    r = ok(client.post(f"{url}/reply", headers=eng))
    assert [h["verdict"] for h in r["history"]] == ["conditional", "feasible"]
    # 業務不能轉專案；轉專案
    assert client.post(f"{url}/convert", headers=sales, json={"code": "P-1", "name": "n"}).status_code == 403
    ok(client.post("/api/projects", headers=admin, json={"code": "PRJ-DUP", "name": "dup"}), 201)
    assert client.post(f"{url}/convert", headers=eng, json={"code": "PRJ-DUP", "name": "n"}).status_code == 409
    c = ok(client.post(f"{url}/convert", headers=eng, json={"code": "PRJ-DM01", "name": "大明第四軸", "make_estimate": True}))
    assert c["status"] == "won" and c["project"]["code"] == "PRJ-DM01" and c["estimate"]["number"].startswith("CE-")
    with SessionLocal() as db:
        reqs = db.scalars(select(Requirement).where(Requirement.project_id == c["project"]["id"]).order_by(Requirement.id)).all()
        assert [(x.title, x.criterion, x.target, x.priority) for x in reqs] == [
            ("最大工件質量", ">=", 320, "must"), ("分度精度", "<=", 10, "must"), ("最高轉速", ">=", 30, "should"), ("介面", "text", None, "must")]
        assert reqs[0].source == f"詢價 {d['number']}" and reqs[0].category == "負載" and reqs[3].description == "FANUC 第四軸介面"
    # 未成交、取消、重新開啟
    d2 = new(client, sales, ids)
    ok(client.post(f"/api/inquiries/{d2['id']}/submit", headers=sales))
    assert client.post(f"/api/inquiries/{d2['id']}/lost", headers=eng, json={"reason": ""}).status_code == 422
    lost = ok(client.post(f"/api/inquiries/{d2['id']}/lost", headers=eng, json={"reason": "價格"}))
    assert lost["status"] == "lost" and lost["lost_reason"] == "價格"
    assert ok(client.post(f"/api/inquiries/{d2['id']}/reopen", headers=eng))["status"] == "evaluating"
    assert ok(client.post(f"/api/inquiries/{d2['id']}/cancel", headers=sales))["status"] == "cancelled"
    # 類似詢價：d 已接單，數值相近
    d3 = new(client, sales, ids, items=[{"key": "max_work_mass", "value": 330}, {"key": "index_acc", "value": 10}])
    sim = ok(client.get(f"/api/inquiries/{d3['id']}/match", headers=eng))["similar"]
    assert [x["number"] for x in sim] == [d["number"]] and sim[0]["project"] == "PRJ-DM01" and sim[0]["verdict"] == "feasible"
    # 統計與匯出
    st = ok(client.get("/api/inquiries/stats", headers=eng))
    assert st["total"] == 3 and st["by_status"]["won"] == 1 and st["win_rate"] == 100.0 and st["verdicts"]["feasible"] == 1
    wb = load_workbook(io.BytesIO(client.get("/api/inquiries/export.xlsx", headers=eng).content))
    rows = list(wb["詢價"].values)
    assert rows[1][0] == d["number"] and rows[1][7] == "可行" and rows[1][8] == p2["number"] and rows[1][9] == "PRJ-DM01"
    assert len(list(wb["需求項目"].values)) == 1 + 4 + 4 + 2


def test_reminders_and_todo(client, admin, make_user):
    eng, sales, eng2, ids, _ = seed(client, admin, make_user)
    a = new(client, sales, ids, reply_due=(date.today() + timedelta(days=1)).isoformat())
    b = new(client, sales, ids, reply_due=(date.today() + timedelta(days=10)).isoformat())
    for x in (a, b):
        ok(client.post(f"/api/inquiries/{x['id']}/submit", headers=sales))
    with SessionLocal() as db:
        db.get(Inquiry, b["id"]).reply_due = date.today() - timedelta(days=2)
        db.commit()
        assert inquiries.send_reminders(db) == {"inquiry_due": 1, "inquiry_overdue": 1}
        assert inquiries.send_reminders(db) == {"inquiry_due": 0, "inquiry_overdue": 0}
        db.commit()
        user = db.get(User, ids["eng"])
        assert inquiries.todo_count(db, user) == {"inquiry_eval": 2, "inquiry_overdue": 1}
    titles = [n["title"] for n in notes(client, eng)]
    assert any("逾期 2 天" in t for t in titles) and any("1 天後要回覆" in t for t in titles)
    home = ok(client.get("/api/dashboard/me", headers=eng))
    assert home["counts"]["inquiry_eval"] == 2 and home["counts"]["inquiry_overdue"] == 1


class P:
    model = "fake-iq"

    def __init__(self, data):
        self.data, self.calls = data, []

    def complete(self, system, parts, schema=None, cite=False, max_tokens=8000):
        self.calls.append(parts)
        return AiResult(data=self.data, provider="fake", model="fake-iq", input_tokens=1, output_tokens=1)


def test_ai_eval(client, admin, make_user):
    eng, sales, eng2, ids, (p1, p2, p3, p4) = seed(client, admin, make_user)
    d = new(client, sales, ids)
    url = f"/api/inquiries/{d['id']}/ai"
    ok(client.put("/api/ai/settings", headers=admin, json={"provider": "fake"}))
    assert client.post(url, headers=eng).status_code == 409  # 草稿還沒送出
    ok(client.post(f"/api/inquiries/{d['id']}/submit", headers=sales))
    assert client.post(url, headers=sales).status_code == 403
    fake = P({"verdict": "conditional", "pack_number": p2["number"], "summary": "RT320 可以",
              "risks": [{"text": "轉速餘裕小", "refs": [1, 99]}, {"text": ""}], "questions": ["工件偏心？", ""], "reply": "建議 RT320"})
    providers.override("fake", fake)
    try:
        dr = ok(client.post(url, headers=eng))["draft"]
    finally:
        providers.override("fake", None)
    text = "\n".join(x["text"] for x in fake.calls[-1])
    assert "大明精機" in text and "最大工件質量 ≥ 320" in text and "→ 勉強，餘裕 6.7%" in text and "高速時滾子打滑" in text and "LL-0009" in text
    assert dr["sources"][0]["number"] == p2["number"] and dr["sources"][0]["link"] == f"/mech-calc/packs/{p2['id']}"
    data = dr["data"]
    assert data["verdict"] == "conditional" and data["pack"]["id"] == p2["id"] and data["risks"] == [{"text": "轉速餘裕小", "refs": [1]}]
    assert data["questions"] == ["工件偏心？"]
    assert inquiry_ai.clean({"verdict": "yes", "pack_number": "CP-XXXX"}, [], [])["verdict"] == ""
    assert inquiry_ai.clean({"pack_number": "CP-XXXX"}, [], [{"id": 1, "number": "CP-1", "model": "m"}])["pack"] is None
    # 只套用部分欄位（回覆先修改）
    assert client.post(f"/api/inquiries/ai/{dr['id']}/apply", headers=eng, json={"fields": []}).status_code == 422
    ok(client.post(f"/api/inquiries/ai/{dr['id']}/apply", headers=eng, json={"fields": ["verdict", "pack", "risks", "reply"],
                                                                            "edits": {"reply": "改過的回覆"}}))
    ev = ok(client.get(f"/api/inquiries/{d['id']}", headers=eng))["evaluation"]
    assert ev["verdict"] == "conditional" and ev["pack_id"] == p2["id"] and ev["risks"] == ["轉速餘裕小"] and ev["reply"] == "改過的回覆"
    assert "summary" not in ev and "questions" not in ev
    assert client.post(f"/api/inquiries/ai/{dr['id']}/dismiss", headers=eng).status_code == 409
    # 手動模式
    ok(client.put("/api/ai/settings", headers=admin, json={"provider": "manual", "cloud_data": list(ALL_DATA)}))
    m = ok(client.post(url, headers=eng))
    assert m["manual"]["task"] == "inquiry_eval" and m["manual"]["target"] == {"type": "inquiry", "id": d["id"]}
    x = ok(client.post("/api/ai/manual-result", headers=eng, json={"task": "inquiry_eval", "target_type": "inquiry", "target_id": d["id"],
                                                                    "data": fake.data}))["draft"]
    assert x["provider"] == "manual" and x["data"]["verdict"] == "conditional"
    assert ok(client.get(url, headers=eng))["draft"]["id"] == x["id"]
    assert ok(client.post(f"/api/inquiries/ai/{x['id']}/dismiss", headers=eng))["status"] == "dismissed"


def test_migration_downgrade():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0074")
    assert "inquiries" not in inspect(engine).get_table_names()
    command.upgrade(cfg, "head")
    assert {"inquiries", "inquiry_ai_drafts"} <= set(inspect(engine).get_table_names())

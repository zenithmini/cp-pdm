"""P78：品質異常與 8D 改善（各來源開單、依嚴重度分級、完整 8D 與核准、廠商線上回覆（選填）、損失成本、統計、串接、輸出、提醒）。"""

import io
from datetime import timedelta
import sys

import pytest
from openpyxl import load_workbook

from app.db import SessionLocal, engine
from app.models import QualityIssue
from app.services import quality as qs
from app.services import reports
from app.tools import perf_bench
from tests.test_inspections import ITEMS, with_values
from tests.test_service import FT, jpg, machine, model, notes, ok, uid
from tests.clock import freeze_today

Q = "/api/quality"
A = "/api/assembly"
T = reports.today()


@pytest.fixture(autouse=True)
def _freeze_today(monkeypatch):
    freeze_today(monkeypatch, sys.modules[__name__])


def group(client, admin, name, users):
    return ok(client.post("/api/groups", headers=admin, json={"name": name, "member_ids": users}), 201)


def ng_record(client, eng, top, serial="RT-101"):
    m = machine(client, eng, serial, top, status="building")
    rec = ok(client.post(f"{A}/records", headers=eng, json={"machine_id": m["id"], "document_id": top["id"], "kind": "final_test"}), 201)
    ok(client.post(f"{A}/records/{rec['id']}/entries", headers=eng, json={"step_seq": 1, "key": "pos", "value": 0.009, "note": "超差，待重新調整"}))
    ok(client.post(f"{A}/records/{rec['id']}/entries", headers=eng, json={"step_seq": 1, "key": "look", "result": "pass"}))
    return m, rec


def advance(client, h, qid, status=200):
    return client.post(f"{Q}/issues/{qid}/advance", headers=h) if status != 200 else ok(client.post(f"{Q}/issues/{qid}/advance", headers=h))


# ---------------------------------------------------------------- 完整 8D


def test_assembly_ng_full_8d_and_approval(client, admin, make_user):
    eng = make_user("eng")
    qa = make_user("qa")
    vw = make_user("vw", role="viewer")
    top, *_ = model(client, admin)
    m, rec = ng_record(client, eng, top)

    # 品質核准群組
    assert client.put(f"{Q}/settings", headers=eng, json={}).status_code == 403
    assert client.put(f"{Q}/settings", headers=admin, json={"approver_group_id": 9999}).status_code == 422
    assert client.put(f"{Q}/settings", headers=admin, json={"due_days": {"critical": 0, "major": 30, "minor": 14}}).status_code == 422
    g = group(client, admin, "品保", [uid(client, qa)])
    s = ok(client.put(f"{Q}/settings", headers=admin, json={"approver_group_id": g["id"], "due_days": {"critical": 5, "major": 20, "minor": 10}}))
    assert s["approver_group_name"] == "品保"

    dr = ok(client.get(f"{Q}/source/draft", headers=eng, params={"type": "assembly_record", "id": rec["id"]}))
    assert "定位精度：NG，實測 0.009" in dr["fields"]["description"] and dr["fields"]["machine_id"] == m["id"]
    assert client.post(f"{Q}/issues/from-source", headers=vw, json={"source_type": "assembly_record", "source_id": rec["id"]}).status_code == 403
    x = ok(client.post(f"{Q}/issues/from-source", headers=eng, json={"source_type": "assembly_record", "source_id": rec["id"]}))
    assert x["number"].startswith("QI-") and x["status"] == "open" and x["severity"] == "major" and x["full"]
    assert x["due_on"] == (T + timedelta(days=20)).isoformat() and x["owner"]["name"] == "Eng" and x["category"] == "accuracy"
    assert x["source"]["type"] == "assembly_record" and x["source_link"] == f"/assembly/records/{rec['id']}"
    r = client.post(f"{Q}/issues/from-source", headers=eng, json={"source_type": "assembly_record", "source_id": rec["id"]})
    assert r.status_code == 409 and x["number"] in r.json()["detail"]
    assert ok(client.get(f"{Q}/source", headers=vw, params={"type": "assembly_record", "id": rec["id"]}))["issue"]["id"] == x["id"]
    qid = x["id"]
    U = f"{Q}/issues/{qid}"

    # 檢視者只能看
    assert ok(client.get(U, headers=vw))["can_work"] is False
    assert client.patch(U, headers=vw, json={"containment": "x"}).status_code == 403

    # D1-D2 → D3：要圍堵
    ok(client.patch(U, headers=eng, json={"team_ids": [uid(client, qa)]}))
    x = advance(client, eng, qid)
    assert x["status"] == "containment"
    r = advance(client, eng, qid, 422)
    assert r.status_code == 422 and "圍堵" in r.json()["detail"]
    ok(client.post(f"{U}/actions", headers=eng, json={"stage": "containment", "text": "在製品全數重測", "owner_id": uid(client, qa)}))
    x = ok(client.patch(U, headers=eng, json={"containment": "隔離同批 3 台，出貨暫停"}))
    assert "D3 圍堵行動還沒全部完成" in x["next_problems"]
    assert any("行動指派給你" in t for t in notes(client, qa))
    aid = x["actions"][0]["id"]
    ok(client.patch(f"{U}/actions/{aid}", headers=qa, json={"done": True, "evidence": "3 台重測 OK"}))  # 行動負責人可更新
    assert advance(client, eng, qid)["status"] == "analysis"

    # D4
    assert advance(client, eng, qid, 422).status_code == 422
    ok(client.patch(U, headers=eng, json={"root_cause": "蝸桿預壓不足", "why_analysis": ["背隙大", "預壓不足", "墊片厚度選錯"],
                                          "escape_point": "組裝檢查表沒有量預壓"}))
    assert advance(client, eng, qid)["status"] == "action"

    # D5-D6：對策行動要完成、要寫實施說明
    r = advance(client, eng, qid, 422)
    assert "對策行動" in r.json()["detail"]
    x = ok(client.post(f"{U}/actions", headers=eng, json={"stage": "corrective", "text": "墊片改選配表",
                                                     "due_on": (T + timedelta(days=3)).isoformat()}))
    a2 = next(a for a in x["actions"] if a["stage"] == "corrective")["id"]
    ok(client.patch(U, headers=eng, json={"corrective": "墊片依實測選配", "implemented_note": "連續 5 台定位精度 OK",
                                          "implemented_on": T.isoformat()}))
    assert "D5 對策行動還沒全部完成" in advance(client, eng, qid, 422).json()["detail"]
    ok(client.patch(f"{U}/actions/{a2}", headers=eng, json={"done": True}))
    assert advance(client, eng, qid)["status"] == "verify"
    assert client.post(f"{U}/advance", headers=eng).status_code == 409  # D7 之後要送核准

    # 成本
    assert client.post(f"{U}/costs", headers=eng, json={"kind": "rework", "amount": -1}).status_code == 422
    assert client.post(f"{U}/costs", headers=eng, json={"kind": "x", "amount": 1}).status_code == 422
    assert client.post(f"{U}/costs", headers=eng, json={"kind": "scrap", "amount": 5, "recovered_amount": 5}).status_code == 422
    ok(client.post(f"{U}/costs", headers=eng, json={"kind": "rework", "amount": 12000, "qty": 3, "note": "重新組裝"}))
    x = ok(client.post(f"{U}/costs", headers=eng, json={"kind": "labor", "amount": 3000}))
    assert x["cost_totals"]["total"] == 15000 and x["cost"] == 15000

    # 附件
    x = ok(client.post(f"{U}/files", headers=eng, files={"file": ("量測.jpg", jpg(), "image/jpeg")}))
    assert x["files"][-1]["image"] and client.get(x["files"][-1]["url"], headers=vw).headers["content-type"] == "image/jpeg"

    # D7 → 送核准
    assert client.post(f"{U}/submit", headers=eng).status_code == 422
    ok(client.patch(U, headers=eng, json={"preventive": "組裝檢查表加預壓量測；同類機種水平展開"}))
    x = ok(client.post(f"{U}/submit", headers=eng))
    assert x["status"] == "pending_approval" and not x["can_approve"]
    assert client.patch(U, headers=eng, json={"title": "x"}).status_code == 409
    assert any("待核准結案" in t for t in notes(client, qa))
    assert ok(client.get("/api/dashboard/me", headers=qa))["counts"]["quality_to_approve"] == 1
    assert client.post(f"{U}/approve", headers=eng, json={}).status_code == 403  # 不在群組
    assert client.post(f"{U}/send-back", headers=qa, json={"reason": " "}).status_code == 422
    x = ok(client.post(f"{U}/send-back", headers=qa, json={"reason": "請補充水平展開機種"}))
    assert x["status"] == "verify" and any("退回" in t for t in notes(client, eng))
    ok(client.patch(U, headers=eng, json={"preventive": "組裝檢查表加預壓量測；RT-250、RT-400 同步修改"}))
    ok(client.post(f"{U}/submit", headers=eng))

    # 核准人不能核准自己送出的
    ok(client.put(f"/api/groups/{g['id']}", headers=admin, json={"name": "品保", "member_ids": [uid(client, qa), uid(client, eng)]}))
    assert client.post(f"{U}/approve", headers=eng, json={}).status_code == 403
    x = ok(client.post(f"{U}/approve", headers=qa, json={"note": "效果確認 OK"}))
    assert x["status"] == "closed" and x["closed_by"] == "Qa" and x["closing_note"] == "效果確認 OK"
    assert client.post(f"{U}/actions", headers=eng, json={"text": "x"}).status_code == 409
    assert [lg["kind"] for lg in x["logs"]].count("reject") == 1

    # 結案後仍可補登求償
    cid = x["costs"][0]["id"]
    x = ok(client.patch(f"{U}/costs/{cid}", headers=eng, json={"recoverable": True, "recovered_amount": 6000}))
    assert x["cost_totals"]["recoverable"] == 12000 and x["cost_totals"]["recovered"] == 6000

    # 重新開啟（管理員）
    assert client.post(f"{U}/reopen", headers=eng, json={"reason": "x"}).status_code == 403
    assert ok(client.post(f"{U}/reopen", headers=admin, json={"reason": "客戶再次反應"}))["status"] == "verify"

    # 8D 報告 PDF
    r = client.get(f"{U}/report.pdf", headers=vw)
    assert r.status_code == 200 and r.content[:4] == b"%PDF"


# ---------------------------------------------------------------- 廠商 8D（選填）


def test_inspection_vendor_portal(client, admin, make_user):
    from tests.p3_helpers import upload

    eng = make_user("eng")
    qc = make_user("qc")
    ok(client.post("/api/vendors", headers=admin, json={"code": "V-DC", "name": "大成機械", "email": "qa@dacheng.example"}), 201)
    shaft = upload(client, eng, "RSH320AB0000", "傳動軸", "model_3d")
    ok(client.post(f"/api/documents/{shaft['id']}/release", headers=admin))
    body = {"document_id": shaft["id"], "supplier": "大成機械", "lot_no": "L2612-01", "quantity": 50, "sample_size": 3,
            "items": with_values([[20.0, 19.99, 19.97], [120.0, 120.02, 120.05], ["ok", "ok", "ok"]])}
    ins = ok(client.post("/api/inspections", headers=qc, json=body), 201)
    assert client.get(f"{Q}/source/draft", headers=qc, params={"type": "inspection", "id": ins["id"]}).status_code == 422  # 尚未判定
    ok(client.post(f"/api/inspections/{ins['id']}/complete", headers=qc, json={"result": "fail", "disposition": "軸徑偏小"}))
    x = ok(client.post(f"{Q}/issues/from-source", headers=qc, json={"source_type": "inspection", "source_id": ins["id"]}))
    assert x["vendor"]["name"] == "大成機械" and x["responsibility"] == "vendor" and x["lot_no"] == "L2612-01" and x["qty_affected"] == 50
    assert ITEMS[0]["characteristic"] in x["description"] and "19.97" in x["description"]
    qid = x["id"]
    U = f"{Q}/issues/{qid}"

    # 責任改內部時不能請廠商
    ok(client.patch(U, headers=qc, json={"responsibility": "internal"}))
    assert client.post(f"{U}/vendor/request", headers=qc, json={}).status_code == 409
    assert client.patch(U, headers=qc, json={"responsibility": "vendor", "vendor_id": None}).status_code == 422
    ok(client.patch(U, headers=qc, json={"responsibility": "vendor"}))
    x = ok(client.post(f"{U}/vendor/request", headers=qc, json={"days": 10}))
    link = x["vendor_link"]
    assert link["state"] == "active" and x["vendor_status"] == "requested" and link["expires_on"]
    token = link["url"].rsplit("/", 1)[1]

    client.cookies.clear()
    pv = ok(client.get(f"/api/public/qi/{token}"))
    assert pv["number"] == x["number"] and pv["can_reply"] and pv["vendor"] == "大成機械" and "軸徑" in pv["description"]
    assert client.get("/api/public/qi/nope").status_code == 404
    assert client.post(f"/api/public/qi/{token}", json={"root_cause": "x", "corrective": ""}).status_code == 422
    assert client.post(f"/api/public/qi/{token}", json={"root_cause": "x", "corrective": "y"}).status_code == 422  # 沒填姓名
    pv = ok(client.post(f"/api/public/qi/{token}/files", files={"file": ("改善.jpg", jpg(), "image/jpeg")}))
    assert pv["files"][-1]["from_vendor"]
    assert client.get(f"/api/public/qi/{token}/files/{pv['files'][-1]['id']}").status_code == 200
    pv = ok(client.post(f"/api/public/qi/{token}", json={"root_cause": "研磨量設定錯", "corrective": "研磨程式加量測回饋", "contact": "王課長"}))
    assert pv["status"] == "replied" and not pv["can_reply"]
    assert client.post(f"/api/public/qi/{token}", json={"root_cause": "x", "corrective": "y", "contact": "z"}).status_code == 409

    assert any("廠商已回覆" in t for t in notes(client, qc))
    assert ok(client.get("/api/dashboard/me", headers=qc))["counts"]["quality_vendor_replied"] == 1
    assert client.post(f"{U}/vendor/reject", headers=qc, json={"reason": ""}).status_code == 422
    x = ok(client.post(f"{U}/vendor/reject", headers=qc, json={"reason": "請附研磨程式修改前後比對"}))
    assert x["vendor_status"] == "rejected"
    client.cookies.clear()
    pv = ok(client.get(f"/api/public/qi/{token}"))
    assert pv["can_reply"] and pv["reject_reason"] == "請附研磨程式修改前後比對" and pv["reply"]["contact"] == "王課長"
    ok(client.post(f"/api/public/qi/{token}", json={"root_cause": "研磨量設定錯", "corrective": "研磨程式加量測回饋",
                                                   "preventive": "首件全檢", "contact": "王課長"}))
    x = ok(client.post(f"{U}/vendor/accept", headers=qc))
    assert x["vendor_status"] == "accepted" and x["root_cause"] == "研磨量設定錯" and x["preventive"] == "首件全檢"
    assert x["vendor_link"]["state"] == "none"
    assert client.get(f"/api/public/qi/{token}").status_code == 404

    # 過期
    ok(client.post(f"{U}/vendor/request", headers=qc, json={}))
    with SessionLocal() as db:
        q = db.get(QualityIssue, qid)
        q.portal_expires_at = q.portal_expires_at - timedelta(days=60)
        tok2 = q.portal_token
        db.commit()
    assert client.get(f"/api/public/qi/{tok2}").status_code == 410
    ok(client.post(f"{U}/vendor/revoke", headers=qc))
    assert client.get(f"/api/public/qi/{tok2}").status_code == 404

    # 廠商品質統計
    ok(client.post(f"{U}/costs", headers=qc, json={"kind": "scrap", "amount": 8000, "recoverable": True}))
    vs = ok(client.get(f"{Q}/vendors", headers=qc))
    v = vs[0]
    assert v["vendor"]["name"] == "大成機械" and v["count"] == 1 and v["requested"] == 1 and v["replied"] == 1
    assert v["reply_rate"] == 1 and v["recoverable"] == 8000 and v["avg_reply_days"] is not None


# ---------------------------------------------------------------- 輕微、手動、期限與提醒、統計、串接


def test_minor_manual_reminders_stats_and_links(client, admin, make_user):
    eng = make_user("eng")
    eng2 = make_user("eng2")
    vw = make_user("vw", role="viewer")
    top, worm, *_ = model(client, admin)
    assert client.post(f"{Q}/issues", headers=vw, json={"title": "x", "description": "y"}).status_code == 403
    assert client.post(f"{Q}/issues", headers=eng, json={"title": "x"}).status_code == 422
    assert client.post(f"{Q}/issues", headers=eng, json={"title": "x", "description": "y", "severity": "x"}).status_code == 422
    assert client.post(f"{Q}/issues", headers=eng, json={"title": "x", "description": "y", "responsibility": "vendor"}).status_code == 422
    x = ok(client.post(f"{Q}/issues", headers=eng, json={"title": "蝸桿外觀刮傷", "description": "搬運時碰撞", "severity": "minor",
                                                          "category": "appearance", "document_id": worm["id"], "owner_id": uid(client, eng2)}))
    assert x["due_on"] == (T + timedelta(days=14)).isoformat() and not x["full"] and x["owner"]["name"] == "Eng2"
    assert any("指派給你" in t for t in notes(client, eng2))
    U = f"{Q}/issues/{x['id']}"
    assert client.post(f"{U}/advance", headers=eng).status_code == 409
    assert client.post(f"{U}/submit", headers=eng).status_code == 409
    assert client.post(f"{U}/close", headers=eng2).status_code == 422
    ok(client.patch(U, headers=eng2, json={"root_cause": "未加保護套", "corrective": "補漆並加保護套"}))
    assert client.patch(U, headers=eng2, json={"severity": "major"}).status_code == 200  # eng2 是工程師
    x = ok(client.get(U, headers=eng))
    assert x["full"] and x["due_on"] == (T + timedelta(days=30)).isoformat()
    assert client.post(f"{U}/close", headers=eng2).status_code == 409
    ok(client.patch(U, headers=eng2, json={"severity": "minor"}))
    x = ok(client.post(f"{U}/close", headers=eng2))
    assert x["status"] == "closed"

    # 第二件同文件同類別 → 重複發生；逾期提醒一天一次
    y = ok(client.post(f"{Q}/issues", headers=eng, json={"title": "蝸桿外觀刮傷（再發）", "description": "包裝不良", "severity": "minor",
                                                          "category": "appearance", "document_id": worm["id"],
                                                          "due_on": (T - timedelta(days=1)).isoformat()}))
    assert y["overdue"]
    with SessionLocal() as db:
        assert qs.send_reminders(db)["quality_overdue"] == 1
        db.commit()
        assert qs.send_reminders(db)["quality_overdue"] == 0
        db.commit()
    assert any("品質異常逾期" in t for t in notes(client, eng))
    assert [i["number"] for i in ok(client.get(f"{Q}/issues", headers=vw, params={"overdue": True}))] == [y["number"]]
    assert len(ok(client.get(f"{Q}/issues", headers=vw, params={"document_id": worm["id"]}))) == 2
    assert len(ok(client.get(f"{Q}/issues", headers=vw, params={"status": "open"}))) == 1
    assert len(ok(client.get(f"{Q}/issues", headers=vw, params={"q": "再發"}))) == 1

    st = ok(client.get(f"{Q}/stats", headers=vw))
    assert st["total"] == 2 and st["open"] == 1 and st["closed"] == 1 and st["overdue"] == 1
    rep = st["repeats"][0]
    assert rep["kind"] == "document" and rep["count"] == 2 and rep["category_label"] == "外觀"
    assert ok(client.get(f"{Q}/stats", headers=vw, params={"since": (T + timedelta(days=1)).isoformat()}))["total"] == 0

    # 轉 ECR、經驗教訓、DFMEA 關聯
    Y = f"{Q}/issues/{y['id']}"
    assert client.post(f"{Y}/ecr", headers=vw).status_code == 403
    ecr = ok(client.post(f"{Y}/ecr", headers=eng))
    assert ecr["number"] and client.post(f"{Y}/ecr", headers=eng).status_code == 409
    assert ok(client.get(Y, headers=eng))["ecr"]["number"] == ecr["number"]
    dr = ok(client.get("/api/lessons/draft", headers=eng, params={"source_type": "quality_issue", "source_id": y["id"]}))
    assert dr["source_label"] == y["number"] and dr["document_ids"] == [worm["id"]]
    les = ok(client.post("/api/lessons", headers=eng, json={k: dr[k] for k in ("title", "problem", "cause", "severity", "tags", "doc_types",
                                                                               "project_id", "document_ids", "source_type", "source_id",
                                                                               "source_label")} | {"recommendation": "加保護套"}), 201)
    assert ok(client.get(Y, headers=eng))["lesson"]["id"] == les["id"]
    assert ok(client.get(f"{Y}/fmea-rows", headers=eng)) == []
    assert client.put(f"{Y}/fmea", headers=eng, json={"row_id": 9999}).status_code == 422

    # 作廢
    assert client.post(f"{Y}/cancel", headers=eng, json={"reason": ""}).status_code == 422
    assert ok(client.post(f"{Y}/cancel", headers=eng, json={"reason": "重複開單"}))["status"] == "cancelled"
    assert client.patch(Y, headers=eng, json={"title": "x"}).status_code == 409

    # Excel
    wb = load_workbook(io.BytesIO(client.get(f"{Q}/export.xlsx", headers=vw).content))
    assert wb.sheetnames == ["品質異常", "損失成本", "廠商品質"] and wb["品質異常"].max_row == 3


# ---------------------------------------------------------------- 其他來源、計數、查詢數


def test_other_sources_counts_and_queries(client, admin, make_user):
    eng = make_user("eng")
    top, worm, *_ = model(client, admin)
    m = machine(client, eng, "RT-201", top, T - timedelta(days=30))

    # 服務工單：照片一併帶入
    o = ok(client.post("/api/service/orders", headers=eng, json={"serial": "RT-201", "type": "repair", "problem": "分度不準"}))
    ok(client.post(f"/api/service/orders/{o['id']}/photos", headers=eng, files={"file": ("a.jpg", jpg(), "image/jpeg")}))
    x = ok(client.post(f"{Q}/issues/from-source", headers=eng, json={"source_type": "service_order", "source_id": o["id"]}))
    assert "分度不準" in x["description"] and x["machine"]["serial"] == "RT-201" and len(x["files"]) == 1 and x["category"] == "function"
    assert client.get(x["files"][0]["url"], headers=eng).status_code == 200

    # 現場回報
    vers = ok(client.get(f"/api/documents/{worm['id']}/versions", headers=admin))
    client.cookies.clear()
    r = ok(client.post(f"/api/qr/{vers[-1]['qr_token']}/reports", data={"category": "dimension", "description": "蝸桿背隙過大", "name": "陳師傅",
                                                                                   "contact": "0912-345678"},
                       files={"photos": ("p.jpg", jpg(), "image/jpeg")}), 201)
    fr = next(f for f in (lambda v: v["items"] if isinstance(v, dict) else v)(ok(client.get("/api/field-reports", headers=eng)))
              if f["number"] == r["number"])
    x2 = ok(client.post(f"{Q}/issues/from-source", headers=eng, json={"source_type": "field_report", "source_id": fr["id"],
                                                                        "data": {"severity": "critical"}}))
    assert x2["severity"] == "critical" and x2["document"]["id"] == worm["id"] and len(x2["files"]) == 1
    assert x2["due_on"] == (T + timedelta(days=7)).isoformat()

    # 試作問題（A 級 → 嚴重）
    b = ok(client.post("/api/prototypes", headers=eng, json={"code": "PT-01", "name": "樣機", "top_document_id": top["id"]}), 201)
    pi = ok(client.post(f"/api/prototypes/{b['id']}/issues", headers=eng, json={"title": "蝸桿干涉", "description": "組裝干涉",
                                                                                   "severity": "A"}), 201)
    x3 = ok(client.post(f"{Q}/issues/from-source", headers=eng, json={"source_type": "prototype_issue", "source_id": pi["id"]}))
    assert x3["severity"] == "critical" and x3["source"]["number"] == pi["number"]
    assert client.post(f"{Q}/issues/from-source", headers=eng, json={"source_type": "x", "source_id": 1}).status_code == 422
    assert client.post(f"{Q}/issues/from-source", headers=eng, json={"source_type": "service_order", "source_id": 9999}).status_code == 404

    c = ok(client.get("/api/dashboard/me", headers=eng))["counts"]
    assert c["quality_mine"] == 3 and c["quality_to_approve"] == 0

    # 作廢後可以重新開單
    ok(client.post(f"{Q}/issues/{x['id']}/cancel", headers=eng, json={"reason": "誤開"}))
    ok(client.post(f"{Q}/issues/from-source", headers=eng, json={"source_type": "service_order", "source_id": o["id"]}))

    # 清單查詢數不隨單數增加
    qc = perf_bench.QueryCounter(engine)
    try:
        with qc.capture():
            ok(client.get(f"{Q}/issues", headers=eng))
        n1 = len(qc.items)
        for i in range(5):
            ok(client.post(f"{Q}/issues", headers=eng, json={"title": f"手動 {i}", "description": "d", "machine_id": m["id"],
                                                              "document_id": worm["id"]}))
        qc.items.clear()
        with qc.capture():
            ok(client.get(f"{Q}/issues", headers=eng))
        assert len(qc.items) <= n1 + 1
    finally:
        qc.close()


def test_tables_and_flow_constants():
    from sqlalchemy import inspect as sa_inspect

    assert "quality_issues" in sa_inspect(engine).get_table_names()
    assert set(qs.FLOW) <= set(qs.STATUS) and FT

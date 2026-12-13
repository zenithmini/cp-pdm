"""P40：DFMEA 設計失效模式與影響分析。"""

import io
from datetime import timedelta

import pytest
from openpyxl import load_workbook

from app.services import reports
from app.services.fmea import action_priority, rpn
from tests.bom_helpers import put_bom
from tests.p3_helpers import submit
from tests.test_lessons import ok, upload
from tests.test_workflow_p11 import three_steps


def row(**kw):
    base = {"item": "傳動軸：傳遞扭矩", "failure_mode": "疲勞斷裂", "effect": "輸送機停機", "severity": 9, "cause": "鍵槽應力集中",
            "prevention": "依 JIS 鍵槽尺寸", "occurrence": 5, "detection_ctrl": "試作耐久測試", "detection": 6}
    return {**base, **kw}


def create(client, headers, doc_id, rows=None, **kw):
    return client.post("/api/fmeas", headers=headers, json={"document_id": doc_id, "title": "驅動組立 DFMEA", "rows": rows or [], **kw})


def uid(client, admin, username):
    return next(u["id"] for u in client.get("/api/users", headers=admin).json() if u["username"] == username)


@pytest.fixture
def setup(client, admin, make_user):
    u, p = three_steps(client, admin, make_user)
    u["viewer"] = make_user("view1", role="viewer")
    u["eng2"] = make_user("eng2")
    return u, p


def test_action_priority_table():
    assert action_priority(9, 5, 6) == "H" and action_priority(10, 8, 1) == "H"
    assert action_priority(9, 4, 1) == "M" and action_priority(9, 2, 5) == "M" and action_priority(9, 2, 2) == "L"
    assert action_priority(9, 1, 10) == "L"
    assert action_priority(7, 6, 1) == "M" and action_priority(8, 4, 7) == "H" and action_priority(7, 2, 3) == "L"
    assert action_priority(5, 8, 5) == "H" and action_priority(5, 6, 1) == "L" and action_priority(4, 4, 7) == "M"
    assert action_priority(3, 8, 7) == "M" and action_priority(2, 2, 1) == "L" and action_priority(3, 3, 1) == "L"
    assert action_priority(1, 10, 10) == "L" and action_priority(9, None, 5) == ""
    assert rpn(9, 5, 6) == 270 and rpn(9, None, 6) is None
    # 前端用同一張表：抽查與 lib/api.ts 的 fmeaAP 對照（tests 只檢查表格存在）
    from pathlib import Path

    ts = (Path(__file__).resolve().parents[2] / "frontend/src/lib/api.ts").read_text(encoding="utf-8")
    assert '[9, [[8, "HHHH"], [6, "HHHH"], [4, "HHHM"], [2, "HMLL"], [1, "LLLL"]]]' in ts


def test_create_edit_confirm_and_actions(client, admin, setup):
    u, p = setup
    eng, eng2 = u["eng"], u["eng2"]
    asm = upload(client, eng, "RSH320AA0000", doc_type="model_3d", project_id=p["id"])
    shaft = upload(client, eng, "RSH320AB0000", doc_type="model_3d", project_id=p["id"])
    seat = upload(client, eng, "RSH320AC0000", doc_type="model_3d", project_id=p["id"])
    ok(put_bom(client, eng, asm["id"], [{"find_no": "1", "number": "RSH320AB0000"}, {"find_no": "2", "number": "RSH320AC0000"}]))

    assert create(client, u["viewer"], asm["id"]).status_code == 403
    calc = upload(client, eng, "RSH320AD0000", doc_type="calculation")
    assert create(client, eng, calc["id"]).status_code == 422
    f = ok(create(client, eng, asm["id"], from_bom=True, team="王工程、李品保"), 201)
    assert f["number"].startswith("FM-") and f["status"] == "draft" and f["can_edit"]
    assert [r["item"] for r in f["rows"]] == ["主殼：", "主殼："] and f["rows"][0]["ap"] == ""
    assert f["rows"][1]["document"]["id"] == seat["id"]

    url = f"/api/fmeas/{f['id']}"
    assert client.put(url, headers=eng, json={"rows": [row(severity=11)]}).status_code == 422
    assert client.put(url, headers=eng, json={"rows": [row(failure_mode="")]}).status_code == 422
    r = client.put(url, headers=eng, json={"rows": [row(action="鍵槽加 R0.4 圓角", action_status="open")]})
    assert r.status_code == 422 and "負責人與期限" in r.json()["detail"]
    assert client.put(url, headers=eng2, json={"rows": [row()]}).status_code == 403
    rows = [row(), row(item="軸承座：支撐軸承", failure_mode="軸承座變形", severity=6, cause="肋板厚度不足", occurrence=3, detection=4,
                       document_id=seat["id"])]
    f = ok(client.put(url, headers=eng, json={"rows": rows}))
    assert [(r["ap"], r["rpn"]) for r in f["rows"]] == [("H", 270), ("L", 72)]
    assert f["counts"]["H"] == 1 and f["counts"]["open_h"] == 1 and f["counts"]["h_no_action"] == 1

    # H 沒有對策不能確認
    r = client.post(f"{url}/confirm", headers=eng)
    assert r.status_code == 422 and "AP＝H 沒有對策" in r.json()["detail"]
    due = (reports.today() + timedelta(days=10)).isoformat()
    rows[0].update(id=f["rows"][0]["id"], action="鍵槽加 R0.4 圓角並做疲勞計算", owner_id=uid(client, admin, "eng2"), due_date=due,
                   action_status="open")
    rows[1]["id"] = f["rows"][1]["id"]
    f = ok(client.put(url, headers=eng, json={"rows": rows}))
    notes = client.get("/api/notifications", headers=eng2).json()["items"]
    assert any(n["title"].startswith("DFMEA 對策指派") and "R0.4" in n["body"] for n in notes)
    f = ok(client.post(f"{url}/confirm", headers=eng))
    assert f["status"] == "active" and f["confirmed_by"]["display_name"] == "Eng" and f["can_reopen"] and not f["can_edit"]
    assert client.put(url, headers=eng, json={"title": "x"}).status_code == 409

    # 負責人更新對策：完成要寫措施，重新評分
    hrow = f["rows"][0]["id"]
    aurl = f"{url}/rows/{hrow}/action"
    assert client.put(aurl, headers=u["aa"], json={"action_status": "done"}).status_code == 403
    assert client.put(aurl, headers=eng2, json={"owner_id": uid(client, admin, "aa")}).status_code == 403
    r = client.put(aurl, headers=eng2, json={"action_status": "done"})
    assert r.status_code == 422 and "採取的措施" in r.json()["detail"]
    acts = ok(client.get("/api/fmeas/actions", headers=eng2))["items"]
    assert len(acts) == 1 and acts[0]["fmea"]["id"] == f["id"] and acts[0]["for_document"]["id"] == asm["id"]
    assert ok(client.get("/api/fmeas/actions", headers=eng))["items"] == []
    x = ok(client.put(aurl, headers=eng2, json={"action_status": "done", "action_taken": "已改 R0.4，疲勞安全係數 2.1",
                                                 "new_occurrence": 2}))
    xr = x["rows"][0]
    assert xr["action_status"] == "done" and xr["completed_at"] and xr["new_ap"] == "M" and xr["new_rpn"] == 9 * 2 * 6
    assert x["counts"]["open_h"] == 0 and x["status"] == "active"
    assert ok(client.get("/api/fmeas/actions", headers=eng2, params={"status": "done"}))["items"][0]["new_ap"] == "M"

    # 重新開啟、複製、匯出
    ok(client.post(f"{url}/reopen", headers=eng))
    c = ok(client.post(f"{url}/copy", headers=eng, json={"document_id": shaft["id"]}), 201)
    assert c["document"]["id"] == shaft["id"] and c["rows"][0]["action"].startswith("鍵槽") and c["rows"][0]["action_status"] == ""
    assert c["rows"][0]["owner"] is None and c["rows"][0]["new_ap"] == ""
    wb = load_workbook(io.BytesIO(client.get(f"{url}/export.xlsx", headers=eng).content))
    rws = list(wb["DFMEA"].iter_rows(values_only=True))
    assert rws[0][:4] == ("項目／功能", "失效模式", "失效影響", "S") and rws[1][9] == "H" and rws[1][20] == "M"

    # 轉成設計經驗
    dr = ok(client.get("/api/lessons/draft", headers=eng, params={"source_type": "fmea_row", "source_id": hrow}))
    assert dr["title"] == "傳動軸：傳遞扭矩：疲勞斷裂" and dr["cause"] == "鍵槽應力集中" and dr["severity"] == "critical"
    assert dr["recommendation"].startswith("已改 R0.4") and dr["source_label"].endswith("第1列") and dr["tags"] == ["DFMEA"]
    ls = ok(client.post("/api/lessons", headers=eng, json={**{k: dr[k] for k in ("title", "problem", "cause", "recommendation",
            "severity", "tags", "document_ids", "source_type", "source_id", "source_label")}}), 201)
    assert ls["source"]["type"] == "fmea_row" and ls["source"]["link"] == f"/fmeas/{f['id']}"
    assert ok(client.get(url, headers=eng))["rows"][0]["lesson"]["number"] == ls["number"]

    # 統計與清單
    st = ok(client.get("/api/fmeas/stats", headers=eng))
    assert st["fmeas"] == 2 and st["before"]["H"] == 2 and st["after"]["H"] == 1 and st["after"]["M"] == 1
    assert st["actions"]["done"] == 1 and {"cause": "鍵槽應力集中", "count": 2} in st["causes"]
    assert len(ok(client.get("/api/fmeas", headers=eng, params={"ap": "H"}))["items"]) == 2
    assert [x["id"] for x in ok(client.get("/api/fmeas", headers=eng, params={"ap": "open_h"}))["items"]] == [c["id"]]
    docf = ok(client.get(f"/api/documents/{seat['id']}/fmeas", headers=eng))
    assert {x["role"] for x in docf["items"]} == {"linked"}

    # 刪除：已確認的只有管理員
    ok(client.post(f"{url}/confirm", headers=eng))
    assert client.delete(url, headers=eng).status_code == 409
    assert client.delete(f"/api/fmeas/{c['id']}", headers=eng).status_code == 204
    audits = {a["action"] for a in client.get("/api/audit", headers=admin, params={"entity_type": "fmea"}).json()["items"]}
    assert {"fmea_create", "fmea_update", "fmea_confirm", "fmea_action", "fmea_reopen", "fmea_copy", "fmea_delete"} <= audits


def test_release_marks_review_impact_and_reminders(client, admin, setup):
    u, p = setup
    eng, eng2 = u["eng"], u["eng2"]
    asm = upload(client, eng, "RSH320AA0000", doc_type="model_3d", project_id=p["id"])
    seat = upload(client, eng, "RSH320AC0000", doc_type="model_3d", project_id=p["id"])
    yesterday = (reports.today() - timedelta(days=1)).isoformat()
    f = ok(create(client, eng, asm["id"], rows=[row(action="加圓角", action_status="open", owner_id=uid(client, admin, "eng2"),
                                                  due_date=yesterday, document_id=seat["id"])]), 201)
    ok(client.post(f"/api/fmeas/{f['id']}/confirm", headers=eng))

    # 分析對象以確認的版次發行：不需重新檢討；關聯文件發行：需要
    ok(client.post(f"/api/documents/{asm['id']}/release", headers=admin))
    assert ok(client.get(f"/api/fmeas/{f['id']}", headers=eng))["needs_review"] is False
    ok(client.post(f"/api/documents/{seat['id']}/release", headers=admin))
    x = ok(client.get(f"/api/fmeas/{f['id']}", headers=eng))
    assert x["needs_review"] and x["can_confirm"]
    notes = client.get("/api/notifications", headers=eng).json()["items"]
    assert any(n["title"] == f"DFMEA 需重新檢討：{f['number']}" for n in notes)
    assert [y["id"] for y in ok(client.get("/api/fmeas", headers=eng, params={"needs_review": True}))["items"]] == [f["id"]]
    x = ok(client.post(f"/api/fmeas/{f['id']}/confirm", headers=eng))
    assert x["needs_review"] is False

    # 影響分析
    imp = ok(client.post("/api/impact", headers=eng, json={"document_ids": [seat["id"]]}))
    assert imp["fmeas"][0]["number"] == f["number"] and imp["fmeas"][0]["role_label"] == "對策關聯文件" and imp["summary"]["fmeas"] == 1
    wb = load_workbook(io.BytesIO(client.get(f"/api/documents/{seat['id']}/impact.xlsx", headers=eng).content))
    assert list(wb["DFMEA"].iter_rows(values_only=True))[1][1] == f["number"]

    # 逾期提醒（同一天不重複）
    r1 = ok(client.post("/api/system/deliverable-reminders", headers=admin))
    assert r1["fmea_overdue"] == 1
    assert ok(client.post("/api/system/deliverable-reminders", headers=admin))["fmea_overdue"] == 0
    assert any(n["title"].startswith("DFMEA 對策逾期") for n in client.get("/api/notifications", headers=eng2).json()["items"])
    od = ok(client.get("/api/fmeas/actions", headers=eng, params={"owner": "", "overdue": True}))["items"]
    assert len(od) == 1 and od[0]["overdue_days"] == 1
    wb = load_workbook(io.BytesIO(client.get("/api/fmeas/actions.xlsx", headers=eng).content))
    assert list(wb.active.iter_rows(values_only=True))[1][0] == f["number"]


def test_submit_guard_and_settings(client, admin, setup):
    u, p = setup
    eng = u["eng"]
    d = upload(client, eng, "RSH320AB0000", doc_type="model_3d", project_id=p["id"])
    ok(create(client, eng, d["id"], rows=[row()]), 201)
    ok(submit(client, eng, d["id"]), 201)  # 預設不檢查
    d2 = upload(client, eng, "RSH320AC0000", doc_type="model_3d", project_id=p["id"])
    f2 = ok(create(client, eng, d2["id"], rows=[row()]), 201)
    cfg = ok(client.get("/api/fmeas/settings", headers=eng))
    assert cfg["require_action"] and not cfg["submit_check"] and len(cfg["criteria"]["S"]) == 10
    assert client.put("/api/fmeas/settings", headers=eng, json={}).status_code == 403
    bad = {**cfg, "criteria": {**cfg["criteria"], "S": ["x"]}}
    assert client.put("/api/fmeas/settings", headers=admin, json=bad).status_code == 422
    ok(client.put("/api/fmeas/settings", headers=admin, json={**cfg, "submit_check": True}))
    pre = ok(client.get("/api/fmeas/precheck", headers=eng, params={"document_ids": [d2["id"]]}))
    assert pre["blocked"] and pre["items"][0]["number"] == f2["number"]
    r = submit(client, eng, d2["id"])
    assert r.status_code == 422 and "DFMEA" in r.json()["detail"] and f2["number"] in r.json()["detail"]
    # 不採取並寫原因也算有對策
    rid = f2["rows"][0]["id"]
    ok(client.put(f"/api/fmeas/{f2['id']}/rows/{rid}/action", headers=eng, json={"action_status": "cancelled",
                                                                                 "action_taken": "沿用已量產三年的同規格軸，無失效紀錄"}))
    ok(submit(client, eng, d2["id"]), 201)
    # 關掉確認時的對策要求
    d3 = upload(client, eng, "RSH320AE0000", doc_type="model_3d", project_id=p["id"])
    f3 = ok(create(client, eng, d3["id"], rows=[row()]), 201)
    assert client.post(f"/api/fmeas/{f3['id']}/confirm", headers=eng).status_code == 422
    ok(client.put("/api/fmeas/settings", headers=admin, json={**cfg, "require_action": False}))
    ok(client.post(f"/api/fmeas/{f3['id']}/confirm", headers=eng))
    assert ok(client.post("/api/fmeas/ap", headers=eng, json={"severity": 9, "occurrence": 5, "detection": 6})) == {"ap": "H", "rpn": 270}


def test_migration_downgrade():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0032")
    names = set(inspect(engine).get_table_names())
    assert "fmeas" not in names and "fmea_rows" not in names
    command.upgrade(cfg, "head")
    assert {"fmeas", "fmea_rows"} <= set(inspect(engine).get_table_names())

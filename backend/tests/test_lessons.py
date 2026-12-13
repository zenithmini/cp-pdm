"""P32：設計經驗庫與送審檢查表。"""

import io

import pytest
from openpyxl import load_workbook

from tests.p3_helpers import submit
from tests.test_field_reports import release as fr_release
from tests.test_field_reports import report, token_of
from tests.test_workflow_p11 import _decide, three_steps


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json()


def upload(client, headers, number, doc_type="drawing_2d", **extra):
    data = {"title": "主殼", "doc_type": doc_type, "doc_number": number, **{k: str(v) for k, v in extra.items()}}
    return ok(client.post("/api/documents", headers=headers, data=data, files={"file": ("a.pdf", f"{number}".encode())}), 201)


def lesson(client, headers, **kw):
    return client.post("/api/lessons", headers=headers, json={"title": "孔位要對現場螺栓", "problem": "孔位不符", "recommendation": "出圖前核對", **kw})


def checklist(client, headers, **kw):
    return ok(client.post("/api/checklists", headers=headers, json={"name": "2D 出圖檢查", "items": ["標題欄完整", "尺寸公差", "材質"], **kw}), 201)


def for_submit(client, headers, *docs):
    return client.get("/api/lessons/for-submit", headers=headers, params={"document_ids": ",".join(str(d["id"]) for d in docs)}).json()


@pytest.fixture
def setup(client, admin, make_user):
    u, p = three_steps(client, admin, make_user)
    u["viewer"] = make_user("view1", role="viewer")
    u["eng2"] = make_user("eng2")
    return u, p


def test_lesson_crud_and_permissions(client, admin, setup):
    u, p = setup
    eng = u["eng"]
    d = upload(client, eng, "RSH320AB0000")
    assert lesson(client, u["viewer"]).status_code == 403
    assert lesson(client, eng, title="").status_code == 422
    assert lesson(client, eng, problem="", recommendation="").status_code == 422
    assert lesson(client, eng, doc_types=["xx"]).status_code == 422
    x = ok(lesson(client, eng, severity="critical", tags=["孔位", "孔位", " 現場 "], doc_types=["drawing_2d"], document_ids=[d["id"]]), 201)
    assert x["number"].startswith("LS-") and x["tags"] == ["孔位", "現場"] and x["documents"][0]["id"] == d["id"]
    assert x["scope"] == "2D 圖面" and x["can_edit"] and x["source"]["type"] == "manual"
    assert client.put(f"/api/lessons/{x['id']}", headers=u["eng2"], json={"title": "x"}).status_code == 403
    r = ok(client.put(f"/api/lessons/{x['id']}", headers=admin, json={"cause": "沒有現場資料", "project_id": p["id"]}))
    assert r["cause"] == "沒有現場資料" and r["project"]["code"] == p["code"] and r["title"] == "孔位要對現場螺栓"
    assert ok(client.get("/api/lessons/tags", headers=eng)) == ["孔位", "現場"]

    ok(lesson(client, u["eng2"], title="型錄要附版本", severity="info", tags=["型錄"]), 201)
    page = client.get("/api/lessons", headers=eng).json()
    assert page["total"] == 2 and page["counts"] == {"info": 1, "important": 0, "critical": 1}
    assert client.get("/api/lessons", headers=eng, params={"tag": "型錄"}).json()["total"] == 1
    assert client.get("/api/lessons", headers=eng, params={"q": "螺栓"}).json()["total"] == 1
    assert client.get("/api/lessons", headers=eng, params={"severity": "critical"}).json()["total"] == 1
    assert client.get("/api/lessons", headers=eng, params={"document_id": d["id"]}).json()["total"] == 1
    assert [x["linked"] for x in client.get(f"/api/documents/{d['id']}/lessons", headers=eng).json()] == [True]

    # 封存：清單預設不出現、文件頁不出現
    assert client.post(f"/api/lessons/{x['id']}/archive", headers=u["eng2"]).status_code == 403
    ok(client.post(f"/api/lessons/{x['id']}/archive", headers=eng))
    assert client.post(f"/api/lessons/{x['id']}/archive", headers=eng).status_code == 409
    assert client.get("/api/lessons", headers=eng).json()["total"] == 1
    assert client.get("/api/lessons", headers=eng, params={"status": "archived"}).json()["total"] == 1
    assert client.get("/api/lessons", headers=eng, params={"status": "all"}).json()["total"] >= 1
    assert client.get(f"/api/documents/{d['id']}/lessons", headers=eng).json() == []
    ok(client.post(f"/api/lessons/{x['id']}/restore", headers=eng))

    wb = load_workbook(io.BytesIO(client.get("/api/lessons/export.xlsx", headers=eng).content))
    rows = list(wb.active.iter_rows(values_only=True))
    assert rows[0][:3] == ("編號", "標題", "嚴重度") and len(rows) == 3 and {r[2] for r in rows[1:]} == {"必看", "參考"}


def test_drafts_from_sources(client, admin, setup):
    u, p = setup
    eng = u["eng"]
    d = upload(client, eng, "RSH320AB0000", project_id=p["id"])
    fr_release(client, admin, d)
    ok(report(client, token_of(client, eng, d)), 201)
    fr = client.get("/api/field-reports", headers=eng).json()["items"][0]
    dr = ok(client.get("/api/lessons/draft", headers=eng, params={"source_type": "field_report", "source_id": fr["id"]}))
    assert dr["problem"] == "孔位與現場螺栓不符" and dr["document_ids"] == [d["id"]] and dr["tags"] == ["尺寸問題"]
    assert dr["source_label"] == fr["number"] and dr["project_id"] == p["id"] and "RSH320AB0000" in dr["title"]
    x = ok(client.post("/api/lessons", headers=eng, json={**{k: dr[k] for k in ("title", "problem", "cause", "recommendation", "severity",
                       "tags", "doc_types", "project_id", "document_ids", "source_type", "source_id", "source_label")}, "recommendation": "核對"}), 201)
    assert x["source"]["link"] == f"/field-reports/{fr['id']}"
    assert client.get("/api/lessons/draft", headers=u["viewer"], params={"source_type": "ecr", "source_id": 1}).status_code == 403

    ecr = ok(client.post("/api/changes/ecr", headers=eng, json={"title": "主殼開孔修正", "reason": "組裝干涉", "description": "孔偏 2mm",
                                                                "document_ids": [d["id"]]}), 201)
    dr = ok(client.get("/api/lessons/draft", headers=eng, params={"source_type": "ecr", "source_id": ecr["id"]}))
    assert dr["title"] == "主殼開孔修正" and dr["cause"] == "組裝干涉" and dr["problem"] == "孔偏 2mm" and dr["source_label"] == ecr["number"]

    from tests.test_submittals import new, uid
    from tests.test_submittals import submit as vsubmit
    from tests.test_submittals import token_of as stoken
    from tests.test_transmittals import recipient

    rcp = recipient(client, eng)
    s = new(client, eng, rcp, uid(client, admin, "eng"))
    assert client.get("/api/lessons/draft", headers=eng, params={"source_type": "submittal", "source_id": s["id"]}).status_code == 422
    vsubmit(client, stoken(s))
    rd = client.get(f"/api/submittals/{s['id']}", headers=eng).json()["rounds"][0]
    ok(client.post(f"/api/submittals/rounds/{rd['id']}/decision", headers=eng, data={"code": "C", "comment": "焊道符號不足"}))
    dr = ok(client.get("/api/lessons/draft", headers=eng, params={"source_type": "submittal", "source_id": s["id"]}))
    assert dr["problem"] == "焊道符號不足" and dr["source_label"].endswith("第1次（C）")
    assert client.get("/api/lessons/draft", headers=eng, params={"source_type": "x", "source_id": 1}).status_code == 422


def test_applicable_scope(client, admin, setup):
    u, p = setup
    eng = u["eng"]
    ok(client.put("/api/lessons/settings", headers=admin, json={"self_check": False}))  # P32 送審時勾選的作法
    parent = ok(client.post("/api/categories", headers=admin, json={"name": "機構"}), 201)
    child = ok(client.post("/api/categories", headers=admin, json={"name": "輸送機", "parent_id": parent["id"]}), 201)
    d2 = upload(client, eng, "RSH320AB0000", category_id=child["id"], project_id=p["id"])
    d3 = upload(client, eng, "RSH320AC0000", doc_type="model_3d")
    c_all = checklist(client, eng, name="通用", items=["檔名正確"])
    c_2d = checklist(client, eng, doc_types=["drawing_2d"])
    c_cat = checklist(client, eng, name="機構類", items=["重量"], category_id=parent["id"])
    ok(lesson(client, eng, title="無範圍不關聯"), 201)  # 沒有範圍也沒有關聯：不提示
    l_scope = ok(lesson(client, eng, title="專案經驗", project_id=p["id"], severity="important"), 201)
    l_info = ok(lesson(client, eng, title="3D 參考", doc_types=["model_3d"], severity="info"), 201)
    l_link = ok(lesson(client, eng, title="直接關聯", document_ids=[d3["id"]], severity="critical"), 201)

    a = for_submit(client, eng, d2)
    assert [g["name"] for g in a["checklists"]] == ["2D 出圖檢查", "機構類", "通用"]
    assert [x["title"] for x in a["lessons"]] == ["專案經驗"] and a["required"] == 3 + 1 + 1 + 1
    b = for_submit(client, eng, d3)
    assert [g["id"] for g in b["checklists"]] == [c_all["id"]]
    assert [(x["title"], x["required"]) for x in b["lessons"]] == [("直接關聯", True), ("3D 參考", False)]
    both = for_submit(client, eng, d2, d3)
    g_all = next(g for g in both["checklists"] if g["id"] == c_all["id"])
    assert g_all["documents"] == ["RSH320AB0000", "RSH320AC0000"] and len(both["lessons"]) == 3

    # 停用檢查表、門檻改為 info、停用功能
    ok(client.put(f"/api/checklists/{c_cat['id']}", headers=eng, json={"name": "機構類", "items": ["重量"], "is_active": False,
                                                                      "category_id": parent["id"]}))
    assert c_cat["id"] not in [g["id"] for g in for_submit(client, eng, d2)["checklists"]]
    ok(client.put("/api/lessons/settings", headers=admin, json={"lesson_min_severity": "info", "self_check": False}))
    assert all(x["required"] for x in for_submit(client, eng, d3)["lessons"])
    assert client.put("/api/lessons/settings", headers=eng, json={}).status_code == 403
    ok(client.put("/api/lessons/settings", headers=admin, json={"enabled": False}))
    assert for_submit(client, eng, d2)["checklists"] == []
    assert l_scope and l_info and l_link and c_2d


def test_submit_guard_and_snapshot(client, admin, setup):
    u, p = setup
    eng = u["eng"]
    ok(client.put("/api/lessons/settings", headers=admin, json={"self_check": False}))  # P32 送審時勾選的作法
    d = upload(client, eng, "RSH320AB0000", project_id=p["id"])
    cl = checklist(client, eng)
    crit = ok(lesson(client, eng, severity="critical", document_ids=[d["id"]]), 201)
    ok(lesson(client, eng, title="參考就好", severity="info", document_ids=[d["id"]]), 201)
    keys = [f"c:{i['id']}" for i in cl["items"]]
    r = submit(client, eng, d["id"], checklist_confirmed=keys)
    assert r.status_code == 422 and "1 項未勾選" in r.json()["detail"]
    assert submit(client, eng, d["id"]).status_code == 422
    rv = ok(submit(client, eng, d["id"], checklist_confirmed=keys + [f"l:{crit['id']}"]), 201)
    snap = client.get(f"/api/reviews/{rv['id']}", headers=u["aa"]).json()["checklist"]
    assert snap["by"] == "Eng" and snap["missing"] == 0 and len(snap["items"]) == 5
    assert [i["checked"] for i in snap["items"]] == [True, True, True, True, False]
    assert snap["items"][3]["kind"] == "lesson" and snap["items"][4]["required"] is False
    assert snap["items"][3]["group"] == "設計經驗" and snap["items"][3]["text"].startswith(snap["items"][3]["number"] + " ")

    # 退回後重新送出：保留原本的勾選紀錄
    _decide(client, u["aa"], rv["id"])
    _decide(client, u["bb"], rv["id"])
    _decide(client, u["cc"], rv["id"], "return_submitter", "孔位要改")
    ok(client.post(f"/api/reviews/{rv['id']}/resubmit", headers=eng, json={"comment": ""}))
    assert client.get(f"/api/reviews/{rv['id']}", headers=eng).json()["checklist"]["items"][0]["checked"] is True

    # 檢查表被用過：刪除變成停用；沒用過的直接刪除
    assert ok(client.delete(f"/api/checklists/{cl['id']}", headers=eng))["result"] == "deactivated"
    other = checklist(client, eng, name="新的")
    assert ok(client.delete(f"/api/checklists/{other['id']}", headers=eng))["result"] == "deleted"
    assert [c["is_active"] for c in client.get("/api/checklists", headers=eng).json()] == [False]

    # 只提示：不勾也能送
    d2 = upload(client, eng, "RSH320AD0000", project_id=p["id"])
    ok(lesson(client, eng, title="只提示", severity="critical", document_ids=[d2["id"]]), 201)
    ok(client.put("/api/lessons/settings", headers=admin, json={"enforce": False, "self_check": False}))
    rv2 = ok(submit(client, eng, d2["id"]), 201)
    snap = client.get(f"/api/reviews/{rv2['id']}", headers=eng).json()["checklist"]
    assert snap["missing"] == 1 and snap["enforce"] is False
    # 沒有適用項目：不存快照
    d3 = upload(client, eng, "RSH320AE0000", project_id=p["id"])
    assert ok(submit(client, eng, d3["id"]), 201)["checklist"] is None


def test_migration_downgrade():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0025")
    names = set(inspect(engine).get_table_names())
    assert "lessons" not in names and "checklists" not in names
    assert "checklist" not in {c["name"] for c in inspect(engine).get_columns("review_requests")}
    command.upgrade(cfg, "head")
    assert {"lessons", "lesson_documents", "checklists", "checklist_items"} <= set(inspect(engine).get_table_names())

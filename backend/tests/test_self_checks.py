"""P39：圖面發行前逐份自檢表。"""

import io

import pytest
from openpyxl import load_workbook

from tests.bom_helpers import put_bom
from tests.p3_helpers import checkin, submit
from tests.test_lessons import ok, upload
from tests.test_workflow_p11 import _decide, three_steps

ITEMS = [
    {"text": "標題欄完整", "hint": "圖號、名稱、材質、比例"},
    {"text": "熱處理硬度標註", "hint": "標示硬度範圍與量測位置", "condition": "heat_treatment"},
    {"text": "表面處理標註", "condition": "surface_treatment"},
    {"text": "零件表與 BOM 一致", "condition": "assembly"},
    {"text": "圖框檢查問題已處理", "condition": "titleblock_issue"},
]


def checklist(client, headers, items=None, **kw):
    return ok(client.post("/api/checklists", headers=headers, json={"name": "2D 圖面送審", "doc_types": ["drawing_2d"],
                                                                     "items": items or ITEMS, **kw}), 201)


def sheet(client, headers, doc_id):
    return ok(client.get(f"/api/documents/{doc_id}/self-check", headers=headers))


def start(client, headers, doc_id):
    return ok(client.post(f"/api/documents/{doc_id}/self-check", headers=headers), 201)["self_check"]


def fill(client, headers, sc, result="ok", **override):
    rows = [{"id": i["id"], "result": override.get(i["text"], (result, ""))[0], "note": override.get(i["text"], (result, ""))[1]}
            for i in sc["items"]]
    return client.put(f"/api/self-checks/{sc['id']}", headers=headers, json={"items": rows})


def done(client, headers, sc):
    ok(fill(client, headers, sc))
    return ok(client.post(f"/api/self-checks/{sc['id']}/complete", headers=headers))


@pytest.fixture
def setup(client, admin, make_user):
    u, p = three_steps(client, admin, make_user)
    u["viewer"] = make_user("view1", role="viewer")
    return u, p


def test_items_conditions_and_fill(client, admin, setup):
    u, p = setup
    eng = u["eng"]
    cl = checklist(client, admin)
    assert [i["condition_label"] for i in cl["items"]][:2] == ["一律", "料號有熱處理"]
    assert client.post("/api/checklists", headers=admin, json={"name": "x", "items": [{"text": "a", "condition": "zz"}]}).status_code == 422
    shaft = upload(client, eng, "RSH320AB0000", project_id=p["id"])
    ok(client.post("/api/items", headers=admin, json={"number": "RSH320AB0000", "name": "傳動軸", "material": "S45C",
                                                       "heat_treatment": "調質 HRC28-32"}), 201)
    plain = upload(client, eng, "RSH320AC0000", project_id=p["id"])
    model = upload(client, eng, "RSH320AD0000", doc_type="model_3d", project_id=p["id"])

    s = sheet(client, eng, shaft["id"])
    assert s["enabled"] and s["state"] == "todo" and s["can_start"] and s["self_check"] is None
    assert [i["text"] for i in s["preview"]] == ["標題欄完整", "熱處理硬度標註"]
    assert s["preview"][1]["data"] == "料號熱處理：調質 HRC28-32" and s["preview"][1]["hint"] == "標示硬度範圍與量測位置"
    assert [i["text"] for i in sheet(client, eng, plain["id"])["preview"]] == ["標題欄完整"]
    m = sheet(client, eng, model["id"])
    assert m["applicable"] is False and m["state"] == "" and not m["can_start"]
    assert client.post(f"/api/documents/{model['id']}/self-check", headers=eng).status_code == 422

    # 檢視者不能開始或填寫
    assert client.post(f"/api/documents/{shaft['id']}/self-check", headers=u["viewer"]).status_code == 403
    sc = start(client, eng, shaft["id"])
    assert client.post(f"/api/documents/{shaft['id']}/self-check", headers=eng).status_code == 409
    assert sc["status"] == "draft" and sc["state"] == "draft" and sc["counts"]["blank"] == 2 and sc["can_edit"]
    assert sc["items"][1]["data"].startswith("料號熱處理")
    assert fill(client, u["viewer"], sc).status_code == 403

    # 不適用要寫原因；待修正或空白不能完成
    r = fill(client, eng, sc, 熱處理硬度標註=("na", ""))
    assert r.status_code == 422 and "原因" in r.json()["detail"]
    ok(fill(client, eng, sc, 熱處理硬度標註=("fix", "")))
    r = client.post(f"/api/self-checks/{sc['id']}/complete", headers=eng)
    assert r.status_code == 422 and "1 項待修正" in r.json()["detail"]
    x = ok(fill(client, eng, sc, 熱處理硬度標註=("na", "熱處理由協力廠出報告")))
    assert x["counts"] == {**x["counts"], "ok": 1, "na": 1, "fix": 0, "blank": 0}
    x = ok(client.post(f"/api/self-checks/{sc['id']}/complete", headers=eng))
    assert x["state"] == "done" and x["completed_by"]["display_name"] == "Eng" and x["can_reopen"] and not x["can_edit"]
    assert fill(client, eng, sc).status_code == 409
    x = ok(client.post(f"/api/self-checks/{sc['id']}/reopen", headers=eng))
    assert x["state"] == "draft" and x["items"][1]["note"] == "熱處理由協力廠出報告"
    ok(client.post(f"/api/self-checks/{sc['id']}/complete", headers=eng))

    # 組立：有 BOM 才出現；圖框檢查有問題才出現
    asm = upload(client, eng, "RSH320AA0000", project_id=p["id"])
    assert "零件表與 BOM 一致" not in [i["text"] for i in sheet(client, eng, asm["id"])["preview"]]
    ok(put_bom(client, eng, asm["id"], [{"find_no": "1", "number": "RSH320AB0000", "quantity": 2}]))
    pv = sheet(client, eng, asm["id"])["preview"]
    assert pv[-1]["text"] == "零件表與 BOM 一致" and pv[-1]["data"] == "BOM 1 行"

    from app.services import titleblock

    orig = titleblock.summary
    titleblock.summary = lambda v: {"status": "warning", "errors": 0, "warnings": 1, "messages": ["比例欄空白"], "stale": False,
                                    "ignored": False}
    try:
        pv = sheet(client, eng, plain["id"])["preview"]
        assert pv[-1]["text"] == "圖框檢查問題已處理" and pv[-1]["data"] == "圖框檢查：比例欄空白"
    finally:
        titleblock.summary = orig

    wb = load_workbook(io.BytesIO(client.get(f"/api/self-checks/{sc['id']}/export.xlsx", headers=eng).content))
    rows = list(wb["自檢表"].iter_rows(values_only=True))
    assert rows[0][:5] == ("分組", "項目", "說明", "目前資料", "判定") and rows[2][4] == "不適用"
    audits = [a["action"] for a in client.get("/api/audit", headers=admin, params={"entity_type": "self_check"}).json()["items"]]
    assert {"sc_start", "sc_save", "sc_complete", "sc_reopen"} <= set(audits)


def test_sync_after_new_version_and_checklist_change(client, admin, setup):
    u, p = setup
    eng = u["eng"]
    cl = checklist(client, admin, items=["標題欄完整", "尺寸公差"])
    d = upload(client, eng, "RSH320AB0000", project_id=p["id"])
    sc = start(client, eng, d["id"])
    done(client, eng, sc)

    checkin(client, eng, d["id"], b"v2")
    x = sheet(client, eng, d["id"])["self_check"]
    assert x["stale"] and x["needs_sync"] and x["state"] == "draft"
    assert client.put(f"/api/self-checks/{sc['id']}", headers=eng, json={"items": []}).status_code == 409
    x = ok(client.post(f"/api/self-checks/{sc['id']}/sync", headers=eng))
    assert not x["needs_sync"] and x["status"] == "draft" and [i["result"] for i in x["items"]] == ["ok", "ok"]
    assert x["version"]["label"] == x["latest_version"]["label"]
    ok(client.post(f"/api/self-checks/{sc['id']}/complete", headers=eng))

    # 檢查表新增項目：需要更新，新項目留白
    ok(client.put(f"/api/checklists/{cl['id']}", headers=admin, json={"name": "2D 圖面送審", "doc_types": ["drawing_2d"],
                                                                     "items": ["標題欄完整", "尺寸公差", {"text": "粗糙度符號"}]}))
    x = sheet(client, eng, d["id"])["self_check"]
    assert x["changed"] and not x["stale"] and x["state"] == "draft"
    x = ok(client.post(f"/api/self-checks/{sc['id']}/sync", headers=eng))
    assert [(i["text"], i["result"]) for i in x["items"]] == [("標題欄完整", "ok"), ("尺寸公差", "ok"), ("粗糙度符號", "")]
    assert client.post(f"/api/self-checks/{sc['id']}/complete", headers=eng).status_code == 422


def test_submit_guard_review_and_return(client, admin, setup):
    u, p = setup
    eng = u["eng"]
    checklist(client, admin, items=["標題欄完整", "尺寸公差"])
    d = upload(client, eng, "RSH320AB0000", project_id=p["id"])
    d2 = upload(client, eng, "RSH320AC0000", project_id=p["id"])
    pre = ok(client.get("/api/self-checks/precheck", headers=eng, params={"document_ids": [d["id"], d2["id"]]}))
    assert pre["enabled"] and pre["missing"] == 2 and pre["items"][0]["state"] == "todo"

    r = submit(client, eng, d["id"])
    assert r.status_code == 422 and "RSH320AB0000" in r.json()["detail"] and "尚未完成自檢" in r.json()["detail"]
    sc = start(client, eng, d["id"])
    done(client, eng, sc)
    r = submit(client, eng, d["id"], d2["id"])
    assert r.status_code == 422 and "1 份" in r.json()["detail"] and "RSH320AC0000" in r.json()["detail"]
    rv = ok(submit(client, eng, d["id"]), 201)
    assert rv["checklist"] is None  # 逐份自檢開啟時送審視窗不再列檢查表
    x = sheet(client, eng, d["id"])["self_check"]
    assert x["review"]["id"] == rv["id"]

    # 審核單上的自檢表；只有目前關卡審核人可以確認或打回
    card = ok(client.get(f"/api/reviews/{rv['id']}/self-checks", headers=u["aa"]))
    assert card["enabled"] and card["can_review"] and card["items"][0]["self_check"]["id"] == sc["id"]
    assert ok(client.get(f"/api/reviews/{rv['id']}/self-checks", headers=u["bb"]))["can_review"] is False
    item = x["items"][1]
    url = f"/api/self-checks/{sc['id']}/items/{item['id']}/review"
    assert client.post(url, headers=u["bb"], json={"status": "rejected", "note": "x"}).status_code == 403
    assert client.post(url, headers=u["aa"], json={"status": "rejected", "note": ""}).status_code == 422
    ok(client.post(f"/api/self-checks/{sc['id']}/items/{x['items'][0]['id']}/review", headers=u["aa"], json={"status": "accepted"}))
    y = ok(client.post(url, headers=u["aa"], json={"status": "rejected", "note": "軸承座公差未標"}))
    assert y["items"][1]["review_status"] == "rejected" and y["items"][1]["rejected_count"] == 1
    assert y["items"][0]["review_status"] == "accepted" and y["items"][1]["reviewed_by"]["display_name"] == "Aa"
    notes = client.get("/api/notifications", headers=eng).json()["items"]
    assert any(n["title"].startswith("自檢項目被打回") and "軸承座公差未標" in n["body"] for n in notes)

    # 退回送審人：打回的項目清空，必須重新完成才能重新送出
    _decide(client, u["aa"], rv["id"], "return_submitter", "公差要補")
    z = sheet(client, eng, d["id"])["self_check"]
    assert z["status"] == "draft" and z["state"] == "rejected" and z["items"][1]["result"] == "" and z["items"][0]["result"] == "ok"
    assert z["counts"]["rejected_open"] == 1
    r = client.post(f"/api/reviews/{rv['id']}/resubmit", headers=eng, json={"comment": ""})
    assert r.status_code == 422 and "尚未完成自檢" in r.json()["detail"]
    done(client, eng, z)
    ok(client.post(f"/api/reviews/{rv['id']}/resubmit", headers=eng, json={"comment": "公差已補"}))

    # 清單與統計
    rows = ok(client.get("/api/self-checks", headers=eng))["items"]
    assert {(r["document"]["full_number"], r["state"]) for r in rows} == {("RSH320AB0000", "done"), ("RSH320AC0000", "todo")}
    assert [r["document"]["full_number"] for r in ok(client.get("/api/self-checks", headers=eng, params={"status": "todo"}))["items"]] \
        == ["RSH320AC0000"]
    st = ok(client.get("/api/self-checks/stats", headers=eng))["items"]
    assert st[0]["text"] == "尺寸公差" and st[0]["rejected"] == 1 and st[0]["reject_rate"] == 100.0
    wb = load_workbook(io.BytesIO(client.get("/api/self-checks/stats.xlsx", headers=eng).content))
    assert list(wb.active.iter_rows(values_only=True))[1][:2] == ("2D 圖面送審", "尺寸公差")


def test_settings_enforce_and_off(client, admin, setup):
    u, p = setup
    eng = u["eng"]
    cl = checklist(client, admin, items=["標題欄完整"])
    d = upload(client, eng, "RSH320AB0000", project_id=p["id"])
    # 只提示：不擋
    ok(client.put("/api/lessons/settings", headers=admin, json={"enforce": False}))
    ok(submit(client, eng, d["id"]), 201)
    # 關閉逐份自檢：回到 P32 送審時勾選
    d2 = upload(client, eng, "RSH320AC0000", project_id=p["id"])
    ok(client.put("/api/lessons/settings", headers=admin, json={"self_check": False}))
    assert sheet(client, eng, d2["id"])["enabled"] is False
    assert ok(client.get("/api/self-checks/precheck", headers=eng, params={"document_ids": [d2["id"]]}))["items"] == []
    r = submit(client, eng, d2["id"])
    assert r.status_code == 422 and "未勾選" in r.json()["detail"]
    ok(submit(client, eng, d2["id"], checklist_confirmed=[f"c:{cl['items'][0]['id']}"]), 201)


def test_migration_downgrade():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0031")
    names = set(inspect(engine).get_table_names())
    assert "self_checks" not in names and "self_check_items" not in names
    assert "condition" not in {c["name"] for c in inspect(engine).get_columns("checklist_items")}
    command.upgrade(cfg, "head")
    assert {"self_checks", "self_check_items"} <= set(inspect(engine).get_table_names())

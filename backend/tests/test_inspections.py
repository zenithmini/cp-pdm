"""P37：試作與首件檢驗紀錄。"""

import io

from openpyxl import load_workbook

from tests.p3_helpers import upload


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json()


def notes(client, headers):
    n = ok(client.get("/api/notifications", headers=headers))
    return n["items"] if isinstance(n, dict) else n


ITEMS = [
    {"balloon": "1", "characteristic": "軸徑 φ20 h7", "nominal": 20, "upper_tol": 0, "lower_tol": -0.021, "unit": "mm",
     "instrument": "外徑分厘卡"},
    {"balloon": "2", "characteristic": "全長 120±0.1", "nominal": 120, "upper_tol": 0.1, "lower_tol": -0.1, "unit": "mm"},
    {"balloon": "", "characteristic": "外觀", "item_type": "attribute"},
]


def with_values(values):
    return [{**it, "values": v} for it, v in zip(ITEMS, values)]


def setup(client, admin, make_user):
    eng = make_user("eng")
    qc = make_user("qc")
    viewer = make_user("view", role="viewer")
    shaft = upload(client, eng, "RSH320AB0000", "傳動軸", "model_3d")
    ok(client.post(f"/api/documents/{shaft['id']}/release", headers=admin))
    return eng, qc, viewer, shaft


def new(client, headers, doc, **kw):
    body = {"document_id": doc["id"], "supplier": "大成機械", "lot_no": "L2612-01", "quantity": 50, "sample_size": 3, **kw}
    return ok(client.post("/api/inspections", headers=headers, json=body), 201)


def test_create_judge_and_permissions(client, admin, make_user):
    eng, qc, viewer, shaft = setup(client, admin, make_user)
    assert client.post("/api/inspections", headers=viewer, json={"document_id": shaft["id"]}).status_code == 403
    std = upload(client, eng, "STD-001", "螺栓規範", "standard")
    assert client.post("/api/inspections", headers=eng, json={"document_id": std["id"]}).status_code == 422
    assert client.post("/api/inspections", headers=eng, json={"document_id": shaft["id"], "sample_size": 11}).status_code == 422

    x = new(client, qc, shaft)
    assert x["number"] == f"QC-{x['id']:05d}" and x["revision"] == "00" and x["version_released"] is True
    assert x["inspector"]["display_name"] == "Qc" and x["status"] == "draft" and x["can_edit"] is True
    # 未發行文件：用目前版本並標示
    gear = upload(client, eng, "RSH320AC0000", "齒輪", "model_3d")
    assert new(client, eng, gear)["version_released"] is False

    # 判定：邊界值 OK、超差 NG、未填為未量
    body = {"items": with_values([[20.0, 19.979, 19.978], [120.1, None, 119.95], ["ok", "OK", "ng"]])}
    x = ok(client.put(f"/api/inspections/{x['id']}", headers=qc, json=body))
    it = x["items"]
    assert it[0]["marks"] == ["ok", "ok", "ng"] and it[0]["judge"] == "ng" and it[0]["min"] == 19.979
    assert it[1]["marks"] == ["ok", "pending", "ok"] and it[1]["judge"] == "pending"
    assert it[2]["marks"] == ["ok", "ok", "ng"] and it[2]["judge"] == "ng"
    assert x["summary"] == {"ok": 0, "ng": 2, "pending": 1, "total": 3, "suggested": ""}
    # 驗證輸入
    bad = [{"characteristic": "孔距", "nominal": None}]
    assert client.put(f"/api/inspections/{x['id']}", headers=qc, json={"items": bad}).status_code == 422
    bad = [{"characteristic": "孔距", "nominal": 50, "upper_tol": -0.1, "lower_tol": 0.1}]
    assert client.put(f"/api/inspections/{x['id']}", headers=qc, json={"items": bad}).status_code == 422
    bad = [{"characteristic": "外觀", "item_type": "attribute", "values": ["good"]}]
    assert client.put(f"/api/inspections/{x['id']}", headers=qc, json={"items": bad}).status_code == 422
    # 只有建立人、檢驗人、管理員可以改
    assert client.put(f"/api/inspections/{x['id']}", headers=eng, json={"lot_no": "x"}).status_code == 403
    assert ok(client.get(f"/api/inspections/{x['id']}", headers=viewer))["can_edit"] is False
    ok(client.put(f"/api/inspections/{x['id']}", headers=admin, json={"lot_no": "L2612-02"}))


def test_complete_ecr_and_lesson(client, admin, make_user):
    eng, qc, viewer, shaft = setup(client, admin, make_user)
    x = new(client, qc, shaft, items=with_values([[20.0, 19.99, 19.97], [120.0, None, 120.05], ["ok", "ok", "ok"]]))
    url = f"/api/inspections/{x['id']}"
    r = client.post(f"{url}/complete", headers=qc, json={"result": "fail", "disposition": "x"})
    assert r.status_code == 422 and "全長" in r.json()["detail"]
    x = ok(client.put(url, headers=qc, json={"items": with_values([[20.0, 19.99, 19.97], [120.0, 120.02, 120.05], ["ok", "ok", "ok"]])}))
    assert x["summary"]["suggested"] == "fail"
    assert client.post(f"{url}/complete", headers=qc, json={"result": "pass"}).status_code == 422
    assert client.post(f"{url}/complete", headers=qc, json={"result": "conditional", "disposition": " "}).status_code == 422
    assert client.post(f"{url}/complete", headers=eng, json={"result": "fail", "disposition": "x"}).status_code == 403
    assert client.post(f"{url}/ecr", headers=qc).status_code == 409  # 尚未完成

    x = ok(client.post(f"{url}/complete", headers=qc, json={"result": "fail", "disposition": "軸徑偏小，加工廠研磨量過多"}))
    assert x["status"] == "completed" and x["result"] == "fail" and x["completed_by"]["display_name"] == "Qc" and x["can_edit"] is False
    n = [m for m in notes(client, eng) if "檢驗不合格" in m["title"]]
    assert n and "#1 軸徑 φ20 h7" in n[0]["body"] and "19.97" in n[0]["body"] and n[0]["link"] == f"/inspections/{x['id']}"
    assert client.put(url, headers=qc, json={"lot_no": "x"}).status_code == 409

    # 轉 ECR
    assert client.post(f"{url}/ecr", headers=viewer).status_code == 403
    e = ok(client.post(f"{url}/ecr", headers=qc), 201)
    ecr = ok(client.get(f"/api/changes/ecr/{e['id']}", headers=eng))
    assert ecr["number"] == e["number"] and "19.97" in ecr["reason"] and "研磨量" in ecr["reason"]
    assert any(d["id"] == shaft["id"] for d in ecr["documents"])
    assert client.post(f"{url}/ecr", headers=qc).status_code == 409
    assert ok(client.get(url, headers=eng))["ecr"]["number"] == e["number"]

    # 轉設計經驗
    d = ok(client.get("/api/lessons/draft", headers=eng, params={"source_type": "inspection", "source_id": x["id"]}))
    assert "軸徑" in d["problem"] and d["recommendation"].startswith("軸徑偏小") and d["source_label"] == x["number"]
    lesson = ok(client.post("/api/lessons", headers=eng, json={**d, "category": "design"}), 201)
    assert lesson["source"]["link"] == f"/inspections/{x['id']}"

    # 重新開啟：建立人或管理員；ECR 保留
    assert client.post(f"{url}/reopen", headers=eng).status_code == 403
    x = ok(client.post(f"{url}/reopen", headers=qc))
    assert x["status"] == "draft" and x["result"] == "" and x["ecr"] is not None

    # 合格的不能轉 ECR
    y = new(client, qc, shaft, sample_size=1, items=with_values([[19.99], [120], ["ok"]]))
    y = ok(client.post(f"/api/inspections/{y['id']}/complete", headers=qc, json={"result": "pass"}))
    assert y["result"] == "pass"
    assert client.post(f"/api/inspections/{y['id']}/ecr", headers=qc).status_code == 409
    # 刪除：已完成的只有管理員
    assert client.delete(f"/api/inspections/{y['id']}", headers=qc).status_code == 409
    assert client.delete(f"/api/inspections/{y['id']}", headers=admin).status_code == 204


def test_template_document_and_pending(client, admin, make_user):
    eng, qc, viewer, shaft = setup(client, admin, make_user)
    asm = upload(client, eng, "RSH320AA0000", "輸送機組立", "drawing_2d")
    ok(client.post(f"/api/documents/{asm['id']}/release", headers=admin))

    pend = ok(client.get("/api/inspections/pending", headers=viewer))["items"]
    assert {p["doc_number"] for p in pend} == {"RSH320AB00", "RSH320AA00"} and pend[0]["draft"] is None
    t = ok(client.get(f"/api/documents/{shaft['id']}/inspections", headers=viewer))
    assert t["applicable"] and t["first_article_done"] is False and t["released_revision"] == "00" and t["items"] == []

    # 不合格的首件不算完成
    f = new(client, qc, shaft, sample_size=1, items=with_values([[19.9], [120], ["ok"]]))
    ok(client.post(f"/api/inspections/{f['id']}/complete", headers=qc, json={"result": "fail", "disposition": "軸徑偏小"}))
    assert len(ok(client.get("/api/inspections/pending", headers=viewer))["items"]) == 2
    t = ok(client.get(f"/api/documents/{shaft['id']}/inspections", headers=viewer))
    assert t["first_article_done"] is False and t["latest_result"] == "fail"

    x = new(client, qc, shaft, sample_size=2, items=with_values([[19.99, 19.99], [120, 120], ["ok", "ok"]]))
    assert next(p for p in ok(client.get("/api/inspections/pending", headers=viewer))["items"]
                if p["document_id"] == shaft["id"])["draft"]["number"] == x["number"]
    ok(client.post(f"/api/inspections/{x['id']}/complete", headers=qc, json={"result": "pass"}))
    pend = ok(client.get("/api/inspections/pending", headers=viewer))["items"]
    assert [p["doc_number"] for p in pend] == ["RSH320AA00"]
    t = ok(client.get(f"/api/documents/{shaft['id']}/inspections", headers=viewer))
    assert t["first_article_done"] is True and t["latest_result"] == "pass" and len(t["items"]) == 2

    # 試作檢驗不算首件
    new(client, qc, asm, kind="prototype")
    assert len(ok(client.get("/api/inspections/pending", headers=viewer))["items"]) == 1

    # 改版發行後又要首件；帶入上一次的項目（量測值清空）
    ok(client.post(f"/api/documents/{shaft['id']}/revise", headers=admin, json={"comment": "軸徑公差"}))
    ok(client.post(f"/api/documents/{shaft['id']}/release", headers=admin))
    assert "RSH320AB00" in [p["doc_number"] for p in ok(client.get("/api/inspections/pending", headers=viewer))["items"]]
    tpl = ok(client.get("/api/inspections/template", headers=qc, params={"document_id": shaft["id"]}))["items"]
    assert [i["characteristic"] for i in tpl] == ["軸徑 φ20 h7", "全長 120±0.1", "外觀"] and all(i["values"] == [] for i in tpl)
    y = new(client, qc, shaft, copy_last=True)
    assert y["revision"] == "01" and len(y["items"]) == 3 and y["items"][0]["nominal"] == 20
    assert y["summary"]["pending"] == 3 and y["items"][0]["values"] == [None, None, None]


def test_list_stats_and_export(client, admin, make_user):
    eng, qc, viewer, shaft = setup(client, admin, make_user)
    ok(client.post("/api/recipients", headers=eng, json={"name": "精密加工社", "contact": "陳先生", "email": "a@b.test"}), 201)
    a = new(client, qc, shaft, items=with_values([[20, 19.99, 19.97], [120, 120, 120], ["ok", "ok", "ok"]]))
    ok(client.post(f"/api/inspections/{a['id']}/complete", headers=qc, json={"result": "fail", "disposition": "軸徑偏小"}))
    b = new(client, eng, shaft, sample_size=1, items=with_values([[19.99], [120], ["ok"]]))
    ok(client.post(f"/api/inspections/{b['id']}/complete", headers=eng, json={"result": "pass"}))
    c = new(client, eng, shaft, supplier="精密加工社", kind="prototype")

    def nums(**params):
        return [x["number"] for x in ok(client.get("/api/inspections", headers=qc, params=params))["items"]]

    assert set(nums()) == {a["number"], b["number"], c["number"]}
    assert nums(result="fail") == [a["number"]]
    assert nums(result="draft") == [c["number"]]
    assert nums(kind="prototype") == [c["number"]]
    assert nums(mine=True) == [a["number"]]
    assert set(nums(supplier="大成機械")) == {a["number"], b["number"]}
    assert set(nums(q="RSH320AB")) == {a["number"], b["number"], c["number"]}

    st = ok(client.get("/api/inspections/suppliers", headers=viewer))
    row = st["items"][0]
    assert row == {"supplier": "大成機械", "total": 2, "pass": 1, "conditional": 0, "fail": 1, "pass_rate": 50.0}
    assert "精密加工社" in st["names"] and "大成機械" in st["names"]

    wb = load_workbook(io.BytesIO(client.get(f"/api/inspections/{a['id']}/export.xlsx", headers=viewer).content))
    assert wb.sheetnames == ["檢驗報告", "檢驗項目"]
    ws = wb["檢驗項目"]
    assert ws.max_row == 4 and ws.cell(row=1, column=14).value == "樣品 3" and ws.cell(row=2, column=15).value == "NG"
    assert ws.cell(row=4, column=12).value == "OK"
    wb = load_workbook(io.BytesIO(client.get("/api/inspections/export.xlsx", headers=viewer).content))
    assert wb.sheetnames == ["檢驗單"] and wb.active.max_row == 4


def test_migration_downgrade(client, admin):
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    doc = upload(client, admin, "RSH320AB0000", "傳動軸", "model_3d")
    ok(client.post("/api/inspections", headers=admin, json={"document_id": doc["id"]}), 201)
    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0029")
    assert "inspections" not in inspect(engine).get_table_names()
    command.upgrade(cfg, "head")
    assert {"inspections", "inspection_items"} <= set(inspect(engine).get_table_names())

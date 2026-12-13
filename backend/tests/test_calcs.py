"""P34：設計計算書。"""

import io

from openpyxl import load_workbook

from tests.p3_helpers import submit


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json()


def upload(client, headers, number, doc_type="model_3d", title="傳動軸"):
    data = {"title": title, "doc_type": doc_type, "doc_number": number}
    return ok(client.post("/api/documents", headers=headers, data=data, files={"file": ("a.pdf", number.encode())}), 201)


def release(client, headers, doc_id):
    return ok(client.post(f"/api/documents/{doc_id}/release", headers=headers))


def revise(client, headers, doc_id):
    return ok(client.post(f"/api/documents/{doc_id}/revise", headers=headers, json={"comment": "改軸徑"}))


RESULTS = [
    {"name": "L10 壽命", "value": 26000, "unit": "h", "criterion": ">=", "limit": 20000},
    {"name": "安全係數", "value": 1.3, "unit": "", "criterion": ">=", "limit": 1.5},
    {"name": "最大應力", "value": 120, "unit": "MPa", "criterion": "<=", "limit": 205},
    {"name": "軸承負荷", "value": 3.2, "unit": "kN"},
]


def set_settings(client, admin, **kw):
    return ok(client.put("/api/calcs/settings", headers=admin, json={"enabled": True, "on_submit": "warn", "notify_on_release": True, **kw}))


def test_sheet_save_and_judge(client, admin, make_user):
    eng = make_user("eng")
    viewer = make_user("view", role="viewer")
    calc = upload(client, eng, "CAL-0001", "calculation", "傳動軸軸承壽命計算")
    shaft = upload(client, eng, "RSH320AB0000")

    empty = ok(client.get(f"/api/documents/{calc['id']}/calc-sheet", headers=viewer))
    assert empty["exists"] is False and empty["results"] == []
    body = {"kind": "bearing", "summary": "6204ZZ 在 1500 rpm 下的壽命", "results": RESULTS}
    assert client.put(f"/api/documents/{calc['id']}/calc-sheet", headers=viewer, json=body).status_code == 403
    assert client.put(f"/api/documents/{shaft['id']}/calc-sheet", headers=eng, json=body).status_code == 422
    bad = {"kind": "bearing", "results": [{"name": "安全係數", "value": 2, "criterion": ">="}]}
    assert client.put(f"/api/documents/{calc['id']}/calc-sheet", headers=eng, json=bad).status_code == 422
    assert client.put(f"/api/documents/{calc['id']}/calc-sheet", headers=eng, json={"kind": "nope"}).status_code == 422

    s = ok(client.put(f"/api/documents/{calc['id']}/calc-sheet", headers=eng, json=body))
    assert s["kind_label"] == "軸承壽命" and [r["ok"] for r in s["results"]] == [True, False, True, None]
    assert s["ng_count"] == 1 and s["min_safety"] == 1.3 and s["updated_by"] == "Eng"
    # 空白列略過
    body["results"] = RESULTS[:1] + [{"name": "", "unit": "h"}]
    s = ok(client.put(f"/api/documents/{calc['id']}/calc-sheet", headers=eng, json=body))
    assert len(s["results"]) == 1 and s["ng_count"] == 0 and s["min_safety"] is None
    assert ok(client.get(f"/api/documents/{calc['id']}/calc-sheet", headers=viewer))["exists"] is True
    # 發行後凍結，開新版次才能改
    release(client, admin, calc["id"])
    assert client.put(f"/api/documents/{calc['id']}/calc-sheet", headers=eng, json=body).status_code == 409
    revise(client, eng, calc["id"])
    ok(client.put(f"/api/documents/{calc['id']}/calc-sheet", headers=eng, json=body))


def test_links_and_status_flow(client, admin, make_user):
    eng = make_user("eng")
    lead = make_user("lead")
    viewer = make_user("view", role="viewer")
    calc = upload(client, eng, "CAL-0001", "calculation", "傳動軸軸承壽命計算")
    other_calc = upload(client, eng, "CAL-0002", "calculation", "馬達選型")
    shaft = upload(client, eng, "RSH320AB0000")
    url = f"/api/documents/{calc['id']}/calc-links"

    assert client.post(url, headers=viewer, json={"target_document_id": shaft["id"]}).status_code == 403
    assert client.post(url, headers=eng, json={"target_document_id": calc["id"]}).status_code == 422
    assert client.post(url, headers=eng, json={"target_document_id": other_calc["id"]}).status_code == 422
    r = client.post(f"/api/documents/{shaft['id']}/calc-links", headers=eng, json={"target_document_id": calc["id"]})
    assert r.status_code == 422
    link = ok(client.post(url, headers=eng, json={"target_document_id": shaft["id"], "note": "軸徑 20"}), 201)
    assert client.post(url, headers=eng, json={"target_document_id": shaft["id"]}).status_code == 409
    # 計算書還沒發行
    assert link["status"] == "unreleased" and link["checked_revision"] == "00" and link["note"] == "軸徑 20"

    release(client, admin, calc["id"])
    release(client, admin, shaft["id"])
    t = ok(client.get(f"/api/documents/{shaft['id']}/calcs", headers=viewer))
    assert t["pending"] == 0 and t["items"][0]["status"] == "valid" and t["items"][0]["calc"]["full_number"] == "CAL-0001"
    assert t["config"]["on_submit"] == "warn"

    # 傳動軸開新版次 → 待確認；發行時通知計算書建立人
    revise(client, lead, shaft["id"])
    t = ok(client.get(f"/api/documents/{shaft['id']}/calcs", headers=viewer))
    assert t["pending"] == 1 and t["items"][0]["status"] == "pending" and t["items"][0]["status_label"] == "待確認"
    calc_side = ok(client.get(url, headers=viewer))
    assert calc_side[0]["status"] == "pending" and calc_side[0]["target"]["revision"] == "01"
    release(client, admin, shaft["id"])
    notes = ok(client.get("/api/notifications", headers=eng))
    items = notes["items"] if isinstance(notes, dict) else notes
    hit = [n for n in items if "計算書待確認" in n["title"]]
    assert hit and "已發行 01 版" in hit[0]["body"]
    assert hit[0]["link"] == f"/documents/{calc['id']}?tab=calc"

    assert client.post(f"/api/calc-links/{link['id']}/confirm", headers=viewer, json={}).status_code == 403
    c = ok(client.post(f"/api/calc-links/{link['id']}/confirm", headers=lead, json={"note": "軸徑不變，仍適用"}))
    assert c["status"] == "valid" and c["checked_revision"] == "01" and c["checked_by"] == "Lead" and c["note"] == "軸徑不變，仍適用"
    logs = ok(client.get("/api/audit", headers=admin, params={"action": "calc_confirm"}))
    logs = logs["items"] if isinstance(logs, dict) else logs
    assert logs and logs[0]["action"] == "calc_confirm"

    # 作廢的計算書不在目標文件列出；刪除關聯
    assert client.delete(f"/api/calc-links/{link['id']}", headers=viewer).status_code == 403
    assert client.delete(f"/api/calc-links/{link['id']}", headers=eng).status_code == 204
    assert ok(client.get(f"/api/documents/{shaft['id']}/calcs", headers=viewer))["items"] == []


def test_submit_guard_modes(client, admin, make_user):
    eng = make_user("eng")
    calc = upload(client, eng, "CAL-0001", "calculation", "傳動軸強度計算")
    shaft = upload(client, eng, "RSH320AB0000")
    gear = upload(client, eng, "RSH320AC0000", title="齒輪")
    ok(client.post(f"/api/documents/{calc['id']}/calc-links", headers=eng, json={"target_document_id": shaft["id"]}), 201)
    ok(client.post(f"/api/documents/{calc['id']}/calc-links", headers=eng, json={"target_document_id": gear["id"]}), 201)

    # 計算書未發行也算待確認
    pre = ok(client.get("/api/calcs/precheck", headers=eng, params={"document_ids": [shaft["id"]]}))
    assert pre["blocked"] is False and pre["pending"][0]["status"] == "unreleased"
    set_settings(client, admin, on_submit="block")
    pre = ok(client.get("/api/calcs/precheck", headers=eng, params={"document_ids": [shaft["id"]]}))
    assert pre["blocked"] is True
    r = submit(client, eng, shaft["id"])
    assert r.status_code == 422 and "計算書待確認" in r.json()["detail"]

    set_settings(client, admin, on_submit="off")
    assert ok(client.get("/api/calcs/precheck", headers=eng, params={"document_ids": [shaft["id"]]}))["pending"] == []
    ok(submit(client, eng, shaft["id"]), 201)

    set_settings(client, admin, on_submit="warn")
    ok(submit(client, eng, gear["id"]), 201)

    # 計算書本身有 NG：一律只提醒
    set_settings(client, admin, on_submit="block")
    ok(client.put(f"/api/documents/{calc['id']}/calc-sheet", headers=eng, json={"kind": "strength", "results": RESULTS}))
    pre = ok(client.get("/api/calcs/precheck", headers=eng, params={"document_ids": [calc["id"]]}))
    assert pre["ng"][0]["items"] == ["安全係數"] and pre["blocked"] is False
    ok(submit(client, eng, calc["id"]), 201)

    assert client.put("/api/calcs/settings", headers=eng, json={"on_submit": "block"}).status_code == 403
    assert client.put("/api/calcs/settings", headers=admin, json={"on_submit": "stop"}).status_code == 422


def test_search_and_export(client, admin, make_user):
    eng = make_user("eng")
    eng2 = make_user("eng2")
    c1 = upload(client, eng, "CAL-0001", "calculation", "傳動軸軸承壽命計算")
    c2 = upload(client, eng2, "CAL-0002", "calculation", "輸送帶馬達選型")
    shaft = upload(client, eng, "RSH320AB0000")
    ok(client.put(f"/api/documents/{c1['id']}/calc-sheet", headers=eng, json={"kind": "bearing", "results": RESULTS}))
    ok(client.put(f"/api/documents/{c2['id']}/calc-sheet", headers=eng2, json={"kind": "motor", "results": RESULTS[2:]}))
    ok(client.post(f"/api/documents/{c1['id']}/calc-links", headers=eng, json={"target_document_id": shaft["id"]}), 201)
    release(client, admin, c1["id"])
    release(client, admin, shaft["id"])
    revise(client, admin, shaft["id"])

    data = ok(client.get("/api/calcs", headers=eng))
    assert [r["full_number"] for r in data["items"]] == ["CAL-0001", "CAL-0002"] and data["kinds"]["motor"] == "馬達選型"
    r1 = data["items"][0]
    assert r1["ng_count"] == 1 and r1["link_count"] == 1 and r1["pending_count"] == 1 and r1["targets"] == ["RSH320AB0001"]
    assert [r["full_number"] for r in ok(client.get("/api/calcs", headers=eng, params={"kind": "motor"}))["items"]] == ["CAL-0002"]
    assert [r["full_number"] for r in ok(client.get("/api/calcs", headers=eng, params={"status": "pending"}))["items"]] == ["CAL-0001"]
    assert [r["full_number"] for r in ok(client.get("/api/calcs", headers=eng, params={"status": "ng"}))["items"]] == ["CAL-0001"]
    assert [r["full_number"] for r in ok(client.get("/api/calcs", headers=eng, params={"q": "馬達"}))["items"]] == ["CAL-0002"]
    assert [r["full_number"] for r in ok(client.get("/api/calcs", headers=eng2, params={"mine": True}))["items"]] == ["CAL-0002"]

    wb = load_workbook(io.BytesIO(client.get("/api/calcs/export.xlsx", headers=eng).content))
    assert wb.sheetnames == ["計算書", "關鍵結果"]
    assert wb["計算書"].max_row == 3 and wb["關鍵結果"].max_row == 1 + 4 + 2
    assert wb["計算書"]["C2"].value == "軸承壽命"

    # 文件清單的類型篩選也能用
    docs = ok(client.get("/api/documents", headers=eng, params={"doc_type": "calculation"}))
    docs = docs["items"] if isinstance(docs, dict) else docs
    assert {d["doc_number"] for d in docs} == {"CAL-0001", "CAL-0002"}


def test_migration_downgrade(client, admin):
    from alembic.config import Config
    from sqlalchemy import inspect, text

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    upload(client, admin, "CAL-0001", "calculation", "計算")
    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0027")
    assert "calc_links" not in inspect(engine).get_table_names()
    with engine.connect() as conn:
        assert conn.execute(text("SELECT doc_type FROM documents WHERE doc_number = 'CAL-0001'")).scalar() == "other"
    command.upgrade(cfg, "head")
    assert {"calc_sheets", "calc_links"} <= set(inspect(engine).get_table_names())

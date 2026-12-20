"""P75：組立作業指導書與組裝紀錄。"""

import io

from openpyxl import load_workbook
from PIL import Image

from app.db import engine
from app.services import assembly
from app.tools import perf_bench
from tests.bom_helpers import part, put_bom, release

A = "/api/assembly"


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json() if r.content else None


def jpg(color=(200, 30, 30)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), color).save(buf, "JPEG")
    return buf.getvalue()


STEPS = [
    {"title": "安裝交叉滾子軸承", "body": "清潔軸承座後壓入", "caution": "不可敲擊外環", "tools": "壓床、扭力扳手",
     "checks": [
         {"key": "bolt", "label": "軸承壓板螺栓 M8", "kind": "torque", "nominal": 25, "lower": 0},  # 只有下限
         {"key": "run", "label": "端面跳動", "kind": "measure", "nominal": 0, "upper": 0.005, "lower": 0, "photo": True},
     ]},
    {"title": "背隙調整", "checks": [
        {"key": "bl", "label": "蝸桿背隙", "kind": "measure", "nominal": 0.01, "upper": 0.005, "lower": -0.005, "unit": "mm"},
        {"key": "oil", "label": "油品批號", "kind": "text"},
        {"key": "look", "label": "外觀確認", "kind": "check"},
    ]},
]


def model(client, admin):
    top = part(client, admin, "RSH320AA0000", "轉台 RT-320")
    sub = part(client, admin, "RSH320AB0000", "蝸桿組")
    assert put_bom(client, admin, top["id"], [{"child_document_id": sub["id"], "quantity": 1}]).status_code == 200
    release(client, admin, sub["id"])
    release(client, admin, top["id"])
    return top, sub


def make_wi(client, h, doc_id, steps=STEPS):
    wi = ok(client.post(f"{A}/instructions", headers=h, json={"document_id": doc_id}), 201)
    wi = ok(client.put(f"{A}/instructions/{wi['id']}", headers=h, json={"steps": steps}))
    return ok(client.post(f"{A}/instructions/{wi['id']}/release", headers=h))


def machine(client, admin, top, serial="RT-2027-001", status="building"):
    return ok(client.post("/api/machines", headers=admin, json={"serial": serial, "model_document_id": top["id"], "status": status}), 201)


def entry(client, h, rid, seq, key, **kw):
    return client.post(f"{A}/records/{rid}/entries", headers=h, json={"step_seq": seq, "key": key, **kw})


def photo(client, h, rid, seq, key):
    return client.post(f"{A}/records/{rid}/photos", headers=h, data={"step_seq": str(seq), "key": key},
                       files={"file": ("p.jpg", jpg(), "image/jpeg")})


def test_instruction_edit_release_revise(client, admin, make_user):
    viewer = make_user("op", role="viewer")
    eng = make_user("eng")
    top, sub = model(client, admin)

    assert client.post(f"{A}/instructions", headers=viewer, json={"document_id": sub["id"]}).status_code == 403
    wi = ok(client.post(f"{A}/instructions", headers=eng, json={"document_id": sub["id"]}), 201)
    assert wi["number"].startswith("WI-") and wi["rev"] == 1 and wi["status"] == "draft" and wi["based_on_revision"] == "00"
    assert wi["problems"] == ["至少要有一個步驟"]
    assert client.post(f"{A}/instructions", headers=eng, json={"document_id": sub["id"]}).status_code == 409

    # 發行驗證：沒有步驟、規格不完整
    assert client.post(f"{A}/instructions/{wi['id']}/release", headers=eng).status_code == 422
    bad = [{"title": "鎖螺栓", "checks": [{"label": "M8", "kind": "torque", "nominal": 25}]}]
    wi = ok(client.put(f"{A}/instructions/{wi['id']}", headers=eng, json={"steps": bad}))
    assert "規定值與上公差或下公差" in wi["problems"][0]
    r = client.post(f"{A}/instructions/{wi['id']}/release", headers=eng)
    assert r.status_code == 422 and "還不能發行" in r.json()["detail"]
    r = client.put(f"{A}/instructions/{wi['id']}", headers=eng, json={"steps": [{"title": "x", "checks": [
        {"label": "a", "kind": "measure", "nominal": 1, "upper": -1, "lower": 1}]}]})
    assert r.status_code == 422 and "上公差不能小於下公差" in r.json()["detail"]
    r = client.put(f"{A}/instructions/{wi['id']}", headers=eng, json={"steps": [{"title": "x", "checks": [
        {"key": "a", "label": "a"}, {"key": "a", "label": "b"}]}]})
    assert r.status_code == 422 and "代號重複" in r.json()["detail"]

    # 圖片上傳
    img = ok(client.post(f"{A}/instructions/{wi['id']}/image", headers=eng, files={"file": ("a.png", jpg(), "image/png")}))
    assert img["image_key"].startswith(f"assembly/wi/{wi['id']}/") and img["image_w"] == 64
    assert client.get(img["image_url"], headers=viewer).content[:2] == b"\xff\xd8"
    assert client.get(f"{A}/photos/other/x.jpg", headers=viewer).status_code == 404
    steps = [dict(STEPS[0], image_key=img["image_key"], image_w=64, image_h=48), STEPS[1]]
    r = client.put(f"{A}/instructions/{wi['id']}", headers=eng, json={"steps": [dict(STEPS[0], image_key="assembly/wi/999/x.jpg")]})
    assert r.status_code == 422
    wi = ok(client.put(f"{A}/instructions/{wi['id']}", headers=eng, json={"steps": steps, "title": "蝸桿組組裝"}))
    assert wi["problems"] == [] and wi["steps"][0]["checks"][0]["unit"] == "N·m"
    assert wi["steps"][0]["checks"][0]["spec"] == "≥ 25 N·m" and wi["steps"][1]["checks"][0]["spec"] == "0.005～0.015 mm（0.01）"
    assert client.put(f"{A}/instructions/{wi['id']}", headers=viewer, json={"title": "x"}).status_code == 403

    wi = ok(client.post(f"{A}/instructions/{wi['id']}/release", headers=eng))
    assert wi["status"] == "released" and wi["released_by"] == "Eng" and not wi["stale"]
    assert client.put(f"{A}/instructions/{wi['id']}", headers=eng, json={"title": "x"}).status_code == 409

    # 開新版 → 草稿複製步驟；發行後舊版作廢，編號沿用
    new = ok(client.post(f"{A}/instructions/{wi['id']}/revise", headers=eng), 201)
    assert new["rev"] == 2 and new["number"] == wi["number"] and len(new["steps"]) == 2
    assert new["steps"][0]["image_key"] == img["image_key"]
    ok(client.put(f"{A}/instructions/{new['id']}", headers=eng, json={"steps": new["steps"]}))  # 沿用舊版圖片可以存
    ok(client.post(f"{A}/instructions/{new['id']}/release", headers=eng))
    d = ok(client.get(f"/api/documents/{sub['id']}/work-instruction", headers=viewer))
    assert d["released"]["rev"] == 2 and d["draft"] is None and [h["status"] for h in d["history"]] == ["released", "obsolete"]

    # 文件改版 → 標示需確認並通知作者
    ok(client.post(f"/api/documents/{sub['id']}/revise", headers=admin, json={"comment": "改版"}))
    release(client, admin, sub["id"])
    d = ok(client.get(f"/api/documents/{sub['id']}/work-instruction", headers=viewer))
    assert d["released"]["stale"] and d["document"]["released_revision"] == "01"
    assert [w["number"] for w in ok(client.get(f"{A}/instructions", headers=viewer, params={"stale": True}))] == [wi["number"]]
    notes = ok(client.get("/api/notifications", headers=eng))
    items = notes["items"] if isinstance(notes, dict) else notes
    assert any("請確認作業指導書" in n["title"] for n in items)

    # 草稿刪除；文件沒發行不能發行指導書
    other = part(client, admin, "RSH320AC0000", "軸承座")
    w2 = ok(client.post(f"{A}/instructions", headers=eng, json={"document_id": other["id"]}), 201)
    ok(client.put(f"{A}/instructions/{w2['id']}", headers=eng, json={"steps": STEPS}))
    r = client.post(f"{A}/instructions/{w2['id']}/release", headers=eng)
    assert r.status_code == 409 and "先發行文件" in r.json()["detail"]
    assert client.post(f"{A}/instructions/{w2['id']}/obsolete", headers=eng).status_code == 204
    assert client.get(f"{A}/instructions/{w2['id']}", headers=eng).status_code == 404


def test_judge_boundaries():
    t = assembly.clean_check({"label": "M8", "kind": "torque", "nominal": 25, "lower": 0}, 1)
    assert assembly.judge(t, 25) == "pass" and assembly.judge(t, 24.99) == "fail" and assembly.judge(t, 99) == "pass"
    m = assembly.clean_check({"label": "背隙", "kind": "measure", "nominal": 0.01, "upper": 0.005, "lower": -0.005}, 1)
    assert assembly.judge(m, 0.015) == "pass" and assembly.judge(m, 0.005) == "pass"
    assert assembly.judge(m, 0.0151) == "fail" and assembly.judge(m, 0.0049) == "fail"
    u = assembly.clean_check({"label": "跳動", "kind": "measure", "nominal": 0, "upper": 0.003}, 1)
    assert assembly.spec_text(u) == "≤ 0.003 mm" and assembly.judge(u, -5) == "pass" and assembly.judge(u, 0.004) == "fail"


def test_record_flow_deviation_and_reopen(client, admin, make_user):
    op = make_user("op", role="viewer")
    eng = make_user("eng")
    top, sub = model(client, admin)
    wi = make_wi(client, eng, sub["id"])
    machine(client, admin, top)

    rec = ok(client.post(f"{A}/records", headers=op, json={"serial": "rt-2027-001", "document_id": sub["id"]}), 201)
    rid = rec["id"]
    assert rec["number"].startswith("AR-") and rec["step_total"] == 2 and rec["done"] == 0 and rec["wi"]["number"] == wi["number"]
    # 重複開始回傳同一筆
    assert ok(client.post(f"{A}/records", headers=op, json={"serial": "RT-2027-001", "document_id": sub["id"]}), 201)["id"] == rid
    assert client.post(f"{A}/records", headers=op, json={"serial": "RT-2027-001", "document_id": top["id"]}).status_code == 404

    # 指導書改版不影響進行中的紀錄
    new = ok(client.post(f"{A}/instructions/{wi['id']}/revise", headers=eng), 201)
    ok(client.put(f"{A}/instructions/{new['id']}", headers=eng, json={"steps": STEPS[:1]}))
    ok(client.post(f"{A}/instructions/{new['id']}/release", headers=eng))
    assert len(ok(client.get(f"{A}/records/{rid}", headers=op))["steps"]) == 2

    # 必填與照片
    r = client.post(f"{A}/records/{rid}/steps/1/done", headers=op)
    assert r.status_code == 422 and "未填" in r.json()["detail"] and "要拍照" in r.json()["detail"]
    rec = ok(entry(client, op, rid, 1, "bolt", value=25))
    assert rec["steps"][0]["checks"][0]["entry"]["result"] == "pass"
    r = entry(client, op, rid, 1, "run", value="0.007")
    assert r.status_code == 422 and "NG 請說明" in r.json()["detail"]
    rec = ok(entry(client, op, rid, 1, "run", value="0.007", note="重新調整後仍偏大，已告知工程"))
    assert rec["steps"][0]["checks"][1]["entry"]["result"] == "fail" and rec["fail"] == 1
    assert entry(client, op, rid, 1, "nope", value=1).status_code == 404
    assert entry(client, op, rid, 1, "bolt", value="abc").status_code == 422
    assert client.post(f"{A}/records/{rid}/steps/1/done", headers=op).status_code == 422  # 還沒拍照
    rec = ok(photo(client, op, rid, 1, "run"))
    assert rec["steps"][0]["checks"][1]["entry"]["photo_url"].startswith(f"{A}/photos/assembly/records/{rid}/")
    assert client.get(rec["steps"][0]["checks"][1]["entry"]["photo_url"], headers=op).status_code == 200
    rec = ok(client.post(f"{A}/records/{rid}/steps/1/done", headers=op))
    assert rec["steps"][0]["done"]["by"] == "Op" and rec["done"] == 1

    # 修改已完成步驟要重新簽名
    rec = ok(entry(client, op, rid, 1, "bolt", value=26))
    assert rec["steps"][0]["done"] is None and rec["done"] == 0
    ok(client.post(f"{A}/records/{rid}/steps/1/done", headers=op))

    assert entry(client, op, rid, 2, "oil", text="  ").status_code == 422
    assert entry(client, op, rid, 2, "look", result="na").status_code == 422
    ok(entry(client, op, rid, 2, "bl", value=0.012))
    ok(entry(client, op, rid, 2, "oil", text="LOT-2412A"))
    ok(entry(client, op, rid, 2, "look", result="pass"))
    assert client.post(f"{A}/records/{rid}/complete", headers=op, json={}).status_code == 422  # 步驟 2 未完成
    ok(client.post(f"{A}/records/{rid}/steps/2/done", headers=op))

    # 有 NG：作業員不能完成，工程師要寫原因特採放行
    r = client.post(f"{A}/records/{rid}/complete", headers=op, json={})
    assert r.status_code == 403 and "特採" in r.json()["detail"]
    assert client.post(f"{A}/records/{rid}/complete", headers=eng, json={}).status_code == 422
    rec = ok(client.post(f"{A}/records/{rid}/complete", headers=eng, json={"deviation_note": "跳動 0.007 在客戶允收範圍內"}))
    assert rec["status"] == "completed" and rec["deviation"] and rec["deviation_by"] == "Eng"
    assert entry(client, op, rid, 2, "bl", value=0.01).status_code == 409

    # 匯出
    r = client.get(f"{A}/records/{rid}/export.xlsx", headers=op)
    assert r.status_code == 200
    wb = load_workbook(io.BytesIO(r.content))
    rows = list(wb["檢查紀錄"].iter_rows(values_only=True))
    assert len(rows) == 6 and rows[2][4] == "端面跳動" and rows[2][9] == "NG" and rows[2][11] == "有"
    assert any(row[1] == "跳動 0.007 在客戶允收範圍內" or "跳動 0.007" in str(row[1]) for row in wb["基本資料"].iter_rows(values_only=True))

    # 重新開啟只限管理員
    assert client.post(f"{A}/records/{rid}/reopen", headers=eng, json={"reason": "x"}).status_code == 403
    assert client.post(f"{A}/records/{rid}/reopen", headers=admin, json={}).status_code == 422
    rec = ok(client.post(f"{A}/records/{rid}/reopen", headers=admin, json={"reason": "客戶要求重量背隙"}))
    assert rec["status"] == "in_progress" and not rec["deviation"]

    # 清單與首頁待辦
    assert [x["id"] for x in ok(client.get(f"{A}/records", headers=op, params={"fail": True}))] == [rid]
    assert ok(client.get("/api/dashboard/me", headers=op))["counts"]["assembly_open"] == 1
    assert client.delete(f"{A}/records/{rid}", headers=eng, params={"reason": "x"}).status_code == 403
    assert client.delete(f"{A}/records/{rid}", headers=admin, params={"reason": "測試資料"}).status_code == 204


def test_machine_status_and_ship_check(client, admin, make_user):
    op = make_user("op", role="viewer")
    top, sub = model(client, admin)
    make_wi(client, admin, sub["id"])
    make_wi(client, admin, top["id"], [{"title": "總組裝", "checks": [{"key": "ok", "label": "試運轉", "kind": "check"}]}])
    m = machine(client, admin, top)
    ok(client.put("/api/ship-docs/settings", headers=admin, json={"require_package": False}))  # 文件包另在 test_ship_docs 測

    st = ok(client.get(f"{A}/machines/RT-2027-001", headers=op))
    assert [x["document"]["id"] for x in st["items"]] == [top["id"], sub["id"]] and st["missing"] == 2
    assert all(x["state"] == "not_started" and x["required"] for x in st["items"])

    # 預設提醒：可以出貨但回傳警告
    r = ok(client.put(f"/api/machines/{m['id']}", headers=admin, json={"status": "shipped"}))
    assert r["status"] == "shipped" and len(r["ship_warnings"]) == 2 and "未開始" in r["ship_warnings"][0]
    st = ok(client.get(f"{A}/machines/RT-2027-001", headers=op))  # 已凍結：改用實際組態
    assert st["missing"] == 2

    # 擋下模式
    assert client.put(f"{A}/settings", headers=op, json={"ship_check": "block"}).status_code == 403
    assert client.put(f"{A}/settings", headers=admin, json={"ship_check": "nope"}).status_code == 422
    ok(client.put(f"{A}/settings", headers=admin, json={"ship_check": "block"}))
    m2 = machine(client, admin, top, "RT-2027-002")
    r = client.put(f"/api/machines/{m2['id']}", headers=admin, json={"status": "shipped"})
    assert r.status_code == 409 and "還有 2 項" in r.json()["detail"]
    rec = ok(client.post(f"{A}/records", headers=op, json={"machine_id": m2["id"], "document_id": top["id"]}), 201)
    ok(entry(client, op, rec["id"], 1, "ok", result="pass"))
    ok(client.post(f"{A}/records/{rec['id']}/steps/1/done", headers=op))
    ok(client.post(f"{A}/records/{rec['id']}/complete", headers=op, json={}))
    r = client.put(f"/api/machines/{m2['id']}", headers=admin, json={"status": "shipped"})
    assert r.status_code == 409 and "還有 1 項" in r.json()["detail"] and "蝸桿組" in r.json()["detail"]
    st = ok(client.get(f"{A}/machines/RT-2027-002", headers=op))
    assert [x["state"] for x in st["items"]] == ["completed", "not_started"]

    # 關閉
    ok(client.put(f"{A}/settings", headers=admin, json={"ship_check": "off"}))
    r = ok(client.put(f"/api/machines/{m2['id']}", headers=admin, json={"status": "shipped"}))
    assert r["ship_warnings"] == []

    r = client.get(f"{A}/machines/RT-2027-002/export.xlsx", headers=op)
    wb = load_workbook(io.BytesIO(r.content))
    assert [row[5] for row in wb["組裝紀錄總表"].iter_rows(values_only=True)][1:] == ["已完成", "未開始"]
    assert client.get(f"{A}/machines/NOPE", headers=op).status_code == 404


def test_machine_status_query_count_flat(client, admin):
    counter = perf_bench.QueryCounter(engine)
    try:
        top, sub = model(client, admin)
        machine(client, admin, top)
        wi = make_wi(client, admin, sub["id"], STEPS[:1])
        ok(client.post(f"{A}/records", headers=admin, json={"serial": "RT-2027-001", "document_id": sub["id"]}), 201)

        def count():
            with counter.capture():
                ok(client.get(f"{A}/machines/RT-2027-001", headers=admin))
            return len(counter.items)

        small = count()
        new = ok(client.post(f"{A}/instructions/{wi['id']}/revise", headers=admin), 201)
        ok(client.put(f"{A}/instructions/{new['id']}", headers=admin, json={"steps": STEPS * 10}))
        ok(client.post(f"{A}/instructions/{new['id']}/release", headers=admin))
        big = count()
        assert big <= small + 1, (small, big)
    finally:
        counter.close()


def test_migration_downgrade():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0058")
    assert "assembly_records" not in inspect(engine).get_table_names()
    command.upgrade(cfg, "head")
    assert {"work_instructions", "work_instruction_steps", "assembly_records", "assembly_entries"} <= set(inspect(engine).get_table_names())

"""P79：量具與治具管理（主檔、外校與內校、量測綁定與擋下／特准、受影響清單與品質異常、治具改版確認與點檢、借還、提醒、平板、匯入匯出、標籤）。"""

import io
from datetime import timedelta
import sys

import pytest
from openpyxl import Workbook, load_workbook

from app.db import SessionLocal, engine
from app.models import GaugeUse
from app.services import gauges as gs
from app.services import reports
from app.tools import perf_bench
from tests.p3_helpers import upload
from tests.test_inspections import with_values
from tests.test_service import jpg, machine, model, new_rev, notes, ok, uid
from tests.clock import freeze_today

G = "/api/gauges"
A = "/api/assembly"
T = reports.today()


@pytest.fixture(autouse=True)
def _freeze_today(monkeypatch):
    freeze_today(monkeypatch, sys.modules[__name__])


def d(days: int) -> str:
    return (T + timedelta(days=days)).isoformat()


def new(client, h, **kw):
    return ok(client.post(G, headers=h, json=kw))


def points(measured):
    return [{"label": f"{n:g} mm", "nominal": n, "measured": m, "tol": 0.002} for n, m in zip((5, 10, 25), measured)]


def counts(client, h):
    return ok(client.get("/api/dashboard/me", headers=h))["counts"]


def test_calibration_binding_affected_and_quality(client, admin, make_user):
    eng = make_user("eng")
    vw = make_user("vw", role="viewer")
    vendor = ok(client.post("/api/vendors", headers=admin, json={"code": "V-CAL", "name": "精準校正中心"}), 201)

    # 主檔與權限
    assert client.post(G, headers=vw, json={"name": "x"}).status_code == 403
    assert client.post(G, headers=eng, json={"name": ""}).status_code == 422
    assert client.post(G, headers=eng, json={"name": "x", "kind": "ruler"}).status_code == 422
    blk = new(client, eng, name="塊規組", kind="gauge", spec="0 級 47 件", cal_type="external", is_standard=True, next_due_on=d(100))
    assert blk["number"] == "GA-0001" and blk["validity"] == "valid" and blk["cal_interval_days"] == 365
    mic = new(client, eng, number="mic-01", name="外徑分厘卡", spec="0-25 mm / 0.001", cal_type="internal", cal_interval_days=180)
    assert mic["number"] == "MIC-01" and mic["validity"] == "invalid" and "尚未校正" in mic["validity_reason"]
    assert client.post(G, headers=eng, json={"number": "MIC-01", "name": "重複"}).status_code == 409
    laser = new(client, eng, name="雷射干涉儀", kind="instrument", cal_type="external", next_due_on=d(-1), location="品保室")
    assert laser["validity"] == "invalid" and "到期" in laser["validity_reason"]
    assert client.patch(f"{G}/{mic['id']}", headers=vw, json={"location": "x"}).status_code == 403
    assert ok(client.patch(f"{G}/{mic['id']}", headers=eng, json={"location": "組裝線 A"}))["location"] == "組裝線 A"

    # 內校：標準件要是標準件、要有效；各點依允差判定
    U = f"{G}/{mic['id']}"
    assert client.post(f"{U}/calibrations", headers=eng, json={"cal_type": "internal", "standard_ids": [laser["id"]],
                                                                "points": points([5, 10, 25])}).status_code == 422
    assert client.post(f"{U}/calibrations", headers=eng, json={"cal_type": "internal", "standard_ids": [blk["id"]],
                                                                "points": []}).status_code == 422
    assert client.post(f"{U}/calibrations", headers=eng, json={"cal_type": "internal", "standard_ids": [blk["id"]], "on_date": d(1),
                                                                "points": points([5, 10, 25])}).status_code == 422  # 未來日期
    assert client.post(f"{U}/calibrations", headers=vw, json={}).status_code == 403
    x = ok(client.post(f"{U}/calibrations", headers=eng, json={"cal_type": "internal", "standard_ids": [blk["id"]], "on_date": d(-10),
                                                                "points": points([5.001, 9.999, 25.002])}))
    assert x["validity"] == "valid" and x["next_due_on"] == d(170) and x["cal_result"] == "pass" and x["last_cal_on"] == d(-10)
    ev = x["events"][0]
    assert ev["kind"] == "calibration" and ev["result"] == "pass" and ev["standards"] == ["GA-0001 塊規組"]
    assert [p["result"] for p in ev["points"]] == ["pass"] * 3

    # 檢驗單綁定量具：帶入名稱、記使用紀錄
    shaft = upload(client, eng, "RSH320AD0000", "傳動軸", "model_3d")
    ok(client.post(f"/api/documents/{shaft['id']}/release", headers=admin))
    items = with_values([[20.0, 19.99, 19.99], [120.0, 120.02, 120.05], ["ok", "ok", "ok"]])
    items[0] = {**items[0], "instrument": "", "gauge_id": mic["id"]}
    body = {"document_id": shaft["id"], "supplier": "大成機械", "sample_size": 3, "items": items}
    ins = ok(client.post("/api/inspections", headers=eng, json=body), 201)
    assert ins["items"][0]["gauge_id"] == mic["id"] and ins["items"][0]["instrument"] == "MIC-01 外徑分厘卡"
    assert ok(client.get("/api/inspections/template", headers=eng, params={"document_id": shaft["id"]}))["items"][0]["gauge_id"] == mic["id"]
    ok(client.put(f"/api/inspections/{ins['id']}", headers=eng, json={"items": items}))  # 修改不會重複記
    # 過期的量具：預設擋下
    items2 = [{**items[1], "gauge_id": laser["id"]}]
    r = client.put(f"/api/inspections/{ins['id']}", headers=eng, json={"items": [items[0]] + items2})
    assert r.status_code == 422 and "管理員特准" in r.json()["detail"]
    assert client.put(f"/api/inspections/{ins['id']}", headers=eng, json={"items": [items[0]] + items2,
                                                                         "gauge_override_reason": "急件"}).status_code == 403
    tool = new(client, eng, name="組裝治具", kind="fixture")
    r = client.put(f"/api/inspections/{ins['id']}", headers=eng, json={"items": [{**items[0], "gauge_id": tool["id"]}]})
    assert r.status_code == 422 and "不是量具" in r.json()["detail"]

    # 組裝紀錄（出廠檢驗）綁定量具；過期擋下、管理員特准
    top, *_ = model(client, admin)
    m = machine(client, eng, "RT-201", top, status="building")
    rec = ok(client.post(f"{A}/records", headers=eng, json={"machine_id": m["id"], "document_id": top["id"], "kind": "final_test"}), 201)
    E = f"{A}/records/{rec['id']}/entries"
    r = client.post(E, headers=eng, json={"step_seq": 1, "key": "pos", "value": 0.003, "gauge_id": laser["id"]})
    assert r.status_code == 422 and "到期" in r.json()["detail"]
    assert client.post(E, headers=eng, json={"step_seq": 1, "key": "pos", "value": 0.003, "gauge_id": laser["id"],
                                             "override_reason": "急件"}).status_code == 403
    out = ok(client.post(E, headers=admin, json={"step_seq": 1, "key": "pos", "value": 0.003, "gauge_id": laser["id"],
                                                 "override_reason": "校正已送回，證書待補"}))
    assert out is not None
    lz = ok(client.get(f"{G}/{laser['id']}", headers=eng))
    assert lz["uses"][0]["status"] == "override" and lz["uses"][0]["machine"]["serial"] == "RT-201"
    assert lz["events"][0]["kind"] == "override" and "證書待補" in lz["events"][0]["note"]
    # 再存同一支不重新檢查；改成分厘卡
    ok(client.post(E, headers=eng, json={"step_seq": 1, "key": "pos", "value": 0.004, "gauge_id": laser["id"]}))
    ok(client.post(E, headers=eng, json={"step_seq": 1, "key": "pos", "value": 0.004, "gauge_id": mic["id"]}))
    ok(client.post(E, headers=eng, json={"step_seq": 1, "key": "look", "result": "pass"}))  # 沒帶 gauge_id 不影響
    full = ok(client.get(f"{A}/records/{rec['id']}", headers=eng))
    assert full["steps"][0]["checks"][0]["entry"]["gauge_id"] == mic["id"]
    assert ok(client.get(f"{G}/{laser['id']}", headers=eng))["uses"] == []
    with SessionLocal() as db:
        assert db.query(GaugeUse).filter(GaugeUse.gauge_id == mic["id"]).count() == 2

    # 提醒模式：過期照常記錄並標示
    ok(client.put(f"{G}/settings", headers=admin, json={"expired_action": "warn"}))
    ok(client.put(f"/api/inspections/{ins['id']}", headers=eng, json={"items": [items[0]] + items2}))
    assert ok(client.get(f"{G}/{laser['id']}", headers=eng))["uses"][0]["status"] == "warn"
    ok(client.put(f"{G}/settings", headers=admin, json={"expired_action": "block"}))

    # 外校：送校 → 收回登錄 → 上傳證書
    L = f"{G}/{laser['id']}"
    x = ok(client.post(f"{L}/send", headers=eng, json={"vendor_id": vendor["id"], "note": "年度校正"}))
    assert x["status"] == "calibrating" and x["validity"] == "invalid"
    assert client.post(f"{L}/borrow", headers=eng, json={}).status_code == 409
    assert client.post(f"{L}/status", headers=eng, json={"status": "active"}).status_code == 409
    assert client.post(f"{L}/calibrations", headers=eng, json={"cal_type": "external"}).status_code == 422
    x = ok(client.post(f"{L}/calibrations", headers=eng, json={"cal_type": "external", "result": "adjusted", "cert_no": "C-26-0912",
                                                                "cost": 18000, "on_date": d(0)}))
    assert x["status"] == "active" and x["next_due_on"] == d(365) and x["validity"] == "valid"
    cal = x["events"][0]
    assert cal["vendor"] == "精準校正中心" and cal["cert_no"] == "C-26-0912" and cal["cost"] == 18000
    x = ok(client.post(f"{L}/events/{cal['id']}/cert", headers=eng, files={"file": ("證書.pdf", b"%PDF-1.4 cert", "application/pdf")}))
    r = client.get(x["events"][0]["cert_url"], headers=vw)
    assert r.status_code == 200 and r.content == b"%PDF-1.4 cert"

    # 標準件過期就不能拿來內校
    ok(client.patch(f"{G}/{blk['id']}", headers=eng, json={"next_due_on": d(-1)}))
    r = client.post(f"{U}/calibrations", headers=eng, json={"cal_type": "internal", "standard_ids": [blk["id"]], "points": points([5, 10, 25])})
    assert r.status_code == 422 and "標準件" in r.json()["detail"]
    ok(client.patch(f"{G}/{blk['id']}", headers=eng, json={"next_due_on": d(200)}))

    # 內校不合格：停用、受影響清單、通知、開品質異常單
    assert client.get("/api/quality/source/draft", headers=eng, params={"type": "gauge", "id": mic["id"]}).status_code == 422
    x = ok(client.post(f"{U}/calibrations", headers=eng, json={"cal_type": "internal", "standard_ids": [blk["id"]],
                                                                "points": points([5.001, 10.004, 25])}))
    assert x["status"] == "out_of_service" and x["cal_result"] == "fail" and x["validity"] == "invalid"
    assert x["events"][0]["points"][1]["result"] == "fail" and x["events"][0]["points"][1]["error"] == pytest.approx(0.004)
    assert {a["record_type"] for a in x["affected"]} == {"inspection", "assembly_record"}
    assert any(a["machine"] and a["machine"]["serial"] == "RT-201" for a in x["affected"])
    assert any("量具校正不合格" in t for t in notes(client, admin))
    dr = ok(client.get("/api/quality/source/draft", headers=eng, params={"type": "gauge", "id": mic["id"]}))
    assert "10 mm" in dr["fields"]["description"] and ins["number"] in dr["fields"]["description"]
    assert dr["fields"]["machine_id"] == m["id"]
    qi = ok(client.post("/api/quality/issues/from-source", headers=eng, json={"source_type": "gauge", "source_id": mic["id"]}))
    assert qi["source_link"] == f"/gauges/{mic['id']}" and qi["machine"]["id"] == m["id"]
    assert client.post("/api/quality/issues/from-source", headers=eng,
                       json={"source_type": "gauge", "source_id": mic["id"]}).status_code == 409
    # 停用中的量具不能用；改用其他有效量具
    r = client.post(E, headers=eng, json={"step_seq": 1, "key": "pos", "value": 0.004, "gauge_id": mic["id"]})
    assert r.status_code == 200  # 同一支已記錄過，不重新檢查
    r = client.post(E, headers=eng, json={"step_seq": 1, "key": "pos", "value": 0.004, "gauge_id": laser["id"]})
    assert r.status_code == 200

    # 狀態：報廢要寫原因；報廢的不能特准、不能修改
    assert client.post(f"{U}/status", headers=eng, json={"status": "scrapped"}).status_code == 422
    ok(client.post(f"{U}/status", headers=eng, json={"status": "scrapped", "note": "測砧磨損"}))
    assert client.patch(U, headers=eng, json={"name": "x"}).status_code == 409
    r = client.post(E, headers=admin, json={"step_seq": 1, "key": "pos", "value": 0.004, "gauge_id": mic["id"], "override_reason": "x"})
    assert r.status_code == 422 and "報廢" in r.json()["detail"]
    assert mic["id"] not in [g["id"] for g in ok(client.get(G, headers=vw))]
    assert [g["id"] for g in ok(client.get(G, headers=vw, params={"standard": True}))] == [blk["id"]]


def test_fixture_review_check_borrow_reminders(client, admin, make_user):
    eng = make_user("eng")
    op = make_user("op", role="viewer")
    keeper = make_user("keeper")
    drw = upload(client, eng, "RSH320JG0001", "蝸桿組裝治具", "drawing_2d")
    ok(client.post(f"/api/documents/{drw['id']}/release", headers=admin))
    fx = new(client, eng, name="蝸桿組裝治具", kind="fixture", document_id=drw["id"], check_interval_days=90, owner_id=uid(client, keeper))
    assert fx["cal_type"] == "none" and fx["revision"] and fx["document"]["id"] == drw["id"] and fx["validity"] == "valid"
    rev0 = fx["revision"]
    F = f"{G}/{fx['id']}"

    # 圖面改版 → 待確認、通知保管人；確認後沿用新版
    new_rev(client, admin, drw, "b.pdf")
    x = ok(client.get(F, headers=eng))
    assert x["needs_review"] and x["validity"] == "invalid" and rev0 in x["review_note"]
    assert any("圖面改版" in t for t in notes(client, keeper))
    assert counts(client, eng)["fixtures_review"] == 1 and counts(client, op)["fixtures_review"] == 0
    assert client.post(f"{F}/review", headers=eng, json={"action": "still_ok"}).status_code == 422
    x = ok(client.post(f"{F}/review", headers=eng, json={"action": "still_ok", "note": "改的是標題欄，定位尺寸不變"}))
    assert not x["needs_review"] and x["revision"] != rev0 and x["validity"] == "valid"
    assert client.post(f"{F}/review", headers=eng, json={"action": "still_ok", "note": "x"}).status_code == 409

    # 點檢：不合格要說明、會停用；合格更新下次點檢日
    assert client.post(f"{F}/checks", headers=eng, data={"data": '{"result": "fail"}'}).status_code == 422
    x = ok(client.post(f"{F}/checks", headers=eng, data={"data": '{"result": "pass", "note": "定位銷正常"}'},
                       files={"photo": ("p.jpg", jpg(), "image/jpeg")}))
    assert x["next_check_due_on"] == d(90) and x["events"][0]["photo_url"]
    assert client.get(x["events"][0]["photo_url"], headers=op).status_code == 200

    # 借用與歸還
    gg = new(client, eng, name="扭力扳手", kind="gauge", next_due_on=d(60))
    B = f"{G}/{gg['id']}"
    x = ok(client.post(f"{B}/borrow", headers=op, json={}))
    assert x["borrowed_by"]["name"] == "Op" and x["due_back_on"] == d(7) and not x["can_borrow"]
    r = client.post(f"{B}/borrow", headers=eng, json={})
    assert r.status_code == 409 and "Op" in r.json()["detail"]
    assert client.post(f"{B}/status", headers=eng, json={"status": "out_of_service", "note": "x"}).status_code == 409
    assert counts(client, op)["gauges_borrowed"] == 1
    assert [g["id"] for g in ok(client.get(G, headers=op, params={"mine": True}))] == [gg["id"]]
    assert client.post(f"{B}/return", headers=make_user("other", role="viewer"), json={}).status_code == 403
    ok(client.post(f"{B}/return", headers=op, json={"note": "已放回"}))
    assert client.post(f"{B}/return", headers=op, json={}).status_code == 409
    assert client.post(f"{B}/borrow", headers=op, json={"user_id": uid(client, eng)}).status_code == 403  # 代登記要工程師
    ok(client.post(f"{B}/borrow", headers=eng, json={"user_id": uid(client, op), "due_back_on": d(0)}))

    # 提醒：到期（含已過期）一次、借用逾期一次
    ok(client.patch(B, headers=eng, json={"next_due_on": d(5)}))
    with SessionLocal() as db:
        r1 = gs.send_reminders(db, T + timedelta(days=1))
        db.commit()
        r2 = gs.send_reminders(db, T + timedelta(days=1))
        db.commit()
    assert r1 == {"gauges_due": 1, "gauges_borrow_overdue": 1} and r2 == {"gauges_due": 0, "gauges_borrow_overdue": 0}
    assert any("量具校正即將到期" in t for t in notes(client, eng)) and any("借用逾期" in t for t in notes(client, op))
    assert counts(client, eng)["gauges_due"] == 1

    # 行事曆、篩選
    cal = ok(client.get(f"{G}/calendar", headers=op, params={"month": d(5)[:7]}))
    assert gg["id"] in [g["id"] for g in cal]
    assert client.get(f"{G}/calendar", headers=op, params={"month": "2026"}).status_code == 422
    assert gg["id"] in [g["id"] for g in ok(client.get(G, headers=op, params={"due": "soon"}))]
    assert [g["id"] for g in ok(client.get(G, headers=op, params={"kind": "tooling"}))] == [fx["id"]]

    # 現場平板：掃量具編號或 QR 網址
    r = ok(client.get("/api/shop/lookup", headers=op, params={"code": gg["number"].lower()}))
    assert r["kind"] == "gauge" and r["gauge_id"] == gg["id"]
    r = ok(client.get("/api/shop/lookup", headers=op, params={"code": f"https://pdm.example/shop?g={gg['number']}"}))
    assert r["gauge_id"] == gg["id"]

    # 設定
    assert client.put(f"{G}/settings", headers=eng, json={}).status_code == 403
    assert client.put(f"{G}/settings", headers=admin, json={"expired_action": "x"}).status_code == 422
    assert client.put(f"{G}/settings", headers=admin, json={"group_id": 9999}).status_code == 422
    grp = ok(client.post("/api/groups", headers=admin, json={"name": "量具管理", "member_ids": [uid(client, keeper)]}), 201)
    s = ok(client.put(f"{G}/settings", headers=admin, json={"group_id": grp["id"], "borrow_days": 3, "due_soon_days": 30}))
    assert s["group_name"] == "量具管理" and s["expired_action"] == "block"
    assert counts(client, eng)["gauges_due"] == 0 and counts(client, keeper)["gauges_due"] == 1  # 有群組時只算群組成員


def test_import_export_labels_and_queries(client, admin, make_user):
    eng = make_user("eng")
    drw = upload(client, eng, "RSH320JG0002", "檢具", "drawing_2d")
    wb = Workbook()
    ws = wb.active
    ws.append(["編號", "名稱", "種類", "規格", "保管人", "校正方式", "校正週期（天）", "下次校正", "對應圖號", "標準件"])
    ws.append(["DG-01", "量錶", "量具", "0.001 mm", "Eng", "外校", 365, d(30), None, None])
    ws.append(["RG-20", "環規 φ20", "量具", "H7", None, "內校", 180, d(90), None, "是"])
    ws.append(["CK-01", "孔位檢具", "檢具", None, None, None, None, None, "RSH320JG0002", None])
    ws.append(["X-1", "壞資料", "尺", None, None, None, None, None, None, None])
    ws.append(["X-2", "壞保管人", "量具", None, "沒有這個人", None, None, None, None, None])
    buf = io.BytesIO()
    wb.save(buf)
    files = {"file": ("清冊.xlsx", buf.getvalue(), "application/octet-stream")}
    assert client.post(f"{G}/import", headers=make_user("vw", role="viewer"), files=files).status_code == 403
    r = ok(client.post(f"{G}/import", headers=eng, files=files))
    assert r["created"] == 3 and len(r["errors"]) == 2 and {e["row"] for e in r["errors"]} == {5, 6}
    assert ok(client.get(G, headers=eng)) == []  # 只檢查
    r = ok(client.post(f"{G}/import", headers=eng, files=files, data={"apply": "true"}))
    assert r["created"] == 3
    rows = {g["number"]: g for g in ok(client.get(G, headers=eng))}
    assert rows["DG-01"]["owner"]["name"] == "Eng" and rows["DG-01"]["next_due_on"] == d(30)
    assert rows["RG-20"]["is_standard"] and rows["RG-20"]["cal_type"] == "internal"
    assert rows["CK-01"]["kind"] == "checking" and rows["CK-01"]["document"]["id"] == drw["id"]
    r = ok(client.post(f"{G}/import", headers=eng, files=files, data={"apply": "true"}))
    assert r["created"] == 0 and r["updated"] == 3  # 依編號更新
    assert client.post(f"{G}/import", headers=eng, files={"file": ("a.xlsx", b"nope")}).status_code == 422

    x = client.get(f"{G}/export.xlsx", headers=eng)
    assert x.status_code == 200
    wb2 = load_workbook(io.BytesIO(x.content))
    assert wb2.sheetnames == ["量具與治具", "校正與點檢紀錄"]
    assert [c.value for c in wb2.worksheets[0][2]][:3] == ["CK-01", "孔位檢具", "檢具"]

    r = client.get(f"{G}/labels.pdf", headers=eng, params={"ids": ",".join(str(g["id"]) for g in rows.values())})
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    assert client.get(f"{G}/labels.pdf", headers=eng, params={"ids": ""}).status_code == 422
    assert client.get(f"{G}/labels.pdf", headers=eng, params={"ids": "a"}).status_code == 422

    # 清單查詢數不隨筆數增加
    qc = perf_bench.QueryCounter(engine)
    try:
        with qc.capture():
            ok(client.get(G, headers=eng))
        n1 = len(qc.items)
        for i in range(6):
            new(client, eng, name=f"量具 {i}", owner_id=uid(client, eng), next_due_on=d(i))
        qc.items.clear()
        with qc.capture():
            ok(client.get(G, headers=eng))
        assert len(qc.items) <= n1 + 2
    finally:
        qc.close()


def test_validity_rules_and_migration(client, admin):
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.main import ALEMBIC_INI
    from app.models import Gauge

    g = Gauge(number="T", name="t", kind="gauge", status="active", cal_type="external", next_due_on=T + timedelta(days=10))
    assert gs.validity(g, T, 14)[0] == "due_soon" and gs.validity(g, T, 5)[0] == "valid"
    g.cal_type = "none"
    assert gs.validity(g, T)[0] == "valid"
    g.kind, g.needs_review = "fixture", True
    assert gs.validity(g, T)[0] == "invalid"
    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0062")
    names = set(inspect(engine).get_table_names())
    assert "gauges" not in names and "gauge_uses" not in names
    assert "gauge_id" not in {c["name"] for c in inspect(engine).get_columns("inspection_items")}
    command.upgrade(cfg, "head")
    assert {"gauges", "gauge_events", "gauge_uses"} <= set(inspect(engine).get_table_names())

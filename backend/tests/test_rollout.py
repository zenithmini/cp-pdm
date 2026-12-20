# ruff: noqa: E501
"""P72：全面上線（其他機種匯入計畫、NAS 改唯讀、主管線上簽核）。"""

import io
import os
from datetime import datetime, time, timedelta

import pytest
from openpyxl import load_workbook

from app.config import get_settings
from p3_helpers import user_id
from tests.test_calcs import ok
from tests.test_go_live import item


@pytest.fixture
def nas(tmp_path, monkeypatch):
    root = tmp_path / "nas"
    (root / "RT250" / "C軸").mkdir(parents=True)
    (root / "RT250" / "C軸" / "RSH320AB0002 主殼.SLDPRT").write_bytes(b"part rev 02")
    (root / "RT250" / "C軸" / "RSH320AC0001_蓋板.STEP").write_bytes(b"step cover")
    (root / "RT500").mkdir()
    (root / "RT500" / "RSH500AA0001 底座.SLDPRT").write_bytes(b"base")
    (root / "SW90").mkdir()
    (root / "SW90" / "RSW090AA0001 搖擺座.SLDPRT").write_bytes(b"swing")
    monkeypatch.setattr(get_settings(), "import_root", str(root))
    return root


def golive(client, h, code):
    return item(ok(client.get("/api/go-live", headers=h)), code)


def titles(client, h):
    return [n["title"] for n in ok(client.get("/api/notifications", headers=h))["items"]]


def counts(client, h):
    return ok(client.get("/api/dashboard/me", headers=h))["counts"]


def age(root, rel, days_before):
    """把檔案的修改時間改成切換日之前。"""
    from app.services.reports import today, tz

    t = datetime.combine(today() - timedelta(days=days_before), time(9), tzinfo=tz()).timestamp()
    os.utime(root / rel, (t, t))


def test_import_plans(client, admin, make_user, nas):
    from app.services import rollout
    from app.services.reports import today

    eng = make_user("eng")
    ok(client.post("/api/go-live/defaults", headers=admin))
    ok(client.get("/api/rollout/plans", headers=eng), 403)
    # 已有 SW90 的批次 → 建議時略過
    ok(client.post("/api/imports", headers=admin, json={"source": "mount", "source_path": "SW90"}))
    sug = ok(client.post("/api/rollout/plans/scan", headers=admin))
    assert [s["source_path"] for s in sug["items"]] == ["RT250", "RT500"] and sug["items"][0]["files"] == 2
    assert "SW90" in sug["skipped"]
    ok(client.post("/api/rollout/plans", headers=admin, json={"items": [{"name": "", "source_path": "x"}]}), 422)
    ok(client.post("/api/rollout/plans", headers=admin, json={"items": [{"name": "x", "source_path": "../etc"}]}), 422)
    eid = user_id(client, admin, "eng")
    made = ok(client.post("/api/rollout/plans", headers=admin, json={"items": [
        {"name": "RT250 四軸轉台", "source_path": "RT250", "est_files": 2, "owner_id": eid, "due_on": str(today() + timedelta(days=3))},
        {"name": "RT500", "source_path": "RT500", "est_files": 1, "owner_id": eid, "due_on": str(today() + timedelta(days=30))},
    ]}), 201)
    assert [p["state"] for p in made] == ["not_started", "not_started"] and made[0]["due_soon"] and not made[1]["due_soon"]
    # 再掃描：都已排入
    assert ok(client.post("/api/rollout/plans/scan", headers=admin))["items"] == []
    # 首頁待辦與提醒（一天一次）
    assert counts(client, eng)["import_plans_due"] == 1
    from app.db import SessionLocal

    with SessionLocal() as db:
        assert rollout.daily(db)["import_plan_reminders"] == 1
        db.commit()
        assert rollout.daily(db)["import_plan_reminders"] == 0
        db.commit()
    assert any("即將到期" in t and "RT250" in t for t in titles(client, eng))
    # 未完成時寫入上線驗收 → 不通過
    r = ok(client.post("/api/rollout/plans/record-go-live", headers=admin))
    assert r["status"] == "fail" and "RT250 四軸轉台（未開始）" in r["note"]
    assert golive(client, admin, "rollout.import")["latest"]["source"] == "rollout"
    # 建立批次 → 連回計畫；再按一次回傳同一批次
    pid = made[0]["id"]
    b = ok(client.post(f"/api/rollout/plans/{pid}/batch", headers=admin))
    assert b["name"] == "RT250 四軸轉台" and ok(client.post(f"/api/rollout/plans/{pid}/batch", headers=admin))["id"] == b["id"]
    p = next(x for x in ok(client.get("/api/rollout/plans", headers=admin))["items"] if x["id"] == pid)
    assert p["state"] == "importing" and p["batch"]["id"] == b["id"]
    bid = b["id"]
    assert ok(client.post(f"/api/imports/{bid}/analyze", headers=admin))["status"] == "ready"
    assert ok(client.post(f"/api/imports/{bid}/start", headers=admin))["status"] == "done"
    p = next(x for x in ok(client.get("/api/rollout/plans", headers=admin))["items"] if x["id"] == pid)
    assert p["state"] == "checking" and p["batch"]["counts"]["done"] == 2
    ok(client.post(f"/api/imports/{bid}/sample", headers=admin, json={"size": 2}))
    rows = ok(client.get(f"/api/imports/{bid}/rows", headers=admin, params={"tab": "sampled"}))["items"]
    for x in rows:
        ok(client.patch(f"/api/imports/{bid}/rows/{x['id']}/check", headers=admin, json={"result": "ok"}))
    p = next(x for x in ok(client.get("/api/rollout/plans", headers=admin))["items"] if x["id"] == pid)
    assert p["state"] == "done" and not p["due_soon"]
    assert counts(client, eng)["import_plans_due"] == 0
    # RT500 停用 → 只看啟用的計畫，全部完成 → 通過
    ok(client.put(f"/api/rollout/plans/{made[1]['id']}", headers=admin, json={"active": False}))
    r = ok(client.post("/api/rollout/plans/record-go-live", headers=admin))
    assert r["status"] == "pass" and "共匯入 2 個檔案" in r["note"]
    assert golive(client, admin, "rollout.import")["latest"]["status"] == "pass"
    ov = ok(client.get("/api/rollout/plans", headers=admin))
    assert ov["summary"] == {"total": 1, "done": 1, "overdue": 0, "files": 2, "est_files": 2}
    wb = load_workbook(io.BytesIO(client.get("/api/rollout/plans.xlsx", headers=admin).content))
    assert wb["匯入計畫"]["A2"].value == "RT250 四軸轉台" and wb["匯入計畫"]["F2"].value == "完成"
    # 沒有路徑的計畫不能建立批次；刪除
    nopath = ok(client.post("/api/rollout/plans", headers=admin, json={"items": [{"name": "上傳的機種"}]}), 201)[0]
    ok(client.post(f"/api/rollout/plans/{nopath['id']}/batch", headers=admin), 422)
    assert client.delete(f"/api/rollout/plans/{nopath['id']}", headers=admin).status_code == 204


def test_nas_readonly(client, admin, make_user, nas):
    from app.db import SessionLocal
    from app.services import rollout
    from app.services.reports import today

    eng = make_user("eng")
    ok(client.post("/api/go-live/defaults", headers=admin))
    ok(client.get("/api/rollout/nas", headers=eng), 403)
    n = ok(client.get("/api/rollout/nas", headers=admin))
    assert n["available"] and n["cutover"]["date"] is None and not any(c["ok"] for c in n["checks"])
    ok(client.post("/api/rollout/nas/scan", headers=admin), 409)
    ok(client.post("/api/rollout/nas/announce", headers=admin), 409)
    r = ok(client.post("/api/rollout/nas/record-go-live", headers=admin))
    assert r["status"] == "fail" and "還沒有設定切換日" in r["note"]
    # 切換日＝今天；所有舊檔改成三天前修改，只有 SW90 是今天新存的
    for rel in ("RT250/C軸/RSH320AB0002 主殼.SLDPRT", "RT250/C軸/RSH320AC0001_蓋板.STEP", "RT500/RSH500AA0001 底座.SLDPRT"):
        age(nas, rel, 3)
    n = ok(client.put("/api/rollout/nas/cutover", headers=admin, json={"date": str(today()), "message": "{date} 起新圖一律進 PDM"}))
    assert n["cutover"]["date"] == str(today())
    a = ok(client.post("/api/rollout/nas/announce", headers=admin))
    assert a["notified"] >= 2
    assert any("NAS 改唯讀" in t for t in titles(client, eng))
    s = ok(client.post("/api/rollout/nas/scan", headers=admin))
    assert s["files"] == 4 and s["new_files"] == 1 and s["folders"] == {"SW90": 1} and s["samples"][0]["path"].startswith("SW90/")
    assert any("仍有 1 個新檔" in t for t in titles(client, admin))
    r = ok(client.post("/api/rollout/nas/record-go-live", headers=admin))
    assert r["status"] == "fail" and "SW90 1 個" in r["note"]
    # 把新檔資料夾匯入 PDM
    b = ok(client.post("/api/rollout/nas/import", headers=admin, json={"folder": "SW90"}))
    assert b["name"].startswith("NAS 新檔 SW90")
    ok(client.post("/api/rollout/nas/import", headers=admin, json={"folder": "（根目錄）"}), 422)
    # 搬走新檔（同仁改存 PDM）→ 每日自動掃描乾淨 → 通過
    (nas / "SW90" / "RSW090AA0001 搖擺座.SLDPRT").unlink()
    with SessionLocal() as db:
        assert rollout.daily(db)["nas_scans"] == 1
        db.commit()
        assert rollout.daily(db)["nas_scans"] == 0  # 同一天不重複自動掃描
        db.commit()
    n = ok(client.get("/api/rollout/nas", headers=admin))
    assert all(c["ok"] for c in n["checks"]), n["checks"]
    assert n["scans"][0]["trigger"] == "auto" and n["scans"][0]["new_files"] == 0
    r = ok(client.post("/api/rollout/nas/record-go-live", headers=admin))
    assert r["status"] == "pass"
    assert golive(client, admin, "rollout.nas_policy")["latest"]["status"] == "pass"
    # 改切換日要重新公告
    n = ok(client.put("/api/rollout/nas/cutover", headers=admin, json={"date": str(today() + timedelta(days=5))}))
    assert n["cutover"]["announced_at"] is None and not n["checks"][1]["ok"]


def test_signoff(client, admin, make_user):
    from app.db import SessionLocal
    from app.services import rollout
    from app.services.reports import today

    boss2 = make_user("boss2")
    eng = make_user("eng")
    b1 = make_user("boss1x")
    ok(client.post("/api/go-live/defaults", headers=admin))
    i1, i2 = user_id(client, admin, "boss1x"), user_id(client, admin, "boss2")
    go = str(today() + timedelta(days=14))
    ok(client.post("/api/rollout/signoffs", headers=eng, json={"go_live_on": go, "signers": [{"user_id": i1}]}), 403)
    ok(client.post("/api/rollout/signoffs", headers=admin, json={"go_live_on": go, "signers": []}), 422)
    ok(client.post("/api/rollout/signoffs", headers=admin, json={"signers": [{"user_id": i1}]}), 422)
    ok(client.post("/api/rollout/signoffs", headers=admin, json={"go_live_on": go, "signers": [{"user_id": i1}, {"user_id": i1}]}), 422)
    so = ok(client.post("/api/rollout/signoffs", headers=admin, json={
        "title": "第一輪", "go_live_on": go, "signers": [{"user_id": i1, "role_label": "機構課主管"}, {"user_id": i2, "role_label": "品保主管"}]}), 201)
    assert so["status"] == "open" and so["snapshot"]["blocking"] > 0 and so["has_report"]
    ok(client.post("/api/rollout/signoffs", headers=admin, json={"go_live_on": go, "signers": [{"user_id": i1}]}), 409)
    sid = so["id"]
    # 權限：非簽核人看不到、不能簽
    assert ok(client.get("/api/rollout/signoffs", headers=eng))["items"] == []
    ok(client.get(f"/api/rollout/signoffs/{sid}", headers=eng), 403)
    ok(client.post(f"/api/rollout/signoffs/{sid}/sign", headers=eng, json={"decision": "approve"}), 403)
    mine = ok(client.get("/api/rollout/signoffs", headers=b1))
    assert len(mine["items"]) == 1 and mine["items"][0]["can_sign"] and "readiness" not in mine
    assert "readiness" in ok(client.get("/api/rollout/signoffs", headers=admin))
    assert counts(client, b1)["signoff_pending"] == 1
    assert any("請簽核" in t for t in titles(client, b1))
    rep = client.get(f"/api/rollout/signoffs/{sid}/report.xlsx", headers=b1)
    assert rep.status_code == 200 and load_workbook(io.BytesIO(rep.content)).sheetnames
    # 簽核人提醒：建立當天不提醒
    with SessionLocal() as db:
        assert rollout.daily(db)["signoff_reminders"] == 0
        db.commit()
        assert rollout.daily(db, today() + timedelta(days=1))["signoff_reminders"] == 2
        db.commit()
    # 核准一位；退回要寫原因
    r = ok(client.post(f"/api/rollout/signoffs/{sid}/sign", headers=b1, json={"decision": "approve", "comment": "OK"}))
    assert r["approved"] == 1 and r["status"] == "open" and not r["can_sign"]
    ok(client.post(f"/api/rollout/signoffs/{sid}/sign", headers=b1, json={"decision": "approve"}), 409)
    ok(client.post(f"/api/rollout/signoffs/{sid}/sign", headers=boss2, json={"decision": "reject"}), 422)
    r = ok(client.post(f"/api/rollout/signoffs/{sid}/sign", headers=boss2, json={"decision": "reject", "comment": "訓練還沒辦完"}))
    assert r["status"] == "rejected"
    g = golive(client, admin, "rollout.signoff")["latest"]
    assert g["status"] == "fail" and "品保主管 Boss2 退回：訓練還沒辦完" in g["note"]
    assert any("被退回" in t for t in titles(client, admin))
    assert counts(client, b1)["signoff_pending"] == 0
    # 第二輪：取消一次，再發起並全部核准
    so2 = ok(client.post("/api/rollout/signoffs", headers=admin, json={"go_live_on": go, "signers": [{"user_id": i1}]}), 201)
    assert ok(client.post(f"/api/rollout/signoffs/{so2['id']}/cancel", headers=admin))["status"] == "cancelled"
    ok(client.post(f"/api/rollout/signoffs/{so2['id']}/sign", headers=b1, json={"decision": "approve"}), 409)
    so3 = ok(client.post("/api/rollout/signoffs", headers=admin, json={"title": "第三輪", "go_live_on": go, "signers": [{"user_id": i1}, {"user_id": i2}]}), 201)
    ok(client.post(f"/api/rollout/signoffs/{so3['id']}/sign", headers=b1, json={"decision": "approve"}))
    r = ok(client.post(f"/api/rollout/signoffs/{so3['id']}/sign", headers=boss2, json={"decision": "approve"}))
    assert r["status"] == "approved"
    g = golive(client, admin, "rollout.signoff")["latest"]
    assert g["status"] == "pass" and f"預定上線日 {go}" in g["note"] and g["source"] == "rollout"
    assert any(f"預定 {go} 全面上線" in t for t in titles(client, eng))
    assert [x["status"] for x in ok(client.get("/api/rollout/signoffs", headers=admin))["items"]] == ["approved", "cancelled", "rejected"]


def test_migration_downgrade():
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import inspect

    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0056")
    assert "import_plans" not in inspect(engine).get_table_names()
    command.upgrade(cfg, "head")
    assert {"import_plans", "rollout_settings", "nas_scans", "go_live_signoffs", "go_live_signatures"} <= set(inspect(engine).get_table_names())

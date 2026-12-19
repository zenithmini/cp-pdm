"""P66：上線驗收頁與部署後自動檢查。"""

import io

from openpyxl import load_workbook

from tests.test_calcs import ok

PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")


def item(ov, code):
    return next(i for i in ov["items"] if i["code"] == code)


def stage(ov, key):
    return next(s for s in ov["stages"] if s["key"] == key)


def record(client, h, iid, status, note="", file=None, code=200):
    files = {"file": file} if file else None
    return ok(client.post(f"/api/go-live/items/{iid}/results", headers=h, data={"status": status, "note": note}, files=files), code)


def test_defaults_results_and_permissions(client, admin, make_user):
    eng = make_user("eng")
    viewer = make_user("view", role="viewer")
    assert ok(client.get("/api/go-live", headers=eng))["items"] == []
    ok(client.post("/api/go-live/defaults", headers=eng), 403)
    ov = ok(client.post("/api/go-live/defaults", headers=admin))
    n = ov["added"]
    assert n >= 50 and {s["key"] for s in ov["stages"]} == {"deploy", "pilot", "rollout"}
    assert ok(client.post("/api/go-live/defaults", headers=admin))["added"] == 0  # 重複載入不重複建立
    flow = item(ov, "flow.review")
    assert flow["stage"] == "pilot" and flow["kind"] == "manual" and flow["latest"] is None
    # 外部系統未設定時標示
    assert item(ov, "cad.part")["system_configured"] is False and item(ov, "flow.upload")["system_configured"] is True
    # 未指派的工程師、viewer 不能填
    record(client, eng, flow["id"], "pass", code=403)
    record(client, viewer, flow["id"], "pass", code=403)
    me = ok(client.get("/api/auth/me", headers=eng))
    ok(client.put(f"/api/go-live/items/{flow['id']}", headers=eng, json={"assignee_id": me["id"]}), 403)
    d = ok(client.put(f"/api/go-live/items/{flow['id']}", headers=admin, json={"assignee_id": me["id"]}))
    assert d["assignee"]["id"] == me["id"]
    assert ok(client.get("/api/dashboard/me", headers=eng))["counts"]["go_live"] == 1
    assert ok(client.get("/api/go-live", headers=eng))["mine_pending"] == 1
    # 不通過要說明；附截圖
    record(client, eng, flow["id"], "fail", code=422)
    d = record(client, eng, flow["id"], "fail", "退回通知沒收到", ("shot.png", PNG, "image/png"))
    assert d["latest"]["status"] == "fail" and d["latest"]["attachment"]["name"] == "shot.png"
    rid = d["history"][0]["id"]
    att = client.get(f"/api/go-live/results/{rid}/attachment", headers=viewer)
    assert att.status_code == 200 and att.content == PNG and att.headers["content-type"] == "image/png"
    record(client, eng, flow["id"], "pass", file=("x.txt", b"hi", "text/plain"), code=422)
    ov = ok(client.get("/api/go-live", headers=viewer))
    assert [f["title"] for f in ov["failing"]] == [flow["title"]] and stage(ov, "pilot")["fail"] == 1
    d = record(client, eng, flow["id"], "pass", "修正 SMTP 後收到")
    assert [h["status"] for h in d["history"]] == ["pass", "fail"] and d["latest"]["tester"]["id"] == me["id"]
    assert ok(client.get("/api/dashboard/me", headers=eng))["counts"]["go_live"] == 0
    record(client, admin, flow["id"], "maybe", code=422)


def test_stage_ready_custom_items_and_report(client, admin, make_user):
    ok(client.post("/api/go-live/defaults", headers=admin))
    ov = ok(client.get("/api/go-live", headers=admin))
    dep = stage(ov, "deploy")
    assert dep["ready"] is False and dep["blocking"] == dep["required"]
    for it in [i for i in ov["items"] if i["stage"] == "deploy"]:
        if it["required"]:
            record(client, admin, it["id"], "na" if it["system"] else "pass", "此系統不使用" if it["system"] else "")
    ov = ok(client.get("/api/go-live", headers=admin))
    assert stage(ov, "deploy")["ready"] is True and stage(ov, "pilot")["ready"] is False
    # 自訂項目、停用、刪除
    c = ok(client.post("/api/go-live/items", headers=admin, json={"stage": "deploy", "module": "部署", "title": "UPS 斷電測試", "required": True}))
    assert c["code"].startswith("custom.") and c["kind"] == "manual"
    assert stage(ok(client.get("/api/go-live", headers=admin)), "deploy")["ready"] is False
    ok(client.put(f"/api/go-live/items/{c['id']}", headers=admin, json={"active": False}))
    assert stage(ok(client.get("/api/go-live", headers=admin)), "deploy")["ready"] is True
    ok(client.post("/api/go-live/items", headers=admin, json={"stage": "x", "title": "a"}), 422)
    ok(client.post("/api/go-live/items", headers=admin, json={"title": " "}), 422)
    ok(client.delete(f"/api/go-live/items/{c['id']}", headers=admin))
    ok(client.get(f"/api/go-live/items/{c['id']}", headers=admin), 404)
    # 匯出報告
    x = client.get("/api/go-live/report.xlsx", headers=admin)
    wb = load_workbook(io.BytesIO(x.content))
    assert wb.sheetnames == ["總覽", "部署驗證", "試點", "全面上線前"]
    assert wb["總覽"]["H5"].value == "可進入下一階段"
    rows = [[c.value for c in r] for r in wb["部署驗證"].iter_rows(min_row=2)]
    assert any(r[8] == "不適用" and "（未設定）" in (r[6] or "") for r in rows)


def test_auto_results(client, admin, make_user):
    eng = make_user("eng")
    ok(client.post("/api/go-live/defaults", headers=admin))
    body = {"host": "pdm.local", "results": [
        {"code": "auto.database", "status": "pass", "note": "PostgreSQL 16"},
        {"code": "flow.review", "status": "pass"},  # 人工項目不接受自動回寫
        {"code": "nope", "status": "pass"},
    ]}
    ok(client.post("/api/go-live/auto-results", headers=eng, json=body), 403)
    r = ok(client.post("/api/go-live/auto-results", headers=admin, json=body))
    assert r == {"written": 1, "unchanged": 0, "unknown": ["flow.review", "nope"]}
    assert ok(client.post("/api/go-live/auto-results", headers=admin, json=body))["unchanged"] == 1
    db_item = item(ok(client.get("/api/go-live", headers=admin)), "auto.database")
    assert db_item["latest"]["source"] == "auto" and db_item["latest"]["note"] == "PostgreSQL 16（pdm.local）"
    ok(client.post("/api/go-live/auto-results", headers=admin, json={"results": [{"code": "auto.database", "status": "bad"}]}), 422)


def test_go_live_check_tool(client, admin, capsys):
    """部署檢查工具對測試用的後端跑一次（TestClient 代替真正的網路連線）。"""
    from app.tools import go_live_check as glc

    args = glc.parse(["--user", "admin", "--password", "admin123", "--wait", "3", "--host", "test-host",
                      "--host-results", '[{"code":"auto.env","status":"pass","label":".env","note":"權限 600"}]'])
    chk = glc.Checker(args)
    chk.http = client
    try:
        code = chk.run()
    finally:
        client.headers.pop("Authorization", None)
    out = capsys.readouterr().out
    rows = {r["code"]: r for r in chk.report.rows}
    assert rows["auto.env"]["status"] == "pass" and rows["auto.database"]["status"] == "pass"
    assert rows["auto.upload"]["status"] == "pass", rows["auto.upload"]
    assert rows["auto.search"]["status"] == "pass" and rows["auto.email"]["status"] == "na" and rows["auto.ldap"]["status"] == "na"
    assert rows["auto.backup_recent"]["status"] == "fail"  # 測試環境沒有備份紀錄
    assert code == 1 and "PDM 部署檢查結果" in out and "已寫入「上線驗收」頁" in out
    ov = ok(client.get("/api/go-live", headers=admin))
    assert ov["items"] and item(ov, "auto.upload")["latest"]["status"] == "pass"
    assert item(ov, "auto.upload")["latest"]["note"].endswith("（test-host）")
    # 第二次執行：沿用同一份測試文件（簽入新版本）
    chk2 = glc.Checker(glc.parse(["--user", "admin", "--password", "admin123", "--wait", "3", "--no-write"]))
    chk2.http = client
    try:
        chk2.run()
    finally:
        client.headers.pop("Authorization", None)
    up = next(r for r in chk2.report.rows if r["code"] == "auto.upload")
    assert up["status"] == "pass" and "簽入新版本" in up["note"]
    # 登入失敗 → 無法檢查
    chk3 = glc.Checker(glc.parse(["--user", "admin", "--password", "wrong", "--no-write"]))
    chk3.http = client
    assert chk3.run() == 2


def test_migration_downgrade():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0051")
    assert not {"go_live_items", "go_live_results"} & set(inspect(engine).get_table_names())
    command.upgrade(cfg, "head")
    assert {"go_live_items", "go_live_results"} <= set(inspect(engine).get_table_names())

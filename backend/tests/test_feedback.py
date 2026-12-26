# ruff: noqa: E501
"""P68：試點意見回報。"""

import io
from datetime import date, timedelta

from openpyxl import load_workbook

from app.services.workcal import WEEKDAYS
from app.services.reports import today as local_today
from tests.test_calcs import ok
from tests.test_go_live import PNG, record, stage

PDF = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"


def titles(client, h):
    return [n["title"] for n in ok(client.get("/api/notifications", headers=h))["items"]]


def me(client, h):
    return ok(client.get("/api/auth/me", headers=h))


def submit(client, h, code=201, files=None, **data):
    data = {"title": "預覽卡住", "kind": "issue", "severity": "normal", **data}
    return ok(client.post("/api/feedback", headers=h, data=data, files=files), code)


def test_create_permissions_notify_and_flow(client, admin, make_user):
    eng = make_user("eng")
    other = make_user("other")
    handler = make_user("handler")
    # 自動截圖＋多個附件
    f = submit(client, eng, files=[("screenshot", ("screen.jpg", PNG, "image/jpeg")), ("files", ("b.png", PNG, "image/png")),
                                   ("files", ("spec.pdf", PDF, "application/pdf"))],
               body="開啟 3D 預覽轉圈不停", steps="1. 開文件\n2. 按預覽", page_url="/documents/12", page_title="文件 RSH320", client_info="UA；1440×900")
    assert f["number"] == "FB-0001" and f["status"] == "new" and f["severity_label"] == "一般"
    assert f["due_on"] == (local_today() + timedelta(days=7)).isoformat()
    assert [(x["name"], x["auto"]) for x in f["files"]] == [("screen.jpg", True), ("b.png", False), ("spec.pdf", False)]
    assert f["reporter"]["name"] == "Eng" and f["page_title"] == "文件 RSH320" and f["can_reopen"] is False and f["can_handle"] is False
    # 類型、大小、必填
    submit(client, eng, 422, files=[("files", ("a.exe", b"MZ", "application/octet-stream"))])
    submit(client, eng, 413, files=[("files", ("big.png", b"0" * (10 * 1024 * 1024 + 1), "image/png"))])
    submit(client, eng, 422, title=" ")
    submit(client, eng, 422, severity="x")
    # 新回報通知管理員
    assert any(t.startswith("新的意見回報 FB-0001") for t in titles(client, admin))
    # 嚴重：標題加【嚴重】、期限 2 個工作天
    c = submit(client, other, title="BOM 數量錯", severity="critical")
    assert any(t.startswith("【嚴重】新的意見回報") for t in titles(client, admin))
    due = date.fromisoformat(c["due_on"])
    assert due > local_today() and due.weekday() < 5 and (due - local_today()).days <= 4
    assert submit(client, other, title="想要快捷鍵", kind="idea", severity="minor")["due_on"] is None
    # 權限：只看得到自己的
    assert [x["number"] for x in ok(client.get("/api/feedback", headers=eng))["items"]] == ["FB-0001"]
    assert ok(client.get("/api/feedback?scope=all", headers=eng))["total"] == 1
    assert ok(client.get("/api/feedback?scope=all", headers=admin))["total"] == 3
    ok(client.get(f"/api/feedback/{c['id']}", headers=eng), 404)
    att = f["files"][0]["id"]
    assert client.get(f"/api/feedback/attachments/{att}", headers=eng).content == PNG
    ok(client.get(f"/api/feedback/attachments/{att}", headers=other), 404)
    ok(client.get("/api/feedback/stats", headers=eng), 403)
    # 只有管理員／負責人可處理
    ok(client.put(f"/api/feedback/{f['id']}", headers=eng, json={"status": "accepted"}), 403)
    hid = me(client, handler)["id"]
    d = ok(client.put(f"/api/feedback/{f['id']}", headers=admin, json={"assignee_id": hid, "status": "accepted"}))
    assert d["assignee"]["id"] == hid and d["status"] == "accepted" and d["comments"][-1]["system"] is True
    assert any("指派給你" in t for t in titles(client, handler))
    assert any("狀態改為「處理中」" in t for t in titles(client, eng))
    # 負責人看得到、可以改狀態，不能改嚴重度
    assert ok(client.get("/api/feedback?scope=assigned", headers=handler))["total"] == 1
    ok(client.get(f"/api/feedback/{f['id']}", headers=handler))
    ok(client.put(f"/api/feedback/{f['id']}", headers=handler, json={"severity": "critical"}), 403)
    assert ok(client.get("/api/dashboard/me", headers=handler))["counts"]["feedback"] == 1
    # 管理員回覆附圖 → 回報人未讀
    d = ok(client.post(f"/api/feedback/{f['id']}/comments", headers=admin, data={"body": "請提供檔案大小"}, files=[("files", ("r.png", PNG, "image/png"))]), 201)
    assert d["comments"][-1]["body"] == "請提供檔案大小" and d["comments"][-1]["files"][0]["name"] == "r.png"
    assert any("有新回覆" in t for t in titles(client, eng))
    assert ok(client.get("/api/dashboard/me", headers=eng))["counts"]["feedback_replies"] == 1
    assert ok(client.get("/api/feedback", headers=eng))["items"][0]["unread"] is True
    ok(client.get(f"/api/feedback/{f['id']}", headers=eng))  # 看過就算已讀
    assert ok(client.get("/api/dashboard/me", headers=eng))["counts"]["feedback_replies"] == 0
    # 回報人補充 → 通知負責人
    ok(client.post(f"/api/feedback/{f['id']}/comments", headers=eng, data={"body": "大約 80 MB"}), 201)
    assert any("有新的補充" in t for t in titles(client, handler))
    ok(client.post(f"/api/feedback/{f['id']}/comments", headers=eng, data={"body": " "}), 422)
    # 解決 → 回報人可重新開啟
    d = ok(client.put(f"/api/feedback/{f['id']}", headers=handler, json={"status": "resolved", "resolution": "已調整預覽逾時"}))
    assert d["status"] == "resolved" and d["resolved_at"] and d["resolution"] == "已調整預覽逾時"
    d = ok(client.get(f"/api/feedback/{f['id']}", headers=eng))
    assert d["can_reopen"] is True
    ok(client.post(f"/api/feedback/{f['id']}/reopen", headers=eng, json={"reason": ""}), 422)
    ok(client.post(f"/api/feedback/{f['id']}/reopen", headers=other, json={"reason": "x"}), 404)
    d = ok(client.post(f"/api/feedback/{f['id']}/reopen", headers=eng, json={"reason": "還是會卡"}))
    assert d["status"] == "accepted" and d["resolved_at"] is None and "重新開啟" in d["comments"][-1]["body"]
    assert any("被重新開啟" in t for t in titles(client, handler))
    ok(client.post(f"/api/feedback/{f['id']}/reopen", headers=eng, json={"reason": "x"}), 409)
    # 重複：要選另一筆；負責人不能標重複
    ok(client.put(f"/api/feedback/{f['id']}", headers=admin, json={"status": "duplicate"}), 422)
    ok(client.put(f"/api/feedback/{f['id']}", headers=handler, json={"status": "duplicate", "duplicate_of_id": c["id"]}), 403)
    d = ok(client.put(f"/api/feedback/{f['id']}", headers=admin, json={"duplicate_of_id": c["id"]}))
    assert d["status"] == "duplicate" and d["duplicate_of"]["number"] == c["number"]
    assert any("FB-0002" in t and "重複" in t for t in titles(client, eng))
    # 篩選與搜尋
    assert ok(client.get("/api/feedback?scope=all&status=open", headers=admin))["total"] == 2
    assert ok(client.get("/api/feedback?scope=all&severity=critical", headers=admin))["items"][0]["title"] == "BOM 數量錯"
    assert ok(client.get("/api/feedback?scope=all&q=快捷", headers=admin))["total"] == 1
    assert ok(client.get("/api/feedback?scope=all&kind=idea", headers=admin))["total"] == 1


def test_severity_due_overdue_reminders_stats_and_report(client, admin, make_user):
    from app.db import SessionLocal
    from app.models import Feedback
    from app.services import feedback as fb

    assert WEEKDAYS.add_workdays(date(2026, 12, 18), 2) == date(2026, 12, 22)  # 週五 + 2 工作天 = 下週二
    eng = make_user("eng")
    a = submit(client, eng, title="A")
    b = submit(client, eng, title="B", severity="minor")
    # 改嚴重度時重算期限；可手動改期限
    d = ok(client.put(f"/api/feedback/{b['id']}", headers=admin, json={"severity": "critical"}))
    assert d["due_on"] is not None
    past = (local_today() - timedelta(days=3)).isoformat()
    d = ok(client.put(f"/api/feedback/{a['id']}", headers=admin, json={"due_on": past}))
    assert d["overdue"] is True
    assert [x["number"] for x in ok(client.get("/api/feedback?scope=all&overdue=1", headers=admin))["items"]] == [a["number"]]
    # 每日提醒：一天一次
    with SessionLocal() as db:
        assert fb.send_reminders(db) == {"feedback_overdue": 1}
        assert fb.send_reminders(db) == {"feedback_overdue": 0}
        assert fb.send_reminders(db, local_today() + timedelta(days=1)) == {"feedback_overdue": 1}
        db.commit()
    assert any(t.startswith("意見回報逾期未處理") for t in titles(client, admin))
    from app.tasks import deliverable_reminders_task

    assert "feedback_overdue" in deliverable_reminders_task()
    ok(client.put(f"/api/feedback/{a['id']}", headers=admin, json={"status": "resolved", "resolution": "OK"}))
    s = ok(client.get("/api/feedback/stats", headers=admin))
    assert s["total"] == 2 and s["open"] == 1 and s["critical_open"] == 1 and s["overdue"] == 0
    assert s["by_status"]["resolved"] == 1 and s["week_new"] == 2 and s["week_resolved"] == 1 and s["avg_days"] is not None
    assert ok(client.get("/api/dashboard/me", headers=admin))["counts"]["feedback"] == 1
    r = client.get("/api/feedback/report.xlsx", headers=admin)
    assert r.status_code == 200
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["總覽", "未結案", "本週解決", "全部"]
    assert wb["未結案"]["E2"].value == "B" and wb["本週解決"]["E2"].value == "A" and wb["全部"].max_row == 3
    assert any(c.value == "尚有 1 件嚴重回報未結案" for row in wb["總覽"].iter_rows() for c in row)
    assert client.get("/api/feedback/report.xlsx", headers=eng).status_code == 403
    with SessionLocal() as db:
        assert db.query(Feedback).count() == 2


def test_go_live_link_and_pilot_blocking(client, admin, make_user):
    eng = make_user("eng")
    ok(client.post("/api/go-live/defaults", headers=admin))
    ov = ok(client.get("/api/go-live", headers=admin))
    for it in [i for i in ov["items"] if i["stage"] == "pilot" and i["required"]]:
        record(client, admin, it["id"], "na" if it["system"] else "pass", "此系統不使用" if it["system"] else "")
    ov = ok(client.get("/api/go-live", headers=admin))
    assert stage(ov, "pilot")["ready"] is True and ov["critical_feedback"] == 0
    flow = next(i for i in ov["items"] if i["code"] == "flow.review")
    assert "意見回報" in next(i for i in ov["items"] if i["code"] == "flow.feedback")["steps"]
    f = submit(client, eng, title="送審後看不到", severity="critical", go_live_item_id=flow["id"])
    assert f["go_live_item"]["code"] == "flow.review"
    submit(client, eng, 422, go_live_item_id=999999)
    ov = ok(client.get("/api/go-live", headers=admin))
    p = stage(ov, "pilot")
    assert p["ready"] is False and p["critical_feedback"] == 1 and p["blocking"] == 0
    assert stage(ov, "deploy")["critical_feedback"] == 0
    assert next(i for i in ov["items"] if i["id"] == flow["id"])["feedback_open"] == 1
    assert ok(client.get(f"/api/go-live/items/{flow['id']}", headers=admin))["feedback_open"] == 1
    assert ok(client.get(f"/api/feedback?scope=all&item_id={flow['id']}", headers=admin))["total"] == 1
    # 解決後恢復
    ok(client.put(f"/api/feedback/{f['id']}", headers=admin, json={"status": "resolved", "resolution": "權限設定修正"}))
    ov = ok(client.get("/api/go-live", headers=admin))
    assert stage(ov, "pilot")["ready"] is True and next(i for i in ov["items"] if i["id"] == flow["id"])["feedback_open"] == 0
    r = client.get("/api/go-live/report.xlsx", headers=admin)
    assert r.status_code == 200


def test_migration_downgrade():
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import inspect

    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0053")
    assert "feedbacks" not in inspect(engine).get_table_names()
    command.upgrade(cfg, "head")
    assert {"feedbacks", "feedback_comments", "feedback_attachments"} <= set(inspect(engine).get_table_names())

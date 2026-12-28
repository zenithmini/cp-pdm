"""P106 工作行事曆、請假、加班核准、自動週報與設計變更單。"""

import io
from datetime import date, datetime, timedelta, timezone

import pytest
from docx import Document as Docx
from openpyxl import load_workbook
from pypdf import PdfReader

from app.db import SessionLocal
from app.models import DocumentVersion, Notification, Overtime, WeeklyReport, WorkTask
from app.services import overtime, reports, weekly_reports, workcal
from tests.p3_helpers import upload
from tests.test_p105_work_tasks import TODAY, add, fixed_today, ok, pid, release, rep, team  # noqa: F401

pytestmark = pytest.mark.job_permissions
CSV = "西元日期,星期,是否放假,備註\n20261210,四,2,測試假日\n20261212,六,0,補行上班\n20261213,日,2,\n20261214,一,0,\n"
CUTOFF = datetime(2026, 12, 11, 16, 0, tzinfo=reports.tz())  # 週五


def text_of(pdf: bytes) -> str:
    return "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf)).pages)


def imp(client, h, body, save=True, code=200):
    return ok(client.post(f"/api/work-calendar/import?save={str(save).lower()}", headers=h, files={"file": ("c.csv", body, "text/csv")}), code)


def ot(client, h, code=201, **kw):
    return ok(client.post("/api/overtime", headers=h, json={"date": "2026-12-11", "start": "18:00", "end": "21:00", "content": "趕圖", **kw}), code)


def decide(client, h, oid, action, code=200, reason=""):
    return ok(client.post(f"/api/overtime/{oid}/decide", headers=h, json={"action": action, "reason": reason}), code)


def titles(uid):
    with SessionLocal() as db:
        return [n.title for n in db.query(Notification).filter_by(user_id=uid).order_by(Notification.id)]


# ---------------------------------------------------------------- 行事曆、請假


def test_calendar_import(client, team):  # noqa: F811
    h, _ = team
    imp(client, h["mgr"], CSV.encode(), code=403)
    pre = imp(client, h["admin"], CSV.encode("cp950"), save=False)
    assert [(d["day"], d["kind"], d["name"]) for d in pre["days"]] == [("2026-12-10", "holiday", "測試假日"), ("2026-12-12", "workday", "補行上班")]
    assert pre["warnings"] and not ok(client.get("/api/work-calendar?month=2026-12", headers=h["eng"]))["days"]
    ok(client.put("/api/work-calendar/days", headers=h["admin"], json={"day": "2027-01-01", "off": True, "name": "元旦"}))
    imp(client, h["admin"], CSV.encode("utf-8-sig"))
    imp(client, h["admin"], CSV.encode("utf-8-sig"))  # 重複匯入不會多出來
    assert len(ok(client.get("/api/work-calendar?month=2026-12", headers=h["eng"]))["days"]) == 2
    assert ok(client.get("/api/work-calendar?month=2027-01", headers=h["eng"]))["days"][0]["name"] == "元旦"  # 別的年度不動
    for bad in ("", "日期,星期\n20261210,四\n", "西元日期,是否放假\n20261399,2\n", "西元日期,是否放假\n20261210,x\n"):
        imp(client, h["admin"], bad.encode(), code=422)
    with SessionLocal() as db:
        cal = workcal.load(db)
    assert cal.next_workday(date(2026, 12, 9)) == date(2026, 12, 11)
    assert cal.add_workdays(date(2026, 12, 11), 1) == date(2026, 12, 12)
    assert cal.add_workdays(date(2026, 12, 14), -2) == date(2026, 12, 11)
    assert cal.workdays_between(date(2026, 12, 9), date(2026, 12, 14)) == 3
    # 改回平常的樣子就移除例外
    ok(client.put("/api/work-calendar/days", headers=h["admin"], json={"day": "2026-12-12", "off": True, "name": ""}))
    assert len(ok(client.get("/api/work-calendar?month=2026-12", headers=h["eng"]))["days"]) == 1


def leave(client, h, code=201, **kw):
    return ok(client.post("/api/leave", headers=h, json={"start": "2026-12-09", "end": "2026-12-09", **kw}), code)


def test_leave_and_capacity(client, team, pid):  # noqa: F811
    h, ids = team
    imp(client, h["admin"], CSV.encode())
    assert leave(client, h["eng"], end="2026-12-11") == {"days": 2}  # 跳過 12/10 假日
    leave(client, h["eng2"], part="am")
    leave(client, h["look"], user_id=ids["eng"], code=403)
    leave(client, h["mgr"], user_id=ids["look"], part="am")
    leave(client, h["mgr"], user_id=ids["look"], part="pm")  # 上午加下午是全天
    leave(client, h["eng"], start="2026-12-13", end="2026-12-13", code=422)
    mine = ok(client.get("/api/work-calendar?month=2026-12", headers=h["eng"]))
    assert {x["user"]["id"] for x in mine["leave"]} == {ids["eng"]} and mine["years"] == [2026]
    every = ok(client.get("/api/work-calendar?month=2026-12", headers=h["mgr"]))["leave"]
    assert len(every) == 4 and [x["part"] for x in every if x["user"]["id"] == ids["look"]] == ["full"]
    ok(client.delete(f"/api/leave/{mine['leave'][0]['id']}", headers=h["eng2"]), 404)
    # 派工提醒：專案負責人只知道有請假，主管看得到日期，其他人不能查
    q = f"/api/leave/check?user_id={ids['eng2']}&start=2026-12-07&end=2026-12-10"
    assert ok(client.get(q, headers=h["eng"])) == {"on_leave": True, "days": [], "due_off": True}
    assert len(ok(client.get(q, headers=h["mgr"]))["days"]) == 1
    ok(client.get(q, headers=h["look"]), 403)
    # 可用時數：本週一到六扣 12/10 共 5 天
    o = ot(client, h["eng"])
    decide(client, h["mgr"], o["id"], "approve")
    ot(client, h["eng2"])  # 待核准的不加
    data = ok(client.get("/api/reports/work-overview", headers=h["mgr"]))
    cap = {p["owner"]["id"]: p["capacity"][0] for p in data["people"]}
    assert cap[ids["eng"]] == {"hours": 27.0, "leave": 16.0, "overtime": 3.0, "on_leave": True}
    assert cap[ids["eng2"]]["hours"] == 36.0 and data["calendar_missing"] == [2027]
    add(client, h["mgr"], owner_id=ids["eng2"], project_id=pid)
    lead = {p["owner"]["id"]: p["capacity"][0] for p in ok(client.get("/api/reports/work-overview", headers=h["eng"]))["people"]}
    assert lead[ids["eng2"]] == {"hours": 36.0, "leave": None, "overtime": None, "on_leave": True}


def test_shift_skips_holiday(client, team, pid):  # noqa: F811
    h, _ = team
    imp(client, h["admin"], CSV.encode())
    a = add(client, h["mgr"], project_id=pid, start_date="2026-12-07", due_date="2026-12-08")
    b = add(client, h["mgr"], project_id=pid, start_date="2026-12-09", due_date="2026-12-09", depends_on_ids=[a["id"]])
    r = ok(client.post(f"/api/tasks/{a['id']}/reschedule", headers=h["mgr"], json={"start_date": "2026-12-07", "due_date": "2026-12-09"}))
    assert [(x["title"], x["new_due"]) for x in r["affected"]] == [(b["title"], "2026-12-11")]


# ---------------------------------------------------------------- 加班


def test_overtime_flow(client, team, pid):  # noqa: F811
    h, ids = team
    o = ot(client, h["look"], start="22:00", end="02:00", break_minutes=30, project_id=pid)  # 只有可看的人也能填自己的
    assert o["status"] == "pending" and o["next_day"] and o["hours"] == 3.5
    assert any("加班待核准" in t for t in titles(ids["mgr"]))
    ot(client, h["look"], date="2026-12-12", start="01:00", end="03:00", code=409)  # 跨日重疊
    ot(client, h["look"], date="2026-12-12", start="02:00", end="03:00")  # 剛好接著可以
    for bad in ({"break_minutes": 180}, {"content": " "}, {"start": "8點"}, {"start": "06:00", "end": "05:00"}):
        ot(client, h["eng"], code=422, **bad)
    ot(client, h["look"], user_id=ids["eng"], code=403)
    ot(client, h["out"], code=403)
    decide(client, h["look"], o["id"], "approve", 403)
    decide(client, h["eng"], o["id"], "cancel", 404)
    decide(client, h["mgr"], o["id"], "reject", 422)
    assert decide(client, h["mgr"], o["id"], "approve")["status"] == "approved"
    decide(client, h["mgr"], o["id"], "approve", 409)
    body = {"date": "2026-12-11", "start": "22:00", "end": "01:00", "content": "改時間"}
    assert ok(client.put(f"/api/overtime/{o['id']}", headers=h["look"], json=body))["status"] == "pending"
    assert decide(client, h["look"], o["id"], "cancel")["status"] == "cancelled"
    ok(client.put(f"/api/overtime/{o['id']}", headers=h["look"], json=body), 409)
    ot(client, h["look"], start="22:00", end="02:00")  # 取消後時段空出來


def test_overtime_manager_and_month(client, team):  # noqa: F811
    h, ids = team
    own = ot(client, h["mgr"])
    decide(client, h["mgr"], own["id"], "approve", 403)
    decide(client, h["boss"], own["id"], "approve", 403)  # 唯讀的主管只能看
    assert ok(client.get("/api/dashboard/me", headers=h["admin"]))["counts"]["overtime_to_approve"] == 1  # 沒有其他主管，由管理員核准
    decide(client, h["admin"], own["id"], "approve")
    given = ot(client, h["mgr"], user_id=ids["eng"], date="2026-12-31", start="22:00", end="02:00")
    assert given["status"] == "approved" and any("安排你加班" in t for t in titles(ids["eng"]))
    no = ot(client, h["eng2"], date="2026-12-30")
    for who, n in (("mgr", 1), ("eng2", 1), ("eng", 0)):  # 看別的月份時也找得到待核准的；工程師只看得到自己的
        other = ok(client.get("/api/overtime?month=2026-11", headers=h[who]))
        assert not other["items"] and [x["id"] for x in other["pending"]] == [no["id"]] * n, who
    assert ok(client.get("/api/dashboard/me", headers=h["mgr"]))["counts"]["overtime_to_approve"] == 1
    assert ok(client.get("/api/dashboard/me", headers=h["admin"]))["counts"]["overtime_to_approve"] == 0
    assert ok(client.get(f"/api/access-review/handover/{ids['eng2']}", headers=h["admin"]))["manual"][-1]["items"][0]["id"] == no["id"]
    decide(client, h["mgr"], no["id"], "reject", reason="人手夠")
    dec = ok(client.get("/api/overtime?month=2026-12", headers=h["mgr"]))
    assert not dec["pending"]
    assert len(dec["items"]) == 3 and {t["user"]["id"]: t["approved"] for t in dec["totals"]} == {ids["mgr"]: 3, ids["eng"]: 4}
    assert not ok(client.get("/api/overtime?month=2027-01", headers=h["mgr"]))["items"]  # 跨年整筆歸開始日
    seen = ok(client.get(f"/api/overtime?month=2026-12&user_id={ids['mgr']}", headers=h["eng"]))["items"]
    assert [x["user"]["id"] for x in seen] == [ids["eng"]]
    ok(client.get("/api/overtime?month=bad", headers=h["mgr"]), 422)
    r = client.get("/api/overtime/export?month=2026-12", headers=h["mgr"])
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["加班明細", "每人合計"] and "02:00（次日）" in [c.value for row in wb["加班明細"] for c in row]
    t = text_of(client.get("/api/overtime/export?month=2026-12&format=pdf", headers=h["mgr"]).content)
    assert "加班規劃表" in t and "人手夠" not in t and "不代表實際出勤" in t


def test_overtime_reminder_once(client, team):  # noqa: F811
    h, ids = team
    o = ot(client, h["eng"])
    with SessionLocal() as db:
        db.get(Overtime, o["id"]).updated_at = datetime(2026, 12, 4, 2, tzinfo=timezone.utc)
        db.commit()
        assert overtime.send_reminders(db, date(2026, 12, 8)) == {"overtime_reminded": 0}
        assert overtime.send_reminders(db, TODAY) == {"overtime_reminded": 1}
        assert overtime.send_reminders(db, TODAY) == {"overtime_reminded": 0}
        db.commit()
    assert sum("還沒核准" in t for t in titles(ids["mgr"])) == 1


# ---------------------------------------------------------------- 週報


@pytest.fixture
def clock(monkeypatch):
    box = {"now": CUTOFF - timedelta(days=2)}
    monkeypatch.setattr(weekly_reports, "now_local", lambda: box["now"])
    return box


def run(clock, now=None):
    if now:
        clock["now"] = now
    with SessionLocal() as db:
        n = weekly_reports.run_due(db)["weekly_reports"]
        db.commit()
        return n


def listed(client, h):
    return ok(client.get("/api/weekly-reports", headers=h))["items"]


def test_weekly_schedule(client, team, pid, clock):  # noqa: F811
    h, ids = team
    add(client, h["mgr"], owner_id=ids["eng"], project_id=pid, due_date="2026-12-01")
    assert run(clock) == 0  # 剛更新，不補以前的
    assert run(clock, CUTOFF - timedelta(minutes=1)) == 0
    assert run(clock, CUTOFF + timedelta(minutes=3)) == 2  # 部門與 eng；沒工作的人不產生
    assert run(clock, CUTOFF + timedelta(minutes=13)) == 0
    # 停機三週：只補最近一期，並標示晚產生
    assert run(clock, CUTOFF + timedelta(days=23)) == 2
    rows = listed(client, h["mgr"])
    assert len(rows) == 4 and rows[0]["cutoff"].startswith("2027-01-01T16:00")
    ok(client.put("/api/weekly-reports/config", headers=h["eng"], json={"enabled": True, "weekday": 0, "time": "09:00"}), 403)
    ok(client.put("/api/weekly-reports/config", headers=h["mgr"], json={"enabled": True, "weekday": 0, "time": "9點"}), 422)
    ok(client.put("/api/weekly-reports/config", headers=h["mgr"], json={"enabled": True, "weekday": 0, "time": "09:00"}))
    assert run(clock) == 0  # 改時間後從下一次開始
    ok(client.put("/api/weekly-reports/config", headers=h["mgr"], json={"enabled": False, "weekday": 0, "time": "09:00"}))
    assert run(clock, CUTOFF + timedelta(days=40)) == 0


def test_weekly_content_and_final(client, team, pid, clock):  # noqa: F811
    h, ids = team
    done = add(client, h["mgr"], owner_id=ids["eng"], project_id=pid, title="完成的")
    old = add(client, h["mgr"], owner_id=ids["eng"], project_id=pid, title="上週完成的")
    for t in (done, old):
        rep(client, h["eng"], t["id"], "done")
    add(client, h["mgr"], owner_id=ids["eng2"], project_id=pid, title="逾期的", due_date="2026-12-01")
    add(client, h["mgr"], owner_id=ids["eng2"], project_id=pid, title="下週的", start_date="2026-12-14", due_date="2026-12-15")
    add(client, h["mgr"], owner_id=ids["eng2"], project_id=pid, title="很久以後", start_date="2027-03-01", due_date="2027-03-05")
    add(client, h["mgr"], owner_id=ids["eng2"], title="非專案逾期", due_date="2026-12-02")
    d = upload(client, h["eng"], number="RSH320AB0000")
    release(client, h["admin"], d["id"])
    decide(client, h["mgr"], ot(client, h["eng"], date="2026-12-08")["id"], "approve")
    with SessionLocal() as db:
        db.get(WorkTask, done["id"]).completed_at = datetime(2026, 12, 4, 8, 1, tzinfo=timezone.utc)  # 台灣 16:01，剛好在期間內
        db.get(WorkTask, old["id"]).completed_at = datetime(2026, 12, 4, 7, 59, tzinfo=timezone.utc)
        db.query(DocumentVersion).update({"released_at": datetime(2026, 12, 10, tzinfo=timezone.utc)})
        db.commit()
    run(clock)
    run(clock, CUTOFF)
    dept = next(r for r in listed(client, h["mgr"]) if r["user_id"] is None)
    url = f"/api/weekly-reports/{dept['id']}"
    r = ok(client.get(url, headers=h["mgr"]))
    data = r["data"]
    assert [i["title"] for i in data["completed"]] == ["完成的"] and [i["title"] for i in data["overdue"]] == ["逾期的", "非專案逾期"]
    assert [i["title"] for i in data["next"]] == ["下週的"] and data["released"][0]["number"] == "RSH320AB00"
    assert data["overtime"] == [{"name": data["overtime"][0]["name"], "hours": 3.0}] and data["projects"][0]["before"] is None
    # 可見範圍：部門週報定稿前只有主管看得到；個人週報只有本人與主管
    mine = listed(client, h["eng"])
    assert [x["user_id"] for x in mine] == [ids["eng"]] and not listed(client, h["look"])
    ok(client.get(url, headers=h["eng"]), 404)
    ok(client.get(f"/api/weekly-reports/{mine[0]['id']}", headers=h["eng2"]), 404)
    ok(client.get("/api/weekly-reports", headers=h["out"]), 403)
    own = f"/api/weekly-reports/{mine[0]['id']}"
    ok(client.put(f"{own}/note", headers=h["eng"], json={"text": "等軸承交期"}))
    ok(client.put(f"{own}/note", headers=h["eng"], json={"text": "x", "manager": True}), 403)
    ok(client.put(f"{own}/note", headers=h["mgr"], json={"text": "x"}), 403)
    ok(client.put(f"{url}/note", headers=h["mgr"], json={"text": "下週集中處理 RT-1", "manager": True}))
    # 重新產生：內容更新、說明保留
    add(client, h["mgr"], owner_id=ids["eng"], project_id=pid, title="新逾期", due_date="2026-12-02")
    ok(client.post(f"{url}/regenerate", headers=h["eng"]), 404)
    again = ok(client.post(f"{url}/regenerate", headers=h["mgr"]))
    assert len(again["data"]["overdue"]) == 3 and again["manager_note"] == "下週集中處理 RT-1"
    clock["now"] = CUTOFF + timedelta(days=8)
    ok(client.post(f"{url}/regenerate", headers=h["mgr"]), 409)
    assert ok(client.get("/api/dashboard/me", headers=h["mgr"]))["counts"]["weekly_to_finalize"] == 1
    fin = ok(client.post(f"{url}/finalize", headers=h["mgr"], json={"with_personal": True}))
    assert fin["finalized"] == 3 and fin["status"] == "final"
    for path, body in (("note", {"text": "x", "manager": True}), ("finalize", {})):
        ok(client.request("PUT" if path == "note" else "POST", f"{url}/{path}", headers=h["mgr"], json=body), 409)
    ok(client.post(f"{url}/regenerate", headers=h["mgr"]), 409)
    ok(client.delete(url, headers=h["mgr"]), 409)
    ok(client.put(f"{own}/note", headers=h["eng"], json={"text": "y"}), 409)
    # 定稿後其他人看得到，但沒有加班；工作再變也不影響
    seen = ok(client.get(url, headers=h["look"]))
    assert seen["data"]["overtime"] == [] and seen["data"]["released"] and [i["title"] for i in seen["data"]["overdue"]] == ["逾期的", "新逾期"]
    pdf = text_of(client.get(f"{url}/export", headers=h["mgr"]).content)
    assert "部門週報" in pdf and "逾期的" in pdf and "已核准加班" in pdf and "下週集中處理" in pdf
    other = text_of(client.get(f"{url}/export", headers=h["look"]).content)
    assert "已核准加班" not in other and "非專案逾期" not in other
    w = Docx(io.BytesIO(client.get(f"{url}/export?format=docx", headers=h["mgr"]).content))
    assert any(p.text == "部門週報" for p in w.paragraphs) and any("完成的" in c.text for t in w.tables for row in t.rows for c in row.cells)
    # 下一週比較進度
    run(clock, CUTOFF + timedelta(days=7, minutes=5))
    new = next(r for r in listed(client, h["mgr"]) if r["user_id"] is None)
    assert ok(client.get(f"/api/weekly-reports/{new['id']}", headers=h["mgr"]))["data"]["projects"][0]["before"] is not None


def test_weekly_manual(client, team, clock):  # noqa: F811
    h, ids = team
    ok(client.post("/api/weekly-reports/generate", headers=h["mgr"]), 409)
    add(client, h["eng"], start_date=str(TODAY), due_date=str(TODAY))
    ok(client.post("/api/weekly-reports/generate", headers=h["eng"]), 403)
    made = ok(client.post("/api/weekly-reports/generate", headers=h["mgr"]), 201)
    assert made["created"] == 2
    ok(client.post("/api/weekly-reports/generate", headers=h["mgr"]), 409)  # 同一分鐘不重複
    ok(client.delete(f"/api/weekly-reports/{made['id']}", headers=h["mgr"]), 204)
    with SessionLocal() as db:
        assert db.query(WeeklyReport).count() == 1


# ---------------------------------------------------------------- 設計變更單


def test_ecr_form(client, admin, team, pid):  # noqa: F811
    h, _ = team
    ok(client.post("/api/groups", headers=admin, json={"name": "變更", "permissions": {"change": "edit"}, "member_ids": [team[1]["eng"]]}), 201)
    d = upload(client, h["eng"], number="RSH320AB0000")
    e = ok(client.post("/api/changes/ecr", headers=h["eng"], json={
        "title": "加大<油孔>", "reason": "潤滑不足", "before_text": "孔徑 4 mm", "after_text": "孔徑 6 mm", "project_id": pid,
        "document_ids": [d["id"]]}), 201)
    assert e["before_text"] == "孔徑 4 mm"
    ok(client.patch(f"/api/changes/ecr/{e['id']}", headers=h["eng"], json={"after_text": "孔徑 6.5 mm"}))
    t = text_of(client.get(f"/api/changes/ecr/{e['id']}/form.pdf", headers=h["eng"]).content)
    for want in ("設計變更單", "加大<油孔>", "孔徑 4 mm", "孔徑 6.5 mm", "RSH320AB0000", "尚無線上簽核紀錄", "核准"):
        assert want in t, want
    ok(client.get(f"/api/changes/ecr/{e['id']}/form.pdf", headers=h["look"]), 403)


def test_manual_includes_just_finished(client, team, clock):  # noqa: F811
    h, ids = team
    t = add(client, h["eng"], title="剛完成", due_date=str(TODAY))
    rep(client, h["eng"], t["id"], "done")
    clock["now"] = datetime.now(reports.tz())
    made = ok(client.post("/api/weekly-reports/generate", headers=h["mgr"]), 201)
    data = ok(client.get(f"/api/weekly-reports/{made['id']}", headers=h["mgr"]))["data"]
    assert [i["title"] for i in data["completed"]] == ["剛完成"] and not data["ongoing"]

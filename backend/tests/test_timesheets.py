"""P43：設計工時與專案成本。"""

import io
import sys
from datetime import timedelta

import pytest
from openpyxl import load_workbook

from app.services import reports
from tests.clock import freeze_today
from tests.p3_helpers import upload

T = reports.today()


@pytest.fixture(autouse=True)
def _freeze_today(monkeypatch):
    # 測試內「今天」固定，週與鎖定天數的計算才一致；每個測試開始時依真實時鐘重算（跨午夜也不落後）
    freeze_today(monkeypatch, sys.modules[__name__])


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json()


def project(client, admin, code="PRJ-01", name="輸送機"):
    return ok(client.post("/api/projects", headers=admin, json={"code": code, "name": name}), 201)


def deliverable(client, admin, pid, title, milestone=""):
    return ok(client.post(f"/api/projects/{pid}/deliverables", headers=admin, json={"title": title, "milestone": milestone}), 201)


def milestone(client, admin, pid, name):
    return ok(client.post(f"/api/projects/{pid}/milestones", headers=admin, json={"name": name}), 201)


def ecn(client, admin, doc_id, title="驅動軸加長"):
    return ok(client.post("/api/changes/ecn", headers=admin, json={"title": title, "document_ids": [doc_id]}), 201)


def add(client, headers, status=201, **kw):
    body = {"work_date": str(T), "activity": "設計", "hours": 2, **kw}
    r = client.post("/api/timesheets", headers=headers, json=body)
    assert r.status_code == status, r.text
    return r.json()


def me(client, headers):
    return ok(client.get("/api/auth/me", headers=headers))


def notes(client, headers):
    n = ok(client.get("/api/notifications", headers=headers))
    return n["items"] if isinstance(n, dict) else n


def test_entry_validation_and_permissions(client, admin, make_user):
    eng = make_user("eng")
    other = make_user("other")
    viewer = make_user("view", role="viewer")
    p = project(client, admin)
    p2 = project(client, admin, "PRJ-02", "升降台")
    d2 = deliverable(client, admin, p2["id"], "升降台組立圖")
    doc = upload(client, eng, "ASM-0001", "輸送機驅動組立", "drawing_2d", project_id=p["id"])
    pid = p["id"]

    add(client, viewer, 403, project_id=pid)
    add(client, eng, 422, project_id=pid, hours=0.3)
    add(client, eng, 422, project_id=pid, hours=0)
    add(client, eng, 422, project_id=pid, work_date=str(T + timedelta(days=1)))
    add(client, eng, 422, project_id=pid, work_date=str(T - timedelta(days=20)))
    add(client, eng, 422, project_id=pid, activity="打混")
    add(client, eng, 422)  # 沒選專案
    add(client, eng, 422, project_id=pid, deliverable_id=d2["id"])  # 交付項目不屬於這個專案
    add(client, eng, 403, project_id=pid, user_id=me(client, other)["id"])  # 不能幫別人填

    # 只選文件時帶入文件所屬專案
    e1 = add(client, eng, document_id=doc["id"], activity="繪圖", hours=6)
    assert e1["project"]["id"] == pid and e1["document"]["id"] == doc["id"] and e1["can_edit"]
    # 每日上限 12 小時
    add(client, eng, project_id=pid, hours=5)
    r = add(client, eng, 422, project_id=pid, hours=1.25)
    assert "每日上限" in r["detail"]
    ok(client.put(f"/api/timesheets/{e1['id']}", headers=eng, json={"hours": 7}))
    assert client.put(f"/api/timesheets/{e1['id']}", headers=eng, json={"hours": 8}).status_code == 422
    # 別人不能改、不能刪
    assert client.put(f"/api/timesheets/{e1['id']}", headers=other, json={"hours": 1}).status_code == 403
    assert client.delete(f"/api/timesheets/{e1['id']}", headers=other).status_code == 403

    # 管理員可以補填已鎖定日期的工時；本人之後不能改
    old = add(client, admin, project_id=pid, user_id=me(client, eng)["id"], work_date=str(T - timedelta(days=20)), hours=3)
    assert old["user"]["display_name"] == "Eng"
    lst = ok(client.get("/api/timesheets", headers=eng, params={"start": str(T - timedelta(days=30)), "user_id": me(client, eng)["id"]}))
    row = next(x for x in lst["items"] if x["id"] == old["id"])
    assert row["can_edit"] is False and lst["total_hours"] == 15
    r = client.put(f"/api/timesheets/{old['id']}", headers=eng, json={"hours": 4})
    assert r.status_code == 422 and "鎖定" in r.json()["detail"]
    assert client.delete(f"/api/timesheets/{old['id']}", headers=eng).status_code == 422
    ok(client.put(f"/api/timesheets/{old['id']}", headers=admin, json={"hours": 4}))
    assert client.delete(f"/api/timesheets/{old['id']}", headers=admin).status_code == 204

    # 設定：只有管理員能改；類別不能空白
    assert client.put("/api/timesheets/settings", headers=eng, json={"activities": ["設計"]}).status_code == 403
    assert client.put("/api/timesheets/settings", headers=admin, json={"activities": []}).status_code == 422
    assert client.put("/api/timesheets/settings", headers=admin, json={"activities": ["設計"], "daily_max": 30}).status_code == 422
    cfg = ok(client.put("/api/timesheets/settings", headers=admin,
                        json={"activities": ["設計", "繪圖", "模流分析"], "daily_max": 14, "lock_days": 30, "default_rate": 800}))
    assert cfg["daily_max"] == 14 and cfg["default_rate"] == 800
    add(client, eng, project_id=pid, hours=1.25)  # 上限提高後可以
    add(client, eng, project_id=pid, activity="模流分析", hours=0.75, work_date=str(T - timedelta(days=20)))  # 鎖定天數放寬
    # 停用的類別：舊資料保留，但不能新增
    assert ok(client.get("/api/timesheets/settings", headers=eng))["activities"] == ["設計", "繪圖", "模流分析"]
    add(client, eng, 422, project_id=pid, activity="計算")
    # 刪除自己的
    assert client.delete(f"/api/timesheets/{e1['id']}", headers=eng).status_code == 204


def test_week_and_last_week_suggestions(client, admin, make_user):
    eng = make_user("eng")
    p = project(client, admin)
    doc = upload(client, eng, "CAL-0001", "軸承壽命計算書", "calculation", project_id=p["id"])
    mon = T - timedelta(days=T.weekday())
    last = mon - timedelta(days=7)
    add(client, eng, project_id=p["id"], document_id=doc["id"], activity="計算", hours=2.5, work_date=str(last))
    add(client, eng, project_id=p["id"], document_id=doc["id"], activity="計算", hours=1, work_date=str(last + timedelta(days=1)))
    add(client, eng, project_id=p["id"], activity="會議", hours=1, work_date=str(last + timedelta(days=2)))
    add(client, eng, project_id=p["id"], activity="設計", hours=3, work_date=str(mon))
    add(client, eng, project_id=p["id"], activity="繪圖", hours=4, work_date=str(mon))

    w = ok(client.get("/api/timesheets/week", headers=eng))
    assert w["start"] == str(mon) and w["total"] == 7 and len(w["days"]) == 7
    assert w["days"][0]["hours"] == 7 and w["days"][0]["date"] == str(mon)
    assert all(d["future"] == (d["date"] > str(T)) for d in w["days"])
    assert len(w["entries"]) == 2
    sug = w["suggestions"]
    assert [(s["activity"], s["last_week_hours"]) for s in sug] == [("計算", 3.5), ("會議", 1)]
    assert sug[0]["document"]["id"] == doc["id"] and sug[0]["project"]["id"] == p["id"]

    prev = ok(client.get("/api/timesheets/week", headers=eng, params={"start": str(last + timedelta(days=3))}))
    assert prev["start"] == str(last) and prev["total"] == 4.5
    # 看別人的週只限管理員
    other = make_user("other")
    eid = me(client, eng)["id"]
    assert client.get("/api/timesheets/week", headers=other, params={"user_id": eid}).status_code == 403
    assert ok(client.get("/api/timesheets/week", headers=admin, params={"user_id": eid}))["total"] == 7


def test_project_summary_budget_and_cost(client, admin, make_user):
    eng = make_user("eng")
    eng2 = make_user("eng2")
    p = project(client, admin)
    pid = p["id"]
    m1 = milestone(client, admin, pid, "概念設計")
    m2 = milestone(client, admin, pid, "細部設計")
    dl = deliverable(client, admin, pid, "輸送機驅動組立圖", "細部設計")
    doc = upload(client, eng, "ASM-0001", "輸送機驅動組立", "drawing_2d", project_id=pid)
    c = ecn(client, admin, doc["id"])

    add(client, eng, project_id=pid, deliverable_id=dl["id"], document_id=doc["id"], activity="繪圖", hours=6)
    add(client, eng2, project_id=pid, deliverable_id=dl["id"], activity="計算", hours=2.5)
    add(client, eng2, project_id=pid, change_notice_id=c["id"], activity="審查", hours=1.5)
    add(client, eng, project_id=pid, activity="設計變更", hours=1, work_date=str(T - timedelta(days=1)))

    # 預算：只限管理員
    body = {"budget_hours": 200, "milestones": [{"id": m2["id"], "budget_hours": 120}, {"id": m1["id"], "budget_hours": None}]}
    assert client.put(f"/api/projects/{pid}/budget", headers=eng, json=body).status_code == 403
    p2 = project(client, admin, "PRJ-02", "升降台")
    m_other = milestone(client, admin, p2["id"], "細部設計")
    assert client.put(f"/api/projects/{pid}/budget", headers=admin,
                      json={"milestones": [{"id": m_other["id"], "budget_hours": 5}]}).status_code == 404
    assert client.put(f"/api/projects/{pid}/budget", headers=admin, json={"budget_hours": -1}).status_code == 422
    ok(client.put(f"/api/projects/{pid}/budget", headers=admin, json=body))

    s = ok(client.get(f"/api/projects/{pid}/hours", headers=eng))
    assert s["total_hours"] == 11 and s["budget_hours"] == 200 and s["usage"] == 5.5
    assert s["change_hours"] == 2.5 and s["people"] == 2 and s["entries"] == 4
    ms = {m["name"]: m for m in s["milestones"]}
    assert ms["細部設計"]["hours"] == 8.5 and ms["細部設計"]["budget_hours"] == 120 and ms["細部設計"]["usage"] == 7.1
    assert ms["概念設計"]["hours"] == 0 and ms["概念設計"]["budget_hours"] is None
    assert ms["（未分階段）"]["hours"] == 2.5 and s["milestones"][-1]["name"] == "（未分階段）"
    assert {a["activity"]: a["hours"] for a in s["activities"]} == {"繪圖": 6, "計算": 2.5, "審查": 1.5, "設計變更": 1}
    assert {u["display_name"]: u["hours"] for u in s["users"]} == {"Eng": 7, "Eng2": 4}
    assert len(s["documents"]) == 1
    assert {k: s["documents"][0][k] for k in ("document_id", "title", "doc_type", "released", "hours")} == {
        "document_id": doc["id"], "title": "輸送機驅動組立", "doc_type": "drawing_2d", "released": False, "hours": 6}
    # 一般使用者看不到成本與時薪
    assert "cost" not in s and all("cost" not in u and "rate" not in u for u in s["users"]) and "cost" not in ms["細部設計"]

    # 時薪：個人優先，空白時用預設
    e2 = me(client, eng2)["id"]
    assert client.put(f"/api/users/{e2}/hourly-rate", headers=eng, json={"hourly_rate": 900}).status_code == 403
    assert client.put(f"/api/users/{e2}/hourly-rate", headers=admin, json={"hourly_rate": -5}).status_code == 422
    ok(client.put(f"/api/users/{e2}/hourly-rate", headers=admin, json={"hourly_rate": 900}))
    a = ok(client.get(f"/api/projects/{pid}/hours", headers=admin))
    assert a["cost"] == 3600 and a["hours_without_rate"] == 7
    ok(client.put("/api/timesheets/settings", headers=admin, json={"activities": ["設計", "繪圖", "計算", "審查", "設計變更"],
                                                                     "default_rate": 600}))
    a = ok(client.get(f"/api/projects/{pid}/hours", headers=admin))
    assert a["cost"] == 7 * 600 + 4 * 900 and a["hours_without_rate"] == 0
    assert {u["display_name"]: (u["rate"], u["cost"]) for u in a["users"]} == {"Eng": (600, 4200), "Eng2": (900, 3600)}
    assert {m["name"]: m["cost"] for m in a["milestones"]}["細部設計"] == 6 * 600 + 2.5 * 900
    rates = ok(client.get("/api/timesheets/rates", headers=admin))["items"]
    assert next(r for r in rates if r["username"] == "eng")["effective_rate"] == 600
    assert client.get("/api/timesheets/rates", headers=eng).status_code == 403
    # UserOut 不帶時薪
    assert all("hourly_rate" not in u for u in ok(client.get("/api/users", headers=admin)))

    # Excel：管理員有成本欄，一般使用者沒有
    wb = load_workbook(io.BytesIO(client.get(f"/api/projects/{pid}/hours.xlsx", headers=admin).content))
    assert wb.sheetnames == ["依階段", "依類別", "依人員", "依文件", "工時明細"]
    assert "成本" in [x.value for x in wb["依人員"][1]] and "成本" in [x.value for x in wb["工時明細"][1]]
    assert wb["工時明細"].max_row == 5
    wb = load_workbook(io.BytesIO(client.get(f"/api/projects/{pid}/hours.xlsx", headers=eng).content))
    assert all("成本" not in [x.value for x in wb[n][1]] for n in wb.sheetnames)
    wb = load_workbook(io.BytesIO(client.get("/api/timesheets/export.xlsx", headers=eng,
                                             params={"start": str(T - timedelta(days=5)), "project_id": pid}).content))
    assert wb.active.title == "工時明細" and wb.active.max_row == 5 and "成本" not in [x.value for x in wb.active[1]]

    # 文件與 ECN 的工時合計
    dh = ok(client.get(f"/api/documents/{doc['id']}/hours", headers=eng))
    assert dh["total_hours"] == 6 and dh["users"][0]["display_name"] == "Eng"
    eh = ok(client.get(f"/api/changes/ecn/{c['id']}/hours", headers=eng))
    assert eh["total_hours"] == 1.5 and eh["activities"] == [{"activity": "審查", "hours": 1.5}]
    assert client.get("/api/documents/99999/hours", headers=eng).status_code == 404


def test_stats_and_team(client, admin, make_user):
    eng = make_user("eng")
    eng2 = make_user("eng2")
    p = project(client, admin)
    pid = p["id"]
    ok(client.put(f"/api/projects/{pid}/budget", headers=admin, json={"budget_hours": 10}))
    d1 = upload(client, eng, "RSH320AB0000", "驅動軸", "drawing_2d", project_id=pid)
    d2 = upload(client, eng, "RSH320AC0000", "軸承座", "drawing_2d", project_id=pid)
    d3 = upload(client, eng, "RSH320AD0000", "鏈輪", "drawing_2d", project_id=pid)
    m3d = upload(client, eng, "RSH320AE0000", "驅動組立模型", "model_3d", project_id=pid)
    for d in (d1, d2, m3d):
        ok(client.post(f"/api/documents/{d['id']}/release", headers=admin))
    c1 = ecn(client, admin, d1["id"], "驅動軸加長")
    c2 = ecn(client, admin, d2["id"], "軸承座改鑄件")
    add(client, eng, project_id=pid, document_id=d1["id"], activity="繪圖", hours=4)
    add(client, eng2, project_id=pid, document_id=d2["id"], activity="繪圖", hours=8)
    add(client, eng, project_id=pid, document_id=d2["id"], activity="繪圖", hours=2, work_date=str(T - timedelta(days=1)))
    add(client, eng, project_id=pid, document_id=d3["id"], activity="繪圖", hours=3, work_date=str(T - timedelta(days=1)))  # 未發行
    add(client, eng2, project_id=pid, document_id=m3d["id"], activity="設計", hours=3, work_date=str(T - timedelta(days=1)))
    add(client, eng, project_id=pid, change_notice_id=c1["id"], activity="設計變更", hours=1, work_date=str(T - timedelta(days=2)))
    add(client, eng2, project_id=pid, change_notice_id=c2["id"], activity="設計變更", hours=2.5, work_date=str(T - timedelta(days=2)))

    s = ok(client.get("/api/timesheets/stats", headers=eng, params={"start": str(T - timedelta(days=7)), "end": str(T)}))
    assert s["total_hours"] == 23.5 and s["change_hours"] == 3.5 and s["people"] == 2
    assert s["projects"][0]["hours"] == 23.5 and s["projects"][0]["usage"] == 235.0
    pt = {x["doc_type"]: x for x in s["per_type"]}
    assert pt["drawing_2d"]["documents"] == 2 and pt["drawing_2d"]["average"] == 7 and pt["drawing_2d"]["median"] == 7
    assert pt["drawing_2d"]["max"] == 10 and pt["model_3d"]["average"] == 3
    assert [d["hours"] for d in s["top_documents"]] == [10, 4, 3]
    assert [(e["number"], e["hours"]) for e in s["ecns"]] == [(c2["number"], 2.5), (c1["number"], 1)]
    assert client.get("/api/timesheets/stats", headers=eng, params={"start": str(T), "end": str(T - timedelta(days=1))}).status_code == 422

    assert client.get("/api/timesheets/team", headers=eng).status_code == 403
    t = ok(client.get("/api/timesheets/team", headers=admin, params={"weeks": 2}))
    assert len(t["weeks"]) == 2 and t["weeks"][-1] == str(T - timedelta(days=T.weekday()))
    rows = {r["display_name"]: r for r in t["rows"]}
    assert rows["Eng"]["total"] + rows["Eng2"]["total"] == 23.5
    assert sum(rows["Eng"]["hours"]) == rows["Eng"]["total"] and "系統管理員" not in rows


def test_missing_and_reminders(client, admin, make_user):
    eng = make_user("eng")
    eng2 = make_user("eng2")
    make_user("view", role="viewer")
    p = project(client, admin)
    last = T - timedelta(days=T.weekday() + 7)
    add(client, eng, project_id=p["id"], hours=8, work_date=str(last))
    add(client, eng, project_id=p["id"], hours=8, work_date=str(last + timedelta(days=1)))
    add(client, eng2, project_id=p["id"], hours=4, work_date=str(last))

    assert client.get("/api/timesheets/missing", headers=eng).status_code == 403
    m = ok(client.get("/api/timesheets/missing", headers=admin))
    assert m["week_start"] == str(last) and m["threshold"] == 0
    names = {x["display_name"] for x in m["items"]}
    assert "Eng" not in names and "Eng2" not in names and "View" not in names  # 門檻 0：只列完全沒填的
    assert "系統管理員" not in names  # 管理員不列入

    # 門檻 0 時不提醒
    assert ok(client.post("/api/system/deliverable-reminders", headers=admin))["timesheet_reminded"] == 0
    ok(client.put("/api/timesheets/settings", headers=admin, json={"activities": ["設計"], "remind_below": 10}))
    m = ok(client.get("/api/timesheets/missing", headers=admin))
    assert {x["display_name"]: x["hours"] for x in m["items"]}.get("Eng2") == 4 and "Eng" not in {x["display_name"] for x in m["items"]}
    n = ok(client.post("/api/system/deliverable-reminders", headers=admin))["timesheet_reminded"]
    assert n == len(m["items"]) and n >= 1
    assert any("工時" in x["title"] for x in notes(client, eng2))
    assert not any("工時" in x["title"] for x in notes(client, eng))
    # 同一週不重複通知
    assert ok(client.post("/api/system/deliverable-reminders", headers=admin))["timesheet_reminded"] == 0


def test_migration_downgrade(client, admin, make_user):
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    eng = make_user("eng")
    p = project(client, admin)
    add(client, eng, project_id=p["id"])
    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0035")
    insp = inspect(engine)
    assert "timesheet_entries" not in insp.get_table_names()
    assert "budget_hours" not in {c["name"] for c in insp.get_columns("projects")}
    assert "hourly_rate" not in {c["name"] for c in insp.get_columns("users")}
    command.upgrade(cfg, "head")
    insp = inspect(engine)
    assert "timesheet_entries" in insp.get_table_names()
    assert "budget_hours" in {c["name"] for c in insp.get_columns("project_milestones")}

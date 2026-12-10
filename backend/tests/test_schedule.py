"""P18：專案時程（階段、時程資料、拖動改日期、工作量）。"""

import io
from datetime import date

import pytest
from openpyxl import Workbook, load_workbook

from app.services import deliverables, schedule
from tests.p3_helpers import upload, user_id

TODAY = date(2026, 12, 9)  # 星期三


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch):
    monkeypatch.setattr(deliverables, "today", lambda: TODAY)
    return TODAY


def project(client, admin, code="P-A"):
    r = client.post("/api/projects", headers=admin, json={"code": code, "name": "輸送機"})
    assert r.status_code == 201, r.text
    return r.json()


def add(client, headers, pid, **body):
    r = client.post(f"/api/projects/{pid}/deliverables", headers=headers, json={"title": "主殼", **body})
    assert r.status_code == 201, r.text
    return r.json()


def test_milestones_crud(client, admin, make_user):
    p = project(client, admin)
    eng = make_user("eng1")
    viewer = make_user("view1", role="viewer")
    url = f"/api/projects/{p['id']}/milestones"
    assert client.post(url, headers=viewer, json={"name": "基本設計"}).status_code == 403
    a = client.post(url, headers=eng, json={"name": "基本設計", "start_date": "2026-12-01", "end_date": "2026-12-20"}).json()
    assert a["sort"] == 1
    assert client.post(url, headers=eng, json={"name": "基本設計"}).status_code == 409
    assert client.post(url, headers=eng, json={"name": "細部", "start_date": "2026-12-20", "end_date": "2026-12-01"}).status_code == 422
    b = client.post(url, headers=eng, json={"name": "細部設計"}).json()
    assert [m["name"] for m in client.get(url, headers=viewer).json()] == ["基本設計", "細部設計"]

    d1 = add(client, eng, p["id"], milestone="基本設計")
    add(client, eng, p["id"], title="蓋板", milestone="基本設計")
    # 改名：交付項目跟著改
    r = client.put(f"/api/milestones/{a['id']}", headers=eng, json={"name": "概念設計", "start_date": "2026-12-01", "end_date": "2026-12-20"})
    assert r.status_code == 200
    items = client.get(f"/api/projects/{p['id']}/deliverables", headers=eng).json()["items"]
    assert {i["milestone"] for i in items} == {"概念設計"}
    assert client.put(f"/api/milestones/{a['id']}", headers=eng, json={"name": "細部設計"}).status_code == 409

    # 排序
    r = client.post(f"{url}/reorder", headers=eng, json={"ids": [b["id"], a["id"]]})
    assert [m["name"] for m in r.json()] == ["細部設計", "概念設計"]

    # 刪除：項目保留，階段清空
    r = client.delete(f"/api/milestones/{a['id']}", headers=eng)
    assert r.json() == {"cleared": 2}
    items = client.get(f"/api/projects/{p['id']}/deliverables", headers=eng).json()["items"]
    assert len(items) == 2 and all(i["milestone"] == "" for i in items) and d1["id"] in {i["id"] for i in items}
    actions = [x["action"] for x in client.get("/api/audit", headers=admin, params={"entity_type": "project"}).json()["items"]]
    assert {"milestone_create", "milestone_update", "milestone_delete"} <= set(actions)


def test_from_deliverables(client, admin):
    p = project(client, admin)
    client.post(f"/api/projects/{p['id']}/milestones", headers=admin, json={"name": "細部設計"})
    add(client, admin, p["id"], milestone="基本設計")
    add(client, admin, p["id"], title="b", milestone="細部設計")
    add(client, admin, p["id"], title="c", milestone="出圖")
    add(client, admin, p["id"], title="d")
    r = client.post(f"/api/projects/{p['id']}/milestones/from-deliverables", headers=admin).json()
    assert r["created"] == 2 and [m["name"] for m in r["milestones"]] == ["細部設計", "基本設計", "出圖"]
    assert client.post(f"/api/projects/{p['id']}/milestones/from-deliverables", headers=admin).json()["created"] == 0


def test_schedule_groups_and_ranges(client, admin, make_user):
    p = project(client, admin)
    client.post(f"/api/projects/{p['id']}/milestones", headers=admin, json={"name": "細部設計", "start_date": "2026-12-01", "end_date": "2026-12-31"})
    client.post(f"/api/projects/{p['id']}/milestones", headers=admin, json={"name": "空階段"})
    add(client, admin, p["id"], doc_number="RSH320AB0000", doc_type="drawing_2d", milestone="基本設計",
        start_date="2026-11-20", due_date="2026-12-05")
    add(client, admin, p["id"], title="蓋板", milestone="基本設計", due_date="2026-12-15")
    add(client, admin, p["id"], title="不需要", milestone="基本設計", due_date="2026-11-01", waived=True)
    add(client, admin, p["id"], title="框架", milestone="細部設計", start_date="2026-12-10", due_date="2027-01-10")
    add(client, admin, p["id"], title="說明書")
    doc = upload(client, admin, "RSH320AB0000", "主殼", "drawing_2d", p["id"])
    client.post(f"/api/documents/{doc['id']}/release", headers=admin)

    s = client.get(f"/api/projects/{p['id']}/schedule", headers=admin).json()
    assert s["today"] == "2026-12-09"
    g = {m["name"]: m for m in s["milestones"]}
    assert [m["name"] for m in s["milestones"]] == ["細部設計", "空階段", "基本設計", schedule.NO_MILESTONE]
    assert g["細部設計"]["start_date"] == "2026-12-01" and g["細部設計"]["derived_end"] == "2027-01-10"
    assert g["空階段"]["total"] == 0 and g["空階段"]["derived_start"] is None and g["空階段"]["id"]
    b = g["基本設計"]
    assert b["id"] is None and b["derived_start"] == "2026-11-01" and b["derived_end"] == "2026-12-15"
    assert b["total"] == 2 and b["done"] == 1 and b["overdue"] == 0  # 不需交付不計；主殼已發行
    assert g[schedule.NO_MILESTONE]["unassigned"] is True and g[schedule.NO_MILESTONE]["derived_start"] is None
    item = next(i for i in s["items"] if i["title"] == "主殼")
    assert item["start_date"] == "2026-11-20" and item["status"] == "done"
    assert s["range"]["start"] == "2026-11-01" and s["range"]["end"] == "2027-01-10"
    assert client.get("/api/projects/999/schedule", headers=admin).status_code == 404


def test_set_dates(client, admin, make_user):
    p = project(client, admin)
    eng = make_user("eng1")
    viewer = make_user("view1", role="viewer")
    eid = user_id(client, admin, "eng1")
    d = add(client, admin, p["id"], owner_id=eid, start_date="2026-12-01", due_date="2026-12-10")
    url = f"/api/deliverables/{d['id']}/dates"
    assert client.patch(url, headers=viewer, json={"start_date": "2026-12-02", "due_date": "2026-12-11"}).status_code == 403
    assert client.patch(url, headers=eng, json={"start_date": "2026-12-20", "due_date": "2026-12-11"}).status_code == 422

    from app.db import SessionLocal

    with SessionLocal() as db:
        deliverables.send_reminders(db, date(2026, 12, 8))  # 到期前提醒
        db.commit()
    r = client.patch(url, headers=eng, json={"start_date": "2026-12-03", "due_date": "2026-12-18"})
    assert r.status_code == 200 and r.json()["start_date"] == "2026-12-03" and r.json()["due_date"] == "2026-12-18"
    with SessionLocal() as db:
        from app.models import Deliverable

        assert db.get(Deliverable, d["id"]).reminded_stage == ""  # 預定日改了，重新提醒
    log = client.get("/api/audit", headers=admin, params={"entity_type": "project", "action": "deliverable_update"}).json()["items"][0]
    assert log["detail"]["before"]["due_date"] == "2026-12-10" and log["detail"]["after"]["due_date"] == "2026-12-18"
    # 清掉開始日
    assert client.patch(url, headers=eng, json={"start_date": None, "due_date": "2026-12-18"}).json()["start_date"] is None
    # 一般編輯也檢查開始日
    r = client.put(f"/api/deliverables/{d['id']}", headers=eng, json={"title": "主殼", "start_date": "2026-12-30", "due_date": "2026-12-18"})
    assert r.status_code == 422 and "不能晚於" in r.json()["detail"]
    assert client.patch("/api/deliverables/999/dates", headers=eng, json={}).status_code == 404


def test_workload(client, admin, make_user):
    p = project(client, admin)
    p2 = project(client, admin, "P-B")
    make_user("eng1")
    make_user("eng2")
    e1, e2 = user_id(client, admin, "eng1"), user_id(client, admin, "eng2")
    add(client, admin, p["id"], title="逾期", owner_id=e1, due_date="2026-12-01")
    add(client, admin, p["id"], title="今天", owner_id=e1, due_date="2026-12-09")
    add(client, admin, p["id"], title="本週日", owner_id=e1, due_date="2026-12-13")
    add(client, admin, p["id"], title="下週", owner_id=e1, due_date="2026-12-14")
    add(client, admin, p["id"], title="很久以後", owner_id=e1, due_date="2027-06-01")
    add(client, admin, p["id"], title="豁免", owner_id=e1, due_date="2026-12-10", waived=True)
    add(client, admin, p["id"], title="沒日期", owner_id=e1)
    add(client, admin, p["id"], title="沒負責人", due_date="2026-12-10")
    add(client, admin, p2["id"], title="別的專案", owner_id=e2, due_date="2026-12-10")
    # 已完成的不算
    add(client, admin, p["id"], doc_number="RSH320AB0000", doc_type="drawing_2d", owner_id=e1, due_date="2026-12-10")
    doc = upload(client, admin, "RSH320AB0000", "主殼", "drawing_2d", p["id"])
    client.post(f"/api/documents/{doc['id']}/release", headers=admin)

    w = client.get("/api/reports/workload", headers=admin, params={"weeks": 4}).json()
    assert w["weeks"] == ["2026-12-07", "2026-12-14", "2026-12-21", "2026-12-28"]
    o = {x["owner"]["id"]: x for x in w["owners"]}
    one = o[e1]
    assert [i["title"] for i in one["overdue"]] == ["逾期"] and one["overdue"][0]["overdue_days"] == 8
    assert [[i["title"] for i in wk] for wk in one["weeks"]] == [["今天", "本週日"], ["下週"], [], []]
    assert one["later"] == 1 and w["max"] == 2
    assert w["owners"][0]["owner"]["id"] == e1  # 件數多的排前面
    assert len(o[e2]["weeks"][0]) == 1

    w = client.get("/api/reports/workload", headers=admin, params={"project_id": p2["id"], "start": "2026-12-16"}).json()
    assert w["weeks"][0] == "2026-12-14" and len(w["weeks"]) == 12 and [x["owner"]["id"] for x in w["owners"]] == [e2]


def test_excel_start_date(client, admin):
    p = project(client, admin)
    wb = Workbook()
    ws = wb.active
    ws.append(["編號", "名稱", "開始日期", "預定日期"])
    ws.append(["RSH320AB0000", "主殼", "2026/12/01", date(2026, 12, 20)])
    ws.append(["RSH320AC0000", "蓋板", "2026-12-30", "2026-12-20"])
    ws.append(["RSH320AD0000", "支架", "下週", "2026-12-20"])
    buf = io.BytesIO()
    wb.save(buf)
    url = f"/api/projects/{p['id']}/deliverables/import-excel"
    pv = client.post(url, headers=admin, files={"file": ("a.xlsx", buf.getvalue())}, data={"commit": "true"}).json()
    rows = {r["doc_number"]: r for r in pv["rows"]}
    assert rows["RSH320AB0000"]["start_date"] == "2026-12-01"
    assert "開始日期晚於預定日期" in rows["RSH320AC0000"]["errors"]
    assert "格式不對" in rows["RSH320AD0000"]["errors"][0]
    assert pv["committed"]["created"] == 1

    # 沒有開始日期欄的檔案更新時不會清掉開始日
    wb = Workbook()
    ws = wb.active
    ws.append(["編號", "名稱", "預定日期"])
    ws.append(["RSH320AB0000", "主殼", "2026-12-25"])
    buf = io.BytesIO()
    wb.save(buf)
    client.post(url, headers=admin, files={"file": ("b.xlsx", buf.getvalue())}, data={"commit": "true"})
    item = client.get(f"/api/projects/{p['id']}/deliverables", headers=admin).json()["items"][0]
    assert item["start_date"] == "2026-12-01" and item["due_date"] == "2026-12-25"

    x = load_workbook(io.BytesIO(client.get(f"/api/projects/{p['id']}/deliverables/export.xlsx", headers=admin).content)).active
    header = [c.value for c in x[2]]
    assert header[5:7] == ["開始日期", "預定日期"]
    assert x.cell(3, 6).value.date() == date(2026, 12, 1)
    tpl = load_workbook(io.BytesIO(client.get("/api/deliverables/template.xlsx", headers=admin).content)).active
    assert [c.value for c in tpl[1]][5] == "開始日期"


def test_migration_downgrade():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0012")
    assert "project_milestones" not in inspect(engine).get_table_names()
    assert "start_date" not in {c["name"] for c in inspect(engine).get_columns("deliverables")}
    command.upgrade(cfg, "head")
    assert "project_milestones" in inspect(engine).get_table_names()

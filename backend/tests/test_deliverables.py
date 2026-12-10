"""P16：專案交付清單與交期。"""

import io
import smtplib
from datetime import date, timedelta

import pytest
from openpyxl import Workbook, load_workbook

from app.config import get_settings
from app.services import deliverables, reports
from tests.p3_helpers import make_group, make_template, submit, upload, user_id
from tests.test_notify import FakeSMTP

TODAY = reports.today()  # 發行日期用真實時間，所以「今天」也用真實日期


@pytest.fixture
def fixed_today(monkeypatch):
    monkeypatch.setattr(deliverables, "today", lambda: TODAY)
    return TODAY


def project(client, admin, code="P-A", name="輸送機"):
    r = client.post("/api/projects", headers=admin, json={"code": code, "name": name})
    assert r.status_code == 201, r.text
    return r.json()


def add(client, headers, project_id, **body):
    r = client.post(f"/api/projects/{project_id}/deliverables", headers=headers, json={"title": "主殼", **body})
    return r


def items(client, headers, project_id, **params):
    r = client.get(f"/api/projects/{project_id}/deliverables", headers=headers, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_crud_and_permissions(client, admin, make_user):
    p = project(client, admin)
    eng = make_user("eng1")
    viewer = make_user("view1", role="viewer")
    assert add(client, viewer, p["id"]).status_code == 403
    r = add(client, eng, p["id"], doc_number="RSH320AB0000", doc_type="drawing_2d", milestone="細部設計", due_date="2026-12-31")
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["status"] == "not_started" and d["sort"] == 1 and d["project"]["code"] == "P-A"
    # 同專案同編號同類型不能重複；類型不同可以
    assert add(client, eng, p["id"], doc_number="RSH320AB0000", doc_type="drawing_2d").status_code == 409
    assert add(client, eng, p["id"], doc_number="RSH320AB0000", doc_type="model_3d").status_code == 201
    # 另一個專案可以有同編號
    p2 = project(client, admin, "P-B", "升降台")
    assert add(client, eng, p2["id"], doc_number="RSH320AB0000", doc_type="drawing_2d").status_code == 201

    r = client.put(f"/api/deliverables/{d['id']}", headers=eng, json={"title": "主殼（改）", "doc_number": "RSH320AB0000", "doc_type": "drawing_2d"})
    assert r.status_code == 200 and r.json()["title"] == "主殼（改）"
    assert client.put(f"/api/deliverables/{d['id']}", headers=viewer, json={"title": "x"}).status_code == 403
    assert len(items(client, viewer, p["id"])["items"]) == 2  # 檢視者可以看
    assert client.delete(f"/api/deliverables/{d['id']}", headers=eng).status_code == 204
    assert len(items(client, eng, p["id"])["items"]) == 1
    actions = [a["action"] for a in client.get("/api/audit", headers=admin, params={"entity_type": "project"}).json()["items"]]
    assert {"deliverable_create", "deliverable_update", "deliverable_delete"} <= set(actions)
    assert client.get("/api/projects/9999/deliverables", headers=eng).status_code == 404
    assert client.get(f"/api/projects/{p['id']}", headers=viewer).json()["code"] == "P-A"


def test_auto_link_and_status_flow(client, admin, make_user):
    p = project(client, admin)
    lead = make_user("lead")
    g = make_group(client, admin, "主管", ["lead"])
    make_template(client, admin, "一關", [{"name": "主管核准", "groups": [{"group_id": g["id"]}]}], is_default=True)
    d = add(client, admin, p["id"], doc_number="RSH320AB0000", doc_type="drawing_2d").json()
    other_type = add(client, admin, p["id"], title="主殼 3D", doc_number="RSH320AB0000", doc_type="model_3d").json()
    any_type = add(client, admin, p["id"], title="底座", doc_number="RSH320AC0000").json()
    assert d["status"] == "not_started" and d["document"] is None

    doc = upload(client, admin, "RSH320AB0000", "主殼", "drawing_2d", p["id"])
    upload(client, admin, "RSH320AC0000", "底座", "drawing_2d")
    got = {i["id"]: i for i in items(client, admin, p["id"])["items"]}
    assert got[d["id"]]["status"] == "in_work" and got[d["id"]]["document"]["id"] == doc["id"]
    assert got[other_type["id"]]["document"] is None  # 類型不同不連結
    assert got[any_type["id"]]["status"] == "in_work"  # 沒填類型時依優先順序找

    assert submit(client, admin, doc["id"]).status_code == 201
    assert items(client, admin, p["id"], status="in_review")["items"][0]["id"] == d["id"]
    rv = client.get("/api/reviews", headers=admin).json()["items"][0]
    assert client.post(f"/api/reviews/{rv['id']}/decide", headers=lead, json={"decision": "approve"}).status_code == 200
    done = {i["id"]: i for i in items(client, admin, p["id"])["items"]}[d["id"]]
    assert done["status"] == "done" and done["done_on"] == str(reports.today())
    s = items(client, admin, p["id"])["summary"]
    assert s["total"] == 3 and s["done"] == 1 and s["status"]["not_started"] == 1 and s["ratio"] == 0.333


def test_obsolete_document_not_linked(client, admin):
    p = project(client, admin)
    doc = upload(client, admin, "RSH320AD0000", "蓋板", "drawing_2d")
    assert client.post(f"/api/documents/{doc['id']}/release", headers=admin).status_code == 200
    assert client.post(f"/api/documents/{doc['id']}/obsolete", headers=admin).status_code == 200
    d = add(client, admin, p["id"], doc_number="RSH320AD0000", doc_type="drawing_2d").json()
    assert d["document"] is None and d["status"] == "not_started"
    # 手動連結可以
    r = client.put(f"/api/deliverables/{d['id']}", headers=admin, json={"title": "蓋板", "doc_number": "RSH320AD0000", "doc_type": "drawing_2d", "document_id": doc["id"]})
    assert r.json()["document"]["id"] == doc["id"]


def test_overdue_waived_and_late(client, admin, fixed_today):
    p = project(client, admin)
    late = add(client, admin, p["id"], title="已逾期", due_date=str(TODAY - timedelta(days=5))).json()
    add(client, admin, p["id"], title="不需要", due_date=str(TODAY - timedelta(days=5)), waived=True)
    add(client, admin, p["id"], title="還沒到", due_date=str(TODAY + timedelta(days=3)))
    doc = upload(client, admin, "RSH320AE0000", "升降臂", "drawing_2d")
    assert client.post(f"/api/documents/{doc['id']}/release", headers=admin).status_code == 200
    done_late = add(client, admin, p["id"], title="晚交", doc_number="RSH320AE0000", due_date=str(reports.today() - timedelta(days=1))).json()

    data = items(client, admin, p["id"])
    got = {i["title"]: i for i in data["items"]}
    assert got["已逾期"]["overdue"] and got["已逾期"]["overdue_days"] == 5
    assert got["不需要"]["status"] == "waived" and not got["不需要"]["overdue"]
    assert got["還沒到"]["days_left"] == 3 and not got["還沒到"]["overdue"]
    assert got["晚交"]["status"] == "done" and got["晚交"]["late"] and not got["晚交"]["overdue"]
    s = data["summary"]
    assert s["total"] == 3 and s["overdue"] == 1 and s["late"] == 1 and s["status"]["waived"] == 1
    assert [i["id"] for i in items(client, admin, p["id"], status="overdue")["items"]] == [late["id"]]
    assert done_late["id"] in [i["id"] for i in items(client, admin, p["id"], status="done")["items"]]


def xlsx(rows) -> bytes:
    wb = Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_excel_import_preview_commit_and_export(client, admin, make_user):
    p = project(client, admin)
    make_user("eng1")
    add(client, admin, p["id"], title="舊名稱", doc_number="RSH320AB0000", doc_type="drawing_2d")
    data = xlsx(
        [
            ["P-A 交付清單"],
            ["階段", "圖號", "名稱", "類型", "負責人", "預定日期", "備註"],
            ["細部設計", "RSH320AB0000", "主殼", "2D 圖面", "eng1", date(2026, 12, 31), "更新"],
            ["細部設計", "RSH320AC0000", "底座", "3D", "Eng1", "2027/01/15", ""],
            ["", "RSH320AD0000", "蓋板", "", "nobody", "2027-01-20", ""],
            ["", "RSH320AF0000", "支架", "", "", "明年", ""],
            ["", "RSH320AG0000", "軸", "奇怪", "", "", ""],
            [None, None, None, None, None, None, None],
        ]
    )
    url = f"/api/projects/{p['id']}/deliverables/import-excel"
    r = client.post(url, headers=admin, files={"file": ("list.xlsx", data)})
    assert r.status_code == 200, r.text
    pv = r.json()
    assert pv["counts"] == {"create": 1, "update": 1, "error": 3}
    rows = {x["doc_number"]: x for x in pv["rows"]}
    assert rows["RSH320AB0000"]["action"] == "update" and rows["RSH320AC0000"]["owner"] == "Eng1"
    assert "找不到負責人" in rows["RSH320AD0000"]["errors"][0]
    assert "格式不對" in rows["RSH320AF0000"]["errors"][0]
    assert "不認得的類型" in rows["RSH320AG0000"]["errors"][0]
    assert len(items(client, admin, p["id"])["items"]) == 1  # 預覽不寫入

    r = client.post(url, headers=admin, files={"file": ("list.xlsx", data)}, data={"commit": "true"})
    assert r.json()["committed"] == {"created": 1, "updated": 1, "skipped": 3}
    got = {i["doc_number"]: i for i in items(client, admin, p["id"])["items"]}
    assert got["RSH320AB0000"]["title"] == "主殼" and got["RSH320AB0000"]["due_date"] == "2026-12-31"
    assert got["RSH320AC0000"]["doc_type"] == "model_3d" and got["RSH320AC0000"]["owner"]["username"] == "eng1"
    assert got["RSH320AC0000"]["milestone"] == "細部設計"

    bad = client.post(url, headers=admin, files={"file": ("x.xlsx", b"not excel")})
    assert bad.status_code == 422
    nohead = client.post(url, headers=admin, files={"file": ("x.xlsx", xlsx([["a", "b"], [1, 2]]))})
    assert nohead.status_code == 422 and "表頭" in nohead.json()["detail"]

    r = client.get(f"/api/projects/{p['id']}/deliverables/export.xlsx", headers=admin)
    assert r.status_code == 200 and "filename*=" in r.headers["content-disposition"]
    ws = load_workbook(io.BytesIO(r.content)).active
    assert ws["A2"].value == "階段" and ws.max_row == 4
    # 範本可以直接匯入
    tpl = client.get("/api/deliverables/template.xlsx", headers=admin).content
    pv = client.post(url, headers=admin, files={"file": ("t.xlsx", tpl)}).json()
    assert pv["counts"]["error"] == 0 and len(pv["rows"]) == 1


def notifications(client, headers):
    return client.get("/api/notifications", headers=headers).json()["items"]


def test_reminders(client, admin, make_user, monkeypatch):
    from app.db import SessionLocal

    FakeSMTP.sent = []
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    s = get_settings()
    monkeypatch.setattr(s, "smtp_host", "smtp.example.test")
    monkeypatch.setattr(s, "smtp_from", "pdm@example.test")
    eng = make_user("eng1")
    eid = user_id(client, admin, "eng1")
    client.patch(f"/api/users/{eid}", headers=admin, json={"email": "eng1@example.test"})
    p = project(client, admin)
    d = add(client, admin, p["id"], doc_number="RSH320AB0000", owner_id=eid, due_date="2026-12-13").json()
    add(client, admin, p["id"], title="沒負責人", due_date="2026-12-12")
    add(client, admin, p["id"], title="不需要", owner_id=eid, due_date="2026-12-12", waived=True)

    def run(day):
        with SessionLocal() as db:
            stats = deliverables.send_reminders(db, day)
            db.commit()
        return stats

    assert run(date(2026, 12, 9)) == {"due_soon": 0, "overdue": 0, "weekly": 0}  # 4 天前還不提醒
    assert run(date(2026, 12, 10))["due_soon"] == 1
    assert run(date(2026, 12, 10))["due_soon"] == 0  # 同一天重跑不重複
    assert run(date(2026, 12, 12))["due_soon"] == 0  # 到期前只提醒一次
    n = notifications(client, eng)
    assert len(n) == 1 and "3 天後" in n[0]["title"] and n[0]["link"] == f"/projects/{p['id']}?tab=deliverables"
    assert [m["To"] for m in FakeSMTP.sent] == ["eng1@example.test"]

    assert run(date(2026, 12, 14))["overdue"] == 1
    assert run(date(2026, 12, 15)) == {"due_soon": 0, "overdue": 0, "weekly": 0}
    assert run(date(2026, 12, 21))["weekly"] == 1  # 7 天後彙整
    assert run(date(2026, 12, 22))["weekly"] == 0
    titles = [x["title"] for x in notifications(client, eng)]
    assert any("已逾期" in t for t in titles) and any("1 項交付逾期" in t for t in titles)

    # 改了預定日：重新提醒
    client.put(f"/api/deliverables/{d['id']}", headers=admin, json={"title": "主殼", "doc_number": "RSH320AB0000", "owner_id": eid, "due_date": "2026-12-24"})
    assert run(date(2026, 12, 22))["due_soon"] == 1
    # 完成後不再提醒
    doc = upload(client, admin, "RSH320AB0000", "主殼", "drawing_2d")
    client.post(f"/api/documents/{doc['id']}/release", headers=admin)
    assert run(date(2026, 12, 30)) == {"due_soon": 0, "overdue": 0, "weekly": 0}

    assert client.post("/api/system/deliverable-reminders", headers=eng).status_code == 403
    assert client.post("/api/system/deliverable-reminders", headers=admin).status_code == 200


def test_dashboard_and_reports(client, admin, make_user, fixed_today, monkeypatch):
    monkeypatch.setattr(reports, "today", lambda: TODAY)
    eng = make_user("eng1")
    make_user("eng2")
    e1, e2 = user_id(client, admin, "eng1"), user_id(client, admin, "eng2")
    p = project(client, admin)
    p2 = project(client, admin, "P-B", "升降台")
    add(client, admin, p["id"], title="下週", owner_id=e1, due_date=str(TODAY + timedelta(days=7)))
    add(client, admin, p["id"], title="逾期", owner_id=e1, due_date=str(TODAY - timedelta(days=2)))
    add(client, admin, p["id"], title="很久以後", owner_id=e1, due_date=str(TODAY + timedelta(days=60)))
    add(client, admin, p2["id"], title="別人的", owner_id=e2, due_date=str(TODAY - timedelta(days=9)))
    doc = upload(client, admin, "RSH320AB0000", "主殼", "drawing_2d")
    client.post(f"/api/documents/{doc['id']}/release", headers=admin)
    add(client, admin, p["id"], title="已交", doc_number="RSH320AB0000", owner_id=e1, due_date=str(TODAY))  # 今天發行、今天到期：準時

    dash = client.get("/api/dashboard/me", headers=eng).json()
    assert dash["counts"]["deliverables"] == 2 and dash["counts"]["deliverables_overdue"] == 1
    assert [i["title"] for i in dash["deliverables"]] == ["逾期", "下週"]

    period = {"start": str(TODAY - timedelta(days=30)), "end": str(TODAY + timedelta(days=30))}
    summ = client.get("/api/reports/summary", headers=eng, params=period).json()
    rows = {r["code"]: r for r in summ["projects"]}
    assert rows["P-A"]["deliverables"] == {"total": 4, "done": 1, "overdue": 1, "ratio": 0.25}
    dv = summ["deliverables"]
    assert dv["due"] == 3 and dv["on_time"] == 1 and dv["open"] == 2 and dv["on_time_rate"] == 0.333
    assert [o["title"] for o in dv["overdue"]] == ["別人的", "逾期"]
    only_b = client.get("/api/reports/summary", headers=eng, params={**period, "project_id": p2["id"]}).json()
    assert [o["title"] for o in only_b["deliverables"]["overdue"]] == ["別人的"]
    assert client.get("/api/reports/summary", headers=eng, params={"project_id": 0}).json()["deliverables"]["overdue"] == []

    stats = client.get("/api/deliverables/stats", headers=eng).json()
    assert stats[str(p["id"])]["overdue"] == 1 and stats[str(p2["id"])]["total"] == 1
    x = client.get("/api/reports/export.xlsx", headers=eng, params=period)
    wb = load_workbook(io.BytesIO(x.content))
    assert "交付逾期" in wb.sheetnames and wb["專案進度"]["J2"].value == "交付完成率"


def test_migration_downgrade():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0010")
    assert "deliverables" not in inspect(engine).get_table_names()
    command.upgrade(cfg, "head")
    assert "deliverables" in inspect(engine).get_table_names()

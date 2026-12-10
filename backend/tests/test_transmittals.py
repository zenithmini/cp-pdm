"""P17：發圖單與收件單位。"""

import io
import zipfile
from datetime import date, timedelta

import pypdfium2 as pdfium
from openpyxl import load_workbook

from app.services import transmittals
from tests.pdf_helpers import make_pdf


def pdf_text(data: bytes) -> str:
    pdf = pdfium.PdfDocument(data)
    try:
        return "\n".join(pdf[i].get_textpage().get_text_bounded() for i in range(len(pdf)))
    finally:
        pdf.close()


def upload(client, headers, number, title="主殼", doc_type="drawing_2d", project_id=None, filename="a.pdf", data=None):
    form = {"title": title, "doc_type": doc_type, "doc_number": number}
    if project_id:
        form["project_id"] = str(project_id)
    data = data if data is not None else make_pdf([f"{number} {title}"])
    r = client.post("/api/documents", headers=headers, data=form, files={"file": (filename, data)})
    assert r.status_code == 201, r.text
    return r.json()


def release(client, admin, doc):
    r = client.post(f"/api/documents/{doc['id']}/release", headers=admin)
    assert r.status_code == 200, r.text


def new_revision(client, headers, doc, data):
    assert client.post(f"/api/documents/{doc['id']}/revise", headers=headers).status_code == 200
    client.post(f"/api/documents/{doc['id']}/checkout", headers=headers)
    r = client.post(f"/api/documents/{doc['id']}/checkin", headers=headers, files={"file": ("a.pdf", data)})
    assert r.status_code == 201, r.text


def recipient(client, headers, name="甲營造", **kw):
    r = client.post("/api/recipients", headers=headers, json={"name": name, "contact": "林經理", **kw})
    assert r.status_code == 201, r.text
    return r.json()


def create(client, headers, **body):
    r = client.post("/api/transmittals", headers=headers, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def add(client, headers, t, doc, **body):
    return client.post(f"/api/transmittals/{t['id']}/items", headers=headers, json={"document_id": doc["id"], **body})


def notifications(client, headers):
    return client.get("/api/notifications", headers=headers).json()["items"]


def test_recipients(client, admin, make_user):
    eng = make_user("eng1")
    viewer = make_user("view1", role="viewer")
    assert client.post("/api/recipients", headers=viewer, json={"name": "x"}).status_code == 403
    r = recipient(client, eng)
    assert client.post("/api/recipients", headers=eng, json={"name": "甲營造"}).status_code == 409
    r2 = recipient(client, eng, "乙顧問")
    assert client.put(f"/api/recipients/{r2['id']}", headers=eng, json={"name": "甲營造"}).status_code == 409
    up = client.put(f"/api/recipients/{r2['id']}", headers=eng, json={"name": "乙顧問", "email": "b@example.test", "is_active": False})
    assert up.status_code == 200 and up.json()["is_active"] is False
    assert [x["name"] for x in client.get("/api/recipients", headers=viewer).json()] == [r["name"]]
    assert len(client.get("/api/recipients", headers=viewer, params={"include_inactive": True}).json()) == 2


def test_draft_rules(client, admin, make_user):
    eng = make_user("eng1")
    viewer = make_user("view1", role="viewer")
    rcp = recipient(client, eng)
    released = upload(client, eng, "RSH320AB0000")
    release(client, admin, released)
    draft_doc = upload(client, eng, "RSH320AC0000", "蓋板")
    dead = upload(client, eng, "RSH320AD0000", "舊支架")
    release(client, admin, dead)
    assert client.post(f"/api/documents/{dead['id']}/obsolete", headers=admin, json={"reason": "停用"}).status_code == 200

    assert client.post("/api/transmittals", headers=viewer, json={}).status_code == 403
    t = create(client, eng, recipient_id=rcp["id"], purpose="for_construction", subject="一樓結構")
    assert t["number"] == f"TR-{t['id']:05d}" and t["status"] == "draft" and t["recipient_name"] == "甲營造"

    r = add(client, eng, t, released)
    assert r.status_code == 201
    item = r.json()["items"][0]
    assert item["revision"] == "00" and item["released"] is True
    assert add(client, eng, t, released).status_code == 409  # 同一份不能重複
    assert add(client, eng, t, draft_doc).status_code == 409  # 施工用途不能發未發行
    assert "已作廢" in add(client, eng, t, dead).json()["detail"]

    # 改成參考用途後可以加未發行版；再改回施工用途會被擋
    body = {"recipient_id": rcp["id"], "purpose": "for_reference", "subject": "一樓結構"}
    assert client.put(f"/api/transmittals/{t['id']}", headers=eng, json=body).status_code == 200
    r = add(client, eng, t, draft_doc, copies=2)
    assert r.status_code == 201 and r.json()["items"][1]["released"] is False
    assert client.put(f"/api/transmittals/{t['id']}", headers=eng, json={**body, "purpose": "for_construction"}).status_code == 409

    item2 = r.json()["items"][1]
    r = client.put(f"/api/transmittals/{t['id']}/items/{item2['id']}", headers=eng, json={"copies": 3, "note": "給現場"})
    assert r.json()["items"][1]["copies"] == 3
    r = client.delete(f"/api/transmittals/{t['id']}/items/{item2['id']}", headers=eng)
    assert len(r.json()["items"]) == 1

    # 沒有收件單位不能發出
    t2 = create(client, eng, purpose="for_reference")
    add(client, eng, t2, released)
    assert client.post(f"/api/transmittals/{t2['id']}/issue", headers=eng).status_code == 422
    assert client.delete(f"/api/transmittals/{t2['id']}", headers=eng).status_code == 204
    assert client.get(f"/api/transmittals/{t2['id']}", headers=eng).status_code == 404

    r = client.post(f"/api/transmittals/{t['id']}/issue", headers=eng)
    assert r.status_code == 200 and r.json()["status"] == "issued" and r.json()["issued_by"]
    # 發出後不能修改、不能刪除
    assert client.put(f"/api/transmittals/{t['id']}", headers=eng, json=body).status_code == 409
    assert add(client, eng, t, draft_doc).status_code == 409
    assert client.delete(f"/api/transmittals/{t['id']}", headers=eng).status_code == 409
    # 改了通訊錄不影響已發出的單
    client.put(f"/api/recipients/{rcp['id']}", headers=eng, json={"name": "甲營造（新）", "contact": "王"})
    assert client.get(f"/api/transmittals/{t['id']}", headers=viewer).json()["recipient_name"] == "甲營造"


def test_from_deliverables(client, admin, make_user):
    eng = make_user("eng1")
    p = client.post("/api/projects", headers=admin, json={"code": "P-A", "name": "輸送機"}).json()
    a = upload(client, eng, "RSH320AB0000", project_id=p["id"])
    release(client, admin, a)
    upload(client, eng, "RSH320AC0000", "蓋板", project_id=p["id"])  # 未發行
    w = upload(client, eng, "RSH320AE0000", "不需要", project_id=p["id"])
    release(client, admin, w)
    for number, title, waived in [("RSH320AB0000", "主殼", False), ("RSH320AC0000", "蓋板", False), ("RSH320AE0000", "不需要", True), ("RSH320AF0000", "還沒畫", False)]:
        client.post(f"/api/projects/{p['id']}/deliverables", headers=eng, json={"title": title, "doc_number": number, "waived": waived})

    t = create(client, eng, purpose="for_approval")
    assert client.post(f"/api/transmittals/{t['id']}/items/from-deliverables", headers=eng).status_code == 409  # 沒選專案
    body = {"project_id": p["id"], "purpose": "for_approval"}
    client.put(f"/api/transmittals/{t['id']}", headers=eng, json=body)
    r = client.post(f"/api/transmittals/{t['id']}/items/from-deliverables", headers=eng).json()
    assert r["added"] == 1 and len(r["skipped"]) == 1 and "尚未發行" in r["skipped"][0]
    assert [i["document"]["title"] for i in r["transmittal"]["items"]] == ["主殼"]
    # 再按一次不重複加
    assert client.post(f"/api/transmittals/{t['id']}/items/from-deliverables", headers=eng).json()["added"] == 0


def test_cover_package_and_permissions(client, admin, make_user):
    client.put("/api/watermark/settings", headers=admin, json={"company": "甲設計"})
    eng = make_user("eng1")
    viewer = make_user("view1", role="viewer")
    rcp = recipient(client, eng)
    pdf_doc = upload(client, eng, "RSH320AB0000", "主殼", data=make_pdf(["主殼 組立圖"]))
    release(client, admin, pdf_doc)
    cad = upload(client, eng, "RSH320AC0000", "蓋板", filename="蓋板.dwg", data=b"AC1032 fake dwg")
    release(client, admin, cad)
    t = create(client, eng, recipient_id=rcp["id"], purpose="for_construction", subject="施工圖", file_format="both")
    add(client, eng, t, pdf_doc, copies=2)
    add(client, eng, t, cad)

    # 草稿：封面可預覽，檔案包不能下載
    draft_cover = client.get(f"/api/transmittals/{t['id']}/cover.pdf", headers=eng)
    assert draft_cover.status_code == 200 and "草稿預覽" in pdf_text(draft_cover.content)
    assert client.get(f"/api/transmittals/{t['id']}/package.zip", headers=eng).status_code == 409
    client.post(f"/api/transmittals/{t['id']}/issue", headers=eng)

    text = pdf_text(client.get(f"/api/transmittals/{t['id']}/cover.pdf", headers=viewer).content)
    for s in (t["number"], "甲營造", "林經理", "施工／製造", "RSH320AB0000", "主殼", "蓋板", "甲設計", "共 2 項，3 份"):
        assert s in text, s

    r = client.get(f"/api/transmittals/{t['id']}/package.zip", headers=eng)
    assert r.status_code == 200
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    names = zf.namelist()
    assert f"{t['number']}_發圖單.pdf" in names and "清單.xlsx" in names
    pdf_name = next(n for n in names if n.startswith("RSH320AB0000") and n.endswith(".pdf"))
    stamped = pdf_text(zf.read(pdf_name))
    assert "施工用" in stamped and "發給 甲營造" in stamped and t["number"] in stamped
    assert any(n.endswith(".dwg") for n in names)  # 工程師拿得到 CAD 原檔
    ws = load_workbook(io.BytesIO(zf.read("清單.xlsx"))).active
    notes = [row[5] for row in ws.iter_rows(min_row=3, values_only=True)]
    assert "沒有 PDF（CAD Worker 尚未轉出）" in notes

    # 檢視者：只拿 PDF，沒有 CAD 原檔
    vz = zipfile.ZipFile(io.BytesIO(client.get(f"/api/transmittals/{t['id']}/package.zip", headers=viewer).content))
    assert not any(n.endswith(".dwg") for n in vz.namelist())
    assert "施工用" in pdf_text(vz.read(pdf_name))

    # 不加浮水印的發圖單：工程師拿到原樣 PDF，檢視者仍然有浮水印
    t2 = create(client, eng, recipient_id=rcp["id"], purpose="for_reference", stamp=False)
    add(client, eng, t2, pdf_doc)
    client.post(f"/api/transmittals/{t2['id']}/issue", headers=eng)
    plain = zipfile.ZipFile(io.BytesIO(client.get(f"/api/transmittals/{t2['id']}/package.zip", headers=eng).content))
    assert "參考用" not in pdf_text(plain.read(pdf_name))
    vplain = zipfile.ZipFile(io.BytesIO(client.get(f"/api/transmittals/{t2['id']}/package.zip", headers=viewer).content))
    assert "參考用" in pdf_text(vplain.read(pdf_name))

    actions = [a["action"] for a in client.get("/api/audit", headers=admin, params={"entity_type": "transmittal"}).json()["items"]]
    assert actions.count("transmittal_download") == 4 and "transmittal_issue" in actions


def test_reply_cancel_and_document_history(client, admin, make_user):
    eng = make_user("eng1")
    eng2 = make_user("eng2")
    rcp = recipient(client, eng)
    doc = upload(client, eng, "RSH320AB0000")
    release(client, admin, doc)
    t = create(client, eng, recipient_id=rcp["id"], purpose="for_approval", reply_due=str(date.today() + timedelta(days=7)))
    add(client, eng, t, doc)
    assert client.post(f"/api/transmittals/{t['id']}/reply", headers=eng, data={"code": "A"}).status_code == 409  # 草稿不能回覆
    client.post(f"/api/transmittals/{t['id']}/issue", headers=eng)
    assert client.get("/api/dashboard/me", headers=eng).json()["counts"]["transmittals"] == 1

    assert client.post(f"/api/transmittals/{t['id']}/reply", headers=eng2, data={"code": "X"}).status_code == 422
    r = client.post(
        f"/api/transmittals/{t['id']}/reply", headers=eng2,
        data={"code": "c", "reply_on": "2026-12-01", "note": "尺寸標註不足"}, files={"file": ("意見.pdf", b"%PDF-comments")},
    )
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "replied" and out["reply_code"] == "C" and out["reply_on"] == "2026-12-01" and out["reply_filename"] == "意見.pdf"
    f = client.get(f"/api/transmittals/{t['id']}/reply-file", headers=eng)
    assert f.content == b"%PDF-comments"
    n = notifications(client, eng)
    assert any("退回修改" in x["title"] and x["link"] == f"/transmittals/{t['id']}" for x in n)
    assert client.get("/api/dashboard/me", headers=eng).json()["counts"]["transmittals"] == 0

    hist = client.get(f"/api/documents/{doc['id']}/transmittals", headers=eng).json()
    assert len(hist) == 1 and hist[0]["number"] == t["number"] and hist[0]["reply_code"] == "C"

    assert client.post(f"/api/transmittals/{t['id']}/cancel", headers=eng, json={"reason": " "}).status_code == 422
    r = client.post(f"/api/transmittals/{t['id']}/cancel", headers=eng, json={"reason": "發錯單位"})
    assert r.json()["status"] == "cancelled" and r.json()["cancel_reason"] == "發錯單位"
    assert client.get(f"/api/transmittals/{t['id']}/package.zip", headers=eng).status_code == 409
    assert "已作廢" in pdf_text(client.get(f"/api/transmittals/{t['id']}/cover.pdf", headers=eng).content)


def test_new_revision_flags_superseded(client, admin, make_user):
    eng = make_user("eng1")
    rcp = recipient(client, eng)
    p = client.post("/api/projects", headers=admin, json={"code": "P-A", "name": "輸送機"}).json()
    doc = upload(client, eng, "RSH320AB0000", project_id=p["id"])
    release(client, admin, doc)
    client.post(f"/api/projects/{p['id']}/deliverables", headers=eng, json={"title": "主殼", "doc_number": "RSH320AB0000"})
    t = create(client, eng, recipient_id=rcp["id"], purpose="for_construction", project_id=p["id"])
    add(client, eng, t, doc)
    client.post(f"/api/transmittals/{t['id']}/issue", headers=eng)
    d = client.get(f"/api/projects/{p['id']}/deliverables", headers=eng).json()["items"][0]
    assert d["transmittal"]["number"] == t["number"] and d["transmittal"]["revision"] == "00"
    assert client.get("/api/transmittals", headers=eng, params={"flag": "superseded"}).json()["total"] == 0

    new_revision(client, eng, doc, make_pdf(["主殼 01 版"]))
    release(client, admin, doc)
    n = notifications(client, eng)
    assert any("已發圖的文件出新版" in x["title"] and "00 版" in x["body"] for x in n)
    lst = client.get("/api/transmittals", headers=eng, params={"flag": "superseded"}).json()
    assert lst["total"] == 1 and lst["items"][0]["superseded"] is True
    detail = client.get(f"/api/transmittals/{t['id']}", headers=eng).json()
    assert detail["items"][0]["newer_revision"] == "01"
    assert client.get(f"/api/documents/{doc['id']}/transmittals", headers=eng).json()[0]["newer_revision"] == "01"

    # 施工用途只能發最新發行版
    t2 = create(client, eng, recipient_id=rcp["id"], purpose="for_construction")
    old = client.get(f"/api/documents/{doc['id']}/versions", headers=eng).json()[-1]
    assert old["revision"] == "00"
    assert "最新發行版" in add(client, eng, t2, doc, version_id=old["id"]).json()["detail"]
    r = add(client, eng, t2, doc)
    assert r.json()["items"][0]["revision"] == "01"

    # 篩選與匯出
    assert client.get("/api/transmittals", headers=eng, params={"project_id": p["id"]}).json()["total"] == 1
    assert client.get("/api/transmittals", headers=eng, params={"project_id": 0}).json()["total"] == 1
    assert client.get("/api/transmittals", headers=eng, params={"status": "draft"}).json()["total"] == 1
    assert client.get("/api/transmittals", headers=eng, params={"q": "甲營"}).json()["total"] == 2
    assert client.get("/api/transmittals", headers=eng, params={"status": "bogus"}).status_code == 422
    x = client.get("/api/transmittals/export.xlsx", headers=eng)
    ws = load_workbook(io.BytesIO(x.content)).active
    rows = list(ws.iter_rows(min_row=2, values_only=True))
    assert any(r[0] == t["number"] and r[15] == "01" for r in rows)


def test_reply_overdue_reminders(client, admin, make_user):
    from app.db import SessionLocal

    eng = make_user("eng1")
    rcp = recipient(client, eng)
    doc = upload(client, eng, "RSH320AB0000")
    release(client, admin, doc)
    t = create(client, eng, recipient_id=rcp["id"], purpose="for_approval", reply_due="2026-12-10")
    add(client, eng, t, doc)
    client.post(f"/api/transmittals/{t['id']}/issue", headers=eng)
    ref = create(client, eng, recipient_id=rcp["id"], purpose="for_reference", reply_due="2026-12-10")
    add(client, eng, ref, doc)
    client.post(f"/api/transmittals/{ref['id']}/issue", headers=eng)

    def run(day):
        with SessionLocal() as db:
            stats = transmittals.send_reminders(db, day)
            db.commit()
        return stats["transmittal_overdue"]

    assert run(date(2026, 12, 10)) == 0  # 當天還不算逾期
    assert run(date(2026, 12, 11)) == 1  # 參考用途不需回覆，不提醒
    assert run(date(2026, 12, 11)) == 0
    assert run(date(2026, 12, 17)) == 0
    assert run(date(2026, 12, 18)) == 1
    assert sum("逾期未回覆" in x["title"] for x in notifications(client, eng)) == 2
    client.post(f"/api/transmittals/{t['id']}/reply", headers=eng, data={"code": "A"})
    assert run(date(2026, 12, 30)) == 0

    # 管理員的「立即執行每日提醒」也會跑發圖單
    r = client.post("/api/system/deliverable-reminders", headers=admin)
    assert "transmittal_overdue" in r.json()


def test_home_overdue_order(client, admin, make_user, monkeypatch):
    eng = make_user("eng1")
    rcp = recipient(client, eng)
    doc = upload(client, eng, "RSH320AB0000")
    release(client, admin, doc)
    monkeypatch.setattr(transmittals, "today", lambda: date(2026, 12, 20))
    ids = []
    for due in ("2026-12-30", "2026-12-15", None):
        t = create(client, eng, recipient_id=rcp["id"], purpose="for_approval", reply_due=due)
        add(client, eng, t, doc)
        client.post(f"/api/transmittals/{t['id']}/issue", headers=eng)
        ids.append(t["id"])
    home = client.get("/api/dashboard/me", headers=eng).json()
    assert home["counts"]["transmittals"] == 3 and home["counts"]["transmittals_overdue"] == 1
    assert [x["id"] for x in home["transmittals"]] == [ids[1], ids[0], ids[2]]
    assert client.get("/api/transmittals", headers=eng, params={"flag": "overdue"}).json()["total"] == 1
    assert client.get("/api/transmittals", headers=eng, params={"flag": "pending"}).json()["total"] == 3


def test_migration_downgrade():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0011")
    names = inspect(engine).get_table_names()
    assert "transmittals" not in names and "recipients" not in names and "deliverables" in names
    command.upgrade(cfg, "head")
    assert {"transmittals", "transmittal_items", "recipients"} <= set(inspect(engine).get_table_names())

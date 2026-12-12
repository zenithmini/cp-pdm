"""P26：現場回報。"""

import io

from PIL import Image

from tests.pdf_helpers import make_pdf

DRAWING = make_pdf(["主殼 組立圖\n"])


def upload(client, headers, number, title):
    r = client.post(
        "/api/documents",
        headers=headers,
        data={"title": title, "doc_type": "drawing_2d", "doc_number": number},
        files={"file": (f"{number}.pdf", DRAWING)},
    )
    assert r.status_code == 201, r.text
    return r.json()


def release(client, admin, doc):
    r = client.post(f"/api/documents/{doc['id']}/release", headers=admin)
    assert r.status_code == 200, r.text


def token_of(client, headers, doc, idx=-1):
    return client.get(f"/api/documents/{doc['id']}/versions", headers=headers).json()[idx]["qr_token"]


def photo(w=3000, h=1000, exif=False, fmt="JPEG"):
    img = Image.new("RGB", (w, h), (200, 30, 30))
    img.paste((30, 30, 200), (0, 0, w // 4, h))  # 左邊藍色，用來確認轉正方向
    buf = io.BytesIO()
    if exif:
        ex = Image.Exif()
        ex[0x0112] = 6  # Orientation：順時針轉 90 度
        ex[0x010F] = "PhoneMaker"
        ex[0x8825] = {1: "N", 2: (25.0, 2.0, 30.0)}  # GPSInfo
        img.save(buf, fmt, exif=ex.tobytes())
    else:
        img.save(buf, fmt)
    return buf.getvalue()


def report(client, token, headers=None, photos=(), **data):
    client.cookies.clear()
    form = {"category": "dimension", "description": "孔位與現場螺栓不符", "name": "陳師傅", "company": "大成機械", "contact": "0912-345678"}
    form.update(data)
    files = [("photos", (f"p{i}.jpg", p, "image/jpeg")) for i, p in enumerate(photos)]
    return client.post(f"/api/qr/{token}/reports", headers=headers or {}, data=form, files=files or None)


def uid(client, admin, username):
    return next(u["id"] for u in client.get("/api/users", headers=admin).json() if u["username"] == username)


def notes(client, headers):
    return client.get("/api/notifications", headers=headers).json()["items"]


def setup(client, admin, make_user):
    eng = make_user("eng")
    qa = make_user("qa")
    other = make_user("other")
    viewer = make_user("viewer", role="viewer")
    g = client.post("/api/groups", headers=admin, json={"name": "現場回報處理", "member_ids": [uid(client, admin, "qa")]}).json()
    r = client.put("/api/field-reports/settings", headers=admin, json={"enabled": True, "public": True, "group_id": g["id"]})
    assert r.status_code == 200, r.text
    doc = upload(client, eng, "RSH320AC0100", "主殼")
    release(client, admin, doc)
    return eng, qa, other, viewer, doc


def test_anonymous_report_with_photos(client, admin, make_user):
    eng, qa, other, viewer, doc = setup(client, admin, make_user)
    token = token_of(client, admin, doc)
    scan = client.get(f"/api/qr/{token}").json()
    assert scan["report_enabled"] is True

    r = report(client, token, photos=[photo(exif=True), photo(800, 600, fmt="PNG")])
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["number"] == "FR-00001" and out["track_url"] == f"/q/r/{out['track_token']}" and len(out["track_token"]) == 24

    # 負責人（文件建立者）與處理群組收到通知，無關的人沒有
    for h in (eng, qa):
        n = notes(client, h)[0]
        assert n["title"].startswith("現場回報：FR-00001") and "主殼" in n["title"] and "陳師傅（大成機械）" in n["body"]
        assert "附 2 張照片" in n["body"] and n["link"].startswith("/field-reports/")
    assert not notes(client, other)

    rid = int(notes(client, eng)[0]["link"].rsplit("/", 1)[1])
    d = client.get(f"/api/field-reports/{rid}", headers=eng).json()
    assert d["status"] == "open" and d["category_label"] == "尺寸問題" and d["reporter"]["contact"] == "0912-345678"
    assert d["document"]["id"] == doc["id"] and d["old_version"] is False and len(d["photos"]) == 2

    # 照片：轉正、縮到長邊 2000、移除 EXIF（含 GPS）
    client.cookies.clear()
    assert client.get(f"/api/field-reports/{rid}/photos/1").status_code == 401
    p = client.get(f"/api/field-reports/{rid}/photos/1", headers=viewer)
    assert p.status_code == 200 and p.headers["content-type"] == "image/jpeg"
    img = Image.open(io.BytesIO(p.content))
    assert img.size == (667, 2000)  # 3000x1000 轉 90 度再縮
    assert not img.getexif() and "exif" not in img.info
    assert img.getpixel((img.width // 2, 50))[2] > 150  # 原本左邊的藍色轉到上方
    assert client.get(f"/api/field-reports/{rid}/photos/3", headers=eng).status_code == 404

    # 追蹤頁不需登入
    client.cookies.clear()
    t = client.get(f"/api/field-reports/track/{out['track_token']}").json()
    assert t["number"] == "FR-00001" and t["status_label"] == "待處理" and t["document"]["revision"] == "00"
    assert "contact" not in str(t) and client.get("/api/field-reports/track/nope").status_code == 404

    # 首頁與文件頁
    assert client.get("/api/dashboard/me", headers=qa).json()["counts"]["field_reports"] == 1
    assert client.get("/api/dashboard/me", headers=eng).json()["field_reports"][0]["number"] == "FR-00001"
    assert client.get("/api/dashboard/me", headers=other).json()["counts"]["field_reports"] == 0
    assert client.get(f"/api/documents/{doc['id']}", headers=eng).json()["open_field_reports"] == 1

    logs = client.get("/api/audit", headers=admin, params={"action": "field_report_create"}).json()
    items = logs["items"] if isinstance(logs, dict) else logs
    assert items and items[0]["detail"]["ip"]


def test_validation_and_access(client, admin, make_user):
    eng, qa, other, viewer, doc = setup(client, admin, make_user)
    token = token_of(client, admin, doc)
    assert report(client, token, description="  ").status_code == 422
    assert report(client, token, contact="").status_code == 422
    assert report(client, token, category="weird").status_code == 422
    assert report(client, token, photos=[photo(100, 100)] * 6).status_code == 422
    bad = report(client, token, photos=[b"not an image"])
    assert bad.status_code == 422 and "照片" in bad.json()["detail"]
    assert report(client, "1-aaaaaaaaaaaa").status_code == 404

    # 登入者自動帶入身分，不必填姓名
    me = report(client, token, headers=other, name="", contact="", company="")
    assert me.status_code == 201, me.text
    rid = client.get("/api/field-reports", headers=admin).json()["items"][0]["id"]
    d = client.get(f"/api/field-reports/{rid}", headers=admin).json()
    assert d["reporter"]["name"] == "Other" and d["reporter"]["user"]["username"] == "other"

    # 關閉免登入：未登入回 401，登入仍可回報；查詢頁不顯示回報按鈕
    client.put("/api/field-reports/settings", headers=admin, json={"enabled": True, "public": False, "group_id": None})
    assert report(client, token).status_code == 401
    assert client.get(f"/api/qr/{token}").json()["report_enabled"] is False
    assert report(client, token, headers=other).status_code == 201
    client.put("/api/field-reports/settings", headers=admin, json={"enabled": False, "public": True, "group_id": None})
    assert report(client, token, headers=other).status_code == 403
    assert client.put("/api/field-reports/settings", headers=eng, json={"enabled": True}).status_code == 403
    assert client.put("/api/field-reports/settings", headers=admin, json={"group_id": 9999}).status_code == 422

    # 頻率限制：每個 IP 每小時 10 筆，格式錯誤也算（上面已經用掉 8 次；401、403 不算）
    client.put("/api/field-reports/settings", headers=admin, json={"enabled": True, "public": True, "group_id": None})
    assert report(client, token).status_code == 201
    assert report(client, token, description="").status_code == 422
    assert report(client, token).status_code == 429


def test_old_version_and_actions(client, admin, make_user):
    eng, qa, other, viewer, doc = setup(client, admin, make_user)
    old = token_of(client, admin, doc)
    r = client.post(f"/api/documents/{doc['id']}/revise", headers=eng)
    assert r.status_code in (200, 201), r.text
    release(client, admin, doc)

    assert report(client, old).status_code == 201
    n = notes(client, qa)[0]
    assert "回報的是舊版 00，最新版是 01" in n["body"]
    rid = client.get("/api/field-reports", headers=eng, params={"status": "open"}).json()["items"][0]["id"]
    d = client.get(f"/api/field-reports/{rid}", headers=eng).json()
    assert d["old_version"] is True and d["latest_revision"] == "01" and d["version"]["revision"] == "00"

    # 檢視者不能處理
    assert client.post(f"/api/field-reports/{rid}/acknowledge", headers=viewer).status_code == 403

    d = client.post(f"/api/field-reports/{rid}/acknowledge", headers=eng).json()
    assert d["status"] == "acknowledged" and d["assignee"]["username"] == "eng"
    client.post(f"/api/field-reports/{rid}/reply", headers=eng, json={"body": "內部：查 BOM", "public": False})
    d = client.post(f"/api/field-reports/{rid}/reply", headers=qa, json={"body": "已確認，請依 01 版施工", "public": True}).json()
    assert [x["public"] for x in d["replies"]] == [False, True]
    assert client.post(f"/api/field-reports/{rid}/resolve", headers=eng, json={"resolution": " "}).status_code == 422
    d = client.post(f"/api/field-reports/{rid}/resolve", headers=eng, json={"resolution": "舊版問題，01 版已修正"}).json()
    assert d["status"] == "resolved" and d["resolved_by"]["username"] == "eng"
    assert client.post(f"/api/field-reports/{rid}/resolve", headers=eng, json={"resolution": "x"}).status_code == 409

    from app.db import SessionLocal
    from app.models import FieldReport

    with SessionLocal() as s:
        tt = s.get(FieldReport, rid).track_token
    client.cookies.clear()
    t = client.get(f"/api/field-reports/track/{tt}").json()
    assert [x["body"] for x in t["replies"]] == ["已確認，請依 01 版施工"] and t["resolution"] == "舊版問題，01 版已修正"

    d = client.post(f"/api/field-reports/{rid}/reopen", headers=qa).json()
    assert d["status"] == "acknowledged" and d["resolved_at"] is None
    c = client.post(f"/api/field-reports/{rid}/convert", headers=qa)
    assert c.status_code == 200, c.text
    c = c.json()
    assert c["report"]["status"] == "converted" and c["report"]["ecr"]["number"] == c["ecr_number"]
    ecr = client.get(f"/api/changes/ecr/{c['ecr_id']}", headers=qa).json()
    assert ecr["title"].startswith("現場回報 FR-00001：孔位") and "陳師傅" in ecr["reason"] and ecr["status"] == "draft"
    assert [x["id"] for x in ecr["documents"]] == [doc["id"]]
    assert client.post(f"/api/field-reports/{rid}/convert", headers=qa).status_code == 409
    client.cookies.clear()
    assert client.get(f"/api/field-reports/track/{tt}").json()["ecr_number"] == c["ecr_number"]
    assert client.get(f"/api/documents/{doc['id']}", headers=eng).json()["open_field_reports"] == 0
    assert client.get("/api/field-reports", headers=eng, params={"status": "closed", "document_id": doc["id"]}).json()["total"] == 1
    assert client.get("/api/field-reports", headers=other, params={"mine": True}).json()["total"] == 0
    assert client.get("/api/field-reports", headers=eng, params={"mine": True}).json()["total"] == 1

    actions = {x["action"] for x in client.get("/api/audit", headers=admin, params={"entity_type": "field_report"}).json()["items"]}
    assert {"field_report_create", "field_report_acknowledge", "field_report_reply", "field_report_resolve",
            "field_report_reopen", "field_report_convert"} <= actions


def test_migration_downgrade():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0019")
    assert "field_reports" not in inspect(engine).get_table_names()
    command.upgrade(cfg, "head")
    assert {"field_reports", "field_report_photos", "field_report_replies"} <= set(inspect(engine).get_table_names())

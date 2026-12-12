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
    d = client.post(f"/api/field-reports/{rid}/reply", headers=qa, json={"body": "已確認，請依 01 版加工", "public": True}).json()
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
    assert [x["body"] for x in t["replies"]] == ["已確認，請依 01 版加工"] and t["resolution"] == "舊版問題，01 版已修正"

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


def test_migration_downgrade_0020():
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


def test_report_stats(client, admin, make_user):
    from datetime import datetime, timedelta, timezone

    from openpyxl import load_workbook

    from app.db import SessionLocal
    from app.models import FieldReport

    eng, qa, other, viewer, doc_a = setup(client, admin, make_user)
    p = client.post("/api/projects", headers=admin, json={"code": "PRJ-01", "name": "輸送機"}).json()
    r = client.post(
        "/api/documents", headers=eng, data={"title": "支架", "doc_type": "drawing_2d", "doc_number": "RSH320AD0100", "project_id": str(p["id"])},
        files={"file": ("b.pdf", DRAWING)},
    )
    doc_b = r.json()
    release(client, admin, doc_b)
    ta0, tb = token_of(client, admin, doc_a), token_of(client, admin, doc_b)

    def ids():
        return [x["id"] for x in client.get("/api/field-reports", headers=admin, params={"page_size": 200}).json()["items"]][::-1]

    assert report(client, ta0, photos=[photo(400, 300)]).status_code == 201  # r1 大成機械 尺寸
    assert report(client, ta0, category="conflict").status_code == 201  # r2 大成機械 干涉
    assert report(client, ta0, company="", name="林先生").status_code == 201  # r3 未填公司
    assert report(client, tb, headers=other, category="unclear", name="", contact="", company="").status_code == 201  # r4 內部同仁
    client.post(f"/api/documents/{doc_a['id']}/revise", headers=eng)
    release(client, admin, doc_a)
    assert report(client, ta0, company="宏達工程").status_code == 201  # r5 舊版
    r1, r2, r3, r4, r5 = ids()

    # 首次回應：認領時寫入，之後回覆不覆寫
    first = client.post(f"/api/field-reports/{r1}/acknowledge", headers=eng).json()["first_response_at"]
    assert first
    assert client.post(f"/api/field-reports/{r1}/reply", headers=eng, json={"body": "收到"}).json()["first_response_at"][:19] == first[:19]
    client.post(f"/api/field-reports/{r1}/resolve", headers=eng, json={"resolution": "現場說明"})
    client.post(f"/api/field-reports/{r2}/convert", headers=qa)
    client.post(f"/api/field-reports/{r4}/acknowledge", headers=qa)
    client.post(f"/api/field-reports/{r5}/resolve", headers=eng, json={"resolution": "請用 01 版"})

    now = datetime.now(timezone.utc)
    ago = lambda d: now - timedelta(days=d)  # noqa: E731
    times = {  # (建立, 首次回應, 結案)
        r1: (ago(10), ago(8), ago(7)),
        r2: (ago(10), ago(5), ago(5)),
        r3: (ago(5), None, None),
        r4: (ago(2), ago(1.75), None),
        r5: (ago(1), ago(0.5), ago(0.5)),
    }
    with SessionLocal() as s:
        for rid, (c, f, z) in times.items():
            fr = s.get(FieldReport, rid)
            fr.created_at, fr.first_response_at, fr.resolved_at = c, f, z
        a = s.get(FieldReport, r5).document
        a.versions[0].released_at = ago(20)
        a.versions[-1].released_at = ago(1.5)  # 01 版在 r5 之前、r1～r3 之後發行
        s.commit()

    st = client.get("/api/reports/summary", headers=viewer).json()["field_reports"]
    assert st["total"] == 5
    assert st["status"] == {"open": 1, "acknowledged": 1, "resolved": 2, "converted": 1}
    assert st["converted_ratio"] == 0.2 and st["old_version"] == 1 and st["old_version_ratio"] == 0.2 and st["with_photos_ratio"] == 0.2
    assert st["response"]["count"] == 4 and abs(st["response"]["avg_days"] - 1.94) < 0.06 and abs(st["response"]["median_days"] - 1.25) < 0.06
    assert st["resolve"] == {"count": 3, "avg_days": 2.8, "median_days": 3.0, "max_days": 5.0}
    assert st["slow_response"] == 2  # r2 隔 5 天才回應、r3 5 天沒人理
    cats = {c["category"]: c for c in st["categories"]}
    assert cats["dimension"]["count"] == 3 and cats["conflict"]["converted"] == 1 and cats["unclear"]["count"] == 1
    top = st["documents"]
    assert [d["id"] for d in top] == [doc_a["id"], doc_b["id"]]
    assert top[0] | {"title": ""} == {"id": doc_a["id"], "doc_number": "RSH320AC0101", "title": "", "count": 4, "open": 1, "converted": 1, "old_version": 1}
    assert [(x["source"], x["count"]) for x in st["sources"]] == [("大成機械", 2), ("內部同仁", 1), ("宏達工程", 1), ("未填公司", 1)]
    assert [(h["user"], h["count"], h["open"], h["avg_resolve_days"]) for h in st["handlers"]] == [("Qa", 2, 1, 5.0), ("Eng", 1, 0, 3.0)]
    assert st["unassigned"] == 2
    assert sum(st["trend"]["new"]) == 5 and sum(st["trend"]["closed"]) == 3
    assert [o["id"] for o in st["open"]] == [r3, r4] and st["open"][0]["age_days"] == 5.0
    assert {p["name"]: p["count"] for p in st["projects"]} == {"未指定專案": 4, "輸送機": 1}

    # 專案與期間篩選
    assert client.get("/api/reports/summary", headers=viewer, params={"project_id": p["id"]}).json()["field_reports"]["total"] == 1
    assert client.get("/api/reports/summary", headers=viewer, params={"project_id": 0}).json()["field_reports"]["total"] == 4
    old = {"start": str((now - timedelta(days=60)).date()), "end": str((now - timedelta(days=30)).date())}
    st = client.get("/api/reports/summary", headers=viewer, params=old).json()["field_reports"]
    assert st["total"] == 0 and len(st["open"]) == 2  # 未結清單不受期間限制

    # Excel
    x = client.get("/api/reports/export.xlsx", headers=viewer)
    assert x.status_code == 200
    wb = load_workbook(io.BytesIO(x.content))
    assert {"現場回報統計", "現場回報明細"} <= set(wb.sheetnames)
    rows = list(wb["現場回報明細"].iter_rows(min_row=3, values_only=True))
    assert len(rows) == 5 and rows[0][0] == "FR-00001" and rows[4][5] == "是" and rows[1][14].startswith("ECR-")
    stats = [r[0] for r in wb["現場回報統計"].iter_rows(min_row=3, values_only=True)]
    assert "回報舊版比例" in stats and "問題最多的圖面" in stats


def test_migration_first_response_backfill(client, admin, make_user):
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import SessionLocal, engine
    from app.main import ALEMBIC_INI
    from app.models import FieldReport

    eng, qa, other, viewer, doc = setup(client, admin, make_user)
    token = token_of(client, admin, doc)
    report(client, token)
    report(client, token)
    rid1, rid2 = [x["id"] for x in client.get("/api/field-reports", headers=admin).json()["items"]][::-1]
    client.post(f"/api/field-reports/{rid1}/acknowledge", headers=eng)
    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0021")
    assert "first_response_at" not in {c["name"] for c in inspect(engine).get_columns("field_reports")}
    command.upgrade(cfg, "head")
    with SessionLocal() as s:
        assert s.get(FieldReport, rid1).first_response_at is not None  # 從稽核紀錄回填
        assert s.get(FieldReport, rid2).first_response_at is None

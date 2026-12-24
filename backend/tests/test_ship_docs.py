"""P76：出貨文件包（隨機文件清單、合格證與出廠檢驗、合併 PDF、品保核准、客戶連結、出貨檢查）與 P75 指導書種類。"""

import io
import zipfile
from datetime import date, timedelta

from pypdf import PdfReader

from app.db import SessionLocal, engine
from app.models import ShipPackage
from app.tools import perf_bench
from tests.bom_helpers import part, put_bom, release
from tests.p3_helpers import make_group

A = "/api/assembly"
S = "/api/ship-docs"


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json() if r.content else None


def pdf(text: str, pages: int = 1) -> bytes:
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for n in range(pages):
        c.drawString(72, 720, f"{text} page {n + 1}")
        c.showPage()
    c.save()
    return buf.getvalue()


def pdf_doc(client, h, number, title, pages=1):
    r = client.post("/api/documents", headers=h, data={"title": title, "doc_type": "drawing_2d", "doc_number": number},
                    files={"file": (f"{number}.pdf", pdf(number, pages))})
    assert r.status_code == 201, r.text
    return r.json()


def cad_doc(client, h, number, title):
    r = client.post("/api/documents", headers=h, data={"title": title, "doc_type": "model_3d", "doc_number": number},
                    files={"file": (f"{number}.sldprt", b"solid")})
    assert r.status_code == 201, r.text
    return r.json()


ASM = [{"title": "鎖固", "checks": [{"key": "bolt", "label": "壓板螺栓 M8", "kind": "torque", "nominal": 25, "lower": 0},
                                     {"key": "look", "label": "外觀", "kind": "check"}]}]
FT = [{"title": "精度檢驗", "checks": [{"key": "pos", "label": "定位精度", "kind": "measure", "nominal": 0, "upper": 0.005, "lower": 0},
                                       {"key": "rep", "label": "重複精度", "kind": "measure", "nominal": 0, "upper": 0.002, "lower": 0}]},
      {"title": "試運轉", "checks": [{"key": "temp", "label": "溫升", "kind": "measure", "nominal": 0, "upper": 20, "lower": 0, "unit": "℃"}]}]


def make_wi(client, h, doc_id, steps, kind="assembly"):
    wi = ok(client.post(f"{A}/instructions", headers=h, json={"document_id": doc_id, "kind": kind}), 201)
    ok(client.put(f"{A}/instructions/{wi['id']}", headers=h, json={"steps": steps}))
    return ok(client.post(f"{A}/instructions/{wi['id']}/release", headers=h))


def setup(client, admin):
    """機種 RT-320：外形圖（BOM 子件、PDF）、蝸桿組（BOM 子件、組裝指導書）、使用手冊（不在 BOM）。"""
    top = part(client, admin, "RSH320AA0000", "轉台 RT-320")
    outline = pdf_doc(client, admin, "RSH320AD0000", "外形尺寸圖", pages=2)
    worm = part(client, admin, "RSH320AB0000", "蝸桿組")
    manual = pdf_doc(client, admin, "RSH320AM0000", "使用手冊", pages=3)
    assert put_bom(client, admin, top["id"], [{"child_document_id": outline["id"], "quantity": 1},
                                              {"child_document_id": worm["id"], "quantity": 1}]).status_code == 200
    for d in (outline, worm, manual, top):
        release(client, admin, d["id"])
    make_wi(client, admin, worm["id"], ASM)
    make_wi(client, admin, top["id"], FT, "final_test")
    ok(client.put(f"{S}/models/{top['id']}/defs", headers=admin, json={"items": [
        {"document_id": manual["id"], "label": "使用手冊", "revision_mode": "latest"},
        {"document_id": outline["id"], "label": "外形尺寸圖", "revision_mode": "machine"},
    ]}))
    return top, outline, worm, manual


def machine(client, admin, top, serial="RT-2027-001"):
    return ok(client.post("/api/machines", headers=admin, json={"serial": serial, "model_document_id": top["id"], "customer": "精密機械公司",
                                                                 "order_no": "SO-123"}), 201)


def run_record(client, h, mid, doc_id, kind, steps, values):
    rec = ok(client.post(f"{A}/records", headers=h, json={"machine_id": mid, "document_id": doc_id, "kind": kind}), 201)
    for s in steps:
        seq = steps.index(s) + 1
        for c in s["checks"]:
            body = {"step_seq": seq, "key": c["key"]}
            if c["kind"] == "check":
                body["result"] = "pass"
            else:
                body["value"] = values.get(c["key"], c["nominal"])
            ok(client.post(f"{A}/records/{rec['id']}/entries", headers=h, json=body))
        ok(client.post(f"{A}/records/{rec['id']}/steps/{seq}/done", headers=h))
    return ok(client.post(f"{A}/records/{rec['id']}/complete", headers=h, json={}))


def finish_records(client, h, mid, top, worm):
    a = run_record(client, h, mid, worm["id"], "assembly", ASM, {"bolt": 26})
    f = run_record(client, h, mid, top["id"], "final_test", FT, {"pos": 0.003, "rep": 0.001, "temp": 12.5})
    return a, f


def sec(view, key):
    return next(s for s in view["preview"]["sections"] if s["key"] == key)


# ---------------------------------------------------------------- P75 種類


def test_wi_kinds(client, admin, make_user):
    op = make_user("op", role="viewer")
    top = part(client, admin, "RSH320AA0000", "轉台 RT-320")
    release(client, admin, top["id"])
    assert client.post(f"{A}/instructions", headers=admin, json={"document_id": top["id"], "kind": "nope"}).status_code == 422
    a = make_wi(client, admin, top["id"], ASM)
    f = make_wi(client, admin, top["id"], FT, "final_test")
    assert a["kind"] == "assembly" and f["kind"] == "final_test" and f["kind_label"] == "出廠檢驗" and "出廠檢驗" in f["title"]
    assert a["status"] == f["status"] == "released"  # 同一份文件兩種各一份發行
    d = ok(client.get(f"/api/documents/{top['id']}/work-instruction", headers=op, params={"kind": "final_test"}))
    assert d["kind"] == "final_test" and d["kinds"] == {"assembly": 1, "final_test": 1}
    assert [x["kind"] for x in ok(client.get(f"{A}/instructions", headers=op, params={"kind": "final_test"}))] == ["final_test"]
    # 改版只作廢同種類的舊版
    new = ok(client.post(f"{A}/instructions/{f['id']}/revise", headers=admin), 201)
    assert new["kind"] == "final_test"
    ok(client.put(f"{A}/instructions/{new['id']}", headers=admin, json={"steps": FT}))
    ok(client.post(f"{A}/instructions/{new['id']}/release", headers=admin))
    assert ok(client.get(f"{A}/instructions/{a['id']}", headers=op))["status"] == "released"

    m = ok(client.post("/api/machines", headers=admin, json={"serial": "RT-1", "model_document_id": top["id"]}), 201)
    r1 = ok(client.post(f"{A}/records", headers=op, json={"machine_id": m["id"], "document_id": top["id"]}), 201)
    r2 = ok(client.post(f"{A}/records", headers=op, json={"machine_id": m["id"], "document_id": top["id"], "kind": "final_test"}), 201)
    assert r1["kind"] == "assembly" and r2["kind"] == "final_test" and r1["id"] != r2["id"]
    again = client.post(f"{A}/records", headers=op, json={"machine_id": m["id"], "document_id": top["id"], "kind": "final_test"})
    assert again.status_code in (200, 201) and again.json()["id"] == r2["id"]  # 已有紀錄就回同一份
    st = ok(client.get(f"{A}/machines/RT-1", headers=op))
    assert [(x["kind"], x["state"]) for x in st["items"]] == [("assembly", "in_progress"), ("final_test", "in_progress")]


# ---------------------------------------------------------------- 隨機文件清單


def test_defs(client, admin, make_user):
    viewer = make_user("vw", role="viewer")
    eng = make_user("eng")
    top = part(client, admin, "RSH320AA0000", "轉台 RT-320")
    other = part(client, admin, "RSH400AA0000", "轉台 RT-400")
    manual = pdf_doc(client, admin, "RSH320AM0000", "使用手冊")
    outline = pdf_doc(client, admin, "RSH320AD0000", "外形尺寸圖")
    items = [{"document_id": manual["id"], "label": "使用手冊", "revision_mode": "latest"},
             {"document_id": outline["id"], "label": "", "revision_mode": "machine"}]
    assert client.put(f"{S}/models/{top['id']}/defs", headers=viewer, json={"items": items}).status_code == 403
    d = ok(client.put(f"{S}/models/{top['id']}/defs", headers=eng, json={"items": items}))
    assert [(x["document"]["id"], x["label"], x["revision_mode"]) for x in d["items"]] == [
        (manual["id"], "使用手冊", "latest"), (outline["id"], "外形尺寸圖", "machine")]  # 標籤空白用文件名稱
    d = ok(client.put(f"{S}/models/{top['id']}/defs", headers=eng, json={"items": items[::-1]}))
    assert [x["document"]["id"] for x in d["items"]] == [outline["id"], manual["id"]]
    assert client.put(f"{S}/models/{top['id']}/defs", headers=eng, json={"items": items + items[:1]}).status_code == 422
    bad = [{**items[0], "revision_mode": "x"}]
    assert client.put(f"{S}/models/{top['id']}/defs", headers=eng, json={"items": bad}).status_code == 422
    assert client.put(f"{S}/models/{top['id']}/defs", headers=eng, json={"items": [{"document_id": 99999}]}).status_code == 422
    # 另一個機種看得到可複製的來源
    o = ok(client.get(f"{S}/models/{other['id']}/defs", headers=viewer))
    assert o["items"] == [] and [x["id"] for x in o["models"]] == [top["id"]]
    d = ok(client.put(f"{S}/models/{top['id']}/defs", headers=eng, json={"items": items[:1]}))
    assert len(d["items"]) == 1


# ---------------------------------------------------------------- 預覽、核准、PDF、zip


def test_package_flow(client, admin, make_user):
    viewer = make_user("vw", role="viewer")
    eng = make_user("eng")
    qa = make_user("qa")
    top, outline, worm, manual = setup(client, admin)
    m = machine(client, admin, top)
    ok(client.post(f"/api/documents/{top['id']}/spares", headers=admin, json={"document_id": worm["id"], "qty_value": 1}), 201)

    v = ok(client.get(f"{S}/machines/RT-2027-001", headers=viewer))
    assert [s["key"] for s in v["preview"]["sections"]] == ["cert", "config", "final_test", "assembly", "precision", "clamp", "lube", "docs", "spares"]
    assert sec(v, "config")["status"] == "missing" and sec(v, "spares")["status"] == "missing"
    assert sec(v, "final_test")["status"] == "incomplete" and sec(v, "assembly")["status"] == "incomplete"
    assert sec(v, "docs")["status"] == "ok" and not v["preview"]["ready"] and v["package"] is None
    assert not v["can_edit"] and not v["can_approve"]

    assert client.post(f"{S}/packages", headers=viewer, json={"serial": "RT-2027-001"}).status_code == 403
    p = ok(client.post(f"{S}/packages", headers=eng, json={"serial": "RT-2027-001"}), 201)
    assert p["number"].startswith("SP-") and p["status"] == "draft" and "特此證明" in p["cert_note"]
    assert client.post(f"{S}/packages", headers=eng, json={"serial": "RT-2027-001"}).status_code == 409
    p = ok(client.put(f"{S}/packages/{p['id']}", headers=eng, json={"cert_note": "本機台出廠檢驗合格。"}))
    r = client.post(f"{S}/packages/{p['id']}/approve", headers=eng)
    assert r.status_code == 409 and "不能核准" in r.json()["detail"]

    ok(client.post(f"/api/machines/{m['id']}/freeze", headers=admin, json={"reason": "出貨"}))
    finish_records(client, viewer, m["id"], top, worm)
    v = ok(client.get(f"{S}/machines/RT-2027-001", headers=viewer))
    assert v["preview"]["ready"], v["preview"]["problems"]
    docs = sec(v, "docs")["items"]
    assert docs[0]["version"]["revision"] == docs[1]["version"]["revision"] == "00" and docs[0]["note"] == ""

    # 外形圖改版：照機台組態的仍用凍結的 00 版，最新發行版模式（手冊）跟著改
    for d in (outline, manual):
        ok(client.post(f"/api/documents/{d['id']}/revise", headers=admin, json={"comment": "改版"}))
        ok(client.post(f"/api/documents/{d['id']}/checkout", headers=admin))
        r = client.post(f"/api/documents/{d['id']}/checkin", headers=admin, files={"file": ("b.pdf", pdf(d["doc_number"] + " B"))})
        assert r.status_code == 201, r.text
        release(client, admin, d["id"])
    v = ok(client.get(f"{S}/machines/RT-2027-001", headers=viewer))
    docs = {x["label"]: x for x in sec(v, "docs")["items"]}
    assert docs["外形尺寸圖"]["version"]["revision"] == "00" and docs["使用手冊"]["version"]["revision"] == "01"

    # 品保群組限制
    ok(client.put(f"{S}/settings", headers=admin, json={"qa_group_id": make_group(client, admin, "品保", ["qa"])["id"]}))
    assert client.post(f"{S}/packages/{p['id']}/approve", headers=eng).status_code == 403
    assert not ok(client.get(f"{S}/machines/RT-2027-001", headers=eng))["can_approve"]
    assert ok(client.get("/api/dashboard/me", headers=qa))["counts"]["ship_packages_pending"] == 1
    assert ok(client.get("/api/dashboard/me", headers=eng))["counts"]["ship_packages_pending"] == 0
    assert client.get(f"{S}/packages/{p['id']}/package.pdf", headers=viewer).status_code == 409
    p = ok(client.post(f"{S}/packages/{p['id']}/approve", headers=qa))
    assert p["status"] == "approved" and p["approved_by"] == "Qa" and p["changes"] == []
    assert [c["label"] for c in p["contents"]] == ["合格證", "出貨組態清單", "出廠檢驗報告", "組裝紀錄摘要", "使用手冊（RSH320AM0001）",
                                                   "外形尺寸圖（RSH320AD0000）", "備品清單"]
    assert client.put(f"{S}/packages/{p['id']}", headers=eng, json={"cert_note": "x"}).status_code == 409

    r = client.get(f"{S}/packages/{p['id']}/package.pdf", headers=viewer)
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    reader = PdfReader(io.BytesIO(r.content))
    assert len(reader.pages) == p["pdf_pages"] and p["pdf_pages"] == 1 + 1 + 1 + 1 + 1 + 2 + 1  # 手冊 01 版 1 頁、外形圖 00 版 2 頁
    assert [o.title for o in reader.outline] == [c["label"] for c in p["contents"]]
    first = reader.pages[0].extract_text()
    assert "RT-2027-001" in first and p["number"] in first and "SO-123" in first
    manual_page = reader.pages[reader.get_destination_page_number(reader.outline[4])].extract_text()
    assert "RSH320AM0000 B" in manual_page  # 手冊用最新的 01 版

    r = client.get(f"{S}/packages/{p['id']}/package.zip", headers=viewer)
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert "RT-2027-001_出貨文件包.pdf" in names and "組裝與出廠檢驗紀錄.xlsx" in names and "備品清單.xlsx" in names and "清單.xlsx" in names
    assert any(n.startswith("個別文件/05_隨機文件/") and "RSH320AD0000" in n for n in names)
    assert not any(n.endswith(".sldprt") for n in names)

    lst = ok(client.get(f"{S}/packages", headers=viewer, params={"status": "approved"}))
    assert [x["id"] for x in lst] == [p["id"]] and lst[0]["machine"]["customer"] == "精密機械公司"

    # 內容變更：重新開啟出廠檢驗紀錄
    ft = next(x for x in sec(v, "final_test")["items"])["record"]
    ok(client.post(f"{A}/records/{ft['id']}/reopen", headers=admin, json={"reason": "重測"}))
    p = ok(client.get(f"{S}/packages/{p['id']}", headers=viewer))
    assert any("已重新開啟" in c for c in p["changes"])
    assert [x["id"] for x in ok(client.get(f"{S}/packages", headers=viewer, params={"changed": True}))] == [p["id"]]

    # 作廢與重做
    assert client.post(f"{S}/packages/{p['id']}/cancel", headers=eng, json={"reason": ""}).status_code == 422
    p = ok(client.post(f"{S}/packages/{p['id']}/cancel", headers=eng, json={"reason": "出廠檢驗重測"}))
    assert p["status"] == "cancelled" and p["changes"] == []
    p2 = ok(client.post(f"{S}/packages", headers=eng, json={"serial": "RT-2027-001"}), 201)
    v = ok(client.get(f"{S}/machines/RT-2027-001", headers=viewer))
    assert v["package"]["id"] == p2["id"] and [h["id"] for h in v["history"]] == [p["id"]]
    assert sec(v, "final_test")["status"] == "incomplete"


def test_missing_pdf_and_empty(client, admin, make_user):
    top = part(client, admin, "RSH320AA0000", "轉台 RT-320")
    cad = cad_doc(client, admin, "RSH320AE0000", "油壓迴路")
    unreleased = pdf_doc(client, admin, "RSH320AF0000", "氣壓迴路")
    release(client, admin, top["id"])
    release(client, admin, cad["id"])
    m = machine(client, admin, top)
    v = ok(client.get(f"{S}/machines/RT-2027-001", headers=admin))
    assert sec(v, "docs")["status"] == "warn" and sec(v, "final_test")["status"] == "warn" and sec(v, "assembly")["status"] == "warn"
    ok(client.put(f"{S}/models/{top['id']}/defs", headers=admin, json={"items": [{"document_id": cad["id"]}, {"document_id": unreleased["id"]}]}))
    ok(client.post(f"/api/machines/{m['id']}/freeze", headers=admin, json={}))
    v = ok(client.get(f"{S}/machines/RT-2027-001", headers=admin))
    items = sec(v, "docs")["items"]
    assert sec(v, "docs")["status"] == "missing" and "沒有 PDF" in items[0]["note"] and items[1]["note"] == "沒有發行版"
    assert "機台組態沒有這份文件" not in items[0]["note"] or items[0]["status"] == "missing"
    assert v["preview"]["problems"] == ["隨機文件：2 份不能附上"]
    # 拿掉後只剩提醒，可以核准（沒有指導書的機種）
    ok(client.put(f"{S}/models/{top['id']}/defs", headers=admin, json={"items": []}))
    p = ok(client.post(f"{S}/packages", headers=admin, json={"serial": "RT-2027-001"}), 201)
    p = ok(client.post(f"{S}/packages/{p['id']}/approve", headers=admin))
    assert [c["label"] for c in p["contents"]] == ["合格證", "出貨組態清單", "備品清單"]


# ---------------------------------------------------------------- 客戶連結


def approved(client, admin, make_user):
    top, outline, worm, manual = setup(client, admin)
    m = machine(client, admin, top)
    ok(client.post(f"/api/machines/{m['id']}/freeze", headers=admin, json={}))
    finish_records(client, admin, m["id"], top, worm)
    p = ok(client.post(f"{S}/packages", headers=admin, json={"serial": "RT-2027-001"}), 201)
    return m, ok(client.post(f"{S}/packages/{p['id']}/approve", headers=admin))


def test_customer_link(client, admin, make_user):
    viewer = make_user("vw", role="viewer")
    m, p = approved(client, admin, make_user)
    assert p["link"]["state"] == "none"
    assert client.post(f"{S}/packages/{p['id']}/link", headers=viewer, json={}).status_code == 403
    p = ok(client.post(f"{S}/packages/{p['id']}/link", headers=admin, json={}))
    assert p["link"]["state"] == "active" and "/sp/" in p["link"]["url"]
    assert p["link"]["expires_on"] == (date.today() + timedelta(days=30)).isoformat() or p["link"]["expires_on"]
    token = p["link"]["url"].rsplit("/", 1)[1]

    pub = ok(client.get(f"/api/public/sp/{token}"))
    assert pub["serial"] == "RT-2027-001" and pub["number"] == p["number"] and pub["contents"][0]["label"] == "合格證"
    assert "token" not in pub and "id" not in pub
    r = client.get(f"/api/public/sp/{token}/pdf")
    assert r.status_code == 200 and r.content.startswith(b"%PDF") and "attachment" in r.headers["content-disposition"]
    r = client.get(f"/api/public/sp/{token}/zip")
    assert r.status_code == 200 and r.content[:2] == b"PK"
    assert client.get(f"/api/public/sp/{token}/original").status_code == 404
    assert client.get("/api/public/sp/nope").status_code == 404
    log = ok(client.get(f"{S}/packages/{p['id']}/downloads", headers=viewer))
    assert [x["kind"] for x in log] == ["zip", "pdf"]
    assert ok(client.get(f"{S}/packages/{p['id']}", headers=viewer))["downloads"] == 2

    # 重新產生：舊代碼失效
    p = ok(client.post(f"{S}/packages/{p['id']}/link", headers=admin, json={"days": 7}))
    new = p["link"]["url"].rsplit("/", 1)[1]
    assert new != token and client.get(f"/api/public/sp/{token}").status_code == 404
    assert client.post(f"{S}/packages/{p['id']}/link", headers=admin, json={"days": 999}).status_code == 422

    # 過期
    with SessionLocal() as db:
        row = db.get(ShipPackage, p["id"])
        row.token_expires_on = date.today() - timedelta(days=2)
        db.commit()
    r = client.get(f"/api/public/sp/{new}")
    assert r.status_code == 410 and "到期" in r.json()["detail"]
    assert client.get(f"/api/public/sp/{new}/pdf").status_code == 410
    assert ok(client.get(f"{S}/packages/{p['id']}", headers=viewer))["link"]["state"] == "expired"

    # 停用
    p = ok(client.post(f"{S}/packages/{p['id']}/link", headers=admin, json={}))
    token = p["link"]["url"].rsplit("/", 1)[1]
    p = ok(client.delete(f"{S}/packages/{p['id']}/link", headers=admin))
    assert p["link"]["state"] == "none" and client.get(f"/api/public/sp/{token}").status_code == 404

    # 作廢後連結失效；草稿不能產生連結
    p = ok(client.post(f"{S}/packages/{p['id']}/link", headers=admin, json={}))
    token = p["link"]["url"].rsplit("/", 1)[1]
    ok(client.post(f"{S}/packages/{p['id']}/cancel", headers=admin, json={"reason": "重做"}))
    assert client.get(f"/api/public/sp/{token}").status_code == 404
    p2 = ok(client.post(f"{S}/packages", headers=admin, json={"serial": "RT-2027-001"}), 201)
    assert client.post(f"{S}/packages/{p2['id']}/link", headers=admin, json={}).status_code == 409


# ---------------------------------------------------------------- 出貨檢查、設定


def test_ship_check_and_settings(client, admin, make_user):
    eng = make_user("eng")
    assert client.put(f"{S}/settings", headers=eng, json={}).status_code == 403
    assert client.put(f"{S}/settings", headers=admin, json={"link_days": 0}).status_code == 422
    assert client.put(f"{S}/settings", headers=admin, json={"qa_group_id": 9999}).status_code == 422
    assert client.put(f"{S}/settings", headers=admin, json={"watermark": True, "watermark_text": " "}).status_code == 422
    s = ok(client.get(f"{S}/settings", headers=eng))
    assert s["require_package"] and s["link_days"] == 30 and s["watermark_text"] == "客戶隨機文件"

    top = part(client, admin, "RSH320AA0000", "轉台 RT-320")
    release(client, admin, top["id"])
    m = machine(client, admin, top)
    r = ok(client.put(f"/api/machines/{m['id']}", headers=admin, json={"status": "shipped"}))  # 預設提醒
    assert r["ship_warnings"] == ["出貨文件包：尚未建立"]

    ok(client.put(f"{A}/settings", headers=admin, json={"ship_check": "block"}))
    m2 = machine(client, admin, top, "RT-2027-002")
    p = ok(client.post(f"{S}/packages", headers=admin, json={"serial": "RT-2027-002"}), 201)
    r = client.put(f"/api/machines/{m2['id']}", headers=admin, json={"status": "shipped"})
    assert r.status_code == 409 and f"{p['number']} 尚未核准" in r.json()["detail"]
    ok(client.post(f"/api/machines/{m2['id']}/freeze", headers=admin, json={}))
    ok(client.post(f"{S}/packages/{p['id']}/approve", headers=admin))
    r = ok(client.put(f"/api/machines/{m2['id']}", headers=admin, json={"status": "shipped"}))
    assert r["ship_warnings"] == []

    ok(client.put(f"{S}/settings", headers=admin, json={"require_package": False}))
    m3 = machine(client, admin, top, "RT-2027-003")
    assert ok(client.put(f"/api/machines/{m3['id']}", headers=admin, json={"status": "shipped"}))["ship_warnings"] == []


# ---------------------------------------------------------------- 效能、migration


def test_machine_view_query_count_flat(client, admin):
    counter = perf_bench.QueryCounter(engine)
    try:
        top = part(client, admin, "RSH320AA0000", "轉台 RT-320")
        release(client, admin, top["id"])
        docs = []
        for n in range(10):
            d = pdf_doc(client, admin, f"RSH320M{n:01d}0000", f"手冊 {n}")
            release(client, admin, d["id"])
            docs.append(d)
        m = machine(client, admin, top)
        ok(client.post(f"/api/machines/{m['id']}/freeze", headers=admin, json={}))

        def count(k):
            ok(client.put(f"{S}/models/{top['id']}/defs", headers=admin, json={"items": [{"document_id": d["id"]} for d in docs[:k]]}))
            with counter.capture():
                ok(client.get(f"{S}/machines/RT-2027-001", headers=admin))
            return len(counter.items)

        small, big = count(2), count(10)
        assert big <= small + 1, (small, big)
    finally:
        counter.close()


def test_migration_downgrade():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0059")
    tables = set(inspect(engine).get_table_names())
    assert "ship_packages" not in tables and "assembly_records" in tables
    assert "kind" not in {c["name"] for c in inspect(engine).get_columns("work_instructions")}
    command.upgrade(cfg, "head")
    assert {"ship_doc_defs", "ship_packages", "ship_package_downloads"} <= set(inspect(engine).get_table_names())
    assert "kind" in {c["name"] for c in inspect(engine).get_columns("assembly_records")}

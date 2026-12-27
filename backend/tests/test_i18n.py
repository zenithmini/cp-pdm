"""P84：多語對照詞庫、品名翻譯、外語出貨文件包、BOM／備品多語匯出。"""

# ruff: noqa: E501

import io
import zipfile

from openpyxl import Workbook, load_workbook
from pypdf import PdfReader

from app.services.ai.policy import CLASSES as ALL_DATA
from app.services.ai import providers
from app.services.ai.providers import AiResult
from tests.bom_helpers import purchased
from tests.test_ship_docs import S, finish_records, machine, ok, sec, setup

G = "/api/glossary"
TR = "/api/translations"

EN = {"轉台 RT-320": "Rotary Table RT-320", "蝸桿組": "Worm Assembly", "外形尺寸圖": "Outline Drawing", "使用手冊": "Operation Manual",
      "深溝滾珠軸承": "Deep Groove Ball Bearing", "蝸輪": "Worm Wheel"}


class TranslateProvider(providers.Provider):
    """假的 AI：依對照表回傳譯文，記下收到的提示。"""

    model = "fake-tr"

    def __init__(self):
        self.prompts = []

    def complete(self, system, parts, schema=None, cite=False, max_tokens=8000):
        text = parts[0]["text"]
        self.prompts.append(system + "\n" + text)
        rows = [ln for ln in text.split("\n")[1:] if ln]
        return AiResult(data={"items": [{"zh": z, "text": EN.get(z, f"EN {z}")} for z in rows]}, provider="fake", model="fake-tr")


def ai_on(client, admin):
    ok(client.put("/api/ai/settings", headers=admin, json={"provider": "fake"}))
    p = TranslateProvider()
    providers.override("fake", p)
    return p


def xlsx(rows):
    wb = Workbook()
    for r in rows:
        wb.active.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_glossary_crud_import_export(client, admin, make_user):
    viewer = make_user("vw", role="viewer")
    eng = make_user("eng")
    assert client.post(G, headers=viewer, json={"zh": "蝸輪"}).status_code == 403
    assert client.post(G, headers=eng, json={"zh": " "}).status_code == 422
    t = ok(client.post(G, headers=eng, json={"zh": "蝸輪", "en": "Worm Wheel", "category": "part"}))
    assert t["en_status"] == "confirmed" and t["cn_status"] == "" and t["category_label"] == "零件名稱"
    assert client.post(G, headers=eng, json={"zh": "蝸輪"}).status_code == 409
    assert client.post(G, headers=eng, json={"zh": "X", "category": "bad"}).status_code == 422
    t2 = ok(client.post(G, headers=eng, json={"zh": "滾齒凸輪", "en": "Roller Gear Cam", "en_status": "suggested"}))
    assert t2["en_status"] == "suggested"
    assert ok(client.post(f"{G}/confirm", headers=eng, json={"lang": "en", "ids": [t2["id"]]}))["confirmed"] == 1
    t2 = ok(client.put(f"{G}/{t2['id']}", headers=eng, json={"zh_cn": "滚子齿轮凸轮"}))
    assert t2["cn_status"] == "confirmed" and t2["en_status"] == "confirmed"
    assert client.put(f"{G}/{t2['id']}", headers=eng, json={"zh": "蝸輪"}).status_code == 409
    lst = ok(client.get(G, headers=viewer, params={"q": "worm"}))
    assert [x["zh"] for x in lst["items"]] == ["蝸輪"]
    assert [x["zh"] for x in ok(client.get(G, headers=viewer, params={"status": "todo", "lang": "zh-CN"}))["items"]] == ["蝸輪"]

    r = client.get(f"{G}/export.xlsx", headers=viewer)
    ws = load_workbook(io.BytesIO(r.content)).active
    assert [c.value for c in ws[1]][:4] == ["中文", "英文", "英文狀態", "簡體"]
    data = xlsx([["中文", "英文", "英文狀態", "簡體", "類別"], ["蝸輪", "Worm Gear", "", "蜗轮", "零件名稱"], ["軸承座", "Bearing Housing", "AI 建議", "", "零件名稱"], ["", "x"]])
    assert client.post(f"{G}/import", headers=viewer, files={"file": ("g.xlsx", data)}).status_code == 403
    out = ok(client.post(f"{G}/import", headers=eng, files={"file": ("g.xlsx", data)}))
    assert out == {"created": 1, "updated": 1}
    by = {x["zh"]: x for x in ok(client.get(G, headers=viewer))["items"]}
    assert by["蝸輪"]["en"] == "Worm Gear" and by["蝸輪"]["cn_status"] == "confirmed"
    assert by["軸承座"]["en_status"] == "suggested" and by["軸承座"]["cn_status"] == ""
    assert client.post(f"{G}/import", headers=eng, files={"file": ("g.xlsx", b"nope")}).status_code == 422
    ok(client.delete(f"{G}/{by['軸承座']['id']}", headers=eng))
    assert client.delete(f"{G}/{by['軸承座']['id']}", headers=eng).status_code == 404


def test_resolution_order_and_object(client, admin, make_user):
    viewer = make_user("vw", role="viewer")
    eng = make_user("eng")
    top, outline, worm, manual = setup(client, admin)
    brg = purchased(client, admin, "BRG-6204ZZ", "深溝滾珠軸承")
    # 簡中：沒有譯名時自動轉簡體（台灣用語轉大陸用語）
    o = ok(client.get(f"{TR}/part/{brg['id']}", headers=viewer))
    assert o["langs"]["zh-CN"]["state"] == "auto" and o["langs"]["zh-CN"]["effective"] == "深沟滚珠轴承"
    assert o["langs"]["en"]["state"] == "missing" and o["langs"]["en"]["effective"] == ""
    # 詞庫已確認 → 用詞庫
    ok(client.post(G, headers=eng, json={"zh": "深溝滾珠軸承", "en": "Ball Bearing"}))
    assert ok(client.get(f"{TR}/part/{brg['id']}", headers=viewer))["langs"]["en"]["state"] == "glossary"
    # 物件自己的 AI 建議不蓋過詞庫；確認後才優先
    assert client.put(f"{TR}/part/{brg['id']}", headers=viewer, json={"en": {"text": "x"}}).status_code == 403
    o = ok(client.put(f"{TR}/part/{brg['id']}", headers=eng, json={"en": {"text": "Deep Groove Ball Bearing", "status": "suggested"}}))
    assert o["langs"]["en"]["state"] == "glossary" and o["langs"]["en"]["text"] == "Deep Groove Ball Bearing"
    o = ok(client.put(f"{TR}/part/{brg['id']}", headers=eng, json={"en": {"text": "Deep Groove Ball Bearing", "status": "confirmed"}}))
    assert o["langs"]["en"]["state"] == "confirmed" and o["langs"]["en"]["effective"] == "Deep Groove Ball Bearing"
    # 文件的譯名存在同號料號上（3D、2D 共用）
    d = ok(client.get(f"{TR}/document/{worm['id']}", headers=viewer))
    assert d["kind"] == "item" and d["shared"] and d["zh"] == "蝸桿組"
    ok(client.put(f"{TR}/document/{worm['id']}", headers=eng, json={"en": {"text": "Worm Assembly"}}))
    assert ok(client.get(f"{TR}/item/{d['id']}", headers=viewer))["langs"]["en"]["state"] == "confirmed"
    # 清空就刪除
    o = ok(client.put(f"{TR}/part/{brg['id']}", headers=eng, json={"en": {"text": ""}}))
    assert o["langs"]["en"]["state"] == "glossary"
    assert client.get(f"{TR}/bad/1", headers=viewer).status_code == 422
    assert client.get(f"{TR}/part/99999", headers=viewer).status_code == 404


def test_workbench_scopes_ai_confirm(client, admin, make_user):
    viewer = make_user("vw", role="viewer")
    eng = make_user("eng")
    top, outline, worm, manual = setup(client, admin)
    m = machine(client, admin, top)
    ok(client.post(f"/api/machines/{m['id']}/freeze", headers=admin, json={}))

    wb = ok(client.get(TR, headers=viewer, params={"lang": "en", "scope": f"model:{top['id']}"}))
    assert {r["zh"] for r in wb["rows"]} == {"轉台 RT-320", "外形尺寸圖", "蝸桿組"} and wb["counts"]["missing"] == 3
    wb = ok(client.get(TR, headers=viewer, params={"lang": "en", "scope": "machine:RT-2027-001"}))
    assert {r["zh"] for r in wb["rows"]} == {"轉台 RT-320", "外形尺寸圖", "蝸桿組"}
    assert client.get(TR, headers=viewer, params={"lang": "fr"}).status_code == 422
    assert client.get(TR, headers=viewer, params={"lang": "en", "scope": "machine:NOPE"}).status_code == 404
    assert client.get(TR, headers=viewer, params={"lang": "en", "scope": "x"}).status_code == 422
    allw = ok(client.get(TR, headers=viewer, params={"lang": "en", "q": "手冊"}))
    assert [r["zh"] for r in allw["rows"]] == ["使用手冊"]
    cn = ok(client.get(TR, headers=viewer, params={"lang": "zh-CN", "scope": f"model:{top['id']}"}))
    assert cn["counts"]["auto"] == 3 and next(r for r in cn["rows"] if r["zh"] == "外形尺寸圖")["effective"] == "外形尺寸图"

    # AI 建議：存成 suggested，不直接用；提示含已確認的術語
    ok(client.post(G, headers=eng, json={"zh": "蝸桿", "en": "Worm"}))
    fake = ai_on(client, admin)
    try:
        rows = [{"kind": r["kind"], "id": r["id"]} for r in wb["rows"]]
        assert client.post(f"{TR}/suggest", headers=viewer, json={"lang": "en", "items": rows}).status_code == 403
        assert client.post(f"{TR}/suggest", headers=eng, json={"lang": "en", "items": []}).status_code == 422
        assert client.post(f"{TR}/suggest", headers=eng, json={"lang": "en", "items": rows * 20}).status_code == 422
        out = ok(client.post(f"{TR}/suggest", headers=eng, json={"lang": "en", "items": rows}))
        assert out["saved"] == 3 and "蝸桿 = Worm" in fake.prompts[-1] and "滾齒凸輪轉台" in fake.prompts[-1]
        wb = ok(client.get(TR, headers=viewer, params={"lang": "en", "scope": "machine:RT-2027-001", "status": "todo"}))
        assert wb["counts"]["suggested"] == 3 and {r["text"] for r in wb["rows"]} == {"Rotary Table RT-320", "Outline Drawing", "Worm Assembly"}
        # 預覽擋核准（suggested 不算）
        ok(client.put(f"/api/machines/{m['id']}", headers=admin, json={"doc_lang": "en"}))
        tsec = sec(ok(client.get(f"{S}/machines/RT-2027-001", headers=viewer)), "translation")
        assert tsec["status"] == "missing" and tsec["suggested"] == 3 and "scope=machine:RT-2027-001" in tsec["link"]
        # 批次修改一筆、確認全部
        one = next(r for r in wb["rows"] if r["zh"] == "外形尺寸圖")
        ok(client.put(TR, headers=eng, json={"lang": "en", "items": [{"kind": one["kind"], "id": one["id"], "text": "Outline Dimensions"}]}))
        n = ok(client.post(f"{TR}/confirm", headers=eng, json={"lang": "en", "items": rows}))["confirmed"]
        assert n == 2
        wb = ok(client.get(TR, headers=viewer, params={"lang": "en", "scope": "machine:RT-2027-001"}))
        assert wb["counts"]["confirmed"] == 3 and {r["effective"] for r in wb["rows"]} >= {"Outline Dimensions"}
        assert sec(ok(client.get(f"{S}/machines/RT-2027-001", headers=viewer)), "translation")["status"] == "ok"
        # 詞庫的 AI 建議
        t = ok(client.post(G, headers=eng, json={"zh": "蝸輪"}))
        out = ok(client.post(f"{G}/suggest", headers=eng, json={"lang": "en", "ids": [t["id"]]}))
        assert out["saved"] == 1
        t = next(x for x in ok(client.get(G, headers=viewer))["items"] if x["zh"] == "蝸輪")
        assert t["en"] == "Worm Wheel" and t["en_status"] == "suggested"
        # 手動模式回傳提示
        ok(client.put("/api/ai/settings", headers=admin, json={"provider": "manual", "cloud_data": list(ALL_DATA)}))
        out = ok(client.post(f"{G}/suggest", headers=eng, json={"lang": "zh-CN", "ids": [t["id"]]}))
        assert out["saved"] == 0 and out["manual"]["task"] == "translate" and "蝸輪" in out["manual"]["prompt"]
    finally:
        providers.override("fake", None)

    # Excel 匯出、匯入（外部翻譯）
    r = client.get(f"{TR}/export.xlsx", headers=viewer, params={"lang": "zh-CN", "scope": "machine:RT-2027-001"})
    ws = load_workbook(io.BytesIO(r.content)).active
    head = [c.value for c in ws[1]]
    assert head == ["類型", "ID", "圖號／料號", "中文", "譯名", "狀態"] and ws.max_row == 4
    rows = [list(c.value for c in row) for row in ws.iter_rows()]
    rows[1][4], rows[1][5] = "人工简体", "已確認"
    rows[2][4], rows[2][5] = "建议简体", ""
    out = ok(client.post(f"{TR}/import", headers=eng, params={"lang": "zh-CN"}, files={"file": ("t.xlsx", xlsx(rows))}))
    assert out["saved"] == 3
    cn = {r["text"]: r["state"] for r in ok(client.get(TR, headers=viewer, params={"lang": "zh-CN", "scope": "machine:RT-2027-001"}))["rows"]}
    assert cn["人工简体"] == "confirmed" and cn["建议简体"] == "suggested"


def test_english_package_and_exports(client, admin, make_user):
    viewer = make_user("vw", role="viewer")
    eng = make_user("eng")
    top, outline, worm, manual = setup(client, admin)
    brg = purchased(client, admin, "BRG-6204ZZ", "深溝滾珠軸承")
    from tests.bom_helpers import release
    from tests.test_ship_docs import pdf_doc

    en_manual = pdf_doc(client, admin, "RSH320AN0000", "英文使用手冊")
    release(client, admin, en_manual["id"])
    defs = ok(client.put(f"{S}/models/{top['id']}/defs", headers=admin, json={"items": [
        {"document_id": manual["id"], "label": "使用手冊", "revision_mode": "latest", "lang": "zh-TW"},
        {"document_id": en_manual["id"], "label": "Operation Manual", "revision_mode": "latest", "lang": "en"},
        {"document_id": outline["id"], "label": "外形尺寸圖", "revision_mode": "machine"},
    ]}))
    assert [d["lang"] for d in defs["items"]] == ["zh-TW", "en", ""]
    assert client.put(f"{S}/models/{top['id']}/defs", headers=admin, json={"items": [{"document_id": manual["id"], "lang": "fr"}]}).status_code == 422
    ok(client.post(f"/api/documents/{top['id']}/spares", headers=admin, json={"document_id": worm["id"], "qty_value": 1}), 201)

    m = machine(client, admin, top)
    assert client.put(f"/api/machines/{m['id']}", headers=admin, json={"doc_lang": "fr"}).status_code == 422
    mm = ok(client.put(f"/api/machines/{m['id']}", headers=eng, json={"doc_lang": "en", "doc_bilingual": True}))
    assert mm["doc_lang"] == "en" and mm["doc_bilingual"]
    ok(client.post(f"/api/machines/{m['id']}/freeze", headers=admin, json={}))
    finish_records(client, admin, m["id"], top, worm)
    v = ok(client.get(f"{S}/machines/RT-2027-001", headers=viewer))
    assert v["preview"]["lang"] == "en" and v["preview"]["bilingual"]
    assert [x["label"] for x in sec(v, "docs")["items"]] == ["Operation Manual", "外形尺寸圖"]
    t = sec(v, "translation")
    assert t["status"] == "missing" and t["missing"] == 3 and not v["preview"]["ready"]
    p = ok(client.post(f"{S}/packages", headers=eng, json={"serial": "RT-2027-001"}), 201)
    r = client.post(f"{S}/packages/{p['id']}/approve", headers=admin)
    assert r.status_code == 409 and "品名翻譯" in r.json()["detail"]
    # 關掉設定就只是提醒
    cfg = ok(client.get(f"{S}/settings", headers=admin))
    ok(client.put(f"{S}/settings", headers=admin, json={**{k: cfg[k] for k in ("require_package", "link_days", "watermark", "watermark_text", "cert_note")}, "require_translations": False}))
    assert sec(ok(client.get(f"{S}/machines/RT-2027-001", headers=viewer)), "translation")["status"] == "warn"
    ok(client.put(f"{S}/settings", headers=admin, json={**{k: cfg[k] for k in ("require_package", "link_days", "watermark", "watermark_text", "cert_note")}, "require_translations": True}))
    # 補齊譯名（詞庫一筆、物件兩筆）
    ok(client.post(G, headers=eng, json={"zh": "蝸桿組", "en": "Worm Assembly"}))
    ok(client.put(f"{TR}/document/{top['id']}", headers=eng, json={"en": {"text": "Rotary Table RT-320"}}))
    ok(client.put(f"{TR}/document/{outline['id']}", headers=eng, json={"en": {"text": "Outline Drawing"}}))
    ok(client.post(G, headers=eng, json={"zh": "定位精度", "en": "Positioning Accuracy", "category": "phrase"}))
    assert sec(ok(client.get(f"{S}/machines/RT-2027-001", headers=viewer)), "translation")["status"] == "ok"
    p = ok(client.post(f"{S}/packages/{p['id']}/approve", headers=admin))
    assert p["lang"] == "en" and p["bilingual"] and p["changes"] == []
    assert [c["label"] for c in p["contents"]][:3] == ["Certificate／合格證", "As-built Configuration List／出貨組態清單", "Final Inspection Report／出廠檢驗報告"]
    r = client.get(f"{S}/packages/{p['id']}/package.pdf", headers=viewer)
    assert "Shipping%20Documents" in r.headers["content-disposition"] or "Shipping Documents" in r.headers["content-disposition"]
    reader = PdfReader(io.BytesIO(r.content))
    text = "\n".join(pg.extract_text() for pg in reader.pages)
    assert "Certificate of Conformity" in text and "Rotary Table RT-320" in text and "Worm Assembly" in text
    assert "Positioning Accuracy" in text and "EN MANUAL" not in text  # 英文手冊 PDF 內容是 RSH320AN0000
    assert "RSH320AN0000" in text and "RSH320AM0000" not in text  # 中文手冊不附
    names = zipfile.ZipFile(io.BytesIO(client.get(f"{S}/packages/{p['id']}/package.zip", headers=viewer).content)).namelist()
    assert "RT-2027-001_Shipping Documents.pdf" in names and any(n.startswith("Individual Files/01_Certificate") for n in names)
    assert "Spare Parts List.xlsx" in names

    # 改譯名 → 提示內容變動；改語言 → 提示語言變更
    ok(client.put(f"{TR}/document/{outline['id']}", headers=eng, json={"en": {"text": "Outline Dimensions"}}))
    assert "品名譯名已變更" in ok(client.get(f"{S}/packages/{p['id']}", headers=viewer))["changes"]
    ok(client.put(f"/api/machines/{m['id']}", headers=eng, json={"doc_bilingual": False}))
    assert "機台的出貨文件語言已變更" in ok(client.get(f"{S}/packages/{p['id']}", headers=viewer))["changes"]

    # 客戶下載頁帶出語言
    link = ok(client.post(f"{S}/packages/{p['id']}/link", headers=admin, json={}))
    token = link["link"]["url"].rsplit("/", 1)[1]
    pub = ok(client.get(f"/api/public/sp/{token}"))
    assert pub["lang"] == "en" and "Rotary Table RT-320" in pub["model"]

    # BOM 英文匯出：名稱換成譯名，缺的標黃；雙語多一欄
    r = client.get(f"/api/documents/{top['id']}/bom/export", headers=viewer, params={"mode": "multi", "lang": "en"})
    assert r.status_code == 200 and "_en" in r.headers["content-disposition"]
    ws = load_workbook(io.BytesIO(r.content)).active
    assert [c.value for c in ws[3]][:4] == ["Level", "No.", "Drawing / Part No.", "Name"]
    names = {ws.cell(row=i, column=3).value: ws.cell(row=i, column=4) for i in range(4, ws.max_row + 1)}
    assert names["RSH320AB0000"].value == "Worm Assembly"
    r = client.get(f"/api/documents/{top['id']}/bom/export", headers=viewer, params={"lang": "en", "bilingual": True})
    ws = load_workbook(io.BytesIO(r.content)).active
    assert ws.cell(row=3, column=5).value == "Name (English)"
    row = {ws.cell(row=i, column=3).value: i for i in range(4, ws.max_row + 1)}
    assert ws.cell(row=row["RSH320AB0000"], column=4).value == "蝸桿組" and ws.cell(row=row["RSH320AB0000"], column=5).value == "Worm Assembly"
    assert client.get(f"/api/documents/{top['id']}/bom/export", headers=viewer, params={"lang": "fr"}).status_code == 422

    # 備品清單、報價單
    r = client.get(f"/api/machines/{m['id']}/spares.xlsx", headers=viewer, params={"lang": "zh-CN"})
    ws = load_workbook(io.BytesIO(r.content)).active
    assert ws.title == "备品清单" and ws.cell(row=2, column=3).value == "蜗杆组"
    q = ok(client.post("/api/spare-quotes", headers=eng, json={"machine_ids": [m["id"]]}), 201)
    r = client.get(f"/api/spare-quotes/{q['id']}/export.xlsx", headers=viewer)  # 跟隨機台：英文（已關雙語）
    ws = load_workbook(io.BytesIO(r.content)).active
    assert ws.title == "Quotation Lines" and ws.cell(row=2, column=3).value == "Worm Assembly" and ws.cell(row=1, column=8).value.startswith("Unit Price")
    r = client.get(f"/api/spare-quotes/{q['id']}/export.xlsx", headers=viewer, params={"lang": "zh-TW"})
    assert load_workbook(io.BytesIO(r.content)).active.cell(row=2, column=3).value == "蝸桿組"
    _ = brg


def test_chinese_machine_unchanged(client, admin):
    top, outline, worm, manual = setup(client, admin)
    m = machine(client, admin, top)
    assert m["doc_lang"] == "zh-TW" and not m["doc_bilingual"]
    v = ok(client.get(f"{S}/machines/RT-2027-001", headers=admin))
    assert "translation" not in [s["key"] for s in v["preview"]["sections"]] and v["preview"]["lang"] == "zh-TW"


def test_ai_feature_listed(client, admin):
    st = ok(client.get("/api/ai/settings", headers=admin))
    assert "translate" in str(st)

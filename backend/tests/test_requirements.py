"""P42：設計規格書與需求追溯。"""

import io

from openpyxl import Workbook, load_workbook

from tests.p3_helpers import upload


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json()


def notes(client, headers):
    n = ok(client.get("/api/notifications", headers=headers))
    return n["items"] if isinstance(n, dict) else n


def project(client, admin, code="PRJ-01", name="輸送機"):
    return ok(client.post("/api/projects", headers=admin, json={"code": code, "name": name}), 201)


def new(client, headers, pid, **kw):
    body = {"project_id": pid, "code": "3.2.1", "title": "軸承壽命", "category": "壽命", "priority": "must",
            "criterion": ">=", "target": 20000, "unit": "h", "source": "客戶規格書 第 3 章", **kw}
    return ok(client.post("/api/requirements", headers=headers, json=body), 201)


def me(client, headers):
    return ok(client.get("/api/auth/me", headers=headers))


def calc_doc(client, headers, admin, results, number="CAL-0001", release=True):
    d = upload(client, headers, number, "軸承壽命計算書", "calculation")
    ok(client.put(f"/api/documents/{d['id']}/calc-sheet", headers=headers, json={"kind": "bearing", "results": results}))
    if release:
        ok(client.post(f"/api/documents/{d['id']}/release", headers=admin))
    return d


def set_row(model, rid, **kw):
    from app.db import SessionLocal

    with SessionLocal() as db:
        x = db.get(model, rid)
        for k, v in kw.items():
            setattr(x, k, v)
        db.commit()


L10_OK = [{"name": "L10 壽命", "value": 26500, "unit": "h", "criterion": ">=", "limit": 20000},
          {"name": "安全係數", "value": 2.1, "criterion": ">=", "limit": 1.5}]


def test_create_validate_and_permissions(client, admin, make_user):
    eng = make_user("eng")
    other = make_user("other")
    viewer = make_user("view", role="viewer")
    p = project(client, admin)
    base = {"project_id": p["id"], "title": "最大負載"}
    assert client.post("/api/requirements", headers=viewer, json=base).status_code == 403
    assert client.post("/api/requirements", headers=eng, json={**base, "project_id": 999}).status_code == 422
    assert client.post("/api/requirements", headers=eng, json={**base, "criterion": ">="}).status_code == 422
    assert client.post("/api/requirements", headers=eng, json={**base, "criterion": "range", "lower": 5, "upper": 1}).status_code == 422
    assert client.post("/api/requirements", headers=eng, json={**base, "criterion": "range", "lower": 5}).status_code == 422
    assert client.post("/api/requirements", headers=eng, json={**base, "category": "外觀"}).status_code == 422
    assert client.post("/api/requirements", headers=eng, json={**base, "priority": "high"}).status_code == 422
    assert client.post("/api/requirements", headers=eng, json={**base, "target": "abc", "criterion": "<="}).status_code == 422

    r = new(client, eng, p["id"])
    assert r["number"] == f"REQ-{r['id']:05d}" and r["status"] == "draft" and r["revision"] == 1
    assert r["target_text"] == "≥ 20,000 h" and r["verify"] == "unverified" and r["can_edit"] and r["can_delete"]
    rng = new(client, eng, p["id"], code="4.1", title="整機高度", category="尺寸介面", criterion="range", lower=1700, upper="1,800",
              unit="mm", target=99)
    assert rng["target_text"] == "1700 ～ 1800 mm" and rng["target"] is None
    txt = new(client, eng, p["id"], code="5.1", title="符合 CE 機械指令", category="安全法規", criterion="text", target=1)
    assert txt["target_text"] == "" and txt["target"] is None

    # 只有建立人、負責人、管理員可以改
    assert client.put(f"/api/requirements/{r['id']}", headers=other, json={"title": "x"}).status_code == 403
    assert ok(client.get(f"/api/requirements/{r['id']}", headers=viewer))["can_edit"] is False
    # 核定要有負責人
    assert client.post(f"/api/requirements/{r['id']}/approve", headers=eng).status_code == 422
    other_id = me(client, other)["id"]
    ok(client.put(f"/api/requirements/{r['id']}", headers=eng, json={"owner_id": other_id}))
    # 負責人可以改
    x = ok(client.put(f"/api/requirements/{r['id']}", headers=other, json={"description": "6204ZZ 在 1500 rpm"}))
    assert x["result"]["revised"] is False and x["revision"] == 1
    x = ok(client.post(f"/api/requirements/{r['id']}/approve", headers=other))
    assert x["status"] == "active" and x["approved_by"]["display_name"] == "Other" and x["can_delete"] is False
    assert client.post(f"/api/requirements/{r['id']}/approve", headers=other).status_code == 409

    # 取消、重新開啟、刪除
    assert client.post(f"/api/requirements/{r['id']}/cancel", headers=eng, json={"reason": ""}).status_code == 422
    x = ok(client.post(f"/api/requirements/{r['id']}/cancel", headers=eng, json={"reason": "客戶取消此項"}))
    assert x["status"] == "cancelled" and x["can_reopen"] and x["cancel_reason"] == "客戶取消此項"
    assert client.put(f"/api/requirements/{r['id']}", headers=eng, json={"title": "x"}).status_code == 409
    x = ok(client.post(f"/api/requirements/{r['id']}/reopen", headers=eng))
    assert x["status"] == "draft" and x["approved_by"] is None
    assert client.delete(f"/api/requirements/{txt['id']}", headers=other).status_code == 403
    assert client.delete(f"/api/requirements/{txt['id']}", headers=eng).status_code == 204
    shaft = upload(client, eng, "RSH320AB0000", "傳動軸", "model_3d")
    ok(client.post(f"/api/requirements/{rng['id']}/links", headers=eng, json={"target_type": "document", "target_id": shaft["id"]}), 201)
    assert client.delete(f"/api/requirements/{rng['id']}", headers=eng).status_code == 409

    # 清單與篩選
    items = ok(client.get(f"/api/requirements?project_id={p['id']}", headers=viewer))["items"]
    assert [i["code"] for i in items] == ["3.2.1", "4.1"]
    assert [i["code"] for i in ok(client.get("/api/requirements?category=尺寸介面", headers=viewer))["items"]] == ["4.1"]
    assert [i["code"] for i in ok(client.get("/api/requirements?q=高度", headers=viewer))["items"]] == ["4.1"]
    assert [i["code"] for i in ok(client.get(f"/api/requirements?owner={other_id}", headers=viewer))["items"]] == ["3.2.1"]

    # 設定
    assert client.put("/api/requirements/settings", headers=eng, json={"categories": ["性能"]}).status_code == 403
    assert client.put("/api/requirements/settings", headers=admin, json={"categories": [" "]}).status_code == 422
    cfg = ok(client.put("/api/requirements/settings", headers=admin, json={"categories": ["性能", "外觀", "性能"], "require_owner": False}))
    assert cfg == {"categories": ["性能", "外觀"], "require_owner": False}
    r2 = new(client, eng, p["id"], code="6.1", title="烤漆色號", category="外觀", criterion="text")
    ok(client.post(f"/api/requirements/{r2['id']}/approve", headers=eng))


def test_links_and_verify_status(client, admin, make_user):
    from app.models import Fmea, Inspection, ToleranceStack

    eng = make_user("eng")
    viewer = make_user("view", role="viewer")
    p = project(client, admin)
    r = new(client, eng, p["id"])
    url = f"/api/requirements/{r['id']}/links"
    calc = calc_doc(client, eng, admin, L10_OK)
    asm = upload(client, eng, "RSH320AA0000", "輸送機驅動組立", "model_3d")

    # 只有文件關聯：未驗證，標示設計中／已實現
    x = ok(client.post(url, headers=eng, json={"target_type": "document", "target_id": asm["id"]}), 201)
    assert x["verify"] == "unverified" and x["realize_links"] == 1 and x["realized"] == 0
    assert x["links"][0]["status"] == "designing" and x["links"][0]["kind"] == "realize"
    ok(client.post(f"/api/documents/{asm['id']}/release", headers=admin))
    x = ok(client.get(f"/api/requirements/{r['id']}", headers=viewer))
    assert x["realized"] == 1 and x["links"][0]["status"] == "realized"

    # 檢查
    assert client.post(url, headers=viewer, json={"target_type": "calc", "target_id": calc["id"]}).status_code == 403
    assert client.post(url, headers=eng, json={"target_type": "calc", "target_id": asm["id"]}).status_code == 422
    assert client.post(url, headers=eng, json={"target_type": "document", "target_id": calc["id"]}).status_code == 422
    assert client.post(url, headers=eng, json={"target_type": "calc", "target_id": calc["id"], "result_name": "不存在"}).status_code == 422
    assert client.post(url, headers=eng, json={"target_type": "gear", "target_id": 1}).status_code == 422
    assert client.post(url, headers=eng, json={"target_type": "stack", "target_id": 999}).status_code == 404
    assert client.post(url, headers=eng, json={"target_type": "document", "target_id": asm["id"]}).status_code == 409

    # 計算書結果 OK → 已驗證
    x = ok(client.post(url, headers=eng, json={"target_type": "calc", "target_id": calc["id"], "result_name": "L10 壽命"}), 201)
    lk = next(link for link in x["links"] if link["target_type"] == "calc")
    assert lk["status"] == "ok" and lk["summary"] == "L10 壽命 = 26,500 h OK" and x["verify"] == "verified"

    # 計算書 NG → 不符合（未發行也算 NG）；沒判定、未發行 → 驗證中
    ng = calc_doc(client, eng, admin, [{"name": "L10 壽命", "value": 15000, "unit": "h", "criterion": ">=", "limit": 20000}],
                  "CAL-0002", release=False)
    r2 = new(client, eng, p["id"], code="3.2.2", title="從動軸軸承壽命")
    x = ok(client.post(f"/api/requirements/{r2['id']}/links", headers=eng, json={"target_type": "calc", "target_id": ng["id"]}), 201)
    assert x["verify"] == "failed" and x["links"][0]["status"] == "ng"
    unrel = calc_doc(client, eng, admin, L10_OK, "CAL-0003", release=False)
    r3 = new(client, eng, p["id"], code="3.2.3", title="張緊輪軸承壽命")
    x = ok(client.post(f"/api/requirements/{r3['id']}/links", headers=eng, json={"target_type": "calc", "target_id": unrel["id"]}), 201)
    assert x["verify"] == "verifying" and "計算書未發行" in x["links"][0]["summary"]

    # 公差分析：未確認 → 驗證中；合格 → 已驗證；不合格 → 不符合
    st = ok(client.post("/api/tolerance-stacks", headers=eng, json={"document_id": asm["id"], "title": "軸向間隙"}), 201)
    r4 = new(client, eng, p["id"], code="4.2", title="軸向間隙", category="尺寸介面", criterion="range", lower=0.05, upper=0.5, unit="mm")
    u4 = f"/api/requirements/{r4['id']}/links"
    x = ok(client.post(u4, headers=eng, json={"target_type": "stack", "target_id": st["id"]}), 201)
    assert x["verify"] == "verifying" and x["links"][0]["summary"] == "編輯中，尚未確認"
    set_row(ToleranceStack, st["id"], status="confirmed", result="statistical")
    assert ok(client.get(f"/api/requirements/{r4['id']}", headers=viewer))["verify"] == "verified"

    # 檢驗不合格 → 不符合
    ins = ok(client.post("/api/inspections", headers=eng, json={"document_id": asm["id"]}), 201)
    x = ok(client.post(u4, headers=eng, json={"target_type": "inspection", "target_id": ins["id"]}), 201)
    assert x["verify"] == "verifying"
    set_row(Inspection, ins["id"], status="completed", result="fail")
    x = ok(client.get(f"/api/requirements/{r4['id']}", headers=viewer))
    assert x["verify"] == "failed" and x["ng"] == 1 and x["ok"] == 1

    # DFMEA 有未結案 H → 驗證中
    fm = ok(client.post("/api/fmeas", headers=eng, json={"document_id": asm["id"], "title": "驅動組立 DFMEA", "rows": [
        {"item": "傳動軸", "failure_mode": "疲勞斷裂", "severity": 9, "occurrence": 6, "detection": 7}]}), 201)
    r5 = new(client, eng, p["id"], code="5.2", title="驅動系統安全", category="安全法規", criterion="text")
    x = ok(client.post(f"/api/requirements/{r5['id']}/links", headers=eng, json={"target_type": "fmea", "target_id": fm["id"]}), 201)
    assert x["verify"] == "verifying"
    set_row(Fmea, fm["id"], status="active")
    x = ok(client.get(f"/api/requirements/{r5['id']}", headers=viewer))
    assert x["verify"] == "verifying" and "1 項 H 未結案" in x["links"][0]["summary"]

    # 目標刪除：關聯保留，顯示目標已刪除
    from app.db import SessionLocal

    with SessionLocal() as db:
        db.delete(db.get(Fmea, fm["id"]))
        db.commit()
    x = ok(client.get(f"/api/requirements/{r5['id']}", headers=viewer))
    assert x["links"][0]["missing"] is True and x["links"][0]["status_label"] == "目標已刪除" and x["verify"] == "verifying"

    # 移除關聯
    lid = x["links"][0]["id"]
    x = ok(client.delete(f"/api/requirements/{r5['id']}/links/{lid}", headers=eng))
    assert x["links"] == [] and x["verify"] == "unverified"

    # 新增關聯時搜尋目標
    t = ok(client.get("/api/requirements/targets?type=calc&q=CAL-0001", headers=viewer))["items"]
    assert t[0]["id"] == calc["id"] and [x["name"] for x in t[0]["results"]] == ["L10 壽命", "安全係數"]
    t = ok(client.get("/api/requirements/targets?type=document&q=RSH320AA", headers=viewer))["items"]
    assert [x["id"] for x in t] == [asm["id"]]
    assert ok(client.get("/api/requirements/targets?type=stack", headers=viewer))["items"][0]["id"] == st["id"]
    assert ok(client.get("/api/requirements/targets?type=inspection", headers=viewer))["items"][0]["id"] == ins["id"]
    assert client.get("/api/requirements/targets?type=x", headers=viewer).status_code == 422

    # 驗證狀態篩選
    assert [i["code"] for i in ok(client.get("/api/requirements?verify=failed", headers=viewer))["items"]] == ["3.2.2", "4.2"]


def test_revision_stale_and_notify(client, admin, make_user):
    eng = make_user("eng")
    calcer = make_user("calcer")
    p = project(client, admin)
    calc = calc_doc(client, calcer, admin, L10_OK)
    r = new(client, eng, p["id"], owner_id=me(client, eng)["id"])
    url = f"/api/requirements/{r['id']}"
    ok(client.post(f"{url}/links", headers=eng, json={"target_type": "calc", "target_id": calc["id"], "result_name": "L10 壽命"}), 201)

    # 草稿修改不加版次
    x = ok(client.put(url, headers=eng, json={"target": 21000}))
    assert x["revision"] == 1 and x["result"]["revised"] is False and x["stale"] == 0
    ok(client.post(f"{url}/approve", headers=eng))
    # 已核定：改目標值要寫說明
    assert client.put(url, headers=eng, json={"target": 25000}).status_code == 422
    # 非關鍵欄位（來源）不加版次
    x = ok(client.put(url, headers=eng, json={"source": "客戶規格書 Rev.B 第 3 章"}))
    assert x["revision"] == 1 and x["result"]["revised"] is False
    # 已核定不能拿掉負責人
    assert client.put(url, headers=eng, json={"owner_id": None}).status_code == 422
    # 加版次
    x = ok(client.put(url, headers=eng, json={"target": 25000, "change_note": "客戶提高壽命要求"}))
    assert x["revision"] == 2 and x["result"]["revised"] is True and x["target_text"] == "≥ 25,000 h"
    assert x["stale"] == 1 and x["links"][0]["stale"] is True and x["verify"] == "verifying"
    h = x["history"][0]
    assert h["revision"] == 2 and h["note"] == "客戶提高壽命要求" and h["by"] == "Eng"
    assert h["changes"] == [{"field": "target", "label": "目標值", "before": "21,000", "after": "25,000"}]
    n = notes(client, calcer)
    assert any("需求已修訂" in i["title"] and "REQ-" in i["title"] for i in n)
    assert not any("需求已修訂" in i["title"] for i in notes(client, eng))
    # 需重新確認篩選
    assert [i["id"] for i in ok(client.get("/api/requirements?stale=true", headers=eng))["items"]] == [r["id"]]
    # 確認後恢復
    x = ok(client.post(f"{url}/links/{x['links'][0]['id']}/confirm", headers=eng))
    assert x["stale"] == 0 and x["verify"] == "verified" and x["links"][0]["confirmed_revision"] == 2


def test_matrix_stats_document_and_impact(client, admin, make_user):
    eng = make_user("eng")
    p = project(client, admin)
    p2 = project(client, admin, "PRJ-02", "包裝機")
    calc = calc_doc(client, eng, admin, L10_OK)
    asm = upload(client, eng, "RSH320AA0000", "輸送機驅動組立", "model_3d")
    spec = upload(client, eng, "SPEC-001", "客戶規格書", "standard")
    a = new(client, eng, p["id"], source_document_id=spec["id"])
    b = new(client, eng, p["id"], code="4.1", title="整機高度", category="尺寸介面", criterion="<=", target=1800, unit="mm")
    new(client, eng, p["id"], code="2.1", title="最大負載", category="負載", priority="should", target=500, unit="kg")
    new(client, eng, p2["id"], code="1.1", title="包裝速度", category="性能", target=60, unit="包/分")
    d = new(client, eng, p["id"], code="9.9", title="已取消")
    ok(client.post(f"/api/requirements/{d['id']}/cancel", headers=eng, json={"reason": "不需要"}))
    ok(client.post(f"/api/requirements/{a['id']}/links", headers=eng,
                   json={"target_type": "calc", "target_id": calc["id"], "result_name": "L10 壽命"}), 201)
    ok(client.post(f"/api/requirements/{a['id']}/links", headers=eng, json={"target_type": "document", "target_id": asm["id"]}), 201)
    st = ok(client.post("/api/tolerance-stacks", headers=eng, json={"document_id": asm["id"], "title": "高度鏈"}), 201)
    ok(client.post(f"/api/requirements/{b['id']}/links", headers=eng, json={"target_type": "stack", "target_id": st["id"]}), 201)

    m = ok(client.get(f"/api/requirements/matrix?project_id={p['id']}", headers=eng))
    assert [c["key"] for c in m["columns"]] == ["document", "calc", "stack", "fmea", "inspection"]
    assert [r["code"] for r in m["rows"]] == ["2.1", "3.2.1", "4.1"]
    row = m["rows"][1]
    assert row["verify"] == "verified" and row["cells"]["calc"][0]["label"] == "CAL-0001" and row["cells"]["document"][0]["status"] == "designing"
    assert m["rows"][2]["verify"] == "verifying" and m["rows"][0]["verify"] == "unverified"
    assert client.get("/api/requirements/matrix?project_id=999", headers=eng).status_code == 404

    s = ok(client.get(f"/api/requirements/stats?project_id={p['id']}", headers=eng))
    assert s["total"]["total"] == 3 and s["total"]["verified"] == 1 and s["total"]["verifying"] == 1 and s["total"]["unverified"] == 1
    assert s["total"]["rate"] == 33.3 and s["total"]["no_realization"] == 2
    assert s["must_open_count"] == 1 and s["must_open"][0]["code"] == "4.1"
    pr = {x["priority"]: x for x in s["priorities"]}
    assert pr["must"]["total"] == 2 and pr["should"]["unverified"] == 1
    all_s = ok(client.get("/api/requirements/stats", headers=eng))
    assert [x["project"]["code"] for x in all_s["projects"]] == ["PRJ-02", "PRJ-01"]

    # 文件頁：計算書、組立（文件關聯與公差分析）、來源規格書
    dr = ok(client.get(f"/api/documents/{calc['id']}/requirements", headers=eng))
    assert [x["id"] for x in dr["items"]] == [a["id"]] and dr["items"][0]["via"] == ["計算書（L10 壽命）"]
    dr = ok(client.get(f"/api/documents/{asm['id']}/requirements", headers=eng))
    assert {x["id"]: x["via"] for x in dr["items"]} == {a["id"]: ["實現文件"], b["id"]: [f"公差分析 {st['number']}"]}
    dr = ok(client.get(f"/api/documents/{spec['id']}/requirements", headers=eng))
    assert dr["items"][0]["via"] == ["來源規格書"]

    # 影響分析
    res = ok(client.post("/api/impact", headers=eng, json={"document_ids": [asm["id"]]}))
    assert {x["number"] for x in res["requirements"]} == {a["number"], b["number"]} and res["summary"]["requirements"] == 2
    r = client.get(f"/api/documents/{asm['id']}/impact.xlsx", headers=eng)
    assert r.status_code == 200 and "需求" in load_workbook(io.BytesIO(r.content)).sheetnames

    # 匯出
    r = client.get(f"/api/requirements/export.xlsx?project_id={p['id']}", headers=eng)
    assert r.status_code == 200
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["需求清單", "追溯矩陣"]
    assert wb["需求清單"].max_row == 5 and wb["追溯矩陣"].max_row == 4
    assert "CAL-0001（L10 壽命） 已驗證" in str(wb["追溯矩陣"]["E3"].value)


def xlsx(rows):
    wb = Workbook()
    ws = wb.active
    ws.append(["客戶規格書需求表"])
    ws.append(["條號", "標題", "類別", "優先度", "判定", "目標", "下限", "上限", "單位", "來源", "說明"])
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_import_excel(client, admin, make_user):
    eng = make_user("eng")
    viewer = make_user("view", role="viewer")
    p = project(client, admin)
    act = new(client, eng, p["id"], code="3.2.1", owner_id=me(client, eng)["id"])
    ok(client.post(f"/api/requirements/{act['id']}/approve", headers=eng))
    draft = new(client, eng, p["id"], code="2.1", title="最大負載", category="負載", target=400, unit="kg")
    data = xlsx([
        ["2.1", "最大負載", "負載", "必須", "≥", 500, None, None, "kg", "客戶規格書 第 3 章", ""],
        ["3.2.1", "軸承壽命", "壽命", "必須", ">=", 25000, None, None, "h", "客戶規格書 第 3 章", ""],
        ["4.1", "整機高度", "尺寸介面", "應該", "", None, 1700, 1800, "mm", "", ""],
        ["5.1", "符合 CE 機械指令", "安全法規", "必須", "", None, None, None, "", "", "需取得 CE 標誌"],
        ["6.1", "輸送能力", "性能", "必須", "", 20, None, None, "t/h", "", ""],
        ["7.1", "噪音", "外觀", "", "<=", 75, None, None, "dB", "", ""],
        ["4.1", "重複", "其他", "", "", None, None, None, "", "", ""],
    ])

    def post(commit):
        return client.post("/api/requirements/import-excel", headers=eng, data={"project_id": str(p["id"]), "commit": str(commit).lower()},
                           files={"file": ("req.xlsx", data)})

    assert client.post("/api/requirements/import-excel", headers=viewer, data={"project_id": str(p["id"])},
                       files={"file": ("req.xlsx", data)}).status_code == 403
    res = ok(post(False))
    acts = [r["action"] for r in res["rows"]]
    assert acts == ["update", "locked", "create", "create", "error", "error", "error"]
    assert res["rows"][0]["changes"] == ["目標值"] and res["rows"][1]["changes"] == ["目標值"]
    assert res["rows"][2]["target_text"] == "1700 ～ 1800 mm"
    assert "判定" in res["rows"][4]["errors"][0] and "類別" in res["rows"][5]["errors"][0] and "重複" in res["rows"][6]["errors"][0]
    assert res["counts"] == {"create": 2, "update": 1, "unchanged": 0, "locked": 1, "error": 3}
    assert "committed" not in res
    assert len(ok(client.get(f"/api/requirements?project_id={p['id']}", headers=eng))["items"]) == 2

    res = ok(post(True))
    assert res["committed"] == {"created": 2, "updated": 1}
    items = {i["code"]: i for i in ok(client.get(f"/api/requirements?project_id={p['id']}", headers=eng))["items"]}
    assert set(items) == {"2.1", "3.2.1", "4.1", "5.1"}
    assert items["2.1"]["target"] == 500 and items["2.1"]["id"] == draft["id"]
    assert items["3.2.1"]["target"] == 20000 and items["3.2.1"]["revision"] == 1  # 已核定不覆寫
    assert items["4.1"]["status"] == "draft" and items["4.1"]["priority"] == "should" and items["4.1"]["criterion"] == "range"
    assert items["5.1"]["criterion"] == "text" and items["5.1"]["description"] == "需取得 CE 標誌"
    # 再預覽一次：都沒變
    res = ok(post(False))
    assert [r["action"] for r in res["rows"][:4]] == ["unchanged", "locked", "unchanged", "unchanged"]
    bad = client.post("/api/requirements/import-excel", headers=eng, data={"project_id": str(p["id"])},
                      files={"file": ("x.xlsx", b"not excel")})
    assert bad.status_code == 422


def test_migration_downgrade(client, admin):
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    p = project(client, admin)
    new(client, admin, p["id"])
    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0034")
    assert "requirements" not in inspect(engine).get_table_names()
    command.upgrade(cfg, "head")
    assert {"requirements", "requirement_links"} <= set(inspect(engine).get_table_names())

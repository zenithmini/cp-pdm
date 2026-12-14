"""P50：圖面標註標準化檢查。"""

import io

from openpyxl import load_workbook

from app.services.drawing_std import extract, summarize
from tests.pdf_helpers import make_pdf
from tests.test_ai_index_qa import upload_file


def ok(r, code=200):
    assert r.status_code == code, r.text
    return r.json() if r.content else None


def dwg(client, headers, number, title, pages):
    return upload_file(client, headers, number, title, "drawing_2d", f"{number}.pdf", make_pdf(pages))


def ann(client, headers, doc):
    return ok(client.get(f"/api/documents/{doc['id']}/annotations", headers=headers))


def rules(client, headers):
    return {r["code"]: r for r in ok(client.get("/api/drawing-standards/rules", headers=headers))["rules"]}


def codes(check):
    return sorted(f["code"] for f in check["findings"])


GOOD = "軸 S45C\n未註公差依 ISO 2768-m\nØ20h6 Ra1.6\n高週波淬火 HRC 50~55"


# ---------------------------------------------------------------- 抽取


def test_extract():
    text = (
        "Ø20H7 配合 H7/g6，φ30 h6，Ø25 F8\n"
        "４－M6 深 12、M8×1.25、RSH320H700、MC901\n"
        "Ra 1.6　Ｒａ２．５　√Ra3.2 Rz6.3 Rmax 12\n"
        "ISO 2768-mK　JIS B 0405 中級\n"
        "±0.02 ±.005 +0.02/-0.01 +0.03 0\n"
        "高週波淬火 HRC 45~50 HV550 50-55HRC\n"
        "材質：S45C"
    )
    s = summarize(extract([(1, text)], {"S45C", "MC901"}))
    assert s["roughness"] == ["Ra1.6", "Ra2.5", "Ra3.2", "Rz6.3"]
    assert s["fit"] == ["H7", "g6", "h6", "F8"] and s["fit_pair"] == ["H7/g6"]
    assert s["thread"] == ["M6", "M8"]
    assert s["general_tol"] == ["ISO 2768-mK", "JIS B 0405 中級"]
    assert s["tolerances"] == ["±0.02", "±0.005", "+0.02/-0.01", "+0.03/0"]
    assert s["hardness"] == ["HRC 45~50", "HV 550", "HRC 50~55"] and s["heat"] == ["高週波淬火"]
    assert s["materials"] == ["MC901", "S45C"]
    # 圖號、型號、螺紋不誤判成配合
    assert summarize(extract([(1, "RSH320H700 6204ZZ 4 M6 M8x1.25-6H AB12H7")]))["fit"] == []
    hits = extract([(1, "第一頁"), (2, "表面 Ra2.5 研磨")])
    assert hits["roughness"][0]["page"] == 2 and "Ra2.5" in hits["roughness"][0]["snippet"]


# ---------------------------------------------------------------- 規則與試跑


def test_rule_kinds_and_test_run(client, admin, make_user):
    eng = make_user("eng")
    seeded = rules(client, eng)
    assert set(seeded) == {"GEN_TOL", "RA_STD", "OLD_ROUGH", "HT_HARD", "TOL_MIN", "MAT_MATCH", "FIT_PREF"}

    def run(text, **kw):
        return ok(client.post("/api/drawing-standards/test", headers=eng, json={"text": text, **kw}))

    good = run(GOOD)
    assert good["status"] == "ok" and good["findings"] == [], good["findings"]
    bad = run("Ra2.5 ▽▽ Rmax 6\n滲碳淬火\nØ20 H9 ±0.002")
    got = {(f["code"], f["value"]) for f in bad["findings"]}
    assert got == {("GEN_TOL", ""), ("RA_STD", "Ra2.5"), ("OLD_ROUGH", "▽"), ("OLD_ROUGH", "Rmax"), ("HT_HARD", "滲碳"),
                   ("FIT_PREF", "H9"), ("TOL_MIN", "±0.002")}, got
    assert bad["status"] == "error" and bad["findings"][0]["level"] == "error"

    # 未存檔的規則試跑：螺紋允許清單
    r = run("M8 M8×1.25 M8×1 M12", rule={"kind": "allowed", "category": "thread", "values": ["M8", "M10", "M12"], "level": "error"})
    assert [f["value"] for f in r["findings"]] == ["M8×1"]
    bad_rule = {"text": "x", "rule": {"kind": "forbid", "pattern": "("}}
    assert client.post("/api/drawing-standards/test", headers=eng, json=bad_rule).status_code == 422
    assert client.post("/api/drawing-standards/test", headers=eng, json={"text": " "}).status_code == 422

    # CRUD 與權限
    std = upload_file(client, admin, "STD-DWG-01", "機械製圖規範", "standard", "std.pdf", make_pdf(["4.2 表面粗糙度"]))
    body = {"code": "thread std", "name": "螺紋標準", "kind": "allowed", "category": "thread", "values": ["M6", "M8"],
            "level": "warning", "standard_document_id": std["id"], "clause": "4.3 螺紋"}
    assert client.post("/api/drawing-standards/rules", headers=eng, json=body).status_code == 403
    new = ok(client.post("/api/drawing-standards/rules", headers=admin, json=body), 201)
    assert new["code"] == "THREAD_STD" and new["standard"]["title"] == "機械製圖規範" and new["seq"] > 70
    assert client.post("/api/drawing-standards/rules", headers=admin, json=body).status_code == 409
    assert client.post("/api/drawing-standards/rules", headers=admin, json={**body, "code": "X", "values": []}).status_code == 422
    half = {"code": "Y", "name": "y", "kind": "if_then", "pattern": "a"}
    assert client.post("/api/drawing-standards/rules", headers=admin, json=half).status_code == 422
    assert client.post("/api/drawing-standards/rules", headers=admin, json={"code": "Z", "name": "z", "kind": "tolerance_min"}).status_code == 422
    r = run("M10 螺絲", rule_id=new["id"])
    f = r["findings"][0]
    assert f["value"] == "M10" and f["clause"] == "4.3 螺紋" and f["standard"]["id"] == std["id"]
    assert client.put(f"/api/drawing-standards/rules/{new['id']}", headers=eng, json={"active": False}).status_code == 403
    upd = ok(client.put(f"/api/drawing-standards/rules/{new['id']}", headers=admin, json={"values": ["M6", "M8", "M10"]}))
    assert upd["values"] == ["M6", "M8", "M10"]
    ok(client.delete(f"/api/drawing-standards/rules/{new['id']}", headers=admin), 204)
    assert "THREAD_STD" not in rules(client, eng)
    acts = {a["action"] for a in ok(client.get("/api/audit", headers=admin, params={"limit": 50}))["items"]}
    assert {"drawing_rule_create", "drawing_rule_update", "drawing_rule_delete"} <= acts


# ---------------------------------------------------------------- 上傳後檢查


def test_upload_check_and_rules_hash(client, admin, make_user):
    eng = make_user("eng")
    d = dwg(client, eng, "RSH320AB0000", "傳動軸", ["傳動軸 材質 S45C", "表面 Ra2.5\n高週波淬火 深度 1.5"])
    ok(client.post("/api/items", headers=admin, json={"number": "RSH320AB00", "name": "傳動軸", "material": "SUS304"}), 201)
    res = ann(client, eng, d)
    c = res["check"]
    assert res["applicable"] and res["mode"] == "warn"
    assert c["status"] == "error" and codes(c) == ["GEN_TOL", "HT_HARD", "MAT_MATCH", "RA_STD"]
    by = {f["code"]: f for f in c["findings"]}
    assert by["RA_STD"]["page"] == 2 and "Ra2.5" in by["RA_STD"]["snippet"]
    assert by["MAT_MATCH"]["page"] == 1 and "S45C" in by["MAT_MATCH"]["message"] and "SUS304" in by["MAT_MATCH"]["message"]
    assert c["annotations"]["roughness"] == ["Ra2.5"] and c["annotations"]["item_material"] == "SUS304"

    # 規則改了，檢視時重算
    rid = rules(client, admin)["RA_STD"]["id"]
    ok(client.put(f"/api/drawing-standards/rules/{rid}", headers=admin, json={"values": ["Ra1.6", "Ra2.5", "Ra3.2"]}))
    assert "RA_STD" not in codes(ann(client, eng, d)["check"])
    ok(client.put(f"/api/drawing-standards/rules/{rid}", headers=admin, json={"active": False}))
    mid = rules(client, admin)["MAT_MATCH"]["id"]
    ok(client.put(f"/api/drawing-standards/rules/{mid}", headers=admin, json={"level": "warning"}))
    assert codes(ann(client, eng, d)["check"]) == ["GEN_TOL", "HT_HARD", "MAT_MATCH"]

    # 3D 不適用；讀不到文字
    m = upload_file(client, eng, "RSH320AC0000", "零件", "model_3d", "a.step", b"ISO-10303-21;")
    res3d = ann(client, eng, m)
    assert res3d["applicable"] is False and res3d["check"] is None
    empty = dwg(client, eng, "RSH320AD0000", "空白", [""])
    assert ann(client, eng, empty)["check"]["status"] == "no_text"

    # 手動重新檢查
    r = ok(client.post(f"/api/documents/{d['id']}/annotations/check", headers=eng))
    assert r["check"]["status"] == "error"
    assert client.post(f"/api/documents/{m['id']}/annotations/check", headers=eng).status_code == 409


# ---------------------------------------------------------------- 送審與放行


def test_submit_block_and_waive(client, admin, make_user):
    eng = make_user("eng")
    viewer = make_user("viewer", "viewer")
    a = dwg(client, eng, "RSH320AB0000", "蓋板", ["蓋板 Ra2.5"])
    b = dwg(client, eng, "RSH320AC0000", "底板", [GOOD])

    pre = ok(client.get("/api/drawing-standards/precheck", headers=eng, params={"document_ids": [a["id"], b["id"]]}))
    assert pre["enabled"] and not pre["blocked"] and [x["document_id"] for x in pre["items"]] == [a["id"]]
    assert any("Ra2.5" in m and "第 1 頁" in m for m in pre["items"][0]["messages"])
    # 預設提示：不擋
    ok(client.post("/api/reviews", headers=eng, json={"document_ids": [b["id"]]}), 201)

    assert client.put("/api/drawing-standards/settings", headers=eng, json={"mode": "block"}).status_code == 403
    assert client.put("/api/drawing-standards/settings", headers=admin, json={"mode": "x"}).status_code == 422
    ok(client.put("/api/drawing-standards/settings", headers=admin, json={"mode": "block"}))
    r = client.post("/api/reviews", headers=eng, json={"document_ids": [a["id"]]})
    assert r.status_code == 409 and "RSH320AB0000" in r.json()["detail"] and "標註" in r.json()["detail"]

    assert client.post(f"/api/documents/{a['id']}/annotations/waive", headers=viewer, json={"reason": "x"}).status_code == 403
    assert client.post(f"/api/documents/{a['id']}/annotations/waive", headers=eng, json={"reason": " "}).status_code == 422
    assert client.post(f"/api/documents/{b['id']}/annotations/waive", headers=eng, json={"reason": "x"}).status_code == 409
    w = ok(client.post(f"/api/documents/{a['id']}/annotations/waive", headers=eng, json={"reason": "客戶圖面指定 Ra2.5"}))
    assert w["check"]["waived"] and w["check"]["waived_by"] == "Eng"
    ok(client.post("/api/reviews", headers=eng, json={"document_ids": [a["id"]]}), 201)
    acts = {x["action"] for x in ok(client.get("/api/audit", headers=admin, params={"limit": 50}))["items"]}
    assert "annotation_waive" in acts

    # 錯誤增加時放行失效；不檢查時不擋
    c = dwg(client, eng, "RSH320AD0000", "支架", ["支架 Ra2.5"])
    ok(client.post(f"/api/documents/{c['id']}/annotations/waive", headers=eng, json={"reason": "先放行"}))
    rid = rules(client, admin)["OLD_ROUGH"]["id"]
    ok(client.put(f"/api/drawing-standards/rules/{rid}", headers=admin, json={"pattern": "▽|Rmax|支架", "level": "error"}))
    assert ann(client, eng, c)["check"]["waived"] is False
    assert client.post("/api/reviews", headers=eng, json={"document_ids": [c["id"]]}).status_code == 409
    ok(client.put("/api/drawing-standards/settings", headers=admin, json={"mode": "off"}))
    pre = ok(client.get("/api/drawing-standards/precheck", headers=eng, params={"document_ids": [c["id"]]}))
    assert not pre["enabled"] and pre["items"] == []
    ok(client.post("/api/reviews", headers=eng, json={"document_ids": [c["id"]]}), 201)


# ---------------------------------------------------------------- 統計與匯出


def test_stats_pending_and_export(client, admin, make_user):
    eng = make_user("eng")
    dwg(client, eng, "RSH320AB0000", "軸", [GOOD])
    dwg(client, eng, "RSH320AC0000", "軸套", ["軸套 Ra1.6 Ra2.5 Ø30H7\n未註公差依 JIS B 0405 中級"])
    bad = dwg(client, admin, "RSH320AD0000", "法蘭", ["法蘭 Ra2.5 Ø40H9"])
    s = ok(client.get("/api/drawing-standards/stats", headers=eng))
    assert s["drawings"] == 3 and s["checked"] == 3
    rough = {r["value"]: r for r in s["roughness"]}
    assert rough["Ra2.5"]["count"] == 2 and rough["Ra2.5"]["allowed"] is False and rough["Ra1.6"]["allowed"] is True
    assert s["roughness"][0]["value"] in ("Ra1.6", "Ra2.5") and len(rough["Ra2.5"]["documents"]) == 2
    fit = {r["value"]: r for r in s["fit"]}
    assert fit["H9"]["allowed"] is False and fit["H7"]["allowed"] is True and fit["h6"]["count"] == 1
    assert s["general_tol"]["with"] == 2 and s["general_tol"]["without"] == 1
    rr = {r["code"]: r for r in s["rules"]}
    assert rr["RA_STD"]["count"] == 2 and rr["GEN_TOL"]["count"] == 1
    designers = {r["name"]: r for r in s["by_designer"]}
    assert designers["Eng"]["drawings"] == 2 and designers["Eng"]["errors"] == 1
    pend = ok(client.get("/api/drawing-standards/pending", headers=eng))
    assert {p["id"] for p in pend} == {bad["id"], pend[0]["id"]} and len(pend) == 2

    r = client.get("/api/drawing-standards/stats.xlsx", headers=eng)
    assert r.status_code == 200
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["表面粗糙度", "配合公差", "規則違反", "依設計者", "依專案", "一般公差"]
    ws = wb["表面粗糙度"]
    row = next(row for row in ws.iter_rows(min_row=2, values_only=True) if row[0] == "Ra2.5")
    assert row[1] == 2 and row[2] == "否"

    assert ok(client.post("/api/drawing-standards/recheck-all", headers=admin))["scheduled"] == 0
    rid = rules(client, admin)["FIT_PREF"]["id"]
    ok(client.put(f"/api/drawing-standards/rules/{rid}", headers=admin, json={"values": ["H7", "H9", "h6"]}))
    assert client.post("/api/drawing-standards/recheck-all", headers=eng).status_code == 403
    assert ok(client.post("/api/drawing-standards/recheck-all", headers=admin))["scheduled"] == 3


def test_migration_downgrade(client, admin):
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    dwg(client, admin, "RSH320AB0000", "軸", [GOOD])
    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0042")
    names = inspect(engine).get_table_names()
    assert "drawing_rules" not in names and "annotation_checks" not in names
    command.upgrade(cfg, "head")
    assert "annotation_checks" in inspect(engine).get_table_names()

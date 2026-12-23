"""P97：出貨精度檢驗報告（範本、ISO 230-2、各種量測、覆寫、核准與特採、多語報告、出貨文件包）。"""

import io

import numpy as np
import pytest
from openpyxl import load_workbook
from pypdf import PdfReader

from app.services import precision as pc
from app.services import stiffness_tools
from tests.p3_helpers import make_group
from tests.test_ship_docs import S as SD
from tests.test_ship_docs import finish_records, machine, sec, setup


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json()


P = "/api/precision-tests"
T = "/api/precision/templates"

# 4 目標 × 3 次往返（角秒）
WIDE = """目標,正1,反1,正2,反2,正3,反3
0,1.0,3.0,1.5,3.5,0.5,2.5
90,2.0,4.0,2.5,4.5,1.5,3.5
180,-1.0,1.0,-0.5,1.5,-1.5,0.5
270,0.0,2.0,0.5,2.5,-0.5,1.5
"""


def long_text(wide: str, scale: float = 1.0) -> str:
    lines = ["Target,Run,Dir,Error"]
    for ln in wide.strip().splitlines()[1:]:
        v = [float(x) for x in ln.split(",")]
        for r in range(3):
            lines.append(f"{v[0]},{r + 1},fwd,{v[1 + 2 * r] / scale}")
            lines.append(f"{v[0]},{r + 1},bwd,{v[2 + 2 * r] / scale}")
    return "\n".join(lines)


class It:
    def __init__(self, kind, data=None, params=None, **spec):
        self.kind, self.data, self.params, self.name = kind, data or {}, params or {}, "x"
        for k in pc.SPEC_KEYS:
            setattr(self, k, spec.get(k))


def test_iso230_parsing_and_eval():
    g = pc.parse_iso_text(WIDE)
    tgt, up, dn = stiffness_tools.parse_iso(WIDE)
    ref = stiffness_tools.iso230_eval(tgt, up, dn)
    g2 = pc.parse_iso_text(long_text(WIDE))
    assert g2 == g and g["targets"] == [0, 90, 180, 270] and g["up"][0] == [1.0, 1.5, 0.5]
    # 度、毫度換算成角秒
    g3 = pc.parse_iso_text(long_text(WIDE, 3600), "deg")
    assert np.allclose(g3["up"], g["up"]) and np.allclose(pc.parse_iso_text(long_text(WIDE, 3.6), "mdeg")["down"], g["down"])
    res, j = pc.evaluate(It("iso230", {"grid": g}, spec_a=10, spec_r=4, spec_b=1))
    assert res["a"] == pytest.approx(ref["a"], abs=1e-3) and res["r"] == pytest.approx(ref["r"], abs=1e-3)
    assert res["b"] == pytest.approx(ref["b_max"], abs=1e-3) == pytest.approx(2.0)
    assert j == "fail" and res["checks"]["b"] == "fail" and res["checks"]["a"] == "pass"
    assert pc.evaluate(It("iso230", {"grid": g}, spec_a=10, spec_r=4))[1] == "pass"
    # 格子還沒填完：不判定，回報進度
    blank = pc.blank_grid({"targets": [0, 180], "runs": 2})
    blank["up"][0][0] = 1
    res, j = pc.evaluate(It("iso230", {"grid": blank}))
    assert j == "" and res == {"filled": 1, "total": 8}
    for bad in ("0,1,2\n", "0,1,2,3\n90,1,2", long_text(WIDE).rsplit("\n", 1)[0]):
        with pytest.raises(Exception):
            pc.parse_iso_text(bad)
    with pytest.raises(Exception):
        pc.parse_iso_text(WIDE, "rad")


def test_other_kinds():
    assert pc.evaluate(It("value", {"value": 8}, spec_max=10)) == ({"value": 8}, "pass")
    assert pc.evaluate(It("value", {"value": 480}, spec_min=500))[1] == "fail"
    assert pc.evaluate(It("value", {}))[1] == ""
    # 多點讀值：TIR、最大絕對值、點數不足不判定
    r, j = pc.evaluate(It("readings", {"values": [0.002, -0.003, 0.004, 0.001]}, {"mode": "tir", "points": 4}, spec_max=0.006))
    assert r["value"] == pytest.approx(0.007) and j == "fail"
    assert pc.evaluate(It("readings", {"values": [0.002, -0.005]}, {"mode": "absmax"}, spec_max=0.006))[0]["value"] == 0.005
    r, j = pc.evaluate(It("readings", {"values": [0.001]}, {"mode": "tir", "points": 8}, spec_max=0.01))
    assert j == "" and r["short"] == 7
    assert pc.numbers("0.001\t0.002\n0.003, 0.004") == [0.001, 0.002, 0.003, 0.004]
    # 溫升：最高−起始，最後 30 分鐘變化 ≤ 1 °C 為穩定
    rows = [[0, 22.0, 23.0], [15, 30.0, 32.0], [30, 35.0, 36.5], [45, 35.6, 37.0], [60, 35.8, 37.2]]
    r, j = pc.evaluate(It("temp", {"rows": rows}, {"sensors": ["軸承座", "馬達"], "window": 30, "stable": 1.0}, spec_max=15))
    assert r["value"] == pytest.approx(14.2) and r["stable"] and j == "pass" and r["sensors"][0]["rise"] == pytest.approx(13.8)
    r, j = pc.evaluate(It("temp", {"rows": rows[:3]}, {"window": 30, "stable": 1.0}, spec_max=15))
    assert not r["stable"] and j == "fail"  # 還在上升
    r, j = pc.evaluate(It("temp", {"rows": rows, "ambient": 20.0}, {"window": 30, "stable": 1.0}, spec_max=15))
    assert r["value"] == pytest.approx(17.2) and j == "fail"  # 以環境溫度為基準
    # 扭轉剛性：斜率（N·m／arcmin）；角秒換算
    pairs = [[0, 0], [100, 0.8], [200, 1.6], [300, 2.4]]
    r, j = pc.evaluate(It("stiffness", {"pairs": pairs}, {"disp_unit": "arcmin"}, spec_min=100))
    assert r["value"] == pytest.approx(125) and r["r2"] == pytest.approx(1) and j == "pass"
    r, _ = pc.evaluate(It("stiffness", {"pairs": [[0, 0], [100, 48], [200, 96]]}, {"disp_unit": "arcsec"}))
    assert r["value"] == pytest.approx(125)


def _ids(client, admin, make_user):
    eng = make_user("eng")
    qa = make_user("qa")
    viewer = make_user("vw", role="viewer")
    top, outline, worm, manual = setup(client, admin)
    m = machine(client, admin, top)
    return eng, qa, viewer, top, worm, m


def fill_all(client, h, t, ng_name=None):
    """把每個必填項目填成合格（ng_name 那一項填成不合格），選填標不適用。"""
    for it in t["items"]:
        url = f"{P}/{t['id']}/items/{it['id']}"
        if not it["required"]:
            t = ok(client.put(url, headers=h, json={"na": True}))
            continue
        bad = it["name"] == ng_name
        if it["kind"] == "iso230":
            body = {"text": "\n".join(f"{a},0.5,1,0.4,1.1,0.6,0.9,0.5,1,0.4,1.2" for a in (0, 45, 90, 135, 180, 225, 270, 315))}
        elif it["kind"] == "readings":
            body = {"text": "\t".join(["0.001", "0.002", "0.003"] + (["0.02"] if bad else []) + ["0.002"] * 6)}
        elif it["kind"] == "value":
            body = {"value": (it["spec_max"] or 0) * (1.5 if bad else 0.5) if it["spec_max"] is not None else (it["spec_min"] or 0) * 1.2}
        else:
            continue
        t = ok(client.put(url, headers=h, json={"data": body}))
    return t


def test_template_and_test_flow(client, admin, make_user):
    eng, qa, viewer, top, worm, m = _ids(client, admin, make_user)
    assert client.post(f"/api/machines/{m['id']}/precision-tests", headers=eng).status_code == 422  # 沒有範本
    tpl = ok(client.get(f"{T}/{top['id']}", headers=viewer))
    assert not tpl["exists"] and tpl["items"] == []
    d = ok(client.get(f"{T}/{top['id']}/defaults", headers=viewer))
    assert len(d["items"]) == 11 and d["items"][0]["kind"] == "iso230" and "請依機種規格修改" in d["items"][0]["method"]
    assert client.put(f"{T}/{top['id']}", headers=viewer, json=d).status_code == 403
    for bad in ({"name": ""}, {"group": "x"}, {"kind": "x"}, {"spec_min": 2, "spec_max": 1},
                {"kind": "iso230", "params": {"targets": [0], "runs": 5}}, {"kind": "iso230", "params": {"targets": [0, 90], "runs": 20}}):
        assert client.put(f"{T}/{top['id']}", headers=eng, json={"items": [{**d["items"][1], **bad}]}).status_code == 422, bad
    d["items"][1]["spec_max"] = 0.008  # 端面偏轉改成 0.008
    tpl = ok(client.put(f"{T}/{top['id']}", headers=eng, json=d))
    assert tpl["exists"] and tpl["rev"] == 1 and tpl["items"][1]["spec_max"] == 0.008 and tpl["items"][4]["required"] is False

    # 建立檢驗單：項目從範本複製，之後改範本不影響
    assert client.post(f"/api/machines/{m['id']}/precision-tests", headers=viewer).status_code == 403
    t = ok(client.post(f"/api/machines/{m['id']}/precision-tests", headers=eng), 201)
    assert t["number"].startswith("PT-") and t["status"] == "draft" and len(t["items"]) == 11 and t["can_edit"]
    assert t["items"][0]["data"]["grid"]["targets"] == [0, 45, 90, 135, 180, 225, 270, 315]
    d["items"][1]["spec_max"] = 0.02
    ok(client.put(f"{T}/{top['id']}", headers=eng, json=d))
    t = ok(client.get(f"{P}/{t['id']}", headers=viewer))
    assert t["items"][1]["spec_max"] == 0.008 and t["template_now"] == 2 and t["template_rev"] == 1
    assert not t["can_edit"] and not t["can_approve"]

    it = t["items"][1]
    url = f"{P}/{t['id']}/items/{it['id']}"
    # 覆寫容許值要寫原因；必填不能標不適用
    assert client.put(url, headers=eng, json={"spec_max": 0.006}).status_code == 422
    t = ok(client.put(url, headers=eng, json={"spec_max": 0.006, "override_reason": "客戶規格 6 μm"}))
    assert t["items"][1]["overridden"] and t["items"][1]["loosened"] == []
    assert client.put(url, headers=eng, json={"na": True}).status_code == 422
    assert client.put(url, headers=viewer, json={"data": {"values": [0.001]}}).status_code == 403
    # 平板逐格輸入 ISO 230-2
    iso = t["items"][0]
    grid = iso["data"]["grid"]
    grid["up"][0][0] = 1.2
    t = ok(client.put(f"{P}/{t['id']}/items/{iso['id']}", headers=eng, json={"data": {"grid": grid}}))
    assert t["items"][0]["judge"] == "" and t["items"][0]["results"]["filled"] == 1
    assert "還不能完成" in client.post(f"{P}/{t['id']}/complete", headers=eng).json()["detail"]

    # 檔案匯入（長表）
    r = client.post(f"{P}/{t['id']}/items/{iso['id']}/import", headers=eng, params={"unit": "arcsec"},
                    files={"file": ("iso.csv", long_text(WIDE).encode())})
    t = ok(r)
    assert t["items"][0]["data"]["source"] == "file" and t["items"][0]["results"]["a"] > 0 and t["items"][0]["judge"] == "pass"

    t = fill_all(client, eng, t, ng_name="中心孔徑向偏轉")
    assert t["problems"] == [] and t["progress"]["fail"] == 1
    # 放寬容許值（噪音是選填，用背隙）：核准時要確認
    bl = next(x for x in t["items"] if x["name"] == "背隙（未夾緊）")
    t = ok(client.put(f"{P}/{t['id']}/items/{bl['id']}", headers=eng, json={"spec_max": 12, "override_reason": "客戶同意"}))
    assert next(x for x in t["items"] if x["id"] == bl["id"])["loosened"] == ["spec_max"]
    t = ok(client.post(f"{P}/{t['id']}/complete", headers=eng))
    assert t["status"] == "completed" and t["result"] == "fail"
    assert client.put(url, headers=eng, json={"spec_max": 0.007, "override_reason": "x"}).status_code == 409

    # 核准：品保群組；放寬要確認；不合格要特採說明
    ok(client.put(f"{SD}/settings", headers=admin, json={"qa_group_id": make_group(client, admin, "品保", ["qa"])["id"]}))
    assert client.post(f"{P}/{t['id']}/approve", headers=eng, json={}).status_code == 403
    r = client.post(f"{P}/{t['id']}/approve", headers=qa, json={})
    assert r.status_code == 422 and "放寬" in r.json()["detail"]
    r = client.post(f"{P}/{t['id']}/approve", headers=qa, json={"confirm_loosened": True})
    assert r.status_code == 422 and "特採" in r.json()["detail"]
    t = ok(client.post(f"{P}/{t['id']}/approve", headers=qa, json={"confirm_loosened": True, "deviation_note": "徑向偏轉 0.019，客戶同意"}))
    assert t["status"] == "approved" and t["result"] == "deviation" and t["approved_by"]["display_name"] == "Qa"

    # PDF（繁中）與 Excel
    r = client.get(f"{P}/{t['id']}/pdf", headers=viewer)
    text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(r.content)).pages)
    assert "出貨精度檢驗報告" in text and m["serial"] in text and "特採說明" in text and "草稿" not in text
    wb = load_workbook(io.BytesIO(client.get(f"{P}/{t['id']}/export.xlsx", headers=viewer).content))
    assert wb.sheetnames[0] == "檢驗結果" and any(n.startswith("1_") for n in wb.sheetnames)
    # 清單
    lst = ok(client.get(P, headers=viewer, params={"status": "approved"}))["items"]
    assert [x["id"] for x in lst] == [t["id"]] and lst[0]["machine"]["serial"] == m["serial"]

    # 重開：已核准的要核准人並寫原因；作廢
    assert client.post(f"{P}/{t['id']}/reopen", headers=eng, json={"reason": "x"}).status_code == 403
    assert client.post(f"{P}/{t['id']}/reopen", headers=qa, json={}).status_code == 422
    t = ok(client.post(f"{P}/{t['id']}/reopen", headers=qa, json={"reason": "重測背隙"}))
    assert t["status"] == "draft" and t["result"] == "" and t["deviation_note"] == ""
    r = client.get(f"{P}/{t['id']}/pdf", headers=viewer)
    assert "草稿" in "".join(p.extract_text() for p in PdfReader(io.BytesIO(r.content)).pages)
    assert client.post(f"{P}/{t['id']}/cancel", headers=eng, json={"reason": ""}).status_code == 422
    t = ok(client.post(f"{P}/{t['id']}/cancel", headers=eng, json={"reason": "改用新單"}))
    assert t["status"] == "cancelled"
    s = ok(client.get(f"/api/machines/{m['id']}/precision-tests", headers=viewer))
    assert s["has_template"] and s["tests"][0]["status"] == "cancelled"

    # 從其他機種複製範本
    other = ok(client.post("/api/machines", headers=admin, json={"serial": "RT-9", "model_document_id": worm["id"]}), 201)
    assert client.post(f"{T}/{worm['id']}/copy-from/{worm['id']}", headers=eng).status_code == 404
    c = ok(client.post(f"{T}/{worm['id']}/copy-from/{top['id']}", headers=eng))
    assert len(c["items"]) == 11 and c["items"][1]["spec_max"] == 0.02
    assert ok(client.post(f"/api/machines/{other['id']}/precision-tests", headers=eng), 201)["items"][1]["spec_max"] == 0.02


def test_english_report_and_ship_package(client, admin, make_user):
    eng, qa, viewer, top, worm, m = _ids(client, admin, make_user)
    # 沒有範本：出貨文件包只提醒
    v = ok(client.get(f"{SD}/machines/{m['serial']}", headers=viewer))
    assert sec(v, "precision")["status"] == "warn"
    d = ok(client.get(f"{T}/{top['id']}/defaults", headers=viewer))
    ok(client.put(f"{T}/{top['id']}", headers=eng, json=d))
    ok(client.post(f"/api/machines/{m['id']}/freeze", headers=admin, json={}))
    finish_records(client, admin, m["id"], top, worm)
    v = ok(client.get(f"{SD}/machines/{m['serial']}", headers=viewer))
    assert sec(v, "precision")["status"] == "incomplete" and not v["preview"]["ready"]
    t = ok(client.post(f"/api/machines/{m['id']}/precision-tests", headers=eng), 201)
    v = ok(client.get(f"{SD}/machines/{m['serial']}", headers=viewer))
    assert sec(v, "precision")["status"] == "incomplete" and t["number"] in sec(v, "precision")["note"]
    t = fill_all(client, eng, t)
    t = ok(client.post(f"{P}/{t['id']}/complete", headers=eng))
    assert t["result"] == "pass"
    t = ok(client.post(f"{P}/{t['id']}/approve", headers=admin, json={}))
    assert t["result"] == "pass"

    # 英文報告
    ok(client.put(f"/api/machines/{m['id']}", headers=admin, json={"doc_lang": "en"}))
    r = client.get(f"{P}/{t['id']}/pdf", headers=viewer)
    text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(r.content)).pages)
    assert "Precision Inspection Report" in text and "Table Face Axial Runout" in text and "Indexing Accuracy" in text
    assert "X-Missing-Translations" not in r.headers

    ok(client.put(f"/api/machines/{m['id']}", headers=admin, json={"doc_lang": "zh-TW"}))  # 文件包另有品名翻譯檢查
    v = ok(client.get(f"{SD}/machines/{m['serial']}", headers=viewer))
    assert sec(v, "precision")["status"] == "ok" and v["preview"]["ready"], v["preview"]["problems"]
    p = ok(client.post(f"{SD}/packages", headers=admin, json={"serial": m["serial"]}), 201)
    p = ok(client.post(f"{SD}/packages/{p['id']}/approve", headers=admin))
    assert "出貨精度檢驗報告" in [c["label"] for c in p["contents"]]
    r = client.get(f"{SD}/packages/{p['id']}/package.pdf", headers=viewer)
    assert "出貨精度檢驗報告" in [o.title for o in PdfReader(io.BytesIO(r.content)).outline]


def test_migration_downgrade_0077():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0077")
    assert "precision_tests" not in inspect(engine).get_table_names()
    command.upgrade(cfg, "head")
    assert {"precision_templates", "precision_template_items", "precision_tests", "precision_test_items"} <= set(inspect(engine).get_table_names())

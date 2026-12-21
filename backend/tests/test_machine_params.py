# ruff: noqa: E501
"""P83：控制器參數與精度補償版本（備份檔解析、範本、機台版本、比對、還原、校正工單前後比對、平板下載）。"""

import io
import sys
from datetime import timedelta

import pytest
from openpyxl import Workbook, load_workbook

from app.services import cnc_params as cp
from app.services import reports
from tests.clock import freeze_today
from tests.test_service import V, machine, model, ok, run_ft, notes

T = reports.today()


@pytest.fixture(autouse=True)
def _freeze_today(monkeypatch):
    freeze_today(monkeypatch, sys.modules[__name__])

P = "/api/param-templates"

FANUC = """%
N00000Q1P00000010
N01020Q1A1P88A2P67
N01825Q1A1P3000A2P3000
N01851Q1A1P5A2P3
N03620Q1A1P10A2P60
N03621Q1A1P10A2P60
N03622Q1A1P13A2P62
N03624Q1A1P10000A2P5000
N10010P0
N10011P2
N10012P-1
N10013P1
N10060P0
N10061P3
N10062P-2
這行讀不懂
%
"""

SIEMENS = """CHANDATA(1)
; 機床資料
$MN_NCK_NAME="RT320"
$MA_MAX_AX_VELO[AX1]=3000
$MA_BACKLASH[0,AX1]=0.003
$AA_ENC_COMP_STEP[0,AX1]=10
$AA_ENC_COMP_MIN[0,AX1]=-10
$AA_ENC_COMP[0,0,AX1]=0
$AA_ENC_COMP[0,1,AX1]=0.002
$AA_ENC_COMP[0,2,AX1]=-0.001
M17
"""

HEID = """MP710.0: +0.002
MP710.1: +0.001
MP1010.0: +3000
"""

HEID_COM = """BEGIN X.COM MM
NR ADDRESS ERROR
0 +0.000 +0.0000
1 +10.000 +0.0012
2 +20.000 -0.0005
[END]
"""

MITSU = """#1001 SYS_ON 1
#2011 G0back X 5 Y 4
#4001 X
#4003 3
#4004 1
#4005 5
#4007 10
#5001 0
#5002 2
#5003 0
#5004 -1
#5005 1
"""


def _p(out, no, axis=""):
    return next((p["value"] for p in out["params"] if p["no"] == no and p["axis"] == axis), None)


def _comp(out, axis, kind="pitch"):
    return next(c for c in out["comp"] if c["axis"] == axis and c["kind"] == kind)


# ---------------------------------------------------------------- 解析


def test_parse_four_controllers():
    f = cp.parse("fanuc", FANUC.encode())
    assert _p(f, "0000") == "00000010" and _p(f, "1020", "1") == "88" and _p(f, "1825", "2") == "3000"
    x = _comp(f, "1")
    assert [p["pos"] for p in x["points"]] == [0, 10000, 20000, 30000] and [p["value"] for p in x["points"]] == [0, 2, -1, 1]
    assert [p["value"] for p in _comp(f, "2")["points"]] == [0, 3, -2]
    assert _comp(f, "1", "backlash")["points"][0]["value"] == 5
    assert any("讀不懂" in w for w in f["warnings"])

    s = cp.parse("siemens", SIEMENS)
    assert _p(s, "MN_NCK_NAME") == "RT320" and _p(s, "MA_MAX_AX_VELO", "AX1") == "3000" and _p(s, "MA_BACKLASH[0]", "AX1") == "0.003"
    sc = _comp(s, "AX1")
    assert [p["pos"] for p in sc["points"]] == [-10, 0, 10] and sc["points"][1]["value"] == 0.002
    assert _comp(s, "AX1", "backlash")["points"][0]["value"] == 0.003
    assert not s["warnings"]

    h = cp.parse("heidenhain", HEID)
    assert _p(h, "MP1010", "0") == "3000" and _comp(h, "1", "backlash")["points"][0]["value"] == 0.001
    hc = cp.parse("heidenhain", HEID_COM)
    assert [p["value"] for p in _comp(hc, "X")["points"]] == [0, 0.0012, -0.0005]

    m = cp.parse("mitsubishi", MITSU)
    assert _p(m, "1001") == "1" and _p(m, "2011", "X") == "5" and _p(m, "2011", "Y") == "4"
    mc = _comp(m, "X")
    assert [p["pos"] for p in mc["points"]] == [-20, -10, 0, 10, 20] and [p["value"] for p in mc["points"]] == [0, 2, 0, -1, 1]

    for bad in ("fanuc", "siemens"):
        try:
            cp.parse(bad, "hello\nworld")
            raise AssertionError
        except cp.ParseError as e:
            assert "讀不到" in str(e)


def test_check_and_diff_pure():
    params = [{"no": "1020", "axis": "1", "value": "88"}, {"no": "1825", "axis": "1", "value": "3500"}, {"no": "1825", "axis": "2", "value": "3000"},
              {"no": "0000", "axis": "", "value": "00000010"}]
    items = [{"param_no": "1825", "axis": "", "name": "伺服迴路增益", "value": "3000", "min_value": 2800, "max_value": 3200, "unit": "",
              "critical": True},
             {"param_no": "0000", "axis": "", "name": "設定", "value": "00000011", "min_value": None, "max_value": None, "unit": "", "critical": False},
             {"param_no": "1851", "axis": "1", "name": "反向間隙", "value": "5", "min_value": None, "max_value": None, "unit": "", "critical": False}]
    rows = cp.check(params, items)
    st = {(r["no"], r["axis"]): r["status"] for r in rows}
    assert st == {("1825", "1"): "out_of_range", ("1825", "2"): "ok", ("0000", ""): "differ", ("1851", "1"): "missing"}
    d = cp.diff({"params": params[:2], "comp": [{"axis": "1", "kind": "pitch", "unit": "", "points": [{"pos": 0, "value": 1}, {"pos": 10, "value": 2}]}]},
                {"params": [{"no": "1020", "axis": "1", "value": "88.0"}, {"no": "1851", "axis": "1", "value": "4"}],
                 "comp": [{"axis": "1", "kind": "pitch", "unit": "", "points": [{"pos": 0, "value": 1}, {"pos": 10, "value": 5}]}]})
    assert d["summary"] == {"added": 1, "removed": 1, "changed": 0, "comp_changed": 1}
    assert d["comp"][0]["max_delta"] == 3


# ---------------------------------------------------------------- 範本與機台版本


def _template(client, h, top):
    t = ok(client.post(P, headers=h, json={"model_document_id": top["id"], "controller": "fanuc", "controller_model": "0i-MF", "items": [
        {"param_no": "1825", "axis": "", "name": "伺服迴路增益", "value": "3000", "min_value": 2800, "max_value": 3200, "critical": True},
        {"param_no": "1020", "axis": "1", "name": "軸名稱", "value": "88"}]}), 201)
    assert t["rev"] == 1 and t["item_count"] == 2 and t["critical_count"] == 1
    return t


def test_templates_crud_import_export(client, admin, make_user):
    eng, viewer = make_user("eng"), make_user("viewer", role="viewer")
    top, *_ = model(client, admin)
    assert client.post(P, headers=viewer, json={"model_document_id": top["id"], "controller": "fanuc"}).status_code == 403
    t = _template(client, eng, top)
    assert client.post(P, headers=eng, json={"model_document_id": top["id"], "controller": "fanuc"}).status_code == 409
    assert client.post(P, headers=eng, json={"model_document_id": top["id"], "controller": "okuma"}).status_code == 422
    bad = {"items": [{"param_no": "1", "min_value": 5, "max_value": 1}]}
    assert client.put(f"{P}/{t['id']}", headers=eng, json=bad).status_code == 422
    dup = {"items": [{"param_no": "1"}, {"param_no": "1"}]}
    assert client.put(f"{P}/{t['id']}", headers=eng, json=dup).status_code == 422

    r = ok(client.post(f"{P}/{t['id']}/import", headers=eng, files={"file": ("CNC-PARA.TXT", FANUC.encode())}))
    assert r["updated"] == 1 and r["added"] > 5 and r["template"]["rev"] == 2
    items = {(i["param_no"], i["axis"]): i for i in r["template"]["items"]}
    assert items[("1825", "")]["min_value"] == 2800 and items[("1825", "")]["critical"]  # 原有的範圍保留
    assert items[("1825", "1")]["value"] == "3000"

    x = client.get(f"{P}/{t['id']}/export.xlsx", headers=viewer)
    assert x.status_code == 200
    ws = load_workbook(io.BytesIO(x.content)).active
    assert [c.value for c in ws[1]][:4] == ["參數號", "軸", "名稱", "標準值"]

    # Excel 匯入（取代）
    wb = Workbook()
    ws = wb.active
    ws.append(["參數號", "軸", "名稱", "標準值", "下限", "上限", "單位", "重要"])
    ws.append(["1825", "", "伺服迴路增益", "3000", 2900, 3100, "", "是"])
    buf = io.BytesIO()
    wb.save(buf)
    r = ok(client.post(f"{P}/{t['id']}/import", headers=eng, files={"file": ("tpl.xlsx", buf.getvalue())}, data={"replace": "true"}))
    assert r["template"]["item_count"] == 1 and r["template"]["items"][0]["max_value"] == 3100 and r["template"]["items"][0]["critical"]
    assert len(ok(client.get(P, headers=viewer, params={"model_id": top["id"]}))) == 1
    assert client.delete(f"{P}/{t['id']}", headers=eng).status_code == 204
    assert ok(client.get(P, headers=viewer)) == []


def test_machine_versions_upload_diff_restore(client, admin, make_user):
    eng, viewer, other = make_user("eng"), make_user("viewer", role="viewer"), make_user("eng2")
    top, *_ = model(client, admin)
    m = machine(client, eng, "RT-P01", top)
    mid = m["id"]
    _template(client, other, top)
    base = f"/api/machines/{mid}/params"
    assert ok(client.get(base, headers=viewer))["current"] is None

    pv = ok(client.post(f"{base}/parse", headers=viewer, files={"file": ("CNC-PARA.TXT", FANUC.encode())}, data={"controller": "fanuc"}))
    assert pv["template"] and any(r["status"] == "ok" for r in pv["check"]) and pv["warnings"]

    files = {"file": ("CNC-PARA.TXT", FANUC.encode())}
    assert client.post(f"{base}/upload", headers=viewer, files=files, data={"controller": "fanuc", "reason": "出廠"}).status_code == 403
    assert client.post(f"{base}/upload", headers=eng, files=files, data={"controller": "fanuc", "reason": ""}).status_code == 422
    v1 = ok(client.post(f"{base}/upload", headers=eng, files=files, data={"controller": "fanuc", "reason": "出廠備份"}), 201)
    assert v1["version"] == 1 and v1["source"] == "file" and v1["has_file"] and v1["deviation_count"] == 0
    assert v1["template"]["rev"] == 1 and {c["axis"] for c in v1["comp"]} >= {"1", "2"}

    dl = client.get(f"{base}/1/file", headers=viewer)
    assert dl.status_code == 200 and dl.content == FANUC.encode()

    # 手動修改：重要參數超出範圍 → 通知範本維護人
    params = [dict(p) for p in v1["params"]]
    for p in params:
        if p["no"] == "1825" and p["axis"] == "1":
            p["value"] = "3500"
    comp = [{k: c[k] for k in ("axis", "kind", "unit", "points")} for c in v1["comp"]]
    comp[0]["points"][1]["value"] += 4
    assert client.post(base, headers=eng, json={"reason": "調整", "params": [{"no": "", "value": 1}, {"no": "x", "axis": "1"}],
                                                 "comp": [{"axis": "", "points": []}]}).status_code == 422
    v2 = ok(client.post(base, headers=eng, json={"reason": "現場調高增益", "params": params, "comp": comp}), 201)
    assert v2["version"] == 2 and v2["critical_count"] == 1 and v2["source"] == "manual"
    assert any("重要參數偏離範本" in n for n in notes(client, other))
    assert any("RT-P01" == x["serial"] for x in ok(client.get("/api/dashboard/me", headers=eng))["machine_params_deviation"])
    assert ok(client.get("/api/dashboard/me", headers=eng))["counts"]["machine_params_deviation"] == 1

    d = ok(client.get(f"{base}/diff", headers=viewer, params={"a": 1, "b": 2}))
    assert d["summary"]["changed"] == 1 and d["params"][0]["delta"] == 500 and d["summary"]["comp_changed"] == 1

    v3 = ok(client.post(base, headers=eng, json={"reason": "改回出廠值", "source": "restore", "restore_from": 1}), 201)
    assert v3["version"] == 3 and v3["restored_from"] == 1 and v3["has_file"] and v3["critical_count"] == 0
    assert ok(client.get(f"{base}/diff", headers=viewer, params={"a": 1, "b": 3}))["summary"] == {
        "added": 0, "removed": 0, "changed": 0, "comp_changed": 0}
    assert ok(client.get("/api/dashboard/me", headers=eng))["counts"]["machine_params_deviation"] == 0

    tid = ok(client.get(base, headers=viewer))["templates"][0]["id"]
    v4 = ok(client.post(base, headers=eng, json={"reason": "依範本重設", "source": "template", "template_id": tid}), 201)
    assert v4["param_count"] == 2 and v4["comp"]  # 補償沿用目前版本
    s = ok(client.get(base, headers=viewer))
    assert s["current"]["version"] == 4 and [v["version"] for v in s["versions"]] == [4, 3, 2, 1]

    x = client.get(f"{base}/2/export.xlsx", headers=viewer)
    assert x.status_code == 200 and "範本檢查" in load_workbook(io.BytesIO(x.content)).sheetnames
    assert client.get(f"{base}/4/file", headers=viewer).status_code == 404


def test_calibration_order_before_after(client, admin, make_user):
    eng, tech = make_user("eng"), make_user("tech", role="viewer")
    top, *_ = model(client, admin)
    m = machine(client, eng, "RT-P02", top, T - timedelta(days=30))
    base = f"/api/machines/{m['id']}/params"
    fac = ok(client.post("/api/assembly/records", headers=eng, json={"machine_id": m["id"], "document_id": top["id"], "kind": "final_test"}), 201)
    run_ft(client, eng, fac["id"], 0.003)
    ok(client.post(f"{base}/upload", headers=eng, files={"file": ("p.txt", SIEMENS.encode())},
                   data={"controller": "siemens", "reason": "出廠"}), 201)

    o = ok(client.post(f"{V}/orders", headers=eng, json={"serial": "RT-P02", "type": "calibration", "problem": "年度精度校正",
                                                          "assignee_id": ok(client.get("/api/auth/me", headers=tech))["id"]}))
    ok(client.post(f"{V}/orders/{o['id']}/calibration", headers=eng))
    rec = ok(client.get(f"{V}/orders/{o['id']}", headers=eng))["calibration"]["record"]
    run_ft(client, eng, rec["id"], 0.004)
    ok(client.put(f"{V}/orders/{o['id']}", headers=eng, json={"action": "重新補償"}))
    d = ok(client.get(f"{V}/orders/{o['id']}", headers=eng))
    assert d["cal_params"]["before"]["version"] == 1 and d["cal_params"]["after"] is None and d["cal_params"]["required"]
    r = client.post(f"{V}/orders/{o['id']}/complete", headers=eng, json={})
    assert r.status_code == 409 and "校正後" in r.text

    # 被指派的查詢者：只能存掛在工單上的版本
    cur = ok(client.get(f"{base}/1", headers=tech))
    comp = [{k: c[k] for k in ("axis", "kind", "unit", "points")} for c in cur["comp"]]
    comp[0]["points"][1]["value"] = 0.0005
    assert client.post(base, headers=tech, json={"reason": "x", "comp": comp}).status_code == 403
    assert client.post(base, headers=tech, json={"reason": "x", "comp": comp, "service_order_id": o["id"]}).status_code == 422  # 沒標 phase
    v2 = ok(client.post(base, headers=tech, json={"reason": "雷射干涉儀重測後補償", "comp": comp, "service_order_id": o["id"],
                                                   "phase": "after"}), 201)
    assert v2["source"] == "calibration" and v2["service_order"]["id"] == o["id"]
    d = ok(client.get(f"{V}/orders/{o['id']}", headers=eng))
    cp_ = d["cal_params"]
    assert cp_["after"]["version"] == 2 and cp_["diff"]["summary"]["comp_changed"] == 1
    pitch = next(c for c in cp_["diff"]["comp"] if c["kind"] == "pitch")
    assert abs(pitch["max_delta"] - 0.0015) < 1e-9
    ok(client.post(f"{V}/orders/{o['id']}/complete", headers=eng, json={}))
    assert client.post(base, headers=eng, json={"reason": "x", "service_order_id": o["id"], "phase": "after"}).status_code == 409


def test_calibration_without_params_and_setting(client, admin, make_user):
    eng = make_user("eng")
    top, *_ = model(client, admin)
    m = machine(client, eng, "RT-P03", top, T - timedelta(days=30))
    fac = ok(client.post("/api/assembly/records", headers=eng, json={"machine_id": m["id"], "document_id": top["id"], "kind": "final_test"}), 201)
    run_ft(client, eng, fac["id"], 0.003)

    def order():
        o = ok(client.post(f"{V}/orders", headers=eng, json={"serial": "RT-P03", "type": "calibration", "problem": "校正"}))
        rec = ok(client.post(f"{V}/orders/{o['id']}/calibration", headers=eng))
        run_ft(client, eng, rec["id"], 0.004)
        ok(client.put(f"{V}/orders/{o['id']}", headers=eng, json={"action": "完成"}))
        return o

    o = order()  # 沒有任何參數紀錄：不擋
    assert ok(client.get(f"{V}/orders/{o['id']}", headers=eng))["cal_params"] is None
    ok(client.post(f"{V}/orders/{o['id']}/complete", headers=eng, json={}))

    ok(client.post(f"/api/machines/{m['id']}/params/upload", headers=eng, files={"file": ("p.txt", MITSU.encode())},
                   data={"controller": "mitsubishi", "reason": "出廠"}), 201)
    assert client.put("/api/machine-params/settings", headers=eng, json={"require_after": False}).status_code == 403
    assert ok(client.put("/api/machine-params/settings", headers=admin, json={"require_after": False})) == {"require_after": False}
    o = order()
    ok(client.post(f"{V}/orders/{o['id']}/complete", headers=eng, json={}))


def test_shop_and_bad_upload(client, admin, make_user):
    eng, viewer = make_user("eng"), make_user("viewer", role="viewer")
    top, *_ = model(client, admin)
    m = machine(client, eng, "RT-P04", top)
    base = f"/api/machines/{m['id']}/params"
    r = client.post(f"{base}/upload", headers=eng, files={"file": ("x.bin", b"\x00\x01\x02" * 10)}, data={"controller": "fanuc", "reason": "x"})
    assert r.status_code == 422
    r = client.post(f"{base}/upload", headers=eng, files={"file": ("x.txt", FANUC.encode())}, data={"controller": "okuma", "reason": "x"})
    assert r.status_code == 422
    ok(client.post(f"{base}/upload", headers=eng, files={"file": ("PRM.TXT", HEID.encode())}, data={"controller": "heidenhain", "reason": "出廠"}), 201)
    s = ok(client.get(base, headers=viewer))
    assert s["current"]["controller"] == "heidenhain" and not s["can_edit"]
    assert client.get(f"{base}/9", headers=viewer).status_code == 404
    assert client.get("/api/machines/99999/params", headers=viewer).status_code == 404

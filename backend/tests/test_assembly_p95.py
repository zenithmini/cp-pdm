"""P95：作業指導書的 3D 步驟畫面、BOM 零件與用料檢查、螺絲扭力、PDF 與 AI 草擬。"""

import io

import pytest

from app.services.ai.policy import CLASSES as ALL_DATA
from tests.bom_helpers import part, put_bom, release
from tests.test_assembly import A, jpg, machine, ok
from tests.test_ocr import fake_ocr, upload  # noqa: F401  fake_ocr 是 fixture

pytestmark = pytest.mark.usefixtures("fake_ocr")

STEP = b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n"
VIEW = {"pos": [200, 150, 300], "target": [0, 0, 20], "hidden": ["RT250 組立/滾子#1"], "highlight": ["RT250 組立/轉盤#1"],
        "explode": {"f": 0.4, "level": "all"}, "section": {"axis": "y", "pos": 12.5, "flip": True}}


def setup(client, admin):
    top = upload(client, admin, "RT250A010000", "凸輪轉台組立", "model_3d", "RT250.step", STEP)
    base = part(client, admin, "RT250A010100", "底座")
    disk = part(client, admin, "RT250A010200", "轉盤")
    assert put_bom(client, admin, top["id"], [{"child_document_id": base["id"], "quantity": 1, "find_no": "1"},
                                              {"child_document_id": disk["id"], "quantity": 2, "find_no": "2"}]).status_code == 200
    release(client, admin, base["id"])
    release(client, admin, disk["id"])
    release(client, admin, top["id"])
    wi = ok(client.post(f"{A}/instructions", headers=admin, json={"document_id": top["id"]}), 201)
    return top, wi


def bom_item(usage, number, qty):
    ln = next(x for x in usage["lines"] if x["number"].startswith(number))
    return {k: ln[k] for k in ("line_id", "find_no", "number", "name", "unit", "document_id")} | {"qty": qty}


def test_torque_table_and_checks(client, admin, make_user):
    eng = make_user("eng")
    t = ok(client.get(f"{A}/torque", headers=eng))
    assert t["grades"] == ["4.8", "6.8", "8.8", "10.9", "12.9", "A2-70", "A4-80"] and t["tol"] == 10
    assert t["basis"] == {"standard": "JIS B 1083", "k": 0.17, "ratio": 0.7}
    # JIS B 1083：T = K·d·0.7·σy·As；M8 10.9 = 0.17 × 8 × 0.7 × 940 × 36.6 ÷ 1000 ≈ 33
    assert ok(client.get(f"{A}/torque", headers=eng, params={"size": "m8", "grade": "10.9"}))["torque"] == 33
    assert ok(client.get(f"{A}/torque", headers=eng, params={"size": "M12X1.25", "grade": "12.9"}))["torque"] == 145  # 細牙另列
    assert ok(client.get(f"{A}/torque", headers=eng, params={"size": "M12×1.250", "grade": "12.9"}))["size"] == "M12×1.25"
    assert ok(client.get(f"{A}/torque", headers=eng, params={"size": "M12X1.75", "grade": "12.9"}))["torque"] == 132  # 沒列的用粗牙
    assert ok(client.get(f"{A}/torque", headers=eng, params={"size": "M30", "grade": "A2-70"}))["torque"] is None  # 不鏽鋼只到 M24
    k2 = ok(client.get(f"{A}/torque/compute", headers=eng, params={"k": 0.2}))
    assert k2["basis"]["k"] == 0.2 and next(r for r in k2["rows"] if r["size"] == "M8")["values"]["10.9"] == 39
    assert client.get(f"{A}/torque/compute", headers=eng, params={"k": 0.5}).status_code == 422
    assert ok(client.get(f"{A}/torque", headers=eng, params={"size": "M7", "grade": "8.8"}))["torque"] is None

    # 管理員修改扭力表（加不鏽鋼 A2-70、公差 15%）；非管理員不能改
    new = {**t, "grades": t["grades"] + ["A2-50"], "tol": 15}
    new["rows"] = [dict(r, values=dict(r["values"], **({"A2-50": 9} if r["size"] == "M8" else {}))) for r in t["rows"]]
    assert client.put(f"{A}/settings", headers=eng, json={"ship_check": "warn", "torque": new}).status_code == 403
    cfg = ok(client.put(f"{A}/settings", headers=admin, json={"ship_check": "warn", "torque": new}))
    assert cfg["torque"]["tol"] == 15 and "A2-50" in cfg["torque"]["grades"] and cfg["torque"]["basis"]["k"] == 0.17
    bad = {**new, "rows": [{"size": "M8", "values": {"8.8": -1}}]}
    assert client.put(f"{A}/settings", headers=admin, json={"ship_check": "warn", "torque": bad}).status_code == 422
    # 只改出貨檢查時扭力表保留
    assert ok(client.put(f"{A}/settings", headers=admin, json={"ship_check": "block"}))["torque"]["tol"] == 15

    top, wi = setup(client, admin)
    steps = [{"title": "鎖底座", "fasteners": [{"size": "M8", "grade": "10.9", "qty": 4, "note": "對角分兩次"},
                                             {"size": "m8", "grade": "A2-50", "qty": 2}], "torque_checks": True}]
    w = ok(client.put(f"{A}/instructions/{wi['id']}", headers=admin, json={"steps": steps}))
    s = w["steps"][0]
    assert [f["torque"] for f in s["fasteners"]] == [33, 9] and s["fasteners"][1]["size"] == "M8"
    tc = [c for c in s["checks"] if c["kind"] == "torque"]
    assert len(tc) == 2 and tc[0]["nominal"] == 33 and tc[0]["upper"] == pytest.approx(4.95) and tc[0]["lower"] == pytest.approx(-4.95)
    assert "M8 10.9 鎖付扭力（4 處）" == tc[0]["label"]
    # 再存一次不會重複產生
    again = ok(client.put(f"{A}/instructions/{wi['id']}", headers=admin, json={"steps": [{**steps[0], "checks": s["checks"]}]}))
    assert len(again["steps"][0]["checks"]) == 2
    # 查不到扭力的螺絲：發行前要自己填
    w = ok(client.put(f"{A}/instructions/{wi['id']}", headers=admin, json={"steps": [{"title": "x", "fasteners": [{"size": "M7", "qty": 1}]}]}))
    assert any("M7 沒有扭力" in p for p in w["problems"])
    for bad in ({"size": "", "qty": 1}, {"size": "M8", "qty": 0}, {"size": "M8", "qty": 1.5}, {"size": "M8", "qty": 1, "torque": -3}):
        r = client.put(f"{A}/instructions/{wi['id']}", headers=admin, json={"steps": [{"title": "x", "fasteners": [bad]}]})
        assert r.status_code == 422, bad


def test_view3d_bom_usage_and_freeze(client, admin, make_user):
    top, wi = setup(client, admin)
    assert wi["model"]["is_model"] and wi["model"]["ext"] == "step" and wi["model"]["stale"] is False
    usage = ok(client.get(f"{A}/instructions/{wi['id']}/bom", headers=admin))
    assert [x["state"] for x in usage["lines"]] == ["missing", "missing"] and usage["summary"]["missing"] == 2

    steps = [{"title": "安裝底座", "view3d": VIEW, "bom_items": [bom_item(usage, "RT250A010100", 1)]},
             {"title": "安裝轉盤", "bom_items": [bom_item(usage, "RT250A010200", 1), {"number": "BRG-9999", "name": "外加軸承", "qty": 1}]}]
    w = ok(client.put(f"{A}/instructions/{wi['id']}", headers=admin, json={"steps": steps, "model_version_id": wi["model"]["version"]["id"]}))
    v = w["steps"][0]["view3d"]
    assert v["highlight"] == ["RT250 組立/轉盤#1"] and v["explode"] == {"f": 0.4, "level": "all"} and v["section"]["axis"] == "y"
    assert w["steps"][1]["view3d"] is None
    warn = "；".join(w["warnings"])
    assert "數量 2，步驟合計 1" in warn and "BRG-9999 不在 BOM 裡" in warn and w["problems"] == []
    usage = ok(client.get(f"{A}/instructions/{wi['id']}/bom", headers=admin))
    assert [x["state"] for x in usage["lines"]] == ["ok", "short"] and usage["lines"][1]["steps"] == [2]

    # 清理：非法數值、path 太長、爆炸超出範圍、模型版次不是這份文件的
    bads = [{"view3d": {**VIEW, "pos": [1, "a", 3]}}, {"view3d": {**VIEW, "hidden": ["x" * 501]}},
            {"view3d": {**VIEW, "explode": {"f": 2}}}, {"view3d": {**VIEW, "section": {"axis": "w"}}},
            {"bom_items": [{"number": "A", "qty": 0}]}, {"bom_items": [{"qty": 1}]}]
    for b in bads:
        r = client.put(f"{A}/instructions/{wi['id']}", headers=admin, json={"steps": [{"title": "x", **b}]})
        assert r.status_code == 422, b
    other = part(client, admin, "RT250A019900", "別的")
    other_v = client.get(f"/api/documents/{other['id']}/versions", headers=admin).json()[0]["id"]
    assert client.put(f"{A}/instructions/{wi['id']}", headers=admin, json={"model_version_id": other_v}).status_code == 422

    # 發行（警告不擋）→ 開始組裝紀錄時凍結 3D 畫面與模型版次；開新版沿用
    ok(client.post(f"{A}/instructions/{wi['id']}/release", headers=admin))
    m = machine(client, admin, top)
    rec = ok(client.post(f"{A}/records", headers=admin, json={"machine_id": m["id"], "document_id": top["id"]}), 201)
    rec = ok(client.get(f"{A}/records/{rec['id']}", headers=admin))
    assert rec["steps"][0]["view3d"]["highlight"] == ["RT250 組立/轉盤#1"] and rec["model"]["version"]["id"] == wi["model"]["version"]["id"]
    assert rec["steps"][0]["bom_items"][0]["number"].startswith("RT250A010100")
    new = ok(client.post(f"{A}/instructions/{wi['id']}/revise", headers=admin), 201)
    assert new["steps"][0]["view3d"] == v and new["model"]["version"]["id"] == wi["model"]["version"]["id"]


def test_pdf(client, admin, make_user):
    from pypdf import PdfReader

    top, wi = setup(client, admin)
    usage = ok(client.get(f"{A}/instructions/{wi['id']}/bom", headers=admin))
    img = ok(client.post(f"{A}/instructions/{wi['id']}/image", headers=admin, files={"file": ("s.jpg", jpg(), "image/jpeg")}))
    steps = [{"title": "安裝底座", "body": "底座放上工作台並找水平", "caution": "不可敲擊", "tools": "水平儀、吊具", **img,
              "bom_items": [bom_item(usage, "RT250A010100", 1)], "fasteners": [{"size": "M12", "grade": "12.9", "qty": 6}],
              "torque_checks": True},
             {"title": "安裝轉盤", "tools": "吊具", "checks": [{"key": "run", "label": "端面跳動", "kind": "measure", "nominal": 0,
                                                             "upper": 0.005, "lower": 0}]}]
    ok(client.put(f"{A}/instructions/{wi['id']}", headers=admin, json={"steps": steps}))
    r = client.get(f"{A}/instructions/{wi['id']}/pdf", headers=admin)
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(r.content)).pages)
    for word in ("組裝作業指導書", "物料清單", "RT250A010100", "工具與治具", "水平儀", "螺絲鎖付", "132 N·m", "安裝底座", "不可敲擊",
                 "端面跳動", "作業員", "草稿"):
        assert word in text, word
    ok(client.post(f"{A}/instructions/{wi['id']}/release", headers=admin))
    text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(client.get(f"{A}/instructions/{wi['id']}/pdf", headers=admin).content)).pages)
    assert "草稿" not in text and "已發行" in text


def test_ai_draft_manual(client, admin, make_user):
    eng = make_user("eng")
    viewer = make_user("op", role="viewer")
    top, wi = setup(client, admin)
    ok(client.put("/api/ai/settings", headers=admin, json={"provider": "manual", "cloud_data": list(ALL_DATA)}))
    assert client.post(f"{A}/instructions/{wi['id']}/ai", headers=eng).status_code == 422  # 沒有步驟
    ok(client.put(f"{A}/instructions/{wi['id']}", headers=eng, json={"steps": [{"title": "安裝底座", "body": "原本說明"}, {"title": "安裝轉盤"}]}))
    assert client.post(f"{A}/instructions/{wi['id']}/ai", headers=viewer).status_code == 403
    m = ok(client.post(f"{A}/instructions/{wi['id']}/ai", headers=eng))
    assert m["draft"] is None and m["manual"]["task"] == "wi_draft" and "安裝轉盤" in m["manual"]["prompt"]
    data = {"steps": [{"seq": 1, "body": "底座吊上工作台", "caution": "吊具確認", "tools": "吊具、水平儀",
                       "checks": [{"label": "水平度", "kind": "measure", "nominal": 0, "upper": 0.02, "lower": 0, "unit": "mm/m"},
                                  {"label": "螺栓扭力", "kind": "torque", "nominal": 25}]},
                      {"seq": 2, "body": "轉盤對位", "caution": "", "tools": "", "checks": []},
                      {"seq": 9, "body": "不存在的步驟"}],
            "notes": [{"text": "全程戴手套", "refs": [99]}]}
    x = ok(client.post("/api/ai/manual-result", headers=eng, json={"task": "wi_draft", "target_type": "work_instruction",
                                                                    "target_id": wi["id"], "data": data}))
    d = x["draft"]
    assert d["provider"] == "manual" and [s["seq"] for s in d["data"]["steps"]] == [1, 2]
    assert [c["label"] for c in d["data"]["steps"][0]["checks"]] == ["水平度"]  # 扭力由螺絲產生，不收
    assert d["data"]["notes"] == [{"text": "全程戴手套", "refs": []}]
    assert ok(client.get(f"{A}/instructions/{wi['id']}/ai", headers=eng))["draft"]["id"] == d["id"]
    bad = client.post("/api/ai/manual-result", headers=eng, json={"task": "inquiry_eval", "target_type": "work_instruction",
                                                                  "target_id": wi["id"], "data": data})
    assert bad.status_code == 422

    assert client.post(f"{A}/ai-drafts/{d['id']}/apply", headers=eng, json={"take": {}}).status_code == 422
    ok(client.post(f"{A}/ai-drafts/{d['id']}/apply", headers=eng, json={"take": {"steps": {"1": ["caution", "checks"]}, "notes": [0]}}))
    w = ok(client.get(f"{A}/instructions/{wi['id']}", headers=eng))
    s1 = w["steps"][0]
    assert s1["body"] == "原本說明" and s1["caution"] == "吊具確認" and [c["label"] for c in s1["checks"]] == ["水平度"]
    assert w["steps"][1]["body"] == "" and "全程戴手套" in w["note"]
    assert client.post(f"{A}/ai-drafts/{d['id']}/apply", headers=eng, json={"take": {"steps": {"1": ["body"]}}}).status_code == 409

    # 已發行的指導書不能 AI 草擬
    ok(client.post(f"{A}/instructions/{wi['id']}/release", headers=eng))
    assert client.post(f"{A}/instructions/{wi['id']}/ai", headers=eng).status_code == 409


def test_migration_downgrade_0075():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0075")
    assert "work_instruction_ai_drafts" not in inspect(engine).get_table_names()
    assert "view3d" not in {c["name"] for c in inspect(engine).get_columns("work_instruction_steps")}
    command.upgrade(cfg, "head")
    assert "model_version_id" in {c["name"] for c in inspect(engine).get_columns("work_instructions")}

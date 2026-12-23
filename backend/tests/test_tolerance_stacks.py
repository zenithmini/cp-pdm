"""P38：公差疊加分析。"""

import io
import math

import pytest
from openpyxl import load_workbook

from app.services import tolerance_stacks as tsvc
from tests.bom_helpers import purchased, put_bom
from tests.p3_helpers import upload


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json()


def notes(client, headers):
    n = ok(client.get("/api/notifications", headers=headers))
    return n["items"] if isinstance(n, dict) else n


# 軸承座孔深 − 軸承寬 − 軸肩長度 ＝ 軸向間隙
CHAIN = [
    {"label": "軸承座孔深", "balloon": "3", "direction": 1, "nominal": 30, "upper_tol": 0.1, "lower_tol": 0},
    {"label": "軸承寬 B", "direction": -1, "nominal": 15, "upper_tol": 0, "lower_tol": -0.12},
    {"label": "軸肩長度", "balloon": "7", "direction": -1, "nominal": 14.8, "upper_tol": 0.05, "lower_tol": -0.05},
]


def test_calculation():
    c = tsvc.calculate(CHAIN, 0.05, 0.5)
    assert c["nominal"] == pytest.approx(0.2)
    assert c["wc"]["min"] == pytest.approx(0.15) and c["wc"]["max"] == pytest.approx(0.47) and c["wc"]["tol"] == pytest.approx(0.16)
    rss = math.sqrt(0.05 ** 2 + 0.06 ** 2 + 0.05 ** 2)
    assert c["rss"]["mean"] == pytest.approx(0.31)  # 上下公差不對稱：中心值偏離公稱
    assert c["rss"]["tol"] == pytest.approx(rss) and c["rss"]["min"] == pytest.approx(0.31 - rss)
    assert [x["rss_pct"] for x in c["contributions"]] == [29.07, 41.86, 29.07]
    assert [x["wc_pct"] for x in c["contributions"]] == [31.25, 37.5, 31.25]
    assert c["result"] == "pass" and c["yield_pct"] == pytest.approx(100, abs=1e-3)

    # WC 超出、RSS 在要求內：統計合格；估計合格率依常態分佈
    c = tsvc.calculate(CHAIN, 0.2, 0.45)
    assert c["result"] == "statistical"
    s = rss / 3
    phi = lambda z: 0.5 * (1 + math.erf(z / math.sqrt(2)))  # noqa: E731
    assert c["yield_pct"] == pytest.approx((phi((0.45 - 0.31) / s) - phi((0.2 - 0.31) / s)) * 100, abs=1e-3)
    assert tsvc.calculate(CHAIN, 0.25, 0.45)["result"] == "fail"
    # 只有一邊的要求；邊界值算合格
    assert tsvc.calculate(CHAIN, 0.15, None)["result"] == "pass"
    assert tsvc.calculate(CHAIN, None, 0.41)["result"] == "statistical"
    # 沒填要求：不判定；公稱未填的項目不列入計算
    c = tsvc.calculate(CHAIN + [{"label": "墊片", "direction": -1, "nominal": None}])
    assert c["result"] == "" and c["yield_pct"] is None and c["missing"] == 1 and c["contributions"][3] is None
    assert tsvc.calculate([])["wc"] is None
    # 尺寸未填完：有要求也不判定
    c = tsvc.calculate(CHAIN + [{"label": "墊片", "direction": -1, "nominal": None}], 0.05, 0.5)
    assert c["result"] == "" and c["yield_pct"] is None and c["wc"]["max"] == pytest.approx(0.47)


def setup(client, admin, make_user):
    eng = make_user("eng")
    other = make_user("other")
    viewer = make_user("view", role="viewer")
    asm = upload(client, eng, "RSH320AA0000", "輸送機驅動組立", "model_3d")
    seat = upload(client, eng, "RSH320AB0000", "軸承座", "model_3d")
    shaft = upload(client, eng, "RSH320AC0000", "傳動軸", "model_3d")
    brg = purchased(client, admin)
    assert put_bom(client, eng, asm["id"], [{"child_document_id": seat["id"], "find_no": "1"},
                                            {"child_document_id": shaft["id"], "find_no": "2"},
                                            {"child_part_id": brg["id"], "find_no": "3", "quantity": 2}]).status_code == 200
    for d in (asm, seat, shaft):
        ok(client.post(f"/api/documents/{d['id']}/release", headers=admin))
    return eng, other, viewer, asm, seat, shaft


def chain(seat, shaft):
    return [{**CHAIN[0], "document_id": seat["id"]}, CHAIN[1], {**CHAIN[2], "document_id": shaft["id"]}]


def test_create_edit_and_permissions(client, admin, make_user):
    eng, other, viewer, asm, seat, shaft = setup(client, admin, make_user)
    body = {"document_id": asm["id"], "title": "軸承座與傳動軸軸向間隙", "req_lower": 0.05, "req_upper": 0.5}
    assert client.post("/api/tolerance-stacks", headers=viewer, json=body).status_code == 403
    std = upload(client, eng, "STD-001", "螺栓規範", "standard")
    assert client.post("/api/tolerance-stacks", headers=eng, json={**body, "document_id": std["id"]}).status_code == 422
    assert client.post("/api/tolerance-stacks", headers=eng, json={**body, "req_lower": 1, "req_upper": 0.5}).status_code == 422

    # 從 BOM 帶入子件
    s = ok(client.post("/api/tolerance-stacks", headers=eng, json={**body, "from_bom": True}), 201)
    assert s["number"] == f"TS-{s['id']:05d}" and s["status"] == "draft" and s["can_edit"] is True
    assert [i["label"] for i in s["items"]] == ["軸承座", "傳動軸", "BRG-6204ZZ 深溝滾珠軸承"]
    assert s["items"][0]["document"]["id"] == seat["id"] and s["items"][2]["document"] is None
    assert s["items"][0]["balloon"] == "1" and s["items"][0]["nominal"] is None
    assert s["calc"]["wc"] is None and s["calc"]["missing"] == 3 and s["result"] == ""
    # 尺寸未填完不能確認
    assert client.post(f"/api/tolerance-stacks/{s['id']}/confirm", headers=eng).status_code == 422

    # 整批儲存
    s = ok(client.put(f"/api/tolerance-stacks/{s['id']}", headers=eng, json={"items": chain(seat, shaft) + [{"label": ""}]}))
    assert len(s["items"]) == 3 and s["items"][1]["direction"] == -1 and s["items"][0]["max"] == 30.1
    assert s["items"][1]["max"] == pytest.approx(-14.88) and s["items"][1]["contribution"]["rss_pct"] == 41.86
    assert s["calc"]["wc"]["max"] == pytest.approx(0.47) and s["result"] == "pass"
    # 輸入檢查
    for bad in ([{"label": "", "nominal": 3}], [{"label": "孔距", "nominal": 3, "upper_tol": -0.1, "lower_tol": 0.1}],
                [{"label": "孔距", "nominal": "abc"}], [{"label": "孔距", "nominal": 1}] * 51):
        assert client.put(f"/api/tolerance-stacks/{s['id']}", headers=eng, json={"items": bad}).status_code == 422
    assert client.put(f"/api/tolerance-stacks/{s['id']}", headers=eng, json={"items": [{"label": "x", "document_id": 9999}]}).status_code == 404
    # 只有建立人或管理員可以改
    assert client.put(f"/api/tolerance-stacks/{s['id']}", headers=other, json={"title": "x"}).status_code == 403
    assert ok(client.get(f"/api/tolerance-stacks/{s['id']}", headers=viewer))["can_edit"] is False
    s = ok(client.put(f"/api/tolerance-stacks/{s['id']}", headers=admin, json={"req_lower": 0.2, "req_upper": 0.45}))
    assert s["result"] == "statistical" and s["req_upper"] == 0.45

    # 即時計算
    c = ok(client.post("/api/tolerance-stacks/calc", headers=viewer, json={"items": CHAIN, "req_lower": 0.25, "req_upper": 0.45}))
    assert c["result"] == "fail"

    # 不合格不能確認
    ok(client.put(f"/api/tolerance-stacks/{s['id']}", headers=eng, json={"req_lower": 0.25}))
    r = client.post(f"/api/tolerance-stacks/{s['id']}/confirm", headers=eng)
    assert r.status_code == 422 and "不合格" in r.json()["detail"]
    ok(client.put(f"/api/tolerance-stacks/{s['id']}", headers=eng, json={"req_lower": 0.2}))
    assert client.post(f"/api/tolerance-stacks/{s['id']}/confirm", headers=other).status_code == 403
    s = ok(client.post(f"/api/tolerance-stacks/{s['id']}/confirm", headers=eng))
    assert s["status"] == "confirmed" and s["result"] == "statistical" and s["confirmed_revision"] == "00"
    assert s["items"][0]["confirmed_revision"] == "00" and s["items"][1]["confirmed_revision"] is None and s["stale"] is False
    # 已確認不能改、不能刪
    assert client.put(f"/api/tolerance-stacks/{s['id']}", headers=eng, json={"title": "x"}).status_code == 409
    assert client.delete(f"/api/tolerance-stacks/{s['id']}", headers=eng).status_code == 409
    assert client.post(f"/api/tolerance-stacks/{s['id']}/reopen", headers=other).status_code == 403
    s = ok(client.post(f"/api/tolerance-stacks/{s['id']}/reopen", headers=eng))
    assert s["status"] == "draft" and s["can_edit"] is True

    # 複製
    c = ok(client.post(f"/api/tolerance-stacks/{s['id']}/copy", headers=other), 201)
    assert c["title"] == "軸承座與傳動軸軸向間隙（複本）" and len(c["items"]) == 3 and c["created_by"]["display_name"] == "Other"
    assert c["req_lower"] == 0.2 and c["status"] == "draft"
    assert client.delete(f"/api/tolerance-stacks/{c['id']}", headers=eng).status_code == 409
    assert client.delete(f"/api/tolerance-stacks/{c['id']}", headers=other).status_code == 204

    hist = ok(client.get("/api/audit", headers=admin, params={"entity_type": "tolerance_stack"}))
    actions = {h["action"] for h in (hist["items"] if isinstance(hist, dict) else hist)}
    assert {"ts_create", "ts_update", "ts_confirm", "ts_reopen", "ts_copy", "ts_delete"} <= actions


def test_stale_after_release_and_document_views(client, admin, make_user):
    eng, other, viewer, asm, seat, shaft = setup(client, admin, make_user)
    s = ok(client.post("/api/tolerance-stacks", headers=eng, json={
        "document_id": asm["id"], "title": "軸向間隙", "req_lower": 0.05, "req_upper": 0.5, "items": chain(seat, shaft)}), 201)
    ok(client.post(f"/api/tolerance-stacks/{s['id']}/confirm", headers=eng))
    draft = ok(client.post("/api/tolerance-stacks", headers=other, json={"document_id": asm["id"], "title": "徑向"}), 201)

    d = ok(client.get(f"/api/documents/{shaft['id']}/tolerance-stacks", headers=viewer))
    assert [x["number"] for x in d["items"]] == [s["number"]] and d["items"][0]["role"] == "part" and d["stale"] == 0
    d = ok(client.get(f"/api/documents/{asm['id']}/tolerance-stacks", headers=viewer))
    assert {x["role"] for x in d["items"]} == {"assembly"} and len(d["items"]) == 2 and d["applicable"]
    # 影響分析列出用到這份文件的分析
    imp = ok(client.get(f"/api/documents/{shaft['id']}/impact", headers=eng))
    assert [x["number"] for x in imp["stacks"]] == [s["number"]] and imp["summary"]["stacks"] == 1

    # 傳動軸改版發行：標示需重新確認並通知建立人
    ok(client.post(f"/api/documents/{shaft['id']}/revise", headers=admin, json={"comment": "軸肩加長"}))
    assert ok(client.get(f"/api/tolerance-stacks/{s['id']}", headers=viewer))["stale"] is False
    ok(client.post(f"/api/documents/{shaft['id']}/release", headers=admin))
    got = ok(client.get(f"/api/tolerance-stacks/{s['id']}", headers=viewer))
    assert got["stale"] is True and got["changes"][0]["text"] == "RSH320AC00 由 00 版變為 01 版"
    n = [x for x in notes(client, eng) if "公差分析需重新確認" in x["title"]]
    assert len(n) == 1 and n[0]["link"] == f"/tolerance-stacks/{s['id']}"
    assert not [x for x in notes(client, other) if "公差分析" in x["title"]]  # 編輯中的分析不通知
    assert ok(client.get(f"/api/documents/{shaft['id']}/tolerance-stacks", headers=viewer))["stale"] == 1
    lst = ok(client.get("/api/tolerance-stacks", headers=viewer, params={"stale": True}))["items"]
    assert [x["number"] for x in lst] == [s["number"]]

    # 重新開啟再確認：記下新版次，標示消失
    ok(client.post(f"/api/tolerance-stacks/{s['id']}/reopen", headers=eng))
    got = ok(client.post(f"/api/tolerance-stacks/{s['id']}/confirm", headers=eng))
    assert got["stale"] is False and got["items"][2]["confirmed_revision"] == "01"

    # 清單篩選
    def nums(**p):
        return [x["number"] for x in ok(client.get("/api/tolerance-stacks", headers=viewer, params=p))["items"]]

    assert nums() == [draft["number"], s["number"]]
    assert nums(result="pass") == [s["number"]] and nums(result="draft") == [draft["number"]]
    assert nums(q="徑向") == [draft["number"]] and nums(q="RSH320AA") == [draft["number"], s["number"]]
    assert nums(mine=True) == []
    assert ok(client.get("/api/tolerance-stacks", headers=other, params={"mine": True}))["items"][0]["number"] == draft["number"]


def test_dims_from_inspection_and_export(client, admin, make_user):
    eng, other, viewer, asm, seat, shaft = setup(client, admin, make_user)
    assert ok(client.get("/api/tolerance-stacks/dims", headers=eng, params={"document_id": shaft["id"]}))["items"] == []
    ok(client.post("/api/inspections", headers=eng, json={"document_id": shaft["id"], "items": [
        {"balloon": "7", "characteristic": "軸肩長度", "nominal": 14.8, "upper_tol": 0.05, "lower_tol": -0.05},
        {"characteristic": "外觀", "item_type": "attribute"}]}), 201)
    dims = ok(client.get("/api/tolerance-stacks/dims", headers=eng, params={"document_id": shaft["id"]}))["items"]
    assert len(dims) == 1 and dims[0]["label"] == "軸肩長度" and dims[0]["lower_tol"] == -0.05 and "00 版" in dims[0]["source"]

    s = ok(client.post("/api/tolerance-stacks", headers=eng, json={
        "document_id": asm["id"], "title": "軸向間隙", "req_lower": 0.2, "req_upper": 0.45, "items": chain(seat, shaft)}), 201)
    wb = load_workbook(io.BytesIO(client.get(f"/api/tolerance-stacks/{s['id']}/export.xlsx", headers=viewer).content))
    assert wb.sheetnames == ["分析結果", "尺寸鏈", "統計與幾何公差", "公差分配與墊片"]  # P96 加統計與分配
    head = {r[0].value: r[1].value for r in wb["分析結果"].iter_rows()}
    assert head["設計要求"] == "0.2 ～ 0.45 mm" and head["判定"] == "統計合格" and head["WC 最大"] == pytest.approx(0.47)
    ws = wb["尺寸鏈"]
    assert ws.max_row == 4 and ws.cell(row=3, column=5).value == "-" and ws.cell(row=2, column=4).value == "RSH320AB00"
    assert ws.cell(row=3, column=12).value == 41.86
    wb = load_workbook(io.BytesIO(client.get("/api/tolerance-stacks/export.xlsx", headers=viewer).content))
    assert wb.sheetnames == ["公差分析"] and wb.active.max_row == 2 and wb.active.cell(row=2, column=12).value == "統計合格"
    # 影響分析匯出多一張工作表
    wb = load_workbook(io.BytesIO(client.get(f"/api/documents/{seat['id']}/impact.xlsx", headers=eng).content))
    assert "公差分析" in wb.sheetnames and wb["公差分析"].max_row == 2


def test_migration_downgrade(client, admin):
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    doc = upload(client, admin, "RSH320AA0000", "輸送機驅動組立", "model_3d")
    ok(client.post("/api/tolerance-stacks", headers=admin, json={"document_id": doc["id"], "title": "間隙"}), 201)
    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0030")
    assert "tolerance_stacks" not in inspect(engine).get_table_names()
    command.upgrade(cfg, "head")
    assert {"tolerance_stacks", "tolerance_stack_items"} <= set(inspect(engine).get_table_names())

"""P48：機種選配 BOM。"""

import io

from openpyxl import Workbook, load_workbook

from tests.bom_helpers import part, purchased, put_bom, release


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json()


def xlsx(rows):
    wb = Workbook()
    for r in rows:
        wb.active.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def setup_model(client, admin, eng):
    """輸送機 CV-320：機架（含軸承 ×4，標準）、0.75 kW 與 1.5 kW 驅動單元（擇一）、減速機 GB-90、安全護罩。"""
    top = part(client, eng, "RSH320AA0000", "輸送機 CV-320")
    frame = part(client, eng, "RSH320AB0000", "機架")
    m075 = part(client, eng, "RSH320AC0000", "驅動單元 0.75 kW")
    m15 = part(client, eng, "RSH320AD0000", "驅動單元 1.5 kW")
    guard = part(client, eng, "RSH320AE0000", "安全護罩")
    brg = purchased(client, admin, "BRG-6204ZZ", "深溝滾珠軸承")
    mtr075 = purchased(client, admin, "MTR-075", "感應馬達 0.75 kW")
    mtr15 = purchased(client, admin, "MTR-150", "感應馬達 1.5 kW")
    gb = purchased(client, admin, "GB-90", "減速機 GB-90")
    assert put_bom(client, eng, frame["id"], [{"child_part_id": brg["id"], "quantity": 4}]).status_code == 200
    assert put_bom(client, eng, m075["id"], [{"child_part_id": mtr075["id"], "quantity": 1}]).status_code == 200
    assert put_bom(client, eng, m15["id"], [{"child_part_id": mtr15["id"], "quantity": 1}]).status_code == 200
    assert put_bom(client, eng, top["id"], [
        {"child_document_id": frame["id"], "quantity": 1, "find_no": "1"},
        {"child_document_id": m075["id"], "quantity": 1, "find_no": "2"},
        {"child_document_id": m15["id"], "quantity": 1, "find_no": "3"},
        {"child_part_id": gb["id"], "quantity": 1, "find_no": "4"},
        {"child_document_id": guard["id"], "quantity": 1, "find_no": "5"},
    ]).status_code == 200
    for d in (frame, m075, m15, guard, top):
        release(client, admin, d["id"])
    return {"top": top, "frame": frame, "m075": m075, "m15": m15, "guard": guard, "brg": brg, "mtr075": mtr075, "mtr15": mtr15, "gb": gb}


def define(client, eng, x):
    """MOTOR 單選必選（M075 預設、M15）；GEAR 單選（GB90）；GUARD 複選（SIDE，數量 2）；M15 需要 GB90；M075 不能配 GB90。"""
    tid = x["top"]["id"]
    ok(client.post(f"/api/documents/{tid}/option-groups", headers=eng, json={"code": "motor", "name": "驅動馬達", "required": True}), 201)
    ok(client.post(f"/api/documents/{tid}/option-groups", headers=eng, json={"code": "GEAR", "name": "減速機"}), 201)
    o = ok(client.post(f"/api/documents/{tid}/option-groups", headers=eng, json={"code": "GUARD", "name": "安全護罩", "mode": "multi"}), 201)
    g = {gr["code"]: gr["id"] for gr in o["groups"]}
    add = lambda gid, body: ok(client.post(f"/api/option-groups/{gid}/values", headers=eng, json=body), 201)  # noqa: E731
    add(g["MOTOR"], {"code": "M075", "name": "0.75 kW", "is_default": True, "items": [{"document_id": x["m075"]["id"]}]})
    add(g["MOTOR"], {"code": "M15", "name": "1.5 kW", "items": [{"document_id": x["m15"]["id"]}]})
    add(g["GEAR"], {"code": "GB90", "name": "GB-90", "items": [{"part_id": x["gb"]["id"]}]})
    o = add(g["GUARD"], {"code": "SIDE", "name": "側邊護罩", "items": [{"document_id": x["guard"]["id"], "quantity_override": 2}]})
    v = {val["code"]: val["id"] for gr in o["groups"] for val in gr["values"]}
    ok(client.post(f"/api/option-values/{v['M15']}/rules", headers=eng, json={"kind": "requires", "target_value_id": v["GB90"],
                                                                               "note": "1.5 kW 扭力大"}), 201)
    o = ok(client.post(f"/api/option-values/{v['M075']}/rules", headers=eng, json={"kind": "excludes", "target_value_id": v["GB90"]}), 201)
    return g, v, o


def test_option_definitions(client, admin, make_user):
    eng = make_user("eng")
    viewer = make_user("view", role="viewer")
    x = setup_model(client, admin, eng)
    tid = x["top"]["id"]
    assert client.post(f"/api/documents/{tid}/option-groups", headers=viewer, json={"code": "A", "name": "a"}).status_code == 403
    assert client.post(f"/api/documents/{tid}/option-groups", headers=eng, json={"code": "a b", "name": "a"}).status_code == 422
    assert client.post(f"/api/documents/{tid}/option-groups", headers=eng, json={"code": "A", "name": "a", "mode": "x"}).status_code == 422
    g, v, o = define(client, eng, x)
    assert client.post(f"/api/documents/{tid}/option-groups", headers=eng, json={"code": "Motor", "name": "x"}).status_code == 409
    assert [gr["code"] for gr in o["groups"]] == ["MOTOR", "GEAR", "GUARD"] and o["defaults"] == [v["M075"]]
    motor = o["groups"][0]
    assert motor["mode_label"] == "單選" and motor["required"]
    m15 = motor["values"][1]
    assert m15["items"][0]["number"] == "RSH320AD00" and m15["rules"][0]["target"] == "減速機：GB-90"
    assert o["checks"] == []

    add = lambda gid, body: client.post(f"/api/option-groups/{gid}/values", headers=eng, json=body)  # noqa: E731
    assert add(g["MOTOR"], {"code": "M15", "name": "dup"}).status_code == 409
    assert add(g["MOTOR"], {"code": "M22", "name": "2.2", "items": [{"document_id": 1, "part_id": 1}]}).status_code == 422
    assert add(g["MOTOR"], {"code": "M22", "name": "2.2", "items": [{"part_id": x["gb"]["id"], "quantity_override": 0}]}).status_code == 422
    # 不在 BOM 的子件、共用子件、矛盾規則
    o = ok(add(g["MOTOR"], {"code": "M22", "name": "2.2 kW", "is_default": True,
                            "items": [{"part_id": x["mtr15"]["id"]}, {"document_id": x["m15"]["id"]}]}), 201)
    vals = {val["code"]: val for val in o["groups"][0]["values"]}
    assert vals["M22"]["is_default"] and not vals["M075"]["is_default"]  # 單選只有一個預設
    msgs = [c["message"] for c in o["checks"]]
    assert any("1.5 kW 和 2.2 kW 對應到同一個子件 RSH320AD00" in m for m in msgs)
    assert not any("MTR-150 不在" in m for m in msgs)  # 第二階也算在 BOM 裡
    ok(client.post(f"/api/option-values/{v['M15']}/rules", headers=eng, json={"kind": "excludes", "target_value_id": v["GB90"]}), 201)
    o = ok(client.get(f"/api/documents/{tid}/options", headers=eng))
    assert any(c["level"] == "error" and "同時需要又不能同時選" in c["message"] for c in o["checks"])
    rid = next(r["id"] for r in o["groups"][0]["values"][1]["rules"] if r["kind"] == "excludes")
    ok(client.delete(f"/api/option-rules/{rid}", headers=eng))
    assert client.post(f"/api/option-values/{v['M15']}/rules", headers=eng,
                       json={"kind": "requires", "target_value_id": v["GB90"]}).status_code == 409
    assert client.post(f"/api/option-values/{v['M15']}/rules", headers=eng,
                       json={"kind": "requires", "target_value_id": v["M075"]}).status_code == 422
    other = part(client, eng, "RSH999AA0000", "其他機種")
    og = ok(client.post(f"/api/documents/{other['id']}/option-groups", headers=eng, json={"code": "X", "name": "x"}), 201)["groups"][0]["id"]
    ov = ok(add(og, {"code": "X1", "name": "x1"}), 201)["groups"][0]["values"][0]["id"]
    assert client.post(f"/api/option-values/{v['M15']}/rules", headers=eng, json={"kind": "requires", "target_value_id": ov}).status_code == 422
    o = ok(client.put(f"/api/option-values/{vals['M22']['id']}", headers=eng, json={"items": [], "is_default": False, "name": "2.2kW"}))
    assert any("2.2kW」沒有對應子件" in c["message"] for c in o["checks"])
    o = ok(client.put(f"/api/option-groups/{g['GEAR']}", headers=eng, json={"name": "減速機型式", "required": False}))
    assert o["groups"][1]["name"] == "減速機型式"
    assert any("「驅動馬達」是必選但沒有預設" in c["message"] for c in o["checks"])
    ok(client.delete(f"/api/option-values/{vals['M22']['id']}", headers=eng))

    cands = ok(client.get(f"/api/documents/{tid}/options/candidates", headers=eng))
    byn = {c["number"]: c for c in cands}
    assert byn["RSH320AD00"]["mapped"] == ["驅動馬達：1.5 kW"] and byn["RSH320AB00"]["mapped"] == []
    assert byn["MTR-150"]["level"] == 2 and byn["GB-90"]["kind"] == "part"
    assert client.get(f"/api/documents/{x['guard']['id']}/options/candidates", headers=eng).status_code == 422

    audits = ok(client.get("/api/audit", headers=admin, params={"entity_type": "document", "entity_id": tid, "limit": 100}))
    actions = {a["action"] for a in (audits["items"] if isinstance(audits, dict) else audits)}
    assert {"option_group_create", "option_value_create", "option_rule_create", "option_rule_delete", "option_value_delete"} <= actions


def test_validate_preview_and_export(client, admin, make_user):
    eng = make_user("eng")
    x = setup_model(client, admin, eng)
    tid = x["top"]["id"]
    g, v, _ = define(client, eng, x)
    val = lambda values: ok(client.post(f"/api/documents/{tid}/options/validate", headers=eng, json={"values": values}))  # noqa: E731
    p = val(None)  # 預設值
    assert p["values"] == [v["M075"]] and p["errors"] == [] and p["text"] == "MOTOR=M075"
    st = {r["number"][:10]: r["status"] for r in p["lines"]}
    assert st == {"RSH320AB00": "kept", "BRG-6204ZZ": "kept", "RSH320AC00": "kept", "MTR-075": "kept", "RSH320AD00": "removed",
                  "MTR-150": "removed", "GB-90": "removed", "RSH320AE00": "removed"}
    assert p["counts"] == {"total": 8, "kept": 4, "removed": 4, "changed": 0}
    assert val([])["errors"] == ["「驅動馬達」必須選一個"]
    assert val([v["M075"], v["M15"], v["GB90"]])["errors"] == ["「驅動馬達」只能選一個（選了 0.75 kW、1.5 kW）",
                                                               "「驅動馬達：0.75 kW」和「減速機：GB-90」不能同時選"]
    assert val([v["M15"]])["errors"] == ["選了「驅動馬達：1.5 kW」需要「減速機：GB-90」（1.5 kW 扭力大）"]
    p = val("motor=m15; GEAR=GB90 ;GUARD=SIDE")
    assert p["errors"] == [] and sorted(p["values"]) == sorted([v["M15"], v["GB90"], v["SIDE"]])
    guard = next(r for r in p["lines"] if r["number"].startswith("RSH320AE"))
    assert guard["status"] == "changed" and guard["configured_quantity"] == 2 and guard["option"]
    assert p["counts"]["kept"] == 6
    assert client.post(f"/api/documents/{tid}/options/validate", headers=eng, json={"values": "MOTOR=X"}).status_code == 422
    assert client.post(f"/api/documents/{tid}/options/validate", headers=eng, json={"values": "NOPE=X"}).status_code == 422

    r = client.get(f"/api/documents/{tid}/options/bom.xlsx", headers=eng, params={"values": [v["M15"]]})
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["配置BOM", "配置", "規則錯誤"]
    nums = [wb["配置BOM"].cell(i, 3).value for i in range(2, wb["配置BOM"].max_row + 1)]
    assert "RSH320AD0000" in "".join(nums) and not any(n.startswith("RSH320AC") for n in nums)


def test_machines_with_options(client, admin, make_user):
    eng = make_user("eng")
    x = setup_model(client, admin, eng)
    tid = x["top"]["id"]
    g, v, _ = define(client, eng, x)
    mk = lambda serial, **kw: client.post("/api/machines", headers=eng, json={  # noqa: E731
        "serial": serial, "model_document_id": tid, "status": "shipped", "customer": "大成機械", **kw})
    r = mk("M-1", options=[v["M15"]])
    assert r.status_code == 422 and "需要「減速機：GB-90」" in r.json()["detail"]
    m1 = ok(mk("M-1", options="MOTOR=M15;GEAR=GB90;GUARD=SIDE"), 201)
    nums = {ln["number"][:10]: ln for ln in m1["lines"]}
    assert set(nums) == {"RSH320AA00", "RSH320AB00", "BRG-6204ZZ", "RSH320AD00", "MTR-150", "GB-90", "RSH320AE00"}
    assert nums["RSH320AE00"]["total_quantity"] == 2 and nums["BRG-6204ZZ"]["total_quantity"] == 4
    assert m1["options_text"] == "MOTOR=M15;GEAR=GB90;GUARD=SIDE" and m1["options_label"] == "1.5 kW、GB-90、側邊護罩"
    m2 = ok(mk("M-2"), 201)  # 沒給配置 → 預設 0.75 kW
    nums2 = {ln["number"][:10] for ln in m2["lines"]}
    assert "RSH320AC00" in nums2 and "MTR-075" in nums2 and not {"RSH320AD00", "GB-90", "RSH320AE00"} & nums2
    assert m2["options_text"] == "MOTOR=M075"

    # 清單篩選、刪除被用到的選項
    items = ok(client.get("/api/machines", headers=eng, params={"option_value_id": v["M15"]}))["items"]
    assert [i["serial"] for i in items] == ["M-1"]
    r = client.delete(f"/api/option-values/{v['M15']}", headers=eng)
    assert r.status_code == 409 and "M-1" in r.json()["detail"]
    assert client.delete(f"/api/option-groups/{g['GUARD']}", headers=eng).status_code == 409
    o = ok(client.get(f"/api/documents/{tid}/options", headers=eng))
    assert o["groups"][0]["values"][1]["usage"] == {"shipped": 1, "building": 0, "total": 1}

    # P47 備品、P46 停產只算有裝的機台
    ok(client.post(f"/api/documents/{tid}/spares", headers=eng, json={"part_id": x["mtr15"]["id"], "category": "critical"}), 201)
    sp1 = ok(client.get(f"/api/machines/{m1['id']}/spares", headers=eng))
    sp2 = ok(client.get(f"/api/machines/{m2['id']}/spares", headers=eng))
    assert [ln["number"] for ln in sp1["lines"]] == ["MTR-150"] and sp2["lines"] == [] and sp2["unused"][0]["number"] == "MTR-150"
    eol = ok(client.get(f"/api/parts/{x['mtr15']['id']}/eol", headers=eng))
    assert eol["impact"]["counts"]["machines"] == 1

    # 修改已凍結機台的配置
    body = {"options": "MOTOR=M075", "reason": ""}
    assert client.put(f"/api/machines/{m1['id']}/options", headers=eng, json=body).status_code == 403
    assert client.put(f"/api/machines/{m1['id']}/options", headers=admin, json=body).status_code == 422
    assert client.put(f"/api/machines/{m1['id']}/options", headers=admin,
                      json={"options": "MOTOR=M075;GEAR=GB90", "reason": "x"}).status_code == 422  # 規則
    d = ok(client.put(f"/api/machines/{m1['id']}/options", headers=admin, json={"options": "MOTOR=M075", "reason": "客戶改小馬達"}))
    nums = {ln["number"][:10] for ln in d["lines"]}
    assert "MTR-075" in nums and "MTR-150" not in nums and d["options_text"] == "MOTOR=M075"
    # 一般修改不動配置
    ok(client.put(f"/api/machines/{m1['id']}", headers=eng, json={"site": "台中廠"}))
    audits = ok(client.get("/api/audit", headers=admin, params={"entity_type": "machine", "entity_id": m1["id"], "limit": 50}))
    rows = audits["items"] if isinstance(audits, dict) else audits
    opt = next(a for a in rows if a["action"] == "machine_options")
    assert opt["detail"]["before"] == "MOTOR=M15;GEAR=GB90;GUARD=SIDE" and opt["detail"]["reason"] == "客戶改小馬達"

    # Excel 匯入與 ERP
    data = xlsx([["序號", "機種圖號", "客戶", "狀態", "選配"],
                 ["M-3", "RSH320AA00", "宏達工業", "組裝中", "MOTOR=M15;GEAR=GB90"],
                 ["M-4", "RSH320AA00", "宏達工業", "組裝中", "MOTOR=M15"],
                 ["M-2", "RSH320AA00", "大成機械", "已出貨", "MOTOR=M15;GEAR=GB90"]])
    files = {"file": ("m.xlsx", data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
    p = ok(client.post("/api/machines/import", headers=eng, files=files, data={"commit": "false"}))
    rows = {r["serial"]: r for r in p["rows"]}
    assert rows["M-3"]["action"] == "create" and rows["M-3"]["options"] == "MOTOR=M15;GEAR=GB90"
    assert rows["M-4"]["action"] == "error" and "需要" in rows["M-4"]["errors"][0]
    assert rows["M-2"]["action"] == "error" and "不能從 Excel 修改配置" in rows["M-2"]["errors"][0]
    key = client.post("/api/api-keys", headers=admin, json={"name": "ERP"}).json()["key"]
    e = ok(client.put("/api/erp/machines/M-9", headers={"X-API-Key": key},
                      json={"model_number": "RSH320AA00", "status": "shipped", "options": "MOTOR=M15;GEAR=GB90"}), 201)
    assert e["options_text"] == "MOTOR=M15;GEAR=GB90"
    assert e["options"][0] == {"group": "MOTOR", "group_name": "驅動馬達", "code": "M15", "name": "1.5 kW"}
    assert any(c["number"].startswith("MTR-150") for c in e["config"])
    r = client.get("/api/machines/export.xlsx", headers=eng)
    ws = load_workbook(io.BytesIO(r.content)).active
    assert ws.cell(1, 14).value == "選配"


def test_migration_downgrade(client, admin, make_user):
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    eng = make_user("eng")
    x = setup_model(client, admin, eng)
    define(client, eng, x)
    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0040")
    insp = inspect(engine)
    assert "option_groups" not in insp.get_table_names() and "options" not in {c["name"] for c in insp.get_columns("machines")}
    command.upgrade(cfg, "head")
    assert "option_rules" in inspect(engine).get_table_names()

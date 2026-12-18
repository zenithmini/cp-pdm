"""P58：標準件規格化。"""

import pytest

from app.services import std_parts

BEARING = {"type": "ball", "c": 13.5, "fr": 1000, "fa": 0, "x": 1, "y": 0, "rpm": 1500, "reliability": "90", "hours": 20000}
SEAL = {"d": 40, "bore": 62, "width": 8, "rpm": 3000, "type": "TC", "lip": "NBR", "temp": 80, "pressure": 0, "ra": 0.4, "hrc": 45,
        "runout": 0.1}
KEY = {"d": 30, "length": 40, "torque": 100, "end": "flat", "hub": "steel", "key_yield": 345}


@pytest.fixture
def eng(make_user):
    return make_user("eng")


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json()


def classes(client, admin):
    rows = ok(client.post("/api/std-parts/builtin", headers=admin, json={}))
    return {c["code"]: c for c in rows}


def part(client, headers, number, **kw):
    return client.post("/api/parts", headers=headers, json={"part_number": number, "name": kw.pop("name", number), **kw})


def test_builtin_and_merge(client, admin, eng):
    assert client.post("/api/std-parts/builtin", headers=eng, json={}).status_code == 403
    # 先有同名分類：合併欄位、不覆蓋已有的說明
    ok(client.post("/api/part-classes", headers=admin, json={"name": "油封", "description": "公司油封", "spec_fields": [
        {"key": "maker", "label": "廠牌", "type": "text"}]}), 201)
    cs = classes(client, admin)
    assert set(cs) == set(std_parts.BUILTIN_BY_CODE)
    seal = cs["OSEAL"]
    assert seal["description"] == "公司油封" and [f["key"] for f in seal["spec_fields"]][:2] == ["maker", "type"]
    assert seal["is_builtin"] and seal["model_template"] == "{type}{d}x{D}x{b}"
    # 再載一次不會重複
    again = classes(client, admin)
    assert again["BRG"]["id"] == cs["BRG"]["id"]
    info = ok(client.get("/api/std-parts/builtin", headers=eng))["items"]
    assert all(i["exists"] for i in info)
    assert client.post("/api/std-parts/builtin", headers=admin, json={"codes": ["NOPE"]}).status_code == 422


def test_template_and_class_validation(client, admin):
    cs = classes(client, admin)
    brg = cs["BRG"]
    base = {k: brg[k] for k in ("name", "description", "spec_fields", "code", "name_template", "model_template", "keywords")}
    r = client.put(f"/api/part-classes/{brg['id']}", headers=admin, json={**base, "name_template": "軸承 {nope}"})
    assert r.status_code == 422 and "nope" in r.text
    r = client.put(f"/api/part-classes/{brg['id']}", headers=admin, json={**base, "parse_patterns": ["(?P<x>\\d+)"]})
    assert r.status_code == 422
    r = client.put(f"/api/part-classes/{brg['id']}", headers=admin, json={**base, "parse_patterns": ["no group"]})
    assert r.status_code == 422
    r = client.put(f"/api/part-classes/{brg['id']}", headers=admin, json={**base, "series": {"values": {"d": ["abc"]}}})
    assert r.status_code == 422
    # 沒送 series 時保留原本的尺寸組合
    out = ok(client.put(f"/api/part-classes/{brg['id']}", headers=admin, json={**base, "keywords": "軸承,bearing"}))
    assert out["keywords"] == "軸承,bearing" and len(out["series"]["rows"]) == 39
    # 自訂分類：系列值與命名
    pc = ok(client.post("/api/part-classes", headers=admin, json={
        "name": "墊圈", "code": "washer", "spec_fields": [{"key": "d", "label": "內徑", "type": "number", "required": True}],
        "name_template": "平墊圈 M{d}", "series": {"values": {"d": [3, 4, 5, "6"]}}}), 201)
    assert pc["code"] == "WASHER" and pc["series"] == {"values": {"d": [3.0, 4.0, 5.0, 6.0]}}
    assert pc["spec_fields"][0]["required"] is True

    assert std_parts.render_template("{series}{d:bore}{seal|OPEN=,ZZ=ZZ,2RS=-2RS}", {"series": "62", "d": 25, "seal": "2RS"}) == \
        ("6205-2RS", [])
    assert std_parts.render_template("{series}{d:bore}", {"series": "60", "d": 12})[0] == "6001"
    assert std_parts.render_template("x{a}", {})[1] == ["a"]
    assert std_parts.bore_code(8) == "/8" and std_parts.bore_code(100) == "20"


def test_check_and_enforce(client, admin, eng):
    cs = classes(client, admin)
    brg = cs["BRG"]
    good = {"series": "62", "d": 25, "D": 52, "B": 15, "seal": "2RS"}
    chk = ok(client.post("/api/std-parts/check", headers=eng, json={"part_class_id": brg["id"], "specs": good, "name": "6205"}))
    assert chk["standard"] and chk["name"] == "深溝滾珠軸承 6205-2RS" and chk["model"] == "6205-2RS"
    assert chk["warnings"] and "建議" in chk["warnings"][0]["msg"]
    p = ok(part(client, eng, "BRG-6205", name=chk["name"], model_no=chk["model"], part_class_id=brg["id"], specs=good), 201)
    assert p["std_status"] == "standard"

    bad = {**good, "D": 55}
    chk = ok(client.post("/api/std-parts/check", headers=eng, json={"part_class_id": brg["id"], "specs": bad}))
    assert not chk["standard"] and "不在標準尺寸組合表" in chk["issues"][0]["msg"]
    r = part(client, eng, "BRG-X", part_class_id=brg["id"], specs=bad)
    assert r.status_code == 422 and "非標準原因" in r.text
    p2 = ok(part(client, eng, "BRG-X", part_class_id=brg["id"], specs=bad, std_reason="客戶指定外徑"), 201)
    assert p2["std_status"] == "nonstandard" and p2["std_reason"] == "客戶指定外徑"
    # 改回標準尺寸：狀態更新、原因清空
    p2 = ok(client.patch(f"/api/parts/{p2['id']}", headers=eng, json={"specs": good}))
    assert p2["std_status"] == "standard" and p2["std_reason"] == ""
    # 缺必要欄位也是非標準
    r = part(client, eng, "BRG-Y", part_class_id=brg["id"], specs={"series": "62"})
    assert r.status_code == 422 and "缺少" in r.text
    # 螺栓長度不在系列
    scr = cs["SCREW"]
    assert part(client, eng, "SC-1", part_class_id=scr["id"], specs={"size": "M8", "L": 23, "grade": "12.9"}).status_code == 422

    # 沒有標準設定的分類、沒有分類：未檢查
    plain = ok(client.post("/api/part-classes", headers=admin, json={"name": "雜項", "spec_fields": []}), 201)
    assert ok(part(client, eng, "MISC-1", part_class_id=plain["id"]), 201)["std_status"] == "unchecked"
    assert ok(part(client, eng, "MISC-2"), 201)["std_status"] == "unchecked"

    # block：只有管理員能建立非標準件
    assert client.put("/api/std-parts/config", headers=eng, json={"on_nonstandard": "block"}).status_code == 403
    assert client.put("/api/std-parts/config", headers=admin, json={"on_nonstandard": "x"}).status_code == 422
    ok(client.put("/api/std-parts/config", headers=admin, json={"on_nonstandard": "block", "require_reason": True}))
    r = part(client, eng, "BRG-Z", part_class_id=brg["id"], specs=bad, std_reason="試作")
    assert r.status_code == 422 and "只有管理員" in r.text
    ok(part(client, admin, "BRG-Z", part_class_id=brg["id"], specs=bad, std_reason="試作"), 201)
    assert ok(client.get("/api/std-parts/config", headers=eng))["on_nonstandard"] == "block"

    st = ok(client.get("/api/std-parts/stats", headers=eng))
    assert st["total"]["standard"] == 2 and st["total"]["nonstandard"] == 1
    assert st["nonstandard"][0]["part_number"] == "BRG-Z"
    row = next(c for c in st["classes"] if c["class_name"] == "深溝滾珠軸承")
    assert row["standard"] == 2 and row["nonstandard"] == 1 and row["rate"] == 66.7


def test_parse():
    from app.models import PartClass

    def pc(code):
        b = std_parts.BUILTIN_BY_CODE[code]
        return PartClass(name=b["name"], code=code, spec_fields=b["spec_fields"], series=b["series"], parse_patterns=[],
                         keywords=b["keywords"], name_template=b["name_template"], model_template=b["model_template"])

    assert std_parts.parse(pc("BRG"), "NSK 6205DDU") == {"series": "62", "d": 25.0, "seal": "2RS", "D": 52.0, "B": 15.0}
    assert std_parts.parse(pc("BRG"), "軸承 6001ZZ") == {"series": "60", "d": 12.0, "seal": "ZZ", "D": 28.0, "B": 8.0}
    assert std_parts.parse(pc("BRG"), "6304")["seal"] == "OPEN"
    assert std_parts.parse(pc("SCREW"), "內六角 M8*20-12.9") == {"size": "M8", "L": 20.0, "grade": "12.9"}
    assert std_parts.parse(pc("SCREW"), "M10x30 10.9 黑")["grade"] == "10.9"
    assert std_parts.parse(pc("OSEAL"), "TC 30x47x7 NBR") == {"type": "TC", "d": 30.0, "D": 47.0, "b": 7.0, "lip": "NBR"}
    assert std_parts.parse(pc("ORING"), "O-ring G35 FKM Hs90") == {"size": "G35", "material": "FKM", "hardness": "90"}
    assert std_parts.parse(pc("KEY"), "平行鍵 8x7x40") == {"b": 8.0, "h": 7.0, "L": 40.0}
    assert std_parts.parse(pc("LOCKNUT"), "鎖緊螺帽 M25X1.5") == {"thread": "M25x1.5"}
    custom = pc("PIN")
    custom.parse_patterns = [r"銷\s*(?P<d>\d+)\s*長\s*(?P<L>\d+)"]
    assert std_parts.parse(custom, "定位銷 6 長 20") == {"d": 6.0, "L": 20.0}
    cls = [pc("BRG"), pc("SCREW"), pc("OSEAL")]
    assert std_parts.guess_class(cls, "油封 TC40x62x8").code == "OSEAL"
    assert std_parts.guess_class(cls, "不明零件") is None


def test_cleanup(client, admin, eng):
    cs = classes(client, admin)
    a = ok(part(client, eng, "OLD-1", name="深溝滾珠軸承 6205ZZ", model_no="6205ZZ"), 201)  # 沒分類
    b = ok(part(client, eng, "OLD-2", name="內六角螺栓", model_no="M8x20 12.9", part_class_id=cs["SCREW"]["id"],
                specs={"size": "M8"}, std_reason="舊資料"), 201)  # 規格空白
    c = ok(part(client, eng, "OLD-3", name="油封 TC 40x62x8", part_class_id=cs["OSEAL"]["id"],
                specs={"type": "TC", "d": 45, "D": 62, "b": 8, "lip": "NBR"}, std_reason="舊資料"), 201)  # 規格與文字不一致
    ok(part(client, eng, "OK-1", name="雜項"), 201)
    assert client.get("/api/std-parts/cleanup", headers=eng).status_code == 403
    rows = {r["part_number"]: r for r in ok(client.get("/api/std-parts/cleanup", headers=admin))["items"]}
    assert set(rows) == {"OLD-1", "OLD-2", "OLD-3"}
    r1 = rows["OLD-1"]
    assert r1["class_suggest"]["name"] == "深溝滾珠軸承" and r1["specs_suggest"]["d"] == 25 and r1["name_suggest"] == "" \
        and r1["std_after"] == "standard" and "沒有分類" in r1["problems"]
    r2 = rows["OLD-2"]
    assert {x["key"] for x in r2["changes"]} == {"L", "grade"} and r2["name_suggest"] == "內六角螺栓 M8x20-12.9" and r2["model_suggest"] == "M8x20"
    assert rows["OLD-3"]["conflicts"][0]["key"] == "d" and rows["OLD-3"]["changes"] == []
    only = ok(client.get("/api/std-parts/cleanup", headers=admin, params={"problem": "規格與品名或型號不一致"}))["items"]
    assert [r["part_number"] for r in only] == ["OLD-3"]

    body = {"items": [{"part_id": a["id"]}, {"part_id": b["id"], "rename": False}]}
    res = ok(client.post("/api/std-parts/cleanup/apply", headers=admin, json=body))
    assert res["updated"] == 2
    pa = ok(client.get(f"/api/parts/{a['id']}", headers=eng))
    assert pa["part_class"]["code"] == "BRG" and pa["specs"]["D"] == 52 and pa["std_status"] == "standard"
    pb = ok(client.get(f"/api/parts/{b['id']}", headers=eng))
    assert pb["name"] == "內六角螺栓" and pb["specs"] == {"size": "M8", "L": 20, "grade": "12.9"} and pb["std_status"] == "standard"
    left = {r["part_number"]: r for r in ok(client.get("/api/std-parts/cleanup", headers=admin))["items"]}
    assert list(left) == ["OLD-2", "OLD-3"] and left["OLD-2"]["problems"] == ["品名或型號不符命名規則"]  # 沒選重新命名
    logs = ok(client.get("/api/audit", headers=admin, params={"action": "std_cleanup"}))
    assert (logs["total"] if isinstance(logs, dict) else len(logs)) >= 2
    assert c["std_status"] == "standard"  # 45×62×8 也在常用尺寸表，只是與品名不一致


def test_calc_find_parts(client, admin, eng):
    cs = classes(client, admin)
    brg = cs["BRG"]["id"]
    spec = {"series": "62", "D": 52, "B": 15, "seal": "ZZ"}
    small = ok(part(client, eng, "B-6005", part_class_id=brg, specs={"series": "60", "d": 25, "D": 47, "B": 12, "seal": "ZZ", "Cr": 10.1}), 201)
    norm = ok(part(client, eng, "B-6205", part_class_id=brg, specs={**spec, "d": 25, "Cr": 14.0}), 201)
    pref = ok(part(client, eng, "B-6205P", part_class_id=brg, specs={**spec, "d": 25, "Cr": 14.0}), 201)
    rest = ok(part(client, eng, "B-6305", part_class_id=brg, specs={"series": "63", "d": 25, "D": 62, "B": 17, "seal": "ZZ", "Cr": 20.6}), 201)
    ok(client.put(f"/api/parts/{pref['id']}/preference", headers=admin, json={"preference": "preferred"}))
    ok(client.put(f"/api/parts/{rest['id']}/preference", headers=admin, json={"preference": "restricted", "note": "停用",
                                                                                 "alt_number": "B-6205P"}))
    run = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "bearing", "title": "C 軸支撐軸承", "inputs": BEARING}))
    res = ok(client.get(f"/api/mech-calc/runs/{run['id']}/parts", headers=eng))
    assert res["supported"] and res["criteria"][0]["key"] == "Cr" and 12.1 < res["criteria"][0]["value"] < 12.2
    nums = [i["part_number"] for i in res["items"]]
    assert nums == ["B-6205P", "B-6205", "B-6305"] and small["part_number"] not in nums
    assert res["items"][-1]["warnings"] and "B-6205P" in res["items"][-1]["warnings"][0]
    out = ok(client.post(f"/api/mech-calc/runs/{run['id']}/parts/{pref['id']}/use", headers=eng))
    assert out["part"]["part_number"] == "B-6205P"
    res = ok(client.get(f"/api/mech-calc/runs/{run['id']}/parts", headers=eng))
    assert res["items"][0]["selected"] and any(c["key"] == "d" for c in res["criteria"])
    assert norm["std_status"] == "standard"

    # 沒有候選：預填新外購件
    seal = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "oil_seal", "inputs": SEAL}))
    res = ok(client.get(f"/api/mech-calc/runs/{seal['id']}/parts", headers=eng))
    assert res["items"] == []
    pf = res["prefill"]
    assert pf["class_name"] == "油封" and pf["specs"] == {"d": 40, "D": 62, "b": 8, "type": "TC", "lip": "NBR"}
    assert pf["name"] == "油封 TC40x62x8 NBR" and pf["model_no"] == "TC40x62x8"
    created = ok(part(client, eng, "OS-40", name=pf["name"], model_no=pf["model_no"], part_class_id=pf["part_class_id"], specs=pf["specs"]), 201)
    assert created["std_status"] == "standard"
    assert [i["part_number"] for i in ok(client.get(f"/api/mech-calc/runs/{seal['id']}/parts", headers=eng))["items"]] == ["OS-40"]

    key = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "key", "inputs": KEY}))
    res = ok(client.get(f"/api/mech-calc/runs/{key['id']}/parts", headers=eng))
    assert [(c["key"], c["value"]) for c in res["criteria"][:2]] == [("b", 8), ("h", 7)] and res["prefill"]["specs"]["L"] == 40

    spring = ok(client.post("/api/mech-calc/runs", headers=eng, json={"tool": "spring", "inputs": {
        "wire": 2, "mean_d": 16, "turns": 8, "free_length": 50, "f1": 20, "f2": 50, "tensile_strength": 1720, "shear_modulus": 78.5}}))
    assert ok(client.get(f"/api/mech-calc/runs/{spring['id']}/parts", headers=eng))["supported"] is False
    assert client.post(f"/api/mech-calc/runs/{run['id']}/parts/99999/use", headers=eng).status_code == 404


def test_migration_downgrade(client, admin):
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0049")
    assert "std_status" not in {c["name"] for c in inspect(engine).get_columns("purchased_parts")}
    command.upgrade(cfg, "head")
    assert {"std_status", "std_reason"} <= {c["name"] for c in inspect(engine).get_columns("purchased_parts")}
    assert "name_template" in {c["name"] for c in inspect(engine).get_columns("part_classes")}
    assert len(classes(client, admin)) == len(std_parts.BUILTIN)

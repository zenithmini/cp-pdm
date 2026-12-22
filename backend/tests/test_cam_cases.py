"""P87：滾齒凸輪設計案例庫。"""

import io

from openpyxl import Workbook, load_workbook
from sqlalchemy import select

from app.db import SessionLocal, engine
from app.models import (
    CamCase,
    ChangeNotice,
    ChangeNoticeItem,
    Document,
    FieldReport,
    Lesson,
    Machine,
    PrototypeBuild,
    PrototypeIssue,
    PurchasedPart,
    QualityIssue,
    User,
)
from app.services.mech_calc import TOOLS
from app.tools import perf_bench
from tests.p3_helpers import upload

C = "/api/cam-cases"


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json() if r.content else None


def uid():
    with SessionLocal() as db:
        return db.scalar(select(User.id).where(User.username == "admin"))


def run(client, headers, tool, **over):
    inputs = {f["key"]: f["default"] for f in TOOLS[tool]["fields"] if f.get("default") is not None}
    inputs.update(over)
    return ok(client.post("/api/mech-calc/runs", headers=headers, json={"tool": tool, "inputs": inputs, "title": tool}))


def case(client, headers, **body):
    return ok(client.post(C, headers=headers, json={"title": "案例", **body}), 201)


def test_crud_from_runs_and_calc_query(client, admin, make_user):
    viewer = make_user("view", role="viewer")
    eng = make_user("eng")
    lead = run(client, eng, "cam_lead", z=24, starts=1, turret_r=80, center=150, roller_d=30, roller_w=14, wrap=60)
    rc = run(client, eng, "roller_cam", z=24, starts=1, turret_r=80, preload=800, torque=250, torque_max=600)
    iso = run(client, eng, "iso230")
    budget = run(client, eng, "index_budget")
    other = run(client, eng, "bolt")

    # 從計算紀錄帶入：建議值與來源，不在清單內的工具略過
    s = ok(client.post(f"{C}/from-runs", headers=viewer, json={"run_ids": [lead["id"], rc["id"], budget["id"], iso["id"], other["id"]]}))
    v = s["values"]
    assert v["cam_type"] == "lead" and (v["z"], v["starts"], v["center"], v["turret_r"], v["wrap"]) == (24, 1, 150, 80, 60)
    assert v["preload"] == 800 and v["t_max"] == 600 and v["ratio"] == 24 and v["max_rpm"] > 0
    assert v["pressure_max"] > 0 and v["acc_design"] > 0 and v["acc_measured"] > 0 and v["repeat_measured"] > 0
    assert s["sources"]["acc_measured"]["number"] == iso["number"] and s["skipped"] == [other["number"]]
    assert {x["ref_id"] for x in s["links"]} == {lead["id"], rc["id"], budget["id"], iso["id"]}
    assert client.post(f"{C}/from-runs", headers=viewer, json={"run_ids": [99999]}).status_code == 404

    # 新增：權限、欄位檢查
    body = {"title": "RT-320 C 軸滾齒凸輪", **v, "preload_note": "偏心軸調整中心距", "cam_material": "SCM440", "links": s["links"]}
    assert client.post(C, headers=viewer, json=body).status_code == 403
    for bad, msg in (({"z": 2.5}, "正整數"), ({"center": 70}, "中心距"), ({"acc_measured": -1}, "負數"), ({"cam_type": "worm"}, "cam_type"),
                     ({"title": " "}, "名稱"), ({"links": [{"kind": "calc", "ref_id": 99999}]}, "找不到")):
        r = client.post(C, headers=eng, json={**body, **bad})
        assert r.status_code == 422 and msg in r.text, (bad, r.text)
    c = ok(client.post(C, headers=eng, json=body), 201)
    assert c["number"] == "CC-0001" and c["z"] == 24 and len(c["links"]) == 4 and c["links"][0]["tool"] == "cam_lead"
    assert c["acc_over"] is (v["acc_measured"] > v["acc_design"])

    d = ok(client.get(f"{C}/{c['id']}", headers=viewer))
    assert d["calc_query"].startswith("tool=cam_lead&z=24&starts=1&turret_r=80&center=150")
    # 修改、連結圖面
    doc = upload(client, eng, "RSH320CM0100", "滾齒凸輪", doc_type="drawing_2d")
    d = ok(client.put(f"{C}/{c['id']}", headers=eng, json={"verdict": "good", "acc_measured": 8.5,
                                                           "links": [*s["links"], {"kind": "document", "ref_id": doc["id"], "role": "cam"}]}))
    assert d["verdict_label"] == "良好" and d["acc_measured"] == 8.5 and d["links"][-1]["role_label"] == "凸輪圖"
    assert client.put(f"{C}/{c['id']}", headers=viewer, json={"verdict": "issue"}).status_code == 403
    idx = ok(client.post(C, headers=eng, json={"title": "分割器", "cam_type": "index", "stops": 8, "theta_h": 120, "turret_r": 60,
                                              "center": 110, "curve": "ms"}), 201)
    assert ok(client.get(f"{C}/{idx['id']}", headers=viewer))["calc_query"] == "tool=cam_index&stops=8&theta_h=120&turret_r=60&center=110&curve=ms"
    assert [x["number"] for x in ok(client.get(C, headers=viewer, params={"cam_type": "index"}))] == ["CC-0002"]
    assert [x["number"] for x in ok(client.get(C, headers=viewer, params={"q": "偏心軸"}))] == ["CC-0001"]
    assert client.delete(f"{C}/{idx['id']}", headers=viewer).status_code == 403
    ok(client.delete(f"{C}/{idx['id']}", headers=eng), 204)
    assert client.get(f"{C}/{idx['id']}", headers=viewer).status_code == 404


def test_related_issues_and_counts(client, admin, make_user):
    eng = make_user("eng")
    model = upload(client, eng, "RT320AB0000", "RT-320 轉台", doc_type="model_3d")
    cam_doc = upload(client, eng, "RT320CM0100", "滾齒凸輪", doc_type="drawing_2d")
    other = upload(client, eng, "RT320XX0100", "無關零件", doc_type="drawing_2d")
    u = uid()
    with SessionLocal() as db:
        m = Machine(serial="M-2027-001", model_document_id=model["id"], status="shipped")
        db.add(m)
        db.flush()
        db.add_all([
            QualityIssue(number="QI-1", title="凸輪面剝離", document_id=cam_doc["id"], status="analysis", created_by_id=u),
            QualityIssue(number="QI-2", title="客戶端異音", machine_id=m.id, status="closed", created_by_id=u),
            QualityIssue(number="QI-3", title="已取消", document_id=cam_doc["id"], status="cancelled", created_by_id=u),
            QualityIssue(number="QI-4", title="無關", document_id=other["id"], status="open", created_by_id=u),
        ])
        cam = db.get(Document, cam_doc["id"])
        db.add(FieldReport(number="FR-1", document_id=cam.id, version_id=cam.versions[-1].id, track_token="t-fr-1", category="other",
                           description="分度偏差", reporter_name="現場", status="open"))
        b = PrototypeBuild(code="PB-1", name="一號機", created_by_id=u)
        db.add(b)
        db.flush()
        db.add(PrototypeIssue(number="PI-1", build_id=b.id, title="轉塔滾子卡死", document_id=cam.id, status="open", created_by_id=u))
        les = Lesson(number="LL-1", title="凸輪預壓調整", created_by_id=u)
        les.documents = [cam]
        db.add(les)
        ecn = ChangeNotice(number="ECN-1", title="凸輪面改滲碳", created_by_id=u)
        db.add(ecn)
        db.flush()
        db.add(ChangeNoticeItem(ecn_id=ecn.id, document_id=cam.id))
        db.commit()
    c = case(client, eng, title="RT-320", center=150, turret_r=80, z=24, model_document_id=model["id"],
             links=[{"kind": "document", "ref_id": cam_doc["id"], "role": "cam"}])
    case(client, eng, title="沒有連結", center=150, turret_r=80, z=24)
    r = ok(client.get(f"{C}/{c['id']}/related", headers=eng))
    g = {x["type"]: x for x in r["groups"]}
    assert [x["number"] for x in g["quality"]["items"]] == ["QI-1", "QI-2"] and g["quality"]["open"] == 1
    assert g["field"]["total"] == 1 and g["lesson"]["total"] == 1 and g["ecn"]["items"][0]["number"] == "ECN-1"
    assert g["proto"]["total"] == 1
    rows = {x["number"]: x for x in ok(client.get(C, headers=eng))}
    assert rows["CC-0001"]["issues"] == {"total": 4, "open": 3}
    assert rows["CC-0002"]["issues"] == {"total": 0, "open": 0}

    # 清單查詢數固定
    qc = perf_bench.QueryCounter(engine)
    try:
        with qc.capture():
            ok(client.get(C, headers=eng))
        n1 = len(qc.items)
        for i in range(8):
            case(client, eng, title=f"批次 {i}", center=150 + i, turret_r=80, z=24, model_document_id=model["id"],
                 links=[{"kind": "document", "ref_id": cam_doc["id"], "role": "cam"}])
        qc.items.clear()
        with qc.capture():
            assert len(ok(client.get(C, headers=eng))) == 10
        assert len(qc.items) <= n1
    finally:
        qc.close()


def test_similar_compare_ranges_and_excel(client, admin, make_user):
    viewer = make_user("view", role="viewer")
    eng = make_user("eng")
    a = case(client, eng, title="RT-320", center=150, turret_r=80, z=24, roller_d=30, wrap=60, preload=800, verdict="good",
             acc_design=12, acc_measured=8)
    b = case(client, eng, title="RT-400", center=190, turret_r=105, z=30, roller_d=36, wrap=60, verdict="issue", summary="凸輪面剝離")
    case(client, eng, title="RT-250", center=120, turret_r=62, z=20, roller_d=26)
    d = case(client, eng, title="分割器 8 等分", cam_type="index", center=150, turret_r=80, stops=24, roller_d=30)
    case(client, eng, title="只有名稱")

    s = ok(client.post(f"{C}/similar", headers=viewer, json={"cam_type": "lead", "center": 152, "turret_r": 80, "z": 24}))
    nums = [x["number"] for x in s["results"]]
    assert nums[0] == a["number"] and "CC-0005" not in nums
    first = s["results"][0]
    assert first["similarity"] > 0.95 and {x["key"] for x in first["diffs"]} == {"center", "turret_r", "count"}
    dd = {x["number"]: x["similarity"] for x in s["results"]}
    assert dd[d["number"]] < dd[a["number"]] and abs(dd[d["number"]] - round(dd[a["number"]] * 0.7, 2)) <= 0.01
    assert d["number"] not in [x["number"] for x in ok(client.post(f"{C}/similar", headers=viewer, params={"same_type": True},
                                                                    json={"center": 152, "turret_r": 80, "z": 24}))["results"]]
    assert client.post(f"{C}/similar", headers=viewer, json={"center": 150}).status_code == 422
    r = ok(client.get(f"{C}/{a['id']}/similar", headers=viewer))
    assert a["number"] not in [x["number"] for x in r["results"]] and r["results"][0]["number"] == b["number"]  # 分度凸輪打 7 折後排後面
    assert ok(client.get(f"{C}/5/similar", headers=viewer))["results"] == []

    cmp_ = ok(client.get(f"{C}/compare", headers=viewer, params={"ids": f"{a['id']},{b['id']}"}))
    rows = {x["key"]: x for x in cmp_["rows"]}
    assert rows["center"]["values"] == [150, 190] and rows["center"]["differs"] and not rows["wrap"]["differs"]
    assert rows["verdict"]["values"] == ["良好", "有問題"]
    assert client.get(f"{C}/compare", headers=viewer, params={"ids": str(a["id"])}).status_code == 422
    ws = load_workbook(io.BytesIO(client.get(f"{C}/compare.xlsx", headers=viewer, params={"ids": f"{a['id']},{b['id']}"}).content)).active
    assert ws.cell(1, 3).value.startswith("CC-0001")

    rg = {x["cam_type"]: x for x in ok(client.get(f"{C}/ranges", headers=viewer))}
    p = {x["key"]: x for x in rg["lead"]["params"]}
    assert rg["lead"]["count"] == 4 and rg["lead"]["good"] == 1 and rg["lead"]["issue"] == 1
    assert (p["center"]["min"], p["center"]["max"], p["center"]["median"], p["center"]["n"]) == (120, 190, 150, 3)

    # 匯出 → 改 → 匯入（更新一筆、新增一筆、對應失敗回報）
    with SessionLocal() as db:
        db.add(PurchasedPart(part_number="CF-30", name="凸輪從動件 30", created_by_id=uid()))
        db.commit()
    ws = load_workbook(io.BytesIO(client.get(f"{C}/export.xlsx", headers=viewer).content)).active
    head = [c.value for c in ws[1]]
    assert head[:3] == ["編號", "名稱", "型式"] and "中心距 C（mm）" in head and ws.max_row == 6
    wb = Workbook()
    wb.active.append(head)
    row1 = [None] * len(head)
    row1[head.index("編號")], row1[head.index("名稱")], row1[head.index("判定")] = "CC-0003", "RT-250 改", "有問題"
    row1[head.index("中心距 C（mm）")], row1[head.index("滾子料號")] = 121, "CF-30"
    row2 = [None] * len(head)
    row2[head.index("名稱")], row2[head.index("型式")], row2[head.index("機種圖號")] = "舊機 RT-200", "分度", "XX999"
    row2[head.index("分度數 N（等分）")] = 6
    wb.active.append(row1)
    wb.active.append(row2)
    buf = io.BytesIO()
    wb.save(buf)
    assert client.post(f"{C}/import", headers=viewer, files={"file": ("c.xlsx", buf.getvalue())}).status_code == 403
    out = ok(client.post(f"{C}/import", headers=eng, files={"file": ("c.xlsx", buf.getvalue())}))
    assert (out["created"], out["updated"]) == (1, 1) and any("XX999" in w for w in out["warnings"])
    with SessionLocal() as db:
        c3 = db.scalar(select(CamCase).where(CamCase.number == "CC-0003"))
        assert (c3.title, c3.center, c3.verdict, c3.turret_r, c3.roller_part.part_number) == ("RT-250 改", 121, "issue", 62, "CF-30")
        c6 = db.scalar(select(CamCase).where(CamCase.number == "CC-0006"))
        assert (c6.cam_type, c6.stops, c6.model_document_id) == ("index", 6, None)
    wb2 = Workbook()
    wb2.active.append(head)
    r2 = [None] * len(head)
    r2[head.index("名稱")], r2[head.index("中心距 C（mm）")] = "壞資料", "abc"
    wb2.active.append(r2)
    buf = io.BytesIO()
    wb2.save(buf)
    r = client.post(f"{C}/import", headers=eng, files={"file": ("c.xlsx", buf.getvalue())})
    assert r.status_code == 422 and "第 2 列" in r.text


def test_knowledge_search_finds_cases(client, admin, make_user):
    from app.services import knowledge_vectors

    eng = make_user("eng")
    case(client, eng, title="RT-320 滾齒凸輪", center=150, turret_r=80, z=24, summary="凸輪面剝離後改滲碳淬火，預壓改依中心距實測")
    r = ok(client.get("/api/knowledge/search", headers=eng, params={"q": "滲碳"}))
    hit = next(x for x in r["results"] if x["type"] == "cam")
    assert hit["number"] == "CC-0001" and hit["link"] == "/cam-cases/1" and hit["type_label"] == "凸輪案例" and "C=150" in hit["extra"]["spec"]
    assert r["counts"]["cam"] == 1
    assert "cam" in knowledge_vectors.MODELS


def test_migration_downgrade():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0068")
    names = set(inspect(engine).get_table_names())
    assert not names & {"cam_cases", "cam_case_links"} and "knowledge_queries" in names
    command.upgrade(cfg, "head")
    assert {"cam_cases", "cam_case_links"} <= set(inspect(engine).get_table_names())

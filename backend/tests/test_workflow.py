from p3_helpers import checkin, decide, doc, make_group, make_template, submit, upload


def setup_two_step(client, admin, make_user):
    """工程師 eng 送審；第一關設計主管（lead1、lead2 任一人），第二關品保（qa1、qa2 都要簽）。"""
    users = {name: make_user(name) for name in ["eng", "lead1", "lead2", "qa1", "qa2", "other"]}
    lead = make_group(client, admin, "設計主管", ["lead1", "lead2"])
    qa = make_group(client, admin, "品保", ["qa1", "qa2"])
    t = make_template(
        client,
        admin,
        "兩關流程",
        [
            {"name": "主管審核", "group_id": lead["id"], "mode": "any"},
            {"name": "品保審核", "group_id": qa["id"], "mode": "all"},
        ],
    )
    p = client.post("/api/projects", headers=admin, json={"code": "P-01", "name": "測試專案", "workflow_template_id": t["id"]})
    assert p.status_code == 201, p.text
    return users, p.json()


def test_default_template_is_seeded(client, admin):
    ts = client.get("/api/workflows", headers=admin).json()
    assert [(t["name"], t["is_default"], [g["group"]["name"] for s in t["steps"] for g in s["groups"]]) for t in ts] == [
        ("預設流程", True, ["審核人員"])
    ]


def test_two_step_review_releases_document(client, admin, make_user):
    u, project = setup_two_step(client, admin, make_user)
    d = upload(client, u["eng"], "RSH320AB0000", project_id=project["id"])
    checkin(client, u["eng"], d["id"], b"v2")

    r = submit(client, u["eng"], d["id"], comment="請審核")
    assert r.status_code == 201, r.text
    rv = r.json()
    assert rv["number"].startswith("RV-")
    assert rv["template_name"] == "兩關流程"
    assert rv["current_step_name"] == "主管審核"
    assert [i["version"]["label"] for i in rv["items"]] == ["00.2"]
    assert doc(client, u["eng"], d["id"])["state"] == "in_review"
    assert doc(client, u["eng"], d["id"])["active_review"]["number"] == rv["number"]

    # 審核中鎖定：不能簽出、不能重複送審、不能作廢
    assert client.post(f"/api/documents/{d['id']}/checkout", headers=u["eng"]).status_code == 409
    assert submit(client, u["eng"], d["id"]).status_code == 409
    assert client.post(f"/api/documents/{d['id']}/obsolete", headers=admin).status_code == 409

    # 待辦：只有第一關的群組成員看得到
    assert [x["id"] for x in client.get("/api/reviews/inbox", headers=u["lead2"]).json()] == [rv["id"]]
    assert client.get("/api/reviews/inbox", headers=u["qa1"]).json() == []
    assert client.get("/api/reviews/inbox/count", headers=u["lead1"]).json() == {"count": 1}

    # 送審人、非群組成員不能簽
    assert decide(client, u["eng"], rv["id"]).status_code == 403
    assert decide(client, u["qa1"], rv["id"]).status_code == 403
    assert decide(client, u["other"], rv["id"]).status_code == 403

    # 第一關 any：lead1 核准就過關
    r = decide(client, u["lead1"], rv["id"], comment="OK")
    assert r.status_code == 200, r.text
    assert r.json()["current_step_name"] == "品保審核"
    assert client.get("/api/reviews/inbox", headers=u["lead2"]).json() == []
    assert decide(client, u["lead2"], rv["id"]).status_code == 403  # 已經不是他的關卡

    # 第二關 all：qa1 核准後還要 qa2
    r = decide(client, u["qa1"], rv["id"])
    assert r.json()["status"] == "in_progress"
    assert decide(client, u["qa1"], rv["id"]).status_code == 409  # 不能重複簽
    r = decide(client, u["qa2"], rv["id"])
    assert r.json()["status"] == "approved"
    assert [s["status"] for s in r.json()["steps"]] == ["approved", "approved"]

    d2 = doc(client, u["eng"], d["id"])
    assert d2["state"] == "released"
    assert d2["active_review"] is None
    assert d2["latest_released_version"]["label"] == "00.2"
    assert d2["latest_released_version"]["released_by"]["username"] == "qa2"  # 最後核准者
    assert d2["doc_number"] == "RSH320AB0000"


def test_reject_returns_to_in_work_and_can_resubmit(client, admin, make_user):
    u, project = setup_two_step(client, admin, make_user)
    d = upload(client, u["eng"], project_id=project["id"])
    rv = submit(client, u["eng"], d["id"]).json()
    assert decide(client, u["lead1"], rv["id"], "reject").status_code == 422  # 退回要填原因
    r = decide(client, u["lead1"], rv["id"], "reject", "尺寸標註不完整")
    assert r.json()["status"] == "rejected"
    assert doc(client, u["eng"], d["id"])["state"] == "in_work"

    # 修改後再送審
    checkin(client, u["eng"], d["id"], b"fixed")
    rv2 = submit(client, u["eng"], d["id"]).json()
    assert rv2["id"] != rv["id"] and rv2["items"][0]["version"]["label"] == "00.2"


def test_cancel_by_submitter(client, admin, make_user):
    u, project = setup_two_step(client, admin, make_user)
    d = upload(client, u["eng"], project_id=project["id"])
    rv = submit(client, u["eng"], d["id"]).json()
    assert client.post(f"/api/reviews/{rv['id']}/cancel", headers=u["lead1"]).status_code == 403
    r = client.post(f"/api/reviews/{rv['id']}/cancel", headers=u["eng"])
    assert r.json()["status"] == "cancelled"
    assert doc(client, u["eng"], d["id"])["state"] == "in_work"
    assert decide(client, u["lead1"], rv["id"]).status_code == 409


def test_template_selection_and_errors(client, admin, make_user):
    u, project = setup_two_step(client, admin, make_user)
    # 沒指定專案 → 預設流程（群組「審核人員」= admin）
    d = upload(client, u["eng"], "RSH320AB0100")
    rv = submit(client, u["eng"], d["id"]).json()
    assert rv["template_name"] == "預設流程"
    assert decide(client, admin, rv["id"]).json()["status"] == "approved"

    # 不同流程的文件不能一起送
    a = upload(client, u["eng"], "RSH320AB0200")
    b = upload(client, u["eng"], "RSH320AB0300", project_id=project["id"])
    r = submit(client, u["eng"], a["id"], b["id"])
    assert r.status_code == 409 and "分開送審" in r.json()["detail"]

    # 一次送多份
    c = upload(client, u["eng"], "RSH320AB0400", project_id=project["id"])
    rv = submit(client, u["eng"], b["id"], c["id"]).json()
    assert len(rv["items"]) == 2 and "等 2 份" in rv["title"]

    # 被簽出的文件不能送審
    client.post(f"/api/documents/{a['id']}/checkout", headers=u["eng"])
    assert submit(client, u["eng"], a["id"]).status_code == 409


def test_engineer_cannot_manage_workflow(client, admin, make_user):
    eng = make_user("eng")
    assert client.post("/api/groups", headers=eng, json={"name": "x"}).status_code == 403
    assert client.post("/api/workflows", headers=eng, json={"name": "x", "steps": []}).status_code == 403
    r = client.post("/api/projects", headers=eng, json={"code": "P-9", "name": "x", "workflow_template_id": 1})
    assert r.status_code == 403
    # 不帶 workflow_template_id 的一般專案修改不受影響
    p = client.post("/api/projects", headers=eng, json={"code": "P-9", "name": "x"}).json()
    assert client.put(f"/api/projects/{p['id']}", headers=eng, json={"code": "P-9", "name": "y"}).status_code == 200


def test_empty_group_blocks_submit(client, admin, make_user):
    eng = make_user("eng")
    g = make_group(client, admin, "空群組", [])
    t = make_template(client, admin, "空", [{"name": "沒人", "group_id": g["id"]}], is_default=True)
    assert t["is_default"]
    d = upload(client, eng)
    r = submit(client, eng, d["id"])
    assert r.status_code == 409 and "沒有可以簽核的成員" in r.json()["detail"]
    # 只能有一個預設範本
    assert [t["is_default"] for t in client.get("/api/workflows", headers=admin).json()].count(True) == 1


def test_self_approval_blocked_and_direct_release(client, admin):
    # admin 自己送審，預設流程唯一的審核人就是 admin → 不能送（不能審核自己的單）
    d = upload(client, admin)
    r = submit(client, admin, d["id"])
    assert r.status_code == 409
    # 管理員仍可直接發行（匯入舊圖用），稽核紀錄記為 direct_release
    r = client.post(f"/api/documents/{d['id']}/release", headers=admin)
    assert r.status_code == 200 and r.json()["state"] == "released"
    actions = [h["action"] for h in client.get(f"/api/documents/{d['id']}/history", headers=admin).json()]
    assert "direct_release" in actions

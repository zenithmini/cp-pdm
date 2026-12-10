"""P8：平行會簽、條件分支、代理簽核。"""

from datetime import date, timedelta

from p3_helpers import decide, doc, make_group, make_template, submit, upload, user_id

TODAY = date.today()


def _users(make_user, *names):
    return {n: make_user(n) for n in names}


def _project(client, admin, code, template_id):
    r = client.post("/api/projects", headers=admin, json={"code": code, "name": code, "workflow_template_id": template_id})
    assert r.status_code == 201, r.text
    return r.json()


def _delegate(client, headers, delegate_id, start=TODAY, end=TODAY + timedelta(days=3), **extra):
    return client.post(
        "/api/delegations",
        headers=headers,
        json={"delegate_id": delegate_id, "starts_on": str(start), "ends_on": str(end), **extra},
    )


def _inbox(client, headers):
    return client.get("/api/reviews/inbox", headers=headers).json()


# ---------------------------------------------------------------- 平行會簽


def test_parallel_cosign_needs_every_group(client, admin, make_user):
    u = _users(make_user, "eng", "lead1", "lead2", "qa1", "qa2", "mech")
    lead = make_group(client, admin, "設計主管", ["lead1", "lead2"])
    qa = make_group(client, admin, "品保", ["qa1", "qa2"])
    mech = make_group(client, admin, "機構", ["mech"])
    t = make_template(
        client,
        admin,
        "會簽流程",
        [
            {
                "name": "會簽",
                "groups": [
                    {"group_id": lead["id"], "mode": "any"},
                    {"group_id": qa["id"], "mode": "all"},
                ],
            },
            {"name": "機構確認", "group_id": mech["id"]},  # 舊格式仍可用
        ],
    )
    assert [[(g["group"]["name"], g["mode"]) for g in s["groups"]] for s in t["steps"]] == [
        [("設計主管", "any"), ("品保", "all")],
        [("機構", "any")],
    ]
    p = _project(client, admin, "P-01", t["id"])
    d = upload(client, u["eng"], "RSH320AB0000", project_id=p["id"])
    rv = submit(client, u["eng"], d["id"]).json()

    # 兩個群組同時收到待辦
    for name in ["lead1", "lead2", "qa1", "qa2"]:
        assert [x["id"] for x in _inbox(client, u[name])] == [rv["id"]], name
    assert _inbox(client, u["mech"]) == []

    r = decide(client, u["lead1"], rv["id"]).json()
    assert r["current_step_name"] == "會簽"  # 品保還沒簽
    assert [g["done"] for g in r["steps"][0]["groups"]] == [True, False]
    # 主管群組已經通過：lead2 不再有待辦，也不能再簽
    assert _inbox(client, u["lead2"]) == []
    res = decide(client, u["lead2"], rv["id"])
    assert res.status_code == 409 and "已經通過" in res.json()["detail"]

    assert decide(client, u["qa1"], rv["id"]).json()["current_step_name"] == "會簽"
    r = decide(client, u["qa2"], rv["id"]).json()
    assert r["current_step_name"] == "機構確認"
    assert r["steps"][0]["status"] == "approved"
    assert [x["id"] for x in _inbox(client, u["mech"])] == [rv["id"]]

    assert decide(client, u["mech"], rv["id"]).json()["status"] == "approved"
    assert doc(client, u["eng"], d["id"])["state"] == "released"


def test_member_of_two_groups_signs_once_for_both(client, admin, make_user):
    u = _users(make_user, "eng", "boss", "qa1")
    a = make_group(client, admin, "主管", ["boss"])
    b = make_group(client, admin, "品保", ["boss", "qa1"])
    t = make_template(
        client, admin, "會簽", [{"name": "會簽", "groups": [{"group_id": a["id"]}, {"group_id": b["id"], "mode": "all"}]}]
    )
    p = _project(client, admin, "P-01", t["id"])
    d = upload(client, u["eng"], project_id=p["id"])
    rv = submit(client, u["eng"], d["id"]).json()

    r = decide(client, u["boss"], rv["id"]).json()
    assert [g["done"] for g in r["steps"][0]["groups"]] == [True, False]
    assert decide(client, u["boss"], rv["id"]).status_code == 409  # 不能再簽一次
    assert decide(client, u["qa1"], rv["id"]).json()["status"] == "approved"


def test_any_group_can_reject_parallel_step(client, admin, make_user):
    u = _users(make_user, "eng", "lead", "qa")
    lead = make_group(client, admin, "設計主管", ["lead"])
    qa = make_group(client, admin, "品保", ["qa"])
    t = make_template(
        client, admin, "會簽", [{"name": "會簽", "groups": [{"group_id": lead["id"]}, {"group_id": qa["id"]}]}]
    )
    p = _project(client, admin, "P-01", t["id"])
    d = upload(client, u["eng"], project_id=p["id"])
    rv = submit(client, u["eng"], d["id"]).json()
    decide(client, u["lead"], rv["id"])
    r = decide(client, u["qa"], rv["id"], "reject", "尺寸未標")
    assert r.json()["status"] == "rejected"
    assert doc(client, u["eng"], d["id"])["state"] == "in_work"


def test_template_validation(client, admin, make_user):
    make_user("lead")
    g = make_group(client, admin, "設計主管", ["lead"])
    bad = {"name": "x", "steps": [{"name": "s", "groups": [{"group_id": g["id"]}, {"group_id": g["id"]}]}]}
    assert client.post("/api/workflows", headers=admin, json=bad).status_code == 422
    bad = {"name": "x", "steps": [{"name": "s", "groups": []}]}
    assert client.post("/api/workflows", headers=admin, json=bad).status_code == 422
    bad = {"name": "x", "steps": [{"name": "s", "group_id": g["id"], "condition": {"project_ids": [999]}}]}
    assert client.post("/api/workflows", headers=admin, json=bad).status_code == 404
    bad = {"name": "x", "steps": [{"name": "s", "group_id": g["id"], "condition": {"doc_types": ["nope"]}}]}
    assert client.post("/api/workflows", headers=admin, json=bad).status_code == 422
    # 群組還在會簽關卡裡，不能刪
    make_template(client, admin, "t", [{"name": "s", "groups": [{"group_id": g["id"]}]}])
    assert client.delete(f"/api/groups/{g['id']}", headers=admin).status_code == 409


# ---------------------------------------------------------------- 條件分支


def _conditional_setup(client, admin, make_user):
    u = _users(make_user, "eng", "lead", "cae", "ccb", "vip")
    lead = make_group(client, admin, "設計主管", ["lead"])
    cae = make_group(client, admin, "結構分析", ["cae"])
    ccb = make_group(client, admin, "變更委員會", ["ccb"])
    vip = make_group(client, admin, "客戶窗口", ["vip"])
    p1 = _project(client, admin, "P-01", None)
    p2 = _project(client, admin, "P-02", None)
    t = make_template(
        client,
        admin,
        "條件流程",
        [
            {"name": "主管審核", "group_id": lead["id"]},
            {"name": "3D 結構審查", "group_id": cae["id"], "condition": {"doc_types": ["model_3d"]}},
            {"name": "變更委員會", "group_id": ccb["id"], "condition": {"kinds": ["ecr"]}},
            {"name": "客戶確認", "group_id": vip["id"], "condition": {"project_ids": [p2["id"]]}},
        ],
        is_default=True,
    )
    return u, t, p1, p2


def test_conditional_steps_follow_document_type_and_project(client, admin, make_user):
    u, t, p1, p2 = _conditional_setup(client, admin, make_user)
    assert t["steps"][1]["condition"] == {"kinds": [], "doc_types": ["model_3d"], "project_ids": [], "attrs_filled": [], "attrs_empty": []}

    # 2D 圖、P-01：只走主管
    d1 = upload(client, u["eng"], "RSH320AB0000", doc_type="drawing_2d", project_id=p1["id"])
    rv = submit(client, u["eng"], d1["id"]).json()
    assert [s["name"] for s in rv["steps"]] == ["主管審核"]
    audit = client.get(f"/api/audit?entity_type=review&entity_id={rv['id']}&action=submit", headers=admin).json()
    assert audit["items"][0]["detail"]["skipped_steps"] == ["3D 結構審查", "變更委員會", "客戶確認"]

    # 3D 模型、P-02：主管 → 結構審查 → 客戶確認
    d2 = upload(client, u["eng"], "RSH320AC0000", doc_type="model_3d", project_id=p2["id"])
    rv = submit(client, u["eng"], d2["id"]).json()
    assert [s["name"] for s in rv["steps"]] == ["主管審核", "3D 結構審查", "客戶確認"]
    assert [s["order"] for s in rv["steps"]] == [0, 1, 2]
    decide(client, u["lead"], rv["id"])
    assert [x["id"] for x in _inbox(client, u["cae"])] == [rv["id"]]

    # 一次送多份：有任一份是 3D 就要結構審查
    d3 = upload(client, u["eng"], "RSH320AD0000", doc_type="drawing_2d", project_id=p1["id"])
    d4 = upload(client, u["eng"], "RSH320AE0000", doc_type="model_3d", project_id=p1["id"])
    rv = submit(client, u["eng"], d3["id"], d4["id"]).json()
    assert [s["name"] for s in rv["steps"]] == ["主管審核", "3D 結構審查"]


def test_conditional_steps_for_ecr(client, admin, make_user):
    u, t, p1, p2 = _conditional_setup(client, admin, make_user)
    d = upload(client, u["eng"], "RSH320AB0000", project_id=p1["id"])
    rv = submit(client, u["eng"], d["id"]).json()
    decide(client, u["lead"], rv["id"])
    ecr = client.post(
        "/api/changes/ecr",
        headers=u["eng"],
        json={"title": "修正", "reason": "干涉", "project_id": p1["id"], "document_ids": [d["id"]]},
    ).json()
    r = client.post(f"/api/changes/ecr/{ecr['id']}/submit", headers=u["eng"])
    assert r.status_code == 201, r.text
    assert [s["name"] for s in r.json()["steps"]] == ["主管審核", "變更委員會"]


def test_no_matching_step_blocks_submit(client, admin, make_user):
    u = _users(make_user, "eng", "cae")
    cae = make_group(client, admin, "結構分析", ["cae"])
    t = make_template(client, admin, "只審 3D", [{"name": "3D", "group_id": cae["id"], "condition": {"doc_types": ["model_3d"]}}])
    p = _project(client, admin, "P-01", t["id"])
    d = upload(client, u["eng"], doc_type="drawing_2d", project_id=p["id"])
    r = submit(client, u["eng"], d["id"])
    assert r.status_code == 409 and "沒有符合" in r.json()["detail"]
    assert doc(client, u["eng"], d["id"])["state"] == "in_work"


# ---------------------------------------------------------------- 代理簽核


def _single_lead(client, admin, make_user, *extra):
    u = _users(make_user, "eng", "lead", "deputy", *extra)
    lead = make_group(client, admin, "設計主管", ["lead"])
    t = make_template(client, admin, "主管", [{"name": "主管審核", "group_id": lead["id"]}])
    p = _project(client, admin, "P-01", t["id"])
    return u, p


def test_delegate_approves_on_behalf(client, admin, make_user):
    u, p = _single_lead(client, admin, make_user)
    deputy_id = user_id(client, admin, "deputy")
    r = _delegate(client, u["lead"], deputy_id, note="出差")
    assert r.status_code == 201, r.text
    dl = r.json()
    assert dl["active"] is True and dl["user"]["username"] == "lead" and dl["delegate"]["username"] == "deputy"
    # 代理人收到通知，也看得到這筆設定
    notes = client.get("/api/notifications", headers=u["deputy"]).json()["items"]
    assert "指定你為代理人" in notes[0]["title"]
    assert [x["id"] for x in client.get("/api/delegations", headers=u["deputy"]).json()] == [dl["id"]]

    d = upload(client, u["eng"], project_id=p["id"])
    rv = submit(client, u["eng"], d["id"]).json()
    # 送審時代理人也收到「代理審核」通知
    notes = client.get("/api/notifications", headers=u["deputy"]).json()["items"]
    assert notes[0]["title"].startswith("代理審核：")

    box = _inbox(client, u["deputy"])
    assert [x["id"] for x in box] == [rv["id"]]
    assert [a["username"] for a in box[0]["acting_for"]] == ["lead"]
    detail = client.get(f"/api/reviews/{rv['id']}", headers=u["deputy"]).json()
    assert detail["can_decide"] is True
    assert [a["username"] for a in detail["acting_options"]] == ["lead"]
    assert [(x["user"]["username"], x["delegate"]["username"]) for x in detail["steps"][0]["delegations"]] == [
        ("lead", "deputy")
    ]

    r = decide(client, u["deputy"], rv["id"], comment="代核")
    assert r.status_code == 200, r.text
    r = r.json()
    assert r["status"] == "approved"
    dec = r["steps"][0]["decisions"][0]
    assert dec["user"]["username"] == "deputy" and dec["on_behalf_of"]["username"] == "lead"
    # 被代理人收到「代理簽核」通知；稽核紀錄寫明代理
    notes = client.get("/api/notifications", headers=u["lead"]).json()["items"]
    assert any(n["title"].startswith("代理簽核：") for n in notes)
    audit = client.get(f"/api/audit?entity_type=review&entity_id={rv['id']}&action=approve", headers=admin).json()
    assert audit["items"][0]["detail"]["on_behalf_of"] == "Lead"
    assert audit["items"][0]["user"]["username"] == "deputy"
    rel = doc(client, u["eng"], d["id"])["latest_released_version"]
    assert rel["released_by"]["username"] == "deputy"


def test_principal_can_still_sign_and_delegate_cannot_double_sign(client, admin, make_user):
    u, p = _single_lead(client, admin, make_user)
    _delegate(client, u["lead"], user_id(client, admin, "deputy"))
    d = upload(client, u["eng"], project_id=p["id"])
    rv = submit(client, u["eng"], d["id"]).json()
    assert decide(client, u["lead"], rv["id"]).json()["status"] == "approved"
    assert _inbox(client, u["deputy"]) == []


def test_delegate_in_all_mode_signs_for_each_person(client, admin, make_user):
    u = _users(make_user, "eng", "qa1", "qa2")
    qa = make_group(client, admin, "品保", ["qa1", "qa2"])
    t = make_template(client, admin, "品保", [{"name": "品保", "group_id": qa["id"], "mode": "all"}])
    p = _project(client, admin, "P-01", t["id"])
    _delegate(client, u["qa2"], user_id(client, admin, "qa1"))
    d = upload(client, u["eng"], project_id=p["id"])
    rv = submit(client, u["eng"], d["id"]).json()

    detail = client.get(f"/api/reviews/{rv['id']}", headers=u["qa1"]).json()
    assert [a["username"] for a in detail["acting_options"]] == ["qa1", "qa2"]  # 自己排第一
    r = decide(client, u["qa1"], rv["id"]).json()  # 先以自己身分
    assert r["status"] == "in_progress" and r["steps"][0]["decisions"][0]["on_behalf_of"] is None
    r = decide(client, u["qa1"], rv["id"]).json()  # 再代理 qa2
    assert r["status"] == "approved"
    assert r["steps"][0]["decisions"][1]["on_behalf_of"]["username"] == "qa2"


def test_on_behalf_of_must_be_valid(client, admin, make_user):
    u, p = _single_lead(client, admin, make_user, "other")
    d = upload(client, u["eng"], project_id=p["id"])
    rv = submit(client, u["eng"], d["id"]).json()
    lead_id = user_id(client, admin, "lead")
    # 不是代理人
    r = client.post(
        f"/api/reviews/{rv['id']}/decide", headers=u["other"], json={"decision": "approve", "on_behalf_of": lead_id}
    )
    assert r.status_code == 403
    assert decide(client, u["other"], rv["id"]).status_code == 403
    # 代理期間還沒開始
    _delegate(client, u["lead"], user_id(client, admin, "deputy"), TODAY + timedelta(days=2), TODAY + timedelta(days=5))
    assert _inbox(client, u["deputy"]) == []
    assert decide(client, u["deputy"], rv["id"]).status_code == 403


def test_submitter_cannot_approve_as_delegate(client, admin, make_user):
    u, p = _single_lead(client, admin, make_user)
    _delegate(client, u["lead"], user_id(client, admin, "eng"))
    d = upload(client, u["eng"], project_id=p["id"])
    rv = submit(client, u["eng"], d["id"]).json()
    assert _inbox(client, u["eng"]) == []
    assert decide(client, u["eng"], rv["id"]).status_code == 403


def test_delegation_rules(client, admin, make_user):
    u = _users(make_user, "lead", "deputy", "other")
    deputy_id = user_id(client, admin, "deputy")
    lead_id = user_id(client, admin, "lead")
    assert _delegate(client, u["lead"], lead_id).status_code == 422  # 自己
    assert _delegate(client, u["lead"], deputy_id, TODAY, TODAY - timedelta(days=1)).status_code == 422
    assert (
        _delegate(client, u["lead"], deputy_id, TODAY - timedelta(days=5), TODAY - timedelta(days=1)).status_code
        == 422
    )
    # 一般使用者不能替別人設定
    assert _delegate(client, u["other"], deputy_id, user_id=lead_id).status_code == 403
    r = _delegate(client, u["lead"], deputy_id)
    assert r.status_code == 201
    dl = r.json()
    # 期間重疊
    r = _delegate(client, admin, user_id(client, admin, "other"), TODAY + timedelta(days=1), user_id=lead_id)
    assert r.status_code == 409 and "重疊" in r.json()["detail"]
    # 管理員可以替別人設定、看全部
    r = _delegate(client, admin, deputy_id, TODAY + timedelta(days=10), TODAY + timedelta(days=12), user_id=lead_id)
    assert r.status_code == 201 and r.json()["active"] is False
    assert len(client.get("/api/delegations?all=true", headers=admin).json()) == 2
    assert client.get("/api/delegations?all=true", headers=u["other"]).json() == []
    # 停用的帳號不能當代理人
    client.patch(f"/api/users/{user_id(client, admin, 'other')}", headers=admin, json={"is_active": False})
    r = _delegate(client, u["deputy"], user_id(client, admin, "other"))
    assert r.status_code == 422
    # 只有本人或管理員可以取消
    assert client.delete(f"/api/delegations/{dl['id']}", headers=u["deputy"]).status_code == 403
    assert client.delete(f"/api/delegations/{dl['id']}", headers=u["lead"]).status_code == 204
    assert len(client.get("/api/delegations", headers=u["lead"]).json()) == 1

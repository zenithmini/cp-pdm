"""P11：退回到指定關卡、退回修改後重新送出、屬性條件。"""

import json

from p3_helpers import checkin, doc, make_group, make_template, submit, upload


def _decide(client, headers, review_id, decision="approve", comment="", **extra):
    return client.post(
        f"/api/reviews/{review_id}/decide",
        headers=headers,
        json={"decision": decision, "comment": comment, **extra},
    )


def _inbox(client, headers):
    return client.get("/api/reviews/inbox", headers=headers).json()


def _project(client, admin, code, template_id):
    r = client.post("/api/projects", headers=admin, json={"code": code, "name": code, "workflow_template_id": template_id})
    assert r.status_code == 201, r.text
    return r.json()


def three_steps(client, admin, make_user):
    u = {n: make_user(n) for n in ["eng", "aa", "bb", "cc", "other"]}
    groups = [make_group(client, admin, f"G{n}", [n]) for n in ["aa", "bb", "cc"]]
    t = make_template(
        client,
        admin,
        "三關",
        [{"name": n, "group_id": g["id"]} for n, g in zip(["設計", "品保", "主管"], groups)],
    )
    p = _project(client, admin, "P-11", t["id"])
    return u, p


def test_return_to_earlier_step_requires_resign(client, admin, make_user):
    u, p = three_steps(client, admin, make_user)
    d = upload(client, u["eng"], "RSH320AB0000", project_id=p["id"])
    rv = submit(client, u["eng"], d["id"]).json()
    _decide(client, u["aa"], rv["id"])
    _decide(client, u["bb"], rv["id"])
    r = _decide(client, u["cc"], rv["id"], "return_step", "")
    assert r.status_code == 422  # 原因必填
    # 退到目前或之後的關卡不行
    r = _decide(client, u["cc"], rv["id"], "return_step", "x", return_to=2)
    assert r.status_code == 422
    r = _decide(client, u["cc"], rv["id"], "return_step", "尺寸標註不完整", return_to=0)
    assert r.status_code == 200, r.text
    r = r.json()
    assert r["status"] == "in_progress" and r["current_step_name"] == "設計"
    assert [s["status"] for s in r["steps"]] == ["active", "waiting", "waiting"]
    assert [s["round"] for s in r["steps"]] == [2, 1, 1]
    ret = r["steps"][2]["decisions"][0]
    assert ret["decision"] == "return_step" and ret["return_to"] == 0 and ret["round"] == 1
    assert [x["id"] for x in _inbox(client, u["aa"])] == [rv["id"]]
    # 第 1 輪的簽核保留，但要重簽
    assert r["steps"][0]["decisions"][0]["round"] == 1
    assert _decide(client, u["bb"], rv["id"]).status_code == 403
    _decide(client, u["aa"], rv["id"])
    r = _decide(client, u["bb"], rv["id"]).json()
    assert r["current_step_name"] == "主管" and r["steps"][1]["round"] == 2
    r = _decide(client, u["cc"], rv["id"]).json()
    assert r["status"] == "approved"
    assert [len(s["decisions"]) for s in r["steps"]] == [2, 2, 2]
    assert doc(client, u["eng"], d["id"])["state"] == "released"


def test_return_step_defaults_to_previous_and_not_from_first(client, admin, make_user):
    u, p = three_steps(client, admin, make_user)
    d = upload(client, u["eng"], "RSH320AB0000", project_id=p["id"])
    rv = submit(client, u["eng"], d["id"]).json()
    r = _decide(client, u["aa"], rv["id"], "return_step", "x")
    assert r.status_code == 422 and "第一關" in r.json()["detail"]
    view = client.get(f"/api/reviews/{rv['id']}", headers=u["aa"]).json()
    assert view["returnable_steps"] == []
    _decide(client, u["aa"], rv["id"])
    view = client.get(f"/api/reviews/{rv['id']}", headers=u["bb"]).json()
    assert view["returnable_steps"] == [{"order": 0, "name": "設計"}]
    r = _decide(client, u["bb"], rv["id"], "return_step", "再確認").json()
    assert r["current_step_name"] == "設計"


def test_return_to_submitter_and_resubmit(client, admin, make_user):
    u, p = three_steps(client, admin, make_user)
    d = upload(client, u["eng"], "RSH320AB0000", project_id=p["id"])
    rv = submit(client, u["eng"], d["id"]).json()
    first_version = rv["items"][0]["version"]["id"]
    _decide(client, u["aa"], rv["id"])
    _decide(client, u["bb"], rv["id"])
    r = _decide(client, u["cc"], rv["id"], "return_submitter", "孔位要改").json()
    assert r["status"] == "returned" and r["current_step_name"] == "主管"
    assert r["returned"]["comment"] == "孔位要改"
    assert doc(client, u["eng"], d["id"])["state"] == "in_work"
    assert _decide(client, u["cc"], rv["id"]).status_code == 409

    # 送審人的待辦出現這張單；別人不能重新送出
    assert [x["id"] for x in _inbox(client, u["eng"])] == [rv["id"]]
    assert client.get("/api/reviews/inbox/count", headers=u["eng"]).json()["count"] == 1
    view = client.get(f"/api/reviews/{rv['id']}", headers=u["eng"]).json()
    assert view["can_resubmit"] and view["can_cancel"]
    assert client.post(f"/api/reviews/{rv['id']}/resubmit", headers=u["other"]).status_code == 403

    # 退回修改期間不能另外送審
    r = submit(client, u["eng"], d["id"])
    assert r.status_code == 409 and rv["number"] in r.json()["detail"]

    # 簽出中不能重新送出
    assert client.post(f"/api/documents/{d['id']}/checkout", headers=u["eng"]).status_code == 200
    r = client.post(f"/api/reviews/{rv['id']}/resubmit", headers=u["eng"], json={"comment": ""})
    assert r.status_code == 409 and "簽出" in r.json()["detail"]
    client.post(f"/api/documents/{d['id']}/undo-checkout", headers=u["eng"])
    checkin(client, u["eng"], d["id"], b"v2")

    r = client.post(f"/api/reviews/{rv['id']}/resubmit", headers=u["eng"], json={"comment": "已修改孔位"})
    assert r.status_code == 200, r.text
    r = r.json()
    assert r["status"] == "in_progress" and r["current_step_name"] == "主管"
    assert r["items"][0]["version"]["id"] != first_version
    assert [s["status"] for s in r["steps"]] == ["approved", "approved", "active"]
    assert doc(client, u["eng"], d["id"])["state"] == "in_review"
    assert _inbox(client, u["eng"]) == []
    assert [x["id"] for x in _inbox(client, u["cc"])] == [rv["id"]]
    assert _decide(client, u["cc"], rv["id"]).json()["status"] == "approved"

    audit = client.get("/api/audit", headers=admin, params={"action": "resubmit"}).json()["items"]
    assert audit and audit[0]["detail"]["versions"]


def test_returned_can_be_cancelled(client, admin, make_user):
    u, p = three_steps(client, admin, make_user)
    d = upload(client, u["eng"], "RSH320AB0000", project_id=p["id"])
    rv = submit(client, u["eng"], d["id"]).json()
    _decide(client, u["aa"], rv["id"], "return_submitter", "不需要了")
    r = client.post(f"/api/reviews/{rv['id']}/cancel", headers=u["eng"])
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert doc(client, u["eng"], d["id"])["state"] == "in_work"
    assert submit(client, u["eng"], d["id"]).status_code == 201  # 撤回後可以重新送審


def test_reject_still_closes(client, admin, make_user):
    u, p = three_steps(client, admin, make_user)
    d = upload(client, u["eng"], "RSH320AB0000", project_id=p["id"])
    rv = submit(client, u["eng"], d["id"]).json()
    r = _decide(client, u["aa"], rv["id"], "reject", "不需要").json()
    assert r["status"] == "rejected"


def test_ecr_return_and_resubmit(client, admin, make_user):
    eng, lead = make_user("eng"), make_user("lead")
    group = client.get("/api/groups", headers=admin).json()[0]
    ids = [m["id"] for m in group["members"]]
    lead_id = next(x["id"] for x in client.get("/api/users", headers=admin).json() if x["username"] == "lead")
    client.put(f"/api/groups/{group['id']}", headers=admin, json={"name": group["name"], "member_ids": ids + [lead_id]})
    d = upload(client, eng, "RSH320AB0000")
    ecr = client.post("/api/changes/ecr", headers=eng, json={"title": "改孔", "document_ids": [d["id"]]}).json()
    rv = client.post(f"/api/changes/ecr/{ecr['id']}/submit", headers=eng).json()
    _decide(client, lead, rv["id"], "return_submitter", "原因寫清楚")
    url = f"/api/changes/ecr/{ecr['id']}"
    assert client.get(url, headers=eng).json()["status"] == "returned"
    assert client.patch(url, headers=eng, json={"reason": "組裝干涉 2 mm"}).status_code == 200
    r = client.post(f"{url}/submit", headers=eng)
    assert r.status_code == 409 and rv["number"] in r.json()["detail"]
    r = client.post(f"/api/reviews/{rv['id']}/resubmit", headers=eng, json={})
    assert r.status_code == 200, r.text
    assert client.get(url, headers=eng).json()["status"] == "in_review"
    _decide(client, lead, rv["id"])
    assert client.get(url, headers=eng).json()["status"] == "approved"


def _doc_with_attrs(client, headers, number, attrs, project_id):
    r = client.post(
        "/api/documents",
        headers=headers,
        data={
            "title": "件",
            "doc_type": "drawing_2d",
            "doc_number": number,
            "project_id": str(project_id),
            "attributes": json.dumps(attrs, ensure_ascii=False),
        },
        files={"file": ("a.pdf", number.encode())},
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_attribute_conditions(client, admin, make_user):
    u = {n: make_user(n) for n in ["eng", "aa", "buy", "self"]}
    ga = make_group(client, admin, "設計", ["aa"])
    gb = make_group(client, admin, "採購", ["buy"])
    gs = make_group(client, admin, "自製", ["self"])
    r = client.post(
        "/api/workflows",
        headers=admin,
        json={
            "name": "屬性",
            "steps": [
                {"name": "設計", "groups": [{"group_id": ga["id"]}]},
                {"name": "採購", "groups": [{"group_id": gb["id"]}], "condition": {"attrs_filled": [" 外包廠商 ", "外包廠商"]}},
                {"name": "自製確認", "groups": [{"group_id": gs["id"]}], "condition": {"attrs_empty": ["外包廠商"]}},
            ],
        },
    )
    assert r.status_code == 201, r.text
    t = r.json()
    assert t["steps"][1]["condition"]["attrs_filled"] == ["外包廠商"]
    p = _project(client, admin, "P-AT", t["id"])

    outsourced = _doc_with_attrs(client, u["eng"], "RSH320AB0000", {"外包廠商": "大成"}, p["id"])
    blank = _doc_with_attrs(client, u["eng"], "RSH320AB0100", {"外包廠商": " ", "材質": "SUS304"}, p["id"])
    names = lambda rv: [s["name"] for s in rv["steps"]]  # noqa: E731
    assert names(submit(client, u["eng"], outsourced["id"]).json()) == ["設計", "採購"]
    assert names(submit(client, u["eng"], blank["id"]).json()) == ["設計", "自製確認"]

    both_a = _doc_with_attrs(client, u["eng"], "RSH320AB0200", {"外包廠商": "大成"}, p["id"])
    both_b = _doc_with_attrs(client, u["eng"], "RSH320AB0300", {}, p["id"])
    assert names(submit(client, u["eng"], both_a["id"], both_b["id"]).json()) == ["設計", "採購", "自製確認"]

    keys = client.get("/api/documents/attribute-keys", headers=u["eng"]).json()
    assert keys[0] == "外包廠商" and "材質" in keys

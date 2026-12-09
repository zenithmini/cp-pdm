"""P3 測試共用：建立群組、範本、上傳文件。"""


def user_id(client, admin, username):
    return next(u["id"] for u in client.get("/api/users", headers=admin).json() if u["username"] == username)


def make_group(client, admin, name, usernames):
    r = client.post(
        "/api/groups",
        headers=admin,
        json={"name": name, "member_ids": [user_id(client, admin, u) for u in usernames]},
    )
    assert r.status_code == 201, r.text
    return r.json()


def make_template(client, admin, name, steps, is_default=False):
    r = client.post("/api/workflows", headers=admin, json={"name": name, "is_default": is_default, "steps": steps})
    assert r.status_code == 201, r.text
    return r.json()


def upload(client, headers, number="RSH320AB0000", title="主殼", doc_type="drawing_2d", project_id=None):
    data = {"title": title, "doc_type": doc_type, "doc_number": number}
    if project_id:
        data["project_id"] = str(project_id)
    r = client.post("/api/documents", headers=headers, data=data, files={"file": ("a.pdf", f"{number}{title}".encode())})
    assert r.status_code == 201, r.text
    return r.json()


def checkin(client, headers, doc_id, content):
    assert client.post(f"/api/documents/{doc_id}/checkout", headers=headers).status_code == 200
    r = client.post(f"/api/documents/{doc_id}/checkin", headers=headers, files={"file": ("a.pdf", content)})
    assert r.status_code == 201, r.text
    return r.json()


def submit(client, headers, *doc_ids, **extra):
    return client.post("/api/reviews", headers=headers, json={"document_ids": list(doc_ids), **extra})


def decide(client, headers, review_id, decision="approve", comment=""):
    return client.post(f"/api/reviews/{review_id}/decide", headers=headers, json={"decision": decision, "comment": comment})


def doc(client, headers, doc_id):
    return client.get(f"/api/documents/{doc_id}", headers=headers).json()

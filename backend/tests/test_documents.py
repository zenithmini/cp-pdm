import io

from PIL import Image


def upload(client, headers, content=b"solid part v1", filename="bracket.step", **fields):
    data = {"title": "安裝支架", "doc_type": "model_3d", **fields}
    return client.post("/api/documents", headers=headers, data=data, files={"file": (filename, content)})


def checkin(client, headers, doc_id, content, filename="bracket.step", **fields):
    return client.post(
        f"/api/documents/{doc_id}/checkin",
        headers=headers,
        data={"comment": "修改孔位", **fields},
        files={"file": (filename, content)},
    )


def png_bytes():
    buf = io.BytesIO()
    Image.new("RGB", (800, 600), "steelblue").save(buf, "PNG")
    return buf.getvalue()


def test_login_required(client):
    assert client.get("/api/documents").status_code == 401
    r = client.post("/api/auth/login", data={"username": "admin", "password": "wrong"})
    assert r.status_code == 401


def test_create_document_starts_at_00_1(client, admin):
    r = upload(client, admin, attributes='{"part_no": "P-1001", "material": "SUS304"}')
    assert r.status_code == 201, r.text
    doc = r.json()
    assert doc["doc_number"] == "DOC-000001-00"  # 3D 的版次綁定在編號末兩碼
    assert doc["base_number"] == "DOC-000001-"
    assert doc["state"] == "in_work"
    assert doc["attributes"]["material"] == "SUS304"
    v = doc["latest_version"]
    assert v["label"] == "00.1"
    assert v["content_type"] == "model/step"
    assert v["preview_status"] == "none"  # STEP 在瀏覽器顯示，不做伺服器縮圖


def test_checkout_checkin_increments_iteration(client, admin):
    doc_id = upload(client, admin).json()["id"]

    # 沒簽出不能簽入
    assert checkin(client, admin, doc_id, b"v2").status_code == 409

    r = client.post(f"/api/documents/{doc_id}/checkout", headers=admin, json={"note": "改孔位"})
    assert r.status_code == 200
    assert r.json()["checkout"]["user"]["username"] == "admin"

    r = checkin(client, admin, doc_id, b"v2")
    assert r.status_code == 201, r.text
    assert r.json()["label"] == "00.2"

    doc = client.get(f"/api/documents/{doc_id}", headers=admin).json()
    assert doc["checkout"] is None  # 簽入後自動解除鎖定
    assert doc["latest_version"]["label"] == "00.2"

    versions = client.get(f"/api/documents/{doc_id}/versions", headers=admin).json()
    assert [v["label"] for v in versions] == ["00.2", "00.1"]


def test_keep_checked_out(client, admin):
    doc_id = upload(client, admin).json()["id"]
    client.post(f"/api/documents/{doc_id}/checkout", headers=admin)
    assert checkin(client, admin, doc_id, b"v2", keep_checked_out="true").status_code == 201
    assert checkin(client, admin, doc_id, b"v3").json()["label"] == "00.3"


def test_lock_blocks_other_users(client, admin, make_user):
    alice = make_user("alice")
    bob = make_user("bob")
    doc_id = upload(client, alice).json()["id"]

    assert client.post(f"/api/documents/{doc_id}/checkout", headers=alice).status_code == 200
    r = client.post(f"/api/documents/{doc_id}/checkout", headers=bob)
    assert r.status_code == 409
    assert "Alice" in r.json()["detail"]
    assert checkin(client, bob, doc_id, b"bob").status_code == 409
    assert client.post(f"/api/documents/{doc_id}/undo-checkout", headers=bob).status_code == 403
    assert client.patch(f"/api/documents/{doc_id}", headers=bob, json={"title": "x"}).status_code == 409

    # 管理員可以強制解鎖，並留下稽核紀錄
    assert client.post(f"/api/documents/{doc_id}/undo-checkout", headers=admin).status_code == 200
    assert client.post(f"/api/documents/{doc_id}/checkout", headers=bob).status_code == 200
    actions = [h["action"] for h in client.get(f"/api/documents/{doc_id}/history", headers=admin).json()]
    assert "force_unlock" in actions


def test_viewer_is_read_only(client, admin, make_user):
    viewer = make_user("victor", role="viewer")
    doc_id = upload(client, admin).json()["id"]
    assert client.get(f"/api/documents/{doc_id}", headers=viewer).status_code == 200
    assert upload(client, viewer).status_code == 403
    assert client.post(f"/api/documents/{doc_id}/checkout", headers=viewer).status_code == 403


def test_restore_creates_new_iteration(client, admin):
    doc = upload(client, admin, content=b"original").json()
    doc_id, v1 = doc["id"], doc["latest_version"]["id"]
    client.post(f"/api/documents/{doc_id}/checkout", headers=admin)
    checkin(client, admin, doc_id, b"broken change")

    r = client.post(f"/api/documents/{doc_id}/versions/{v1}/restore", headers=admin, json={})
    assert r.status_code == 201, r.text
    restored = r.json()
    assert restored["label"] == "00.3"
    assert restored["restored_from_id"] == v1
    assert restored["comment"] == "還原自 00.1"

    body = client.get(f"/api/documents/{doc_id}/versions/{restored['id']}/download", headers=admin)
    assert body.content == b"original"
    assert len(client.get(f"/api/documents/{doc_id}/versions", headers=admin).json()) == 3


def test_identical_files_are_stored_once(client, admin):
    a = upload(client, admin, content=b"same bytes").json()
    b = upload(client, admin, content=b"same bytes", title="另一份").json()
    assert a["latest_version"]["sha256"] == b["latest_version"]["sha256"]


def test_download_supports_unicode_filename_and_session_cookie(client, admin):
    doc = upload(client, admin, content=b"%PDF-fake", filename="組立圖 A.pdf", doc_type="drawing_2d").json()
    v = doc["latest_version"]
    url = f"/api/documents/{doc['id']}/versions/{v['id']}/download"
    r = client.get(url, headers=admin)
    assert r.status_code == 200
    assert "filename*=UTF-8''%E7%B5%84%E7%AB%8B%E5%9C%96%20A.pdf" in r.headers["content-disposition"]

    # 瀏覽器直接開連結：沒有標頭，用登入 Cookie；網址不帶登入憑證
    token = admin["Authorization"].split()[1]
    assert client.get(f"{url}?inline=true&access_token={token}").status_code == 401
    client.post("/api/auth/login", data={"username": "admin", "password": "admin123"})
    r = client.get(f"{url}?inline=true")
    assert r.status_code == 200
    assert r.headers["content-disposition"].startswith("inline")


def test_image_thumbnail(client, admin):
    doc = upload(client, admin, content=png_bytes(), filename="photo.png", doc_type="catalog").json()
    v = doc["latest_version"]
    assert v["preview_status"] == "done"
    r = client.get(f"/api/documents/{doc['id']}/versions/{v['id']}/thumbnail", headers=admin)
    assert r.status_code == 200
    img = Image.open(io.BytesIO(r.content))
    assert max(img.size) == 320


def test_search(client, admin):
    p = client.post("/api/projects", headers=admin, json={"code": "PRJ-01", "name": "輸送機"}).json()
    upload(client, admin, title="馬達座", project_id=str(p["id"]))
    upload(client, admin, title="設計規範 鈑金", doc_type="standard", content=b"spec", filename="sheet-metal.pdf")
    upload(client, admin, title="外購 軸承", doc_type="catalog", content=b"cat", filename="6204ZZ.pdf")

    def search(**params):
        return client.get("/api/documents", headers=admin, params=params).json()

    assert search()["total"] == 3
    assert [d["title"] for d in search(q="鈑金")["items"]] == ["設計規範 鈑金"]
    assert [d["title"] for d in search(q="6204")["items"]] == ["外購 軸承"]  # 用檔名搜尋
    assert search(doc_type="standard")["total"] == 1
    assert [d["title"] for d in search(project_id=p["id"])["items"]] == ["馬達座"]


def test_checked_out_by_me_filter(client, admin):
    a = upload(client, admin).json()["id"]
    upload(client, admin, content=b"other")
    client.post(f"/api/documents/{a}/checkout", headers=admin)
    r = client.get("/api/documents", headers=admin, params={"checked_out_by_me": True}).json()
    assert [d["id"] for d in r["items"]] == [a]


def test_invalid_attributes_and_missing_project(client, admin):
    assert upload(client, admin, attributes="[1,2]").status_code == 422
    assert upload(client, admin, project_id="999").status_code == 404


def test_pdf_thumbnail(client, admin):
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument.new()
    pdf.new_page(842, 595)  # A4 橫式
    buf = io.BytesIO()
    pdf.save(buf)
    doc = upload(client, admin, content=buf.getvalue(), filename="drawing.pdf", doc_type="drawing_2d").json()
    assert doc["latest_version"]["preview_status"] == "done"


def test_admin_cannot_lock_themselves_out(client, admin):
    me = client.get("/api/auth/me", headers=admin).json()
    assert client.patch(f"/api/users/{me['id']}", headers=admin, json={"is_active": False}).status_code == 400
    assert client.patch(f"/api/users/{me['id']}", headers=admin, json={"role": "viewer"}).status_code == 400

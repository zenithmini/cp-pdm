import json

BEARING_FIELDS = [
    {"key": "bore", "label": "內徑", "type": "number", "unit": "mm"},
    {"key": "od", "label": "外徑", "type": "number", "unit": "mm"},
    {"key": "seal", "label": "密封", "type": "select", "options": ["開放", "ZZ", "2RS"]},
    {"key": "note", "label": "備註", "type": "text"},
]


def make_class(client, admin, name="軸承", fields=BEARING_FIELDS):
    r = client.post("/api/part-classes", headers=admin, json={"name": name, "spec_fields": fields})
    assert r.status_code == 201, r.text
    return r.json()


def make_vendor(client, admin, code="V001", name="大同軸承行"):
    r = client.post("/api/vendors", headers=admin, json={"code": code, "name": name, "phone": "02-1234-5678"})
    assert r.status_code == 201, r.text
    return r.json()


def make_part(client, headers, **fields):
    body = {"part_number": "BRG-6204ZZ", "name": "深溝滾珠軸承", "manufacturer": "NSK", "model_no": "6204ZZ", **fields}
    return client.post("/api/parts", headers=headers, json=body)


def test_part_class_field_validation(client, admin, make_user):
    eng = make_user("erin")
    assert client.post("/api/part-classes", headers=eng, json={"name": "x"}).status_code == 403  # 只有管理員
    bad = [
        [{"key": "內徑", "type": "number"}],  # 代號不能用中文
        [{"key": "a", "type": "number"}, {"key": "a", "type": "text"}],  # 重複
        [{"key": "a", "type": "date"}],  # 型別錯誤
        [{"key": "a", "type": "select"}],  # 選項欄位沒有選項
    ]
    for fields in bad:
        r = client.post("/api/part-classes", headers=admin, json={"name": "x", "spec_fields": fields})
        assert r.status_code == 422, fields


def test_create_part_validates_specs(client, admin, make_user):
    eng = make_user("erin")
    pc = make_class(client, admin)
    v = make_vendor(client, admin)

    r = make_part(client, eng, part_class_id=pc["id"], vendor_id=v["id"], specs={"bore": "20", "od": 47, "seal": "ZZ"},
                  unit_price=85, lead_time_days=7)
    assert r.status_code == 201, r.text
    part = r.json()
    assert part["specs"] == {"bore": 20.0, "od": 47.0, "seal": "ZZ"}
    assert part["vendor"]["code"] == "V001"
    assert part["part_class"]["name"] == "軸承"

    assert make_part(client, eng, part_class_id=pc["id"]).status_code == 409  # 料號重複
    for specs in ({"bore": "二十"}, {"seal": "鐵蓋"}, {"color": "黑"}):
        r = make_part(client, eng, part_number=f"X-{len(specs)}{list(specs)[0]}", part_class_id=pc["id"], specs=specs)
        assert r.status_code == 422, specs
    assert make_part(client, eng, part_number="X-9", specs={"bore": 1}).status_code == 422  # 沒分類不能填規格


def test_spec_search(client, admin):
    pc = make_class(client, admin)
    other = make_class(client, admin, name="螺絲", fields=[{"key": "size", "label": "尺寸", "type": "text"}])
    for pn, bore, seal in [("BRG-6203", 17, "ZZ"), ("BRG-6204", 20, "ZZ"), ("BRG-6205", 25, "2RS"), ("BRG-6206", 30, "ZZ")]:
        assert make_part(client, admin, part_number=pn, part_class_id=pc["id"], specs={"bore": bore, "seal": seal}).status_code == 201
    make_part(client, admin, part_number="SCR-M5", name="內六角螺絲", manufacturer="", model_no="M5x10",
              part_class_id=other["id"], specs={"size": "M5x10"})

    def search(**params):
        if "spec" in params:
            params["spec"] = json.dumps(params["spec"])
        r = client.get("/api/parts", headers=admin, params=params)
        assert r.status_code == 200, r.text
        return [p["part_number"] for p in r.json()["items"]]

    assert search(part_class_id=pc["id"], spec={"bore": {"min": 20, "max": 25}}) == ["BRG-6204", "BRG-6205"]
    assert search(part_class_id=pc["id"], spec={"bore": {"min": 20}, "seal": "ZZ"}) == ["BRG-6204", "BRG-6206"]
    assert search(q="M5") == ["SCR-M5"]
    assert search(q="nsk", part_class_id=pc["id"]) == ["BRG-6203", "BRG-6204", "BRG-6205", "BRG-6206"]
    assert client.get("/api/parts", headers=admin, params={"spec": "[1]"}).status_code == 422


def test_cannot_remove_spec_field_in_use(client, admin):
    pc = make_class(client, admin)
    make_part(client, admin, part_class_id=pc["id"], specs={"bore": 20})
    keep_bore = [f for f in BEARING_FIELDS if f["key"] != "note"]
    assert client.put(f"/api/part-classes/{pc['id']}", headers=admin, json={"name": "軸承", "spec_fields": keep_bore}).status_code == 200
    no_bore = [f for f in BEARING_FIELDS if f["key"] != "bore"]
    r = client.put(f"/api/part-classes/{pc['id']}", headers=admin, json={"name": "軸承", "spec_fields": no_bore})
    assert r.status_code == 409
    assert "bore" in r.json()["detail"]


def test_attach_datasheet_and_model(client, admin):
    part = make_part(client, admin).json()
    r = client.post(
        f"/api/parts/{part['id']}/documents",
        headers=admin,
        data={"role": "datasheet"},
        files={"file": ("6204ZZ.pdf", b"%PDF-datasheet")},
    )
    assert r.status_code == 201, r.text
    r = client.post(
        f"/api/parts/{part['id']}/documents", headers=admin, data={"role": "model"}, files={"file": ("6204ZZ.step", b"step")}
    )
    docs = r.json()["documents"]
    assert [(d["role"], d["document"]["doc_type"]) for d in docs] == [("datasheet", "catalog"), ("model", "model_3d")]
    datasheet = docs[0]["document"]
    assert datasheet["title"] == "BRG-6204ZZ 深溝滾珠軸承 規格書"
    assert datasheet["attributes"]["型號"] == "6204ZZ"

    # 文件明細顯示被哪個外購件使用
    doc = client.get(f"/api/documents/{datasheet['id']}", headers=admin).json()
    assert [p["part_number"] for p in doc["parts"]] == ["BRG-6204ZZ"]

    # 規格書檔案可以下載
    v = datasheet["latest_version"]
    assert client.get(f"/api/documents/{datasheet['id']}/versions/{v['id']}/download", headers=admin).content == b"%PDF-datasheet"

    # 解除關聯只移除連結，文件還在
    r = client.delete(f"/api/parts/{part['id']}/documents/{datasheet['id']}", headers=admin)
    assert [d["role"] for d in r.json()["documents"]] == ["model"]
    assert client.get(f"/api/documents/{datasheet['id']}", headers=admin).status_code == 200


def test_link_existing_document(client, admin):
    part = make_part(client, admin).json()
    doc = client.post(
        "/api/documents", headers=admin, data={"title": "NSK 型錄", "doc_type": "catalog"}, files={"file": ("nsk.pdf", b"cat")}
    ).json()
    url = f"/api/parts/{part['id']}/documents/link"
    r = client.post(url, headers=admin, json={"document_id": doc["id"], "role": "datasheet"})
    assert r.status_code == 200
    assert client.post(url, headers=admin, json={"document_id": doc["id"]}).status_code == 409


def test_update_part_and_viewer_readonly(client, admin, make_user):
    viewer = make_user("victor", role="viewer")
    pc = make_class(client, admin)
    part = make_part(client, admin, part_class_id=pc["id"], specs={"bore": 20}).json()
    r = client.patch(f"/api/parts/{part['id']}", headers=admin, json={"status": "discontinued", "specs": {"bore": 21, "seal": "2RS"}})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "discontinued"
    assert r.json()["specs"] == {"bore": 21.0, "seal": "2RS"}
    # 取消分類時規格必須一起清空
    assert client.patch(f"/api/parts/{part['id']}", headers=admin, json={"part_class_id": None}).status_code == 422
    assert client.patch(f"/api/parts/{part['id']}", headers=admin, json={"part_class_id": None, "specs": {}}).status_code == 200

    assert client.get(f"/api/parts/{part['id']}", headers=viewer).status_code == 200
    assert client.patch(f"/api/parts/{part['id']}", headers=viewer, json={"name": "x"}).status_code == 403
    assert make_vendor(client, admin, code="V9")["code"] == "V9"
    assert client.post("/api/vendors", headers=viewer, json={"code": "V2", "name": "x"}).status_code == 403

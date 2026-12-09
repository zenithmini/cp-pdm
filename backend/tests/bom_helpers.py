"""P4 測試共用：建立零件、組立、外購件與 BOM。"""

from tests.p3_helpers import upload


def part(client, headers, number, name="零件", doc_type="model_3d"):
    return upload(client, headers, number=number, title=name, doc_type=doc_type)


def purchased(client, headers, number="BRG-6204ZZ", name="深溝滾珠軸承", vendor_id=None):
    body = {"part_number": number, "name": name, "manufacturer": "NSK", "model_no": "6204ZZ"}
    if vendor_id:
        body["vendor_id"] = vendor_id
    r = client.post("/api/parts", headers=headers, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def put_bom(client, headers, doc_id, lines):
    return client.put(f"/api/documents/{doc_id}/bom", headers=headers, json={"lines": lines})


def get_bom(client, headers, doc_id, **params):
    r = client.get(f"/api/documents/{doc_id}/bom", headers=headers, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def release(client, headers, doc_id):
    r = client.post(f"/api/documents/{doc_id}/release", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()

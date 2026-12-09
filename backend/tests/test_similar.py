"""P5：外形特徵（D2）、STL 解析、相似文件與相似外購件。"""

import struct

import numpy as np
import pytest

from app.services.ai import similar
from app.services.versioning import VersioningError
from tests.test_ai_index_qa import upload_file
from tests.test_parts import make_class, make_part


def box(x, y, z) -> np.ndarray:
    v = np.array([[i * x, j * y, k * z] for i in (0, 1) for j in (0, 1) for k in (0, 1)], dtype=float)
    faces = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1), (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]
    return v[np.array(faces)]


def cylinder(r, h, n=48) -> np.ndarray:
    tris = []
    for i in range(n):
        a, b = 2 * np.pi * i / n, 2 * np.pi * (i + 1) / n
        p0, p1 = [r * np.cos(a), r * np.sin(a)], [r * np.cos(b), r * np.sin(b)]
        tris += [[[0, 0, 0], [*p1, 0], [*p0, 0]], [[0, 0, h], [*p0, h], [*p1, h]]]
        tris += [[[*p0, 0], [*p1, 0], [*p1, h]], [[*p0, 0], [*p1, h], [*p0, h]]]
    return np.array(tris, dtype=float)


def rotate(tris, deg=37):
    t = np.radians(deg)
    rz = np.array([[np.cos(t), -np.sin(t), 0], [np.sin(t), np.cos(t), 0], [0, 0, 1]])
    rx = np.array([[1, 0, 0], [0, np.cos(t), -np.sin(t)], [0, np.sin(t), np.cos(t)]])
    return tris @ (rz @ rx).T + 5


def stl_binary(tris) -> bytes:
    out = bytearray(b"\0" * 80) + struct.pack("<I", len(tris))
    for t in tris:
        out += struct.pack("<12fH", 0, 0, 0, *np.asarray(t, dtype=np.float32).ravel(), 0)
    return bytes(out)


def stl_ascii(tris) -> bytes:
    lines = ["solid t"]
    for t in tris:
        lines += ["facet normal 0 0 0", "outer loop", *[f"vertex {a} {b} {c}" for a, b, c in t], "endloop", "endfacet"]
    return ("\n".join(lines + ["endsolid t"])).encode()


class Sig:
    def __init__(self, d):
        self.__dict__.update(d)


def sig(tris):
    return Sig(similar.signature_from_triangles(tris))


def test_signature_basics():
    s = similar.signature_from_triangles(box(10, 20, 30))
    assert s["dims"] == pytest.approx([30, 20, 10], rel=0.05)
    assert s["volume"] == pytest.approx(6000) and s["area"] == pytest.approx(2200)
    assert len(s["d2"]) == 32 and sum(s["d2"]) == pytest.approx(1, abs=1e-4)


def test_d2_invariance_and_discrimination():
    a = sig(box(10, 20, 30))
    assert similar.geometry_distance(a, sig(rotate(box(10, 20, 30)))) < 0.08
    scaled = similar.geometry_distance(a, sig(box(20, 40, 60)))
    other = similar.geometry_distance(a, sig(cylinder(5, 60)))
    assert scaled < other and other > 0.25


def test_parse_stl_formats():
    tris = box(1, 2, 3)
    assert np.allclose(similar.parse_stl(stl_binary(tris)), tris)
    assert np.allclose(similar.parse_stl(stl_ascii(tris)), tris)
    with pytest.raises(VersioningError):
        similar.parse_stl(b"not a mesh")


def test_validate_browser_signature():
    good = {"dims": [1, 3, 2], "volume": 6, "area": 22, "d2": [1] * 32}
    v = similar.validate_signature(good)
    assert v["dims"] == [3, 2, 1] and sum(v["d2"]) == pytest.approx(1)
    for bad in ({**good, "d2": [1] * 5}, {**good, "dims": [0, 0, 0]}, {**good, "d2": [-1] * 32}, {"dims": "x"}):
        with pytest.raises(VersioningError):
            similar.validate_signature(bad)


def test_similar_documents_from_stl(client, admin, make_user):
    a = upload_file(client, admin, "RSH320AB0000", "固定座", "model_3d", "a.stl", stl_binary(box(10, 20, 30)))
    b = upload_file(client, admin, "RSH320AC0000", "固定座 加長", "model_3d", "b.stl", stl_ascii(rotate(box(10, 21, 30))))
    upload_file(client, admin, "RSH320AD0000", "軸", "model_3d", "c.stl", stl_binary(cylinder(5, 60)))
    s = upload_file(client, admin, "RSH320AE0000", "托架", "model_3d", "d.step", b"ISO-10303-21;")

    out = client.get(f"/api/documents/{a['id']}/similar", headers=admin).json()
    assert out["has_geometry"]
    top = out["items"][0]
    assert top["id"] == b["id"] and top["score"] > 0.8 and any("外形相似" in r for r in top["reasons"])
    assert all(i["title"] != "軸" or i["score"] < top["score"] for i in out["items"])

    # STEP：瀏覽器回寫特徵後也能比對
    vid = s["latest_version"]["id"]
    assert client.get(f"/api/documents/{s['id']}/versions/{vid}/geometry", headers=admin).json()["exists"] is False
    hint = client.get(f"/api/documents/{s['id']}/similar", headers=admin).json()
    assert hint["has_geometry"] is False and "3D 預覽" in hint["geometry_hint"]
    viewer = make_user("viewer", role="viewer")
    g = similar.signature_from_triangles(box(10, 20, 31))
    r = client.put(f"/api/documents/{s['id']}/versions/{vid}/geometry", headers=viewer, json=g)
    assert r.status_code == 200 and r.json()["saved"]
    out = client.get(f"/api/documents/{s['id']}/similar", headers=admin).json()
    assert {i["id"] for i in out["items"][:2]} == {a["id"], b["id"]}
    # 伺服器算過的 STL 不會被瀏覽器覆蓋
    va = a["latest_version"]["id"]
    assert client.put(f"/api/documents/{a['id']}/versions/{va}/geometry", headers=admin, json=g).json()["saved"] is False
    assert client.put(f"/api/documents/{a['id']}/versions/{vid}/geometry", headers=admin, json=g).status_code == 404


def test_similar_documents_by_name(client, admin):
    a = upload_file(client, admin, "RSH320AB0000", "馬達固定座", "drawing_2d", "a.pdf", b"%PDF")
    b = upload_file(client, admin, "RSH320AC0000", "馬達固定座（左）", "drawing_2d", "b.pdf", b"%PDF")
    upload_file(client, admin, "RSH320AD0000", "蓋板", "drawing_2d", "c.pdf", b"%PDF")
    items = client.get(f"/api/documents/{a['id']}/similar", headers=admin).json()["items"]
    assert [i["id"] for i in items] == [b["id"]] and "名稱相似" in items[0]["reasons"][0]


def test_similar_parts(client, admin):
    pc = make_class(client, admin)
    base = make_part(client, admin, part_class_id=pc["id"], specs={"bore": 20, "od": 47, "seal": "ZZ"}).json()
    near = make_part(client, admin, part_number="BRG-6204-2RS", model_no="6204-2RS", part_class_id=pc["id"], specs={"bore": 20, "od": 47, "seal": "2RS"}).json()
    far = make_part(client, admin, part_number="BRG-6310", name="大型軸承", model_no="6310", part_class_id=pc["id"], specs={"bore": 50, "od": 110, "seal": "開放"}).json()
    make_part(client, admin, part_number="SCR-M8", name="內六角螺絲", model_no="M8x20", manufacturer="")
    items = client.get(f"/api/parts/{base['id']}/similar", headers=admin).json()
    ids = [i["id"] for i in items]
    assert ids[0] == near["id"] and (far["id"] not in ids or ids.index(far["id"]) > 0)
    assert "內徑" in items[0]["reasons"][0] and "同廠牌" in items[0]["reasons"]

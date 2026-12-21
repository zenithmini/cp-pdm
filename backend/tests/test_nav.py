"""P82：個人選單設定（常用釘選）。"""

from tests.test_service import ok

U = "/api/auth/me/nav"


def test_pins_save_validate_and_per_user(client, admin, make_user):
    eng = make_user("eng")
    vw = make_user("view", role="viewer")
    assert ok(client.get(U, headers=eng)) == {"pins": []}
    assert ok(client.put(U, headers=eng, json={"pins": ["spc", "gauges", "spc", "control-plans"]})) == {"pins": ["spc", "gauges", "control-plans"]}
    assert ok(client.get(U, headers=eng))["pins"] == ["spc", "gauges", "control-plans"]
    assert ok(client.get(U, headers=vw))["pins"] == []
    assert client.put(U, headers=eng, json={"pins": [f"k{i}" for i in range(16)]}).status_code == 422
    assert client.put(U, headers=eng, json={"pins": ["../x"]}).status_code == 422
    assert client.put(U, headers=eng, json={"pins": "spc"}).status_code == 422
    assert client.put(U, headers=eng, json={"pins": [1]}).status_code == 422
    assert ok(client.put(U, headers=vw, json={"pins": ["documents"]}))["pins"] == ["documents"]
    assert ok(client.put(U, headers=eng, json={"pins": []}))["pins"] == []
    assert ok(client.get(U, headers=vw))["pins"] == ["documents"]
    assert client.get(U).status_code == 401

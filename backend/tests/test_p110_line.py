"""P110 LINE 通知與查詢：綁定、合併與重試、夜間與用量、彙整、查詢範圍，以及訊息不含內部資料。"""

import json
from datetime import date, timedelta

import httpx
import pytest

from app.db import SessionLocal
from app.models import LineAccount, LineCode, LineEvent, LineNotice, LinePush, Machine, Notification, User
from app.services.line import cards, config, sender
from tests import line_helpers as lh
from tests.line_helpers import uid, words
from tests.p3_helpers import upload
from tests.test_p109_sales import act, inbox, ok, order, rep, req, sync, team  # noqa: F401  team 是 fixture

pytestmark = pytest.mark.job_permissions


@pytest.fixture(autouse=True)
def world(monkeypatch):
    return lh.install(monkeypatch)


def statuses(model=LinePush):
    with SessionLocal() as db:
        return [x.status for x in db.query(model).order_by(model.id)]


def code_for(client, h, status=200):
    return ok(client.post("/api/line/me/code", headers=h), status)


# ---------------------------------------------------------------- 綁定


def test_bind_flow(client, team, world):  # noqa: F811
    h, ids = team
    me = ok(client.get("/api/line/me", headers=h["sam"]))
    assert me["available"] and not me["bound"] and {k["key"] for k in me["kinds"]} == {"request", "order", "inquiry", "service", "digest"}
    ok(client.get("/api/line/me", headers=h["buy"]))
    code_for(client, h["buy"], 403)  # 看不到需求單與訂單的人不用綁定
    c = code_for(client, h["sam"])
    assert c["url"].startswith("https://line.me/R/oaMessage/%40123abcde/?%E7%B6%81%E5%AE%9A%20") and len(c["code"]) == 9
    with SessionLocal() as db:
        assert c["code"].replace("-", "") not in str([x.code_hash for x in db.query(LineCode)])
    # 沒綁定的人問什麼都只看到綁定方式
    assert "請先綁定" in world.ask(uid(1), "訂單 大成") and "請先綁定" in words(world.event(uid(1), "follow"))
    assert "綁定完成" in world.ask(uid(1), f"綁定 {c['code'].lower()}")
    assert ok(client.get("/api/line/me", headers=h["sam"]))["bound"]
    # 只能用一次；過期不能用；舊的碼在產生新的之後失效
    assert "不正確或已過期" in world.ask(uid(2), f"綁定 {c['code']}")
    old, new = code_for(client, h["sue"]), code_for(client, h["sue"])
    assert "不正確或已過期" in world.ask(uid(2), f"綁定{old['code']}")
    world.later(11)
    assert "不正確或已過期" in world.ask(uid(2), f"綁定 {new['code']}")
    # 一個 LINE 只能綁一個帳號
    again = code_for(client, h["sue"])
    assert "已經綁定「Sam」" in world.ask(uid(1), f"綁定 {again['code']}")
    assert "綁定完成" in world.ask(uid(2), f"綁定　{again['code']}")
    # 換手機：新的取代舊的，並在 PDM 提醒本人
    c = code_for(client, h["sam"])
    assert "綁定完成" in world.ask(uid(3), f"綁定 {c['code']}")
    assert "請先綁定" in world.ask(uid(1), "待處理") and any("LINE 綁定已換成" in t for t in inbox(ids["sam"]))
    # 解除要再確認一次
    assert "要解除綁定嗎" in world.ask(uid(3), "解除綁定")
    assert "已解除綁定" in world.ask(uid(3), "確定解除綁定")
    assert not ok(client.get("/api/line/me", headers=h["sam"]))["bound"]
    # 封鎖官方帳號
    world.event(uid(2), "unfollow", replyToken=None)
    assert not ok(client.get("/api/line/me", headers=h["sue"]))["bound"] and any("LINE 通知已停止" in t for t in inbox(ids["sue"]))


def test_guess_limit_signature_and_replay(client, team, world):  # noqa: F811
    h, _ = team
    c = code_for(client, h["sam"])
    for i in range(5):
        assert "不正確" in world.ask(uid(7), f"綁定 AAAA-AAA{i + 2}")
    assert "太多次" in world.ask(uid(7), f"綁定 {c['code']}")  # 猜錯太多次，正確的也不收
    assert "綁定完成" in world.ask(uid(1), f"綁定 {c['code']}")  # 不影響其他人
    # 簽章不對、群組、重送、斷線期間的舊查詢都不處理
    assert world.event(uid(1), text="說明", sign="wrong") == []
    assert world.event(uid(1), text="說明", source={"type": "group", "groupId": "C1", "userId": uid(1)}) == []
    assert len(world.event(uid(1), text="說明", eid="01SAME")) == 1
    assert world.event(uid(1), text="說明", eid="01SAME") == []
    assert world.event(uid(1), text="說明", age=600) == []
    assert world.event("not-a-user", text="說明") == []


def test_parse():
    from app.services.line.chat import parse

    assert parse("訂單　大同") == ("訂單", "大同", 1) and parse(" 訂單 大同 工業|3") == ("訂單", "大同 工業", 3)
    assert parse("訂單#12") == ("訂單#", "12", 1) and parse("訂單#x")[0] == "訂單"
    assert parse("待辦")[0] == "待處理" and parse("HELP")[0] == "說明" and parse("？")[0] == "說明"
    assert parse("解除綁定")[0] == "解除綁定" and parse("綁定 AB12-CD34") == ("綁定", "AB12-CD34", 1)
    assert parse("B-1001") == ("", "B-1001", 1) and parse("")[0] == ""


# ---------------------------------------------------------------- 通知


def test_request_notices(client, team, world):  # noqa: F811
    h, ids = team
    me = lh.bind(ids["sam"], 1)
    lh.bind(ids["sue"], 2)
    rid = req(client, h["sam"])["id"]
    assert world.flush() == []  # 自己開的單不用通知自己
    t = act(client, h["mgr"], rid, "dispatch", owner_id=ids["eng"], promised_on="2026-12-22", reason="手上有急件", note="順便檢查法蘭")["task"]
    assert world.fake.pushes == [] and world.tick()["sent"] == 0  # 還在合併時間內
    [p] = world.flush()
    said = words(p)
    assert p["to"] == me and "需求單已派工" in said and "SR-2026-0001" in said and "大成精機" in said and "外形圖" in said
    assert "Eng" in said and "2026-12-22" in said and "2026-12-18" in said
    assert "https://pdm.test/sales-requests?id=" in json.dumps(p)
    # 短時間內的變動合併成一則
    ok(client.put(f"/api/tasks/{t['id']}", headers=h["mgr"], json={"due_date": "2026-12-24", "reason": "等客戶尺寸"}))
    rep(client, h["eng"], t["id"], "done")
    [p] = world.flush()
    assert p["messages"][0]["contents"]["type"] == "carousel" and len(p["messages"]) == 1
    assert "預計完成日有變" in words(p) and "已完成，請你確認" in words(p) and "等 2 件" in p["messages"][0]["altText"]
    act(client, h["sam"], rid, "reject", text="少標總高")
    act(client, h["mgr"], rid, "ask", text="總高要標到哪裡？成本會增加")
    [p] = world.flush()
    assert "請你補充" in words(p) and "成本" not in words(p) and "總高" not in words(p)
    assert statuses() == ["sent"] * 3 and set(statuses(LineNotice)) == {"sent"}
    with SessionLocal() as db:  # 送完不留內容
        assert all(x.payload is None for x in db.query(LinePush)) and all(x.card == {} for x in db.query(LineNotice))


def test_order_notices_and_risk_once(client, team, world):  # noqa: F811
    h, ids = team
    lh.bind(ids["sam"], 1)
    o = order(client, h["eng"], sales_id=ids["sam"], due_on="2026-12-30", special="單價 88000，請勿外流")
    [p] = world.flush()
    assert "藍單已登錄，請核對" in words(p) and "RT-200 ×2" in words(p) and "88000" not in words(p)
    body = {"due_on": "2027-01-15", "lines": [{"model": "RT-200", "quantity": 3, "spec": "成本 12345"}], "reason": "客戶延後，毛利太低"}
    ok(client.put(f"/api/sales-orders/{o['id']}", headers=h["mgr"], json=body))
    [p] = world.flush()
    said = words(p)
    assert "訂單有變更" in said and "2027-01-15" in said and "2026-12-30" in said and "機型與數量" in said
    assert "毛利" not in said and "12345" not in said
    # 可能延誤只通知一次
    ok(client.put(f"/api/sales-orders/{o['id']}", headers=h["mgr"], json={"expected_on": "2027-01-20", "reason": "料件太貴"}))
    [p] = world.flush()
    assert "訂單可能延誤" in words(p) and "晚於交期 5 天" in words(p) and "太貴" not in words(p)
    assert "預計出貨" in words(p) and "2027-01-20（比交期晚 5 天）" in words(p)
    sync()
    assert world.flush() == []


def test_mute_and_permission_changes(client, admin, team, world):  # noqa: F811
    h, ids = team
    lh.bind(ids["sam"], 1)
    ok(client.put("/api/line/me", headers=h["sam"], json={"muted": ["order"]}))
    ok(client.put("/api/line/me", headers=h["sam"], json={"muted": ["x"]}), 422)
    o = order(client, h["eng"], sales_id=ids["sam"])
    assert world.flush() == []
    ok(client.put("/api/line/me", headers=h["sam"], json={"muted": []}))
    # 送出前訂單換人負責、帳號停用：不送
    ok(client.put(f"/api/sales-orders/{o['id']}", headers=h["mgr"], json={"special": "加急", "reason": "客戶要求"}))
    ok(client.put(f"/api/sales-orders/{o['id']}", headers=h["mgr"], json={"sales_id": ids["sue"]}))
    assert world.flush() == [] and statuses(LineNotice) == ["skipped"]
    order(client, h["eng"], sales_id=ids["sam"], number="B-2")
    ok(client.patch(f"/api/users/{ids['sam']}", headers=admin, json={"is_active": False}))
    assert world.flush() == []
    assert "不能查詢" in world.ask(uid(1), "訂單") and "B-2" not in world.ask(uid(1), "B-2")


def test_retry_and_errors(client, team, world):  # noqa: F811
    h, ids = team
    lh.bind(ids["sam"], 1)
    order(client, h["eng"], sales_id=ids["sam"])
    # 逾時不確定有沒有送達：用同一把 key 再試；LINE 回 409 代表收過了
    world.fake.next = [httpx.ReadTimeout("t"), (500, "error"), (409, "The retry key is already accepted")]
    assert world.flush() == []
    assert world.tick()["sent"] == 0 and len(world.fake.keys) == 1  # 還沒到重試時間
    world.later(3)
    world.tick()
    world.later(5)
    assert world.tick()["sent"] == 1
    assert len(world.fake.keys) == 3 and len(set(world.fake.keys)) == 1 and statuses() == ["sent"]
    # 內容不被接受就放棄；金鑰失效時保留到修好
    order(client, h["eng"], sales_id=ids["sam"], number="B-2")
    world.fake.next = [(400, "The request body has 1 error(s)")]
    world.flush()
    assert statuses()[-1] == "failed"
    order(client, h["eng"], sales_id=ids["sam"], number="B-3")
    world.fake.token_ok = False
    world.flush()
    assert statuses()[-1] == "pending"
    world.fake.token_ok = True
    world.later(5)
    world.tick()
    assert statuses()[-1] == "sent"
    # 23 小時還沒成功就放棄
    order(client, h["eng"], sales_id=ids["sam"], number="B-4")
    world.fake.next = [(500, "x")] * 50
    world.flush()
    world.go(10, 15)
    world.tick()
    assert statuses()[-1] == "failed"


def test_two_workers_do_not_send_twice(client, team, world):  # noqa: F811
    h, ids = team
    lh.bind(ids["sam"], 1)
    order(client, h["eng"], sales_id=ids["sam"])
    world.later(3)
    with SessionLocal() as a, SessionLocal() as b:
        [p] = sender.bundle(a, world.now)
        assert sender.bundle(b, world.now) == []
        other = b.get(LinePush, p.id)
        assert other.attempts == 0
        b.rollback()
        assert sender.deliver(a, p, world.now) and not sender.deliver(b, other, world.now)
    assert len(world.fake.pushes) == 1


# ---------------------------------------------------------------- 夜間、假日、用量與彙整


def test_quiet_hours_and_digest(client, admin, team, world):  # noqa: F811
    h, ids = team
    lh.bind(ids["sam"], 1)
    lh.bind(ids["sue"], 2)
    world.go(11, 21)  # 星期五晚上
    order(client, h["eng"], sales_id=ids["sam"], due_on="2026-12-12")
    rid = req(client, h["sam"])["id"]
    act(client, h["mgr"], rid, "dispatch", owner_id=ids["eng"], promised_on="2026-12-18")
    assert world.flush() == []
    for d, hour, minute in ((12, 9, 0), (13, 9, 0), (14, 8, 0)):  # 週末與星期一 8:30 之前
        world.go(d, hour, minute)
        world.tick()
    assert world.fake.pushes == []
    world.go(14, 8, 31)
    world.tick()
    [p] = world.fake.pushes  # 沒有事情的人不送
    said = words(p)
    assert p["to"] == uid(1) and "12/14 早上彙整" in said and "藍單等你核對（1）" in said and "交期有狀況" in said
    assert "上次彙整之後的變動（1）" in said and "預計完成 12/18" in said and "請核對" not in said  # 等你核對的不重複列
    world.later(1)
    world.tick()
    assert len(world.fake.pushes) == 1 and sorted(statuses(LineNotice)) == ["sent", "skipped"]
    # 主機中午才開機：不補送
    world.go(15, 13)
    world.tick()
    assert len(world.fake.pushes) == 1


def test_digest_off_gets_plain_notice(client, team, world):  # noqa: F811
    h, ids = team
    lh.bind(ids["sam"], 1, muted=["digest"])
    world.go(9, 22)
    order(client, h["eng"], sales_id=ids["sam"])
    assert world.flush() == []
    world.go(10, 8, 31)
    world.tick()
    [p] = world.fake.pushes
    assert "藍單已登錄" in words(p) and "彙整" not in words(p)


def test_quota(client, admin, team, world):  # noqa: F811
    h, ids = team
    lh.bind(ids["sam"], 1)
    world.go(10, 14)
    world.fake.limit, world.fake.used = 100, 80
    rid = req(client, h["sam"])["id"]
    act(client, h["mgr"], rid, "dispatch", owner_id=ids["eng"], promised_on="2026-12-18")
    assert world.flush() == [] and statuses(LineNotice) == ["pending"]  # 八成：不急的併入彙整
    order(client, h["eng"], sales_id=ids["sam"])
    assert len(world.flush()) == 1  # 要核對的照樣馬上送
    with SessionLocal() as db:
        assert sender.known(db, world.now)["used"] == 81
        world.fake.token_ok = False  # 這時查不到用量：已送出的那一則不能漏算
        u = sender.usage(db, world.now + timedelta(hours=2))
        assert u["used"] == 81 and u["error"]
        world.fake.token_ok = True
    admins = inbox(1)
    assert sum("八成" in t for t in admins) == 1
    world.go(11, 8, 31)
    world.tick()
    assert "需求單已派工" in words(world.fake.pushes[-1])
    # 用完：只在 PDM 通知，並提醒管理員一次；查詢照常
    world.fake.used = 100
    world.go(11, 10)
    for n in ("B-2", "B-3"):
        order(client, h["eng"], sales_id=ids["sam"], number=n)
        assert world.flush() == []
    assert statuses(LineNotice)[-2:] == ["skipped"] * 2 and sum("已用完" in t for t in inbox(1)) == 1
    assert sum("藍單已登錄" in t for t in inbox(ids["sam"])) == 3
    world.go(11, 21)
    order(client, h["eng"], sales_id=ids["sam"], number="B-4")
    assert world.flush() == [] and statuses(LineNotice)[-1] == "pending"
    sent = len(world.fake.pushes)
    world.go(14, 8, 31)
    world.tick()  # 夜間留下的也結案，不會等到下個月才一次跳出來
    assert len(world.fake.pushes) == sent and "pending" not in statuses(LineNotice)
    assert "B-2" in world.ask(uid(1), "訂單")


def test_monthly_limit_response(client, team, world):  # noqa: F811
    h, ids = team
    lh.bind(ids["sam"], 1)
    order(client, h["eng"], sales_id=ids["sam"])
    world.fake.next = [(429, "You have reached your monthly limit.")]
    world.flush()
    assert statuses() == ["skipped"] and statuses(LineNotice) == ["skipped"]
    order(client, h["eng"], sales_id=ids["sam"], number="B-2")
    assert world.flush() == [] and len(world.fake.keys) == 1  # 不再嘗試
    with SessionLocal() as db:  # 呼叫太頻繁則會再試
        assert not sender.api.LineError(429, "The API rate limit has been exceeded. Try again later.").out_of_quota
        assert sender.level(sender.usage(db, world.now)) == "full"


# ---------------------------------------------------------------- 查詢


def test_queries_follow_pdm_scope(client, team, world):  # noqa: F811
    h, ids = team
    sam, sue, head = (lh.bind(ids[n], i) for i, n in enumerate(("sam", "sue", "head"), 1))
    for i in range(7):
        order(client, h["eng"], sales_id=ids["sam"], number=f"A-{i}", customer="大同工業", due_on=f"2026-12-{15 + i}", special="底價 5000")
    order(client, h["eng"], sales_id=ids["sue"], number="S-1", customer="秘密客戶", due_on="2026-12-20")
    said = world.ask(sam, "訂單")
    assert "共 7 筆，第 1／2 頁" in said and "A-0" in said and "S-1" not in said and "下一頁" in said
    assert "第 2／2 頁" in world.tap(sam, "訂單|2")
    assert "找不到" in world.ask(sam, "訂單 秘密") and "S-1" in world.ask(head, "訂單 秘密")
    # 用編號猜別人的訂單
    with SessionLocal() as db:
        from app.models import SalesOrder

        sid = db.query(SalesOrder).filter_by(number="S-1").one().id
    assert "找不到這筆資料" in world.tap(sam, f"訂單#{sid}")
    said = world.tap(sue, f"訂單#{sid}")
    assert "秘密客戶" in said and "設計出圖" in said and "採購加工" in said and "2026-12-20" in said
    assert "底價" not in world.ask(sam, "A-3") and "大同工業" in world.ask(sam, "a-3")
    assert "14 天內到交期" in world.ask(sam, "交期") and "藍單等你核對（7）" in world.ask(sam, "待處理")
    # 需求單
    rid = req(client, h["sam"], note="報價成本 9999")["id"]
    said = world.ask(sam, "需求單 SR-2026-0001")
    assert "待派工" in said and "9999" not in said
    assert "找不到" in world.tap(sue, f"需求單#{rid}") and "目前沒有" in world.ask(sue, "需求單")
    assert "可以這樣問" in world.ask(sam, "你好") and "可以這樣問" in world.ask(sam, "說明")


def machine(client, admin, customer="大成精機", serial="RT-1"):
    doc = upload(client, admin, f"RT900{serial[-1]}000", title="四軸轉台組立")
    client.post(f"/api/documents/{doc['id']}/release", headers=admin, json={})
    m = ok(client.post("/api/machines", headers=admin, json={"serial": serial, "model_document_id": doc["id"], "customer": customer}), 201)
    with SessionLocal() as db:  # 直接設成已出貨；凍結組態不是這裡要測的
        db.get(Machine, m["id"]).status, db.get(Machine, m["id"]).shipped_on = "shipped", date(2026, 12, 1)
        db.commit()


def owns(client, admin, uid_):
    ok(client.put("/api/sales-orders/customers", headers=admin, json={"items": [{"customer": "大成精機", "user_id": uid_}]}))


def test_service_quality_and_inquiry(client, admin, team, world):  # noqa: F811
    h, ids = team
    sam = lh.bind(ids["sam"], 1)
    owns(client, admin, ids["sam"])
    machine(client, admin)
    o = ok(client.post("/api/service/orders", headers=admin, json={
        "serial": "RT-1", "type": "repair", "problem": "分度不準，賠償 30000", "scheduled_on": "2026-12-10"}))
    q = ok(client.post("/api/quality/issues", headers=admin, json={
        "title": "客戶抱怨報價", "description": "廠內失誤", "machine_id": o["machine"]["id"], "category": "accuracy"}))
    [p] = world.flush()
    said = words(p)
    assert "客戶機台開立服務工單" in said and "客戶機台有品質異常" in said and "精度" in said and "維修" in said and q["number"] in said
    assert not any(x in said for x in ("30000", "賠償", "分度不準", "抱怨", "失誤"))
    said = world.ask(sam, "維修 大成")
    assert o["number"] in said and "分度不準" not in said and "找不到" in world.ask(sam, "維修 賠償")
    # 逾期工單與保固進彙整
    world.go(11, 8, 31)
    world.tick()
    assert "服務工單逾期（1）" in words(world.fake.pushes[-1])
    ok(client.put(f"/api/service/orders/{o['id']}", headers=admin, json={"action": "更換軸承，成本 8000"}))
    ok(client.post(f"/api/service/orders/{o['id']}/complete", headers=admin, json={}))
    world.go(11, 10)
    [p] = world.flush()
    assert "服務工單已完成" in words(p) and "8000" not in words(p)


def test_inquiry_reply(client, admin, team, world):  # noqa: F811
    h, ids = team
    lh.bind(ids["sam"], 1)
    q = ok(client.post("/api/inquiries", headers=h["sam"], json={
        "customer": "大成精機", "title": "五軸轉台詢價", "assignee_id": ids["eng"], "reply_due": "2026-12-18",
        "items": [{"key": "table_rpm", "op": ">=", "value": 50, "priority": "must"}]}), 201)
    ok(client.post(f"/api/inquiries/{q['id']}/submit", headers=h["sam"]))
    ok(client.put(f"/api/inquiries/{q['id']}/evaluation", headers=h["eng"], json={
        "verdict": "conditional", "reply": "可以做，報價另計", "internal_note": "毛利 40%", "summary": "成本偏高"}))
    ok(client.post(f"/api/inquiries/{q['id']}/reply", headers=h["eng"]))
    [p] = world.flush()
    said = words(p)
    assert "詢價已有評估結果" in said and "有條件可行" in said and "五軸轉台詢價" in said
    assert not any(x in said for x in ("毛利", "成本", "報價另計"))


def test_warranty_threshold_once(client, admin, team, world):  # noqa: F811
    h, ids = team
    lh.bind(ids["sam"], 1)
    owns(client, admin, ids["sam"])
    machine(client, admin)
    world.go(10, 8, 31)
    world.tick()  # 還沒有事情
    assert world.fake.pushes == []
    ok(client.put("/api/service/machines/RT-1/warranty", headers=admin, json={"warranty_until": "2027-01-10", "warranty_note": "合約"}))
    world.go(11, 8, 31)
    world.tick()
    assert "保固快到期（1）" in words(world.fake.pushes[-1]) and "剩 30 天" in words(world.fake.pushes[-1])
    world.go(14, 8, 31)
    world.tick()
    assert len(world.fake.pushes) == 1


def test_card_whitelist():
    with pytest.raises(ValueError):
        cards.Card("order", "x", rows=(("單價", "100"),))
    with pytest.raises(ValueError):
        cards.Card("cost", "x")
    c = cards.Card("order", "訂單可能延誤", "B-1", "大成", "RT ×1", (("交期", "2026-12-20"),), ("設計出圖超過預定日 2 天",), "warn",
                   "/orders?id=1", ("order", 1))
    assert cards.load(json.loads(json.dumps(c.data()))) == c
    many = cards.notices([c] * 14, True)
    assert len(many["contents"]["contents"]) == 11 and "還有 4 件" in words(many) and len(json.dumps(many, ensure_ascii=False).encode()) < 50_000


# ---------------------------------------------------------------- 管理


def test_admin_page(client, admin, team, world, monkeypatch):  # noqa: F811
    h, ids = team
    for path, method in (("settings", "get"), ("check", "post"), ("menu", "post"), ("test", "post"), ("menu.png", "get")):
        assert getattr(client, method)(f"/api/line/{path}", headers=h["mgr"]).status_code == 403
    s = ok(client.get("/api/line/settings", headers=admin))
    assert s["missing"] == [] and s["webhook_url"] == "https://relay.test/webhook" and not s["relay"]["running"]
    assert {u["display_name"] for u in s["unbound"]} == {"Sam", "Sue", "Head"}  # 還沒綁定的業務
    assert "test-token" not in str(s) and lh.SECRET not in str(s)
    got = {x["name"]: x for x in ok(client.post("/api/line/check", headers=admin))["items"]}
    assert got["官方帳號"]["ok"] and not got["Webhook 網址"]["ok"] and not got["中繼連線"]["ok"] and not got["聊天室選單"]["ok"]
    ok(client.post("/api/line/webhook", headers=admin))
    ok(client.post("/api/line/menu", headers=admin))
    first = world.fake.default_menu
    ok(client.post("/api/line/menu", headers=admin))
    assert world.fake.default_menu != first and list(world.fake.menus) == [world.fake.default_menu]  # 舊的刪掉
    m = world.fake.menus[world.fake.default_menu]
    assert len(m["menu"]["areas"]) == 6 and m["image"][:4] == b"\x89PNG" and len(m["image"]) < 1_000_000
    with SessionLocal() as db:
        config.put(db, config.RELAY, {"connected": True, "at": sender.utcnow().isoformat(), "since": None})
        db.commit()
    monkeypatch.setattr("app.services.line.admin.utcnow", lambda: world.now)
    got = {x["name"]: x["ok"] for x in ok(client.post("/api/line/check", headers=admin))["items"]}
    assert all(got.values()) and got["Webhook 測試"]
    # 設定
    base = {"enabled": True, "digest_time": "09:00", "quiet_from": "19:30", "combine_minutes": 5, "show_link": False}
    assert ok(client.put("/api/line/settings", headers=admin, json=base))["settings"] == base
    for bad in ({"digest_time": "25:00"}, {"digest_time": "13:00"}, {"quiet_from": "09:00"}, {"combine_minutes": 99}):
        ok(client.put("/api/line/settings", headers=admin, json=base | bad), 422)
    # 測試發送、解除別人的綁定、停用
    ok(client.post("/api/line/test", headers=admin), 409)
    lh.bind(1, 9)
    ok(client.post("/api/line/test", headers=admin))
    assert "測試訊息" in words(world.fake.pushes[-1])
    lh.bind(ids["sam"], 1)
    order(client, h["eng"], sales_id=ids["sam"])
    aid = next(a["id"] for a in ok(client.get("/api/line/settings", headers=admin))["accounts"] if a["user"]["display_name"] == "Sam")
    ok(client.delete(f"/api/line/accounts/{aid}", headers=admin))
    world.later(3)
    assert world.flush() == [] and statuses(LineNotice) == []
    ok(client.put("/api/line/settings", headers=admin, json=base | {"enabled": False}))
    assert world.tick() == {} and "停用" in world.ask(uid(9), "訂單") and not ok(client.get("/api/line/me", headers=h["sam"]))["available"]


def test_not_configured(client, team, world, monkeypatch):  # noqa: F811
    from app.config import get_settings

    h, ids = team
    lh.bind(ids["sam"], 1)
    monkeypatch.setattr(get_settings(), "line_access_token", "")
    order(client, h["eng"], sales_id=ids["sam"])
    assert statuses(LineNotice) == [] and world.tick() == {}
    ok(client.post("/api/line/me/code", headers=h["sue"]), 409)


def test_purge(client, team, world):  # noqa: F811
    h, ids = team
    lh.bind(ids["sam"], 1)
    order(client, h["eng"], sales_id=ids["sam"])
    world.flush()
    world.ask(uid(1), "說明")
    with SessionLocal() as db:
        sender.purge(db, world.now + timedelta(days=89))
        assert db.query(LinePush).count() == 1 and db.query(LineEvent).count() == 0
        sender.purge(db, world.now + timedelta(days=91))
        assert db.query(LinePush).count() == 0 and db.query(LineNotice).count() == 0
        assert db.query(LineAccount).count() == 1 and db.query(User).count() > 1 and db.query(Notification).count()

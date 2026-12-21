"""測試跨過台灣時間午夜：模組載入時算的「今天」不能落後真實時鐘（發行時間）。"""

import sys
from datetime import timedelta

from app.services import reports
from tests.clock import freeze_today
from tests.test_machines import machine, model

T = reports.today()


def test_stale_today_is_refreshed_before_each_test(client, admin, monkeypatch):
    top, *_ = model(client, admin)  # 剛發行（真實時鐘）
    me = sys.modules[__name__]

    # 模擬模組在昨天（午夜前）載入：固定成舊日期時，出貨日當天結束早於發行時間，凍結組態失敗
    me.T = reports.today() - timedelta(days=1)
    monkeypatch.setattr(reports, "today", lambda: me.T)
    r = client.post("/api/machines", headers=admin, json={"serial": "OLD-1", "model_document_id": top["id"], "status": "shipped"})
    assert r.status_code == 409 and "還沒有發行版" in r.json()["detail"]

    # 每個測試開始時重算：T 跟上真實日期，同一筆資料就能凍結
    stale = me.T
    freeze_today(monkeypatch, me)
    assert me.T == stale + timedelta(days=1) == reports.today()
    m = machine(client, admin, "NEW-1", top)
    assert m["shipped_on"] == me.T.isoformat() and m["config_frozen_at"]

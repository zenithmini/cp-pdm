"""測試用「今天」：每個測試開始時依真實時鐘重算，整個測試內固定不變。

模組載入時算一次的日期在完整測試跨過台灣時間午夜後會落後真實時鐘，
發行時間（真實時鐘）就會晚於「出貨日當天結束」，凍結組態等判斷因此失敗。
"""

from app.services import reports

_real_today = reports.today


def freeze_today(monkeypatch, module) -> None:
    module.T = _real_today()
    monkeypatch.setattr(reports, "today", lambda: module.T)

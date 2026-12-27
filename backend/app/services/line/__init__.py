"""LINE 通知與查詢（P110）。

- 訊息只放客戶與案件名稱、狀態、日期：一律用 cards.Card 產生，欄位有限定；金額、成本、圖面、備註與原因都不放
- notices：各模組發生事情時記下來（同一個交易）；sender：每分鐘合併後送出；digest：工作日早上一則彙整
- chat：處理 LINE 送來的查詢與綁定；PDM 不對外開放，由 app/tools/line_relay.py 主動連到 Cloudflare 中繼取回
- 金鑰只在 .env；PDM 的系統內通知不受影響，LINE 停用或額度用完時照常
"""

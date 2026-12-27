# PDM 的 LINE 中繼

PDM 主機不對外開放，LINE 又一定要呼叫一個公開網址，所以在公司的 Cloudflare 帳號放一個小程式當中繼：

```
LINE ──POST /webhook──▶ 中繼（Cloudflare Worker）◀──WebSocket 由 PDM 主動連出── PDM 的 line 服務
PDM ──通知與回覆──▶ api.line.me（不經過中繼）
```

- 中繼用 Channel secret 驗證簽章，通過才轉給 PDM；PDM 會再驗證一次。
- PDM 回報收到才回 LINE 200。PDM 沒有連線時回 503，LINE 開啟「Webhook redelivery」時會稍後重送。
- 中繼不保存訊息、不留請求紀錄，也沒有發送訊息的權杖。
- 只保留最新的一條 PDM 連線。測試機與正式機要各建一個中繼。

## 部署

在 PDM 主機的 `deploy` 資料夾執行：

```
./line-relay.sh
```

| 用法 | 說明 |
|---|---|
| `./line-relay.sh` | 建立或更新，並把網址與連線金鑰寫進 `.env` |
| `./line-relay.sh --name pdm-line-relay-test` | 用另一個名稱（測試機） |
| `./line-relay.sh --rotate` | 換一把連線金鑰 |
| `./line-relay.sh --status` | 查看 PDM 有沒有連線 |

申請步驟見說明中心「設定 LINE 通知」。

## 開發

需要 Node.js 22.19 以上。

```
npm ci
npm test
npm run check
```

`npm test` 用 Cloudflare 的本機執行環境，不需要帳號。`npm run check` 只檢查能不能部署，不會真的上傳。

# 公司憑證

使用公司正式憑證時，把憑證與私鑰放在這個資料夾：

- `pdm.crt`：憑證（含中繼憑證鏈，PEM 格式）
- `pdm.key`：私鑰（PEM 格式，不要加密碼）

再在 `deploy/.env` 設定 `PDM_TLS=/certs/pdm.crt /certs/pdm.key`，執行 `docker compose up -d caddy`。

這個資料夾裡的憑證與私鑰不會被提交到 git（見 .gitignore）。

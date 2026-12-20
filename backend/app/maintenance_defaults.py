# ruff: noqa: E501
"""P71 例行維護的內建項目（依 deploy/上線檢查清單.md 第 11 節）。

每筆：(code, 頻率, 標題, 操作步驟, 預期結果, 相關頁面, 自動檢查)
自動檢查：system_status / verify / backup / ldap / cad / disk；空白＝人工。
內容改版時把 REV 加 1，「載入預設項目」會更新沒改過的項目。
"""

REV = 1

ITEMS = [
    ("weekly.system", "weekly", "系統狀態全部正常", "開啟「設定 → 系統狀態」，確認沒有紅色項目；有黃色項目依提示處理", "資料庫、檔案儲存、背景工作、備份、AD、CAD Worker 都正常", "/system", "system_status"),
    ("weekly.verify", "weekly", "verify.sh 部署檢查通過", "在主機 deploy 資料夾執行 ./verify.sh；結果會自動寫回上線驗收與這裡", "全部通過或不適用（結束代碼 0）", "/go-live", "verify"),
    ("weekly.backup", "weekly", "備份在 26 小時內成功", "「系統狀態」的備份項目；失敗時看 docker compose logs backup", "最近一次備份成功且在 26 小時內", "/system", "backup"),
    ("weekly.ldap", "weekly", "AD 人員同步在 26 小時內", "「系統狀態」的 AD 項目；超過一天沒同步時在「使用者」頁按「立即同步」", "AD 服務帳號正常、最近同步在一天內（未使用 AD 時自動略過）", "/system", "ldap"),
    ("weekly.cad", "weekly", "CAD Worker 沒有累積失敗工作", "「設定 → CAD Worker」看連線狀態與失敗工作，看原因後重試", "Worker 連線中、沒有失敗工作", "/cad-worker", "cad"),
    ("monthly.disk", "monthly", "主機磁碟空間", "「系統狀態」的磁碟空間；剩餘不到 15% 時清理或擴充", "剩餘空間足夠", "/system", "disk"),
    ("monthly.nas", "monthly", "NAS 備份空間", "登入 NAS 管理介面查看備份資料夾使用量與剩餘空間，記錄數字", "剩餘空間可再存 3 個月以上的備份", "", ""),
    ("monthly.update", "monthly", "更新系統映像", "在主機 deploy 資料夾執行：docker compose pull && docker compose up -d --build；完成後跑一次 ./verify.sh", "更新後 verify.sh 全部通過", "", ""),
    ("quarterly.restore", "quarterly", "還原演練", "依上線檢查清單第 8 步，用最近的備份在另一台主機執行 restore.sh；抽查幾份文件能開啟", "還原成功；記錄花費時間並附截圖", "", ""),
    ("quarterly.accounts", "quarterly", "停用離職同仁帳號", "「設定 → 帳號權限檢查」：看異常檢查（久未登入、停用帳號仍在群組），離職同仁用「離職交接」移轉工作後停用", "異常檢查沒有錯誤；離職同仁都已交接並停用", "/access-review", ""),
    ("quarterly.apikeys", "quarterly", "檢查 API 金鑰", "「設定 → API 金鑰」：停用不再使用的金鑰，確認每把金鑰都有負責人與用途", "只留下使用中的金鑰", "/api-keys", ""),
    ("yearly.cert", "yearly", "公司憑證到期前更新", "向 IT 取得新憑證放到 deploy/certs/，執行 docker compose restart caddy；同仁電腦確認信任新憑證", "瀏覽器顯示新憑證到期日，同仁連線正常", "", ""),
]

# PDM 工程資料管理系統

設計單位用的圖面、3D 模型、外購件資料、設計規範與表單管理系統。目前完成 **P1 基礎文件庫**、**P2 外購件庫＋規範表單**、**P3 發行流程**、**P4 BOM 與 ERP 介面**、**P5 AI 輔助**、**P6 CAD Worker**、**P7 上線準備**。

| 階段 | 內容 | 狀態 |
| --- | --- | --- |
| P1 基礎文件庫 | 帳號權限、專案分類、上傳下載、簽入簽出、版本歷史與還原、縮圖、STEP/STL/glTF/PDF 線上檢視、搜尋、NAS 批次匯入 | ✅ 完成 |
| P2 外購件庫＋規範表單 | 供應商、外購件分類與自訂規格欄位、規格範圍搜尋、規格書／3D 模型掛載、文件發行與開新版次、設計規範與表單範本頁 | ✅ 完成 |
| P3 發行流程 | 群組與審核流程範本（可依專案指定）、審核單與我的待辦、數字版次與圖號綁定、ECR/ECN、系統內通知與 Email、稽核紀錄查詢 | ✅ 完成 |
| P4 BOM 與 ERP 介面 | BOM（手動編輯、Excel 匯入、組立 STEP 解析）、多階展開、Where-used、BOM 匯出 Excel、打包下載、ERP API 金鑰與 webhook、CAD Worker 介面 | ✅ 完成 |
| P5 AI 輔助 | 規範／型錄問答（附出處）、圖面與規格書資料擷取（人工確認才寫入）、版本比較與 ECN 變更摘要、送審前檢查、相似件搜尋；支援 Claude、GPT、Gemini、Grok、公司內部本機模型與手動模式 | ✅ 完成 |
| P6 CAD Worker | Windows 主機用 SolidWorks／AutoCAD 自動轉檔：工程圖與 DWG 轉 PDF、零件與組立轉 STEP／STL 與縮圖、組立 BOM 回寫、自訂屬性回寫；管理頁監看佇列與 Worker | ✅ 完成（需在 Windows 主機實機驗證） |
| P7 上線準備 | HTTPS 反向代理（內部憑證或公司憑證）、下載連結不帶登入憑證、登入失敗限制、正式環境設定檢查、每日自動備份到 NAS 與還原腳本、系統狀態頁、上線檢查清單 | ✅ 完成 |
| P8 審核流程進階 | 平行會簽（同一關多個群組都要通過）、條件分支（依審核種類／文件類型／專案決定要不要走某一關）、代理簽核（請假時指定代理人，紀錄寫明代理） | ✅ 完成 |
| P9 AD 登入 | 同仁用公司 Windows 帳號登入、依 AD 群組自動建帳號與給角色、審核群組可對應 AD 群組同步成員、每日同步停用離職人員、保留本機帳號備援 | ✅ 完成（需在公司 AD 實機驗證） |

## 架構

```
瀏覽器 ──────────┐
                  ├─ Caddy（HTTPS）──┬─ Next.js 前端
Windows CAD Worker┘                  └─ /api/* ── FastAPI 後端 ──┬─ PostgreSQL（pgvector）
（主動領工作）                                                   ├─ MinIO（實體檔案）
                                                                 ├─ Redis ── Celery Worker（縮圖、索引）
                         backup（每日）── pg_dump＋檔案 ── NAS ──┘
```

```
backend/
  app/
    models.py              資料模型（User、Project、Document、DocumentVersion、FileObject、CheckOut、AuditLog）
    services/versioning.py 版次規則：建立、簽出、簽入、還原、發行、開新版次、作廢（所有版次邏輯都在這裡）
    services/parts.py      外購件規格驗證與規格搜尋
    services/previews.py   縮圖產生
    services/cad.py        CAD Worker 工作佇列、參考檔、衍生檔與 BOM／屬性回寫
    services/ai/           AI 輔助：供應者（providers）、設定、全文索引與搜尋、問答、擷取、差異與摘要、送審前檢查、相似件
    api/                   REST API（auth、users、projects、documents、vendors、parts）
    import_nas.py          NAS 批次匯入工具
    storage.py             檔案儲存（MinIO / 本機）
  alembic/                 資料表 migration（後端啟動時自動套用）
  tests/                   pytest
cad-worker/                Windows CAD Worker（Python，SolidWorks／AutoCAD 轉接器；安裝見 cad-worker/install.md）
frontend/
  src/app/                 頁面（文件庫、文件明細、專案、使用者）
  src/components/          上傳、簽入、3D 檢視器
deploy/docker-compose.yml  一鍵部署
```

## 部署（公司內網）

需要一台裝好 Docker 的 Linux 主機（建議 4 核心、16 GB RAM，磁碟依圖檔量配置），以及放備份的 NAS 共用資料夾。**正式上線請逐項照 [deploy/上線檢查清單.md](deploy/上線檢查清單.md) 做**，以下是摘要：

```bash
cd deploy
```

```bash
cp .env.example .env && chmod 600 .env   # 修改所有密碼、PDM_SITE_ADDRESS、PDM_BACKUP_DIR
```

```bash
docker compose up -d --build
```

開啟 `https://<PDM_SITE_ADDRESS>`，用 `.env` 裡的 `PDM_ADMIN_USERNAME` / `PDM_ADMIN_PASSWORD` 登入，**登入後先點右上角名字到「我的帳號」改密碼**，再建立同仁帳號（或讓同仁自行申請，見「帳號申請與密碼」），再到「系統狀態」確認各項正常。

- **HTTPS**：前面由 Caddy 處理。預設 `PDM_TLS=internal` 自建內部憑證，同仁電腦要匯入一次根憑證；有公司憑證就放進 `deploy/certs/` 並設定 `PDM_TLS=/certs/pdm.crt /certs/pdm.key`。`/api` 直接轉給後端，大檔下載不經過前端。只想試用時可設 `PDM_CADDYFILE=Caddyfile.http` 走純 HTTP。
- **登入安全**：檔案連結、縮圖、預覽用 HttpOnly Cookie 驗證（只在讀取時有效），網址不帶登入憑證；同一帳號或 IP 15 分鐘內登入失敗 10 次會暫停 15 分鐘，失敗紀錄在稽核紀錄。`PDM_ENV=production` 時，密碼仍是範例值或太弱，後端會拒絕啟動。
- **MinIO 管理介面**只開在主機本機（`127.0.0.1:9001`），需要時用 SSH 通道：`ssh -L 9001:127.0.0.1:9001 主機`。
- **系統狀態頁**（管理員）：資料庫、檔案儲存、磁碟、背景工作、Email（可寄測試信）、最近一次備份、CAD Worker、AI。

### 文件編號與版次（沿用公司現有編碼）

- 正式版次是 **00、01、02…**，第一次發行是 00 版
- 圖面與 3D 的版次就是**圖號末兩碼**：上傳時填完整圖號 `RSH320AB0003`，系統存成圖號主體 `RSH320AB00`＋版次 `03`；改版後完整圖號自動變成 `RSH320AB0004`
- 搜尋時輸入完整圖號或圖號主體都找得到
- 零件（SLDPRT）與工程圖（SLDDRW）同號時，因為類型不同，是兩份文件，各自有版次
- 規範、表單等其他文件的編號不含版次，另外顯示「00 版」
- 發行前每次簽入會留下工作版本，畫面顯示「03 版・第 2 次修改」，只在系統內部使用
- 留空則自動編號（圖面 `DOC-000001-00`，其他 `DOC-000001`）

在 `.env` 加上 `PDM_DOC_NUMBER_PATTERN`（正規表示式，套用在完整圖號上），系統就會檢查手動輸入的編號，例如：

```bash
PDM_DOC_NUMBER_PATTERN='^[A-Z0-9]{10,20}$'
```

其他設定：`PDM_REVISION_SCHEME=alpha` 改用字母版次（A、B、C…，依 ASME Y14.35 跳過 I、O、Q、S、X、Z）；`PDM_REVISION_IN_NUMBER_TYPES` 決定哪些類型的版次綁定在編號末碼（預設 `drawing_2d,model_3d`）。

### 從 NAS 匯入既有圖檔

把 NAS 資料夾唯讀掛載進後端容器（在 `backend` 服務加上 `volumes: ["/mnt/nas/圖面:/import:ro"]`），先用 `--dry-run` 檢查：

```bash
docker compose exec backend python -m app.import_nas /import --dry-run --report /tmp/report.csv
```

確認沒問題後正式匯入（範例：第一層資料夾當專案代號、從檔名開頭擷取現有編號、舊圖直接標成已發行；`RSH320AB0003 主殼.SLDPRT` 會變成圖號 `RSH320AB0003`（03 版）、名稱「主殼」）：

```bash
docker compose exec backend python -m app.import_nas /import --user admin --folder-as-project --number-regex '^([A-Z0-9]+)\s' --released --report /tmp/report.csv
```

- 同一個圖號主體的多個檔案（`…0002`、`…0003`）會匯入成同一份文件的版本歷史，依版次由舊到新
- `--released`：匯入的舊圖直接標成已發行（稽核紀錄記為「匯入發行」）；不加則是工作中，之後要送審
- 原始路徑記在自訂屬性「來源路徑」
- 可以重複執行：已匯入（同檔名、同內容）的檔案會跳過，適合分批匯入
- 自動略過 `Thumbs.db`、`~$` 暫存檔、`.bak`、NAS 資源回收筒
- 匯入完成後，用 `docker compose cp backend:/tmp/report.csv .` 取回報表

### 外購件庫

1. 管理員先到「外購件分類」建立分類與規格欄位（例：軸承 → 內徑 mm、外徑 mm、密封：開放／ZZ／2RS）
2. 到「供應商」建立往來廠商
3. 在「外購件庫」新增外購件、填規格，並在明細頁上傳規格書與 3D 模型（會建立成一般文件，有版本管理）
4. 搜尋時選分類，就會出現依規格篩選的條件（數字欄位可以填範圍）

外購件料號規則可用 `PDM_PART_NUMBER_PATTERN` 設定，用法同文件編號。

### 審核流程與發行

第一次啟動會自動建立群組「審核人員」（成員：初始管理員）與「預設流程」（一關、任一人核准），裝好就能送審。正式使用前請管理員：

1. **使用者管理**：幫同仁填 Email（審核通知用）
2. **群組／職務**：建立「設計主管」「品保」等群組並加入成員；人員異動時只要改群組
3. **審核流程**：建立範本，每一關指定群組與核准方式（任一人核准／全部成員核准），可以設為預設
   - **平行會簽**：一關可以加入多個群組，例如「設計主管（任一人）＋品保（全部成員）」，每個群組都通過才過關；同時屬於兩個群組的人簽一次就兩邊都算
   - **條件分支**：每一關可以設定套用條件（審核種類：文件發行／變更申請；文件類型；專案），都不選代表每次都要審。送審時不符合的關卡自動跳過，稽核紀錄會記下跳過了哪些關卡；一次送多份文件時，只要有一份符合就要走這一關
   - **屬性條件**：可以指定「屬性有填」「屬性沒填」（文件的自訂屬性名稱，例如有填「外包廠商」才走採購關、沒填才走自製確認），編輯時會列出文件用過的屬性名稱；空白或只有空格算沒填
4. **專案與分類**：專案可以指定審核流程，沒指定的用預設範本

使用方式：

- 文件明細頁按「送審」，或在文件庫勾選多份文件一起送審；送審後文件鎖定
- 審核人在「我的待辦」與右上角鈴鐺看到待辦，核准或退回（退回要填原因）
- 關卡依序進行。退回時選擇方式：
  | 方式 | 結果 |
  | --- | --- |
  | 退回到前面的關卡 | 退到上一關或指定的更前面關卡；從那一關起之後的關卡都要重簽。審核紀錄依「第 N 輪」保留，之前的簽核不會刪除 |
  | 退回送審人修改 | 審核單不結案，文件回到工作中可以簽出修改（ECR 可以編輯）。送審人的待辦出現這張單，改好簽入後按「重新送出」，同一張單從退回的那一關接著審，前面已通過的關卡不用重簽，送審版本自動換成最新版本並記在稽核紀錄。也可以「撤回結案」。退回修改期間這些文件不能另外送審 |
  | 不同意並結案 | 審核單以「已退回」結束（例如 ECR 不同意變更），要再送需重新送審 |
- 重新送出時關卡沿用原本的，不會依修改後的屬性重新判斷條件；需要重新判斷時請撤回結案後重新送審
- 送審人在審核中也可以撤回
- 最後一關通過就自動發行，發行人記為最後核准者；不能審核自己送出的單
- 修改審核流程範本只影響之後的送審，進行中的審核單沿用送審當時的關卡
- **代理簽核**：請假或出差前到「代理人設定」指定代理人與期間（管理員也可以替別人設定）。期間內輪到你簽的審核單會出現在代理人的待辦（標示「代理 某某」），代理人核准或退回時，審核紀錄與稽核紀錄寫明「代理」，並通知被代理人；本人仍然可以自己簽。代理人不能代簽自己送出的單，也不能再轉代理；同一個人的代理期間不能重疊。代理期間的「今天」以 `PDM_TIMEZONE`（預設 `Asia/Taipei`）計算
- 管理員的「直接發行」會略過審核，只給匯入的舊圖使用，稽核紀錄另外標記；可用 `PDM_ALLOW_DIRECT_RELEASE=false` 關閉
- 「設計規範」「表單範本」頁預設只列出已發行文件；表單範本可以直接下載最新發行版

### 工程變更 ECR / ECN

1. **ECR（變更申請）**：在「變更管理」提出，填原因與受影響文件後送審，走專案的審核流程
2. ECR 核准後按「開立 ECN」；也可以不經 ECR 直接開 ECN
3. **執行 ECN**：受影響文件從最新發行版開新版次（例如 `RSH320AB0000` → `RSH320AB0001`），版次掛上 ECN 編號
4. 工程師修改、簽入後送審；審核單會自動帶上 ECN
5. 所有受影響文件的新版次都發行後，ECN 自動結案，ECR 一併結案

導入初期仍可在已發行文件按「開新版次」直接改版；要強制所有改版都經過 ECN，設定 `PDM_REQUIRE_ECN_FOR_REVISE=true`。

### AD 登入（公司 Windows 帳號）

在 `.env` 設定 `PDM_LDAP_*`（範例與說明見 `deploy/.env.example`，步驟見 `deploy/上線檢查清單.md` 第 9 節）後重新啟動：

- 同仁在登入頁輸入 AD 帳號密碼（`COMPANY\帳號`、`帳號@網域` 或直接 `帳號` 都可以），第一次登入自動建立 PDM 帳號，姓名、Email 從 AD 帶入
- 角色依 AD 群組決定：`PDM_LDAP_ADMIN_GROUP` → 管理員、`PDM_LDAP_ENGINEER_GROUP` → 工程師、`PDM_LDAP_VIEWER_GROUP` → 唯讀，同時在多個群組時取最高；群組裡的群組也算。三個都不在的人不能登入
- AD 帳號的姓名、Email、密碼、角色只能在 AD 改；管理員在 PDM 仍可以停用（停用後即使 AD 有效也不能登入，同步不會恢復）
- 「群組／職務」可以填「對應 AD 群組」，成員由 AD 自動同步（登入時與每日同步），沒填的群組照舊手動管理
- 每天 `PDM_LDAP_SYNC_HOUR` 點（背景 Worker 附帶排程）同步：建立角色群組裡還沒登入過的人（審核群組才排得到他們），停用已離開群組、在 AD 被停用或刪除的人；AD 連不上時整批中止，不會停用任何人。也可以在「使用者管理」或「系統狀態」按「立即同步」
- 本機帳號（初始管理員、外部協力人員）照常用 PDM 密碼登入，AD 故障時用初始管理員登入處理；既有本機帳號可以在「使用者管理」→「改用 AD 登入」轉換（不能轉換自己）
- 密碼一律經加密連線送到 AD：正式環境要求 `ldaps://` 或 StartTLS，並驗證 DC 憑證（`PDM_LDAP_CA_FILE`）
- 「系統狀態」的 AD 登入項目檢查服務帳號與最近同步；「測試 AD 帳號」可以查任何人會拿到的角色與群組，設定時用來排查
- 登入失敗次數限制同樣適用 AD 帳號，也避免 AD 帳號因 PDM 被猜密碼而遭 AD 鎖定

### 帳號申請與密碼（不使用 AD 時）

沒有啟用 AD 登入時，同仁可以自己申請帳號，密碼由本人設定與保管；不需要每個人都有 Email。

- **申請帳號**：登入頁「申請帳號」填帳號、姓名、單位、密碼（Email 選填）。送出後通知所有管理員，管理員在「使用者管理」最上方「待核准的申請」選角色（預設唯讀）後核准，或拒絕（帳號直接刪除）。核准前用正確密碼登入也會被擋下
- **改密碼**：右上角點自己的名字進「我的帳號」，可以改密碼與姓名、單位、Email
- **忘記密碼**：登入頁「忘記密碼」填帳號送出，管理員收到通知，在「使用者管理」看到「申請重設密碼」標記；確認是本人後按「產生臨時密碼」，**當面或口頭告知**（不要寄到單位共用信箱）。不論帳號存不存在，送出後的回應都一樣，避免被拿來試帳號
- **強制改密碼**：管理員建立的帳號、管理員改過或重設的密碼，本人下次登入只能先到「我的帳號」改成自己的密碼，改完才能使用其他功能
- 申請帳號與忘記密碼同一個 IP 每小時各最多 5 次；`PDM_ALLOW_SIGNUP=false` 可以關閉申請帳號，改由管理員建立。啟用 AD 登入後自動關閉申請帳號，忘記密碼改為提示洽 IT

### Email 通知

在 `.env` 填公司 SMTP（Microsoft 365、Gmail 或公司郵件主機）：`PDM_SMTP_HOST`、`PDM_SMTP_PORT`、`PDM_SMTP_USER`、`PDM_SMTP_PASSWORD`、`PDM_SMTP_FROM`，並把 `PDM_APP_BASE_URL` 設成同仁連得到的網址（信件裡的連結會用它）。沒有設定 SMTP 時只在系統內通知。寄信由背景 Worker 處理，寄送失敗不影響審核。

通知時機：輪到某一關 → 該群組成員；核准或退回 → 送審人；ECN 執行與結案 → 文件建立者與 ECR 提出人。

### BOM（物料清單）

3D 模型與 2D 圖面的明細頁有「BOM」與「被引用」兩個分頁；外購件明細頁也有「被引用」。

- **BOM 屬於版本**：發行版的 BOM 跟著凍結；簽入新工作版本、開新版次時自動複製上一版的 BOM。只有「工作中」的文件能改 BOM。
- **三種建立方式**（都會先預覽對應結果，確認才寫入，並取代現有 BOM）：
  1. **編輯 BOM**：搜尋文件或外購件，或直接輸入料號（儲存時自動對應）
  2. **匯入 Excel**：SolidWorks／Inventor 匯出的 BOM（.xlsx）。系統自動找表頭：
     | 欄位 | 可辨識的表頭 |
     | --- | --- |
     | 項次 | 項次、序號、ITEM NO.、ITEM |
     | 料號 | 料號、圖號、品號、PART NUMBER、PART NO. |
     | 名稱 | 名稱、品名、描述、DESCRIPTION |
     | 數量 | 數量、用量、QTY.、QUANTITY（沒有就以 1 計） |
     | 單位／備註 | 單位、UNIT／備註、REMARK、NOTE |

     支援多階：有「階層／LEVEL」欄時依它判斷，否則依項次（`1.2.3` 是第 3 階）；數量是每個上一階的用量。表頭前可以有標題列。本系統「多階匯出」的 Excel 可以直接匯回。
  3. **從 STEP 產生**：解析組立 STEP（AP203／AP214／AP242）的整棵產品結構，同一子件出現幾次就是數量。文件本身是 STEP 時可直接使用，否則另外上傳。
- **多階匯入的子組立**（Excel 與 STEP）：這份文件寫入第一階；底下有子件的行是子組立，預覽列出每個子組立的處理方式，勾選的會在同一次寫入（任何一份失敗就整批不寫）：
  | 狀態 | 說明 | 預設 |
  | --- | --- | --- |
  | 新增 | 子組立文件目前沒有 BOM | 勾選 |
  | 相同 | 與目前的 BOM 一樣 | 不需寫入 |
  | 有差異 | 顯示新增、移除、數量改變幾項，展開可以看內容 | 不勾，確認後再勾 |
  | 不能修改 | 已發行、被別人簽出，或會造成循環參照；只顯示差異 | 不能勾 |
  | 找不到文件 | PDM 沒有這個圖號的文件（不會自動建立） | 不能勾；建好文件後再匯入一次即可 |

  同一個子組立在 BOM 中出現多次時只處理一次；內容不同會提示採用哪一個項次的內容。稽核紀錄的 BOM 變更會註明是從哪個組立匯入的。
- **料號對應**：料號取名稱開頭（`PDM_BOM_NUMBER_REGEX`，預設 `^([A-Za-z0-9][A-Za-z0-9._-]*)`，「RSH320AB0003 主殼」→ RSH320AB0003）。先找文件（完整圖號或圖號主體都可以，同號時優先 3D 模型），再找外購件料號。找不到的行標成「未對應」（紅色），可以點「對應」手動指定；送審時會提醒但不阻擋。
- **多階展開**：子組立用它最新發行版的 BOM（沒有發行版就用最新版本），顯示累計數量；循環參照會標示並停止展開。
- **匯出 Excel**：單階或多階（項次以 1.2.3 表示階層）。單階匯出的檔案可以直接再匯入。
- **打包下載**：整個 BOM 樹的檔案（含同圖號的 2D 圖面）打包成 zip，每份取最新發行版，沒有發行版的用最新版本；附 `BOM.xlsx`（多階 BOM 與檔案清單，標示未發行的檔案）。
- **被引用（Where-used）**：列出用到這份文件／外購件的組立（只看各組立的最新版本），可往上展開到頂層。

### ERP 串接

預設用「BOM 匯出 Excel」交換資料。需要系統直接串接時，管理員在「API 金鑰」建立用途為「ERP 查詢」的金鑰（完整金鑰只顯示一次，資料庫只存 SHA-256），呼叫時 Header 帶 `X-API-Key`：

| 介面 | 說明 |
| --- | --- |
| `GET /api/erp/bom/{圖號}?levels=1` | 只回傳**已發行**的 BOM。完整圖號（RSH320AA0001）指定版次；圖號主體（RSH320AA00）取最新發行版；`levels=0` 展開到底，子組立只展開發行版 |
| `GET /api/erp/items/{料號}` | 圖號的最新發行版次，或外購件的廠牌、型號、供應商、單價、交期 |

```bash
curl -H "X-API-Key: pdm_xxxxxxxx_..." https://pdm.example.local/api/erp/bom/RSH320AA0000?levels=0
```

**Webhook（選用）**：設定 `PDM_WEBHOOK_URL`（與 `PDM_WEBHOOK_SECRET`）後，有 BOM 的文件發行時系統會 POST：

```json
{"event": "bom.released", "number": "RSH320AA0001", "base_number": "RSH320AA00", "title": "主機組立",
 "doc_type": "model_3d", "revision": "01", "released_at": "…", "lines": [{"find_no": "1", "kind": "document",
 "number": "RSH320AB0003", "name": "主殼", "revision": "03", "quantity": 1, "unit": "PCS", "children": []}]}
```

Header `X-PDM-Signature: sha256=<HMAC-SHA256(PDM_WEBHOOK_SECRET, 原始 body)>`，接收端請用同一把密鑰驗證。通知在資料庫寫入後由背景 Worker 送出，失敗只記錄在日誌，不影響發行。

### CAD Worker

SolidWorks 與 AutoCAD 原檔由一台 Windows 主機上的 CAD Worker 處理（安裝、常駐方式與手動驗證清單見 [cad-worker/install.md](cad-worker/install.md)）：

```
上傳／簽入 .sldprt .sldasm .slddrw .dwg ─▶ PDM 建立轉檔工作（相同內容不重複轉）
Windows Worker：領工作 ─▶ 下載原檔＋參考檔（原始檔名、同一資料夾）─▶ SolidWorks／accoreconsole ─▶ 回傳結果
PDM：存衍生檔（PDF／STEP／STL）、縮圖、外形特徵 ─▶ 寫 BOM ─▶ 屬性變成「待確認的資料建議」
```

| 原檔 | 預覽 | 回寫 |
| --- | --- | --- |
| 零件 .sldprt | STEP 3D、縮圖 | 自訂屬性 |
| 組立 .sldasm | STEP 3D、縮圖 | 第一階 BOM（依檔案＋組態彙總，排除抑制與「排除於 BOM」的元件）、自訂屬性 |
| 工程圖 .slddrw | PDF（所有圖頁）、縮圖 | 工程圖與參考模型的自訂屬性 |
| AutoCAD .dwg | PDF（所有配置頁）、縮圖 | — |

- **金鑰**：管理員在「API 金鑰」建立用途為「CAD Worker」的金鑰。CAD Worker 金鑰與 ERP 金鑰互相不能使用對方的介面。
- **參考檔**：SolidWorks 依檔名找參考件。組立會一起下載 BOM 子件（遞迴），工程圖會一起下載同圖號的 3D 文件。第一次匯入組立時還沒有 BOM，建議零件與組立一起匯入；缺參考件時 BOM 料號改用檔名，結果會附註。
- **屬性對照**：在「CAD Worker」管理頁設定 SolidWorks 屬性對應的 PDM 欄位（名稱、說明、自訂屬性），預設：描述／Description／名稱 → 名稱、材質／Material → 材質、表面處理／Finish → 表面處理、設計者／DrawnBy → 設計者。可選擇空白欄位自動套用；已有值且不同的列為建議，由使用者套用或忽略。
- **BOM 政策**：預設「以 CAD 為準」，每次簽入組立檔都覆寫 BOM；可改成「只在 BOM 空白時寫入」。已發行且有 BOM 的版本一律不覆寫。
- **重試**：工作有 10 分鐘租約，Worker 每分鐘回報心跳；Worker 當掉或逾時會自動交給下一次領取，最多 3 次。檔案損毀等永久錯誤不重試。
- **管理頁「CAD Worker」**：佇列統計、各 Worker 最後心跳（超過 5 分鐘標示離線）、失敗工作與重試、「回補既有圖檔」（把所有還沒轉過的 SolidWorks／DWG 最新版本排入佇列，導入時或 NAS 匯入後使用）。文件頁也有「重新轉檔」。

Worker 介面（`X-API-Key`，用途 CAD Worker）：

| 介面 | 說明 |
| --- | --- |
| `POST /api/cad/jobs/claim` | 領一件工作（`kinds` 限定這台能處理的種類）；沒有工作回 204 |
| `GET /api/cad/files/{file_id}` | 下載處理中工作的原檔或參考檔 |
| `POST /api/cad/jobs/{id}/heartbeat` | 延長租約 |
| `POST /api/cad/jobs/{id}/complete` | multipart：`attempt`、`result`（JSON：bom、properties、notes）、檔案 pdf／step／stl／png |
| `POST /api/cad/jobs/{id}/fail` | 回報失敗，`permanent=true` 不重試 |

P4 的 `POST /api/documents/{文件ID}/bom/cad` 仍可用（CAD Worker 金鑰），給自行開發的工具直接回寫組立結構。

### AI 輔助

AI 的結果一律是「建議」或「草稿」，人工確認後才會寫入正式資料。管理員在「AI 設定」選擇供應者；未設定前所有 AI 功能隱藏（版本比較、送審前檢查的基本規則、相似件不需要 AI，一直都能用）。

| 功能 | 說明 |
| --- | --- |
| AI 助理（規範問答） | 只根據系統內的設計規範、型錄與外購件規格書回答，每句標示出處（文件、版次、頁碼），點出處直接開啟文件預覽到該頁 |
| AI 擷取資料 | 文件頁讀圖面標題欄（名稱、材質、表面處理、比例、設計者、日期；圖號與版次用來核對），外購件頁讀規格書（品名、廠牌、型號、分類規格欄位）。逐欄顯示「目前值 → 建議值」，可以修改後套用或忽略。可開啟「上傳後自動擷取」 |
| 版本比較 | 文件頁「版本比較」：任選兩個版本，列出檔案與 BOM 的新增、刪除、數量變更 |
| ECN 變更摘要 | ECN 頁「產生變更摘要」：系統算出各文件前後版本差異，AI 寫成變更說明草稿，編輯後存到 ECN |
| 送審前檢查 | 送審視窗：BOM 未對應或用到作廢件、內容引用已作廢的規範、檔名圖號／版次與系統不一致；勾選 AI 時另外讀標題欄比對。只提示，不阻擋送審 |
| 相似件 | 文件頁「相似件」：3D 外形（STL 由伺服器計算；STEP 在瀏覽器 3D 預覽開啟一次後自動計算）加名稱相似度。外購件頁：同分類規格接近、品名／型號相似 |

**供應者比較**

| 供應者 | 金鑰（環境變數） | 讀掃描 PDF | 問答出處 | 資料送往 |
| --- | --- | --- | --- | --- |
| Claude（Anthropic） | `PDM_ANTHROPIC_API_KEY` | 可以（直接讀 PDF） | 原生引用 | `api.anthropic.com` |
| GPT（OpenAI） | `PDM_OPENAI_API_KEY` | 可以（直接讀 PDF） | [編號] 標示 | `api.openai.com` |
| Gemini（Google） | `PDM_GEMINI_API_KEY` | 可以（直接讀 PDF） | [編號] 標示 | `generativelanguage.googleapis.com` |
| Grok（xAI） | `PDM_XAI_API_KEY` | 送文字層＋前 2 頁圖片 | [編號] 標示 | `api.x.ai` |
| 本機模型（Ollama） | 不需要；`PDM_OLLAMA_URL` | 只讀文字層 | [編號] 標示 | 公司內部主機，資料不出公司 |
| 手動模式 | 不需要 | 由使用者附檔 | [編號] 標示 | 使用者自己的 AI 對話 |

- **金鑰**：向各家開發者平台申請 API 金鑰（Anthropic Console、OpenAI Platform、Google AI Studio、xAI Console），API 用量與 Claude Pro、ChatGPT Plus 等聊天訂閱**分開計費**。金鑰只放在 `deploy/.env`，不存資料庫，網頁只顯示「已設定／未設定」。
- **聊天訂閱不能給伺服器呼叫**：沒有 API 金鑰時選「手動模式」，系統整理好提示與參考資料，使用者按「複製提示」貼到自己的 Claude（或其他 AI）對話；擷取與標題欄檢查再把 AI 回覆的 JSON 貼回系統，變更摘要把文字貼回草稿。
- **連外網址**：公司防火牆要允許後端與 Worker 連到上表「資料送往」的網址（只開用到的供應者）。
- **模型名稱**：預設值寫在 `backend/app/services/ai/settings.py`，可以在「AI 設定」直接修改。各家推出新模型或停用舊模型時，請依官方文件的模型清單更新（設定錯誤時問答會顯示「找不到模型」）。
- **各功能可以用不同供應者**：例如問答用本機模型（規範內容不出公司），擷取用 Claude（能讀掃描圖面）。
- **本機模型**：`docker compose --profile ai-local up -d` 啟動 Ollama，再下載模型（問答與擷取建議 `qwen3` 等支援中文的模型；向量用 `bge-m3`）。也可以把 `PDM_OLLAMA_URL` 指向另一台有 GPU 的主機。
- **向量搜尋**：預設只用關鍵字搜尋（中文雙字詞＋BM25），不需要額外服務。管理員開啟向量搜尋後，段落會用 Ollama、OpenAI 或 Gemini 建立向量，與關鍵字結果混合排序；切換向量來源會自動重建索引。
- **索引**：設計規範、型錄、外購件規格書在簽入、發行、掛到外購件後自動重建；「AI 設定」可以看索引狀態並「全部重建」。掃描 PDF 沒有文字層時標示為「無文字層」，不能用於問答（擷取仍可以用能讀 PDF 的供應者）。
- **用量**：「AI 設定」列出每月每位使用者的請求次數與 token；可以設定每月 token 上限。所有 AI 問答、擷取、套用與設定變更都記在稽核紀錄。

### 稽核紀錄

管理員在「稽核紀錄」可以依使用者、對象、動作、日期篩選，並匯出 CSV（Excel 可直接開啟）。每份文件的「操作紀錄」分頁列出這份文件的所有操作。

### 備份與還原

`backup` 容器每天（`PDM_BACKUP_CRON`，預設 02:30）把資料備份到 `PDM_BACKUP_DIR`（主機上掛載的 NAS 資料夾）：

- **資料庫**：`pg_dump` 完整備份成 `db/pdm-日期時間.dump`，保留 `PDM_BACKUP_KEEP_DAYS` 天（預設 30 天，至少保留最近 3 份），備份後會檢查檔案可讀。
- **檔案**：MinIO 的檔案增量複製到 `files/`。檔案以內容的 SHA-256 命名、不會被覆寫，所以每天只複製新增的檔案；系統刪除的檔案仍留在備份裡。
- **防呆**：NAS 資料夾裡要有 `.pdm-backup-target` 標記檔，NAS 沒掛上時備份會失敗，而不是寫到本機磁碟。
- **結果**：顯示在「系統狀態」頁。失敗或超過 26 小時沒有成功備份會標示紅色，失敗時通知所有管理員（有設定 SMTP 時也寄信）。

```bash
docker compose run --rm backup backup.sh   # 立即備份一次
```

```bash
./restore.sh                               # 還原最新備份（會停止服務、還原資料庫與檔案、再啟動）
```

```bash
./restore.sh pdm-20261209-023000.dump      # 還原指定日期
```

`.env` 要另外安全保存，還原時需要同一份密碼。上線前與之後每季，請依上線檢查清單在另一台主機做還原演練。

## 開發指南

內外部開發人員都依照這份指南開發，讓程式碼可以順利交接。

### 本機開發

後端（不需要 Docker：用 SQLite＋本機資料夾）：

```bash
cd backend && python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
```

```bash
PDM_DATABASE_URL=sqlite:///./data/dev.db PDM_STORAGE_BACKEND=local PDM_TASK_MODE=inline .venv/bin/uvicorn app.main:app --reload
```

API 文件（OpenAPI / Swagger）：`http://localhost:8000/docs`，前端與日後 ERP 串接都以這份文件為準。

前端：

```bash
cd frontend && npm install && BACKEND_URL=http://localhost:8000 npm run dev
```

### 規範

- **版次邏輯只寫在 `services/versioning.py`**；API 層只負責驗證輸入與回傳，不直接改版本資料
- 所有會改資料的動作都要寫稽核紀錄（`services/audit.py`）
- 新功能要附 pytest 測試；送出前確認 `pytest` 與 `npm run build` 都通過（CI 會自動檢查）
- 介面文字一律使用繁體中文
- 資料表結構用 Alembic migration 管理，不要直接改正式資料庫。修改 `models.py` 後執行 `alembic revision --autogenerate -m "說明"`，檢查產生的檔案再提交；`alembic check` 可確認模型與 migration 一致

### 測試

```bash
cd backend && .venv/bin/python -m pytest -q
cd cad-worker && python -m pytest -q tests   # CAD Worker（fake 轉接器＋真的後端）
```

## 已知限制

- CAD Worker 的 SolidWorks／AutoCAD 轉接器是依官方 API 撰寫，開發環境沒有 Windows 與 CAD 授權，未經實機測試；請先依 `cad-worker/install.md` 的手動驗證清單確認
- Inventor、DXF 原檔仍只能下載，不能線上檢視或解析組立結構；DWG 只轉 PDF，不讀屬性（accoreconsole 沒有 COM 介面）
- CAD Worker 依每個組立檔回寫它自己那一階的 BOM（子組立檔簽入時各自回寫）；要一次建立整棵 BOM 樹請用多階 Excel 或組立 STEP 匯入
- 打包下載在伺服器先產生 zip 再下載，BOM 樹很大時需要等待
- 系統設計給公司內網使用；要從外部連線請透過 VPN，不建議直接對網際網路開放
- 登入憑證有效 12 小時，停用帳號會立即失效，但改密碼不會讓已登入的其他裝置登出
- AD 登入需要輸入帳號密碼，尚未支援 Windows 免密碼登入（Kerberos）
- AD 登入在開發環境以 OpenLDAP（StartTLS、巢狀群組、多台備援）與模擬 AD 測試；AD 特有的 `memberOf`、`userAccountControl` 只在模擬環境測過，正式啟用前請依上線檢查清單在公司 AD 確認
- 部署檔（Caddy、備份容器、docker compose 完整啟動）在開發環境只驗證了設定與腳本（備份／還原腳本有實際對 PostgreSQL 執行），完整流程請依上線檢查清單在正式主機確認
- 審核條件的屬性只判斷有填／沒填，不支援比較文字內容或數值大小（例如金額大於多少）
- 通知鈴鐺每 60 秒更新一次，不是即時推播
- AI 問答每次獨立，不保留對話上下文；只用有文字層的檔案（掃描 PDF 尚未做 OCR 索引）
- 相似件的 3D 外形支援 STL、CAD Worker 轉過的 SolidWorks 原檔（伺服器計算）與在瀏覽器開過預覽的 STEP／glTF；Inventor 原檔不支援

# PDM 工程資料管理系統

設計單位用的圖面、3D 模型、外購件資料、設計規範與表單管理系統。目前完成 **P1 基礎文件庫**、**P2 外購件庫＋規範表單**、**P3 發行流程**、**P4 BOM 與 ERP 介面**。

| 階段 | 內容 | 狀態 |
| --- | --- | --- |
| P1 基礎文件庫 | 帳號權限、專案分類、上傳下載、簽入簽出、版本歷史與還原、縮圖、STEP/STL/glTF/PDF 線上檢視、搜尋、NAS 批次匯入 | ✅ 完成 |
| P2 外購件庫＋規範表單 | 供應商、外購件分類與自訂規格欄位、規格範圍搜尋、規格書／3D 模型掛載、文件發行與開新版次、設計規範與表單範本頁 | ✅ 完成 |
| P3 發行流程 | 群組與審核流程範本（可依專案指定）、審核單與我的待辦、數字版次與圖號綁定、ECR/ECN、系統內通知與 Email、稽核紀錄查詢 | ✅ 完成 |
| P4 BOM 與 ERP 介面 | BOM（手動編輯、Excel 匯入、組立 STEP 解析）、多階展開、Where-used、BOM 匯出 Excel、打包下載、ERP API 金鑰與 webhook、CAD Worker 介面 | ✅ 完成（CAD Worker 程式待接） |
| P5 AI 輔助 | 規範問答、metadata 擷取、相似件搜尋 | 規劃中 |

## 架構

```
瀏覽器 ── Next.js 前端（/api/* 轉發）── FastAPI 後端 ──┬─ PostgreSQL（pgvector）
                                                     ├─ MinIO（實體檔案，S3 相容）
                                                     └─ Redis ── Celery Worker（縮圖、轉檔）
```

```
backend/
  app/
    models.py              資料模型（User、Project、Document、DocumentVersion、FileObject、CheckOut、AuditLog）
    services/versioning.py 版次規則：建立、簽出、簽入、還原、發行、開新版次、作廢（所有版次邏輯都在這裡）
    services/parts.py      外購件規格驗證與規格搜尋
    services/previews.py   縮圖產生
    api/                   REST API（auth、users、projects、documents、vendors、parts）
    import_nas.py          NAS 批次匯入工具
    storage.py             檔案儲存（MinIO / 本機）
  alembic/                 資料表 migration（後端啟動時自動套用）
  tests/                   pytest
frontend/
  src/app/                 頁面（文件庫、文件明細、專案、使用者）
  src/components/          上傳、簽入、3D 檢視器
deploy/docker-compose.yml  一鍵部署
```

## 部署（公司內網）

需要一台裝好 Docker 的 Linux 主機（建議 4 核心、16 GB RAM，磁碟依圖檔量配置）。

```bash
cd deploy
```

```bash
cp .env.example .env   # 修改所有密碼
```

```bash
docker compose up -d --build
```

開啟 `http://<主機 IP>:3000`，用 `.env` 裡的 `PDM_ADMIN_USERNAME` / `PDM_ADMIN_PASSWORD` 登入，**登入後先到「使用者管理」改密碼並建立同仁帳號**。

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
4. **專案與分類**：專案可以指定審核流程，沒指定的用預設範本

使用方式：

- 文件明細頁按「送審」，或在文件庫勾選多份文件一起送審；送審後文件鎖定
- 審核人在「我的待辦」與右上角鈴鐺看到待辦，核准或退回（退回要填原因）
- 關卡依序進行；任何一關退回，文件回到工作中，修改後再送審；送審人也可以撤回
- 最後一關通過就自動發行，發行人記為最後核准者；不能審核自己送出的單
- 修改審核流程範本只影響之後的送審，進行中的審核單沿用送審當時的關卡
- 管理員的「直接發行」會略過審核，只給匯入的舊圖使用，稽核紀錄另外標記；可用 `PDM_ALLOW_DIRECT_RELEASE=false` 關閉
- 「設計規範」「表單範本」頁預設只列出已發行文件；表單範本可以直接下載最新發行版

### 工程變更 ECR / ECN

1. **ECR（變更申請）**：在「變更管理」提出，填原因與受影響文件後送審，走專案的審核流程
2. ECR 核准後按「開立 ECN」；也可以不經 ECR 直接開 ECN
3. **執行 ECN**：受影響文件從最新發行版開新版次（例如 `RSH320AB0000` → `RSH320AB0001`），版次掛上 ECN 編號
4. 工程師修改、簽入後送審；審核單會自動帶上 ECN
5. 所有受影響文件的新版次都發行後，ECN 自動結案，ECR 一併結案

導入初期仍可在已發行文件按「開新版次」直接改版；要強制所有改版都經過 ECN，設定 `PDM_REQUIRE_ECN_FOR_REVISE=true`。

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

     只匯入第一階，項次含「.」的子階行略過；子組立請在各自的文件匯入。表頭前可以有標題列。
  3. **從 STEP 產生**：解析組立 STEP（AP203／AP214／AP242）的產品結構，取頂層組立的直接子件，同一子件出現幾次就是數量。文件本身是 STEP 時可直接使用，否則另外上傳。
- **料號對應**：料號取名稱開頭（`PDM_BOM_NUMBER_REGEX`，預設 `^([A-Za-z0-9][A-Za-z0-9._-]*)`，「RSH320AB0003 主殼」→ RSH320AB0003）。先找文件（完整圖號或圖號主體都可以，同號時優先 3D 模型），再找外購件料號。找不到的行標成「未對應」（紅色），可以點「對應」手動指定；送審時會提醒但不阻擋。
- **多階展開**：子組立用它最新發行版的 BOM（沒有發行版就用最新版本），顯示累計數量；循環參照會標示並停止展開。
- **匯出 Excel**：單階或多階（項次以 1.2.3 表示階層）。單階匯出的檔案可以直接再匯入。
- **打包下載**：整個 BOM 樹的檔案（含同圖號的 2D 圖面）打包成 zip，每份取最新發行版，沒有發行版的用最新版本；附 `BOM.xlsx`（多階 BOM 與檔案清單，標示未發行的檔案）。
- **被引用（Where-used）**：列出用到這份文件／外購件的組立（只看各組立的最新版本），可往上展開到頂層。

### ERP 串接

預設用「BOM 匯出 Excel」交換資料。需要系統直接串接時，管理員在「API 金鑰（ERP）」建立金鑰（完整金鑰只顯示一次，資料庫只存 SHA-256），呼叫時 Header 帶 `X-API-Key`：

| 介面 | 說明 |
| --- | --- |
| `GET /api/erp/bom/{圖號}?levels=1` | 只回傳**已發行**的 BOM。完整圖號（RSH320AA0001）指定版次；圖號主體（RSH320AA00）取最新發行版；`levels=0` 展開到底，子組立只展開發行版 |
| `GET /api/erp/items/{料號}` | 圖號的最新發行版次，或外購件的廠牌、型號、供應商、單價、交期 |

```bash
curl -H "X-API-Key: pdm_xxxxxxxx_..." http://pdm.example.local:3000/api/erp/bom/RSH320AA0000?levels=0
```

**Webhook（選用）**：設定 `PDM_WEBHOOK_URL`（與 `PDM_WEBHOOK_SECRET`）後，有 BOM 的文件發行時系統會 POST：

```json
{"event": "bom.released", "number": "RSH320AA0001", "base_number": "RSH320AA00", "title": "主機組立",
 "doc_type": "model_3d", "revision": "01", "released_at": "…", "lines": [{"find_no": "1", "kind": "document",
 "number": "RSH320AB0003", "name": "主殼", "revision": "03", "quantity": 1, "unit": "PCS", "children": []}]}
```

Header `X-PDM-Signature: sha256=<HMAC-SHA256(PDM_WEBHOOK_SECRET, 原始 body)>`，接收端請用同一把密鑰驗證。通知在資料庫寫入後由背景 Worker 送出，失敗只記錄在日誌，不影響發行。

### CAD Worker 介面（待接）

SolidWorks／Inventor 原檔的組立結構，日後由 Windows 主機上的 CAD Worker（SolidWorks Document Manager API 等）讀取後回寫：

```
POST /api/documents/{文件ID}/bom/cad?commit=true
X-API-Key: pdm_xxxxxxxx_...
{"filename": "RSH320AA0000 主機組立.SLDASM",
 "lines": [{"find_no": "1", "number": "RSH320AB0003", "name": "主殼", "quantity": 1, "unit": "PCS", "note": ""}]}
```

每行也可以直接給 `child_document_id` 或 `child_part_id`。回傳格式與 Excel 預覽相同；`commit=false` 只預覽。寫入者記為建立金鑰的管理員，BOM 來源標示為 CAD Worker。

### 稽核紀錄

管理員在「稽核紀錄」可以依使用者、對象、動作、日期篩選，並匯出 CSV（Excel 可直接開啟）。每份文件的「操作紀錄」分頁列出這份文件的所有操作。

### 備份

- PostgreSQL：每日 `docker compose exec postgres pg_dump -U pdm pdm > backup.sql`
- MinIO：bucket 已開啟物件版本化；另外用 `mc mirror` 複寫到第二台 NAS 或雲端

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
```

## 已知限制

- SolidWorks、Inventor、DWG 原檔目前只能下載，不能線上檢視，也不能直接解析組立結構（等 Windows CAD Worker）；可以另外上傳 STEP / PDF 版本，BOM 用 Excel 或 STEP 建立
- BOM Excel 只匯入第一階；子組立要各自匯入
- 打包下載在伺服器先產生 zip 再下載，BOM 樹很大時需要等待
- 下載與預覽連結用網址帶登入憑證，只適合在內網使用；對外開放前要改成短效簽章網址
- 大檔經由前端轉發；檔案量大時建議在前面加 Nginx 直接轉發 `/api` 到後端
- 審核流程是依序關卡；平行會簽、條件分支、代理簽核尚未支援
- 通知鈴鐺每 60 秒更新一次，不是即時推播

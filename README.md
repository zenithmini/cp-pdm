# PDM 工程資料管理系統

設計單位用的圖面、3D 模型、外購件資料、設計規範與表單管理系統。目前完成 **P1 基礎文件庫**。

| 階段 | 內容 | 狀態 |
| --- | --- | --- |
| P1 基礎文件庫 | 帳號權限、專案分類、上傳下載、簽入簽出、版本歷史與還原、縮圖、STEP/STL/glTF/PDF 線上檢視、搜尋、NAS 批次匯入 | ✅ 本版 |
| P2 外購件庫＋規範表單 | 供應商、外購件規格欄位、規範與表單範本 | 規劃中 |
| P3 發行流程 | 審核流程（可依專案指定）、正式版次 A/B/C、ECR/ECN | 規劃中 |
| P4 CAD 整合與 BOM | SW/Inventor 參照解析、BOM、Where-used、ERP 串接 API | 規劃中 |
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
    services/versioning.py 版次規則：建立、簽出、簽入、還原（所有版次邏輯都在這裡）
    services/previews.py   縮圖產生
    api/                   REST API（auth、users、projects、documents）
    import_nas.py          NAS 批次匯入工具
    storage.py             檔案儲存（MinIO / 本機）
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

### 文件編號（沿用公司現有編碼）

上傳時可以填「文件編號」，留空則自動編成 `DOC-000001`。在 `deploy/docker-compose.yml` 的後端環境變數加上 `PDM_DOC_NUMBER_PATTERN`（正規表示式），系統就會檢查手動輸入的編號是否符合規則，例如：

```yaml
PDM_DOC_NUMBER_PATTERN: '^[A-Z]{2}-\d{4}-\d{3}$'
```

### 從 NAS 匯入既有圖檔

把 NAS 資料夾唯讀掛載進後端容器（在 `backend` 服務加上 `volumes: ["/mnt/nas/圖面:/import:ro"]`），先用 `--dry-run` 檢查：

```bash
docker compose exec backend python -m app.import_nas /import --dry-run --report /tmp/report.csv
```

確認沒問題後正式匯入（範例：第一層資料夾當專案代號、從檔名開頭擷取現有編號）：

```bash
docker compose exec backend python -m app.import_nas /import --user admin --folder-as-project --number-regex '^([A-Z]{2}-\d{4}-\d{3})' --report /tmp/report.csv
```

- 一個檔案建立一份文件（版本 A.1），原始路徑記在自訂屬性「來源路徑」
- 可以重複執行：已匯入（同檔名、同內容）的檔案會跳過，適合分批匯入
- 自動略過 `Thumbs.db`、`~$` 暫存檔、`.bak`、NAS 資源回收筒
- 匯入完成後，用 `docker compose cp backend:/tmp/report.csv .` 取回報表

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
- 資料表結構從 P2 起改用 Alembic migration 管理，不要直接改正式資料庫

### 測試

```bash
cd backend && .venv/bin/python -m pytest -q
```

## 已知限制（P1）

- SolidWorks、Inventor、DWG 原檔目前只能下載，不能線上檢視（P4 由 CAD 轉檔 Worker 處理）；可以另外上傳 STEP / PDF 版本
- 下載與預覽連結用網址帶登入憑證，只適合在內網使用；對外開放前要改成短效簽章網址
- 大檔經由前端轉發；檔案量大時建議在前面加 Nginx 直接轉發 `/api` 到後端

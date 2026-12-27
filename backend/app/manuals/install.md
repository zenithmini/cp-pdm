# PDM 安裝步驟說明書

這份說明書寫給負責架設與維護 PDM 主機的 IT 人員或系統管理員，從準備主機到上線、更新、還原與疑難排解。所有指令都在 Linux 主機上執行，除非另外註明，都在 PDM 程式的 `deploy` 資料夾執行。

正式上線前，請另外依 `deploy/上線檢查清單.md` 逐項打勾，並在系統的「上線驗收」頁記錄。

## 1. 準備主機

### 1.1 硬體與作業系統

| 項目 | 建議 |
| --- | --- |
| 作業系統 | Ubuntu Server 22.04 或 24.04（或同等的 Linux） |
| CPU／記憶體 | 4 核心、16 GB RAM 以上；使用本機 AI 模型時 32 GB 以上 |
| 磁碟 | 至少是現有圖檔量的 2 倍，另外保留 30 GB 給更新與暫存 |
| 網路 | 固定 IP；公司 DNS 有一個主機名稱，例如 pdm.company.local |
| 備份 | NAS 共用資料夾（SMB 或 NFS），與主機放在不同機櫃或不同地點更好 |

### 1.2 網址與防火牆

- 請 IT 在公司 DNS 新增主機名稱，指到這台主機的 IP。
- 防火牆只開放 80 與 443；80 只用來自動轉到 HTTPS。
- 不要對外開放 5432（資料庫）與 6379（Redis），預設設定已經不對外開放。
- 時區設成台北：`sudo timedatectl set-timezone Asia/Taipei`，並確認時間同步開啟。

### 1.3 安裝 Docker

依 Docker 官方文件安裝 Docker Engine 與 compose 外掛（Ubuntu 套件名稱 docker-ce、docker-compose-plugin），安裝後確認：

- `docker version` 與 `docker compose version` 都有回應。
- 執行安裝的帳號是 root，或已加入 docker 群組。

### 1.4 規格參考：現有圖檔約 100 GB

| 項目 | 建議 |
| --- | --- |
| 主機 | 4 核心、16 GB 記憶體，Ubuntu Server 24.04 |
| 磁碟 | 1 TB SSD 兩顆做鏡像（RAID 1），資料庫與圖檔放在一起即可 |
| NAS 備份 | 至少留 1 TB 給 `pdm-backup` |
| CAD Worker | 另一台有 SolidWorks 授權的 Windows 電腦；沒有也能先使用，只是不會自動轉檔與讀取 BOM |

1 TB 的概估：原檔 100 GB，加上縮圖、PDF 與 3D 預覽，加上之後每次簽入的新版本（每一版都會完整保留），再加系統與更新空間。實際成長速度請每月到「系統狀態」確認。

### 1.5 資料位置

圖檔與資料庫預設放在 Docker 的位置（`/var/lib/docker/volumes`）。要指定資料夾時，請在**第一次安裝時**決定，例如 `/data/pdm`，安裝後會有：

| 資料夾 | 內容 | `.env` 參數 |
| --- | --- | --- |
| `/data/pdm/files` | 圖檔原檔、縮圖、轉出的 PDF 與 3D | PDM_FILES_DIR |
| `/data/pdm/db` | 資料庫：圖號、檔名、版次、BOM、審核紀錄、帳號 | PDM_DB_DIR |

- **資料庫不要放 NAS 共用資料夾**，網路中斷可能損壞資料庫。備份才放 NAS。
- `files` 裡的檔名是內容碼，不是原始檔名。**不要直接在裡面改名、搬移或刪除檔案**，要用圖面請從 PDM 網頁下載。
- 資料夾在另一顆硬碟時，一定要讓 Docker 等硬碟掛好才啟動。否則開機時硬碟沒掛上，系統會在系統碟上建立一個空的資料庫。先用 `lsblk -f` 查硬碟的 UUID，在 `/etc/fstab` 加上（不要加 nofail）：`UUID=硬碟的UUID /data ext4 defaults 0 2`，再執行：

```
sudo mkdir -p /data && sudo mount -a && df -h /data
sudo mkdir -p /etc/systemd/system/docker.service.d
printf '[Unit]\nRequiresMountsFor=/data\n' | sudo tee /etc/systemd/system/docker.service.d/pdm-data.conf
sudo systemctl daemon-reload && sudo systemctl restart docker
```

**安裝後才要改位置**：先手動備份一次，`docker compose down` 停止服務，用 `sudo cp -a` 把原本兩個位置的內容複製到新資料夾，在 `.env` 填上兩個參數，再 `docker compose up -d`。確認圖面與資料都正常後，才刪除舊資料。

### 1.6 測試安裝（虛擬機）

正式上線前，可以先在公司伺服器或 NAS 上開一台虛擬機試裝。先測 PDM 本身，確認正常後再裝 CAD Worker（見第 6 節）。

| 項目 | 測試用建議 |
| --- | --- |
| 作業系統 | Ubuntu Server 24.04（64 位元 x86） |
| CPU／記憶體 | 4 核心、8 GB RAM（正式上線 16 GB） |
| 磁碟 | 100 GB，放在伺服器或 NAS 本機的磁碟 |
| 網路 | 橋接模式、固定 IP，安裝時要能連外下載套件 |

用 NAS 開虛擬機時，NAS 要支援虛擬機功能（例如 Synology Virtual Machine Manager、QNAP Virtualization Station），而且有足夠的記憶體；不支援就改用伺服器。

**安裝 Docker 與程式**，再建立測試用的備份資料夾並安裝（第一次約 10～20 分鐘）：

```
sudo apt update && sudo apt install -y git docker.io docker-compose-v2
sudo git clone https://github.com/zenithmini/cp-pdm.git /opt/pdm
sudo mkdir -p /srv/pdm-backup-test
cd /opt/pdm/deploy
sudo ./install.sh --site pdm-test.company.local --backup-dir /srv/pdm-backup-test --data-dir /data/pdm --yes
sudo docker compose run --rm backup backup.sh
sudo ./verify.sh
```

`verify.sh` 顯示「全部通過」就代表安裝成功。要先備份一次再執行，否則「最近一次備份」會顯示不通過；CAD Worker、Email、AD 顯示「不適用」是正常的。

**讓測試的電腦連得到**：

1. `--site` 要填**主機名稱，不要填 IP**。瀏覽器用 IP 開 HTTPS 時，內部憑證會連線失敗。
2. 請 IT 在公司 DNS 加上這個名稱。只有一兩台電腦測試時，也可以用系統管理員身分編輯 Windows 的 `C:\Windows\System32\drivers\etc\hosts`，加一行 `虛擬機的IP pdm-test.company.local`。
3. 依第 5 節匯出根憑證 `pdm-root.crt`，匯入測試的電腦，再用瀏覽器開 `https://pdm-test.company.local`。

**建議的測試順序**：

1. 用 `sudo cat /opt/pdm/deploy/.admin-initial-password` 查初始密碼，以 `admin` 登入並改密碼。
2. 在「使用者管理」建立一個工程師帳號。
3. 在「圖號申請 → 編碼規則」按「載入康普編碼規則」，再申請一個圖號。
4. 上傳一兩個圖檔（用複本，不要搬動 NAS 原檔），送審並發行，再下載回來確認和原檔相同。
5. 隔天到「系統狀態」確認每天 02:30 的自動備份有成功（虛擬機晚上不能關機）。

**測完之後**：不保留測試資料就刪除虛擬機；要保留，就依第 9 節用備份還原到正式主機。測試備份和 PDM 放在同一台虛擬機，虛擬機壞了會一起不見，**不能當成正式備份**，正式上線要改到 NAS（見第 3 節）。

## 2. 取得程式

擇一：

- **能連 GitHub**：`sudo git clone https://github.com/zenithmini/cp-pdm.git /opt/pdm`（私有 repo 需要有權限的帳號或 token）。
- **不能連外**：在有網路的電腦執行 `deploy/make-update-package.sh --with-images` 產生更新包，複製到主機後解壓到 `/opt/pdm`（更新包裡的 `pdm-版號` 資料夾內容就是程式），再用 `docker load -i images.tar` 載入映像。

建議放在 `/opt/pdm`。之後的線上更新會直接更新這個資料夾，**不要放在個人家目錄**。

## 3. 掛載備份 NAS

1. 在 NAS 建立共用資料夾，例如 `pdm-backup`，以及一個只能讀寫這個資料夾的專用帳號。
2. 主機安裝掛載工具：`sudo apt install cifs-utils`（SMB）或 `sudo apt install nfs-common`（NFS）。
3. 寫進 `/etc/fstab`，開機自動掛載。SMB 範例（帳號密碼放在 `/root/.nas-cred`，權限 600）：`//nas.company.local/pdm-backup /mnt/pdm-backup cifs credentials=/root/.nas-cred,uid=0,gid=0,iocharset=utf8,_netdev,nofail 0 0`
4. `sudo mkdir -p /mnt/pdm-backup && sudo mount -a && df -h /mnt/pdm-backup` 確認已掛上。

安裝程式會在備份資料夾建立標記檔 `.pdm-backup-target`。NAS 沒掛上時看不到標記檔，備份會失敗並通知管理員，不會默默寫到本機磁碟。

## 4. 執行安裝程式

```
cd /opt/pdm/deploy
sudo ./install.sh
```

安裝程式會：

1. 檢查 docker 與 compose。
2. 由 `.env.example` 產生 `.env`：資料庫密碼、登入金鑰與初始管理員密碼都隨機產生；詢問網址、備份資料夾與資料位置；`PDM_REPO_DIR` 自動填入程式所在路徑。
3. 在備份資料夾建立標記檔。
4. 建置並啟動所有服務（第一次約 10～20 分鐘，需要能連到 Docker Hub、PyPI、npm；用含映像的更新包時不需要）。
5. 等系統就緒後顯示網址、管理員帳號與下一步。

不詢問的安裝方式：`sudo ./install.sh --site pdm.company.local --backup-dir /mnt/pdm-backup --yes`。指定資料位置時加上 `--data-dir /data/pdm`。只想先產生 `.env` 檢查設定：`./install.sh --env-only`。

**安裝完成後：**

- 初始管理員密碼存在 `deploy/.admin-initial-password`。用它登入後，**立刻到右上角「我的帳號」改密碼並填 Email**，再刪掉這個檔案。
- 把 `.env` 另外存一份到安全的地方（例如密碼管理器）。沒有它，資料庫密碼與登入金鑰都找不回來。
- 已經有 `.env` 時，安裝程式不會覆蓋，直接用現有設定啟動。

## 5. HTTPS 憑證

擇一：

**A. 公司正式憑證（有的話優先）**

- 憑證（含中繼憑證鏈）放到 `deploy/certs/pdm.crt`，私鑰放到 `deploy/certs/pdm.key`。
- `.env` 設定 `PDM_TLS=/certs/pdm.crt /certs/pdm.key`，執行 `docker compose up -d` 套用。

**B. 內部憑證（預設 PDM_TLS=internal）**

- 匯出根憑證：`docker compose cp caddy:/data/caddy/pki/authorities/local/root.crt ./pdm-root.crt`
- 由 IT 用群組原則派送到同仁電腦的「受信任的根憑證授權單位」，或每台手動匯入。
- 根憑證有效 10 年，網站憑證由 Caddy 自動更新。

## 6. 選用功能

| 功能 | 設定 | 確認 |
| --- | --- | --- |
| AD 登入 | `.env` 的 `PDM_LDAP_*`；DC 憑證放 `deploy/certs/ad-root.crt` | 「系統狀態 → 測試 AD 帳號」 |
| Email 通知 | `.env` 的 `PDM_SMTP_*` | 「系統狀態 → 寄測試信給我」 |
| LINE 通知與查詢 | 見下方「6.1 LINE 通知」 | 「LINE 通知設定 → 連線檢查」全部綠色 |
| AI 輔助 | `.env` 填供應者金鑰，或 `docker compose --profile ai-local up -d` 啟動本機模型 | 「AI 設定」選供應者並重建索引；各功能（含凸輪案例經驗彙整、設計變更影響分析、設計審查助理、訓練出題、詢價評估）可以單獨指定供應者 |
| CAD Worker | 「API 金鑰」建立金鑰，依 `cad-worker/install.md` 在 Windows 主機安裝 | 「CAD Worker」頁顯示在線 |
| 舊圖匯入 | 唯讀掛載 NAS 圖面資料夾，`.env` 設 `PDM_IMPORT_DIR` | 「舊圖匯入」精靈 |

修改 `.env` 後都要執行 `docker compose up -d` 才會套用。

### 6.1 LINE 通知

業務用 LINE 收通知與查進度。PDM 不用對外開放：LINE 的訊息先到公司 Cloudflare 帳號上的中繼，由 PDM 的 `line` 服務主動連出去取回。

需要：公司名義的 LINE 官方帳號（不要沿用其他系統的）、公司的 Cloudflare 帳號（免費方案即可）。申請方式見說明中心「設定 LINE 通知」。

1. 在 `deploy/.env` 填兩項：

```
PDM_LINE_CHANNEL_SECRET=LINE Developers 的 Channel secret
PDM_LINE_ACCESS_TOKEN=LINE Developers 的 Channel access token
```

2. 建立中繼。執行後貼上 Cloudflare 的 API 權杖（範本 Edit Cloudflare Workers），權杖不會存檔：

```
cd /opt/pdm/deploy
./line-relay.sh
```

測試機要用另一個名稱，才不會蓋掉正式機的中繼：

```
./line-relay.sh --name pdm-line-relay-test
```

3. 到「系統設定 → LINE 通知設定」按「連線檢查」，依提示設定 Webhook 與選單。

主機要能連到（都是由內往外的 443）：

| 用途 | 網址 |
|---|---|
| 發送通知、建立選單 | `api.line.me`、`api-data.line.me` |
| 取回查詢與綁定 | `*.workers.dev` |
| 建立或更新中繼時 | `api.cloudflare.com`、`registry.npmjs.org`、Docker Hub |

更新 PDM 後中繼通常不用重建；版本說明有寫要更新中繼時，再執行一次 `./line-relay.sh`。

## 7. 驗收

1. `docker compose ps`：每個服務都是 running 或 healthy。
2. 瀏覽器開 `https://網址`，網址列有鎖頭、沒有憑證警告。
3. `./verify.sh`：主機層與應用層自動檢查，結果寫入「上線驗收」頁；結束代碼 0 表示全部通過。
4. 手動備份一次：`docker compose run --rm backup backup.sh`，「系統狀態」的備份項目變綠色。
5. 「系統狀態」的「系統更新」項目顯示「更新執行器正常」。
6. 依 `deploy/上線檢查清單.md` 完成其他項目，包括**還原演練**。

## 8. 系統更新

### 8.1 網頁更新（建議）

1. 取得新版：
   - 主機能連外：「系統設定 → 系統更新 → GitHub 新版本」按「檢查新版本」，選版本按「下載並驗證」。
   - 主機不能連外：由 IT 在有網路的電腦執行 `deploy/make-update-package.sh --ref v版號`（完全不能連外時加 `--with-images`），把 `pdm-update-版號.tar.gz` 交給管理員，在「上傳更新包」分頁上傳。
2. 核對畫面上的版號、本版說明與檢查碼（SHA-256，要和 `.sha256` 檔相同）。
3. 按「開始更新」，選擇要不要提前公告（同仁畫面上方會出現停機公告），輸入「更新」確認。
4. 更新執行器會依序：驗證更新包 → 完整備份 → 保留還原點 → 套用新版並建置（舊版持續運作）→ 重新啟動 → 健康檢查。
5. 重新啟動期間（約 1～3 分鐘）網頁會暫時連不上，「系統更新」頁會自動重試並顯示進度。
6. 任何一步失敗都會自動還原到舊版（程式與資料庫），頁面顯示「失敗已還原」和記錄，系統可以照常使用。

不支援降版。要回到舊版請用第 9 節的還原。

### 8.2 指令更新

更新執行器沒有運作，或想在主機上直接看過程時：

```
cd /opt/pdm/deploy
./update.sh --dry-run /path/pdm-update-1.90.0.tar.gz
./update.sh /path/pdm-update-1.90.0.tar.gz
```

結束代碼：0 成功；1 失敗但系統沒有變更；2 失敗已自動還原；3 自動還原也失敗（見第 9.2 節）。

### 8.3 更新執行器（updater 服務）

- 網頁不直接操作 docker。按下「開始更新」後，後端只把要求寫到共用資料夾；`updater` 容器每 5 秒檢查一次，再執行 `deploy/update.sh`。
- updater 需要掛載 docker.sock，並以和主機相同的完整路徑掛載程式資料夾，所以 `.env` 的 `PDM_REPO_DIR` 一定要是主機上的完整路徑（例如 `/opt/pdm`）。
- 用 `docker compose -p 其他名稱` 啟動過時，`.env` 要設定 `PDM_COMPOSE_PROJECT` 為同一個名稱，否則更新會建立一組新的空資料庫。
- 「系統狀態」的「系統更新」項目會顯示執行器是否在線；不在線時執行 `docker compose up -d updater`，並看 `docker compose logs updater`。
- 私有 GitHub repo：建立只有 Contents 唯讀權限的 token，填在 `.env` 的 `PDM_UPDATE_GITHUB_TOKEN`。

### 8.4 發行新版（開發端）

1. 修改 `backend/app/version.py` 的版號（主版號 1＝上線版，次版號＝開發階段）。
2. 合併到 main 後推送 tag，例如 `git tag v1.90.0 && git push origin v1.90.0`。
3. GitHub Actions 的 Release 流程會自動產生更新包與 `.sha256`，附在 GitHub Release 上。

## 9. 還原

### 9.1 從備份還原資料

```
cd /opt/pdm/deploy
./restore.sh
./restore.sh pdm-20261209-023000.dump
```

輸入 YES 確認後，服務會停止，還原資料庫與檔案後自動重新啟動。第一個指令還原最新備份，第二個指定日期。

### 9.2 更新後手動還原

自動還原也失敗時（`update.sh` 結束代碼 3）：

1. 還原點在 `deploy/updates/rollback-舊版號-時間.tar.gz`：`tar -xzf deploy/updates/rollback-….tar.gz -C /opt/pdm`
2. 重新建置並啟動：`docker compose up -d --build`
3. 資料庫如果已經升級，用更新前的備份還原（檔名在更新記錄的「備份」步驟）：`./restore.sh pdm-…dump`
4. `./verify.sh` 確認正常。

## 10. 疑難排解

| 狀況 | 處理 |
| --- | --- |
| 網頁打不開 | `docker compose ps` 看哪個服務沒起來，`docker compose logs 服務名稱` 看原因 |
| 後端一直重新啟動 | `docker compose logs backend`；最常見是 `.env` 還有 change-me 或密碼太弱 |
| 憑證警告 | 內部憑證：同仁電腦還沒匯入根憑證；公司憑證：缺中繼憑證或主機名稱不符 |
| 備份失敗 | NAS 沒掛上（`df -h /mnt/pdm-backup`）、標記檔不見、NAS 空間不足 |
| 更新執行器未連線 | `docker compose up -d updater`；確認 `PDM_REPO_DIR` 是完整路徑、docker.sock 有掛載 |
| 更新失敗已還原 | 到「系統更新」展開記錄看失敗的步驟；常見是建置時連不到套件來源，可改用含映像的更新包 |
| 磁碟空間不足 | `docker system df` 檢查；`docker image prune` 清掉舊映像；`deploy/updates` 的舊還原點可以刪除 |
| AD 登入失敗 | 「系統狀態 → 測試 AD 帳號」看錯誤；確認防火牆 636／389、服務帳號密碼與 CA 憑證 |

## 附錄：.env 重要參數

| 參數 | 說明 |
| --- | --- |
| POSTGRES_PASSWORD | 資料庫密碼（安裝程式自動產生） |
| PDM_SECRET_KEY | 登入金鑰，至少 32 字元（安裝程式自動產生） |
| PDM_ADMIN_USERNAME／PDM_ADMIN_PASSWORD | 初始管理員 |
| PDM_ENV | production 時會拒絕弱密碼 |
| PDM_SITE_ADDRESS | 同仁開啟 PDM 的主機名稱（用 HTTPS 時不要填 IP，會連線失敗） |
| PDM_TLS | internal 或公司憑證路徑 |
| PDM_FILES_DIR／PDM_DB_DIR | 圖檔與資料庫在主機的資料夾；不填用 Docker 預設位置（見 1.5） |
| PDM_BACKUP_DIR | 主機上已掛載 NAS 的備份資料夾 |
| PDM_BACKUP_CRON／PDM_BACKUP_KEEP_DAYS | 備份時間與保留天數 |
| PDM_REPO_DIR | 主機上程式所在的完整路徑（線上更新用） |
| PDM_COMPOSE_PROJECT | docker compose 專案名稱，預設 deploy |
| PDM_UPDATE_GITHUB_REPO／PDM_UPDATE_GITHUB_TOKEN | GitHub 新版本來源與唯讀 token |
| PDM_IMPORT_DIR | 舊圖匯入的 NAS 圖面資料夾（唯讀） |
| PDM_LDAP_* | AD 登入設定 |
| PDM_SMTP_* | Email 通知設定 |
| PDM_LINE_* | LINE 官方帳號金鑰，以及中繼的名稱、網址與連線金鑰（後三項由 `line-relay.sh` 寫入） |

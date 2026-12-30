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

Ubuntu 24.04 直接用系統內附的套件：`sudo apt install -y git docker.io docker-compose-v2 docker-buildx`。其他系統依 Docker 官方文件安裝 Docker Engine 與 compose 外掛。安裝後確認：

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

**搬到另一台主機**：用備份還原（見 9.1），不要直接複製 `db` 資料夾。兩台的處理器種類不同時（例如 Mac mini 的 ARM 與一般主機的 x86），直接複製的資料庫可能打不開或排序錯誤。

**安裝後才要改位置**：先手動備份一次，`docker compose down` 停止服務，用 `sudo cp -a` 把原本兩個位置的內容複製到新資料夾，在 `.env` 填上兩個參數，再 `docker compose up -d`。確認圖面與資料都正常後，才刪除舊資料。

### 1.6 測試安裝（Windows 上的虛擬機）

正式上線前，先在一台 Windows 電腦或伺服器上開虛擬機試用。安裝時會自動建立試用帳號與虛構的專案、圖面、需求單與訂單，裝好就能直接試；重來也只要一個指令。先測 PDM 本身，LINE 與 CAD Worker 之後再加（見第 6 節）。

| 項目 | 需要 |
| --- | --- |
| Windows | Windows 10／11 **專業版或企業版**，或 Windows Server。**家用版沒有 Hyper-V**，不能用 |
| 電腦 | 記憶體 16 GB 以上（虛擬機用 8 GB）、可用磁碟 100 GB 以上、有線網路 |
| 使用時間 | 試用期間這台電腦要一直開著，不能睡眠 |

已經有其他虛擬機環境（VMware、Proxmox、NAS 的虛擬機功能）也可以，開一台 4 核心、8 GB 記憶體、100 GB 磁碟、橋接網路的虛擬機，從步驟 3 開始。

要裝在 Mac mini 上時，看 1.7。先用其中一台試就好，兩台的資料不會同步。

**步驟 1：啟用 Hyper-V（約 10 分鐘，會重新開機）**

1. 看 Windows 版本：按 `Win＋R`，輸入 `winver`。
2. 在開始功能表找到 PowerShell，按右鍵選「以系統管理員身分執行」，貼上對應的一行：

Windows 10／11：

```
Enable-WindowsOptionalFeature -Online -FeatureName Microsoft-Hyper-V -All
```

Windows Server：

```
Install-WindowsFeature -Name Hyper-V -IncludeManagementTools -Restart
```

顯示硬體不支援時，請 IT 到 BIOS 開啟虛擬化功能（Intel VT-x 或 AMD-V）。

**步驟 2：建立虛擬機（約 10 分鐘）**

1. 到 `https://ubuntu.com/download/server` 下載 **Ubuntu Server 24.04 LTS**，放到 `C:\PDM`（自己建立這個資料夾）。
2. 用系統管理員身分開 PowerShell，貼上下面這段。它會建立讓虛擬機連到公司網路的交換器，**這台電腦的網路會中斷幾秒**，先把遠端連線與檔案存好：

```
$nic = (Get-NetAdapter -Physical | Where-Object Status -eq Up | Select-Object -First 1).Name
New-VMSwitch -Name "PDM-LAN" -NetAdapterName $nic -AllowManagementOS $true
```

3. 再貼上這段，建立虛擬機並開始安裝 Ubuntu：

```
$vm = "PDM-TEST"
$iso = (Get-ChildItem "C:\PDM\ubuntu-24.04*.iso" | Select-Object -Last 1).FullName
New-VM -Name $vm -Generation 2 -MemoryStartupBytes 8GB -NewVHDPath "C:\PDM\$vm.vhdx" -NewVHDSizeBytes 100GB -SwitchName "PDM-LAN"
Set-VMProcessor -VMName $vm -Count 4
Set-VMMemory -VMName $vm -DynamicMemoryEnabled $false
Set-VM -Name $vm -AutomaticStartAction Start
Set-VM -Name $vm -AutomaticCheckpointsEnabled $false
$dvd = Add-VMDvdDrive -VMName $vm -Path $iso -Passthru
Set-VMFirmware -VMName $vm -SecureBootTemplate MicrosoftUEFICertificateAuthority -FirstBootDevice $dvd
Start-VM -Name $vm
vmconnect.exe localhost $vm
powercfg /change standby-timeout-ac 0
```

想用畫面操作時，在「Hyper-V 管理員」新增虛擬機器，照這些設定：第 2 代、記憶體 8192 MB 而且不用動態記憶體、網路選 `PDM-LAN`、磁碟 100 GB、從 ISO 安裝；建好後先到設定把處理器改成 4，**安全性的「安全開機」範本改成 Microsoft UEFI Certificate Authority**（沒改會無法開機），再啟動。

**步驟 3：安裝 Ubuntu（約 15 分鐘）**

用鍵盤方向鍵與空白鍵操作，沒有列出的畫面直接按 Done：

| 畫面 | 怎麼選 |
| --- | --- |
| Installer update available | Continue without updating |
| Type of installation | Ubuntu Server |
| Network configuration | 記下 `DHCPv4` 後面的 IP。請 IT 把這個 IP 固定給虛擬機 |
| Guided storage configuration | Use an entire disk，並**取消** Set up this disk as an LVM group（沒取消只會用到一部分磁碟） |
| Profile configuration | server name 填 `pdm-test`，username 填 `pdm`，密碼自己設定並記下來 |
| SSH configuration | **勾選** Install OpenSSH server |
| Featured server snaps | **都不要勾**（不要勾 docker） |

顯示 Installation complete 後選 Reboot Now。畫面要求移除安裝光碟時，在 PowerShell 執行下面這行，再回虛擬機畫面按 Enter：

```
Get-VMDvdDrive -VMName PDM-TEST | Set-VMDvdDrive -Path $null
```

**步驟 4：安裝 PDM（約 20～30 分鐘）**

在 Windows 的 PowerShell 連進虛擬機（換成剛才記下的 IP，第一次連線輸入 `yes`），這樣才能直接貼上指令：

```
ssh pdm@虛擬機IP
```

連進去之後一行一行貼上：

```
sudo apt update && sudo apt install -y git docker.io docker-compose-v2 docker-buildx
sudo timedatectl set-timezone Asia/Taipei
sudo git clone -b claude/rd-integration https://github.com/zenithmini/cp-pdm.git /opt/pdm
cd /opt/pdm/deploy && sudo ./install.sh --trial --site pdm-test.company.local
```

GitHub 儲存庫改成**私人**之後，`git clone` 會問帳號密碼：帳號填 GitHub 帳號，密碼貼**唯讀權杖**（GitHub 的 Settings → Developer settings → Fine-grained tokens，只選 `cp-pdm`，Contents 設 Read-only）。不要用自己的登入密碼，也不要把權杖寫進網址。

安裝程式不會詢問，會依序建置、建立試用資料、備份一次、自動檢查。最後的畫面會列出**網址、試用帳號與密碼、測試電腦的設定指令**，檢查結果應該是「不通過 0」；CAD Worker、Email、AD 顯示「不適用」是正常的。

**步驟 5：讓測試的電腦連得到**

最後畫面會分別列出 **Windows** 與 **Mac** 的三行指令，貼到每一台測試電腦：匯入根憑證，並讓這台電腦認得 `pdm-test.company.local`。Windows 用系統管理員身分的 PowerShell，Mac 用「終端機」。人數多時請 IT 直接在公司 DNS 加上這個名稱，就不用逐台設定第三行。

- `--site` 要填**主機名稱，不要填 IP**。瀏覽器用 IP 開 HTTPS 時，內部憑證會連線失敗。
- 設定後瀏覽器要全部關掉再開，然後開 `https://pdm-test.company.local`。

**步驟 6：試用、更新與重來**

用試用帳號登入，照說明中心的「**試用指南**」操作；每個職務約 15～20 分鐘。每一頁上方都會顯示「試用系統」，正式機不會有。

| 要做什麼 | 指令（在 `/opt/pdm/deploy`） |
| --- | --- |
| 再看一次帳號、密碼與設定指令 | `sudo ./trial.sh accounts` |
| 更新到最新版，資料保留（會先備份） | `sudo ./trial.sh update` |
| 清空，重新建立試用資料 | `sudo ./trial.sh reset` |
| 清空成空的系統，給舊系統試匯用 | `sudo ./trial.sh reset --empty` |

這些指令只能在試用機執行；正式機會拒絕。隔天請到「系統狀態」確認每天 02:30 的自動備份有成功。

**測完之後**：正式機要**另外安裝**，不要把試用機改成正式機。確認不再需要後，在 Hyper-V 管理員刪除虛擬機，再刪除 `C:\PDM\PDM-TEST.vhdx`。試用機的備份和 PDM 放在同一台虛擬機，**不能當成正式備份**，正式上線要改到 NAS（見第 3 節）。

### 1.7 測試安裝（Mac mini 上的虛擬機）

在 Mac 上用免費的 **UTM** 開一台 Ubuntu 虛擬機，裝好之後和 1.6 完全相同。Apple 晶片與 Intel 的 Mac mini 都可以，差別只在下載哪一個 Ubuntu。

| 項目 | 需要 |
| --- | --- |
| Mac mini | 記憶體 16 GB 以上（虛擬機用 8 GB）、可用磁碟 100 GB 以上 |
| 網路 | **接網路線**。用 Wi-Fi 時，其他電腦可能連不到虛擬機 |
| 登入 | 要有人登入 Mac，虛擬機才會執行 |

**步驟 1：設定 Mac（約 5 分鐘）**

1. 按左上角蘋果選單 →「關於這台 Mac」，看晶片是 Apple M 系列還是 Intel，以及記憶體大小。
2. 到「系統設定 → 能源」，打開**螢幕關閉時避免自動睡眠**，以及**停電後自動啟動**（名稱依 macOS 版本略有不同）。

**步驟 2：下載**

- UTM：`https://github.com/utmapp/UTM/releases/latest/download/UTM.dmg`，下載後打開 DMG，把 UTM 拖到「應用程式」。App Store 的版本要付費，功能相同，差別是會自動更新。
- Ubuntu Server 24.04 LTS，依晶片選一個：

| 晶片 | 下載頁 | 檔名 |
| --- | --- | --- |
| Apple M 系列 | `https://cdimage.ubuntu.com/releases/24.04/release/` | 結尾是 `live-server-arm64.iso`（不要選有 `largemem` 的） |
| Intel | `https://ubuntu.com/download/server` | 結尾是 `live-server-amd64.iso` |

**步驟 3：建立虛擬機（約 5 分鐘）**

1. 打開 UTM，按「＋」→ **Virtualize**（不要選 Emulate，會非常慢）→ **Linux**。畫面上有 Use Apple Virtualization 時不用勾。
2. 記憶體填 `8192` MB，CPU 核心填 `4`。
3. 開機映像檔選剛才下載的 ISO。
4. 磁碟大小填 `100` GB。共用資料夾略過。
5. 名稱填 `PDM-TEST`，按 Save。**先不要啟動。**
6. 在左邊的 `PDM-TEST` 按右鍵 → Edit → Network，把 Network Mode 改成 **Bridged**，Bridged Interface 選有線網路（通常是 `en0`），儲存後再啟動。

這一步沒有改成 Bridged 時，只有這台 Mac 連得到虛擬機，其他電腦都連不到。

**步驟 4：安裝 Ubuntu（約 15 分鐘）**

畫面和選項與 1.6 的步驟 3 相同。選 Reboot Now 之後**停在黑畫面是正常的**：在 UTM 把虛擬機停止，把 CD/DVD 的 ISO 清除（Clear），再啟動一次。

**步驟 5：安裝 PDM（約 20～30 分鐘）**

打開 Mac 的「終端機」，連進虛擬機（換成安裝時記下的 IP，第一次連線輸入 `yes`）：

```
ssh pdm@虛擬機IP
```

連進去之後一行一行貼上。只有最後的主機名稱和 1.6 不同，避免和 Windows 的試用機衝突：

```
sudo apt update && sudo apt install -y git docker.io docker-compose-v2 docker-buildx
sudo timedatectl set-timezone Asia/Taipei
sudo git clone -b claude/rd-integration https://github.com/zenithmini/cp-pdm.git /opt/pdm
cd /opt/pdm/deploy && sudo ./install.sh --trial --site pdm-mac.company.local
```

接著照 1.6 的步驟 5 設定測試電腦，照步驟 6 試用、更新與重來，指令都一樣。

**步驟 6：Mac 重新開機後自動啟動虛擬機**

1. 打開「捷徑」App，新增捷徑，加入 UTM 的 **Start Virtual Machine** 動作，選 `PDM-TEST`。
2. 選取這個捷徑，在選單按「檔案 → 加入 Dock」。
3. 按住 Command 點 Dock 上的新圖示，會在 Finder 顯示它的位置。
4. 到「系統設定 → 一般 → 登入項目」，把它加進去。
5. UTM 的「設定」打開 **Prevent system from sleeping**，並把 **Running VMs on quit** 改成 **Request Power Down**，關閉 UTM 時虛擬機才會正常關機。

停電後要完全自動恢復，還要設定 Mac 自動登入；開啟檔案保險箱（FileVault）時不能自動登入，要有人輸入密碼。

**限制**

- Mac mini 適合試用。**正式機建議用 Linux 主機**（見 1.1）：開機就會執行，不用有人登入，也比較好做磁碟鏡像。
- CAD Worker 需要 SolidWorks 或 AutoCAD，還是要另一台 Windows 電腦。
- 測完之後，在 UTM 對 `PDM-TEST` 按右鍵刪除即可。

## 2. 取得程式

擇一：

- **能連 GitHub**：`sudo git clone https://github.com/zenithmini/cp-pdm.git /opt/pdm`（私人儲存庫的密碼要貼唯讀權杖，見 1.6 步驟 4）。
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
| Mac mini 的試用機，其他電腦連不到 | UTM 的 Network Mode 要是 Bridged、介面選有線網路；虛擬機的 IP 要和公司電腦同一個網段。還是連不到時，到「系統設定 → 隱私權與安全性 → 區域網路」允許 UTM |
| Mac mini 重新開機後連不到 | 確認已經登入 Mac，而且 UTM 裡的虛擬機在執行；自動啟動見 1.7 步驟 6 |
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

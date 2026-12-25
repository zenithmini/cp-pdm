# PDM CAD Worker 安裝與驗證

CAD Worker 是跑在一台 Windows 主機上的小程式。它定時向 PDM 領工作，用本機的 SolidWorks／AutoCAD 開檔，再把結果傳回 PDM：

| 原檔 | 產生 | 回寫 |
|---|---|---|
| SolidWorks 零件 .sldprt | STEP、STL、PNG 縮圖 | 自訂屬性 → 資料建議 |
| SolidWorks 組立 .sldasm | STEP、STL、PNG 縮圖 | 第一階 BOM、自訂屬性 |
| SolidWorks 工程圖 .slddrw | PDF（所有圖頁）、PNG 縮圖 | 工程圖＋參考模型的自訂屬性 |
| AutoCAD .dwg | PDF（所有配置頁） | （不讀屬性） |

Worker 只對 PDM 發出 HTTP(S) 連線，PDM 不需要連進這台主機。

## 1. 主機需求

- Windows 10／11 或 Windows Server，已安裝並啟用授權的 SolidWorks、AutoCAD（或只裝其中一個，見第 4 步）。
- Python 3.12 以上（https://www.python.org/ ，安裝時勾選「Add python.exe to PATH」）。
- 一個專用的 Windows 帳號，例如 `pdm-cad`。**SolidWorks 需要使用者工作階段，不能以 LocalSystem 服務執行。**
- 這個帳號先手動開一次 SolidWorks 與 AutoCAD，完成授權、關掉歡迎畫面與「提示是否更新」等對話框。

## 2. 安裝

以 `pdm-cad` 帳號登入，開 PowerShell：

```powershell
mkdir C:\PDM-CAD-Worker
cd C:\PDM-CAD-Worker
# 把 repo 的 cad-worker 資料夾複製到這裡（或 git clone 後進入 cad-worker）
py -3.12 -m venv .venv
.\.venv\Scripts\pip install -e .
.\.venv\Scripts\python -m win32com.client.makepy "SldWorks 20xx Type Library"   # 選用：先產生 COM 型別快取
copy worker.example.toml worker.toml
notepad worker.toml
```

## 3. 建立金鑰

PDM 管理員到「系統管理 → API 金鑰」建立金鑰，用途勾選 **CAD Worker**，把金鑰填到 `worker.toml` 的 `[server] api_key`，網址填 PDM 網址（例如 `https://pdm.company.local`）。

PDM 使用 Caddy 內部憑證（`.env` 的 `PDM_TLS=internal`）時，Python 不認得這個憑證：把伺服器上匯出的根憑證（見 `deploy/上線檢查清單.md`）複製到 Worker 主機，例如 `C:\PDM-CAD-Worker\pdm-root.crt`，並在 `worker.toml` 設定 `ca_file = "C:/PDM-CAD-Worker/pdm-root.crt"`。

CAD Worker 金鑰只能領工作、下載工作中的檔案、回報結果，不能查詢 ERP 介面；ERP 金鑰也不能當 Worker 用。

## 4. 設定

- 只裝 SolidWorks：把 `[adapters]` 的 `dwg` 設成 `""`，這台就不會領 DWG 工作。
- 只裝 AutoCAD：把三個 `sw_*` 設成 `""`。
- 多台 Worker 可以同時跑，各自設定不同的 `[worker] name`。
- AutoCAD：確認 `accoreconsole` 路徑與 AutoCAD 版本相符；`DWG To PDF.pc3` 是 AutoCAD 內建的 PDF 印表機。
- 料號：組立 BOM 的料號依序讀元件的 `number_properties` 屬性，都沒有就用檔名（不含副檔名）。PDM 用料號或圖號對應到文件與外購件，對不到的行會標示「未對應」。

## 5. 檢查

```powershell
.\.venv\Scripts\python -m pdm_cad_worker check
```

應該看到：連線正常、金鑰有 CAD Worker 權限、SolidWorks 版本、accoreconsole 路徑。

## 6. 常駐

**建議：工作排程器，登入時啟動**

1. 設定 `pdm-cad` 帳號自動登入（或保持登入並鎖定螢幕），並關閉螢幕保護與睡眠。
2. 工作排程器 → 建立工作：
   - 一般：使用 `pdm-cad` 帳號，「只在使用者登入時執行」。
   - 觸發程序：登入時。
   - 動作：程式 `C:\PDM-CAD-Worker\.venv\Scripts\python.exe`，引數 `-m pdm_cad_worker run`，起始於 `C:\PDM-CAD-Worker`。
   - 設定：取消「如果工作執行超過下列時間，便停止工作」；「如果工作失敗，重新啟動間隔 1 分鐘」。

也可以用 NSSM 註冊成服務，但服務必須以 `pdm-cad` 帳號（不是 LocalSystem）執行，並允許與桌面互動；部分 SolidWorks 版本在服務工作階段下無法啟動，遇到時改用工作排程器。

紀錄檔在 `workdir\worker.log`（5 MB 輪替，保留 5 份）。

## 7. 防毒與效能

- 把 `workdir` 資料夾、`SLDWORKS.exe`、`accoreconsole.exe` 加入防毒排除，避免掃描拖慢或鎖檔。
- SolidWorks 每處理 `restart_every` 件會自動重開；單件超過 `job_timeout_seconds` 會強制結束 SolidWorks 並回報失敗，PDM 會自動重試（最多 3 次）。

## 8. 參考檔與檔名

- SolidWorks 依「檔名」在主檔所在資料夾找參考件。Worker 會把原檔與參考檔用 **上傳時的原始檔名** 放在同一個暫存資料夾。
- 組立：PDM 會一起給 BOM 子件的最新版本（遞迴），以及改版前最近兩個不同檔名的版本，因為組合件可能還在使用舊檔名。第一次匯入組立時 PDM 還沒有 BOM，建議 **整組（零件＋組立）一起匯入**，零件先轉完、組立 BOM 由 SolidWorks 寫回後，之後的簽入就會帶齊參考件。
- 工程圖：PDM 會一起給「同圖號」的 3D 文件（以及它是組立時的子件）。
- 每個子件的實際檔名（`GetPathName()`）會回傳給 PDM，用來判斷組合件使用的是哪一版。Worker 要和 PDM 一起更新，舊版 Worker 不會回傳，PDM 改用上傳時間推定。
- 缺參考件時，SolidWorks 仍會開啟，但子件屬性讀不到，BOM 料號改用檔名，工作結果會附註說明。

## 9. 手動驗證清單（第一次安裝與 CAD 改版後）

雲端開發環境沒有 Windows 與 CAD，以下項目需要在這台主機上實測。若某項不符，記下 `worker.log` 與畫面，回報給開發者調整轉接器。

| # | 測試 | 預期結果 |
|---|---|---|
| 1 | `python -m pdm_cad_worker check` | 四項都打勾 |
| 2 | PDM 管理頁「CAD Worker」 | 看到這台 Worker、最後心跳在 1 分鐘內 |
| 3 | 上傳一個 .sldprt | 幾十秒內出現縮圖；文件頁可看 3D（STEP）；有「材質」等屬性時出現資料建議，空白欄位自動填入 |
| 4 | 上傳整組零件＋.sldasm | 組立的 BOM 分頁出現第一階子件、數量正確、來源「CAD」；抑制與「排除於 BOM」的元件不在清單內 |
| 4a | 零件另存新檔名改版（03 → 04）並簽入，組立不換零件、重新簽入 | BOM 分頁該零件顯示「組合件使用 03 版，已有 04 版」，滑鼠移上去看到的檔名正確，而且沒有「依上傳時間推定」 |
| 5 | 同組立有多個組態的子件 | 依「檔案＋組態」分開計數，備註顯示組態名稱 |
| 6 | 上傳 .slddrw（同圖號已有 3D） | 文件頁顯示 PDF，多圖頁都有；標題欄屬性出現在資料建議 |
| 7 | 上傳 .dwg（有多個配置頁） | 文件頁顯示 PDF，每個配置一頁 |
| 8 | 上傳 .dwg（只有模型空間） | PDF 一頁，內容為模型空間 |
| 9 | 上傳缺參考件的 .sldasm | 工作完成；BOM 料號為檔名；結果附註「子件沒有載入」 |
| 10 | 上傳損毀的檔案（改副檔名的文字檔） | 工作失敗、不重試，管理頁顯示原因 |
| 11 | 執行中把 SolidWorks 從工作管理員結束 | 工作回報失敗並自動重試，Worker 繼續處理下一件 |
| 12 | 拔網路 2 分鐘再接回 | Worker 自動恢復，紀錄檔有重試訊息 |
| 13 | 連續處理 60 件以上 | SolidWorks 在第 50 件後重開，記憶體不持續成長 |

### 可能需要依版本調整的地方

- `adapters/solidworks.py`：`OpenDoc6` 選項、`Extension.SaveAs` 參數、PDF 匯出 `SetSheets` 的列舉值、`CustomPropertyManager.Get6/Get5/Get4` 的回傳順序、STL 單位（建議在 SolidWorks 選項設定 STL 輸出單位為公釐、二進位格式）。
- `worker.toml` 的 `plot_script`：AutoCAD 不同版本 `-PLOT` 的提示順序可能不同。可在 AutoCAD 指令列手動輸入 `-PLOT` 對照每個提示，再調整腳本行數。AutoCAD 腳本裡空白等於 Enter：配置名稱或 `workdir` 路徑有空白時，請測試是否需要在腳本中把 `{layout}`、`{output}` 加上雙引號。

## 10. 疑難排解

| 現象 | 處理 |
|---|---|
| `check` 顯示 401／403 | 金鑰錯誤、已停用，或建立時沒勾 CAD Worker |
| 管理頁顯示 Worker 離線 | 確認 `pdm-cad` 帳號已登入、排程工作在執行、`worker.log` 最後的錯誤 |
| 工作一直逾時 | 開 SolidWorks 時跳出對話框（授權、更新、遺失參考）；以 `pdm-cad` 帳號手動開該檔案確認 |
| 3D 預覽比例不對 | SolidWorks 系統選項 → 匯出 → STL 單位改為公釐 |
| DWG 沒有 PDF | 手動執行 `accoreconsole.exe /i 檔案.dwg /s plot.scr` 看輸出，調整 `plot_script` |
| 要重新轉換既有圖檔 | 管理頁「CAD Worker」→「回補既有圖檔」，或在文件頁按「重新轉檔」 |

# ruff: noqa: E501  （預設驗收項目是資料表，一列一項比較好對照）
"""P66 上線驗收：部署（IT）→ 試點 → 全面上線前，三階段驗收項目與結果。

- 預設項目整合 deploy/上線檢查清單.md、cad-worker/install.md 的手動驗證清單與試點作業情境；
- kind=auto 的項目由部署檢查腳本（app.tools.go_live_check）回寫；
- 階段的必要項目全部「通過」或「不適用」，才判定可進入下一階段。
"""

from __future__ import annotations

import io
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.models import GoLiveItem, GoLiveResult, Role, SystemSetting, User
from app.services import audit

STAGES = {"deploy": "部署驗證（IT）", "pilot": "試點（2～4 週）", "rollout": "全面上線前"}
STATUSES = {"pass": "通過", "fail": "不通過", "na": "不適用"}
KINDS = {"manual": "人工", "auto": "自動檢查"}
SYSTEMS = {"": "", "ad": "AD", "cad": "CAD Worker", "erp": "ERP", "smtp": "Email", "nas": "NAS 備份", "ai": "AI 供應者", "line": "LINE"}
MAX_ATTACHMENT = 10 * 1024 * 1024
ATTACHMENT_TYPES = ("image/png", "image/jpeg", "image/gif", "image/webp", "application/pdf")

# (code, stage, module, title, steps, expected, kind, required, system)
D = "deploy"
P = "pilot"
R = "rollout"
DEFAULT_ITEMS: list[tuple[str, str, str, str, str, str, str, bool, str]] = [
    # ---------------------------------------------------------------- 部署驗證：自動檢查（deploy/verify.sh）
    ("auto.services", D, "部署", "所有容器都在執行", "deploy 資料夾執行 ./verify.sh", "caddy、postgres、redis、backend、worker、line、frontend、backup 都是 running／healthy", "auto", True, ""),
    ("auto.https", D, "部署", "HTTPS 憑證有效、HTTP 自動轉 HTTPS", "./verify.sh", "憑證可被主機信任（內部憑證時以根憑證驗證）；http:// 轉到 https://", "auto", True, ""),
    ("auto.ports", D, "部署", "資料庫與 Redis 沒有對外開放", "./verify.sh", "5432、6379、9000 沒有在 0.0.0.0 監聽", "auto", True, ""),
    ("auto.env", D, "部署", ".env 權限與密碼", "./verify.sh", ".env 權限 600；沒有 change-me 範例值", "auto", True, ""),
    ("auto.database", D, "部署", "資料庫與資料表版本", "./verify.sh", "連線正常，資料表版本與程式一致", "auto", True, ""),
    ("auto.storage", D, "部署", "檔案儲存讀寫", "./verify.sh", "讀寫測試正常、磁碟剩餘空間足夠", "auto", True, ""),
    ("auto.queue", D, "部署", "背景工作（縮圖、索引、Email）", "./verify.sh", "至少 1 個背景 Worker 連線中，測試工作完成", "auto", True, ""),
    ("auto.upload", D, "部署", "上傳、下載與預覽", "./verify.sh 建立測試文件、上傳 PDF、下載比對、取預覽", "下載內容與上傳一致（SHA-256），預覽與縮圖正常", "auto", True, ""),
    ("auto.search", D, "部署", "文件搜尋", "./verify.sh", "以圖號搜尋得到測試文件", "auto", True, ""),
    ("auto.backup_target", D, "備份還原", "NAS 備份位置", "./verify.sh", "備份資料夾已掛載且有 .pdm-backup-target 標記檔", "auto", True, "nas"),
    ("auto.backup_recent", D, "備份還原", "最近一次備份成功", "./verify.sh（第一次請先手動備份：docker compose run --rm backup backup.sh）", "26 小時內有成功的備份", "auto", True, "nas"),
    ("auto.email", D, "通知", "寄測試信", "./verify.sh --email 自己的信箱", "收得到測試信，沒有被當成垃圾信", "auto", True, "smtp"),
    ("auto.ldap", D, "帳號", "AD 服務帳號與群組", "./verify.sh --ldap-user 同仁帳號", "找得到人員，群組與角色正確", "auto", True, "ad"),
    ("auto.erp", D, "BOM／ERP", "ERP webhook 連線", "./verify.sh", "ERP 端收到測試事件並回應 2xx", "auto", True, "erp"),
    ("auto.cad", D, "CAD", "CAD Worker 連線中", "./verify.sh", "至少一台 Worker，最後心跳在 5 分鐘內", "auto", True, "cad"),
    # ---------------------------------------------------------------- 部署驗證：人工
    ("deploy.root_cert", D, "部署", "同仁電腦信任 PDM 憑證", "用內部憑證時由 IT 派送根憑證；隨機挑 3 台同仁電腦開 PDM 網址", "網址列有鎖頭、沒有憑證警告", "manual", True, ""),
    ("deploy.admin_password", D, "帳號", "初始管理員已改密碼並填 Email", "登入後右上角名字 →「我的帳號」", "密碼已改、Email 已填；本機管理員密碼由 2 人保管", "manual", True, ""),
    ("deploy.system_status", D, "部署", "系統狀態頁全部綠色", "管理員開「系統狀態」", "資料庫、檔案儲存、背景工作、備份等項目都是綠色（AI 等選用項目可為黃色）", "manual", True, ""),
    ("deploy.restore_drill", D, "備份還原", "還原演練（另一台主機）", "依上線檢查清單第 8 步，在測試主機用 ./restore.sh 還原最新備份", "可登入；文件數相同；隨機 3 份圖面預覽、下載正確；BOM 正確；稽核紀錄是備份當時的最新紀錄。記下花費時間", "manual", True, "nas"),
    ("deploy.env_saved", D, "備份還原", ".env 另存到安全的地方", "存到密碼管理器或保險箱", "還原時拿得到同一份 .env", "manual", True, ""),
    ("deploy.ldap_sync", D, "帳號", "AD 同步人員名單", "系統狀態 →「立即同步」，到使用者管理檢查", "人員、角色與 AD 群組一致；離職人員已停用", "manual", True, "ad"),
    ("deploy.ldap_login", D, "帳號", "同仁用 AD 帳號登入", "管理員、工程師、唯讀各找 1 位同仁登入", "登入成功，角色正確；不在三個群組的人不能登入", "manual", True, "ad"),
    ("deploy.cad_install", D, "CAD", "CAD Worker 安裝與 check", "依 cad-worker/install.md 安裝；執行 python -m pdm_cad_worker check", "四項都打勾；管理頁看到這台 Worker", "manual", True, "cad"),
    ("deploy.watermark", D, "部署", "浮水印與檢視者權限", "「浮水印設定」填公司名稱、預覽範例；確認檢視者名單", "中文字型正常；檢視者只能下載有浮水印的 PDF", "manual", True, ""),
    # ---------------------------------------------------------------- 試點：CAD Worker（cad-worker/install.md 手動驗證清單）
    ("cad.part", P, "CAD", "上傳 SolidWorks 零件", "上傳一個 .sldprt", "幾十秒內出現縮圖；可看 3D（STEP）；屬性出現在資料建議", "manual", True, "cad"),
    ("cad.assembly", P, "CAD", "上傳組立並產生 BOM", "上傳整組零件＋.sldasm", "BOM 分頁出現第一階子件、數量正確、來源 CAD；抑制與排除於 BOM 的元件不在清單", "manual", True, "cad"),
    ("cad.config", P, "CAD", "多組態子件", "同組立有多個組態的子件", "依檔案＋組態分開計數，備註顯示組態名稱", "manual", True, "cad"),
    ("cad.drawing", P, "CAD", "SolidWorks 工程圖轉 PDF", "上傳 .slddrw（同圖號已有 3D）", "顯示 PDF、多圖頁都有；標題欄屬性出現在資料建議", "manual", True, "cad"),
    ("cad.dwg", P, "CAD", "AutoCAD 圖轉 PDF", "上傳有多個配置頁與只有模型空間的 .dwg 各一", "每個配置一頁；只有模型空間時一頁", "manual", True, "cad"),
    ("cad.missing_ref", P, "CAD", "缺參考件的組立", "上傳缺參考件的 .sldasm", "工作完成；BOM 料號為檔名；附註「子件沒有載入」", "manual", False, "cad"),
    ("cad.broken", P, "CAD", "損毀檔案", "上傳改副檔名的文字檔", "工作失敗、不重試，管理頁顯示原因", "manual", False, "cad"),
    ("cad.recover", P, "CAD", "SolidWorks 當機與斷網恢復", "執行中結束 SolidWorks；拔網路 2 分鐘再接回", "工作失敗後自動重試；Worker 自動恢復", "manual", True, "cad"),
    ("cad.volume", P, "CAD", "連續處理 60 件", "一次上傳 60 件以上", "SolidWorks 第 50 件後重開，記憶體不持續成長", "manual", False, "cad"),
    # ---------------------------------------------------------------- 試點：資料匯入
    ("import.nas", P, "資料匯入", "試點機種的 NAS 舊圖匯入", "設定 → 舊圖匯入：選試點機種資料夾，預覽修正後匯入（抽查完成時自動寫入結果）", "匯入筆數與 NAS 檔案數相符；沒有失敗或已說明原因", "manual", True, ""),
    ("import.spot_check", P, "資料匯入", "舊圖抽查", "舊圖匯入精靈的「抽查」：隨機抽 20 份核對圖號、版次、名稱、檔案能開", "全部正確；錯誤的已修正", "manual", True, ""),
    ("import.cad_backfill", P, "資料匯入", "舊圖 CAD 回補與內容索引", "CAD Worker 頁「回補既有圖檔」；AI 設定「補做未處理的文件」", "舊圖有縮圖與 PDF；可用內容搜尋", "manual", False, "cad"),
    ("import.parts", P, "資料匯入", "試點機種外購件與料號", "匯入或建立試點機種用到的外購件與料號", "BOM 子件都對得到料號或外購件", "manual", True, ""),
    # ---------------------------------------------------------------- 試點：日常作業情境
    ("flow.number", P, "文件", "圖號申請與預約", "試點工程師申請新圖號、預約一段號碼", "依編碼規則給號；預約到期有提醒", "manual", True, ""),
    ("flow.upload", P, "文件", "建立文件、簽出簽入", "上傳新圖、簽出修改、簽入", "版次與檔案正確；簽出期間別人不能修改", "manual", True, ""),
    ("flow.review", P, "審核發行", "送審、會簽與發行", "送審一份圖面，審核者在系統內簽核（含退回一次）", "通知收到；退回後修改再送；發行後版次與核准章正確", "manual", True, ""),
    ("flow.transmittal", P, "審核發行", "發圖單給現場或廠商", "對發行的圖建立發圖單", "對方收到並簽收；紀錄可查", "manual", True, ""),
    ("flow.ecn", P, "變更", "ECR／ECN 改版", "對已發行的圖提出 ECR → ECN → 改版發行", "舊版標示作廢；影響分析列出相關組立與紙本", "manual", True, ""),
    ("flow.bom", P, "BOM／ERP", "BOM 建立與比較", "試點機種組立的 BOM（CAD 或 Excel 匯入），改版後比較", "BOM 階層、數量正確；版次比較列出差異", "manual", True, ""),
    ("flow.erp", P, "BOM／ERP", "發行送 ERP", "發行有 BOM 的組立、新料號", "ERP 收到 BOM 與料號，內容一致", "manual", True, "erp"),
    ("flow.mech_calc", P, "機構計算", "機構計算與計算書", "試點機種的馬達選型、主軸承、凸輪等計算，寫入計算書", "結果與既有手算或 Excel 一致（誤差在可接受範圍）", "manual", True, ""),
    ("flow.calc_pack", P, "機構計算", "機種計算包與規格表", "建立試點機種計算包、加入紀錄、發行規格表、匯出 PDF", "規格表數值與型錄一致；匯出格式可直接給業務", "manual", True, ""),
    ("flow.field_report", P, "現場", "圖面 QR 碼與現場回報", "現場用手機掃圖面 QR 碼、送一筆回報", "開到最新版；回報通知設計者", "manual", True, ""),
    ("flow.notify", P, "通知", "Email 與系統通知", "上述流程中觀察通知", "該收到的人都收到；信件連結可開", "manual", True, "smtp"),
    ("flow.search", P, "文件", "搜尋與下載權限", "用圖號、名稱、內容搜尋；檢視者下載", "找得到；檢視者只能拿浮水印 PDF", "manual", True, ""),
    ("flow.performance", P, "部署", "速度", "尖峰時段開文件庫、預覽大圖、打包下載", "頁面 3 秒內出現；大圖預覽可接受", "manual", True, ""),
    ("flow.feedback", P, "營運", "試點意見彙整", "同仁用右下角「意見回報」回報；每週檢討會在「意見回報」頁匯出 Excel 逐項追蹤", "嚴重問題 0 件（有嚴重回報未結案時試點不能進入下一階段）；一般問題都有負責人與期限", "manual", True, ""),
    # ---------------------------------------------------------------- 試點：專案、業務與訂單（P104～P110）
    ("account.jobs", P, "帳號", "依職務看到不同的選單", "用研發主管、工程師、業務、品保、現場的帳號各登入一次，看左邊選單與首頁", "業務看不到機構計算、變更管理與成本；現場只看得到圖面、料件、生產與品質；沒有職務的人只能用「我的帳號」", "manual", True, ""),
    ("work.overview", P, "專案與工作", "主管總覽看得出重點", "研發主管開「專案與工作 → 主管總覽」，點「需要處理」的一項進去看", "逾期、卡住與送審太久的都列出原因；各專案進度與每人工作量合理", "manual", True, ""),
    ("work.dispatch", P, "專案與工作", "派工與調整時程", "研發主管在專案的「工作」分頁新增一項工作給組員，再到「時程」拖動一項工作，選「一起順延」", "組員收到通知；後面的工作跟著改日期，看得到前後差異", "manual", True, ""),
    ("work.report", P, "專案與工作", "回報工作與圖面進度", "工程師開「我的工作」：開始一項、把一項回報卡住並寫原因；再開一項有連結圖面的工作", "主管收到卡住通知；有圖面的工作不用自己改狀態，全部發行後自動完成", "manual", True, ""),
    ("work.weekly", P, "專案與工作", "週報與加班核准", "研發主管開「週報」看部門週報、寫補充、按「定稿」並匯出；到「加班規劃」核准一筆並列印月表", "週報不用自己填，內容和工作一致；加班核准後同仁收到通知，月表有簽名欄", "manual", True, ""),
    ("sales.request", P, "業務", "業務開需求單", "業務開「業務 → 需求單」按「開需求單」，填需要什麼、希望完成日與說明，附一張照片", "三項就能送出；看得到目前是誰處理、什麼時候好", "manual", True, ""),
    ("sales.dispatch", P, "業務", "設計主管派需求單", "研發主管派一張待派工的需求單；預計完成日選比業務希望的晚", "看得到每人手上的工作量；晚於希望日時要寫原因；業務收到通知", "manual", True, ""),
    ("sales.confirm", P, "業務", "業務確認或退回", "業務開一張「待業務確認」的需求單看附件，按「不符合，退回」寫原因；設計部改好後再按「符合，結案」", "組員的工作標「業務退回」並看到原因；結案後雙方都收到通知", "manual", True, ""),
    ("sales.order_entry", P, "業務", "登錄藍單", "工程師開「業務 → 訂單與交期」按「登錄藍單」，拍照或選掃描檔，填藍單號、客戶、機型、數量與交期", "左邊看藍單、右邊填資料；自動帶出負責業務；業務收到核對通知", "manual", True, ""),
    ("sales.order_check", P, "業務", "業務核對與回報改單", "業務核對一張新登錄的訂單，按「內容正確」；另一張按「有誤，要修改」寫出要改的地方", "設計部收到通知；更正後會請業務再核對一次", "manual", True, ""),
    ("sales.order_progress", P, "業務", "訂單進度與延誤", "研發主管看訂單清單最前面有狀況的訂單，回報一個階段的進度，再修改一張訂單的交期", "延誤原因寫得清楚；改交期要寫原因，業務收到通知；前後差異留在「經過」", "manual", True, ""),
    ("sales.team", P, "業務", "業務只看得到自己的，主管看全部", "業務與業務主管各開一次「需求單」與「訂單與交期」", "業務只看到自己負責的；業務主管看得到全部業務的", "manual", True, ""),
    ("shop.machine", P, "現場", "機台與訂單連動", "現場開「生產與現場 → 出貨機台」，新增一台並填訂單編號；再把一台改成已出貨", "訂單自動顯示組裝中與「1／3 台」；全部出貨後訂單自動完成", "manual", True, ""),
    ("quality.issue", P, "品質管理", "服務工單與品質異常", "品保開「服務工單」填處理結果；到「品質異常與 8D」把一件異常往下一步推進", "負責人與期限清楚；指派的人收到通知", "manual", True, ""),
    ("ai.chat", P, "AI", "AI 助理問答與看圖", "工程師開「設計開發 → AI 助理」問一個規範或圖面的問題，再選一張圖面框選範圍來問", "回答附出處可以點開核對；不能送到公司外面的資料不會送出", "manual", False, "ai"),
    ("import.legacy", P, "資料匯入", "舊專案管理系統試匯", "依上線檢查清單，用真實備份在測試機試匯一次並對帳，再清除", "專案、工作與附件數量相符；進行中的都搬進來，已結案的在封存頁查得到", "manual", False, ""),
    ("line.notify", P, "業務", "LINE 通知與查詢", "業務到「我的帳號」綁定 LINE；設計主管派一張需求單；在 LINE 輸入「待處理」與藍單號", "收得到通知；查得到的範圍和 PDM 相同；訊息沒有金額、成本與圖面", "manual", True, "line"),
    # ---------------------------------------------------------------- 全面上線前
    ("rollout.accounts", R, "帳號", "全部門帳號與權限", "AD 群組加入全部門；設定審核群組與流程；到 設定 → 帳號權限檢查 執行異常檢查並按「寫入上線驗收」；匯出各部門權限表請部門主管簽名", "每位同仁角色正確；審核流程與現行簽核一致；異常檢查沒有錯誤；各部門權限表已簽回", "manual", True, ""),
    ("rollout.workflows", R, "審核發行", "審核流程與群組設定", "「群組／職務」「審核流程」依各類文件設定", "各類文件送審時走到正確的人", "manual", True, ""),
    ("rollout.import", R, "資料匯入", "其餘 NAS 舊圖匯入", "到 設定 → 全面上線 →「匯入計畫」按「掃描 NAS 建議」排定每個機種的負責人與預定日，逐一建立批次匯入並抽查，完成後按「寫入上線驗收」", "每個機種都匯入完成、抽查全部正確", "manual", True, ""),
    ("rollout.training", R, "營運", "教育訓練", "各角色先讀說明中心（右上角問號或側欄「說明中心」）的文章，管理員在「說明中心 → 閱讀情形」確認；再為工程師、審核者、現場各辦一場實機操作；新進同仁用「新人訓練」指派學習路徑與導師；業務與設計工程師各試一張「客戶詢價」從建單到回覆；審核者用一個轉台組立 STEP 試剖面、爆炸圖與 3D 標註；工程師用一個轉台組立產生作業指導書並印 PDF；工程師用轉台軸向間隙範本做一次公差分析並寫入計算書；用一台轉台做一次出貨精度檢驗（匯入雷射干涉儀檔案）並產生英文報告；用一台轉台做一次分度補償（寫入機台參數）並再驗確認；用一台轉台記錄一次凸輪預壓調整（含建議值）；用一台轉台做一次夾緊與剎車測試（納入出貨文件包）；用一台轉台做一次出貨加注並產生客戶潤滑保養表", "每位同仁該讀的說明都已讀；簽到表；同仁會基本操作", "manual", True, ""),
    ("rollout.nas_policy", R, "營運", "NAS 改為唯讀", "到 設定 → 全面上線 →「NAS 唯讀」設定切換日並發送公告；IT 把 NAS 舊資料夾改唯讀；切換日之後按「立即掃描」（每天也會自動掃描），再按「寫入上線驗收」", "已公告；切換日之後 NAS 沒有新檔寫入", "manual", True, ""),
    ("rollout.backup_restore", R, "備份還原", "上線前再做一次還原演練", "同部署階段的還原演練，用正式資料", "成功並記錄花費時間", "manual", True, "nas"),
    ("rollout.monitoring", R, "營運", "例行檢查排定負責人", "到 設定 → 例行維護 按「載入預設項目」，每項指派負責人與代理人，再按「寫入上線驗收」", "每項例行維護都有負責人、沒有逾期；自動檢查項目正常完成", "manual", True, ""),
    ("rollout.signoff", R, "營運", "主管簽核上線", "到 設定 → 全面上線 →「主管簽核」發起簽核並加入各部門主管，主管在系統內核准或退回", "所有主管核准，系統自動公告上線日", "manual", True, ""),
]


# ---------------------------------------------------------------- 外部系統是否已設定


def systems_configured(db: Session) -> dict[str, bool]:
    from app.services import cad, ldap_auth
    from app.services.ai import settings as ai_settings
    from app.services.line import config as line_config

    s = get_settings()
    provider = ai_settings.get(db)["provider"]
    backup = db.get(SystemSetting, "backup_status")
    return {
        "ad": ldap_auth.enabled(),
        "cad": bool(cad.status(db)["workers"]),
        "erp": bool(s.webhook_url or s.item_webhook_url),
        "smtp": bool(s.smtp_host),
        "nas": backup is not None,
        "ai": provider not in ("off", "manual") and ai_settings.availability(provider)[0],
        "line": line_config.relay_ready(),
    }


# ---------------------------------------------------------------- 讀取


def _load(db: Session) -> list[GoLiveItem]:
    return list(db.scalars(
        select(GoLiveItem).options(selectinload(GoLiveItem.results).selectinload(GoLiveResult.tester), selectinload(GoLiveItem.assignee))
        .order_by(GoLiveItem.sort, GoLiveItem.id)
    ).all())


def get_item(db: Session, iid: int) -> GoLiveItem:
    it = db.get(GoLiveItem, iid)
    if not it:
        raise HTTPException(404, "找不到驗收項目")
    return it


def _user(u: User | None) -> dict | None:
    return {"id": u.id, "name": u.display_name or u.username} if u else None


def result_out(r: GoLiveResult) -> dict:
    return {
        "id": r.id, "status": r.status, "status_label": STATUSES[r.status], "note": r.note, "source": r.source,
        "attachment": {"name": r.attachment_name, "type": r.attachment_type} if r.attachment_key else None,
        "tester": _user(r.tester), "created_at": r.created_at.isoformat() if r.created_at else None,
    }


def item_out(it: GoLiveItem, configured: dict[str, bool], history: bool = False, feedback_open: int = 0) -> dict:
    latest = it.results[-1] if it.results else None
    o = {
        "id": it.id, "code": it.code, "stage": it.stage, "module": it.module, "title": it.title, "steps": it.steps,
        "expected": it.expected, "kind": it.kind, "required": it.required, "system": it.system,
        "system_label": SYSTEMS.get(it.system, it.system), "system_configured": configured.get(it.system, True) if it.system else True,
        "assignee": _user(it.assignee), "sort": it.sort, "active": it.active,
        "latest": result_out(latest) if latest else None, "results": len(it.results), "feedback_open": feedback_open,
    }
    if history:
        o["history"] = [result_out(r) for r in reversed(it.results)]
    return o


def _status(it: GoLiveItem) -> str:
    return it.results[-1].status if it.results else "pending"


def stage_summary(items: list[GoLiveItem], critical_open: int = 0) -> list[dict]:
    """critical_open：未結案的嚴重意見回報（P68）；試點階段有嚴重回報未結案時不可進入下一階段。"""
    out = []
    for key, label in STAGES.items():
        rows = [i for i in items if i.stage == key and i.active]
        req = [i for i in rows if i.required]
        cnt = {s: sum(1 for i in rows if _status(i) == s) for s in ("pass", "fail", "na", "pending")}
        blocking = [i for i in req if _status(i) not in ("pass", "na")]
        critical = critical_open if key == "pilot" else 0
        out.append({
            "key": key, "label": label, "total": len(rows), "required": len(req), **cnt,
            "ready": bool(req) and not blocking and not critical, "blocking": len(blocking), "critical_feedback": critical,
        })
    return out


def _feedback_counts(db: Session) -> tuple[int, dict[int, int]]:
    from app.services import feedback

    return feedback.open_critical(db), feedback.open_by_item(db)


def overview(db: Session, user: User) -> dict:
    items = _load(db)
    conf = systems_configured(db)
    fails = [i for i in items if i.active and _status(i) == "fail"]
    critical, by_item = _feedback_counts(db)
    return {
        "items": [item_out(i, conf, feedback_open=by_item.get(i.id, 0)) for i in items],
        "stages": stage_summary(items, critical),
        "critical_feedback": critical,
        "systems": conf,
        "failing": [{"id": i.id, "stage": i.stage, "module": i.module, "title": i.title, "note": i.results[-1].note} for i in fails],
        "mine_pending": sum(1 for i in items if i.active and i.assignee_id == user.id and _status(i) == "pending"),
        "stage_labels": STAGES, "system_labels": {k: v for k, v in SYSTEMS.items() if k},
    }


def pending_for(db: Session, user: User) -> int:
    """首頁待辦：指派給我、還沒有結果的項目。"""
    latest = select(GoLiveResult.item_id).distinct()
    return int(db.scalar(
        select(func.count()).select_from(GoLiveItem)
        .where(GoLiveItem.assignee_id == user.id, GoLiveItem.active.is_(True), GoLiveItem.id.not_in(latest))
    ) or 0)


# ---------------------------------------------------------------- 項目維護（管理員）


def _admin(user: User) -> None:
    if user.role != Role.admin:
        raise HTTPException(403, "只有管理員可以維護驗收項目")


def load_defaults(db: Session, user: User) -> int:
    _admin(user)
    have = set(db.scalars(select(GoLiveItem.code)).all())
    added = 0
    for n, (code, stage, module, title, steps, expected, kind, required, system) in enumerate(DEFAULT_ITEMS):
        if code in have:
            continue
        db.add(GoLiveItem(code=code, stage=stage, module=module, title=title, steps=steps, expected=expected, kind=kind,
                          required=required, system=system, sort=(n + 1) * 10))
        added += 1
    db.flush()
    audit.log(db, user, "go_live_defaults", "go_live", None, added=added)
    return added


def _clean(data: dict) -> dict:
    out = {}
    if "stage" in data:
        if data["stage"] not in STAGES:
            raise HTTPException(422, "階段只能是部署、試點或全面上線前")
        out["stage"] = data["stage"]
    if "system" in data:
        if (data["system"] or "") not in SYSTEMS:
            raise HTTPException(422, "外部系統不正確")
        out["system"] = data["system"] or ""
    if "title" in data:
        t = (data["title"] or "").strip()
        if not t:
            raise HTTPException(422, "請填項目名稱")
        out["title"] = t[:200]
    for k, n in (("module", 40), ("steps", 4000), ("expected", 4000)):
        if k in data:
            out[k] = (data[k] or "").strip()[:n]
    for k in ("required", "active"):
        if k in data and data[k] is not None:
            out[k] = bool(data[k])
    if "sort" in data and data["sort"] is not None:
        out["sort"] = int(data["sort"])
    return out


def create_item(db: Session, user: User, data: dict) -> GoLiveItem:
    _admin(user)
    fields = _clean({"stage": "pilot", **data})
    if "title" not in fields:
        raise HTTPException(422, "請填項目名稱")
    last = db.scalar(select(func.max(GoLiveItem.sort))) or 0
    it = GoLiveItem(code="tmp", kind="manual", sort=last + 10, **fields)
    db.add(it)
    db.flush()
    it.code = f"custom.{it.id}"
    if data.get("assignee_id"):
        _set_assignee(db, it, data["assignee_id"])
    audit.log(db, user, "go_live_item_create", "go_live", it.id, title=it.title)
    return it


def _set_assignee(db: Session, it: GoLiveItem, uid: int | None) -> None:
    if uid is None:
        it.assignee_id, it.assignee = None, None
        return
    u = db.get(User, int(uid))
    if not u or not u.is_active:
        raise HTTPException(422, "負責人不存在或已停用")
    it.assignee_id, it.assignee = u.id, u


def update_item(db: Session, user: User, it: GoLiveItem, data: dict) -> GoLiveItem:
    _admin(user)
    for k, v in _clean(data).items():
        setattr(it, k, v)
    if "assignee_id" in data:
        _set_assignee(db, it, data["assignee_id"])
    db.flush()
    audit.log(db, user, "go_live_item_update", "go_live", it.id, fields=sorted(data))
    return it


def delete_item(db: Session, user: User, it: GoLiveItem) -> None:
    _admin(user)
    from app.storage import get_storage  # noqa: F401  附件留在儲存區（內容不再被引用），比照其他模組不實體刪除

    audit.log(db, user, "go_live_item_delete", "go_live", it.id, title=it.title, code=it.code)
    db.delete(it)
    db.flush()


# ---------------------------------------------------------------- 結果


def can_record(user: User, it: GoLiveItem) -> bool:
    return user.role == Role.admin or (it.assignee_id == user.id)


def add_result(db: Session, user: User, it: GoLiveItem, status: str, note: str = "",
               attachment: tuple[str, str, bytes] | None = None, source: str = "manual") -> GoLiveResult:
    if source == "manual" and not can_record(user, it):  # 系統功能寫回（例如主管簽核）不受負責人限制
        raise HTTPException(403, "只有負責人或管理員可以填寫這個項目的結果")
    if status not in STATUSES:
        raise HTTPException(422, "結果只能是通過、不通過或不適用")
    note = (note or "").strip()
    if status in ("fail", "na") and not note and source == "manual":
        raise HTTPException(422, "不通過或不適用時請填寫說明")
    r = GoLiveResult(item=it, status=status, note=note[:4000], source=source, tester=user, tester_id=user.id)
    if attachment:
        name, ctype, data = attachment
        if ctype not in ATTACHMENT_TYPES:
            raise HTTPException(422, "附件只能是圖片（PNG、JPEG、GIF、WebP）或 PDF")
        if len(data) > MAX_ATTACHMENT:
            raise HTTPException(413, "附件不能超過 10 MB")
        db.add(r)
        db.flush()
        from app.storage import get_storage

        key = f"go-live/{it.id}/{r.id}-{name[-80:]}"
        get_storage().put_bytes(key, data, ctype)
        r.attachment_key, r.attachment_name, r.attachment_type = key, name[:255], ctype
    else:
        db.add(r)
    db.flush()
    audit.log(db, user, "go_live_result", "go_live", it.id, status=status, source=source)
    return r


def record_by_code(db: Session, user: User, code: str, status: str, note: str, source: str) -> GoLiveResult | None:
    """其他功能（例如 P67 匯入精靈）寫入結果；項目還沒載入或已停用時略過。"""
    it = db.scalar(select(GoLiveItem).where(GoLiveItem.code == code))
    if not it or not it.active:
        return None
    return add_result(db, user, it, status, note, source=source)


def attachment(db: Session, rid: int) -> tuple[GoLiveResult, bytes]:
    r = db.get(GoLiveResult, rid)
    if not r or not r.attachment_key:
        raise HTTPException(404, "找不到附件")
    from app.storage import get_storage

    return r, get_storage().read_bytes(r.attachment_key)


def auto_results(db: Session, user: User, results: list[dict], host: str = "") -> dict:
    """部署檢查腳本回寫：只寫入 kind=auto 的已知項目；結果沒變時不重複寫。"""
    _admin(user)
    items = {i.code: i for i in db.scalars(select(GoLiveItem).where(GoLiveItem.kind == "auto")).all()}
    written, skipped, unknown = 0, 0, []
    for row in results:
        it = items.get(str(row.get("code", "")))
        if not it:
            unknown.append(row.get("code"))
            continue
        status = row.get("status")
        if status not in STATUSES:
            raise HTTPException(422, f"{it.code} 的結果不正確")
        note = (row.get("note") or "").strip()
        if host:
            note = f"{note}（{host}）" if note else f"（{host}）"
        last = it.results[-1] if it.results else None
        if last and last.source == "auto" and last.status == status and last.note == note:
            skipped += 1
            continue
        db.add(GoLiveResult(item=it, status=status, note=note[:4000], source="auto", tester=user, tester_id=user.id))
        written += 1
    db.flush()
    from app.services import maintenance

    maintenance.verify_reported(db, results, host)
    audit.log(db, user, "go_live_auto_results", "go_live", None, written=written, host=host)
    return {"written": written, "unchanged": skipped, "unknown": [u for u in unknown if u]}


# ---------------------------------------------------------------- 匯出


def report_xlsx(db: Session) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    items = _load(db)
    conf = systems_configured(db)
    wb = Workbook()
    ws = wb.active
    ws.title = "總覽"
    ws.append(["PDM 上線驗收報告"])
    ws["A1"].font = Font(size=14, bold=True)
    ws.append([f"匯出時間：{datetime.now().strftime('%Y-%m-%d %H:%M')}"])
    ws.append([])
    ws.append(["階段", "項目數", "必要項目", "通過", "不通過", "不適用", "未測", "判定"])
    for s in stage_summary(items, _feedback_counts(db)[0]):
        verdict = "可進入下一階段" if s["ready"] else "、".join(
            x for x in (f"尚有 {s['blocking']} 項必要項目未通過" if s["blocking"] else "",
                        f"{s['critical_feedback']} 件嚴重回報未結案" if s["critical_feedback"] else "") if x) or "尚無必要項目"
        ws.append([s["label"], s["total"], s["required"], s["pass"], s["fail"], s["na"], s["pending"], verdict])
    for c in ws[4]:
        c.font = Font(bold=True)
    ws.append([])
    ws.append(["簽核", "", "日期", ""])
    ws.append(["資訊（IT）", "", "", ""])
    ws.append(["設計主管", "", "", ""])
    for col, w in zip("ABCDEFGH", (22, 10, 10, 8, 8, 8, 8, 30), strict=True):
        ws.column_dimensions[col].width = w

    fills = {"pass": "E8F5E9", "fail": "FFEBEE", "na": "F5F5F5"}
    for key, label in STAGES.items():
        sh = wb.create_sheet(label.split("（")[0])
        sh.append(["模組", "項目", "操作步驟", "預期結果", "類型", "必要", "外部系統", "負責人", "結果", "說明", "測試人", "日期"])
        for c in sh[1]:
            c.font = Font(bold=True)
        for it in [i for i in items if i.stage == key and i.active]:
            last = it.results[-1] if it.results else None
            sys_label = SYSTEMS.get(it.system, "")
            if it.system and not conf.get(it.system, True):
                sys_label += "（未設定）"
            sh.append([
                it.module, it.title, it.steps, it.expected, KINDS[it.kind], "是" if it.required else "", sys_label,
                it.assignee.display_name if it.assignee else "", STATUSES[last.status] if last else "未測", last.note if last else "",
                (last.tester.display_name if last and last.tester else ""), last.created_at.strftime("%Y-%m-%d") if last and last.created_at else "",
            ])
            if last:
                sh.cell(sh.max_row, 9).fill = PatternFill("solid", fgColor=fills[last.status])
        for col, w in zip("ABCDEFGHIJKL", (10, 28, 40, 40, 8, 6, 10, 10, 8, 30, 10, 11), strict=True):
            sh.column_dimensions[col].width = w
        for row in sh.iter_rows(min_row=2):
            for c in row:
                c.alignment = Alignment(wrap_text=True, vertical="top")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

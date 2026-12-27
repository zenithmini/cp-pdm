"""使用說明書第二部分：依左側選單逐項說明（P89）。

GROUPS 必須和 frontend/src/lib/nav.tsx 的 NAV_GROUPS 一致（分類、順序、key、網址、名稱、是否限管理員），
tests/test_manuals.py 會比對。每一項附一段簡短說明；有對應說明文章（依文章的 paths）時，說明書會接著放入文章內容。
"""

# (key, 分類名稱, [(key, 網址, 名稱, 限管理員, 說明)])
GROUPS: list[tuple[str, str, list[tuple[str, str, str, bool, str]]]] = [
    ("g-work", "專案與工作", [
        ("tasks", "/tasks", "我的工作", False, "自己負責、協作與派出去的工作；連結圖面的工作會依簽出、送審、發行自動更新狀態。"),
        ("work-overview", "/work-overview", "主管總覽", False,
         "逾期與卡住的工作、各專案進度、每人工作量、本週完成與下週到期。主管看全部，專案負責人看自己的專案。"),
        ("weekly-reports", "/weekly-reports", "週報", False, "每週自動產生部門與個人週報；同仁補充說明，主管定稿後匯出 Word 或 PDF。"),
        ("overtime", "/overtime", "加班規劃", False, "登記預計加班的時段與內容，由主管核准；可列印月表與匯出 Excel。"),
        ("work-calendar", "/work-calendar", "工作行事曆", False, "國定假日、補班日與請假日期；排程與每人可用時數依此計算。"),
        ("projects", "/projects", "專案與分類", False, "專案清單、專案負責人、狀態（進行中、暫停、已結案）、交付清單、工作、時程與文件分類。"),
        ("archive", "/archive", "舊系統封存", False, "研發課舊專案管理系統已結案的專案、工作、問題、變更單與週報，只能查詢。"),
    ]),
    ("g-sales", "業務", [
        ("orders", "/orders", "訂單與交期", False, "設計部登錄藍單，業務核對；設計、採購、組裝、檢驗到出貨的進度與可能延誤的原因都在同一頁。"),
        ("sales-requests", "/sales-requests", "需求單", False, "業務交代設計部的事：開單、主管派工、組員完成、業務確認，每一步都會通知。"),
        ("inquiries", "/inquiries", "客戶詢價", False,
         "登記客戶的客製需求，系統自動對照各機種規格表、凸輪案例與設計經驗，工程師評估回覆並產生技術評估書；接單可直接轉專案與成本估算。"),
    ]),
    ("g-design", "設計開發", [
        ("knowledge", "/knowledge", "設計知識搜尋", False,
         "一次搜尋設計經驗、8D 對策、設計規範、凸輪案例與文件內容，用自然語言描述問題就能找到過去的做法。"),
        ("requirements", "/requirements", "需求追溯", False, "把客戶規格書拆成一條條需求，追蹤每條需求對應到哪些圖面、計算書與驗證結果。"),
        ("standards", "/standards", "設計規範", False, "公司內部設計規範與參考型錄，設計前先查，審核時可引用條文。"),
        ("lessons", "/lessons", "設計經驗", False, "記錄過去踩過的坑與改善方法，送審與設計審查時會依關鍵字提醒相關經驗。"),
        ("mech-calc", "/mech-calc", "機構計算", False,
         "齒輪、滾齒凸輪、筒型凸輪、軸承、螺栓、油封與油環溝等機構計算；結果可以存成計算書並附在文件上。"),
        ("cam-cases", "/cam-cases", "凸輪案例庫", False, "累積滾齒凸輪（滾子凸輪）的設計案例與實測結果，新案可以找相似設計、參考檢核項目。"),
        ("calcs", "/calcs", "計算書", False, "所有存檔的計算書，可以依專案、文件查詢，重新計算或匯出 PDF。"),
        ("tolerance-stacks", "/tolerance-stacks", "公差分析", False, "建立尺寸鏈，用極值法與統計法（RSS）分析組裝間隙與累積公差。"),
        ("fmeas", "/fmeas", "DFMEA", False, "設計失效模式與效應分析，評嚴重度、發生度、偵測度，追蹤改善措施。"),
        ("dfm", "/dfm", "DFM／DFA", False, "可製造性與組裝性檢查清單，送審前自評，找出加工與組裝上的問題。"),
        ("estimates", "/estimates", "成本估算", False, "依 BOM、材料與工作中心費率估算零件與機台成本，供報價參考。"),
        ("ai", "/ai", "AI 助理", False, "用規範、型錄與設計知識回答問題並附出處；可追問、框選圖面、做成簡報（管理員開啟 AI 後顯示）。"),
    ]),
    ("g-docs", "圖面與文件", [
        ("numbers", "/numbers", "圖號申請", False, "依編碼規則申請圖號，避免重號；申請後可直接建立文件。"),
        ("documents", "/documents", "文件庫", False, "所有 3D、2D 圖面與文件，可以搜尋、預覽、下載、簽出簽入、看版次與關聯。"),
        ("mine", "/documents?mine=1", "我簽出的文件", False, "目前由你簽出、還沒簽入的文件，下班前記得檢查一次。"),
        ("drawing-standards", "/drawing-standards", "圖面標註規範", False, "圖面標註、圖框、公差與符號的公司規範，自檢與審核時對照。"),
        ("forms", "/forms", "表單範本", False, "常用表單與範本（檢驗表、規格表等）的最新版，下載後填寫。"),
        ("translations", "/translations", "多語對照與翻譯", False, "中英（與簡體）專業詞庫與圖面註記翻譯，外銷文件用。"),
        ("periodic-review", "/periodic-review", "定期複審", False, "已發行文件到了複審日期會列在這裡，確認仍然有效或啟動變更。"),
    ]),
    ("g-release", "審核與發行", [
        ("self-checks", "/self-checks", "自檢", False, "送審前依檢查清單自我檢查，結果會附在審核單上。"),
        ("reviews", "/reviews", "審核單", False, "送審、會簽、核准與發行；待你審核的項目也在這裡。"),
        ("design-reviews", "/design-reviews", "設計審查", False, "設計審查（DR）會議的議題、決議與待辦追蹤。"),
        ("gates", "/gates", "設計階段閘門", False, "專案各設計階段的過關條件與核准紀錄。"),
        ("transmittals", "/transmittals", "發圖單", False, "把已發行的圖面發給廠商或客戶，可以產生專屬下載連結並追蹤回覆。"),
        ("paper-copies", "/paper-copies", "紙本圖", False, "紙本圖的發放、借閱與回收；圖面改版時提醒回收舊版。"),
        ("submittals", "/submittals", "廠商送審", False, "廠商送來的圖面或文件的審查與回覆。"),
        ("delegations", "/delegations", "代理人設定", False, "請假時設定代理人，期間的審核會轉給代理人。"),
    ]),
    ("g-change", "變更管理", [
        ("changes", "/changes", "變更管理 ECR／ECN", False, "提出設計變更需求（ECR）、核准後發出變更通知（ECN），追蹤影響範圍與生效。"),
        ("eol", "/eol", "停產管理", False, "零件或外購件停產時的影響分析與替代料追蹤。"),
    ]),
    ("g-quality", "品質管理", [
        ("prototypes", "/prototypes", "試作問題", False, "樣機試作時發現的問題、原因與對策，追蹤到結案。"),
        ("inspections", "/inspections", "首件檢驗", False, "首件與進料檢驗單，依圖面尺寸建立檢驗項目並記錄量測值。"),
        ("control-plans", "/control-plans", "管制計畫", False, "製程管制計畫與特殊特性（CC／SC）的管制方法。"),
        ("gauges", "/gauges", "量具與治具", False, "量具、治具與檢具的清單與校正到期提醒。"),
        ("spc", "/spc", "量測統計 SPC", False, "量測資料的管制圖與製程能力（Cp、Cpk）分析。"),
        ("precision-tests", "/precision-tests", "出貨精度檢驗", False, "依機種範本量測分度、幾何、背隙剛性與運轉測試，產生多語檢驗報告。"),
        ("index-comp", "/index-comp", "分度補償", False, "由 ISO 230-2 實測產生螺距與背隙補償，輸出四種控制器格式並寫入機台參數後再驗。"),
        ("quality", "/quality", "品質異常與 8D", False, "品質異常與客訴的 8D 改善流程，對策可以回饋成設計經驗。"),
    ]),
    ("g-shop", "生產與現場", [
        ("assembly", "/assembly", "作業指導書／組裝紀錄", False, "組立作業指導書（SOP）與每台機台的組裝、出廠檢驗紀錄。"),
        ("preload", "/preload", "凸輪預壓調整", False, "滾齒凸輪預壓依回合記錄偏心套角度與各位置背隙、啟動扭矩，系統建議下一回合的調整量。"),
        ("clamp", "/clamp", "夾緊與剎車測試", False, "依機種的夾緊器規格逐組測保持扭矩、角度偏移、動作時間與洩漏，接受後放進出貨文件包。"),
        ("lube", "/lube", "潤滑與油品", False, "油品主檔、機種潤滑點、出貨加注與換油紀錄；換油依時間與運轉時數擇先到提醒，回廠檢查油況。"),
        ("shop", "/shop", "現場平板看圖", False, "給現場平板用的簡化畫面，掃圖面 QR 碼就能看最新版。"),
        ("param-templates", "/param-templates", "控制器參數範本", False, "FANUC、Siemens、Heidenhain、三菱等控制器的參數範本與補償項目。"),
        ("machines", "/machines", "出貨機台", False, "每台出貨機台的序號、配置、參數備份與履歷。"),
        ("ship-packages", "/ship-packages", "出貨文件包", False, "依機台產生隨機文件（說明書、檢驗報告、圖面），可以指定語言。"),
    ]),
    ("g-service", "售後服務", [
        ("service", "/service", "服務工單", False, "保固、維修與精度校正工單，記錄處理過程與更換零件。"),
        ("field-reports", "/field-reports", "現場回報", False, "服務人員在客戶現場回報的問題，可以轉成品質異常或設計經驗。"),
        ("spare-quotes", "/spare-quotes", "備品報價", False, "依機台序號查備品料號並產生報價單。"),
    ]),
    ("g-parts", "料件與供應商", [
        ("items", "/items", "料號主檔", False, "自製件與外購件的料號、BOM 與送 ERP 狀態。"),
        ("item-families", "/item-families", "零件族", False, "外形相同、尺寸不同的系列零件，用參數表管理。"),
        ("reuse", "/reuse", "共用件", False, "建議優先使用的共用件與優選件，減少新設計與庫存種類。"),
        ("part-search", "/part-search", "相似件搜尋", False, "依形狀或尺寸找相似的既有零件，避免重複設計。"),
        ("std-parts", "/std-parts", "標準件規格化", False, "把重複出現的零件整理成標準件規格。"),
        ("parts", "/parts", "外購件庫", False, "軸承、馬達、油封等外購件的型錄與規格，可以直接引用到 BOM。"),
        ("part-classes", "/part-classes", "外購件分類", True, "外購件的分類與屬性欄位設定（管理員）。"),
        ("materials", "/materials", "材料與處理", False, "材料、熱處理與表面處理的規格，圖面與計算引用同一份資料。"),
        ("vendors", "/vendors", "供應商", False, "供應商資料、評鑑與往來紀錄。"),
    ]),
    ("g-reports", "報表與管理", [
        ("reports", "/reports", "報表", False, "文件、審核、變更、品質等統計報表，可以匯出 Excel。"),
        ("timesheets", "/timesheets", "設計工時", False, "依專案登錄設計工時，統計每個專案的投入。"),
        ("work-centers", "/work-centers", "工作中心與匯率", False, "成本估算用的工作中心費率與外幣匯率。"),
        ("feedback", "/feedback", "意見回報", False, "系統使用上的問題或建議，回報給管理員處理。"),
    ]),
    ("g-system", "系統設定", [
        ("users", "/users", "使用者管理", True, "建立帳號、設定角色、停用離職人員（管理員）。"),
        ("groups", "/groups", "群組／職務", True, "群組與職務設定，審核流程與權限會用到（管理員）。"),
        ("workflows", "/workflows", "審核流程", True, "依文件類別設定審核關卡與會簽人員（管理員）。"),
        ("access-review", "/access-review", "帳號權限檢查", True, "定期檢查帳號與權限，處理離職交接（管理員）。"),
        ("audit", "/audit", "稽核紀錄", True, "誰在什麼時候做了什麼：下載、核准、刪除、設定變更都有紀錄（管理員）。"),
        ("api-keys", "/api-keys", "API 金鑰", True, "給 CAD 外掛或其他系統串接用的金鑰（管理員）。"),
        ("cad-worker", "/cad-worker", "CAD Worker", True, "Windows CAD 轉檔主機的狀態、工作佇列與失敗重試（管理員）。"),
        ("system", "/system", "系統狀態", True, "資料庫、儲存空間、備份、背景工作、AD、AI 等健康檢查（管理員）。"),
        ("go-live", "/go-live", "上線驗收", True, "上線前的驗收項目與紀錄（管理員）。"),
        ("rollout", "/rollout", "全面上線", True, "舊圖匯入計畫、NAS 唯讀與主管簽核（管理員）。"),
        ("maintenance", "/maintenance", "例行維護", True, "每週、每月、每季、每年要做的維護項目與紀錄（管理員）。"),
        ("system-update", "/system-update", "系統更新", True, "上傳更新包或從 GitHub 取得新版本，一鍵完成備份、更新與失敗自動還原（管理員）。"),
        ("imports", "/imports", "舊圖匯入", True, "把 NAS 舊圖批次匯入 PDM 的精靈（管理員）。"),
        ("legacy-import", "/legacy-import", "舊系統匯入", True, "把研發課專案管理系統的資料搬進 PDM，先試匯再正式切換（管理員）。"),
        ("ai-settings", "/ai-settings", "AI 設定", True, "決定哪些資料可以送到外部 AI，並設定供應者、模型、本機模型與使用量上限（管理員）。"),
        ("line-settings", "/line-settings", "LINE 通知設定", True, "LINE 官方帳號的連線檢查、每月用量、發送時間與已綁定的人（管理員）。"),
        ("watermark", "/watermark", "浮水印與核准章", True, "下載與列印時的浮水印、核准章樣式（管理員）。"),
    ]),
]


def items():
    for gkey, glabel, its in GROUPS:
        for key, href, label, admin, desc in its:
            yield {"group": glabel, "group_key": gkey, "key": key, "href": href, "label": label, "admin": admin, "desc": desc}

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PDM_", env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://pdm:pdm@localhost:5432/pdm"

    # development 或 production；production 會在啟動時拒絕弱密碼與預設金鑰
    env: str = "development"

    # JWT
    secret_key: str = "change-me-in-production"
    access_token_minutes: int = 60 * 12
    # 下載用的登入 Cookie 是否只走 HTTPS：auto 依請求（含反向代理的 X-Forwarded-Proto）判斷
    cookie_secure: str = "auto"
    # 登入失敗限制：同一帳號或 IP 在 login_window_minutes 內失敗 login_max_failures 次就暫停
    login_max_failures: int = 10
    login_window_minutes: int = 15
    # 信任哪些反向代理送來的 X-Forwarded-For（逗號分隔 CIDR）；compose 內網與本機
    trusted_proxies: str = "127.0.0.1/32,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"

    # 初始管理員（第一次啟動、資料庫沒有任何使用者時建立）
    admin_username: str = "admin"
    admin_password: str = "admin123"

    # 檔案儲存：local（主機磁碟，部署預設）或 s3（外部 S3 相容儲存）
    storage_backend: str = "s3"
    local_storage_dir: str = "./data/files"
    s3_endpoint_url: str = "http://localhost:9000"
    s3_access_key: str = "pdm"
    s3_secret_key: str = "pdm-secret"
    s3_bucket: str = "pdm-files"
    s3_region: str = "us-east-1"

    # 背景工作：celery（Redis）或 inline（上傳後在同一個處理程序產生縮圖，開發與測試用）
    task_mode: str = "celery"
    redis_url: str = "redis://localhost:6379/0"

    max_upload_mb: int = 2048
    # P67 舊圖匯入精靈：NAS 圖面資料夾唯讀掛載的位置（compose 為 /import）；空白＝只能用瀏覽器上傳
    import_root: str = ""

    # 文件編號規則（沿用公司現有編碼）：填正規表示式時，手動輸入的編號必須符合；留空則不檢查。
    # 例：^[A-Z]{2}-\d{4}-\d{3}$
    doc_number_pattern: str = ""
    # 外購件料號規則，用法同上
    part_number_pattern: str = ""

    # 版次規則：numeric（00、01、02…）或 alpha（A、B、C…，跳過容易和數字混淆的 I/O/Q/S/X/Z）
    revision_scheme: str = "numeric"
    # 第一次發行的版次；數字制的位數也由這裡決定（"00" → 兩位數）
    revision_start: str = "00"
    # 版次綁定在編號末碼的文件類型：RSH320AB00 + 03 = RSH320AB0003
    revision_in_number_types: str = "drawing_2d,model_3d"

    # 發行流程（P3）
    allow_direct_release: bool = True  # 管理員可以略過審核直接發行（匯入舊圖用）
    allow_self_approval: bool = False  # 送審人可以簽自己的審核單
    # 判斷代理期間「今天」用的時區
    timezone: str = "Asia/Taipei"
    # 浮水印中文字型（P13）；留空時依序找常見的文泉驛、Noto CJK 字型
    watermark_font: str = ""
    require_ecn_for_revise: bool = False  # 已發行文件必須透過 ECN 才能開新版次

    # Email 通知：沒填 smtp_host 就只在系統內通知
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_starttls: bool = True
    app_base_url: str = "http://localhost:3000"  # 信件裡的連結
    qr_base_url: str = ""  # 圖面 QR 碼的網址開頭（P25）；空白時用 app_base_url。工廠或客戶現場經對外網址或 VPN 連線時另外指定
    portal_base_url: str = ""  # 廠商入口連結的網址開頭（P29）；空白時用 app_base_url。廠商在公司外面時設成對外網址

    # 同仁可以在登入頁申請帳號（管理員核准後開通）；啟用 AD 登入時自動關閉
    allow_signup: bool = True
    # P111 試用機：每頁顯示「試用系統」，並允許 app.tools.trial 產生與清空資料。正式機不要設定
    trial: bool = False
    trial_password: str = ""  # 試用帳號共用的密碼（install.sh --trial 隨機產生）

    # AD／LDAP 登入（P9）：同仁用公司網域帳號登入；本機帳號（初始管理員等）照常可用
    ldap_enabled: bool = False
    ldap_url: str = ""  # ldaps://dc01.company.local；多台 DC 用逗號分隔，依序嘗試
    ldap_start_tls: bool = False  # 用 ldap:// 時改走 StartTLS 加密
    ldap_ca_file: str = ""  # 驗證 DC 憑證用的公司根憑證（PEM）；空的用系統信任清單
    ldap_bind_dn: str = ""  # 唯讀服務帳號，例 CN=svc-pdm,OU=Service,DC=company,DC=local
    ldap_bind_password: str = ""
    ldap_base_dn: str = ""  # 例 DC=company,DC=local
    ldap_user_filter: str = "(&(objectClass=user)(sAMAccountName={username}))"
    # 角色群組（AD 群組的 DN）；三個都不在的人不能登入
    ldap_admin_group: str = ""
    ldap_engineer_group: str = ""
    ldap_viewer_group: str = ""
    ldap_nested_groups: bool = True  # 群組裡的群組也算
    slow_request_ms: int = 1000  # 超過幾毫秒的 API 請求記為慢請求（P73，0 = 全部記錄，只建議短時間除錯用）
    deliverable_remind_days: int = 3  # 交付項目到期前幾天提醒負責人（P16）
    deliverable_remind_hour: int = 8  # 每天幾點送交付提醒（需要背景 Worker 以 -B 啟動）
    ldap_sync_hour: int = 3  # 每天幾點同步人員與群組（需要背景 Worker）
    ldap_domain_hint: str = ""  # 登入頁顯示，例 COMPANY
    ldap_timeout: int = 5

    # BOM：從 STEP 零件名稱、Excel 料號欄擷取料號（第一個群組）。「RSH320AB0003 主殼」→ RSH320AB0003
    bom_number_regex: str = r"^([A-Za-z0-9][A-Za-z0-9._-]*)"

    # ERP webhook（選用）：組立件發行後 POST 通知，附 HMAC-SHA256 簽章
    webhook_url: str = ""
    webhook_secret: str = ""
    # 料號主檔（P19）：圖面或 3D 第一次發行時自動建立料號；料號事件另外推送到這個網址（空白則只供 ERP 拉取）
    item_auto_create: bool = True
    item_webhook_url: str = ""

    # AI（P5）：金鑰只放環境變數；供應者、模型等由管理員在「AI 設定」頁調整
    anthropic_api_key: str = ""
    openai_api_key: str = ""
    gemini_api_key: str = ""
    xai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    xai_base_url: str = "https://api.x.ai/v1"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    ollama_url: str = "http://localhost:11434"
    ai_timeout_seconds: int = 180
    # 只給自動化測試：提供不連網的假供應者「fake」
    ai_fake: bool = False
    # P110 LINE 通知與查詢：金鑰只放環境變數；開關、時間與選單在網頁「LINE 通知」設定
    line_channel_secret: str = ""  # Messaging API 的 Channel secret，用來驗證 LINE 送來的訊息
    line_access_token: str = ""  # Channel access token（長期），只有 PDM 持有
    line_relay_url: str = ""  # Cloudflare 中繼的網址，例 https://pdm-line-relay.example.workers.dev
    line_relay_token: str = ""  # PDM 連線到中繼用的金鑰（32 字元以上，和中繼的 RELAY_TOKEN 相同）
    line_api_base: str = "https://api.line.me"
    line_data_base: str = "https://api-data.line.me"
    # P89 線上更新：與 updater 容器共用的資料夾、GitHub Releases 來源（私有 repo 需唯讀 token）
    update_dir: str = "./data/update"
    update_github_repo: str = "zenithmini/cp-pdm"
    update_github_token: str = ""
    update_github_api: str = "https://api.github.com"
    update_max_mb: int = 3072

    @property
    def revision_in_number_set(self) -> set[str]:
        return {t.strip() for t in self.revision_in_number_types.split(",") if t.strip()}


@lru_cache
def get_settings() -> Settings:
    return Settings()


WEAK_ADMIN_PASSWORDS = {"admin", "admin123", "password", "12345678"}


def production_problems(s: Settings) -> list[str]:
    """正式環境（PDM_ENV=production）不允許的設定；回傳問題清單，空的代表可以啟動。"""
    if s.env.lower() != "production":
        return []
    problems = []
    if s.secret_key == "change-me-in-production" or len(s.secret_key) < 32:
        problems.append("PDM_SECRET_KEY 必須是 32 字元以上的隨機字串（openssl rand -base64 48）")
    if s.admin_password.lower() in WEAK_ADMIN_PASSWORDS or len(s.admin_password) < 10:
        problems.append("PDM_ADMIN_PASSWORD 太弱：至少 10 字元，不能用預設密碼")
    for name, value in s.model_dump().items():
        if isinstance(value, str) and "change-me" in value.lower() and name != "secret_key":
            problems.append(f"PDM_{name.upper()} 仍是範例值（含 change-me），請改成自己的設定")
    if s.storage_backend == "s3" and s.s3_secret_key in ("pdm-secret", "minioadmin"):
        problems.append("PDM_S3_SECRET_KEY 不能用預設值")
    if s.ldap_enabled:
        urls = [u.strip().lower() for u in s.ldap_url.split(",") if u.strip()]
        if not urls or not s.ldap_base_dn:
            problems.append("啟用 AD 登入時必須設定 PDM_LDAP_URL 與 PDM_LDAP_BASE_DN")
        elif any(not u.startswith("ldaps://") for u in urls) and not s.ldap_start_tls:
            problems.append("AD 登入會傳送密碼，請用 ldaps:// 或設定 PDM_LDAP_START_TLS=true")
        if not (s.ldap_admin_group or s.ldap_engineer_group or s.ldap_viewer_group):
            problems.append("啟用 AD 登入時至少要設定一個角色群組（PDM_LDAP_ADMIN_GROUP／ENGINEER_GROUP／VIEWER_GROUP）")
    return problems

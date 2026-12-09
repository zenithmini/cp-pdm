from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PDM_", env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://pdm:pdm@localhost:5432/pdm"

    # JWT
    secret_key: str = "change-me-in-production"
    access_token_minutes: int = 60 * 12

    # 初始管理員（第一次啟動、資料庫沒有任何使用者時建立）
    admin_username: str = "admin"
    admin_password: str = "admin123"

    # 檔案儲存：s3（MinIO）或 local
    storage_backend: str = "s3"
    local_storage_dir: str = "./data/files"
    s3_endpoint_url: str = "http://localhost:9000"
    s3_access_key: str = "pdm"
    s3_secret_key: str = "pdm-secret"
    s3_bucket: str = "pdm-files"
    s3_region: str = "us-east-1"

    # 背景工作：celery（Redis）或 inline（上傳後在同一個程序產生縮圖，開發與測試用）
    task_mode: str = "celery"
    redis_url: str = "redis://localhost:6379/0"

    max_upload_mb: int = 2048

    # 文件編號規則（沿用公司現有編碼）：填正規表示式時，手動輸入的編號必須符合；留空則不檢查。
    # 例：^[A-Z]{2}-\d{4}-\d{3}$
    doc_number_pattern: str = ""
    # 外購件料號規則，用法同上
    part_number_pattern: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()

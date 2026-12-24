"""系統狀態：給管理員確認上線後各項服務是否正常，以及備份回報。"""

import hashlib
import hmac
import logging
import shutil
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Document, FileObject, Role, SystemSetting, User, utcnow
from app.services import audit

log = logging.getLogger("pdm.system")

BACKUP_KEY = "backup_status"
BACKUP_MAX_AGE_HOURS = 26
DISK_WARN_RATIO = 0.10


def _item(key: str, label: str, status: str, message: str, hint: str = "", **extra) -> dict:
    return {"key": key, "label": label, "status": status, "message": message, "hint": hint, **extra}


def _parse_time(value) -> datetime | None:
    if not value:
        return None
    try:
        t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------- 各項檢查


def check_database(db: Session) -> dict:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    from app.main import ALEMBIC_INI

    dialect = db.bind.dialect.name
    try:
        version = db.scalar(text("select version()" if dialect == "postgresql" else "select sqlite_version()"))
        current = db.scalar(text("select version_num from alembic_version"))
    except Exception as e:  # noqa: BLE001
        return _item("database", "資料庫", "error", f"無法查詢：{e}", "確認 PostgreSQL 容器是否正常運作")
    head = ScriptDirectory.from_config(Config(str(ALEMBIC_INI))).get_current_head()
    users = db.scalar(select(func.count()).select_from(User))
    docs = db.scalar(select(func.count()).select_from(Document))
    files = db.scalar(select(func.count()).select_from(FileObject))
    total = db.scalar(select(func.coalesce(func.sum(FileObject.size), 0)))
    message = f"{dialect} {str(version).split(' on ')[0][:60]}；使用者 {users}、文件 {docs}、檔案 {files}（{total / 1024**3:.2f} GB）"
    if current != head:
        return _item("database", "資料庫", "error", message + f"；資料表版本 {current}，程式需要 {head}", "重新啟動後端會自動更新資料表")
    return _item("database", "資料庫", "ok", message)


def check_storage() -> dict:
    from app.storage import get_storage

    s = get_settings()
    label = "S3 檔案儲存" if s.storage_backend == "s3" else "檔案儲存（主機磁碟）"
    hint = "確認 S3 服務與 PDM_S3_* 設定" if s.storage_backend == "s3" else (
        f"確認 {s.local_storage_dir} 已掛載（.env 的 PDM_FILES_DIR；沒設定時是 docker volume pdmfiles）且可寫入"
    )
    probe = f"_healthcheck/{utcnow().isoformat()}".encode()
    try:
        st = get_storage()
        st.put_bytes("_healthcheck/probe", probe, "text/plain")
        if st.read_bytes("_healthcheck/probe") != probe:
            raise RuntimeError("讀回的內容不一致")
    except Exception as e:  # noqa: BLE001
        return _item("storage", label, "error", f"讀寫測試失敗：{e}", hint)
    return _item("storage", label, "ok", "讀寫測試正常")


def check_disk() -> dict | None:
    s = get_settings()
    if s.storage_backend != "local":
        return None
    try:
        usage = shutil.disk_usage(s.local_storage_dir)
    except OSError as e:
        return _item("disk", "磁碟空間", "error", str(e))
    free = usage.free / usage.total
    message = f"剩餘 {usage.free / 1024**3:.1f} GB（{free:.0%}）"
    return _item("disk", "磁碟空間", "warn" if free < DISK_WARN_RATIO else "ok", message, "清理或擴充磁碟" if free < DISK_WARN_RATIO else "")


def check_queue() -> dict:
    s = get_settings()
    if s.task_mode == "inline":
        return _item("queue", "背景工作", "ok", "同步模式（縮圖、索引在上傳時直接處理）")
    try:
        from app.tasks import celery_app

        replies = celery_app.control.ping(timeout=2.0) or []
    except Exception as e:  # noqa: BLE001
        return _item("queue", "背景工作", "error", f"連不到 Redis：{e}", "確認 redis 容器正常運作")
    if not replies:
        return _item("queue", "背景工作", "error", "沒有背景 Worker 回應，縮圖、索引、Email 不會處理", "docker compose ps 確認 worker 容器在執行")
    return _item("queue", "背景工作", "ok", f"{len(replies)} 個背景 Worker 連線中")


def check_email() -> dict:
    s = get_settings()
    if not s.smtp_host:
        return _item("email", "Email 通知", "warn", "未設定 SMTP，只有系統內通知", "在 .env 設定 PDM_SMTP_HOST 等參數")
    return _item("email", "Email 通知", "ok", f"SMTP {s.smtp_host}:{s.smtp_port}，寄件者 {s.smtp_from or s.smtp_user}", "按「寄測試信」確認收得到")


def check_backup(db: Session, now: datetime | None = None) -> dict:
    now = now or utcnow()
    row = db.get(SystemSetting, BACKUP_KEY)
    st = (row.value if row else None) or {}
    last_ok = _parse_time(st.get("last_success_at"))
    if not st:
        return _item("backup", "備份", "warn", "還沒有收到任何備份紀錄", "確認 backup 容器在執行，或手動執行一次備份", detail={})
    detail = {k: st.get(k) for k in ("last_run_at", "last_success_at", "ok", "db_size", "files", "file_bytes", "error", "target")}
    if not st.get("ok"):
        return _item("backup", "備份", "error", f"最近一次備份失敗：{st.get('error') or '未知原因'}", "查看 backup 容器記錄（docker compose logs backup）", detail=detail)
    if not last_ok or now - last_ok > timedelta(hours=BACKUP_MAX_AGE_HOURS):
        return _item("backup", "備份", "error", f"超過 {BACKUP_MAX_AGE_HOURS} 小時沒有成功備份", "確認 backup 容器與 NAS 掛載", detail=detail)
    size = (st.get("db_size") or 0) / 1024**2
    return _item("backup", "備份", "ok", f"最近成功：{last_ok.astimezone().strftime('%Y-%m-%d %H:%M')}，資料庫 {size:.1f} MB、檔案 {st.get('files', 0)} 個", detail=detail)


def check_cad(db: Session) -> dict:
    from app.services import cad

    st = cad.status(db)
    now = utcnow()
    online = [w for w in st["workers"] if (t := _parse_time(w.get("last_seen"))) and now - t < timedelta(minutes=5)]
    waiting = st["counts"]["pending"]
    if not st["workers"]:
        if waiting:
            return _item("cad", "CAD Worker", "warn", f"{waiting} 件 CAD 原檔等待轉檔，但沒有 Worker", "依 cad-worker/install.md 安裝 Windows Worker")
        return _item("cad", "CAD Worker", "ok", "未使用")
    if not online:
        return _item("cad", "CAD Worker", "error", "所有 Worker 超過 5 分鐘沒有回應", "確認 Windows 主機與排程工作")
    failed = st["counts"]["failed"]
    return _item(
        "cad", "CAD Worker", "warn" if failed else "ok", f"{len(online)} 台連線中，等待 {waiting} 件，失敗 {failed} 件", "到「CAD Worker」頁重試失敗工作" if failed else ""
    )


def check_ai(db: Session) -> dict:
    from app.services.ai import settings as ai_settings

    feats = ai_settings.public_status(ai_settings.get(db))["features"]
    modes = {f["mode"] for f in feats.values()}
    if modes == {"off"}:
        return _item("ai", "AI 輔助", "ok", "未啟用")
    labels = sorted({f["label"] for f in feats.values() if f["mode"] != "off"})
    return _item("ai", "AI 輔助", "ok", "使用中：" + "、".join(labels))


def check_ocr(db: Session) -> dict:
    """掃描文字辨識（P12）：引擎、Tesseract 是否安裝、各內容狀態的版本數。"""
    from app.services import content
    from app.services.ai import settings as ai_settings

    cfg = ai_settings.get(db)["ocr"]
    counts = content.status_counts(db)
    detail = {"engine": cfg["engine"], "counts": counts}
    summary = f"已處理 {sum(n for k, n in counts.items() if k != 'pending')} 份，未處理 {counts.get('pending', 0)}、失敗 {counts.get('failed', 0)}"
    if cfg["engine"] == "off":
        return _item("ocr", "掃描文字辨識", "ok", "未啟用；" + summary, detail=detail)
    if cfg["engine"] == "ai":
        return _item("ocr", "掃描文字辨識", "warn" if counts.get("failed") else "ok", "使用 AI 供應者；" + summary, detail=detail)
    info = content.tesseract_info()
    detail["tesseract"] = info
    if not info["installed"]:
        return _item("ocr", "掃描文字辨識", "error", "伺服器沒有安裝 Tesseract", "使用官方 Docker 映像，或安裝 tesseract-ocr 與 tesseract-ocr-chi-tra", detail=detail)
    missing = [lang for lang in cfg["languages"].split("+") if lang not in info["languages"]]
    if missing:
        return _item("ocr", "掃描文字辨識", "error", f"Tesseract 缺少語言：{'、'.join(missing)}", "安裝對應的 tesseract-ocr 語言套件", detail=detail)
    if counts.get("failed"):
        return _item("ocr", "掃描文字辨識", "warn", f"{info['version']}；{summary}", "到「AI 設定」按「補做未處理的文件」重試", detail=detail)
    return _item("ocr", "掃描文字辨識", "ok", f"{info['version']}；{summary}", detail=detail)


def check_watermark(db: Session) -> dict:
    from app.services import watermark

    cfg = watermark.get(db)
    if not cfg["enabled"]:
        return _item("watermark", "浮水印", "warn", "已關閉：下載與預覽的 PDF 沒有浮水印", "到「浮水印設定」開啟")
    font = watermark.font_path()
    scope = "、".join(n for k, n in (("preview", "預覽"), ("download", "下載"), ("pack", "打包")) if cfg["apply"][k]) or "無"
    if not font:
        return _item("watermark", "浮水印", "warn", f"套用於{scope}；找不到中文字型，改用內建字型", "使用官方 Docker 映像，或設定 PDM_WATERMARK_FONT")
    if not cfg["company"]:
        return _item("watermark", "浮水印", "warn", f"套用於{scope}；尚未填公司名稱", "到「浮水印設定」填寫公司名稱")
    return _item("watermark", "浮水印", "ok", f"套用於{scope}；字型 {font.rsplit('/', 1)[-1]}")


def check_ldap(db: Session, now: datetime | None = None) -> dict:
    from app.services import ldap_auth

    if not ldap_auth.enabled():
        return _item("ldap", "AD 登入", "ok", "未啟用（只用 PDM 本機帳號）")
    try:
        ldap_auth.service_connection().unbind()
    except ldap_auth.LdapUnavailable as e:
        return _item("ldap", "AD 登入", "error", f"{e}", "確認 AD 主機、憑證與服務帳號；AD 故障時本機帳號仍可登入")
    st = ldap_auth.sync_status(db)
    now = now or utcnow()
    last_ok = _parse_time(st.get("last_success_at"))
    detail = {k: st.get(k) for k in ("last_run_at", "last_success_at", "ok", "created", "updated", "disabled", "error", "errors")}
    if st and not st.get("ok"):
        return _item("ldap", "AD 登入", "warn", f"服務帳號正常，但最近一次同步失敗：{st.get('error')}", "按「立即同步」重試", detail=detail)
    if not last_ok or now - last_ok > timedelta(hours=ldap_auth.SYNC_MAX_AGE_HOURS):
        return _item("ldap", "AD 登入", "warn", "服務帳號正常，但超過一天沒有同步人員", "按「立即同步」；每日同步需要背景 Worker（-B）", detail=detail)
    return _item("ldap", "AD 登入", "ok", f"服務帳號正常；最近同步 {last_ok.astimezone().strftime('%Y-%m-%d %H:%M')}", detail=detail)


def check_security() -> dict:
    s = get_settings()
    if s.env.lower() != "production":
        return _item("security", "執行模式", "warn", "開發模式（不檢查弱密碼與預設金鑰）", "正式環境設定 PDM_ENV=production")
    return _item("security", "執行模式", "ok", "正式環境（已檢查密碼與金鑰）")


def check_performance(db: Session) -> dict:
    from app.services import perf

    n = perf.count_since(db)
    ms = perf.threshold_ms()
    detail = {"last_24h": n, "threshold_ms": ms}
    if n > perf.WARN_PER_DAY:
        return _item("performance", "回應速度", "warn", f"最近 24 小時有 {n} 個請求超過 {ms} 毫秒",
                     "到「系統狀態」的「慢請求」看是哪些功能，必要時參考效能測試報告調整", detail=detail)
    return _item("performance", "回應速度", "ok", f"最近 24 小時超過 {ms} 毫秒的請求：{n} 個", detail=detail)


def check_update(db: Session) -> dict:
    from app.services import system_update

    return system_update.check(db)


def status(db: Session) -> dict:
    items = [
        check_database(db),
        check_storage(),
        check_disk(),
        check_queue(),
        check_email(),
        check_backup(db),
        check_cad(db),
        check_ai(db),
        check_ocr(db),
        check_watermark(db),
        check_ldap(db),
        check_security(),
        check_performance(db),
        check_update(db),
    ]
    items = [i for i in items if i]
    worst = "error" if any(i["status"] == "error" for i in items) else "warn" if any(i["status"] == "warn" for i in items) else "ok"
    return {"status": worst, "checked_at": utcnow(), "items": items}


# ---------------------------------------------------------------- 備份回報


def backup_token() -> str:
    """backup 容器回報用的金鑰：由 PDM_SECRET_KEY 推導，兩邊各自計算，不必另外設定。"""
    return hashlib.sha256(("pdm-backup:" + get_settings().secret_key).encode()).hexdigest()


def verify_backup_token(token: str) -> bool:
    return bool(token) and hmac.compare_digest(token, backup_token())


def record_backup(db: Session, report: dict) -> dict:
    from app.services.notify import notify

    row = db.get(SystemSetting, BACKUP_KEY) or SystemSetting(key=BACKUP_KEY, value={})
    prev = dict(row.value or {})
    now = utcnow().isoformat()
    ok = bool(report.get("ok"))
    value = {
        **prev,
        "last_run_at": now,
        "ok": ok,
        "error": "" if ok else str(report.get("error") or "未知原因")[:2000],
        "db_size": int(report.get("db_size") or 0),
        "files": int(report.get("files") or 0),
        "file_bytes": int(report.get("file_bytes") or 0),
        "target": str(report.get("target") or "")[:255],
        "dump": str(report.get("dump") or "")[:255],
    }
    if ok:
        value["last_success_at"] = now
    row.value = value
    db.add(row)
    audit.log(db, None, "backup", "system", None, ok=ok, error=value["error"], db_size=value["db_size"], files=value["files"])
    if not ok:
        admins = db.scalars(select(User).where(User.role == Role.admin, User.is_active.is_(True))).all()
        notify(db, admins, "PDM 備份失敗", f"每日備份失敗：{value['error']}\n請查看 backup 容器記錄（docker compose logs backup）。", "/system")
    return value

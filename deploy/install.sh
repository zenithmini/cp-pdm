#!/usr/bin/env bash
# PDM 第一次安裝（P89）：在主機的 deploy 資料夾執行。詳細步驟見 docs/安裝步驟說明書.md。
#   ./install.sh                                        互動式安裝
#   ./install.sh --site pdm.company.local --backup-dir /mnt/pdm-backup --yes   不詢問
#   ./install.sh --data-dir /data/pdm                   圖檔與資料庫放在指定資料夾（不填用 Docker 預設位置）
#   ./install.sh --env-only                             只產生 .env，不啟動
#   ./install.sh --trial --site pdm-test.company.local  試用機（P111）：不詢問，裝好後建立試用帳號與資料，之後用 ./trial.sh
# 會做：檢查 docker → 由 .env.example 產生 .env（隨機密碼與金鑰）→ 建立備份標記檔 → 建置並啟動 → 等待就緒。
# 已經有 .env 時不會覆蓋，直接用現有設定啟動。
set -euo pipefail
cd "$(dirname "$0")"
REPO="$(cd .. && pwd)"

SITE=""
BACKUP=""
DATA=""
YES=0
ENV_ONLY=0
TRIAL=0
while (( $# )); do
  case "$1" in
    --site) SITE="$2"; shift 2 ;;
    --backup-dir) BACKUP="$2"; shift 2 ;;
    --data-dir) DATA="$2"; shift 2 ;;
    --yes|-y) YES=1; shift ;;
    --env-only) ENV_ONLY=1; shift ;;
    --trial) TRIAL=1; YES=1; shift ;;
    *) echo "不認得的參數：$1" >&2; exit 2 ;;
  esac
done

say() { echo "==> $*"; }
die() { echo "錯誤：$*" >&2; exit 1; }
ask() {  # 提示 預設值
  local ans
  if (( YES )); then echo "$2"; return; fi
  read -r -p "$1 [$2]：" ans
  echo "${ans:-$2}"
}
finish_trial() {  # 網址：建立試用資料、備份一次、自動檢查，最後顯示帳號
  if ! getent hosts "$1" >/dev/null 2>&1; then
    echo "127.0.0.1 $1" >> /etc/hosts && say "公司 DNS 還沒有 $1，已加到這台主機的 /etc/hosts，讓自動檢查連得到"
  fi
  if ! docker compose exec -T backend python -m app.tools.trial accounts >/dev/null 2>&1; then
    say "建立試用帳號與資料"
    docker compose exec -T backend python -m app.tools.trial seed || die "建立試用資料失敗，請把上面的訊息傳給開發人員；可以用 ./trial.sh reset 重來"
  fi
  say "備份一次"
  docker compose run --rm -T backup backup.sh || echo "注意：備份沒有成功，原因見上方" >&2
  say "自動檢查"
  ./verify.sh </dev/null || echo "注意：有項目沒有通過，請把上面的結果傳給開發人員" >&2
  ./trial.sh accounts
  echo
  echo "下一步：登入後看說明中心的「試用指南」。更新用 ./trial.sh update，重來用 ./trial.sh reset"
}
rand() { python3 -c "import secrets;print(secrets.token_urlsafe($1))"; }
setenv() {  # 鍵 值
  local k="$1" v="$2"
  if grep -qE "^#? *${k}=" .env; then
    python3 - "$k" "$v" <<'PY'
import re, sys
k, v = sys.argv[1], sys.argv[2]
s = open(".env", encoding="utf-8").read()
s = re.sub(rf"^#? *{re.escape(k)}=.*$", lambda m: f"{k}={v}", s, count=1, flags=re.M)
open(".env", "w", encoding="utf-8").write(s)
PY
  else
    echo "${k}=${v}" >> .env
  fi
}

if (( TRIAL )); then
  # 已經裝好的正式機不能變成試用機：試用機的資料可以一個指令清空
  if [[ -f .env ]] && ! grep -qE '^PDM_TRIAL=true' .env; then
    die "這台主機已經安裝過，而且不是試用機。試用請用另一台主機或虛擬機"
  fi
  SITE="${SITE:-pdm-test.company.local}"
  BACKUP="${BACKUP:-/srv/pdm-backup-test}"
  [[ -f .env || -n "$DATA" ]] || DATA=/data/pdm
  mkdir -p "$BACKUP" || die "無法建立測試用的備份資料夾 $BACKUP，請用 sudo 執行"
fi

say "檢查 docker"
command -v docker >/dev/null || die "找不到 docker，請先依安裝步驟說明書安裝 Docker Engine"
docker compose version >/dev/null 2>&1 || die "找不到 docker compose 外掛（docker-compose-plugin）"
docker info >/dev/null 2>&1 || die "無法連到 docker（請用 root 或 docker 群組的帳號執行）"
command -v python3 >/dev/null || die "找不到 python3"

if [[ -f .env ]]; then
  say "已有 .env，沿用現有設定（不覆蓋）"
  [[ -z "$DATA" ]] || die "已有 .env，不能用 --data-dir 改資料位置；請依安裝步驟說明書「資料位置」搬移"
  grep -qE '^PDM_REPO_DIR=' .env || setenv PDM_REPO_DIR "$REPO"
else
  say "產生 .env"
  default_site="$(hostname -f 2>/dev/null || hostname)"
  [[ -n "$SITE" ]] || SITE="$(ask '同仁開啟 PDM 的網址主機名稱或 IP' "$default_site")"
  [[ -n "$BACKUP" ]] || BACKUP="$(ask '主機上已掛載 NAS 的備份資料夾' /mnt/pdm-backup)"
  if [[ -z "$DATA" ]] && (( ! YES )); then
    read -r -p "圖檔與資料庫放在哪個資料夾，例如 /data/pdm [留空＝Docker 預設位置]：" DATA
  fi
  DATA="${DATA%/}"
  if [[ -n "$DATA" ]]; then
    [[ "$DATA" =~ ^/[A-Za-z0-9._/-]+$ ]] || die "資料夾要填完整路徑，只能用英數字與 . _ -，例如 /data/pdm：$DATA"
    mkdir -p "$DATA/files" "$DATA/db" || die "無法建立資料夾 $DATA"
  fi
  cp .env.example .env
  chmod 600 .env
  admin_pw="$(rand 12)"
  setenv POSTGRES_PASSWORD "$(rand 24)"
  setenv PDM_SECRET_KEY "$(rand 48)"
  setenv PDM_ADMIN_PASSWORD "$admin_pw"
  setenv PDM_SITE_ADDRESS "$SITE"
  setenv PDM_BACKUP_DIR "$BACKUP"
  setenv PDM_REPO_DIR "$REPO"
  if [[ -n "$DATA" ]]; then
    setenv PDM_FILES_DIR "$DATA/files"
    setenv PDM_DB_DIR "$DATA/db"
    say "圖檔放在 $DATA/files，資料庫放在 $DATA/db"
  fi
  if (( TRIAL )); then
    setenv PDM_TRIAL true
    setenv PDM_TRIAL_PASSWORD "Pdm-$(python3 -c "import secrets;print(''.join(secrets.choice('abcdefghjkmnpqrstuvwxyz23456789') for _ in range(8)))")"
  fi
  echo "$admin_pw" > .admin-initial-password
  chmod 600 .admin-initial-password
  say ".env 已建立；初始管理員密碼存在 deploy/.admin-initial-password（第一次登入改密碼後請刪除）"
fi

backup_dir="$(grep -E '^PDM_BACKUP_DIR=' .env | tail -1 | cut -d= -f2-)"
if [[ -d "$backup_dir" ]]; then
  if [[ ! -f "$backup_dir/.pdm-backup-target" ]]; then
    touch "$backup_dir/.pdm-backup-target" && say "已建立備份標記檔 $backup_dir/.pdm-backup-target"
  fi
else
  echo "注意：備份資料夾 $backup_dir 不存在。請先掛載 NAS（見安裝步驟說明書「備份」），否則 backup 服務無法啟動。" >&2
  (( ENV_ONLY )) || die "請先建立或掛載備份資料夾後再執行"
fi

if (( ENV_ONLY )); then
  say "只產生 .env，結束。確認設定後執行 ./install.sh 啟動。"
  exit 0
fi

say "建置並啟動（第一次約 10～20 分鐘，需要能連到 Docker Hub、PyPI、npm）"
docker compose up -d --build

say "等待系統就緒"
for _ in $(seq 1 120); do
  if docker compose exec -T backend python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/api/health',timeout=5)" >/dev/null 2>&1; then
    site="$(grep -E '^PDM_SITE_ADDRESS=' .env | tail -1 | cut -d= -f2-)"
    user="$(grep -E '^PDM_ADMIN_USERNAME=' .env | tail -1 | cut -d= -f2-)"
    echo
    say "安裝完成：https://${site}"
    if (( TRIAL )); then finish_trial "$site"; exit 0; fi
    echo "    管理員帳號：${user:-admin}（初始密碼見 deploy/.admin-initial-password 或 .env 的 PDM_ADMIN_PASSWORD）"
    echo "    下一步：./verify.sh 自動檢查，再依「上線檢查清單.md」逐項確認"
    exit 0
  fi
  sleep 5
done
die "等待逾時，請執行 docker compose ps 與 docker compose logs backend 查看原因"

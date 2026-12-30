#!/usr/bin/env bash
# PDM 試用機（P111）：只能在用 ./install.sh --trial 安裝的測試機執行（.env 有 PDM_TRIAL=true）。
#   sudo ./trial.sh accounts         網址、試用帳號與測試電腦（Windows、Mac）的設定指令
#   sudo ./trial.sh update           先備份，再更新到同一分支的最新版；資料保留
#   sudo ./trial.sh reset            清空後重新建立試用資料；管理員密碼不變
#   sudo ./trial.sh reset --empty    清空成沒有試用資料的系統（舊系統試匯用）
set -euo pipefail
cd "$(dirname "$0")"
REPO="$(cd .. && pwd)"

say() { echo "==> $*"; }
die() { echo "錯誤：$*" >&2; exit 1; }
val() { grep -E "^$1=" .env | tail -1 | cut -d= -f2-; }
version() { echo "$(python3 updater/pdm_package.py version "$REPO")（$(git -C "$REPO" rev-parse --short HEAD)）"; }

wait_ready() {
  say "等待系統就緒"
  for _ in $(seq 1 "${PDM_TRIAL_WAIT:-120}"); do
    if docker compose exec -T backend python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/api/health',timeout=5)" >/dev/null 2>&1; then
      return 0
    fi
    sleep 5
  done
  die "等待逾時，請執行 docker compose logs backend 查看原因"
}

accounts() {
  local site ip list from
  site="$(val PDM_SITE_ADDRESS)"
  ip="$(hostname -I 2>/dev/null | awk '{print $1}')"
  echo
  echo "網址：https://${site}"
  echo
  if list="$(docker compose exec -T backend python -m app.tools.trial accounts 2>&1)"; then
    echo "試用帳號"
    echo "$list"
  else
    echo "$list"
  fi
  echo
  echo "管理員：$(val PDM_ADMIN_USERNAME)，初始密碼用 sudo cat $PWD/.admin-initial-password 查看"
  if docker compose cp caddy:/data/caddy/pki/authorities/local/root.crt pdm-root.crt >/dev/null 2>&1; then
    chmod 644 pdm-root.crt
    echo
    from="${SUDO_USER:-$(id -un)}@${ip:-主機IP}:$PWD/pdm-root.crt"
    echo "要用來測試的電腦，每台做一次，一行一行貼上"
    echo "（第一行會要求輸入這台主機的密碼，IP 不對時請改成這台主機的 IP）"
    echo
    echo "Windows：用系統管理員身分開啟 PowerShell"
    echo "scp $from \$env:TEMP\\pdm-root.crt"
    echo "Import-Certificate -FilePath \$env:TEMP\\pdm-root.crt -CertStoreLocation Cert:\\LocalMachine\\Root"
    echo "Add-Content \$env:windir\\System32\\drivers\\etc\\hosts \"\`r\`n${ip:-主機IP} ${site}\""
    echo
    echo "Mac：開啟「終端機」（sudo 會再要求輸入這台 Mac 的登入密碼）"
    echo "scp $from /tmp/pdm-root.crt"
    echo "sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain /tmp/pdm-root.crt"
    echo "echo '${ip:-主機IP} ${site}' | sudo tee -a /etc/hosts"
  fi
}

update() {
  local branch before
  command -v git >/dev/null || die "找不到 git"
  branch="$(git -C "$REPO" rev-parse --abbrev-ref HEAD 2>/dev/null)" || die "$REPO 不是用 git clone 取得的，無法更新"
  [[ "$branch" != HEAD ]] || die "目前不在任何分支上，無法更新"
  if [[ -n "$(git -C "$REPO" status --porcelain --untracked-files=no)" ]]; then
    git -C "$REPO" status --short --untracked-files=no >&2
    die "這台主機改過上面的程式檔，先還原才能更新"
  fi
  say "檢查 $branch 的新版本"
  git -C "$REPO" fetch --quiet origin "$branch" || die "連不到 GitHub。儲存庫改成私人之後要用唯讀權杖，見安裝步驟說明書 1.6"
  if [[ "$(git -C "$REPO" rev-parse HEAD)" == "$(git -C "$REPO" rev-parse FETCH_HEAD)" ]]; then
    say "已經是最新版（$(version)），沒有變更"
    return 0
  fi
  before="$(version)"
  say "更新前先備份"
  docker compose run --rm -T backup backup.sh || die "備份失敗，沒有更新"
  git -C "$REPO" merge --quiet --ff-only FETCH_HEAD || die "無法直接更新，請把這個畫面傳給開發人員"
  say "建置並重新啟動（約 5～10 分鐘，期間會短暫連不上）"
  docker compose up -d --build || die "建置失敗，請把上面的訊息傳給開發人員"
  wait_ready
  say "更新完成：$before → $(version)"
  git -C "$REPO" log --oneline -5
}

reset() {
  local empty=() yes=0 answer
  while (( $# )); do
    case "$1" in
      --empty) empty=(--empty) ;;
      --yes) yes=1 ;;
      *) die "不認得的參數：$1" ;;
    esac
    shift
  done
  echo "即將清空這台試用機的全部資料與檔案，管理員 $(val PDM_ADMIN_USERNAME) 的密碼不變。"
  if (( ! yes )); then
    read -r -p "確定請輸入「清空」（打不出中文時輸入 YES）：" answer
    [[ "$answer" == 清空 || "$answer" == YES ]] || { echo "已取消"; exit 1; }
  fi
  docker compose stop caddy frontend line backend worker
  docker compose up -d postgres redis
  if ! docker compose run --rm -T backend python -m app.tools.trial reset "${empty[@]}"; then
    docker compose up -d
    die "沒有完成，請把上面的訊息傳給開發人員；可以再執行一次 ./trial.sh reset"
  fi
  docker compose up -d
  wait_ready
  say "備份一次"  # 備份紀錄也清空了，沒有這一步「系統狀態」會顯示異常
  docker compose run --rm -T backup backup.sh || echo "注意：備份沒有成功，原因見上方" >&2
  say "完成，請重新整理瀏覽器並重新登入"
}

main() {
  [[ -f .env ]] || die "找不到 .env，請先執行 ./install.sh --trial"
  [[ "$(val PDM_TRIAL)" == true ]] || die "這台不是試用機（.env 沒有 PDM_TRIAL=true），拒絕執行"
  exec 9>.trial.lock
  flock -n 9 || die "另一個 trial.sh 正在執行，請等它完成"
  local cmd="${1:-}"
  (( $# )) && shift
  case "$cmd" in
    accounts) accounts ;;
    update) update ;;
    reset) reset "$@" ;;
    *) echo "用法：./trial.sh accounts｜update｜reset [--empty]" >&2; exit 2 ;;
  esac
}

# 更新時這個檔案本身會被換掉，所以全部放在函式裡，執行完就結束
main "$@"
exit 0

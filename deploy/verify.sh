#!/usr/bin/env bash
# PDM 部署後自動檢查（在 deploy 資料夾執行）。結果顯示在畫面，並寫入系統的「上線驗收」頁。
#   ./verify.sh                          基本檢查
#   ./verify.sh --email                  另外寄測試信給管理員（需先在「我的帳號」填 Email）
#   ./verify.sh --ldap-user wang         用同仁帳號測試 AD
#   ./verify.sh --doc-number XX000000    編碼規則不允許自動編號時，指定測試文件圖號
#   ./verify.sh --user admin --password ...   管理員密碼改過時（不給會在畫面詢問）
# 退出碼：0 全部通過；1 有不通過；2 無法檢查。
set -uo pipefail
cd "$(dirname "$0")" || exit 2

[[ -f .env ]] || { echo "找不到 .env，請先依上線檢查清單建立" >&2; exit 2; }
val() { grep -E "^$1=" .env | tail -1 | cut -d= -f2- | sed -e 's/^"//' -e 's/"$//'; }

SITE="$(val PDM_SITE_ADDRESS)"; SITE="${SITE:-localhost}"
HTTPS_PORT="$(val PDM_HTTPS_PORT)"; HTTPS_PORT="${HTTPS_PORT:-443}"
HTTP_PORT="$(val PDM_HTTP_PORT)"; HTTP_PORT="${HTTP_PORT:-80}"
TLS="$(val PDM_TLS)"; TLS="${TLS:-internal}"
CADDYFILE="$(val PDM_CADDYFILE)"; CADDYFILE="${CADDYFILE:-Caddyfile}"
BACKUP_DIR="$(val PDM_BACKUP_DIR)"
BASE="https://${SITE}$([[ "$HTTPS_PORT" == 443 ]] || echo ":${HTTPS_PORT}")"
HTTP_BASE="http://${SITE}$([[ "$HTTP_PORT" == 80 ]] || echo ":${HTTP_PORT}")"

rows=()
add() {  # code status label note
  local note="${4//\\/\\\\}"; note="${note//\"/\\\"}"
  rows+=("{\"code\":\"$1\",\"status\":\"$2\",\"label\":\"$3\",\"note\":\"${note}\"}")
}

# ---------------------------------------------------------------- 容器
expected=(caddy postgres redis backend worker line frontend backup)
bad=()
for svc in "${expected[@]}"; do
  line="$(docker compose ps --format '{{.Service}} {{.State}} {{.Health}}' "$svc" 2>/dev/null | head -1)"
  state="$(awk '{print $2}' <<< "$line")"; health="$(awk '{print $3}' <<< "$line")"
  if [[ "$state" != "running" || ( -n "$health" && "$health" != "healthy" ) ]]; then
    bad+=("${svc}:${state:-沒有啟動}${health:+/$health}")
  fi
done
if (( ${#bad[@]} )); then
  add auto.services fail "所有容器都在執行" "異常：${bad[*]}；用 docker compose logs 服務名稱 看原因"
else
  add auto.services pass "所有容器都在執行" "${expected[*]} 都在執行"
fi

# ---------------------------------------------------------------- HTTPS 與轉址
if [[ "$CADDYFILE" == "Caddyfile.http" ]]; then
  add auto.https fail "HTTPS 憑證與轉址" "目前是純 HTTP 試用模式（PDM_CADDYFILE=Caddyfile.http），正式上線請改回 Caddyfile"
else
  https_note=""; https_ok=false
  # 內部網址一律直接連線，不經過公司對外的 proxy
  if curl -fsS --noproxy '*' --max-time 15 -o /dev/null "${BASE}/api/health" 2>/tmp/pdm-verify-curl; then
    https_ok=true; https_note="憑證受主機信任"
  elif [[ "$TLS" == "internal" ]]; then
    root="$(mktemp)"
    if docker compose cp caddy:/data/caddy/pki/authorities/local/root.crt "$root" > /dev/null 2>&1 \
       && curl -fsS --noproxy '*' --max-time 15 --cacert "$root" -o /dev/null "${BASE}/api/health" 2>/tmp/pdm-verify-curl; then
      https_ok=true; https_note="內部憑證（以 Caddy 根憑證驗證）；同仁電腦要匯入根憑證 pdm-root.crt"
    fi
    rm -f "$root"
  fi
  redirect="$(curl -s --noproxy '*' --max-time 10 -o /dev/null -w '%{http_code} %{redirect_url}' "${HTTP_BASE}/login" 2>/dev/null)"
  if $https_ok && [[ "$redirect" =~ ^30[178]\ https:// ]]; then
    add auto.https pass "HTTPS 憑證與轉址" "${https_note}；HTTP 轉到 HTTPS"
  elif $https_ok; then
    add auto.https fail "HTTPS 憑證與轉址" "${https_note}；但 ${HTTP_BASE} 沒有轉到 HTTPS（${redirect:-連不到}）"
  else
    add auto.https fail "HTTPS 憑證與轉址" "連不到 ${BASE} 或憑證無效：$(tr '\n' ' ' < /tmp/pdm-verify-curl | cut -c1-160)；確認 DNS、防火牆與 PDM_TLS"
  fi
  rm -f /tmp/pdm-verify-curl
fi

# ---------------------------------------------------------------- 對外開放的 port
if command -v ss > /dev/null; then
  open="$(ss -ltnH 2>/dev/null | awk '{print $4}' | grep -E '^(0\.0\.0\.0|\*|\[::\]):(5432|6379|9000)$' | sort -u | tr '\n' ' ')"
else
  # 沒有 ss 時讀 /proc/net/tcp：狀態 0A＝LISTEN，位址全 0＝所有介面（1538=5432、18EB=6379、2328=9000）
  open="$(cat /proc/net/tcp /proc/net/tcp6 2>/dev/null | awk '$4=="0A"{print $2}' \
    | grep -iE '^0+:(1538|18EB|2328)$' | sed -e 's/.*:1538/*:5432/I' -e 's/.*:18EB/*:6379/I' -e 's/.*:2328/*:9000/I' | sort -u | tr '\n' ' ')"
fi
if [[ -n "$open" ]]; then
  add auto.ports fail "資料庫與 Redis 沒有對外開放" "有對外監聽：${open}；不要在 compose 公開這些 port"
else
  add auto.ports pass "資料庫與 Redis 沒有對外開放" "5432、6379、9000 沒有對外監聽"
fi

# ---------------------------------------------------------------- .env
perm="$(stat -c %a .env 2>/dev/null)"
if grep -qE '^[A-Z_]+=.*change-me' .env; then
  add auto.env fail ".env 權限與密碼" "還有 change-me 範例值：$(grep -oE '^[A-Z_]+=.*change-me' .env | cut -d= -f1 | tr '\n' ' ')"
elif [[ "$perm" != "600" ]]; then
  add auto.env fail ".env 權限與密碼" "權限是 ${perm}，請執行 chmod 600 .env"
else
  add auto.env pass ".env 權限與密碼" "權限 600，沒有範例密碼"
fi

# ---------------------------------------------------------------- NAS 備份位置
if [[ -z "$BACKUP_DIR" ]]; then
  add auto.backup_target fail "NAS 備份位置" ".env 沒有設定 PDM_BACKUP_DIR"
elif [[ ! -f "${BACKUP_DIR}/.pdm-backup-target" ]]; then
  add auto.backup_target fail "NAS 備份位置" "${BACKUP_DIR} 沒有 .pdm-backup-target 標記檔：NAS 可能沒有掛載"
elif command -v mountpoint > /dev/null && ! mountpoint -q "$BACKUP_DIR"; then
  add auto.backup_target pass "NAS 備份位置" "${BACKUP_DIR} 有標記檔，但不是獨立的掛載點；確認它確實在 NAS 上"
else
  add auto.backup_target pass "NAS 備份位置" "${BACKUP_DIR} 已掛載且有標記檔"
fi

# ---------------------------------------------------------------- 應用程式層（在後端容器內執行）
host_json="[$(IFS=,; echo "${rows[*]}")]"
tty_flag=()
[[ -t 0 && -t 1 ]] || tty_flag=(-T)
docker compose exec "${tty_flag[@]}" backend python -m app.tools.go_live_check --host "$SITE" --host-results "$host_json" "$@"
code=$?
if (( code == 2 )); then
  echo
  echo "應用程式層無法檢查。主機層結果："
  printf '%s\n' "${rows[@]}"
fi
exit "$code"

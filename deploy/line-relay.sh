#!/usr/bin/env bash
# 建立或更新 LINE 中繼（P110）：把 line-relay/ 部署到公司的 Cloudflare 帳號，並把網址與連線金鑰寫進 .env。
#
#   ./line-relay.sh            第一次建立，或更新中繼程式
#   ./line-relay.sh --rotate   換一把新的連線金鑰（懷疑外流時）
#   ./line-relay.sh --status   只檢查中繼目前有沒有連線
#   ./line-relay.sh --name pdm-line-relay-test   測試機用另一個名稱，才不會蓋掉正式機的中繼
#
# 需要：docker、.env 已填 PDM_LINE_CHANNEL_SECRET，以及 Cloudflare 的 API 權杖（範本「Edit Cloudflare Workers」）。
# 權杖只在這次執行使用，不會存檔；也可以先放在環境變數 CLOUDFLARE_API_TOKEN。
# 帳號底下有多個 Cloudflare 帳戶時，另外設定環境變數 CLOUDFLARE_ACCOUNT_ID。
set -euo pipefail
cd "$(dirname "$0")"

say() { echo "==> $*"; }
die() { echo "錯誤：$*" >&2; exit 1; }
getenv() { { grep -E "^$1=" .env || true; } | tail -1 | cut -d= -f2-; }
setenv() {  # 鍵 值
  python3 - "$1" "$2" <<'PY'
import re, sys
k, v = sys.argv[1], sys.argv[2]
s = open(".env", encoding="utf-8").read()
new, n = re.subn(rf"^#? *{re.escape(k)}=.*$", lambda m: f"{k}={v}", s, count=1, flags=re.M)
open(".env", "w", encoding="utf-8").write(new if n else s.rstrip("\n") + f"\n{k}={v}\n")
PY
}
status() {
  local url token
  url="$(getenv PDM_LINE_RELAY_URL)"; token="$(getenv PDM_LINE_RELAY_TOKEN)"
  [[ -n "$url" && -n "$token" ]] || die "還沒建立中繼"
  # 權杖用標準輸入傳，不會出現在程序清單
  curl -fsS --max-time 15 -K - "$url/status" <<< "header = \"Authorization: Bearer $token\""
}

[[ -f .env ]] || die "找不到 .env，請先執行 ./install.sh"
ROTATE=0
name="$(getenv PDM_LINE_RELAY_NAME)"
name="${name:-pdm-line-relay}"
while (( $# )); do
  case "$1" in
    --rotate) ROTATE=1; shift ;;
    --name) name="${2:-}"; shift 2 || die "--name 後面要有名稱" ;;
    --status) status; echo; exit 0 ;;
    *) echo "不認得的參數：$1" >&2; exit 2 ;;
  esac
done
[[ "$name" =~ ^[a-z0-9][a-z0-9-]{2,50}$ ]] || die "中繼名稱只能用小寫英文、數字與 -：$name"

command -v docker >/dev/null || die "找不到 docker"
secret="$(getenv PDM_LINE_CHANNEL_SECRET)"
[[ "$secret" =~ ^[0-9a-f]{32}$ ]] || die "請先在 .env 填 PDM_LINE_CHANNEL_SECRET（LINE Developers → Basic settings → Channel secret，32 個英數字）"
[[ -n "$(getenv PDM_LINE_ACCESS_TOKEN)" ]] || die "請先在 .env 填 PDM_LINE_ACCESS_TOKEN（LINE Developers → Messaging API → Channel access token）"

token="$(getenv PDM_LINE_RELAY_TOKEN)"
if (( ROTATE )) || (( ${#token} < 32 )); then
  token="$(python3 -c 'import secrets;print(secrets.token_hex(32))')"
fi
if [[ -z "${CLOUDFLARE_API_TOKEN:-}" ]]; then
  read -r -s -p "Cloudflare API 權杖（輸入時不會顯示）：" CLOUDFLARE_API_TOKEN
  echo
fi
[[ -n "$CLOUDFLARE_API_TOKEN" ]] || die "沒有輸入 Cloudflare API 權杖"
export CLOUDFLARE_API_TOKEN CLOUDFLARE_ACCOUNT_ID="${CLOUDFLARE_ACCOUNT_ID:-}" RELAY_NAME="$name"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
umask 077
printf '{"LINE_CHANNEL_SECRET":"%s","RELAY_TOKEN":"%s"}\n' "$secret" "$token" > "$TMP/secrets.json"

say "部署中繼到 Cloudflare（第一次約 2 分鐘，要能連到 npm 與 Cloudflare）"
args=(run --rm -e CLOUDFLARE_API_TOKEN -e RELAY_NAME -e WRANGLER_SEND_METRICS=false -e CI=1)
[[ -n "$CLOUDFLARE_ACCOUNT_ID" ]] && args+=(-e CLOUDFLARE_ACCOUNT_ID)
args+=(-v "$(cd .. && pwd)/line-relay:/src:ro" -v "$TMP:/secrets:ro" node:22-slim sh -c)
# 在容器裡的暫存資料夾安裝，不在主機留下 node_modules
if ! docker "${args[@]}" 'mkdir /work && cd /src && cp -r package.json package-lock.json wrangler.jsonc src /work/ && cd /work \
    && npm ci --no-audit --no-fund --loglevel=error && npx wrangler deploy --name "$RELAY_NAME" --secrets-file /secrets/secrets.json' 2>&1 | tee "$TMP/log"; then
  die "部署失敗，原因見上方訊息。第一次使用請先到 Cloudflare 的 Workers & Pages 頁面開啟 workers.dev 子網域"
fi
url="$(grep -oE 'https://[A-Za-z0-9.-]+\.workers\.dev' "$TMP/log" | tail -1)"
[[ -n "$url" ]] || die "部署完成，但找不到中繼網址。請到 Cloudflare 查看 $name 的網址，填入 .env 的 PDM_LINE_RELAY_URL"

setenv PDM_LINE_RELAY_NAME "$name"
setenv PDM_LINE_RELAY_URL "$url"
setenv PDM_LINE_RELAY_TOKEN "$token"
say "中繼網址 $url，已寫入 .env"

say "套用設定"
docker compose up -d backend worker line
for _ in $(seq 1 30); do
  if [[ "$(status 2>/dev/null || true)" == *'"connected":true'* ]]; then
    say "完成：PDM 已連上中繼。接著到 PDM「系統設定 → LINE 通知設定」按「連線檢查」"
    exit 0
  fi
  sleep 3
done
die "中繼已建立，但 PDM 還沒連上。請執行 docker compose logs line 查看原因"

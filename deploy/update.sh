#!/usr/bin/env bash
# PDM 更新（P89）：驗證更新包 → 完整備份 → 保留還原點 → 套用新版並建置 → 切換 → 健康檢查；失敗自動還原。
# 通常由網頁「系統設定 → 系統更新」觸發（updater 容器執行）；也可以在主機 deploy 資料夾手動執行：
#   ./update.sh pdm-update-1.90.0.tar.gz            更新
#   ./update.sh --dry-run pdm-update-1.90.0.tar.gz  只驗證，不變更
# 退出碼：0 成功；1 失敗但系統未變更；2 失敗已還原；3 失敗且還原也失敗（請依安裝步驟說明書手動還原）
set -uo pipefail

DRY=0
if [[ "${1:-}" == "--dry-run" ]]; then DRY=1; shift; fi
PKG="${1:?用法：update.sh [--dry-run] 更新包.tar.gz}"
[[ "$PKG" = /* ]] || PKG="$(pwd)/$PKG"

REPO="${PDM_REPO_DIR:-$(cd "$(dirname "$0")/.." && pwd)}"
DEPLOY="$REPO/deploy"
DOCKER="${PDM_UPDATE_DOCKER:-docker}"
STATUS="${PDM_UPDATE_STATUS:-}"
HEALTH_TIMEOUT="${PDM_UPDATE_HEALTH_TIMEOUT:-600}"
HEALTH_INTERVAL="${PDM_UPDATE_HEALTH_INTERVAL:-5}"
KEEP_DAYS="${PDM_UPDATE_KEEP_DAYS:-30}"
STAMP="$(date +%Y%m%d-%H%M%S)"
UPD="$DEPLOY/updates"
WORK="$UPD/work-$STAMP"
COMPOSE=("$DOCKER" compose --project-directory "$DEPLOY" -f "$DEPLOY/docker-compose.yml")
[[ -f "$DEPLOY/.env" ]] && COMPOSE+=(--env-file "$DEPLOY/.env")
[[ -n "${COMPOSE_PROJECT_NAME:-}" ]] && COMPOSE+=(-p "$COMPOSE_PROJECT_NAME")

# 更新過程中 repo 內的工具會被新版覆蓋，先複製一份
TOOLDIR="$(mktemp -d)"
cp "$DEPLOY/updater/pdm_package.py" "$TOOLDIR/pdm_package.py"
TOOL=(python3 "$TOOLDIR/pdm_package.py")

log() { echo "[$(date '+%F %T')] $*"; }
step() {  # 名稱 狀態 訊息
  log "【$1】$2 ${3:-}"
  [[ -n "$STATUS" ]] && "${TOOL[@]}" step "$STATUS" "$1" "$2" "${3:-}" || true
}

CUR=""
NEW=""
NEWVER=""
DUMP=""
SNAP=""
APPLIED=0
SWITCHED=0

finish() {  # 狀態 訊息 退出碼
  step _final "$1" "$2"
  rm -rf "$TOOLDIR" "$WORK"
  log "結束：$1 $2"
  exit "$3"
}

services() { "${COMPOSE[@]}" config --services | grep -vx updater; }

health() {  # 期望版號
  local want="$1" waited=0 got=""
  while (( waited < HEALTH_TIMEOUT )); do
    got="$("${COMPOSE[@]}" exec -T backend python -c "import json,urllib.request;print(json.load(urllib.request.urlopen('http://127.0.0.1:8000/api/health',timeout=5))['version'])" 2>/dev/null | tr -d '\r' | tail -1)"
    if [[ "$got" == "$want" ]] && "${COMPOSE[@]}" exec -T frontend wget -q -O /dev/null http://127.0.0.1:3000/login >/dev/null 2>&1; then
      return 0
    fi
    sleep "$HEALTH_INTERVAL"
    waited=$(( waited + HEALTH_INTERVAL ))
  done
  log "健康檢查逾時：後端版號「${got:-無回應}」，期望 $want"
  return 1
}

rollback() {  # 失敗原因
  local reason="$1"
  step rollback running "$reason；開始還原"
  local ok=1
  # 新版才有的服務（line）先停掉，舊版設定檔裡沒有它（P110）
  if (( SWITCHED )); then "${COMPOSE[@]}" rm -sf line || true; fi
  if (( APPLIED )); then
    if [[ -f "$WORK/created.txt" ]]; then
      while IFS= read -r f; do rm -f -- "$REPO/$f"; done < "$WORK/created.txt"
    fi
    tar -xzf "$SNAP" -C "$REPO" || ok=0
  fi
  if (( SWITCHED )); then
    "${COMPOSE[@]}" build backend worker frontend backup || ok=0
    if [[ -n "$DUMP" ]]; then
      "${COMPOSE[@]}" stop caddy frontend backend worker || true
      "${COMPOSE[@]}" up -d postgres || ok=0
      "${COMPOSE[@]}" run --rm -e CONFIRM=YES backup restore-inner.sh "$DUMP" || ok=0
    fi
    mapfile -t svc < <(services)
    "${COMPOSE[@]}" up -d --no-build "${svc[@]}" || ok=0
    health "$CUR" || ok=0
  fi
  if (( ok )); then
    step rollback ok "已還原到 $CUR"
    finish rolled_back "$reason（已自動還原到 $CUR）" 2
  fi
  step rollback failed "還原未完成，請依安裝步驟說明書「手動還原」處理（還原點 $SNAP、資料庫備份 ${DUMP:-無}）"
  finish failed "$reason；自動還原也失敗，請手動還原" 3
}

mkdir -p "$UPD"

# 1. 驗證
step verify running "$(basename "$PKG")"
CUR="$("${TOOL[@]}" version "$REPO")" || finish failed "讀不到目前版本" 1
if ! info="$("${TOOL[@]}" verify "$PKG" --current "$CUR" 2>&1)"; then
  step verify failed "$info"
  finish failed "更新包驗證失敗：$info" 1
fi
NEWVER="$(python3 -c 'import json,sys;print(json.loads(sys.argv[1])["version"])' "$info")"
need=$(( $(stat -c %s "$PKG") * 3 / 1024 + 2 * 1024 * 1024 ))
avail="$(df -Pk "$UPD" | awk 'NR==2{print $4}')"
if (( avail < need )); then
  step verify failed "磁碟空間不足：需要約 $(( need / 1024 )) MB，剩 $(( avail / 1024 )) MB"
  finish failed "磁碟空間不足" 1
fi
step verify ok "$CUR → $NEWVER"
if (( DRY )); then
  log "模擬模式：驗證通過，不做任何變更"
  rm -rf "$TOOLDIR"
  exit 0
fi

# 2. 備份（失敗就停止，系統不變）
step backup running "資料庫與檔案完整備份"
if ! "${COMPOSE[@]}" run --rm backup backup.sh; then
  step backup failed "備份失敗"
  finish failed "更新前備份失敗，未變更系統（請查看系統狀態頁的備份項目）" 1
fi
DUMP="$("${COMPOSE[@]}" run --rm backup sh -c 'ls -1t /backup/db/pdm-*.dump | head -1' | tr -d '\r' | tail -1)"
DUMP="$(basename "${DUMP:-}")"
[[ "$DUMP" == pdm-*.dump ]] || { step backup failed "找不到剛完成的資料庫備份"; finish failed "找不到更新前的資料庫備份，未變更系統" 1; }
step backup ok "$DUMP"

# 3. 還原點
step snapshot running "保留目前版本 $CUR"
SNAP="$UPD/rollback-$CUR-$STAMP.tar.gz"
if ! tar -czf "$SNAP" -C "$REPO" --exclude=./.git --exclude=node_modules --exclude=.next --exclude=.venv --exclude=__pycache__ \
    --exclude=./deploy/updates --exclude=./deploy/backups --exclude=./deploy/import --exclude=./backend/data --exclude=./cad-worker/work .; then
  step snapshot failed "無法建立還原點"
  finish failed "無法建立還原點，未變更系統" 1
fi
step snapshot ok "$(basename "$SNAP")"

# 4. 套用與建置（舊版持續運作）
step build running "套用 $NEWVER 並建置"
mkdir -p "$WORK"
if ! NEW="$("${TOOL[@]}" extract "$PKG" "$WORK/pkg" --current "$CUR")"; then
  step build failed "解壓失敗"
  finish failed "更新包解壓失敗，未變更系統" 1
fi
(cd "$NEW" && find . -type f ! -path ./manifest.json ! -path ./images.tar | sed 's#^\./##') | while IFS= read -r f; do
  [[ -e "$REPO/$f" ]] || echo "$f"
done > "$WORK/created.txt"
APPLIED=1
if ! (cd "$NEW" && tar -cf - --exclude=./manifest.json --exclude=./images.tar .) | tar -xf - -C "$REPO"; then
  rollback "套用新版檔案失敗"
fi
if [[ -f "$NEW/images.tar" ]]; then
  "$DOCKER" load -i "$NEW/images.tar" || rollback "載入映像失敗"
else
  "${COMPOSE[@]}" build backend worker frontend backup || rollback "建置新版失敗（系統仍是舊版在運作）"
fi
step build ok "完成"

# 5. 切換（後端啟動時升級資料庫）
step switch running "重新啟動服務"
SWITCHED=1
mapfile -t svc < <(services)
"${COMPOSE[@]}" up -d --no-build "${svc[@]}" || rollback "重新啟動服務失敗"
step switch ok "已啟動"

# 6. 健康檢查
step health running "等待新版就緒（最多 $HEALTH_TIMEOUT 秒）"
health "$NEWVER" || rollback "新版健康檢查沒有通過"
step health ok "版本 $NEWVER 運作正常"

# 7. 清理
step cleanup running "清理暫存與舊還原點"
find "$UPD" -maxdepth 1 -name 'rollback-*.tar.gz' -mtime +"$KEEP_DAYS" -delete 2>/dev/null || true
step cleanup ok ""
if [[ "${PDM_UPDATE_SELF:-0}" == "1" ]]; then
  # 最後更新執行器自己（背景執行，這個容器會被換掉）
  nohup "${COMPOSE[@]}" up -d --no-deps --build updater > "$UPD/updater-self-$STAMP.log" 2>&1 &
fi
finish succeeded "已更新到 $NEWVER" 0

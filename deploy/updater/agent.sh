#!/usr/bin/env bash
# PDM 更新執行器（P89，updater 容器）：每 5 秒寫入心跳，並檢查後端寫入的更新要求（request.json）。
# 到了公告的開始時間就執行 deploy/update.sh；狀態寫到 status.json、記錄寫到 log.txt，網頁「系統更新」頁讀取顯示。
set -uo pipefail

DIR="${PDM_UPDATE_DIR:-/data/update}"
REPO="${PDM_REPO_DIR:-}"
INTERVAL="${PDM_UPDATE_POLL:-5}"
TOOL="$REPO/deploy/updater/pdm_package.py"
mkdir -p "$DIR/packages"

log() { echo "[$(date '+%F %T')] $*"; }
now() { date -u +%Y-%m-%dT%H:%M:%S+00:00; }

problem() {
  if [[ -z "$REPO" ]]; then
    echo "尚未在 .env 設定 PDM_REPO_DIR（主機上 PDM 程式所在的資料夾，例如 /opt/pdm）"
  elif [[ ! -f "$REPO/deploy/update.sh" || ! -f "$TOOL" ]]; then
    echo "在 $REPO 找不到 deploy/update.sh：PDM_REPO_DIR 要填主機上的完整路徑"
  elif ! docker info >/dev/null 2>&1; then
    echo "無法使用 docker（確認有掛載 /var/run/docker.sock）"
  fi
}

heartbeat() {
  local ver="" err
  err="$(problem)"
  [[ -z "$err" ]] && ver="$(python3 "$TOOL" version "$REPO" 2>/dev/null || echo "")"
  jq -n --arg hb "$(now)" --arg v "$ver" --arg e "$err" '{heartbeat: $hb, version: $v, error: $e}' > "$DIR/.agent.json" \
    && mv "$DIR/.agent.json" "$DIR/agent.json"
  [[ -z "$err" ]]
}

run_request() {
  local req="$DIR/request.json" id pkg start
  id="$(jq -r '.id' "$req")"
  pkg="$(jq -r '.package' "$req")"
  start="$(jq -r '.start_after // empty' "$req")"
  if [[ -n "$start" ]] && (( $(date -u +%s) < $(date -u -d "$start" +%s 2>/dev/null || echo 0) )); then
    return 0  # 公告時間還沒到
  fi
  case "$pkg" in packages/*) ;; *) log "更新要求的檔案路徑不正確：$pkg"; rm -f "$req"; return 0 ;; esac
  mv "$req" "$DIR/running.json"
  log "開始更新 #$id（$pkg）"
  printf '{"id": %s, "status": "running", "steps": [], "started_at": "%s", "heartbeat": "%s"}\n' "$id" "$(now)" "$(now)" > "$DIR/status.json"
  : > "$DIR/log.txt"
  # 先複製腳本再執行：更新過程中 repo 內的 update.sh 會被新版覆蓋
  cp "$REPO/deploy/update.sh" /tmp/update.sh
  PDM_UPDATE_STATUS="$DIR/status.json" PDM_UPDATE_SELF=1 PDM_REPO_DIR="$REPO" \
    bash /tmp/update.sh "$DIR/$pkg" >> "$DIR/log.txt" 2>&1
  local rc=$?
  log "更新 #$id 結束（退出碼 $rc）"
  if [[ "$(jq -r '.status' "$DIR/status.json" 2>/dev/null)" == "running" ]]; then
    python3 "$TOOL" step "$DIR/status.json" _final failed "更新程式異常結束（退出碼 $rc），請查看記錄" || true
  fi
  rm -f "$DIR/running.json"
}

log "PDM 更新執行器啟動：$REPO（共用資料夾 $DIR）"
while true; do
  if heartbeat && [[ -f "$DIR/request.json" ]]; then
    run_request
  fi
  sleep "$INTERVAL"
done

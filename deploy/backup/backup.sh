#!/usr/bin/env bash
# PDM 備份：資料庫完整備份（pg_dump）＋ 檔案增量複製（本機儲存用 cp，外部 S3 用 mc mirror），結果回報給 PDM 後端（系統狀態頁）。
# 手動執行：docker compose run --rm backup backup.sh
set -Eeuo pipefail

# shellcheck disable=SC1091
[[ -f /etc/backup.env ]] && source /etc/backup.env

BACKUP_ROOT="${BACKUP_ROOT:-/backup}"
KEEP_DAYS="${PDM_BACKUP_KEEP_DAYS:-30}"
KEEP_MIN=3                                   # 不論天數，至少保留最近 3 份資料庫備份
BUCKET="${PDM_S3_BUCKET:-pdm-files}"
MINIO_URL="${PDM_S3_ENDPOINT_URL:-http://minio:9000}"
BACKEND_URL="${PDM_BACKEND_URL:-http://backend:8000}"
REQUIRE_MARKER="${PDM_BACKUP_REQUIRE_MARKER:-true}"
MARKER=".pdm-backup-target"
MC="$(command -v mcli || command -v mc || true)"

step="準備"
dump_path=""
db_size=0
files=0
file_bytes=0

log() { echo "[$(date '+%F %T')] $*"; }

report() {
  local ok="$1" error="${2:-}"
  local token body
  token="$(printf 'pdm-backup:%s' "${PDM_SECRET_KEY:-}" | sha256sum | cut -d' ' -f1)"
  body="$(jq -n --argjson ok "$ok" --arg error "$error" --argjson db_size "$db_size" --argjson files "$files" \
    --argjson file_bytes "$file_bytes" --arg target "$BACKUP_ROOT" --arg dump "$(basename "${dump_path:-}")" \
    '{ok: $ok, error: $error, db_size: $db_size, files: $files, file_bytes: $file_bytes, target: $target, dump: $dump}')"
  if ! curl -fsS --max-time 30 -X POST "${BACKEND_URL}/api/system/backup-report" \
      -H "Content-Type: application/json" -H "X-Backup-Token: ${token}" -d "$body" > /dev/null; then
    log "警告：無法回報備份結果給 PDM 後端（${BACKEND_URL}）"
  fi
}

cleanup_partial() { [[ -n "${dump_path:-}" ]] && rm -f "${dump_path}.partial"; return 0; }

on_error() {
  local code=$? line=$1
  cleanup_partial
  log "備份失敗：${step}（第 ${line} 行，代碼 ${code}）"
  report false "${step}失敗（代碼 ${code}）"
  exit "$code"
}
trap 'on_error $LINENO' ERR

fail() {
  trap - ERR
  cleanup_partial
  log "備份失敗：$1"
  report false "$1"
  exit 1
}

# ---------------------------------------------------------------- 1. 檢查備份位置
step="檢查備份位置"
[[ -d "$BACKUP_ROOT" ]] || fail "備份資料夾 ${BACKUP_ROOT} 不存在"
if [[ "$REQUIRE_MARKER" == "true" && ! -f "${BACKUP_ROOT}/${MARKER}" ]]; then
  # NAS 沒掛上時，掛載點是本機的空資料夾；要求標記檔可以避免備份默默寫到本機磁碟
  fail "備份位置沒有 ${MARKER} 標記檔，NAS 可能沒有掛載（第一次設定請在 NAS 資料夾建立這個空檔案）"
fi
touch "${BACKUP_ROOT}/.write-test" && rm -f "${BACKUP_ROOT}/.write-test" || fail "備份資料夾 ${BACKUP_ROOT} 無法寫入"
mkdir -p "${BACKUP_ROOT}/db" "${BACKUP_ROOT}/files"

# ---------------------------------------------------------------- 2. 資料庫
step="資料庫備份"
stamp="$(date +%Y%m%d-%H%M%S)"
dump_path="${BACKUP_ROOT}/db/pdm-${stamp}.dump"
log "備份資料庫 → ${dump_path}"
pg_dump --format=custom --compress=6 --file="${dump_path}.partial"
step="資料庫備份檢查"
pg_restore --list "${dump_path}.partial" > /dev/null
mv "${dump_path}.partial" "$dump_path"
db_size="$(stat -c %s "$dump_path")"
log "資料庫備份完成：$((db_size / 1024)) KB"

# ---------------------------------------------------------------- 3. 檔案（增量）
step="檔案備份"
if [[ "${PDM_STORAGE_BACKEND:-local}" == "local" ]]; then
  src="${PDM_LOCAL_STORAGE_DIR:?}"
  log "複製本機檔案 ${src} → ${BACKUP_ROOT}/files"
  cp -a --update=none "${src}/." "${BACKUP_ROOT}/files/"
  expected="$(find "$src" -type f ! -path '*/_healthcheck/*' | wc -l)"
else
  [[ -n "$MC" ]] || fail "找不到 MinIO 用戶端（mc）"
  "$MC" alias set pdm "$MINIO_URL" "${PDM_S3_ACCESS_KEY:?}" "${PDM_S3_SECRET_KEY:?}" > /dev/null
  log "複製 MinIO ${BUCKET} → ${BACKUP_ROOT}/files（只複製新增的檔案）"
  # 不加 --remove：系統刪掉的檔案仍保留在備份
  "$MC" mirror --overwrite --quiet --exclude "_healthcheck/*" "pdm/${BUCKET}" "${BACKUP_ROOT}/files"
  expected="$("$MC" ls --recursive "pdm/${BUCKET}" | grep -vc ' _healthcheck/' || true)"
fi
step="檔案備份檢查"
files="$(find "${BACKUP_ROOT}/files" -type f ! -path '*/_healthcheck/*' | wc -l)"
file_bytes="$(du -sb "${BACKUP_ROOT}/files" | cut -f1)"
if (( files < expected )); then
  fail "檔案備份不完整：系統有 ${expected} 個檔案，備份只有 ${files} 個"
fi
log "檔案備份完成：${files} 個，$((file_bytes / 1024 / 1024)) MB"

# ---------------------------------------------------------------- 4. 清除過期的資料庫備份
step="清除過期備份"
mapfile -t dumps < <(ls -1t "${BACKUP_ROOT}"/db/pdm-*.dump 2>/dev/null)
if (( ${#dumps[@]} > KEEP_MIN )); then
  for old in "${dumps[@]:KEEP_MIN}"; do
    if [[ -n "$(find "$old" -mtime "+${KEEP_DAYS}")" ]]; then
      log "刪除過期備份 $(basename "$old")"
      rm -f "$old"
    fi
  done
fi
find "${BACKUP_ROOT}/db" -name '*.partial' -mtime +1 -delete

step="回報"
trap - ERR
report true
log "備份完成"

#!/usr/bin/env bash
# 在 backup 容器內還原：資料庫（pg_restore）＋ 檔案（本機儲存：複製回 pdmfiles volume；S3：mc mirror 回 bucket）。
# 由 deploy/restore.sh 呼叫（會先停掉後端）；直接執行要設 CONFIRM=YES。
#   restore-inner.sh latest                     還原最新的資料庫備份
#   restore-inner.sh pdm-20261209-023000.dump   還原指定的備份
set -Eeuo pipefail

# shellcheck disable=SC1091
[[ -f /etc/backup.env ]] && source /etc/backup.env

BACKUP_ROOT="${BACKUP_ROOT:-/backup}"
BUCKET="${PDM_S3_BUCKET:-pdm-files}"
MINIO_URL="${PDM_S3_ENDPOINT_URL:-http://minio:9000}"
MC="$(command -v mcli || command -v mc || true)"
target="${1:-latest}"

log() { echo "[$(date '+%F %T')] $*"; }

if [[ "${CONFIRM:-}" != "YES" ]]; then
  echo "還原會覆蓋目前的資料庫，請用 deploy/restore.sh 執行，或設定 CONFIRM=YES" >&2
  exit 2
fi

if [[ "$target" == "latest" ]]; then
  dump="$(ls -1t "${BACKUP_ROOT}"/db/pdm-*.dump 2>/dev/null | head -1 || true)"
  [[ -n "$dump" ]] || { echo "在 ${BACKUP_ROOT}/db 找不到任何備份" >&2; exit 1; }
elif [[ -f "$target" ]]; then
  dump="$target"
else
  dump="${BACKUP_ROOT}/db/$(basename "$target")"
fi
[[ -f "$dump" ]] || { echo "找不到備份檔 ${dump}" >&2; exit 1; }

log "檢查備份檔 $(basename "$dump")"
pg_restore --list "$dump" > /dev/null

log "還原資料庫（會先刪除現有的資料表）"
pg_restore --clean --if-exists --no-owner --no-privileges --single-transaction --dbname="${PGDATABASE:-pdm}" "$dump"

if [[ "${PDM_STORAGE_BACKEND:-local}" == "local" ]]; then
  log "還原檔案 → ${PDM_LOCAL_STORAGE_DIR:?}"
  mkdir -p "$PDM_LOCAL_STORAGE_DIR"
  cp -a --update=none "${BACKUP_ROOT}/files/." "${PDM_LOCAL_STORAGE_DIR}/"
else
  [[ -n "$MC" ]] || { echo "找不到 MinIO 用戶端（mc）" >&2; exit 1; }
  "$MC" alias set pdm "$MINIO_URL" "${PDM_S3_ACCESS_KEY:?}" "${PDM_S3_SECRET_KEY:?}" > /dev/null
  "$MC" mb --ignore-existing "pdm/${BUCKET}" > /dev/null
  log "還原檔案 → MinIO ${BUCKET}（只補回缺少的檔案）"
  "$MC" mirror --quiet "${BACKUP_ROOT}/files" "pdm/${BUCKET}"
fi

docs="$(psql -tAc 'select count(*) from documents' 2>/dev/null || echo '?')"
log "還原完成：文件 ${docs} 份。啟動服務後請依上線檢查清單的「還原演練」逐項確認"

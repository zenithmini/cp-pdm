#!/usr/bin/env bash
# cron：依 PDM_BACKUP_CRON 每天執行 backup.sh；其他參數直接執行（例如 backup.sh、restore-inner.sh）
set -euo pipefail

if [[ "${1:-cron}" != "cron" ]]; then
  exec "$@"
fi

# cron 執行的程式拿不到容器的環境變數，先存成檔案讓 backup.sh 載入
export -p | grep -E 'declare -x (PG|PDM_|MINIO_|BACKUP_|TZ)' > /etc/backup.env
chmod 600 /etc/backup.env

schedule="${PDM_BACKUP_CRON:-30 2 * * *}"
echo "${schedule} /usr/local/bin/backup.sh > /proc/1/fd/1 2>&1" > /etc/crontabs/root
echo "PDM 備份排程：${schedule}（${TZ:-UTC}），備份位置 ${BACKUP_ROOT:-/backup}"
exec crond -f -l 8

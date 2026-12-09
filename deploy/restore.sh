#!/usr/bin/env bash
# 從 NAS 備份還原 PDM（在 deploy 資料夾執行）：
#   ./restore.sh                               還原最新備份
#   ./restore.sh pdm-20261209-023000.dump      還原指定備份
# 會停止 PDM 服務 → 還原資料庫與檔案 → 重新啟動。
set -euo pipefail
cd "$(dirname "$0")"

target="${1:-latest}"
echo "即將從備份還原：${target}"
echo "目前資料庫的內容會被備份內容取代（檔案只會補回，不會刪除）。"
read -r -p "確定要還原請輸入 YES：" answer
[[ "$answer" == "YES" ]] || { echo "已取消"; exit 1; }

docker compose stop caddy frontend backend worker
docker compose up -d postgres minio
docker compose run --rm -e CONFIRM=YES backup restore-inner.sh "$target"
docker compose up -d
echo "已重新啟動。請開啟 PDM 的「系統狀態」頁確認各項正常。"

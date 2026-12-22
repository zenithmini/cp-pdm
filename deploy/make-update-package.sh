#!/usr/bin/env bash
# 產生 PDM 更新包（P89），在有 git 與網路的電腦上執行（deploy 資料夾）：
#   ./make-update-package.sh                       用目前的 commit（HEAD）產生
#   ./make-update-package.sh --ref v1.90.0         指定 tag／分支／commit
#   ./make-update-package.sh --with-images         另外放入建置好的 docker 映像（給完全不能連外的主機，檔案約 1～2 GB）
#   ./make-update-package.sh --min-from 1.89.0 --notes-file 說明.md --out /tmp
# 輸出 pdm-update-<版號>.tar.gz 與 .sha256；把兩個檔案交給管理員，在「系統設定 → 系統更新」上傳。
set -euo pipefail
cd "$(dirname "$0")"
REPO="$(cd .. && pwd)"

REF=HEAD
OUT="$REPO/deploy/updates"
IMAGES=0
MIN_FROM=""
NOTES_FILE=""
while (( $# )); do
  case "$1" in
    --ref) REF="$2"; shift 2 ;;
    --out) OUT="$2"; shift 2 ;;
    --with-images) IMAGES=1; shift ;;
    --min-from) MIN_FROM="$2"; shift 2 ;;
    --notes-file) NOTES_FILE="$2"; shift 2 ;;
    *) echo "不認得的參數：$1" >&2; exit 2 ;;
  esac
done

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/src" "$OUT"
git -C "$REPO" archive --format=tar "$REF" | tar -xf - -C "$TMP/src"
COMMIT="$(git -C "$REPO" rev-parse "$REF^{commit}")"
VERSION="$(python3 updater/pdm_package.py version "$TMP/src")"

if [[ -z "$NOTES_FILE" ]]; then
  # 本版說明：README 功能表中這一版（次版號 = 階段）的那一列
  phase="${VERSION#*.}"; phase="${phase%%.*}"
  NOTES_FILE="$TMP/notes.md"
  grep -E "^\| P${phase} " "$TMP/src/README.md" | head -1 | sed -E 's/^\| //; s/ \|[^|]*\|$//' > "$NOTES_FILE" || true
fi

args=(make "$TMP/src" "$OUT/pdm-update-$VERSION.tar.gz" --version "$VERSION" --commit "$COMMIT" --notes-file "$NOTES_FILE")
[[ -n "$MIN_FROM" ]] && args+=(--min-from "$MIN_FROM")
if (( IMAGES )); then
  echo "建置映像（依目前 deploy 資料夾的設定）…"
  docker compose build backend worker frontend backup updater
  docker save -o "$TMP/images.tar" pdm/backend:local pdm/frontend:local pdm/backup:local pdm/updater:local
  args+=(--images "$TMP/images.tar")
fi
python3 updater/pdm_package.py "${args[@]}"
echo "完成：$OUT/pdm-update-$VERSION.tar.gz（檢查碼見同名 .sha256）"

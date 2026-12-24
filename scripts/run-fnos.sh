#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

mkdir -p logs

if [[ -f "$ROOT/config/local.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$ROOT/config/local.env"
  set +a
fi

LOG_FILE="$ROOT/logs/update-$(date +%F).log"
exec >>"$LOG_FILE" 2>&1

echo "[$(date '+%F %T')] ===== iptv-list update start ====="
python3 "$ROOT/scripts/update_iptv_list.py"
echo "[$(date '+%F %T')] ===== iptv-list update done ====="

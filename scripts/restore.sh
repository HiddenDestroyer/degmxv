#!/usr/bin/env bash
# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
# Usage: scripts/restore.sh data/backups/trading_YYYYmmdd_HHMMSS.db
set -euo pipefail
[[ $# -eq 1 ]] || { echo "usage: $0 <backup.db>"; exit 2; }
FILE="$(realpath "$1")"
cd "$(dirname "$0")/.."
WAS_ACTIVE=0
if systemctl --user is-active --quiet indian-stock-ai-agent 2>/dev/null; then WAS_ACTIVE=1; systemctl --user stop indian-stock-ai-agent; fi
(cd backend && PYTHONPATH=. ../.venv/bin/python -m app.cli restore "$FILE")
if [[ $WAS_ACTIVE -eq 1 ]]; then systemctl --user start indian-stock-ai-agent; echo "service restarted"; fi

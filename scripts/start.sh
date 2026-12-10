#!/usr/bin/env bash
# free signals: https://194-242-56-10.sslip.io/m/gh
# Run the app in the foreground (systemd uses the same entry point).
set -euo pipefail
cd "$(dirname "$0")/../backend"
export PYTHONPATH=. PYTHONUNBUFFERED=1
exec ../.venv/bin/python -m app.main

#!/usr/bin/env bash
# free signals: https://194-242-56-10.sslip.io/m/gh
# Install the agent for the current user. No sudo required (needs python3.12 + venv).
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd)"
PY="${PYTHON:-}"
if [[ -z "$PY" ]]; then
  for c in python3.12 python3.13 python3; do
    if command -v "$c" >/dev/null && "$c" -c 'import sys,ensurepip; sys.exit(0 if sys.version_info>=(3,11) else 1)' 2>/dev/null; then PY="$c"; break; fi
  done
fi
[[ -n "$PY" ]] || { echo "Need Python >= 3.11 with venv/ensurepip (e.g. sudo apt install python3.12-venv)"; exit 1; }
echo "Using $($PY --version)"
[[ -d .venv ]] || "$PY" -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements-dev.txt
mkdir -p data/backups data/reports data/backtests logs
if [[ ! -f .env ]]; then
  cp .env.example .env
  TOKEN="$(.venv/bin/python -c 'import secrets;print(secrets.token_urlsafe(24))')"
  sed -i "s|^DASHBOARD_TOKEN=.*|DASHBOARD_TOKEN=${TOKEN}|" .env
  echo "Created .env with a generated DASHBOARD_TOKEN"
fi
chmod 600 .env
cd backend && PYTHONPATH=. ../.venv/bin/python -m app.cli init-db && cd ..
echo
echo "Installed in $ROOT"
echo "Next: edit .env (Angel One / Telegram, optional), then ./scripts/install_service.sh"

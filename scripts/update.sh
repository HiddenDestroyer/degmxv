#!/usr/bin/env bash
# Update dependencies + DB schema after pulling new code, then restart.
set -euo pipefail
cd "$(dirname "$0")/.."
./scripts/backup.sh || true
if [[ -d .git ]]; then git pull --ff-only; fi
.venv/bin/pip install -q -r requirements-dev.txt
(cd backend && PYTHONPATH=. ../.venv/bin/python -m app.cli init-db)
.venv/bin/python -m pytest -q
systemctl --user restart indian-stock-ai-agent 2>/dev/null && echo "service restarted" || echo "service not installed; start with scripts/start.sh"

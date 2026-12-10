#!/usr/bin/env bash
# Consistent online backup of the SQLite database into data/backups/.
set -euo pipefail
cd "$(dirname "$0")/../backend"
PYTHONPATH=. exec ../.venv/bin/python -m app.cli backup

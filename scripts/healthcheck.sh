#!/usr/bin/env bash
# Exit 0 when the API reports healthy.
set -euo pipefail
cd "$(dirname "$0")/../backend"
PYTHONPATH=. exec ../.venv/bin/python -m app.cli health

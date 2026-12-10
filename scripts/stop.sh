#!/usr/bin/env bash
# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
# Stop the service (graceful SIGTERM). Falls back to stopping a foreground process.
set -euo pipefail
if systemctl --user is-active --quiet indian-stock-ai-agent 2>/dev/null; then
  systemctl --user stop indian-stock-ai-agent && echo "service stopped"
else
  pkill -TERM -f "python -m app.main" && echo "process signalled" || echo "not running"
fi

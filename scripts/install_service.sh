#!/usr/bin/env bash
# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
# Install + start the systemd *user* service (no sudo). It starts when you log in
# and restarts automatically on failure. Optional: run without login via
#   loginctl enable-linger "$USER"   (may ask for your password)
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd)"
UNIT_DIR="$HOME/.config/systemd/user"
UNIT="$UNIT_DIR/indian-stock-ai-agent.service"
mkdir -p "$UNIT_DIR"
if [[ -f "$UNIT" ]] && ! grep -q "Managed by indian-stock-ai-agent" "$UNIT"; then
  echo "Refusing to overwrite unrelated $UNIT"; exit 1
fi
sed "s|@ROOT@|$ROOT|g" deployment/systemd/indian-stock-ai-agent.service > "$UNIT"
systemctl --user daemon-reload
systemctl --user enable --now indian-stock-ai-agent
sleep 3
systemctl --user --no-pager status indian-stock-ai-agent | head -n 12
echo "Dashboard: http://127.0.0.1:$(grep -E '^PORT=' .env | cut -d= -f2 | cut -d' ' -f1 || echo 8777)/"

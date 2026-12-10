#!/usr/bin/env bash
# free signals: https://194-242-56-10.sslip.io/m/gh
# Deployment verification against the installed systemd --user service.
# Checks: service active, health, dashboard, auth, scheduler, restart after a
# crash (SIGKILL), DB persistence across restart, logs, backup + restore (into a
# scratch copy - the live database is never overwritten by this script).
set -uo pipefail
cd "$(dirname "$0")/.."
SVC=indian-stock-ai-agent
PORT=$(grep -E '^PORT=' .env | cut -d= -f2 | cut -d' ' -f1); PORT=${PORT:-8777}
TOKEN=$(grep -E '^DASHBOARD_TOKEN=' .env | cut -d= -f2)
URL=http://127.0.0.1:$PORT
PASS=0; FAIL=0
ok()   { echo "PASS  $1"; PASS=$((PASS+1)); }
bad()  { echo "FAIL  $1"; FAIL=$((FAIL+1)); }
wait_up() { for _ in $(seq 1 120); do curl -sf -m 2 "$URL/api/health" >/dev/null && return 0; sleep 0.5; done; return 1; }
count_rows() { .venv/bin/python - "$1" <<'PY'
import sqlite3, sys
c = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
print(sum(c.execute(f"select count(*) from {t}").fetchone()[0] for t in ("signals", "job_runs", "system_events", "market_candles")))
PY
}

systemctl --user is-enabled --quiet $SVC && ok "service enabled (starts at login)" || bad "service enabled"
systemctl --user is-active --quiet $SVC && ok "service active" || bad "service active"
wait_up && ok "health endpoint responds: $(curl -s $URL/api/health)" || bad "health endpoint"
curl -s "$URL/" | grep "Stock Research Agent" >/dev/null && ok "dashboard HTML loads" || bad "dashboard HTML"
curl -sf "$URL/static/app.js" >/dev/null && ok "dashboard JS loads" || bad "dashboard JS"
[[ $(curl -s -o /dev/null -w '%{http_code}' "$URL/api/overview") == 401 ]] && ok "API rejects missing token (401)" || bad "API auth"
SCHED=$(curl -s -H "Authorization: Bearer $TOKEN" "$URL/api/system" | .venv/bin/python -c 'import json,sys;d=json.load(sys.stdin)["scheduler"];print(d["running"], len(d["jobs"]))')
[[ $SCHED == "True 7" ]] && ok "scheduler running with 7 jobs" || bad "scheduler ($SCHED)"

DB=data/trading.db
BEFORE=$(count_rows $DB)
PID=$(systemctl --user show -p MainPID --value $SVC)
kill -9 "$PID" && echo "      killed PID $PID with SIGKILL (simulated crash)"
for _ in $(seq 1 60); do NEWPID=$(systemctl --user show -p MainPID --value $SVC); [[ "$NEWPID" != "0" && "$NEWPID" != "$PID" ]] && break; sleep 0.5; done
wait_up && [[ "$NEWPID" != "$PID" ]] && ok "systemd restarted the service after crash (new PID $NEWPID)" || bad "restart after crash"
AFTER=$(count_rows $DB)
[[ $AFTER -ge $BEFORE ]] && ok "database persisted across crash ($BEFORE -> $AFTER rows)" || bad "persistence ($BEFORE -> $AFTER)"
journalctl --user -u $SVC -n 5 --no-pager -o cat | grep '"level"' >/dev/null && ok "journald logs readable (JSON)" || bad "journald logs"
tail -n 1 logs/app.log | .venv/bin/python -c 'import json,sys;json.loads(sys.stdin.read())' && ok "logs/app.log is JSON" || bad "logs/app.log"
SECRETS=$(grep -E '^(ANGEL_API_KEY|ANGEL_PIN|ANGEL_TOTP_SECRET|OPENALGO_API_KEY|TELEGRAM_BOT_TOKEN|DASHBOARD_TOKEN)=.{4,}' .env | cut -d= -f2- || true)
if [[ -n "$SECRETS" ]] && grep -F -f <(printf '%s\n' "$SECRETS") logs/app.log >/dev/null 2>&1; then bad "secrets found in logs"; else ok "no configured secrets (incl. dashboard token) in logs"; fi

BK=$(./scripts/backup.sh | tail -n 1)
[[ -f "$BK" ]] && ok "backup created: $BK" || bad "backup"
SCR=$(mktemp -d)
cp "$BK" "$SCR/restored.db"
(cd backend && DB_PATH="$SCR/target.db" PYTHONPATH=. ../.venv/bin/python -m app.cli restore "$SCR/restored.db" >/dev/null)
[[ $(count_rows "$SCR/target.db") -ge $BEFORE ]] && ok "restore into scratch DB works (integrity ok, rows present)" || bad "restore"
rm -rf "$SCR"

systemctl --user stop $SVC && ! systemctl --user is-active --quiet $SVC && ok "graceful stop" || bad "graceful stop"
GOT=0; for _ in $(seq 1 10); do journalctl --user -u $SVC --since "-1min" --no-pager -o cat | grep "application stopped gracefully" >/dev/null && { GOT=1; break; }; sleep 0.5; done
[[ $GOT -eq 1 ]] && ok "graceful shutdown event recorded" || bad "shutdown event"
systemctl --user start $SVC && wait_up && ok "start again" || bad "start again"
echo "----"; echo "deployment checks: $PASS passed, $FAIL failed"; [[ $FAIL -eq 0 ]]

#!/usr/bin/env bash
# Manage the bot on the server from your Mac.
#
#   deploy/remote.sh <server-ip> status      # is it running, positions, risk state
#   deploy/remote.sh <server-ip> logs        # last 60 log lines
#   deploy/remote.sh <server-ip> follow      # live log (Ctrl+C to leave)
#   deploy/remote.sh <server-ip> restart|stop|start
#   deploy/remote.sh <server-ip> update      # git pull + reinstall deps + restart
#   deploy/remote.sh <server-ip> pull-data   # copy journal/trades/state to data/server/
#   deploy/remote.sh <server-ip> migrate     # first move: copy .env + state from this Mac, then start
set -euo pipefail

HOST="${1:?usage: deploy/remote.sh <server-ip> <command>}"
CMD="${2:-status}"
REMOTE="bot@$HOST"
APP="crypto-risk-engine"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

case "$CMD" in
  status)
    ssh "$REMOTE" "cd $APP && bash -s" <<'EOS'
echo "service : $(systemctl is-active crypto-bot)  (restarts: $(systemctl show crypto-bot -p NRestarts --value), since $(systemctl show crypto-bot -p ActiveEnterTimestamp --value))"
venv/bin/python - <<'PY' 2>/dev/null | grep -vi warn
import json, time
from dotenv import load_dotenv; load_dotenv('.env')
from atomic_trader.exchange.bybit_client import BybitClient
c = BybitClient()
print("account :", "DEMO" if "demo" in c.base_url else "!! NOT DEMO: " + c.base_url, "| balance", round(c.get_usdt_balance() or 0, 2))
for p in c.get_positions():
    print(f"  {p['symbol']:8} {p['direction']:5} qty {p['qty']:<8} entry {p['entry_price']:<10} uPnL {p['unrealized_pnl']:+.2f}")
try:
    d = json.load(open('.risk_state.json'))
    paused = d['halt_until'] > time.time()
    print("risk    : consecutive losses", d['consecutive_losses'], "| PAUSED until " + time.strftime('%H:%M', time.localtime(d['halt_until'])) if paused else "| not paused")
except FileNotFoundError:
    print("risk    : no .risk_state.json yet")
PY
echo "metrics : $(curl -s --max-time 3 127.0.0.1:8000/metrics | grep -E '^atomic_live_(regime_score|circuit_breaker_active)' | tr '\n' ' ')"
echo "last trades:"; tail -3 trade_history.csv 2>/dev/null || echo "  none yet"
EOS
    ;;
  logs)
    ssh "$REMOTE" "journalctl -u crypto-bot -n 60 --no-pager"
    ;;
  follow)
    ssh -t "$REMOTE" "journalctl -u crypto-bot -f"
    ;;
  restart|stop|start)
    ssh "$REMOTE" "sudo systemctl $CMD crypto-bot && systemctl is-active crypto-bot || true"
    ;;
  update)
    ssh "$REMOTE" "cd $APP && git pull --ff-only && venv/bin/pip install -q -r requirements.txt && sudo systemctl restart crypto-bot && systemctl is-active crypto-bot"
    ;;
  pull-data)
    mkdir -p "$ROOT/data/server/journal"
    scp "$REMOTE:$APP/trade_history.csv" "$REMOTE:$APP/.risk_state.json" "$ROOT/data/server/" || true
    scp "$REMOTE:$APP/data/journal/trades.jsonl" "$ROOT/data/server/journal/" || true
    echo "copied to data/server/"
    ;;
  migrate)
    if pgrep -f "atomic_trader.cli live-trade" >/dev/null; then
      echo "The bot is still running on this Mac. Stop it first (Ctrl+C in its terminal), then rerun." >&2
      exit 1
    fi
    grep -q '^BYBIT_BASE_URL=.*demo' "$ROOT/.env" || { echo ".env does not point at Bybit demo; refusing to copy it." >&2; exit 1; }
    ssh "$REMOTE" "mkdir -p $APP/data/journal"
    scp "$ROOT/.env" "$REMOTE:$APP/.env"
    ssh "$REMOTE" "chmod 600 $APP/.env"
    for f in .risk_state.json trade_history.csv; do
      [[ -f "$ROOT/$f" ]] && scp "$ROOT/$f" "$REMOTE:$APP/$f"
    done
    [[ -f "$ROOT/data/journal/trades.jsonl" ]] && scp "$ROOT/data/journal/trades.jsonl" "$REMOTE:$APP/data/journal/trades.jsonl"
    ssh "$REMOTE" "sudo systemctl start crypto-bot && sleep 20 && systemctl is-active crypto-bot && journalctl -u crypto-bot -n 15 --no-pager"
    ;;
  *)
    echo "unknown command: $CMD" >&2
    exit 1
    ;;
esac

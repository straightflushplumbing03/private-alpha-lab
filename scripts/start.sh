#!/usr/bin/env bash
# Start the research dashboard, run the scanner, or run a paper-trading replay.
# Paper trading is a simulation. This script does not place orders and does
# not read a brokerage key.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [[ -f .env ]]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi

PY="${PYTHON:-python3}"

usage() {
  cat <<'EOF'
Usage: ./scripts/start.sh <command>

  dashboard   initialize the database and start the research dashboard
  scan        print the New York session clock and rank stored equities
  paper       initialize, load demo data when the database is empty, and
              run one simulated paper-trading replay
  session     print the America/New_York cash-session phase
  sources     print which market-data credentials are set
  check       session, sources, paper replay, scan, and a dashboard health check

The dashboard listens on PAL_HOST:PAL_PORT (default 127.0.0.1:12000).
No brokerage key is read. Live orders are not available.
EOF
}

paper_target() {
  "$PY" - <<'PY'
from pal.api.services import ResearchService
from pal.cli import _db

rows = ResearchService(_db()).data.list_datasets()
if not rows:
    print("empty")
    raise SystemExit(0)
futures = [row for row in rows if (row.get("asset_class") or "") == "futures"]
preferred = [row for row in futures if (row.get("symbol") or "").upper() == "MNQ"]
chosen = (preferred or futures or rows)[0]
strategy = (
    "fut_vwap_reversion"
    if (chosen.get("asset_class") or "") == "futures"
    else "eq_vwap_reclaim_continuation"
)
print(f"{chosen['id']} {strategy}")
PY
}

cmd_paper() {
  "$PY" -m pal.cli init
  local target
  target="$(paper_target)"
  if [[ "$target" == "empty" ]]; then
    "$PY" -m pal.cli seed
    target="$(paper_target)"
  fi
  local dataset strategy
  read -r dataset strategy <<<"$target"
  echo "paper simulation dataset=${dataset} strategy=${strategy} (simulated fills only)"
  "$PY" -m pal.cli paper --dataset "$dataset" --strategy "$strategy"
}

cmd_scan() {
  "$PY" -m pal.cli init
  "$PY" -m pal.cli session
  "$PY" -m pal.cli sources
  "$PY" -m pal.cli scan --as-of now "$@"
}

cmd_dashboard() {
  "$PY" -m pal.cli init
  exec "$PY" -m pal.cli serve
}

cmd_check() {
  "$PY" -m pal.cli session
  "$PY" -m pal.cli sources
  cmd_paper
  "$PY" -m pal.cli scan --as-of now
  local host port
  host="${PAL_HOST:-127.0.0.1}"
  port="${PAL_PORT:-12000}"
  # The health check always dials loopback. PAL_DEBUG stays off so the
  # development server does not spawn a reloader. The pid is global so the
  # EXIT trap can still see it after this function returns.
  PAL_HOST=127.0.0.1 PAL_DEBUG=false "$PY" -m pal.cli serve &
  SERVER_PID=$!
  trap 'if [[ -n "${SERVER_PID:-}" ]]; then kill "$SERVER_PID" 2>/dev/null || true; fi' EXIT
  local ok=0
  local attempt body
  for attempt in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24 25; do
    body="$(curl -sf "http://127.0.0.1:${port}/api/health" || true)"
    if [[ -n "$body" ]] && printf '%s' "$body" | "$PY" -c 'import json,sys; body=json.load(sys.stdin); assert body["status"]=="ok" and body["live_trading"] is False; print(json.dumps(body))'; then
      ok=1
      break
    fi
    sleep 0.4
  done
  curl -sf -o /dev/null "http://127.0.0.1:${port}/"
  curl -sf -o /dev/null "http://127.0.0.1:${port}/login"
  if [[ "$ok" != 1 ]]; then
    echo "dashboard health check failed on 127.0.0.1:${port}" >&2
    exit 1
  fi
  echo "dashboard health ok on 127.0.0.1:${port} (configured host ${host})"
}

command -v "$PY" >/dev/null 2>&1 || {
  echo "python interpreter not found: $PY" >&2
  exit 1
}

case "${1:-}" in
  dashboard) shift; cmd_dashboard "$@" ;;
  scan) shift; cmd_scan "$@" ;;
  paper) shift; cmd_paper "$@" ;;
  session) shift; "$PY" -m pal.cli session "$@" ;;
  sources) shift; "$PY" -m pal.cli sources "$@" ;;
  check) shift; cmd_check "$@" ;;
  *) usage; exit 2 ;;
esac

#!/usr/bin/env bash
# Development: backend (127.0.0.1:8765) + Vite hot-reload UI (127.0.0.1:5173) together.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
# shellcheck source=_common.sh
source "$SCRIPT_DIR/_common.sh"

case "${1:-}" in
  -h | --help)
    cat <<'EOF'
Usage: scripts/dev.sh

Starts the backend on 127.0.0.1:8765 and the Vite dev server (hot reload) on
127.0.0.1:5173, which proxies /api to the backend. Ctrl-C stops both.
The ports are fixed because vite.config.ts proxies to 8765; JOBTRACKER_HOST and
JOBTRACKER_PORT from your environment are ignored.
EOF
    exit 0
    ;;
  "") ;;
  *) die "unknown option: $1 (see --help)" ;;
esac

BACKEND_PORT=8765
UI_PORT=5173

preflight
require_free_port "$BACKEND_PORT" "backend" ""
require_free_port "$UI_PORT" "Vite dev server" ""
ensure_backend_deps
ensure_frontend_deps

export JOBTRACKER_HOST=127.0.0.1
export JOBTRACKER_PORT="$BACKEND_PORT"

BACKEND_PID="" UI_PID=""

# Each server runs in its own session (setsid), so we can signal its whole process group.
stop_group() {
  local pid="$1" i
  [[ -n $pid ]] || return 0
  kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || return 0
  for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
    kill -0 "$pid" 2>/dev/null || return 0
    sleep 0.25
  done
  kill -KILL -- "-$pid" 2>/dev/null || kill -KILL "$pid" 2>/dev/null || true
}

cleanup() {
  trap - EXIT INT TERM
  stop_group "$UI_PID"
  stop_group "$BACKEND_PID"
  wait 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

(cd "$BACKEND" && exec setsid env -u PYTHONPATH .venv/bin/python -m jobtracker) &
BACKEND_PID=$!

# Wait (up to ~20s) for the backend to listen before starting the UI.
for _ in $(seq 1 80); do
  port_in_use "$BACKEND_PORT" && break
  kill -0 "$BACKEND_PID" 2>/dev/null || die "backend exited during startup (see output above)."
  sleep 0.25
done
port_in_use "$BACKEND_PORT" || die "backend did not start listening on port $BACKEND_PORT."

(cd "$FRONTEND" && exec setsid npm run dev) &
UI_PID=$!

log ""
log "Backend:  http://127.0.0.1:$BACKEND_PORT"
log "Dev URL:  http://127.0.0.1:$UI_PORT   (hot reload; /api proxied to the backend)"
log "Press Ctrl-C to stop both."
log ""

# Wait on both so a signal runs the trap right away, and so one dying takes the other down.
rc=0
wait -n "$BACKEND_PID" "$UI_PID" || rc=$?
exit "$rc"

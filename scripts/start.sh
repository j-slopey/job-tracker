#!/usr/bin/env bash
# Build (if needed) and serve the whole Job Tracker app with one command.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
# shellcheck source=_common.sh
source "$SCRIPT_DIR/_common.sh"

usage() {
  cat <<'EOF'
Usage: scripts/start.sh [--local] [--rebuild] [--link]

Installs missing dependencies, rebuilds the frontend if it changed, and serves the
app (API + UI) on one port. Listens on the LAN (0.0.0.0) by default.

  --local     listen on 127.0.0.1 only (overrides JOBTRACKER_HOST)
  --rebuild   force a frontend rebuild
  --link      print the sign-in links for other devices and exit (starts nothing)
  -h, --help  show this help

Environment: JOBTRACKER_PORT (default 8765), JOBTRACKER_HOST (default 0.0.0.0 here),
JOBTRACKER_DB, JOBTRACKER_REPORTS_DIR, JOBTRACKER_LAN_NAMES.
EOF
}

local_only=0 rebuild=0 link=0
for arg in "$@"; do
  case "$arg" in
    --local) local_only=1 ;;
    --rebuild) rebuild=1 ;;
    --link) link=1 ;;
    -h | --help)
      usage
      exit 0
      ;;
    *)
      printf 'error: unknown option: %s\n\n' "$arg" >&2
      usage >&2
      exit 2
      ;;
  esac
done

PORT="${JOBTRACKER_PORT:-8765}"
export JOBTRACKER_PORT="$PORT"

if ((link)); then
  [[ -x $VENV_PY ]] || die "backend is not set up yet. Run scripts/start.sh once first."
  cd "$BACKEND"
  JOBTRACKER_HOST=0.0.0.0 exec env -u PYTHONPATH .venv/bin/python -m jobtracker --link
fi

if ((local_only)); then
  export JOBTRACKER_HOST=127.0.0.1
else
  export JOBTRACKER_HOST="${JOBTRACKER_HOST:-0.0.0.0}"
fi

preflight
require_free_port "$PORT" "JOBTRACKER_PORT" "JOBTRACKER_PORT"
ensure_backend_deps
ensure_frontend_deps
ensure_frontend_build "$rebuild"

log ""
log "Job Tracker: http://127.0.0.1:$PORT"
case "$JOBTRACKER_HOST" in
  127.0.0.1 | localhost | ::1) ;;
  *)
    lan_ip="$(hostname -I 2>/dev/null | awk '{print $1}' || true)"
    [[ -n $lan_ip ]] && log "On your network: http://$lan_ip:$PORT"
    log "Other devices: sign in once with the link from: scripts/start.sh --link"
    ;;
esac
log "Press Ctrl-C to stop."
log ""

cd "$BACKEND"
exec env -u PYTHONPATH .venv/bin/python -m jobtracker

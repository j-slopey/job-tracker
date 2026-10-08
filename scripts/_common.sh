# shellcheck shell=bash
# Shared helpers for scripts/start.sh and scripts/dev.sh. Source it; don't run it.
#
# The caller must set SCRIPT_DIR (the resolved directory of the calling script) before sourcing.

ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
BACKEND="$ROOT/backend"
FRONTEND="$ROOT/frontend"
VENV_PY="$BACKEND/.venv/bin/python"

# Hermes exports a PYTHONPATH that shadows the venv, so every Python call below unsets it.

log() { printf '%s\n' "$*"; }
die() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}

preflight() {
  command -v python3 >/dev/null 2>&1 ||
    die "python3 not found. Install Python 3.12 or newer (e.g. 'sudo apt install python3 python3-venv')."
  env -u PYTHONPATH python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' ||
    die "python3 is too old ($(env -u PYTHONPATH python3 -c 'import platform; print(platform.python_version())')); Python 3.12 or newer is required."
  command -v npm >/dev/null 2>&1 ||
    die "npm not found. Install Node.js (with npm) to build the frontend."
}

ensure_backend_deps() {
  local stamp="$BACKEND/.venv/.jobtracker-installed"
  if [[ ! -x $VENV_PY ]]; then
    log "Creating backend virtualenv (backend/.venv)..."
    env -u PYTHONPATH python3 -m venv "$BACKEND/.venv" ||
      die "could not create the virtualenv. On Debian/Ubuntu: sudo apt install python3-venv"
  fi
  if [[ ! -e $stamp || $BACKEND/pyproject.toml -nt $stamp ]]; then
    log "Installing backend dependencies..."
    (cd "$BACKEND" && env -u PYTHONPATH .venv/bin/python -m pip install -e '.[dev]') ||
      die "backend dependency install failed (see pip output above)."
    touch "$stamp"
  fi
}

ensure_frontend_deps() {
  if [[ ! -d $FRONTEND/node_modules || $FRONTEND/package-lock.json -nt $FRONTEND/node_modules/.package-lock.json ]]; then
    log "Installing frontend dependencies (npm ci)..."
    (cd "$FRONTEND" && npm ci) || die "npm ci failed (see output above)."
  fi
}

# ensure_frontend_build <force: 0|1>
ensure_frontend_build() {
  local force="${1:-0}" dist="$FRONTEND/dist/index.html" reason="" newer="" p
  local inputs=()
  for p in "$FRONTEND/src" "$FRONTEND/index.html" "$FRONTEND/vite.config.ts" "$FRONTEND/package.json" \
    "$FRONTEND/public" "$FRONTEND"/tsconfig*.json; do
    [[ -e $p ]] && inputs+=("$p")
  done
  if [[ $force == 1 ]]; then
    reason="--rebuild"
  elif [[ ! -f $dist ]]; then
    reason="no build found"
  else
    newer="$(find "${inputs[@]}" -newer "$dist" -print -quit 2>/dev/null || true)"
    [[ -n $newer ]] && reason="changed: ${newer#"$ROOT"/}"
  fi
  if [[ -n $reason ]]; then
    log "Building frontend ($reason)..."
    (cd "$FRONTEND" && npm run build) || die "frontend build failed (see output above)."
  else
    log "frontend up to date"
  fi
}

# True if something is already listening on the TCP port (any address).
port_in_use() {
  local port="$1" out
  if command -v ss >/dev/null 2>&1; then
    out="$(ss -ltnH "sport = :$port" 2>/dev/null || true)"
    [[ -n $out ]]
  else
    (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null
  fi
}

# require_free_port <port> <what> <env var to change it, or empty>
require_free_port() {
  local port="$1" what="$2" var="${3:-}"
  [[ $port =~ ^[0-9]+$ ]] || die "invalid port '$port' for $what."
  if port_in_use "$port"; then
    {
      printf 'error: port %s (%s) is already in use.\n' "$port" "$what"
      printf '  Is the app already running? See what holds it: ss -ltnp "sport = :%s"\n' "$port"
      if [[ -n $var ]]; then
        printf '  Or pick another port: %s=%s scripts/%s\n' "$var" "$((port + 1))" "${0##*/}"
      fi
    } >&2
    exit 1
  fi
}

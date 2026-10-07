"""Runtime settings, overridable by environment for tests."""

from __future__ import annotations

import os
import socket
from pathlib import Path

REPORT_NAME_RE = r"^report_(\d{4}-\d{2}-\d{2})(_midweek)?\.md$"


def reports_dir() -> Path:
    return Path(os.environ.get("JOBTRACKER_REPORTS_DIR", "~/job-reports")).expanduser()


def db_path() -> Path:
    default = Path(__file__).resolve().parents[2] / "data" / "jobtracker.db"
    return Path(os.environ.get("JOBTRACKER_DB", default)).expanduser()


HOST = os.environ.get("JOBTRACKER_HOST", "127.0.0.1")
PORT = int(os.environ.get("JOBTRACKER_PORT", "8765"))
DEV_UI_PORT = 5173


def _primary_ipv4() -> str | None:
    """IPv4 of the interface that routes to the LAN (no packets are sent by a UDP connect)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        return None


def lan_names() -> set[str]:
    """Names other devices may use to reach this machine (only relevant when HOST isn't loopback)."""
    names = {socket.gethostname(), f"{socket.gethostname()}.local"}
    ip = _primary_ipv4()
    if ip:
        names.add(ip)
    extra = os.environ.get("JOBTRACKER_LAN_NAMES", "")  # comma-separated, e.g. a DNS name
    names.update(n.strip() for n in extra.split(",") if n.strip())
    return names


LAN_MODE = HOST not in ("127.0.0.1", "localhost", "::1")

# Host header allowlist (DNS-rebinding defence) and Origin allowlist for mutating requests.
# The Vite dev proxy forwards the browser's Host (changeOrigin=false), so the dev UI port is allowed too.
ALLOWED_HOSTS = {
    f"127.0.0.1:{PORT}",
    f"localhost:{PORT}",
    f"127.0.0.1:{DEV_UI_PORT}",
    f"localhost:{DEV_UI_PORT}",
}
ALLOWED_ORIGINS = {
    f"http://127.0.0.1:{PORT}",
    f"http://localhost:{PORT}",
    f"http://127.0.0.1:{DEV_UI_PORT}",
    f"http://localhost:{DEV_UI_PORT}",
}
if LAN_MODE:
    for _name in lan_names():
        ALLOWED_HOSTS.add(f"{_name}:{PORT}")
        ALLOWED_ORIGINS.add(f"http://{_name}:{PORT}")

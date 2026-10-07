"""Runtime settings, overridable by environment for tests."""

from __future__ import annotations

import os
from pathlib import Path

REPORT_NAME_RE = r"^report_(\d{4}-\d{2}-\d{2})(_midweek)?\.md$"


def reports_dir() -> Path:
    return Path(os.environ.get("JOBTRACKER_REPORTS_DIR", "~/job-reports")).expanduser()


def db_path() -> Path:
    default = Path(__file__).resolve().parents[2] / "data" / "jobtracker.db"
    return Path(os.environ.get("JOBTRACKER_DB", default)).expanduser()


HOST = "127.0.0.1"
PORT = int(os.environ.get("JOBTRACKER_PORT", "8765"))
DEV_UI_PORT = 5173

# Host header allowlist (DNS-rebinding defence) and Origin allowlist for mutating requests.
# The Vite dev proxy forwards the browser's Host (changeOrigin=false), so the dev UI port is allowed too.
ALLOWED_HOSTS = {
    f"127.0.0.1:{PORT}",
    f"localhost:{PORT}",
    f"127.0.0.1:{DEV_UI_PORT}",
    f"localhost:{DEV_UI_PORT}",
    "testserver",
}
ALLOWED_ORIGINS = {
    f"http://127.0.0.1:{PORT}",
    f"http://localhost:{PORT}",
    f"http://127.0.0.1:{DEV_UI_PORT}",
    f"http://localhost:{DEV_UI_PORT}",
}

"""Request guards. The app will later spawn agents on POST, so access is deliberately narrow.

1. Host allowlist on every request: blocks DNS rebinding (evil.com resolving to our IP).
2. Remote clients (anything that isn't loopback) must hold the access-token cookie. They get it once by
   opening /login?token=<token> (`python -m jobtracker --link` prints it). Loopback clients are
   trusted: they are this machine.
3. Mutating requests need an allowlisted Origin AND a JSON content type, so a cross-site <form> or
   simple fetch can't trigger them (no CORS preflight is ever approved). The cookie is also
   SameSite=Strict, so other sites can't ride on it.
"""

from __future__ import annotations

import hmac
import ipaddress
import os
import secrets
from pathlib import Path

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, RedirectResponse

from . import config

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
COOKIE = "jt_auth"
COOKIE_MAX_AGE = 365 * 24 * 3600


def load_or_create_token(path: Path) -> str:
    """Read the access token, creating it (owner-only permissions) on first use."""
    try:
        return path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(token + "\n")
    return token


def is_loopback(host: str | None) -> bool:
    if not host:
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    mapped = getattr(ip, "ipv4_mapped", None)
    return (mapped or ip).is_loopback


def _forbidden(reason: str) -> JSONResponse:
    return JSONResponse({"detail": f"forbidden: {reason}"}, status_code=403)


def _unauthorized(path: str):
    if path.startswith("/api/"):
        return JSONResponse({"detail": "unauthorized: open the access link first"}, status_code=401)
    return PlainTextResponse(
        "Job Tracker: this device isn't signed in yet. On the server run "
        "`python -m jobtracker --link` and open the printed link on this device once.",
        status_code=401,
    )


class LocalOnlyMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, token: str):
        super().__init__(app)
        self.token = token

    def _has_token(self, value: str | None) -> bool:
        return bool(value) and hmac.compare_digest(value.encode(), self.token.encode())

    async def dispatch(self, request: Request, call_next):
        if request.headers.get("host", "") not in config.ALLOWED_HOSTS:
            return _forbidden("host")

        if request.url.path == "/login" and request.method == "GET":
            if not self._has_token(request.query_params.get("token")):
                return _forbidden("bad token")
            # Redirect drops the token from the address bar; the cookie carries it from now on.
            resp = RedirectResponse("/", status_code=303)
            resp.set_cookie(COOKIE, self.token, max_age=COOKIE_MAX_AGE, httponly=True, samesite="strict")
            return resp

        client = request.client.host if request.client else None
        if not is_loopback(client) and not self._has_token(request.cookies.get(COOKIE)):
            return _unauthorized(request.url.path)

        if request.method not in SAFE_METHODS:
            if request.headers.get("origin", "") not in config.ALLOWED_ORIGINS:
                return _forbidden("origin")
            ctype = request.headers.get("content-type", "").split(";")[0].strip().lower()
            if ctype != "application/json":
                return _forbidden("content-type")
        return await call_next(request)

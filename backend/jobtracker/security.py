"""Request guards. This app will later spawn agents on POST, so mutating requests must be same-origin.

- Host allowlist on every request blocks DNS-rebinding (evil.com resolving to 127.0.0.1).
- Mutating requests need an allowlisted Origin AND a JSON content type; a cross-site <form> or
  simple fetch can't set application/json without a CORS preflight, which we never approve.
"""

from __future__ import annotations

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from . import config

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def _forbidden(reason: str) -> JSONResponse:
    return JSONResponse({"detail": f"forbidden: {reason}"}, status_code=403)


class LocalOnlyMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        host = request.headers.get("host", "")
        if host not in config.ALLOWED_HOSTS:
            return _forbidden("host")
        if request.method not in SAFE_METHODS:
            if request.headers.get("origin", "") not in config.ALLOWED_ORIGINS:
                return _forbidden("origin")
            ctype = request.headers.get("content-type", "").split(";")[0].strip().lower()
            if ctype != "application/json":
                return _forbidden("content-type")
        return await call_next(request)

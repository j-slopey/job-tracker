"""Job identity: one key per job across reports."""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_DROP_PARAMS = {"gh_src", "source", "ref", "src", "lever-source", "lever-origin"}


def normalize_url(url: str) -> str:
    """Canonical form of a posting URL. Pure; never raises on odd input."""
    parts = urlsplit(url.strip())
    scheme = (parts.scheme or "https").lower()
    if scheme == "http":
        scheme = "https"
    host = parts.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    path = parts.path.rstrip("/") or "/"
    query = []
    for k, v in parse_qsl(parts.query, keep_blank_values=True):
        kl = k.lower()
        if kl.startswith("utm_") or kl in _DROP_PARAMS:
            continue
        # Greenhouse repeats the job id as ?gh_jid=<id>; drop it when the path already carries it.
        if kl == "gh_jid" and path.endswith("/" + v):
            continue
        query.append((k, v))
    return urlunsplit((scheme, host, path, urlencode(sorted(query)), ""))


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def job_key(url: str | None, company: str, title: str) -> str:
    if url and url.strip().lower().startswith(("http://", "https://")):
        return normalize_url(url)
    return f"nourl:{_slug(company)}|{_slug(title)}"

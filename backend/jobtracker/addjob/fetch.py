"""Fetch a user-supplied URL without letting it reach this machine or the LAN (SSRF guard).

The server is reachable from the LAN, so "fetch this URL" must not become a way to probe the router, other
devices, or services on localhost. Rules:
- http/https only, default ports only (80/443), no credentials in the URL, length <= 2000.
- Every address the host resolves to must be globally routable (not loopback/private/link-local/CGNAT/
  multicast/reserved, incl. IPv4-mapped IPv6). One bad address blocks the whole host.
- We connect to the address we checked (pinned), so DNS can't change its answer between check and connect.
- Redirects are followed by hand (max 5) and every hop is checked again.
- 15 s socket timeout + 25 s overall deadline, 3 MB body cap (the rest is dropped), identity encoding
  requested; gzip/deflate is still decoded with the same cap.
"""

from __future__ import annotations

import http.client
import ipaddress
import socket
import ssl
import time
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

MAX_URL = 2000
MAX_BYTES = 3_000_000
TIMEOUT_S = 15.0
DEADLINE_S = 25.0
MAX_REDIRECTS = 5
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"
_REDIRECTS = (301, 302, 303, 307, 308)

Resolver = Callable[[str, int], list[str]]


class FetchError(Exception):
    """The fetch failed; the message is safe to show the user."""


class BlockedURL(FetchError):
    """The URL is not allowed at all (bad scheme, private address, ...). Maps to HTTP 422."""


@dataclass(frozen=True)
class Fetched:
    url: str  # final URL after redirects
    status: int
    content_type: str  # lower-case media type without parameters
    text: str
    truncated: bool


def system_resolver(host: str, port: int) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise FetchError(f"can't resolve {host}") from e
    return sorted({str(info[4][0]) for info in infos})


def _is_public(addr: str) -> bool:
    try:
        ip = ipaddress.ip_address(addr.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def check_url(url: str) -> tuple[str, str, int, str]:
    """Validate the shape of a URL. Returns (scheme, host, port, path_and_query). Raises BlockedURL."""
    if len(url) > MAX_URL:
        raise BlockedURL(f"URL is longer than {MAX_URL} characters")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as e:
        raise BlockedURL("not a valid URL") from e
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise BlockedURL("only http:// and https:// URLs can be fetched")
    if parts.username is not None or parts.password is not None:
        raise BlockedURL("URLs with a user name or password are not allowed")
    host = (parts.hostname or "").rstrip(".")
    if not host:
        raise BlockedURL("the URL has no host")
    default = 443 if scheme == "https" else 80
    if port not in (None, default):
        raise BlockedURL("only the standard web ports (80/443) are allowed")
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    return scheme, host, default, path


def resolve_public(host: str, port: int, resolver: Resolver) -> str:
    """The address to connect to. Raises BlockedURL if the host is (or resolves to) a non-public address."""
    addrs = resolver(host, port)
    if not addrs:
        raise FetchError(f"can't resolve {host}")
    bad = [a for a in addrs if not _is_public(a)]
    if bad:
        raise BlockedURL(f"{host} points to a private or local address; refusing to fetch it")
    return addrs[0]


class _PinnedHTTP(http.client.HTTPConnection):
    def __init__(self, host: str, ip: str, port: int, timeout: float):
        super().__init__(host, port, timeout=timeout)
        self._ip = ip

    def connect(self) -> None:
        self.sock = socket.create_connection((self._ip, self.port), self.timeout)


class _PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host: str, ip: str, port: int, timeout: float):
        self._tls = ssl.create_default_context()
        super().__init__(host, port, timeout=timeout, context=self._tls)
        self._ip = ip

    def connect(self) -> None:
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        # SNI + certificate check against the real host name, not the IP we dialled.
        self.sock = self._tls.wrap_socket(sock, server_hostname=self.host)


def _read_capped(resp: http.client.HTTPResponse, deadline: float) -> tuple[bytes, bool]:
    encoding = (resp.getheader("Content-Encoding") or "identity").strip().lower()
    decoder = None
    if encoding in ("gzip", "x-gzip"):
        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    elif encoding == "deflate":
        decoder = zlib.decompressobj()
    elif encoding not in ("identity", ""):
        raise FetchError(f"unsupported content encoding {encoding!r}")
    out = bytearray()
    while len(out) <= MAX_BYTES:
        if time.monotonic() > deadline:
            raise FetchError("the site took too long to respond")
        chunk = resp.read(65536)
        if not chunk:
            break
        if decoder is not None:
            try:
                chunk = decoder.decompress(chunk, MAX_BYTES + 1 - len(out))
            except zlib.error as e:
                raise FetchError("the site sent a corrupt compressed response") from e
        out += chunk
    truncated = len(out) > MAX_BYTES
    return bytes(out[:MAX_BYTES]), truncated


def _charset(content_type_header: str) -> str:
    for part in content_type_header.split(";")[1:]:
        k, _, v = part.strip().partition("=")
        if k.lower() == "charset" and v:
            return v.strip("\"' ")
    return "utf-8"


def fetch(
    url: str,
    *,
    accept: str = "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.5",
    resolver: Resolver = system_resolver,
) -> Fetched:
    """GET a public URL. Raises BlockedURL (refused) or FetchError (failed). Non-2xx -> FetchError."""
    deadline = time.monotonic() + DEADLINE_S
    current = url
    for _hop in range(MAX_REDIRECTS + 1):
        scheme, host, port, path = check_url(current)
        ip = resolve_public(host, port, resolver)
        conn_cls = _PinnedHTTPS if scheme == "https" else _PinnedHTTP
        conn = conn_cls(host, ip, port, TIMEOUT_S)
        try:
            conn.request(
                "GET",
                path,
                headers={
                    "User-Agent": USER_AGENT,
                    "Accept": accept,
                    "Accept-Encoding": "identity",
                    "Accept-Language": "en-US,en;q=0.8",
                },
            )
            resp = conn.getresponse()
            if resp.status in _REDIRECTS:
                location = resp.getheader("Location")
                if not location:
                    raise FetchError(f"HTTP {resp.status} without a Location header")
                current = urljoin(current, location.strip())
                continue
            if not 200 <= resp.status < 300:
                raise FetchError(f"HTTP {resp.status}")
            ctype_header = resp.getheader("Content-Type") or ""
            body, truncated = _read_capped(resp, deadline)
        except ssl.SSLError as e:
            raise FetchError(f"TLS error talking to {host}") from e
        except TimeoutError as e:
            raise FetchError("the site took too long to respond") from e
        except (OSError, http.client.HTTPException) as e:
            raise FetchError(f"couldn't connect to {host}") from e
        finally:
            conn.close()
        media = ctype_header.split(";", 1)[0].strip().lower()
        return Fetched(
            url=current,
            status=resp.status,
            content_type=media,
            text=body.decode(_charset(ctype_header), errors="replace"),
            truncated=truncated,
        )
    raise FetchError("too many redirects")

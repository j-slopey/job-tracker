"""SSRF guard for Add-by-URL: URL shape, address checks, redirects, size cap (no real network)."""

from __future__ import annotations

import gzip

import pytest

from jobtracker.addjob import fetch as F

PUBLIC = "93.184.216.34"


def resolver(table: dict[str, list[str]]):
    def resolve(host: str, port: int) -> list[str]:
        if host not in table:
            raise F.FetchError(f"can't resolve {host}")
        return table[host]

    return resolve


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.com/x",
        "javascript:alert(1)",
        "http://user:pw@example.com/",
        "http://example.com:8080/",
        "https://example.com:22/",
        "http://",
        "https://" + "a" * 2001,
        "http://[::1",
    ],
)
def test_check_url_refuses(url):
    with pytest.raises(F.BlockedURL):
        F.check_url(url)


def test_check_url_accepts_and_splits():
    assert F.check_url("https://Jobs.Example.com/a/b?x=1#frag") == (
        "https",
        "Jobs.Example.com".lower(),
        443,
        "/a/b?x=1",
    )
    assert F.check_url("http://example.com:80")[2:] == (80, "/")


@pytest.mark.parametrize(
    "addr",
    [
        "127.0.0.1", "10.0.0.42", "192.168.1.1", "172.16.0.5", "169.254.169.254", "100.64.0.1", "0.0.0.0",
        "224.0.0.1", "::1", "fe80::1", "fc00::1", "::ffff:127.0.0.1", "::ffff:10.0.0.1", "not-an-ip",
    ],
)  # fmt: skip
def test_private_addresses_are_blocked(addr):
    with pytest.raises(F.BlockedURL):
        F.resolve_public("h.test", 443, resolver({"h.test": [addr]}))


def test_one_private_address_blocks_the_host():
    with pytest.raises(F.BlockedURL):
        F.resolve_public("h.test", 443, resolver({"h.test": [PUBLIC, "10.0.0.1"]}))


def test_public_address_is_returned():
    assert F.resolve_public("h.test", 443, resolver({"h.test": [PUBLIC, "2606:2800:220:1::1"]})) == PUBLIC


def test_ip_literal_hosts_are_checked_too():
    with pytest.raises(F.BlockedURL):
        F.fetch("http://127.0.0.1/", resolver=F.system_resolver)
    with pytest.raises(F.BlockedURL):
        F.fetch("http://[::1]/", resolver=F.system_resolver)


# ---- fetch() with a fake connection --------------------------------------------------------------------


class FakeResp:
    def __init__(self, status=200, headers=None, body=b""):
        self.status = status
        self._headers = {k.lower(): v for k, v in (headers or {}).items()}
        self._body = body
        self._pos = 0

    def getheader(self, name, default=None):
        return self._headers.get(name.lower(), default)

    def read(self, n):
        chunk = self._body[self._pos : self._pos + n]
        self._pos += n
        return chunk


@pytest.fixture
def server(monkeypatch):
    """routes: (host, path) -> FakeResp. Records which IP each connection dialled."""
    routes: dict[tuple[str, str], FakeResp] = {}
    dialled: list[tuple[str, str]] = []

    class FakeConn:
        def __init__(self, host, ip, port, timeout):
            self.host, self.ip = host, ip
            dialled.append((host, ip))

        def request(self, method, path, headers):
            assert method == "GET" and headers["Accept-Encoding"] == "identity"
            self.path = path

        def getresponse(self):
            return routes[(self.host, self.path)]

        def close(self):
            pass

    monkeypatch.setattr(F, "_PinnedHTTP", FakeConn)
    monkeypatch.setattr(F, "_PinnedHTTPS", FakeConn)
    return routes, dialled


DNS = resolver({"jobs.test": [PUBLIC], "evil.test": ["192.168.0.1"], "other.test": ["8.8.8.8"]})


def test_fetch_dials_the_checked_ip_and_decodes(server):
    routes, dialled = server
    routes[("jobs.test", "/p?id=1")] = FakeResp(
        200, {"Content-Type": "text/html; charset=latin-1"}, "café".encode("latin-1")
    )
    got = F.fetch("https://jobs.test/p?id=1", resolver=DNS)
    assert (got.status, got.content_type, got.text, got.truncated) == (200, "text/html", "café", False)
    assert dialled == [("jobs.test", PUBLIC)]


def test_redirect_to_private_host_is_blocked(server):
    routes, _ = server
    routes[("jobs.test", "/r")] = FakeResp(302, {"Location": "http://evil.test/admin"})
    with pytest.raises(F.BlockedURL):
        F.fetch("https://jobs.test/r", resolver=DNS)


def test_redirect_to_internal_scheme_or_port_is_blocked(server):
    routes, _ = server
    routes[("jobs.test", "/r")] = FakeResp(301, {"Location": "http://jobs.test:6379/"})
    with pytest.raises(F.BlockedURL):
        F.fetch("https://jobs.test/r", resolver=DNS)


def test_relative_and_cross_host_redirects_are_followed(server):
    routes, dialled = server
    routes[("jobs.test", "/a")] = FakeResp(301, {"Location": "/b"})
    routes[("jobs.test", "/b")] = FakeResp(302, {"Location": "https://other.test/c"})
    routes[("other.test", "/c")] = FakeResp(200, {"Content-Type": "application/json"}, b"{}")
    got = F.fetch("https://jobs.test/a", resolver=DNS)
    assert got.url == "https://other.test/c" and got.text == "{}"
    assert [h for h, _ in dialled] == ["jobs.test", "jobs.test", "other.test"]


def test_redirect_loop_is_cut(server):
    routes, _ = server
    routes[("jobs.test", "/loop")] = FakeResp(302, {"Location": "/loop"})
    with pytest.raises(F.FetchError, match="too many redirects"):
        F.fetch("https://jobs.test/loop", resolver=DNS)


def test_non_2xx_is_an_error(server):
    routes, _ = server
    routes[("jobs.test", "/gone")] = FakeResp(404)
    with pytest.raises(F.FetchError, match="HTTP 404"):
        F.fetch("https://jobs.test/gone", resolver=DNS)


def test_body_is_capped(server, monkeypatch):
    monkeypatch.setattr(F, "MAX_BYTES", 1000)
    routes, _ = server
    routes[("jobs.test", "/big")] = FakeResp(200, {"Content-Type": "text/html"}, b"x" * 5000)
    got = F.fetch("https://jobs.test/big", resolver=DNS)
    assert len(got.text) == 1000 and got.truncated


def test_gzip_bomb_is_capped(server, monkeypatch):
    monkeypatch.setattr(F, "MAX_BYTES", 1000)
    routes, _ = server
    bomb = gzip.compress(b"\0" * 5_000_000)
    routes[("jobs.test", "/z")] = FakeResp(
        200, {"Content-Type": "text/html", "Content-Encoding": "gzip"}, bomb
    )
    got = F.fetch("https://jobs.test/z", resolver=DNS)
    assert len(got.text) == 1000 and got.truncated

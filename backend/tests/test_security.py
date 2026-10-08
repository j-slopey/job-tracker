"""LAN access: loopback is trusted, remote devices need the token cookie (from /login?token=...)."""

from __future__ import annotations

import os
import stat

import pytest
from fastapi.testclient import TestClient

from jobtracker import config
from jobtracker.app import create_app
from jobtracker.security import COOKIE, is_loopback, load_or_create_token

TOKEN = "t0k3n-for-tests"
BASE = "http://127.0.0.1:8765"
LAN_HOST = "http://10.0.0.42:8765"
JSON_POST = {"Origin": "http://10.0.0.42:8765", "Content-Type": "application/json"}


@pytest.fixture
def lan_app(tmp_path, monkeypatch):
    # Simulate LAN mode: the LAN name is allowlisted like config does when JOBTRACKER_HOST=0.0.0.0.
    monkeypatch.setattr(config, "ALLOWED_HOSTS", config.ALLOWED_HOSTS | {"10.0.0.42:8765"})
    monkeypatch.setattr(config, "ALLOWED_ORIGINS", config.ALLOWED_ORIGINS | {"http://10.0.0.42:8765"})
    reports = tmp_path / "reports"
    reports.mkdir()
    return create_app(
        db_path=tmp_path / "t.db",
        reports_dir=reports,
        static_dir=tmp_path / "nodist",
        access_token=TOKEN,
        tailored_dir=tmp_path / "tailored",
        poll_interval=None,
    )


def remote(app):
    return TestClient(app, base_url=LAN_HOST, client=("10.0.0.77", 50000))


def test_loopback_needs_no_token(lan_app):
    assert TestClient(lan_app, base_url=BASE, client=("127.0.0.1", 1)).get("/api/jobs").status_code == 200
    assert TestClient(lan_app, base_url=BASE, client=("::1", 1)).get("/api/jobs").status_code == 200


def test_remote_without_token_is_401(lan_app):
    c = remote(lan_app)
    assert c.get("/api/jobs").status_code == 401
    r = c.get("/jobs")
    assert r.status_code == 401 and "--link" in r.text
    assert c.post("/api/rescan", headers=JSON_POST, json={}).status_code == 401


def test_wrong_token_and_wrong_cookie_rejected(lan_app):
    c = remote(lan_app)
    assert c.get("/login?token=nope", follow_redirects=False).status_code == 403
    c.cookies.set(COOKIE, "nope")
    assert c.get("/api/jobs").status_code == 401


def test_login_sets_strict_httponly_cookie_then_access_works(lan_app):
    c = remote(lan_app)
    r = c.get(f"/login?token={TOKEN}", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    sc = r.headers["set-cookie"].lower()
    assert "httponly" in sc and "samesite=strict" in sc
    assert c.get("/api/jobs").status_code == 200
    assert c.post("/api/rescan", headers=JSON_POST, json={}).status_code == 200
    # token holders still can't skip the origin/content-type checks
    assert (
        c.post(
            "/api/rescan", headers={"Origin": "https://evil.com", "Content-Type": "application/json"}, json={}
        ).status_code
        == 403
    )


def test_unknown_host_rejected_even_with_token(lan_app):
    c = TestClient(lan_app, base_url="http://evil.example:8765", client=("10.0.0.77", 1))
    assert c.get(f"/login?token={TOKEN}", follow_redirects=False).status_code == 403


def test_is_loopback():
    assert is_loopback("127.0.0.1") and is_loopback("::1") and is_loopback("::ffff:127.0.0.1")
    assert not is_loopback("10.0.0.77") and not is_loopback("testclient") and not is_loopback(None)


def test_token_file_created_owner_only_and_stable(tmp_path):
    p = tmp_path / "data" / "access_token"
    t1 = load_or_create_token(p)
    assert len(t1) >= 40 and load_or_create_token(p) == t1
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o600

"""HTTP-layer tests. The parser is faked except in the single end-to-end test."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jobtracker.app import create_app
from jobtracker.ingest import parse
from jobtracker.models import JobRow

FIXTURES = Path(__file__).parent / "fixtures"
BASE = "http://127.0.0.1:8765"  # a production-allowed Host; config has no test-only hosts
LOOPBACK = ("127.0.0.1", 50000)  # requests from this machine need no access token
LOCAL = {"Origin": "http://localhost:5173", "Content-Type": "application/json"}

JOB_KEYS = {
    "source",
    "has_posting_text",
    "id",
    "job_key",
    "url",
    "company",
    "title",
    "where",
    "pay",
    "labels",
    "verdict",
    "appeal",
    "note",
    "date_found",
    "last_seen",
    "sections",
    "report_count",
    "stage",
    "notes",
    "stage_updated_at",
    "resume",
}


def _row(url, section="S", source="table", **kw):
    return JobRow(
        company=kw.pop("company", "Co"),
        title=kw.pop("title", "T"),
        url=url,
        section=section,
        source=source,
        **kw,
    )


@pytest.fixture
def env(tmp_path, monkeypatch):
    """(reports_dir, fake, make_client): fake maps report text -> list[JobRow]."""
    reports = tmp_path / "reports"
    reports.mkdir()
    fake: dict[str, list[JobRow]] = {}
    monkeypatch.setattr(parse, "parse_report", lambda text: (fake[text.strip()], []))

    def make_client(**kw):
        app = create_app(
            db_path=tmp_path / "t.db",
            reports_dir=reports,
            static_dir=kw.pop("static_dir", tmp_path / "no-dist"),
            tailored_dir=tmp_path / "tailored",
            poll_interval=None,
        )
        return TestClient(app, base_url=BASE, client=LOOPBACK)

    return reports, fake, make_client


def test_health(env):
    _, _, make_client = env
    with make_client() as c:
        r = c.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"ok": True}


def test_reports_order_and_counts(env):
    reports, fake, make_client = env
    (reports / "report_2026-10-02.md").write_text("A")
    (reports / "report_2026-10-06_midweek.md").write_text("M")
    (reports / "report_2026-10-06.md").write_text("B")
    (reports / "notes.md").write_text("ignored")
    (reports / "report_2026-10-06.md.bak").write_text("ignored")
    fake["A"] = [_row("https://x.com/1"), _row("https://x.com/2")]
    fake["B"] = [_row("https://x.com/1"), _row("https://x.com/1", section="Other"), _row("https://x.com/3")]
    fake["M"] = [_row("https://x.com/4")]
    with make_client() as c:
        data = c.get("/api/reports").json()
    assert [(d["filename"], d["kind"], d["report_date"]) for d in data] == [
        ("report_2026-10-06.md", "weekly", "2026-10-06"),
        ("report_2026-10-06_midweek.md", "midweek", "2026-10-06"),
        ("report_2026-10-02.md", "weekly", "2026-10-02"),
    ]
    assert [d["job_count"] for d in data] == [2, 1, 2]  # distinct jobs, not sightings
    assert data[0]["size_bytes"] == 1
    assert set(data[0]) == {"filename", "report_date", "kind", "size_bytes", "job_count"}


def test_reports_listed_before_ingest_with_zero_count(env):
    reports, fake, make_client = env
    (reports / "report_2026-10-02.md").write_text("A")
    fake["A"] = [_row("https://x.com/1")]
    with make_client() as c:
        (reports / "report_2026-10-09.md").write_text("C")  # appears after startup ingest
        data = c.get("/api/reports").json()
    assert [(d["filename"], d["job_count"]) for d in data] == [
        ("report_2026-10-09.md", 0),
        ("report_2026-10-02.md", 1),
    ]


def test_get_report_renders_and_echoes_source(env):
    reports, fake, make_client = env
    src = "# Title\n\n| a | b |\n|---|---|\n| 1 | 2 |\n"
    (reports / "report_2026-10-06.md").write_text(src)
    fake[src.strip()] = []
    with make_client() as c:
        r = c.get("/api/reports/report_2026-10-06.md")
    assert r.status_code == 200
    body = r.json()
    assert body["filename"] == "report_2026-10-06.md"
    assert body["report_date"] == "2026-10-06"
    assert body["kind"] == "weekly"
    assert "<table>" in body["html"]
    assert body["markdown"] == src


def test_get_report_midweek_kind(env):
    reports, fake, make_client = env
    (reports / "report_2026-10-06_midweek.md").write_text("x")
    fake["x"] = []
    with make_client() as c:
        body = c.get("/api/reports/report_2026-10-06_midweek.md").json()
    assert body["kind"] == "midweek"


@pytest.mark.parametrize(
    "name",
    [
        "../etc/passwd",
        "..%2Fetc%2Fpasswd",
        "report_2026-10-06.md.bak",
        "x.md",
        "report_2026-10-07.md",  # valid name, but no such file
        "report_2026-10-06.md%0A",
        "%2e%2e%2freport_2026-10-06.md",
    ],
)
def test_get_report_rejects_bad_names(env, name):
    reports, fake, make_client = env
    (reports / "report_2026-10-06.md").write_text("A")
    fake["A"] = []
    with make_client() as c:
        r = c.get(f"/api/reports/{name}")
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/json")


def test_jobs_shape_sort_sections_and_report_count(env):
    reports, fake, make_client = env
    (reports / "report_2026-10-02.md").write_text("A")
    (reports / "report_2026-10-06.md").write_text("B")
    fake["A"] = [
        _row("https://x.com/old", company="Old", verdict="Strong", appeal=9),
        _row("https://x.com/both", company="Both", section="Colorado", verdict="Good", appeal=5),
        _row("https://x.com/both", company="Both", section="Remote", verdict="Good", appeal=5),
    ]
    fake["B"] = [
        _row("https://x.com/both", company="Both", section="Football", verdict="Good", appeal=5),
        _row("https://x.com/n-null", company="NullV", verdict=None),
        _row("https://x.com/reach", company="Reach", verdict="Reach", appeal=9),
        _row("https://x.com/good-lo", company="GoodLo", verdict="Good", appeal=3),
        _row("https://x.com/good-hi", company="GoodHi", verdict="Good", appeal=8),
        _row("https://x.com/good-na", company="GoodNA", verdict="Good", appeal=None),
        _row(
            "https://x.com/strong",
            company="Strong",
            verdict="Strong",
            appeal=1,
            where="Lincoln, NE",
            pay="$1",
            note="n",
            labels=("below floor", "defense"),
        ),
    ]
    with make_client() as c:
        jobs = c.get("/api/jobs").json()["jobs"]
    assert all(set(j) == JOB_KEYS for j in jobs)
    # date_found DESC first; the 10-02 jobs come last; ties by verdict rank then appeal DESC NULLS LAST
    assert [j["company"] for j in jobs] == [
        "Strong",
        "GoodHi",
        "GoodLo",
        "GoodNA",
        "Reach",
        "NullV",
        "Old",  # 10-02: Strong
        "Both",  # 10-02: Good
    ]
    by = {j["company"]: j for j in jobs}
    assert by["Strong"]["labels"] == ["below floor", "defense"]
    assert by["Strong"]["where"] == "Lincoln, NE"
    assert by["Strong"]["pay"] == "$1" and by["Strong"]["note"] == "n"
    assert by["GoodHi"]["labels"] == []
    assert by["Both"]["date_found"] == "2026-10-02" and by["Both"]["last_seen"] == "2026-10-06"
    assert by["Both"]["report_count"] == 2
    assert by["Both"]["sections"] == ["Football"]  # newest report only
    assert by["Old"]["report_count"] == 1 and by["Old"]["sections"] == ["S"]
    assert by["Old"]["last_seen"] == "2026-10-02"


def test_jobs_sections_midweek_beats_weekly_on_same_date(env):
    reports, fake, make_client = env
    (reports / "report_2026-10-06.md").write_text("W")
    (reports / "report_2026-10-06_midweek.md").write_text("M")
    fake["W"] = [_row("https://x.com/1", section="Weekly sec")]
    fake["M"] = [_row("https://x.com/1", section="Mid A"), _row("https://x.com/1", section="Mid B")]
    with make_client() as c:
        (job,) = c.get("/api/jobs").json()["jobs"]
    assert job["sections"] == ["Mid A", "Mid B"]
    assert job["report_count"] == 2


def test_rescan_ok_then_idempotent(env):
    reports, fake, make_client = env
    with make_client() as c:  # empty startup ingest
        (reports / "report_2026-10-06.md").write_text("B")
        fake["B"] = [_row("https://x.com/1"), _row("https://x.com/2")]
        r = c.post("/api/rescan", headers=LOCAL, json={})
        assert r.status_code == 200
        body = r.json()
        assert set(body) == {"imported", "skipped", "jobs_total", "warnings"}
        assert body["imported"] == ["report_2026-10-06.md"]
        assert body["jobs_total"] == 2
        again = c.post("/api/rescan", headers=LOCAL, json={}).json()
        assert again["imported"] == []
        assert again["skipped"] == ["report_2026-10-06.md"]
        assert again["jobs_total"] == 2


def test_rescan_security_guards(env):
    _, _, make_client = env
    with make_client() as c:
        assert c.post("/api/rescan", headers={"Content-Type": "application/json"}, json={}).status_code == 403
        evil = {"Origin": "https://evil.com", "Content-Type": "application/json"}
        assert c.post("/api/rescan", headers=evil, json={}).status_code == 403
        text = {"Origin": "http://localhost:5173", "Content-Type": "text/plain"}
        assert c.post("/api/rescan", headers=text, content="{}").status_code == 403
        assert c.get("/api/health", headers={"Host": "evil.com"}).status_code == 403
        assert c.get("/api/health").status_code == 200


def test_startup_ingest_failure_does_not_crash(env, monkeypatch):
    reports, _, make_client = env
    (reports / "report_2026-10-06.md").write_text("B")

    def boom(text):
        raise RuntimeError("parser exploded")

    monkeypatch.setattr(parse, "parse_report", boom)
    with make_client() as c:
        assert c.get("/api/health").status_code == 200
        assert c.get("/api/jobs").json() == {"jobs": []}
        assert [d["job_count"] for d in c.get("/api/reports").json()] == [0]


def test_spa_fallback_and_api_404(env, tmp_path):
    _, _, make_client = env
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>SPA</html>")
    (dist / "assets" / "app.js").write_text("console.log(1)")
    (tmp_path / "secret.txt").write_text("secret")
    with make_client(static_dir=dist) as c:
        assert c.get("/").text == "<html>SPA</html>"
        r = c.get("/jobs")
        assert r.status_code == 200 and r.text == "<html>SPA</html>"
        assert c.get("/assets/app.js").text == "console.log(1)"
        # traversal never leaks files outside static_dir
        assert "secret" not in c.get("/..%2Fsecret.txt").text
        assert "secret" not in c.get("/%2e%2e/secret.txt").text
        r = c.get("/api/nope")
        assert r.status_code == 404
        assert r.headers["content-type"].startswith("application/json")
        assert "SPA" not in r.text
        r = c.get("/api/reports/a/b")
        assert r.status_code == 404 and r.headers["content-type"].startswith("application/json")
        assert c.get("/api").status_code == 404


def test_spa_picks_up_frontend_built_after_startup(env, tmp_path):
    _, _, make_client = env
    dist = tmp_path / "late-dist"
    with make_client(static_dir=dist) as c:
        r = c.get("/")
        assert r.status_code == 200
        assert r.text == "frontend not built: run npm run build in frontend/"
        assert c.get("/jobs").status_code == 404
        dist.mkdir()
        (dist / "index.html").write_text("<html>NOW</html>")
        assert c.get("/").text == "<html>NOW</html>"
        assert c.get("/jobs").text == "<html>NOW</html>"


def test_end_to_end_real_parser_on_fixtures(tmp_path):
    reports = tmp_path / "reports"
    reports.mkdir()
    for f in FIXTURES.glob("report_*.md"):
        shutil.copy(f, reports / f.name)
    app = create_app(
        db_path=tmp_path / "e2e.db",
        reports_dir=reports,
        static_dir=tmp_path / "nodist",
        tailored_dir=tmp_path / "tailored",
        poll_interval=None,
    )
    with TestClient(app, base_url=BASE, client=LOOPBACK) as c:
        res = c.post("/api/rescan", headers=LOCAL, json={}).json()
        # startup ingest already imported both, so the explicit rescan is a no-op
        assert res["imported"] == []
        assert sorted(res["skipped"]) == ["report_2026-10-02.md", "report_2026-10-06.md"]
        assert 100 <= res["jobs_total"] <= 132, res["jobs_total"]
        jobs = c.get("/api/jobs").json()["jobs"]
        assert len(jobs) == res["jobs_total"]
        assert all(set(j) == JOB_KEYS for j in jobs)
        reps = {r["filename"]: r for r in c.get("/api/reports").json()}
        assert all(r["job_count"] > 0 for r in reps.values())
        both = [j for j in jobs if j["report_count"] == 2]
        assert both, "expected at least one job present in both fixture reports"
        for j in both:
            assert (j["date_found"], j["last_seen"]) == ("2026-10-02", "2026-10-06"), j["job_key"]
        for j in jobs:
            assert j["sections"], j["job_key"]
        print("e2e jobs_total =", res["jobs_total"], "seen in both =", len(both))

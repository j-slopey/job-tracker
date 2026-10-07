"""Tests for the owner-written modules: keys + load (parser is faked here)."""

from __future__ import annotations

import json

import pytest

from jobtracker import db
from jobtracker.ingest import load, parse
from jobtracker.ingest.keys import job_key, normalize_url
from jobtracker.models import JobRow


def test_normalize_url_drops_tracking_and_dup_gh_jid():
    assert (
        normalize_url("http://www.Boards.Greenhouse.io/relativity/jobs/8819367002/?gh_jid=8819367002")
        == "https://boards.greenhouse.io/relativity/jobs/8819367002"
    )
    assert normalize_url("https://x.com/a/?utm_source=li&id=3#frag") == "https://x.com/a?id=3"
    assert normalize_url("https://x.com/job?gh_jid=5") == "https://x.com/job?gh_jid=5"


def test_job_key_without_url():
    assert job_key(None, "Acme, Inc.", "SWE I") == "nourl:acme inc|swe i"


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
    reports = tmp_path / "reports"
    reports.mkdir()
    conn = db.connect(tmp_path / "t.db")
    fake: dict[str, list[JobRow]] = {}
    monkeypatch.setattr(parse, "parse_report", lambda text: (fake[text.strip()], []))
    return reports, conn, fake


def test_ingest_dedupes_and_tracks_dates(env):
    reports, conn, fake = env
    (reports / "report_2026-10-02.md").write_text("A")
    (reports / "report_2026-10-06.md").write_text("B")
    (reports / "notes.md").write_text("ignored")
    fake["A"] = [
        _row("https://x.com/1", verdict="Good", note="old"),
        _row("https://x.com/1", section="Colorado", verdict="Good"),
    ]
    fake["B"] = [
        _row("https://x.com/1/?utm_source=z", verdict="Strong", note="new", appeal=3),
        _row("https://x.com/2", source="card", verdict="Reach"),
    ]
    res = load.ingest_all(conn, reports)
    assert res["imported"] == ["report_2026-10-02.md", "report_2026-10-06.md"]
    assert res["jobs_total"] == 2
    j1 = conn.execute("SELECT * FROM job WHERE job_key='https://x.com/1'").fetchone()
    assert (j1["date_found"], j1["last_seen"], j1["verdict"], j1["note"], j1["appeal"]) == (
        "2026-10-02",
        "2026-10-06",
        "Strong",
        "new",
        3,
    )
    assert conn.execute("SELECT COUNT(*) FROM job_sighting WHERE job_id=?", (j1["id"],)).fetchone()[0] == 3


def test_reingest_is_noop_and_preserves_user_data(env):
    reports, conn, fake = env
    (reports / "report_2026-10-02.md").write_text("A")
    fake["A"] = [_row("https://x.com/1")]
    load.ingest_all(conn, reports)
    conn.execute("INSERT INTO job_user(job_id, status) SELECT id, 'applied' FROM job")
    conn.commit()
    res = load.ingest_all(conn, reports)
    assert res["imported"] == [] and res["skipped"] == ["report_2026-10-02.md"]
    # changed file is re-imported, user status survives
    (reports / "report_2026-10-02.md").write_text("A2")
    fake["A2"] = [_row("https://x.com/1", note="edited")]
    load.ingest_all(conn, reports)
    assert conn.execute("SELECT status FROM job_user").fetchone()[0] == "applied"
    assert conn.execute("SELECT note FROM job").fetchone()[0] == "edited"


def test_table_row_beats_card_within_report(env):
    reports, conn, fake = env
    (reports / "report_2026-10-06.md").write_text("A")
    fake["A"] = [
        _row("https://x.com/1", source="card", note="card note", pay="$1"),
        _row("https://x.com/1", section="Tbl", source="table", note="table note"),
    ]
    load.ingest_all(conn, reports)
    j = conn.execute("SELECT note, pay FROM job").fetchone()
    assert (j["note"], j["pay"]) == ("table note", "$1")
    raw = json.loads(conn.execute("SELECT raw_row FROM job_sighting LIMIT 1").fetchone()[0])
    assert raw["display"]["note"] == "table note"


def test_truncated_table_cell_does_not_overwrite_full_card_value(env):
    reports, conn, fake = env
    (reports / "report_2026-10-06.md").write_text("A")
    fake["A"] = [
        _row("https://x.com/1", source="card", where="South San Francisco, California, United States"),
        _row("https://x.com/1", section="Tbl", source="table", where="South San Francisco, Califor"),
    ]
    load.ingest_all(conn, reports)
    assert conn.execute("SELECT where_ FROM job").fetchone()[0].endswith("United States")

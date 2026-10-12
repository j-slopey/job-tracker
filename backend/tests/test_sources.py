"""Tests for ReportDirSource (sidecar-first report parsing) and its use by ingest_all."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from jobtracker import db
from jobtracker.ingest import load, parse
from jobtracker.ingest.sources import ReportDirSource

FIXTURES = Path(__file__).parent / "fixtures" / "sidecar"
DATE = "2026-10-13"
MD = f"report_{DATE}.md"
SIDE = f"report_{DATE}.json"


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _entry(**kw) -> dict:
    base = {
        "company": "Co",
        "title": "T",
        "url": "https://x.com/1",
        "section": "S",
        "source": "table",
        "where": "",
        "pay": "",
        "labels": [],
        "verdict": None,
        "appeal": None,
        "fit": "",
        "note": "",
        "resume": None,
        "status": "new",
    }
    base.update(kw)
    return base


def _write_report(d: Path, date: str, jobs: list[dict] | None, md: str = "# Job Report\n") -> None:
    (d / f"report_{date}.md").write_text(md, encoding="utf-8")
    if jobs is not None:
        doc = {"schema_version": 1, "report_date": date, "kind": "weekly", "jobs": jobs}
        (d / f"report_{date}.json").write_text(json.dumps(doc), encoding="utf-8")


@pytest.fixture
def rdir(tmp_path) -> Path:
    d = tmp_path / "reports"
    d.mkdir()
    return d


@pytest.fixture
def full_dir(rdir) -> Path:
    """The authored fixture pair: .md (truncated-style) + .json (full values)."""
    shutil.copy(FIXTURES / MD, rdir / MD)
    shutil.copy(FIXTURES / SIDE, rdir / SIDE)
    return rdir


@pytest.fixture
def conn(tmp_path):
    return db.connect(tmp_path / "t.db")


def _only(d: Path):
    (rf,) = ReportDirSource(d).list_reports()
    return rf


# --- listing -------------------------------------------------------------------------------------


def test_list_reports_order_sidecar_and_orphans(rdir):
    for name in (
        "report_2026-10-13_midweek.md",
        "report_2026-10-13.md",
        "report_2026-10-13.json",
        "report_2026-10-06.md",
        "report_2026-10-20.json",  # orphan sidecar: no .md, ignored
        "notes.md",
        "notes.json",
    ):
        (rdir / name).write_text("{}")
    (rdir / "report_2026-10-27.json").mkdir()  # a directory is never a sidecar
    (rdir / "report_2026-10-27.md").write_text("x")
    got = [(rf.path.name, rf.report_date, rf.kind, rf.sidecar and rf.sidecar.name) for rf in _list(rdir)]
    assert got == [
        ("report_2026-10-06.md", "2026-10-06", "weekly", None),
        ("report_2026-10-13.md", "2026-10-13", "weekly", "report_2026-10-13.json"),
        ("report_2026-10-13_midweek.md", "2026-10-13", "midweek", None),
        ("report_2026-10-27.md", "2026-10-27", "weekly", None),
    ]


def _list(d: Path):
    return ReportDirSource(d).list_reports()


def test_list_reports_missing_dir(tmp_path):
    assert ReportDirSource(tmp_path / "nope").list_reports() == []


def test_list_report_files_keeps_tuple_shape(full_dir):
    assert load.list_report_files(full_dir) == [(full_dir / MD, DATE, "weekly")]


# --- fingerprint ---------------------------------------------------------------------------------


def test_fingerprint_md_only_is_plain_sha256(rdir):
    (rdir / MD).write_bytes(b"# hello\n")
    assert ReportDirSource(rdir).fingerprint(_only(rdir)) == _sha(b"# hello\n")


def test_fingerprint_with_sidecar_and_changes(rdir):
    src = ReportDirSource(rdir)
    (rdir / MD).write_bytes(b"md")
    plain = src.fingerprint(_only(rdir))
    (rdir / SIDE).write_bytes(b"{}")
    with_side = src.fingerprint(_only(rdir))
    assert with_side == _sha(b"md\0sidecar\0{}")
    assert with_side != plain
    (rdir / SIDE).write_bytes(b'{"a":1}')
    assert src.fingerprint(_only(rdir)) not in (plain, with_side)
    (rdir / SIDE).unlink()
    assert src.fingerprint(_only(rdir)) == plain
    (rdir / MD).write_bytes(b"md2")
    assert src.fingerprint(_only(rdir)) != plain


# --- parse: sidecar ------------------------------------------------------------------------------


def test_parse_sidecar_full_values(full_dir):
    rows, warnings = ReportDirSource(full_dir).parse(_only(full_dir))
    assert warnings == []
    acme, globex = rows
    assert acme.where is not None and len(acme.where) > 80
    assert acme.source == "card" and acme.verdict == "Strong" and acme.appeal == 5
    assert acme.labels == ("remote ok",) and acme.pay == "$120,000 - $140,000"
    assert acme.note and acme.note.endswith("lead with the testbed.")
    assert acme.raw == {
        "fit": "Matches the ROS2 work.",
        "gap": acme.note,
        "resume": "resume-robo",
        "status": "new",
        "format": "json",
    }
    assert globex.raw["status"] == "still_open" and globex.raw["resume"] == "" and globex.raw["fit"] == ""


def test_sidecar_wins_over_markdown_even_when_md_would_fail(rdir, monkeypatch):
    _write_report(rdir, DATE, [_entry()], md="anything")

    def boom(text):
        raise AssertionError("markdown parser must not run")

    monkeypatch.setattr(parse, "parse_report", boom)
    rows, warnings = ReportDirSource(rdir).parse(_only(rdir))
    assert [r.company for r in rows] == ["Co"] and warnings == []


def test_entry_normalisation(rdir):
    jobs = [
        _entry(company="  Acme ", title=" SWE ", url="", where="  ", pay=" $1 ", note=" n ", source="weird"),
        _entry(verdict="strong", appeal="7", labels=["a", "", "  b ", 3], source="card"),
        _entry(verdict="Excellent", appeal=True),
        _entry(appeal="x7", labels="notalist", verdict=None),
        _entry(appeal=4.5),
        _entry(company="", title="T"),
        _entry(company="C", title="  "),
        "not a dict",
        _entry(extra_unknown_key=1),
    ]
    _write_report(rdir, DATE, jobs)
    rows, warnings = ReportDirSource(rdir).parse(_only(rdir))
    a, b, c, d, e, f = rows
    assert (a.company, a.title, a.url, a.where, a.pay, a.note, a.source) == (
        "Acme",
        "SWE",
        None,
        None,
        "$1",
        "n",
        "table",
    )
    assert (b.verdict, b.appeal, b.labels, b.source) == ("Strong", 7, ("a", "b"), "card")
    assert (c.verdict, c.appeal) == (None, None)
    assert (d.appeal, d.labels) == (None, ())
    assert e.appeal is None
    assert f.company == "Co"
    assert len(warnings) == 3
    assert any("jobs[5]" in w for w in warnings)
    assert any("jobs[6]" in w for w in warnings)
    assert any("jobs[7]" in w and "not an object" in w for w in warnings)
    assert all(w.startswith(SIDE + ": ") for w in warnings)


def test_report_date_mismatch_warns_but_uses_sidecar(rdir):
    doc = {"schema_version": 1, "report_date": "2026-10-06", "jobs": [_entry()]}
    (rdir / MD).write_text("# r\n")
    (rdir / SIDE).write_text(json.dumps(doc))
    rows, warnings = ReportDirSource(rdir).parse(_only(rdir))
    assert len(rows) == 1
    assert len(warnings) == 1 and warnings[0].startswith(SIDE) and "2026-10-06" in warnings[0]


# --- parse: fallback -----------------------------------------------------------------------------


def _md_rows(full_dir):
    return parse.parse_report((FIXTURES / MD).read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("sidecar_text", "reason"),
    [
        ('{"schema_version": 1, "jobs": [ {"company": ', "invalid JSON"),
        ((FIXTURES / "schema_v2.json").read_text(encoding="utf-8"), "unsupported schema_version 2"),
        ("[1, 2]", "not a JSON object"),
        ('{"schema_version": 1, "jobs": {"a": 1}}', "'jobs' is not a list"),
        ('{"jobs": []}', "unsupported schema_version None"),
        ('{"schema_version": true, "jobs": []}', "unsupported schema_version True"),
    ],
)
def test_invalid_sidecar_falls_back_to_markdown(full_dir, sidecar_text, reason):
    (full_dir / SIDE).write_text(sidecar_text, encoding="utf-8")
    rows, warnings = ReportDirSource(full_dir).parse(_only(full_dir))
    md_rows, md_warnings = _md_rows(full_dir)
    assert rows == md_rows and len(rows) == 2
    assert warnings[0].startswith(f"{SIDE}: {reason}") and warnings[0].endswith("; used the markdown instead")
    assert warnings[1:] == md_warnings
    assert all(r.raw.get("format") != "json" for r in rows)


def test_non_utf8_sidecar_falls_back(full_dir):
    (full_dir / SIDE).write_bytes(b"\xff\xfe\x00bad")
    rows, warnings = ReportDirSource(full_dir).parse(_only(full_dir))
    assert len(rows) == 2 and "used the markdown instead" in warnings[0]


# --- ingest_all ----------------------------------------------------------------------------------


def test_ingest_uses_sidecar_full_values(full_dir, conn):
    res = load.ingest_all(conn, full_dir)
    assert res["imported"] == [MD] and res["warnings"] == []
    row = conn.execute("SELECT * FROM job WHERE company='Acme Robotics'").fetchone()
    assert len(row["where_"]) > 80 and row["where_"].endswith("customer sites")
    assert conn.execute("SELECT sha256 FROM report").fetchone()[0] == ReportDirSource(full_dir).fingerprint(
        _only(full_dir)
    )
    assert load.ingest_all(conn, full_dir)["skipped"] == [MD]


def test_ingest_md_only_unchanged(rdir, conn):
    shutil.copy(FIXTURES / MD, rdir / MD)
    res = load.ingest_all(conn, rdir)
    assert res["imported"] == [MD] and res["jobs_total"] == 2 and res["warnings"] == []
    assert conn.execute("SELECT sha256 FROM report").fetchone()[0] == _sha((rdir / MD).read_bytes())
    row = conn.execute("SELECT * FROM job WHERE company='Acme Robotics'").fetchone()
    assert row["where_"] == "Boulder, CO"


def test_adding_sidecar_later_reimports(rdir, conn):
    shutil.copy(FIXTURES / MD, rdir / MD)
    load.ingest_all(conn, rdir)
    assert load.ingest_all(conn, rdir)["skipped"] == [MD]
    shutil.copy(FIXTURES / SIDE, rdir / SIDE)
    res = load.ingest_all(conn, rdir)
    assert res["imported"] == [MD] and res["skipped"] == []
    row = conn.execute("SELECT * FROM job WHERE company='Acme Robotics'").fetchone()
    assert len(row["where_"]) > 80
    assert conn.execute("SELECT COUNT(*) FROM report").fetchone()[0] == 1
    (rdir / SIDE).unlink()  # removal re-imports too, back to markdown values
    assert load.ingest_all(conn, rdir)["imported"] == [MD]
    row = conn.execute("SELECT * FROM job WHERE company='Acme Robotics'").fetchone()
    assert row["where_"] == "Boulder, CO"


@pytest.mark.parametrize("which", ["malformed", "schema_v2"])
def test_ingest_bad_sidecar_warns_and_uses_markdown(full_dir, conn, which):
    text = (
        '{"schema_version": 1, "jobs": [ {"company": '
        if which == "malformed"
        else (FIXTURES / "schema_v2.json").read_text(encoding="utf-8")
    )
    (full_dir / SIDE).write_text(text, encoding="utf-8")
    res = load.ingest_all(conn, full_dir)
    assert res["imported"] == [MD] and res["jobs_total"] == 2
    assert len(res["warnings"]) == 1
    w = res["warnings"][0]
    assert w.startswith(f"{SIDE}: ") and w.endswith("; used the markdown instead")
    assert conn.execute("SELECT where_ FROM job WHERE company='Acme Robotics'").fetchone()[0] == "Boulder, CO"


def test_still_open_counts_as_sighting(rdir, conn):
    _write_report(
        rdir,
        "2026-10-06",
        [_entry(company="Globex", title="Data Analyst", url="https://globex.example/jobs/7")],
    )
    shutil.copy(FIXTURES / MD, rdir / MD)
    shutil.copy(FIXTURES / SIDE, rdir / SIDE)  # lists Globex again with status still_open
    res = load.ingest_all(conn, rdir)
    assert res["imported"] == ["report_2026-10-06.md", MD]
    j = conn.execute("SELECT * FROM job WHERE company='Globex'").fetchone()
    assert (j["date_found"], j["last_seen"]) == ("2026-10-06", DATE)
    assert conn.execute("SELECT COUNT(*) FROM job_sighting WHERE job_id=?", (j["id"],)).fetchone()[0] == 2
    sighting = conn.execute(
        "SELECT s.raw_row FROM job_sighting s JOIN report r ON r.id=s.report_id "
        "WHERE s.job_id=? AND r.report_date=?",
        (j["id"], DATE),
    ).fetchone()[0]
    assert json.loads(sighting)["raw"][0]["status"] == "still_open"

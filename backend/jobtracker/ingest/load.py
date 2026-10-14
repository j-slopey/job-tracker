"""Idempotent ingest: report files -> report/job/job_sighting rows.

Rules:
- A file is (re)imported when its sha256 differs from the stored one; its old sightings are replaced.
- A job's display fields come from its newest sighting (latest report_date; within one report a
  'table' row wins over a 'card', and a later row wins over an earlier one).
- date_found / last_seen are recomputed from sightings, so ingest order never matters.
- job_user is never touched.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from ..models import JobRow
from .keys import job_key
from .sources import ReportDirSource, ReportFile, ReportSource


def list_report_files(reports_dir: Path) -> list[tuple[Path, str, str]]:
    """[(path, report_date, kind)] sorted oldest first (the .md files; sidecars are found by the source)."""
    return [(rf.path, rf.report_date, rf.kind) for rf in ReportDirSource(reports_dir).list_reports()]


def _fuller(newer: str | None, older: str | None) -> str | None:
    """Prefer the newer value, unless it is a truncated prefix of the older one.

    Report tables cut cells at ~28 chars while pick cards carry the full text, so a table row must not
    overwrite 'South San Francisco, California, ...' with 'South San Francisco, Califor'.
    """
    if not newer:
        return older
    if older and len(older) > len(newer) and older.startswith(newer.rstrip()):
        return older
    return newer


def _merge_rows(rows: list[JobRow]) -> dict[str, tuple[JobRow, set[tuple[str, str]], list[dict]]]:
    """Collapse one report's rows by job_key -> (display row, {(section, source)}, raw rows)."""
    merged: dict[str, tuple[JobRow, set[tuple[str, str]], list[dict]]] = {}
    for r in rows:
        k = job_key(r.url, r.company, r.title)
        if k not in merged:
            merged[k] = (r, {(r.section, r.source)}, [r.raw])
            continue
        best, secs, raws = merged[k]
        secs.add((r.section, r.source))
        raws.append(r.raw)
        if not (best.source == "table" and r.source == "card"):
            # Fill fields the newer row lacks from the older one (cards carry no appeal in 10-02, etc.)
            best = JobRow(
                company=r.company or best.company,
                title=r.title or best.title,
                url=r.url or best.url,
                section=r.section,
                source=r.source,
                where=_fuller(r.where, best.where),
                pay=_fuller(r.pay, best.pay),
                labels=r.labels or best.labels,
                verdict=r.verdict or best.verdict,
                appeal=r.appeal if r.appeal is not None else best.appeal,
                note=_fuller(r.note, best.note),
                raw=r.raw,
            )
        merged[k] = (best, secs, raws)
    return merged


def _import_file(
    conn: sqlite3.Connection, reports: ReportSource, rf: ReportFile, digest: str, warnings: list[str]
) -> None:
    path, report_date, kind = rf.path, rf.report_date, rf.kind
    rows, warns = reports.parse(rf)
    # Sidecar warnings already name their .json file; markdown parser warnings are prefixed here.
    sidecar_prefix = f"{rf.sidecar.name}: " if rf.sidecar else None
    warnings.extend(
        w if sidecar_prefix and w.startswith(sidecar_prefix) else f"{path.name}: {w}" for w in warns
    )
    now = datetime.now(UTC).isoformat(timespec="seconds")
    conn.execute(
        """INSERT INTO report(filename, report_date, kind, sha256, imported_at) VALUES (?,?,?,?,?)
           ON CONFLICT(filename) DO UPDATE SET sha256=excluded.sha256, imported_at=excluded.imported_at,
           report_date=excluded.report_date, kind=excluded.kind""",
        (path.name, report_date, kind, digest, now),
    )
    report_id = conn.execute("SELECT id FROM report WHERE filename=?", (path.name,)).fetchone()["id"]
    conn.execute("DELETE FROM job_sighting WHERE report_id=?", (report_id,))
    for key, (row, secs, raws) in _merge_rows(rows).items():
        conn.execute(
            """INSERT INTO job(job_key, url, company, title, date_found, last_seen)
               VALUES (?,?,?,?,?,?) ON CONFLICT(job_key) DO NOTHING""",
            (key, row.url, row.company, row.title, report_date, report_date),
        )
        job_id = conn.execute("SELECT id FROM job WHERE job_key=?", (key,)).fetchone()["id"]
        for section, source in sorted(secs):
            conn.execute(
                "INSERT OR REPLACE INTO job_sighting(job_id, report_id, section, source, raw_row) "
                "VALUES (?,?,?,?,?)",
                (
                    job_id,
                    report_id,
                    section,
                    source,
                    json.dumps({"display": _row_json(row), "raw": raws}, ensure_ascii=False),
                ),
            )


def _row_json(r: JobRow) -> dict:
    return {
        "company": r.company,
        "title": r.title,
        "url": r.url,
        "where": r.where,
        "pay": r.pay,
        "labels": list(r.labels),
        "verdict": r.verdict,
        "appeal": r.appeal,
        "note": r.note,
    }


def _refresh_jobs(conn: sqlite3.Connection) -> None:
    """Recompute date range + display fields of every job from its sightings; drop orphan jobs."""
    conn.execute(
        "DELETE FROM job WHERE id NOT IN (SELECT job_id FROM job_sighting) "
        "AND id NOT IN (SELECT job_id FROM job_user) "
        "AND id NOT IN (SELECT job_id FROM resume_request)"
    )
    jobs = conn.execute(
        """SELECT j.id, MIN(r.report_date) AS first, MAX(r.report_date) AS last, j.added_on
           FROM job j JOIN job_sighting s ON s.job_id=j.id JOIN report r ON r.id=s.report_id GROUP BY j.id"""
    ).fetchall()
    for j in jobs:
        latest = conn.execute(
            """SELECT s.raw_row FROM job_sighting s JOIN report r ON r.id=s.report_id WHERE s.job_id=?
               ORDER BY r.report_date DESC, r.kind='midweek' DESC, s.source='table' DESC LIMIT 1""",
            (j["id"],),
        ).fetchone()
        d = json.loads(latest["raw_row"])["display"]
        conn.execute(
            """UPDATE job SET url=?, company=?, title=?, where_=?, pay=?, labels=?, verdict=?, appeal=?,
               note=?, date_found=?, last_seen=? WHERE id=?""",
            (
                d["url"],
                d["company"],
                d["title"],
                d["where"],
                d["pay"],
                json.dumps(d["labels"], ensure_ascii=False),
                d["verdict"],
                d["appeal"],
                d["note"],
                min(j["first"], j["added_on"]) if j["added_on"] else j["first"],  # manual jobs: day added
                max(j["last"], j["added_on"]) if j["added_on"] else j["last"],
                j["id"],
            ),
        )


def ingest_all(conn: sqlite3.Connection, reports_dir: Path) -> dict:
    """Import new/changed reports. Returns {"imported", "skipped", "jobs_total", "warnings"}."""
    imported, skipped, warnings = [], [], []
    source = ReportDirSource(reports_dir)
    with conn:  # one transaction
        for rf in source.list_reports():
            digest = source.fingerprint(rf)
            prev = conn.execute("SELECT sha256 FROM report WHERE filename=?", (rf.path.name,)).fetchone()
            if prev and prev["sha256"] == digest:
                skipped.append(rf.path.name)
                continue
            _import_file(conn, source, rf, digest, warnings)
            imported.append(rf.path.name)
        if imported:
            _refresh_jobs(conn)
    total = conn.execute("SELECT COUNT(*) AS n FROM job").fetchone()["n"]
    return {"imported": imported, "skipped": skipped, "jobs_total": total, "warnings": warnings}

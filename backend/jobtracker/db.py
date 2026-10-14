"""SQLite schema and connection. Ingest owns report/job/job_sighting; users own job_user."""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS report (
    id INTEGER PRIMARY KEY,
    filename TEXT NOT NULL UNIQUE,
    report_date TEXT NOT NULL,          -- YYYY-MM-DD
    kind TEXT NOT NULL,                 -- weekly | midweek
    sha256 TEXT NOT NULL,
    imported_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS job (
    id INTEGER PRIMARY KEY,
    job_key TEXT NOT NULL UNIQUE,
    url TEXT,
    company TEXT NOT NULL,
    title TEXT NOT NULL,
    where_ TEXT,
    pay TEXT,
    labels TEXT NOT NULL DEFAULT '[]',  -- JSON array
    verdict TEXT,
    appeal INTEGER,
    note TEXT,
    date_found TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'report', -- report | manual (added by URL in the app)
    added_on TEXT                       -- YYYY-MM-DD a manual job was added (kept when a report sights it)
);
CREATE TABLE IF NOT EXISTS job_sighting (
    job_id INTEGER NOT NULL REFERENCES job(id) ON DELETE CASCADE,
    report_id INTEGER NOT NULL REFERENCES report(id) ON DELETE CASCADE,
    section TEXT NOT NULL,
    source TEXT NOT NULL,
    raw_row TEXT NOT NULL,              -- JSON object
    PRIMARY KEY (job_id, report_id, section)
);
CREATE TABLE IF NOT EXISTS job_user (
    job_id INTEGER PRIMARY KEY REFERENCES job(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'found',  -- pipeline stage (API name: stage)
    notes TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS resume_request (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES job(id),
    kanban_task_id TEXT,
    idempotency_key TEXT NOT NULL UNIQUE,
    status_cache TEXT,                  -- queued | running | done | failed
    output_dir TEXT,                    -- folder name under the tailored root
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    kanban_status TEXT,
    summary TEXT,
    error TEXT,
    kind TEXT NOT NULL DEFAULT 'initial', -- initial | revision
    feedback TEXT,                      -- James's revision request (revision only)
    version_dir TEXT                    -- snapshot taken before this revision, e.g. v2
);
CREATE TABLE IF NOT EXISTS job_posting (    -- posting text captured by "Add job by URL"
    job_id INTEGER PRIMARY KEY REFERENCES job(id) ON DELETE CASCADE,
    text TEXT NOT NULL,
    fetched_at TEXT NOT NULL
);
"""

# Columns added after v1; ALTERed into databases created before them.
_ADDED_COLUMNS = {
    "job": ["source TEXT NOT NULL DEFAULT 'report'", "added_on TEXT"],
    "resume_request": [
        "kanban_status TEXT",
        "summary TEXT",
        "error TEXT",
        "kind TEXT NOT NULL DEFAULT 'initial'",
        "feedback TEXT",
        "version_dir TEXT",
    ],
}


def _migrate(conn: sqlite3.Connection) -> None:
    for table, cols in _ADDED_COLUMNS.items():
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for col in cols:
            if col.split()[0] not in have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col}")
    conn.commit()


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn

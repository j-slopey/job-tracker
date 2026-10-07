"""FastAPI app: JSON API (see docs/api.md) + static frontend with SPA fallback."""

from __future__ import annotations

import json
import logging
import re
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse

from . import config, db
from .ingest import load
from .render import render_markdown
from .security import LocalOnlyMiddleware, load_or_create_token


def token_path(db_path: Path) -> Path:
    """The LAN access token lives next to the DB (data/access_token, mode 0600)."""
    return db_path.parent / "access_token"


log = logging.getLogger("uvicorn.error")  # uvicorn configures this one, so INFO lines are visible

_JOBS_SQL = """
SELECT j.id, j.job_key, j.url, j.company, j.title, j.where_, j.pay, j.labels, j.verdict, j.appeal,
       j.note, j.date_found, j.last_seen,
       (SELECT COUNT(DISTINCT s.report_id) FROM job_sighting s WHERE s.job_id = j.id) AS report_count
FROM job j
ORDER BY j.date_found DESC,
         CASE j.verdict WHEN 'Strong' THEN 0 WHEN 'Good' THEN 1 WHEN 'Reach' THEN 2 ELSE 3 END,
         j.appeal IS NULL,
         j.appeal DESC,
         j.id
"""

_SECTIONS_SQL = """
SELECT s.job_id, r.report_date, r.kind, s.section
FROM job_sighting s JOIN report r ON r.id = s.report_id
"""

_NOT_BUILT = "frontend not built: run npm run build in frontend/"


def _newest_sections(rows) -> dict[int, list[str]]:
    """job_id -> sorted distinct sections from the job's newest report (midweek beats weekly)."""
    best: dict[int, tuple[tuple[str, bool], set[str]]] = {}
    for r in rows:
        rank = (r["report_date"], r["kind"] == "midweek")
        cur = best.get(r["job_id"])
        if cur is None or rank > cur[0]:
            best[r["job_id"]] = (rank, {r["section"]})
        elif rank == cur[0]:
            cur[1].add(r["section"])
    return {job_id: sorted(secs) for job_id, (_, secs) in best.items()}


def create_app(
    db_path: Path | None = None,
    reports_dir: Path | None = None,
    static_dir: Path | None = None,
    access_token: str | None = None,
) -> FastAPI:
    db_path = db_path if db_path is not None else config.db_path()
    reports_dir = reports_dir if reports_dir is not None else config.reports_dir()
    if static_dir is None:
        static_dir = Path(__file__).resolve().parents[2] / "frontend" / "dist"

    conn = db.connect(db_path)
    lock = threading.Lock()
    token = access_token if access_token is not None else load_or_create_token(token_path(db_path))

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            with lock:
                res = load.ingest_all(conn, reports_dir)
            log.info(
                "startup ingest: imported %d report(s), skipped %d, %d job(s) total",
                len(res["imported"]),
                len(res["skipped"]),
                res["jobs_total"],
            )
        except Exception:
            logging.exception("startup ingest failed; continuing without it")
        try:
            yield
        finally:
            with lock:
                conn.close()

    app = FastAPI(title="job-tracker", lifespan=lifespan)
    app.add_middleware(LocalOnlyMiddleware, token=token)
    app.state.conn = conn
    app.state.lock = lock
    app.state.reports_dir = reports_dir
    app.state.static_dir = static_dir

    @app.get("/api/health")
    def health() -> dict:
        return {"ok": True}

    @app.get("/api/reports")
    def list_reports() -> list[dict]:
        files = load.list_report_files(reports_dir)  # oldest first
        files.sort(key=lambda t: t[2] == "midweek")  # weekly before midweek...
        files.sort(key=lambda t: t[1], reverse=True)  # ...within newest-first dates (stable sort)
        with lock:
            counts = {
                r["filename"]: r["n"]
                for r in conn.execute(
                    "SELECT r.filename, COUNT(DISTINCT s.job_id) AS n FROM report r "
                    "JOIN job_sighting s ON s.report_id = r.id GROUP BY r.id"
                )
            }
        out = []
        for path, report_date, kind in files:
            try:
                size = path.stat().st_size
            except OSError:
                continue  # vanished between listing and stat
            out.append(
                {
                    "filename": path.name,
                    "report_date": report_date,
                    "kind": kind,
                    "size_bytes": size,
                    "job_count": counts.get(path.name, 0),
                }
            )
        return out

    @app.get("/api/reports/{filename}")
    def get_report(filename: str) -> dict:
        m = re.fullmatch(config.REPORT_NAME_RE, filename)
        if not m:
            raise HTTPException(404, "report not found")
        path = reports_dir / filename
        if path.parent.resolve() != reports_dir.resolve() or not path.is_file():
            raise HTTPException(404, "report not found")
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            raise HTTPException(404, "report not found") from None
        return {
            "filename": filename,
            "report_date": m.group(1),
            "kind": "midweek" if m.group(2) else "weekly",
            "html": render_markdown(text),
            "markdown": text,
        }

    @app.get("/api/jobs")
    def list_jobs() -> dict:
        with lock:
            rows = conn.execute(_JOBS_SQL).fetchall()
            sections = _newest_sections(conn.execute(_SECTIONS_SQL).fetchall())
        jobs = [
            {
                "id": r["id"],
                "job_key": r["job_key"],
                "url": r["url"],
                "company": r["company"],
                "title": r["title"],
                "where": r["where_"],
                "pay": r["pay"],
                "labels": json.loads(r["labels"] or "[]"),
                "verdict": r["verdict"],
                "appeal": r["appeal"],
                "note": r["note"],
                "date_found": r["date_found"],
                "last_seen": r["last_seen"],
                "sections": sections.get(r["id"], []),
                "report_count": r["report_count"],
            }
            for r in rows
        ]
        return {"jobs": jobs}

    @app.post("/api/rescan")
    def rescan() -> dict:
        with lock:
            return load.ingest_all(conn, reports_dir)

    @app.get("/{full_path:path}", include_in_schema=False)
    def frontend(full_path: str):
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(404, "Not Found")
        index = static_dir / "index.html"
        if not static_dir.is_dir() or not index.is_file():
            if full_path == "":
                return PlainTextResponse(_NOT_BUILT)
            raise HTTPException(404, "Not Found")
        root = static_dir.resolve()
        candidate = (root / full_path).resolve()
        if candidate.is_relative_to(root) and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(index)

    return app

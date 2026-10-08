"""FastAPI app: JSON API (see docs/api.md) + static frontend with SPA fallback."""

from __future__ import annotations

import json
import logging
import re
import threading
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse

from . import config, db, resumes
from .ingest import load
from .kanban import KanbanClient, KanbanError
from .render import render_markdown
from .security import LocalOnlyMiddleware, load_or_create_token

STAGES = ("found", "interested", "applied", "interviewing", "offer", "rejected", "archived")
ACTIVE_RESUME = ("queued", "running")
_MEDIA = {".pdf": "application/pdf", ".png": "image/png"}  # everything else is served as text/plain


def token_path(db_path: Path) -> Path:
    """The LAN access token lives next to the DB (data/access_token, mode 0600)."""
    return db_path.parent / "access_token"


log = logging.getLogger("uvicorn.error")  # uvicorn configures this one, so INFO lines are visible

_JOBS_SQL = """
SELECT j.id, j.job_key, j.url, j.company, j.title, j.where_, j.pay, j.labels, j.verdict, j.appeal,
       j.note, j.date_found, j.last_seen,
       (SELECT COUNT(DISTINCT s.report_id) FROM job_sighting s WHERE s.job_id = j.id) AS report_count,
       u.status AS stage, u.notes AS notes, u.updated_at AS stage_updated_at
FROM job j LEFT JOIN job_user u ON u.job_id = j.id
{where}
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

_LATEST_REQUESTS_SQL = """
SELECT * FROM resume_request WHERE id IN (SELECT MAX(id) FROM resume_request GROUP BY job_id)
"""

_NOT_BUILT = "frontend not built: run npm run build in frontend/"


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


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


def _resume_info(req, existing_folder: str | None, tailored: Path) -> dict | None:
    if req is not None:
        folder = req["output_dir"]
        return {
            "request_id": req["id"],
            "status": req["status_cache"] or "queued",
            "kanban_task_id": req["kanban_task_id"],
            "kanban_status": req["kanban_status"],
            "folder": folder,
            "files": resumes.list_files(folder, tailored) if folder else [],
            "summary": req["summary"],
            "error": req["error"],
            "updated_at": req["updated_at"],
        }
    if existing_folder:
        return {
            "request_id": None,
            "status": "existing",
            "kanban_task_id": None,
            "kanban_status": None,
            "folder": existing_folder,
            "files": resumes.list_files(existing_folder, tailored),
            "summary": None,
            "error": None,
            "updated_at": None,
        }
    return None


def _report_notes(conn, job) -> dict[str, str]:
    """What the weekly report said about this job, for the worker's task body."""
    notes = {
        "Report verdict": " · ".join(
            x for x in (job["verdict"], f"appeal {job['appeal']}" if job["appeal"] is not None else "") if x
        ),
        "Where": job["where"] or "",
        "Pay": job["pay"] or "",
        "Labels": ", ".join(job["labels"]),
        "Gap": job["note"] or "",
    }
    for (raw_row,) in conn.execute("SELECT raw_row FROM job_sighting WHERE job_id = ?", (job["id"],)):
        for raw in json.loads(raw_row).get("raw", []):
            for key, label in (("fit", "Fit"), ("gap", "Gap"), ("resume", "Suggested resume variant")):
                if raw.get(key):
                    notes[label] = raw[key]
    return notes


def create_app(
    db_path: Path | None = None,
    reports_dir: Path | None = None,
    static_dir: Path | None = None,
    access_token: str | None = None,
    kanban_client: KanbanClient | None = None,
    tailored_dir: Path | None = None,
    poll_interval: float | None = 20.0,
) -> FastAPI:
    db_path = db_path if db_path is not None else config.db_path()
    reports_dir = reports_dir if reports_dir is not None else config.reports_dir()
    if static_dir is None:
        static_dir = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    tailored = tailored_dir if tailored_dir is not None else resumes.tailored_root()
    kanban = kanban_client if kanban_client is not None else KanbanClient()

    conn = db.connect(db_path)
    lock = threading.Lock()
    token = access_token if access_token is not None else load_or_create_token(token_path(db_path))
    stop = threading.Event()

    # ---- jobs -------------------------------------------------------------------------------------

    def fetch_jobs(job_id: int | None = None) -> list[dict]:
        where, args = ("WHERE j.id = ?", (job_id,)) if job_id is not None else ("", ())
        with lock:
            rows = conn.execute(_JOBS_SQL.format(where=where), args).fetchall()
            sections = _newest_sections(conn.execute(_SECTIONS_SQL).fetchall())
            requests = {r["job_id"]: r for r in conn.execute(_LATEST_REQUESTS_SQL)}
        existing = resumes.existing_folders(tailored)
        jobs = []
        for r in rows:
            stage = r["stage"] if r["stage"] in STAGES else "found"
            jobs.append(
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
                    "stage": stage,
                    "notes": r["notes"],
                    "stage_updated_at": r["stage_updated_at"],
                    "resume": _resume_info(requests.get(r["id"]), existing.get(r["job_key"]), tailored),
                }
            )
        return jobs

    def one_job(job_id: int) -> dict:
        found = fetch_jobs(job_id)
        if not found:
            raise HTTPException(404, "job not found")
        return found[0]

    # ---- resume requests --------------------------------------------------------------------------

    def refresh_resumes() -> None:
        """Pull status of queued/running requests from Kanban. CLI calls happen outside the lock."""
        with lock:
            active = conn.execute(
                "SELECT id, kanban_task_id FROM resume_request "
                "WHERE status_cache IN ('queued', 'running') AND kanban_task_id IS NOT NULL"
            ).fetchall()
        for req in active:
            try:
                state = kanban.show(req["kanban_task_id"])
            except KanbanError as e:
                log.warning("resume request %s: %s", req["id"], e)
                continue
            with lock, conn:
                conn.execute(
                    "UPDATE resume_request SET status_cache=?, kanban_status=?, summary=?, error=?, "
                    "updated_at=? WHERE id=?",
                    (state.status, state.kanban_status, state.summary, state.error, _now(), req["id"]),
                )

    def poll_loop() -> None:
        while not stop.wait(poll_interval):
            try:
                refresh_resumes()
            except Exception:
                logging.exception("resume status refresh failed")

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
        poller = None
        if poll_interval:
            poller = threading.Thread(target=poll_loop, name="resume-poller", daemon=True)
            poller.start()
        try:
            yield
        finally:
            stop.set()
            if poller:
                poller.join(timeout=5)
            with lock:
                conn.close()

    app = FastAPI(title="job-tracker", lifespan=lifespan)
    app.add_middleware(LocalOnlyMiddleware, token=token)
    app.state.conn = conn
    app.state.lock = lock
    app.state.reports_dir = reports_dir
    app.state.static_dir = static_dir
    app.state.refresh_resumes = refresh_resumes  # tests call this instead of waiting for the poller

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
        return {"jobs": fetch_jobs()}

    @app.patch("/api/jobs/{job_id}")
    def update_job(job_id: int, patch: Annotated[dict, Body()]) -> dict:
        one_job(job_id)  # 404 first
        unknown = set(patch) - {"stage", "notes"}
        if unknown:
            raise HTTPException(422, f"unknown fields: {sorted(unknown)}")
        stage = patch.get("stage")
        if "stage" in patch and stage not in STAGES:
            raise HTTPException(422, f"stage must be one of {list(STAGES)}")
        notes = patch.get("notes")
        if "notes" in patch and notes is not None and not isinstance(notes, str):
            raise HTTPException(422, "notes must be a string or null")
        with lock, conn:
            conn.execute("INSERT OR IGNORE INTO job_user(job_id, status) VALUES (?, 'found')", (job_id,))
            if "stage" in patch:
                conn.execute(
                    "UPDATE job_user SET status=?, updated_at=? WHERE job_id=?", (stage, _now(), job_id)
                )
            if "notes" in patch:
                conn.execute("UPDATE job_user SET notes=? WHERE job_id=?", (notes, job_id))
        return one_job(job_id)

    @app.post("/api/jobs/{job_id}/resume")
    def start_resume(job_id: int) -> dict:
        job = one_job(job_id)
        url = job["url"] or ""
        if not url.lower().startswith(("http://", "https://")):
            raise HTTPException(422, "this job has no posting URL to tailor against")
        current = job["resume"]
        if current and current["status"] in ACTIVE_RESUME:
            raise HTTPException(409, "a resume run for this job is already in progress")
        # Re-runs write into the folder that already exists for this posting, so files stay together.
        folder = current["folder"] if current and current["folder"] else None
        folder = folder or resumes.folder_name(job["company"], job["title"])
        folder_path = tailored / folder
        with lock:
            notes = _report_notes(conn, job)
        body = resumes.task_body(job, folder_path, notes)

        # Reserve the request row first (as 'queued') so a double-click gets 409, then call the CLI
        # without holding the DB lock. The key is unique per request (a counter would collide with old
        # Kanban tasks if the DB were ever reset, and Kanban would hand back the old task).
        key = f"jobtracker-resume:{job_id}:{uuid.uuid4().hex}"
        with lock, conn:
            if conn.execute(
                "SELECT 1 FROM resume_request WHERE job_id=? AND status_cache IN ('queued', 'running')",
                (job_id,),
            ).fetchone():
                raise HTTPException(409, "a resume run for this job is already in progress")
            cur = conn.execute(
                "INSERT INTO resume_request(job_id, idempotency_key, status_cache, output_dir, created_at, "
                "updated_at) VALUES (?, ?, 'queued', ?, ?, ?)",
                (job_id, key, folder, _now(), _now()),
            )
            req_id = cur.lastrowid
        try:
            folder_path.mkdir(parents=True, exist_ok=True)
            task_id = kanban.create_resume_task(
                title=f"Tailor resume: {job['company']} — {job['title']}",
                body=body,
                workspace=folder_path,
                idempotency_key=key,
            )
        except (KanbanError, OSError) as e:
            with lock, conn:
                conn.execute("DELETE FROM resume_request WHERE id=?", (req_id,))
            raise HTTPException(503, str(e)) from None
        with lock, conn:
            conn.execute(
                "UPDATE resume_request SET kanban_task_id=?, kanban_status='ready', updated_at=? WHERE id=?",
                (task_id, _now(), req_id),
            )
            # Asking for a resume implies interest: pull the job out of 'found'.
            conn.execute("INSERT OR IGNORE INTO job_user(job_id, status) VALUES (?, 'found')", (job_id,))
            conn.execute(
                "UPDATE job_user SET status='interested', updated_at=? WHERE job_id=? AND status='found'",
                (_now(), job_id),
            )
        log.info("resume request %s: kanban task %s for job %s", req_id, task_id, job_id)
        return one_job(job_id)

    @app.get("/api/resume-files/{folder}/{name}")
    def resume_file(folder: str, name: str):
        path = resumes.resolve_file(folder, name, tailored)
        if path is None:
            raise HTTPException(404, "file not found")
        media = _MEDIA.get(path.suffix.lower(), "text/plain; charset=utf-8")
        return FileResponse(
            path,
            media_type=media,
            filename=path.name,
            content_disposition_type="inline",
            headers={"X-Content-Type-Options": "nosniff"},
        )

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

"""FastAPI app: JSON API (see docs/api.md) + static frontend with SPA fallback."""

from __future__ import annotations

import json
import logging
import re
import threading
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated

from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse

from . import config, db, resumes
from .addjob import extract as addjob
from .addjob import llm as addjob_llm
from .addjob.fetch import MAX_URL, BlockedURL
from .engines import EngineError, ResumeEngine, ResumeJob, default_engine
from .ingest import load
from .ingest.keys import job_key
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
       j.note, j.date_found, j.last_seen, j.source,
       EXISTS (SELECT 1 FROM job_posting p WHERE p.job_id = j.id) AS has_posting_text,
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

_NOT_BUILT = "frontend not built: run npm run build in frontend/"
MAX_FEEDBACK = 4000
# POST /api/jobs field limits (docs/api.md)
_NEW_JOB_LIMITS = {"url": MAX_URL, "company": 200, "title": 200, "where": 300, "pay": 300, "notes": 4000,
                   "posting_text": 100_000}  # fmt: skip
_NEW_JOB_REQUIRED = ("url", "company", "title")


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


def _history_entry(req) -> dict:
    return {
        "request_id": req["id"],
        "kind": req["kind"] or "initial",
        "feedback": req["feedback"],
        "status": req["status_cache"] or "queued",
        "summary": req["summary"],
        "error": req["error"],
        "created_at": req["created_at"],
    }


def _resume_info(reqs: list, existing_folder: str | None, tailored: Path) -> dict | None:
    """reqs: this job's resume requests, newest first."""
    if reqs:
        req = reqs[0]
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
            "kind": req["kind"] or "initial",
            # Failed attempts don't count, so a retried revision keeps its number.
            "revision": sum(1 for r in reqs if r["kind"] == "revision" and r["status_cache"] != "failed"),
            "feedback": req["feedback"],
            "versions": resumes.list_versions(folder, tailored) if folder else [],
            "history": [_history_entry(r) for r in reqs],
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
            "kind": "existing",
            "revision": 0,
            "feedback": None,
            "versions": resumes.list_versions(existing_folder, tailored),
            "history": [],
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
    engine: ResumeEngine | None = None,
    tailored_dir: Path | None = None,
    poll_interval: float | None = 20.0,
    previewer: Callable[[str], dict] | None = None,
) -> FastAPI:
    db_path = db_path if db_path is not None else config.db_path()
    reports_dir = reports_dir if reports_dir is not None else config.reports_dir()
    if static_dir is None:
        static_dir = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    tailored = tailored_dir if tailored_dir is not None else resumes.tailored_root()
    engine = engine if engine is not None else default_engine()
    previewer = previewer if previewer is not None else addjob.preview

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
            requests: dict[int, list] = {}
            for req in conn.execute("SELECT * FROM resume_request ORDER BY id DESC"):
                requests.setdefault(req["job_id"], []).append(req)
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
                    "source": r["source"] or "report",
                    "has_posting_text": bool(r["has_posting_text"]),
                    "stage": stage,
                    "notes": r["notes"],
                    "stage_updated_at": r["stage_updated_at"],
                    "resume": _resume_info(requests.get(r["id"], []), existing.get(r["job_key"]), tailored),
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
        """Pull status of queued/running requests from the engine. Engine calls happen outside the lock."""
        with lock:
            active = conn.execute(
                "SELECT id, kanban_task_id FROM resume_request "
                "WHERE status_cache IN ('queued', 'running') AND kanban_task_id IS NOT NULL"
            ).fetchall()
        for req in active:
            try:
                state = engine.poll(req["kanban_task_id"])
            except EngineError as e:
                log.warning("resume request %s: %s", req["id"], e)
                continue
            with lock, conn:
                conn.execute(
                    "UPDATE resume_request SET status_cache=?, kanban_status=?, summary=?, error=?, "
                    "updated_at=? WHERE id=?",
                    (state.status, state.raw_status, state.summary, state.error, _now(), req["id"]),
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

    @app.get("/api/settings")
    def settings() -> dict:
        st = engine.status()
        llm_ok, _ = addjob_llm.status()
        return {
            "engine": {
                "id": engine.id,
                "label": engine.label,
                "available": st.available,
                "reason": st.reason,
            },
            "extract_llm": {"available": llm_ok, "model": addjob_llm.MODEL},
        }

    def tracked_job_id(url: str) -> int | None:
        with lock:
            row = conn.execute("SELECT id FROM job WHERE job_key=?", (job_key(url, "", ""),)).fetchone()
        return row["id"] if row else None

    @app.post("/api/jobs/preview")
    def preview_job(payload: Annotated[dict, Body()]) -> dict:
        url = payload.get("url")
        if not isinstance(url, str) or not url.strip():
            raise HTTPException(422, "url is required")
        url = url.strip()
        try:
            result = previewer(url)  # slow (network + model); runs in the threadpool, without the DB lock
        except BlockedURL as e:
            raise HTTPException(422, str(e)) from None
        result["existing_job_id"] = tracked_job_id(url)
        return result

    @app.post("/api/jobs", status_code=201)
    def create_job(payload: Annotated[dict, Body()]):
        unknown = set(payload) - set(_NEW_JOB_LIMITS) - {"stage"}
        if unknown:
            raise HTTPException(422, f"unknown fields: {sorted(unknown)}")
        vals: dict[str, str | None] = {}
        for name, limit in _NEW_JOB_LIMITS.items():
            v = payload.get(name)
            if v is not None and not isinstance(v, str):
                raise HTTPException(422, f"{name} must be a string")
            v = v.strip() if v else None
            if name in _NEW_JOB_REQUIRED and not v:
                raise HTTPException(422, f"{name} is required")
            if v and len(v) > limit:
                raise HTTPException(422, f"{name} is limited to {limit} characters")
            vals[name] = v or None
        url = vals["url"] or ""
        if not url.lower().startswith(("http://", "https://")):
            raise HTTPException(422, "url must start with http:// or https://")
        stage = payload.get("stage", "interested")
        if stage not in STAGES:
            raise HTTPException(422, f"stage must be one of {list(STAGES)}")
        key = job_key(url, vals["company"] or "", vals["title"] or "")
        today = date.today().isoformat()  # local date, like the report file names
        with lock, conn:
            row = conn.execute("SELECT id FROM job WHERE job_key=?", (key,)).fetchone()
            if row:
                return JSONResponse(
                    {"detail": "already tracked", "existing_job_id": row["id"]}, status_code=409
                )
            job_id = conn.execute(
                "INSERT INTO job(job_key, url, company, title, where_, pay, date_found, last_seen, source, "
                "added_on) VALUES (?,?,?,?,?,?,?,?,'manual',?)",
                (key, url, vals["company"], vals["title"], vals["where"], vals["pay"], today, today, today),
            ).lastrowid
            conn.execute(
                "INSERT INTO job_user(job_id, status, notes, updated_at) VALUES (?,?,?,?)",
                (job_id, stage, vals["notes"], _now()),
            )
            if vals["posting_text"]:
                conn.execute(
                    "INSERT INTO job_posting(job_id, text, fetched_at) VALUES (?,?,?)",
                    (job_id, vals["posting_text"], _now()),
                )
        log.info("manual job %s added (%s)", job_id, key)
        assert job_id is not None
        return one_job(job_id)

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

    def require_engine() -> None:
        st = engine.status()
        if not st.available:
            raise HTTPException(409, st.reason or "the resume engine is unavailable")

    def launch(job: dict, *, kind: str, folder: str, body_for, feedback: str | None = None,
               parent: str | None = None) -> dict:  # fmt: skip
        """Reserve a request row, (revision: snapshot the draft), submit the run to the engine.

        The row is reserved first (as 'queued') so a double-click gets 409; the engine runs without the DB
        lock. The idempotency key is unique per request: a counter would collide with old Kanban tasks
        if the DB were ever reset, and Kanban would hand back the old task.
        """
        job_id = job["id"]
        folder_path = tailored / folder
        key = f"jobtracker-resume:{job_id}:{uuid.uuid4().hex}"
        with lock, conn:
            if conn.execute(
                "SELECT 1 FROM resume_request WHERE job_id=? AND status_cache IN ('queued', 'running')",
                (job_id,),
            ).fetchone():
                raise HTTPException(409, "a resume run for this job is already in progress")
            req_id = conn.execute(
                "INSERT INTO resume_request(job_id, idempotency_key, status_cache, output_dir, created_at, "
                "updated_at, kind, feedback) VALUES (?, ?, 'queued', ?, ?, ?, ?, ?)",
                (job_id, key, folder, _now(), _now(), kind, feedback),
            ).lastrowid
        snapshot = None
        try:
            folder_path.mkdir(parents=True, exist_ok=True)
            if kind == "revision":
                snapshot = resumes.snapshot_version(folder_path)
            title = (
                f"{'Revise' if kind == 'revision' else 'Tailor'} resume: {job['company']} — {job['title']}"
            )
            handle = engine.submit(
                ResumeJob(
                    kind=kind,
                    title=title,
                    brief=body_for(folder_path, snapshot),
                    workspace=folder_path,
                    idempotency_key=key,
                    parent_handle=parent,
                )
            )
        except (EngineError, OSError) as e:
            if snapshot:
                resumes.remove_version(folder_path, snapshot)
            with lock, conn:
                conn.execute("DELETE FROM resume_request WHERE id=?", (req_id,))
            raise HTTPException(503, str(e)) from None
        with lock, conn:
            conn.execute(
                "UPDATE resume_request SET kanban_task_id=?, kanban_status='ready', version_dir=?, "
                "updated_at=? WHERE id=?",
                (handle, snapshot, _now(), req_id),
            )
            # Asking for a resume implies interest: pull the job out of 'found'.
            conn.execute("INSERT OR IGNORE INTO job_user(job_id, status) VALUES (?, 'found')", (job_id,))
            conn.execute(
                "UPDATE job_user SET status='interested', updated_at=? WHERE job_id=? AND status='found'",
                (_now(), job_id),
            )
        log.info("resume %s request %s: %s run %s for job %s", kind, req_id, engine.id, handle, job_id)
        return one_job(job_id)

    def require_url(job: dict) -> None:
        if not (job["url"] or "").lower().startswith(("http://", "https://")):
            raise HTTPException(422, "this job has no posting URL to tailor against")

    @app.post("/api/jobs/{job_id}/resume")
    def start_resume(job_id: int) -> dict:
        job = one_job(job_id)
        require_url(job)
        require_engine()
        current = job["resume"]
        if current and current["status"] in ACTIVE_RESUME:
            raise HTTPException(409, "a resume run for this job is already in progress")
        # Re-runs write into the folder that already exists for this posting, so files stay together.
        folder = (current or {}).get("folder") or resumes.folder_name(
            job["company"], job["title"], job["url"]
        )
        with lock:
            notes = _report_notes(conn, job)
            posting = conn.execute("SELECT text FROM job_posting WHERE job_id=?", (job_id,)).fetchone()

        def body(path: Path, _snap: str | None) -> str:
            copy = None
            if posting:  # a fallback for the worker if the live page closes or blocks it
                copy = path / resumes.POSTING_COPY
                copy.write_text(f"Source: {job['url']}\n\n{posting['text']}\n", encoding="utf-8")
            return resumes.task_body(job, path, notes, posting_copy=copy)

        return launch(job, kind="initial", folder=folder, body_for=body)

    @app.post("/api/jobs/{job_id}/resume/revise")
    def revise_resume(job_id: int, payload: Annotated[dict, Body()]) -> dict:
        job = one_job(job_id)
        feedback = payload.get("feedback")
        if not isinstance(feedback, str) or not feedback.strip():
            raise HTTPException(422, "feedback is required")
        feedback = feedback.strip()
        if len(feedback) > MAX_FEEDBACK:
            raise HTTPException(422, f"feedback is limited to {MAX_FEEDBACK} characters")
        require_url(job)
        require_engine()
        current = job["resume"]
        if current and current["status"] in ACTIVE_RESUME:
            raise HTTPException(409, "a resume run for this job is already in progress")
        # A failed *revision* leaves the previous good draft in place, so it can be retried; a failed
        # first draft has nothing finished to revise (use Re-run instead).
        revisable = current and (
            current["status"] in ("done", "existing")
            or (current["status"] == "failed" and current["kind"] == "revision")
        )
        if not revisable or not current["files"]:
            raise HTTPException(409, "there is no finished resume to revise yet")
        # Link to the last run that finished, so its completion summary reaches the worker (a Kanban
        # parent handoff for Hermes). None for folders that predate the app.
        with lock:
            row = conn.execute(
                "SELECT kanban_task_id FROM resume_request WHERE job_id=? AND kanban_status='done' "
                "ORDER BY id DESC LIMIT 1",
                (job_id,),
            ).fetchone()
        parent = row["kanban_task_id"] if row else None
        revision = current["revision"] + 1
        return launch(
            job, kind="revision", folder=current["folder"], feedback=feedback, parent=parent,
            body_for=lambda path, snap: resumes.revision_body(job, path, feedback, revision, snap),
        )  # fmt: skip

    def serve(path: Path | None) -> FileResponse:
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

    @app.get("/api/resume-files/{folder}/{name}")
    def resume_file(folder: str, name: str):
        return serve(resumes.resolve_file(folder, name, tailored))

    @app.get("/api/resume-files/{folder}/versions/{version}/{name}")
    def resume_version_file(folder: str, version: str, name: str):
        return serve(resumes.resolve_file(folder, name, tailored, version=version))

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

# API contract (v1)

Base: `http://127.0.0.1:8765`. All responses JSON unless noted. In dev the Vite server (port 5173)
proxies `/api` to the backend.

## Security rules (enforced by middleware in `jobtracker/security.py`)
- Every request: `Host` header must be in `config.ALLOWED_HOSTS`, else **403**.
- Non-GET/HEAD/OPTIONS requests: `Origin` header must be present and in `config.ALLOWED_ORIGINS`,
  and `Content-Type` must be `application/json`, else **403**. Clients send `{}` as the body.

## GET /api/health
`{"ok": true}`

## GET /api/reports
Newest first (by `report_date`, then `midweek` after `weekly` on the same date), only files matching
`config.REPORT_NAME_RE` in `config.reports_dir()`; listed from disk (works even before ingest).
```json
[{"filename": "report_2026-10-06.md", "report_date": "2026-10-06", "kind": "weekly",
  "size_bytes": 30112, "job_count": 57}]
```
`job_count` = distinct jobs with a sighting in that report (0 if not ingested yet).

## GET /api/reports/{filename}
`filename` must match `config.REPORT_NAME_RE` exactly (no paths), and exist, else **404**.
Read from disk on every request.
```json
{"filename": "report_2026-10-06.md", "report_date": "2026-10-06", "kind": "weekly",
 "html": "<h1>…</h1>…", "markdown": "# Job Report …"}
```
`html` is rendered by `jobtracker/render.py::render_markdown` — markdown-it-py `commonmark` preset
plus the `table` and `strikethrough` rules, **raw HTML disabled** (`html=False`), `linkify` off,
every `<a>` with an `http(s)` href gets `target="_blank" rel="noopener noreferrer"`, and links with
any other scheme (javascript:, data:, file:) are rendered as plain text.

## GET /api/jobs
All jobs, sorted by `date_found` desc, then verdict (Strong, Good, Reach, null), then `appeal` desc.
```json
{"jobs": [{
  "id": 1, "job_key": "https://job-boards.greenhouse.io/hudl/jobs/8204033",
  "url": "https://…", "company": "Hudl", "title": "Information Security Analyst",
  "where": "Lincoln, NE, United States;", "pay": "$76,000 — $127,000",
  "labels": ["below floor"], "verdict": "Reach", "appeal": 6,
  "note": "Asks 2–3 yrs …", "date_found": "2026-10-06", "last_seen": "2026-10-06",
  "sections": ["🏈 Football watch"], "report_count": 1,
  "stage": "found", "notes": null, "stage_updated_at": null,
  "resume": null
}]}
```
`sections` = distinct sections from sightings in the job's **last_seen** report.
`report_count` = number of distinct reports the job was seen in.

### Pipeline fields (v1.1)
- `stage`: one of `found | interested | applied | interviewing | offer | rejected | archived`.
  Every job starts as `found`. Any stage can move to any other (including back to `found`).
- `notes`: James's free-text notes (string or null). `stage_updated_at`: ISO-8601 UTC or null.
- `resume`: `null` or a **ResumeInfo** object:
```json
{"request_id": 3, "status": "running", "kanban_task_id": "t_ab12cd34", "kanban_status": "running",
 "folder": "xaira_lab-automation-robotics-engineer",
 "files": [{"name": "James_Slopey_Resume_Xaira.pdf",
            "url": "/api/resume-files/xaira_lab-automation-robotics-engineer/James_Slopey_Resume_Xaira.pdf"}],
 "summary": null, "error": null, "updated_at": "2026-10-07T07:12:00+00:00"}
```
  - `status`: `queued` (task waiting for the dispatcher) | `running` | `done` | `failed` (blocked, crashed,
    archived) | `existing` (no request from this app, but a tailored folder for this posting already
    exists on disk). `request_id`/`kanban_task_id` are null for `existing`.
  - `files`: deliverables in the folder, ordered PDF first, then `tailoring-notes.md`,
    `requirements-map.md`, `posting.md`, `preview.png`, then the rest. Empty until produced.
  - `summary`: the worker's completion summary (done) — `error`: the failure reason (failed).
  - The backend refreshes queued/running requests from Kanban every ~20 s; the UI should refetch
    `/api/jobs` every 20 s while any job's resume is `queued` or `running`.
  - Revisions (v1.2) add these ResumeInfo fields:
```json
{"kind": "revision", "revision": 2, "feedback": "Lead with the Gazebo plugin; drop iCode",
 "versions": [{"name": "v2", "created_at": "2026-10-09T01:00:00+00:00",
               "files": [{"name": "James_Slopey_Resume_Xaira.pdf",
                          "url": "/api/resume-files/xaira_lab-automation-robotics-engineer/versions/v2/James_Slopey_Resume_Xaira.pdf"}]},
              {"name": "v1", "created_at": "…", "files": […]}],
 "history": [{"request_id": 7, "kind": "revision", "feedback": "Lead with…", "status": "running",
              "summary": null, "error": null, "created_at": "…"},
             {"request_id": 3, "kind": "initial", "feedback": null, "status": "done", "summary": "…",
              "error": null, "created_at": "…"}]}
```
    - `kind`/`feedback`: of the latest request (`kind` is `"existing"` and `feedback` null for on-disk
      folders the app never requested). `revision`: number of revision requests made so far, not
      counting failed ones (0 = first draft).
    - `versions`: earlier drafts, newest first. A snapshot is taken right before each revision, so
      `v1` is the draft that the first revision started from. `files` are the current files: the
      draft being worked on or the latest result.
    - `history`: every request for this job, newest first.

## POST /api/jobs/{id}/resume/revise
Body `{"feedback": "<what to change>"}` (1–4000 chars after trimming). Snapshots the current files to
`versions/v<N>/`, then starts a revision run on the same folder (a Kanban task whose parent is the
previous task when there is one). Returns the full Job object with `resume.status = "queued"` and
`resume.kind = "revision"`.
- 409 if a run is already `queued`/`running`, or if there's no resume to revise (status not
  `done`/`existing`, and not a `failed` revision — a failed revision can be retried; a failed first
  draft can't be revised, use Re-run).
- 422 if feedback is empty or too long. 503 if the Hermes CLI call failed (the snapshot is removed again).

## PATCH /api/jobs/{id}
Body: any of `{"stage": "...", "notes": "..."}` (same JSON/Origin rules as every mutating call).
Returns the full updated Job object. 404 unknown id; 422 invalid stage.

## POST /api/jobs/{id}/resume
Body `{}`. Starts a resume-tailoring run on the `jobsearch` Hermes profile (Kanban task). Returns the
full Job object with `resume.status = "queued"`.
- 409 if a request for this job is already `queued`/`running`.
- 422 if the job has no http(s) URL.
- 503 `{"detail": "..."}` if the Hermes CLI call failed.
Re-running after `done`/`failed`/`existing` is allowed and starts a fresh run.

## GET /api/resume-files/{folder}/{name}
Serves a file from `~/resume-building/tailored/<folder>/`. Only `.pdf .md .tex .png .txt`; PDFs and
images inline. Anything else, path tricks, or missing files → 404.
`GET /api/resume-files/{folder}/versions/{version}/{name}` serves snapshot files the same way
(`version` must match `v<digits>`).

## POST /api/rescan
Body `{}`. Calls `jobtracker.ingest.load.ingest_all(conn, config.reports_dir())`.
```json
{"imported": ["report_2026-10-06.md"], "skipped": ["report_2026-10-02.md"],
 "jobs_total": 98, "warnings": ["report_x.md: unknown column 'Foo' in section 'Bar'"]}
```
The app also runs one ingest at startup.

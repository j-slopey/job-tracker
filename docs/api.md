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
  "sections": ["🏈 Football watch"], "report_count": 1
}]}
```
`sections` = distinct sections from sightings in the job's **last_seen** report.
`report_count` = number of distinct reports the job was seen in.

## POST /api/rescan
Body `{}`. Calls `jobtracker.ingest.load.ingest_all(conn, config.reports_dir())`.
```json
{"imported": ["report_2026-10-06.md"], "skipped": ["report_2026-10-02.md"],
 "jobs_total": 98, "warnings": ["report_x.md: unknown column 'Foo' in section 'Bar'"]}
```
The app also runs one ingest at startup.

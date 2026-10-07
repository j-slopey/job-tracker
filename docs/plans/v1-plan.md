# Job Tracker — v1 plan

Status: draft for James's review. No code written yet.

## 1. Goal / non-goals

**v1 done =** a local web app (runs on this machine and binds to 127.0.0.1) with:
1. **Reports**: lists `~/job-reports/report_*.md` (newest first) and renders each one safely.
2. **Jobs**: one table built from the job tables in every report, with the report's columns plus `date_found`. A job that shows up in several reports appears once, and `date_found` is the earliest report it appeared in.
3. **Wired for later, but shipped in v1.1**: a "Tailor resume" button on a job row. It creates a Kanban task assigned to `jobsearch` and shows the task's status.

**Non-goals for v1:** replacing the Google Sheet tracker, editing reports, auth/multi-user, deployment beyond localhost, triggering job-search runs.

## 2. Context (verified on this machine)

| Fact | Evidence |
|---|---|
| 2 reports so far: `report_2026-10-02.md` and `report_2026-10-06.md`. Mid-week runs will be named `report_YYYY-MM-DD_midweek.md` | `~/job-reports/`, job-search-discovery skill step 10 |
| **The report tables don't use the same columns.** 10-02 has `Verdict·Role·Pay·Labels·Note` and `Verdict·Role·Where·Pay·Main gap`. 10-06 has `Fit·Appeal·Role·Where·Pay·Labels·Gap / note` | header scan |
| Some tables aren't jobs (Market intel, Run log) | header scan |
| **Several 10-02 "Strong" picks exist only as prose cards, not table rows** (Noble Machines, SwRI, Voxel) | grep |
| The same job can appear in more than one section of a report (57 unique of 58 rows in 10-06) | scan |
| Table cells are **truncated at ~28 chars** by the generator (e.g. `Lincoln, NE, United States; `) | report text |
| Structured data already exists: `~/job-search/state/seen.json` (2,450 keys; `first_seen`, `url`, `verdict`, `status`, `track`) and `lanes/<date>/scored.json` (fit, gap, appeal, resume variant) | file reads |
| The "Google doc" is actually the **"Job Search Tracker" Google Sheet** (tabs `Tracker` and `Seen`). The jobsearch pipeline reads it to dedupe | job-search-discovery skill step 8 |
| Kanban: `~/.hermes/kanban.db` exists, the gateway (embedded dispatcher) is running, and `jobsearch` is a valid assignee | `hermes kanban assignees`, `hermes gateway status` |
| `resume-tailoring` skill exists on `jobsearch`. It writes to `~/resume-building/tailored/<company>_<role>/`. Its documented limit is ≤2–3 runs in parallel (HTTP 429s otherwise) | skill file |

## 3. Architecture

```
 ~/job-reports/*.md ──► ingest (parse, normalize, upsert) ──► jobtracker.db (SQLite)
                                                                   │
 Browser ◄── React/Vite UI ◄── FastAPI (127.0.0.1:8765) ◄──────────┘
                                   │
                                   └─ kanban adapter ── subprocess: `hermes kanban create/show --json`
                                                             │
                                          ~/.hermes/kanban.db ◄── gateway dispatcher ──► jobsearch worker
                                                                                          (resume-tailoring)
```

- **Ingest** is a pure function that turns report text into rows. It is idempotent: it records each file's sha256 and skips files it has already imported unchanged. It runs on startup and from a "Rescan" button. A file watcher can come later.
- **Reports page** reads the file from disk every time, with no copy in the DB, so it always shows the real artifact.
- **Kanban adapter** is the only module that knows Hermes exists.

## 4. Data model (SQLite)

```sql
report(id PK, filename UNIQUE, report_date DATE, kind TEXT /*weekly|midweek*/, sha256, imported_at)

job(id PK,
    job_key TEXT UNIQUE,          -- normalized URL (see §5.3)
    url, company, title,          -- split from "[Company — Title](url)"
    where_, pay, labels JSON, verdict /*Strong|Good|Reach*/, appeal INT NULL, note,
    date_found DATE,              -- MIN(report_date) across sightings
    last_seen DATE)               -- MAX(report_date)

job_sighting(job_id FK, report_id FK, section TEXT, raw_row JSON,  -- every appearance, lossless
             PRIMARY KEY(job_id, report_id, section))

-- user-owned; ingest NEVER writes these
job_user(job_id PK FK, status /*new|interested|applied|rejected|archived*/, notes, updated_at)

resume_request(id PK, job_id FK, kanban_task_id TEXT, idempotency_key UNIQUE,
               status_cache TEXT, output_dir TEXT, created_at, updated_at)
```

Rule: **ingested columns and user-owned columns live in different tables.** Re-ingest can then overwrite freely and never clobbers your notes or status.

Display fields come from the **most recent** sighting, since newer reports carry newer notes. `date_found` comes from the earliest.

## 5. Key decisions (your call where marked ⭐)

### 5.1 ⭐ Kanban delegation: yes, it's possible. How should the app talk to Kanban?
| Option | Pros | Cons |
|---|---|---|
| **A. Shell out to `hermes kanban create … --json` / `show <id> --json`** | Public, documented surface. Same `kanban_db` code path as the CLI and dashboard. No coupling to Hermes internals | ~0.5–1 s per call (fine at this scale) |
| B. `import hermes_cli.kanban_db` in-process | Fast, typed | Ties the app to Hermes's venv and an internal API that changes often |
| C. HTTP to the dashboard plugin `/api/plugins/kanban/tasks` | Clean REST | Needs `hermes dashboard` running. Those routes are unauthenticated |

**Recommend A.** The task the app creates:
```
hermes kanban create "Tailor resume: <Company> — <Title>" --assignee jobsearch \
  --skill resume-tailoring --idempotency-key resume:<job_key> \
  --workspace dir:/home/james/resume-building/tailored/<company-slug>_<role-slug> \
  --max-runtime 1h --json --body "<URL, output folder, report fit/gap/variant notes, 'deliverable: resume only; do not apply or contact anyone'>"
```
Sub-decisions:
- **Workspace `dir:`, not scratch.** The skill already writes into that folder. Scratch workspaces are deleted on completion.
- **Idempotency key.** Double-clicking the button can't create two tasks.
- **Concurrency.** Set `kanban.max_in_progress_per_profile: 2` in the config of the dispatcher, which is the default profile because the gateway runs as the default-profile multiplexer. This enforces the skill's 429 lesson at the board level. ⭐ It edits your default profile's config, so your call.
- **Status.** The app polls `hermes kanban show --json` for open requests (every 30 s while the page is open), then links the output folder or PDF. No webhooks needed.
- **Review step.** The skill's own rule is that a parent audits every child result before you see it. A worker completing ≠ an audited resume. v1.1 shows "done, unaudited". Real review can be `--goal` mode or a reviewer pass later. ⭐

### 5.2 ⭐ What does "copy the tables" mean when the tables disagree?
The columns already changed between run 1 and run 2, and the generator will keep evolving. Options:
- **A. Canonical columns plus a header-alias map.** Recommended.
  - `Fit|Verdict → verdict`, `Gap / note|Main gap|Note → note`, `Appeal → appeal`, `Where → where_`. Missing columns stay blank.
  - Unknown headers are kept in `raw_row` and logged as a warning. They don't crash the import.
  - A table counts as a job table if it has a `Role` column containing a markdown link. That rule drops Market intel and Run log automatically.
- B. One web table per report section, exactly as written. This is faithful, but it isn't a single cross-report table, which is what you asked for.

Gaps in the tables:
- **Prose-only picks.** 10-02's top Strong roles aren't in any table. Should v1 also parse the `**N. [Company — Title](url)**` cards? I recommend yes. It's one more regex and stops you losing your best leads. ⭐
- **Truncated cells.** These are a generator bug. The cleanest fix is upstream: ask the jobsearch profile to stop truncating, or to also emit a `report_YYYY-MM-DD.json`. Long term, **a JSON sidecar from the pipeline is the right contract** and markdown should be for humans only. v1 parses the markdown, as you specified. ⭐

### 5.3 Job identity (dedupe key)
- **Key:** normalized URL. Lowercase the host, drop `utm_*`, `gh_src` and the fragment, and drop the trailing slash.
- Greenhouse `?gh_jid=` duplicates of the path ID are dropped.
- If there's no URL, fall back to `company|title`. The pipeline's own key, `company|title|location`, broke on location formatting (documented in its skill).
- Edge case: the same URL can carry different verdicts across reports (Bot Auto is Strong in a card and Good in a table). The latest sighting wins for display, and history stays in `job_sighting`.

### 5.4 ⭐ Relationship to the Google Sheet
The jobsearch pipeline **reads the Sheet's Tracker tab to avoid re-pitching jobs you've applied to**. If this app becomes where you mark "applied" while the Sheet goes stale, the reports will start re-pitching those jobs. Options:
- (v1) Leave the Sheet alone and use the app for viewing and triage only.
- (v2) The app becomes the source of truth and exports `~/job-search/state/tracker_keys.json` (the file `sheet_sync.py pull` already produces) so the pipeline reads it with no Sheet involved.

Recommend v1 now and v2 later. Either way, it's a change to the jobsearch profile's skill.

### 5.5 Stack
- **Backend: FastAPI + SQLite** (stdlib `sqlite3`, no ORM). Same language as the pipeline. `markdown-it-py` with `html=False` for rendering. pytest.
- **Frontend: React + Vite + TypeScript + TanStack Table.** You get sort, filter and column visibility without writing them yourself. The alternative is Jinja + HTMX with fewer moving parts, but the table and live task status will grow, and an SPA handles that better.
- Side benefit: your own reports keep flagging React/TS and SQL depth as gaps, and this is a real project you're using that exercises both.
- No Docker for v1. `uv run` plus `npm run dev`, then one `make` target later.

### 5.6 Security (needed because this app can spawn an agent)
- Bind to **127.0.0.1 only**.
- **CSRF / DNS rebinding.** Any web page you visit can POST to `localhost:8765`, and a POST here launches an agent with terminal access. Mutating endpoints therefore require JSON `Content-Type`, a strict `Origin`/`Host` check, and a per-launch token. That makes "a random site triggers resume runs" impossible.
- **Render report markdown with raw HTML off.** Reports contain scraped third-party text, and the pipeline explicitly watches for injected hidden text. External links get `rel="noopener noreferrer"`.
- `subprocess.run([...])` with an argv list, never `shell=True`. The job title and body are untrusted strings.
- Posting text that reaches the worker is a prompt-injection vector. The resume-tailoring skill already treats it as data, so keep that rule in the body you send.

## 6. Task breakdown

| # | Task | Depends on | Who |
|---|---|---|---|
| 1 | Repo scaffold: `~/job-tracker` (uv + FastAPI, Vite + React), git init, schema migration | — | me |
| 2 | **Parser** `ingest/parse.py`: `parse_report(text, date) -> list[JobRow]` (tables + header aliases + prose cards), with golden tests against the 2 real reports | 1 | delegate (pure function, exact contract, real fixtures) |
| 3 | Ingest/upsert + dedupe + `date_found`, idempotent on sha256 | 2 | me (identity rules) |
| 4 | API: `GET /api/reports`, `GET /api/reports/{name}` (rendered HTML), `GET /api/jobs`, `POST /api/rescan` | 3 | delegate |
| 5 | UI: Reports list/viewer page, Jobs table page | 4 (API contract fixed in step 1) | delegate, parallel with 4 |
| 6 | v1.1: kanban adapter + `resume_request` + button + status polling | 3 | me (security boundary) |
| 7 | Integration, end-to-end check, README | all | me |

## 7. Verification
- **Parser golden tests.**
  - 10-06 yields 57 unique job URLs from its tables.
  - 10-02 table rows plus prose cards include Noble Machines, SwRI and Voxel.
  - Market intel and Run log yield 0 rows.
  - An unknown header is preserved in `raw_row`.
- **Ingest.** Ingesting 10-02 then 10-06 gives jobs seen in both `date_found=2026-10-02` and `last_seen=2026-10-06`. Re-running ingest changes 0 rows. User status survives a re-ingest.
- **Security.** A POST with a foreign `Origin` → 403. A `<script>` in a report renders as text.
- **Kanban (v1.1).** Create a task against a throwaway board (`--board jobtracker-test`) first. Assert the idempotent create returns the same id twice. Then do one real run on one job and check that the PDF lands in the expected folder.

## 8. Risks / open questions
1. Report format drift. The alias map plus warnings handles it, and the JSON sidecar removes the risk.
2. Resume runs cost API quota and can hit 429s. The concurrency cap and `--max-runtime` limit this.
3. The Kanban CLI surface could change between Hermes updates. It's isolated in one adapter module, which has a smoke test.

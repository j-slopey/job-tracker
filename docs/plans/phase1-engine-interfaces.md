# Phase 1: formal interfaces + Add job by URL

Status: approved scope (2026-10-12). Branch `feature/engine-interfaces`. Hermes stays the only engine; decoupling
from Hermes is deferred (a possible later project; the earlier draft of this plan is in git history, f975f70).

## Goal / non-goals

**Done means**
1. `ResumeEngine` interface (`status`, `submit`, `poll`); Hermes Kanban is its one implementation. The app's resume
   logic no longer knows about Kanban. Engine availability is checked: Tailor / Request changes are disabled with
   the reason when the `hermes` CLI or the `jobsearch` profile is missing.
2. The worker instructions (briefs) are editable templates in `backend/jobtracker/briefs/*.md`.
3. `ReportSource` interface; the JSON sidecar (`report_*.json`, schema v1, written by jobsearch's
   `write_report.py`) is preferred over the markdown, which stays the fallback.
4. **Add job by URL**: paste a URL → the app fetches the posting → structured extraction (ATS APIs, JSON-LD) →
   Haiku 5.5 through Hermes fills the gaps → James reviews a pre-filled form → Add. The posting text is saved.

**Non-goals**: other engines, a "no engine" product mode, packaging, renaming `kanban_*` API/DB fields.

## Decisions (agreed)
- Review before adding (never auto-add). Default stage `interested`; `date_found` = day added.
- Model `claude-haiku-5-5` via `hermes -p jobsearch chat -q` (probe: ~7.5 s, correct JSON on Xaira, 2/2 runs).
- The LLM runs with `-t todo` (only the todo tool). `-t none` is silently ignored by Hermes and leaves the full
  toolset on (verified 2026-10-12). Output is validated against a fixed schema; it only pre-fills a form.
- The **app** fetches the page, not the LLM: http(s) only, every resolved address must be public (no loopback /
  private / link-local), connect to the checked IP (no DNS-rebinding gap), re-check each redirect (max 5),
  15 s timeout, 3 MB cap.
- Duplicate URL (same normalised job_key) → 409 with the existing job id. A manual job later seen in a report
  merges into one row: stage/notes kept, report fields fill in, `date_found` = the earlier date.
- Save the posting text (`job_posting` table); passed to the resume worker as a fallback copy.
- API/DB keep the `kanban_task_id` / `kanban_status` names (no churn for a single engine).

## Interfaces
- `backend/jobtracker/engines/base.py`: `EngineStatus`, `ResumeJob`, `RunState`, `EngineError`, `ResumeEngine`
  (Protocol). `engines/hermes.py`: `HermesKanbanEngine` (wraps `kanban.KanbanClient`).
- `backend/jobtracker/ingest/sources.py`: `ReportFile`, `ReportSource` (Protocol), `ReportDirSource`.
- `backend/jobtracker/addjob/`: `fetch.py` (safe fetch), `structured.py` (ATS APIs + JSON-LD), `llm.py`
  (Hermes one-shot), `extract.py` (orchestrator).
- HTTP contract: `docs/api.md` (Phase 1 section).

## Tasks
| # | Task | Who |
|---|---|---|
| 1 | Engines package, briefs as templates, app rewiring, `GET /api/settings` | Cody |
| 2 | `ReportDirSource` + sidecar parsing + tests | subagent (Sonnet) |
| 3 | `addjob/` fetch + extraction + LLM, `POST /api/jobs/preview`, `POST /api/jobs`, DB migration | Cody (trust boundary, spawns an agent) |
| 4 | UI: Add-job dialog (URL → review form → add), engine-unavailable state, `source` badge | subagent (Sonnet) |
| 5 | Integration: full suite, ruff, build, e2e on a copy of the real DB + live preview of real URLs | Cody |

## Verification
- All existing tests pass (only the `create_app` engine argument changes in fixtures).
- New tests: engine status/409; sidecar preferred + malformed sidecar falls back; SSRF guard (private IPs,
  redirects to private, schemes, size cap); ATS parsers on recorded payloads; LLM output validation incl. hostile
  output; preview/add/dedupe/merge-with-report.
- Live: preview on Greenhouse, Lever, Ashby, Workday and a generic page; one manual add on a DB copy.

## Risks
- Hermes's OAuth subscription path (see chat 2026-10-12) also powers the Haiku extraction call; if Anthropic blocks
  it, Add-by-URL degrades to structured extraction + manual review (it never fails hard).
- ATS APIs change without notice; each extractor is optional and falls through to JSON-LD / LLM.

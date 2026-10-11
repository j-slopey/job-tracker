# Phase 1: the app owns the interfaces, Hermes becomes one engine

Status: draft for James's review. Branch `feature/engine-interfaces`. No code yet.

## 1. Goal / non-goals

**Done means:**
- The app runs and is useful with **no AI engine at all**: browse reports, add jobs by hand, manage the pipeline.
- Resume tailoring and revisions go through a `ResumeEngine` interface. Hermes Kanban is the first implementation.
- The interface fits engines that drive a local agent CLI (Claude Code, Codex), which is the path for using a
  subscription (see §5.1).
- Reports go through a `ReportSource` interface. The JSON sidecar (schema v1) is the preferred format, and
  markdown parsing is the fallback.
- Docs explain how to plug in Hermes, and the repo ships a **generic** resume-tailoring skill template
  (no James-specific facts).

**Non-goals (later phases):** the native/CLI engines themselves, native discovery, packaging for
non-technical users, hosting, multiple users, non-LaTeX formats.

## 2. Context

- Hermes coupling in the app today: `kanban.py` (111 lines), `resumes.task_body`/`revision_body`, and the wiring in
  `app.py`. The DB columns are named after Kanban (`kanban_task_id`, `kanban_status`).
- The resume "intelligence" lives outside the app, in the `jobsearch` profile's `resume-tailoring` skill and
  `scope-rules.md`. That material is James-specific.
- The jobsearch pipeline already writes `report_*.json` sidecars (schema v1, full strings,
  `status: new|still_open`). The app ignores them for now.

## 3. Architecture

```
            ┌──────────── app (FastAPI + React) ─────────────┐
 reports ─▶ │ ReportSource registry ─▶ ingest ─▶ SQLite ◀─▶ API/UI │
            │                                    │               │
            │ manual "Add job" ──────────────────┘               │
            │ ResumeService ─▶ ResumeEngine (one, from config)  │
            └───────────────────────┬───────────────────────────┘
                 ┌──────────────────┼────────────────────┐
           HermesKanbanEngine   NullEngine        (later) ClaudeCodeEngine /
           (hermes kanban CLI)  ("not set up")    CodexEngine / ApiKeyEngine
```

The **app owns the brief**: the instructions sent to an engine (what to make, folder, feedback, honesty rules)
are app templates. An engine only decides how to run them.

## 4. Interfaces (exact)

```python
# jobtracker/engines/base.py
@dataclass(frozen=True)
class EngineStatus:
    available: bool
    reason: str | None          # shown in the UI when not available, e.g. "hermes CLI not found"

@dataclass(frozen=True)
class ResumeJob:                # what to do; engine-independent
    kind: Literal["initial", "revision"]
    job: dict                   # company, title, url, report notes
    folder: Path                # output folder (also the workspace)
    brief: str                  # full instructions, rendered by the app from templates
    parent_handle: str | None   # previous successful run, for engines that support linking

@dataclass(frozen=True)
class RunState:
    status: Literal["queued", "running", "done", "failed"]
    raw_status: str | None      # the engine's own status word, for display/debug
    summary: str | None
    error: str | None

class ResumeEngine(Protocol):
    id: str                     # "hermes", "none", later "claude-code", "codex", "api"
    label: str
    def status(self) -> EngineStatus: ...
    def submit(self, job: ResumeJob, idempotency_key: str) -> str: ...   # opaque handle
    def poll(self, handle: str) -> RunState: ...
```

Subprocess engines (later) will need persistent run records so that a restart doesn't orphan a running CLI.
`submit` returns a handle and `poll` is pull-based, so they fit without changing this interface.

```python
# jobtracker/ingest/sources.py
@dataclass(frozen=True)
class ReportFile:
    name: str; report_date: str; kind: str; path: Path; fmt: Literal["json", "markdown"]

class ReportSource(Protocol):
    def list_reports(self) -> list[ReportFile]: ...          # oldest first
    def parse(self, rf: ReportFile) -> tuple[list[JobRow], list[str]]: ...
```

`ReportDirSource` lists `report_*.md` and parses the `.json` sidecar when one sits next to the file (full values,
`status`). Otherwise it falls back to the markdown parser. The Reports page always renders the `.md`.

**DB migration.** `resume_request` gets `engine TEXT`, `engine_handle TEXT` and `engine_status TEXT`, copied from the
`kanban_*` columns (existing rows become `engine='hermes'`). `job` gets `source TEXT DEFAULT 'report'`.

**API changes** (docs/api.md updated in the same branch):
- ResumeInfo: `kanban_task_id`/`kanban_status` → `engine`, `engine_handle`, `engine_status`.
- `GET /api/settings` → `{"engine": {"id", "label", "available", "reason"}}`.
- `POST /api/jobs` `{url, company, title, where?, pay?, notes?, stage?}` → Job (`source: "manual"`,
  `date_found` = today, default stage `interested`). It dedupes on the normalised URL. The server never fetches the URL.
- The resume endpoints return **409 with the engine's reason** when the engine isn't available.

**Config:** `JOBTRACKER_ENGINE=auto|hermes|none` (default `auto`: Hermes when the CLI exists and the `jobsearch`
profile exists, otherwise `none`).

## 5. Decisions

### 5.1 Subscription sign-in (affects Phase 2, shapes the Phase 1 interface)
Checked against the providers' own docs:
- **Anthropic** (code.claude.com/docs/en/legal-and-compliance): third-party apps may **not** offer Claude.ai login or
  route requests through Free/Pro/Max credentials, and the Agent SDK requires API keys. However, an end user may
  **sign in to the unmodified Claude Code binary with their own subscription**, and a product may run Claude Code
  under Anthropic's Commercial Terms (binary unmodified, no reselling or intermediating usage).
  → A `ClaudeCodeEngine` that runs the user's own signed-in `claude` CLI appears to be the compliant way to use a
  subscription. Before distributing it, read the Commercial Terms or ask Anthropic.
- **OpenAI**: "Sign in with ChatGPT" with plan usage exists, but it's a limited trial for approved partners. The Codex
  CLI supports ChatGPT sign-in for local use → a `CodexEngine` follows the same pattern.
- An **API-key engine** stays the fallback that always works.

### 5.2 Brief ownership
The app keeps the instructions as templates (`jobtracker/briefs/*.md`). Hermes still gets `--skill resume-tailoring`,
and the brief tells any engine to follow `references/`-style honesty rules from the user's own documents. This is
what lets one brief work across engines later.

### 5.3 Generic skill template
`integrations/hermes/skills/resume-tailoring/` holds a **de-personalised** copy of the skill. It reads the user's
inventory, notes and template from configurable paths, and replaces James's scope rules with a user-authored
`never-claim.md`. James's own profile keeps its personal skill unchanged.

## 6. Tasks

| # | Task | Who | Depends |
|---|---|---|---|
| 1 | `engines/` package: base types, `HermesKanbanEngine` (from kanban.py), `NullEngine`, registry/auto-detect; DB migration; `app.py` → ResumeService; briefs → templates; update tests | me (trust boundary) | — |
| 2 | `ReportDirSource` with JSON sidecar parsing and markdown fallback + tests (fixtures: a real sidecar from the jobsearch test render) | delegate | 1 (interfaces only) |
| 3 | `POST /api/jobs` manual add + tests | delegate | 1 |
| 4 | UI: "Add job" form; engine-unavailable state (Tailor/Request changes disabled, with the reason); renamed resume fields; Settings badge | delegate | 1 |
| 5 | Docs: `docs/engines/hermes.md` setup guide, report schema doc, generic skill template | me (honesty rules need care) | 1 |
| 6 | Integration: full suite, lint, build, e2e with fake `hermes` and with `JOBTRACKER_ENGINE=none` | me | all |

Tasks 2–4 run in parallel and touch separate files.

## 7. Verification

- The existing 119 tests pass unchanged except for renamed fields.
- New tests: engine auto-detect; NullEngine → 409 with reason; migration of an existing DB that holds Kanban rows
  (your real DB copied); a sidecar wins over markdown and `still_open` updates `last_seen`; manual add dedupes and
  later merges with a report sighting.
- e2e: `start.sh` against a **copy** of the real data (your 2 done runs keep working, mapped to `engine=hermes`).
- Commit per task on the branch. Push the branch and ask before merging to `main`.

## 8. Risks / open questions

1. Anthropic's terms for running Claude Code inside another product can change. Re-check before Phase 2.
2. With the sidecar, ~60 jobs from 10-02 could finally get `last_seen` from 10-06 `still_open` entries. That's a
   visible data change (good, but expected).
3. The renamed API fields are a breaking change. That's fine here: the only client is our own UI, shipped in the same branch.

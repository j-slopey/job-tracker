"""Resume engines: whatever actually writes a tailored resume. The app only talks to this interface.

Today there is one implementation, `HermesKanbanEngine` (engines/hermes.py). The app owns *what* to do
(the brief, the folder, revision snapshots, the request rows); an engine owns *how* it runs.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

RunStatus = Literal["queued", "running", "done", "failed"]


class EngineError(RuntimeError):
    """The engine could not accept or report on a run. The message is safe to show the user."""


@dataclass(frozen=True)
class EngineStatus:
    available: bool
    reason: str | None = None  # one sentence for the UI when unavailable


@dataclass(frozen=True)
class ResumeJob:
    """One run to submit. Engine-independent."""

    kind: Literal["initial", "revision"]
    title: str  # short human label, e.g. "Tailor resume: Xaira — Robotics Engineer"
    brief: str  # full instructions, rendered by the app from briefs/*.md
    workspace: Path  # output folder; the engine must write the deliverables here
    idempotency_key: str  # unique per request; resubmitting the same key must not start a second run
    parent_handle: str | None = None  # last successful run of this job, for engines that can link runs


@dataclass(frozen=True)
class RunState:
    status: RunStatus
    raw_status: str | None  # the engine's own status word (stored as kanban_status for Hermes)
    summary: str | None
    error: str | None


class ResumeEngine(Protocol):
    id: str
    label: str

    def status(self) -> EngineStatus:
        """Cheap readiness check (no network). Called per request and by GET /api/settings."""
        ...

    def submit(self, job: ResumeJob) -> str:
        """Start a run; returns an opaque handle. Raises EngineError."""
        ...

    def poll(self, handle: str) -> RunState:
        """Current state of a run. Raises EngineError."""
        ...

"""The only module that talks to Hermes. Uses the public `hermes kanban` CLI (argv lists, no shell).

Kanban is Hermes's durable task board; the gateway's dispatcher spawns the assigned profile
(`jobsearch`) as a worker for each ready task. We create one task per resume request and poll it.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

ASSIGNEE = "jobsearch"
SKILL = "resume-tailoring"
MAX_RUNTIME = "90m"
CLI_TIMEOUT_S = 60

# Kanban task status -> ResumeInfo.status (docs/api.md)
_STATUS = {
    "triage": "queued",
    "todo": "queued",
    "ready": "queued",
    "running": "running",
    "review": "running",
    "done": "done",
    "blocked": "failed",
    "archived": "failed",
}

# Inherited from a Hermes session, these would pin the CLI to another board/task or shadow its venv.
_STRIP_ENV = ("PYTHONPATH", "HERMES_KANBAN_BOARD", "HERMES_KANBAN_TASK", "HERMES_KANBAN_WORKSPACE")


class KanbanError(RuntimeError):
    """The Hermes CLI failed; message is safe to show the user."""


@dataclass(frozen=True)
class TaskState:
    kanban_status: str
    status: str  # queued | running | done | failed
    summary: str | None
    error: str | None


def hermes_bin() -> str:
    found = shutil.which("hermes") or str(Path.home() / ".local" / "bin" / "hermes")
    return os.environ.get("JOBTRACKER_HERMES_BIN", found)


def clean_env() -> dict[str, str]:
    """os.environ minus variables that would pin the CLI to another board/task or shadow its venv."""
    return {k: v for k, v in os.environ.items() if k not in _STRIP_ENV}


class KanbanClient:
    def __init__(self, board: str | None = None, runner=subprocess.run):
        self.board = board if board is not None else os.environ.get("JOBTRACKER_KANBAN_BOARD") or None
        self._run = runner

    def _cli(self, *args: str) -> dict:
        argv = [hermes_bin(), "kanban"]
        if self.board:
            argv += ["--board", self.board]
        argv += list(args)
        env = clean_env()
        try:
            proc = self._run(
                argv, capture_output=True, text=True, timeout=CLI_TIMEOUT_S, env=env, check=False
            )
        except FileNotFoundError as e:
            raise KanbanError(f"hermes CLI not found ({argv[0]})") from e
        except subprocess.TimeoutExpired as e:
            raise KanbanError("hermes CLI timed out") from e
        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-3:]
            raise KanbanError(f"hermes kanban {args[0]} failed: {' | '.join(tail)[:500]}")
        try:
            return json.loads(proc.stdout)
        except json.JSONDecodeError as e:
            raise KanbanError(f"hermes kanban {args[0]} returned non-JSON output") from e

    def create_resume_task(
        self, *, title: str, body: str, workspace: Path, idempotency_key: str, parent: str | None = None
    ) -> str:
        parent_args = ["--parent", parent] if parent else []
        data = self._cli(
            "create", title,
            "--assignee", ASSIGNEE,
            "--skill", SKILL,
            "--body", body,
            "--workspace", f"dir:{workspace}",
            "--idempotency-key", idempotency_key,
            "--max-runtime", MAX_RUNTIME,
            "--created-by", "job-tracker",
            *parent_args,
            "--json",
        )  # fmt: skip
        task_id = data.get("id")
        if not isinstance(task_id, str) or not task_id.startswith("t_"):
            raise KanbanError("hermes kanban create returned no task id")
        return task_id

    def show(self, task_id: str) -> TaskState:
        data = self._cli("show", task_id, "--json")
        task = data.get("task") or {}
        raw = str(task.get("status") or "unknown")
        status = _STATUS.get(raw, "running")
        summary = data.get("latest_summary") or None
        error = None
        if status == "failed":
            error = task.get("last_failure_error") or summary or f"task {raw}"
        return TaskState(kanban_status=raw, status=status, summary=summary, error=error)

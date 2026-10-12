"""Hermes Kanban as a ResumeEngine: one Kanban task per run, assigned to the jobsearch profile."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import cast

from ..kanban import ASSIGNEE, KanbanClient, KanbanError, hermes_bin
from .base import EngineError, EngineStatus, ResumeJob, RunState, RunStatus

log = logging.getLogger("uvicorn.error")


def hermes_home() -> Path:
    return Path(os.environ.get("JOBTRACKER_HERMES_HOME", "~/.hermes")).expanduser()


class HermesKanbanEngine:
    id = "hermes"
    label = f"Hermes ({ASSIGNEE} profile)"

    def __init__(self, client: KanbanClient | None = None, check_install: bool = True):
        self.client = client if client is not None else KanbanClient()
        # Tests inject a fake client and have no real Hermes install to check.
        self.check_install = check_install

    def status(self) -> EngineStatus:
        if not self.check_install:
            return EngineStatus(True)
        exe = hermes_bin()
        if not (os.path.isfile(exe) and os.access(exe, os.X_OK)):
            return EngineStatus(False, f"hermes CLI not found ({exe})")
        if not (hermes_home() / "profiles" / ASSIGNEE).is_dir():
            return EngineStatus(False, f"the Hermes '{ASSIGNEE}' profile does not exist")
        return EngineStatus(True)

    def submit(self, job: ResumeJob) -> str:
        args = {
            "title": job.title,
            "body": job.brief,
            "workspace": job.workspace,
            "idempotency_key": job.idempotency_key,
        }
        try:
            try:
                return self.client.create_resume_task(**args, parent=job.parent_handle)
            except KanbanError:
                if not job.parent_handle:
                    raise
                # The parent card may have been archived or deleted; the link is a nice-to-have.
                log.warning("kanban create with --parent %s failed; retrying without", job.parent_handle)
                return self.client.create_resume_task(**args)
        except KanbanError as e:
            raise EngineError(str(e)) from e

    def poll(self, handle: str) -> RunState:
        try:
            st = self.client.show(handle)
        except KanbanError as e:
            raise EngineError(str(e)) from e
        return RunState(
            status=cast(RunStatus, st.status), raw_status=st.kanban_status, summary=st.summary, error=st.error
        )

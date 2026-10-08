"""KanbanClient argv/env/parsing, with a fake subprocess runner."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from jobtracker import resumes
from jobtracker.kanban import KanbanClient, KanbanError


class Runner:
    def __init__(self, stdout="", returncode=0, stderr="", exc=None):
        self.calls = []
        self.out, self.rc, self.err, self.exc = stdout, returncode, stderr, exc

    def __call__(self, argv, **kw):
        self.calls.append((argv, kw))
        if self.exc:
            raise self.exc
        return subprocess.CompletedProcess(argv, self.rc, self.out, self.err)


def test_create_builds_safe_argv_and_strips_env(monkeypatch):
    monkeypatch.setenv("PYTHONPATH", "/elsewhere")
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "other")
    run = Runner(stdout=json.dumps({"id": "t_1234abcd", "status": "ready"}))
    tid = KanbanClient(board="", runner=run).create_resume_task(
        title="Tailor resume: A; rm -rf ~", body="b", workspace=Path("/x/y"), idempotency_key="k1"
    )
    assert tid == "t_1234abcd"
    argv, kw = run.calls[0]
    assert argv[1:4] == ["kanban", "create", "Tailor resume: A; rm -rf ~"]  # one argv element, no shell
    assert ["--assignee", "jobsearch"] == argv[argv.index("--assignee") : argv.index("--assignee") + 2]
    assert "--skill" in argv and argv[argv.index("--skill") + 1] == "resume-tailoring"
    assert argv[argv.index("--workspace") + 1] == "dir:/x/y" and "--json" in argv
    assert "shell" not in kw and "PYTHONPATH" not in kw["env"] and "HERMES_KANBAN_BOARD" not in kw["env"]


def test_board_flag_when_configured():
    run = Runner(stdout=json.dumps({"id": "t_00000001"}))
    KanbanClient(board="jobtracker-test", runner=run).create_resume_task(
        title="t", body="b", workspace=Path("/x"), idempotency_key="k"
    )
    assert run.calls[0][0][1:4] == ["kanban", "--board", "jobtracker-test"]


@pytest.mark.parametrize(
    "runner,msg",
    [(Runner(returncode=1, stderr="unknown assignee"), "unknown assignee"),
     (Runner(stdout="not json"), "non-JSON"),
     (Runner(stdout=json.dumps({"title": "x"})), "no task id"),
     (Runner(exc=FileNotFoundError()), "not found"),
     (Runner(exc=subprocess.TimeoutExpired("hermes", 60)), "timed out")],
)  # fmt: skip
def test_create_errors_are_kanban_errors(runner, msg):
    with pytest.raises(KanbanError, match=msg):
        KanbanClient(board="", runner=runner).create_resume_task(
            title="t", body="b", workspace=Path("/x"), idempotency_key="k"
        )


@pytest.mark.parametrize(
    "raw,status",
    [("ready", "queued"), ("todo", "queued"), ("running", "running"), ("review", "running"),
     ("done", "done"), ("blocked", "failed"), ("archived", "failed")],
)  # fmt: skip
def test_show_maps_status(raw, status):
    err = "closed" if raw == "blocked" else None
    payload = {"task": {"id": "t_1", "status": raw, "last_failure_error": err}, "latest_summary": "sum"}
    st = KanbanClient(board="", runner=Runner(stdout=json.dumps(payload))).show("t_1")
    assert (st.kanban_status, st.status) == (raw, status)
    if raw == "blocked":
        assert st.error == "closed"


def test_folder_name_matches_skill_layout():
    assert resumes.folder_name("True Anomaly", "Software Engineer I, Perception (New Grad)") == (
        "true-anomaly_software-engineer-i-perception"
    )
    assert resumes.FOLDER_RE.match(resumes.folder_name("Ünïcode & Co.", "C++ / ROS 2 — Dev"))

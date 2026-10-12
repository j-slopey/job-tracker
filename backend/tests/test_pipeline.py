"""Pipeline stages + resume requests via HermesKanbanEngine with a fake Kanban client (no Hermes calls)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jobtracker.app import create_app
from jobtracker.engines import HermesKanbanEngine
from jobtracker.ingest import parse
from jobtracker.kanban import KanbanError, TaskState
from jobtracker.models import JobRow

BASE = "http://127.0.0.1:8765"
JSON = {"Origin": BASE, "Content-Type": "application/json"}
URL = "https://job-boards.greenhouse.io/acme/jobs/1"


class FakeKanban:
    def __init__(self):
        self.created: list[dict] = []
        self.states: dict[str, TaskState] = {}
        self.fail_create = False
        self.missing_parents: set[str] = set()

    def create_resume_task(self, *, title, body, workspace: Path, idempotency_key, parent=None):
        if self.fail_create:
            raise KanbanError("hermes kanban create failed: boom")
        if parent and parent in self.missing_parents:
            raise KanbanError(f"unknown parent {parent}")
        tid = f"t_{len(self.created):08x}"
        self.created.append(
            {"title": title, "body": body, "workspace": workspace, "key": idempotency_key, "parent": parent}
        )
        self.states[tid] = TaskState("ready", "queued", None, None)
        return tid

    def show(self, task_id):
        return self.states[task_id]


@pytest.fixture
def env(tmp_path, monkeypatch):
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "report_2026-10-06.md").write_text("A")
    rows = [
        JobRow(company="Acme Robotics", title="Robotics Engineer (New Grad)", url=URL, section="Top",
               source="card", verdict="Strong", appeal=3, where="Denver, CO", note="C++ depth",
               raw={"fit": "ROS2 sim work", "gap": "C++ depth", "resume": "`resume-robo` · Denver"}),
        JobRow(company="NoLink Co", title="SWE", url=None, section="Top", source="table"),
    ]  # fmt: skip
    monkeypatch.setattr(parse, "parse_report", lambda text: (rows, []))
    tailored = tmp_path / "tailored"
    tailored.mkdir()
    kanban = FakeKanban()
    app = create_app(
        db_path=tmp_path / "t.db",
        reports_dir=reports,
        static_dir=tmp_path / "nodist",
        access_token="tok",
        engine=HermesKanbanEngine(kanban, check_install=False),
        tailored_dir=tailored,
        poll_interval=None,
    )
    client = TestClient(app, base_url=BASE, client=("127.0.0.1", 1))
    client.post("/api/rescan", headers=JSON, json={})
    jobs = {j["company"]: j for j in client.get("/api/jobs").json()["jobs"]}
    return client, app, kanban, tailored, jobs


def test_new_jobs_start_found_with_no_resume(env):
    _, _, _, _, jobs = env
    j = jobs["Acme Robotics"]
    assert (j["stage"], j["notes"], j["stage_updated_at"], j["resume"]) == ("found", None, None, None)


def test_patch_stage_and_notes(env):
    client, _, _, _, jobs = env
    jid = jobs["Acme Robotics"]["id"]
    r = client.patch(f"/api/jobs/{jid}", headers=JSON, json={"stage": "interested"})
    assert r.status_code == 200 and r.json()["stage"] == "interested" and r.json()["stage_updated_at"]
    r = client.patch(f"/api/jobs/{jid}", headers=JSON, json={"notes": "ask about ROS 2"})
    assert r.json()["notes"] == "ask about ROS 2" and r.json()["stage"] == "interested"
    r = client.patch(f"/api/jobs/{jid}", headers=JSON, json={"stage": "found"})  # moving back is allowed
    assert r.json()["stage"] == "found"


@pytest.mark.parametrize("body", [{"stage": "nope"}, {"color": "red"}, {"notes": 5}])
def test_patch_rejects_bad_input(env, body):
    client, _, _, _, jobs = env
    assert (
        client.patch(f"/api/jobs/{jobs['Acme Robotics']['id']}", headers=JSON, json=body).status_code == 422
    )


def test_patch_unknown_job_404_and_origin_enforced(env):
    client, _, _, _, jobs = env
    assert client.patch("/api/jobs/99999", headers=JSON, json={"stage": "applied"}).status_code == 404
    bad = {"Origin": "https://evil.com", "Content-Type": "application/json"}
    assert client.patch(f"/api/jobs/{jobs['Acme Robotics']['id']}", headers=bad,
                        json={"stage": "applied"}).status_code == 403  # fmt: skip


def test_start_resume_creates_task_and_marks_interested(env):
    client, _, kanban, tailored, jobs = env
    jid = jobs["Acme Robotics"]["id"]
    r = client.post(f"/api/jobs/{jid}/resume", headers=JSON, json={})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["stage"] == "interested"
    assert j["resume"]["status"] == "queued" and j["resume"]["kanban_task_id"] == "t_00000000"
    assert j["resume"]["folder"] == "acme-robotics_robotics-engineer"
    call = kanban.created[0]
    assert call["workspace"] == tailored / "acme-robotics_robotics-engineer" and call["workspace"].is_dir()
    assert URL in call["body"] and "resume-robo" in call["body"] and "ROS2 sim work" in call["body"]
    assert call["key"].startswith(f"jobtracker-resume:{jid}:")
    # second click while queued -> 409, no second task
    assert client.post(f"/api/jobs/{jid}/resume", headers=JSON, json={}).status_code == 409
    assert len(kanban.created) == 1


def test_resume_requires_url_and_reports_cli_failure(env):
    client, _, kanban, _, jobs = env
    assert (
        client.post(f"/api/jobs/{jobs['NoLink Co']['id']}/resume", headers=JSON, json={}).status_code == 422
    )
    kanban.fail_create = True
    jid = jobs["Acme Robotics"]["id"]
    r = client.post(f"/api/jobs/{jid}/resume", headers=JSON, json={})
    assert r.status_code == 503 and "boom" in r.json()["detail"]
    # the reserved row was rolled back, so a retry is possible
    kanban.fail_create = False
    assert client.post(f"/api/jobs/{jid}/resume", headers=JSON, json={}).status_code == 200


def test_refresh_tracks_running_then_done_with_files(env):
    client, app, kanban, tailored, jobs = env
    jid = jobs["Acme Robotics"]["id"]
    tid = client.post(f"/api/jobs/{jid}/resume", headers=JSON, json={}).json()["resume"]["kanban_task_id"]
    kanban.states[tid] = TaskState("running", "running", None, None)
    app.state.refresh_resumes()
    assert client.get("/api/jobs").json()["jobs"][0]["resume"]["status"] == "running"
    folder = tailored / "acme-robotics_robotics-engineer"
    for name in ("tailoring-notes.md", "James_Slopey_Resume_Acme.pdf", "posting.md", "x.aux", "build.log"):
        (folder / name).write_text("x")
    kanban.states[tid] = TaskState("done", "done", "Good fit; PDF ready", None)
    app.state.refresh_resumes()
    res = next(j for j in client.get("/api/jobs").json()["jobs"] if j["id"] == jid)["resume"]
    assert res["status"] == "done" and res["summary"] == "Good fit; PDF ready"
    assert [f["name"] for f in res["files"]] == [
        "James_Slopey_Resume_Acme.pdf", "tailoring-notes.md", "posting.md"]  # fmt: skip
    pdf = client.get(res["files"][0]["url"])
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    assert pdf.headers["content-disposition"].startswith("inline")
    md = client.get(res["files"][1]["url"])
    assert (
        md.headers["content-type"].startswith("text/plain")
        and md.headers["x-content-type-options"] == "nosniff"
    )
    # done -> re-run allowed, into the same folder
    again = client.post(f"/api/jobs/{jid}/resume", headers=JSON, json={}).json()["resume"]
    assert again["status"] == "queued" and again["folder"] == "acme-robotics_robotics-engineer"


def test_failed_task_surfaces_error(env):
    client, app, kanban, _, jobs = env
    jid = jobs["Acme Robotics"]["id"]
    tid = client.post(f"/api/jobs/{jid}/resume", headers=JSON, json={}).json()["resume"]["kanban_task_id"]
    kanban.states[tid] = TaskState("blocked", "failed", None, "posting closed")
    app.state.refresh_resumes()
    res = client.get("/api/jobs").json()["jobs"][0]["resume"]
    assert (res["status"], res["error"]) == ("failed", "posting closed")


def test_existing_folder_on_disk_is_linked(env, tmp_path):
    client, _, _, tailored, _ = env
    d = tailored / "acme_robotics-engineer"
    d.mkdir()
    (d / "posting.md").write_text(f"# Posting\n\nURL: {URL}/?gh_src=abc\n")
    (d / "James_Slopey_Resume_Acme.pdf").write_text("%PDF")
    j = next(j for j in client.get("/api/jobs").json()["jobs"] if j["company"] == "Acme Robotics")
    assert j["resume"]["status"] == "existing" and j["resume"]["folder"] == "acme_robotics-engineer"
    assert j["resume"]["files"][0]["name"] == "James_Slopey_Resume_Acme.pdf"


@pytest.mark.parametrize(
    "path",
    ["/api/resume-files/acme/..%2F..%2Fsecret.pdf", "/api/resume-files/../x/a.pdf",
     "/api/resume-files/acme/a.sh", "/api/resume-files/Acme/a.pdf", "/api/resume-files/acme/missing.pdf"],
)  # fmt: skip
def test_resume_files_rejects_bad_paths(env, path):
    client, _, _, tailored, _ = env
    (tailored / "acme").mkdir()
    (tailored / "acme" / "a.sh").write_text("x")
    assert client.get(path).status_code == 404


def test_resume_files_rejects_symlink_escape(env, tmp_path):
    client, _, _, tailored, _ = env
    (tmp_path / "secret.pdf").write_text("s")
    (tailored / "acme").mkdir()
    (tailored / "acme" / "leak.pdf").symlink_to(tmp_path / "secret.pdf")
    assert client.get("/api/resume-files/acme/leak.pdf").status_code == 404

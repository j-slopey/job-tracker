"""Resume revisions: feedback -> snapshot -> child Kanban task; versions + history in the API."""

from __future__ import annotations

import pytest

from jobtracker.kanban import TaskState
from tests.test_pipeline import JSON, env  # noqa: F401  (pytest fixture re-export)

FOLDER = "acme-robotics_robotics-engineer-new-grad_1"
PDF = "James_Slopey_Resume_Acme.pdf"


def _job(client, jid):
    return next(j for j in client.get("/api/jobs").json()["jobs"] if j["id"] == jid)


@pytest.fixture
def done_draft(env):  # noqa: F811
    """A first draft that finished: PDF + tex + notes in the folder, Kanban task done."""
    client, app, kanban, tailored, jobs = env
    jid = jobs["Acme Robotics"]["id"]
    tid = client.post(f"/api/jobs/{jid}/resume", headers=JSON, json={}).json()["resume"]["kanban_task_id"]
    folder = tailored / FOLDER
    (folder / PDF).write_text("draft-1")
    (folder / "resume.tex").write_text("tex-1")
    (folder / "tailoring-notes.md").write_text("notes-1")
    kanban.states[tid] = TaskState("done", "done", "Good fit; v1", None)
    app.state.refresh_resumes()
    return client, app, kanban, tailored, jid, tid


def test_revise_snapshots_and_creates_child_task(done_draft):
    client, _, kanban, tailored, jid, first_tid = done_draft
    r = client.post(
        f"/api/jobs/{jid}/resume/revise", headers=JSON, json={"feedback": "  Lead with Gazebo.  "}
    )
    assert r.status_code == 200, r.text
    res = r.json()["resume"]
    assert (res["status"], res["kind"], res["revision"], res["feedback"]) == (
        "queued",
        "revision",
        1,
        "Lead with Gazebo.",
    )
    # snapshot of the draft the revision starts from
    v1 = tailored / FOLDER / "versions" / "v1"
    assert (v1 / PDF).read_text() == "draft-1" and (v1 / "resume.tex").read_text() == "tex-1"
    assert [v["name"] for v in res["versions"]] == ["v1"]
    assert res["versions"][0]["files"][0]["url"] == f"/api/resume-files/{FOLDER}/versions/v1/{PDF}"
    # child task: same folder, parent = first task, feedback + snapshot in the body
    call = kanban.created[-1]
    assert call["parent"] == first_tid and call["workspace"] == tailored / FOLDER
    assert call["title"].startswith("Revise resume:")
    assert (
        "Lead with Gazebo." in call["body"]
        and "versions/v1/" in call["body"]
        and "REVISION 1" in call["body"]
    )
    assert [h["kind"] for h in res["history"]] == ["revision", "initial"]
    # versioned file is served
    got = client.get(res["versions"][0]["files"][0]["url"])
    assert got.status_code == 200 and got.text == "draft-1"


def test_second_revision_numbers_and_snapshots_again(done_draft):
    client, app, kanban, tailored, jid, _ = done_draft
    client.post(f"/api/jobs/{jid}/resume/revise", headers=JSON, json={"feedback": "one"})
    rev1 = kanban.created[-1]
    (tailored / FOLDER / PDF).write_text("draft-2")
    kanban.states[f"t_{len(kanban.created) - 1:08x}"] = TaskState("done", "done", "applied", None)
    app.state.refresh_resumes()
    assert _job(client, jid)["resume"]["status"] == "done"
    res = client.post(f"/api/jobs/{jid}/resume/revise", headers=JSON, json={"feedback": "two"}).json()[
        "resume"
    ]
    assert res["revision"] == 2 and [v["name"] for v in res["versions"]] == ["v2", "v1"]
    assert (tailored / FOLDER / "versions" / "v2" / PDF).read_text() == "draft-2"
    assert kanban.created[-1]["parent"] == f"t_{kanban.created.index(rev1):08x}"
    assert "REVISION 2" in kanban.created[-1]["body"]


@pytest.mark.parametrize("body", [{}, {"feedback": ""}, {"feedback": "   "}, {"feedback": 5},
                                  {"feedback": "x" * 4001}])  # fmt: skip
def test_revise_validates_feedback(done_draft, body):
    client, _, _, _, jid, _ = done_draft
    assert client.post(f"/api/jobs/{jid}/resume/revise", headers=JSON, json=body).status_code == 422


def test_revise_409_while_running_or_without_draft(env):  # noqa: F811
    client, _, _, _, jobs = env
    jid = jobs["Acme Robotics"]["id"]
    fb = {"feedback": "x"}
    assert (
        client.post(f"/api/jobs/{jid}/resume/revise", headers=JSON, json=fb).status_code == 409
    )  # no resume
    client.post(f"/api/jobs/{jid}/resume", headers=JSON, json={})
    assert client.post(f"/api/jobs/{jid}/resume/revise", headers=JSON, json=fb).status_code == 409  # queued


def test_cli_failure_rolls_back_snapshot_and_row(done_draft):
    client, _, kanban, tailored, jid, _ = done_draft
    kanban.fail_create = True
    r = client.post(f"/api/jobs/{jid}/resume/revise", headers=JSON, json={"feedback": "x"})
    assert r.status_code == 503
    assert not (tailored / FOLDER / "versions" / "v1").exists()
    res = _job(client, jid)["resume"]
    assert res["status"] == "done" and res["revision"] == 0 and res["versions"] == []


def test_missing_parent_falls_back_to_unlinked_task(done_draft):
    client, _, kanban, _, jid, first_tid = done_draft
    kanban.missing_parents.add(first_tid)
    r = client.post(f"/api/jobs/{jid}/resume/revise", headers=JSON, json={"feedback": "x"})
    assert r.status_code == 200 and kanban.created[-1]["parent"] is None


def test_revise_existing_folder_without_app_history(env):  # noqa: F811
    client, _, kanban, tailored, jobs = env
    d = tailored / "acme_old"
    d.mkdir()
    (d / "posting.md").write_text("URL: https://job-boards.greenhouse.io/acme/jobs/1\n")
    (d / PDF).write_text("old")
    jid = jobs["Acme Robotics"]["id"]
    assert _job(client, jid)["resume"]["kind"] == "existing"
    res = client.post(f"/api/jobs/{jid}/resume/revise", headers=JSON, json={"feedback": "x"}).json()["resume"]
    assert res["folder"] == "acme_old" and res["kind"] == "revision" and res["revision"] == 1
    assert kanban.created[-1]["parent"] is None and (d / "versions" / "v1" / PDF).exists()


@pytest.mark.parametrize("path", [
    f"/api/resume-files/{FOLDER}/versions/1/{PDF}",
    f"/api/resume-files/{FOLDER}/versions/v1/..%2F..%2Fx.pdf",
    f"/api/resume-files/{FOLDER}/versions/v1/{PDF}.sh",
    f"/api/resume-files/{FOLDER}/versions/v9/{PDF}",
])  # fmt: skip
def test_version_files_reject_bad_paths(done_draft, path):
    client, _, _, _, jid, _ = done_draft
    client.post(f"/api/jobs/{jid}/resume/revise", headers=JSON, json={"feedback": "x"})
    assert client.get(path).status_code == 404


def test_failed_revision_can_be_retried_with_same_number_and_last_done_parent(done_draft):
    client, app, kanban, _, jid, first_tid = done_draft
    rev = client.post(f"/api/jobs/{jid}/resume/revise", headers=JSON, json={"feedback": "one"}).json()[
        "resume"
    ]
    kanban.states[rev["kanban_task_id"]] = TaskState("blocked", "failed", None, "build failed")
    app.state.refresh_resumes()
    failed = _job(client, jid)["resume"]
    assert (failed["status"], failed["kind"], failed["revision"]) == ("failed", "revision", 0)
    retry = client.post(f"/api/jobs/{jid}/resume/revise", headers=JSON, json={"feedback": "one"})
    assert retry.status_code == 200, retry.text
    res = retry.json()["resume"]
    assert res["revision"] == 1 and "REVISION 1" in kanban.created[-1]["body"]
    assert kanban.created[-1]["parent"] == first_tid  # last task that finished, not the failed one
    assert [v["name"] for v in res["versions"]] == ["v2", "v1"]


def test_failed_first_draft_cannot_be_revised(env):  # noqa: F811
    client, app, kanban, tailored, jobs = env
    jid = jobs["Acme Robotics"]["id"]
    tid = client.post(f"/api/jobs/{jid}/resume", headers=JSON, json={}).json()["resume"]["kanban_task_id"]
    (tailored / FOLDER / "partial.tex").write_text("half")
    kanban.states[tid] = TaskState("blocked", "failed", None, "posting closed")
    app.state.refresh_resumes()
    r = client.post(f"/api/jobs/{jid}/resume/revise", headers=JSON, json={"feedback": "x"})
    assert r.status_code == 409

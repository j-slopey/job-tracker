"""KanbanClient argv/env/parsing, with a fake subprocess runner."""

from __future__ import annotations

import json
import re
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


def test_folder_name_layout():
    assert (
        resumes.folder_name(
            "True Anomaly",
            "Software Engineer I, Perception (New Grad)",
            "https://job-boards.greenhouse.io/trueanomalyinc/jobs/5221970007",
        )
        == "true-anomaly_swe-i-perception-new-grad_5221970007"
    )
    assert resumes.FOLDER_RE.match(resumes.folder_name("Ünïcode & Co.", "C++ / ROS 2 — Dev", "not a url"))


@pytest.mark.parametrize(
    "company, slug",
    [
        ("Amazon", "amazon"),
        ("Amazon Robotics", "amazon"),
        ("Amazon (Prime Video Sports)", "amazon"),
        ("Amazon Lab126", "amazon"),
        ("AWS", "amazon"),
        ("Southwest Research Institute (SwRI)", "swri"),
        ("Katalyst Space Technologies", "katalyst"),
        ("True Anomaly", "true-anomaly"),
        ("Swarm Aero, Inc.", "swarm-aero"),
        ("Xaira Therapeutics", "xaira-therapeutics"),
        ("Amazonia Corp", "amazonia"),  # only "amazon" or "amazon-…", not every prefix match
    ],
)
def test_employer_slug_aliases(company, slug):
    assert resumes.employer_slug(company) == slug


@pytest.mark.parametrize(
    "title, slug",
    [
        ("Software Development Engineer, ROBOTICS, Early Career - 2027", "sde-robotics-early-career"),
        ("Software Dev Engineer - II , Live Events Advertising", "sde-ii-live-events-advertising"),
        ("Software Engineer, C++ (Simulations)", "swe-cpp-simulations"),
        ("Autonomy and Robotics Engineer", "autonomy-robotics-engineer"),
        ("Computer Scientist / Engineer / Research Engineer - Robotic Autonomy",
         "computer-scientist-robotic-autonomy"),
        ("General Opportunity", "general-opportunity"),
        ("Machine Learning Engineer", "ml-engineer"),
    ],
)  # fmt: skip
def test_role_slug_abbreviates(title, slug):
    assert resumes.role_slug(title) == slug


def test_role_slug_caps_length_and_drops_optional_noise_only_when_needed():
    long = "Senior Staff Software Engineer, Perception and Localization Platform Infrastructure (New Grad)"
    s = resumes.role_slug(long)
    assert len(s) <= resumes.ROLE_MAX and not s.endswith("-") and "new-grad" not in s
    assert s.startswith("senior-staff-swe-perception")
    assert resumes.role_slug("Software Engineer (New Grad)") == "swe-new-grad"


@pytest.mark.parametrize(
    "url, pid",
    [
        ("https://www.amazon.jobs/en/jobs/10567489/software-development-engineer-robotics", "10567489"),
        ("https://job-boards.greenhouse.io/katalyst/jobs/6176710004", "6176710004"),
        ("https://boards.greenhouse.io/spacex/jobs/8829309002?gh_jid=8829309002", "8829309002"),
        ("https://careers.example.com/open-roles?gh_jid=4455667", "4455667"),
        ("https://jobs.ashbyhq.com/voxel/2ec1c770-de05-4812-b782-5794297689cd", "2ec1c770"),
        ("https://jobs.lever.co/acme/7D3783C5-f98c-4def-8c33-6de907aab30e/apply", "7d3783c5"),
        ("https://cat.wd5.myworkdayjobs.com/CaterpillarCareers/job/Mossville-Illinois/"
         "Autonomy-and-Robotics-Engineer_R0000392427", "r0000392427"),
        ("https://nvidia.wd5.myworkdayjobs.com/en-US/NVIDIAExternal/job/Santa-Clara/Engineer_JR1987654",
         "jr1987654"),
        ("https://recruiting.ultipro.com/ACM1000/JobBoard/abc/OpportunityDetail?"
         "opportunityId=AB12CD34-0000-1111-2222-333344445555", "ab12cd34"),
        ("https://resapp.swri.org/ResApp/Job_Details.aspx?JOB_CD=10-01554&JOB_TITLE=X", "10-01554"),
        ("https://careers.example.com/jobs/engineering/98765", "98765"),
    ],
)  # fmt: skip
def test_posting_id_patterns(url, pid):
    assert resumes.posting_id(url) == pid


def test_posting_id_hash_fallback_uses_normalized_url():
    a = resumes.posting_id("https://www.example.com/careers/robotics-engineer/?utm_source=x")
    b = resumes.posting_id("http://example.com/careers/robotics-engineer")
    assert a == b and re.fullmatch(r"[0-9a-f]{8}", a)
    assert a != resumes.posting_id("https://example.com/careers/perception-engineer")


def test_same_title_postings_get_different_folders():
    a = resumes.folder_name("Amazon", "SDE I", "https://www.amazon.jobs/en/jobs/111/sde-i")
    b = resumes.folder_name("Amazon Robotics", "SDE I", "https://www.amazon.jobs/en/jobs/222/sde-i")
    assert a == "amazon_sde-i_111" and b == "amazon_sde-i_222"


def test_existing_folders_matches_new_layout_by_url(tmp_path):
    url = "https://jobs.ashbyhq.com/voxel/2ec1c770-de05-4812-b782-5794297689cd"
    name = resumes.folder_name("Voxel", "General Opportunity", url)
    assert name == "voxel_general-opportunity_2ec1c770"
    (tmp_path / name).mkdir()
    (tmp_path / name / "posting.md").write_text(f"# Voxel — General Opportunity\n\n- URL: {url}\n")
    assert resumes.existing_folders(tmp_path) == {resumes.normalize_url(url): name}

"""Phase 1 API: settings, engine availability, Add job by URL (preview + create), briefs, report merge."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jobtracker import resumes
from jobtracker.addjob.fetch import BlockedURL
from jobtracker.app import create_app
from jobtracker.engines import EngineStatus, HermesKanbanEngine
from jobtracker.ingest import parse
from jobtracker.models import JobRow
from tests.test_pipeline import FakeKanban

BASE = "http://127.0.0.1:8765"
JSON = {"Origin": BASE, "Content-Type": "application/json"}
GH = "https://job-boards.greenhouse.io/xaira/jobs/1"


class DownEngine(HermesKanbanEngine):
    def status(self) -> EngineStatus:
        return EngineStatus(False, "hermes CLI not found (/nope/hermes)")


def fake_preview(url: str) -> dict:
    if url.startswith("http://10."):
        raise BlockedURL("10.0.0.1 points to a private or local address; refusing to fetch it")
    return {
        "draft": {"url": url, "company": "Xaira", "title": "Robotics Engineer", "where": "SF", "pay": None,
                  "closed": False, "posting_text": "We build robots."},
        "sources": ["greenhouse-api"],
        "warnings": [],
    }  # fmt: skip


def make(tmp_path, monkeypatch, *, engine=None, rows=None):
    reports = tmp_path / "reports"
    reports.mkdir(exist_ok=True)
    monkeypatch.setattr(parse, "parse_report", lambda text: (rows or [], []))
    tailored = tmp_path / "tailored"
    tailored.mkdir(exist_ok=True)
    kanban = FakeKanban()
    app = create_app(
        db_path=tmp_path / "t.db",
        reports_dir=reports,
        static_dir=tmp_path / "nodist",
        access_token="tok",
        engine=engine or HermesKanbanEngine(kanban, check_install=False),
        tailored_dir=tailored,
        poll_interval=None,
        previewer=fake_preview,
    )
    return TestClient(app, base_url=BASE, client=("127.0.0.1", 1)), kanban, reports, tailored


NEW = {"url": GH, "company": " Xaira ", "title": "Robotics Engineer", "where": "SF", "pay": "$150k",
       "posting_text": "We build robots."}  # fmt: skip


def test_settings_reports_engine_and_llm(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBTRACKER_EXTRACT_LLM", "0")
    client, *_ = make(tmp_path, monkeypatch, engine=DownEngine(FakeKanban()))
    s = client.get("/api/settings").json()
    assert s["engine"] == {"id": "hermes", "label": "Hermes (jobsearch profile)", "available": False,
                           "reason": "hermes CLI not found (/nope/hermes)"}  # fmt: skip
    assert s["extract_llm"]["available"] is False and s["extract_llm"]["model"]


def test_resume_actions_409_when_engine_unavailable(tmp_path, monkeypatch):
    kanban = FakeKanban()
    client, *_ = make(tmp_path, monkeypatch, engine=DownEngine(kanban))
    jid = client.post("/api/jobs", headers=JSON, json=NEW).json()["id"]
    r = client.post(f"/api/jobs/{jid}/resume", headers=JSON, json={})
    assert r.status_code == 409 and r.json()["detail"] == "hermes CLI not found (/nope/hermes)"
    r = client.post(f"/api/jobs/{jid}/resume/revise", headers=JSON, json={"feedback": "x"})
    assert r.status_code == 409 and kanban.created == []


def test_hermes_engine_status_checks_install(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBTRACKER_HERMES_BIN", str(tmp_path / "missing"))
    assert HermesKanbanEngine(FakeKanban()).status().available is False
    exe = tmp_path / "hermes"
    exe.write_text("#!/bin/sh\n")
    exe.chmod(0o755)
    monkeypatch.setenv("JOBTRACKER_HERMES_BIN", str(exe))
    monkeypatch.setenv("JOBTRACKER_HERMES_HOME", str(tmp_path / "home"))
    st = HermesKanbanEngine(FakeKanban()).status()
    assert not st.available and "jobsearch" in st.reason
    (tmp_path / "home" / "profiles" / "jobsearch").mkdir(parents=True)
    assert HermesKanbanEngine(FakeKanban()).status().available


def test_preview_endpoint(tmp_path, monkeypatch):
    client, *_ = make(tmp_path, monkeypatch)
    r = client.post("/api/jobs/preview", headers=JSON, json={"url": GH})
    assert r.status_code == 200
    body = r.json()
    assert body["draft"]["company"] == "Xaira" and body["existing_job_id"] is None
    assert client.get("/api/jobs").json()["jobs"] == []  # preview never creates anything
    r = client.post("/api/jobs/preview", headers=JSON, json={"url": "http://10.0.0.1/admin"})
    assert r.status_code == 422 and "private" in r.json()["detail"]
    assert client.post("/api/jobs/preview", headers=JSON, json={}).status_code == 422
    jid = client.post("/api/jobs", headers=JSON, json=NEW).json()["id"]
    # Same posting, different spelling of the URL -> recognised as tracked.
    again = client.post("/api/jobs/preview", headers=JSON, json={"url": GH + "/?utm_source=x"}).json()
    assert again["existing_job_id"] == jid


def test_preview_needs_origin_like_every_mutation(tmp_path, monkeypatch):
    client, *_ = make(tmp_path, monkeypatch)
    r = client.post("/api/jobs/preview", headers={"Content-Type": "application/json"}, json={"url": GH})
    assert r.status_code == 403


def test_create_job(tmp_path, monkeypatch):
    client, *_ = make(tmp_path, monkeypatch)
    r = client.post("/api/jobs", headers=JSON, json=NEW)
    assert r.status_code == 201
    j = r.json()
    assert (j["company"], j["source"], j["stage"], j["has_posting_text"]) == (
        "Xaira",
        "manual",
        "interested",
        True,
    )
    assert j["date_found"] == j["last_seen"] and j["labels"] == [] and j["report_count"] == 0
    assert [x["id"] for x in client.get("/api/jobs").json()["jobs"]] == [j["id"]]
    dup = client.post("/api/jobs", headers=JSON, json={**NEW, "url": GH.replace("https", "http") + "/"})
    assert dup.status_code == 409 and dup.json() == {"detail": "already tracked", "existing_job_id": j["id"]}


def test_create_job_with_stage_and_notes(tmp_path, monkeypatch):
    client, *_ = make(tmp_path, monkeypatch)
    j = client.post("/api/jobs", headers=JSON, json={**NEW, "stage": "applied", "notes": "referral"}).json()
    assert (j["stage"], j["notes"]) == ("applied", "referral")


@pytest.mark.parametrize(
    "patch",
    [
        {"company": "  "},
        {"title": None},
        {"url": "ftp://x/y"},
        {"url": "javascript:alert(1)"},
        {"stage": "hired"},
        {"company": "x" * 201},
        {"posting_text": "x" * 100_001},
        {"pay": 150000},
        {"verdict": "Strong"},
    ],
)
def test_create_job_validation(tmp_path, monkeypatch, patch):
    client, *_ = make(tmp_path, monkeypatch)
    body = {k: v for k, v in {**NEW, **patch}.items()}
    assert client.post("/api/jobs", headers=JSON, json=body).status_code == 422


def test_manual_job_gets_posting_copy_in_resume_brief(tmp_path, monkeypatch):
    client, kanban, _, tailored = make(tmp_path, monkeypatch)
    jid = client.post("/api/jobs", headers=JSON, json=NEW).json()["id"]
    j = client.post(f"/api/jobs/{jid}/resume", headers=JSON, json={}).json()
    copy = tailored / j["resume"]["folder"] / resumes.POSTING_COPY
    assert copy.read_text().startswith(f"Source: {GH}") and "We build robots." in copy.read_text()
    assert str(copy) in kanban.created[0]["body"]


def test_report_job_brief_has_no_posting_copy(tmp_path, monkeypatch):
    rows = [
        JobRow(company="Acme", title="SWE", url="https://jobs.lever.co/acme/1", section="Top", source="table")
    ]
    client, kanban, reports, _ = make(tmp_path, monkeypatch, rows=rows)
    (reports / "report_2026-10-06.md").write_text("A")
    client.post("/api/rescan", headers=JSON, json={})
    jid = client.get("/api/jobs").json()["jobs"][0]["id"]
    client.post(f"/api/jobs/{jid}/resume", headers=JSON, json={})
    assert "saved when James added" not in kanban.created[0]["body"]


def test_manual_job_merges_with_later_report_sighting(tmp_path, monkeypatch):
    rows = [JobRow(company="Xaira Therapeutics", title="Robotics Engineer", url=GH, section="Top picks",
                   source="card", verdict="Strong", appeal=8, where="South San Francisco, CA")]  # fmt: skip
    client, _, reports, _ = make(tmp_path, monkeypatch, rows=rows)
    created = client.post("/api/jobs", headers=JSON, json={**NEW, "notes": "mine"}).json()
    client.patch(f"/api/jobs/{created['id']}", headers=JSON, json={"stage": "applied"})
    (reports / "report_2030-01-05.md").write_text("A")  # a later report sees the same posting
    client.post("/api/rescan", headers=JSON, json={})
    jobs = client.get("/api/jobs").json()["jobs"]
    assert len(jobs) == 1
    j = jobs[0]
    assert (
        j["id"] == created["id"]
        and j["source"] == "manual"
        and (j["stage"], j["notes"]) == ("applied", "mine")
    )
    assert (j["verdict"], j["company"], j["report_count"]) == ("Strong", "Xaira Therapeutics", 1)
    assert j["date_found"] == created["date_found"] and j["last_seen"] == "2030-01-05"
    assert j["has_posting_text"] is True


def test_briefs_render_every_placeholder():
    job = {"company": "Acme", "title": "SWE", "url": "https://x.test/1"}
    body = resumes.task_body(job, Path("/t/acme_swe"), {"Where": "Denver"}, posting_copy=Path("/t/p.txt"))
    rev = resumes.revision_body(job, Path("/t/acme_swe"), "cost $5 {x}", 3, "v2")
    for text in (body, rev):
        assert "${" not in text and "Acme — SWE" in text
    assert "/t/p.txt" in body and "- Where: Denver" in body
    assert "REVISION 3" in rev and "versions/v2/" in rev and "cost $5 {x}" in rev

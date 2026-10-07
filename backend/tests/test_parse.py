"""Golden tests for the report parser against copies of the two real reports, plus synthetic cases."""

from __future__ import annotations

from pathlib import Path

import pytest

from jobtracker.ingest.parse import parse_report
from jobtracker.models import VERDICTS

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def r1002():
    return parse_report((FIXTURES / "report_2026-10-02.md").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def r1006():
    return parse_report((FIXTURES / "report_2026-10-06.md").read_text(encoding="utf-8"))


def _one(rows, **match):
    found = [r for r in rows if all(getattr(r, k) == v for k, v in match.items())]
    assert len(found) == 1, found
    return found[0]


# --- golden: report_2026-10-06 -------------------------------------------------------------------


def test_1006_counts(r1006):
    rows, warnings = r1006
    tables = [r for r in rows if r.source == "table"]
    cards = [r for r in rows if r.source == "card"]
    assert (len(tables), len(cards), len(rows)) == (58, 12, 70)
    assert len({r.url for r in tables}) == 57
    assert warnings == []


def test_1006_hudl_table_row(r1006):
    r = _one(r1006[0], company="Hudl", title="Information Security Analyst")
    assert r.source == "table"
    assert r.verdict == "Reach"
    assert r.appeal == 6
    assert r.labels == ("below floor",)
    assert r.section == "🏈 Football watch"
    assert r.where is not None and r.where.startswith("Lincoln, NE")
    assert r.url == "https://job-boards.greenhouse.io/hudl/jobs/8204033"


def test_1006_spacex_cpp_card(r1006):
    r = _one(r1006[0], company="SpaceX", title="Software Engineer, C++ (Simulations)", source="card")
    assert r.verdict == "Strong"
    assert r.appeal == 3
    assert r.labels == ("dual-use",)
    assert r.pay == "$125,000 - $160,000"
    assert r.where == "Hawthorne, CA"
    assert r.note is not None and r.note.startswith("Distributed systems depth")
    assert r.section == "Top picks — technical fit (robotics / sim / CV)"
    assert set(r.raw) == {"heading", "meta", "fit", "gap", "resume"}
    assert r.raw["heading"].startswith("**2. [SpaceX")


def test_1006_card_without_labels_and_unlisted_pay(r1006):
    cubs = _one(r1006[0], company="Chicago Cubs", source="card")
    assert cubs.pay == "unlisted" and cubs.labels == ("salary unlisted",)
    dolby = _one(r1006[0], company="Dolby Laboratories", source="card")
    assert dolby.labels == () and dolby.appeal == 5 and dolby.verdict == "Good"


def test_1006_all_verdicts_valid_and_appeal_set(r1006):
    rows = r1006[0]
    assert all(r.verdict in VERDICTS for r in rows)
    assert all(r.appeal is not None for r in rows)


# --- golden: report_2026-10-02 -------------------------------------------------------------------


def test_1002_counts(r1002):
    rows, warnings = r1002
    tables = [r for r in rows if r.source == "table"]
    cards = [r for r in rows if r.source == "card"]
    assert (len(tables), len(cards), len(rows)) == (52, 10, 62)
    assert warnings == []


@pytest.mark.parametrize(
    "company",
    ["Noble Machines (Under Control Robotics)", "Southwest Research Institute (SwRI)", "Voxel"],
)
def test_1002_cards_strong_from_section_heading(r1002, company):
    r = _one(r1002[0], company=company)
    assert r.source == "card"
    assert r.verdict == "Strong"
    assert r.section == "Top roles (Strong)"


def test_1002_anduril_card_meta(r1002):
    r = _one(r1002[0], company="Anduril", title="Software Engineer, Tracking", source="card")
    assert r.where == "Broomfield, Colorado, United States; Fort Collins, Colorado, United States"
    assert r.pay == "$111,000 — $147,000"
    assert r.labels == ("clearance-sponsored",)
    assert r.appeal is None
    assert r.note is not None and r.note.startswith("Kalman filter in your project")


def test_1002_colorado_table_anduril(r1002):
    r = _one(r1002[0], company="Anduril", title="Software Engineer, Tracking", source="table")
    assert r.verdict == "Strong"
    assert r.where is None
    assert r.note == "TS/SCI sponsored."
    assert r.labels == ("clearance-sponsored",)
    assert r.section == "Colorado watch (every Front Range role I scored)"
    assert r.raw["Verdict"] == "Strong"


def test_1002_empty_labels_cell(r1002):
    r = _one(r1002[0], company="Navflex", source="table")
    assert r.labels == ()
    assert r.verdict == "Good"


def test_1002_main_gap_maps_to_note(r1002):
    r = _one(r1002[0], company="HavocAI", source="table")
    assert r.section == "Other US roles — Good and Reach"
    assert r.note == "50–75% travel."
    assert r.where == "Remote (US)"
    assert r.raw["Main gap"] == "50–75% travel."


def test_market_intel_and_run_log_tables_yield_no_rows(r1002, r1006):
    for rows, _ in (r1002, r1006):
        assert all(r.section not in ("Run log", "Market intel") for r in rows)
    # The 10-06 report has both a 'Market intel' and a 'Run log' section, plus non-job tables elsewhere.
    assert {r.section for r in r1006[0]} == {
        "Top picks — interest industries",
        "Top picks — technical fit (robotics / sim / CV)",
        "🏈 Football watch",
        "Sports watch (incl. betting / prediction markets)",
        "Music and hunting/outdoor",
        "Colorado watch (new this week)",
        "Other robotics / CV / SWE (new this week)",
    }


# --- synthetic ------------------------------------------------------------------------------------

_TABLE = """\
## Sec ✨

| Fit | Role | Mood | Pay |
|---|---|---|---|
| Good | [Acme — Widget Maker](https://x.test/1) | happy | $1 |
| reach | [Beta — Gadget](https://x.test/2) | sad | $2 |
"""


def test_unknown_column_kept_in_raw_with_single_warning():
    rows, warnings = parse_report(_TABLE)
    assert [r.raw["Mood"] for r in rows] == ["happy", "sad"]
    assert warnings == ["unknown column 'Mood' in section 'Sec ✨'"]
    assert [r.verdict for r in rows] == ["Good", "Reach"]  # case-insensitive normalisation


def test_unknown_column_warned_once_per_section_header():
    text = _TABLE + "\n## Other\n\n| Role | Mood |\n|---|---|\n| [C — D](https://x.test/3) | meh |\n"
    _, warnings = parse_report(text)
    assert warnings == [
        "unknown column 'Mood' in section 'Sec ✨'",
        "unknown column 'Mood' in section 'Other'",
    ]


def test_row_without_trailing_pipe_parses():
    text = (
        "## S\n\n| Fit | Role | Where | Pay |\n|---|---|---|---|\n"
        "| Good | [A — B](https://x.test/1) | Denver, CO"  # no trailing pipe, Pay cell missing
    )
    rows, warnings = parse_report(text)
    assert warnings == []
    (r,) = rows
    assert (r.company, r.title, r.where, r.pay) == ("A", "B", "Denver, CO", None)
    assert r.verdict == "Good"
    assert r.raw == {"Fit": "Good", "Role": "[A — B](https://x.test/1)", "Where": "Denver, CO", "Pay": ""}


def test_role_without_link_is_skipped_with_warning():
    text = (
        "## S\n| Fit | Role |\n|---|---|\n| Good | Plain text role |\n| Good | [A — B](https://x.test/1) |\n"
    )
    rows, warnings = parse_report(text)
    assert [r.company for r in rows] == ["A"]
    assert len(warnings) == 1 and "Plain text role" in warnings[0] and "'S'" in warnings[0]


def test_company_without_em_dash():
    text = "| Role |\n|---|\n| [Just A Name](https://x.test/1) |"
    rows, warnings = parse_report(text)
    assert warnings == []
    (r,) = rows
    assert (r.company, r.title, r.section) == ("Just A Name", "", "")


def test_split_on_first_em_dash_only():
    text = "| Role |\n|---|\n| [A — B — C](https://x.test/1) |"
    (r,), _ = parse_report(text)
    assert (r.company, r.title) == ("A", "B — C")


def test_table_at_eof_without_trailing_newline():
    text = "## S\n\n| Role | Appeal |\n|---|---|\n| [A — B](https://x.test/1) | 4 |"
    (r,), warnings = parse_report(text)
    assert warnings == []
    assert r.appeal == 4 and r.source == "table"


def test_non_integer_appeal_and_unknown_verdict_become_none():
    text = "| Fit | Appeal | Role |\n|---|---|---|\n| Maybe | n/a | [A — B](https://x.test/1) |"
    (r,), _ = parse_report(text)
    assert r.verdict is None and r.appeal is None


def test_non_job_table_skipped_silently():
    text = "## Skills\n| Skill | Share |\n|---|---|\n| [C++ — x](https://x.test) | 5% |\n"
    assert parse_report(text) == ([], [])


def test_plain_bullet_links_are_not_jobs():
    text = "## Still open\n- **Good** — [A — B](https://x.test/1) · Denver\n"
    assert parse_report(text) == ([], [])


def test_card_synthetic_with_good_fit_and_section_fallback():
    text = (
        "## Top (Reach)\n\n"
        "**1. [A — B](https://x.test/1)**  \n"
        "Town, ST · $1 - $2 · Track A · `x` `y z`  \n"
        "- **Fit:** fits\n"
        "- **Gap:** the gap\n"
        "\n"
        "**2. [C — D](https://x.test/2)**\n"
        "Elsewhere · unlisted · **Good** fit · appeal 4 (track B)\n"
        "- **Resume:** `r`\n"
    )
    rows, warnings = parse_report(text)
    assert warnings == []
    a, c = rows
    assert (a.verdict, a.labels, a.note, a.appeal) == ("Reach", ("x", "y z"), "the gap", None)
    assert (a.where, a.pay) == ("Town, ST", "$1 - $2")
    assert set(a.raw) == {"heading", "meta", "fit", "gap"}
    assert (c.verdict, c.appeal, c.pay, c.note) == ("Good", 4, "unlisted", None)
    assert c.raw["resume"] == "`r`"


def test_card_without_meta_warns():
    rows, warnings = parse_report("## S\n\n**1. [A — B](https://x.test/1)**\n\n## Next\n")
    assert (
        len(rows) == 1
        and rows[0].where is None
        and rows[0].raw == {"heading": "**1. [A — B](https://x.test/1)**"}
    )
    assert len(warnings) == 1


def test_section_empty_before_first_heading_and_order_preserved():
    table = "| Role |\n|---|\n| [A — B](https://x.test/1) |\n"
    text = table + "\n## H\n\n" + table
    rows, _ = parse_report(text)
    assert [r.section for r in rows] == ["", "H"]  # duplicates are kept

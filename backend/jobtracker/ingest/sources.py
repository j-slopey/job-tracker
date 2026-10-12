"""Where report data comes from: a ReportSource lists reports, fingerprints them and parses them.

Why: markdown cells are truncated, so the pipeline also writes a JSON sidecar (`report_<date>.json`,
schema v1) with full values. The source prefers the sidecar and falls back to the markdown parser,
so ingest (load.py) no longer cares which one produced the rows.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from ..config import REPORT_NAME_RE
from ..models import VERDICTS, JobRow
from . import parse

_NAME = re.compile(REPORT_NAME_RE)
_SIDECAR_SEP = b"\0sidecar\0"
SIDECAR_SCHEMA_VERSION = 1
_VERDICT_BY_LOWER = {v.lower(): v for v in VERDICTS}


@dataclass(frozen=True)
class ReportFile:
    """One report on disk. `path` is the markdown (always present; the Reports page renders it)."""

    path: Path
    report_date: str  # from the filename
    kind: str  # "weekly" | "midweek", from the filename
    sidecar: Path | None  # same basename with .json, if it exists as a regular file


class ReportSource(Protocol):
    def list_reports(self) -> list[ReportFile]:
        """All reports, oldest first: (report_date, midweek after weekly)."""
        ...

    def fingerprint(self, rf: ReportFile) -> str:
        """sha256 hex; changes when the markdown OR the sidecar changes, appears or disappears."""
        ...

    def parse(self, rf: ReportFile) -> tuple[list[JobRow], list[str]]:
        """(rows, warnings). Warnings naming a sidecar already start with its filename."""
        ...


class ReportDirSource:
    """Reports in a directory: `report_<date>[_midweek].md` plus an optional `.json` sidecar."""

    def __init__(self, reports_dir: Path):
        self.reports_dir = reports_dir

    def list_reports(self) -> list[ReportFile]:
        if not self.reports_dir.is_dir():
            return []
        out = []
        for p in self.reports_dir.iterdir():
            m = _NAME.match(p.name)
            if not (m and p.is_file()):  # a stray .json without its .md never matches the name regex
                continue
            side = p.with_suffix(".json")
            out.append(
                ReportFile(
                    path=p,
                    report_date=m.group(1),
                    kind="midweek" if m.group(2) else "weekly",
                    sidecar=side if side.is_file() else None,
                )
            )
        out.sort(key=lambda r: (r.report_date, r.kind == "midweek"))
        return out

    def fingerprint(self, rf: ReportFile) -> str:
        """Markdown-only fingerprints equal sha256(md) so databases imported before sidecars existed
        don't re-import every report on upgrade."""
        data = rf.path.read_bytes()
        if rf.sidecar is not None:
            data += _SIDECAR_SEP + rf.sidecar.read_bytes()
        return hashlib.sha256(data).hexdigest()

    def parse(self, rf: ReportFile) -> tuple[list[JobRow], list[str]]:
        warnings: list[str] = []
        if rf.sidecar is not None:
            parsed = _parse_sidecar(rf)
            if isinstance(parsed, str):
                warnings.append(f"{rf.sidecar.name}: {parsed}; used the markdown instead")
            else:
                return parsed
        rows, md_warnings = parse.parse_report(rf.path.read_text(encoding="utf-8"))
        return rows, warnings + md_warnings


def _parse_sidecar(rf: ReportFile) -> tuple[list[JobRow], list[str]] | str:
    """Rows + warnings from a valid sidecar, or a short reason string if it can't be used."""
    assert rf.sidecar is not None
    try:
        doc = json.loads(rf.sidecar.read_bytes())
    except OSError as e:
        return f"unreadable ({e.strerror or e})"
    except ValueError as e:  # JSONDecodeError and UnicodeDecodeError
        return f"invalid JSON ({e})"
    if not isinstance(doc, dict):
        return "not a JSON object"
    if doc.get("schema_version") != SIDECAR_SCHEMA_VERSION or isinstance(doc.get("schema_version"), bool):
        return f"unsupported schema_version {doc.get('schema_version')!r}"
    jobs = doc.get("jobs")
    if not isinstance(jobs, list):
        return "'jobs' is not a list"

    name = rf.sidecar.name
    warnings: list[str] = []
    if doc.get("report_date") != rf.report_date:
        warnings.append(f"{name}: report_date {doc.get('report_date')!r} differs from the filename date")
    rows: list[JobRow] = []
    for i, entry in enumerate(jobs):
        if not isinstance(entry, dict):
            warnings.append(f"{name}: jobs[{i}] is not an object; skipped")
            continue
        row = _row_from_entry(entry)
        if row is None:
            warnings.append(f"{name}: jobs[{i}] has no company or title; skipped")
            continue
        rows.append(row)
    return rows, warnings


def _text(v: Any) -> str:
    return v.strip() if isinstance(v, str) else ""


def _row_from_entry(e: dict) -> JobRow | None:
    company, title = _text(e.get("company")), _text(e.get("title"))
    if not company or not title:
        return None
    source = _text(e.get("source"))
    labels = e.get("labels")
    appeal = e.get("appeal")
    if isinstance(appeal, str) and appeal.strip().isascii() and appeal.strip().isdigit():
        appeal = int(appeal.strip())
    elif not isinstance(appeal, int) or isinstance(appeal, bool):
        appeal = None
    note = _text(e.get("note"))
    return JobRow(
        company=company,
        title=title,
        url=_text(e.get("url")) or None,
        section=_text(e.get("section")),
        source=source if source in ("table", "card") else "table",
        where=_text(e.get("where")) or None,
        pay=_text(e.get("pay")) or None,
        labels=tuple(s for s in (_text(x) for x in labels) if s) if isinstance(labels, list) else (),
        verdict=_VERDICT_BY_LOWER.get(_text(e.get("verdict")).lower()),
        appeal=appeal,
        note=note or None,
        # app.py reads raw["fit"], raw["gap"], raw["resume"] for worker notes; keep these key names.
        raw={
            "fit": _text(e.get("fit")),
            "gap": note,
            "resume": _text(e.get("resume")),
            "status": _text(e.get("status")),
            "format": "json",
        },
    )

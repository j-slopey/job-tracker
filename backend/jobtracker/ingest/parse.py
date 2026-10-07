"""Report markdown -> JobRow list. Contract: see docs/briefs and models.JobRow."""

from __future__ import annotations

from ..models import JobRow


def parse_report(text: str) -> tuple[list[JobRow], list[str]]:
    """Return (rows, warnings). Rows are in document order; duplicates are NOT removed here."""
    raise NotImplementedError

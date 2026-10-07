"""Shared data contracts. Parser produces JobRow; ingest consumes it."""

from __future__ import annotations

from dataclasses import dataclass, field

VERDICTS = ("Strong", "Good", "Reach")


@dataclass(frozen=True)
class JobRow:
    """One sighting of a job inside one report (a table row or a pick card)."""

    company: str
    title: str
    url: str | None
    section: str  # text of the enclosing "## " heading, emoji/punctuation kept as written
    source: str  # "table" | "card"
    where: str | None = None
    pay: str | None = None
    labels: tuple[str, ...] = ()  # backtick labels without backticks, e.g. ("defense", "below floor")
    verdict: str | None = None  # one of VERDICTS, or None if the report gives none
    appeal: int | None = None
    note: str | None = None  # gap / note text
    raw: dict[str, str] = field(default_factory=dict)  # lossless original cells/fields

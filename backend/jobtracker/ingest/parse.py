"""Report markdown -> JobRow list. Contract: see docs/briefs and models.JobRow.

Two job shapes are recognised; everything else in a report is ignored:
- GFM tables that have a "Role" column (one JobRow per body row, source="table");
- pick cards: a `**N. [Company — Title](url)**` line + a meta line + `- **Fit/Gap/Resume:**` bullets
  (source="card").
"""

from __future__ import annotations

import re

from ..models import VERDICTS, JobRow

_HEADER_ALIASES = {
    "fit": "verdict",
    "verdict": "verdict",
    "appeal": "appeal",
    "role": "role",
    "where": "where",
    "location": "where",
    "pay": "pay",
    "salary": "pay",
    "labels": "labels",
    "gap / note": "note",
    "main gap": "note",
    "note": "note",
    "gap": "note",
}

_H2 = re.compile(r"^##[ \t]+(.*?)\s*$")
_CELL_SPLIT = re.compile(r"(?<!\\)\|")
_DELIM_CELL = re.compile(r":?-+:?")
_ROLE_LINK = re.compile(r"^\[(.+)\]\((.+)\)$")
_CARD = re.compile(r"^\*\*\d+\.\s+\[(.+)\]\((\S+)\)\*\*\s*$")
_BACKTICKS = re.compile(r"`([^`]+)`")
_META_VERDICT = re.compile(r"\*\*(Strong|Good|Reach)\*\*\s+fit", re.IGNORECASE)
_SECTION_VERDICT = re.compile(r"\((Strong|Good|Reach)\)", re.IGNORECASE)
_META_APPEAL = re.compile(r"\bappeal\s+(\d+)", re.IGNORECASE)
_BULLET = re.compile(r"^-\s+\*\*(Fit|Gap|Resume):\*\*\s*(.*?)\s*$")
_EM_DASH_SEP = " — "
_META_SEP = " · "


def parse_report(text: str) -> tuple[list[JobRow], list[str]]:
    """Return (rows, warnings). Rows are in document order; duplicates are NOT removed here."""
    lines = text.splitlines()
    rows: list[JobRow] = []
    warnings: list[str] = []
    warned_columns: set[tuple[str, str]] = set()
    section = ""
    i = 0
    while i < len(lines):
        line = lines[i]
        heading = _H2.match(line)
        if heading:
            section = heading.group(1)
            i += 1
        elif _is_table_start(lines, i):
            i = _parse_table(lines, i, section, rows, warnings, warned_columns)
        elif _CARD.match(line.rstrip()):
            i = _parse_card(lines, i, section, rows, warnings)
        else:
            i += 1
    return rows, warnings


# --- helpers -------------------------------------------------------------------------------------


def _none_if_empty(s: str | None) -> str | None:
    return s if s else None


def _split_cells(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    return [c.replace("\\|", "|").strip() for c in _CELL_SPLIT.split(s)]


def _is_table_start(lines: list[str], i: int) -> bool:
    if i + 1 >= len(lines) or not lines[i].lstrip().startswith("|"):
        return False
    delim = lines[i + 1].strip()
    if not delim.startswith("|"):
        return False
    cells = _split_cells(delim)
    return bool(cells) and all(_DELIM_CELL.fullmatch(c) for c in cells)


def _normalize_verdict(cell: str) -> str | None:
    value = cell.strip().strip("*").strip().lower()
    for verdict in VERDICTS:
        if verdict.lower() == value:
            return verdict
    return None


def _split_company_title(link_text: str) -> tuple[str, str]:
    company, sep, title = link_text.partition(_EM_DASH_SEP)
    return company.strip(), title.strip() if sep else ""


def _parse_table(
    lines: list[str],
    start: int,
    section: str,
    rows: list[JobRow],
    warnings: list[str],
    warned_columns: set[tuple[str, str]],
) -> int:
    """Parse the table whose header is at lines[start]; return the index of the first line after it."""
    headers = _split_cells(lines[start])
    fields = [_HEADER_ALIASES.get(h.strip().lower()) for h in headers]
    i = start + 2
    while i < len(lines) and lines[i].lstrip().startswith("|"):
        i += 1
    if "role" not in fields:  # not a job table (stats, run log, ...)
        return i
    for header, field in zip(headers, fields, strict=True):
        if field is None and (section, header) not in warned_columns:
            warned_columns.add((section, header))
            warnings.append(f"unknown column '{header}' in section '{section}'")
    for line in lines[start + 2 : i]:
        cells = _split_cells(line)
        cells += [""] * (len(headers) - len(cells))  # rows cut off mid-way
        row = _table_row(headers, fields, cells, section)
        if row is None:
            warnings.append(f"row without role link in section '{section}': {line.strip()[:80]}")
        else:
            rows.append(row)
    return i


def _table_row(headers: list[str], fields: list[str | None], cells: list[str], section: str) -> JobRow | None:
    by_field: dict[str, str] = {}
    for field, cell in zip(fields, cells, strict=False):
        if field is not None:
            by_field.setdefault(field, cell)
    link = _ROLE_LINK.match(by_field.get("role", ""))
    if not link:
        return None
    company, title = _split_company_title(link.group(1))
    appeal = by_field.get("appeal", "")
    return JobRow(
        company=company,
        title=title,
        url=_none_if_empty(link.group(2).strip()),
        section=section,
        source="table",
        where=_none_if_empty(by_field.get("where")),
        pay=_none_if_empty(by_field.get("pay")),
        labels=tuple(_BACKTICKS.findall(by_field.get("labels", ""))),
        verdict=_normalize_verdict(by_field.get("verdict", "")),
        appeal=int(appeal) if appeal.isdecimal() else None,
        note=_none_if_empty(by_field.get("note")),
        raw=dict(zip(headers, cells, strict=False)),
    )


def _parse_card(lines: list[str], start: int, section: str, rows: list[JobRow], warnings: list[str]) -> int:
    """Parse the card whose heading is at lines[start]; return the index of the first unconsumed line."""
    heading = lines[start].strip()
    link = _CARD.match(heading)
    assert link is not None
    company, title = _split_company_title(link.group(1))
    raw: dict[str, str] = {"heading": heading}

    i = start + 1
    while i < len(lines) and not lines[i].strip():
        i += 1
    meta = ""
    if i < len(lines) and not _starts_new_block(lines[i]):
        meta = lines[i].strip()
        raw["meta"] = meta
        i += 1
    else:
        warnings.append(f"card without meta line in section '{section}': {heading[:80]}")

    notes: dict[str, str] = {}
    while i < len(lines):
        bullet = _BULLET.match(lines[i].strip())
        if not bullet:
            break
        notes[bullet.group(1).lower()] = bullet.group(2)
        i += 1
    raw.update(notes)

    parts = meta.split(_META_SEP) if meta else []
    verdict_match = _META_VERDICT.search(meta) or _SECTION_VERDICT.search(section)
    appeal_match = _META_APPEAL.search(meta)
    rows.append(
        JobRow(
            company=company,
            title=title,
            url=_none_if_empty(link.group(2)),
            section=section,
            source="card",
            where=_none_if_empty(parts[0].strip()) if parts else None,
            pay=_none_if_empty(parts[1].strip()) if len(parts) > 1 else None,
            labels=tuple(_BACKTICKS.findall(meta)),
            verdict=_normalize_verdict(verdict_match.group(1)) if verdict_match else None,
            appeal=int(appeal_match.group(1)) if appeal_match else None,
            note=_none_if_empty(notes.get("gap")),
            raw=raw,
        )
    )
    return i


def _starts_new_block(line: str) -> bool:
    s = line.strip()
    return s.startswith(("#", "- ", "|")) or bool(_CARD.match(s))

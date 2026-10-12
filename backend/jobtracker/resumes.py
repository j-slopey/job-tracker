"""Tailored-resume folders: naming, discovery of existing ones, deliverable listing, task body."""

from __future__ import annotations

import os
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from string import Template

from .ingest.keys import normalize_url

FOLDER_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,120}$")
FILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,150}\.(pdf|md|tex|png|txt)$")
_URL_RE = re.compile(r"https?://[^\s)>\]\"'`]+")
_ORDER = ["tailoring-notes.md", "requirements-map.md", "posting.md", "preview.png"]


def tailored_root() -> Path:
    return Path(os.environ.get("JOBTRACKER_TAILORED_DIR", "~/resume-building/tailored")).expanduser()


def _slug(s: str, limit: int) -> str:
    s = re.sub(r"\([^)]*\)", " ", s.lower())  # drop parentheticals: "(New Grad)", "(Remote)"
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:limit].rstrip("-") or "x"


def folder_name(company: str, title: str) -> str:
    """Matches the resume-tailoring skill's layout: <company-slug>_<role-slug>."""
    return f"{_slug(company, 40)}_{_slug(title, 60)}"


def existing_folders(root: Path | None = None) -> dict[str, str]:
    """normalized posting URL -> folder name, from the first URL in each folder's posting.md."""
    root = root or tailored_root()
    out: dict[str, str] = {}
    if not root.is_dir():
        return out
    for d in sorted(root.iterdir()):
        posting = d / "posting.md"
        if not (d.is_dir() and FOLDER_RE.match(d.name) and posting.is_file()):
            continue
        try:
            with posting.open(encoding="utf-8", errors="replace") as f:
                head = "".join(f.readline() for _ in range(20))
        except OSError:
            continue
        m = _URL_RE.search(head)
        if m:
            out.setdefault(normalize_url(m.group(0).rstrip(".,;")), d.name)
    return out


def list_files(folder: str, root: Path | None = None) -> list[dict]:
    root = root or tailored_root()
    d = root / folder
    if not (FOLDER_RE.match(folder) and d.is_dir()):
        return []
    names = [p.name for p in d.iterdir() if p.is_file() and FILE_RE.match(p.name)]

    def rank(n: str) -> tuple[int, str]:
        if n.endswith(".pdf"):
            return (0, n)
        return (1 + _ORDER.index(n), n) if n in _ORDER else (len(_ORDER) + 1, n)

    return [{"name": n, "url": f"/api/resume-files/{folder}/{n}"} for n in sorted(names, key=rank)]


def resolve_file(folder: str, name: str, root: Path | None = None, version: str | None = None) -> Path | None:
    """Path to a servable deliverable, or None. Defends against traversal and symlink escapes."""
    root = (root or tailored_root()).resolve()
    if not (FOLDER_RE.match(folder) and FILE_RE.match(name)):
        return None
    if version is not None and not VERSION_RE.match(version):
        return None
    base = root / folder / "versions" / version if version else root / folder
    p = (base / name).resolve()
    if not p.is_relative_to(root) or p.parent != base.resolve() or not p.is_file():
        return None
    return p


# ---- revisions -----------------------------------------------------------------------------------

VERSION_RE = re.compile(r"^v[0-9]{1,4}$")


def _version_dirs(folder_path: Path) -> list[Path]:
    vdir = folder_path / "versions"
    if not vdir.is_dir():
        return []
    dirs = [d for d in vdir.iterdir() if d.is_dir() and not d.is_symlink() and VERSION_RE.match(d.name)]
    return sorted(dirs, key=lambda d: int(d.name[1:]))


def snapshot_version(folder_path: Path) -> str | None:
    """Copy the current top-level deliverables to versions/v<N>/. Returns 'v<N>', or None if empty.

    Done by the app, not the agent, so a draft James liked can never be lost to a revision.
    """
    files = [p for p in folder_path.iterdir() if p.is_file() and not p.is_symlink() and FILE_RE.match(p.name)]
    if not files:
        return None
    existing = _version_dirs(folder_path)
    name = f"v{int(existing[-1].name[1:]) + 1 if existing else 1}"
    dest = folder_path / "versions" / name
    dest.mkdir(parents=True, exist_ok=False)
    for p in files:
        shutil.copy2(p, dest / p.name)
    return name


def remove_version(folder_path: Path, name: str) -> None:
    """Undo a snapshot whose revision task could not be created."""
    if VERSION_RE.match(name):
        shutil.rmtree(folder_path / "versions" / name, ignore_errors=True)


def list_versions(folder: str, root: Path | None = None) -> list[dict]:
    """Earlier drafts, newest first: [{name, created_at, files}]."""
    root = root or tailored_root()
    if not FOLDER_RE.match(folder):
        return []
    out = []
    for d in reversed(_version_dirs(root / folder)):
        names = sorted(
            (p.name for p in d.iterdir() if p.is_file() and FILE_RE.match(p.name)),
            key=lambda n: (not n.endswith(".pdf"), n),
        )
        out.append(
            {
                "name": d.name,
                "created_at": datetime.fromtimestamp(d.stat().st_mtime, UTC).isoformat(timespec="seconds"),
                "files": [
                    {"name": n, "url": f"/api/resume-files/{folder}/versions/{d.name}/{n}"} for n in names
                ],
            }
        )
    return out


# ---- briefs (worker instructions) -----------------------------------------------------------------

BRIEFS_DIR = Path(__file__).resolve().parent / "briefs"
POSTING_COPY = "posting-saved.txt"


def render_brief(name: str, **values: object) -> str:
    """Fill briefs/<name>.md. Raises KeyError/ValueError on a bad template, on purpose (briefs/README.md)."""
    text = (BRIEFS_DIR / f"{name}.md").read_text(encoding="utf-8")
    return Template(text).substitute({k: str(v) for k, v in values.items()})


def revision_body(job: dict, folder_path: Path, feedback: str, revision: int, snapshot: str | None) -> str:
    return render_brief(
        "revision",
        revision=revision,
        company=job["company"],
        title=job["title"],
        url=job["url"],
        folder=folder_path,
        archived=f"versions/{snapshot}/" if snapshot else "(no snapshot)",
        feedback=feedback,
    )


def task_body(
    job: dict, folder_path: Path, report_notes: dict[str, str], posting_copy: Path | None = None
) -> str:
    notes = "\n".join(f"- {k}: {v}" for k, v in report_notes.items() if v) or "- (none)"
    copy_line = (
        f"\nA copy of the posting text, saved when James added this job, is at {posting_copy}.\n"
        "Use it if the live page is closed or blocked; otherwise the live page wins.\n"
        if posting_copy
        else ""
    )
    return render_brief(
        "initial",
        company=job["company"],
        title=job["title"],
        url=job["url"],
        folder=folder_path,
        notes=notes,
        posting_copy=copy_line,
    )

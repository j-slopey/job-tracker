"""Tailored-resume folders: naming, discovery of existing ones, deliverable listing, task body.

Layout: ~/resume-building/tailored/<employer>_<short-role>_<posting-id>/ holding the PDF
(James_Slopey_Resume_<Employer>_<Role>.pdf, named by the resume-tailoring skill) and its .tex/.md
companions, e.g. amazon_sde-robotics-early-career_10567489/. See folder_name().
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import unicodedata
from datetime import UTC, datetime
from pathlib import Path
from string import Template
from urllib.parse import parse_qsl, urlsplit

from .ingest.keys import normalize_url

FOLDER_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,120}$")
FILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,150}\.(pdf|md|tex|png|txt)$")
_URL_RE = re.compile(r"https?://[^\s)>\]\"'`]+")
_ORDER = ["tailoring-notes.md", "requirements-map.md", "posting.md", "preview.png"]


def tailored_root() -> Path:
    return Path(os.environ.get("JOBTRACKER_TAILORED_DIR", "~/resume-building/tailored")).expanduser()


# ---- folder naming -------------------------------------------------------------------------------
#
# A tailored folder is <employer>_<short-role>_<posting-id>, e.g. amazon_sde-robotics-early-career_10567489.
# The employer groups one company's folders together, the role keeps it readable, and the posting id
# keeps two same-title postings at one employer apart (and traces the folder back to its posting).

# Multi-brand / long-name employers -> the slug James's folders use. Keys are slugs (parentheticals
# already dropped). Easy to extend: add a line.
EMPLOYER_ALIASES = {
    "amazon-robotics": "amazon",
    "aws": "amazon",
    "amazon-web-services": "amazon",
    "katalyst-space-technologies": "katalyst",
    "southwest-research-institute": "swri",
}
EMPLOYER_PREFIX_ALIASES = {"amazon": "amazon"}  # "amazon-<anything>" -> amazon
_LEGAL_SUFFIXES = {"inc", "llc", "corp", "corporation", "co", "ltd", "plc", "gmbh"}

# Phrase -> abbreviation, applied to the title's word sequence (longest phrases first).
ROLE_ABBREVIATIONS = {
    ("software", "development", "engineer"): "sde",
    ("software", "dev", "engineer"): "sde",
    ("software", "engineer"): "swe",
    ("software", "engineering"): "swe",
    ("machine", "learning"): "ml",
    ("artificial", "intelligence"): "ai",
}
_ROLE_FILLER = {"and", "the", "of", "for", "a", "an"}
_ROLE_OPTIONAL = [("early", "career"), ("new", "grad")]  # dropped only when the role is too long
_YEAR_RE = re.compile(r"^20[0-9]{2}$")
EMPLOYER_MAX, ROLE_MAX, ID_MAX = 30, 40, 24

_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)


def _ascii(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()


def _words(s: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", _ascii(s).lower())


def _cap(words: list[str], limit: int) -> str:
    """Join words with '-', cut at a word boundary so the result fits in `limit`."""
    out = ""
    for w in words:
        cand = f"{out}-{w}" if out else w
        if len(cand) > limit:
            break
        out = cand
    return out or "-".join(words)[:limit].rstrip("-")


def employer_slug(company: str) -> str:
    """Parent-company slug: parentheticals and legal suffixes dropped, then EMPLOYER_ALIASES."""
    words = _words(re.sub(r"\([^)]*\)", " ", company))
    while len(words) > 1 and words[-1] in _LEGAL_SUFFIXES:
        words.pop()
    slug = "-".join(words)
    if slug in EMPLOYER_ALIASES:
        return EMPLOYER_ALIASES[slug]
    for prefix, alias in EMPLOYER_PREFIX_ALIASES.items():
        if slug == prefix or slug.startswith(prefix + "-"):
            return alias
    return _cap(words, EMPLOYER_MAX) or "x"


def _abbreviate(words: list[str]) -> list[str]:
    phrases = sorted(ROLE_ABBREVIATIONS, key=len, reverse=True)
    out, i = [], 0
    while i < len(words):
        for p in phrases:
            if tuple(words[i : i + len(p)]) == p:
                out.append(ROLE_ABBREVIATIONS[p])
                i += len(p)
                break
        else:
            out.append(words[i])
            i += 1
    return out


def _drop_phrase(words: list[str], phrase: tuple[str, ...]) -> list[str]:
    n = len(phrase)
    for i in range(len(words) - n + 1):
        if tuple(words[i : i + n]) == phrase:
            return words[:i] + words[i + n :]
    return words


def role_slug(title: str) -> str:
    """Short, readable, deterministic slug of a job title (<= ROLE_MAX chars)."""
    # "Computer Scientist / Engineer / Research Engineer - X": alternatives -> keep the first one.
    segments = [seg.split(" / ")[0] for seg in re.split(r"\s+-\s+|,", title)]
    text = " ".join(segments).replace("C++", "cpp").replace("c++", "cpp").replace("C#", "csharp")
    words = [w for w in _words(text) if w not in _ROLE_FILLER and not _YEAR_RE.match(w)]
    words = _abbreviate(words)
    for phrase in _ROLE_OPTIONAL:
        if len("-".join(words)) <= ROLE_MAX:
            break
        words = _drop_phrase(words, phrase)
    return _cap(words, ROLE_MAX) or "role"


def posting_id(url: str) -> str:
    """Short id of the posting, from the ATS URL when recognisable, else a hash of the normalized URL."""
    parts = urlsplit((url or "").strip())
    host = parts.netloc.lower()
    segs = [s for s in parts.path.split("/") if s]
    query = {k.lower(): v for k, v in parse_qsl(parts.query)}

    def clean(s: str) -> str:
        return re.sub(r"[^a-z0-9-]+", "-", s.lower()).strip("-")[:ID_MAX]

    if host.endswith("amazon.jobs"):
        m = re.search(r"/jobs/([0-9]+)(?:/|$)", parts.path)
        if m:
            return m.group(1)
    if query.get("gh_jid", "").isdigit():
        return query["gh_jid"]
    if "greenhouse.io" in host:
        m = re.search(r"/jobs/([0-9]+)(?:/|$)", parts.path)
        if m:
            return m.group(1)
    if "ashbyhq.com" in host or "lever.co" in host:
        m = _UUID_RE.search(parts.path)
        if m:
            return m.group(0)[:8].lower()
    if "myworkdayjobs.com" in host and segs:
        m = re.search(r"_(J?R-?[0-9][0-9-]*)$", segs[-1], re.I)
        if m:
            return clean(m.group(1))
    if "ultipro.com" in host or "ukg" in host:
        opp = query.get("opportunityid", "")
        if opp:
            return clean(opp)[:8]
    if host.endswith("swri.org") and query.get("job_cd"):
        return clean(query["job_cd"])
    if segs and segs[-1].isdigit():
        return clean(segs[-1])
    return hashlib.sha1(normalize_url(url or "").encode()).hexdigest()[:8]


def folder_name(company: str, title: str, url: str) -> str:
    """<employer>_<short-role>_<posting-id>, e.g. amazon_sde-robotics-early-career_10567489."""
    return f"{employer_slug(company)}_{role_slug(title)}_{posting_id(url)}"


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

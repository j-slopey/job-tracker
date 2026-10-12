#!/usr/bin/env python3
"""One-off: move ~/resume-building/tailored/ to the <employer>_<short-role>_<posting-id> layout.

For each tailored folder:
  - new folder name = resumes.folder_name(company, title, url); url = first URL in posting.md,
    company/title from the tracker's job row for that URL (else posting.md's H1)
  - rename the resume .tex/.pdf/.log (shared stem) to the approved recruiter-facing stem
  - rewrite references to the old folder name and old stem in the folder's .md files
  - for postings already submitted, add "Submitted as: <old PDF> (renamed locally on <date>)." to
    tailoring-notes.md
  - update resume_request.output_dir in the tracker DB (after a backup copy of the DB)

Dry run by default (prints the plan). Pass --apply to do it. Stop the tracker first. Deletes nothing.

    cd backend && env -u PYTHONPATH .venv/bin/python \
        ../scripts/migrations/2026-10-12_rename_tailored_folders.py [--apply]
"""

from __future__ import annotations

import argparse
import re
import sqlite3
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from jobtracker import resumes  # noqa: E402
from jobtracker.ingest.keys import normalize_url  # noqa: E402

# Approved new stems, keyed by the old folder's employer prefix (the part before the first "_").
NEW_STEMS = {
    "amazon-robotics": "James_Slopey_Resume_Amazon_SDE-Robotics",
    "caterpillar": "James_Slopey_Resume_Caterpillar_Autonomy-Robotics-Engineer",
    "katalyst": "James_Slopey_Resume_Katalyst_SWE-I",
    "spacex": "James_Slopey_Resume_SpaceX_SWE-Cpp-Simulations",
    "swarm-aero": "James_Slopey_Resume_SwarmAero_SWE-Real-Time",
    "swri": "James_Slopey_Resume_SwRI_Robotic-Autonomy",
    "true-anomaly": "James_Slopey_Resume_TrueAnomaly_Perception-SWE",
    "voxel": "James_Slopey_Resume_Voxel_Perception-SWE",
    "xaira-therapeutics": "James_Slopey_Resume_Xaira_Robotics-Engineer",
}
SUBMITTED = {"spacex", "true-anomaly", "katalyst", "voxel"}  # already sent to the employer
_URL_RE = re.compile(r"https?://[^\s)>\]\"'`]+")


def _sub_exact(old: str, new: str, text: str) -> str:
    """Replace `old` only where it is a whole name (not part of a longer name, e.g. an already-new stem)."""
    return re.sub(rf"(?<![\w-]){re.escape(old)}(?![\w-])", new, text)


def plan(root: Path, db: Path) -> list[dict]:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    jobs = {normalize_url(u): (c, t) for c, t, u in conn.execute("SELECT company, title, url FROM job") if u}
    conn.close()
    out = []
    for d in sorted(p for p in root.iterdir() if p.is_dir()):
        posting = (d / "posting.md").read_text(encoding="utf-8")
        url = _URL_RE.search(posting).group(0).rstrip(".,;")
        if normalize_url(url) in jobs:
            company, title = jobs[normalize_url(url)]
            source = "job row"
        else:
            h1 = posting.splitlines()[0].lstrip("# ").strip()
            company, title = re.split(r"\s+(?:—|--)\s+", h1, maxsplit=1)
            source = "posting.md H1"
        prefix = d.name.split("_")[0]
        texs = sorted(d.glob("James_Slopey_Resume_*.tex"))
        if len(texs) != 1:
            raise SystemExit(f"{d.name}: expected exactly one resume .tex, found {[t.name for t in texs]}")
        old_stem = texs[0].stem
        new_stem = NEW_STEMS[prefix]
        files = sorted(p.name for p in d.iterdir() if p.is_file() and p.stem == old_stem)
        out.append(
            {
                "old": d.name,
                "new": resumes.folder_name(company, title, url),
                "source": f"{source}: {company} | {title}",
                "url": url,
                "old_stem": old_stem,
                "new_stem": new_stem,
                "files": files,
                "submitted": prefix in SUBMITTED,
            }
        )
    return out


def apply(root: Path, db: Path, steps: list[dict], today: str) -> None:
    backup = db.with_name(f"{db.name}.bak-{today}")
    if backup.exists():
        raise SystemExit(f"backup {backup} already exists; not overwriting")
    src = sqlite3.connect(db)
    with sqlite3.connect(backup) as dst:
        src.backup(dst)
    src.close()
    print(f"DB backed up to {backup}")

    for s in steps:
        old_dir, new_dir = root / s["old"], root / s["new"]
        if s["old"] != s["new"]:
            if new_dir.exists():
                raise SystemExit(f"{new_dir} already exists")
            old_dir.rename(new_dir)
        for name in s["files"]:
            p = new_dir / name
            p.rename(new_dir / (s["new_stem"] + p.suffix))
        for md in sorted(new_dir.glob("*.md")):
            text = md.read_text(encoding="utf-8")
            new = _sub_exact(s["old_stem"], s["new_stem"], _sub_exact(s["old"], s["new"], text))
            if md.name == "tailoring-notes.md" and s["submitted"] and "Submitted as:" not in new:
                lines = new.split("\n")
                line = f"Submitted as: {s['old_stem']}.pdf (renamed locally on {today})."
                new = "\n".join([lines[0], "", line, *lines[1:]])
            if new != text:
                md.write_text(new, encoding="utf-8")
                print(f"  updated {s['new']}/{md.name}")
        print(f"done: {s['old']} -> {s['new']}")

    with sqlite3.connect(db) as conn:
        for s in steps:
            n = conn.execute(
                "UPDATE resume_request SET output_dir=? WHERE output_dir=?", (s["new"], s["old"])
            ).rowcount
            if n:
                print(f"DB: {n} resume_request row(s) {s['old']} -> {s['new']}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="do it (default: dry run)")
    ap.add_argument("--root", type=Path, default=resumes.tailored_root())
    ap.add_argument("--db", type=Path, default=Path(__file__).resolve().parents[2] / "data" / "jobtracker.db")
    args = ap.parse_args()
    today = date.today().isoformat()
    steps = plan(args.root, args.db)
    names = [s["new"] for s in steps]
    if len(set(names)) != len(names):
        raise SystemExit(f"new folder names collide: {names}")
    for s in steps:
        assert resumes.FOLDER_RE.match(s["new"]), s["new"]
        print(f"{s['old']}\n  -> {s['new']}   ({s['source']})")
        for f in s["files"]:
            print(f"     {f} -> {s['new_stem']}{Path(f).suffix}")
        if s["submitted"]:
            note = f"Submitted as: {s['old_stem']}.pdf (renamed locally on {today})."
            print(f"     + tailoring-notes.md: {note}")
    if args.apply:
        apply(args.root, args.db, steps, today)
    else:
        print("\n(dry run; pass --apply to rename)")


if __name__ == "__main__":
    main()

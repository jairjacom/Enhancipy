"""Release prep for the Reseam engine pin pull requests.

The tracker (tools/reseam_tracker.py) uses these to put a ready-to-release change in its
pull request: the next patch version in `.info` and a changelog section. Tagging and
publishing the release stay manual.
"""

from __future__ import annotations

import re

PIN_BRANCH_PREFIX = "chore/reseam-"

_VERSION = r"v\d+\.\d+\.\d+"
INFO_VERSION_RE = re.compile(rf"VERSION\s*=\s*['\"]?({_VERSION})['\"]?")
HEADING_RE = re.compile(rf"^## \[({_VERSION})\][^\n]*$", re.M)


def read_version(info_text: str) -> str:
    match = INFO_VERSION_RE.search(info_text)
    if not match:
        raise ValueError(".info has no VERSION='vX.Y.Z' line")
    return match.group(1)


def bump_patch(version: str) -> str:
    major, minor, patch = (int(p) for p in version.lstrip("v").split("."))
    return f"v{major}.{minor}.{patch + 1}"


def changelog_section(version: str, engine: str, previous: str) -> str:
    """The end-user changelog section for an engine update: what changed and what to do if it misbehaves."""
    return (
        f"## [{version}] — Reseam engine {engine}\n\n"
        "### Added\n\n"
        f"- **Newer Reseam engine.** Reseam sources now patch with engine {engine} instead of {previous}. "
        "EnhanciPy downloads it the first time you patch after updating. If a build fails because of "
        "the engine, turn on Previous Reseam Engine in Configure to retry with the last one.\n\n"
    )


def insert_changelog(text: str, section: str) -> str:
    """Put ``section`` above the newest release heading."""
    first = HEADING_RE.search(text)
    if not first:
        raise ValueError("CHANGELOG.md has no '## [vX.Y.Z]' heading")
    return text[: first.start()] + section + text[first.start():]

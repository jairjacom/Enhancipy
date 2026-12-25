"""Publish a release from an up-to-date main.

    python tools/release.py X.Y.Z "summary" NOTES.md [--no-feature]

NOTES.md holds the CHANGELOG section body ("### Added" / "### Fixed"), in user
wording; it also becomes the GitHub release notes. Edit docs/features.json first:
it is the one change allowed in the tree and goes into the release commit
(--no-feature when no entry changes). Run only with the owner's OK to publish.

Makes chore/release-vX.Y.Z, writes the version files, runs the affected tests,
opens and squash-merges the pull request, tags main and publishes. A failure
before the commit puts main back; after it, the printed command is where to resume.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HEADER = "# EnhanciPy Changelog\n\n"
FEATURES = "docs/features.json"
WRITTEN = ["CHANGELOG.md", ".info", "README.md"]


def run(*cmd: str) -> None:
    print("$", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=ROOT, check=True)


def out(*cmd: str) -> str:
    return subprocess.run(cmd, cwd=ROOT, check=True, capture_output=True, text=True).stdout.rstrip()


def _parts(version: str) -> tuple:
    return tuple(int(n) for n in version.split("."))


def preflight(version: str, notes: Path, no_feature: bool) -> None:
    """Exit with a reason unless the release can start."""
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        sys.exit(f"release: version must look like 1.2.3, not {version!r}")
    current = re.search(r"v(\d+\.\d+\.\d+)", (ROOT / ".info").read_text(encoding="utf-8")).group(1)
    if _parts(version) <= _parts(current):
        sys.exit(f"release: v{version} is not newer than v{current}")
    if not notes.is_file() or not notes.read_text(encoding="utf-8").lstrip().startswith("### "):
        sys.exit(f"release: {notes} must exist and start with a '### ' heading")
    if not (ROOT / "CHANGELOG.md").read_text(encoding="utf-8").startswith(HEADER):
        sys.exit("release: CHANGELOG.md does not start with its title and a blank line")
    if out("git", "symbolic-ref", "--short", "HEAD") != "main":
        sys.exit("release: start on main")
    run("git", "fetch", "--tags", "origin")
    if out("git", "rev-parse", "HEAD") != out("git", "rev-parse", "origin/main"):
        sys.exit("release: main differs from origin/main")
    if out("git", "tag", "--list", f"v{version}"):
        sys.exit(f"release: tag v{version} already exists")
    dirty = {line[3:] for line in out("git", "status", "--porcelain").splitlines()}
    if dirty - {FEATURES}:
        sys.exit(f"release: uncommitted changes: {', '.join(sorted(dirty - {FEATURES}))}")
    if FEATURES not in dirty and not no_feature:
        sys.exit(f"release: add or update the entry in {FEATURES}, or pass --no-feature")


def main(argv: list[str]) -> int:
    no_feature = "--no-feature" in argv
    argv = [a for a in argv if a != "--no-feature"]
    if len(argv) != 3:
        print(__doc__)
        return 2
    version, summary, notes = argv[0], argv[1], Path(argv[2]).resolve()
    preflight(version, notes, no_feature)
    tag, branch = f"v{version}", f"chore/release-v{version}"
    body = notes.read_text(encoding="utf-8").strip()

    run("git", "switch", "-c", branch)
    try:
        changelog = ROOT / "CHANGELOG.md"
        rest = changelog.read_text(encoding="utf-8")[len(HEADER):]
        changelog.write_text(f"{HEADER}## [{tag}] — {summary}\n\n{body}\n\n{rest}", encoding="utf-8")
        (ROOT / ".info").write_text(f"VERSION='{tag}'\n", encoding="utf-8")
        run(sys.executable, "tools/gen_readme.py")
        run(sys.executable, "tools/run_tests.py", "changed")
    except BaseException:
        run("git", "restore", *WRITTEN)
        run("git", "switch", "main")
        run("git", "branch", "-d", branch)
        raise

    run("git", "add", *WRITTEN, FEATURES)
    run("git", "commit", "-m", f"changelog: {tag}")
    # --no-verify: the pre-push hook would repeat the tests that just passed on this tree.
    run("git", "push", "--no-verify", "-u", "origin", branch)
    run("gh", "pr", "create", "--base", "main", "--head", branch, "--title", f"changelog: {tag}",
        "--body", f"Release files for {tag}.\n\n{body}")
    run("gh", "pr", "merge", branch, "--squash", "--delete-branch")
    run("git", "switch", "main")
    run("git", "pull", "--ff-only", "origin", "main")
    if f"VERSION='{tag}'" not in (ROOT / ".info").read_text(encoding="utf-8"):
        sys.exit(f"release: main does not hold {tag}; check the pull request before tagging")
    run("git", "tag", tag)
    run("git", "push", "origin", tag)
    run("gh", "release", "create", tag, "--title", f"{tag} — {summary}", "--notes-file", str(notes))
    run("gh", "release", "view", tag, "--json", "isDraft,publishedAt,url")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except subprocess.CalledProcessError as e:
        sys.exit(f"release: stopped, this failed: {' '.join(map(str, e.cmd))}")

"""tools/hooks/pre-commit keeps commits off main."""

import subprocess
from pathlib import Path

HOOKS = Path(__file__).resolve().parent.parent / "tools" / "hooks"


def _git(repo, *args):
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", f"core.hooksPath={HOOKS}", *args],
        cwd=repo, capture_output=True, text=True,
    )


def test_commit_is_refused_on_main_only(tmp_path):
    _git(tmp_path, "init", "-q", "-b", "main")
    refused = _git(tmp_path, "commit", "--allow-empty", "-m", "x")
    assert refused.returncode != 0 and "refusing to commit on main" in refused.stderr
    _git(tmp_path, "switch", "-q", "-c", "fix/x")
    assert _git(tmp_path, "commit", "--allow-empty", "-m", "x").returncode == 0

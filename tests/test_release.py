"""tools/release.py against a real repository and remote; only gh and the two
tools it calls are stubbed."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "tools" / "release.py"

# gh pr merge: move the remote's main to the branch and delete the branch.
GH = """#!{bash}
echo "$@" >> "$GH_LOG"
if [ "$1 $2" = "pr merge" ]; then
  git push -q --no-verify origin "$3:main" && git push -q --no-verify origin --delete "$3"
fi
"""


def _git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path, monkeypatch):
    work, origin, bin_dir = tmp_path / "work", tmp_path / "origin.git", tmp_path / "bin"
    for d in (work / "tools", work / "docs", bin_dir):
        d.mkdir(parents=True)
    for key, value in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                       "GIT_COMMITTER_EMAIL": "t@t", "GH_LOG": str(tmp_path / "gh.log")}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("PATH", str(bin_dir), prepend=":")
    gh = bin_dir / "gh"
    gh.write_text(GH.replace("{bash}", shutil.which("bash")), encoding="utf-8")
    gh.chmod(0o755)

    shutil.copy(SCRIPT, work / "tools" / "release.py")
    (work / "tools" / "gen_readme.py").write_text("", encoding="utf-8")
    (work / "tools" / "run_tests.py").write_text(
        "import os, sys\nsys.exit(int(os.environ.get('TESTS_RC', '0')))\n", encoding="utf-8")
    (work / "CHANGELOG.md").write_text("# EnhanciPy Changelog\n\n## [v1.0.0] — first\n", encoding="utf-8")
    (work / ".info").write_text("VERSION='v1.0.0'\n", encoding="utf-8")
    (work / "README.md").write_text("readme\n", encoding="utf-8")
    (work / "docs" / "features.json").write_text("[]\n", encoding="utf-8")
    (tmp_path / "notes.md").write_text("### Fixed\n\n- A thing.\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    _git(work, "init", "-q", "-b", "main")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", "init")
    _git(work, "remote", "add", "origin", str(origin))
    _git(work, "push", "-q", "-u", "origin", "main")
    return tmp_path


def _release(tmp_path, *args):
    return subprocess.run(
        [sys.executable, "tools/release.py", *args], cwd=tmp_path / "work", capture_output=True, text=True)


def test_release_merges_tags_and_publishes(repo):
    work = repo / "work"
    (work / "docs" / "features.json").write_text("[1]\n", encoding="utf-8")
    # The script has just run the tests, so the pre-push hook must not run them again.
    hooks = repo / "hooks"
    hooks.mkdir()
    (hooks / "pre-push").write_text(
        f"#!{shutil.which('bash')}\nwhile read -r ref _; do echo \"$ref\" >> \"{repo / 'hook.log'}\"; done\n",
        encoding="utf-8")
    (hooks / "pre-push").chmod(0o755)
    _git(work, "config", "core.hooksPath", str(hooks))
    result = _release(repo, "1.0.1", "Fixes", str(repo / "notes.md"))
    assert result.returncode == 0, result.stderr
    assert "refs/heads/chore/" not in (repo / "hook.log").read_text(encoding="utf-8")
    assert (work / "CHANGELOG.md").read_text(encoding="utf-8").startswith(
        "# EnhanciPy Changelog\n\n## [v1.0.1] — Fixes\n\n### Fixed\n\n- A thing.\n\n## [v1.0.0]")
    head = _git(work, "rev-parse", "HEAD").strip()
    remote = _git(work, "ls-remote", "origin")
    assert f"{head}\trefs/heads/main" in remote and f"{head}\trefs/tags/v1.0.1" in remote
    assert _git(work, "show", "HEAD:docs/features.json") == "[1]\n"
    assert "release create v1.0.1" in (repo / "gh.log").read_text(encoding="utf-8")


def test_failed_tests_put_main_back_and_publish_nothing(repo, monkeypatch):
    monkeypatch.setenv("TESTS_RC", "1")
    assert _release(repo, "1.0.1", "Fixes", str(repo / "notes.md"), "--no-feature").returncode != 0
    work = repo / "work"
    assert _git(work, "status", "-sb") == "## main...origin/main\n"
    assert _git(work, "branch", "--format=%(refname:short)") == "main\n"
    assert not (repo / "gh.log").exists()


@pytest.mark.parametrize("version, extra, reason", [
    ("1.0.0", ["--no-feature"], "not newer"),
    ("1.0", ["--no-feature"], "must look like"),
    ("1.0.1", [], "features.json"),
])
def test_bad_start_is_refused_before_anything_changes(repo, version, extra, reason):
    result = _release(repo, version, "Fixes", str(repo / "notes.md"), *extra)
    assert result.returncode != 0 and reason in result.stderr
    assert _git(repo / "work", "branch", "--format=%(refname:short)") == "main\n"


def test_unrelated_edits_are_refused(repo):
    (repo / "work" / "README.md").write_text("local edit\n", encoding="utf-8")
    result = _release(repo, "1.0.1", "Fixes", str(repo / "notes.md"), "--no-feature")
    assert "uncommitted changes: README.md" in result.stderr

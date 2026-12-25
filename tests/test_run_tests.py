"""tools/run_tests.py picks which tests a push must run; a wrong pick either
wastes minutes or lets a break through, so pin the rules the pre-push hook relies on."""

import importlib.util
import subprocess
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "run_tests_tool", Path(__file__).resolve().parent.parent / "tools" / "run_tests.py"
)
rt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rt)


def test_unplaceable_paths_run_everything():
    for path in ("tests/conftest.py", "tools/run_tests.py", "src/does_not_exist.py", "mystery.bin"):
        assert rt.select([path]) == rt.FULL, path


def test_release_change_runs_the_tests_that_read_it_not_everything():
    picked = rt.select([".info", "CHANGELOG.md", "docs/features.json", "README.md", ".gitignore"])
    for reader in ("test_version_sync", "test_readme_sync", "test_reseam_tracker"):
        assert f"tests/{reader}.py" in picked
    assert "tests/test_rish_script.py" not in picked


def test_src_change_selects_importers_not_unrelated_tests():
    picked = rt.select(["src/sources.py"])
    assert "tests/test_forgejo_sources.py" in picked
    assert "tests/test_pan_scroll.py" not in picked
    assert "tests/test_theme_tokens.py" not in picked


def test_script_change_selects_only_its_script_tests():
    picked = rt.select(["system/rish-install.sh"])
    assert "tests/test_rish_script.py" in picked
    assert "tests/test_mount_script.py" not in picked


def test_docs_only_change_runs_only_cheap_sync_tests():
    picked = rt.select(["NOTES.md"])
    assert "tests/test_version_sync.py" in picked
    assert "tests/test_rish_script.py" not in picked


def _git(repo, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
                   cwd=repo, check=True, capture_output=True)


@pytest.fixture
def repo(monkeypatch, tmp_path):
    """A real git repo with one commit; pytest runs are counted, not executed."""
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):  # set when run from a git hook
        monkeypatch.delenv(name, raising=False)
    _git(tmp_path, "init", "-q")
    (tmp_path / "app.py").write_text("1\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "one")
    monkeypatch.setattr(rt, "ROOT", tmp_path)
    runs = []

    def call(cmd, cwd=None):
        runs.append(cmd)
        return 0

    # subprocess.call is what runs pytest; git goes through subprocess.run.
    monkeypatch.setattr(rt.subprocess, "call", call)
    return tmp_path, runs


def test_code_that_passed_in_full_is_not_tested_again(repo):
    path, runs = repo
    (path / "app.py").write_text("2\n")
    (path / "new.py").write_text("untracked\n")
    assert rt.main(["full"]) == 0
    _git(path, "add", "-A")
    _git(path, "commit", "-qm", "two")  # committing what was tested changes nothing
    assert rt.main(["full"]) == 0
    assert len(runs) == 1


def test_an_edit_after_a_pass_is_tested_again(repo):
    path, runs = repo
    rt.main(["full"])
    (path / "app.py").write_text("2\n")
    rt.main(["full"])
    assert len(runs) == 2


def test_subset_and_failed_runs_are_not_remembered(repo, monkeypatch):
    _path, runs = repo
    monkeypatch.setattr(rt, "select", lambda paths: ["tests/test_x.py"])
    rt.main(["files", "x"])
    monkeypatch.setattr(rt.subprocess, "call", lambda cmd, cwd=None: 1)
    assert rt.main(["full"]) == 1
    assert rt.main(["full"]) == 1


def test_files_edited_during_the_run_are_not_remembered(repo, monkeypatch):
    path, _runs = repo
    monkeypatch.setattr(rt.subprocess, "call",
                        lambda cmd, cwd=None: (path / "app.py").write_text("late\n") and 0)
    rt.main(["full"])
    assert not (path / ".git" / "tests-green").exists()


def test_changed_sees_uncommitted_and_untracked_files(repo):
    path, _runs = repo
    (path / "app.py").write_text("2\n")
    (path / "new.py").write_text("x\n")
    assert sorted(rt._git_changed("HEAD")) == ["app.py", "new.py"]

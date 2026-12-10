"""tools/run_tests.py picks which tests a push must run; a wrong pick either
wastes minutes or lets a break through, so pin the rules the pre-push hook relies on."""

import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "run_tests_tool", Path(__file__).resolve().parent.parent / "tools" / "run_tests.py"
)
rt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rt)


def test_release_and_unplaceable_paths_run_everything():
    for path in (".info", "CHANGELOG.md", "docs/features.json", "tests/conftest.py",
                 "tools/run_tests.py", "src/does_not_exist.py", "mystery.bin"):
        assert rt.select([path]) == rt.FULL, path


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


def _run_main(monkeypatch, tmp_path, args, rc=0):
    green = tmp_path / "tests-green"
    green.touch()
    monkeypatch.setattr(rt.subprocess, "call", lambda cmd, cwd=None: rc)
    got = rt.main([*args, "--green-file", str(green), "--green-key", "TREE BASE"])
    return got, green.read_text(encoding="utf-8")


def test_full_suite_pass_records_green(monkeypatch, tmp_path):
    assert _run_main(monkeypatch, tmp_path, ["files", ".info"]) == (0, "TREE BASE\n")


def test_subset_pass_is_not_recorded_green(monkeypatch, tmp_path):
    # A later push of the same tree must still run the full suite.
    assert _run_main(monkeypatch, tmp_path, ["files", "src/sources.py"]) == (0, "")


def test_full_suite_failure_is_not_recorded_green(monkeypatch, tmp_path):
    assert _run_main(monkeypatch, tmp_path, ["full"], rc=1) == (1, "")

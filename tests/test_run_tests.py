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

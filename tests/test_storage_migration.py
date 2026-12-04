"""Shared-storage folder is Enhancipy/, separate from upstream Enhancify/."""

import re
from pathlib import Path

from src.environment import migrate_legacy_storage

ROOT = Path(__file__).resolve().parent.parent


def test_keystores_are_copied_not_moved(tmp_path):
    old, new = tmp_path / "Enhancify", tmp_path / "Enhancipy"
    old.mkdir()
    (old / "revancify.keystore").write_text("key")
    (old / "antisplit.keystore").write_text("ak")
    (old / "Patched").mkdir()
    migrate_legacy_storage(old, new)
    assert (new / "revancify.keystore").read_text() == "key"
    assert (new / "antisplit.keystore").read_text() == "ak"
    assert (old / "revancify.keystore").exists()  # upstream may own it
    assert not (new / "Patched").exists()  # only keys migrate


def test_existing_new_keystore_is_never_overwritten(tmp_path):
    old, new = tmp_path / "Enhancify", tmp_path / "Enhancipy"
    old.mkdir()
    new.mkdir()
    (old / "revancify.keystore").write_text("old")
    (new / "revancify.keystore").write_text("new")
    migrate_legacy_storage(old, new)
    assert (new / "revancify.keystore").read_text() == "new"


def test_no_old_folder_creates_nothing(tmp_path):
    migrate_legacy_storage(tmp_path / "Enhancify", tmp_path / "Enhancipy")
    assert not (tmp_path / "Enhancipy").exists()


def test_scripts_and_dialogs_use_enhancipy_folder():
    files = [*(ROOT / "system").glob("*.sh"), ROOT / "src/tui/screens/gmscore.py",
             ROOT / "src/tui/screens/pothelper.py"]
    for f in files:
        assert not re.search(r"(emulated/[^/\s]+|Internal Storage)/Enhancify/", f.read_text()), f.name

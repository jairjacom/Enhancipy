import os
from pathlib import Path

import pytest

os.environ.setdefault("ENHANCIPY_DEP_BOOTSTRAP", "0")
os.environ.setdefault("ENHANCIFY_BOOT_SECONDS", "0.01")

REPO_CONFIG = Path(__file__).resolve().parent.parent / ".config"


@pytest.fixture(autouse=True)
def reset_boot_seconds(monkeypatch):
    """Some tests lengthen the boot screen by writing os.environ directly.
    Restore the short boot after each one: under pytest-xdist the next test on
    the same worker is arbitrary and would otherwise inherit a 10s boot."""
    monkeypatch.setenv("ENHANCIFY_BOOT_SECONDS", "0.01")


@pytest.fixture(autouse=True)
def isolate_privilege_state():
    """The env singleton caches its privilege probe for the whole process, so a
    rooted test phone (or an earlier pilot test) would leak Root mode into later
    tests. Start each test non-privileged and restore afterwards."""
    from src.environment import env

    saved = (env._cached_privileges, env._privilege_override)
    env._cached_privileges = (False, False, "Non-privilege Mode")
    env._privilege_override = None
    try:
        yield
    finally:
        env._cached_privileges, env._privilege_override = saved


@pytest.fixture(autouse=True, scope="session")
def isolate_user_config(tmp_path_factory):
    """Point the src.config singleton at a throwaway .config for the whole run.

    src.config.config is a module-level singleton whose config_file is the
    repo-root .config — the user's live settings. Tests call config.set() and
    set_current_theme() on it (tests/test_enhancify.py::test_theme_manager
    resets THEME_ID to cyber_green), so an unisolated run silently reverts the
    user's chosen theme and toggles.
    """
    from src.config import config

    sandbox = tmp_path_factory.mktemp("enhancipy-config")
    original_file = config.config_file
    original_settings = dict(config.settings)

    config.config_file = sandbox / ".config"
    config.load_config()  # file missing -> writes DEFAULT_CONFIG into the sandbox
    try:
        yield config
    finally:
        config.config_file = original_file
        config.settings = original_settings


@pytest.fixture(autouse=True)
def restore_config_settings(isolate_user_config):
    """The sandbox lasts the whole run, so undo each test's config.set(): a
    toggle left behind would change whichever test runs next on that worker."""
    config = isolate_user_config
    saved = dict(config.settings)
    try:
        yield
    finally:
        config.settings = saved
        config.save_config()


@pytest.fixture(autouse=True, scope="session")
def isolate_patch_storage(tmp_path_factory):
    """Saved patch selections are written on every toggle; keep them out of
    the user's real Enhancipy storage folder."""
    from src.patches import patches_mgr

    original = patches_mgr.storage_dir
    patches_mgr.storage_dir = tmp_path_factory.mktemp("enhancipy-patch-storage")
    try:
        yield
    finally:
        patches_mgr.storage_dir = original

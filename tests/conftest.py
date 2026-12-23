import atexit
import functools
import inspect
import os
import shutil
import tempfile
from pathlib import Path

import pytest

os.environ.setdefault("ENHANCIPY_DEP_BOOTSTRAP", "0")
os.environ.setdefault("ENHANCIFY_BOOT_SECONDS", "0.01")


def _fresh_install() -> Path:
    """A throwaway workspace holding only what the repo ships."""
    repo = Path(__file__).resolve().parent.parent
    workspace = Path(tempfile.mkdtemp(prefix="enhancipy-workspace-"))
    atexit.register(shutil.rmtree, workspace, ignore_errors=True)
    for name in ("sources.json", "system", "utils", ".info"):
        (workspace / name).symlink_to(repo / name)
    return workspace


def _isolate_workspace(workspace: Path) -> None:
    """Point every manager at `workspace` instead of the user's checkout and
    shared storage (settings, sources, downloads, keystores). Otherwise a test
    can pass only because of something the user added on their own phone."""
    from src.antisplit import AntiSplitManager, antisplit_mgr
    from src.apkmirror import APKMirrorScraper, apkmirror_scraper
    from src.assets import AssetsManager, assets_mgr
    from src.config import ConfigManager, config
    from src.deps import DependencyBootstrap, deps
    from src.environment import Environment, env
    from src.features import (GmsCoreManager, KeystoreManager, PotHelperManager, StorageOperations,
                              gmscore_mgr, keystore_mgr, pothelper_mgr, storage_ops)
    from src.installer import AppInstaller, app_installer
    from src.patcher import PatcherEngine, patcher_engine
    from src.patches import PatchesManager, patches_mgr
    from src.reseam_runtime import ReseamRuntime
    from src.self_update import SelfUpdater
    from src.sources import SourcesManager, sources_mgr

    def default_to_workspace(cls):
        original = cls.__init__
        signature = inspect.signature(original)

        @functools.wraps(original)
        def init(self, *args, **kwargs):
            bound = signature.bind(self, *args, **kwargs)
            defaulted = bound.arguments.get("workspace_dir") is None
            if defaulted:
                bound.arguments["workspace_dir"] = workspace
            original(*bound.args, **bound.kwargs)
            if defaulted and cls is Environment:
                self.storage_dir = workspace / "storage"  # not the phone's shared storage

        cls.__init__ = init

    for cls in (Environment, ConfigManager, SourcesManager, AssetsManager, APKMirrorScraper,
                AntiSplitManager, AppInstaller, PatcherEngine, PatchesManager, DependencyBootstrap,
                GmsCoreManager, PotHelperManager, KeystoreManager, StorageOperations,
                ReseamRuntime, SelfUpdater):
        default_to_workspace(cls)
    # The shared instances already exist, so set them up again. Environment
    # first: the others read its storage folder.
    for instance in (env, config, sources_mgr, assets_mgr, apkmirror_scraper, antisplit_mgr,
                     app_installer, patcher_engine, patches_mgr, deps, gmscore_mgr,
                     pothelper_mgr, keystore_mgr, storage_ops):
        instance.__init__()


_isolate_workspace(_fresh_install())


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


@pytest.fixture(autouse=True)
def restore_config_settings():
    """The workspace lasts the whole run, so undo each test's config.set(): a
    toggle left behind would change whichever test runs next on that worker."""
    from src.config import config

    saved = dict(config.settings)
    try:
        yield
    finally:
        config.settings = saved
        config.save_config()

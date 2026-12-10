"""Which Morphe-style CLI jar lists, and patches with, a source's bundle.

Upstream CLI v2.7.0-dev.3 cannot load some bundles (NoClassDefFoundError PathOptionsKt), while
older CLIs still on disk can. EnhanciPy must (1) fall back to another installed CLI when the
resolved one cannot list the bundle, (2) remember the CLI that worked for the source, and
(3) use the remembered / resolved CLI for listing versions and for patching instead of the
newest file on disk.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from src.assets import AssetReleaseInfo, AssetsManager
from src.config import config
from src.tui.screens.patch_progress import PatchProgressScreen

BAD = "CLI-v2.7.0-dev.3.jar"  # newest on disk, cannot load the bundle
GOOD = "CLI-v2.6.3.jar"
OTHER = "CLI-v2.6.4-dev.1.jar"

LIST_OUT = """Name: Remove Ads
Description: no ads
Enabled: true
Compatible packages:
\tPackage name: com.waze
\tCompatible versions:
\t\t1.0
"""


class _Base(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.ws = Path(self._td.name)
        self.am = AssetsManager(workspace_dir=self.ws)
        self.src_dir = self.am.assets_dir / "Waze"
        self.src_dir.mkdir(parents=True)
        self._patches = [
            mock.patch("src.assets.shutil.which", return_value="java"),
            mock.patch("src.assets.sources_mgr.get_local_source", return_value=None),
        ]
        for p in self._patches:
            p.start()
            self.addCleanup(p.stop)
        self.calls: list[tuple[str, str]] = []  # (jar name, subcommand) per run_command

    def tearDown(self):
        self._td.cleanup()

    def jar(self, name: str, age: int) -> Path:
        """A CLI file; a larger ``age`` means older."""
        p = self.am.assets_dir / name
        p.write_bytes(b"")
        os.utime(p, (1_700_000_000 - age, 1_700_000_000 - age))
        return p

    def bundle(self, version: str, age: int = 0) -> Path:
        p = self.src_dir / f"Patches-{version}.mpp"
        p.write_bytes(b"")
        os.utime(p, (1_700_000_000 - age, 1_700_000_000 - age))
        return p

    def data(self, cli_version: str) -> None:
        (self.am.assets_dir / ".data").write_text(f"CLI_VERSION='{cli_version}'\n", encoding="utf-8")

    def release(self, cli_jar: str, patches_version: str = "v1") -> AssetReleaseInfo:
        cli_version = cli_jar.removeprefix("CLI-").removesuffix(".jar")
        return AssetReleaseInfo(
            source_name="Waze", patches_version=patches_version, patches_ext="mpp", patches_url="",
            patches_size=0, cli_version=cli_version, cli_url="", cli_size=0,
        )

    def fake_run(self, broken: set[str]):
        """run_command stand-in: CLIs named in ``broken`` exit 1, every other CLI lists LIST_OUT."""

        def run(cmd, timeout=None):
            jar, sub = Path(cmd[2]).name, cmd[3]
            self.calls.append((jar, sub))
            if jar in broken:
                return 1, "", "NoClassDefFoundError: app/morphe/patcher/patch/PathOptionsKt"
            return (0, "", "") if sub == "list-versions" else (0, LIST_OUT, "")

        return run

    def list_apps(self, rel: AssetReleaseInfo, broken: set[str]):
        with mock.patch("src.assets.run_command", side_effect=self.fake_run(broken)):
            return self.am.load_or_fetch_patches_json("Waze", rel)


class TestListingFallsBack(_Base):
    def test_other_cli_lists_the_bundle_when_the_resolved_one_cannot(self):
        self.jar(BAD, age=0)
        self.jar(GOOD, age=100)
        self.bundle("v1")
        result = self.list_apps(self.release(BAD), broken={BAD})
        self.assertEqual([e["pkgName"] for e in result], ["com.waze"])

    def test_fallback_tries_other_clis_newest_first(self):
        self.jar(BAD, age=0)
        self.jar(OTHER, age=50)
        self.jar(GOOD, age=100)
        self.bundle("v1")
        self.list_apps(self.release(BAD), broken={BAD, OTHER})
        tried = [jar for jar, sub in self.calls if sub == "list-patches"]
        self.assertEqual(tried, [BAD, OTHER, GOOD])

    def test_working_resolved_cli_is_the_only_one_run(self):
        self.jar(GOOD, age=0)
        self.jar(OTHER, age=50)
        self.bundle("v1")
        result = self.list_apps(self.release(GOOD), broken=set())
        self.assertTrue(result)
        self.assertEqual({jar for jar, _ in self.calls}, {GOOD})

    def test_no_cli_can_list_the_bundle(self):
        self.jar(BAD, age=0)
        self.jar(GOOD, age=100)
        self.bundle("v1")
        self.assertIsNone(self.list_apps(self.release(BAD), broken={BAD, GOOD}))
        self.assertFalse((self.src_dir / "Patches-v1.json").exists())


class TestChosenCli(_Base):
    def test_cli_that_listed_the_bundle_wins_over_a_newer_file(self):
        self.jar(BAD, age=0)
        self.jar(GOOD, age=100)
        self.bundle("v1")
        self.list_apps(self.release(BAD), broken={BAD})
        self.assertEqual(self.am.cli_for_source("Waze"), self.am.assets_dir / GOOD)

    def test_working_resolved_cli_is_remembered_over_a_newer_file(self):
        self.jar(OTHER, age=0)
        self.jar(GOOD, age=100)
        self.bundle("v1")
        self.list_apps(self.release(GOOD), broken=set())
        self.assertEqual(self.am.cli_for_source("Waze"), self.am.assets_dir / GOOD)

    def test_memory_belongs_to_one_bundle_version(self):
        self.jar(BAD, age=0)
        self.jar(GOOD, age=100)
        self.bundle("v1", age=10)
        self.list_apps(self.release(BAD), broken={BAD})
        self.bundle("v2")  # a newer bundle arrived: what worked for v1 proves nothing for it
        self.data("v2.6.3")
        self.assertEqual(self.am.cli_for_source("Waze"), self.am.assets_dir / GOOD)
        self.data("v2.7.0-dev.3")
        self.assertEqual(self.am.cli_for_source("Waze"), self.am.assets_dir / BAD)

    def test_resolved_cli_beats_a_stale_newer_file_when_nothing_is_remembered(self):
        """Use Pre-release turned off, dev.3 still on disk from an earlier run."""
        self.jar(BAD, age=0)
        self.jar(GOOD, age=100)
        self.bundle("v1")
        self.data("v2.6.3")
        self.assertEqual(self.am.cli_for_source("Waze"), self.am.assets_dir / GOOD)

    def test_newest_file_when_nothing_is_remembered_or_resolved(self):
        self.jar(BAD, age=0)
        self.jar(GOOD, age=100)
        self.bundle("v1")
        self.assertEqual(self.am.cli_for_source("Waze"), self.am.assets_dir / BAD)

    def test_newest_file_when_the_resolved_cli_is_not_on_disk(self):
        self.jar(BAD, age=0)
        self.jar(GOOD, age=100)
        self.bundle("v1")
        self.data("v9.9.9")
        self.assertEqual(self.am.cli_for_source("Waze"), self.am.assets_dir / BAD)

    def test_no_cli_at_all(self):
        self.bundle("v1")
        self.assertIsNone(self.am.cli_for_source("Waze"))


class TestUsers(_Base):
    def test_target_versions_runs_the_chosen_cli(self):
        self.jar(BAD, age=0)
        self.jar(GOOD, age=100)
        self.bundle("v1")
        self.list_apps(self.release(BAD), broken={BAD})
        self.calls.clear()
        with mock.patch("src.assets.run_command", side_effect=self.fake_run({BAD})):
            self.am.target_versions("Waze", "com.waze")
        self.assertEqual(self.calls, [(GOOD, "list-versions")])

    def test_patch_step_runs_the_chosen_cli(self):
        self.jar(BAD, age=0)
        self.jar(GOOD, age=100)
        self.bundle("v1")
        self.list_apps(self.release(BAD), broken={BAD})

        apk = self.ws / "in.apk"
        apk.write_bytes(b"")
        started = []
        screen = SimpleNamespace(
            app=SimpleNamespace(
                selected_app={"appName": "Waze", "version": "1", "pkgName": "com.waze", "apk_path": str(apk)},
            ),
            patch_in_progress=False,
            _start_elapsed_timer=lambda: None,
            run_patcher_worker=started.append,
        )
        with mock.patch("src.tui.screens.patch_progress.assets_mgr", self.am), \
             mock.patch("src.tui.screens.patch_progress.sources_mgr.get_local_source", return_value=None), \
             mock.patch.dict(config.settings, {"SOURCE": "Waze"}):
            PatchProgressScreen.start_patching_process(screen)
        self.assertEqual(len(started), 1)
        self.assertEqual(started[0].cli_jar, self.am.assets_dir / GOOD)


if __name__ == "__main__":
    unittest.main()

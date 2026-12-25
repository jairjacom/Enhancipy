"""
Storage screen cleanup: "Delete CLI & Patch Assets" must free the CLI cache too,
keep imported patch files (they cannot be re-downloaded) with the CLI they run on,
and state the size first. Root users are warned before their APKs are deleted.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import time
import unittest
import zipfile
from unittest import mock

from src.assets import AssetReleaseInfo, assets_mgr
from src.config import config
from src.environment import env
from src.sources import sources_mgr
from src.tui.app import EnhancifyApp


def _jar(path, patcher_version, padding=0):
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("app/morphe/patcher/version.properties", f"version={patcher_version}\n")
        zf.writestr("padding", b"\0" * padding)
    return path


def _file(path, size):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\0" * size)
    return path


def _press(button_id, confirm):
    """Tap a storage screen button, optionally confirm; return the dialog texts."""

    async def scenario():
        app = EnhancifyApp()
        async with app.run_test(size=(100, 40)) as pilot:
            await pilot.pause()
            app.push_screen("storage_mgr_screen")
            await pilot.pause()
            app.screen.query_one(f"#{button_id}").press()
            await pilot.pause()
            messages = [app.screen.message]
            if confirm:
                app.screen.query_one("#btn-yes").press()
                await pilot.pause()
                messages.append(app.screen.message)
            return messages

    return asyncio.run(scenario())


class _CleanWorkspace(unittest.TestCase):
    def setUp(self):
        self.addCleanup(self._wipe)
        self._wipe()

    def _wipe(self):
        sources_mgr.delete_local_source("Mine")
        assets_mgr.usage_file.unlink(missing_ok=True)
        for d in (assets_mgr.assets_dir, assets_mgr.cli_cache_dir):
            shutil.rmtree(d, ignore_errors=True)
            d.mkdir(parents=True)


class TestDeleteAssets(_CleanWorkspace):
    def test_clears_downloads_and_cache_but_keeps_imported_file_and_its_cli(self):
        sources_mgr.save_local_source("Mine", "1.0.0", "1.15.1")
        bundle = _file(assets_mgr.assets_dir / "Mine" / "Patches-v1.0.0.mpp", 10)
        needed = _jar(assets_mgr.assets_dir / "CLI-v1.jar", "1.15.1")
        other = _jar(assets_mgr.assets_dir / "CLI-v0.jar", "0.9.0")
        remote = _file(assets_mgr.assets_dir / "Anddea" / "Patches-v2.mpp", 1024)
        cached = _file(assets_mgr.cli_cache_dir / "Anddea" / "CLI-v2.jar", 2 * 1024 * 1024)

        question, result = _press("btn-del-assets", confirm=True)

        self.assertIn("2.0 MB", question)
        self.assertIn("Freed 2.0 MB", result)
        self.assertTrue(bundle.exists())
        self.assertTrue(needed.exists())
        self.assertFalse(other.exists())
        self.assertFalse(remote.exists())
        self.assertFalse(cached.exists())
        self.assertIsNotNone(assets_mgr.local_release_info("Mine"))

    def test_nothing_to_delete_asks_no_confirmation(self):
        (message,) = _press("btn-del-assets", confirm=False)
        self.assertIn("No downloaded", message)


DAY = 86400


def _old(path, days):
    """Date a download, and the folder holding it, ``days`` in the past."""
    then = time.time() - days * DAY
    for p in (path, path.parent):
        if p not in (assets_mgr.assets_dir, assets_mgr.cli_cache_dir):
            os.utime(p, (then, then))
    return path


def _record(**days_ago):
    """Write "last used N days ago" records; keys are names under assets/."""
    assets_mgr.usage_file.write_text(
        json.dumps({f"assets/{name}": time.time() - d * DAY for name, d in days_ago.items()}),
        encoding="utf-8",
    )


def _bundle(source, days):
    return _old(_file(assets_mgr.assets_dir / source / "Patches-v1.mpp", 1024), days)


class TestAutoCleanup(_CleanWorkspace):
    def _start_app(self):
        """Launch to the main menu; return the toast texts."""

        async def scenario():
            app = EnhancifyApp()
            async with app.run_test(size=(100, 40)) as pilot:
                await pilot.pause(0.3)
                return [n.message for n in app._notifications]

        return asyncio.run(scenario())

    def test_startup_deletes_only_what_was_not_used_in_time(self):
        config.set("AUTO_CLEANUP_DAYS", "7")
        stale = _bundle("Stale", 30)
        used = _bundle("Used", 30)
        fresh = _bundle("Fresh", 1)
        unrecorded = _bundle("Unrecorded", 30)
        sources_mgr.save_local_source("Mine", "1.0.0", "1.15.1")
        imported = _bundle("Mine", 30)
        _record(Stale=10, Used=2, Fresh=10, Mine=10)

        toasts = self._start_app()

        self.assertFalse(stale.parent.exists())
        for kept in (used, fresh, unrecorded, imported):
            self.assertTrue(kept.exists(), kept)
        self.assertIn("Cleaned up 1.0 KB of unused downloads.", toasts)
        self.assertIn("assets/Unrecorded", json.loads(assets_mgr.usage_file.read_text()))

    def test_old_versions_of_a_used_source_are_removed(self):
        src = assets_mgr.assets_dir / "Used"
        old = [_old(_file(src / name, 10), 30) for name in ("Patches-v1.mpp", "Patches-v1.json", "Apps-v1.json")]
        current = [_old(_file(src / name, 10), 20) for name in ("Patches-v2.mpp", "Patches-v2.json", "Apps-v2.json")]
        _record(Used=1)
        assets_mgr.delete_unused(7)
        self.assertEqual([f for f in old if f.exists()], [])
        self.assertEqual([f for f in current if not f.exists()], [])

    def test_fallback_cli_counts_as_used(self):
        jar = _old(_jar(assets_mgr.assets_dir / "CLI-v0.jar", "1.0.0"), 30)
        _record(**{"CLI-v0.jar": 30})
        assets_mgr.remember_cli("Anddea", jar, "v1")
        assets_mgr.delete_unused(7)
        self.assertTrue(jar.exists())

    def test_cli_signing_key_is_never_deleted(self):
        key = _old(_file(assets_mgr.assets_dir / "morphe-data" / "morphe.keystore", 10), 30)
        _record(**{"morphe-data": 300})
        assets_mgr.delete_unused(3)
        assets_mgr.delete_assets()
        self.assertTrue(key.exists())

    def test_unwritable_record_does_not_stop_startup(self):
        config.set("AUTO_CLEANUP_DAYS", "3")
        assets_mgr.usage_file.mkdir()
        self.addCleanup(assets_mgr.usage_file.rmdir)
        self.assertEqual(self._start_app(), [])

    def test_off_deletes_nothing(self):
        stale = _bundle("Stale", 30)
        _record(Stale=300)
        self.assertEqual(self._start_app(), [])
        self.assertTrue(stale.exists())

    def test_damaged_record_deletes_nothing(self):
        stale = _bundle("Stale", 30)
        assets_mgr.usage_file.write_text("[not json", encoding="utf-8")
        self.assertEqual(assets_mgr.delete_unused(3), 0)
        self.assertTrue(stale.exists())

    def test_loading_a_source_counts_as_use(self):
        bundle = _bundle("Anddea", 30)
        cli = _old(_jar(assets_mgr.assets_dir / "CLI-v1.jar", "1.0.0"), 30)
        cached = _old(_file(assets_mgr.cli_cache_dir / "Anddea" / "CLI-v1.jar", 10), 30)
        long_ago = time.time() - 300 * DAY
        keys = ("assets/Anddea", "assets/CLI-v1.jar", "cli_cache/Anddea")
        assets_mgr.usage_file.write_text(json.dumps(dict.fromkeys(keys, long_ago)), encoding="utf-8")
        config.set("SOURCE", "Anddea")
        rel = AssetReleaseInfo("Anddea", "v1", "mpp", "", 0, "v1", "", 0)

        async def scenario():
            app = EnhancifyApp()
            async with app.run_test(size=(100, 40)) as pilot:
                await pilot.pause()
                app.push_screen("app_select_screen")
                await app.workers.wait_for_complete()
                await pilot.pause()

        with mock.patch.object(assets_mgr, "fetch_source_release_info", return_value=rel), \
                mock.patch.object(assets_mgr, "detect_cli_capabilities"), \
                mock.patch.object(assets_mgr, "load_or_fetch_patches_json", return_value=None):
            asyncio.run(scenario())

        self.assertEqual(assets_mgr.delete_unused(3), 0)
        for kept in (bundle, cli, cached):
            self.assertTrue(kept.exists(), kept)

    def test_configure_screen_saves_the_choice(self):
        async def scenario():
            app = EnhancifyApp()
            async with app.run_test(size=(100, 40)) as pilot:
                await pilot.pause()
                app.push_screen("settings_screen")
                await pilot.pause()
                app.screen.query_one("#cat-cleanup").press()
                await pilot.pause()
                app.screen.query_one("#choice-3").press()  # Unused for 14 days
                await pilot.pause()

        asyncio.run(scenario())
        self.assertEqual(config.get("AUTO_CLEANUP_DAYS"), "14")


class TestDeleteAppsWarning(unittest.TestCase):
    def test_only_root_is_warned_about_remounting(self):
        env.set_privilege_override("root")
        self.assertIn("remount", _press("btn-del-terminal", confirm=False)[0])
        env.set_privilege_override("none")
        self.assertNotIn("remount", _press("btn-del-terminal", confirm=False)[0])


if __name__ == "__main__":
    unittest.main()

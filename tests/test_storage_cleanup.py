"""
Storage screen cleanup: "Delete CLI & Patch Assets" must free the CLI cache too,
keep imported patch files (they cannot be re-downloaded) with the CLI they run on,
and state the size first. Root users are warned before their APKs are deleted.
"""

from __future__ import annotations

import asyncio
import shutil
import unittest
import zipfile

from src.assets import assets_mgr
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


class TestDeleteAssets(unittest.TestCase):
    def setUp(self):
        self.addCleanup(self._wipe)
        self._wipe()

    def _wipe(self):
        sources_mgr.delete_local_source("Mine")
        for d in (assets_mgr.assets_dir, assets_mgr.cli_cache_dir):
            shutil.rmtree(d, ignore_errors=True)
            d.mkdir(parents=True)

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


class TestDeleteAppsWarning(unittest.TestCase):
    def test_only_root_is_warned_about_remounting(self):
        env.set_privilege_override("root")
        self.assertIn("remount", _press("btn-del-terminal", confirm=False)[0])
        env.set_privilege_override("none")
        self.assertNotIn("remount", _press("btn-del-terminal", confirm=False)[0])


if __name__ == "__main__":
    unittest.main()

"""
Every engine opens the patch list. For a Reseam app the list is filled from the launcher in a
worker after the screen mounts; the screen must never navigate from on_mount (the switch waits
for a screen that is still mounting and blocks the app's message loop, so no key or tap does
anything afterwards). The app must stay responsive on that screen.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("ENHANCIFY_BOOT_SECONDS", "0.01")

from src.assets import assets_mgr
from src.environment import env
from src.reseam import ENGINE_RESEAM
from src.reseam_patch import parse_inspection
from src.tui.app import EnhancifyApp
from src.tui.screens.main_menu import MainMenuScreen
from src.tui.screens.patch_select import PatchSelectScreen
from src.tui.widgets.dialogs import MessageDialog

INSPECTION = parse_inspection({
    "package": "p", "version": "1",
    "patches": [{"id": "p.one", "name": "One", "description": "d", "default": True, "hidden": False,
                 "incompatible": "", "supported_versions": [], "dependencies": [], "options": []}],
})


def _run_async(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


async def _wait_for(pilot, predicate, attempts: int = 60, delay: float = 0.05) -> bool:
    for _ in range(attempts):
        await pilot.pause()
        if predicate():
            return True
        await asyncio.sleep(delay)
    return False


class TestRealEntryPoints(unittest.TestCase):
    """The screens that hand over to patching, with the real screen stack under them.

    Each engine goes through each real entry point (version list, import from the app
    list) and must land on the patch list with the app still answering input. A Reseam
    app also runs its real worker (only the JVM call is replaced) and must fill the list.
    """

    def _walk(self, engine: str, entry: str):
        from types import SimpleNamespace

        from src.tui.screens.app_select import AppSelectScreen
        from src.tui.screens.version_select import VersionSelectScreen

        async def scenario(apk: Path, bundle: Path):
            with contextlib.ExitStack() as stack:
                stack.enter_context(patch.object(AppSelectScreen, "load_source_apps", lambda self: None))
                stack.enter_context(patch.object(
                    VersionSelectScreen, "load_versions", lambda self, force_refresh=False: None))
                stack.enter_context(patch.object(env, "check_network", return_value=(True, True, "Online")))
                stack.enter_context(patch.object(env, "check_privileges", return_value=(False, False, "No")))
                if engine == ENGINE_RESEAM:
                    stack.enter_context(patch("src.tui.screens.patch_select.inspect_bundle", return_value=INSPECTION))
                    stack.enter_context(patch("src.tui.screens.patch_select.latest_bundle", return_value=bundle))
                    stack.enter_context(patch.object(assets_mgr.trust, "pinned", return_value="ab" * 32))
                else:
                    stack.enter_context(patch.object(PatchSelectScreen, "load_patches", lambda self: None))
                app = EnhancifyApp()
                async with app.run_test(size=(80, 30)) as pilot:
                    self.assertTrue(
                        await _wait_for(pilot, lambda: isinstance(app.screen, MainMenuScreen))
                    )
                    app.selected_app = {"appName": "App", "pkgName": "p", **({"engine": engine} if engine else {})}
                    if entry == "version":
                        screen = VersionSelectScreen()
                        app.push_screen(screen)
                        await pilot.pause()
                        screen._on_raw_apk_choice(False, SimpleNamespace(version="1"), Path("."), apk)
                    else:
                        screen = AppSelectScreen()
                        app.push_screen(screen)
                        await pilot.pause()
                        screen.release_info = SimpleNamespace(engine=engine)
                        screen._finish_import(
                            SimpleNamespace(pkg_name="p", app_name="App", version_name="1", extension="apk"),
                            apk,
                        )
                    label = f"{entry}/{engine or 'classic'}"
                    self.assertTrue(
                        await _wait_for(pilot, lambda: isinstance(app.screen, PatchSelectScreen)),
                        f"{label}: expected PatchSelectScreen, got {type(app.screen).__name__}",
                    )
                    if engine == ENGINE_RESEAM:
                        self.assertTrue(
                            await _wait_for(pilot, lambda: app.screen.inspection is not None),
                            f"{label}: the patch list never loaded",
                        )
                        self.assertEqual(app.screen.enabled_patches, {"p.one"})
                    app.push_screen(MessageDialog("t", "m"))
                    self.assertTrue(await _wait_for(pilot, lambda: isinstance(app.screen, MessageDialog)))
                    await pilot.click("#btn-ok")
                    self.assertTrue(
                        await _wait_for(pilot, lambda: isinstance(app.screen, PatchSelectScreen)),
                        f"{label}: app stopped answering input",
                    )

        with tempfile.TemporaryDirectory() as td:
            apk = Path(td) / "app.apk"
            apk.write_bytes(b"apk")
            bundle = Path(td) / "Patches-v1.reseam"
            bundle.write_bytes(b"bundle")
            with patch("src.patches.patches_mgr.storage_dir", Path(td)):
                _run_async(scenario(apk, bundle))

    def test_every_engine_through_every_entry_point(self):
        for engine in (ENGINE_RESEAM, ""):
            for entry in ("version", "import"):
                with self.subTest(engine=engine or "classic", entry=entry):
                    self._walk(engine, entry)


if __name__ == "__main__":
    unittest.main()

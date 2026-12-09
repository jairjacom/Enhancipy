"""
Reseam apps skip the patch list. They used to get there by mounting
PatchSelectScreen and switching away from it inside on_mount; the switch waited
for a screen that was still mounting and blocked the app's message loop, so after
"Patching completed" no key or tap did anything. The app must open the progress
screen directly and stay responsive.
"""

from __future__ import annotations

import asyncio
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("ENHANCIFY_BOOT_SECONDS", "0.01")

from src.environment import env
from src.reseam import ENGINE_RESEAM
from src.tui.app import EnhancifyApp
from src.tui.screens.main_menu import MainMenuScreen
from src.tui.screens.patch_progress import PatchProgressScreen
from src.tui.screens.patch_select import PatchSelectScreen
from src.tui.widgets.dialogs import MessageDialog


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


class TestReseamPatchFlow(unittest.TestCase):
    def test_reseam_app_goes_straight_to_progress_and_dialog_dismisses(self):
        async def scenario():
            with (
                patch.object(PatchProgressScreen, "start_patching_process", lambda self: None),
                patch.object(env, "check_network", return_value=(True, True, "Online")),
                patch.object(env, "check_privileges", return_value=(False, False, "No")),
            ):
                app = EnhancifyApp()
                async with app.run_test(size=(80, 30)) as pilot:
                    self.assertTrue(
                        await _wait_for(pilot, lambda: isinstance(app.screen, MainMenuScreen))
                    )
                    app.selected_app = {"appName": "App", "version": "1", "pkgName": "p", "engine": ENGINE_RESEAM}
                    app.open_patch_selection()
                    self.assertTrue(
                        await _wait_for(pilot, lambda: isinstance(app.screen, PatchProgressScreen))
                    )
                    self.assertFalse(any(isinstance(s, PatchSelectScreen) for s in app.screen_stack))

                    app.push_screen(MessageDialog("Success", "done"))
                    self.assertTrue(
                        await _wait_for(pilot, lambda: isinstance(app.screen, MessageDialog))
                    )
                    await pilot.click("#btn-ok")
                    self.assertTrue(
                        await _wait_for(pilot, lambda: isinstance(app.screen, PatchProgressScreen)),
                        "OK did not dismiss the dialog: the app stopped processing input",
                    )

        _run_async(scenario())

    def test_classic_app_still_opens_patch_list(self):
        async def scenario():
            with (
                patch.object(PatchSelectScreen, "load_patches", lambda self: None),
                patch.object(env, "check_network", return_value=(True, True, "Online")),
                patch.object(env, "check_privileges", return_value=(False, False, "No")),
            ):
                app = EnhancifyApp()
                async with app.run_test(size=(80, 30)) as pilot:
                    self.assertTrue(
                        await _wait_for(pilot, lambda: isinstance(app.screen, MainMenuScreen))
                    )
                    app.selected_app = {"appName": "App", "version": "1", "pkgName": "p"}
                    app.open_patch_selection()
                    self.assertTrue(
                        await _wait_for(pilot, lambda: isinstance(app.screen, PatchSelectScreen))
                    )

        _run_async(scenario())


class TestRealEntryPoints(unittest.TestCase):
    """The screens that hand over to patching, with the real screen stack under them.

    Each engine goes through each real entry point (version list, import from the app
    list) and must land on the right screen with the app still answering input.
    """

    def _walk(self, engine: str, entry: str):
        from pathlib import Path
        from types import SimpleNamespace

        from src.tui.screens.app_select import AppSelectScreen
        from src.tui.screens.version_select import VersionSelectScreen

        want = PatchProgressScreen if engine == ENGINE_RESEAM else PatchSelectScreen

        async def scenario():
            with (
                patch.object(AppSelectScreen, "load_source_apps", lambda self: None),
                patch.object(VersionSelectScreen, "load_versions", lambda self, force_refresh=False: None),
                patch.object(PatchProgressScreen, "start_patching_process", lambda self: None),
                patch.object(PatchSelectScreen, "load_patches", lambda self: None),
                patch.object(env, "check_network", return_value=(True, True, "Online")),
                patch.object(env, "check_privileges", return_value=(False, False, "No")),
            ):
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
                        screen._on_raw_apk_choice(
                            False, SimpleNamespace(version="1"), Path("."), Path("x.apk")
                        )
                    else:
                        screen = AppSelectScreen()
                        app.push_screen(screen)
                        await pilot.pause()
                        screen.release_info = SimpleNamespace(engine=engine)
                        screen._finish_import(
                            SimpleNamespace(pkg_name="p", app_name="App", version_name="1", extension="apk"),
                            Path("x.apk"),
                        )
                    self.assertTrue(
                        await _wait_for(pilot, lambda: isinstance(app.screen, want)),
                        f"{entry}/{engine or 'classic'}: expected {want.__name__}, got {type(app.screen).__name__}",
                    )
                    app.push_screen(MessageDialog("t", "m"))
                    self.assertTrue(await _wait_for(pilot, lambda: isinstance(app.screen, MessageDialog)))
                    await pilot.click("#btn-ok")
                    self.assertTrue(
                        await _wait_for(pilot, lambda: isinstance(app.screen, want)),
                        f"{entry}/{engine or 'classic'}: app stopped answering input",
                    )

        _run_async(scenario())

    def test_every_engine_through_every_entry_point(self):
        for engine in (ENGINE_RESEAM, ""):
            for entry in ("version", "import"):
                with self.subTest(engine=engine or "classic", entry=entry):
                    self._walk(engine, entry)


if __name__ == "__main__":
    unittest.main()

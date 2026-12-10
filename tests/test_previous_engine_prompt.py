"""
Previous Reseam engine retry prompt.

When a Reseam patch run fails because the engine itself failed (not a patch or
bundle), PatchProgressScreen offers to retry the same build on the previous
engine, but only if the user turned Previous Reseam Engine on. These tests drive
the real screen through its worker and dialogs; only the patcher run and the pin
lookup are replaced.
"""

from __future__ import annotations

import asyncio
import os
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("ENHANCIFY_BOOT_SECONDS", "0.01")

from src.config import config
from src.patcher import PatchExecutionConfig, patcher_engine
from src.tui.app import EnhancifyApp
from src.tui.screens.patch_progress import PatchProgressScreen
from src.tui.widgets.dialogs import ConfirmDialog, MessageDialog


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


def _cfg() -> PatchExecutionConfig:
    return PatchExecutionConfig(
        source_name="Anddea",
        app_name="TestApp",
        app_version="1.0",
        pkg_name="com.test.app",
        input_apk_path=Path("in.apk"),
        output_apk_path=Path("out.apk"),
        cli_jar=None,
        patches_file=Path("bundle.reseam"),
        enabled_patches=set(),
        patch_options=[],
    )


def _drive(*, toggle: str, engine_failed: bool, previous, answer: str | None):
    """Run one failing patch. Returns (dialog seen, retry-run engine flags, final screen)."""
    calls: list[bool] = []

    def fake_run_patch(cfg, log_cb, prog_cb):
        calls.append(cfg.use_previous_engine)
        if cfg.use_previous_engine:
            patcher_engine.last_engine_failed = False
            return True, "ok"
        patcher_engine.last_engine_failed = engine_failed
        return False, "The engine crashed"

    async def scenario():
        with (
            patch.dict(config.settings, {"PREVIOUS_RESEAM_ENGINE": toggle}),
            patch.object(PatchProgressScreen, "start_patching_process", lambda self: None),
            patch.object(patcher_engine, "run_patch", side_effect=fake_run_patch),
            patch("src.tui.screens.patch_progress.previous_pin", return_value=previous),
        ):
            app = EnhancifyApp()
            async with app.run_test(size=(80, 24)) as pilot:
                await pilot.pause()
                app.selected_app = {"appName": "TestApp", "version": "1.0", "pkgName": "com.test.app"}
                screen = PatchProgressScreen()
                app.push_screen(screen)
                await pilot.pause()
                screen.patch_in_progress = True
                screen._start_elapsed_timer()
                screen.run_patcher_worker(_cfg())

                await _wait_for(
                    pilot, lambda: isinstance(app.screen, (ConfirmDialog, MessageDialog))
                )
                first = app.screen
                if answer and isinstance(first, ConfirmDialog):
                    await pilot.click(f"#btn-{answer}")
                    if answer == "yes":
                        await _wait_for(
                            pilot,
                            lambda: isinstance(app.screen, MessageDialog)
                            and app.screen.dialog_title == "Success",
                        )
                    else:
                        await _wait_for(pilot, lambda: app.screen is not first)
                    await pilot.pause()
                return first, list(calls), app.screen

    return _run_async(scenario())


class TestPreviousEnginePrompt(unittest.TestCase):
    def test_engine_failure_offers_retry_and_yes_reruns_on_previous_engine(self):
        first, calls, final = _drive(
            toggle="on", engine_failed=True, previous={"engine": "1.3.0"}, answer="yes"
        )
        self.assertIsInstance(first, ConfirmDialog)
        self.assertEqual(first.dialog_title, "Reseam Engine Failed")
        self.assertIn("1.3.0", first.message)
        self.assertEqual(calls, [False, True])
        self.assertIsInstance(final, MessageDialog)
        self.assertEqual(final.dialog_title, "Success")

    def test_no_does_not_rerun(self):
        first, calls, final = _drive(
            toggle="on", engine_failed=True, previous={"engine": "1.3.0"}, answer="no"
        )
        self.assertIsInstance(first, ConfirmDialog)
        self.assertEqual(calls, [False])
        self.assertNotIsInstance(final, MessageDialog)

    def test_no_previous_engine_says_so_instead_of_asking(self):
        first, calls, _ = _drive(toggle="on", engine_failed=True, previous=None, answer=None)
        self.assertIsInstance(first, MessageDialog)
        self.assertEqual(first.dialog_title, "Patching Failed")
        self.assertIn("No previous Reseam engine", first.message)
        self.assertEqual(calls, [False])

    def test_toggle_off_never_asks(self):
        first, calls, _ = _drive(
            toggle="off", engine_failed=True, previous={"engine": "1.3.0"}, answer=None
        )
        self.assertIsInstance(first, MessageDialog)
        self.assertEqual(first.dialog_title, "Patching Failed")
        self.assertEqual(calls, [False])

    def test_patch_or_bundle_failure_never_asks(self):
        first, calls, _ = _drive(
            toggle="on", engine_failed=False, previous={"engine": "1.3.0"}, answer=None
        )
        self.assertIsInstance(first, MessageDialog)
        self.assertEqual(first.dialog_title, "Patching Failed")
        self.assertEqual(calls, [False])


if __name__ == "__main__":
    unittest.main()

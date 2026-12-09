"""
The Install button must tell the installer whether the APK came from the Reseam
engine: that decides whether a custom EC keystore was already applied by the
engine (no re-sign) or still has to be applied (ticket 05).
"""

from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("ENHANCIFY_BOOT_SECONDS", "0.01")

from src.installer import InstallResult
from src.reseam import ENGINE_RESEAM
from src.tui.app import EnhancifyApp
from src.tui.screens.patch_progress import PatchProgressScreen


async def _install_and_get_flag(engine: str | None) -> bool:
    tmp = tempfile.NamedTemporaryFile(suffix=".apk", delete=False)
    tmp.close()
    apk = Path(tmp.name)
    try:
        with (
            patch.object(PatchProgressScreen, "start_patching_process", lambda self: None),
            patch(
                "src.tui.screens.patch_progress.app_installer.install_or_export",
                return_value=InstallResult(True, "ok"),
            ) as install,
            patch("src.tui.screens.patch_progress.env.check_privileges", return_value=(False, True, "")),
        ):
            app = EnhancifyApp()
            async with app.run_test(size=(80, 24)) as pilot:
                await pilot.pause()
                app.selected_app = {"appName": "A", "version": "1.0", "pkgName": "com.test.app"}
                if engine:
                    app.selected_app["engine"] = engine
                screen = PatchProgressScreen()
                app.push_screen(screen)
                await pilot.pause()
                screen.output_apk = apk
                screen.action_install()
                for _ in range(60):
                    await pilot.pause()
                    if install.called:
                        break
                    await asyncio.sleep(0.05)
            install.assert_called_once()
            return install.call_args.kwargs["reseam"]
    finally:
        apk.unlink(missing_ok=True)


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class TestReseamFlagReachesInstaller(unittest.TestCase):
    def test_reseam_app_is_flagged(self):
        self.assertTrue(_run(_install_and_get_flag(ENGINE_RESEAM)))

    def test_classic_app_is_not(self):
        self.assertFalse(_run(_install_and_get_flag(None)))

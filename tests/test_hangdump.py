"""
`kill -USR1` must report what a frozen app is doing. The Reseam post-patch freeze was
a blocked App message pump: the idle event loop and a stuck switch_screen task were the
only clues, so the state dump has to show the screen stack, the pending message count
and any non-idle task.
"""

from __future__ import annotations

import asyncio
import os
import signal
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("ENHANCIFY_BOOT_SECONDS", "0.01")

from src.environment import env
from src.hangdump import install_state_dump
from src.tui.app import EnhancifyApp
from src.tui.screens.main_menu import MainMenuScreen


def _run_async(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class TestStateDump(unittest.TestCase):
    def test_usr1_writes_screen_stack_queue_and_the_stuck_task(self):
        out = Path(tempfile.mkdtemp()) / "hang_state.txt"

        async def scenario():
            with (
                patch.object(env, "check_network", return_value=(True, True, "Online")),
                patch.object(env, "check_privileges", return_value=(False, False, "No")),
            ):
                app = EnhancifyApp()
                async with app.run_test(size=(80, 30)) as pilot:
                    for _ in range(60):
                        await pilot.pause()
                        if isinstance(app.screen, MainMenuScreen):
                            break
                    self.assertTrue(install_state_dump(app, lambda: out))

                    never = asyncio.get_running_loop().create_future()

                    async def stuck_switch():
                        await never

                    task = asyncio.create_task(stuck_switch(), name="stuck-switch")
                    os.kill(os.getpid(), signal.SIGUSR1)
                    for _ in range(100):
                        await asyncio.sleep(0.02)
                        if out.exists():
                            break
                    task.cancel()
                    never.cancel()

        _run_async(scenario())
        text = out.read_text()
        self.assertIn("MainMenuScreen", text)
        self.assertIn("app queue:", text)
        self.assertIn("stuck-switch", text)
        self.assertNotIn("--- message pump", text)  # idle pumps are counted, not listed


if __name__ == "__main__":
    unittest.main()

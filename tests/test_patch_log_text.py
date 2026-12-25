"""
The patch screen's log shows patcher output as written: as markup, "[main]" or
"[a, b]" vanished and a stray "[/]" raised.
"""

from __future__ import annotations

import asyncio
import unittest

from textual.widgets import RichLog

from src.tui.app import EnhancifyApp
from src.tui.screens.patch_progress import PatchProgressScreen

LINE = "INFO: [main] keys [a, b] stray [/] done"


class TestPatchLogText(unittest.TestCase):
    def test_bracketed_output_is_kept(self):
        async def scenario():
            app = EnhancifyApp()
            async with app.run_test(size=(100, 40)) as pilot:
                await pilot.pause()
                # No app selected: the screen reports missing input, the log stays usable.
                app.push_screen(PatchProgressScreen())
                await pilot.pause()
                screen = next(s for s in app.screen_stack if isinstance(s, PatchProgressScreen))
                log = screen.query_one("#log-viewer", RichLog)
                log.write(LINE)
                await pilot.pause()
                return "".join(strip.text for strip in log.lines)

        self.assertIn(LINE, asyncio.run(scenario()))


if __name__ == "__main__":
    unittest.main()

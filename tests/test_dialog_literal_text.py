"""
Release notes and patch descriptions come from outside: they are shown as written.
Textual's markup parser dropped Markdown link labels such as "[c9fc1df](url)".
"""

from __future__ import annotations

import asyncio
import unittest

from src.theme import THEMES
from src.tui.app import EnhancifyApp
from src.tui.widgets.dialogs import (
    ChangelogDialog,
    ChecklistDialog,
    InputDialog,
    PatchDescriptionDialog,
    SelectDialog,
)

# A hex hash starting with a letter vanished; the bare tags broke the parser.
NOTES = "* Hide suggested accounts ([c9fc1df](https://example.com/c9fc1df)) [bold] [/] [link=x]"


class TestDialogsShowTextAsWritten(unittest.TestCase):
    def test_outside_text_is_shown_in_full_in_every_theme(self):
        dialogs = (
            lambda: ChangelogDialog("Piko", "Patches-v1.mpp", 1, NOTES),
            lambda: PatchDescriptionDialog("Patch", NOTES),
            lambda: SelectDialog("Edit", NOTES, [("a", "a")]),
            lambda: ChecklistDialog("Edit", NOTES, ["a"], []),
            lambda: InputDialog("Edit", NOTES),
        )

        async def scenario():
            app = EnhancifyApp()
            async with app.run_test(size=(100, 40)) as pilot:
                await pilot.pause()
                for theme in THEMES:
                    app.apply_theme(theme.id)
                    for make in dialogs:
                        dialog = make()
                        app.push_screen(dialog)
                        await pilot.pause()
                        shown = [label.visual.plain for label in dialog.query(".dialog-message")]
                        self.assertIn(NOTES, shown, f"{type(dialog).__name__} in {theme.id}")
                        app.pop_screen()
                        await pilot.pause()

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()

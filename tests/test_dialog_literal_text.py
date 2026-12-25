"""
Release notes and patch descriptions come from outside: they are shown as written.
Textual's markup parser dropped Markdown link labels such as "[c9fc1df](url)".
The changelog popup alone then hides link addresses and keeps their labels.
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
SHORT_NOTES = "* Hide suggested accounts (c9fc1df) [bold] [/] [link=x]"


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
                        expected = SHORT_NOTES if isinstance(dialog, ChangelogDialog) else NOTES
                        self.assertIn(expected, shown, f"{type(dialog).__name__} in {theme.id}")
                        app.pop_screen()
                        await pilot.pause()

        asyncio.run(scenario())


class TestChangelogLinks(unittest.TestCase):
    def test_addresses_are_hidden_and_labels_kept(self):
        cases = {
            "## [3.13.0](https://x.io/compare/v1...v2) (2026-12-24)": "## 3.13.0 (2026-12-24)",
            "([#1](https://x.io/1)) ([ab](https://x.io/ab))": "(#1) (ab)",
            "see [the [beta] guide](https://x.io/a_(b)) now": "see the [beta] guide now",
            "![logo](https://x.io/logo.png) Piko": "logo Piko",
            # Not links: a tag before a parenthesis, and a bare address.
            "[Instagram] (beta) https://x.io/plain": "[Instagram] (beta) https://x.io/plain",
        }
        for raw, shown in cases.items():
            self.assertEqual(ChangelogDialog("s", "p", 1, raw).changelog, shown)


if __name__ == "__main__":
    unittest.main()

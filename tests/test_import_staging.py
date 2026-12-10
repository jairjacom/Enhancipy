"""Imports are worked on inside the workspace, and the early Optimize Libs rewrite yields to the CLI strip."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from src.antisplit import optimize_before_patching
from src.config import config
from src.reseam import ENGINE_RESEAM
from src.tui.screens.app_select import AppSelectScreen


class TestOptimizeBeforePatching(unittest.TestCase):
    def _gate(self, optimize, cli_strip, engine=""):
        config.set("OPTIMIZE_LIBS", optimize)
        config.set("CLI_RIPLIB_ANTISPLIT", cli_strip)
        return optimize_before_patching(engine)

    def test_optimize_off_never_rewrites(self):
        self.assertFalse(self._gate("off", "off"))
        self.assertFalse(self._gate("off", "on", ENGINE_RESEAM))

    def test_optimize_on_rewrites_by_default(self):
        self.assertTrue(self._gate("on", "off"))

    def test_cli_strip_replaces_the_early_rewrite_for_mpp(self):
        self.assertFalse(self._gate("on", "on"))

    def test_reseam_has_no_cli_so_it_keeps_the_early_rewrite(self):
        self.assertTrue(self._gate("on", "on", ENGINE_RESEAM))


class TestStagedPath(unittest.TestCase):
    def test_import_lands_under_workspace_apps_not_next_to_the_picked_file(self):
        with tempfile.TemporaryDirectory() as td:
            prev = config.workspace_dir
            config.workspace_dir = Path(td)
            try:
                meta = SimpleNamespace(app_name="You/Tube", version_name="20.1.2")
                staged = AppSelectScreen._staged_apk_path(meta)
            finally:
                config.workspace_dir = prev
            self.assertEqual(staged, Path(td) / "apps" / "You_Tube" / "20.1.2.apk")
            self.assertTrue(staged.parent.is_dir())


if __name__ == "__main__":
    unittest.main()

"""Legacy / NewX patch families for mixed bundles such as crimera/piko."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.assets import AssetsManager
from src.patch_family import LEGACY, NEWX, split_families

OLD = "12.19.1-release.0"
NEW = ["12.45.1-prod.01", "12.46.1-prod.01"]


class SplitFamiliesTests(unittest.TestCase):
    VERSIONS = {
        "Remove Ads": [OLD],
        "Disable Play Store updates": [OLD, *NEW],
        "NewX: Remove ads": NEW,
        "NewX: Clone": NEW,
    }
    NAMES = list(VERSIONS) + ["Universal patch"]

    def test_families_from_prefix_and_versions(self):
        fam = split_families(self.NAMES, self.VERSIONS)
        self.assertEqual(set(fam[NEWX]), {"NewX: Remove ads", "NewX: Clone", "Disable Play Store updates", "Universal patch"})
        self.assertEqual(set(fam[LEGACY]), {"Remove Ads", "Disable Play Store updates", "Universal patch"})

    def test_shared_patch_appears_in_both(self):
        fam = split_families(self.NAMES, self.VERSIONS)
        self.assertIn("Disable Play Store updates", fam[LEGACY])
        self.assertIn("Disable Play Store updates", fam[NEWX])

    def test_legacy_only_patch_never_in_newx(self):
        self.assertNotIn("Remove Ads", split_families(self.NAMES, self.VERSIONS)[NEWX])

    def test_without_version_metadata_name_decides(self):
        fam = split_families(self.NAMES, {})
        self.assertEqual(set(fam[NEWX]), {"NewX: Remove ads", "NewX: Clone"})
        self.assertIn("Disable Play Store updates", fam[LEGACY])

    def test_single_family_bundle_is_not_split(self):
        self.assertEqual(split_families(["A", "B"], {"A": [OLD]}), {})
        self.assertEqual(split_families(["NewX: A", "NewX: B"], {}), {})


CLI_OUT = """INFO: Morphe data root: x
Index: 0
Name: Remove Ads
Description: null
Enabled: true
Compatible packages:
\tPackage name: com.twitter.android
\tCompatible versions:
\t\t12.19.1-release.0

Index: 1
Name: Disable Play Store updates
Description: shared
Enabled: true
Compatible packages:
\tPackage name: com.twitter.android
\tCompatible versions:
\t\t12.19.1-release.0
\tPackage name: com.twitter.android
\tCompatible versions:
\t\t12.45.1-prod.01
\tPackage name: com.instagram.android
\tCompatible versions:
\t\t456.0.0.53.78
\tVersion codes:
\t\t456.0.0.53.78: ARM64_V8A=386214534

Index: 2
Name: NewX: Clone
Description: null
Enabled: true
Compatible packages:
\tPackage name: com.twitter.android
\tCompatible versions:
\t\t12.45.1-prod.01
"""


class CliParserRecordsVersionsTests(unittest.TestCase):
    def test_per_patch_versions_recorded_per_package(self):
        td = Path(tempfile.mkdtemp())
        jar, mpp = td / "cli.jar", td / "p.mpp"
        jar.write_bytes(b"")
        mpp.write_bytes(b"")
        calls = [(0, "", ""), (0, CLI_OUT, "")]
        with mock.patch("src.assets.shutil.which", return_value="java"), \
             mock.patch("src.assets.run_command", side_effect=calls):
            result = AssetsManager().parse_patches_json_from_cli(jar, mpp, "Piko", td / "out.json")
        by_pkg = {e["pkgName"]: e for e in result}
        pv = by_pkg["com.twitter.android"]["patchVersions"]
        self.assertEqual(pv["Remove Ads"], ["12.19.1-release.0"])
        self.assertEqual(pv["Disable Play Store updates"], ["12.19.1-release.0", "12.45.1-prod.01"])
        self.assertEqual(pv["NewX: Clone"], ["12.45.1-prod.01"])
        # Instagram's version code line must not leak in as a version.
        self.assertEqual(by_pkg["com.instagram.android"]["patchVersions"], {"Disable Play Store updates": ["456.0.0.53.78"]})


def _run_async(coro):
    import asyncio

    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class PatchScreenFamilyTests(unittest.TestCase):
    META = [{
        "pkgName": "com.twitter.android",
        "versions": [],
        "patches": {
            "recommended": ["Remove Ads", "Disable Play Store updates", "NewX: Remove ads", "NewX: Clone"],
            "optional": [],
        },
        "options": [],
        "descriptions": {},
        "patchVersions": {
            "Remove Ads": [OLD],
            "Disable Play Store updates": [OLD, *NEW],
            "NewX: Remove ads": NEW,
            "NewX: Clone": NEW,
        },
    }]

    def test_family_toggle_scopes_list_and_selection(self):
        import json
        import os

        from src.assets import assets_mgr
        from src.config import config
        from src.patches import patches_mgr
        from src.tui.app import EnhancifyApp
        from src.tui.screens.main_menu import MainMenuScreen
        from src.tui.screens.patch_select import PatchSelectScreen

        os.environ["ENHANCIFY_BOOT_SECONDS"] = "0.05"
        td = Path(tempfile.mkdtemp())
        (td / "Anddea").mkdir()  # must be a shipped source: startup rejects unknown ones
        (td / "Anddea" / "Patches-v1.json").write_text(json.dumps(self.META), encoding="utf-8")

        async def _run():
            app = EnhancifyApp()
            async with app.run_test(size=(100, 40)) as pilot:
                for _ in range(300):
                    if isinstance(app.screen, MainMenuScreen):
                        break
                    await pilot.pause(0.02)
                app.selected_app = {"pkgName": "com.twitter.android", "appName": "X"}
                app.push_screen("patch_select_screen")
                for _ in range(300):
                    if isinstance(app.screen, PatchSelectScreen) and app.screen.all_patches:
                        break
                    await pilot.pause(0.02)
                screen = app.screen
                await pilot.pause(0.2)

                names = {p["name"] for p in screen.all_patches}
                self.assertEqual(screen.family, LEGACY)
                self.assertEqual(names, {"Remove Ads", "Disable Play Store updates"})
                self.assertEqual(screen.enabled_patches, names)

                await pilot.click("#btn-family")
                await pilot.pause(0.1)
                names = {p["name"] for p in screen.all_patches}
                self.assertEqual(screen.family, NEWX)
                self.assertEqual(names, {"NewX: Remove ads", "NewX: Clone", "Disable Play Store updates"})
                self.assertEqual(screen.enabled_patches, names)

                await pilot.click("#btn-none")  # deselect all affects the visible family only
                await pilot.click("#btn-family")
                await pilot.pause(0.1)
                self.assertEqual(screen.enabled_patches, {"Remove Ads", "Disable Play Store updates"})

        with mock.patch.object(assets_mgr, "assets_dir", td), \
             mock.patch.dict(config.settings, {"SOURCE": "Anddea"}), \
             mock.patch.object(patches_mgr, "get_enabled_patches_for_pkg", return_value=set()):
            _run_async(_run())


if __name__ == "__main__":
    unittest.main()

"""The app list of a Reseam source comes from the bundle's own manifest.

The SDK can only inspect patches with an APK in hand, and the app list is needed
before any APK exists, so the bundle's declared compatibility is read directly.
"""
from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path

from src import reseam

KEY = "ab" * 32


def bundle(td: Path, body: str, fmt: int = 1) -> Path:
    path = td / "b.reseam"
    manifest = f'[bundle]\nname = "x"\nformat_version = {fmt}\nversion = "5.0.0"\nengine = "1.4.1"\n{body}'
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/vnd.reseam.bundle", compress_type=zipfile.ZIP_STORED)
        zf.writestr("manifest.toml", manifest)
        zf.writestr("manifest.pubkey", bytes.fromhex(KEY))
    return path


class TestBundleApps(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.td = Path(self._td.name)

    def test_apps_and_versions_are_the_union_over_patches_and_universal_patches_add_none(self):
        body = (
            '[[patches]]\nid = "a"\ncompatibility = {kind = "packages", packages = '
            '[{package = "com.yt", versions = ["2.0", "1.0"]}]}\n'
            '[[patches]]\nid = "b"\ncompatibility = {kind = "packages", packages = '
            '[{package = "com.yt", versions = ["3.0", "2.0"]}, {package = "com.music", versions = ["9.1"]}]}\n'
            '[[patches]]\nid = "c"\ncompatibility = {kind = "universal"}\n'
        )
        self.assertEqual(
            reseam.bundle_apps(bundle(self.td, body)),
            [{"pkgName": "com.music", "versions": ["9.1"]}, {"pkgName": "com.yt", "versions": ["2.0", "1.0", "3.0"]}],
        )

    def test_a_bundle_with_only_universal_patches_lists_no_apps(self):
        body = '[[patches]]\nid = "c"\ncompatibility = {kind = "universal"}\n'
        self.assertEqual(reseam.bundle_apps(bundle(self.td, body)), [])

    def test_malformed_entries_are_skipped_not_misread(self):
        body = (
            '[[patches]]\nid = "a"\ncompatibility = {kind = "packages", packages = '
            '[{versions = ["1"]}, {package = "com.ok", versions = "2.0"}, {package = "com.two", versions = [3, "4"]}]}\n'
        )
        self.assertEqual(
            reseam.bundle_apps(bundle(self.td, body)),
            [{"pkgName": "com.ok", "versions": []}, {"pkgName": "com.two", "versions": ["3", "4"]}],
        )

    def test_unknown_manifest_format_is_refused_not_misread(self):
        with self.assertRaises(reseam.ReseamRefusal) as ctx:
            reseam.bundle_apps(bundle(self.td, "", fmt=2))
        self.assertIn("Update EnhanciPy", str(ctx.exception))

    def test_the_shipped_anddea_style_manifest_shape_is_understood(self):
        body = (
            '[[patches]]\nid = "p"\nname = "n"\nhidden = false\nenabled_by_default = true\n'
            'dependencies = []\ncompatibility = {kind = "packages", packages = '
            '[{package = "com.google.android.youtube", versions = ["21.45.90"]}]}\n'
        )
        self.assertEqual(
            reseam.bundle_apps(bundle(self.td, body)),
            [{"pkgName": "com.google.android.youtube", "versions": ["21.45.90"]}],
        )


class TestDefaultPatchIds(unittest.TestCase):
    """'The bundle's default patches' for one app: enabled by default and applicable to it."""

    BODY = (
        '[[patches]]\nid = "yt.one"\nenabled_by_default = true\ncompatibility = {kind = "packages", packages = '
        '[{package = "com.yt", versions = ["1.0"]}]}\n'
        '[[patches]]\nid = "yt.optional"\nenabled_by_default = false\ncompatibility = {kind = "packages", packages = '
        '[{package = "com.yt", versions = ["1.0"]}]}\n'
        '[[patches]]\nid = "music.one"\nenabled_by_default = true\ncompatibility = {kind = "packages", packages = '
        '[{package = "com.music", versions = ["1.0"]}]}\n'
        '[[patches]]\nid = "any.default"\nenabled_by_default = true\ncompatibility = {kind = "universal"}\n'
        '[[patches]]\nid = "any.optional"\nenabled_by_default = false\ncompatibility = {kind = "universal"}\n'
        '[[patches]]\nid = "yt.hidden"\nhidden = true\nenabled_by_default = true\ncompatibility = {kind = "packages", '
        'packages = [{package = "com.yt", versions = ["1.0"]}]}\n'
    )

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.path = bundle(Path(self._td.name), self.BODY)

    def test_defaults_for_an_app_are_its_own_plus_universal_defaults_in_bundle_order(self):
        self.assertEqual(reseam.default_patch_ids(self.path, "com.yt"), ["yt.one", "any.default"])

    def test_another_app_gets_only_its_own_defaults(self):
        self.assertEqual(reseam.default_patch_ids(self.path, "com.music"), ["music.one", "any.default"])

    def test_an_app_the_bundle_does_not_patch_still_gets_universal_defaults(self):
        self.assertEqual(reseam.default_patch_ids(self.path, "com.other"), ["any.default"])


if __name__ == "__main__":
    unittest.main()

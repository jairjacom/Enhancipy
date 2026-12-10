"""A source's release only counts if it ships a bundle EnhanciPy can run.

Anddea moved to Reseam (v5): its newest releases carry only an index and a
.reseam file. The stable channel (``/releases/latest``) must fall back to the
newest release that still has a supported bundle instead of resolving to a
release with no patches file.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

from src.assets import AssetsManager
from src.config import config
from src.sources import SourceInfo, SourcesManager


class Resp:
    def __init__(self, payload: Any, status_code: int = 200):
        self._payload = payload
        self.status_code = status_code
        self.headers: Dict[str, str] = {}

    def json(self):
        return self._payload


def rel(tag: str, assets: List[str], *, pre: bool = False, draft: bool = False) -> Dict[str, Any]:
    return {
        "tag_name": tag,
        "prerelease": pre,
        "draft": draft,
        "body": f"notes {tag}",
        "assets": [
            {"name": a, "browser_download_url": f"https://x/{tag}/{a}", "size": 100} for a in assets
        ],
    }


RESEAM_ONLY = ["patches.json", "rvx-patches.reseam"]
NO_BUNDLE = ["patches.json", "notes.txt"]

# Newest first, shaped like anddea/revanced-patches on 2026-12-08.
ANDDEA = [
    rel("v5.0.0-dev.2", RESEAM_ONLY),  # GitHub flags these non-prerelease; the tag says dev
    rel("v5.0.0-dev.1", RESEAM_ONLY),
    rel("v4.4.0-dev.9", ["patches-4.4.0-dev.9.mpp"], pre=True),
    rel("v4.3.0", ["patches-4.3.0.mpp", "patches-4.3.0.mpp.asc"]),
    rel("v4.2.0", ["patches-4.2.0.mpp"]),
]
CLI = rel("v1.0.0", ["morphe-cli-1.0.0-all.jar"])


def fake_get(releases: List[Dict[str, Any]]):
    """Serve patches releases for the source repo and one CLI release."""

    def get(url, **kw):
        if "anddea/revanced-patches/releases/latest" in url:
            return Resp(releases[0])
        if "anddea/revanced-patches/releases" in url:
            return Resp(releases)
        if "morphe-cli/releases" in url:
            return Resp(CLI if url.endswith("/latest") else [CLI])
        return Resp({}, 404)

    return get


class TestAnddeaChannels(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.am = AssetsManager(workspace_dir=Path(self._td.name))
        self._pre = config.get("USE_PRE_RELEASE", "off")
        src = SourceInfo(source="Anddea", repository="anddea/revanced-patches")
        p = mock.patch("src.assets.sources_mgr.get_source", return_value=src)
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        config.set("USE_PRE_RELEASE", self._pre)
        self._td.cleanup()

    def _resolve(self, releases, prerelease: bool):
        config.set("USE_PRE_RELEASE", "on" if prerelease else "off")
        with mock.patch("src.assets.requests.get", side_effect=fake_get(releases)):
            return self.am.fetch_source_release_info("Anddea")

    def test_stable_skips_a_dev_tag_that_github_flags_stable(self):
        info = self._resolve(ANDDEA, prerelease=False)
        self.assertEqual((info.patches_version, info.patches_ext, info.engine), ("v4.3.0", "mpp", ""))

    def test_dev_takes_newest_release_with_a_supported_bundle(self):
        info = self._resolve(ANDDEA, prerelease=True)
        self.assertEqual(info.patches_version, "v5.0.0-dev.2")

    def test_newest_release_with_bundle_still_wins(self):
        releases = [rel("v6.0.0", ["patches-6.0.0.mpp"])] + ANDDEA
        self.assertEqual(self._resolve(releases, False).patches_version, "v6.0.0")
        self.assertEqual(self._resolve(releases, True).patches_version, "v6.0.0")

    def test_no_release_with_a_supported_bundle_is_a_clean_failure(self):
        none = [rel("v5.0.0-dev.2", NO_BUNDLE), rel("v5.0.0-dev.1", NO_BUNDLE)]
        self.assertIsNone(self._resolve(none, prerelease=False))
        self.assertIsNone(self._resolve(none, prerelease=True))


class TestSelectGithubRelease(unittest.TestCase):
    def test_latest_dict_without_bundle_is_not_selected(self):
        self.assertIsNone(AssetsManager._select_github_release(rel("v5", NO_BUNDLE), False, require_bundle=True))

    def test_latest_dict_with_bundle_is_selected(self):
        r = rel("v4", ["p.mpp"])
        self.assertIs(AssetsManager._select_github_release(r, False, require_bundle=True), r)

    def test_sources_jar_and_signatures_are_not_bundles(self):
        r = rel("v1", ["x-sources.jar", "p.mpp.asc", "notes.txt"])
        self.assertIsNone(AssetsManager._select_github_release(r, False, require_bundle=True))

    def test_rvp_and_jar_patch_files_are_not_bundles(self):
        r = rel("v1", ["patches.rvp", "patches.jar"])
        self.assertIsNone(AssetsManager._select_github_release(r, False, require_bundle=True))

    def test_cli_release_without_a_jar_is_still_selectable(self):
        r = rel("v1", ["notes.txt"])
        self.assertIs(AssetsManager._select_github_release(r, False), r)


class TestSourceListTags(unittest.TestCase):
    """The version shown in the source list must be the one that will be fetched."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.sm = SourcesManager(workspace_dir=Path(self._td.name))
        self.src = SourceInfo(source="Anddea", repository="anddea/revanced-patches")

    def tearDown(self):
        self._td.cleanup()

    def _tags(self, releases):
        with mock.patch("src.sources.requests.get", side_effect=fake_get(releases)):
            return self.sm.fetch_source_tags(self.src)

    def test_tags_include_reseam_releases(self):
        self.assertEqual(self._tags(ANDDEA), ("v4.3.0", "v5.0.0-dev.2"))

    def test_tags_follow_newest_release_with_a_bundle(self):
        releases = [rel("v6.0.0", ["patches-6.0.0.mpp"])] + ANDDEA
        self.assertEqual(self._tags(releases), ("v6.0.0", "v6.0.0"))

    def test_no_usable_release_shows_no_tag(self):
        no_bundle = [rel("v5.0.0-dev.2", NO_BUNDLE)]
        self.assertEqual(self._tags(no_bundle), ("", ""))

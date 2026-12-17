"""Reseam sources are recognised, downloaded and trusted (seam 1: release data in, outcome out).

Release data is shaped like anddea/revanced-patches after its move to Reseam
(2026-12-08): an index (patches.json) and one .reseam bundle per release.
"""
from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest import mock

from src.assets import AssetReleaseInfo, AssetsManager, BundleManifest
from src.config import config
from src.reseam import ReseamRefusal, parse_index
from src.sources import SourceInfo, SourcesManager

ANDDEA_KEY = "db2e5a51daef4effaae1e8bf487aa7483e56f706f2428f123174f0dea663241e"
OTHER_KEY = "ab" * 32
REPO = "anddea/revanced-patches"


class Resp:
    def __init__(self, payload: Any, status_code: int = 200):
        self._payload = payload
        self.status_code = status_code
        self.headers: Dict[str, str] = {}

    def json(self):
        return self._payload


def rel(tag: str, assets: List[str], *, pre: bool = False) -> Dict[str, Any]:
    return {
        "tag_name": tag,
        "prerelease": pre,
        "draft": False,
        "body": f"notes {tag}",
        "assets": [
            {"name": a, "browser_download_url": f"https://x/{tag}/{a}", "size": 100} for a in assets
        ],
    }


def index(key: str = ANDDEA_KEY, releases: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    return {
        "bundle": {"name": "rvx-patches", "author": "anddea", "public_key": key},
        "releases": releases
        if releases is not None
        else [
            {
                "version": "5.0.0-dev.2",
                "created_at": "2026-12-07T18:16:03Z",
                "download_url": "https://x/v5.0.0-dev.2/rvx-patches.reseam",
                "prerelease": True,
            }
        ],
    }


V5 = ["patches.json", "rvx-patches.reseam"]
RELEASES = [rel("v5.0.0-dev.2", V5), rel("v4.3.0", ["patches-4.3.0.mpp"])]
CLI = rel("v1.0.0", ["morphe-cli-1.0.0-all.jar"])


def fake_get(releases, served_index: Optional[Dict[str, Any]] = None, index_url: str = ""):
    def get(url, **kw):
        if index_url and url == index_url:
            return Resp(served_index) if served_index is not None else Resp({}, 404)
        if url.endswith("/patches.json"):
            return Resp(served_index if served_index is not None else {}, 200 if served_index else 404)
        if f"{REPO}/releases/latest" in url:
            return Resp(releases[0])
        if f"{REPO}/releases" in url:
            return Resp(releases)
        if "morphe-cli/releases" in url:
            return Resp(CLI if url.endswith("/latest") else [CLI])
        return Resp({}, 404)

    return get


def make_bundle(path: Path, key: str = ANDDEA_KEY, engine: str = "1.4.1", version: str = "5.0.0-dev.2") -> Path:
    manifest = f'[bundle]\nname = "rvx-patches"\nformat_version = 1\nversion = "{version}"\nengine = "{engine}"\n'
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/vnd.reseam.bundle", compress_type=zipfile.ZIP_STORED)
        zf.writestr("manifest.toml", manifest)
        zf.writestr("manifest.pubkey", bytes.fromhex(key))
        zf.writestr("manifest.sig", b"\0" * 64)
    return path


class ReseamBase(unittest.TestCase):
    source = SourceInfo(source="Anddea", repository=REPO, public_key=ANDDEA_KEY)

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.td = Path(self._td.name)
        self.am = AssetsManager(workspace_dir=self.td)
        self._pre = config.get("USE_PRE_RELEASE", "off")
        self.addCleanup(self._td.cleanup)
        self.addCleanup(lambda: config.set("USE_PRE_RELEASE", self._pre))
        self.use_source(self.source)

    def use_source(self, src: SourceInfo, local: bool = False):
        for target, value in (("get_source", src), ("get_local_source", src if local else None)):
            p = mock.patch(f"src.assets.sources_mgr.{target}", return_value=value)
            p.start()
            self.addCleanup(p.stop)

    def resolve(self, releases=RELEASES, served_index=None, prerelease=False, index_url=""):
        config.set("USE_PRE_RELEASE", "on" if prerelease else "off")
        getter = fake_get(releases, served_index, index_url)
        with mock.patch("src.assets.requests.get", side_effect=getter):
            return self.am.fetch_source_release_info(self.source_name if hasattr(self, "source_name") else "Anddea")

    def info_for(self, bundle: Path) -> AssetReleaseInfo:
        """Place ``bundle`` where a download of Anddea v5 would have put it."""
        info = AssetReleaseInfo("Anddea", "v5.0.0-dev.2", "reseam", "u", 0, "", "", 0, engine="reseam")
        target = self.am.reseam_bundle_path(info)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(bundle.read_bytes())
        return info


class TestRecognition(ReseamBase):
    def test_reseam_release_resolves_to_its_bundle_with_no_cli(self):
        info = self.resolve(served_index=index(), prerelease=True)
        self.assertEqual(info.engine, "reseam")
        self.assertEqual(info.patches_version, "v5.0.0-dev.2")
        self.assertEqual(info.patches_ext, "reseam")
        self.assertEqual(info.patches_url, "https://x/v5.0.0-dev.2/rvx-patches.reseam")
        self.assertEqual(info.cli_url, "")

    def test_index_key_is_pinned_on_first_use(self):
        src = SourceInfo(source="Anddea", repository=REPO)  # no shipped key
        self.use_source(src)
        self.resolve(served_index=index(), prerelease=True)
        self.assertEqual(self.am.trust.pinned("Anddea"), ANDDEA_KEY)

    def test_same_key_passes_later_and_a_different_key_is_refused_by_name(self):
        self.use_source(SourceInfo(source="Anddea", repository=REPO))
        self.resolve(served_index=index(), prerelease=True)
        self.assertIsNotNone(self.resolve(served_index=index(), prerelease=True))
        with self.assertRaises(ReseamRefusal) as ctx:
            self.resolve(served_index=index(OTHER_KEY), prerelease=True)
        self.assertIn("'Anddea'", str(ctx.exception))

    def test_shipped_key_verifies_the_very_first_fetch(self):
        with self.assertRaises(ReseamRefusal):
            self.resolve(served_index=index(OTHER_KEY), prerelease=True)
        self.assertEqual(self.am.trust.pinned("Anddea"), "")

    def test_explicit_engine_beats_auto_detection(self):
        both = [rel("v1.0.0", ["p.mpp", "p.reseam"])]
        self.use_source(SourceInfo(source="Anddea", repository=REPO, engine="morphe"))
        info = self.resolve(releases=both)
        self.assertEqual((info.patches_ext, info.engine), ("mpp", ""))
        self.use_source(SourceInfo(source="Anddea", repository=REPO))
        self.assertEqual(self.resolve(releases=both).engine, "reseam")

    def test_explicit_engine_without_a_matching_file_is_not_usable(self):
        self.use_source(SourceInfo(source="Anddea", repository=REPO, engine="morphe"))
        self.assertIsNone(self.resolve(releases=[rel("v5", V5)]))

    def test_explicit_engine_falls_back_to_the_newest_release_it_can_run(self):
        self.use_source(SourceInfo(source="Anddea", repository=REPO, engine="morphe"))
        info = self.resolve(releases=RELEASES)  # v5 is Reseam-only, v4.3.0 has an .mpp
        self.assertEqual((info.patches_version, info.patches_ext), ("v4.3.0", "mpp"))

    def test_source_list_tag_follows_the_engine_override(self):
        sm = SourcesManager(workspace_dir=self.td)
        with mock.patch("src.sources.requests.get", side_effect=fake_get(RELEASES)):
            auto = sm.fetch_source_tags(SourceInfo(source="Anddea", repository=REPO))
            pinned = sm.fetch_source_tags(SourceInfo(source="Anddea", repository=REPO, engine="morphe"))
        self.assertEqual(auto, ("v4.3.0", "v5.0.0-dev.2"))
        self.assertEqual(pinned, ("v4.3.0", "v4.3.0"))

    def test_index_only_source_resolves_its_channel(self):
        url = "https://cdn.example/patches.json"
        self.use_source(SourceInfo(source="Anddea", repository=REPO, json_url=url))
        found = index(
            releases=[
                {"version": "2.0.0-dev.1", "created_at": "2026-12-05T00:00:00Z", "prerelease": True,
                 "download_url": "https://cdn.example/2.0.0-dev.1/b.reseam"},
                {"version": "1.9.0", "created_at": "2026-12-01T00:00:00Z", "prerelease": False,
                 "download_url": "https://cdn.example/1.9.0/b.reseam"},
            ]
        )
        no_github = []  # GitHub has no releases for this repo
        stable = self.resolve(releases=no_github, served_index=found, index_url=url)
        self.assertEqual((stable.patches_version, stable.engine), ("1.9.0", "reseam"))
        dev = self.resolve(releases=no_github, served_index=found, index_url=url, prerelease=True)
        self.assertEqual(dev.patches_version, "2.0.0-dev.1")

    def test_non_reseam_index_shapes_are_not_recognised(self):
        self.assertIsNone(parse_index([{"pkgName": "com.x", "versions": []}]))
        self.assertIsNone(parse_index(index("not-a-key")))
        self.assertIsNone(parse_index(index(releases=[{"version": "1", "download_url": "https://x/a.mpp"}])))


class TestBundleVerification(ReseamBase):
    def test_bundle_with_the_shipped_key_passes_and_is_pinned(self):
        info = self.info_for(make_bundle(self.td / "b.reseam"))
        manifest = self.am.verify_reseam_bundle(info)
        self.assertEqual((manifest.version, manifest.engine), ("5.0.0-dev.2", "1.4.1"))
        self.assertEqual(self.am.trust.pinned("Anddea"), ANDDEA_KEY)

    def test_bundle_signed_by_another_key_is_refused_and_removed(self):
        info = self.info_for(make_bundle(self.td / "b.reseam", key=OTHER_KEY))
        with self.assertRaises(ReseamRefusal) as ctx:
            self.am.verify_reseam_bundle(info)
        self.assertIn("'Anddea'", str(ctx.exception))
        self.assertFalse(self.am.reseam_bundle_path(info).exists())

    def test_engine_major_that_differs_is_unsupported(self):
        for engine in ("2.0.0", "0.9.0"):
            info = self.info_for(make_bundle(self.td / "b.reseam", engine=engine))
            with self.assertRaises(ReseamRefusal) as ctx:
                self.am.verify_reseam_bundle(info)
            text = str(ctx.exception)
            self.assertTrue("Update EnhanciPy" in text or "unsupported engine" in text, text)
        self.assertIn("unsupported engine", text)

    def test_engine_newer_than_the_pin_says_update_enhancipy(self):
        info = self.info_for(make_bundle(self.td / "b.reseam", engine="1.99.0"))
        with self.assertRaises(ReseamRefusal) as ctx:
            self.am.verify_reseam_bundle(info)
        self.assertIn("Update EnhanciPy", str(ctx.exception))

    def test_older_engine_in_the_pinned_major_is_fine(self):
        info = self.info_for(make_bundle(self.td / "b.reseam", engine="1.0.0"))
        self.assertEqual(self.am.verify_reseam_bundle(info).engine, "1.0.0")


class TestLocalImport(ReseamBase):
    def test_reseam_bundle_is_accepted_by_the_import_flow(self):
        manifest = self.am.read_bundle_manifest(make_bundle(self.td / "my.reseam"))
        self.assertEqual((manifest.engine, manifest.signer_key), ("reseam", ANDDEA_KEY))
        self.assertEqual(manifest.version, "5.0.0-dev.2")
        staged = self.am.stage_local_bundle(self.td / "my.reseam", "Mine", manifest)
        self.assertEqual(staged.name, "Patches-v5.0.0-dev.2.reseam")

        self.use_source(SourceInfo(source="Mine", repository="", is_local=True, engine="reseam"), local=True)
        info = self.am.local_release_info("Mine")
        self.assertEqual((info.engine, info.patches_ext, info.cli_version), ("reseam", "reseam", ""))

    def test_reimport_with_a_different_key_is_refused_and_keeps_the_old_bundle(self):
        first = self.am.read_bundle_manifest(make_bundle(self.td / "a.reseam"))
        self.am.stage_local_bundle(self.td / "a.reseam", "Mine", first)
        second = self.am.read_bundle_manifest(make_bundle(self.td / "b.reseam", key=OTHER_KEY, version="6.0.0"))
        with self.assertRaises(ReseamRefusal):
            self.am.stage_local_bundle(self.td / "b.reseam", "Mine", second)
        self.assertTrue((self.am.assets_dir / "Mine" / "Patches-v5.0.0-dev.2.reseam").exists())

    def test_import_of_an_unsupported_engine_is_rejected_before_staging(self):
        with self.assertRaises(ValueError):
            self.am.read_bundle_manifest(make_bundle(self.td / "x.reseam", engine="3.0.0"))

    def test_deleting_a_local_source_forgets_its_pinned_key(self):
        manifest = self.am.read_bundle_manifest(make_bundle(self.td / "a.reseam"))
        self.am.stage_local_bundle(self.td / "a.reseam", "Mine", manifest)
        self.am.remove_local_bundle("Mine")
        other = BundleManifest("n", "1", "1.4.1", engine="reseam", signer_key=OTHER_KEY)
        self.am.stage_local_bundle(make_bundle(self.td / "b.reseam", key=OTHER_KEY), "Mine", other)


class TestStarterSources(unittest.TestCase):
    def test_anddea_starter_fills_an_older_seed_with_its_key_and_keeps_user_values(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            starter = {"source": "Anddea", "repository": REPO, "public_key": ANDDEA_KEY}
            (ws / "sources.json").write_text(json.dumps([starter]))
            # An install seeded before the starter had an engine and key, with a user tweak.
            (ws / "seeded_sources.json").write_text('["Anddea"]')
            (ws / "user_sources.json").write_text(json.dumps([{"source": "Anddea", "repository": REPO, "engine": "morphe"}]))
            src = SourcesManager(workspace_dir=ws).get_source("Anddea")
        self.assertEqual(src.public_key, ANDDEA_KEY)
        self.assertEqual(src.engine, "morphe")  # the user's own value is kept

    def test_repo_starter_list_carries_the_anddea_key(self):
        starters = json.loads((Path(__file__).resolve().parent.parent / "sources.json").read_text())
        anddea = next(s for s in starters if s["source"] == "Anddea")
        self.assertEqual((anddea.get("engine"), anddea["public_key"]), (None, ANDDEA_KEY))  # auto engine: stable .mpp, dev .reseam


if __name__ == "__main__":
    unittest.main()

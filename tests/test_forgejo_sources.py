"""Sources whose releases live on a Forgejo host (git.reseam.app) instead of GitHub.

The release JSON below is a trimmed copy of the real
``GET /api/v1/repos/reseam-community/madkarma-patches/releases`` answer. Note that Forgejo
reports ``prerelease: false`` for the dev builds; the tag suffix is what marks them.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests

from src.assets import AssetsManager
from src.config import config
from src.reseam import ReseamRefusal
from src.sources import SourceInfo, SourcesManager

HOST = "https://git.reseam.app"
REPO = "reseam-community/madkarma-patches"
BASE = f"{HOST}/{REPO}/releases/download"


def _release(tag: str) -> dict:
    return {
        "tag_name": tag,
        "prerelease": False,
        "draft": False,
        "assets": [
            {"name": "madkarma-patches.reseam", "size": 6745363, "browser_download_url": f"{BASE}/{tag}/madkarma-patches.reseam"},
            {"name": "patches.json", "size": 743397, "browser_download_url": f"{BASE}/{tag}/patches.json"},
        ],
    }


FORGEJO_RELEASES = [_release("v1.16.1-dev.1"), _release("v1.16.0"), _release("v1.16.0-dev.2")]


class FakeResponse:
    def __init__(self, payload, status=200):
        self._payload, self.status_code, self.headers = payload, status, {}

    def json(self):
        return self._payload


class Recorder:
    """requests.get stand-in that remembers every call."""

    def __init__(self, payload, status=200):
        self.payload, self.status = payload, status
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, url, headers=None, timeout=None, **kw):
        self.calls.append((url, dict(headers or {})))
        return FakeResponse(self.payload, self.status)


class _Base(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.mgr = SourcesManager(workspace_dir=Path(self._td.name))
        token = mock.patch("src.sources.config.get_github_token", return_value="ghp_secret")
        token.start()
        self.addCleanup(token.stop)
        self.addCleanup(self._td.cleanup)


class TestForgejoTags(_Base):
    def test_stable_tag_skips_the_dev_build_and_asks_the_forgejo_api(self):
        rec = Recorder(FORGEJO_RELEASES)
        with mock.patch("src.sources.requests.get", rec):
            tag, status = self.mgr.fetch_latest_tag(REPO, "reseam", host=HOST)
        self.assertEqual((tag, status), ("v1.16.0", 200))
        self.assertEqual([u for u, _ in rec.calls], [f"{HOST}/api/v1/repos/{REPO}/releases?limit=30"])

    def test_prerelease_tag_is_the_newest_build(self):
        with mock.patch("src.sources.requests.get", Recorder(FORGEJO_RELEASES)):
            tag, status = self.mgr.fetch_prerelease_tag(REPO, "reseam", host=HOST)
        self.assertEqual((tag, status), ("v1.16.1-dev.1", 200))

    def test_github_token_never_goes_to_another_host(self):
        rec = Recorder(FORGEJO_RELEASES)
        with mock.patch("src.sources.requests.get", rec):
            self.mgr.fetch_latest_tag(REPO, "reseam", host=HOST)
            self.mgr.fetch_prerelease_tag(REPO, "reseam", host=HOST)
        self.assertTrue(rec.calls)
        for url, headers in rec.calls:
            self.assertNotIn("Authorization", headers, url)
            self.assertNotIn("X-GitHub-Api-Version", headers, url)

    def test_github_source_still_sends_its_token_to_github(self):
        rec = Recorder({"tag_name": "v1.0.0", "prerelease": False, "assets": [{"name": "p.mpp"}]})
        with mock.patch("src.sources.requests.get", rec):
            tag, _ = self.mgr.fetch_latest_tag("owner/repo")
        self.assertEqual(tag, "v1.0.0")
        url, headers = rec.calls[0]
        self.assertEqual(url, "https://api.github.com/repos/owner/repo/releases/latest")
        self.assertEqual(headers["Authorization"], "Bearer ghp_secret")

    def test_unreachable_host_gives_no_tag_and_does_not_raise(self):
        def boom(*a, **kw):
            raise requests.ConnectionError("no route")

        with mock.patch("src.sources.requests.get", boom):
            self.assertEqual(self.mgr.fetch_latest_tag(REPO, "reseam", host=HOST), ("", 0))
            self.assertEqual(self.mgr.fetch_prerelease_tag(REPO, "reseam", host=HOST), ("", 0))

    def test_host_that_is_not_forgejo_shaped_gives_no_tag(self):
        with mock.patch("src.sources.requests.get", Recorder({"message": "not found"}, status=404)):
            self.assertEqual(self.mgr.fetch_latest_tag(REPO, "reseam", host=HOST), ("", 404))
        with mock.patch("src.sources.requests.get", Recorder("<html>login</html>")):
            self.assertEqual(self.mgr.fetch_latest_tag(REPO, "reseam", host=HOST), ("", 200))


class TestForgejoSourceInfo(_Base):
    def _user_entries(self):
        return json.loads(self.mgr.user_sources_file.read_text(encoding="utf-8"))

    def test_host_survives_a_save_and_reload(self):
        ok, _ = self.mgr.add_custom_source("Mad", f"{HOST}/{REPO}")
        self.assertTrue(ok)
        src = self.mgr.get_source("Mad")
        self.assertEqual((src.repository, src.host), (REPO, HOST))
        self.assertEqual(self._user_entries()[-1]["host"], HOST)

    def test_pasted_github_url_stays_a_plain_github_source(self):
        ok, _ = self.mgr.add_custom_source("Gh", "https://github.com/owner/repo.git")
        self.assertTrue(ok)
        src = self.mgr.get_source("Gh")
        self.assertEqual((src.repository, src.host), ("owner/repo", ""))
        self.assertNotIn("host", self._user_entries()[-1])

    def test_trailing_slash_and_extra_path_are_ignored(self):
        ok, _ = self.mgr.add_custom_source("Mad", f"{HOST}/{REPO}/releases/")
        self.assertTrue(ok)
        src = self.mgr.get_source("Mad")
        self.assertEqual((src.repository, src.host), (REPO, HOST))

    def test_plain_owner_repo_still_works(self):
        ok, _ = self.mgr.add_custom_source("Plain", "owner/repo")
        self.assertTrue(ok)
        self.assertEqual(self.mgr.get_source("Plain").host, "")

    def test_plain_http_host_is_refused(self):
        ok, msg = self.mgr.add_custom_source("Bad", f"http://git.reseam.app/{REPO}")
        self.assertFalse(ok)
        self.assertIn("https", msg)

    def test_url_without_owner_and_repo_is_refused(self):
        ok, _ = self.mgr.add_custom_source("Bad", HOST)
        self.assertFalse(ok)

    def test_editing_a_source_keeps_or_changes_its_host(self):
        self.mgr.add_custom_source("Mad", f"{HOST}/{REPO}")
        ok, _ = self.mgr.update_custom_source("Mad", "Mad", f"{HOST}/{REPO}")
        self.assertTrue(ok)
        self.assertEqual(self.mgr.get_source("Mad").host, HOST)
        ok, _ = self.mgr.update_custom_source("Mad", "Mad", "owner/repo")
        self.assertTrue(ok)
        src = self.mgr.get_source("Mad")
        self.assertEqual((src.repository, src.host), ("owner/repo", ""))



KEY = "cd" * 32
OTHER_KEY = "ab" * 32
API = f"{HOST}/api/v1/repos/{REPO}/releases?limit=30"


def _index(key: str = KEY) -> dict:
    return {
        "bundle": {"name": "madkarma-patches", "public_key": key},
        "releases": [{"version": "1.16.0", "download_url": f"{BASE}/v1.16.0/madkarma-patches.reseam"}],
    }


class TestForgejoReleaseInfo(unittest.TestCase):
    source = SourceInfo(source="MadKarma", repository=REPO, host=HOST, engine="reseam")

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.am = AssetsManager(workspace_dir=Path(self._td.name))
        self._pre = config.get("USE_PRE_RELEASE", "off")
        self.addCleanup(lambda: config.set("USE_PRE_RELEASE", self._pre))
        for target, value in (("get_source", self.source), ("get_local_source", None)):
            p = mock.patch(f"src.assets.sources_mgr.{target}", return_value=value)
            p.start()
            self.addCleanup(p.stop)
        t = mock.patch("src.assets.config.get_github_token", return_value="ghp_secret")
        t.start()
        self.addCleanup(t.stop)
        self.calls: list[tuple[str, dict]] = []

    def resolve(self, releases=None, index=None, prerelease=False, status=200):
        config.set("USE_PRE_RELEASE", "on" if prerelease else "off")
        releases = FORGEJO_RELEASES if releases is None else releases
        index = _index() if index is None else index

        def get(url, headers=None, timeout=None, **kw):
            self.calls.append((url, dict(headers or {})))
            if url == API:
                return FakeResponse(releases, status)
            if url.endswith("/patches.json"):
                return FakeResponse(index)
            return FakeResponse({}, 404)

        with mock.patch("src.assets.requests.get", side_effect=get):
            return self.am.fetch_source_release_info("MadKarma")

    def test_stable_resolves_to_the_newest_non_dev_bundle_on_the_host(self):
        info = self.resolve()
        self.assertEqual((info.engine, info.patches_version, info.patches_ext), ("reseam", "v1.16.0", "reseam"))
        self.assertEqual(info.patches_url, f"{BASE}/v1.16.0/madkarma-patches.reseam")
        self.assertEqual(info.cli_url, "")

    def test_pre_release_resolves_to_the_newest_dev_build(self):
        self.assertEqual(self.resolve(prerelease=True).patches_version, "v1.16.1-dev.1")

    def test_only_the_forgejo_host_is_asked_and_no_github_token_goes_out(self):
        self.resolve()
        self.assertTrue(self.calls)
        for url, headers in self.calls:
            self.assertTrue(url.startswith(HOST), url)
            self.assertNotIn("Authorization", headers, url)

    def test_index_key_is_pinned_and_a_different_one_is_refused_by_name(self):
        self.resolve()
        self.assertEqual(self.am.trust.pinned("MadKarma"), KEY)
        with self.assertRaises(ReseamRefusal) as ctx:
            self.resolve(index=_index(OTHER_KEY))
        self.assertIn("'MadKarma'", str(ctx.exception))

    def test_bundle_hosted_on_another_site_is_refused(self):
        elsewhere = _release("v1.16.0")
        elsewhere["assets"][0]["browser_download_url"] = "https://evil.example/madkarma-patches.reseam"
        self.assertIsNone(self.resolve(releases=[elsewhere]))

    def test_host_that_looks_alike_is_not_the_source_host(self):
        lookalike = _release("v1.16.0")
        lookalike["assets"][0]["browser_download_url"] = "https://git.reseam.app.evil.example/a.reseam"
        self.assertIsNone(self.resolve(releases=[lookalike]))

    def test_a_404_from_the_release_list_gives_nothing_and_does_not_try_gitlab(self):
        self.assertIsNone(self.resolve(status=404))
        self.assertTrue(all(u.startswith(HOST) for u, _ in self.calls))


class TestForgejoOlderReleases(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.am = AssetsManager(workspace_dir=Path(self._td.name))
        t = mock.patch("src.assets.config.get_github_token", return_value="ghp_secret")
        t.start()
        self.addCleanup(t.stop)

    def test_lists_reseam_bundles_from_the_host_without_a_token(self):
        rec = Recorder(FORGEJO_RELEASES)
        with mock.patch("src.assets.requests.get", rec):
            out = self.am.fetch_recent_patch_releases(REPO, False, host=HOST)
        self.assertEqual([r.tag for r in out], ["v1.16.0"])
        self.assertEqual(out[0].url, f"{BASE}/v1.16.0/madkarma-patches.reseam")
        url, headers = rec.calls[0]
        self.assertTrue(url.startswith(f"{HOST}/api/v1/repos/{REPO}/releases"), url)
        self.assertNotIn("Authorization", headers)

    def test_pre_release_channel_lists_the_dev_builds(self):
        with mock.patch("src.assets.requests.get", Recorder(FORGEJO_RELEASES)):
            out = self.am.fetch_recent_patch_releases(REPO, True, host=HOST)
        self.assertEqual([r.tag for r in out], ["v1.16.1-dev.1", "v1.16.0-dev.2"])

    def test_file_served_from_another_site_is_not_offered(self):
        rel = _release("v1.16.0")
        rel["assets"][0]["browser_download_url"] = "https://evil.example/madkarma-patches.reseam"
        with mock.patch("src.assets.requests.get", Recorder([rel])):
            self.assertEqual(self.am.fetch_recent_patch_releases(REPO, False, host=HOST), [])

    def test_github_listing_still_ignores_reseam_bundles(self):
        with mock.patch("src.assets.requests.get", Recorder(FORGEJO_RELEASES)):
            self.assertEqual(self.am.fetch_recent_patch_releases(REPO, False), [])


MADKARMA_KEY = "3931c9165ee4266a184ba8c8cdf9e5c4606a4d754fca215045540fb94e4e2929"


class TestMadKarmaStarter(unittest.TestCase):
    """MadKarma ships as a starter source. Its key is the one real index and bundle of v1.16.0 carry."""

    def _starter(self):
        starters = json.loads((Path(__file__).resolve().parent.parent / "sources.json").read_text())
        return next(s for s in starters if s["source"] == "MadKarma")

    def test_starter_entry_points_at_the_forgejo_repo_with_the_real_key(self):
        s = self._starter()
        self.assertEqual((s["host"], s["repository"], s["engine"]), (HOST, REPO, "reseam"))
        self.assertEqual(s["public_key"], MADKARMA_KEY)

    def test_fresh_install_gets_it_and_a_same_named_user_source_is_not_overwritten(self):
        starter = self._starter()
        for existing, expect_repo in (([], REPO), ([{"source": "madkarma", "repository": "me/mine"}], "me/mine")):
            with tempfile.TemporaryDirectory() as td:
                ws = Path(td)
                (ws / "sources.json").write_text(json.dumps([starter]))
                (ws / "user_sources.json").write_text(json.dumps(existing))
                mgr = SourcesManager(workspace_dir=ws)
                src = mgr.get_source("MadKarma") or mgr.get_source("madkarma")
            self.assertEqual(src.repository, expect_repo)
            self.assertEqual(src.host, HOST if not existing else "")


class TestReviewRegressions(unittest.TestCase):
    def test_same_named_user_source_with_another_repo_never_gets_the_starters_key_on_a_later_launch(self):
        starter = {"source": "MadKarma", "repository": REPO, "host": HOST, "engine": "reseam", "public_key": MADKARMA_KEY}
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            (ws / "sources.json").write_text(json.dumps([starter]))
            (ws / "user_sources.json").write_text(json.dumps([{"source": "MadKarma", "repository": "me/mine"}]))
            SourcesManager(workspace_dir=ws)  # first launch: the name is taken, so it is only marked as seen
            src = SourcesManager(workspace_dir=ws).get_source("MadKarma")  # second launch
        self.assertEqual((src.repository, src.engine, src.public_key, src.host), ("me/mine", "", "", ""))

    def test_stable_never_falls_back_to_a_dev_build(self):
        t = _ForgejoInfo()
        self.addCleanup(t.cleanup)
        dev_only = [_release("v1.16.1-dev.1"), _release("v1.16.0-dev.2")]
        self.assertIsNone(t.resolve(releases=dev_only))

    def test_index_fallback_cannot_point_the_download_at_another_site(self):
        t = _ForgejoInfo(json_url="https://git.reseam.app/other/patches.json")
        self.addCleanup(t.cleanup)
        elsewhere = _release("v1.16.0")
        elsewhere["assets"][0]["browser_download_url"] = "https://evil.example/a.reseam"
        index = {
            "bundle": {"name": "m", "public_key": KEY},
            "releases": [
                {"version": "1.16.0", "created_at": "2026-01-01T00:00:00Z", "download_url": "https://evil.example/a.reseam"}
            ],
        }
        self.assertIsNone(t.resolve(releases=[elsewhere], index=index))


class _ForgejoInfo:
    """Resolve MadKarma against fake Forgejo answers (shares the setup of TestForgejoReleaseInfo)."""

    def __init__(self, json_url: str = ""):
        self._cleanups = []
        self.td = tempfile.TemporaryDirectory()
        self.am = AssetsManager(workspace_dir=Path(self.td.name))
        src = SourceInfo(source="MadKarma", repository=REPO, host=HOST, engine="reseam", json_url=json_url)
        for target, value in (("get_source", src), ("get_local_source", None)):
            p = mock.patch(f"src.assets.sources_mgr.{target}", return_value=value)
            p.start()
            self._cleanups.append(p.stop)
        self._pre = config.get("USE_PRE_RELEASE", "off")

    def cleanup(self):
        for fn in self._cleanups:
            fn()
        config.set("USE_PRE_RELEASE", self._pre)
        self.td.cleanup()

    def resolve(self, releases, index=None):
        config.set("USE_PRE_RELEASE", "off")

        def get(url, headers=None, timeout=None, **kw):
            if url == API:
                return FakeResponse(releases)
            if url.endswith("patches.json"):
                return FakeResponse(index if index is not None else _index())
            return FakeResponse({}, 404)

        with mock.patch("src.assets.requests.get", side_effect=get):
            return self.am.fetch_source_release_info("MadKarma")


if __name__ == "__main__":
    unittest.main()
